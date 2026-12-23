"""How deep a sample was read over each gene's exons, from mosdepth's per-region depth.

mosdepth writes one row per region (``*.regions.bed.gz``): the windows it was run with, which
tile the genome of a whole-genome run, or the targets of a targeted one, each with its mean
depth. The import reads that file once and keeps one ``GeneDepth`` per gene
(``gene_depth_pg``), never the regions: a whole genome has some six million of them.

A gene is read over the exons of its main transcript, UTRs included. Its mean is over the
exons' measured bases; its lowest and highest are the depths of its shallowest and its deepest
region. A region's depth is a mean over the region: a drop within one does not show, so a
gene's status says how deep its regions were read, never that each of its bases was.

``coverage_status`` reads a gene against the laboratory's limits (``GeneCoverageLimits``). It
fails safe: a gene without a measured region, or not in the gene reference, is not assessed, and
one with an unmeasured exon base is at most partly assessed. A man's one X is not corrected for.

Pure: no I/O.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from statistics import median_low
from typing import Literal

from .data_scope import chromosome_aliases

GeneCoverageStatus = Literal["assessed", "partly", "not_assessed"]

# The exons are looked up by the stretches of this many bases (2 to the power of it) they lie in.
_BIN_BITS = 12


class RegionDepthFormatError(ValueError):
    """The file is not mosdepth's per-region depth; the message names no value of it."""


@dataclass(frozen=True, slots=True)
class GeneExons:
    """A gene's exons ``(start, end)`` on its main transcript, 1-based and inclusive."""

    gene: str
    chrom: str
    exons: tuple[tuple[int, int], ...]


@dataclass(frozen=True, slots=True)
class GeneDepth:
    """A gene's depth over its exons, of which at least one base was measured."""

    mean: float
    lowest: float
    highest: float
    measured_bases: int
    exon_bases: int

    @property
    def measured_percent(self) -> float:
        """The measured part of the exons, rounded down: 100 only when each base was."""
        return math.floor(1000 * self.measured_bases / self.exon_bases) / 10


@dataclass(frozen=True, slots=True)
class RegionDepths:
    """What a sample's per-region file says of the genes: each gene with a measured exon base,
    and the median length of the regions that lie over exons."""

    genes: Mapping[str, GeneDepth]
    region_length: int


@dataclass(frozen=True, slots=True)
class GeneCoverageLimits:
    """A gene is assessed from ``assessed_from`` x and not assessed below ``not_assessed_below`` x,
    each with the QC profile it came from (None: provisional)."""

    assessed_from: float
    not_assessed_below: float
    assessed_profile: str | None
    not_assessed_profile: str | None


def coverage_status(depth: GeneDepth | None, limits: GeneCoverageLimits) -> GeneCoverageStatus:
    """``not_assessed`` where no region over the exons reaches the lower limit, ``assessed`` where
    every exon base was measured and every region reaches the upper one, ``partly`` otherwise."""
    if depth is None or depth.highest < limits.not_assessed_below:
        return "not_assessed"
    if depth.measured_bases == depth.exon_bases and depth.lowest >= limits.assessed_from:
        return "assessed"
    return "partly"


def _region(line: str, number: int) -> tuple[str, int, int, float]:
    """A row's chromosome, first and last base (1-based) and mean depth: ``chrom start end mean``,
    or with the region's name before the mean."""
    fields = line.split("\t")
    try:
        start, end, mean = int(fields[1]) + 1, int(fields[2]), float(fields[3:][-1])
    except (IndexError, ValueError):
        start, end, mean = 0, 0, math.nan
    if not (1 <= start <= end and 0 <= mean < math.inf):
        raise RegionDepthFormatError(f"line {number} is not a region with its mean depth")
    return fields[0], start, end, mean


def _gene_depth(exon_bases: int, pieces: list[tuple[int, int, float]]) -> GeneDepth:
    """A gene's depth from the measured ``pieces`` of its exons ``(start, end, depth)``. Targets
    can overlap: a base two of them measured counts once as measured."""
    measured = reached = 0
    for start, end, _ in sorted(pieces):
        measured += max(0, end - max(start - 1, reached))
        reached = max(reached, end)
    weight = sum(end - start + 1 for start, end, _ in pieces)
    depths = [depth for _, _, depth in pieces]
    return GeneDepth(
        mean=round(sum((end - start + 1) * depth for start, end, depth in pieces) / weight, 2),
        lowest=min(depths),
        highest=max(depths),
        measured_bases=measured,
        exon_bases=exon_bases,
    )


def region_gene_depths(lines: Iterable[str], genes: Sequence[GeneExons]) -> RegionDepths:
    """Each gene's depth from the rows of a mosdepth per-region file. Raises
    ``RegionDepthFormatError`` for a row that is none, and for a file without one over an exon."""
    exons = [(gene.gene, start, end) for gene in genes for start, end in gene.exons]
    exon_chroms = [gene.chrom for gene in genes for _ in gene.exons]
    bins: dict[str, dict[int, list[int]]] = defaultdict(lambda: defaultdict(list))
    for index, (_, start, end) in enumerate(exons):
        for key in range(start >> _BIN_BITS, (end >> _BIN_BITS) + 1):
            bins[exon_chroms[index]][key].append(index)
    # By the file's own name of each chromosome, so that a row costs one lookup.
    bins_of: dict[str, Mapping[int, list[int]]] = {}
    pieces: dict[str, list[tuple[int, int, float]]] = defaultdict(list)
    lengths: list[int] = []
    for number, line in enumerate(lines, start=1):
        row = line.rstrip("\r\n")
        if not row:
            continue
        chrom, start, end, depth = _region(row, number)
        if chrom not in bins_of:
            bins_of[chrom] = next((bins[alias] for alias in chromosome_aliases(chrom) if alias in bins), {})
        near = {
            index
            for key in range(start >> _BIN_BITS, (end >> _BIN_BITS) + 1)
            for index in bins_of[chrom].get(key, ())
        }
        over = [exons[index] for index in near if exons[index][1] <= end and exons[index][2] >= start]
        for gene, exon_start, exon_end in over:
            pieces[gene].append((max(start, exon_start), min(end, exon_end), depth))
        if over:
            lengths.append(end - start + 1)
    if not lengths:
        raise RegionDepthFormatError("no region lies over an exon of the gene reference")
    exon_bases = {gene.gene: sum(end - start + 1 for start, end in gene.exons) for gene in genes}
    return RegionDepths(
        genes={gene: _gene_depth(exon_bases[gene], found) for gene, found in sorted(pieces.items())},
        region_length=median_low(lengths),
    )
