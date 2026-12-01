import { describe, expect, it } from 'vitest';

import type { SnapshotNiptDiagnosticCandidate, SnapshotNiptRecessiveGene } from '../../../lib/apiSchema.generated';
import {
  SIGNED_NIPT,
  SIGNED_NIPT_COVERAGE_NOTES,
  SIGNED_NIPT_RECESSIVE_GENE,
} from '../../../test/signedAnalysisFixture';
import {
  categoryCountEntries,
  countEntries,
  describeNiptCoverage,
  describeNiptCoverageNotes,
  describeNiptFetalFraction,
  describeNiptFetalSex,
  describeNiptFunnel,
  describeNiptVariant,
  describeSignedDiagnosticCandidate,
  describeSignedGate,
  describeSignedRecessivePair,
  describeSignedRecessiveStatus,
  NIPT_NOT_CLASSIFIED_REASONS,
} from '../signedNiptWording';

// A monogenic NIPT family's NIPT results as the signed view words them (signed_record_nipt.py), in
// the NIPT page's words.
describe('a NIPT family’s NIPT results as worded', () => {
  // REQ-NIPT-020: the record freezes each candidate with what the criteria read of it; the
  // signed view states it all.
  it('words the locked diagnostic candidates with everything the record froze of them', () => {
    const candidate: SnapshotNiptDiagnosticCandidate = {
      variant_id: '7-500-G-GCAGCAG',
      genes: ['GENEC'],
      category: 1,
      cf_vaf: 0.06,
      cf_alt_reads: 30,
      cf_depth: 500,
      father_state: 'absent',
      paternal_transmission_probability: null,
      maternal_allele_probability: null,
      max_population_af: null,
      impact: 'HIGH',
      spliceai_max: null,
      clinvar_pathogenic: false,
      other_cfdna_carriers: 0,
      other_fathers: 0,
      confidence: 'low',
      flags: ['repeat_context'],
    };
    const maternal: SnapshotNiptDiagnosticCandidate = {
      ...candidate,
      variant_id: '7-100-A-G',
      genes: ['GENEA'],
      category: 3,
      cf_vaf: 0.49,
      cf_alt_reads: 980,
      cf_depth: 2000,
      father_state: 'hom_ref',
      maternal_allele_probability: 0.31,
      max_population_af: 0.0002,
      other_cfdna_carriers: 1,
      other_fathers: 2,
      confidence: 'standard',
      flags: [],
    };
    expect(describeSignedDiagnosticCandidate(candidate)).toBe(
      'GENEC 7-500-G-GCAGCAG: category 1, plasma 6.0% (30 of 500 reads), father no call (reference), population AF none, HIGH impact; low confidence: indel in a repeat',
    );
    // A maternal candidate with a low inheritance probability: listed, with its probability.
    expect(describeSignedDiagnosticCandidate(maternal)).toContain('maternal inherited 31.0%');
    // How it recurs in the assay, as the cohort count read it: other plasmas and other fathers.
    expect(describeSignedDiagnosticCandidate(maternal)).toContain(
      'in 1 other cfDNA sample(s), carried by 2 other father(s)',
    );
  });

  it('words the counts, the QC gate and each recessive gene’s status', () => {
    const nipt = SIGNED_NIPT;
    // Counts only, in category order; the quality-filter failures by reason.
    expect(categoryCountEntries(nipt.category_counts)).toEqual([
      [1, 0],
      [7, 3],
    ]);
    expect(countEntries(nipt.quality_failures)).toEqual([
      ['few_alt_reads', 1],
      ['low_vaf', 2],
    ]);
    // The QC gate (REQ-NIPT-021), with the bound it applied.
    expect(describeSignedGate(nipt.checks.expected_fetal_reads)).toBe(
      '30 expected fetal reads (median target depth 600x times half the fetal fraction of 10.0%), below 40. ' +
        'Bound: at least 40 (provisional: QA had not set it).',
    );
    expect(describeSignedGate({ ...nipt.checks.expected_fetal_reads, warn_value: 60, provisional: false })).toMatch(
      /Bound: at least 40, warning below 60 \(set by QA\)\.$/,
    );
    expect(describeSignedRecessiveStatus(nipt.recessive_genes[0])).toBe(
      'Unaffected: affected 0.0%, carrier 2.0%, unaffected 98.0%',
    );
    expect(
      describeSignedRecessiveStatus({
        ...SIGNED_NIPT_RECESSIVE_GENE,
        status: 'affected',
        mode: 'x_linked_son',
        risk: 0.9,
        carrier_probability: 0,
        unaffected_probability: 0.1,
      }),
    ).toBe('Affected (X-linked): affected 90.0%, unaffected 10.0%');
    // One allele surely not inherited, the other not told: never both.
    expect(
      describeSignedRecessiveStatus({ ...SIGNED_NIPT_RECESSIVE_GENE, status: 'carrier_or_unaffected', risk_uses_prior: false }),
    ).toBe('Not affected (carrier status undetermined): affected 0.0%, carrier 2.0%, unaffected 98.0%');
    // The fetal sex not known: each parent's X alleles, nothing told or paired.
    const sexUnknown: SnapshotNiptRecessiveGene = {
      ...SIGNED_NIPT_RECESSIVE_GENE,
      status: 'undetermined',
      mode: 'x_linked_sex_unknown',
      risk: null,
      carrier_probability: null,
      unaffected_probability: null,
      risk_uses_prior: false,
    };
    expect(describeSignedRecessiveStatus(sexUnknown)).toBe('Undetermined (X-linked): not told, the fetal sex is not known');
    expect(describeSignedRecessivePair(sexUnknown)).toBe('');
    // A daughter's X with her father's allele alone; a site both parents carry.
    expect(describeSignedRecessivePair({ ...SIGNED_NIPT_RECESSIVE_GENE, paternal_variant_id: 'X-300-C-T' })).toBe(
      ' (paternal X-300-C-T)',
    );
    expect(
      describeSignedRecessivePair({
        ...SIGNED_NIPT_RECESSIVE_GENE,
        maternal_variant_id: '1-1-A-G',
        paternal_variant_id: '1-1-A-G',
      }),
    ).toBe(' (1-1-A-G, a site both parents carry)');
  });

  it('words the results as the NIPT page does', () => {
    const nipt = SIGNED_NIPT;
    expect(describeNiptFetalFraction(nipt.fetal_fraction)).toBe('not estimated, from 3 category-7 sites');
    expect(
      describeNiptFetalFraction({
        ...nipt.fetal_fraction,
        ff_computed: 0.12,
        ci_low: 0.109,
        ci_high: 0.131,
        ff_median: 0.118,
        n_sites: 1,
      }),
    ).toBe('12.0% (95% CI 10.9%–13.1%) from 1 category-7 site; per-site median 11.8%');
    expect(describeNiptFetalSex(nipt.checks.fetal_sex)).toBe(
      "Indeterminate (the father's X alleles read indeterminate; the plasma's chrY coverage reads indeterminate)",
    );
    expect(describeNiptFunnel(nipt.filter_counts)).toBe(
      '10 cfDNA calls: 2 quality-filtered, 0 artifact-filtered, 8 analysed; 2 paternal alleles without a plasma call of their own',
    );
    expect(describeNiptFunnel({ total_in: 1, passed: 1 })).toBe(
      '1 cfDNA calls: 0 quality-filtered, 0 artifact-filtered, 1 analysed',
    );
    expect(
      describeNiptCoverage({
        targets: 60000,
        median_mean: 800,
        q05_mean: null,
        below_critical: 1500,
        below_advisory: 40000,
        zero_mean: 0,
        incomplete: 1000,
        critical_mean_depth: 300,
        advisory_mean_depth: null,
        fetal_read_depth: null,
        below_fetal_read_depth: null,
        genes: [],
      }),
    ).toBe('median 800x over 60,000 targets; 1,500 below 300x, 1,000 with uncovered bases');
    expect(describeNiptVariant(nipt.variants[0])).toBe(
      'Unclassified (undetermined), confidence 0.99: maternal hom_ref, fetal paternal_not_transmitted; VAF 0.0% (expected 10.0%); plasma reads no call at ~1500× (target coverage); father het · 50.0% · 300×. paternal inherited 0.0%. Other cfDNA samples: unexplained low-VAF in 4 other cfDNA samples (median 1.2%) · maternal in 1 · kept by the recurrence filter: ClinVar calls it (likely) pathogenic.',
    );
    // An allele in no other cfDNA sample says so.
    expect(
      describeNiptVariant({
        ...nipt.variants[0],
        recurrence: { carriers: 0, maternal: 0, paternal_low_vaf: 0, unexplained_low_vaf: 0, unexplained_median_vaf: null, protection: null },
      }),
    ).toMatch(/Other cfDNA samples: in no other cfDNA sample of the assay\.$/);
    expect(NIPT_NOT_CLASSIFIED_REASONS.artifact_list).toBe(
      'it is on the assay’s recurrent-artifact list, which the analysis leaves out',
    );
  });

  it('words the coverage check’s notes the record froze, and what it ran for', () => {
    const notes = SIGNED_NIPT_COVERAGE_NOTES;
    expect(describeNiptCoverageNotes(notes)).toBe(
      'CFDNA1: the coverage BED does not declare whether it holds read depth or a log2 ratio; it is not read as depth. ' +
        'CFDNA1: the WisecondorX coverage holds log2 ratios, not read depth; it is not read as depth. ' +
        'The coverage check ran without a gene or panel, over the family’s region of interest GENEA locus (7:1–1,000).',
    );
    // A check that named no track says so; without a region of interest it read none.
    expect(describeNiptCoverageNotes({ ...notes, notes: [] })).toBe(
      'none. The coverage check ran without a gene or panel, over the family’s region of interest GENEA locus (7:1–1,000).',
    );
    expect(describeNiptCoverageNotes({ ...notes, regions: [], notes: [] })).toBe(
      'none. The coverage check ran without a gene or panel, over no region: the family had no region of interest.',
    );
    // A gene or panel the check ran for is named.
    expect(describeNiptCoverageNotes({ ...notes, gene: 'GENEA', panel: 'Panel 1', notes: [] })).toBe(
      'none. The coverage check ran for gene GENEA and panel Panel 1, over GENEA locus (7:1–1,000).',
    );
  });
});
