import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import FamilyNiptReportPage from '../FamilyNiptReportPage';
import { READ_ONLY_HINT } from '../../../lib/familyAccess';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { servingSignouts } from '../../../test/reportSignouts';
import { renderFamilyRoute } from '../../../test/familyRoute';
import { NOT_STATED, aPregnancy } from '../../../test/pregnancy';
import { reviewedVariantChange } from '../../../test/reviewedVariantChange';
import { INCOMPLETE_IMPORT_METADATA, findImportIncompleteBanner } from '../../../test/familyPageBanners';

const apiMock = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  // GET /version, the build the report footer names (TF-15 §1). Answered here for every
  // test, so each test's fake backend serves only the family.
  version: vi.fn(),
  // GET /nipt/diagnostic-candidates, the locked candidates (REQ-NIPT-020): none, unless a test
  // says otherwise.
  diagnosticCandidates: vi.fn(),
}));

vi.mock('../../../lib/api', () => ({
  default: {
    get: (...args: unknown[]) =>
      args[0] === '/version'
        ? apiMock.version()
        : String(args[0]).endsWith('/nipt/diagnostic-candidates')
          ? apiMock.diagnosticCandidates(...args)
          : servingSignouts(args[0], apiMock.get(...args)),
    post: (...args: unknown[]) => apiMock.post(...args),
    put: (...args: unknown[]) => apiMock.put(...args),
  },
}));

const RUNNING_BUILD = { version: '0.2.0', git_sha: '0123456789abcdef' };

const DIAGNOSTIC_CRITERIA = {
  reference: 'R NIPT-M v0.7.3 diagnostic criteria (blinded analysis, step 15)',
  rare_max_af_dominant: 0.001,
  rare_max_af_recessive: 0.01,
  effect_impacts: ['HIGH', 'MODERATE'],
  min_spliceai: 0.2,
  clinvar_max_af: 0.05,
  cohort_common_min_samples: 3,
  repeat_min_units: 3,
};

const NO_DIAGNOSTIC_CANDIDATES = {
  family_id: 'NIPT001',
  criteria: DIAGNOSTIC_CRITERIA,
  capped: false,
  de_novo: [],
  paternal: [],
  maternal: [],
  recessive_genes: [],
  recessive_variants: [],
};

beforeEach(() => {
  apiMock.version.mockResolvedValue({ data: RUNNING_BUILD });
  apiMock.diagnosticCandidates.mockReset();
  apiMock.diagnosticCandidates.mockResolvedValue({ data: NO_DIAGNOSTIC_CANDIDATES });
});

// Whether the project's assembly is validated for clinical use: a sign-out is refused off it.
const referenceState = vi.hoisted(() => ({ validated: true }));

vi.mock('../../../lib/reference', () => ({
  // The family header lists the family's projects by name.
  useProjectSummaries: () => ({ data: [] }),
  useFamilyReference: () => ({
    speciesName: 'Homo sapiens',
    assemblyName: 'GRCh38',
    assemblyVersion: 'p14',
    assemblyValidated: referenceState.validated,
    projectId: undefined,
    isLoading: false,
  }),
  formatResolvedReferenceLabel: ({ assemblyName }: { assemblyName?: string }) =>
    assemblyName || 'Not linked',
}));

const niptVariant = (
  id: string,
  gene: string,
  category: number,
  categoryLabel: string,
  { chr = '1', start = 100 }: { chr?: string; start?: number } = {},
) => ({
  id: id,
  chr,
  start,
  end: start,
  type: 'SNV',
  ref: 'A',
  alt: 'G',
  gene,
  genotypes: [],
  nipt: {
    category,
    category_label: categoryLabel,
    maternal_state: 'het',
    fetal_inheritance: 'transmitted',
    expected_vaf: 0.05,
    observed_vaf: 0.05,
    confidence: 0.95,
    flags: [],
    recurrence: {
      other_samples: 0,
      carriers: 0,
      maternal: 0,
      paternal_low_vaf: 0,
      unexplained_low_vaf: 0,
      unexplained_median_vaf: null,
      protection: null,
    },
  },
});

const renderPage = (search = '?panel_id=panel-1') => {
  const queryClient = createTestQueryClient();
  return renderFamilyRoute('/families/:familyId/nipt/report', `/families/NIPT001/nipt/report${search}`, <FamilyNiptReportPage />, queryClient);
};

const PREGNANCY_FAMILY = { family_id: 'NIPT001', members: [], metadata: { analyses: ['monogenic_nipt:ZW1'] } };

describe('FamilyNiptReportPage', () => {
  it('heads the report, printed too, with whether the pregnancy lies within the validated population', async () => {
    apiMock.get.mockImplementation((url: string) =>
      Promise.resolve({
        data:
          url === '/families/NIPT001'
            ? PREGNANCY_FAMILY
            : url === '/families/NIPT001/pregnancy?analysis=monogenic_nipt%3AZW1'
              ? aPregnancy('monogenic_nipt:ZW1', NOT_STATED)
              : url === '/families/NIPT001/nipt/variants'
                ? { family_id: 'NIPT001', total: 0, variants: [] }
                : {},
      }),
    );
    renderPage('');

    const line = await screen.findByTestId('pregnancy-statement');
    expect(line).toHaveTextContent(`Pregnancy ZW1. ${NOT_STATED.statement}`);
    expect(line).toHaveClass('status-note--warning');
    expect(line.closest('header')).toHaveTextContent('Monogenic NIPT report');
    expect(line.closest('.no-print')).toBeNull();
    // The correction is not printed.
    expect(screen.getByRole('button', { name: 'Correct the facts' })).toHaveClass('no-print');
  });

  it('names the reviewed variants an overwrite import changed in its analysis, until their review is saved', async () => {
    const changes = '/families/NIPT001/reviewed-variant-changes?analysis=monogenic_nipt';
    const answers: Record<string, unknown> = {
      '/families/NIPT001': { family_id: 'NIPT001', members: [], metadata: { analyses: ['monogenic_nipt'] } },
      '/families/NIPT001/nipt/variants': { family_id: 'NIPT001', total: 0, variants: [] },
      '/families/NIPT001/small-variant-tags': [{ key: 'report', label: 'Report', group: 'collaboration' }],
      [changes]: [reviewedVariantChange({ variant_id: 'v1', analysis: 'monogenic_nipt' })],
    };
    apiMock.diagnosticCandidates.mockResolvedValue({
      data: {
        ...NO_DIAGNOSTIC_CANDIDATES,
        de_novo: [{ variant: niptVariant('v1', 'ARID1B', 1, 'De novo in fetus'), confidence: 'standard', flags: [] }],
      },
    });
    apiMock.put.mockImplementation(() => {
      answers[changes] = [];
      return Promise.resolve({ data: { classification: null, tags: ['report'], note: null } });
    });
    apiMock.get.mockImplementation((url: string) => Promise.resolve({ data: answers[url] ?? {} }));
    renderPage();

    const notice = await screen.findByText('⚠ An overwrite import changed the data of 1 reviewed variant');
    const candidates = await screen.findByRole('region', { name: 'Diagnostic candidates' });
    fireEvent.click(within(candidates).getByRole('button', { name: 'Report' }));
    await waitFor(() => expect(notice).not.toBeInTheDocument());
    expect(within(candidates).getByText('Assessment:').parentElement).toHaveTextContent('Assessment: Report');
  });

  it('renders fetal fraction, coverage QC and inheritance-grouped candidates', async () => {
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/NIPT001') {
        return Promise.resolve({
          data: {
            family_id: 'NIPT001',
            members: [{ sample_id: 'CFDNA', role: 'proband', active: true }],
            metadata: { analyses: ['monogenic_nipt'] },
          },
        });
      }
      if (url === '/families/NIPT001/nipt/summary') {
        return Promise.resolve({
          data: {
            family_id: 'NIPT001',
            fetal_fraction: {
              ff: 0.12,
              ff_computed: 0.12,
              ci_low: 0.1,
              ci_high: 0.14,
              n_sites: 42,
              method: 'category7_pooled',
              low_confidence: false,
            },
            category_counts: {},
            filter_counts: {},
          },
        });
      }
      if (url === '/families/NIPT001/nipt/coverage') {
        return Promise.resolve({
          data: {
            family_id: 'NIPT001',
            overall_median_on_target: 140,
            target_region_count: 3,
            per_region: [],
            min_depth: 20,
            min_covered_fraction: 0.9,
            low_coverage_regions: [
              { label: 'ARID1B', chr: '6', median_coverage: 8, covered_fraction: 1, reason: 'low_depth' },
            ],
            coverage_notes: ['CFDNA1: the coverage BED does not declare whether it holds read depth or a log2 ratio; it is not read as depth.'],
          },
        });
      }
      if (url === '/families/NIPT001/nipt/variants') {
        return Promise.resolve({
          data: {
            family_id: 'NIPT001',
            total: 4,
            variants: [
              niptVariant('v1', 'ARID1B', 1, 'De novo in fetus'),
              niptVariant('v2', 'SCN1A', 7, 'Paternal, transmitted'),
              niptVariant('v3', 'CFTR', 4, 'Maternal het → hom fetus'),
              niptVariant('v4', 'NOISE1', 2, 'Maternal het, not inherited'),
            ],
          },
        });
      }
      if (url === '/panels/panel-1') {
        return Promise.resolve({ data: { id: 'panel-1', name: 'Neurodevelopmental', version: 2 } });
      }
      return Promise.resolve({ data: {} });
    });
    // The locked diagnostic candidates (REQ-NIPT-020).
    apiMock.diagnosticCandidates.mockResolvedValue({
      data: {
        ...NO_DIAGNOSTIC_CANDIDATES,
        de_novo: [{ variant: niptVariant('v1', 'ARID1B', 1, 'De novo in fetus'), confidence: 'standard', flags: [] }],
      },
    });

    renderPage();

    // Header + fetal fraction with CI.
    expect(
      await screen.findByRole('heading', { name: /family NIPT001/i }),
    ).toBeInTheDocument();
    expect(screen.getByText(/12\.0%/)).toBeInTheDocument();
    expect(screen.getByText(/95% CI 10\.0%–14\.0%/)).toBeInTheDocument();

    // The scope names the panel it was run on, and says no other filter applies.
    expect(screen.getByText('Gene panel Neurodevelopmental (version 2).')).toBeInTheDocument();
    expect(screen.getByText(/No other filter of the NIPT page applies/)).toBeInTheDocument();
    // Every candidate in the scope is listed, so nothing says otherwise.
    expect(screen.getByText(/the 4 classified candidate variants in its scope/)).toBeInTheDocument();
    expect(screen.queryByText('This list is incomplete.')).not.toBeInTheDocument();
    expect(screen.queryByText(/The candidate list is incomplete/)).not.toBeInTheDocument();
    expect(screen.queryByText(/^Incomplete —/)).not.toBeInTheDocument();
    expect(screen.getByText('De novo in fetus (1)')).toBeInTheDocument();

    // The locked diagnostic candidates of the scope, with the criteria's version.
    const diagnostic = screen.getByRole('region', { name: 'Diagnostic candidates' });
    expect(within(diagnostic).getByText(/R NIPT-M v0\.7\.3 diagnostic criteria/)).toBeInTheDocument();
    expect(within(diagnostic).getByText('De novo in the fetus (1)')).toBeInTheDocument();
    expect(within(diagnostic).getByText('Recessive: both parents carriers (0)')).toBeInTheDocument();

    // Coverage QC flags the low-depth panel gene.
    expect(screen.getByText('Coverage QC')).toBeInTheDocument();
    expect(screen.getByText(/1 of 3 panel genes were not adequately interrogated/)).toBeInTheDocument();
    // Printed with the coverage: the plasma's track the check did not read as depth.
    expect(screen.getByText('CFDNA1: the coverage BED does not declare whether it holds read depth or a log2 ratio; it is not read as depth.')).toBeInTheDocument();
    expect(screen.getByText(/8x median/)).toBeInTheDocument();

    // Candidates are grouped by inheritance.
    expect(screen.getByText(/De novo in fetus \(1\)/)).toBeInTheDocument();
    expect(screen.getByText(/Dominant, transmitted \(1\)/)).toBeInTheDocument();
    expect(screen.getByText(/Recessive \/ biallelic risk \(1\)/)).toBeInTheDocument();
    // Category 2 falls into the "Other" catch-all.
    expect(screen.getByText(/Other categories \(1\)/)).toBeInTheDocument();
    expect(screen.getByText('SCN1A')).toBeInTheDocument();
    expect(screen.getByText('CFTR')).toBeInTheDocument();
  });

  it('states the quality checks and the coverage of the capture targets', async () => {
    let coverageParams: Record<string, string> = {};
    apiMock.get.mockImplementation((url: string, config?: { params?: Record<string, string> }) => {
      if (url === '/families/NIPT001') {
        return Promise.resolve({
          data: {
            family_id: 'NIPT001',
            members: [{ sample_id: 'CFDNA', role: 'proband', active: true }],
            metadata: { analyses: ['monogenic_nipt'] },
          },
        });
      }
      if (url === '/families/NIPT001/nipt/summary') {
        return Promise.resolve({
          data: {
            family_id: 'NIPT001',
            fetal_fraction: {
              ff: 0.2,
              ff_computed: 0.2,
              ff_median: 0.19,
              ci_low: 0.19,
              ci_high: 0.21,
              n_sites: 800,
              method: 'category7_pooled',
              low_confidence: false,
            },
            category_counts: {},
            filter_counts: {},
            qc: {
              de_novo_window: { strict_min: 0.07, strict_max: 0.14, loose_min: 0.05, loose_max: 0.18 },
              paternity: {
                hom_alt_transmitted: 99,
                hom_alt_not_transmitted: 1,
                het_transmitted: 500,
                het_not_transmitted: 500,
                hom_alt_rate: 0.99,
                het_rate: 0.5,
                status: 'pass',
                message: 'The father is consistent with paternity.',
              },
              expected_fetal_reads: {
                status: 'fail',
                message:
                  '30 expected fetal reads (median target depth 600x times half the fetal fraction of 10.0%), below 40: a fetal-specific allele may be missed, so a result without one is not reliable. Consider a redraw.',
                expected_reads: 30,
                median_depth: 600,
                fetal_fraction: 0.1,
                warn_value: null,
                error_value: 40,
                provisional: false,
              },
              fetal_sex: {
                call: 'female',
                status: 'pass',
                paternal_x: 'female',
                x_transmitted: 30,
                x_not_transmitted: 0,
                informative_sites: 30,
                chry_profile: 'female_no_chrY_signal',
                y_ratio: 0,
                x_ratio: 1.25,
                chry_fetal_fraction: null,
              },
              plasma_profile_status: 'pass',
              plasma_profile_message: 'Female plasma; no chrY signal.',
              // The depth the gate's fetal reads need at this FF: the report asks the coverage
              // endpoint to count the targets below it.
              target_coverage: {
                targets: 60,
                median_mean: 900,
                q05_mean: 300,
                below_critical: 1,
                below_advisory: 40,
                zero_mean: 0,
                incomplete: 0,
                critical_mean_depth: 300,
                advisory_mean_depth: 1000,
                genes: [],
                fetal_read_depth: 800,
                below_fetal_read_depth: 12,
              },
              quality_failures: {},
              model: {
                reference: 'R NIPT-M v0.5.1 validation',
                overdispersion: 0.0037,
                maternal_het_bias: -0.011,
                min_quality: 20,
                min_alt_reads: 5,
                min_vaf: 0.01,
                vaf_ff_fraction: 0.25,
                max_strand_bias_fs: 20,
                father_het_min_vaf: 0.2,
                father_hom_alt_min_vaf: 0.8,
                min_father_depth: 20,
              },
            },
          },
        });
      }
      if (url === '/families/NIPT001/nipt/coverage') {
        coverageParams = config?.params ?? {};
        return Promise.resolve({
          data: {
            family_id: 'NIPT001',
            overall_median_on_target: null,
            target_region_count: 0,
            per_region: [],
            min_depth: 20,
            min_covered_fraction: 0.9,
            low_coverage_regions: [],
            targets: {
              targets: 12,
              median_mean: 950,
              q05_mean: 400,
              below_critical: 1,
              below_advisory: 5,
              zero_mean: 0,
              incomplete: 2,
              critical_mean_depth: 300,
              advisory_mean_depth: 1000,
              genes: [
                {
                  gene: 'GENEA',
                  targets: 4,
                  weak_targets: 2,
                  min_mean: 250,
                  mean_of_means: 700,
                  weak: [],
                  below_fetal_read_depth: 3,
                },
                {
                  gene: 'GENEB',
                  targets: 0,
                  weak_targets: 0,
                  min_mean: null,
                  mean_of_means: null,
                  weak: [],
                  below_fetal_read_depth: 0,
                },
                {
                  gene: 'GENEC',
                  targets: 8,
                  weak_targets: 0,
                  min_mean: 900,
                  mean_of_means: 1100,
                  weak: [],
                  below_fetal_read_depth: 0,
                },
              ],
              fetal_read_depth: 800,
              below_fetal_read_depth: 3,
            },
          },
        });
      }
      if (url === '/families/NIPT001/nipt/variants') {
        return Promise.resolve({ data: { family_id: 'NIPT001', total: 0, variants: [] } });
      }
      if (url === '/panels/panel-1') {
        return Promise.resolve({ data: { id: 'panel-1', name: 'Neurodevelopmental', version: 2 } });
      }
      return Promise.resolve({ data: {} });
    });

    renderPage();

    expect(await screen.findByText('Quality checks')).toBeInTheDocument();
    expect(screen.getByText(/the per-site median gives 19\.0%/)).toBeInTheDocument();
    // The tokens read as the screen's QC panel reads them, never raw ("female no chrY signal",
    // "(pass)").
    expect(screen.getByText('Fetal sex: Female (Pass).')).toBeInTheDocument();
    expect(screen.getByText(/30 seen, 0 absent \(female\); chrY coverage: no chrY signal/)).toBeInTheDocument();
    expect(screen.getByText('Paternity (Pass).')).toBeInTheDocument();
    expect(screen.getByText('The father is consistent with paternity.')).toBeInTheDocument();
    // The QC gate failed: the report says a result without a fetal-specific allele is not
    // reliable, set apart as a disclaimer.
    const gate = screen.getByText('Expected fetal reads (Fail).').closest('p');
    expect(gate).toHaveClass('report-disclaimer');
    expect(gate).toHaveTextContent(/so a result without one is not reliable\. Consider a redraw\./);
    expect(screen.getByText('Maternal plasma sample (Pass).')).toBeInTheDocument();
    expect(screen.getByText('Model: R NIPT-M v0.5.1 validation.')).toBeInTheDocument();
    // The coverage of the capture targets in scope, and the genes with a weak target.
    expect(screen.getByText(/The median depth of the 12 capture targets in scope is/)).toBeInTheDocument();
    expect(screen.getByText(/2 of 4 targets weak \(lowest mean 250x\)/)).toBeInTheDocument();
    // The targets too thin for the gate's fetal reads at this FF: the summary's depth asked for,
    // and the genes holding them named.
    expect(coverageParams.fetal_read_depth).toBe('800');
    expect(screen.getByText(/3 of 12 are below 800x, the depth that gives the QC gate/)).toBeInTheDocument();
    expect(screen.getByText(/3 of 4 targets below 800x/)).toBeInTheDocument();
    expect(screen.getByText(/not a capture target/)).toBeInTheDocument();
    expect(screen.queryByText('GENEC')).not.toBeInTheDocument();
  });

  it('shows a not-configured message for a non-NIPT family', async () => {
    apiMock.get.mockResolvedValue({
      data: { family_id: 'FAM001', members: [], metadata: {} },
    });

    renderPage();

    expect(
      await screen.findByRole('heading', { name: /not a monogenic nipt family/i }),
    ).toBeInTheDocument();
  });

  // A failed request is never printed as a report without that part.
  describe('when a request fails', () => {
    const failing = (...urls: string[]) =>
      apiMock.get.mockImplementation((url: string) => {
        if (urls.includes(url)) {
          return Promise.reject(Object.assign(new Error('HTTP 500'), { response: { status: 500 } }));
        }
        if (url === '/families/NIPT001') {
          return Promise.resolve({
            data: { family_id: 'NIPT001', members: [], metadata: { analyses: ['monogenic_nipt'] } },
          });
        }
        if (url === '/families/NIPT001/nipt/variants') {
          return Promise.resolve({
            data: { family_id: 'NIPT001', total: 1, variants: [niptVariant('v1', 'ARID1B', 1, 'De novo in fetus')] },
          });
        }
        return Promise.resolve({ data: {} });
      });

    it('does not render an empty report when the family could not be loaded', async () => {
      failing('/families/NIPT001');
      renderPage();

      expect(await screen.findByText('Report could not be loaded')).toBeInTheDocument();
      expect(screen.getByText(/This is not a report without candidates/)).toBeInTheDocument();
      expect(screen.queryByText(/No classified candidate variants were returned/)).not.toBeInTheDocument();
    });

    it('says the fetal fraction and the coverage QC could not be loaded, on screen and in print', async () => {
      failing('/families/NIPT001/nipt/summary', '/families/NIPT001/nipt/coverage');
      renderPage();

      expect(await screen.findByText(/The fetal-fraction estimate could not be loaded/)).toBeInTheDocument();
      expect(screen.getByText(/The coverage QC could not be loaded/)).toBeInTheDocument();
      expect(
        screen.getByText(/^Incomplete — the fetal-fraction estimate and the coverage QC could not be loaded/),
      ).toBeInTheDocument();
      // Neither reads as a finding: no estimate, or no target regions.
      expect(screen.queryByText(/No fetal-fraction estimate is available/)).not.toBeInTheDocument();
      expect(screen.queryByText(/No target regions were available/)).not.toBeInTheDocument();
      // The candidates that did load are still reported.
      expect(screen.getByText(/De novo in fetus \(1\)/)).toBeInTheDocument();
    });

    it('says what is stated of the pregnancy could not be loaded, on screen and in print', async () => {
      failing('/families/NIPT001/pregnancy?analysis=monogenic_nipt%3AZW1');
      const base = apiMock.get.getMockImplementation()!;
      apiMock.get.mockImplementation((url: string) =>
        url === '/families/NIPT001' ? Promise.resolve({ data: PREGNANCY_FAMILY }) : base(url),
      );
      renderPage();

      expect(await screen.findByText(/^Could not load what is stated of pregnancy ZW1/)).toBeInTheDocument();
      expect(screen.getByText(/^Incomplete — what is stated of the pregnancy could not be loaded/)).toBeInTheDocument();
    });

    // The locked candidates are what the sign-out freezes: a printout without them is not complete.
    it('says the diagnostic candidates could not be loaded, on screen and in print', async () => {
      failing();
      apiMock.diagnosticCandidates.mockRejectedValue(Object.assign(new Error('HTTP 500'), { response: { status: 500 } }));
      renderPage();

      const section = (await screen.findByText(/The diagnostic candidates could not be loaded/)).closest('section');
      expect(section).toHaveTextContent('This is not a report without candidates.');
      expect(section).not.toHaveClass('no-print');
      expect(screen.getByText(/^Incomplete — the diagnostic candidates could not be loaded/)).toBeInTheDocument();
    });

    it('reads the diagnostic candidates over the diagnostic panel, not the list’s panel or gene', async () => {
      failing();
      renderPage();
      await screen.findByRole('region', { name: 'Diagnostic candidates' });
      const [, config] = apiMock.diagnosticCandidates.mock.calls[0] as [string, { params: Record<string, string> }];
      // The default diagnostic-panel answer here names no panel: every variant, as the record reads it.
      expect(config.params).not.toHaveProperty('panel_id');
      expect(config.params).not.toHaveProperty('gene');
    });

    it('says the software version could not be loaded, on screen and in print, and retries it', async () => {
      failing();
      let versionFails = true;
      apiMock.version.mockImplementation(() =>
        versionFails
          ? Promise.reject(Object.assign(new Error('HTTP 500'), { response: { status: 500 } }))
          : Promise.resolve({ data: RUNNING_BUILD }),
      );
      renderPage();

      const footer = (await screen.findByText(/Report generated .* UTC/)).closest('footer') as HTMLElement;
      expect(
        await within(footer).findByText('CoGA — the version could not be loaded'),
      ).toBeInTheDocument();
      expect(
        screen.getByText(/^Incomplete — the software version could not be loaded/),
      ).toBeInTheDocument();

      versionFails = false;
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
  });

  // TF-15 §1: the version is "in every report footer" — the NIPT report had no footer.
  it('names the generation time, the running build and the device label in the report footer', async () => {
    apiMock.get.mockImplementation((url: string) =>
      url === '/families/NIPT001'
        ? Promise.resolve({
            data: { family_id: 'NIPT001', members: [], metadata: { analyses: ['monogenic_nipt'] } },
          })
        : Promise.resolve({ data: { family_id: 'NIPT001', total: 0, variants: [] } }),
    );
    renderPage();

    const footer = (await screen.findByText(/Report generated .* UTC/)).closest('footer') as HTMLElement;
    expect(await within(footer).findByText('CoGA 0.2.0 (0123456)')).toBeInTheDocument();
    expect(footer).toHaveTextContent('Software: CoGA 0.2.0 (0123456)');
    expect(footer).toHaveTextContent(
      'In-house IVD per IVDR Article 5(5) · Not CE-marked · For internal CMGG use only',
    );
    expect(footer).toHaveTextContent(
      'Manufacturer: Center for Medical Genetics, Ghent University Hospital, C. Heymanslaan 10, 9000 Ghent',
    );
    expect(screen.queryByText(/so this printout does not show the whole report/)).not.toBeInTheDocument();
  });

  // A NIPT report has no sign-out to stop on a partly imported family: the warning is what
  // keeps it from reading as complete, on screen and on paper.
  it('warns in its header that the import is incomplete, and prints the warning', async () => {
    apiMock.get.mockImplementation((url: string) =>
      url === '/families/NIPT001'
        ? Promise.resolve({
            data: {
              family_id: 'NIPT001',
              members: [],
              metadata: { analyses: ['monogenic_nipt'], ...INCOMPLETE_IMPORT_METADATA },
            },
          })
        : Promise.resolve({ data: { family_id: 'NIPT001', total: 0, variants: [] } }),
    );
    renderPage();

    const banner = await findImportIncompleteBanner();
    // In the header card, which prints with the report.
    expect(banner.closest('.report-header')).not.toBeNull();
    expect(banner.closest('.no-print')).toBeNull();
  });

  // A NIPT family whose candidate list answers with `variants`, and whose gene panel 1 is
  // `panel`; the URLs in `failing` answer with a server error.
  const serveReport = ({
    variants = {},
    panel = { id: 'panel-1', name: 'Cardiomyopathy', version: 3 },
    failing = [],
  }: {
    variants?: Record<string, unknown>;
    panel?: Record<string, unknown>;
    failing?: string[];
  }) =>
    apiMock.get.mockImplementation((url: string) => {
      if (failing.includes(url)) {
        return Promise.reject(Object.assign(new Error('HTTP 500'), { response: { status: 500 } }));
      }
      if (url === '/families/NIPT001') {
        return Promise.resolve({
          data: { family_id: 'NIPT001', members: [], metadata: { analyses: ['monogenic_nipt'] } },
        });
      }
      if (url === '/families/NIPT001/nipt/variants') {
        return Promise.resolve({ data: { family_id: 'NIPT001', total: 0, variants: [], ...variants } });
      }
      if (url === '/panels/panel-1') {
        return Promise.resolve({ data: panel });
      }
      return Promise.resolve({ data: {} });
    });

  // The report asks for one page of candidates, and the list behind it classifies only the
  // first variants of the scope: it printed the part it had as the whole.
  describe('when it lists fewer candidates than its scope holds', () => {
    const inGenomicOrder = [
      niptVariant('v1', 'SCN1A', 7, 'Paternal, transmitted', { chr: '2', start: 166_000_000 }),
      niptVariant('v2', 'ARID1B', 1, 'De novo in fetus', { chr: '6', start: 157_100_000 }),
      niptVariant('v3', 'CFTR', 2, 'Maternal het, not inherited', { chr: '7', start: 117_559_590 }),
    ];
    const statementParagraph = async () =>
      (await screen.findByText('This list is incomplete.')).closest('p') as HTMLElement;

    it('says how many it lists of how many, where the list stops and why, on screen and in print', async () => {
      serveReport({ variants: { total: 1234, variants: inGenomicOrder } });
      renderPage();

      expect(await statementParagraph()).toHaveTextContent(
        'This list is incomplete. It shows 3 of the 1,234 candidate variants in this scope: a report ' +
          'lists at most 500, in genomic order. The list stops at chr7:117,559,590. Narrow the scope ' +
          'with a gene panel or a gene on the NIPT page, then open the report again.',
      );
      // Followed by what every printout of the live report says: it is not the signed record.
      expect(
        screen.getByText(
          'Incomplete — this report lists 3 of the 1,234 candidate variants in its scope, so this ' +
            'printout does not show every candidate. Draft — this report has not been signed.',
        ),
      ).toHaveClass('print-only');
      expect(screen.getByText(/The candidate list is incomplete/).closest('section')).toHaveAttribute(
        'role',
        'alert',
      );
      expect(screen.getByText(/3 of the 1,234 classified candidate variants in its scope/)).toBeInTheDocument();
      // A group counts what it lists; an empty group does not say the scope has none.
      expect(screen.getByText('De novo in fetus (1 listed)')).toBeInTheDocument();
      expect(screen.getByText('Recessive / biallelic risk (0 listed)')).toBeInTheDocument();
      expect(screen.getByText('Other categories (1 listed)')).toBeInTheDocument();
      expect(screen.getByText('None among the listed variants.')).toBeInTheDocument();
      expect(screen.queryByText('No candidates in this group.')).not.toBeInTheDocument();
    });

    it.each([
      [
        'more of them than one report lists',
        { total: 812, total_is_estimated: true, count_limit: 5000 },
        'More than 5,000 variants matched this scope, and CoGA classifies at most 5,000 at once, in ' +
          'genomic order, so this scope holds at least 812 candidate variants. It shows 3 of them: a ' +
          'report lists at most 500.',
        'Incomplete — this report lists 3 of at least 812 candidate variants in its scope, so this ' +
          'printout does not show every candidate.',
      ],
      [
        'every one it classified listed',
        { total: 3, total_is_estimated: true, count_limit: 5000 },
        'More than 5,000 variants matched this scope, and CoGA classifies at most 5,000 at once, in ' +
          'genomic order.',
        'Incomplete — more variants matched the scope of this report than CoGA classifies at once, so ' +
          'this printout does not show every candidate.',
      ],
    ])('says when more variants matched than CoGA classifies, with %s', async (_case, page, why, printed) => {
      serveReport({ variants: { ...page, variants: inGenomicOrder } });
      renderPage();

      const statement = await statementParagraph();
      expect(statement).toHaveTextContent(why);
      expect(statement).toHaveTextContent('The list stops at chr7:117,559,590.');
      expect(screen.getByText(`${printed} Draft — this report has not been signed.`)).toHaveClass('print-only');
    });
  });

  // The NIPT analysis is signed out from this report into the family's signed record. This
  // live report is never that record: it says so on screen and at the top of every printout,
  // as the family's live report does (TF-06 H9).
  describe('beside the signed record', () => {
    const LATEST = {
      version: 2,
      analysis_type: 'monogenic_nipt',
      signed_out_by: 'lab-signer',
      signed_out_at: '2026-10-15T09:00:00Z',
      content_hash: 'hash-v2',
      report_code: '7KQM2X-2-4PHT',
    };
    const serveSigned = ({
      latest = LATEST,
      matches = true,
      listFails = false,
    }: { latest?: typeof LATEST | null; matches?: boolean; listFails?: boolean } = {}) => {
      serveReport({});
      const base = apiMock.get.getMockImplementation()!;
      apiMock.get.mockImplementation((url: string, config?: unknown) => {
        if (url === '/families/NIPT001/report/sign-outs') {
          return listFails
            ? Promise.reject(Object.assign(new Error('HTTP 500'), { response: { status: 500 } }))
            : Promise.resolve({
                data: {
                  family_id: 'NIPT001',
                  latest,
                  submissions: [], latest_per_analysis: latest ? [latest] : [],
                  signouts: latest ? [latest] : [],
                },
              });
        }
        if (url === '/families/NIPT001/report/sign-out-check') {
          return Promise.resolve({
            data: {
              family_id: 'NIPT001',
              version: latest?.version ?? null,
              content_hash: latest?.content_hash ?? null,
              matches,
              changed_sections: matches ? [] : ['nipt'],
              not_captured: [],
              checked_at: '2026-10-16T09:00:00Z',
            },
          });
        }
        return base(url, config);
      });
    };
    const signoutStatus = async () =>
      (await screen.findByText(/^This is the live report|^Draft: this NIPT analysis|^The sign-out record could not be loaded, so/)).closest(
        'section',
      ) as HTMLElement;

    it('says it is the live report, not the signed version, on screen and in print', async () => {
      serveSigned();
      renderPage('');

      const status = await signoutStatus();
      expect(status).toHaveTextContent('This is the live report, not signed version 2.');
      await waitFor(() => expect(status).toHaveTextContent('The family’s current data still matches it.'));
      expect(status).toHaveTextContent(
        'Signed version 2 (report code 7KQM2X-2-4PHT) was signed out by lab-signer on 2026-10-15 09:00 UTC: it holds the NIPT results.',
      );
      expect(within(status).getByRole('link', { name: 'View signed version 2' })).toHaveAttribute(
        'href',
        '/families/NIPT001/report?version=2',
      );
      expect(
        screen.getByText('Not the signed report — this is the live report. Print signed version 2 from its record.'),
      ).toHaveClass('print-only');
    });

    it('warns when the family’s analysis changed since the signed version', async () => {
      serveSigned({ matches: false });
      renderPage('');

      const status = await signoutStatus();
      await waitFor(() => expect(status).toHaveAttribute('role', 'alert'));
      expect(status).toHaveTextContent('Changed since sign-out: NIPT results.');
      expect(
        screen.getByText('Not the signed report — the content differs from signed version 2.'),
      ).toHaveClass('print-only');
    });

    it('is a draft before the analysis is signed out', async () => {
      serveSigned({ latest: null });
      renderPage('');

      expect(await signoutStatus()).toHaveTextContent(
        'Draft: this NIPT analysis has not been signed out. It is signed out from this report, into the family’s signed record.',
      );
      expect(screen.getByText('Draft — this report has not been signed.')).toHaveClass('print-only');
    });

    it('is not taken for signed or unsigned when the sign-out record cannot be loaded', async () => {
      serveSigned({ listFails: true });
      renderPage('');

      const status = await signoutStatus();
      expect(status).toHaveAttribute('role', 'alert');
      expect(status).toHaveTextContent('Do not treat this report as signed.');
      expect(
        screen.getByText('The sign-out record could not be loaded — do not use as the signed report.'),
      ).toHaveClass('print-only');
    });
  });

  // The NIPT analysis is signed out from this report, through the family sign-out, its gates and
  // report code: one signed record per analysis, which holds the NIPT results. The NIPT
  // page offers no sign-out: it links here.
  describe('signing the NIPT analysis out', () => {
    const LATEST = {
      version: 2,
      analysis_type: 'monogenic_nipt',
      signed_out_by: 'lab-signer',
      signed_out_at: '2026-10-15T09:00:00Z',
      content_hash: 'hash-v2',
      report_code: '7KQM2X-2-4PHT',
      outcome: { code: 'no_finding', label: 'No reportable finding in the fetus', contradicted_by: [], reason: null },
    };

    beforeEach(() => {
      apiMock.post.mockReset();
      referenceState.validated = true;
    });

    const serve = ({
      latest = null,
      changed = null,
      readOnly = false,
    }: {
      latest?: typeof LATEST | null;
      changed?: string[] | null;
      readOnly?: boolean;
    } = {}) => {
      serveReport({});
      const base = apiMock.get.getMockImplementation()!;
      apiMock.get.mockImplementation((url: string, config?: unknown) => {
        if (url === '/families/NIPT001') {
          return Promise.resolve({
            data: {
              family_id: 'NIPT001',
              members: [],
              metadata: { analyses: ['monogenic_nipt'] },
              read_only: readOnly,
              // A supervisor or higher signs out; a reader never (TF-06 H15).
              can_sign_out: !readOnly,
            },
          });
        }
        if (url === '/families/NIPT001/report/sign-outs') {
          return Promise.resolve({
            data: { family_id: 'NIPT001', latest, submissions: [], latest_per_analysis: latest ? [latest] : [], signouts: latest ? [latest] : [] },
          });
        }
        if (url === '/families/NIPT001/report/sign-out-check') {
          return Promise.resolve({
            data: {
              family_id: 'NIPT001',
              version: latest?.version ?? null,
              content_hash: latest?.content_hash ?? null,
              matches: !changed,
              changed_sections: changed ?? [],
              not_captured: [],
              checked_at: '2026-10-16T09:00:00Z',
            },
          });
        }
        return base(url, config);
      });
    };
    const signoutStatus = async () =>
      (await screen.findByText(/^This is the live report|^Draft: this NIPT analysis/)).closest('section') as HTMLElement;

    // Where a sign-out leads: the signed version, opened on the family's report page.
    const SignedVersionProbe = () => {
      const location = useLocation();
      const state = location.state as { signedOut?: { version?: number } } | null;
      return (
        <p>
          Report page {location.pathname}
          {location.search} (signed out as version {state?.signedOut?.version ?? 'none'})
        </p>
      );
    };

    const renderWithReport = () =>
      render(
        <QueryClientProvider client={createTestQueryClient()}>
          <MemoryRouter initialEntries={['/families/NIPT001/nipt/report']}>
            <Routes>
              <Route path="/families/:familyId/nipt/report" element={<FamilyNiptReportPage />} />
              <Route path="/families/:familyId/report" element={<SignedVersionProbe />} />
            </Routes>
          </MemoryRouter>
        </QueryClientProvider>,
      );

    it('signs out through the family sign-out, and opens the version it signed', async () => {
      serve();
      apiMock.post.mockResolvedValue({ data: { version: 1, report_code: '7KQM2X-1-B3HV' } });
      renderWithReport();

      const sign = await screen.findByRole('button', { name: 'Sign out NIPT analysis' });
      const status = await signoutStatus();
      expect(status).toHaveTextContent('Draft: this NIPT analysis has not been signed out.');
      expect(status).toHaveTextContent('The family has one signed record');
      fireEvent.click(sign);

      expect(await screen.findByText(/Report page \/families\/NIPT001\/report\?version=1/)).toHaveTextContent(
        '(signed out as version 1)',
      );
      expect(apiMock.post).toHaveBeenCalledWith('/families/NIPT001/report/sign-out', {
        acknowledge_drift: false,
        drift_acknowledgement_reason: undefined,
        acknowledge_qc: false,
        qc_acknowledgement_reason: undefined,
        acknowledge_import_incomplete: false,
        import_incomplete_acknowledgement_reason: undefined,
        acknowledge_package_source_change: false,
        package_source_change_acknowledgement_reason: undefined,
        acknowledge_unreviewed_findings: false,
        unreviewed_findings_acknowledgement_reason: undefined,
      });
    });

    it('signs out the monogenic NIPT of a family that holds the conventional NIPT too', async () => {
      // The owner's decision of 2026-11-19: each NIPT of the pregnancy is signed out on its own.
      // The conventional NIPT's version 3 is the family's newest; this report reads the monogenic
      // NIPT's version 2, and checks it.
      const MONOGENIC = { ...LATEST, version: 2, analysis_type: 'monogenic_nipt' };
      const CONVENTIONAL = { ...LATEST, version: 3, analysis_type: 'conventional_nipt', report_code: '7KQM2X-3-B3HV' };
      serveReport({});
      const base = apiMock.get.getMockImplementation()!;
      const checked: string[] = [];
      apiMock.get.mockImplementation((url: string, config?: unknown) => {
        if (url === '/families/NIPT001') {
          return Promise.resolve({
            data: {
              family_id: 'NIPT001',
              members: [],
              metadata: { analyses: ['conventional_nipt', 'monogenic_nipt'] },
              read_only: false,
              can_sign_out: true,
            },
          });
        }
        if (url === '/families/NIPT001/report/sign-outs') {
          return Promise.resolve({
            data: {
              family_id: 'NIPT001',
              latest: CONVENTIONAL,
              submissions: [], latest_per_analysis: [CONVENTIONAL, MONOGENIC],
              signouts: [CONVENTIONAL, MONOGENIC],
            },
          });
        }
        if (url.startsWith('/families/NIPT001/report/sign-out-check')) {
          checked.push(url);
          return Promise.resolve({
            data: {
              family_id: 'NIPT001',
              analysis_type: 'monogenic_nipt',
              version: 2,
              content_hash: 'hash-v2',
              matches: true,
              changed_sections: [],
              not_captured: [],
              checked_at: '2026-11-19T09:00:00Z',
            },
          });
        }
        return base(url, config);
      });
      apiMock.post.mockResolvedValue({ data: { version: 4, report_code: '7KQM2X-4-B3HV' } });
      renderWithReport();

      const status = await signoutStatus();
      expect(status).toHaveTextContent('This is the live report, not signed version 2.');
      expect(checked).toEqual(['/families/NIPT001/report/sign-out-check?analysis_type=monogenic_nipt']);
      fireEvent.click(await screen.findByRole('button', { name: 'Amend sign-out' }));
      expect(await screen.findByText(/Report page \/families\/NIPT001\/report\?version=4/)).toBeInTheDocument();
      expect(apiMock.post.mock.calls[0][1]).toMatchObject({ analysis_type: 'monogenic_nipt' });
    });

    it('asks for a reason when a NIPT quality check failed, and freezes it with the sign-out', async () => {
      serve();
      const concern =
        'Sample CFDNA1 (maternal plasma): male DNA (chrY at the autosomal level, chrX low): this sample cannot be maternal plasma.';
      apiMock.post
        .mockRejectedValueOnce({
          response: {
            status: 409,
            data: {
              detail: {
                gate: 'sample_qc',
                message:
                  'A NIPT quality check failed. Resolve each concern listed, or acknowledge them with a reason to sign out anyway.',
                qc_summary: { overall_status: 'pass', messages: [concern] },
                failed_checks: [],
                unverifiable_checks: [],
                nipt_failed_checks: [concern],
                warning_checks: [],
                concerns_fingerprint: '9'.repeat(64),
                concerns_changed: false,
              },
            },
          },
        })
        .mockResolvedValueOnce({ data: { version: 1 } });
      renderWithReport();

      fireEvent.click(await screen.findByRole('button', { name: 'Sign out NIPT analysis' }));
      const dialog = await screen.findByRole('dialog', { name: 'Sample-integrity QC acknowledgement required' });
      expect(dialog).toHaveTextContent('A NIPT quality check failed');
      expect(within(dialog).getByText(concern)).toBeInTheDocument();
      fireEvent.change(within(dialog).getByLabelText(/Reason for signing out despite the QC concern/), {
        target: { value: 'Plasma re-drawn; identity confirmed.' },
      });
      fireEvent.click(within(dialog).getByRole('button', { name: 'Sign out anyway' }));

      expect(await screen.findByText(/Report page \/families\/NIPT001\/report\?version=1/)).toBeInTheDocument();
      // With the fingerprint of the concerns the dialog showed, which it covers.
      expect(apiMock.post).toHaveBeenLastCalledWith(
        '/families/NIPT001/report/sign-out',
        expect.objectContaining({
          acknowledge_qc: true,
          qc_acknowledgement_reason: 'Plasma re-drawn; identity confirmed.',
          qc_concerns_fingerprint: '9'.repeat(64),
        }),
      );
    });

    it('lists the NIPT checks as they are now when another failed after the dialog listed them', async () => {
      // The reason was written for the plasma's check; the fetal-sex check failed before it was
      // sent. The sign-out is refused with the checks as they are now, which the dialog lists
      // for a fresh reason: the first one does not cover a check it was not written for.
      serve();
      const plasma =
        'Sample CFDNA1 (maternal plasma): male DNA (chrY at the autosomal level, chrX low): this sample cannot be maternal plasma.';
      const fetalSex = 'NIPT fetal sex: the two signals disagree.';
      const refusal = (checks: string[], fingerprint: string, changed: boolean) => ({
        response: {
          status: 409,
          data: {
            detail: {
              gate: 'sample_qc',
              message:
                'A NIPT quality check failed. Resolve each concern listed, or acknowledge them with a reason to sign out anyway.',
              qc_summary: { overall_status: 'pass', messages: checks },
              failed_checks: [],
              unverifiable_checks: [],
              nipt_failed_checks: checks,
              warning_checks: [],
              concerns_fingerprint: fingerprint,
              concerns_changed: changed,
            },
          },
        },
      });
      const posts: Array<Record<string, unknown>> = [];
      apiMock.post.mockImplementation((_url: string, body: Record<string, unknown>) => {
        posts.push(body);
        if (posts.length === 1) return Promise.reject(refusal([plasma], '9'.repeat(64), false));
        if (posts.length === 2) return Promise.reject(refusal([fetalSex, plasma], '8'.repeat(64), true));
        return Promise.resolve({ data: { version: 1 } });
      });
      renderWithReport();

      fireEvent.click(await screen.findByRole('button', { name: 'Sign out NIPT analysis' }));
      const dialog = await screen.findByRole('dialog', { name: 'Sample-integrity QC acknowledgement required' });
      const reason = () => within(dialog).getByLabelText(/Reason for signing out despite the QC concern/);
      fireEvent.change(reason(), { target: { value: 'Plasma re-drawn; identity confirmed.' } });
      fireEvent.click(within(dialog).getByRole('button', { name: 'Sign out anyway' }));

      expect(await within(dialog).findByRole('alert')).toHaveTextContent(
        'Nothing was signed out: the concerns changed after this dialog listed them.',
      );
      expect(
        within(within(dialog).getByRole('list', { name: 'NIPT quality checks that failed' }))
          .getAllByRole('listitem')
          .map((item) => item.textContent),
      ).toEqual([fetalSex, plasma]);
      expect(reason()).toHaveValue('');
      expect(screen.queryByText(/Report page \/families\/NIPT001/)).not.toBeInTheDocument();

      fireEvent.change(reason(), { target: { value: 'Plasma re-drawn; fetal sex read from the scan.' } });
      fireEvent.click(within(dialog).getByRole('button', { name: 'Sign out anyway' }));
      expect(await screen.findByText(/Report page \/families\/NIPT001\/report\?version=1/)).toBeInTheDocument();
      // No fingerprint before a dialog showed concerns, then the one each dialog showed.
      expect(posts.map((body) => body.qc_concerns_fingerprint)).toEqual([undefined, '9'.repeat(64), '8'.repeat(64)]);
      expect(posts[2]).toMatchObject({
        acknowledge_qc: true,
        qc_acknowledgement_reason: 'Plasma re-drawn; fetal sex read from the scan.',
      });
    });

    it('lists the checks that could not run beside the failures, each group under its heading', async () => {
      // The mother's sex check failed and the maternal plasma is male DNA, while the paternity
      // and the maternal lineage could not run. The dialog listed the failures and the
      // paternity (`qc_summary`), but not the maternal lineage, which the 409 names among the
      // checks that could not run: the reason written there might not cover it. Each group the
      // 409 names is listed under its heading, before the reason.
      serve();
      const motherFailed =
        'Sample MOTHER1: recorded female but genotypes indicate male (1.0% chrX het over 500 sites) — possible sample swap or mislabel.';
      const paternity =
        'Sample FATHER1 (father): too few paternal-informative sites (3 homozygous, 0 het) to assess paternity.';
      const lineage =
        'NIPT maternal lineage could not be verified (too few maternal-informative sites) — possible wrong mother.';
      const plasma =
        'Sample CFDNA1 (maternal plasma): male DNA (chrY at the autosomal level, chrX low): this sample cannot be maternal plasma.';
      const fetalSex =
        'Fetal sex indeterminate — too few informative paternal-X sites (0 paternal-X transmitted, 0 absent of 0 sites).';
      apiMock.post
        .mockRejectedValueOnce({
          response: {
            status: 409,
            data: {
              detail: {
                gate: 'sample_qc',
                message:
                  "Sample-integrity QC status is 'fail' (possible sample or pedigree swap — TF-06 H4). A sample-integrity check that confirms the pedigree or a sample's identity could not run. A sample swap can present as missing data rather than a mismatch. A NIPT quality check failed. Resolve each concern listed, or acknowledge them with a reason to sign out anyway.",
                qc_summary: {
                  overall_status: 'fail',
                  messages: [motherFailed, paternity, fetalSex, plasma],
                },
                failed_checks: [motherFailed],
                unverifiable_checks: [paternity, lineage],
                nipt_failed_checks: [plasma],
                warning_checks: [fetalSex],
              },
            },
          },
        })
        .mockResolvedValueOnce({ data: { version: 1 } });
      renderWithReport();

      fireEvent.click(await screen.findByRole('button', { name: 'Sign out NIPT analysis' }));
      const dialog = await screen.findByRole('dialog', { name: 'Sample-integrity QC acknowledgement required' });
      expect(within(dialog).getByText(lineage)).toBeInTheDocument();
      const group = (name: string) =>
        within(within(dialog).getByRole('list', { name }))
          .getAllByRole('listitem')
          .map((item) => item.textContent);
      expect(group('Sample QC checks that failed')).toEqual([motherFailed]);
      expect(group('Checks that could not run')).toEqual([paternity, lineage]);
      expect(group('NIPT quality checks that failed')).toEqual([plasma]);
      expect(group('Warnings, which do not stop the sign-out on their own')).toEqual([fetalSex]);
      // Each concern once, the paternity among the checks that could not run only.
      expect(within(dialog).getAllByRole('listitem')).toHaveLength(5);
      const reason = within(dialog).getByLabelText(
        'Reason for signing out despite the QC concerns listed (required)',
      );
      for (const list of within(dialog).getAllByRole('list')) {
        expect(list.compareDocumentPosition(reason) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      }
      fireEvent.change(reason, { target: { value: 'Samples re-drawn and re-run; identities confirmed.' } });
      fireEvent.click(within(dialog).getByRole('button', { name: 'Sign out anyway' }));

      expect(await screen.findByText(/Report page \/families\/NIPT001\/report\?version=1/)).toBeInTheDocument();
      expect(apiMock.post).toHaveBeenLastCalledWith(
        '/families/NIPT001/report/sign-out',
        expect.objectContaining({
          acknowledge_qc: true,
          qc_acknowledgement_reason: 'Samples re-drawn and re-run; identities confirmed.',
        }),
      );
    });

    it('names the latest signed version, its report code, and what changed since', async () => {
      serve({ latest: LATEST, changed: ['nipt'] });
      renderWithReport();

      expect(await screen.findByRole('button', { name: 'Amend sign-out' })).toBeEnabled();
      const status = await signoutStatus();
      await waitFor(() => expect(status).toHaveTextContent('Changed since sign-out: NIPT results.'));
      expect(status).toHaveTextContent(
        'Signed version 2 (report code 7KQM2X-2-4PHT) was signed out by lab-signer on 2026-10-15 09:00 UTC: it holds the NIPT results. ' +
          'Outcome: No reportable finding in the fetus.',
      );
      expect(within(status).getByRole('link', { name: 'View signed version 2' })).toHaveAttribute(
        'href',
        '/families/NIPT001/report?version=2',
      );
    });

    // A reader in the family's project reads the NIPT report and whether it was signed
    // out, but signs nothing out: the button is disabled with the reason the report page gives.
    it('offers a reader no sign-out, says why, and sends none', async () => {
      serve({ readOnly: true });
      renderWithReport();

      const sign = await screen.findByRole('button', { name: 'Sign out NIPT analysis' });
      await waitFor(() => expect(sign).toBeDisabled());
      expect(sign).toHaveAttribute('title', READ_ONLY_HINT);
      fireEvent.click(sign);
      expect(await signoutStatus()).toHaveTextContent('Draft: this NIPT analysis has not been signed out.');
      expect(apiMock.post).not.toHaveBeenCalled();
    });

    it('offers no sign-out off the validated assembly scope', async () => {
      referenceState.validated = false;
      serve();
      renderWithReport();

      const sign = await screen.findByRole('button', { name: 'Sign out NIPT analysis' });
      await waitFor(() => expect(sign).toBeDisabled());
      expect(sign).toHaveAttribute('title', 'Not validated for clinical use — this analysis cannot be signed out');
    });
  });

  // The report applies only the gene panel and the gene of the NIPT page's search; it did
  // not say so, nor name them.
  describe('its scope', () => {
    it.each([
      ['?panel_id=panel-1', 'Gene panel Cardiomyopathy (version 3).'],
      ['?gene=MYH7,TNNT2', 'Genes MYH7 and TNNT2.'],
      [
        '?panel_id=panel-1&gene=MYH7',
        'Gene panel Cardiomyopathy (version 3) and gene MYH7: a variant is listed when it matches both.',
      ],
      ['', 'No gene panel or gene was chosen: the report covers every variant of the family.'],
    ])('names the gene panel and the genes it applies (%s)', async (search, scope) => {
      serveReport({});
      renderPage(search);

      expect(await screen.findByText(scope)).toBeInTheDocument();
      expect(screen.getByText(/No other filter of the NIPT page applies/)).toHaveTextContent(
        'except the sites on the recurrent-artifact list of the assay',
      );
      if (!search.includes('panel_id')) {
        expect(apiMock.get.mock.calls.some(([url]) => String(url).startsWith('/panels'))).toBe(false);
      }
    });

    it('asks for the candidates with the gene panel and the gene, and no other filter', async () => {
      serveReport({});
      renderPage('?panel_id=panel-1&gene=MYH7&project_id=P1&category=1&max_gnomad_af=0.01');

      await screen.findByText(/No other filter of the NIPT page applies/);
      const variantRequests = apiMock.get.mock.calls.filter(
        ([url]) => url === '/families/NIPT001/nipt/variants',
      );
      expect(variantRequests.map(([, config]) => config.params)).toEqual([
        { page: 1, page_size: 500, panel_id: 'panel-1', gene: 'MYH7' },
      ]);
    });

    it('says the name of the gene panel could not be loaded, on screen and in print, and retries it', async () => {
      serveReport({ failing: ['/panels/panel-1'] });
      renderPage();

      expect(await screen.findByText('Gene panel panel-1 (its name could not be loaded).')).toBeInTheDocument();
      expect(
        screen.getByText(/^Incomplete — the name of the gene panel could not be loaded/),
      ).toHaveClass('print-only');

      serveReport({});
      fireEvent.click(
        within(screen.getByText(/Parts of this report could not be loaded/).closest('section')!).getByRole(
          'button',
          { name: 'Retry' },
        ),
      );

      expect(await screen.findByText('Gene panel Cardiomyopathy (version 3).')).toBeInTheDocument();
      expect(screen.queryByText(/its name could not be loaded/)).not.toBeInTheDocument();
    });
  });
});
