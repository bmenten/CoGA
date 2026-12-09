import { useCallback, useMemo, useState } from 'react';
import type { FormEvent } from 'react';

import { joinFilterValues, parseCommaSeparatedValues } from '../../lib/sampleFilterState';
import type {
  ActiveSmallFilterChip,
  SmallFilterState,
  SmallPreset,
  SmallVariantFamily,
  SmallVariantFilterPreset,
  SampleThresholdField,
  SmallVariantSampleFilter,
} from '../families/smallVariantTypes';
import {
  buildSmallVariantQueryParams,
  createEmptySmallFilters,
  MULTI_VALUE_FILTER_KEYS,
} from '../families/smallVariantFilterState';
import {
  buildActiveFilterChips,
} from '../families/smallVariantFilterChips';

export type GlobalVariantSort =
  | 'total_samples'
  | 'het_samples'
  | 'hom_samples'
  | 'total_families'
  | 'position';

export type GlobalVariantOrder = 'asc' | 'desc';

export type GenotypeFilterMode = 'het' | 'hom' | 'het_hom';

export interface SampleGenotypeFilter {
  sample: string;
  mode: GenotypeFilterMode;
}

/** The explorer's views: the variants, and the same variants by gene, by transcript and by
 * cohort frequency. */
export type ExplorerView = 'variants' | 'genes' | 'transcripts' | 'frequency';

/** A cell of the cohort-frequency view, read back on the variant view: the variants with
 * ``minSamples`` to ``maxSamples`` carriers (no maximum when null) in one gnomAD class. */
export interface CohortFrequencyCell {
  minSamples: number;
  maxSamples: number | null;
  gnomadAfClass: string;
}

export const CARRIER_CLASS_LABELS: Record<string, string> = {
  '1': '1',
  '2-5': '2–5',
  '6-20': '6–20',
  '21-100': '21–100',
  '>100': '> 100',
};

export const GNOMAD_AF_CLASS_LABELS: Record<string, string> = {
  absent: 'Not in gnomAD',
  'below_0.1': '< 0.1 %',
  '0.1_1': '0.1–1 %',
  '1_5': '1–5 %',
  above_5: '≥ 5 %',
};

export const cohortCellLabel = (cell: CohortFrequencyCell) => {
  const carriers =
    cell.maxSamples === null
      ? `more than ${cell.minSamples - 1} carriers`
      : cell.minSamples === cell.maxSamples
        ? `${cell.minSamples} carrier${cell.minSamples === 1 ? '' : 's'}`
        : `${cell.minSamples}–${cell.maxSamples} carriers`;
  return `${carriers}, gnomAD ${GNOMAD_AF_CLASS_LABELS[cell.gnomadAfClass] ?? cell.gnomadAfClass}`;
};

const PAGE_SIZE = 50;

const EMPTY_MEMBERS: SmallVariantFamily['members'] = [];
const EMPTY_RELATIONSHIPS: SmallVariantFamily['relationships'] = [];
const EMPTY_SAMPLE_FILTERS: Record<string, SmallVariantSampleFilter> = {};

/**
 * Filters of the shared form that the explorer's backend does not apply: it takes
 * one locus, not an interval list, and no transcript, excluded genes or intervals, no
 * callers' FILTER, no callset recurrence (other families than the one searched), and none of
 * the per-family review state (excluded tags, saved notes). The
 * form hides their controls, and their parameters are never sent, so no chip claims a filter
 * that the results do not reflect.
 */
export const GLOBAL_UNSUPPORTED_FILTERS: ReadonlySet<keyof SmallFilterState> = new Set<
  keyof SmallFilterState
>([
  'intervals',
  'transcript',
  'exclude_gene',
  'exclude_intervals',
  'exclude_review_tags',
  'has_notes',
  'pass_only',
  'max_callset_families',
]);

// Everything the shared builder sends that the explorer's endpoint does not read: the
// parameters of the filters above, those of the family-only controls the form hides, and
// the raw locus, which the builder also sends as chr/start/end or gene.
const GLOBAL_UNREAD_PARAMS = [
  'locus',
  'intervals',
  'transcript',
  'exclude_gene',
  'exclude_intervals',
  'exclude_review_tag',
  'has_notes',
  'pass_only',
  'max_callset_families',
  'inheritance',
  'category',
  'min_confidence',
  'max_unexplained_recurrence',
  'ps',
  'prioritize',
  'rank_by',
  'require_sv_second_hit',
  'expanded_carrier_screening',
  'source',
  'sample_filter',
  'project_id',
];

/**
 * Family-agnostic counterpart to `useSmallVariantSearchState`. It reuses the
 * shared `SmallFilterState`, chip rendering and query-string serialisation so
 * the Global Small Variant Explorer can render the existing
 * `SmallVariantFilterForm` (with `familyAware={false}`) while talking to the
 * variant-explorer API. Family/sample handlers are intentionally no-ops.
 */
export const useGlobalSmallVariantSearchState = () => {
  const emptyFilters = useMemo(() => createEmptySmallFilters(), []);
  const [draftFilters, setDraftFilters] = useState<SmallFilterState>(emptyFilters);
  const [filters, setFilters] = useState<SmallFilterState>(emptyFilters);
  // Keyset pagination: `cursor` is the current page's cursor (undefined = first page);
  // `history` stacks the cursors of the pages behind it so Previous can walk back.
  const [pagination, setPagination] = useState<{
    cursor?: string;
    history: (string | undefined)[];
  }>({ history: [] });
  const pageNumber = pagination.history.length + 1;
  const [assemblyId, setAssemblyIdState] = useState<string | undefined>(undefined);
  const [sort, setSortState] = useState<GlobalVariantSort>('total_samples');
  const [order, setOrder] = useState<GlobalVariantOrder>('desc');
  const [includeImputed, setIncludeImputedState] = useState(false);
  const [genotypeFilters, setGenotypeFilters] = useState<SampleGenotypeFilter[]>([]);
  const [view, setView] = useState<ExplorerView>('variants');
  const [cohortCell, setCohortCellState] = useState<CohortFrequencyCell | null>(null);

  const setDraftFilterValue = useCallback((name: keyof SmallFilterState, value: string) => {
    setDraftFilters((prev) => ({ ...prev, [name]: value }));
  }, []);

  const toggleDraftFilterListValue = useCallback(
    (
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
    },
    [],
  );

  const handleApply = useCallback(
    (event: FormEvent) => {
      event.preventDefault();
      setFilters(draftFilters);
      setPagination({ history: [] });
    },
    [draftFilters],
  );

  const handleReset = useCallback(() => {
    setDraftFilters(emptyFilters);
    setFilters(emptyFilters);
    setPagination({ history: [] });
  }, [emptyFilters]);

  const activeFilterChips = useMemo(
    () => buildActiveFilterChips(filters, EMPTY_MEMBERS, EMPTY_SAMPLE_FILTERS, EMPTY_RELATIONSHIPS),
    [filters],
  );

  const removeActiveFilterChip = useCallback((chip: ActiveSmallFilterChip) => {
    if (chip.kind !== 'top') return;
    setFilters((prev) => {
      const next = { ...prev };
      if (MULTI_VALUE_FILTER_KEYS.has(chip.key) && chip.value) {
        next[chip.key] = joinFilterValues(
          parseCommaSeparatedValues(next[chip.key]).filter((value) => value !== chip.value),
        );
      } else {
        next[chip.key] = '';
      }
      if (chip.key === 'locus') {
        next.chr = '';
        next.start = '';
        next.end = '';
        next.gene = '';
      }
      return next;
    });
    // Keep the editable draft in sync with the applied filters.
    setDraftFilters((prev) => {
      const next = { ...prev };
      if (MULTI_VALUE_FILTER_KEYS.has(chip.key) && chip.value) {
        next[chip.key] = joinFilterValues(
          parseCommaSeparatedValues(next[chip.key]).filter((value) => value !== chip.value),
        );
      } else {
        next[chip.key] = '';
      }
      return next;
    });
    setPagination({ history: [] });
  }, []);

  const setAssemblyId = useCallback((nextAssemblyId: string | undefined) => {
    setAssemblyIdState(nextAssemblyId);
    setPagination({ history: [] });
  }, []);

  const setIncludeImputed = useCallback((next: boolean) => {
    setIncludeImputedState(next);
    setPagination({ history: [] });
  }, []);

  const applyGenotypeFilters = useCallback((next: SampleGenotypeFilter[]) => {
    setGenotypeFilters(next);
    setPagination({ history: [] });
  }, []);

  // A cell of the cohort-frequency view: its variants, on the variant view.
  const showCohortCell = useCallback((cell: CohortFrequencyCell | null) => {
    setCohortCellState(cell);
    setPagination({ history: [] });
    if (cell) setView('variants');
  }, []);

  // A row of the gene or transcript view: the variant view of that gene, the other
  // filters kept and the location replaced by the gene.
  const showGene = useCallback((gene: string) => {
    const withGene = (prev: SmallFilterState): SmallFilterState => ({
      ...prev,
      locus: '',
      chr: '',
      start: '',
      end: '',
      gene,
    });
    setFilters(withGene);
    setDraftFilters(withGene);
    setPagination({ history: [] });
    setView('variants');
  }, []);

  const setSort = useCallback(
    (nextSort: GlobalVariantSort) => {
      if (sort === nextSort) {
        setOrder((prevOrder) => (prevOrder === 'desc' ? 'asc' : 'desc'));
      } else {
        setSortState(nextSort);
        setOrder('desc');
      }
      setPagination({ history: [] });
    },
    [sort],
  );

  // Advance to the page the server's `next_cursor` points at, remembering the current
  // cursor so Previous can return here.
  const goToNextPage = useCallback((nextCursor: string) => {
    setPagination((prev) => ({ cursor: nextCursor, history: [...prev.history, prev.cursor] }));
  }, []);

  const goToPreviousPage = useCallback(() => {
    setPagination((prev) => {
      if (prev.history.length === 0) return prev;
      return {
        cursor: prev.history[prev.history.length - 1],
        history: prev.history.slice(0, -1),
      };
    });
  }, []);

  // The filters every view reads: the shared form's, the assembly, the imputed callsets,
  // the sample genotypes and a cohort-frequency cell.
  const filterQueryString = useMemo(() => {
    const params = buildSmallVariantQueryParams(filters, EMPTY_SAMPLE_FILTERS, 1);
    GLOBAL_UNREAD_PARAMS.forEach((name) => params.delete(name));
    params.delete('page');
    if (assemblyId) {
      params.set('assembly_id', assemblyId);
    }
    if (includeImputed) {
      params.set('include_imputed', 'true');
    }
    genotypeFilters.forEach((entry) => {
      if (entry.sample) {
        params.append('sample_gt', `${entry.sample}:${entry.mode}`);
      }
    });
    if (cohortCell) {
      params.set('min_total_samples', String(cohortCell.minSamples));
      if (cohortCell.maxSamples !== null) {
        params.set('max_total_samples', String(cohortCell.maxSamples));
      }
      params.set('gnomad_af_class', cohortCell.gnomadAfClass);
    }
    return params.toString();
  }, [filters, assemblyId, includeImputed, genotypeFilters, cohortCell]);

  const requestQueryString = useMemo(() => {
    // The views' filters, with the variant view's page size, sort and keyset cursor.
    const params = new URLSearchParams(filterQueryString);
    params.set('page_size', String(PAGE_SIZE));
    params.set('sort', sort);
    params.set('order', order);
    if (pagination.cursor) {
      params.set('cursor', pagination.cursor);
    }
    return params.toString();
  }, [filterQueryString, pagination.cursor, sort, order]);

  // No-op family/sample handlers (the form hides these controls when
  // familyAware={false}, but the prop contract still requires them).
  const noopGtToggle = useCallback(() => {}, []);
  const noopSampleFieldChange = useCallback(() => {}, []);
  const noopPersonScopeChange = useCallback(() => {}, []);
  const noopApplyPreset = useCallback(() => {}, []);
  const noopApplySavedPreset = useCallback(() => {}, []);

  return {
    activeFilterChips,
    applyPreset: noopApplyPreset as (preset: SmallPreset) => void,
    applySavedPreset: noopApplySavedPreset as (preset: SmallVariantFilterPreset) => void,
    draftFilters,
    filters,
    handleApply,
    handleGtToggle: noopGtToggle as (sample: string, group: string, checked: boolean) => void,
    handlePersonScopeChange: noopPersonScopeChange as (sample: string, person: boolean) => void,
    handleReset,
    handleSampleFieldChange: noopSampleFieldChange as (
      sample: string,
      field: SampleThresholdField,
      value: string,
    ) => void,
    members: EMPTY_MEMBERS,
    relationships: EMPTY_RELATIONSHIPS,
    removeActiveFilterChip,
    sampleDraftFilters: EMPTY_SAMPLE_FILTERS,
    setDraftFilterValue,
    toggleDraftFilterListValue,
    // Global-explorer specific state.
    pageNumber,
    goToNextPage,
    goToPreviousPage,
    assemblyId,
    setAssemblyId,
    sort,
    order,
    setSort,
    includeImputed,
    setIncludeImputed,
    genotypeFilters,
    applyGenotypeFilters,
    requestQueryString,
    filterQueryString,
    view,
    setView,
    cohortCell,
    showCohortCell,
    showGene,
  };
};
