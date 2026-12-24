import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import SmallVariantResults from '../SmallVariantResults';
import StructuralVariantResults from '../StructuralVariantResults';
import api from '../../../lib/api';
import { saveBlob } from '../../../lib/saveBlob';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { smallVariant, structuralVariant } from '../../../test/variants';

vi.mock('../../../lib/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));
vi.mock('../../../lib/saveBlob', () => ({ saveBlob: vi.fn(), saveUrl: vi.fn() }));

// The export is the server's file: the page saves the response body as it came, under a name
// made from the page's stem, and every click is one request (the server audits each one).
const CSV = 'Chromosome,Position,Note\r\n1,1000,"a ""quoted"", comma"\r\n';
const apiGet = api.get as unknown as ReturnType<typeof vi.fn>;
const savedBlob = saveBlob as unknown as ReturnType<typeof vi.fn>;

const exportCalls = () => apiGet.mock.calls.filter(([url]) => String(url).includes('/export'));

const mockExport = (headers: Record<string, string> = {}) =>
  apiGet.mockImplementation((url: string) =>
    Promise.resolve(String(url).includes('/export') ? { data: CSV, headers } : { data: {} }),
  );

const download = async () => {
  await userEvent.setup().click(await screen.findByRole('button', { name: 'Download CSV' }));
  await waitFor(() => expect(savedBlob).toHaveBeenCalledTimes(1));
  const [blob, filename] = savedBlob.mock.calls[0] as [Blob, string];
  return { filename, type: blob.type, text: await blob.text() };
};

const wrap = (ui: React.ReactElement) =>
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );

const smallResults = (props: Partial<React.ComponentProps<typeof SmallVariantResults>> = {}) =>
  wrap(
    <SmallVariantResults
      familyId="FAM1"
      listPage="small-variants"
      locationSearch=""
      members={[]}
      onPageChange={vi.fn()}
      page={1}
      requestQueryString="min_qual=30&gene=BRCA2"
      tags={[]}
      totalPages={1}
      onToggleReviewTag={vi.fn()}
      onSaveReview={vi.fn()}
      data={{
        variants: [smallVariant({ id: '1-1000-C-T', chr: '1', start: 1000, end: 1000, type: 'SNV' })],
        total: 1,
        total_is_estimated: false,
        count_limit: null,
        gene_name_notes: [],
      }}
      {...props}
    />,
  );

const svResults = (props: Partial<React.ComponentProps<typeof StructuralVariantResults>> = {}) =>
  wrap(
    <StructuralVariantResults
      familyId="FAM1"
      filteredTotal={1}
      linkSearch=""
      listedAnalysis={null}
      members={[]}
      onPageChange={vi.fn()}
      overallTotal={1}
      page={1}
      tags={[]}
      totalPages={1}
      variants={[structuralVariant({ id: '2-100-200-DEL', chr: '2', start: 100, end: 200, type: 'DEL' })]}
      listSort={{ sort: null, onSort: vi.fn() }}
      {...props}
    />,
  );

beforeEach(() => {
  vi.clearAllMocks();
  mockExport();
});

describe('Download CSV of the family small-variant list', () => {
  it('saves the server file as it came, under the family name, after one export request', async () => {
    smallResults();
    expect(await download()).toEqual({
      filename: 'family-FAM1-small-variants.csv',
      type: 'text/csv',
      text: CSV,
    });
    expect(exportCalls()).toEqual([
      ['/families/FAM1/small-variants/export?min_qual=30&gene=BRCA2', { responseType: 'blob' }],
    ]);
  });

  it('exports the target the NIPT page names instead', async () => {
    smallResults({
      csvExport: { path: '/families/FAM1/nipt/variants/export?x=1', filenameStem: 'family-FAM1-nipt-variants' },
    });
    expect((await download()).filename).toBe('family-FAM1-nipt-variants.csv');
    expect(exportCalls()).toEqual([['/families/FAM1/nipt/variants/export?x=1', { responseType: 'blob' }]]);
  });

  it('names a file cut at its cap and says so', async () => {
    mockExport({
      'x-coga-export-truncated': 'true',
      'x-coga-export-truncated-reason': 'row-limit',
      'x-coga-export-rows': '5000',
      'x-coga-export-limit': '5000',
    });
    smallResults();
    expect((await download()).filename).toBe('family-FAM1-small-variants-TRUNCATED-first-5000.csv');
    expect((await screen.findByRole('alert')).textContent).toBe(
      'The export was capped at 5,000 rows — the filtered result is larger, so the file is incomplete. Narrow the filters to export everything.',
    );
  });

  it('says it could not export, saving nothing', async () => {
    apiGet.mockImplementation((url: string) =>
      String(url).includes('/export') ? Promise.reject(new Error('boom')) : Promise.resolve({ data: {} }),
    );
    smallResults();
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Download CSV' }));
    expect(await screen.findByText('Could not export variants. Try narrowing your filters and retry.')).toBeTruthy();
    expect(savedBlob).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Download CSV' })).toBeEnabled();
  });

  it('is disabled without results', async () => {
    smallResults({ data: undefined });
    expect(await screen.findByRole('button', { name: 'Download CSV' })).toBeDisabled();
  });
});

describe('Download CSV of the family SV list', () => {
  it('saves the server file as it came after one export request with the list search', async () => {
    svResults({ linkSearch: '?type=DEL' });
    expect(await download()).toEqual({
      filename: 'family-FAM1-structural-variants.csv',
      type: 'text/csv',
      text: CSV,
    });
    expect(exportCalls()).toEqual([
      ['/families/FAM1/structural-variants/export?type=DEL', { responseType: 'blob' }],
    ]);
  });

  it('adds the project to the export, after the search or alone', async () => {
    svResults({ projectId: 'p-1' });
    await download();
    expect(exportCalls()).toEqual([
      ['/families/FAM1/structural-variants/export?project_id=p-1', { responseType: 'blob' }],
    ]);
  });

  it('adds the project after the search with an ampersand', async () => {
    svResults({ projectId: 'p-1', linkSearch: '?type=DEL' });
    await download();
    expect(exportCalls()[0][0]).toBe('/families/FAM1/structural-variants/export?type=DEL&project_id=p-1');
  });

  it('names a partial-search file and says so', async () => {
    mockExport({ 'x-coga-export-truncated': 'true', 'x-coga-export-truncated-reason': 'candidate-limit' });
    svResults();
    expect((await download()).filename).toBe('family-FAM1-structural-variants-TRUNCATED-partial-search.csv');
    expect((await screen.findByRole('alert')).textContent).toContain('its candidate limit was reached');
  });

  it('says it could not export, saving nothing', async () => {
    apiGet.mockImplementation((url: string) =>
      String(url).includes('/export') ? Promise.reject(new Error('boom')) : Promise.resolve({ data: {} }),
    );
    svResults();
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Download CSV' }));
    expect(
      await screen.findByText('Could not export structural variants. Try narrowing your filters and retry.'),
    ).toBeTruthy();
    expect(savedBlob).not.toHaveBeenCalled();
  });

  it('is disabled without variants', async () => {
    svResults({ variants: [] });
    expect(await screen.findByRole('button', { name: 'Download CSV' })).toBeDisabled();
  });

  it('clears a stale export error banner when the filter query changes', async () => {
    apiGet.mockImplementation((url: string) =>
      String(url).includes('/export') ? Promise.reject(new Error('boom')) : Promise.resolve({ data: {} }),
    );
    const view = svResults({ linkSearch: '?type=DEL' });
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Download CSV' }));
    expect(
      await screen.findByText('Could not export structural variants. Try narrowing your filters and retry.'),
    ).toBeInTheDocument();

    const queryClient = createTestQueryClient();
    view.rerender(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>
          <StructuralVariantResults
            familyId="FAM1"
            filteredTotal={1}
            linkSearch="?type=DUP"
            listedAnalysis={null}
            members={[]}
            onPageChange={vi.fn()}
            overallTotal={1}
            page={1}
            tags={[]}
            totalPages={1}
            variants={[structuralVariant({ id: '2-100-200-DEL', chr: '2', start: 100, end: 200, type: 'DEL' })]}
            listSort={{ sort: null, onSort: vi.fn() }}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await waitFor(() =>
      expect(
        screen.queryByText('Could not export structural variants. Try narrowing your filters and retry.'),
      ).not.toBeInTheDocument(),
    );
  });
});
