"""Monogenic NIPT target-region resolution, on-target coverage summaries, and diagnostic gene-panel selection."""

from __future__ import annotations

from collections.abc import Collection, Iterable

from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import require_uuid
from ..schemas import GeneNameNoteOut
from .access_control import CurrentUser
from .analysis_gene_panel import (
    AnalysisGenePanel,
    captured_panel_genes,
    load_analysis_gene_panel,
    panel_gene_symbols,
    set_analysis_gene_panel,
)
from .clickhouse_family_panels import (
    GeneLocus,
    _fetch_gene_loci_for_terms,
    _fetch_panel_constraints,
    not_located_note,
)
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
from .gene_names import ReadGeneName, SearchGenes, read_search_genes
from .nipt_coverage import (
    DEFAULT_MIN_DEPTH,
    CoverageInterval,
    NiptCoverageSummary,
    TargetRegion,
    summarize_on_target_coverage,
)
from .nipt_loading import _load_target_rows, _resolve_family_trio_context, _resolve_trio_and_context
from .nipt_target_coverage import CRITICAL_MEAN_DEPTH, summarize_target_coverage
from .nipt_views import NiptCoverageResult, NiptGeneTargets, indication_target_regions, nipt_analysis_key
from .panel_use_audit import record_family_panel_use

async def _fetch_labeled_gene_regions(
    session: AsyncSession, *, terms: list[str], assembly_id: str | None
) -> list[TargetRegion]:
    """The loci of the genes the terms name, labelled by the gene's symbol."""
    return _labeled_regions(await _fetch_gene_loci_for_terms(session, terms=terms, assembly_id=assembly_id))


def _labeled_regions(loci: Iterable[GeneLocus]) -> list[TargetRegion]:
    return [
        TargetRegion(
            label=locus.symbol,
            chrom=normalize_chromosome(locus.region.chr),
            start=locus.region.start,
            end=locus.region.end,
        )
        for locus in loci
    ]


async def _resolve_nipt_target_regions(
    session: AsyncSession,
    *,
    family,
    context: FamilyMetadataContext,
    genes: SearchGenes,
    panel_id: str | None,
) -> tuple[list[TargetRegion], list[GeneNameNoteOut]]:
    """Target = a gene query, a panel, or (fallback) the regions of interest of the family's
    indications; with the line on the genes asked for that have no position in the assembly. A gene
    asked for without one is said so, never answered with the regions of interest.

    Gene-derived regions (from a gene query or a panel's genes) are labelled by
    their gene symbol; a panel's explicit regions are labelled by coordinates.
    """
    regions: list[TargetRegion] = []
    gene_terms = [term for read in genes.included for term in read.search_terms]
    if panel_id:
        panel_genes, panel_regions = await _panel_genes_and_regions(session, context, panel_id)
        gene_terms.extend(panel_genes)
        regions.extend(panel_regions)
    loci = await _fetch_gene_loci_for_terms(session, terms=gene_terms, assembly_id=context.assembly_id)
    regions.extend(_labeled_regions(loci))
    if not regions and not genes.included:
        regions = indication_target_regions(family.indications)
    return regions, not_located_note(genes, loci, "coverage is not read there.")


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
    names = await read_search_genes(session, gene=gene, accessions=True)
    if target_rows:
        # The capture targets themselves: the panel's or the queried genes', else all.
        captured = {row.gene.upper() for row in target_rows}
        genes = _captured_names(names.included, captured)
        if panel_id:
            # By symbol, as the targets are named and the record reads the panel: an Ensembl
            # gene id is never listed as a gene without a target beside its own symbol.
            symbols = await panel_gene_symbols(session, require_uuid(panel_id, "Invalid panel id"))
            genes.extend(await captured_panel_genes(session, symbols or (), captured))
        filtered = bool(panel_id or names.included)
        return NiptCoverageResult(
            regions=NiptCoverageSummary(overall_median_on_target=None, target_region_count=0, min_depth=min_depth),
            targets=summarize_target_coverage(
                target_rows,
                genes=genes if filtered else None,
                include_passing=all_genes,
                fetal_read_depth=thin_below,
            ),
            gene_name_notes=names.notes,
        )
    target_regions, not_located = await _resolve_nipt_target_regions(
        session, family=family, context=context, genes=names, panel_id=panel_id
    )
    coverage, notes = await _load_coverage_intervals(
        session, context, trio.cfdna_sample_id, target_regions
    )
    return NiptCoverageResult(
        regions=summarize_on_target_coverage(target_regions, coverage, min_depth=min_depth),
        notes=notes,
        gene_name_notes=[*names.notes, *not_located],
    )


def _captured_names(names: Iterable[ReadGeneName], captured: Collection[str]) -> list[str]:
    """The names the capture targets (``captured``, in capitals) give the genes asked for; a gene
    without a target by its present symbol, so the check lists it as one."""
    listed: list[str] = []
    for read in names:
        for symbol, held_under in read.names_by_gene:
            listed += [name for name in {read.name, *held_under} if name.upper() in captured] or [symbol]
    return listed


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
