// What the server says of a NIPT's pregnancy (backend `analysis_pregnancy`). Synthetic values.
import type { PregnancyOut } from '../lib/apiSchema.generated';

/** A pregnancy within the validated population, or as `overrides` make it. */
export const aPregnancy = (analysis: string, overrides: Partial<PregnancyOut> = {}): PregnancyOut => ({
  analysis,
  fetuses: ['FETUS1'],
  facts: { gestational_age: '13+2', circumstances: [] },
  population: 'within',
  statement:
    'Within the validated population: 13 weeks + 2 days at sampling; 1 fetus; no special circumstances known.',
  ...overrides,
});

/** Nothing stated: not known to be within the validated population. */
export const NOT_STATED: Partial<PregnancyOut> = {
  facts: { gestational_age: null, circumstances: null },
  population: 'unknown',
  statement:
    'Not known to be within the validated population: gestational age at sampling not stated; 1 fetus; special circumstances not stated.',
};
