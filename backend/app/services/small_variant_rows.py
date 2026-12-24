"""The family's small-variant rows (``_fetch_small_variant_rows``), read from ClickHouse.

One row per key, as the count path (``_count_small_variant_rows_bounded``) groups them, so the
list and the deduped total always agree. A key the reading's rows hold more than once (two
callsets of the analysis read, the family's copy in each of its projects, or, transiently, a
CollapsingMergeTree row an ALTER…DELETE mutation or replica lag left) is read from one stored
row, whole: the row of the callset whose name sorts first, so its calls, source and annotation
are one callset's and the same on every read. The rows come in position order, then by key, both
descending for a descending sort (``variant_list_sort``): a key is one row, so the order is total
and pages neither overlap nor skip.

A page (``limit``) is read in two queries. The first applies the search's conditions to the
filter and sort columns alone and names the page's rows: per key, its position and the callset
whose name sorts first (with the key, the table's sort key ``(project_guid, family_guid, xpos,
key, source)`` within the family's projects), and the key's aggregate columns. The second reads
the stored columns of those rows by their sort key, without the search's conditions and the
subqueries they hold. Grouping every matching row's stored columns before taking the page held
the columns of every match.

An unpaged read is one query: its rows are every match's, each taken whole from one row (argMin
over one tuple, which keeps a NULL as it is, as any() per column would not).
"""

from __future__ import annotations

from typing import Any, Awaitable, Callable, Sequence

from .clickhouse_variant_queries import _append_limit_offset
from .family_metadata_context import FamilyMetadataContext
from .variant_list_sort import ListSort, SmallVariantSortColumn, small_variant_order_by

# The stored columns of a row, in the order the reader unpacks them.
STORED_COLUMNS = (
    "e.key", "e.variantId", "e.annotation_version", "e.annotationSetHash", "e.chrom", "e.pos", "e.ref",
    "e.alt", "e.source", "e.rsid", "e.filters", "e.gene_symbols", "e.calls.sampleId", "e.calls.gt",
    "e.calls.gq", "e.calls.dp", "e.calls.ab", "e.calls.af", "e.calls.ad", "e.calls.ps", "e.qual",
    "e.calls.filters", "e.calls.metrics",
)

Execute = Callable[[str, dict[str, Any]], Awaitable[list[tuple[Any, ...]]]]


async def read_small_variant_rows(
    execute: Execute,
    entries_table: str,
    context: FamilyMetadataContext,
    where_clauses: Sequence[str],
    params: dict[str, Any],
    *,
    flag_columns: Sequence[str] = (),
    every_callset: bool = False,
    limit: int | None,
    offset: int,
    sort: ListSort[SmallVariantSortColumn] | None = None,
) -> list[tuple[Any, ...]]:
    """The rows of the keys ``where_clauses`` keep, one per key in position order (descending
    for a descending ``sort``): each its ``STORED_COLUMNS``, then ``flag_columns`` (aggregates
    over the key's matching rows, ``… AS name``); with ``limit``, the page from ``offset``. Without
    a ``limit``, ``every_callset`` gives one per key and callset."""
    condition = " AND ".join(where_clauses)
    order_by = small_variant_order_by(sort)
    flag_select = "".join(f",\n                {column}" for column in flag_columns)
    if limit is None:
        flag_names = "".join(f", {column.rsplit(' AS ', 1)[1]}" for column in flag_columns)
        by_callset = ", e.source" if every_callset else ""
        return await execute(
            f"""
            SELECT untuple(picked){flag_names}
            FROM (
                SELECT
                    argMin(tuple({', '.join(STORED_COLUMNS)}), e.source) AS picked,
                    any(e.xpos) AS xpos,
                    e.key AS key{flag_select}
                FROM {entries_table} AS e
                WHERE {condition}
                GROUP BY e.key{by_callset}
            )
            ORDER BY {order_by}
            """,
            params,
        )
    page_params = dict(params)
    page_query = f"""
        SELECT
            any(e.xpos) AS xpos,
            e.key AS key,
            min(e.source) AS stored_source{flag_select}
        FROM {entries_table} AS e
        WHERE {condition}
        GROUP BY e.key
        ORDER BY {order_by}"""
    page = await execute(_append_limit_offset(page_query, page_params, limit=limit, offset=offset), page_params)
    if not page:
        return []
    stored_params: dict[str, Any] = {
        "family_guid": context.family_uuid,
        "stored_rows": tuple((xpos, key, source) for xpos, key, source, *_flags in page),
    }
    project_clause = ""
    if context.project_ids:
        project_clause = "AND e.project_guid IN %(project_ids)s"
        stored_params["project_ids"] = tuple(context.project_ids)
    stored = await execute(
        f"""
        SELECT {', '.join(STORED_COLUMNS)}
        FROM {entries_table} AS e
        WHERE e.family_guid = %(family_guid)s
          AND e.sign = 1
          {project_clause}
          AND (e.xpos, e.key, e.source) IN %(stored_rows)s
        """,
        stored_params,
    )
    # A row the family holds in each of its projects, or twice in one (a transient duplicate), is
    # read once; a key deleted between the two reads is left out, as a read after the delete
    # leaves it out.
    by_key: dict[Any, tuple[Any, ...]] = {}
    for row in stored:
        by_key.setdefault(row[0], tuple(row))
    return [(*by_key[key], *flags) for _xpos, key, _source, *flags in page if key in by_key]
