"""The PGT disease haplotype at the region of interest (REQ-PGT-005): which homologs of the embryos'
parents carry the disease, and on which side the record leaves it open.

Pure rules, no I/O, on the members' haplotype blocks, their recorded statuses and their places in the
pedigree (``haplotype_pedigree.member_places``). ``pgt_embryo_calls`` calls each member against them.
The haplotype tracks read the same rules in the browser (``frontend/src/lib/diseaseHaplotype.ts``), and
both answer the parity cases it names.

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
* X-linked recessive, an affected female may be a carrier of one X with symptoms. Undecided on the
  mother's side, by the owner's decisions of 2026-12-22, are: the side without a disease haplotype,
  until she is recorded as not a carrier; an affected mother's; and that of a mother whose disease
  haplotype is read from the daughter of an affected father. Read alike: the side of every mother not
  recorded as not a carrier whose disease haplotype is read from any affected female, but not where the
  couple's daughter shows it and her father is recorded as without the disease. By the owner's
  decisions of 2026-12-23 also: that of a mother with an affected daughter who shows her other X, or was
  not seen to have either, unless the record explains that daughter (``_may_be_ill_on_her_other_x``);
  and, though the mother is recorded as not a carrier, where only females are affected and one of them,
  a daughter of the father, was not seen to have either, until her own mother is recorded
  (``_may_be_the_couples``);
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
from typing import Any, Iterable, Literal, Mapping, Sequence

from ..schemas.families import ClearDonor
from ..schemas.pgt import PgtDiseaseHaplotypeKind
from .haplotype_pedigree import MemberPlace
from .pgt_haplotype_blocks import (
    SIDES,
    Member,
    Origin,
    Region,
    SegmentMap,
    Signature,
    blocks_in_region,
    carried_signatures,
    covers_region,
    has_lane_of,
    is_affected_member,
    is_carrier_status,
    is_homolog_label,
    is_known_non_carrier,
    lane_lineage,
    lane_signature,
    normalize_sex,
    overlaps,
    segment_map,
)

Mode = Literal["dominant", "recessive", "x_linked_dominant", "x_linked_recessive", "unknown"]

DOMINANT_MODES: tuple[Mode, ...] = ("dominant", "x_linked_dominant")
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
    of the parents' (untransmitted). On one of unknown lineage, or not read ('?'), a member may carry the
    disease haplotype of a dominant disorder: it rules out none of the others' homologs."""
    return all(
        lane_lineage(segment, lane) == "untransmitted"
        or ((homolog := lane_signature(member, segment, lane, region.chr)) and is_homolog_label(homolog.value))
        for segment, lanes in blocks_in_region(member, segments, region)
        for lane in lanes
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


def _may_have_his_x(member: Member, members: Sequence[Member], segments: SegmentMap, region: Region) -> bool:
    """X-linked recessive: whether a member with the disease may have it on the X of the embryos' father,
    of whom no status is recorded. Of the members who are not of the mother's family: an affected female;
    and a man or a carrier whose blocks do not show another X, but not a daughter of hers, whose X from
    her tells, nor, where a man has one X, a son of hers or of his, or his father: theirs is never his."""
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
        without = _is_child_of(member, mothers)
    return not without and not _shows_another_x(member, members, segments, region)


def _may_have_a_risk_x(
    members: Sequence[Member], readers: Sequence[Member], segments: SegmentMap, region: Region
) -> bool:
    """X-linked recessive: whether the X of the embryos' father, which no member tells, may be a disease
    haplotype: a member with the disease may have it, or the pedigree relates him to the mother, who may
    have it on the same X. Of a father recorded as without the disease, only where the disease haplotype
    is read from an affected female who is not of the mother's family (``readers``): an embryo with the
    same two X's as she has is at risk whatever his status."""
    if _recorded_clear(members, "x_linked_recessive", "paternal"):
        return any(not reader["mothers_family"] for reader in readers)
    return _parents_related(members, segments, region) or any(
        _may_have_his_x(member, members, segments, region) for member in members
    )


def _not_explained_by_the_father(female: Member, members: Sequence[Member]) -> bool:
    """X-linked recessive: whether an affected female who may have an X of the embryos' father's cannot have
    the disease on it: he is recorded as without it."""
    return not female["mothers_family"] and _recorded_clear(members, "x_linked_recessive", "paternal")


def _may_be_ill_on_her_other_x(female: Member, members: Sequence[Member], *, shown: bool) -> bool:
    """X-linked recessive: whether an affected female may have the disease on the X of the embryos' mother
    that is not the disease haplotype, where she shows that X (``shown``) or neither of the mother's. A
    daughter of hers may, unless her other parent has the disease too, or the mother is unaffected, who
    would be ill with it on both her X's; but where the daughter shows that X, an unaffected mother settles
    it only while nothing is recorded of that parent's status."""
    mothers = _embryos_parent(members, "maternal")
    if not _is_child_of(female, mothers):
        return shown and _not_explained_by_the_father(female, members)
    others = [one for one in members if _is_child_of(female, [one]) and one not in mothers]
    if any(_has_the_disease(other) for other in others):
        return False
    if not any(mother.get("clinical_status") == "unaffected" for mother in mothers):
        return True
    return shown and (
        _known_clear(others, unaffected_is_clear=True) if others else _not_explained_by_the_father(female, members)
    )


def _doubtful_females(members: Sequence[Member], segments: SegmentMap, region: Region) -> list[Member]:
    """X-linked recessive: the affected females who may be ill on the X of the embryos' mother that is not
    the disease haplotype (:func:`_may_be_ill_on_her_other_x`), but for one who shows only that haplotype
    (:func:`_shows_only`)."""
    return [
        female
        for female in _affected_of_sex(members, "female")
        if _may_be_ill_on_her_other_x(
            female, members, shown=bool(_shown_by_person(female, members, segments, region, "maternal"))
        )
    ]


def _shows_only(
    homologs: set[Signature], female: Member, members: Sequence[Member], segments: SegmentMap, region: Region
) -> bool:
    """Whether the X an affected female has of the embryos' mother is seen to be the disease haplotype
    (``homologs``): she is not ill on the other one."""
    shown = _shown_by_person(female, members, segments, region, "maternal")
    return bool(shown) and shown <= homologs


def _may_be_the_couples(daughter: Member, members: Sequence[Member]) -> bool:
    """Whether a daughter of the embryos' father may have an X of their mother's: the record names no other
    mother of hers."""
    parents = {parent["sample_id"] for parent in members if parent["parent_side"]}
    return _is_child_of(daughter, _embryos_parent(members, "paternal")) and parents.issuperset(
        daughter["parents"]
    )


def _x_undecided(
    members: Sequence[Member],
    segments: SegmentMap,
    region: Region,
    origin: Origin,
    readers: Sequence[Member],
    homologs: set[Signature],
) -> bool:
    """X-linked recessive: whether a side is undecided, but for that of a father with the disease on
    his X, given the members read there (:func:`reference_members`) and the disease haplotype they
    show (empty: none)."""
    if any(is_affected_member(parent) for parent in _embryos_parent(members, origin)):
        return True  # The mother's other X.
    if not homologs and any(carried_signatures(member, segments, region, origin) for member in readers):
        return True  # They share no one homolog.
    if origin == "paternal":  # He has one X: with the disease haplotype read on it there is no other.
        return not homologs and _may_have_a_risk_x(members, readers, segments, region)
    if _recorded_clear(members, "x_linked_recessive", origin):
        # But for what that record leaves of an affected daughter of the father's whose X from her
        # mother was not seen.
        return any(
            _may_be_the_couples(reader, members)
            and not _shown_by_person(reader, members, segments, region, origin)
            for reader in readers
        )
    # Her other X, unless an affected male shows which of hers carries the disease, or a daughter of
    # the couple who cannot have it from the father, and no affected female may have it on the other one.
    told = _affected_of_sex(readers, "male") or any(
        _not_explained_by_the_father(female, members) and _carries_both_sides(female, segments, region)
        for female in _affected_of_sex(members, "female")
    )
    return not told or not all(
        _shows_only(homologs, female, members, segments, region)
        for female in _doubtful_females(members, segments, region)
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
    readers = reference_members(members, mode, origin, segments, region)
    shared = _intersect_candidates(readers, segments, region, origin)
    homologs = shared if len(shared) == 1 else set()
    if mode == "recessive":
        return homologs, not homologs
    return homologs, _x_undecided(members, segments, region, origin, readers, homologs)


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


def _clearing_her_other_x(
    model: DiseaseModel, members: Sequence[Member], segments: SegmentMap, region: Region
) -> list[Member]:
    """X-linked recessive: the affected females but for whose X from the embryos' mother, seen to be the
    disease haplotype, her other one would be undecided."""
    if model.mode != "x_linked_recessive" or _recorded_clear(members, model.mode, "maternal"):
        return []
    homologs = {signature.signature for signature in model.signatures if signature.origin == "maternal"}
    return [
        female
        for female in _doubtful_females(members, segments, region)
        if _shows_only(homologs, female, members, segments, region)
    ]


def sides_read(
    model: DiseaseModel, members: Sequence[Member], segments: SegmentMap, region: Region
) -> dict[str, list[Origin]]:
    """By sample, the sides the members the calls rest on are read on for them. Under a recessive model
    each side with a disease haplotype is read apart; X-linked, with the affected females whose X from the
    mother clears her other one. Under a dominant model the members' homologs of both parents were
    compared, and a block that names the wrong one on either side may hide the disease haplotype: every
    side a member shows a homolog on (the owner's decision of 2026-12-23)."""
    dominant = model.mode in DOMINANT_MODES
    resolved = {signature.origin for signature in model.signatures}
    clearing = _clearing_her_other_x(model, members, segments, region)
    read: dict[str, list[Origin]] = {}
    for origin in [side for side in SIDES if side in resolved or (dominant and resolved)]:
        readers = reference_members(members, model.mode, origin, segments, region)
        for member in members:
            if member not in readers and not (origin == "maternal" and member in clearing):
                continue
            if not dominant or carried_signatures(member, segments, region, origin):
                read.setdefault(str(member["sample_id"]), []).append(origin)
    return read
