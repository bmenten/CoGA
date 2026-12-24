// The conventional NIPT page: the plasma's automatic result per target, read first for
// chromosomes 21, 18 and 13, the sex chromosomes and segmental CNVs; the plasma's fetal fractions,
// fetal sex and resolution; each finding with a link to the chromosome view; and the bounds the
// rule applied, marked provisional until QA sets them. An analyst assesses each target beside its
// automatic result. All values are synthetic.
import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import FamilyCniptPage from '../FamilyCniptPage';
import { boundValue } from '../cniptResult';
import { segmentalLoss } from '../../../test/cniptFinding';
import { renderFamilyRoute } from '../../../test/familyRoute';
import { NOT_STATED, aPregnancy } from '../../../test/pregnancy';
import type { CniptAssessmentOut, CniptSampleResultOut } from '../../../lib/apiSchema.generated';

const apiMock = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn() }));

vi.mock('../../../lib/api', () => ({ default: apiMock }));

vi.mock('../../../lib/reference', () => ({
  useProjectSummaries: () => ({ data: [] }),
  useFamilyReference: () => ({ assemblyName: 'GRCh38', projectId: undefined, isLoading: false }),
  formatResolvedReferenceLabel: () => 'GRCh38',
}));

const lowRisk = (target: string) => ({
  target,
  verdict: 'low_risk' as const,
  reasons: [],
  claimed: ['21', '18', '13'].includes(target),
  assessment: null,
});

const sample = (overrides: Partial<CniptSampleResultOut> = {}): CniptSampleResultOut => ({
  sample_id: 'CFDNA1',
  qc_file: 'CFDNA1_qc.json',
  status: 'result',
  no_result_reasons: [],
  fetal_fraction: { effective: 0.1, active: 0.085, active_se: 0.005, active_source: 'FUSED', ffy: null, ffx: 0.09, ffa: 0.088, ff_size: 0.07 },
  fetal_sex: 'F',
  sca: { call: 'XX', is_aneuploid: false, confidence: 0.999 },
  gestation: null,
  limits_of_detection: { lod_ff_35mb: 0.03, lod_ff_3mb: 0.08, segmental_assessed_from_mb: 3, statement: 'Segmental CNVs are assessed from 3 Mb.' },
  read_metrics: { effective_reads_kept: 12000000, usable_bins: 28000 },
  warnings: ['ccnv fragmentomics: WARN_HIGH_LEUKOCYTE_DNA'],
  targets: [
    ...Array.from({ length: 22 }, (_, index) => String(index + 1)).map((target) =>
      target === '21'
        ? { target, verdict: 'high_risk' as const, reasons: ['|z| 9.0 ≥ 3, concordant with the fetal fraction, origin FETAL_CONSTITUTIONAL'], claimed: true, assessment: null }
        : target === '7'
          ? { target, verdict: 'inconclusive' as const, reasons: ['|z| 2.7 is in the grey zone (2.5 to 3)'], claimed: false, assessment: null }
          : lowRisk(target),
    ),
    { target: 'sex_chromosomes', verdict: 'low_risk', reasons: ['ccnv calls XX (confidence 99.9%)'], claimed: true, assessment: null },
    { target: 'segmental', verdict: 'low_risk', reasons: ['Segmental CNVs are assessed from 3 Mb.'], claimed: false, assessment: null },
  ],
  findings: [
    {
      chrom: '21',
      start: 0,
      end: 46700000,
      size_mb: 46.7,
      direction: 'gain',
      ratio: 0.0702,
      zscore: 9.0,
      bin_count: 430,
      ccnv_call: 'gain',
      expected_ratio: 0.0704,
      implied_ff: 0.098,
      implied_ff_ratio: 0.98,
      discordant: false,
      discordance_reason: null,
      origin_call: 'FETAL_CONSTITUTIONAL',
      kind: 'chromosome',
      verdict: 'high_risk',
      reasons: ['|z| 9.0 ≥ 3, concordant with the fetal fraction, origin FETAL_CONSTITUTIONAL'],
      cytoband: '21p13-21q22.3',
      genes: null,
      known_cnv_regions: null,
    },
  ],
  bounds: [
    { key: 'cnipt.fetal_fraction', label: 'cNIPT: fetal fraction', unit: 'fraction', warn_value: null, error_value: 0.04, provisional: true },
    { key: 'cnipt.call_zscore', label: 'cNIPT: segment |z-score|', unit: 'z', warn_value: 2.5, error_value: 3, provisional: false },
  ],
  rule: { threshold_profile: 'nipt_conventional', whole_chromosome_share: 0.5, maternal_or_mosaic_origins: ['MATERNAL_MOSAIC'] },
  ...overrides,
});

/** The result with chromosome 21 assessed. */
const assessed = (assessment: Partial<CniptAssessmentOut> = {}): CniptSampleResultOut => {
  const result = sample();
  return {
    ...result,
    targets: result.targets.map((target) =>
      target.target === '21'
        ? {
            ...target,
            assessment: {
              assessment: 'agreed',
              note: null,
              assessed_verdict: 'high_risk',
              current: true,
              updated_by: 'analyst',
              updated_at: '2026-11-20T09:00:00Z',
              ...assessment,
            },
          }
        : target,
    ),
  };
};

const serve = (
  result: CniptSampleResultOut,
  family: { read_only?: boolean; metadata?: { analyses: string[] } } = {},
) =>
  apiMock.get.mockImplementation((url: string) => {
    if (url === '/families/F1') {
      return Promise.resolve({
        data: {
          family_id: 'F1',
          requests: [], requested_panels: [],
          members: [{ sample_id: 'CFDNA1', role: 'mother', affected: false, sex: 'female' }],
          projects: [],
          metadata: { analyses: ['conventional_nipt'] },
          ...family,
        },
      });
    }
    if (url === '/families/F1/cnipt') {
      return Promise.resolve({ data: { family_id: 'F1', analysis: 'conventional_nipt:ZW1', samples: [result] } });
    }
    if (url.startsWith('/families/F1/pregnancy?')) {
      return Promise.resolve({ data: aPregnancy('conventional_nipt:ZW1', NOT_STATED) });
    }
    return Promise.resolve({ data: {} });
  });

const renderPage = () => renderFamilyRoute('/families/:familyId/cnipt', '/families/F1/cnipt', <FamilyCniptPage />);

describe('FamilyCniptPage', () => {
  it('reads the result for chromosomes 21, 18, 13, the sex chromosomes and segmental CNVs first', async () => {
    serve(sample());
    renderPage();

    const result = await screen.findByRole('region', { name: 'Result of CFDNA1' });
    const [targets] = within(result).getAllByRole('table');
    const rows = within(targets).getAllByRole('row').slice(1);
    // The headline targets, then the one other autosome that is not low risk; each target the
    // intended purpose does not claim says so under its name.
    expect(rows.map((row) => within(row).getByRole('rowheader').firstChild?.textContent)).toEqual([
      'Chromosome 21 (T21)',
      'Chromosome 18 (T18)',
      'Chromosome 13 (T13)',
      'Sex chromosomes',
      'Segmental CNVs',
      'Chromosome 7',
    ]);
    expect(rows.map((row) => within(row).queryByText('outside the validated claim') !== null)).toEqual([
      false,
      false,
      false,
      false,
      true,
      true,
    ]);
    expect(within(result).getByText(/The validated claim covers trisomies 21, 18 and 13/)).toBeInTheDocument();
    expect(within(rows[0]).getByText('High risk')).toBeInTheDocument();
    expect(within(rows[0]).getByText(/concordant with the fetal fraction/)).toBeInTheDocument();
    expect(within(rows[5]).getByText('Inconclusive')).toBeInTheDocument();
    // The other autosomes, folded.
    expect(
      within(result).getByText('Every other autosome (18, each low risk; outside the validated claim)'),
    ).toBeInTheDocument();
  });

  it('says on top whether the pregnancy lies within the validated population, and how ccnv read it', async () => {
    serve(sample({ gestation: 'twin' }), { metadata: { analyses: ['conventional_nipt:ZW1'] } });
    renderPage();

    const line = await screen.findByTestId('pregnancy-statement');
    expect(line).toHaveTextContent(`Pregnancy ZW1. ${NOT_STATED.statement}`);
    expect(screen.getByRole('button', { name: 'Correct the facts' })).toBeInTheDocument();
    const plasma = screen.getByRole('region', { name: 'Sample CFDNA1' });
    expect(within(plasma).getByText('Read by ccnv as').nextElementSibling).toHaveTextContent('a twin pregnancy');
    // Above the result.
    expect(line.compareDocumentPosition(plasma) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('shows the plasma’s fetal fractions, sex, resolution and ccnv’s warnings', async () => {
    serve(sample());
    renderPage();

    const plasma = await screen.findByRole('region', { name: 'Sample CFDNA1' });
    expect(within(plasma).getByText('10.0%')).toBeInTheDocument();
    expect(within(plasma).getByText(/active 8\.5% ± 0\.5% \(FUSED\)/)).toBeInTheDocument();
    expect(within(plasma).getByText(/F · sex-chromosome call XX \(confidence 99\.90%\)/)).toBeInTheDocument();
    expect(within(plasma).getByText('Segmental CNVs are assessed from 3 Mb.')).toBeInTheDocument();
    expect(within(plasma).getByText('ccnv fragmentomics: WARN_HIGH_LEUKOCYTE_DNA')).toBeInTheDocument();
  });

  it('links each finding to the chromosome view, and marks provisional bounds', async () => {
    serve(sample());
    renderPage();

    const findings = await screen.findByRole('region', { name: 'Findings of CFDNA1' });
    expect(within(findings).getByRole('link', { name: 'chr21:0–46,700,000' })).toHaveAttribute(
      'href',
      '/families/F1/chromosome/21?start=0&end=46700000',
    );
    expect(within(findings).getByText('(0.98 × FF)')).toBeInTheDocument();
    const bounds = screen.getByRole('region', { name: 'Bounds of the rule' });
    expect(within(bounds).getByText(/Provisional bounds apply/)).toBeInTheDocument();
    const [fetal, zscore] = within(bounds).getAllByRole('row').slice(1);
    expect(within(fetal).getByText('provisional')).toBeInTheDocument();
    expect(within(fetal).getByText('4.0%')).toBeInTheDocument();
    expect(within(zscore).getByText('QA')).toBeInTheDocument();
  });

  it('names a segmental CNV by its bands, genes and known CNV regions, and an aneuploidy by its bands', async () => {
    const [trisomy] = sample().findings;
    const unnamed = { ...segmentalLoss, chrom: '5', cytoband: null, genes: null, known_cnv_regions: null };
    const genes = { count: 7, dosage_sensitive: [], dosage_unread: 7, dosage_releases: [] };
    const unread = { ...segmentalLoss, chrom: '6', genes };
    const gain = { ...segmentalLoss, chrom: '7', direction: 'gain' as const, genes: { ...genes, dosage_unread: 2 } };
    serve(sample({ findings: [trisomy, segmentalLoss, unnamed, unread, gain] }));
    renderPage();

    const findings = await screen.findByRole('region', { name: 'Findings of CFDNA1' });
    const [aneuploidy, loss, bare, unreadLoss, partlyRead] = within(findings).getAllByRole('row').slice(1);
    expect(within(aneuploidy).getByText('21p13-21q22.3')).toBeInTheDocument();
    expect(within(aneuploidy).queryByText(/gene|region/i)).toBeNull();
    expect(within(loss).getByText('22q11.21-22q12.1')).toBeInTheDocument();
    expect(within(loss).getByText('120 genes, ClinGen HI 3: GENE_A')).toBeInTheDocument();
    expect(within(loss).getByRole('link', { name: 'REGION_A' })).toHaveAttribute('href', '/cnv-details/r1');
    expect(within(loss).getByText('whole region')).toBeInTheDocument();
    // An assembly that cannot answer says so, never "no gene" or "no region".
    expect(within(bare).getByText('No genes loaded for this assembly')).toBeInTheDocument();
    expect(within(bare).getByText('No clinical CNV knowledgebase for this assembly')).toBeInTheDocument();
    // Nor do genes whose ClinGen scores were not read count as "none".
    expect(within(unreadLoss).getByText('7 genes, ClinGen dosage not read')).toBeInTheDocument();
    expect(
      within(partlyRead).getByText('7 genes, none with ClinGen TS 3, ClinGen dosage not read for 2'),
    ).toBeInTheDocument();
  });

  it('says why there is no result', async () => {
    serve(
      sample({
        status: 'no_result',
        no_result_reasons: ['the fetal fraction (3.0%) is below 4.0%'],
        targets: [{ target: '21', verdict: 'no_result', reasons: ['the fetal fraction (3.0%) is below 4.0%'], claimed: true, assessment: null }],
        findings: [],
      }),
    );
    renderPage();

    const result = await screen.findByRole('region', { name: 'Result of CFDNA1' });
    const status = within(result).getByRole('status');
    expect(within(status).getByText('No result')).toBeInTheDocument();
    expect(within(status).getByText('the fetal fraction (3.0%) is below 4.0%')).toBeInTheDocument();
    expect(screen.getByText('No segment reaches the grey zone, and ccnv called none.')).toBeInTheDocument();
  });

  /** The row of chromosome 21 in the result's table. */
  const chromosome21 = async () =>
    (await screen.findByRole('rowheader', { name: 'Chromosome 21 (T21)' })).closest('tr') as HTMLElement;

  it('saves an analyst’s assessment beside the result, with the reason when it does not agree', async () => {
    serve(sample());
    apiMock.put.mockResolvedValue({
      data: { family_id: 'F1', samples: [assessed({ assessment: 'technical_artifact', note: 'One noisy bin.' })] },
    });
    renderPage();

    const row = await chromosome21();
    expect(within(row).getByText('none')).toBeInTheDocument();
    fireEvent.click(within(row).getByRole('button', { name: 'Assess' }));
    const dialog = screen.getByRole('dialog', { name: 'Chromosome 21 (T21) · CFDNA1' });
    const save = within(dialog).getByRole('button', { name: 'Save assessment' });
    expect(save).toBeDisabled();
    fireEvent.click(within(dialog).getByRole('radio', { name: /Agreed with the result/ }));
    expect(save).toBeEnabled();
    // One that does not agree says why.
    fireEvent.click(within(dialog).getByRole('radio', { name: /Technical artefact/ }));
    expect(save).toBeDisabled();
    fireEvent.change(within(dialog).getByRole('textbox', { name: 'Note' }), { target: { value: ' One noisy bin. ' } });
    fireEvent.click(save);

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(apiMock.put).toHaveBeenCalledWith(
      '/families/F1/cnipt/assessment',
      {
        sample_id: 'CFDNA1',
        target: '21',
        assessment: 'technical_artifact',
        note: 'One noisy bin.',
        expected_updated_at: null,
      },
      { params: {} },
    );
    expect(await chromosome21()).toHaveTextContent(
      'Technical artefact: One noisy bin. (analyst, 2026-11-20 09:00 UTC) Change',
    );
  });

  it('says that an assessment was made of an earlier result, and removes it', async () => {
    serve(assessed({ current: false, assessed_verdict: 'inconclusive' }));
    apiMock.put.mockResolvedValue({ data: { family_id: 'F1', samples: [sample()] } });
    renderPage();

    const row = await chromosome21();
    expect(row).toHaveTextContent('made of an earlier result: inconclusive');
    fireEvent.click(within(row).getByRole('button', { name: 'Change' }));
    fireEvent.click(screen.getByRole('button', { name: 'Remove the assessment' }));

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(apiMock.put).toHaveBeenLastCalledWith(
      '/families/F1/cnipt/assessment',
      expect.objectContaining({ assessment: null, note: null, expected_updated_at: '2026-11-20T09:00:00Z' }),
      { params: {} },
    );
    expect(within(await chromosome21()).getByText('none')).toBeInTheDocument();
  });

  it('shows the assessment someone else saved meanwhile, beside the refusal', async () => {
    serve(sample());
    renderPage();
    fireEvent.click(within(await chromosome21()).getByRole('button', { name: 'Assess' }));
    const dialog = screen.getByRole('dialog');
    fireEvent.click(within(dialog).getByRole('radio', { name: /Agreed with the result/ }));
    serve(assessed({ assessment: 'repeat_needed', note: 'Low yield.', updated_by: 'colleague' }));
    apiMock.put.mockRejectedValue({
      response: {
        status: 409,
        data: { detail: { code: 'review_conflict', message: 'This review was changed by colleague after you opened it.' } },
      },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save assessment' }));

    expect(await within(dialog).findByRole('alert')).toHaveTextContent('changed by colleague');
    await waitFor(() => expect(within(dialog).getByRole('radio', { name: /Repeat or new sample needed/ })).toBeChecked());
    expect(within(dialog).getByRole('textbox', { name: 'Note' })).toHaveValue('Low yield.');
  });

  it('shows a reader the assessments without the control', async () => {
    serve(assessed(), { read_only: true });
    renderPage();

    const row = await chromosome21();
    expect(row).toHaveTextContent('Agreed with the result (analyst, 2026-11-20 09:00 UTC)');
    expect(screen.queryByRole('button', { name: /Assess|Change/ })).not.toBeInTheDocument();
  });
});

describe('boundValue', () => {
  it('shows a fraction bound with the decimals its value holds', () => {
    expect(boundValue(0.04, 'fraction')).toBe('4.0%');
    expect(boundValue(0.99, 'fraction')).toBe('99%');
    // A QA bound of 99.5 % is never rounded up to 100 %.
    expect(boundValue(0.995, 'fraction')).toBe('99.5%');
    expect(boundValue(0.9975, 'fraction')).toBe('99.75%');
    expect(boundValue(3, 'Mb')).toBe('3 Mb');
    expect(boundValue(null, 'fraction')).toBe('—');
  });
});
