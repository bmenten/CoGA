/**
 * What the statuses recorded for an indication's members say, as the sentences that explain an
 * uninformative embryo name it (`embryoSegregation.ts`). It chooses among sentences, from the members
 * the PGT analysis serves or a signed record froze; which haplotypes carry the disease and every call
 * are the analysis's (backend/app/services/pgt_rule_members.py, pgt_disease_haplotype.py, pgt_embryo_calls.py).
 */
import type { PgtMemberOut } from './apiSchema.generated';
import { isAffectedMember, isCarrierStatus } from './familyMembers';
import { normalizeSex, type HaplotypeOrigin } from './haplotypeBlocks';

/** What a person has once, whichever of its samples holds it, the values that hold over another first. */
const PERSON_RECORD = {
  clinical_status: ['affected', 'unaffected'],
  carrier_status: ['carrier', 'not_carrier'],
  carrier_type: ['obligate', 'proven'],
  sex: ['male', 'female'],
} as const;

/** Each sample with the statuses and the sex recorded on any sample of its person: the disease on one of
 * them holds, whatever another says. */
export const byPerson = (members: readonly PgtMemberOut[]): PgtMemberOut[] =>
  members.map((member) => {
    const samples = members.filter(({ person_id }) => person_id === member.person_id);
    const recorded = (field: keyof typeof PERSON_RECORD): string | null =>
      PERSON_RECORD[field].find((known) => samples.some((one) => one[field] === known)) ?? member[field];
    return {
      ...member,
      affected: samples.some(isAffectedMember),
      clinical_status: recorded('clinical_status'),
      carrier_status: recorded('carrier_status'),
      carrier_type: recorded('carrier_type'),
      sex: recorded('sex'),
    };
  });

/** On a homolog at least: an affected member's or a carrier's. */
export const hasTheDisease = (member: PgtMemberOut): boolean =>
  isAffectedMember(member) || isCarrierStatus(member.carrier_status);

export const affectedOfSex = (members: readonly PgtMemberOut[], sex: 'male' | 'female'): PgtMemberOut[] =>
  members.filter((member) => isAffectedMember(member) && normalizeSex(member.sex) === sex);

/** The members who tell the disease haplotype of a dominant disorder: the affected ones and the obligate
 * carriers. */
export const dominantInformative = (members: readonly PgtMemberOut[]): PgtMemberOut[] =>
  members.filter(
    (member) =>
      isAffectedMember(member) || (isCarrierStatus(member.carrier_status) && member.carrier_type === 'obligate'),
  );

export const isRelativeOfUnknownSex = (member: PgtMemberOut): boolean =>
  normalizeSex(member.sex) === 'unknown' && !member.parent_side;

/** Whether the embryos' parent on this side is recorded as without an X-linked recessive disease on any
 * homolog: as not a carrier, or, the father, as unaffected, and neither as affected nor as a carrier. Of
 * two people the embryos name there, each; of nobody, no. */
export const isRecordedClear = (members: readonly PgtMemberOut[], side: HaplotypeOrigin): boolean => {
  const parents = members.filter((member) => member.parent_side === side);
  return (
    parents.length > 0 &&
    parents.every(
      (one) =>
        !hasTheDisease(one) &&
        (one.carrier_status === 'not_carrier' || (side === 'paternal' && one.clinical_status === 'unaffected')),
    )
  );
};
