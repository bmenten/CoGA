"""Which variants lie in the genes of the searches marked for an analysis (``marked_searches``): the one
rule for "covered by the marked searches".

A small-variant search reads the genes its filters leave it: those of its panel at the version the
mark holds, those its gene filter lists, a chromosome or a stretch of one, a list of intervals, less
the genes and the intervals it leaves out. Where several of these are set, all of them hold, as in the
search itself. Every other filter (impact, frequency, genotype, ...) keeps some variants of those genes
and narrows none. A variant is covered when one of the marked searches reads its place and its genes.

Every gene is covered when no small-variant search is marked, and when it cannot be told which genes
one read: CoGA no longer holds the genes of its panel's version, or the marks could not be read.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas.signed_record import Unavailable
from ..schemas.signed_record_base import SnapshotGenePanel
from ..schemas.signed_record_known_pathogenic import EveryGeneReason
from ..schemas.signed_record_searches import SnapshotMarkedSearch, SnapshotMarkedSearches
from .clickhouse_variant_records import Region
from .panel_use_audit import panel_version_genes
from .variant_query_common import _chromosome_filter_matches, _parse_interval_regions, _variant_overlaps_regions


def _in_capitals(names: Collection[str]) -> frozenset[str]:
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


def _searched_genes(search: SnapshotMarkedSearch, panel_genes: Mapping[str, str] | None) -> _SearchedGenes:
    """What ``search`` reads, ``panel_genes`` being those of its panel (``panel_version_genes``), None
    for a search without one."""
    values: dict[str, list[str]] = {parameter.name: parameter.values for parameter in search.filters}

    def one(name: str) -> str | None:
        return next(iter(values.get(name, ())), None)

    def regions(name: str) -> tuple[Region, ...]:
        return tuple(_parse_interval_regions("\n".join(values.get(name, ()))))

    start, end = one("start"), one("end")
    gene_lists = []
    if panel_genes is not None:
        gene_lists.append(_in_capitals([*panel_genes, *panel_genes.values()]))
    if "gene" in values:
        gene_lists.append(_in_capitals(values["gene"]))
    return _SearchedGenes(
        gene_lists=tuple(gene_lists),
        chromosome=one("chr"),
        start=int(start) if start else None,
        end=int(end) if end else None,
        intervals=regions("intervals"),
        left_out_genes=_in_capitals(values.get("exclude_gene", ())),
        left_out_intervals=regions("exclude_intervals"),
    )


async def marked_search_genes(session: AsyncSession, marked: SnapshotMarkedSearches | Unavailable) -> MarkedGenes:
    """The genes of the small-variant searches among ``marked``, the searches marked for an analysis as
    its record freezes them. One query, for the genes of their panels."""
    if isinstance(marked, Unavailable):
        return MarkedGenes(every_gene="marks_not_read")
    searches = [search for search in marked.searches if search.kind == "small_variants"]
    if not searches:
        return MarkedGenes(every_gene="no_marked_search")
    panels = {(panel.panel_id, panel.version): panel for search in searches if (panel := search.inputs.panel)}
    genes = await panel_version_genes(session, panels) if panels else {}
    if missing := sorted(panels.keys() - genes.keys()):
        return MarkedGenes(every_gene="panel_not_held", panels_not_held=tuple(panels[key] for key in missing))
    return MarkedGenes(
        searches=tuple(
            _searched_genes(search, genes[panel.panel_id, panel.version] if (panel := search.inputs.panel) else None)
            for search in searches
        )
    )
