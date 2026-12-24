"""The gene panels requested for each of a family's analyses (REQ-DIAG-018), on real Postgres.

A family holds long-read WGS and an expanded carrier screening. Two panels are requested for the first
and one for the second, one is taken away again; a change made from other panels than the analysis has,
one that names no panel and a second panel for the screen are refused and leave everything as it was.
Each change, and only a change, is one clinical audit event with the panels before and after. The
family's record lists them, the carrier couple reads the screen's, and the report's part names the genes
without a place in the family's assembly. A requested panel cannot be deleted.

A second family has a panel requested before it holds an analysis: each analysis imported since has it,
until one of them is changed, and an import undone gives it back to the family.

Synthetic values only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py).
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.tests.integration._datastores import admin_account, run_closing_stores
from backend.tests.integration._signed_analyses import fresh_project, remove_project

pytestmark = pytest.mark.integration

LONG_READ, SCREEN = "long_read_wgs", "expanded_carrier_screening"
NIPT = "monogenic_nipt:ZW1"


def test_panels_are_requested_for_each_analysis_and_read_by_the_carrier_couple() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.schemas import GenePanelCreate
    from backend.app.schemas.families import RequestedPanelsUpdate
    from backend.app.services.clinical_audit_service import verify_clinical_audit_chain
    from backend.app.services.couple_screen import _couple_panel
    from backend.app.services.family_metadata_context import build_family_metadata_context
    from backend.app.services.marked_searches import marked_searches_record
    from backend.app.services.metadata_service import get_family_record
    from backend.app.services.panel_metadata_service import create_panel_data, delete_panel_data
    from backend.app.services.requested_panel_update import (
        ONE_FOR_A_SCREEN,
        PANELS_CHANGED,
        REQUESTED_PANELS_ACTION,
        update_requested_panels_for_user,
    )
    from backend.app.services.signed_record_requested_panels import requested_panels_read

    tag = uuid4().hex[:8].upper()
    family_id, assembly = f"ASKED-{tag}", f"ASKED{tag}"
    # One gene the assembly holds, one it does not.
    held, unknown = f"HELD{tag}", f"UNKNOWN{tag}"

    async def _run() -> None:
        sm = get_postgres_sessionmaker()
        async with sm() as s:
            admin = await admin_account(s, f"asked-{tag}")
            project, assembly_id, species = await fresh_project(s, f"asked {tag}", assembly)
            family_uuid = (
                await s.execute(
                    text(
                        "WITH f AS (INSERT INTO families (family_id, metadata) VALUES (:f, CAST(:m AS jsonb)) RETURNING id), "
                        "p AS (INSERT INTO family_projects (family_id, project_id) SELECT id, CAST(:p AS uuid) FROM f) "
                        "SELECT id::text FROM f"
                    ),
                    {"f": family_id, "p": project, "m": f'{{"analyses": ["{LONG_READ}", "{SCREEN}"]}}'},
                )
            ).scalar_one()
            await s.execute(
                text(
                    "INSERT INTO genes (assembly_id, gene_id, hgnc_symbol, chr, start, \"end\", strand, biotype, description, source) "
                    "VALUES (CAST(:a AS uuid), :g, :g, '1', 100, 200, 1, 'protein_coding', '', 'test')"
                ),
                {"a": assembly_id, "g": held},
            )
            await s.commit()
            panels = {
                name: (
                    await create_panel_data(s, GenePanelCreate(name=f"{name} {tag}", genes=genes), admin)
                ).panel.id
                for name, genes in (("Epilepsy", [held, unknown]), ("Ataxia", [held]), ("Couple", [held]))
            }
        name_of = {panel_id: name for name, panel_id in panels.items()}

        async def request(*names: str, replaces: tuple[str, ...] = (), analysis: str = LONG_READ) -> dict[str | None, list[str]]:
            async with sm() as s:
                family = await update_requested_panels_for_user(
                    s,
                    family_id=family_id,
                    update=RequestedPanelsUpdate(
                        analysis=analysis,
                        panel_ids=[panels.get(name, name) for name in names],
                        replaces=[panels[name] for name in replaces],
                    ),
                    user=admin,
                )
            read: dict[str | None, list[str]] = {}
            for panel in family.requested_panels:
                read.setdefault(panel.analysis, []).append(name_of[panel.panel_id])
            return read

        async def refused(*names: str, **change: Any) -> tuple[int, str]:
            with pytest.raises(HTTPException) as answer:
                await request(*names, **change)
            return answer.value.status_code, answer.value.detail

        async def carrier_panel() -> tuple[str, str]:
            """What the family's record and the couple page say the screen reads."""
            async with sm() as s:
                record = (await get_family_record(s, family_id, admin)).carrier_panel
                context = await build_family_metadata_context(s, family_identifier=family_id, user=admin, analysis=SCREEN)
                page = await _couple_panel(s, context)
            assert record is not None and record == page
            return record.panel_id, record.name

        try:
            async with sm() as s:
                assert (await get_family_record(s, family_id, admin)).requested_panels == []
                begecs = (await s.execute(text("SELECT id::text FROM gene_panels WHERE name = 'BeGECS v3'"))).scalar()
                if begecs is None:
                    begecs = (await create_panel_data(s, GenePanelCreate(name="BeGECS v3", genes=[held]), admin)).panel.id
                    panels["BeGECS v3"] = begecs
            assert await request("Epilepsy") == {LONG_READ: ["Epilepsy"]}
            assert await request("Epilepsy", replaces=("Epilepsy",)) == {LONG_READ: ["Epilepsy"]}
            # The first one set stays first, whatever their names.
            both = {LONG_READ: ["Epilepsy", "Ataxia"]}
            assert await request("Ataxia", "Epilepsy", replaces=("Epilepsy",)) == both
            # Another analysis's panels are not the screen's.
            assert await carrier_panel() == (begecs, "BeGECS v3")

            assert await refused("Couple", replaces=("Epilepsy",)) == (409, PANELS_CHANGED)
            assert await refused("Couple", str(uuid4()), analysis=SCREEN) == (404, "Panel not found")
            assert await refused("Couple", "Ataxia", analysis=SCREEN) == (422, ONE_FOR_A_SCREEN)
            assert (await refused("Couple", analysis="pgt"))[0] == 422
            assert await request("Couple", analysis=SCREEN) == {**both, SCREEN: ["Couple"]}
            assert await carrier_panel() == (panels["Couple"], f"Couple {tag}")

            async with sm() as s:
                with pytest.raises(HTTPException) as in_use:
                    await delete_panel_data(s, panels["Epilepsy"], admin)
                assert in_use.value.status_code == 409
                context = await build_family_metadata_context(s, family_identifier=family_id, user=admin, analysis=LONG_READ)
                found = await requested_panels_read(s, context, await marked_searches_record(s, context))
                assert [(panel.name, panel.set_by, panel.genes_without_coordinates) for panel in found.panels] == [
                    (f"Epilepsy {tag}", admin.username, [unknown]),
                    (f"Ataxia {tag}", admin.username, []),
                ]
            left = {LONG_READ: ["Ataxia"], SCREEN: ["Couple"]}
            assert await request("Ataxia", replaces=("Ataxia", "Epilepsy")) == left

            async with sm() as s:
                events = (
                    await s.execute(
                        text(
                            "SELECT before, after, metadata ->> 'analysis' AS analysis, summary FROM clinical_audit_events "
                            "WHERE family_id = CAST(:f AS uuid) AND action = :a ORDER BY created_at, id"
                        ),
                        {"f": family_uuid, "a": REQUESTED_PANELS_ACTION},
                    )
                ).mappings().all()

                def names(side: dict[str, Any]) -> list[str]:
                    return [name_of[panel["panel_id"]] for panel in side["panels"]]

                assert [(event["analysis"], names(event["before"]), names(event["after"])) for event in events] == [
                    (LONG_READ, [], ["Epilepsy"]),
                    (LONG_READ, ["Epilepsy"], ["Epilepsy", "Ataxia"]),
                    (SCREEN, [], ["Couple"]),
                    (LONG_READ, ["Epilepsy", "Ataxia"], ["Ataxia"]),
                ]
                assert all(panel["genes_digest"] for event in events for panel in event["after"]["panels"])
                assert events[-1]["summary"] == (
                    f"Requested gene panels of the long-read WGS Epilepsy {tag} version 1, Ataxia {tag} version 1 "
                    f"→ Ataxia {tag} version 1"
                )
                assert (await verify_clinical_audit_chain(s, family_id)).verified
        finally:
            async with sm() as s:
                await s.execute(
                    text("DELETE FROM family_analysis_gene_panels WHERE family_id = CAST(:f AS uuid)"), {"f": family_uuid}
                )
                await s.execute(
                    text("DELETE FROM gene_panels WHERE id = ANY(CAST(:p AS uuid[]))"), {"p": list(panels.values())}
                )
                await s.commit()
            await remove_project(sm, project, species, assembly)

    run_closing_stores(_run, init_schema=True)


def test_a_panel_requested_before_an_analysis_is_imported_is_that_of_each() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.schemas import GenePanelCreate
    from backend.app.schemas.families import RequestedPanelsUpdate
    from backend.app.services.analysis_gene_panel import load_requested_panels, set_analysis_gene_panel
    from backend.app.services.metadata_service import get_family_record
    from backend.app.services.panel_metadata_service import create_panel_data
    from backend.app.services.requested_panel_update import PANELS_CHANGED, update_requested_panels_for_user

    tag = uuid4().hex[:8].upper()
    family_id, assembly = f"FIRST-{tag}", f"FIRST{tag}"

    async def _run() -> None:
        sm = get_postgres_sessionmaker()
        async with sm() as s:
            admin = await admin_account(s, f"first-{tag}")
            project, _, species = await fresh_project(s, f"first {tag}", assembly)
            family_uuid = (
                await s.execute(
                    text(
                        "WITH f AS (INSERT INTO families (family_id) VALUES (:f) RETURNING id), "
                        "p AS (INSERT INTO family_projects (family_id, project_id) SELECT id, CAST(:p AS uuid) FROM f) "
                        "SELECT id::text FROM f"
                    ),
                    {"f": family_id, "p": project},
                )
            ).scalar_one()
            await s.commit()
            panels = {
                name: (await create_panel_data(s, GenePanelCreate(name=f"{name} {tag}", genes=[f"G{tag}"]), admin)).panel.id
                for name in ("Epilepsy", "Ataxia", "Diagnostic")
            }
        name_of = {panel_id: name for name, panel_id in panels.items()}

        async def holds(*analyses: str) -> dict[str | None, list[str]]:
            """The requested panels of the family once it holds ``analyses``, as an import or its undoing
            leaves them: the record's list, and what the report reads of each analysis."""
            async with sm() as s:
                await s.execute(
                    text(
                        "UPDATE families SET metadata = jsonb_build_object('analyses', CAST(:a AS text[])) "
                        "WHERE id = CAST(:f AS uuid)"
                    ),
                    {"f": family_uuid, "a": list(analyses)},
                )
                await s.commit()
                family = await get_family_record(s, family_id, admin)
                listed: dict[str | None, list[str]] = {}
                for panel in family.requested_panels:
                    listed.setdefault(panel.analysis, []).append(name_of[panel.panel_id])
                for analysis in analyses or ("",):
                    read = await load_requested_panels(
                        s, family_uuid=family_uuid, metadata=family.metadata, analysis=analysis
                    )
                    assert [name_of[panel.panel_id] for panel in read] == listed.get(analysis or None, [])
                    assert {panel.set_by for panel in read} <= {admin.username}
            return listed

        async def request(analysis: str | None, *names: str, replaces: tuple[str, ...]) -> None:
            async with sm() as s:
                await update_requested_panels_for_user(
                    s,
                    family_id=family_id,
                    update=RequestedPanelsUpdate(
                        analysis=analysis,
                        panel_ids=[panels[name] for name in names],
                        replaces=[panels[name] for name in replaces],
                    ),
                    user=admin,
                )

        try:
            await request(None, "Epilepsy", replaces=())
            assert await holds() == {None: ["Epilepsy"]}
            assert await holds(LONG_READ) == {LONG_READ: ["Epilepsy"]}
            assert await holds(LONG_READ, SCREEN, "pgt", NIPT) == {LONG_READ: ["Epilepsy"], SCREEN: ["Epilepsy"]}

            # A change of one analysis's panels leaves the other's; a NIPT's diagnostic panel is no request.
            async with sm() as s:
                await set_analysis_gene_panel(
                    s,
                    family_uuid=family_uuid,
                    family_identifier=family_id,
                    analysis=NIPT,
                    analysis_label="monogenic NIPT",
                    panel_id=panels["Diagnostic"],
                    user=admin,
                )
            with pytest.raises(HTTPException) as outdated:
                await request(LONG_READ, "Ataxia", replaces=())
            assert (outdated.value.status_code, outdated.value.detail) == (409, PANELS_CHANGED)
            both = ["Epilepsy", "Ataxia"]
            await request(LONG_READ, *both, replaces=("Epilepsy",))
            assert await holds(LONG_READ, SCREEN, NIPT) == {LONG_READ: both, SCREEN: ["Epilepsy"]}
            # Undone imports: what was requested is that of what is left, each panel once.
            assert await holds(SCREEN) == {SCREEN: both}
            assert await holds() == {None: both}

            await holds(LONG_READ, SCREEN, NIPT)
            await request(LONG_READ, "Ataxia", replaces=("Epilepsy", "Ataxia"))
            assert await holds(LONG_READ, SCREEN, NIPT) == {LONG_READ: ["Ataxia"], SCREEN: ["Epilepsy"]}
            assert await holds() == {None: both}
            await request(None, replaces=("Epilepsy", "Ataxia"))
            assert await holds() == await holds(LONG_READ, SCREEN) == {}
            assert await holds(NIPT) == {}
            async with sm() as s:
                left = await s.execute(
                    text("SELECT analysis FROM family_analysis_gene_panels WHERE family_id = CAST(:f AS uuid)"),
                    {"f": family_uuid},
                )
                assert left.scalars().all() == [NIPT]
        finally:
            async with sm() as s:
                await s.execute(
                    text("DELETE FROM family_analysis_gene_panels WHERE family_id = CAST(:f AS uuid)"), {"f": family_uuid}
                )
                await s.execute(
                    text("DELETE FROM gene_panels WHERE id = ANY(CAST(:p AS uuid[]))"), {"p": list(panels.values())}
                )
                await s.commit()
            await remove_project(sm, project, species, assembly)

    run_closing_stores(_run, init_schema=True)
