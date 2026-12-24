"""The rules that read long homozygous stretches, regions with one parent's alleles alone and the
parents' relatedness off a genome's genotypes. Pure: ``clickhouse_family_homozygosity`` counts the
genotypes per window, ``family_homozygosity`` says what they point to.

A chromosome is read in windows of ``WINDOW`` bases. Both readings ask one question of it, answered
by one rule (``_runs``): which runs of windows hold, on average, at least a limit's share of the
sites that count.

* A *homozygous stretch*: of a member's heterozygous and homozygous SNVs, at least
  ``MIN_HOMOZYGOUS_SHARE`` are homozygous. Relatedness of the parents, uniparental isodisomy, a
  deletion of one copy and chance all leave one; one whose depth fits a deletion says nothing of the
  parents.
* A *region with one parent's alleles alone*: of the sites where the parents are homozygous for
  different alleles, at which a child of both is heterozygous, at least ``MIN_ONE_PARENT_SHARE``
  show one parent's allele alone, and the same parent's. Uniparental disomy, isodisomy and
  heterodisomy alike, and a deletion of the other parent's copy both leave one; the depth tells them
  apart (``MAX_DELETION_DEPTH``).

Every limit below is provisional: the lab director confirms them, on the study of known cases
(docs/open-issues.md, CLIN-97).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from statistics import median
from typing import Literal, Protocol, TypeVar

from .assembly_lengths import NUCLEAR_CHROMOSOMES

# The autosomes, in the order of the genome.
AUTOSOMES: tuple[str, ...] = NUCLEAR_CHROMOSOMES[:22]

# --- The provisional limits --------------------------------------------------------------------

# The bases of a window, and the most without a read window a run may bridge (a centromere).
WINDOW = 100_000
MAX_GAP = 10_000_000
# The shortest run listed, in bases of it that were read. A chromosome with less than that read
# could hold none, and counts as not read.
MIN_LENGTH = 5_000_000
# An SNV counts with a genotype quality from ``sample_integrity_qc.MIN_GENOTYPE_QUALITY`` and at
# least this many reads, each where the caller gives it.
MIN_DEPTH = 8
# A window with fewer of a member's SNVs is not read for stretches: their shares say nothing.
MIN_WINDOW_SNVS = 10
MIN_HOMOZYGOUS_SHARE = 0.88
MIN_ONE_PARENT_SHARE = 0.90
MIN_ONE_PARENT_SITES = 20
# Below this share of the member's own typical depth, a region fits a deletion of one copy.
MAX_DELETION_DEPTH = 0.75
# The parents' relatedness is named only while no chromosome holds this share of the stretches'
# length, so from three chromosomes up: one long stretch fits uniparental disomy better.
MAX_ONE_CHROMOSOME_SHARE = 0.5
# One child's share lies within this factor of the one its parents' relationship lets expect.
RELATIONSHIP_FACTOR = 2


@dataclass(frozen=True, slots=True)
class Relationship:
    """How a child's parents can be related, of the ``degree`` that halves what they share."""

    name: str
    degree: int

    @property
    def expected_share(self) -> float:
        """The share of the genome their child is expected to hold twice from one ancestor: the
        coefficient of relationship of the two, one half per degree, halved again as the child
        takes one of each parent's two copies."""
        return 0.5 ** (self.degree + 1)


FIRST_DEGREE = Relationship("first-degree relatives (parent and child, or brother and sister)", 1)
SECOND_DEGREE = Relationship(
    "second-degree relatives (half-siblings, uncle and niece, aunt and nephew, or grandparent and grandchild)", 2
)
FIRST_COUSINS = Relationship("first cousins", 3)
RELATIONSHIPS: tuple[Relationship, ...] = (
    FIRST_DEGREE,
    SECOND_DEGREE,
    FIRST_COUSINS,
    Relationship("first cousins once removed", 4),
    Relationship("second cousins", 5),
)
# The least share a relationship is named from: that of the most distant one listed.
MIN_NAMED_SHARE = RELATIONSHIPS[-1].expected_share
# From the share of second-degree relatives' child, the finding is marked as a sensitive one.
WARNING_SHARE = SECOND_DEGREE.expected_share


# --- What the genotypes give per window ---------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MemberWindow:
    """A member's usable heterozygous and homozygous SNVs in the window ``index``, and their mean
    depth (None: the caller gives none)."""

    index: int
    het: int
    hom: int
    depth: float | None


@dataclass(frozen=True, slots=True)
class TrioWindow:
    """The sites of the window ``index`` where a child's parents are homozygous for different
    alleles, by what the child shows: both alleles, or one parent's alone."""

    index: int
    both: int
    only_father: int
    only_mother: int

    @property
    def sites(self) -> int:
        return self.both + self.only_father + self.only_mother


# A person's or a trio's windows, in order, per chromosome.
MemberWindows = Mapping[str, Sequence[MemberWindow]]
TrioWindows = Mapping[str, Sequence[TrioWindow]]


class _Indexed(Protocol):
    @property
    def index(self) -> int: ...


W = TypeVar("W", bound=_Indexed)


# --- Runs of windows ----------------------------------------------------------------------------


def _without_gaps(windows: Sequence[W]) -> Iterator[Sequence[W]]:
    """``windows`` cut where more than ``MAX_GAP`` lies between two."""
    start = 0
    for position in range(1, len(windows)):
        if (windows[position].index - windows[position - 1].index - 1) * WINDOW > MAX_GAP:
            yield windows[start:position]
            start = position
    yield windows[start:]


def maximal_runs(scores: Sequence[float]) -> list[tuple[int, int]]:
    """The first and last position of each maximal scoring run of ``scores``: the runs that no
    longer or shorter one around them beats, none overlapping another (Ruzzo and Tompa's linear
    pass). A dip inside a run stays in it as long as what follows makes up for it."""
    # Each run with the sum of every score before it and up to its end.
    runs: list[tuple[int, int, float, float]] = []
    total = 0.0
    for position, score in enumerate(scores):
        before, total = total, total + score
        if score <= 0:
            continue
        first = position
        while True:
            joined = next((at for at in reversed(range(len(runs))) if runs[at][2] < before), None)
            if joined is None or runs[joined][3] >= total:
                break
            first, before = runs[joined][0], runs[joined][2]
            del runs[joined:]
        runs.append((first, position, before, total))
    return [(first, last) for first, last, _before, _total in runs]


def _runs(windows: Sequence[W], share: Callable[[W], float], least: float) -> Iterator[Sequence[W]]:
    """The runs of a chromosome's ``windows`` whose mean ``share`` lies above ``least``, of each of
    which ``MIN_LENGTH`` was read."""
    for part in _without_gaps(windows):
        for first, last in maximal_runs([share(window) - least for window in part]):
            if (last - first + 1) * WINDOW >= MIN_LENGTH:
                yield part[first : last + 1]


def _bounds(run: Sequence[_Indexed], length: int | None) -> tuple[int, int]:
    """The first and last base of a run's windows, counted from 1, on a chromosome of ``length``
    bases (None: CoGA does not know it)."""
    end = (run[-1].index + 1) * WINDOW
    return run[0].index * WINDOW + 1, end if length is None else min(end, length)


def _not_read(windows: Mapping[str, Sequence[_Indexed]]) -> tuple[str, ...]:
    """The autosomes of which less than ``MIN_LENGTH`` was read."""
    return tuple(name for name in AUTOSOMES if len(windows.get(name, ())) * WINDOW < MIN_LENGTH)


def _typical_depth(windows: Iterable[MemberWindow]) -> float | None:
    """The median of the windows' mean depths; None when the caller gives no depth."""
    return median(depths) if (depths := [window.depth for window in windows if window.depth is not None]) else None


def _depth_ratio(depth: float | None, genome: float | None) -> float | None:
    return round(depth / genome, 2) if depth is not None and genome else None


def _fits_deletion(depth_ratio: float | None) -> bool:
    """Whether a region of that depth holds one copy; never told where the caller gives no depth."""
    return depth_ratio is not None and depth_ratio < MAX_DELETION_DEPTH


# --- A member's homozygous stretches ------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Stretch:
    """A homozygous stretch: its place, the share of its SNVs that are heterozygous, and its depth
    over the member's typical one (None: the caller gives no depth)."""

    chromosome: str
    start: int
    end: int
    het_share: float
    depth_ratio: float | None

    @property
    def length(self) -> int:
        return self.end - self.start + 1

    @property
    def fits_deletion(self) -> bool:
        return _fits_deletion(self.depth_ratio)


@dataclass(frozen=True, slots=True)
class MemberReading:
    """What a member's genotypes show: its stretches, the bases of the autosomes that were read (a
    stretch counted whole), and the autosomes that were not read."""

    stretches: tuple[Stretch, ...]
    read_length: int
    not_read: tuple[str, ...]

    @property
    def total_length(self) -> int:
        return sum(stretch.length for stretch in self.stretches)


def read_member(windows: MemberWindows, lengths: Mapping[str, int]) -> MemberReading:
    """The member's homozygous stretches, in the order of the genome, whose chromosomes have
    ``lengths``."""
    read = {
        name: [window for window in windows.get(name, ()) if window.het + window.hom >= MIN_WINDOW_SNVS]
        for name in AUTOSOMES
    }
    genome = _typical_depth(window for chromosome in read.values() for window in chromosome)
    stretches: list[Stretch] = []
    outside = sum(map(len, read.values()))
    for name, chromosome in read.items():
        for run in _runs(chromosome, lambda window: window.hom / (window.het + window.hom), MIN_HOMOZYGOUS_SHARE):
            het = sum(window.het for window in run)
            start, end = _bounds(run, lengths.get(name))
            stretches.append(
                Stretch(
                    chromosome=name,
                    start=start,
                    end=end,
                    het_share=round(het / sum(window.het + window.hom for window in run), 4),
                    depth_ratio=_depth_ratio(_typical_depth(run), genome),
                )
            )
            outside -= len(run)
    return MemberReading(
        stretches=tuple(stretches),
        read_length=outside * WINDOW + sum(stretch.length for stretch in stretches),
        not_read=_not_read(read),
    )


# --- A child's regions with one parent's alleles alone ------------------------------------------

Parent = Literal["father", "mother"]


@dataclass(frozen=True, slots=True)
class OneParentRegion:
    """A region where a child shows ``parent``'s alleles alone: at ``supporting`` of the ``sites``
    that can tell. Its depth over the child's typical one tells a deletion of the other parent's
    copy from uniparental disomy; None, and neither is told, when the caller gives no depth."""

    chromosome: str
    start: int
    end: int
    parent: Parent
    sites: int
    supporting: int
    depth_ratio: float | None

    @property
    def fits_deletion(self) -> bool:
        return _fits_deletion(self.depth_ratio)


@dataclass(frozen=True, slots=True)
class TrioReading:
    """The regions of a child that show one parent's alleles alone, and the autosomes not read."""

    regions: tuple[OneParentRegion, ...]
    not_read: tuple[str, ...]


def _one_parent_regions(
    chromosome: str,
    length: int | None,
    windows: Sequence[TrioWindow],
    parent: Parent,
    child: Sequence[MemberWindow],
    genome: float | None,
) -> Iterator[OneParentRegion]:
    """The regions of a chromosome of ``length`` bases where the child shows ``parent``'s alleles
    alone, their depth read from the ``child``'s own windows over its typical depth in the
    ``genome``."""

    def alone(window: TrioWindow) -> int:
        return window.only_father if parent == "father" else window.only_mother

    for run in _runs(windows, lambda window: alone(window) / window.sites, MIN_ONE_PARENT_SHARE):
        supporting = sum(map(alone, run))
        if supporting < MIN_ONE_PARENT_SITES:
            continue
        start, end = _bounds(run, length)
        inside = [window for window in child if run[0].index <= window.index <= run[-1].index]
        yield OneParentRegion(
            chromosome=chromosome,
            start=start,
            end=end,
            parent=parent,
            sites=sum(window.sites for window in run),
            supporting=supporting,
            depth_ratio=_depth_ratio(_typical_depth(inside), genome),
        )


def read_trio(windows: TrioWindows, child: MemberWindows, lengths: Mapping[str, int]) -> TrioReading:
    """The child's regions with one parent's alleles alone, in the order of the genome, whose
    chromosomes have ``lengths``."""
    read = {name: [window for window in windows.get(name, ()) if window.sites] for name in AUTOSOMES}
    genome = _typical_depth(window for chromosome in child.values() for window in chromosome)
    parents: tuple[Parent, ...] = ("father", "mother")
    return TrioReading(
        regions=tuple(
            region
            for name, chromosome in read.items()
            for parent in parents
            for region in _one_parent_regions(
                name, lengths.get(name), chromosome, parent, child.get(name, ()), genome
            )
        ),
        not_read=_not_read(read),
    )


# --- The parents' relatedness -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Relatedness:
    """The relationships of the parents that ``share``, a member's autosomes in stretches of two
    copies, can fit, the closest first; none when ``why_not`` says why none is named."""

    share: float
    # How much of the stretches' length the chromosome that holds most of it holds; 0 without one.
    on_one_chromosome: float
    relationships: tuple[Relationship, ...] = ()
    why_not: Literal["not_whole_genome", "too_little", "one_chromosome"] | None = None
    # More than any relationship lets expect.
    above_all: bool = False

    @property
    def sensitive(self) -> bool:
        """Whether related parents would give the share, from that of second-degree relatives' child
        up: also where none is named because an autosome was not read."""
        return self.share >= WARNING_SHARE and self.on_one_chromosome < MAX_ONE_CHROMOSOME_SHARE


def parents_relatedness(reading: MemberReading) -> Relatedness | None:
    """How the member's parents can be related, by the share of the autosomes read that its
    stretches of two copies hold (one whose depth fits a deletion holds one copy, not two alike);
    None when nothing was read. Every relationship is named whose expected share the measured one lies
    within ``RELATIONSHIP_FACTOR`` of: chance spreads one child's share widely, and the stretches
    shorter than ``MIN_LENGTH`` are missing from it."""
    if not reading.read_length:
        return None
    by_chromosome: dict[str, int] = {}
    for stretch in reading.stretches:
        if not stretch.fits_deletion:
            by_chromosome[stretch.chromosome] = by_chromosome.get(stretch.chromosome, 0) + stretch.length
    total = sum(by_chromosome.values())
    share = total / reading.read_length
    on_one = max(by_chromosome.values()) / total if total else 0.0
    if reading.not_read:
        return Relatedness(share, on_one, why_not="not_whole_genome")
    if share < MIN_NAMED_SHARE:
        return Relatedness(share, on_one, why_not="too_little")
    if on_one >= MAX_ONE_CHROMOSOME_SHARE:
        return Relatedness(share, on_one, why_not="one_chromosome")
    return Relatedness(
        share,
        on_one,
        relationships=tuple(
            relationship
            for relationship in RELATIONSHIPS
            if share / RELATIONSHIP_FACTOR <= relationship.expected_share <= share * RELATIONSHIP_FACTOR
        ),
        above_all=share > FIRST_DEGREE.expected_share * RELATIONSHIP_FACTOR,
    )
