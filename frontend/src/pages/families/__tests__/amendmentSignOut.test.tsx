import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { useReportSignOut } from '../reportSignOut';
import { createTestQueryClient } from '../../../test/createTestQueryClient';

// The sign-out of an analysis with a signed version (signout_amendment.py): signed again only with
// a category and a reason, for the version the refusal named (REQ-TRACE-028).

const apiMock = vi.hoisted(() => ({ post: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: apiMock }));

const refusal = (detail: Record<string, unknown>) => ({ response: { status: 409, data: { detail } } });
const amendmentRefusal = (version: number, changed: boolean) =>
  refusal({
    gate: 'amendment',
    message: 'This sign-out makes a new version that amends the analysis’s signed one.',
    amends: {
      version,
      report_code: `7KQM2X-${version}-4PHT`,
      signed_out_by: 'lab-signer',
      signed_out_at: '2026-11-21T09:00:00+00:00',
    },
    changed,
  });

const SignOutHarness: React.FC<{ onSigned: (version: number) => void }> = ({ onSigned }) => {
  const signOut = useReportSignOut('FAM1', onSigned, {
    readOnly: false,
    canSignOut: true,
    analysisType: null,
    recordAnalysis: 'long_read_wgs',
  });
  return (
    <>
      <button type="button" onClick={signOut.signOut}>
        Sign out
      </button>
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

const giveReason = (dialog: HTMLElement, category: RegExp, reason: string) => {
  fireEvent.click(within(dialog).getByRole('radio', { name: category }));
  fireEvent.change(within(dialog).getByRole('textbox', { name: /Reason/ }), { target: { value: reason } });
};

describe('the sign-out of an analysis with a signed version', () => {
  beforeEach(() => {
    apiMock.post.mockReset();
  });

  it('asks why, naming the version it amends, and signs out with the category and the reason', async () => {
    apiMock.post.mockRejectedValueOnce(amendmentRefusal(1, false)).mockResolvedValueOnce({ data: { version: 2 } });
    const onSigned = vi.fn();
    renderSignOut(onSigned);

    const dialog = await screen.findByRole('dialog', { name: 'Reason for a new version' });
    expect(dialog).toHaveTextContent(
      'Version 1 (report code 7KQM2X-1-4PHT) was signed out by lab-signer on 2026-11-21 09:00 UTC.',
    );
    expect(posted()[0].amendment).toBeUndefined();

    // Neither the category nor the reason is optional.
    const sign = within(dialog).getByRole('button', { name: 'Sign out the new version' });
    expect(sign).toBeDisabled();
    fireEvent.click(within(dialog).getByRole('radio', { name: /^Correction/ }));
    expect(sign).toBeDisabled();
    giveReason(dialog, /^Reclassification/, '  A later report of the variant.  ');

    fireEvent.click(sign);
    await waitFor(() => expect(onSigned).toHaveBeenCalledWith(2));
    expect(posted()[1].amendment).toEqual({
      version: 1,
      category: 'reclassification',
      reason: 'A later report of the variant.',
    });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('keeps the acknowledgements given before it', async () => {
    apiMock.post
      .mockRejectedValueOnce(
        refusal({ gate: 'sample_qc', message: 'QC.', concerns_fingerprint: 'c'.repeat(64), concerns_changed: false }),
      )
      .mockRejectedValueOnce(amendmentRefusal(1, false))
      .mockResolvedValueOnce({ data: { version: 2 } });
    renderSignOut();

    const qc = await screen.findByRole('dialog', { name: /QC acknowledgement required/ });
    fireEvent.change(within(qc).getByRole('textbox'), { target: { value: 'Explained.' } });
    fireEvent.click(within(qc).getByRole('button', { name: 'Sign out anyway' }));
    const dialog = await screen.findByRole('dialog', { name: 'Reason for a new version' });
    giveReason(dialog, /^New data/, 'The father was sequenced.');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Sign out the new version' }));

    await waitFor(() => expect(apiMock.post).toHaveBeenCalledTimes(3));
    expect(posted()[2]).toMatchObject({
      acknowledge_qc: true,
      qc_concerns_fingerprint: 'c'.repeat(64),
      amendment: { version: 1, category: 'new_data', reason: 'The father was sequenced.' },
    });
  });

  it('keeps the reason when the sign-out fails, says so, and signs out with it at the next try', async () => {
    apiMock.post
      .mockRejectedValueOnce(amendmentRefusal(1, false))
      .mockRejectedValueOnce({ response: { status: 401, data: { detail: 'Could not validate credentials' } } })
      .mockResolvedValueOnce({ data: { version: 2 } });
    const onSigned = vi.fn();
    renderSignOut(onSigned);

    giveReason(await screen.findByRole('dialog'), /^Other/, 'Asked by the clinician.');
    fireEvent.click(screen.getByRole('button', { name: 'Sign out the new version' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Not signed out.');
    expect(screen.getByRole('textbox', { name: /Reason/ })).toHaveValue('Asked by the clinician.');

    fireEvent.click(screen.getByRole('button', { name: 'Sign out the new version' }));
    await waitFor(() => expect(onSigned).toHaveBeenCalledWith(2));
  });

  it('keeps a gate’s reason when the sign-out fails', async () => {
    apiMock.post
      .mockRejectedValueOnce(refusal({ gate: 'sample_qc', message: 'QC.', concerns_fingerprint: 'c'.repeat(64) }))
      .mockRejectedValueOnce({ response: { status: 500, data: { detail: 'The record could not be stored.' } } });
    renderSignOut();

    const qc = await screen.findByRole('dialog', { name: /QC acknowledgement required/ });
    fireEvent.change(within(qc).getByRole('textbox'), { target: { value: 'Explained.' } });
    fireEvent.click(within(qc).getByRole('button', { name: 'Sign out anyway' }));

    expect(await within(qc).findByRole('alert')).toHaveTextContent('The record could not be stored.');
    expect(within(qc).getByRole('textbox')).toHaveValue('Explained.');
  });

  it('says that another version was signed meanwhile, keeps the reason and amends that version', async () => {
    apiMock.post
      .mockRejectedValueOnce(amendmentRefusal(1, false))
      .mockRejectedValueOnce(amendmentRefusal(2, true))
      .mockResolvedValueOnce({ data: { version: 3 } });
    renderSignOut();

    giveReason(await screen.findByRole('dialog'), /^Other/, 'Asked by the clinician.');
    fireEvent.click(screen.getByRole('button', { name: 'Sign out the new version' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Nothing was signed out: version 2 was signed after this dialog opened.',
    );
    expect(screen.getByRole('textbox', { name: /Reason/ })).toHaveValue('Asked by the clinician.');

    fireEvent.click(screen.getByRole('button', { name: 'Sign out the new version' }));
    await waitFor(() => expect(apiMock.post).toHaveBeenCalledTimes(3));
    expect(posted()[2].amendment).toEqual({ version: 2, category: 'other', reason: 'Asked by the clinician.' });
  });
});
