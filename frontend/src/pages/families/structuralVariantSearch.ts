import {
  analysisQuery,
  structuralVariantAnalyses,
  structuralVariantAnalysisOf,
  withAnalysisParam,
} from '../../lib/familyAnalyses';
import { useCallback, useMemo } from 'react';
import type { NavigateFunction } from 'react-router';
import type {
  GenotypeOut,
  StructuralVariantFilterPresetOut,
  StructuralVariantReviewUpdate,
  VariantOut,
  VariantPage,
} from '../../lib/apiSchema.generated';
import type { ApiFamilyMember, ApiFamilyRecord } from '../../lib/apiTypes';
import { sortFamilyMembersProbandFirst } from '../../lib/familyMembers';
import { parseGeneOrRegionInput } from '../../lib/variantSearch';
import {
  describeGenotypeSelection,
  hasNonDefaultGenotypeSelection,
  joinFilterValues,
  parseCommaSeparatedValues,
  parseSerializedGenotypeSelection,
} from '../../lib/sampleFilterState';
import type {
  CnvAcmgReviewPayload,
  GenePanel,
  SmallVariantReview,
  SmallVariantReviewSavePayload,
  SmallVariantTagDefinition,
} from './smallVariantTypes';
import { RANK_BY_VARIANT_SCORE, readRankBy, setLocationParams } from './variantFilterFormUtils';
import { useDraftFilterSearch, type FilterSearch, type GtGroupId } from './useDraftFilterSearch';
import { isPgt } from './familyDataPresence';
import {
  STRUCTURAL_VARIANT_SORT_COLUMNS,
  setListSortParams,
  type ListSort,
  type StructuralVariantSortColumn,
} from './variantListSort';

export type StructuralVariantGenotype = GenotypeOut;

// An SV as the family's SV list serves it (VariantOut), its review read as SmallVariantReview
// and its annotation_extra as StructuralVariantAnnotationExtra. `length` is null for a
// translocation (BND, TRA), which has no length.
export type StructuralVariant = Omit<VariantOut, 'review' | 'annotation_extra'> & {
  review: SmallVariantReview | null;
  annotation_extra: StructuralVariantAnnotationExtra;
};

// A page of the family's SV list (VariantPage), its variants read as StructuralVariant.
export type StructuralVariantPage = Omit<VariantPage, 'variants'> & {
  variants: StructuralVariant[];
};

/**
 * The list key of one SV row. The variant id need not name the caller (a per-sample
 * upload's id is `chrom-start-end-type---`), so two callers' calls of one SV share an id and
 * come back as two rows, one per source. A review is kept per variant id, so both show it.
 */
export const structuralVariantRowKey = (variant: Pick<StructuralVariant, 'id' | 'source'>): string =>
  `${variant.id}|${variant.source ?? ''}`;

// The backend serves annotation_extra as an open object; this names the fields the SV callers
// and annotation write in it.
export interface StructuralVariantAnnotationExtra {
  // The SV's inheritance in the family's children, read from the parents' calls (de_novo,
  // maternal, paternal, inherited: both parents), comma-joined when its children differ. Without
  // one, `sv_parents` says what the parents show (`svParentsText`).
  inheritance?: string;
  control_support?: string;
  omim_phenotype?: string;
  omim_moi?: string;
  gencc_phenotype?: string;
  gencc_support?: string;
  gencc_moi?: string;
  hpo_terms?: string;
  pli?: number;
  region_flags?: string[];
  control_af?: number;
  population_af?: number;
  population_frequencies?: Record<string, number>;
  genotype_counts?: Record<string, number>;
  read_depths?: Record<string, number>;
  hwe?: string;
  cytoband?: string;
  [key: string]: string | number | boolean | string[] | Record<string, number> | undefined;
}

export type StructuralVariantFamilyMember = ApiFamilyMember;
export type StructuralVariantFamily = Pick<
  ApiFamilyRecord,
  'members' | 'relationships' | 'pedigree' | 'projects' | 'metadata' | 'read_only'
>;
// An SV preset is saved for one family or, reusable, for all of its owner's families. It is
// read through its generated type, so tsc fails when the API stops serving its scope.
export type StructuralVariantFilterPreset = StructuralVariantFilterPresetOut;

export const getPresetScopeLabel = (scope: StructuralVariantFilterPreset['scope']) =>
  scope === 'family' ? 'Family' : 'Reusable';
export type StructuralVariantTagDefinition = SmallVariantTagDefinition;
export type StructuralVariantReview = SmallVariantReview;
// An SV review save takes no small-variant `acmg` or `compound_het`: the SV route does not.
// Its CNV (ClinGen) classification, `cnv_acmg`, is an SV's alone: the small-variant save
// refuses it. A CNV classification names the caller (`source`) of the row it was
// made on: callers that share an SV id share its review, and the save freezes the evidence of
// that caller's row. Typed from the API's request model, so tsc fails when the API
// stops taking it.
export type StructuralVariantReviewSavePayload = Omit<
  SmallVariantReviewSavePayload,
  'acmg' | 'compound_het'
> & {
  cnv_acmg?: CnvAcmgReviewPayload;
} & Pick<StructuralVariantReviewUpdate, 'source'>;

export type StructuralGenePanel = GenePanel;

export type StructuralSampleFilter = {
  gt: string[];
  qual: string;
  read_support: string;
  filter: string;
};

export type StructuralFilterState = {
  locus: string;
  chr: string;
  start: string;
  end: string;
  length: string;
  minLength: string;
  type: string;
  source: string;
  remote_chr: string;
  remote_start: string;
  gene: string;
  panel_id: string;
  // 'true': only the SVs over an exon of a protein-coding gene (their gene location).
  exonic_only: string;
  inheritance: string;
  phenotype: string;
  hpo: string;
  moi: string;
  gencc_support: string;
  region_flags: string;
  max_control_af: string;
  max_population_af: string;
  min_pli: string;
  // At most this many other families in CoGA carry the SV (sv_cohort_recurrence).
  max_other_families: string;
  // A known CNV syndrome's loss or gain stays above the two rarity cut-offs
  // (clickhouse_family_sv_rarity).
  keep_known_cnvs: string;
  classification: string;
  review_tags: string;
  exclude_review_tags: string;
  has_notes: string;
  prioritize: string;
  // The prioritised ranking's order: '' by the combined score, or RANK_BY_VARIANT_SCORE.
  rank_by: string;
};

export type ActiveStructuralFilterChip =
  | {
      id: string;
      label: string;
      kind: 'top';
      key: keyof StructuralFilterState;
      // The applied value the chip stands for (a panel's chip names it from this).
      value: string;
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
      field: Exclude<keyof StructuralSampleFilter, 'gt'>;
    };

export type StructuralPreset = 'dominant' | 'recessive' | 'any_affected' | 'mendeliome';

// The rarity every preset, and the default view of a family other than a PGT, asks of an SV: a
// population frequency below 1%, and at most 3 other families in CoGA carrying it
// (sv_cohort_recurrence). A known CNV syndrome recurs by nature, so its loss or gain stays
// however common it is.
const PRESET_RARITY: Pick<
  StructuralFilterState,
  'max_population_af' | 'max_other_families' | 'keep_known_cnvs'
> = {
  max_population_af: '0.01',
  max_other_families: '3',
  keep_known_cnvs: 'true',
};

export const CARD_VIEW_THRESHOLD = 20;
// The rows of one page of the SV list: what the request asks for and what the page count divides by.
export const STRUCTURAL_VARIANT_PAGE_SIZE = 100;
export const STRUCTURAL_HOM_GT_GROUP = ['1/1', '1|1'];
export const STRUCTURAL_HET_GT_GROUP = ['0/1', '1/0', '0|1', '1|0'];
export const STRUCTURAL_REF_GT_GROUP = ['0/0', '0|0', './.', 'absent'];
export const STRUCTURAL_ALL_GT_GROUPS = [
  ...STRUCTURAL_HOM_GT_GROUP,
  ...STRUCTURAL_HET_GT_GROUP,
  ...STRUCTURAL_REF_GT_GROUP,
];

/** What the inheritance filter keeps, in the order it offers them. Only NeedlR's SVs can be de novo:
 * another caller's missing call in a parent does not show it. */
export const INHERITANCE_FILTER_LABELS: Record<string, string> = {
  de_novo: "De novo (NeedlR's SVs only)",
  maternal: 'Maternal',
  paternal: 'Paternal',
  inherited: 'Inherited (both parents)',
  no_parent_call: 'No call in a parent (de novo or not known)',
};

const STRUCTURAL_FILTER_LABELS: Record<keyof StructuralFilterState, string> = {
  locus: 'Location',
  chr: 'Chromosome',
  start: 'Start',
  end: 'End',
  length: 'Length',
  minLength: 'Min length',
  type: 'SV type',
  source: 'Callset',
  remote_chr: 'Remote chr',
  remote_start: 'Remote start',
  gene: 'Gene',
  panel_id: 'Gene panel',
  exonic_only: 'Over exons only',
  inheritance: 'Inheritance',
  phenotype: 'Phenotype',
  hpo: 'HPO',
  moi: 'Mode of inheritance',
  gencc_support: 'GenCC support',
  region_flags: 'Region flags',
  max_control_af: 'Max control AF',
  max_population_af: 'Max population AF',
  min_pli: 'Min pLI',
  max_other_families: 'Max other families (CoGA)',
  keep_known_cnvs: 'Known CNV syndromes kept',
  classification: 'Classification',
  review_tags: 'Review tags',
  exclude_review_tags: 'Exclude review tags',
  has_notes: 'Has notes',
  prioritize: 'Phenotype prioritization',
  rank_by: 'Ranked by',
};

const SAMPLE_FIELD_LABELS: Record<Exclude<keyof StructuralSampleFilter, 'gt'>, string> = {
  qual: 'QUAL',
  read_support: 'Read support',
  filter: 'Filter',
};

export const createEmptyStructuralFilters = (): StructuralFilterState => ({
  locus: '',
  chr: '',
  start: '',
  end: '',
  length: '',
  minLength: '',
  type: '',
  source: '',
  remote_chr: '',
  remote_start: '',
  gene: '',
  panel_id: '',
  exonic_only: '',
  inheritance: '',
  phenotype: '',
  hpo: '',
  moi: '',
  gencc_support: '',
  region_flags: '',
  max_control_af: '',
  max_population_af: '',
  min_pli: '',
  max_other_families: '',
  keep_known_cnvs: '',
  classification: '',
  review_tags: '',
  exclude_review_tags: '',
  has_notes: '',
  // Phenotype prioritization is on by default for the SV workbench.
  prioritize: 'true',
  rank_by: '',
});

const buildDefaultSampleFilters = (
  members: Pick<StructuralVariantFamilyMember, 'sample_id'>[],
): Record<string, StructuralSampleFilter> =>
  Object.fromEntries(
    members.map((member) => [
      member.sample_id,
      {
        gt: [...STRUCTURAL_ALL_GT_GROUPS],
        qual: '',
        read_support: '',
        filter: '',
      },
    ]),
  );

const cloneSampleFilters = (filters: Record<string, Partial<StructuralSampleFilter>>) =>
  Object.fromEntries(
    Object.entries(filters).map(([sample, filter]) => [sample, cloneSingleSampleFilter(filter)]),
  );

const buildPresetSampleFilters = (
  preset: StructuralPreset,
  members: StructuralVariantFamilyMember[],
): Record<string, StructuralSampleFilter> =>
  Object.fromEntries(
    members.map((member) => {
      let gt = [...STRUCTURAL_ALL_GT_GROUPS];

      if (preset === 'dominant') {
        gt = member.affected
          ? [...STRUCTURAL_HET_GT_GROUP, ...STRUCTURAL_HOM_GT_GROUP]
          : [...STRUCTURAL_REF_GT_GROUP];
      } else if (preset === 'recessive') {
        if (member.role === 'father' || member.role === 'mother') {
          gt = [...STRUCTURAL_HET_GT_GROUP];
        } else if (member.affected) {
          gt = [...STRUCTURAL_HOM_GT_GROUP, ...STRUCTURAL_HET_GT_GROUP];
        } else {
          gt = [...STRUCTURAL_REF_GT_GROUP, ...STRUCTURAL_HET_GT_GROUP];
        }
      } else if (preset === 'any_affected' || preset === 'mendeliome') {
        // Affected individuals carry the SV (het or hom); others are unconstrained.
        gt = member.affected
          ? [...STRUCTURAL_HET_GT_GROUP, ...STRUCTURAL_HOM_GT_GROUP]
          : [...STRUCTURAL_ALL_GT_GROUPS];
      }

      // Require solid read support for the call in affected individuals (proband ≥ 4) —
      // except the Mendeliome standard view, which is the carrier + panel + rarity set only.
      const read_support = member.affected && preset !== 'mendeliome' ? '4' : '';
      // SV calls don't carry a usable QUAL, so presets don't set a QUAL cut.
      return [member.sample_id, { gt, qual: '', read_support, filter: '' }];
    }),
  );

const countActiveFilters = (
  filters: Record<string, string>,
  sampleFilters: Record<string, StructuralSampleFilter>,
) => {
  const topLevel =
    Object.entries(filters).filter(
      ([key, value]) => key !== 'locus' && key !== 'prioritize' && key !== 'rank_by' && value.trim(),
    ).length + (filters.locus.trim() ? 1 : 0);

  const sampleLevel = Object.values(sampleFilters).reduce((sum, filter) => {
    const genotypeActive =
      filter.gt.length > 0 && filter.gt.length < STRUCTURAL_ALL_GT_GROUPS.length ? 1 : 0;
    const thresholdActive = [filter.qual, filter.read_support, filter.filter].filter(Boolean).length;
    return sum + genotypeActive + thresholdActive;
  }, 0);

  return topLevel + sampleLevel;
};

const hasActiveSampleFilter = (filter: StructuralSampleFilter) => {
  if (filter.qual || filter.read_support || filter.filter) return true;
  return hasNonDefaultGenotypeSelection(filter.gt, STRUCTURAL_ALL_GT_GROUPS);
};

// Defensive, like the small-variant clone: a partial filter, e.g. one without `gt`,
// gets the defaults instead of throwing on the spread.
export const cloneSingleSampleFilter = (
  filter?: Partial<StructuralSampleFilter> | null,
): StructuralSampleFilter => ({
  gt:
    filter?.gt && Array.isArray(filter.gt) && filter.gt.length
      ? filter.gt.map((value) => String(value))
      : [...STRUCTURAL_ALL_GT_GROUPS],
  qual: filter?.qual ? String(filter.qual) : '',
  read_support: filter?.read_support ? String(filter.read_support) : '',
  filter: filter?.filter ? String(filter.filter) : '',
});

export const serializeStructuralPresetFilters = (filters: StructuralFilterState) =>
  Object.fromEntries(
    (Object.entries(filters) as [keyof StructuralFilterState, string][])
      // `prioritize` is always written: its off value is the empty string, and a missing key
      // would not say off.
      .filter(([key, value]) => key === 'prioritize' || value.trim())
      .map(([key, value]) => [key, value]),
  );

export const deserializeStructuralPresetFilters = (
  payload: Record<string, unknown>,
): StructuralFilterState => {
  const filters = createEmptyStructuralFilters();
  (Object.keys(filters) as (keyof StructuralFilterState)[]).forEach((key) => {
    const value = payload?.[key];
    if (typeof value === 'string') filters[key] = value;
  });
  // The default is on, so a payload's own value (always written) decides, never the default.
  filters.prioritize = payload.prioritize === 'true' ? 'true' : '';
  return filters;
};

export const resolveStructuralSampleFiltersFromPreset = (
  preset: StructuralVariantFilterPreset,
  members: StructuralVariantFamilyMember[],
) => {
  const base = buildDefaultSampleFilters(members);
  Object.entries(preset.sample_filters || {}).forEach(([sample, raw]) => {
    if (!base[sample] || !raw || typeof raw !== 'object') return;
    base[sample] = cloneSingleSampleFilter(raw as Partial<StructuralSampleFilter>);
  });
  return base;
};

/**
 * Why the location filter cannot be searched as written, or null. A location with a
 * colon that does not parse is not searched: as a gene name it would match nothing and read
 * as a family without SVs.
 */
export const structuralLocationProblem = (filters: Pick<StructuralFilterState, 'locus'>): string | null => {
  const parsed = parseGeneOrRegionInput(filters.locus);
  return parsed?.kind === 'invalid' ? parsed.problem : null;
};

/** A request's query with the page's project, which picks the assembly the SVs are read on, as
 * the export sends it; the query as it is without a project. */
export const withProjectId = (query: string, projectId: string | undefined): string => {
  if (!projectId) return query;
  const params = new URLSearchParams(query);
  params.set('project_id', projectId);
  return params.toString();
};

export const buildStructuralVariantQueryParams = (
  currentFilters: StructuralFilterState,
  currentSampleFilters: Record<string, StructuralSampleFilter>,
  nextPage: number,
  includePageSize: boolean,
  // The column the list is sorted by on the server; none for its own order.
  sort?: ListSort<StructuralVariantSortColumn> | null,
) => {
  const params = new URLSearchParams();
  params.set('page', String(nextPage));
  if (includePageSize) params.set('page_size', String(STRUCTURAL_VARIANT_PAGE_SIZE));

  setLocationParams(params, currentFilters);

  if (currentFilters.length) params.set('length', currentFilters.length);
  if (currentFilters.minLength) params.set('min_length', currentFilters.minLength);
  if (currentFilters.type) params.set('type', currentFilters.type);
  if (currentFilters.source) params.set('source', currentFilters.source);
  if (currentFilters.remote_chr) params.set('remote_chr', currentFilters.remote_chr);
  if (currentFilters.remote_start) params.set('remote_start', currentFilters.remote_start);
  if (currentFilters.panel_id) params.set('panel_id', currentFilters.panel_id);
  if (currentFilters.exonic_only === 'true') params.set('exonic_only', 'true');
  if (currentFilters.inheritance) params.set('inheritance', currentFilters.inheritance);
  if (currentFilters.phenotype) params.set('phenotype', currentFilters.phenotype);
  if (currentFilters.hpo) params.set('hpo', currentFilters.hpo);
  if (currentFilters.moi) params.set('moi', currentFilters.moi);
  if (currentFilters.gencc_support) params.set('gencc_support', currentFilters.gencc_support);
  if (currentFilters.max_control_af) params.set('max_control_af', currentFilters.max_control_af);
  if (currentFilters.max_population_af) {
    params.set('max_population_af', currentFilters.max_population_af);
  }
  if (currentFilters.min_pli) params.set('min_pli', currentFilters.min_pli);
  if (currentFilters.max_other_families) {
    params.set('max_other_families', currentFilters.max_other_families);
  }
  if (currentFilters.keep_known_cnvs === 'true') params.set('keep_known_cnvs', 'true');
  parseCommaSeparatedValues(currentFilters.region_flags).forEach((flag) => {
    params.append('region_flag', flag);
  });
  parseCommaSeparatedValues(currentFilters.classification).forEach((value) => {
    params.append('classification', value);
  });
  parseCommaSeparatedValues(currentFilters.review_tags).forEach((value) => {
    params.append('review_tag', value);
  });
  parseCommaSeparatedValues(currentFilters.exclude_review_tags).forEach((value) => {
    params.append('exclude_review_tag', value);
  });
  if (currentFilters.has_notes === 'true') params.set('has_notes', 'true');
  // Always written: prioritization is on by default, so a link must say when it is off.
  params.set('prioritize', currentFilters.prioritize === 'true' ? 'true' : 'false');
  // The ranking's order, sent only for a prioritised search: the combined score unless set.
  if (currentFilters.prioritize === 'true' && currentFilters.rank_by === RANK_BY_VARIANT_SCORE) {
    params.set('rank_by', RANK_BY_VARIANT_SCORE);
  }
  setListSortParams(params, sort, currentFilters.prioritize === 'true');

  Object.entries(currentSampleFilters).forEach(([sample, filter]) => {
    const { gt, qual, read_support, filter: filterText } = filter;
    if (hasActiveSampleFilter(filter)) {
      params.append('sample_filter', [sample, gt.join('|'), qual, read_support, filterText].join(':'));
    }
  });

  return params;
};

export const buildActiveStructuralFilterChips = (
  filters: StructuralFilterState,
  members: Pick<StructuralVariantFamilyMember, 'sample_id'>[],
  sampleFilters: Record<string, StructuralSampleFilter>,
): ActiveStructuralFilterChip[] => {
  const chips: ActiveStructuralFilterChip[] = [];
  const skipDerivedLocusKeys = filters.locus
    ? new Set<keyof StructuralFilterState>(['chr', 'start', 'end', 'gene'])
    : null;

  (Object.entries(filters) as [keyof StructuralFilterState, string][]).forEach(([key, value]) => {
    if (!value) return;
    if (skipDerivedLocusKeys?.has(key)) return;
    // `prioritize` and its order `rank_by` are a ranking mode shown in the Phenotype section,
    // not removable filter chips.
    if (key === 'prioritize' || key === 'rank_by') return;
    chips.push({
      id: `top:${key}`,
      label:
        value === 'true'
          ? STRUCTURAL_FILTER_LABELS[key]
          : `${STRUCTURAL_FILTER_LABELS[key]}: ${(key === 'inheritance' && INHERITANCE_FILTER_LABELS[value]) || value}`,
      kind: 'top',
      key,
      value,
    });
  });

  members.forEach((member) => {
    const filter = sampleFilters[member.sample_id];
    if (!filter) return;

    if (hasNonDefaultGenotypeSelection(filter.gt, STRUCTURAL_ALL_GT_GROUPS)) {
      chips.push({
        id: `sample:${member.sample_id}:gt`,
        label: `${member.sample_id}: ${describeGenotypeSelection(filter.gt)}`,
        kind: 'sample-gt',
        sample: member.sample_id,
      });
    }

    (Object.entries(SAMPLE_FIELD_LABELS) as [
      Exclude<keyof StructuralSampleFilter, 'gt'>,
      string,
    ][]).forEach(([field, label]) => {
      const value = filter[field];
      if (!value) return;
      chips.push({
        id: `sample:${member.sample_id}:${field}`,
        label: `${member.sample_id} ${label} ${value}`,
        kind: 'sample-field',
        sample: member.sample_id,
        field,
      });
    });
  });

  return chips;
};

type UseStructuralVariantSearchStateArgs = {
  family?: StructuralVariantFamily;
  locationSearch: string;
  navigate: NavigateFunction;
  // The panel a fresh open is scoped to: the first one requested for the analysis, else the Mendeliome.
  openingPanelId?: string;
  // The panel the Mendeliome preset sets.
  mendeliomePanelId?: string;
  // Whether the panels query has settled, so the default can include the panel.
  panelsLoaded?: boolean;
};

const STRUCTURAL_GENOTYPE_GROUPS: Record<GtGroupId, readonly string[]> = {
  'hom-group': STRUCTURAL_HOM_GT_GROUP,
  'het-group': STRUCTURAL_HET_GT_GROUP,
  'ref-group': STRUCTURAL_REF_GT_GROUP,
};

/** The SV search a URL holds, each of `members` at its default filter unless the URL sets one. */
export const readStructuralSearch = (
  params: URLSearchParams,
  members: Pick<StructuralVariantFamilyMember, 'sample_id'>[],
): FilterSearch<StructuralFilterState, StructuralSampleFilter> => {
  const filters = createEmptyStructuralFilters();
  (Object.keys(filters) as (keyof StructuralFilterState)[]).forEach((key) => {
    const paramKey = key === 'minLength' ? 'min_length' : key;
    const value = params.get(paramKey);
    if (value !== null) filters[key] = value;
  });
  const regionFlags = params.getAll('region_flag');
  if (regionFlags.length) filters.region_flags = regionFlags.join(', ');
  const classifications = params.getAll('classification');
  if (classifications.length) {
    filters.classification = joinFilterValues(classifications);
  }
  const reviewTags = params.getAll('review_tag');
  if (reviewTags.length) filters.review_tags = joinFilterValues(reviewTags);
  const excludeReviewTags = params.getAll('exclude_review_tag');
  if (excludeReviewTags.length) {
    filters.exclude_review_tags = joinFilterValues(excludeReviewTags);
  }
  if (params.get('has_notes') === 'true') filters.has_notes = 'true';
  if (params.get('prioritize') === 'false') filters.prioritize = '';
  filters.rank_by = readRankBy(params.get('rank_by'));
  if (filters.locus) {
    filters.chr = '';
    filters.start = '';
    filters.end = '';
    filters.gene = '';
  }

  const sampleFilters = buildDefaultSampleFilters(members);
  params.getAll('sample_filter').forEach((entry) => {
    const parts = entry.split(':');
    const [sample, , qual, read_support, filter] = parts;
    if (!sample || !Object.prototype.hasOwnProperty.call(sampleFilters, sample)) return;
    sampleFilters[sample] = {
      gt: parseSerializedGenotypeSelection(entry, sampleFilters[sample].gt),
      qual: qual ?? '',
      read_support: read_support ?? '',
      filter: filter ?? '',
    };
  });
  return { filters, sampleFilters };
};

/** The query of an SV search, with the analysis it reads; the SV list's URL and request name no project. */
const structuralSearchQuery = (
  { filters, sampleFilters }: FilterSearch<StructuralFilterState, StructuralSampleFilter>,
  page: number,
  sort: ListSort<StructuralVariantSortColumn> | null,
  withPageSize: boolean,
  analysis: string | null,
) =>
  withAnalysisParam(buildStructuralVariantQueryParams(filters, sampleFilters, page, withPageSize, sort), analysis).toString();

/** The search without the filter `chip` stands for. */
const withoutStructuralChip = (
  chip: ActiveStructuralFilterChip,
  { filters, sampleFilters }: FilterSearch<StructuralFilterState, StructuralSampleFilter>,
): FilterSearch<StructuralFilterState, StructuralSampleFilter> => {
  const nextFilters = { ...filters };
  const nextSampleFilters = cloneSampleFilters(sampleFilters);

  if (chip.kind === 'top') {
    nextFilters[chip.key] = '';
    if (chip.key === 'locus') {
      nextFilters.chr = '';
      nextFilters.start = '';
      nextFilters.end = '';
      nextFilters.gene = '';
    }
  } else if (chip.kind === 'sample-gt') {
    nextSampleFilters[chip.sample] = {
      ...nextSampleFilters[chip.sample],
      gt: [...STRUCTURAL_ALL_GT_GROUPS],
    };
  } else {
    nextSampleFilters[chip.sample] = {
      ...nextSampleFilters[chip.sample],
      [chip.field]: '',
    };
  }
  return { filters: nextFilters, sampleFilters: nextSampleFilters };
};

export const useStructuralVariantSearchState = ({
  family,
  locationSearch,
  navigate,
  openingPanelId,
  mendeliomePanelId,
  panelsLoaded = true,
}: UseStructuralVariantSearchStateArgs) => {
  const emptyFilters = useMemo(() => createEmptyStructuralFilters(), []);
  const orderedMembers = useMemo(
    () => sortFamilyMembersProbandFirst(family?.members || []),
    [family?.members],
  );
  // The analysis a family with several analyses with structural variants of their own is read
  // for (the conventional NIPT of each pregnancy): its SV list, count, export and reviews are that
  // analysis's own (the owner's decision of 2026-11-20).
  const analyses = useMemo(() => structuralVariantAnalyses(family?.metadata), [family?.metadata]);
  const analysis = useMemo(
    () => structuralVariantAnalysisOf(family?.metadata, locationSearch),
    [family?.metadata, locationSearch],
  );

  // No deep-linked search: the standard SV view — the opening panel, the presets' rarity
  // (PRESET_RARITY), and affected individuals as carriers. A PGT opens on every call, as a
  // Reset leaves the list: its SVs are its embryos' gains and losses (segment_calls), which the
  // carrier filter hides when a parent is affected and the rarity hides when other families'
  // embryos carry the same aneuploidy.
  const pgt = isPgt(family?.metadata);
  const freshOpenSearch = useCallback(
    () =>
      pgt
        ? { filters: emptyFilters, sampleFilters: buildDefaultSampleFilters(orderedMembers) }
        : {
            filters: { ...emptyFilters, ...PRESET_RARITY, panel_id: openingPanelId ?? '' },
            sampleFilters: buildPresetSampleFilters('mendeliome', orderedMembers),
          },
    [pgt, emptyFilters, openingPanelId, orderedMembers],
  );
  const readSearch = useCallback(
    (params: URLSearchParams) => readStructuralSearch(params, family?.members ?? []),
    [family],
  );
  const search = useDraftFilterSearch({
    family,
    members: orderedMembers,
    locationSearch,
    navigate,
    panelsLoaded,
    emptyFilters,
    defaultSampleFilters: buildDefaultSampleFilters,
    cloneSampleFilter: cloneSingleSampleFilter,
    genotypeGroups: STRUCTURAL_GENOTYPE_GROUPS,
    sortColumns: STRUCTURAL_VARIANT_SORT_COLUMNS,
    freshOpenSearch,
    readSearch,
    searchUrl: (next, page, sort, searchAnalysis) => structuralSearchQuery(next, page, sort, true, searchAnalysis),
    resetUrl: () => analysisQuery(analysis),
    analysis,
    locationProblem: structuralLocationProblem,
  });
  const { filters, sampleFilters, page, sort } = search;

  // A preset fills the draft; the single "Apply filters" button runs the search. Every preset asks
  // for a rare SV (PRESET_RARITY) over the filters already set; the Mendeliome preset also scopes
  // the search to the Mendeliome panel.
  const applyPreset = (preset: StructuralPreset) => {
    if (!orderedMembers.length) return;
    search.updateDraft(
      (prev) => ({
        ...prev,
        ...PRESET_RARITY,
        ...(preset === 'mendeliome' ? { panel_id: mendeliomePanelId ?? '' } : {}),
      }),
      buildPresetSampleFilters(preset, orderedMembers),
    );
  };

  const applySavedPreset = (preset: StructuralVariantFilterPreset) => {
    if (!orderedMembers.length) return;
    search.loadDraft({
      filters: deserializeStructuralPresetFilters(preset.filters),
      sampleFilters: resolveStructuralSampleFiltersFromPreset(preset, orderedMembers),
    });
  };

  const requestQueryString = useMemo(
    () => structuralSearchQuery({ filters, sampleFilters }, page, sort, true, analysis),
    [filters, sampleFilters, page, analysis, sort],
  );

  // The list's search as the genome and Circos views and the CSV export read it: the export is in
  // the list's sort.
  const linkSearch = useMemo(() => {
    const queryString = structuralSearchQuery({ filters, sampleFilters }, page, sort, false, analysis);
    return queryString ? `?${queryString}` : '';
  }, [filters, sampleFilters, page, analysis, sort]);

  const activeFilterCount = useMemo(
    () => countActiveFilters(filters, sampleFilters),
    [filters, sampleFilters],
  );

  const activeFilterChips = useMemo(
    () => buildActiveStructuralFilterChips(filters, orderedMembers, sampleFilters),
    [filters, orderedMembers, sampleFilters],
  );

  const removeActiveFilterChip = (chip: ActiveStructuralFilterChip) => {
    search.applySearchState(withoutStructuralChip(chip, { filters, sampleFilters }), 1);
  };

  const toggleDraftFilterListValue: (
    key: Extract<
      keyof StructuralFilterState,
      'classification' | 'review_tags' | 'exclude_review_tags' | 'region_flags' | 'type'
    >,
    value: string,
  ) => void = search.toggleDraftFilterListValue;

  const handleSampleFieldChange = (
    sample: string,
    field: Exclude<keyof StructuralSampleFilter, 'gt'>,
    value: string,
  ) => search.setSampleDraftField(sample, field, value);

  return {
    activeFilterChips,
    activeFilterCount,
    analyses,
    analysis,
    applyPanel: search.applyPanel,
    applyPreset,
    applySavedPreset,
    draftFilters: search.draftFilters,
    filters,
    goToPage: search.goToPage,
    handleGtToggle: search.handleGtToggle,
    handleReset: search.handleReset,
    handleSampleFieldChange,
    handleSearch: search.handleApply,
    draftLocationProblem: search.draftLocationProblem,
    linkSearch,
    // The analysis whose SVs the list holds, also where it is the family's only one with SVs: their second
    // hits are its own small variants, and the family can hold small variants of another analysis too.
    listedAnalysis: analysis ?? analyses[0] ?? null,
    orderedMembers,
    page,
    removeActiveFilterChip,
    requestQueryString,
    sampleDraftFilters: search.sampleDraftFilters,
    sampleFilters,
    sort,
    sortBy: search.sortBy,
    selectAnalysis: search.selectAnalysis,
    setDraftFilterValue: search.setDraftFilterValue,
    toggleDraftFilterListValue,
  };
};

export type StructuralVariantSearchState = ReturnType<typeof useStructuralVariantSearchState>;

export const buildStructuralPresetPayload = ({
  filters,
  members,
  sampleFilters,
}: {
  filters: StructuralFilterState;
  members: StructuralVariantFamilyMember[];
  sampleFilters: Record<string, StructuralSampleFilter>;
}) => {
  const activeSampleFilters = Object.fromEntries(
    Object.entries(sampleFilters)
      .filter(([, filter]) => hasActiveSampleFilter(filter))
      .map(([sample, filter]) => [sample, cloneSingleSampleFilter(filter)]),
  );

  return {
    filters: serializeStructuralPresetFilters(filters),
    sample_filters: activeSampleFilters,
    sample_templates: Object.fromEntries(members.map((member) => [member.sample_id, member.role])),
  };
};
