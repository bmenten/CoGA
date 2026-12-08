"""The monthly partitions of the event logs and their retention, on real Postgres.

* The writers store events of the last moment of a month and the first of the next, each in its
  month's partition, and an event of a month whose partition is missing (made by
  ``ensure_event_log_partitions`` before the write).
* The retention command (``app.event_log_retention``), on partitions of months long past made for
  the test and a ``now`` that expires some of them: a dry run lists exactly the expired months and
  changes nothing; an export that does not verify, or no export folder, removes nothing; a run
  exports each expired month to a checksummed file holding its rows, removes exactly those
  months and records each removal on the hash-chained clinical audit trail, which verifies; a
  partition of a name the command does not know is refused.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.tests.integration._datastores import run_closing_stores

pytestmark = pytest.mark.integration

# Months long past, so no other test's rows are in them. With _NOW the request audit's term
# (120 months) expires 1990-01 and 1990-02, the UI-event log's (6 months) 1999-08.
_MONTHS = {
    "audit_log_events": ("1990-01", "1990-02", "1990-03"),
    "ui_events": ("1999-08", "1999-09"),
}
_EXPIRED = {("audit_log_events", "1990-01"), ("audit_log_events", "1990-02"), ("ui_events", "1999-08")}
_NOW = datetime(2000, 3, 15, tzinfo=timezone.utc)
_ROWS_PER_MONTH = 3
# A value with a comma, quotes and a line break, which the export's CSV quotes.
_ERROR_TEXT = 'line one, "quoted"\nline two'


def _at(label: str, day: int) -> datetime:
    year, month = label.split("-")
    return datetime(int(year), int(month), day, 12, tzinfo=timezone.utc)


async def _partitions(session: Any, table: str) -> set[str]:
    rows = await session.execute(
        text(
            "SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid "
            "WHERE i.inhparent = CAST(:t AS regclass)"
        ),
        {"t": table},
    )
    return set(rows.scalars())


async def _stage_months(session: Any) -> None:
    """The test's months, made again from empty, with a few rows each (written as the owner)."""
    for table in _MONTHS:
        for label in {label for labels in _MONTHS.values() for label in labels}:
            await session.execute(text(f"DROP TABLE IF EXISTS {table}_p{label.replace('-', '')}"))
    for table, labels in _MONTHS.items():
        for label in labels:
            await session.execute(
                text("SELECT event_log_partition(:table, :month)"), {"table": table, "month": _at(label, 1).date()}
            )
            for day in range(1, _ROWS_PER_MONTH + 1):
                if table == "audit_log_events":
                    await session.execute(
                        text(
                            "INSERT INTO audit_log_events (event_id, created_at, method, path, status_code, error) "
                            "VALUES (gen_random_uuid(), :at, 'GET', :path, 200, :error)"
                        ),
                        {"at": _at(label, day), "path": f"/api/r/{day}", "error": _ERROR_TEXT},
                    )
                else:
                    await session.execute(
                        text(
                            "INSERT INTO ui_events (event_id, created_at, event_type, label) "
                            "VALUES (gen_random_uuid(), :at, 'click', :label)"
                        ),
                        {"at": _at(label, day), "label": f"r{day}"},
                    )


def _stage() -> datetime:
    """Stage the months; the moment after which this test's audit entries are written."""
    from backend.app.core.postgres import get_postgres_sessionmaker

    async def body() -> None:
        async with get_postgres_sessionmaker()() as session:
            await _stage_months(session)
            await session.commit()

    run_closing_stores(body, init_schema=True)
    return datetime.now(timezone.utc)


def _state(since: datetime) -> dict[str, Any]:
    from backend.app.core.postgres import get_postgres_sessionmaker

    state: dict[str, Any] = {}

    async def body() -> None:
        async with get_postgres_sessionmaker()() as session:
            for table in _MONTHS:
                state[table] = await _partitions(session, table)
            state["audit"] = (
                await session.execute(
                    text(
                        "SELECT action, actor, before FROM clinical_audit_events "
                        "WHERE family_identifier = 'system:event-log-retention' AND created_at >= :since "
                        "ORDER BY created_at"
                    ),
                    {"since": since},
                )
            ).mappings().all()

    run_closing_stores(body)
    return state


def _owner_sql(sql: str) -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker

    async def body() -> None:
        async with get_postgres_sessionmaker()() as session:
            await session.execute(text(sql))
            await session.commit()

    run_closing_stores(body)


def _staged_partitions(table: str) -> set[str]:
    return {f"{table}_p{label.replace('-', '')}" for label in _MONTHS[table]}


def _run(**kwargs: Any) -> list[Any]:
    from backend.app.event_log_retention import run_retention

    steps: list[Any] = []

    async def body() -> None:
        steps.extend(await run_retention(now=_NOW, **kwargs))

    run_closing_stores(body)
    return steps


def test_the_writers_store_each_month_in_its_partition_and_make_a_missing_one() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services import audit_log_pg, event_pipeline, ui_event_pg

    now = datetime.now(timezone.utc)
    next_month = (now.replace(day=1, hour=0, minute=0, second=0, microsecond=0) + timedelta(days=32)).replace(day=1)
    marker = f"boundary-{uuid4().hex[:12]}"

    async def body() -> None:
        sessionmaker = get_postgres_sessionmaker()
        # Next month's partitions are missing, as after a month the writers did not write.
        async with sessionmaker() as session:
            for table in ("audit_log_events", "ui_events"):
                await session.execute(text(f"DROP TABLE IF EXISTS {table}_p{next_month:%Y%m}"))
            await session.commit()
        event_pipeline._partitioned_months.clear()
        last, first = next_month - timedelta(microseconds=1), next_month
        await audit_log_pg._insert_audit_log_rows(
            [
                audit_log_pg.AuditLogEventPayload(
                    method="GET", path=f"/api/{marker}/{name}", status_code=200, duration_ms=1, created_at=at
                )
                for name, at in (("last", last), ("first", first))
            ]
        )
        await ui_event_pg._insert_ui_event_rows(
            [
                ui_event_pg.UiEventPayload(event_type="click", label=f"{marker} {name}", created_at=at)
                for name, at in (("last", last), ("first", first))
            ]
        )
        async with sessionmaker() as session:
            audit = dict(
                (
                    await session.execute(
                        text("SELECT path, tableoid::regclass::text FROM audit_log_events WHERE path LIKE :p"),
                        {"p": f"/api/{marker}/%"},
                    )
                ).all()
            )
            ui = dict(
                (
                    await session.execute(
                        text("SELECT label, tableoid::regclass::text FROM ui_events WHERE label LIKE :p"),
                        {"p": f"{marker} %"},
                    )
                ).all()
            )
        assert audit == {
            f"/api/{marker}/last": f"audit_log_events_p{last:%Y%m}",
            f"/api/{marker}/first": f"audit_log_events_p{first:%Y%m}",
        }
        assert ui == {f"{marker} last": f"ui_events_p{last:%Y%m}", f"{marker} first": f"ui_events_p{first:%Y%m}"}

    run_closing_stores(body, init_schema=True)


def test_a_dry_run_lists_the_expired_months_and_changes_nothing(tmp_path, monkeypatch) -> None:
    from backend.app.core.config import settings

    monkeypatch.setattr(settings, "event_log_export_dir", str(tmp_path))
    since = _stage()

    steps = _run(dry_run=True)

    assert {(step.month.table, step.month.label) for step in steps} == _EXPIRED
    assert all(step.rows == _ROWS_PER_MONTH and step.export is None for step in steps)
    state = _state(since)
    for table in _MONTHS:
        assert _staged_partitions(table) <= state[table]
    assert state["audit"] == []
    assert list(tmp_path.iterdir()) == []


def test_no_month_is_removed_without_a_verified_export(tmp_path, monkeypatch) -> None:
    from backend.app import event_log_retention
    from backend.app.core.config import settings

    since = _stage()
    monkeypatch.setattr(settings, "event_log_export_dir", str(tmp_path / "missing"))
    with pytest.raises(event_log_retention.RetentionRefused):
        _run(dry_run=False)

    # The export is changed on disk after it was written: its checksum no longer matches.
    monkeypatch.setattr(settings, "event_log_export_dir", str(tmp_path))
    written = event_log_retention.export_month

    async def corrupted(session: Any, month: Any, folder: Path) -> Any:
        export = await written(session, month, folder)
        with export.path.open("ab") as handle:
            handle.write(b"\0")
        return export

    monkeypatch.setattr(event_log_retention, "export_month", corrupted)
    with pytest.raises(event_log_retention.RetentionRefused, match="checksum"):
        _run(dry_run=False)

    # A partition not named as event_log_partition names one: the run does not guess its month.
    _owner_sql(
        "CREATE TABLE ui_events_stray PARTITION OF ui_events "
        "FOR VALUES FROM ('1980-01-01 00:00:00+00') TO ('1980-02-01 00:00:00+00')"
    )
    try:
        with pytest.raises(event_log_retention.RetentionRefused, match="ui_events_stray"):
            _run(dry_run=True)
    finally:
        _owner_sql("DROP TABLE ui_events_stray")

    state = _state(since)
    for table in _MONTHS:
        assert _staged_partitions(table) <= state[table]
    assert state["audit"] == []


def test_a_run_exports_removes_and_records_exactly_the_expired_months(tmp_path, monkeypatch) -> None:
    from backend.app.core.config import settings
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.clinical_audit_service import verify_clinical_audit_chain

    monkeypatch.setattr(settings, "event_log_export_dir", str(tmp_path))
    since = _stage()

    steps = _run(dry_run=False)

    assert [(step.month.table, step.month.label) for step in steps] == sorted(
        _EXPIRED, key=lambda item: (item[1], item[0])
    )
    state = _state(since)
    for table in _MONTHS:
        removed = {f"{table}_p{label.replace('-', '')}" for name, label in _EXPIRED if name == table}
        assert not removed & state[table], table
        assert _staged_partitions(table) - removed <= state[table], table

    for step in steps:
        export = step.export
        assert export.path == tmp_path / step.month.table / f"{step.month.table}_{step.month.label}.csv.gz"
        sha256 = hashlib.sha256(export.path.read_bytes()).hexdigest()
        assert export.sha256 == sha256
        sidecar = export.path.with_name(export.path.name + ".sha256").read_text()
        assert sidecar == f"{sha256}  {export.path.name}\n"
        with gzip.open(export.path, "rb") as handle:
            records = list(csv.reader(io.TextIOWrapper(handle, encoding="utf-8", newline="")))
        assert records[0][:2] == ["id", "created_at"]
        assert len(records) - 1 == step.rows == _ROWS_PER_MONTH
        if step.month.table == "audit_log_events":
            error = records[0].index("error")
            assert [record[error] for record in records[1:]] == [_ERROR_TEXT] * _ROWS_PER_MONTH

    assert [
        (row["action"], row["actor"], row["before"]["table"], row["before"]["month"], row["before"]["rows"])
        for row in state["audit"]
    ] == [
        ("event_log_month_removed", "event-log-retention", step.month.table, step.month.label, _ROWS_PER_MONTH)
        for step in steps
    ]
    assert [row["before"]["export_sha256"] for row in state["audit"]] == [step.export.sha256 for step in steps]

    async def verify() -> None:
        async with get_postgres_sessionmaker()() as session:
            verification = await verify_clinical_audit_chain(session, "system:event-log-retention")
        assert verification.verified, verification

    run_closing_stores(verify)

    # Run again: nothing more is past its term.
    assert _run(dry_run=False) == []
