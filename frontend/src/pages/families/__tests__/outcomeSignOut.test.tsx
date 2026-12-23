import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { useReportSignOut } from '../reportSignOut';
import type { OutcomeRefusal } from '../OutcomeDialog';
import { createTestQueryClient } from '../../../test/createTestQueryClient';

// The sign-out asks what the analysis concludes (signout_outcome.py): nothing is proposed or chosen
// beforehand, and an outcome that does not fit the report asks for a reason (REQ-TRACE-031).

const apiMock = vi.hoisted(() => ({ post: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: apiMock }));

const SHOWN = 'c'.repeat(64);
const ON_THE_REPORT = 'GENE1 c.10A>G (Pathogenic - class 5)';
const LEFT_OFF = 'Classified but not on the report: GENE2 c.20C>T (Pathogenic - class 5).';
const REFUSAL: OutcomeRefusal & { gate: string } = {
  gate: 'outcome',
  message: 'Choose what this analysis concludes.',
  reported: [ON_THE_REPORT],
  options: [
    { code: 'finding', label: 'Reportable finding', contradicted_by: [], asks_reason: false },
    { code: 'uncertain', label: 'Only uncertain findings', contradicted_by: [LEFT_OFF], asks_reason: true },
    {
      code: 'no_finding',
      label: 'No reportable finding',
      contradicted_by: [`On the report: ${ON_THE_REPORT}.`, LEFT_OFF],
      asks_reason: true,
    },
    { code: 'inconclusive', label: 'Inconclusive', contradicted_by: [], asks_reason: true },
  ],
  concerns_fingerprint: SHOWN,
  concerns_changed: false,
};
const refused = (detail: object) => ({ response: { status: 409, data: { detail } } });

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

const openDialog = async (onSigned = vi.fn()): Promise<HTMLElement> => {
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <SignOutHarness onSigned={onSigned} />
    </QueryClientProvider>,
  );
  fireEvent.click(screen.getByRole('button', { name: 'Sign out' }));
  return screen.findByRole('dialog', { name: 'Outcome of the analysis' });
};
const choose = (label: string) => fireEvent.click(screen.getByRole('radio', { name: label }));
const signButton = () => screen.getByRole('button', { name: 'Sign out with this outcome' });
const lastBody = () => apiMock.post.mock.calls.at(-1)![1] as Record<string, unknown>;

describe('the outcome of a sign-out', () => {
  beforeEach(() => {
    apiMock.post.mockReset();
  });

  it('asks what the analysis concludes, with nothing chosen, and signs out an outcome that fits without a reason', async () => {
    apiMock.post.mockRejectedValueOnce(refused(REFUSAL)).mockResolvedValueOnce({ data: { version: 1 } });
    const onSigned = vi.fn();
    const dialog = await openDialog(onSigned);

    expect(within(dialog).getByRole('list', { name: 'On the report' })).toHaveTextContent(ON_THE_REPORT);
    const options = within(dialog).getAllByRole('radio');
    expect(options).toHaveLength(4);
    options.forEach((option) => expect(option).not.toBeChecked());
    expect(signButton()).toBeDisabled();

    choose('Reportable finding');
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
    expect(screen.queryByText(/This does not fit/)).not.toBeInTheDocument();
    fireEvent.click(signButton());

    await waitFor(() => expect(onSigned).toHaveBeenCalledWith(1));
    expect(lastBody().outcome).toEqual({ code: 'finding', reason: null, concerns_fingerprint: SHOWN });
  });

  it('names what an outcome does not fit, and signs it out only with a reason', async () => {
    apiMock.post.mockRejectedValueOnce(refused(REFUSAL)).mockResolvedValueOnce({ data: { version: 1 } });
    await openDialog();

    choose('No reportable finding');
    expect(screen.getByRole('status')).toHaveTextContent(
      `This does not fit: On the report: ${ON_THE_REPORT}. ${LEFT_OFF}`,
    );
    expect(signButton()).toBeDisabled();
    fireEvent.change(screen.getByRole('textbox', { name: /Reason/ }), { target: { value: '  A carrier only.  ' } });
    fireEvent.click(signButton());

    await waitFor(() => expect(apiMock.post).toHaveBeenCalledTimes(2));
    expect(lastBody().outcome).toEqual({ code: 'no_finding', reason: 'A carrier only.', concerns_fingerprint: SHOWN });
  });

  it('always asks a reason of an inconclusive analysis, and sends none with an outcome chosen after it', async () => {
    apiMock.post.mockRejectedValueOnce(refused(REFUSAL)).mockResolvedValueOnce({ data: { version: 1 } });
    await openDialog();

    choose('Inconclusive');
    expect(screen.queryByText(/This does not fit/)).not.toBeInTheDocument();
    expect(signButton()).toBeDisabled();
    fireEvent.change(screen.getByRole('textbox', { name: /Reason/ }), { target: { value: 'Too little DNA.' } });
    expect(signButton()).toBeEnabled();
    choose('Reportable finding');
    fireEvent.click(signButton());

    await waitFor(() => expect(apiMock.post).toHaveBeenCalledTimes(2));
    expect(lastBody().outcome).toMatchObject({ code: 'finding', reason: null });
  });

  it('asks again with nothing chosen when the report changed, listing it as it is now', async () => {
    apiMock.post.mockRejectedValueOnce(refused(REFUSAL)).mockRejectedValueOnce(
      refused({
        ...REFUSAL,
        reported: [],
        options: [{ code: 'finding', label: 'Reportable finding', contradicted_by: ['Nothing is on the report.'], asks_reason: true }],
        concerns_fingerprint: 'd'.repeat(64),
        concerns_changed: true,
      }),
    );
    await openDialog();
    choose('Reportable finding');
    fireEvent.click(signButton());

    expect(await screen.findByRole('alert')).toHaveTextContent('Nothing was signed out: the report changed');
    expect(screen.getByText('Nothing is on the report.')).toBeInTheDocument();
    expect(screen.getByRole('radio')).not.toBeChecked();
    expect(signButton()).toBeDisabled();
  });

  it('keeps the choice and its reason when the sign-out fails, and carries it to the next question', async () => {
    apiMock.post
      .mockRejectedValueOnce(refused(REFUSAL))
      .mockRejectedValueOnce({ response: { status: 500, data: { detail: 'The record could not be stored.' } } })
      .mockRejectedValueOnce(
        refused({
          gate: 'amendment',
          message: 'This sign-out makes a new version.',
          amends: { version: 1, report_code: null, signed_out_by: 'lab-signer', signed_out_at: '2026-11-21T09:00:00+00:00' },
          changed: false,
        }),
      )
      .mockResolvedValueOnce({ data: { version: 2 } });
    await openDialog();
    choose('Inconclusive');
    fireEvent.change(screen.getByRole('textbox', { name: /Reason/ }), { target: { value: 'Too little DNA.' } });
    fireEvent.click(signButton());
    expect(await screen.findByRole('alert')).toHaveTextContent('The record could not be stored.');
    expect(screen.getByRole('radio', { name: 'Inconclusive' })).toBeChecked();

    fireEvent.click(signButton());
    await screen.findByRole('dialog', { name: 'Reason for a new version' });
    fireEvent.click(screen.getByRole('radio', { name: /^Other/ }));
    fireEvent.change(screen.getByRole('textbox', { name: /Reason/ }), { target: { value: 'Asked by the clinician.' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sign out the new version' }));

    await waitFor(() => expect(apiMock.post).toHaveBeenCalledTimes(4));
    expect(lastBody()).toMatchObject({
      outcome: { code: 'inconclusive', reason: 'Too little DNA.', concerns_fingerprint: SHOWN },
      amendment: { version: 1, category: 'other', reason: 'Asked by the clinician.' },
    });
  });
});
