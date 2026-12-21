import type { TrackIndication } from '../lib/haplotypeIndicationRisk';

/**
 * One of the family's indications as the haplotype tracks read it: indication 1, dominant, with
 * no region of interest, no members' statuses, no embryo left uncalled and its disease haplotype
 * not withheld, unless overridden.
 * Synthetic values.
 */
export const trackIndication = (overrides: Partial<TrackIndication> = {}): TrackIndication => ({
  position: 1,
  label: 'Disorder A',
  inheritanceModel: 'AD',
  region: null,
  members: [],
  uncalled: new Map(),
  diseaseHaplotypeWithheld: null,
  ...overrides,
});
