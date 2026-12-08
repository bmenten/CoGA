import { ANALYSIS_PARAM, smallVariantAnalyses, variantAnalysisOf, withAnalysisParam } from '../../lib/familyAnalyses';
import { useEffect, useMemo, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import type { NavigateFunction } from 'react-router';
import type { ApiFamilyMember, ApiFamilyRecord, GenePanelSummary } from '../../lib/apiTypes';
import type {
  GenotypeOut,
  NiptClassificationOut,
  NiptRecessiveGeneGroupOut,
  NiptVariantPage,
  CompoundHetPairOut,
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
import { sortFamilyMembersProbandFirst } from '../../lib/familyMembers';
import { logUiEvent } from '../../lib/telemetry';
import {
  describeGenotypeSelection,
  hasNonDefaultGenotypeSelection,
  joinFilterValues,
  parseCommaSeparatedValues,
  parseSerializedGenotypeSelection,
} from '../../lib/sampleFilterState';
import { intervalListProblems, parseGeneOrRegionInput } from '../../lib/variantSearch';
import { reviewTagLabel } from '../../lib/reviewTags';
import type { AcmgMitoContext } from '../../lib/acmg';
import { personOfSamples } from '../../lib/acmg';
import { filterPeople, personSamples, placePersonRequirements } from './smallVariantPeople';
import {
  RANK_BY_VARIANT_SCORE,
  prioritizationChipLabel,
  readRankBy,
  setLocationParams,
} from './variantFilterFormUtils';
import {
  LIST_SORT_PARAMS,
  SMALL_VARIANT_SORT_COLUMNS,
  nextListSort,
  readListSort,
  setListSortParams,
  type ListSort,
  type SmallVariantSortColumn,
} from './variantListSort';

export type SmallVariantGenotype = GenotypeOut;

// Persisted ACMG classification (snake_case to match the backend payload). A review's ACMG
// blocks are read through these, not through AcmgClassificationPayload and
// CnvAcmgClassificationPayload: those are request bodies too, so their generated types keep
// the request's optional fields, which a review always carries (see apiContract.ts).
export interface AcmgReviewCriterion {
  code: string;
  strength: string;
  accepted: boolean;
  evidence?: string | null;
  auto_suggested: boolean;
}

export interface AcmgReviewPayload {
  criteria: AcmgReviewCriterion[];
  point_total?: number | null;
  classification?: string | null;
  // MAGI-ACMG VUS sub-tier ('hot' | 'warm' | 'cold'); only set when class is VUS.
  vus_tier?: string | null;
}

export interface CnvAcmgReviewCriterion {
  code: string;
  points: number;
  accepted: boolean;
  evidence?: string | null;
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
export type SmallVariantPage = Pick<VariantPage, 'total' | 'total_is_estimated' | 'count_limit'> &
  Partial<
    Pick<
      VariantPage,
      | 'unfiltered_total'
      | 'unfiltered_total_is_estimated'
      | 'variant_total'
      | 'gene_total'
      | 'ranking_truncated'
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

// A pair of a compound-het gene. `phase` is derived from the calls, unlike review.phase_status
// which is the curator's own call: the reads (one phase set) or the parents' genotypes, as
// phase_evidence says. Cis pairs are excluded server-side and never arrive here.
export type CompoundHetPair = CompoundHetPairOut;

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

export const HOM_GT_GROUP = ['1/1', '1|1'];
export const HET_GT_GROUP = ['0/1', '1/0', '0|1', '1|0'];
export const REF_GT_GROUP = ['0/0', '0|0', './.', 'absent'];
export const ALL_GT_GROUPS = [...HOM_GT_GROUP, ...HET_GT_GROUP, ...REF_GT_GROUP];
export const CARD_VIEW_THRESHOLD = 100;

export const SYSTEM_TAG_GROUP_LABELS: Record<SmallVariantTagDefinition['group'], string> = {
  collaboration: 'Collaboration',
  classification: 'ACMG classification',
  custom: 'Custom',
};

export const COLLABORATION_QUICK_TAGS = {
  review: 'review',
  excluded: 'excluded',
  report: 'report',
} as const;

export const REPORT_TAG_KEY = COLLABORATION_QUICK_TAGS.report;

export const ACMG_CLASSIFICATION_TAGS = [
  { key: 'acmg_class_5', label: 'Pathogenic - class 5' },
  { key: 'acmg_class_4', label: 'Likely pathogenic - class 4' },
  { key: 'acmg_class_3', label: 'VUS - class 3' },
  { key: 'acmg_class_2', label: 'Likely benign - class 2' },
  { key: 'acmg_class_1', label: 'Benign - class 1' },
] as const;

export const ACMG_CLASSIFICATION_TAG_KEYS = ACMG_CLASSIFICATION_TAGS.map((entry) => entry.key);
export const ACMG_CLASSIFICATION_LABELS = Object.fromEntries(
  ACMG_CLASSIFICATION_TAGS.map((entry) => [entry.key, entry.label]),
) as Record<string, string>;
export const REVIEW_CLASSIFICATION_OPTIONS = ACMG_CLASSIFICATION_TAGS.map((entry) => entry.label);
// The classes the P/LP/VUS quick choice and the ClinVar-review preset filter on.
export const PATHOGENIC_TO_VUS_CLASSIFICATIONS: readonly string[] = ['acmg_class_5', 'acmg_class_4', 'acmg_class_3'].map(
  (key) => ACMG_CLASSIFICATION_LABELS[key],
);

// MAGI-ACMG VUS sub-tier tags. Auto-managed alongside the acmg_class_* tags so a
// "hot VUS" is filterable/reportable through the existing review-tag pipeline.
export const ACMG_VUS_TIER_TAGS = [
  { key: 'acmg_vus_hot', label: 'VUS — hot' },
  { key: 'acmg_vus_warm', label: 'VUS — warm' },
  { key: 'acmg_vus_cold', label: 'VUS — cold' },
] as const;

export const ACMG_VUS_TIER_TAG_KEYS = ACMG_VUS_TIER_TAGS.map((entry) => entry.key);

export const ACMG_VUS_TIER_TAG_BY_TIER: Record<'hot' | 'warm' | 'cold', string> = {
  hot: 'acmg_vus_hot',
  warm: 'acmg_vus_warm',
  cold: 'acmg_vus_cold',
};

// All ACMG-derived tags the modal owns automatically (class + VUS tier); these
// are excluded from the manually-editable tag set and re-derived on each save.
export const ACMG_AUTO_MANAGED_TAG_KEYS = [
  ...ACMG_CLASSIFICATION_TAG_KEYS,
  ...ACMG_VUS_TIER_TAG_KEYS,
];

export const COMPOUND_HET_PHASE_STATUS_LABELS: Record<string, string> = {
  likely_in_trans: 'Likely in trans',
  likely_cis: 'Likely cis',
  same_phase_set: 'Same phase set',
  different_phase_sets: 'Different phase sets',
  unknown: 'Phase unknown',
};

/**
 * The inheritance modes of the family small-variant list: the only inheritance it reads
 * (`_SUPPORTED_SMALL_INHERITANCE` in clickhouse_variant_queries.py), with the other spellings it
 * reads as one of them (`_SMALL_INHERITANCE_ALIASES`). The server refuses any other value, and
 * with it the whole search (400 "Unsupported small-variant inheritance filter");
 * `test_small_variant_page_sends_what_the_list_reads.py` fails when the lists differ. A search
 * saved on the NIPT page, or a link, can carry one of the NIPT list's views
 * (`NIPT_INHERITANCE_VIEWS`): the small-variant page does not send it and names it as a filter the
 * list does not apply. Its fetal de novo view (`de_novo`) is not the family's de novo / dominant
 * mode: the server refuses it.
 */
export const SMALL_VARIANT_INHERITANCE_MODES = [
  'de_novo_dominant',
  'dominant_incomplete_penetrance',
  'recessive_homozygous',
  'compound_het',
  'x_linked',
  'recessive',
  'all_compound_het_grouped',
] as const;
export type SmallVariantInheritanceMode = (typeof SMALL_VARIANT_INHERITANCE_MODES)[number];

export const SMALL_VARIANT_INHERITANCE_ALIASES: Readonly<Record<string, SmallVariantInheritanceMode>> = {
  compound_heterozygous: 'compound_het',
  recessive_hom: 'recessive_homozygous',
  homozygous_recessive: 'recessive_homozygous',
  dominant: 'de_novo_dominant',
  xlinked: 'x_linked',
  x_linked_recessive: 'x_linked',
};

/**
 * The mode the small-variant list reads an inheritance as: a mode as it is, another spelling of
 * one as that mode; null for any other value, which the list refuses. Exact names only: a
 * spelling the server would read only after folding its case or separators is not sent either.
 */
export const smallVariantInheritanceMode = (value: string): SmallVariantInheritanceMode | null => {
  if ((SMALL_VARIANT_INHERITANCE_MODES as readonly string[]).includes(value)) {
    return value as SmallVariantInheritanceMode;
  }
  return Object.prototype.hasOwnProperty.call(SMALL_VARIANT_INHERITANCE_ALIASES, value)
    ? SMALL_VARIANT_INHERITANCE_ALIASES[value]
    : null;
};

/**
 * Whether the list's inheritance value leaves variants out: every mode does but the grouped view
 * (`all_compound_het_grouped`), which keeps what the search without a mode keeps and only lists
 * the compound-het pairs among those variants together.
 */
export const inheritanceLeavesVariantsOut = (value: string): boolean =>
  Boolean(value) && value !== 'all_compound_het_grouped';

export const SMALL_INHERITANCE_LABELS: Record<SmallVariantInheritanceMode, string> = {
  de_novo_dominant: 'De novo / dominant',
  dominant_incomplete_penetrance: 'Dominant, incomplete penetrance',
  recessive_homozygous: 'Recessive (homozygous)',
  compound_het: 'Compound heterozygous',
  x_linked: 'X-linked recessive',
  recessive: 'Recessive (hom + compound het + X-linked)',
  all_compound_het_grouped: 'All, compound het grouped',
};

// The gene panel the Expanded carrier screening preset scopes its screen to, by its name in
// CoGA (panel names are unique): the panel's current version is applied.
export const CARRIER_SCREENING_PANEL_NAME = 'BeGECS v3';

// What the presets add to their own cut-offs (`leaveOutCallsetRecurrent`).
const CALLSET_RECURRENCE_NOTE =
  'A variant two other families carry in the same callset is left out; a ClinVar pathogenic or likely pathogenic variant passes that and the impact, frequency and score cut-offs.';

export const BUILT_IN_SMALL_PRESETS: Array<{
  value: SmallPreset;
  label: string;
  description: string;
}> = [
  {
    value: 'phenotype_priority',
    label: 'Phenotype priority (Exomiser-style)',
    description:
      `Rank rare, impactful, segregating variants by how well each gene matches the affected individuals’ HPO phenotypes (Monarch), with the compound-het pairs among them grouped by gene. ${CALLSET_RECURRENCE_NOTE}`,
  },
  {
    value: 'dominant_strict',
    label: 'Dominant strict',
    description: `Rare, high-confidence heterozygous calls in affected individuals. ${CALLSET_RECURRENCE_NOTE}`,
  },
  {
    value: 'dominant_relaxed',
    label: 'Dominant relaxed',
    description: `Looser thresholds for exploratory de novo or dominant review. ${CALLSET_RECURRENCE_NOTE}`,
  },
  {
    value: 'expanded_carrier_screening',
    label: 'Expanded carrier screening',
    description:
      `Couple-only screen on the ${CARRIER_SCREENING_PANEL_NAME} gene panel for genes where both partners carry a high- or moderate-impact variant below 5% in gnomAD, and for X-linked variants either partner carries (ClinVar benign is left out). ${CALLSET_RECURRENCE_NOTE}`,
  },
  {
    value: 'compound_het',
    label: 'Compound het',
    description: `Automatically keep variants that form a qualifying compound-heterozygous pair. ${CALLSET_RECURRENCE_NOTE}`,
  },
  {
    value: 'recessive_hom',
    label: 'Recessive hom',
    description: `Homozygous recessive candidates with supportive parental genotypes. ${CALLSET_RECURRENCE_NOTE}`,
  },
  {
    value: 'recessive_permissive',
    label: 'Recessive broad',
    description: `Broader recessive sweep for inherited candidate review. ${CALLSET_RECURRENCE_NOTE}`,
  },
  {
    value: 'any_affected',
    label: 'Any affected',
    description: `Rare-coding search across all affected family members, with the compound-het pairs among the results grouped by gene. ${CALLSET_RECURRENCE_NOTE}`,
  },
  {
    value: 'clinvar_review',
    label: 'ClinVar review',
    description: 'Focus on rare ClinVar-supported calls for triage and reporting.',
  },
];

// Built-in presets shown in the monogenic NIPT filter form (in place of the
// small-variant built-ins, which rely on per-sample genotype/phenotype).
export const NIPT_BUILT_IN_PRESETS: Array<{
  value: SmallPreset;
  label: string;
  description: string;
}> = [
  {
    value: 'nipt_de_novo',
    label: 'De novo',
    description:
      'De novo candidates in the fetal window, triaged and ranked: high/moderate impact and gnomAD <1% (ClinVar P/LP overrides both), ClinVar benign and likely benign excluded, no supported call in the father.',
  },
  {
    value: 'nipt_paternal',
    label: 'Paternal, inherited',
    description:
      "The father's rare, high/moderate alleles the fetus inherited (ClinVar P/LP overrides frequency and impact), for a dominant paternal condition.",
  },
  {
    value: 'nipt_recessive',
    label: 'Recessive (both parents carrier)',
    description:
      `Genes of the ${CARRIER_SCREENING_PANEL_NAME} panel where both parents carry a high- or moderate-impact variant below 5% in gnomAD (ClinVar benign is left out), the mother's from a plasma call of 25% or more, and the X-linked variants of either parent, read by the fetal sex: for each gene, whether the fetus inherited neither, one or both variants. ${CALLSET_RECURRENCE_NOTE}`,
  },
];

/**
 * Filters of the shared form that the NIPT variant list does not apply: of the review
 * filters it takes the review tags and the excluded tags, as the small-variant list does,
 * but not the classification or the saved notes; nor the family-aware ones (phenotype
 * prioritization, expanded carrier screening, the SV second hit, the callers' FILTER) or a link's
 * raw locus. The form offers them no control. A saved search made on the small-variant list, or a
 * link, can still carry them: the NIPT page shows no chip for them (`niptAppliesFilterChip`).
 */
export const NIPT_UNSUPPORTED_FILTERS: ReadonlySet<keyof SmallFilterState> = new Set<
  keyof SmallFilterState
>([
  'classification',
  'has_notes',
  'prioritize',
  'expanded_carrier_screening',
  'require_sv_second_hit',
  'locus',
  'pass_only',
]);

/**
 * The inheritance views of the NIPT variant list: the only inheritance it takes. The server
 * refuses any other, and with it the whole search (`_INHERITANCE_VIEWS`, which
 * `nipt_service.get_family_nipt_variants` checks: 400 "Unsupported NIPT inheritance preset");
 * `test_nipt_service.py` fails when the two lists differ. A saved search made on the
 * small-variant list, or a link, can carry another mode (dominant, for one): the NIPT page does
 * not send it and names it as a filter the list does not apply.
 */
export const NIPT_INHERITANCE_VIEWS = ['de_novo', 'paternal_dominant', 'maternal_dominant', 'recessive_at_risk'] as const;
export type NiptInheritanceView = (typeof NIPT_INHERITANCE_VIEWS)[number];

export const isNiptInheritanceView = (value: string): value is NiptInheritanceView =>
  (NIPT_INHERITANCE_VIEWS as readonly string[]).includes(value);

/**
 * Whether the NIPT variant list applies the filter a chip names: one it sends, and no
 * per-sample genotype or quality filter, none of which it sends, nor an inheritance
 * mode that is not one of its views.
 */
export const niptAppliesFilterChip = (chip: ActiveSmallFilterChip): boolean =>
  chip.kind === 'top' &&
  !NIPT_UNSUPPORTED_FILTERS.has(chip.key) &&
  (chip.key !== 'inheritance' || isNiptInheritanceView(chip.value ?? ''));

// The inheritance views of the NIPT variant list, as its control and the chips name them.
export const NIPT_INHERITANCE_LABELS: Record<NiptInheritanceView, string> = {
  de_novo: 'De novo in the fetus',
  paternal_dominant: 'Paternal, inherited by the fetus',
  maternal_dominant: 'Maternal, inherited by the fetus',
  recessive_at_risk: 'Recessive: both parents carriers',
};

/**
 * An inheritance as the chips and the notes name it: a small-variant mode, or another spelling of
 * one, by that mode's label; a NIPT view by its own; anything else as written.
 */
export const inheritanceLabel = (value: string): string => {
  const mode = smallVariantInheritanceMode(value);
  if (mode) return SMALL_INHERITANCE_LABELS[mode];
  return isNiptInheritanceView(value) ? NIPT_INHERITANCE_LABELS[value] : value;
};

/**
 * Filters of the shared search that the family small-variant list does not apply: the NIPT
 * list's own (the maternal/fetal categories, the minimum classification confidence, the alleles
 * the fetus did not inherit, the lowest de novo priority and the recurrence filter), none of which
 * its route declares.
 * The form offers them no control. A search saved on the NIPT page, or a link, can still carry
 * them: the small-variant page does not send them, shows no chip for
 * them and names them (`smallVariantAppliesFilterChip`, `smallVariantListFilters`). Each is sent
 * under its own name; `test_small_variant_page_sends_what_the_list_reads.py` fails when the page
 * sends a parameter the route does not declare that is not here (the locus apart, which the page
 * also sends as the region or gene it reads as).
 */
export const SMALL_VARIANT_UNSUPPORTED_FILTERS: ReadonlySet<keyof SmallFilterState> = new Set<
  keyof SmallFilterState
>([
  'category',
  'min_confidence',
  'include_not_inherited',
  'de_novo_priority',
  'max_unexplained_recurrence',
]);

/**
 * Whether the family small-variant list applies the filter a chip names: every per-sample filter
 * and every filter it sends, but none of the NIPT list's own, nor an inheritance it does not read.
 */
export const smallVariantAppliesFilterChip = (chip: ActiveSmallFilterChip): boolean =>
  chip.kind !== 'top' ||
  (!SMALL_VARIANT_UNSUPPORTED_FILTERS.has(chip.key) &&
    (chip.key !== 'inheritance' || smallVariantInheritanceMode(chip.value ?? '') !== null));

/**
 * The search as the family small-variant list reads it, which its request and its count are built
 * from: without the filters it does not apply, and with an inheritance only when it reads one, as
 * the mode it reads. The URL and a saved search keep the search as it is.
 */
export const smallVariantListFilters = (filters: SmallFilterState): SmallFilterState => {
  const listFilters = { ...filters, inheritance: smallVariantInheritanceMode(filters.inheritance) ?? '' };
  SMALL_VARIANT_UNSUPPORTED_FILTERS.forEach((key) => {
    listFilters[key] = '';
  });
  return listFilters;
};

// How the note names the filters of a search a list does not apply.
const UNAPPLIED_FILTER_NAMES: Partial<Record<keyof SmallFilterState, string>> = {
  classification: 'classification',
  has_notes: 'saved-notes',
  prioritize: 'phenotype-prioritization',
  expanded_carrier_screening: 'carrier-screening',
  require_sv_second_hit: 'SV second-hit',
  locus: 'location',
  pass_only: 'pass-only',
  max_callset_families: 'callset-recurrence',
  category: 'maternal/fetal category',
  min_confidence: 'minimum-confidence',
  include_not_inherited: 'not-inherited-alleles',
  de_novo_priority: 'de novo priority',
  max_unexplained_recurrence: 'recurrence',
};

const unappliedFilterName = (chip: ActiveSmallFilterChip): string => {
  if (chip.kind !== 'top') return 'per-sample';
  // An inheritance the list does not read, by the label the page that offers it gives it:
  // “De novo / dominant” inheritance, “De novo in the fetus” inheritance.
  if (chip.key === 'inheritance') return `“${inheritanceLabel(chip.value ?? '')}” inheritance`;
  return UNAPPLIED_FILTER_NAMES[chip.key] ?? chip.key;
};

/**
 * The note under a list's active filters that names, once, the filters of the search (from a
 * saved search or a link) the list does not apply: they get no chip, which would claim them.
 * Null when the search carries none. `list` names the list: "NIPT list", "small-variant list".
 */
export const describeUnappliedFilters = (list: string, chips: ActiveSmallFilterChip[]): string | null => {
  const names: string[] = [];
  chips.forEach((chip) => {
    const name = unappliedFilterName(chip);
    if (!names.includes(name)) names.push(name);
  });
  if (!names.length) return null;
  const listed = names.length === 1 ? names[0] : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
  return `The ${list} does not apply this search’s ${listed} filter${names.length === 1 ? '' : 's'}.`;
};

const SMALL_FILTER_LABELS: Record<keyof SmallFilterState, string> = {
  locus: 'Location',
  chr: 'Chromosome',
  start: 'Start',
  end: 'End',
  intervals: 'Intervals',
  inheritance: 'Inheritance',
  expanded_carrier_screening: 'Expanded carrier screening',
  prioritize: 'Phenotype prioritization',
  rank_by: 'Ranked by',
  require_sv_second_hit: 'Also hit by an SV',
  ps: 'Phase set',
  type: 'Variant type',
  source: 'Callset',
  gene: 'Gene list',
  transcript: 'Transcript',
  impact: 'Impact',
  effect: 'Annotation',
  clinvar: 'Pathogenicity',
  exclude_clinvar: 'Exclude pathogenicity',
  clinvar_pathogenic_override: 'ClinVar P/LP overrides frequency, consequence and in silico',
  exclude_review_tags: 'Exclude review tags',
  exclude_gene: 'Exclude gene list',
  exclude_intervals: 'Exclude intervals',
  rsid: 'dbSNP',
  hgvsc: 'HGVS.c',
  hgvsp: 'HGVS.p',
  canonical_only: 'Canonical only',
  mane_only: 'MANE only',
  lof_only: 'LoF only',
  max_gnomad_af: 'Max gnomAD AF',
  max_gnomad_exomes_af: 'Max gnomAD exomes AF',
  max_gnomad_genomes_af: 'Max gnomAD genomes AF',
  max_gnomad_popmax_af: 'Max popmax AF',
  max_topmed_af: 'Max TOPMed AF',
  max_gnomad_ac: 'Max gnomAD AC',
  max_gnomad_hom_count: 'Max gnomAD H/H',
  max_gnomad_hemi_count: 'Max gnomAD hemi',
  max_callset_families: 'Max other families (callset)',
  min_cadd: 'Min CADD',
  min_revel: 'Min REVEL',
  min_spliceai: 'Min SpliceAI',
  sift: 'SIFT',
  polyphen: 'PolyPhen',
  panel_id: 'Gene panel',
  pass_only: 'Pass variants only',
  classification: 'Classification',
  review_tags: 'Review tags',
  has_notes: 'Has notes',
  category: 'Category',
  min_confidence: 'Min confidence',
  include_not_inherited: 'Also not inherited',
  de_novo_priority: 'De novo priority from',
  max_unexplained_recurrence: 'Max unexplained recurrence',
};

const SAMPLE_FIELD_LABELS: Record<SampleThresholdField, string> = {
  qual: 'QUAL',
  dp: 'DP',
  af: 'AF',
  ad_alt: 'AD alt',
};

const SAMPLE_THRESHOLD_FIELDS = Object.keys(SAMPLE_FIELD_LABELS) as SampleThresholdField[];

// The sample filter's last part when any sample of the member's person may meet it.
const PERSON_SAMPLE_FILTER_SCOPE = 'person';

export const MULTI_VALUE_FILTER_KEYS = new Set<
  keyof SmallFilterState
>([
  'impact',
  'effect',
  'clinvar',
  'exclude_clinvar',
  'exclude_review_tags',
  'classification',
  'review_tags',
  'category',
]);

// The on/off filters a saved preset stores as booleans: true when ticked, read back as 'true'.
const BOOLEAN_PRESET_FILTER_KEYS = new Set<keyof SmallFilterState>([
  'has_notes',
  'expanded_carrier_screening',
  'prioritize',
  'require_sv_second_hit',
]);

const cloneSingleSampleFilter = (
  filter?: Partial<SmallVariantSampleFilter> | null,
): SmallVariantSampleFilter => ({
  gt:
    filter?.gt && Array.isArray(filter.gt) && filter.gt.length
      ? filter.gt.map((value) => String(value))
      : [...ALL_GT_GROUPS],
  qual: filter?.qual ? String(filter.qual) : '',
  dp: filter?.dp ? String(filter.dp) : '',
  af: filter?.af ? String(filter.af) : '',
  ad_alt: filter?.ad_alt ? String(filter.ad_alt) : '',
  person: filter?.person === true,
});

const normalizeStoredSampleFilterMap = (
  value: unknown,
): Record<string, Partial<SmallVariantSampleFilter>> => {
  if (!value || typeof value !== 'object') return {};
  return Object.fromEntries(
    Object.entries(value as Record<string, unknown>)
      .filter(([, filter]) => filter && typeof filter === 'object')
      .map(([key, filter]) => {
        const rawFilter = filter as Partial<SmallVariantSampleFilter>;
        const normalizedFilter: Partial<SmallVariantSampleFilter> = {};

        if (Array.isArray(rawFilter.gt)) {
          normalizedFilter.gt = rawFilter.gt.map((value) => String(value));
        }
        SAMPLE_THRESHOLD_FIELDS.forEach((field) => {
          const value = rawFilter[field];
          if (value !== undefined && value !== null) normalizedFilter[field] = String(value);
        });
        if (typeof rawFilter.person === 'boolean') normalizedFilter.person = rawFilter.person;

        return [key, normalizedFilter];
      }),
  );
};

const normalizeStoredFilterValue = (
  key: keyof SmallFilterState,
  value: unknown,
): string => {
  if (value === null || value === undefined) return '';
  if (MULTI_VALUE_FILTER_KEYS.has(key)) {
    if (Array.isArray(value)) {
      return joinFilterValues(value.map((entry) => String(entry)));
    }
    if (typeof value === 'string') return joinFilterValues(parseCommaSeparatedValues(value));
    return '';
  }
  if (BOOLEAN_PRESET_FILTER_KEYS.has(key)) {
    return value === true || value === 'true' ? 'true' : '';
  }
  return String(value);
};

export const createEmptySmallFilters = (): SmallFilterState => ({
  locus: '',
  chr: '',
  start: '',
  end: '',
  intervals: '',
  inheritance: '',
  expanded_carrier_screening: '',
  prioritize: '',
  rank_by: '',
  require_sv_second_hit: '',
  ps: '',
  type: '',
  source: '',
  gene: '',
  transcript: '',
  impact: '',
  effect: '',
  clinvar: '',
  exclude_clinvar: '',
  // Standard on: ClinVar P/LP variants pass the consequence, in-silico and frequency filters.
  clinvar_pathogenic_override: 'true',
  exclude_review_tags: '',
  exclude_gene: '',
  exclude_intervals: '',
  rsid: '',
  hgvsc: '',
  hgvsp: '',
  canonical_only: '',
  mane_only: '',
  lof_only: '',
  max_gnomad_af: '',
  max_gnomad_exomes_af: '',
  max_gnomad_genomes_af: '',
  max_gnomad_popmax_af: '',
  max_topmed_af: '',
  max_gnomad_ac: '',
  max_gnomad_hom_count: '',
  max_gnomad_hemi_count: '',
  max_callset_families: '',
  min_cadd: '',
  min_revel: '',
  min_spliceai: '',
  sift: '',
  polyphen: '',
  panel_id: '',
  pass_only: '',
  classification: '',
  review_tags: '',
  has_notes: '',
  category: '',
  min_confidence: '',
  include_not_inherited: '',
  de_novo_priority: '',
  max_unexplained_recurrence: '',
});

const buildDefaultSampleFilters = (
  members: FamilyMember[],
): Record<string, SmallVariantSampleFilter> =>
  Object.fromEntries(members.map((member) => [member.sample_id, cloneSingleSampleFilter()]));

const cloneSampleFilters = (filters: Record<string, SmallVariantSampleFilter>) =>
  Object.fromEntries(
    Object.entries(filters).map(([sample, filter]) => [sample, cloneSingleSampleFilter(filter)]),
  );

const sampleFiltersEqual = (
  left?: Partial<SmallVariantSampleFilter> | null,
  right?: Partial<SmallVariantSampleFilter> | null,
) => {
  const normalizedLeft = cloneSingleSampleFilter(left);
  const normalizedRight = cloneSingleSampleFilter(right);
  const sortedLeftGt = [...normalizedLeft.gt].sort();
  const sortedRightGt = [...normalizedRight.gt].sort();

  return (
    normalizedLeft.qual === normalizedRight.qual &&
    normalizedLeft.dp === normalizedRight.dp &&
    normalizedLeft.af === normalizedRight.af &&
    normalizedLeft.ad_alt === normalizedRight.ad_alt &&
    normalizedLeft.person === normalizedRight.person &&
    sortedLeftGt.length === sortedRightGt.length &&
    sortedLeftGt.every((value, index) => value === sortedRightGt[index])
  );
};

/**
 * The couple of a carrier screen, a sample of each partner, as the backend finds it
 * (`_carrier_partner_names`): the two a couple link names; else the mother and the father; else the
 * family's two people. Two samples linked as the same individual are one person, never a couple.
 */
export const resolveCarrierScreeningCoupleMembers = (
  members: FamilyMember[],
  relationships: SmallVariantFamily['relationships'] = [],
) => {
  const memberMap = new Map(members.map((member) => [member.sample_id, member]));
  const personOf = personOfSamples(relationships);
  const person = (sampleId: string): string => personOf[sampleId] ?? sampleId;
  const couple = relationships?.find((relationship) => (
    relationship.relationship_type === 'couple' &&
    memberMap.has(relationship.sample_id_a) &&
    memberMap.has(relationship.sample_id_b) &&
    person(relationship.sample_id_a) !== person(relationship.sample_id_b)
  ));
  if (couple) {
    return {
      left: memberMap.get(couple.sample_id_a)!,
      right: memberMap.get(couple.sample_id_b)!,
    };
  }

  const mother = members.find((member) => member.role === 'mother') || null;
  const father = members.find((member) => member.role === 'father') || null;
  if (mother && father && person(mother.sample_id) !== person(father.sample_id)) {
    return { left: mother, right: father };
  }

  const people = new Map<string, FamilyMember>();
  members.forEach((member) => {
    if (!people.has(person(member.sample_id))) people.set(person(member.sample_id), member);
  });
  if (people.size === 2) {
    const [left, right] = [...people.values()];
    return { left, right };
  }

  return null;
};

const buildPresetState = (
  preset: SmallPreset,
  members: FamilyMember[],
  relationships: SmallVariantFamily['relationships'],
  carrierScreeningPanelId = '',
): {
  filters: SmallFilterState;
  sampleFilters: Record<string, SmallVariantSampleFilter>;
} => {
  const filters = createEmptySmallFilters();
  const sampleFilters = buildDefaultSampleFilters(members);
  const people = filterPeople(members, relationships);

  // Sets each person's genotypes and minimums `requirement` reads off the person's stand-in: an
  // affected person's once, as a filter of the person; every other person's on each sample.
  const setPeopleGenotypes = (
    requirement: (standIn: FamilyMember) => Partial<SmallVariantSampleFilter> | null,
  ) => {
    placePersonRequirements(people, requirement).forEach(({ sample, value, person }) => {
      if (value) sampleFilters[sample] = { ...sampleFilters[sample], ...value, person };
    });
  };

  const setAffectedGenotypes = (gt: string[], thresholds?: Partial<SmallVariantSampleFilter>) =>
    setPeopleGenotypes((standIn) => (standIn.affected ? { ...thresholds, gt: [...gt] } : null));

  const setUnaffectedGenotypes = (gt: string[]) =>
    setPeopleGenotypes((standIn) => (standIn.affected ? null : { gt: [...gt] }));

  // A frequency ceiling has to bound popmax as well as the global AF. An annotation run
  // can carry VEP's MAX_AF while carrying no gnomAD AF at all, and the query reads a
  // missing AF as 0, so an AF-only ceiling would let a variant at popmax 1.0 through.
  // The popmax column is gnomAD's own popmax, else MAX_AF (clickhouse_variant_rows).
  // popmax is >= the global AF by construction, so bounding both is the stricter reading:
  // a variant that is rare globally but common in one population does not pass.
  const setFrequencyCeiling = (value: string) => {
    filters.max_gnomad_af = value;
    filters.max_gnomad_popmax_af = value;
  };

  // The carrier screen's variants, of a couple or of a pregnancy's parents: those of the BeGECS
  // panel with a high or moderate impact below 5% (which keeps the carrier frequencies of the
  // common recessive disorders). A ClinVar pathogenic or likely pathogenic call overrides the
  // impact and frequency cut-offs, so a founder allele above 5% in some population stays in,
  // and so does a pathogenic synonymous or splice-region variant. A ClinVar benign or likely
  // benign variant is no finding: it is left out, and cannot make a gene one both carry a
  // variant in. Without a panel of that name the screen reads every gene.
  const setCarrierScreenVariants = () => {
    filters.panel_id = carrierScreeningPanelId;
    filters.impact = 'HIGH, MODERATE';
    setFrequencyCeiling('0.05');
    filters.clinvar_pathogenic_override = 'true';
    filters.exclude_clinvar = 'Benign, Likely benign';
  };

  // Every family-list preset but ClinVar review (its list is ClinVar's), and the NIPT recessive
  // view: a variant three families of the callset carry (this one and two others) is a recurrent
  // artefact of the caller and its chemistry, unless ClinVar holds it (likely) pathogenic. The
  // ClinVar P/LP override lifts it as it lifts the preset's impact, frequency and in-silico
  // cut-offs (the owner's decisions of 2026-11-28). In the NIPT recessive view this is also the
  // page's reading of the report's cohort rule: an allele 3 pregnancies of the `nipt` callset
  // carry is an unannotated common one (a paralogue, a repeat-length allele, an MNV gnomAD lists
  // as its SNVs), with or without a population frequency. The NIPT de novo and paternal views
  // read a plasma call's recurrence in the assay themselves (`max_unexplained_recurrence`).
  const leaveOutCallsetRecurrent = () => {
    filters.max_callset_families = '1';
    filters.clinvar_pathogenic_override = 'true';
  };

  if (preset === 'dominant_strict') {
    setFrequencyCeiling('0.001');
    filters.impact = 'HIGH';
    filters.canonical_only = 'true';
    filters.min_cadd = '20';
    filters.min_revel = '0.5';
    leaveOutCallsetRecurrent();
    setAffectedGenotypes(HET_GT_GROUP, { qual: '20', dp: '10', af: '0.2', ad_alt: '4' });
    setUnaffectedGenotypes(REF_GT_GROUP);
  } else if (preset === 'dominant_relaxed') {
    setFrequencyCeiling('0.01');
    filters.impact = 'HIGH, MODERATE';
    filters.canonical_only = 'true';
    filters.min_cadd = '15';
    leaveOutCallsetRecurrent();
    setAffectedGenotypes(HET_GT_GROUP, { qual: '15', dp: '8', af: '0.18', ad_alt: '3' });
    setUnaffectedGenotypes(REF_GT_GROUP);
  } else if (preset === 'nipt_de_novo') {
    // Monogenic NIPT: the de novo view (candidates in the fetal window without a
    // supported paternal call, triaged), high/moderate impact, rare in gnomAD, ClinVar
    // P/LP overriding the impact and frequency cut-offs, ClinVar benign and likely benign excluded (as the
    // small-variant page's default). The page opens on it on the Mendeliome. No genotype filters (the fetal call is
    // inferred from the cfDNA VAF) and no category tick: a candidate whose father's call
    // is too weak to tell de novo from paternal is category 7 and still a candidate.
    filters.inheritance = 'de_novo';
    filters.impact = 'HIGH, MODERATE';
    setFrequencyCeiling('0.01');
    filters.clinvar_pathogenic_override = 'true';
    filters.exclude_clinvar = 'Benign, Likely benign';
  } else if (preset === 'nipt_paternal') {
    // Monogenic NIPT: the father's alleles the fetus inherited, rare and damaging.
    filters.inheritance = 'paternal_dominant';
    filters.impact = 'HIGH, MODERATE';
    setFrequencyCeiling('0.01');
    filters.clinvar_pathogenic_override = 'true';
  } else if (preset === 'nipt_recessive') {
    // Monogenic NIPT, as the expanded carrier screen reads a couple: the genes in which both
    // parents carry a variant, and the X-linked variants of either parent. The backend's
    // recessive_at_risk view lists each gene with every carrier variant and the fetal status
    // (none, one or both inherited).
    filters.inheritance = 'recessive_at_risk';
    setCarrierScreenVariants();
    leaveOutCallsetRecurrent();
  } else if (preset === 'expanded_carrier_screening') {
    const couple = resolveCarrierScreeningCoupleMembers(members, relationships);
    if (!couple) {
      return { filters, sampleFilters };
    }
    // The genes both partners carry a variant in, and each partner's X-linked variants.
    // Without an impact filter a long-read genome holds hundreds of thousands of variants
    // below 5%: the search would stop at its candidate cap long before chrX.
    filters.expanded_carrier_screening = 'true';
    setCarrierScreenVariants();
    leaveOutCallsetRecurrent();
  } else if (preset === 'phenotype_priority') {
    // Exomiser-style: rare candidate set ranked by gene-phenotype match. gnomAD
    // <1% + H/H <=10, but ClinVar P/LP overrules the impact and frequency cut-offs (the
    // override comes with `leaveOutCallsetRecurrent`, as in the other presets); ClinVar
    // benign / likely benign excluded; affected individuals must carry the
    // variant (Hom or Het, not WT). The compound-het pairs among the results are listed by
    // gene, each at its better-ranked variant: the grouped view leaves no variant out.
    filters.prioritize = 'true';
    filters.inheritance = 'all_compound_het_grouped';
    filters.impact = 'HIGH, MODERATE';
    filters.max_gnomad_exomes_af = '0.01';
    filters.max_gnomad_genomes_af = '0.01';
    filters.max_gnomad_popmax_af = '0.01';
    filters.max_gnomad_hom_count = '10';
    filters.max_gnomad_hemi_count = '10';
    filters.exclude_clinvar = 'Benign, Likely benign';
    leaveOutCallsetRecurrent();
    // Standard proband QC: GQ/QUAL >= 20, DP >= 10, AF >= 0.2, AD alt >= 4.
    setAffectedGenotypes([...HOM_GT_GROUP, ...HET_GT_GROUP], {
      qual: '20',
      dp: '10',
      af: '0.2',
      ad_alt: '4',
    });
  } else if (preset === 'compound_het') {
    filters.inheritance = 'compound_het';
    setFrequencyCeiling('0.02');
    filters.impact = 'HIGH, MODERATE';
    filters.canonical_only = 'true';
    leaveOutCallsetRecurrent();
    setAffectedGenotypes(HET_GT_GROUP, { qual: '15', dp: '6', af: '0.18', ad_alt: '3' });
    setUnaffectedGenotypes([...REF_GT_GROUP, ...HET_GT_GROUP]);
  } else if (preset === 'recessive_hom') {
    setFrequencyCeiling('0.01');
    filters.impact = 'HIGH, MODERATE';
    filters.canonical_only = 'true';
    leaveOutCallsetRecurrent();
    setAffectedGenotypes(HOM_GT_GROUP, { qual: '20', dp: '8', af: '0.75', ad_alt: '5' });
    setPeopleGenotypes((standIn) =>
      standIn.role === 'mother' || standIn.role === 'father'
        ? { gt: [...HET_GT_GROUP], qual: '15', dp: '8' }
        : null,
    );
  } else if (preset === 'recessive_permissive') {
    filters.inheritance = 'recessive';
    setFrequencyCeiling('0.02');
    filters.impact = 'HIGH, MODERATE';
    filters.canonical_only = 'true';
    leaveOutCallsetRecurrent();
    setAffectedGenotypes([...HET_GT_GROUP, ...HOM_GT_GROUP], {
      qual: '15',
      dp: '6',
      af: '0.18',
      ad_alt: '3',
    });
    setUnaffectedGenotypes([...REF_GT_GROUP, ...HET_GT_GROUP]);
  } else if (preset === 'any_affected') {
    // Every rare coding variant the affected members carry, with the compound-het pairs among
    // them listed by gene: the grouped view leaves no variant out.
    filters.inheritance = 'all_compound_het_grouped';
    setFrequencyCeiling('0.01');
    filters.impact = 'HIGH, MODERATE';
    filters.canonical_only = 'true';
    filters.min_cadd = '15';
    leaveOutCallsetRecurrent();
    setAffectedGenotypes([...HET_GT_GROUP, ...HOM_GT_GROUP], {
      qual: '15',
      dp: '6',
      af: '0.18',
      ad_alt: '3',
    });
  } else if (preset === 'clinvar_review') {
    setFrequencyCeiling('0.01');
    filters.clinvar = 'Pathogenic';
    filters.classification = joinFilterValues(PATHOGENIC_TO_VUS_CLASSIFICATIONS);
    filters.has_notes = 'true';
    setAffectedGenotypes([...HET_GT_GROUP, ...HOM_GT_GROUP]);
  }

  return { filters, sampleFilters };
};

// The ranking's mode and order: how a search is ordered, not what it keeps.
const RANKING_MODE_KEYS: ReadonlySet<string> = new Set(['prioritize', 'rank_by']);

const countActiveFilters = (
  filters: SmallFilterState,
  sampleFilters: Record<string, SmallVariantSampleFilter>,
): number => {
  const topLevel = Object.entries(filters).reduce((sum, [key, value]) => {
    if (!value.trim()) return sum;
    // Behaviour modifiers, not narrowing filters — don't inflate the count.
    if (RANKING_MODE_KEYS.has(key) || key === 'clinvar_pathogenic_override') return sum;
    if (MULTI_VALUE_FILTER_KEYS.has(key as keyof SmallFilterState)) {
      return sum + parseCommaSeparatedValues(value).length;
    }
    return sum + 1;
  }, 0);

  const sampleLevel = Object.values(sampleFilters).reduce((sum, filter) => {
    const genotypeActive = filter.gt.length > 0 && filter.gt.length < ALL_GT_GROUPS.length ? 1 : 0;
    const thresholdActive = [filter.qual, filter.dp, filter.af, filter.ad_alt].filter(Boolean)
      .length;
    return sum + genotypeActive + thresholdActive;
  }, 0);

  return topLevel + sampleLevel;
};

// Field names of the active top-level filters — keys only, never their values, so
// no gene/region/clinical identifier leaves the client (mirrors the backend's
// keys-only query-string audit). Used to populate the `query` UI-telemetry event.
const activeFilterKeys = (filters: SmallFilterState): string[] =>
  Object.entries(filters)
    .filter(
      ([key, value]) =>
        value.trim() && !RANKING_MODE_KEYS.has(key) && key !== 'clinvar_pathogenic_override',
    )
    .map(([key]) => key);

const hasActiveSampleFilter = (filter: SmallVariantSampleFilter) => {
  if (filter.qual || filter.dp || filter.af || filter.ad_alt) return true;
  return hasNonDefaultGenotypeSelection(filter.gt, ALL_GT_GROUPS);
};

const SMALL_GT_GROUPS = { hom: HOM_GT_GROUP, het: HET_GT_GROUP, ref: REF_GT_GROUP };

// `members` is expected proband-first (the search-state hook sorts it once via
// useMemo); this intentionally does not re-sort per variant row.
export const buildCompactGenotypeSummary = (
  variant: SmallVariant,
  members: FamilyMember[],
) =>
  members
    .map((member) => {
      const genotype = variant.genotypes.find((entry) => entry.sample === member.sample_id);
      return {
        sampleId: member.sample_id,
        affected: member.affected,
        role: member.role,
        gt: genotype?.gt || '—',
      };
    })
    .filter((entry) => entry.gt !== '—');

/** The location filters that cannot be searched as written, by where they are set. */
export interface LocationProblems {
  /** The locus (from a link) and the interval list. */
  include: string[];
  /** The excluded intervals. */
  exclude: string[];
}

/**
 * The location filters that cannot be read as written. Sent on, a malformed locus was
 * searched as a gene name, and an unreadable interval was skipped, so the search covered
 * less than it asked, or read as a family without variants.
 */
export const smallVariantLocationProblems = (
  filters: Pick<SmallFilterState, 'locus' | 'intervals' | 'exclude_intervals'>,
): LocationProblems => {
  const locus = parseGeneOrRegionInput(filters.locus);
  return {
    include: [
      ...(locus?.kind === 'invalid' ? [locus.problem] : []),
      ...intervalListProblems(filters.intervals),
    ],
    exclude: intervalListProblems(filters.exclude_intervals, 'Excluded interval'),
  };
};

export const hasLocationProblems = (problems: LocationProblems | null): problems is LocationProblems =>
  Boolean(problems && problems.include.length + problems.exclude.length > 0);

// The variants one page of the small-variant list holds: what the request asks for and what
// the page count divides by.
export const SMALL_VARIANT_PAGE_SIZE = 100;

// A URL without a search of its own (the project, the page and the analysis read are not
// one): the page then opens on its default preset.
export const isFreshOpenSearch = (search: string): boolean =>
  Array.from(new URLSearchParams(search).keys()).every(
    (key) => key === 'project_id' || key === 'page' || key === ANALYSIS_PARAM || LIST_SORT_PARAMS.includes(key),
  );

export const buildSmallVariantQueryParams = (
  currentFilters: SmallFilterState,
  currentSampleFilters: Record<string, SmallVariantSampleFilter>,
  nextPage: number,
  projectId?: string,
  // The analysis the family is read for, of a family with several (`variantAnalysisOf`).
  analysis?: string | null,
  // The column the list is sorted by on the server; none for its own order.
  sort?: ListSort<SmallVariantSortColumn> | null,
) => {
  const params = new URLSearchParams({
    page: String(nextPage),
    page_size: String(SMALL_VARIANT_PAGE_SIZE),
  });

  if (projectId) {
    params.set('project_id', projectId);
  }
  withAnalysisParam(params, analysis);

  setLocationParams(params, currentFilters);
  if (currentFilters.intervals) params.set('intervals', currentFilters.intervals);
  if (currentFilters.inheritance) params.set('inheritance', currentFilters.inheritance);
  // Monogenic NIPT filters; round-trip through the URL so they survive Apply. The family
  // small-variant list's request is built without them (smallVariantListFilters).
  if (currentFilters.min_confidence) params.set('min_confidence', currentFilters.min_confidence);
  if (currentFilters.include_not_inherited === 'true') params.set('include_not_inherited', 'true');
  if (currentFilters.de_novo_priority) params.set('de_novo_priority', currentFilters.de_novo_priority);
  if (currentFilters.max_unexplained_recurrence) {
    params.set('max_unexplained_recurrence', currentFilters.max_unexplained_recurrence);
  }
  parseCommaSeparatedValues(currentFilters.category).forEach((value) => {
    params.append('category', value);
  });
  if (currentFilters.ps) params.set('ps', currentFilters.ps);
  if (currentFilters.expanded_carrier_screening === 'true') {
    params.set('expanded_carrier_screening', 'true');
  }
  if (currentFilters.type) params.set('type', currentFilters.type);
  if (currentFilters.source) params.set('source', currentFilters.source);
  if (currentFilters.transcript) params.set('transcript', currentFilters.transcript);
  parseCommaSeparatedValues(currentFilters.impact).forEach((value) => {
    params.append('impact', value);
  });
  parseCommaSeparatedValues(currentFilters.effect).forEach((value) => {
    params.append('effect', value);
  });
  parseCommaSeparatedValues(currentFilters.clinvar).forEach((value) => {
    params.append('clinvar', value);
  });
  parseCommaSeparatedValues(currentFilters.exclude_clinvar).forEach((value) => {
    params.append('exclude_clinvar', value);
  });
  // Standard on; emit explicitly so an off state survives the URL round-trip
  // (absence is treated as the default — on).
  params.set(
    'clinvar_pathogenic_override',
    currentFilters.clinvar_pathogenic_override === 'true' ? 'true' : 'false',
  );
  // Standard on: only an explicit "false" turns phenotype prioritization off.
  params.set('prioritize', currentFilters.prioritize === 'true' ? 'true' : 'false');
  // The ranking's order, sent only for a prioritised search: the combined score unless set.
  if (currentFilters.prioritize === 'true' && currentFilters.rank_by === RANK_BY_VARIANT_SCORE) {
    params.set('rank_by', RANK_BY_VARIANT_SCORE);
  }
  setListSortParams(params, sort, currentFilters.prioritize === 'true');
  if (currentFilters.require_sv_second_hit === 'true') {
    params.set('require_sv_second_hit', 'true');
  }
  parseCommaSeparatedValues(currentFilters.exclude_review_tags).forEach((value) => {
    params.append('exclude_review_tag', value);
  });
  if (currentFilters.exclude_gene) params.set('exclude_gene', currentFilters.exclude_gene);
  if (currentFilters.exclude_intervals) params.set('exclude_intervals', currentFilters.exclude_intervals);
  if (currentFilters.rsid) params.set('rsid', currentFilters.rsid);
  if (currentFilters.hgvsc) params.set('hgvsc', currentFilters.hgvsc);
  if (currentFilters.hgvsp) params.set('hgvsp', currentFilters.hgvsp);
  if (currentFilters.canonical_only === 'true') params.set('canonical_only', 'true');
  if (currentFilters.mane_only === 'true') params.set('mane_only', 'true');
  if (currentFilters.lof_only === 'true') params.set('lof_only', 'true');
  if (currentFilters.max_gnomad_af) params.set('max_gnomad_af', currentFilters.max_gnomad_af);
  if (currentFilters.max_gnomad_exomes_af) {
    params.set('max_gnomad_exomes_af', currentFilters.max_gnomad_exomes_af);
  }
  if (currentFilters.max_gnomad_genomes_af) {
    params.set('max_gnomad_genomes_af', currentFilters.max_gnomad_genomes_af);
  }
  if (currentFilters.max_gnomad_popmax_af) {
    params.set('max_gnomad_popmax_af', currentFilters.max_gnomad_popmax_af);
  }
  if (currentFilters.max_topmed_af) params.set('max_topmed_af', currentFilters.max_topmed_af);
  if (currentFilters.max_gnomad_ac) params.set('max_gnomad_ac', currentFilters.max_gnomad_ac);
  if (currentFilters.max_gnomad_hom_count) {
    params.set('max_gnomad_hom_count', currentFilters.max_gnomad_hom_count);
  }
  if (currentFilters.max_gnomad_hemi_count) {
    params.set('max_gnomad_hemi_count', currentFilters.max_gnomad_hemi_count);
  }
  if (currentFilters.max_callset_families) {
    params.set('max_callset_families', currentFilters.max_callset_families);
  }
  if (currentFilters.min_cadd) params.set('min_cadd', currentFilters.min_cadd);
  if (currentFilters.min_revel) params.set('min_revel', currentFilters.min_revel);
  if (currentFilters.min_spliceai) params.set('min_spliceai', currentFilters.min_spliceai);
  if (currentFilters.sift) params.set('sift', currentFilters.sift);
  if (currentFilters.polyphen) params.set('polyphen', currentFilters.polyphen);
  if (currentFilters.panel_id) params.set('panel_id', currentFilters.panel_id);
  if (currentFilters.pass_only === 'true') params.set('pass_only', 'true');
  if (currentFilters.has_notes === 'true') params.set('has_notes', 'true');

  parseCommaSeparatedValues(currentFilters.classification).forEach((value) => {
    params.append('classification', value);
  });
  parseCommaSeparatedValues(currentFilters.review_tags).forEach((value) => {
    params.append('review_tag', value);
  });

  Object.entries(currentSampleFilters).forEach(([sample, filter]) => {
    const { gt, qual, dp, af, ad_alt, person } = filter;
    if (hasActiveSampleFilter(filter)) {
      const scope = person ? [PERSON_SAMPLE_FILTER_SCOPE] : [];
      params.append('sample_filter', [sample, gt.join('|'), qual, dp, af, ad_alt, ...scope].join(':'));
    }
  });

  return params;
};

export const buildActiveFilterChips = (
  filters: SmallFilterState,
  members: FamilyMember[],
  sampleFilters: Record<string, SmallVariantSampleFilter>,
  relationships: SmallVariantFamily['relationships'],
): ActiveSmallFilterChip[] => {
  const chips: ActiveSmallFilterChip[] = [];
  const people = filterPeople(members, relationships);

  // Phenotype prioritization is family-aware; surface it as a removable chip
  // (it is hidden from the family-agnostic global explorer, which has no HPO).
  if (filters.prioritize === 'true' && members.length > 0) {
    chips.push({
      id: 'top:prioritize',
      label: prioritizationChipLabel(filters.rank_by),
      kind: 'top',
      key: 'prioritize',
      value: 'true',
    });
  }

  const skipDerivedLocusKeys = filters.locus
    ? new Set<keyof SmallFilterState>(['chr', 'start', 'end', 'gene'])
    : null;

  (Object.entries(filters) as [keyof SmallFilterState, string][]).forEach(([key, value]) => {
    if (!value) return;
    if (skipDerivedLocusKeys?.has(key)) return;
    // Prioritization and its order are surfaced as their own controls (and the one chip above),
    // not as removable chips of their own. (The ClinVar P/LP override modifier does get a
    // chip when on.)
    if (RANKING_MODE_KEYS.has(key)) return;
    if (MULTI_VALUE_FILTER_KEYS.has(key)) {
      parseCommaSeparatedValues(value).forEach((entry) => {
        chips.push({
          id: `top:${key}:${entry}`,
          label: `${SMALL_FILTER_LABELS[key]}: ${entry}`,
          kind: 'top',
          key,
          value: entry,
        });
      });
      return;
    }
    if (key === 'gene') {
      const genes = value
        .split(/\s|,|;/)
        .map((entry) => entry.trim())
        .filter(Boolean);
      chips.push({
        id: `top:${key}`,
        label: `${SMALL_FILTER_LABELS[key]}: ${genes.length} gene${genes.length === 1 ? '' : 's'}`,
        kind: 'top',
        key,
        value,
      });
      return;
    }
    if (key === 'intervals' || key === 'exclude_intervals') {
      const intervals = value
        .split(/\n|;/)
        .map((entry) => entry.trim())
        .filter(Boolean);
      chips.push({
        id: `top:${key}`,
        label: `${SMALL_FILTER_LABELS[key]}: ${intervals.length} interval${intervals.length === 1 ? '' : 's'}`,
        kind: 'top',
        key,
        value,
      });
      return;
    }
    if (key === 'inheritance') {
      chips.push({
        id: `top:${key}`,
        label: `${SMALL_FILTER_LABELS[key]}: ${inheritanceLabel(value)}`,
        kind: 'top',
        key,
        value,
      });
      return;
    }
    chips.push({
      id: `top:${key}`,
      label:
        value === 'true'
          ? SMALL_FILTER_LABELS[key]
          : `${SMALL_FILTER_LABELS[key]}: ${value}`,
      kind: 'top',
      key,
      value,
    });
  });

  members.forEach((member) => {
    const filter = sampleFilters[member.sample_id];
    if (!filter) return;
    // A filter of the person names every sample that may meet it.
    const samples = filter.person ? personSamples(people, member.sample_id) : [member.sample_id];
    const who = samples.length > 1 ? `Any of ${samples.join(', ')}` : member.sample_id;

    if (hasNonDefaultGenotypeSelection(filter.gt, ALL_GT_GROUPS)) {
      chips.push({
        id: `sample:${member.sample_id}:gt`,
        label: `${who}: ${describeGenotypeSelection(filter.gt, SMALL_GT_GROUPS)}`,
        kind: 'sample-gt',
        sample: member.sample_id,
      });
    }

    SAMPLE_THRESHOLD_FIELDS.forEach((field) => {
      const label = SAMPLE_FIELD_LABELS[field];
      const value = filter[field];
      if (!value) return;
      chips.push({
        id: `sample:${member.sample_id}:${field}`,
        label: `${who} ${label} ${value}`,
        kind: 'sample-field',
        sample: member.sample_id,
        field,
      });
    });
  });

  return chips;
};

export const serializePresetFilters = (filters: SmallFilterState): Record<string, unknown> =>
  Object.fromEntries(
    (Object.entries(filters) as [keyof SmallFilterState, string][])
      .filter(([, value]) => value.trim())
      .map(([key, value]) => {
        if (MULTI_VALUE_FILTER_KEYS.has(key)) {
          return [key, parseCommaSeparatedValues(value)];
        }
        if (BOOLEAN_PRESET_FILTER_KEYS.has(key)) {
          return [key, value === 'true'];
        }
        return [key, value];
      }),
  );

export const deserializePresetFilters = (
  filters: Record<string, unknown> | undefined,
): SmallFilterState => {
  const nextFilters = createEmptySmallFilters();
  if (!filters) return nextFilters;
  (Object.keys(nextFilters) as (keyof SmallFilterState)[]).forEach((key) => {
    nextFilters[key] = normalizeStoredFilterValue(key, filters[key]);
  });
  return nextFilters;
};

export const buildSampleTemplatesForPreset = (
  members: FamilyMember[],
  sampleFilters: Record<string, SmallVariantSampleFilter>,
) => {
  const templates: Record<string, SmallVariantSampleFilter> = {};
  const activeMembers = members.filter((member) =>
    hasActiveSampleFilter(sampleFilters[member.sample_id]),
  );

  if (!activeMembers.length) {
    return templates;
  }

  let sharedTemplate: SmallVariantSampleFilter | null = null;
  if (activeMembers.length === members.length) {
    const firstFilter = sampleFilters[members[0].sample_id];
    if (firstFilter && members.every((member) => sampleFiltersEqual(sampleFilters[member.sample_id], firstFilter))) {
      sharedTemplate = cloneSingleSampleFilter(firstFilter);
      templates.all = sharedTemplate;
    }
  }

  activeMembers.forEach((member) => {
    const filter = sampleFilters[member.sample_id];
    if (!filter) return;
    if (sharedTemplate && sampleFiltersEqual(filter, sharedTemplate)) {
      return;
    }

    const normalizedFilter = cloneSingleSampleFilter(filter);
    const templateKeys = [`role:${member.role}`, member.affected ? 'status:affected' : 'status:unaffected'];
    if (member.role === 'proband') {
      templateKeys.push('proband');
    }

    templateKeys.forEach((templateKey) => {
      if (!templates[templateKey]) {
        templates[templateKey] = normalizedFilter;
      }
    });
  });

  return templates;
};

/**
 * A saved preset's filter of each member: the templates of the member's person, read off its
 * stand-in and placed as the presets place genotypes (smallVariantPeople.ts), then the member's
 * own saved filter.
 */
export const resolveSampleFiltersFromPreset = (
  preset: SmallVariantFilterPreset,
  members: FamilyMember[],
  relationships: SmallVariantFamily['relationships'],
) => {
  const exactFilters = normalizeStoredSampleFilterMap(preset.sample_filters);
  const templateFilters = normalizeStoredSampleFilterMap(preset.sample_templates);
  const templateKeysOf = (standIn: FamilyMember) =>
    [
      'all',
      standIn.affected ? 'status:affected' : 'status:unaffected',
      `role:${standIn.role}`,
      standIn.role,
      standIn.role === 'proband' ? 'proband' : null,
    ].filter((value): value is string => Boolean(value));

  return Object.fromEntries(
    placePersonRequirements(filterPeople(members, relationships), templateKeysOf).map(
      ({ sample, value: templateKeys, person }) => {
        const fromTemplates = (templateKeys ?? []).reduce(
          (filter, templateKey) => mergePresetSampleFilter(filter, templateFilters[templateKey]),
          cloneSingleSampleFilter(),
        );
        // Whether a filter is the person's is this family's to say: a template's scope is not read.
        return [sample, mergePresetSampleFilter({ ...fromTemplates, person }, exactFilters[sample])];
      },
    ),
  );
};

type UseSmallVariantSearchStateArgs = {
  family?: SmallVariantFamily;
  locationSearch: string;
  navigate: NavigateFunction;
  resolvedProjectId?: string;
  // The Mendeliome panel id, used to scope the default (fresh-open) search.
  mendeliomePanelId?: string;
  // The id of the panel the Expanded carrier screening preset scopes its screen to
  // (CARRIER_SCREENING_PANEL_NAME); without one the preset sets no panel.
  carrierScreeningPanelId?: string;
  // Whether the panels query has settled, so the default can include the panel.
  panelsLoaded?: boolean;
  // The preset a fresh open (no search in the URL) applies; null opens unfiltered. The
  // monogenic NIPT page opens on its De novo preset: the Phenotype-priority preset's
  // genotype and phenotype filters do not apply to cfDNA.
  freshOpenPreset?: SmallPreset | null;
};

export const useSmallVariantSearchState = ({
  family,
  locationSearch,
  navigate,
  resolvedProjectId,
  mendeliomePanelId,
  carrierScreeningPanelId,
  panelsLoaded = true,
  freshOpenPreset = 'phenotype_priority',
}: UseSmallVariantSearchStateArgs) => {
  const emptyFilters = useMemo(() => createEmptySmallFilters(), []);
  const members = useMemo(
    () => sortFamilyMembersProbandFirst(family?.members || []),
    [family?.members],
  );
  const relationships = useMemo(() => family?.relationships ?? [], [family?.relationships]);

  const [filters, setFilters] = useState(emptyFilters);
  const [draftFilters, setDraftFilters] = useState(emptyFilters);
  // Draft location filters that cannot be read, named under their fields instead of
  // searched.
  const [draftLocationProblems, setDraftLocationProblems] = useState<LocationProblems | null>(null);
  const [sampleFilters, setSampleFilters] = useState<Record<string, SmallVariantSampleFilter>>({});
  const [sampleDraftFilters, setSampleDraftFilters] = useState<Record<
    string,
    SmallVariantSampleFilter
  >>({});
  const [page, setPage] = useState(1);
  const [sort, setSort] = useState<ListSort<SmallVariantSortColumn> | null>(null);
  // Whether the filters were set from the URL or the fresh-open default; a search sent
  // before that runs unfiltered.
  const [searchReady, setSearchReady] = useState(false);
  const urlProjectId = useMemo(
    () => new URLSearchParams(locationSearch).get('project_id') || undefined,
    [locationSearch],
  );
  const queryProjectId = resolvedProjectId || urlProjectId;
  // The analysis a family with several analyses with small variants is read for: each is read
  // on its own, its list, counts and reviews its own (the owner's decision of 2026-11-20).
  const analyses = useMemo(() => smallVariantAnalyses(family?.metadata), [family?.metadata]);
  const analysis = useMemo(
    () => variantAnalysisOf(family?.metadata, locationSearch),
    [family?.metadata, locationSearch],
  );

  // Apply the fresh-open default (Phenotype-priority preset + Mendeliome panel) once
  // per family — keyed by the member set, since the family object has no stable id.
  const familyKey = useMemo(() => members.map((member) => member.sample_id).join('|'), [members]);
  const defaultInitKeyRef = useRef<string | null>(null);

  useEffect(() => {
    if (!family) return;

    const params = new URLSearchParams(locationSearch);
    // No deep-linked search: default the page to the Phenotype-priority preset scoped
    // to the Mendeliome panel. Wait for the panels query to settle so the panel is
    // included, and apply only once per family (so a later Clear stays cleared).
    if (isFreshOpenSearch(locationSearch)) {
      if (!panelsLoaded || defaultInitKeyRef.current === familyKey) return;
      defaultInitKeyRef.current = familyKey;
      const presetState =
        members.length && freshOpenPreset
          ? buildPresetState(freshOpenPreset, members, relationships)
          : {
              filters: createEmptySmallFilters(),
              sampleFilters: buildDefaultSampleFilters(family.members),
            };
      const defaultFilters: SmallFilterState = {
        ...presetState.filters,
        panel_id: freshOpenPreset ? (mendeliomePanelId ?? '') : '',
      };
      setFilters(defaultFilters);
      setDraftFilters(defaultFilters);
      setSampleFilters(cloneSampleFilters(presetState.sampleFilters));
      setSampleDraftFilters(cloneSampleFilters(presetState.sampleFilters));
      setPage(1);
      setSort(readListSort(params, SMALL_VARIANT_SORT_COLUMNS));
      setSearchReady(true);
      return;
    }
    // An explicit search counts as initialised, so Clear/Reset won't re-default.
    defaultInitKeyRef.current = familyKey;

    const initialFilters = { ...emptyFilters };
    (Object.keys(initialFilters) as (keyof SmallFilterState)[]).forEach((key) => {
      if (
        key === 'impact' ||
        key === 'effect' ||
        key === 'clinvar' ||
        key === 'exclude_clinvar' ||
        key === 'category'
      ) {
        initialFilters[key] = joinFilterValues(params.getAll(key));
        return;
      }
      if (key === 'classification') {
        initialFilters.classification = joinFilterValues(params.getAll('classification'));
        return;
      }
      if (key === 'review_tags') {
        initialFilters.review_tags = joinFilterValues(params.getAll('review_tag'));
        return;
      }
      if (key === 'exclude_review_tags') {
        initialFilters.exclude_review_tags = joinFilterValues(params.getAll('exclude_review_tag'));
        return;
      }
      if (key === 'has_notes') {
        initialFilters.has_notes = params.get('has_notes') === 'true' ? 'true' : '';
        return;
      }
      if (key === 'expanded_carrier_screening') {
        initialFilters.expanded_carrier_screening =
          params.get('expanded_carrier_screening') === 'true' ? 'true' : '';
        return;
      }
      if (key === 'prioritize') {
        // Standard on: only an explicit "false" turns it off; absence keeps the default.
        initialFilters.prioritize =
          params.get('prioritize') === 'false' ? '' : 'true';
        return;
      }
      if (key === 'rank_by') {
        initialFilters.rank_by = readRankBy(params.get('rank_by'));
        return;
      }
      if (key === 'clinvar_pathogenic_override') {
        // Standard on: only an explicit "false" turns it off; absence keeps the default.
        initialFilters.clinvar_pathogenic_override =
          params.get('clinvar_pathogenic_override') === 'false' ? '' : 'true';
        return;
      }
      const value = params.get(key);
      if (value !== null) initialFilters[key] = value;
    });
    if (initialFilters.locus) {
      initialFilters.chr = '';
      initialFilters.start = '';
      initialFilters.end = '';
      initialFilters.gene = '';
    }

    const pageParam = params.get('page');
    const parsedPage = pageParam ? Math.max(1, parseInt(pageParam, 10) || 1) : 1;

    const initialSampleFilters = buildDefaultSampleFilters(family.members);
    params.getAll('sample_filter').forEach((entry) => {
      const parts = entry.split(':');
      const sample = parts[0];
      if (!sample || !Object.prototype.hasOwnProperty.call(initialSampleFilters, sample)) return;
      initialSampleFilters[sample] = {
        gt: parseSerializedGenotypeSelection(entry, initialSampleFilters[sample].gt),
        qual: parts[2] ?? '',
        dp: parts[3] ?? '',
        af: parts[4] ?? '',
        ad_alt: parts[5] ?? '',
        person: parts[6] === PERSON_SAMPLE_FILTER_SCOPE,
      };
    });

    setFilters(initialFilters);
    setDraftFilters(initialFilters);
    setSampleFilters(cloneSampleFilters(initialSampleFilters));
    setSampleDraftFilters(cloneSampleFilters(initialSampleFilters));
    setPage(parsedPage);
    setSort(readListSort(params, SMALL_VARIANT_SORT_COLUMNS));
    setSearchReady(true);
  }, [
    emptyFilters,
    family,
    freshOpenPreset,
    locationSearch,
    members,
    familyKey,
    mendeliomePanelId,
    panelsLoaded,
    relationships,
  ]);

  const applySearchState = (
    nextFilters: SmallFilterState,
    nextSampleFilters: Record<string, SmallVariantSampleFilter>,
    nextPage: number,
    nextSort: ListSort<SmallVariantSortColumn> | null = sort,
  ) => {
    setDraftFilters(nextFilters);
    setFilters(nextFilters);
    setSampleDraftFilters(cloneSampleFilters(nextSampleFilters));
    setSampleFilters(cloneSampleFilters(nextSampleFilters));
    setPage(nextPage);
    setSort(nextSort);
    navigate({
      search: buildSmallVariantQueryParams(
        nextFilters,
        nextSampleFilters,
        nextPage,
        queryProjectId,
        analysis,
        nextSort,
      ).toString(),
    });
  };

  // Read another of the family's analyses: the filters stay, the list starts on its first page.
  const selectAnalysis = (next: string) => {
    setPage(1);
    navigate({
      search: buildSmallVariantQueryParams(filters, sampleFilters, 1, queryProjectId, next, sort).toString(),
    });
  };

  // Sort the list by `column` on the server, from its first page.
  const sortBy = (column: SmallVariantSortColumn) => {
    applySearchState(filters, sampleFilters, 1, nextListSort(sort, column));
  };

  const setDraftFilterValue = (name: keyof SmallFilterState, value: string) => {
    setDraftFilters((prev) => ({ ...prev, [name]: value }));
  };

  const toggleDraftFilterListValue = (
    key: Extract<
      keyof SmallFilterState,
      | 'impact'
      | 'effect'
      | 'clinvar'
      | 'exclude_clinvar'
      | 'exclude_review_tags'
      | 'classification'
      | 'review_tags'
      | 'category'
    >,
    value: string,
  ) => {
    setDraftFilters((prev) => {
      const current = new Set(parseCommaSeparatedValues(prev[key]));
      if (current.has(value)) {
        current.delete(value);
      } else {
        current.add(value);
      }
      return { ...prev, [key]: joinFilterValues(current) };
    });
  };

  const handleSampleFieldChange = (sample: string, field: SampleThresholdField, value: string) => {
    setSampleDraftFilters((prev) => ({
      ...prev,
      [sample]: { ...prev[sample], [field]: value },
    }));
  };

  // Whether any sample of the member's person may meet the member's filter.
  const handlePersonScopeChange = (sample: string, person: boolean) => {
    setSampleDraftFilters((prev) => ({ ...prev, [sample]: { ...prev[sample], person } }));
  };

  const handleGtToggle = (sample: string, group: string, checked: boolean) => {
    setSampleDraftFilters((prev) => {
      const current = prev[sample]?.gt ?? [];
      const next = new Set(current);
      const groupValues =
        group === 'hom-group'
          ? HOM_GT_GROUP
          : group === 'het-group'
            ? HET_GT_GROUP
            : REF_GT_GROUP;

      if (checked) {
        groupValues.forEach((gt) => next.add(gt));
      } else {
        groupValues.forEach((gt) => next.delete(gt));
      }

      return {
        ...prev,
        [sample]: { ...prev[sample], gt: Array.from(next) },
      };
    });
  };

  const applyPreset = (preset: SmallPreset) => {
    if (!members.length) return;
    const presetState = buildPresetState(preset, members, relationships, carrierScreeningPanelId);
    setDraftFilters(presetState.filters);
    setSampleDraftFilters(cloneSampleFilters(presetState.sampleFilters));
  };

  const applySavedPreset = (preset: SmallVariantFilterPreset) => {
    if (!members.length) return;
    const nextFilters = deserializePresetFilters(preset.filters);
    const nextSampleFilters = resolveSampleFiltersFromPreset(preset, members, relationships);
    // Populate the draft only; the single "Apply filters" button runs the search.
    setDraftFilters(nextFilters);
    setSampleDraftFilters(cloneSampleFilters(nextSampleFilters));
  };

  // Record the deliberate variant query (the substantive search intent) in the UI
  // telemetry. Keys/counts only — no filter values — so it stays PHI-free.
  const logSearch = (
    searchFilters: SmallFilterState,
    searchSampleFilters: Record<string, SmallVariantSampleFilter>,
  ) => {
    logUiEvent({
      event_type: 'query',
      category: 'small-variant-filter',
      detail: {
        // A comma-separated string: the event store keeps scalars only, and stored an
        // array as the placeholder "[list]".
        filter_keys: activeFilterKeys(searchFilters).join(','),
        active_filter_count: countActiveFilters(searchFilters, searchSampleFilters),
      },
    });
  };

  const handleApply = (event: FormEvent) => {
    event.preventDefault();
    const locationProblems = smallVariantLocationProblems(draftFilters);
    if (hasLocationProblems(locationProblems)) {
      setDraftLocationProblems(locationProblems);
      return;
    }
    setDraftLocationProblems(null);
    const nextSampleFilters = cloneSampleFilters(sampleDraftFilters);
    logSearch(draftFilters, nextSampleFilters);
    applySearchState(draftFilters, nextSampleFilters, 1);
  };

  // Search on these filters at once, every per-sample filter at its default: a page's own
  // quick view, such as the NIPT page's "Show reported". Logged as "Apply filters" is.
  const runSearch = (nextFilters: SmallFilterState) => {
    if (!family) return;
    setDraftLocationProblems(null);
    const nextSampleFilters = buildDefaultSampleFilters(family.members);
    logSearch(nextFilters, nextSampleFilters);
    applySearchState(nextFilters, nextSampleFilters, 1);
  };

  const handleReset = () => {
    if (!family) return;
    setDraftLocationProblems(null);
    const resetSampleFilters = buildDefaultSampleFilters(family.members);
    setDraftFilters(emptyFilters);
    setFilters(emptyFilters);
    setSampleDraftFilters(cloneSampleFilters(resetSampleFilters));
    setSampleFilters(cloneSampleFilters(resetSampleFilters));
    setPage(1);
    navigate({
      search:
        queryProjectId || analysis
          ? buildSmallVariantQueryParams(
              emptyFilters,
              resetSampleFilters,
              1,
              queryProjectId,
              analysis,
            ).toString()
          : '',
    });
  };

  // The family small-variant list's count and request: what it applies, never a NIPT list's own
  // filter a saved search or a link carries. The URL keeps them. The
  // NIPT page, which shares this state, counts and requests its own way.
  const listFilters = useMemo(() => smallVariantListFilters(filters), [filters]);

  const activeFilterCount = useMemo(
    () => countActiveFilters(listFilters, sampleFilters),
    [listFilters, sampleFilters],
  );

  const activeFilterChips = useMemo(
    () => buildActiveFilterChips(filters, members, sampleFilters, relationships),
    [filters, members, sampleFilters, relationships],
  );

  const removeActiveFilterChip = (chip: ActiveSmallFilterChip) => {
    const nextFilters = { ...filters };
    const nextSampleFilters = cloneSampleFilters(sampleFilters);

    if (chip.kind === 'top') {
      if (MULTI_VALUE_FILTER_KEYS.has(chip.key) && chip.value) {
        nextFilters[chip.key] = joinFilterValues(
          parseCommaSeparatedValues(nextFilters[chip.key]).filter((value) => value !== chip.value),
        );
      } else {
        nextFilters[chip.key] = '';
      }
      if (chip.key === 'locus') {
        nextFilters.chr = '';
        nextFilters.start = '';
        nextFilters.end = '';
        nextFilters.gene = '';
      }
    } else if (chip.kind === 'sample-gt') {
      nextSampleFilters[chip.sample] = {
        ...nextSampleFilters[chip.sample],
        gt: [...ALL_GT_GROUPS],
      };
    } else {
      nextSampleFilters[chip.sample] = {
        ...nextSampleFilters[chip.sample],
        [chip.field]: '',
      };
    }

    applySearchState(nextFilters, nextSampleFilters, 1);
  };

  const requestQueryString = useMemo(
    () => buildSmallVariantQueryParams(listFilters, sampleFilters, page, queryProjectId, analysis, sort).toString(),
    [listFilters, sampleFilters, page, queryProjectId, analysis, sort],
  );

  const goToPage = (nextPage: number) => {
    applySearchState(filters, sampleFilters, nextPage);
  };

  return {
    activeFilterChips,
    activeFilterCount,
    analyses,
    analysis,
    applyPreset,
    applySavedPreset,
    draftFilters,
    filters,
    goToPage,
    handleApply,
    draftLocationProblems,
    handleGtToggle,
    handlePersonScopeChange,
    handleReset,
    handleSampleFieldChange,
    members,
    relationships,
    page,
    removeActiveFilterChip,
    requestQueryString,
    runSearch,
    sort,
    sortBy,
    selectAnalysis,
    sampleDraftFilters,
    sampleFilters,
    searchReady,
    setDraftFilterValue,
    toggleDraftFilterListValue,
  };
};

export const buildPresetPayload = ({
  filters,
  members,
  sampleFilters,
}: {
  filters: SmallFilterState;
  members: FamilyMember[];
  sampleFilters: Record<string, SmallVariantSampleFilter>;
}) => {
  const activeSampleFilters = Object.fromEntries(
    Object.entries(sampleFilters)
      .filter(([, filter]) => hasActiveSampleFilter(filter))
      .map(([sample, filter]) => [sample, cloneSingleSampleFilter(filter)]),
  );

  return {
    filters: serializePresetFilters(filters),
    sample_filters: activeSampleFilters,
    sample_templates: buildSampleTemplatesForPreset(members, sampleFilters),
  };
};

export const countPresetRules = (preset: Pick<SmallVariantFilterPreset, 'filters' | 'sample_filters' | 'sample_templates'>) => {
  const filterCount = Object.keys(preset.filters || {}).length;
  const sampleCount = Object.keys(preset.sample_filters || {}).length;
  // A template is a rule when it holds a filter, as a small-variant preset's do. An SV preset
  // keeps each member's role there (`buildStructuralPresetPayload`), which filters nothing: it
  // counted one rule per member.
  const templateCount = Object.values(preset.sample_templates || {}).filter(
    (template) => template !== null && typeof template === 'object',
  ).length;
  return filterCount + sampleCount + templateCount;
};

export const getTagDefinitionMap = (tags: SmallVariantTagDefinition[]) =>
  Object.fromEntries(tags.map((tag) => [tag.key, tag]));

export const sortTagDefinitions = (tags: SmallVariantTagDefinition[]) =>
  [...tags].sort((left, right) => {
    const groupOrder = ['collaboration', 'classification', 'custom'];
    const groupDiff =
      groupOrder.indexOf(left.group) - groupOrder.indexOf(right.group);
    if (groupDiff !== 0) return groupDiff;
    if (left.sort_order !== right.sort_order) return left.sort_order - right.sort_order;
    return left.label.localeCompare(right.label, undefined, { sensitivity: 'base' });
  });

export const normalizeTagKeys = (keys: Iterable<string>) =>
  Array.from(new Set(Array.from(keys).map((key) => key.trim()).filter(Boolean))).sort((a, b) =>
    a.localeCompare(b),
  );

/**
 * The tags a review or a filter may add. A deleted custom tag is listed (inactive) only so
 * the reviews that still hold it can show it, never offered.
 */
export const addableTagDefinitions = (tags: SmallVariantTagDefinition[]) =>
  tags.filter((tag) => tag.is_active !== false);

/** A tag's label as a review shows it: a deleted tag is marked, it can no longer be added. */
export const tagDefinitionLabel = (tag: SmallVariantTagDefinition) => reviewTagLabel(tag, tag.key);

/**
 * Options for the tag keys a review or a filter holds that the offered options leave out: a
 * deleted tag, or a key the tag list does not hold. They are listed so they can be unticked;
 * the save keeps a tag the review holds, but adds none of these. While the tag list loads
 * (it is empty: a loaded one always holds the built-in tags) there are none.
 */
export const heldTagOptions = (
  heldKeys: Iterable<string>,
  tags: SmallVariantTagDefinition[],
  offeredKeys: Iterable<string>,
) => {
  if (!tags.length) return [];
  const offered = new Set(offeredKeys);
  const byKey = getTagDefinitionMap(tags);
  return normalizeTagKeys(heldKeys)
    .filter((key) => !offered.has(key))
    .map((key) => ({ value: key, label: byKey[key] ? tagDefinitionLabel(byKey[key]) : key }));
};

// A classification stored as the bare class word ("Pathogenic", "VUS") rather than the class
// label the review dialog writes: the review API takes free text, so any client can store
// one. It reads as the class it names, in the live lists and in a signed version's SVs alike.
const CLASS_WORD_TAG_KEYS: Record<string, string> = {
  pathogenic: 'acmg_class_5',
  'likely pathogenic': 'acmg_class_4',
  vus: 'acmg_class_3',
  'likely benign': 'acmg_class_2',
  benign: 'acmg_class_1',
};

export const getClassificationTagKeyFromClassification = (value?: string | null) => {
  const normalized = value?.trim().toLowerCase() || '';
  if (!normalized) return '';
  return CLASS_WORD_TAG_KEYS[normalized] || '';
};

export const getClassificationTagKeyFromTags = (tags: Iterable<string>) =>
  ACMG_CLASSIFICATION_TAG_KEYS.find((key) => Array.from(tags).includes(key)) || '';

export const getClassificationLabelFromTagKey = (tagKey?: string | null) =>
  (tagKey ? ACMG_CLASSIFICATION_LABELS[tagKey] : '') || '';

/**
 * The ACMG class tag of the class a review shows (normalizeReviewClassification): the class a
 * bare class word in its text names, else its most severe class tag. '' when it shows its text
 * as stored, or nothing. A VUS tier or *Secondary finding* is no class tag.
 */
export const getReviewClassTagKey = (value?: string | null, tags?: Iterable<string> | null) =>
  getClassificationTagKeyFromClassification(value) || (tags ? getClassificationTagKeyFromTags(tags) : '');

/**
 * The class a review shows, the one rule of every page that shows a small-variant review's
 * class and of both classification filters: a bare class word in the text
 * ("VUS") as that class's label, else the most severe ACMG class tag's label, else the text as
 * stored, trimmed. The server's review_class_label (review_pg_utils.py) reads a review alike;
 * both read the cases of __tests__/fixtures/review-class-cases.json.
 */
export const normalizeReviewClassification = (value?: string | null, tags?: Iterable<string> | null) => {
  const tagKey = getReviewClassTagKey(value, tags);
  return tagKey ? getClassificationLabelFromTagKey(tagKey) : value?.trim() || '';
};

export const mergePresetSampleFilter = (
  base: SmallVariantSampleFilter,
  override: Partial<SmallVariantSampleFilter> | null | undefined,
) => {
  const merged = cloneSingleSampleFilter(base);
  if (!override) return merged;
  if (override.gt?.length) merged.gt = [...override.gt];
  SAMPLE_THRESHOLD_FIELDS.forEach((field) => {
    const nextValue = override[field];
    if (typeof nextValue === 'string') merged[field] = nextValue;
  });
  if (typeof override.person === 'boolean') merged.person = override.person;
  return merged;
};

export type SmallVariantSearchState = ReturnType<typeof useSmallVariantSearchState>;
