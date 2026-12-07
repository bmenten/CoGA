"""The SQL of the family's small-variant rows (``_fetch_small_variant_rows``).

One row per key, as the count path (``_count_small_variant_rows_bounded``) groups them, so the
list and the deduped total always agree. A key the reading's callsets hold more than once (two
callsets of the analysis read, the family's copy in each of its projects, or, transiently, a
CollapsingMergeTree row an ALTER…DELETE mutation or replica lag left) is read from one stored
row, whole: every column is taken from the row of the callset whose name sorts first (argMin
over one tuple, which keeps a NULL as it is, as any() per column would not), so its calls, source
and annotation are one callset's and the same on every read. The rows come in position order,
then by key: a key is one row, so the order is total and pages neither overlap nor skip.

A page (``limit``) is read in two stages within the one query: first the page's keys, from
the filter's columns and the sort columns alone, then the stored row of each of those keys
under the same conditions. Grouping every matching row's whole tuple before the page is taken
would hold the columns of every match; the stored rows of a page's keys are found through the
sort key ``(project_guid, family_guid, xpos, key, source)``.
"""

from __future__ import annotations

from typing import Any, Sequence

from .clickhouse_variant_queries import _append_limit_offset

# The stored columns of a row, in the order the reader unpacks them.
STORED_COLUMNS = (
    "e.key", "e.variantId", "e.annotation_version", "e.annotationSetHash", "e.chrom", "e.pos", "e.ref",
    "e.alt", "e.source", "e.rsid", "e.filters", "e.gene_symbols", "e.calls.sampleId", "e.calls.gt",
    "e.calls.gq", "e.calls.dp", "e.calls.ab", "e.calls.af", "e.calls.ad", "e.calls.ps", "e.qual",
    "e.calls.filters", "e.calls.metrics",
)


def small_variant_rows_query(
    entries_table: str,
    where_clauses: Sequence[str],
    params: dict[str, Any],
    *,
    flag_columns: Sequence[str] = (),
    limit: int | None,
    offset: int,
) -> str:
    """The rows of the keys ``where_clauses`` keep, one per key, each with ``flag_columns``
    (aggregates over the key's rows, ``… AS name``) after its stored columns; with ``limit``,
    the page from ``offset``, whose bounds it binds in ``params``."""
    condition = " AND ".join(where_clauses)
    if limit is not None:
        page_keys = _append_limit_offset(
            f"""
                SELECT any(e.xpos) AS xpos, e.key AS key
                FROM {entries_table} AS e
                WHERE {condition}
                GROUP BY e.key
                ORDER BY xpos, key""",
            params,
            limit=limit,
            offset=offset,
        )
        condition = f"{condition}\n              AND (e.xpos, e.key) IN ({page_keys})"
    flag_select = "".join(f",\n                {column}" for column in flag_columns)
    flag_names = "".join(f", {column.rsplit(' AS ', 1)[1]}" for column in flag_columns)
    return f"""
        SELECT untuple(picked){flag_names}
        FROM (
            SELECT
                argMin(tuple({', '.join(STORED_COLUMNS)}), e.source) AS picked,
                any(e.xpos) AS xpos,
                e.key AS key{flag_select}
            FROM {entries_table} AS e
            WHERE {condition}
            GROUP BY e.key
        )
        ORDER BY xpos, key
    """
