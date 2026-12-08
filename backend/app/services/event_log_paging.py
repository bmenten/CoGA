"""One page of an append-only event log (``audit_log_events``, ``ui_events``), read by keyset.

The admin lists of both tables page on ``(created_at, id)``, newest first, with the id as the
tiebreaker, so the order is total. A page names where it stops in an opaque cursor; the next
page starts after it, so a row appended meanwhile is neither skipped nor repeated on the pages
that follow, and no page costs more than the rows it returns (no ``OFFSET``, no ``COUNT(*)``).
A page carries one row more than it shows, to know whether more remain.

A list reads a date window (7 days by default, which the admin widens explicitly) and only the
filters an index serves: exact values and a path prefix. The table, its columns and each filter's
SQL are constants of the two callers; every value is a bound parameter.
"""

from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, get_args
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

EventWindow = Literal["1d", "7d", "30d", "90d", "all"]
DEFAULT_WINDOW: EventWindow = "7d"
_WINDOW_DAYS: dict[str, int | None] = {"1d": 1, "7d": 7, "30d": 30, "90d": 90, "all": None}
assert set(_WINDOW_DAYS) == set(get_args(EventWindow))

_FORWARD = "n"
_BACKWARD = "p"


EVENT_CURSOR_REFUSED = "The cursor is not one a page of this list gave."


class InvalidEventCursor(ValueError):
    """The cursor is not one a page of this list gave."""


@dataclass(frozen=True, slots=True)
class _Cursor:
    direction: str
    created_at: datetime
    id: str


def _encode_cursor(direction: str, created_at: datetime, row_id: str) -> str:
    raw = f"{direction}|{created_at.isoformat()}|{row_id}"
    return base64.urlsafe_b64encode(raw.encode("ascii")).decode("ascii").rstrip("=")


def _decode_cursor(value: str) -> _Cursor:
    try:
        padded = value + "=" * (-len(value) % 4)
        direction, stamp, row_id = base64.urlsafe_b64decode(padded.encode("ascii")).decode("ascii").split("|")
        created_at = datetime.fromisoformat(stamp)
        canonical_id = str(UUID(row_id))
    except (ValueError, UnicodeError, binascii.Error) as exc:
        raise InvalidEventCursor(EVENT_CURSOR_REFUSED) from exc
    if direction not in (_FORWARD, _BACKWARD) or created_at.tzinfo is None:
        raise InvalidEventCursor(EVENT_CURSOR_REFUSED)
    return _Cursor(direction, created_at, canonical_id)


def like_prefix(prefix: str) -> str:
    """A ``LIKE`` pattern for values that start with ``prefix``, its own ``%``, ``_`` and
    backslash taken literally (Postgres's default escape character)."""
    escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"{escaped}%"


def window_start(window: EventWindow) -> datetime | None:
    days = _WINDOW_DAYS[window]
    return None if days is None else datetime.now(timezone.utc) - timedelta(days=days)


@dataclass(frozen=True, slots=True)
class EventPage:
    rows: list[dict[str, Any]]
    next_cursor: str | None
    previous_cursor: str | None


async def read_event_page(
    session: AsyncSession,
    *,
    table: str,
    columns: str,
    filters: list[tuple[str, dict[str, Any]]],
    page_size: int,
    cursor: str | None,
    since: datetime | None,
) -> EventPage:
    """The page after (or, for a previous cursor, before) ``cursor``, newest first.

    ``filters`` pairs each condition's SQL with its bound parameters.
    """
    position = _decode_cursor(cursor) if cursor else None
    backward = position is not None and position.direction == _BACKWARD
    clauses = [sql for sql, _ in filters]
    params: dict[str, Any] = {"limit": int(page_size) + 1}
    for _, filter_params in filters:
        params.update(filter_params)
    if since is not None:
        clauses.append("created_at >= :since")
        params["since"] = since
    if position is not None:
        comparison = ">" if backward else "<"
        clauses.append(f"(created_at, id) {comparison} (:cursor_created_at, CAST(:cursor_id AS uuid))")
        params["cursor_created_at"] = position.created_at
        params["cursor_id"] = position.id
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    direction_sql = "ASC" if backward else "DESC"
    result = await session.execute(
        text(
            f"SELECT {columns} FROM {table} {where_sql} "
            f"ORDER BY created_at {direction_sql}, id {direction_sql} LIMIT :limit"
        ),
        params,
    )
    rows = [dict(row) for row in result.mappings().all()]
    more = len(rows) > page_size
    rows = rows[:page_size]
    if backward:
        rows.reverse()
    if not rows:
        return EventPage(rows, None, None)

    def cursor_at(direction: str, row: dict[str, Any]) -> str:
        return _encode_cursor(direction, row["created_at"], str(row["id"]))

    # Paging forward, a cursor means a newer page exists; paging back, an older one does.
    has_next = backward or more
    has_previous = more if backward else position is not None
    return EventPage(
        rows,
        cursor_at(_FORWARD, rows[-1]) if has_next else None,
        cursor_at(_BACKWARD, rows[0]) if has_previous else None,
    )
