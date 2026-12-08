"""The keyset paging of the admin event lists (``services/event_log_paging.py``).

The statement a page runs (a total order on ``(created_at, id)``, the cursor as a row
comparison, one row over the limit, no ``COUNT`` and no ``OFFSET``), the opaque cursor and the
date window. The pages against real Postgres are in
``integration/test_event_log_paging_integration.py``.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import pytest

from backend.app.services import event_log_paging as paging
from backend.app.services.audit_log_pg import list_audit_log_events
from backend.app.services.ui_event_pg import list_ui_events
from backend.tests._query_results import MappingRows

_STAMP = datetime(2026, 12, 1, 10, 0, 0, 123456, tzinfo=timezone.utc)


class _RecordingSession:
    """Answers each statement with ``rows`` and keeps the statement and its parameters."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.statements: list[tuple[str, dict[str, Any]]] = []

    async def execute(self, statement: Any, params: dict[str, Any]) -> MappingRows:
        self.statements.append((str(statement), params))
        return MappingRows(self.rows)


def _row(n: int) -> dict[str, Any]:
    return {"id": str(uuid4()), "created_at": _STAMP - timedelta(seconds=n)}


def _audit_row(n: int) -> dict[str, Any]:
    return {
        **_row(n),
        "method": "GET",
        "path": f"/api/p{n}",
        "status_code": 200,
        "duration_ms": 1,
    }


def test_a_cursor_round_trips_and_names_its_direction() -> None:
    token = paging._encode_cursor("n", _STAMP, "6f1c5b0e-8d41-4c6e-9a53-0d2a1b7e4c11")
    assert "|" not in token and "=" not in token
    cursor = paging._decode_cursor(token)
    assert (cursor.direction, cursor.created_at, cursor.id) == ("n", _STAMP, "6f1c5b0e-8d41-4c6e-9a53-0d2a1b7e4c11")


@pytest.mark.parametrize(
    "token",
    [
        "",
        "not a cursor",
        "bm8tcGlwZXM",  # "no-pipes"
        paging._encode_cursor("x", _STAMP, str(uuid4())),
        paging._encode_cursor("n", _STAMP.replace(tzinfo=None), str(uuid4())),
        paging._encode_cursor("n", _STAMP, "not-a-uuid"),
        "éé",
    ],
)
def test_a_cursor_no_page_gave_is_refused(token: str) -> None:
    with pytest.raises(paging.InvalidEventCursor):
        paging._decode_cursor(token)


def test_a_prefix_pattern_takes_its_wildcards_literally() -> None:
    assert paging.like_prefix("/api/a_b%c\\d") == "/api/a\\_b\\%c\\\\d%"


def test_the_window_starts_that_many_days_back_and_all_time_has_no_start() -> None:
    assert paging.window_start("all") is None
    start = paging.window_start("30d")
    assert start is not None
    assert abs((datetime.now(timezone.utc) - start) - timedelta(days=30)) < timedelta(seconds=5)


def test_the_first_page_is_one_ordered_statement_without_count_or_offset() -> None:
    session = _RecordingSession([_audit_row(n) for n in range(4)])
    page = asyncio.run(list_audit_log_events(session, page_size=3))  # type: ignore[arg-type]

    [(sql, params)] = session.statements
    assert "ORDER BY created_at DESC, id DESC LIMIT :limit" in sql
    assert params["limit"] == 4  # one over the page, to know whether more remain
    assert "created_at >= :since" in sql  # the default window
    for absent in ("COUNT", "OFFSET", "ILIKE", "(created_at, id)"):
        assert absent not in sql
    assert page.window == "7d" and page.since is not None
    assert len(page.items) == 3
    assert page.previous_cursor is None
    assert page.next_cursor is not None
    assert paging._decode_cursor(page.next_cursor).direction == "n"
    assert paging._decode_cursor(page.next_cursor).id == page.items[-1].id


def test_the_last_page_has_no_next_cursor_and_a_page_after_a_cursor_has_a_previous_one() -> None:
    first_row = _audit_row(0)
    cursor = paging._encode_cursor("n", _STAMP, str(uuid4()))
    session = _RecordingSession([first_row, _audit_row(1)])
    page = asyncio.run(list_audit_log_events(session, page_size=5, cursor=cursor, window="all"))  # type: ignore[arg-type]

    [(sql, params)] = session.statements
    assert "(created_at, id) < (:cursor_created_at, CAST(:cursor_id AS uuid))" in sql
    assert "created_at >= :since" not in sql and params.get("since") is None
    assert page.next_cursor is None
    assert page.previous_cursor is not None
    assert paging._decode_cursor(page.previous_cursor).direction == "p"
    assert paging._decode_cursor(page.previous_cursor).id == first_row["id"]


def test_a_previous_cursor_reads_upward_and_shows_the_rows_newest_first() -> None:
    newest, older = _audit_row(0), _audit_row(1)
    cursor = paging._encode_cursor("p", _STAMP, str(uuid4()))
    # Reading upward the database answers the nearest rows first (oldest first), one row over.
    session = _RecordingSession([older, newest, _audit_row(-1)])
    page = asyncio.run(list_audit_log_events(session, page_size=2, cursor=cursor))  # type: ignore[arg-type]

    [(sql, _)] = session.statements
    assert "(created_at, id) > (" in sql and "ORDER BY created_at ASC, id ASC" in sql
    assert [item.id for item in page.items] == [newest["id"], older["id"]]
    assert page.next_cursor is not None  # the page it came from
    assert page.previous_cursor is not None  # a newer row remains


def test_an_empty_page_has_no_cursors() -> None:
    session = _RecordingSession([])
    page = asyncio.run(list_ui_events(session, page_size=10))  # type: ignore[arg-type]
    assert (page.items, page.next_cursor, page.previous_cursor) == ([], None, None)


def test_each_filter_is_an_exact_or_prefix_condition_with_a_bound_value() -> None:
    session = _RecordingSession([])
    asyncio.run(
        list_audit_log_events(
            session,  # type: ignore[arg-type]
            page_size=10,
            method="get",
            status_code=404,
            user_email="  Admin@Example.org ",
            path_prefix=" /api/fam_ilies",
        )
    )
    [(sql, params)] = session.statements
    for condition in ("method = :method", "status_code = :status_code", "lower(user_email) = :user_email", "path LIKE :path_prefix"):
        assert condition in sql
    assert params["method"] == "GET"
    assert params["user_email"] == "admin@example.org"
    assert params["path_prefix"] == "/api/fam\\_ilies%"

    session = _RecordingSession([])
    asyncio.run(list_ui_events(session, page_size=10, event_type=" Click ", user_email="a@b.org", path_prefix="/x"))  # type: ignore[arg-type]
    [(sql, params)] = session.statements
    assert "event_type = :event_type" in sql and params["event_type"] == "click"
    assert "path LIKE :path_prefix" in sql


def test_a_cursor_no_page_gave_is_answered_400_with_a_fixed_sentence() -> None:
    from fastapi.testclient import TestClient

    from backend.app.dependencies import get_current_admin_user
    from backend.app.main import app

    app.dependency_overrides[get_current_admin_user] = lambda: object()
    try:
        for path in ("/api/admin/audit-logs", "/api/admin/ui-events"):
            response = TestClient(app).get(path, params={"cursor": "not a cursor"})
            assert (response.status_code, response.json()) == (400, {"detail": paging.EVENT_CURSOR_REFUSED})
    finally:
        app.dependency_overrides.pop(get_current_admin_user, None)
