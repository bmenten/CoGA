from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from functools import partial
from typing import Any, Sequence
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.csv_export import (
    TRUNCATED_BY_CANDIDATE_LIMIT,
    TRUNCATED_BY_ROW_LIMIT,
    TRUNCATED_BY_UNREAD_SVS,
)
from ..schemas import GeneNameNoteOut, VariantOut, VariantPage
from .family_metadata_context import FamilyMetadataContext
from .family_purpose import uncounted_families
from .family_variant_filters import SmallVariantQueryFilters, StructuralVariantQueryFilters
from .gene_names import read_search_genes
from .one_of_two_alleles import attach_one_of_two_alleles
from .sv_parent_evidence import with_parent_calls
from .sv_second_hit_pairs import attach_page_second_hits
from .sv_second_hit_partners import SecondHitReading, read_search_second_hits, resolve_sv_hit_genes
from .variant_list_sort import ListSort, SmallVariantSortColumn
from .variant_prioritization import RANK_BY_COMBINED_SCORE, RankBy
from .clickhouse_variant_queries import (
    _can_use_small_native_page,
    _can_use_structural_native_page,
    _clamp_small_variant_page,
    _page_offset,
    _selected_structural_samples,
)
from .small_variant_inheritance_pairs import _family_pedigree, _normalize_small_variant_inheritance
from .clickhouse_variant_records import PanelFilterConstraints
from .clickhouse_variant_storage import small_variant_data_version_being_written
from .clickhouse_family_shared import (
    _family_small_variant_data_version,
    MAX_VARIANT_PAGE_SIZE,
    _SV_NON_NATIVE_STRUCTURAL_CANDIDATE_CAP,
)
from .clickhouse_family_panels import read_structural_gene_filter
from .clickhouse_family_small_items import _resolve_small_variant_scope
from .clickhouse_family_small_pages import (
    _small_variants_candidate_page,
    _small_variants_native_page,
    _small_variants_track_page,
)
from .clickhouse_family_small_prioritized import _prioritized_small_variants_page
from .clickhouse_family_small_reads import (
    _family_has_small_variants,
    _family_has_structural_variants,
    _fetch_small_variant_summary,
    _fetch_structural_variant_summary,
)
from .clickhouse_family_sv_annotations import _structural_page_variants
from .clickhouse_family_sv_rarity import read_sv_rarity_keys
from .clickhouse_family_sv_search import (
    _fetch_structural_variant_rows,
    _prioritized_structural_variants_page,
    _structural_candidates,
)
from .compound_het_phase import FamilyPedigree
from .structural_variant_sql_filters import SvRarityKeys
from .variant_query_common import _COMPOUND_HET_INHERITANCE, _RECESSIVE_INHERITANCE


async def get_family_small_variants_page(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    page: int,
    page_size: int,
    chr: str | None = None,
    start: int | None = None,
    end: int | None = None,
    intervals: str | None = None,
    inheritance: str | None = None,
    expanded_carrier_screening: bool = False,
    ps: int | None = None,
    type: str | None = None,
    source: str | None = None,
    gene: str | None = None,
    transcript: str | None = None,
    impact: list[str] | None = None,
    effect: list[str] | None = None,
    clinvar: list[str] | None = None,
    exclude_clinvar: list[str] | None = None,
    clinvar_pathogenic_override: bool = False,
    clinvar_coga_release: date | None = None,
    exclude_gene: str | None = None,
    exclude_intervals: str | None = None,
    rsid: str | None = None,
    hgvsc: str | None = None,
    hgvsp: str | None = None,
    canonical_only: bool = False,
    mane_only: bool = False,
    lof_only: bool = False,
    max_gnomad_af: float | None = None,
    max_gnomad_exomes_af: float | None = None,
    max_gnomad_genomes_af: float | None = None,
    max_gnomad_popmax_af: float | None = None,
    max_topmed_af: float | None = None,
    max_gnomad_ac: int | None = None,
    max_gnomad_hom_count: int | None = None,
    max_gnomad_hemi_count: int | None = None,
    max_callset_families: int | None = None,
    min_cadd: float | None = None,
    min_revel: float | None = None,
    min_spliceai: float | None = None,
    keep_spliceai: float | None = None,
    sift: str | None = None,
    polyphen: str | None = None,
    panel_id: str | None = None,
    sample_filters: list[str] | None = None,
    pass_only: bool = False,
    review_classifications: list[str] | None = None,
    review_tags: list[str] | None = None,
    exclude_review_tags: list[str] | None = None,
    has_notes: bool = False,
    overlap: bool = False,
    require_sv_second_hit: bool = False,
    salient_only: bool = False,
    prioritize: bool = False,
    rank_by: RankBy = RANK_BY_COMBINED_SCORE,
    track_mode: bool = False,
    track_result_limit: int | None = None,
    count_only: bool = False,
    max_page_size: int = MAX_VARIANT_PAGE_SIZE,
    sort: ListSort[SmallVariantSortColumn] | None = None,
) -> VariantPage:
    # Defensive clamp for non-HTTP/internal callers; the routers also bound page_size.
    # Only the CSV export lifts it, to its own bounded cap.
    page_size = max(0, min(page_size, max_page_size))
    # ...and clamp page: the routers declare it as an unbounded `int`, so a huge page would
    # otherwise force a deep-OFFSET scan+skip on the native/track_mode list path. Done
    # before filters is built so filters.page is bounded everywhere it flows.
    page = _clamp_small_variant_page(page, page_size)
    # Every path of the search, the kept rankings' key included, reads the genes by all their names.
    genes = await read_search_genes(session, gene=gene, exclude_gene=exclude_gene)
    normalized_inheritance = _normalize_small_variant_inheritance(inheritance)
    filters = SmallVariantQueryFilters(
        page=page,
        page_size=page_size,
        chromosome=chr,
        start=start,
        end=end,
        intervals=intervals,
        inheritance=normalized_inheritance,
        expanded_carrier_screening=expanded_carrier_screening,
        phase_set=ps,
        variant_type=type,
        source=source,
        gene=genes.gene,
        transcript=transcript,
        impact=impact or [],
        effect=effect or [],
        clinvar=clinvar or [],
        exclude_clinvar=exclude_clinvar or [],
        clinvar_pathogenic_override=clinvar_pathogenic_override,
        clinvar_coga_release=clinvar_coga_release,
        exclude_gene=genes.exclude_gene,
        exclude_intervals=exclude_intervals,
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
        max_callset_families=max_callset_families,
        min_cadd=min_cadd,
        min_revel=min_revel,
        min_spliceai=min_spliceai,
        keep_spliceai=keep_spliceai,
        sift=sift,
        polyphen=polyphen,
        panel_id=panel_id,
        sample_filters=sample_filters or [],
        pass_only=pass_only,
        overlap=overlap,
        require_sv_second_hit=require_sv_second_hit,
        salient_only=salient_only,
        sort=sort,
    )
    if count_only:
        # Presence check only (family dashboard): probe the indexed family_guid
        # column with LIMIT 1 instead of the bounded filtered count + unfiltered
        # summary scan below. The dashboard only needs total > 0 to decide whether
        # to surface the small-variants workspace, so report a presence-bounded
        # total (0 or 1) and no rows.
        exists = await _family_has_small_variants(context)
        return VariantPage(total=1 if exists else 0, variants=[])
    # The family's SVs are read once, before the search: its pairs, its ranking, the genes an SV
    # hits (which every path of it reads off ``filters``) and its variants' badges all read these.
    second_hits = await read_search_second_hits(
        session, context, filters, ranked=prioritize and not track_mode
    )
    sv_second_hit_filter = resolve_sv_hit_genes(filters, second_hits)
    # Each of the search's subqueries (a panel's window join, the annotation and sample
    # subqueries) reads the family's rows apart from its main read, so a write landing between
    # two of them could make the answer miss a row. Every write of the family's small variants
    # moves its data version once done: a search during which it moved is run once more.
    search = partial(
        _search_family_small_variants,
        session,
        context=context,
        filters=filters,
        page=page,
        page_size=page_size,
        review_classifications=review_classifications,
        review_tags=review_tags,
        exclude_review_tags=exclude_review_tags,
        has_notes=has_notes,
        prioritize=prioritize,
        rank_by=rank_by,
        track_mode=track_mode,
        track_result_limit=track_result_limit,
        second_hits=second_hits,
    )
    before = await _family_small_variant_data_version(context)
    result = await search()
    # Read again when a write moved the version meanwhile; not while one runs, whose every
    # read gives a version of its own.
    if (
        before is not None
        and not small_variant_data_version_being_written(before)
        and await _family_small_variant_data_version(context) != before
    ):
        result = await search()
    result.gene_name_notes = genes.notes
    result.sv_second_hit_filter = sv_second_hit_filter
    # A page without a result says so as well: a pair with an SV may be missing from it.
    if second_hits is not None and second_hits.unavailable:
        result.sv_second_hit_unavailable = True
    if not track_mode:
        await attach_one_of_two_alleles(session, context=context, filters=filters, page=result)
    return result


async def _search_family_small_variants(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    page: int,
    page_size: int,
    review_classifications: list[str] | None,
    review_tags: list[str] | None,
    exclude_review_tags: list[str] | None,
    has_notes: bool,
    prioritize: bool,
    rank_by: RankBy,
    track_mode: bool,
    track_result_limit: int | None,
    second_hits: SecondHitReading | None,
) -> VariantPage:
    """The family page's search over ``filters``, by the path its view takes: the
    prioritised ranking (in the order ``rank_by`` asks for), a track's page, ClickHouse's
    own page, or the candidate read."""
    if filters.max_callset_families is not None:
        filters.uncounted_families = await uncounted_families(session)
    small_variant_summary = None if track_mode else await _fetch_small_variant_summary(context)
    scope = await _resolve_small_variant_scope(
        session,
        context,
        filters,
        review_classifications=review_classifications,
        review_tags=review_tags,
        exclude_review_tags=exclude_review_tags,
        has_notes=has_notes,
    )
    if scope is None:
        return VariantPage(
            total=0, variant_total=0, gene_total=0, variants=[], small_variant_summary=small_variant_summary
        )

    if prioritize and not track_mode:
        assert second_hits is not None  # read_search_second_hits(ranked=True)
        ranked = await _prioritized_small_variants_page(
            session,
            context=context,
            filters=filters,
            page=page,
            page_size=page_size,
            panel_constraints=scope.panel_constraints,
            review_variant_ids=scope.review_variant_ids,
            excluded_review_variant_ids=scope.excluded_review_variant_ids,
            include_review_filter_active=scope.include_review_filter_active,
            include_regions=scope.include_regions,
            exclude_regions=scope.exclude_regions,
            exclude_gene_regions=scope.exclude_gene_regions,
            exclude_gene_terms=scope.exclude_gene_terms,
            small_variant_summary=small_variant_summary,
            second_hits=second_hits,
            rank_by=rank_by,
        )
        ranked.ranked_by = rank_by
        return ranked
    if track_mode and track_result_limit is not None:
        return await _small_variants_track_page(
            session,
            context,
            filters,
            scope,
            page=page,
            page_size=page_size,
            track_result_limit=track_result_limit,
        )
    if _can_use_small_native_page(filters, track_mode=track_mode):
        return await _small_variants_native_page(
            session,
            context,
            filters,
            scope,
            page=page,
            page_size=page_size,
            small_variant_summary=small_variant_summary,
            second_hits=second_hits,
        )
    return await _small_variants_candidate_page(
        session,
        context,
        filters,
        scope,
        page=page,
        page_size=page_size,
        track_mode=track_mode,
        small_variant_summary=small_variant_summary,
        second_hits=second_hits,
    )


# The modes that keep a heterozygous variant for its pair alone: the grouped view lists it unpaired.
_PAIRED_VARIANTS_ONLY = frozenset({_COMPOUND_HET_INHERITANCE, _RECESSIVE_INHERITANCE})

# Hard cap on rows pulled into a single CSV export. Generous enough for any
# realistic filtered result set, but bounds memory/response size.
_MAX_SMALL_VARIANT_EXPORT_ROWS = 50_000


@dataclass(slots=True)
class VariantExport:
    """The rows of a CSV export and why, if at all, they are not the whole filtered result.

    A clinical export must never be silently partial: the caller names the file
    and tells the user when ``truncated`` is set. ``truncated_reason`` is
    ``TRUNCATED_BY_ROW_LIMIT`` when the result was cut at ``limit`` rows,
    ``TRUNCATED_BY_CANDIDATE_LIMIT`` when the search behind it read a capped candidate
    window (a match beyond it is missing however few rows the file has), and
    ``TRUNCATED_BY_UNREAD_SVS`` when a search that pairs could not read the family's SVs.
    """

    rows: list[VariantOut]
    truncated_reason: str | None
    limit: int
    # What the search read the typed gene names as, as the page says it.
    gene_name_notes: list[GeneNameNoteOut]
    # The family's SVs could not be read, so no row says which hit its gene.
    svs_not_read: bool = False

    @property
    def truncated(self) -> bool:
        return self.truncated_reason is not None


def _export_truncation(page: VariantPage, rows: Sequence[VariantOut], limit: int) -> str | None:
    """Why an export over ``page`` is incomplete, or None when it holds every match.

    The export's own row cap is not the only cut: a prioritised ranking covers only its
    candidate window (``ranking_truncated``), and compound-het / recessive pairing,
    expanded carrier screening and a Python-filtered SV search read a capped candidate
    window (``candidates_capped``). Either way a match can be missing from a file far
    below the row cap, so either marks the export truncated. The candidate reason wins:
    it says the file may lack matches anywhere, not only past row ``limit``.
    """

    if page.ranking_truncated or page.candidates_capped:
        return TRUNCATED_BY_CANDIDATE_LIMIT
    if len(rows) > limit:
        return TRUNCATED_BY_ROW_LIMIT
    return None


async def export_family_small_variants(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    limit: int = _MAX_SMALL_VARIANT_EXPORT_ROWS,
    prioritize: bool = False,
    rank_by: RankBy = RANK_BY_COMBINED_SCORE,
    **filters: Any,
) -> VariantExport:
    """Fetch up to ``limit`` filtered small variants for CSV export.

    Reuses :func:`get_family_small_variants_page` with the same filters as the
    table so the export always matches what the user sees, but requests a single
    large page instead of paginating. The groups (compound-het pairs, a carrier screen's
    genes) are flattened in alongside single variants, in the order the page lists them.

    The page function clamps page_size to MAX_VARIANT_PAGE_SIZE (10,000) for HTTP
    callers, which would cut this export at 10,000 rows without a trace. The export lifts
    the clamp to its own cap and asks for one row more, so a larger result is reported
    as truncated rather than cut without a trace. An export is also truncated when the
    search behind it read a capped candidate window: a prioritised ranking, or the
    compound-het / recessive / carrier-screening candidate read (see
    :func:`_export_truncation`), and when a mode that keeps a heterozygous variant for its
    pair alone could not read the SVs one may pair with.
    """

    limit = max(1, min(limit, _MAX_SMALL_VARIANT_EXPORT_ROWS))
    page = await get_family_small_variants_page(
        session,
        context=context,
        page=1,
        page_size=limit + 1,
        prioritize=prioritize,
        rank_by=rank_by,
        track_mode=False,
        max_page_size=limit + 1,
        **filters,
    )
    # A row is a variant, listed once: one in two compound-het pairs is in both groups, and
    # the file says nothing of groups, so a second row would only repeat the first.
    rows: list[VariantOut] = []
    listed: set[str] = set()
    for variant in [*(variant for group in page.variant_groups for variant in group.variants), *page.variants]:
        if str(variant.id) not in listed:
            listed.add(str(variant.id))
            rows.append(variant)
    truncated_reason = _export_truncation(page, rows, limit)
    if (
        truncated_reason is None
        and page.sv_second_hit_unavailable
        and _normalize_small_variant_inheritance(filters.get("inheritance")) in _PAIRED_VARIANTS_ONLY
    ):
        truncated_reason = TRUNCATED_BY_UNREAD_SVS
    return VariantExport(
        rows=rows[:limit],
        truncated_reason=truncated_reason,
        limit=limit,
        gene_name_notes=page.gene_name_notes,
        svs_not_read=page.sv_second_hit_unavailable,
    )


_MAX_STRUCTURAL_VARIANT_EXPORT_ROWS = 50_000


async def export_family_structural_variants(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    filters: StructuralVariantQueryFilters | None = None,
    limit: int = _MAX_STRUCTURAL_VARIANT_EXPORT_ROWS,
    prioritize: bool = False,
    rank_by: RankBy = RANK_BY_COMBINED_SCORE,
) -> VariantExport:
    """Fetch up to ``limit`` filtered structural variants for CSV export.

    Reuses :func:`get_family_structural_variants_page` with the same filters as the
    table (so ``review_tag=report`` exports exactly the reported set), but requests a
    single large page instead of paginating. Lifts the page clamp and reports
    truncation like :func:`export_family_small_variants`.
    """

    limit = max(1, min(limit, _MAX_STRUCTURAL_VARIANT_EXPORT_ROWS))
    page = await get_family_structural_variants_page(
        session,
        context=context,
        page=1,
        page_size=limit + 1,
        filters=filters,
        prioritize=prioritize,
        rank_by=rank_by,
        track_mode=False,
        max_page_size=limit + 1,
    )
    rows = list(page.variants)
    return VariantExport(
        rows=rows[:limit],
        truncated_reason=_export_truncation(page, rows, limit),
        limit=limit,
        gene_name_notes=page.gene_name_notes,
    )


async def get_family_structural_variants_page(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    page: int,
    page_size: int,
    filters: StructuralVariantQueryFilters | None = None,
    prioritize: bool = False,
    rank_by: RankBy = RANK_BY_COMBINED_SCORE,
    track_mode: bool = False,
    count_only: bool = False,
    max_page_size: int = MAX_VARIANT_PAGE_SIZE,
) -> VariantPage:
    """Page ``page``, of ``page_size`` rows, of the family's SVs that ``filters`` keeps:
    every SV without filters. The page is the caller's ``page`` and ``page_size``: it
    replaces the one ``filters`` holds (the SV list and its export read their filters from
    one query dependency, which gives them none of their own)."""

    # Defensive clamp for non-HTTP/internal callers; the routers also bound page and page_size.
    page = max(1, min(page, 100_000))
    page_size = max(0, min(page_size, max_page_size))
    filters = (
        StructuralVariantQueryFilters(page=page, page_size=page_size)
        if filters is None
        else replace(filters, page=page, page_size=page_size)
    )
    selected_samples = _selected_structural_samples(context, filters.selected_samples)
    if selected_samples is None:
        return VariantPage(total=0, variants=[], summary={})
    if count_only:
        # Presence check only (family dashboard): probe the indexed family_guid
        # column with LIMIT 1 instead of the structural summary GROUP BY scan.
        # The dashboard only needs total > 0 to decide whether to surface the
        # structural-variants workspace.
        exists = await _family_has_structural_variants(context)
        return VariantPage(total=1 if exists else 0, variants=[], summary={})
    # The males, who keep one copy of chrX and chrY outside the PARs, for each row's copy
    # change, and each child's parents, for each row's inheritance (``_structural_variant_out``)
    # and the inheritance filter.
    pedigree = _family_pedigree(context)
    rarity = await read_sv_rarity_keys(
        session, context, filters, selected_samples=selected_samples, pedigree=pedigree
    )
    gene = (
        await read_structural_gene_filter(session, gene_query=filters.gene, assembly_id=context.assembly_id)
        if filters.gene
        else None
    )
    constraints = gene.constraints if gene is not None else None
    if prioritize and not track_mode:
        result = await _prioritized_structural_variants_page(
            session,
            context=context,
            filters=filters,
            page=page,
            page_size=page_size,
            selected_samples=selected_samples,
            gene=constraints,
            rank_by=rank_by,
            rarity=rarity,
        )
        result.ranked_by = rank_by
    else:
        result = await _listed_structural_variants_page(
            session,
            context=context,
            filters=filters,
            page=page,
            page_size=page_size,
            selected_samples=selected_samples,
            pedigree=pedigree,
            gene=constraints,
            rarity=rarity,
            track_mode=track_mode,
        )
    if gene is not None:
        result.gene_name_notes = gene.notes
    result.known_cnvs_unavailable = rarity.no_known_regions
    return result


async def _listed_structural_variants_page(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    filters: StructuralVariantQueryFilters,
    page: int,
    page_size: int,
    selected_samples: Sequence[str],
    pedigree: FamilyPedigree,
    gene: PanelFilterConstraints | None,
    rarity: SvRarityKeys,
    track_mode: bool,
) -> VariantPage:
    """A page of the SVs in the list's own order or its sort's: paged in SQL where it answers
    every filter, else cut from the candidates (``_structural_candidates``)."""
    if _can_use_structural_native_page(filters, track_mode=track_mode):
        total, summary = await _fetch_structural_variant_summary(context, filters, rarity)
        if total == 0:
            return VariantPage(total=0, variants=[], summary={})
        page_records = await _fetch_structural_variant_rows(
            context,
            filters,
            limit=page_size,
            offset=_page_offset(page, page_size),
            rarity=rarity,
        )
        variants = await _structural_page_variants(
            session,
            context=context,
            records=await with_parent_calls(context, page_records, pedigree),
            selected_samples=selected_samples,
            pedigree=pedigree,
            rarity=rarity,
        )
        return VariantPage(
            total=total,
            variants=variants,
            summary=summary,
            sv_second_hit_unavailable=await attach_page_second_hits(session, context, page_records, variants),
        )

    candidates = await _structural_candidates(
        session,
        context=context,
        filters=filters,
        selected_samples=selected_samples,
        pedigree=pedigree,
        gene=gene,
        track_mode=track_mode,
        rarity=rarity,
    )
    if candidates is None:
        return VariantPage(total=0, variants=[], summary={})
    filtered, total_is_estimated = candidates.records, candidates.overflowed
    summary = {}
    for record in filtered:
        summary.setdefault(record.sv_type or "", {})
        source_key = record.source or ""
        summary[record.sv_type or ""][source_key] = summary[record.sv_type or ""].get(source_key, 0) + 1
    total = len(filtered)
    skip = max(page - 1, 0) * page_size if page_size else 0
    page_records = filtered[skip: skip + page_size] if page_size else filtered[skip:]
    variants = await _structural_page_variants(
        session,
        context=context,
        records=page_records,
        selected_samples=selected_samples,
        pedigree=pedigree,
        rarity=rarity,
        track_mode=track_mode,
    )
    # A track gets the total and the cap as well: without them, a view holding more SVs
    # than one page, or than the cap, would look complete.
    return VariantPage(
        total=total,
        total_is_estimated=total_is_estimated,
        count_limit=_SV_NON_NATIVE_STRUCTURAL_CANDIDATE_CAP if total_is_estimated else None,
        # total_is_estimated here means exactly that the candidate read overflowed.
        candidates_capped=total_is_estimated,
        candidate_limit=_SV_NON_NATIVE_STRUCTURAL_CANDIDATE_CAP if total_is_estimated else None,
        variants=variants,
        summary=None if track_mode else summary,
        # A track shows none.
        sv_second_hit_unavailable=(
            not track_mode and await attach_page_second_hits(session, context, page_records, variants)
        ),
    )
