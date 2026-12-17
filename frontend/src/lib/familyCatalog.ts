import { useEffect, useState } from 'react';
import { keepPreviousData, queryOptions, useQuery } from '@tanstack/react-query';
import api from './api';
import { apiPath, raw } from './apiPath';
import type { FamilyCatalogFiltersOut, FamilyCatalogPageOut } from './apiSchema.generated';

/** The orders `GET /families` lists families in; family ID breaks every tie. */
export type FamilyCatalogSort = 'family_id' | 'created_at' | 'samples';

/** Families on one page of the catalogue. */
export const FAMILY_CATALOG_PAGE_SIZE = 50;

/** How long the catalogue waits after the last keystroke before it searches. */
export const FAMILY_SEARCH_DEBOUNCE_MS = 300;

/**
 * What the catalogue's filters narrow it to: a status (by key), an assignee and a reviewer (by
 * user ID). Unset, a filter lets every family through.
 */
export interface FamilyCatalogFilters {
  status?: string;
  assignedTo?: string;
  reviewedBy?: string;
}

/**
 * Which families a catalogue list reads: those matching `search` (a family ID, a sample ID or a
 * project name) and the filters, of one project, or linked to none; in `sort` order.
 */
export interface FamilyCatalogScope extends FamilyCatalogFilters {
  search?: string;
  projectId?: string;
  unassigned?: boolean;
  sort?: FamilyCatalogSort;
  descending?: boolean;
}

function catalogParams(scope: FamilyCatalogScope, page: number, pageSize: number): URLSearchParams {
  const params = new URLSearchParams({ page: String(page), page_size: String(pageSize) });
  if (scope.search) params.set('search', scope.search);
  if (scope.projectId) params.set('project_id', scope.projectId);
  if (scope.unassigned) params.set('unassigned', 'true');
  if (scope.status) params.set('status', scope.status);
  if (scope.assignedTo) params.set('assigned_to', scope.assignedTo);
  if (scope.reviewedBy) params.set('reviewed_by', scope.reviewedBy);
  if (scope.sort) params.set('sort', scope.sort);
  if (scope.descending) params.set('descending', 'true');
  return params;
}

/**
 * One page of the family catalogue (`GET /families`). Under `['families', …]`, so whatever
 * invalidates the families invalidates it too; the page shown stays while the next loads.
 */
export function familyCatalogQuery(scope: FamilyCatalogScope, page: number, pageSize = FAMILY_CATALOG_PAGE_SIZE) {
  const params = catalogParams(scope, page, pageSize).toString();
  return queryOptions({
    queryKey: ['families', 'catalog', params],
    queryFn: async (): Promise<FamilyCatalogPageOut> =>
      (await api.get<FamilyCatalogPageOut>(apiPath`/families${raw(`?${params}`)}`)).data,
    placeholderData: keepPreviousData,
  });
}

/**
 * What the catalogue's filters offer (`GET /family-catalog/filters`): each status, assignee and
 * reviewer set on a family the caller can see. Under `['families', …]`, so a family's changed
 * status or assignee refreshes it with the lists.
 */
export const familyCatalogFiltersQuery = queryOptions({
  queryKey: ['families', 'catalog-filters'],
  queryFn: async (): Promise<FamilyCatalogFiltersOut> =>
    (await api.get<FamilyCatalogFiltersOut>(apiPath`/family-catalog/filters`)).data,
});

export interface FamilyCatalogPage {
  data: FamilyCatalogPageOut | undefined;
  isLoading: boolean;
  isFetching: boolean;
  error: unknown;
  page: number;
  setPage: (page: number) => void;
}

/**
 * The page of `scope` in view, and the means to turn it: back on the first page whenever the
 * scope changes (a new search, another sort).
 */
export function useFamilyCatalogPage(scope: FamilyCatalogScope, enabled = true): FamilyCatalogPage {
  const scopeKey = catalogParams(scope, 1, FAMILY_CATALOG_PAGE_SIZE).toString();
  const [paged, setPaged] = useState({ scopeKey, page: 1 });
  const page = paged.scopeKey === scopeKey ? paged.page : 1;
  const { data, isLoading, isFetching, error } = useQuery({ ...familyCatalogQuery(scope, page), enabled });
  return {
    data,
    isLoading,
    isFetching,
    error,
    page,
    setPage: (next: number) => setPaged({ scopeKey, page: next }),
  };
}

/** `value`, once it has stayed the same for `delayMs`. */
export function useDebouncedValue<T>(value: T, delayMs: number): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delayMs);
    return () => clearTimeout(timer);
  }, [value, delayMs]);
  return debounced;
}
