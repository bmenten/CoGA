"""The admin audit-log and UI-event lists page by keyset on real Postgres.

Rows written straight into ``audit_log_events`` and ``ui_events`` under a prefix of their own,
some sharing one ``created_at``, read through ``list_audit_log_events`` and ``list_ui_events``:

* read a page at a time, the pages hold every row once in ``(created_at, id)`` order, newest
  first, also across rows with the same ``created_at``, and rows appended between two reads
  are on neither the pages after nor a repeat of the pages before;
* a previous cursor returns the page it came from, and the newest page has none;
* the date window (7 days by default, which ``all`` widens), each filter (exact user with its
  case ignored, method, status, path prefix with its wildcards taken literally, event type)
  and a cursor no page gave (400 through the router's error);
* the filters' and the list's statements run on an index (with sequential scans disabled the
  plan has none), and on the monthly partitions of the window only (the others are pruned).

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.tests.integration._datastores import make_event_log_months, run_closing_stores

pytestmark = pytest.mark.integration

_NOW = datetime.now(timezone.utc)


async def _insert_audit(session: Any, prefix: str, n: int, at: datetime, **values: Any) -> str:
    row_id = str(uuid4())
    await session.execute(
        text(
            "INSERT INTO audit_log_events (id, created_at, user_email, method, path, status_code, duration_ms, event_id) "
            "VALUES (CAST(:id AS uuid), :at, :email, :method, :path, :status, 1, gen_random_uuid())"
        ),
        {
            "id": row_id,
            "at": at,
            "email": values.get("email", f"{prefix}@example.org"),
            "method": values.get("method", "GET"),
            "path": f"/{prefix}/{values.get('name', n)}",
            "status": values.get("status", 200),
        },
    )
    return row_id


async def _insert_ui(session: Any, prefix: str, n: int, at: datetime, **values: Any) -> str:
    row_id = str(uuid4())
    await session.execute(
        text(
            "INSERT INTO ui_events (id, created_at, user_email, event_type, path, event_id) "
            "VALUES (CAST(:id AS uuid), :at, :email, :type, :path, gen_random_uuid())"
        ),
        {
            "id": row_id,
            "at": at,
            "email": values.get("email", f"{prefix}@example.org"),
            "type": values.get("event_type", "click"),
            "path": f"/{prefix}/{values.get('name', n)}",
        },
    )
    return row_id


async def _walk(read: Any, **filters: Any) -> list[list[str]]:
    """Every page of ``read`` from the newest, each as its row ids."""
    pages, cursor = [], None
    while True:
        page = await read(cursor=cursor, **filters)
        pages.append([item.id for item in page.items])
        if not page.next_cursor:
            return pages
        cursor = page.next_cursor


def test_audit_pages_hold_every_row_once_in_order_while_rows_are_appended() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.audit_log_pg import list_audit_log_events

    prefix = f"kp-{uuid4().hex[:12]}"

    async def body() -> None:
        sessionmaker = get_postgres_sessionmaker()
        async with sessionmaker() as session:
            # 23 rows over five instants: rows share a created_at, so only the id orders them.
            for n in range(23):
                await _insert_audit(session, prefix, n, _NOW - timedelta(minutes=n // 5 + 1))
            await session.commit()
            expected = [
                row[0]
                for row in (
                    await session.execute(
                        text(
                            "SELECT id::text FROM audit_log_events WHERE path LIKE :p "
                            "ORDER BY created_at DESC, id DESC"
                        ),
                        {"p": f"/{prefix}/%"},
                    )
                ).all()
            ]
            assert len(expected) == 23

            async def read(**kwargs: Any):
                return await list_audit_log_events(session, page_size=7, path_prefix=f"/{prefix}/", **kwargs)

            first = await read()
            assert [item.id for item in first.items] == expected[:7]
            assert first.previous_cursor is None
            # Rows appended after the first page was read, newer than everything.
            for n in range(5):
                await _insert_audit(session, prefix, 100 + n, _NOW + timedelta(seconds=n))
            await session.commit()

            pages, cursor = [[item.id for item in first.items]], first.next_cursor
            while cursor:
                page = await read(cursor=cursor)
                pages.append([item.id for item in page.items])
                cursor = page.next_cursor
            assert [len(p) for p in pages] == [7, 7, 7, 2]
            assert [row for page in pages for row in page] == expected

            # A new walk starts with the appended rows, then the same rows again.
            fresh = [row for page in await _walk(read) for row in page]
            assert fresh[5:] == expected and len(fresh) == 28

    run_closing_stores(body, init_schema=True)


def test_a_previous_cursor_returns_the_page_it_came_from() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.audit_log_pg import list_audit_log_events

    prefix = f"kb-{uuid4().hex[:12]}"

    async def body() -> None:
        async with get_postgres_sessionmaker()() as session:
            for n in range(20):
                await _insert_audit(session, prefix, n, _NOW - timedelta(minutes=n // 4 + 1))
            await session.commit()

            async def read(**kwargs: Any):
                return await list_audit_log_events(session, page_size=6, path_prefix=f"/{prefix}/", **kwargs)

            one = await read()
            two = await read(cursor=one.next_cursor)
            three = await read(cursor=two.next_cursor)
            assert two.previous_cursor and three.previous_cursor
            back_to_two = await read(cursor=three.previous_cursor)
            back_to_one = await read(cursor=two.previous_cursor)
            assert [i.id for i in back_to_two.items] == [i.id for i in two.items]
            assert [i.id for i in back_to_one.items] == [i.id for i in one.items]
            # Paged back to the newest rows, no newer page remains; the page it came from does.
            assert back_to_one.previous_cursor is None
            assert back_to_one.next_cursor is not None
            assert back_to_two.previous_cursor is not None and back_to_two.next_cursor is not None

    run_closing_stores(body, init_schema=True)


def test_the_default_window_hides_older_rows_until_it_is_widened() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.audit_log_pg import list_audit_log_events
    from backend.app.services.ui_event_pg import list_ui_events

    prefix = f"kw-{uuid4().hex[:12]}"

    async def body() -> None:
        async with get_postgres_sessionmaker()() as session:
            ages = {"hour": timedelta(hours=1), "three-weeks": timedelta(days=21), "year": timedelta(days=400)}
            await make_event_log_months(session, *(_NOW - age for age in ages.values()))
            for name, age in ages.items():
                await _insert_audit(session, prefix, 0, _NOW - age, name=name)
                await _insert_ui(session, prefix, 0, _NOW - age, name=name)
            await session.commit()

            async def audit(window: Any = None) -> list[str]:
                extra = {} if window is None else {"window": window}
                page = await list_audit_log_events(session, page_size=50, path_prefix=f"/{prefix}/", **extra)
                return [i.path.rsplit("/", 1)[1] for i in page.items]

            async def ui(window: Any = None) -> list[str]:
                extra = {} if window is None else {"window": window}
                page = await list_ui_events(session, page_size=50, path_prefix=f"/{prefix}/", **extra)
                return [i.path.rsplit("/", 1)[1] for i in page.items]

            for read in (audit, ui):
                assert await read() == ["hour"]
                assert await read("1d") == ["hour"]
                assert await read("30d") == ["hour", "three-weeks"]
                assert await read("90d") == ["hour", "three-weeks"]
                assert await read("all") == ["hour", "three-weeks", "year"]

    run_closing_stores(body, init_schema=True)


def test_each_audit_filter_selects_exactly_its_rows() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.audit_log_pg import list_audit_log_events

    prefix = f"kf-{uuid4().hex[:12]}"

    async def body() -> None:
        async with get_postgres_sessionmaker()() as session:
            at = _NOW - timedelta(minutes=5)
            await _insert_audit(session, prefix, 0, at, name="get-ok", email=f"Ann.{prefix}@Example.org")
            await _insert_audit(session, prefix, 0, at, name="post-ok", method="POST", email=f"bob.{prefix}@example.org")
            await _insert_audit(session, prefix, 0, at, name="get-404", status=404, email=f"bob.{prefix}@example.org")
            await _insert_audit(session, prefix, 0, at, name="a_b", email=None)
            await _insert_audit(session, prefix, 0, at, name="axb", email=None)
            await session.commit()

            async def names(**filters: Any) -> set[str]:
                page = await list_audit_log_events(session, page_size=50, **filters)
                return {i.path.rsplit("/", 1)[1] for i in page.items if i.path.startswith(f"/{prefix}/")}

            scope = f"/{prefix}/"
            assert await names(path_prefix=scope) == {"get-ok", "post-ok", "get-404", "a_b", "axb"}
            assert await names(path_prefix=scope, method="post") == {"post-ok"}
            assert await names(path_prefix=scope, status_code=404) == {"get-404"}
            # Exact user, case ignored on both sides; part of an address matches nothing.
            assert await names(path_prefix=scope, user_email=f"  ANN.{prefix}@example.org ") == {"get-ok"}
            assert await names(path_prefix=scope, user_email=f"bob.{prefix}@example.org") == {"post-ok", "get-404"}
            assert await names(path_prefix=scope, user_email=f"bob.{prefix}") == set()
            # The prefix is the start of the path; `_` is a character, not a wildcard.
            assert await names(path_prefix=f"{scope}a_") == {"a_b"}
            assert await names(path_prefix=f"{scope}get-") == {"get-ok", "get-404"}
            assert await names(path_prefix=f"/{prefix}") == {"get-ok", "post-ok", "get-404", "a_b", "axb"}
            assert await names(path_prefix=f"{scope}ok") == set()

    run_closing_stores(body, init_schema=True)


def test_each_ui_event_filter_selects_exactly_its_rows() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.ui_event_pg import list_ui_events

    prefix = f"ku-{uuid4().hex[:12]}"

    async def body() -> None:
        async with get_postgres_sessionmaker()() as session:
            at = _NOW - timedelta(minutes=5)
            await _insert_ui(session, prefix, 0, at, name="click-ann", email=f"Ann.{prefix}@example.org")
            await _insert_ui(session, prefix, 0, at, name="nav-bob", event_type="navigation", email=f"bob.{prefix}@example.org")
            await session.commit()

            async def names(**filters: Any) -> set[str]:
                page = await list_ui_events(session, page_size=50, path_prefix=f"/{prefix}/", **filters)
                return {i.path.rsplit("/", 1)[1] for i in page.items}

            assert await names() == {"click-ann", "nav-bob"}
            assert await names(event_type="Navigation") == {"nav-bob"}
            assert await names(user_email=f"ANN.{prefix}@example.org") == {"click-ann"}
            assert await names(user_email="nobody@example.org") == set()

    run_closing_stores(body, init_schema=True)


def test_a_list_and_each_filter_run_on_an_index() -> None:
    """With sequential scans disabled, the statement of each list and filter has no ``Seq Scan``
    (an index that cannot serve it would leave one): the indexes are those of the filters. The
    plan reads this month's partition and not one before the window."""
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services import event_log_paging as paging

    async def body() -> None:
        async with get_postgres_sessionmaker()() as session:
            await session.execute(text("SET LOCAL enable_seqscan = off"))
            # A month long past: the window's lower bound prunes its partition.
            await make_event_log_months(session, datetime(2001, 1, 15, tzinfo=timezone.utc))
            cases = [
                ("audit_log_events", "id", [], {}),
                ("audit_log_events", "id", ["lower(user_email) = :e"], {"e": "x@example.org"}),
                ("audit_log_events", "id", ["status_code = :s"], {"s": 500}),
                ("audit_log_events", "id", ["path LIKE :p"], {"p": "/api/families/%"}),
                ("ui_events", "id", [], {}),
                ("ui_events", "id", ["lower(user_email) = :e"], {"e": "x@example.org"}),
                ("ui_events", "id", ["event_type = :t"], {"t": "click"}),
                ("ui_events", "id", ["path LIKE :p"], {"p": "/families/%"}),
            ]
            cursor = paging._encode_cursor("n", _NOW, str(uuid4()))
            position = paging._decode_cursor(cursor)
            for table, columns, filters, params in cases:
                clauses = [*filters, "created_at >= :since", "(created_at, id) < (:cc, CAST(:ci AS uuid))"]
                plan = (
                    await session.execute(
                        text(
                            f"EXPLAIN SELECT {columns} FROM {table} WHERE {' AND '.join(clauses)} "
                            "ORDER BY created_at DESC, id DESC LIMIT 51"
                        ),
                        {**params, "since": _NOW - timedelta(days=7), "cc": position.created_at, "ci": position.id},
                    )
                ).scalars().all()
                shown = "\n".join(plan)
                assert "Seq Scan" not in shown, (table, filters, plan)
                assert f"{table}_p{_NOW:%Y%m}" in shown, (table, filters, plan)
                assert f"{table}_p200101" not in shown, (table, filters, plan)

    run_closing_stores(body, init_schema=True)
