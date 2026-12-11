"""Monogenic NIPT target-region resolution, on-target coverage summaries, and diagnostic gene-panel selection."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import require_uuid
from .access_control import CurrentUser
from .analysis_gene_panel import (
    AnalysisGenePanel,
    load_analysis_gene_panel,
    panel_gene_symbols,
    set_analysis_gene_panel,
)
from .clickhouse_family_panels import _fetch_panel_constraints
from .clickhouse_interval_tracks import fetch_interval_track_rows
from .coverage_read_depth import (
    COVERAGE_TRACK_TYPE,
    SampleCoverageTracks,
    coverage_tracks_by_sample,
    not_read_as_depth_note,
)
from .data_scope import normalize_chromosome
from .family_metadata_context import FamilyMetadataContext
from .family_package_records import analysis_label
from .nipt_coverage import (
    DEFAULT_MIN_DEPTH,
    CoverageInterval,
    NiptCoverageSummary,
    TargetRegion,
    summarize_on_target_coverage,
)
from .nipt_loading import _load_target_rows, _resolve_family_trio_context, _resolve_trio_and_context
from .nipt_target_coverage import CRITICAL_MEAN_DEPTH, summarize_target_coverage
from .nipt_views import NiptCoverageResult, NiptGeneTargets, nipt_analysis_key, roi_target_region
from .panel_use_audit import record_family_panel_use
from .variant_query_common import _split_gene_terms

async def _fetch_labeled_gene_regions(
    session: AsyncSession, *, terms: list[str], assembly_id: str | None
) -> list[TargetRegion]:
    """Resolve gene symbols/ids to regions labelled by the gene symbol."""
    cleaned = [str(term).strip() for term in terms if str(term).strip()]
    if not cleaned:
        return []
    # One text[] parameter, not one per term (an expanding IN): asyncpg takes at most 32,767
    # per statement, and a gene list names any number of genes.
    clauses = ["(upper(hgnc_symbol) = ANY(CAST(:terms AS text[])) OR upper(gene_id) = ANY(CAST(:terms AS text[])))"]
    params: dict = {"terms": [term.upper() for term in cleaned]}
    if assembly_id:
        clauses.append("assembly_id = CAST(:assembly_id AS uuid)")
        params["assembly_id"] = assembly_id
    result = await session.execute(
        text(
            f"""
            SELECT hgnc_symbol, chr, start, "end" AS end
            FROM genes
            WHERE {' AND '.join(clauses)}
            """
        ),
        params,
    )
    regions: list[TargetRegion] = []
    for row in result.mappings().all():
        chrom = normalize_chromosome(str(row["chr"]))
        start, end = int(row["start"]), int(row["end"])
        regions.append(
            TargetRegion(
                label=str(row["hgnc_symbol"] or f"{chrom}:{start}-{end}"),
                chrom=chrom,
                start=start,
                end=end,
            )
        )
    return regions


async def _resolve_nipt_target_regions(
    session: AsyncSession,
    *,
    family,
    context: FamilyMetadataContext,
    gene: str | None,
    panel_id: str | None,
) -> list[TargetRegion]:
    """Target = a gene query, a panel, or (fallback) the family ROI.

    Gene-derived regions (from a gene query or a panel's genes) are labelled by
    their gene symbol; a panel's explicit regions are labelled by coordinates.
    """
    regions: list[TargetRegion] = []
    gene_terms: list[str] = list(_split_gene_terms(gene)) if gene else []
    if panel_id:
        panel_genes, panel_regions = await _panel_genes_and_regions(session, context, panel_id)
        gene_terms.extend(panel_genes)
        regions.extend(panel_regions)
    if gene_terms:
        regions.extend(
            await _fetch_labeled_gene_regions(
                session, terms=gene_terms, assembly_id=context.assembly_id
            )
        )
    if not regions and family.roi is not None:
        roi = family.roi
        regions.append(
            roi_target_region(query=roi.query, label=roi.label, chrom=roi.chr, start=roi.start, end=roi.end)
        )
    return regions


async def _panel_genes_and_regions(
    session: AsyncSession, context: FamilyMetadataContext, panel_id: str
) -> tuple[list[str], list[TargetRegion]]:
    """A panel's genes, and its explicit regions on the family's assembly labelled by their
    coordinates."""
    constraints = await _fetch_panel_constraints(session, panel_id, assembly_id=context.assembly_id)
    regions = []
    for region in constraints.regions:
        chrom = normalize_chromosome(region.chr)
        regions.append(
            TargetRegion(label=f"{chrom}:{region.start}-{region.end}", chrom=chrom, start=region.start, end=region.end)
        )
    return list(constraints.genes), regions


async def nipt_panel_target_regions(
    session: AsyncSession, context: FamilyMetadataContext, panel_id: str
) -> list[TargetRegion]:
    """The coverage check's target regions of a gene panel: its genes' loci, labelled by their
    symbols, and its explicit regions (as ``get_family_nipt_coverage`` reads a panel)."""
    genes, regions = await _panel_genes_and_regions(session, context, panel_id)
    if genes:
        regions.extend(await _fetch_labeled_gene_regions(session, terms=genes, assembly_id=context.assembly_id))
    return regions


async def _coverage_tracks_over(
    session: AsyncSession,
    context: FamilyMetadataContext,
    sample_id: str,
    target_regions: list[TargetRegion],
) -> tuple[SampleCoverageTracks | None, list[str]]:
    """The sample's coverage tracks on the target regions' chromosomes, and a note for each of
    them that is not read as depth, with the reason (``not_read_as_depth_note``); (None, [])
    without a region or a track."""
    sample_uuid = context.sample_name_to_uuid.get(sample_id)
    if not sample_uuid or not context.assembly_name or not target_regions:
        return None, []
    tracks = (
        await coverage_tracks_by_sample(
            session,
            assembly_name=context.assembly_name,
            family_uuid=context.family_uuid,
            sample_uuid_to_name={sample_uuid: sample_id},
            chromosomes=sorted({region.chrom for region in target_regions}),
        )
    ).get(sample_id)
    if tracks is None:
        return None, []
    notes = [
        not_read_as_depth_note(sample_id, track_source, content)
        for track_source, content in tracks.not_read_as_depth()
    ]
    return tracks, notes


async def nipt_coverage_notes(
    session: AsyncSession,
    context: FamilyMetadataContext,
    sample_id: str,
    target_regions: list[TargetRegion],
) -> list[str]:
    """The notes of the coverage check over ``sample_id``'s coverage tracks for
    ``target_regions``, word for word as the NIPT page shows them (``get_family_nipt_coverage``,
    from the same code): the signed record freezes them. The check's coverage itself
    is not read."""
    _tracks, notes = await _coverage_tracks_over(session, context, sample_id, target_regions)
    return notes


async def _load_coverage_intervals(
    session: AsyncSession,
    context: FamilyMetadataContext,
    sample_id: str,
    target_regions: list[TargetRegion],
) -> tuple[list[CoverageInterval], list[str]]:
    """The sample's coverage on the target regions' chromosomes, from its one coverage track
    whose values are read depth: a coverage BED declared as read depth, or a depth
    track stored as read (``coverage_read_depth``). WisecondorX's and QDNAseq's bins and
    HiFiCNV's normalised depth are log2 ratios: merged with the BED's depths they would pull
    its median down, and their rows over a region count its bases again, which can hide an
    uncovered stretch from the completeness check. A coverage BED that does not declare what
    it holds is of unknown kind, and is not read as depth either. Without a depth
    track, [], which reads as no coverage.

    With the intervals, a note for each of the sample's coverage tracks there that is not
    read as depth, with the reason (``not_read_as_depth_note``): the check shows them, so a
    region without coverage says why."""
    tracks, notes = await _coverage_tracks_over(session, context, sample_id, target_regions)
    source = tracks.depth_source if tracks is not None else None
    # Tracks are only read for a sample with a uuid, on an assembly (_coverage_tracks_over).
    sample_uuid = context.sample_name_to_uuid.get(sample_id)
    if source is None or not sample_uuid or not context.assembly_name:
        return [], notes
    rows = await fetch_interval_track_rows(
        context.assembly_name,
        sample_uuid=sample_uuid,
        family_uuid=context.family_uuid,
        track_type=COVERAGE_TRACK_TYPE,
        chromosomes=sorted({region.chrom for region in target_regions}),
        source=source,
    )
    intervals: list[CoverageInterval] = []
    for row in rows:
        value = row.get("value")
        if value is None:
            continue
        intervals.append(
            CoverageInterval(
                chrom=normalize_chromosome(str(row["chr"])),
                start=int(row["start"]),
                end=int(row["end"]),
                value=float(value),
            )
        )
    return intervals, notes


async def get_family_nipt_coverage(
    session: AsyncSession,
    *,
    family_id: str,
    user: CurrentUser,
    project_id: str | None = None,
    gene: str | None = None,
    panel_id: str | None = None,
    min_depth: float = DEFAULT_MIN_DEPTH,
    all_genes: bool = False,
    thin_below: float | None = None,
    analysis: str | None = None,
) -> NiptCoverageResult:
    family, trio, context = await _resolve_family_trio_context(
        session, family_id=family_id, user=user, project_id=project_id, analysis=analysis
    )
    # A panel the coverage is read for goes on the family's clinical audit trail (REQ-CARR-003).
    await record_family_panel_use(
        session, context=context, panel_id=panel_id, user=user, search="nipt_coverage"
    )
    target_rows = await _load_target_rows(context, trio, trio.cfdna_sample_id, with_metadata=True)
    if target_rows:
        # The capture targets themselves: the panel's or the queried genes', else all.
        genes: list[str] = list(_split_gene_terms(gene)) if gene else []
        if panel_id:
            # By symbol, as the targets are named and the record reads the panel: an Ensembl
            # gene id is never listed as a gene without a target beside its own symbol.
            symbols = await panel_gene_symbols(session, require_uuid(panel_id, "Invalid panel id"))
            genes.extend(symbols or ())
        filtered = bool(panel_id or (gene and gene.strip()))
        return NiptCoverageResult(
            regions=NiptCoverageSummary(overall_median_on_target=None, target_region_count=0, min_depth=min_depth),
            targets=summarize_target_coverage(
                target_rows,
                genes=genes if filtered else None,
                include_passing=all_genes,
                fetal_read_depth=thin_below,
            ),
        )
    target_regions = await _resolve_nipt_target_regions(
        session, family=family, context=context, gene=gene, panel_id=panel_id
    )
    coverage, notes = await _load_coverage_intervals(
        session, context, trio.cfdna_sample_id, target_regions
    )
    return NiptCoverageResult(
        regions=summarize_on_target_coverage(target_regions, coverage, min_depth=min_depth),
        notes=notes,
    )


async def get_family_nipt_diagnostic_panel(
    session: AsyncSession,
    *,
    family_id: str,
    user: CurrentUser,
    project_id: str | None = None,
    analysis: str | None = None,
) -> tuple[str, AnalysisGenePanel | None]:
    """The monogenic NIPT's analysis key and its diagnostic gene panel (REQ-NIPT-019), None when
    it has none."""
    trio, context, _assay_key = await _resolve_trio_and_context(
        session, family_id=family_id, user=user, project_id=project_id, analysis=analysis
    )
    key = nipt_analysis_key(trio)
    return key, await load_analysis_gene_panel(session, family_uuid=context.family_uuid, analysis=key)


async def set_family_nipt_diagnostic_panel(
    session: AsyncSession,
    *,
    family_id: str,
    user: CurrentUser,
    panel_id: str | None,
    project_id: str | None = None,
    analysis: str | None = None,
) -> tuple[str, AnalysisGenePanel | None]:
    """Set or clear the monogenic NIPT's diagnostic gene panel, on the family's clinical audit
    trail (``analysis_gene_panel.set_analysis_gene_panel``). A reader of the family is refused
    by the family's checkpoint, as every change is."""
    trio, context, _assay_key = await _resolve_trio_and_context(
        session, family_id=family_id, user=user, project_id=project_id, analysis=analysis
    )
    key = nipt_analysis_key(trio)
    panel = await set_analysis_gene_panel(
        session,
        family_uuid=context.family_uuid,
        family_identifier=context.family_id,
        analysis=key,
        analysis_label=analysis_label(key) or "monogenic NIPT",
        panel_id=panel_id,
        user=user,
    )
    return key, panel


async def get_family_nipt_gene_targets(
    session: AsyncSession,
    *,
    family_id: str,
    user: CurrentUser,
    gene: str,
    project_id: str | None = None,
    analysis: str | None = None,
) -> NiptGeneTargets:
    """One gene's targets with their depth, for the coverage page; none without a target
    table, or for a gene the panel does not capture."""
    _family, trio, context = await _resolve_family_trio_context(
        session, family_id=family_id, user=user, project_id=project_id, analysis=analysis
    )
    # This gene's rows alone: a panel's table holds tens of thousands of targets.
    target_rows = await _load_target_rows(
        context, trio, trio.cfdna_sample_id, with_metadata=True, genes=[gene.strip()]
    )
    rows = sorted(target_rows, key=lambda row: (row.chrom, row.start, row.end))
    return NiptGeneTargets(gene=gene.strip(), critical_mean_depth=CRITICAL_MEAN_DEPTH, rows=rows)
