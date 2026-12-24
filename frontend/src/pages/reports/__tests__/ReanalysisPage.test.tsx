// The re-analysis signals after sign-out: a project's signed analyses with a small variant
// CoGA's current ClinVar release classifies otherwise than its signed version saw, each linked
// to that signed version (B10); the variants nobody reviewed that ClinVar classifies pathogenic since,
// the recessive carriers and those outside the signed panels apart; and the variants in genes linked
// to a disease since, searched a batch of analyses at a time. Read only, and never shown empty for a
// request that failed.
import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import ReanalysisPage from '../ReanalysisPage';
import { createTestQueryClient } from '../../../test/createTestQueryClient';

const apiMock = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('../../../lib/api', () => ({ default: apiMock }));

const PROJECTS = [
  { id: 'p-1', name: 'Rare disease' },
  { id: 'p-2', name: 'NIPT' },
];
const value = (classification: string, release: string, stars = 1) => ({
  alt: 'A',
  status: 'in_release',
  release,
  classification,
  review_status: 'criteria provided, single submitter',
  stars,
  included_only: false,
  conditions: [],
  conflicting: [],
  variation_id: null,
});
const LIST = {
  project_id: 'p-1',
  releases: { GRCh38: '2026-11-22' },
  items: [
    {
      family_id: 'FAM 1',
      analysis: 'long_read_wgs',
      version: 2,
      signed_out_at: '2026-11-16T09:00:00Z',
      report_code: '7KQM2X-2-4PHT',
      variant_id: '1-100-G-A',
      reported: true,
      classification: 'VUS - class 3',
      clinvar_coga_frozen: [value('Uncertain_significance', '2026-11-15')],
      clinvar_coga_now: [value('Likely_pathogenic', '2026-11-22')],
    },
  ],
};

const NEW_PATHOGENIC = {
  project_id: 'p-1',
  releases: { GRCh38: '2026-11-22' },
  items: [
    {
      family_id: 'FAM 1',
      analysis: 'long_read_wgs',
      version: 2,
      signed_out_at: '2026-11-16T09:00:00Z',
      report_code: '7KQM2X-2-4PHT',
      variant_id: '1-300-G-A',
      genes: ['SYNG1'],
      carriers: [{ sample_id: 'PROBAND', genotype: '0/1' }],
      failed_filters: [] as string[],
      clinvar_release_signed: '2026-11-15' as string | null,
      clinvar_coga: value('Pathogenic', '2026-11-22', 2),
      pathogenic_since: '2026-11-22',
      recessive_carrier: false,
    },
  ],
  off_panel: [] as { family_id: string; analysis: string | null; version: number; alleles: number }[],
};
const NONE_NEW = { ...NEW_PATHOGENIC, items: [] };

const CANDIDATE = {
  family_id: 'FAM 1',
  analysis: 'long_read_wgs' as string | null,
  version: 2,
  signed_out_at: '2026-11-16T09:00:00Z',
  report_code: '7KQM2X-2-4PHT',
  gene: 'SYNNEW',
  variant_id: '2-500-G-A',
  consequence: 'missense_variant',
  hgvsc: 'ENST1.1:c.1G>A',
  hgvsp: null as string | null,
  inheritance: ['de_novo'],
  carriers: [{ sample_id: 'PROBAND', genotype: '0/1' }],
};
const SEARCHED = {
  project_id: 'p-1',
  mendeliome: { version: 4, monarch_release: '2026-12-01', created_at: '2026-12-02T09:00:00Z' } as object | null,
  analyses: 1,
  next: null as number | null,
  genes: [{ symbol: 'SYNNEW', diseases: ['Synthetic disorder'], inheritance: ['AD'] }],
  items: [CANDIDATE],
  svs_not_read: [] as string[],
};
const NO_NEW_GENE = { ...SEARCHED, analyses: 0, genes: [], items: [] };

type Page = { params: { offset: number } };

const respond = (
  list: unknown,
  newPathogenic: unknown = NONE_NEW,
  newGenes: (offset: number) => unknown = () => NO_NEW_GENE,
) =>
  apiMock.get.mockImplementation(async (path: string, config?: Page) => {
    if (path === '/projects/p-1/new-gene-candidates') return { data: newGenes(config!.params.offset) };
    if (path === '/projects/summaries') return { data: PROJECTS };
    if (path === '/projects/p-1/clinvar-reanalysis') return { data: list };
    if (path === '/projects/p-1/clinvar-new-pathogenic') return { data: newPathogenic };
    throw new Error(`unexpected ${path}`);
  });

const renderAt = (path: string) =>
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/reanalysis" element={<ReanalysisPage />} />
          <Route path="/families/:familyId/report" element={<p>The signed version</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );

describe('ReanalysisPage', () => {
  beforeEach(() => {
    apiMock.get.mockReset();
  });

  it('lists a chosen project’s reclassified variants, each linked to its signed version', async () => {
    respond(LIST);
    renderAt('/reanalysis');

    await screen.findByRole('option', { name: 'Rare disease' });
    fireEvent.change(screen.getByLabelText('Project'), { target: { value: 'p-1' } });

    const list = await screen.findByRole('region', { name: 'ClinVar reclassifications' });
    expect(list).toHaveTextContent('Read against ClinVar 2026-11-22 for GRCh38.');
    expect(within(list).getAllByRole('columnheader').map((header) => header.textContent)).toContain('ClinVar as signed');
    const row = within(list).getAllByRole('row')[1];
    expect(row).toHaveTextContent('FAM 1 (Long-read WGS)');
    expect(row).toHaveTextContent('Version 2, 2026-11-16 09:00 UTC · 7KQM2X-2-4PHT');
    expect(row).toHaveTextContent('1-100-G-AReportedVUS - class 3');
    expect(row).toHaveTextContent('Uncertain significance ★☆☆☆ (2026-11-15)');
    expect(row).toHaveTextContent('Likely pathogenic ★☆☆☆ (2026-11-22)');
    const open = within(row).getByRole('link', { name: 'Version 2' });
    expect(open).toHaveAttribute('href', '/families/FAM%201/report?version=2');
    fireEvent.click(open);
    expect(await screen.findByText('The signed version')).toBeInTheDocument();
  });

  it('says so when no signed analysis has a reclassified variant', async () => {
    respond({ ...LIST, items: [] });
    renderAt('/reanalysis?project=p-1');

    expect(
      await screen.findByText('No signed analysis of this project has a variant that the current release classifies otherwise.'),
    ).toBeInTheDocument();
    expect(screen.getByLabelText('Project')).toHaveValue('p-1');
  });

  it('names an assembly without a release', async () => {
    respond({ ...LIST, releases: { GRCh38: null }, items: [] });
    renderAt('/reanalysis?project=p-1');

    expect(await screen.findByText(/^Read against no ClinVar release for GRCh38\./)).toBeInTheDocument();
  });

  it('says a failed list could not be loaded, never that it is empty', async () => {
    apiMock.get.mockImplementation(async (path: string) => {
      if (path === '/projects/summaries') return { data: PROJECTS };
      throw { response: { status: 500, data: { detail: 'The server failed.' } } };
    });
    renderAt('/reanalysis?project=p-1');

    expect(await screen.findByText(/Could not load the ClinVar reclassifications — this is not an empty result/)).toBeInTheDocument();
    expect(await screen.findByText(/Could not load the newly pathogenic variants — this is not an empty result/)).toBeInTheDocument();
    expect(screen.queryByText(/No signed analysis/)).not.toBeInTheDocument();
    expect(screen.queryByText(/None in the signed analyses/)).not.toBeInTheDocument();
  });

  it('lists the variants nobody reviewed that became pathogenic, each linked to the variants of its gene', async () => {
    respond(LIST, NEW_PATHOGENIC);
    renderAt('/reanalysis?project=p-1');

    const row = within(await screen.findByRole('table', { name: 'Newly pathogenic variants' })).getAllByRole('row')[1];
    expect(row).toHaveTextContent('FAM 1 (Long-read WGS)');
    expect(row).toHaveTextContent('Version 2, 2026-11-16 09:00 UTC · 7KQM2X-2-4PHT');
    expect(row).toHaveTextContent('1-300-G-ASYNG1PROBAND 0/1Pathogenic ★★☆☆2026-11-22 (signed with 2026-11-15)');
    expect(row).not.toHaveTextContent('Filter');
    expect(within(row).getByRole('link', { name: 'SYNG1' })).toHaveAttribute(
      'href',
      '/families/FAM%201/small-variants?gene=SYNG1&project_id=p-1&analysis=long_read_wgs',
    );
    expect(screen.queryByRole('table', { name: 'Carriers of one recessive variant' })).not.toBeInTheDocument();
    expect(screen.queryByRole('table', { name: 'Outside the signed gene panels' })).not.toBeInTheDocument();
  });

  it('keeps the recessive carriers and those outside the signed panels apart', async () => {
    const [item] = NEW_PATHOGENIC.items;
    respond(LIST, {
      ...NEW_PATHOGENIC,
      items: [
        { ...item, analysis: null, failed_filters: ['LowQual'], clinvar_release_signed: null, recessive_carrier: true },
      ],
      off_panel: [{ family_id: 'FAM2', analysis: null, version: 1, alleles: 3 }],
    });
    renderAt('/reanalysis?project=p-1');

    const row = within(await screen.findByRole('table', { name: 'Carriers of one recessive variant' })).getAllByRole('row')[1];
    expect(row).toHaveTextContent('⚠ Filter: LowQual');
    expect(row).toHaveTextContent('2026-11-22 (signed with no ClinVar release)');
    expect(screen.getByText('None but the recessive carriers below.')).toBeInTheDocument();
    expect(screen.queryByRole('table', { name: 'Newly pathogenic variants' })).not.toBeInTheDocument();
    const outside = within(screen.getByRole('table', { name: 'Outside the signed gene panels' })).getAllByRole('row')[1];
    expect(outside).toHaveTextContent('FAM2Version 13');
  });

  it('says so when no variant became pathogenic', async () => {
    respond(LIST);
    renderAt('/reanalysis?project=p-1');

    expect(
      await screen.findByText('None in the signed analyses of this project, within the gene panels they were signed with.'),
    ).toBeInTheDocument();
  });

  const newGenes = () => screen.findByRole('region', { name: 'In genes linked to a disease since' });

  it('lists the variants in newly linked genes, asking for the next analyses until it has them all', async () => {
    const offsets: number[] = [];
    respond(LIST, NONE_NEW, (offset) => {
      offsets.push(offset);
      return offset === 0
        ? { ...SEARCHED, analyses: 21, next: 20 }
        : {
            ...SEARCHED,
            analyses: 21,
            genes: [{ symbol: 'SYNREC', diseases: ['Another disorder'], inheritance: [] }],
            items: [
              { ...CANDIDATE, family_id: 'FAM2', analysis: null, gene: 'SYNREC', inheritance: ['compound_het', 'de_novo'] },
            ],
          };
    });
    renderAt('/reanalysis?project=p-1');

    const list = await newGenes();
    expect(
      await within(list).findByText('Searched every analysis signed before Mendeliome version 4 (Monarch 2026-12-01): 21.'),
    ).toBeInTheDocument();
    expect(offsets).toEqual([0, 20]);
    const [, first, second] = within(list).getAllByRole('row');
    expect(first).toHaveTextContent('FAM 1 (Long-read WGS)');
    expect(first).toHaveTextContent('Synthetic disorderAD');
    expect(first).toHaveTextContent('2-500-G-Ac.1G>Amissense variantde novoPROBAND 0/1');
    expect(within(first).getByRole('link', { name: 'SYNNEW' })).toHaveAttribute(
      'href',
      '/families/FAM%201/small-variants?gene=SYNNEW&project_id=p-1&analysis=long_read_wgs',
    );
    expect(second).toHaveTextContent('FAM2');
    expect(second).toHaveTextContent('Another disorderInheritance not curated');
    expect(second).toHaveTextContent('compound heterozygous, de novo');
  });

  it('says what it searched when no variant is found, and when there is nothing to search', async () => {
    respond(LIST, NONE_NEW, () => ({ ...SEARCHED, genes: [], items: [] }));
    const { unmount } = renderAt('/reanalysis?project=p-1');
    expect(await screen.findByText('None of them holds such a variant.')).toBeInTheDocument();
    unmount();

    respond(LIST);
    const second = renderAt('/reanalysis?project=p-1');
    expect(await screen.findByText(/holds no gene that was not in it when/)).toBeInTheDocument();
    expect(screen.queryByText('None of them holds such a variant.')).not.toBeInTheDocument();
    second.unmount();

    respond(LIST, NONE_NEW, () => ({ ...NO_NEW_GENE, mendeliome: null }));
    renderAt('/reanalysis?project=p-1');
    expect(await screen.findByText(/CoGA holds no Mendeliome to compare with/)).toBeInTheDocument();
  });

  it('names the families whose pairs with a structural variant are missing', async () => {
    respond(LIST, NONE_NEW, (offset) =>
      offset === 0
        ? { ...SEARCHED, analyses: 21, next: 20, svs_not_read: ['FAM 1'] }
        : { ...SEARCHED, analyses: 21, genes: [], items: [], svs_not_read: ['FAM 1', 'FAM2'] },
    );
    const { unmount } = renderAt('/reanalysis?project=p-1');
    expect(await screen.findByText(/The structural variants of FAM 1, FAM2 could not be read/)).toBeInTheDocument();
    unmount();

    respond(LIST, NONE_NEW, () => SEARCHED);
    renderAt('/reanalysis?project=p-1');
    expect(await screen.findByRole('link', { name: 'SYNNEW' })).toBeInTheDocument();
    expect(screen.queryByText(/could not be read/)).not.toBeInTheDocument();
  });

  it('keeps what it found when a later batch fails, says how far it got and goes on from there', async () => {
    let failing = true;
    respond(LIST, NONE_NEW, (offset) => {
      if (offset === 0) return { ...SEARCHED, analyses: 21, next: 20 };
      if (failing) throw new Error('down');
      return { ...SEARCHED, analyses: 21, genes: [], items: [] };
    });
    renderAt('/reanalysis?project=p-1');

    const list = await newGenes();
    expect(await within(list).findByRole('alert')).toHaveTextContent('the variants in newly linked genes');
    expect(within(list).getByRole('status')).toHaveTextContent('Searched 20 of 21 signed analyses…');
    expect(within(list).getAllByRole('row')).toHaveLength(2);

    failing = false;
    fireEvent.click(within(list).getByRole('button', { name: /retry|try again/i }));
    expect(await within(list).findByText(/^Searched every analysis signed before/)).toBeInTheDocument();
    expect(within(list).queryByRole('alert')).not.toBeInTheDocument();
    expect(within(list).getAllByRole('row')).toHaveLength(2);
  });
});
