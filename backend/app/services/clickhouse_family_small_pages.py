"""The track, native, candidate and item pages of the small-variant list."""

from __future__ import annotations

import asyncio
from typing import Sequence
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import SmallVariantSummaryOut, VariantPage
from .family_metadata_context import FamilyMetadataContext
from .family_variant_filters import SmallVariantQueryFilters
from .variant_list_sort import in_list_order
from .clickhouse_variant_queries import (
    _append_limit_offset,
    _can_use_small_native_page,
    _page_offset,
    _small_pair_inheritance_candidate_limit,
    _small_query_filter_parts,
    _small_track_limit_response,
)
from .small_variant_gene_keys import _gene_count, _gene_match_keys, _sample_small_track_records
from .variant_query_common import _SMALL_COUNT_LIMIT
from .clickhouse_variant_ids import _small_table_name
from .small_variant_gene_total import gene_key_rows, gene_key_rows_query, gene_total
from .clickhouse_family_annotations import (
    _fetch_small_variant_detail_map,
    _hydrate_small_variant_outs,
    _small_variant_outs,
)
from .clickhouse_family_shared import _execute_clickhouse, _SMALL_TRACK_RESULT_LIMIT
from .clickhouse_family_small_items import (
    _item_records,
    _items_in_list_order,
    _kept_small_candidates,
    _SEGREGATION_FLAGGED_SEARCHES,
    _small_item_outs,
    _small_result_items,
    _SmallResultItem,
    _SmallVariantScope,
)
from .clickhouse_family_small_reads import (
    _count_small_variant_rows_bounded,
    _fetch_small_variant_rows,
)


async def _small_variants_track_page(
    session: AsyncSession,
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    scope: _SmallVariantScope,
    *,
    page: int,
    page_size: int,
    track_result_limit: int,
) -> VariantPage:
    """A track's page, served only while the view holds fewer variants than the track's
    limit; past it, the count alone, so the track can say there are too many to draw."""
    safe_track_result_limit = min(
        max(int(track_result_limit), 1),
        _SMALL_TRACK_RESULT_LIMIT,
    )
    if not _can_use_small_native_page(
        filters,
        track_mode=False,
    ):
        return _small_track_limit_response(
            track_result_limit=safe_track_result_limit
        )

    total, total_is_estimated = await _count_small_variant_rows_bounded(
        context,
        filters,
        count_limit=safe_track_result_limit,
        **scope.row_filters(),
    )
    if total_is_estimated or total >= safe_track_result_limit:
        return VariantPage(
            total=total,
            total_is_estimated=True,
            count_limit=safe_track_result_limit,
            variants=[],
        )

    fetch_limit = min(max(page_size, 0), max(safe_track_result_limit - 1, 1))
    if fetch_limit <= 0 or total <= 0:
        return VariantPage(
            total=total,
            total_is_estimated=False,
            count_limit=safe_track_result_limit,
            variants=[],
        )

    fetched_records = await _fetch_small_variant_rows(
        context,
        filters,
        limit=fetch_limit,
        offset=_page_offset(page, page_size),
        **scope.row_filters(),
    )
    variants = await _small_variant_outs(context, filters, fetched_records)
    sv_second_hit_unavailable = bool(
        await _hydrate_small_variant_outs(
            session,
            context=context,
            variants=variants,
        )
    )
    return VariantPage(
        total=total,
        total_is_estimated=False,
        count_limit=safe_track_result_limit,
        variants=variants,
        sv_second_hit_unavailable=sv_second_hit_unavailable,
    )


async def _fetch_small_variant_gene_total(
    context: FamilyMetadataContext, filters: SmallVariantQueryFilters, scope: _SmallVariantScope
) -> int:
    """In how many genes the variants the bounded count counts are, read from the same rows
    as far as it counts (``small_variant_gene_total``): the first ``_SMALL_COUNT_LIMIT`` the
    list keeps, in its order."""
    if not context.assembly_name:
        return 0
    where_clauses, params = _small_query_filter_parts(context, filters, **scope.row_filters(), exclude_imputed=True)
    query = _append_limit_offset(
        gene_key_rows_query(_small_table_name(context.assembly_name, "entries"), where_clauses),
        params,
        limit=_SMALL_COUNT_LIMIT,
        offset=0,
    )
    rows = gene_key_rows(await _execute_clickhouse(query, params), context.sample_name_to_uuid)
    details = await _fetch_small_variant_detail_map(
        context.assembly_name, (row.annotation_set for row in rows if row.annotation_set is not None)
    )
    return gene_total(rows, details)


async def _small_variants_native_page(
    session: AsyncSession,
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    scope: _SmallVariantScope,
    *,
    page: int,
    page_size: int,
    small_variant_summary: SmallVariantSummaryOut | None,
) -> VariantPage:
    """A page ClickHouse filters and pages itself, with the bounded count of all matches and
    the genes of the counted rows, the three read at once. Not used in track mode (see
    ``_can_use_small_native_page``)."""
    fetched_records, (total, total_is_estimated), gene_total = await asyncio.gather(
        _fetch_small_variant_rows(
            context,
            filters,
            limit=page_size + 1,
            offset=_page_offset(page, page_size),
            sort=filters.sort,
            **scope.row_filters(),
        ),
        _count_small_variant_rows_bounded(context, filters, **scope.row_filters()),
        _fetch_small_variant_gene_total(context, filters, scope),
    )
    unfiltered_total = small_variant_summary.total_variants if small_variant_summary else None
    page_records = fetched_records[:page_size]
    variants = await _small_variant_outs(context, filters, page_records)
    sv_second_hit_unavailable = False
    if variants:
        sv_second_hit_unavailable = bool(
            await _hydrate_small_variant_outs(
                session,
                context=context,
                variants=variants,
            )
        )
    return VariantPage(
        total=total,
        total_is_estimated=total_is_estimated,
        variant_total=total,
        gene_total=gene_total,
        unfiltered_total=unfiltered_total,
        unfiltered_total_is_estimated=False,
        count_limit=_SMALL_COUNT_LIMIT - 1,
        variants=variants,
        small_variant_summary=small_variant_summary,
        sv_second_hit_unavailable=sv_second_hit_unavailable,
    )


async def _small_variants_candidate_page(
    session: AsyncSession,
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    scope: _SmallVariantScope,
    *,
    page: int,
    page_size: int,
    track_mode: bool,
    small_variant_summary: SmallVariantSummaryOut | None,
) -> VariantPage:
    """The Python-side path: fetch the candidates ClickHouse can narrow, then apply what it
    cannot — inheritance pairing, carrier screening, a track's sampling. The ranked search
    keeps the same (``_kept_small_candidates``, ``_small_inheritance_items``). A gene filter
    keeps the variants annotated with the gene, as the native page keeps them.

    The read is always bounded. A search that pairs reads its window of candidates; any
    other reads the rows the SQL keeps up to the count limit (``_SMALL_COUNT_LIMIT``), the
    most the list reports: a list on one page (page size 0) holds the first of them by
    position, a track samples those, and a read that filled the limit is reported as an
    estimate."""
    inheritance_candidate_limit = _small_pair_inheritance_candidate_limit(filters)
    read_limit = inheritance_candidate_limit or _SMALL_COUNT_LIMIT
    records = await _fetch_small_variant_rows(
        context,
        filters,
        limit=read_limit,
        # A mode the search keeps by, read from the SQL (_small_inheritance_items).
        segregation_flags=filters.inheritance in _SEGREGATION_FLAGGED_SEARCHES,
        **scope.row_filters(),
    )
    read_filled = len(records) >= read_limit
    inheritance_candidates_capped = inheritance_candidate_limit is not None and read_filled
    # The window read, reported when it was full: the limit asks for one row more.
    inheritance_candidate_rows = (
        inheritance_candidate_limit - 1
        if inheritance_candidates_capped and inheritance_candidate_limit is not None
        else None
    )
    if inheritance_candidate_rows is not None:
        records = records[:inheritance_candidate_rows]
    filtered = _kept_small_candidates(records, filters, context)
    if track_mode:
        unfiltered_total = None
    else:
        unfiltered_total = small_variant_summary.total_variants if small_variant_summary else None
    # A track draws variants, not results: a carrier screen's are sampled as they are.
    if filters.inheritance or (filters.expanded_carrier_screening and not track_mode):
        return await _small_variants_items_page(
            session,
            context,
            _items_in_list_order(_small_result_items(context, filters, filtered), filters.sort),
            filters=filters,
            page=page,
            page_size=page_size,
            track_mode=track_mode,
            candidates_capped=inheritance_candidates_capped,
            read_filled=read_filled,
            candidate_limit=inheritance_candidate_rows,
            unfiltered_total=unfiltered_total,
            small_variant_summary=small_variant_summary,
        )
    total = len(filtered)
    reported_total = min(total, _SMALL_COUNT_LIMIT)
    total_is_estimated = read_filled or total >= _SMALL_COUNT_LIMIT
    if track_mode:
        page_records = _sample_small_track_records(filtered, page_size)
    else:
        listed = in_list_order(filtered, filters.sort)
        skip = max(page - 1, 0) * page_size if page_size else 0
        page_records = listed[skip: skip + page_size] if page_size else listed[skip:]
    variants = await _small_variant_outs(context, filters, page_records)
    sv_second_hit_unavailable = bool(
        await _hydrate_small_variant_outs(
            session,
            context=context,
            variants=variants,
        )
    )
    return VariantPage(
        total=0 if track_mode else reported_total,
        total_is_estimated=total_is_estimated,
        variant_total=None if track_mode else reported_total,
        gene_total=None if track_mode else _gene_count(map(_gene_match_keys, filtered)),
        unfiltered_total=unfiltered_total,
        unfiltered_total_is_estimated=False,
        count_limit=_SMALL_COUNT_LIMIT - 1,
        candidates_capped=inheritance_candidates_capped,
        candidate_limit=inheritance_candidate_rows,
        variants=variants,
        small_variant_summary=small_variant_summary,
        sv_second_hit_unavailable=sv_second_hit_unavailable,
    )


async def _small_variants_items_page(
    session: AsyncSession,
    context: FamilyMetadataContext,
    items: Sequence[_SmallResultItem],
    *,
    filters: SmallVariantQueryFilters,
    page: int,
    page_size: int,
    track_mode: bool,
    candidates_capped: bool,
    read_filled: bool,
    candidate_limit: int | None,
    unfiltered_total: int | None,
    small_variant_summary: SmallVariantSummaryOut | None,
) -> VariantPage:
    """What the search lists of its candidates (``_small_result_items``), paged by item: a
    compound-het pair is one item, served as a group of its two variants, and so is a
    carrier screen's gene, with every variant it keeps there. ``read_filled`` says the
    candidate read reached its limit, so the total is an estimate."""
    total = len(items)
    reported_total = min(total, _SMALL_COUNT_LIMIT)
    total_is_estimated = candidates_capped or read_filled or total >= _SMALL_COUNT_LIMIT
    skip = max(page - 1, 0) * page_size if page_size else 0
    page_items = items[skip: skip + page_size] if page_size else items[skip:]
    page_single_variants, page_variant_groups, sv_second_hit_unavailable = await _small_item_outs(
        session, context=context, filters=filters, items=page_items
    )
    records = _item_records(items)
    return VariantPage(
        total=0 if track_mode else reported_total,
        total_is_estimated=total_is_estimated,
        variant_total=None if track_mode else len(records),
        gene_total=None if track_mode else _gene_count(map(_gene_match_keys, records)),
        unfiltered_total=unfiltered_total,
        unfiltered_total_is_estimated=False,
        count_limit=_SMALL_COUNT_LIMIT - 1,
        candidates_capped=candidates_capped,
        candidate_limit=candidate_limit if candidates_capped else None,
        variants=page_single_variants,
        variant_groups=page_variant_groups,
        small_variant_summary=small_variant_summary,
        sv_second_hit_unavailable=sv_second_hit_unavailable,
    )
