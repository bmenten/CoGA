// The search state both family variant lists share (small variants, with the monogenic NIPT
// list, and structural variants): the filters being edited (the draft) beside the filters the
// list applies, kept in the URL, read back from it, and loaded from a preset or saved search.
// What a variant type filters on, how it writes its URL and what it opens on stay with its own
// hook (smallVariantSearch.ts, structuralVariantSearch.ts), which hands them in here.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { FormEvent, SetStateAction } from 'react';
import type { NavigateFunction } from 'react-router';
import { ANALYSIS_PARAM } from '../../lib/familyAnalyses';
import { joinFilterValues, parseCommaSeparatedValues } from '../../lib/sampleFilterState';
import { LIST_SORT_PARAMS, nextListSort, readListSort, type ListSort } from './variantListSort';

type Member = { sample_id: string; role?: string | null };
type SampleFilter = { gt: string[] };

/** The genotype groups a member's filter toggles: homozygous, heterozygous, reference. */
export type GtGroupId = 'hom-group' | 'het-group' | 'ref-group';

// A URL without a search of its own (the project, the page, the analysis read and the sort are
// not one): the list then opens on its default search.
export const isFreshOpenSearch = (search: string): boolean =>
  Array.from(new URLSearchParams(search).keys()).every(
    (key) => key === 'project_id' || key === 'page' || key === ANALYSIS_PARAM || LIST_SORT_PARAMS.includes(key),
  );

const normalizeLocationSearch = (search: string): string =>
  !search ? '' : search.startsWith('?') ? search : `?${search}`;

const parsePageParam = (params: URLSearchParams): number => {
  const pageParam = params.get('page');
  return pageParam ? Math.max(1, parseInt(pageParam, 10) || 1) : 1;
};

/** A search: the filters, each member's own filter. */
export type FilterSearch<F, S> = { filters: F; sampleFilters: Record<string, S> };

export type DraftFilterSearchConfig<
  F extends Record<string, string>,
  S extends SampleFilter,
  C extends string,
  P,
  M extends Member,
> = {
  family?: { members: M[] };
  /** The family's members, proband first, memoised: the fresh-open search lands once per set. */
  members: M[];
  locationSearch: string;
  navigate: NavigateFunction;
  /** Whether the panel list has settled: the search a fresh open lands on waits for it. */
  panelsLoaded: boolean;
  /** The filters with nothing set: what a reset leaves. */
  emptyFilters: F;
  /** Each member's filter with nothing set. */
  defaultSampleFilters: (members: M[]) => Record<string, S>;
  /** A member's filter, copied, with what a partial one leaves out at its default. */
  cloneSampleFilter: (filter: Partial<S>) => S;
  /** The genotypes each toggle of a member's filter ticks. */
  genotypeGroups: Record<GtGroupId, readonly string[]>;
  sortColumns: readonly C[];
  /**
   * The search a URL without a search of its own (`isFreshOpenSearch`) opens on, once a family
   * (keyed by its members), and the search a URL holds. Both are memoised by the caller: the URL
   * is read again whenever either changes, as it is when the family or the URL does.
   */
  freshOpenSearch: () => FilterSearch<F, S>;
  readSearch: (params: URLSearchParams) => FilterSearch<F, S>;
  /** The URL of a search; `analysis` is the analysis it reads. */
  searchUrl: (search: FilterSearch<F, S>, page: number, sort: ListSort<C> | null, analysis: string | null) => string;
  /** The URL a reset leaves, with each member's filter as `resetSampleFilters`. */
  resetUrl: (resetSampleFilters: Record<string, S>) => string;
  /** The analysis the list reads, of a family with several. */
  analysis: string | null;
  /** Why the draft's location cannot be searched as written, or null when it can. */
  locationProblem: (draft: F) => P | null;
  /** Told of each search the analyst runs from the form, before it is applied. */
  onSearch?: (search: FilterSearch<F, S>) => void;
};

export const useDraftFilterSearch = <
  F extends Record<string, string>,
  S extends SampleFilter,
  C extends string,
  P,
  M extends Member,
>({
  family,
  members,
  locationSearch,
  navigate,
  panelsLoaded,
  emptyFilters,
  defaultSampleFilters,
  cloneSampleFilter,
  genotypeGroups,
  sortColumns,
  freshOpenSearch,
  readSearch,
  searchUrl,
  resetUrl,
  analysis,
  locationProblem,
  onSearch,
}: DraftFilterSearchConfig<F, S, C, P, M>) => {
  // The family has no stable id: track the last (member set, URL search) applied so Back/Forward
  // returning to a fresh-open URL re-applies defaults while an explicit Reset stays cleared.
  const familyKey = useMemo(() => members.map((member) => member.sample_id).join('|'), [members]);
  const lastAppliedRef = useRef<{ familyKey: string; search: string } | null>(null);

  const [filters, setFilters] = useState(emptyFilters);
  const [draftFilters, setDraftFilters] = useState(emptyFilters);
  const [sampleFilters, setSampleFilters] = useState<Record<string, S>>({});
  const [sampleDraftFilters, setSampleDraftFilters] = useState<Record<string, S>>({});
  const [page, setPage] = useState(1);
  const [sort, setSort] = useState<ListSort<C> | null>(null);
  // Draft location filters that cannot be read, named under their fields instead of searched.
  const [draftLocationProblem, setDraftLocationProblem] = useState<P | null>(null);
  // Whether the filters were set from the URL or the fresh-open search; a search sent before
  // that runs unfiltered.
  const [searchReady, setSearchReady] = useState(false);

  const cloneSampleFilters = useCallback(
    (source: Record<string, Partial<S>>) =>
      Object.fromEntries(Object.entries(source).map(([sample, filter]) => [sample, cloneSampleFilter(filter)])),
    [cloneSampleFilter],
  );

  // The draft and the applied search, both set to `search`.
  const settle = useCallback(
    (search: FilterSearch<F, S>, nextPage: number, nextSort: ListSort<C> | null) => {
      setFilters(search.filters);
      setDraftFilters(search.filters);
      setSampleFilters(cloneSampleFilters(search.sampleFilters));
      setSampleDraftFilters(cloneSampleFilters(search.sampleFilters));
      setPage(nextPage);
      setSort(nextSort);
    },
    [cloneSampleFilters],
  );

  useEffect(() => {
    if (!family) return;
    const normalizedSearch = normalizeLocationSearch(locationSearch);
    const params = new URLSearchParams(normalizedSearch);
    const nextPage = parsePageParam(params);
    // No search in the URL: open on the type's default search once the panels have settled
    // (it may name a panel). Re-sync when navigating back to a fresh-open URL from another search,
    // while keeping an explicit Reset at the same URL cleared.
    if (isFreshOpenSearch(normalizedSearch)) {
      if (!panelsLoaded) return;
      if (
        lastAppliedRef.current?.familyKey === familyKey &&
        lastAppliedRef.current.search === normalizedSearch
      ) {
        return;
      }
      lastAppliedRef.current = { familyKey, search: normalizedSearch };
      settle(freshOpenSearch(), nextPage, readListSort(params, sortColumns));
      setSearchReady(true);
      return;
    }
    lastAppliedRef.current = { familyKey, search: normalizedSearch };
    settle(readSearch(params), nextPage, readListSort(params, sortColumns));
    setSearchReady(true);
  }, [family, locationSearch, familyKey, panelsLoaded, freshOpenSearch, readSearch, settle, sortColumns]);

  /** Apply a search: draft and list alike, and the URL. */
  const applySearchState = (search: FilterSearch<F, S>, nextPage: number, nextSort: ListSort<C> | null = sort) => {
    settle(search, nextPage, nextSort);
    navigate({ search: searchUrl(search, nextPage, nextSort, analysis) });
  };
  const applied = { filters, sampleFilters };

  const setDraftFilterValue = (name: keyof F, value: string) => {
    setDraftFilters((prev) => ({ ...prev, [name]: value }));
  };

  const toggleDraftFilterListValue = (key: keyof F, value: string) => {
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

  const setSampleDraftField = <K extends Exclude<keyof S, 'gt'>>(sample: string, field: K, value: S[K]) => {
    setSampleDraftFilters((prev) => ({ ...prev, [sample]: { ...prev[sample], [field]: value } }));
  };

  const handleGtToggle = (sample: string, group: GtGroupId, checked: boolean) => {
    setSampleDraftFilters((prev) => {
      const next = new Set(prev[sample]?.gt ?? []);
      genotypeGroups[group].forEach((gt) => (checked ? next.add(gt) : next.delete(gt)));
      return { ...prev, [sample]: { ...prev[sample], gt: Array.from(next) } };
    });
  };

  /** The draft as a preset or saved search sets it; "Apply filters" runs it. */
  const loadDraft = (search: FilterSearch<F, S>) => {
    setDraftFilters(search.filters);
    setSampleDraftFilters(cloneSampleFilters(search.sampleFilters));
  };

  /** The draft's filters updated and each member's filter set, as they are given. */
  const updateDraft = (update: SetStateAction<F>, nextSampleFilters: Record<string, S>) => {
    setDraftFilters(update);
    setSampleDraftFilters(nextSampleFilters);
  };

  /** Run a search the analyst asked for, from the list's first page. */
  const search = (next: FilterSearch<F, S>) => {
    onSearch?.(next);
    applySearchState(next, 1);
  };

  const handleApply = (event: FormEvent) => {
    event.preventDefault();
    const problem = locationProblem(draftFilters);
    setDraftLocationProblem(problem);
    if (problem !== null) return;
    search({ filters: draftFilters, sampleFilters: cloneSampleFilters(sampleDraftFilters) });
  };

  /** Run these filters at once, every member's filter at its default. */
  const runSearch = (nextFilters: F) => {
    if (!family) return;
    setDraftLocationProblem(null);
    search({ filters: nextFilters, sampleFilters: defaultSampleFilters(family.members) });
  };

  const handleReset = () => {
    if (!family) return;
    setDraftLocationProblem(null);
    const resetSampleFilters = defaultSampleFilters(family.members);
    const nextSearch = resetUrl(resetSampleFilters);
    // Record the reset target URL so arriving at that fresh-open URL does not re-apply defaults.
    lastAppliedRef.current = { familyKey, search: normalizeLocationSearch(nextSearch) };
    settle({ filters: emptyFilters, sampleFilters: resetSampleFilters }, 1, sort);
    setSearchReady(true);
    navigate({ search: nextSearch });
  };

  // Read another of the family's analyses: the filters stay, the list starts on its first page.
  const selectAnalysis = (next: string) => {
    setPage(1);
    navigate({ search: searchUrl(applied, 1, sort, next) });
  };

  /** Search another gene panel at once, with the applied filters as they are. */
  const applyPanel = (panelId: string) =>
    applySearchState({ ...applied, filters: { ...filters, panel_id: panelId } }, 1);

  // Sort the list by `column` on the server, from its first page.
  const sortBy = (column: C) => applySearchState(applied, 1, nextListSort(sort, column));

  const goToPage = (nextPage: number) => applySearchState(applied, nextPage);

  return {
    filters,
    draftFilters,
    sampleFilters,
    sampleDraftFilters,
    page,
    sort,
    searchReady,
    draftLocationProblem,
    applySearchState,
    applyPanel,
    setDraftFilterValue,
    toggleDraftFilterListValue,
    setSampleDraftField,
    handleGtToggle,
    loadDraft,
    updateDraft,
    handleApply,
    runSearch,
    handleReset,
    selectAnalysis,
    sortBy,
    goToPage,
  };
};
