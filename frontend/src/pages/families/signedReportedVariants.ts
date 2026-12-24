// The reported variants of a signed record with their reviews, as frozen: the class each review
// showed and the condition it is for, the criteria it rests on and what each rests on, the
// evidence, the tags and the note. Read by `parseSignedReport` (signedReportRecord.ts).

import type {
  ClassifiedFor,
  CnvAcmgCriterion,
  SnapshotCompoundHetPair,
  SnapshotReportedStructuralVariant,
  SnapshotReportedVariant,
  SnapshotStructuralEvidenceSnapshot,
} from '../../lib/apiSchema.generated';
import { cnvCriterionMap } from '../../lib/cnvAcmg';
import { joinWithAnd } from '../../lib/format';
import { collectReportCriteria, scoreBesideClass, type ReportCriterion } from './reportNarrative';
import {
  CONSEQUENCE_FIELDS,
  evidenceValues,
  FREQUENCY_FIELDS,
  GENE_CONSTRAINT_FIELDS,
  IN_SILICO_FIELDS,
  missenseZSource,
  type SignedEvidence,
} from './signedSmallVariantEvidence';
import { formatCompoundHetPhaseStatus } from './smallVariantResultUtils';

export interface SignedSmallVariant {
  variantId: string;
  /**
   * The class its review showed, frozen at sign-out (`class_shown`) by the family page's
   * rule; null: *Not classified*.
   */
  classification: string | null;
  /** The condition the class was given for, as frozen; null: none was named. */
  classifiedFor: ClassifiedFor | null;
  /** Who gave the review its class, scoring and condition, and when; null: it held neither class nor scoring. */
  classifiedBy: string | null;
  classifiedAt: string | null;
  /**
   * Its ACMG classification when that is another class than the class shown: shown beside it as
   * the ACMG score. Null otherwise.
   */
  score: string | null;
  pointTotal: number | null;
  /** The accepted criteria, the ones the classification rests on, named from the catalogue. */
  criteria: ReportCriterion[];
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
  /** The PubMed numbers the analyst rested it on. */
  pmids: string[];
}

export interface SignedStructuralVariant {
  variantId: string;
  /**
   * The class its review showed, frozen at sign-out (`class_shown`) as the SV page shows
   * it; null: *Not classified*.
   */
  classification: string | null;
  /** The condition the class was given for, as frozen; null: none was named. */
  classifiedFor: ClassifiedFor | null;
  /** Who gave the review its class, scoring and condition, and when; null: it held neither class nor scoring. */
  classifiedBy: string | null;
  classifiedAt: string | null;
  /**
   * The CNV scoring's class when that is another class than the class shown: shown beside it as
   * the CNV score, never as the class. Null otherwise.
   */
  score: string | null;
  pointTotal: number | null;
  /** The criteria the class rests on, and those CoGA suggested and the analyst did not apply. */
  criteria: SignedCnvCriterion[];
  notApplied: SignedCnvCriterion[];
  tags: string[];
  note: string | null;
  /** Frozen structural-variant evidence at CNV classification, or null when not saved via CNV classify. */
  evidenceSnapshot: SnapshotStructuralEvidenceSnapshot | null;
}

export const signedSmallVariant = (entry: SnapshotReportedVariant): SignedSmallVariant => {
  const evidence = entry.evidence_snapshot;
  return {
    variantId: entry.variant_id,
    // The class its review showed, frozen at sign-out by the family page's rule, with
    // the ACMG classification beside it as the score when that is another class.
    classification: entry.class_shown,
    classifiedFor: entry.classified_for,
    classifiedBy: entry.classified_by,
    classifiedAt: entry.classified_at,
    score: scoreBesideClass(entry.class_shown, entry.acmg?.classification),
    pointTotal: entry.acmg?.point_total ?? null,
    criteria: collectReportCriteria(entry.acmg),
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

export const signedStructuralVariant = (entry: SnapshotReportedStructuralVariant): SignedStructuralVariant => {
  const definitions = cnvCriterionMap(entry.cnv_acmg?.kind === 'gain' ? 'gain' : 'loss');
  const criteriaThat = (belong: (criterion: CnvAcmgCriterion) => boolean): SignedCnvCriterion[] =>
    (entry.cnv_acmg?.criteria ?? []).filter(belong).map((criterion) => ({
      code: criterion.code,
      name: definitions[criterion.code]?.name ?? criterion.code,
      points: criterion.points ?? null,
      evidence: criterion.evidence ?? null,
      pmids: criterion.pmids ?? [],
    }));
  return {
    variantId: entry.variant_id,
    // The class its review showed, frozen at sign-out as the SV page shows it, with the
    // CNV scoring beside it as the score, never as the class.
    classification: entry.class_shown,
    classifiedFor: entry.classified_for,
    classifiedBy: entry.classified_by,
    classifiedAt: entry.classified_at,
    score: scoreBesideClass(entry.class_shown, entry.cnv_acmg?.classification),
    pointTotal: entry.cnv_point_total,
    criteria: criteriaThat(({ accepted }) => accepted === true),
    notApplied: criteriaThat(({ accepted, auto_suggested: suggested }) => !accepted && suggested === true),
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
