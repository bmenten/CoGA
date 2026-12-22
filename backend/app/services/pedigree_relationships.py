"""The relationship the recorded pedigree expects of each pair of samples (pure).

Sample QC compares what the genotypes of two samples look like with what the pedigree records
of them (``sample_integrity_qc``). What the pedigree records is read here, per person, from the
recorded parents alone: a path through a member without genotypes, or left out of the analysis,
counts as any other.

  * ``parent-child``: a recorded parent and child.
  * ``sibling``: children who share a parent and record no differing other parent.
  * ``second-degree``, ``third-degree``, ``distant``: every other pair with a common recorded
    ancestor, by the degree their pedigree kinship gives (``_degree_kind``). Grandparent,
    half-sibling, aunt or uncle are second degree; first cousin and great-grandparent third; a
    pair beyond the third degree is distant.
  * ``relative``: two members joined by a link of unknown degree (the PED's ``related_to=``) and
    by no recorded ancestor.
  * ``possibly-related``: a blood relative of one side of such a link with a blood relative of
    the other, and two members such links join to the same person. The pedigree expects neither
    a relationship of them nor its absence.
  * ``same-individual``: two samples of one person.

A pair in none of these is expected unrelated.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass

from .same_individual import same_individual_groups

# The relationship expected of two samples of one person (a same-individual link): their
# genotypes look a duplicate.
SAME_INDIVIDUAL_RELATION = "same-individual"

Pair = tuple[str, str]
# A person the kinship follows: a member, or the parent of two full siblings whom the pedigree
# does not record, named by the pair (``_kinship_parents``).
_Person = str | Pair

# The roles one person can hold of a child once: a child has one father and one mother.
_FATHER_AND_MOTHER = ("father", "mother")


def pair_key(a: str, b: str) -> Pair:
    """A pair in sorted order, the key for expected relationships."""
    return (a, b) if a <= b else (b, a)


def sample_pairs(samples: Iterable[str]) -> Iterator[Pair]:
    """Every pair of ``samples``, each in sorted order."""
    ordered = sorted(set(samples))
    for i, a in enumerate(ordered):
        for b in ordered[i + 1:]:
            yield a, b


def _sibling_relations(parents_of: Mapping[str, Mapping[str, str]]) -> dict[Pair, str]:
    """Classify pairs of children who share at least one parent.

    Full siblings share both parents (or share one parent when no conflicting second parent is
    recorded); children who share exactly one parent and carry distinct other parents are
    half-siblings (``second-degree``).
    """
    relations: dict[Pair, str] = {}
    children = sorted(parents_of)
    for i, c1 in enumerate(children):
        p1 = parents_of[c1]
        s1 = set(p1.values())
        for c2 in children[i + 1:]:
            p2 = parents_of[c2]
            s2 = set(p2.values())
            shared = s1 & s2
            if not shared:
                continue
            diff_other_parent = (len(shared) == 1) and (
                (len(s1) >= 2 and len(s2) >= 2)
                or any(p1.get(role) and p2.get(role) and p1[role] != p2[role] for role in _FATHER_AND_MOTHER)
            )
            relations[(c1, c2)] = "second-degree" if diff_other_parent else "sibling"
    return relations


def _kinship_parents(
    parents_of: Mapping[str, Mapping[str, str]], full_siblings: Iterable[Pair]
) -> dict[_Person, set[_Person]]:
    """The parents the kinship follows: those the pedigree records and, for two children held
    for full siblings who record one parent in common, the other parent of the two, whom the
    pedigree does not record. So the two are related as full siblings are, and their
    descendants through them, whichever other ancestors the pedigree records. A parent only
    one of the two records stays that one's alone."""
    parents: dict[_Person, set[_Person]] = {child: set(recorded.values()) for child, recorded in parents_of.items()}
    for pair in full_siblings:
        if len(set(parents_of[pair[0]].values()) & set(parents_of[pair[1]].values())) == 1:
            for child in pair:
                parents[child].add(pair)
    return parents


def _pedigree_kinship(parents_of: Mapping[_Person, Collection[_Person]]) -> Callable[[_Person, _Person], float]:
    """The kinship coefficient of two people by their parents: 0.25 for a parent and child or
    full siblings, 0.125 for the second degree, halving with each further degree, and 0 without
    a common ancestor. Two lines of descent add up: a child of related parents is closer to
    their relatives than the degree of one line.

    A person's kinship with another is half the sum of their parents' kinship with that other.
    The one of the later generation is replaced by their parents, so an ancestor is never
    traced towards a descendant, and the result does not depend on which of the two that is.
    A parent cycle is never stored: a new family and an edit of one are both refused it
    (``family_structure_validation``)."""
    generation_of: dict[_Person, int] = {}
    held: dict[frozenset[_Person], float] = {}

    def generation(person: _Person) -> int:
        if person not in generation_of:
            parents = parents_of.get(person, ())
            generation_of[person] = 1 + max((generation(parent) for parent in parents), default=-1)
        return generation_of[person]

    def kinship(a: _Person, b: _Person) -> float:
        if a == b:
            return 0.5
        pair = frozenset((a, b))
        if pair not in held:
            later, other = (a, b) if generation(a) >= generation(b) else (b, a)
            held[pair] = sum(kinship(parent, other) for parent in parents_of.get(later, ())) / 2
        return held[pair]

    return kinship


def _degree_kind(kinship: float) -> str:
    """The kind of two blood relatives who are neither parent and child nor siblings, by their
    pedigree ``kinship``: the degree is the number of halvings from 0.5, rounded, so the bounds
    between the degrees are the cut-points the genotype reading uses
    (``sample_integrity_qc.KINSHIP_SECOND_DEGREE``, ``KINSHIP_THIRD_DEGREE``). A kinship above the
    second degree's (half-siblings whose other parents are related, a grandparent of a child of
    related parents) is held for second degree: the closest kind such a pair has."""
    degree = round(-math.log2(2 * kinship))
    if degree <= 2:
        return "second-degree"
    return "third-degree" if degree == 3 else "distant"


def _expected_between_people(
    parents_of: Mapping[str, Mapping[str, str]], links: Collection[Pair], coparents: Collection[Pair]
) -> dict[Pair, str]:
    """The relationship the pedigree records of each pair of people it relates, by the parents
    of each person and the ``links`` of unknown degree between two people."""
    people = sorted(
        {*parents_of, *(parent for parents in parents_of.values() for parent in parents.values())}
        | {person for link in links for person in link}
    )
    siblings = _sibling_relations(parents_of)
    parent_and_child = {
        pair_key(parent, child) for child, parents in parents_of.items() for parent in parents.values()
    }
    full_siblings = {pair for pair, kind in siblings.items() if kind == "sibling"} - parent_and_child
    kinship = _pedigree_kinship(_kinship_parents(parents_of, full_siblings))

    between: dict[Pair, str] = {}
    for pair in sample_pairs(people):
        if pair in parent_and_child:
            between[pair] = "parent-child"
        elif pair in siblings:
            between[pair] = siblings[pair]
        elif kinship(*pair) > 0:
            between[pair] = _degree_kind(kinship(*pair))
        elif pair in links:
            between[pair] = "relative"
    # A link of unknown degree relates the blood relatives of its two sides too, by a degree as
    # unknown, and two members linked to the same person are both that person's relatives. Two
    # parents of one child stay expected unrelated: a relative linked to both sides of a couple
    # leaves their consanguinity check standing. A link between two people the recorded parents
    # relate adds nothing to what those say.
    possibly_related: set[Pair] = set()
    linked_to: dict[str, set[str]] = defaultdict(set)
    for one, other in sorted(links):
        if between[(one, other)] != "relative":
            continue
        linked_to[one].add(other)
        linked_to[other].add(one)
        ones = [person for person in people if kinship(person, one) > 0]
        others = [person for person in people if kinship(person, other) > 0]
        possibly_related.update(pair_key(a, b) for a in ones for b in others if a != b)
    for linked in linked_to.values():
        possibly_related.update(sample_pairs(linked))
    for pair in sorted(possibly_related - set(coparents)):
        between.setdefault(pair, "possibly-related")
    return between


@dataclass(frozen=True, slots=True)
class PedigreeRelationships:
    """What the pedigree records between the samples of a family."""

    # Sorted sample pair -> the relationship expected of it; a pair not here is expected unrelated.
    expected: dict[Pair, str]
    # The sorted sample pairs who are the two parents of one child.
    coparents: set[Pair]


def pedigree_relationships(
    parents_of: Mapping[str, Mapping[str, str]],
    relatives: Iterable[Pair],
    same_individual: Collection[Pair],
) -> PedigreeRelationships:
    """Read the pedigree per person, with the family's same-individual links: what the recorded
    parents (``parents_of``: child -> role -> parent) and the links of unknown degree
    (``relatives``) say of two people holds for every pair of their samples, and two samples of
    one person are expected identical. A mother and her child sampled twice each: all four pairs
    of the mother's and the child's samples are parent and child."""
    groups = same_individual_groups(same_individual)
    person = {sample: group[0] for group in groups for sample in group}
    samples_of = {group[0]: group for group in groups}

    def samples_between(pair: Pair) -> Iterator[Pair]:
        """Every pair of a sample of the one person of ``pair`` and a sample of the other."""
        for one in samples_of.get(pair[0], [pair[0]]):
            for other in samples_of.get(pair[1], [pair[1]]):
                yield pair_key(one, other)

    # The parents of each person, whichever of their samples records them. A parent recorded in
    # another role than father or mother is held beside any other: two samples of one person can
    # each record one.
    parents_per_person: dict[str, dict[str, str]] = {}
    for child, parents in parents_of.items():
        held = parents_per_person.setdefault(person.get(child, child), {})
        for role, parent in parents.items():
            parent_person = person.get(parent, parent)
            held.setdefault(role if role in _FATHER_AND_MOTHER else f"{role}:{parent_person}", parent_person)
    links = {
        pair_key(person.get(a, a), person.get(b, b)) for a, b in relatives if person.get(a, a) != person.get(b, b)
    }
    coparents = {pair for parents in parents_per_person.values() for pair in sample_pairs(parents.values())}

    between = _expected_between_people(parents_per_person, links, coparents)
    expected = {pair: kind for people, kind in between.items() for pair in samples_between(people)}
    for group in groups:
        expected.update(dict.fromkeys(sample_pairs(group), SAME_INDIVIDUAL_RELATION))
    return PedigreeRelationships(
        expected=expected,
        coparents={pair for people in coparents for pair in samples_between(people)},
    )
