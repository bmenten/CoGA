// The server-side sort of the family's small-variant and SV lists (variantListSort): what a URL
// names, what a header click asks for, and what the list request and its CSV export carry: the
// sort, and none for a prioritised list, whose order is its ranking.
import { describe, expect, it } from 'vitest';
import { buildSmallVariantQueryParams, createEmptySmallFilters } from '../smallVariantFilterState';
import { buildStructuralVariantQueryParams, createEmptyStructuralFilters } from '../structuralVariantSearch';
import {
  SMALL_VARIANT_SORT_COLUMNS,
  STRUCTURAL_VARIANT_SORT_COLUMNS,
  listColumnSort,
  nextListSort,
  readListSort,
} from '../variantListSort';

describe('readListSort', () => {
  it('reads a column the list sorts by and its order, ascending unless descending', () => {
    const read = (query: string) => readListSort(new URLSearchParams(query), STRUCTURAL_VARIANT_SORT_COLUMNS);
    expect(read('sort=length&order=desc')).toEqual({ column: 'length', order: 'desc' });
    expect(read('sort=length')).toEqual({ column: 'length', order: 'asc' });
    expect(read('sort=length&order=sideways')).toEqual({ column: 'length', order: 'asc' });
  });

  it('reads no sort where the URL names none, or a column the list does not sort by', () => {
    expect(readListSort(new URLSearchParams(''), SMALL_VARIANT_SORT_COLUMNS)).toBeNull();
    expect(readListSort(new URLSearchParams('sort=gene'), SMALL_VARIANT_SORT_COLUMNS)).toBeNull();
    expect(readListSort(new URLSearchParams('sort=recurrence'), STRUCTURAL_VARIANT_SORT_COLUMNS)).toBeNull();
  });
});

describe('nextListSort', () => {
  it('flips the column the list is in, its own order being position ascending', () => {
    expect(nextListSort(null, 'position')).toEqual({ column: 'position', order: 'desc' });
    expect(nextListSort({ column: 'position', order: 'desc' }, 'position')).toEqual({ column: 'position', order: 'asc' });
    expect(nextListSort({ column: 'end', order: 'asc' }, 'end')).toEqual({ column: 'end', order: 'desc' });
  });

  it('sorts by another column ascending', () => {
    expect(nextListSort(null, 'length')).toEqual({ column: 'length', order: 'asc' });
    expect(nextListSort({ column: 'end', order: 'desc' }, 'gene')).toEqual({ column: 'gene', order: 'asc' });
  });
});

describe('listColumnSort', () => {
  it('marks the column the list is in', () => {
    const onSort = () => undefined;
    expect(listColumnSort({ sort: null, onSort }, 'position').indicator).toBe('▲');
    expect(listColumnSort({ sort: null, onSort }, 'end').indicator).toBe('');
    expect(listColumnSort({ sort: { column: 'end', order: 'desc' }, onSort }, 'end').indicator).toBe('▼');
    expect(listColumnSort({ sort: { column: 'end', order: 'desc' }, onSort }, 'position').indicator).toBe('');
  });
});

describe('the list request', () => {
  const small = (prioritize: string) =>
    new URLSearchParams(
      buildSmallVariantQueryParams({ ...createEmptySmallFilters(), prioritize }, {}, 1, undefined, null, {
        column: 'position',
        order: 'desc',
      }).toString(),
    );
  const structural = (prioritize: string) =>
    new URLSearchParams(
      buildStructuralVariantQueryParams({ ...createEmptyStructuralFilters(), prioritize }, {}, 1, true, {
        column: 'control_af',
        order: 'asc',
      }).toString(),
    );

  it('carries the sort', () => {
    expect([small('').get('sort'), small('').get('order')]).toEqual(['position', 'desc']);
    expect([structural('').get('sort'), structural('').get('order')]).toEqual(['control_af', 'asc']);
  });

  it('carries none for a prioritised list, whose order is its ranking', () => {
    expect(small('true').has('sort')).toBe(false);
    expect(small('true').has('order')).toBe(false);
    expect(structural('true').has('sort')).toBe(false);
  });

  it('carries none without a sort', () => {
    const params = buildStructuralVariantQueryParams(createEmptyStructuralFilters(), {}, 1, true);
    expect(params.has('sort')).toBe(false);
    expect(params.has('order')).toBe(false);
  });
});
