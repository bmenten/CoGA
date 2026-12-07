"""The light project list (``GET /projects/summaries``): the caller's projects without their
families, each with the caller's own access and the assembly's validation scope.

A superuser reads every project in one statement with no filter; anyone else the projects they
are a member of, in one statement filtered on those IDs, and a member of no project reads none.
The rows come from a fake session; the e2e run (``e2e/test_e2e_project_reader_role.py``) reads
them from Postgres. All IDs are synthetic.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from uuid import UUID

import pytest

from backend.app.core.config import settings
from backend.app.services.access_control import CurrentUser
from backend.app.services.project_summaries import list_project_summaries
from backend.tests._query_results import FragmentSession

PROJECT_A = "00000000-0000-4000-8000-00000000000a"
PROJECT_B = "00000000-0000-4000-8000-00000000000b"
ROWS = [
    {
        "id": PROJECT_A,
        "name": "A",
        "species_name": "Homo sapiens",
        "assembly_id": "00000000-0000-4000-8000-0000000000a1",
        "assembly_name": "GRCh38",
        "assembly_version": "p14",
    },
    {
        "id": PROJECT_B,
        "name": "B",
        "species_name": "Homo sapiens",
        "assembly_id": "00000000-0000-4000-8000-0000000000a2",
        "assembly_name": "T2T-CHM13v2.0",
        "assembly_version": "v2.0",
    },
]


def _user(role: str, projects: list[str], readers: list[str]) -> CurrentUser:
    return CurrentUser(
        id="user-1",
        username="member@example.org",
        email="member@example.org",
        role=role,
        projects=projects,
        metadata_project_ids=projects,
        reader_project_ids=readers,
        created_at=datetime(2026, 12, 7, tzinfo=timezone.utc),
    )


@pytest.fixture(autouse=True)
def _grch38_validated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "validated_assemblies", ["GRCh38"])


def test_a_member_reads_their_projects_with_their_access_and_the_validation_scope() -> None:
    session = FragmentSession({"FROM projects p": ROWS})
    summaries = asyncio.run(list_project_summaries(session, _user("analyst", [PROJECT_A, PROJECT_B], [PROJECT_B])))

    assert [
        (s.id, s.name, s.assembly_name, s.assembly_version, s.assembly_validated, s.read_only) for s in summaries
    ] == [
        (PROJECT_A, "A", "GRCh38", "p14", True, False),
        (PROJECT_B, "B", "T2T-CHM13v2.0", "v2.0", False, True),
    ]
    [(sql, params)] = session.executed
    assert "ANY(CAST(:project_ids AS uuid[]))" in sql
    assert params == {"project_ids": [UUID(PROJECT_A), UUID(PROJECT_B)]}
    assert "family" not in sql


def test_a_superuser_reads_every_project_unfiltered() -> None:
    session = FragmentSession({"FROM projects p": ROWS})
    summaries = asyncio.run(list_project_summaries(session, _user("superuser", [], [])))

    assert [(s.name, s.read_only) for s in summaries] == [("A", False), ("B", False)]
    [(sql, params)] = session.executed
    assert "WHERE" not in sql
    assert params is None


def test_a_member_of_no_project_asks_for_none() -> None:
    session = FragmentSession()
    assert asyncio.run(list_project_summaries(session, _user("analyst", [], []))) == []
    [(_sql, params)] = session.executed
    assert params == {"project_ids": []}
