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
import type { QcStatus } from '../../lib/apiTypes';
import type { FamilyPurpose } from '../../lib/familyPurpose';
import type {
  AcmgClassificationPayload,
  PgtAnalysisOut,
  ReportSignoutCheckOut,
  ReportSnapshot,
  SnapshotAppliedGenePanel,
  SnapshotClinicalCnvRelease,
  SnapshotClinvarRelease,
  SnapshotCnipt,
  SnapshotCompoundHetPair,
  SnapshotCoverageTrack,
  SnapshotCoverageTracks,
  SnapshotDrift,
  SnapshotFindingDrift,
  SnapshotGeneCoverage,
  SnapshotFindingReviewDrift,
  SnapshotGenePanels,
  SnapshotGeneReference,
  SnapshotMembers,
  SnapshotModule,
  SnapshotNipt,
  SnapshotPackageIntake,
  SnapshotPackageSourceChange,
  SnapshotParaphase,
  SnapshotParaphaseAlleleReading,
  SnapshotParaphaseCatalogue,
  SnapshotParaphaseEvidenceGene,
  SnapshotParaphaseReview,
  SnapshotQcMetric,
  SnapshotRepeatCatalogue,
  SnapshotRepeatExpansions,
  SnapshotRepeatLocus,
  SnapshotRepeatReview,
  SnapshotReportedStructuralVariant,
  SnapshotReportedVariant,
  SnapshotSampleQc,
  SnapshotSequencingQc,
  SnapshotStructuralDrift,
  SnapshotStructuralEvidenceSnapshot,
  SnapshotUnreviewedFinding,
  SnapshotVariantDescriptions,
  Unavailable,
} from '../../lib/apiSchema.generated';
import { coverageSourceLabel } from '../../lib/coverageSources';
import { formatCount, formatUtcMinute, joinWithAnd } from '../../lib/format';
import { isRecord } from '../../lib/isRecord';
import { formatCorrectedCounts } from '../../lib/repeatStatus';
import { scoreBesideClass } from './reportNarrative';
import {
  asText,
  CONSEQUENCE_FIELDS,
  evidenceValues,
  FREQUENCY_FIELDS,
  GENE_CONSTRAINT_FIELDS,
  IN_SILICO_FIELDS,
  missenseZSource,
  type SignedEvidence,
} from './signedSmallVariantEvidence';
import { sourceBase } from '../../lib/pregnancySources';
import { relatednessMessage } from './signedQcWording';
import { formatCompoundHetPhaseStatus } from './smallVariantResultUtils';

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
 * or the Report tag, with the calls it rests on and whether they still were the family's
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
   * (`signout_reviews.reported_variants`). Null when its own review's report tag does.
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
  /** Frozen structural-variant evidence at CNV classification, or null when not saved via CNV classify. */
  evidenceSnapshot: SnapshotStructuralEvidenceSnapshot | null;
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
    evidenceSnapshot: entry.evidence_snapshot,
  };
};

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
      message: relatednessMessage(check),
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
  /** What the family was in CoGA for when it was signed. */
  purpose: FamilyPurpose;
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
  /** The repeat and Paraphase reviews' evidence drift, as frozen at sign-out. */
  findingReviewDrift: SnapshotFindingReviewDrift;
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
  /** How deep each member was read over the genes of the panels the analysis applied. */
  geneCoverage: SignedRecordSection<SnapshotGeneCoverage>;
  /** The members whose samples the analysis read, each with its tissue. */
  members: SignedRecordSection<SnapshotMembers>;
  /** The delivered package and its corrections at intake. */
  packageIntake: SignedRecordSection<SnapshotPackageIntake>;
  /** A PGT family's embryo calls at each indication; `absent` from a record of any other family. */
  pgtAnalysis: SignedApplicationSection<PgtAnalysisOut>;
  /** The signer confirmed the indications the PGT embryo calls were made for as exactly those of
   * the request; false in a record without them. */
  indicationsConfirmed: boolean;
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
  purpose: snapshot.family_purpose,
  analysisType: snapshot.analysis_type,
  assembly: snapshot.assembly,
  modules: snapshot.modules,
  drift: snapshot.drift,
  structuralDrift: snapshot.structural_drift,
  findingReviewDrift: snapshot.finding_review_drift,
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
  geneCoverage: recordSection(snapshot.gene_coverage),
  members: recordSection(snapshot.members),
  packageIntake: recordSection(snapshot.package_intake),
  pgtAnalysis: applicationSection(snapshot.pgt_analysis),
  indicationsConfirmed: snapshot.indications_confirmed,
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
  family_purpose: 'purpose of the family',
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
  members: 'members the analysis read',
  variant_descriptions: 'variant descriptions',
  gene_panels: 'gene panels applied',
  reference_data: 'reference-data releases',
  repeat_expansions: 'repeat expansions',
  paraphase: 'Paraphase results',
  coverage_tracks: 'coverage tracks',
  gene_coverage: 'gene coverage',
  package_intake: 'delivered package and its corrections',
  pgt_analysis: 'PGT embryo results',
  nipt: 'NIPT results',
  cnipt: 'conventional NIPT results',
  repeat_expansion_reviews: 'repeat locus reviews',
  paraphase_reviews: 'Paraphase region reviews',
  finding_review_drift: 'repeat and Paraphase review drift',
  unreviewed_findings: 'repeat and Paraphase calls without a review',
};

/** The sections the sign-out check names as changed: "reported small variants and …", with the
 * indications whose PGT embryo results changed: "PGT embryo results (at indication 2)". */
export const describeReportSections = (
  check: Pick<ReportSignoutCheckOut, 'changed_sections' | 'changed_indications'> | undefined,
): string =>
  joinWithAnd(
    (check?.changed_sections ?? []).map((section) => {
      const label = REPORT_SECTION_LABELS[section] ?? section;
      const indications = section === 'pgt_analysis' ? (check?.changed_indications ?? []) : [];
      return indications.length
        ? `${label} (at indication${indications.length === 1 ? '' : 's'} ${joinWithAnd(indications.map(String))})`
        : label;
    }),
  );

// --- Wording of what the analysis looked at --------------------------------------------
// (The reported variants' descriptions are worded in `signedVariantDescriptions.ts`, their frozen
// evidence in `signedSmallVariantEvidence.ts` and what moved in it in `signedDriftWording.ts`; the
// QC in `signedQcWording.ts`, the repeat calls in `signedRepeatWording.ts`, a NIPT family's NIPT
// results in `signedNiptWording.ts` and the PGT embryo results in `signedPgtWording.ts`.)

/** A panel version the analysis applied, and the release it was read from. */
export const describeGenePanel = (panel: SnapshotAppliedGenePanel): string => {
  const head = `${panel.name ?? panel.panel_id}, version ${panel.version}, ${panel.gene_count} gene${
    panel.gene_count === 1 ? '' : 's'
  }`;
  let source = '';
  if (panel.source === 'panelapp') {
    source = `; PanelApp panel ${panel.external_id ?? '?'}, version ${panel.external_version ?? 'not stated'}${
      panel.confidence_levels?.length ? ` (confidence levels ${panel.confidence_levels.join(', ')})` : ''
    }${panel.source_updated_at ? `, imported ${formatUtcMinute(panel.source_updated_at)}` : ''}`;
  } else if (panel.external_version) {
    source = `; ${panel.source ?? 'source'} release ${panel.external_version}`;
  }
  const first = panel.first_applied_at
    ? `; first applied ${formatUtcMinute(panel.first_applied_at)}${panel.first_applied_by ? ` by ${panel.first_applied_by}` : ''}`
    : '';
  return `${head}${source}${first}`;
};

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
        knowledgebase.loaded_at ? `, loaded ${formatUtcMinute(knowledgebase.loaded_at)}` : ''
      } (release ${knowledgebase.release ?? 'not stated'}${
        knowledgebase.release_date ? `, ${knowledgebase.release_date}` : ''
      })`
    : 'none loaded';

/** The ClinVar release CoGA loaded, as the record names it. */
export const describeClinvarRelease = (release: SnapshotClinvarRelease | null): string =>
  release
    ? `${release.source_version ?? release.release}${
        release.loaded_at ? `, loaded ${formatUtcMinute(release.loaded_at)}` : ''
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
        file.loaded_at ? `loaded ${formatUtcMinute(file.loaded_at)}` : null,
      ]
        .filter((part): part is string => Boolean(part))
        .join(', '),
    )
    .join('; ') || 'no file recorded';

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
