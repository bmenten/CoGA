import type { FamilyIndicationOut } from './apiSchema.generated';
import { isAffectedMember, isCarrierStatus } from './familyMembers';

export type HaplotypeLane = 'hap1' | 'hap2';
export type HaplotypeOrigin = 'paternal' | 'maternal';
export type HaplotypeInheritanceMode =
  | 'dominant'
  | 'recessive'
  | 'x_linked_dominant'
  | 'x_linked_recessive'
  | 'unknown';
export type DiseaseHaplotypeKind = 'dominant' | 'recessive-maternal' | 'recessive-paternal' | 'x-linked';
export type HaplotypeRiskState = 'affected_or_at_risk' | 'carrier' | 'unaffected_non_carrier' | 'uninformative';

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
  /** One who may be the embryos' father, where none is recorded: the father of another child of their
   * mother, or a father by his role whom no recorded link joins to her. */
  may_be_father?: boolean;
  /** The embryos' mother, or one of her family: one who can have no homolog of their father. */
  mothers_family?: boolean;
  /** The side of the embryos' parent this member is not recorded as a relative of, though it may be
   * one: a parent of its own the record leaves open may be that one, or of that one's family. */
  open_sides?: HaplotypeOrigin[];
  /** Of the embryos' parents: that the record relates the two, and on which chromosomes a homolog may
   * have come down to both. */
  parents_related?: 'any' | 'autosomes' | null;
  /** The embryos' donor, who has no sample (`withClearDonor`). */
  donor?: boolean;
  affected?: boolean | null;
  sex?: string | null;
  clinical_status?: string | null;
  carrier_status?: string | boolean | null;
  carrier_type?: string | null;
}

export interface HaplotypeRiskRegion {
  chr?: string | null;
  start: number;
  end: number;
}

export interface HaplotypeSignature {
  origin: HaplotypeOrigin;
  value: string;
}

export interface DiseaseHaplotypeSignature extends HaplotypeSignature {
  kind: DiseaseHaplotypeKind;
}

export interface DiseaseHaplotypeModel {
  mode: HaplotypeInheritanceMode;
  signatures: DiseaseHaplotypeSignature[];
  informative: boolean;
  /** The sides where a homolog that is no disease haplotype may still carry the disease, as the
   * statuses are recorded: no member is called clear there. */
  undecidedSides: readonly HaplotypeOrigin[];
  /** The side of a donor stated to be without the disease (`withClearDonor`). */
  clearDonorSide: HaplotypeOrigin | null;
}

/** The embryos' donor an X-linked recessive indication states to be without its disease: an egg donor
 * who is not a carrier, or a sperm donor who is unaffected. */
export type ClearDonor = NonNullable<FamilyIndicationOut['clear_donor']>;

const SIDES: readonly HaplotypeOrigin[] = ['paternal', 'maternal'];
const DONOR_SIDES: Record<ClearDonor, HaplotypeOrigin> = { egg: 'maternal', sperm: 'paternal' };

export const normalizeHaplotypeChrom = (chrom?: string | null): string =>
  String(chrom || '')
    .trim()
    .replace(/^chr/i, '')
    .toUpperCase();

export const normalizeHaplotypeInheritance = (inheritanceModel?: string | null): HaplotypeInheritanceMode => {
  const normalized = String(inheritanceModel || '')
    .trim()
    .toUpperCase()
    .replace(/[\s-]+/g, '_');
  if (!normalized) return 'unknown';
  if (['AD', 'AUTOSOMAL_DOMINANT', 'DOMINANT'].includes(normalized)) return 'dominant';
  if (['AR', 'AUTOSOMAL_RECESSIVE', 'RECESSIVE'].includes(normalized)) return 'recessive';
  if (['XLD', 'X_LINKED_DOMINANT', 'XL_DOMINANT'].includes(normalized)) {
    return 'x_linked_dominant';
  }
  if (['XLR', 'X_LINKED_RECESSIVE', 'XL_RECESSIVE', 'X_LINKED'].includes(normalized)) {
    return 'x_linked_recessive';
  }
  return 'unknown';
};

/**
 * Where a track reads the disease haplotype: the indication's region of interest, placed on a
 * chromosome, when the indication has an inheritance model the haplotypes trace. Without either
 * the track reads no risk, as the PGT analysis calls no embryo (pgt_analysis.py): no locus and no
 * model is assumed.
 */
export const riskLocus = (
  region: HaplotypeRiskRegion | null | undefined,
  inheritanceModel: string | null | undefined,
): HaplotypeRiskRegion | null =>
  region?.chr && normalizeHaplotypeInheritance(inheritanceModel) !== 'unknown' ? region : null;

const isKnownNonCarrier = (member: Pick<HaplotypeMemberLike, 'carrier_status'>): boolean =>
  member.carrier_status === 'not_carrier' || member.carrier_status === false;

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

const signatureKey = (signature: HaplotypeSignature): string => `${signature.origin}:${signature.value}`;

const signatureFromKey = (key: string): HaplotypeSignature | null => {
  const [origin, value] = key.split(':');
  if ((origin !== 'paternal' && origin !== 'maternal') || !value) return null;
  return { origin, value };
};

const segmentOverlapsRegion = (segment: HaplotypeSegmentLike, region: HaplotypeRiskRegion): boolean => {
  const segmentChrom = normalizeHaplotypeChrom(segment.chr);
  const regionChrom = normalizeHaplotypeChrom(region.chr);
  if (segmentChrom && regionChrom && segmentChrom !== regionChrom) return false;
  return segment.end >= region.start && segment.start <= region.end;
};

const buildSegmentMap = (samples: HaplotypeSampleLike[]): Map<string, HaplotypeSegmentLike[]> =>
  new Map(samples.map((sample) => [sample.sample, sample.segments || []]));

// A lane value names one of a parent's homologs only when it is a homolog label (0, 1, …).
// The trio block builder writes '?' for a side whose inherited homolog is not confirmed yet,
// and '.' (a deleted homolog) or '' (no value) name none either.
const isHomologLabel = (value: string): boolean => /^\d+$/.test(value);

interface HomologInRegion {
  signature: HaplotypeSignature;
  /** The extent of the block the homolog was seen in. */
  start: number;
  end: number;
}

/** The homologs a member carries in its blocks over the region, each with its block's extent.
 * A grey lane (untransmitted or unknown lineage) and a lane without a homolog label carry
 * none: there the member's haplotype is missing data, not a homolog it does not carry. */
const homologsInRegion = (
  member: HaplotypeMemberLike,
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): HomologInRegion[] => {
  const homologs: HomologInRegion[] = [];
  const segments = segmentsBySample.get(member.sample_id) || [];
  segments.forEach((segment) => {
    if (!segmentOverlapsRegion(segment, region)) return;
    getRenderableHaplotypeLanes(member, segment, region.chr || segment.chr).forEach((lane) => {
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
const hasLaneOf = (
  lineage: 'unknown' | 'untransmitted',
  member: HaplotypeMemberLike,
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): boolean =>
  (segmentsBySample.get(member.sample_id) || []).some(
    (segment) =>
      segmentOverlapsRegion(segment, region) &&
      getRenderableHaplotypeLanes(member, segment, region.chr || segment.chr).some(
        (lane) => laneLineage(segment, lane) === lineage,
      ),
  );

const carriedSignatureKeysForMember = (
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
 * Whether the member's blocks name a homolog of this parental side at every position of the
 * region. Block extents are read inclusively, like the overlap test above, and blocks that
 * abut (end + 1 = next start) are contiguous; any other gap, or a region only partly
 * reached, is not covered.
 */
const coversRegionOnSide = (
  homologs: HomologInRegion[],
  region: HaplotypeRiskRegion,
  origin: HaplotypeOrigin,
): boolean => {
  if (!(region.end >= region.start)) return false;
  const spans = homologs
    .filter((homolog) => homolog.signature.origin === origin)
    .sort((a, b) => a.start - b.start);
  let coveredTo = region.start - 1;
  for (const span of spans) {
    if (span.start > coveredTo + 1) return false;
    coveredTo = Math.max(coveredTo, span.end);
    if (coveredTo >= region.end) return true;
  }
  return false;
};

const isEmbryo = (member: HaplotypeMemberLike): boolean => normalizeRole(member.role) === 'embryo';

/** The one X a male member has, as the colouring labels it: his mother's, or, for the father
 * himself, the family's paternal side. */
const maleXOrigin = (member: HaplotypeMemberLike): HaplotypeOrigin =>
  normalizeRole(member.role) === 'father' ? 'paternal' : 'maternal';

const intersectCandidateKeys = (
  members: HaplotypeMemberLike[],
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
  origin?: HaplotypeOrigin,
): string[] => {
  let intersection: Set<string> | null = null;
  for (const member of members) {
    const keys = carriedSignatureKeysForMember(member, segmentsBySample, region, origin);
    // A member that contributes no in-region signatures (e.g. a relative greyed by
    // the lineage service — unknown/untransmitted on both lanes, or off-region) is
    // simply non-informative for this intersection, NOT a hard zeroing event. The
    // previous `return []` let one greyed affected relative collapse an otherwise
    // resolvable disease call to uninformative (a missed clinical highlight).
    if (keys.size === 0) continue;
    if (!intersection) {
      intersection = new Set(keys);
      continue;
    }
    intersection = new Set(Array.from(intersection).filter((key) => keys.has(key)));
  }
  // Only when NO member contributed any signature is the call genuinely empty.
  return Array.from(intersection || []);
};

const removeKnownNonRiskCarriers = (
  candidates: string[],
  members: HaplotypeMemberLike[],
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): string[] => {
  const nonRiskMembers = members.filter((member) => !isAffectedMember(member) && isKnownNonCarrier(member));
  if (nonRiskMembers.length === 0) return candidates;
  return candidates.filter(
    (candidate) =>
      !nonRiskMembers.some((member) => carriedSignatureKeysForMember(member, segmentsBySample, region).has(candidate)),
  );
};

const uniqueSignature = (candidates: string[]): HaplotypeSignature | null => {
  if (candidates.length !== 1) return null;
  return signatureFromKey(candidates[0]);
};

type StatusLike = Omit<HaplotypeMemberLike, 'sample_id' | 'person_id'>;

/** A member told by its person, or by its sample where that is the only one of its person. */
type PersonLike =
  | { person_id: string; sample_id?: string }
  | Pick<HaplotypeMemberLike, 'person_id' | 'sample_id'>;

/** The person a sample is of: two samples of one person count once. */
const personOf = ({ person_id, sample_id }: PersonLike): string | undefined => person_id || sample_id;

const embryosParent = <Member extends Pick<HaplotypeMemberLike, 'parent_side'>>(
  members: readonly Member[],
  origin: HaplotypeOrigin,
): Member[] =>
  members.filter((member) => member.parent_side === origin);

/** On a homolog at least: an affected member's or a carrier's. */
export const hasTheDisease = (member: StatusLike): boolean =>
  isAffectedMember(member) || isCarrierStatus(member.carrier_status);

/** Whether the pedigree relates the embryos' parents, through whom a homolog of the region may have come
 * down to both: where a man has one X, not from his father. In a pseudo-autosomal region he has a
 * homolog of his father's too. */
const parentsRelated = (
  members: readonly HaplotypeMemberLike[],
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): boolean => {
  const oneX = [...segmentsBySample.values()]
    .flat()
    .filter((segment) => segmentOverlapsRegion(segment, region))
    .every((segment) => segment.hemizygous_in_males === true);
  return members.some(({ parents_related: related }) => related === 'any' || (!oneX && related === 'autosomes'));
};

/** Whether the embryos' parent on this side is recorded as without the disease on any homolog: on one
 * sample as not a carrier, or a father under X-linked recessive as unaffected, and on none as affected
 * or as a carrier. Of two people the embryos name there, each. */
export const isRecordedClear = (
  members: readonly (StatusLike & PersonLike)[],
  mode: HaplotypeInheritanceMode,
  origin: HaplotypeOrigin,
): boolean => {
  const parents = embryosParent(members, origin);
  if (parents.some(hasTheDisease)) return false;
  const unaffectedIsClear = mode === 'x_linked_recessive' && origin === 'paternal';
  const clear = new Set(
    parents
      .filter(
        (parent) => isKnownNonCarrier(parent) || (unaffectedIsClear && parent.clinical_status === 'unaffected'),
      )
      .map(personOf),
  );
  return clear.size > 0 && parents.every((parent) => clear.has(personOf(parent)));
};

/** Whether the members who carry the disease may all have it from the embryos' parent on this side, on a
 * homolog one of them is not seen to carry (`_may_share_an_unseen_homolog` in pgt_embryo_calls.py). */
const mayShareAnUnseenHomolog = (
  contributing: HaplotypeMemberLike[],
  side: HaplotypeOrigin,
  members: HaplotypeMemberLike[],
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): boolean => {
  const seen = contributing
    .filter(
      (member) => !member.open_sides?.includes(side) || !hasLaneOf('untransmitted', member, segmentsBySample, region),
    )
    .map((member) => carriedSignatureKeysForMember(member, segmentsBySample, region, side));
  if (seen.length === contributing.length) return false;
  if (!seen.length) return true;
  const shared = [...seen[0]].filter((key) => seen.every((keys) => keys.has(key)));
  return removeKnownNonRiskCarriers(shared, members, segmentsBySample, region).length > 0;
};

export const isDominant = (mode: HaplotypeInheritanceMode): mode is 'dominant' | 'x_linked_dominant' =>
  mode === 'dominant' || mode === 'x_linked_dominant';

/** The members who tell the disease haplotype of a dominant disorder: the affected ones and the obligate
 * carriers, by the status of any sample of the person. */
export const dominantInformative = <T extends StatusLike & PersonLike>(members: readonly T[]): T[] => {
  const people = new Set(
    members
      .filter(
        (member) =>
          isAffectedMember(member) || (isCarrierStatus(member.carrier_status) && member.carrier_type === 'obligate'),
      )
      .map(personOf),
  );
  return members.filter((member) => people.has(personOf(member)));
};

/** The disease haplotype under a dominant model (none: not resolved), and the undecided sides: one the
 * disease may have come from instead, unseen, so that none is resolved; else that of the parent it is
 * not read on, where the pedigree relates the two. */
const inferDominant = (
  mode: 'dominant' | 'x_linked_dominant',
  members: HaplotypeMemberLike[],
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): Pick<DiseaseHaplotypeModel, 'signatures' | 'undecidedSides'> => {
  // The haplotype is on one of a member's two homologs: a member with a lane nothing tells of may
  // carry it there, and rules out none of the others' homologs.
  const contributing = dominantInformative(members).filter(
    (member) =>
      carriedSignatureKeysForMember(member, segmentsBySample, region).size > 0 &&
      !hasLaneOf('unknown', member, segmentsBySample, region),
  );
  const distinctPersons = new Set(contributing.map(personOf));
  if (distinctPersons.size < 2) return { signatures: [], undecidedSides: [] };
  const candidates = removeKnownNonRiskCarriers(
    intersectCandidateKeys(contributing, segmentsBySample, region),
    members,
    segmentsBySample,
    region,
  );
  const signature = uniqueSignature(candidates);
  const notClear = SIDES.filter((side) => !isRecordedClear(members, mode, side));
  const unseen = notClear.filter((side) =>
    mayShareAnUnseenHomolog(contributing, side, members, segmentsBySample, region),
  );
  if (!signature || unseen.length) return { signatures: [], undecidedSides: unseen };
  const related = parentsRelated(members, segmentsBySample, region);
  return {
    signatures: [{ ...signature, kind: mode === 'x_linked_dominant' ? 'x-linked' : 'dominant' }],
    undecidedSides: notClear.filter((side) => related && side !== signature.origin),
  };
};

const RECESSIVE_KINDS = {
  recessive: { paternal: 'recessive-paternal', maternal: 'recessive-maternal' },
  x_linked_recessive: { paternal: 'x-linked', maternal: 'x-linked' },
} as const satisfies Partial<Record<HaplotypeInheritanceMode, Record<HaplotypeOrigin, DiseaseHaplotypeKind>>>;
type RecessiveMode = keyof typeof RECESSIVE_KINDS;

const affectedOfSex = (members: HaplotypeMemberLike[], sex: 'male' | 'female'): HaplotypeMemberLike[] =>
  members.filter((member) => isAffectedMember(member) && normalizeSex(member.sex) === sex);

/** The members the rules read: with them, as the embryos' parent on that side, the donor the
 * indication states to be without the disease (`with_clear_donor` in pgt_embryo_calls.py). None where
 * a parent is recorded there. */
export const withClearDonor = <Member extends Pick<HaplotypeMemberLike, 'parent_side'>>(
  members: readonly Member[],
  clearDonor: ClearDonor | null,
): (Member | HaplotypeMemberLike)[] =>
  !clearDonor || embryosParent(members, DONOR_SIDES[clearDonor]).length
    ? [...members]
    : [
        ...members,
        { sample_id: '', parent_side: DONOR_SIDES[clearDonor], carrier_status: 'not_carrier', donor: true },
      ];

/** Whether each homolog the embryos' parent has on this side carries the disease: both of an
 * affected parent's under a recessive model; under X-linked recessive the one X of a father
 * recorded as affected or as a carrier. An affected mother may be a carrier with symptoms. */
export const everyHomologDiseased = (
  members: readonly StatusLike[],
  mode: RecessiveMode,
  origin: HaplotypeOrigin,
): boolean => {
  const parents = embryosParent(members, origin);
  if (mode === 'recessive') return parents.some(isAffectedMember);
  return origin === 'paternal' && parents.some(hasTheDisease);
};

const carriesBothSides = (
  member: HaplotypeMemberLike,
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): boolean =>
  SIDES.every((side) => carriedSignatureKeysForMember(member, segmentsBySample, region, side).size > 0);

/** The members whose blocks tell the disease haplotype on this side from the parent's other
 * homolog, where not each of them carries the disease (`reference_members` in pgt_embryo_calls.py). */
const recessiveReaders = (
  members: HaplotypeMemberLike[],
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
  mode: RecessiveMode,
  origin: HaplotypeOrigin,
): HaplotypeMemberLike[] => {
  if (mode === 'recessive') return members.filter(isAffectedMember);
  const males = affectedOfSex(members, 'male');
  const onSide = males.filter((male) => carriedSignatureKeysForMember(male, segmentsBySample, region, origin).size > 0);
  if (onSide.length) return onSide;
  if (
    (males.length || everyHomologDiseased(members, mode, 'paternal')) &&
    (origin === 'paternal' || isRecordedClear(members, 'x_linked_recessive', origin))
  ) {
    return [];
  }
  return affectedOfSex(members, 'female');
};

/** X-linked recessive: whether the X of the embryos' father, which no member tells, may be a disease
 * haplotype. An affected female who is not of the mother's family may have it, and a man with the
 * disease on his may be him (`may_be_father`); one the pedigree relates to the mother may have the X she
 * has it on. Of a father recorded as without the disease, only where the disease haplotype is read from
 * her (`readers`): an embryo with the same two X's as she has is at risk whatever his status. */
const mayHaveARiskX = (
  members: HaplotypeMemberLike[],
  readers: HaplotypeMemberLike[],
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): boolean => {
  const fatherClear = isRecordedClear(members, 'x_linked_recessive', 'paternal');
  if (!fatherClear && parentsRelated(members, segmentsBySample, region)) return true;
  const suspects = fatherClear
    ? readers
    : [...affectedOfSex(members, 'female'), ...members.filter((man) => man.may_be_father && hasTheDisease(man))];
  return suspects.some((suspect) => !suspect.mothers_family);
};

/** X-linked recessive: whether a side is undecided, but for that of a father with the disease on his
 * X, given the members read there (`recessiveReaders`) and the disease haplotype they show (null:
 * none). */
const isXUndecided = (
  members: HaplotypeMemberLike[],
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
  origin: HaplotypeOrigin,
  readers: HaplotypeMemberLike[],
  homolog: string | null,
): boolean => {
  // The mother's other X.
  if (embryosParent(members, origin).some(isAffectedMember)) return true;
  // The members read share no one homolog.
  if (
    !homolog &&
    readers.some((member) => carriedSignatureKeysForMember(member, segmentsBySample, region, origin).size > 0)
  ) {
    return true;
  }
  // The father has one X: with the disease haplotype read on it there is no other.
  if (origin === 'paternal') return !homolog && mayHaveARiskX(members, readers, segmentsBySample, region);
  if (isRecordedClear(members, 'x_linked_recessive', origin)) return false;
  // Her other X, unless an affected male shows which of hers carries the disease, or a daughter of the
  // couple who cannot have it from the father, and no such daughter shows the other one, nor any child
  // of hers who may be his. An affected female of her family may have it on the X she does not share
  // with her.
  const daughters = isRecordedClear(members, 'x_linked_recessive', 'paternal')
    ? affectedOfSex(members, 'female').filter((female) => !female.mothers_family)
    : [];
  const told =
    affectedOfSex(readers, 'male').length > 0 ||
    daughters.some((daughter) => carriesBothSides(daughter, segmentsBySample, region));
  return (
    !told ||
    daughters.some((daughter) =>
      [...carriedSignatureKeysForMember(daughter, segmentsBySample, region, origin)].some((key) => key !== homolog),
    )
  );
};

/** The disease haplotypes on one parent's side under a recessive model (empty: none resolved), and
 * whether the side is undecided (`DiseaseHaplotypeModel.undecidedSides`). */
const readRecessiveSide = (
  members: HaplotypeMemberLike[],
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
  mode: RecessiveMode,
  origin: HaplotypeOrigin,
): { keys: string[]; undecided: boolean } => {
  if (everyHomologDiseased(members, mode, origin)) {
    // Read wherever a member shows one: a father may have no block of his own on chrX, where
    // each of his daughters has his X.
    const shown = new Set(
      members.flatMap((member) => [...carriedSignatureKeysForMember(member, segmentsBySample, region, origin)]),
    );
    // He has one X; two (a PAR) name neither.
    const keys = mode === 'recessive' || shown.size === 1 ? [...shown].sort() : [];
    return { keys, undecided: !keys.length };
  }
  const readers = recessiveReaders(members, segmentsBySample, region, mode, origin);
  const shared = intersectCandidateKeys(readers, segmentsBySample, region, origin);
  const keys = shared.length === 1 ? shared : [];
  if (mode === 'recessive') return { keys, undecided: !keys.length };
  return { keys, undecided: isXUndecided(members, segmentsBySample, region, origin, readers, keys[0] ?? null) };
};

export const isRelativeOfUnknownSex = (member: StatusLike): boolean =>
  normalizeSex(member.sex) === 'unknown' && !member.parent_side;

/** X-linked recessive: whether an affected member leaves neither parent's side told: a male with a
 * homolog of each (a PAR), who may have the disease on either, or a relative whose sex is not
 * recorded, who is read otherwise as a male than as a female. */
const tellsNoX = (
  affected: HaplotypeMemberLike,
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): boolean => {
  if (normalizeSex(affected.sex) === 'male') return carriesBothSides(affected, segmentsBySample, region);
  return isRelativeOfUnknownSex(affected);
};

/** The disease haplotypes under a recessive model, each parent's side read apart, and the
 * undecided sides (the rules: pgt_embryo_calls.py). */
const inferRecessive = (
  members: HaplotypeMemberLike[],
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
  mode: RecessiveMode,
): Pick<DiseaseHaplotypeModel, 'signatures' | 'undecidedSides'> => {
  if (
    mode === 'x_linked_recessive' &&
    members.some((member) => isAffectedMember(member) && tellsNoX(member, segmentsBySample, region))
  ) {
    return { signatures: [], undecidedSides: SIDES };
  }
  const sides = SIDES.map((origin) => {
    const { keys, undecided } = readRecessiveSide(members, segmentsBySample, region, mode, origin);
    const homologs = keys.flatMap((key) => signatureFromKey(key) ?? []);
    return {
      origin,
      signatures: homologs.map((homolog) => ({ ...homolog, kind: RECESSIVE_KINDS[mode][origin] })),
      undecided,
    };
  });
  return {
    signatures: sides.flatMap(({ signatures }) => signatures),
    undecidedSides: sides.filter(({ undecided }) => undecided).map(({ origin }) => origin),
  };
};

export const inferDiseaseHaplotypes = ({
  samples,
  members,
  inheritanceModel,
  region,
}: {
  samples: HaplotypeSampleLike[];
  members: HaplotypeMemberLike[];
  inheritanceModel?: string | null;
  region: HaplotypeRiskRegion;
}): DiseaseHaplotypeModel => {
  const mode = normalizeHaplotypeInheritance(inheritanceModel);
  const segmentsBySample = buildSegmentMap(samples);
  let signatures: DiseaseHaplotypeSignature[] = [];
  let undecidedSides: readonly HaplotypeOrigin[] = [];

  if (isDominant(mode)) {
    ({ signatures, undecidedSides } = inferDominant(mode, members, segmentsBySample, region));
  } else if (mode === 'recessive' || mode === 'x_linked_recessive') {
    ({ signatures, undecidedSides } = inferRecessive(members, segmentsBySample, region, mode));
  }

  return {
    mode,
    signatures,
    informative: signatures.length > 0,
    undecidedSides,
    clearDonorSide: members.find((member) => member.donor)?.parent_side ?? null,
  };
};

export const diseaseHaplotypeKindForLane = (
  model: DiseaseHaplotypeModel,
  member: HaplotypeMemberLike,
  segment: HaplotypeSegmentLike,
  lane: HaplotypeLane,
  chrom?: string | null,
): DiseaseHaplotypeKind | null => {
  const signature = getHaplotypeLaneSignature(member, segment, lane, chrom || segment.chr);
  if (!signature) return null;
  const matched = model.signatures.find(
    (riskSignature) => riskSignature.origin === signature.origin && riskSignature.value === signature.value,
  );
  return matched?.kind || null;
};

export interface HaplotypeRiskAssessment {
  state: HaplotypeRiskState;
  /** The call is uninformative because the member's own haplotype does not cover the ROI on a
   * parental side the call needs (missing data), not because no disease haplotype was resolved. */
  roiNotCovered: boolean;
  /** X-linked recessive, the member's sex not recorded, and the call a son would get differs
   * from a daughter's: both calls. The state then assumes neither sex: Affected / at risk when
   * either call is, otherwise uninformative. */
  sexDependent: { ifMale: HaplotypeRiskState; ifFemale: HaplotypeRiskState } | null;
  /** The call, or one of the two of a member whose sex is not recorded, is uninformative because
   * these sides, where it needs the member clear, are undecided
   * (`DiseaseHaplotypeModel.undecidedSides`). Under a dominant model without a disease haplotype: the
   * sides that keep one from being told. */
  undecidedSides: readonly HaplotypeOrigin[];
}

/** The side a male with one X at the region is read on: his mother's, or none for an embryo whose
 * mother is a donor stated not to be a carrier. Null for a member with two: only a male whose blocks
 * over the region are all one-copy has one, or, where he has none there, whose family's are. */
const readOneXSides = (
  model: DiseaseHaplotypeModel,
  member: HaplotypeMemberLike,
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): HaplotypeOrigin[] | null => {
  const atRegion = (segments: HaplotypeSegmentLike[]) =>
    segments.filter((segment) => segmentOverlapsRegion(segment, region));
  const own = atRegion(segmentsBySample.get(member.sample_id) || []);
  const read = own.length ? own : atRegion([...segmentsBySample.values()].flat());
  if (!read.length || !read.every((segment) => isMaleWithOneX(member, segment, region.chr))) return null;
  const origin = maleXOrigin(member);
  return isEmbryo(member) && origin === model.clearDonorSide ? [] : [origin];
};

/**
 * The member's risk state at the region, and whether an uninformative call is down to the
 * member's own missing data there.
 *
 * A positive call needs the risk haplotype seen anywhere in the region; that stays the
 * conservative direction. A negative call needs more than not finding it. Unaffected, and the
 * clear side of a Carrier call, rest on the member's own haplotype: a homolog of that
 * parental side seen at every position of the region, and no lane of unknown lineage there. No
 * block over the region, a block over only part of it, a grey lane or an unconfirmed homolog is
 * missing data (the member may carry the risk haplotype there), so the call is uninformative.
 * On an undecided side (`undecidedSides`) no homolog is known to be clear, so a call that needs
 * one is uninformative too. The sides a call needs are those a risk haplotype was resolved on and
 * the undecided ones; a male is called on his one X where all his blocks over the region are
 * one-copy (outside the PARs), since a son cannot inherit his father's X. The one X of an egg
 * donor's son, where she is stated not to be a carrier, needs nothing seen: no block names it, and
 * his blocks elsewhere (`has_blocks`) tell that he was read.
 * In a PAR he has both copies and is called like any other member.
 *
 * X-linked recessive with the sex not recorded, the member is called both as a son and as a
 * daughter. Where the two calls differ the call assumes neither: Affected / at risk when either
 * would be (the mother's risk X: affected if male, a carrier if female), otherwise
 * uninformative. Both calls are returned, so the reason can be shown.
 */
export const assessSampleHaplotypeRisk = ({
  model,
  samples,
  member,
  region,
}: {
  model: DiseaseHaplotypeModel;
  samples: HaplotypeSampleLike[];
  member: HaplotypeMemberLike;
  region: HaplotypeRiskRegion;
}): HaplotypeRiskAssessment => {
  const call = (state: HaplotypeRiskState): HaplotypeRiskAssessment => ({
    state,
    roiNotCovered: false,
    sexDependent: null,
    undecidedSides: [],
  });
  const dominant = isDominant(model.mode);
  if (!model.informative || model.mode === 'unknown') {
    return { ...call('uninformative'), undecidedSides: dominant ? model.undecidedSides : [] };
  }
  if (model.mode === 'x_linked_recessive' && normalizeSex(member.sex) === 'unknown') {
    const asSex = (sex: 'male' | 'female') =>
      assessSampleHaplotypeRisk({ model, samples, region, member: { ...member, sex } });
    const ifMale = asSex('male');
    const ifFemale = asSex('female');
    // A daughter is read on the sides a son is and on the father's.
    const { undecidedSides } = ifFemale;
    if (ifMale.state === ifFemale.state) {
      return { ...ifFemale, roiNotCovered: ifMale.roiNotCovered && ifFemale.roiNotCovered };
    }
    const atRisk = ifMale.state === 'affected_or_at_risk' || ifFemale.state === 'affected_or_at_risk';
    return {
      state: atRisk ? 'affected_or_at_risk' : 'uninformative',
      roiNotCovered: false,
      sexDependent: { ifMale: ifMale.state, ifFemale: ifFemale.state },
      undecidedSides,
    };
  }
  const segmentsBySample = buildSegmentMap(samples);
  const homologs = homologsInRegion(member, segmentsBySample, region);
  const carried = new Set(homologs.map(({ signature }) => signatureKey(signature)));
  const oneXSides = readOneXSides(model, member, segmentsBySample, region);
  // The sides the call needs: under a recessive model both; else a male's one X (his mother's,
  // whatever his father has), or the sides with a disease haplotype and the undecided ones. A side
  // with neither (an unaffected father's X under X-linked recessive) is not at risk: the owner's
  // confirmed rule for a fully penetrant X-linked recessive disorder (2026-10-14; TF-09a
  // REQ-PGT-005).
  let sides: readonly HaplotypeOrigin[];
  if (model.mode === 'recessive') sides = SIDES;
  else if (oneXSides) sides = oneXSides;
  else sides = [...model.signatures.map(({ origin }) => origin), ...model.undecidedSides];
  const carriedOn = new Set(
    model.signatures.filter((signature) => carried.has(signatureKey(signature))).map(({ origin }) => origin),
  );
  // A recessive disorder needs a disease haplotype on both sides, an X-linked one in a male on one.
  const bothNeeded =
    model.mode === 'recessive' || (model.mode === 'x_linked_recessive' && normalizeSex(member.sex) !== 'male');
  if (carriedOn.size >= (bothNeeded ? 2 : 1)) return call('affected_or_at_risk');
  if (!sides.length) {
    // The son of an egg donor without the disease: no block names his X.
    const read = samples.some(({ sample, has_blocks }) => sample === member.sample_id && has_blocks);
    return read ? call('unaffected_non_carrier') : { ...call('uninformative'), roiNotCovered: true };
  }
  // Otherwise the member must be seen clear on the sides left.
  const clearSides = sides.filter((side) => !carriedOn.has(side));
  const covered = new Set(clearSides.filter((side) => coversRegionOnSide(homologs, region, side)));
  // An undecided side is open whatever homolog the member has there; one with a disease haplotype
  // only where the member's is seen to be the other, or in the parent, who has them both. Under a
  // dominant model it leaves every member open, a son with one X too: an affected member may have the
  // disease from that side, and the haplotype read as theirs then be another.
  const resolved = new Set(model.signatures.map(({ origin }) => origin));
  const undecidedSides = model.undecidedSides.filter(
    (side) =>
      dominant ||
      side === member.parent_side ||
      (clearSides.includes(side) && (covered.has(side) || !resolved.has(side))),
  );
  if (undecidedSides.length) return { ...call('uninformative'), undecidedSides };
  if (hasLaneOf('unknown', member, segmentsBySample, region) || clearSides.some((side) => !covered.has(side))) {
    return { ...call('uninformative'), roiNotCovered: true };
  }
  return call(carriedOn.size ? 'carrier' : 'unaffected_non_carrier');
};

export const interpretSampleHaplotypeRisk = (
  args: Parameters<typeof assessSampleHaplotypeRisk>[0],
): HaplotypeRiskState => assessSampleHaplotypeRisk(args).state;

export const defaultDiseaseHaplotypeModel = (inheritanceModel?: string | null): DiseaseHaplotypeModel => ({
  mode: normalizeHaplotypeInheritance(inheritanceModel),
  signatures: [],
  informative: false,
  undecidedSides: [],
  clearDonorSide: null,
});
