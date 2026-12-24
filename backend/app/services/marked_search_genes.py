"""Which variants lie in the genes of the searches marked for an analysis (``marked_searches``): the one
rule for "covered by the marked searches".

A small-variant search reads the genes its filters leave it: those of its panel at the version the
mark holds, those the names of its gene filter were read as, a chromosome or a stretch of one, a list
of intervals, less the genes and the intervals it leaves out. Where several of these are set, all of
them hold, as in the search itself. A gene is met under every name the search matches it by: as the
panel holds it or the analyst typed it, and every symbol it alone has or had
(``gene_names.matching_names``). Every other filter (impact, frequency, genotype, ...) keeps some
variants of those genes and narrows none. A variant is covered when one of the marked searches reads its place and its genes.

Every gene is covered when no small-variant search is marked, and when it cannot be told which genes
one read: CoGA no longer holds the genes of its panel's version, or the marks could not be read.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas.signed_record import Unavailable
from ..schemas.signed_record_base import SnapshotGenePanel
from ..schemas.signed_record_known_pathogenic import EveryGeneReason
from ..schemas.signed_record_searches import SnapshotMarkedSearch, SnapshotMarkedSearches, SnapshotSearchGeneName
from .clickhouse_variant_records import Region
from .gene_names import matching_names
from .panel_use_audit import panel_version_genes
from .variant_query_common import _chromosome_filter_matches, _parse_interval_regions, _variant_overlaps_regions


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
    )


async def marked_search_genes(session: AsyncSession, marked: SnapshotMarkedSearches | Unavailable) -> MarkedGenes:
    """The genes of the small-variant searches among ``marked``, the searches marked for an analysis as
    its record freezes them."""
    if isinstance(marked, Unavailable):
        return MarkedGenes(every_gene="marks_not_read")
    searches = [search for search in marked.searches if search.kind == "small_variants"]
    if not searches:
        return MarkedGenes(every_gene="no_marked_search")
    panels = {(panel.panel_id, panel.version): panel for search in searches if (panel := search.inputs.panel)}
    genes = await panel_version_genes(session, panels) if panels else {}
    if missing := sorted(panels.keys() - genes.keys()):
        return MarkedGenes(every_gene="panel_not_held", panels_not_held=tuple(panels[key] for key in missing))
    typed = {gene.symbol for search in searches for name in search.inputs.gene_names for gene in name.genes}
    names = await matching_names(session, typed.union(*(symbols.values() for symbols in genes.values())))
    return MarkedGenes(
        searches=tuple(
            _searched_genes(
                search, genes[panel.panel_id, panel.version] if (panel := search.inputs.panel) else None, names
            )
            for search in searches
        )
    )
