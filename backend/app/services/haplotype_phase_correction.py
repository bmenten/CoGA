"""Phase switches in a parent, read from the couple's children.

A switch error in a parent's statistical phasing swaps the parent's two homolog labels
from one site on. Each child of the couple then seems to change the homolog it inherited
from that parent at that site, all of them together, while a real crossover is one
child's own. So where (nearly) all the couple's children switch on one parent's side at
about the same place, the parent's phase switched there: the haplotype blocks swap that
parent's labels back from that point. The children's spurious crossovers disappear, and
a child that did not switch there turns out to have crossed over there.

Two switch errors close together swap the parent's phase over a short stretch. Shorter than
two switches' penalty (``haplotype_segmentation``), it moves no child's blocks: each reads
through it, and its sites there read the other homolog. Where (nearly) all the couple's
children read through the same stretch, the parent's phase is swapped there, and it is
swapped back between the two switches that bound it (:func:`find_phase_swaps`).

The genotypes stay as the callset has them. The corrections are kept on the family
(``families.metadata.haplotype_phase_corrections``), and every view that reads a
parent's phase from the genotypes (the lineage colouring, the phased markers) swaps that
parent's alleles at them, so it reads the phase the blocks were built from.

Pure logic: the block builder finds the corrections, the readers apply them.
"""

from __future__ import annotations

import bisect
import heapq
import math
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

from .data_scope import normalize_chromosome

# A child's switch belongs to a cluster when it lies within this span of the cluster's
# first switch. The children's switches at one phase switch spread out, as each child's
# switch lies at its own first site read on the other homolog (``haplotype_segmentation``),
# which noise moves: in two example families the clusters spread a median of 41 and 319 kb,
# and up to 1.3 and 1.6 Mb.
PHASE_SWITCH_CLUSTER_SPAN = 2_000_000
# A cluster is read as a phase switch only when fewer than this many clusters of its size
# and spread are expected by chance from the children's other switches on the chromosome.
PHASE_SWITCH_MAX_CHANCE_CLUSTERS = 0.05
# The spread a chance estimate assumes at least, so a tight cluster is not taken as
# impossible by chance.
_MIN_CHANCE_SPREAD = 100_000
# A child's stretch read through counts towards a short swap in a parent's phase when its sites
# there read the other homolog by at least this many over those that read its blocks'. Checked on
# nine PGT families (not in the repository) over every autosome: 10, 20 and 40 each found the two
# swaps that lay at a family's ROI, 20 finding 1 to 45 per genome; 5 missed one of them, as that
# many small stretches make overlaps likely by chance. 20 is also the fewest markers the ROI check
# judges (``pgt_embryo_qc.MIN_DISCORDANCE_MARKERS``).
PHASE_SWAP_MIN_SITES = 20

FAMILY_METADATA_KEY = "haplotype_phase_corrections"

@dataclass(slots=True, frozen=True)
class PhaseCorrection:
    """The parent ``parent``'s homolog labels are swapped from ``position`` on ``chrom``:
    ``children_switching`` of its ``children`` informative children switched there,
    between ``position`` and ``end``."""

    parent: str
    side: str  # "father" or "mother"
    chrom: str
    position: int
    end: int
    children_switching: int
    children: int

    def as_metadata(self) -> dict[str, Any]:
        return {
            "parent": self.parent,
            "side": self.side,
            "chr": self.chrom,
            "position": self.position,
            "end": self.end,
            "children_switching": self.children_switching,
            "children": self.children,
        }


@dataclass(slots=True, frozen=True)
class PhaseSwitch:
    """A cluster read as a phase switch from ``position`` on: the children's switches lie in
    ``[position, end]``. Where a short swap ends, the phase switches back after the last site
    its children read through, ``position`` and ``end`` alike (:func:`find_phase_swaps`)."""

    position: int
    end: int
    children_switching: int


def required_switching_children(children: int) -> int | None:
    """How many of ``children`` informative children must switch together to read a
    phase switch: all of three, all but one of four or more. With fewer than three, a
    phase switch cannot be told from the children's own crossovers, and none is read.

    Crossovers fall about once per 100 Mb per meiosis, so even two children crossing
    over within the same 2 Mb is rare, and four of five, never seen by chance; the one
    left over may have crossed over right there, which the swap then shows."""
    if children < 3:
        return None
    if children == 3:
        return 3
    return max(3, children - 1)


def _at_least(probabilities: Sequence[float], count: int) -> float:
    """The probability that at least ``count`` of independent events with these
    probabilities happen."""
    if count <= 0:
        return 1.0
    # ways[j]: the probability that exactly j of the events so far happened.
    ways = [1.0] + [0.0] * len(probabilities)
    for probability in probabilities:
        for happened in range(len(ways) - 1, 0, -1):
            ways[happened] = ways[happened] * (1 - probability) + ways[happened - 1] * probability
        ways[0] *= 1 - probability
    return sum(ways[count:])


def expected_chance_clusters(
    switches_by_child: Mapping[str, Sequence[int]],
    extents_by_child: dict[str, int],
    *,
    children_switching: int,
    spread: int,
) -> float:
    """How many clusters of ``children_switching`` children switching within ``spread``
    the children's switches would form by chance if each were the child's own: each
    child's switches, the clustered one among them, taken as falling at random at its
    rate over the stretch it has sites on. Counting every switch errs on the side of no
    correction: a parent's other phase switches on the chromosome raise every rate."""
    rates = {
        child: len(positions) / max(extents_by_child.get(child, 0), 1)
        for child, positions in switches_by_child.items()
    }
    window = 2 * max(spread, _MIN_CHANCE_SPREAD)
    expected = 0.0
    for anchor, positions in switches_by_child.items():
        if not positions:
            continue
        nearby = [1 - math.exp(-rates[child] * window) for child in rates if child != anchor]
        expected += len(positions) * _at_least(nearby, children_switching - 1)
    return expected


def find_phase_switches(
    switches_by_child: Mapping[str, Sequence[int]],
    *,
    informative_children: int,
    extents_by_child: dict[str, int],
    span: int = PHASE_SWITCH_CLUSTER_SPAN,
) -> list[PhaseSwitch]:
    """The phase switches on one parent's side of a chromosome, from each informative
    child's switch positions on that side and the stretch it has sites on.

    The densest cluster (most children switching within ``span``) is taken first, one
    switch per child (the one nearest the cluster's median, so a child's own crossover
    nearby is left alone), and placed at the earliest of them; then the next, until no
    cluster has enough children (see :func:`required_switching_children`). A cluster as
    likely to arise by chance from the children's other switches as
    ``PHASE_SWITCH_MAX_CHANCE_CLUSTERS`` is not read as one (see
    :func:`expected_chance_clusters`): on a short chromosome, or with many switches,
    children's own crossovers fall together often enough."""
    needed = required_switching_children(informative_children)
    if needed is None:
        return []
    remaining = sorted((int(pos), child) for child, positions in switches_by_child.items() for pos in positions)
    found: list[PhaseSwitch] = []
    while remaining:
        best: tuple[tuple[int, int], list[tuple[int, str]]] | None = None
        for index, (start, _child) in enumerate(remaining):
            window = [(pos, child) for pos, child in remaining[index:] if pos - start <= span]
            children = {child for _pos, child in window}
            if len(children) < needed:
                continue
            key = (len(children), -(window[-1][0] - start))
            if best is None or key > best[0]:
                best = (key, window)
        if best is None:
            break
        window = best[1]
        positions = sorted(pos for pos, _child in window)
        median = positions[len(positions) // 2]
        chosen: dict[str, int] = {}
        for pos, child in window:
            if child not in chosen or abs(pos - median) < abs(chosen[child] - median):
                chosen[child] = pos
        start, end = min(chosen.values()), max(chosen.values())
        chance = expected_chance_clusters(
            switches_by_child, extents_by_child, children_switching=len(chosen), spread=end - start
        )
        if chance < PHASE_SWITCH_MAX_CHANCE_CLUSTERS:
            found.append(PhaseSwitch(position=start, end=end, children_switching=len(chosen)))
        consumed = {(pos, child) for child, pos in chosen.items()}
        remaining = [event for event in remaining if event not in consumed]
    return sorted(found, key=lambda switch: switch.position)


def find_phase_swaps(
    stretches_by_child: Mapping[str, Sequence[tuple[int, int]]],
    *,
    informative_children: int,
    extents_by_child: dict[str, int],
) -> list[PhaseSwitch]:
    """The short swaps in one parent's phase on a chromosome, each as the two phase switches
    that bound it, from the stretches each informative child's blocks read through on that
    parent's side (``haplotype_segmentation.read_through_stretches``, as the position of a
    stretch's first site and one past its last).

    Where the swap is shorter than two switches' penalty, no child's blocks switch there, so
    :func:`find_phase_switches` does not see it: each child's blocks keep their homolog over
    it, and its sites there read the other one. Where enough children's stretches overlap
    (see :func:`required_switching_children`), the parent's phase is read as swapped there; a
    stretch of one child (a run of noise, or two crossovers close together) is its own. The
    stretch overlapping the most children's is taken first, one per child (the one that
    overlaps it most), and the swap covers all of theirs, from the earliest start to the
    latest end; then the next. A child that crossed over inside the swap reads through only
    the part on one side of its crossover, so its stretch starts later or ends earlier than
    the others': the swap still covers the whole, and that child's crossover stays where it
    is. One as likely to arise by chance from the children's other stretches as
    ``PHASE_SWITCH_MAX_CHANCE_CLUSTERS`` is not read (:func:`expected_chance_clusters`, on
    the stretches' starts)."""
    needed = required_switching_children(informative_children)
    if needed is None or not any(stretches_by_child.values()):
        return []
    starts_by_child = {
        child: [start for start, _end in stretches] for child, stretches in stretches_by_child.items()
    }
    stretches = sorted(
        (start, end, child) for child, child_stretches in stretches_by_child.items() for start, end in child_stretches
    )
    starts = [start for start, _end, _child in stretches]
    longest = max(end - start for start, end, _child in stretches)
    taken: set[int] = set()

    def overlapping(anchor: int) -> dict[str, tuple[int, int]]:
        """Per child, of its stretches not yet taken, the one that overlaps stretch ``anchor``
        most, as (overlap, index). Only one that starts less than the longest stretch before
        the anchor can reach it."""
        anchor_start, anchor_end, _child = stretches[anchor]
        most: dict[str, tuple[int, int]] = {}
        for index in range(bisect.bisect_right(starts, anchor_start - longest), bisect.bisect_left(starts, anchor_end)):
            start, end, child = stretches[index]
            overlap = min(end, anchor_end) - max(start, anchor_start)
            if index not in taken and overlap > 0 and overlap > most.get(child, (0, 0))[0]:
                most[child] = (overlap, index)
        return most

    # The anchors by how many children's stretches overlap them, most first, then by position;
    # an anchor is counted again when it comes up, as taken stretches only lower its count.
    queue = [(-len(overlapping(anchor)), anchor) for anchor in range(len(stretches))]
    heapq.heapify(queue)
    found: list[PhaseSwitch] = []
    while queue:
        count, anchor = heapq.heappop(queue)
        if anchor in taken:
            continue
        chosen = [index for _overlap, index in overlapping(anchor).values()]
        if len(chosen) < -count:
            heapq.heappush(queue, (-len(chosen), anchor))
            continue
        if len(chosen) < needed:
            break
        firsts = sorted(stretches[index][0] for index in chosen)
        end = max(stretches[index][1] for index in chosen)
        chance = expected_chance_clusters(
            starts_by_child, extents_by_child, children_switching=len(chosen), spread=firsts[-1] - firsts[0]
        )
        if chance < PHASE_SWITCH_MAX_CHANCE_CLUSTERS:
            found += [
                PhaseSwitch(position=firsts[0], end=firsts[-1], children_switching=len(chosen)),
                PhaseSwitch(position=end, end=end, children_switching=len(chosen)),
            ]
        taken.update(chosen)
    return sorted(found, key=lambda switch: switch.position)


def corrections_from_metadata(value: Any) -> list[dict[str, Any]]:
    """The well-formed corrections of a ``families.metadata`` value."""
    if not isinstance(value, list):
        return []
    corrections: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        parent, chrom, position = item.get("parent"), item.get("chr"), item.get("position")
        if isinstance(parent, str) and isinstance(chrom, str) and isinstance(position, int):
            corrections.append(item)
    return corrections


def corrected_genotype_rows(
    rows: Iterable[tuple[Any, ...]],
    corrections: Iterable[dict[str, Any]],
    *,
    chrom: str,
) -> list[tuple[Any, ...]]:
    """``rows`` (``(pos, ..., sample_ids, gts)``) with each corrected parent's two
    alleles swapped wherever an odd number of its corrections on ``chrom`` lie at or
    before the site: the parents' phase as the haplotype blocks were built from."""
    target = normalize_chromosome(chrom)
    positions_by_parent: dict[str, list[int]] = {}
    for correction in corrections:
        if normalize_chromosome(str(correction.get("chr") or "")) != target:
            continue
        positions_by_parent.setdefault(str(correction["parent"]), []).append(int(correction["position"]))
    rows = list(rows)
    if not positions_by_parent:
        return rows
    for positions in positions_by_parent.values():
        positions.sort()
    first = min(positions[0] for positions in positions_by_parent.values())
    corrected: list[tuple[Any, ...]] = []
    for row in rows:
        pos = int(row[0])
        if pos < first:
            corrected.append(row)
            continue
        sample_ids, gts = row[-2], row[-1]
        swapped: list[str] | None = None
        for parent, positions in positions_by_parent.items():
            if sum(1 for position in positions if position <= pos) % 2 == 0:
                continue
            try:
                index = list(sample_ids).index(parent)
            except ValueError:
                continue
            gt = str(gts[index] or "")
            if "|" not in gt:
                continue
            if swapped is None:
                swapped = list(gts)
            left, right = gt.split("|", 1)
            swapped[index] = f"{right}|{left}"
        corrected.append(row if swapped is None else (*row[:-1], swapped))
    return corrected
