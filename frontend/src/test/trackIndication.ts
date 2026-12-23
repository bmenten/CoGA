import type { TrackIndication } from '../lib/haplotypeIndicationRisk';
import type { HaplotypeMemberLike } from '../lib/haplotypeBlocks';

/**
 * One of the family's indications as the haplotype tracks read it: indication 1, dominant, with
 * no region of interest, no donor's status, no members' statuses, no embryo left uncalled and its
 * disease haplotype not withheld, unless overridden. A member given without a `person_id` is a person
 * of its own. Synthetic values.
 */
export const trackIndication = ({
  members = [],
  ...overrides
}: Partial<Omit<TrackIndication, 'members'>> & { members?: HaplotypeMemberLike[] } = {}): TrackIndication => ({
  position: 1,
  label: 'Disorder A',
  inheritanceModel: 'AD',
  clearDonor: null,
  region: null,
  members: members.map((member) => ({ ...member, person_id: member.person_id ?? member.sample_id })),
  uncalled: new Map(),
  diseaseHaplotypeWithheld: null,
  ...overrides,
});
