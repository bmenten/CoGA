// A signed report version as its frozen snapshot records it, for the report page to render
// that version from the record alone (REQ-TRACE-007, TF-06 H9).
//
// The snapshot is `ReportSnapshot` (backend/app/schemas/signed_record.py): the sign-out
// validates it before it freezes and hashes the record, and the detail endpoint serves it as
// stored, so it is read here through the generated type. What this adds is the signed view's
// reading of it: a section's state, the words of a classification, a check's label, a sorted
// list. Nothing here reads live data. A section a record does not hold is `null`, never an
// empty value, so the page says it is not in the record instead of showing "none".

import {
  importIncompleteMarks,
  importUnfinishedMarks,
  type FamilyImportIncomplete,
  type FamilyImportUnfinished,
} from '../../components/ImportIncompleteBanner';
import { ACMG_CRITERIA_BY_CODE, STRENGTH_LABELS, type AcmgCriterionDef, type AcmgStrength } from '../../lib/acmg';
import { cnvCriterionMap } from '../../lib/cnvAcmg';
import { formatQcLimit, formatQcMetricValue } from '../../lib/qcMetricValue';
import { QC_STATUS_LABEL } from '../../lib/qcStatus';
import type { ApiSmallVariantEvidence, ApiStructuralEvidence, QcStatus } from '../../lib/apiTypes';
import type {
  AcmgClassificationPayload,
  ClinvarCogaOut,
  PgtAnalysisOut,
  PgtEmbryoOut,
  PgtEmbryoQcOut,
  PgtEmbryoQcVerdictOut,
  PgtInheritedHaplotypeOut,
  PgtMemberOut,
  PgtQcThresholdsOut,
  ReportSnapshot,
  SnapshotAppliedGenePanel,
  SnapshotClassificationDrift,
  SnapshotClinicalCnvRelease,
  SnapshotClinvarRelease,
  SnapshotCnipt,
  SnapshotCompoundHetPair,
  SnapshotCountUnits,
  SnapshotCoverageTrack,
  SnapshotCoverageTracks,
  SnapshotDrift,
  SnapshotFindingDrift,
  SnapshotGenePanels,
  SnapshotGeneReference,
  SnapshotModule,
  SnapshotNipt,
  SnapshotNiptCoverageNotes,
  SnapshotNiptCoverageRegion,
  SnapshotNiptDiagnosticCandidate,
  SnapshotNiptExpectedFetalReads,
  SnapshotNiptFetalFraction,
  SnapshotNiptFetalSex,
  SnapshotNiptRecessiveGene,
  SnapshotNiptRecurrence,
  SnapshotNiptTargetCoverage,
  SnapshotNiptVariant,
  SnapshotPackageIntake,
  SnapshotPackageSourceChange,
  SnapshotParaphase,
  SnapshotParaphaseAlleleReading,
  SnapshotParaphaseCatalogue,
  SnapshotParaphaseEvidenceGene,
  SnapshotParaphaseReview,
  SnapshotQcMetric,
  SnapshotRepeatCall,
  SnapshotRepeatCatalogue,
  SnapshotRepeatExpansions,
  SnapshotRepeatLocus,
  SnapshotRepeatReview,
  SnapshotReportedStructuralVariant,
  SnapshotReportedVariant,
  SnapshotSampleQc,
  SnapshotSequencingQc,
  SnapshotSmallVariantDescription,
  SnapshotStructuralClassificationDrift,
  SnapshotStructuralDrift,
  SnapshotStructuralVariantDescription,
  SnapshotSvGeneLocation,
  SnapshotSvGeneOverlap,
  SnapshotUnreviewedFinding,
  SnapshotVariantDescriptions,
  Unavailable,
} from '../../lib/apiSchema.generated';
import { clinvarReleaseLabel, clinvarValueText } from '../../lib/clinvar';
import { coverageSourceLabel } from '../../lib/coverageSources';
import {
  BLOCKS_OUTDATED_WARNING,
  describeQcFindings,
  describeQcSides,
  formatQcRate,
  mixedHomologsWarning,
  segregationStateLabel,
  sexUnknownWarning,
} from '../../lib/embryoSegregation';
import { formatCount, joinWithAnd } from '../../lib/format';
import { describePhaseCorrection } from '../../lib/haplotypePhaseCorrections';
import {
  COUNT_UNIT_MARK,
  describeCountOffset,
  describeCountUnitWarning,
  formatCorrectedCounts,
  repeatStatusLabel,
} from '../../lib/repeatStatus';
import {
  FATHER_STATE_LABELS,
  RECESSIVE_STATUS_LABELS,
  depth,
  niptEvidenceSummary,
  pct,
  readsText,
  recessivePairText,
  recessiveProbabilitiesText,
  recurrenceText,
} from './niptClassification';
import { DIAGNOSTIC_FLAG_LABELS } from './NiptDiagnosticCandidates';
import { formatAlleleFrequency, scoreBesideClass } from './reportNarrative';
import { formatCompoundHetPhaseStatus, formatLocus } from './smallVariantResultUtils';
import { svGeneLocationLabel, svGeneOverlapText, svGeneTranscriptText } from './svGeneLocation';
import { sourceBase } from '../../lib/pregnancySources';

// --- The sections of the record ---------------------------------------------------------

/**
 * A section of what the analysis looked at (`signed_record_sections.py`): `unavailable` when it
 * could not be read at sign-out (the reason frozen in its place), else `recorded`. Adding a
 * section: read it with `recordSection` and render it with `RecordSectionBlock`
 * (SignedFamilyReport.tsx).
 */
export type SignedRecordSection<T> = { state: 'unavailable'; reason: string } | { state: 'recorded'; value: T };

/**
 * A section of one application (the PGT embryo calls, the NIPT results): `absent` from the record
 * of a family of any other application, which holds it as null.
 */
export type SignedApplicationSection<T> = SignedRecordSection<T> | { state: 'absent' };

const isUnavailable = (section: object): section is Unavailable => 'unavailable' in section;

const recordSection = <S extends object>(section: Unavailable | S): SignedRecordSection<S> =>
  isUnavailable(section)
    ? { state: 'unavailable', reason: section.unavailable }
    : { state: 'recorded', value: section };

const applicationSection = <S extends object>(section: Unavailable | S | null): SignedApplicationSection<S> =>
  section === null ? { state: 'absent' } : recordSection(section);

/** A part of the reference data frozen as null (none loaded for the assembly): recorded, as none. */
const loadedOrNone = <S extends object>(part: Unavailable | S | null): SignedRecordSection<S | null> =>
  part === null ? { state: 'recorded', value: null } : recordSection(part);

// --- Reviews of repeat loci and Paraphase regions (finding_review_pg) -------------------

export const FINDING_NOUN: Record<string, string> = { repeat: 'repeat locus', paraphase: 'Paraphase region' };

export const FINDING_DRIFT_WORDS: Record<string, string> = {
  changed: 'its calls changed since the review',
  not_found: 'the family holds no call there any more',
  no_snapshot: 'the review froze no calls',
  unverifiable: 'the calls could not be read',
};

/**
 * A finding the gate of unreviewed findings lists, in words: "HTT (repeat locus): PROBAND
 * pathogenic"; a kind whose calls could not be read (no key) says so.
 */
export const describeUnreviewedFinding = (finding: SnapshotUnreviewedFinding): string => {
  const noun = FINDING_NOUN[finding.kind] ?? finding.kind;
  if (finding.key === null) return `The ${noun} calls could not be read`;
  const calls = finding.samples
    .map(
      (sample) =>
        `${sample.sample ?? 'a sample'} ${(sample.status ?? 'status not recorded').replace(/_/g, ' ')}${
          sample.near_boundary ? ' (near a boundary)' : ''
        }`,
    )
    .join(', ');
  return `${finding.gene || finding.key} (${noun}): ${calls}`;
};

/** A member's call at a reviewed finding as the review froze it, with CoGA's status. */
export interface SignedFindingCall {
  sample: string;
  /** The repeat counts ("17 / 42") or the key copy number ("SMN1 CN 1"). */
  call: string | null;
  status: string | null;
}

/**
 * A review of a repeat locus or Paraphase region the record holds: one with a classification
 * or the Report tag (B13), with the calls it rests on and whether they still were the family's
 * when the version was signed (REQ-TRACE-015, REQ-TRACE-017).
 */
export interface SignedFindingReview {
  kind: 'repeat' | 'paraphase';
  key: string;
  gene: string | null;
  disease: string | null;
  classification: string | null;
  classificationLabel: string | null;
  tags: string[];
  reported: boolean;
  note: string | null;
  reviewedBy: string | null;
  reviewedAt: string | null;
  calls: SignedFindingCall[];
  drift: SnapshotFindingDrift;
}

/** The repeat and Paraphase reviews of a record, and the abnormal calls without a review the sign-out listed (REQ-TRACE-016). */
export interface SignedFindingReviews {
  reviews: SignedFindingReview[];
  unreviewed: SnapshotUnreviewedFinding[];
}

const repeatCalls = (locus: SnapshotRepeatLocus): SignedFindingCall[] =>
  locus.calls.map((call) => ({
    sample: call.sample,
    // The counts classified, with TRGT's own beside them where QA's correction changed them.
    call: formatCorrectedCounts(
      call.alleles.map((allele) => allele.repeat_count),
      call.alleles.map((allele) => allele.trgt_repeat_count),
    ),
    status: call.status,
  }));

const paraphaseCalls = (region: SnapshotParaphaseEvidenceGene): SignedFindingCall[] =>
  region.samples.map((sample) => {
    // A region read by its alleles (RCCX) froze them too: they are the call as much as the copy number.
    const parts = [
      sample.copy_number.length ? `${sample.copy_number[0].label} ${sample.copy_number[0].value ?? 'no call'}` : null,
      sample.allele_reading ? describeAlleleReading(sample.allele_reading) : null,
    ].filter((part): part is string => part !== null);
    return { sample: sample.sample, call: parts.length ? parts.join(' · ') : null, status: sample.status };
  });

const reviewFields = (review: SnapshotRepeatReview | SnapshotParaphaseReview) => ({
  key: review.key,
  classification: review.classification,
  classificationLabel: review.classification_label,
  tags: review.tags,
  reported: review.reported,
  note: review.note,
  reviewedBy: review.reviewed_by,
  reviewedAt: review.reviewed_at,
  drift: review.drift,
});

const findingReviews = (snapshot: ReportSnapshot): SignedFindingReviews => ({
  reviews: [
    ...snapshot.repeat_expansion_reviews.map((review): SignedFindingReview => {
      const locus = review.evidence_snapshot?.evidence ?? null;
      return {
        kind: 'repeat',
        ...reviewFields(review),
        gene: locus?.gene ?? null,
        disease: locus?.disease ?? null,
        calls: locus ? repeatCalls(locus) : [],
      };
    }),
    ...snapshot.paraphase_reviews.map((review): SignedFindingReview => {
      const region = review.evidence_snapshot?.evidence ?? null;
      return {
        kind: 'paraphase',
        ...reviewFields(review),
        gene: region ? (region.region ?? region.gene) : null,
        disease: null,
        calls: region ? paraphaseCalls(region) : [],
      };
    }),
  ],
  unreviewed: snapshot.unreviewed_findings,
});

// --- The reported variants and their reviews ---------------------------------------------

/** An override of a sign-out gate, as frozen. */
export interface SignedAcknowledgement {
  acknowledged: boolean;
  reason: string | null;
}

export interface SignedAcmgCriterion {
  code: string;
  name: string;
  description: string;
  direction: 'pathogenic' | 'benign';
  strengthLabel: string;
  evidence: string | null;
}

/** A frozen value (a frequency, a score, the consequence), written as the report writes it (null: no value). */
export interface SignedEvidenceValue {
  label: string;
  value: string | null;
}

/** What `build_evidence_snapshot` froze when the variant was classified, written for the signed view. */
export interface SignedEvidence {
  /** Each ALT's ClinVar in CoGA's release, as the classification froze it. */
  clinvarCoga: ClinvarCogaOut[];
  annotationVersion: string | null;
  capturedAt: string;
  /** The primary transcript the consequence, frequencies and scores were read from. */
  transcriptId: string | null;
  consequence: SignedEvidenceValue[];
  frequencies: SignedEvidenceValue[];
  inSilico: SignedEvidenceValue[];
  /** The gene's missense Z PP2 read, which is frozen for a missense variant only; null for any other. */
  geneConstraint: SignedEvidenceValue[] | null;
  /**
   * Where that missense Z came from: 'gene_profile', 'vcf' (the VCF's own MISSENSE_Z, read when
   * the gene profile held none), or null when neither held one.
   */
  geneConstraintSource: string | null;
}

export interface SignedSmallVariant {
  variantId: string;
  /**
   * The class its review showed, frozen at sign-out (`class_shown`) by the family page's
   * rule; null: *Not classified*.
   */
  classification: string | null;
  /**
   * Its ACMG classification when that is another class than the class shown: shown beside it as
   * the ACMG score. Null otherwise.
   */
  score: string | null;
  pointTotal: number | null;
  /** The accepted criteria, the ones the classification rests on, named from the catalogue. */
  criteria: SignedAcmgCriterion[];
  tags: string[];
  note: string | null;
  /** Null when no evidence was frozen (the variant was not saved through ACMG classify). */
  evidence: SignedEvidence | null;
  /**
   * The compound-het pair review that put the variant in the report, as frozen with it: the
   * pair's report tag reports both its variants, whatever their own reviews hold
   * (`report_signout_service._reported_reviews`). Null when its own review's report tag does.
   */
  compoundHet: SnapshotCompoundHetPair | null;
}

export interface SignedCnvCriterion {
  code: string;
  name: string;
  points: number | null;
  evidence: string | null;
}

export interface SignedStructuralVariant {
  variantId: string;
  /**
   * The class its review showed, frozen at sign-out (`class_shown`) as the SV page shows
   * it; null: *Not classified*.
   */
  classification: string | null;
  /**
   * The CNV scoring's class when that is another class than the class shown: shown beside it as
   * the CNV score, never as the class. Null otherwise.
   */
  score: string | null;
  pointTotal: number | null;
  criteria: SignedCnvCriterion[];
  tags: string[];
  note: string | null;
}

const acmgCriteria = (acmg: AcmgClassificationPayload | null): SignedAcmgCriterion[] =>
  (acmg?.criteria ?? [])
    .filter((criterion) => criterion.accepted)
    .map((criterion) => {
      const def = (ACMG_CRITERIA_BY_CODE as Partial<Record<string, AcmgCriterionDef>>)[criterion.code];
      return {
        code: criterion.code,
        name: def?.name ?? criterion.code,
        description: def?.description ?? '',
        direction: def?.direction ?? 'pathogenic',
        strengthLabel: STRENGTH_LABELS[criterion.strength as AcmgStrength] || criterion.strength,
        evidence: criterion.evidence ?? null,
      };
    });

// The consequence, frequencies and in-silico scores a small-variant classification's evidence
// freezes from its primary transcript, and its gene's missense Z (backend
// `small_variant_review_acmg.small_variant_evidence`), in the order a reviewer reads them, each
// with how the report writes it: an allele frequency as the variant description does, a count
// whole, a score to its digits, a consequence or a prediction as annotated, a list of names
// joined. The groups are open maps keyed by field, so each value is read for its field's kind.
interface EvidenceField {
  key: string;
  label: string;
  format: 'frequency' | 'count' | 'text' | 'names' | number;
}

// The consequence term(s), the impact and LOFTEE's loss-of-function call, as the variant card
// names it (LoF HC).
const CONSEQUENCE_FIELDS: EvidenceField[] = [
  { key: 'effect', label: 'consequence', format: 'text' },
  { key: 'impact', label: 'impact', format: 'text' },
  { key: 'lof', label: 'LoF', format: 'text' },
  // LOFTEE's flags and VEP's NMD prediction, which make PVS1 Consider.
  { key: 'lof_flags', label: 'LoF flags', format: 'text' },
  { key: 'nmd', label: 'NMD', format: 'text' },
  // Frozen for a multi-allelic record only: the ALT the values are of.
  { key: 'alt_allele', label: 'of ALT', format: 'text' },
];

const FREQUENCY_FIELDS: EvidenceField[] = [
  { key: 'gnomad_af', label: 'gnomAD AF', format: 'frequency' },
  // The gnomAD datasets the variant's callset was annotated with, which say whether a variant
  // without a gnomAD AF is absent from gnomAD (PM2).
  { key: 'gnomad_annotated', label: 'gnomAD datasets', format: 'names' },
  { key: 'gnomad_exomes_af', label: 'gnomAD exomes AF', format: 'frequency' },
  { key: 'gnomad_genomes_af', label: 'gnomAD genomes AF', format: 'frequency' },
  { key: 'gnomad_popmax_af', label: 'gnomAD popmax AF', format: 'frequency' },
  { key: 'max_af', label: 'VEP MAX_AF', format: 'frequency' },
  { key: 'gnomad_faf95_af', label: 'gnomAD FAF95', format: 'frequency' },
  { key: 'topmed_af', label: 'TOPMed AF', format: 'frequency' },
  { key: 'gnomad_ac', label: 'gnomAD allele count', format: 'count' },
  { key: 'gnomad_hom_count', label: 'gnomAD homozygotes', format: 'count' },
  { key: 'gnomad_hemi_count', label: 'gnomAD hemizygotes', format: 'count' },
  // Frozen for a chrM variant only: the mtDNA population frequencies the mtDNA criteria read.
  { key: 'gnomad_mt_af_hom', label: 'gnomAD-MT homoplasmic AF', format: 'frequency' },
  { key: 'gnomad_mt_af_het', label: 'gnomAD-MT heteroplasmic AF', format: 'frequency' },
  { key: 'helix_af_hom', label: 'HelixMTdb homoplasmic AF', format: 'frequency' },
  { key: 'helix_af_het', label: 'HelixMTdb heteroplasmic AF', format: 'frequency' },
];

const IN_SILICO_FIELDS: EvidenceField[] = [
  { key: 'cadd_phred', label: 'CADD', format: 1 },
  { key: 'revel', label: 'REVEL', format: 3 },
  { key: 'spliceai_max', label: 'SpliceAI', format: 2 },
  { key: 'sift', label: 'SIFT', format: 'text' },
  { key: 'polyphen', label: 'PolyPhen', format: 'text' },
  { key: 'alpha_missense_class', label: 'AlphaMissense class', format: 'text' },
  { key: 'alpha_missense_pathogenicity', label: 'AlphaMissense score', format: 3 },
];

// The gene's missense constraint the PP2 suggestion reads: frozen for a missense variant only,
// with where it came from (MISSENSE_Z_SOURCE_KEY).
const GENE_CONSTRAINT_FIELDS: EvidenceField[] = [{ key: 'gene_missense_z', label: 'gnomAD missense Z', format: 2 }];

// The source of the frozen missense Z: the gene's profile, else the VCF's own
// MISSENSE_Z.
const MISSENSE_Z_SOURCE_KEY = 'gene_missense_z_source';
const MISSENSE_Z_SOURCE_LABEL: Record<string, string> = { gene_profile: 'gene profile', vcf: 'VCF' };

/** A value of an evidence map read as text: null for none, or for a value of another kind. */
const asText = (value: unknown): string | null => (typeof value === 'string' && value.trim() ? value : null);

const missenseZSource = (constraint: Record<string, unknown> | null): string | null =>
  asText(constraint?.[MISSENSE_Z_SOURCE_KEY]);

const missenseZSourceLabel = (source: unknown): string | null => {
  const value = asText(source);
  return value === null ? null : (MISSENSE_Z_SOURCE_LABEL[value] ?? value);
};

// A value of the wrong kind for its field is not guessed: it reads as no value.
const formatEvidenceValue = (field: EvidenceField, value: unknown): string | null => {
  if (field.format === 'text') return asText(value);
  if (field.format === 'names') {
    const names = Array.isArray(value) ? value.filter((item): item is string => asText(item) !== null) : [];
    return names.length ? names.join(' and ') : null;
  }
  if (typeof value !== 'number' || !Number.isFinite(value)) return null;
  if (field.format === 'frequency') return formatAlleleFrequency(value);
  return typeof field.format === 'number' ? value.toFixed(field.format) : String(value);
};

const evidenceValues = (group: Record<string, unknown>, fields: EvidenceField[]): SignedEvidenceValue[] =>
  fields
    .filter((field) => field.key in group)
    .map((field) => ({ label: field.label, value: formatEvidenceValue(field, group[field.key]) }));

const smallVariant = (entry: SnapshotReportedVariant): SignedSmallVariant => {
  const evidence = entry.evidence_snapshot;
  return {
    variantId: entry.variant_id,
    // The class its review showed, frozen at sign-out by the family page's rule, with
    // the ACMG classification beside it as the score when that is another class.
    classification: entry.class_shown,
    score: scoreBesideClass(entry.class_shown, entry.acmg?.classification),
    pointTotal: entry.acmg?.point_total ?? null,
    criteria: acmgCriteria(entry.acmg),
    tags: entry.tags,
    note: entry.note,
    evidence: evidence
      ? {
          clinvarCoga: evidence.clinvar_coga,
          annotationVersion: evidence.annotation_version,
          capturedAt: evidence.captured_at,
          transcriptId: evidence.transcript_id,
          consequence: evidenceValues(evidence.consequence, CONSEQUENCE_FIELDS),
          frequencies: evidenceValues(evidence.frequencies, FREQUENCY_FIELDS),
          inSilico: evidenceValues(evidence.in_silico, IN_SILICO_FIELDS),
          geneConstraint: evidence.gene_constraint ? evidenceValues(evidence.gene_constraint, GENE_CONSTRAINT_FIELDS) : null,
          geneConstraintSource: missenseZSource(evidence.gene_constraint),
        }
      : null,
    compoundHet: entry.compound_het,
  };
};

const structuralVariant = (entry: SnapshotReportedStructuralVariant): SignedStructuralVariant => {
  const definitions = cnvCriterionMap(entry.cnv_acmg?.kind === 'gain' ? 'gain' : 'loss');
  return {
    variantId: entry.variant_id,
    // The class its review showed, frozen at sign-out as the SV page shows it, with the
    // CNV scoring beside it as the score, never as the class.
    classification: entry.class_shown,
    score: scoreBesideClass(entry.class_shown, entry.cnv_acmg?.classification),
    pointTotal: entry.cnv_point_total,
    criteria: (entry.cnv_acmg?.criteria ?? [])
      .filter((criterion) => criterion.accepted)
      .map((criterion) => ({
        code: criterion.code,
        name: definitions[criterion.code]?.name ?? criterion.code,
        points: criterion.points ?? null,
        evidence: criterion.evidence ?? null,
      })),
    tags: entry.tags,
    note: entry.note,
  };
};

// --- The checks at sign-out ------------------------------------------------------------

export interface SignedQcCheck {
  label: string;
  status: QcStatus;
  message: string;
}

export interface SignedSampleQc {
  overallStatus: QcStatus;
  /** The application the Sample QC read the family as ('pgt', 'nipt', 'wgs', ...). */
  application: SnapshotSampleQc['application'];
  applicationLabel: string;
  /** Every check, each labelled by what it checked, in the order the Sample QC page lists them. */
  checks: SignedQcCheck[];
  notes: string[];
}

const sampleQc = (qc: SnapshotSampleQc): SignedSampleQc => ({
  overallStatus: qc.overall_status,
  application: qc.application,
  applicationLabel: qc.application_label,
  checks: [
    ...qc.sex_checks.map((check) => ({ label: `Sex of ${check.sample_id}`, status: check.status, message: check.message })),
    ...qc.relatedness_checks.map((check) => ({
      label: `Relatedness of ${check.sample_a} and ${check.sample_b} (expected ${check.expected_relationship})`,
      status: check.status,
      message: check.message,
    })),
    ...qc.mendelian_checks.map((check) => ({
      label: `Mendelian consistency of ${check.child}`,
      status: check.status,
      message: check.message,
    })),
    ...(qc.paternity_check
      ? [{ label: `Paternity (cfDNA) of ${qc.paternity_check.father}`, status: qc.paternity_check.status, message: qc.paternity_check.message }]
      : []),
    ...(qc.fetal_sex_check
      ? [{ label: 'Fetal sex (cfDNA)', status: qc.fetal_sex_check.status, message: qc.fetal_sex_check.message }]
      : []),
    ...(qc.category_qc_check
      ? [{ label: 'cfDNA category distribution', status: qc.category_qc_check.status, message: qc.category_qc_check.message }]
      : []),
  ],
  notes: qc.notes,
});

export interface SignedSequencingQcSample {
  sampleId: string;
  verdict: QcStatus;
  /** Every metric the record holds for the sample, as measured, with its verdict. */
  metrics: SnapshotQcMetric[];
}

/** The sequencing QC of one analysis, judged against that analysis's cut-offs. */
export interface SignedSequencingQcAnalysis {
  analysis: string;
  /** The profiles its cut-offs came from, in the order read: its own, the family's, the default. */
  profileLabels: string[];
  samples: SignedSequencingQcSample[];
}

export interface SignedSequencingQc {
  /** Why the cut-offs could not be resolved at sign-out, when they could not. */
  unavailable: string | null;
  /** Each analysis's sequencing QC the record holds, by analysis, each sample by its id. */
  analyses: SignedSequencingQcAnalysis[];
}

const sequencingQc = (qc: SnapshotSequencingQc): SignedSequencingQc => ({
  unavailable: qc.unavailable,
  analyses: Object.keys(qc.analyses)
    .sort()
    .map((analysis) => {
      const frozen = qc.analyses[analysis];
      return {
        analysis,
        profileLabels: frozen.profiles.map((profile) => profile.label),
        samples: Object.keys(frozen.samples)
          .sort()
          .map((sampleId) => ({ sampleId, verdict: frozen.samples[sampleId].verdict, metrics: frozen.samples[sampleId].metrics })),
      };
    }),
});

// --- The record ------------------------------------------------------------------------

/**
 * What a signed record is (owner decision of 2026-10-14), frozen into each record
 * (`record_statement`).
 */
export const ANALYTICAL_SIGN_OFF_STATEMENT =
  'This record is the analytical sign-off in CoGA, which closes and freezes the analysis; the medical sign-off of the patient report happens in the EPD, which refers to this record by its report code.';

/** The same, on the live report, where the case is signed out. */
export const LIVE_REPORT_SIGN_OFF_STATEMENT =
  'Signing out is the analytical sign-off in CoGA, which closes and freezes the analysis; the medical sign-off of the patient report happens in the EPD, which refers to the signed record by its report code.';

export interface SignedReferenceData {
  geneReference: SignedRecordSection<SnapshotGeneReference>;
  /** `recorded` with null: no knowledgebase was loaded. */
  clinicalCnvs: SignedRecordSection<SnapshotClinicalCnvRelease | null>;
  /** The ClinVar release CoGA loaded itself; `recorded` with null: none for the assembly. */
  clinvarCoga: SignedRecordSection<SnapshotClinvarRelease | null>;
}

export interface SignedReport {
  /** What the record says it is. */
  statement: string;
  familyId: string;
  /**
   * The analysis the record closes (`analysis_type`): each analysis of a family that holds
   * several is signed out on its own; null for a family that held none.
   */
  analysisType: string | null;
  assembly: string | null;
  modules: SnapshotModule[];
  drift: SnapshotDrift;
  /** The SV/CNV classifications' evidence drift. */
  structuralDrift: SnapshotStructuralDrift;
  driftAcknowledgement: SignedAcknowledgement;
  sampleQc: SignedSampleQc;
  qcAcknowledgement: SignedAcknowledgement;
  sequencingQc: SignedSequencingQc;
  /** Null: the import was complete. */
  importIncomplete: FamilyImportIncomplete | null;
  /** The imports that had begun writing the family and not finished, oldest first. */
  importUnfinished: FamilyImportUnfinished[];
  importAcknowledgement: SignedAcknowledgement;
  /**
   * Each package folder the family came from (one per analysis it was imported for), changed or
   * gone after its import; empty: each as imported (or no delivery's).
   */
  packageSourceChanges: SnapshotPackageSourceChange[];
  packageSourceAcknowledgement: SignedAcknowledgement;
  reportedVariants: SignedSmallVariant[];
  reportedStructuralVariants: SignedStructuralVariant[];
  /** What the analysis looked at (signed_record_sections.py). */
  variantDescriptions: SignedRecordSection<SnapshotVariantDescriptions>;
  genePanels: SignedRecordSection<SnapshotGenePanels>;
  referenceData: SignedReferenceData;
  /**
   * The repeat calls and the Paraphase results: every record holds both, those of an analysis
   * whose calls are another analysis's without a call (signout_scope.py).
   */
  repeatExpansions: SignedRecordSection<SnapshotRepeatExpansions>;
  paraphase: SignedRecordSection<SnapshotParaphase>;
  /** What each coverage track of the family's samples held. */
  coverageTracks: SignedRecordSection<SnapshotCoverageTracks>;
  /** The delivered package and its corrections at intake. */
  packageIntake: SignedRecordSection<SnapshotPackageIntake>;
  /** A PGT family's embryo calls at the ROI; `absent` from a record of any other family. */
  pgtAnalysis: SignedApplicationSection<PgtAnalysisOut>;
  /** A monogenic NIPT family's NIPT results; `absent` from a record of any other family. */
  nipt: SignedApplicationSection<SnapshotNipt>;
  /** A conventional NIPT family's results; `absent` from a record of a family without ccnv output. */
  cnipt: SignedApplicationSection<SnapshotCnipt>;
  findingReviews: SignedFindingReviews;
  unreviewedAcknowledgement: SignedAcknowledgement;
}

/** The signed version's frozen snapshot, read for the signed view. */
export const parseSignedReport = (snapshot: ReportSnapshot): SignedReport => ({
  statement: snapshot.record_statement,
  familyId: snapshot.family_id,
  analysisType: snapshot.analysis_type,
  assembly: snapshot.assembly,
  modules: snapshot.modules,
  drift: snapshot.drift,
  structuralDrift: snapshot.structural_drift,
  driftAcknowledgement: { acknowledged: snapshot.acknowledged_drift, reason: snapshot.drift_acknowledgement_reason },
  sampleQc: sampleQc(snapshot.sample_qc),
  qcAcknowledgement: { acknowledged: snapshot.acknowledged_qc, reason: snapshot.qc_acknowledgement_reason },
  sequencingQc: sequencingQc(snapshot.sequencing_qc),
  importIncomplete: snapshot.import_incomplete ? importIncompleteMarks(snapshot.import_incomplete) : null,
  importUnfinished: importUnfinishedMarks(snapshot.import_unfinished),
  importAcknowledgement: {
    acknowledged: snapshot.acknowledged_import_incomplete,
    reason: snapshot.import_incomplete_acknowledgement_reason,
  },
  packageSourceChanges: snapshot.package_source_changes,
  packageSourceAcknowledgement: {
    acknowledged: snapshot.acknowledged_package_source_change,
    reason: snapshot.package_source_change_acknowledgement_reason,
  },
  reportedVariants: snapshot.reported_variants.map(smallVariant),
  reportedStructuralVariants: snapshot.reported_structural_variants.map(structuralVariant),
  variantDescriptions: recordSection(snapshot.variant_descriptions),
  genePanels: recordSection(snapshot.gene_panels),
  referenceData: {
    geneReference: recordSection(snapshot.reference_data.gene_reference),
    clinicalCnvs: loadedOrNone(snapshot.reference_data.clinical_cnvs),
    clinvarCoga: loadedOrNone(snapshot.reference_data.clinvar_coga),
  },
  repeatExpansions: recordSection(snapshot.repeat_expansions),
  paraphase: recordSection(snapshot.paraphase),
  coverageTracks: recordSection(snapshot.coverage_tracks),
  packageIntake: recordSection(snapshot.package_intake),
  pgtAnalysis: applicationSection(snapshot.pgt_analysis),
  nipt: applicationSection(snapshot.nipt),
  cnipt: applicationSection(snapshot.cnipt),
  findingReviews: findingReviews(snapshot),
  unreviewedAcknowledgement: {
    acknowledged: snapshot.acknowledged_unreviewed_findings,
    reason: snapshot.unreviewed_findings_acknowledgement_reason,
  },
});

/**
 * Whether the record is a monogenic NIPT family's: it holds the NIPT results. Any other family's
 * record holds no NIPT section, and the signed view says nothing of one.
 */
export const isNiptRecord = (record: SignedReport): boolean => record.nipt.state !== 'absent';

// --- Wording shared by the live and the signed report ----------------------

/** `2026-06-25 10:00 UTC` from an ISO timestamp, as the report writes times. */
export const formatReportTime = (iso: string): string => `${iso.replace('T', ' ').slice(0, 16)} UTC`;

/**
 * One module and its version, as the report footer lists it. A database cited at
 * different releases by different pipelines lists each: "GENCODE 49 (snv),
 * 45 (sv)".
 */
export const describeModuleVersion = (module: {
  key?: string | null;
  label?: string | null;
  version?: string | null;
  detail?: string | null;
  by_modality?: Record<string, string> | null;
}): string => {
  const label = module.label || module.key || 'module';
  if (module.by_modality && new Set(Object.values(module.by_modality)).size > 1) {
    return `${label} ${Object.entries(module.by_modality)
      .map(([modality, version]) => `${version} (${modality})`)
      .join(', ')}`;
  }
  return `${label} ${module.version}${module.detail ? ` (${module.detail})` : ''}`;
};

/** The modules that carry a version, joined as the footer lists them; null when none do. */
export const describeModuleVersions = (
  modules: Parameters<typeof describeModuleVersion>[0][],
): string | null => {
  const versioned = modules.filter((module) => module.version);
  return versioned.length ? versioned.map(describeModuleVersion).join(' · ') : null;
};

// Snapshot sections the sign-out check can report as changed (report_signout_service
// REPORT_CONTENT_SECTIONS), in words a reviewer reads.
const REPORT_SECTION_LABELS: Record<string, string> = {
  assembly: 'reference assembly',
  modules: 'annotation and pipeline versions',
  reported_variants: 'reported small variants',
  reported_structural_variants: 'reported structural variants',
  drift: 'evidence drift',
  structural_drift: 'structural-variant evidence drift',
  sample_qc: 'sample-integrity QC',
  sequencing_qc: 'sequencing QC cut-offs',
  import_incomplete: 'import completeness',
  import_unfinished: 'unfinished imports',
  package_source_changes: 'package folders after their import',
  variant_descriptions: 'variant descriptions',
  gene_panels: 'gene panels applied',
  reference_data: 'reference-data releases',
  repeat_expansions: 'repeat expansions',
  paraphase: 'Paraphase results',
  coverage_tracks: 'coverage tracks',
  package_intake: 'delivered package and its corrections',
  pgt_analysis: 'PGT embryo results',
  nipt: 'NIPT results',
  cnipt: 'conventional NIPT results',
  repeat_expansion_reviews: 'repeat locus reviews',
  paraphase_reviews: 'Paraphase region reviews',
  finding_review_drift: 'repeat and Paraphase review drift',
  unreviewed_findings: 'repeat and Paraphase calls without a review',
};

/** The sections the sign-out check names as changed: "reported small variants and …". */
export const describeReportSections = (sections: string[]): string =>
  joinWithAnd(sections.map((section) => REPORT_SECTION_LABELS[section] ?? section));

// --- Wording of what the analysis looked at --------------------------------------------

/**
 * A genotype as a variant description records it: a small variant's call with its depths, a
 * structural variant's with its copy number and the reads that support the call.
 */
export interface SignedGenotype {
  sample: string;
  gt: string;
  dp?: number | null;
  gq?: number | null;
  ad?: number[] | null;
  af?: number[] | null;
  cn?: number | null;
  read_support?: number | null;
}

/** One sample's genotype as reviewed: "PROBAND 0/1 (depth 30, AD 15,15)". */
export const describeGenotype = (genotype: SignedGenotype): string => {
  const details = [
    genotype.dp != null ? `depth ${genotype.dp}` : null,
    genotype.gq != null ? `GQ ${genotype.gq}` : null,
    genotype.ad?.length ? `AD ${genotype.ad.join(',')}` : null,
    genotype.af?.length ? `VAF ${genotype.af.join(',')}` : null,
    genotype.cn != null ? `copy number ${genotype.cn}` : null,
    genotype.read_support != null ? `${genotype.read_support} supporting reads` : null,
  ].filter((part): part is string => part !== null);
  return `${genotype.sample} ${genotype.gt}${details.length ? ` (${details.join(', ')})` : ''}`;
};

/** A small variant as reviewed: "GENE c.10C>T p.(Arg4Trp), missense_variant (MODERATE)". */
export const describeSmallVariantDescription = (description: SnapshotSmallVariantDescription): string => {
  const name = [description.gene ?? 'No gene', description.hgvsc, description.hgvsp]
    .filter((part): part is string => Boolean(part))
    .join(' ');
  const consequence = description.consequence
    ? `, ${description.consequence.replace(/_/g, ' ')}${description.impact ? ` (${description.impact})` : ''}`
    : '';
  return `${name}${consequence}`;
};

/** Where it is, with VEP's HGVS.g where the annotation had it, on which transcript, in which callset. */
export const describeSmallVariantLocus = (description: SnapshotSmallVariantDescription): string =>
  [
    `${description.chrom}:${description.start.toLocaleString()} ${description.ref ?? '?'} → ${description.alt ?? '?'}`,
    description.hgvsg,
    description.transcript
      ? `transcript ${description.transcript}${description.mane_select ? ' (MANE Select)' : ''}`
      : null,
    description.source ? `callset ${description.source}` : null,
  ]
    .filter((part): part is string => Boolean(part))
    .join(' · ');

const SV_TYPE_WORDS: Record<string, string> = {
  DEL: 'Deletion',
  DUP: 'Duplication',
  INS: 'Insertion',
  INV: 'Inversion',
  BND: 'Breakend',
  TRA: 'Translocation',
  CNV: 'Copy-number variant',
};

/** A structural variant as reviewed: "Deletion (copy loss), 1:7,000-12,000, 5,000 bp, 13q13.1, caller needlr". */
export const describeStructuralVariantDescription = (
  description: SnapshotStructuralVariantDescription,
): string => {
  const type = SV_TYPE_WORDS[description.sv_type.toUpperCase()] ?? description.sv_type;
  const change = description.copy_change ? ` (copy ${description.copy_change})` : '';
  const mate =
    description.remote_chrom && description.remote_start !== null
      ? `mate ${description.remote_chrom}:${description.remote_start.toLocaleString()}`
      : null;
  return [
    `${type}${change}`,
    `${description.chrom}:${description.start.toLocaleString()}-${description.end.toLocaleString()}`,
    mate,
    description.length !== null ? `${description.length.toLocaleString()} bp` : null,
    description.cytoband,
    description.source ? `caller ${description.source}` : null,
  ]
    .filter((part): part is string => Boolean(part))
    .join(', ');
};

/** One gene the SV overlaps: "GENE exons 1–4 of 4, whole gene, transcript ENST01 (MANE Select)". */
const describeSvGeneOverlap = (gene: SnapshotSvGeneOverlap): string =>
  [`${gene.gene} ${svGeneOverlapText(gene)}`, gene.whole_transcript ? 'whole gene' : null, `transcript ${svGeneTranscriptText(gene)}`]
    .filter((part): part is string => part !== null)
    .join(', ');

/** Where the SV lies, worded as its card's chip, and the genes it overlaps in the card's order. */
const describeSvGeneLocation = (location: SnapshotSvGeneLocation | null): string => {
  if (location === null) return 'No gene location: the assembly holds no transcripts';
  const label = svGeneLocationLabel(location);
  if (!location.genes.length) return label;
  const genes = location.genes.map(describeSvGeneOverlap).join('; ');
  return location.genes.length === 1 ? `${label}: ${genes}` : `${label}; as the card ranked them: ${genes}`;
};

/**
 * The genes of a structural variant as reviewed: where it lies against the assembly's transcripts
 * and the genes it overlaps, in the order its card ranked them (the first headed the card); then
 * the genes its annotation names. "Exonic · 2 exons; as the card ranked them: GENE_A exons 2–3 of
 * 12, transcript ENST01 (MANE Select); GENE_B intron 1 of 4, transcript ENST02 · the annotation
 * names GENE_A, GENE_C".
 */
export const describeStructuralVariantGenes = (description: SnapshotStructuralVariantDescription): string => {
  const named = description.annotated_genes.length
    ? `the annotation names ${description.annotated_genes.join(', ')}`
    : 'the annotation names no gene';
  return `${describeSvGeneLocation(description.gene_location)} · ${named}`;
};

/** A panel version the analysis applied, and the release it was read from. */
export const describeGenePanel = (panel: SnapshotAppliedGenePanel): string => {
  const head = `${panel.name ?? panel.panel_id}, version ${panel.version}, ${panel.gene_count} gene${
    panel.gene_count === 1 ? '' : 's'
  }`;
  let source = '';
  if (panel.source === 'panelapp') {
    source = `; PanelApp panel ${panel.external_id ?? '?'}, version ${panel.external_version ?? 'not stated'}${
      panel.confidence_levels?.length ? ` (confidence levels ${panel.confidence_levels.join(', ')})` : ''
    }${panel.source_updated_at ? `, imported ${formatReportTime(panel.source_updated_at)}` : ''}`;
  } else if (panel.external_version) {
    source = `; ${panel.source ?? 'source'} release ${panel.external_version}`;
  }
  const first = panel.first_applied_at
    ? `; first applied ${formatReportTime(panel.first_applied_at)}${panel.first_applied_by ? ` by ${panel.first_applied_by}` : ''}`
    : '';
  return `${head}${source}${first}`;
};

/** A locus's thresholds as the record froze them: "grey zone from 27, pathogenic from 36". */
export const describeRepeatThresholds = (locus: SnapshotRepeatLocus): string => {
  const parts = [
    locus.thresholds.intermediate_min !== null ? `grey zone from ${locus.thresholds.intermediate_min}` : null,
    locus.thresholds.premutation_min !== null ? `premutation from ${locus.thresholds.premutation_min}` : null,
    locus.thresholds.pathogenic_min !== null ? `pathogenic from ${locus.thresholds.pathogenic_min}` : null,
  ].filter((part): part is string => part !== null);
  return parts.length ? parts.join(', ') : 'no thresholds';
};

/** An allele's size as frozen: its count, with TRGT's own where QA's correction changed it. */
const describeRepeatAlleleSize = (allele: SnapshotRepeatCall['alleles'][number]): string => {
  if (allele.repeat_count === null) return allele.bp_length !== null ? `${allele.bp_length} bp` : '?';
  return allele.trgt_repeat_count !== null && allele.trgt_repeat_count !== allele.repeat_count
    ? `${allele.repeat_count} (TRGT ${allele.trgt_repeat_count})`
    : String(allele.repeat_count);
};

/**
 * One sample's call: "PROBAND 0/1: 18, 40 repeats — Pathogenic", with TRGT's own count beside a
 * count QA's correction changed ("17 (TRGT 18), 39 (TRGT 40) repeats"), and beside it each of its
 * counts the record froze near a boundary, in the repeat page's words: "… — Grey zone ⚠ Near a
 * boundary: 53 is within 3 repeats of 55 (Premutation)".
 */
export const describeRepeatCall = (call: SnapshotRepeatCall): string => {
  const sizes = call.alleles.map(describeRepeatAlleleSize).join(', ');
  const warnings = call.alleles.flatMap((allele) =>
    allele.count_unit_warning ? [describeCountUnitWarning(allele.count_unit_warning)] : [],
  );
  return `${call.sample} ${call.genotype ?? 'no call'}${sizes ? `: ${sizes} repeats` : ''} — ${repeatStatusLabel(call.status)}${
    call.note ? ` (${call.note})` : ''
  }${warnings.length ? ` ⚠ ${COUNT_UNIT_MARK}: ${warnings.join(', ')}` : ''}`;
};

/**
 * QA's count correction at a locus as the record froze it: "TRGT's count −1 — Offset from VAL-7
 * (qa-lead, 2026-10-20 09:30 UTC)", "none — Checked on TRGT 5 (…)", or "none (no QA record)".
 */
export const describeCountUnits = (units: SnapshotCountUnits): string => {
  const state = describeCountOffset(units.count_offset) ?? 'none';
  if (!units.reason) return `${state} (no QA record)`;
  const recorded = [units.updated_by, units.updated_at ? formatReportTime(units.updated_at) : null]
    .filter((part): part is string => Boolean(part))
    .join(', ');
  return `${state} — ${units.reason}${recorded ? ` (${recorded})` : ''}`;
};

/**
 * A locus's calls on one line, as the signed view lists them, and QA's count correction there:
 * "PROBAND 1/2: 30, 53 repeats — Grey zone ⚠ Near a boundary: …; MOTHER 1/2: 30, 40 repeats —
 * Normal. Count correction: none (no QA record)."
 */
export const describeRepeatLocusCalls = (locus: SnapshotRepeatLocus): string => {
  const calls = locus.calls.map(describeRepeatCall).join('; ');
  const units = `Count correction: ${describeCountUnits(locus.count_units)}.`;
  return calls ? `${calls}. ${units}` : units;
};

/** Why a count was marked near a boundary, said once for the section. */
export const describeCountUnitMargin = (margin: number): string =>
  `A count within ${margin} repeats of a classification boundary was marked ⚠ ${COUNT_UNIT_MARK}: TRGT’s count need not be the clinical repeat number the cut-offs count, and a difference of that size could change its status. The status stands as classified.`;

/**
 * Why a count differs from TRGT's, said once for the section, where the record froze a count
 * correction at any locus (CLIN-57); null where none was recorded.
 */
export const describeCountCorrections = (repeats: SnapshotRepeatExpansions): string | null =>
  repeats.loci.some((locus) => locus.count_units.count_offset !== 0)
    ? 'Where QA had recorded a count correction for a locus, each count there is TRGT’s count with that correction, the count its status was classified from; TRGT’s own count follows in brackets.'
    : null;

const catalogueWords = (count: number, noun: string, sources: string[], digest: string): string =>
  `${count} ${noun}${sources.length ? ` (${sources.join(', ')})` : ''}, digest ${digest.slice(0, 12)}`;

/** The TRGT catalogue as the record names it: "82 loci (STRchive, CoGA built-in), digest 1a2b3c4d…". */
export const describeRepeatCatalogue = (catalogue: SnapshotRepeatCatalogue): string =>
  catalogueWords(catalogue.loci, 'loci', catalogue.sources, catalogue.digest);

/** The Paraphase catalogue as the record names it: "14 regions, digest 0123456789ab". */
export const describeParaphaseCatalogue = (catalogue: SnapshotParaphaseCatalogue): string =>
  catalogueWords(catalogue.regions, 'regions', [], catalogue.digest);

const PARAPHASE_STATUS_WORDS: Record<string, string> = {
  pathogenic: 'Pathogenic',
  carrier: 'Carrier',
  normal: 'Normal',
  review: 'Review',
  no_call: 'No-call',
  none: 'No change',
};

export const paraphaseStatusWords = (status: string | null): string =>
  status ? (PARAPHASE_STATUS_WORDS[status] ?? status) : 'Not assessed';

// A Paraphase region's status rule, allele rule and allele readings are frozen as the
// catalogue defines them, open JSON in the contract: their words read them by key.
const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

const stringList = (value: unknown): string[] =>
  Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : [];

const RULE_OPERATORS: Record<string, string> = { eq: '=', lte: '≤', gte: '≥', lt: '<', gt: '>' };

/** A Paraphase status rule as words: "status by smn1_cn: pathogenic = 0, carrier = 1, normal ≥ 2"; null without one. */
export const describeStatusRule = (rule: Record<string, unknown> | null): string | null => {
  if (!rule || !asText(rule.field)) return null;
  const parts = ['pathogenic', 'carrier', 'normal']
    .filter((status) => isRecord(rule[status]))
    .map(
      (status) =>
        `${status} ${Object.entries(rule[status] as Record<string, unknown>)
          .map(([operator, bound]) => `${RULE_OPERATORS[operator] ?? operator} ${String(bound)}`)
          .join(' and ')}`,
    );
  return `status by ${String(rule.field)}: ${parts.join(', ')}`;
};

/**
 * A Paraphase allele rule as words: "review unless phasing_success and 2 labels in
 * annotated_alleles, each one of WT, …, duplication_WT_plus_…"; null without one.
 */
export const describeAlleleRule = (rule: Record<string, unknown> | null): string | null => {
  if (!rule || !asText(rule.field)) return null;
  const normal = [...stringList(rule.normal), ...stringList(rule.normal_prefixes).map((prefix) => `${prefix}…`)].join(', ');
  const count = typeof rule.alleles === 'number' ? rule.alleles : null;
  const phasing = asText(rule.phasing_field);
  const labels =
    count === null
      ? `every label in ${String(rule.field)} one of ${normal}`
      : `${count} labels in ${String(rule.field)}, each one of ${normal}`;
  return `review unless ${phasing ? `${phasing} and ` : ''}${labels}`;
};

/**
 * What an allele rule read of a call, in words: "alleles WT / Q319X", and ", phasing failed"
 * or ", phasing not given" where Paraphase did not join the copies or did not say. A label can
 * hold commas of its own (deletion_P31L,G111Vfs), so the labels are joined by a slash.
 */
export const describeAlleleReading = (reading: SnapshotParaphaseAlleleReading): string => {
  const alleles = stringList(reading.alleles);
  const phasing =
    reading.phasing_success === false
      ? ', phasing failed'
      : typeof reading.phasing_success !== 'boolean'
        ? ', phasing not given'
        : '';
  return `alleles ${alleles.length ? alleles.join(' / ') : 'not given'}${phasing}`;
};

const GENE_REFERENCE_SOURCES: Record<string, string> = {
  hgnc_complete_set: 'HGNC',
  dbnsfp_gene: 'dbNSFP',
  clingen_gene_validity: 'ClinGen validity',
  clingen_dosage: 'ClinGen dosage',
  gencc: 'GenCC',
  clinvar_gene_condition: 'ClinVar gene-condition',
  ncbi: 'NCBI Gene',
};

export const geneReferenceSourceLabel = (source: string): string =>
  GENE_REFERENCE_SOURCES[source] ?? source;

/** Each gene-reference source and the releases that answered: "HGNC 2026-09-01 · dbNSFP 5.4". */
export const describeGeneReferenceReleases = (reference: SnapshotGeneReference): string | null => {
  const releases = new Map<string, Set<string>>();
  reference.sources.forEach((source) => {
    if (!source.release) return;
    const label = geneReferenceSourceLabel(source.source);
    releases.set(label, (releases.get(label) ?? new Set()).add(source.release));
  });
  return releases.size
    ? Array.from(releases.entries())
        .map(([label, values]) => `${label} ${joinWithAnd(Array.from(values))}`)
        .join(' · ')
    : null;
};

/** The clinical CNV knowledgebase as signed: "loaded 2026-10-01 09:00 UTC (release not stated)". */
export const describeCnvKnowledgebase = (knowledgebase: SnapshotClinicalCnvRelease | null): string =>
  knowledgebase
    ? `${knowledgebase.source ?? 'source not named'}${
        knowledgebase.loaded_at ? `, loaded ${formatReportTime(knowledgebase.loaded_at)}` : ''
      } (release ${knowledgebase.release ?? 'not stated'}${
        knowledgebase.release_date ? `, ${knowledgebase.release_date}` : ''
      })`
    : 'none loaded';

/** The ClinVar release CoGA loaded, as the record names it. */
export const describeClinvarRelease = (release: SnapshotClinvarRelease | null): string =>
  release
    ? `${release.source_version ?? release.release}${
        release.loaded_at ? `, loaded ${formatReportTime(release.loaded_at)}` : ''
      }${release.records !== null ? `, ${release.records.toLocaleString()} alleles` : ''}`
    : 'none loaded for this assembly';

// --- Wording of the coverage tracks ---------------------------------------------------

const COVERAGE_CONTENT_WORDS: Record<SnapshotCoverageTrack['content'], string> = {
  read_depth: 'read depth',
  log2_ratio: 'log2 ratio',
  unknown: 'unknown',
};

/** How the signed record names a caller's coverage track: "coverage BED", "WisecondorX", … */
export const coverageTrackCaller = (source: string): string =>
  sourceBase(source) === 'web' ? 'coverage BED' : coverageSourceLabel(source);

/** Where a track's files came from, each once: "upload", "package", "upload and package". */
const coverageTrackOrigins = (track: SnapshotCoverageTrack): string =>
  joinWithAnd([...new Set(track.files.map((file) => file.loaded_from ?? 'origin not recorded'))]) ||
  'origin not recorded';

/** One coverage track on a line, as the footer lists them: "S1 WisecondorX (package) — log2 ratio". */
export const describeCoverageTrack = (track: SnapshotCoverageTrack): string =>
  `${track.sample} ${coverageTrackCaller(track.source)} (${coverageTrackOrigins(track)}) — ${
    COVERAGE_CONTENT_WORDS[track.content]
  }`;

/** Every coverage track on one line, as the footer lists them; "none" without one. */
export const describeCoverageTracks = (tracks: SnapshotCoverageTrack[]): string =>
  tracks.length ? tracks.map(describeCoverageTrack).join('; ') : 'none';

/** What a track held, and whether the depth checks read it as depth. */
export const describeCoverageContent = (track: SnapshotCoverageTrack): string => {
  if (track.content === 'read_depth') return 'read depth';
  if (track.content === 'log2_ratio') return 'log2 ratio, not read as depth';
  return sourceBase(track.source) === 'web'
    ? 'unknown: it declares neither read depth nor a log2 ratio, so it is not read as depth'
    : 'unknown: what it holds is not recorded, so it is not read as depth';
};

const FILE_ORIGIN_WORDS: Record<string, string> = {
  upload: 'a single-file upload',
  package: 'a package import',
};

/** The files a track was loaded from: "S1.bed, from a package import, 1,200 rows, loaded 2026-10-20 08:00 UTC". */
export const describeCoverageFiles = (track: SnapshotCoverageTrack): string =>
  track.files
    .map((file) =>
      [
        file.file ?? 'file not named',
        file.loaded_from ? `from ${FILE_ORIGIN_WORDS[file.loaded_from] ?? file.loaded_from}` : 'origin not recorded',
        file.rows !== null ? `${formatCount(file.rows)} row${file.rows === 1 ? '' : 's'}` : null,
        file.loaded_at ? `loaded ${formatReportTime(file.loaded_at)}` : null,
      ]
        .filter((part): part is string => Boolean(part))
        .join(', '),
    )
    .join('; ') || 'no file recorded';

// --- Wording of a NIPT family's NIPT results -------------------------------------------

const sitesWord = (count: number): string => `${formatCount(count)} category-7 site${count === 1 ? '' : 's'}`;

/** The fetal fraction as signed: "12.0% (95% CI 10.9%–13.1%) from 40 category-7 sites; per-site median 11.8%". */
export const describeNiptFetalFraction = (ff: SnapshotNiptFetalFraction): string => {
  if (ff.ff_computed === null) return `not estimated, from ${sitesWord(ff.n_sites)}`;
  const interval = ff.ci_low !== null && ff.ci_high !== null ? ` (95% CI ${pct(ff.ci_low)}–${pct(ff.ci_high)})` : '';
  const median = ff.ff_median !== null ? `; per-site median ${pct(ff.ff_median)}` : '';
  return `${pct(ff.ff_computed)}${interval} from ${sitesWord(ff.n_sites)}${median}`;
};

/** The fetal sex as signed, with what each signal read. */
export const describeNiptFetalSex = (sex: SnapshotNiptFetalSex): string =>
  `${sex.call.charAt(0).toUpperCase()}${sex.call.slice(1)} (the father's X alleles read ${
    sex.paternal_x
  }; the plasma's chrY coverage reads ${sex.chry})`;

/** The quality and artifact filters as signed: "48 cfDNA calls: 1 quality-filtered, 1 artifact-filtered, 46 analysed". */
export const describeNiptFunnel = (counts: Record<string, number>): string => {
  const parts = [
    `${formatCount(counts.total_in ?? 0)} cfDNA calls: ${formatCount(counts.failed_quality ?? 0)} quality-filtered`,
    `${formatCount(counts.failed_artifact ?? 0)} artifact-filtered`,
    `${formatCount(counts.passed ?? 0)} analysed`,
  ];
  const paternalOnly = counts.paternal_only ?? 0;
  return `${parts.join(', ')}${
    paternalOnly ? `; ${formatCount(paternalOnly)} paternal allele${paternalOnly === 1 ? '' : 's'} without a plasma call of ${paternalOnly === 1 ? 'its' : 'their'} own` : ''
  }`;
};

/** A count keyed by name ({"low_quality": 3}), as [name, count], in key order. */
export const countEntries = (counts: Record<string, number>): [string, number][] =>
  Object.keys(counts)
    .sort()
    .map((key) => [key, counts[key]]);

/** The NIPT categories' counts as [category, count], in category order. */
export const categoryCountEntries = (counts: Record<string, number>): [number, number][] =>
  Object.entries(counts)
    .map(([category, count]): [number, number] => [Number(category), count])
    .sort((a, b) => a[0] - b[0]);

/** The target coverage as signed: "median 800x over 60,000 targets; 1,500 below 300x, 1,000 with uncovered bases". */
export const describeNiptCoverage = (coverage: SnapshotNiptTargetCoverage): string =>
  `median ${depth(coverage.median_mean)} over ${formatCount(coverage.targets)} targets; ${formatCount(
    coverage.below_critical,
  )} below ${depth(coverage.critical_mean_depth)}, ${formatCount(coverage.incomplete)} with uncovered bases`;

const describeCoverageRegion = (region: SnapshotNiptCoverageRegion): string =>
  `${region.label ?? 'a region'} (${region.chrom}:${region.start.toLocaleString()}–${region.end.toLocaleString()})`;

/**
 * The notes of the coverage check without a per-target table as signed, word for word,
 * then what the check ran for: "CFDNA1: the coverage BED does not declare whether it holds read
 * depth or a log2 ratio; it is not read as depth. The coverage check ran without a gene or panel,
 * over the family’s region of interest GENEA locus (7:1–1,000)." "none." when it named no track.
 */
export const describeNiptCoverageNotes = (coverage: SnapshotNiptCoverageNotes): string => {
  const asked = [coverage.gene ? `gene ${coverage.gene}` : null, coverage.panel ? `panel ${coverage.panel}` : null]
    .filter((part): part is string => Boolean(part));
  const regions = coverage.regions.map(describeCoverageRegion).join('; ');
  const ranFor = asked.length
    ? `for ${asked.join(' and ')}, over ${regions || 'no region'}`
    : regions
      ? `without a gene or panel, over the family’s region of interest ${regions}`
      : 'without a gene or panel, over no region: the family had no region of interest';
  return `${coverage.notes.length ? coverage.notes.join(' ') : 'none.'} The coverage check ran ${ranFor}.`;
};

/**
 * A locked diagnostic candidate as signed: what the analysis said of it and what the criteria
 * read of it, worded as the report's variant card words them.
 */
export const describeSignedDiagnosticCandidate = (candidate: SnapshotNiptDiagnosticCandidate): string => {
  const parts = [
    candidate.category !== null ? `category ${candidate.category}` : 'unclassified',
    candidate.cf_vaf !== null
      ? `plasma ${pct(candidate.cf_vaf)}${
          candidate.cf_alt_reads !== null && candidate.cf_depth !== null
            ? ` (${candidate.cf_alt_reads} of ${candidate.cf_depth} reads)`
            : ''
        }`
      : 'no plasma call',
    candidate.father_state ? `father ${FATHER_STATE_LABELS[candidate.father_state] ?? candidate.father_state}` : null,
    candidate.paternal_transmission_probability !== null
      ? `paternal inherited ${pct(candidate.paternal_transmission_probability)}`
      : null,
    candidate.maternal_allele_probability !== null
      ? `maternal inherited ${pct(candidate.maternal_allele_probability)}`
      : null,
    `population AF ${candidate.max_population_af !== null ? candidate.max_population_af.toString() : 'none'}`,
    candidate.impact ? `${candidate.impact} impact` : null,
    candidate.spliceai_max !== null ? `SpliceAI ${candidate.spliceai_max}` : null,
    candidate.clinvar_pathogenic ? 'ClinVar pathogenic' : null,
    candidate.other_cfdna_carriers ? `in ${candidate.other_cfdna_carriers} other cfDNA sample(s)` : null,
    candidate.other_fathers ? `carried by ${candidate.other_fathers} other father(s)` : null,
  ].filter(Boolean);
  const flags = candidate.flags.map((flag) => DIAGNOSTIC_FLAG_LABELS[flag] ?? flag).join(', ');
  const low = candidate.confidence === 'low' ? `; low confidence: ${flags}` : flags ? `; ${flags}` : '';
  return `${candidate.genes.join('/') || '—'} ${candidate.variant_id}: ${parts.join(', ')}${low}`;
};

/**
 * The QC gate as signed: its sentence, then the bound it applied, QA's or provisional, as the
 * NIPT page words it.
 */
export const describeSignedGate = (gate: SnapshotNiptExpectedFetalReads): string =>
  `${gate.message} Bound: ${gate.error_value === null ? 'no error bound set' : `at least ${gate.error_value}`}${
    gate.warn_value !== null ? `, warning below ${gate.warn_value}` : ''
  } (${gate.provisional ? 'provisional: QA had not set it' : 'set by QA'}).`;

/** The pair a recessive gene's status rests on, as signed: " (maternal A, paternal B)". */
export const describeSignedRecessivePair = (gene: SnapshotNiptRecessiveGene): string => {
  const pair = recessivePairText(gene.maternal_variant_id, gene.paternal_variant_id);
  return pair ? ` (${pair})` : '';
};

/**
 * A recessive gene's fetal status as signed, worded as the NIPT page words it:
 * "Affected: affected 92.0%, carrier 7.6%, unaffected 0.4%"; an X-linked gene says so, and of a
 * fetus whose sex is not known that nothing is told.
 */
export const describeSignedRecessiveStatus = (gene: SnapshotNiptRecessiveGene): string => {
  const probabilities = recessiveProbabilitiesText(
    gene.risk,
    gene.carrier_probability,
    gene.unaffected_probability,
    gene.mode,
  );
  return `${RECESSIVE_STATUS_LABELS[gene.status]}${gene.mode === 'autosomal' ? '' : ' (X-linked)'}: ${
    probabilities ?? 'not told, the fetal sex is not known'
  }`;
};

// The recurrence as signed, in the NIPT page's words: the record does not hold how many other
// samples there were.
const describeSignedRecurrence = (recurrence: SnapshotNiptRecurrence): string =>
  recurrenceText({ other_samples: null, ...recurrence });

/** A reported variant's NIPT classification as signed, worded as the NIPT page words it. */
export const describeNiptVariant = (variant: SnapshotNiptVariant): string => {
  const category =
    variant.category !== null
      ? `Category ${variant.category} (${variant.category_label})`
      : `Unclassified (${variant.category_label})`;
  const confidence = variant.confidence !== null ? `, confidence ${variant.confidence.toFixed(2)}` : '';
  const father = variant.father.state
    ? `; father ${FATHER_STATE_LABELS[variant.father.state] ?? variant.father.state}${
        variant.father.vaf !== null ? ` · ${pct(variant.father.vaf)}` : ''
      }${variant.father.depth !== null ? ` · ${variant.father.depth}×` : ''}`
    : '';
  const reads = readsText({
    cf_alt_reads: variant.plasma.alt_reads,
    cf_depth: variant.plasma.depth,
    cf_depth_estimated: variant.plasma.depth_estimated,
  });
  const evidence = niptEvidenceSummary(variant);
  return `${category}${confidence}: maternal ${variant.maternal_state}, fetal ${variant.fetal_inheritance}; VAF ${pct(
    variant.observed_vaf,
  )} (expected ${pct(variant.expected_vaf)}); plasma reads ${reads}${father}${
    evidence ? `. ${evidence}` : ''
  }. Other cfDNA samples: ${describeSignedRecurrence(variant.recurrence)}.`;
};

/** Why a reported variant has no NIPT classification in the record. */
export const NIPT_NOT_CLASSIFIED_REASONS: Record<string, string> = {
  not_in_data: 'it was not in the family’s NIPT data',
  artifact_list: 'it is on the assay’s recurrent-artifact list, which the analysis leaves out',
  no_plasma_call: 'the plasma has no call of it, so the analysis does not classify it',
};

// --- Wording of the reported variants ----------------------------------------------------

/**
 * The compound-het pair review that put a small variant in the report, as the record froze it:
 * "Reported through its compound-het pair review: paired with 1-3001-A-G in GENE_RECESS (phase
 * unknown); the pair is tagged report." Its note is shown apart.
 */
export const describeCompoundHetPair = (pair: SnapshotCompoundHetPair): string => {
  const partners = pair.partner_variant_ids.length ? joinWithAnd(pair.partner_variant_ids) : 'no recorded partner';
  const phase = formatCompoundHetPhaseStatus(pair.phase_status);
  const tags = pair.tags.length ? `tagged ${joinWithAnd(pair.tags)}` : 'not tagged';
  return `Reported through its compound-het pair review: paired with ${partners}${
    pair.gene ? ` in ${pair.gene}` : ''
  } (${phase.charAt(0).toLowerCase()}${phase.slice(1)}); the pair is ${tags}${
    pair.classification ? ` and classified ${pair.classification}` : ''
  }.`;
};

/** A QC verdict in the words the Sample QC page uses. */
export const qcStatusLabel = (status: string | null): string =>
  status ? (QC_STATUS_LABEL[status as QcStatus] ?? status) : 'not recorded';

/** Each ALT's ClinVar value in words, named by its release: "ClinVar 2026-11-22: Likely
 * pathogenic ★★★☆ (reviewed by expert panel)"; null for none. */
export const describeClinvarCoga = (values: ClinvarCogaOut[] | null): string | null => {
  if (!values?.length) return null;
  return values
    .map((value) => {
      const of = values.length > 1 ? ` for ${value.alt}` : '';
      const status = value.status === 'in_release' && value.review_status ? ` (${value.review_status})` : '';
      return `${clinvarReleaseLabel(value.release)}${of}: ${clinvarValueText(value)}${status}`;
    })
    .join('; ');
};

/** What moved in each ALT's ClinVar value: "ClinVar 2026-11-15: Likely pathogenic ★★★☆,
 * reviewed by expert panel → ClinVar 2026-11-22: Pathogenic ★★★☆, reviewed by expert panel";
 * null when no ALT's classification, stars or review status moved. */
export const describeClinvarCogaChange = (
  from: ClinvarCogaOut[] | null | undefined,
  to: ClinvarCogaOut[] | null | undefined,
): string | null => {
  if (!from) return null;
  const now = new Map((to ?? []).map((value) => [value.alt, value]));
  const of = (alt: string) => (from.length > 1 ? ` for ${alt}` : '');
  const said = (entry: ClinvarCogaOut | undefined) =>
    entry
      ? `${clinvarReleaseLabel(entry.release)}${of(entry.alt)}: ${clinvarValueText(entry)}${
          entry.review_status ? `, ${entry.review_status}` : ''
        }`
      : 'n/a';
  const parts = from.flatMap((value) => {
    const current = now.get(value.alt);
    if (
      current &&
      value.classification === current.classification &&
      value.stars === current.stars &&
      value.review_status === current.review_status
    ) {
      return [];
    }
    return [`${said(value)} → ${said(current)}`];
  });
  return parts.length ? parts.join('; ') : null;
};

/**
 * The sentence of a classification's frozen gene missense Z, naming where PP2 read it: "From its
 * gene's profile: gnomAD missense Z 3.52." or "From the VCF's MISSENSE_Z, as its gene's profile
 * held none: …"; null when the record holds none.
 */
const describeFrozenMissenseZ = (evidence: SignedEvidence, list: (values: SignedEvidenceValue[]) => string) => {
  if (!evidence.geneConstraint?.length) return null;
  const values = list(evidence.geneConstraint);
  if (evidence.geneConstraintSource === 'gene_profile') return `From its gene's profile: ${values}.`;
  if (evidence.geneConstraintSource === 'vcf') return `From the VCF's MISSENSE_Z, as its gene's profile held none: ${values}.`;
  if (evidence.geneConstraintSource !== null) return `From ${evidence.geneConstraintSource}: ${values}.`;
  return evidence.geneConstraint.every((entry) => entry.value === null)
    ? "Neither its gene's profile nor the VCF held a gnomAD missense Z."
    : `${values}, from a source the record does not name.`;
};

/**
 * The frozen consequence, frequencies and in-silico scores of a classification and its gene's
 * missense Z, as the signed view writes them: "Read from its primary transcript ENST…:
 * consequence stop_gained, impact HIGH and LoF HC; population frequencies gnomAD AF 3.10e-5, …;
 * in silico scores CADD 24.3, …. From its gene's profile: gnomAD missense Z 3.52." A group
 * the record does not hold is left out; null when it holds none.
 */
export const describeFrozenEvidenceValues = (evidence: SignedEvidence): string | null => {
  const list = (values: SignedEvidenceValue[]) =>
    joinWithAnd(values.map((entry) => `${entry.label} ${entry.value ?? 'not annotated'}`));
  const groups = [
    evidence.consequence.length ? list(evidence.consequence) : null,
    evidence.frequencies.length ? `population frequencies ${list(evidence.frequencies)}` : null,
    evidence.inSilico.length ? `in silico scores ${list(evidence.inSilico)}` : null,
  ].filter((group): group is string => group !== null);
  const sentences = [
    groups.length
      ? `Read from its primary transcript${evidence.transcriptId ? ` ${evidence.transcriptId}` : ''}: ${groups.join('; ')}.`
      : null,
    describeFrozenMissenseZ(evidence, list),
  ].filter((sentence): sentence is string => sentence !== null);
  return sentences.length ? sentences.join(' ') : null;
};

/**
 * What moved in a small-variant classification's frozen values ("consequence stop_gained →
 * stop_gained&splice_region_variant; REVEL 0.412 → 0.951; gnomAD missense Z 2.95 → 3.52");
 * null when none of them moved. A missense Z read from another source names both sources
 * ("gnomAD missense Z 3.52 (gene profile) → 3.52 (VCF)"). The live report and the
 * signed version both describe drift this way.
 */
export const describeSmallVariantEvidenceChange = (
  changed: string[],
  from: ApiSmallVariantEvidence | null,
  to: ApiSmallVariantEvidence | null,
): string | null => {
  const parts: string[] = [];
  if (changed.includes('transcript_id')) {
    parts.push(`primary transcript ${asText(from?.transcript_id) ?? 'n/a'} → ${asText(to?.transcript_id) ?? 'n/a'}`);
  }
  // A missense Z read from another source names each side's source, also when its value stayed.
  const sourceMoved = changed.includes(MISSENSE_Z_SOURCE_KEY);
  const namesSource = (field: EvidenceField) => sourceMoved && GENE_CONSTRAINT_FIELDS.includes(field);
  const written = (field: EvidenceField, value: string | null, evidence: ApiSmallVariantEvidence | null) => {
    const source = namesSource(field) ? missenseZSourceLabel(evidence?.[MISSENSE_Z_SOURCE_KEY]) : null;
    return `${value ?? 'n/a'}${source ? ` (${source})` : ''}`;
  };
  [...CONSEQUENCE_FIELDS, ...FREQUENCY_FIELDS, ...IN_SILICO_FIELDS, ...GENE_CONSTRAINT_FIELDS]
    .filter((field) => changed.includes(field.key) || namesSource(field))
    .forEach((field) => {
      let before = formatEvidenceValue(field, from?.[field.key]);
      let after = formatEvidenceValue(field, to?.[field.key]);
      // Two values that differ past the digits the report writes are written in full.
      if (before !== null && before === after && changed.includes(field.key)) {
        before = String(from?.[field.key]);
        after = String(to?.[field.key]);
      }
      parts.push(`${field.label} ${written(field, before, from)} → ${written(field, after, to)}`);
    });
  return parts.length ? parts.join('; ') : null;
};

/**
 * What moved in a small-variant classification's evidence: its ClinVar in CoGA's release, then
 * its values. The live drift check and the signed record list an entry the same way.
 */
export const describeSmallVariantDrift = (
  item: Pick<SnapshotClassificationDrift, 'clinvar_coga_from' | 'clinvar_coga_to' | 'changed' | 'evidence_from' | 'evidence_to'>,
): string | null => {
  const parts = [
    describeClinvarCogaChange(item.clinvar_coga_from, item.clinvar_coga_to),
    describeSmallVariantEvidenceChange(item.changed, item.evidence_from, item.evidence_to),
  ].filter((part): part is string => part !== null);
  return parts.length ? parts.join('; ') : null;
};

/**
 * A drift list split into the entries the sign-out counts and the `noted` ones: only the review
 * status or the stars of CoGA's same ClinVar classification moved (the owner's decision B5), shown
 * apart from the drift.
 */
export const splitNotedDrift = <T extends { status: string }>(items: T[]): { counted: T[]; noted: T[] } => ({
  counted: items.filter((item) => item.status !== 'noted'),
  noted: items.filter((item) => item.status === 'noted'),
});

/** Why a classification counted as drift, or was noted, when the version was signed. */
export const describeSignedDrift = (item: SnapshotClassificationDrift): string => {
  if (item.status === 'variant_missing') return 'no longer present in the data';
  if (item.status === 'no_snapshot') return 'no frozen evidence (not saved through ACMG classify)';
  if (item.status === 'unknown') return 'its evidence could not be compared';
  return describeSmallVariantDrift(item) ?? 'annotation set changed';
};

/**
 * The inputs an SV/CNV classification's evidence names, as the live drift check
 * (`ApiStructuralEvidence`) and the signed record (`SnapshotStructuralEvidence`) both hold them.
 */
export type StructuralEvidenceFields = Pick<
  ApiStructuralEvidence,
  'source' | 'sv_type' | 'chrom' | 'start' | 'end' | 'gene_symbols' | 'pli' | 'inheritance'
>;

const genesOf = (evidence: StructuralEvidenceFields | null): string =>
  evidence?.gene_symbols?.length ? evidence.gene_symbols.join(', ') : 'none';

const pliOf = (evidence: StructuralEvidenceFields | null): string =>
  typeof evidence?.pli === 'number' ? evidence.pli.toFixed(3) : 'n/a';

const locusOf = (evidence: StructuralEvidenceFields | null): string =>
  evidence && typeof evidence.start === 'number' && typeof evidence.end === 'number'
    ? formatLocus({ chr: String(evidence.chrom ?? ''), start: evidence.start, end: evidence.end })
    : 'n/a';

/**
 * What moved in an SV/CNV classification's evidence, in the words of its inputs ("genes A, B →
 * A; pLI 0.990 → 0.410"); null when none of the named inputs moved. The live report and the
 * signed version both describe drift this way.
 */
export const describeStructuralEvidenceChange = (
  changed: string[],
  from: StructuralEvidenceFields | null,
  to: StructuralEvidenceFields | null,
): string | null => {
  const parts: string[] = [];
  if (changed.includes('gene_symbols')) parts.push(`genes ${genesOf(from)} → ${genesOf(to)}`);
  if (changed.includes('pli')) parts.push(`pLI ${pliOf(from)} → ${pliOf(to)}`);
  if (changed.includes('inheritance')) {
    parts.push(`inheritance ${from?.inheritance || 'n/a'} → ${to?.inheritance || 'n/a'}`);
  }
  if (changed.includes('sv_type')) parts.push(`type ${from?.sv_type || 'n/a'} → ${to?.sv_type || 'n/a'}`);
  if (changed.includes('locus')) parts.push(`locus ${locusOf(from)} → ${locusOf(to)}`);
  if (changed.includes('source')) parts.push(`caller ${from?.source || 'n/a'} → ${to?.source || 'n/a'}`);
  return parts.length ? parts.join('; ') : null;
};

/**
 * What is gone when an SV/CNV classification's variant is missing: the call of the caller its
 * evidence was frozen from ("its needlr call is no longer present"), which another caller may
 * still call under the same id. Unnamed when the frozen evidence names no caller.
 */
export const describeMissingStructuralCall = (evidence: StructuralEvidenceFields | null): string =>
  evidence?.source ? `its ${evidence.source} call is no longer present` : 'no longer present';

/** Why an SV/CNV classification counted as drift when the version was signed. */
export const describeSignedStructuralDrift = (item: SnapshotStructuralClassificationDrift): string => {
  if (item.status === 'variant_missing') return `${describeMissingStructuralCall(item.evidence_from)} in the data`;
  if (item.status === 'no_snapshot') {
    return 'no frozen evidence (no CNV scoring saved)';
  }
  if (item.status === 'unknown') return 'its evidence could not be compared';
  return (
    describeStructuralEvidenceChange(item.changed, item.evidence_from, item.evidence_to) ??
    (item.changed.includes('annotations') ? 'annotation changed' : 'evidence changed')
  );
};

/** A sequencing-QC metric outside its cut-offs: "Mean depth 18.6x (Warning; warning 20x, fail 10x)". */
export const describeBreachedMetric = (metric: SnapshotQcMetric): string => {
  // Written as the members table's QC chip writes them (`lib/qcMetricValue.ts`): the record
  // keeps the value as measured, which read "18.57 x" beside the chip's "18.6x".
  const limits = [
    metric.warn_value !== null ? `warning ${formatQcLimit(metric.unit, metric.warn_value)}` : null,
    metric.error_value !== null ? `fail ${formatQcLimit(metric.unit, metric.error_value)}` : null,
  ].filter((part): part is string => part !== null);
  return `${metric.label} ${formatQcMetricValue(metric)} (${qcStatusLabel(metric.verdict)}${
    limits.length ? `; ${limits.join(', ')}` : ''
  })`;
};

/**
 * A metric as the record froze it: a breached one with its verdict and limits
 * (`describeBreachedMetric`), any other as its value alone ("Allele drop-out (ADO) 17.5%"), so
 * the signed version shows the numbers it was judged on, a value without a cut-off included.
 */
export const describeSignedQcMetric = (metric: SnapshotQcMetric): string =>
  metric.verdict === 'warn' || metric.verdict === 'fail'
    ? describeBreachedMetric(metric)
    : `${metric.label} ${formatQcMetricValue(metric)}`;

// --- Wording of the PGT embryo results ---------------------------------------------

/** A homolog as the haplotype track's legend names it: P1/P2 the father's, M1/M2 the mother's. */
export const homologLabel = (haplotype: { origin: 'paternal' | 'maternal'; homolog: string }): string => {
  const side = haplotype.origin === 'paternal' ? 'P' : 'M';
  return /^[0-9]+$/.test(haplotype.homolog) ? `${side}${Number(haplotype.homolog) + 1}` : `${side}?`;
};

const DISEASE_KIND_WORDS: Record<string, string> = {
  dominant: 'dominant',
  'recessive-paternal': 'recessive, the father’s side',
  'recessive-maternal': 'recessive, the mother’s side',
  'x-linked': 'X-linked',
};

/** The disease haplotype(s) the calls were made against: "P2 (dominant)"; null: none resolved. */
export const describeDiseaseHaplotypes = (analysis: PgtAnalysisOut): string | null =>
  analysis.disease_haplotype_resolved && analysis.disease_haplotypes.length
    ? joinWithAnd(
        analysis.disease_haplotypes.map(
          (haplotype) => `${homologLabel(haplotype)} (${DISEASE_KIND_WORDS[haplotype.kind] ?? haplotype.kind})`,
        ),
      )
    : null;

/**
 * The warning of the parents' phase corrections near the ROI, as the record froze them, each in
 * the haplotype track's words (`describePhaseCorrection`). Null: none frozen.
 */
export const describeSignedPhaseCorrections = (analysis: PgtAnalysisOut): string | null =>
  analysis.phase_corrections.length
    ? `⚠ ${analysis.phase_corrections
        .map(describePhaseCorrection)
        .join(
          ' ',
        )} This is inside or close to the ROI: where the phase switched is known only to within the children’s switches, so each call across the locus is less certain, and an embryo’s own crossover there may not show.`
    : null;

/** The model the calls used: "AD", or "not recorded; CoGA assumed AR". */
export const describePgtInheritance = (analysis: PgtAnalysisOut): string =>
  analysis.inheritance_model.recorded ?? `not recorded; CoGA assumed ${analysis.inheritance_model.applied}`;

/** The homologs an embryo carries at the ROI, block by block: "P2 and M1 (29,000,000–32,000,000)". */
export const describeInherited = (inherited: PgtInheritedHaplotypeOut[]): string | null => {
  if (!inherited.length) return null;
  const blocks = new Map<string, { start: number; end: number; labels: string[] }>();
  inherited.forEach((homolog) => {
    const key = `${homolog.start}-${homolog.end}`;
    const block = blocks.get(key) ?? { start: homolog.start, end: homolog.end, labels: [] };
    block.labels.push(homologLabel(homolog));
    blocks.set(key, block);
  });
  return Array.from(blocks.values())
    .map((block) => `${joinWithAnd(block.labels)} (${block.start.toLocaleString()}–${block.end.toLocaleString()})`)
    .join('; ');
};

/** Why an embryo's call is uninformative, in the words of the family page's warning. */
export const describeNoCall = (embryo: PgtEmbryoOut, analysis: PgtAnalysisOut): string | null => {
  if (embryo.call !== 'uninformative') return null;
  if (analysis.inputs.blocks_outdated) return BLOCKS_OUTDATED_WARNING;
  if (embryo.mixed_homologs.length) {
    return mixedHomologsWarning(
      embryo.mixed_homologs.map((side) => ({
        side,
        discordance: embryo.qc ? (side === 'paternal' ? embryo.qc.paternal_discordance : embryo.qc.maternal_discordance) : null,
        markers: embryo.qc ? (side === 'paternal' ? embryo.qc.paternal_markers : embryo.qc.maternal_markers) : null,
      })),
      analysis.rules.qc_thresholds.max_marker_discordance,
    );
  }
  if (embryo.sex_dependent) {
    return sexUnknownWarning({ ifMale: embryo.sex_dependent.if_male, ifFemale: embryo.sex_dependent.if_female });
  }
  if (embryo.roi_not_covered) {
    return 'This embryo’s haplotype does not cover the ROI on the parental side the call needs (missing data), so no call can be made.';
  }
  return analysis.disease_haplotype_resolved
    ? 'No call could be made against the disease haplotypes resolved at the ROI.'
    : 'No disease haplotype could be resolved at the ROI (uninformative markers).';
};

/** A parent's markers, with those left and right of the ROI. */
const describeSideMarkers = (total: number, left: number, right: number, side: string): string =>
  `${total.toLocaleString()} ${side} (${left.toLocaleString()} left, ${right.toLocaleString()} right of the ROI)`;

/**
 * An embryo's phasing QC at the ROI: "40 informative sites, Mendelian error rate 2.5% (1 of 40);
 * informative markers 22 paternal (10 left, 12 right of the ROI), …".
 */
export const describeEmbryoQc = (qc: PgtEmbryoQcOut): string => {
  const sites = qc.informative_sites;
  return `${sites.toLocaleString()} informative site${sites === 1 ? '' : 's'}, Mendelian error rate ${(
    qc.mendel_rate * 100
  ).toFixed(1)}% (${qc.mendel_errors.toLocaleString()} of ${sites.toLocaleString()}); informative markers ${describeSideMarkers(
    qc.paternal_markers,
    qc.paternal_markers_left,
    qc.paternal_markers_right,
    'paternal',
  )}, ${describeSideMarkers(qc.maternal_markers, qc.maternal_markers_left, qc.maternal_markers_right, 'maternal')}; markers off one homolog ${formatQcRate(
    qc.paternal_discordance,
  )} paternal, ${formatQcRate(qc.maternal_discordance)} maternal`;
};

/**
 * The thresholds the record's embryo QC was checked against: "at least 50 informative sites, a
 * Mendelian error rate of at most 2% and at least 6 markers on each flank of the ROI, on each
 * parental side the call reads".
 */
export const describeQcThresholds = (thresholds: PgtQcThresholdsOut): string =>
  joinWithAnd([
    `at least ${thresholds.min_informative_sites.toLocaleString()} informative sites`,
    `a Mendelian error rate of at most ${formatQcRate(thresholds.max_mendel_rate)}`,
    `at least ${thresholds.min_markers_per_flank.toLocaleString()} markers on each flank of the ROI, on each parental side the call reads`,
  ]);

/**
 * The one QC measure that decides a call rather than warning beside it, as the record froze it:
 * "An embryo whose markers at the ROI, on a parental side the call reads, were more than 10% off
 * one homolog (or two either side of one crossover), over at least 20 of them, was not called:
 * it may carry both of that parent's homologs."
 */
export const describeMixedHomologsRule = (thresholds: PgtQcThresholdsOut): string =>
  `An embryo whose markers at the ROI, on a parental side the call reads, were more than ${formatQcRate(
    thresholds.max_marker_discordance,
  )} off one homolog (or two either side of one crossover), over at least ${thresholds.min_discordance_markers.toLocaleString()} of them, was not called: it may carry both of that parent's homologs, as in a trisomy, which its haplotype blocks cannot show.`;

/**
 * An embryo's QC verdict as signed: that its phasing QC at the ROI met the thresholds, did not
 * (each measure, its value and the threshold), or was not counted, so the call was not checked.
 */
export const describeSignedQcVerdict = (verdict: PgtEmbryoQcVerdictOut): string => {
  if (verdict.status === 'pass') return `The phasing QC at the ROI met its thresholds (${describeQcSides(verdict.sides)}).`;
  if (verdict.status === 'not_counted') return '⚠ The call was not checked against the QC thresholds.';
  const findings = verdict.findings.length ? `: ${describeQcFindings(verdict)}` : '';
  return `⚠ The phasing QC at the ROI did not meet its thresholds (${describeQcSides(verdict.sides)})${findings}.`;
};

/** An embryo's call as signed: its badge's words, or that it was not assessed. */
export const describeEmbryoCall = (embryo: PgtEmbryoOut): string =>
  embryo.call ? segregationStateLabel(embryo.call) : 'Not assessed';

/** What the calls were read from: the haplotype files, the blocks read and their digest. */
export const describePgtInputs = (analysis: PgtAnalysisOut): string => {
  const files = new Map<string, string[]>();
  analysis.inputs.haplotype_sources.forEach((source) => {
    const name = `${source.filename}${source.loaded_at ? `, loaded ${formatReportTime(source.loaded_at)}` : ''}`;
    files.set(name, [...(files.get(name) ?? []), source.sample]);
  });
  const read = files.size
    ? `the haplotype blocks of ${Array.from(files.entries())
        .map(([name, samples]) => `${name} (${joinWithAnd(samples)})`)
        .join('; ')}`
    : 'no recorded haplotype file';
  const blocks = `${analysis.inputs.blocks_read.toLocaleString()} block${analysis.inputs.blocks_read === 1 ? '' : 's'} read${
    analysis.inputs.blocks_digest ? `, digest ${analysis.inputs.blocks_digest.slice(0, 12)}` : ''
  }`;
  return `${read}; ${blocks}`;
};

/** The members' statuses the disease haplotype was inferred from: "FATHER (father, affected)". */
export const describePgtMembers = (members: PgtMemberOut[]): string | null =>
  members.length
    ? members
        .map((member) => {
          const status = [
            member.role,
            member.affected ? 'affected' : null,
            member.carrier_status === 'carrier'
              ? `${member.carrier_type ? `${member.carrier_type} ` : ''}carrier`
              : member.carrier_status === 'not_carrier'
                ? 'not a carrier'
                : null,
          ].filter((part): part is string => Boolean(part));
          return `${member.sample}${status.length ? ` (${status.join(', ')})` : ''}`;
        })
        .join(', ')
    : null;

// --- A live report beside the latest signed version -------------------------------

/**
 * How a live report (the family report's, or the NIPT report's) relates to the family's
 * latest signed version. It is never the signed report, whatever the state: only the signed
 * version, rendered from its record, is.
 */
export type LiveReportSignedState =
  | 'loading'
  | 'none'
  | 'checking'
  | 'matches'
  | 'changed'
  | 'unverified'
  | 'unknown';

export const liveReportSignedState = ({
  signoutsFailed,
  signoutsPending,
  latestVersion,
  checkFailed,
  check,
}: {
  signoutsFailed: boolean;
  signoutsPending: boolean;
  latestVersion: number | null;
  checkFailed: boolean;
  check: { version?: number | null; matches?: boolean | null } | undefined;
}): LiveReportSignedState =>
  // A sign-out record that could not be loaded leaves it unknown whether the case is
  // signed: the page is then neither a draft nor the signed report. Still loading,
  // it is not known either: not yet a draft.
  signoutsFailed
    ? 'unknown'
    : signoutsPending
      ? 'loading'
      : latestVersion === null
        ? 'none'
        : checkFailed
          ? 'unverified'
          : !check
            ? 'checking'
            : check.version !== latestVersion || typeof check.matches !== 'boolean'
              ? 'unverified'
              : check.matches
                ? 'matches'
                : 'changed';

/**
 * The notice that heads every printout of a live report: even content that matches the
 * latest signed version is drawn from current data, which the signed record does not all hold.
 */
export const liveReportSignedNotice = (state: LiveReportSignedState, latestVersion: number | null): string =>
  state === 'unknown'
    ? 'The sign-out record could not be loaded — do not use as the signed report.'
    : state === 'loading'
      ? 'The sign-out record is still loading — do not use as the signed report.'
      : state === 'none'
        ? 'Draft — this report has not been signed.'
        : state === 'changed'
          ? `Not the signed report — the content differs from signed version ${latestVersion}.`
          : state === 'matches'
            ? `Not the signed report — this is the live report. Print signed version ${latestVersion} from its record.`
            : `Not verified against signed version ${latestVersion} — do not use as the signed report.`;

// --- The report page's views ------------------------------------------------

/** A `?version=` value that names a signed version (a positive whole number), else null. */
export const parseSignedVersionParam = (value: string | null): number | null =>
  value !== null && /^[1-9][0-9]*$/.test(value.trim()) ? Number(value.trim()) : null;

/**
 * The report page's search string for a view, keeping the other parameters (the project):
 * a signed version (`?version=N`) or the live report (`?view=live`).
 */
export const reportViewSearch = (search: string, view: { version: number } | 'live'): string => {
  const params = new URLSearchParams(search);
  params.delete('version');
  params.delete('view');
  if (view === 'live') params.set('view', 'live');
  else params.set('version', String(view.version));
  return `?${params.toString()}`;
};
