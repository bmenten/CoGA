"""The signed record's section on the gene panels requested for an analysis (REQ-DIAG-018), and the live
report's part of the same: each panel at the version it has, who requested it and when, and what is not
read of its genes.

A marked search reads a gene when it covers the genome, a panel with that gene, or that gene by name
(``marked_search_genes.whole_gene_searches``): one limited to a place, one variant, a review tag or a
phenotype does not. A search keeps some variants of the genes it reads (by impact, frequency,
genotype): the section says a gene was searched with the search's filters, never that nothing is there.

It states facts and asks nothing: no sign-out waits for a panel to be searched (the owner's decision of
2026-12-23).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas.signed_record_base import Unavailable
from ..schemas.signed_record_requested_panels import (
    SnapshotPanelMemberCoverage,
    SnapshotPanelSearches,
    SnapshotRequestedPanel,
    SnapshotRequestedPanels,
)
from ..schemas.signed_record_searches import MarkedSearchKind, SnapshotMarkedSearches
from .analysis_gene_panel import AnalysisGenePanel, load_requested_panels
from .clickhouse_variant_records import Region
from .family_metadata_context import FamilyMetadataContext
from .gene_coverage import _Coverage, _read_coverage, names_read_under
from .marked_search_genes import WholeGeneSearches, whole_gene_searches
from .panel_catalog import _fetch_panel_regions
from .panel_gene_regions import _resolve_gene_regions

MARKS_NOT_READ = Unavailable(
    unavailable="The marked searches could not be read, so which of them read the requested panels is not known."
)


async def _gene_loci(
    session: AsyncSession, panels: Sequence[AnalysisGenePanel], assembly_id: str | None
) -> Mapping[str, list[Region]]:
    """Where the panels' genes lie in the assembly, by the gene as its panel stores it: the loci a search
    of the panel reads, those stored with it and those of the gene reference, which holds a gene stored
    by a former symbol under its present one (``kept_names``)."""
    if assembly_id is None:
        return {}
    symbols = {gene: symbol for panel in panels for gene, symbol in panel.symbols.items()}
    stored = await _fetch_panel_regions(session, [panel.panel_id for panel in panels])
    resolved = await _resolve_gene_regions(session, list(symbols), stated_symbols=symbols)
    kept = resolved.kept_names()
    stored_as: defaultdict[str, list[str]] = defaultdict(list)
    for gene in symbols:
        stored_as[kept.get(gene.upper(), gene)].append(gene)
    loci: defaultdict[str, list[Region]] = defaultdict(list)
    for row in (row for rows in stored.values() for row in rows):
        if row["assembly_id"] == assembly_id:
            loci[row["gene"]].append(Region(chr=row["chr"], start=int(row["start"]), end=int(row["end"])))
    for region in resolved.regions:
        if region.assembly_id == assembly_id:
            for gene in stored_as[region.gene]:
                loci[gene].append(Region(chr=region.chr, start=region.start, end=region.end))
    return loci


def _symbols_of(panel: AnalysisGenePanel, genes: Collection[str]) -> list[str]:
    return sorted({panel.symbols[gene] for gene in genes})


def _panel_searches(
    panel: AnalysisGenePanel, kind: MarkedSearchKind, searches: WholeGeneSearches, loci: Mapping[str, list[Region]]
) -> SnapshotPanelSearches:
    names: list[str] = []
    read: set[str] = set()
    for search, searched in searches.searches:
        if search.kind != kind:
            continue
        genes = {
            gene for gene, symbol in panel.symbols.items() if searched.reads_gene({gene, symbol}, loci.get(gene, []))
        }
        if genes:
            names.append(search.name)
            read |= genes
    return SnapshotPanelSearches(
        searches=names, genes_not_read=_symbols_of(panel, panel.symbols.keys() - read) if names else []
    )


def _panel_coverage(panel: AnalysisGenePanel, coverage: _Coverage) -> list[SnapshotPanelMemberCoverage]:
    return [
        SnapshotPanelMemberCoverage(
            sample=sample.sample,
            partly=[gene for gene in panel.gene_symbols if coverage.status(sample, gene) == "partly"],
            not_assessed=[gene for gene in panel.gene_symbols if coverage.status(sample, gene) == "not_assessed"],
        )
        for sample in coverage.samples
    ]


async def requested_panels_read(
    session: AsyncSession, context: FamilyMetadataContext, marked: SnapshotMarkedSearches | Unavailable
) -> SnapshotRequestedPanels | Unavailable:
    """The panels requested for the analysis ``context.scope`` names, read against ``marked``, the
    searches marked for it."""
    panels = await load_requested_panels(
        session,
        family_uuid=context.family_uuid,
        metadata=context.family_metadata,
        analysis=context.scope.review_analysis,
    )
    if not panels:
        return SnapshotRequestedPanels(panels=[], searches_not_told=[], without_depth=[])
    if isinstance(marked, Unavailable):
        return MARKS_NOT_READ
    searches = await whole_gene_searches(session, marked)
    loci = await _gene_loci(session, panels, context.assembly_id)
    genes = await names_read_under(session, {gene for panel in panels for gene in panel.gene_symbols})
    coverage = await _read_coverage(session, context, context.scope, genes)
    return SnapshotRequestedPanels(
        panels=[
            SnapshotRequestedPanel(
                **panel.frozen(),
                set_by=panel.set_by,
                set_at=panel.set_at.isoformat(),
                genes_without_coordinates=_symbols_of(panel, [gene for gene in panel.symbols if gene not in loci]),
                small_variants=_panel_searches(panel, "small_variants", searches, loci),
                structural_variants=_panel_searches(panel, "structural_variants", searches, loci),
                coverage=_panel_coverage(panel, coverage),
            )
            for panel in panels
        ],
        searches_not_told=list(searches.not_told),
        without_depth=coverage.without_depth,
    )
