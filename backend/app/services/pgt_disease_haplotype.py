"""The PGT disease haplotype at the region of interest (REQ-PGT-005): which homologs of the embryos'
parents carry the disease, and on which side the record leaves it open.

Pure rules, no I/O, on the members' haplotype blocks, their recorded statuses and their places in the
pedigree (``haplotype_pedigree.member_places``). ``pgt_embryo_calls`` calls each member against them.

The rules (the in-app reference ``/docs/reference/haplotype-segregation``):

* the embryos' father and mother are the members with a ``parent_side``: the role does not tell
  them, as a grandparent is a father or a mother too;
* what is recorded of one sample of a person holds for each (``rule_members``);
* under a dominant model the disease haplotype is the one homolog every affected member and
  obligate carrier carries at the ROI (at least two people: two samples of one person, by
  ``person_id``, are one), less any a member recorded as not a carrier carries. It is on one of a
  member's two homologs: a member with a lane nothing tells of, of unknown lineage or not read, may
  carry it there, and is not counted;
* under the recessive models each parent's side is read apart, and each homolog an affected member is
  seen to carry is a disease haplotype, whatever the other. Recessive: the one homolog the affected
  members share there, or with an affected parent each of that parent's homologs, since both
  carry the disease (the owner's decision of 2026-12-22). X-linked recessive: the one X of a
  father recorded as affected or as a carrier; else the homolog the affected males with an X of
  that side share; where no affected male has one, the affected females', but beside an affected
  male or a father recorded as a carrier not on the father's side, nor on the mother's where she
  is recorded as not a carrier. None where an affected male has a homolog of each side (a PAR),
  or an affected relative no recorded sex: no one X tells it;
* a relative whose markers at the ROI do not bear out its block is not used, and never adds a disease
  haplotype or a clear side by that (``infer_from_checked``; the owner's decision of 2026-12-23);
* a side may be undecided (``DiseaseModel.undecided_sides``): the recorded statuses do not say
  that a homolog there other than its disease haplotype is free of the disease, so no member is
  called clear on it;
* dominant, by the owner's decisions of 2026-12-23, until the embryos' parent on that side is
  recorded as not a carrier, undecided are: the other side than the disease haplotype's where the
  pedigree relates the two parents (``haplotype_pedigree.shared_ancestry``), and that of a parent
  from whom the members who carry the disease may all have it, on a homolog not seen in one of them
  whose recorded pedigree leaves its other parent open (``haplotype_pedigree.open_sides``); in the
  second case no disease haplotype is told;
* recessive, undecided is a side without a disease haplotype;
* X-linked recessive, the mother's side. An affected female may be a carrier of one X with symptoms, so the
  mother's other X than the disease haplotype may carry the disease too. The side is undecided:

  - for an affected mother (the owner's decision of 2026-12-22);
  - without a disease haplotype there, until she is recorded as not a carrier (the same decision);
  - with it read from the daughter of an affected father (the same decision). Read alike: from affected
    females alone, unless she is recorded as not a carrier, or the couple's daughter shows it and her father
    is recorded as without the disease;
  - where a member with the disease may have it on that other X (``_may_have_it_on_her_other_x``; the
    owner's decisions of 2026-12-23): an affected daughter of hers who shows it, or was not seen to have
    either; a carrier daughter who shows it; her own mother or sister, affected or a carrier, who has it and
    not the disease haplotype; an affected daughter of the father's whose own mother is not recorded. Read
    alike: any other relative of hers, as her mother and sister;
  - even for a mother recorded as not a carrier, where only females are affected and one of them, a daughter
    of the father's, was not seen to have either X, until her own mother is recorded
    (``_may_be_the_couples``; the owner's decision of 2026-12-23).

  But not where a relative recorded as not a carrier has that other X (``_non_carriers_with_her_other_x``;
  the owner's decision of 2026-12-23);
* X-linked recessive, an unaffected father's X is not at risk (the owner's confirmed rule of
  2026-10-14), but where only females are affected a daughter's homologs of both sides are
  disease haplotypes, unless her father is recorded as a carrier and her mother as not a
  carrier: an embryo with the same two is at risk. Where the one from her father is not seen, his
  side is undecided, whatever is recorded of the embryos' father;
* X-linked recessive, undecided on the father's side, until his status is recorded, is an X that a
  member with the disease may have too (``_may_have_his_x``): an affected female who is not of the
  mother's family (the owner's decision of 2026-12-22), or a man or a carrier of his own family (the
  owner's decision of 2026-12-23). So is that of a father whom the pedigree relates to the mother
  through the X (the owner's decision of 2026-12-23). Where the embryos have no father recorded every
  child of their mother counts as possibly his, and every man who is not of her family as possibly
  him or a relative of his;
* X-linked recessive, undecided too are: the side of a father recorded as affected or as a carrier
  where his X is not read, a side whose affected members share no one homolog, and both sides where an
  affected member tells of neither (``_tells_no_x``);
* X-linked recessive, an indication may state that the egg donor is not a carrier, or that the
  sperm donor is unaffected (``clear_donor``; the owner's decision of 2026-12-22). The donor is then
  the embryos' parent on that side, recorded as not a carrier (``rule_members``), where no parent
  is recorded there.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from itertools import product
from typing import Any, Collection, Iterable, Iterator, Literal, Mapping, Sequence

from ..schemas.families import ClearDonor
from ..schemas.pgt import PgtDiseaseHaplotypeKind
from .haplotype_pedigree import MemberPlace
from .pgt_haplotype_blocks import (
    SIDES,
    Lane,
    Member,
    Origin,
    Region,
    Segment,
    SegmentMap,
    Signature,
    blocks_in_region,
    carried_signatures,
    covers_region,
    has_lane_of,
    homologs_in_region,
    is_affected_member,
    is_carrier_status,
    is_homolog_label,
    is_known_non_carrier,
    lane_lineage,
    lane_signature,
    member_role,
    normalize_sex,
    overlaps,
    segment_map,
)

Mode = Literal["dominant", "recessive", "x_linked_dominant", "x_linked_recessive", "unknown"]

DOMINANT_MODES: tuple[Mode, ...] = ("dominant", "x_linked_dominant")
_LANES: tuple[Lane, Lane] = ("hap1", "hap2")
_DONOR_SIDES: Mapping[ClearDonor, Origin] = {"egg": "maternal", "sperm": "paternal"}
_RECESSIVE_KINDS: Mapping[Mode, Mapping[Origin, PgtDiseaseHaplotypeKind]] = {
    "recessive": {"paternal": "recessive-paternal", "maternal": "recessive-maternal"},
    "x_linked_recessive": {"paternal": "x-linked", "maternal": "x-linked"},
}


@dataclass(frozen=True, slots=True)
class DiseaseSignature:
    origin: Origin
    value: str
    kind: PgtDiseaseHaplotypeKind

    @property
    def signature(self) -> Signature:
        return Signature(self.origin, self.value)


@dataclass(frozen=True, slots=True)
class DiseaseModel:
    mode: Mode
    signatures: tuple[DiseaseSignature, ...]
    informative: bool
    # The sides where a homolog that is no disease haplotype may still carry the disease, as the
    # statuses are recorded: no member is called clear there.
    undecided_sides: tuple[Origin, ...] = ()
    # The side of a donor stated to be without the disease (``rule_members``).
    clear_donor_side: Origin | None = None


def normalize_inheritance(inheritance_model: Any) -> Mode:
    normalized = re.sub(r"[\s-]+", "_", str(inheritance_model or "").strip().upper())
    if not normalized:
        return "unknown"
    if normalized in ("AD", "AUTOSOMAL_DOMINANT", "DOMINANT"):
        return "dominant"
    if normalized in ("AR", "AUTOSOMAL_RECESSIVE", "RECESSIVE"):
        return "recessive"
    if normalized in ("XLD", "X_LINKED_DOMINANT", "XL_DOMINANT"):
        return "x_linked_dominant"
    if normalized in ("XLR", "X_LINKED_RECESSIVE", "XL_RECESSIVE", "X_LINKED"):
        return "x_linked_recessive"
    return "unknown"


def _intersect_candidates(
    members: Sequence[Member], segments: SegmentMap, region: Region, origin: Origin | None = None
) -> set[Signature]:
    """The homologs every member that carries any at the region shares. A member with none
    there (greyed by the lineage, or off the region) is not informative, not a zero."""
    carried = [shown for member in members if (shown := carried_signatures(member, segments, region, origin))]
    return set.intersection(*carried) if carried else set()


def _is_unaffected_non_carrier(member: Member) -> bool:
    return not is_affected_member(member) and is_known_non_carrier(member)


def _remove_known_non_carriers(
    candidates: set[Signature], members: Sequence[Member], segments: SegmentMap, region: Region
) -> set[Signature]:
    """The candidates no member recorded as not a carrier has."""
    return candidates.difference(
        *(carried_signatures(member, segments, region) for member in members if _is_unaffected_non_carrier(member))
    )


def _unique(candidates: set[Signature]) -> Signature | None:
    return next(iter(candidates)) if len(candidates) == 1 else None


def _dominant_informative(members: Sequence[Member]) -> list[Member]:
    """The affected members and obligate carriers: under a dominant model each carries the disease
    haplotype."""
    return [
        member
        for member in members
        if is_affected_member(member)
        or (is_carrier_status(member.get("carrier_status")) and member.get("carrier_type") == "obligate")
    ]


def _tells_each_lane(member: Member, segments: SegmentMap, region: Region) -> bool:
    """Whether each lane of the member's blocks over the region names a homolog, or is told to hold none
    of the parents' (untransmitted). One of unknown lineage, or not read ('?'), may hold any of them: that the
    member does not have the disease haplotype cannot be said."""
    return all(
        lane_lineage(segment, lane) == "untransmitted"
        or ((homolog := lane_signature(member, segment, lane, region.chr)) and is_homolog_label(homolog.value))
        for segment, lanes in blocks_in_region(member, segments, region)
        for lane in lanes
    )


def _has_it_in_each_block(homolog: Signature, member: Member, segments: SegmentMap, region: Region) -> bool:
    """Whether the member was read at the region, and with this homolog wherever it was."""
    blocks = blocks_in_region(member, segments, region)
    return bool(blocks) and all(
        any(lane_signature(member, segment, lane, region.chr) == homolog for lane in lanes) for segment, lanes in blocks
    )


def _dominant_contributing(members: Sequence[Member], segments: SegmentMap, region: Region) -> list[Member]:
    """Those of them whose homologs at the region are compared: they show one, and each lane is told."""
    return [
        member
        for member in _dominant_informative(members)
        if carried_signatures(member, segments, region) and _tells_each_lane(member, segments, region)
    ]


def _affected_of_sex(members: Sequence[Member], sex: Literal["male", "female"]) -> list[Member]:
    return [member for member in members if is_affected_member(member) and normalize_sex(member.get("sex")) == sex]


def _person(member: Member) -> str:
    """The person a sample is of: two samples of one person count once."""
    return str(member.get("person_id") or member.get("sample_id"))


def _samples_of(member: Member, members: Sequence[Member]) -> list[Member]:
    return [one for one in members if _person(one) == _person(member)]


def _with_what_is_recorded(samples: Sequence[Member], member: Member) -> dict[str, Any]:
    """``member`` with the statuses and the sex recorded on any of ``samples``, those of its person: the
    disease on one of them holds, whatever another says."""
    recorded = {
        "clinical_status": ("affected", "unaffected"),
        "carrier_status": ("carrier", "not_carrier"),
        "carrier_type": ("obligate",),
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


def _embryos_parent(members: Sequence[Member], origin: Origin) -> list[Member]:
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
    people: list[Member] = [_with_what_is_recorded(_samples_of(member, members), member) for member in members]
    if clear_donor is None or _embryos_parent(members, _DONOR_SIDES[clear_donor]):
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


def _has_the_disease(member: Member) -> bool:
    """On a homolog at least: an affected member's or a carrier's."""
    return is_affected_member(member) or is_carrier_status(member.get("carrier_status"))


def _men_have_one_x(segments: SegmentMap, region: Region) -> bool:
    """Whether a man has one copy of the region, not from his father: in a pseudo-autosomal region, as on
    an autosome, he has a homolog of his father's too."""
    overlapping = [segment for held in segments.values() for segment in held if overlaps(segment, region)]
    return all(segment.get("hemizygous_in_males") is True for segment in overlapping)


def _told_sex(member: Member) -> str:
    """A member's sex, where a parent-child link names it as a father or a mother by that link: its own may not
    be recorded."""
    return {"father": "male", "mother": "female"}.get(member["parent_role"], normalize_sex(member.get("sex")))


def _may_have_one_x(member: Member, segments: SegmentMap, region: Region) -> bool:
    """Whether a member has one X alone, his mother's, as a man has, or may have: one whose sex nothing tells."""
    return _told_sex(member) != "female" and _men_have_one_x(segments, region)


def _parents_related(members: Sequence[Member], segments: SegmentMap, region: Region) -> bool:
    """Whether the pedigree relates the embryos' parents, through whom a homolog of the region may have
    come down to both (``haplotype_pedigree.shared_ancestry``)."""
    through = ("any",) if _men_have_one_x(segments, region) else ("any", "autosomes")
    return any(member["parents_related"] in through for member in members)


def _every_homolog_diseased(members: Sequence[Member], mode: Mode, origin: Origin) -> bool:
    """Whether each homolog the embryos' parent has on this side carries the disease: both of an
    affected parent's under a recessive model; under X-linked recessive the one X of a father
    recorded as affected or as a carrier. An affected mother may be a carrier with symptoms."""
    parents = _embryos_parent(members, origin)
    if mode == "recessive":
        return any(is_affected_member(parent) for parent in parents)
    return origin == "paternal" and any(_has_the_disease(parent) for parent in parents)


def _known_clear(people: Sequence[Member], *, unaffected_is_clear: bool) -> bool:
    """Whether ``people`` are each recorded as without the disease on any homolog: as not a carrier, or as
    unaffected where that says so, and neither as affected nor as a carrier. Of nobody: no."""
    return bool(people) and all(
        not _has_the_disease(one)
        and (is_known_non_carrier(one) or (unaffected_is_clear and one.get("clinical_status") == "unaffected"))
        for one in people
    )


def _recorded_clear(members: Sequence[Member], mode: Mode, origin: Origin) -> bool:
    """Whether the embryos' parent on this side is recorded as without the disease on any homolog
    (:func:`_known_clear`): a father under X-linked recessive also as unaffected. Of two people the
    embryos name there, each."""
    return _known_clear(
        _embryos_parent(members, origin),
        unaffected_is_clear=mode == "x_linked_recessive" and origin == "paternal",
    )


def _shown_by_person(
    member: Member, members: Sequence[Member], segments: SegmentMap, region: Region, origin: Origin
) -> set[Signature]:
    """The homologs any sample of the member's person carries."""
    return set().union(*(carried_signatures(one, segments, region, origin) for one in _samples_of(member, members)))


def _carries_both_sides(member: Member, segments: SegmentMap, region: Region) -> bool:
    return all(carried_signatures(member, segments, region, origin) for origin in SIDES)


def reference_members(
    members: Sequence[Member], mode: Mode, origin: Origin, segments: SegmentMap, region: Region
) -> list[Member]:
    """The members whose blocks tell the disease haplotype on this side from the parent's other
    homolog under the model (``infer_disease_haplotypes``; the rules are the module's). None where
    each of the parent's homologs carries the disease: there is nothing to tell apart."""
    if mode in DOMINANT_MODES:
        contributing = _dominant_contributing(members, segments, region)
        return [member for member in members if member in contributing or _is_unaffected_non_carrier(member)]
    if mode not in _RECESSIVE_KINDS or _every_homolog_diseased(members, mode, origin):
        return []
    if mode == "recessive":
        return [member for member in members if is_affected_member(member)]
    males = _affected_of_sex(members, "male")
    if on_side := [male for male in males if carried_signatures(male, segments, region, origin)]:
        return on_side
    if (males or _every_homolog_diseased(members, mode, "paternal")) and (
        origin == "paternal" or _recorded_clear(members, "x_linked_recessive", origin)
    ):
        return []
    return _affected_of_sex(members, "female")


def _dominant(
    mode: Mode, members: Sequence[Member], segments: SegmentMap, region: Region
) -> tuple[list[DiseaseSignature], tuple[Origin, ...]]:
    """The disease haplotype under a dominant model (none: not resolved), and the undecided sides: one the
    disease may have come from instead, unseen, so that none is resolved; else that of the parent it is
    not read on, where the pedigree relates the two."""
    contributing = _dominant_contributing(members, segments, region)
    if len({_person(member) for member in contributing}) < 2:
        return [], ()
    shared = _unique(
        _remove_known_non_carriers(
            _intersect_candidates(contributing, segments, region), members, segments, region
        )
    )
    not_clear = [side for side in SIDES if not _recorded_clear(members, mode, side)]
    unseen = [
        side for side in not_clear if _may_share_an_unseen_homolog(contributing, side, members, segments, region)
    ]
    if shared is None or unseen:
        return [], tuple(unseen)
    related = _parents_related(members, segments, region)
    return (
        [DiseaseSignature(shared.origin, shared.value, "x-linked" if mode == "x_linked_dominant" else "dominant")],
        tuple(side for side in not_clear if related and side != shared.origin),
    )


def _may_share_an_unseen_homolog(
    contributing: Sequence[Member], side: Origin, members: Sequence[Member], segments: SegmentMap, region: Region
) -> bool:
    """Whether the members who carry the disease may all have it from the embryos' parent on this side, on
    a homolog one of them is not seen to carry: a parent of that member's may be this one or of this one's
    family, though the pedigree does not record it (``haplotype_pedigree.open_sides``), and its grey lane
    then holds a homolog of theirs. The others must share one that no member recorded as not a carrier
    has."""
    seen = [
        carried_signatures(member, segments, region, side)
        for member in contributing
        if side not in member["open_sides"] or not has_lane_of("untransmitted", member, segments, region)
    ]
    if len(seen) == len(contributing):
        return False
    return not seen or bool(_remove_known_non_carriers(set.intersection(*seen), members, segments, region))


def _is_child_of(member: Member, parents: Sequence[Member]) -> bool:
    """By the recorded parent-child links, whichever samples of the two they name."""
    return any(parent["sample_id"] in member["parents"] for parent in parents)


def _shows_another_x(member: Member, members: Sequence[Member], segments: SegmentMap, region: Region) -> bool:
    """Whether the blocks tell that the member has not the X of the embryos' father: his is read there,
    and no lane of the member's, in any sample at any position of the region, may be it."""
    if "paternal" in member["open_sides"] or not any(
        carried_signatures(one, segments, region, "paternal") for one in members
    ):
        return False
    blocks = [block for one in _samples_of(member, members) for block in blocks_in_region(one, segments, region)]
    return all(
        lane_lineage(segment, lane) in ("maternal", "untransmitted") for segment, lanes in blocks for lane in lanes
    ) and covers_region(((int(segment["start"]), int(segment["end"])) for segment, _ in blocks), region)


def _may_have_his_x(
    member: Member, members: Sequence[Member], segments: SegmentMap, region: Region, *, her_other_x: bool
) -> bool:
    """X-linked recessive: whether a member with the disease may have it on the X of the embryos' father,
    of whom no status is recorded. Of the members who are not of the mother's family: an affected female;
    and a man or a carrier whose blocks do not show another X, but not a daughter of hers, who has it from
    her unless she shows the mother's other X than the disease haplotype (``her_other_x``), nor, where a man
    has one X, a son of hers or of his, or his father: theirs is never his."""
    if member["mothers_family"] or not _has_the_disease(member):
        return False
    sex = normalize_sex(member.get("sex"))
    if sex == "female" and is_affected_member(member):
        return True
    mothers, fathers = _embryos_parent(members, "maternal"), _embryos_parent(members, "paternal")
    if sex == "male":
        without = _men_have_one_x(segments, region) and (
            _is_child_of(member, [*mothers, *fathers]) or any(_is_child_of(father, [member]) for father in fathers)
        )
    else:
        without = _is_child_of(member, mothers) and not her_other_x
    return not without and not _shows_another_x(member, members, segments, region)


def _may_have_a_risk_x(members: Sequence[Member], segments: SegmentMap, region: Region) -> bool:
    """X-linked recessive: whether the X of the embryos' father, on which no disease haplotype was read, may
    be one: a member with the disease may have it, or the pedigree relates him to the mother, who may have
    it on the same X. Of a father recorded as without the disease, only where the disease haplotype is read
    from an affected female who is not of the mother's family: an embryo with the same two X's as she has is
    at risk whatever his status."""
    if _recorded_clear(members, "x_linked_recessive", "paternal"):
        readers = reference_members(members, "x_linked_recessive", "paternal", segments, region)
        return any(not reader["mothers_family"] for reader in readers)
    hers = _shared_homolog(members, "x_linked_recessive", "maternal", segments, region)

    def shows_her_other_x(member: Member) -> bool:
        return hers is not None and bool(_shown_by_person(member, members, segments, region, "maternal") - {hers})

    return _parents_related(members, segments, region) or any(
        _may_have_his_x(member, members, segments, region, her_other_x=shows_her_other_x(member)) for member in members
    )


def _mother_is_unaffected(members: Sequence[Member]) -> bool:
    return any(mother.get("clinical_status") == "unaffected" for mother in _embryos_parent(members, "maternal"))


def _parents_of(people: Sequence[Member], members: Sequence[Member]) -> list[Member]:
    """The recorded parents of any of ``people``, whichever samples of them the links name."""
    return [one for one in members if any(one["sample_id"] in person["parents"] for person in people)]


def _may_be_the_couples(daughter: Member, members: Sequence[Member]) -> bool:
    """Whether a daughter of the embryos' father may have an X of their mother's: the record names no other
    mother of hers."""
    parents = {parent["sample_id"] for parent in members if parent["parent_side"]}
    return _is_child_of(daughter, _embryos_parent(members, "paternal")) and parents.issuperset(
        daughter["parents"]
    )


def _may_be_her_child(member: Member, members: Sequence[Member]) -> bool:
    return _is_child_of(member, _embryos_parent(members, "maternal")) or _may_be_the_couples(member, members)


def _may_be_ill_on_her_other_x(
    member: Member, members: Sequence[Member], segments: SegmentMap, region: Region, *, shown: bool
) -> bool:
    """X-linked recessive: whether the record leaves a child with the disease whom the embryos' mother has, or
    may have (:func:`_may_be_her_child`), her other X than the disease haplotype to have it on, where the
    child shows that X (``shown``) or neither of hers.

    * A son does, a carrier here, of whom it is seen: a man has no X of his father's. So may a child whose sex
      is not recorded.
    * A daughter may while the mother is not recorded as unaffected, unless the daughter's other parent has
      the disease too.
    * With an unaffected mother, who would be ill with it on both her X's, she may only where she shows it
      and that parent is recorded as without the disease, or the embryos' father where none is recorded."""
    if _may_have_one_x(member, segments, region):
        return True
    others = [one for one in _parents_of([member], members) if one["parent_side"] != "maternal"]
    if any(_has_the_disease(other) for other in others):
        return False
    if not _mother_is_unaffected(members):
        return True
    return shown and (
        _known_clear(others, unaffected_is_clear=True)
        if others
        else _recorded_clear(members, "x_linked_recessive", "paternal")
    )


def _is_her_parent_or_sibling(member: Member, members: Sequence[Member]) -> bool:
    hers = _parents_of(_embryos_parent(members, "maternal"), members)
    return member in hers or _is_child_of(member, hers)


def _has_only_her_other_x(
    homolog: Signature, member: Member, members: Sequence[Member], segments: SegmentMap, region: Region
) -> bool:
    """X-linked recessive: whether a relative of the embryos' mother's has the X of hers that is not the
    disease haplotype (``homolog``), and has not that one in each block of a sample. It is seen in the
    blocks of a sample where each lane is told: one nothing tells of may hold the disease haplotype, but
    where the X seen may be a man's only one, read as two copies (:func:`_may_have_one_x`). A sister of hers
    may have it from their father (:func:`_has_their_fathers_x`)."""
    samples = _samples_of(member, members)
    if any(_has_it_in_each_block(homolog, sample, segments, region) for sample in samples):
        return False
    from_their_father = _has_their_fathers_x(homolog, member, members, segments, region)
    if from_their_father is not None:
        return from_their_father
    return any(
        carried_signatures(sample, segments, region, "maternal") - {homolog}
        and (_tells_each_lane(sample, segments, region) or _may_have_one_x(member, segments, region))
        for sample in samples
    )


def _has_their_fathers_x(
    homolog: Signature, sister: Member, members: Sequence[Member], segments: SegmentMap, region: Region
) -> bool | None:
    """X-linked recessive: whether a sister of the embryos' mother's has the one X of their father's, which
    sisters have in common, as the mother's other X than the disease haplotype (``homolog``), and not that
    haplotype. Where the mother's own mother has the disease haplotype, the mother's other X is her father's,
    seen in the sister or not. The sister has not got that haplotype where a lane of hers is told to hold
    neither X of the mother's, or where another woman is her mother. No, where their father is recorded as
    without the disease. None where this tells nothing: of a man, of one with no parent in common with the
    mother or with another father, where the mother's other X is not her father's, as he shows the disease
    haplotype himself or her mother that X alone, and where her mother does not show that haplotype. Where the
    father of one of the two is not recorded, he may be the other's. A sister whose sex nothing tells may be a
    brother, whom no status of their father's clears."""
    hers, own = _parents_of(_embryos_parent(members, "maternal"), members), _parents_of([sister], members)
    her_fathers, own_fathers = ([one for one in parents if _told_sex(one) == "male"] for parents in (hers, own))

    def shown(parent: Member) -> set[Signature]:
        return _shown_by_person(parent, members, segments, region, "maternal")

    not_his = any(homolog in shown(father) for father in [*her_fathers, *own_fathers]) or any(
        shown(mother) and homolog not in shown(mother) for mother in hers if _told_sex(mother) == "female"
    )
    if (
        _told_sex(sister) == "male"
        or not _men_have_one_x(segments, region)
        or not any(one in hers for one in own)
        or (her_fathers and own_fathers and not any(one in her_fathers for one in own_fathers))
        or not_his
    ):
        return None
    shows_it = any(homolog in shown(one) for one in hers)
    if _known_clear(her_fathers, unaffected_is_clear=True) or (
        shows_it and _known_clear(own_fathers, unaffected_is_clear=True)
    ):
        return False if _told_sex(sister) == "female" else None
    if not shows_it:
        return None
    another_mother = any(_told_sex(one) == "female" and one not in hers for one in own)
    has_neither = any(has_lane_of("untransmitted", one, segments, region) for one in _samples_of(sister, members))
    return another_mother or has_neither or None


def _may_have_it_on_her_other_x(
    homolog: Signature, member: Member, members: Sequence[Member], segments: SegmentMap, region: Region
) -> bool:
    """X-linked recessive: whether a member may have the disease on the X of the embryos' mother that is not the
    disease haplotype (``homolog``). By the owner's decisions of 2026-12-23 that may be an affected daughter of
    hers, or of the father's who may be hers; a carrier daughter of the couple who shows it; and the mother's
    own mother or sister, affected or a carrier, who has it alone, unless the mother is recorded as unaffected
    or, for a sister, their father as without the disease (:func:`_has_their_fathers_x`). Read alike: any other
    carrier among her children who shows it, and every other relative who has it alone. One who is not of her
    family alone, as where the pedigree joins the two, counts where she shows it at all beside a father recorded
    as without the disease, and the mother's being unaffected then settles it for her own mother and sisters
    alone. It does not for a carrier who has, or may have, that X as his only one (:func:`_may_have_one_x`). Not
    the embryos' parents, whose own statuses are read apart, nor the affected males, whose X's are compared
    (:func:`reference_members`)."""
    affected = is_affected_member(member)
    if member["parent_side"] or not _has_the_disease(member):
        return False
    if affected and normalize_sex(member.get("sex")) == "male":
        return False
    shown = _shown_by_person(member, members, segments, region, "maternal")
    shows_it = bool(shown - {homolog})
    if _may_be_her_child(member, members):
        return (shows_it if shown else affected) and _may_be_ill_on_her_other_x(
            member, members, segments, region, shown=bool(shown)
        )
    settled = _mother_is_unaffected(members) and not _may_have_one_x(member, segments, region)
    if _recorded_clear(members, "x_linked_recessive", "paternal") and not member["mothers_family"] and shows_it:
        their_father_is_clear = _has_their_fathers_x(homolog, member, members, segments, region) is False
        return not (their_father_is_clear or (settled and _is_her_parent_or_sibling(member, members)))
    return not settled and _has_only_her_other_x(homolog, member, members, segments, region)


def _non_carriers_with_her_other_x(
    homolog: Signature, members: Sequence[Member], segments: SegmentMap, region: Region
) -> list[Member]:
    """X-linked recessive: the relatives recorded as not a carrier who have the X of the embryos' mother's
    that is not the disease haplotype (``homolog``): it is free of the disease (the owner's decision of
    2026-12-23). CoGA asks to see it over the whole region, and the disease haplotype in no sample of the
    person's. No embryo: its status is what the calls are to tell."""

    def read_over_the_region(member: Member) -> bool:
        hers = (one for one in homologs_in_region(member, segments, region) if one.signature.origin == "maternal")
        return covers_region(((one.start, one.end) for one in hers), region)

    return [
        member
        for member in members
        if _is_unaffected_non_carrier(member)
        and member["parent_side"] is None
        and member_role(member) != "embryo"
        and homolog not in _shown_by_person(member, members, segments, region, "maternal")
        and read_over_the_region(member)
    ]


def _her_other_x_in_doubt(
    homolog: Signature | None, members: Sequence[Member], segments: SegmentMap, region: Region
) -> bool:
    """X-linked recessive: whether the X of the embryos' mother that is not the disease haplotype
    (``homolog``; None: none was read) may carry the disease too, as the affected members, the carriers and
    she herself are recorded."""
    if any(is_affected_member(mother) for mother in _embryos_parent(members, "maternal")):
        return True
    readers = reference_members(members, "x_linked_recessive", "maternal", segments, region)
    if homolog is None and any(carried_signatures(reader, segments, region, "maternal") for reader in readers):
        return True  # They share no one homolog of hers.
    if _recorded_clear(members, "x_linked_recessive", "maternal"):
        # But for what that record leaves of an affected daughter of the father's whose X from her mother was
        # not seen.
        return any(
            _may_be_the_couples(reader, members)
            and not _shown_by_person(reader, members, segments, region, "maternal")
            for reader in readers
        )
    if homolog is None:
        return True
    # An affected male shows which of hers carries the disease, or a daughter of the couple who cannot have
    # it from the father, whose X is recorded as free of it.
    father_clear = _recorded_clear(members, "x_linked_recessive", "paternal")
    told = any(
        normalize_sex(reader.get("sex")) == "male"
        or (father_clear and _carries_both_sides(reader, segments, region))
        for reader in readers
    )
    return not told or any(
        _may_have_it_on_her_other_x(homolog, member, members, segments, region) for member in members
    )


def _shared_homolog(
    members: Sequence[Member], mode: Mode, origin: Origin, segments: SegmentMap, region: Region
) -> Signature | None:
    """The one homolog on a side that the members read there share (:func:`reference_members`), or none."""
    return _unique(
        _intersect_candidates(reference_members(members, mode, origin, segments, region), segments, region, origin)
    )


def _recessive_side(
    mode: Mode, members: Sequence[Member], segments: SegmentMap, region: Region, origin: Origin
) -> tuple[set[Signature], bool]:
    """The disease haplotypes on one parent's side under a recessive model (empty: none resolved),
    and whether the side is undecided (``DiseaseModel.undecided_sides``)."""
    if _every_homolog_diseased(members, mode, origin):
        # Read wherever a member shows one: a father may have no block of his own on chrX, where
        # each of his daughters has his X.
        shown = set().union(*(carried_signatures(member, segments, region, origin) for member in members))
        # He has one X; two (a PAR) name neither.
        homologs = shown if mode == "recessive" or len(shown) == 1 else set()
        return homologs, not homologs
    homolog = _shared_homolog(members, mode, origin, segments, region)
    if mode == "recessive":
        undecided = homolog is None
    elif origin == "paternal":  # He has one X: with the disease haplotype read on it there is no other.
        undecided = homolog is None and _may_have_a_risk_x(members, segments, region)
    else:
        undecided = _her_other_x_in_doubt(homolog, members, segments, region) and not (
            homolog and _non_carriers_with_her_other_x(homolog, members, segments, region)
        )
    return {homolog} if homolog else set(), undecided


def _tells_no_x(affected: Member, segments: SegmentMap, region: Region) -> bool:
    """X-linked recessive: whether an affected member leaves neither parent's side told: a male with a
    homolog of each (a PAR), who may have the disease on either, or a relative whose sex is not
    recorded, who is read otherwise as a male than as a female."""
    sex = normalize_sex(affected.get("sex"))
    if sex == "male":
        return _carries_both_sides(affected, segments, region)
    return sex == "unknown" and affected["parent_side"] is None


def _recessive(
    mode: Mode, members: Sequence[Member], segments: SegmentMap, region: Region
) -> tuple[list[DiseaseSignature], tuple[Origin, ...]]:
    """The disease haplotypes under a recessive model, each parent's side read apart, and the
    undecided sides."""
    if mode == "x_linked_recessive" and any(
        _tells_no_x(member, segments, region) for member in members if is_affected_member(member)
    ):
        return [], SIDES
    signatures: list[DiseaseSignature] = []
    undecided: list[Origin] = []
    for origin, kind in _RECESSIVE_KINDS[mode].items():
        homologs, side_undecided = _recessive_side(mode, members, segments, region, origin)
        signatures.extend(
            DiseaseSignature(origin, value, kind) for value in sorted(homolog.value for homolog in homologs)
        )
        if side_undecided:
            undecided.append(origin)
    return signatures, tuple(undecided)


def infer_disease_haplotypes(
    *,
    samples: Iterable[Mapping[str, Any]],
    members: Sequence[Member],
    inheritance_model: Any,
    region: Region,
) -> DiseaseModel:
    """The disease haplotype(s) at the region under the model (as resolved by the caller), from the
    members as the rules read them (``rule_members``)."""
    mode = normalize_inheritance(inheritance_model)
    segments = segment_map(samples)
    signatures: list[DiseaseSignature] = []
    undecided: tuple[Origin, ...] = ()
    if mode in DOMINANT_MODES:
        signatures, undecided = _dominant(mode, members, segments, region)
    elif mode in _RECESSIVE_KINDS:
        signatures, undecided = _recessive(mode, members, segments, region)
    donor_side = next((member["parent_side"] for member in members if member.get("donor")), None)
    return DiseaseModel(mode, tuple(signatures), bool(signatures), undecided, donor_side)


def infer_from_checked(
    *,
    samples: Sequence[Mapping[str, Any]],
    members: Sequence[Member],
    inheritance_model: Any,
    region: Region,
    failing: Collection[tuple[str, Origin]],
) -> tuple[DiseaseModel, list[Mapping[str, Any]], set[tuple[str, Origin]]]:
    """The disease haplotype(s) as the members whose blocks can be relied on tell them
    (:func:`infer_disease_haplotypes`), the ``samples`` read for it, and the members it rests on, each with a side
    (:func:`sides_read`). Those of them in ``failing``, whose markers do not bear out their block
    (``pgt_relative_markers``), are not used: none of their blocks is read.

    What they were read as may be wrong either way, so a failure only takes away: a disease haplotype stands where
    the others tell the same one without them, and a side is undecided where it is with them or without them.
    X-linked recessive it is too where they do not tell which X a member with the disease has, or whose X is whose,
    unless a relative who is not a carrier has the mother's other X."""

    def infer(read: Iterable[Mapping[str, Any]]) -> DiseaseModel:
        return infer_disease_haplotypes(
            samples=read, members=members, inheritance_model=inheritance_model, region=region
        )

    read = list(samples)
    rests_on: set[tuple[str, Origin]] = set()
    with_all = model = infer(read)
    while more := {
        (sample, side) for sample, sides in sides_read(model, members, segment_map(read), region).items() for side in sides
    } - rests_on:
        rests_on |= more
        if not more.intersection(failing):
            continue
        unused = rests_on.intersection(failing)
        left_out = {sample for sample, _ in unused}
        read = [sample for sample in samples if str(sample["sample"]) not in left_out]
        without = infer(read)
        signatures = tuple(one for one in without.signatures if one in with_all.signatures)
        in_doubt = {side for _, side in unused if model.mode == "x_linked_recessive"}
        hers = _on_her_side(signatures)
        if hers and _non_carriers_with_her_other_x(hers, members, segment_map(read), region):
            in_doubt.discard("maternal")
        model = DiseaseModel(
            model.mode,
            signatures,
            bool(signatures),
            tuple(
                side
                for side in SIDES
                if side in in_doubt or side in with_all.undecided_sides or side in without.undecided_sides
            ),
            model.clear_donor_side,
        )
    return model, read, rests_on


def _on_her_side(signatures: Iterable[DiseaseSignature]) -> Signature | None:
    """X-linked recessive: the disease haplotype among the X's of the embryos' mother."""
    return next((one.signature for one in signatures if one.origin == "maternal"), None)


def _renamed(member: Member, segment: Segment, otherwise: Mapping[str, str | None], region: Region) -> Segment:
    """The block with each X of the embryos' mother's in it named as ``otherwise`` says: None, as neither of hers."""
    lanes: dict[str, str] = {}
    for lane in _LANES:
        homolog = lane_signature(member, segment, lane, region.chr)
        if homolog and homolog.origin == "maternal" and homolog.value in otherwise:
            other = otherwise[homolog.value]
            lanes |= {f"{lane}_lineage": "untransmitted"} if other is None else {lane: other}
    return {**segment, **lanes}


def _read_otherwise(
    people: Sequence[Member], members: Sequence[Member], segments: SegmentMap, region: Region
) -> Iterator[SegmentMap]:
    """The blocks as they would be if those of ``people`` named the X's of the embryos' mother's otherwise: one as
    the other, or as neither of hers."""
    samples = {str(one["sample_id"]): one for person in people for one in _samples_of(person, members)}
    shown = sorted({x.value for one in samples.values() for x in carried_signatures(one, segments, region, "maternal")})
    for named in product(("0", "1", None), repeat=len(shown)):
        otherwise = dict(zip(shown, named))
        yield {
            sample: [_renamed(samples[sample], segment, otherwise, region) for segment in held]
            if sample in samples
            else held
            for sample, held in segments.items()
        }


def _clearing_an_x(
    model: DiseaseModel, members: Sequence[Member], segments: SegmentMap, region: Region
) -> list[Member]:
    """X-linked recessive: the members but for whose X from the embryos' mother a side would be undecided. Where her
    other X than the disease haplotype is in doubt, those recorded as not a carrier who have it. And whoever would
    leave a side open that is told, if the blocks named another X there (:func:`_read_otherwise`): a member with the
    disease who shows the disease haplotype, and so has it not on her other X, or on the father's; and her own
    parents, who tell which X she has from whom and are taken together, as either tells it."""
    homolog = _on_her_side(model.signatures)
    if model.mode != "x_linked_recessive" or homolog is None:
        return []

    def undecided(read: SegmentMap) -> set[Origin]:
        return set(_recessive(model.mode, members, read, region)[1])

    told = undecided(segments)
    others = [member for member in members if member["parent_side"] is None and member_role(member) != "embryo"]
    hers = _parents_of(_embryos_parent(members, "maternal"), others)
    clearing = [
        member
        for people in ([hers] + [[member] for member in others if member not in hers])
        if any(not undecided(read) <= told for read in _read_otherwise(people, members, segments, region))
        for member in people
    ]
    if _her_other_x_in_doubt(homolog, members, segments, region):
        clearing += _non_carriers_with_her_other_x(homolog, members, segments, region)
    return [member for member in clearing if carried_signatures(member, segments, region, "maternal")]


def sides_read(
    model: DiseaseModel, members: Sequence[Member], segments: SegmentMap, region: Region
) -> dict[str, list[Origin]]:
    """By sample, the sides the members the calls rest on are read on for them. Under a recessive model
    each side with a disease haplotype is read apart; X-linked, with the members whose X from the mother
    clears her other one, or the father's (:func:`_clearing_an_x`). Under a dominant model the members'
    homologs of both parents were compared, and a block that names the wrong one on either side may hide the
    disease haplotype: every side a member shows a homolog on (the owner's decision of 2026-12-23)."""
    dominant = model.mode in DOMINANT_MODES
    resolved = {signature.origin for signature in model.signatures}
    clearing = _clearing_an_x(model, members, segments, region)
    read: dict[str, list[Origin]] = {}
    for origin in [side for side in SIDES if side in resolved or (dominant and resolved)]:
        readers = reference_members(members, model.mode, origin, segments, region)
        for member in members:
            if member not in readers and not (origin == "maternal" and member in clearing):
                continue
            if not dominant or carried_signatures(member, segments, region, origin):
                read.setdefault(str(member["sample_id"]), []).append(origin)
    return read
