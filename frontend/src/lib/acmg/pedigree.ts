// The proband's parents for the de novo criteria (PS2 / PM6), read from the pedigree's
// parent-child links as the backend's de novo mode reads them
// (small_variant_inheritance_pairs._de_novo_parent_links), and not from the member roles: a PED
// import stores everyone who has a child as 'father' or 'mother' (ped_service), so a lookup
// by role can find a grandparent and compare the proband with them.

import type { AcmgParentLink, AcmgParentageCheck } from './types';

// The slice of a family relationship (ApiFamilyRelationship) read here, so the engine stays
// free of the API types.
export interface PedigreeRelationshipLike {
  relationship_type: string;
  sample_id_a: string;
  sample_id_b: string;
  role_a?: string | null;
  role_b?: string | null;
}

const isParentRole = (role: string): role is AcmgParentLink['role'] =>
  role === 'father' || role === 'mother' || role === 'parent';

/**
 * The parent → child links among a family's relationships, the parent on either side, with the
 * role the link gives: father, mother or the generic 'parent'. A generic parent never names the
 * proband's father or mother (parentsOf), but is a biological parent whose ALT call rules de novo
 * out (biologicalParentsOf), as in the backend.
 */
export function parentLinksFromRelationships(
  relationships?: readonly PedigreeRelationshipLike[] | null,
): AcmgParentLink[] {
  const links: AcmgParentLink[] = [];
  for (const relationship of relationships ?? []) {
    if (relationship.relationship_type !== 'parent_child') continue;
    const { sample_id_a: sampleA, sample_id_b: sampleB } = relationship;
    if (!sampleA || !sampleB) continue;
    const roleA = (relationship.role_a ?? '').toLowerCase();
    const roleB = (relationship.role_b ?? '').toLowerCase();
    if (roleB === 'child' && isParentRole(roleA)) {
      links.push({ childId: sampleB, parentId: sampleA, role: roleA });
    } else if (roleA === 'child' && isParentRole(roleB)) {
      links.push({ childId: sampleA, parentId: sampleB, role: roleB });
    }
  }
  return links;
}

/**
 * The person each linked sample is a sample of, by the family's same-individual links: the
 * first sample ID (in sort order) of the samples the links join, directly or through another
 * sample. A sample without such a link is absent: it is a person of its own.
 */
export function personOfSamples(
  relationships?: readonly PedigreeRelationshipLike[] | null,
): Record<string, string> {
  const parent = new Map<string, string>();
  const root = (id: string): string => {
    let current = id;
    while (parent.get(current) !== undefined && parent.get(current) !== current) current = parent.get(current)!;
    return current;
  };
  for (const relationship of relationships ?? []) {
    if (relationship.relationship_type !== 'same_individual') continue;
    const { sample_id_a: sampleA, sample_id_b: sampleB } = relationship;
    if (!sampleA || !sampleB || sampleA === sampleB) continue;
    if (!parent.has(sampleA)) parent.set(sampleA, sampleA);
    if (!parent.has(sampleB)) parent.set(sampleB, sampleB);
    const [low, high] = [root(sampleA), root(sampleB)].sort();
    parent.set(high, low);
  }
  const personOf: Record<string, string> = {};
  for (const sampleId of parent.keys()) personOf[sampleId] = root(sampleId);
  return personOf;
}

// One sample id per distinct parent person linked to the child in one of `roles`, the links
// read at person level (a link attached to any sample of the child or parent resolves to that
// person).
function linkedParentPersons(
  childId: string,
  links: readonly AcmgParentLink[],
  personOf: Readonly<Record<string, string>>,
  roles: readonly AcmgParentLink['role'][],
): string[] {
  const canonical = (id: string): string => personOf[id] ?? id;
  const childPerson = canonical(childId);
  const byPerson = new Map<string, string>();
  for (const link of links) {
    if (!roles.includes(link.role) || canonical(link.childId) !== childPerson) continue;
    const parentPerson = canonical(link.parentId);
    if (!byPerson.has(parentPerson)) byPerson.set(parentPerson, link.parentId);
  }
  return [...byPerson.values()];
}

/**
 * The sample ids of a child's father and mother, resolved at person level when `personOf` is
 * supplied. A role that two different parent persons hold for the child names no one, and a
 * generic 'parent' link names neither.
 */
export function parentsOf(
  childId: string,
  links: readonly AcmgParentLink[] = [],
  personOf: Readonly<Record<string, string>> = {},
): { father?: string; mother?: string } {
  const named = (role: 'father' | 'mother'): string | undefined => {
    const held = linkedParentPersons(childId, links, personOf, [role]);
    return held.length === 1 ? held[0] : undefined;
  };
  return { father: named('father'), mother: named('mother') };
}

/**
 * One sample id for each distinct parent person the pedigree links to the child, in any role
 * (father, mother or the generic 'parent'), resolved at person level as parentsOf resolves them.
 */
export function biologicalParentsOf(
  childId: string,
  links: readonly AcmgParentLink[] = [],
  personOf: Readonly<Record<string, string>> = {},
): string[] {
  return linkedParentPersons(childId, links, personOf, ['father', 'mother', 'parent']);
}

// The slices of the Sample QC report read here (ApiSampleIntegrityQc's relatedness and
// Mendelian checks), so the engine stays free of the API types.
export interface RelatednessCheckLike {
  sample_a: string;
  sample_b: string;
  expected_relationship: string;
  inferred_relationship: string;
  status: string;
  message: string;
}

export interface MendelianCheckLike {
  child: string;
  parents: string[];
  status: string;
  message: string;
}

export interface SampleQcLike {
  relatedness_checks?: readonly RelatednessCheckLike[] | null;
  mendelian_checks?: readonly MendelianCheckLike[] | null;
}

const PARENTAGE_PRECEDENCE: Record<AcmgParentageCheck['status'], number> = {
  unconfirmed: 0,
  confirmed: 1,
  refuted: 2,
};

/**
 * What the Sample QC says of each parent of a child, matched at person level when `personOf`
 * is provided and keyed by both each parent's sample id and their canonical person id.
 * When multiple sample pairs exist for the same parent/child persons, `refuted` takes
 * precedence over `confirmed`, which takes precedence over `unconfirmed`.
 */
export function parentageFromSampleQc(
  childId: string,
  qc?: SampleQcLike | null,
  personOf: Readonly<Record<string, string>> = {},
): Record<string, AcmgParentageCheck> {
  const canonical = (id: string): string => personOf[id] ?? id;
  const childPerson = canonical(childId);
  const byParentPerson = new Map<string, AcmgParentageCheck>();
  const sampleIdsByPerson = new Map<string, Set<string>>();

  const record = (parentId: string, check: AcmgParentageCheck) => {
    const parentPerson = canonical(parentId);
    const ids = sampleIdsByPerson.get(parentPerson) ?? new Set<string>();
    ids.add(parentId);
    ids.add(parentPerson);
    sampleIdsByPerson.set(parentPerson, ids);
    const existing = byParentPerson.get(parentPerson);
    if (!existing || PARENTAGE_PRECEDENCE[check.status] > PARENTAGE_PRECEDENCE[existing.status]) {
      byParentPerson.set(parentPerson, check);
    }
  };

  for (const pair of qc?.relatedness_checks ?? []) {
    if (pair.expected_relationship !== 'parent-child') continue;
    const parentId =
      canonical(pair.sample_a) === childPerson
        ? pair.sample_b
        : canonical(pair.sample_b) === childPerson
          ? pair.sample_a
          : null;
    if (!parentId) continue;
    if (pair.status === 'fail') {
      record(parentId, { status: 'refuted', message: pair.message });
      continue;
    }
    if (pair.status !== 'pass' || pair.inferred_relationship !== 'parent-child') {
      record(parentId, { status: 'unconfirmed', message: pair.message });
      continue;
    }
    const parentPerson = canonical(parentId);
    // A Mendelian check that did not pass beside a passing pair: the QC contradicts itself.
    const mendelian = (qc?.mendelian_checks ?? []).find(
      (check) =>
        canonical(check.child) === childPerson &&
        check.parents.some((parent) => canonical(parent) === parentPerson) &&
        check.status !== 'pass' &&
        check.status !== 'skip',
    );
    record(
      parentId,
      mendelian
        ? { status: 'unconfirmed', message: `${pair.message} ${mendelian.message}` }
        : { status: 'confirmed', message: pair.message },
    );
  }

  const checks: Record<string, AcmgParentageCheck> = {};
  for (const [parentPerson, check] of byParentPerson.entries()) {
    for (const key of sampleIdsByPerson.get(parentPerson) ?? [parentPerson]) {
      checks[key] = check;
    }
  }
  return checks;
}
