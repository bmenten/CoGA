// A signed report version as its frozen snapshot records it, for the report page to render
// that version from the record alone (REQ-TRACE-007, TF-06 H9).
//
// The snapshot is `ReportSnapshot` (backend/app/schemas/signed_record.py): the sign-out
// validates it before it freezes and hashes the record, and the detail endpoint serves it as
// stored, so it is read here through the generated type. What this adds is the signed view's
// reading of it: a section's state, a check's label, a sorted list. Nothing here reads live data.
// A section a record does not hold is `null`, never an empty value, so the page says it is not in
// the record instead of showing "none".
//
// The signed view's words for what the record holds are in modules of their own: the
// `signed…Wording.ts` beside this one, `signedReportedVariants.ts`, `signedVariantDescriptions.ts`
// and `signedSmallVariantEvidence.ts`.

import {
  importIncompleteMarks,
  importUnfinishedMarks,
  type FamilyImportIncomplete,
  type FamilyImportUnfinished,
} from '../../components/ImportIncompleteBanner';
import type { ApiRepeatInheritanceReading, QcStatus } from '../../lib/apiTypes';
import type { FamilyPurpose } from '../../lib/familyPurpose';
import type {
  CoupleScreenOut,
  FamilyHomozygosityOut,
  PgtAnalysisOut,
  PregnancyOut,
  ReportSnapshot,
  SnapshotAmendment,
  SnapshotClinicalCnvRelease,
  SnapshotClinicalQuestion,
  SnapshotClinvarRelease,
  SnapshotCnipt,
  SnapshotCoverageTracks,
  SnapshotDrift,
  SnapshotFindingDrift,
  SnapshotGeneCoverage,
  SnapshotMitochondrial,
  SnapshotFindingReviewDrift,
  SnapshotGenePanels,
  SnapshotGeneReference,
  SnapshotKnownPathogenic,
  SnapshotMarkedSearches,
  SnapshotMembers,
  SnapshotModule,
  SnapshotNipt,
  SnapshotOutcome,
  SnapshotPackageIntake,
  SnapshotPackageSourceChange,
  SnapshotParaphase,
  SnapshotParaphaseEvidenceGene,
  SnapshotParaphaseReview,
  SnapshotQcMetric,
  SnapshotRepeatExpansions,
  SnapshotRepeatLocus,
  SnapshotRepeatReview,
  SnapshotRequestedPanels,
  SnapshotSampleQc,
  SnapshotSecondHits,
  SnapshotSequencingQc,
  SnapshotStructuralDrift,
  SnapshotUnreportedPathogenic,
  SnapshotUnreviewedFinding,
  SnapshotVariantDescriptions,
  Unavailable,
} from '../../lib/apiSchema.generated';
import { repeatParentRemarks, type RepeatParentRemark } from '../../lib/repeatParents';
import { formatCorrectedCounts } from '../../lib/repeatStatus';
import { describeAlleleReading } from './signedParaphaseWording';
import { relatednessMessage } from './signedQcWording';
import {
  signedSmallVariant,
  signedStructuralVariant,
  type SignedSmallVariant,
  type SignedStructuralVariant,
} from './signedReportedVariants';

// --- The sections of the record ---------------------------------------------------------

/**
 * A section of what the analysis looked at (`signed_record_sections.py`): `unavailable` when it
 * could not be read at sign-out (the reason frozen in its place), else `recorded`. Adding a
 * section: read it with `recordSection` and render it with `RecordSectionBlock`
 * (SignedFamilyReport.tsx).
 */
export type SignedRecordSection<T> = { state: 'unavailable'; reason: string } | { state: 'recorded'; value: T };

/**
 * A section of one or two applications (the carrier couple, the PGT embryo calls, the NIPT results, the
 * check for ClinVar pathogenic variants of a rare-disease analysis, the gene panels requested for it or
 * for a carrier screen): `absent` from the record of a family of any other application, which holds it
 * as null.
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

/** A member's call at a reviewed finding as the review froze it, with CoGA's status. */
export interface SignedFindingCall {
  sample: string;
  /** The repeat counts ("17 / 42") or the key copy number ("SMN1 CN 1"). */
  call: string | null;
  status: string | null;
  /** What a repeat call's pathogenic alleles say at the locus's inheritance; null for a Paraphase call. */
  inheritanceReading: ApiRepeatInheritanceReading | null;
  /** What is said of a repeat call's alleles and the parents; none for a Paraphase call. */
  parentRemarks: RepeatParentRemark[];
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

/** The repeat and Paraphase reviews of a record, and the findings whose review was not finished, as the sign-out listed them (REQ-TRACE-016). */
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
    inheritanceReading: call.inheritance_reading,
    parentRemarks: repeatParentRemarks(call),
  }));

const paraphaseCalls = (region: SnapshotParaphaseEvidenceGene): SignedFindingCall[] =>
  region.samples.map((sample) => {
    // A region read by its alleles (RCCX) froze them too: they are the call as much as the copy number.
    const parts = [
      sample.copy_number.length ? `${sample.copy_number[0].label} ${sample.copy_number[0].value ?? 'no call'}` : null,
      sample.allele_reading ? describeAlleleReading(sample.allele_reading) : null,
    ].filter((part): part is string => part !== null);
    return {
      sample: sample.sample,
      call: parts.length ? parts.join(' · ') : null,
      status: sample.status,
      inheritanceReading: null,
      parentRemarks: [],
    };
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

// --- The checks at sign-out ------------------------------------------------------------

/** An override of a sign-out gate, as frozen. */
export interface SignedAcknowledgement {
  acknowledged: boolean;
  reason: string | null;
}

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
  /** Each sample's contamination estimate, which no check judges, as the page worded it. */
  contamination: { sampleId: string; message: string }[];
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
  contamination: qc.contamination.map(({ sample_id: sampleId, message }) => ({ sampleId, message })),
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
  /** The format it is written in, whose JSON Schema CoGA publishes: `coga-signed-record/1`. */
  format: ReportSnapshot['record_format'];
  /** What the signer concluded; null for a PGT and a conventional NIPT, whose signer is not asked. */
  outcome: SnapshotOutcome | null;
  /** The signed version of its analysis it amends, and why; null for the analysis's first. */
  amendment: SnapshotAmendment | null;
  familyId: string;
  /** What the family was in CoGA for when it was signed. */
  purpose: FamilyPurpose;
  /**
   * The analysis the record closes (`analysis_type`): each analysis of a family that holds
   * several is signed out on its own; null for a family that held none.
   */
  analysisType: string | null;
  /** The laboratory's request that analysis answers; null: CoGA held none when it was signed. */
  requestId: string | null;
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
  /** The reported variants that are a second hit of one another, one of them an SV. */
  secondHits: SignedRecordSection<SnapshotSecondHits>;
  /** The class 4 and 5 variants without the Report tag. */
  unreportedPathogenic: SignedRecordSection<SnapshotUnreportedPathogenic>;
  markedSearches: SignedRecordSection<SnapshotMarkedSearches>;
  /** The gene panels requested for the analysis; `absent` from the record of a NIPT and a PGT. */
  requestedPanels: SignedApplicationSection<SnapshotRequestedPanels>;
  /** The check for ClinVar pathogenic variants; `absent` from the record of a carrier screen, a NIPT and
   * a PGT. */
  knownPathogenic: SignedApplicationSection<SnapshotKnownPathogenic>;
  genePanels: SignedRecordSection<SnapshotGenePanels>;
  referenceData: SignedReferenceData;
  /**
   * The repeat calls and the Paraphase results: every record holds both, those of an analysis
   * whose calls are another analysis's without a call (signout_scope.py).
   */
  repeatExpansions: SignedRecordSection<SnapshotRepeatExpansions>;
  paraphase: SignedRecordSection<SnapshotParaphase>;
  mitochondrial: SignedRecordSection<SnapshotMitochondrial>;
  /** Each member's long homozygous stretches and each child's regions of one parent's alleles. */
  homozygosity: SignedRecordSection<FamilyHomozygosityOut>;
  /** What each coverage track of the family's samples held. */
  coverageTracks: SignedRecordSection<SnapshotCoverageTracks>;
  /** How deep each member was read over the genes of the panels the analysis applied. */
  geneCoverage: SignedRecordSection<SnapshotGeneCoverage>;
  /** The members whose samples the analysis read, each with its tissue. */
  members: SignedRecordSection<SnapshotMembers>;
  /** The HPO terms of those members, and the family's indications. */
  clinicalQuestion: SignedRecordSection<SnapshotClinicalQuestion>;
  /** The delivered package and its corrections at intake. */
  packageIntake: SignedRecordSection<SnapshotPackageIntake>;
  /** What the partners of a carrier screen carry together; `absent` from a record of any other family. */
  carrierCouple: SignedApplicationSection<CoupleScreenOut>;
  /** What is stated of a NIPT's pregnancy, and whether it lies within the validated population;
   * `absent` from the record of any other analysis. */
  pregnancy: SignedApplicationSection<PregnancyOut>;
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
  format: snapshot.record_format,
  outcome: snapshot.outcome,
  amendment: snapshot.amendment,
  familyId: snapshot.family_id,
  purpose: snapshot.family_purpose,
  analysisType: snapshot.analysis_type,
  requestId: snapshot.request_id,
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
  reportedVariants: snapshot.reported_variants.map(signedSmallVariant),
  reportedStructuralVariants: snapshot.reported_structural_variants.map(signedStructuralVariant),
  variantDescriptions: recordSection(snapshot.variant_descriptions),
  secondHits: recordSection(snapshot.second_hits),
  unreportedPathogenic: recordSection(snapshot.unreported_pathogenic),
  markedSearches: recordSection(snapshot.marked_searches),
  requestedPanels: applicationSection(snapshot.requested_panels),
  knownPathogenic: applicationSection(snapshot.known_pathogenic),
  genePanels: recordSection(snapshot.gene_panels),
  referenceData: {
    geneReference: recordSection(snapshot.reference_data.gene_reference),
    clinicalCnvs: loadedOrNone(snapshot.reference_data.clinical_cnvs),
    clinvarCoga: loadedOrNone(snapshot.reference_data.clinvar_coga),
  },
  repeatExpansions: recordSection(snapshot.repeat_expansions),
  paraphase: recordSection(snapshot.paraphase),
  mitochondrial: recordSection(snapshot.mitochondrial),
  homozygosity: recordSection(snapshot.homozygosity),
  coverageTracks: recordSection(snapshot.coverage_tracks),
  geneCoverage: recordSection(snapshot.gene_coverage),
  members: recordSection(snapshot.members),
  clinicalQuestion: recordSection(snapshot.clinical_question),
  packageIntake: recordSection(snapshot.package_intake),
  carrierCouple: applicationSection(snapshot.carrier_couple),
  pregnancy: applicationSection(snapshot.pregnancy),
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
