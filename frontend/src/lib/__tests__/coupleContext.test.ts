import { describe, expect, it } from 'vitest';

import { marksRelated } from '../coupleContext';
import cases from './fixtures/coupleContextCases.json';

// The backend reads the same cases (test_pgt_open_pedigree.py).
describe('a couple whose context marks the two as related', () => {
  it.each(cases.related)('reads “%s” as related', (context) => {
    expect(marksRelated(context)).toBe(true);
  });

  it.each(cases.not_related)('reads “%s” as nothing of the kind', (context) => {
    expect(marksRelated(context)).toBe(false);
  });

  it('reads a couple without a context as nothing of the kind', () => {
    expect([marksRelated(null), marksRelated(undefined)]).toEqual([false, false]);
  });
});
