import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import FamilyNiptPage from '../FamilyNiptPage';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { renderFamilyRoute } from '../../../test/familyRoute';
import {
  INCOMPLETE_IMPORT_METADATA,
  findAssemblyScopeBanner,
  findImportIncompleteBanner,
  offScopeProject,
} from '../../../test/familyPageBanners';
import { factText } from '../../../test/factText';
import { NOT_STATED, aPregnancy } from '../../../test/pregnancy';

const apiMock = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
}));

vi.mock('../../../lib/api', () => ({
  default: apiMock,
}));

const FETAL_FRACTION = {
  ff: 0.1,
  ff_computed: 0.1,
  ff_median: 0.1,
  ci_low: 0.095,
  ci_high: 0.105,
  n_sites: 40,
  method: 'category7_pooled',
  low_confidence: false,
};

// A variant whose allele no other cfDNA sample of the assay carries.
const NO_RECURRENCE = {
  other_samples: 20,
  carriers: 0,
  maternal: 0,
  paternal_low_vaf: 0,
  unexplained_low_vaf: 0,
  unexplained_median_vaf: null,
  protection: null,
};

const renderPage = (familyId: string) => {
  const queryClient = createTestQueryClient();
  return renderFamilyRoute('/families/:familyId/nipt', `/families/${familyId}/nipt`, <FamilyNiptPage />, queryClient);
};

describe('FamilyNiptPage', () => {
  it('renders the fetal fraction, funnel, categories, and classified variants', async () => {
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/NIPT001') {
        return Promise.resolve({
          data: {
            family_id: 'NIPT001',
            requests: [], requested_panels: [],
            members: [],
            metadata: { analyses: ['monogenic_nipt'] },
          },
        });
      }
      if (url === '/families/NIPT001/nipt/summary') {
        return Promise.resolve({
          data: {
            family_id: 'NIPT001',
            fetal_fraction: FETAL_FRACTION,
            category_counts: { '1': 1, '3': 2, '7': 40 },
            filter_counts: { total_in: 100, failed_quality: 5, failed_artifact: 3, passed: 92 },
          },
        });
      }
      if (url === '/families/NIPT001/nipt/coverage') {
        return Promise.resolve({
          data: {
            family_id: 'NIPT001',
            overall_median_on_target: 120,
            target_region_count: 2,
            per_region: [
              {
                label: 'BRCA1',
                chr: '17',
                start: 100,
                end: 200,
                median_coverage: 118,
                covered_bases: 100,
                target_bases: 100,
              },
              {
                label: 'ARID1B',
                chr: '6',
                start: 100,
                end: 200,
                median_coverage: 8,
                covered_bases: 100,
                target_bases: 100,
              },
            ],
            min_depth: 20,
            min_covered_fraction: 0.9,
            low_coverage_regions: [
              {
                label: 'ARID1B',
                chr: '6',
                median_coverage: 8,
                covered_fraction: 1.0,
                reason: 'low_depth',
              },
            ],
            // A track of the plasma's the check did not read as depth, and why.
            coverage_notes: [
              'CFDNA1: the WisecondorX coverage holds log2 ratios, not read depth; it is not read as depth.',
            ],
          },
        });
      }
      if (url === '/panels') {
        return Promise.resolve({
          data: [{ id: 'panel-1', name: 'Intellectual disability' }],
        });
      }
      if (url === '/families/NIPT001/small-variant-tags') {
        return Promise.resolve({ data: [] });
      }
      if (url === '/families/NIPT001/small-variant-filter-presets') {
        return Promise.resolve({ data: [] });
      }
      if (url === '/families/NIPT001/nipt/variants') {
        // The endpoint now returns the full small-variant payload plus a `nipt`
        // classification block, so the page renders it via SmallVariantResults.
        return Promise.resolve({
          data: {
            family_id: 'NIPT001',
            total: 1,
            fetal_fraction: FETAL_FRACTION,
            variants: [
              {
                id: '1-100-A-G',
                chr: '1',
                start: 100,
                end: 100,
                type: 'SNV',
                ref: 'A',
                alt: 'G',
                gene: 'BRCA1',
                impact: 'HIGH',
                effect: 'missense_variant',
                genotypes: [],
                nipt: {
                  category: 7,
                  category_label: 'paternal, transmitted to fetus',
                  maternal_state: 'hom_ref',
                  fetal_inheritance: 'paternal_transmitted',
                  expected_vaf: 0.05,
                  observed_vaf: 0.05,
                  confidence: 0.97,
                  flags: [],
                  recurrence: {
                    other_samples: 20,
                    carriers: 6,
                    maternal: 2,
                    paternal_low_vaf: 1,
                    unexplained_low_vaf: 3,
                    unexplained_median_vaf: 0.012,
                    protection: null,
                  },
                },
              },
            ],
          },
        });
      }
      return Promise.resolve({ data: {} });
    });

    renderPage('NIPT001');

    // SV-style header: "Family <id>" with the Monogenic NIPT kicker.
    expect(
      await screen.findByRole('heading', { name: /family NIPT001/i }),
    ).toBeInTheDocument();

    // Fetal fraction + filter funnel are folded into the header summary badges.
    expect(await screen.findByText(factText('Fetal fraction 10.0%'))).toBeInTheDocument();
    expect(screen.getByText(factText('Analysed 92'))).toBeInTheDocument();

    // The reused small-variant filter form's gene-panel select and the NIPT
    // Categories section (replacing the genotype/inheritance subsection) are
    // present, with per-category counts sourced from the summary.
    expect(screen.getByLabelText('Quick gene panel')).toBeInTheDocument();
    expect(screen.getByText(/7 — Paternal, transmitted/)).toBeInTheDocument();
    // NIPT built-in presets + custom-save chrome are present (like the SV page).
    expect(screen.getByRole('option', { name: 'De novo' })).toBeInTheDocument();
    expect(
      screen.getByRole('option', { name: 'Recessive (both parents carrier)' }),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Save current' })).toBeInTheDocument();

    // On-target coverage comes from the coverage query.
    expect(await screen.findByText('120x')).toBeInTheDocument();
    expect(screen.getByText('On-target coverage')).toBeInTheDocument();

    // The coverage QC counts the panel genes below the depth threshold; the coverage page
    // the link opens names them.
    expect(screen.getByText(/1 of 2 panel genes below QC/)).toHaveAttribute('role', 'status');
    expect(screen.queryByText(/ARID1B/)).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Coverage details' })).toHaveAttribute(
      'href',
      '/families/NIPT001/nipt/coverage',
    );
    // Each of the plasma's coverage tracks the check did not read as depth is named, with why.
    expect(screen.getByRole('note', { name: 'Coverage tracks not read as depth' })).toHaveTextContent(
      'CFDNA1: the WisecondorX coverage holds log2 ratios, not read depth; it is not read as depth.',
    );

    // The variant renders through the reused small-variant card (≤100 results →
    // cards view), with the NIPT classification block layered on. (BRCA1 appears
    // in the gene link and external-resource links, hence findAllByText.)
    expect((await screen.findAllByText('BRCA1')).length).toBeGreaterThan(0);
    expect(screen.getByText(/paternal, transmitted to fetus/)).toBeInTheDocument();
    expect(screen.getByText('Category 7')).toBeInTheDocument();
    // How the allele recurs in the assay's other cfDNA samples.
    expect(
      screen.getByText(
        "unexplained low-VAF in 3 of 20 other cfDNA samples (median 1.2%) · father's allele in 1 · maternal in 2",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText('Page 1 of 1')).toBeInTheDocument();
    // Every variant of the search was classified, so nothing says the list stops short.
    expect(screen.queryByText(/than CoGA classifies at once/)).not.toBeInTheDocument();

    // The filter categories open collapsed, behind the "Advanced filters" toggle, as on the
    // small-variant page.
    const advanced = screen.getByRole('button', { name: /Advanced filters/ });
    expect(advanced).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('checkbox', { name: /7 — Paternal, transmitted/ })).not.toBeInTheDocument();
    fireEvent.click(advanced);

    // A category tick survives "Apply filters" (it round-trips through the URL rather
    // than being cleared by the URL-sync effect).
    const cat7 = screen.getByRole('checkbox', { name: /7 — Paternal, transmitted/ });
    expect(cat7).not.toBeChecked();
    fireEvent.click(cat7);
    fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));
    await waitFor(() =>
      expect(screen.getByRole('checkbox', { name: /7 — Paternal, transmitted/ })).toBeChecked(),
    );

    // Picking an inheritance view clears the ticks (the view reads the fetal inheritance
    // itself) and offers the view's own control.
    fireEvent.change(screen.getByLabelText('NIPT inheritance preset'), {
      target: { value: 'paternal_dominant' },
    });
    await waitFor(() =>
      expect(screen.getByRole('checkbox', { name: /7 — Paternal, transmitted/ })).not.toBeChecked(),
    );
    expect(screen.getByRole('checkbox', { name: /Also list the alleles the fetus did not inherit/ })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('NIPT inheritance preset'), { target: { value: 'de_novo' } });
    expect(await screen.findByLabelText('Lowest de novo priority')).toBeInTheDocument();
  });

  // A fresh open (no search in the URL) lists the de novo candidates: the De novo preset.
  it('opens on the De novo preset, on the Mendeliome, without ClinVar benign or likely benign', async () => {
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/NIPT001') {
        return Promise.resolve({
          data: {
            family_id: 'NIPT001',
            requests: [], requested_panels: [],
            members: [
              { sample_id: 'CFDNA', role: 'proband', active: true },
              { sample_id: 'FATHER', role: 'father', active: true },
            ],
            metadata: { analyses: ['monogenic_nipt'] },
          },
        });
      }
      if (url === '/families/NIPT001/nipt/variants') {
        return Promise.resolve({
          data: { family_id: 'NIPT001', total: 0, fetal_fraction: FETAL_FRACTION, variants: [] },
        });
      }
      if (url === '/panels') {
        return Promise.resolve({
          data: [
            { id: 'panel-cardio', name: 'Cardiomyopathy', source: 'panelapp' },
            { id: 'panel-mendeliome', name: 'Mendeliome', source: 'mendeliome' },
          ],
        });
      }
      if (url.endsWith('/small-variant-tags') || url.endsWith('-presets')) {
        return Promise.resolve({ data: [] });
      }
      return Promise.resolve({ data: {} });
    });

    renderPage('NIPT001');

    await waitFor(() =>
      expect(
        apiMock.get.mock.calls.some(
          ([url, config]) =>
            url === '/families/NIPT001/nipt/variants' && config?.params?.inheritance === 'de_novo',
        ),
      ).toBe(true),
    );
    const variantCalls = apiMock.get.mock.calls.filter(
      ([url]) => url === '/families/NIPT001/nipt/variants',
    );
    // No unfiltered search goes out before the preset applies.
    expect(variantCalls.every(([, config]) => config?.params?.inheritance === 'de_novo')).toBe(true);
    const { params } = variantCalls[0][1];
    expect(params.impact).toEqual(['HIGH', 'MODERATE']);
    expect(params.clinvar_pathogenic_override).toBe(true);
    // As the small-variant page opens: on the Mendeliome, ClinVar benign and likely benign left out.
    expect(variantCalls.every(([, config]) => config?.params?.panel_id === 'panel-mendeliome')).toBe(true);
    expect(params.exclude_clinvar).toEqual(['Benign', 'Likely benign']);
    expect(screen.getByLabelText('NIPT inheritance preset')).toHaveValue('de_novo');
    // Named in the preset window as the active filter, marked default, as the small-variant page names its own.
    const active = (await screen.findByText('De novo, Mendeliome panel')).closest('p') as HTMLElement;
    expect(active).toHaveTextContent('Active filter: De novo, Mendeliome paneldefault');
  });

  // The list classifies the first variants of the search, in genomic order, up to a limit.
  // Past it, the list stopped part-way through the genome and read as complete.
  it('says when the list stops at the classification limit, and what a typed gene name was read as', async () => {
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/NIPT001') {
        return Promise.resolve({
          data: { family_id: 'NIPT001', requests: [], requested_panels: [], members: [], metadata: { analyses: ['monogenic_nipt'] } },
        });
      }
      if (url === '/families/NIPT001/nipt/variants') {
        return Promise.resolve({
          data: {
            family_id: 'NIPT001',
            total: 1,
            total_is_estimated: true,
            count_limit: 5000,
            gene_name_notes: [{ text: 'BRCC1 is another name of BRCA1: the search reads BRCA1.', warning: false }],
            fetal_fraction: FETAL_FRACTION,
            variants: [
              {
                id: '1-100-A-G',
                chr: '1',
                start: 100,
                end: 100,
                type: 'SNV',
                ref: 'A',
                alt: 'G',
                gene: 'BRCA1',
                genotypes: [],
                nipt: {
                  category: 7,
                  category_label: 'paternal, transmitted to fetus',
                  maternal_state: 'hom_ref',
                  fetal_inheritance: 'paternal_transmitted',
                  expected_vaf: 0.05,
                  observed_vaf: 0.05,
                  confidence: 0.97,
                  flags: [],
                  recurrence: NO_RECURRENCE,
                },
              },
            ],
          },
        });
      }
      return Promise.resolve({ data: [] });
    });

    renderPage('NIPT001');

    expect(
      await screen.findByText(
        'More variants matched this search than CoGA classifies at once (5,000), so the list ' +
          'stops part-way through the genome and its count is a lower bound. Narrow the search ' +
          'with a gene panel, a gene or a region.',
      ),
    ).toHaveAttribute('role', 'status');
    expect(screen.getByRole('note', { name: 'Gene names read' })).toHaveTextContent('the search reads BRCA1');
  });

  // The file holds the list the page shows: the NIPT export, with the list's own search.
  it('downloads the list as CSV from the NIPT export, with the search the list read', async () => {
    const createObjectURL = vi.fn(() => 'blob:nipt-variants');
    const revokeObjectURL = vi.fn();
    const original = { createObjectURL: window.URL.createObjectURL, revokeObjectURL: window.URL.revokeObjectURL };
    Object.assign(window.URL, { createObjectURL, revokeObjectURL });
    const saved: string[] = [];
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      saved.push(this.download);
    });
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/NIPT001') {
        return Promise.resolve({
          data: {
            family_id: 'NIPT001',
            requests: [], requested_panels: [],
            members: [
              { sample_id: 'CFDNA', role: 'proband', active: true },
              { sample_id: 'FATHER', role: 'father', active: true },
            ],
            metadata: { analyses: ['monogenic_nipt'] },
          },
        });
      }
      if (url === '/families/NIPT001/nipt/variants') {
        return Promise.resolve({
          data: {
            family_id: 'NIPT001',
            total: 1,
            fetal_fraction: FETAL_FRACTION,
            variants: [
              {
                id: '1-100-A-G',
                chr: '1',
                start: 100,
                end: 100,
                type: 'SNV',
                ref: 'A',
                alt: 'G',
                gene: 'BRCA1',
                genotypes: [],
                nipt: {
                  category: 7,
                  category_label: 'paternal, transmitted to fetus',
                  maternal_state: 'hom_ref',
                  fetal_inheritance: 'paternal_transmitted',
                  expected_vaf: 0.05,
                  observed_vaf: 0.05,
                  confidence: 0.97,
                  flags: [],
                  recurrence: NO_RECURRENCE,
                },
              },
            ],
          },
        });
      }
      if (url.startsWith('/families/NIPT001/nipt/variants/export?')) {
        // The search behind the file stopped at the classification limit.
        return Promise.resolve({
          data: 'Chromosome\n1\n',
          headers: {
            'x-coga-export-truncated': 'true',
            'x-coga-export-truncated-reason': 'candidate-limit',
            'x-coga-export-rows': '1',
            'x-coga-export-limit': '5000',
          },
        });
      }
      if (url === '/panels') {
        return Promise.resolve({ data: [{ id: 'panel-mendeliome', name: 'Mendeliome', source: 'mendeliome' }] });
      }
      return Promise.resolve({ data: [] });
    });

    try {
      renderPage('NIPT001');

      fireEvent.click(await screen.findByRole('button', { name: 'Download CSV' }));

      await waitFor(() => expect(saved).toEqual(['family-NIPT001-nipt-variants-TRUNCATED-partial-search.csv']));
      const listed = apiMock.get.mock.calls.filter(([url]) => url === '/families/NIPT001/nipt/variants').at(-1);
      const [exportUrl, exportConfig] = apiMock.get.mock.calls.find(([url]) =>
        String(url).startsWith('/families/NIPT001/nipt/variants/export?'),
      ) as [string, { responseType?: string }];
      expect(exportConfig).toEqual({ responseType: 'blob' });
      const exported = new URLSearchParams(exportUrl.split('?')[1]);
      // Every parameter of the list's search, and none of its paging.
      const search: Record<string, unknown> = Object.fromEntries(
        Object.entries(listed?.[1]?.params ?? {}).filter(([key]) => key !== 'page' && key !== 'page_size'),
      );
      expect(search.inheritance).toBe('de_novo');
      expect(search.exclude_clinvar).toEqual(['Benign', 'Likely benign']);
      Object.entries(search).forEach(([key, value]) =>
        expect(exported.getAll(key), key).toEqual(Array.isArray(value) ? value.map(String) : [String(value)]),
      );
      expect([...new Set(exported.keys())].sort()).toEqual(Object.keys(search).sort());
      // A file cut at the limit is said to be incomplete.
      expect(await screen.findByRole('alert')).toHaveTextContent(
        'The search behind this export read only part of the callset',
      );
    } finally {
      click.mockRestore();
      Object.assign(window.URL, original);
    }
  });

  // The genotypes read the plasma and the father as the analysis read them: the fetus has no
  // sample, the plasma's GT is no genotype, and the father's call can sit on another record.
  it("shows the plasma's and the father's reads as the analysis read them, without the fetus", async () => {
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/NIPT001') {
        return Promise.resolve({
          data: {
            family_id: 'NIPT001',
            requests: [], requested_panels: [],
            members: [
              { sample_id: 'EMB1', role: 'proband', sex: 'male', active: true },
              { sample_id: 'FATHER1', role: 'father', sex: 'male', active: true },
              { sample_id: 'MOTHER', role: 'mother', sex: 'female', active: true },
            ],
            metadata: { analyses: ['monogenic_nipt'] },
          },
        });
      }
      if (url === '/families/NIPT001/nipt/variants') {
        return Promise.resolve({
          data: {
            family_id: 'NIPT001',
            // The plasma is held by the mother's sample.
            trio: { cfdna_sample_id: 'MOTHER', father_sample_id: 'FATHER1', fetus_sample_ids: ['EMB1'] },
            total: 1,
            fetal_fraction: FETAL_FRACTION,
            variants: [
              {
                id: '1-100-TG-CA',
                chr: '1',
                start: 100,
                end: 101,
                type: 'MNV',
                ref: 'TG',
                alt: 'CA',
                gene: 'GENEA',
                // The variant's own record: the plasma's call (under the mother's sample), none of
                // the father's, whose VCF writes the allele as its two SNVs.
                genotypes: [{ sample: 'MOTHER', gt: '0/1', dp: 2086, ad: [957, 1129], af: [0.54] }],
                nipt: {
                  category: 4,
                  category_label: 'maternal het, inherited (hom fetus)',
                  maternal_state: 'het',
                  fetal_inheritance: 'maternal_inherited_hom',
                  expected_vaf: 0.561,
                  observed_vaf: 0.541,
                  confidence: 0.6,
                  flags: ['father_call_other_representation'],
                  cf_alt_reads: 1129,
                  cf_depth: 2086,
                  father_state: 'het',
                  father_vaf: 0.488,
                  father_depth: 299,
                  father_alt_reads: 146,
                  father_call_variant_id: '1-101-G-A',
                  recurrence: NO_RECURRENCE,
                },
              },
            ],
          },
        });
      }
      if (url === '/panels') {
        return Promise.resolve({ data: [{ id: 'panel-mendeliome', name: 'Mendeliome', source: 'mendeliome' }] });
      }
      if (url.endsWith('/small-variant-tags') || url.endsWith('-presets')) {
        return Promise.resolve({ data: [] });
      }
      return Promise.resolve({ data: {} });
    });

    renderPage('NIPT001');

    const grid = (await screen.findByText('Genotypes')).closest('section') as HTMLElement;
    expect(within(grid).getByText('Call')).toBeInTheDocument();
    expect(within(grid).queryByText('GT')).not.toBeInTheDocument();
    // No row for the fetus, which has no sample.
    expect(within(grid).queryByText('EMB1')).not.toBeInTheDocument();
    const plasma = within(grid).getByText('MOTHER').closest('.variant-card-gtline') as HTMLElement;
    expect(plasma).toHaveTextContent('plasma (cfDNA)');
    expect(plasma).toHaveTextContent('mixture');
    expect(plasma).not.toHaveTextContent('0/1');
    // The reads behind each AF show on hover of it.
    fireEvent.mouseEnter(within(plasma).getByText('0.54'));
    expect(screen.getByRole('tooltip')).toHaveTextContent('957,1129');
    fireEvent.mouseLeave(within(plasma).getByText('0.54'));
    // The father's call, read off another record, with the record named under his row.
    const father = within(grid).getByText('FATHER1').closest('.variant-card-gtline') as HTMLElement;
    expect(father).toHaveTextContent('het');
    expect(father).not.toHaveTextContent('153,146');
    fireEvent.mouseEnter(within(father).getByText('0.49'));
    expect(screen.getByRole('tooltip')).toHaveTextContent('153,146');
    fireEvent.mouseLeave(within(father).getByText('0.49'));
    expect(
      within(grid).getByText('Read from his call on 1-101-G-A: his VCF writes this allele another way.'),
    ).toBeInTheDocument();
  });

  it("shows each variant's ClinVar in CoGA's release the analysis read, and suggests PP5 from it", async () => {
    // The page serves each variant's ClinVar from CoGA's release the analysis read: the card
    // shows it as its one ClinVar chip, and the ACMG evaluation reads it.
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/NIPT001') {
        return Promise.resolve({
          data: { family_id: 'NIPT001', requests: [], requested_panels: [], members: [], metadata: { analyses: ['monogenic_nipt'] } },
        });
      }
      if (url === '/families/NIPT001/nipt/variants') {
        return Promise.resolve({
          data: {
            family_id: 'NIPT001',
            total: 1,
            fetal_fraction: FETAL_FRACTION,
            clinvar_coga_release: '2026-11-22',
            variants: [
              {
                id: '1-100-A-G',
                chr: '1',
                start: 100,
                end: 100,
                type: 'SNV',
                ref: 'A',
                alt: 'G',
                gene: 'GENEA',
                clinvar: 'Likely_pathogenic',
                clinvar_review_status: 'criteria provided, single submitter',
                clinvar_stars: 1,
                clinvar_conditions: ['Synthetic disorder 1'],
                clinvar_variation_id: '900011',
                clinvar_coga: [
                  {
                    alt: 'G',
                    status: 'in_release',
                    release: '2026-11-22',
                    classification: 'Likely_pathogenic',
                    review_status: 'criteria provided, single submitter',
                    stars: 1,
                    conditions: ['Synthetic disorder 1'],
                    conflicting: [],
                    variation_id: 900011,
                    included_only: false,
                  },
                ],
                genotypes: [],
                nipt: {
                  category: 3,
                  category_label: 'paternal, inherited',
                  maternal_state: 'hom_ref',
                  fetal_inheritance: 'paternal_inherited',
                  confidence: 0.9,
                  flags: [],
                  recurrence: NO_RECURRENCE,
                },
              },
            ],
          },
        });
      }
      if (url === '/panels') {
        return Promise.resolve({ data: [{ id: 'panel-mendeliome', name: 'Mendeliome', source: 'mendeliome' }] });
      }
      if (url.endsWith('/small-variant-tags') || url.endsWith('-presets') || url.endsWith('/hpo')) {
        return Promise.resolve({ data: [] });
      }
      return Promise.resolve({ data: {} });
    });

    renderPage('NIPT001');

    expect(
      await screen.findByRole('link', { name: /^ClinVar\s*Likely pathogenic ★☆☆☆$/ }),
    ).toHaveAttribute('href', 'https://www.ncbi.nlm.nih.gov/clinvar/variation/900011/');

    fireEvent.click(screen.getByRole('button', { name: 'ACMG classify' }));
    const dialog = await screen.findByRole('dialog');
    const pp5Box = await within(dialog).findByRole('checkbox', { name: /^PP5/ });
    const pp5 = pp5Box.closest('.acmg-criterion') as HTMLElement;
    expect(pp5).toHaveClass('acmg-criterion--suggested');
    fireEvent.mouseEnter(pp5);
    expect(screen.getByRole('tooltip')).toHaveTextContent(
      'ClinVar reports Likely_pathogenic (1 star, criteria provided, single submitter) for Synthetic disorder 1',
    );
    expect(screen.getByRole('tooltip')).toHaveTextContent('review before applying');
  });

  it('shows a loader until the analysis has loaded', async () => {
    let resolveSummary: (value: unknown) => void = () => undefined;
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/NIPT001') {
        return Promise.resolve({
          data: { family_id: 'NIPT001', requests: [], requested_panels: [], members: [], metadata: { analyses: ['monogenic_nipt'] } },
        });
      }
      if (url === '/families/NIPT001/nipt/summary') {
        return new Promise((resolve) => {
          resolveSummary = resolve;
        });
      }
      if (url === '/families/NIPT001/nipt/variants') {
        return Promise.resolve({ data: { family_id: 'NIPT001', total: 0, variants: [] } });
      }
      return Promise.resolve({ data: [] });
    });

    renderPage('NIPT001');

    // Not an empty page while the fetal fraction is estimated.
    expect(await screen.findByRole('heading', { name: 'Loading the NIPT analysis' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: /family NIPT001/i })).not.toBeInTheDocument();

    resolveSummary({
      data: {
        family_id: 'NIPT001',
        fetal_fraction: FETAL_FRACTION,
        category_counts: { '1': 1 },
        filter_counts: { total_in: 100, failed_quality: 5, failed_artifact: 3, passed: 92 },
      },
    });
    expect(await screen.findByRole('heading', { name: /family NIPT001/i })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Loading the NIPT analysis' })).not.toBeInTheDocument();
  });

  // Two pregnancies of one woman (the owner's decision of 2026-11-21): the page reads one
  // pregnancy's monogenic NIPT, the last imported unless the URL names one, names it in every
  // NIPT request, and says what a twin pregnancy's fetal result can and cannot tell.
  it('reads one pregnancy of several, and warns of a twin pregnancy', async () => {
    const record = (at: string) => ({
      sources: { small_variants: [`nipt_p${at.slice(8, 10)}a1b2c3`], structural_variants: [], tracks: [], repeats: [], paraphase: [] },
      registered_at: at,
    });
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/NIPT001') {
        return Promise.resolve({
          data: {
            family_id: 'NIPT001',
            requests: [], requested_panels: [],
            members: [],
            metadata: {
              analyses: ['monogenic_nipt:ZW1', 'monogenic_nipt:ZW2'],
              package_imports: {
                'monogenic_nipt:ZW1': record('2026-11-01T10:00:00'),
                'monogenic_nipt:ZW2': record('2026-11-20T10:00:00'),
              },
            },
          },
        });
      }
      if (url === '/families/NIPT001/nipt/summary') {
        return Promise.resolve({
          data: {
            family_id: 'NIPT001',
            analysis: 'monogenic_nipt:ZW2',
            fetuses: ['TWIN1', 'TWIN2'],
            multiple_pregnancy_note:
              'Multiple pregnancy (2 fetuses): a fetal result may be present in one fetus or in more than one.',
            fetal_fraction: FETAL_FRACTION,
            category_counts: {},
            filter_counts: { total_in: 0, failed_quality: 0, failed_artifact: 0, passed: 0 },
          },
        });
      }
      if (url === '/families/NIPT001/nipt/variants') {
        return Promise.resolve({ data: { family_id: 'NIPT001', total: 0, variants: [] } });
      }
      return Promise.resolve({ data: [] });
    });

    renderPage('NIPT001');

    const select = await screen.findByRole('combobox', { name: 'Analysis whose data are shown' });
    expect(select).toHaveValue('monogenic_nipt:ZW2');
    expect(within(select).getAllByRole('option').map((option) => option.textContent)).toEqual([
      'monogenic NIPT of pregnancy ZW1',
      'monogenic NIPT of pregnancy ZW2',
    ]);
    const note = await screen.findByTestId('multiple-pregnancy-note');
    expect(note).toHaveTextContent('Multiple pregnancy (TWIN1, TWIN2)');
    expect(note).toHaveTextContent('may be present in one fetus or in more than one');
    const summaryCalls = apiMock.get.mock.calls.filter(([url]) => url === '/families/NIPT001/nipt/summary');
    expect(summaryCalls.at(-1)?.[1]).toEqual({ params: { analysis: 'monogenic_nipt:ZW2' } });
    await waitFor(() =>
      expect(
        apiMock.get.mock.calls.some(
          ([url, config]) => url === '/families/NIPT001/nipt/variants' && config?.params?.analysis === 'monogenic_nipt:ZW2',
        ),
      ).toBe(true),
    );
  });

  it('says on top whether the pregnancy read lies within the validated population, each by its own facts', async () => {
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/NIPT001') {
        const metadata = { analyses: ['monogenic_nipt:ZW1', 'monogenic_nipt:ZW2'] };
        return Promise.resolve({ data: { family_id: 'NIPT001', requests: [], members: [], metadata } });
      }
      if (url === '/families/NIPT001/pregnancy?analysis=monogenic_nipt%3AZW1') {
        return Promise.resolve({ data: aPregnancy('monogenic_nipt:ZW1') });
      }
      if (url === '/families/NIPT001/pregnancy?analysis=monogenic_nipt%3AZW2') {
        return Promise.resolve({ data: aPregnancy('monogenic_nipt:ZW2', NOT_STATED) });
      }
      if (url === '/families/NIPT001/nipt/variants') {
        return Promise.resolve({ data: { family_id: 'NIPT001', total: 0, variants: [] } });
      }
      return Promise.resolve({ data: [] });
    });
    renderPage('NIPT001');

    const line = await screen.findByTestId('pregnancy-statement');
    expect(line).toHaveTextContent(`Pregnancy ZW2. ${NOT_STATED.statement}`);
    expect(line).toHaveClass('status-note--warning');
    fireEvent.change(screen.getByRole('combobox', { name: 'Analysis whose data are shown' }), {
      target: { value: 'monogenic_nipt:ZW1' },
    });
    await waitFor(() =>
      expect(screen.getByTestId('pregnancy-statement')).toHaveTextContent('Pregnancy ZW1. Within the validated population'),
    );
    expect(screen.getByTestId('pregnancy-statement')).not.toHaveClass('status-note--warning');
  });

  // A card folded in one pregnancy's list is that list's view: the same site read in the other
  // pregnancy's NIPT opens unfolded.
  it('opens every card again when another pregnancy is read', async () => {
    const record = (at: string) => ({
      sources: { small_variants: [`nipt_p${at.slice(8, 10)}a1b2c3`], structural_variants: [], tracks: [], repeats: [], paraphase: [] },
      registered_at: at,
    });
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/NIPT001') {
        return Promise.resolve({
          data: {
            family_id: 'NIPT001',
            requests: [], requested_panels: [],
            members: [],
            metadata: {
              analyses: ['monogenic_nipt:ZW1', 'monogenic_nipt:ZW2'],
              package_imports: {
                'monogenic_nipt:ZW1': record('2026-11-01T10:00:00'),
                'monogenic_nipt:ZW2': record('2026-11-20T10:00:00'),
              },
            },
          },
        });
      }
      if (url.startsWith('/families/NIPT001/pregnancy?')) {
        return Promise.resolve({ data: aPregnancy('monogenic_nipt:ZW2') });
      }
      if (url === '/families/NIPT001/nipt/summary') {
        return Promise.resolve({
          data: {
            family_id: 'NIPT001',
            fetal_fraction: FETAL_FRACTION,
            category_counts: {},
            filter_counts: { total_in: 1, failed_quality: 0, failed_artifact: 0, passed: 1 },
          },
        });
      }
      if (url === '/families/NIPT001/nipt/variants') {
        return Promise.resolve({
          data: {
            family_id: 'NIPT001',
            total: 1,
            fetal_fraction: FETAL_FRACTION,
            variants: [
              {
                id: '1-100-A-G',
                chr: '1',
                start: 100,
                end: 100,
                type: 'SNV',
                ref: 'A',
                alt: 'G',
                gene: 'BRCA1',
                impact: 'HIGH',
                effect: 'missense_variant',
                genotypes: [],
                nipt: {
                  category: 7,
                  category_label: 'paternal, transmitted to fetus',
                  maternal_state: 'hom_ref',
                  fetal_inheritance: 'paternal_transmitted',
                  expected_vaf: 0.05,
                  observed_vaf: 0.05,
                  confidence: 0.97,
                  flags: [],
                  recurrence: NO_RECURRENCE,
                },
              },
            ],
          },
        });
      }
      return Promise.resolve({ data: [] });
    });

    renderPage('NIPT001');

    fireEvent.click(await screen.findByRole('button', { name: 'Collapse the card of BRCA1' }));
    expect(screen.getByRole('button', { name: 'Expand the card of BRCA1' })).toHaveAttribute('aria-expanded', 'false');
    fireEvent.change(screen.getByRole('combobox', { name: 'Analysis whose data are shown' }), {
      target: { value: 'monogenic_nipt:ZW1' },
    });
    await waitFor(() =>
      expect(
        apiMock.get.mock.calls.some(
          ([url, config]) => url === '/families/NIPT001/nipt/variants' && config?.params?.analysis === 'monogenic_nipt:ZW1',
        ),
      ).toBe(true),
    );
    expect(await screen.findByRole('button', { name: 'Collapse the card of BRCA1' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
  });

  // A NIPT family can be partly imported like any other, and on an assembly outside the
  // validated scope: the header warns of both, as on every family page.
  it('warns in its header that the import is incomplete and the assembly is not validated', async () => {
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/NIPT001') {
        return Promise.resolve({
          data: {
            family_id: 'NIPT001',
            requests: [], requested_panels: [],
            members: [],
            projects: ['p1'],
            metadata: { analyses: ['monogenic_nipt'], ...INCOMPLETE_IMPORT_METADATA },
          },
        });
      }
      if (url === '/projects/summaries') return Promise.resolve({ data: [offScopeProject('p1')] });
      if (url === '/families/NIPT001/nipt/summary') {
        return Promise.resolve({
          data: {
            family_id: 'NIPT001',
            fetal_fraction: FETAL_FRACTION,
            category_counts: {},
            filter_counts: { total_in: 0, failed_quality: 0, failed_artifact: 0, passed: 0 },
          },
        });
      }
      if (url === '/families/NIPT001/nipt/variants') {
        return Promise.resolve({ data: { family_id: 'NIPT001', total: 0, variants: [] } });
      }
      return Promise.resolve({ data: [] });
    });

    renderPage('NIPT001');

    const header = (await screen.findByRole('heading', { name: /family NIPT001/i })).closest('.page-top-card');
    expect(header).toContainElement(await findImportIncompleteBanner());
    expect(header).toContainElement(await findAssemblyScopeBanner());
  });

  it('shows a not-configured message for a non-NIPT family', async () => {
    apiMock.get.mockResolvedValue({
      data: { family_id: 'FAM001', requests: [], requested_panels: [], members: [], metadata: {} },
    });

    renderPage('FAM001');

    await waitFor(() => {
      expect(
        screen.getByRole('heading', { name: /not a monogenic nipt family/i }),
      ).toBeInTheDocument();
    });
  });

  // A NIPT sign-out freezes the variants tagged report. The NIPT page takes the small-variant
  // list's review-tag filter, and "Show reported" lists what a sign-out freezes.
  describe('the review-tag filter and the reported variants', () => {
    const TAGS = [
      { key: 'excluded', label: 'Excluded', group: 'collaboration', color: '#6b7280', sort_order: 20, scope: 'system', is_custom: false },
      { key: 'report', label: 'Report', group: 'collaboration', color: '#16a34a', sort_order: 30, scope: 'system', is_custom: false },
    ];
    const REPORTED = {
      id: '1-1001-A-G',
      chr: '1',
      start: 1001,
      end: 1001,
      type: 'SNV',
      ref: 'A',
      alt: 'G',
      gene: 'GENEDN',
      genotypes: [],
      review: {
        variant_id: '1-1001-A-G',
        classification: null,
        tags: ['report'],
        tag_metadata: { report: { updated_by: 'analyst', updated_at: '2026-10-20T09:00:00Z' } },
        note: null,
        note_updated_by: null,
        note_updated_at: null,
        updated_at: '2026-10-20T09:00:00Z',
      },
      nipt: {
        category: 1,
        category_label: 'de novo in fetus',
        maternal_state: 'hom_ref',
        fetal_inheritance: 'de_novo',
        expected_vaf: 0.06,
        observed_vaf: 0.06,
        confidence: 0.98,
        flags: [],
        recurrence: NO_RECURRENCE,
      },
    };
    const ARTIFACT = { variant_id: '1-9501-A-G', reason: 'artifact_list' };

    // ``everyView``: the list holds the reported variant whatever the search; otherwise only a
    // search by the report tag finds it.
    const serve = ({
      reported = 2,
      presets = [],
      everyView = false,
    }: { reported?: number; presets?: unknown[]; everyView?: boolean } = {}) => {
      apiMock.get.mockImplementation((url: string, config?: { params?: Record<string, unknown> }) => {
        if (url === '/families/NIPT001/small-variant-filter-presets') return Promise.resolve({ data: presets });
        if (url === '/families/NIPT001') {
          return Promise.resolve({
            data: {
              family_id: 'NIPT001',
              requests: [], requested_panels: [],
              members: [
                { sample_id: 'CFDNA', role: 'mother', active: true },
                { sample_id: 'FATHER', role: 'father', active: true },
              ],
              metadata: { analyses: ['monogenic_nipt'] },
            },
          });
        }
        if (url === '/families/NIPT001/nipt/summary') {
          return Promise.resolve({
            data: {
              family_id: 'NIPT001',
              fetal_fraction: FETAL_FRACTION,
              category_counts: { '1': 1 },
              filter_counts: { total_in: 10, failed_quality: 0, failed_artifact: 1, passed: 9 },
            },
          });
        }
        if (url === '/families/NIPT001/small-variant-tags') return Promise.resolve({ data: TAGS });
        if (url === '/families/NIPT001/small-variant-review-summary') {
          return Promise.resolve({
            data: { reviewed_variant_count: 3, note_count: 0, tag_counts: { report: reported, excluded: 1 } },
          });
        }
        if (url === '/families/NIPT001/nipt/variants') {
          // As the server does (nipt_service.get_family_nipt_variants): an inheritance that is
          // not one of the list's views fails the whole search.
          const inheritance = config?.params?.inheritance as string | undefined;
          if (inheritance && !['de_novo', 'paternal_dominant', 'maternal_dominant', 'recessive_at_risk'].includes(inheritance)) {
            return Promise.reject(
              Object.assign(new Error('HTTP 400'), {
                response: { status: 400, data: { detail: `Unsupported NIPT inheritance preset: ${inheritance}` } },
              }),
            );
          }
          const tags = (config?.params?.review_tag as string[] | undefined) ?? [];
          const reportedView = everyView || tags.includes('report');
          return Promise.resolve({
            data: {
              family_id: 'NIPT001',
              total: reportedView ? 1 : 0,
              fetal_fraction: FETAL_FRACTION,
              variants: reportedView ? [REPORTED] : [],
              not_classified: reportedView ? [ARTIFACT] : [],
            },
          });
        }
        return Promise.resolve({ data: [] });
      });
    };

    const renderAt = (path: string) =>
      renderFamilyRoute('/families/:familyId/nipt', path, <FamilyNiptPage />);

    const variantSearches = () =>
      apiMock.get.mock.calls
        .filter(([url]) => url === '/families/NIPT001/nipt/variants')
        .map(([, config]) => (config?.params ?? {}) as Record<string, unknown>);

    const summaryReads = () =>
      apiMock.get.mock.calls.filter(([url]) => url === '/families/NIPT001/small-variant-review-summary').length;

    // The filter categories, behind the "Advanced filters" toggle.
    const openAdvancedFilters = async () =>
      fireEvent.click(await screen.findByRole('button', { name: /Advanced filters/ }));

    const reviewSection = async () => {
      await openAdvancedFilters();
      return (await screen.findByText('Review and curation')).closest('details') as HTMLElement;
    };

    it('sends the review tags and the excluded tags, by the small-variant list’s names', async () => {
      serve();
      renderAt('/families/NIPT001/nipt?review_tag=report&exclude_review_tag=excluded');

      await waitFor(() => expect(variantSearches().length).toBeGreaterThan(0));
      const [params] = variantSearches();
      expect(params.review_tag).toEqual(['report']);
      expect(params.exclude_review_tag).toEqual(['excluded']);
      // Chipped as the small-variant page chips them, and applied.
      expect(await screen.findByRole('button', { name: 'Review tags: Report' })).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Exclude review tags: Excluded' })).toBeInTheDocument();
    });

    it('sends the callset recurrence as the small-variant page does, and chips it', async () => {
      serve();
      renderAt('/families/NIPT001/nipt?max_callset_families=1');

      await waitFor(() => expect(variantSearches().length).toBeGreaterThan(0));
      expect(variantSearches().at(-1)?.max_callset_families).toBe(1);
      expect(await screen.findByRole('button', { name: 'Max other families (callset): 1' })).toBeInTheDocument();
    });

    it('sends the recurrence filter as a whole number, chips it, and keeps it in the URL', async () => {
      serve();
      renderAt('/families/NIPT001/nipt?max_unexplained_recurrence=2');

      await waitFor(() => expect(variantSearches().length).toBeGreaterThan(0));
      expect(variantSearches().at(-1)?.max_unexplained_recurrence).toBe(2);
      expect(await screen.findByRole('button', { name: 'Max unexplained recurrence: 2' })).toBeInTheDocument();

      await openAdvancedFilters();
      fireEvent.change(screen.getByRole('spinbutton', { name: 'Max unexplained recurrence' }), {
        target: { value: '0' },
      });
      fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));
      await waitFor(() => expect(variantSearches().at(-1)?.max_unexplained_recurrence).toBe(0));
    });

    it('offers the review tags, but no classification or saved-notes filter the list does not apply', async () => {
      serve();
      renderAt('/families/NIPT001/nipt');

      const section = await reviewSection();
      expect(within(section).getByRole('checkbox', { name: 'Report' })).toBeInTheDocument();
      expect(within(section).queryByText('Classification')).not.toBeInTheDocument();
      expect(within(section).queryByRole('checkbox', { name: 'Pathogenic - class 5' })).not.toBeInTheDocument();
      expect(within(section).queryByRole('option', { name: 'P/LP/VUS' })).not.toBeInTheDocument();
      expect(within(section).queryByText('Only show variants with saved notes')).not.toBeInTheDocument();

      // Within the view it opened on: the reported de novo candidates.
      fireEvent.click(within(section).getByRole('checkbox', { name: 'Report' }));
      fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));
      await waitFor(() => expect(variantSearches().at(-1)?.review_tag).toEqual(['report']));
      expect(variantSearches().at(-1)?.inheritance).toBe('de_novo');
    });

    // A saved search made on the small-variant list may filter on what the NIPT list does not
    // apply: no chip shows such a filter as if it did.
    it('shows no chip for a saved search’s filters the list does not apply, and says once which they are', async () => {
      serve({
        presets: [
          {
            id: 'preset-1',
            name: 'Reported, classified',
            filters: {
              review_tags: ['report'],
              classification: ['Pathogenic - class 5', 'Likely pathogenic - class 4'],
              has_notes: true,
              prioritize: true,
            },
            sample_filters: { FATHER: { gt: ['0/1', '1/0', '0|1', '1|0'], qual: '20', dp: '', af: '', ad_alt: '' } },
            sample_templates: {},
          },
        ],
      });
      renderAt('/families/NIPT001/nipt');

      // The De novo preset it opened on carries none.
      await screen.findByRole('option', { name: 'Reported, classified' });
      expect(screen.queryByText(/The NIPT list does not apply/)).not.toBeInTheDocument();

      fireEvent.change(screen.getByLabelText('Preset or saved search'), { target: { value: 'saved:preset-1' } });
      fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));

      await waitFor(() => expect(variantSearches().at(-1)?.review_tag).toEqual(['report']));
      const params = variantSearches().at(-1) ?? {};
      for (const key of ['classification', 'has_notes', 'prioritize', 'sample_filter']) {
        expect(params).not.toHaveProperty(key);
      }
      // Only the review tag it applies is chipped and counted.
      expect(await screen.findByRole('button', { name: 'Review tags: Report' })).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /^Classification/ })).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Has notes' })).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Phenotype prioritization' })).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /^FATHER/ })).not.toBeInTheDocument();
      expect(screen.getByText(factText('Active filters 1'))).toBeInTheDocument();
      // Said once, beside the chips.
      expect(
        screen.getAllByText(
          'The NIPT list does not apply this search’s phenotype-prioritization, classification, saved-notes and per-sample filters.',
        ),
      ).toHaveLength(1);
    });

    it('shows no chip for a classification or saved-notes filter a link carries, and says so', async () => {
      serve();
      renderAt(
        '/families/NIPT001/nipt?review_tag=report&classification=Pathogenic%20-%20class%205&has_notes=true&prioritize=false',
      );

      expect(await screen.findByRole('button', { name: 'Review tags: Report' })).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /^Classification/ })).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Has notes' })).not.toBeInTheDocument();
      expect(
        screen.getByText('The NIPT list does not apply this search’s classification and saved-notes filters.'),
      ).toBeInTheDocument();
    });

    // A saved search made on the small-variant list may hold an inheritance mode the NIPT list
    // does not offer (dominant, for one): sent, the server would refuse the whole search. It is
    // not sent, nor shown as an active filter.
    it('sends no inheritance mode the NIPT list does not offer, shows no chip for it, and names it', async () => {
      serve({
        presets: [
          {
            id: 'preset-dominant',
            name: 'Reported, dominant',
            filters: { review_tags: ['report'], inheritance: 'de_novo_dominant' },
            sample_filters: {},
            sample_templates: {},
          },
        ],
      });
      renderAt('/families/NIPT001/nipt');

      await screen.findByRole('option', { name: 'Reported, dominant' });
      fireEvent.change(screen.getByLabelText('Preset or saved search'), { target: { value: 'saved:preset-dominant' } });
      fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));

      await waitFor(() => expect(variantSearches().at(-1)?.review_tag).toEqual(['report']));
      expect(variantSearches().at(-1)).not.toHaveProperty('inheritance');
      // The search runs, with every filter the list applies.
      expect((await screen.findAllByText('GENEDN')).length).toBeGreaterThan(0);
      expect(screen.queryByText(/Unsupported NIPT inheritance preset/)).not.toBeInTheDocument();
      // No chip or count for the mode: it is named once instead.
      expect(screen.queryByRole('button', { name: /^Inheritance/ })).not.toBeInTheDocument();
      expect(screen.getByText(factText('Active filters 1'))).toBeInTheDocument();
      expect(
        screen.getAllByText('The NIPT list does not apply this search’s “De novo / dominant” inheritance filter.'),
      ).toHaveLength(1);
    });

    it('sends no inheritance mode a link carries that the NIPT list does not offer, and names it', async () => {
      serve();
      renderAt('/families/NIPT001/nipt?review_tag=report&inheritance=compound_het&prioritize=false');

      expect(await screen.findByRole('button', { name: 'Review tags: Report' })).toBeInTheDocument();
      expect(variantSearches().length).toBeGreaterThan(0);
      variantSearches().forEach((params) => expect(params).not.toHaveProperty('inheritance'));
      expect(screen.queryByRole('button', { name: /^Inheritance/ })).not.toBeInTheDocument();
      expect(
        screen.getByText('The NIPT list does not apply this search’s “Compound heterozygous” inheritance filter.'),
      ).toBeInTheDocument();
    });

    it('still sends and chips an inheritance view the NIPT list offers, from a saved search', async () => {
      serve({
        presets: [
          {
            id: 'preset-paternal',
            name: 'Reported, paternal',
            filters: { review_tags: ['report'], inheritance: 'paternal_dominant' },
            sample_filters: {},
            sample_templates: {},
          },
        ],
      });
      renderAt('/families/NIPT001/nipt');

      // The control offers the list's views, and only those.
      await openAdvancedFilters();
      const control = await screen.findByLabelText('NIPT inheritance preset');
      expect(within(control).getAllByRole('option').map((option) => (option as HTMLOptionElement).value)).toEqual([
        '',
        'de_novo',
        'paternal_dominant',
        'maternal_dominant',
        'recessive_at_risk',
      ]);

      fireEvent.change(screen.getByLabelText('Preset or saved search'), { target: { value: 'saved:preset-paternal' } });
      fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));

      await waitFor(() => expect(variantSearches().at(-1)?.review_tag).toEqual(['report']));
      expect(variantSearches().at(-1)?.inheritance).toBe('paternal_dominant');
      expect(await screen.findByRole('button', { name: 'Inheritance: Paternal, inherited by the fetus' })).toBeInTheDocument();
      expect(screen.getByText(factText('Active filters 2'))).toBeInTheDocument();
      expect(screen.getByLabelText('NIPT inheritance preset')).toHaveValue('paternal_dominant');
      expect(screen.queryByText(/The NIPT list does not apply/)).not.toBeInTheDocument();
    });

    it('lists what a sign-out freezes with Show reported, and names what the analysis does not classify', async () => {
      serve();
      renderAt('/families/NIPT001/nipt');

      // In the header's line of facts: the page offers no sign-out (the NIPT report does).
      const show = await screen.findByRole('button', { name: 'Show reported (2)' });
      expect(show.closest('.family-workspace-summary')).not.toBeNull();
      expect(screen.queryByRole('region', { name: 'Sign-out' })).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /Sign out|Amend sign-out/ })).not.toBeInTheDocument();
      // The page opened on the De novo preset.
      expect(variantSearches()[0].inheritance).toBe('de_novo');

      fireEvent.click(show);

      await waitFor(() => expect(variantSearches().at(-1)?.review_tag).toEqual(['report']));
      // Every other filter cleared: no view, no category, no consequence or frequency filter.
      const params = variantSearches().at(-1) ?? {};
      for (const key of ['inheritance', 'category', 'min_confidence', 'impact', 'max_gnomad_af', 'max_gnomad_popmax_af', 'exclude_review_tag']) {
        expect(params).not.toHaveProperty(key);
      }
      expect(await screen.findByRole('button', { name: 'Review tags: Report' })).toBeInTheDocument();
      expect(screen.getByLabelText('NIPT inheritance preset')).toHaveValue('');
      // The reported variant, and the reported artifact the analysis leaves out, named with
      // the reason the signed record gives.
      expect((await screen.findAllByText('GENEDN')).length).toBeGreaterThan(0);
      const notClassified = screen.getByRole('status', { name: 'Tagged variants not classified' });
      expect(notClassified).toHaveTextContent(
        '1 variant with the selected review tags is not in this list: the analysis does not classify it. ' +
          'A sign-out names a reported one as not classified, with why.',
      );
      expect(notClassified).toHaveTextContent(
        '1-9501-A-G: not classified — it is on the assay’s recurrent-artifact list, which the analysis leaves out.',
      );
    });

    it('counts the reported variants again once a tag is saved', async () => {
      serve();
      apiMock.put.mockResolvedValue({
        data: { ...REPORTED.review, tags: [] },
      });
      renderAt('/families/NIPT001/nipt?review_tag=report');

      await screen.findByRole('button', { name: 'Show reported (2)' });
      const before = summaryReads();
      serve({ reported: 1 });
      const [untag] = (await screen.findAllByRole('button', { name: 'Report' })).filter(
        (button) => button.getAttribute('aria-pressed') === 'true',
      );
      fireEvent.click(untag);

      expect(await screen.findByRole('button', { name: 'Show reported (1)' })).toBeInTheDocument();
      expect(summaryReads()).toBeGreaterThan(before);
      expect(apiMock.put).toHaveBeenCalledWith(
        '/families/NIPT001/small-variants/1-1001-A-G/review',
        expect.objectContaining({ tags: [] }),
      );
    });

    // A review saved from a card is shown on it from the server's answer: the analysis is run
    // again only when the list's filters read reviews.
    it('saves an exclusion without running the analysis again when the filters read no reviews', async () => {
      serve({ everyView: true });
      apiMock.put.mockResolvedValue({ data: { ...REPORTED.review, tags: ['report', 'excluded'] } });
      renderAt('/families/NIPT001/nipt');

      const [exclude] = await screen.findAllByRole('button', { name: 'Exclude' });
      await screen.findByRole('button', { name: 'Show reported (2)' });
      expect(variantSearches()[0].inheritance).toBe('de_novo');
      const searchesBefore = variantSearches().length;
      const summaryBefore = summaryReads();
      fireEvent.click(exclude);

      // The card folds, and the save's follow-up (the count Show reported gives) has run.
      expect(await screen.findByRole('button', { name: /^Undo the exclusion of/ })).toBeInTheDocument();
      await waitFor(() => expect(summaryReads()).toBeGreaterThan(summaryBefore));
      expect(variantSearches()).toHaveLength(searchesBefore);
      expect(screen.queryByText('Updating…')).not.toBeInTheDocument();
    });

    it('runs the analysis again after an exclusion when the filters read the excluded tag', async () => {
      serve({ everyView: true });
      apiMock.put.mockResolvedValue({ data: { ...REPORTED.review, tags: ['report', 'excluded'] } });
      renderAt('/families/NIPT001/nipt?exclude_review_tag=excluded');

      const [exclude] = await screen.findAllByRole('button', { name: 'Exclude' });
      await waitFor(() => expect(variantSearches().at(-1)?.exclude_review_tag).toEqual(['excluded']));
      const searchesBefore = variantSearches().length;
      fireEvent.click(exclude);

      await waitFor(() => expect(variantSearches()).toHaveLength(searchesBefore + 1));
      expect(variantSearches().at(-1)?.exclude_review_tag).toEqual(['excluded']);
    });

    it('says the count is unknown, not zero, while the review summary is not in', async () => {
      serve();
      const served = apiMock.get.getMockImplementation();
      apiMock.get.mockImplementation((url: string, config?: { params?: Record<string, unknown> }) =>
        url === '/families/NIPT001/small-variant-review-summary'
          ? Promise.reject(Object.assign(new Error('HTTP 500'), { response: { status: 500 } }))
          : served?.(url, config),
      );
      renderAt('/families/NIPT001/nipt');

      expect(await screen.findByRole('button', { name: 'Show reported' })).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /Show reported \(/ })).not.toBeInTheDocument();
    });
  });

  // A failed request is said as such: never as no variants, no fetal fraction, or
  // zero counts.
  describe('when a request fails', () => {
    const failing = (...urls: string[]) =>
      apiMock.get.mockImplementation((url: string) => {
        if (urls.includes(url)) {
          return Promise.reject(Object.assign(new Error('HTTP 500'), { response: { status: 500 } }));
        }
        if (url === '/families/NIPT001') {
          return Promise.resolve({
            data: { family_id: 'NIPT001', requests: [], requested_panels: [], members: [], metadata: { analyses: ['monogenic_nipt'] } },
          });
        }
        if (url === '/families/NIPT001/nipt/summary') {
          return Promise.resolve({
            data: {
              family_id: 'NIPT001',
              fetal_fraction: FETAL_FRACTION,
              category_counts: { '1': 1 },
              filter_counts: { total_in: 100, failed_quality: 5, failed_artifact: 3, passed: 92 },
            },
          });
        }
        if (url === '/families/NIPT001/nipt/variants') {
          return Promise.resolve({ data: { family_id: 'NIPT001', total: 0, variants: [] } });
        }
        return Promise.resolve({ data: [] });
      });

    it('says a failed variant search failed, not that no variants match', async () => {
      failing('/families/NIPT001/nipt/variants');
      renderPage('NIPT001');

      expect(await screen.findByText(/Could not load the NIPT variants — this is not an empty result/)).toBeInTheDocument();
      expect(screen.queryByText(/No variants match the current search/)).not.toBeInTheDocument();
    });

    it('says the fetal fraction could not be loaded, and counts nothing as zero', async () => {
      failing('/families/NIPT001/nipt/summary');
      renderPage('NIPT001');

      expect(await screen.findByText('Fetal fraction could not be loaded')).toBeInTheDocument();
      expect(
        screen.getByText(/Could not load the fetal-fraction estimate — this is not an empty result/),
      ).toHaveTextContent(/low-confidence warning, and the filter and category counts, are unknown/);
      // The funnel and the category options read as unknown, not 0.
      expect(screen.queryByText(factText(/Fetal fraction —/))).not.toBeInTheDocument();
      expect(screen.getByText(factText('Analysed —'))).toBeInTheDocument();
      const categoryCounts = document.querySelectorAll('.nipt-category-option-count');
      expect(categoryCounts.length).toBeGreaterThan(0);
      categoryCounts.forEach((count) => expect(count.textContent).toBe('—'));
    });

    it('says the coverage QC could not be loaded, instead of loading for good', async () => {
      failing('/families/NIPT001/nipt/coverage');
      renderPage('NIPT001');

      expect(await screen.findByText(/Could not load the coverage QC — this is not an empty result/)).toBeInTheDocument();
      expect(screen.queryByText('Loading coverage…')).not.toBeInTheDocument();
    });

    // A server error is not a family that does not exist.
    it('says the family could not be loaded, not that it was not found', async () => {
      failing('/families/NIPT001');
      renderPage('NIPT001');

      expect(await screen.findByRole('heading', { name: 'Family could not be loaded' })).toBeInTheDocument();
      expect(screen.queryByText('Family not found')).not.toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
      expect(screen.getByRole('link', { name: 'Back to the dashboard' })).toHaveAttribute('href', '/dashboard');
    });

    it('omits non-numeric filter params instead of sending NaN and waits for searchReady before coverage', async () => {
      apiMock.get.mockImplementation((url: string) => {
        if (url === '/families/NIPT001') {
          return Promise.resolve({
            data: {
              family_id: 'NIPT001',
              requests: [], requested_panels: [],
              members: [],
              projects: ['p1', 'p2'],
              metadata: { analyses: ['monogenic_nipt'] },
            },
          });
        }
        if (url === '/projects/summaries') {
          return Promise.resolve({
            data: [
              { id: 'p1', name: 'P1', assembly_id: 'a1', assembly_name: 'GRCh38', species_name: 'Homo sapiens', assembly_validated: true },
              { id: 'p2', name: 'P2', assembly_id: 'a1', assembly_name: 'GRCh38', species_name: 'Homo sapiens', assembly_validated: true },
            ],
          });
        }
        if (url === '/assemblies') {
          return Promise.resolve({
            data: [{ id: 'a1', name: 'GRCh38', species_id: 's1', clinical_validated: true }],
          });
        }
        if (url === '/species') {
          return Promise.resolve({ data: [{ id: 's1', name: 'Homo sapiens' }] });
        }
        if (url === '/families/NIPT001/nipt/summary') {
          return Promise.resolve({
            data: {
              family_id: 'NIPT001',
              fetal_fraction: FETAL_FRACTION,
              category_counts: {},
              filter_counts: { total_in: 0, failed_quality: 0, failed_artifact: 0, passed: 0 },
            },
          });
        }
        if (url === '/families/NIPT001/nipt/variants') {
          return Promise.resolve({ data: { variants: [], total: 0 } });
        }
        if (url === '/families/NIPT001/nipt/coverage') {
          return Promise.resolve({ data: { family_id: 'NIPT001', target_region_count: 0 } });
        }
        if (url === '/families/NIPT001/nipt/diagnostic-panel') {
          return Promise.resolve({ data: { panel: null, history: [] } });
        }
        return Promise.resolve({ data: [] });
      });

      const queryClient = createTestQueryClient();
      renderFamilyRoute(
        '/families/:familyId/nipt',
        '/families/NIPT001/nipt?project_id=p2&min_cadd=notanumber&max_gnomad_af=0.01',
        <FamilyNiptPage />,
        queryClient,
      );

      await waitFor(() =>
        expect(
          apiMock.get.mock.calls.some(([url]) => url === '/families/NIPT001/nipt/variants'),
        ).toBe(true),
      );
      const variantCall = apiMock.get.mock.calls.find(([url]) => url === '/families/NIPT001/nipt/variants');
      const params = (variantCall?.[1] as { params?: Record<string, unknown> } | undefined)?.params ?? {};
      expect(params.min_cadd).toBeUndefined();
      expect(params.max_gnomad_af).toBe(0.01);
      // Preferred project_id from URL is carried into coverage/report links.
      const reportLinks = screen.getAllByRole('link', { name: /NIPT report/i });
      expect(reportLinks.some((link) => (link.getAttribute('href') ?? '').includes('project_id=p2'))).toBe(true);
    });
  });
});
