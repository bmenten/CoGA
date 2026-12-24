import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import FamilyCaseControls from '../FamilyCaseControls';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { requestedFor } from '../../../test/requestedPanel';

const apiMock = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: apiMock }));

const EPILEPSY = requestedFor('long_read_wgs');
const CARDIO = requestedFor('long_read_wgs', { panel_id: 'cardio-1', name: 'Cardiomyopathy', version: 1, gene_count: 80 });
const FAMILY = {
  family_id: 'F1',
  requests: [],
  requested_panels: [EPILEPSY],
  pedigree: '',
  members: [{ sample_id: 'PROBAND', role: 'proband' }],
  projects: [],
  metadata: { analyses: ['long_read_wgs'] },
  purpose: 'patient',
  case_version: 'case-v1',
};

/** Family F1 as the server holds it, `record` over FAMILY. */
const holding = (record: object) =>
  apiMock.get.mockImplementation((url: string) => {
    if (url === '/families/F1') return Promise.resolve({ data: { ...FAMILY, ...record } });
    if (url === '/panels') {
      return Promise.resolve({ data: [EPILEPSY, CARDIO].map(({ panel_id, name }) => ({ id: panel_id, name })) });
    }
    return Promise.resolve({ data: [] });
  });

const renderControls = () =>
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <FamilyCaseControls familyId="F1" />
    </QueryClientProvider>,
  );
const panels = (name = 'Requested panels') => screen.findByRole('group', { name });

// The top card's requested panels (REQ-DIAG-018).
describe('the requested panels in the top card', () => {
  beforeEach(() => {
    apiMock.get.mockReset();
    apiMock.put.mockReset();
    holding({});
  });

  it('adds a panel to those the page showed, and removes one', async () => {
    renderControls();
    const group = await panels();
    expect(group).toHaveTextContent('Epilepsy (version 3, 412 genes)');
    // The list of panels is read when someone adds one, not by every family page.
    expect(apiMock.get.mock.calls.some(([url]) => url === '/panels')).toBe(false);

    fireEvent.click(within(group).getByRole('button', { name: 'Requested panels: add a panel' }));
    const choice = await within(group).findByRole('combobox', { name: 'Requested panels: add one' });
    expect(choice).toHaveFocus();
    expect(await within(choice).findByRole('option', { name: 'Cardiomyopathy' })).toBeInTheDocument();
    expect(within(choice).queryByRole('option', { name: 'Epilepsy' })).not.toBeInTheDocument();
    const saved = { ...FAMILY, requested_panels: [EPILEPSY, CARDIO] };
    holding(saved);
    apiMock.put.mockResolvedValueOnce({ data: saved });
    fireEvent.change(choice, { target: { value: 'cardio-1' } });
    await waitFor(() =>
      expect(apiMock.put).toHaveBeenCalledWith('/families/F1/requested-panels', {
        analysis: 'long_read_wgs',
        panel_ids: ['epilepsy-1', 'cardio-1'],
        replaces: ['epilepsy-1'],
      }),
    );
    const remove = await screen.findByRole('button', { name: 'Remove the requested panel Cardiomyopathy' });
    await waitFor(() => expect(remove).toBeEnabled());

    apiMock.put.mockResolvedValueOnce({ data: FAMILY });
    holding({});
    fireEvent.click(remove);
    await waitFor(() =>
      expect(apiMock.put).toHaveBeenLastCalledWith('/families/F1/requested-panels', {
        analysis: 'long_read_wgs',
        panel_ids: ['epilepsy-1'],
        replaces: ['epilepsy-1', 'cardio-1'],
      }),
    );
  });

  it('shows what a colleague set meanwhile, and why the save was refused', async () => {
    renderControls();
    const remove = await screen.findByRole('button', { name: 'Remove the requested panel Epilepsy' });
    const detail = 'The requested panels of this analysis were changed after you opened them; your change was not saved.';
    apiMock.put.mockRejectedValueOnce({ response: { status: 409, data: { detail } } });
    holding({ requested_panels: [CARDIO] });
    fireEvent.click(remove);
    expect(await screen.findByRole('status')).toHaveTextContent(detail);
    await waitFor(async () => expect(await panels()).toHaveTextContent('Cardiomyopathy (version 1, 80 genes)'));
    expect(await panels()).not.toHaveTextContent('Epilepsy');
  });

  it('gives each analysis of a family of several its own', async () => {
    holding({ metadata: { analyses: ['long_read_wgs', 'short_read_wgs'] } });
    renderControls();
    expect(await panels('Requested panels, Long-read WGS')).toHaveTextContent('Epilepsy');
    expect(await panels('Requested panels, Short-read WGS')).toHaveTextContent('None');
  });

  it('offers no second panel on a carrier screen, which is read on one', async () => {
    const analyses = ['expanded_carrier_screening'];
    holding({ metadata: { analyses }, requested_panels: [requestedFor(analyses[0])] });
    const { unmount } = renderControls();
    expect(within(await panels()).queryByRole('button', { name: /add a panel/ })).not.toBeInTheDocument();
    unmount();
    holding({ metadata: { analyses }, requested_panels: [] });
    renderControls();
    expect(within(await panels()).getByRole('button', { name: /add a panel/ })).toBeInTheDocument();
  });

  it('lets a reader change none, and asks none of a PGT', async () => {
    holding({ read_only: true });
    const { unmount } = renderControls();
    const group = await panels();
    expect(group).toHaveTextContent('Epilepsy (version 3, 412 genes)');
    expect(within(group).queryByRole('button')).not.toBeInTheDocument();
    unmount();

    holding({ metadata: { analyses: ['pgt'] }, requested_panels: [] });
    renderControls();
    await screen.findByRole('textbox', { name: 'Request' });
    expect(screen.queryByRole('group', { name: 'Requested panels' })).not.toBeInTheDocument();
  });
});
