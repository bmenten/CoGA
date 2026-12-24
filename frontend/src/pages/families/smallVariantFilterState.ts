// The small-variant filter state: the genotype groups, each member's filter, the filters with
// nothing set, how many filters a search sets, the location problems, and the query a search
// sends.

import { withAnalysisParam } from '../../lib/familyAnalyses';
import {
  hasNonDefaultGenotypeSelection,
  parseCommaSeparatedValues,
} from '../../lib/sampleFilterState';
import { intervalListProblems, parseGeneOrRegionInput } from '../../lib/variantSearch';
import type {
  FamilyMember,
  SampleThresholdField,
  SmallFilterState,
  SmallVariantSampleFilter,
} from './smallVariantTypes';
import { RANK_BY_VARIANT_SCORE, setLocationParams } from './variantFilterFormUtils';
import { type ListSort, setListSortParams, type SmallVariantSortColumn } from './variantListSort';

export const HOM_GT_GROUP = ['1/1', '1|1'];

export const HET_GT_GROUP = ['0/1', '1/0', '0|1', '1|0'];

export const REF_GT_GROUP = ['0/0', '0|0', './.', 'absent'];

export const ALL_GT_GROUPS = [...HOM_GT_GROUP, ...HET_GT_GROUP, ...REF_GT_GROUP];

export const SAMPLE_FIELD_LABELS: Record<SampleThresholdField, string> = {
  qual: 'QUAL',
  dp: 'DP',
  af: 'AF',
  ad_alt: 'AD alt',
};
export const SAMPLE_THRESHOLD_FIELDS = Object.keys(SAMPLE_FIELD_LABELS) as SampleThresholdField[];
// The sample filter's last part when any sample of the member's person may meet it.
export const PERSON_SAMPLE_FILTER_SCOPE = 'person';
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

export const cloneSingleSampleFilter = (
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
  keep_spliceai: '',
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
export const buildDefaultSampleFilters = (
  members: Pick<FamilyMember, 'sample_id'>[],
): Record<string, SmallVariantSampleFilter> =>
  Object.fromEntries(members.map((member) => [member.sample_id, cloneSingleSampleFilter()]));
export const cloneSampleFilters = (filters: Record<string, SmallVariantSampleFilter>) =>
  Object.fromEntries(
    Object.entries(filters).map(([sample, filter]) => [sample, cloneSingleSampleFilter(filter)]),
  );

// The ranking's mode and order: how a search is ordered, not what it keeps.
export const RANKING_MODE_KEYS: ReadonlySet<string> = new Set(['prioritize', 'rank_by']);
// What changes how the filters read but narrows nothing by itself: no filter in the counts.
const MODIFIER_KEYS: ReadonlySet<string> = new Set([
  ...RANKING_MODE_KEYS,
  'clinvar_pathogenic_override',
  'keep_spliceai',
]);
export const countActiveFilters = (
  filters: SmallFilterState,
  sampleFilters: Record<string, SmallVariantSampleFilter>,
): number => {
  const topLevel = Object.entries(filters).reduce((sum, [key, value]) => {
    if (!value.trim()) return sum;
    if (MODIFIER_KEYS.has(key)) return sum;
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
export const activeFilterKeys = (filters: SmallFilterState): string[] =>
  Object.entries(filters)
    .filter(
      ([key, value]) =>
        value.trim() && !MODIFIER_KEYS.has(key),
    )
    .map(([key]) => key);
export const hasActiveSampleFilter = (filter: SmallVariantSampleFilter) => {
  if (filter.qual || filter.dp || filter.af || filter.ad_alt) return true;
  return hasNonDefaultGenotypeSelection(filter.gt, ALL_GT_GROUPS);
};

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
  if (currentFilters.keep_spliceai) params.set('keep_spliceai', currentFilters.keep_spliceai);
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
