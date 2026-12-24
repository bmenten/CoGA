// The small-variant list's types: a variant, its review and page as the API serves them, the
// family and its members, and the filter state the form edits.

import type { AcmgMitoContext } from '../../lib/acmg';
import type {
  ClassifiedFor,
  CompoundHetPairOut,
  CompoundHetSvOut,
  GenotypeOut,
  NiptClassificationOut,
  NiptDiagnosticCandidateOut,
  NiptDiagnosticCandidatesOut,
  NiptRecessiveGeneGroupOut,
  NiptVariantPage,
  SmallVariantCarrierGeneOut,
  SmallVariantCompoundHetGeneOut,
  SmallVariantFilterPresetOut,
  SmallVariantReviewOut,
  SmallVariantTagDefinitionOut,
  SmallVariantTranscriptOut,
  SvSecondHitOut,
  VariantOut,
  VariantPage,
  VariantPriorityOut,
} from '../../lib/apiSchema.generated';
import type { ApiFamilyMember, ApiFamilyRecord, GenePanelSummary } from '../../lib/apiTypes';

export type SmallVariantGenotype = GenotypeOut;
// Persisted ACMG classification (snake_case to match the backend payload). A review's ACMG
// blocks are read through these, not through AcmgClassificationPayload and
// CnvAcmgClassificationPayload: those are request bodies too, so their generated types keep
// the request's optional fields, which a review always carries.
export interface AcmgReviewCriterion {
  code: string;
  strength: string;
  accepted: boolean;
  evidence?: string | null;
  // What the analyst wrote for the criterion, and the PubMed numbers it rests on.
  note: string | null;
  pmids: string[];
  auto_suggested: boolean;
}
export interface AcmgReviewPayload {
  criteria: AcmgReviewCriterion[];
  point_total?: number | null;
  classification?: string | null;
  // The VUS temperature (lib/acmg AcmgVusTier); only set when class is VUS.
  vus_tier?: string | null;
}
export interface CnvAcmgReviewCriterion {
  code: string;
  points: number;
  accepted: boolean;
  evidence?: string | null;
  pmids: string[];
  auto_suggested: boolean;
}
export interface CnvAcmgReviewPayload {
  kind: 'loss' | 'gain';
  criteria: CnvAcmgReviewCriterion[];
  point_total?: number | null;
  classification?: string | null;
}
// A variant's review (SmallVariantReviewOut), its ACMG blocks read as above. `cnv_acmg`, the
// ClinGen CNV classification, is only populated for structural-variant reviews.
// `acmg_unreadable`: a classification is stored but could not be read, so acmg / cnv_acmg is
// empty although one exists; saving replaces it.
export type SmallVariantReview = Omit<SmallVariantReviewOut, 'acmg' | 'cnv_acmg'> & {
  acmg: AcmgReviewPayload | null;
  cnv_acmg: CnvAcmgReviewPayload | null;
};
// Who set a review tag and when (`updated_by`, `updated_at`): the review serves it as an open
// mapping.
export type SmallVariantReviewTagMetadata = SmallVariantReviewOut['tag_metadata'][string];
export type SmallVariantTranscript = SmallVariantTranscriptOut;
// A variant as the family's variant lists serve it (VariantOut), its review read as
// SmallVariantReview. `filter_transcript` is the transcript the search's annotation filters
// held on, when the primary transcript the variant's fields describe does not meet them.
// `hemizygous_in_males`: on chrX/chrY outside the pseudo-autosomal regions, where a male
// carries one copy, set by the backend, which holds the PAR bounds.
export type SmallVariant = Omit<VariantOut, 'review'> & {
  review: SmallVariantReview | null;
  // mtDNA-specific ACMG context, attached by the mitochondrial page adapter for
  // MT variants so the modal can run the mt-specific evaluator.
  mito?: AcmgMitoContext | null;
  // Monogenic NIPT classification, attached only by the NIPT variants endpoint
  // (NiptVariantOut).
  nipt?: NiptClassification | null;
};
// A NIPT variant's classification: whether the fetus inherited the father's allele, the
// mother's, or both (where the site tells), the fetal genotype at a maternal het site, and the
// reads behind the call: the plasma's (estimated from its coverage when it has no call there)
// and the father's genotype class, allele fraction and depth.
export type NiptClassification = NiptClassificationOut;
// The SVs hitting a small variant's gene. `gene` is which of the variant's genes they hit (not
// always the primary symbol), `chr`/`start`/`end` the span covering them, to link straight to
// them. `phase` is drawn from each SV's own (`svs`): trans when one the affected members carry
// is in trans, cis when every one is in cis. `deletion_unmasked`: a copy loss in trans with this
// heterozygous SNV, whatever the other SVs' phase.
export type SvSecondHit = SvSecondHitOut;
export type SmallVariantPriority = VariantPriorityOut;
// The score a ranked page is ordered and numbered by (the request's `rank_by`): the combined
// score, or the variant score alone; null for a page that is not ranked.
export type RankedBy = VariantPage['ranked_by'];
// A page of variants as the variant list shows it: the family list's (VariantPage) or the
// monogenic NIPT list's (NiptVariantPage), which has no pairs, no ranking and no candidate
// window. The family list only: `members_without_calls`, the members without calls in the
// callsets it reads (membersWithoutCalls.ts). NIPT only: `not_classified`, the variants the
// review-tag filter selects that the analysis does not classify, so that no list shows them,
// with why, and `trio`, the samples the analysis read as the plasma and the father, and the
// fetus's placeholder, by which the genotypes show each sample's reads (niptGenotypes.ts).
export type SmallVariantPage = Pick<VariantPage, 'total' | 'total_is_estimated' | 'count_limit' | 'gene_name_notes'> &
  Partial<
    Pick<
      VariantPage,
      | 'unfiltered_total'
      | 'unfiltered_total_is_estimated'
      | 'variant_total'
      | 'gene_total'
      | 'ranking_truncated'
      | 'sv_second_hit_unavailable'
      | 'sv_second_hit_filter'
      | 'candidates_capped'
      | 'candidate_limit'
      | 'ranking_cached'
      | 'ranking_computed_at'
      | 'ranked_by'
      | 'small_variant_summary'
      | 'members_without_calls'
    >
  > &
  Partial<Pick<NiptVariantPage, 'not_classified' | 'trio'>> & {
    variants: SmallVariant[];
    variant_groups?: SmallVariantResultGroup[];
  };
// A page of the family's small-variant list (VariantPage) and of the monogenic NIPT list
// (NiptVariantPage), their variants read as SmallVariant.
export type FamilySmallVariantPage = Omit<VariantPage, 'variants' | 'variant_groups'> & {
  variants: SmallVariant[];
  variant_groups: SmallVariantResultGroup[];
};

export type NiptSmallVariantPage = Omit<NiptVariantPage, 'variants' | 'variant_groups'> & {
  variants: SmallVariant[];
  variant_groups: NiptRecessiveGene[];
};
// The locked diagnostic candidates of the NIPT report (NiptDiagnosticCandidatesOut), their
// variants read as SmallVariant.
export type NiptDiagnosticCandidate = Omit<NiptDiagnosticCandidateOut, 'variant'> & { variant: SmallVariant };
type NiptCandidateView = 'de_novo' | 'paternal' | 'maternal' | 'recessive_variants';
export type NiptDiagnosticCandidates = Omit<NiptDiagnosticCandidatesOut, NiptCandidateView> &
  Record<NiptCandidateView, NiptDiagnosticCandidate[]>;
// A pair of a compound-het gene. `phase` is derived from the calls, unlike review.phase_status
// which is the curator's own call: the reads (one phase set) or the parents' genotypes, as
// phase_evidence says. Cis pairs are excluded server-side and never arrive here.
export type CompoundHetPair = CompoundHetPairOut;
export type CompoundHetSv = CompoundHetSvOut;
// A gene's compound-het candidates: every variant of its pairs, the pairs among them, and the
// parent each variant traces to (`inherited_from`, by variant id; an untraced one is absent).
export type SmallVariantCompoundHetGene = Omit<SmallVariantCompoundHetGeneOut, 'variants'> & {
  variants: SmallVariant[];
};
// A gene of an expanded carrier screen: every variant the screen keeps in it, one or more, and
// which partner of the couple carries each (`partners`, in the order the screen found them).
export type SmallVariantCarrierGene = Omit<SmallVariantCarrierGeneOut, 'variants'> & {
  variants: SmallVariant[];
};
// A gene of the monogenic NIPT list's recessive view: every carrier variant of the gene, which
// parent carries each and whether the fetus inherited it, and the fetal status.
export type NiptRecessiveGene = Omit<NiptRecessiveGeneGroupOut, 'variants'> & {
  variants: SmallVariant[];
};
// A grouped result of the list, told apart by its group_type.
export type SmallVariantResultGroup = SmallVariantCompoundHetGene | SmallVariantCarrierGene | NiptRecessiveGene;
export type SmallVariantReviewSavePayload = {
  // null clears the stored classification; left out, the save clears it too, so a client
  // that means to keep it sends it back.
  classification?: string | null;
  tags: string[];
  note?: string;
  // Why the class differs from one another review in CoGA gives the variant (ClassDifferenceReason).
  class_difference_reason?: string;
  // The condition the class is given for (ClassifiedForFields): null clears it, left out the
  // save keeps the stored one.
  classified_for?: ClassifiedFor | null;
  acmg?: AcmgReviewPayload;
};
// A small-variant preset is its owner's, reusable in every family they can open.
export type SmallVariantFilterPreset = SmallVariantFilterPresetOut;
// `is_active` is false for a deleted custom tag. The tag lists serve one only on request
// (`include_inactive`), so a review that still holds it can show it; it is never offered.
export type SmallVariantTagDefinition = SmallVariantTagDefinitionOut;
export type FamilyMember = ApiFamilyMember;

export type SmallVariantFamily = Pick<
  ApiFamilyRecord,
  'members' | 'relationships' | 'pedigree' | 'projects' | 'metadata' | 'read_only' | 'can_sign_out'
> &
  Partial<Pick<ApiFamilyRecord, 'package_source_changes'>>;
// A panel of the panel list (GenePanelSummary), as the filters offer it.
export type GenePanel = Pick<GenePanelSummary, 'id' | 'name' | 'source'>;
export type SmallVariantSampleFilter = {
  gt: string[];
  qual: string;
  dp: string;
  af: string;
  ad_alt: string;
  // Whether any sample of the member's person meets the filter, not the member's sample alone
  // (`person` in the query; smallVariantPeople.ts).
  person: boolean;
};
// A per-sample minimum of the call's quality.
export type SampleThresholdField = Exclude<keyof SmallVariantSampleFilter, 'gt' | 'person'>;
export type SmallFilterState = {
  locus: string;
  chr: string;
  start: string;
  end: string;
  intervals: string;
  inheritance: string;
  expanded_carrier_screening: string;
  prioritize: string;
  // The prioritised ranking's order: '' by the combined score, or RANK_BY_VARIANT_SCORE.
  rank_by: string;
  require_sv_second_hit: string;
  ps: string;
  type: string;
  source: string;
  gene: string;
  transcript: string;
  impact: string;
  effect: string;
  clinvar: string;
  exclude_clinvar: string;
  clinvar_pathogenic_override: string;
  exclude_review_tags: string;
  exclude_gene: string;
  exclude_intervals: string;
  rsid: string;
  hgvsc: string;
  hgvsp: string;
  canonical_only: string;
  mane_only: string;
  lof_only: string;
  max_gnomad_af: string;
  max_gnomad_exomes_af: string;
  max_gnomad_genomes_af: string;
  max_gnomad_popmax_af: string;
  max_topmed_af: string;
  max_gnomad_ac: string;
  max_gnomad_hom_count: string;
  max_gnomad_hemi_count: string;
  // The most other families that may carry the allele in the row's callset (Frequency); the
  // family small-variant list alone.
  max_callset_families: string;
  min_cadd: string;
  min_revel: string;
  min_spliceai: string;
  // The splice rescue: a transcript SpliceAI scores this or more passes the impact,
  // consequence and in-silico filters. It narrows nothing by itself.
  keep_spliceai: string;
  sift: string;
  polyphen: string;
  panel_id: string;
  // 'true': every call that carries the variant passed its caller's FILTER (Call quality).
  pass_only: string;
  classification: string;
  review_tags: string;
  has_notes: string;
  // Monogenic NIPT only: the maternal/fetal category multi-select, the minimum
  // classification confidence, whether the paternal and maternal views also list the
  // alleles the fetus did not inherit ('true'), the lowest de novo priority listed
  // (high, medium or low), and the recurrence filter: the most other cfDNA samples of the
  // assay a listed variant may be an unexplained low-VAF call in. Never set by the
  // small-variant UI.
  category: string;
  min_confidence: string;
  include_not_inherited: string;
  de_novo_priority: string;
  max_unexplained_recurrence: string;
};
export type ActiveSmallFilterChip =
  | {
      id: string;
      label: string;
      kind: 'top';
      key: keyof SmallFilterState;
      value?: string;
    }
  | {
      id: string;
      label: string;
      kind: 'sample-gt';
      sample: string;
    }
  | {
      id: string;
      label: string;
      kind: 'sample-field';
      sample: string;
      field: SampleThresholdField;
    };
export type SmallPreset =
  | 'dominant_strict'
  | 'dominant_relaxed'
  | 'compound_het'
  | 'expanded_carrier_screening'
  | 'phenotype_priority'
  | 'recessive_hom'
  | 'recessive_permissive'
  | 'any_affected'
  | 'clinvar_review'
  // Monogenic NIPT built-in presets (shown only in the NIPT filter form).
  | 'nipt_de_novo'
  | 'nipt_paternal'
  | 'nipt_recessive';
