"""What is stated of the pregnancy of each of a family's NIPTs (``analysis_pregnancy``), on real
Postgres.

A family holds the monogenic and the conventional NIPT of one pregnancy and a short-read analysis.
Each import gives its NIPT the facts of its own package, so one that states none leaves them not
stated; the facts an analyst saved no import replaces, and an import whose package states others,
or none, says so. A save made from other facts than the analysis has is refused, as is one for an
analysis that is no NIPT of the family. Each change, and only a change, is one clinical audit event
of its analysis. The table holds only what the model allows, and the family's deletion takes its
rows.

Synthetic values only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py).
"""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from backend.tests.integration._datastores import admin_account, run_closing_stores
from backend.tests.integration._signed_analyses import fresh_project, remove_project

pytestmark = pytest.mark.integration

MONOGENIC, CONVENTIONAL, SHORT_READ = "monogenic_nipt:ZW1", "conventional_nipt:ZW1", "short_read_wgs"


def test_each_nipt_has_the_facts_its_package_stated_or_an_analyst_saved() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.schemas.pregnancy import PregnancyFacts, PregnancyFactsUpdate, PregnancyOut
    from backend.app.services.analysis_pregnancy import (
        PREGNANCY_ACTION,
        PREGNANCY_CHANGED,
        get_analysis_pregnancy,
        package_facts_not_taken,
        take_package_pregnancy,
        update_pregnancy_facts_for_user,
    )
    from backend.app.services.analysis_scope import AnalysisNotNamed
    from backend.app.services.clinical_audit_service import verify_clinical_audit_chain
    from backend.app.services.family_package_common import PackageManifest
    from backend.app.services.family_package_records import package_sources, suffixed_source
    from backend.app.services.import_watcher_assess import family_state

    tag = uuid4().hex[:10]
    family_id = f"PREGNANT-{tag}"
    first_fetus, second_fetus = f"FETUS1-{tag}", f"FETUS2-{tag}"
    metadata = {
        "analyses": [CONVENTIONAL, MONOGENIC, SHORT_READ],
        "package_imports": {
            MONOGENIC: {"members": [first_fetus], "sources": package_sources(["snv"], suffixed_source("nipt", "ZW1"), "ZW1")},
            CONVENTIONAL: {"members": [first_fetus, second_fetus], "sources": package_sources(["ccnv"], None, "ZW1")},
        },
    }

    def facts(age: str | None, circumstances: list[Any] | None) -> PregnancyFacts:
        return PregnancyFacts(gestational_age=age, circumstances=circumstances)

    def manifest(stated: dict[str, Any] | None, analysis_type: str = "monogenic_nipt") -> PackageManifest:
        return PackageManifest(
            analysis_type=analysis_type,
            pregnancy_id="ZW1" if analysis_type != SHORT_READ else None,
            pregnancy_facts=stated,  # type: ignore[arg-type]
        )

    async def _run() -> None:
        sm = get_postgres_sessionmaker()
        async with sm() as s:
            admin = await admin_account(s, f"pregnancy-{tag}")
            analyst = admin.model_copy(update={"changes_records": True})
            project, _assembly_id, species = await fresh_project(s, f"pregnancy {tag}", f"PREGNANCY{tag}")
            family_uuid = (
                await s.execute(
                    text(
                        "WITH f AS (INSERT INTO families (family_id, metadata) VALUES (:f, CAST(:m AS jsonb)) RETURNING id), "
                        "p AS (INSERT INTO family_projects (family_id, project_id) SELECT id, CAST(:p AS uuid) FROM f) "
                        "SELECT id::text FROM f"
                    ),
                    {"f": family_id, "p": project, "m": json.dumps(metadata)},
                )
            ).scalar_one()
            for name in (first_fetus, second_fetus):
                await s.execute(
                    text(
                        "WITH s AS (INSERT INTO samples (sample_id, family_id, sex) "
                        "VALUES (:s, CAST(:f AS uuid), 'und') RETURNING id) "
                        "INSERT INTO family_members (family_id, sample_id, role) SELECT CAST(:f AS uuid), id, 'fetus' FROM s"
                    ),
                    {"s": name, "f": family_uuid},
                )
            await s.commit()

        async def package(stated: dict[str, Any] | None, analysis_type: str = "monogenic_nipt") -> str | None:
            """An import whose package states ``stated``; what it says of facts it did not take, as
            the check of its delivery said before."""
            package_manifest = manifest(stated, analysis_type)
            async with sm() as s:
                checked = await package_facts_not_taken(s, family_identifier=family_id, manifest=package_manifest)
            async with sm() as s:
                said = await take_package_pregnancy(
                    s,
                    family_uuid=family_uuid,
                    family_identifier=family_id,
                    manifest=package_manifest,
                    user=analyst,
                )
            assert said == checked
            return said

        async def read(analysis: str = MONOGENIC) -> PregnancyOut:
            async with sm() as s:
                return await get_analysis_pregnancy(s, family_id=family_id, analysis=analysis, user=admin)

        async def save(new: PregnancyFacts, *, replaces: PregnancyFacts, analysis: str = MONOGENIC) -> PregnancyOut:
            async with sm() as s:
                return await update_pregnancy_facts_for_user(
                    s,
                    family_id=family_id,
                    update=PregnancyFactsUpdate(analysis=analysis, facts=new, replaces=replaces),
                    user=analyst,
                )

        try:
            nothing, first, none_known = facts(None, None), facts("12+3", None), facts("12+3", [])
            shown = await read()
            assert (shown.facts, shown.fetuses, shown.population) == (nothing, [first_fetus], "unknown")

            # The package's facts, twice: one change. "None known" is another fact than not stated.
            for _again in range(2):
                assert await package({"gestational_age": "12+3"}) is None
            assert ((await read()).facts, (await read()).population) == (first, "unknown")
            await package({"gestational_age": "12+3", "circumstances": []})
            shown = await read()
            assert (shown.facts, shown.population) == (none_known, "within")
            # The next package may be of another blood sample: what it does not state is not stated.
            assert await package(None) is None
            assert (await read()).facts == nothing
            # The other NIPT of the pregnancy has facts, and fetuses, of its own.
            await package({"gestational_age": "13+0", "circumstances": ["egg_donation"]}, "conventional_nipt")
            other = await read(CONVENTIONAL)
            assert (len(other.fetuses), other.facts) == (2, facts("13+0", ["egg_donation"]))
            assert (await read()).facts == nothing
            # A package of no pregnancy writes nothing.
            await package(None, SHORT_READ)

            async with sm() as s:
                checked = await family_state(s, family_id)
            corrected = facts("11+6", ["vanishing_twin"])
            saved = await save(corrected, replaces=nothing)
            assert (saved.facts, saved.population) == (corrected, "outside")
            async with sm() as s:
                # A delivery checked before the correction is checked again.
                assert await family_state(s, family_id) != checked

            with pytest.raises(HTTPException) as stale:
                await save(first, replaces=nothing)
            assert (stale.value.status_code, stale.value.detail) == (409, PREGNANCY_CHANGED)
            for analysis in (SHORT_READ, "monogenic_nipt:ZW2"):
                with pytest.raises(AnalysisNotNamed):
                    await save(first, replaces=nothing, analysis=analysis)
                with pytest.raises(AnalysisNotNamed):
                    await read(analysis)

            # No import replaces what the analyst saved, cleared facts included, nor stays silent
            # when its package states others, or none: it may be of another blood sample.
            said = await package({"gestational_age": "12+6", "circumstances": []})
            assert said is not None and "The import keeps the analyst's" in said
            assert await package(corrected.model_dump()) is None
            assert await package(None) == said
            assert (await read()).facts == corrected
            await save(nothing, replaces=corrected)
            assert await package(None) is None
            assert await package({"gestational_age": "12+6"}) == said
            assert (await read()).facts == nothing

            async with sm() as s:
                events = (
                    await s.execute(
                        text(
                            "SELECT metadata ->> 'analysis' AS analysis, before, after, summary FROM clinical_audit_events "
                            "WHERE family_id = CAST(:f AS uuid) AND action = :a ORDER BY created_at, id"
                        ),
                        {"f": family_uuid, "a": PREGNANCY_ACTION},
                    )
                ).all()
                steps = [nothing, first, none_known, nothing, corrected, nothing]
                assert [(event.before, event.after) for event in events if event.analysis == MONOGENIC] == [
                    (before.model_dump(), after.model_dump()) for before, after in zip(steps, steps[1:])
                ]
                assert [event.after for event in events if event.analysis == CONVENTIONAL] == [
                    {"gestational_age": "13+0", "circumstances": ["egg_donation"]}
                ]
                assert events[-1].summary == (
                    "Pregnancy facts of the monogenic NIPT of pregnancy ZW1: 11+6, vanishing twin → gestational age not "
                    "stated, circumstances not stated"
                )
                assert (await verify_clinical_audit_chain(s, family_id)).verified

                for column, value in (("gestational_age", "'12+7'"), ("circumstances", "ARRAY['heparin']")):
                    with pytest.raises(IntegrityError):
                        await s.execute(
                            text(f"UPDATE family_analysis_pregnancies SET {column} = {value} WHERE family_id = CAST(:f AS uuid)"),
                            {"f": family_uuid},
                        )
                    await s.rollback()
                await s.execute(text("DELETE FROM families WHERE id = CAST(:f AS uuid)"), {"f": family_uuid})
                left = await s.execute(
                    text("SELECT count(*) FROM family_analysis_pregnancies WHERE family_id = CAST(:f AS uuid)"),
                    {"f": family_uuid},
                )
                assert left.scalar_one() == 0
                await s.commit()
        finally:
            await remove_project(sm, project, species, f"PREGNANCY{tag}")

    run_closing_stores(_run, init_schema=True)
