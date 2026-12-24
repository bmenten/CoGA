"""Handing an analysis over for sign-out, and sending it back (REQ-TRACE-023).

These pin, on fakes, what ``services/signout_submissions.py`` decides and tells
(``integration/test_signout_submissions_integration.py`` runs its statements on real Postgres):

* the preview names each gate the sign-out would have its signer acknowledge, with the Sample QC's
  checks, and acknowledges nothing: it carries no fingerprint; what no acknowledgement lets
  through (an assembly out of scope, incomplete PGT indications) refuses it as it does the sign-out;
* a submission is timed before its report is read, is recorded on the clinical audit trail, and is
  told to the family's reviewer, unless they submitted it;
* sending back needs the right to sign out, a reason, and an analysis that waits; it is told to who
  submitted it;
* the mail names the family and who did it, never the reason, and its subject no family;
* the queue holds the families of the caller's projects, every family for a superuser.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from fastapi import HTTPException

from backend.app.core.config import Settings
from backend.app.schemas import SignoutConcernOut
from backend.app.schemas.signed_record import ReportSnapshotBody
from backend.app.services import outgoing_mail, report_signout_service, signout_submission_mail
from backend.app.services import signout_submissions as submissions
from backend.app.services.signout_submission_mail import SignoutNotice, notify_signout_handover
from backend.tests._query_results import FragmentSession
from backend.tests._signed_record_fixture import (
    SNAPSHOT_BODY,
    built,
    json_of,
    quiet_body,
    sample_qc,
    sex_check,
    unreviewed_finding,
)
from backend.tests._smtp_fakes import FakeSmtp

FAMILY_UUID = "00000000-0000-4000-8000-0000000000f1"
ANALYST_ID = "00000000-0000-4000-8000-0000000000a1"
REVIEWER_ID = "00000000-0000-4000-8000-0000000000b1"
PROJECT_ID = "00000000-0000-4000-8000-0000000000c1"
REVIEWER = {
    "id": REVIEWER_ID, "email": "super.visor@example.org", "username": "supervisor", "first_name": "Super", "last_name": "Visor",
}
ANALYST = {"id": ANALYST_ID, "email": "ana.lyst@example.org", "username": "analyst", "first_name": "", "last_name": ""}


def _user(user_id: str = ANALYST_ID, role: str = "analyst") -> Any:
    return SimpleNamespace(
        id=user_id, username=role, email=f"{role}@example.org", role=role, metadata_project_ids=[PROJECT_ID]
    )


def _body(**overrides: Any) -> ReportSnapshotBody:
    return built(ReportSnapshotBody, quiet_body(family_id="FAM1", **overrides))


class _Session(FragmentSession):
    commits = 0

    async def commit(self) -> None:
        self.commits += 1


class _World:
    """The service's collaborators, stood in for, and what it asked of them."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, body: ReportSnapshotBody, waiting: Any = None) -> None:
        self.session = _Session({"JOIN users u": [REVIEWER], "WHERE u.id = CAST": [ANALYST]})
        self.written: dict[str, Any] = {}
        self.audited: dict[str, Any] = {}
        self.read_at: datetime | None = None
        self.told: list[SignoutNotice] = []

        async def _context(session: Any, **_kwargs: Any) -> Any:
            return SimpleNamespace(family_uuid=FAMILY_UUID, family_id="FAM1")

        async def _read(session: Any, context: Any, **_kwargs: Any) -> ReportSnapshotBody:
            self.read_at = datetime.now(timezone.utc)
            return body

        async def _write(session: Any, family_uuid: str, analysis: str | None, **values: Any) -> None:
            self.written = {"analysis": analysis, **values}

        async def _return(session: Any, family_uuid: str, analysis: str | None, **values: Any) -> Any:
            self.written = {"analysis": analysis, **values}
            return waiting

        async def _audit(session: Any, **event: Any) -> None:
            assert session.commits == 0
            self.audited = event

        monkeypatch.setattr(submissions, "build_family_metadata_context", _context)
        monkeypatch.setattr(submissions, "read_signable_report", _read)
        monkeypatch.setattr(submissions, "write_submission", _write)
        monkeypatch.setattr(submissions, "write_return", _return)
        monkeypatch.setattr(submissions, "record_clinical_event", _audit)

    def submit(self, user: Any) -> None:
        asyncio.run(
            submissions.submit_for_signout(
                self.session, family_id="FAM1", user=user, project_id=None, analysis_type=None, notify=self.told.append  # type: ignore[arg-type]
            )
        )

    def send_back(self, user: Any, reason: str = " Confirm the variant first. ") -> None:
        asyncio.run(
            submissions.return_submission(
                self.session, family_id="FAM1", user=user, project_id=None, analysis_type="pgt", reason=reason, notify=self.told.append  # type: ignore[arg-type]
            )
        )


def _unchecked() -> dict[str, Any]:
    return {
        "sample_qc": sample_qc(
            overall_status="fail",
            sex_checks=[sex_check("PROBAND", status="fail", inferred_sex="male", message="Recorded female, genotypes male")],
        )
    }


def test_a_report_without_concerns_previews_none(monkeypatch: pytest.MonkeyPatch) -> None:
    world = _World(monkeypatch, _body(analysis_type="pgt"))
    preview = asyncio.run(
        submissions.preview_signout(world.session, family_id="FAM1", user=_user(), project_id=None, analysis_type="pgt")  # type: ignore[arg-type]
    )
    assert preview.model_dump() == {"analysis_type": "pgt", "concerns": []}
    assert world.session.commits == 0


def test_the_concerns_are_those_the_sign_out_would_refuse_for() -> None:
    body = _body(**_unchecked(), package_source_changes=[])
    [concern] = submissions.signout_concerns(body)
    assert concern.gate == "sample_qc"
    # The sentence of the sign-out's own refusal, and the check it does not name.
    refused = [gate for gate in submissions.build_signout_gate_context(body).gate_inputs if gate.gated]
    assert concern.message == refused[0].refusal_detail["message"]
    assert len(concern.details) == 1 and "PROBAND" in concern.details[0]
    assert concern.findings == []


def test_the_findings_whose_review_is_not_finished_are_named() -> None:
    finding = unreviewed_finding(
        kind="small_variant",
        key="13-32340300-G-T",
        reasons=["clinvar_pathogenic"],
        known_pathogenic=SNAPSHOT_BODY["known_pathogenic"]["variants"][:1],
        conclusion=None,
    )
    [concern] = submissions.signout_concerns(_body(unreviewed_findings=[finding]))
    assert (concern.gate, concern.details, json_of(concern.findings)) == ("unreviewed_findings", [], [finding])


@pytest.mark.parametrize("asked", ["preview", "submit"])
def test_what_no_acknowledgement_lets_through_refuses_the_hand_over(monkeypatch: pytest.MonkeyPatch, asked: str) -> None:
    async def _off_scope(session: Any, **_kwargs: Any) -> Any:
        return SimpleNamespace(family_uuid=FAMILY_UUID, family_id="FAM1", assembly_name="GRCh37")

    world = _World(monkeypatch, _body())
    monkeypatch.setattr(submissions, "build_family_metadata_context", _off_scope)
    monkeypatch.setattr(submissions, "read_signable_report", report_signout_service.read_signable_report)
    with pytest.raises(HTTPException) as refused:
        if asked == "submit":
            world.submit(_user())
        else:
            asyncio.run(
                submissions.preview_signout(world.session, family_id="FAM1", user=_user(), project_id=None, analysis_type=None)  # type: ignore[arg-type]
            )
    assert refused.value.status_code == 409
    assert refused.value.detail["gate"] == "assembly_scope"  # type: ignore[index]
    assert (world.written, world.audited, world.session.commits, world.told) == ({}, {}, 0, [])


def test_pgt_calls_that_could_not_be_made_refuse_the_submission(monkeypatch: pytest.MonkeyPatch) -> None:
    world = _World(monkeypatch, _body(analysis_type="pgt", pgt_analysis={"unavailable": "it could not be built"}))
    with pytest.raises(HTTPException) as refused:
        world.submit(_user())
    assert refused.value.status_code == 409
    assert (world.written, world.audited, world.told) == ({}, {}, [])


def test_a_submission_holds_its_concerns_and_tells_the_reviewer(monkeypatch: pytest.MonkeyPatch) -> None:
    world = _World(monkeypatch, _body(analysis_type="pgt", **_unchecked()))
    world.submit(_user())
    written = world.written
    assert (written["analysis"], written["actor"], written["actor_id"]) == ("pgt", "analyst", ANALYST_ID)
    assert [concern.gate for concern in written["concerns"]] == ["sample_qc"]
    # Whatever changes while the report is read counts as changed since the submission.
    assert world.read_at is not None and written["at"] <= world.read_at
    assert world.audited["action"] == "signout_submitted"
    assert world.audited["summary"].endswith("submitted for sign-out, to acknowledge: sample_qc")
    assert world.audited["after"]["analysis_type"] == "pgt"
    assert world.audited["after"]["concerns"][0]["gate"] == "sample_qc"
    assert world.session.commits == 1
    [notice] = world.told
    assert (notice.returned, notice.email, notice.name, notice.actor) == (False, REVIEWER["email"], "Super Visor", "analyst")


def test_a_submission_keeps_a_possible_uniparental_disomy_off_the_trail(monkeypatch: pytest.MonkeyPatch) -> None:
    """A sensitive finding: the reviewer's queue holds it whole, the trail its kind alone (TF-14)."""
    repeat = unreviewed_finding(conclusion=None)
    upd = unreviewed_finding(
        kind="uniparental_disomy", key="15:1-101991189", gene=None, reasons=["to_confirm"], conclusion=None
    )
    world = _World(monkeypatch, _body(unreviewed_findings=[repeat, upd]))
    world.submit(_user())
    [concern] = world.written["concerns"]
    assert json_of(concern.findings) == [repeat, upd]
    [audited] = world.audited["after"]["concerns"]
    assert audited["findings"] == [repeat, {"kind": "uniparental_disomy", "reasons": ["to_confirm"]}]
    assert "101991189" not in str(world.audited)


def test_a_submission_of_a_family_without_analyses_names_none(monkeypatch: pytest.MonkeyPatch) -> None:
    world = _World(monkeypatch, _body())
    world.submit(_user())
    assert world.written["analysis"] is None
    assert world.audited["summary"] == "Report submitted for sign-out, to acknowledge: nothing"


@pytest.mark.parametrize("reviewers", [[], [{**REVIEWER, "id": ANALYST_ID}]], ids=["none named", "the submitter"])
def test_nobody_is_told_without_another_reviewer(monkeypatch: pytest.MonkeyPatch, reviewers: list[dict[str, Any]]) -> None:
    world = _World(monkeypatch, _body())
    world.session.answers = {"JOIN users u": reviewers}
    world.submit(_user())
    assert world.session.commits == 1 and world.told == []


def test_a_supervisor_sends_a_waiting_analysis_back(monkeypatch: pytest.MonkeyPatch) -> None:
    world = _World(monkeypatch, _body(), waiting=SimpleNamespace(submitted_by_id=ANALYST_ID))
    world.send_back(_user(REVIEWER_ID, "supervisor"))
    assert (world.written["analysis"], world.written["reason"]) == ("pgt", "Confirm the variant first.")
    assert world.audited["action"] == "signout_returned"
    assert world.audited["after"] == {"analysis_type": "pgt", "reason": "Confirm the variant first."}
    [notice] = world.told
    # An account without a name is addressed by its username.
    assert (notice.returned, notice.email, notice.name, notice.actor) == (True, ANALYST["email"], "analyst", "supervisor")


@pytest.mark.parametrize(
    ("user", "reason", "waiting", "status"),
    [
        (_user(), "Not ready.", SimpleNamespace(submitted_by_id=ANALYST_ID), 403),
        (_user(REVIEWER_ID, "supervisor"), "   ", SimpleNamespace(submitted_by_id=ANALYST_ID), 422),
        (_user(REVIEWER_ID, "supervisor"), "Not ready.", None, 409),
    ],
    ids=["an analyst", "no reason", "nothing waits"],
)
def test_a_return_is_refused(monkeypatch: pytest.MonkeyPatch, user: Any, reason: str, waiting: Any, status: int) -> None:
    world = _World(monkeypatch, _body(), waiting=waiting)
    with pytest.raises(HTTPException) as refused:
        world.send_back(user, reason)
    assert refused.value.status_code == status
    assert (world.audited, world.session.commits, world.told) == ({}, 0, [])


@pytest.mark.parametrize(("role", "projects"), [("analyst", [UUID(PROJECT_ID)]), ("superuser", None)])
def test_the_queue_reads_the_callers_projects(monkeypatch: pytest.MonkeyPatch, role: str, projects: Any) -> None:
    asked: list[Any] = []

    async def _visible(session: Any, project_ids: Any) -> list[Any]:
        asked.append(project_ids)
        return []

    monkeypatch.setattr(submissions, "visible_submissions", _visible)
    assert asyncio.run(submissions.signout_queue(_Session(), _user(role=role))).items == []  # type: ignore[arg-type]
    assert asked == [projects]


def _notice(**changes: Any) -> SignoutNotice:
    values: dict[str, Any] = {
        "returned": False, "family_id": "FAM_1/2", "analysis": "pgt", "actor": "analyst",
        "at": datetime(2026, 12, 22, 9, 30, tzinfo=timezone.utc), "email": "super.visor@example.org", "name": "Super Visor",
    }
    return SignoutNotice(**{**values, **changes})


@pytest.mark.parametrize(
    ("notice", "subject", "says"),
    [
        (_notice(), "CoGA: an analysis waits for your sign-out", "Submitted by: analyst\nSubmitted on: 2026-12-22 09:30 UTC\n"),
        (_notice(returned=True, analysis=None), "CoGA: an analysis was sent back to you", "Sent back by: analyst\nSent back on: 2026-12-22 09:30 UTC\n"),
    ],
    ids=["submitted", "sent back"],
)
def test_the_mail_names_the_family_in_its_body_only(
    monkeypatch: pytest.MonkeyPatch, notice: SignoutNotice, subject: str, says: str
) -> None:
    FakeSmtp.sent, FakeSmtp.calls = [], []
    env: dict[str, Any] = {
        "SMTP_HOST": "smtprelay.example.org", "SMTP_FROM": "coga@example.org",
        "CAS_SERVER_URL": "https://login.example.org", "CAS_SERVICE_URL": "https://coga.example.org/login",
    }
    monkeypatch.setattr(outgoing_mail, "settings", Settings(_env_file=None, APP_ENV="test", **env))
    monkeypatch.setattr(outgoing_mail.smtplib, "SMTP", FakeSmtp)
    assert notify_signout_handover(notice) is True
    [message] = FakeSmtp.sent
    assert (message["To"], message["Subject"]) == ("super.visor@example.org", subject)
    text = message.get_content()
    assert text.startswith("Dear Super Visor,\n") and "Family: FAM_1/2\n" in text and says in text
    assert ("Analysis: " in text) is (notice.analysis is not None)
    assert "https://coga.example.org/families/FAM_1%2F2/report\n" in text


def test_the_mail_says_where_the_report_is_without_an_address(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(signout_submission_mail, "app_url", lambda path: None)
    text = signout_submission_mail.signout_notice_message(_notice(), "super.visor@example.org").get_content()
    assert "Open it in CoGA: Families, then FAM_1/2, then Report.\n" in text


def test_a_concern_of_an_unknown_gate_is_refused() -> None:
    with pytest.raises(ValueError):
        SignoutConcernOut(gate="other", message="x", details=[], findings=[])  # type: ignore[arg-type]
