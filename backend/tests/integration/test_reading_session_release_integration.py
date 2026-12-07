"""A reading request's session gives its connection back only while it waits, and only when its
transaction holds nothing (real Postgres).

``get_postgres_session`` gives a reading request (GET, HEAD, OPTIONS) a
``ReadingRequestSession``: when the request waits on something other than its next statement,
the session commits a transaction that holds nothing, which returns the connection to the pool.
This checks the rule against the server:

* after a plain read and a wait, the connection is back in the pool, and the rows the read
  returned are still read in full;
* statements in a row keep their connection and run no check between them;
* a transaction that took an advisory lock, wrote (a transaction ID), opened a cursor, reads
  at REPEATABLE READ, or was begun explicitly keeps its connection, and its lock, until it
  ends;
* a check that does not answer true keeps the connection, and one that fails is raised by the
  request's next use of the session, with nothing committed;
* a request that changes something (POST) gets a plain session, whose transaction lasts from
  its first statement to its end as the route makes it.

Every value is synthetic; nothing is stored. Skipped unless ``RUN_INTEGRATION=1`` (see
conftest.py).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request

from backend.tests.integration._datastores import run_closing_stores

pytestmark = pytest.mark.integration

_ADVISORY_LOCKS = text(
    "SELECT count(*) FROM pg_locks WHERE pid = pg_backend_pid() AND locktype = 'advisory'"
)


@asynccontextmanager
async def _request_session(method: str) -> AsyncIterator[Any]:
    from backend.app.core.postgres import get_postgres_session

    sessions = get_postgres_session(Request({"type": "http", "method": method, "headers": []}))
    try:
        yield await anext(sessions)
    finally:
        await sessions.aclose()


async def _wait(session: Any) -> None:
    """Wait as a request does on ClickHouse: the release scheduled by the last statement starts,
    and is waited for."""
    await asyncio.sleep(0)
    await session._settle_release()


def _checked_out() -> int:
    from backend.app.core.postgres import get_postgres_engine

    return get_postgres_engine().pool.checkedout()  # type: ignore[attr-defined]


def _statements(session: AsyncSession) -> list[str]:
    """The statements the session's engine sends from now on."""
    sent: list[str] = []
    assert session.bind is not None
    event.listen(session.bind.sync_engine, "before_cursor_execute", lambda _c, _cur, sql, *_: sent.append(sql))
    return sent


def test_a_reading_request_returns_its_connection_while_it_waits() -> None:
    async def body() -> dict[str, Any]:
        async with _request_session("GET") as session:
            sent = _statements(session)
            result = await session.execute(text("SELECT n FROM generate_series(1, 3) AS n"))
            before = session.in_transaction(), _checked_out()
            await _wait(session)
            return {
                "kind": type(session).__name__,
                "before the wait": before,
                "after the wait": (session.in_transaction(), _checked_out()),
                "rows read after the commit": [row.n for row in result],
                "checks": sum("pg_current_xact_id_if_assigned" in sql for sql in sent),
            }

    assert run_closing_stores(body) == {
        "kind": "ReadingRequestSession",
        "before the wait": (True, 1),
        "after the wait": (False, 0),
        "rows read after the commit": [1, 2, 3],
        "checks": 1,
    }


def test_statements_in_a_row_keep_their_connection_without_a_check() -> None:
    async def body() -> tuple[int, int, bool]:
        async with _request_session("GET") as session:
            sent = _statements(session)
            for value in range(3):
                await session.execute(text("SELECT CAST(:v AS int)"), {"v": value})
            return len(sent), sum("pg_current_xact_id_if_assigned" in sql for sql in sent), session.in_transaction()

    assert run_closing_stores(body) == (3, 0, True)


@pytest.mark.parametrize(
    "opening",
    [
        "SELECT pg_advisory_xact_lock(hashtext('coga-reading-session-test'))",
        "CREATE TEMP TABLE reading_session_test (x int)",
        "DECLARE reading_session_cursor CURSOR FOR SELECT 1",
        "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ",
    ],
    ids=["advisory-lock", "write", "cursor", "repeatable-read"],
)
def test_a_transaction_that_holds_something_keeps_its_connection(opening: str) -> None:
    async def body() -> tuple[bool, int, int, bool]:
        async with _request_session("GET") as session:
            await session.execute(text(opening))
            await _wait(session)
            await session.execute(text("SELECT 1"))
            await _wait(session)
            locks = (await session.execute(_ADVISORY_LOCKS)).scalar_one()
            kept = session.in_transaction(), _checked_out(), locks
            await session.rollback()
            return *kept, session.in_transaction()

    in_transaction, checked_out, locks, after_rollback = run_closing_stores(body)
    assert (in_transaction, checked_out, after_rollback) == (True, 1, False)
    # The lock outlives the waits after it, as in any transaction.
    assert locks == (1 if "advisory" in opening else 0)


def test_an_explicit_transaction_is_left_to_its_owner() -> None:
    async def body() -> tuple[bool, bool]:
        async with _request_session("GET") as session:
            async with session.begin():
                await session.execute(text("SELECT 1"))
                await _wait(session)
                inside = session.in_transaction()
            return inside, session.in_transaction()

    assert run_closing_stores(body) == (True, False)


def test_a_check_that_does_not_answer_true_keeps_the_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.core import postgres

    monkeypatch.setattr(postgres, "_HOLDS_NOTHING_SQL", text("SELECT NULL::boolean"))

    async def body() -> tuple[bool, int]:
        async with _request_session("GET") as session:
            await session.execute(text("SELECT 1"))
            await _wait(session)
            return session.in_transaction(), _checked_out()

    assert run_closing_stores(body) == (True, 1)


def test_a_failed_check_is_raised_by_the_next_use_and_commits_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.core import postgres

    check = postgres._HOLDS_NOTHING_SQL
    monkeypatch.setattr(postgres, "_HOLDS_NOTHING_SQL", text("SELECT 1 / 0 = 1"))

    async def body() -> tuple[str, int]:
        async with _request_session("GET") as session:
            await session.execute(text("CREATE TEMP TABLE reading_session_failed (x int) ON COMMIT PRESERVE ROWS"))
            await asyncio.sleep(0)
            with pytest.raises(DBAPIError) as raised:
                await session.execute(text("SELECT 1"))
            await session.rollback()
            monkeypatch.setattr(postgres, "_HOLDS_NOTHING_SQL", check)
            # Rolled back, not committed: the table the transaction made is gone.
            kept = (await session.execute(text("SELECT count(*) FROM pg_tables WHERE tablename = 'reading_session_failed'"))).scalar_one()
            return str(raised.value), kept

    error, kept = run_closing_stores(body)
    assert "division by zero" in error
    assert kept == 0


def test_a_changing_request_keeps_its_transaction() -> None:
    async def body() -> tuple[str, bool, int]:
        async with _request_session("POST") as session:
            await session.execute(text("SELECT 1"))
            await asyncio.sleep(0)
            return type(session).__name__, session.in_transaction(), _checked_out()

    assert run_closing_stores(body) == ("AsyncSession", True, 1)
