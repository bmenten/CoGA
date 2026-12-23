// The chips of the applied small-variant filters, and which filters a list applies: the family
// list and the NIPT list each leave some out, and say so.

import {
  describeGenotypeSelection,
  hasNonDefaultGenotypeSelection,
  parseCommaSeparatedValues,
} from '../../lib/sampleFilterState';
import {
  ALL_GT_GROUPS,
  HET_GT_GROUP,
  HOM_GT_GROUP,
  MULTI_VALUE_FILTER_KEYS,
  RANKING_MODE_KEYS,
  REF_GT_GROUP,
  SAMPLE_FIELD_LABELS,
  SAMPLE_THRESHOLD_FIELDS,
} from './smallVariantFilterState';
import {
  inheritanceLabel,
  isNiptInheritanceView,
  smallVariantInheritanceMode,
} from './smallVariantInheritance';
import { filterPeople, personSamples } from './smallVariantPeople';
import type {
  ActiveSmallFilterChip,
  FamilyMember,
  SmallFilterState,
  SmallVariantFamily,
  SmallVariantSampleFilter,
} from './smallVariantTypes';
import { prioritizationChipLabel } from './variantFilterFormUtils';

/**
 * Filters of the shared form that the NIPT variant list does not apply: of the review
 * filters it takes the review tags and the excluded tags, as the small-variant list does,
 * but not the classification or the saved notes; nor the family-aware ones (phenotype
 * prioritization, expanded carrier screening, the SV second hit, the callers' FILTER, the splice
 * rescue) or a link's raw locus. The form offers them no control. A saved search made on the
 * small-variant list, or a link, can still carry them: the NIPT page shows no chip for them
 * (`niptAppliesFilterChip`).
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
  'keep_spliceai',
]);

/**
 * Whether the NIPT variant list applies the filter a chip names: one it sends, and no
 * per-sample genotype or quality filter, none of which it sends, nor an inheritance
 * mode that is not one of its views.
 */
export const niptAppliesFilterChip = (chip: ActiveSmallFilterChip): boolean =>
  chip.kind === 'top' &&
  !NIPT_UNSUPPORTED_FILTERS.has(chip.key) &&
  (chip.key !== 'inheritance' || isNiptInheritanceView(chip.value ?? ''));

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
  keep_spliceai: 'splice-rescue',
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
  keep_spliceai: 'Splice rescue, SpliceAI from',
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

const SMALL_GT_GROUPS = { hom: HOM_GT_GROUP, het: HET_GT_GROUP, ref: REF_GT_GROUP };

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
