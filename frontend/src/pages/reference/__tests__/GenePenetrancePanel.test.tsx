import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi, type Mock } from 'vitest';

import GenePenetrancePanel from '../GenePenetrancePanel';
import api from '../../../lib/api';
import type {
  GenePenetranceListOut,
  GenePenetranceLoadJobOut,
} from '../../../lib/apiSchema.generated';
import { createTestQueryClient } from '../../../test/createTestQueryClient';

vi.mock('../../../lib/api', () => ({
  default: {
    get: vi.fn(),
    post: vi.fn(),
  },
}));

const LIST: GenePenetranceListOut = {
  id: 'list-1',
  loaded_at: '2026-11-30T04:10:00Z',
  loaded_by: 'gene-penetrance-weekly',
  hpo_release: '2026-09-01',
  hpo_annotation_version: '2026-09-02',
  hpo_phenotype_sha256: 'a'.repeat(64),
  hpo_genes_to_disease_sha256: 'b'.repeat(64),
  panelapp_read_at: '2026-11-30T04:09:00Z',
  panelapp_entries: 32_793,
  content_sha256: 'c'.repeat(64),
  hpo_genes: 1,
  panelapp_genes: 1,
  genes: [
    {
      gene_symbol: 'PENA',
      hgnc_id: null,
      hpo_diseases: [{ id: 'OMIM:100001', name: 'Disorder one', association: 'MENDELIAN' }],
      panelapp_panels: [],
    },
    {
      gene_symbol: 'PENB',
      hgnc_id: 'HGNC:2',
      hpo_diseases: [],
      panelapp_panels: [{ id: 7, name: 'Panel seven', version: '2.3' }],
    },
  ],
};

const job = (
  id: string,
  status: GenePenetranceLoadJobOut['status'],
  extra: Partial<GenePenetranceLoadJobOut> = {},
): GenePenetranceLoadJobOut => ({
  _id: id,
  status,
  requested_by: 'lab.admin@example.org',
  requested_at: '2026-11-30T10:00:00Z',
  started_at: '2026-11-30T10:00:01Z',
  completed_at: status === 'running' ? null : '2026-11-30T10:06:00Z',
  hpo_release: '2026-09-01',
  panelapp_entries_read: 0,
  panelapp_entries_total: null,
  list_id: null,
  error: null,
  ...extra,
});

const serve = (jobs: GenePenetranceLoadJobOut[], current: GenePenetranceListOut | null, weeklyLoad = true) => {
  (api.get as unknown as Mock).mockImplementation((url: string) =>
    url === '/admin/gene-penetrance/status'
      ? Promise.resolve({
          data: {
            weekly_load: weeklyLoad,
            active_job: jobs.find((entry) => entry.status === 'queued' || entry.status === 'running') ?? null,
            recent_jobs: jobs,
            current,
          },
        })
      : Promise.reject(new Error(`unexpected ${url}`)),
  );
};

const renderPanel = () =>
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <GenePenetrancePanel />
    </QueryClientProvider>,
  );

describe('GenePenetrancePanel', () => {
  beforeEach(() => {
    vi.resetAllMocks();
  });

  it('shows the current list, what it read of each source, and its genes', async () => {
    serve([job('job-1', 'completed', { list_id: 'list-1' })], LIST);
    renderPanel();

    const panel = await screen.findByRole('region', { name: 'Genes with incomplete penetrance' });
    const [, summary] = within(panel).getAllByRole('row');
    expect(summary).toHaveTextContent('by gene-penetrance-weekly');
    expect(summary).toHaveTextContent('release 2026-09-01 (annotations 2026-09-02) · 1 genes');
    expect(summary).toHaveTextContent('32,793 entries · 1 genes');
    const genes = within(panel).getByRole('table', { name: 'Genes of the current gene penetrance list' });
    const [, pena, penb] = within(genes).getAllByRole('row');
    expect(pena).toHaveTextContent('PENADisorder one (OMIM:100001)—');
    expect(penb).toHaveTextContent('PENB—Panel seven v2.3');
  });

  it('loads the list once confirmed', async () => {
    serve([], null);
    (api.post as unknown as Mock).mockResolvedValue({ data: job('job-1', 'queued') });
    renderPanel();

    expect(await screen.findByText('none loaded yet')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Load the gene penetrance list' }));
    expect(await screen.findByText(/Load the gene penetrance list now\?/)).toHaveTextContent(
      'each source names at least half the genes it named in the current list',
    );
    expect(api.post).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Load' }));

    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/admin/gene-penetrance/load'));
    expect(await screen.findByText('Started the load of the gene penetrance list.')).toBeInTheDocument();
  });

  it('shows how far a running load has come, and offers no second one', async () => {
    serve([job('job-2', 'running', { panelapp_entries_read: 12_000, panelapp_entries_total: 32_793 })], LIST);
    renderPanel();

    expect(await screen.findByLabelText('Gene penetrance load in progress')).toHaveTextContent(
      'Loading the gene penetrance list: HPO 2026-09-01 read, 12,000 of 32,793 PanelApp entries read. The ' +
        'current list stays until the load has read both sources and checked them.',
    );
    expect(screen.getByRole('button', { name: 'Load the gene penetrance list' })).toBeDisabled();
  });

  it.each([
    ['refused', 'was refused', 'PanelApp names 1 genes with incomplete penetrance, fewer than half of the 100.'],
    ['failed', 'failed', 'HPO or PanelApp could not be read (ConnectError).'],
  ] as const)('says that the newest load was %s, and why', async (status, said, reason) => {
    serve([job('job-2', status, { error: reason }), job('job-1', 'completed', { list_id: 'list-1' })], LIST);
    renderPanel();

    const shown = await screen.findByLabelText('Unsuccessful gene penetrance load');
    expect(shown).toHaveTextContent(`The newest load ${said}`);
    expect(shown).toHaveTextContent(reason);
  });

  it('says whether CoGA loads the list itself each week', async () => {
    serve([], LIST, false);
    const { unmount } = renderPanel();
    expect(await screen.findByText(/The list is loaded only when an administrator loads it here/)).toBeInTheDocument();
    unmount();

    serve([job('job-1', 'unchanged', { list_id: 'list-1' })], LIST, true);
    renderPanel();
    expect(await screen.findByText(/CoGA loads the list once a week/)).toHaveTextContent(
      'stores nothing and is tried again the next day',
    );
    expect(screen.queryByLabelText('Unsuccessful gene penetrance load')).not.toBeInTheDocument();
  });
});
