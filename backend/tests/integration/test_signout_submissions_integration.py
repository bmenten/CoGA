"""The sign-out queue on real Postgres (``signout_submissions``, ``signout_submission_pg``).

Two families, one in project SHOWN and one in project HIDDEN, each submit an analysis. Checked:

* the family's report and the queue show the submission with its concerns; an analyst of SHOWN
  reads that family's alone, a superuser both, someone without a project none;
* the concerns read back as they were submitted, on the submission and on the audit trail, a PGT embryo
  with its conclusion included;
* an event of the submitted analysis on the clinical audit trail, or of no analysis, marks the
  submission as changed at that moment; an event of the family's other analysis does not, nor
  does a change of the case's status, nor the submission itself;
* a return keeps the submission with who sent it back, when and why, is refused the second time,
  and is undone by submitting again, which also takes the new concerns and clears the change;
* a sign-out of the analysis removes its submission and leaves the other analysis's;
* a submission outlives the account that made it, and goes with its family.

The report and its reading are stubbed (``test_signout_submissions.py``); the e2e
``test_e2e_signed_pgt_analysis.py`` runs a submission through the API. Skipped unless
``RUN_INTEGRATION=1`` (see conftest.py).
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.tests._signed_record_fixture import built, pgt_section, quiet_body, unreviewed_finding
from backend.tests.integration._datastores import (
    admin_account,
    fresh_assembly,
    fresh_family,
    fresh_species,
    run_closing_stores,
)

pytestmark = pytest.mark.integration

WES, PGT = "whole_exome_sequencing", "pgt"


def test_a_submission_waits_changes_returns_and_closes(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.schemas import SignoutConcernOut
    from backend.app.schemas.signed_record import ReportSnapshotBody
    from backend.app.services import signout_submissions as submissions
    from backend.app.services.access_control import CurrentUser
    from backend.app.services.clinical_audit_service import record_clinical_event
    from backend.app.services.signout_submission_pg import close_submission, family_submissions

    run = uuid4().hex[:8]
    families: dict[str, str] = {}
    concern = SignoutConcernOut(gate="sample_qc", message="Sample QC failed", details=["PROBAND: wrong sex"], findings=[])
    concerns: list[SignoutConcernOut] = [concern]
    [embryo] = pgt_section()["combined"]
    concluded = unreviewed_finding(
        kind="pgt_embryo", key=embryo["sample"], gene=None, reasons=["concluded_without_call"], status=None, samples=[],
        conclusion=embryo["conclusion"],
    )
    open_embryo = built(
        SignoutConcernOut,
        {"gate": "unreviewed_findings", "message": "An embryo is open", "details": [], "findings": [concluded]},
    )

    async def _context(session: Any, *, family_identifier: str, **_kwargs: Any) -> Any:
        return SimpleNamespace(family_uuid=families[family_identifier], family_id=f"{family_identifier}-{run}")

    async def _read(session: Any, context: Any, *, analysis_type: str, **_kwargs: Any) -> ReportSnapshotBody:
        return built(ReportSnapshotBody, quiet_body(family_id=context.family_id, analysis_type=analysis_type))

    monkeypatch.setattr(submissions, "build_family_metadata_context", _context)
    monkeypatch.setattr(submissions, "read_signable_report", _read)
    monkeypatch.setattr(submissions, "signout_concerns", lambda body: list(concerns))

    async def _run() -> None:
        async with get_postgres_sessionmaker()() as session:
            admin = await admin_account(session, f"queue-{run}")
            species = await fresh_species(session, f"queue-{run}")
            assembly = await fresh_assembly(session, species, f"QUEUE{run}")
            projects: dict[str, str] = {}
            for name in ("SHOWN", "HIDDEN"):
                families[name] = await fresh_family(session, f"{name}-{run}")
                projects[name] = (
                    await session.execute(
                        text(
                            "INSERT INTO projects (name, species_id, assembly_id) "
                            "VALUES (:n, CAST(:s AS uuid), CAST(:a AS uuid)) RETURNING id::text"
                        ),
                        {"n": f"queue-{run}-{name}", "s": species, "a": assembly},
                    )
                ).scalar_one()
                await session.execute(
                    text("INSERT INTO family_projects (family_id, project_id) VALUES (CAST(:f AS uuid), CAST(:p AS uuid))"),
                    {"f": families[name], "p": projects[name]},
                )
            await session.commit()

            def _member(*member_of: str) -> CurrentUser:
                return CurrentUser(**{**admin.model_dump(), "role": "analyst", "metadata_project_ids": list(member_of)})

            async def _submit(family: str, analysis: str) -> None:
                await submissions.submit_for_signout(
                    session, family_id=family, user=admin, project_id=None, analysis_type=analysis, notify=told.append
                )

            async def _send_back(reason: str) -> None:
                await submissions.return_submission(
                    session, family_id="SHOWN", user=admin, project_id=None, analysis_type=WES, reason=reason, notify=told.append
                )

            async def _queued(user: CurrentUser) -> list[tuple[str, str | None]]:
                queue = await submissions.signout_queue(session, user)
                return [(item.family_id, item.analysis_type) for item in queue.items if item.family_id.endswith(run)]

            async def _of_family(analysis: str = WES) -> Any:
                held = {entry.analysis_type: entry for entry in await family_submissions(session, families["SHOWN"])}
                return held[analysis]

            async def _event(action: str, analysis: str | None, **states: Any) -> None:
                await record_clinical_event(
                    session, family_uuid=families["SHOWN"], family_identifier=f"SHOWN-{run}", variant_id=None,
                    actor=admin.username, actor_id=admin.id, action=action, summary="an event",
                    metadata={} if analysis is None else {"analysis": analysis}, **states,
                )
                await session.commit()

            told: list[Any] = []
            await _submit("SHOWN", WES)
            await _submit("HIDDEN", WES)
            concerns.append(open_embryo)
            await _submit("SHOWN", PGT)

            shown, hidden, other = (f"SHOWN-{run}", WES), (f"HIDDEN-{run}", WES), (f"SHOWN-{run}", PGT)
            assert await _queued(admin) == [shown, hidden, other]
            assert await _queued(_member(projects["SHOWN"])) == [shown, other]
            assert await _queued(_member()) == []
            first = await _of_family()
            assert (first.submitted_by, first.concerns, first.changed_at) == (admin.username, [concern], None)
            assert (await _of_family(PGT)).concerns == [concern, open_embryo]
            on_the_trail = await session.execute(
                text(
                    "SELECT after -> 'concerns' FROM clinical_audit_events WHERE family_id = CAST(:f AS uuid) "
                    "AND action = 'signout_submitted' AND after ->> 'analysis_type' = :a"
                ),
                {"f": families["SHOWN"], "a": PGT},
            )
            assert [SignoutConcernOut.model_validate(held) for held in on_the_trail.scalar_one()] == [concern, open_embryo]

            await _event("classify", PGT)
            patient, eqa = {"purpose": {"key": "patient"}}, {"purpose": {"key": "eqa"}}
            await _event("family_case_set", None, before={**patient, "status": None}, after={**patient, "status": {"key": "closed"}})
            assert (await _of_family()).changed_at is None
            assert (await _of_family(PGT)).changed_at is not None
            await _event("classify", WES)
            classified = (await _of_family()).changed_at
            assert classified is not None and classified > first.submitted_at
            await _event("phenotype", None)
            described = (await _of_family()).changed_at
            assert described > classified
            # A gene panel a search of no one analysis applied is in each analysis's record.
            await _event("panel_applied", "")
            applied = (await _of_family()).changed_at
            assert applied > described and (await _of_family(PGT)).changed_at == applied
            # The signed record states the family's purpose: another one is a change.
            await _event("family_case_set", None, before=patient, after=eqa)
            assert (await _of_family()).changed_at > applied

            await _send_back("Confirm the variant first.")
            returned = await _of_family()
            assert (returned.returned_by, returned.return_reason) == (admin.username, "Confirm the variant first.")
            assert returned.returned_at is not None and returned.returned_at > returned.submitted_at
            assert shown in await _queued(admin)
            with pytest.raises(HTTPException) as refused:
                await _send_back("Again.")
            assert refused.value.status_code == 409
            await session.rollback()

            concerns.clear()
            await _submit("SHOWN", WES)
            again = await _of_family()
            assert (again.returned_by, again.returned_at, again.return_reason, again.concerns, again.changed_at) == (
                None, None, None, [], None,
            )
            assert again.submitted_at > first.submitted_at

            await close_submission(session, families["SHOWN"], WES)
            await session.commit()
            assert await _queued(admin) == [hidden, other]

            actions = await session.execute(
                text(
                    "SELECT action FROM clinical_audit_events WHERE family_id = CAST(:f AS uuid) "
                    "AND action LIKE 'signout%' ORDER BY created_at"
                ),
                {"f": families["SHOWN"]},
            )
            assert actions.scalars().all() == [
                "signout_submitted", "signout_submitted", "signout_returned", "signout_submitted",
            ]
            # Neither family names a reviewer, and the account that sent the analysis back submitted it.
            assert told == []

            await session.execute(text("DELETE FROM users WHERE id = CAST(:u AS uuid)"), {"u": admin.id})
            assert (await _of_family(PGT)).submitted_by == admin.username
            for table, identifiers in (
                ("families", families), ("projects", projects), ("assemblies", {"a": assembly}), ("species", {"s": species}),
            ):
                for identifier in identifiers.values():
                    await session.execute(text(f"DELETE FROM {table} WHERE id = CAST(:i AS uuid)"), {"i": identifier})
            await session.commit()
            assert await family_submissions(session, families["SHOWN"]) == []

    run_closing_stores(_run, init_schema=True)
