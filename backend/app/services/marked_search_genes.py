"""Which variants lie in the genes of the searches marked for an analysis (``marked_searches``): the one
rule for "covered by the marked searches".

A small-variant search reads the genes its filters leave it: those of its panel at the version the
mark holds, those the names of its gene filter were read as, a chromosome or a stretch of one, a list
of intervals, less the genes and the intervals it leaves out. Where several of these are set, all of
them hold, as in the search itself. A gene is met under every name the search matches it by: as the
panel holds it or the analyst typed it, and every symbol it alone has or had
(``gene_names.matching_names``). Every other filter (impact, frequency, genotype, ...) keeps some
variants of those genes and narrows none. A variant is covered when one of the marked searches reads
its place and its genes.

Every gene is covered when no small-variant search is marked, and when it cannot be told which genes
one read: CoGA no longer holds the genes of its panel's version, or the marks could not be read.

``whole_gene_searches`` asks the same of a gene rather than of a variant, for both kinds of variants:
which of the marked searches read all of it (``signed_record_requested_panels``). It is the stricter of
the two, as its answer says that a gene was read: an inheritance filter that reads chrX alone, or
everything but chrX, reads no gene elsewhere, and a search that stopped at its first candidates none.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas.signed_record import Unavailable
from ..schemas.signed_record_base import SnapshotGenePanel
from ..schemas.signed_record_known_pathogenic import EveryGeneReason
from ..schemas.signed_record_searches import (
    MarkedSearchParameterName,
    SnapshotMarkedSearch,
    SnapshotMarkedSearches,
    SnapshotSearchGeneName,
)
from .clickhouse_variant_records import Region
from .gene_names import matching_names
from .panel_use_audit import panel_version_genes
from .small_variant_inheritance_pairs import _normalize_small_variant_inheritance
from .variant_query_common import (
    _RECESSIVE_HOMOZYGOUS_INHERITANCE,
    _X_LINKED_INHERITANCE,
    _chromosome_filter_matches,
    _parse_interval_regions,
    _variant_overlaps_regions,
)


# The filters that leave a search a part of a gene, or only the genes with some annotation: a place, one
# variant or transcript, what was reviewed, a phenotype. Such a search reads no gene whole.
_READS_A_PART: frozenset[MarkedSearchParameterName] = frozenset(
    {
        "chr",
        "start",
        "end",
        "intervals",
        "region_flag",
        "remote_chr",
        "remote_start",
        "ps",
        "rsid",
        "hgvsc",
        "hgvsp",
        "transcript",
        "classification",
        "review_tag",
        "has_notes",
        "phenotype",
        "hpo",
        "moi",
        "gencc_support",
        "min_pli",
    }
)

# The inheritance filters of a small-variant search that read a part of the chromosomes: whether that
# part is chrX or everything else (``small_variant_inheritance_conditions``).
_READS_CHR_X: Mapping[str, bool] = {_X_LINKED_INHERITANCE: True, _RECESSIVE_HOMOZYGOUS_INHERITANCE: False}


def _in_capitals(names: Iterable[str]) -> frozenset[str]:
    return frozenset(name.upper() for name in names)


@dataclass(frozen=True, slots=True)
class _SearchedGenes:
    """What one search reads: each part None or empty where its filter is not set."""

    # Of the panel and of the gene filter, in capitals: a variant lies in a gene of each.
    gene_lists: tuple[frozenset[str], ...]
    chromosome: str | None
    start: int | None
    end: int | None
    intervals: tuple[Region, ...]
    left_out_genes: frozenset[str]
    left_out_intervals: tuple[Region, ...]
    # Whether its inheritance filter reads chrX alone (True) or everything else (False).
    chr_x: bool | None

    def covers(self, chromosome: str, start: int, end: int, genes: frozenset[str]) -> bool:
        return (
            all(not genes.isdisjoint(listed) for listed in self.gene_lists)
            and (self.chromosome is None or _chromosome_filter_matches(chromosome, self.chromosome))
            # The search's location is a variant's position, not its span.
            and (self.start is None or start >= self.start)
            and (self.end is None or start <= self.end)
            and (not self.intervals or _variant_overlaps_regions(chromosome, start, end, self.intervals))
            and genes.isdisjoint(self.left_out_genes)
            and not _variant_overlaps_regions(chromosome, start, end, self.left_out_intervals)
        )

    def reads_gene(self, names: Collection[str], loci: Collection[Region]) -> bool:
        """Whether a search without a filter of ``_READS_A_PART`` reads the whole gene of ``names`` that
        lies at ``loci``. Of a gene without a place it cannot be told whether it is on chrX, or whether an
        interval left out lies in it: a search that depends on it does not count as reading it."""
        gene = _in_capitals(names)
        return (
            all(not gene.isdisjoint(listed) for listed in self.gene_lists)
            and gene.isdisjoint(self.left_out_genes)
            and (bool(loci) or (self.chr_x is None and not self.left_out_intervals))
            and all(self._reads_locus(locus) for locus in loci)
        )

    def _reads_locus(self, locus: Region) -> bool:
        return self.chr_x in (None, _chromosome_filter_matches(locus.chr, "X")) and not _variant_overlaps_regions(
            locus.chr, locus.start, locus.end, self.left_out_intervals
        )


@dataclass(frozen=True, slots=True)
class MarkedGenes:
    """The genes of an analysis's marked small-variant searches."""

    searches: tuple[_SearchedGenes, ...] = ()
    # Why every gene is covered; None: the genes of ``searches`` are.
    every_gene: EveryGeneReason | None = None
    # The panels whose genes at the marked version CoGA no longer holds.
    panels_not_held: tuple[SnapshotGenePanel, ...] = ()

    def cover(self, chromosome: str, start: int, end: int, genes: Collection[str]) -> bool:
        """Whether one of the searches reads the variant from ``start`` to ``end`` in ``genes`` (every
        name of each: symbol, Ensembl gene ID)."""
        names = _in_capitals(genes)
        return self.every_gene is not None or any(
            search.covers(chromosome, start, end, names) for search in self.searches
        )


def _searched_genes(
    search: SnapshotMarkedSearch, panel_genes: Mapping[str, str] | None, names: Mapping[str, Sequence[str]]
) -> _SearchedGenes:
    """What ``search`` reads, ``panel_genes`` being those of its panel (``panel_version_genes``), None
    for a search without one, and ``names`` the names a gene is matched by, by its symbol in capitals."""
    values: dict[str, list[str]] = {parameter.name: parameter.values for parameter in search.filters}

    def one(name: str) -> str | None:
        return next(iter(values.get(name, ())), None)

    def regions(name: str) -> tuple[Region, ...]:
        return tuple(_parse_interval_regions("\n".join(values.get(name, ()))))

    def every_name(typed: Iterable[SnapshotSearchGeneName]) -> frozenset[str]:
        return _in_capitals(
            name for read in typed for name in (read.name, *(n for gene in read.genes for n in names[gene.symbol.upper()]))
        )

    start, end = one("start"), one("end")
    gene_lists = []
    if panel_genes is not None:
        gene_lists.append(
            _in_capitals([*panel_genes, *(n for symbol in panel_genes.values() for n in names[symbol.upper()])])
        )
    if "gene" in values:
        gene_lists.append(every_name(read for read in search.inputs.gene_names if read.filter == "gene"))
    inheritance = _normalize_small_variant_inheritance(one("inheritance")) if search.kind == "small_variants" else None
    return _SearchedGenes(
        gene_lists=tuple(gene_lists),
        chromosome=one("chr"),
        start=int(start) if start else None,
        end=int(end) if end else None,
        intervals=regions("intervals"),
        # A name of several genes left none of them out (``SearchGenes.exclude_gene``).
        left_out_genes=every_name(
            read for read in search.inputs.gene_names if read.filter == "exclude_gene" and len(read.genes) < 2
        ),
        left_out_intervals=regions("exclude_intervals"),
        chr_x=_READS_CHR_X.get(inheritance or ""),
    )


async def _searches_read(
    session: AsyncSession, searches: Collection[SnapshotMarkedSearch]
) -> list[tuple[SnapshotMarkedSearch, _SearchedGenes | None]]:
    """Each of ``searches`` with what it reads; None where CoGA no longer holds the genes of its panel at
    the marked version. One query for the genes of the panels, and those of ``matching_names``."""
    panels = {(panel.panel_id, panel.version) for search in searches if (panel := search.inputs.panel)}
    held = await panel_version_genes(session, panels) if panels else {}
    typed = {gene.symbol for search in searches for name in search.inputs.gene_names for gene in name.genes}
    names = await matching_names(session, typed.union(*(symbols.values() for symbols in held.values())))

    def read(search: SnapshotMarkedSearch) -> _SearchedGenes | None:
        panel = search.inputs.panel
        if panel is None:
            return _searched_genes(search, None, names)
        genes = held.get((panel.panel_id, panel.version))
        return None if genes is None else _searched_genes(search, genes, names)

    return [(search, read(search)) for search in searches]


@dataclass(frozen=True, slots=True)
class WholeGeneSearches:
    """The marked searches that read whole genes, of both kinds, the first marked first."""

    searches: tuple[tuple[SnapshotMarkedSearch, _SearchedGenes], ...] = ()
    # The names of those of which it cannot be told: CoGA no longer holds the genes of their panel's version.
    not_told: tuple[str, ...] = ()


def _listed_all(search: SnapshotMarkedSearch) -> bool:
    """Whether the search listed every variant its filters keep: not one that stopped at its first
    candidates (``at_least``), of whichever genes those are. A ranking ranks fewer candidates than a count
    counts, so one that found ``more_than`` it counts stopped too."""
    ranked = any(parameter.name == "prioritize" for parameter in search.filters)
    return search.count == "exact" or (search.count == "more_than" and not ranked)


async def whole_gene_searches(session: AsyncSession, marked: SnapshotMarkedSearches) -> WholeGeneSearches:
    """The searches among ``marked`` that read whole genes: every one without a filter of
    ``_READS_A_PART`` that listed all it found."""
    searches = [
        search
        for search in marked.searches
        if _listed_all(search) and _READS_A_PART.isdisjoint(parameter.name for parameter in search.filters)
    ]
    read = await _searches_read(session, searches)
    return WholeGeneSearches(
        searches=tuple((search, genes) for search, genes in read if genes is not None),
        not_told=tuple(search.name for search, genes in read if genes is None),
    )


async def marked_search_genes(session: AsyncSession, marked: SnapshotMarkedSearches | Unavailable) -> MarkedGenes:
    """The genes of the small-variant searches among ``marked``, the searches marked for an analysis as
    its record freezes them."""
    if isinstance(marked, Unavailable):
        return MarkedGenes(every_gene="marks_not_read")
    searches = [search for search in marked.searches if search.kind == "small_variants"]
    if not searches:
        return MarkedGenes(every_gene="no_marked_search")
    read = await _searches_read(session, searches)
    missing = {
        (panel.panel_id, panel.version): panel
        for search, genes in read
        if genes is None and (panel := search.inputs.panel) is not None
    }
    if missing:
        return MarkedGenes(every_gene="panel_not_held", panels_not_held=tuple(missing[key] for key in sorted(missing)))
    return MarkedGenes(searches=tuple(genes for _, genes in read if genes is not None))
