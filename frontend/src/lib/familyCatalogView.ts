import { useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router';
import { FAMILY_CATALOG_FILTER_PARAMS, type FamilyCatalogFilters, setCatalogFilters } from './familyCatalog';

/** How long the catalogue waits after the last keystroke before it searches. */
export const FAMILY_SEARCH_DEBOUNCE_MS = 300;

export interface FamilyCatalogView {
  /** What the address narrows the catalogue to. */
  filters: FamilyCatalogFilters;
  /** Narrows it further, or lifts a filter given as `undefined`. */
  narrow: (change: FamilyCatalogFilters) => void;
  /** The search as typed; the address follows once the typing stops. */
  searchText: string;
  setSearchText: (text: string) => void;
}

/**
 * The search and filters of the family catalogue, held in the page's address: a narrowed list can
 * be bookmarked, and the browser's Back button returns to it from a family. A change replaces the
 * address, so Back leaves the page rather than undoing the filters one by one.
 */
export function useFamilyCatalogView(): FamilyCatalogView {
  const [params, setParams] = useSearchParams();
  const filters = Object.fromEntries(
    Object.entries(FAMILY_CATALOG_FILTER_PARAMS).map(([filter, param]) => [filter, params.get(param) ?? undefined]),
  ) as FamilyCatalogFilters;
  const searched = filters.search ?? '';
  const [searchText, setText] = useState(searched);
  const typing = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  // The address changed otherwise than by typing here (a link to the dashboard): its search shows.
  useEffect(() => {
    if (typing.current === undefined) setText((text) => (text.trim() === searched ? text : searched));
  }, [searched]);
  useEffect(() => () => clearTimeout(typing.current), []);

  // Every change also applies the text typed so far, so none waits for a timer that would write
  // an address read before it.
  const apply = (change: FamilyCatalogFilters) => {
    clearTimeout(typing.current);
    typing.current = undefined;
    const next = new URLSearchParams(params);
    setCatalogFilters(next, change);
    setParams(next, { replace: true });
  };

  return {
    filters,
    narrow: (change) => apply({ search: searchText.trim(), ...change }),
    searchText,
    setSearchText: (text) => {
      setText(text);
      clearTimeout(typing.current);
      typing.current = setTimeout(() => apply({ search: text.trim() }), FAMILY_SEARCH_DEBOUNCE_MS);
    },
  };
}
