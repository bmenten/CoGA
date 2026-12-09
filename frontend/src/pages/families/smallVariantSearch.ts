import { useCallback, useMemo } from 'react';
import type { NavigateFunction } from 'react-router';
import { smallVariantAnalyses, variantAnalysisOf } from '../../lib/familyAnalyses';
import { sortFamilyMembersProbandFirst } from '../../lib/familyMembers';
import {
  joinFilterValues,
  parseCommaSeparatedValues,
  parseSerializedGenotypeSelection,
} from '../../lib/sampleFilterState';
import { logUiEvent } from '../../lib/telemetry';
import { buildActiveFilterChips, smallVariantListFilters } from './smallVariantFilterChips';
import {
  activeFilterKeys,
  ALL_GT_GROUPS,
  buildDefaultSampleFilters,
  buildSmallVariantQueryParams,
  cloneSampleFilters,
  cloneSingleSampleFilter,
  countActiveFilters,
  createEmptySmallFilters,
  hasLocationProblems,
  HET_GT_GROUP,
  HOM_GT_GROUP,
  MULTI_VALUE_FILTER_KEYS,
  PERSON_SAMPLE_FILTER_SCOPE,
  REF_GT_GROUP,
  smallVariantLocationProblems,
} from './smallVariantFilterState';
import {
  buildPresetState,
  deserializePresetFilters,
  resolveSampleFiltersFromPreset,
} from './smallVariantPresets';
import type {
  ActiveSmallFilterChip,
  FamilyMember,
  SampleThresholdField,
  SmallFilterState,
  SmallPreset,
  SmallVariant,
  SmallVariantFamily,
  SmallVariantFilterPreset,
  SmallVariantSampleFilter,
} from './smallVariantTypes';
import { type FilterSearch, type GtGroupId, useDraftFilterSearch } from './useDraftFilterSearch';
import { readRankBy } from './variantFilterFormUtils';
import { SMALL_VARIANT_SORT_COLUMNS } from './variantListSort';

export const CARD_VIEW_THRESHOLD = 100;

export const COMPOUND_HET_PHASE_STATUS_LABELS: Record<string, string> = {
  likely_in_trans: 'Likely in trans',
  likely_cis: 'Likely cis',
  same_phase_set: 'Same phase set',
  different_phase_sets: 'Different phase sets',
  unknown: 'Phase unknown',
};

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
const SMALL_GENOTYPE_GROUPS: Record<GtGroupId, readonly string[]> = {
  'hom-group': HOM_GT_GROUP,
  'het-group': HET_GT_GROUP,
  'ref-group': REF_GT_GROUP,
};
/** The small-variant search a URL holds, each of `members` at its default filter unless the URL sets one. */
const readSmallSearch = (
  params: URLSearchParams,
  members: FamilyMember[],
): FilterSearch<SmallFilterState, SmallVariantSampleFilter> => {
  const initialFilters = createEmptySmallFilters();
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

  const initialSampleFilters = buildDefaultSampleFilters(members);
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

  return { filters: initialFilters, sampleFilters: initialSampleFilters };
};
/** The search without the filter `chip` stands for: one value of a list, or the whole filter. */
const withoutSmallChip = (
  chip: ActiveSmallFilterChip,
  { filters, sampleFilters }: FilterSearch<SmallFilterState, SmallVariantSampleFilter>,
): FilterSearch<SmallFilterState, SmallVariantSampleFilter> => {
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
  return { filters: nextFilters, sampleFilters: nextSampleFilters };
};
// Record the deliberate variant query (the substantive search intent) in the UI telemetry.
// Keys/counts only — no filter values — so it stays PHI-free.
const logSearch = ({ filters, sampleFilters }: FilterSearch<SmallFilterState, SmallVariantSampleFilter>) => {
  logUiEvent({
    event_type: 'query',
    category: 'small-variant-filter',
    detail: {
      // A comma-separated string: the event store keeps scalars only, and stored an
      // array as the placeholder "[list]".
      filter_keys: activeFilterKeys(filters).join(','),
      active_filter_count: countActiveFilters(filters, sampleFilters),
    },
  });
};
/** The draft's location problems, or null when it can be searched as written. */
const draftLocationProblems = (draft: SmallFilterState) => {
  const problems = smallVariantLocationProblems(draft);
  return hasLocationProblems(problems) ? problems : null;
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

  // No deep-linked search: the page's fresh-open preset (Phenotype priority) scoped to the
  // Mendeliome panel; without a preset, unfiltered.
  const freshOpenSearch = useCallback(() => {
    const presetState =
      members.length && freshOpenPreset
        ? buildPresetState(freshOpenPreset, members, relationships)
        : {
            filters: createEmptySmallFilters(),
            sampleFilters: buildDefaultSampleFilters(family?.members ?? []),
          };
    return {
      filters: { ...presetState.filters, panel_id: freshOpenPreset ? (mendeliomePanelId ?? '') : '' },
      sampleFilters: presetState.sampleFilters,
    };
  }, [family, freshOpenPreset, members, mendeliomePanelId, relationships]);
  const readSearch = useCallback(
    (params: URLSearchParams) => readSmallSearch(params, family?.members ?? []),
    [family],
  );

  const search = useDraftFilterSearch({
    family,
    members,
    locationSearch,
    navigate,
    panelsLoaded,
    emptyFilters,
    defaultSampleFilters: buildDefaultSampleFilters,
    cloneSampleFilter: cloneSingleSampleFilter,
    genotypeGroups: SMALL_GENOTYPE_GROUPS,
    sortColumns: SMALL_VARIANT_SORT_COLUMNS,
    freshOpenSearch,
    readSearch,
    searchUrl: (next, page, sort, searchAnalysis) =>
      buildSmallVariantQueryParams(next.filters, next.sampleFilters, page, queryProjectId, searchAnalysis, sort).toString(),
    // The project and the analysis stay; without either the URL holds no search.
    resetUrl: (resetSampleFilters) =>
      queryProjectId || analysis
        ? buildSmallVariantQueryParams(emptyFilters, resetSampleFilters, 1, queryProjectId, analysis).toString()
        : '',
    analysis,
    locationProblem: draftLocationProblems,
    onSearch: logSearch,
  });
  const { filters, sampleFilters, page, sort } = search;

  // A preset or saved search fills the draft; the single "Apply filters" button runs the search.
  const applyPreset = (preset: SmallPreset) => {
    if (!members.length) return;
    search.loadDraft(buildPresetState(preset, members, relationships, carrierScreeningPanelId));
  };

  const applySavedPreset = (preset: SmallVariantFilterPreset) => {
    if (!members.length) return;
    search.loadDraft({
      filters: deserializePresetFilters(preset.filters),
      sampleFilters: resolveSampleFiltersFromPreset(preset, members, relationships),
    });
  };

  const toggleDraftFilterListValue: (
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
  ) => void = search.toggleDraftFilterListValue;

  const handleSampleFieldChange = (sample: string, field: SampleThresholdField, value: string) =>
    search.setSampleDraftField(sample, field, value);

  // Whether any sample of the member's person may meet the member's filter.
  const handlePersonScopeChange = (sample: string, person: boolean) =>
    search.setSampleDraftField(sample, 'person', person);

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
    search.applySearchState(withoutSmallChip(chip, { filters, sampleFilters }), 1);
  };

  const requestQueryString = useMemo(
    () => buildSmallVariantQueryParams(listFilters, sampleFilters, page, queryProjectId, analysis, sort).toString(),
    [listFilters, sampleFilters, page, queryProjectId, analysis, sort],
  );

  return {
    activeFilterChips,
    activeFilterCount,
    analyses,
    analysis,
    applyPreset,
    applySavedPreset,
    draftFilters: search.draftFilters,
    filters,
    goToPage: search.goToPage,
    handleApply: search.handleApply,
    draftLocationProblems: search.draftLocationProblem,
    handleGtToggle: search.handleGtToggle,
    handlePersonScopeChange,
    handleReset: search.handleReset,
    handleSampleFieldChange,
    members,
    relationships,
    page,
    removeActiveFilterChip,
    requestQueryString,
    runSearch: search.runSearch,
    sort,
    sortBy: search.sortBy,
    selectAnalysis: search.selectAnalysis,
    sampleDraftFilters: search.sampleDraftFilters,
    sampleFilters,
    searchReady: search.searchReady,
    setDraftFilterValue: search.setDraftFilterValue,
    toggleDraftFilterListValue,
  };
};

export type SmallVariantSearchState = ReturnType<typeof useSmallVariantSearchState>;
