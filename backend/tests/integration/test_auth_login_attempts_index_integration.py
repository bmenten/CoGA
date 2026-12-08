"""The clean-up of failed sign-in rows is served by an index (real Postgres).

Each recorded failure ends with a statement that removes the rows past the window
(``auth_rate_limit_pg._DELETE_EXPIRED_SQL``). With sequential scans switched off the planner has
to use an index when one can serve the statement, so its plan holds a scan of
``idx_auth_login_attempts_last_failure_at`` and no sequential scan.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.integration


def test_the_expired_row_clean_up_reads_the_last_failure_index() -> None:
    from backend.app.core.postgres import (
        close_postgres_engine,
        get_postgres_sessionmaker,
        init_postgres_schema,
    )
    from backend.app.services.auth_rate_limit_pg import _DELETE_EXPIRED_SQL, _expired_params

    async def _run() -> None:
        try:
            await init_postgres_schema()
            sm = get_postgres_sessionmaker()
            async with sm() as s:
                await s.execute(text("SET LOCAL enable_seqscan = off"))
                plan = "\n".join(
                    row[0]
                    for row in await s.execute(
                        text(f"EXPLAIN {_DELETE_EXPIRED_SQL.text}"),
                        _expired_params(datetime.now(timezone.utc)),
                    )
                )
                assert "idx_auth_login_attempts_last_failure_at" in plan, plan
                assert "Seq Scan" not in plan, plan
                await s.rollback()
        finally:
            await close_postgres_engine()

    asyncio.run(_run())
