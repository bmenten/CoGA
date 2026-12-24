/**
 * From whom the PGT analysis read each disease haplotype at an indication, who contradicts whom, what would tell
 * an autosomal disorder's haplotype, and what the side of one parent alone tells of an embryo, in the words the
 * family page, the live report, the signed record and the haplotype tracks share. It words what the analysis
 * served or a signed record froze; the readings are the analysis's (backend/app/services/pgt_recessive_haplotype.py,
 * pgt_disease_haplotype.py, pgt_analysis.py).
 */
import type {
  PgtDiseaseHaplotypeOut,
  PgtEmbryoOut,
  PgtIndicationOut,
  PgtMemberOut,
  PgtReadMemberOut,
} from './apiSchema.generated';
import { isAffectedMember, isCarrierStatus } from './familyMembers';
import { joinWithAnd } from './format';
import type { HaplotypeOrigin } from './haplotypeBlocks';
import { byPerson, dominantInformative, hasTheDisease } from './recordedStatuses';

const SIDES: readonly HaplotypeOrigin[] = ['paternal', 'maternal'];
const PARENT: Record<HaplotypeOrigin, 'father' | 'mother'> = { paternal: 'father', maternal: 'mother' };

/** A homolog as the haplotype track's legend names it: P1/P2 the father's, M1/M2 the mother's. */
export const homologLabel = (haplotype: Pick<PgtDiseaseHaplotypeOut, 'origin' | 'homolog'>): string => {
  const side = haplotype.origin === 'paternal' ? 'P' : 'M';
  return /^[0-9]+$/.test(haplotype.homolog) ? `${side}${Number(haplotype.homolog) + 1}` : `${side}?`;
};

const DISEASE_KIND_WORDS: Record<PgtDiseaseHaplotypeOut['kind'], string> = {
  dominant: 'dominant',
  'recessive-paternal': 'recessive, the father’s side',
  'recessive-maternal': 'recessive, the mother’s side',
  'x-linked': 'X-linked',
};

const STATUS_WORDS: Record<NonNullable<PgtReadMemberOut['status']>, string> = {
  affected: 'is affected',
  carrier: 'is a carrier',
  not_carrier: 'is not a carrier',
};

/** What each member read on a side is and has there: "MGF is not a carrier and has M2; MGM is a carrier". One with a
 * crossover beside the locus has it named, as an embryo has: "… has M2 (⚠ recombination in or near the ROI, at 5,180,000)". */
const describeReadMembers = (members: readonly PgtReadMemberOut[], origin: HaplotypeOrigin): string =>
  members
    .map(({ sample, status, homologs, recombinations }) => {
      const has = homologs.length ? `has ${joinWithAnd(homologs.map((homolog) => homologLabel({ origin, homolog })))}` : '';
      const crossover = recombinations.length
        ? ` (⚠ recombination in or near the ROI, at ${joinWithAnd(recombinations.map((position) => position.toLocaleString()))})`
        : '';
      return `${sample} ${[status && STATUS_WORDS[status], has].filter(Boolean).join(' and ')}${crossover}`;
    })
    .join('; ');

/**
 * The disease haplotypes an indication's calls were made against, one line for each parent's side, with the members
 * each was read from: "M1 (recessive, the mother’s side): MGF is not a carrier and has M2". Empty: none resolved.
 */
export const describeDiseaseHaplotypes = ({ disease_haplotypes: haplotypes }: PgtIndicationOut): string[] =>
  SIDES.flatMap((side) => {
    const onSide = haplotypes.filter(({ origin }) => origin === side);
    if (!onSide.length) return [];
    const [{ kind, read_from: readFrom }] = onSide;
    const found = `${joinWithAnd(onSide.map(homologLabel))} (${DISEASE_KIND_WORDS[kind]})`;
    return [readFrom.length ? `${found}: ${describeReadMembers(readFrom, side)}` : found];
  });

/** The warning where the recorded statuses and the haplotypes of the members read on one side cannot all be right,
 * naming them; null where they agree. */
export const contradictionWarning = ({ contradictions }: Pick<PgtIndicationOut, 'contradictions'>): string | null => {
  if (!contradictions.length) return null;
  const sides = contradictions.map(
    ({ side, members }) =>
      `The recorded statuses and the haplotypes on the ${PARENT[side]}'s side contradict each other: ${describeReadMembers(members, side)}.`,
  );
  return `${sides.join(' ')} No embryo is called. Check each status, that each was tested for the variant on that side, and that no sample was exchanged.`;
};

/** What would tell the disease haplotype of a recessive disorder on each side where it is not told. */
export const recessiveRemedies = ({
  disease_haplotypes: haplotypes,
  contradictions,
  members,
}: Pick<PgtIndicationOut, 'disease_haplotypes' | 'contradictions' | 'members'>): string =>
  SIDES.filter((side) => !haplotypes.some(({ origin }) => origin === side))
    .map((side) => {
      const notTold = `The ${PARENT[side]}'s disease haplotype is not told`;
      if (contradictions.some((one) => one.side === side)) {
        return `${notTold}: the recorded statuses and the haplotypes on that side contradict each other.`;
      }
      const parents = byPerson(members).filter((member) => member.parent_side === side);
      if (!parents.length) return `${notTold}: the embryos have no ${PARENT[side]} recorded.`;
      const [she, her] = side === 'maternal' ? ['she', 'her'] : ['he', 'his'];
      // Of an affected parent each haplotype is one, wherever a member shows it.
      if (parents.some(isAffectedMember)) return `${notTold}: none of ${her} haplotypes was read at the ROI.`;
      const tested = parents.every(
        (one) => isCarrierStatus(one.carrier_status) && ['proven', 'obligate'].includes(one.carrier_type ?? ''),
      );
      const status = tested ? '' : ` Record that ${she} is a carrier, proven or obligate, if so.`;
      return `${notTold}.${status} Sequence one of ${her} parents, and record the carrier test of both, a carrier as proven or obligate; that one's alone is enough where it is not a carrier. A brother or sister who is not a carrier may tell it too.`;
    })
    .join(' ');

/** What would tell the disease haplotype of an autosomal dominant disorder that one parent of the embryos has: that
 * parent's own healthy parent, once the record says that the disease came from the other one. That does not hold where
 * both parents of the embryos have it. Empty where neither has it, and where the others who have it are no parents of
 * that one. */
export const dominantRemedy = ({ members }: Pick<PgtIndicationOut, 'members'>): string => {
  const people = byPerson(members);
  if (SIDES.every((side) => people.some((one) => one.parent_side === side && hasTheDisease(one)))) {
    return "Both of the embryos' parents are recorded as affected or as a carrier, so an embryo may have the disease from either. Check each recorded status.";
  }
  const haveIt = dominantInformative(people);
  const samples = haveIt.filter(({ parent_side }) => parent_side);
  if (new Set(samples.map(({ person_id }) => person_id)).size !== 1) return '';
  const [parent, him, his] = samples[0].parent_side === 'paternal' ? ['father', 'him', 'his'] : ['mother', 'her', 'her'];
  if (haveIt.length === samples.length) {
    return `Nobody but the ${parent} is recorded as affected or as an obligate carrier, so the variant may be new in ${him}, on either haplotype. If one of ${his} parents is, record it, and sequence the other one, tested as not a carrier; or sequence another relative who has the disease.`;
  }
  const isGrandparent = ({ sample }: PgtMemberOut) => samples.some(({ parents }) => parents.includes(sample));
  if (!haveIt.some(isGrandparent)) return '';
  const clear = people.filter(
    (one) => isGrandparent(one) && !hasTheDisease(one) && one.carrier_status === 'not_carrier',
  );
  return clear.length
    ? `Import the phased genotypes of ${joinWithAnd(clear.map(({ sample }) => sample))}, if the file lacks them, and check each recorded status.`
    : `Sequence the ${parent}'s other parent, tested as not a carrier, or another relative who has the disease.`;
};

/** What the one side told of a recessive disorder tells of an embryo that is not called. It is no call: the calls
 * read together do not read it. */
export const ONE_SIDE_LABELS: Record<NonNullable<PgtEmbryoOut['one_side']>, string> = {
  not_affected_carrier_unknown: 'Not affected, carrier status unknown',
  carrier_or_affected: 'Carrier or affected',
};

/** What that line rests on: "This embryo has the mother's haplotype without the disease, …". */
export const oneSideNote = (
  oneSide: NonNullable<PgtEmbryoOut['one_side']>,
  { disease_haplotypes: haplotypes }: Pick<PgtIndicationOut, 'disease_haplotypes'>,
): string => {
  const [told, open] = haplotypes.some(({ origin }) => origin === 'maternal') ? ['mother', 'father'] : ['father', 'mother'];
  const has = oneSide === 'carrier_or_affected' ? 'disease haplotype' : 'haplotype without the disease';
  return `This embryo has the ${told}'s ${has}, and the ${open}'s disease haplotype is not told. The call stays uninformative, and the calls read together do not read this line.`;
};
