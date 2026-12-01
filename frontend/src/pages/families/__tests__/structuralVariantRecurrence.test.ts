// How the SV list, its cards and its filter write how many other families in CoGA carry an
// SV (VariantOut.sv_recurrence).
import { describe, expect, it } from 'vitest';

import { formatSvRecurrence } from '../structuralVariantRecurrence';

describe('formatSvRecurrence', () => {
  it.each([
    [null, '—'],
    [{ other_families: 0, other_samples: 0 }, 'No other family'],
    [{ other_families: 1, other_samples: 1 }, '1 family · 1 sample'],
    [{ other_families: 3, other_samples: 5 }, '3 families · 5 samples'],
  ])('writes %j as %s', (recurrence, expected) => {
    expect(formatSvRecurrence(recurrence)).toBe(expected);
  });
});
