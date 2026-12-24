/**
 * How a haplotype block is drawn: the lanes of a member's block, and the homolog of the embryos' parents
 * each lane shows. Which homologs carry the disease, and each member's state, the PGT analysis says
 * (backend/app/services/pgt_analysis.py).
 */
export type HaplotypeLane = 'hap1' | 'hap2';
export type HaplotypeOrigin = 'paternal' | 'maternal';

/**
 * Pedigree-aware colour class the backend assigns to each lane. When present it
 * overrides the role-based origin inference below — essential for relatives
 * (e.g. a grandparent) whose flat role does not encode their place in the
 * pedigree. ``untransmitted``/``unknown`` lanes carry no founder identity and are
 * rendered grey: the first holds none of the parents' homologs, the second may hold any.
 */
export type HaplotypeLineage = 'paternal' | 'maternal' | 'untransmitted' | 'unknown';

export interface HaplotypeSegmentLike {
  chr?: string | null;
  start: number;
  end: number;
  hap1: string;
  hap2: string;
  ps?: number | null;
  hap1_lineage?: HaplotypeLineage | string | null;
  hap2_lineage?: HaplotypeLineage | string | null;
  /** A male carries one copy of this block: chrX or chrY outside the pseudo-autosomal regions
   * of the family's assembly, as the backend marks each block. Absent or false: two copies. */
  hemizygous_in_males?: boolean | null;
}

/** The member whose blocks are drawn: its role and its sex tell the lanes. */
export interface HaplotypeMemberLike {
  sample_id: string;
  role?: string | null;
  sex?: string | null;
}

export interface HaplotypeSignature {
  origin: HaplotypeOrigin;
  value: string;
}

export const normalizeHaplotypeChrom = (chrom?: string | null): string =>
  String(chrom || '')
    .trim()
    .replace(/^chr/i, '')
    .toUpperCase();

const normalizeRole = (role?: string | null): string =>
  String(role || '')
    .trim()
    .toLowerCase();

export const normalizeSex = (sex?: string | null): 'male' | 'female' | 'unknown' => {
  const normalized = String(sex || '')
    .trim()
    .toLowerCase();
  if (['male', 'm', '1'].includes(normalized)) return 'male';
  if (['female', 'f', '2'].includes(normalized)) return 'female';
  return 'unknown';
};

const isXChrom = (chrom?: string | null): boolean => normalizeHaplotypeChrom(chrom) === 'X';

/**
 * A male has one X in this block: chrX outside the pseudo-autosomal regions, where the backend
 * marks the block `hemizygous_in_males` from its PAR table for the family's assembly. In a PAR a
 * son also carries his father's copy (on the father's X or Y), so a block in or reaching into a
 * PAR, or one on an assembly whose PARs are not known, is read on both lanes.
 */
const isMaleWithOneX = (member: HaplotypeMemberLike, segment: HaplotypeSegmentLike, chrom?: string | null): boolean =>
  normalizeSex(member.sex) === 'male' && isXChrom(chrom || segment.chr) && segment.hemizygous_in_males === true;

const haplotypeValue = (segment: HaplotypeSegmentLike, lane: HaplotypeLane): string => String(segment[lane] ?? '');

const isInformativeHaplotypeValue = (value: string): boolean => value.trim() !== '' && value !== '.';

const selectMaleXVisibleLane = (member: HaplotypeMemberLike, segment: HaplotypeSegmentLike): HaplotypeLane => {
  const role = normalizeRole(member.role);
  const preferredLane: HaplotypeLane = role === 'father' ? 'hap1' : 'hap2';
  const fallbackLane: HaplotypeLane = preferredLane === 'hap1' ? 'hap2' : 'hap1';
  return isInformativeHaplotypeValue(haplotypeValue(segment, preferredLane)) ? preferredLane : fallbackLane;
};

export const getRenderableHaplotypeLanes = (
  member: HaplotypeMemberLike,
  segment: HaplotypeSegmentLike,
  chrom?: string | null,
): HaplotypeLane[] => {
  if (isMaleWithOneX(member, segment, chrom)) {
    return [selectMaleXVisibleLane(member, segment)];
  }
  return ['hap1', 'hap2'];
};

const laneLineage = (segment: HaplotypeSegmentLike, lane: HaplotypeLane): string =>
  String((lane === 'hap1' ? segment.hap1_lineage : segment.hap2_lineage) ?? '')
    .trim()
    .toLowerCase();

export const getHaplotypeLaneSignature = (
  member: HaplotypeMemberLike,
  segment: HaplotypeSegmentLike,
  lane: HaplotypeLane,
  chrom?: string | null,
): HaplotypeSignature | null => {
  const value = haplotypeValue(segment, lane);
  if (!isInformativeHaplotypeValue(value)) return null;

  // A pedigree-aware lineage tag, when present, is authoritative — it already
  // accounts for transmission through the pedigree, which `role` cannot.
  const lineage = laneLineage(segment, lane);
  if (lineage === 'paternal') return { origin: 'paternal', value };
  if (lineage === 'maternal') return { origin: 'maternal', value };
  if (lineage === 'untransmitted' || lineage === 'unknown') return null;

  const role = normalizeRole(member.role);
  let origin: HaplotypeOrigin;
  if (isMaleWithOneX(member, segment, chrom)) {
    origin = role === 'father' ? 'paternal' : 'maternal';
  } else if (role === 'father') {
    origin = 'paternal';
  } else if (role === 'mother') {
    origin = 'maternal';
  } else {
    origin = lane === 'hap1' ? 'paternal' : 'maternal';
  }
  return { origin, value };
};
