"""The analyst's assessment of a conventional NIPT's target (``cnipt_assessment_pg``) over real
Postgres: saved beside the result it was made of, changed and removed only against the version it
was loaded in, each change one clinical audit event, and gone with its sample. All values are
synthetic.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from fastapi import HTTPException
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

pytestmark = pytest.mark.integration

ANALYSIS = "conventional_nipt:ZW1"


def test_an_assessment_is_versioned_audited_and_removed_with_its_sample() -> None:
    from backend.app.core.postgres import close_postgres_engine, get_postgres_sessionmaker, init_postgres_schema
    from backend.app.schemas import CniptAssessmentUpdate, CniptTargetOut
    from backend.app.services.cnipt_assessment_pg import cnipt_assessment_rows, save_cnipt_assessment

    async def _run() -> None:
        try:
            await init_postgres_schema()
            sm = get_postgres_sessionmaker()
            family = f"cnipt-assessment-{uuid4()}"
            async with sm() as s:
                family_uuid = (
                    await s.execute(
                        text("INSERT INTO families (family_id) VALUES (:f) RETURNING id::text"), {"f": family}
                    )
                ).scalar_one()
                sample_uuid = (
                    await s.execute(
                        text(
                            "INSERT INTO samples (sample_id, family_id, sex) "
                            "VALUES (:s, CAST(:f AS uuid), 'female') RETURNING id::text"
                        ),
                        {"s": f"PLASMA-{uuid4()}", "f": family_uuid},
                    )
                ).scalar_one()
                await s.commit()

            async def save(
                username: str,
                assessment: str | None,
                note: str | None = None,
                *,
                expected: datetime | None = None,
                verdict: str = "high_risk",
            ) -> None:
                async with sm() as s:
                    await save_cnipt_assessment(
                        s,
                        context=SimpleNamespace(family_uuid=family_uuid, family_id=family),  # type: ignore[arg-type]
                        analysis=ANALYSIS,
                        sample_uuid=sample_uuid,
                        target=CniptTargetOut.model_validate(
                            {"target": "21", "verdict": verdict, "reasons": ["z 9.0"], "claimed": True, "assessment": None}
                        ),
                        payload=CniptAssessmentUpdate.model_validate(
                            {
                                "sample_id": "PLASMA1",
                                "target": "21",
                                "assessment": assessment,
                                "note": note,
                                "expected_updated_at": expected,
                            }
                        ),
                        user=SimpleNamespace(id=None, username=username, email=None),  # type: ignore[arg-type]
                    )
                    await s.commit()

            async def stored() -> dict[str, Any] | None:
                async with sm() as s:
                    rows = await cnipt_assessment_rows(s, family_uuid)
                assert set(rows) <= {(sample_uuid, "21")}
                return dict(rows[(sample_uuid, "21")]) if rows else None

            await save("analyst", "agreed")
            first = await stored()
            assert first is not None
            assert (first["assessment"], first["assessed_verdict"], first["assessed_reasons"], first["updated_by"]) == (
                "agreed",
                "high_risk",
                ["z 9.0"],
                "analyst",
            )
            # The same assessment of the same result changes nothing, and stays its author's.
            await save("colleague", "agreed", expected=first["updated_at"])
            assert await stored() == first

            # A save made without the assessment stored now is refused, and carries it.
            with pytest.raises(HTTPException) as conflict:
                await save("colleague", "technical_artifact", "One noisy bin.")
            assert conflict.value.status_code == 409
            assert conflict.value.detail["current"]["assessment"] == "agreed"  # type: ignore[index]
            assert await stored() == first

            await save("colleague", "technical_artifact", "One noisy bin.", expected=first["updated_at"])
            second = await stored()
            assert second is not None and second["updated_at"] > first["updated_at"]
            assert (second["assessment"], second["note"], second["updated_by"]) == (
                "technical_artifact",
                "One noisy bin.",
                "colleague",
            )
            # The same words of another result are a new assessment.
            await save("analyst", "technical_artifact", "One noisy bin.", expected=second["updated_at"], verdict="inconclusive")
            third = await stored()
            assert third is not None and third["assessed_verdict"] == "inconclusive"
            await save("analyst", None, expected=third["updated_at"])
            assert await stored() is None
            # Removing none is no change.
            await save("analyst", None)

            async with sm() as s:
                events = (
                    await s.execute(
                        text(
                            "SELECT variant_id, actor, action, summary, before, after, metadata "
                            "FROM clinical_audit_events WHERE family_id = CAST(:f AS uuid) ORDER BY created_at"
                        ),
                        {"f": family_uuid},
                    )
                ).mappings().all()
            assert [(event["actor"], event["summary"]) for event in events] == [
                ("analyst", "cNIPT target 21 of PLASMA1: no assessment → Agreed with the result (of high risk)"),
                (
                    "colleague",
                    "cNIPT target 21 of PLASMA1: Agreed with the result (of high risk) → "
                    "Technical artefact (of high risk)",
                ),
                (
                    "analyst",
                    "cNIPT target 21 of PLASMA1: Technical artefact (of high risk) → "
                    "Technical artefact (of inconclusive)",
                ),
                ("analyst", "cNIPT target 21 of PLASMA1: Technical artefact (of inconclusive) → no assessment"),
            ]
            assert {(event["variant_id"], event["action"]) for event in events} == {("cnipt:PLASMA1:21", "cnipt_assessment")}
            assert events[1]["after"]["note"] == "One noisy bin." and events[3]["after"] is None
            assert events[0]["metadata"] == {"modality": "cnipt", "analysis": ANALYSIS}

            # The table itself refuses an assessment that disagrees and does not say why.
            async with sm() as s:
                with pytest.raises(IntegrityError, match="cnipt_target_assessments_note_check"):
                    await s.execute(
                        text(
                            "INSERT INTO cnipt_target_assessments (family_id, sample_id, target, assessment, "
                            "assessed_verdict, assessed_reasons, updated_by, updated_at) VALUES (CAST(:f AS uuid), "
                            "CAST(:s AS uuid), '18', 'repeat_needed', 'high_risk', '[]', 'analyst', now())"
                        ),
                        {"f": family_uuid, "s": sample_uuid},
                    )
                await s.rollback()
            await save("analyst", "agreed")
            async with sm() as s:
                await s.execute(text("DELETE FROM samples WHERE id = CAST(:s AS uuid)"), {"s": sample_uuid})
                await s.commit()
            assert await stored() is None
        finally:
            await close_postgres_engine()

    asyncio.run(_run())
