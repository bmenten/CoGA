"""The PGT embryo call at the region of interest (REQ-PGT-005; REQ-PGT-011's ROI warning).

Pure rules, no I/O: the disease haplotype the family's affected and carrier members share at
the ROI, each member's call against it, and, for an embryo, what the call rests on. The
family page shows the embryo calls this module makes (``pgt_analysis``, served at
``GET /families/{family_id}/pgt-analysis``), and a sign-out freezes the same into the signed
record (``signed_record_sections``): one implementation, from the stored haplotype blocks.

The haplotype tracks still draw the risk line and a member's risk state in the browser
(``frontend/src/lib/haplotypeRisk.ts``). Both implementations answer the cases of
``frontend/src/lib/__tests__/fixtures/pgtEmbryoCallCases.json`` alike: the parity tests of
each side (``test_pgt_embryo_calls.py``, ``haplotypeRisk.test.ts``) read that file, so a
change to one side that the other does not follow fails.

The rules (the in-app reference ``/docs/reference/haplotype-segregation``):

* the disease haplotype: under a dominant model the one homolog every affected member and
  obligate carrier carries at the ROI (at least two people: two samples of one person, by
  ``person_id``, are one), less any a member recorded as not a carrier carries. Under the
  recessive models each parent's side is read apart. Recessive: the one homolog the affected
  members share there, or with an affected parent each of that parent's homologs, since both
  carry the disease (the owner's decision of 2026-12-22). X-linked recessive: the one X of a
  father recorded as affected or as a carrier; else the homolog the affected males with an X of
  that side share; where no affected male has one, the affected females', but beside an affected
  male or a father recorded as a carrier not on the father's side, nor on the mother's where she
  is recorded as not a carrier. None where an affected male has a homolog of each side (a PAR),
  or an affected relative no recorded sex: no one X tells it. Without a disease haplotype on any
  side every call is uninformative;
* a side may be undecided (``DiseaseModel.undecided_sides``): the recorded statuses do not say
  that a homolog there other than its disease haplotype is free of the disease, so no member is
  called clear on it. Dominant, by the owner's decisions of 2026-12-23, until the embryos' parent on
  that side is recorded as not a carrier: the other side than the disease haplotype's where the
  pedigree relates the two parents (``haplotype_pedigree.shared_ancestry``), and that of a parent
  from whom the members who carry the disease may all have it, on a homolog not seen in one of them
  whose recorded pedigree leaves its other parent open (``haplotype_pedigree.open_sides``); in the
  second case no disease haplotype is told. Recessive: a side without a disease haplotype. X-linked recessive (an
  affected female may be a carrier of one X with symptoms), by the owner's decisions of
  2026-12-22: the mother's side without a disease haplotype, until she is recorded as not a
  carrier; an affected mother's, and that of a mother whose disease haplotype is read from the
  affected daughter of an affected father; and the father's, where a son and a daughter are
  affected and his status is not recorded. Read alike: the mother's side, unless she is recorded
  as not a carrier, where hers is read from any affected female (but not where the couple's
  daughter shows it and her father is recorded as without the disease), or where such a daughter
  shows her other X beside an affected male; and the father's for every affected female who is
  not of the mother's family, for she may have his X, and where the pedigree relates the parents
  through the X (the owner's decision of 2026-12-23). Undecided too: the side of a father recorded
  as affected or as a carrier where his X is not read, a side whose affected members share no one
  homolog, and both sides where an affected member tells of neither (``_tells_no_x``);
* a lane of unknown lineage may hold any homolog of the parents (an aunt read from one
  grandparent has it on the side of the other). Under a dominant model, whose haplotype is on
  one of a member's two homologs, a member with one is not counted; under the recessive models
  each homolog an affected member is seen to carry is a disease haplotype, whatever the other;
* a call that a member carries a disease haplotype needs it seen anywhere at the ROI; a call
  that it does not (*Unaffected*, the clear side of *Carrier*) needs the member's own homolog
  of that parental side seen at every position of the ROI, and no lane of unknown lineage
  there, else the call is uninformative (``roi_not_covered``). A grey lane, a lane without a
  homolog label ('?', '.', '') and a block over only part of the ROI are missing data;
* a male is read on one X only on blocks the backend marks ``hemizygous_in_males`` (chrX
  outside the pseudo-autosomal regions of the family's assembly);
* the embryos' father and mother are the members with a ``parent_side``: the role does not tell
  them, as a grandparent is a father or a mother too;
* X-linked recessive, an indication may state that the egg donor is not a carrier, or that the
  sperm donor is unaffected (``clear_donor``; the owner's decision of 2026-12-22). The donor is then
  the embryos' parent on that side, recorded as not a carrier (``with_clear_donor``), where no parent
  is recorded there. Nothing of the donor's needs to be seen: a donor's son has one X, his
  mother's, and is called by her status once his haplotypes were read at all (``_one_x_side``);
* X-linked recessive, where the embryos have no father recorded every child of their mother counts
  as possibly his: an affected daughter of hers may have his X, and leaves his side undecided until
  he is recorded or the donor stated (the owner's decision of 2026-12-22). Read alike: an affected
  man who may be him (``haplotype_pedigree.possible_fathers``);
* X-linked recessive, an unaffected father's X is not at risk (the owner's confirmed rule of
  2026-10-14), but where only females are affected a daughter's homologs of both sides are
  disease haplotypes, unless her father is recorded as a carrier and her mother as not a
  carrier: an embryo with the same two is at risk. Where the one from her father is not seen, his
  side is undecided, whatever is recorded of the embryos' father;
* X-linked recessive, a member whose sex is not recorded is called as a son and as a daughter,
  and where the two calls differ, as neither: at risk when either is, else uninformative, with
  both calls (``sex_dependent``);
* an embryo's block boundary within ``ROI_RECOMBINATION_FLANK`` of the ROI is a
  recombination near it, and a parent's phase correction whose switch may lie that close
  (``PHASE_SWITCH_UNCERTAINTY`` before it to its children's last switch) is one too.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, Literal, Mapping, Sequence

from ..schemas.families import ClearDonor
from ..schemas.pgt import PgtDiseaseHaplotypeKind
from .clinical_status import is_affected

Lane = Literal["hap1", "hap2"]
Origin = Literal["paternal", "maternal"]
Mode = Literal["dominant", "recessive", "x_linked_dominant", "x_linked_recessive", "unknown"]
RiskState = Literal["affected_or_at_risk", "carrier", "unaffected_non_carrier", "uninformative"]

# A block boundary within the ROI, or within this flank of either edge, is close enough to
# the ROI to undermine the call at the locus.
ROI_RECOMBINATION_FLANK = 250_000
# How far before a phase correction the parent's phase may already have switched. A child's
# switch is read at its first site on the other homolog, so the phase switched before that site:
# after the site before it, or further back where noise delays the reading. How far is not
# measured. It is taken as far as the children's switches at one phase switch may lie apart
# (``haplotype_phase_correction.PHASE_SWITCH_CLUSTER_SPAN``), a cautious bound.
PHASE_SWITCH_UNCERTAINTY = 2_000_000
# The haplotypes are read over the ROI and this much on each side, so that the relatives'
# lineage resolves; the calls are made at the ROI itself.
ROI_WINDOW_FLANK = 1_000_000

Member = Mapping[str, Any]
Segment = Mapping[str, Any]

_SIDES: tuple[Origin, Origin] = ("paternal", "maternal")
_DONOR_SIDES: Mapping[ClearDonor, Origin] = {"egg": "maternal", "sperm": "paternal"}
_DOMINANT_MODES: tuple[Mode, ...] = ("dominant", "x_linked_dominant")
_RECESSIVE_KINDS: Mapping[Mode, Mapping[Origin, PgtDiseaseHaplotypeKind]] = {
    "recessive": {"paternal": "recessive-paternal", "maternal": "recessive-maternal"},
    "x_linked_recessive": {"paternal": "x-linked", "maternal": "x-linked"},
}


@dataclass(frozen=True, slots=True)
class Region:
    chr: str | None
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class Signature:
    """One parental homolog: the side it comes from and its label ('0', '1', ...)."""

    origin: Origin
    value: str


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
    # The side of a donor stated to be without the disease (``with_clear_donor``).
    clear_donor_side: Origin | None = None


@dataclass(frozen=True, slots=True)
class Homolog:
    """A homolog a member carries in one of its blocks over the region, with the block's extent."""

    signature: Signature
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class SexDependentCall:
    if_male: RiskState
    if_female: RiskState


@dataclass(frozen=True, slots=True)
class Assessment:
    state: RiskState
    # Uninformative because the member's own haplotype does not cover the ROI on a side the
    # call needs (missing data), not because no disease haplotype was resolved.
    roi_not_covered: bool = False
    # X-linked recessive, the sex not recorded, and a son's call differs from a daughter's.
    sex_dependent: SexDependentCall | None = None
    # The call, or one of the two of a member whose sex is not recorded, is uninformative because
    # these sides, where it needs the member clear, are undecided (``DiseaseModel.undecided_sides``).
    # Under a dominant model without a disease haplotype: the sides that keep one from being told.
    undecided_sides: tuple[Origin, ...] = ()


@dataclass(frozen=True, slots=True)
class EmbryoCall:
    sample: str
    assessment: Assessment
    # The homologs the embryo carries at the ROI, as the call reads them.
    inherited: tuple[Homolog, ...]
    # Where the embryo's blocks change within ROI_RECOMBINATION_FLANK of the ROI.
    recombinations: tuple[int, ...]
    # The parental sides the call reads (``call_sides``): its phasing QC is checked there.
    sides: tuple[Origin, ...] = ()


# --- Reading members and blocks ---------------------------------------------------


def normalize_chrom(chrom: Any) -> str:
    return re.sub(r"^chr", "", str(chrom or "").strip(), flags=re.IGNORECASE).upper()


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


def is_carrier_status(status: Any) -> bool:
    return status is True or status == "carrier"


def is_affected_member(member: Member) -> bool:
    return is_affected(member.get("clinical_status"))


def _is_known_non_carrier(member: Member) -> bool:
    status = member.get("carrier_status")
    return status == "not_carrier" or status is False


def _role(member: Member) -> str:
    return str(member.get("role") or "").strip().lower()


def normalize_sex(sex: Any) -> Literal["male", "female", "unknown"]:
    normalized = str(sex or "").strip().lower()
    if normalized in ("male", "m", "1"):
        return "male"
    if normalized in ("female", "f", "2"):
        return "female"
    return "unknown"


def _is_x(chrom: Any) -> bool:
    return normalize_chrom(chrom) == "X"


def _male_with_one_x(member: Member, segment: Segment, chrom: Any) -> bool:
    """A male has one X in this block: chrX outside the PARs, as the backend marks it."""
    return (
        normalize_sex(member.get("sex")) == "male"
        and _is_x(chrom or segment.get("chr"))
        and segment.get("hemizygous_in_males") is True
    )


def _lane_value(segment: Segment, lane: Lane) -> str:
    value = segment.get(lane)
    return "" if value is None else str(value)


def _informative_value(value: str) -> bool:
    return value.strip() != "" and value != "."


def _male_x_visible_lane(member: Member, segment: Segment) -> Lane:
    preferred: Lane = "hap1" if _role(member) == "father" else "hap2"
    fallback: Lane = "hap2" if preferred == "hap1" else "hap1"
    return preferred if _informative_value(_lane_value(segment, preferred)) else fallback


def renderable_lanes(member: Member, segment: Segment, chrom: Any) -> list[Lane]:
    if _male_with_one_x(member, segment, chrom):
        return [_male_x_visible_lane(member, segment)]
    return ["hap1", "hap2"]


def _lane_lineage(segment: Segment, lane: Lane) -> str:
    value = segment.get("hap1_lineage" if lane == "hap1" else "hap2_lineage")
    return ("" if value is None else str(value)).strip().lower()


def lane_signature(member: Member, segment: Segment, lane: Lane, chrom: Any) -> Signature | None:
    """The homolog a lane names. A pedigree-aware lineage tag is authoritative; without one
    the member's role says the side."""
    value = _lane_value(segment, lane)
    if not _informative_value(value):
        return None
    lineage = _lane_lineage(segment, lane)
    if lineage == "paternal":
        return Signature("paternal", value)
    if lineage == "maternal":
        return Signature("maternal", value)
    if lineage in ("untransmitted", "unknown"):
        return None
    role = _role(member)
    origin: Origin
    if _male_with_one_x(member, segment, chrom):
        origin = "paternal" if role == "father" else "maternal"
    elif role == "father":
        origin = "paternal"
    elif role == "mother":
        origin = "maternal"
    else:
        origin = "paternal" if lane == "hap1" else "maternal"
    return Signature(origin, value)


def _overlaps(segment: Segment, region: Region) -> bool:
    segment_chrom = normalize_chrom(segment.get("chr"))
    region_chrom = normalize_chrom(region.chr)
    if segment_chrom and region_chrom and segment_chrom != region_chrom:
        return False
    return int(segment["end"]) >= region.start and int(segment["start"]) <= region.end


SegmentMap = dict[str, list[Segment]]


def segment_map(samples: Iterable[Mapping[str, Any]]) -> SegmentMap:
    """Each sample's blocks; a sample listed twice keeps its last entry."""
    return {str(sample.get("sample")): list(sample.get("segments") or []) for sample in samples}


_HOMOLOG_LABEL = re.compile(r"[0-9]+")


def _homolog_label(value: str) -> bool:
    """A lane names one of a parent's homologs only by a homolog label (0, 1, ...): '?' (not
    confirmed yet), '.' (a deleted homolog) and '' name none."""
    return _HOMOLOG_LABEL.fullmatch(value) is not None


def homologs_in_region(member: Member, segments: SegmentMap, region: Region) -> list[Homolog]:
    """The homologs a member carries in its blocks over the region. A grey lane and a lane
    without a homolog label carry none: there the haplotype is missing data."""
    homologs: list[Homolog] = []
    for segment in segments.get(str(member.get("sample_id")), []):
        if not _overlaps(segment, region):
            continue
        chrom = region.chr or segment.get("chr")
        for lane in renderable_lanes(member, segment, chrom):
            signature = lane_signature(member, segment, lane, chrom)
            if signature is None or not _homolog_label(signature.value):
                continue
            homologs.append(Homolog(signature, int(segment["start"]), int(segment["end"])))
    return homologs


def _has_lane_of(
    lineage: Literal["unknown", "untransmitted"], member: Member, segments: SegmentMap, region: Region
) -> bool:
    """Whether a lane of the member's blocks over the region is grey, and why. Of unknown lineage it may
    hold any homolog of the parents, so what the member does not carry there cannot be said (an aunt
    read from one grandparent). An untransmitted lane is told: by the pedigree it holds none of theirs."""
    return any(
        _lane_lineage(segment, lane) == lineage
        for segment in segments.get(str(member.get("sample_id")), [])
        if _overlaps(segment, region)
        for lane in renderable_lanes(member, segment, region.chr or segment.get("chr"))
    )


def _carried(
    member: Member, segments: SegmentMap, region: Region, origin: Origin | None = None
) -> set[Signature]:
    return {
        homolog.signature
        for homolog in homologs_in_region(member, segments, region)
        if origin is None or homolog.signature.origin == origin
    }


def _covers_region_on_side(homologs: Sequence[Homolog], region: Region, origin: Origin) -> bool:
    """Whether a homolog of this side is seen at every position of the region. Extents are
    inclusive; blocks that abut (end + 1 = next start) are contiguous."""
    if not region.end >= region.start:
        return False
    spans = sorted(
        (homolog for homolog in homologs if homolog.signature.origin == origin),
        key=lambda homolog: homolog.start,
    )
    covered_to = region.start - 1
    for span in spans:
        if span.start > covered_to + 1:
            return False
        covered_to = max(covered_to, span.end)
        if covered_to >= region.end:
            return True
    return False


def _male_x_origin(member: Member) -> Origin:
    """A male's one X: his mother's, or for the father himself the family's paternal side."""
    return "paternal" if _role(member) == "father" else "maternal"


# --- The disease haplotype --------------------------------------------------------


def _intersect_candidates(
    members: Sequence[Member], segments: SegmentMap, region: Region, origin: Origin | None = None
) -> set[Signature]:
    """The homologs every member that carries any at the region shares. A member with none
    there (greyed by the lineage, or off the region) is not informative, not a zero."""
    intersection: set[Signature] | None = None
    for member in members:
        carried = _carried(member, segments, region, origin)
        if not carried:
            continue
        intersection = set(carried) if intersection is None else intersection & carried
    return intersection or set()


def _is_unaffected_non_carrier(member: Member) -> bool:
    return not is_affected_member(member) and _is_known_non_carrier(member)


def _remove_known_non_carriers(
    candidates: set[Signature], members: Sequence[Member], segments: SegmentMap, region: Region
) -> set[Signature]:
    non_carriers = [member for member in members if _is_unaffected_non_carrier(member)]
    if not non_carriers:
        return candidates
    return {
        candidate
        for candidate in candidates
        if not any(candidate in _carried(member, segments, region) for member in non_carriers)
    }


def _unique(candidates: set[Signature]) -> Signature | None:
    return next(iter(candidates)) if len(candidates) == 1 else None


def _dominant_informative(members: Sequence[Member]) -> list[Member]:
    """The affected members and obligate carriers, by the status of any sample of the person: under a
    dominant model each carries the disease haplotype."""
    people = {
        _person(member)
        for member in members
        if is_affected_member(member)
        or (is_carrier_status(member.get("carrier_status")) and member.get("carrier_type") == "obligate")
    }
    return [member for member in members if _person(member) in people]


def _affected_of_sex(members: Sequence[Member], sex: Literal["male", "female"]) -> list[Member]:
    return [member for member in members if is_affected_member(member) and normalize_sex(member.get("sex")) == sex]


def _person(member: Member) -> str:
    """The person a sample is of: two samples of one person count once."""
    return str(member.get("person_id") or member.get("sample_id"))


def _embryos_parent(members: Sequence[Member], origin: Origin) -> list[Member]:
    """The embryos' parent on this side: one member, each sample of a parent sampled twice, or each of
    two people the embryos name there."""
    return [member for member in members if member.get("parent_side") == origin]


def with_clear_donor(members: Sequence[Member], clear_donor: ClearDonor | None) -> list[Member]:
    """The members the rules read: with them, as the embryos' parent on that side, the donor the
    indication states to be without the disease (an egg donor who is not a carrier, a sperm donor who
    is unaffected). A donor has no sample and no block. None where a parent is recorded there: the
    embryos are theirs, and an embryo recorded otherwise is no child of the couple."""
    if clear_donor is None or _embryos_parent(members, _DONOR_SIDES[clear_donor]):
        return list(members)
    donor = {
        "sample_id": "", "parent_side": _DONOR_SIDES[clear_donor], "carrier_status": "not_carrier", "donor": True
    }
    return [*members, donor]


def _has_the_disease(member: Member) -> bool:
    """On a homolog at least: an affected member's or a carrier's."""
    return is_affected_member(member) or is_carrier_status(member.get("carrier_status"))


def _parents_related(members: Sequence[Member], segments: SegmentMap, region: Region) -> bool:
    """Whether the pedigree relates the embryos' parents, through whom a homolog of the region may have
    come down to both (``haplotype_pedigree.shared_ancestry``): where a man has one X, not from his
    father. In a pseudo-autosomal region he has a homolog of his father's too."""
    overlapping = [segment for held in segments.values() for segment in held if _overlaps(segment, region)]
    one_x = all(segment.get("hemizygous_in_males") is True for segment in overlapping)
    return any(member.get("parents_related") in (("any",) if one_x else ("any", "autosomes")) for member in members)


def _every_homolog_diseased(members: Sequence[Member], mode: Mode, origin: Origin) -> bool:
    """Whether each homolog the embryos' parent has on this side carries the disease: both of an
    affected parent's under a recessive model; under X-linked recessive the one X of a father
    recorded as affected or as a carrier. An affected mother may be a carrier with symptoms."""
    parents = _embryos_parent(members, origin)
    if mode == "recessive":
        return any(is_affected_member(parent) for parent in parents)
    return origin == "paternal" and any(_has_the_disease(parent) for parent in parents)


def _recorded_clear(members: Sequence[Member], mode: Mode, origin: Origin) -> bool:
    """Whether the embryos' parent on this side is recorded as without the disease on any homolog: on one
    sample as not a carrier, or a father under X-linked recessive as unaffected, and on none as affected
    or as a carrier. Of two people the embryos name there, each."""
    parents = _embryos_parent(members, origin)
    if any(_has_the_disease(parent) for parent in parents):
        return False
    unaffected_is_clear = mode == "x_linked_recessive" and origin == "paternal"
    clear = {
        _person(parent)
        for parent in parents
        if _is_known_non_carrier(parent)
        or (unaffected_is_clear and parent.get("clinical_status") == "unaffected")
    }
    return bool(clear) and all(_person(parent) in clear for parent in parents)


def _carries_both_sides(member: Member, segments: SegmentMap, region: Region) -> bool:
    return all(_carried(member, segments, region, origin) for origin in _SIDES)


def reference_members(
    members: Sequence[Member], mode: Mode, origin: Origin, segments: SegmentMap, region: Region
) -> list[Member]:
    """The members whose blocks tell the disease haplotype on this side from the parent's other
    homolog under the model (``infer_disease_haplotypes``; the rules are the module's). None where
    each of the parent's homologs carries the disease: there is nothing to tell apart."""
    if mode in _DOMINANT_MODES:
        informative = _dominant_informative(members)
        return [member for member in members if member in informative or _is_unaffected_non_carrier(member)]
    if mode not in _RECESSIVE_KINDS or _every_homolog_diseased(members, mode, origin):
        return []
    if mode == "recessive":
        return [member for member in members if is_affected_member(member)]
    males = _affected_of_sex(members, "male")
    if on_side := [male for male in males if _carried(male, segments, region, origin)]:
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
    # The haplotype is on one of a member's two homologs: a member with a lane nothing tells of
    # may carry it there, and rules out none of the others' homologs.
    contributing = [
        member
        for member in _dominant_informative(members)
        if _carried(member, segments, region)
        and not _has_lane_of("unknown", member, segments, region)
    ]
    if len({_person(member) for member in contributing}) < 2:
        return [], ()
    shared = _unique(
        _remove_known_non_carriers(
            _intersect_candidates(contributing, segments, region), members, segments, region
        )
    )
    not_clear = [side for side in _SIDES if not _recorded_clear(members, mode, side)]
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
        _carried(member, segments, region, side)
        for member in contributing
        if side not in member.get("open_sides", ()) or not _has_lane_of("untransmitted", member, segments, region)
    ]
    if len(seen) == len(contributing):
        return False
    return not seen or bool(_remove_known_non_carriers(set.intersection(*seen), members, segments, region))


def _may_have_a_risk_x(
    members: Sequence[Member], readers: Sequence[Member], segments: SegmentMap, region: Region
) -> bool:
    """X-linked recessive: whether the X of the embryos' father, which no member tells, may be a disease
    haplotype. An affected female who is not of the mother's family may have it, and a man with the
    disease on his may be him (``possible_fathers``); a father the pedigree relates to the mother may
    have the X she has it on. Of one recorded as without the disease, only where the disease haplotype is
    read from an affected female (``readers``): an embryo with the same two X's as she has is at risk
    whatever his status."""
    suspects = readers
    if not _recorded_clear(members, "x_linked_recessive", "paternal"):
        if _parents_related(members, segments, region):
            return True
        men = [man for man in members if man.get("may_be_father") and _has_the_disease(man)]
        suspects = [*_affected_of_sex(members, "female"), *men]
    return any(not suspect.get("mothers_family") for suspect in suspects)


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
    if not homologs and any(_carried(member, segments, region, origin) for member in readers):
        return True  # They share no one homolog.
    if origin == "paternal":  # He has one X: with the disease haplotype read on it there is no other.
        return not homologs and _may_have_a_risk_x(members, readers, segments, region)
    if _recorded_clear(members, "x_linked_recessive", origin):
        return False
    # Her other X, unless an affected male shows which of hers carries the disease, or a daughter of
    # the couple who cannot have it from the father, and no such daughter shows the other one, nor any
    # child of hers who may be his. An affected female of her family may have it on the X she does not
    # share with her.
    daughters = [
        female
        for female in (_affected_of_sex(members, "female") if _recorded_clear(members, "x_linked_recessive", "paternal") else [])
        if not female.get("mothers_family")
    ]
    told = _affected_of_sex(readers, "male") or any(
        _carries_both_sides(daughter, segments, region) for daughter in daughters
    )
    return not told or any(_carried(daughter, segments, region, origin) - homologs for daughter in daughters)


def _recessive_side(
    mode: Mode, members: Sequence[Member], segments: SegmentMap, region: Region, origin: Origin
) -> tuple[set[Signature], bool]:
    """The disease haplotypes on one parent's side under a recessive model (empty: none resolved),
    and whether the side is undecided (``DiseaseModel.undecided_sides``)."""
    if _every_homolog_diseased(members, mode, origin):
        # Read wherever a member shows one: a father may have no block of his own on chrX, where
        # each of his daughters has his X.
        shown = set().union(*(_carried(member, segments, region, origin) for member in members))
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
    return sex == "unknown" and affected.get("parent_side") is None


def _recessive(
    mode: Mode, members: Sequence[Member], segments: SegmentMap, region: Region
) -> tuple[list[DiseaseSignature], tuple[Origin, ...]]:
    """The disease haplotypes under a recessive model, each parent's side read apart, and the
    undecided sides."""
    if mode == "x_linked_recessive" and any(
        _tells_no_x(member, segments, region) for member in members if is_affected_member(member)
    ):
        return [], _SIDES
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
    members and a donor stated to be without the disease (``with_clear_donor``)."""
    mode = normalize_inheritance(inheritance_model)
    segments = segment_map(samples)
    signatures: list[DiseaseSignature] = []
    undecided: tuple[Origin, ...] = ()
    if mode in _DOMINANT_MODES:
        signatures, undecided = _dominant(mode, members, segments, region)
    elif mode in _RECESSIVE_KINDS:
        signatures, undecided = _recessive(mode, members, segments, region)
    donor_side = next((member["parent_side"] for member in members if member.get("donor")), None)
    return DiseaseModel(mode, tuple(signatures), bool(signatures), undecided, donor_side)


# --- A member's call --------------------------------------------------------------


def _one_x_side(model: DiseaseModel, member: Member, segments: SegmentMap, region: Region) -> list[Origin] | None:
    """The side a male with one X at the region is read on: his mother's, or none for an embryo whose
    mother is a donor stated not to be a carrier. None for a member with two: only a male whose blocks
    over the region are all one-copy has one, or, where he has none there, whose family's are."""
    own = segments.get(str(member.get("sample_id")), [])
    everyones = [segment for blocks in segments.values() for segment in blocks]
    over = [segment for segment in own if _overlaps(segment, region)] or [
        segment for segment in everyones if _overlaps(segment, region)
    ]
    if not over or not all(_male_with_one_x(member, segment, region.chr) for segment in over):
        return None
    origin = _male_x_origin(member)
    return [] if is_embryo(member) and origin == model.clear_donor_side else [origin]


def call_sides(
    *,
    model: DiseaseModel,
    samples: Iterable[Mapping[str, Any]],
    member: Member,
    region: Region,
) -> tuple[Origin, ...]:
    """The parental sides the member's call reads at the region, paternal first: the sides a
    disease haplotype was resolved on (both in a recessive family), and for a male read on
    his one X (chrX outside the PARs) his mother's, or none where she is a donor stated not to be
    a carrier. Under X-linked recessive, a member whose sex is not recorded is called as a son and
    as a daughter, and reads the sides of both calls. No side without a resolved disease haplotype:
    no call is made."""
    if not model.informative:
        return ()
    sample_list = list(samples)
    if model.mode == "x_linked_recessive" and normalize_sex(member.get("sex")) == "unknown":
        read = {
            side
            for sex in ("male", "female")
            for side in call_sides(model=model, samples=sample_list, member={**member, "sex": sex}, region=region)
        }
    else:
        one_x = _one_x_side(model, member, segment_map(sample_list), region)
        read = {signature.origin for signature in model.signatures} if one_x is None else set(one_x)
    return tuple(side for side in _SIDES if side in read)


def assess_member(
    *,
    model: DiseaseModel,
    samples: Iterable[Mapping[str, Any]],
    member: Member,
    region: Region,
) -> Assessment:
    """The member's call at the region, and why an uninformative call is so.

    A positive call needs the risk haplotype seen anywhere in the region. A negative call
    (Unaffected, the clear side of Carrier) needs the member's own homolog of that side seen
    at every position of it, on a side that is not undecided. The one X of an egg donor's son,
    where she is stated not to be a carrier, needs nothing seen: no block names it, and his blocks
    elsewhere (``has_blocks``) tell that he was read.
    """
    sample_list = list(samples)
    dominant = model.mode in _DOMINANT_MODES
    if not model.informative or model.mode == "unknown":
        return Assessment("uninformative", undecided_sides=model.undecided_sides if dominant else ())
    if model.mode == "x_linked_recessive" and normalize_sex(member.get("sex")) == "unknown":
        if_male = assess_member(model=model, samples=sample_list, region=region, member={**member, "sex": "male"})
        if_female = assess_member(
            model=model, samples=sample_list, region=region, member={**member, "sex": "female"}
        )
        # A daughter is read on the sides a son is and on the father's.
        undecided = if_female.undecided_sides
        if if_male.state == if_female.state:
            return Assessment(
                if_female.state,
                roi_not_covered=if_male.roi_not_covered and if_female.roi_not_covered,
                undecided_sides=undecided,
            )
        at_risk = "affected_or_at_risk" in (if_male.state, if_female.state)
        return Assessment(
            "affected_or_at_risk" if at_risk else "uninformative",
            sex_dependent=SexDependentCall(if_male.state, if_female.state),
            undecided_sides=undecided,
        )
    segments = segment_map(sample_list)
    homologs = homologs_in_region(member, segments, region)
    carried = {homolog.signature for homolog in homologs}

    # The sides the call needs: under a recessive model both; else a male's one X (his mother's,
    # whatever his father has), or the sides with a disease haplotype and the undecided ones. A
    # side with neither (an unaffected father's X under X-linked recessive) is not at risk: the
    # owner's confirmed rule for a fully penetrant X-linked recessive disorder (2026-10-14;
    # TF-09a REQ-PGT-005).
    if model.mode == "recessive":
        sides = list(_SIDES)
    elif (one_x := _one_x_side(model, member, segments, region)) is not None:
        sides = one_x
    else:
        sides = [*(signature.origin for signature in model.signatures), *model.undecided_sides]
    carried_on = {signature.origin for signature in model.signatures if signature.signature in carried}
    # A recessive disorder needs a disease haplotype on both sides, an X-linked one in a male on one.
    both_needed = model.mode == "recessive" or (
        model.mode == "x_linked_recessive" and normalize_sex(member.get("sex")) != "male"
    )
    if len(carried_on) >= (2 if both_needed else 1):
        return Assessment("affected_or_at_risk")
    if not sides:  # The son of an egg donor without the disease: no block names his X.
        read = any(sample["has_blocks"] for sample in sample_list if sample["sample"] == member["sample_id"])
        return Assessment("unaffected_non_carrier") if read else Assessment("uninformative", roi_not_covered=True)
    # Otherwise the member must be seen clear on the sides left.
    clear_sides = [side for side in sides if side not in carried_on]
    covered = {side for side in clear_sides if _covers_region_on_side(homologs, region, side)}
    # An undecided side is open whatever homolog the member has there; one with a disease haplotype
    # only where the member's is seen to be the other, or in the parent, who has them both. Under a
    # dominant model it leaves every member open, a son with one X too: an affected member may have
    # the disease from that side, and the haplotype read as theirs then be another.
    resolved = {signature.origin for signature in model.signatures}
    undecided = tuple(
        side
        for side in model.undecided_sides
        if dominant
        or side == member.get("parent_side")
        or (side in clear_sides and (side in covered or side not in resolved))
    )
    if undecided:
        return Assessment("uninformative", undecided_sides=undecided)
    if _has_lane_of("unknown", member, segments, region) or not covered.issuperset(clear_sides):
        return Assessment("uninformative", roi_not_covered=True)
    return Assessment("carrier" if carried_on else "unaffected_non_carrier")


# --- The embryos ------------------------------------------------------------------


def is_embryo(member: Member) -> bool:
    return str(member.get("role") or "").lower() == "embryo"


def recombinations_near(
    segments: Sequence[Segment], region: Region, flank: int = ROI_RECOMBINATION_FLANK
) -> list[int]:
    """Where a member's blocks change (a lane's homolog or lineage) inside the region or
    within ``flank`` of it: a recombination across or near the locus."""
    chrom = normalize_chrom(region.chr)
    on_chrom = sorted(
        (
            segment
            for segment in segments
            if not segment.get("chr") or normalize_chrom(segment.get("chr")) == chrom
        ),
        key=lambda segment: int(segment["start"]),
    )
    low, high = region.start - flank, region.end + flank
    positions: list[int] = []
    for previous, current in zip(on_chrom, on_chrom[1:]):
        changed = any(
            previous.get(key) != current.get(key) for key in ("hap1", "hap2", "hap1_lineage", "hap2_lineage")
        )
        prev_end = int(previous["end"])
        start = int(current["start"])
        gap_low, gap_high = min(prev_end, start), max(prev_end, start)
        if changed and gap_low <= high and gap_high >= low:
            positions.append(start)
    return positions


def phase_correction(item: Mapping[str, Any]) -> dict[str, Any] | None:
    """A parent's phase correction as the views read it from the family's metadata, or None
    when it is not well formed."""
    parent, chrom, position = item.get("parent"), item.get("chr"), item.get("position")
    if (
        not isinstance(parent, str)
        or not isinstance(chrom, str)
        or isinstance(position, bool)
        or not isinstance(position, int)
    ):
        return None
    end = item.get("end")
    children_switching = item.get("children_switching")
    children = item.get("children")

    def count(value: Any) -> int:
        return value if isinstance(value, int) and not isinstance(value, bool) else 0

    return {
        "parent": parent,
        "side": "mother" if item.get("side") == "mother" else "father",
        "chr": chrom,
        "position": position,
        "end": end if isinstance(end, int) and not isinstance(end, bool) else position,
        "children_switching": count(children_switching),
        "children": count(children),
    }


def phase_corrections_near(
    corrections: Iterable[Mapping[str, Any]], region: Region, flank: int = ROI_RECOMBINATION_FLANK
) -> list[dict[str, Any]]:
    """The corrections on the region's chromosome whose switch may lie within ``flank`` of
    it: anywhere from ``PHASE_SWITCH_UNCERTAINTY`` before the correction to its children's
    last switch."""
    if not region.chr:
        return []
    chrom = normalize_chrom(region.chr)
    near: list[dict[str, Any]] = []
    for item in corrections:
        correction = phase_correction(item)
        if (
            correction is not None
            and normalize_chrom(correction["chr"]) == chrom
            and correction["end"] >= region.start - flank
            and correction["position"] - PHASE_SWITCH_UNCERTAINTY <= region.end + flank
        ):
            near.append(correction)
    return near


def call_embryos(
    *,
    model: DiseaseModel,
    members: Sequence[Member],
    samples: Sequence[Mapping[str, Any]],
    region: Region,
) -> list[EmbryoCall]:
    """Each embryo's call at the ROI against the disease haplotype ``model``
    (``infer_disease_haplotypes``), in member order."""
    sample_list = list(samples)
    segments = segment_map(sample_list)
    calls: list[EmbryoCall] = []
    for member in members:
        if not is_embryo(member):
            continue
        sample = str(member.get("sample_id"))
        # The embryo's own blocks, as the first entry for it lists them.
        own = next((entry.get("segments") or [] for entry in sample_list if entry.get("sample") == sample), [])
        calls.append(
            EmbryoCall(
                sample=sample,
                assessment=assess_member(model=model, samples=sample_list, member=member, region=region),
                inherited=tuple(homologs_in_region(member, segments, region)),
                recombinations=tuple(recombinations_near(own, region)),
                sides=call_sides(model=model, samples=sample_list, member=member, region=region),
            )
        )
    return calls
