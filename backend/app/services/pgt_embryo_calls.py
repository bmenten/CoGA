"""The PGT embryo call at the region of interest (REQ-PGT-005; REQ-PGT-011's ROI warning).

Pure rules, no I/O: each member's call against the disease haplotype the family's affected and
carrier members tell at the ROI, and, for an embryo, what the call rests on. The
family page shows the embryo calls this module makes (``pgt_analysis``, served at
``GET /families/{family_id}/pgt-analysis``), the haplotype tracks show them and the other
members' states from the same answer, and a sign-out freezes it into the signed record
(``signed_record_sections``): one implementation, from the stored haplotype blocks.

The rules (the in-app reference ``/docs/reference/haplotype-segregation``), given the disease
haplotype and the undecided sides (``pgt_disease_haplotype``). Without a disease haplotype on any
side every call is uninformative; else:

* a call that a member carries a disease haplotype needs it seen anywhere at the ROI; a call
  that it does not (*Unaffected*, the clear side of *Carrier*) needs the member's own homolog
  of that parental side seen at every position of the ROI, on a side that is not undecided, and no
  lane of unknown lineage there, else the call is uninformative (``roi_not_covered``). A grey lane, a
  lane without a homolog label ('?', '.', '') and a block over only part of the ROI are missing data;
* a male is read on one X only on blocks the backend marks ``hemizygous_in_males`` (chrX
  outside the pseudo-autosomal regions of the family's assembly);
* nothing of a donor stated to be without the disease needs to be seen: a donor's son has one X, his
  mother's, and is called by her status once his haplotypes were read at all (``_one_x_side``);
* X-linked recessive, a member whose sex is not recorded is called as a son and as a daughter,
  and where the two calls differ, as neither: at risk when either is, else uninformative, with
  both calls (``sex_dependent``);
* recessive, with the disease haplotype told on one parent's side alone, no embryo is called, and what that
  side tells stands beside (``one_side``, the owner's decision of 2026-12-23): an embryo seen with that parent's
  other homolog all over the ROI is not affected, one with the disease haplotype is a carrier or affected;
* an embryo's block boundary within ``ROI_RECOMBINATION_FLANK`` of the ROI is a
  recombination near it, and a parent's phase correction whose switch may lie that close
  (``PHASE_SWITCH_UNCERTAINTY`` before it to its children's last switch) is one too.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Literal, Mapping, Sequence

from ..schemas.pgt import PgtOneSideTold
from .pgt_disease_haplotype import DOMINANT_MODES, DiseaseModel, Mode
from .pgt_haplotype_blocks import (
    SIDES,
    Homolog,
    Member,
    Origin,
    Region,
    Segment,
    SegmentMap,
    covers_region,
    has_lane_of,
    homologs_in_region,
    male_with_one_x,
    member_role,
    normalize_chrom,
    normalize_sex,
    overlaps,
    segment_map,
)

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
    # Recessive: what the one side told tells of an embryo that is not called (:func:`_one_side`).
    one_side: PgtOneSideTold | None = None


# --- A member's call --------------------------------------------------------------


def _male_x_origin(member: Member) -> Origin:
    """A male's one X: his mother's, or for the father himself the family's paternal side."""
    return "paternal" if member_role(member) == "father" else "maternal"


def _one_x_side(model: DiseaseModel, member: Member, segments: SegmentMap, region: Region) -> list[Origin] | None:
    """The side a male with one X at the region is read on: his mother's, or none for an embryo whose
    mother is a donor stated not to be a carrier, on a side that leaves nothing open. None for a member
    with two: only a male whose blocks over the region are all one-copy has one, or, where he has none
    there, whose family's are."""
    own = segments.get(str(member.get("sample_id")), [])
    everyones = [segment for blocks in segments.values() for segment in blocks]
    over = [segment for segment in own if overlaps(segment, region)] or [
        segment for segment in everyones if overlaps(segment, region)
    ]
    if not over or not all(male_with_one_x(member, segment, region.chr) for segment in over):
        return None
    origin = _male_x_origin(member)
    settled = origin == model.clear_donor_side and origin not in model.undecided_sides
    return [] if is_embryo(member) and settled else [origin]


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
    return tuple(side for side in SIDES if side in read)


def needs_both_haplotypes(mode: Mode, sex: str | None) -> bool:
    """Whether a member of this sex has the disorder only with a disease haplotype on both sides: a recessive one,
    and an X-linked recessive one in all but a male. Elsewhere one is enough, so no member is a carrier."""
    return mode == "recessive" or (mode == "x_linked_recessive" and normalize_sex(sex) != "male")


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
    dominant = model.mode in DOMINANT_MODES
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
        sides = list(SIDES)
    elif (one_x := _one_x_side(model, member, segments, region)) is not None:
        sides = one_x
    else:
        sides = [*(signature.origin for signature in model.signatures), *model.undecided_sides]
    carried_on = {signature.origin for signature in model.signatures if signature.signature in carried}
    if len(carried_on) >= (2 if needs_both_haplotypes(model.mode, member.get("sex")) else 1):
        return Assessment("affected_or_at_risk")
    if not sides:  # The son of an egg donor without the disease: no block names his X.
        read = any(sample["has_blocks"] for sample in sample_list if sample["sample"] == member["sample_id"])
        return Assessment("unaffected_non_carrier") if read else Assessment("uninformative", roi_not_covered=True)
    # Otherwise the member must be seen clear on the sides left.
    clear_sides = [side for side in sides if side not in carried_on]
    covered = {
        side
        for side in clear_sides
        if covers_region(((homolog.start, homolog.end) for homolog in homologs if homolog.signature.origin == side), region)
    }
    # An undecided side is open whatever homolog the member has there; one with a disease haplotype
    # only where the member's is seen to be the other, or in the parent, who has them both. Under a
    # dominant model it leaves every member open, a son with one X too: an affected member may have
    # the disease from that side, and the haplotype read as theirs then be another.
    resolved = {signature.origin for signature in model.signatures}
    undecided = tuple(
        side
        for side in model.undecided_sides
        if dominant
        or side == member["parent_side"]
        or (side in clear_sides and (side in covered or side not in resolved))
    )
    if undecided:
        return Assessment("uninformative", undecided_sides=undecided)
    if has_lane_of("unknown", member, segments, region) or not covered.issuperset(clear_sides):
        return Assessment("uninformative", roi_not_covered=True)
    return Assessment("carrier" if carried_on else "unaffected_non_carrier")


# --- The embryos ------------------------------------------------------------------


def is_embryo(member: Member) -> bool:
    return str(member.get("role") or "").lower() == "embryo"


def _one_side(model: DiseaseModel, inherited: Sequence[Homolog], region: Region) -> PgtOneSideTold | None:
    """Recessive: what the disease haplotype told on one parent's side alone tells of an embryo with these
    homologs at the region. Nothing where members contradict each other on either side: something recorded of the
    family is then wrong."""
    told = {signature.origin for signature in model.signatures}
    if model.mode != "recessive" or len(told) != 1 or model.contradicting_sides:
        return None
    of_side = [homolog for homolog in inherited if homolog.signature.origin in told]
    if {homolog.signature for homolog in of_side}.intersection(one.signature for one in model.signatures):
        return "carrier_or_affected"
    covered = covers_region(((homolog.start, homolog.end) for homolog in of_side), region)
    return "not_affected_carrier_unknown" if covered else None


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
        inherited = tuple(homologs_in_region(member, segments, region))
        calls.append(
            EmbryoCall(
                sample=sample,
                assessment=assess_member(model=model, samples=sample_list, member=member, region=region),
                inherited=inherited,
                recombinations=tuple(recombinations_near(own, region)),
                sides=call_sides(model=model, samples=sample_list, member=member, region=region),
                one_side=_one_side(model, inherited, region),
            )
        )
    return calls
