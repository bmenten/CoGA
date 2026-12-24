"""The members of a PGT family as the disease-haplotype rules read them (REQ-PGT-005): each with what is recorded
of its person on any of its samples, and who is whose parent.

``pgt_disease_haplotype`` and ``pgt_recessive_haplotype`` share it. Pure: no I/O, and no haplotype block is read
here (``pgt_haplotype_blocks``). Each member comes with its place in the pedigree
(``haplotype_pedigree.member_places``).
"""

from __future__ import annotations

from typing import Any, Literal, Mapping, Sequence

from ..schemas.families import ClearDonor
from .haplotype_pedigree import MemberPlace
from .pgt_haplotype_blocks import Member, Origin, is_affected_member, is_carrier_status, is_known_non_carrier

_DONOR_SIDES: Mapping[ClearDonor, Origin] = {"egg": "maternal", "sperm": "paternal"}


def person(member: Member) -> str:
    """The person a sample is of: two samples of one person count once."""
    return str(member.get("person_id") or member.get("sample_id"))


def samples_of(member: Member, members: Sequence[Member]) -> list[Member]:
    return [one for one in members if person(one) == person(member)]


def _with_what_is_recorded(samples: Sequence[Member], member: Member) -> dict[str, Any]:
    """``member`` with the statuses and the sex recorded on any of ``samples``, those of its person: the
    disease on one of them holds, whatever another says."""
    recorded = {
        "clinical_status": ("affected", "unaffected"),
        "carrier_status": ("carrier", "not_carrier"),
        "carrier_type": ("obligate", "proven"),
        "sex": ("male", "female"),
    }
    values = {field: {one.get(field) for one in samples} for field in recorded}
    return {
        **member,
        **{
            field: next((value for value in known if value in values[field]), member.get(field))
            for field, known in recorded.items()
        },
    }


def embryos_parent(members: Sequence[Member], origin: Origin) -> list[Member]:
    """The embryos' parent on this side: one member, each sample of a parent sampled twice, or each of
    two people the embryos name there."""
    return [member for member in members if member["parent_side"] == origin]


def rule_members(members: Sequence[Member], clear_donor: ClearDonor | None) -> list[Member]:
    """The members, each with its place in the pedigree (``haplotype_pedigree.member_places``), as the rules
    read them: each sample with what is recorded of its person on any of its samples. With them, as the
    embryos' parent on that side, the donor the indication states to be without the disease (an egg donor
    who is not a carrier, a sperm donor who is unaffected), who has no sample and no block; but not where a
    parent is recorded there: the embryos are theirs, and an embryo recorded otherwise is no child of the
    couple."""
    people: list[Member] = [_with_what_is_recorded(samples_of(member, members), member) for member in members]
    if clear_donor is None or embryos_parent(members, _DONOR_SIDES[clear_donor]):
        return people
    side = _DONOR_SIDES[clear_donor]
    place: MemberPlace = {
        "parent_side": side,
        "parent_role": None,
        "parents": [],
        "mothers_family": side == "maternal",
        "open_sides": [],
        "parents_related": None,
    }
    return [*people, {"sample_id": "", **place, "carrier_status": "not_carrier", "donor": True}]


def recorded_status(member: Member) -> Literal["affected", "carrier", "not_carrier"] | None:
    """The status the rules read a member by: affected whatever its carrier status. None where neither counts."""
    if is_affected_member(member):
        return "affected"
    if is_carrier_status(member.get("carrier_status")):
        return "carrier"
    return "not_carrier" if is_known_non_carrier(member) else None


def has_the_disease(member: Member) -> bool:
    """On a homolog at least: an affected member's or a carrier's."""
    return recorded_status(member) in ("affected", "carrier")


def is_unaffected_non_carrier(member: Member) -> bool:
    return recorded_status(member) == "not_carrier"


def known_clear(people: Sequence[Member], *, unaffected_is_clear: bool) -> bool:
    """Whether ``people`` are each recorded as without the disease on any homolog: as not a carrier, or as
    unaffected where that says so, and neither as affected nor as a carrier. Of nobody: no."""
    return bool(people) and all(
        not has_the_disease(one)
        and (is_known_non_carrier(one) or (unaffected_is_clear and one.get("clinical_status") == "unaffected"))
        for one in people
    )


def is_child_of(member: Member, parents: Sequence[Member]) -> bool:
    """By the recorded parent-child links, whichever samples of the two they name."""
    return any(parent["sample_id"] in member["parents"] for parent in parents)


def parents_of(people: Sequence[Member], members: Sequence[Member]) -> list[Member]:
    """The recorded parents of any of ``people``, whichever samples of them the links name."""
    return [one for one in members if any(one["sample_id"] in child["parents"] for child in people)]
