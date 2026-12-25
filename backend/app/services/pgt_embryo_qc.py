"""The phasing-QC check of a PGT embryo call at the region of interest: the thresholds, in one
place, and the verdict (REQ-PGT-005; TF-01 §3.3).

The owner decided on 2026-10-20 that an embryo call gets a clear warning when its phasing QC at
the ROI falls below a threshold: the call stays shown, and the analyst decides. So this is a
warning, never a gate: no call is withheld or changed, and no sign-out is refused on it,
but for the three gates below.
``pgt_analysis`` gives each called embryo the verdict made here, the family page shows it
beside the call, and a sign-out freezes it, with the thresholds in force
(``pgt_analysis.RULES``), into the signed record.

The measures are those of the embryo's phasing QC at the ROI as the ROI marker review counts
them (``phased_marker_service.compute_phased_markers``, ``pgt_analysis._embryo_qc``), over the
window the call reads: the ROI and ``pgt_embryo_calls.ROI_WINDOW_FLANK`` (1 Mb) on each side of
it. The owner decided on 2026-10-30 to count them there, and the markers on each flank apart: a
run of the PGT pipeline gives the variant itself as its ROI, in which no marker lies, so every
embryo was warned of 0 markers, while Mendelian errors or a missing parental allele near the ROI,
which weaken a call, went unseen. The Mendelian error count is not checked
apart from its rate:

* informative sites: the window's sites where both parents and the embryo have a phased genotype
  (for a son on chrX outside the PARs, whose one X is his mother's, she and he), the sites the
  Mendelian error rate is read on;
* the Mendelian error rate: the share of those sites whose genotype the embryo cannot have from
  these parents. A raised rate points to a sample swap, a wrong pedigree, contamination, or a
  deletion or uniparental segment at the locus, any of which can make a haplotype call wrong;
* the markers on each parental side the call reads, on each flank of the ROI: the sites left of
  the ROI (below its start) and right of it (above its end) where the homolog the embryo
  inherited from that parent is read, the evidence the call on that side rests on. The ROI's own
  sites count on neither flank. Only
  the sides the call reads are checked (``pgt_embryo_calls.call_sides``): the side(s) a disease
  haplotype was resolved on, and for a son at chrX outside the PARs his mother's. A side the
  call does not read (the other parent's in a dominant family, a donor's) is not checked, so
  it cannot raise a warning about evidence the call does not use.

Three measures are gates, not warnings. The first: the markers of a side that mix both of that
parent's homologs (``mixed_homolog_sides``, the owner's decision of 2026-10-30). An embryo's haplotype
blocks show one homolog of each parent wherever it is; an embryo that carries both of one
parent's homologs at the ROI, as in a trisomy of that chromosome from a meiosis I error, gets
blocks just as clean, of one of them, and a call that it does not carry the other, which it
does. What shows it is the embryo's own markers: with one homolog they agree with it, or with
two either side of a crossover, at nearly every site; with both, imputation forced into two
copies assigns the sites to either homolog, and they mix. Their discordance
(``marker_discordance``) is the share of a side's markers off the best reading of the window as
one homolog, or two with one crossover between, so a crossover alone does not raise it. Above
``MAX_MARKER_DISCORDANCE`` on a side the call reads, the embryo is not called
(``pgt_analysis``: uninformative), whatever the blocks say: the analyst reads its copy number
and APCAD tracks, as for any aneuploidy (REQ-PGT-008). It is a safety net under that review,
not an aneuploidy detector: an isodisomic trisomy (two copies of one homolog) leaves the markers
in agreement, and a trisomy away from the ROI is not looked at.

The second: the markers of a side near the ROI that disagree with the embryo's block there
(``off_block_sides``, the owner's decision of 2026-12-18). The blocks are read from all of a
child's sites on a chromosome (``haplotype_segmentation``); where they name a homolog at the ROI
that the markers there do not, the call would read the wrong one. Within
``pgt_embryo_calls.ROI_RECOMBINATION_FLANK`` (250 kb) of the ROI, each of a side's markers is
compared with the embryo's block over it (``block_discordance``), so a crossover the blocks show
there does not raise it; above ``MAX_MARKER_DISCORDANCE`` of them off the block, over at least
``MIN_DISCORDANCE_MARKERS``, on a side the call reads, the embryo is not called. With one known
parent (``one_known_parent``) a child's block may read through a crossover, or a switch in that
parent's phase (it changes only after 50 markers over 500 kb, ``haplotype_lineage_service``),
which in a sparse file shows only further out. There the nearest ``MIN_DISCORDANCE_MARKERS`` are
compared where fewer lie within the 250 kb (``markers_near``), as a relative's are
(``pgt_relative_markers``); on chrX those of the ROI's own side of a PAR's edge alone, as each
side is read apart there. It catches a
block whose switch is misplaced, or a short stretch read through (two crossovers close
together, which the penalty of a switch smooths over; a short swap in a parent's phase that
enough of the couple's children read through together is swapped back before the blocks are
read, ``haplotype_phase_correction.find_phase_swaps``), and markers too noisy to name one
homolog.

The third: a side the call reads without a single marker in the window (``sides_without_markers``).
The first two judge a side by its markers, so where there is none they cannot rule out what they
look for, and the call would rest on a block that nothing at the ROI bears out: the embryo is not
called. With markers, but fewer than a threshold asks for, the call stands with its warning. On
a father's one X, where no marker is read, his daughter's informative sites count instead.

PROVISIONAL VALUES. The thresholds below are proposed by the developers, with the reasoning
given beside each; the laboratory director and QA are to confirm or change them before
clinical use, and the TF-10 validation (§3.2, sparse informative markers) is to test them.
The in-app reference (``/docs/reference/haplotype-segregation``, *Phasing QC at the ROI*) lists
them for the laboratory; a change here is a change to what the family page warns about and
what a signed record freezes.

Pure: no I/O.
"""

from __future__ import annotations

import bisect
from typing import Any, Collection, Iterable, Mapping, NamedTuple, Sequence, TypeVar

from ..schemas import (
    PhasedMarkerResponse,
    PgtEmbryoQcFindingOut,
    PgtEmbryoQcOut,
    PgtEmbryoQcVerdictOut,
    PgtQcFlank,
    PgtQcThresholdsOut,
)
from .pgt_embryo_calls import ROI_RECOMBINATION_FLANK
from .pgt_haplotype_blocks import Homolog, Origin, Region, SegmentMap

# The Mendelian error rate in the window above which a call is warned. 2% is where CoGA's
# genome-wide Sample QC starts to warn (``sample_integrity_qc.MENDEL_WARN_RATE``) and what the
# haplotype track already marks for a child in the region in view (``MENDEL_WARN_RATE`` in
# HaplotypePhasedTrack.tsx): above it a child's rate is read as a signal (a swap, a wrong
# pedigree), below it as genotyping or imputation noise. At exactly 2% the call passes, as the
# track has it.
MAX_MENDEL_RATE = 0.02

# The informative sites in the window below which a call is warned. 50 = 1 / MAX_MENDEL_RATE: with
# fewer sites a single Mendelian error already puts the rate above 2%, so the rate cannot tell
# one genotyping error from a swap; and with no error among 50 sites, a rate of about 6% or more
# is excluded with 95% confidence (rule of three, 3/50), near the 5% at which the Sample QC
# fails a child. The Sample QC's own floor for a genome-wide rate is 200 sites
# (``sample_integrity_qc.MIN_MENDEL_SITES``); around the ROI fewer sites can be had.
MIN_INFORMATIVE_SITES = 50

# The markers on each flank of the ROI, on each parental side the call reads, below which a call
# is warned. The ESHRE PGT Consortium's good practice recommendations for monogenic disorders
# (Carvalho et al., Hum Reprod Open 2020, hoaa018) ask for at least six informative SNPs (or two
# STRs) on each side of the locus when the embryo is read from linked markers alone, as CoGA's
# haplotype call reads it. One difference is for the laboratory director to weigh: CoGA reads
# imputed low-pass genotypes, not the amplified loci with under 5% allele drop-out those
# recommendations assume (they ask for more markers where drop-out is higher).
MIN_MARKERS_PER_FLANK = 6

# The discordance of a side's markers above which the embryo is taken to carry both of that
# parent's homologs, and not called; and the share of a side's markers near the ROI off the
# embryo's block above which the block is taken to be read wrong there, and not called (the
# owner's decision of 2026-12-18: the same 10%, over as many markers). Measured over 2 Mb windows on every autosome of a real PGT
# family's embryos (not in the repository): an embryo with one homolog of a parent stayed well
# under 10% wherever it had markers, a crossover in the window included, imputation runs and
# all; a chromosome that carried both of the mother's homologs (a meiotic trisomy) read above
# 10% in nearly every window, the father's side of the same chromosome near 0. Below the
# minimum number of markers a side is not judged: a few discordant sites are noise.
MAX_MARKER_DISCORDANCE = 0.10
MIN_DISCORDANCE_MARKERS = 20

QC_THRESHOLDS = PgtQcThresholdsOut(
    min_informative_sites=MIN_INFORMATIVE_SITES,
    max_mendel_rate=MAX_MENDEL_RATE,
    min_markers_per_flank=MIN_MARKERS_PER_FLANK,
    max_marker_discordance=MAX_MARKER_DISCORDANCE,
    min_discordance_markers=MIN_DISCORDANCE_MARKERS,
)

T = TypeVar("T")

_SIDES: tuple[Origin, Origin] = ("paternal", "maternal")
_FLANKS: tuple[PgtQcFlank, PgtQcFlank] = ("left", "right")


def embryo_qc_verdict(
    qc: PgtEmbryoQcOut | None,
    sides: Sequence[Origin],
    thresholds: PgtQcThresholdsOut | None = None,
) -> PgtEmbryoQcVerdictOut:
    """The embryo's phasing QC at the ROI checked against the thresholds.

    ``thresholds`` defaults to ``QC_THRESHOLDS``, the object the analysis states in its rules,
    so the record names the thresholds its verdicts were made against. ``sides`` are the
    parental sides the call reads; their markers are checked, the other side's are not.
    Without a QC (``None``: the window held more sites than the marker review reads, or the
    embryo is not recorded as the couple's child) the verdict is ``not_counted``: nothing checks a
    call there, so the analysis makes none (``pgt_analysis``). Each measure outside its threshold is a finding, in a
    fixed order: the informative sites, the Mendelian error rate, then the markers on the
    father's and on the mother's side, each left of the ROI and then right of it.
    """
    limits = thresholds or QC_THRESHOLDS
    checked = [side for side in _SIDES if side in sides]
    if qc is None:
        return PgtEmbryoQcVerdictOut(status="not_counted", sides=checked)
    findings: list[PgtEmbryoQcFindingOut] = []
    if qc.informative_sites < limits.min_informative_sites:
        findings.append(
            PgtEmbryoQcFindingOut(
                measure="informative_sites", value=qc.informative_sites, threshold=limits.min_informative_sites
            )
        )
    if qc.mendel_rate > limits.max_mendel_rate:
        findings.append(
            PgtEmbryoQcFindingOut(measure="mendel_rate", value=qc.mendel_rate, threshold=limits.max_mendel_rate)
        )
    flank_markers: dict[tuple[Origin, PgtQcFlank], int] = {
        ("paternal", "left"): qc.paternal_markers_left,
        ("paternal", "right"): qc.paternal_markers_right,
        ("maternal", "left"): qc.maternal_markers_left,
        ("maternal", "right"): qc.maternal_markers_right,
    }
    for side in checked:
        for flank in _FLANKS:
            markers = flank_markers[(side, flank)]
            if markers < limits.min_markers_per_flank:
                findings.append(
                    PgtEmbryoQcFindingOut(
                        measure="paternal_markers" if side == "paternal" else "maternal_markers",
                        value=markers,
                        threshold=limits.min_markers_per_flank,
                        flank=flank,
                    )
                )
    return PgtEmbryoQcVerdictOut(status="warning" if findings else "pass", sides=checked, findings=findings)


def marker_discordance(homologs: Sequence[int]) -> float:
    """The share of a side's markers, in position order, that disagree with the best reading of
    them as one homolog, or as two with one crossover between: 0 for an embryo that carries one
    homolog of the parent (a crossover in the window included), up to one half where its
    markers mix both homologs evenly. 0 without markers."""
    total = len(homologs)
    if not total:
        return 0.0
    ones = [0]
    for homolog in homologs:
        ones.append(ones[-1] + (1 if homolog else 0))
    best = total
    for split in range(total + 1):
        left_ones = ones[split]
        right_ones = ones[total] - left_ones
        off = min(left_ones, split - left_ones) + min(right_ones, total - split - right_ones)
        best = min(best, off)
    return best / total


def one_known_parent(markers: PhasedMarkerResponse, blocks: SegmentMap) -> bool:
    """Whether one of the embryos' parents alone has blocks from the phased file: a parent recorded without a
    genotype there tells nothing, as one who is not known."""
    return sum(bool(one.reference and blocks.get(one.sample)) for one in markers.samples) == 1


def markers_near(markers: Iterable[tuple[int, T]], region: Region, *, at_least: int = 0) -> list[tuple[int, T]]:
    """Of ``markers``, each its position and what it tells, those within ``ROI_RECOMBINATION_FLANK`` of the region,
    or the nearest ``at_least`` where that is more. The nearest come first."""

    def distance(marker: tuple[int, T]) -> int:
        return max(region.start - marker[0], marker[0] - region.end, 0)

    by_distance = sorted(markers, key=distance)
    return by_distance[: max(sum(distance(one) <= ROI_RECOMBINATION_FLANK for one in by_distance), at_least)]


def block_discordance(
    markers: Sequence[tuple[int, int]], blocks: Sequence[Mapping[str, Any]], lane: str
) -> tuple[int, float]:
    """Of a side's markers near the ROI, as (position, homolog), the ones an embryo's block
    over them names a homolog for on ``lane`` (``hap1`` for the father's side, ``hap2`` for the
    mother's), and the share of those that name another: 0 where the block names the homolog
    its markers there name, near 1 where it names the other one. At the edge between two
    blocks the one that starts there is read. (0, 0.0) without any."""
    ordered = sorted(blocks, key=lambda block: int(block["start"]))
    starts = [int(block["start"]) for block in ordered]
    compared = off = 0
    for pos, homolog in markers:
        index = bisect.bisect_right(starts, pos) - 1
        if index < 0 or pos > int(ordered[index]["end"]):
            continue
        value = str(ordered[index].get(lane) or "")
        if not value.isdigit():
            continue
        compared += 1
        off += int(value) != homolog
    return compared, off / compared if compared else 0.0


def _sides_above(
    measured: Mapping[Origin, tuple[int, float]], sides: Sequence[Origin], limits: PgtQcThresholdsOut
) -> list[Origin]:
    """The sides of ``sides`` whose discordance is above ``max_marker_discordance`` over at
    least ``min_discordance_markers`` markers (``measured``: each side's markers and
    discordance)."""
    return [
        side
        for side in _SIDES
        if side in sides
        and measured[side][0] >= limits.min_discordance_markers
        and measured[side][1] > limits.max_marker_discordance
    ]


def mixed_homolog_sides(
    qc: PgtEmbryoQcOut | None,
    sides: Sequence[Origin],
    thresholds: PgtQcThresholdsOut | None = None,
) -> list[Origin]:
    """The parental sides the call reads whose markers at the ROI mix both of that parent's
    homologs: a discordance above ``max_marker_discordance`` over at least
    ``min_discordance_markers`` markers. Without a QC none is judged."""
    if qc is None:
        return []
    measured: dict[Origin, tuple[int, float]] = {
        "paternal": (qc.paternal_markers, qc.paternal_discordance),
        "maternal": (qc.maternal_markers, qc.maternal_discordance),
    }
    return _sides_above(measured, sides, thresholds or QC_THRESHOLDS)


def off_block_sides(
    qc: PgtEmbryoQcOut | None,
    sides: Sequence[Origin],
    thresholds: PgtQcThresholdsOut | None = None,
) -> list[Origin]:
    """The parental sides the call reads whose markers near the ROI disagree with the
    embryo's block there: a block discordance above ``max_marker_discordance`` over at least
    ``min_discordance_markers`` markers. Without a QC none is judged."""
    if qc is None:
        return []
    measured: dict[Origin, tuple[int, float]] = {
        "paternal": (qc.paternal_block_markers, qc.paternal_block_discordance),
        "maternal": (qc.maternal_block_markers, qc.maternal_block_discordance),
    }
    return _sides_above(measured, sides, thresholds or QC_THRESHOLDS)


def sides_without_markers(
    qc: PgtEmbryoQcOut | None, sides: Collection[Origin], *, father_one_x: bool
) -> list[Origin]:
    """The parental sides of ``sides`` (those a block is read on) without a single marker in the
    window, so that nothing checks the block. A father's one X (``father_one_x``: the ROI lies on
    chrX outside the PARs) has no second homolog a marker could tell it from: there his daughter's
    informative sites, whose genotypes are checked against his allele, are what bears the block
    out. Without a QC none is judged."""
    if qc is None:
        return []
    evidence: dict[Origin, int] = {
        "paternal": qc.informative_sites if father_one_x else qc.paternal_markers,
        "maternal": qc.maternal_markers,
    }
    return [side for side in _SIDES if side in sides and not evidence[side]]


class QcGates(NamedTuple):
    """The parental sides each QC gate holds back, named as the response names them: with
    ``any``, the embryo is not called, or the member lends the disease haplotype none."""

    mixed_homologs: list[Origin]
    markers_off_block: list[Origin]
    sides_without_markers: list[Origin]


def qc_gates(
    qc: PgtEmbryoQcOut | None,
    sides: Sequence[Origin],
    homologs: Iterable[Homolog],
    thresholds: PgtQcThresholdsOut | None = None,
    *,
    father_one_x: bool,
) -> QcGates:
    """The QC gates of a member read on ``sides``, whose blocks at the ROI name ``homologs``: an
    embryo on the sides its call reads, or a member the disease haplotype is read from on the
    sides that rests on. A side without a block is missing data, not a block no marker bears out."""
    read = {homolog.signature.origin for homolog in homologs}.intersection(sides)
    return QcGates(
        mixed_homologs=mixed_homolog_sides(qc, sides, thresholds),
        markers_off_block=off_block_sides(qc, sides, thresholds),
        sides_without_markers=sides_without_markers(qc, read, father_one_x=father_one_x),
    )
