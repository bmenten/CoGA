"""The import job list on real Postgres: a summary per job, without the log and the reports.

The list the import page polls selects no log, validation issue or dataset report column; a
running job's dataset is cut down in SQL to its name and progress. The job's own route holds
the full record. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.app.services.access_control import CurrentUser
from backend.tests.integration._datastores import run_closing_stores

pytestmark = pytest.mark.integration

JOB_COUNT = 100
LOG_LINES = 400
DATASETS = 8


def _admin() -> CurrentUser:
    return CurrentUser(
        id="u1",
        username="admin",
        email="admin@example.org",
        role="admin",
        metadata_project_ids=[],
        created_at=datetime(2026, 9, 29, tzinfo=timezone.utc),
    )


def _datasets(running: bool) -> list[dict]:
    datasets = [
        {
            "dataset_type": f"dataset{i}",
            "enabled": True,
            "status": "imported",
            "files": [f"snv/file{i}_{n}.vcf.gz" for n in range(20)],
            "samples": ["PROBAND", "MOTHER", "FATHER1"],
            "message": "x" * 200,
            "summary": {"rows": 1000 + i, "detail": ["y" * 100] * 20},
            "progress": {"started_at": "2026-12-07T10:00:00Z", "finished_at": "2026-12-07T10:05:00Z"},
            "clinvar_concordances": [],
        }
        for i in range(DATASETS)
    ]
    if running:
        datasets[-1]["status"] = "running"
        datasets[-1]["progress"] = {
            "started_at": "2026-12-07T10:00:00Z",
            "measured_at": "2026-12-07T10:01:00Z",
            "fraction_read": 0.4,
            "seconds_left": 90.0,
        }
    return datasets


def test_the_job_list_holds_no_log_or_report_and_a_running_job_its_dataset_progress() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services import family_package_jobs as jobs

    label = f"joblist-{uuid4()}"

    async def scenario() -> None:
        sm = get_postgres_sessionmaker()
        async with sm() as s:
            for n in range(JOB_COUNT):
                running = n == 0
                await s.execute(
                    text(
                        """
                        INSERT INTO family_import_jobs
                            (submitted_path, family_id, status, requested_by, requested_at, logs,
                             dataset_summaries, validation_warnings)
                        VALUES (:path, :family, :status, 'admin@example.org',
                                now() + make_interval(mins => 60, secs => :age),
                                CAST(:logs AS jsonb), CAST(:datasets AS jsonb), CAST(:warnings AS jsonb))
                        """
                    ),
                    {
                        "path": f"/import/{label}/{n}",
                        "family": f"{label}-{n}",
                        "status": "running" if running else "completed",
                        "age": JOB_COUNT - n,  # the newest of the table: the list holds these
                        "logs": json.dumps([f"{n}: a log line of the import, number {i}" for i in range(LOG_LINES)]),
                        "datasets": json.dumps(_datasets(running)),
                        "warnings": json.dumps(
                            [{"code": "w", "message": "a warning " * 10, "path": "p"}] * 20
                        ),
                    },
                )
            await s.commit()
        try:
            async with sm() as s:
                summaries = await jobs.list_family_import_jobs(s, user=_admin(), limit=100)
                full = [await jobs.get_family_import_job(s, job_id=summary.id, user=_admin()) for summary in summaries]
            assert len(summaries) == JOB_COUNT
            body = [summary.model_dump(mode="json") for summary in summaries]
            for row in body:
                assert not {"logs", "datasets", "validation_errors", "validation_warnings", "metadata"} & row.keys()
            running_job = next(row for row in body if row["status"] == "running")
            assert running_job["running_dataset"]["dataset_type"] == f"dataset{DATASETS - 1}"
            assert running_job["running_dataset"]["progress"]["fraction_read"] == 0.4
            assert running_job["running_dataset"]["progress"]["seconds_left"] == 90.0
            assert set(running_job["running_dataset"]) == {"dataset_type", "progress"}
            assert all(row["running_dataset"] is None for row in body if row["status"] != "running")
            # The full job still holds the log and the reports.
            assert len(full[1].logs) == LOG_LINES and len(full[1].datasets) == DATASETS
            summary_bytes = len(json.dumps(body))
            full_bytes = len(json.dumps([job.model_dump(mode="json") for job in full]))
            print(f"job list payload for {JOB_COUNT} jobs: summary {summary_bytes} B, full {full_bytes} B")
            assert summary_bytes * 50 < full_bytes
        finally:
            async with sm() as s:
                await s.execute(text("DELETE FROM family_import_jobs WHERE submitted_path LIKE :p"), {"p": f"/import/{label}/%"})
                await s.commit()

    run_closing_stores(scenario, init_schema=True)
