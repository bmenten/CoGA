"""A rewrite of a family's small-variant ``entries`` rows inside ClickHouse: a sample's deletion
(the rows without the sample's calls) and a per-sample upload (the rows with the file's samples'
calls swapped for the uploaded ones). No row passes through Python.

ClickHouse has no transactions, so a rewrite works through ``SNV_INDEL/entries_staging``, one
partition per family, under the family's small-variant write lock:

1. :func:`stage_family_small_variant_entries` copies the family's live rows of the rewrite's
   scope (every callset, or one) there exactly as stored (``staged = 'stored'``). They are what
   the rewrite reads, and what it puts back when a later step fails. A per-sample upload then
   stages its file's rows as it reads them (``staged = 'uploaded'``, numbered in file order:
   ``insert_small_variant_records``' ``staged_from``).
2. :func:`rewrite_staged_family_small_variants` deletes the scope's rows from ``entries``,
   writes the merged rows back with one ``INSERT … SELECT`` from the staging partition and
   refreshes the family summaries, as one write in steps
   (``begin_family_small_variant_write``). When a step fails, it deletes the scope's rows again
   and writes the stored rows back from the staging partition.
3. The partition is dropped once the rows are written or put back. When they cannot be put
   back, it is kept, with the only copy of the rows, until the family's next rewrite or its
   deletion.

The merge reads, per row identity of ``entries`` (project, position, key, callset), the staged
rows of the identity:

* the stored rows are one row, as a merge of ``entries`` parts would keep one: the row with the
  most calls, with each other row's calls of samples it has no call of;
* the replaced samples' calls are taken out of it;
* with an uploaded row of the identity (the last in file order), a stored row left with calls
  keeps its own values and takes the uploaded calls, the calls sorted by sample, the FILTER
  values and genes of both (its own first), and annotated in a gene when either is; a call left
  that keeps no FILTER of its own (a multi-sample VCF's) takes the stored row's, and its QUAL,
  which were its record's; a stored row left with no call is replaced by the uploaded row;
* without one, the stored row is kept with the calls left, and dropped when none is left; an
  uploaded row with no stored row of its identity is written as uploaded.
"""

from __future__ import annotations

import logging
from collections.abc import Collection

from ..core.coga_logging import describe_error
from .clickhouse_variant_ids import _small_table_name
from .clickhouse_variant_storage import (
    SMALL_VARIANT_ENTRY_COLUMNS,
    SmallVariantsNotRestored,
    _execute,
    begin_family_small_variant_write,
    drop_staged_family_small_variant_entries,
    ensure_clickhouse_variant_tables,
    refresh_family_small_variant_summaries,
)

logger = logging.getLogger(__name__)

_CALL_COLUMNS = tuple(column for column in SMALL_VARIANT_ENTRY_COLUMNS if column.startswith("calls."))
# Every other column of a row but ``sign``, which every written row holds as 1.
_ROW_COLUMNS = tuple(
    column for column in SMALL_VARIANT_ENTRY_COLUMNS if not column.startswith("calls.") and column != "sign"
)
# The columns a stored row merged with an uploaded one takes from both: joined, its own first.
_JOINED_COLUMNS = frozenset({"filters", "gene_symbols"})
_EITHER_COLUMNS = frozenset({"is_annotated_in_any_gene"})


def _quoted(columns: Collection[str]) -> str:
    return ", ".join(f"`{column}`" for column in columns)


_COLUMN_LIST = _quoted(SMALL_VARIANT_ENTRY_COLUMNS)
_ROW_TUPLE = f"tuple({_quoted(_ROW_COLUMNS)})"
_CALLS = f"arrayZip({_quoted(_CALL_COLUMNS)})"


def _first_of_each(array: str, key: str) -> str:
    """``array`` with only the first element of each ``key`` (a lambda body over ``x``), in order."""
    return (
        f"arrayFilter((x, i) -> indexOf(arrayMap(x -> {key}, {array}), {key}) = i, "
        f"{array}, arrayEnumerate({array}))"
    )


def _row_field(row: str, column: str) -> str:
    return f"tupleElement({row}, {_ROW_COLUMNS.index(column) + 1})"


def _call_field(column: str) -> str:
    return f"tupleElement(c, {_CALL_COLUMNS.index(column) + 1})"


def _row_value(column: str) -> str:
    stored, uploaded = _row_field("stored_row", column), _row_field("uploaded_row", column)
    single = f"if(has_kept, {stored}, {uploaded})"
    if column in _JOINED_COLUMNS:
        return f"if(merged, {_first_of_each(f'arrayConcat({stored}, {uploaded})', 'x')}, {single})"
    if column in _EITHER_COLUMNS:
        return f"if(merged, {stored} OR {uploaded}, {single})"
    return single


# What a kept call ``c`` without a FILTER of its own takes from its stored row when an uploaded
# one joins it, in the form of a call read for one sample (``vcf_call_metrics``): the record's
# FILTER values (``.`` for none), and its QUAL as its metric.
_RECORD_FILTERS, _RECORD_QUAL = _row_field("stored_row", "filters"), _row_field("stored_row", "qual")
_RECORD_VALUES = {
    "calls.filters": (
        f"if(empty({_RECORD_FILTERS}), ['.'], "
        f"arrayFlatten(arrayMap(value -> splitByChar(';', value), {_RECORD_FILTERS})))"
    ),
    "calls.metrics": (
        f"if(isNull({_RECORD_QUAL}), {_call_field('calls.metrics')}, map('QUAL', assumeNotNull({_RECORD_QUAL})))"
    ),
}
_CALL_WITH_ITS_RECORD = (
    f"if(empty({_call_field('calls.filters')}), "
    f"tuple({', '.join(_RECORD_VALUES.get(column, _call_field(column)) for column in _CALL_COLUMNS)}), c)"
)


def _output_value(column: str) -> str:
    if column == "sign":
        return "toInt8(1)"
    if column in _CALL_COLUMNS:
        return f"arrayMap(c -> {_call_field(column)}, calls)"
    return _row_value(column)


def _merged_rows(staging: str) -> str:
    """The merged rows of a family's partition of ``staging`` (see the module's docstring), in
    the column order of ``entries``. The partition is sorted by the row identity, so its rows
    are grouped as they are read, one identity at a time."""
    return f"""
SELECT {", ".join(_output_value(column) for column in SMALL_VARIANT_ENTRY_COLUMNS)}
FROM (
    SELECT
        *,
        notEmpty(kept_calls) AS has_kept,
        has_kept AND has_uploaded AS merged,
        if(
            merged,
            arraySort(c -> c.1, arrayConcat(arrayMap(c -> {_CALL_WITH_ITS_RECORD}, kept_calls), uploaded_calls)),
            if(has_kept, kept_calls, uploaded_calls)
        ) AS calls
    FROM (
        SELECT
            *,
            stored_rows[1].2 AS stored_row,
            arrayFilter(
                c -> NOT has(%(replaced)s, c.1),
                {_first_of_each("arrayFlatten(arrayMap(r -> r.3, stored_rows))", "x.1")}
            ) AS kept_calls
        FROM (
            SELECT
                arrayReverseSort(
                    r -> r.1,
                    groupArrayIf((length(`calls.sampleId`), {_ROW_TUPLE}, {_CALLS}), staged = 'stored')
                ) AS stored_rows,
                argMaxIf({_ROW_TUPLE}, seq, staged = 'uploaded') AS uploaded_row,
                argMaxIf({_CALLS}, seq, staged = 'uploaded') AS uploaded_calls,
                countIf(staged = 'uploaded') > 0 AS has_uploaded
            FROM {staging}
            WHERE family_guid = %(family_guid)s
            GROUP BY project_guid, xpos, key, source
        )
    )
)
WHERE has_kept OR has_uploaded
SETTINGS optimize_aggregation_in_order = 1
"""


def _scope(source: str | None) -> tuple[str, dict[str, object]]:
    if source is None:
        return "family_guid = %(family_guid)s", {}
    return "family_guid = %(family_guid)s AND source = %(source)s", {"source": source}


async def stage_family_small_variant_entries(
    assembly_name: str, family_uuid: str, *, source: str | None = None
) -> set[str]:
    """Stage the family's live ``entries`` rows (exactly ``source``'s when given, every
    callset's otherwise) for a rewrite, as stored, after dropping whatever an earlier rewrite
    left staged; return the samples they hold calls of. The caller holds the family's
    small-variant write lock until the rewrite ends."""
    await ensure_clickhouse_variant_tables(assembly_name)
    await drop_staged_family_small_variant_entries(assembly_name, family_uuid)
    scope, params = _scope(source)
    params["family_guid"] = family_uuid
    staging = _small_table_name(assembly_name, "entries_staging")
    await _execute(
        f"INSERT INTO {staging} ({_COLUMN_LIST}, staged, seq) "
        f"SELECT {_COLUMN_LIST}, 'stored', 0 FROM {_small_table_name(assembly_name, 'entries')} "
        f"WHERE {scope} AND sign = 1",
        params,
        retry=False,
    )
    rows = await _execute(
        f"SELECT DISTINCT arrayJoin(`calls.sampleId`) FROM {staging} "
        "WHERE family_guid = %(family_guid)s AND staged = 'stored'",
        {"family_guid": family_uuid},
    )
    return {str(sample) for (sample,) in rows or []}


def _stored_rows(staging: str) -> str:
    """The staged rows as stored, unmerged: ``entries`` collapses the rows of one identity in an
    insert block to the last (``optimize_on_insert``), so a row stored twice would come back once,
    without the other's calls."""
    return (
        f"SELECT {_COLUMN_LIST} FROM {staging} WHERE family_guid = %(family_guid)s AND staged = 'stored' "
        "SETTINGS optimize_on_insert = 0"
    )


async def _write_scope(
    assembly_name: str, family_uuid: str, source: str | None, select: str, params: dict[str, object]
) -> None:
    """Replace the scope's ``entries`` rows with the rows ``select`` reads, and refresh the
    family summaries (the settled bump that ends the write)."""
    scope, scope_params = _scope(source)
    params = {**params, **scope_params, "family_guid": family_uuid}
    await _execute(
        f"ALTER TABLE {_small_table_name(assembly_name, 'entries')} DELETE WHERE {scope} "
        "SETTINGS mutations_sync = 1",
        params,
    )
    await _execute(
        f"INSERT INTO {_small_table_name(assembly_name, 'entries')} ({_COLUMN_LIST}) {select}",
        params,
        retry=False,
    )
    await refresh_family_small_variant_summaries(assembly_name, family_uuid)


async def rewrite_staged_family_small_variants(
    assembly_name: str, family_uuid: str, *, source: str | None, replaced: Collection[str]
) -> None:
    """Rewrite the family's staged scope (``source``'s rows, or every callset's: as staged)
    with the ``replaced`` samples' calls swapped for the staged uploaded rows' (see the
    module's docstring), then drop the staging partition.

    When a step fails, the stored rows are written back from the staging partition and the
    step's error is raised; when they cannot be written back either,
    ``SmallVariantsNotRestored`` is raised from it, and the staging partition is kept."""
    staging = _small_table_name(assembly_name, "entries_staging")
    await begin_family_small_variant_write(assembly_name, family_uuid)
    try:
        await _write_scope(
            assembly_name,
            family_uuid,
            source,
            _merged_rows(staging),
            {"replaced": sorted(replaced)},
        )
    except Exception as write_error:
        try:
            await _write_scope(
                assembly_name,
                family_uuid,
                source,
                _stored_rows(staging),
                {},
            )
        except Exception as restore_error:  # noqa: BLE001 - raised as SmallVariantsNotRestored
            logger.warning(
                "A failed rewrite of a family's small variants could not put back the rows it deleted: %s",
                describe_error(restore_error),
            )
            raise SmallVariantsNotRestored(source=source) from write_error
        await drop_staged_family_small_variant_entries(assembly_name, family_uuid)
        raise
    await drop_staged_family_small_variant_entries(assembly_name, family_uuid)
