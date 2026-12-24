import type { IndicationReading, TrackIndication } from '../lib/haplotypeIndicationRisk';

/** What the PGT analysis read at an indication: no disease haplotype, no member's state, no embryo left
 * uncalled, nothing withheld, from the blocks of version `v1`, unless overridden. */
export const indicationReading = (overrides: Partial<IndicationReading> = {}): IndicationReading => ({
  diseaseHaplotypes: [],
  states: new Map(),
  oneSides: new Map(),
  uncalled: new Map(),
  withheld: null,
  blocksVersion: 'v1',
  ...overrides,
});

/**
 * One of the family's indications as the haplotype tracks show it: indication 1, dominant, with no
 * region of interest and nothing found by the PGT analysis (`indicationReading`), unless overridden.
 * Synthetic values.
 */
export const trackIndication = (overrides: Partial<TrackIndication> = {}): TrackIndication => ({
  position: 1,
  label: 'Disorder A',
  inheritanceModel: 'AD',
  region: null,
  reading: indicationReading(),
  ...overrides,
});
