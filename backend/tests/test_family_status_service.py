"""The family status catalogue and the status a family's workflow save names
(``services/family_status_service.py``).

An administrator curates the catalogue of case statuses (``family_statuses``) on the admin
dashboard: the routes are admin-only (``test_admin_route_gating.py`` walks them). A status gets
a key of its own made from its label, a colour that is a hex colour or the default one (the
page sets it as a style, so nothing else is kept), and a place after the others unless it is
given one; a blank label is refused before anything is written, and a status that does not
exist is not found. The family page's picker lists the active statuses, the admin dashboard
every one.

A family's workflow save names a status by its key: one the catalogue does not hold is refused
(404) and nothing of the save is written; ``None`` clears it, and a save that names no field
writes nothing. Who the case may be assigned to, or recorded as reviewed by, is in
``test_case_assignee_eligibility.py``; a reader's save is refused at the family checkpoint
(``test_project_access_levels.py``).

Each change of the case (its purpose, status, assignee or reviewer) is one clinical audit event
(``family_case_set``) with the case before and after, written ahead of the save's commit and
naming what changed; a save that leaves the case as it was records nothing. A save names the
version of the case it was made from (``FamilyOut.case_version``: the purpose, the status key and
the two user ids, not a label or a name): one made from another version is refused (409) before any of
its fields is looked at, and writes, records and hands on nothing. The case it is compared with
is read once the family's row is held.

The database is a session that answers the service's statements from an in-memory table.
All IDs are synthetic.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi import HTTPException

from backend.app.schemas import FamilyMetadataUpdate, FamilyOut, FamilyStatusCreate, FamilyStatusUpdate
from backend.app.schemas.families import case_version
from backend.app.services import family_status_service, metadata_service
from backend.app.services.access_control import CurrentUser
from backend.app.services.family_assignment_mail import FamilyAssignment

ADMIN_ID = "00000000-0000-4000-8000-000000000101"
ANA_ID = "00000000-0000-4000-8000-000000000102"
BEN_ID = "00000000-0000-4000-8000-000000000103"
USERNAMES = {ADMIN_ID: "ada", ANA_ID: "ana", BEN_ID: "ben"}
PROJECT = "00000000-0000-4000-8000-00000000000a"
DEFAULT_COLOUR = "#5b6b79"
PATIENT = {"key": "patient", "label": "Patient"}


def _status(key: str, label: str, *, sort_order: int, active: bool = True) -> dict[str, Any]:
    return {
        "id": f"status-{key}",
        "key": key,
        "label": label,
        "description": None,
        "color": DEFAULT_COLOUR,
        "sort_order": sort_order,
        "is_active": active,
    }


FAMILY_ROW_LOCK = "SELECT 1 FROM families WHERE id = CAST(:family_uuid AS uuid) FOR NO KEY UPDATE"


class _Result:
    def __init__(self, rows: list[dict[str, Any]] | None = None, scalar: Any = None) -> None:
        self.rows = rows or []
        self.scalar = scalar

    def mappings(self) -> "_Result":
        return self

    def all(self) -> list[dict[str, Any]]:
        return list(self.rows)

    def first(self) -> dict[str, Any] | None:
        return self.rows[0] if self.rows else None

    def one(self) -> dict[str, Any]:
        [row] = self.rows
        return row

    def one_or_none(self) -> dict[str, Any] | None:
        return self.first()

    def scalar_one(self) -> Any:
        return self.scalar

    def scalar_one_or_none(self) -> Any:
        return self.scalar


class _Database:
    """The ``family_statuses`` table, the case of the one family (FAM1) and the users a save may
    name; records each statement, each family update, each clinical audit event with the commits
    made when it was written, and each commit."""

    def __init__(self, *statuses: dict[str, Any], **case: str | None) -> None:
        self.statuses = {status["key"]: dict(status) for status in statuses}
        self.case: dict[str, str | None] = {"purpose": "patient", "status_id": None, "assigned_to_id": None, "reviewed_by_id": None, **case}
        self.statements: list[tuple[str, dict[str, Any]]] = []
        self.family_updates: list[dict[str, Any]] = []
        self.events: list[tuple[dict[str, Any], int]] = []
        self.commits = 0
        # A colleague's save that commits while this one waits for the family's row.
        self.committed_while_waiting: dict[str, str | None] = {}

    def family_row(self) -> dict[str, Any]:
        """The family's row as ``_fetch_family_rows`` reads it, of what a case save uses."""
        self.statements.append(("family row", {}))
        status = next((row for row in self.statuses.values() if row["id"] == self.case["status_id"]), None)
        return {
            "id": "uuid-FAM1",
            "family_id": "FAM1",
            "project_ids": [PROJECT],
            "purpose": self.case["purpose"],
            "status_key": status and status["key"],
            "status_label": status and status["label"],
            **{
                f"{field}_{column}": value
                for field in ("assigned_to", "reviewed_by")
                for column, value in (
                    ("id", self.case[f"{field}_id"]),
                    ("username", USERNAMES.get(self.case[f"{field}_id"] or "")),
                )
            },
        }

    def version(self) -> str:
        """The version of the family's case as it is stored."""
        row = self.family_row()
        self.statements.pop()
        return case_version(row["purpose"], row["status_key"], row["assigned_to_id"], row["reviewed_by_id"])

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _Result:
        sql = " ".join(str(statement).split())
        params = dict(params or {})
        self.statements.append((sql, params))
        if sql.startswith("SELECT 1 FROM family_statuses WHERE key"):
            return _Result(scalar=1 if params["key"] in self.statuses else None)
        if sql.startswith("SELECT COALESCE(MAX(sort_order), 0)"):
            return _Result(scalar=max((status["sort_order"] for status in self.statuses.values()), default=0))
        if sql.startswith("INSERT INTO family_statuses"):
            row = {
                "id": f"status-{params['key']}",
                **{name: params[name] for name in ("key", "label", "description", "color", "sort_order")},
                "is_active": True,
            }
            self.statuses[params["key"]] = row
            return _Result([row])
        if sql.startswith("UPDATE family_statuses"):
            row = self.statuses.get(params["key"])
            if row is None:
                return _Result([])
            row.update({name: params[name] for name in ("label", "description", "color", "sort_order", "is_active") if name in params})
            return _Result([row])
        if sql.startswith("DELETE FROM family_statuses"):
            row = self.statuses.pop(params["key"], None)
            return _Result(scalar=row["id"] if row else None)
        if sql.startswith("SELECT id::text AS id, key, label"):
            rows = [row for row in self.statuses.values() if row["is_active"] or "WHERE is_active" not in sql]
            return _Result(sorted(rows, key=lambda row: (row["sort_order"], row["label"].lower())))
        if sql.startswith("SELECT id::text AS id FROM family_statuses WHERE key"):
            row = self.statuses.get(params["key"])
            return _Result(scalar=row["id"] if row else None)
        if sql == FAMILY_ROW_LOCK:
            self.case.update(self.committed_while_waiting)
            self.committed_while_waiting = {}
            return _Result()
        if "AS access_levels" in sql:
            # Every user of the test is an active administrator: the case may be theirs.
            return _Result(
                [
                    {"id": user_id, "username": name, "email": f"{name}@example.org", "is_active": True, "role": "admin", "access_levels": []}
                    for user_id, name in USERNAMES.items()
                    if user_id == params["user_id"]
                ]
            )
        if sql.startswith("UPDATE families SET"):
            self.family_updates.append(params)
            self.case.update({column: value for column, value in params.items() if column != "family_uuid"})
            return _Result()
        raise AssertionError(f"unexpected statement: {sql[:80]}")

    async def commit(self) -> None:
        self.commits += 1


def _admin() -> CurrentUser:
    return CurrentUser(
        id=ADMIN_ID,
        username="ada",
        email="ada@example.org",
        role="admin",
        created_at=datetime(2026, 11, 3, tzinfo=timezone.utc),
    )


def _create(database: _Database, **fields: Any) -> Any:
    return asyncio.run(
        family_status_service.create_family_status(database, payload=FamilyStatusCreate(**fields), user=_admin())  # type: ignore[arg-type]
    )


def _update(database: _Database, key: str, **fields: Any) -> Any:
    return asyncio.run(
        family_status_service.update_family_status(database, key=key, payload=FamilyStatusUpdate(**fields))  # type: ignore[arg-type]
    )


def _refusal(call: Any) -> HTTPException:
    with pytest.raises(HTTPException) as refused:
        call()
    return refused.value


# --------------------------------------------------------------------------- the catalogue


def test_a_status_gets_a_key_of_its_own_made_from_its_label() -> None:
    database = _Database(
        _status("awaiting_review", "Awaiting review", sort_order=10),
        _status("awaiting_review_2", "Awaiting review", sort_order=20),
    )

    created = _create(database, label="  Awaiting review! ", description="  ")
    unnamed = _create(database, label="?!")

    assert (created.key, created.label, created.description) == ("awaiting_review_3", "Awaiting review!", None)
    # A label with no letter or digit still gets a key.
    assert unnamed.key == "status"
    assert database.commits == 2
    [first_insert] = [params for sql, params in database.statements if sql.startswith("INSERT")][:1]
    assert first_insert["created_by"] == ADMIN_ID


def test_a_new_status_goes_after_the_others_unless_it_is_placed() -> None:
    database = _Database(_status("new", "New", sort_order=10), _status("solved", "Solved", sort_order=40))

    assert _create(database, label="Reported").sort_order == 50
    assert _create(database, label="Urgent", sort_order=5).sort_order == 5


@pytest.mark.parametrize(
    ("colour", "kept"),
    [
        ("#AABBCC", "#aabbcc"),
        (" #a1b2c3 ", "#a1b2c3"),
        ("red", DEFAULT_COLOUR),
        ("#abc", DEFAULT_COLOUR),
        ("#aabbcc; background: url(x)", DEFAULT_COLOUR),
        ("", DEFAULT_COLOUR),
        (None, DEFAULT_COLOUR),
    ],
    ids=["upper-case", "padded", "a-name", "short-form", "more-than-a-colour", "empty", "none"],
)
def test_a_status_colour_is_a_hex_colour_or_the_default(colour: str | None, kept: str) -> None:
    database = _Database(_status("new", "New", sort_order=10))

    assert _create(database, label="Reported", color=colour).color == kept
    assert _update(database, "new", color=colour).color == kept


def test_a_blank_label_is_refused_before_anything_is_written() -> None:
    database = _Database(_status("new", "New", sort_order=10))

    created = _refusal(lambda: _create(database, label="   "))
    renamed = _refusal(lambda: _update(database, "new", label="  "))

    assert (created.status_code, created.detail) == (400, "Status label is required")
    assert (renamed.status_code, renamed.detail) == (400, "Status label cannot be empty")
    assert database.statements == [] and database.commits == 0
    assert database.statuses["new"]["label"] == "New"


def test_an_update_changes_only_the_fields_it_names() -> None:
    database = _Database(_status("new", "New", sort_order=10))

    described = _update(database, "new", description="  First look  ", label=None, sort_order=None)
    assert (described.label, described.description, described.sort_order) == ("New", "First look", 10)

    retired = _update(database, "new", is_active=False, sort_order=30, label=" Intake ")
    assert (retired.label, retired.sort_order, retired.is_active, retired.description) == ("Intake", 30, False, "First look")
    assert database.commits == 2


def test_an_unknown_status_is_not_found_and_nothing_is_committed() -> None:
    database = _Database()

    updated = _refusal(lambda: _update(database, "no_such", label="Solved"))
    deleted = _refusal(lambda: asyncio.run(family_status_service.delete_family_status(database, key="no_such")))  # type: ignore[arg-type]

    assert (updated.status_code, updated.detail) == (deleted.status_code, deleted.detail) == (404, "Family status not found")
    assert database.commits == 0


def test_a_deleted_status_leaves_the_catalogue() -> None:
    database = _Database(_status("new", "New", sort_order=10), _status("solved", "Solved", sort_order=20))

    asyncio.run(family_status_service.delete_family_status(database, key="new"))  # type: ignore[arg-type]

    assert list(database.statuses) == ["solved"] and database.commits == 1


def test_the_picker_lists_the_active_statuses_and_the_admin_every_one() -> None:
    database = _Database(
        _status("solved", "Solved", sort_order=20),
        _status("retired", "retired", sort_order=10, active=False),
        _status("new", "New", sort_order=10),
    )

    picker = asyncio.run(family_status_service.list_family_statuses(database))  # type: ignore[arg-type]
    dashboard = asyncio.run(family_status_service.list_family_statuses(database, include_inactive=True))  # type: ignore[arg-type]

    assert [status.key for status in picker] == ["new", "solved"]
    assert [(status.key, status.is_active) for status in dashboard] == [("new", True), ("retired", False), ("solved", True)]


# --------------------------------------------------------------------------- a family's save


@pytest.fixture()
def family(monkeypatch: pytest.MonkeyPatch) -> None:
    async def family_rows(session: _Database, *, family_identifiers: list[str] | None = None, **_kwargs: Any) -> list[dict]:
        return [session.family_row() for family_id in family_identifiers or [] if family_id == "FAM1"]

    async def family_record(_session: Any, family_id: str, _user: Any) -> str:
        return f"record of {family_id}"

    async def record_event(session: _Database, **event: Any) -> None:
        session.events.append((event, session.commits))

    monkeypatch.setattr(metadata_service, "_fetch_family_rows", family_rows)
    monkeypatch.setattr(family_status_service, "get_family_record", family_record)
    monkeypatch.setattr(family_status_service, "record_clinical_event", record_event)


def _save(database: _Database, *, made_from: str | None = None, handed: list[FamilyAssignment] | None = None, **fields: Any) -> Any:
    """Save ``fields`` from the case as the family holds it, or from the version ``made_from``."""
    return asyncio.run(
        family_status_service.update_family_metadata_for_user(
            database,  # type: ignore[arg-type]
            family_id="FAM1",
            update=FamilyMetadataUpdate(case_version=made_from or database.version(), **fields),
            user=_admin().model_copy(update={"changes_records": True}),
            on_assignment=handed.append if handed is not None else None,
        )
    )


@pytest.mark.usefixtures("family")
def test_a_save_naming_a_status_the_catalogue_does_not_hold_is_refused_and_writes_nothing() -> None:
    database = _Database(_status("solved", "Solved", sort_order=10))

    refused = _refusal(lambda: _save(database, status_key="no_such", assigned_to=None))

    assert (refused.status_code, refused.detail) == (404, "Unknown family status: no_such")
    assert database.family_updates == [] and database.commits == 0


@pytest.mark.usefixtures("family")
def test_a_status_is_set_by_its_key_and_cleared_with_none() -> None:
    database = _Database(_status("solved", "Solved", sort_order=10))

    assert _save(database, status_key="solved") == "record of FAM1"
    _save(database, status_key=None)

    assert database.family_updates == [
        {"family_uuid": "uuid-FAM1", "status_id": "status-solved"},
        {"family_uuid": "uuid-FAM1", "status_id": None},
    ]
    assert database.commits == 2


@pytest.mark.usefixtures("family")
def test_a_purpose_is_set_and_never_cleared() -> None:
    database = _Database()

    _save(database, purpose="eqa")

    assert database.family_updates == [{"family_uuid": "uuid-FAM1", "purpose": "eqa"}]
    assert [event["summary"] for event, _commits in database.events] == ["Purpose Patient → EQA"]
    refused = _refusal(lambda: _save(database, purpose=None))
    assert (refused.status_code, refused.detail) == (422, "Every family has a purpose: it cannot be cleared.")
    assert database.commits == 1


@pytest.mark.usefixtures("family")
def test_a_save_that_names_no_field_writes_nothing() -> None:
    database = _Database()

    assert _save(database) == "record of FAM1"
    # The access check reads the family; its row is not held and nothing is written.
    assert database.statements == [("family row", {})] and database.commits == 0


# --------------------------------------------------------------------------- the audit event


@pytest.mark.usefixtures("family")
def test_a_changed_status_is_one_event_with_the_case_before_and_after_ahead_of_the_commit() -> None:
    database = _Database(
        _status("in_progress", "Analysis in progress", sort_order=10),
        _status("solved", "Solved", sort_order=20),
        status_id="status-in_progress",
        assigned_to_id=ANA_ID,
    )

    _save(database, status_key="solved")

    [(event, commits_before)] = database.events
    assert commits_before == 0 and database.commits == 1
    ana = {"id": ANA_ID, "username": "ana"}
    assert event == {
        "family_uuid": "uuid-FAM1",
        "family_identifier": "FAM1",
        "variant_id": None,
        "actor": "ada",
        "actor_id": ADMIN_ID,
        "action": "family_case_set",
        # Only what changed is named; the assignee it kept is in the case before and after.
        "summary": "Status Analysis in progress → Solved",
        "before": {
            "purpose": PATIENT,
            "status": {"key": "in_progress", "label": "Analysis in progress"},
            "assigned_to": ana,
            "reviewed_by": None,
        },
        "after": {
            "purpose": PATIENT,
            "status": {"key": "solved", "label": "Solved"},
            "assigned_to": ana,
            "reviewed_by": None,
        },
    }


@pytest.mark.usefixtures("family")
def test_a_save_that_changes_several_parts_of_the_case_is_one_event_naming_each() -> None:
    database = _Database(_status("solved", "Solved", sort_order=10), status_id="status-solved", assigned_to_id=ANA_ID)

    _save(database, status_key=None, assigned_to=BEN_ID, reviewed_by=ANA_ID)
    _save(database, assigned_to=None)

    assert [event["summary"] for event, _commits in database.events] == [
        "Status Solved → none; Assigned to ana → ben; Reviewed by nobody → ana",
        "Assigned to ben → nobody",
    ]
    assert database.events[1][0]["after"] == {
        "purpose": PATIENT,
        "status": None,
        "assigned_to": None,
        "reviewed_by": {"id": ANA_ID, "username": "ana"},
    }


@pytest.mark.usefixtures("family")
def test_a_save_that_leaves_the_case_as_it_was_records_nothing() -> None:
    database = _Database(_status("solved", "Solved", sort_order=10), status_id="status-solved", assigned_to_id=ANA_ID)

    assert _save(database, status_key="solved", assigned_to=ANA_ID.upper()) == "record of FAM1"
    _save(database)

    assert database.events == []
    assert database.family_updates == [{"family_uuid": "uuid-FAM1", "status_id": "status-solved", "assigned_to_id": ANA_ID}]


# --------------------------------------------------------------------------- the version of the case


@pytest.mark.usefixtures("family")
@pytest.mark.parametrize(
    "fields",
    [{"purpose": "eqa"}, {"status_key": "solved"}, {"status_key": "no_such"}, {"assigned_to": BEN_ID}, {"reviewed_by": "not-a-user-id"}],
    ids=["a-purpose", "a-status", "an-unknown-status", "an-assignee", "an-unreadable-user-id"],
)
def test_a_save_made_from_another_version_of_the_case_is_refused_and_changes_nothing(fields: dict[str, Any]) -> None:
    database = _Database(_status("solved", "Solved", sort_order=10))
    opened_at = database.version()
    # A colleague assigns the case after the page was read.
    _save(database, assigned_to=ANA_ID)
    database.events.clear()
    handed: list[FamilyAssignment] = []

    refused = _refusal(lambda: _save(database, made_from=opened_at, handed=handed, **fields))

    # The conflict, whatever the save names: its fields are not looked at.
    assert (refused.status_code, refused.detail) == (409, family_status_service.CASE_CHANGED)
    assert database.case == {"purpose": "patient", "status_id": None, "assigned_to_id": ANA_ID, "reviewed_by_id": None}
    assert len(database.family_updates) == 1 and database.commits == 1
    assert database.events == [] and handed == []
    # Made again from the case as it is, the same change is saved.
    if fields == {"status_key": "solved"}:
        _save(database, **fields)
        assert database.case["status_id"] == "status-solved"


@pytest.mark.usefixtures("family")
def test_the_case_a_save_is_compared_with_is_read_once_the_familys_row_is_held() -> None:
    database = _Database(_status("solved", "Solved", sort_order=10))

    _save(database, status_key="solved")

    order = [sql for sql, _params in database.statements]
    # The access check reads the family; the row is held, as an update of it holds it; the case is
    # read again and compared.
    assert order[:3] == ["family row", FAMILY_ROW_LOCK, "family row"]
    assert database.statements[1][1] == {"family_uuid": "uuid-FAM1"}
    # The case after the change is read once it is written.
    assert [sql.split(" SET")[0] for sql in order[3:]] == [
        "SELECT id::text AS id FROM family_statuses WHERE key = :key",
        "UPDATE families",
        "family row",
    ]


@pytest.mark.usefixtures("family")
def test_a_save_that_waited_for_the_familys_row_is_made_against_the_case_it_then_reads() -> None:
    database = _Database(_status("solved", "Solved", sort_order=10))
    opened_at = database.version()
    # A colleague assigns the case while this save waits for the family's row.
    database.committed_while_waiting = {"assigned_to_id": ANA_ID}

    refused = _refusal(lambda: _save(database, made_from=opened_at, status_key="solved"))

    assert (refused.status_code, refused.detail) == (409, family_status_service.CASE_CHANGED)
    assert database.family_updates == [] and database.events == [] and database.commits == 0

    # A save made from the case the colleague left records that case as the one it changed.
    database.committed_while_waiting = {"reviewed_by_id": BEN_ID}
    handed: list[FamilyAssignment] = []
    _save(database, made_from=case_version("patient", None, ANA_ID, BEN_ID), handed=handed, assigned_to=ANA_ID, status_key="solved")

    [(event, _commits)] = database.events
    assert event["before"] == {
        "purpose": {"key": "patient", "label": "Patient"},
        "status": None,
        "assigned_to": {"id": ANA_ID, "username": USERNAMES[ANA_ID]},
        "reviewed_by": {"id": BEN_ID, "username": USERNAMES[BEN_ID]},
    }
    assert event["summary"] == "Status none → Solved"
    # The assignee the case already named is not handed on again.
    assert handed == []


def test_the_version_of_a_case_is_its_purpose_its_status_key_and_the_ids_of_its_people() -> None:
    held = case_version("patient", "solved", ANA_ID, None)

    assert held == case_version("patient", "solved", ANA_ID, None) and len(held) == 64
    others = {
        case_version("control", "solved", ANA_ID, None),
        case_version("patient", "closed", ANA_ID, None),
        case_version("patient", "solved", BEN_ID, None),
        case_version("patient", "solved", ANA_ID, BEN_ID),
        case_version("patient", "solved", None, ANA_ID),
        case_version("patient", None, None, None),
    }
    assert len(others | {held}) == 7

    def record(status_label: str, first_name: str) -> FamilyOut:
        return FamilyOut(
            id="00000000-0000-4000-8000-0000000000f1",
            family_id="FAM1",
            created_at=datetime(2026, 11, 3, tzinfo=timezone.utc),
            purpose="patient",
            requests=[],
            status={"key": "solved", "label": status_label, "color": DEFAULT_COLOUR},
            assigned_to={"id": ANA_ID, "username": "ana", "email": "ana@example.org", "first_name": first_name},
        )

    # The family record carries it; another label of the status or name of the user leaves it.
    assert record("Solved", "Ana").case_version == record("Diagnosis made", "Anna").case_version == held

