"""The analyst's conclusion of a PGT embryo (``pgt_conclusion_pg``, REQ-PGT-017) over real Postgres: saved
beside the reading it was made of, changed and removed only against the version and the reading it was
loaded in, read as made of an earlier result once CoGA reads the embryo otherwise, each change one clinical
audit event; kept when its embryo is renamed and gone with it. All values are synthetic.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from fastapi import HTTPException
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from backend.tests._signed_record_fixture import pgt_section

pytestmark = pytest.mark.integration


def _analysis(call: str = "carrier") -> Any:
    """The fixture's analysis of EMB1 (a trisomy 21, chr16 not read), called ``call`` at its one indication."""
    from backend.app.schemas.pgt import PgtAnalysisOut, ServedPgtAnalysisOut
    from backend.app.services.pgt_conclusion_rules import conclusion_choices

    section = pgt_section()
    section["indications"][0]["embryos"][0]["call"] = call
    analysis = PgtAnalysisOut.model_validate(section)
    return ServedPgtAnalysisOut(
        **dict(analysis), blocks_version="v1", relatives_unread=False, conclusion_choices=conclusion_choices(analysis)
    )


def test_a_conclusion_is_versioned_audited_and_asked_again_when_the_embryos_result_changed() -> None:
    from backend.app.core.postgres import close_postgres_engine, get_postgres_sessionmaker, init_postgres_schema
    from backend.app.schemas.pgt import PgtEmbryoConclusionOut
    from backend.app.schemas.pgt_conclusion import PgtEmbryoConclusionUpdate
    from backend.app.services.pgt_conclusion_pg import attach_pgt_conclusions, save_pgt_conclusion

    async def _run() -> None:
        try:
            await init_postgres_schema()
            sm = get_postgres_sessionmaker()
            family = f"pgt-conclusion-{uuid4()}"

            async def scalar(sql: str, **params: Any) -> Any:
                async with sm() as s:
                    value = (await s.execute(text(sql), params)).scalar_one()
                    await s.commit()
                    return value

            family_uuid = await scalar("INSERT INTO families (family_id) VALUES (:f) RETURNING id::text", f=family)
            embryo_uuid = await scalar(
                "INSERT INTO samples (sample_id, family_id, sex) VALUES (:s, CAST(:f AS uuid), 'und') RETURNING id::text",
                s=f"EMB-{uuid4()}",
                f=family_uuid,
            )
            context: Any = SimpleNamespace(
                family_uuid=family_uuid, family_id=family, sample_name_to_uuid={"EMB1": embryo_uuid}
            )

            async def held(call: str = "carrier") -> PgtEmbryoConclusionOut | None:
                analysis = _analysis(call)
                async with sm() as s:
                    await attach_pgt_conclusions(s, context, analysis)
                return analysis.combined[0].conclusion

            async def save(
                username: str,
                conclusion: tuple[str, str, str | None] | None,
                *,
                over: PgtEmbryoConclusionOut | None = None,
                call: str = "carrier",
                shown: str = "carrier",
                sample: str = "EMB1",
            ) -> None:
                """``conclusion``: the result, the chromosomes and the note; ``call`` CoGA's call now and
                ``shown`` the one the analyst was shown."""
                payload = PgtEmbryoConclusionUpdate.model_validate(
                    {
                        "sample": sample,
                        "conclusion": None
                        if conclusion is None
                        else {
                            "results": [{"position": 1, "result": conclusion[0]}],
                            "chromosomes": conclusion[1],
                            "note": conclusion[2],
                        },
                        "reading": _analysis(shown).conclusion_choices[0].reading,
                        "expected_updated_at": over.updated_at if over else None,
                    }
                )
                user: Any = SimpleNamespace(id=None, username=username, email=None)
                async with sm() as s:
                    await save_pgt_conclusion(s, context=context, analysis=_analysis(call), payload=payload, user=user)
                    await s.commit()

            async def refused(*args: Any, **kwargs: Any) -> HTTPException:
                before = await held()
                with pytest.raises(HTTPException) as refusal:
                    await save(*args, **kwargs)
                assert await held() == before
                return refusal.value

            assert await held() is None
            assert (await refused("analyst", ("carrier", "not_requested", None), sample="EMB9")).status_code == 404
            # What may not follow from the call, and a finding without a word on it.
            assert (await refused("analyst", ("unaffected_non_carrier", "not_requested", "Seen."))).status_code == 422
            assert (await refused("analyst", ("carrier", "abnormal", None))).status_code == 422

            await save("analyst", ("carrier", "abnormal", "Trisomy 21."))
            first = await held()
            assert first is not None
            assert (first.results[0].model_dump(), first.chromosomes, first.note, first.current, first.updated_by) == (
                {"position": 1, "label": "CFTR", "call": "carrier", "one_side": None, "result": "carrier"},
                "abnormal",
                "Trisomy 21.",
                True,
                "analyst",
            )
            # The same conclusion of the same results changes nothing, and stays its author's.
            await save("colleague", ("carrier", "abnormal", "Trisomy 21."), over=first)
            assert await held() == first

            # A save made without the conclusion stored now is refused, and carries it.
            conflict = await refused("colleague", ("inconclusive", "abnormal", "Few markers."))
            detail: Any = conflict.detail
            assert (conflict.status_code, detail["current"]["results"][0]["result"]) == (409, "carrier")

            await save("colleague", ("inconclusive", "abnormal", "Few markers; trisomy 21."), over=first)
            second = await held()
            assert second is not None and second.updated_at > first.updated_at
            assert (second.results[0].result, second.updated_by) == ("inconclusive", "colleague")

            # The embryo is called at risk now: the conclusion is of an earlier result, and one made of what the
            # analyst was shown before is refused, whatever it says.
            earlier = await held("affected_or_at_risk")
            assert earlier is not None and (earlier.current, earlier.results[0].call) == (False, "carrier")
            outdated = await refused(
                "analyst", ("inconclusive", "abnormal", "x"), over=second, call="affected_or_at_risk"
            )
            changed: Any = outdated.detail
            assert (outdated.status_code, changed["code"]) == (409, "review_conflict")
            # The same words of the result as it is now are a new conclusion.
            at_risk = {"call": "affected_or_at_risk", "shown": "affected_or_at_risk"}
            await save("analyst", ("inconclusive", "abnormal", "Few markers; trisomy 21."), over=second, **at_risk)
            third = await held("affected_or_at_risk")
            assert third is not None and (third.current, third.updated_by) == (True, "analyst")

            # Removing one asks for no reading; removing none is no change.
            await save("analyst", None, over=third)
            assert await held() is None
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
            inconclusive = "CFTR inconclusive; chromosomes: abnormal"
            assert [(event["actor"], event["summary"]) for event in events] == [
                ("analyst", "PGT embryo EMB1: no conclusion → CFTR carrier; chromosomes: abnormal"),
                ("colleague", f"PGT embryo EMB1: CFTR carrier; chromosomes: abnormal → {inconclusive}"),
                ("analyst", f"PGT embryo EMB1: {inconclusive} → {inconclusive}"),
                ("analyst", f"PGT embryo EMB1: {inconclusive} → no conclusion"),
            ]
            assert {(event["variant_id"], event["action"]) for event in events} == {
                ("pgt:EMB1", "pgt_embryo_conclusion")
            }
            assert (events[1]["after"]["note"], events[3]["after"], events[0]["metadata"]) == (
                "Few markers; trisomy 21.",
                None,
                {"modality": "pgt"},
            )
            # What each was made of is on the trail: the third differs from the second by it alone.
            calls = [event["after"]["made_of"]["indications"][0]["embryo"]["call"] for event in events[:3]]
            assert calls == ["carrier", "carrier", "affected_or_at_risk"]

            # The table itself refuses a finding that is not said.
            async with sm() as s:
                with pytest.raises(IntegrityError, match="pgt_embryo_conclusions_note_check"):
                    await s.execute(
                        text(
                            "INSERT INTO pgt_embryo_conclusions (family_id, sample_id, results, chromosomes, made_of, "
                            "updated_by, updated_at) VALUES (CAST(:f AS uuid), CAST(:s AS uuid), '[]', 'mosaic_low', "
                            "'{}', 'analyst', now())"
                        ),
                        {"f": family_uuid, "s": embryo_uuid},
                    )

            # A renamed embryo keeps its conclusion; a deleted one takes it along.
            await save("analyst", ("carrier", "not_requested", None))
            await scalar(
                "UPDATE samples SET sample_id = :s WHERE id = CAST(:u AS uuid) RETURNING 1", s=f"NEW-{uuid4()}", u=embryo_uuid
            )
            assert await held() is not None
            await scalar("DELETE FROM samples WHERE id = CAST(:u AS uuid) RETURNING 1", u=embryo_uuid)
            assert await held() is None
        finally:
            await close_postgres_engine()

    asyncio.run(_run())
