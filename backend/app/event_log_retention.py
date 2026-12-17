"""Retention of the request audit and the UI-event log: export, then remove, each expired month.

``audit_log_events`` and ``ui_events`` are partitioned by calendar month (UTC) on ``created_at``
(04_traceability.sql). A month is expired when every row it can hold is older than its table's
term (``AUDIT_LOG_RETENTION_MONTHS``, ``UI_EVENT_RETENTION_MONTHS``): when that many whole months
have followed it. For each expired month, oldest first, the command

1. exports the month to ``EVENT_LOG_EXPORT_DIR/<table>/<table>_<YYYY-MM>.csv.gz``: every column,
   a header row, the rows in ``(created_at, id)`` order (Postgres ``COPY … CSV HEADER``, UTF-8,
   gzip), beside ``<file>.sha256``, the SHA-256 of the file in ``sha256sum`` format;
2. verifies the export: the file on disk has that SHA-256, its header names the table's columns,
   and it holds as many rows as the export wrote;
3. in one transaction, detaches the month's partition, finds it holds the exported rows, appends
   what it removes (table, month, row count, the export's SHA-256 and file) to the hash-chained
   clinical audit trail (chain ``system:event-log-retention``), and drops the partition.

A failed step stops the run before the month is removed; the months already removed stay
removed, each with its audit entry. ``--dry-run`` lists what a run would export and remove and
changes nothing.

It runs as the table owner, never as ``coga_app`` (which may not detach or drop a partition) and
never inside the API: ``python -m app.event_log_retention [--dry-run]``, on a schedule
(docs/deployment-vm.md, "Retention of the event logs"). Nothing is removed unless it runs, and it
removes nothing while ``EVENT_LOG_EXPORT_DIR`` is empty.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import gzip
import hashlib
import io
import os
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .core.coga_logging import error_text
from .core.config import settings
from .core.postgres import close_postgres_engine, get_postgres_sessionmaker, wait_for_postgres
from .core.postgres_migrations import APP_ROLE
from .services.clinical_audit_service import record_clinical_event

RETENTION_AUDIT_CHAIN = "system:event-log-retention"
RETENTION_ACTION = "event_log_month_removed"
_ACTOR = "event-log-retention"

# The partitions event_log_partition makes (04_traceability.sql). A name of this pattern is a
# constant of the schema's, safe to name in the DDL below.
_PARTITION_NAME = re.compile(r"(audit_log_events|ui_events)_p(\d{4})(\d{2})")

_PARTITIONS_SQL = text(
    """
    SELECT child.relname
    FROM pg_inherits
    JOIN pg_class parent ON parent.oid = pg_inherits.inhparent
    JOIN pg_class child ON child.oid = pg_inherits.inhrelid
    JOIN pg_namespace ns ON ns.oid = parent.relnamespace
    WHERE ns.nspname = 'public' AND parent.relname IN ('audit_log_events', 'ui_events')
    ORDER BY child.relname
    """
)

_COLUMNS_SQL = text(
    """
    SELECT attname FROM pg_attribute
    WHERE attrelid = CAST(:table AS regclass) AND attnum > 0 AND NOT attisdropped
    ORDER BY attnum
    """
)

_COPY_CHUNK = 1 << 20


class RetentionRefused(RuntimeError):
    """The run stopped before removing a month: a refusal, or an export that did not verify."""


@dataclass(frozen=True, slots=True, order=True)
class EventLogMonth:
    """One month's partition of an event log."""

    year: int
    month: int
    table: str

    @property
    def partition(self) -> str:
        return f"{self.table}_p{self.year:04d}{self.month:02d}"

    @property
    def label(self) -> str:
        return f"{self.year:04d}-{self.month:02d}"


@dataclass(frozen=True, slots=True)
class MonthExport:
    path: Path
    rows: int
    sha256: str


def retention_months(table: str) -> int:
    """The table's term, in months (core/config.py, which refuses a term below its floor)."""
    return {
        "audit_log_events": settings.audit_log_retention_months,
        "ui_events": settings.ui_event_retention_months,
    }[table]


def _month_number(year: int, month: int) -> int:
    return year * 12 + month - 1


def is_expired(month: EventLogMonth, now: datetime) -> bool:
    """Whether every row the month can hold is older than its table's term: its last moment
    lies more than the term before ``now``, that is, the term's months have all followed it
    and the month after them has begun (in UTC)."""
    utc = now.astimezone(timezone.utc)
    return _month_number(month.year, month.month) + retention_months(month.table) < _month_number(utc.year, utc.month)


async def event_log_months(session: AsyncSession) -> list[EventLogMonth]:
    """The partitions of both event logs, oldest first. A partition not named as
    event_log_partition names one is refused: the command removes only months it knows."""
    months: list[EventLogMonth] = []
    for name in (await session.execute(_PARTITIONS_SQL)).scalars():
        match = _PARTITION_NAME.fullmatch(name)
        if match is None:
            raise RetentionRefused(f"The event logs hold a partition the retention does not know: {name}.")
        months.append(EventLogMonth(int(match.group(2)), int(match.group(3)), match.group(1)))
    return sorted(months)


async def _count_rows(session: AsyncSession, month: EventLogMonth) -> int:
    return int((await session.execute(text(f'SELECT count(*) FROM "{month.partition}"'))).scalar_one())


async def _columns(session: AsyncSession, table: str) -> list[str]:
    return list((await session.execute(_COLUMNS_SQL, {"table": table})).scalars())


def export_path(folder: Path, month: EventLogMonth) -> Path:
    return folder / month.table / f"{month.table}_{month.label}.csv.gz"


class _HashingWriter(io.RawIOBase):
    """A file the export writes through, which hashes the bytes it is given."""

    def __init__(self, handle: io.BufferedWriter) -> None:
        super().__init__()
        self.handle = handle
        self.digest = hashlib.sha256()

    def writable(self) -> bool:
        return True

    def write(self, data: Any) -> int:
        self.digest.update(data)
        return self.handle.write(data)


def _fsync_dir(folder: Path) -> None:
    descriptor = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_COPY_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _csv_records(path: Path) -> Iterator[list[str]]:
    with gzip.open(path, "rb") as compressed:
        yield from csv.reader(io.TextIOWrapper(compressed, encoding="utf-8", newline=""))


async def export_month(session: AsyncSession, month: EventLogMonth, folder: Path) -> MonthExport:
    """Write the month to its export file and checksum, each in place only once complete and
    on disk (written beside it, synced, then renamed)."""
    target = export_path(folder, month)
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    driver = (await (await session.connection()).get_raw_connection()).driver_connection
    assert driver is not None  # the session's connection is checked out, so it has asyncpg's
    with partial.open("wb") as handle:
        hashed = _HashingWriter(handle)
        # mtime 0: the file's bytes are those of its rows alone.
        with gzip.GzipFile(fileobj=hashed, mode="wb", mtime=0) as compressed:

            async def sink(data: bytes) -> None:
                compressed.write(data)

            status = await driver.copy_from_query(
                f'SELECT * FROM "{month.partition}" ORDER BY created_at, id',
                output=sink,
                format="csv",
                header=True,
                encoding="utf-8",
            )
        handle.flush()
        os.fsync(handle.fileno())
    partial.replace(target)
    sha256 = hashed.digest.hexdigest()
    with target.with_name(target.name + ".sha256").open("w", encoding="ascii") as checksum:
        checksum.write(f"{sha256}  {target.name}\n")
        checksum.flush()
        os.fsync(checksum.fileno())
    _fsync_dir(target.parent)
    # asyncpg answers COPY's own status, "COPY <rows>".
    return MonthExport(target, int(status.split()[-1]), sha256)


def verify_export(export: MonthExport, columns: list[str]) -> None:
    """Refuse an export whose file on disk is not the one written, or does not hold the rows."""
    if _file_sha256(export.path) != export.sha256:
        raise RetentionRefused(f"The export {export.path.name} does not have the checksum it was written with.")
    # A field is as long as its column's value, and the request audit's error text has no bound.
    field_limit = csv.field_size_limit(sys.maxsize)
    try:
        records = _csv_records(export.path)
        if next(records, None) != columns:
            raise RetentionRefused(f"The export {export.path.name} does not name its table's columns.")
        if sum(1 for _ in records) != export.rows:
            raise RetentionRefused(f"The export {export.path.name} does not hold the rows it was written with.")
    finally:
        csv.field_size_limit(field_limit)


async def remove_month(session: AsyncSession, month: EventLogMonth, export: MonthExport) -> None:
    """Detach and drop the month's partition, and record it on the clinical audit trail, in one
    transaction: committed whole, or the partition is left in its table."""
    await session.execute(text("SET LOCAL lock_timeout = '30s'"))
    await session.execute(text(f'ALTER TABLE "{month.table}" DETACH PARTITION "{month.partition}"'))
    rows = await _count_rows(session, month)
    if rows != export.rows:
        raise RetentionRefused(
            f"{month.table} {month.label} holds {rows} rows, its export {export.rows}: not removed."
        )
    record = {
        "table": month.table,
        "month": month.label,
        "rows": rows,
        "export_file": f"{month.table}/{export.path.name}",
        "export_sha256": export.sha256,
        "retention_months": retention_months(month.table),
    }
    await record_clinical_event(
        session,
        family_uuid=None,
        family_identifier=RETENTION_AUDIT_CHAIN,
        variant_id=None,
        actor=_ACTOR,
        actor_id=None,
        action=RETENTION_ACTION,
        summary=f"{month.table} {month.label} removed after its export ({rows} rows)",
        before=record,
        after=None,
    )
    await session.execute(text(f'DROP TABLE "{month.partition}"'))


@dataclass(frozen=True, slots=True)
class RetentionStep:
    month: EventLogMonth
    rows: int
    export: MonthExport | None  # None in a dry run


async def run_retention(*, dry_run: bool, now: datetime | None = None) -> list[RetentionStep]:
    """Export and remove every expired month (``dry_run``: only list them, with their rows),
    oldest first."""
    moment = now or datetime.now(timezone.utc)
    folder = Path(settings.event_log_export_dir)
    if not dry_run and not (settings.event_log_export_dir and folder.is_dir()):
        raise RetentionRefused("EVENT_LOG_EXPORT_DIR is not an existing folder: nothing is removed.")
    sessionmaker = get_postgres_sessionmaker()
    async with sessionmaker() as session:
        if (await session.execute(text("SELECT current_user"))).scalar_one() == APP_ROLE:
            raise RetentionRefused(f"The retention runs as the owner of the tables, not as {APP_ROLE}.")
        if dry_run:
            due = [month for month in await event_log_months(session) if is_expired(month, moment)]
            return [RetentionStep(month, await _count_rows(session, month), None) for month in due]
        await session.execute(text("SELECT ensure_event_log_partitions()"))
        await session.commit()
        due = [month for month in await event_log_months(session) if is_expired(month, moment)]
        columns = {table: await _columns(session, table) for table in {month.table for month in due}}
        await session.rollback()
    steps: list[RetentionStep] = []
    for month in due:
        async with sessionmaker() as session:
            export = await export_month(session, month, folder)
            await session.rollback()
        verify_export(export, columns[month.table])
        async with sessionmaker() as session:
            await remove_month(session, month, export)
            await session.commit()
        steps.append(RetentionStep(month, export.rows, export))
    return steps


def _describe(step: RetentionStep) -> str:
    if step.export is None:
        return f"would export and remove {step.month.table} {step.month.label} ({step.rows} rows)"
    return (
        f"removed {step.month.table} {step.month.label} ({step.rows} rows), "
        f"exported to {step.export.path} (sha256 {step.export.sha256})"
    )


async def _main(dry_run: bool) -> int:
    try:
        await wait_for_postgres()
        steps = await run_retention(dry_run=dry_run)
    except RetentionRefused as exc:
        print(f"event-log retention refused: {error_text(exc)}", file=sys.stderr)
        return 1
    finally:
        await close_postgres_engine()
    for step in steps:
        print(_describe(step))
    if not steps:
        print("no month of the event logs is past its retention term")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.event_log_retention", description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="list what would be exported and removed; change nothing")
    return asyncio.run(_main(parser.parse_args(argv).dry_run))


if __name__ == "__main__":
    raise SystemExit(main())
