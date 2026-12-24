"""The panel list is a summary, the panel's own read holds its content — real Postgres.

``GET /panels`` serves counts and per-assembly spans for each panel and no genes or regions;
``GET /panels/{id}`` serves the one panel's genes and regions as before; the membership read
names the panels a gene is in.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.tests.integration._datastores import fresh_assembly, fresh_species, gene_locus

pytestmark = pytest.mark.integration


def test_list_holds_counts_and_spans_not_content_and_the_detail_still_holds_content() -> None:
    from backend.app.core.postgres import (
        close_postgres_engine,
        get_postgres_sessionmaker,
        init_postgres_schema,
    )
    from backend.app.services.panel_catalog import (
        _PanelMember,
        get_panel_or_404,
        list_panels_data,
        panels_by_gene,
    )
    from backend.app.services.panel_gene_regions import _resolve_gene_regions
    from backend.app.services.panel_metadata_service import _replace_panel_members

    tag = uuid4().hex[:8].upper()
    gene_a, gene_b, in_two = f"ZQX{tag}A", f"ZQX{tag}B", f"ZQX{tag}C"
    gene_id = f"ENSG{uuid4().int % 10**11:011d}"

    async def _run() -> None:
        try:
            await init_postgres_schema()
            sm = get_postgres_sessionmaker()
            async with sm() as s:
                species = await fresh_species(s, f"panel-summary {uuid4()}")
                assembly = await fresh_assembly(s, species, f"panel-summary-{uuid4()}")
                await gene_locus(s, assembly, gene_a, "1", 1_000, 2_000)
                await gene_locus(s, assembly, gene_b, "2", 5_000, 5_500)
                await gene_locus(s, assembly, in_two, "3", 10_000, 10_100)
                user = (
                    await s.execute(
                        text(
                            "INSERT INTO users (username, hashed_password, role, email) "
                            "VALUES (:u, 'x', 'admin', :e) RETURNING id::text"
                        ),
                        {"u": f"summary-{uuid4()}", "e": f"summary-{uuid4()}@x.org"},
                    )
                ).scalar_one()
                panel_ids = {}
                for key, members in (
                    ("big", [_PanelMember(gene_a), _PanelMember(gene_b), _PanelMember(in_two)]),
                    ("small", [_PanelMember(in_two), _PanelMember(gene_id, gene_a)]),
                    ("empty", []),
                ):
                    panel_ids[key] = (
                        await s.execute(
                            text(
                                "INSERT INTO gene_panels (name, created_by) "
                                "VALUES (:n, CAST(:u AS uuid)) RETURNING id::text"
                            ),
                            {"n": f"summary {key} {tag}", "u": user},
                        )
                    ).scalar_one()
                    resolution = await _resolve_gene_regions(s, [m.gene for m in members])
                    await _replace_panel_members(
                        s, panel_id=panel_ids[key], members=members, regions=resolution.regions
                    )
                await s.commit()
            async with sm() as s:
                listed = {p.id: p for p in await list_panels_data(s)}
                dumped = listed[panel_ids["big"]].model_dump()
                assert "genes" not in dumped and "regions" not in dumped and "gene_symbols" not in dumped
                big, small, empty = (listed[panel_ids[k]] for k in ("big", "small", "empty"))
                assert (big.gene_count, big.region_count) == (3, 3)
                assert [(span.assembly, span.bases) for span in big.region_spans] == [
                    (big.region_spans[0].assembly, 1_000 + 500 + 100)
                ]
                assert (small.gene_count, small.region_count) == (2, 1)
                assert small.region_spans[0].bases == 100
                assert (empty.gene_count, empty.region_count, empty.region_spans) == (0, 0, [])

                detail = await get_panel_or_404(s, panel_ids["big"])
                assert detail.genes == sorted([gene_a, gene_b, in_two])
                assert len(detail.regions) == 3
                assert detail.gene_count == big.gene_count

                membership = await panels_by_gene(s, [gene_a, in_two, "ZQXNONE", ""])
                assert membership.panels_by_gene == {
                    gene_a: [f"summary big {tag}", f"summary small {tag}"],
                    in_two: [f"summary big {tag}", f"summary small {tag}"],
                }
        finally:
            await close_postgres_engine()

    asyncio.run(_run())
