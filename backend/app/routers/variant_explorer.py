"""Global Small Variant Explorer endpoints.

A variant-centric, cross-project aggregation view over small variants. See
``app/services/variant_explorer_service.py`` for the aggregation strategy.
"""

from dataclasses import dataclass, replace
from typing import Annotated, List

from fastapi import APIRouter, Depends, Path, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.csv_export import (
    EXPORT_PENDING_FAMILIES_HEADER,
    csv_stream,
    export_response_headers,
    with_fixed_column,
)
from ..core.postgres import get_postgres_session
from ..dependencies import get_current_user
from ..schemas import (
    ExplorerFrequencyOut,
    ExplorerGenePageOut,
    ExplorerTranscriptPageOut,
    GeneNameNoteOut,
    GlobalVariantPageOut,
    GlobalVariantRowOut,
    SmallVariantTagDefinitionOut,
    VariantCarriersOut,
    VariantExplorerAssemblyOut,
)
from ..services.access_control import CurrentUser, has_superuser_rights
from ..services.gene_names import GENE_NAMES_COLUMN, gene_names_cell, read_search_genes
from ..services.small_variant_review_tags import list_small_variant_tag_definitions
from ..services.variant_explorer_carriers import _accessible_project_rows
from ..services.variant_explorer_service import (
    GlobalVariantFilters,
    export_global_small_variants,
    get_variant_carriers,
    list_explorer_assemblies,
    list_explorer_samples,
    search_global_small_variants,
)
from ..services.variant_explorer_views import (
    explorer_frequency_view,
    explorer_gene_view,
    explorer_transcript_view,
)
from .query_params import FiniteThreshold

router = APIRouter(prefix="/variant-explorer", tags=["variant-explorer"])

_GENOTYPE_MODES = {"het", "hom", "het_hom"}


def _parse_sample_genotype_filters(values: List[str]) -> list[tuple[str, str]]:
    """Parse ``sampleId:mode`` query values into (sample, mode) pairs."""

    parsed: list[tuple[str, str]] = []
    for entry in values:
        text_value = str(entry or "").strip()
        if not text_value:
            continue
        # A sample id may itself contain ":" (LAB:1), so the text after the last ":" is
        # the mode only when it is one; otherwise the whole value is the sample id.
        sample, separator, mode = text_value.rpartition(":")
        mode = mode.strip().lower()
        if not separator or (mode and mode not in _GENOTYPE_MODES):
            sample, mode = text_value, "het_hom"
        sample = sample.strip()
        mode = mode or "het_hom"
        if not sample:
            continue
        parsed.append((sample, mode))
    return parsed


@router.get("/assemblies", response_model=List[VariantExplorerAssemblyOut])
async def list_assemblies(
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> List[VariantExplorerAssemblyOut]:
    return await list_explorer_assemblies(session, user)


@router.get("/samples", response_model=List[str])
async def list_samples(
    assembly_id: str | None = None,
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=50, ge=1, le=500),
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> List[str]:
    return await list_explorer_samples(session, user, assembly_id=assembly_id, q=q, limit=limit)


@router.get("/small-variant-tags", response_model=List[SmallVariantTagDefinitionOut])
async def list_explorer_tag_definitions(
    include_inactive: bool = False,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> List[SmallVariantTagDefinitionOut]:
    if has_superuser_rights(user):
        return await list_small_variant_tag_definitions(
            session,
            family_uuid="",
            project_ids=[],
            include_all_project_tags=True,
            include_inactive=include_inactive,
        )
    rows = await _accessible_project_rows(session, user)
    project_ids = sorted({row["project_id"] for row in rows})
    return await list_small_variant_tag_definitions(
        session, family_uuid="", project_ids=project_ids, include_inactive=include_inactive
    )


async def _build_global_variant_filters(
    chr: str | None = None,
    start: int | None = None,
    end: int | None = None,
    type: str | None = None,
    gene: str | None = None,
    panel_id: str | None = None,
    impact: List[str] = Query(default_factory=list),
    effect: List[str] = Query(default_factory=list),
    clinvar: List[str] = Query(default_factory=list),
    exclude_clinvar: List[str] = Query(default_factory=list, alias="exclude_clinvar"),
    rsid: str | None = None,
    hgvsc: str | None = None,
    hgvsp: str | None = None,
    canonical_only: bool = False,
    mane_only: bool = False,
    lof_only: bool = False,
    max_gnomad_af: FiniteThreshold = None,
    max_gnomad_exomes_af: FiniteThreshold = None,
    max_gnomad_genomes_af: FiniteThreshold = None,
    max_gnomad_popmax_af: FiniteThreshold = None,
    max_topmed_af: FiniteThreshold = None,
    max_gnomad_ac: int | None = None,
    max_gnomad_hom_count: int | None = None,
    max_gnomad_hemi_count: int | None = None,
    clinvar_pathogenic_override: bool = False,
    min_cadd: FiniteThreshold = None,
    min_revel: FiniteThreshold = None,
    min_spliceai: FiniteThreshold = None,
    keep_spliceai: FiniteThreshold = None,
    sift: str | None = None,
    polyphen: str | None = None,
    classification: List[str] = Query(default_factory=list),
    review_tag: List[str] = Query(default_factory=list, alias="review_tag"),
    include_imputed: bool = False,
    sample_gt: List[str] = Query(default_factory=list, alias="sample_gt"),
    min_total_samples: Annotated[int | None, Query(ge=1)] = None,
    max_total_samples: Annotated[int | None, Query(ge=1)] = None,
    gnomad_af_class: str | None = None,
) -> GlobalVariantFilters:
    """Parse the shared small-variant filter query params into a filter object.

    Used by both the paginated listing and the CSV export so they stay in sync. The panel
    is read by the search, for its assembly, as the family page reads it.
    """

    return GlobalVariantFilters(
        chromosome=chr,
        start=start,
        end=end,
        variant_type=type,
        gene=gene,
        panel_id=panel_id,
        impacts=impact,
        effects=effect,
        clinvar=clinvar,
        exclude_clinvar=exclude_clinvar,
        rsid=rsid,
        hgvsc=hgvsc,
        hgvsp=hgvsp,
        canonical_only=canonical_only,
        mane_only=mane_only,
        lof_only=lof_only,
        max_gnomad_af=max_gnomad_af,
        max_gnomad_exomes_af=max_gnomad_exomes_af,
        max_gnomad_genomes_af=max_gnomad_genomes_af,
        max_gnomad_popmax_af=max_gnomad_popmax_af,
        max_topmed_af=max_topmed_af,
        max_gnomad_ac=max_gnomad_ac,
        max_gnomad_hom_count=max_gnomad_hom_count,
        max_gnomad_hemi_count=max_gnomad_hemi_count,
        clinvar_pathogenic_override=clinvar_pathogenic_override,
        min_cadd=min_cadd,
        min_revel=min_revel,
        min_spliceai=min_spliceai,
        keep_spliceai=keep_spliceai,
        sift=sift,
        polyphen=polyphen,
        classifications=classification,
        review_tags=review_tag,
        include_imputed=include_imputed,
        sample_genotype_filters=_parse_sample_genotype_filters(sample_gt),
        min_total_samples=min_total_samples,
        max_total_samples=max_total_samples,
        gnomad_af_class=gnomad_af_class,
    )


@dataclass(frozen=True, slots=True)
class _ExplorerSearch:
    """An Explorer request's filters, its genes by every name they are searched by, and what to say
    of the names typed."""

    filters: GlobalVariantFilters
    gene_name_notes: list[GeneNameNoteOut]


async def _explorer_search(
    filters: GlobalVariantFilters = Depends(_build_global_variant_filters),
    session: AsyncSession = Depends(get_postgres_session),
    _user: CurrentUser = Depends(get_current_user),
) -> _ExplorerSearch:
    """The filters of every list, view and export, with the gene names read by the one rule."""
    genes = await read_search_genes(session, gene=filters.gene)
    return _ExplorerSearch(filters=replace(filters, gene=genes.gene), gene_name_notes=genes.notes)


@router.get("/small-variants", response_model=GlobalVariantPageOut)
async def list_global_small_variants(
    assembly_id: str | None = None,
    cursor: str | None = Query(default=None),
    page_size: int = Query(default=50, ge=1, le=200),
    sort: str = "total_samples",
    order: str = "desc",
    search: _ExplorerSearch = Depends(_explorer_search),
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> GlobalVariantPageOut:
    page = await search_global_small_variants(
        session,
        user=user,
        filters=search.filters,
        assembly_id=assembly_id,
        cursor=cursor,
        page_size=page_size,
        sort=sort,
        order=order,
    )
    page.gene_name_notes = search.gene_name_notes
    return page


@router.get("/small-variants/genes", response_model=ExplorerGenePageOut)
async def list_explorer_genes(
    assembly_id: str | None = None,
    sort: str = "variants",
    order: str = "desc",
    offset: int = Query(default=0, ge=0),
    page_size: int = Query(default=100, ge=1, le=500),
    search: _ExplorerSearch = Depends(_explorer_search),
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> ExplorerGenePageOut:
    """The gene view: one row per gene the filtered variants' annotations name."""
    page = await explorer_gene_view(
        session,
        user=user,
        filters=search.filters,
        assembly_id=assembly_id,
        sort=sort,
        order=order,
        offset=offset,
        page_size=page_size,
    )
    page.gene_name_notes = search.gene_name_notes
    return page


@router.get("/small-variants/transcripts", response_model=ExplorerTranscriptPageOut)
async def list_explorer_transcripts(
    assembly_id: str | None = None,
    transcripts: str = "all",
    sort: str = "variants",
    order: str = "desc",
    offset: int = Query(default=0, ge=0),
    page_size: int = Query(default=100, ge=1, le=500),
    search: _ExplorerSearch = Depends(_explorer_search),
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> ExplorerTranscriptPageOut:
    """The transcript view: one row per transcript the filtered variants' annotations name
    (``transcripts``: all, mane or canonical)."""
    page = await explorer_transcript_view(
        session,
        user=user,
        filters=search.filters,
        assembly_id=assembly_id,
        transcripts=transcripts,
        sort=sort,
        order=order,
        offset=offset,
        page_size=page_size,
    )
    page.gene_name_notes = search.gene_name_notes
    return page


@router.get("/small-variants/frequency", response_model=ExplorerFrequencyOut)
async def list_explorer_frequency(
    assembly_id: str | None = None,
    search: _ExplorerSearch = Depends(_explorer_search),
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> ExplorerFrequencyOut:
    """The cohort-frequency view: the filtered variants by carrier class and gnomAD
    frequency class."""
    page = await explorer_frequency_view(session, user=user, filters=search.filters, assembly_id=assembly_id)
    page.gene_name_notes = search.gene_name_notes
    return page


# CSV column order for the variant export. Mirrors the on-screen table plus the
# extra annotation fields that don't fit in the UI.
_EXPORT_COLUMNS: list[tuple[str, str]] = [
    ("chr", "Chromosome"),
    ("pos", "Position"),
    ("ref", "Ref"),
    ("alt", "Alt"),
    ("variant_id", "Variant ID"),
    ("rsid", "rsID"),
    ("type", "Type"),
    ("gene", "Gene"),
    ("gene_symbols", "Gene symbols"),
    ("impact", "Impact"),
    ("consequence", "Consequence"),
    ("effects", "Effects"),
    ("hgvsc", "HGVSc"),
    ("hgvsp", "HGVSp"),
    ("clinvar", "ClinVar"),
    # The class the row shows (the most severe of its reviews, of those the class filter asks
    # for), the classification text of the review that shows it, as written, then the more severe
    # class another review shows.
    ("classification", "Classification"),
    ("classification_text", "Classification text"),
    ("more_severe_classification", "More severe classification"),
    ("tags", "Tags"),
    ("total_samples", "Total samples"),
    ("het_samples", "Het"),
    ("hom_samples", "Hom"),
    ("total_families", "Families"),
    ("last_seen", "Last reviewed"),
]


def _export_cell(row: GlobalVariantRowOut, field: str) -> str:
    value = getattr(row, field, None)
    if value is None:
        return ""
    if isinstance(value, list):
        return "; ".join(str(item) for item in value)
    return str(value)


@router.get("/small-variants/export")
async def export_global_small_variants_csv(
    assembly_id: str | None = None,
    sort: str = "total_samples",
    order: str = "desc",
    search: _ExplorerSearch = Depends(_explorer_search),
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> StreamingResponse:
    """Download the filtered variants (with annotation data) as a CSV file.

    Up to the export cap (50,000 rows). A larger result is not cut silently: the file
    name says TRUNCATED and the X-CoGA-Export-* headers report it, as for the family
    exports. So is a result whose tag or classification filter matched more variants than
    the search takes (X-CoGA-Export-Truncated-Reason: review-filter-limit), which can
    miss matches however few rows it holds.
    """

    export = await export_global_small_variants(
        session,
        user=user,
        filters=search.filters,
        assembly_id=assembly_id,
        sort=sort,
        order=order,
    )

    headers = export_response_headers(
        f"variant-explorer-{export.assembly_name or 'export'}",
        rows=len(export.rows),
        truncated=export.truncated,
        limit=export.limit,
        reason=export.truncated_reason,
    )
    headers[EXPORT_PENDING_FAMILIES_HEADER] = str(export.pending_families)
    columns, cell = with_fixed_column(
        _EXPORT_COLUMNS, _export_cell, GENE_NAMES_COLUMN, gene_names_cell(search.gene_name_notes)
    )
    return StreamingResponse(
        csv_stream(columns, export.rows, cell),
        media_type="text/csv",
        headers=headers,
    )


@router.get("/small-variants/{variant_key}/carriers", response_model=VariantCarriersOut)
async def list_variant_carriers(
    variant_key: int = Path(..., ge=0, le=(1 << 64) - 1),
    assembly_id: str | None = None,
    genotype: str | None = None,
    include_imputed: bool = False,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> VariantCarriersOut:
    return await get_variant_carriers(
        session,
        user=user,
        variant_key=variant_key,
        assembly_id=assembly_id,
        genotype=genotype,
        include_imputed=include_imputed,
    )
