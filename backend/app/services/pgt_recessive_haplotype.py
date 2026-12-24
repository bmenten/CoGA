"""The disease haplotypes of an autosomal recessive disorder at the region of interest, each side of the embryos'
parents read apart (REQ-PGT-005; ``pgt_disease_haplotype`` holds the other models).

An affected member has the disease on both homologs: each homolog it is seen to carry is a disease haplotype, and
of an affected parent of the embryos both are (the owner's decision of 2026-12-22). For the relatives who were
tested one sentence is the whole rule (the owner's decision of 2026-12-23): what one tested as not a carrier has is
clear, and a tested carrier has the variant on exactly one of its two homologs. The disease haplotype of a side is
the one homolog left of

* those each affected member seen there has or, where none is, the two of the embryos' parent, a tested carrier;
* of these, the one a grandparent has who is a tested carrier, where the other grandparent was tested and is not a
  carrier: the parent has the variant from this one. Any other carrier grandparent does not tell it, since the
  parent may have the variant from either;
* without those a relative tested as not a carrier has: a grandparent, a brother or sister of the parent's, a
  child of the couple.

*Not a carrier* is a test's result, and so is *carrier* of type proven or obligate. A carrier of another type or of
none counts for nothing, as does *unaffected*, and no embryo counts as a tested relative. What a tested relative has
is what it shows at every position of the region.

What is recorded and what is read may contradict each other:

* no homolog is left, or none that the parent, who is not affected, can have the disease on as its own parents are
  recorded (``_may_be_from``);
* the affected members have both homologs of that parent, or one that a relative who is not a carrier has too;
* of a parent and a child, one is affected and the other is not a carrier (``_at_odds_by_descent``);
* a relative who is a tested carrier has none of the disease haplotypes, or two (``_contradicts``).

No disease haplotype is then told on the side, and who was read there is kept to be named
(``SideReading.contradicts``).

Pure: no I/O.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from itertools import permutations
from typing import Callable, Mapping, Sequence

from .pgt_haplotype_blocks import (
    SIDES,
    Member,
    Origin,
    Region,
    SegmentMap,
    Signature,
    carried_signatures,
    has_lane_of,
    homologs_throughout,
    is_affected_member,
    member_role,
    tells_each_lane,
)
from .pgt_rule_members import (
    embryos_parent,
    has_the_disease,
    is_child_of,
    is_unaffected_non_carrier,
    known_clear,
    parents_of,
    person,
    recorded_status,
    samples_of,
)

_TESTED_CARRIER_TYPES = ("proven", "obligate")


@dataclass(frozen=True, slots=True)
class SideReading:
    """What the members tell of one parent's side."""

    # The disease haplotypes there: one, or both of an affected parent. Empty: not told.
    homologs: frozenset[Signature]
    # The members that rests on, in member order: each affected one who was read, whatever it shows, each tested one who
    # counts, a grandparent whose block tells what the other one gave, and whoever contradicts them.
    read: tuple[Member, ...]
    contradicts: bool = False


def _is_tested_carrier(member: Member) -> bool:
    return recorded_status(member) == "carrier" and member.get("carrier_type") in _TESTED_CARRIER_TYPES


def counts_by_status(member: Member) -> bool:
    """Whether what is recorded of a member counts: as affected, as not a carrier, or as a tested carrier."""
    return recorded_status(member) in ("affected", "not_carrier") or _is_tested_carrier(member)


def _other_grandparents(grandparent: Member, members: Sequence[Member]) -> list[Member]:
    """The other recorded parent of the embryos' parent whose parent this is."""
    children = [one for one in members if one["parent_side"] and is_child_of(one, [grandparent])]
    return [one for one in parents_of(children, members) if person(one) != person(grandparent)]


def _may_be_from(
    grandparents: Sequence[Member], homolog: Signature, throughout: Callable[[Member], set[Signature]]
) -> bool:
    """Whether the embryos' parent, who is not affected, may have the disease on ``homolog`` alone as its own parents
    are recorded, in the file or not: who gave it that one is not recorded as not a carrier, and who gave it the other
    one not as affected. Which of the two gave which their blocks tell, of a grandparent who was not tested too."""
    seen = {
        person(one): {told for sample in samples_of(one, grandparents) for told in throughout(sample)}
        for one in grandparents
    }

    def gave_it(one: Member) -> bool:
        return not is_unaffected_non_carrier(one) and (not seen[person(one)] or homolog in seen[person(one)])

    def gave_the_other(one: Member) -> bool:
        return not is_affected_member(one) and seen[person(one)] != {homolog}

    return len(seen) < 2 or any(
        gave_it(one) and gave_the_other(other)
        for one, other in permutations(grandparents, 2)
        if person(one) != person(other)
    )


def _at_odds_by_descent(read: Sequence[Member], members: Sequence[Member]) -> list[Member]:
    """The members of whom one of a parent and a child is affected and the other is not a carrier, where one of the two
    is among those ``read``: one of the two statuses is wrong."""
    return [
        one
        for one in members
        for other in members
        if {recorded_status(one), recorded_status(other)} == {"affected", "not_carrier"}
        and (is_child_of(one, [other]) or is_child_of(other, [one]))
        and (one in read or other in read)
    ]


def _read_side(members: Sequence[Member], segments: SegmentMap, region: Region, origin: Origin) -> SideReading:
    def shown(member: Member) -> set[Signature]:
        return carried_signatures(member, segments, region, origin)

    def throughout(member: Member) -> set[Signature]:
        return homologs_throughout(member, segments, region, origin)

    def reading(homologs: set[Signature], read: Sequence[Member], at_odds: Sequence[Member] = ()) -> SideReading:
        named = [*read, *at_odds]
        return SideReading(
            frozenset() if at_odds else frozenset(homologs), tuple(one for one in members if one in named), bool(at_odds)
        )

    parent = embryos_parent(members, origin)
    # What is recorded of the embryos' other parent is of the other side.
    family = [one for one in members if one["parent_side"] in (None, origin) and member_role(one) != "embryo"]
    affected = [one for one in members if is_affected_member(one) and carried_signatures(one, segments, region)]
    non_carriers = [one for one in family if is_unaffected_non_carrier(one) and throughout(one)]
    if any(is_affected_member(one) for one in parent):
        # Read wherever a member shows one: the parent may have no block there.
        both = {homolog for one in members for homolog in shown(one)}
        return reading(both, parent, [*non_carriers, *_at_odds_by_descent(parent, family)])
    show_it = [one for one in affected if shown(one)]
    must_have = [shown(one) for one in show_it]
    tell = [*show_it, *non_carriers]
    if not must_have:
        both = {homolog for one in parent for homolog in throughout(one)}
        one_person = len({person(one) for one in parent}) == 1
        if not one_person or len(both) != 2 or not all(_is_tested_carrier(one) for one in parent):
            return reading(set(), affected)
        must_have.append(both)
        tell += parent
    grandparents = parents_of(parent, members)
    for grandparent in grandparents:
        others = _other_grandparents(grandparent, members)
        if _is_tested_carrier(grandparent) and known_clear(others, unaffected_is_clear=False) and throughout(grandparent):
            must_have.append(throughout(grandparent))
            tell += [grandparent, *others]
    left = set.intersection(*must_have).difference(*(throughout(one) for one in non_carriers))
    told = left if len(left) == 1 else set()
    at_odds = _at_odds_by_descent(tell, family)
    if not left:
        at_odds += tell
    elif not any(_may_be_from(grandparents, homolog, throughout) for homolog in left):
        at_odds += grandparents
    if len(told.union(*(throughout(one) for one in show_it))) > 1:
        at_odds += parent
    # A grandparent whose block tells which homolog the other one gave, where that one is affected or not a carrier.
    held = [
        one
        for one in grandparents
        if told
        and throughout(one)
        and any(recorded_status(other) in ("affected", "not_carrier") for other in _other_grandparents(one, members))
    ]
    return reading(told, [*affected, *tell, *held], at_odds)


def _may_have_it_on_another(carrier: Member, members: Sequence[Member]) -> bool:
    """Whether the record leaves a carrier among the relatives the variant on a homolog the embryos' parent has not
    got: a child of someone affected, who passes the disease on with either homolog; a grandparent, where the parent
    may have it from the other one, who has the disease too, as recorded or since the grandparent has an affected
    child; and one with other parents than the embryos' parent, as a cousin, a half-sister or a donor's child, of
    whom one may be a carrier. Not a brother or sister of the parent's, nor one whose parents are not recorded."""
    if any(is_affected_member(one) for one in parents_of([carrier], members)):
        return True
    couple = [one for one in members if one["parent_side"]]
    if any(is_child_of(one, [carrier]) for one in couple):
        return any(has_the_disease(one) for one in _other_grandparents(carrier, members)) or any(
            is_affected_member(one) and is_child_of(one, [carrier]) for one in members
        )
    return bool(carrier["parents"]) and all(carrier["parents"] != one["parents"] for one in couple)


def _contradicts(
    carrier: Member,
    members: Sequence[Member],
    segments: SegmentMap,
    region: Region,
    sides: Mapping[Origin, SideReading],
) -> bool:
    """Whether a relative who is a tested carrier has two of the disease haplotypes, or none: each homolog it shows is
    then the other one of a side that is told, all over the region, and the record does not leave it the variant on
    one it does not share (:func:`_may_have_it_on_another`)."""
    diseased = {homolog for side in sides.values() for homolog in side.homologs}
    throughout = {homolog for side in SIDES for homolog in homologs_throughout(carrier, segments, region, side)}
    if len(throughout & diseased) > 1:
        return True
    shown = carried_signatures(carrier, segments, region)
    return (
        bool(shown)
        and shown == throughout
        and not shown & diseased
        and all(sides[homolog.origin].homologs for homolog in shown)
        and tells_each_lane(carrier, segments, region)
        and not (
            has_lane_of("untransmitted", carrier, segments, region) and _may_have_it_on_another(carrier, members)
        )
    )


def read_sides(members: Sequence[Member], segments: SegmentMap, region: Region) -> dict[Origin, SideReading]:
    """What the members, as the rules read them (``pgt_rule_members.rule_members``), tell of each side: the disease
    haplotypes there, held against each relative who is a tested carrier and shows a homolog of a side that is told."""
    told = {origin: _read_side(members, segments, region, origin) for origin in SIDES}
    sides = dict(told)
    for carrier in members:
        if carrier["parent_side"] or member_role(carrier) == "embryo" or not _is_tested_carrier(carrier):
            continue
        contradicts = _contradicts(carrier, members, segments, region, told)
        for origin in {homolog.origin for homolog in carried_signatures(carrier, segments, region)}:
            if not told[origin].homologs:
                continue
            side = sides[origin]
            sides[origin] = replace(
                side,
                homologs=frozenset() if contradicts else side.homologs,
                read=tuple(one for one in members if one in side.read or one is carrier),
                contradicts=side.contradicts or contradicts,
            )
    return sides
