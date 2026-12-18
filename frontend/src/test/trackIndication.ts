import type { TrackIndication } from '../lib/haplotypeIndicationRisk';

/**
 * One of the family's indications as the haplotype tracks read it: indication 1, dominant, with
 * no region of interest, no members' statuses and no embryo left uncalled, unless overridden.
 * Synthetic values.
 */
export const trackIndication = (overrides: Partial<TrackIndication> = {}): TrackIndication => ({
  position: 1,
  label: 'Disorder A',
  inheritanceModel: 'AD',
  region: null,
  members: [],
  mixedHomologs: new Map(),
  ...overrides,
});
