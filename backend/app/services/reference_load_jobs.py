"""The job table of a reference-data load: DGV, ClinVar and the clinical CNV knowledgebase.

Each load has a table of its own (``dgv_load_jobs``, ``clinvar_load_jobs``,
``clinical_cnv_kb_jobs``; ``docs/database.md``) with one life cycle. A request queues a job
and starts its run as a task of the process that took the request; the run claims the job
(``running``, with its worker and first heartbeat), writes its progress and heartbeat as it
goes, and ends it (``completed``, ``failed``, or an end of the load's own). At most one job of
a table is queued or running, by a unique index on a constant. A job whose worker is gone (its
server restarted or redeployed) shows no sign of its load: the status read and the next
request close it as failed once its heartbeat, or its request when it never ran, is older than
the stale window, by the database's clock, which stamped both.

Every write to a job says whose it is: the worker that claimed it, or, for a run that could
not claim it, a job still queued. Once the job has been closed (taken for gone), such a write
writes nothing, and the run stops at its next step (:class:`JobClosed`). The table and the
columns written are literals of the load's module, never a value from outside the code.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from datetime import timedelta
import logging
import os
from typing import Any, Literal
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import RowMapping, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import describe_error
from ..core.postgres import get_postgres_sessionmaker
from .access_control import is_admin_user
from .metadata_service import get_current_user_by_id
from .worker_tasks import stop_running_tasks

# Who asked for a load a start queues: no account, so the worker runs it as it is.
STARTUP_REQUESTER = "startup-bootstrap"


class JobClosed(Exception):
    """The job was closed while it ran (its worker taken for gone): no longer this worker's."""


# How a run ends a job that loaded nothing: failed, or refused by the load's own checks.
JobEnd = Literal["failed", "refused"]


def end_assignment(status: JobEnd) -> str:
    """The SET clause that ends a job as ``status``, with the error its caller binds."""
    return f"status = '{status}', worker_id = NULL, completed_at = now(), error = :error"


FAILED = end_assignment("failed")
REFUSED = end_assignment("refused")


@dataclass
class JobTable:
    """A load's job table, and how the load's log names a job (``what``: "DGV load")."""

    table: str
    what: str
    # The columns a claim returns: what the run needs of its job.
    claimed: str
    stale_window: timedelta
    stale_error: str
    # The job's progress and heartbeat are written at most this often while it runs.
    heartbeat_seconds: float
    log: logging.Logger
    # Each queued job's background task, kept until it ends: the event loop holds only a weak
    # reference to a task, and one nothing else refers to may be collected before it is done.
    tasks: set[asyncio.Task[None]] = field(default_factory=set, init=False, repr=False)

    @staticmethod
    def new_worker_id() -> str:
        """Unique worker identifier combining process ID and random suffix."""
        return f"{os.getpid()}-{uuid4().hex}"

    def spawn(self, coro: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        """Schedule a background job coroutine and track its task until completion."""
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    async def stop_all(self) -> None:
        """Cancel and await all tracked background tasks for this job table."""
        await stop_running_tasks(self.tasks)

    async def list_recent(
        self, session: AsyncSession, *, columns: str, limit: int = 10
    ) -> list[RowMapping]:
        """Close stale active jobs, commit, and return the most recent ``limit`` job rows."""
        await self.close_stale(session)
        await session.commit()
        rows = (
            await session.execute(
                text(
                    f"SELECT {columns} FROM {self.table} ORDER BY requested_at DESC LIMIT :limit"
                ),
                {"limit": limit},
            )
        ).mappings().all()
        return list(rows)

    async def get_row(self, session: AsyncSession, job_id: str, *, columns: str) -> RowMapping:
        """Fetch one job row by ID."""
        return (
            await session.execute(
                text(f"SELECT {columns} FROM {self.table} WHERE id = CAST(:job AS uuid)"),
                {"job": job_id},
            )
        ).mappings().one()

    async def insert_queued(
        self,
        session: AsyncSession,
        *,
        insert_sql: str,
        params: dict[str, Any],
        conflict_detail: str,
    ) -> RowMapping:
        """Close stale active jobs, insert a queued row, commit, and map active-slot conflicts to 409."""
        try:
            await self.close_stale(session)
            row = (await session.execute(text(insert_sql), params)).mappings().first()
            await session.commit()
        except IntegrityError as exc:
            await session.rollback()
            raise HTTPException(status_code=409, detail=conflict_detail) from exc
        if row is None:
            raise RuntimeError(f"The {self.what} was not recorded")
        return row

    async def heartbeat(self, job_id: str, worker_id: str) -> None:
        """Refresh the running job's heartbeat; raise :class:`JobClosed` if no longer owned."""
        if not await self.update(job_id, worker_id, "heartbeat_at = now()", {}):
            raise JobClosed()

    async def advance(
        self, job_id: str, worker_id: str, assignments: str, params: dict[str, Any]
    ) -> None:
        """Write progress fields alongside a heartbeat; raise :class:`JobClosed` if closed."""
        if not await self.update(job_id, worker_id, f"heartbeat_at = now(), {assignments}", params):
            raise JobClosed()

    async def close_stale(self, session: AsyncSession) -> None:
        """Close as failed an active job with no sign of its load for the stale window: a
        running job's last sign is its heartbeat, a queued one's its request (its run starts
        at once). The database clock judges both, as it stamped them. The caller commits."""
        closed = (
            await session.execute(
                text(
                    f"""
                    UPDATE {self.table}
                    SET {FAILED}
                    WHERE status IN ('queued', 'running')
                      AND COALESCE(heartbeat_at, requested_at)
                          < now() - CAST(:stale_window AS interval)
                    RETURNING id::text AS id
                    """
                ),
                {"stale_window": self.stale_window, "error": self.stale_error},
            )
        ).mappings().all()
        for row in closed:
            self.log.warning("Closed %s %s: its worker is gone", self.what, row["id"])

    async def claim(self, job_id: str, worker_id: str) -> dict[str, Any] | None:
        """Take the queued job for this worker: running, with its first heartbeat. None when
        the job is no longer queued (or gone): it is not this worker's to run."""
        async with get_postgres_sessionmaker()() as session:
            row = (
                await session.execute(
                    text(
                        f"""
                        UPDATE {self.table}
                        SET status = 'running', worker_id = :worker_id,
                            started_at = now(), heartbeat_at = now()
                        WHERE id = CAST(:job_id AS uuid) AND status = 'queued'
                        RETURNING {self.claimed}
                        """
                    ),
                    {"job_id": job_id, "worker_id": worker_id},
                )
            ).mappings().first()
            await session.commit()
        return dict(row) if row is not None else None

    async def update(
        self, job_id: str, worker_id: str | None, assignments: str, params: dict[str, Any]
    ) -> bool:
        """Write to the job while it is this worker's; False once it is not (it was closed).
        Without a worker (a run that could not take its job), only a job still queued is
        written."""
        bound = {**params, "job_id": job_id}
        if worker_id is not None:
            owned = "worker_id = :worker_id"
            bound["worker_id"] = worker_id
        else:
            owned = "status = 'queued'"
        async with get_postgres_sessionmaker()() as session:
            result = await session.execute(
                text(
                    f"UPDATE {self.table} SET {assignments} "
                    f"WHERE id = CAST(:job_id AS uuid) AND {owned} RETURNING id"
                ),
                bound,
            )
            written = result.first() is not None
            await session.commit()
        return written

    async def record_end(self, job_id: str, worker_id: str | None, status: JobEnd, error: str) -> None:
        """End the job as ``status`` says, with its error; when even that fails, say in the log
        which job is left active."""
        try:
            await self.update(job_id, worker_id, end_assignment(status), {"error": error})
        except Exception as exc:  # noqa: BLE001 - logged by type; the job is closed as stale later
            self.log.error(
                "%s %s could not be marked %s (%s); it stays active until it has been silent "
                "for the stale window and is closed",
                self.what,
                job_id,
                status,
                describe_error(exc),
            )

    def progress(self, job_id: str, worker_id: str) -> JobProgress:
        """The run's writer of the job's progress and heartbeat."""
        return JobProgress(self, job_id, worker_id)


class JobProgress:
    """The job's progress and heartbeat, written at most every ``heartbeat_seconds`` from a
    session of its own. :class:`JobClosed` once the job is no longer this worker's; a write
    that fails is logged and the load goes on."""

    def __init__(self, jobs: JobTable, job_id: str, worker_id: str) -> None:
        self._jobs, self._job_id, self._worker_id = jobs, job_id, worker_id
        self._loop = asyncio.get_running_loop()
        self._last = self._loop.time()

    async def write(self, assignments: str, params: dict[str, Any], *, now: bool = False) -> None:
        """Write ``assignments`` with the heartbeat, unless one was written less than
        ``heartbeat_seconds`` ago; ``now`` writes it anyway (a step's end)."""
        moment = self._loop.time()
        if not now and moment - self._last < self._jobs.heartbeat_seconds:
            return
        self._last = moment
        try:
            still_ours = await self._jobs.update(
                self._job_id, self._worker_id, f"heartbeat_at = now(), {assignments}", params
            )
        except Exception as exc:  # noqa: BLE001 - logged by type only; the load goes on
            self._jobs.log.error(
                "%s %s heartbeat failed (%s)", self._jobs.what, self._job_id, describe_error(exc)
            )
            return
        if not still_ours:
            raise JobClosed()


@dataclass(frozen=True)
class RequesterRefusals:
    """A load's job errors for a requester who may no longer have it run: the account no longer
    exists (its deletion unlinks the job), has been deactivated, or is no longer an
    administrator. The wording is the load's own."""

    gone: str
    inactive: str
    not_admin: str

    @classmethod
    def from_template(cls, render: Callable[[str], str]) -> RequesterRefusals:
        """Build the three refusal messages from one lapse-phrase template."""
        return cls(
            gone=render("no longer exists"),
            inactive=render("has been deactivated"),
            not_admin=render("is no longer an administrator"),
        )


async def requester_refusal(
    requested_by_id: str | None,
    requested_by: str | None,
    refusals: RequesterRefusals,
    *,
    system_requesters: frozenset[str] = frozenset({STARTUP_REQUESTER}),
    session: AsyncSession | None = None,
) -> str | None:
    """Why a load is not run, or not committed, for the account that asked for it: the
    ``refusals`` text for an account that is gone, inactive or no administrator. None while it
    is an active administrator, and for a load a system requester queued, which is no
    account's. The account is read in ``session``, or in one of its own."""
    if requested_by_id is None and requested_by in system_requesters:
        return None
    user = None
    if requested_by_id:
        if session is not None:
            user = await get_current_user_by_id(session, str(requested_by_id))
        else:
            async with get_postgres_sessionmaker()() as own_session:
                user = await get_current_user_by_id(own_session, str(requested_by_id))
    if user is None:
        return refusals.gone
    if not user.is_active:
        return refusals.inactive
    if not is_admin_user(user):
        return refusals.not_admin
    return None
