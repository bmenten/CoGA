"""The laboratory's request number of each of a family's analyses (``analysis_request``), on real
Postgres.

A family holds a short-read and a long-read analysis. A package gives the first its number, and
one that names none leaves it; an analyst gives the second its own, corrects it and clears it. A
save made from another number than the analysis has is refused, as is one for an analysis the
family does not hold. Each change, and only a change, is one clinical audit event of its analysis;
the number is what the family's record, the catalogue's rows and search, and a sign-out read.

Synthetic values only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py).
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from backend.tests.integration._datastores import admin_account, run_closing_stores
from backend.tests.integration._signed_analyses import fresh_project, remove_project

pytestmark = pytest.mark.integration

SHORT_READ = "short_read_wgs"
LONG_READ = "long_read_wgs"


def test_each_analysis_has_the_request_number_its_package_or_an_analyst_gave_it() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.schemas.families import AnalysisRequestUpdate
    from backend.app.services.analysis_request import (
        REQUEST_ACTION,
        REQUEST_CHANGED,
        analysis_request,
        take_package_request,
        update_analysis_request_for_user,
    )
    from backend.app.services.clinical_audit_service import verify_clinical_audit_chain
    from backend.app.services.family_catalog import FamilyCatalogQuery, list_family_catalog_page
    from backend.app.services.metadata_service import get_family_record

    tag = uuid4().hex[:10]
    family_id, plain_id = f"REQUESTED-{tag}", f"PLAIN-{tag}"

    async def _run() -> None:
        sm = get_postgres_sessionmaker()
        async with sm() as s:
            admin = await admin_account(s, f"request-{tag}")
            analyst = admin.model_copy(update={"changes_records": True})
            project, _assembly_id, species = await fresh_project(s, f"request {tag}", f"REQUEST{tag}")
            family_uuid, _plain = [
                (
                    await s.execute(
                        text(
                            "WITH f AS (INSERT INTO families (family_id, metadata) VALUES (:f, CAST(:m AS jsonb)) RETURNING id), "
                            "p AS (INSERT INTO family_projects (family_id, project_id) SELECT id, CAST(:p AS uuid) FROM f) "
                            "SELECT id::text FROM f"
                        ),
                        {"f": name, "p": project, "m": metadata},
                    )
                ).scalar_one()
                for name, metadata in (
                    (family_id, f'{{"analyses": ["{LONG_READ}", "{SHORT_READ}"]}}'),
                    (plain_id, "{}"),
                )
            ]
            await s.commit()

        async def package(request_id: str | None) -> None:
            async with sm() as s:
                await take_package_request(
                    s,
                    family_uuid=family_uuid,
                    family_identifier=family_id,
                    analysis=SHORT_READ,
                    request_id=request_id,
                    user=analyst,
                )
                await s.commit()

        async def save(
            request_id: str | None, *, replaces: str | None, analysis: str | None = LONG_READ, family: str = family_id
        ) -> dict[str | None, str]:
            async with sm() as s:
                saved = await update_analysis_request_for_user(
                    s,
                    family_id=family,
                    update=AnalysisRequestUpdate(analysis=analysis, request_id=request_id, replaces=replaces),
                    user=analyst,
                )
            return {request.analysis: request.request_id for request in saved.requests}

        async def found(search: str) -> dict[str, dict[str | None, str | None]]:
            query = FamilyCatalogQuery(page=1, page_size=10, project_id=project, search=search)
            async with sm() as s:
                page = await list_family_catalog_page(s, query, admin)
            return {row.family_id: {entry.analysis: entry.request_id for entry in row.analyses} for row in page.items}

        try:
            async with sm() as s:
                assert (await get_family_record(s, family_id, admin)).requests == []
            await package(f"SR-{tag}")
            await package(f"SR-{tag}")
            await package(None)
            assert await save(f"LR-{tag}", replaces=None) == {LONG_READ: f"LR-{tag}", SHORT_READ: f"SR-{tag}"}
            assert await save(f"LR2-{tag}", replaces=f"LR-{tag}") == {LONG_READ: f"LR2-{tag}", SHORT_READ: f"SR-{tag}"}

            held = {LONG_READ: f"LR2-{tag}", SHORT_READ: f"SR-{tag}"}
            assert await found(f"lr2-{tag}") == {family_id: held}
            assert await found(f"SR-{tag}") == {family_id: held}
            assert await found(tag) == {family_id: held, plain_id: {None: None}}

            with pytest.raises(HTTPException) as stale:
                await save("OTHER", replaces=f"LR-{tag}")
            assert (stale.value.status_code, stale.value.detail) == (409, REQUEST_CHANGED)
            for analysis in (None, "pgt"):
                with pytest.raises(HTTPException) as unknown:
                    await save("OTHER", replaces=None, analysis=analysis)
                assert unknown.value.status_code == 422
            # A family that holds no analysis has one number, of no analysis.
            assert await save(f"P-{tag}", replaces=None, analysis=None, family=plain_id) == {None: f"P-{tag}"}
            assert await found(f"P-{tag}") == {plain_id: {None: f"P-{tag}"}}

            assert await save(None, replaces=f"LR2-{tag}") == {SHORT_READ: f"SR-{tag}"}
            assert await save(None, replaces=None) == {SHORT_READ: f"SR-{tag}"}
            async with sm() as s:
                assert await analysis_request(s, family_uuid, SHORT_READ) == f"SR-{tag}"
                assert await analysis_request(s, family_uuid, LONG_READ) is None
                events = (
                    await s.execute(
                        text(
                            "SELECT metadata ->> 'analysis' AS analysis, before ->> 'request_id' AS was, "
                            "after ->> 'request_id' AS now, summary FROM clinical_audit_events "
                            "WHERE family_id = CAST(:f AS uuid) AND action = :a ORDER BY created_at, id"
                        ),
                        {"f": family_uuid, "a": REQUEST_ACTION},
                    )
                ).all()
                assert [tuple(event[:3]) for event in events] == [
                    (SHORT_READ, None, f"SR-{tag}"),
                    (LONG_READ, None, f"LR-{tag}"),
                    (LONG_READ, f"LR-{tag}", f"LR2-{tag}"),
                    (LONG_READ, f"LR2-{tag}", None),
                ]
                assert events[-1].summary == f"Request number of the long-read WGS LR2-{tag} → none"
                assert (await verify_clinical_audit_chain(s, family_id)).verified
                with pytest.raises(IntegrityError):
                    await s.execute(
                        text("UPDATE family_analysis_requests SET request_id = 'TWO WORDS' WHERE family_id = CAST(:f AS uuid)"),
                        {"f": family_uuid},
                    )
                await s.rollback()
        finally:
            await remove_project(sm, project, species, f"REQUEST{tag}")

    run_closing_stores(_run, init_schema=True)
