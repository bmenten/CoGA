/**
 * The people the small-variant filters read, as the search does (`family_people` in the backend):
 * the family's members joined by their same-individual links, such as the blood, liver and muscle
 * of one patient. An affected person carries a variant when one of their samples does, so the
 * inheritance choices and the presets set an affected person's genotypes once, on the person's
 * stand-in, as a filter of the person (`person`) that any of their samples meets, and leave the
 * person's other samples free. A person who is not affected carries it in none of their samples:
 * their genotypes are set on each sample (the owner's decision of 2026-12-02).
 */
import { personOfSamples, type PedigreeRelationshipLike } from '../../lib/acmg';
import type { ApiFamilyMember } from '../../lib/apiTypes';

/** What a person is read from: a member's sample and clinical status. */
export type PersonMember = Pick<ApiFamilyMember, 'sample_id' | 'affected' | 'clinical_status'>;

export type FilterPerson<M extends PersonMember = ApiFamilyMember> = {
  /**
   * The member whose status, role and sex the person's genotypes are read from: its first member
   * with a clinical status (the statuses of one person's samples agree), else its first.
   */
  standIn: M;
  /** Every member of the person, in the order of the family's members. */
  members: M[];
};

/** Where a person's genotypes go: on `sample`, as a filter of the person when `person`. */
export type PersonPlacement<T> = {
  sample: string;
  /** What the sample is set to; null leaves it free. */
  value: T | null;
  person: boolean;
};

/** The family's people, each in the order of its first member. */
export const filterPeople = <M extends PersonMember>(
  members: readonly M[],
  relationships?: readonly PedigreeRelationshipLike[] | null,
): FilterPerson<M>[] => {
  const personOf = personOfSamples(relationships);
  const people = new Map<string, M[]>();
  members.forEach((member) => {
    const key = personOf[member.sample_id] ?? member.sample_id;
    people.set(key, [...(people.get(key) ?? []), member]);
  });
  return [...people.values()].map((group) => ({
    standIn: group.find((member) => member.affected || member.clinical_status === 'unaffected') ?? group[0],
    members: group,
  }));
};

/** The person `sample` is a sample of. */
export const personOf = <M extends PersonMember>(
  people: readonly FilterPerson<M>[],
  sample: string,
): FilterPerson<M> | undefined =>
  people.find((person) => person.members.some((member) => member.sample_id === sample));

/** The samples of `sample`'s person: `sample` alone when it is a person of its own. */
export const personSamples = <M extends PersonMember>(people: readonly FilterPerson<M>[], sample: string): string[] =>
  personOf(people, sample)?.members.map((member) => member.sample_id) ?? [sample];

/** What the Inheritance section says of the people sampled more than once; null when none is. */
export const samePersonNote = (people: readonly FilterPerson[]): string | null => {
  const sampledTwice = people
    .filter((person) => person.members.length > 1)
    .map((person) => person.members.map((member) => member.sample_id).join(', '));
  if (!sampledTwice.length) return null;
  return (
    `One person each: ${sampledTwice.join('; ')}. The inheritance model reads a person, not a ` +
    'sample: an affected person carries a variant one of their samples carries, an unaffected ' +
    'person carries it in none. A genotype filter marked "Any sample of this person" is met by ' +
    'any of the person\'s samples; otherwise by the sample it is set on.'
  );
};

/**
 * Each sample's share of what `requirement` asks of its person's stand-in (null asks nothing): an
 * affected person's on the stand-in alone, as a filter of the person when it has more than one
 * sample; every other person's on each of its samples.
 */
export const placePersonRequirements = <T>(
  people: readonly FilterPerson[],
  requirement: (standIn: ApiFamilyMember) => T | null,
): PersonPlacement<T>[] =>
  people.flatMap(({ standIn, members }) => {
    const value = requirement(standIn);
    return members.map((member) => {
      const isStandIn = member === standIn;
      return {
        sample: member.sample_id,
        value: isStandIn || !standIn.affected ? value : null,
        person: isStandIn && standIn.affected && members.length > 1,
      };
    });
  });
