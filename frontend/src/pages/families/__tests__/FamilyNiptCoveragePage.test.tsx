// The plasma's on-target coverage page, opened from the NIPT page (REQ-NIPT-006): the genes
// below the target depth, where a fetal variant can be missed, and those above it, each with
// its targets; and of the genes that pass, those with a target below the depth this plasma's
// fetal reads need.

import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import FamilyNiptCoveragePage from '../FamilyNiptCoveragePage';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import {
  INCOMPLETE_IMPORT_METADATA,
  findAssemblyScopeBanner,
  findImportIncompleteBanner,
  offScopeProject,
} from '../../../test/familyPageBanners';

const apiMock = vi.hoisted(() => ({
  get: vi.fn(),
}));

vi.mock('../../../lib/api', () => ({
  default: apiMock,
}));

const target = (gene: string, start: number, mean: number, covered = 100) => ({
  chr: '7',
  start,
  end: start + 100,
  gene,
  attribute: `${gene};NM_1.1;ENST1;ENSE1;${start / 1000}`,
  mean,
  median: mean,
  min: covered < 100 ? 0 : mean,
  proportion_covered: covered,
});

const TARGET_COVERAGE = {
  targets: 7,
  median_mean: 950,
  q05_mean: 250,
  below_critical: 1,
  below_advisory: 2,
  zero_mean: 0,
  incomplete: 1,
  critical_mean_depth: 300,
  advisory_mean_depth: 1000,
  genes: [
    { gene: 'GENEA', targets: 3, weak_targets: 1, min_mean: 250, mean_of_means: 800, weak: [target('GENEA', 2000, 250)] },
    { gene: 'GENEZ', targets: 0, weak_targets: 0, min_mean: null, mean_of_means: null, weak: [] },
    { gene: 'GENEC', targets: 2, weak_targets: 0, min_mean: 1100, mean_of_means: 1200, weak: [] },
    { gene: 'GENEB', targets: 2, weak_targets: 0, min_mean: 900, mean_of_means: 1000, weak: [] },
  ],
};

const COVERAGE = {
  family_id: 'NIPT001',
  overall_median_on_target: null,
  target_region_count: 0,
  per_region: [],
  min_depth: 20,
  min_covered_fraction: 0.9,
  low_coverage_regions: [],
  targets: TARGET_COVERAGE,
};

const GENEA_TARGETS = {
  family_id: 'NIPT001',
  gene: 'GENEA',
  critical_mean_depth: 300,
  targets: [
    { ...target('GENEA', 1000, 1200), weak: false },
    { ...target('GENEA', 2000, 250), weak: true },
    { ...target('GENEA', 3000, 900, 97.5), weak: true },
  ],
};

// GENEB's two targets pass the target depth; the first is below a fetal-read depth of 1000x.
const GENEB_TARGETS = {
  family_id: 'NIPT001',
  gene: 'GENEB',
  critical_mean_depth: 300,
  targets: [
    { ...target('GENEB', 1000, 900), weak: false },
    { ...target('GENEB', 2000, 1100), weak: false },
  ],
};

const FAMILY = { family_id: 'NIPT001', members: [], metadata: { analyses: ['monogenic_nipt'] } };

// The coverage as the endpoint counts it against a fetal-read depth of 1000x: GENEA's weak
// target and one of GENEB's two passing targets (lowest mean 900x) are below it.
const THIN_COVERAGE = {
  ...COVERAGE,
  targets: {
    ...TARGET_COVERAGE,
    fetal_read_depth: 1000,
    below_fetal_read_depth: 2,
    genes: TARGET_COVERAGE.genes.map((gene) => ({
      ...gene,
      below_fetal_read_depth: { GENEA: 1, GENEB: 1 }[gene.gene] ?? 0,
    })),
  },
};

// The summary of the pregnancy's NIPT, of which the page reads the fetal-read depth alone.
const summaryWithDepth = (fetalReadDepth: number | null) => ({
  qc: { target_coverage: { fetal_read_depth: fetalReadDepth } },
});

const SUMMARY_FAILURE = () => Promise.reject(Object.assign(new Error('HTTP 500'), { response: { status: 500 } }));

// `summary` answers the summary request: a summary, or a function that fails it.
const respond = (coverage: unknown, summary: unknown = summaryWithDepth(null)) =>
  apiMock.get.mockImplementation((url: string, config?: { params?: Record<string, string> }) => {
    if (url === '/families/NIPT001') return Promise.resolve({ data: FAMILY });
    if (url === '/families/NIPT001/nipt/summary') {
      return typeof summary === 'function' ? summary() : Promise.resolve({ data: summary });
    }
    if (url === '/families/NIPT001/nipt/coverage') return Promise.resolve({ data: coverage });
    if (url === '/families/NIPT001/nipt/coverage/targets') {
      return Promise.resolve({ data: config?.params?.gene === 'GENEB' ? GENEB_TARGETS : GENEA_TARGETS });
    }
    if (url === '/panels') return Promise.resolve({ data: [{ id: 'panel-1', name: 'Skeletal dysplasia', version: 3 }] });
    return Promise.resolve({ data: [] });
  });

const renderPage = (
  entry: string | { pathname: string; search?: string; state?: unknown },
  queryClient = createTestQueryClient(),
) =>
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[entry]}>
        <Routes>
          <Route path="/families/:familyId/nipt/coverage" element={<FamilyNiptCoveragePage />} />
          <Route path="/families/:familyId/nipt" element={<p>NIPT page</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );

describe('FamilyNiptCoveragePage', () => {
  beforeEach(() => {
    apiMock.get.mockReset();
  });

  it('lists the genes below and above target over the NIPT search’s genes', async () => {
    respond(COVERAGE);
    renderPage('/families/NIPT001/nipt/coverage?project_id=project-1&panel_id=panel-1&gene=GENEZ');

    expect(await screen.findByRole('heading', { name: 'On-target coverage · Family NIPT001' })).toBeInTheDocument();
    // Every gene in scope, the passing ones too, of the NIPT page's panel and genes.
    expect(apiMock.get).toHaveBeenCalledWith('/families/NIPT001/nipt/coverage', {
      params: { all_genes: 'true', project_id: 'project-1', panel_id: 'panel-1', gene: 'GENEZ' },
    });
    expect(
      await screen.findByText('The genes of the NIPT search: gene panel Skeletal dysplasia (version 3) and gene GENEZ.'),
    ).toBeInTheDocument();

    const below = screen.getByRole('table', { name: 'Genes below target' });
    const belowRows = within(below).getAllByRole('row').slice(1);
    expect(belowRows.map((row) => within(row).getAllByRole('cell')[0].textContent)).toEqual(['GENEA', 'GENEZ']);
    // A selected gene the panel does not capture is below target too: nothing covers it.
    expect(within(belowRows[1]).getByText('not a target')).toBeInTheDocument();

    const above = screen.getByRole('table', { name: 'Genes above target' });
    const aboveRows = within(above).getAllByRole('row').slice(1);
    // Alphabetical.
    expect(aboveRows.map((row) => within(row).getAllByRole('cell')[0].textContent)).toEqual(['GENEB', 'GENEC']);
    // Without a fetal-read depth of the plasma, no gene is said to be too thin for it.
    expect(screen.queryByText(/too thin at this fetal fraction/i)).not.toBeInTheDocument();
  });

  it('lists apart the passing genes with a target below the depth this plasma’s fetal reads need', async () => {
    respond(THIN_COVERAGE, summaryWithDepth(1000));
    renderPage('/families/NIPT001/nipt/coverage?analysis=monogenic_nipt%3AZW1');

    expect(await screen.findByRole('heading', { name: 'On-target coverage · Family NIPT001' })).toBeInTheDocument();
    // The summary of the pregnancy the link names gives the depth, which the coverage is counted against.
    expect(apiMock.get).toHaveBeenCalledWith('/families/NIPT001/nipt/summary', {
      params: { analysis: 'monogenic_nipt:ZW1' },
    });
    expect(apiMock.get).toHaveBeenCalledWith('/families/NIPT001/nipt/coverage', {
      params: { all_genes: 'true', analysis: 'monogenic_nipt:ZW1', fetal_read_depth: '1000' },
    });
    // Never counted without the depth first: one coverage request, after the summary.
    expect(apiMock.get.mock.calls.filter(([url]) => url === '/families/NIPT001/nipt/coverage')).toHaveLength(1);

    expect(screen.getByText('targets below 1000x, too thin at this fetal fraction').previousSibling).toHaveTextContent('2');

    const geneRows = (name: string) =>
      within(screen.getByRole('table', { name }))
        .getAllByRole('row')
        .slice(1)
        .map((row) => within(row).getAllByRole('cell').map((cell) => cell.textContent));
    // GENEB passes the target depth with a target below 1000x: too thin, not above target.
    expect(geneRows('Genes too thin at this fetal fraction')).toEqual([['GENEB', '2', '1', '900x', '1000x']]);
    expect(geneRows('Genes above target')).toEqual([['GENEC', '2', '1100x', '1200x']]);
    // A gene below target says how many of its targets are below the plasma's depth too.
    expect(geneRows('Genes below target')).toEqual([
      ['GENEA', '3', '1', '1', '250x', '800x'],
      ['GENEZ', 'not a target', '—', '—', '—', '—'],
    ]);
    expect(
      screen.getByText(/with a target below 1000x, the depth that gives the QC gate's expected fetal reads/),
    ).toBeInTheDocument();
    // Above target is above both depths: the higher one is named.
    expect(screen.getByText(/Genes whose every target reaches 1000x and is covered/)).toBeInTheDocument();
  });

  // A gene's targets say which of them put it in the section: the thin one is marked, not "above".
  it('marks in a gene’s targets the one too thin at this fetal fraction', async () => {
    respond(THIN_COVERAGE, summaryWithDepth(1000));
    renderPage('/families/NIPT001/nipt/coverage');

    const thin = await screen.findByRole('table', { name: 'Genes too thin at this fetal fraction' });
    fireEvent.click(within(thin).getByRole('button', { name: 'GENEB' }));

    const rows = within(await screen.findByRole('table', { name: 'Targets of GENEB' })).getAllByRole('row').slice(1);
    expect(within(rows[0]).getByText('below 1000x · too thin at this fetal fraction')).toBeInTheDocument();
    expect(within(rows[1]).getByText('above')).toBeInTheDocument();

    // A weak target keeps its own reason, and a passing one at 1200x stays above.
    fireEvent.click(screen.getByRole('button', { name: 'GENEA' }));
    const weakRows = within(await screen.findByRole('table', { name: 'Targets of GENEA' })).getAllByRole('row').slice(1);
    expect(within(weakRows[0]).getByText('above')).toBeInTheDocument();
    expect(within(weakRows[1]).getByText('below · mean below 300x')).toBeInTheDocument();
  });

  // A summary that failed gives no depth: said, never read as no gene too thin.
  it('says the plasma’s depth could not be read, and shows the coverage without it', async () => {
    respond(COVERAGE, SUMMARY_FAILURE);
    renderPage('/families/NIPT001/nipt/coverage');

    expect(
      await screen.findByText(/Could not load the depth this plasma's fetal reads need — this is not an empty result/),
    ).toHaveTextContent('The targets too thin at this fetal fraction are not counted.');
    expect(apiMock.get).toHaveBeenCalledWith('/families/NIPT001/nipt/coverage', { params: { all_genes: 'true' } });
    expect(screen.getByRole('table', { name: 'Genes below target' })).toBeInTheDocument();
    expect(screen.queryByRole('table', { name: 'Genes too thin at this fetal fraction' })).not.toBeInTheDocument();
  });

  // The summary the NIPT page read is still held when its reload fails: its depth is applied,
  // and nothing says the thin targets are not counted.
  it('keeps the depth of a summary it holds when reading it again fails', async () => {
    const queryClient = createTestQueryClient();
    const summaryKey = ['family', 'NIPT001', 'nipt', 'summary', 'monogenic_nipt'];
    queryClient.setQueryData(summaryKey, summaryWithDepth(1000));
    respond(THIN_COVERAGE, SUMMARY_FAILURE);
    renderPage('/families/NIPT001/nipt/coverage', queryClient);

    expect(await screen.findByRole('table', { name: 'Genes too thin at this fetal fraction' })).toBeInTheDocument();
    await waitFor(() => expect(queryClient.getQueryState(summaryKey)?.status).toBe('error'));
    expect(apiMock.get).toHaveBeenCalledWith('/families/NIPT001/nipt/coverage', {
      params: { all_genes: 'true', fetal_read_depth: '1000' },
    });
    expect(screen.queryByText(/Could not load the depth this plasma's fetal reads need/)).not.toBeInTheDocument();
  });

  it('opens a gene to its targets, each above or below target and why', async () => {
    respond(COVERAGE);
    renderPage('/families/NIPT001/nipt/coverage?project_id=project-1');

    const toggle = await screen.findByRole('button', { name: 'GENEA' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');

    const targets = await screen.findByRole('table', { name: 'Targets of GENEA' });
    expect(apiMock.get).toHaveBeenCalledWith('/families/NIPT001/nipt/coverage/targets', {
      params: { gene: 'GENEA', project_id: 'project-1' },
    });
    const rows = within(targets).getAllByRole('row').slice(1);
    expect(rows).toHaveLength(3);
    // BED coordinates: the first base is start + 1. The exon is the attribute's last field.
    expect(within(rows[0]).getByText('7:1,001-1,100')).toBeInTheDocument();
    expect(within(rows[0]).getAllByRole('cell')[0]).toHaveTextContent('1');
    expect(within(rows[0]).getByText('above')).toBeInTheDocument();
    expect(within(rows[1]).getByText('below · mean below 300x')).toBeInTheDocument();
    expect(within(rows[2]).getByText('below · 97.5% covered')).toBeInTheDocument();

    fireEvent.click(toggle);
    expect(screen.queryByRole('table', { name: 'Targets of GENEA' })).not.toBeInTheDocument();
  });

  it('finds a gene in either table', async () => {
    respond(COVERAGE);
    renderPage('/families/NIPT001/nipt/coverage');

    expect(await screen.findByText('Every gene of the capture panel: no gene panel or gene was chosen on the NIPT page.')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Find a gene'), { target: { value: 'geneb' } });
    expect(screen.getByText('No gene below target matches the search.')).toBeInTheDocument();
    const above = screen.getByRole('table', { name: 'Genes above target' });
    expect(within(above).getAllByRole('row')).toHaveLength(2);
    expect(within(above).getByText('GENEB')).toBeInTheDocument();
  });

  it('goes back to the NIPT page as it was left', async () => {
    respond(COVERAGE);
    renderPage({
      pathname: '/families/NIPT001/nipt/coverage',
      search: '?panel_id=panel-1',
      state: { from: '/families/NIPT001/nipt?panel_id=panel-1&page=2' },
    });

    expect(await screen.findByRole('link', { name: 'Back to NIPT' })).toHaveAttribute(
      'href',
      '/families/NIPT001/nipt?panel_id=panel-1&page=2',
    );
  });

  it('goes back to the NIPT page when opened directly', async () => {
    respond(COVERAGE);
    renderPage('/families/NIPT001/nipt/coverage');

    expect(await screen.findByRole('link', { name: 'Back to NIPT' })).toHaveAttribute('href', '/families/NIPT001/nipt');
  });

  it('splits the coverage track’s regions without a target table', async () => {
    respond({
      ...COVERAGE,
      targets: null,
      overall_median_on_target: 120,
      target_region_count: 2,
      per_region: [
        { label: 'BRCA1', chr: '17', start: 100, end: 200, median_coverage: 118, covered_bases: 100, target_bases: 100 },
        { label: 'ARID1B', chr: '6', start: 100, end: 200, median_coverage: 8, covered_bases: 100, target_bases: 100 },
      ],
      low_coverage_regions: [
        { label: 'ARID1B', chr: '6', median_coverage: 8, covered_fraction: 1, reason: 'low_depth' },
      ],
      coverage_notes: ['CFDNA1: the coverage BED does not declare whether it holds read depth or a log2 ratio; it is not read as depth.'],
      gene_name_notes: [{ text: 'BRCC1 is another name of BRCA1: the search reads BRCA1.', warning: false }],
    });
    renderPage('/families/NIPT001/nipt/coverage');

    const below = await screen.findByRole('table', { name: 'Regions below target' });
    // A coverage track of the plasma's the check did not read as depth is named, with why.
    expect(screen.getByRole('note', { name: 'Coverage tracks not read as depth' })).toHaveTextContent(
      'CFDNA1: the coverage BED does not declare whether it holds read depth or a log2 ratio; it is not read as depth.',
    );
    expect(screen.getByRole('note', { name: 'Gene names read' })).toHaveTextContent('the search reads BRCA1');
    expect(within(below).getByText('ARID1B')).toBeInTheDocument();
    expect(within(below).getByText('below · 8x median')).toBeInTheDocument();
    const above = screen.getByRole('table', { name: 'Regions above target' });
    expect(within(above).getByText('BRCA1')).toBeInTheDocument();
  });

  // Read for a partly imported family, or one on an assembly outside the validated scope,
  // the coverage must not pass for that of a complete, validated one.
  it('warns in its header that the import is incomplete and the assembly is not validated', async () => {
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/NIPT001') {
        return Promise.resolve({
          data: {
            family_id: 'NIPT001',
            members: [],
            projects: ['project-1'],
            metadata: { analyses: ['monogenic_nipt'], ...INCOMPLETE_IMPORT_METADATA },
          },
        });
      }
      if (url === '/projects/summaries') return Promise.resolve({ data: [offScopeProject('project-1')] });
      if (url === '/families/NIPT001/nipt/coverage') return Promise.resolve({ data: COVERAGE });
      return Promise.resolve({ data: [] });
    });
    renderPage('/families/NIPT001/nipt/coverage?project_id=project-1');

    const header = (
      await screen.findByRole('heading', { name: 'On-target coverage · Family NIPT001' })
    ).closest('.page-top-card');
    expect(header).toContainElement(await findImportIncompleteBanner());
    expect(header).toContainElement(await findAssemblyScopeBanner());
    expect(screen.getByRole('table', { name: 'Genes below target' })).toBeInTheDocument();
  });

  // Without the family record it is not known whether its import is complete: the page says
  // the family could not be loaded, as the NIPT page does, rather than showing the coverage.
  it('says the family could not be loaded, not the coverage without its warnings', async () => {
    apiMock.get.mockImplementation((url: string) =>
      url === '/families/NIPT001'
        ? Promise.reject(Object.assign(new Error('HTTP 500'), { response: { status: 500 } }))
        : url === '/families/NIPT001/nipt/coverage'
          ? Promise.resolve({ data: COVERAGE })
          : Promise.resolve({ data: [] }),
    );
    renderPage('/families/NIPT001/nipt/coverage');

    expect(await screen.findByRole('heading', { name: 'Family could not be loaded' })).toBeInTheDocument();
    expect(screen.queryByRole('table', { name: 'Genes below target' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });

  // A failed request is said as such, never as a page without weak genes.
  it('says the coverage could not be loaded', async () => {
    apiMock.get.mockImplementation((url: string) =>
      url === '/families/NIPT001/nipt/coverage'
        ? Promise.reject(Object.assign(new Error('HTTP 500'), { response: { status: 500 } }))
        : Promise.resolve({ data: url === '/families/NIPT001' ? FAMILY : [] }),
    );
    renderPage('/families/NIPT001/nipt/coverage');

    expect(await screen.findByText(/Could not load the coverage — this is not an empty result/)).toBeInTheDocument();
    expect(screen.queryByText(/Below target/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });
});
