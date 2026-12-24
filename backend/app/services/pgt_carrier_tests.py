"""Whose carrier tests the disease haplotypes at an indication rest on (REQ-PGT-016).

A member recorded as not a carrier was tested, and so was a proven carrier; an obligate carrier follows
from the pedigree, and what is reported or inferred is no test. The calls rest on such a test where some
of the tests tell, with all else that is recorded, the same disease haplotypes and the same sides left
open as all of them, and no longer do once it alone is taken away. So nobody's test counts where the
affected relatives tell them whatever the tests say; each of two relatives' does where either would do;
and so does one's that only takes away the doubt another's brings.

It adds no rule on relatives: it reads the members again by the rules the calls were made with
(``pgt_disease_haplotype``), without the tests of some. Pure: no I/O.
"""

from __future__ import annotations

from itertools import combinations
from typing import Callable, Collection, Sequence

from .pgt_disease_haplotype import DiseaseModel
from .pgt_haplotype_blocks import Member
from .pgt_rule_members import person, recorded_status

# Every set of the tested people is tried, twice as many for each person more: a family with more of them
# than this is asked for all. So the rules are read at most 257 times: a fraction of a second, or up to a few
# seconds where a relative's block is left out and who the calls rest on is worked out at each reading.
MOST_TESTED = 8


def _was_tested(member: Member) -> bool:
    """The donor an indication states to be without the disease is no member, and has no test of its own."""
    status = recorded_status(member)
    return not member.get("donor") and (
        status == "not_carrier" or (status == "carrier" and member.get("carrier_type") == "proven")
    )


def _without_tests(members: Sequence[Member], people: Collection[str]) -> list[Member]:
    return [
        {**member, "carrier_status": "unknown", "carrier_type": None} if person(member) in people else member
        for member in members
    ]


def whose_tests_count(members: Sequence[Member], tell: Callable[[Sequence[Member]], DiseaseModel]) -> set[str]:
    """The people, by ``person_id``, whose carrier tests the disease haplotypes rest on, as ``tell`` reads
    them from the ``members`` (``pgt_rule_members.rule_members``)."""
    tested = sorted({person(member) for member in members if _was_tested(member)})
    if len(tested) > MOST_TESTED:
        return set(tested)
    told = tell(members)
    enough = {
        frozenset(some)
        for count in range(len(tested) + 1)
        for some in combinations(tested, count)
        if tell(_without_tests(members, set(tested).difference(some))) == told
    }
    return {one for some in enough for one in some if some - {one} not in enough}
