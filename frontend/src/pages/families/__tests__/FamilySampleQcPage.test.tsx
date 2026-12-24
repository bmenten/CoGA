import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import FamilySampleQcPage from '../FamilySampleQcPage';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { renderFamilyRoute } from '../../../test/familyRoute';
import {
  INCOMPLETE_IMPORT_METADATA,
  findAssemblyScopeBanner,
  findImportIncompleteBanner,
  offScopeProject,
} from '../../../test/familyPageBanners';
import { held, settle } from '../../../test/settle';
import { SIGNED_HOMOZYGOSITY } from '../../../test/signedAnalysisFixture';

const apiMock = vi.hoisted(() => ({ get: vi.fn() }));

vi.mock('../../../lib/api', () => ({ default: apiMock }));

const TRIO_FAMILY = {
  family_id: 'FAM1',
  requests: [], requested_panels: [],
  members: [
    { sample_id: 'FATHER', role: 'father', affected: false, sex: 'male' },
    { sample_id: 'MOTHER', role: 'mother', affected: false, sex: 'female' },
    { sample_id: 'CHILD', role: 'proband', affected: true, sex: 'male' },
  ],
  relationships: [
    { id: 'r1', relationship_type: 'parent_child', sample_id_a: 'FATHER', sample_id_b: 'CHILD', role_a: 'father' },
    { id: 'r2', relationship_type: 'parent_child', sample_id_a: 'MOTHER', sample_id_b: 'CHILD', role_a: 'mother' },
  ],
  pedigree: null,
};

// The summary the backend serves for a NIPT family (sample_integrity_qc.py).
const NIPT_SUMMARY =
  "cfDNA integrity from the NIPT analysis: paternity is confirmed from the father's alleles in the plasma " +
  '(all of his homozygous ones expected, about half of his heterozygous ones), which excludes a sample ' +
  'mixup; fetal sex is read from paternal-X transmission (no chrY needed); and the category distribution is ' +
  'checked (de-novo excess, ~50% maternal transmission). Parent sex is checked from chrX zygosity for the ' +
  'father and for the cfDNA sample, which reads as the mother because maternal DNA dominates the plasma. ' +
  'Genotype relatedness and Mendelian errors do not apply to a maternal/fetal mixture.';

// The exploratory ancestry section at the page's end, before any projection.
const NO_ANCESTRY = {
  project_id: 'p1',
  state: 'ready',
  can_calculate: false,
  active_reference_sha256: null,
  reference: null,
  analysis: null,
  runs: [],
  notices: [],
};

// The homozygous stretches of a family the reading does not cover: the panel is its own test's.
const NOT_ASSESSED_HOMOZYGOSITY = {
  ...SIGNED_HOMOZYGOSITY,
  status: 'not_assessed',
  message: 'Not assessed: only the small variants of a whole-genome analysis are read.',
  callset: null,
  members: [],
  trios: [],
};

const mockApi = (qcData: unknown, family: unknown = TRIO_FAMILY) => {
  apiMock.get.mockImplementation((url: string) => {
    if (url === '/families/FAM1/qc/sample-integrity') return Promise.resolve({ data: qcData });
    if (url === '/families/FAM1') return Promise.resolve({ data: family });
    if (url === '/families/FAM1/ancestry') return Promise.resolve({ data: NO_ANCESTRY });
    if (url === '/families/FAM1/qc/chromosome-depth') return Promise.resolve({ data: { samples: [] } });
    if (url === '/families/FAM1/qc/homozygosity') return Promise.resolve({ data: NOT_ASSESSED_HOMOZYGOSITY });
    return Promise.resolve({ data: {} });
  });
};

const renderPage = () => {
  const queryClient = createTestQueryClient();
  return renderFamilyRoute('/families/:familyId/qc', '/families/FAM1/qc', <FamilySampleQcPage />, queryClient);
};

// The member's row in the per-sample table.
const memberRow = (sampleId: string) =>
  screen.getByText(sampleId, { selector: '.family-member-name-button' }).closest('tr') as HTMLElement;

const genotypeSexCell = (sampleId: string) =>
  memberRow(sampleId).querySelector('.qc-genotype-sex') as HTMLElement;

// The pedigree symbol's tooltip (its SVG <title>).
const pedigreeTooltip = (container: HTMLElement, sampleId: string) =>
  container.querySelector(`[data-pedigree-node="${sampleId}"] title`)?.textContent;

describe('FamilySampleQcPage', () => {
  it('draws the pedigree with failed QC rings, a colour-coded table and a relatedness matrix', async () => {
    mockApi({
      family_id: 'FAM1',
      overall_status: 'fail',
      application: 'wgs',
      application_label: 'Family with parents',
      application_summary: 'Full pedigree QC on the SNV call set.',
      genotype_source: 'clair3',
      paternity_check: null,
      autosomal_sites: 90000,
      notes: [],
      sex_checks: [
        {
          sample_id: 'CHILD',
          recorded_sex: 'male',
          inferred_sex: 'female',
          x_het_rate: 0.3,
          x_sites: 500,
          status: 'fail',
          message: 'Recorded male but genotypes indicate female — possible sample swap.',
        },
      ],
      relatedness_checks: [
        {
          sample_a: 'CHILD',
          sample_b: 'FATHER',
          expected_relationship: 'parent-child',
          inferred_relationship: 'unrelated',
          kinship: 0.01,
          ibs0_rate: 0.18,
          informative_sites: 80000,
          status: 'fail',
          message: 'Recorded parent-child but genotypes look unrelated.',
          pipeline_kinship: {
            kinship: 0.24,
            ibs0_rate: 0.0002,
            sites: 5000,
            degree: 'first-degree',
            note: "The PGT pipeline's KING reads this pair as first-degree, CoGA as unrelated.",
          },
        },
        {
          sample_a: 'FATHER',
          sample_b: 'MOTHER',
          expected_relationship: 'unrelated',
          inferred_relationship: 'third-degree',
          kinship: 0.03,
          ibs0_rate: 0.12,
          informative_sites: 80000,
          status: 'warn',
          message: 'Parents look third-degree — possible consanguinity.',
        },
      ],
      contamination: [],
      mendelian_checks: [
        {
          child: 'CHILD',
          parents: ['FATHER', 'MOTHER'],
          informative_sites: 80000,
          mendel_errors: 12000,
          mendel_rate: 0.15,
          status: 'fail',
          message: 'High Mendelian-error rate — likely swap or wrong parent.',
        },
      ],
    });

    const { container } = renderPage();

    expect(await screen.findByRole('heading', { name: /family FAM1/i })).toBeInTheDocument();
    // Pedigree renders and rings CHILD red (failed sex + Mendelian + relatedness).
    expect(screen.getByText('Pedigree & sample integrity')).toBeInTheDocument();
    await waitFor(() =>
      expect(
        container.querySelector('[data-pedigree-node="CHILD"][data-qc-status="fail"]'),
      ).toBeTruthy(),
    );
    // Sample table colour-codes the genotype sex mismatch and shows the Mendelian rate.
    expect(screen.getByText('Family members & per-sample checks')).toBeInTheDocument();
    const mismatch = container.querySelector('.qc-genotype-sex--mismatch');
    expect(mismatch?.textContent).toBe('female ✗');
    expect(container.querySelector('.qc-mendel--fail')?.textContent).toMatch(/15\.00%/);
    // Relatedness association matrix renders the observed relationship, flagged as an error.
    expect(screen.getByText('Relatedness vs pedigree')).toBeInTheDocument();
    // Symmetric matrix: the observed relationship shows in both mirror cells.
    expect(screen.getAllByText('unrelated').length).toBeGreaterThanOrEqual(1);
    expect(container.querySelector('.qc-matrix-cell--fail')).toBeTruthy();
    // A warning (here, co-parents who look related) is outlined amber, not red, and the
    // page says which outline means what.
    expect(container.querySelector('.qc-matrix-cell--warn')).toBeTruthy();
    expect(screen.getByText(/are outlined: red for a fail, amber for a warning\./)).toBeInTheDocument();
    // The PGT pipeline's own kinship stands beside CoGA's, with what differs written out.
    expect(container.querySelector('.qc-matrix-cell--fail')).toHaveTextContent('KING φ 0.240 ≠');
    expect(screen.getByText(/KING reads this pair as first-degree, CoGA as unrelated\./, { selector: 'p' })).toBeInTheDocument();
  });

  it('opens with the shared family header', async () => {
    renderPage();
    // Same top card as every other family page: the title is the way back, and there is
    // no separate "Back to family" button doing the same job.
    const title = await screen.findByRole('link', { name: 'Family FAM1' });
    expect(title).toHaveAttribute('href', '/families/FAM1');
    expect(screen.queryByRole('link', { name: /back to family/i })).not.toBeInTheDocument();
  });

  // Like every family page, its header warns of a partly imported family and of one off the
  // validated scope.
  it('warns in its header that the import is incomplete and the assembly is not validated', async () => {
    apiMock.get.mockImplementation((url: string) => {
      if (url === '/families/FAM1/qc/sample-integrity') {
        return Promise.resolve({
          data: {
            family_id: 'FAM1',
            overall_status: 'pass',
            application: 'wgs',
            application_label: 'Family with parents',
            application_summary: 'Full pedigree QC on the SNV call set.',
            genotype_source: 'clair3',
            paternity_check: null,
            autosomal_sites: 90000,
            notes: [],
            sex_checks: [],
            relatedness_checks: [],
            contamination: [],
            mendelian_checks: [],
          },
        });
      }
      if (url === '/families/FAM1') {
        return Promise.resolve({
          data: { ...TRIO_FAMILY, projects: ['p1'], metadata: INCOMPLETE_IMPORT_METADATA },
        });
      }
      if (url === '/projects/summaries') return Promise.resolve({ data: [offScopeProject('p1')] });
      if (url === '/families/FAM1/qc/chromosome-depth') return Promise.resolve({ data: { samples: [] } });
      if (url === '/families/FAM1/qc/homozygosity') return Promise.resolve({ data: NOT_ASSESSED_HOMOZYGOSITY });
      return Promise.resolve({ data: {} });
    });
    renderPage();

    const header = (await screen.findByRole('heading', { name: 'Family FAM1' })).closest('.page-top-card');
    expect(header).toContainElement(await findImportIncompleteBanner());
    expect(header).toContainElement(await findAssemblyScopeBanner());
  });

  it('shows an all-clear overall status and green rings when checks pass', async () => {
    mockApi({
      family_id: 'FAM1',
      overall_status: 'pass',
      application: 'wgs',
      application_label: 'Family with parents',
      application_summary: 'Full pedigree QC on the SNV call set.',
      genotype_source: 'clair3',
      paternity_check: null,
      autosomal_sites: 90000,
      notes: [],
      sex_checks: [
        {
          sample_id: 'CHILD',
          recorded_sex: 'male',
          inferred_sex: 'male',
          x_het_rate: 0.01,
          x_sites: 500,
          status: 'pass',
          message: 'Genotype sex matches the record.',
        },
      ],
      relatedness_checks: [],
      contamination: [],
      mendelian_checks: [],
    });

    const { container } = renderPage();

    expect(await screen.findByText(/All sample-integrity checks passed/)).toBeInTheDocument();
    await waitFor(() =>
      expect(
        container.querySelector('[data-pedigree-node="CHILD"][data-qc-status="pass"]'),
      ).toBeTruthy(),
    );
    expect(container.querySelector('.qc-genotype-sex--match')?.textContent).toBe('male ✓');
    expect(pedigreeTooltip(container, 'CHILD')).toBe('Sex male (matches record)');
  });

  it('shows each contamination estimate without a verdict, and leaves it out of the status', async () => {
    const report = {
      family_id: 'FAM1',
      overall_status: 'pass',
      application: 'wgs',
      application_label: 'Family with parents',
      application_summary: 'Full pedigree QC on the SNV call set.',
      genotype_source: 'clair3',
      paternity_check: null,
      autosomal_sites: 90000,
      notes: [],
      sex_checks: [
        { sample_id: 'CHILD', recorded_sex: 'male', inferred_sex: 'male', x_het_rate: 0.01, x_sites: 500, status: 'pass', message: 'Genotype sex matches the record.' },
      ],
      relatedness_checks: [],
      mendelian_checks: [],
      contamination: [
        { sample_id: 'CHILD', estimate: 0.1234, sites: 9876, message: 'About 12.3% of the DNA is estimated.' },
        { sample_id: 'MOTHER', estimate: null, sites: 120, message: 'Contamination not estimated: 120 sites.' },
      ],
    };
    mockApi(report);
    const { unmount } = renderPage();

    expect(await screen.findByRole('columnheader', { name: 'Contamination (estimate)' })).toBeInTheDocument();
    const child = memberRow('CHILD');
    expect(within(child).getByText('12.3%')).toHaveTextContent('12.3% (9,876 sites)');
    expect(within(memberRow('MOTHER')).getByText('not estimated')).toHaveTextContent('(120 sites)');
    // A tenth of foreign DNA, and still the checks' own verdict.
    expect(within(child).getByText('Pass')).toBeInTheDocument();
    expect(screen.getByText(/no check judges it, and the sample status leaves it out/)).toHaveTextContent(
      'A low estimate does not rule contamination out',
    );
    unmount();

    mockApi({ ...report, contamination: [] });
    renderPage();
    expect(await screen.findByRole('columnheader', { name: 'Mendelian errors' })).toBeInTheDocument();
    expect(screen.queryByText(/Contamination/)).not.toBeInTheDocument();
  });

  // The exploratory ancestry PCA is Sample QC's last section, marked as such, read for the
  // family's own project.
  it('ends with the exploratory ancestry section, after the checks', async () => {
    mockApi({
      family_id: 'FAM1',
      overall_status: 'pass',
      application: 'wgs',
      application_label: 'Family with parents',
      application_summary: 'Full pedigree QC on the SNV call set.',
      genotype_source: 'clair3',
      paternity_check: null,
      autosomal_sites: 90000,
      notes: [],
      sex_checks: [],
      relatedness_checks: [],
      contamination: [],
      mendelian_checks: [],
    });

    const { container } = renderPage();

    const heading = await screen.findByRole('heading', { name: 'Ancestry (exploratory)' });
    const section = heading.closest('section') as HTMLElement;
    expect(section).toHaveAttribute('id', 'ancestry');
    expect(container.querySelector('.page-shell')?.lastElementChild).toBe(section);
    expect(within(section).getByRole('note')).toHaveTextContent('Exploratory — not for clinical use.');
    expect(apiMock.get).toHaveBeenCalledWith('/families/FAM1/ancestry', expect.anything());
  });

  // The PGT pipeline's per-embryo QC, which its dashboard shows: read from its Picard and RTG
  // Tools tables at import and served on each member, judged against the family's cut-offs.
  it("shows each member's sequencing and embryo QC, with what was judged and what was not", async () => {
    const metric = (key: string, label: string, unit: string, value: number, extra: Record<string, unknown> = {}) => ({
      metric_key: key,
      label,
      unit,
      direction: key === 'pgt.allele_dropout_rate' || key === 'pgt.allele_dropin_rate' ? 'higher_is_worse' : 'lower_is_worse',
      value,
      warn_value: null,
      error_value: null,
      verdict: 'skip',
      ...extra,
    });
    // Each served under the analysis whose import recorded it (pgt).
    const embryoQc = (ado: Record<string, unknown>, verdict: string) => ({
      verdict,
      profiles: [{ key: 'pgt', label: 'PGT' }],
      breached: verdict === 'skip' ? [] : ['pgt.allele_dropout_rate'],
      metrics: [
        metric('depth.mean_depth', 'Mean depth', 'x', 9.8),
        metric('pgt.allele_dropout_rate', 'Allele drop-out (ADO)', '%', ado.value as number, ado),
        metric('pgt.allele_dropin_rate', 'Allele drop-in (ADI)', '%', 3.2),
        metric('pgt.mendelian_concordance', 'Mendelian concordance before imputation', '%', 34.9),
        metric('pgt.mendelian_concordance_imputed', 'Mendelian concordance after imputation', '%', 98.2),
      ],
    });
    mockApi(
      {
        family_id: 'FAM1',
        overall_status: 'pass',
        application: 'pgt',
        application_label: 'PGT',
        application_summary: '',
        genotype_source: 'glimpse2',
        paternity_check: null,
        autosomal_sites: 90000,
        notes: [],
        sex_checks: [],
        relatedness_checks: [],
        contamination: [],
        mendelian_checks: [],
      },
      {
        ...TRIO_FAMILY,
        members: [
          {
            sample_id: 'FATHER',
            role: 'father',
            affected: false,
            sex: 'male',
            sequencing_qc: {
              pgt: {
                verdict: 'skip',
                profiles: [{ key: 'pgt', label: 'PGT' }],
                breached: [],
                metrics: [metric('depth.mean_depth', 'Mean depth', 'x', 0.9)],
              },
            },
          },
          { sample_id: 'MOTHER', role: 'mother', affected: false, sex: 'female', sequencing_qc: {} },
          {
            sample_id: 'EMB1',
            role: 'embryo',
            affected: false,
            sex: 'female',
            sequencing_qc: { pgt: embryoQc({ value: 17.5 }, 'skip') },
          },
          {
            sample_id: 'EMB2',
            role: 'embryo',
            affected: false,
            sex: 'male',
            sequencing_qc: { pgt: embryoQc({ value: 32.1, warn_value: 30, verdict: 'warn' }, 'warn') },
          },
        ],
      },
    );

    renderPage();

    const heading = await screen.findByRole('heading', { name: 'Family members & per-sample checks' });
    const section = heading.closest('section') as HTMLElement;
    // One table: each member's integrity checks and, under their own heading, its sequencing QC.
    expect(within(section).getAllByRole('table')).toHaveLength(1);
    const table = within(section).getByRole('table');
    expect(within(table).getAllByRole('columnheader').map((cell) => cell.textContent)).toEqual([
      'Sample integrity',
      'Sequencing & embryo QC',
      'Sample',
      'Role',
      'Recorded sex',
      'Genetic sex',
      'Mendelian errors',
      'Sample status',
      // The dashboard's measures, by its short names; one column per metric any member has.
      'Mean depth',
      'ADO',
      'ADI',
      'Concordance before imputation',
      'Concordance after imputation',
      'Seq. QC',
    ]);
    const sequencing = (sample: string) =>
      within(memberRow(sample))
        .getAllByRole('cell')
        .slice(6)
        .map((cell) => cell.textContent);
    // A member without QC keeps its row, with no values; a parent has no embryo measures.
    expect(sequencing('MOTHER')).toEqual(['-', '-', '-', '-', '-', '-']);
    expect(sequencing('FATHER')).toEqual(['0.9x', '-', '-', '-', '-', 'Not run']);
    expect(sequencing('EMB1')).toEqual(['9.8x', '17.5%', '3.2%', '34.9%', '98.2%', 'Not run']);
    // A breached value carries its verdict; the row its sequencing-QC verdict.
    expect(within(memberRow('EMB2')).getByText('32.1% · Warning')).toBeInTheDocument();
    expect(sequencing('EMB2').at(-1)).toBe('Warning');
    // What the values were judged against, and which were shown without a cut-off.
    expect(section).toHaveTextContent('Judged against the cut-offs of PGT, each warning and error cut-off on its own.');
    expect(section).toHaveTextContent(
      'No cut-off is set for Mean depth, ADI, Concordance before imputation, Concordance after imputation: those values are shown, not judged.',
    );
    // The sequencing QC does not make the page's verdict: the integrity checks do.
    expect(screen.queryByRole('heading', { name: 'Sequencing & embryo QC' })).not.toBeInTheDocument();
  });

  it('never marks a sex the genotypes could not confirm as a match (TF-06 H4)', async () => {
    const noChrX = 'No chrX genotypes available for sex inference.';
    const indeterminate = 'Could not infer sex (8.0% chrX het over 500 sites).';
    const notRecorded = 'Sex not recorded; genotypes indicate male (1.0% chrX het over 500 sites).';
    mockApi(
      {
        family_id: 'FAM1',
        overall_status: 'warn',
        application: 'wgs',
        application_label: 'Family with parents',
        application_summary: 'Full pedigree QC on the SNV call set.',
        genotype_source: 'clair3',
        paternity_check: null,
        autosomal_sites: 90000,
        notes: [],
        sex_checks: [
          {
            sample_id: 'FATHER',
            recorded_sex: 'male',
            inferred_sex: 'indeterminate',
            x_het_rate: null,
            x_sites: 0,
            status: 'skip',
            message: noChrX,
          },
          {
            sample_id: 'MOTHER',
            recorded_sex: 'female',
            inferred_sex: 'indeterminate',
            x_het_rate: 0.08,
            x_sites: 500,
            status: 'warn',
            message: indeterminate,
          },
          {
            sample_id: 'CHILD',
            recorded_sex: 'unknown',
            inferred_sex: 'male',
            x_het_rate: 0.01,
            x_sites: 500,
            status: 'warn',
            message: notRecorded,
          },
        ],
        // The father's parent-child check passes, but his sex could not be checked.
        relatedness_checks: [
          {
            sample_a: 'CHILD',
            sample_b: 'FATHER',
            expected_relationship: 'parent-child',
            inferred_relationship: 'parent-child',
            kinship: 0.25,
            ibs0_rate: 0.001,
            informative_sites: 80000,
            status: 'pass',
            message: 'Relationship matches the pedigree.',
          },
        ],
        contamination: [],
        mendelian_checks: [],
      },
      {
        ...TRIO_FAMILY,
        members: [
          { sample_id: 'FATHER', role: 'father', affected: false, sex: 'male' },
          { sample_id: 'MOTHER', role: 'mother', affected: false, sex: 'female' },
          { sample_id: 'CHILD', role: 'proband', affected: true, sex: 'unknown' },
        ],
      },
    );

    const { container } = renderPage();

    expect(await screen.findByText('Family members & per-sample checks')).toBeInTheDocument();
    // No chrX genotypes: not checked, a neutral mark.
    expect(genotypeSexCell('FATHER')).toHaveClass('qc-genotype-sex--unchecked');
    expect(genotypeSexCell('FATHER')).toHaveTextContent('indeterminate ?');
    // Genotypes too ambiguous to sex, and no recorded sex to compare with: not confirmed.
    expect(genotypeSexCell('MOTHER')).toHaveClass('qc-genotype-sex--unconfirmed');
    expect(genotypeSexCell('MOTHER')).toHaveTextContent('indeterminate !');
    expect(genotypeSexCell('CHILD')).toHaveClass('qc-genotype-sex--unconfirmed');
    expect(genotypeSexCell('CHILD')).toHaveTextContent('male !');
    // Each cell's tooltip is the check's own message.
    expect(genotypeSexCell('FATHER')).toHaveAccessibleName(noChrX);
    expect(genotypeSexCell('MOTHER')).toHaveAccessibleName(indeterminate);
    expect(genotypeSexCell('CHILD')).toHaveAccessibleName(notRecorded);
    expect(container.querySelector('.qc-genotype-sex--match')).toBeNull();
    expect(container.querySelector('.family-members-table')?.textContent).not.toMatch('✓');

    // The rings say why, and none of them claims a match.
    await waitFor(() =>
      expect(
        container.querySelector('[data-pedigree-node="MOTHER"][data-qc-status="warn"]'),
      ).toBeTruthy(),
    );
    expect(pedigreeTooltip(container, 'MOTHER')).toBe(indeterminate);
    expect(pedigreeTooltip(container, 'CHILD')).toBe(notRecorded);
    // A check that could not run counts as a warning, so the passing parent-child check
    // does not turn the father's ring green.
    expect(container.querySelector('[data-pedigree-node="FATHER"]')).toHaveAttribute(
      'data-qc-status',
      'warn',
    );
    expect(pedigreeTooltip(container, 'FATHER')).toBe(noChrX);
    expect(within(memberRow('MOTHER')).getByText('Warning')).toBeInTheDocument();
    expect(container.innerHTML).not.toMatch(/matches record/);
  });

  it('shows a sex read from the reads (ngs-bits) with its own message, a mismatch included', async () => {
    // An imputed PGT callset holds no chrX: the sex is read off the pipeline's ngs-bits
    // chrY/chrX read ratio, and the messages say so. The mismatch's ring note is its
    // message, which names what was read, not "genotypes".
    const evidence = (ratio: string, y: string, x: string) =>
      `(ngs-bits chrY/chrX read ratio ${ratio}, ${y} chrY and ${x} chrX reads, from the pipeline; no chrX genotypes)`;
    const motherMismatch = `Recorded female but the reads indicate male ${evidence('0.1050', '10,500', '100,000')} — possible sample swap or mislabel.`;
    const embryoUnrecorded = `Embryo's sex not recorded; the reads indicate female ${evidence('0.0011', '90', '80,000')}.`;
    const readCheck = (sampleId: string, recorded: string, inferred: string, status: string, message: string) => ({
      sample_id: sampleId,
      recorded_sex: recorded,
      inferred_sex: inferred,
      x_het_rate: null,
      x_sites: 0,
      status,
      message,
    });
    mockApi(
      {
        family_id: 'FAM1',
        overall_status: 'fail',
        application: 'pgt',
        application_label: 'Shallow-WGS PGT (imputed)',
        application_summary: 'Embryo integrity from imputed genotypes.',
        genotype_source: 'glimpse2',
        paternity_check: null,
        autosomal_sites: 90000,
        notes: [],
        sex_checks: [
          readCheck(
            'FATHER1',
            'male',
            'male',
            'pass',
            `Read-inferred sex matches the record ${evidence('0.1050', '10,500', '100,000')}.`,
          ),
          readCheck('MOTHER1', 'female', 'male', 'fail', motherMismatch),
          readCheck('EMB1', 'unknown', 'female', 'pass', embryoUnrecorded),
        ],
        relatedness_checks: [],
        contamination: [],
        mendelian_checks: [],
      },
      {
        family_id: 'FAM1',
        requests: [], requested_panels: [],
        members: [
          { sample_id: 'FATHER1', role: 'father', affected: false, sex: 'male' },
          { sample_id: 'MOTHER1', role: 'mother', affected: false, sex: 'female' },
          { sample_id: 'EMB1', role: 'embryo', affected: false, sex: 'unknown' },
        ],
        relationships: [
          { id: 'r1', relationship_type: 'parent_child', sample_id_a: 'FATHER1', sample_id_b: 'EMB1', role_a: 'father' },
          { id: 'r2', relationship_type: 'parent_child', sample_id_a: 'MOTHER1', sample_id_b: 'EMB1', role_a: 'mother' },
        ],
        pedigree: null,
      },
    );

    const { container } = renderPage();

    expect(await screen.findByText('Family members & per-sample checks')).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Genetic sex' })).toBeInTheDocument();
    expect(genotypeSexCell('MOTHER1')).toHaveClass('qc-genotype-sex--mismatch');
    expect(genotypeSexCell('MOTHER1')).toHaveTextContent('male ✗');
    expect(genotypeSexCell('MOTHER1')).toHaveAccessibleName(motherMismatch);
    // An embryo without a recorded sex passes with the sex its reads indicate; its tooltip and
    // its ring say so, never "(matches record)".
    expect(genotypeSexCell('EMB1')).toHaveClass('qc-genotype-sex--match');
    expect(genotypeSexCell('EMB1')).toHaveTextContent('female ✓');
    expect(genotypeSexCell('EMB1')).toHaveAccessibleName(embryoUnrecorded);
    await waitFor(() =>
      expect(container.querySelector('[data-pedigree-node="EMB1"]')).toHaveAttribute('data-qc-status', 'pass'),
    );
    expect(pedigreeTooltip(container, 'EMB1')).toContain(embryoUnrecorded);
    expect(pedigreeTooltip(container, 'EMB1')).not.toMatch(/matches record/);
    await waitFor(() =>
      expect(container.querySelector('[data-pedigree-node="MOTHER1"]')).toHaveAttribute('data-qc-status', 'fail'),
    );
    expect(pedigreeTooltip(container, 'MOTHER1')).toBe(motherMismatch);
    expect(container.innerHTML).not.toMatch(/genotypes male/);
  });

  describe('a sex check that could not run', () => {
    const noChrX = 'No chrX genotypes available for sex inference.';
    const unchecked =
      'Sex could not be checked for sample FATHER. A check that could not run counts as a warning, not a pass.';
    const passingSex = (sampleId: string, sex: string) => ({
      sample_id: sampleId,
      recorded_sex: sex,
      inferred_sex: sex,
      x_het_rate: sex === 'male' ? 0.01 : 0.3,
      x_sites: 500,
      status: 'pass',
      message: 'Genotype-inferred sex matches the record.',
    });
    const parentChild = (parent: string) => ({
      sample_a: 'CHILD',
      sample_b: parent,
      expected_relationship: 'parent-child',
      inferred_relationship: 'parent-child',
      kinship: 0.25,
      ibs0_rate: 0.001,
      informative_sites: 80000,
      status: 'pass',
      message: 'Confirmed parent-child.',
    });
    // Every check passes but the father's sex check, which had no chrX genotypes to read.
    const qc = (overall: 'pass' | 'warn', notes: string[]) => ({
      family_id: 'FAM1',
      overall_status: overall,
      application: 'wgs',
      application_label: 'Family with parents',
      application_summary: 'Full pedigree QC on the SNV call set.',
      genotype_source: 'clair3',
      paternity_check: null,
      autosomal_sites: 90000,
      notes,
      sex_checks: [
        {
          sample_id: 'FATHER',
          recorded_sex: 'male',
          inferred_sex: 'indeterminate',
          x_het_rate: null,
          x_sites: 0,
          status: 'skip',
          message: noChrX,
        },
        passingSex('MOTHER', 'female'),
        passingSex('CHILD', 'male'),
      ],
      relatedness_checks: [parentChild('FATHER'), parentChild('MOTHER')],
      contamination: [],
      mendelian_checks: [
        {
          child: 'CHILD',
          parents: ['FATHER', 'MOTHER'],
          informative_sites: 80000,
          mendel_errors: 40,
          mendel_rate: 0.0005,
          status: 'pass',
          message: 'Mendelian-error rate within tolerance.',
        },
      ],
    });

    it('reads a warning that names the sample, never "all checks passed"', async () => {
      mockApi(qc('warn', [unchecked]));
      const { container } = renderPage();

      expect(await screen.findByText(unchecked)).toBeInTheDocument();
      const overall = container.querySelector('.qc-overall') as HTMLElement;
      expect(overall).toHaveClass('qc-overall--warn');
      expect(within(overall).getByText('Warning')).toBeInTheDocument();
      expect(overall).toHaveTextContent('Some checks need attention');
      expect(container).not.toHaveTextContent(/All sample-integrity checks passed/);

      // The father's own verdict is a warning too, ring and table alike; the samples whose
      // every check passed stay green.
      await waitFor(() =>
        expect(container.querySelector('[data-pedigree-node="FATHER"]')).toHaveAttribute(
          'data-qc-status',
          'warn',
        ),
      );
      expect(pedigreeTooltip(container, 'FATHER')).toBe(noChrX);
      expect(within(memberRow('FATHER')).getByText('Warning')).toBeInTheDocument();
      expect(within(memberRow('FATHER')).queryByText('Pass')).not.toBeInTheDocument();
      for (const sampleId of ['MOTHER', 'CHILD']) {
        expect(container.querySelector(`[data-pedigree-node="${sampleId}"]`)).toHaveAttribute(
          'data-qc-status',
          'pass',
        );
        expect(within(memberRow(sampleId)).getByText('Pass')).toBeInTheDocument();
      }
    });
  });

  it('adapts to NIPT: paternity, fetal sex, parent sex + category QC, no relatedness matrix', async () => {
    mockApi(
      {
        family_id: 'FAM1',
        overall_status: 'pass',
        application: 'nipt',
        application_label: 'Monogenic NIPT (cfDNA)',
        application_summary: NIPT_SUMMARY,
        genotype_source: 'vardict',
        sex_checks: [
          {
            sample_id: 'FATHER',
            recorded_sex: 'male',
            inferred_sex: 'male',
            x_het_rate: 0.01,
            x_sites: 400,
            status: 'pass',
            message: 'Genotype sex matches the record.',
          },
          {
            sample_id: 'MOTHER',
            recorded_sex: 'female',
            inferred_sex: 'female',
            x_het_rate: 0.3,
            x_sites: 400,
            status: 'pass',
            message: 'Genotype sex matches the record.',
          },
        ],
        relatedness_checks: [],
        contamination: [],
        mendelian_checks: [],
        paternity_check: {
          father: 'FATHER',
          transmitted_sites: 90,
          informative_sites: 151,
          hom_alt_transmitted: 40,
          hom_alt_not_transmitted: 1,
          het_transmitted: 50,
          het_not_transmitted: 60,
          status: 'pass',
          message: 'Paternity supported.',
        },
        fetal_sex_check: {
          inferred_sex: 'female',
          x_transmitted: 12,
          x_not_transmitted: 0,
          informative_sites: 12,
          status: 'pass',
          message: 'Fetal sex appears female: paternal X transmitted.',
        },
        category_qc_check: {
          denovo: 1,
          paternal_absent: 2,
          maternal_informative: 60,
          maternal_inherited: 30,
          maternal_inherited_rate: 0.5,
          status: 'pass',
          message: 'Category distribution within expectation.',
        },
        autosomal_sites: 0,
        notes: [],
      },
      {
        family_id: 'FAM1',
        requests: [], requested_panels: [],
        members: [
          { sample_id: 'FATHER', role: 'father', affected: false, sex: 'male' },
          { sample_id: 'MOTHER', role: 'mother', affected: false, sex: 'female' },
          { sample_id: 'CFDNA', role: 'proband', affected: false, sex: 'unknown' },
        ],
        relationships: [],
        pedigree: null,
      },
    );

    renderPage();

    expect(await screen.findByText("Paternity (the father's alleles in the cfDNA)")).toBeInTheDocument();
    // The application's summary, as served.
    expect(screen.getByText(NIPT_SUMMARY)).toBeInTheDocument();
    expect(
      screen.getByText(/Father FATHER — homozygous alleles seen 40 of 41 \(all expected\), het alleles seen 50 of 110/),
    ).toBeInTheDocument();
    expect(screen.getByText('Fetal sex (paternal X transmission)')).toBeInTheDocument();
    expect(screen.getByText(/Fetus appears female — 12 paternal-X transmitted/)).toBeInTheDocument();
    // Parents are sexed (X zygosity), so the per-sample table renders; the
    // cfDNA category QC card shows the maternal transmission rate.
    expect(screen.getByText('Family members & per-sample checks')).toBeInTheDocument();
    expect(screen.getByText('cfDNA category QC')).toBeInTheDocument();
    expect(screen.getByText(/Maternal transmission 50%/)).toBeInTheDocument();
    // No genotype relatedness matrix for the cfDNA application.
    expect(screen.queryByText('Relatedness vs pedigree')).not.toBeInTheDocument();
  });

  // The family record holds what the header warns of: an import that left the
  // family incomplete, and an assembly outside the validated scope. The checks are not shown
  // without those warnings, neither while the record loads nor when it could not be loaded.
  describe('without the family record', () => {
    const PASSING_QC = {
      family_id: 'FAM1',
      overall_status: 'pass',
      application: 'wgs',
      application_label: 'Family with parents',
      application_summary: 'Full pedigree QC on the SNV call set.',
      genotype_source: 'clair3',
      paternity_check: null,
      autosomal_sites: 90000,
      notes: [],
      sex_checks: [],
      relatedness_checks: [],
      contamination: [],
      mendelian_checks: [],
    };

    /** The QC answered at once; the family record, and the project list, as given. */
    const serve = (family: () => Promise<unknown>, projects = () => Promise.resolve({ data: [] as unknown[] })) => {
      apiMock.get.mockImplementation((url: string) => {
        if (url === '/families/FAM1/qc/sample-integrity') return Promise.resolve({ data: PASSING_QC });
        if (url === '/families/FAM1') return family();
        if (url === '/projects/summaries') return projects();
        if (url === '/families/FAM1/qc/chromosome-depth') return Promise.resolve({ data: { samples: [] } });
        if (url === '/families/FAM1/qc/homozygosity') return Promise.resolve({ data: NOT_ASSESSED_HOMOZYGOSITY });
        return Promise.resolve({ data: {} });
      });
    };

    it('shows none of the checks before the family, and then its reference, are in', async () => {
      const family = held();
      const reference = held();
      serve(
        // The family on project p1, whose assembly is outside the validated scope.
        () => family.answered.then(() => ({ data: { ...TRIO_FAMILY, projects: ['p1'] } })),
        () => reference.answered.then(() => ({ data: [offScopeProject('p1')] })),
      );
      renderPage();

      // The checks are in meanwhile: the page still says it is loading.
      await settle(apiMock.get);
      expect(screen.getByRole('status', { name: 'Running sample-integrity checks' })).toBeInTheDocument();
      expect(screen.queryByText(/All sample-integrity checks passed/)).not.toBeInTheDocument();

      // The family alone is not enough: without its reference, the scope warning is unknown.
      family.release();
      await settle(apiMock.get);
      expect(screen.getByRole('status', { name: 'Running sample-integrity checks' })).toBeInTheDocument();
      expect(screen.queryByText(/All sample-integrity checks passed/)).not.toBeInTheDocument();

      reference.release();
      expect(await screen.findByText(/All sample-integrity checks passed/)).toBeInTheDocument();
      expect(screen.getByRole('heading', { name: 'Family FAM1' })).toBeInTheDocument();
      await findAssemblyScopeBanner();
    });

    it('says the family could not be loaded, shows none of the checks, and loads them on retry', async () => {
      let familyFails = true;
      serve(() =>
        familyFails
          ? Promise.reject(Object.assign(new Error('HTTP 500'), { response: { status: 500 } }))
          : Promise.resolve({ data: TRIO_FAMILY }),
      );
      renderPage();

      const failure = (await screen.findByRole('heading', { name: 'Family could not be loaded' })).closest(
        '.page-state',
      ) as HTMLElement;
      // The checks are in meanwhile, and not shown.
      await settle(apiMock.get);
      expect(failure).toBeInTheDocument();
      expect(failure).toHaveTextContent('This is a failed request, not a missing family.');
      expect(screen.queryByText(/All sample-integrity checks passed/)).not.toBeInTheDocument();
      expect(screen.queryByText(/clair3 genotypes/)).not.toBeInTheDocument();

      familyFails = false;
      fireEvent.click(within(failure).getByRole('button', { name: 'Retry' }));
      expect(await screen.findByText(/All sample-integrity checks passed/)).toBeInTheDocument();
      expect(screen.getByRole('heading', { name: 'Family FAM1' })).toBeInTheDocument();
    });

    // The checks' own failure offers a retry, not only "Back to family".
    it('runs the checks again on Retry when they could not be computed', async () => {
      let qcFails = true;
      apiMock.get.mockImplementation((url: string) => {
        if (url === '/families/FAM1/qc/sample-integrity') {
          return qcFails
            ? Promise.reject(Object.assign(new Error('HTTP 503'), { response: { status: 503 } }))
            : Promise.resolve({ data: PASSING_QC });
        }
        if (url === '/families/FAM1') return Promise.resolve({ data: TRIO_FAMILY });
        return Promise.resolve({ data: {} });
      });
      renderPage();

      const failure = (await screen.findByRole('heading', { name: 'QC could not be computed' })).closest(
        '.page-state',
      ) as HTMLElement;
      expect(within(failure).getByRole('link', { name: 'Back to family' })).toBeInTheDocument();

      qcFails = false;
      fireEvent.click(within(failure).getByRole('button', { name: 'Retry' }));
      expect(await screen.findByText(/All sample-integrity checks passed/)).toBeInTheDocument();
    });
  });
});
