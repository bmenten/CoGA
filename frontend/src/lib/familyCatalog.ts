import { useState } from 'react';
import { keepPreviousData, queryOptions, useQuery } from '@tanstack/react-query';
import api from './api';
import { apiPath, raw } from './apiPath';
import type { FamilyCatalogFiltersOut, FamilyCatalogPageOut } from './apiSchema.generated';

/** The orders `GET /families` lists families in; family ID breaks every tie. */
export type FamilyCatalogSort = 'family_id' | 'created_at' | 'samples';

/** Families on one page of the catalogue. */
export const FAMILY_CATALOG_PAGE_SIZE = 50;

/** Each filter's parameter, the same in `GET /families` and in the dashboard's own address. */
export const FAMILY_CATALOG_FILTER_PARAMS = {
  search: 'search',
  purpose: 'purpose',
  status: 'status',
  assignedTo: 'assigned_to',
  reviewedBy: 'reviewed_by',
  analysisType: 'analysis_type',
  signout: 'signout',
  importIncomplete: 'import_incomplete',
} as const;

/**
 * What the catalogue is narrowed to: a search (part of a family ID, a sample ID, a request
 * number or a project name), a purpose, a status (by key), an assignee (a user ID, `me` or `nobody`), a reviewer (a user ID), an
 * analysis type, whether an analysis (of that type) is `signed` or `unsigned`, and the families
 * whose last import did not complete (`true`). Unset, a filter lets every family through.
 */
export type FamilyCatalogFilters = Partial<Record<keyof typeof FAMILY_CATALOG_FILTER_PARAMS, string>>;

/** Which families a catalogue list reads: those the filters let through, of one project, or
 *  linked to none; in `sort` order. */
export interface FamilyCatalogScope extends FamilyCatalogFilters {
  projectId?: string;
  unassigned?: boolean;
  sort?: FamilyCatalogSort;
  descending?: boolean;
}

/** Sets each filter `filters` names on `params`, and takes an empty one off. */
export function setCatalogFilters(params: URLSearchParams, filters: FamilyCatalogFilters): void {
  for (const filter of Object.keys(FAMILY_CATALOG_FILTER_PARAMS) as (keyof FamilyCatalogFilters)[]) {
    if (!(filter in filters)) continue;
    const value = filters[filter];
    if (value) params.set(FAMILY_CATALOG_FILTER_PARAMS[filter], value);
    else params.delete(FAMILY_CATALOG_FILTER_PARAMS[filter]);
  }
}

function catalogParams(scope: FamilyCatalogScope, page: number, pageSize: number): URLSearchParams {
  const params = new URLSearchParams({ page: String(page), page_size: String(pageSize) });
  if (scope.projectId) params.set('project_id', scope.projectId);
  if (scope.unassigned) params.set('unassigned', 'true');
  setCatalogFilters(params, scope);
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
 * What the catalogue's filters offer (`GET /family-catalog/filters`): each purpose, status,
 * assignee and reviewer of a family the caller can see, and each analysis type one of them holds.
 * Under `['families', …]`, so a family's changed status or assignee refreshes it with the lists.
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
