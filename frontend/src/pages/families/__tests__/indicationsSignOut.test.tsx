import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { useReportSignOut } from '../reportSignOut';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { pgtConclusion } from '../../../test/pgtAnalysis';

// The sign-out of a record that holds the PGT embryo calls (signout_indications.py): refused while
// an indication is incomplete, and signed only once the signer confirmed the indications listed,
// with the analyst's conclusions below them, by the fingerprint of the refusal that listed them (the
// owner's decisions of 2026-12-17).

const apiMock = vi.hoisted(() => ({ post: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: apiMock }));

const FINGERPRINT = 'c'.repeat(64);
const INDICATIONS = [
  {
    position: 1,
    label: 'Disorder A',
    region_of_interest: { query: 'GENE1', label: 'GENE1', source: 'gene', chrom: '7', start: 1_000, end: 2_000 },
    inheritance_model: 'AD',
    clear_donor: null,
    causal_variants: [{ chr: '7', pos: 9_000, ref: 'G', alt: 'A', name: 'c.10G>A', carried_by: 'mother' }],
    causal_variants_outside: [1],
    carrier_tests_of: ['MGF'],
    members: [
      { sample: 'MOTHER', role: 'mother', sex: 'female', affected: true, clinical_status: 'affected' },
      { sample: 'MGF', role: 'relative', sex: 'male', affected: false, carrier_status: 'not_carrier', carrier_test: { variants: [1], report: 'R-1' } },
    ],
  },
  {
    position: 2,
    label: 'Disorder B',
    region_of_interest: { query: 'GENE2', label: 'GENE2', source: 'gene', chrom: 'X', start: 5_000, end: 6_000 },
    inheritance_model: 'XLR',
    clear_donor: 'egg',
    causal_variants: [],
    causal_variants_outside: [],
    carrier_tests_of: [],
    members: [],
  },
];
const refusal = (detail: Record<string, unknown>) => ({ response: { status: 409, data: { detail } } });
const CONFIRMATION_409 = refusal({
  gate: 'pgt_indications_confirmation',
  message: 'Sign-out freezes the PGT embryo calls at these indications. Confirm that they are exactly the indications of the request.',
  indications: INDICATIONS,
  conclusions: [],
  concerns_fingerprint: FINGERPRINT,
  concerns_changed: false,
});

const SignOutHarness: React.FC<{ onSigned: (version: number) => void }> = ({ onSigned }) => {
  const signOut = useReportSignOut('FAM1', onSigned, {
    readOnly: false,
    canSignOut: true,
    analysisType: null,
    recordAnalysis: 'pgt',
  });
  return (
    <>
      <button type="button" onClick={signOut.signOut}>
        Sign out
      </button>
      {signOut.error ? <p role="alert">{signOut.error}</p> : null}
      {signOut.dialogs}
    </>
  );
};

const renderSignOut = (onSigned = vi.fn()) => {
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <SignOutHarness onSigned={onSigned} />
    </QueryClientProvider>,
  );
  fireEvent.click(screen.getByRole('button', { name: 'Sign out' }));
};

const posted = (): Array<Record<string, unknown>> =>
  apiMock.post.mock.calls.map(([, body]) => body as Record<string, unknown>);

describe('the sign-out of a PGT family’s embryo calls', () => {
  beforeEach(() => {
    apiMock.post.mockReset();
  });

  it('lists the indications with their regions, models and statuses, and signs out once they are confirmed', async () => {
    apiMock.post.mockRejectedValueOnce(CONFIRMATION_409).mockResolvedValueOnce({ data: { version: 1 } });
    const onSigned = vi.fn();
    renderSignOut(onSigned);

    const dialog = await screen.findByRole('dialog', { name: 'Confirm the indications' });
    const items = within(within(dialog).getByRole('list', { name: 'Indications' })).getAllByRole('listitem');
    expect(items.map((item) => item.textContent)).toEqual([
      'Indication 1: Disorder A — region of interest GENE1 (7:1,000–2,000), inheritance model AD. Causal variant: c.10G>A, 7:9,000 G>A (⚠ outside the region of interest), carried by the mother. Members and their statuses for it: MOTHER (mother, affected), MGF (relative, not a carrier, carrier test: causal variant 1, report R-1). The calls rest on the carrier test of MGF.',
      'Indication 2: Disorder B — region of interest GENE2 (X:5,000–6,000), inheritance model XLR. Egg donor: not a carrier, as stated on the indication. Causal variant: not recorded. It lists no member’s status.',
    ]);
    expect(posted()[0].indications_confirmation_fingerprint).toBeUndefined();

    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm and sign out' }));
    await waitFor(() => expect(onSigned).toHaveBeenCalledWith(1));
    expect(posted()[1]).toMatchObject({ indications_confirmation_fingerprint: FINGERPRINT });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('keeps the confirmation through a gate acknowledged after it', async () => {
    apiMock.post
      .mockRejectedValueOnce(CONFIRMATION_409)
      .mockRejectedValueOnce(
        refusal({
          gate: 'evidence_drift',
          message: 'Evidence drift.',
          drifted: [],
          structural_drifted: [],
          finding_drifted: [],
          concerns_fingerprint: 'd'.repeat(64),
          concerns_changed: false,
        }),
      )
      .mockResolvedValueOnce({ data: { version: 2 } });
    renderSignOut();

    fireEvent.click(await screen.findByRole('button', { name: 'Confirm and sign out' }));
    const drift = await screen.findByRole('dialog', { name: /Evidence drift acknowledgement required/ });
    fireEvent.change(within(drift).getByRole('textbox'), { target: { value: 'Re-reviewed.' } });
    fireEvent.click(within(drift).getByRole('button', { name: 'Sign out anyway' }));

    await waitFor(() => expect(apiMock.post).toHaveBeenCalledTimes(3));
    expect(posted()[2]).toMatchObject({
      indications_confirmation_fingerprint: FINGERPRINT,
      acknowledge_drift: true,
      drift_concerns_fingerprint: 'd'.repeat(64),
    });
  });

  it('lists the indications again as they are now when they changed after the dialog listed them', async () => {
    const changedFingerprint = 'e'.repeat(64);
    apiMock.post
      .mockRejectedValueOnce(CONFIRMATION_409)
      .mockRejectedValueOnce(
        refusal({
          gate: 'pgt_indications_confirmation',
          message: 'Confirm them.',
          indications: INDICATIONS.slice(0, 1),
          conclusions: [],
          concerns_fingerprint: changedFingerprint,
          concerns_changed: true,
        }),
      )
      .mockResolvedValueOnce({ data: { version: 1 } });
    renderSignOut();

    fireEvent.click(await screen.findByRole('button', { name: 'Confirm and sign out' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      /the indications or the conclusions changed after this dialog listed them/,
    );
    const dialog = screen.getByRole('dialog', { name: 'Confirm the indications' });
    expect(within(within(dialog).getByRole('list', { name: 'Indications' })).getAllByRole('listitem')).toHaveLength(1);

    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm and sign out' }));
    await waitFor(() => expect(apiMock.post).toHaveBeenCalledTimes(3));
    expect(posted()[2]).toMatchObject({ indications_confirmation_fingerprint: changedFingerprint });
  });

  it('lists what was concluded of each embryo, and again as it is now when it was replaced meanwhile', async () => {
    const seen = pgtConclusion({ chromosomes: 'abnormal', note: 'Trisomy 21.' });
    const replaced = pgtConclusion({ updated_by: 'another-analyst' });
    const listing = (conclusions: unknown[], concerns_fingerprint: string, concerns_changed: boolean) =>
      refusal({ ...CONFIRMATION_409.response.data.detail, conclusions, concerns_fingerprint, concerns_changed });
    const earlier = { sample: 'EMB2', conclusion: { ...seen, current: false } };
    apiMock.post
      .mockRejectedValueOnce(listing([{ sample: 'EMB1', conclusion: seen }, earlier], FINGERPRINT, false))
      .mockRejectedValueOnce(listing([{ sample: 'EMB1', conclusion: replaced }], 'e'.repeat(64), true))
      .mockResolvedValueOnce({ data: { version: 1 } });
    renderSignOut();
    const listed = () =>
      within(screen.getByRole('list', { name: 'Conclusions' }))
        .getAllByRole('listitem')
        .map((item) => item.textContent);

    const confirm = await screen.findByRole('button', { name: 'Confirm and sign out' });
    expect(screen.getByText('The record will hold these conclusions:')).toBeInTheDocument();
    expect(listed()).toEqual([
      'EMB1: Unaffected; chromosomes: Abnormal. “Trisomy 21.” (lab-analyst, 2026-10-02 09:30 UTC)',
      'EMB2: ⚠ made of an earlier result: Unaffected (CoGA then: Unaffected); chromosomes: Abnormal. “Trisomy 21.” (lab-analyst, 2026-10-02 09:30 UTC)',
    ]);

    fireEvent.click(confirm);
    expect(await screen.findByRole('alert')).toHaveTextContent(/the conclusions changed after this dialog listed them/);
    expect(listed()).toEqual([
      'EMB1: Unaffected; chromosomes: No abnormality seen. (another-analyst, 2026-10-02 09:30 UTC)',
    ]);
    fireEvent.click(screen.getByRole('button', { name: 'Confirm and sign out' }));
    await waitFor(() => expect(posted()[2]).toMatchObject({ indications_confirmation_fingerprint: 'e'.repeat(64) }));
  });

  it('says why an incomplete indication is not signed out, and offers no way past it', async () => {
    const message =
      'Not signed out: indication 2 (Disorder B) has no region of interest. Complete it on the family page first.';
    apiMock.post.mockRejectedValueOnce(refusal({ gate: 'pgt_indications_incomplete', message }));
    renderSignOut();

    expect(await screen.findByRole('alert')).toHaveTextContent(message);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(apiMock.post).toHaveBeenCalledTimes(1);
  });
});
