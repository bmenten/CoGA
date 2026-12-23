"""Snapshot/restore of a family's ClickHouse variant + interval data.

ClickHouse writes are non-transactional, and overwrite-mode import is
delete-then-insert (``delete_family_small_variants`` /
``replace_family_structural_variants`` pre-clear before insert). So a failed
overwrite of a PRE-EXISTING family can destroy its prior variant rows and leave
nothing but the ``import_incomplete`` flag behind.

This module provides a pre-import snapshot of the family-scoped ClickHouse rows
(mechanism A: per-import backup tables filled via ``INSERT … SELECT``) and a
restore path, so a failed overwrite can be rolled back to the family's exact
pre-import ClickHouse state instead of being left flagged-but-partially-modified.

Scope is deliberately ClickHouse-only:
  * The summary tables (``family_variant_summary`` / ``family_sample_variant_summary``)
    are rebuildable from ``SNV_INDEL/entries`` and are recomputed on restore rather
    than snapshotted.
  * The shared, additively-keyed tables (``variants/details`` / ``annotations`` /
    ``annotation_index`` / ``gene_index`` on the SNV side) are NOT family-scoped and
    are never cleared by ``delete_family_*`` — so they are out of scope here too.
  * Postgres-resident data (provenance, ``sample_interval_track_sources``, paraphase,
    repeats) is written through the SQLAlchemy session and is not covered here.

A backup table is named after the import that owns it,
``<assembly>/SNAPSHOT/<owner>/<table>``: the owner is the import's key (its job's id, or
``run-<hex>`` for an import run outside a job). The import drops its backups when it
ends. One whose process stopped part-way cannot: the worker that ends its job drops them
(``list_import_backup_tables`` with the job's id, then ``drop_import_backup_tables``), and
startup drops every backup no running import owns (``orphaned_import_backups``). Such a
backup is of no further use: the family cannot be put back from it, as the Postgres half
of the snapshot was in the stopped process's memory and other writes of the family may
have run since; the family stays marked until an import completes it.

An import whose process is alive but whose heartbeat went stale is ended the same way, and
may reach its restore before its heartbeat stops it, its backups dropped. A restore
therefore checks that every backup table it needs exists before its first delete, and
deletes nothing when one is missing (``FamilyRestoreRefused``).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
import re
from uuid import uuid4

from ..core.clickhouse import execute_clickhouse
from ..core.coga_logging import describe_error
from ..core.config import settings
from .clickhouse_interval_tracks import bump_family_interval_data_version, ensure_clickhouse_interval_table
from .clickhouse_variant_ids import _require_clickhouse_identifier
from .clickhouse_variant_ddl import _SMALL_VARIANT_ENTRY_COLUMNS_DDL
from .clickhouse_variant_storage import (
    begin_family_small_variant_write,
    bump_family_structural_variant_data_version,
    ensure_clickhouse_variant_tables,
    refresh_family_small_variant_summaries,
)

logger = logging.getLogger(__name__)

# Family-scoped ClickHouse tables that an overwrite can destroy, addressed by their
# path suffix under the assembly dataset key. These MUST match the paths used by the
# ingestion/delete helpers (``_small_table_name`` / ``_structural_table_name`` /
# ``_interval_table_name``); every one carries a ``family_guid`` column.
_FAMILY_TABLE_RELS: tuple[str, ...] = (
    "SNV_INDEL/entries",
    "SV/entries",
    "SV/variants/details",
    "SV/key_lookup",
    "SV/cohort_sites",
    "INTERVAL/entries",
)

# The owner segment of a backup's name: an import's key (a job's uuid, ``run-<hex>``), or
# the random token of a backup made without one (``_snapshot_owner``).
_OWNER = re.compile(r"^[0-9A-Za-z][0-9A-Za-z-]{0,63}$")
# A backup table's name, as _snapshot_specs makes it; the dataset is
# clickhouse_dataset_key's output.
_BACKUP_NAME = re.compile(
    r"^(?P<dataset>[A-Za-z0-9._-]+)/SNAPSHOT/(?P<owner>[^/]+)/(?P<rel>.+)$"
)
# An import job's id: backups so owned are kept while the job may still run.
_JOB_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


@dataclass
class FamilyClickHouseSnapshot:
    """A captured pre-import copy of one family's ClickHouse rows.

    ``specs`` pairs each live source table with the backup table holding this
    family's snapshotted rows. Always paired with ``discard_family_clickhouse_snapshot``
    (on success, after restore, or on restore failure) so backup tables never leak.
    """

    assembly_name: str
    family_uuid: str
    token: str
    specs: list[tuple[str, str]]

    def tables(self, rel: str) -> tuple[str, str]:
        """The live table ``rel`` (one of ``_FAMILY_TABLE_RELS``) and the backup of the family's
        rows in it."""
        return self.specs[_FAMILY_TABLE_RELS.index(rel)]


class FamilyRestoreRefused(RuntimeError):
    """A restore that deleted nothing: a backup table it needs is missing, so the family
    keeps what the import left."""


def _snapshot_owner(owner: str | None) -> str:
    """The owner segment of a new backup's name: the import's key, or a random token."""
    token = owner or uuid4().hex
    if not _OWNER.match(token):
        raise ValueError(f"Not an import key a backup can be named after: {token!r}")
    return token


def _backup_table_names(assembly_name: str, token: str) -> list[str]:
    """The names of a snapshot's backup tables, in ``_FAMILY_TABLE_RELS`` order: as
    ``system.tables`` lists them, without the database."""
    dataset = _require_clickhouse_identifier(assembly_name)
    return [f"{dataset}/SNAPSHOT/{token}/{rel}" for rel in _FAMILY_TABLE_RELS]


def live_family_table(assembly_name: str, rel: str) -> str:
    """The live table ``rel`` (one of ``_FAMILY_TABLE_RELS``) of an assembly."""
    return f"{settings.clickhouse_database}.`{_require_clickhouse_identifier(assembly_name)}/{rel}`"


def _snapshot_specs(assembly_name: str, token: str) -> list[tuple[str, str]]:
    return [
        (live_family_table(assembly_name, rel), f"{settings.clickhouse_database}.`{backup}`")
        for rel, backup in zip(
            _FAMILY_TABLE_RELS, _backup_table_names(assembly_name, token), strict=True
        )
    ]


_PROJECT_SCOPED_RELS = frozenset({"SNV_INDEL/entries", "SV/entries"})


def _snapshot_query_settings() -> dict[str, int]:
    """Dedicated non-interactive execution timeout for snapshot and restore queries."""
    return {"max_execution_time": int(settings.clickhouse_snapshot_timeout_seconds)}


def _backup_create_ddl(rel: str, source: str, backup: str) -> str:
    """Create a throwaway backup table without heavy skip-indexes or projections."""
    if rel == "SNV_INDEL/entries":
        return (
            f"CREATE TABLE {backup} ({_SMALL_VARIANT_ENTRY_COLUMNS_DDL}) "
            "ENGINE = MergeTree ORDER BY tuple()"
        )
    return f"CREATE TABLE {backup} AS {source}"


async def snapshot_family_clickhouse_state(
    assembly_name: str,
    family_uuid: str,
    *,
    owner: str | None = None,
    project_ids: Sequence[str] | None = None,
) -> FamilyClickHouseSnapshot:
    """Copy the family's rows out of every family-scoped ClickHouse table.

    Throwaway ``SNV_INDEL/entries`` backup tables omit the source's skip-indexes and
    recurrence projection, and project-scoped tables prune by ``project_guid`` when
    ``project_ids`` is given. On partial failure the already-created backups are dropped
    before re-raising, so nothing leaks. The fill is not retried on a transient error: a
    second run could store the rows twice.

    ``owner`` is the import's key, which names the backup tables: a backup the import
    could not drop (its process stopped) is then found by it. Without one the tables
    carry a random token.
    """
    token = _snapshot_owner(owner)
    await ensure_clickhouse_variant_tables(assembly_name)
    await ensure_clickhouse_interval_table(assembly_name)
    snapshot = FamilyClickHouseSnapshot(
        assembly_name=assembly_name,
        family_uuid=str(family_uuid),
        token=token,
        specs=_snapshot_specs(assembly_name, token),
    )
    project_tuple = tuple(dict.fromkeys(str(pid) for pid in (project_ids or ()) if str(pid)))
    try:
        for rel, (source, backup) in zip(_FAMILY_TABLE_RELS, snapshot.specs, strict=True):
            await execute_clickhouse(_backup_create_ddl(rel, source, backup))
            params: dict[str, object] = {"family_guid": snapshot.family_uuid}
            where = "WHERE family_guid = %(family_guid)s"
            if project_tuple and rel in _PROJECT_SCOPED_RELS:
                where += " AND project_guid IN %(project_ids)s"
                params["project_ids"] = project_tuple
            await execute_clickhouse(
                f"INSERT INTO {backup} SELECT * FROM {source} {where}",
                params,
                retry=False,
                query_settings=_snapshot_query_settings(),
            )
    except Exception:
        await discard_family_clickhouse_snapshot(snapshot)
        raise
    return snapshot


async def _missing_backup_tables(snapshot: FamilyClickHouseSnapshot) -> list[str]:
    """The tables of the snapshot's backup that the database does not hold, as
    ``_FAMILY_TABLE_RELS`` names them; one bound query over ``system.tables``. The
    snapshot's ``specs`` are made from the same assembly and owner (``_snapshot_specs``)."""
    names = _backup_table_names(snapshot.assembly_name, snapshot.token)
    rows = await execute_clickhouse(
        """
        SELECT name
        FROM system.tables
        WHERE database = %(database)s AND name IN %(names)s
        """,
        {"database": settings.clickhouse_database, "names": tuple(names)},
    )
    present = {str(row[0]) for row in rows or []}
    return [rel for rel, name in zip(_FAMILY_TABLE_RELS, names, strict=True) if name not in present]


async def restore_family_clickhouse_state(snapshot: FamilyClickHouseSnapshot) -> None:
    """Roll every family-scoped table back to the snapshot.

    First, before anything is deleted, every backup table must exist: they can be gone
    when the worker that ended the import's job as interrupted dropped them while the
    import still ran. If one is missing, nothing is deleted and ``FamilyRestoreRefused``
    is raised: the family keeps what the import left. Otherwise, for each table:
    synchronously delete the family's current rows (whatever the failed import wrote)
    then re-insert the snapshotted rows. The rebuildable small-variant summaries are
    recomputed from the restored ``entries`` afterwards, which also moves the
    small-variant data version; the SV and interval data versions are moved explicitly, since
    the restore rewrites those tables without the storage helpers. Raises on any failure so
    the caller can fall back to the incomplete flag; any failure but
    ``FamilyRestoreRefused`` may come after a delete.
    """
    missing = await _missing_backup_tables(snapshot)
    if missing:
        raise FamilyRestoreRefused(
            f"The import's backup of the family lacks {len(missing)} of its "
            f"{len(_FAMILY_TABLE_RELS)} tables ({', '.join(missing)}), so the restore "
            "deleted nothing."
        )
    family_guid = snapshot.family_uuid
    # Detach from the carrier summary AND mark the family's small-variant data version as
    # unsettled before mutating any table so concurrent readers never cache half-restored state.
    await begin_family_small_variant_write(snapshot.assembly_name, family_guid)
    sv_mutated = False
    interval_mutated = False
    try:
        for source, backup in snapshot.specs:
            if "/SV/" in source:
                sv_mutated = True
            elif "/INTERVAL/" in source:
                interval_mutated = True
            await execute_clickhouse(
                f"ALTER TABLE {source} DELETE WHERE family_guid = %(family_guid)s "
                "SETTINGS mutations_sync = 1",
                {"family_guid": family_guid},
                query_settings=_snapshot_query_settings(),
            )
            insert_sql = f"INSERT INTO {source} SELECT * FROM {backup}"
            if source.endswith("/SNV_INDEL/entries`"):
                insert_sql += " SETTINGS optimize_on_insert = 0"
            await execute_clickhouse(
                insert_sql,
                retry=False,
                query_settings=_snapshot_query_settings(),
            )
        # Summaries are not snapshotted (they are derived); rebuild them from the
        # now-restored SNV entries so counts match the restored data exactly.
        await refresh_family_small_variant_summaries(snapshot.assembly_name, family_guid)
    finally:
        # Bump SV and interval data versions even if a later table fails so no stale SV->gene
        # index or interval cache survives a partial restore.
        if sv_mutated:
            await bump_family_structural_variant_data_version(snapshot.assembly_name, family_guid)
        if interval_mutated:
            await bump_family_interval_data_version(snapshot.assembly_name, [family_guid])


async def discard_family_clickhouse_snapshot(
    snapshot: FamilyClickHouseSnapshot,
) -> None:
    """Drop the backup tables. Best-effort: a leaked backup must never fail an import."""
    for _source, backup in snapshot.specs:
        try:
            await execute_clickhouse(f"DROP TABLE IF EXISTS {backup} SYNC")
        except Exception as exc:  # noqa: BLE001 - cleanup must not mask the import outcome
            logger.warning(
                "Failed to drop import snapshot backup table %s (%s)",
                backup,
                describe_error(exc),
            )


@dataclass(frozen=True)
class ImportBackupTable:
    """An import's backup table, as ``system.tables`` lists it."""

    name: str
    owner: str
    # When ClickHouse last changed its metadata (its creation, for a backup); None if unread.
    modified_at: datetime | None


async def list_import_backup_tables(owner: str | None = None) -> list[ImportBackupTable]:
    """The import backup tables in the database: every one, or ``owner``'s.

    Only names in the form ``_snapshot_specs`` makes -- a dataset key, the SNAPSHOT
    segment, an owner and one of the family-scoped tables -- so a name listed here is
    safe to put in a statement.
    """
    rows = await execute_clickhouse(
        """
        SELECT name, metadata_modification_time
        FROM system.tables
        WHERE database = %(database)s AND name LIKE %(pattern)s
        """,
        {"database": settings.clickhouse_database, "pattern": "%/SNAPSHOT/%"},
    )
    tables: list[ImportBackupTable] = []
    for name, modified_at in rows or []:
        match = _BACKUP_NAME.match(str(name))
        if (
            match is None
            or not _OWNER.match(match["owner"])
            or match["rel"] not in _FAMILY_TABLE_RELS
        ):
            continue
        if owner is not None and match["owner"] != owner:
            continue
        if isinstance(modified_at, datetime) and modified_at.tzinfo is None:
            # ClickHouse DateTime values come back naive, in UTC.
            modified_at = modified_at.replace(tzinfo=timezone.utc)
        tables.append(
            ImportBackupTable(
                name=str(name),
                owner=match["owner"],
                modified_at=modified_at if isinstance(modified_at, datetime) else None,
            )
        )
    return sorted(tables, key=lambda table: table.name)


def is_job_owned(table: ImportBackupTable) -> bool:
    """Whether the backup's owner is an import job (its id), not a run outside a job."""
    return bool(_JOB_ID.match(table.owner))


def orphaned_import_backups(
    tables: Iterable[ImportBackupTable],
    *,
    running_jobs: set[str],
    now: datetime,
    grace: timedelta,
) -> list[ImportBackupTable]:
    """The backups no running import owns.

    A backup owned by an import job is kept while that job is queued, validating or
    running (``running_jobs``: a stopped import's job stays running until a worker ends
    it, and drops its backups then); once the job has ended, or is gone, its import can no
    longer use it. One owned by an import run outside a job, or by no import (a random
    token), is kept for ``grace`` after it was made, as nothing records whether that import
    still runs; one whose age cannot be read is kept.
    """
    orphaned: list[ImportBackupTable] = []
    for table in tables:
        if is_job_owned(table):
            if table.owner not in running_jobs:
                orphaned.append(table)
        elif table.modified_at is not None and now - table.modified_at > grace:
            orphaned.append(table)
    return orphaned


async def drop_import_backup_tables(tables: Iterable[ImportBackupTable]) -> list[str]:
    """Drop these backup tables; returns those dropped. Best-effort, table by table: one
    that cannot be dropped is logged and left for the next attempt."""
    dropped: list[str] = []
    for table in tables:
        try:
            await execute_clickhouse(
                f"DROP TABLE IF EXISTS {settings.clickhouse_database}.`{table.name}` SYNC"
            )
        except Exception:  # left for the next attempt; never fails the caller
            logger.warning("Failed to drop import backup table %s", table.name, exc_info=True)
            continue
        dropped.append(table.name)
    return dropped
