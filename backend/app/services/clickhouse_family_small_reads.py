"""Small-variant row, count and summary reads of one family."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import replace
from typing import Any, Iterator, Sequence

from ..schemas import SmallVariantSampleSummaryOut, SmallVariantSummaryOut
from .data_scope import normalize_chromosome
from .analysis_scope import left_out_source_clauses
from .family_metadata_context import FamilyMetadataContext
from .family_variant_filters import SmallVariantQueryFilters, StructuralVariantQueryFilters
from .small_variant_rows import STORED_COLUMNS, read_small_variant_rows
from .variant_list_sort import ListSort, SmallVariantSortColumn
from .nipt_diagnostic_bound import DiagnosticBound, diagnostic_bound_condition
from .clickhouse_variant_records import (
    PanelFilterConstraints,
    Region,
    SmallSegregationFlags,
    SmallVariantCall,
    SmallVariantRecord,
    _call_metrics,
    _coerce_float,
)
from .clickhouse_variant_queries import _small_query_filter_parts
from .small_variant_inheritance_conditions import (
    _SEGREGATION_FLAG_MODES,
    _small_segregation_flag_columns,
)
from .structural_variant_sql_filters import NO_RARITY_KEYS, SvRarityKeys, _structural_variant_where_clauses
from .variant_query_common import (
    IMPUTED_SMALL_VARIANT_SOURCES,
    _SMALL_COUNT_LIMIT,
    _float_list,
    _indexed,
    _int_list,
    _listify,
    _normalize_gt,
    _stored_sample_id,
    _string_list,
)
from .clickhouse_variant_ids import _small_table_name, _structural_table_name
from .clickhouse_variant_rows import entry_project_ids
from .genotypes import ALT_CLASSES, HET, HOM_ALT, clickhouse_genotype_condition
from .vcf_fields import field_int
from .clickhouse_family_annotations import annotate_small_variant_records, _stored_rsid
from .clickhouse_family_cfdna import _carrier_call_condition, CarrierCallRows
from .clickhouse_family_shared import _execute_clickhouse, _merge_params


async def _count_small_variant_rows_bounded(
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    *,
    count_limit: int = _SMALL_COUNT_LIMIT,
    panel_constraints: PanelFilterConstraints | None = None,
    include_variant_ids: Sequence[str] | None = None,
    exclude_variant_ids: Sequence[str] = (),
    include_regions: Sequence[Region] = (),
    exclude_regions: Sequence[Region] = (),
    exclude_gene_regions: Sequence[Region] = (),
    exclude_gene_terms: Sequence[str] = (),
) -> tuple[int, bool]:
    if not context.assembly_name:
        return 0, False
    entries_table = _small_table_name(context.assembly_name, "entries")
    where_clauses, params = _small_query_filter_parts(
        context,
        filters,
        panel_constraints=panel_constraints,
        include_variant_ids=include_variant_ids,
        exclude_variant_ids=exclude_variant_ids,
        include_regions=include_regions,
        exclude_regions=exclude_regions,
        exclude_gene_regions=exclude_gene_regions,
        exclude_gene_terms=exclude_gene_terms,
        exclude_imputed=True,
    )
    params["count_limit"] = max(int(count_limit), 1)
    rows = await _execute_clickhouse(
        f"""
        SELECT count()
        FROM (
            SELECT e.key
            FROM {entries_table} AS e
            WHERE {' AND '.join(where_clauses)}
            GROUP BY e.key
            LIMIT %(count_limit)s
        )
        """,
        params,
    )
    count = int(rows[0][0] or 0) if rows else 0
    return count, count >= params["count_limit"]


async def _family_has_small_variants(context: FamilyMetadataContext) -> bool:
    """Cheap presence probe for the family dashboard.

    Filters on the indexed ``family_guid`` (and ``project_guid``) column with
    ``LIMIT 1`` — the canonical per-family key, the same one
    ``family_variant_summary`` is keyed by. The paginated query instead filters
    by ``hasAny(calls.sampleId, …)`` membership, which can't use that index and
    scans the table; for a yes/no presence check that scan is wasted. This answers
    "does this family have small-variant data?" in a few ms: of the analysis the family is read
    for, the other analyses' callsets left out (``context.scope``).
    """
    if not context.assembly_name:
        return False
    entries_table = _small_table_name(context.assembly_name, "entries")
    where_clauses = ["family_guid = %(family_guid)s", "sign = 1"]
    params: dict[str, Any] = {"family_guid": context.family_uuid}
    if context.project_ids:
        where_clauses.append("project_guid IN %(project_ids)s")
        params["project_ids"] = tuple(context.project_ids)
    where_clauses.extend(
        left_out_source_clauses(context.scope.left_out_sources("small_variants"), params, column="source")
    )
    rows = await _execute_clickhouse(
        f"SELECT 1 FROM {entries_table} WHERE {' AND '.join(where_clauses)} LIMIT 1",
        params,
    )
    return bool(rows)


async def _family_has_structural_variants(context: FamilyMetadataContext) -> bool:
    """Cheap structural-variant presence probe (see :func:`_family_has_small_variants`), of the
    analysis the family's SV list reads."""
    if not context.assembly_name:
        return False
    where, params = _structural_entries_of_the_analysis(context)
    rows = await _execute_clickhouse(f"SELECT 1 FROM {where} LIMIT 1", params)
    return bool(rows)


def _structural_entries_of_the_analysis(context: FamilyMetadataContext) -> tuple[str, dict[str, Any]]:
    """The family's SV entries of the analysis it is read for, as a FROM clause with its
    parameters."""
    entries_table = _structural_table_name(context.assembly_name or "", "entries")
    where_clauses = ["family_guid = %(family_guid)s", "sign = 1"]
    params: dict[str, Any] = {"family_guid": context.family_uuid}
    if context.project_ids:
        where_clauses.append("project_guid IN %(project_ids)s")
        params["project_ids"] = tuple(context.project_ids)
    where_clauses.extend(
        left_out_source_clauses(context.scope.left_out_sources("structural_variants"), params, column="source")
    )
    return f"{entries_table} WHERE {' AND '.join(where_clauses)}", params


async def samples_with_structural_calls(context: FamilyMetadataContext, *, but_from: Collection[str]) -> set[str]:
    """The samples the family's SV entries hold a call of, those of the callers ``but_from`` aside."""
    if not context.assembly_name:
        return set()
    where, params = _structural_entries_of_the_analysis(context)
    rows = await _execute_clickhouse(
        f"SELECT DISTINCT arrayJoin(`calls.sampleId`) FROM {where} AND source NOT IN %(but_from)s",
        {**params, "but_from": tuple(sorted(but_from))},
    )
    return {_stored_sample_id(sample_id) for (sample_id,) in rows}


async def _fetch_structural_variant_summary(
    context: FamilyMetadataContext,
    filters: StructuralVariantQueryFilters,
    rarity: SvRarityKeys = NO_RARITY_KEYS,
) -> tuple[int, dict[str, dict[str, int]]]:
    if not context.assembly_name:
        return 0, {}
    entries_table = _structural_table_name(context.assembly_name, "entries")
    where_clauses, params = _structural_variant_where_clauses(context, filters, rarity=rarity)
    rows = await _execute_clickhouse(
        f"""
        SELECT sv_type, source_value, count()
        FROM (
            SELECT
                any(e.svType) AS sv_type,
                any(e.source) AS source_value
            FROM {entries_table} AS e
            WHERE {' AND '.join(where_clauses)}
            GROUP BY e.key, e.variantId
        )
        GROUP BY sv_type, source_value
        """,
        params,
    )
    summary: dict[str, dict[str, int]] = {}
    total = 0
    for sv_type, source, count in rows:
        count_int = int(count or 0)
        total += count_int
        type_key = str(sv_type or "")
        source_key = str(source or "")
        summary.setdefault(type_key, {})[source_key] = count_int
    return total, summary


async def _kept_small_variant_summary_rows(
    context: FamilyMetadataContext, assembly_name: str, table: str, columns: str, tail: str
) -> list[tuple[Any, ...]]:
    """``columns`` of the family's kept summary ``table`` over the projects it is read in; none
    for a family read in no project."""
    if not context.project_ids:
        return []
    return await _execute_clickhouse(
        f"""
        SELECT {columns}
        FROM {_small_table_name(assembly_name, table)}
        WHERE family_guid = %(family_guid)s
          AND project_guid IN %(project_ids)s
        {tail}
        """,
        {"family_guid": context.family_uuid, "project_ids": tuple(context.project_ids)},
    )


async def _live_small_variant_summary_rows(
    context: FamilyMetadataContext,
    assembly_name: str,
    columns: str,
    *,
    array_join: str = "",
    group_by: str = "",
    params: dict[str, Any] | None = None,
) -> list[tuple[Any, ...]]:
    """``columns`` counted from the family's entries as the kept summaries count them: every
    callset but the imputed ones (``refresh_family_small_variant_summaries``)."""
    where_clauses = ["family_guid = %(family_guid)s", "sign = 1", "lowerUTF8(source) NOT IN %(imputed_sources)s"]
    params = {
        **(params or {}),
        "family_guid": context.family_uuid,
        "imputed_sources": tuple(IMPUTED_SMALL_VARIANT_SOURCES),
    }
    if context.project_ids:
        where_clauses.append("project_guid IN %(project_ids)s")
        params["project_ids"] = tuple(context.project_ids)
    return await _execute_clickhouse(
        f"""
        SELECT {columns}
        FROM {_small_table_name(assembly_name, 'entries')}
        {array_join}
        WHERE {' AND '.join(where_clauses)}
        {group_by}
        """,
        params,
    )


async def _fetch_small_variant_summary(
    context: FamilyMetadataContext,
) -> SmallVariantSummaryOut | None:
    """The family's counts of its small variants. They count every callset of the family: a
    reading of one of several analyses (``context.scope`` leaving another's callsets out) gets
    none, as they are not its own counts.

    They are read from the kept summaries (``family_variant_summary``,
    ``family_sample_variant_summary``), which every write of the family's entries rebuilds for
    each of its projects (``refresh_family_small_variant_summaries``). The family's rows are
    the same in each project it is linked to (every write and every project link stores the
    same rows under each), so the projects' summaries hold the same counts: the largest of
    each count is taken, never their sum. Only a family with no summary row in its projects is
    counted live from its entries."""
    assembly_name = context.assembly_name
    if not assembly_name or context.scope.left_out_sources("small_variants"):
        return None

    family_rows = await _kept_small_variant_summary_rows(
        context,
        assembly_name,
        "family_variant_summary",
        "max(total_variants), max(snv_count), max(indel_count)",
        "HAVING count() > 0",
    ) or await _live_small_variant_summary_rows(
        context,
        assembly_name,
        """
        countDistinct(key) AS total_variants,
        countDistinctIf(key, length(ref) = 1 AND length(alt) = 1) AS snv_count,
        countDistinctIf(key, NOT (length(ref) = 1 AND length(alt) = 1)) AS indel_count
        """,
    )
    total_variants, snv_count, indel_count = family_rows[0] if family_rows else (0, 0, 0)
    family_variant_summary = SmallVariantSummaryOut(
        total_variants=int(total_variants or 0),
        snv_count=int(snv_count or 0),
        indel_count=int(indel_count or 0),
    )

    sample_rows = await _kept_small_variant_summary_rows(
        context,
        assembly_name,
        "family_sample_variant_summary",
        "sample_id, max(non_ref_count), max(het_count), max(hom_alt_count)",
        "GROUP BY sample_id ORDER BY sample_id",
    )
    if not sample_rows:
        params: dict[str, Any] = {}
        is_alt = clickhouse_genotype_condition("gt", ALT_CLASSES, param="gt_alt", params=params)
        is_het = clickhouse_genotype_condition("gt", {HET}, param="gt_het", params=params)
        is_hom = clickhouse_genotype_condition("gt", {HOM_ALT}, param="gt_hom", params=params)
        sample_rows = await _live_small_variant_summary_rows(
            context,
            assembly_name,
            f"""
            sample_id,
            countDistinctIf(key, {is_alt}) AS non_ref_count,
            countDistinctIf(key, {is_het}) AS het_count,
            countDistinctIf(key, {is_hom}) AS hom_alt_count
            """,
            array_join="ARRAY JOIN `calls.sampleId` AS sample_id, `calls.gt` AS gt",
            group_by="GROUP BY sample_id ORDER BY sample_id",
            params=params,
        )

    sample_counts_by_name: dict[str, SmallVariantSampleSummaryOut] = {}
    for stored_sample_id, non_ref_count, het_count, hom_alt_count in sample_rows:
        sample_name = _stored_sample_id(stored_sample_id)
        if not sample_name or sample_name not in context.sample_name_to_uuid:
            continue
        sample_counts_by_name[sample_name] = SmallVariantSampleSummaryOut(
            sample_id=sample_name,
            non_ref_count=int(non_ref_count or 0),
            het_count=int(het_count or 0),
            hom_alt_count=int(hom_alt_count or 0),
        )

    ordered_sample_counts: list[SmallVariantSampleSummaryOut] = []
    for row in context.sample_rows:
        sample_name = str(row.get("sample_id") or "").strip()
        sample_summary = sample_counts_by_name.pop(sample_name, None)
        if sample_summary is not None:
            ordered_sample_counts.append(sample_summary)
    ordered_sample_counts.extend(sorted(sample_counts_by_name.values(), key=lambda item: item.sample_id))
    family_variant_summary.sample_counts = ordered_sample_counts
    return family_variant_summary


async def kept_family_small_variant_total(context: FamilyMetadataContext) -> int:
    """The family's count of its small variants as its kept summary holds it (as
    :func:`_fetch_small_variant_summary` reads it), never counted from its entries: 0 for a
    family with no summary row, which no write has left with small variants. A family read in
    no project keeps its rows under ``unassigned``."""
    if not context.assembly_name:
        return 0
    rows = await _kept_small_variant_summary_rows(
        replace(context, project_ids=entry_project_ids(context.project_ids)),
        context.assembly_name,
        "family_variant_summary",
        "max(total_variants)",
        "HAVING count() > 0",
    )
    return int(rows[0][0] or 0) if rows else 0


def _drained(rows: list[tuple[Any, ...]]) -> Iterator[tuple[Any, ...]]:
    """``rows`` in their order, each taken out of the list as it is read (``rows`` is left
    empty): the records built from a whole callset's rows (a plasma's every low-level call) are
    never held beside all of them."""
    rows.reverse()
    while rows:
        yield rows.pop()


async def _fetch_small_variant_rows(
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    *,
    limit: int | None = None,
    offset: int = 0,
    panel_constraints: PanelFilterConstraints | None = None,
    include_variant_ids: Sequence[str] | None = None,
    exclude_variant_ids: Sequence[str] = (),
    include_regions: Sequence[Region] = (),
    exclude_regions: Sequence[Region] = (),
    exclude_gene_regions: Sequence[Region] = (),
    exclude_gene_terms: Sequence[str] = (),
    segregation_flags: bool = False,
    carrier_calls: CarrierCallRows | None = None,
    every_callset: bool = False,
    diagnostic_bound: DiagnosticBound | None = None,
    annotated: bool = True,
    sort: ListSort[SmallVariantSortColumn] | None = None,
) -> list[SmallVariantRecord]:
    """The family's small-variant rows the search's ``filters`` and scope keep, one per key, in
    position order (descending for a descending ``sort``).

    With ``segregation_flags``, each record also says which single-variant inheritance modes
    it fits (``SmallVariantRecord.segregation``), as the SQL decides them for the inheritance
    filter (``_small_segregation_flag_columns``): what the ranking's segregation and the
    paired searches read. With ``carrier_calls``, only the rows a monogenic NIPT's parent's
    allele can be read from (``_carrier_call_condition``); with ``diagnostic_bound``, only the
    rows its locked diagnostic criteria can keep (``nipt_diagnostic_bound``). With
    ``every_callset``, a key two of the analysis's callsets hold has a row of each, not of the
    first alone: a carrier only the second calls is then read too.

    Without ``annotated``, the records hold their calls and their entries' columns but not
    their annotation (``annotate_small_variant_records`` reads it for those that need it): a
    read of a whole callset whose reader looks at the calls, which a plasma's every low-level
    call makes a million rows or more."""
    if not context.assembly_name:
        return []
    entries_table = _small_table_name(context.assembly_name, "entries")
    where_clauses, params = _small_query_filter_parts(
        context,
        filters,
        panel_constraints=panel_constraints,
        include_variant_ids=include_variant_ids,
        exclude_variant_ids=exclude_variant_ids,
        include_regions=include_regions,
        exclude_regions=exclude_regions,
        exclude_gene_regions=exclude_gene_regions,
        exclude_gene_terms=exclude_gene_terms,
        exclude_imputed=True,
    )
    if carrier_calls is not None:
        # First, so the transcript filters run on the rows it keeps alone.
        where_clauses.insert(0, _carrier_call_condition(carrier_calls, params))
    if diagnostic_bound is not None:
        where_clauses.append(diagnostic_bound_condition(context, filters, diagnostic_bound, params))
    flag_columns: list[str] = []
    if segregation_flags:
        flag_columns, flag_params = _small_segregation_flag_columns(context)
        _merge_params(params, flag_params)
    rows = await read_small_variant_rows(
        _execute_clickhouse,
        entries_table,
        context,
        where_clauses,
        params,
        flag_columns=flag_columns,
        every_callset=every_callset,
        limit=limit,
        offset=offset,
        sort=sort,
    )
    records: list[SmallVariantRecord] = []
    for row in _drained(rows):
        (
            variant_key,
            variant_id,
            annotation_version,
            annotation_set_hash,
            chrom,
            pos,
            ref,
            alt,
            source,
            rsid,
            entry_filters,
            gene_symbols,
            sample_ids,
            sample_gts,
            sample_gqs,
            sample_dps,
            sample_abs,
            sample_afs,
            sample_ads,
            sample_phase_sets,
            qual,
            sample_filters,
            sample_metrics,
        ) = row[: len(STORED_COLUMNS)]
        segregation = _segregation_flags_from_row(row[len(STORED_COLUMNS) :]) if segregation_flags else None
        calls: list[SmallVariantCall] = []
        sample_id_list = _listify(sample_ids)
        for index, sample_id in enumerate(sample_id_list):
            sample_name = _stored_sample_id(sample_id)
            if not sample_name or sample_name not in context.sample_name_to_uuid:
                continue
            af_values = _float_list(_indexed(sample_afs, index))
            ab_value = _coerce_float(_indexed(sample_abs, index))
            if not af_values and ab_value is not None:
                af_values = [ab_value]
            calls.append(
                SmallVariantCall(
                    sample=sample_name,
                    gt=_normalize_gt(_indexed(sample_gts, index)),
                    gq=_coerce_float(_indexed(sample_gqs, index)),
                    dp=field_int(_indexed(sample_dps, index)),
                    af=af_values,
                    ad=_int_list(_indexed(sample_ads, index)),
                    ps=field_int(_indexed(sample_phase_sets, index)),
                    filters=_string_list(_indexed(sample_filters, index) or []),
                    metrics=_call_metrics(_indexed(sample_metrics, index)),
                )
            )
        if not calls:
            continue
        start = int(pos)
        ref_text = str(ref or "")
        records.append(
            SmallVariantRecord(
                variant_key=field_int(variant_key),
                variant_id=str(variant_id),
                chr=normalize_chromosome(str(chrom)),
                start=start,
                end=start + max(len(ref_text), 1) - 1,
                ref=ref_text,
                alt=str(alt or ""),
                source=str(source) if source is not None else None,
                rsid=_stored_rsid(rsid),
                filters=_string_list(entry_filters),
                gene_symbols=_string_list(gene_symbols),
                annotations=[],
                calls=calls,
                qual=_coerce_float(qual),
                segregation=segregation,
                annotation_version=str(annotation_version or "current"),
                annotation_set_hash=field_int(annotation_set_hash),
            )
        )
    return await annotate_small_variant_records(context, records) if annotated else records


def _segregation_flags_from_row(values: Sequence[Any]) -> SmallSegregationFlags:
    """The segregation flag columns of a fetched row, in ``_SEGREGATION_FLAG_MODES`` order:
    each a 0 or a 1, never read as a missing answer."""
    flags = []
    for value in values:
        if value not in (0, 1):
            raise ValueError(f"a segregation flag column read {value!r}")
        flags.append(bool(value))
    if len(flags) != len(_SEGREGATION_FLAG_MODES):
        raise ValueError("a row lacks its segregation flag columns")
    de_novo_dominant, dominant_incomplete_penetrance, recessive_homozygous, x_linked = flags
    return SmallSegregationFlags(
        de_novo_dominant=de_novo_dominant,
        dominant_incomplete_penetrance=dominant_incomplete_penetrance,
        recessive_homozygous=recessive_homozygous,
        x_linked=x_linked,
    )
