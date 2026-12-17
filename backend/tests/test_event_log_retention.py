"""The retention terms of the event logs, which months they expire, and the export's check.

The run itself (export, removal and its audit entry, the dry run) is shown on real Postgres in
``integration/test_event_log_retention_integration.py``.
"""

from __future__ import annotations

import csv
import gzip
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app import event_log_retention as retention
from app.core.config import (
    AUDIT_LOG_RETENTION_FLOOR_MONTHS,
    UI_EVENT_RETENTION_FLOOR_MONTHS,
    Settings,
    settings,
)


def test_the_terms_default_to_ten_years_and_six_months() -> None:
    fresh = Settings()
    assert (fresh.audit_log_retention_months, fresh.ui_event_retention_months) == (120, 6)
    assert fresh.event_log_export_dir == ""


@pytest.mark.parametrize(
    ("variable", "floor"),
    [
        ("AUDIT_LOG_RETENTION_MONTHS", AUDIT_LOG_RETENTION_FLOOR_MONTHS),
        ("UI_EVENT_RETENTION_MONTHS", UI_EVENT_RETENTION_FLOOR_MONTHS),
    ],
)
def test_a_term_below_its_floor_is_refused_at_start(variable, floor, monkeypatch) -> None:
    monkeypatch.setenv(variable, str(floor))
    Settings()
    monkeypatch.setenv(variable, str(floor - 1))
    with pytest.raises(ValidationError, match=variable):
        Settings()


@pytest.mark.parametrize(
    ("month", "table", "term", "kept_until", "expired_from"),
    [
        # June 2026's last moment is six months old as 2027 begins.
        ((2026, 6), "ui_events", 6, datetime(2026, 12, 31, 23, 59, 59, tzinfo=timezone.utc), datetime(2027, 1, 1, tzinfo=timezone.utc)),
        # Across a year: December 2016, ten years.
        ((2016, 12), "audit_log_events", 120, datetime(2026, 12, 31, 23, tzinfo=timezone.utc), datetime(2027, 1, 1, tzinfo=timezone.utc)),
        ((2026, 1), "ui_events", 3, datetime(2026, 4, 30, tzinfo=timezone.utc), datetime(2026, 5, 1, tzinfo=timezone.utc)),
    ],
)
def test_a_month_expires_once_its_last_moment_is_older_than_the_term(
    month, table, term, kept_until, expired_from, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "ui_event_retention_months", term)
    monkeypatch.setattr(settings, "audit_log_retention_months", term)
    partition = retention.EventLogMonth(*month, table)
    assert not retention.is_expired(partition, kept_until)
    assert retention.is_expired(partition, expired_from)
    # The month is decided in UTC: a minute before 01:00 in Brussels (UTC+1) on the first day is
    # still the month before in UTC.
    brussels = timezone(timedelta(hours=1))
    assert not retention.is_expired(partition, expired_from.astimezone(brussels) - timedelta(minutes=1))


def test_the_export_file_is_named_by_table_and_month(tmp_path) -> None:
    month = retention.EventLogMonth(2016, 11, "audit_log_events")
    assert month.partition == "audit_log_events_p201611"
    assert retention.export_path(tmp_path, month) == tmp_path / "audit_log_events" / "audit_log_events_2016-11.csv.gz"


def _export(tmp_path, body: bytes, rows: int) -> retention.MonthExport:
    path = tmp_path / "ui_events_2026-05.csv.gz"
    path.write_bytes(gzip.compress(body, mtime=0))
    return retention.MonthExport(path, rows, retention._file_sha256(path))


def test_an_export_that_holds_its_rows_verifies(tmp_path) -> None:
    export = _export(tmp_path, b'id,label\r\n1,"two\nlines, quoted"\r\n2,b\r\n', 2)
    retention.verify_export(export, ["id", "label"])


def test_an_export_with_a_value_longer_than_the_csv_readers_limit_verifies(tmp_path) -> None:
    # The request audit stores an error's text whole: one long text must not keep its month, and
    # the months after it, from ever being removed.
    limit = csv.field_size_limit()
    export = _export(tmp_path, b"id,error\r\n1," + b"e" * (limit + 1) + b"\r\n2,b\r\n", 2)
    retention.verify_export(export, ["id", "error"])
    assert csv.field_size_limit() == limit


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("checksum", "checksum"),
        ("columns", "columns"),
        ("rows", "rows"),
    ],
)
def test_an_export_that_does_not_verify_is_refused(change, reason, tmp_path) -> None:
    export = _export(tmp_path, b"id,label\r\n1,a\r\n", 1)
    columns = ["id", "label"]
    if change == "checksum":
        export = retention.MonthExport(export.path, export.rows, "0" * 64)
    elif change == "columns":
        columns = ["id", "label", "path"]
    else:
        export = retention.MonthExport(export.path, 2, export.sha256)
    with pytest.raises(retention.RetentionRefused, match=reason):
        retention.verify_export(export, columns)


@pytest.mark.asyncio
async def test_a_run_without_an_export_folder_removes_nothing(monkeypatch) -> None:
    monkeypatch.setattr(settings, "event_log_export_dir", "")
    with pytest.raises(retention.RetentionRefused, match="EVENT_LOG_EXPORT_DIR"):
        await retention.run_retention(dry_run=False)


def test_the_command_prints_each_step_and_a_refusal_fails_it(tmp_path, monkeypatch, capsys) -> None:
    async def nothing() -> None:
        return None

    month = retention.EventLogMonth(2016, 11, "audit_log_events")
    export = retention.MonthExport(tmp_path / "audit_log_events_2016-11.csv.gz", 4, "a" * 64)
    answers: list[object] = [
        [retention.RetentionStep(month, 4, None)],
        [retention.RetentionStep(month, 4, export)],
        [],
        retention.RetentionRefused("EVENT_LOG_EXPORT_DIR is not an existing folder: nothing is removed."),
    ]
    runs: list[bool] = []

    async def run(*, dry_run: bool) -> list[retention.RetentionStep]:
        runs.append(dry_run)
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        assert isinstance(answer, list)
        return answer

    monkeypatch.setattr(retention, "wait_for_postgres", nothing)
    monkeypatch.setattr(retention, "close_postgres_engine", nothing)
    monkeypatch.setattr(retention, "run_retention", run)

    assert retention.main(["--dry-run"]) == 0
    assert capsys.readouterr().out == "would export and remove audit_log_events 2016-11 (4 rows)\n"
    assert retention.main([]) == 0
    assert capsys.readouterr().out == (
        f"removed audit_log_events 2016-11 (4 rows), exported to {export.path} (sha256 {'a' * 64})\n"
    )
    assert retention.main([]) == 0
    assert capsys.readouterr().out == "no month of the event logs is past its retention term\n"
    assert retention.main([]) == 1
    assert "EVENT_LOG_EXPORT_DIR" in capsys.readouterr().err
    assert runs == [True, False, False, False]
