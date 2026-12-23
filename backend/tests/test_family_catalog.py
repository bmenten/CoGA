"""The family catalogue's request and statement (``GET /families``, ``family_catalog``), without a
database: what the route accepts, what it hands the service, and what the service binds.

Paging, search, ordering and access on real Postgres are in
``integration/test_family_catalog_integration.py``."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from backend.app.core.postgres import get_postgres_session
from backend.app.main import app
from backend.app.routers import families as families_router
from backend.app.routers import lookups as lookups_router
from backend.app.schemas import FamilyCatalogFiltersOut, FamilyCatalogPageOut
from backend.app.services import family_catalog
from backend.app.services.access_control import CurrentUser, RecordNotVisible
from backend.app.services.family_catalog import (
    FamilyCatalogQuery,
    list_family_catalog_filters,
    list_family_catalog_page,
)

PROJECT = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"
WORKER = "33333333-3333-4333-8333-333333333333"
CHECKER = "44444444-4444-4444-8444-444444444444"


def _user(role: str, projects: list[str] | None = None) -> CurrentUser:
    return CurrentUser(
        id="user1",
        username=f"{role}@example.org",
        email=f"{role}@example.org",
        role=role,
        metadata_project_ids=projects or [],
        created_at=datetime(2026, 12, 7, tzinfo=timezone.utc),
    )


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[TestClient, list[FamilyCatalogQuery]]]:
    queries: list[FamilyCatalogQuery] = []

    async def page(session: Any, query: FamilyCatalogQuery, user: CurrentUser) -> FamilyCatalogPageOut:
        queries.append(query)
        return FamilyCatalogPageOut(total=0, sample_total=0, page=query.page, page_size=query.page_size, items=[])

    async def session() -> Any:
        yield object()

    async def user() -> CurrentUser:
        return _user("analyst", [PROJECT])

    original = dict(app.dependency_overrides)
    app.state.skip_startup_tasks = True
    app.dependency_overrides[get_postgres_session] = session
    app.dependency_overrides[families_router.get_current_user] = user
    monkeypatch.setattr(families_router, "list_family_catalog_page", page)
    try:
        with TestClient(app) as client:
            yield client, queries
    finally:
        app.dependency_overrides = original


def test_the_route_hands_the_service_the_request_with_a_canonical_project(asked) -> None:
    client, queries = asked
    response = client.get(
        "/api/families",
        params={
            "page": 3,
            "page_size": 20,
            "search": " PROBAND ",
            "project_id": PROJECT.upper(),
            "sort": "samples",
            "descending": "true",
        },
    )
    assert response.status_code == 200
    assert queries == [
        FamilyCatalogQuery(
            page=3, page_size=20, search=" PROBAND ", project_id=PROJECT, unassigned=False, sort="samples", descending=True
        )
    ]
    client.get("/api/families")
    assert queries[-1] == FamilyCatalogQuery(page=1, page_size=50)


def test_the_route_hands_the_service_the_filters_with_canonical_user_ids(asked) -> None:
    client, queries = asked
    response = client.get(
        "/api/families",
        params={"status": "solved", "assigned_to": WORKER.upper(), "reviewed_by": CHECKER},
    )
    assert response.status_code == 200
    assert queries == [
        FamilyCatalogQuery(page=1, page_size=50, status="solved", assigned_to=WORKER, reviewed_by=CHECKER)
    ]


def test_the_route_reads_me_as_the_caller_and_nobody_as_no_assignee(asked) -> None:
    client, queries = asked
    client.get("/api/families", params={"assigned_to": "me"})
    client.get("/api/families", params={"assigned_to": "nobody"})
    assert queries == [
        FamilyCatalogQuery(page=1, page_size=50, assigned_to="user1"),
        FamilyCatalogQuery(page=1, page_size=50, without_assignee=True),
    ]


def test_the_route_hands_the_service_the_analysis_and_import_filters(asked) -> None:
    client, queries = asked
    client.get("/api/families", params={"analysis_type": "pgt", "signout": "unsigned", "import_incomplete": "true"})
    assert queries == [
        FamilyCatalogQuery(page=1, page_size=50, analysis_type="pgt", signout="unsigned", import_incomplete=True)
    ]


@pytest.mark.parametrize("param", ["assigned_to", "reviewed_by"])
def test_a_user_filter_that_spells_no_uuid_is_refused(asked, param: str) -> None:
    client, queries = asked
    response = client.get("/api/families", params={param: "PROBAND"})
    assert (response.status_code, response.json()) == (400, {"detail": "Invalid user id"})
    assert queries == []


@pytest.mark.parametrize(
    "params",
    [
        {"sort": "lower(family_id); DROP TABLE families"},
        {"page": 0},
        {"page_size": 0},
        {"page_size": family_catalog.FAMILY_CATALOG_MAX_PAGE_SIZE + 1},
        {"search": "x" * 201},
        {"status": ""},
        {"status": "x" * 201},
        {"analysis_type": ""},
        {"analysis_type": "x" * 129},
        {"signout": "maybe"},
    ],
)
def test_the_route_refuses_what_it_does_not_list(asked, params: dict[str, Any]) -> None:
    client, queries = asked
    assert client.get("/api/families", params=params).status_code == 422
    assert queries == []


def test_a_project_id_that_spells_no_uuid_answers_as_an_unknown_project(asked) -> None:
    client, queries = asked
    response = client.get("/api/families", params={"project_id": "PROBAND"})
    assert (response.status_code, response.json()) == (404, {"detail": "Project not found"})
    assert queries == []


def test_the_like_pattern_finds_the_term_anywhere_with_its_wildcards_escaped() -> None:
    assert family_catalog._like_pattern("  ") is None
    assert family_catalog._like_pattern(" PROBAND ") == "%PROBAND%"
    assert family_catalog._like_pattern("50%_a!b") == "%50!%!_a!!b%"


class _Result:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    def mappings(self) -> "_Result":
        return self

    def one(self) -> dict[str, Any]:
        return self.rows[0]

    def all(self) -> list[dict[str, Any]]:
        return self.rows

    def scalars(self) -> "_Result":
        return self

    def first(self) -> dict[str, Any] | None:
        return self.rows[0] if self.rows else None


class _Session:
    def __init__(self) -> None:
        self.statements: list[tuple[str, dict[str, Any]]] = []

    async def execute(self, statement: Any, params: dict[str, Any]) -> _Result:
        self.statements.append((str(statement), params))
        if "WITH matched" in str(statement):
            return _Result([{"total": 0, "sample_total": 0}])
        return _Result([{"exists": 1}] if "FROM projects" in str(statement) else [])


def _page(user: CurrentUser, query: FamilyCatalogQuery) -> _Session:
    session = _Session()
    asyncio.run(list_family_catalog_page(session, query, user))  # type: ignore[arg-type]
    return session


@pytest.mark.parametrize(
    ("sort", "descending", "order"),
    [
        ("family_id", False, "ORDER BY lower(f.family_id) ASC, f.family_id ASC"),
        ("created_at", True, "ORDER BY f.created_at DESC, f.family_id DESC"),
        ("samples", False, "ORDER BY m.sample_count ASC, f.family_id ASC"),
    ],
)
def test_the_page_orders_by_the_allowlisted_sort_and_binds_its_window(sort: Any, descending: bool, order: str) -> None:
    session = _page(_user("admin"), FamilyCatalogQuery(page=3, page_size=25, sort=sort, descending=descending))
    statement, params = session.statements[-1]
    assert order in statement
    assert (params["limit"], params["offset"]) == (25, 50)


def test_a_superuser_reads_every_family_and_anyone_else_their_projects_only() -> None:
    every = _page(_user("superuser"), FamilyCatalogQuery(page=1, page_size=50, search="MOTHER"))
    totals, page = every.statements
    assert totals[1]["visible_project_ids"] is None and page[1]["visible_project_ids"] is None
    assert totals[1]["pattern"] == "%MOTHER%"

    own = _page(_user("analyst", [PROJECT]), FamilyCatalogQuery(page=1, page_size=50))
    assert [str(value) for value in own.statements[0][1]["visible_project_ids"]] == [PROJECT]
    assert own.statements[0][1]["pattern"] is None


def test_the_page_binds_the_filters() -> None:
    session = _page(
        _user("admin"),
        FamilyCatalogQuery(page=1, page_size=50, status="solved", assigned_to=WORKER, reviewed_by=CHECKER),
    )
    for statement, params in session.statements:
        assert "st.key = CAST(:status AS text)" in statement
        assert (params["status"], params["assigned_to"], params["reviewed_by"]) == ("solved", WORKER, CHECKER)
    unfiltered = _page(_user("admin"), FamilyCatalogQuery(page=1, page_size=50))
    assert {(params["status"], params["assigned_to"], params["reviewed_by"]) for _, params in unfiltered.statements} == {
        (None, None, None)
    }


@pytest.mark.parametrize(("signout", "signed"), [("signed", True), ("unsigned", False), (None, None)])
def test_the_page_binds_whether_an_analysis_is_signed(signout: Any, signed: bool | None) -> None:
    session = _page(_user("admin"), FamilyCatalogQuery(page=1, page_size=50, signout=signout))
    assert {params["signed"] for _, params in session.statements} == {signed}


def test_the_filters_offer_each_status_person_and_analysis_type_of_a_visible_family() -> None:
    worker = {"id": WORKER, "username": "worker", "email": "worker@example.org", "first_name": "Wim", "last_name": ""}
    checker = {"id": CHECKER, "username": "checker", "email": "checker@example.org", "first_name": "", "last_name": ""}

    class _FilterSession(_Session):
        async def execute(self, statement: Any, params: dict[str, Any]) -> _Result:
            self.statements.append((str(statement), params))
            if "family_statuses" in str(statement).split("WHERE")[0]:
                return _Result([{"key": "solved", "label": "Solved", "color": "#1f9d57", "sort_order": 1}])
            if "AS analysis_type" in str(statement):
                return _Result(["pgt"])  # type: ignore[list-item]
            if "f.purpose" in str(statement).split("FROM")[0]:
                return _Result(["patient", "eqa"])  # type: ignore[list-item]
            return _Result([worker, checker] if "u.id = f.assigned_to_id" in str(statement) else [checker])

    session = _FilterSession()
    offered = asyncio.run(list_family_catalog_filters(session, _user("analyst", [PROJECT])))  # type: ignore[arg-type]
    assert offered.model_dump() == {
        "purposes": ["patient", "eqa"],
        "statuses": [{"key": "solved", "label": "Solved", "color": "#1f9d57"}],
        "assigned_to": [worker, checker],
        "reviewed_by": [checker],
        "analysis_types": ["pgt"],
    }
    # Every statement reads the analyst's projects only, with no other condition bound.
    assert len(session.statements) == 5
    for _, params in session.statements:
        assert [str(value) for value in params["visible_project_ids"]] == [PROJECT]
        assert {key: value for key, value in params.items() if key != "visible_project_ids"} == {
            "project_id": None,
            "unassigned": False,
            "pattern": None,
            "purpose": None,
            "status": None,
            "assigned_to": None,
            "without_assignee": False,
            "reviewed_by": None,
            "analysis_type": None,
            "signed": None,
            "import_incomplete": False,
        }


def test_the_filters_route_answers_with_what_the_service_offers(monkeypatch: pytest.MonkeyPatch) -> None:
    offered = FamilyCatalogFiltersOut(purposes=[], statuses=[], assigned_to=[], reviewed_by=[], analysis_types=["pgt"])
    users: list[CurrentUser] = []

    async def filters(session: Any, user: CurrentUser) -> FamilyCatalogFiltersOut:
        users.append(user)
        return offered

    async def session() -> Any:
        yield object()

    async def user() -> CurrentUser:
        return _user("viewer", [PROJECT])

    original = dict(app.dependency_overrides)
    app.state.skip_startup_tasks = True
    app.dependency_overrides[get_postgres_session] = session
    app.dependency_overrides[lookups_router.get_current_user] = user
    monkeypatch.setattr(lookups_router, "list_family_catalog_filters", filters)
    try:
        with TestClient(app) as client:
            response = client.get("/api/family-catalog/filters")
    finally:
        app.dependency_overrides = original
    assert (response.status_code, response.json()) == (
        200,
        {"purposes": [], "statuses": [], "assigned_to": [], "reviewed_by": [], "analysis_types": ["pgt"]},
    )
    assert [user.role for user in users] == ["viewer"]


def test_another_project_is_refused_before_any_statement() -> None:
    session = _Session()
    with pytest.raises(RecordNotVisible) as refused:
        asyncio.run(
            list_family_catalog_page(
                session,  # type: ignore[arg-type]
                FamilyCatalogQuery(page=1, page_size=50, project_id=OTHER),
                _user("analyst", [PROJECT]),
            )
        )
    assert (refused.value.status_code, refused.value.detail) == (404, "Project not found")
    assert session.statements == []
