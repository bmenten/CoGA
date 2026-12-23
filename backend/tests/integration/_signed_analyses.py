"""A project with signed family analyses on real Postgres, for the lists read after sign-out
(``clinvar_new_pathogenic``, ``new_gene_candidates``): the sign-outs are written straight into
``report_signouts``, with the sections those lists read."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from sqlalchemy import text

from backend.tests._signed_record_fixture import complete_snapshot
from backend.tests.integration._datastores import fresh_assembly, fresh_species


async def fresh_project(session: Any, name: str, assembly: str) -> tuple[str, str, str]:
    """A project on an assembly and a species of its own, not committed: the UUIDs of the project,
    the assembly and the species (whose deletion takes the assembly)."""

    species = await fresh_species(session, assembly)
    assembly_id = await fresh_assembly(session, species, assembly)
    project = (
        await session.execute(
            text(
                "INSERT INTO projects (name, species_id, assembly_id) "
                "VALUES (:n, CAST(:s AS uuid), CAST(:a AS uuid)) RETURNING id::text"
            ),
            {"n": name, "s": species, "a": assembly_id},
        )
    ).scalar_one()
    return str(project), assembly_id, species


async def signed_family(
    session: Any, project: str, name: str, *, assembly: str, signed_at: datetime, **sections: Any
) -> str:
    """A family ``name`` of the project with one signed version, not committed: its UUID.
    ``sections`` replace those of the signed record that are left empty here."""

    family = (
        await session.execute(
            text("INSERT INTO families (family_id, metadata) VALUES (:f, '{}'::jsonb) RETURNING id::text"), {"f": name}
        )
    ).scalar_one()
    await session.execute(
        text("INSERT INTO family_projects (family_id, project_id) VALUES (CAST(:f AS uuid), CAST(:p AS uuid))"),
        {"f": family, "p": project},
    )
    record = {
        "analysis_type": None,
        "assembly": assembly,
        "reported_variants": [],
        "drift": {"drifted": []},
        "reference_data": {"clinvar_coga": complete_snapshot()["reference_data"]["clinvar_coga"]},
        "members": {"members": []},
        "gene_panels": {"applied": []},
        **sections,
    }
    await session.execute(
        text(
            "INSERT INTO report_signouts (family_id, family_identifier, version, signed_out_by, "
            "signed_out_at, content_hash, snapshot, row_hash) "
            "VALUES (CAST(:f AS uuid), :l, 1, 'test', :at, :h, CAST(:s AS jsonb), 'row')"
        ),
        {"f": family, "l": name, "at": signed_at, "h": "1" * 64, "s": json.dumps(record)},
    )
    return str(family)


async def remove_project(sessionmaker: Any, project: str, species: str, assembly: str) -> None:
    """Drop the assembly's ClickHouse tables, and delete the project and the species."""

    from backend.app.core.clickhouse import execute_clickhouse
    from backend.app.core.config import settings

    tables = await execute_clickhouse(
        "SELECT name FROM system.tables WHERE database = %(database)s AND startsWith(name, %(prefix)s)",
        {"database": settings.clickhouse_database, "prefix": f"{assembly}/"},
    )
    for (name,) in tables or []:
        await execute_clickhouse(f"DROP TABLE IF EXISTS {settings.clickhouse_database}.`{name}`")
    async with sessionmaker() as session:
        await session.execute(text("DELETE FROM projects WHERE id = CAST(:p AS uuid)"), {"p": project})
        await session.execute(text("DELETE FROM species WHERE id = CAST(:s AS uuid)"), {"s": species})
        await session.commit()
