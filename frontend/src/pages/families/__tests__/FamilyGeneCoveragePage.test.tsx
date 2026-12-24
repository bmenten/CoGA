import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { FamilyGeneCoverageOut, GeneCoverageGeneOut } from '../../../lib/apiSchema.generated';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { requestedFor } from '../../../test/requestedPanel';
import FamilyGeneCoveragePage from '../FamilyGeneCoveragePage';

// Which genes of a panel each member was read deep enough in (REQ-QC-008): the page lists what the
// server answers, in its order, says what a status rests on, and reads another panel on request.

const apiMock = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: apiMock }));

const family = {
  family_id: 'F1',
  requests: [], requested_panels: [],
  pedigree: '',
  members: [
    { sample_id: 'PROBAND', role: 'proband' },
    { sample_id: 'MOTHER', role: 'mother' },
    { sample_id: 'FATHER1', role: 'father' },
  ],
  projects: [],
  metadata: {},
  case_version: 'case-v1',
};

const gene = (name: string, overrides: Partial<GeneCoverageGeneOut> = {}): GeneCoverageGeneOut => ({
  gene: name,
  samples: [
    { sample_id: 'PROBAND', status: 'partly', mean: 21.5, lowest: 14, measured_percent: 80 },
    { sample_id: 'MOTHER', status: 'assessed', mean: 31, lowest: 28, measured_percent: 100 },
  ],
  pathogenic_in: [],
  other_methods: [],
  ...overrides,
});

const coverage = (overrides: Partial<FamilyGeneCoverageOut> = {}): FamilyGeneCoverageOut => ({
  limits: { assessed_from: 20, not_assessed_below: 10, assessed_profile: 'long_read_wgs', not_assessed_profile: null },
  panels: ['Panel A version 2'],
  missing_panels: [],
  gene_count: 1200,
  samples: [
    { sample_id: 'PROBAND', file: 'PROBAND.regions.bed.gz', region_length: 500, assessed: 1197, partly: 2, not_assessed: 1 },
    { sample_id: 'MOTHER', file: 'MOTHER.regions.bed.gz', region_length: 500, assessed: 1200, partly: 0, not_assessed: 0 },
  ],
  without_depth: ['FATHER1'],
  genes: [
    gene('GENEB', {
      pathogenic_in: ['MOTHER'],
      other_methods: [{ method: 'repeats', read_in: [], no_result_in: ['PROBAND', 'MOTHER'] }],
    }),
    gene('GENEA', {
      samples: [
        { sample_id: 'PROBAND', status: 'not_assessed', mean: null, lowest: null, measured_percent: 0 },
        { sample_id: 'MOTHER', status: 'assessed', mean: 31, lowest: 28, measured_percent: 100 },
      ],
      other_methods: [
        { method: 'paraphase', read_in: ['PROBAND', 'MOTHER'], no_result_in: [] },
        { method: 'repeats', read_in: ['PROBAND'], no_result_in: ['MOTHER'] },
      ],
    }),
  ],
  ...overrides,
});

let answered: FamilyGeneCoverageOut | Error;

const Location = () => <output data-testid="search">{useLocation().search}</output>;

const renderPage = (search = '') =>
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <MemoryRouter initialEntries={[`/families/F1/gene-coverage${search}`]}>
        <Routes>
          <Route path="/families/:familyId/gene-coverage" element={<FamilyGeneCoveragePage />} />
        </Routes>
        <Location />
      </MemoryRouter>
    </QueryClientProvider>,
  );

const table = () => screen.findByRole('table', { name: 'Genes and how deep each member was read' });

/** What the page asked of the endpoint, the header's presence check left out. */
const asked = () =>
  apiMock.get.mock.calls.filter(([url]) => url === '/families/F1/gene-coverage').map(([, config]) => config.params);

describe('FamilyGeneCoveragePage', () => {
  beforeEach(() => {
    answered = coverage();
    apiMock.get.mockReset();
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') return Promise.resolve({ data: family });
      if (url === '/panels') return Promise.resolve({ data: [{ id: 'panel-a', name: 'Panel A' }, { id: 'panel-b', name: 'Panel B' }] });
      if (url.startsWith('/families/F1/gene-coverage')) {
        return answered instanceof Error ? Promise.reject(answered) : Promise.resolve({ data: answered });
      }
      return Promise.resolve({ data: [] });
    });
  });

  it("lists each gene's status and depth per member, in the server's order", async () => {
    renderPage();
    const rows = within(await table()).getAllByRole('row').slice(1);
    expect(rows.map((row) => within(row).getAllByRole('cell').map((cell) => cell.textContent))).toEqual([
      [
        'GENEB',
        'partly assessed lowest 14x, mean 21.5x, 80% of its exons measured',
        'assessed lowest 28x, mean 31x',
        // The catalogue alone says nothing of an answer: the family has no repeat result here.
        'MOTHER carries a (likely) pathogenic variantNo repeat result for PROBAND and MOTHER.',
      ],
      [
        'GENEA',
        'not assessed no region measured',
        'assessed lowest 28x, mean 31x',
        'Also read by Paraphase.Also read by the repeat caller in PROBAND. No repeat result for MOTHER.',
      ],
    ]);
    expect(screen.getByRole('link', { name: 'GENEB' })).toHaveAttribute('href', expect.stringContaining('GENEB'));
  });

  it('says of which panels, against which depths, for whom and from which file', async () => {
    renderPage();
    await table();
    expect(
      screen.getByText(/every region at 20x or more \(set in QC profile long_read_wgs\).*no region at 10x or more \(provisional\)/),
    ).toHaveTextContent(/^The genes of Panel A version 2\. .*does not rule a variant out/);
    expect(screen.getByText(/of 1,200 genes, 1,197 assessed, 2 partly, 1 not assessed/)).toHaveTextContent(
      'Read from PROBAND.regions.bed.gz, in regions of about 500 bases',
    );
    expect(screen.getByText('No depth per gene was delivered for FATHER1.')).toBeInTheDocument();
    // The page's own link in the row of analyses.
    expect(screen.getByRole('link', { name: 'Gene coverage' })).toHaveAttribute('aria-current', 'page');
  });

  it('reads the chosen panel, kept in the URL, and the fully assessed genes on request', async () => {
    renderPage('?view=1');
    await table();
    expect(asked()).toEqual([{}]);

    await screen.findByRole('option', { name: 'Panel B' });
    fireEvent.change(screen.getByRole('combobox', { name: 'Genes of' }), { target: { value: 'panel-b' } });
    await waitFor(() => expect(asked()).toContainEqual({ panel_id: 'panel-b' }));
    expect(screen.getByTestId('search')).toHaveTextContent('?view=1&panel_id=panel-b');

    fireEvent.click(screen.getByRole('checkbox', { name: 'Fully assessed genes too' }));
    await waitFor(() => expect(asked()).toContainEqual({ panel_id: 'panel-b', include_assessed: 'true' }));

    // Back to every panel the analysis applied.
    fireEvent.change(screen.getByRole('combobox', { name: 'Genes of' }), { target: { value: '' } });
    await waitFor(() => expect(asked()).toContainEqual({ include_assessed: 'true' }));
    expect(screen.getByTestId('search')).toHaveTextContent('?view=1');
  });

  it('finds a gene, and draws a long list a part at a time', async () => {
    answered = coverage({ genes: Array.from({ length: 301 }, (_, index) => gene(`GENE${index}`)) });
    renderPage();
    expect(within(await table()).getAllByRole('row')).toHaveLength(301);
    fireEvent.click(screen.getByRole('button', { name: 'Show all 301 genes' }));
    expect(within(await table()).getAllByRole('row')).toHaveLength(302);

    fireEvent.change(screen.getByRole('searchbox', { name: 'Find a gene' }), { target: { value: 'gene300' } });
    expect(within(await table()).getAllByRole('row')).toHaveLength(2);
    fireEvent.change(screen.getByRole('searchbox', { name: 'Find a gene' }), { target: { value: 'nothing' } });
    expect(screen.getByText('No gene matches the search.')).toBeInTheDocument();
  });

  it.each([
    [{ gene_count: 0, panels: [], genes: [] }, 'This analysis applied no gene panel yet: choose one above.'],
    [{ genes: [] }, 'Every gene was fully assessed in every member.'],
    [
      { missing_panels: ['Panel C version 1'] },
      'CoGA no longer holds the genes of Panel C version 1: they are not read here.',
    ],
  ])('says so when there is nothing to list or a panel is gone (%#)', async (overrides, said) => {
    answered = coverage(overrides);
    renderPage();
    expect(await screen.findByText(said)).toBeInTheDocument();
  });

  it('names the panels requested for the analysis before every other', async () => {
    const answer = apiMock.get.getMockImplementation()!;
    apiMock.get.mockImplementation((url: string, config?: unknown) =>
      url === '/families/F1'
        ? Promise.resolve({ data: { ...family, requested_panels: [requestedFor(null, { panel_id: 'panel-b', name: 'Panel B' })] } })
        : answer(url, config),
    );
    renderPage();
    const choice = await screen.findByRole('combobox', { name: 'Genes of' });
    const requested = await within(choice).findByRole('group', { name: 'Requested panels' });
    expect(within(requested).getByRole('option')).toHaveTextContent('Panel B');
    await waitFor(() =>
      expect(within(choice).getAllByRole('option').map((option) => option.textContent)).toEqual([
        'Panel B',
        'Every panel this analysis applied',
        'Panel A',
      ]),
    );
  });

  it('claims nothing about any gene when no member has a depth', async () => {
    answered = coverage({ samples: [], genes: [], without_depth: ['PROBAND', 'MOTHER', 'FATHER1'] });
    renderPage();
    expect(await screen.findByText('No depth per gene was delivered for PROBAND, MOTHER and FATHER1.')).toBeInTheDocument();
    expect(screen.queryByText(/fully assessed in every member/)).not.toBeInTheDocument();
  });

  it('says the coverage could not be loaded, never that every gene was assessed', async () => {
    answered = new Error('network');
    renderPage();
    expect(await screen.findByText(/Could not load the gene coverage/)).toBeInTheDocument();
    expect(screen.queryByText(/fully assessed in every member/)).not.toBeInTheDocument();
  });
});
