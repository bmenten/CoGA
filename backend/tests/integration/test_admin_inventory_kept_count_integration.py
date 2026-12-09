"""The admin data inventory of a family reads its small-variant count from the kept summary,
against real Postgres and ClickHouse.

Every write of a family's ``entries`` rebuilds its summary rows in each of its projects
(``refresh_family_small_variant_summaries``), so the inventory reads ``family_variant_summary``
and never groups the family's ``entries`` (millions of rows for a WGS trio):

- the kept count equals the count from the entries (imputed callsets left out, as the summary
  counts) for a family in one project, in two projects and in none (``unassigned``), and its
  read touches no ``entries``, where the count from the entries does;
- a family an import of which is queued, validating or running shows ``import_running`` and no
  count; one flagged import-incomplete shows ``import_incomplete`` and no count; neither state
  reads the family's small variants at all.

Synthetic data only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py).
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.tests.integration._datastores import (
    named_assembly,
    proband_context,
    run_closing_stores,
    small_variant,
)
from backend.tests.integration._query_log import measured, queries_reading

pytestmark = pytest.mark.integration

_ASSEMBLY = "GRCh38"


def _records() -> list[Any]:
    """Two SNVs and an indel, and an imputed SNV the kept count leaves out."""
    return [
        small_variant("1-1000-A-G", []),
        small_variant("1-2000-C-T", []),
        small_variant("2-3000-GA-G", []),
        small_variant("3-4000-T-C", [], source="glimpse2"),
    ]


def test_the_kept_count_equals_the_count_from_the_entries() -> None:
    from backend.app.services.clickhouse_family_small_reads import kept_family_small_variant_total
    from backend.app.services.clickhouse_variant_ids import _small_table_name
    from backend.app.services.clickhouse_variant_storage import (
        count_family_small_variants,
        delete_family_small_variants,
        ensure_clickhouse_variant_tables,
        insert_small_variant_records,
        refresh_family_small_variant_summaries,
    )

    entries = _small_table_name(_ASSEMBLY, "entries")
    run = uuid4().hex[:8]
    families = {
        "one project": (str(uuid4()), [str(uuid4())]),
        "two projects": (str(uuid4()), [str(uuid4()), str(uuid4())]),
        "no project": (str(uuid4()), []),
    }

    async def _run() -> dict[str, dict[str, int]]:
        await ensure_clickhouse_variant_tables(_ASSEMBLY)
        out: dict[str, dict[str, int]] = {}
        try:
            for name, (family_uuid, projects) in families.items():
                await insert_small_variant_records(_ASSEMBLY, family_uuid, projects, _records())
                await refresh_family_small_variant_summaries(_ASSEMBLY, family_uuid)
                context = replace(proband_context(family_uuid, "INVENTORY1", "unused"), project_ids=projects)
                kept_label, live_label = f"inventory-kept-{run}-{name}", f"inventory-live-{run}-{name}"
                kept = await measured(kept_label, kept_family_small_variant_total(context))
                live = await measured(
                    live_label, count_family_small_variants(_ASSEMBLY, family_uuid, project_ids=projects)
                )
                imputed = await count_family_small_variants(
                    _ASSEMBLY, family_uuid, project_ids=projects, source="glimpse2"
                )
                out[name] = {
                    "kept": kept,
                    "live_without_imputed": live - imputed,
                    "kept_reads_entries": await queries_reading(kept_label, entries),
                    "live_reads_entries": await queries_reading(live_label, entries),
                }
        finally:
            for family_uuid, _projects in families.values():
                await delete_family_small_variants(_ASSEMBLY, family_uuid)
        return out

    answers = run_closing_stores(_run)
    for name, answer in answers.items():
        assert answer["kept"] == answer["live_without_imputed"] == 3, name
        assert answer["kept_reads_entries"] == 0, name
        assert answer["live_reads_entries"] > 0, name


def test_the_inventory_shows_an_import_in_place_of_the_count() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.admin_service import get_family_data_inventory_detail
    from backend.app.services.clickhouse_variant_ids import _small_table_name
    from backend.app.services.clickhouse_variant_storage import (
        delete_family_small_variants,
        ensure_clickhouse_variant_tables,
        insert_small_variant_records,
        refresh_family_small_variant_summaries,
    )

    label = f"INVENTORY-{uuid4().hex[:8]}"
    summary = _small_table_name(_ASSEMBLY, "family_variant_summary")
    entries = _small_table_name(_ASSEMBLY, "entries")

    async def _detail(session: Any, state: str) -> dict[str, Any]:
        detail = await measured(f"{label}-{state}", get_family_data_inventory_detail(session, family_id=label))
        return {
            "state": detail.small_variants_state,
            "small_variants": detail.track_counts.get("small_variants"),
            "reads_summary": await queries_reading(f"{label}-{state}", summary),
            "reads_entries": await queries_reading(f"{label}-{state}", entries),
        }

    async def _run() -> dict[str, dict[str, Any]]:
        await ensure_clickhouse_variant_tables(_ASSEMBLY)
        out: dict[str, dict[str, Any]] = {}
        # One session, rolled back at the end: the test leaves no row in Postgres (another
        # module makes the GRCh38 assembly row of its own).
        async with get_postgres_sessionmaker()() as session:
            species, assembly = await named_assembly(session, _ASSEMBLY, f"species-{label}")
            project = (
                await session.execute(
                    text(
                        "INSERT INTO projects (name, species_id, assembly_id) "
                        "VALUES (:n, CAST(:s AS uuid), CAST(:a AS uuid)) RETURNING id::text"
                    ),
                    {"n": f"project-{label}", "s": species, "a": assembly},
                )
            ).scalar_one()
            family_uuid = (
                await session.execute(
                    text("INSERT INTO families (family_id) VALUES (:f) RETURNING id::text"), {"f": label}
                )
            ).scalar_one()
            await session.execute(
                text(
                    "INSERT INTO family_projects (family_id, project_id) "
                    "VALUES (CAST(:f AS uuid), CAST(:p AS uuid))"
                ),
                {"f": family_uuid, "p": project},
            )
            try:
                await insert_small_variant_records(_ASSEMBLY, family_uuid, [project], _records())
                await refresh_family_small_variant_summaries(_ASSEMBLY, family_uuid)
                out["counted"] = await _detail(session, "counted")

                job = (
                    await session.execute(
                        text(
                            "INSERT INTO family_import_jobs (submitted_path, family_id, status, requested_by) "
                            "VALUES ('/packages/INVENTORY', :f, 'running', 'importer') RETURNING id::text"
                        ),
                        {"f": label},
                    )
                ).scalar_one()
                out["running"] = await _detail(session, "running")

                # The import failed and left the family flagged (_flag_family_import_incomplete).
                await session.execute(
                    text("UPDATE family_import_jobs SET status = 'failed' WHERE id = CAST(:j AS uuid)"),
                    {"j": job},
                )
                await session.execute(
                    text(
                        "UPDATE families SET metadata = jsonb_set(metadata, '{import_incomplete}', "
                        "CAST(:flag AS jsonb)) WHERE id = CAST(:f AS uuid)"
                    ),
                    {"f": family_uuid, "flag": json.dumps({"job_id": job, "failed_datasets": ["snv"]})},
                )
                out["incomplete"] = await _detail(session, "incomplete")
            finally:
                await session.rollback()
                await delete_family_small_variants(_ASSEMBLY, family_uuid)
        return out

    answers = run_closing_stores(_run, init_schema=True)
    assert answers["counted"] == {
        "state": "counted",
        "small_variants": 3,
        "reads_summary": 1,
        "reads_entries": 0,
    }
    for name, state in (("running", "import_running"), ("incomplete", "import_incomplete")):
        assert answers[name] == {
            "state": state,
            "small_variants": None,
            "reads_summary": 0,
            "reads_entries": 0,
        }, name
