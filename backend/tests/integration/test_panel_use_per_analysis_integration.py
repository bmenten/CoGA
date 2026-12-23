"""The gene panels a family's searches apply, each on its own analysis, over real Postgres (REQ-CARR-003).

A panel is applied while the family holds no analysis; then the family holds a short-read and a
long-read analysis, and searches of each apply panels, one of them the same in both. Checks that
the trail holds a panel version once per analysis, that a search which names neither analysis
records nothing, that each analysis lists its own panels and the shared one, named so, never the
other's, and that the gene coverage of its record and of its page reads the genes of those panels.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import json
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.tests.integration._datastores import admin_account, fresh_family, run_closing_stores

pytestmark = pytest.mark.integration

SR, LR = "short_read_wgs", "long_read_wgs"


def _record(caller: str) -> dict:
    """The package record of an analysis whose small variants are stored under ``caller``."""
    kinds = ("small_variants", "structural_variants", "tracks", "repeats", "paraphase")
    return {"sources": {kind: [caller] if kind == "small_variants" else [] for kind in kinds}}


def test_each_analysis_lists_the_panels_its_own_searches_applied() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.schemas.genes import GenePanelCreate
    from backend.app.services.analysis_scope import AnalysisNotNamed
    from backend.app.services.clinical_audit_service import verify_clinical_audit_chain
    from backend.app.services.family_metadata_context import build_family_metadata_context
    from backend.app.services.gene_coverage import family_gene_coverage, gene_coverage_record
    from backend.app.services.panel_metadata_service import create_panel_data
    from backend.app.services.panel_use_audit import applied_gene_panels, record_family_panel_use
    from backend.app.services.signout_scope import signout_scope

    family = f"PANELUSE{uuid4().hex[:8].upper()}"
    metadata = {"analyses": [LR, SR], "package_imports": {SR: _record("haplotypecaller"), LR: _record("deepvariant")}}

    async def _run() -> None:
        sm = get_postgres_sessionmaker()
        async with sm() as s:
            user = await admin_account(s, f"panel-use-{uuid4().hex[:8]}")
            family_uuid = await fresh_family(s, family)
            await s.commit()
            panels = {}
            for name, genes in (("before", ["PUA"]), ("both", ["PUB"]), ("long", ["PUC", "PUD"])):
                created = await create_panel_data(s, GenePanelCreate(name=f"{name} {uuid4()}", genes=genes), user)
                panels[name] = str(created.panel.id)
            names = {panel_id: name for name, panel_id in panels.items()}

        async def context(s, analysis: str | None = None):
            return await build_family_metadata_context(s, family_identifier=family, user=user, analysis=analysis)

        async def search(name: str, analysis: str | None = None, search: str = "small_variants") -> None:
            async with sm() as s:
                await record_family_panel_use(
                    s, context=await context(s, analysis), panel_id=panels[name], user=user, search=search
                )

        await search("before")
        async with sm() as s:
            await s.execute(
                text("UPDATE families SET metadata = CAST(:m AS jsonb) WHERE id = CAST(:f AS uuid)"),
                {"m": json.dumps(metadata), "f": family_uuid},
            )
            await s.commit()
        await search("both", SR)
        await search("both", SR, search="small_variants_export")
        await search("both", LR)
        await search("long", LR)
        with pytest.raises(AnalysisNotNamed):
            await search("long")

        async with sm() as s:
            events = (
                await s.execute(
                    text(
                        "SELECT after ->> 'panel_id' AS panel, metadata ->> 'analysis' AS analysis "
                        "FROM clinical_audit_events WHERE family_id = CAST(:f AS uuid) ORDER BY created_at, id"
                    ),
                    {"f": family_uuid},
                )
            ).mappings().all()
            assert [(names[event["panel"]], event["analysis"]) for event in events] == [
                ("before", ""),
                ("both", SR),
                ("both", LR),
                ("long", LR),
            ]
            chain = await verify_clinical_audit_chain(s, family)
            assert chain.verified, chain.reason

            listed = {SR: [("before", None), ("both", SR)], LR: [("before", None), ("both", LR), ("long", LR)]}
            genes = {SR: 2, LR: 4}
            for analysis, expected in listed.items():
                of_analysis = await context(s, analysis)
                applied = await applied_gene_panels(s, of_analysis)
                assert [(names[panel["panel_id"]], panel["analysis"]) for panel in applied] == expected
                # The record's gene coverage and the page's read the genes of the same panels.
                record = await gene_coverage_record(s, of_analysis, signout_scope(metadata, analysis))
                page = await family_gene_coverage(
                    s, of_analysis, user=user, panel_id=None, include_assessed=False, count_only=False
                )
                assert page.panels == sorted(f"{panel['name']} version 1" for panel in applied)
                assert record.gene_count == page.gene_count == genes[analysis]

    run_closing_stores(_run, init_schema=True)
