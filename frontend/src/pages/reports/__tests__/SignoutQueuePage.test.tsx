// The sign-out queue: what waits and what was sent back, each linked to the live report that signs
// its analysis out; never shown empty for a request that failed.
import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import SignoutQueuePage from '../SignoutQueuePage';
import type { SignoutQueueItemOut } from '../../../lib/apiSchema.generated';
import { createTestQueryClient } from '../../../test/createTestQueryClient';

const apiMock = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: apiMock }));

const WAITING: SignoutQueueItemOut = {
  family_id: 'FAM/1',
  analysis_type: 'pgt',
  submitted_by: 'analyst',
  submitted_at: '2026-12-20T09:00:00Z',
  concerns: [{ gate: 'sample_qc', message: 'Sample QC failed.', details: [], findings: [] }],
  changed_at: '2026-12-21T08:00:00Z',
  returned_by: null,
  returned_at: null,
  return_reason: null,
};
const RETURNED: SignoutQueueItemOut = {
  ...WAITING,
  family_id: 'FAM2',
  analysis_type: 'monogenic_nipt:ZW1',
  concerns: [],
  changed_at: null,
  returned_by: 'supervisor',
  returned_at: '2026-12-21T10:00:00Z',
  return_reason: 'Confirm it first.',
};

const show = () =>
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <MemoryRouter>
        <SignoutQueuePage />
      </MemoryRouter>
    </QueryClientProvider>,
  );

describe('SignoutQueuePage', () => {
  beforeEach(() => {
    apiMock.get.mockReset();
  });

  it('lists what waits apart from what was sent back, each on the report that signs it out', async () => {
    apiMock.get.mockResolvedValue({
      data: { items: [WAITING, RETURNED, { ...WAITING, family_id: 'FAM3', analysis_type: null, changed_at: null }] },
    });
    show();
    const waiting = await screen.findByRole('region', { name: 'Waiting for sign-out' });
    expect(apiMock.get).toHaveBeenCalledWith('/sign-out-queue');
    const [, first, second] = within(waiting).getAllByRole('row');
    expect(first).toHaveTextContent('2026-12-20 09:00 UTC by analyst⚠ 2026-12-21 08:00 UTCSample QC failed.');
    expect(within(first).getByRole('link', { name: 'FAM/1' })).toHaveAttribute(
      'href',
      '/families/FAM%2F1/report?view=live&analysis=pgt',
    );
    expect(second).toHaveTextContent('Whole family');
    expect(within(second).getByRole('link', { name: 'FAM3' })).toHaveAttribute('href', '/families/FAM3/report?view=live');
    const returned = screen.getByRole('region', { name: 'Sent back' });
    expect(returned).toHaveTextContent('2026-12-21 10:00 UTC by supervisor: Confirm it first.');
    expect(within(returned).getByRole('link', { name: 'FAM2' })).toHaveAttribute(
      'href',
      '/families/FAM2/nipt/report?analysis=monogenic_nipt%3AZW1',
    );
  });

  it('says when nothing waits', async () => {
    apiMock.get.mockResolvedValue({ data: { items: [] } });
    show();
    expect(await screen.findByText('No analysis waits for sign-out.')).toBeInTheDocument();
    expect(screen.getByText('No analysis was sent back.')).toBeInTheDocument();
  });

  it('says the queue could not be read, and reads it again', async () => {
    apiMock.get.mockRejectedValueOnce({ response: { status: 500, data: {} } });
    show();
    const retry = await screen.findByRole('button', { name: /retry/i });
    expect(screen.queryByText('No analysis waits for sign-out.')).not.toBeInTheDocument();
    apiMock.get.mockResolvedValue({ data: { items: [WAITING] } });
    fireEvent.click(retry);
    expect(await screen.findByRole('link', { name: 'FAM/1' })).toBeInTheDocument();
  });
});
