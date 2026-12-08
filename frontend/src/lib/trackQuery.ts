import type { ParamsSerializerOptions } from 'axios';

/**
 * The filters a page's query string carries to its tracks. A key that repeats in the URL
 * (several review tags, classes or region flags) holds an array of its values, in order.
 */
export type TrackFilters = Record<string, string | string[]>;

/** Axios sends an array as repeated keys (`review_tag=a&review_tag=b`), the form the list endpoints read. */
export const REPEATED_KEY_PARAMS: ParamsSerializerOptions = { indexes: null };

/** Every `key=value` pair of the filters, a repeated key once per value. */
export const trackFilterPairs = (filters: TrackFilters): [string, string][] =>
  Object.entries(filters).flatMap(([key, value]): [string, string][] =>
    (Array.isArray(value) ? value : [value]).map((one) => [key, one]),
  );

/** The filters of a query string; a key that repeats keeps all its values. */
export const trackFiltersFromParams = (params: URLSearchParams): TrackFilters => {
  const filters: TrackFilters = Object.create(null);
  params.forEach((value, key) => {
    const kept = filters[key];
    filters[key] = kept === undefined ? value : [...(Array.isArray(kept) ? kept : [kept]), value];
  });
  return filters;
};
