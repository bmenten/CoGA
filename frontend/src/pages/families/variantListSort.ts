// The column a family's small-variant or SV list is sorted by on the server (the API's `sort` and
// `order`, backend/app/services/variant_list_sort.py): every page is a slice of that order, and
// the CSV export follows it. A column the server computes per row after its read is not
// sortable. A prioritised list is in its ranking's order and takes no sort.

export type SortOrder = 'asc' | 'desc';
export type ListSort<C extends string> = { column: C; order: SortOrder };

export const SMALL_VARIANT_SORT_COLUMNS = ['position'] as const;
export type SmallVariantSortColumn = (typeof SMALL_VARIANT_SORT_COLUMNS)[number];
export const STRUCTURAL_VARIANT_SORT_COLUMNS = [
  'position',
  'end',
  'length',
  'type',
  'source',
  'gene',
  'control_af',
] as const;
export type StructuralVariantSortColumn = (typeof STRUCTURAL_VARIANT_SORT_COLUMNS)[number];

// The query parameters of a sort: not a search of their own.
export const LIST_SORT_PARAMS: readonly string[] = ['sort', 'order'];

// The list's own order, without a sort: by position, ascending.
const OWN_ORDER = { column: 'position', order: 'asc' } as const;

/** The list's sort and how a header asks for another. */
export type ListSortControl<C extends string> = {
  sort: ListSort<C> | null;
  onSort: (column: C) => void;
};

const isSortColumn = <C extends string>(columns: readonly C[], value: string): value is C =>
  (columns as readonly string[]).includes(value);

/** The sort a URL names among `columns`; null for the list's own order. */
export const readListSort = <C extends string>(
  params: URLSearchParams,
  columns: readonly C[],
): ListSort<C> | null => {
  const column = params.get('sort');
  if (!column || !isSortColumn(columns, column)) return null;
  return { column, order: params.get('order') === 'desc' ? 'desc' : 'asc' };
};

/** Write `sort` into a list request's `params`: nothing for the list's own order, nor for a
 * prioritised list (`ranked`), whose order is its ranking. */
export const setListSortParams = <C extends string>(
  params: URLSearchParams,
  sort: ListSort<C> | null | undefined,
  ranked: boolean,
) => {
  if (!sort || ranked) return;
  params.set('sort', sort.column);
  params.set('order', sort.order);
};

/** The sort after a click on `column`'s header: the other direction of the column the list is
 * in (its own order is position ascending), ascending for another column. */
export const nextListSort = <C extends string>(current: ListSort<C> | null, column: C): ListSort<C> => {
  const shown: { column: string; order: SortOrder } = current ?? OWN_ORDER;
  return shown.column === column ? { column, order: shown.order === 'asc' ? 'desc' : 'asc' } : { column, order: 'asc' };
};

/** A header's sort control: the arrow it shows, what a click does, and a hint. */
export type ColumnSort = { indicator: string; onSort: () => void; note?: string };

/** `column`'s header control in a server-sorted list. */
export const listColumnSort = <C extends string>(control: ListSortControl<C>, column: C): ColumnSort => {
  const shown: { column: string; order: SortOrder } = control.sort ?? OWN_ORDER;
  return {
    indicator: shown.column === column ? (shown.order === 'asc' ? '▲' : '▼') : '',
    onSort: () => control.onSort(column),
  };
};
