/**
 * The disease haplotype at the region of interest: which homologs of the embryos' parents carry the
 * disease, and on which side the record leaves it open. The browser's reading of the rules in
 * backend/app/services/pgt_disease_haplotype.py; both answer the parity cases of
 * __tests__/fixtures/pgtEmbryoCallCases.json. `haplotypeRisk.ts` reads each member against them.
 */
import type { FamilyIndicationOut } from './apiSchema.generated';
import { isAffectedMember, isCarrierStatus } from './familyMembers';
import {
  blocksInRegion,
  buildSegmentMap,
  carriedSignatureKeysForMember,
  coversRegion,
  getHaplotypeLaneSignature,
  type HaplotypeMemberLike,
  type HaplotypeOrigin,
  type HaplotypeRiskRegion,
  type HaplotypeSampleLike,
  type HaplotypeSegmentLike,
  type HaplotypeSignature,
  hasLaneOf,
  homologsInRegion,
  isHomologLabel,
  isKnownNonCarrier,
  laneLineage,
  normalizeRole,
  normalizeSex,
  type PlacedMember,
  segmentOverlapsRegion,
  SIDES,
  signatureFromKey,
  signatureKey,
} from './haplotypeBlocks';

export type HaplotypeInheritanceMode =
  | 'dominant'
  | 'recessive'
  | 'x_linked_dominant'
  | 'x_linked_recessive'
  | 'unknown';
export type DiseaseHaplotypeKind = 'dominant' | 'recessive-maternal' | 'recessive-paternal' | 'x-linked';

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
  /** The side of a donor stated to be without the disease (`ruleMembers`). */
  clearDonorSide: HaplotypeOrigin | null;
}

/** The embryos' donor an X-linked recessive indication states to be without its disease: an egg donor
 * who is not a carrier, or a sperm donor who is unaffected. */
export type ClearDonor = NonNullable<FamilyIndicationOut['clear_donor']>;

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

export const isDominant = (mode: HaplotypeInheritanceMode): mode is 'dominant' | 'x_linked_dominant' =>
  mode === 'dominant' || mode === 'x_linked_dominant';

export const defaultDiseaseHaplotypeModel = (inheritanceModel?: string | null): DiseaseHaplotypeModel => ({
  mode: normalizeHaplotypeInheritance(inheritanceModel),
  signatures: [],
  informative: false,
  undecidedSides: [],
  clearDonorSide: null,
});

const DONOR_SIDES: Record<ClearDonor, HaplotypeOrigin> = { egg: 'maternal', sperm: 'paternal' };

const intersectCandidateKeys = (
  members: PlacedMember[],
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
  origin?: HaplotypeOrigin,
): string[] => {
  let intersection: Set<string> | null = null;
  for (const member of members) {
    const keys = carriedSignatureKeysForMember(member, segmentsBySample, region, origin);
    // A member that contributes no in-region signatures (e.g. a relative greyed by
    // the lineage service — unknown/untransmitted on both lanes, or off-region) is
    // simply non-informative for this intersection, not a zero: one greyed affected
    // relative would else collapse an otherwise resolvable disease call to uninformative.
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

const isUnaffectedNonCarrier = (member: StatusLike): boolean => !isAffectedMember(member) && isKnownNonCarrier(member);

const removeKnownNonRiskCarriers = (
  candidates: string[],
  members: PlacedMember[],
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): string[] => {
  const nonRiskMembers = members.filter(isUnaffectedNonCarrier);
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

const samplesOf = <Member extends PersonLike>(member: Member, members: readonly Member[]): Member[] =>
  members.filter((one) => personOf(one) === personOf(member));

/** What a person has once, whichever of its samples holds it, the values that hold over another first. */
const PERSON_RECORD = {
  clinical_status: ['affected', 'unaffected'],
  carrier_status: ['carrier', 'not_carrier'],
  carrier_type: ['obligate'],
  sex: ['male', 'female'],
} as const;

/** Each sample with the statuses and the sex recorded on any sample of its person: the disease on one of
 * them holds, whatever another says. */
export const byPerson = <Member extends StatusLike & PersonLike>(members: readonly Member[]): Member[] =>
  members.map((member) => {
    const samples = samplesOf(member, members);
    const recorded = <Field extends keyof typeof PERSON_RECORD>(field: Field): Member[Field] =>
      PERSON_RECORD[field].flatMap((known) => samples.filter((one) => one[field] === known))[0]?.[field] ??
      member[field];
    return {
      ...member,
      affected: samples.some(isAffectedMember),
      clinical_status: recorded('clinical_status'),
      carrier_status: recorded('carrier_status'),
      carrier_type: recorded('carrier_type'),
      sex: recorded('sex'),
    };
  });

const embryosParent = <Member extends Pick<HaplotypeMemberLike, 'parent_side'>>(
  members: readonly Member[],
  origin: HaplotypeOrigin,
): Member[] =>
  members.filter((member) => member.parent_side === origin);

/** On a homolog at least: an affected member's or a carrier's. */
export const hasTheDisease = (member: StatusLike): boolean =>
  isAffectedMember(member) || isCarrierStatus(member.carrier_status);

/** Whether a man has one copy of the region, not from his father: in a pseudo-autosomal region, as on an
 * autosome, he has a homolog of his father's too. */
const menHaveOneX = (segmentsBySample: Map<string, HaplotypeSegmentLike[]>, region: HaplotypeRiskRegion): boolean =>
  [...segmentsBySample.values()]
    .flat()
    .filter((segment) => segmentOverlapsRegion(segment, region))
    .every((segment) => segment.hemizygous_in_males === true);

/** A member's sex, where a parent-child link names it as a father or a mother by that link: its own may not be
 * recorded. */
const toldSex = ({ parent_role, sex }: PlacedMember): 'male' | 'female' | 'unknown' =>
  parent_role ? ({ father: 'male', mother: 'female' } as const)[parent_role] : normalizeSex(sex);

/** Whether a member has one X alone, his mother's, as a man has, or may have: one whose sex nothing tells. */
const mayHaveOneX = (
  member: PlacedMember,
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): boolean => toldSex(member) !== 'female' && menHaveOneX(segmentsBySample, region);

/** Whether the pedigree relates the embryos' parents, through whom a homolog of the region may have come
 * down to both. */
const parentsRelated = (
  members: readonly PlacedMember[],
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): boolean => {
  const oneX = menHaveOneX(segmentsBySample, region);
  return members.some(({ parents_related: related }) => related === 'any' || (!oneX && related === 'autosomes'));
};

/** Whether these people are each recorded as without the disease on any homolog: as not a carrier, or as
 * unaffected where that says so, and neither as affected nor as a carrier. Of nobody: no. */
const isKnownClear = (people: readonly StatusLike[], unaffectedIsClear: boolean): boolean =>
  people.length > 0 &&
  people.every(
    (one) =>
      !hasTheDisease(one) &&
      (isKnownNonCarrier(one) || (unaffectedIsClear && one.clinical_status === 'unaffected')),
  );

/** Whether the embryos' parent on this side is recorded as without the disease on any homolog
 * (`isKnownClear`): a father under X-linked recessive also as unaffected. Of two people the embryos name
 * there, each. */
export const isRecordedClear = (
  members: readonly StatusLike[],
  mode: HaplotypeInheritanceMode,
  origin: HaplotypeOrigin,
): boolean => isKnownClear(embryosParent(members, origin), mode === 'x_linked_recessive' && origin === 'paternal');

/** Whether the members who carry the disease may all have it from the embryos' parent on this side, on a
 * homolog one of them is not seen to carry (`_may_share_an_unseen_homolog` in pgt_disease_haplotype.py). */
const mayShareAnUnseenHomolog = (
  contributing: PlacedMember[],
  side: HaplotypeOrigin,
  members: PlacedMember[],
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): boolean => {
  const seen = contributing
    .filter(
      (member) => !member.open_sides.includes(side) || !hasLaneOf('untransmitted', member, segmentsBySample, region),
    )
    .map((member) => carriedSignatureKeysForMember(member, segmentsBySample, region, side));
  if (seen.length === contributing.length) return false;
  if (!seen.length) return true;
  const shared = [...seen[0]].filter((key) => seen.every((keys) => keys.has(key)));
  return removeKnownNonRiskCarriers(shared, members, segmentsBySample, region).length > 0;
};

/** The members who tell the disease haplotype of a dominant disorder: the affected ones and the obligate
 * carriers. */
export const dominantInformative = <Member extends StatusLike>(members: readonly Member[]): Member[] =>
  members.filter(
    (member) =>
      isAffectedMember(member) || (isCarrierStatus(member.carrier_status) && member.carrier_type === 'obligate'),
  );

/** Whether each lane of the member's blocks over the region names a homolog, or is told to hold none of
 * the parents' (untransmitted). One of unknown lineage, or not read ('?'), may hold any of them: that the
 * member does not have the disease haplotype cannot be said. */
const tellsEachLane = (
  member: PlacedMember,
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): boolean =>
  blocksInRegion(member, segmentsBySample, region).every(({ segment, lanes }) =>
    lanes.every((lane) => {
      if (laneLineage(segment, lane) === 'untransmitted') return true;
      const homolog = getHaplotypeLaneSignature(member, segment, lane, region.chr || segment.chr);
      return homolog !== null && isHomologLabel(homolog.value);
    }),
  );

/** Whether the member was read at the region, and with this homolog wherever it was. */
const hasItInEachBlock = (
  homolog: string,
  member: PlacedMember,
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): boolean => {
  const blocks = blocksInRegion(member, segmentsBySample, region);
  return (
    blocks.length > 0 &&
    blocks.every(({ segment, lanes }) =>
      lanes.some((lane) => {
        const signature = getHaplotypeLaneSignature(member, segment, lane, region.chr || segment.chr);
        return signature !== null && signatureKey(signature) === homolog;
      }),
    )
  );
};

/** The disease haplotype under a dominant model (none: not resolved), and the undecided sides: one the
 * disease may have come from instead, unseen, so that none is resolved; else that of the parent it is
 * not read on, where the pedigree relates the two. */
const inferDominant = (
  mode: 'dominant' | 'x_linked_dominant',
  members: PlacedMember[],
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): Pick<DiseaseHaplotypeModel, 'signatures' | 'undecidedSides'> => {
  const contributing = dominantInformative(members).filter(
    (member) =>
      carriedSignatureKeysForMember(member, segmentsBySample, region).size > 0 &&
      tellsEachLane(member, segmentsBySample, region),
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

export const affectedOfSex = <Member extends StatusLike>(members: readonly Member[], sex: 'male' | 'female'): Member[] =>
  members.filter((member) => isAffectedMember(member) && normalizeSex(member.sex) === sex);

/** The members as the rules read them (`rule_members` in pgt_disease_haplotype.py): each sample with what
 * is recorded of its person (`byPerson`); and with them, as the embryos' parent on that side, the donor
 * the indication states to be without the disease. None where a parent is recorded there. */
export const ruleMembers = <Member extends StatusLike & PersonLike>(
  members: readonly Member[],
  clearDonor: ClearDonor | null,
): (Member | PlacedMember)[] => {
  const people = byPerson(members);
  if (!clearDonor || embryosParent(members, DONOR_SIDES[clearDonor]).length) return people;
  const donor: PlacedMember = {
    sample_id: '',
    parent_side: DONOR_SIDES[clearDonor],
    parent_role: null,
    parents: [],
    mothers_family: DONOR_SIDES[clearDonor] === 'maternal',
    open_sides: [],
    parents_related: null,
    carrier_status: 'not_carrier',
    donor: true,
  };
  return [...people, donor];
};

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
  member: PlacedMember,
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): boolean =>
  SIDES.every((side) => carriedSignatureKeysForMember(member, segmentsBySample, region, side).size > 0);

/** The members whose blocks tell the disease haplotype on this side from the parent's other
 * homolog, where not each of them carries the disease (`reference_members` in pgt_disease_haplotype.py). */
const recessiveReaders = (
  members: PlacedMember[],
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
  mode: RecessiveMode,
  origin: HaplotypeOrigin,
): PlacedMember[] => {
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

/** The one homolog on a side that the members read there share (`recessiveReaders`), or none. */
const sharedHomolog = (
  members: PlacedMember[],
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
  mode: RecessiveMode,
  origin: HaplotypeOrigin,
): string | null => {
  const readers = recessiveReaders(members, segmentsBySample, region, mode, origin);
  const shared = intersectCandidateKeys(readers, segmentsBySample, region, origin);
  return shared.length === 1 ? shared[0] : null;
};

/** By the recorded parent-child links, whichever samples of the two they name. */
const isChildOf = (member: PlacedMember, parents: readonly PlacedMember[]): boolean =>
  parents.some(({ sample_id }) => member.parents.includes(sample_id));

/** The homologs any sample of the member's person carries. */
const shownByPerson = (
  member: PlacedMember,
  members: readonly PlacedMember[],
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
  origin: HaplotypeOrigin,
): Set<string> =>
  new Set(
    samplesOf(member, members).flatMap((one) => [
      ...carriedSignatureKeysForMember(one, segmentsBySample, region, origin),
    ]),
  );

/** Whether the blocks tell that the member has not the X of the embryos' father: his is read there, and no
 * lane of the member's, in any sample at any position of the region, may be it. */
const showsAnotherX = (
  member: PlacedMember,
  members: PlacedMember[],
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): boolean => {
  if (
    member.open_sides.includes('paternal') ||
    !members.some((one) => carriedSignatureKeysForMember(one, segmentsBySample, region, 'paternal').size > 0)
  ) {
    return false;
  }
  const blocks = samplesOf(member, members).flatMap((one) => blocksInRegion(one, segmentsBySample, region));
  return (
    blocks.every(({ segment, lanes }) =>
      lanes.every((lane) => ['maternal', 'untransmitted'].includes(laneLineage(segment, lane))),
    ) &&
    coversRegion(
      blocks.map(({ segment }) => segment),
      region,
    )
  );
};

/** X-linked recessive: whether a member with the disease may have it on the X of the embryos' father, of
 * whom no status is recorded (`_may_have_his_x` in pgt_disease_haplotype.py). Of the members who are not
 * of the mother's family: an affected female; and a man or a carrier whose blocks do not show another X,
 * but not a daughter of hers, who has it from her unless she is seen to have the mother's other X than the
 * disease haplotype, nor, where a man has one X, a son of hers or of his, or his father: theirs is never
 * his. */
const mayHaveHisX = (
  member: PlacedMember,
  members: PlacedMember[],
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): boolean => {
  if (member.mothers_family || !hasTheDisease(member)) return false;
  const sex = normalizeSex(member.sex);
  if (sex === 'female' && isAffectedMember(member)) return true;
  const mothers = embryosParent(members, 'maternal');
  const fathers = embryosParent(members, 'paternal');
  const hasItFromHer = () => {
    const hers = sharedHomolog(members, segmentsBySample, region, 'x_linked_recessive', 'maternal');
    const shown = shownByPerson(member, members, segmentsBySample, region, 'maternal');
    return isChildOf(member, mothers) && (!hers || [...shown].every((key) => key === hers));
  };
  const without =
    sex === 'male'
      ? menHaveOneX(segmentsBySample, region) &&
        (isChildOf(member, [...mothers, ...fathers]) || fathers.some((father) => isChildOf(father, [member])))
      : hasItFromHer();
  return !without && !showsAnotherX(member, members, segmentsBySample, region);
};

/** X-linked recessive: whether the X of the embryos' father, on which no disease haplotype was read, may be
 * one: a member with the disease may have it, or the pedigree relates him to the mother, who may have it on
 * the same X. Of a father recorded as without the disease, only where the disease haplotype is read from an
 * affected female who is not of the mother's family: an embryo with the same two X's as she has is at risk
 * whatever his status. */
const mayHaveARiskX = (
  members: PlacedMember[],
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): boolean =>
  isRecordedClear(members, 'x_linked_recessive', 'paternal')
    ? recessiveReaders(members, segmentsBySample, region, 'x_linked_recessive', 'paternal').some(
        (reader) => !reader.mothers_family,
      )
    : parentsRelated(members, segmentsBySample, region) ||
      members.some((member) => mayHaveHisX(member, members, segmentsBySample, region));

const motherIsUnaffected = (members: readonly PlacedMember[]): boolean =>
  embryosParent(members, 'maternal').some((mother) => mother.clinical_status === 'unaffected');

/** The recorded parents of any of `people`, whichever samples of them the links name. */
const parentsOf = (people: readonly PlacedMember[], members: readonly PlacedMember[]): PlacedMember[] =>
  members.filter(({ sample_id }) => people.some((person) => person.parents.includes(sample_id)));

/** Whether a daughter of the embryos' father may have an X of their mother's: the record names no other
 * mother of hers. */
const mayBeTheCouples = (daughter: PlacedMember, members: readonly PlacedMember[]): boolean => {
  const couple = new Set(members.filter(({ parent_side }) => parent_side).map(({ sample_id }) => sample_id));
  return (
    isChildOf(daughter, embryosParent(members, 'paternal')) && daughter.parents.every((parent) => couple.has(parent))
  );
};

const mayBeHerChild = (member: PlacedMember, members: readonly PlacedMember[]): boolean =>
  isChildOf(member, embryosParent(members, 'maternal')) || mayBeTheCouples(member, members);

/** X-linked recessive: whether the record leaves a child with the disease whom the embryos' mother has, or
 * may have (`mayBeHerChild`), her other X than the disease haplotype to have it on, where the child shows
 * that X (`shown`) or neither of hers (`_may_be_ill_on_her_other_x` in pgt_disease_haplotype.py).
 *
 * - A son does, a carrier here, of whom it is seen: a man has no X of his father's. So may a child whose sex
 *   is not recorded.
 * - A daughter may while the mother is not recorded as unaffected, unless the daughter's other parent has the
 *   disease too.
 * - With an unaffected mother, who would be ill with it on both her X's, she may only where she shows it and
 *   that parent is recorded as without the disease, or the embryos' father where none is recorded. */
const mayBeIllOnHerOtherX = (
  member: PlacedMember,
  members: PlacedMember[],
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
  shown: boolean,
): boolean => {
  if (mayHaveOneX(member, segmentsBySample, region)) return true;
  const others = parentsOf([member], members).filter(({ parent_side }) => parent_side !== 'maternal');
  if (others.some(hasTheDisease)) return false;
  if (!motherIsUnaffected(members)) return true;
  return (
    shown &&
    (others.length ? isKnownClear(others, true) : isRecordedClear(members, 'x_linked_recessive', 'paternal'))
  );
};

const isHerParentOrSibling = (member: PlacedMember, members: PlacedMember[]): boolean => {
  const hers = parentsOf(embryosParent(members, 'maternal'), members);
  return hers.includes(member) || isChildOf(member, hers);
};

/** X-linked recessive: whether a sister of the embryos' mother's has the one X of their father's, which sisters
 * have in common, as the mother's other X than the disease haplotype (`homolog`), and not that haplotype
 * (`_has_their_fathers_x` in pgt_disease_haplotype.py). Where the mother's own mother has the disease
 * haplotype, the mother's other X is her father's, seen in the sister or not. The sister has not got that
 * haplotype where a lane of hers is told to hold neither X of the mother's, or where another woman is her
 * mother. No, where their father is recorded as without the disease. Null where this tells nothing: of a man,
 * of one with no parent in common with the mother or with another father, where the mother's other X is not her
 * father's, as he shows the disease haplotype himself or her mother that X alone, and where her mother does not
 * show that haplotype. Where the father of one of the two is not recorded, he may be the other's. A parent of
 * either whose sex nothing tells may be the father, and may be the mother: no status then clears it, and one of
 * the sister's alone may be another woman. A sister whose own sex nothing tells may be a brother, whom no
 * status of their father's clears. */
const hasTheirFathersX = (
  homolog: string,
  sister: PlacedMember,
  members: PlacedMember[],
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): boolean | null => {
  const hers = parentsOf(embryosParent(members, 'maternal'), members);
  const own = parentsOf([sister], members);
  const [herFathers, ownFathers] = [hers, own].map((parents) =>
    parents.filter((one) => toldSex(one) === 'male'),
  );
  const shown = (parent: PlacedMember) => shownByPerson(parent, members, segmentsBySample, region, 'maternal');
  const showsIt = (parent: PlacedMember): boolean => shown(parent).has(homolog);
  const notHis =
    [...herFathers, ...ownFathers].some(showsIt) ||
    hers.some((mother) => toldSex(mother) === 'female' && shown(mother).size > 0 && !showsIt(mother));
  if (
    toldSex(sister) === 'male' ||
    !menHaveOneX(segmentsBySample, region) ||
    !own.some((one) => hers.includes(one)) ||
    (herFathers.length && ownFathers.length && !ownFathers.some((one) => herFathers.includes(one))) ||
    notHis
  ) {
    return null;
  }
  const sheShowsIt = hers.some(showsIt);
  const parentsTold = [...hers, ...own].every((one) => toldSex(one) !== 'unknown');
  if (parentsTold && (isKnownClear(herFathers, true) || (sheShowsIt && isKnownClear(ownFathers, true)))) {
    return toldSex(sister) === 'female' ? false : null;
  }
  if (!sheShowsIt) return null;
  const anotherMother = own.some((one) => toldSex(one) !== 'male' && !hers.includes(one));
  const hasNeither = samplesOf(sister, members).some((one) => hasLaneOf('untransmitted', one, segmentsBySample, region));
  return anotherMother || hasNeither || null;
};

/** X-linked recessive: whether a relative of the embryos' mother's has the X of hers that is not the disease
 * haplotype (`homolog`), and has not that one in each block of a sample. It is seen in the blocks of a sample
 * where each lane is told: one nothing tells of may hold the disease haplotype, but where the X seen may be a
 * man's only one, read as two copies (`mayHaveOneX`). A sister of hers may have it from their father
 * (`hasTheirFathersX`). */
const hasOnlyHerOtherX = (
  homolog: string,
  member: PlacedMember,
  members: PlacedMember[],
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): boolean => {
  const samples = samplesOf(member, members);
  if (samples.some((sample) => hasItInEachBlock(homolog, sample, segmentsBySample, region))) return false;
  const fromTheirFather = hasTheirFathersX(homolog, member, members, segmentsBySample, region);
  if (fromTheirFather !== null) return fromTheirFather;
  return samples.some(
    (sample) =>
      [...carriedSignatureKeysForMember(sample, segmentsBySample, region, 'maternal')].some((key) => key !== homolog) &&
      (tellsEachLane(sample, segmentsBySample, region) || mayHaveOneX(member, segmentsBySample, region)),
  );
};

/** X-linked recessive: whether a member may have the disease on the X of the embryos' mother that is not the
 * disease haplotype (`homolog`; `_may_have_it_on_her_other_x` in pgt_disease_haplotype.py). A child of hers
 * with the disease may who is not seen to have the disease haplotype alone, a carrier only where the other X is
 * seen; and every other relative with the disease who has it alone, unless the mother is recorded as unaffected
 * or, for a sister of hers, their father as without the disease (`hasTheirFathersX`). One who is not of her
 * family alone, as where the pedigree joins the two, counts where she shows it at all beside a father recorded
 * as without the disease, and the mother's being unaffected then settles it for her own mother and sisters
 * alone. It does not for a carrier who has, or may have, that X as his only one (`mayHaveOneX`). Not the
 * embryos' parents, whose own statuses are read apart, nor the affected males, whose X's are compared. */
const mayHaveItOnHerOtherX = (
  homolog: string,
  member: PlacedMember,
  members: PlacedMember[],
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): boolean => {
  const affected = isAffectedMember(member);
  if (member.parent_side || !hasTheDisease(member)) return false;
  if (affected && normalizeSex(member.sex) === 'male') return false;
  const shown = shownByPerson(member, members, segmentsBySample, region, 'maternal');
  const showsIt = [...shown].some((key) => key !== homolog);
  if (mayBeHerChild(member, members)) {
    return (
      (shown.size ? showsIt : affected) &&
      mayBeIllOnHerOtherX(member, members, segmentsBySample, region, shown.size > 0)
    );
  }
  const settled = motherIsUnaffected(members) && !mayHaveOneX(member, segmentsBySample, region);
  if (isRecordedClear(members, 'x_linked_recessive', 'paternal') && !member.mothers_family && showsIt) {
    const theirFatherIsClear = hasTheirFathersX(homolog, member, members, segmentsBySample, region) === false;
    return !(theirFatherIsClear || (settled && isHerParentOrSibling(member, members)));
  }
  return !settled && hasOnlyHerOtherX(homolog, member, members, segmentsBySample, region);
};

/** X-linked recessive: whether a relative recorded as not a carrier has the X of the embryos' mother's that
 * is not the disease haplotype (`homolog`): it is free of the disease (`_non_carriers_with_her_other_x` in
 * pgt_disease_haplotype.py). It is seen over the whole region, and the disease haplotype in no sample of the
 * person's. No embryo: its status is what the calls are to tell. */
const hasANonCarrierHerOtherX = (
  homolog: string,
  members: PlacedMember[],
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): boolean =>
  members.some(
    (member) =>
      isUnaffectedNonCarrier(member) &&
      !member.parent_side &&
      normalizeRole(member.role) !== 'embryo' &&
      !shownByPerson(member, members, segmentsBySample, region, 'maternal').has(homolog) &&
      coversRegion(
        homologsInRegion(member, segmentsBySample, region).filter(({ signature }) => signature.origin === 'maternal'),
        region,
      ),
  );

/** X-linked recessive: whether the X of the embryos' mother that is not the disease haplotype (`homolog`;
 * null: none was read) may carry the disease too, as the affected members, the carriers and she herself are
 * recorded. */
const isHerOtherXInDoubt = (
  homolog: string | null,
  members: PlacedMember[],
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): boolean => {
  if (embryosParent(members, 'maternal').some(isAffectedMember)) return true;
  const readers = recessiveReaders(members, segmentsBySample, region, 'x_linked_recessive', 'maternal');
  // They share no one homolog of hers.
  if (
    !homolog &&
    readers.some((reader) => carriedSignatureKeysForMember(reader, segmentsBySample, region, 'maternal').size)
  ) {
    return true;
  }
  if (isRecordedClear(members, 'x_linked_recessive', 'maternal')) {
    // But for what that record leaves of an affected daughter of the father's whose X from her mother was not
    // seen.
    return readers.some(
      (reader) =>
        mayBeTheCouples(reader, members) &&
        !shownByPerson(reader, members, segmentsBySample, region, 'maternal').size,
    );
  }
  if (!homolog) return true;
  // An affected male shows which of hers carries the disease, or a daughter of the couple who cannot have it
  // from the father, whose X is recorded as free of it.
  const fatherClear = isRecordedClear(members, 'x_linked_recessive', 'paternal');
  const told = readers.some(
    (reader) =>
      normalizeSex(reader.sex) === 'male' ||
      (fatherClear && carriesBothSides(reader, segmentsBySample, region)),
  );
  return !told || members.some((member) => mayHaveItOnHerOtherX(homolog, member, members, segmentsBySample, region));
};

/** The disease haplotypes on one parent's side under a recessive model (empty: none resolved), and
 * whether the side is undecided (`DiseaseHaplotypeModel.undecidedSides`). */
const readRecessiveSide = (
  members: PlacedMember[],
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
  const homolog = sharedHomolog(members, segmentsBySample, region, mode, origin);
  const keys = homolog ? [homolog] : [];
  if (mode === 'recessive') return { keys, undecided: !homolog };
  // The father has one X: with the disease haplotype read on it there is no other.
  if (origin === 'paternal') return { keys, undecided: !homolog && mayHaveARiskX(members, segmentsBySample, region) };
  return {
    keys,
    undecided:
      isHerOtherXInDoubt(homolog, members, segmentsBySample, region) &&
      !(homolog && hasANonCarrierHerOtherX(homolog, members, segmentsBySample, region)),
  };
};

export const isRelativeOfUnknownSex = (member: StatusLike): boolean =>
  normalizeSex(member.sex) === 'unknown' && !member.parent_side;

/** X-linked recessive: whether an affected member leaves neither parent's side told: a male with a
 * homolog of each (a PAR), who may have the disease on either, or a relative whose sex is not
 * recorded, who is read otherwise as a male than as a female. */
const tellsNoX = (
  affected: PlacedMember,
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): boolean => {
  if (normalizeSex(affected.sex) === 'male') return carriesBothSides(affected, segmentsBySample, region);
  return isRelativeOfUnknownSex(affected);
};

/** The disease haplotypes under a recessive model, each parent's side read apart, and the
 * undecided sides (the rules: pgt_disease_haplotype.py). */
const inferRecessive = (
  members: PlacedMember[],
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
  members: PlacedMember[];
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
