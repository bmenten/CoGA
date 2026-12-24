import { act, fireEvent, renderHook, screen, waitFor, within } from '@testing-library/react';
import { QueryClientProvider } from '@tanstack/react-query';
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import FamilyReportPage from '../FamilyReportPage';
import { useReportSignOut } from '../reportSignOut';
import { APP_VERSION_QUERY_KEY } from '../../../lib/appVersion';
import { segmentalLoss } from '../../../test/cniptFinding';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { NOTHING_SIGNED_OUT, servingSignouts } from '../../../test/reportSignouts';
import { renderFamilyRoute } from '../../../test/familyRoute';
import { listedSearch } from '../../../test/markedSearch';
import { pgtAnalysis, pgtEmbryo } from '../../../test/pgtAnalysis';
import { NOT_STATED, aPregnancy } from '../../../test/pregnancy';
import { NO_REQUESTED_PANELS, requestedPanel } from '../../../test/requestedPanel';
import { reviewedVariantChange } from '../../../test/reviewedVariantChange';
import {
  SIGNED_ANALYSIS,
  SIGNED_PGT_ANALYSIS,
  SIGNED_PGT_INDICATION,
  SIGNED_REPEAT_EXPANSIONS,
  SIGNED_REPEAT_EXPANSIONS_WITH_CORRECTION,
  SIGNED_STATEMENT,
} from '../../../test/signedAnalysisFixture';
import { svParentDepth, svParentOf } from '../../../test/svParents';
import { cnvDosage, cnvDosageRegion } from '../../../test/variants';
import CLASS_SHOWN_E2E from './fixtures/signedClassShownE2e';
import type {
  ClinvarCogaOut,
  ReportSnapshot,
  SnapshotCnipt,
  SnapshotNipt,
  SnapshotPackageSourceChange,
  SnapshotSampleQc,
  SnapshotStructuralEvidence,
} from '../../../lib/apiSchema.generated';

// One ALT's ClinVar in CoGA's release, as a drift entry holds it.
const clinvarIn = (classification: string, release: string): ClinvarCogaOut => ({
  alt: 'G',
  status: 'in_release',
  release,
  classification,
  review_status: null,
  stars: null,
  conditions: [],
  conflicting: [],
  variation_id: null,
  included_only: false,
});

const apiMock = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  // GET /version, the build every report footer names (TF-15 §1). Answered here for every
  // test, so each test's fake backend serves only the family.
  version: vi.fn(),
}));

vi.mock('../../../lib/api', () => ({
  default: {
    get: (...args: unknown[]) =>
      args[0] === '/version' ? apiMock.version() : servingSignouts(args[0], apiMock.get(...args)),
    post: apiMock.post,
  },
}));

const RUNNING_BUILD = { version: '0.2.0', git_sha: '0123456789abcdef' };

const GRCH38_REFERENCE = {
  speciesName: 'Homo sapiens',
  assemblyName: 'GRCh38',
  assemblyValidated: true as boolean | undefined,
  assemblyVersion: 'p14',
  projectId: undefined,
  isLoading: false,
};
const referenceMock = vi.hoisted(() => ({ value: undefined as unknown }));

vi.mock('../../../lib/reference', () => ({
  // The family header lists the family's projects by name.
  useProjectSummaries: () => ({ data: [] }),
  useFamilyReference: () => referenceMock.value,
  formatResolvedReferenceLabel: ({ assemblyName }: { assemblyName?: string }) =>
    assemblyName || 'Not linked',
}));

const reportVariant = {
  id: 'v1',
  chr: 'chr17',
  start: 43000000,
  end: 43000000,
  type: 'snv',
  ref: 'A',
  alt: 'G',
  gene: 'BRCA1',
  effect: 'missense_variant',
  hgvsc: 'c.123A>G',
  hgvsp: 'p.Lys41Arg',
  clinvar: 'Pathogenic',
  gnomad_af: 0,
  gnomad_af_unread: [],
  cadd_phred: 28.1,
  genotypes: [
    { sample: 'PROBAND', gt: '0/1' },
    { sample: 'FATHER', gt: '0/0' },
  ],
  review: {
    variant_id: 'v1',
    tags: ['report', 'acmg_class_4'],
    tag_metadata: {},
    note: 'Strong candidate for the reported phenotype.',
    acmg: {
      criteria: [
        { code: 'PM2', strength: 'moderate', accepted: true, auto_suggested: true },
        { code: 'PP3', strength: 'supporting', accepted: true, auto_suggested: true },
      ],
      point_total: 3,
      classification: 'Likely pathogenic - class 4',
    },
  },
};

/** What a request a test does not answer itself gets: nothing, in the shape the page reads. */
const emptyAnswer = (url: string) =>
  Promise.resolve({ data: url === '/families/F1/requested-panels' ? NO_REQUESTED_PANELS : [] });

const mockApi = () => {
  apiMock.get.mockImplementation((url: string) => {
    if (url === '/families/F1') {
      return Promise.resolve({
        data: {
          family_id: 'F1',
          requests: [], requested_panels: [],
          members: [
            { sample_id: 'PROBAND', role: 'proband', affected: true, sex: 'female' },
            { sample_id: 'FATHER', role: 'father', affected: false, sex: 'male' },
          ],
          projects: [],
          // The signed-in user is a supervisor who may change the family (TF-06 H15).
          can_sign_out: true,
        },
      });
    }
    if (url.startsWith('/families/F1/small-variants')) {
      return Promise.resolve({ data: { variants: [reportVariant], total: 1 } });
    }
    if (url === '/genes/profile') {
      return Promise.resolve({
        data: {
          symbol: 'BRCA1',
          display_name: 'BRCA1 DNA repair associated',
          summary: 'BRCA1 is a tumour suppressor involved in DNA double-strand break repair.',
          panels: [{ panel_id: 'p1', name: 'Hereditary cancer' }],
          extra: {
            hpo_terms: [{ hpo_id: 'HP:0003002', label: 'Breast carcinoma' }],
            gencc_assertions: [
              { disease_title: 'Breast-ovarian cancer, familial', moi_title: 'Autosomal dominant' },
            ],
          },
        },
      });
    }
    if (url === '/families/F1/hpo') {
      return Promise.resolve({
        data: [
          { sample_id: 'PROBAND', hpo_id: 'HP:0003002', label: 'Breast carcinoma', status: 'present' },
        ],
      });
    }
    if (url === '/families/F1/annotation-manifest') {
      return Promise.resolve({
        data: {
          family_id: 'F1',
          assembly: 'GRCh38',
          analyses: [
            {
              analysis_type: null,
              source: 'manual',
              recorded_at: null,
              recorded_by: null,
              modules: [
                { key: 'assembly', label: 'Reference assembly', version: 'GRCh38', detail: '2013-12-01', layer: 'reference' },
                { key: 'clinvar', label: 'ClinVar', version: '2026-05', detail: null, layer: 'pipeline' },
              ],
            },
          ],
        },
      });
    }
    if (url === '/families/F1/reviewed-variant-changes') return Promise.resolve({ data: [] });
    if (url === '/families/F1/marked-searches') return Promise.resolve({ data: [] });
    if (url === '/families/F1/requested-panels') return emptyAnswer(url);
    return Promise.resolve({ data: {} });
  });
};

const renderPage = (queryClient = createTestQueryClient(), path = '/families/F1/report') =>
  renderFamilyRoute('/families/:familyId/report', path, <FamilyReportPage />, queryClient);

const reportFooter = async () =>
  (await screen.findByText(/Report generated .* UTC/)).closest('footer') as HTMLElement;

describe('FamilyReportPage', () => {
  beforeEach(() => {
    referenceMock.value = GRCH38_REFERENCE;
    apiMock.version.mockResolvedValue({ data: RUNNING_BUILD });
  });

  it('drafts a report for each reported variant with description, criteria, gene and HPO', async () => {
    mockApi();
    renderPage();

    expect(await screen.findByRole('heading', { name: /BRCA1 c\.123A>G/ })).toBeInTheDocument();

    // Variant description prose mentions zygosity, consequence and absence from gnomAD.
    expect(screen.getAllByText(/heterozygous/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/absent from gnomAD/).length).toBeGreaterThan(0);

    // ACMG motivation writes out the accepted criteria.
    expect(screen.getByText('PM2')).toBeInTheDocument();
    expect(screen.getByText('PP3')).toBeInTheDocument();
    expect(screen.getAllByText(/Likely pathogenic - class 4/).length).toBeGreaterThan(0);

    // A class 4 or 5 that names no condition is marked, before the analysis is signed.
    expect(screen.getByText(/This class names no condition: name it in the variant’s classification/)).toBeInTheDocument();

    // Gene description and HPO overlap.
    expect(await screen.findByText(/tumour suppressor/)).toBeInTheDocument();
    expect(screen.getByText(/phenotype overlaps/)).toBeInTheDocument();
    expect(screen.getByText(/Breast carcinoma \(HP:0003002\)/)).toBeInTheDocument();

    // Analyst note surfaced.
    expect(screen.getByText(/Strong candidate for the reported phenotype\./)).toBeInTheDocument();

    // Provenance footer: a generation timestamp + the annotation/reference versions.
    expect(await screen.findByText(/Report generated .* UTC/)).toBeInTheDocument();
    expect(screen.getByText(/ClinVar 2026-05/)).toBeInTheDocument();
    expect(screen.getByText(/Reference assembly GRCh38 \(2013-12-01\)/)).toBeInTheDocument();
  });

  // TF-15 §1: the version is "in every report footer" — it was only in the sign-out block of
  // a signed report.
  it('names the reviewed variants whose data an overwrite import changed', async () => {
    mockApi();
    const answer = apiMock.get.getMockImplementation()!;
    apiMock.get.mockImplementation((url: string) =>
      url === '/families/F1/reviewed-variant-changes'
        ? Promise.resolve({ data: [reviewedVariantChange({ tags: ['report'] })] })
        : answer(url),
    );
    renderPage();

    expect(await screen.findByText('⚠ An overwrite import changed the data of 1 reviewed variant')).toBeInTheDocument();
    expect(screen.getByText(/clair3: PROBAND 0\/1 → 1\/1/)).toBeInTheDocument();
  });

  it('lists the searches marked for the analysis with their filters', async () => {
    mockApi();
    const answer = apiMock.get.getMockImplementation()!;
    apiMock.get.mockImplementation((url: string) =>
      url === '/families/F1/marked-searches'
        ? Promise.resolve({ data: [listedSearch({ filters: [{ name: 'impact', values: ['HIGH'] }] })] })
        : answer(url),
    );
    renderPage();

    const section = await screen.findByRole('region', { name: 'Marked searches' });
    expect(await within(section).findByRole('listitem')).toHaveTextContent(
      'Impact: HIGHReturned 132 variants in 87 genes; CoGA does not know which were looked at.',
    );
  });

  it('says which requested panels no marked search covers', async () => {
    mockApi();
    const answer = apiMock.get.getMockImplementation()!;
    apiMock.get.mockImplementation((url: string) =>
      url === '/families/F1/requested-panels'
        ? Promise.resolve({ data: { ...NO_REQUESTED_PANELS, panels: [requestedPanel()] } })
        : answer(url),
    );
    renderPage();

    const section = await screen.findByRole('region', { name: 'Requested gene panels' });
    expect(await within(section).findByRole('listitem')).toHaveTextContent(
      'Epilepsy, version 3, 4 genes; document P-12, version 2 Requested by analyst, 2026-12-23 09:00 UTC' +
        'No marked small-variant search covers this panel.No marked structural-variant search covers this panel.',
    );
  });

  describe('the embryo results of a PGT family', () => {
    const mockPgtFamily = (analysis: () => Promise<unknown>) => {
      mockApi();
      const answer = apiMock.get.getMockImplementation()!;
      apiMock.get.mockImplementation((url: string) => {
        if (url === '/families/F1/pgt-analysis') return analysis();
        if (url !== '/families/F1') return answer(url);
        return Promise.resolve({
          data: {
            family_id: 'F1',
            requests: [], requested_panels: [],
            members: [{ sample_id: 'E1', role: 'embryo', affected: false, sex: 'female' }],
            indications: [],
            projects: [],
            can_sign_out: true,
            metadata: { analyses: ['pgt'] },
          },
        });
      });
    };

    it('stand on the live report, where the family is signed out, with their gains and losses', async () => {
      mockPgtFamily(() => Promise.resolve({ data: pgtAnalysis([pgtEmbryo({ sample: 'E1' })]) }));
      renderPage();

      const table = await screen.findByRole('table', { name: 'Embryo results' });
      const [atGene, combined, copyNumber] = within(within(table).getByRole('row', { name: /^E1/ })).getAllByRole('cell');
      expect(atGene).toHaveTextContent('Unaffected');
      expect(combined).toHaveTextContent('Unaffected');
      expect(copyNumber).toHaveTextContent('None of more than 10 Mb called');
      // Read only: nothing to save, choose or tick.
      expect(within(table).queryByRole('textbox')).not.toBeInTheDocument();
      expect(within(table).queryByRole('combobox')).not.toBeInTheDocument();
      // A PGT is read at its indications: no gene panel is requested for it.
      expect(screen.queryByText('Requested gene panels')).not.toBeInTheDocument();
      expect(screen.queryByText('Requested panels')).not.toBeInTheDocument();
    });

    it('make the report incomplete when they could not be loaded', async () => {
      mockPgtFamily(() => Promise.reject(new Error('offline')));
      renderPage();

      expect(await screen.findByText(/Could not load the embryo calls — this is not an empty result/)).toBeInTheDocument();
      expect(
        screen.getByText(/^Incomplete — the embryo results could not be loaded, so this printout does not show the whole report\./),
      ).toBeInTheDocument();
    });
  });

  it('names the running build and the device label in the report footer', async () => {
    mockApi();
    renderPage();

    const footer = await reportFooter();
    expect(await within(footer).findByText('CoGA 0.2.0 (0123456)')).toBeInTheDocument();
    expect(footer).toHaveTextContent('Software: CoGA 0.2.0 (0123456)');
    expect(footer).toHaveTextContent(
      'In-house IVD per IVDR Article 5(5) · Not CE-marked · For internal CMGG use only',
    );
    expect(footer).toHaveTextContent(
      'Manufacturer: Center for Medical Genetics, Ghent University Hospital, C. Heymanslaan 10, 9000 Ghent',
    );
    // A report whose build is known prints as complete.
    expect(screen.queryByText(/so this printout does not show the whole report/)).not.toBeInTheDocument();
  });

  // The report's SV list is a review-tag search over a capped candidate
  // read: past the cap, a tagged SV is missing from the page, which must say so.
  it('says, on screen and in print, when a list of reported variants came from a capped read', async () => {
    mockApi();
    const base = apiMock.get.getMockImplementation()!;
    apiMock.get.mockImplementation((url: string, config?: unknown) =>
      url.startsWith('/families/F1/structural-variants')
        ? Promise.resolve({
            data: { variants: [], total: 0, total_is_estimated: true, candidates_capped: true, candidate_limit: 50000 },
          })
        : base(url, config),
    );
    renderPage();

    const expected =
      /Incomplete — the list of reported structural variants may miss a variant: the search behind it stopped after the first 50,000 candidates of the callset, so a reported variant beyond that point is not shown\./;
    const alert = (await screen.findAllByRole('alert')).find((node) => expected.test(node.textContent ?? ''));
    expect(alert).toBeDefined();
    expect(alert).toHaveClass('no-print');
    // The printout carries it too, so a printed report cannot pass for the whole list.
    const printNotice = document.querySelector('.report-print-notice');
    expect(printNotice?.textContent).toMatch(expected);
  });

  // A reported breakend's footer line names its mate, as the sentence above it does, and the
  // sentence gives it no size (never "A 0 bp breakend").
  it("names a reported breakend's mate in its footer line, and gives it no size", async () => {
    mockApi();
    const base = apiMock.get.getMockImplementation()!;
    const breakend = {
      id: '1-20000-20000-BND-5-3000000-3000000',
      chr: '1',
      start: 20000,
      end: 20000,
      length: null,
      type: 'BND',
      remote_chr: '5',
      remote_start: 3000000,
      genotypes: [{ sample: 'S1', gt: '0/1' }],
      review: { tags: ['report'] },
    };
    apiMock.get.mockImplementation((url: string, config?: unknown) =>
      url.startsWith('/families/F1/structural-variants')
        ? Promise.resolve({ data: { variants: [breakend], total: 1 } })
        : base(url, config),
    );
    renderPage();

    expect(await screen.findByText('1:20,000-20,000 → 5:3,000,000 · BND')).toBeInTheDocument();
    expect(
      screen.getByText(
        'A breakend / translocation at 1:20,000-20,000 in an intergenic region with a remote breakpoint at 5:3,000,000.',
      ),
    ).toBeInTheDocument();
  });

  // A reported SV in a gene is drafted as a small variant is: the gene's description, the
  // conditions its profile names (OMIM and GenCC, each once, with the modes of inheritance) and
  // the overlap of its HPO associations with the family's phenotype.
  it("drafts a reported SV's gene, its conditions and its phenotype overlap", async () => {
    mockApi();
    const base = apiMock.get.getMockImplementation()!;
    const deletion = {
      id: '2-1000-50000-DEL',
      chr: '2',
      start: 1000,
      end: 50000,
      length: 49000,
      type: 'DEL',
      gene: 'GENE_DEL',
      iscn: 'seq[GRCh38] 2p25.3(1000_50000)x1',
      genotypes: [{ sample: 'PROBAND', gt: '0/1' }],
      review: { tags: ['report', 'cnv_class_5'], classification: 'Pathogenic - class 5' },
    };
    apiMock.get.mockImplementation((url: string, config?: { params?: { symbol?: string } }) => {
      if (url.startsWith('/families/F1/structural-variants')) {
        return Promise.resolve({ data: { variants: [deletion], total: 1 } });
      }
      if (url === '/genes/profile' && config?.params?.symbol === 'GENE_DEL') {
        return Promise.resolve({
          data: {
            symbol: 'GENE_DEL',
            display_name: 'GENE_DEL dosage-sensitive gene',
            summary: 'GENE_DEL is haploinsufficient.',
            extra: {
              hpo_terms: [{ hpo_id: ' HP:0003002 ', label: 'Breast carcinoma' }, { hpo_id: 'HP:0000001' }, {}],
              omim_diseases: ['Disorder A', { disease: 'Disorder B' }, { title: ' Disorder C ' }, {}],
              gencc_assertions: [{ disease_title: 'Disorder A', moi_title: 'Autosomal dominant' }],
            },
          },
        });
      }
      return base(url, config);
    });
    renderPage();

    const heading = await screen.findByRole('heading', { name: 'Deletion — GENE_DEL' });
    const article = heading.closest('article')!;
    expect(article).toHaveTextContent('Pathogenic - class 5');
    expect(within(article).getByText('ISCN seq[GRCh38] 2p25.3(1000_50000)x1')).toBeInTheDocument();
    expect(await within(article).findByText(/GENE_DEL is haploinsufficient\./)).toBeInTheDocument();
    expect(article).toHaveTextContent('GENE_DEL dosage-sensitive gene — GENE_DEL is haploinsufficient.');
    expect(article).toHaveTextContent(
      'Associated conditions: Disorder A, Disorder B and Disorder C (Autosomal dominant).',
    );
    expect(article).toHaveTextContent(
      'The patient phenotype overlaps the gene’s known HPO associations for Breast carcinoma (HP:0003002), supporting a phenotypic match.',
    );
    // Its gene's profile was asked for in the family's context.
    expect(apiMock.get).toHaveBeenCalledWith('/genes/profile', expect.objectContaining({
      params: expect.objectContaining({ symbol: 'GENE_DEL', family_id: 'F1' }),
    }));
  });

  // The report asked for 500 reported variants and never looked at the total: a longer list
  // ended at 500 without a trace, while the signed record holds every reported variant.
  it('asks for every reported variant, not the first 500', async () => {
    mockApi();
    renderPage();
    expect(await screen.findByRole('heading', { name: /BRCA1 c\.123A>G/ })).toBeInTheDocument();

    const listUrls = apiMock.get.mock.calls
      .map(([url]) => String(url))
      .filter((url) => /^\/families\/F1\/(small|structural)-variants\?/.test(url))
      // The header's check whether the family has such data is no list of the report.
      .filter((url) => !url.includes('count_only=true'));
    expect(listUrls.some((url) => url.startsWith('/families/F1/small-variants?'))).toBe(true);
    expect(listUrls.some((url) => url.startsWith('/families/F1/structural-variants?'))).toBe(true);
    listUrls.forEach((url) => {
      const params = new URLSearchParams(url.split('?')[1]);
      expect(params.get('review_tag')).toBe('report');
      expect(params.get('page_size')).toBe('10000');
    });
  });

  it('says, on screen and in print, when a list holds more reported variants than it shows', async () => {
    mockApi();
    const base = apiMock.get.getMockImplementation()!;
    apiMock.get.mockImplementation((url: string, config?: unknown) =>
      url.startsWith('/families/F1/small-variants')
        ? Promise.resolve({ data: { variants: [reportVariant], total: 3 } })
        : base(url, config),
    );
    renderPage();

    const expected = /Incomplete — the report lists 1 of the 3 reported small variants; the others are not shown\./;
    const alert = (await screen.findAllByRole('alert')).find((node) => expected.test(node.textContent ?? ''));
    expect(alert).toBeDefined();
    expect(alert).toHaveClass('no-print');
    expect(document.querySelector('.report-print-notice')?.textContent).toMatch(expected);
  });

  it('shows no capped-list notice when the reported lists are complete', async () => {
    mockApi();
    renderPage();
    expect(await screen.findByRole('heading', { name: /BRCA1 c\.123A>G/ })).toBeInTheDocument();
    expect(screen.queryByText(/may miss a variant/)).not.toBeInTheDocument();
  });

  it('asks for the running build each time the report is opened, never showing the cached one', async () => {
    mockApi();
    let answer: (value: unknown) => void = () => undefined;
    apiMock.version.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    const queryClient = createTestQueryClient();
    // What the app footer read before a redeploy.
    queryClient.setQueryData([...APP_VERSION_QUERY_KEY], { version: '0.1.0', git_sha: 'fedcba9876543210' });
    renderPage(queryClient);

    // Until the server answers, the report names no build: not the cached one.
    const footer = await reportFooter();
    expect(within(footer).getByText('CoGA — loading the version…')).toBeInTheDocument();
    expect(screen.queryByText(/CoGA 0\.1\.0/)).not.toBeInTheDocument();
    expect(apiMock.version).toHaveBeenCalledTimes(1);

    answer({ data: RUNNING_BUILD });
    expect(await within(footer).findByText('CoGA 0.2.0 (0123456)')).toBeInTheDocument();
    expect(screen.queryByText(/CoGA 0\.1\.0/)).not.toBeInTheDocument();
  });

  it('reads the reported lists and the evidence drift again each time the report is opened', async () => {
    apiMock.get.mockClear();
    mockApi();
    const asked = (prefix: string) =>
      apiMock.get.mock.calls.filter(([url]) => typeof url === 'string' && url.startsWith(prefix)).length;
    // As the app's client: an answer stays fresh, so a list read once is not asked again unless
    // the query says so.
    const queryClient = createTestQueryClient({ defaultOptions: { queries: { staleTime: 30_000 } } });
    const first = renderPage(queryClient);
    expect(await screen.findByRole('heading', { name: /BRCA1 c\.123A>G/ })).toBeInTheDocument();
    await waitFor(() => expect(asked('/families/F1/classification-drift')).toBe(1));
    expect(asked('/families/F1/small-variants?review_tag=report')).toBe(1);
    expect(asked('/families/F1/structural-variants?review_tag=report')).toBe(1);
    first.unmount();

    // A review saved on another page meanwhile; the report is opened again within the fresh time.
    renderPage(queryClient);
    await waitFor(() => expect(asked('/families/F1/small-variants?review_tag=report')).toBe(2));
    await waitFor(() => expect(asked('/families/F1/structural-variants?review_tag=report')).toBe(2));
    await waitFor(() => expect(asked('/families/F1/classification-drift')).toBe(2));
  });

  it('shows an empty state when no variants are tagged for reporting', async () => {
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') {
        return Promise.resolve({ data: { family_id: 'F1', requests: [], requested_panels: [], members: [], projects: [], can_sign_out: true } });
      }
      if (url.startsWith('/families/F1/small-variants')) {
        return Promise.resolve({ data: { variants: [], total: 0 } });
      }
      return emptyAnswer(url);
    });
    renderPage();

    expect(await screen.findByText(/No variants are currently tagged for reporting/)).toBeInTheDocument();
  });

  it('lists the repeat loci and Paraphase regions marked Report, with the review beside the status', async () => {
    mockApi();
    const base = apiMock.get.getMockImplementation()!;
    const call = (sample: string, status: string, counts: number[]) => ({
      sample,
      status,
      review_reason: null,
      alleles: counts.map((count) => ({ repeat_count: count, status })),
    });
    apiMock.get.mockImplementation((url: string, config?: unknown) => {
      if (url === '/families/F1/repeat-expansions') {
        return Promise.resolve({
          data: {
            samples: [],
            loci: [
              {
                locus_id: 'HD_HTT',
                gene: 'HTT',
                display_name: 'HTT',
                disease: 'Huntington disease',
                status: 'pathogenic',
                calls: { PROBAND: call('PROBAND', 'pathogenic', [17, 42]), FATHER: call('FATHER', 'normal', [17, 20]) },
                review: {
                  key: 'HD_HTT',
                  classification: 'reduced_penetrance',
                  tags: ['report'],
                  tag_metadata: {},
                  note: 'Reduced penetrance range in the proband.',
                  updated_by: 'analyst',
                  updated_at: '2026-10-28T10:00:00Z',
                  evidence_captured_at: '2026-10-28T10:00:00Z',
                  drift: { status: 'changed', changes: ['PROBAND: 42 → 44'] },
                },
              },
              { locus_id: 'SCA1', gene: 'ATXN1', display_name: 'ATXN1', status: 'normal', calls: {}, review: null },
            ],
            unanswered: {
              loci: [
                {
                  locus_id: 'FXS_FMR1',
                  name: 'FMR1',
                  genes: ['FMR1'],
                  disease: 'Fragile X syndrome',
                  no_call: ['PROBAND'],
                  not_in_file: [],
                },
              ],
              weak_evidence_loci: [],
              without_calls: [],
              targeted: false,
            },
          },
        });
      }
      if (url === '/families/F1/paraphase') {
        const result = (sample: string, status: string, cn: number | null) => ({
          sample,
          clinical_status: status,
          copy_number_metrics: [{ key: 'smn1_cn', label: 'SMN1 CN', value: cn }],
        });
        return Promise.resolve({
          data: {
            samples: [],
            genes: [
              {
                gene_symbol: 'smn1',
                region_info: { display_name: 'SMN1/SMN2', disorders: [{ name: 'Spinal muscular atrophy' }] },
                samples: { FATHER: result('FATHER', 'carrier', 1), PROBAND: result('PROBAND', 'pathogenic', 0) },
                review: {
                  key: 'smn1',
                  classification: 'carrier',
                  tags: ['report'],
                  tag_metadata: {},
                  note: 'Proband SMN1 0 copies.',
                  drift: { status: 'unchanged', changes: [] },
                },
              },
              // A region without the Report tag is not listed.
              { gene_symbol: 'gba', region_info: { display_name: 'GBA/GBAP1', disorders: [] }, samples: {}, review: null },
            ],
          },
        });
      }
      return base(url, config);
    });
    renderPage();

    const section = await screen.findByRole('region', { name: 'Reported repeat expansions and Paraphase findings' });
    await waitFor(() => expect(section).toHaveTextContent('HTT (repeat locus) — Huntington disease'));
    expect(section).toHaveTextContent("Analyst's classification: Reduced penetrance");
    expect(section).toHaveTextContent('Changed since review: PROBAND: 42 → 44');
    expect(section).toHaveTextContent('PROBAND: 17 / 42 — Pathogenic');
    expect(section).toHaveTextContent('FATHER: 17 / 20 — Normal');
    expect(section).toHaveTextContent('Reduced penetrance range in the proband.');
    expect(section).not.toHaveTextContent('ATXN1');
    // The Paraphase region marked Report, its calls proband first; a classification that agrees
    // with one of its calls is not marked as differing from CoGA's status (H18).
    const smn = within(section).getByText('SMN1/SMN2').closest('li')!;
    expect(smn).toHaveTextContent('SMN1/SMN2 (Paraphase region) — Spinal muscular atrophy');
    expect(smn).toHaveTextContent("Analyst's classification: Carrier");
    expect(smn).not.toHaveTextContent('differs from');
    expect(within(smn).getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      'PROBAND: SMN1 CN 0 — Pathogenic',
      'FATHER: SMN1 CN 1 — Carrier',
    ]);
    expect(smn).toHaveTextContent('Proband SMN1 0 copies.');
    expect(section).not.toHaveTextContent('GBA');
    // What gave no answer, beside what is reported: never left to read as normal.
    expect(section).toHaveTextContent('No answer at 1 repeat locus. This is not a normal result.');
    expect(section).toHaveTextContent('PROBAND: no call — FMR1 (Fragile X syndrome)');
    expect(section).toHaveTextContent('This family has no Paraphase results.');
  });

  it('warns when a classification’s evidence has drifted since it was made', async () => {
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') {
        return Promise.resolve({ data: { family_id: 'F1', requests: [], requested_panels: [], members: [], projects: [], can_sign_out: true } });
      }
      if (url.startsWith('/families/F1/small-variants')) {
        return Promise.resolve({ data: { variants: [], total: 0 } });
      }
      if (url === '/families/F1/classification-drift') {
        return Promise.resolve({
          data: {
            family_id: 'F1',
            checked: 2,
            drifted_count: 1,
            drifted: [
              {
                variant_id: '1-100-A-G',
                acmg_class: 'acmg_class_4',
                classified_by: 'alice',
                classified_at: null,
                status: 'drifted',
                annotation_version_from: 'v1',
                annotation_version_to: 'v2',
                clinvar_coga_from: [clinvarIn('Uncertain_significance', '2026-11-15')],
                clinvar_coga_to: [clinvarIn('Pathogenic', '2026-11-22')],
                changed: ['clinvar_coga'],
              },
            ],
          },
        });
      }
      return emptyAnswer(url);
    });
    renderPage();

    const alert = await screen.findByRole('alert');
    expect(alert).toBeInTheDocument();
    expect(screen.getByText('1-100-A-G')).toBeInTheDocument();
    expect(
      screen.getByText(/ClinVar 2026-11-15: Uncertain significance → ClinVar 2026-11-22: Pathogenic/),
    ).toBeInTheDocument();
    expect(screen.getByText(/classified by alice/)).toBeInTheDocument();
  });

  it('names the frozen frequencies and in-silico scores that moved since a classification', async () => {
    const item = (variantId: string, overrides: Record<string, unknown>) => ({
      variant_id: variantId,
      acmg_class: 'acmg_class_4',
      classified_by: 'alice',
      classified_at: null,
      status: 'drifted',
      annotation_version_from: 'v1',
      annotation_version_to: 'v1',
      changed: [],
      evidence_from: null,
      evidence_to: null,
      ...overrides,
    });
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') {
        return Promise.resolve({ data: { family_id: 'F1', requests: [], requested_panels: [], members: [], projects: [], can_sign_out: true } });
      }
      if (url.startsWith('/families/F1/small-variants')) {
        return Promise.resolve({ data: { variants: [], total: 0 } });
      }
      if (url === '/families/F1/classification-drift') {
        return Promise.resolve({
          data: {
            family_id: 'F1',
            checked: 2,
            drifted_count: 2,
            drifted: [
              item('1-100-A-G', {
                changed: ['gnomad_af', 'revel', 'annotations'],
                evidence_from: { gnomad_af: 3.1e-5, revel: 0.412 },
                evidence_to: { gnomad_af: 0.012, revel: 0.951 },
              }),
              // Only another annotation moved.
              item('2-200-C-T', { changed: ['annotations'] }),
            ],
          },
        });
      }
      return emptyAnswer(url);
    });
    renderPage();

    expect(await screen.findByText(/2 classifications have evidence changes since being made/)).toBeInTheDocument();
    const items = screen.getAllByRole('listitem').map((listItem) => listItem.textContent ?? '');
    expect(items).toContain('1-100-A-G — gnomAD AF 3.10e-5 → 0.012; REVEL 0.412 → 0.951 (classified by alice)');
    expect(items).toContain('2-200-C-T — annotation set changed (classified by alice)');
  });

  it('counts a moved ClinVar classification as drift, and notes moved review status or stars apart', async () => {
    const coga = (classification: string, reviewStatus: string, stars: number, release: string): ClinvarCogaOut => ({
      alt: 'A',
      status: 'in_release',
      release,
      classification,
      review_status: reviewStatus,
      stars,
      conditions: [],
      conflicting: [],
      variation_id: 900001,
      included_only: false,
    });
    const item = (variantId: string, status: string, from: unknown, to: unknown, changed: string[]) => ({
      variant_id: variantId,
      acmg_class: 'acmg_class_4',
      classified_by: 'alice',
      classified_at: null,
      status,
      annotation_version_from: 'v1',
      annotation_version_to: 'v1',
      clinvar_coga_from: [from],
      clinvar_coga_to: [to],
      changed,
      evidence_from: null,
      evidence_to: null,
    });
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') {
        return Promise.resolve({ data: { family_id: 'F1', requests: [], requested_panels: [], members: [], projects: [], can_sign_out: true } });
      }
      if (url.startsWith('/families/F1/small-variants')) {
        return Promise.resolve({ data: { variants: [], total: 0 } });
      }
      if (url === '/families/F1/classification-drift') {
        return Promise.resolve({
          data: {
            family_id: 'F1',
            checked: 2,
            drifted_count: 1,
            drifted: [
              item(
                '1-100-G-A',
                'drifted',
                coga('Uncertain_significance', 'criteria provided, single submitter', 1, '2026-11-15'),
                coga('Likely_pathogenic', 'criteria provided, single submitter', 1, '2026-11-22'),
                ['clinvar_coga'],
              ),
              item(
                '2-200-C-A',
                'noted',
                coga('Pathogenic', 'criteria provided, single submitter', 1, '2026-11-15'),
                coga('Pathogenic', 'criteria provided, multiple submitters, no conflicts', 2, '2026-11-22'),
                [],
              ),
            ],
          },
        });
      }
      return emptyAnswer(url);
    });
    renderPage();

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('1 classification has evidence changes since being made');
    expect(alert).toHaveTextContent(
      '1-100-G-A — ClinVar 2026-11-15: Uncertain significance ★☆☆☆, criteria provided, single submitter → ' +
        'ClinVar 2026-11-22: Likely pathogenic ★☆☆☆, criteria provided, single submitter (classified by alice)',
    );
    expect(alert).not.toHaveTextContent('2-200-C-A');
    const noted = screen.getByText(/Noted, not counted at sign-out/).closest('section')!;
    expect(noted).toHaveTextContent(
      '2-200-C-A — ClinVar 2026-11-15: Pathogenic ★☆☆☆, criteria provided, single submitter → ' +
        'ClinVar 2026-11-22: Pathogenic ★★☆☆, criteria provided, multiple submitters, no conflicts',
    );
  });

  it('names a moved consequence, LoF call or gene missense Z since a classification', async () => {
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') {
        return Promise.resolve({ data: { family_id: 'F1', requests: [], requested_panels: [], members: [], projects: [], can_sign_out: true } });
      }
      if (url.startsWith('/families/F1/small-variants')) {
        return Promise.resolve({ data: { variants: [], total: 0 } });
      }
      if (url === '/families/F1/classification-drift') {
        return Promise.resolve({
          data: {
            family_id: 'F1',
            checked: 2,
            drifted_count: 2,
            drifted: [
              {
                variant_id: '1-100-A-G',
                acmg_class: 'acmg_class_4',
                classified_by: 'alice',
                classified_at: null,
                status: 'drifted',
                annotation_version_from: 'v1',
                annotation_version_to: 'v2',
                changed: ['effect', 'lof', 'annotations'],
                evidence_from: { effect: 'stop_gained', lof: 'LC' },
                evidence_to: { effect: 'stop_gained&splice_region_variant', lof: 'HC' },
              },
              {
                // The gene profiles were refreshed; the variant's annotation was not.
                variant_id: '2-200-C-T',
                acmg_class: 'acmg_class_3',
                classified_by: 'bob',
                classified_at: null,
                status: 'drifted',
                annotation_version_from: 'v1',
                annotation_version_to: 'v1',
                changed: ['gene_missense_z'],
                evidence_from: { gene_missense_z: 2.95 },
                evidence_to: { gene_missense_z: 3.52 },
              },
            ],
          },
        });
      }
      return emptyAnswer(url);
    });
    renderPage();

    expect(await screen.findByText(/2 classifications have evidence changes since being made/)).toBeInTheDocument();
    const items = screen.getAllByRole('listitem').map((listItem) => listItem.textContent ?? '');
    expect(items).toContain(
      '1-100-A-G — consequence stop_gained → stop_gained&splice_region_variant; LoF LC → HC (classified by alice)',
    );
    expect(items).toContain('2-200-C-T — gnomAD missense Z 2.95 → 3.52 (classified by bob)');
  });

  it('lists the structural variants and CNVs whose classification evidence moved', async () => {
    const evidence = {
      source: 'needlr',
      sv_type: 'DEL',
      chrom: '18',
      start: 55000000,
      end: 55400000,
      gene_symbols: ['TCF4', 'TXNL1'],
      gene_count: 24,
      gene_count_tier: '3A',
      dosage: cnvDosage({ regions: [cnvDosageRegion('REGION_A')] }),
      inheritance: 'de_novo',
    };
    const svItem = (variantId: string, overrides: Record<string, unknown>) => ({
      variant_id: variantId,
      classification: 'Pathogenic - class 5',
      cnv_class: 'cnv_class_5',
      classified_by: 'bob',
      classified_at: null,
      status: 'drifted',
      changed: [],
      evidence_from: evidence,
      evidence_to: evidence,
      ...overrides,
    });
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') {
        return Promise.resolve({ data: { family_id: 'F1', requests: [], requested_panels: [], members: [], projects: [], can_sign_out: true } });
      }
      if (url.startsWith('/families/F1/small-variants')) {
        return Promise.resolve({ data: { variants: [], total: 0 } });
      }
      if (url === '/families/F1/classification-drift') {
        return Promise.resolve({
          data: {
            family_id: 'F1',
            checked: 1,
            drifted_count: 1,
            drifted: [
              {
                variant_id: '1-100-A-G',
                classification: 'Likely pathogenic - class 4',
                classified_by: 'bob',
                classified_at: null,
                status: 'variant_missing',
                changed: [],
                evidence_from: null,
                evidence_to: null,
              },
            ],
            structural: {
              checked: 4,
              drifted_count: 4,
              drifted: [
                svItem('sv-genes', {
                  changed: ['gene_symbols', 'dosage_regions', 'gene_count_tier'],
                  evidence_to: {
                    ...evidence,
                    gene_symbols: ['TCF4'],
                    gene_count: 25,
                    gene_count_tier: '3B',
                    dosage: cnvDosage(),
                  },
                }),
                svItem('sv-annotation', { changed: ['annotations'] }),
                svItem('sv-gone', { status: 'variant_missing', evidence_to: null }),
                svItem('sv-unreadable', { status: 'unknown', evidence_from: null }),
              ],
            },
          },
        });
      }
      return emptyAnswer(url);
    });
    renderPage();

    // One banner counts the SV/CNV classifications with the small variants.
    expect(
      await screen.findByText(/5 classifications have evidence changes since being made/),
    ).toBeInTheDocument();
    const items = screen.getAllByRole('listitem').map((item) => item.textContent ?? '');
    // Worded as the signed version words it.
    expect(items).toContain('1-100-A-G — no longer present in the data (classified by bob)');
    expect(items).toContain(
      'sv-genes (structural variant) — genes TCF4, TXNL1 → TCF4; known regions: Covers the whole region ' +
        'REGION_A (chr22:1001-2000, ClinGen HI 3) → none; protein-coding genes with an exon hit ' +
        '24 (3A) → 25 (3B) (classified by bob)',
    );
    expect(items).toContain('sv-annotation (structural variant) — annotation changed (classified by bob)');
    // The caller whose call is gone is named: another caller may still call the SV.
    expect(items).toContain(
      'sv-gone (structural variant) — its needlr call is no longer present in the data (classified by bob)',
    );
    expect(items).toContain(
      'sv-unreadable (structural variant) — its frozen evidence cannot be compared (classified by bob)',
    );
  });

  it('renders the immutable clinical audit trail', async () => {
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') {
        return Promise.resolve({ data: { family_id: 'F1', requests: [], requested_panels: [], members: [], projects: [], can_sign_out: true } });
      }
      if (url.startsWith('/families/F1/small-variants')) {
        return Promise.resolve({ data: { variants: [], total: 0 } });
      }
      if (url === '/families/F1/clinical-audit') {
        return Promise.resolve({
          data: {
            family_id: 'F1',
            total: 1,
            has_more: false,
            events: [
              {
                id: 'e1',
                created_at: '2026-06-25T09:04:00Z',
                variant_id: '1-100-A-G',
                actor: 'alice',
                action: 'classification',
                summary: 'Classification unclassified → VUS (class 3)',
                before: null,
                after: null,
              },
            ],
          },
        });
      }
      return emptyAnswer(url);
    });
    const { container } = renderPage();

    expect(await screen.findByText('Clinical audit trail')).toBeInTheDocument();
    expect(
      screen.getByText(/Classification unclassified → VUS \(class 3\)/),
    ).toBeInTheDocument();
    expect(screen.getByText('alice')).toBeInTheDocument();
    expect(screen.getByText(/2026-06-25 09:04 UTC/)).toBeInTheDocument();
    // The whole trail: nothing to say about older events, and nothing to load.
    expect(screen.queryByText(/most recent of/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Show older events' })).not.toBeInTheDocument();
    expect(container.querySelector('.report-print-notice')?.textContent).not.toMatch(/audit trail/);
  });

  // AUDIT-1 — the trail is served a page at a time. The report listed the 200 newest events
  // as the whole trail, which about 70 review saves fill.
  describe('a clinical audit trail longer than a page', () => {
    const auditEvent = (n: number) => ({
      id: `e${n}`,
      created_at: `2026-06-25T09:${String(n).padStart(2, '0')}:00Z`,
      variant_id: `1-${n}00-A-G`,
      actor: 'alice',
      action: 'classification',
      summary: `Classification change ${n}`,
      before: null,
      after: null,
    });
    // Three events, two to a page: the newest two, then the one before them.
    const FIRST_PAGE = { family_id: 'F1', total: 3, has_more: true, events: [auditEvent(3), auditEvent(2)] };
    const OLDER_PAGE = { family_id: 'F1', total: 3, has_more: false, events: [auditEvent(1)] };

    const mockAuditTrail = (olderPage: () => Promise<unknown>) => {
      apiMock.get.mockImplementation((url: string) => {
        if (url === '/families/F1') {
          return Promise.resolve({ data: { family_id: 'F1', requests: [], requested_panels: [], members: [], projects: [], can_sign_out: true } });
        }
        if (url.startsWith('/families/F1/small-variants')) {
          return Promise.resolve({ data: { variants: [], total: 0 } });
        }
        if (url === '/families/F1/clinical-audit') return Promise.resolve({ data: FIRST_PAGE });
        if (url === '/families/F1/clinical-audit?before=e2') return olderPage();
        return emptyAnswer(url);
      });
    };
    const auditRequests = () =>
      apiMock.get.mock.calls.map(([url]) => String(url)).filter((url) => url.includes('/clinical-audit'));
    const auditItems = () =>
      Array.from(document.querySelectorAll('.report-audit-item .report-audit-summary')).map(
        (item) => item.textContent?.trim(),
      );

    it('says, on screen and in print, that it shows only the most recent events, and loads the older ones', async () => {
      mockAuditTrail(() => Promise.resolve({ data: OLDER_PAGE }));
      const { container } = renderPage();

      const shown = await screen.findByText(
        'Showing the 2 most recent of 3 events; the older ones are not shown.',
      );
      // Printed with the trail.
      expect(shown.closest('.no-print')).toBeNull();
      expect(auditItems()).toEqual(['1-300-A-G Classification change 3', '1-200-A-G Classification change 2']);
      // A printout of the report says so at the top of every page too.
      expect(container.querySelector('.report-print-notice')?.textContent).toContain(
        'Incomplete — the audit trail lists the 2 most recent of its 3 events; the older ones are not shown.',
      );
      expect(auditRequests()).toEqual(['/families/F1/clinical-audit']);

      // The next page holds the events recorded before the last one shown.
      const showOlder = screen.getByRole('button', { name: 'Show older events' });
      expect(showOlder.closest('.no-print')).not.toBeNull();
      fireEvent.click(showOlder);

      expect(await screen.findByText('Classification change 1')).toBeInTheDocument();
      expect(auditRequests()).toEqual(['/families/F1/clinical-audit', '/families/F1/clinical-audit?before=e2']);
      expect(auditItems()).toEqual([
        '1-300-A-G Classification change 3',
        '1-200-A-G Classification change 2',
        '1-100-A-G Classification change 1',
      ]);
      // The whole trail is shown: nothing more to say or to load.
      expect(screen.queryByText(/most recent of/)).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Show older events' })).not.toBeInTheDocument();
      expect(container.querySelector('.report-print-notice')?.textContent).not.toMatch(/audit trail/);
    });

    it('keeps the events it shows when the older ones cannot be loaded, and still says it shows part of the trail', async () => {
      let olderFails = true;
      mockAuditTrail(() =>
        olderFails
          ? Promise.reject(Object.assign(new Error('HTTP 500'), { response: { status: 500 } }))
          : Promise.resolve({ data: OLDER_PAGE }),
      );
      const { container } = renderPage();

      fireEvent.click(await screen.findByRole('button', { name: 'Show older events' }));

      expect(await screen.findByText('The older events could not be loaded.')).toBeInTheDocument();
      // Not the trail failing as a whole: what was read stays, and so does what it says.
      expect(screen.queryByText('The audit trail could not be loaded.')).not.toBeInTheDocument();
      expect(screen.queryByText(/Parts of this report could not be loaded/)).not.toBeInTheDocument();
      expect(auditItems()).toEqual(['1-300-A-G Classification change 3', '1-200-A-G Classification change 2']);
      expect(
        screen.getByText('Showing the 2 most recent of 3 events; the older ones are not shown.'),
      ).toBeInTheDocument();
      expect(container.querySelector('.report-print-notice')?.textContent).toContain(
        'Incomplete — the audit trail lists the 2 most recent of its 3 events',
      );

      // A second try reads them.
      olderFails = false;
      fireEvent.click(screen.getByRole('button', { name: 'Show older events' }));
      expect(await screen.findByText('Classification change 1')).toBeInTheDocument();
      expect(screen.queryByText('The older events could not be loaded.')).not.toBeInTheDocument();
      expect(screen.queryByText(/most recent of/)).not.toBeInTheDocument();
    });
  });

  function mockUnsignedFamily() {
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') {
        return Promise.resolve({ data: { family_id: 'F1', requests: [], requested_panels: [], members: [], projects: [], can_sign_out: true } });
      }
      if (url.startsWith('/families/F1/small-variants')) {
        return Promise.resolve({ data: { variants: [], total: 0 } });
      }
      if (url === '/families/F1/report/sign-outs') {
        return Promise.resolve({ data: { family_id: 'F1', latest: null, submissions: [], latest_per_analysis: [], signouts: [] } });
      }
      return emptyAnswer(url);
    });
  }

  // Each concern names the samples its check read, as the backend words it.
  const QC_FAILED_PAIR =
    'Samples CHILD and FATHER: recorded parent-child but genotypes look unrelated (kinship 0.010, IBS0 4.00%, 5000 sites) — possible sample swap or wrong parent.';
  // The fingerprint of the concerns a refusal lists, which the dialog sends back.
  const QC_FINGERPRINT = 'a'.repeat(64);
  const QC_409 = {
    response: {
      status: 409,
      data: {
        detail: {
          gate: 'sample_qc',
          message: "Sample-integrity QC status is 'fail' (possible swap)",
          qc_summary: {
            overall_status: 'fail',
            messages: [QC_FAILED_PAIR],
          },
          failed_checks: [QC_FAILED_PAIR],
          unverifiable_checks: [],
          nipt_failed_checks: [],
          warning_checks: [],
          concerns_fingerprint: QC_FINGERPRINT,
          concerns_changed: false,
        },
      },
    },
  };

  it('blocks sign-out on a failing Sample QC and requires a reason to override', async () => {
    mockUnsignedFamily();
    const posts: Array<Record<string, unknown>> = [];
    apiMock.post.mockImplementation((_url: string, body: Record<string, unknown>) => {
      posts.push(body);
      return posts.length === 1
        ? Promise.reject(QC_409)
        : Promise.resolve({ data: { version: 1 } });
    });
    renderPage();

    fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));

    // The failing QC opens the acknowledge-with-reason dialog with the backend message
    // + the failing summary, each concern as the 409 gives it, naming its samples.
    const dialog = await screen.findByRole('dialog', { name: /acknowledgement required/i });
    expect(dialog).toBeInTheDocument();
    expect(screen.getByText(/possible swap/)).toBeInTheDocument();
    expect(
      within(dialog)
        .getAllByRole('listitem')
        .map((item) => item.textContent),
    ).toEqual([QC_FAILED_PAIR]);

    // "Sign out anyway" is disabled until a non-empty reason is typed.
    expect(screen.getByRole('button', { name: /Sign out anyway/ })).toBeDisabled();
    fireEvent.change(screen.getByLabelText(/Reason for signing out/), {
      target: { value: 'Repeat genotyping confirms identity' },
    });
    const overrideBtn = screen.getByRole('button', { name: /Sign out anyway/ });
    expect(overrideBtn).toBeEnabled();
    fireEvent.click(overrideBtn);

    // The override re-posts with acknowledge_qc + the reason, and the fingerprint of the
    // concerns the dialog showed, which the acknowledgement covers.
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[0]).toMatchObject({ acknowledge_qc: false, qc_concerns_fingerprint: undefined });
    expect(posts[1]).toMatchObject({
      acknowledge_qc: true,
      qc_acknowledgement_reason: 'Repeat genotyping confirms identity',
      qc_concerns_fingerprint: QC_FINGERPRINT,
    });
  });

  // A concern that arose after the dialog listed them is not acknowledged unseen. The
  // server refuses the acknowledgement with the concerns as they are now; the dialog shows them,
  // says why, and takes a fresh reason, which it sends with their fingerprint.
  it('shows the concerns again for a fresh acknowledgement when they changed after the dialog listed them', async () => {
    mockUnsignedFamily();
    const motherFailed =
      'Sample MOTHER: recorded female but genotypes indicate male (1.0% chrX het over 500 sites) — possible sample swap or mislabel.';
    const changedFingerprint = 'b'.repeat(64);
    const changed409 = {
      response: {
        status: 409,
        data: {
          detail: {
            ...QC_409.response.data.detail,
            failed_checks: [QC_FAILED_PAIR, motherFailed],
            concerns_fingerprint: changedFingerprint,
            concerns_changed: true,
          },
        },
      },
    };
    const posts: Array<Record<string, unknown>> = [];
    apiMock.post.mockImplementation((_url: string, body: Record<string, unknown>) => {
      posts.push(body);
      if (posts.length === 1) return Promise.reject(QC_409);
      if (posts.length === 2) return Promise.reject(changed409);
      return Promise.resolve({ data: { version: 1 } });
    });
    renderPage();

    fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));
    const dialog = await screen.findByRole('dialog', { name: /Sample-integrity QC acknowledgement required/ });
    expect(within(dialog).queryByRole('alert')).not.toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText(/Reason for signing out/), {
      target: { value: 'The pair was re-genotyped.' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: /Sign out anyway/ }));

    // Refused: the dialog lists the concerns as they are now and says why it is open again.
    const notice = await within(dialog).findByRole('alert');
    expect(notice).toHaveTextContent(
      'Nothing was signed out: the concerns changed after this dialog listed them. They are listed again as they are now. Read them, and give your reason again.',
    );
    expect(posts[1]).toMatchObject({ acknowledge_qc: true, qc_concerns_fingerprint: QC_FINGERPRINT });
    expect(
      within(within(dialog).getByRole('list', { name: 'Sample QC checks that failed' }))
        .getAllByRole('listitem')
        .map((item) => item.textContent),
    ).toEqual([QC_FAILED_PAIR, motherFailed]);
    // The reason written for the concerns shown before is not carried over to these.
    const reason = within(dialog).getByLabelText(/Reason for signing out/);
    expect(reason).toHaveValue('');
    expect(within(dialog).getByRole('button', { name: /Sign out anyway/ })).toBeDisabled();
    expect(screen.queryByText(/Signed out as version/)).not.toBeInTheDocument();

    fireEvent.change(reason, { target: { value: 'Both samples were re-genotyped; identities confirmed.' } });
    fireEvent.click(within(dialog).getByRole('button', { name: /Sign out anyway/ }));
    await waitFor(() => expect(posts).toHaveLength(3));
    expect(posts[2]).toMatchObject({
      acknowledge_qc: true,
      qc_acknowledgement_reason: 'Both samples were re-genotyped; identities confirmed.',
      qc_concerns_fingerprint: changedFingerprint,
    });
  });

  it('labels an off-scope assembly and does not offer sign-out', async () => {
    referenceMock.value = {
      ...GRCH38_REFERENCE,
      assemblyName: 'T2T-CHM13v2.0',
      assemblyValidated: false,
    };
    mockUnsignedFamily();
    renderPage();

    expect(await screen.findByText(/Not validated for clinical use/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Sign out report/ })).toBeDisabled();
  });

  it('shows the scope refusal as a refusal, never as the drift override', async () => {
    mockUnsignedFamily();
    apiMock.post.mockRejectedValue({
      response: {
        status: 409,
        data: {
          detail: {
            gate: 'assembly_scope',
            message: 'This family is on T2T-CHM13v2.0, which is not validated for clinical use.',
            assembly: 'T2T-CHM13v2.0',
            validated_assemblies: ['GRCh38'],
          },
        },
      },
    });
    renderPage();

    fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));

    expect(await screen.findByText(/Not signed out\./)).toBeInTheDocument();
    expect(screen.getByText(/T2T-CHM13v2\.0, which is not validated/)).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  // A family whose import is queued or running, whose variants another write holds, or with a
  // relative that is not read yet, is refused: no dialog offers to sign it out anyway.
  it.each([
    [
      'import_in_progress',
      'An import of this family’s data is in progress (import job job-7), so the report would be signed out from data that is incomplete or changing. Sign out once the import has finished.',
    ],
    [
      'variant_writes_in_progress',
      'This family’s variants are being written (by an import, an upload or a deletion) or its relatives’ haplotypes are being read, so the report would be signed out from data that is changing. Sign out once that has finished.',
    ],
    [
      'pgt_relatives_unread',
      'A relative’s haplotypes are still being read, so an embryo’s result may still change. Try again in a moment.',
    ],
    ['a_gate_this_page_does_not_know', 'Refused for a reason this page was not built for.'],
  ])('shows the %s refusal as a refusal, never as an override', async (gate, message) => {
    mockUnsignedFamily();
    apiMock.post.mockRejectedValue({
      response: { status: 409, data: { detail: { gate, message } } },
    });
    renderPage();

    fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));

    expect(await screen.findByText(/Not signed out\./)).toBeInTheDocument();
    expect(screen.getByText(message)).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.queryByText(/Evidence has changed/)).not.toBeInTheDocument();
  });

  // The reported variants are read within the family's project: with the catalogue failed the
  // report says it could not be prepared, never renders with none.
  it('does not render an empty report when the reference could not be loaded', async () => {
    const retry = vi.fn();
    referenceMock.value = {
      ...GRCH38_REFERENCE,
      assemblyName: undefined,
      assemblyValidated: undefined,
      isError: true,
      retry,
    };
    mockUnsignedFamily();
    renderPage();

    expect(await screen.findByText('Report could not be prepared')).toBeInTheDocument();
    expect(screen.getByText(/This is not a report without variants/)).toBeInTheDocument();
    expect(screen.queryByText(/This report summarises/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Sign out report/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(retry).toHaveBeenCalledTimes(1);
  });

  // TF-06 H15: an analyst analyses the family but signs nothing out; the button says why and
  // sends nothing.
  it('offers an analyst no sign-out, and says signing out is a supervisor’s', async () => {
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') {
        return Promise.resolve({
          data: { family_id: 'F1', requests: [], requested_panels: [], members: [], projects: [], read_only: false, can_sign_out: false },
        });
      }
      if (url.startsWith('/families/F1/small-variants')) {
        return Promise.resolve({ data: { variants: [], total: 0 } });
      }
      if (url === '/families/F1/report/sign-outs') {
        return Promise.resolve({ data: { family_id: 'F1', latest: null, submissions: [], latest_per_analysis: [], signouts: [] } });
      }
      return emptyAnswer(url);
    });
    renderPage();

    const signOut = await screen.findByRole('button', { name: /sign out report/i });
    await waitFor(() => expect(signOut).toBeDisabled());
    expect(signOut).toHaveAttribute('title', expect.stringMatching(/Signing out needs the supervisor role/));
    // Not read-only: the analyst still changes the family.
    expect(screen.queryByText('Read-only access')).not.toBeInTheDocument();
    fireEvent.click(signOut);
    expect(apiMock.post).not.toHaveBeenCalled();
  });

  // A reader in the family's project reads and prints the report but signs nothing out,
  // and is not shown the audit trail; the printout says why it holds none.
  it('lets a reader print the report but not sign it out, and says why the audit trail is not shown', async () => {
    const asked: string[] = [];
    apiMock.get.mockImplementation((url: string) => {
      asked.push(url);
      if (url === '/families/F1') {
        return Promise.resolve({ data: { family_id: 'F1', requests: [], requested_panels: [], members: [], projects: [], read_only: true } });
      }
      if (url.startsWith('/families/F1/small-variants')) {
        return Promise.resolve({ data: { variants: [], total: 0 } });
      }
      if (url === '/families/F1/report/sign-outs') {
        return Promise.resolve({ data: { family_id: 'F1', latest: null, submissions: [], latest_per_analysis: [], signouts: [] } });
      }
      return emptyAnswer(url);
    });
    renderPage();

    const signOut = await screen.findByRole('button', { name: /Sign out report/ });
    await waitFor(() => expect(signOut).toBeDisabled());
    expect(signOut).toHaveAttribute('title', expect.stringMatching(/you are a reader in this family/));
    expect(screen.getByRole('button', { name: 'Print report' })).toBeEnabled();
    expect(screen.getByText('Read-only access')).toBeInTheDocument();
    expect(screen.getByText('Clinical audit trail')).toBeInTheDocument();
    expect(screen.getByText(/Not shown: the audit trail is for analysts and administrators/)).toBeInTheDocument();
    // The trail is not asked for: the server refuses it to a reader.
    expect(asked.some((url) => url.includes('clinical-audit'))).toBe(false);
  });

  it('shows no scope label for a validated assembly', async () => {
    mockUnsignedFamily();
    renderPage();

    expect(await screen.findByRole('button', { name: /Sign out report/ })).toBeEnabled();
    expect(screen.queryByText(/Not validated for clinical use/)).not.toBeInTheDocument();
  });

  it('opens the acknowledgement dialog for an UNVERIFIABLE Sample QC (warn), not only a detected fail', async () => {
    // A swap that manifests as missing data blocks with overall_status 'warn'
    // (not 'fail'); the dialog must still fire and show the specific reason. Two samples
    // whose sex could not be checked read the same but for the sample each reason names;
    // the dialog shows the message as the 409 gives it, and each reason in the
    // list of the checks that could not run.
    const unverifiable = [
      'Sample PARTNER_A: no chrX genotypes available for sex inference.',
      'Sample PARTNER_B: no chrX genotypes available for sex inference.',
    ];
    const message =
      "A sample-integrity check that confirms the pedigree or a sample's identity could not run. A sample swap can present as missing data rather than a mismatch. Resolve each concern listed, or acknowledge them with a reason to sign out anyway.";
    const UNVERIFIABLE_QC_409 = {
      response: {
        status: 409,
        data: {
          detail: {
            gate: 'sample_qc',
            message,
            qc_summary: { overall_status: 'warn', messages: [] },
            failed_checks: [],
            unverifiable_checks: unverifiable,
            nipt_failed_checks: [],
            warning_checks: [],
          },
        },
      },
    };
    mockUnsignedFamily();
    const posts: Array<Record<string, unknown>> = [];
    apiMock.post.mockImplementation((_url: string, body: Record<string, unknown>) => {
      posts.push(body);
      return posts.length === 1
        ? Promise.reject(UNVERIFIABLE_QC_409)
        : Promise.resolve({ data: { version: 1 } });
    });
    renderPage();

    fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));
    const dialog = await screen.findByRole('dialog', { name: /acknowledgement required/i });
    expect(within(dialog).getByText(message)).toBeInTheDocument();
    expect(
      within(within(dialog).getByRole('list', { name: 'Checks that could not run' }))
        .getAllByRole('listitem')
        .map((item) => item.textContent),
    ).toEqual(unverifiable);

    fireEvent.change(screen.getByLabelText(/Reason for signing out/), {
      target: { value: 'Both partners were sexed by karyotype.' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Sign out anyway/ }));

    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[1]).toMatchObject({ acknowledge_qc: true });
  });

  it('lists a check that could not run beside a failure, each group under its heading, before the reason', async () => {
    // The Sample QC failed, and the sex of a relative whom no relatedness check covers could
    // not be checked. The dialog listed only the failure and the warning (`qc_summary`): the
    // check that could not run, which the 409 names, was not on the page, so the reason
    // written there might not cover it. Each group the 409 names is listed under its heading,
    // each concern naming its sample, before the reason is written.
    const relativeUnchecked = 'Sample RELATIVE: no chrX genotypes available for sex inference.';
    const parentsRelated =
      'Samples FATHER and MOTHER: parents look third-degree — possible consanguinity (kinship 0.060, IBS0 1.00%, 5000 sites).';
    const message =
      "Sample-integrity QC status is 'fail' (possible sample or pedigree swap — TF-06 H4). A sample-integrity check that confirms the pedigree or a sample's identity could not run. A sample swap can present as missing data rather than a mismatch. Resolve each concern listed, or acknowledge them with a reason to sign out anyway.";
    mockUnsignedFamily();
    const posts: Array<Record<string, unknown>> = [];
    apiMock.post.mockImplementation((_url: string, body: Record<string, unknown>) => {
      posts.push(body);
      return posts.length === 1
        ? Promise.reject({
            response: {
              status: 409,
              data: {
                detail: {
                  gate: 'sample_qc',
                  message,
                  qc_summary: { overall_status: 'fail', messages: [QC_FAILED_PAIR, parentsRelated] },
                  failed_checks: [QC_FAILED_PAIR],
                  unverifiable_checks: [relativeUnchecked],
                  nipt_failed_checks: [],
                  warning_checks: [parentsRelated],
                },
              },
            },
          })
        : Promise.resolve({ data: { version: 1 } });
    });
    renderPage();

    fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));
    const dialog = await screen.findByRole('dialog', {
      name: 'Sample-integrity QC acknowledgement required',
    });
    expect(within(dialog).getByText(message)).toBeInTheDocument();
    expect(within(dialog).getByText(relativeUnchecked)).toBeInTheDocument();
    const group = (name: string) =>
      within(within(dialog).getByRole('list', { name }))
        .getAllByRole('listitem')
        .map((item) => item.textContent);
    expect(group('Sample QC checks that failed')).toEqual([QC_FAILED_PAIR]);
    expect(group('Checks that could not run')).toEqual([relativeUnchecked]);
    expect(group('Warnings, which do not stop the sign-out on their own')).toEqual([parentsRelated]);
    // Each concern once; a group with nothing in it is not shown.
    expect(within(dialog).getAllByRole('listitem')).toHaveLength(3);
    expect(
      within(dialog).queryByRole('list', { name: 'NIPT quality checks that failed' }),
    ).not.toBeInTheDocument();
    // Every group comes before the reason that acknowledges them.
    const reason = within(dialog).getByLabelText(
      'Reason for signing out despite the QC concerns listed (required)',
    );
    for (const list of within(dialog).getAllByRole('list')) {
      expect(list.compareDocumentPosition(reason) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }

    fireEvent.change(reason, {
      target: { value: 'Father re-sampled; the relative was sexed by karyotype.' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Sign out anyway' }));

    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[1]).toMatchObject({
      acknowledge_qc: true,
      qc_acknowledgement_reason: 'Father re-sampled; the relative was sexed by karyotype.',
    });
  });

  it('shows a conventional NIPT family’s live result where it is signed out', async () => {
    const result = {
      family_id: 'F1',
      samples: [
        {
          sample_id: 'CFDNA1',
          qc_file: 'CFDNA1_qc.json',
          status: 'result',
          no_result_reasons: [],
          fetal_fraction: { effective: 0.1, active: 0.08 },
          fetal_sex: 'F',
          sca: { call: 'XX', is_aneuploid: false, confidence: 0.998 },
          limits_of_detection: { lod_ff_35mb: null, lod_ff_3mb: null, segmental_assessed_from_mb: 3, statement: 'Segmental CNVs are assessed from 3 Mb.' },
          read_metrics: {},
          warnings: ['ccnv warns of a low fetal fraction'],
          targets: [
            { target: '1', verdict: 'low_risk', reasons: [], claimed: false, assessment: null },
            {
              target: '8',
              verdict: 'inconclusive',
              reasons: ['its origin is MATERNAL_MOSAIC'],
              claimed: false,
              assessment: {
                assessment: 'agreed',
                note: null,
                assessed_verdict: 'inconclusive',
                current: true,
                updated_by: 'analyst',
                updated_at: '2026-11-20T13:00:00Z',
              },
            },
            { target: '13', verdict: 'low_risk', reasons: [], claimed: true, assessment: null },
            { target: '18', verdict: 'low_risk', reasons: [], claimed: true, assessment: null },
            { target: '21', verdict: 'high_risk', reasons: ['|z| 9.0 at or above 3'], claimed: true, assessment: null },
            { target: 'sex_chromosomes', verdict: 'low_risk', reasons: [], claimed: true, assessment: null },
            {
              target: 'segmental',
              verdict: 'high_risk',
              reasons: ['chr22:18000000-26000000: |z| 4.2 at or above 3'],
              claimed: false,
              assessment: null,
            },
          ],
          findings: [
            // Another finding under the same target, not of its verdict: it says so itself.
            {
              ...segmentalLoss,
              chrom: '4',
              cytoband: null,
              verdict: 'inconclusive',
              reasons: ['its origin is MATERNAL_UNINHERITED'],
              genes: { count: 40, dosage_sensitive: [], dosage_unread: 0, dosage_releases: [] },
              known_cnv_regions: [],
            },
            segmentalLoss,
            // A finding that is low risk is on the cNIPT page alone.
            { ...segmentalLoss, chrom: '5', cytoband: '5q14', verdict: 'low_risk' },
          ],
          bounds: [
            { key: 'cnipt.fetal_fraction', label: 'cNIPT: fetal fraction', unit: 'fraction', error_value: 0.04, provisional: true },
          ],
          rule: { threshold_profile: 'nipt_conventional', whole_chromosome_share: 0.5, maternal_or_mosaic_origins: [] },
        },
      ],
    };
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/F1') {
        return Promise.resolve({
          data: { family_id: 'F1', requests: [], requested_panels: [], members: [], projects: [], can_sign_out: true, metadata: { analyses: ['conventional_nipt'] } },
        });
      }
      if (url === '/families/F1/cnipt') return Promise.resolve({ data: result });
      if (url === '/families/F1/report/sign-outs') {
        return Promise.resolve({ data: { family_id: 'F1', latest: null, submissions: [], latest_per_analysis: [], signouts: [] } });
      }
      return Promise.resolve({ data: url.startsWith('/families/F1/small-variants') ? { variants: [], total: 0 } : [] });
    });
    renderPage();

    const block = await screen.findByRole('region', { name: 'Conventional NIPT result' });
    // ccnv's warnings, as the cNIPT page and the signed view show them.
    expect(within(await within(block).findByRole('list', { name: 'Warnings of CFDNA1' })).getByRole('listitem')).toHaveTextContent(
      'ccnv warns of a low fetal fraction',
    );
    expect(
      within(within(block).getByRole('list', { name: 'Result of CFDNA1' }))
        .getAllByRole('listitem')
        .map((item) => item.textContent),
    ).toEqual([
      'Chromosome 21 (T21): High risk — |z| 9.0 at or above 3Assessment: none',
      'Chromosome 18 (T18): Low risk',
      'Chromosome 13 (T13): Low risk',
      'Sex chromosomes: Low risk',
      'Segmental CNVs (outside the validated claim): High risk — chr22:18000000-26000000: |z| 4.2 at or above 3' +
        'chr4:18000000-26000000, 8 Mb loss: Inconclusive — its origin is MATERNAL_UNINHERITED · ' +
        '40 genes, none with ClinGen HI 3 · Known CNV regions: it matches none' +
        'chr22:18000000-26000000 (22q11.21-22q12.1), 8 Mb loss: High risk · 120 genes, ClinGen HI 3: GENE_A · ' +
        'Known CNV regions: REGION_A (ClinGen recurrent CNV region, HI 3, TS 2, whole region)Assessment: none',
      'Chromosome 8 (outside the validated claim): Inconclusive — its origin is MATERNAL_MOSAIC' +
        'Assessment: Agreed with the result (analyst, 2026-11-20 13:00 UTC)',
      'The other autosome (outside the validated claim): Low risk',
    ]);
    expect(block).toHaveTextContent('Maternal plasma CFDNA1 · fetal fraction 10.0% · fetal sex F');
    expect(block).toHaveTextContent(
      'The result rests on provisional bounds, which QA has not set: fetal fraction. Signing out asks for an acknowledgement.',
    );
    expect(within(block).getByRole('link', { name: 'Open the cNIPT page' })).toHaveAttribute('href', '/families/F1/cnipt');
  });

  it('shows no conventional NIPT result for another family', async () => {
    mockUnsignedFamily();
    renderPage();
    await screen.findByRole('button', { name: /Sign out report/ });
    expect(screen.queryByRole('region', { name: 'Conventional NIPT result' })).not.toBeInTheDocument();
    expect(apiMock.get).not.toHaveBeenCalledWith('/families/F1/cnipt', expect.anything());
  });

  it('lists a conventional NIPT plasma without a result in a group of its own, before the reason', async () => {
    const noResult =
      'Sample CFDNA1 (cNIPT maternal plasma): no result — the fetal fraction (3.1%) is below 4.0%.';
    const message =
      'A conventional NIPT plasma has no result, or its result rests on provisional bounds. Resolve each concern listed, or acknowledge them with a reason to sign out anyway.';
    mockUnsignedFamily();
    const posts: Array<Record<string, unknown>> = [];
    apiMock.post.mockImplementation((_url: string, body: Record<string, unknown>) => {
      posts.push(body);
      return posts.length === 1
        ? Promise.reject({
            response: {
              status: 409,
              data: {
                detail: {
                  gate: 'sample_qc',
                  message,
                  qc_summary: { overall_status: 'pass', messages: [noResult] },
                  failed_checks: [],
                  unverifiable_checks: [],
                  nipt_failed_checks: [],
                  cnipt_concerns: [noResult],
                  warning_checks: [],
                },
              },
            },
          })
        : Promise.resolve({ data: { version: 1 } });
    });
    renderPage();

    fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));
    const dialog = await screen.findByRole('dialog', {
      name: 'Sample-integrity QC acknowledgement required',
    });
    expect(within(dialog).getByText(message)).toBeInTheDocument();
    expect(
      within(within(dialog).getByRole('list', { name: 'Conventional NIPT: no result, or provisional bounds' }))
        .getAllByRole('listitem')
        .map((item) => item.textContent),
    ).toEqual([noResult]);
    expect(within(dialog).getAllByRole('listitem')).toHaveLength(1);

    fireEvent.change(
      within(dialog).getByLabelText('Reason for signing out despite the QC concerns listed (required)'),
      { target: { value: 'No result reported; a new sample is requested.' } },
    );
    fireEvent.click(within(dialog).getByRole('button', { name: 'Sign out anyway' }));
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[1]).toMatchObject({ acknowledge_qc: true });
  });

  const checkResult = (overrides: Record<string, unknown>) =>
    Promise.resolve({
      data: {
        family_id: 'F1',
        version: 2,
        content_hash: 'abc123def456',
        matches: true,
        changed_sections: [],
        checked_at: '2026-09-28T10:00:00Z',
        ...overrides,
      },
    });


  // REQ-TRACE-007, TF-06 H9: a signed version is rendered from its frozen record alone — never
  // from live data — and Print prints it. The live report is always labelled as not the
  // signed version, even when its content matches.
  const SIGNED_ENTRY = {
    version: 2,
    // The family holds no analysis: its records close it whole.
    analysis_type: null as string | null,
    signed_out_by: 'lab-signer',
    signed_out_at: '2026-06-25T10:00:00Z',
    content_hash: 'abc123def456',
    report_code: '7KQM2X-2-4PHT',
    outcome: { code: 'finding', label: 'Reportable finding', contradicted_by: [], reason: null },
    software_version: '0.1.0',
    git_sha: 'abc1234def567',
    qc_status: 'pass',
    qc_acknowledged: false,
    qc_acknowledgement_reason: null,
    drift_acknowledged: false,
    drift_acknowledgement_reason: null,
    import_incomplete_failed_datasets: null,
    import_incomplete_job_id: null,
    import_incomplete_acknowledged: false,
    import_incomplete_acknowledgement_reason: null,
    verified: null,
  };
  const V1_ENTRY = {
    ...SIGNED_ENTRY,
    version: 1,
    signed_out_by: 'alice',
    signed_out_at: '2026-06-20T09:00:00Z',
    content_hash: 'v1hash',
    report_code: '7KQM2X-1-B3HV',
  };

  // What was signed. It differs from the live data of mockApi (BRCA1, its gene profile, its
  // note, ClinVar 2026-05), so anything live on the signed view would show.
  const SIGNED_SNAPSHOT = {
    ...SIGNED_ANALYSIS,
    family_id: 'F1',
    family_purpose: 'patient' as const,
    request_id: null,
    analysis_type: null,
    assembly: 'GRCh38',
    modules: [
      { key: 'assembly', label: 'Reference assembly', version: 'GRCh38', detail: '2013-12-01', layer: 'reference', by_modality: null },
      { key: 'clinvar', label: 'ClinVar', version: '2026-04', detail: null, layer: 'pipeline', by_modality: null },
    ],
    software: { version: '0.1.0', git_sha: 'abc1234def567' },
    drift: { checked: 1, drifted_count: 0, drifted: [] },
    structural_drift: { checked: 0, drifted_count: 0, drifted: [] },
    sample_qc: {
      overall_status: 'pass',
      application: 'wgs',
      application_label: 'Trio WGS',
      application_summary: '',
      genotype_source: null,
      sex_checks: [
        { sample_id: 'PROBAND', recorded_sex: 'male', inferred_sex: 'male', x_het_rate: 0.01, x_sites: 1000, status: 'pass', message: 'Recorded and inferred sex agree.' },
      ],
      relatedness_checks: [],
      contamination: [],
      mendelian_checks: [],
      paternity_check: null,
      fetal_sex_check: null,
      category_qc_check: null,
      autosomal_sites: 10000,
      notes: [],
    },
    sequencing_qc: {
      analyses: {
        long_read_wgs: {
          profiles: [{ key: 'default', label: 'WGS default' }],
          thresholds: {},
          samples: {
            PROBAND: {
              verdict: 'warn',
              metrics: [
                { metric_key: 'mean_coverage', label: 'Mean coverage', unit: '×', direction: 'lower_is_worse', value: 18, warn_value: 20, error_value: 10, verdict: 'warn', warn_profile_key: 'default', error_profile_key: 'default' },
                // A value without a cut-off: shown as frozen, not judged.
                { metric_key: 'pgt.allele_dropout_rate', label: 'Allele drop-out (ADO)', unit: '%', direction: 'higher_is_worse', value: 17.46, warn_value: null, error_value: null, verdict: 'skip', warn_profile_key: null, error_profile_key: null },
              ],
              breached: ['mean_coverage'],
            },
          },
        },
      },
      unavailable: null,
    },
    import_incomplete: null,
    import_unfinished: {},
    package_source_changes: [],
    reported_variants: [
      {
        variant_id: '17-43000000-A-G',
        classification: 'Likely pathogenic - class 4',
        class_shown: 'Likely pathogenic - class 4',
        classified_for: { condition: 'Synthetic disorder 1', condition_id: 'MONDO:0000001', inheritance: 'AD' as const },
        classified_by: 'analyst',
        classified_at: '2026-06-24T08:30:00+00:00',
        acmg_class: 'acmg_class_4',
        acmg: {
          criteria: [
            { code: 'PS3', strength: 'strong', accepted: true, evidence: 'Functional assay shows loss of function.', auto_suggested: false },
            { code: 'PM2', strength: 'moderate', accepted: true, evidence: null, auto_suggested: true },
            { code: 'PP3', strength: 'supporting', accepted: true, evidence: null, auto_suggested: true },
            { code: 'BP4', strength: 'supporting', accepted: false, evidence: null, auto_suggested: true },
          ],
          point_total: 7,
          classification: 'Likely pathogenic - class 4',
          vus_tier: null,
        },
        tags: ['acmg_class_4', 'report'],
        note: 'Interpretation as signed.',
        compound_het: null,
        evidence_snapshot: {
          annotation_version: 'v1',
          annotation_set_hash: 'h1',
          captured_at: '2026-06-20T08:30:00+00:00',
          transcript_id: null,
          consequence: {},
          frequencies: {},
          in_silico: {},
          gene_constraint: null,
          clinvar_coga: [
            {
              alt: 'G',
              status: 'in_release',
              release: '2026-06-15',
              classification: 'Pathogenic',
              review_status: 'reviewed by expert panel',
              stars: 3,
              conditions: ['Synthetic disorder 1'],
              conflicting: [],
              variation_id: 900001,
              included_only: false,
            },
          ],
        },
      },
    ],
    reported_structural_variants: [
      {
        variant_id: '2-1000-50000-DEL---',
        classification: 'Pathogenic - class 5',
        class_shown: 'Pathogenic - class 5',
        classified_for: null,
        classified_by: 'lab-signer',
        classified_at: '2026-06-24T09:00:00+00:00',
        cnv_class: 'cnv_class_5',
        cnv_point_total: 1,
        cnv_acmg: {
          kind: 'loss',
          criteria: [{ code: '2A', points: 1, accepted: true, evidence: 'Covers the HI region.', auto_suggested: false }],
          point_total: 1,
          classification: 'Pathogenic - class 5',
        },
        tags: ['report'],
        note: null,
        evidence_snapshot: null,
      },
    ],
    carrier_couple: null,
    pregnancy: null,
    pgt_analysis: null,
    nipt: null,
    cnipt: null,
    repeat_expansion_reviews: [],
    paraphase_reviews: [],
    finding_review_drift: { checked: 0, drifted_count: 0, drifted: [] },
    unreviewed_findings: [],
    version: 2,
    generated_at: '2026-06-25T10:00:00+00:00',
    signed_out_by: 'lab-signer',
    outcome: { code: 'finding', label: 'Reportable finding', contradicted_by: [], reason: null },
    amendment: null,
    acknowledged_drift: false,
    drift_acknowledgement_reason: null,
    acknowledged_qc: false,
    qc_acknowledgement_reason: null,
    acknowledged_import_incomplete: false,
    import_incomplete_acknowledgement_reason: null,
    acknowledged_package_source_change: false,
    package_source_change_acknowledgement_reason: null,
    acknowledged_unreviewed_findings: false,
    unreviewed_findings_acknowledgement_reason: null,
    indications_confirmed: false,
  } satisfies ReportSnapshot;

  /** The newest of each analysis's versions (`versions` newest first), as the server lists them. */
  const latestPerAnalysis = (versions: Array<Record<string, unknown>>) => {
    const newest = new Map<unknown, Record<string, unknown>>();
    versions.forEach((entry) => {
      if (!newest.has(entry.analysis_type ?? null)) newest.set(entry.analysis_type ?? null, entry);
    });
    return [...newest.values()];
  };

  type SignedCase = {
    versions?: Array<Record<string, unknown>>;
    snapshot?: ReportSnapshot;
    detail?: (version: number) => Promise<unknown>;
    check?: () => Promise<unknown>;
  };

  /** A signed case: the live data of mockApi, and signed versions whose records differ from it. */
  function mockSignedCase({
    versions = [SIGNED_ENTRY],
    snapshot = SIGNED_SNAPSHOT,
    detail,
    check = () => checkResult({ matches: true }),
  }: SignedCase = {}) {
    mockApi();
    const base = apiMock.get.getMockImplementation()!;
    apiMock.get.mockImplementation((url: string, config?: unknown) => {
      if (url === '/families/F1/report/sign-outs') {
        return Promise.resolve({
          data: { family_id: 'F1', latest: versions[0], submissions: [], latest_per_analysis: latestPerAnalysis(versions), signouts: versions },
        });
      }
      if (url === '/families/F1/report/sign-out-check') return check();
      const signed = url.match(/^\/families\/F1\/report\/sign-outs\/(\d+)$/);
      if (signed) {
        const version = Number(signed[1]);
        if (detail) return detail(version);
        const entry = versions.find((candidate) => candidate.version === version);
        return entry
          ? Promise.resolve({
              data: { ...entry, verified: true, snapshot: { ...snapshot, version }, not_captured: [] },
            })
          : Promise.reject({ response: { status: 404, data: { detail: 'Sign-out version not found' } } });
      }
      return base(url, config);
    });
  }

  const LIVE_ONLY_REQUESTS = [
    '/families/F1/small-variants',
    '/families/F1/structural-variants',
    '/genes/profile',
    '/families/F1/hpo',
    '/families/F1/annotation-manifest',
    '/families/F1/classification-drift',
    '/families/F1/clinical-audit',
    '/families/F1/repeat-expansions',
    '/families/F1/paraphase',
  ];

  /**
   * The page at `path` downloads signed version 2 as it is stored (`GET …/sign-outs/2`) when its
   * `button` is clicked: a blob link clicked once, and its URL revoked after.
   */
  const expectSignedVersionDownload = async (path: string, button: string | RegExp) => {
    const createObjectURL = vi.fn(() => 'blob:signed');
    const revokeObjectURL = vi.fn();
    Object.assign(URL, { createObjectURL, revokeObjectURL });
    // jsdom cannot navigate to a blob: URL; the click itself is what we need.
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    renderPage(undefined, path);

    fireEvent.click(await screen.findByRole('button', { name: button }));
    await waitFor(() => expect(createObjectURL).toHaveBeenCalledTimes(1));
    expect(apiMock.get).toHaveBeenCalledWith('/families/F1/report/sign-outs/2');
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:signed');
    expect(clickSpy).toHaveBeenCalledTimes(1);
    clickSpy.mockRestore();
  };

  const signedRecordCard = async (version = 2) =>
    (await screen.findByText(new RegExp(`^Signed version ${version} — signed out by`))).closest(
      'section',
    ) as HTMLElement;

  describe('a signed case', () => {
    it('opens on its latest signed version, rendered from the frozen record alone', async () => {
      mockSignedCase();
      const { container } = renderPage();

      const card = await signedRecordCard();
      expect(card).toHaveTextContent('Signed version 2 — signed out by lab-signer on 2026-06-25 10:00 UTC');
      expect(card).toHaveTextContent('Content hash abc123def456');
      expect(card).toHaveTextContent('The stored record matches its content hash.');
      expect(card).toHaveTextContent('Signed with CoGA 0.1.0 (abc1234)');
      expect(card).toHaveTextContent('This is the latest signed version.');
      expect(screen.getByText('Clinical report — signed version 2')).toBeInTheDocument();
      expect(screen.getByText('Reference assembly as signed: GRCh38')).toBeInTheDocument();

      // The reported small variant as signed: classification, the accepted criteria, the
      // evidence frozen when it was classified, and the note.
      const variant = screen.getByRole('heading', { name: '17-43000000-A-G' }).closest('article')!;
      expect(variant).toHaveTextContent('Likely pathogenic - class 4 · 7 pts');
      expect(variant).toHaveTextContent('based on PS3, PM2 and PP3');
      expect(variant).toHaveTextContent('Classified for Synthetic disorder 1 (MONDO:0000001), autosomal dominant.');
      // Who gave the class, which is not who signed the version; for the SV it is.
      expect(variant).toHaveTextContent('Classified by analyst on 2026-06-24 08:30 UTC.');
      expect(within(variant).queryByText('BP4')).not.toBeInTheDocument();
      expect(variant).toHaveTextContent('Evidence: Functional assay shows loss of function.');
      expect(variant).toHaveTextContent(
        'The evidence was frozen when the variant was classified (2026-06-20 08:30 UTC), with annotation version v1.',
      );
      expect(variant).toHaveTextContent('ClinVar 2026-06-15: Pathogenic ★★★☆ (reviewed by expert panel).');
      expect(variant).not.toHaveTextContent('CoGA');
      expect(variant).toHaveTextContent('Interpretation as signed.');
      expect(variant).toHaveTextContent('Tags: acmg_class_4, report');

      const sv = screen.getByRole('heading', { name: 'Structural variant 2-1000-50000-DEL---' }).closest('article')!;
      expect(sv).toHaveTextContent('Pathogenic - class 5 · +1.00 pts');
      expect(sv).toHaveTextContent('The signed record names no condition for this class.');
      expect(sv).toHaveTextContent('Classified by lab-signer on 2026-06-24 09:00 UTC, who also signed this version.');
      expect(sv).toHaveTextContent('2A+1.00 pts');
      expect(sv).toHaveTextContent('Evidence: Covers the HI region.');

      // The checks frozen at sign-out.
      const checks = screen.getByRole('heading', { name: 'Checks at sign-out' }).closest('section')!;
      expect(checks).toHaveTextContent('Overall: Pass (Trio WGS).');
      expect(checks).toHaveTextContent('Sex of PROBAND: Pass — Recorded and inferred sex agree.');
      expect(checks).toHaveTextContent(
        'PROBAND: Warning — Mean coverage 18 × (Warning; warning 20 ×, fail 10 ×); Allele drop-out (ADO) 17.5%',
      );
      expect(checks).toHaveTextContent('The family’s data had imported completely.');
      expect(checks).toHaveTextContent('The package folder the family’s data came from was as it was imported');
      expect(screen.getByText(/No reported classification had changed evidence/)).toHaveTextContent(
        'No reported classification had changed evidence when this version was signed (1 checked).',
      );
      // The record holds the SV/CNV drift check too, so no note says it is missing.
      expect(screen.queryByText(/holds no drift check of the structural-variant/)).not.toBeInTheDocument();

      // The footer: the versions and the build as signed, and the build that rendered it.
      const footer = container.querySelector('footer')!;
      expect(footer).toHaveTextContent(
        'Modules & versions as signed: Reference assembly GRCh38 (2013-12-01) · ClinVar 2026-04',
      );
      expect(footer).toHaveTextContent('Signed with: CoGA 0.1.0 (abc1234)');
      expect(await within(footer).findByText('CoGA 0.2.0 (0123456)')).toBeInTheDocument();
      expect(footer).toHaveTextContent('Rendered by: CoGA 0.2.0 (0123456)');
      expect(footer).toHaveTextContent('In-house IVD per IVDR Article 5(5)');

      // Nothing on it comes from the family's current data: none of it is asked for.
      expect(screen.queryByText(/BRCA1/)).not.toBeInTheDocument();
      expect(screen.queryByText(/tumour suppressor/)).not.toBeInTheDocument();
      expect(screen.queryByText(/Strong candidate/)).not.toBeInTheDocument();
      expect(screen.queryByText(/2026-05/)).not.toBeInTheDocument();
      const requested = apiMock.get.mock.calls.map(([url]) => String(url));
      LIVE_ONLY_REQUESTS.forEach((live) =>
        expect(requested.filter((url) => url.startsWith(live))).toEqual([]),
      );
      // The latest intact signed version prints without a notice.
      expect(container.querySelector('.report-print-notice')).toBeNull();
    });

    // ClinGen CNV points as the classifier writes them: signed and to two decimals, since
    // the class thresholds (0.99 / 0.90 / -0.90 / -0.99) differ in the second one.
    it('writes a CNV classification’s points to two decimals, as the classifier does', async () => {
      mockSignedCase({
        snapshot: {
          ...SIGNED_SNAPSHOT,
          reported_structural_variants: [
            {
              variant_id: '2-1000-50000-DEL---',
              classification: 'Uncertain significance - class 3',
              class_shown: 'Uncertain significance - class 3',
              classified_for: null,
              classified_by: null,
              classified_at: null,
              cnv_class: 'cnv_class_3',
              cnv_point_total: 0.6,
              evidence_snapshot: null,
              cnv_acmg: {
                kind: 'loss',
                criteria: [
                  { code: '1A', points: 0, accepted: true, evidence: null, auto_suggested: false },
                  { code: '2C-1', points: 0.9, accepted: true, evidence: null, auto_suggested: false },
                  { code: '4J', points: -0.3, accepted: true, evidence: null, auto_suggested: false },
                ],
                point_total: 0.6,
                classification: 'Uncertain significance - class 3',
              },
              tags: ['report'],
              note: null,
            },
          ],
        },
      });
      renderPage();

      const sv = (await screen.findByRole('heading', { name: 'Structural variant 2-1000-50000-DEL---' })).closest(
        'article',
      )!;
      expect(sv).toHaveTextContent('Uncertain significance - class 3 · +0.60 pts');
      expect(sv).toHaveTextContent('1A0.00 pts');
      expect(sv).toHaveTextContent('2C-1+0.90 pts');
      expect(sv).toHaveTextContent('4J-0.30 pts');
      // A small variant's ACMG points are whole and keep their own format.
      const variant = screen.getByRole('heading', { name: '17-43000000-A-G' }).closest('article')!;
      expect(variant).toHaveTextContent('Likely pathogenic - class 4 · 7 pts');
    });

    it('says that the record of a family that is no patient’s is of no patient', async () => {
      mockSignedCase({ snapshot: { ...SIGNED_SNAPSHOT, family_purpose: 'eqa' } });
      renderPage();
      const note = (await screen.findByText('External quality assessment (EQA) family.')).closest('p')!;
      expect(note).toHaveTextContent('External quality assessment (EQA) family. This record is of no patient.');
    });

    it('names the request its analysis answers, or says that it had none', async () => {
      mockSignedCase({ snapshot: { ...SIGNED_SNAPSHOT, request_id: 'REQ-1' } });
      const { unmount } = renderPage();
      expect((await screen.findByText('REQ-1')).closest('p')).toHaveTextContent('for request REQ-1.');
      unmount();
      mockSignedCase();
      renderPage();
      expect(await screen.findByText(/whose analysis had no request number\./)).toBeInTheDocument();
    });

    it('says what the signed record does not hold, for the report and for each variant', async () => {
      mockSignedCase();
      renderPage();

      const note = (await screen.findByRole('heading', { name: 'Not in the signed record' })).closest(
        'section',
      )!;
      expect(note).toHaveTextContent('the population frequency and the in silico predictions the live report shows');
      expect(note).toHaveTextContent('the segregation in the family');
      // The members the analysis read are in the record (`members`), so the note does not name them.
      expect(note).not.toHaveTextContent('members');
      expect(note).toHaveTextContent('the gene description, its associated conditions and its gene panels');
      expect(note).toHaveTextContent('the overlap of the phenotype (HPO) terms with the gene');
      expect(note).toHaveTextContent('the clinical audit trail and the analysis pipeline settings');
      // Said on each variant card, which prints on its own.
      expect(screen.getAllByText('Not in the signed record: the segregation, and what is known of the gene.')).toHaveLength(2);
    });

    // The signed analysis record (owner decisions of 2026-10-14): what the analysis looked at,
    // what the record is, and the report code the EPD report quotes, all from the record.
    it('shows what the analysis looked at, as the record froze it', async () => {
      mockSignedCase({ snapshot: { ...SIGNED_SNAPSHOT, ...SIGNED_ANALYSIS } });
      const { container } = renderPage();

      const card = await signedRecordCard();
      // What the record is, and the code the EPD report refers to it by: printed, not only shown.
      expect(card).toHaveTextContent(SIGNED_STATEMENT);
      const code = within(card).getByText('Report code').closest('p')!;
      expect(code).toHaveTextContent('Report code 7KQM2X-2-4PHT');
      expect(code.closest('.no-print')).toBeNull();

      // Each reported variant as the analyst reviewed it: gene, transcript, HGVS, consequence,
      // and each sample's genotype.
      const variant = screen.getByRole('heading', { name: '17-43000000-A-G' }).closest('article')!;
      const description = within(variant).getByRole('heading', { name: 'Variant description as reviewed' }).parentElement!;
      expect(description).toHaveTextContent('GENE_PATH c.10A>G p.(Lys4Arg), missense variant (MODERATE)');
      expect(description).toHaveTextContent('17:43,000,000 A → G · NC_000017.11:g.43000000A>G · transcript ENST01 (MANE Select) · callset clair3');
      expect(description).toHaveTextContent('MOTHER 0/0 (depth 28, GQ 60)');
      expect(description).toHaveTextContent('PROBAND 0/1 (depth 30, AD 15,15, VAF 0.5)');
      const sv = screen.getByRole('heading', { name: 'Structural variant 2-1000-50000-DEL---' }).closest('article')!;
      expect(sv).toHaveTextContent('Deletion (copy loss), 2:1,000-50,000, 49,000 bp, 2p25.3, caller needlr');
      expect(sv).toHaveTextContent(
        'Exonic; as the card ranked them: GENE_DEL exons 2–3 of 12, both ends inside the gene, transcript ENST_DEL (MANE Select); ' +
          'GENE_IN intron 1 of 4, transcript ENST_IN · the annotation names GENE_DEL, GENE_BESIDE',
      );
      expect(sv).toHaveTextContent('PROBAND 0/1 (copy number 1, 18 supporting reads, QUAL 60)');
      // The record now holds the description; it still lacks the rest of the live report.
      expect(screen.getAllByText('Not in the signed record: the segregation, and what is known of the gene.')).toHaveLength(2);
      const absent = screen.getByRole('heading', { name: 'Not in the signed record' }).closest('section')!;
      expect(absent).toHaveTextContent('its description as the analyst reviewed it');
      expect(absent).toHaveTextContent('the population frequency and the in silico predictions the live report shows');
      expect(absent).not.toHaveTextContent('the variant description:');

      const section = (name: string) => screen.getByRole('heading', { name }).closest('section')!;
      expect(section('Gene panels applied')).toHaveTextContent(
        'Epilepsy, version 2, 120 genes; PanelApp panel 402, version 3.1 (confidence levels 3), imported 2026-09-01 08:00 UTC; first applied 2026-10-10 09:00 UTC by analyst',
      );
      expect(section('Repeat expansions')).toHaveTextContent(
        'HTT (HD_HTT), Huntington disease: Pathogenic (inheritance AD; grey zone from 27, pathogenic from 36; motif CAG). PROBAND 0/1: 18, 40 repeats — Pathogenic',
      );
      expect(section('Repeat expansions')).toHaveTextContent(
        'against the repeat catalogue of 96 loci (CoGA built-in, STRchive), digest abcdef012345',
      );
      expect(section('Paraphase')).toHaveTextContent(
        'SMN1 (SMN1/SMN2) — status by smn1_cn: pathogenic = 0, carrier = 1, normal ≥ 2. PROBAND: Carrier (SMN1 CN 1), copy-number change',
      );
      // The loci and regions without an answer, as frozen beside the calls.
      expect(section('Repeat expansions')).toHaveTextContent(
        'No answer at 4 repeat loci. This is not a normal result.' +
          'PROBAND: not in the file under a name CoGA knows — FMR1 (Fragile X syndrome)',
      );
      expect(section('Repeat expansions')).toHaveTextContent('PROBAND_M has no repeat calls.');
      expect(section('Paraphase')).toHaveTextContent('STRC (Autosomal recessive hearing loss 16)');
      expect(section('Paraphase')).toHaveTextContent('GBA (GBA/GBAP1) — no automatic call. No sample has a result.');
      // A region read by its alleles names its rule and what it read of each call.
      expect(section('Paraphase')).toHaveTextContent(
        'RCCX (RCCX module) — review unless phasing_success and 2 labels in annotated_alleles, each one of WT, ' +
          'pseudogene_deletion, duplication_WT_plus_…. PROBAND: Review (Total CN 4), alleles WT / deletion_P31L,G111Vfs',
      );
      const reference = section('Reference-data releases');
      expect(reference).toHaveTextContent(
        'Gene reference, for the reported variants’ genes: ClinGen dosage 2026-09-30 and 2026-08-30 · HGNC 2026-09-01',
      );
      expect(reference).toHaveTextContent('Not in the gene reference: NOT_LOADED.');
      expect(reference).toHaveTextContent(
        'Clinical CNV knowledgebase: clinical-cnv-kb, loaded 2026-10-01 09:00 UTC (release not stated)',
      );
      expect(reference).toHaveTextContent(
        'ClinVar: 2026-11-22 (clinvar_20261122.vcf.gz, SHA-256 0123abcd), loaded 2026-11-23 04:00 UTC, 3 alleles',
      );

      // Beside the modules in the footer, with the code.
      const footer = container.querySelector('footer')!;
      expect(footer).toHaveTextContent('Signed version 2 · signed out 2026-06-25 10:00 UTC · report code 7KQM2X-2-4PHT');
      expect(footer).toHaveTextContent(
        'Reference data as signed: gene reference ClinGen dosage 2026-09-30 and 2026-08-30 · HGNC 2026-09-01; clinical CNV knowledgebase clinical-cnv-kb, loaded 2026-10-01 09:00 UTC (release not stated); ClinVar 2026-11-22 (clinvar_20261122.vcf.gz, SHA-256 0123abcd), loaded 2026-11-23 04:00 UTC, 3 alleles; PanelApp Epilepsy 3.1',
      );

      // Still nothing of the family's current data.
      const requested = apiMock.get.mock.calls.map(([url]) => String(url));
      LIVE_ONLY_REQUESTS.forEach((live) =>
        expect(requested.filter((url) => url.startsWith(live))).toEqual([]),
      );
    });

    it('says what a record could not capture of what the analysis looked at', async () => {
      mockSignedCase({
        snapshot: {
          ...SIGNED_SNAPSHOT,
          ...SIGNED_ANALYSIS,
          paraphase: { unavailable: 'The Paraphase results could not be read.' },
          variant_descriptions: { unavailable: "The reported variants' descriptions could not be read." },
        },
      });
      renderPage();

      const paraphase = (await screen.findByRole('heading', { name: 'Paraphase' })).closest('section')!;
      expect(paraphase).toHaveTextContent(
        'Not captured: the Paraphase results could not be read when version 2 was signed (The Paraphase results could not be read.).',
      );
      const variant = screen.getByRole('heading', { name: '17-43000000-A-G' }).closest('article')!;
      expect(variant).toHaveTextContent(
        "The variant descriptions could not be read when version 2 was signed (The reported variants' descriptions could not be read.).",
      );
    });

    // Each repeat call's near-boundary warning and each locus's QA count correction, as the record
    // froze them (repeat_count_units.py): beside the call, on screen and in print.
    it('shows a count near a boundary beside its call, and each locus’s count correction, as the record froze them', async () => {
      mockSignedCase({ snapshot: { ...SIGNED_SNAPSHOT, ...SIGNED_ANALYSIS } });
      renderPage();

      const repeats = (await screen.findByRole('heading', { name: 'Repeat expansions' })).closest('section')!;
      expect(repeats).toHaveTextContent(
        'A count within 3 repeats of a classification boundary was marked ⚠ Near a boundary: TRGT’s count need not be the clinical repeat number the cut-offs count, and a difference of that size could change its status. The status stands as classified.',
      );
      const [calls] = within(repeats).getAllByRole('list');
      const items = within(calls).getAllByRole('listitem');
      expect(items.map((item) => item.textContent)).toEqual([
        'HTT (HD_HTT), Huntington disease: Pathogenic (inheritance AD; grey zone from 27, pathogenic from 36; motif CAG). PROBAND 0/1: 18, 40 repeats — Pathogenic. Count correction: none — Report 7 (qa-lead, 2026-10-15 09:00 UTC). Alleles: PROBAND 18: 54 bp; 40: 120 bp (117–126), 12 reads, purity 98 %.',
        'FMR1 (FXS_FMR1), Fragile X syndrome: Grey zone (inheritance XLD; benign 5–44, grey zone from 45, premutation from 55, pathogenic 201–2000; motif CGG). MOTHER 1/2: 30, 53 repeats — Grey zone ⚠ Near a boundary: 53 is within 3 repeats of 55 (Premutation). Count correction: none (no QA record). Alleles: MOTHER 30: 90 bp (87–96), 20 reads, purity 98 %; 53: 159 bp (156–165), 18 reads, purity 98 %.',
      ]);
      // It prints: nothing of it is kept off the printout, and nothing is called not captured.
      expect(repeats.closest('.no-print')).toBeNull();
      expect(repeats.querySelector('.no-print')).toBeNull();
      expect(repeats).not.toHaveTextContent('Not captured');
    });

    // QA's count correction (CLIN-57), as the record froze it: the count classified with TRGT's own
    // beside it, the correction in the locus's record, and why, said once for the section.
    it('shows a corrected count with TRGT’s own beside it and the correction in the locus’s record', async () => {
      mockSignedCase({
        snapshot: { ...SIGNED_SNAPSHOT, ...SIGNED_ANALYSIS, repeat_expansions: SIGNED_REPEAT_EXPANSIONS_WITH_CORRECTION },
      });
      renderPage();

      const repeats = (await screen.findByRole('heading', { name: 'Repeat expansions' })).closest('section')!;
      expect(repeats).toHaveTextContent(
        'Where QA had recorded a count correction for a locus, each count there is TRGT’s count with that correction, the count its status was classified from; TRGT’s own count follows in brackets.',
      );
      const [calls] = within(repeats).getAllByRole('list');
      const items = within(calls).getAllByRole('listitem');
      expect(items.map((item) => item.textContent)).toEqual([
        'HTT (HD_HTT), Huntington disease: Pathogenic (inheritance AD; grey zone from 27, pathogenic from 36; motif CAG). PROBAND 0/1: 18 (TRGT 19), 40 (TRGT 41) repeats — Pathogenic. Count correction: TRGT’s count −1 — Report 7 (qa-lead, 2026-10-15 09:00 UTC). Alleles: PROBAND 18: 54 bp; 40: 120 bp (117–126), 12 reads, purity 98 %.',
        'FMR1 (FXS_FMR1), Fragile X syndrome: Grey zone (inheritance XLD; benign 5–44, grey zone from 45, premutation from 55, pathogenic 201–2000; motif CGG). MOTHER 1/2: 30, 53 repeats — Grey zone ⚠ Near a boundary: 53 is within 3 repeats of 55 (Premutation). Count correction: none (no QA record). Alleles: MOTHER 30: 90 bp (87–96), 20 reads, purity 98 %; 53: 159 bp (156–165), 18 reads, purity 98 %.',
      ]);
      expect(repeats).not.toHaveTextContent('Not captured');
    });

    // What each coverage track held (signed_record_sections.coverage_tracks, owner decision of
    // 2026-10-20): which kind of coverage a depth check rested on, on screen and in print.
    it('shows what each coverage track held and where it came from, on screen and in print', async () => {
      mockSignedCase({ snapshot: { ...SIGNED_SNAPSHOT, ...SIGNED_ANALYSIS } });
      const { container } = renderPage();

      const coverage = (await screen.findByRole('heading', { name: 'Coverage tracks' })).closest('section')!;
      // The checks that read a track as depth: a family that is no NIPT family hears nothing of NIPT.
      expect(coverage).toHaveTextContent(
        'Only a track of read depth is read as depth, by the mtDNA coverage and its depth verdict.',
      );
      expect(coverage).not.toHaveTextContent('NIPT');
      const items = within(coverage).getAllByRole('listitem');
      expect(items.map((item) => item.textContent)).toEqual([
        'MOTHER coverage BED: unknown: it declares neither read depth nor a log2 ratio, so it is not read as depth. MOTHER.bed, from a package import, 2 rows, loaded 2026-10-01 09:00 UTC.',
        'PROBAND coverage BED: read depth. PROBAND.upload.bed, from a single-file upload, 1,200 rows, loaded 2026-10-02 09:00 UTC.',
        'PROBAND WisecondorX: log2 ratio, not read as depth. PROBAND_bins.bed, from a package import, 3,000 rows, loaded 2026-10-01 09:00 UTC.',
      ]);
      // One line in the footer, beside the reference data, with the report code.
      const footer = container.querySelector('footer')!;
      expect(footer).toHaveTextContent(
        'Coverage tracks as signed: MOTHER coverage BED (package) — unknown; PROBAND coverage BED (upload) — read depth; PROBAND WisecondorX (package) — log2 ratio',
      );
      // Both print: neither is kept off the printout.
      expect(coverage.closest('.no-print')).toBeNull();
      expect(within(footer).getByText('Coverage tracks as signed:').closest('.no-print')).toBeNull();
    });

    it('names the NIPT coverage check among the depth readers in a NIPT family’s record', async () => {
      const niptQc: SnapshotSampleQc = { ...SIGNED_SNAPSHOT.sample_qc, application: 'nipt', application_label: 'Monogenic NIPT (cfDNA)' };
      mockSignedCase({ snapshot: { ...SIGNED_SNAPSHOT, ...SIGNED_ANALYSIS, sample_qc: niptQc, nipt: { unavailable: 'x' } } });
      renderPage();

      const coverage = (await screen.findByRole('heading', { name: 'Coverage tracks' })).closest('section')!;
      expect(coverage).toHaveTextContent(
        'Only a track of read depth is read as depth, by the mtDNA coverage and by the NIPT coverage check without a per-target table.',
      );
    });

    it('lists the delivered package and each correction made at intake, marking what the pipeline used', async () => {
      mockSignedCase({
        snapshot: {
          ...SIGNED_SNAPSHOT,
          ...SIGNED_ANALYSIS,
          package_intake: {
            deliveries: [{
              analysis_type: 'unspecified',
              id: 'd1',
              run_id: 'RUN1',
              package_file_sha256: 'a'.repeat(64),
              package_fingerprint: 'b'.repeat(64),
              revision: 2,
              package_sha256: 'c'.repeat(64),
              corrections: [
                {
                  revision: 1,
                  reason: 'From the request form.',
                  by: 'superuser',
                  at: '2026-11-10T11:00:00+00:00',
                  changes: [
                    { path: 'members.PROBAND.hpo', kind: 'laboratory', before: null, after: { present: ['HP:0001250'], absent: [] } },
                  ],
                },
                {
                  revision: 2,
                  reason: 'The request form gives another sex.',
                  by: 'superuser',
                  at: '2026-11-10T12:00:00+00:00',
                  changes: [
                    { path: 'members.PROBAND.sex', kind: 'pipeline_used', before: 'male', after: 'female' },
                    { path: 'members.REL1', kind: 'laboratory', before: null, after: { sample_id: 'REL1', sex: 'male' } },
                  ],
                },
              ],
            }],
          },
        },
      });
      const first = renderPage();
      const intake = (await screen.findByRole('heading', { name: 'Package intake' })).closest('section')!;
      expect(intake).toHaveTextContent(
        `The family’s data came from a delivered package of pipeline run RUN1 (package file ${'a'.repeat(12)}), imported as revision 2, corrected in CoGA before its import (package ${'c'.repeat(12)}). The pipeline’s file itself was never changed.`,
      );
      expect(intake).toHaveTextContent('Revision 1 by superuser, 2026-11-10 11:00 UTC: From the request form.');
      expect(intake).toHaveTextContent('members.PROBAND.hpo: not set → {"present":["HP:0001250"],"absent":[]}');
      expect(intake).toHaveTextContent('members.PROBAND.sex: male → female (the pipeline used it)');
      expect(intake).toHaveTextContent('members.REL1: not set → {"sample_id":"REL1","sex":"male"} (a member added)');
      first.unmount();

      mockSignedCase({ snapshot: { ...SIGNED_SNAPSHOT, ...SIGNED_ANALYSIS, package_intake: { deliveries: [] } } });
      renderPage();
      const none = (await screen.findByRole('heading', { name: 'Package intake' })).closest('section')!;
      expect(none).toHaveTextContent('The family’s last package import was not from a delivered package file');
    });

    it('names the analysis of each delivered package and each changed package folder of a family imported for two', async () => {
      // A monogenic and a conventional NIPT of one pregnancy, each from a package of its own.
      const delivery = (analysis: string, run: string) => ({
        analysis_type: analysis,
        id: run,
        run_id: run,
        package_file_sha256: null,
        package_fingerprint: null,
        revision: 0,
        package_sha256: null,
        corrections: [],
      });
      const change = (analysis: string, folder: string): SnapshotPackageSourceChange => ({
        analysis_type: analysis,
        delivery_id: folder,
        folder,
        kind: 'gone',
        imported_fingerprint: null,
        fingerprint: null,
        listed: false,
        added: [],
        removed: [],
        changed: [],
        added_count: null,
        removed_count: null,
        changed_count: null,
        detected_at: null,
        found_at_sign_out: false,
        archived: null,
        refused: null,
      });
      mockSignedCase({
        snapshot: {
          ...SIGNED_SNAPSHOT,
          ...SIGNED_ANALYSIS,
          package_intake: {
            deliveries: [delivery('conventional_nipt', 'CNIPT_RUN'), delivery('monogenic_nipt', 'MNIPT_RUN')],
          },
          package_source_changes: [change('conventional_nipt', 'CNIPT_DIR'), change('monogenic_nipt', 'MNIPT_DIR')],
          acknowledged_package_source_change: true,
          package_source_change_acknowledgement_reason: 'Both run folders moved to cold storage.',
        },
      });
      renderPage();
      const intake = (await screen.findByRole('heading', { name: 'Package intake' })).closest('section')!;
      expect(intake).toHaveTextContent('The family’s conventional NIPT data came from a delivered package of pipeline run CNIPT_RUN');
      expect(intake).toHaveTextContent('The family’s monogenic NIPT data came from a delivered package of pipeline run MNIPT_RUN');
      const checks = screen.getByRole('heading', { name: 'Checks at sign-out' }).closest('section')!;
      expect(checks).toHaveTextContent('The package folder the family’s conventional NIPT data came from (CNIPT_DIR) was gone');
      expect(checks).toHaveTextContent('The package folder the family’s monogenic NIPT data came from (MNIPT_DIR) was gone');
      expect(checks).toHaveTextContent('Both run folders moved to cold storage.');
    });

    it('says a family held no coverage track, and what a record could not capture', async () => {
      mockSignedCase({ snapshot: { ...SIGNED_SNAPSHOT, ...SIGNED_ANALYSIS, coverage_tracks: { tracks: [] } } });
      const first = renderPage();
      const none = (await screen.findByRole('heading', { name: 'Coverage tracks' })).closest('section')!;
      expect(none).toHaveTextContent('The family’s samples had no coverage track.');
      expect(first.container.querySelector('footer')).toHaveTextContent('Coverage tracks as signed: none');
      first.unmount();

      mockSignedCase({
        snapshot: {
          ...SIGNED_SNAPSHOT,
          ...SIGNED_ANALYSIS,
          coverage_tracks: { unavailable: 'The coverage tracks could not be read.' },
        },
      });
      const second = renderPage();
      const missing = (await screen.findByRole('heading', { name: 'Coverage tracks' })).closest('section')!;
      expect(missing).toHaveTextContent(
        'Not captured: what each coverage track holds could not be read when version 2 was signed (The coverage tracks could not be read.).',
      );
      expect(second.container.querySelector('footer')).toHaveTextContent(
        'Coverage tracks as signed: not captured (The coverage tracks could not be read.)',
      );
    });

    // The members whose samples the analysis read (signed_record_sections.analysis_members): a
    // person sampled in several tissues is several members, each told apart by its tissue.
    it('lists each member the analysis read, with its tissue and its person’s other samples', async () => {
      mockSignedCase({ snapshot: { ...SIGNED_SNAPSHOT, ...SIGNED_ANALYSIS } });
      renderPage();

      const members = (await screen.findByRole('heading', { name: 'Members' })).closest('section')!;
      expect(within(members).getAllByRole('listitem').map((item) => item.textContent)).toEqual([
        'MOTHER — mother, female, unaffected',
        'PROBAND — proband, female, affected, blood; same individual as PROBAND_M',
        'PROBAND_M — relative, female, affected status unknown, muscle; same individual as PROBAND',
      ]);
      expect(members.closest('.no-print')).toBeNull();
    });

    // What the analysis was asked (signed_record_question.clinical_question).
    it('shows the phenotype of the members read, and what the family was analysed for', async () => {
      mockSignedCase({ snapshot: { ...SIGNED_SNAPSHOT, ...SIGNED_ANALYSIS } });
      const { unmount } = renderPage();

      const question = async () =>
        (await screen.findByRole('heading', { name: 'Phenotype and indications' })).closest('section')!;
      expect(within(await question()).getAllByRole('listitem').map((item) => item.textContent)).toEqual([
        'PROBAND — Intellectual disability (HP:0001249) and Seizure (HP:0001250); absent: Hypotonia (HP:0001252); ' +
          'not known: Short stature (HP:0004322)',
        'Cystic fibrosis — CFTR, 7:117,480,025–117,668,665; AR; Causal variant: c.1521_1523del, 7:117,559,590 ATCT>A, carried by both parents; MOTHER proven carrier, carrier test: causal variant 1, report R-1001; PROBAND affected, index',
        'Haemophilia A — F8, not found on the assembly; XLR; Sperm donor: unaffected',
        'NOGENE — NOGENE, not found on the assembly; no inheritance model',
      ]);
      unmount();

      // Nothing asked is said, never left out.
      mockSignedCase({
        snapshot: { ...SIGNED_SNAPSHOT, ...SIGNED_ANALYSIS, clinical_question: { phenotypes: [], indications: [] } },
      });
      renderPage();
      expect(await question()).toHaveTextContent(
        'No HPO term was recorded for a member the analysis read.The family had no indication.',
      );
    });

    it('says what a record could not capture of the members, and names them when they changed since', async () => {
      mockSignedCase({
        snapshot: {
          ...SIGNED_SNAPSHOT,
          ...SIGNED_ANALYSIS,
          members: { unavailable: 'The members the analysis read could not be read.' },
        },
        check: () => checkResult({ matches: false, changed_sections: ['members'] }),
      });
      renderPage();

      const missing = (await screen.findByRole('heading', { name: 'Members' })).closest('section')!;
      expect(missing).toHaveTextContent(
        'Not captured: the members the analysis read could not be read when version 2 was signed (The members the analysis read could not be read.).',
      );
      const line = (await screen.findByText(/Changed since this version was signed:/)).closest('p')!;
      expect(line).toHaveTextContent('⚠ Changed since this version was signed: members the analysis read.');
    });

    it('names the coverage tracks when they changed since the latest signed version', async () => {
      mockSignedCase({
        snapshot: { ...SIGNED_SNAPSHOT, ...SIGNED_ANALYSIS },
        check: () => checkResult({ matches: false, changed_sections: ['coverage_tracks'] }),
      });
      renderPage();

      const line = (await screen.findByText(/Changed since this version was signed:/)).closest('p')!;
      expect(line).toHaveTextContent('⚠ Changed since this version was signed: coverage tracks.');
    });

    // A monogenic NIPT family's record holds its NIPT results (signed_record_nipt); no other
    // family's does.
    const NIPT_SAMPLE_QC: SnapshotSampleQc = {
      ...SIGNED_SNAPSHOT.sample_qc,
      application: 'nipt',
      application_label: 'Monogenic NIPT (cfDNA)',
    };
    const SIGNED_NIPT = {
      samples: { father: 'FATHER1', maternal_plasma: 'CFDNA1', fetuses: ['FETUS1'] },
      analysis: 'monogenic_nipt:ZW1',
      multiple_pregnancy_note: null,
      fetal_fraction: {
        ff: 0.12,
        ff_computed: 0.12,
        ff_median: 0.118,
        ci_low: 0.109,
        ci_high: 0.131,
        n_sites: 40,
        method: 'category7_pooled',
        low_confidence: false,
        vaf_q05: 0.04,
        vaf_q95: 0.08,
        status: 'pass',
        message: '12.0% (95% CI 10.9%–13.1%) from 40 category-7 sites.',
      },
      de_novo_window: { strict_min: 0.04, strict_max: 0.08, loose_min: 0.03, loose_max: 0.1 },
      category_counts: { '1': 1, '3': 1, '7': 40, '8': 0 },
      filter_counts: { total_in: 48, failed_quality: 1, failed_artifact: 1, passed: 46, paternal_only: 1 },
      quality_failures: { low_quality: 1 },
      checks: {
        expected_fetal_reads: {
          status: 'pass',
          message: '90 expected fetal reads (median target depth 1500x times half the fetal fraction of 12.0%), at least 40.',
          expected_reads: 90,
          median_depth: 1500,
          fetal_fraction: 0.12,
          metric: 'mnipt.expected_fetal_reads',
          warn_value: null,
          error_value: 40,
          provisional: false,
        },
        paternity: {
          status: 'pass',
          message: 'Paternity supported (36 of 40 (90%) of his homozygous alleles seen).',
          hom_alt_transmitted: 36,
          hom_alt_not_transmitted: 4,
          het_transmitted: 20,
          het_not_transmitted: 20,
          hom_alt_rate: 0.9,
          het_rate: 0.5,
        },
        fetal_sex: {
          call: 'discordant',
          status: 'fail',
          message:
            "The father's X alleles read female and the plasma's chrY coverage reads male: the two signals disagree; check the samples.",
          paternal_x: 'female',
          x_transmitted: 10,
          x_not_transmitted: 10,
          informative_sites: 20,
          chry: 'male',
          chry_profile: 'male',
          chry_fetal_fraction: 0.11,
        },
        plasma_sample: {
          status: 'unknown',
          message: 'The panel has no chrY target: no sex profile.',
          profile: 'no_chrY_targets',
          x_ratio: null,
          y_ratio: null,
          y_targets: 0,
        },
      },
      target_coverage: {
        targets: 3,
        median_mean: 1500,
        q05_mean: 300,
        below_critical: 1,
        below_advisory: 1,
        zero_mean: 0,
        incomplete: 0,
        critical_mean_depth: 300,
        advisory_mean_depth: 1000,
        fetal_read_depth: 666.7,
        below_fetal_read_depth: 1,
        genes: [{ gene: 'GENEA', targets: 1, weak_targets: 1, min_mean: 250, mean_of_means: 250, below_fetal_read_depth: 1 }],
      },
      diagnostic_panel: null,
      panel_target_coverage: null,
      diagnostic_candidates: null,
      // With a per-target table the coverage check reads its targets: no notes.
      coverage_notes: null,
      variants: [
        {
          variant_id: '1-1001-A-G',
          source: 'nipt',
          chrom: '1',
          position: 1001,
          ref: 'A',
          alt: 'G',
          genes: ['GENE_DENOVO'],
          category: 1,
          category_label: 'de novo in fetus',
          maternal_state: 'hom_ref',
          fetal_inheritance: 'de_novo',
          expected_vaf: 0.06,
          observed_vaf: 0.06,
          confidence: 0.98,
          runner_up_category: null,
          runner_up_confidence: null,
          paternal_transmission_probability: null,
          maternal_allele_probability: null,
          fetal_hom_alt_probability: null,
          fetal_genotype_posterior: null,
          flags: ['father_no_call'],
          quality_failures: [],
          plasma: { alt_reads: 30, depth: 500, depth_estimated: false },
          father: { state: 'hom_ref', vaf: 0, depth: 50 },
          de_novo: { window: 'strict', score: 14, label: 'high', reasons: ['novel'], other_cfdna_carriers: 0 },
          recurrence: { carriers: 0, maternal: 0, paternal_low_vaf: 0, unexplained_low_vaf: 0, unexplained_median_vaf: null, protection: null },
        },
      ],
      not_classified: [{ variant_id: '9-999-A-G', reason: 'not_in_data' }],
      recessive_genes: [
        {
          gene: 'GENE_RECESS',
          status: 'affected',
          mode: 'autosomal',
          risk: 0.86,
          carrier_probability: 0.13,
          unaffected_probability: 0.01,
          risk_uses_prior: false,
          maternal_variant_id: '1-3001-A-G',
          paternal_variant_id: '1-10000-A-G',
          maternal: [],
          paternal: [],
        },
      ],
      inputs: {
        target_tables: [{ sample: 'CFDNA1', file: 'cfdna.targets.tsv', targets: 3, loaded_at: '2026-10-01T09:00:00+00:00' }],
        // One listed allele left out; the other kept in, as the family's ClinVar annotation calls it pathogenic.
        artifact_list: {
          assay_key: 'nipt_cfdna',
          entries: 2,
          digest: 'abcdef01'.repeat(2),
          removed: 1,
          kept: [{ variant_id: '1-500-G-A', reason: 'clinvar' }],
        },
      },
      model: {
        reference: 'R NIPT-M v0.5.1 validation (6 families with trio exomes)',
        overdispersion: 0.01,
        maternal_het_bias: 0.5,
        background_error_rate: 0.001,
        maternal_allele_vaf_boundary: 0.25,
        quality_filter: { min_depth: 50 },
        fetal_fraction: { hard_floor: 0.02, min_sites: 5, max_ci_halfwidth: 0.05 },
      },
    } satisfies SnapshotNipt;

    it('shows a NIPT family’s NIPT results as the record froze them, in print too', async () => {
      mockSignedCase({ snapshot: { ...SIGNED_SNAPSHOT, ...SIGNED_ANALYSIS, sample_qc: NIPT_SAMPLE_QC, nipt: SIGNED_NIPT } });
      renderPage();

      const nipt = (await screen.findByRole('heading', { name: 'NIPT results' })).closest('section')!;
      expect(nipt.closest('.no-print')).toBeNull();
      expect(nipt).toHaveTextContent(
        'The monogenic NIPT analysis of the maternal plasma CFDNA1 against the father FATHER1, for fetus FETUS1 of pregnancy ZW1',
      );
      expect(nipt).toHaveTextContent(
        'Fetal fraction: 12.0% (95% CI 10.9%–13.1%) from 40 category-7 sites; per-site median 11.8% — Pass; fetal window for de novo alleles 4.0%–8.0%',
      );
      expect(nipt).toHaveTextContent(
        'Expected fetal reads: Pass — 90 expected fetal reads (median target depth 1500x times half the fetal fraction of 12.0%), at least 40. Bound: at least 40 (set by QA).',
      );
      expect(nipt).toHaveTextContent('Paternity: Pass — Paternity supported');
      expect(nipt).toHaveTextContent(
        "Fetal sex: Discordant (the father's X alleles read female; the plasma's chrY coverage reads male) — Fail — The father's X alleles read female",
      );
      expect(nipt).toHaveTextContent('Maternal plasma sample: Not run — The panel has no chrY target: no sex profile.');
      expect(nipt).toHaveTextContent(
        'Target coverage: median 1500x over 3 targets; 1 below 300x, 0 with uncovered bases; 1 below 667x, too thin for the expected fetal reads; genes with a weak target: GENEA (1 of 1, lowest mean 250x)',
      );
      expect(nipt).toHaveTextContent(
        'Filters: 48 cfDNA calls: 1 quality-filtered, 1 artifact-filtered, 46 analysed; 1 paternal allele without a plasma call of its own; quality-filter failures: 1 quality (TLOD) below the minimum',
      );
      expect(nipt).toHaveTextContent('Categories: De novo in fetus: 1; Maternal het, inherited: 1; Paternal, transmitted: 40');
      // Each reported variant as the NIPT analysis classified it, with its de novo triage.
      expect(nipt).toHaveTextContent(
        '1-1001-A-G (GENE_DENOVO): Category 1 (de novo in fetus), confidence 0.98: maternal hom_ref, fetal de_novo; VAF 6.0% (expected 6.0%); plasma reads 30 of 500; father reference · 0.0% · 50×. de novo: high priority (14). Other cfDNA samples: in no other cfDNA sample of the assay. Flags: father_no_call.',
      );
      expect(nipt).toHaveTextContent('9-999-A-G: not classified — it was not in the family’s NIPT data.');
      expect(nipt).toHaveTextContent('GENE_RECESS: Affected: affected 86.0%, carrier 13.0%, unaffected 1.0% (maternal 1-3001-A-G, paternal 1-10000-A-G)');
      expect(nipt).toHaveTextContent('Per-target coverage: CFDNA1: cfdna.targets.tsv, 3 targets, loaded 2026-10-01 09:00 UTC');
      expect(nipt).toHaveTextContent(
        'Artifact list: nipt_cfdna, 2 alleles, digest abcdef01abcd; 1 left out of this analysis; ' +
          'kept in for this family: 1-500-G-A (clinvar)',
      );
      expect(nipt).toHaveTextContent('Model: R NIPT-M v0.5.1 validation (6 families with trio exomes).');
      // With a per-target table the coverage check reads its targets: it noted no coverage track.
      expect(nipt).not.toHaveTextContent('Coverage tracks not read as depth');
    });

    // Without a per-target table, the notes of the coverage check over the plasma's coverage
    // tracks, word for word as the NIPT page showed them, with what the check ran for.
    const WITHOUT_TARGET_TABLE = {
      ...SIGNED_NIPT,
      target_coverage: null,
      // Its artifact list removed the listed allele, and the family's annotation kept none in.
      inputs: { ...SIGNED_NIPT.inputs, target_tables: [], artifact_list: { ...SIGNED_NIPT.inputs.artifact_list, kept: [] } },
    };

    it('shows the coverage check’s notes a NIPT record froze, with what the check ran for, in print too', async () => {
      const coverageNotes = {
        gene: null,
        panel: null,
        regions: [{ label: 'GENEA locus', chrom: '7', start: 1, end: 1000 }],
        notes: [
          'CFDNA1: the coverage BED does not declare whether it holds read depth or a log2 ratio; it is not read as depth.',
        ],
      };
      mockSignedCase({
        snapshot: {
          ...SIGNED_SNAPSHOT,
          ...SIGNED_ANALYSIS,
          sample_qc: NIPT_SAMPLE_QC,
          nipt: { ...WITHOUT_TARGET_TABLE, coverage_notes: coverageNotes },
        },
      });
      renderPage();

      const nipt = (await screen.findByRole('heading', { name: 'NIPT results' })).closest('section')!;
      expect(nipt.closest('.no-print')).toBeNull();
      expect(nipt).toHaveTextContent('Target coverage: no per-target coverage table');
      expect(nipt).toHaveTextContent(
        'Coverage tracks not read as depth: CFDNA1: the coverage BED does not declare whether it holds read depth or a log2 ratio; it is not read as depth. The coverage check ran without a gene or panel, over the family’s region of interest GENEA locus (7:1–1,000).',
      );
    });

    it('says when a NIPT family’s NIPT results could not be captured', async () => {
      mockSignedCase({
        snapshot: {
          ...SIGNED_SNAPSHOT,
          sample_qc: NIPT_SAMPLE_QC,
          nipt: { unavailable: 'The NIPT results could not be read.' },
        },
      });
      renderPage();
      const nipt = (await screen.findByRole('heading', { name: 'NIPT results' })).closest('section')!;
      expect(nipt).toHaveTextContent(
        'Not captured: the NIPT results could not be read when version 2 was signed (The NIPT results could not be read.).',
      );
    });

    // A family that holds a ccnv output: its record holds the conventional NIPT results
    // (signed_record_cnipt), shown as frozen.
    const SIGNED_CNIPT = {
      analysis: 'conventional_nipt:ZW1',
      fetuses: [],
      multiple_pregnancy_note: null,
      samples: [
        {
          sample_id: 'CFDNA1',
          qc_file: 'CFDNA1_qc.json',
          status: 'result',
          no_result_reasons: [],
          fetal_fraction: { effective: 0.1, active: 0.08, active_se: 0.005, active_source: 'FUSED', ffy: 0, ffx: 0.09, ffa: null, ff_size: null },
          fetal_sex: 'F',
          sca: { call: 'XX', is_aneuploid: false, confidence: 0.998 },
          gestation: null,
          limits_of_detection: { lod_ff_35mb: null, lod_ff_3mb: null, segmental_assessed_from_mb: 3, statement: 'Segmental CNVs are assessed from 3 Mb.' },
          read_metrics: {},
          warnings: ['ccnv warns of a low fetal fraction'],
          targets: [
            { target: '1', verdict: 'low_risk', reasons: [], claimed: false, assessment: null },
            { target: '2', verdict: 'low_risk', reasons: [], claimed: false, assessment: null },
            { target: '13', verdict: 'low_risk', reasons: [], claimed: true, assessment: null },
            { target: '18', verdict: 'low_risk', reasons: [], claimed: true, assessment: null },
            { target: '21', verdict: 'high_risk', reasons: ['|z| 9.0 at or above 3'], claimed: true, assessment: null },
            { target: 'sex_chromosomes', verdict: 'low_risk', reasons: [], claimed: true, assessment: null },
            { target: 'segmental', verdict: 'low_risk', reasons: [], claimed: false, assessment: null },
          ],
          findings: [
            {
              chrom: '21', start: 0, end: 46000000, size_mb: 46, direction: 'gain', ratio: 0.07, zscore: 9,
              bin_count: null, ccnv_call: 'gain', expected_ratio: null, implied_ff: 0.1, implied_ff_ratio: 1,
              discordant: false, discordance_reason: null, origin_call: 'FETAL_CONSTITUTIONAL',
              kind: 'chromosome', verdict: 'high_risk', reasons: ['concordant with the fetal fraction'],
              cytoband: '21p13-21q22.3', genes: null, known_cnv_regions: null,
            },
            segmentalLoss,
          ],
          bounds: [
            { key: 'cnipt.fetal_fraction', label: 'cNIPT: fetal fraction', unit: 'fraction', warn_value: null, error_value: 0.04, provisional: true },
            { key: 'cnipt.call_zscore', label: 'cNIPT: segment |z-score|', unit: 'z', warn_value: 2.5, error_value: 3, provisional: false },
          ],
          rule: { threshold_profile: 'nipt_conventional', whole_chromosome_share: 0.5, maternal_or_mosaic_origins: [] },
          inputs: {
            qc_digest: 'a'.repeat(64),
            segments: 2,
            segments_digest: 'b'.repeat(64),
            segment_files: [{ file: 'CFDNA1_segments.bed.gz', rows: 2, loaded_at: '2026-11-19T09:30:00+00:00' }],
          },
        },
      ],
    } satisfies SnapshotCnipt;

    it('shows a conventional NIPT family’s results as the record froze them', async () => {
      mockSignedCase({ snapshot: { ...SIGNED_SNAPSHOT, ...SIGNED_ANALYSIS, cnipt: SIGNED_CNIPT } });
      renderPage();

      const cnipt = (await screen.findByRole('heading', { name: 'Conventional NIPT results' })).closest('section')!;
      expect(cnipt.closest('.no-print')).toBeNull();
      expect(
        within(within(cnipt).getByRole('list', { name: 'Result of CFDNA1' }))
          .getAllByRole('listitem')
          .map((item) => item.textContent),
      ).toEqual([
        'Chromosome 21 (T21): High risk — |z| 9.0 at or above 3Assessment: none',
        'Chromosome 18 (T18): Low risk',
        'Chromosome 13 (T13): Low risk',
        'Sex chromosomes: Low risk',
        'Segmental CNVs (outside the validated claim): Low risk',
        'The 2 other autosomes (outside the validated claim): Low risk',
      ]);
      expect(cnipt).toHaveTextContent(
        'Fetal fraction: 10.0% (effective); active 8.0% ± 0.5% (FUSED), FFY 0.0%, FFX 9.0%',
      );
      expect(cnipt).toHaveTextContent('Fetal sex: F; sex chromosomes XX (confidence 99.80%)');
      expect(cnipt).toHaveTextContent('Warnings: ccnv warns of a low fetal fraction');
      expect(cnipt).toHaveTextContent(
        'chr21:0–46,000,000 (21p13-21q22.3, 46 Mb, aneuploidy (gain), log2 ratio 0.07, z 9, implied FF 10.0% (1 × FF), origin FETAL_CONSTITUTIONAL): High risk — concordant with the fetal fraction',
      );
      // A segmental finding names what it overlaps; the aneuploidy, its chromosome.
      const [trisomy, loss] = within(within(cnipt).getByRole('list', { name: 'Findings of CFDNA1' })).getAllByRole('listitem');
      expect(trisomy).not.toHaveTextContent(/genes|Known CNV regions/);
      expect(loss).toHaveTextContent(
        /: High risk — .z. 4\.2 at or above 3 · 120 genes, ClinGen HI 3: GENE_A · Known CNV regions: REGION_A \(ClinGen recurrent CNV region, HI 3, TS 2, whole region\) · ClinGen dosage file: 2026-12-01 \(SHA-256 sha-1\)$/,
      );
      expect(cnipt).toHaveTextContent(
        'The result rests on provisional bounds, which QA had not set when this version was signed: fetal fraction.',
      );
      expect(cnipt).toHaveTextContent('cNIPT: fetal fraction: error 4.0% (provisional)');
      expect(cnipt).toHaveTextContent('cNIPT: segment |z-score|: warning 2.5, error 3 (QA)');
      expect(cnipt).toHaveTextContent(`ccnv QC file: CFDNA1_qc.json (as kept, digest ${'a'.repeat(12)})`);
      expect(cnipt).toHaveTextContent(
        `Segments read: 2 (digest ${'b'.repeat(12)}), loaded from CFDNA1_segments.bed.gz (2 rows, 2026-11-19 09:30 UTC)`,
      );
    });

    it('says when a conventional NIPT family’s results could not be captured, and nothing of them for another family', async () => {
      mockSignedCase({
        snapshot: { ...SIGNED_SNAPSHOT, cnipt: { unavailable: 'The conventional NIPT results could not be read.' } },
      });
      const { unmount } = renderPage();
      const cnipt = (await screen.findByRole('heading', { name: 'Conventional NIPT results' })).closest('section')!;
      expect(cnipt).toHaveTextContent(
        'Not captured: the conventional NIPT results could not be read when version 2 was signed (The conventional NIPT results could not be read.).',
      );
      unmount();

      mockSignedCase({ snapshot: { ...SIGNED_SNAPSHOT, ...SIGNED_ANALYSIS } });
      renderPage();
      await screen.findByRole('heading', { name: 'Gene panels applied' });
      expect(screen.queryByRole('heading', { name: 'Conventional NIPT results' })).not.toBeInTheDocument();
    });

    it('says nothing of NIPT results in the record of a family that is no NIPT family', async () => {
      mockSignedCase({ snapshot: { ...SIGNED_SNAPSHOT, ...SIGNED_ANALYSIS } });
      renderPage();
      await screen.findByRole('heading', { name: 'Gene panels applied' });
      expect(screen.queryByRole('heading', { name: 'NIPT results' })).not.toBeInTheDocument();
      expect(screen.queryByText(/NIPT/)).not.toBeInTheDocument();
    });

    it('says when the record holds no description of a reported variant', async () => {
      mockSignedCase({
        snapshot: {
          ...SIGNED_SNAPSHOT,
          ...SIGNED_ANALYSIS,
          variant_descriptions: { small: [], structural: [] },
        },
      });
      renderPage();

      const variant = (await screen.findByRole('heading', { name: '17-43000000-A-G' })).closest('article')!;
      expect(variant).toHaveTextContent(
        'The record holds no description of this variant: it was not in the family’s data when version 2 was signed.',
      );
    });

    // A PGT family's record holds the embryo calls the family page showed (since 2026-10-20).
    const PGT_SAMPLE_QC: SnapshotSampleQc = { ...SIGNED_SNAPSHOT.sample_qc, application: 'pgt', application_label: 'Shallow-WGS PGT (imputed)' };
    const pgtSection = async () => (await screen.findByRole('heading', { name: 'PGT embryo results' })).closest('section')!;

    it("shows a PGT family's embryo calls as the record froze them, and prints them", async () => {
      mockSignedCase({
        snapshot: {
          ...SIGNED_SNAPSHOT,
          ...SIGNED_ANALYSIS,
          sample_qc: PGT_SAMPLE_QC,
          pgt_analysis: SIGNED_PGT_ANALYSIS,
          indications_confirmed: true,
        },
      });
      const print = vi.spyOn(window, 'print').mockImplementation(() => undefined);
      renderPage();

      const pgt = await pgtSection();
      expect(within(pgt).getByRole('heading', { name: 'Indication 1: GENE1' })).toBeInTheDocument();
      // The signer confirmed the indications as the request's (signout_indications.py).
      expect(pgt).toHaveTextContent(
        'The signer of version 2 confirmed these indications, with their regions, models, causal variants, stated donors and members’ statuses and tests, as exactly those of the request.',
      );
      expect(pgt).toHaveTextContent(
        'Each embryo’s call at the region of interest GENE1 (7:30,500,000–30,600,000), as the family page showed it when version 2 was signed. Inheritance model: AD. Disease haplotype at the ROI: P2 (dominant): FATHER is affected and has P1 and P2; INDEX is affected and has P2.',
      );
      expect(pgt).toHaveTextContent(
        "⚠ Phase corrected: 3 of 3 children switched together on the father's side between 30.40 Mb and 30.45 Mb, a switch in the father's phasing rather than crossovers. The father's two haplotypes are swapped from 30.40 Mb. This is inside or close to the ROI",
      );
      expect(pgt).toHaveTextContent(
        'E1 (female): Affected / at risk. Inherited at the ROI: M1 and P2 (29,000,000–32,000,000). QC at the ROI: 40 informative sites, Mendelian error rate 2.5% (1 of 40); informative markers 22 paternal (10 left, 12 right of the ROI), 18 maternal (8 left, 9 right of the ROI); markers off one homolog 1% paternal, 2% maternal; markers near the ROI off the block 0% of 9 paternal, 0% of 7 maternal.',
      );
      expect(pgt).toHaveTextContent(
        'E2 (und): Uninformative. This embryo\'s haplotype does not cover the ROI on the parental side the call needs (missing data), so no call can be made. ⚠ Recombination inside the ROI or within 250,000 bp of it, at 30,550,000. QC at the ROI: not counted (the embryo is not recorded as a child of the couple).',
      );
      expect(pgt).toHaveTextContent('E3 (female): Unaffected. Inherited at the ROI: M2 and P1 (29,000,000–32,000,000).');
      expect(pgt).toHaveTextContent(
        'The PGT pipeline read the haplotypes of FATHER itself. Its conclusion: “FATHER: H1 is normal haplotype and H2 is affected haplotype.”',
      );
      expect(pgt).toHaveTextContent(
        'The members’ roles and statuses for this indication, as its calls read them: E1 (embryo), E2 (embryo), E3 (embryo), FATHER (the embryos’ father, affected), INDEX (proband, affected), MOTHER (the embryos’ mother, unaffected, not a carrier).',
      );
      expect(pgt).toHaveTextContent('6 blocks read over the ROI and its flanks, digest abcdef012345.');
      // Each embryo's calls at the indications read together, and whose call it is.
      expect(within(pgt).getByRole('heading', { name: 'Combined (indications only)' })).toBeInTheDocument();
      expect(pgt).toHaveTextContent('E1 (female): Affected / at risk (GENE1).');
      expect(pgt).toHaveTextContent('E2 (und): Uninformative (GENE1).');
      expect(pgt).toHaveTextContent('E3 (female): Unaffected (1 of 1).');
      expect(pgt).toHaveTextContent(
        'Read from the haplotype blocks of family.vcf.gz, loaded 2026-10-01 09:00 UTC (E1 and FATHER).',
      );
      // Its large gains and losses, which no call reads.
      expect(within(pgt).getByRole('heading', { name: 'Copy number: gains and losses of more than 10 Mb' })).toBeInTheDocument();
      expect(pgt).toHaveTextContent('E1: Gain: QDNAseq seq[GRCh38] (21)x3, chr21:5,010,000-46,710,000, 41.70 Mb');
      // On the printout: the section is part of the record, not of the page around it.
      expect(pgt.closest('.no-print')).toBeNull();
      fireEvent.click(screen.getByRole('button', { name: 'Print signed version 2' }));
      expect(print).toHaveBeenCalledTimes(1);
      // From the record alone: the family's current calls are not asked for.
      const requested = apiMock.get.mock.calls.map(([url]) => String(url));
      expect(requested.filter((url) => url.includes('pgt-analysis'))).toEqual([]);
      print.mockRestore();
    });

    // Blocks built for another pedigree or other sexes call no embryo, and the record says why.
    it('says the embryos were not called from blocks built for another pedigree', async () => {
      const outdated = {
        ...SIGNED_PGT_ANALYSIS,
        indications: [
          {
            ...SIGNED_PGT_INDICATION,
            disease_haplotype_resolved: false,
            disease_haplotypes: [],
            phase_corrections: [],
            embryos: SIGNED_PGT_INDICATION.embryos.map((embryo) => ({
              ...embryo,
              sex: null,
              call: 'uninformative' as const,
              inherited: [],
              recombinations: [],
              qc: null,
              qc_verdict: null,
              mixed_homologs: [],
              markers_off_block: [],
            })),
          },
        ],
        inputs: { ...SIGNED_PGT_ANALYSIS.inputs, blocks_outdated: true },
      };
      mockSignedCase({
        snapshot: { ...SIGNED_SNAPSHOT, ...SIGNED_ANALYSIS, sample_qc: PGT_SAMPLE_QC, pgt_analysis: outdated },
      });
      renderPage();

      const pgt = await pgtSection();
      expect(pgt).toHaveTextContent(
        'The haplotype blocks were built for another pedigree or other sexes than the family’s, so no embryo was called from them.',
      );
      expect(pgt).toHaveTextContent(
        "E1: Uninformative. The haplotype blocks were built for another pedigree or other sexes than the family's, so no embryo is called from them: import the phased genotypes again.",
      );
      // No QC was counted for an embryo not called, and the record does not give another reason.
      expect(pgt).not.toHaveTextContent('QC at the ROI: not counted');
      expect(pgt).not.toHaveTextContent('No disease haplotype could be resolved');
    });

    // A member the disease haplotype is read from failed a QC gate at the ROI: the record says
    // which, and why no embryo was called.
    it('says no disease haplotype was resolved where a member it is read from mixed both homologs', async () => {
      const [first] = SIGNED_PGT_INDICATION.embryos;
      const withheld = {
        ...SIGNED_PGT_ANALYSIS,
        indications: [
          {
            ...SIGNED_PGT_INDICATION,
            disease_haplotype_resolved: false,
            disease_haplotypes: [],
            gated_members: [
              { sample: 'INDEX', qc: { ...first.qc!, paternal_discordance: 0.3 }, mixed_homologs: ['paternal' as const], markers_off_block: [], sides_without_markers: [] },
            ],
            embryos: SIGNED_PGT_INDICATION.embryos.map((embryo) => ({ ...embryo, call: 'uninformative' as const })),
          },
        ],
      };
      mockSignedCase({
        snapshot: { ...SIGNED_SNAPSHOT, ...SIGNED_ANALYSIS, sample_qc: PGT_SAMPLE_QC, pgt_analysis: withheld },
      });
      renderPage();

      const pgt = await pgtSection();
      expect(pgt).toHaveTextContent(
        "Inheritance model: AD. No disease haplotype is resolved at the ROI, so no embryo is called: INDEX's markers at the ROI mix both of the father's homologs (30% of 22 markers off one homolog",
      );
      expect(pgt).toHaveTextContent('E1 (female): Uninformative.');
      expect(pgt).not.toHaveTextContent('No disease haplotype could be resolved');
    });

    it('names a relative the signed calls did not rest on, and why', async () => {
      const relative = { sample: 'AUNT', side: 'maternal' as const, reason: 'too_few_markers' as const, flank: 'left' as const, markers: 3, discordance: null };
      const indications = [{ ...SIGNED_PGT_INDICATION, unused_relatives: [relative] }];
      mockSignedCase({
        snapshot: { ...SIGNED_SNAPSHOT, ...SIGNED_ANALYSIS, sample_qc: PGT_SAMPLE_QC, pgt_analysis: { ...SIGNED_PGT_ANALYSIS, indications } },
      });
      renderPage();

      expect(await pgtSection()).toHaveTextContent(
        "⚠ Haplotype block not used for the disease haplotype: AUNT. AUNT has 3 markers on the mother's side left of the ROI for the haplotype it has there (fewer than 6; markers past a change of its block are not counted).",
      );
    });

    // The owner's decision of 2026-10-20: an embryo call whose phasing QC at the ROI does not meet
    // its thresholds carries a warning; the record freezes the verdict and the thresholds in force.
    it("shows each embryo's QC verdict and the thresholds the record froze, and prints them", async () => {
      mockSignedCase({
        snapshot: { ...SIGNED_SNAPSHOT, ...SIGNED_ANALYSIS, sample_qc: PGT_SAMPLE_QC, pgt_analysis: SIGNED_PGT_ANALYSIS },
      });
      const print = vi.spyOn(window, 'print').mockImplementation(() => undefined);
      renderPage();

      const pgt = await pgtSection();
      expect(pgt).toHaveTextContent(
        "Each embryo’s phasing QC at the ROI was checked against these thresholds: at least 50 informative sites, a Mendelian error rate of at most 2% and at least 6 markers on each flank of the ROI, on each parental side the call reads. A call that did not meet them carries a warning and stands as called. An embryo whose markers at the ROI, on a parental side the call reads, were more than 10% off one homolog (or two either side of one crossover), over at least 20 of them, was not called: it may carry both of that parent's homologs, as in a trisomy, which its haplotype blocks cannot show.",
      );
      expect(pgt).toHaveTextContent(
        "E1 (female): Affected / at risk. Inherited at the ROI: M1 and P2 (29,000,000–32,000,000). QC at the ROI: 40 informative sites, Mendelian error rate 2.5% (1 of 40); informative markers 22 paternal (10 left, 12 right of the ROI), 18 maternal (8 left, 9 right of the ROI); markers off one homolog 1% paternal, 2% maternal; markers near the ROI off the block 0% of 9 paternal, 0% of 7 maternal. ⚠ The phasing QC at the ROI did not meet its thresholds (markers checked on the father's side): 40 informative sites (fewer than 50); Mendelian error rate 2.5% (above 2%).",
      );
      expect(pgt).toHaveTextContent(
        'QC at the ROI: not counted (the embryo is not recorded as a child of the couple). ⚠ Nothing checked a call there, so none was made.',
      );
      expect(pgt).toHaveTextContent(
        "E3 (female): Unaffected. Inherited at the ROI: M2 and P1 (29,000,000–32,000,000). QC at the ROI: 120 informative sites, Mendelian error rate 0.0% (0 of 120); informative markers 40 paternal (20 left, 20 right of the ROI), 35 maternal (17 left, 18 right of the ROI); markers off one homolog 0% paternal, 0% maternal; markers near the ROI off the block 0% of 16 paternal, 0% of 14 maternal. The phasing QC at the ROI met its thresholds (markers checked on the father's side).",
      );
      // On the printout too: the verdict is part of the record.
      expect(pgt.closest('.no-print')).toBeNull();
      fireEvent.click(screen.getByRole('button', { name: 'Print signed version 2' }));
      expect(print).toHaveBeenCalledTimes(1);
      print.mockRestore();
    });

    it('says when the indication had no region of interest, so no embryo was called at it', async () => {
      mockSignedCase({
        snapshot: {
          ...SIGNED_SNAPSHOT,
          sample_qc: PGT_SAMPLE_QC,
          pgt_analysis: {
            ...SIGNED_PGT_ANALYSIS,
            indications: [
              {
                ...SIGNED_PGT_INDICATION,
                region_of_interest: null,
                window: null,
                disease_haplotype_resolved: false,
                disease_haplotypes: [],
                phase_corrections: [],
                embryos: [{ sample: 'E1', sex: 'female', call: null, roi_not_covered: false, undecided_sides: [], sex_dependent: null, one_side: null, inherited: [], recombinations: [], qc: null, qc_verdict: null, mixed_homologs: [], markers_off_block: [], sides_without_markers: [] }],
              },
            ],
            combined: [{ sample: 'E1', sex: 'female', call: null, indications: [], conclusion: null }],
          },
        },
      });
      renderPage();

      const pgt = await pgtSection();
      expect(pgt).toHaveTextContent(
        'The indication had no region of interest when version 2 was signed, so no embryo was called at it.',
      );
      expect(pgt).toHaveTextContent('E1 (female): Not assessed.');
      expect(pgt).toHaveTextContent('E1 (female): Not assessed at any indication.');
      expect(pgt).not.toHaveTextContent('QC at the ROI');
    });

    it('says when the family had no indication, so no embryo was called', async () => {
      mockSignedCase({
        snapshot: {
          ...SIGNED_SNAPSHOT,
          sample_qc: PGT_SAMPLE_QC,
          pgt_analysis: {
            ...SIGNED_PGT_ANALYSIS,
            indications: [],
            combined: [{ sample: 'E1', sex: 'female', call: null, indications: [], conclusion: null }],
          },
        },
      });
      renderPage();

      const pgt = await pgtSection();
      expect(pgt).toHaveTextContent('The family had no indication when version 2 was signed, so no embryo was called.');
      expect(within(pgt).queryByRole('heading', { name: /^Indication/ })).not.toBeInTheDocument();
      expect(pgt).toHaveTextContent('E1 (female): Not assessed at any indication.');
    });

    it('says when the embryo calls could not be captured at sign-out', async () => {
      mockSignedCase({
        snapshot: {
          ...SIGNED_SNAPSHOT,
          sample_qc: PGT_SAMPLE_QC,
          pgt_analysis: { unavailable: "The PGT analysis's embryo results could not be read." },
        },
      });
      renderPage();

      expect(await pgtSection()).toHaveTextContent(
        "Not captured: the PGT embryo results could not be read when version 2 was signed (The PGT analysis's embryo results could not be read.).",
      );
    });

    it('shows no PGT section in the record of a family without embryos', async () => {
      mockSignedCase({ snapshot: { ...SIGNED_SNAPSHOT, ...SIGNED_ANALYSIS } });
      renderPage();

      await signedRecordCard();
      expect(await screen.findByRole('heading', { name: 'Paraphase' })).toBeInTheDocument();
      expect(screen.queryByRole('heading', { name: 'PGT embryo results' })).not.toBeInTheDocument();
    });

    it('prints the signed version: the page Print prints is the record', async () => {
      mockSignedCase();
      const print = vi.spyOn(window, 'print').mockImplementation(() => undefined);
      const { container } = renderPage();

      fireEvent.click(await screen.findByRole('button', { name: 'Print signed version 2' }));
      expect(print).toHaveBeenCalledTimes(1);
      // What prints is the record: its variant, not the live report's.
      expect(screen.getByRole('heading', { name: '17-43000000-A-G' })).toBeInTheDocument();
      expect(screen.queryByRole('heading', { name: /BRCA1/ })).not.toBeInTheDocument();
      // The actions and the comparison with today's data stay off the printout.
      expect(screen.getByRole('button', { name: 'Print signed version 2' }).closest('.no-print')).not.toBeNull();
      expect(
        (await screen.findByText('The family’s current data still matches this signed version.')).closest('.no-print'),
      ).not.toBeNull();
      expect(container.querySelector('.report-print-notice')).toBeNull();
      print.mockRestore();
    });

    it('shows the Sample QC verdict as signed: a check not run counts as a warning', async () => {
      const noChrX = 'No chrX genotypes available for sex inference.';
      const note =
        'Sex could not be checked for sample PROBAND. A check that could not run counts as a warning, not a pass.';
      mockSignedCase({
        versions: [{ ...SIGNED_ENTRY, qc_status: 'warn' }],
        snapshot: {
          ...SIGNED_SNAPSHOT,
          sample_qc: {
            ...SIGNED_SNAPSHOT.sample_qc,
            overall_status: 'warn',
            sex_checks: [{ ...SIGNED_SNAPSHOT.sample_qc.sex_checks[0], status: 'skip', message: noChrX }],
            notes: [note],
          },
        },
      });
      renderPage();
      const checks = (await screen.findByRole('heading', { name: 'Checks at sign-out' })).closest('section')!;
      expect(checks).toHaveTextContent('Overall: Warning (Trio WGS).');
      expect(checks).toHaveTextContent(`Sex of PROBAND: Not run — ${noChrX}`);
      expect(within(checks).getByText(note)).toBeInTheDocument();
    });

    it('shows the reported repeat and Paraphase reviews, their drift and the calls without a review', async () => {
      const [HTT] = SIGNED_REPEAT_EXPANSIONS.loci;
      // A member's GBA result as a review froze it: its key copy number, or none.
      const gbaSample = (sample: string, status: string, value?: number | null) => ({
        sample,
        status,
        copy_number_signal: false,
        total_cn: null,
        gene_cn: null,
        highest_total_cn: null,
        sample_sex: null,
        copy_number: value === undefined ? [] : [{ key: 'gba_cn', label: 'GBA CN', value }],
        fusion_count: null,
        allele_reading: null,
      });
      mockSignedCase({
        snapshot: {
          ...SIGNED_SNAPSHOT,
          repeat_expansion_reviews: [
            {
              key: 'HD_HTT',
              classification: 'normal',
              classification_label: 'Normal',
              tags: ['report'],
              reported: true,
              note: 'Relevant negative.',
              reviewed_by: 'analyst',
              reviewed_at: '2026-06-24T10:00:00+00:00',
              evidence_snapshot: {
                captured_at: '2026-06-24T10:00:00+00:00',
                evidence: {
                  ...HTT,
                  calls: [
                    {
                      ...HTT.calls[0],
                      alleles: [
                        { ...HTT.calls[0].alleles[0], repeat_count: 17, trgt_repeat_count: 17 },
                        { ...HTT.calls[0].alleles[1], repeat_count: 42, trgt_repeat_count: 42 },
                      ],
                    },
                  ],
                },
              },
              drift: { status: 'changed', changes: ['PROBAND: 42 → 44'] },
            },
          ],
          // A Paraphase review reads its calls from the region's frozen samples: the key copy
          // number each member had, or none.
          paraphase_reviews: [
            {
              key: 'GBA',
              classification: 'carrier',
              classification_label: 'Carrier',
              tags: ['report'],
              reported: true,
              note: 'One functional GBA copy.',
              reviewed_by: 'analyst',
              reviewed_at: '2026-06-24T10:00:00+00:00',
              evidence_snapshot: {
                captured_at: '2026-06-24T10:00:00+00:00',
                evidence: {
                  gene: 'GBA',
                  region_id: 'gba',
                  region: 'GBA/GBAP1',
                  medically_relevant: true,
                  status_rule: null,
                  allele_rule: null,
                  expected_copy_number: null,
                  samples: [
                    gbaSample('PROBAND', 'carrier', 1),
                    gbaSample('MOTHER', 'no_call', null),
                    gbaSample('FATHER', 'normal'),
                  ],
                },
              },
              drift: { status: 'unchanged', changes: [] },
            },
          ],
          finding_review_drift: {
            checked: 1,
            drifted_count: 1,
            drifted: [
              {
                kind: 'repeat',
                key: 'HD_HTT',
                classification: 'normal',
                reported: true,
                status: 'changed',
                changes: ['PROBAND: 42 → 44'],
              },
            ],
          },
          unreviewed_findings: [
            {
              kind: 'paraphase',
              key: 'smn1',
              gene: 'SMN1/SMN2',
              reasons: ['no_review'],
              status: 'carrier',
              samples: [{ sample: 'PROBAND', status: 'carrier', near_boundary: false }],
              known_pathogenic: [],
              conclusion: null,
            },
          ],
          acknowledged_drift: true,
          drift_acknowledgement_reason: 'Re-reviewed with the lab.',
          acknowledged_unreviewed_findings: true,
          unreviewed_findings_acknowledgement_reason: 'Carrier status reported separately.',
        },
      });
      renderPage();

      const section = await screen.findByRole('region', { name: 'Reported repeat expansions and Paraphase findings' });
      expect(section).toHaveTextContent("Analyst's classification: Normal · differs from CoGA's status");
      expect(section).toHaveTextContent('PROBAND: 17 / 42 — Pathogenic');
      const paraphase = within(section).getByText('GBA/GBAP1').closest('li')!;
      expect(paraphase).toHaveTextContent('(Paraphase region)');
      expect(paraphase).toHaveTextContent("Analyst's classification: Carrier");
      expect(paraphase).not.toHaveTextContent('differs from');
      expect(paraphase).not.toHaveTextContent('since review');
      expect(within(paraphase).getAllByRole('listitem').map((call) => call.textContent)).toEqual([
        'PROBAND: GBA CN 1 — Carrier',
        'MOTHER: GBA CN no call — No-call',
        'FATHER: Normal',
      ]);
      expect(paraphase).toHaveTextContent('One functional GBA copy.');
      const drift =screen.getByRole('heading', { name: 'Evidence drift at sign-out' }).closest('section')!;
      expect(drift).toHaveTextContent('HTT (repeat locus review) — its calls changed since the review: PROBAND: 42 → 44');
      const checks = screen.getByRole('heading', { name: 'Checks at sign-out' }).closest('section')!;
      expect(checks).toHaveTextContent('SMN1/SMN2 (Paraphase region): PROBAND carrier');
      expect(checks).toHaveTextContent('Carrier status reported separately.');
    });

    it('names what the signed record could not capture', async () => {
      mockSignedCase({
        detail: (version) =>
          Promise.resolve({
            data: {
              ...SIGNED_ENTRY,
              verified: true,
              snapshot: { ...SIGNED_SNAPSHOT, version },
              not_captured: [
                { section: 'sequencing_qc', item: 'Sequencing-QC cut-offs', reason: 'QC thresholds could not be resolved' },
                { section: 'modules', item: 'Monarch', reason: 'lookup failed' },
              ],
            },
          }),
      });
      renderPage();

      const note = await screen.findByText(/Not captured in signed version 2:/);
      expect(note.closest('p')?.textContent).toMatch(
        /Sequencing-QC cut-offs \(QC thresholds could not be resolved\); Monarch \(lookup failed\)\./,
      );
    });

    it('shows no capture note for a complete signed record', async () => {
      mockSignedCase();
      renderPage();

      await signedRecordCard();
      expect(screen.queryByText(/Not captured in signed version/)).not.toBeInTheDocument();
    });

    it('counts and lists the SV/CNV classifications whose evidence had moved at sign-out', async () => {
      const evidence: SnapshotStructuralEvidence = {
        source: 'needlr',
        sv_type: 'DEL',
        chrom: '18',
        start: 100,
        end: 400,
        sv_len: 300,
        remote_chrom: null,
        remote_start: null,
        gene_symbols: [],
        gene_count: 0,
        gene_count_tier: '3A',
        dosage: cnvDosage({ constrained_genes: [{ gene: 'TCF4', pli: 0.99 }] }),
        inheritance: null,
        parents: [],
        annotation_hash: 'h',
      };
      mockSignedCase({
        versions: [{ ...SIGNED_ENTRY, drift_acknowledged: true, drift_acknowledgement_reason: 'SV re-reviewed' }],
        snapshot: {
          ...SIGNED_SNAPSHOT,
          structural_drift: {
            checked: 2,
            drifted_count: 1,
            drifted: [
              {
                variant_id: 'sv-18-del',
                classification: null,
                cnv_class: null,
                status: 'drifted',
                classified_by: 'bob',
                classified_at: null,
                changed: ['constrained_genes'],
                evidence_from: evidence,
                evidence_to: { ...evidence, dosage: cnvDosage() },
              },
            ],
          },
          acknowledged_drift: true,
          drift_acknowledgement_reason: 'SV re-reviewed',
        },
      });
      renderPage();

      await signedRecordCard();
      const drift = screen.getByRole('heading', { name: 'Evidence drift at sign-out' }).closest('section')!;
      // Only an SV/CNV classification drifted: the record must not read as if none had.
      expect(drift).not.toHaveTextContent('No reported classification had changed evidence');
      expect(drift).toHaveTextContent(
        '1 classification had evidence that changed, or could not be verified, when this version was signed',
      );
      expect(drift).toHaveTextContent('sv-18-del (structural variant) — constrained genes: TCF4 (pLI 0.990) → none (classified by bob)');
      expect(drift).toHaveTextContent('Signed out over it, with the reason: SV re-reviewed.');
    });

    it('shows the frequencies and in-silico scores frozen with a classification, and those that had moved', async () => {
      const [reported] = SIGNED_SNAPSHOT.reported_variants;
      mockSignedCase({
        versions: [{ ...SIGNED_ENTRY, drift_acknowledged: true, drift_acknowledgement_reason: 'REVEL re-reviewed' }],
        snapshot: {
          ...SIGNED_SNAPSHOT,
          reported_variants: [
            {
              ...reported,
              evidence_snapshot: {
                ...reported.evidence_snapshot,
                transcript_id: 'ENST00000000001',
                frequencies: {
                  gnomad_af: 3.1e-5,
                  gnomad_exomes_af: null,
                  gnomad_genomes_af: 3.1e-5,
                  gnomad_popmax_af: null,
                  topmed_af: null,
                  gnomad_ac: 4,
                  gnomad_hom_count: 0,
                  gnomad_hemi_count: null,
                  gnomad_af_unread: ['gnomAD exomes 0.2&0.00001'],
                },
                in_silico: {
                  cadd_phred: 24.3,
                  revel: 0.412,
                  spliceai_max: 0.02,
                  sift: 'deleterious(0.01)',
                  polyphen: 'probably_damaging(0.981)',
                  alpha_missense_class: null,
                  alpha_missense_pathogenicity: null,
                },
              },
            },
          ],
          drift: {
            checked: 1,
            drifted_count: 1,
            drifted: [
              {
                variant_id: '17-43000000-A-G',
                status: 'drifted',
                changed: ['revel', 'annotations'],
                evidence_from: { revel: 0.412 },
                evidence_to: { revel: 0.951 },
                classified_by: 'alice',
                acmg_class: 'acmg_class_4',
                classified_at: null,
                annotation_version_from: null,
                annotation_version_to: null,
                clinvar_coga_from: null,
                clinvar_coga_to: null,
              },
            ],
          },
          acknowledged_drift: true,
          drift_acknowledgement_reason: 'REVEL re-reviewed',
        },
      });
      renderPage();

      await signedRecordCard();
      const variant = screen.getByRole('heading', { name: '17-43000000-A-G' }).closest('article')!;
      expect(variant).toHaveTextContent('with annotation version v1.');
      expect(variant).toHaveTextContent(
        'Read from its primary transcript ENST00000000001: population frequencies gnomAD AF 3.10e-5, ' +
          'gnomAD exomes AF not annotated, gnomAD genomes AF 3.10e-5, gnomAD popmax AF not annotated, ' +
          'TOPMed AF not annotated, gnomAD allele count 4, gnomAD homozygotes 0, gnomAD hemizygotes not ' +
          'annotated and unread (several values) gnomAD exomes 0.2&0.00001; in silico scores CADD 24.3, REVEL 0.412, SpliceAI 0.02, SIFT deleterious(0.01), PolyPhen ' +
          'probably_damaging(0.981), AlphaMissense class not annotated and AlphaMissense score not annotated.',
      );
      const drift = screen.getByRole('heading', { name: 'Evidence drift at sign-out' }).closest('section')!;
      expect(drift).toHaveTextContent('17-43000000-A-G — REVEL 0.412 → 0.951 (classified by alice)');
      expect(drift).toHaveTextContent('Signed out over it, with the reason: REVEL re-reviewed.');
      // The record's evidence holds no consequence and no gene missense Z: nothing is said of them.
      expect(variant).not.toHaveTextContent(/consequence|missense Z/);
    });

    it('shows the consequence, LoF call and gene missense Z frozen with a classification, and those that had moved', async () => {
      const [reported] = SIGNED_SNAPSHOT.reported_variants;
      mockSignedCase({
        versions: [{ ...SIGNED_ENTRY, drift_acknowledged: true, drift_acknowledgement_reason: 'PP2 re-reviewed' }],
        snapshot: {
          ...SIGNED_SNAPSHOT,
          reported_variants: [
            {
              // A missense variant: its gene's missense Z, which PP2 reads, is frozen too.
              ...reported,
              evidence_snapshot: {
                ...reported.evidence_snapshot,
                transcript_id: 'ENST00000000001',
                consequence: { effect: 'missense_variant', impact: 'MODERATE', lof: null },
                gene_constraint: { gene_missense_z: 2.95, gene_missense_z_source: 'gene_profile' },
              },
            },
          ],
          drift: {
            checked: 1,
            drifted_count: 1,
            drifted: [
              {
                variant_id: '17-43000000-A-G',
                status: 'drifted',
                changed: ['gene_missense_z'],
                evidence_from: { gene_missense_z: 2.95 },
                evidence_to: { gene_missense_z: 3.52 },
                classified_by: 'alice',
                acmg_class: 'acmg_class_4',
                classified_at: null,
                annotation_version_from: null,
                annotation_version_to: null,
                clinvar_coga_from: null,
                clinvar_coga_to: null,
              },
            ],
          },
          acknowledged_drift: true,
          drift_acknowledgement_reason: 'PP2 re-reviewed',
        },
      });
      renderPage();

      await signedRecordCard();
      const variant = screen.getByRole('heading', { name: '17-43000000-A-G' }).closest('article')!;
      expect(variant).toHaveTextContent(
        "Read from its primary transcript ENST00000000001: consequence missense_variant, impact MODERATE and LoF not annotated. From its gene's profile: gnomAD missense Z 2.95.",
      );
      const drift = screen.getByRole('heading', { name: 'Evidence drift at sign-out' }).closest('section')!;
      expect(drift).toHaveTextContent('17-43000000-A-G — gnomAD missense Z 2.95 → 3.52 (classified by alice)');
    });

    it("shows a missense Z PP2 read from the VCF, and one read from another source since", async () => {
      const [reported] = SIGNED_SNAPSHOT.reported_variants;
      mockSignedCase({
        versions: [{ ...SIGNED_ENTRY, drift_acknowledged: true, drift_acknowledgement_reason: 'PP2 re-reviewed' }],
        snapshot: {
          ...SIGNED_SNAPSHOT,
          reported_variants: [
            {
              // The gene's profile held no missense Z: PP2 read the VCF's own MISSENSE_Z.
              ...reported,
              evidence_snapshot: {
                ...reported.evidence_snapshot,
                gene_constraint: { gene_missense_z: 4.2, gene_missense_z_source: 'vcf' },
              },
            },
          ],
          drift: {
            checked: 1,
            drifted_count: 1,
            drifted: [
              {
                variant_id: '17-43000000-A-G',
                status: 'drifted',
                changed: ['gene_missense_z', 'gene_missense_z_source'],
                evidence_from: { gene_missense_z: 4.2, gene_missense_z_source: 'vcf' },
                evidence_to: { gene_missense_z: 3.52, gene_missense_z_source: 'gene_profile' },
                classified_by: 'alice',
                acmg_class: 'acmg_class_4',
                classified_at: null,
                annotation_version_from: null,
                annotation_version_to: null,
                clinvar_coga_from: null,
                clinvar_coga_to: null,
              },
            ],
          },
          acknowledged_drift: true,
          drift_acknowledgement_reason: 'PP2 re-reviewed',
        },
      });
      renderPage();

      await signedRecordCard();
      const variant = screen.getByRole('heading', { name: '17-43000000-A-G' }).closest('article')!;
      expect(variant).toHaveTextContent("From the VCF's MISSENSE_Z, as its gene's profile held none: gnomAD missense Z 4.20.");
      expect(variant).not.toHaveTextContent("From its gene's profile");
      const drift = screen.getByRole('heading', { name: 'Evidence drift at sign-out' }).closest('section')!;
      expect(drift).toHaveTextContent(
        '17-43000000-A-G — gnomAD missense Z 4.20 (VCF) → 3.52 (gene profile) (classified by alice)',
      );
    });

    it('lists a ClinVar review status that had moved apart, as noted and not counted', async () => {
      const coga = (reviewStatus: string, stars: number, release: string): ClinvarCogaOut => ({
        alt: 'G',
        status: 'in_release',
        release,
        classification: 'Pathogenic',
        review_status: reviewStatus,
        stars,
        conditions: [],
        conflicting: [],
        variation_id: 900001,
        included_only: false,
      });
      mockSignedCase({
        snapshot: {
          ...SIGNED_SNAPSHOT,
          drift: {
            checked: 1,
            drifted_count: 0,
            drifted: [
              {
                variant_id: '17-43000000-A-G',
                status: 'noted',
                clinvar_coga_from: [coga('criteria provided, single submitter', 1, '2026-06-15')],
                clinvar_coga_to: [coga('reviewed by expert panel', 3, '2026-06-22')],
                changed: [],
                classified_by: 'alice',
                acmg_class: 'acmg_class_4',
                classified_at: null,
                annotation_version_from: null,
                annotation_version_to: null,
                evidence_from: null,
                evidence_to: null,
              },
            ],
          },
        },
      });
      renderPage();

      await signedRecordCard();
      const drift = screen.getByRole('heading', { name: 'Evidence drift at sign-out' }).closest('section')!;
      expect(drift).toHaveTextContent('No reported classification had changed evidence when this version was signed');
      expect(drift).toHaveTextContent(
        'Noted, not counted: the review status or the stars of the same ClinVar classification had changed:' +
          '17-43000000-A-G — ClinVar 2026-06-15: Pathogenic ★☆☆☆, criteria provided, single submitter → ' +
          'ClinVar 2026-06-22: Pathogenic ★★★☆, reviewed by expert panel',
      );
    });

    it('shows the overrides frozen into the signed version', async () => {
      const entry = {
        ...SIGNED_ENTRY,
        qc_status: 'fail',
        qc_acknowledged: true,
        qc_acknowledgement_reason: 'Repeat genotyping confirms identity',
        drift_acknowledged: true,
        drift_acknowledgement_reason: 'reviewed',
      };
      mockSignedCase({
        versions: [entry],
        snapshot: {
          ...SIGNED_SNAPSHOT,
          sample_qc: { ...SIGNED_SNAPSHOT.sample_qc, overall_status: 'fail' },
          acknowledged_qc: true,
          qc_acknowledgement_reason: 'Repeat genotyping confirms identity',
          drift: {
            checked: 1,
            drifted_count: 1,
            drifted: [
              {
                variant_id: '17-43000000-A-G',
                status: 'drifted',
                clinvar_coga_from: [clinvarIn('Uncertain_significance', '2026-06-15')],
                clinvar_coga_to: [clinvarIn('Likely_pathogenic', '2026-06-22')],
                changed: ['clinvar_coga'],
                classified_by: 'alice',
                acmg_class: 'acmg_class_4',
                classified_at: null,
                annotation_version_from: null,
                annotation_version_to: null,
                evidence_from: null,
                evidence_to: null,
              },
            ],
          },
          acknowledged_drift: true,
          drift_acknowledgement_reason: 'reviewed',
        },
      });
      renderPage();

      const card = await signedRecordCard();
      expect(within(card).getByText('Sample QC').closest('p')).toHaveTextContent(
        'Sample QC Fail — override acknowledged: Repeat genotyping confirms identity',
      );
      expect(within(card).getByText('Evidence drift').closest('p')).toHaveTextContent(
        'Evidence drift override acknowledged: reviewed',
      );
      const drift = screen.getByRole('heading', { name: 'Evidence drift at sign-out' }).closest('section')!;
      expect(drift).toHaveTextContent(
        '1 classification had evidence that changed, or could not be verified, when this version was signed',
      );
      expect(drift).toHaveTextContent(
        '17-43000000-A-G — ClinVar 2026-06-15: Uncertain significance → ClinVar 2026-06-22: Likely pathogenic (classified by alice)',
      );
      expect(drift).toHaveTextContent('Signed out over it, with the reason: reviewed.');
      const checks = screen.getByRole('heading', { name: 'Checks at sign-out' }).closest('section')!;
      expect(checks).toHaveTextContent('Overall: Fail (Trio WGS).');
      expect(checks).toHaveTextContent('Signed out over it, with the reason: Repeat genotyping confirms identity.');
    });

    it('says a pre-binding or unstamped build as the record holds it', async () => {
      mockSignedCase({ versions: [{ ...SIGNED_ENTRY, software_version: '0.0.0+unknown', git_sha: 'unknown' }] });
      renderPage();

      // An unstamped build shows the version but suppresses the "(unknown)" parens.
      const card = await signedRecordCard();
      expect(card).toHaveTextContent('Signed with CoGA 0.0.0+unknown');
      expect(screen.queryByText(/unknown\)/)).not.toBeInTheDocument();
    });

    it('marks a record that fails its content hash, on screen and in print', async () => {
      mockSignedCase({
        detail: (version) =>
          Promise.resolve({
            data: { ...SIGNED_ENTRY, verified: false, snapshot: { ...SIGNED_SNAPSHOT, version }, not_captured: [] },
          }),
      });
      const { container } = renderPage();

      expect(await screen.findByRole('alert')).toHaveTextContent(
        '⚠ The stored record does not match its content hash. It may have been changed after it was signed. Do not use it as the signed report, and report it.',
      );
      expect(container.querySelector('.report-print-notice')?.textContent).toMatch(
        /^Do not use — the stored record of signed version 2 does not match its content hash\./,
      );
    });

    it('says a superseded version is superseded, and opens the others', async () => {
      mockSignedCase({ versions: [SIGNED_ENTRY, V1_ENTRY] });
      const { container } = renderPage(undefined, '/families/F1/report?version=1');

      const card = await signedRecordCard(1);
      expect(card).toHaveTextContent('Signed version 1 — signed out by alice on 2026-06-20 09:00 UTC');
      expect(within(card).getByText('Superseded.').closest('p')).toHaveTextContent(
        'Superseded. Signed version 2, signed out by lab-signer on 2026-06-25 10:00 UTC, is the latest.',
      );
      expect(container.querySelector('.report-print-notice')?.textContent).toBe(
        'Superseded — signed version 2 replaces signed version 1.',
      );
      // Only the latest version is compared with the family's current data.
      expect(apiMock.get).not.toHaveBeenCalledWith('/families/F1/report/sign-out-check');

      const nav = screen.getByRole('navigation', { name: 'Signed versions' });
      expect(nav).toHaveTextContent('Signed versions version 2 (latest) · version 1');
      fireEvent.click(within(nav).getByRole('link', { name: 'version 2' }));
      expect(await signedRecordCard(2)).toHaveTextContent('This is the latest signed version.');
    });

    it('says when the family’s data changed since the latest signed version, off the printout', async () => {
      mockSignedCase({
        check: () => checkResult({ matches: false, changed_sections: ['reported_variants', 'import_incomplete'] }),
      });
      const { container } = renderPage();

      const line = (await screen.findByText(/Changed since this version was signed:/)).closest('p')!;
      expect(line).toHaveTextContent(
        '⚠ Changed since this version was signed: reported small variants and import completeness. This page still shows version 2 as it was signed.',
      );
      expect(line).toHaveClass('no-print');
      // The version is still what was signed: its printout carries no notice.
      expect(container.querySelector('.report-print-notice')).toBeNull();
    });

    it('shows the compound-het pair review that reports a variant', async () => {
      mockSignedCase({
        snapshot: {
          ...SIGNED_SNAPSHOT,
          reported_variants: [
            {
              variant_id: '1-3001-A-G',
              classification: null,
              class_shown: null,
              classified_for: null,
              classified_by: null,
              classified_at: null,
              acmg_class: null,
              acmg: null,
              tags: [],
              note: null,
              evidence_snapshot: null,
              compound_het: {
                partner_variant_ids: ['1-10000-A-G'],
                gene: 'GENE_RECESS',
                classification: null,
                tags: ['report'],
                note: 'In trans in the index.',
                phase_status: 'unknown',
              },
            },
          ],
        },
      });
      renderPage();

      const card = (await screen.findByRole('heading', { name: '1-3001-A-G' })).closest('article')!;
      expect(within(card).getByRole('heading', { name: 'Compound-het pair' })).toBeInTheDocument();
      expect(card).toHaveTextContent(
        'Reported through its compound-het pair review: paired with 1-10000-A-G in GENE_RECESS (phase unknown); the pair is tagged report.',
      );
      expect(card).toHaveTextContent('In trans in the index.');
      // Its own review holds no tag: the pair's tag reports it.
      expect(card).toHaveTextContent('Tags: none');
    });

    it('says when that comparison could not be made', async () => {
      mockSignedCase({ check: () => Promise.reject({ response: { status: 500, data: {} } }) });
      renderPage();

      expect(
        await screen.findByText('Whether the family’s current data still matches this version could not be checked.'),
      ).toBeInTheDocument();
    });

    it('downloads the signed version it shows', async () => {
      mockSignedCase();
      await expectSignedVersionDownload('/families/F1/report', 'Download signed version 2 (JSON)');
    });

    it('shows nothing in place of a signed version that cannot be loaded', async () => {
      let failing = true;
      mockSignedCase({
        detail: (version) =>
          failing
            ? Promise.reject({ response: { status: 500, data: {} } })
            : Promise.resolve({
                data: { ...SIGNED_ENTRY, verified: true, snapshot: { ...SIGNED_SNAPSHOT, version }, not_captured: [] },
              }),
      });
      renderPage();

      expect(await screen.findByText('Signed version 2 could not be loaded')).toBeInTheDocument();
      expect(
        screen.getByText('The signed record could not be retrieved or read, so it is not shown. Nothing is shown in its place.'),
      ).toBeInTheDocument();
      expect(screen.queryByText(/BRCA1/)).not.toBeInTheDocument();
      failing = false;
      fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
      expect(await signedRecordCard()).toBeInTheDocument();
    });

    it('says there is no such signed version', async () => {
      mockSignedCase();
      renderPage(undefined, '/families/F1/report?version=7');

      expect(await screen.findByText('There is no signed version 7')).toBeInTheDocument();
      expect(screen.getByRole('link', { name: 'View signed version 2' })).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
    });

    it('does not take an unreadable version number for a signed version', async () => {
      mockSignedCase();
      renderPage(undefined, '/families/F1/report?version=abc');

      expect(await screen.findByText('Not a signed version')).toBeInTheDocument();
      expect(screen.getByText('“abc” is not the number of a signed version.')).toBeInTheDocument();
    });
  });

  // The owner's decision of 2026-11-10: the live report and the signed version show
  // the class each reported variant's review shows, by the family page's rule, and beside it the
  // ACMG (or CNV) score when that is another class. Rendered from what the API served on real
  // Postgres and ClickHouse (backend/tests/e2e/test_e2e_signed_class_shown.py): the live lists,
  // the record signed from them, and the record signed after a class changed.
  describe('the class each reported variant shows', () => {
    // A signed version as GET …/report/sign-outs/{version} served it.
    type SignedDetail = Pick<(typeof CLASS_SHOWN_E2E)['signed'], 'version' | 'report_code' | 'content_hash' | 'signed_out_by' | 'signed_out_at'>;

    const classChips = (container: HTMLElement) =>
      Array.from(container.querySelectorAll('article.report-variant .report-classification-chip')).map(
        (chip) => chip.textContent,
      );

    const mockLiveLists = (structural: unknown[] = CLASS_SHOWN_E2E.live.structural) => {
      mockApi();
      const base = apiMock.get.getMockImplementation()!;
      apiMock.get.mockImplementation((url: string, config?: unknown) => {
        if (url.startsWith('/families/F1/small-variants')) {
          return Promise.resolve({ data: { variants: CLASS_SHOWN_E2E.live.small, total: CLASS_SHOWN_E2E.live.small.length } });
        }
        if (url.startsWith('/families/F1/structural-variants')) {
          return Promise.resolve({ data: { variants: structural, total: structural.length } });
        }
        return base(url, config);
      });
    };

    const mockSignedRecord = (record: SignedDetail, check = () => checkResult({ version: record.version })) =>
      mockSignedCase({
        versions: [
          {
            ...SIGNED_ENTRY,
            version: record.version,
            report_code: record.report_code,
            content_hash: record.content_hash,
            signed_out_by: record.signed_out_by,
            signed_out_at: record.signed_out_at,
          },
        ],
        detail: (version) =>
          version === record.version
            ? Promise.resolve({ data: record })
            : Promise.reject({ response: { status: 404, data: { detail: 'Sign-out version not found' } } }),
        check,
      });

    it('shows on the live report the class each review shows, with the score beside it when another', async () => {
      mockLiveLists();
      const { container } = renderPage(undefined, '/families/F1/report?view=live');

      await waitFor(() => expect(classChips(container)).toHaveLength(6));
      expect(classChips(container)).toEqual([
        // ACMG class 4, then the review dialog's class 3: the class chosen, the score beside it.
        'VUS - class 3 (ACMG score: Likely pathogenic - class 4 · 8 pts)',
        // A class tag alone: it read Not classified.
        'Likely pathogenic - class 4',
        // "VUS" beside the tag of class 4: it read "VUS".
        'VUS - class 3',
        // "Pathogenic" alone: it read "Pathogenic".
        'Pathogenic - class 5',
        // The CNV-scored deletion, its text and its scoring alike; the breakend's class tag.
        'Pathogenic - class 5 · +1.00 pts',
        'Likely pathogenic - class 4',
      ]);
      // The criteria are named for the class they score, never as the grounds of the class chosen.
      expect(
        screen.getByText(/score this variant/, { selector: 'p' }),
      ).toHaveTextContent(
        'The ACMG/AMP criteria PVS1 score this variant Likely pathogenic - class 4; it is classified as VUS - class 3.',
      );
    });

    it('shows on the live report an SV whose text was cleared as not classified, its CNV score beside it', async () => {
      mockLiveLists(CLASS_SHOWN_E2E.live.structural_text_cleared);
      const { container } = renderPage(undefined, '/families/F1/report?view=live');

      await waitFor(() => expect(classChips(container)).toHaveLength(6));
      expect(classChips(container).slice(4)).toEqual([
        'Not classified (CNV score: Pathogenic - class 5 · +1.00 pts)',
        'Likely pathogenic - class 4',
      ]);
    });

    it('shows on the signed version the class its record froze, the score beside it, in print too', async () => {
      mockSignedRecord(CLASS_SHOWN_E2E.signed);
      const print = vi.spyOn(window, 'print').mockImplementation(() => undefined);
      const { container } = renderPage();

      await screen.findByRole('heading', { name: '1-2000-C-T' });
      // The record's order: the small variants, then the SVs, each by its ID.
      expect(classChips(container)).toEqual([
        'VUS - class 3 (ACMG score: Likely pathogenic - class 4 · 8 pts)',
        'Likely pathogenic - class 4',
        'VUS - class 3',
        'Pathogenic - class 5',
        'Likely pathogenic - class 4',
        'Pathogenic - class 5 · +1.00 pts',
      ]);
      const overridden = screen.getByRole('heading', { name: '1-2000-C-T' }).closest('article')!;
      expect(overridden).toHaveTextContent(
        'The ACMG/AMP criteria PVS1 score this variant Likely pathogenic - class 4; it is classified as VUS - class 3.',
      );
      // The deletion's ClinGen criteria give the class its review shows: one sentence, as before.
      const scored = screen.getByRole('heading', { name: 'Structural variant 1-7000-12000-DEL---' }).closest('article')!;
      expect(scored).toHaveTextContent('This variant was classified as Pathogenic - class 5 by the ClinGen CNV criteria 2A.');
      // Print prints this view: the classes are on the printout.
      fireEvent.click(screen.getByRole('button', { name: `Print signed version ${CLASS_SHOWN_E2E.signed.version}` }));
      expect(print).toHaveBeenCalledTimes(1);
      container.querySelectorAll('.report-classification-chip').forEach((chip) => expect(chip.closest('.no-print')).toBeNull());
      print.mockRestore();
    });

    it('shows a record signed after a class changed with the classes then shown', async () => {
      mockSignedRecord(CLASS_SHOWN_E2E.signed_after_change);
      const { container } = renderPage();

      await screen.findByRole('heading', { name: '1-4000-T-C' });
      expect(classChips(container)).toEqual([
        'VUS - class 3 (ACMG score: Likely pathogenic - class 4 · 8 pts)',
        'Likely pathogenic - class 4',
        // "VUS" became "Likely benign", its tags as they were.
        'Likely benign - class 2',
        'Pathogenic - class 5',
        'Likely pathogenic - class 4',
        // Its text cleared, its CNV scoring kept: the score, never the class.
        'Not classified (CNV score: Pathogenic - class 5 · +1.00 pts)',
      ]);
      const cleared = screen.getByRole('heading', { name: 'Structural variant 1-7000-12000-DEL---' }).closest('article')!;
      expect(cleared).toHaveTextContent('The ClinGen CNV criteria 2A score this variant Pathogenic - class 5; it is not classified.');
    });
  });

  describe('the live report of a signed case', () => {
    it('is labelled as not the signed version, even when its content matches', async () => {
      mockSignedCase();
      const { container } = renderPage(undefined, '/families/F1/report?view=live');

      // Live data: the variant description and gene context the signed record does not hold.
      expect(await screen.findByRole('heading', { name: /BRCA1 c\.123A>G/ })).toBeInTheDocument();
      expect(await screen.findByText('This is the live report, not signed version 2.')).toBeInTheDocument();
      expect(await screen.findByText(/This page still matches signed version 2\./)).toHaveTextContent(
        'Signed version 2 (report code 7KQM2X-2-4PHT) was signed out by lab-signer on 2026-06-25 10:00 UTC. ' +
          'Outcome: Reportable finding. ',
      );
      expect(screen.getByText('Clinical report — live, not the signed version')).toBeInTheDocument();
      expect(screen.queryByText(/✓/)).not.toBeInTheDocument();
      expect(container.querySelector('.report-print-notice')?.textContent).toBe(
        'Not the signed report — this is the live report. Print signed version 2 from its record.',
      );
      // Signing out again is done from here.
      expect(screen.getByRole('button', { name: /Amend sign-out/ })).toBeEnabled();

      // The signed version is one click away.
      fireEvent.click(screen.getByRole('link', { name: 'View signed version 2' }));
      expect(await signedRecordCard()).toBeInTheDocument();
      expect(screen.queryByRole('heading', { name: /BRCA1/ })).not.toBeInTheDocument();
    });

    it('is opened from the signed version', async () => {
      mockSignedCase();
      renderPage();

      await signedRecordCard();
      fireEvent.click(screen.getAllByRole('link', { name: 'Open the live report' })[0]);
      expect(await screen.findByRole('heading', { name: /BRCA1 c\.123A>G/ })).toBeInTheDocument();
      expect(await screen.findByText('This is the live report, not signed version 2.')).toBeInTheDocument();
    });

    it('warns — on screen and in print — when the content changed after sign-out', async () => {
      mockSignedCase({
        check: () => checkResult({ matches: false, changed_sections: ['reported_variants', 'sequencing_qc'] }),
      });
      const { container } = renderPage(undefined, '/families/F1/report?view=live');

      expect(
        await screen.findByText(/reported small variants and sequencing QC cut-offs/),
      ).toBeInTheDocument();
      expect(screen.getByText(/Changed since sign-out/)).toBeInTheDocument();
      expect(container.querySelector('.report-print-notice')?.textContent).toMatch(
        /Not the signed report — the content differs from signed version 2/,
      );
    });

    it('treats the page as unsigned when the check cannot be made', async () => {
      mockSignedCase({ check: () => Promise.reject({ response: { status: 500, data: {} } }) });
      const { container } = renderPage(undefined, '/families/F1/report?view=live');

      expect(
        await screen.findByText(/could not be checked against signed version 2 — treat it as unsigned/),
      ).toBeInTheDocument();
      expect(container.querySelector('.report-print-notice')?.textContent).toMatch(/Not verified/);
    });

    it('downloads the frozen signed version', async () => {
      mockSignedCase();
      await expectSignedVersionDownload('/families/F1/report?view=live', /Download signed version 2/);
    });

    it('is neither a draft nor signable while the sign-out record loads', async () => {
      mockApi();
      const base = apiMock.get.getMockImplementation()!;
      apiMock.get.mockImplementation((url: string, config?: unknown) =>
        url === '/families/F1/report/sign-outs' ? new Promise(() => undefined) : base(url, config),
      );
      const { container } = renderPage(undefined, '/families/F1/report?view=live');

      expect(await screen.findByRole('heading', { name: /BRCA1 c\.123A>G/ })).toBeInTheDocument();
      expect(screen.getByText('Clinical report — live')).toBeInTheDocument();
      expect(container.querySelector('.report-print-notice')?.textContent).toMatch(
        /The sign-out record is still loading — do not use as the signed report\./,
      );
      expect(screen.queryByText(/Draft — this report has not been signed/)).not.toBeInTheDocument();
      expect(screen.getByRole('button', { name: /Sign out report/ })).toBeDisabled();
    });
  });

  it('shows the signer the version just signed, from its record', async () => {
    let signed = false;
    const V1_SIGNED = { ...SIGNED_ENTRY, version: 1, report_code: '7KQM2X-1-B3HV' };
    mockApi();
    const base = apiMock.get.getMockImplementation()!;
    apiMock.get.mockImplementation((url: string, config?: unknown) => {
      if (url === '/families/F1/report/sign-outs') {
        return Promise.resolve({
          data: {
            family_id: 'F1',
            latest: signed ? V1_SIGNED : null,
            submissions: [], latest_per_analysis: signed ? [V1_SIGNED] : [],
            signouts: signed ? [V1_SIGNED] : [],
          },
        });
      }
      if (url === '/families/F1/report/sign-outs/1') {
        return Promise.resolve({
          data: { ...V1_SIGNED, verified: true, snapshot: { ...SIGNED_SNAPSHOT, version: 1 }, not_captured: [] },
        });
      }
      if (url === '/families/F1/report/sign-out-check') return checkResult({ version: 1, matches: true });
      return base(url, config);
    });
    apiMock.post.mockImplementation(() => {
      signed = true;
      return Promise.resolve({ data: { ...V1_SIGNED, snapshot: SIGNED_SNAPSHOT, not_captured: [] } });
    });
    renderPage();

    // A case never signed out opens on the live report, a draft.
    expect(await screen.findByText('Clinical report — draft, not signed')).toBeInTheDocument();
    fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));

    const card = await signedRecordCard(1);
    expect(card).toHaveTextContent('Signed version 1 — signed out by lab-signer on 2026-06-25 10:00 UTC');
    // The sign-out confirmed, with the report code the EPD report is to quote; on screen only.
    // (The refreshed sign-out list can draw the version a moment before the page has moved to
    // it, so the confirmation is waited for.)
    const confirmation = await within(card).findByRole('status');
    expect(confirmation).toHaveTextContent(
      'Signed out as version 1. Report code 7KQM2X-1-B3HV: the EPD report refers to this record by it.',
    );
    expect(confirmation).toHaveClass('no-print');
    expect(within(card).getByText('Report code').closest('p')).toHaveTextContent('Report code 7KQM2X-1-B3HV');
    expect(await screen.findByText('The family’s current data still matches this signed version.')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: /BRCA1/ })).not.toBeInTheDocument();
  });

  it('says on the live report what a sign-out is, and names the signed version’s report code', async () => {
    mockApi();
    renderPage();
    expect(
      await screen.findByText(
        'Signing out is the analytical sign-off in CoGA, which closes and freezes the analysis; the medical sign-off of the patient report happens in the EPD, which refers to the signed record by its report code.',
      ),
    ).toBeInTheDocument();
  });

  it('marks an unsigned report as a draft in print', async () => {
    mockUnsignedFamily();
    const { container } = renderPage();

    await screen.findByRole('button', { name: /Sign out report/ });
    expect(container.querySelector('.report-print-notice')?.textContent).toMatch(
      /Draft — this report has not been signed/,
    );
  });

  // The drift refusal lists the classifications it counts, as the signed record freezes them,
  // with the fingerprint the dialog sends back.
  const DRIFT_FINGERPRINT = 'c'.repeat(64);
  const DRIFT_409 = {
    response: {
      status: 409,
      data: {
        detail: {
          gate: 'evidence_drift',
          message:
            '3 classification(s) (1 of them structural-variant or CNV classifications) have evidence that changed, or that cannot be verified (no frozen snapshot), since they were made. Re-review, or acknowledge the drift to sign out anyway.',
          drifted: [
            {
              variant_id: '17-43000000-A-G',
              acmg_class: 'acmg_class_4',
              status: 'drifted',
              clinvar_coga_from: [clinvarIn('Uncertain_significance', '2026-11-15')],
              clinvar_coga_to: [clinvarIn('Pathogenic', '2026-11-22')],
              changed: ['clinvar_coga', 'annotations'],
              evidence_from: null,
              evidence_to: null,
            },
            { variant_id: '2-200-C-T', acmg_class: 'acmg_class_3', status: 'no_snapshot' },
          ],
          structural_drifted: [
            {
              variant_id: '1-7000-12000-DEL',
              classification: 'likely_pathogenic',
              cnv_class: 'likely_pathogenic',
              status: 'drifted',
              changed: ['gene_symbols'],
              evidence_from: { source: 'needlr', gene_symbols: ['BRCA2'] },
              evidence_to: { source: 'needlr', gene_symbols: ['BRCA2', 'N4BP2L1'] },
            },
          ],
          concerns_fingerprint: DRIFT_FINGERPRINT,
          concerns_changed: false,
        },
      },
    },
  };

  it('requires a reason to override the evidence-drift gate (no bare confirm)', async () => {
    mockUnsignedFamily();
    const confirmSpy = vi.spyOn(window, 'confirm');
    const posts: Array<Record<string, unknown>> = [];
    apiMock.post.mockImplementation((_url: string, body: Record<string, unknown>) => {
      posts.push(body);
      return posts.length === 1
        ? Promise.reject(DRIFT_409)
        : Promise.resolve({ data: { version: 1 } });
    });
    renderPage();

    fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));
    const dialog = await screen.findByRole('dialog', { name: /Evidence drift acknowledgement required/i });
    expect(within(dialog).getByText(/have evidence that changed/)).toBeInTheDocument();
    // Each classification the acknowledgement covers, as the signed version will list it.
    expect(
      within(within(dialog).getByRole('list', { name: 'Classifications whose evidence changed or cannot be verified' }))
        .getAllByRole('listitem')
        .map((item) => item.textContent),
    ).toEqual([
      '17-43000000-A-G — ClinVar 2026-11-15: Uncertain significance → ClinVar 2026-11-22: Pathogenic',
      '2-200-C-T — no frozen evidence (not saved through ACMG classify)',
      '1-7000-12000-DEL (structural variant) — genes BRCA2 → BRCA2, N4BP2L1',
    ]);
    expect(screen.getByRole('button', { name: /Sign out anyway/ })).toBeDisabled();

    fireEvent.change(screen.getByLabelText(/despite the evidence drift/), {
      target: { value: 'ClinVar update reviewed; classification unchanged' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Sign out anyway/ }));

    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[1]).toMatchObject({
      acknowledge_drift: true,
      drift_acknowledgement_reason: 'ClinVar update reviewed; classification unchanged',
      drift_concerns_fingerprint: DRIFT_FINGERPRINT,
      acknowledge_qc: false,
    });
    expect(confirmSpy).not.toHaveBeenCalled();
    confirmSpy.mockRestore();
  });

  // An acknowledgement dialog closed with Cancel or Escape signs nothing out, and the next
  // attempt asks for the reason again: a typed reason is not kept for a later override.
  it.each([
    { gate: 'Sample QC', close: 'Cancel', reason: /despite the QC concerns/ },
    { gate: 'Sample QC', close: 'Escape', reason: /despite the QC concerns/ },
    { gate: 'evidence drift', close: 'Cancel', reason: /despite the evidence drift/ },
    { gate: 'evidence drift', close: 'Escape', reason: /despite the evidence drift/ },
  ])('closing the $gate override with $close does not sign out', async ({ gate, close, reason }) => {
    mockUnsignedFamily();
    const discard = vi.spyOn(window, 'confirm').mockReturnValue(true);
    const posts: Array<Record<string, unknown>> = [];
    apiMock.post.mockImplementation((_url: string, body: Record<string, unknown>) => {
      posts.push(body);
      return Promise.reject(gate === 'Sample QC' ? QC_409 : DRIFT_409);
    });
    const dialogName = gate === 'Sample QC' ? /Sample-integrity QC acknowledgement/i : /Evidence drift acknowledgement/i;
    renderPage();

    fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));
    const dialog = await screen.findByRole('dialog', { name: dialogName });
    fireEvent.change(within(dialog).getByLabelText(reason), { target: { value: 'Typed, then dropped.' } });
    if (close === 'Cancel') {
      fireEvent.click(within(dialog).getByRole('button', { name: /Cancel/ }));
    } else {
      fireEvent.keyDown(document, { key: 'Escape' });
      // The typed reason is discarded only once the user agrees.
      expect(discard).toHaveBeenCalledWith('Discard the reason you have typed?');
    }

    await waitFor(() => expect(screen.queryByRole('dialog', { name: dialogName })).not.toBeInTheDocument());
    expect(posts).toHaveLength(1); // only the initial attempt; no override post

    fireEvent.click(screen.getByRole('button', { name: /Sign out report/ }));
    const again = await screen.findByRole('dialog', { name: dialogName });
    expect(within(again).getByLabelText(reason)).toHaveValue('');
    expect(within(again).getByRole('button', { name: /Sign out anyway/ })).toBeDisabled();
    expect(posts).toHaveLength(2);
    expect(posts[1]).toMatchObject({ acknowledge_qc: false, acknowledge_drift: false });
    discard.mockRestore();
  });

  it('shows a 409 that names no gate as a refusal, never as the drift override', async () => {
    // A 409 without a gate opens no drift dialog: it would be an acknowledgement with nothing
    // listed to cover.
    mockUnsignedFamily();
    apiMock.post.mockRejectedValue({
      response: { status: 409, data: { detail: 'Refused for a reason this page does not know.' } },
    });
    renderPage();

    fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));
    expect(await screen.findByText(/Not signed out\./)).toBeInTheDocument();
    expect(screen.getByText(/Refused for a reason this page does not know\./)).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('carries the drift reason through a following Sample-QC override', async () => {
    mockUnsignedFamily();
    const posts: Array<Record<string, unknown>> = [];
    apiMock.post.mockImplementation((_url: string, body: Record<string, unknown>) => {
      posts.push(body);
      if (posts.length === 1) return Promise.reject(DRIFT_409);
      if (posts.length === 2) return Promise.reject(QC_409);
      return Promise.resolve({ data: { version: 1 } });
    });
    renderPage();

    fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));
    fireEvent.change(await screen.findByLabelText(/despite the evidence drift/), {
      target: { value: 'drift reviewed' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Sign out anyway/ }));

    fireEvent.change(await screen.findByLabelText(/despite the QC concern/), {
      target: { value: 'identity confirmed' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Sign out anyway/ }));

    await waitFor(() => expect(posts).toHaveLength(3));
    // Each acknowledgement travels on with the fingerprint of what its own dialog showed.
    expect(posts[2]).toMatchObject({
      acknowledge_drift: true,
      drift_acknowledgement_reason: 'drift reviewed',
      drift_concerns_fingerprint: DRIFT_FINGERPRINT,
      acknowledge_qc: true,
      qc_acknowledgement_reason: 'identity confirmed',
      qc_concerns_fingerprint: QC_FINGERPRINT,
    });
  });

  it('opens the drift dialog again when the drift changed while the QC dialog was open', async () => {
    // The drift was acknowledged, the QC dialog is open, and another classification drifts:
    // confirming the QC is refused at the drift gate, whose dialog lists the drift as it is now.
    // The QC acknowledgement already given travels on, and its concerns are checked again.
    mockUnsignedFamily();
    const changedDriftFingerprint = 'd'.repeat(64);
    const driftChanged409 = {
      response: {
        status: 409,
        data: {
          detail: {
            ...DRIFT_409.response.data.detail,
            drifted: [
              ...DRIFT_409.response.data.detail.drifted,
              { variant_id: '3-300-G-A', acmg_class: 'acmg_class_5', status: 'no_snapshot' },
            ],
            concerns_fingerprint: changedDriftFingerprint,
            concerns_changed: true,
          },
        },
      },
    };
    const posts: Array<Record<string, unknown>> = [];
    apiMock.post.mockImplementation((_url: string, body: Record<string, unknown>) => {
      posts.push(body);
      if (posts.length === 1) return Promise.reject(DRIFT_409);
      if (posts.length === 2) return Promise.reject(QC_409);
      if (posts.length === 3) return Promise.reject(driftChanged409);
      return Promise.resolve({ data: { version: 1 } });
    });
    renderPage();

    fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));
    fireEvent.change(await screen.findByLabelText(/despite the evidence drift/), {
      target: { value: 'drift reviewed' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Sign out anyway/ }));
    fireEvent.change(await screen.findByLabelText(/despite the QC concern/), {
      target: { value: 'identity confirmed' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Sign out anyway/ }));

    const dialog = await screen.findByRole('dialog', { name: /Evidence drift acknowledgement required/i });
    expect(within(dialog).getByRole('alert')).toHaveTextContent(/the concerns changed after this dialog listed them/);
    expect(within(dialog).getByText('3-300-G-A')).toBeInTheDocument();
    expect(within(dialog).getByLabelText(/despite the evidence drift/)).toHaveValue('');
    fireEvent.change(within(dialog).getByLabelText(/despite the evidence drift/), {
      target: { value: 'all three drifts reviewed' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: /Sign out anyway/ }));

    await waitFor(() => expect(posts).toHaveLength(4));
    expect(posts[3]).toMatchObject({
      acknowledge_drift: true,
      drift_acknowledgement_reason: 'all three drifts reviewed',
      drift_concerns_fingerprint: changedDriftFingerprint,
      acknowledge_qc: true,
      qc_acknowledgement_reason: 'identity confirmed',
      qc_concerns_fingerprint: QC_FINGERPRINT,
    });
  });

  it('shows a sign-out failure instead of failing silently', async () => {
    mockUnsignedFamily();
    apiMock.post.mockRejectedValue({
      response: { status: 500, data: { detail: 'database unavailable' } },
    });
    renderPage();

    fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent(/Not signed out\. database unavailable/);
  });

  // The package folder a family was imported from changed after its import (the owner's decision
  // of 2026-11-11): the report warns while it does, sign-out needs it acknowledged with a reason,
  // and the signed version keeps the change with the acknowledgement.
  // The owner's decisions of 2026-11-19: each analysis of a family that holds several is signed
  // out on its own, from its own report, its record freezing and its check comparing its own data;
  // the family's Report page shows where each stands.
  describe('a family holding several analyses', () => {
    const analysisEntry = (version: number, analysisType: string) => ({
      ...SIGNED_ENTRY,
      version,
      analysis_type: analysisType,
      report_code: `7KQM2X-${version}-4PHT`,
      signed_out_at: `2026-11-19T0${version}:00:00Z`,
    });

    /** The family holds `analysisTypes`, signed out as `versions` (newest first); the checks asked. */
    const serveAnalyses = (analysisTypes: string[], versions: Array<Record<string, unknown>>) => {
      mockSignedCase({ versions });
      const base = apiMock.get.getMockImplementation()!;
      const checked: Array<string | null> = [];
      apiMock.get.mockImplementation((url: string, config?: unknown) => {
        if (url === '/families/F1') {
          return (base(url, config) as Promise<{ data: Record<string, unknown> }>).then((response) => ({
            data: { ...response.data, metadata: { analyses: analysisTypes } },
          }));
        }
        if (url.startsWith('/families/F1/cnipt')) return Promise.resolve({ data: { family_id: 'F1', samples: [] } });
        if (url.startsWith('/families/F1/report/sign-out-check')) {
          const analysis = new URLSearchParams(url.split('?')[1] ?? '').get('analysis_type');
          checked.push(analysis);
          const latest = versions.find((entry) => entry.analysis_type === analysis);
          // The monogenic NIPT's data changed since its sign-out; the others' did not.
          return checkResult({
            analysis_type: analysis,
            version: latest?.version ?? null,
            matches: analysis !== 'monogenic_nipt',
            changed_sections: analysis === 'monogenic_nipt' ? ['reported_variants'] : [],
          });
        }
        return base(url, config);
      });
      apiMock.post.mockImplementation((_url: string, body: Record<string, unknown>) =>
        Promise.resolve({
          data: { ...analysisEntry(9, String(body.analysis_type)), snapshot: SIGNED_SNAPSHOT, not_captured: [] },
        }),
      );
      return checked;
    };

    it('says on top whether the pregnancy of the analysis read lies within the validated population', async () => {
      serveAnalyses(['conventional_nipt:ZW1', 'short_read_wgs'], []);
      const base = apiMock.get.getMockImplementation()!;
      apiMock.get.mockImplementation((url: string, config?: unknown) =>
        url === '/families/F1/pregnancy?analysis=conventional_nipt%3AZW1'
          ? Promise.resolve({ data: aPregnancy('conventional_nipt:ZW1', NOT_STATED) })
          : base(url, config),
      );
      renderPage();

      const line = await screen.findByTestId('pregnancy-statement');
      expect(line).toHaveTextContent(`Pregnancy ZW1. ${NOT_STATED.statement}`);
      expect(line.closest('.no-print')).toBeNull();
      const report = screen.getByText(/This report summarises/);
      expect(line.compareDocumentPosition(report) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

      // The other analysis is of no pregnancy.
      fireEvent.change(screen.getByRole('combobox', { name: /analysis/i }), { target: { value: 'short_read_wgs' } });
      await waitFor(() => expect(screen.queryByTestId('pregnancy-statement')).not.toBeInTheDocument());
    });

    it('opens on the latest version of the analysis it signs out, which names it', async () => {
      // Version 3 is the monogenic NIPT's, which the NIPT report signs out: the Report page opens
      // on the conventional NIPT's.
      serveAnalyses(
        ['conventional_nipt', 'monogenic_nipt'],
        [analysisEntry(3, 'monogenic_nipt'), analysisEntry(2, 'conventional_nipt')],
      );
      renderPage();

      expect(await screen.findByText('Clinical report — signed version 2 of the conventional NIPT')).toBeInTheDocument();
      expect(screen.getByText(/^Signed version 2 of the conventional NIPT — signed out by/)).toBeInTheDocument();
      expect(screen.getByText('This is the latest signed version of the conventional NIPT.')).toBeInTheDocument();
      // Each version names its analysis; version 2 is its analysis's latest.
      const versions = screen.getByRole('navigation', { name: 'Signed versions' });
      expect(versions).toHaveTextContent('version 3 (monogenic NIPT) · version 2 (conventional NIPT) (latest)');
    });

    it('signs out the conventional NIPT and shows where each analysis stands', async () => {
      const checked = serveAnalyses(
        ['conventional_nipt', 'monogenic_nipt'],
        [analysisEntry(3, 'monogenic_nipt'), analysisEntry(2, 'conventional_nipt')],
      );
      renderPage(undefined, '/families/F1/report?view=live');

      expect(await screen.findByText('This is the live report, not signed version 2 of the conventional NIPT.')).toBeInTheDocument();
      // The page shows every analysis's data; the record holds the conventional NIPT's alone, and
      // the page says so rather than that it matches the record.
      expect(
        await screen.findByText(
          /The conventional NIPT data on this page still match signed version 2, which holds the conventional NIPT data only: the other analyses’ data this page shows are not part of it\./,
        ),
      ).toBeInTheDocument();
      expect(screen.queryByText(/This page still matches signed version 2\./)).not.toBeInTheDocument();
      // The reported variants and their evidence drift are those of the analysis signed out: a
      // family with several analyses is never read across them.
      const asked = apiMock.get.mock.calls.map(([url]) => String(url));
      expect(asked.filter((url) => url.startsWith('/families/F1/small-variants?'))).not.toHaveLength(0);
      const reportReads = asked.filter(
        (path) => /^\/families\/F1\/(small|structural)-variants\?.*review_tag=/.test(path) || path.startsWith('/families/F1/classification-drift'),
      );
      expect(reportReads).toHaveLength(3);
      for (const url of reportReads) {
        expect(url).toContain('analysis=conventional_nipt');
      }
      const list = screen.getByRole('region', { name: 'Sign-out of each analysis' });
      expect(within(list).getByRole('heading', { name: 'Sign-out of each analysis' })).toBeInTheDocument();
      expect(list).toHaveTextContent('This family holds 2 analyses, each signed out on its own');
      const [conventional, monogenic] = within(list).getAllByRole('listitem');
      await waitFor(() => expect(monogenic).toHaveTextContent('⚠ Changed since sign-out: reported small variants.'));
      expect(monogenic).toHaveTextContent(
        'Monogenic NIPT: signed version 3 (report code 7KQM2X-3-4PHT), signed out by lab-signer on 2026-11-19 03:00 UTC. ' +
          'Outcome: Reportable finding.',
      );
      expect(monogenic).toHaveTextContent('It is signed out on the NIPT report.');
      // The NIPT report of that analysis (of a pregnancy's, that pregnancy's).
      expect(within(monogenic).getByRole('link', { name: 'NIPT report' })).toHaveAttribute(
        'href',
        '/families/F1/nipt/report?view=live&analysis=monogenic_nipt',
      );
      expect(conventional).toHaveTextContent('Conventional NIPT: signed version 2');
      expect(conventional).toHaveTextContent('The family’s data still match it.');
      // Each check names its analysis.
      expect(new Set(checked)).toEqual(new Set(['conventional_nipt', 'monogenic_nipt']));

      // No choice to make: the Report page signs out the conventional NIPT alone.
      expect(screen.queryByRole('combobox', { name: 'Analysis to sign out' })).not.toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: 'Amend sign-out of the conventional NIPT' }));
      await waitFor(() => expect(apiMock.post).toHaveBeenCalled());
      expect(apiMock.post.mock.calls[0][1]).toMatchObject({ analysis_type: 'conventional_nipt' });
    });

    it('signs out the germline analysis chosen', async () => {
      serveAnalyses(['long_read_wgs', 'short_read_wgs'], [analysisEntry(1, 'long_read_wgs')]);
      renderPage(undefined, '/families/F1/report?view=live');

      const choice = await screen.findByRole('combobox', { name: 'Analysis to sign out' });
      expect(within(choice).getAllByRole('option').map((option) => option.textContent)).toEqual([
        'long-read WGS',
        'short-read WGS',
      ]);
      expect(screen.getByRole('button', { name: 'Amend sign-out of the long-read WGS' })).toBeInTheDocument();
      const list = screen.getByRole('region', { name: 'Sign-out of each analysis' });
      expect(list).toHaveTextContent('Short-read WGS: not signed out.');
      fireEvent.change(choice, { target: { value: 'short_read_wgs' } });
      // The short-read WGS was never signed out: the live report is a draft of it.
      fireEvent.click(await screen.findByRole('button', { name: 'Sign out the short-read WGS' }));
      await waitFor(() => expect(apiMock.post).toHaveBeenCalled());
      expect(apiMock.post.mock.calls[0][1]).toMatchObject({ analysis_type: 'short_read_wgs' });
    });

    it('opens on the analysis the sign-out queue links, with its own hand-over', async () => {
      const submission = {
        analysis_type: 'short_read_wgs',
        submitted_by: 'analyst',
        submitted_at: '2026-12-22T09:00:00Z',
        concerns: [],
        changed_at: null,
        returned_by: null,
        returned_at: null,
        return_reason: null,
      };
      serveAnalyses(['long_read_wgs', 'short_read_wgs'], []);
      const base = apiMock.get.getMockImplementation()!;
      apiMock.get.mockImplementation((url: string, config?: unknown) =>
        url === '/families/F1/report/sign-outs'
          ? Promise.resolve({ data: { ...NOTHING_SIGNED_OUT, submissions: [submission] } })
          : base(url, config),
      );
      renderPage(undefined, '/families/F1/report?view=live&analysis=short_read_wgs');

      expect(await screen.findByRole('button', { name: 'Sign out the short-read WGS' })).toBeInTheDocument();
      expect(screen.getByRole('region', { name: 'Sign-out hand-over' })).toHaveTextContent('Waiting for sign-out.');
      fireEvent.change(screen.getByRole('combobox', { name: 'Analysis to sign out' }), { target: { value: 'long_read_wgs' } });
      expect(await screen.findByRole('button', { name: 'Sign out the long-read WGS' })).toBeInTheDocument();
      expect(screen.getByRole('region', { name: 'Sign-out hand-over' })).not.toHaveTextContent('Waiting for sign-out.');
    });

    // The answer of a sign-out is shown for the analysis chosen: no other can be chosen until it came.
    it('keeps the analysis chosen while its sign-out is under way', async () => {
      serveAnalyses(['long_read_wgs', 'short_read_wgs'], [analysisEntry(1, 'long_read_wgs')]);
      let fail: (reason: unknown) => void = () => undefined;
      apiMock.post.mockImplementation(() => new Promise((_resolve, reject) => (fail = reject)));
      renderPage(undefined, '/families/F1/report?view=live');

      const choice = await screen.findByRole('combobox', { name: 'Analysis to sign out' });
      expect(choice).toBeEnabled();
      fireEvent.click(screen.getByRole('button', { name: 'Amend sign-out of the long-read WGS' }));
      await waitFor(() => expect(apiMock.post).toHaveBeenCalled());
      expect(choice).toBeDisabled();

      // A sign-out that failed says so for the analysis it was of, which can then be changed.
      await act(async () => fail(new Error('the request failed')));
      await waitFor(() => expect(choice).toBeEnabled());
    });

    // Each analysis's own annotation and pipeline versions: the live page shows every analysis's
    // data, each built with its own.
    it('names the versions of each analysis in the live report footer', async () => {
      serveAnalyses(['long_read_wgs', 'short_read_wgs'], [analysisEntry(1, 'short_read_wgs')]);
      const base = apiMock.get.getMockImplementation()!;
      const module = (key: string, label: string, version: string) => ({
        key,
        label,
        version,
        detail: null,
        layer: 'pipeline',
        by_modality: null,
      });
      apiMock.get.mockImplementation((url: string, config?: unknown) =>
        url === '/families/F1/annotation-manifest'
          ? Promise.resolve({
              data: {
                family_id: 'F1',
                assembly: 'GRCh38',
                analyses: [
                  { analysis_type: 'long_read_wgs', source: 'manifest', recorded_at: null, recorded_by: null, modules: [module('vep', 'VEP', '112')] },
                  { analysis_type: 'short_read_wgs', source: 'vcf_header', recorded_at: null, recorded_by: null, modules: [module('vep', 'VEP', '110')] },
                ],
              },
            })
          : base(url, config),
      );
      renderPage(undefined, '/families/F1/report?view=live');

      const longRead = await screen.findByText('Modules & versions (long-read WGS):');
      expect(longRead.parentElement).toHaveTextContent('VEP 112');
      expect(longRead.parentElement).not.toHaveTextContent('VEP 110');
      const shortRead = screen.getByText('Modules & versions (short-read WGS):');
      expect(shortRead.parentElement).toHaveTextContent('VEP 110');
    });

    // A family of one analysis whose latest record is another's (a second analysis's import was
    // undone): the page reads its own analysis's latest, as the check compares it, never "unverified".
    it('reads the record of the family’s only analysis, not the latest of another', async () => {
      const own = analysisEntry(2, 'short_read_wgs');
      const other = analysisEntry(3, 'long_read_wgs');
      mockSignedCase({ versions: [other, own] });
      const base = apiMock.get.getMockImplementation()!;
      apiMock.get.mockImplementation((url: string, config?: unknown) => {
        if (url === '/families/F1') {
          return (base(url, config) as Promise<{ data: Record<string, unknown> }>).then((response) => ({
            data: { ...response.data, metadata: { analyses: ['short_read_wgs'] } },
          }));
        }
        // Named no analysis, the check is of the family's only one.
        if (url === '/families/F1/report/sign-out-check') {
          return checkResult({ analysis_type: 'short_read_wgs', version: 2, matches: true });
        }
        return base(url, config);
      });
      renderPage(undefined, '/families/F1/report?view=live');

      expect(await screen.findByText('This is the live report, not signed version 2.')).toBeInTheDocument();
      expect(await screen.findByText(/This page still matches signed version 2\./)).toBeInTheDocument();
      expect(screen.queryByText(/could not be checked against signed version/)).not.toBeInTheDocument();
    });

    it('opens a family of one analysis on that analysis’s latest signed version', async () => {
      mockSignedCase({ versions: [analysisEntry(3, 'long_read_wgs'), analysisEntry(2, 'short_read_wgs')] });
      const base = apiMock.get.getMockImplementation()!;
      apiMock.get.mockImplementation((url: string, config?: unknown) =>
        url === '/families/F1'
          ? (base(url, config) as Promise<{ data: Record<string, unknown> }>).then((response) => ({
              data: { ...response.data, metadata: { analyses: ['short_read_wgs'] } },
            }))
          : base(url, config),
      );
      renderPage();

      expect(await screen.findByText(/^Signed version 2 of the short-read WGS — signed out by/)).toBeInTheDocument();
    });

    it('says a record holds no repeat calls of its analysis when its analysis holds none', async () => {
      // The long-read WGS holds the family's repeat calls and Paraphase results: the short-read
      // WGS's record holds both sections without a call, worded of its analysis, not the family.
      serveAnalyses(['long_read_wgs', 'short_read_wgs'], [analysisEntry(1, 'short_read_wgs')]);
      const withoutCalls = {
        ...SIGNED_SNAPSHOT,
        analysis_type: 'short_read_wgs',
        repeat_expansions: {
          catalogue: { loci: 2, sources: ['STRchive'], digest: 'a'.repeat(64) },
          count_unit_margin: 3,
          loci: [],
          unanswered: null,
        },
        paraphase: { catalogue: { regions: 1, digest: 'b'.repeat(64) }, genes: [], unanswered: null },
      };
      mockSignedCase({ versions: [analysisEntry(1, 'short_read_wgs')], snapshot: withoutCalls });
      renderPage(undefined, '/families/F1/report?version=1');

      expect(await screen.findByText(/^Signed version 1 of the short-read WGS — signed out by/)).toBeInTheDocument();
      const repeats = screen.getByRole('heading', { name: 'Repeat expansions' }).closest('section') as HTMLElement;
      expect(repeats).toHaveTextContent('The short-read WGS had no repeat-expansion calls.');
      expect(repeats).not.toHaveTextContent('The family’s samples');
      const paraphase = screen.getByRole('heading', { name: 'Paraphase' }).closest('section') as HTMLElement;
      expect(paraphase).toHaveTextContent('The short-read WGS had no Paraphase results.');
    });
  });

  describe('when the family’s package folder changed after its import', () => {
    const CHANGE: SnapshotPackageSourceChange = {
      analysis_type: 'unspecified',
      delivery_id: 'd1',
      folder: 'F1',
      imported_fingerprint: 'a'.repeat(64),
      kind: 'changed',
      fingerprint: 'b'.repeat(64),
      listed: true,
      added: [],
      removed: [],
      changed: ['alignments/PROBAND.cram'],
      added_count: 0,
      removed_count: 0,
      changed_count: 1,
      detected_at: '2026-11-11T10:00:00+00:00',
      found_at_sign_out: false,
      archived: null,
      refused: null,
    };
    const ARCHIVED: SnapshotPackageSourceChange = {
      ...CHANGE,
      kind: 'gone',
      fingerprint: null,
      listed: false,
      changed: [],
      added_count: null,
      removed_count: null,
      changed_count: null,
      archived: {
        archived_at: '2026-11-11T11:00:00+00:00',
        archived_by: 'superuser',
        reason: 'The run folder was archived to tape.',
      },
    };
    const SOURCE_FINGERPRINT = 'd'.repeat(64);
    const SOURCE_409 = {
      response: {
        status: 409,
        data: {
          detail: {
            gate: 'package_source_change',
            message:
              "The package folder this family's data was imported from (F1) has changed since its import: 1 changed in size or time. CoGA serves the family's read files (IGV), signal tracks and QC report from that folder, so they may no longer be the ones imported and analysed. Import the folder's new delivery with overwrite (an update skips the datasets the family holds, so this warning stays), or refuse it with a reason, or acknowledge with a reason to sign out anyway.",
            package_source_changes: [CHANGE],
            concerns_fingerprint: SOURCE_FINGERPRINT,
            concerns_changed: false,
          },
        },
      },
    };
    const REASON = 'The CRAM was re-aligned from the same reads; no reported variant rests on it.';

    function mockChangedFamily(change: Record<string, unknown> = { ...CHANGE }) {
      mockUnsignedFamily();
      const base = apiMock.get.getMockImplementation()!;
      apiMock.get.mockImplementation((url: string, config?: unknown) =>
        url === '/families/F1'
          ? Promise.resolve({
              data: {
                family_id: 'F1',
                requests: [], requested_panels: [],
                members: [],
                projects: [],
                can_sign_out: true,
                metadata: {},
                package_source_changes: [change],
              },
            })
          : base(url, config),
      );
    }

    it('warns on the report while the folder differs from what was imported', async () => {
      mockChangedFamily();
      renderPage();

      const banner = (await screen.findByText(/Package folder changed after import\./)).closest('[role="alert"]');
      expect(banner).toHaveTextContent('has changed: 1 changed in size or time since its import');
      expect(banner).toHaveTextContent('alignments/PROBAND.cram');
      // In the header card, which prints with the report.
      expect(banner?.closest('.report-header')).not.toBeNull();
    });

    it('requires a reason to sign out, and posts the acknowledgement with the change it was shown', async () => {
      mockChangedFamily();
      const posts: Array<Record<string, unknown>> = [];
      apiMock.post.mockImplementation((_url: string, body: Record<string, unknown>) => {
        posts.push(body);
        return posts.length === 1 ? Promise.reject(SOURCE_409) : Promise.resolve({ data: { version: 1 } });
      });
      renderPage();

      fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));
      const dialog = await screen.findByRole('dialog', {
        name: /Changed package folder: acknowledgement required/i,
      });
      expect(within(dialog).getByText(/has changed since its import: 1 changed in size or time/)).toBeInTheDocument();
      expect(within(dialog).getByText('alignments/PROBAND.cram')).toBeInTheDocument();

      const confirm = within(dialog).getByRole('button', { name: /Sign out anyway/ });
      expect(confirm).toBeDisabled();
      fireEvent.change(within(dialog).getByLabelText(/despite the changed package folder/), {
        target: { value: `  ${REASON}  ` },
      });
      fireEvent.click(confirm);

      await waitFor(() => expect(posts).toHaveLength(2));
      expect(posts[0]).toMatchObject({ acknowledge_package_source_change: false });
      expect(posts[1]).toMatchObject({
        acknowledge_package_source_change: true,
        package_source_change_acknowledgement_reason: REASON,
        package_source_change_concerns_fingerprint: SOURCE_FINGERPRINT,
      });
    });

    it('renders the change and its acknowledgement in the signed version', async () => {
      mockSignedCase({
        snapshot: {
          ...SIGNED_SNAPSHOT,
          package_source_changes: [CHANGE],
          acknowledged_package_source_change: true,
          package_source_change_acknowledgement_reason: REASON,
        },
      });
      renderPage();

      await signedRecordCard();
      const checks = screen.getByRole('heading', { name: 'Checks at sign-out' }).closest('section')!;
      expect(checks).toHaveTextContent(
        'The package folder the family’s data came from (F1) had changed: 1 changed in size or time since its import (fingerprint bbbbbbbbbbbb, imported as aaaaaaaaaaaa). Found 2026-11-11 10:00 UTC.',
      );
      expect(checks).toHaveTextContent('Changed in size or time: alignments/PROBAND.cram');
      expect(checks).toHaveTextContent(REASON);
    });

    it('says on the report that an archived folder’s source files are no longer available, without a warning', async () => {
      mockChangedFamily({ ...ARCHIVED });
      renderPage();

      const notice = (await screen.findByText(/Source files archived\./)).closest('[role="status"]');
      expect(notice).toHaveTextContent('was confirmed as archived by superuser on 2026-11-11 11:00 UTC.');
      expect(notice).toHaveTextContent('Reason: The run folder was archived to tape.');
      expect(screen.queryByText(/Package folder changed after import\./)).toBeNull();
    });

    it('renders an archived folder in the signed version, with no acknowledgement needed', async () => {
      mockSignedCase({
        snapshot: {
          ...SIGNED_SNAPSHOT,
          package_source_changes: [ARCHIVED],
          acknowledged_package_source_change: false,
          package_source_change_acknowledgement_reason: null,
        },
      });
      renderPage();

      await signedRecordCard();
      const checks = screen.getByRole('heading', { name: 'Checks at sign-out' }).closest('section')!;
      expect(checks).toHaveTextContent(
        'The package folder the family’s data came from (F1) was gone since its import, and had been confirmed as archived by superuser on 2026-11-11 11:00 UTC. Its source files (the read files IGV shows, the signal tracks and the QC report) were archived and no longer available; no acknowledgement was needed.',
      );
      expect(checks).toHaveTextContent('Reason: The run folder was archived to tape.');
    });

    it('renders a refused folder state in the signed version, with no acknowledgement needed', async () => {
      mockSignedCase({
        snapshot: {
          ...SIGNED_SNAPSHOT,
          package_source_changes: [
            {
              ...CHANGE,
              detected_at: null,
              found_at_sign_out: true,
              refused: {
                delivery_id: 'd2',
                refused_at: '2026-12-24T10:00:00+00:00',
                refused_by: 'superuser',
                reason: 'The CRAM was copied again from the same run.',
              },
            },
          ],
          acknowledged_package_source_change: false,
          package_source_change_acknowledgement_reason: null,
        },
      });
      renderPage();

      await signedRecordCard();
      const checks = screen.getByRole('heading', { name: 'Checks at sign-out' }).closest('section')!;
      expect(checks).toHaveTextContent('had changed: 1 changed in size or time since its import');
      expect(checks).toHaveTextContent(
        'This state of the folder had been refused as a delivery by superuser on 2026-12-24 10:00 UTC; no acknowledgement was needed.',
      );
      expect(checks).toHaveTextContent('Reason: The CRAM was copied again from the same run.');
      expect(checks).toHaveTextContent('Changed in size or time: alignments/PROBAND.cram');
      expect(checks).not.toHaveTextContent('No acknowledgement is recorded.');
    });

    it('says in the signed version when the sign-out’s own check found the change', async () => {
      mockSignedCase({
        snapshot: {
          ...SIGNED_SNAPSHOT,
          package_source_changes: [{ ...CHANGE, detected_at: null, found_at_sign_out: true }],
          acknowledged_package_source_change: true,
          package_source_change_acknowledgement_reason: REASON,
        },
      });
      renderPage();

      await signedRecordCard();
      const checks = screen.getByRole('heading', { name: 'Checks at sign-out' }).closest('section')!;
      expect(checks).toHaveTextContent('Found by the sign-out’s own check of the folder.');
    });
  });

  // A family-package import that partly failed leaves the family flagged import_incomplete.
  // The report warns while it is set, and sign-out needs it acknowledged with a reason, as
  // a Sample-QC concern does.
  describe('when the family’s import is incomplete', () => {
    const IMPORT_JOB_ID = '3f6c1a2e-8b4d-4e5f-9a7b-1c2d3e4f5a6b';
    // As the sign-out freezes it, in its refusal and in the signed record.
    const IMPORT_FLAG = {
      at: '2026-09-12T10:14:00+00:00',
      failed_datasets: ['snv', 'sv'],
      imported_datasets: ['coverage'],
      job_id: IMPORT_JOB_ID,
      failed_jobs: { snv: IMPORT_JOB_ID, sv: IMPORT_JOB_ID },
      // The package named no analysis.
      failed_analysis_types: { snv: ['unspecified'], sv: ['unspecified'] },
    };
    // As the import writes it in the family's metadata: each failure with its scope too.
    const STORED_IMPORT_FLAG = {
      ...IMPORT_FLAG,
      failed_scopes: {
        snv: [
          {
            scope: { source: 'auto', samples: null },
            job_id: IMPORT_JOB_ID,
            analysis_type: 'unspecified',
            at: IMPORT_FLAG.at,
            imported_datasets: ['coverage'],
          },
        ],
        sv: [
          {
            scope: { source: null, samples: null },
            job_id: IMPORT_JOB_ID,
            analysis_type: 'unspecified',
            at: IMPORT_FLAG.at,
            imported_datasets: ['coverage'],
          },
        ],
      },
    };
    const IMPORT_FINGERPRINT = 'e'.repeat(64);
    const IMPORT_409 = {
      response: {
        status: 409,
        data: {
          detail: {
            gate: 'import_incomplete',
            message:
              "This family's data is incomplete: the package import (2026-09-12T10:14:00+00:00) failed for snv, sv (coverage did import). Re-run the import to complete it, or acknowledge with a reason to sign out anyway.",
            import_incomplete: IMPORT_FLAG,
            concerns_fingerprint: IMPORT_FINGERPRINT,
            concerns_changed: false,
          },
        },
      },
    };
    const REASON = 'SV calls are not part of this referral; SNV re-import booked.';

    function mockIncompleteFamily() {
      mockUnsignedFamily();
      const base = apiMock.get.getMockImplementation()!;
      apiMock.get.mockImplementation((url: string, config?: unknown) =>
        url === '/families/F1'
          ? Promise.resolve({
              data: {
                family_id: 'F1',
                requests: [], requested_panels: [],
                members: [],
                projects: [],
                can_sign_out: true,
                metadata: { import_incomplete: STORED_IMPORT_FLAG },
              },
            })
          : base(url, config),
      );
    }

    it('warns on the report while the flag is set, naming what failed', async () => {
      mockIncompleteFamily();
      renderPage();

      const banner = (await screen.findByText(/Import incomplete\./)).closest('[role="alert"]');
      expect(banner).toHaveTextContent(/failed for snv and sv; coverage did import/);
      // In the header card, which prints with the report.
      expect(banner?.closest('.report-header')).not.toBeNull();
      expect(banner?.closest('.no-print')).toBeNull();
    });

    it('requires a reason to sign out, and posts the acknowledgement', async () => {
      mockIncompleteFamily();
      const posts: Array<Record<string, unknown>> = [];
      apiMock.post.mockImplementation((_url: string, body: Record<string, unknown>) => {
        posts.push(body);
        return posts.length === 1
          ? Promise.reject(IMPORT_409)
          : Promise.resolve({ data: { version: 1 } });
      });
      renderPage();

      fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));
      const dialog = await screen.findByRole('dialog', {
        name: /Incomplete import acknowledgement required/i,
      });
      // The server's message verbatim, and what failed and what did import.
      expect(within(dialog).getByText(/failed for snv, sv \(coverage did import\)/)).toBeInTheDocument();
      expect(within(dialog).getByText('Failed to import: snv, sv')).toBeInTheDocument();
      expect(within(dialog).getByText('Imported: coverage')).toBeInTheDocument();
      // The job whose record holds each dataset's error.
      expect(within(dialog).getByText(`Import job: ${IMPORT_JOB_ID}`)).toBeInTheDocument();

      const confirm = within(dialog).getByRole('button', { name: /Sign out anyway/ });
      expect(confirm).toBeDisabled();
      fireEvent.change(within(dialog).getByLabelText(/despite the incomplete import/), {
        target: { value: `  ${REASON}  ` },
      });
      expect(confirm).toBeEnabled();
      fireEvent.click(confirm);

      await waitFor(() => expect(posts).toHaveLength(2));
      expect(posts[0]).toMatchObject({ acknowledge_import_incomplete: false });
      expect(posts[1]).toMatchObject({
        acknowledge_import_incomplete: true,
        import_incomplete_acknowledgement_reason: REASON,
        import_incomplete_concerns_fingerprint: IMPORT_FINGERPRINT,
      });
      await waitFor(() =>
        expect(
          screen.queryByRole('dialog', { name: /Incomplete import acknowledgement required/i }),
        ).not.toBeInTheDocument(),
      );
    });

    it('carries the drift and QC reasons through to the incomplete-import override', async () => {
      mockIncompleteFamily();
      const posts: Array<Record<string, unknown>> = [];
      apiMock.post.mockImplementation((_url: string, body: Record<string, unknown>) => {
        posts.push(body);
        if (posts.length === 1) return Promise.reject(DRIFT_409);
        if (posts.length === 2) return Promise.reject(QC_409);
        if (posts.length === 3) return Promise.reject(IMPORT_409);
        return Promise.resolve({ data: { version: 1 } });
      });
      renderPage();

      fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));
      fireEvent.change(await screen.findByLabelText(/despite the evidence drift/), {
        target: { value: 'drift reviewed' },
      });
      fireEvent.click(screen.getByRole('button', { name: /Sign out anyway/ }));
      fireEvent.change(await screen.findByLabelText(/despite the QC concern/), {
        target: { value: 'identity confirmed' },
      });
      fireEvent.click(screen.getByRole('button', { name: /Sign out anyway/ }));
      fireEvent.change(await screen.findByLabelText(/despite the incomplete import/), {
        target: { value: REASON },
      });
      fireEvent.click(screen.getByRole('button', { name: /Sign out anyway/ }));

      await waitFor(() => expect(posts).toHaveLength(4));
      expect(posts[3]).toMatchObject({
        acknowledge_drift: true,
        drift_acknowledgement_reason: 'drift reviewed',
        drift_concerns_fingerprint: DRIFT_FINGERPRINT,
        acknowledge_qc: true,
        qc_acknowledgement_reason: 'identity confirmed',
        qc_concerns_fingerprint: QC_FINGERPRINT,
        acknowledge_import_incomplete: true,
        import_incomplete_acknowledgement_reason: REASON,
        import_incomplete_concerns_fingerprint: IMPORT_FINGERPRINT,
      });
    });

    it('lists the failed datasets as they are now when another failed after the dialog listed them', async () => {
      mockIncompleteFamily();
      const changedFingerprint = 'f'.repeat(64);
      const changed409 = {
        response: {
          status: 409,
          data: {
            detail: {
              ...IMPORT_409.response.data.detail,
              message:
                "This family's data is incomplete: the package import (2026-09-12T11:02:00+00:00) failed for coverage, snv, sv. Re-run the import to complete it, or acknowledge with a reason to sign out anyway.",
              import_incomplete: {
                ...IMPORT_FLAG,
                failed_datasets: ['coverage', 'snv', 'sv'],
                imported_datasets: [],
                failed_jobs: { coverage: IMPORT_JOB_ID, snv: IMPORT_JOB_ID, sv: IMPORT_JOB_ID },
                failed_analysis_types: { coverage: ['unspecified'], snv: ['unspecified'], sv: ['unspecified'] },
              },
              concerns_fingerprint: changedFingerprint,
              concerns_changed: true,
            },
          },
        },
      };
      const posts: Array<Record<string, unknown>> = [];
      apiMock.post.mockImplementation((_url: string, body: Record<string, unknown>) => {
        posts.push(body);
        if (posts.length === 1) return Promise.reject(IMPORT_409);
        if (posts.length === 2) return Promise.reject(changed409);
        return Promise.resolve({ data: { version: 1 } });
      });
      renderPage();

      fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));
      const dialog = await screen.findByRole('dialog', { name: /Incomplete import acknowledgement required/i });
      fireEvent.change(within(dialog).getByLabelText(/despite the incomplete import/), { target: { value: REASON } });
      fireEvent.click(within(dialog).getByRole('button', { name: /Sign out anyway/ }));

      expect(await within(dialog).findByRole('alert')).toHaveTextContent(/Nothing was signed out/);
      expect(within(dialog).getByText('Failed to import: coverage, snv, sv')).toBeInTheDocument();
      expect(within(dialog).getByLabelText(/despite the incomplete import/)).toHaveValue('');
      fireEvent.change(within(dialog).getByLabelText(/despite the incomplete import/), { target: { value: REASON } });
      fireEvent.click(within(dialog).getByRole('button', { name: /Sign out anyway/ }));
      await waitFor(() => expect(posts).toHaveLength(3));
      expect(posts[1]).toMatchObject({ import_incomplete_concerns_fingerprint: IMPORT_FINGERPRINT });
      expect(posts[2]).toMatchObject({
        acknowledge_import_incomplete: true,
        import_incomplete_concerns_fingerprint: changedFingerprint,
      });
    });

    it.each(['Cancel', 'Escape'])('does not sign out when the override is closed with %s', async (close) => {
      mockIncompleteFamily();
      const posts: Array<Record<string, unknown>> = [];
      apiMock.post.mockImplementation((_url: string, body: Record<string, unknown>) => {
        posts.push(body);
        return Promise.reject(IMPORT_409);
      });
      renderPage();

      fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));
      const dialog = await screen.findByRole('dialog', {
        name: /Incomplete import acknowledgement required/i,
      });
      if (close === 'Cancel') fireEvent.click(within(dialog).getByRole('button', { name: /Cancel/ }));
      else fireEvent.keyDown(document, { key: 'Escape' });

      await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
      expect(posts).toHaveLength(1);
    });


    it('shows the frozen incomplete-import override on the signed record', async () => {
      const entry = {
        ...SIGNED_ENTRY,
        import_incomplete_failed_datasets: ['snv', 'sv'],
        import_incomplete_job_id: IMPORT_JOB_ID,
        import_incomplete_acknowledged: true,
        import_incomplete_acknowledgement_reason: REASON,
      };
      mockSignedCase({
        versions: [entry],
        snapshot: {
          ...SIGNED_SNAPSHOT,
          import_incomplete: IMPORT_FLAG,
          acknowledged_import_incomplete: true,
          import_incomplete_acknowledgement_reason: REASON,
        },
      });
      renderPage();

      const card = await signedRecordCard();
      expect(within(card).getByText('Incomplete import').closest('p')).toHaveTextContent(
        `Incomplete import snv and sv not imported (import job ${IMPORT_JOB_ID}) — override acknowledged: ${REASON}`,
      );
      const checks = screen.getByRole('heading', { name: 'Checks at sign-out' }).closest('section')!;
      expect(checks).toHaveTextContent(
        `The family’s data was incomplete: snv and sv failed to import; coverage did import (import of 2026-09-12 10:14 UTC). Import job ${IMPORT_JOB_ID}. Signed out over it, with the reason: ${REASON}`,
      );
    });

    it('names a change in import completeness since sign-out', async () => {
      mockSignedCase({ check: () => checkResult({ matches: false, changed_sections: ['import_incomplete'] }) });
      renderPage(undefined, '/families/F1/report?view=live');

      expect(await screen.findByText(/Changed since sign-out/)).toBeInTheDocument();
      expect(screen.getByText(/import completeness\. This page shows the current state/)).toBeInTheDocument();
    });

    // An import whose process stopped part-way left no flag: only its entry in
    // `import_unfinished`, which gates the same way.
    const STOPPED_JOB_ID = '7a1d2c3b-4e5f-4a6b-8c7d-9e0f1a2b3c4d';
    const UNFINISHED = {
      [STOPPED_JOB_ID]: {
        job_id: STOPPED_JOB_ID,
        at: '2026-10-02T09:12:00+00:00',
        analysis_type: 'unspecified',
        datasets: ['apcad', 'haplotypes', 'qdnaseq'],
        finished_datasets: ['apcad', 'qdnaseq'],
        whole_family: false,
      },
    };

    it('lists an import that stopped part-way, and posts the acknowledgement', async () => {
      mockUnsignedFamily();
      const stopped409 = {
        response: {
          status: 409,
          data: {
            detail: {
              gate: 'import_incomplete',
              message:
                "This family's data is incomplete: an import (2026-10-02T09:12:00+00:00) stopped before it finished, so haplotypes may be partly written or missing (apcad, qdnaseq had finished).",
              import_incomplete: null,
              import_unfinished: {
                ...UNFINISHED,
                // Stopped after its last dataset had finished.
                'job-2': {
                  job_id: 'job-2',
                  at: '2026-10-02T11:00:00+00:00',
                  analysis_type: 'unspecified',
                  datasets: ['snv'],
                  finished_datasets: ['snv'],
                },
              },
            },
          },
        },
      };
      const posts: Array<Record<string, unknown>> = [];
      apiMock.post.mockImplementation((_url: string, body: Record<string, unknown>) => {
        posts.push(body);
        return posts.length === 1 ? Promise.reject(stopped409) : Promise.resolve({ data: { version: 1 } });
      });
      renderPage();

      fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));
      const dialog = await screen.findByRole('dialog', {
        name: /Incomplete import acknowledgement required/i,
      });
      expect(within(dialog).getByText(/stopped before it finished/)).toBeInTheDocument();
      expect(
        within(dialog).getByText(
          `Not finished (import job ${STOPPED_JOB_ID}): haplotypes may be partly written or missing`,
        ),
      ).toBeInTheDocument();
      expect(
        within(dialog).getByText('Not finished (import job job-2): it had finished each of its datasets'),
      ).toBeInTheDocument();
      expect(within(dialog).queryByText(/Failed to import/)).not.toBeInTheDocument();

      fireEvent.change(within(dialog).getByLabelText(/despite the incomplete import/), {
        target: { value: REASON },
      });
      fireEvent.click(within(dialog).getByRole('button', { name: /Sign out anyway/ }));

      await waitFor(() => expect(posts).toHaveLength(2));
      expect(posts[1]).toMatchObject({
        acknowledge_import_incomplete: true,
        import_incomplete_acknowledgement_reason: REASON,
      });
    });

    it('names each failed dataset’s job in the dialog and on the signed record', async () => {
      // A later failure kept an earlier one: sv's error is in another job's record.
      const flag = { ...IMPORT_FLAG, failed_jobs: { snv: IMPORT_JOB_ID, sv: 'job-earlier' } };
      mockUnsignedFamily();
      apiMock.post.mockImplementation(() =>
        Promise.reject({
          response: {
            status: 409,
            data: { detail: { gate: 'import_incomplete', message: 'incomplete', import_incomplete: flag } },
          },
        }),
      );
      renderPage();

      fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));
      const dialog = await screen.findByRole('dialog', {
        name: /Incomplete import acknowledgement required/i,
      });
      expect(within(dialog).getByText(`Import job ${IMPORT_JOB_ID}: snv`)).toBeInTheDocument();
      expect(within(dialog).getByText('Import job job-earlier: sv')).toBeInTheDocument();
    });

    it('names each failed dataset’s job on the signed record', async () => {
      mockSignedCase({
        versions: [{ ...SIGNED_ENTRY, import_incomplete_acknowledged: true, import_incomplete_acknowledgement_reason: REASON }],
        snapshot: {
          ...SIGNED_SNAPSHOT,
          import_incomplete: { ...IMPORT_FLAG, failed_jobs: { snv: IMPORT_JOB_ID, sv: 'job-earlier' } },
          acknowledged_import_incomplete: true,
          import_incomplete_acknowledgement_reason: REASON,
        },
      });
      renderPage();

      await signedRecordCard();
      const checks = screen.getByRole('heading', { name: 'Checks at sign-out' }).closest('section')!;
      expect(checks).toHaveTextContent(`Import jobs: snv in ${IMPORT_JOB_ID}; sv in job-earlier.`);
    });

    it('names a failure no job records apart from the job of another, in the dialog and on the signed record', async () => {
      // An upload of sv failed (no job), then the import failed for snv: sv is never named
      // under the import's job, whose record holds no error of it.
      const flag = { ...IMPORT_FLAG, failed_jobs: { snv: IMPORT_JOB_ID, sv: null } };
      mockUnsignedFamily();
      apiMock.post.mockImplementation(() =>
        Promise.reject({
          response: {
            status: 409,
            data: { detail: { gate: 'import_incomplete', message: 'incomplete', import_incomplete: flag } },
          },
        }),
      );
      const { unmount } = renderPage();

      fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));
      const dialog = await screen.findByRole('dialog', {
        name: /Incomplete import acknowledgement required/i,
      });
      expect(within(dialog).getByText(`Import job ${IMPORT_JOB_ID}: snv`)).toBeInTheDocument();
      expect(within(dialog).getByText('No import job: sv')).toBeInTheDocument();
      expect(within(dialog).queryByText(`Import job: ${IMPORT_JOB_ID}`)).not.toBeInTheDocument();
      unmount();

      mockSignedCase({
        versions: [{ ...SIGNED_ENTRY, import_incomplete_acknowledged: true, import_incomplete_acknowledgement_reason: REASON }],
        snapshot: {
          ...SIGNED_SNAPSHOT,
          import_incomplete: flag,
          acknowledged_import_incomplete: true,
          import_incomplete_acknowledgement_reason: REASON,
        },
      });
      renderPage();

      await signedRecordCard();
      const checks = screen.getByRole('heading', { name: 'Checks at sign-out' }).closest('section')!;
      expect(checks).toHaveTextContent(
        `Import jobs: snv in ${IMPORT_JOB_ID}. No import job records the error of sv, which failed in a single-file upload or in an import run outside a job.`,
      );
    });

    it('names a restore that did not finish as one, in the dialog and on the signed record', async () => {
      // The refusal and the record freeze its entry with whole_family: it is named as a
      // restore, never as an import that had not finished, as one that stopped part-way.
      const restore = {
        job_id: 'job-r',
        at: '2026-10-13T09:00:00+00:00',
        analysis_type: 'long_read_wgs',
        datasets: ['coverage', 'snv'],
        finished_datasets: [],
        whole_family: true,
      };
      mockUnsignedFamily();
      apiMock.post.mockImplementation(() =>
        Promise.reject({
          response: {
            status: 409,
            data: {
              detail: {
                gate: 'import_incomplete',
                message: 'incomplete',
                import_incomplete: null,
                import_unfinished: { 'job-r': restore },
              },
            },
          },
        }),
      );
      const { unmount } = renderPage();

      fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));
      const dialog = await screen.findByRole('dialog', {
        name: /Incomplete import acknowledgement required/i,
      });
      expect(
        within(dialog).getByText(
          'Restore not finished (import job job-r, long-read WGS): coverage, snv may be partly written or missing, whichever import or upload wrote them',
        ),
      ).toBeInTheDocument();
      unmount();

      mockSignedCase({
        versions: [{ ...SIGNED_ENTRY, import_incomplete_acknowledged: true, import_incomplete_acknowledgement_reason: REASON }],
        snapshot: {
          ...SIGNED_SNAPSHOT,
          import_unfinished: { 'job-r': restore },
          acknowledged_import_incomplete: true,
          import_incomplete_acknowledgement_reason: REASON,
        },
      });
      renderPage();

      await signedRecordCard();
      const checks = screen.getByRole('heading', { name: 'Checks at sign-out' }).closest('section')!;
      expect(checks).toHaveTextContent(
        /An import of the long-read WGS data \(begun [^)]*\), import job job-r, had failed, and putting the family’s data back had not finished: coverage and snv may have been partly written or missing, whichever import or upload wrote them\./,
      );
      expect(checks).not.toHaveTextContent(/had begun writing the family’s data/);
    });

    it('shows on the signed record an import that had not finished', async () => {
      mockSignedCase({
        versions: [{ ...SIGNED_ENTRY, import_incomplete_acknowledged: true, import_incomplete_acknowledgement_reason: REASON }],
        snapshot: {
          ...SIGNED_SNAPSHOT,
          import_unfinished: UNFINISHED,
          acknowledged_import_incomplete: true,
          import_incomplete_acknowledgement_reason: REASON,
        },
      });
      renderPage();

      await signedRecordCard();
      const checks = screen.getByRole('heading', { name: 'Checks at sign-out' }).closest('section')!;
      expect(checks).toHaveTextContent(
        `An import (begun 2026-10-02 09:12 UTC), import job ${STOPPED_JOB_ID}, had begun writing the family’s data and had not finished: haplotypes may have been partly written or missing (apcad and qdnaseq had finished). Signed out over it, with the reason: ${REASON}`,
      );
      expect(checks).not.toHaveTextContent('imported completely');
    });

    // A single-file upload, and a deletion of the family's data, mark the
    // family before their first ClickHouse write: entries of their own in
    // `import_unfinished`, with no job, named by their key.
    const UPLOAD_KEY = 'upload-0a1b2c3d4e5f60718293a4b5c6d7e8f9';
    const DELETION_KEY = 'deletion-9f8e7d6c5b4a39281706f5e4d3c2b1a0';
    const WRITE_MARKS = {
      [UPLOAD_KEY]: {
        job_id: null,
        at: '2026-10-14T08:30:00+00:00',
        analysis_type: null,
        datasets: ['sv_sniffles'],
        finished_datasets: [],
        whole_family: false,
      },
      [DELETION_KEY]: {
        job_id: null,
        at: '2026-10-14T09:00:00+00:00',
        analysis_type: null,
        datasets: ['cnv', 'sv_needlr'],
        finished_datasets: [],
        whole_family: false,
      },
    };

    it('lists an upload and a deletion that did not finish in the acknowledgement dialog', async () => {
      mockUnsignedFamily();
      apiMock.post.mockImplementation(() =>
        Promise.reject({
          response: {
            status: 409,
            data: {
              detail: {
                gate: 'import_incomplete',
                message:
                  "This family's data is incomplete: a single-file upload (2026-10-14T08:30:00+00:00) did not finish, so sv_sniffles may be partly written or missing.",
                import_incomplete: null,
                import_unfinished: WRITE_MARKS,
              },
            },
          },
        }),
      );
      renderPage();

      fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));
      const dialog = await screen.findByRole('dialog', {
        name: /Incomplete import acknowledgement required/i,
      });
      expect(
        within(dialog).getByText('Not finished (single-file upload): sv_sniffles may be partly written or missing'),
      ).toBeInTheDocument();
      expect(
        within(dialog).getByText(
          'Not finished (deletion of this family’s data): cnv, sv_needlr may be partly written or missing',
        ),
      ).toBeInTheDocument();
      expect(within(dialog).queryByText(/import job/)).not.toBeInTheDocument();
    });

    it('shows on the signed record an upload and a deletion that had not finished', async () => {
      mockSignedCase({
        versions: [{ ...SIGNED_ENTRY, import_incomplete_acknowledged: true, import_incomplete_acknowledgement_reason: REASON }],
        snapshot: {
          ...SIGNED_SNAPSHOT,
          import_unfinished: WRITE_MARKS,
          acknowledged_import_incomplete: true,
          import_incomplete_acknowledgement_reason: REASON,
        },
      });
      renderPage();

      await signedRecordCard();
      const checks = screen.getByRole('heading', { name: 'Checks at sign-out' }).closest('section')!;
      expect(checks).toHaveTextContent(
        'A single-file upload (begun 2026-10-14 08:30 UTC) had not finished: sv_sniffles may have been partly written or missing.',
      );
      expect(checks).toHaveTextContent(
        'A deletion of this family’s data (begun 2026-10-14 09:00 UTC) had not finished: cnv and sv_needlr may have been partly written or missing.',
      );
      expect(checks).not.toHaveTextContent(/An import \(begun 2026-10-14/);
    });

    it('says so, and opens no dialog, when the refusal’s import marks are not in the shape CoGA writes', async () => {
      mockUnsignedFamily();
      apiMock.post.mockImplementation(() =>
        Promise.reject({
          response: {
            status: 409,
            data: {
              detail: {
                gate: 'import_incomplete',
                message: 'incomplete',
                import_incomplete: { ...IMPORT_FLAG, failed_jobs: { snv: IMPORT_JOB_ID } },
              },
            },
          },
        }),
      );
      renderPage();

      fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));
      const alert = await screen.findByRole('alert');
      expect(alert).toHaveTextContent(
        'Not signed out. The family’s import is incomplete, and the import marks in the refusal are not in the shape CoGA writes, so they cannot be listed for an acknowledgement. Report this as a defect.',
      );
      expect(
        screen.queryByRole('dialog', { name: /Incomplete import acknowledgement required/i }),
      ).not.toBeInTheDocument();
    });

    it('names a change in unfinished imports since sign-out', async () => {
      mockSignedCase({ check: () => checkResult({ matches: false, changed_sections: ['import_unfinished'] }) });
      renderPage(undefined, '/families/F1/report?view=live');

      expect(await screen.findByText(/Changed since sign-out/)).toBeInTheDocument();
      expect(screen.getByText(/unfinished imports\. This page shows the current state/)).toBeInTheDocument();
    });

    it('names a change in the structural variants’ evidence drift since sign-out', async () => {
      mockSignedCase({ check: () => checkResult({ matches: false, changed_sections: ['structural_drift'] }) });
      renderPage(undefined, '/families/F1/report?view=live');

      expect(await screen.findByText(/Changed since sign-out/)).toBeInTheDocument();
      expect(
        screen.getByText(/structural-variant evidence drift\. This page shows the current state/),
      ).toBeInTheDocument();
    });

  });


  // Findings whose review is not finished (REQ-TRACE-016): the dialog lists each finding with a
  // link to its review, and the sign-out goes on only with a reason and the fingerprint it was
  // shown.
  describe('when the review of some findings is not finished', () => {
    const UNREVIEWED_FINGERPRINT = 'f'.repeat(64);
    const UNREVIEWED_409 = {
      response: {
        status: 409,
        data: {
          detail: {
            gate: 'unreviewed_findings',
            message:
              'The review of 2 finding(s) is not finished: 2 without a review. Finish them, or acknowledge with a reason to sign out anyway.',
            unreviewed_findings: [
              { kind: 'paraphase', key: 'GBA', gene: 'GBA', reasons: ['no_review'], samples: [{ sample: 'PROBAND', status: 'review' }], known_pathogenic: [], conclusion: null },
              {
                kind: 'repeat',
                key: 'FXS_FMR1',
                gene: 'FMR1',
                reasons: ['no_review'],
                status: 'intermediate',
                samples: [{ sample: 'MOTHER', status: 'intermediate', near_boundary: true }],
                known_pathogenic: [],
                conclusion: null,
              },
            ],
            concerns_fingerprint: UNREVIEWED_FINGERPRINT,
            concerns_changed: false,
          },
        },
      },
    };
    const REASON = 'Repeat and Paraphase calls reviewed in the long-read pipeline report.';

    it('lists the findings, requires a reason and posts the acknowledgement', async () => {
      mockUnsignedFamily();
      const posts: Array<Record<string, unknown>> = [];
      apiMock.post.mockImplementation((_url: string, body: Record<string, unknown>) => {
        posts.push(body);
        return posts.length === 1 ? Promise.reject(UNREVIEWED_409) : Promise.resolve({ data: { version: 1 } });
      });
      renderPage();

      fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));
      const dialog = await screen.findByRole('dialog', {
        name: /Unfinished reviews: acknowledgement required/i,
      });
      const list = within(dialog).getByRole('list', { name: 'Unfinished reviews' });
      expect(within(list).getAllByRole('listitem').map((item) => item.textContent)).toEqual([
        'GBA (Paraphase region): PROBAND review; not reviewed',
        'FMR1 (repeat locus): MOTHER intermediate (near a boundary); not reviewed',
      ]);
      const confirm = within(dialog).getByRole('button', { name: /Sign out anyway/ });
      expect(confirm).toBeDisabled();
      fireEvent.change(within(dialog).getByLabelText(/signing out with unfinished reviews/), {
        target: { value: `  ${REASON}  ` },
      });
      fireEvent.click(confirm);

      await waitFor(() => expect(posts).toHaveLength(2));
      expect(posts[0]).toMatchObject({ acknowledge_unreviewed_findings: false });
      expect(posts[1]).toMatchObject({
        acknowledge_unreviewed_findings: true,
        unreviewed_findings_acknowledgement_reason: REASON,
        unreviewed_findings_concerns_fingerprint: UNREVIEWED_FINGERPRINT,
      });
      await waitFor(() =>
        expect(
          screen.queryByRole('dialog', { name: /Unfinished reviews: acknowledgement required/i }),
        ).not.toBeInTheDocument(),
      );
    });

    // An acknowledgement covers the findings the dialog listed. When another finding
    // was tagged Review meanwhile, the dialog lists them as they are now and asks for the reason
    // again, then sends the new list's fingerprint.
    it('lists the findings as they are now when another was tagged Review after the dialog listed them', async () => {
      mockUnsignedFamily();
      const changedFingerprint = 'e'.repeat(64);
      const detail = UNREVIEWED_409.response.data.detail;
      const changed409 = {
        response: {
          status: 409,
          data: {
            detail: {
              ...detail,
              unreviewed_findings: [
                ...detail.unreviewed_findings,
                { kind: 'small_variant', key: '1-100-A-G', gene: null, reasons: ['to_review'], status: null, samples: [], known_pathogenic: [], conclusion: null },
              ],
              concerns_fingerprint: changedFingerprint,
              concerns_changed: true,
            },
          },
        },
      };
      const posts: Array<Record<string, unknown>> = [];
      apiMock.post.mockImplementation((_url: string, body: Record<string, unknown>) => {
        posts.push(body);
        if (posts.length === 1) return Promise.reject(UNREVIEWED_409);
        if (posts.length === 2) return Promise.reject(changed409);
        return Promise.resolve({ data: { version: 1 } });
      });
      renderPage();

      fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));
      const dialog = await screen.findByRole('dialog', {
        name: /Unfinished reviews: acknowledgement required/i,
      });
      const reason = () => within(dialog).getByLabelText(/signing out with unfinished reviews/);
      fireEvent.change(reason(), { target: { value: REASON } });
      fireEvent.click(within(dialog).getByRole('button', { name: /Sign out anyway/ }));

      expect(await within(dialog).findByRole('alert')).toHaveTextContent(/Nothing was signed out/);
      const list = within(dialog).getByRole('list', { name: 'Unfinished reviews' });
      expect(within(list).getAllByRole('listitem').map((item) => item.textContent)).toEqual([
        'GBA (Paraphase region): PROBAND review; not reviewed',
        'FMR1 (repeat locus): MOTHER intermediate (near a boundary); not reviewed',
        '1-100-A-G (small variant): still tagged Review',
      ]);
      expect(reason()).toHaveValue('');
      expect(within(dialog).getByRole('button', { name: /Sign out anyway/ })).toBeDisabled();
      fireEvent.change(reason(), { target: { value: REASON } });
      fireEvent.click(within(dialog).getByRole('button', { name: /Sign out anyway/ }));

      await waitFor(() => expect(posts).toHaveLength(3));
      expect(posts[1]).toMatchObject({ unreviewed_findings_concerns_fingerprint: UNREVIEWED_FINGERPRINT });
      expect(posts[2]).toMatchObject({
        acknowledge_unreviewed_findings: true,
        unreviewed_findings_acknowledgement_reason: REASON,
        unreviewed_findings_concerns_fingerprint: changedFingerprint,
      });
    });

    it.each(['Cancel', 'Escape'])(
      'does not sign out when the acknowledgement is closed with %s, and asks for the reason again',
      async (close) => {
        mockUnsignedFamily();
        const posts: Array<Record<string, unknown>> = [];
        apiMock.post.mockImplementation((_url: string, body: Record<string, unknown>) => {
          posts.push(body);
          return Promise.reject(UNREVIEWED_409);
        });
        renderPage();
        const dialogName = /Unfinished reviews: acknowledgement required/i;

        fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));
        const dialog = await screen.findByRole('dialog', { name: dialogName });
        if (close === 'Cancel') fireEvent.click(within(dialog).getByRole('button', { name: /Cancel/ }));
        else fireEvent.keyDown(document, { key: 'Escape' });

        await waitFor(() => expect(screen.queryByRole('dialog', { name: dialogName })).not.toBeInTheDocument());
        expect(posts).toHaveLength(1);

        fireEvent.click(screen.getByRole('button', { name: /Sign out report/ }));
        const again = await screen.findByRole('dialog', { name: dialogName });
        expect(within(again).getByLabelText(/signing out with unfinished reviews/)).toHaveValue('');
        expect(within(again).getByRole('button', { name: /Sign out anyway/ })).toBeDisabled();
        expect(posts).toHaveLength(2);
        expect(posts[1]).toMatchObject({ acknowledge_unreviewed_findings: false });
      },
    );

    it('names a repeat or Paraphase review whose calls changed in the drift dialog', async () => {
      mockUnsignedFamily();
      apiMock.post.mockRejectedValue({
        response: {
          status: 409,
          data: {
            detail: {
              gate: 'evidence_drift',
              message: '1 classification(s) (1 of them repeat or Paraphase reviews, whose calls changed) have evidence that changed.',
              drifted: [],
              structural_drifted: [],
              finding_drifted: [
                {
                  kind: 'repeat',
                  key: 'FXS_FMR1',
                  classification: 'intermediate',
                  reported: true,
                  status: 'changed',
                  changes: ['count_units.count_offset: 0 → 2'],
                },
              ],
              concerns_fingerprint: 'a'.repeat(64),
              concerns_changed: false,
            },
          },
        },
      });
      renderPage();

      fireEvent.click(await screen.findByRole('button', { name: /Sign out report/ }));
      const dialog = await screen.findByRole('dialog', { name: /Evidence drift acknowledgement required/i });
      expect(
        within(dialog).getByText(/its calls changed since the review: count_units\.count_offset: 0 → 2/),
      ).toBeInTheDocument();
      expect(within(dialog).getByText('FXS_FMR1')).toBeInTheDocument();
    });
  });
  // A failed request is never printed as an empty or complete report.
  describe('when a request fails', () => {
    const serverError = () => Promise.reject(Object.assign(new Error('HTTP 500'), { response: { status: 500 } }));

    /**
     * The full report of `mockApi`, with the listed URLs failing until `recover` is called:
     * a failure that lasts, as a new observer mounting would otherwise retry it away.
     */
    const mockApiFailing = (...urls: string[]) => {
      mockApi();
      const base = apiMock.get.getMockImplementation()!;
      let failing = true;
      apiMock.get.mockImplementation((url: string, config?: unknown) =>
        failing && urls.some((candidate) => url.startsWith(candidate)) ? serverError() : base(url, config),
      );
      return {
        recover: () => {
          failing = false;
        },
      };
    };

    it('does not render an empty report when the family could not be loaded', async () => {
      const api = mockApiFailing('/families/F1');
      renderPage();

      expect(await screen.findByText('Report could not be loaded')).toBeInTheDocument();
      expect(screen.getByText(/This is not a report without variants/)).toBeInTheDocument();
      expect(screen.queryByText(/This report summarises/)).not.toBeInTheDocument();

      api.recover();
      fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
      expect(await screen.findByRole('heading', { name: /BRCA1 c\.123A>G/ })).toBeInTheDocument();
    });

    it('does not drop the reported SVs silently', async () => {
      mockApiFailing('/families/F1/structural-variants');
      renderPage();

      expect(await screen.findByText('Report could not be loaded')).toBeInTheDocument();
      expect(
        screen.getByText(/The reported structural variants for this family could not be retrieved/),
      ).toBeInTheDocument();
      expect(screen.queryByText(/This report summarises/)).not.toBeInTheDocument();
    });

    it('does not call a case a draft when its sign-out record could not be loaded', async () => {
      mockApiFailing('/families/F1/report/sign-outs');
      renderPage();

      expect(await screen.findByText(/The sign-out record could not be loaded,/)).toBeInTheDocument();
      expect(
        screen.getByText(
          'The sign-out record could not be loaded — do not use as the signed report.',
        ),
      ).toBeInTheDocument();
      expect(screen.queryByText(/Draft — this report has not been signed/)).not.toBeInTheDocument();
      // It may already be signed: sign-out is not offered until the record is known.
      expect(screen.getByRole('button', { name: /Sign out report/ })).toBeDisabled();
    });

    it('marks each part that could not be loaded, on screen and in print, and retries them', async () => {
      const api = mockApiFailing(
        '/genes/profile',
        '/families/F1/hpo',
        '/families/F1/classification-drift',
        '/families/F1/clinical-audit',
        '/families/F1/annotation-manifest',
      );
      renderPage();

      // Printed at the top of every page, as the sign-out notices are.
      await waitFor(() =>
        expect(screen.getByText(/so this printout does not show the whole report/)).toHaveTextContent(
          'Incomplete — the description of BRCA1, the family’s HPO terms, the evidence-drift check, the audit trail and the annotation provenance could not be loaded',
        ),
      );
      expect(
        screen.getByText(
          (_content, element) =>
            element?.tagName === 'P' && element.textContent === 'The description of BRCA1 could not be loaded.',
        ),
      ).toBeInTheDocument();
      expect(screen.getByText(/The family’s HPO terms could not be loaded/)).toBeInTheDocument();
      expect(screen.getByText('⚠ Evidence drift could not be checked')).toBeInTheDocument();
      expect(screen.getByText('The audit trail could not be loaded.')).toBeInTheDocument();
      expect(screen.getByText(/Modules & versions:/).parentElement).toHaveTextContent('could not be loaded');
      // None of them reads as a finding of "none".
      expect(screen.queryByText(/No curated description is available/)).not.toBeInTheDocument();
      expect(screen.queryByText(/No HPO phenotype terms have been recorded/)).not.toBeInTheDocument();
      expect(screen.queryByText(/not recorded for this family/)).not.toBeInTheDocument();

      api.recover();
      fireEvent.click(
        within(screen.getByText(/Parts of this report could not be loaded/).closest('section')!).getByRole(
          'button',
          { name: 'Retry' },
        ),
      );

      expect(await screen.findByText(/tumour suppressor/)).toBeInTheDocument();
      await waitFor(() =>
        expect(screen.queryByText(/Parts of this report could not be loaded/)).not.toBeInTheDocument(),
      );
      expect(screen.getByText(/ClinVar 2026-05/)).toBeInTheDocument();
    });

    it('says the software version could not be loaded, on screen and in print, and retries it', async () => {
      mockApi();
      let failing = true;
      apiMock.version.mockImplementation(() =>
        failing ? serverError() : Promise.resolve({ data: RUNNING_BUILD }),
      );
      renderPage();

      const footer = await reportFooter();
      expect(
        await within(footer).findByText('CoGA — the version could not be loaded'),
      ).toBeInTheDocument();
      // A printout that cannot name the build that produced it is not complete.
      expect(screen.getByText(/so this printout does not show the whole report/)).toHaveTextContent(
        'Incomplete — the software version could not be loaded',
      );

      failing = false;
      fireEvent.click(
        within(screen.getByText(/Parts of this report could not be loaded/).closest('section')!).getByRole(
          'button',
          { name: 'Retry' },
        ),
      );

      expect(await within(footer).findByText('CoGA 0.2.0 (0123456)')).toBeInTheDocument();
      await waitFor(() =>
        expect(screen.queryByText(/Parts of this report could not be loaded/)).not.toBeInTheDocument(),
      );
    });

    it('renders an explicit error instead of an empty report when the family project cannot resolve', async () => {
      referenceMock.value = {
        ...GRCH38_REFERENCE,
        projectId: undefined,
        isLoading: false,
        isError: false,
        retry: vi.fn(),
      };
      mockApi();
      const baseImpl = apiMock.get.getMockImplementation();
      apiMock.get.mockImplementation((url: string, config?: unknown) => {
        if (url === '/families/F1') {
          return Promise.resolve({
            data: {
              family_id: 'F1',
              requests: [], requested_panels: [],
              projects: ['missing-proj'],
              members: [],
              metadata: {},
            },
          });
        }
        return baseImpl ? baseImpl(url, config) : Promise.resolve({ data: {} });
      });
      renderPage();

      expect(await screen.findByRole('heading', { name: 'Report could not be prepared' })).toBeInTheDocument();
      expect(screen.getByText(/This is not a report without variants/)).toBeInTheDocument();
    });

    it('matches gene profiles by both queried alias symbol and canonical symbol', async () => {
      mockApi();
      const baseImpl = apiMock.get.getMockImplementation();
      apiMock.get.mockImplementation((url: string, config?: unknown) => {
        if (url.startsWith('/families/F1/small-variants')) {
          return Promise.resolve({ data: { variants: [{ ...reportVariant, gene: 'ALIAS1' }], total: 1 } });
        }
        if (url === '/genes/profile') {
          return Promise.resolve({
            data: {
              symbol: 'CANON1',
              display_name: 'Canonical Gene 1',
              summary: 'Canonical description for alias symbol.',
              panels: [],
              extra: {},
            },
          });
        }
        return baseImpl ? baseImpl(url, config) : Promise.resolve({ data: {} });
      });
      renderPage();

      expect(await screen.findByText(/Canonical description for alias symbol/)).toBeInTheDocument();
    });

    it('ignores late sign-out responses and clears gate state when switching analysis mid-request', async () => {
      let resolvePost: ((value: unknown) => void) | null = null;
      apiMock.post.mockImplementation(
        () =>
          new Promise((resolve) => {
            resolvePost = resolve;
          }),
      );
      const onSigned = vi.fn();
      const queryClient = createTestQueryClient();
      const wrapper = ({ children }: { children: React.ReactNode }) => (
        <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
      );

      const { result, rerender } = renderHook(
        ({ familyId, analysisType }: { familyId: string; analysisType: string | null }) =>
          useReportSignOut(familyId, onSigned, { readOnly: false, canSignOut: true, analysisType, recordAnalysis: analysisType }),
        {
          initialProps: { familyId: 'FAM1', analysisType: 'short_read_wgs' as string | null },
          wrapper,
        },
      );

      act(() => {
        result.current.signOut();
      });
      await waitFor(() => expect(apiMock.post).toHaveBeenCalledTimes(1));
      expect(apiMock.post).toHaveBeenCalledWith(
        '/families/FAM1/report/sign-out',
        expect.objectContaining({ analysis_type: 'short_read_wgs' }),
      );

      // Switch to another analysis while the first sign-out request is still in flight.
      rerender({ familyId: 'FAM1', analysisType: 'long_read_wgs' });

      await act(async () => {
        resolvePost?.({ data: { version: 3 } });
        await Promise.resolve();
      });

      // Late response from the previous analysis must not invoke onSigned for the new view.
      expect(onSigned).not.toHaveBeenCalled();
    });

    it('renders frozen SV evidence, non-reported finding reviews, Paraphase fusions, cNIPT rule/metrics, and all gate acks', async () => {
      if ('unavailable' in SIGNED_ANALYSIS.paraphase) {
        throw new Error('Expected recorded paraphase fixture');
      }
      const baseParaphase = SIGNED_ANALYSIS.paraphase;
      mockSignedCase({
        detail: (version) =>
          Promise.resolve({
            data: {
              ...SIGNED_ENTRY,
              version,
              unreviewed_findings_acknowledged: true,
              unreviewed_findings_acknowledgement_reason: 'Reviewed offline.',
              snapshot: {
                ...SIGNED_SNAPSHOT,
                ...SIGNED_ANALYSIS,
                version,
                acknowledged_package_source_change: true,
                package_source_change_acknowledgement_reason: 'Folder re-archived.',
                acknowledged_unreviewed_findings: true,
                unreviewed_findings_acknowledgement_reason: 'Reviewed offline.',
                reported_structural_variants: [
                  {
                    ...SIGNED_SNAPSHOT.reported_structural_variants[0],
                    cnv_acmg: {
                      kind: 'loss',
                      criteria: [
                        { code: '2A', points: 1, accepted: true, evidence: 'Covers the HI region.', auto_suggested: true },
                        { code: '2H', points: 0.15, accepted: false, evidence: 'Hits an exon of GENE_DEL (pLI 0.990).', auto_suggested: true },
                        { code: '4A', points: 0, accepted: false, evidence: null, auto_suggested: false },
                      ],
                    },
                    evidence_snapshot: {
                      captured_at: '2026-06-24T12:00:00Z',
                      evidence_hash: 'h1',
                      versions: { clingen: '2026-06' },
                      evidence: {
                        source: 'hificnv',
                        sv_type: 'DEL',
                        chrom: '2',
                        start: 1000,
                        end: 50000,
                        sv_len: 49000,
                        remote_chrom: null,
                        remote_start: null,
                        gene_symbols: ['GENE_DEL'],
                        gene_count: 1,
                        gene_count_tier: '3A',
                        dosage: cnvDosage({
                          genes: [{ gene: 'GENE_DEL', established: ['loss'], part: 'whole', exons: [1, 2, 3], exon_count: 3 }],
                        }),
                        inheritance: null,
                        parents: [
                          svParentOf('mother', { depth: svParentDepth(null, 0) }),
                          svParentOf('father', { depth: svParentDepth(0.01, 58) }),
                        ],
                        annotation_hash: 'ah1',
                      },
                    },
                  },
                ],
                paraphase: {
                  ...baseParaphase,
                  genes: [
                    {
                      ...baseParaphase.genes[0],
                      samples: [
                        {
                          ...baseParaphase.genes[0].samples[0],
                          fusion_count: 3,
                        },
                      ],
                    },
                  ],
                },
                paraphase_reviews: [
                  {
                    key: 'CYP21A2',
                    classification: 'benign',
                    classification_label: 'Benign',
                    tags: ['reviewed'],
                    reported: false,
                    note: 'Not clinically significant.',
                    reviewed_by: 'analyst1',
                    reviewed_at: '2026-06-24T11:30:00Z',
                    drift: { status: 'unchanged', changes: [] },
                    evidence_snapshot: null,
                  },
                ],
                cnipt: {
                  analysis: 'conventional_nipt:ZW1',
                  fetuses: [],
                  multiple_pregnancy_note: null,
                  samples: [
                    {
                      sample_id: 'CFDNA1',
                      qc_file: 'CFDNA1_qc.json',
                      status: 'result',
                      no_result_reasons: [],
                      fetal_fraction: { effective: 0.1, active: 0.08, active_se: 0.005, active_source: 'FUSED', ffy: 0, ffx: 0.09, ffa: null, ff_size: null },
                      fetal_sex: 'F',
                      sca: { call: 'XX', is_aneuploid: false, confidence: 0.998 },
                      gestation: null,
                      limits_of_detection: { lod_arm: 0.02, lod_3mb: 0.05, segmental_min_size_mb: 3, statement: '3 Mb limit.' },
                      read_metrics: { mapped_reads: 15000000 },
                      warnings: [],
                      targets: [],
                      findings: [
                        {
                          chrom: '21',
                          start: 1,
                          end: 46000000,
                          size_mb: 46,
                          direction: 'gain',
                          ratio: 0.08,
                          zscore: 5.2,
                          bin_count: 100,
                          ccnv_call: 'gain',
                          expected_ratio: 0.07,
                          implied_ff: 0.1,
                          implied_ff_ratio: 1.0,
                          discordant: true,
                          discordance_reason: 'maternal mosaicism suspected',
                          origin_call: 'maternal',
                          kind: 'chromosome',
                          verdict: 'inconclusive',
                          reasons: [],
                          cytoband: null,
                          genes: null,
                          known_cnv_regions: null,
                        },
                      ],
                      bounds: [],
                      rule: {
                        threshold_profile: 'nipt_default',
                        whole_chromosome_share: 0.8,
                        maternal_or_mosaic_origins: ['maternal', 'mosaic'],
                      },
                      inputs: { qc_digest: 'abcdef012345', segments: 12, segments_digest: '123456abcdef', segment_files: [] },
                    },
                  ],
                },
              },
            },
          }),
      });
      renderPage();

      const sv = (await screen.findByRole('heading', { name: 'Structural variant 2-1000-50000-DEL---' })).closest('article')!;
      expect(sv).toHaveTextContent('clingen 2026-06');
      // What CoGA suggested and the analyst did not apply, under the criteria the class rests on.
      const notApplied = within(sv).getByText('Suggested by CoGA, not applied:');
      const names = Array.from(notApplied.nextElementSibling!.querySelectorAll('.report-criterion-code'));
      expect(names.map((code) => code.textContent)).toEqual(['2H']);
      expect(notApplied.nextElementSibling).toHaveTextContent('Evidence: Hits an exon of GENE_DEL (pLI 0.990).');
      expect(notApplied.previousElementSibling).toHaveTextContent('2A+1.00 pts');
      expect(sv).toHaveTextContent(
        'DEL 2:1,000-50,000; 49,000 bp; caller hificnv; 1 protein-coding gene with an exon hit (3A); ' +
          'caller’s genes GENE_DEL.',
      );
      // What ClinGen's dosage curation said of it when it was classified, and what that was read from.
      expect(sv).toHaveTextContent(
        'Contains GENE_DEL (ClinGen HI 3, exons 1–3 of 3). Read from clinical CNV knowledgebase clinical-cnv-kb, ' +
          'loaded 2026-11-01 09:00 UTC (release v2.1); ClinGen dosage file 2026-12-01.',
      );
      expect(sv).toHaveTextContent(
        'No matching call in the parents. This does not show it is de novo. Depth in the parents (log2): mother not measured, father +0.01 (58 bins).',
      );

      const otherReviews = screen.getByRole('region', { name: 'Other reviewed repeat and Paraphase findings' });
      expect(otherReviews).toHaveTextContent('CYP21A2 (Paraphase region) — Benign · tags: reviewed · note: Not clinically significant. (analyst1, 2026-06-24 11:30 UTC)');

      const paraphase = screen.getByRole('heading', { name: 'Paraphase' }).closest('section')!;
      expect(paraphase).toHaveTextContent('3 fusion reads');

      const cnipt = screen.getByRole('heading', { name: 'Conventional NIPT results' }).closest('section')!;
      expect(cnipt).toHaveTextContent('discordant by ccnv (maternal mosaicism suspected)');
      expect(cnipt).toHaveTextContent('Read metrics: mapped reads 15,000,000');
      expect(cnipt).toHaveTextContent('Rule: profile nipt_default, whole-chromosome share 80.0%, maternal or mosaic origins: maternal, mosaic.');

      const summary = screen.getByRole('region', { name: 'Signed version 2' });
      expect(summary).toHaveTextContent('Package folder override acknowledged: Folder re-archived.');
      expect(summary).toHaveTextContent('Unreviewed findings override acknowledged: Reviewed offline.');
    });

    it('disables /report sign-out for multi-monogenic-NIPT families, links to NIPT report, and reads live-vs-signed state', async () => {
      mockApi();
      const baseImpl = apiMock.get.getMockImplementation();
      apiMock.get.mockImplementation((url: string, config?: unknown) => {
        if (url === '/families/F1') {
          return Promise.resolve({
            data: {
              family_id: 'F1',
              requests: [], requested_panels: [],
              members: [],
              projects: [],
              can_sign_out: true,
              metadata: {
                analyses: ['monogenic_nipt:ZW1', 'monogenic_nipt:ZW2'],
                package_imports: {
                  'monogenic_nipt:ZW1': { registered_at: '2026-01-01T00:00:00Z', sources: { small_variants: ['zw1.vcf'] } },
                  'monogenic_nipt:ZW2': { registered_at: '2026-02-01T00:00:00Z', sources: { small_variants: ['zw2.vcf'] } },
                },
              },
            },
          });
        }
        if (url === '/families/F1/report/sign-outs') {
          return Promise.resolve({
            data: {
              family_id: 'F1',
              latest: { ...SIGNED_ENTRY, version: 4, analysis_type: 'monogenic_nipt:ZW2' },
              submissions: [], latest_per_analysis: [{ ...SIGNED_ENTRY, version: 4, analysis_type: 'monogenic_nipt:ZW2' }],
              signouts: [{ ...SIGNED_ENTRY, version: 4, analysis_type: 'monogenic_nipt:ZW2' }],
            },
          });
        }
        if (url.startsWith('/families/F1/report/sign-out-check')) {
          return Promise.resolve({
            data: { version: 4, matches: true, changed_sections: [] },
          });
        }
        return baseImpl ? baseImpl(url, config) : Promise.resolve({ data: {} });
      });

      renderPage(createTestQueryClient(), '/families/F1/report?view=live');

      const signOutBtn = await screen.findByRole('button', { name: /Amend sign-out/i });
      expect(signOutBtn).toBeDisabled();
      expect(signOutBtn).toHaveAttribute('title', 'Monogenic NIPT analyses are signed out on the NIPT report');
      const niptLink = screen.getByRole('link', { name: 'Open NIPT report' });
      expect(niptLink).toHaveAttribute('href', '/families/F1/nipt/report?analysis=monogenic_nipt%3AZW2');
      // Header reflects live-vs-signed status for ZW2 rather than wrongly claiming draft.
      expect(screen.getByText('Clinical report — live, not the signed version')).toBeInTheDocument();
    });
  });
});
