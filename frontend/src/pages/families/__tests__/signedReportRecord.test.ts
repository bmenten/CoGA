import { describe, expect, it } from 'vitest';

import {
  ANALYTICAL_SIGN_OFF_STATEMENT,
  categoryCountEntries,
  countEntries,
  coverageTrackCaller,
  describeAlleleReading,
  describeAlleleRule,
  describeBreachedMetric,
  describeSignedDiagnosticCandidate,
  describeSignedGate,
  describeSignedQcMetric,
  describeSignedRecessivePair,
  describeSignedRecessiveStatus,
  describeClinvarCoga,
  describeClinvarCogaChange,
  describeClinvarRelease,
  describeCnvKnowledgebase,
  describeCompoundHetPair,
  describeCoverageContent,
  describeCoverageFiles,
  describeCoverageTrack,
  describeCoverageTracks,
  describeCountCorrections,
  describeCountUnitMargin,
  describeCountUnits,
  describeDiseaseHaplotypes,
  describeEmbryoCall,
  describeEmbryoQc,
  describeFrozenEvidenceValues,
  describeGenePanel,
  describeGeneReferenceReleases,
  describeGenotype,
  describeInherited,
  describeModuleVersions,
  describeNiptCoverage,
  describeNiptCoverageNotes,
  describeNiptFetalFraction,
  describeNiptFetalSex,
  describeNiptFunnel,
  describeNiptVariant,
  describeMixedHomologsRule,
  describeNoCall,
  describeParaphaseCatalogue,
  describePgtInheritance,
  describePgtInputs,
  describePgtMembers,
  describeQcThresholds,
  describeRepeatCall,
  describeRepeatCatalogue,
  describeRepeatLocusCalls,
  describeRepeatThresholds,
  describeReportSections,
  describeSignedDrift,
  describeSignedPhaseCorrections,
  describeSignedQcVerdict,
  describeSignedStructuralDrift,
  describeSmallVariantDescription,
  describeSmallVariantEvidenceChange,
  describeSmallVariantLocus,
  describeStatusRule,
  describeUnreviewedFinding,
  describeStructuralEvidenceChange,
  describeStructuralVariantDescription,
  describeStructuralVariantGenes,
  homologLabel,
  isNiptRecord,
  liveReportSignedNotice,
  liveReportSignedState,
  NIPT_NOT_CLASSIFIED_REASONS,
  paraphaseStatusWords,
  parseSignedReport,
  parseSignedVersionParam,
  reportViewSearch,
  splitNotedDrift,
  type SignedReport,
} from '../signedReportRecord';
import type {
  ClinvarCogaOut,
  PgtAnalysisOut,
  ReportSnapshot,
  SnapshotClassificationDrift,
  SnapshotCnipt,
  SnapshotNipt,
  SnapshotNiptRecessiveGene,
  SnapshotPackageSourceChange,
  SnapshotQcMetric,
  SnapshotReportedStructuralVariant,
  SnapshotReportedVariant,
  SnapshotSmallVariantEvidence,
  SnapshotStructuralClassificationDrift,
  SnapshotStructuralEvidence,
} from '../../../lib/apiSchema.generated';
import { describeCountUnitWarning } from '../../../lib/repeatStatus';
import {
  SIGNED_ANALYSIS,
  SIGNED_COVERAGE_TRACKS,
  SIGNED_GENE_PANELS,
  SIGNED_GENE_REFERENCE,
  SIGNED_PGT_ANALYSIS,
  SIGNED_REFERENCE_DATA,
  SIGNED_REPEAT_EXPANSIONS,
  SIGNED_REPEAT_EXPANSIONS_WITH_CORRECTION,
  SIGNED_VARIANT_DESCRIPTIONS,
} from '../../../test/signedAnalysisFixture';

// The evidence a small-variant classification freezes: the annotation identity,
// ClinVar, and the primary transcript's frequencies and in-silico scores
// (backend small_variant_review_acmg.build_evidence_snapshot).
const FROZEN_EVIDENCE = {
  annotation_version: 'v1',
  annotation_set_hash: 'h1',
  clinvar_coga: [],
  transcript_id: 'ENST00000000001',
  consequence: {},
  frequencies: {
    gnomad_af: 3.1e-5,
    gnomad_annotated: ['exomes', 'genomes'],
    gnomad_exomes_af: 1.2e-5,
    gnomad_genomes_af: 3.1e-5,
    gnomad_popmax_af: 0.0002,
    topmed_af: null,
    gnomad_ac: 4,
    gnomad_hom_count: 0,
    gnomad_hemi_count: null,
  },
  in_silico: {
    cadd_phred: 24.3,
    revel: 0.412,
    spliceai_max: 0.02,
    sift: 'deleterious(0.01)',
    polyphen: 'probably_damaging(0.981)',
    alpha_missense_class: null,
    alpha_missense_pathogenicity: 'high',
  },
  gene_constraint: null,
  captured_at: '2026-06-20T08:30:00+00:00',
} satisfies SnapshotSmallVariantEvidence;

/** A reported small variant's entry, reported by its own tag unless said otherwise. */
const reported = (
  entry: Pick<SnapshotReportedVariant, 'variant_id'> & Partial<SnapshotReportedVariant>,
): SnapshotReportedVariant => ({
  classification: null,
  class_shown: null,
  acmg_class: null,
  acmg: null,
  tags: ['report'],
  note: null,
  evidence_snapshot: null,
  compound_het: null,
  ...entry,
});

const reportedSv = (
  entry: Pick<SnapshotReportedStructuralVariant, 'variant_id'> & Partial<SnapshotReportedStructuralVariant>,
): SnapshotReportedStructuralVariant => ({
  classification: null,
  class_shown: null,
  cnv_class: null,
  cnv_point_total: null,
  cnv_acmg: null,
  tags: ['report'],
  note: null,
  evidence_snapshot: null,
  ...entry,
});

/** A small-variant classification's drift entry, as the drift check lists it. */
const drifted = (
  item: Pick<SnapshotClassificationDrift, 'variant_id' | 'status'> & Partial<SnapshotClassificationDrift>,
): SnapshotClassificationDrift => ({
  acmg_class: null,
  classified_by: null,
  classified_at: null,
  annotation_version_from: null,
  annotation_version_to: null,
  clinvar_coga_from: null,
  clinvar_coga_to: null,
  changed: [],
  evidence_from: null,
  evidence_to: null,
  ...item,
});

const structuralEvidence = (evidence: Partial<SnapshotStructuralEvidence>): SnapshotStructuralEvidence => ({
  source: null,
  sv_type: 'DEL',
  chrom: '18',
  start: 55000000,
  end: 55400000,
  sv_len: null,
  remote_chrom: null,
  remote_start: null,
  gene_symbols: [],
  gene_count: 0,
  pli: null,
  inheritance: null,
  annotation_hash: 'h',
  ...evidence,
});

const structuralDrifted = (
  item: Pick<SnapshotStructuralClassificationDrift, 'variant_id' | 'status'> & Partial<SnapshotStructuralClassificationDrift>,
): SnapshotStructuralClassificationDrift => ({
  classification: null,
  cnv_class: null,
  classified_by: null,
  classified_at: null,
  changed: [],
  evidence_from: null,
  evidence_to: null,
  ...item,
});

const COVERAGE_METRIC = {
  metric_key: 'mean_coverage',
  label: 'Mean coverage',
  unit: '×',
  direction: 'lower_is_worse',
  value: 18,
  warn_value: 20,
  error_value: 10,
  verdict: 'warn',
  warn_profile_key: 'default',
  error_profile_key: 'default',
} satisfies SnapshotQcMetric;

const Q30_METRIC = {
  metric_key: 'q30',
  label: 'Q30',
  unit: '%',
  direction: 'lower_is_worse',
  value: 93,
  warn_value: 85,
  error_value: 80,
  verdict: 'pass',
  warn_profile_key: 'long_read_wgs',
  error_profile_key: 'default',
} satisfies SnapshotQcMetric;

// A complete record of a trio WGS family, as the sign-out freezes it: what the analysis looked
// at from the shared fixture, and the rest here.
const SNAPSHOT: ReportSnapshot = {
  ...SIGNED_ANALYSIS,
  family_id: 'F1',
  analysis_type: null,
  assembly: 'GRCh38',
  modules: [
    { key: 'assembly', label: 'Reference assembly', version: 'GRCh38', detail: '2013-12-01', layer: 'reference', by_modality: null },
    { key: 'gencode', label: 'GENCODE', version: '49', detail: null, layer: 'pipeline', by_modality: { snv: '49', sv: '45' } },
    { key: 'spliceai', label: 'SpliceAI', version: null, detail: null, layer: 'pipeline', by_modality: null },
  ],
  software: { version: '0.1.0', git_sha: 'abc1234def567' },
  drift: {
    checked: 2,
    drifted_count: 1,
    drifted: [drifted({ variant_id: '1-100-A-G', status: 'no_snapshot', acmg_class: 'acmg_class_3' })],
  },
  structural_drift: {
    checked: 3,
    drifted_count: 2,
    drifted: [
      structuralDrifted({
        variant_id: 'sv-1',
        status: 'drifted',
        classified_by: 'bob',
        changed: ['gene_symbols'],
        evidence_from: structuralEvidence({ gene_symbols: ['TCF4', 'TXNL1'], pli: 0.99 }),
        evidence_to: structuralEvidence({ gene_symbols: ['TCF4'], pli: null }),
      }),
      structuralDrifted({ variant_id: 'sv-2', status: 'no_snapshot', cnv_class: 'cnv_class_4' }),
    ],
  },
  sample_qc: {
    overall_status: 'warn',
    application: 'wgs',
    application_label: 'Trio WGS',
    application_summary: 'A proband and both parents.',
    genotype_source: null,
    sex_checks: [
      { sample_id: 'P1', recorded_sex: 'male', inferred_sex: 'male', x_het_rate: 0.01, x_sites: 1000, status: 'pass', message: 'Sex matches.' },
    ],
    relatedness_checks: [
      {
        sample_a: 'F1',
        sample_b: 'P1',
        expected_relationship: 'parent-child',
        inferred_relationship: 'parent-child',
        kinship: 0.25,
        ibs0_rate: 0.001,
        informative_sites: 5000,
        status: 'pass',
        message: 'Parent–child confirmed.',
      },
    ],
    mendelian_checks: [
      { child: 'P1', parents: ['F1'], informative_sites: 5000, mendel_errors: 50, mendel_rate: 0.01, status: 'warn', message: 'Elevated Mendelian-error rate.' },
    ],
    paternity_check: null,
    fetal_sex_check: null,
    category_qc_check: null,
    autosomal_sites: 10000,
    notes: ['Genotypes from the trio callset.'],
  },
  sequencing_qc: {
    analyses: {
      long_read_wgs: {
        profiles: [
          { key: 'long_read_wgs', label: 'Long-read WGS' },
          { key: 'default', label: 'WGS default' },
        ],
        thresholds: {},
        samples: { P1: { verdict: 'warn', metrics: [COVERAGE_METRIC, Q30_METRIC], breached: ['mean_coverage'] } },
      },
    },
    unavailable: null,
  },
  import_incomplete: null,
  import_unfinished: {},
  package_source_changes: [],
  reported_variants: [
    reported({
      variant_id: '17-43000000-A-G',
      classification: 'Likely pathogenic - class 4',
      class_shown: 'Likely pathogenic - class 4',
      acmg_class: 'acmg_class_4',
      acmg: {
        criteria: [
          { code: 'PS3', strength: 'strong', accepted: true, evidence: 'Functional assay.' },
          { code: 'PM2', strength: 'moderate', accepted: true, evidence: null },
          { code: 'BP4', strength: 'supporting', accepted: false, evidence: null },
        ],
        point_total: 6,
        classification: 'Likely pathogenic - class 4',
      },
      tags: ['acmg_class_4', 'report'],
      note: 'Signed interpretation.',
      evidence_snapshot: {
        annotation_version: 'v1',
        annotation_set_hash: 'h1',
        clinvar_coga: [],
        transcript_id: null,
        consequence: {},
        frequencies: {},
        in_silico: {},
        gene_constraint: null,
        captured_at: '2026-06-20T08:30:00+00:00',
      },
    }),
    // Classified through the review tags only, never through ACMG classify.
    reported({ variant_id: '2-200-C-T', class_shown: 'VUS - class 3', tags: ['acmg_class_3', 'report'] }),
  ],
  reported_structural_variants: [
    reportedSv({
      variant_id: '2-1000-50000-DEL---',
      cnv_class: 'cnv_class_5',
      cnv_point_total: 1,
      cnv_acmg: {
        kind: 'loss',
        criteria: [
          { code: '2A', points: 1, accepted: true, evidence: 'Covers the HI region.' },
          { code: '3A', points: 0, accepted: false },
        ],
        point_total: 1,
        classification: 'Pathogenic - class 5',
      },
      note: 'CNV note.',
    }),
  ],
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
  acknowledged_drift: true,
  drift_acknowledgement_reason: 'Reviewed at the case meeting.',
  acknowledged_qc: true,
  qc_acknowledgement_reason: 'Rate explained by low coverage.',
  acknowledged_import_incomplete: false,
  import_incomplete_acknowledgement_reason: null,
  acknowledged_package_source_change: false,
  package_source_change_acknowledgement_reason: null,
  acknowledged_unreviewed_findings: false,
  unreviewed_findings_acknowledgement_reason: null,
};

describe('parseSignedReport', () => {
  it('reads each section the signed record holds', () => {
    const record = parseSignedReport(SNAPSHOT);

    expect(record.familyId).toBe('F1');
    expect(record.assembly).toBe('GRCh38');
    expect(record.modules).toBe(SNAPSHOT.modules);
    // The drift checks as frozen, each entry as the drift check lists it.
    expect(record.drift).toBe(SNAPSHOT.drift);
    expect(record.structuralDrift.drifted.map((item) => [item.variant_id, item.status])).toEqual([
      ['sv-1', 'drifted'],
      ['sv-2', 'no_snapshot'],
    ]);
    expect(record.driftAcknowledgement).toEqual({ acknowledged: true, reason: 'Reviewed at the case meeting.' });
    expect(record.sampleQc.overallStatus).toBe('warn');
    expect(record.sampleQc.applicationLabel).toBe('Trio WGS');
    expect(record.sampleQc.checks).toEqual([
      { label: 'Sex of P1', status: 'pass', message: 'Sex matches.' },
      { label: 'Relatedness of F1 and P1 (expected parent-child)', status: 'pass', message: 'Parent–child confirmed.' },
      { label: 'Mendelian consistency of P1', status: 'warn', message: 'Elevated Mendelian-error rate.' },
    ]);
    expect(record.sampleQc.notes).toEqual(['Genotypes from the trio callset.']);
    expect(record.qcAcknowledgement).toEqual({ acknowledged: true, reason: 'Rate explained by low coverage.' });
    // Each analysis's QC, with the profiles its cut-offs came from, each sample's metrics as measured.
    expect(record.sequencingQc.unavailable).toBeNull();
    const [longRead] = record.sequencingQc.analyses;
    expect(longRead.analysis).toBe('long_read_wgs');
    expect(longRead.profileLabels).toEqual(['Long-read WGS', 'WGS default']);
    expect(longRead.samples).toEqual([{ sampleId: 'P1', verdict: 'warn', metrics: [COVERAGE_METRIC, Q30_METRIC] }]);
    // A breached value with its verdict and limits, one within them as its value alone.
    expect(longRead.samples[0].metrics.map(describeSignedQcMetric)).toEqual([
      'Mean coverage 18 × (Warning; warning 20 ×, fail 10 ×)',
      'Q30 93.0%',
    ]);
    expect(record.importIncomplete).toBeNull();
    expect(record.importUnfinished).toEqual([]);
    expect(record.packageSourceChanges).toEqual([]);
    expect(record.pgtAnalysis).toEqual({ state: 'absent' });
    expect(record.findingReviews).toEqual({ reviews: [], unreviewed: [] });
  });

  it('reads a reported small variant as the live report reads its review, from the record alone', () => {
    const [classified, tagged] = parseSignedReport(SNAPSHOT).reportedVariants;

    expect(classified.variantId).toBe('17-43000000-A-G');
    // The class its review showed, as frozen; the ACMG classification is that class in another
    // case, so no score is shown beside it.
    expect(classified.classification).toBe('Likely pathogenic - class 4');
    expect(classified.score).toBeNull();
    expect(classified.pointTotal).toBe(6);
    // The accepted criteria, the ones the classification rests on, named from the catalogue.
    expect(classified.criteria.map((criterion) => [criterion.code, criterion.strengthLabel])).toEqual([
      ['PS3', 'Strong'],
      ['PM2', 'Moderate'],
    ]);
    expect(classified.criteria[0].evidence).toBe('Functional assay.');
    expect(classified.criteria[0].name).not.toBe('PS3');
    // The record's evidence holds no consequence, frequencies, in-silico scores or gene
    // missense Z: none is read.
    expect(classified.evidence).toEqual({
      clinvarCoga: [],
      annotationVersion: 'v1',
      capturedAt: '2026-06-20T08:30:00+00:00',
      transcriptId: null,
      consequence: [],
      frequencies: [],
      inSilico: [],
      geneConstraint: null,
      geneConstraintSource: null,
    });
    expect(describeFrozenEvidenceValues(classified.evidence!)).toBeNull();

    // No ACMG criteria: the class its review showed, by its class tag; no evidence was frozen.
    expect(tagged.classification).toBe('VUS - class 3');
    expect(tagged.pointTotal).toBeNull();
    expect(tagged.criteria).toEqual([]);
    expect(tagged.evidence).toBeNull();
    // Reported by their own tag: no compound-het pair review is frozen with them.
    expect([classified.compoundHet, tagged.compoundHet]).toEqual([null, null]);
  });

  it('reads the compound-het pair review that reports a variant', () => {
    const pair = {
      partner_variant_ids: ['1-10000-A-G'],
      gene: 'GENE_RECESS',
      classification: 'likely_pathogenic_pair',
      tags: ['report'],
      note: 'In trans in the index.',
      phase_status: 'likely_in_trans',
    };
    const record = parseSignedReport({
      ...SNAPSHOT,
      reported_variants: [
        reported({ variant_id: '1-3001-A-G', tags: [], compound_het: pair }),
        reported({
          variant_id: '1-10000-A-G',
          tags: [],
          compound_het: { partner_variant_ids: ['1-3001-A-G'], gene: null, classification: null, tags: ['report'], note: null, phase_status: null },
        }),
      ],
    });
    const [maternal, paternal] = record.reportedVariants;

    expect(maternal.compoundHet).toBe(pair);
    expect(describeCompoundHetPair(maternal.compoundHet!)).toBe(
      'Reported through its compound-het pair review: paired with 1-10000-A-G in GENE_RECESS (likely in trans); the pair is tagged report and classified likely_pathogenic_pair.',
    );
    expect(describeCompoundHetPair(paternal.compoundHet!)).toBe(
      'Reported through its compound-het pair review: paired with 1-3001-A-G (phase unknown); the pair is tagged report.',
    );
  });

  it('reads the frequencies and in-silico scores frozen with a classification', () => {
    const record = parseSignedReport({
      ...SNAPSHOT,
      reported_variants: [reported({ variant_id: '17-43000000-A-G', acmg_class: 'acmg_class_4', evidence_snapshot: FROZEN_EVIDENCE })],
    });
    const [variant] = record.reportedVariants;

    expect(variant.evidence?.transcriptId).toBe('ENST00000000001');
    // Every value the record holds, in the order a reviewer reads them, written as the report
    // writes it; one without a value reads as none.
    expect(variant.evidence?.frequencies).toEqual([
      { label: 'gnomAD AF', value: '3.10e-5' },
      { label: 'gnomAD datasets', value: 'exomes and genomes' },
      { label: 'gnomAD exomes AF', value: '1.20e-5' },
      { label: 'gnomAD genomes AF', value: '3.10e-5' },
      { label: 'gnomAD popmax AF', value: '0.0002' },
      { label: 'TOPMed AF', value: null },
      { label: 'gnomAD allele count', value: '4' },
      { label: 'gnomAD homozygotes', value: '0' },
      { label: 'gnomAD hemizygotes', value: null },
    ]);
    expect(variant.evidence?.inSilico).toEqual([
      { label: 'CADD', value: '24.3' },
      { label: 'REVEL', value: '0.412' },
      { label: 'SpliceAI', value: '0.02' },
      { label: 'SIFT', value: 'deleterious(0.01)' },
      { label: 'PolyPhen', value: 'probably_damaging(0.981)' },
      { label: 'AlphaMissense class', value: null },
      { label: 'AlphaMissense score', value: null },
    ]);
    expect(describeFrozenEvidenceValues(variant.evidence!)).toBe(
      'Read from its primary transcript ENST00000000001: population frequencies gnomAD AF 3.10e-5, ' +
        'gnomAD datasets exomes and genomes, gnomAD exomes AF 1.20e-5, gnomAD genomes AF 3.10e-5, gnomAD popmax AF 0.0002, TOPMed AF not annotated, ' +
        'gnomAD allele count 4, gnomAD homozygotes 0 and gnomAD hemizygotes not annotated; in silico scores ' +
        'CADD 24.3, REVEL 0.412, SpliceAI 0.02, SIFT deleterious(0.01), PolyPhen probably_damaging(0.981), ' +
        'AlphaMissense class not annotated and AlphaMissense score not annotated.',
    );
    // Evidence that freezes no gene constraint (no missense variant) reads none.
    expect(variant.evidence?.geneConstraint).toBeNull();
  });

  it("reads a multi-allelic record's ALT and VEP's MAX_AF frozen with a classification", () => {
    const record = parseSignedReport({
      ...SNAPSHOT,
      reported_variants: [
        reported({
          variant_id: '1-101-A-G,T',
          acmg_class: 'acmg_class_4',
          evidence_snapshot: {
            ...FROZEN_EVIDENCE,
            consequence: { effect: 'stop_gained', impact: 'HIGH', lof: 'HC', alt_allele: 'T' },
            frequencies: { ...FROZEN_EVIDENCE.frequencies, max_af: 0.012 },
          },
        }),
      ],
    });
    const [variant] = record.reportedVariants;

    expect(variant.evidence?.consequence).toContainEqual({ label: 'of ALT', value: 'T' });
    expect(variant.evidence?.frequencies).toContainEqual({ label: 'VEP MAX_AF', value: '0.012' });
    expect(describeFrozenEvidenceValues(variant.evidence!)).toContain('LoF HC and of ALT T;');
  });

  it('reads the consequence, the LoF call and the gene missense Z frozen with a classification', () => {
    const record = parseSignedReport({
      ...SNAPSHOT,
      reported_variants: [
        reported({
          variant_id: '17-43000000-A-G',
          acmg_class: 'acmg_class_4',
          evidence_snapshot: {
            ...FROZEN_EVIDENCE,
            consequence: { effect: 'missense_variant', impact: 'MODERATE', lof: null },
            gene_constraint: { gene_missense_z: 3.521, gene_missense_z_source: 'gene_profile' },
          },
        }),
        // A stop gained: no missense Z is frozen for it, as PP2 does not read one.
        reported({
          variant_id: '17-43000100-C-T',
          acmg_class: 'acmg_class_5',
          evidence_snapshot: { ...FROZEN_EVIDENCE, consequence: { effect: 'stop_gained', impact: 'HIGH', lof: 'HC' } },
        }),
      ],
    });
    const [variant, stopGained] = record.reportedVariants;

    expect(variant.evidence?.consequence).toEqual([
      { label: 'consequence', value: 'missense_variant' },
      { label: 'impact', value: 'MODERATE' },
      { label: 'LoF', value: null },
    ]);
    expect(variant.evidence?.geneConstraint).toEqual([{ label: 'gnomAD missense Z', value: '3.52' }]);
    // The consequence first, read from the primary transcript; the missense Z is the gene's.
    expect(describeFrozenEvidenceValues(variant.evidence!)).toBe(
      'Read from its primary transcript ENST00000000001: consequence missense_variant, impact MODERATE and LoF ' +
        'not annotated; population frequencies gnomAD AF 3.10e-5, gnomAD datasets exomes and genomes, ' +
        'gnomAD exomes AF 1.20e-5, gnomAD genomes AF ' +
        '3.10e-5, gnomAD popmax AF 0.0002, TOPMed AF not annotated, gnomAD allele count 4, gnomAD homozygotes 0 ' +
        'and gnomAD hemizygotes not annotated; in silico scores CADD 24.3, REVEL 0.412, SpliceAI 0.02, SIFT ' +
        'deleterious(0.01), PolyPhen probably_damaging(0.981), AlphaMissense class not annotated and ' +
        "AlphaMissense score not annotated. From its gene's profile: gnomAD missense Z 3.52.",
    );
    // The stop gained's record holds no missense Z, and says nothing of one.
    expect(stopGained.evidence?.geneConstraint).toBeNull();
    expect(describeFrozenEvidenceValues(stopGained.evidence!)).toMatch(
      /^Read from its primary transcript ENST00000000001: consequence stop_gained, impact HIGH and LoF HC; .*score not annotated\.$/,
    );
    // A missense Z the gene's profile did not hold, or one that is no number, reads as none.
    const without = parseSignedReport({
      ...SNAPSHOT,
      reported_variants: [
        reported({
          variant_id: '17-43000000-A-G',
          evidence_snapshot: {
            ...FROZEN_EVIDENCE,
            transcript_id: null,
            consequence: { effect: null, impact: 'MODERATE' },
            frequencies: {},
            in_silico: {},
            gene_constraint: { gene_missense_z: 'high', gene_missense_z_source: 'gene_profile' },
          },
        }),
      ],
    }).reportedVariants[0].evidence!;
    expect(describeFrozenEvidenceValues(without)).toBe(
      "Read from its primary transcript: consequence not annotated and impact MODERATE. From its gene's " +
        'profile: gnomAD missense Z not annotated.',
    );
  });

  it('says where the frozen missense Z PP2 read came from', () => {
    // PP2 reads the gene profile's missense Z, else the VCF's own MISSENSE_Z; the snapshot freezes
    // the value with its source.
    const missenseZ = (gene_constraint: Record<string, number | string | null>) =>
      parseSignedReport({
        ...SNAPSHOT,
        reported_variants: [
          reported({
            variant_id: '17-43000000-A-G',
            evidence_snapshot: { ...FROZEN_EVIDENCE, frequencies: {}, in_silico: {}, gene_constraint },
          }),
        ],
      }).reportedVariants[0].evidence!;

    const fromVcf = missenseZ({ gene_missense_z: 4.2, gene_missense_z_source: 'vcf' });
    expect(fromVcf.geneConstraint).toEqual([{ label: 'gnomAD missense Z', value: '4.20' }]);
    expect(fromVcf.geneConstraintSource).toBe('vcf');
    expect(describeFrozenEvidenceValues(fromVcf)).toBe(
      "From the VCF's MISSENSE_Z, as its gene's profile held none: gnomAD missense Z 4.20.",
    );
    const fromProfile = missenseZ({ gene_missense_z: 3.521, gene_missense_z_source: 'gene_profile' });
    expect(describeFrozenEvidenceValues(fromProfile)).toBe("From its gene's profile: gnomAD missense Z 3.52.");
    // Neither held one: the record says so, rather than "not annotated" in one of them.
    const neither = missenseZ({ gene_missense_z: null, gene_missense_z_source: null });
    expect(neither.geneConstraintSource).toBeNull();
    expect(describeFrozenEvidenceValues(neither)).toBe("Neither its gene's profile nor the VCF held a gnomAD missense Z.");
    // A source CoGA has no words for is named as the record holds it.
    expect(describeFrozenEvidenceValues(missenseZ({ gene_missense_z: 3.6, gene_missense_z_source: 'dbnsfp' }))).toBe(
      'From dbnsfp: gnomAD missense Z 3.60.',
    );
    // A value whose source the record does not name is not given one.
    expect(describeFrozenEvidenceValues(missenseZ({ gene_missense_z: 3.6, gene_missense_z_source: 7 }))).toBe(
      'gnomAD missense Z 3.60, from a source the record does not name.',
    );
  });

  it('reads what moved in a classification’s frozen values when the version was signed', () => {
    const record = parseSignedReport({
      ...SNAPSHOT,
      drift: {
        checked: 1,
        drifted_count: 1,
        drifted: [
          drifted({
            variant_id: '17-43000000-A-G',
            status: 'drifted',
            changed: ['revel', 'annotations'],
            evidence_from: { revel: 0.412 },
            evidence_to: { revel: 0.951 },
            classified_by: 'alice',
          }),
        ],
      },
    });
    const [item] = record.drift.drifted;
    expect(describeSignedDrift(item)).toBe('REVEL 0.412 → 0.951');
  });

  it('reads a reported structural variant with its ClinGen CNV scoring', () => {
    const [sv] = parseSignedReport(SNAPSHOT).reportedStructuralVariants;

    expect(sv.variantId).toBe('2-1000-50000-DEL---');
    // Its review shows no class: Not classified, with the CNV scoring beside it as the score.
    expect(sv.classification).toBeNull();
    expect(sv.score).toBe('Pathogenic - class 5');
    expect(sv.pointTotal).toBe(1);
    expect(sv.criteria).toEqual([
      {
        code: '2A',
        name: 'Complete overlap of an established haploinsufficient (HI) gene/region',
        points: 1,
        evidence: 'Covers the HI region.',
      },
    ]);
    expect(sv.note).toBe('CNV note.');
  });

  it("names a gain's criterion from the gain catalogue", () => {
    const [gain] = parseSignedReport({
      ...SNAPSHOT,
      reported_structural_variants: [
        reportedSv({
          variant_id: '3-100-900-DUP---',
          cnv_class: 'cnv_class_3',
          cnv_acmg: { kind: 'gain', criteria: [{ code: '2A', points: 1, accepted: true }] },
        }),
      ],
    }).reportedStructuralVariants;

    expect(gain.variantId).toBe('3-100-900-DUP---');
    // No class shown and no scoring classification: no score either.
    expect(gain.classification).toBeNull();
    expect(gain.score).toBeNull();
    expect(gain.pointTotal).toBeNull();
    expect(gain.criteria).toEqual([
      { code: '2A', name: 'Complete overlap of an established triplosensitive (TS) gene/region', points: 1, evidence: null },
    ]);
  });

  // The owner's decision of 2026-11-10: a record freezes the class each reported
  // variant's review showed (class_shown), by the family page's rule; the signed version shows
  // it, with the ACMG (or CNV) score beside it when that is another class.
  it('reads the class a reported small variant’s review showed, and the ACMG score beside it', () => {
    const acmg = {
      criteria: [{ code: 'PVS1', strength: 'very_strong', accepted: true }],
      point_total: 8,
      classification: 'Likely pathogenic - class 4',
    };
    const [overridden, tagOnly, wordBeforeTag, wordOnly, none, agreed] = parseSignedReport({
      ...SNAPSHOT,
      reported_variants: [
        reported({ variant_id: '1-2000-C-T', classification: 'VUS - class 3', class_shown: 'VUS - class 3', acmg_class: 'acmg_class_4', acmg, tags: ['acmg_class_3', 'report'] }),
        reported({ variant_id: '1-3000-G-A', class_shown: 'Likely pathogenic - class 4', tags: ['acmg_class_4', 'report'] }),
        reported({ variant_id: '1-4000-T-C', classification: 'VUS', class_shown: 'VUS - class 3', tags: ['acmg_class_4', 'report'] }),
        reported({ variant_id: '1-5000-A-T', classification: 'Pathogenic', class_shown: 'Pathogenic - class 5' }),
        // A review that showed no class beside an ACMG classification: Not classified, the score beside.
        reported({ variant_id: '1-6000-C-G', acmg }),
        // The score that is the class shown: no score beside.
        reported({ variant_id: '1-7000-AG-A', class_shown: 'Likely pathogenic - class 4', acmg, tags: ['acmg_class_4'] }),
      ],
    }).reportedVariants;

    // The class the analyst chose, the ACMG score it overrode beside it, with its points.
    expect([overridden.classification, overridden.score, overridden.pointTotal]).toEqual([
      'VUS - class 3',
      'Likely pathogenic - class 4',
      8,
    ]);
    expect([tagOnly.classification, tagOnly.score]).toEqual(['Likely pathogenic - class 4', null]);
    expect([wordBeforeTag.classification, wordBeforeTag.score]).toEqual(['VUS - class 3', null]);
    expect([wordOnly.classification, wordOnly.score]).toEqual(['Pathogenic - class 5', null]);
    expect([none.classification, none.score]).toEqual([null, 'Likely pathogenic - class 4']);
    expect([agreed.classification, agreed.score, agreed.pointTotal]).toEqual(['Likely pathogenic - class 4', null, 8]);
  });

  it('reads the class a reported SV’s review showed, its CNV scoring the score, never the class', () => {
    const scoring = {
      kind: 'loss' as const,
      criteria: [{ code: '2A', points: 1, accepted: true }],
      point_total: 1,
      classification: 'Pathogenic - class 5',
    };
    const [tagOnly, scored, cleared] = parseSignedReport({
      ...SNAPSHOT,
      reported_structural_variants: [
        reportedSv({ variant_id: '1-20000-20000-BND-5-3000000-3000000', class_shown: 'Likely pathogenic - class 4', tags: ['acmg_class_4', 'report'] }),
        reportedSv({ variant_id: '1-7000-12000-DEL---', classification: 'Pathogenic - class 5', class_shown: 'Pathogenic - class 5', cnv_class: 'cnv_class_5', cnv_point_total: 1, cnv_acmg: scoring }),
        // Its text cleared: no class shown, the CNV scoring beside it.
        reportedSv({ variant_id: '1-7000-12000-DEL---', cnv_class: 'cnv_class_5', cnv_point_total: 1, cnv_acmg: scoring }),
      ],
    }).reportedStructuralVariants;
    expect([tagOnly.classification, tagOnly.score, tagOnly.pointTotal]).toEqual(['Likely pathogenic - class 4', null, null]);
    expect([scored.classification, scored.score, scored.pointTotal]).toEqual(['Pathogenic - class 5', null, 1]);
    expect([cleared.classification, cleared.score, cleared.pointTotal]).toEqual([null, 'Pathogenic - class 5', 1]);
  });

  it('reads an incomplete import and QC cut-offs that could not be resolved', () => {
    const record = parseSignedReport({
      ...SNAPSHOT,
      import_incomplete: {
        at: '2026-06-01T09:00:00+00:00',
        failed_datasets: ['sv'],
        imported_datasets: ['snv'],
        job_id: 'job-1',
        failed_jobs: { sv: 'job-1' },
        failed_analysis_types: { sv: ['long_read_wgs'] },
      },
      acknowledged_import_incomplete: true,
      import_incomplete_acknowledgement_reason: 'SVs not requested.',
      sequencing_qc: { analyses: {}, unavailable: 'QC thresholds could not be resolved' },
    });

    expect(record.importIncomplete).toEqual({
      at: '2026-06-01T09:00:00+00:00',
      failedDatasets: ['sv'],
      importedDatasets: ['snv'],
      jobId: 'job-1',
      failedJobs: { sv: 'job-1' },
      withoutJob: [],
      failedAnalysisTypes: { sv: ['long_read_wgs'] },
    });
    expect(record.importAcknowledgement).toEqual({ acknowledged: true, reason: 'SVs not requested.' });
    expect(record.sequencingQc).toEqual({ unavailable: 'QC thresholds could not be resolved', analyses: [] });
  });

  it('reads a package folder that had changed or gone after its import, with its acknowledgement', () => {
    const change: SnapshotPackageSourceChange = {
      analysis_type: 'monogenic_nipt',
      delivery_id: 'd1',
      folder: 'FAM1',
      kind: 'changed',
      imported_fingerprint: 'a'.repeat(64),
      fingerprint: 'b'.repeat(64),
      listed: true,
      added: ['qc/report.html'],
      removed: [],
      changed: ['alignments/PROBAND.cram'],
      added_count: 1,
      removed_count: 0,
      changed_count: 1,
      detected_at: '2026-11-11T10:00:00+00:00',
      found_at_sign_out: false,
      archived: null,
    };
    const record = parseSignedReport({
      ...SNAPSHOT,
      // One per analysis the family was imported for.
      package_source_changes: [change],
      acknowledged_package_source_change: true,
      package_source_change_acknowledgement_reason: 'CRAM re-aligned from the same reads.',
    });

    expect(record.packageSourceChanges).toEqual([change]);
    expect(record.packageSourceAcknowledgement).toEqual({
      acknowledged: true,
      reason: 'CRAM re-aligned from the same reads.',
    });
    // A gone folder a superuser had confirmed as archived, and a change the sign-out found itself.
    const archived = parseSignedReport({
      ...SNAPSHOT,
      package_source_changes: [
        {
          ...change,
          kind: 'gone',
          fingerprint: null,
          listed: false,
          added: [],
          changed: [],
          added_count: null,
          removed_count: null,
          changed_count: null,
          found_at_sign_out: true,
          archived: { archived_at: '2026-11-11T11:00:00+00:00', archived_by: 'superuser', reason: 'Archived to tape.' },
        },
      ],
      acknowledged_package_source_change: false,
    });
    expect(archived.packageSourceChanges).toMatchObject([
      { kind: 'gone', found_at_sign_out: true, archived: { archived_by: 'superuser', reason: 'Archived to tape.' } },
    ]);
    expect(archived.packageSourceAcknowledgement).toEqual({ acknowledged: false, reason: null });
  });

  it('reads an import that had not finished when the version was signed', () => {
    const record = parseSignedReport({
      ...SNAPSHOT,
      import_unfinished: {
        'job-2': {
          job_id: 'job-2',
          at: '2026-10-02T09:12:00+00:00',
          analysis_type: 'long_read_wgs',
          datasets: ['haplotypes', 'snv'],
          finished_datasets: ['snv'],
          whole_family: false,
        },
        'upload-3': {
          job_id: null,
          at: '2026-10-01T09:12:00+00:00',
          analysis_type: null,
          datasets: ['sv'],
          finished_datasets: [],
          whole_family: true,
        },
      },
      acknowledged_import_incomplete: true,
      import_incomplete_acknowledgement_reason: 'Haplotypes not used for this referral.',
    });

    // Oldest first; an upload's mark is no restore, whatever it froze.
    expect(record.importUnfinished).toEqual([
      {
        key: 'upload-3',
        jobId: null,
        at: '2026-10-01T09:12:00+00:00',
        analysisType: null,
        datasets: ['sv'],
        finishedDatasets: [],
        wholeFamily: false,
      },
      {
        key: 'job-2',
        jobId: 'job-2',
        at: '2026-10-02T09:12:00+00:00',
        analysisType: 'long_read_wgs',
        datasets: ['haplotypes', 'snv'],
        finishedDatasets: ['snv'],
        wholeFamily: false,
      },
    ]);
    expect(record.importIncomplete).toBeNull();
    expect(record.importAcknowledgement).toEqual({
      acknowledged: true,
      reason: 'Haplotypes not used for this referral.',
    });
  });

  it("reads a NIPT family's cfDNA checks among its Sample QC checks", () => {
    const record = parseSignedReport({
      ...SNAPSHOT,
      sample_qc: {
        ...SNAPSHOT.sample_qc,
        application: 'nipt',
        relatedness_checks: [],
        mendelian_checks: [],
        paternity_check: {
          father: 'FATHER1',
          hom_alt_transmitted: 36,
          hom_alt_not_transmitted: 4,
          het_transmitted: 20,
          het_not_transmitted: 20,
          status: 'pass',
          message: 'Paternity confirmed.',
        },
        fetal_sex_check: {
          inferred_sex: 'indeterminate',
          x_transmitted: 1,
          x_not_transmitted: 1,
          informative_sites: 2,
          status: 'warn',
          message: 'Fetal sex indeterminate.',
        },
        category_qc_check: {
          denovo: 0,
          paternal_absent: 1,
          maternal_informative: 10,
          maternal_inherited: 5,
          maternal_inherited_rate: 0.5,
          status: 'fail',
          message: 'Too few category-7 sites.',
        },
      },
    });

    expect(record.sampleQc.application).toBe('nipt');
    expect(record.sampleQc.checks).toEqual([
      { label: 'Sex of P1', status: 'pass', message: 'Sex matches.' },
      { label: 'Paternity (cfDNA) of FATHER1', status: 'pass', message: 'Paternity confirmed.' },
      { label: 'Fetal sex (cfDNA)', status: 'warn', message: 'Fetal sex indeterminate.' },
      { label: 'cfDNA category distribution', status: 'fail', message: 'Too few category-7 sites.' },
    ]);
  });
});

describe('the signed report’s wording', () => {
  it('lists the module versions as the footer does, each modality where they differ', () => {
    expect(describeModuleVersions(parseSignedReport(SNAPSHOT).modules)).toBe(
      'Reference assembly GRCh38 (2013-12-01) · GENCODE 49 (snv), 45 (sv)',
    );
    expect(describeModuleVersions([{ key: 'spliceai', version: null }])).toBeNull();
  });

  // REQ-TRACE-016: the gate of calls without a review lists each abnormal call, and a section
  // whose calls could not be read (the backend lists it with no key), as its calls cannot be
  // checked.
  it('names each finding without a review, and a section whose calls could not be read', () => {
    const { unreviewed } = parseSignedReport({
      ...SNAPSHOT,
      unreviewed_findings: [
        {
          kind: 'repeat',
          key: 'HD_HTT',
          gene: 'HTT',
          status: 'pathogenic',
          samples: [
            { sample: 'PROBAND', status: 'pathogenic', near_boundary: false },
            { sample: 'MOTHER', status: 'intermediate', near_boundary: true },
          ],
        },
        { kind: 'paraphase', key: 'smn1', gene: null, status: 'no_call', samples: [{ sample: 'PROBAND', status: 'no_call', near_boundary: false }] },
        { kind: 'paraphase', key: null, gene: null, status: 'unreadable', samples: [] },
      ],
    }).findingReviews;
    const [repeat, paraphase, unreadable] = unreviewed;
    expect(describeUnreviewedFinding(repeat)).toBe(
      'HTT (repeat locus): PROBAND pathogenic, MOTHER intermediate (near a boundary)',
    );
    // Without a gene, by its key.
    expect(describeUnreviewedFinding(paraphase)).toBe('smn1 (Paraphase region): PROBAND no call');
    expect(describeUnreviewedFinding(unreadable)).toBe('The Paraphase region calls could not be read');
  });

  it('says why a classification counted as drift when the version was signed', () => {
    const item = (overrides: Partial<SnapshotClassificationDrift> & Pick<SnapshotClassificationDrift, 'status'>) =>
      drifted({ variant_id: 'v', ...overrides });
    expect(describeSignedDrift(item({ status: 'no_snapshot' }))).toBe(
      'no frozen evidence (not saved through ACMG classify)',
    );
    expect(describeSignedDrift(item({ status: 'variant_missing' }))).toBe('no longer present in the data');
    expect(describeSignedDrift(item({ status: 'unknown' }))).toBe('its evidence could not be compared');
    expect(describeSignedDrift(item({ status: 'drifted' }))).toBe('annotation set changed');
    expect(describeSignedDrift(item({ status: 'drifted', changed: ['annotations'] }))).toBe('annotation set changed');
    // What moved in the frozen frequencies and in-silico scores, after the ClinVar classification.
    expect(
      describeSignedDrift(
        item({
          status: 'drifted',
          clinvar_coga_from: [
            { alt: 'G', status: 'in_release', release: '2026-11-15', classification: 'Uncertain_significance', review_status: null, stars: null, conditions: [], variation_id: null, included_only: false },
          ],
          clinvar_coga_to: [
            { alt: 'G', status: 'in_release', release: '2026-11-22', classification: 'Pathogenic', review_status: null, stars: null, conditions: [], variation_id: null, included_only: false },
          ],
          changed: ['clinvar_coga', 'gnomad_af', 'revel', 'annotations'],
          evidence_from: { gnomad_af: 3.1e-5, revel: 0.412 },
          evidence_to: { gnomad_af: 0.012, revel: 0.951 },
        }),
      ),
    ).toBe(
      'ClinVar 2026-11-15: Uncertain significance → ClinVar 2026-11-22: Pathogenic; gnomAD AF 3.10e-5 → 0.012; REVEL 0.412 → 0.951',
    );
    // The gnomAD datasets the callset was annotated with, which PM2 reads, by name.
    expect(
      describeSignedDrift(
        item({
          status: 'drifted',
          changed: ['gnomad_annotated', 'annotations'],
          evidence_from: { gnomad_annotated: ['exomes', 'genomes'] },
          evidence_to: { gnomad_annotated: null },
        }),
      ),
    ).toBe('gnomAD datasets exomes and genomes → n/a');
  });

  it('names what moved in a small-variant classification’s frozen values', () => {
    expect(
      describeSmallVariantEvidenceChange(
        ['transcript_id', 'revel', 'sift', 'gnomad_hom_count'],
        { transcript_id: 'ENST00000000001', revel: null, sift: 'tolerated(0.2)', gnomad_hom_count: 0 },
        { transcript_id: 'ENST00000000002', revel: 0.7, sift: 'deleterious(0.01)', gnomad_hom_count: 2 },
      ),
    ).toBe(
      'primary transcript ENST00000000001 → ENST00000000002; gnomAD homozygotes 0 → 2; REVEL n/a → 0.700; ' +
        'SIFT tolerated(0.2) → deleterious(0.01)',
    );
    // Two values that differ past the digits the report writes are written in full.
    expect(describeSmallVariantEvidenceChange(['revel'], { revel: 0.4121 }, { revel: 0.4124 })).toBe(
      'REVEL 0.4121 → 0.4124',
    );
    // Only the annotation set moved: nothing to name.
    expect(describeSmallVariantEvidenceChange(['annotations'], {}, {})).toBeNull();
    expect(describeSmallVariantEvidenceChange(['revel'], null, null)).toBe('REVEL n/a → n/a');
  });

  it('names a moved consequence, LoF call or gene missense Z, in the order a reviewer reads them', () => {
    // A missense variant called a stop gained now: the missense Z is read for no other
    // variant, so it is gone, not moved.
    expect(
      describeSmallVariantEvidenceChange(
        ['effect', 'impact', 'lof', 'revel', 'gene_missense_z', 'annotations'],
        { effect: 'missense_variant', impact: 'MODERATE', lof: null, revel: 0.412, gene_missense_z: 2.95 },
        { effect: 'stop_gained', impact: 'HIGH', lof: 'HC', revel: 0.951 },
      ),
    ).toBe(
      'consequence missense_variant → stop_gained; impact MODERATE → HIGH; LoF n/a → HC; REVEL 0.412 → 0.951; ' +
        'gnomAD missense Z 2.95 → n/a',
    );
    // Two values that differ past the two digits a missense Z is written with are written in full.
    expect(describeSmallVariantEvidenceChange(['gene_missense_z'], { gene_missense_z: 3.091 }, { gene_missense_z: 3.089 })).toBe(
      'gnomAD missense Z 3.091 → 3.089',
    );
  });

  it('names the source of a missense Z read from elsewhere', () => {
    const profile = { gene_missense_z: 3.52, gene_missense_z_source: 'gene_profile' };
    // The same value, read from the VCF now that the gene profile holds none.
    expect(
      describeSmallVariantEvidenceChange(['gene_missense_z_source'], profile, {
        gene_missense_z: 3.52,
        gene_missense_z_source: 'vcf',
      }),
    ).toBe('gnomAD missense Z 3.52 (gene profile) → 3.52 (VCF)');
    // The value and its source.
    expect(
      describeSmallVariantEvidenceChange(
        ['gene_missense_z', 'gene_missense_z_source'],
        { gene_missense_z: 4.2, gene_missense_z_source: 'vcf' },
        profile,
      ),
    ).toBe('gnomAD missense Z 4.20 (VCF) → 3.52 (gene profile)');
    // Gone with the missense consequence: neither is read now.
    expect(
      describeSmallVariantEvidenceChange(['effect', 'gene_missense_z', 'gene_missense_z_source'], profile, {
        effect: 'stop_gained',
      }),
    ).toBe('consequence n/a → stop_gained; gnomAD missense Z 3.52 (gene profile) → n/a');
    // Only the value moved: as before, without the source.
    expect(
      describeSmallVariantEvidenceChange(['gene_missense_z'], profile, { ...profile, gene_missense_z: 2.95 }),
    ).toBe('gnomAD missense Z 3.52 → 2.95');
  });

  it('reads a moved consequence, LoF call and gene missense Z in the drift a version was signed with', () => {
    const record = parseSignedReport({
      ...SNAPSHOT,
      drift: {
        checked: 2,
        drifted_count: 2,
        drifted: [
          // A missense variant whose gene's profile was refreshed.
          drifted({
            variant_id: '12-40100301-C-T',
            status: 'drifted',
            changed: ['gene_missense_z'],
            evidence_from: { effect: 'missense_variant', gene_missense_z: 2.95 },
            evidence_to: { effect: 'missense_variant', gene_missense_z: 3.52 },
            classified_by: 'alice',
          }),
          // A stop gained, re-annotated: it froze no missense Z.
          drifted({
            variant_id: '12-40100501-G-T',
            status: 'drifted',
            changed: ['effect', 'lof', 'annotations'],
            evidence_from: { effect: 'stop_gained', lof: 'LC' },
            evidence_to: { effect: 'stop_gained&splice_region_variant', lof: 'HC' },
            classified_by: 'alice',
          }),
        ],
      },
    });
    const [missense, stopGained] = record.drift.drifted;
    expect(describeSignedDrift(missense)).toBe('gnomAD missense Z 2.95 → 3.52');
    expect(describeSignedDrift(stopGained)).toBe('consequence stop_gained → stop_gained&splice_region_variant; LoF LC → HC');
  });

  it('reads each ALT’s ClinVar value as frozen, and what moved in it at sign-out', () => {
    const value = (overrides: Partial<ClinvarCogaOut>): ClinvarCogaOut => ({
      alt: 'A',
      status: 'in_release',
      release: '2026-11-15',
      classification: 'Uncertain_significance',
      review_status: 'criteria provided, single submitter',
      stars: 1,
      conditions: ['Synthetic disorder 1'],
      variation_id: 900001,
      included_only: false,
      ...overrides,
    });
    const record = parseSignedReport({
      ...SNAPSHOT,
      reported_variants: [
        reported({
          variant_id: '1-100-G-A,T',
          evidence_snapshot: {
            ...FROZEN_EVIDENCE,
            clinvar_coga: [value({}), value({ alt: 'T', status: 'not_in_release', classification: null })],
          },
        }),
      ],
      drift: {
        checked: 2,
        drifted_count: 1,
        drifted: [
          drifted({
            variant_id: '1-100-G-A',
            status: 'drifted',
            clinvar_coga_from: [value({})],
            clinvar_coga_to: [value({ release: '2026-11-22', classification: 'Likely_pathogenic' })],
            changed: ['clinvar_coga'],
          }),
          drifted({
            variant_id: '2-200-C-A',
            status: 'noted',
            clinvar_coga_from: [value({})],
            clinvar_coga_to: [value({ release: '2026-11-22', review_status: 'reviewed by expert panel', stars: 3 })],
          }),
        ],
      },
    });

    const [variant] = record.reportedVariants;
    expect(variant.evidence!.clinvarCoga.map((entry) => entry.alt)).toEqual(['A', 'T']);
    expect(describeClinvarCoga(variant.evidence!.clinvarCoga)).toBe(
      'ClinVar 2026-11-15 for A: Uncertain significance ★☆☆☆ (criteria provided, single submitter); ' +
        'ClinVar 2026-11-15 for T: not in this release',
    );
    expect(describeClinvarCoga([])).toBeNull();

    const [moved, noted] = record.drift.drifted;
    expect(describeSignedDrift(moved)).toBe(
      'ClinVar 2026-11-15: Uncertain significance ★☆☆☆, criteria provided, single submitter → ' +
        'ClinVar 2026-11-22: Likely pathogenic ★☆☆☆, criteria provided, single submitter',
    );
    expect(splitNotedDrift(record.drift.drifted)).toEqual({ counted: [moved], noted: [noted] });
    expect(describeSignedDrift(noted)).toBe(
      'ClinVar 2026-11-15: Uncertain significance ★☆☆☆, criteria provided, single submitter → ' +
        'ClinVar 2026-11-22: Uncertain significance ★★★☆, reviewed by expert panel',
    );
    // Only the release moved: nothing to say of it.
    expect(describeClinvarCogaChange([value({})], [value({ release: '2026-11-22' })])).toBeNull();
    // A variant gone: its value now is not there.
    expect(describeClinvarCogaChange([value({})], null)).toBe(
      'ClinVar 2026-11-15: Uncertain significance ★☆☆☆, criteria provided, single submitter → n/a',
    );
    expect(describeClinvarCogaChange(null, [value({})])).toBeNull();
  });

  it('says why an SV/CNV classification counted as drift when the version was signed', () => {
    const evidence = structuralEvidence({ gene_symbols: ['TCF4', 'TXNL1'], pli: 0.99, source: 'needlr', inheritance: 'de_novo' });
    const item = (overrides: Partial<SnapshotStructuralClassificationDrift> & Pick<SnapshotStructuralClassificationDrift, 'status'>) =>
      structuralDrifted({ variant_id: 'sv', evidence_from: evidence, evidence_to: evidence, ...overrides });
    // A missing SV names the caller whose call is gone: another caller may still call it under
    // the same id.
    expect(describeSignedStructuralDrift(item({ status: 'variant_missing' }))).toBe(
      'its needlr call is no longer present in the data',
    );
    expect(describeSignedStructuralDrift(item({ status: 'variant_missing', evidence_from: null }))).toBe(
      'no longer present in the data',
    );
    expect(describeSignedStructuralDrift(item({ status: 'no_snapshot' }))).toBe('no frozen evidence (no CNV scoring saved)');
    expect(describeSignedStructuralDrift(item({ status: 'unknown' }))).toBe('its evidence could not be compared');
    expect(
      describeSignedStructuralDrift(
        item({
          status: 'drifted',
          changed: ['gene_symbols', 'pli'],
          evidence_to: { ...evidence, gene_symbols: ['TCF4'], pli: 0.41 },
        }),
      ),
    ).toBe('genes TCF4, TXNL1 → TCF4; pLI 0.990 → 0.410');
    expect(describeSignedStructuralDrift(item({ status: 'drifted', changed: ['annotations'] }))).toBe('annotation changed');
    expect(describeSignedStructuralDrift(item({ status: 'drifted' }))).toBe('evidence changed');
    // The record's own entries, as the drift check listed them.
    const [moved] = parseSignedReport(SNAPSHOT).structuralDrift.drifted;
    expect(describeSignedStructuralDrift(moved)).toBe('genes TCF4, TXNL1 → TCF4');
  });

  it('names what moved in an SV/CNV classification’s evidence, in the words of its inputs', () => {
    // Coordinates under 1,000, so the locus reads the same in every locale.
    const from = { chrom: '18', start: 100, end: 400, sv_type: 'DEL', source: 'needlr', inheritance: 'de_novo', gene_symbols: [] };
    const to = { ...from, start: 200, sv_type: 'DUP', source: 'hificnv', inheritance: null };
    expect(describeStructuralEvidenceChange(['inheritance', 'sv_type', 'locus', 'source', 'gene_symbols'], from, to)).toBe(
      'genes none → none; inheritance de_novo → n/a; type DEL → DUP; locus chr18:100-400 → chr18:200-400; caller needlr → hificnv',
    );
    expect(describeStructuralEvidenceChange(['annotations'], from, to)).toBeNull();
    expect(describeStructuralEvidenceChange(['pli'], null, null)).toBe('pLI n/a → n/a');
  });

  it('names a metric outside its cut-offs with its value and limits', () => {
    expect(describeBreachedMetric(COVERAGE_METRIC)).toBe('Mean coverage 18 × (Warning; warning 20 ×, fail 10 ×)');
  });

  // The signed version writes the value as the members table's QC chip does ("18.6x"), not
  // as measured ("18.57 x").
  it('writes the value and its limits as the QC chip writes them', () => {
    const metric = { ...COVERAGE_METRIC, metric_key: 'mean_depth', label: 'Mean depth', unit: 'x' };
    expect(describeBreachedMetric({ ...metric, value: 18.57 })).toBe('Mean depth 18.6x (Warning; warning 20x, fail 10x)');
    // Rounded onto its limit it would not read as the breach it is: 19.96 is not "20.0x".
    expect(describeBreachedMetric({ ...metric, value: 19.96 })).toBe('Mean depth 19.96x (Warning; warning 20x, fail 10x)');
    expect(
      describeBreachedMetric({
        metric_key: 'pgt.allele_dropout_rate',
        label: 'Allele drop-out (ADO)',
        value: 32.14,
        unit: '%',
        verdict: 'fail',
        warn_value: 20,
        error_value: 30,
        direction: 'higher_is_worse',
        warn_profile_key: 'pgt',
        error_profile_key: 'pgt',
      }),
    ).toBe('Allele drop-out (ADO) 32.1% (Fail; warning 20%, fail 30%)');
    // A value without a cut-off: shown as frozen, not judged.
    expect(
      describeSignedQcMetric({
        ...metric,
        label: 'Allele drop-out (ADO)',
        unit: '%',
        value: 17.46,
        warn_value: null,
        error_value: null,
        verdict: 'skip',
      }),
    ).toBe('Allele drop-out (ADO) 17.5%');
  });
});

describe('the report page’s views', () => {
  it('accepts only a positive whole number as a signed version', () => {
    expect(parseSignedVersionParam('2')).toBe(2);
    expect(parseSignedVersionParam('12')).toBe(12);
    for (const value of ['0', '-1', '1.5', 'abc', '', '2x', null]) {
      expect(parseSignedVersionParam(value)).toBeNull();
    }
  });

  it('switches view and keeps the project', () => {
    expect(reportViewSearch('?project_id=P1', { version: 3 })).toBe('?project_id=P1&version=3');
    expect(reportViewSearch('?project_id=P1&version=3', 'live')).toBe('?project_id=P1&view=live');
    expect(reportViewSearch('?view=live', { version: 1 })).toBe('?version=1');
  });
});

// What the analysis looked at (signed_record_sections.py).
describe('what the analysis looked at', () => {
  it('reads each section the record holds, and words it', () => {
    const record = parseSignedReport(SNAPSHOT);
    expect(record.statement).toBe(ANALYTICAL_SIGN_OFF_STATEMENT);
    expect(record.analysisType).toBeNull();

    expect(record.variantDescriptions).toEqual({ state: 'recorded', value: SIGNED_VARIANT_DESCRIPTIONS });
    if (record.variantDescriptions.state !== 'recorded') return;
    const [small] = record.variantDescriptions.value.small;
    expect(describeSmallVariantDescription(small)).toBe('GENE_PATH c.10A>G p.(Lys4Arg), missense variant (MODERATE)');
    expect(describeSmallVariantLocus(small)).toBe(
      '17:43,000,000 A → G · NC_000017.11:g.43000000A>G · transcript ENST01 (MANE Select) · callset clair3',
    );
    // Without VEP's HGVSg the locus is the record's own position, alleles and transcript.
    expect(describeSmallVariantLocus({ ...small, hgvsg: null })).toBe(
      '17:43,000,000 A → G · transcript ENST01 (MANE Select) · callset clair3',
    );
    expect(small.genotypes.map(describeGenotype)).toEqual([
      'MOTHER 0/0 (depth 28, GQ 60)',
      'PROBAND 0/1 (depth 30, AD 15,15, VAF 0.5)',
    ]);
    const [sv] = record.variantDescriptions.value.structural;
    expect(describeStructuralVariantDescription(sv)).toBe(
      'Deletion (copy loss), 2:1,000-50,000, 49,000 bp, 2p25.3, caller needlr',
    );
    // The genes it overlaps in the order its card ranked them, then those its annotation names.
    expect(describeStructuralVariantGenes(sv)).toBe(
      'Exonic · 2 exons; as the card ranked them: GENE_DEL exons 2–3 of 12, transcript ENST_DEL (MANE Select); ' +
        'GENE_IN intron 1 of 4, transcript ENST_IN · the annotation names GENE_DEL, GENE_BESIDE',
    );
    expect(describeGenotype(sv.genotypes[0])).toBe('PROBAND 0/1 (copy number 1, 18 supporting reads)');

    expect(record.genePanels.state).toBe('recorded');
    if (record.genePanels.state === 'recorded') {
      expect(describeGenePanel(record.genePanels.value.applied[0])).toBe(
        'Epilepsy, version 2, 120 genes; PanelApp panel 402, version 3.1 (confidence levels 3), imported 2026-09-01 08:00 UTC; first applied 2026-10-10 09:00 UTC by analyst',
      );
    }

    const { geneReference, clinicalCnvs, clinvarCoga } = record.referenceData;
    expect(geneReference.state).toBe('recorded');
    if (geneReference.state === 'recorded') {
      // A partial refresh left two ClinGen dosage releases: both are named.
      expect(describeGeneReferenceReleases(geneReference.value)).toBe(
        'ClinGen dosage 2026-09-30 and 2026-08-30 · HGNC 2026-09-01',
      );
      expect(geneReference.value.not_in_reference).toEqual(['NOT_LOADED']);
    }
    expect(clinicalCnvs.state).toBe('recorded');
    if (clinicalCnvs.state === 'recorded') {
      expect(describeCnvKnowledgebase(clinicalCnvs.value)).toBe(
        'clinical-cnv-kb, loaded 2026-10-01 09:00 UTC (release not stated)',
      );
    }
    expect(clinvarCoga.state).toBe('recorded');
    if (clinvarCoga.state === 'recorded') {
      expect(describeClinvarRelease(clinvarCoga.value)).toBe(
        '2026-11-22 (clinvar_20261122.vcf.gz, SHA-256 0123abcd), loaded 2026-11-23 04:00 UTC, 3 alleles',
      );
    }

    expect(record.repeatExpansions.state).toBe('recorded');
    if (record.repeatExpansions.state === 'recorded') {
      const [locus] = record.repeatExpansions.value.loci;
      expect(describeRepeatThresholds(locus)).toBe('grey zone from 27, pathogenic from 36');
      expect(describeRepeatCall(locus.calls[0])).toBe('PROBAND 0/1: 18, 40 repeats — Pathogenic');
      expect(describeRepeatCatalogue(record.repeatExpansions.value.catalogue)).toBe(
        '96 loci (CoGA built-in, STRchive), digest abcdef012345',
      );
    }

    expect(record.paraphase.state).toBe('recorded');
    if (record.paraphase.state === 'recorded') {
      const [smn, gba, rccx] = record.paraphase.value.genes;
      expect(describeParaphaseCatalogue(record.paraphase.value.catalogue)).toBe('14 regions, digest 0123456789ab');
      expect(describeStatusRule(smn.status_rule)).toBe('status by smn1_cn: pathogenic = 0, carrier = 1, normal ≥ 2');
      expect(describeAlleleRule(smn.allele_rule)).toBeNull();
      expect(describeStatusRule(gba.status_rule)).toBeNull();
      // RCCX's status reads the alleles: the rule and what it read of each call, in words.
      expect(describeStatusRule(rccx.status_rule)).toBeNull();
      expect(describeAlleleRule(rccx.allele_rule)).toBe(
        'review unless phasing_success and 2 labels in annotated_alleles, each one of WT, pseudogene_deletion, duplication_WT_plus_…',
      );
      expect(describeAlleleReading(rccx.samples[0].allele_reading!)).toBe('alleles WT / deletion_P31L,G111Vfs');
      expect(describeAlleleReading({ alleles: null, phasing_success: false })).toBe('alleles not given, phasing failed');
      expect(describeAlleleReading({ alleles: ['WT', 'WT'], phasing_success: null })).toBe(
        'alleles WT / WT, phasing not given',
      );
    }
  });

  it('words an SV that spans a gene whole, lies between genes, or was read without transcripts', () => {
    const [sv] = SIGNED_VARIANT_DESCRIPTIONS.structural;
    const [first, intronic] = sv.gene_location!.genes;
    const whole = { ...first, exons: [1, 2, 3, 4], exon_count: 4, whole_transcript: true };
    expect(
      describeStructuralVariantGenes({ ...sv, copy_change: 'gain', gene_location: { location: 'exonic', genes: [whole] } }),
    ).toBe(
      'Exonic · 4 exons: GENE_DEL exons 1–4 of 4, whole gene, transcript ENST_DEL (MANE Select)' +
        ' · the annotation names GENE_DEL, GENE_BESIDE',
    );
    expect(describeStructuralVariantGenes({ ...sv, gene_location: { location: 'intronic', genes: [intronic] } })).toBe(
      'Intronic: GENE_IN intron 1 of 4, transcript ENST_IN · the annotation names GENE_DEL, GENE_BESIDE',
    );
    // Between genes it overlaps none, whatever genes its annotation names beside it.
    expect(describeStructuralVariantGenes({ ...sv, gene_location: { location: 'intergenic', genes: [] } })).toBe(
      'Intergenic · the annotation names GENE_DEL, GENE_BESIDE',
    );
    // An assembly without transcripts gives no location, which says nothing of the genes.
    expect(describeStructuralVariantGenes({ ...sv, gene_location: null, annotated_genes: [] })).toBe(
      'No gene location: the assembly holds no transcripts · the annotation names no gene',
    );
  });

  it('names a panel from another source by its release, and only the gene-reference sources that gave one', () => {
    const [panel] = SIGNED_GENE_PANELS.applied;
    const record = parseSignedReport({
      ...SNAPSHOT,
      gene_panels: {
        applied: [
          { ...panel, panel_id: 'p2', name: 'Cardio', version: 1, source: 'genomics_england_tsv', gene_count: 1, external_id: null, external_version: '2026.1', confidence_levels: null, source_updated_at: null, first_applied_at: null, first_applied_by: null },
          { ...panel, panel_id: 'p3', name: 'In-house', version: 4, source: 'custom', gene_count: 12, external_id: null, external_version: null, confidence_levels: null, source_updated_at: null, first_applied_at: null, first_applied_by: null },
        ],
      },
      reference_data: {
        ...SIGNED_REFERENCE_DATA,
        gene_reference: {
          ...SIGNED_GENE_REFERENCE,
          sources: [
            { source: 'hgnc_complete_set', status: 'success', release: '2026-09-01', checksum: 'aa', genes: ['GENE_PATH'] },
            // A source that answered no release is not named with one it does not have.
            { source: 'gencc', status: 'failed', release: null, checksum: null, genes: [] },
          ],
        },
      },
    });

    if (record.genePanels.state !== 'recorded') throw new Error('not recorded');
    expect(record.genePanels.value.applied.map(describeGenePanel)).toEqual([
      'Cardio, version 1, 1 gene; genomics_england_tsv release 2026.1',
      'In-house, version 4, 12 genes',
    ]);
    const { geneReference } = record.referenceData;
    if (geneReference.state !== 'recorded') throw new Error('not recorded');
    expect(describeGeneReferenceReleases(geneReference.value)).toBe('HGNC 2026-09-01');
  });

  it('reads the analysis the record closes', () => {
    expect(parseSignedReport({ ...SNAPSHOT, analysis_type: 'conventional_nipt' }).analysisType).toBe('conventional_nipt');
  });

  it('reads a section that could not be read at sign-out as not captured, with its reason', () => {
    const record = parseSignedReport({
      ...SNAPSHOT,
      paraphase: { unavailable: 'The Paraphase results could not be read.' },
      gene_panels: { unavailable: 'The gene panels could not be read.' },
      reference_data: {
        gene_reference: { unavailable: "The gene reference's releases could not be read." },
        clinical_cnvs: null,
        clinvar_coga: { unavailable: 'The ClinVar release CoGA loaded could not be read.' },
      },
    });
    expect(record.paraphase).toEqual({ state: 'unavailable', reason: 'The Paraphase results could not be read.' });
    expect(record.genePanels).toEqual({ state: 'unavailable', reason: 'The gene panels could not be read.' });
    expect(record.referenceData.geneReference).toEqual({
      state: 'unavailable',
      reason: "The gene reference's releases could not be read.",
    });
    // None loaded is recorded, as none.
    expect(record.referenceData.clinicalCnvs).toEqual({ state: 'recorded', value: null });
    expect(describeCnvKnowledgebase(null)).toBe('none loaded');
    expect(record.referenceData.clinvarCoga).toEqual({
      state: 'unavailable',
      reason: 'The ClinVar release CoGA loaded could not be read.',
    });
    expect(describeClinvarRelease(null)).toBe('none loaded for this assembly');
  });

  it('names the Paraphase statuses as the Paraphase page does', () => {
    expect(paraphaseStatusWords('no_call')).toBe('No-call');
    expect(paraphaseStatusWords('none')).toBe('No change');
    expect(paraphaseStatusWords(null)).toBe('Not assessed');
  });
});

// Each repeat call's near-boundary warning and each locus's QA count correction,
// frozen with the calls (signed_record_sections.repeat_expansion_calls, repeat_count_units.py).
describe('the repeat calls’ near-boundary warnings', () => {
  const repeatsOf = (snapshot: ReportSnapshot) => {
    const section = parseSignedReport(snapshot).repeatExpansions;
    if (section.state !== 'recorded') throw new Error('not recorded');
    return section.value;
  };

  it('reads each allele’s warning, each locus’s QA record and the margin', () => {
    const repeats = repeatsOf(SNAPSHOT);
    expect(repeats.count_unit_margin).toBe(3);
    const [htt, fmr1] = repeats.loci;
    expect(htt.count_units).toEqual({
      count_offset: 0,
      reason: 'Report 7',
      updated_by: 'qa-lead',
      updated_at: '2026-10-15T09:00:00+00:00',
    });
    expect(htt.calls[0].alleles.map((allele) => allele.count_unit_warning)).toEqual([null, null]);
    expect(fmr1.calls[0].alleles.map((allele) => allele.count_unit_warning)).toEqual([
      null,
      { repeat_count: 53, margin: 3, boundaries: [{ repeat_count: 55, status: 'premutation' }] },
    ]);
  });

  it('says the warning beside the call in the repeat page’s words, and each locus’s record', () => {
    const [htt, fmr1] = repeatsOf(SNAPSHOT).loci;
    expect(describeRepeatCall(fmr1.calls[0])).toBe(
      'MOTHER 1/2: 30, 53 repeats — Grey zone ⚠ Near a boundary: 53 is within 3 repeats of 55 (Premutation)',
    );
    // In the words of the repeat page's own warning.
    expect(describeRepeatCall(fmr1.calls[0])).toContain(
      describeCountUnitWarning({ repeat_count: 53, margin: 3, boundaries: [{ repeat_count: 55, status: 'premutation' }] }),
    );
    expect(describeRepeatLocusCalls(fmr1)).toBe(
      'MOTHER 1/2: 30, 53 repeats — Grey zone ⚠ Near a boundary: 53 is within 3 repeats of 55 (Premutation). Count correction: none (no QA record).',
    );
    expect(describeRepeatLocusCalls(htt)).toBe(
      'PROBAND 0/1: 18, 40 repeats — Pathogenic. Count correction: none — Report 7 (qa-lead, 2026-10-15 09:00 UTC).',
    );
    // A locus without calls says its record alone.
    expect(describeRepeatLocusCalls({ ...fmr1, calls: [] })).toBe('Count correction: none (no QA record).');
    // A record that confirms no correction: its reason, by whom and when.
    expect(
      describeCountUnits({
        count_offset: 0,
        reason: 'New TRGT catalogue',
        updated_by: 'qa-lead',
        updated_at: '2026-10-21T08:00:00+00:00',
      }),
    ).toBe('none — New TRGT catalogue (qa-lead, 2026-10-21 08:00 UTC)');
    expect(describeCountUnitMargin(3)).toBe(
      'A count within 3 repeats of a classification boundary was marked ⚠ Near a boundary: TRGT’s count need not be the clinical repeat number the cut-offs count, and a difference of that size could change its status. The status stands as classified.',
    );
  });

  it('reads QA’s count correction and TRGT’s own count beside each corrected count', () => {
    const repeats = repeatsOf({ ...SNAPSHOT, repeat_expansions: SIGNED_REPEAT_EXPANSIONS_WITH_CORRECTION });
    const [htt, fmr1] = repeats.loci;
    expect(htt.count_units.count_offset).toBe(-1);
    expect(htt.calls[0].alleles.map((allele) => [allele.repeat_count, allele.trgt_repeat_count])).toEqual([
      [18, 19],
      [40, 41],
    ]);
    expect(describeRepeatLocusCalls(htt)).toBe(
      'PROBAND 0/1: 18 (TRGT 19), 40 (TRGT 41) repeats — Pathogenic. Count correction: TRGT’s count −1 — Report 7 (qa-lead, 2026-10-15 09:00 UTC).',
    );
    // A locus without a correction says none.
    expect(describeRepeatLocusCalls(fmr1)).toBe(
      'MOTHER 1/2: 30, 53 repeats — Grey zone ⚠ Near a boundary: 53 is within 3 repeats of 55 (Premutation). Count correction: none (no QA record).',
    );
    expect(describeCountCorrections(repeats)).toBe(
      'Where QA had recorded a count correction for a locus, each count there is TRGT’s count with that correction, the count its status was classified from; TRGT’s own count follows in brackets.',
    );
    // Without a correction anywhere, nothing is said of them.
    expect(describeCountCorrections(repeatsOf(SNAPSHOT))).toBeNull();
    expect(describeCountUnits({ count_offset: 2, reason: 'Offset from VAL-7', updated_by: null, updated_at: null })).toBe(
      'TRGT’s count +2 — Offset from VAL-7',
    );
  });
});

// What each coverage track held (signed_record_sections.coverage_tracks): which kind of
// coverage a depth check rested on.
describe('what each coverage track held', () => {
  const tracksOf = (snapshot: ReportSnapshot) => {
    const section = parseSignedReport(snapshot).coverageTracks;
    if (section.state !== 'recorded') throw new Error('not recorded');
    return section.value.tracks;
  };

  it('reads each track the record holds, per sample and caller, with where it came from', () => {
    expect(tracksOf(SNAPSHOT)).toBe(SIGNED_COVERAGE_TRACKS.tracks);
  });

  it('words each track plainly, as the signed view and its printout list them', () => {
    const tracks = tracksOf(SNAPSHOT);
    expect(tracks.map(describeCoverageTrack)).toEqual([
      'MOTHER coverage BED (package) — unknown',
      'PROBAND coverage BED (upload) — read depth',
      'PROBAND WisecondorX (package) — log2 ratio',
    ]);
    expect(describeCoverageTracks(tracks)).toBe(
      'MOTHER coverage BED (package) — unknown; PROBAND coverage BED (upload) — read depth; PROBAND WisecondorX (package) — log2 ratio',
    );
    expect(describeCoverageTracks([])).toBe('none');
    expect(tracks.map(describeCoverageContent)).toEqual([
      'unknown: it declares neither read depth nor a log2 ratio, so it is not read as depth',
      'read depth',
      'log2 ratio, not read as depth',
    ]);
    expect(describeCoverageFiles(tracks[1])).toBe(
      'PROBAND.upload.bed, from a single-file upload, 1,200 rows, loaded 2026-10-02 09:00 UTC',
    );
    expect(describeCoverageFiles(tracks[0])).toBe('MOTHER.bed, from a package import, 2 rows, loaded 2026-10-01 09:00 UTC');
    expect(coverageTrackCaller('hificnv')).toBe('HiFiCNV');
    expect(coverageTrackCaller('cnvkit')).toBe('cnvkit');
  });

  it('says what the record does not name: a file, its origin, what another caller’s track holds', () => {
    const file = { file: null, rows: null, loaded_at: null, loaded_from: null, declared: null, normalization: null };
    const [unknownCaller, other, unrecorded] = tracksOf({
      ...SNAPSHOT,
      coverage_tracks: {
        tracks: [
          { sample: 'S1', source: 'cnvkit', content: 'unknown', files: [] },
          // A track loaded by another loader than an upload or a package import.
          { sample: 'S1', source: 'web', content: 'unknown', files: [{ ...file, file: 'S1.bed', loaded_from: 'demo-script' }] },
          // A track whose record names no file and no origin.
          { sample: 'S2', source: 'web', content: 'unknown', files: [file] },
        ],
      },
    });
    expect(describeCoverageContent(unknownCaller)).toBe('unknown: what it holds is not recorded, so it is not read as depth');
    expect(describeCoverageFiles(unknownCaller)).toBe('no file recorded');
    expect(describeCoverageTrack(other)).toBe('S1 coverage BED (demo-script) — unknown');
    expect(describeCoverageFiles(other)).toBe('S1.bed, from demo-script');
    expect(describeCoverageTrack(unrecorded)).toBe('S2 coverage BED (origin not recorded) — unknown');
    expect(describeCoverageFiles(unrecorded)).toBe('file not named, origin not recorded');
    // A family without a coverage track holds the section, as none.
    expect(tracksOf({ ...SNAPSHOT, coverage_tracks: { tracks: [] } })).toEqual([]);
  });

  it('reads a record that could not capture the tracks as unavailable', () => {
    expect(
      parseSignedReport({ ...SNAPSHOT, coverage_tracks: { unavailable: 'The coverage tracks could not be read.' } })
        .coverageTracks,
    ).toEqual({ state: 'unavailable', reason: 'The coverage tracks could not be read.' });
    // The check names the section, when it changed since, in words.
    expect(describeReportSections(['coverage_tracks', 'paraphase'])).toBe('coverage tracks and Paraphase results');
  });
});

// The delivered package and its corrections at intake
// (signed_record_sections.package_intake; owner decision of 2026-11-10).
describe('the delivered package and its corrections at intake', () => {
  it('reads the delivery, the revision imported and each correction, as the record froze them', () => {
    const intake = {
      deliveries: [
        {
          analysis_type: 'monogenic_nipt',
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
              changes: [{ path: 'members.PROBAND.clinical_status', kind: 'laboratory', before: null, after: 'affected' }],
            },
          ],
        },
      ],
    };
    expect(parseSignedReport({ ...SNAPSHOT, package_intake: intake }).packageIntake).toEqual({ state: 'recorded', value: intake });
  });

  it('reads a family not imported from a delivery, and a record that could not capture the section', () => {
    expect(parseSignedReport(SNAPSHOT).packageIntake).toEqual({ state: 'recorded', value: { deliveries: [] } });
    expect(
      parseSignedReport({
        ...SNAPSHOT,
        package_intake: { unavailable: 'The delivered package and its corrections could not be read.' },
      }).packageIntake,
    ).toEqual({ state: 'unavailable', reason: 'The delivered package and its corrections could not be read.' });
    expect(describeReportSections(['package_intake'])).toBe('delivered package and its corrections');
  });
});

// A PGT family's embryo calls at the ROI (pgt_analysis.py): the calls
// the family page showed, each with what it rests on.
describe('the PGT embryo results', () => {
  const pgtRecord = (pgtAnalysis: ReportSnapshot['pgt_analysis']) =>
    parseSignedReport({ ...SNAPSHOT, pgt_analysis: pgtAnalysis });
  const recorded = (record: SignedReport): PgtAnalysisOut => {
    if (record.pgtAnalysis.state !== 'recorded') throw new Error('not recorded');
    return record.pgtAnalysis.value;
  };

  it('reads each embryo call with what it rests on', () => {
    const analysis = recorded(pgtRecord(SIGNED_PGT_ANALYSIS));
    expect(analysis).toBe(SIGNED_PGT_ANALYSIS);
    expect(analysis.embryos.map((embryo) => [embryo.sample, embryo.call])).toEqual([
      ['E1', 'affected_or_at_risk'],
      ['E2', 'uninformative'],
      ['E3', 'unaffected_non_carrier'],
    ]);
  });

  it('words the calls as the family page and the haplotype track do', () => {
    const analysis = recorded(pgtRecord(SIGNED_PGT_ANALYSIS));
    const [e1, e2, e3] = analysis.embryos;

    expect(describeDiseaseHaplotypes(analysis)).toBe('P2 (dominant)');
    expect(describePgtInheritance(analysis)).toBe('not recorded; CoGA assumed AD');
    expect(describeEmbryoCall(e1)).toBe('Affected / at risk');
    expect(describeEmbryoCall({ ...e1, call: null })).toBe('Not assessed');
    expect(describeInherited(e1.inherited)).toBe('M1 and P2 (29,000,000–32,000,000)');
    expect(describeInherited(e3.inherited)).toBe('M2 and P1 (29,000,000–32,000,000)');
    expect(describeInherited([])).toBeNull();
    expect(describeEmbryoQc(e1.qc!)).toBe(
      '40 informative sites, Mendelian error rate 2.5% (1 of 40); informative markers 22 paternal (10 left, 12 right of the ROI), 18 maternal (8 left, 9 right of the ROI); markers off one homolog 1% paternal, 2% maternal',
    );
    expect(describeNoCall(e1, analysis)).toBeNull();
    expect(describeNoCall(e2, analysis)).toBe(
      'This embryo’s haplotype does not cover the ROI on the parental side the call needs (missing data), so no call can be made.',
    );
    expect(describePgtMembers(analysis.members)).toBe(
      'E1 (embryo), E2 (embryo), E3 (embryo), FATHER (father, affected), INDEX (proband, affected), MOTHER (mother, not a carrier)',
    );
    expect(describePgtInputs(analysis)).toBe(
      'the haplotype blocks of family.vcf.gz, loaded 2026-10-01 09:00 UTC (E1 and FATHER); 6 blocks read, digest abcdef012345',
    );
    expect(describeReportSections(['pgt_analysis'])).toBe('PGT embryo results');
  });

  it('says the embryos were not called from blocks built for another pedigree', () => {
    const outdated = recorded(
      pgtRecord({
        ...SIGNED_PGT_ANALYSIS,
        disease_haplotype_resolved: false,
        disease_haplotypes: [],
        inputs: { ...SIGNED_PGT_ANALYSIS.inputs, blocks_outdated: true },
      }),
    );
    const [, e2] = outdated.embryos;
    expect(describeNoCall(e2, outdated)).toBe(
      "The haplotype blocks were built for another pedigree or other sexes than the family's, so no embryo is called from them: import the phased genotypes again.",
    );
  });

  it('words the parents’ phase corrections near the ROI', () => {
    const STANDS =
      'This is inside or close to the ROI: where the phase switched is known only to within the children’s switches, so each call across the locus is less certain, and an embryo’s own crossover there may not show.';
    const READ =
      "Phase corrected: 3 of 3 children switched together on the father's side between 30.40 Mb and 30.45 Mb, a switch in the father's phasing rather than crossovers. The father's two haplotypes are swapped from 30.40 Mb.";
    expect(describeSignedPhaseCorrections(SIGNED_PGT_ANALYSIS)).toBe(`⚠ ${READ} ${STANDS}`);
    // None frozen, no warning.
    expect(describeSignedPhaseCorrections({ ...SIGNED_PGT_ANALYSIS, phase_corrections: [] })).toBeNull();
  });

  it("says an embryo was not called where its markers mixed both of a parent's homologs", () => {
    const [first, ...rest] = SIGNED_PGT_ANALYSIS.embryos;
    const mixed = recorded(
      pgtRecord({
        ...SIGNED_PGT_ANALYSIS,
        embryos: [
          { ...first, call: 'uninformative', mixed_homologs: ['paternal'], qc: first.qc && { ...first.qc, paternal_discordance: 0.3 } },
          ...rest,
        ],
      }),
    );
    const [e1] = mixed.embryos;
    expect(describeNoCall(e1, mixed)).toBe(
      "This embryo's markers at the ROI mix both of the father's homologs (30% of 22 markers off one homolog, or two either side of one crossover; above 10%): it may carry both, as in a trisomy of this chromosome, which its haplotype blocks cannot show, so no call is made. Read its copy-number and APCAD tracks.",
    );
    expect(describeMixedHomologsRule(mixed.rules.qc_thresholds)).toBe(
      "An embryo whose markers at the ROI, on a parental side the call reads, were more than 10% off one homolog (or two either side of one crossover), over at least 20 of them, was not called: it may carry both of that parent's homologs, as in a trisomy, which its haplotype blocks cannot show.",
    );
  });

  it('says why an embryo is not called: no disease haplotype, or its unrecorded sex', () => {
    const unresolved = recorded(
      pgtRecord({ ...SIGNED_PGT_ANALYSIS, disease_haplotype_resolved: false, disease_haplotypes: [] }),
    );
    const [, , e3] = unresolved.embryos;
    expect(describeDiseaseHaplotypes(unresolved)).toBeNull();
    expect(describeNoCall({ ...e3, call: 'uninformative' }, unresolved)).toBe(
      'No disease haplotype could be resolved at the ROI (uninformative markers).',
    );
    const sexDependent = { ...e3, call: 'uninformative' as const, sex_dependent: { if_male: 'unaffected_non_carrier' as const, if_female: 'carrier' as const } };
    expect(describeNoCall(sexDependent, unresolved)).toBe(
      "This embryo's sex is not recorded, and the call depends on it: unaffected if male, carrier if female. Record the sex to resolve it.",
    );
    expect(homologLabel({ origin: 'maternal', homolog: '?' })).toBe('M?');
    expect(
      describePgtInheritance({ ...unresolved, inheritance_model: { ...unresolved.inheritance_model, recorded: 'XLR', applied: 'XLR' } }),
    ).toBe('XLR');
    expect(describePgtInputs({ ...unresolved, inputs: { ...unresolved.inputs, haplotype_sources: [] } })).toBe(
      'no recorded haplotype file; 6 blocks read, digest abcdef012345',
    );
    expect(describePgtMembers([])).toBeNull();
  });

  // The owner's decision of 2026-10-20: an embryo call whose phasing QC at the ROI does not meet
  // its thresholds carries a warning, and the record freezes the verdict and the thresholds.
  it("reads each embryo's QC verdict and the thresholds it was checked against", () => {
    const analysis = recorded(pgtRecord(SIGNED_PGT_ANALYSIS));
    const [e1, e2, e3] = analysis.embryos;

    expect(describeQcThresholds(analysis.rules.qc_thresholds)).toBe(
      'at least 50 informative sites, a Mendelian error rate of at most 2% and at least 6 markers on each flank of the ROI, on each parental side the call reads',
    );
    expect(describeSignedQcVerdict(e1.qc_verdict!)).toBe(
      "⚠ The phasing QC at the ROI did not meet its thresholds (markers checked on the father's side): 40 informative sites (fewer than 50); Mendelian error rate 2.5% (above 2%).",
    );
    expect(describeSignedQcVerdict(e2.qc_verdict!)).toBe('⚠ The call was not checked against the QC thresholds.');
    expect(describeSignedQcVerdict(e3.qc_verdict!)).toBe(
      "The phasing QC at the ROI met its thresholds (markers checked on the father's side).",
    );
    // A verdict with a measure on one flank of the ROI.
    expect(
      describeSignedQcVerdict({
        status: 'warning',
        sides: ['paternal', 'maternal'],
        findings: [{ measure: 'maternal_markers', value: 2, threshold: 6, flank: 'left' }],
      }),
    ).toBe(
      "⚠ The phasing QC at the ROI did not meet its thresholds (markers checked on both parents' sides): 2 markers on the mother's side left of the ROI (fewer than 6).",
    );
  });

  it('reads a record without the section as absent, and one that could not capture it as unavailable', () => {
    expect(parseSignedReport(SNAPSHOT).pgtAnalysis).toEqual({ state: 'absent' });
    expect(pgtRecord({ unavailable: "The PGT analysis's embryo results could not be read." }).pgtAnalysis).toEqual({
      state: 'unavailable',
      reason: "The PGT analysis's embryo results could not be read.",
    });
    // The Sample QC names the application it read the family as.
    expect(parseSignedReport({ ...SNAPSHOT, sample_qc: { ...SNAPSHOT.sample_qc, application: 'pgt' } }).sampleQc.application).toBe('pgt');
  });
});

// A monogenic NIPT family's record holds its NIPT results (signed_record_nipt); no other
// family's does, and the signed view then says nothing of them.
describe('a NIPT family’s NIPT results', () => {
  const RECESSIVE_GENE = {
    gene: 'GENEB',
    status: 'unaffected',
    mode: 'autosomal',
    risk: 0.0001,
    carrier_probability: 0.0198,
    unaffected_probability: 0.9801,
    risk_uses_prior: true,
    maternal_variant_id: null,
    paternal_variant_id: null,
    maternal: [],
    paternal: [],
  } satisfies SnapshotNiptRecessiveGene;

  const NIPT = {
    samples: { father: 'FATHER1', maternal_plasma: 'CFDNA1', fetuses: [] },
    analysis: 'monogenic_nipt:ZW1',
    multiple_pregnancy_note: null,
    fetal_fraction: {
      ff: 0.0,
      ff_computed: null,
      ff_median: 0.05,
      ci_low: null,
      ci_high: null,
      n_sites: 3,
      method: 'category7_pooled',
      low_confidence: true,
      vaf_q05: null,
      vaf_q95: null,
      status: 'fail',
      message: 'Not estimated, from 3 category-7 sites (an estimate needs at least 5).',
    },
    de_novo_window: null,
    category_counts: { '7': 3, '1': 0 },
    filter_counts: { total_in: 10, failed_quality: 2, failed_artifact: 0, passed: 8, paternal_only: 2 },
    quality_failures: { low_vaf: 2, few_alt_reads: 1 },
    checks: {
      expected_fetal_reads: {
        status: 'fail',
        message: '30 expected fetal reads (median target depth 600x times half the fetal fraction of 10.0%), below 40.',
        expected_reads: 30,
        median_depth: 600,
        fetal_fraction: 0.1,
        metric: 'mnipt.expected_fetal_reads',
        warn_value: null,
        error_value: 40,
        provisional: true,
      },
      paternity: {
        status: 'warn',
        message: 'Too few paternal-informative sites.',
        hom_alt_transmitted: 2,
        hom_alt_not_transmitted: 1,
        het_transmitted: 1,
        het_not_transmitted: 1,
        hom_alt_rate: null,
        het_rate: null,
      },
      fetal_sex: {
        call: 'indeterminate',
        status: 'warn',
        message: 'Indeterminate.',
        paternal_x: 'indeterminate',
        x_transmitted: 1,
        x_not_transmitted: 1,
        informative_sites: 2,
        chry: 'indeterminate',
        chry_profile: null,
        chry_fetal_fraction: null,
      },
      plasma_sample: { status: 'fail', message: 'Male DNA.', profile: 'male', x_ratio: 0.5, y_ratio: 0.5, y_targets: 10 },
    },
    target_coverage: null,
    diagnostic_panel: null,
    panel_target_coverage: null,
    diagnostic_candidates: null,
    coverage_notes: null,
    variants: [
      {
        variant_id: '7-400-C-T',
        source: 'nipt',
        chrom: '7',
        position: 400,
        ref: 'C',
        alt: 'T',
        genes: ['GENEB'],
        category: null,
        category_label: 'undetermined',
        maternal_state: 'hom_ref',
        fetal_inheritance: 'paternal_not_transmitted',
        expected_vaf: 0.1,
        observed_vaf: 0,
        confidence: 0.99,
        runner_up_category: null,
        runner_up_confidence: null,
        paternal_transmission_probability: 0.000001,
        maternal_allele_probability: null,
        fetal_hom_alt_probability: null,
        fetal_genotype_posterior: null,
        flags: [],
        quality_failures: [],
        plasma: { alt_reads: 0, depth: 1500, depth_estimated: true },
        father: { state: 'het', vaf: 0.5, depth: 300 },
        de_novo: null,
        recurrence: {
          carriers: 5,
          maternal: 1,
          paternal_low_vaf: 0,
          unexplained_low_vaf: 4,
          unexplained_median_vaf: 0.012,
          protection: 'clinvar',
        },
      },
    ],
    not_classified: [
      { variant_id: '7-300-A-G', reason: 'artifact_list' },
      { variant_id: '7-500-G-A', reason: 'no_plasma_call' },
    ],
    recessive_genes: [RECESSIVE_GENE],
    inputs: {
      target_tables: [],
      artifact_list: { assay_key: 'mnipt-v1', entries: 3, digest: 'd'.repeat(64), removed: 1, kept: [{ variant_id: '7-300-A-G', reason: 'ClinVar pathogenic' }] },
    },
    model: {
      reference: 'R NIPT-M v0.7.3',
      overdispersion: 0.01,
      maternal_het_bias: 0.5,
      background_error_rate: 0.001,
      maternal_allele_vaf_boundary: 0.25,
      quality_filter: { min_depth: 50 },
      fetal_fraction: { hard_floor: 0.02, min_sites: 5, max_ci_halfwidth: 0.05 },
    },
  } satisfies SnapshotNipt;

  const niptOf = (nipt: ReportSnapshot['nipt']) => {
    const record = parseSignedReport({ ...SNAPSHOT, sample_qc: { ...SNAPSHOT.sample_qc, application: 'nipt' }, nipt });
    if (record.nipt.state !== 'recorded') throw new Error('not recorded');
    return record.nipt.value;
  };

  // REQ-NIPT-020: the record freezes each candidate with what the criteria read of it; the
  // signed view states it all.
  it('reads the locked diagnostic candidates with everything the record froze of them', () => {
    const candidate = {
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
    const nipt = niptOf({
      ...NIPT,
      diagnostic_candidates: {
        criteria: {
          reference: 'R NIPT-M v0.7.3 diagnostic criteria (blinded analysis, step 15)',
          rare_max_af_dominant: 0.001,
          rare_max_af_recessive: 0.01,
          effect_impacts: ['HIGH', 'MODERATE'],
          min_spliceai: 0.2,
          clinvar_max_af: 0.05,
          cohort_common_min_samples: 3,
          repeat_min_units: 3,
        },
        panel_id: 'panel-1',
        capped: false,
        de_novo: [candidate],
        paternal: [],
        maternal: [
          {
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
          },
        ],
        recessive_genes: [],
        recessive_variants: [],
      },
    });
    const frozen = nipt.diagnostic_candidates!;
    expect(describeSignedDiagnosticCandidate(frozen.de_novo[0])).toBe(
      'GENEC 7-500-G-GCAGCAG: category 1, plasma 6.0% (30 of 500 reads), father no call (reference), population AF none, HIGH impact; low confidence: indel in a repeat',
    );
    // A maternal candidate with a low inheritance probability: listed, with its probability.
    expect(describeSignedDiagnosticCandidate(frozen.maternal[0])).toContain('maternal inherited 31.0%');
    // How it recurs in the assay, as the cohort count read it: other plasmas and other fathers.
    expect(describeSignedDiagnosticCandidate(frozen.maternal[0])).toContain(
      'in 1 other cfDNA sample(s), carried by 2 other father(s)',
    );
  });

  it('reads the section the record holds', () => {
    const record = parseSignedReport({ ...SNAPSHOT, sample_qc: { ...SNAPSHOT.sample_qc, application: 'nipt' }, nipt: NIPT });
    expect(isNiptRecord(record)).toBe(true);
    expect(record.sampleQc.application).toBe('nipt');
    expect(record.nipt).toEqual({ state: 'recorded', value: NIPT });
    const nipt = niptOf(NIPT);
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
        ...RECESSIVE_GENE,
        status: 'affected',
        mode: 'x_linked_son',
        risk: 0.9,
        carrier_probability: 0,
        unaffected_probability: 0.1,
      }),
    ).toBe('Affected (X-linked): affected 90.0%, unaffected 10.0%');
    // One allele surely not inherited, the other not told: never both.
    expect(describeSignedRecessiveStatus({ ...RECESSIVE_GENE, status: 'carrier_or_unaffected', risk_uses_prior: false })).toBe(
      'Not affected (carrier status undetermined): affected 0.0%, carrier 2.0%, unaffected 98.0%',
    );
    // The fetal sex not known: each parent's X alleles, nothing told or paired.
    const sexUnknown: SnapshotNiptRecessiveGene = {
      ...RECESSIVE_GENE,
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
    expect(describeSignedRecessivePair({ ...RECESSIVE_GENE, paternal_variant_id: 'X-300-C-T' })).toBe(' (paternal X-300-C-T)');
    expect(
      describeSignedRecessivePair({ ...RECESSIVE_GENE, maternal_variant_id: '1-1-A-G', paternal_variant_id: '1-1-A-G' }),
    ).toBe(' (1-1-A-G, a site both parents carry)');
  });

  it('reads a record without the section by whose it is', () => {
    // Another family's record: no NIPT results, and nothing to say of them.
    const other = parseSignedReport(SNAPSHOT);
    expect(other.nipt).toEqual({ state: 'absent' });
    expect(isNiptRecord(other)).toBe(false);
    // Results that could not be read: not captured, with the reason.
    const unread = parseSignedReport({ ...SNAPSHOT, nipt: { unavailable: 'The NIPT results could not be read.' } });
    expect(unread.nipt).toEqual({ state: 'unavailable', reason: 'The NIPT results could not be read.' });
    expect(isNiptRecord(unread)).toBe(true);
  });

  it('words the results as the NIPT page does', () => {
    const nipt = niptOf(NIPT);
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
    // The sign-out check names a changed section in words.
    expect(describeReportSections(['nipt', 'sample_qc'])).toBe('NIPT results and sample-integrity QC');
  });

  // Without a per-target table, the notes of the coverage check over the coverage tracks, word for
  // word, with what the check ran for, as frozen (owner decision of 2026-10-28).
  const COVERAGE_NOTES = {
    gene: null,
    panel: null,
    regions: [{ label: 'GENEA locus', chrom: '7', start: 1, end: 1000 }],
    notes: [
      'CFDNA1: the coverage BED does not declare whether it holds read depth or a log2 ratio; it is not read as depth.',
      'CFDNA1: the WisecondorX coverage holds log2 ratios, not read depth; it is not read as depth.',
    ],
  };

  it('reads the coverage check’s notes the record froze, and what it ran for', () => {
    const notes = niptOf({ ...NIPT, coverage_notes: COVERAGE_NOTES }).coverage_notes!;
    expect(notes).toBe(COVERAGE_NOTES);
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
    // With a per-target table the check reads its targets: recorded, as none.
    expect(niptOf(NIPT).coverage_notes).toBeNull();
  });
});

// A family that holds a ccnv output: its record holds the conventional NIPT results
// (signed_record_cnipt); no other family's does.
describe('a conventional NIPT family’s results', () => {
  const CNIPT = {
    analysis: 'conventional_nipt:ZW1',
    fetuses: ['FETUS1'],
    multiple_pregnancy_note: null,
    samples: [
      {
        sample_id: 'CFDNA1',
        qc_file: 'CFDNA1_qc.json',
        status: 'result',
        no_result_reasons: [],
        fetal_fraction: { effective: 0.1, active: 0.08, active_se: 0.005, active_source: 'FUSED', ffy: 0, ffx: 0.09, ffa: null, ff_size: 0.07 },
        fetal_sex: 'F',
        sca: { call: 'XX', is_aneuploid: false, confidence: 0.998 },
        gestation: null,
        limits_of_detection: { lod_ff_35mb: 0.03, lod_ff_3mb: 0.1, segmental_assessed_from_mb: 3, statement: 'Segmental CNVs are assessed from 3 Mb.' },
        read_metrics: { usable_bins: 6 },
        warnings: [],
        targets: [
          { target: '1', verdict: 'low_risk', reasons: [], claimed: false },
          { target: '21', verdict: 'high_risk', reasons: ['|z| 9.0 at or above 3'], claimed: true },
        ],
        findings: [
          {
            chrom: '21', start: 0, end: 46000000, size_mb: 46, direction: 'gain', ratio: 0.07, zscore: 9,
            bin_count: 400, ccnv_call: 'gain', expected_ratio: 0.07, implied_ff: 0.1, implied_ff_ratio: 1,
            discordant: false, discordance_reason: null, origin_call: 'FETAL_CONSTITUTIONAL', kind: 'chromosome',
            verdict: 'high_risk', reasons: ['|z| 9.0 at or above 3'],
          },
        ],
        bounds: [
          { key: 'cnipt.fetal_fraction', label: 'cNIPT: fetal fraction', unit: 'fraction', warn_value: null, error_value: 0.04, provisional: true },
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

  it('reads the section the record holds, as frozen', () => {
    const record = parseSignedReport({ ...SNAPSHOT, cnipt: CNIPT });
    expect(record.cnipt).toEqual({ state: 'recorded', value: CNIPT });
  });

  it('reads a record without the section by whose it is', () => {
    expect(parseSignedReport(SNAPSHOT).cnipt).toEqual({ state: 'absent' });
    const unread = parseSignedReport({ ...SNAPSHOT, cnipt: { unavailable: 'The conventional NIPT results could not be read.' } });
    expect(unread.cnipt).toEqual({ state: 'unavailable', reason: 'The conventional NIPT results could not be read.' });
  });

  it('names the section when the sign-out check finds it changed', () => {
    expect(describeReportSections(['cnipt'])).toBe('conventional NIPT results');
  });
});

// The family's live report and the NIPT report say alike how they stand to the latest
// signed version (TF-06 H9): never the signed report.
describe('a live report beside the latest signed version', () => {
  const state = (overrides: Partial<Parameters<typeof liveReportSignedState>[0]>) =>
    liveReportSignedState({
      signoutsFailed: false,
      signoutsPending: false,
      latestVersion: 2,
      checkFailed: false,
      check: { version: 2, matches: true },
      ...overrides,
    });

  it('reads the state from the signed versions and the check', () => {
    expect(state({ signoutsFailed: true })).toBe('unknown');
    expect(state({ signoutsPending: true })).toBe('loading');
    expect(state({ latestVersion: null })).toBe('none');
    expect(state({ checkFailed: true })).toBe('unverified');
    expect(state({ check: undefined })).toBe('checking');
    expect(state({ check: { version: 1, matches: true } })).toBe('unverified');
    expect(state({ check: { version: 2, matches: null } })).toBe('unverified');
    expect(state({})).toBe('matches');
    expect(state({ check: { version: 2, matches: false } })).toBe('changed');
  });

  it('heads every printout with what it is', () => {
    expect(liveReportSignedNotice('none', null)).toBe('Draft — this report has not been signed.');
    expect(liveReportSignedNotice('matches', 2)).toBe(
      'Not the signed report — this is the live report. Print signed version 2 from its record.',
    );
    expect(liveReportSignedNotice('changed', 2)).toBe(
      'Not the signed report — the content differs from signed version 2.',
    );
    expect(liveReportSignedNotice('unverified', 2)).toBe(
      'Not verified against signed version 2 — do not use as the signed report.',
    );
    expect(liveReportSignedNotice('checking', 2)).toBe(
      'Not verified against signed version 2 — do not use as the signed report.',
    );
    expect(liveReportSignedNotice('unknown', null)).toBe(
      'The sign-out record could not be loaded — do not use as the signed report.',
    );
    expect(liveReportSignedNotice('loading', null)).toBe(
      'The sign-out record is still loading — do not use as the signed report.',
    );
  });
});

// The reviews of repeat loci and Paraphase regions a record holds (REQ-TRACE-015,
// REQ-TRACE-017), each with the calls it froze.
describe('the repeat and Paraphase reviews', () => {
  const review = {
    classification: 'pathogenic',
    classification_label: 'Pathogenic',
    tags: ['report'],
    reported: true,
    note: null,
    reviewed_by: 'analyst',
    reviewed_at: '2026-10-20T09:00:00+00:00',
    drift: { status: 'unchanged' as const, changes: [] },
  };

  it('reads each review with the calls it froze, a Paraphase region read by its alleles beside its copy number', () => {
    const [locus] = SIGNED_REPEAT_EXPANSIONS.loci;
    const { reviews } = parseSignedReport({
      ...SNAPSHOT,
      repeat_expansion_reviews: [
        { ...review, key: 'HD_HTT', evidence_snapshot: { captured_at: '2026-10-20T09:00:00+00:00', evidence: locus } },
      ],
      paraphase_reviews: [
        {
          ...review,
          key: 'RCCX',
          classification: null,
          classification_label: null,
          drift: { status: 'changed', changes: ['PROBAND: Total CN 4 → 3'] },
          evidence_snapshot: {
            captured_at: '2026-10-20T09:00:00+00:00',
            evidence: {
              gene: 'RCCX',
              region_id: 'rccx',
              region: 'RCCX module',
              medically_relevant: true,
              status_rule: null,
              allele_rule: null,
              expected_copy_number: null,
              samples: [
                {
                  sample: 'PROBAND',
                  status: 'review',
                  copy_number_signal: false,
                  total_cn: 4,
                  gene_cn: null,
                  highest_total_cn: 4,
                  sample_sex: 'male',
                  copy_number: [{ key: 'total_cn', label: 'Total CN', value: 4 }],
                  fusion_count: null,
                  allele_reading: { alleles: ['WT', 'Q319X'], phasing_success: true },
                },
                {
                  sample: 'MOTHER',
                  status: 'review',
                  copy_number_signal: false,
                  total_cn: null,
                  gene_cn: null,
                  highest_total_cn: null,
                  sample_sex: 'female',
                  copy_number: [],
                  fusion_count: null,
                  allele_reading: { alleles: [], phasing_success: false },
                },
                {
                  sample: 'FATHER',
                  status: 'none',
                  copy_number_signal: false,
                  total_cn: 4,
                  gene_cn: null,
                  highest_total_cn: 4,
                  sample_sex: 'male',
                  copy_number: [{ key: 'total_cn', label: 'Total CN', value: 4 }],
                  fusion_count: null,
                  allele_reading: null,
                },
              ],
            },
          },
        },
        // A review that froze no calls.
        { ...review, key: 'SMN1', reported: false, drift: { status: 'no_snapshot', changes: [] }, evidence_snapshot: null },
      ],
    }).findingReviews;

    const [repeat, rccx, smn] = reviews;
    expect(repeat).toMatchObject({
      kind: 'repeat',
      key: 'HD_HTT',
      gene: 'HTT',
      disease: 'Huntington disease',
      classificationLabel: 'Pathogenic',
      reviewedBy: 'analyst',
      calls: [{ sample: 'PROBAND', call: '18 / 40', status: 'pathogenic' }],
    });
    expect(rccx).toMatchObject({ kind: 'paraphase', key: 'RCCX', gene: 'RCCX module', disease: null });
    expect(rccx.calls).toEqual([
      { sample: 'PROBAND', call: 'Total CN 4 · alleles WT / Q319X', status: 'review' },
      { sample: 'MOTHER', call: 'alleles not given, phasing failed', status: 'review' },
      { sample: 'FATHER', call: 'Total CN 4', status: 'none' },
    ]);
    expect(rccx.drift).toEqual({ status: 'changed', changes: ['PROBAND: Total CN 4 → 3'] });
    expect(smn).toMatchObject({ kind: 'paraphase', gene: null, calls: [], reported: false });
  });
});
