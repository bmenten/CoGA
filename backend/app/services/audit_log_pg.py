from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import settings
from ..core.pg_storable import ESCAPED_KEY, storable_columns
from ..core.postgres import get_postgres_sessionmaker
from ..schemas import AuditLogEventOut, AuditLogPageOut
from .event_log_paging import DEFAULT_WINDOW, EventWindow, like_prefix, read_event_page, window_start
from .event_pipeline import (
    DELETED_USER_KEY,
    event_time,
    insert_event_rows,
    new_event_id,
    run_event_worker,
    stop_event_worker,
    write_batch_unlinking_deleted_user,
    write_or_enqueue_event,
)

AUDIT_PIPELINE_NAME = "audit_log"

# The foreign key by which a row names its user (04_traceability.sql).
_USER_FOREIGN_KEY = "audit_log_events_user_id_fkey"

# Written again after a commit whose outcome was unknown, an event is stored once: the INSERT
# does nothing for an event the table holds (its id and time, which every write carries).
_INSERT_AUDIT_LOG_SQL = text(
    """
    INSERT INTO audit_log_events (
        event_id,
        created_at,
        user_id,
        user_email,
        user_role,
        method,
        route_path,
        path,
        query_string,
        status_code,
        duration_ms,
        remote_ip,
        user_agent,
        referer,
        protocol,
        request_body,
        request_meta,
        db_update,
        error
    )
    VALUES (
        CAST(:event_id AS uuid),
        :created_at,
        CAST(:user_id AS uuid),
        :user_email,
        :user_role,
        :method,
        :route_path,
        :path,
        :query_string,
        :status_code,
        :duration_ms,
        :remote_ip,
        :user_agent,
        :referer,
        :protocol,
        CAST(:request_body AS jsonb),
        CAST(:request_meta AS jsonb),
        CAST(:db_update AS jsonb),
        :error
    )
    ON CONFLICT (event_id, created_at) DO NOTHING
    """
)

_audit_log_queue: asyncio.Queue[AuditLogEventPayload] | None = None
_audit_log_worker_task: asyncio.Task[None] | None = None
_audit_log_shutdown_event: asyncio.Event | None = None


@dataclass(slots=True)
class AuditLogEventPayload:
    method: str
    path: str
    status_code: int
    duration_ms: int
    route_path: str | None = None
    query_string: str | None = None
    remote_ip: str | None = None
    user_agent: str | None = None
    referer: str | None = None
    protocol: str | None = None
    request_body: dict[str, Any] | list[Any] | str | None = None
    request_meta: dict[str, Any] | None = None
    db_update: dict[str, Any] | None = None
    error: str | None = None
    user_id: str | None = None
    user_email: str | None = None
    user_role: str | None = None
    # Given as the event is made, before it is queued: every write of the event carries them.
    event_id: str = field(default_factory=new_event_id)
    created_at: datetime = field(default_factory=event_time)


def log_model_update(
    entity: str,
    entity_id: str | None,
    update_type: str,
    update_fields: list[str] | None = None,
) -> dict[str, Any]:
    update: dict[str, Any] = {
        "dbEntity": entity,
        "updateType": update_type,
    }
    if entity_id:
        update["entityId"] = str(entity_id)
    if update_fields:
        update["updateFields"] = sorted(update_fields)
    return update


def _to_jsonb_text(value: Any) -> str | None:
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=True)


def _audit_log_insert_params(
    payload: AuditLogEventPayload, *, unlink_user: bool = False
) -> dict[str, Any]:
    # Whatever the request carried, its row must be storable: a value Postgres refuses (a NUL
    # from a %00 in the path, \u0000 in an ignored body field) is escaped, and request_meta
    # names the columns where that happened. Otherwise the INSERT fails, and the request's
    # row never reaches the table.
    params, escaped = storable_columns(
        {
            "event_id": payload.event_id,
            "created_at": payload.created_at,
            "user_id": payload.user_id,
            "user_email": payload.user_email,
            "user_role": payload.user_role,
            "method": payload.method,
            "route_path": payload.route_path,
            "path": payload.path,
            "query_string": payload.query_string,
            "status_code": payload.status_code,
            "duration_ms": payload.duration_ms,
            "remote_ip": payload.remote_ip,
            "user_agent": payload.user_agent,
            "referer": payload.referer,
            "protocol": payload.protocol,
            "request_body": payload.request_body,
            "request_meta": payload.request_meta or {},
            "db_update": payload.db_update,
            "error": payload.error,
        }
    )
    if escaped:
        params["request_meta"] = {**params["request_meta"], ESCAPED_KEY: escaped}
    if unlink_user:
        # The user's account no longer exists: the row is stored without the link,
        # and keeps the user's id in request_meta. user_email and user_role keep the actor.
        params["request_meta"] = {**params["request_meta"], DELETED_USER_KEY: params["user_id"]}
        params["user_id"] = None
    for column in ("request_body", "request_meta", "db_update"):
        params[column] = _to_jsonb_text(params[column])
    return params


async def _insert_audit_log_rows(
    payloads: list[AuditLogEventPayload], *, unlink_user: bool = False
) -> None:
    await insert_event_rows(
        get_postgres_sessionmaker(),
        _INSERT_AUDIT_LOG_SQL,
        [_audit_log_insert_params(payload, unlink_user=unlink_user) for payload in payloads],
    )


async def _write_audit_log_batch(payloads: list[AuditLogEventPayload]) -> None:
    # A row naming a user whose account was deleted while the row waited in the queue: the
    # foreign key refuses it. Written alone, it is stored without the link.
    await write_batch_unlinking_deleted_user(
        _insert_audit_log_rows,
        payloads,
        name=AUDIT_PIPELINE_NAME,
        foreign_key=_USER_FOREIGN_KEY,
    )


async def _audit_log_worker() -> None:
    assert _audit_log_queue is not None
    assert _audit_log_shutdown_event is not None
    await run_event_worker(
        _audit_log_queue,
        _audit_log_shutdown_event,
        _write_audit_log_batch,
        name=AUDIT_PIPELINE_NAME,
    )


async def start_audit_log_worker() -> None:
    global _audit_log_queue, _audit_log_worker_task, _audit_log_shutdown_event

    if settings.audit_log_mode != "async":
        return
    if _audit_log_worker_task is not None:
        return

    _audit_log_queue = asyncio.Queue(maxsize=settings.audit_log_queue_size)
    _audit_log_shutdown_event = asyncio.Event()
    _audit_log_worker_task = asyncio.create_task(_audit_log_worker())


async def stop_audit_log_worker() -> None:
    global _audit_log_queue, _audit_log_worker_task, _audit_log_shutdown_event

    try:
        await stop_event_worker(_audit_log_worker_task, _audit_log_shutdown_event)
    finally:
        _audit_log_queue = None
        _audit_log_worker_task = None
        _audit_log_shutdown_event = None


def audit_log_queue_depth() -> int:
    """Request audit events waiting for the database (0 when the worker is not running)."""
    return _audit_log_queue.qsize() if _audit_log_queue is not None else 0


async def write_audit_log_event(payload: AuditLogEventPayload) -> None:
    """Store a request's audit row. A write that fails is recorded (TF-13 S-5), not raised:
    the request the row describes never fails because of it."""
    await write_or_enqueue_event(
        _audit_log_queue,
        payload,
        name=AUDIT_PIPELINE_NAME,
        write_batch=_write_audit_log_batch,
    )


def _audit_log_out_from_mapping(row: dict[str, Any]) -> AuditLogEventOut:
    return AuditLogEventOut(
        id=str(row["id"]),
        created_at=row["created_at"],
        user_id=str(row["user_id"]) if row.get("user_id") is not None else None,
        user_email=row.get("user_email"),
        user_role=row.get("user_role"),
        method=row["method"],
        route_path=row.get("route_path"),
        path=row["path"],
        query_string=row.get("query_string"),
        status_code=int(row["status_code"]),
        duration_ms=int(row["duration_ms"]),
        remote_ip=row.get("remote_ip"),
        user_agent=row.get("user_agent"),
        referer=row.get("referer"),
        protocol=row.get("protocol"),
        request_body=row.get("request_body"),
        request_meta=row.get("request_meta") or {},
        db_update=row.get("db_update"),
        error=row.get("error"),
    )


_AUDIT_LOG_COLUMNS = """
    id, created_at, user_id, user_email, user_role, method, route_path, path, query_string,
    status_code, duration_ms, remote_ip, user_agent, referer, protocol, request_body,
    request_meta, db_update, error
"""


async def list_audit_log_events(
    session: AsyncSession,
    *,
    page_size: int,
    cursor: str | None = None,
    window: EventWindow = DEFAULT_WINDOW,
    method: str | None = None,
    status_code: int | None = None,
    user_email: str | None = None,
    path_prefix: str | None = None,
) -> AuditLogPageOut:
    """A page of the request audit (services/event_log_paging.py). ``user_email`` is an exact
    address (case ignored) and ``path_prefix`` the start of the request path."""
    filters: list[tuple[str, dict[str, Any]]] = []
    if method:
        filters.append(("method = :method", {"method": method.strip().upper()}))
    if status_code is not None:
        filters.append(("status_code = :status_code", {"status_code": status_code}))
    if user_email and user_email.strip():
        filters.append(("lower(user_email) = :user_email", {"user_email": user_email.strip().lower()}))
    if path_prefix and path_prefix.strip():
        filters.append(("path LIKE :path_prefix", {"path_prefix": like_prefix(path_prefix.strip())}))
    since = window_start(window)
    event_page = await read_event_page(
        session,
        table="audit_log_events",
        columns=_AUDIT_LOG_COLUMNS,
        filters=filters,
        page_size=page_size,
        cursor=cursor,
        since=since,
    )
    return AuditLogPageOut(
        page_size=page_size,
        next_cursor=event_page.next_cursor,
        previous_cursor=event_page.previous_cursor,
        window=window,
        since=since,
        items=[_audit_log_out_from_mapping(row) for row in event_page.rows],
    )
