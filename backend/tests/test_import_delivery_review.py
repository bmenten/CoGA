"""A person's decision on a delivery of a watched import folder: the rules, without a database.

A delivery is approved when it is ready, or when it needs attention only because its family
exists and the approver chooses update or overwrite; a new family is imported with cancel; its
warnings must be acknowledged; its folder must be as it was checked; the approval names the
revision of the package it saw, and one corrected since is refused. The import job is queued as
the approver, with the delivery's manifest, project and record (its corrections included), and in the same transaction the
delivery is queued (a dry run leaves it as it was) and the decision recorded. An open delivery is
refused with a reason in plain text. Overwrite stays an administrator's. A delivery whose import
failed is offered again: checked again in place when its folder is as it was checked, superseded
when it changed, left for the next round when it cannot be read. The paths through the real stores
are in e2e/test_e2e_import_delivery_approval.py.

All samples and values here are synthetic.
"""

from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException
import pytest

from backend.app.services import import_delivery_review as review
from backend.tests._family_import_fakes import signed_in_client

_ID = "00000000-0000-4000-8000-000000000001"
_FINGERPRINT = "a" * 64


def _delivery(**fields: Any) -> dict[str, Any]:
    row = {
        "id": _ID,
        "folder_path": "/data/share/FAM1",
        "folder_name": "FAM1",
        "state": "ready",
        "package_fingerprint": _FINGERPRINT,
        "marker_sha256": "b" * 64,
        "run_id": "run-1",
        "family_id": "FAM1",
        "project_id": "00000000-0000-4000-8000-0000000000bb",
        "issues": [],
        "warnings": [],
        "manifest_text": None,
        "package": None,
        "origin": "watched",
    }
    row.update(fields)
    return row


class _Session:
    """Answers the locked read with ``row`` and keeps every statement after it."""

    def __init__(self, row: dict[str, Any] | None) -> None:
        self.row = row
        self.statements: list[tuple[str, dict[str, Any]]] = []
        self.commits = 0

    async def execute(self, statement: Any, params: Any = None) -> Any:
        self.statements.append((str(statement), dict(params or {})))
        row = self.row
        # The changed deliveries a refusal ends (package_changed_after_import.resolve_refused): none.
        return SimpleNamespace(mappings=lambda: SimpleNamespace(first=lambda: row), all=lambda: [])

    async def commit(self) -> None:
        self.commits += 1


_USER = SimpleNamespace(id="00000000-0000-4000-8000-0000000000aa", username="superuser", email="superuser@example.org")


@pytest.fixture
def queued(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """The jobs queued, the events recorded and the folder as it was checked."""
    calls: list[dict[str, Any]] = []

    async def queue(session: Any, **kwargs: Any) -> Any:
        calls.append({"queue": kwargs})
        return SimpleNamespace(id="00000000-0000-4000-8000-0000000000cc")

    async def record(session: Any, **kwargs: Any) -> None:
        calls.append({"event": kwargs})

    async def fingerprint(_folder: str) -> str:
        return _FINGERPRINT

    async def delivery(_session: Any, delivery_id: str) -> Any:
        return SimpleNamespace(id=delivery_id)

    monkeypatch.setattr(review, "queue_family_import_job", queue)
    monkeypatch.setattr(review, "record_clinical_event", record)
    monkeypatch.setattr(review, "_folder_fingerprint", fingerprint)
    async def no_revision(_session: Any, _delivery_id: str) -> tuple[int, None]:
        return 0, None

    monkeypatch.setattr(review, "get_import_delivery", delivery)
    monkeypatch.setattr(review, "latest_revision", no_revision)
    return calls


async def _approve(session: _Session, **kwargs: Any) -> Any:
    options = {"revision": 0, "dry_run": False, "conflict_mode": "cancel", "acknowledge_warnings": False, **kwargs}
    return await review.approve_delivery(session, delivery_id=_ID, user=_USER, **options)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_a_ready_delivery_is_queued_as_the_approver_in_one_transaction(queued: list[dict[str, Any]]) -> None:
    session = _Session(_delivery(manifest_text="schema_version: 1\n"))

    _delivery_out, job = await _approve(session)

    [queue, event] = queued
    assert queue["queue"] == {
        "folder_path": "/data/share/FAM1",
        "project_id": "00000000-0000-4000-8000-0000000000bb",
        "dry_run": False,
        "requested_family_id": None,
        "conflict_mode": "cancel",
        "requested_by": _USER,
        "manifest_text": "schema_version: 1\n",
        "delivery": {
            "id": _ID,
            "run_id": "run-1",
            "marker_sha256": "b" * 64,
            "package_fingerprint": _FINGERPRINT,
            "revision": 0,
            "package_sha256": None,
            "corrections": [],
            "origin": "watched",
        },
        "commit": False,
    }
    assert "FOR UPDATE" in session.statements[0][0]
    update_sql, update = session.statements[1]
    assert "UPDATE import_deliveries" in update_sql and update == {"job": str(job.id), "dry_run": False, "id": _ID}
    assert (event["event"]["action"], event["event"]["actor"], event["event"]["actor_id"]) == (
        "import_delivery_queued",
        "superuser",
        _USER.id,
    )
    assert event["event"]["after"]["state"] == "queued"
    assert session.commits == 1


@pytest.mark.asyncio
async def test_a_dry_run_is_recorded_and_leaves_the_delivery_as_it_was(queued: list[dict[str, Any]]) -> None:
    session = _Session(_delivery())

    await _approve(session, dry_run=True)

    assert queued[0]["queue"]["dry_run"] is True
    assert session.statements[1][1]["dry_run"] is True
    assert (queued[1]["event"]["action"], queued[1]["event"]["after"]["state"]) == ("import_delivery_dry_run", "ready")


@pytest.mark.asyncio
async def test_a_delivery_of_an_existing_family_is_queued_into_it_with_the_choice(queued: list[dict[str, Any]]) -> None:
    issues = [{"code": "existing_family", "message": "x"}, {"code": "existing_samples", "message": "y"}]
    session = _Session(_delivery(state="needs_attention", issues=issues))

    await _approve(session, conflict_mode="update")

    assert (queued[0]["queue"]["requested_family_id"], queued[0]["queue"]["conflict_mode"]) == ("FAM1", "update")


@pytest.mark.asyncio
@pytest.mark.parametrize(("under_a_change", "conflict_mode", "refused"), [
    (True, "update", (400, review.REAPPROVAL_NEEDS_AN_OVERWRITE)),
    (False, "overwrite", (409, review.NOT_REAPPROVABLE)),
    (True, "overwrite", None),
])
async def test_an_update_imported_delivery_is_approved_again_only_to_overwrite_a_change(
    queued: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch, under_a_change: bool, conflict_mode: str, refused: Any
) -> None:
    # The owner's decision of 2026-11-11: a delivery imported with update, whose family's package
    # folder still warns of a change since its reference import, is approved again with overwrite.
    async def eligible(_session: Any, delivery_id: str) -> bool:
        assert delivery_id == _ID
        return under_a_change

    monkeypatch.setattr(review, "_imported_with_update_under_a_change", eligible)
    session = _Session(_delivery(state="imported", issues=[{"code": "existing_family", "message": "x"}]))

    if refused is not None:
        with pytest.raises(HTTPException) as exc:
            await _approve(session, conflict_mode=conflict_mode)
        assert (exc.value.status_code, exc.value.detail) == refused
        assert queued == []
        return
    await _approve(session, conflict_mode=conflict_mode)
    queue, event = queued
    assert (queue["queue"]["requested_family_id"], queue["queue"]["conflict_mode"]) == ("FAM1", "overwrite")
    assert queue["queue"]["delivery"]["reapproval"] is True
    assert event["event"]["after"]["reapproval"] is True


@pytest.mark.asyncio
async def test_a_reapproved_deliverys_failed_overwrite_leaves_it_imported(monkeypatch: pytest.MonkeyPatch) -> None:
    class _JobsSession:
        def __init__(self) -> None:
            self.updates: list[dict[str, Any]] = []
            self.events: list[dict[str, Any]] = []

        async def execute(self, statement: Any, params: Any = None) -> Any:
            sql = str(statement)
            if "FROM import_deliveries d" in sql and "JOIN family_import_jobs" in sql:
                rows = [
                    {"id": _ID, "folder_name": "FAM1", "package_fingerprint": _FINGERPRINT, "job_id": "job-1",
                     "status": "failed", "reapproval": True},
                    {"id": "id-2", "folder_name": "FAM2", "package_fingerprint": _FINGERPRINT, "job_id": "job-2",
                     "status": "failed", "reapproval": False},
                ]
                return SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: rows))
            if "UPDATE import_deliveries" in sql:
                self.updates.append(dict(params))
            return SimpleNamespace()

        async def commit(self) -> None:
            return None

        async def __aenter__(self) -> "_JobsSession":
            return self

        async def __aexit__(self, *_exc: Any) -> None:
            return None

    session = _JobsSession()
    recorded: list[dict[str, Any]] = []

    async def record(_session: Any, **kwargs: Any) -> None:
        recorded.append(kwargs)

    monkeypatch.setattr(review, "record_clinical_event", record)

    assert await review.sync_delivery_jobs(lambda: session) == 2  # type: ignore[arg-type]

    assert [(update["id"], update["state"]) for update in session.updates] == [(_ID, "imported"), ("id-2", "failed")]
    assert [event["action"] for event in recorded] == ["import_delivery_overwrite_failed", "import_delivery_failed"]


@pytest.mark.asyncio
async def test_a_delivery_whose_members_differ_from_its_family_is_queued_only_to_overwrite(
    queued: list[dict[str, Any]],
) -> None:
    # An update changes no member the family holds; an overwrite makes the package's members the
    # family's pedigree.
    issues = [{"code": "existing_family", "message": "x"}, {"code": "package_members_differ_from_family", "message": "y"}]

    with pytest.raises(HTTPException) as refused:
        await _approve(_Session(_delivery(state="needs_attention", issues=issues)), conflict_mode="update")
    assert (refused.value.status_code, refused.value.detail) == (400, review.MEMBERS_DIFFER_NEED_AN_OVERWRITE)
    assert queued == []

    await _approve(_Session(_delivery(state="needs_attention", issues=issues)), conflict_mode="overwrite")
    assert (queued[0]["queue"]["requested_family_id"], queued[0]["queue"]["conflict_mode"]) == ("FAM1", "overwrite")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("row", "options", "status"),
    [
        ({"state": "queued"}, {}, 409),
        ({"state": "refused"}, {}, 409),
        ({"state": "needs_attention", "issues": [{"code": "file_checksum_differs"}]}, {}, 409),
        ({"state": "needs_attention", "issues": [{"code": "existing_samples"}]}, {"conflict_mode": "update"}, 409),
        ({"state": "needs_attention", "issues": [{"code": "existing_family"}]}, {}, 400),
        # The members differ, and the family does not exist: nothing a choice resolves.
        ({"state": "needs_attention", "issues": [{"code": "package_members_differ_from_family"}]}, {"conflict_mode": "overwrite"}, 409),
        # A member's known value stated otherwise, in a family that holds another analysis: no
        # choice imports it, an overwrite neither.
        (
            {"state": "needs_attention", "issues": [{"code": "existing_family"}, {"code": "package_member_values_conflict"}]},
            {"conflict_mode": "overwrite"},
            409,
        ),
        ({}, {"conflict_mode": "update"}, 400),
        ({"warnings": [{"code": "optional_dataset_missing"}]}, {}, 400),
        # Acknowledged, but not named by the SHA-256 the list gave: which warnings were checked?
        ({"warnings": [{"code": "optional_dataset_missing"}]}, {"acknowledge_warnings": True}, 400),
        # Named by the SHA-256 of warnings a check again has changed since.
        (
            {"warnings": [{"code": "optional_dataset_missing", "message": "Now another."}]},
            {
                "acknowledge_warnings": True,
                "warnings_sha256": review.warnings_digest([{"code": "optional_dataset_missing", "message": "Before."}]),
            },
            409,
        ),
        ({"project_id": None}, {}, 409),
    ],
)
async def test_a_delivery_that_cannot_be_approved_so_is_refused_and_nothing_queued(
    queued: list[dict[str, Any]], row: dict[str, Any], options: dict[str, Any], status: int
) -> None:
    with pytest.raises(HTTPException) as refused:
        await _approve(_Session(_delivery(**row)), **options)

    assert refused.value.status_code == status
    assert queued == []


@pytest.mark.asyncio
async def test_a_delivery_whose_folder_changed_is_not_approved(queued: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch) -> None:
    async def changed(_folder: str) -> str:
        return "c" * 64

    monkeypatch.setattr(review, "_folder_fingerprint", changed)

    with pytest.raises(HTTPException) as refused:
        await _approve(_Session(_delivery()))

    assert (refused.value.status_code, refused.value.detail) == (409, review.DELIVERY_CHANGED)
    # A folder added by hand, which no watcher looks at before its import, is added again.
    with pytest.raises(HTTPException) as refused:
        await _approve(_Session(_delivery(origin="manual")))
    assert (refused.value.status_code, refused.value.detail) == (409, review.DELIVERY_CHANGED_BY_HAND)
    assert queued == []


@pytest.mark.asyncio
async def test_a_delivery_corrected_since_the_approver_looked_is_not_approved(
    queued: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def revised(_session: Any, _delivery_id: str) -> tuple[int, dict[str, Any]]:
        return 2, {"schema": "coga-package/1"}

    monkeypatch.setattr(review, "latest_revision", revised)

    with pytest.raises(HTTPException) as refused:
        await _approve(_Session(_delivery()), revision=1)

    assert refused.value.status_code == 409 and refused.value.detail == review.DELIVERY_REVISED_SINCE
    assert queued == []


@pytest.mark.asyncio
async def test_a_corrected_delivery_is_queued_with_its_package_and_corrections(
    queued: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    package = {"schema": "coga-package/1", "members": [{"sample_id": "PROBAND", "sex": "male"}]}
    when = __import__("datetime").datetime(2026, 11, 10, 12, 0, tzinfo=__import__("datetime").timezone.utc)
    correction = {
        "revision": 1,
        "changes": [{"path": ["members", "PROBAND", "clinical_status"], "kind": "laboratory", "before": None, "after": "affected"}],
        "reason": "Clinical status from the request form.",
        "created_by_name": "superuser",
        "created_at": when,
    }

    class _Corrected(_Session):
        async def execute(self, statement: Any, params: Any = None) -> Any:
            if "FROM import_delivery_revisions" in str(statement):
                return SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: [correction]))
            return await super().execute(statement, params)

    async def revised(_session: Any, _delivery_id: str) -> tuple[int, dict[str, Any]]:
        return 1, package

    monkeypatch.setattr(review, "latest_revision", revised)

    await _approve(_Corrected(_delivery()), revision=1)

    delivery = queued[0]["queue"]["delivery"]
    assert (delivery["revision"], delivery["package_sha256"]) == (1, review.package_document_sha256(package))
    assert delivery["corrections"] == [
        {
            "revision": 1,
            "changes": correction["changes"],
            "reason": "Clinical status from the request form.",
            "by": "superuser",
            "at": "2026-11-10T12:00:00+00:00",
        }
    ]
    assert queued[1]["event"]["after"]["revision"] == 1


@pytest.mark.asyncio
async def test_a_delivery_that_is_not_there_answers_404(queued: list[dict[str, Any]]) -> None:
    with pytest.raises(HTTPException) as refused:
        await _approve(_Session(None))
    assert refused.value.status_code == 404

    with pytest.raises(HTTPException) as not_an_id:
        await review.approve_delivery(
            _Session(None),  # type: ignore[arg-type]
            delivery_id="nope",
            user=_USER,  # type: ignore[arg-type]
            revision=0,
            dry_run=False,
            conflict_mode="cancel",
            acknowledge_warnings=False,
        )
    assert not_an_id.value.status_code == 404


@pytest.mark.asyncio
async def test_an_open_delivery_is_refused_with_its_reason(queued: list[dict[str, Any]]) -> None:
    session = _Session(_delivery(state="incomplete"))

    await review.refuse_delivery(session, delivery_id=_ID, user=_USER, reason="Rerun requested.")  # type: ignore[arg-type]

    assert "SET state = 'refused', refusal = CAST(:refusal AS jsonb)" in session.statements[1][0]
    # The delivery keeps the refusal, which the record of a sign-out over the folder state freezes.
    refusal = json.loads(session.statements[1][1]["refusal"])
    assert (refusal["reason"], refusal["refused_by"]) == ("Rerun requested.", review.audit_actor(_USER))  # type: ignore[arg-type]
    assert datetime.fromisoformat(refusal["refused_at"]).tzinfo is not None
    [event] = queued
    assert (event["event"]["action"], event["event"]["after"]["reason"]) == ("import_delivery_refused", "Rerun requested.")
    assert session.commits == 1


@pytest.mark.asyncio
async def test_a_decided_delivery_is_not_refused(queued: list[dict[str, Any]]) -> None:
    with pytest.raises(HTTPException) as refused:
        await review.refuse_delivery(_Session(_delivery(state="imported")), delivery_id=_ID, user=_USER, reason="x")  # type: ignore[arg-type]

    assert refused.value.status_code == 409
    assert queued == []


@pytest.mark.asyncio
async def test_a_folder_that_cannot_be_fingerprinted_has_none(tmp_path) -> None:
    assert await review._folder_fingerprint(str(tmp_path / "missing")) is None


def test_overwrite_stays_an_administrators_and_a_refusal_needs_a_reason_in_plain_text() -> None:
    with signed_in_client("superuser") as client:
        overwrite = client.post(
            f"/api/family-imports/deliveries/{_ID}/approve", json={"revision": 0, "conflict_mode": "overwrite"}
        )
        blank = client.post(f"/api/family-imports/deliveries/{_ID}/refuse", json={"reason": "   "})
        nul = client.post(f"/api/family-imports/deliveries/{_ID}/refuse", json={"reason": "a\u0000b"})
        empty = client.post(f"/api/family-imports/deliveries/{_ID}/refuse", json={"reason": ""})

    assert overwrite.status_code == 403
    assert (blank.status_code, nul.status_code, empty.status_code) == (400, 400, 422)


@pytest.mark.asyncio
async def test_a_failed_import_is_offered_again_superseded_when_its_folder_changed_or_left_while_unreadable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    from pathlib import Path

    root = tmp_path / "share"
    (root / "UNREADABLE").mkdir(parents=True)
    failed = [
        {
            **_delivery(id=f"id-{name}", folder_path=str(root / name), folder_name=name, state="failed"),
            "job_id": f"job-{name}",
            "watch_root": str(root),
        }
        for name in ("SAME", "CHANGED", "UNREADABLE", "GONE")
    ]

    class _FailedSession:
        def __init__(self) -> None:
            self.statements: list[tuple[str, dict[str, Any]]] = []

        async def execute(self, statement: Any, params: Any = None) -> Any:
            sql = str(statement)
            self.statements.append((sql, dict(params or {})))
            if "WHERE state = 'failed'" in sql and sql.lstrip().startswith("SELECT"):
                return SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: failed))
            if "missing_rounds + 1" in sql:
                # Missing for the second round: gone.
                return SimpleNamespace(first=lambda: ("gone",))
            return SimpleNamespace(first=lambda: ("id-CHANGED",))

        async def commit(self) -> None:
            return None

        async def __aenter__(self) -> "_FailedSession":
            return self

        async def __aexit__(self, *_exc: Any) -> None:
            return None

    session = _FailedSession()
    fingerprints = {"SAME": _FINGERPRINT, "CHANGED": "c" * 64, "UNREADABLE": None, "GONE": None}
    rechecked: list[tuple[str, dict[str, Any]]] = []
    stored: list[tuple[str, str, Any]] = []
    recorded: list[dict[str, Any]] = []

    async def fingerprint(folder: Path) -> str | None:
        return fingerprints[folder.name]

    async def revision(_session: Any, _delivery_id: str) -> tuple[int, None]:
        return 0, None

    async def assess_again(_factory: Any, folder: Path, seen: dict[str, Any]) -> Any:
        rechecked.append((folder.name, seen))
        return SimpleNamespace(state="needs_attention")

    async def store(
        _factory: Any, folder: Path, delivery_id: str, found: str, _assessment: Any, why: Any, *, revision: int
    ) -> str:
        assert revision == 0
        stored.append((delivery_id, found, why))
        return "needs_attention"

    async def record(_session: Any, **kwargs: Any) -> None:
        recorded.append(kwargs)

    monkeypatch.setattr(review, "_fingerprint", fingerprint)
    monkeypatch.setattr(review, "latest_revision", revision)
    monkeypatch.setattr(review, "_assess_again", assess_again)
    monkeypatch.setattr(review, "_store_check_again", store)
    monkeypatch.setattr(review, "record_clinical_event", record)

    done = await review.offer_failed_deliveries_again(lambda: session)  # type: ignore[arg-type]

    # The folder that is there but cannot be fingerprinted is left; the one that is not there while
    # its watched folder lists something counts a round, and is gone after its second.
    assert (done.offered, done.superseded, done.gone) == ({"needs_attention": 1}, 1, 1)
    missing = [params for sql, params in session.statements if "missing_rounds + 1" in sql]
    assert missing == [{"id": "id-GONE", "rounds": review.GONE_AFTER_ROUNDS}]
    # As it was checked: checked again as a whole (the failed import may have left its family),
    # in place, as a failed delivery offered again, the failed job named.
    assert [name for name, _seen in rechecked] == ["SAME"]
    assert rechecked[0][1]["effective"] is None
    ((delivery_id, found, why),) = stored
    assert (delivery_id, found) == ("id-SAME", _FINGERPRINT)
    assert (why.states, why.action, dict(why.after)) == (
        ("failed",),
        "import_delivery_offered_again",
        {"failed_job_id": "job-SAME"},
    )
    # Changed since: superseded, only while it is still failed, and recorded with its job.
    supersede = [params for sql, params in session.statements if "SET state = 'superseded'" in sql]
    assert supersede == [{"id": "id-CHANGED"}]
    event, went = recorded
    assert (went["action"], went["after"]["failed_job_id"]) == ("import_delivery_gone", "job-GONE")
    assert event["action"] == "import_delivery_superseded"
    assert event["after"]["failed_job_id"] == "job-CHANGED"
    assert event["summary"] == "Delivery CHANGED: superseded, its folder changed after its import failed"


@pytest.mark.asyncio
async def test_a_delivery_with_warnings_is_approved_as_its_approver_saw_them(queued: list[dict[str, Any]]) -> None:
    warnings = [{"code": "package_files_proposed", "message": "CoGA listed a file.", "path": None}]
    seen = review.warnings_digest(warnings)

    await _approve(_Session(_delivery(warnings=warnings)), acknowledge_warnings=True, warnings_sha256=seen)

    [_queue, event] = queued
    after = event["event"]["after"]
    assert (after["warnings_acknowledged"], after["warnings_sha256"]) == (True, seen)

