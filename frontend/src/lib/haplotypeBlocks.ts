/**
 * What the haplotype blocks show of a family's members at a region: which homologs of the embryos' parents
 * each one carries, and where a block leaves that open. The browser's twin of
 * backend/app/services/pgt_haplotype_blocks.py. `diseaseHaplotype.ts` reads which homologs carry the
 * disease from it, and `haplotypeRisk.ts` each member's call.
 */
import type { HaplotypeSample } from './apiSchema.generated';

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

export interface HaplotypeSampleLike {
  sample: string;
  /** Whether haplotype blocks of the sample are stored, on any chromosome. */
  has_blocks?: boolean;
  segments: HaplotypeSegmentLike[];
}

export interface HaplotypeMemberLike {
  sample_id: string;
  person_id?: string | null;
  role?: string | null;
  /** Paternal for the embryos' father, maternal for their mother, as the haplotype response names
   * them (`readIndicationRisks`): a grandparent's role is father or mother too. */
  parent_side?: HaplotypeOrigin | null;
  /** The embryos' donor, who has no sample (`ruleMembers`). */
  donor?: boolean;
  affected?: boolean | null;
  sex?: string | null;
  clinical_status?: string | null;
  carrier_status?: string | boolean | null;
  carrier_type?: string | null;
}

/** A member's place in the pedigree of the embryos, as the haplotype response names it:
 * - `parent_side`: paternal for the embryos' father, maternal for their mother;
 * - `parent_role`: whether a parent-child link names the member as a father or as a mother;
 * - `parents`: every sample of the member's recorded parents;
 * - `mothers_family`: the embryos' mother, or one of her family: one who can have no homolog of their
 *   father;
 * - `open_sides`: the side of the embryos' parent this member is not recorded as a relative of, though it
 *   may be one: a parent of its own the record leaves open may be that one, or of that one's family;
 * - `parents_related`: of the embryos' parents, that the record relates the two, and on which chromosomes
 *   a homolog may have come down to both. */
export type HaplotypePlace = Pick<
  HaplotypeSample,
  'parent_side' | 'parent_role' | 'parents' | 'mothers_family' | 'open_sides' | 'parents_related'
>;

/** A member with its place: what tells which homologs carry the disease reads it, and a place left out
 * would read as nothing speaking against a clear call. */
export type PlacedMember = HaplotypeMemberLike & HaplotypePlace;

export interface HaplotypeRiskRegion {
  chr?: string | null;
  start: number;
  end: number;
}

export interface HaplotypeSignature {
  origin: HaplotypeOrigin;
  value: string;
}

export const SIDES: readonly HaplotypeOrigin[] = ['paternal', 'maternal'];

export const normalizeHaplotypeChrom = (chrom?: string | null): string =>
  String(chrom || '')
    .trim()
    .replace(/^chr/i, '')
    .toUpperCase();

export const isKnownNonCarrier = (member: Pick<HaplotypeMemberLike, 'carrier_status'>): boolean =>
  member.carrier_status === 'not_carrier' || member.carrier_status === false;

export const normalizeRole = (role?: string | null): string =>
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
export const isMaleWithOneX = (member: HaplotypeMemberLike, segment: HaplotypeSegmentLike, chrom?: string | null): boolean =>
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

export const laneLineage = (segment: HaplotypeSegmentLike, lane: HaplotypeLane): string =>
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

export const signatureKey = (signature: HaplotypeSignature): string => `${signature.origin}:${signature.value}`;

export const signatureFromKey = (key: string): HaplotypeSignature | null => {
  const [origin, value] = key.split(':');
  if ((origin !== 'paternal' && origin !== 'maternal') || !value) return null;
  return { origin, value };
};

export const segmentOverlapsRegion = (segment: HaplotypeSegmentLike, region: HaplotypeRiskRegion): boolean => {
  const segmentChrom = normalizeHaplotypeChrom(segment.chr);
  const regionChrom = normalizeHaplotypeChrom(region.chr);
  if (segmentChrom && regionChrom && segmentChrom !== regionChrom) return false;
  return segment.end >= region.start && segment.start <= region.end;
};

export const buildSegmentMap = (samples: HaplotypeSampleLike[]): Map<string, HaplotypeSegmentLike[]> =>
  new Map(samples.map((sample) => [sample.sample, sample.segments || []]));

// A lane value names one of a parent's homologs only when it is a homolog label (0, 1, …).
// The trio block builder writes '?' for a side whose inherited homolog is not confirmed yet,
// and '.' (a deleted homolog) or '' (no value) name none either.
export const isHomologLabel = (value: string): boolean => /^\d+$/.test(value);

interface HomologInRegion {
  signature: HaplotypeSignature;
  /** The extent of the block the homolog was seen in. */
  start: number;
  end: number;
}

/** The member's blocks over the region, each with the lanes it is read on. */
export const blocksInRegion = (
  member: HaplotypeMemberLike,
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): { segment: HaplotypeSegmentLike; lanes: HaplotypeLane[] }[] =>
  (segmentsBySample.get(member.sample_id) || [])
    .filter((segment) => segmentOverlapsRegion(segment, region))
    .map((segment) => ({ segment, lanes: getRenderableHaplotypeLanes(member, segment, region.chr || segment.chr) }));

/** The homologs a member carries in its blocks over the region, each with its block's extent.
 * A grey lane (untransmitted or unknown lineage) and a lane without a homolog label carry
 * none: there the member's haplotype is missing data, not a homolog it does not carry. */
export const homologsInRegion = (
  member: HaplotypeMemberLike,
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): HomologInRegion[] => {
  const homologs: HomologInRegion[] = [];
  blocksInRegion(member, segmentsBySample, region).forEach(({ segment, lanes }) => {
    lanes.forEach((lane) => {
      const signature = getHaplotypeLaneSignature(member, segment, lane, region.chr || segment.chr);
      if (!signature || !isHomologLabel(signature.value)) return;
      homologs.push({ signature, start: segment.start, end: segment.end });
    });
  });
  return homologs;
};

/**
 * Whether a lane of the member's blocks over the region is of unknown lineage: it may hold any
 * homolog of the parents, so what the member does not carry there cannot be said (an aunt read
 * from one grandparent). An untransmitted lane is told: it holds none of theirs.
 */
export const hasLaneOf = (
  lineage: 'unknown' | 'untransmitted',
  member: HaplotypeMemberLike,
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): boolean =>
  blocksInRegion(member, segmentsBySample, region).some(({ segment, lanes }) =>
    lanes.some((lane) => laneLineage(segment, lane) === lineage),
  );

export const carriedSignatureKeysForMember = (
  member: HaplotypeMemberLike,
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
  origin?: HaplotypeOrigin,
): Set<string> => {
  const keys = new Set<string>();
  homologsInRegion(member, segmentsBySample, region).forEach(({ signature }) => {
    if (origin && signature.origin !== origin) return;
    keys.add(signatureKey(signature));
  });
  return keys;
};

/**
 * Whether the spans reach every position of the region. Extents are read inclusively, like the
 * overlap test above, and spans that abut (end + 1 = next start) are contiguous; any other gap,
 * or a region only partly reached, is not covered.
 */
export const coversRegion = (spans: { start: number; end: number }[], region: HaplotypeRiskRegion): boolean => {
  if (!(region.end >= region.start)) return false;
  let coveredTo = region.start - 1;
  for (const span of [...spans].sort((a, b) => a.start - b.start)) {
    if (span.start > coveredTo + 1) return false;
    coveredTo = Math.max(coveredTo, span.end);
    if (coveredTo >= region.end) return true;
  }
  return false;
};
