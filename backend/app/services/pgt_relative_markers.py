"""The marker check of every relative a PGT disease haplotype is read from (REQ-PGT-005).

The disease haplotype is read from the couple's affected child, an affected aunt, uncle, cousin or grandparent,
or found by taking away what a relative recorded as not a carrier has. Either way it rests on that relative's
haplotype block at the region, which may name the wrong homolog of the embryos' parent: every call would then
read against the wrong haplotype. So the block is held against the relative's own markers there. A child of the
couple is held to the embryos' gates as well (``pgt_embryo_qc``); a parent's blocks follow its own phase, and
are not judged.

A child of the couple is read by the markers the ROI marker review counts for it. Any other relative is read
against the parent whose homolog its block names. Where that parent is heterozygous, a homozygous relative (or a
man with one X) has the allele of one of the parent's homologs and not of the other: it names the homolog the two
share. That rests on what they share at the site and not on how they are related, so it holds for the parent's own
parent as for a brother, a sister or a relative of unknown degree. A heterozygous relative has both alleles. That
bears out a block that names both homologs. One heterozygous site tells nothing against a block that names one, but
nearly every site heterozygous does: beside one homolog of the parent's the relative's other allele is as often the
same as not. A relative who shares neither homolog names now one and now the other, unless its own happen to look
like the one its block names: no marker tells those apart.

A father has one X outside the pseudo-autosomal regions, and is never heterozygous there. A relative who has his X
carries his allele at every site, so one who is homozygous (or a man) with another allele has not got it. The sites
where both have the reference allele alone, as most people do, are not counted. A daughter of the couple is not
judged on it: he has no other X to give her.

The check fails, and the relative is not used (``pgt_disease_haplotype.infer_from_checked``), where

* its blocks do not name the same homologs all along the region and ``ROI_RECOMBINATION_FLANK`` (250 kb) on
  each side: it, or the parent, has a crossover there, or a stretch is grey, but for an end of the phased file
  without a marker;
* a flank of the region has fewer than ``MIN_MARKERS_PER_FLANK`` markers in the window. Only those count that lie
  under the homologs named at the region: past a crossover they bear out another one;
* more than ``MAX_MARKER_DISCORDANCE`` of the markers of a flank, with the region's own, contradict the block.
  Read are those within 250 kb of the region, and where fewer than ``MIN_DISCORDANCE_MARKERS`` lie there the
  nearest that many: in a sparse file a wrong block shows only further out. Each flank is judged apart, or
  one with many markers would hide that the other names another homolog. Where the block names one homolog, the
  sites at which the parent is heterozygous are read so too: with no more than that share of them homozygous, the
  relative has both homologs.

The limits are the embryos' (``pgt_embryo_qc``), and as provisional.

Pure: no I/O.
"""

from __future__ import annotations

from itertools import groupby
from typing import Any, Iterable, NamedTuple, Sequence

from ..schemas import PgtQcFlank, PhasedMarkerResponse
from ..schemas.pgt import PgtUnusedRelativeOut
from .genotypes import call_alleles, one_copy_alleles, phased_haplotype_alleles
from .haplotype_pedigree import founder_shade_map
from .haplotype_phase_correction import corrected_genotype_rows
from .pgt_embryo_calls import ROI_RECOMBINATION_FLANK
from .pgt_embryo_qc import MAX_MARKER_DISCORDANCE, MIN_DISCORDANCE_MARKERS, MIN_MARKERS_PER_FLANK
from .pgt_haplotype_blocks import (
    SIDES,
    Member,
    Origin,
    Region,
    Segment,
    SegmentMap,
    is_homolog_label,
    lane_signature,
    renderable_lanes,
)

# A marker: its position and whether it contradicts the homologs the block names.
_Marker = tuple[int, bool]


class _Stretch(NamedTuple):
    """Where a member's blocks name the same homologs of one parent's, by their labels: none where grey."""

    start: int
    end: int
    named: frozenset[str]


def _stretches(member: Member, side: Origin, segments: SegmentMap, chrom: str | None) -> list[_Stretch]:
    def named(segment: Segment) -> frozenset[str]:
        homologs = (lane_signature(member, segment, lane, chrom) for lane in renderable_lanes(member, segment, chrom))
        return frozenset(one.value for one in homologs if one and one.origin == side and is_homolog_label(one.value))

    blocks = sorted(
        (int(segment["start"]), int(segment["end"]), named(segment))
        for segment in segments.get(str(member["sample_id"]), [])
    )
    joined = [list(run) for _, run in groupby(blocks, key=lambda block: block[2])]
    return [_Stretch(run[0][0], max(end for _, end, _ in run), run[0][2]) for run in joined]


def _over(stretches: Sequence[_Stretch], region: Region) -> list[int]:
    """The places of the stretches that lie over the region."""
    return [
        place for place, one in enumerate(stretches) if one.end >= region.start and one.start <= region.end
    ]


def _changes_near(stretches: Sequence[_Stretch], place: int, region: Region, markers: Sequence[_Marker]) -> bool:
    """Whether the blocks may name other homologs within ``ROI_RECOMBINATION_FLANK`` of the region than the stretch at
    ``place`` over it: one stretch may have ended, and the next one begun, between the two. An end of the phased file
    that is grey for want of a single marker is no change: a block starts at its first one."""
    here = stretches[place]
    sides = (
        (here.start >= region.start - ROI_RECOMBINATION_FLANK, stretches[:place], any(pos < here.start for pos, _ in markers)),
        (here.end <= region.end + ROI_RECOMBINATION_FLANK, stretches[place + 1 :], any(pos > here.end for pos, _ in markers)),
    )
    return any(
        near and bool(beside) and (len(beside) > 1 or bool(beside[0].named) or marked) for near, beside, marked in sides
    )


class _Parent(NamedTuple):
    """An embryos' parent as a relative is read against it."""

    # How the blocks name its first and its second homolog.
    labels: tuple[str, str]
    # The sites that can tell what a relative shares, each with the parent's alleles there and every member's
    # genotype: two different ones, of its first and second homolog, or the one of a father's one X.
    sites: list[tuple[int, Sequence[str], list[str]]]


def _parent(
    rows: Iterable[tuple[int, list[str], list[str]]],
    at: int,
    blocks: Iterable[Segment],
    *,
    one_x: bool,
    one_x_ranges: Sequence[Sequence[int]],
) -> _Parent:
    """The parent whose genotypes stand at ``at``. ``one_x``: a father who has one X at the region. He is read
    there on the sites of ``one_x_ranges`` alone, and in a pseudo-autosomal region on the others: nearly every
    meiosis of his has a crossover there, so the one says little of the other."""
    shades = founder_shade_map([dict(block) for block in blocks])
    sites: list[tuple[int, Sequence[str], list[str]]] = []
    for pos, _, gts in rows:
        if any(start <= pos <= end for start, end in one_x_ranges) is not one_x:
            continue
        alleles = one_copy_alleles(gts[at]) if one_x else phased_haplotype_alleles(gts[at])
        if alleles and (one_x or alleles[0] != alleles[1]):
            sites.append((pos, alleles[:1] if one_x else alleles, gts))
    return _Parent((str(shades.get(0, 0)), str(shades.get(1, 1))), sites)


def _shared_markers(parent: _Parent, of: int, named: frozenset[str]) -> tuple[list[_Marker], list[_Marker]]:
    """The markers of the member whose genotypes stand at ``of``, against the parent's homologs it is ``named``
    with. Where that is one of two, also every site at which the parent is heterozygous, the member's being so
    contradicting the block: beside one homolog the other allele is as often the same as not, and beside both of the
    parent's it is never the same."""
    markers: list[_Marker] = []
    heterozygous: list[_Marker] = []
    for pos, alleles, gts in parent.sites:
        own = call_alleles(gts[of])
        if own is None:
            continue
        if len(alleles) == 1:
            if len(set(own)) == 1 and {alleles[0], own[0]} != {"0"}:
                markers.append((pos, own[0] != alleles[0]))
            continue
        shared = {label for label, allele in zip(parent.labels, alleles) if allele in own}
        if not shared > named:
            markers.append((pos, shared != named))
        if len(named) == 1:
            heterozygous.append((pos, len(shared) == 2))
    return markers, heterozygous


class _Flank(NamedTuple):
    """The markers on one side of the region."""

    flank: PgtQcFlank
    # How many lie beyond the region.
    markers: int
    # Whether each contradicts the block, of the region's own and those within ``ROI_RECOMBINATION_FLANK`` of it, or
    # of the nearest ``MIN_DISCORDANCE_MARKERS``.
    read: list[bool]


def _flanks(markers: Sequence[_Marker], region: Region) -> list[_Flank]:
    beside: list[tuple[PgtQcFlank, list[_Marker]]] = [
        ("left", sorted((max(0, region.start - pos), off) for pos, off in markers if pos <= region.end)),
        ("right", sorted((max(0, pos - region.end), off) for pos, off in markers if pos >= region.start)),
    ]
    flanks: list[_Flank] = []
    for flank, by_distance in beside:
        near = sum(distance <= ROI_RECOMBINATION_FLANK for distance, _ in by_distance)
        read = [off for _, off in by_distance[: max(near, MIN_DISCORDANCE_MARKERS)]]
        flanks.append(_Flank(flank, sum(distance > 0 for distance, _ in by_distance), read))
    return flanks


def _failure(
    sample: str, side: Origin, markers: Sequence[_Marker], heterozygous: Sequence[_Marker], *, region: Region
) -> PgtUnusedRelativeOut | None:
    """What the markers under the homologs named at the region do not bear out, if anything
    (:func:`_shared_markers`)."""
    told = _flanks(markers, region)
    for flank in told:
        if flank.markers < MIN_MARKERS_PER_FLANK:
            return PgtUnusedRelativeOut(
                sample=sample, side=side, reason="too_few_markers", flank=flank.flank, markers=flank.markers
            )
    # Homozygous at no more of the sites than that share, the member has both homologs.
    off_block = [flank for flank in told if flank.read.count(True) > MAX_MARKER_DISCORDANCE * len(flank.read)] + [
        flank
        for flank in _flanks(heterozygous, region)
        if flank.read and flank.read.count(False) <= MAX_MARKER_DISCORDANCE * len(flank.read)
    ]
    if not off_block:
        return None
    first = off_block[0]
    return PgtUnusedRelativeOut(
        sample=sample,
        side=side,
        reason="markers_off_block",
        flank=first.flank,
        markers=len(first.read),
        discordance=first.read.count(True) / len(first.read),
    )


def failing_relatives(
    members: Sequence[Member],
    markers: PhasedMarkerResponse,
    segments: SegmentMap,
    region: Region,
    phase_corrections: Iterable[dict[str, Any]],
) -> dict[tuple[str, Origin], PgtUnusedRelativeOut]:
    """The members but the embryos' parents whose blocks (``segments``) name a homolog of a parent's at the
    region which their ``markers`` over the window do not bear out, by sample and side, and why. Whether anything
    is read from them is not asked here (``pgt_disease_haplotype.sides_read``). None where the window held more
    sites than the marker review reads: no embryo is called there."""
    if markers.truncated:
        return {}
    order = [one.sample for one in markers.samples]
    children = {one.sample: one.markers for one in markers.samples if one.qc is not None}
    stretches = {
        (str(member["sample_id"]), side): _stretches(member, side, segments, region.chr)
        for member in members
        for side in SIDES
    }
    # The parents' phase as the blocks were built from.
    rows = corrected_genotype_rows(
        [(site.pos, order, site.gts) for site in markers.sites], phase_corrections, chrom=str(region.chr)
    )
    father_one_x = any(start <= region.start and region.end <= end for start, end in markers.hemizygous_x_ranges)
    # Each parent by the sample it was read from: its blocks name its own homologs alone.
    parents = {
        side: _parent(
            rows,
            order.index(one.sample),
            segments[one.sample],
            one_x=father_one_x and side == "paternal",
            one_x_ranges=markers.hemizygous_x_ranges if side == "paternal" else [],
        )
        for one in markers.samples
        for side in SIDES
        if one.reference and any(stretch.named for stretch in stretches.get((one.sample, side), []))
    }
    not_judged = {one.sample for one in markers.samples if one.reference}
    not_judged |= {str(member["sample_id"]) for member in members if member["parent_side"]}

    def markers_of(sample: str, side: Origin, named: frozenset[str]) -> tuple[list[_Marker], list[_Marker]]:
        if sample in children:
            homologs = ((one.pos, one.hap1 if side == "paternal" else one.hap2) for one in children[sample])
            return [(pos, str(homolog) not in named) for pos, homolog in homologs if homolog is not None], []
        if side in parents and sample in order:
            return _shared_markers(parents[side], order.index(sample), named)
        return [], []

    failing: dict[tuple[str, Origin], PgtUnusedRelativeOut] = {}
    for (sample, side), own in stretches.items():
        over = _over(own, region)
        if sample in not_judged or not any(own[place].named for place in over):
            continue
        if sample in children and father_one_x and side == "paternal":
            continue  # He has one X to give: her block cannot name another one.
        here = own[over[0]]
        told, heterozygous = markers_of(sample, side, here.named)
        failure: PgtUnusedRelativeOut | None
        if len(over) > 1 or _changes_near(own, over[0], region, told):
            failure = PgtUnusedRelativeOut(sample=sample, side=side, reason="block_changes")
        else:
            under = ([one for one in read if here.start <= one[0] <= here.end] for read in (told, heterozygous))
            failure = _failure(sample, side, *under, region=region)
        if failure:
            failing[(sample, side)] = failure
    return failing
