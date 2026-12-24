"""What the haplotype blocks show of a PGT family's members at a region: which homologs of the embryos'
parents each one carries, and where a block leaves that open (REQ-PGT-005).

The reading ``pgt_disease_haplotype`` and ``pgt_recessive_haplotype`` (which homologs carry the disease) and
``pgt_embryo_calls`` (each embryo's call) share.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, Literal, Mapping

from .clinical_status import is_affected

Lane = Literal["hap1", "hap2"]
Origin = Literal["paternal", "maternal"]

Member = Mapping[str, Any]
Segment = Mapping[str, Any]
SegmentMap = dict[str, list[Segment]]

SIDES: tuple[Origin, Origin] = ("paternal", "maternal")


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
class Homolog:
    """A homolog a member carries in one of its blocks over the region, with the block's extent."""

    signature: Signature
    start: int
    end: int


def normalize_chrom(chrom: Any) -> str:
    return re.sub(r"^chr", "", str(chrom or "").strip(), flags=re.IGNORECASE).upper()


def is_carrier_status(status: Any) -> bool:
    return status is True or status == "carrier"


def is_affected_member(member: Member) -> bool:
    return is_affected(member.get("clinical_status"))


def is_known_non_carrier(member: Member) -> bool:
    status = member.get("carrier_status")
    return status == "not_carrier" or status is False


def member_role(member: Member) -> str:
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


def male_with_one_x(member: Member, segment: Segment, chrom: Any) -> bool:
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
    preferred: Lane = "hap1" if member_role(member) == "father" else "hap2"
    fallback: Lane = "hap2" if preferred == "hap1" else "hap1"
    return preferred if _informative_value(_lane_value(segment, preferred)) else fallback


def renderable_lanes(member: Member, segment: Segment, chrom: Any) -> list[Lane]:
    if male_with_one_x(member, segment, chrom):
        return [_male_x_visible_lane(member, segment)]
    return ["hap1", "hap2"]


def lane_lineage(segment: Segment, lane: Lane) -> str:
    value = segment.get("hap1_lineage" if lane == "hap1" else "hap2_lineage")
    return ("" if value is None else str(value)).strip().lower()


def lane_signature(member: Member, segment: Segment, lane: Lane, chrom: Any) -> Signature | None:
    """The homolog a lane names. A pedigree-aware lineage tag is authoritative; without one
    the member's role says the side."""
    value = _lane_value(segment, lane)
    if not _informative_value(value):
        return None
    lineage = lane_lineage(segment, lane)
    if lineage == "paternal":
        return Signature("paternal", value)
    if lineage == "maternal":
        return Signature("maternal", value)
    if lineage in ("untransmitted", "unknown"):
        return None
    role = member_role(member)
    origin: Origin
    if male_with_one_x(member, segment, chrom):
        origin = "paternal" if role == "father" else "maternal"
    elif role == "father":
        origin = "paternal"
    elif role == "mother":
        origin = "maternal"
    else:
        origin = "paternal" if lane == "hap1" else "maternal"
    return Signature(origin, value)


def overlaps(segment: Segment, region: Region) -> bool:
    segment_chrom = normalize_chrom(segment.get("chr"))
    region_chrom = normalize_chrom(region.chr)
    if segment_chrom and region_chrom and segment_chrom != region_chrom:
        return False
    return int(segment["end"]) >= region.start and int(segment["start"]) <= region.end


def segment_map(samples: Iterable[Mapping[str, Any]]) -> SegmentMap:
    """Each sample's blocks; a sample listed twice keeps its last entry."""
    return {str(sample.get("sample")): list(sample.get("segments") or []) for sample in samples}


_HOMOLOG_LABEL = re.compile(r"[0-9]+")


def is_homolog_label(value: str) -> bool:
    """A lane names one of a parent's homologs only by a homolog label (0, 1, ...): '?' (not
    confirmed yet), '.' (a deleted homolog) and '' name none."""
    return _HOMOLOG_LABEL.fullmatch(value) is not None


def blocks_in_region(member: Member, segments: SegmentMap, region: Region) -> list[tuple[Segment, list[Lane]]]:
    """The member's blocks over the region, each with the lanes it is read on."""
    return [
        (segment, renderable_lanes(member, segment, region.chr or segment.get("chr")))
        for segment in segments.get(str(member.get("sample_id")), [])
        if overlaps(segment, region)
    ]


def homologs_in_region(member: Member, segments: SegmentMap, region: Region) -> list[Homolog]:
    """The homologs a member carries in its blocks over the region. A grey lane and a lane
    without a homolog label carry none: there the haplotype is missing data."""
    homologs: list[Homolog] = []
    for segment, lanes in blocks_in_region(member, segments, region):
        for lane in lanes:
            signature = lane_signature(member, segment, lane, region.chr or segment.get("chr"))
            if signature is None or not is_homolog_label(signature.value):
                continue
            homologs.append(Homolog(signature, int(segment["start"]), int(segment["end"])))
    return homologs


def has_lane_of(
    lineage: Literal["unknown", "untransmitted"], member: Member, segments: SegmentMap, region: Region
) -> bool:
    """Whether a lane of the member's blocks over the region is grey, and why. Of unknown lineage it may
    hold any homolog of the parents, so what the member does not carry there cannot be said (an aunt
    read from one grandparent). An untransmitted lane is told: by the pedigree it holds none of theirs."""
    return any(
        lane_lineage(segment, lane) == lineage
        for segment, lanes in blocks_in_region(member, segments, region)
        for lane in lanes
    )


def tells_each_lane(member: Member, segments: SegmentMap, region: Region) -> bool:
    """Whether each lane of the member's blocks over the region names a homolog, or is told to hold none
    of the parents' (untransmitted). One of unknown lineage, or not read ('?'), may hold any of them: that the
    member does not have the disease haplotype cannot be said."""
    return all(
        lane_lineage(segment, lane) == "untransmitted"
        or ((homolog := lane_signature(member, segment, lane, region.chr)) and is_homolog_label(homolog.value))
        for segment, lanes in blocks_in_region(member, segments, region)
        for lane in lanes
    )


def carried_signatures(
    member: Member, segments: SegmentMap, region: Region, origin: Origin | None = None
) -> set[Signature]:
    return {
        homolog.signature
        for homolog in homologs_in_region(member, segments, region)
        if origin is None or homolog.signature.origin == origin
    }


def covers_region(spans: Iterable[tuple[int, int]], region: Region) -> bool:
    """Whether the spans reach every position of the region. Extents are inclusive; spans that abut
    (end + 1 = next start) are contiguous."""
    if not region.end >= region.start:
        return False
    covered_to = region.start - 1
    for start, end in sorted(spans):
        if start > covered_to + 1:
            return False
        covered_to = max(covered_to, end)
        if covered_to >= region.end:
            return True
    return False


def homologs_throughout(member: Member, segments: SegmentMap, region: Region, origin: Origin) -> set[Signature]:
    """The homologs of one side the member shows at every position of the region."""
    homologs = [one for one in homologs_in_region(member, segments, region) if one.signature.origin == origin]
    return {
        signature
        for signature in {one.signature for one in homologs}
        if covers_region(((one.start, one.end) for one in homologs if one.signature == signature), region)
    }
