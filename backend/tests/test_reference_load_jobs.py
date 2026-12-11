"""The job table the reference-data loads share (DGV, ClinVar, the clinical CNV
knowledgebase), without a database: the statement each operation runs on the load's table,
the guard that says whose job a write is, the stale-job close and its log line, an end that
could not be recorded, and the progress writer's throttle, heartbeat and stop once the job is
no longer this worker's."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import logging
from typing import Any

import pytest

from backend.tests._query_results import MappingRows
from backend.app.services import reference_load_jobs as rlj
from backend.app.services.reference_load_jobs import FAILED, REFUSED, JobClosed, JobTable


class _Session:
    """Records each statement, normalised to single spaces, with its parameters, and answers
    ``returning`` to each."""

    def __init__(self, returning: list[dict[str, Any]] | None = None) -> None:
        self.returning = list(returning or [])
        self.statements: list[tuple[str, dict[str, Any]]] = []
        self.committed = False

    async def __aenter__(self) -> _Session:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def execute(self, statement: Any, params: Any = None) -> MappingRows:
        self.statements.append((" ".join(str(statement).split()), dict(params or {})))
        return MappingRows(self.returning)

    async def commit(self) -> None:
        self.committed = True


def _jobs(**overrides: Any) -> JobTable:
    fields: dict[str, Any] = dict(
        table="dgv_load_jobs",
        what="DGV load",
        claimed="assembly_id::text AS assembly_id, assembly_name",
        stale_window=timedelta(minutes=10),
        stale_error="Interrupted: no sign of its load for 10 minutes.",
        heartbeat_seconds=30.0,
        log=logging.getLogger("test.reference_load_jobs"),
    )
    fields.update(overrides)
    return JobTable(**fields)


def _own_session(monkeypatch: pytest.MonkeyPatch, session: _Session) -> None:
    monkeypatch.setattr(rlj, "get_postgres_sessionmaker", lambda: (lambda: session))


def test_an_end_is_the_status_with_its_worker_cleared_and_the_error_bound() -> None:
    assert FAILED == "status = 'failed', worker_id = NULL, completed_at = now(), error = :error"
    assert REFUSED == "status = 'refused', worker_id = NULL, completed_at = now(), error = :error"


def test_the_stale_close_ends_a_silent_queued_or_running_job_by_the_databases_clock(
    caplog: pytest.LogCaptureFixture,
) -> None:
    session = _Session(returning=[{"id": "job-0"}])
    jobs = _jobs()
    with caplog.at_level(logging.WARNING, logger=jobs.log.name):
        asyncio.run(jobs.close_stale(session))  # type: ignore[arg-type]

    [(sql, params)] = session.statements
    assert sql.startswith(f"UPDATE dgv_load_jobs SET {FAILED} WHERE status IN ('queued', 'running')")
    assert "COALESCE(heartbeat_at, requested_at) < now() - CAST(:stale_window AS interval)" in sql
    assert sql.endswith("RETURNING id::text AS id")
    assert params == {
        "stale_window": timedelta(minutes=10),
        "error": "Interrupted: no sign of its load for 10 minutes.",
    }
    assert "Closed DGV load job-0: its worker is gone" in caplog.text
    assert not session.committed  # the caller commits


def test_a_job_is_claimed_only_while_queued_with_the_columns_the_run_needs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _Session(returning=[{"assembly_id": "asm-1", "assembly_name": "GRCh38"}])
    _own_session(monkeypatch, session)
    jobs = _jobs()

    assert asyncio.run(jobs.claim("job-1", "worker-a")) == {"assembly_id": "asm-1", "assembly_name": "GRCh38"}
    [(sql, params)] = session.statements
    assert sql == (
        "UPDATE dgv_load_jobs SET status = 'running', worker_id = :worker_id, started_at = now(), "
        "heartbeat_at = now() WHERE id = CAST(:job_id AS uuid) AND status = 'queued' "
        "RETURNING assembly_id::text AS assembly_id, assembly_name"
    )
    assert params == {"job_id": "job-1", "worker_id": "worker-a"} and session.committed

    session.returning = []  # no longer queued
    assert asyncio.run(jobs.claim("job-1", "worker-b")) is None


@pytest.mark.parametrize(
    ("worker", "guard", "bound"),
    [
        ("worker-a", "AND worker_id = :worker_id", {"job_id": "job-1", "worker_id": "worker-a"}),
        (None, "AND status = 'queued'", {"job_id": "job-1"}),
    ],
    ids=["by-its-worker", "without-an-owner-only-while-queued"],
)
def test_a_write_is_guarded_by_whose_job_it_is(
    monkeypatch: pytest.MonkeyPatch, worker: str | None, guard: str, bound: dict[str, Any]
) -> None:
    session = _Session(returning=[{"id": "job-1"}])
    _own_session(monkeypatch, session)
    jobs = _jobs(table="clinvar_load_jobs")

    assert asyncio.run(jobs.update("job-1", worker, "heartbeat_at = now()", {})) is True
    [(sql, params)] = session.statements
    assert sql == f"UPDATE clinvar_load_jobs SET heartbeat_at = now() WHERE id = CAST(:job_id AS uuid) {guard} RETURNING id"
    assert params == bound and session.committed

    session.returning = []  # the job is no longer its own
    assert asyncio.run(jobs.update("job-1", worker, "heartbeat_at = now()", {})) is False


def test_an_end_is_recorded_with_its_error_and_a_failure_to_record_it_is_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    session = _Session(returning=[{"id": "job-1"}])
    _own_session(monkeypatch, session)
    jobs = _jobs(what="ClinVar load")

    asyncio.run(jobs.record_end("job-1", "worker-a", "refused", "The file is not the release."))
    [(sql, params)] = session.statements
    assert sql.startswith(f"UPDATE dgv_load_jobs SET {REFUSED} WHERE")
    assert params == {"job_id": "job-1", "worker_id": "worker-a", "error": "The file is not the release."}

    async def broken(*_args: Any, **_kwargs: Any) -> bool:
        raise RuntimeError("the database is away")

    monkeypatch.setattr(jobs, "update", broken)
    with caplog.at_level(logging.ERROR, logger=jobs.log.name):
        asyncio.run(jobs.record_end("job-1", "worker-a", "failed", "The load failed."))
    assert "ClinVar load job-1 could not be marked failed (RuntimeError)" in caplog.text
    assert "the database is away" not in caplog.text  # the error's kind, never its text


def test_progress_is_written_with_the_heartbeat_at_most_once_per_heartbeat_window() -> None:
    jobs = _jobs(heartbeat_seconds=30.0)

    async def scenario() -> list[tuple[str, dict[str, Any]]]:
        progress = jobs.progress("job-1", "worker-a")
        written: list[tuple[str, dict[str, Any]]] = []

        async def update(_job_id: str, _worker_id: str | None, assignments: str, params: dict[str, Any]) -> bool:
            written.append((assignments, dict(params)))
            return True

        jobs.update = update  # type: ignore[method-assign]
        # Within the window of the writer's start: nothing written.
        await progress.write("bytes_read = :bytes_read", {"bytes_read": 1})
        # A step's end is written whatever the window.
        await progress.write("bytes_read = :bytes_read", {"bytes_read": 2}, now=True)
        # Once the window has passed, the next write goes through.
        jobs.heartbeat_seconds = 0.0
        await progress.write("bytes_read = :bytes_read", {"bytes_read": 3})
        return written

    assert asyncio.run(scenario()) == [
        ("heartbeat_at = now(), bytes_read = :bytes_read", {"bytes_read": 2}),
        ("heartbeat_at = now(), bytes_read = :bytes_read", {"bytes_read": 3}),
    ]


def test_progress_stops_the_run_once_the_job_is_no_longer_this_workers() -> None:
    jobs = _jobs(heartbeat_seconds=0.0)

    async def scenario() -> None:
        progress = jobs.progress("job-1", "worker-a")

        async def closed(*_args: Any, **_kwargs: Any) -> bool:
            return False

        jobs.update = closed  # type: ignore[method-assign]
        await progress.write("bytes_read = :bytes_read", {"bytes_read": 1})

    with pytest.raises(JobClosed):
        asyncio.run(scenario())


def test_a_progress_write_that_fails_is_logged_by_its_kind_and_the_load_goes_on(
    caplog: pytest.LogCaptureFixture,
) -> None:
    jobs = _jobs(heartbeat_seconds=0.0)

    async def scenario() -> None:
        progress = jobs.progress("job-1", "worker-a")

        async def broken(*_args: Any, **_kwargs: Any) -> bool:
            raise RuntimeError("the database is away")

        jobs.update = broken  # type: ignore[method-assign]
        await progress.write("bytes_read = :bytes_read", {"bytes_read": 1})

    with caplog.at_level(logging.ERROR, logger=jobs.log.name):
        asyncio.run(scenario())
    assert "DGV load job-1 heartbeat failed (RuntimeError)" in caplog.text
    assert "the database is away" not in caplog.text


def test_job_table_spawn_stop_and_requester_refusals_template() -> None:
    jobs = _jobs()
    refusals = rlj.RequesterRefusals.from_template(lambda lapse: f"Not run: account {lapse}.")
    assert refusals.gone == "Not run: account no longer exists."
    assert refusals.inactive == "Not run: account has been deactivated."
    assert refusals.not_admin == "Not run: account is no longer an administrator."

    async def scenario() -> None:
        started = asyncio.Event()

        async def sleeper() -> None:
            started.set()
            await asyncio.sleep(60)

        task = jobs.spawn(sleeper())
        await started.wait()
        assert task in jobs.tasks
        await jobs.stop_all()
        assert not jobs.tasks
        assert task.cancelled()

    asyncio.run(scenario())


def test_job_table_insert_queued_maps_integrity_error_to_409() -> None:
    from fastapi import HTTPException
    from sqlalchemy.exc import IntegrityError

    class _ConflictSession(_Session):
        def __init__(self) -> None:
            super().__init__()
            self.rolled_back = False

        async def execute(self, statement: Any, params: Any = None) -> MappingRows:
            sql = " ".join(str(statement).split())
            if sql.startswith("INSERT"):
                raise IntegrityError("INSERT", {}, Exception("duplicate key"))
            return await super().execute(statement, params)

        async def rollback(self) -> None:
            self.rolled_back = True

    session = _ConflictSession()
    jobs = _jobs()
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(
            jobs.insert_queued(
                session,  # type: ignore[arg-type]
                insert_sql="INSERT INTO dgv_load_jobs DEFAULT VALUES RETURNING id",
                params={},
                conflict_detail="Already running.",
            )
        )
    assert exc_info.value.status_code == 409
    assert exc_info.value.detail == "Already running."
    assert session.rolled_back
