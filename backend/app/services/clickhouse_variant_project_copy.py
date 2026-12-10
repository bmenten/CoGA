"""Project-scoped ClickHouse variant copy/prune operations and per-family variant counts."""

from __future__ import annotations

import logging
from typing import Any, Collection, Sequence

from ..core.clickhouse import execute_clickhouse_statement as _execute
from ..core.coga_logging import describe_error
from ..core.config import settings
from .clickhouse_variant_ddl import (
    SMALL_VARIANT_ENTRY_COLUMNS,
    STRUCTURAL_VARIANT_ENTRY_COLUMNS,
    _before_entries_write,
    _rebuild_family_cohort_sites,
    bump_family_structural_variant_data_version,
    ensure_clickhouse_variant_tables,
    refresh_family_small_variant_summaries,
)
from .clickhouse_variant_ids import _require_clickhouse_identifier, _small_table_name, _structural_table_name
from .clickhouse_variant_rows import _normalized_project_ids
from .genotypes import ALT_CLASSES, clickhouse_genotype_condition

logger = logging.getLogger(__name__)


_SMALL = "small"
_STRUCTURAL = "structural"


def _project_scoped_entry_tables(assembly_name: str) -> tuple[tuple[str, str, tuple[str, ...]], ...]:
    """The tables that hold a family's rows once per project of the family, as ``(variant
    type, table, columns)``.

    Every writer stores each of its rows under each project the family is linked to, or under
    ``unassigned`` when it has none (``_normalized_project_ids``), and every reader reads the
    rows of the family's projects only. The family's other rows name no project (the SV
    details and key lookup), or are counted from these (the small-variant summaries)."""
    return (
        (_SMALL, _small_table_name(assembly_name, "entries"), SMALL_VARIANT_ENTRY_COLUMNS),
        (_STRUCTURAL, _structural_table_name(assembly_name, "entries"), STRUCTURAL_VARIANT_ENTRY_COLUMNS),
    )


async def _family_rows_by_source_and_project(table: str, family_uuid: str) -> dict[str, dict[str, int]]:
    """How many of the family's rows ``table`` holds, per callset (``source``) and project."""
    rows = await _execute(
        f"SELECT source, project_guid, count() FROM {table} "
        "WHERE family_guid = %(family_guid)s AND sign = 1 GROUP BY source, project_guid",
        {"family_guid": family_uuid},
    )
    stored: dict[str, dict[str, int]] = {}
    for source, project, count in rows or []:
        stored.setdefault(str(source), {})[str(project)] = int(count)
    return stored


def _copy_origin(stored: dict[str, int], linked: Collection[str]) -> str | None:
    """The project whose rows of a callset the other projects' copies are made from: of the
    projects the family is linked to, whose rows every write of the family keeps current, the
    one with the most rows. When none of them holds the callset, the rows of a family in no
    project (``unassigned``, where every write of such a family keeps them): an import that
    links it to its first project copies them from there. None when neither holds it: rows that
    only other projects hold are no current copy, as no write of the family keeps them current."""
    candidates = [project for project in stored if project in linked] or [
        project for project in stored if project == _normalized_project_ids([])[0]
    ]
    if not candidates:
        return None
    return max(sorted(candidates), key=lambda project: stored[project])


async def family_has_project_scoped_variants(assembly_name: str, family_uuid: str) -> bool:
    """Whether the family has small or structural variant rows on ``assembly_name``, under any
    project. An assembly whose tables were never made has none: they are not made here."""
    dataset = _require_clickhouse_identifier(assembly_name)
    tables = {
        f"{dataset}/SNV_INDEL/entries": _small_table_name(assembly_name, "entries"),
        f"{dataset}/SV/entries": _structural_table_name(assembly_name, "entries"),
    }
    made = await _execute(
        "SELECT name FROM system.tables WHERE database = %(database)s AND name IN %(names)s",
        {"database": settings.clickhouse_database, "names": tuple(tables)},
    )
    for (name,) in made or []:
        table = tables[str(name)]
        rows = await _execute(
            f"SELECT 1 FROM {table} WHERE family_guid = %(family_guid)s AND sign = 1 LIMIT 1",
            {"family_guid": family_uuid},
        )
        if rows:
            return True
    return False


async def copy_family_variants_to_projects(
    assembly_name: str,
    family_uuid: str,
    *,
    project_ids: Sequence[str],
    linked_project_ids: Sequence[str],
) -> bool:
    """Store the family's small and structural variants under every project of
    ``project_ids`` (``unassigned`` when it is empty) before the family is linked to them:
    the first step of a change of its projects. Returns whether anything was written.

    ``linked_project_ids`` are the projects the family is linked to until the change commits.
    Their rows are current: every write of the family's variants writes under each of them.
    Per callset (``source``), one project's rows (:func:`_copy_origin`) are copied:

    * to a project the family is not linked to yet, in place of any rows it holds there:
      those can only be left over from a change that did not finish, and no write has kept
      them current since;
    * to a linked project that holds none of the callset: an import that adds a project to a
      family links it first and writes only the callsets it imports.

    A linked project's rows are never deleted here, so a step that fails part-way leaves every
    project the family is linked to as it was: a copy whose insert fails removes what it may
    have written of the callset (:func:`_copy_callset`). The rows of the projects the family
    leaves go once it has left them (:func:`prune_family_variant_projects`). The caller holds
    the family's variant-write locks, both types (``family_variant_write_lock``).
    """
    await ensure_clickhouse_variant_tables(assembly_name)
    await _before_entries_write(assembly_name, family_uuid)
    targets = _normalized_project_ids(project_ids)
    linked = set(_normalized_project_ids(linked_project_ids))
    written: set[str] = set()
    try:
        for kind, table, columns in _project_scoped_entry_tables(assembly_name):
            by_source = await _family_rows_by_source_and_project(table, family_uuid)
            for source, stored in sorted(by_source.items()):
                origin = _copy_origin(stored, linked)
                if origin is None:
                    continue
                for project in targets:
                    if project == origin or (project in linked and project in stored):
                        continue
                    params = {"family_guid": family_uuid, "source": source, "origin": origin, "project": project}
                    await _copy_callset(table, columns, params, replace=project in stored)
                    written.add(kind)
    finally:
        # What was copied is counted, and its cached reads dropped, also when the copy of a
        # later callset failed.
        if _SMALL in written:
            # Counted per project from the entries; it moves the data version too.
            await refresh_family_small_variant_summaries(assembly_name, family_uuid)
        if _STRUCTURAL in written:
            await _rebuild_family_cohort_sites(assembly_name, family_uuid)
            await bump_family_structural_variant_data_version(assembly_name, family_uuid)
    return bool(written)


async def _copy_callset(table: str, columns: Sequence[str], params: dict[str, Any], *, replace: bool) -> None:
    """Copy the family's rows of one callset (``params["source"]``) from the project
    ``params["origin"]`` to ``params["project"]``, deleting first what the project holds of it
    when ``replace``.

    ClickHouse writes an ``INSERT … SELECT`` in blocks, so one that fails may have written part
    of the callset, and the project held none of it before: a part no reader can tell from
    the whole, which a later copy would leave as it is in a project the family is linked to.
    So what the project holds of the callset goes again, and the insert's error is raised. A
    delete that fails as well is logged by its kind. The insert is not retried on a transient
    error: it may have taken effect before its answer was lost, and a second run would store
    the callset twice."""
    delete = (
        f"ALTER TABLE {table} DELETE WHERE family_guid = %(family_guid)s "
        "AND project_guid = %(project)s AND source = %(source)s "
        "SETTINGS mutations_sync = 1"
    )
    if replace:
        await _execute(delete, params)
    selected = ", ".join("%(project)s" if column == "project_guid" else f"`{column}`" for column in columns)
    try:
        await _execute(
            f"INSERT INTO {table} ({', '.join(f'`{column}`' for column in columns)}) "
            f"SELECT {selected} FROM {table} "
            "WHERE family_guid = %(family_guid)s AND project_guid = %(origin)s "
            "AND source = %(source)s AND sign = 1",
            params,
            retry=False,
        )
    except Exception:
        try:
            await _execute(delete, params)
        except Exception as cleanup_error:  # noqa: BLE001 - the insert's error is raised; no values logged
            logger.warning(
                "Could not remove what a failed copy of a family's callset to a project wrote: %s",
                describe_error(cleanup_error),
            )
        raise


async def prune_family_variant_projects(
    assembly_name: str,
    family_uuid: str,
    *,
    project_ids: Sequence[str],
) -> bool:
    """Delete the family's small and structural variant rows stored under any project but
    ``project_ids`` (``unassigned`` when it is empty): the last step of a change of its
    projects, once the family has left the others. Returns whether anything was deleted.

    No reader of the family looks there, so such rows only take room, and a family linked to
    that project again later gets a fresh copy (:func:`copy_family_variants_to_projects`).
    The caller holds the family's variant-write locks, both types.
    """
    await ensure_clickhouse_variant_tables(assembly_name)
    params: dict[str, Any] = {
        "family_guid": family_uuid,
        "keep": tuple(_normalized_project_ids(project_ids)),
    }
    deleted: set[str] = set()
    for kind, table, _columns in _project_scoped_entry_tables(assembly_name):
        left = await _execute(
            f"SELECT 1 FROM {table} WHERE family_guid = %(family_guid)s "
            "AND project_guid NOT IN %(keep)s LIMIT 1",
            params,
        )
        if not left:
            continue
        if kind == _SMALL:
            await _before_entries_write(assembly_name, family_uuid)
        await _execute(
            f"ALTER TABLE {table} DELETE WHERE family_guid = %(family_guid)s "
            "AND project_guid NOT IN %(keep)s SETTINGS mutations_sync = 1",
            params,
        )
        deleted.add(kind)
    if _SMALL in deleted:
        await refresh_family_small_variant_summaries(assembly_name, family_uuid)
    if _STRUCTURAL in deleted:
        await _rebuild_family_cohort_sites(assembly_name, family_uuid)
        await bump_family_structural_variant_data_version(assembly_name, family_uuid)
    return bool(deleted)


async def count_family_small_variants(
    assembly_name: str,
    family_uuid: str,
    *,
    project_ids: Sequence[str] | None = None,
    source: str | None = None,
) -> int:
    await ensure_clickhouse_variant_tables(assembly_name)
    clauses = ["family_guid = %(family_guid)s", "sign = 1"]
    params: dict[str, Any] = {"family_guid": family_uuid}
    if project_ids:
        clauses.append("project_guid IN %(project_ids)s")
        params["project_ids"] = tuple(_normalized_project_ids(project_ids))
    if source is not None:
        clauses.append("source = %(source)s")
        params["source"] = source
    rows = await _execute(
        f"""
        SELECT count()
        FROM (
            SELECT key
            FROM {_small_table_name(assembly_name, 'entries')}
            WHERE {' AND '.join(clauses)}
            GROUP BY key
        )
        """,
        params,
    )
    return int(rows[0][0]) if rows else 0


async def family_small_variant_call_samples(
    assembly_name: str,
    family_uuid: str,
    *,
    source: str,
) -> set[str]:
    """The ID of every sample a call of the family's ``source`` rows names."""
    await ensure_clickhouse_variant_tables(assembly_name)
    rows = await _execute(
        f"""
        SELECT DISTINCT sample_id
        FROM {_small_table_name(assembly_name, 'entries')}
        ARRAY JOIN `calls.sampleId` AS sample_id
        WHERE family_guid = %(family_guid)s AND sign = 1 AND source = %(source)s
        """,
        {"family_guid": family_uuid, "source": source},
    )
    return {str(row[0]) for row in rows if row[0]}


async def count_family_small_variants_by_sample(
    assembly_name: str,
    family_uuid: str,
    *,
    sample_ids: Sequence[str],
    project_ids: Sequence[str] | None = None,
) -> dict[str, int]:
    deduped_sample_ids = list(dict.fromkeys(str(sample_id).strip() for sample_id in sample_ids if str(sample_id).strip()))
    if not deduped_sample_ids:
        return {}
    await ensure_clickhouse_variant_tables(assembly_name)
    clauses = [
        "family_guid = %(family_guid)s",
        "sign = 1",
        "sample_id IN %(sample_ids)s",
    ]
    params: dict[str, Any] = {
        "family_guid": family_uuid,
        "sample_ids": tuple(deduped_sample_ids),
    }
    if project_ids:
        clauses.append("project_guid IN %(project_ids)s")
        params["project_ids"] = tuple(_normalized_project_ids(project_ids))
    is_alt = clickhouse_genotype_condition("gt", ALT_CLASSES, param="gt_alt", params=params)
    rows = await _execute(
        f"""
        SELECT sample_id, countDistinctIf(key, {is_alt})
        FROM {_small_table_name(assembly_name, 'entries')}
        ARRAY JOIN `calls.sampleId` AS sample_id, `calls.gt` AS gt
        WHERE {' AND '.join(clauses)}
        GROUP BY sample_id
        """,
        params,
    )
    return {str(sample_id): int(count) for sample_id, count in rows}


async def count_family_structural_variants(
    assembly_name: str,
    family_uuid: str,
    *,
    project_ids: Sequence[str] | None = None,
    source: str | None = None,
) -> int:
    await ensure_clickhouse_variant_tables(assembly_name)
    clauses = ["family_guid = %(family_guid)s", "sign = 1"]
    params: dict[str, Any] = {"family_guid": family_uuid}
    if project_ids:
        clauses.append("project_guid IN %(project_ids)s")
        params["project_ids"] = tuple(_normalized_project_ids(project_ids))
    if source is not None:
        clauses.append("source = %(source)s")
        params["source"] = source
    rows = await _execute(
        f"""
        SELECT count()
        FROM (
            SELECT key
            FROM {_structural_table_name(assembly_name, 'entries')}
            WHERE {' AND '.join(clauses)}
            GROUP BY key
        )
        """,
        params,
    )
    return int(rows[0][0]) if rows else 0


async def count_family_structural_variants_by_sample(
    assembly_name: str,
    family_uuid: str,
    *,
    sample_ids: Sequence[str],
    project_ids: Sequence[str] | None = None,
    source: str | None = None,
) -> dict[str, int]:
    deduped_sample_ids = list(dict.fromkeys(str(sample_id).strip() for sample_id in sample_ids if str(sample_id).strip()))
    if not deduped_sample_ids:
        return {}
    await ensure_clickhouse_variant_tables(assembly_name)
    clauses = [
        "family_guid = %(family_guid)s",
        "sign = 1",
        "sampleId IN %(sample_ids)s",
    ]
    params: dict[str, Any] = {
        "family_guid": family_uuid,
        "sample_ids": tuple(deduped_sample_ids),
    }
    if project_ids:
        clauses.append("project_guid IN %(project_ids)s")
        params["project_ids"] = tuple(_normalized_project_ids(project_ids))
    if source is not None:
        clauses.append("source = %(source)s")
        params["source"] = source
    rows = await _execute(
        f"""
        SELECT sampleId, countDistinct(key)
        FROM {_structural_table_name(assembly_name, 'entries')}
        ARRAY JOIN `calls.sampleId` AS sampleId
        WHERE {' AND '.join(clauses)}
        GROUP BY sampleId
        """,
        params,
    )
    return {str(sample_id): int(count) for sample_id, count in rows}

