// Handing an analysis over for sign-out on its live report: the preview of what the sign-out will
// ask to acknowledge, the submission, its state (waiting, changed since, sent back with the
// reason) and the return, which a supervisor alone is offered.
import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import SignoutHandover from '../SignoutHandover';
import { useReportSignouts } from '../reportSignoutQueries';
import type { SignoutSubmissionOut } from '../../../lib/apiSchema.generated';
import { knownPathogenic } from '../../../test/knownPathogenic';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { NOTHING_SIGNED_OUT } from '../../../test/reportSignouts';

const apiMock = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: apiMock }));

const QC = { gate: 'sample_qc' as const, message: 'Sample QC failed.', details: ['PROBAND: recorded female, genotypes male'], findings: [] };
const SUBMITTED: SignoutSubmissionOut = {
  analysis_type: 'pgt',
  submitted_by: 'analyst',
  submitted_at: '2026-12-22T09:00:00Z',
  concerns: [QC],
  changed_at: null,
  returned_by: null,
  returned_at: null,
  return_reason: null,
};

let submissions: SignoutSubmissionOut[];
let preview: () => Promise<unknown>;

// As the live report draws it (`useLiveReportSignOut`): from the family's sign-out record.
const Report = ({ canSubmit = true, canSignOut = false }: { canSubmit?: boolean; canSignOut?: boolean }) => {
  const { data } = useReportSignouts('FAM 1');
  if (!data) return null;
  return (
    <SignoutHandover
      familyId="FAM 1"
      analysis="pgt"
      submission={data.submissions[0] ?? null}
      canSubmit={canSubmit}
      canSignOut={canSignOut}
    />
  );
};
const show = (props: React.ComponentProps<typeof Report> = {}) =>
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <Report {...props} />
    </QueryClientProvider>,
  );
const section = () => screen.findByRole('region', { name: 'Sign-out hand-over' });

beforeEach(() => {
  submissions = [];
  preview = () => Promise.resolve({ data: { analysis_type: 'pgt', concerns: [QC] } });
  apiMock.get.mockReset().mockImplementation((url: string) => {
    if (url === '/families/FAM%201/report/sign-outs') return Promise.resolve({ data: { ...NOTHING_SIGNED_OUT, submissions } });
    if (url === '/families/FAM%201/report/sign-out-preview?analysis_type=pgt') return preview();
    throw new Error(`unexpected ${url}`);
  });
  apiMock.post.mockReset().mockImplementation(async () => {
    submissions = [SUBMITTED];
    return { data: null };
  });
});

describe('SignoutHandover', () => {
  it('lists what the sign-out will ask before it submits, then shows the analysis waiting', async () => {
    show();
    fireEvent.click(within(await section()).getByRole('button', { name: 'Submit for sign-out' }));
    const dialog = await screen.findByRole('dialog', { name: 'Submit for sign-out' });
    expect(await within(dialog).findByText('PROBAND: recorded female, genotypes male')).toBeInTheDocument();
    expect(apiMock.post).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Submit for sign-out' }));
    expect(await screen.findByText('Waiting for sign-out.')).toBeInTheDocument();
    expect(apiMock.post).toHaveBeenCalledWith('/families/FAM%201/report/submission', { analysis_type: 'pgt' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(await section()).toHaveTextContent('Submitted by analyst on 2026-12-22 09:00 UTC.');
    // An analyst is not offered the return.
    expect(screen.queryByRole('button', { name: 'Send back' })).not.toBeInTheDocument();
  });

  it('names the findings whose review is not finished, each a link to it', async () => {
    const finding = {
      kind: 'small_variant' as const,
      key: '1-100-A-G',
      gene: 'SYNG1',
      reasons: ['clinvar_pathogenic' as const],
      status: null,
      samples: [],
      known_pathogenic: [knownPathogenic()],
      conclusion: null,
    };
    const unreviewed = { gate: 'unreviewed_findings' as const, message: '1 finding.', details: [], findings: [finding] };
    submissions = [{ ...SUBMITTED, concerns: [QC, unreviewed] }];
    show();
    const listed = within(await section()).getByRole('list', { name: 'Unfinished reviews', hidden: true });
    expect(within(listed).getByRole('link', { hidden: true })).toHaveTextContent('SYNG1 1-100-A-G (small variant): PROBAND 0/1');
  });

  it('says when there is nothing to acknowledge', async () => {
    preview = () => Promise.resolve({ data: { analysis_type: 'pgt', concerns: [] } });
    show();
    fireEvent.click(within(await section()).getByRole('button', { name: 'Submit for sign-out' }));
    expect(await screen.findByText('The sign-out’s checks find nothing to acknowledge.')).toBeInTheDocument();
  });

  it.each([
    ['import_in_progress', 'An import of this family runs.'],
    [
      'pgt_relatives_unread',
      'A relative’s haplotypes are still being read, so an embryo’s result may still change. Try again in a moment.',
    ],
  ])('does not submit what the sign-out would refuse (%s), and says why', async (gate, message) => {
    preview = () => Promise.reject({ response: { status: 409, data: { detail: { gate, message } } } });
    show();
    fireEvent.click(within(await section()).getByRole('button', { name: 'Submit for sign-out' }));
    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(message);
    expect(within(dialog).getByRole('button', { name: 'Submit for sign-out' })).toBeDisabled();
  });

  it('shows who may not submit the state alone', async () => {
    submissions = [SUBMITTED];
    show({ canSubmit: false });
    expect(await section()).toHaveTextContent('Waiting for sign-out.');
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('marks an analysis that changed since it was submitted', async () => {
    submissions = [{ ...SUBMITTED, changed_at: '2026-12-22T10:30:00Z' }];
    show();
    expect(await section()).toHaveTextContent('⚠ Changed since submitted, last on 2026-12-22 10:30 UTC.');
  });

  it('has a supervisor send it back with a reason, which the report then shows', async () => {
    submissions = [SUBMITTED];
    show({ canSignOut: true });
    fireEvent.click(within(await section()).getByRole('button', { name: 'Send back' }));
    const dialog = screen.getByRole('dialog', { name: 'Send back' });
    const send = within(dialog).getByRole('button', { name: 'Send back' });
    fireEvent.change(within(dialog).getByLabelText('Reason (required)'), { target: { value: '   ' } });
    expect(send).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText('Reason (required)'), { target: { value: ' Confirm it first. ' } });
    apiMock.post.mockImplementation(async () => {
      submissions = [
        { ...SUBMITTED, returned_by: 'supervisor', returned_at: '2026-12-22T11:00:00Z', return_reason: 'Confirm it first.' },
      ];
      return { data: null };
    });
    fireEvent.click(send);
    await waitFor(() =>
      expect(screen.getByText('Sent back by supervisor on 2026-12-22 11:00 UTC: Confirm it first.')).toBeInTheDocument(),
    );
    expect(apiMock.post).toHaveBeenCalledWith('/families/FAM%201/report/submission/return', {
      analysis_type: 'pgt',
      reason: 'Confirm it first.',
    });
    expect(screen.queryByRole('button', { name: 'Send back' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Submit again' })).toBeEnabled();
  });

  it('keeps the reason when it could not be sent back', async () => {
    submissions = [SUBMITTED];
    show({ canSignOut: true });
    fireEvent.click(within(await section()).getByRole('button', { name: 'Send back' }));
    apiMock.post.mockRejectedValue({ response: { status: 409, data: { detail: 'This analysis does not wait for sign-out.' } } });
    fireEvent.change(screen.getByLabelText('Reason (required)'), { target: { value: 'Not ready.' } });
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Send back' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('This analysis does not wait for sign-out.');
    expect(screen.getByLabelText('Reason (required)')).toHaveValue('Not ready.');
  });
});
