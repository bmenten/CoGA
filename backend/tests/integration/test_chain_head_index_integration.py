"""The chain-head read of each hash chain is served by an index (real Postgres).

Each writer reads the newest row of its family ID's chain before it appends: the clinical audit
trail (also the orphan chain of events with no family ID), the report sign-outs and the pedigree
versions. With sequential scans switched off the planner has to use an index when one can serve
the statement, so the plan of each statement, as the writer runs it, holds an index scan and
no sequential scan of the chain's table.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.integration


def test_each_chain_head_read_uses_an_index() -> None:
    from backend.app.core.postgres import (
        close_postgres_engine,
        get_postgres_sessionmaker,
        init_postgres_schema,
    )
    from backend.app.services.clinical_audit_service import chain_head_statement
    from backend.app.services.family_structure_audit import _CHAIN_HEAD as pedigree_head
    from backend.app.services.report_signout_service import _SIGNOUT_CHAIN_HEAD as signout_head

    audit, audit_params = chain_head_statement("FAM-CHAIN")
    orphan, orphan_params = chain_head_statement(None)
    statements = {
        "clinical audit": (audit, audit_params),
        "clinical audit, no family ID": (orphan, orphan_params),
        "report sign-out": (signout_head, {"fident": "FAM-CHAIN"}),
        "pedigree": (pedigree_head, {"family_identifier": "FAM-CHAIN"}),
    }

    async def _run() -> None:
        try:
            await init_postgres_schema()
            sm = get_postgres_sessionmaker()
            async with sm() as s:
                await s.execute(text("SET LOCAL enable_seqscan = off"))
                for name, (statement, params) in statements.items():
                    plan = "\n".join(
                        row[0] for row in await s.execute(text(f"EXPLAIN {statement.text}"), params)
                    )
                    assert "Index" in plan and "Seq Scan" not in plan, f"{name}:\n{plan}"
                await s.rollback()
        finally:
            await close_postgres_engine()

    asyncio.run(_run())
