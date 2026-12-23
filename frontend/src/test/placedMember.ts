import type { HaplotypeMemberLike, HaplotypeOrigin, HaplotypePlace, PlacedMember } from '../lib/haplotypeBlocks';

/** A place in the pedigree in full, as the haplotype response names it, with nothing to say but which of the
 * embryos' parents the member is, if any. */
export const placeOf = (parent_side: HaplotypeOrigin | null = null): HaplotypePlace => ({
  parent_side,
  parent_role: null,
  parents: [],
  mothers_family: false,
  open_sides: [],
  parents_related: null,
});

/** A member of a test family, with as much of its place in the pedigree as the test is about. */
export type TestMember = HaplotypeMemberLike & Partial<HaplotypePlace>;

/** The member with its place in full: nothing to say but what is given. */
export const placed = (member: TestMember): PlacedMember => ({
  ...placeOf(),
  ...member,
  parent_side: member.parent_side ?? null,
});
