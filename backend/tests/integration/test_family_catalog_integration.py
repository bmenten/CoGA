"""The family catalogue and the project list's counts on real Postgres (``family_catalog``).

The test makes, with synthetic names under a run token, projects ALPHA, BETA and HIDDEN, and
the families:

* A1 (ALPHA; PROBAND, MOTHER, and an inactive FATHER1), A2 (ALPHA; PROBAND), A3 (ALPHA; no
  member), PCT% (ALPHA; PROBAND), whose ID holds a ``%``;
* AB (ALPHA, BETA and HIDDEN; PROBAND, MOTHER);
* H (HIDDEN; PROBAND), U (no project; PROBAND);

and the statuses, assignees and reviewers of ``_WORKFLOW``, the analyses and import state of
``_METADATA`` and the signed versions of ``_SIGNED``.

An analyst of ALPHA and BETA and an administrator read them. The checks: paging in a stable
order with the totals of every match; each sort, family ID breaking ties; the search by family
ID, by an active member's sample ID in any case (an inactive member's is never matched), by a
project name the caller can see, with ``%`` and ``_`` taken literally; a family outside the
analyst's projects is never listed or counted, not by its sample nor by its hidden project's
name, and a row lists only the projects the caller can see; another project answers 404 as an
unknown one does; the
families in no project; the filters by status, assignee (or none), reviewer, analysis type,
sign-out and import state, and what they offer the analyst (never what only a hidden family
holds); each row's analyses with their latest signed version; and the counts of the project list.

Everything the test made is removed at the end, but the append-only sign-outs. Skipped unless ``RUN_INTEGRATION=1`` (see
conftest.py).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.tests.integration._datastores import fresh_assembly, fresh_species, run_closing_stores

pytestmark = pytest.mark.integration

_START = datetime(2026, 1, 1, tzinfo=timezone.utc)

# Family → (its projects, its members as (sample, active), days after _START it was added).
_FAMILIES: dict[str, tuple[list[str], list[tuple[str, bool]], int]] = {
    "A1": (["ALPHA"], [("PROBAND", True), ("MOTHER", True), ("FATHER1", False)], 4),
    "A2": (["ALPHA"], [("PROBAND", True)], 1),
    "A3": (["ALPHA"], [], 3),
    "PCT%": (["ALPHA"], [("PROBAND", True)], 2),
    "AB": (["ALPHA", "BETA", "HIDDEN"], [("PROBAND", True), ("MOTHER", True)], 5),
    "H": (["HIDDEN"], [("PROBAND", True)], 6),
    "U": ([], [("PROBAND", True)], 7),
}


# Family → its status, assignee and reviewer (None: unset). OPEN comes before SOLVED in the
# status catalogue.
_WORKFLOW: dict[str, tuple[str, str, str | None]] = {
    "A1": ("SOLVED", "WORKER", "CHECKER"),
    "A2": ("OPEN", "CHECKER", None),
    "AB": ("SOLVED", "WORKER", None),
    "H": ("HIDDENONLY", "OUTSIDER", "OUTSIDER"),
}
# Family → its metadata.
_METADATA: dict[str, dict[str, Any]] = {
    "A1": {"analyses": ["long_read_wgs", "monogenic_nipt:ZW1"]},
    "A2": {"analyses": ["pgt"], "import_incomplete": {"failed_datasets": ["qc"]}},
    "AB": {"analyses": ["pgt"], "import_unfinished": [{"analysis": "pgt"}]},
    "H": {"analyses": ["expanded_carrier_screening"]},
}
# (family, version, the analysis it signed); A3 holds none.
_SIGNED = [("A1", 1, "long_read_wgs"), ("A1", 2, "long_read_wgs"), ("A3", 1, None)]
_STATUS_ORDER = {"OPEN": 10, "SOLVED": 20, "HIDDENONLY": 30}


def _user(role: str, projects: list[str]) -> Any:
    from backend.app.services.access_control import CurrentUser

    return CurrentUser(
        id=str(uuid4()),
        username=f"{role}.catalogue",
        email=f"{role}.catalogue@example.org",
        role=role,
        metadata_project_ids=projects,
        created_at=_START,
    )


async def _seed(session: Any, run: str, made: dict[str, Any]) -> None:
    for name, sort_order in _STATUS_ORDER.items():
        made["statuses"][name] = (
            await session.execute(
                text("INSERT INTO family_statuses (key, label, sort_order) VALUES (:k, :l, :o) RETURNING id::text"),
                {"k": f"cat{run}-{name.lower()}", "l": name.capitalize(), "o": sort_order},
            )
        ).scalar_one()
    for name in ("WORKER", "CHECKER", "OUTSIDER"):
        made["users"][name] = (
            await session.execute(
                text(
                    "INSERT INTO users (username, hashed_password, role, email, first_name) "
                    "VALUES (:u, 'unused', 'analyst', :e, :f) RETURNING id::text"
                ),
                {"u": f"cat{run}-{name.lower()}", "e": f"cat{run}-{name.lower()}@example.org", "f": name.capitalize()},
            )
        ).scalar_one()
    made["species"] = await fresh_species(session, f"catalogue-{run}")
    made["assembly"] = await fresh_assembly(session, made["species"], f"CATALOGUE{run}")
    for name in ("ALPHA", "BETA", "HIDDEN"):
        made["projects"][name] = (
            await session.execute(
                text(
                    "INSERT INTO projects (name, species_id, assembly_id) "
                    "VALUES (:n, CAST(:s AS uuid), CAST(:a AS uuid)) RETURNING id::text"
                ),
                {"n": f"catalogue-{run}-{name.lower()}", "s": made["species"], "a": made["assembly"]},
            )
        ).scalar_one()
    for family, (projects, members, day) in _FAMILIES.items():
        family_uuid = (
            await session.execute(
                text(
                    "INSERT INTO families (family_id, created_at, metadata) "
                    "VALUES (:f, :c, CAST(:m AS jsonb)) RETURNING id::text"
                ),
                {
                    "f": f"CAT{run}-{family}",
                    "c": _START + timedelta(days=day),
                    "m": json.dumps(_METADATA.get(family, {})),
                },
            )
        ).scalar_one()
        made["families"].append(family_uuid)
        for signed_family, version, analysis in _SIGNED:
            if signed_family == family:
                await session.execute(
                    text(
                        "INSERT INTO report_signouts (family_id, family_identifier, version, signed_out_by, "
                        "signed_out_at, content_hash, snapshot, row_hash) VALUES (CAST(:f AS uuid), :i, :v, "
                        "'supervisor', :s, 'c', CAST(:snapshot AS jsonb), 'r')"
                    ),
                    {
                        "f": family_uuid,
                        "i": f"CAT{run}-{family}",
                        "v": version,
                        "s": _START + timedelta(days=30 + version),
                        "snapshot": json.dumps({"analysis_type": analysis}),
                    },
                )
        if family in _WORKFLOW:
            status, assignee, reviewer = _WORKFLOW[family]
            await session.execute(
                text(
                    "UPDATE families SET status_id = CAST(:s AS uuid), assigned_to_id = CAST(:a AS uuid), "
                    "reviewed_by_id = CAST(:r AS uuid) WHERE id = CAST(:f AS uuid)"
                ),
                {
                    "s": made["statuses"][status],
                    "a": made["users"][assignee],
                    "r": made["users"].get(reviewer),
                    "f": family_uuid,
                },
            )
        for project in projects:
            await session.execute(
                text("INSERT INTO family_projects (family_id, project_id) VALUES (CAST(:f AS uuid), CAST(:p AS uuid))"),
                {"f": family_uuid, "p": made["projects"][project]},
            )
        for sample, active in members:
            sample_uuid = (
                await session.execute(
                    text(
                        "INSERT INTO samples (sample_id, family_id, sex) "
                        "VALUES (:s, CAST(:f AS uuid), 'und') RETURNING id::text"
                    ),
                    {"s": f"CAT{run}-{family}-{sample}", "f": family_uuid},
                )
            ).scalar_one()
            await session.execute(
                text(
                    "INSERT INTO family_members (family_id, sample_id, role, active) "
                    "VALUES (CAST(:f AS uuid), CAST(:s AS uuid), 'relative', :a)"
                ),
                {"f": family_uuid, "s": sample_uuid, "a": active},
            )


async def _remove(session: Any, made: dict[str, Any]) -> None:
    for family_uuid in made["families"]:
        await session.execute(text("DELETE FROM families WHERE id = CAST(:f AS uuid)"), {"f": family_uuid})
    for project_id in made["projects"].values():
        await session.execute(text("DELETE FROM projects WHERE id = CAST(:p AS uuid)"), {"p": project_id})
    if made.get("assembly"):
        await session.execute(text("DELETE FROM assemblies WHERE id = CAST(:a AS uuid)"), {"a": made["assembly"]})
    if made.get("species"):
        await session.execute(text("DELETE FROM species WHERE id = CAST(:s AS uuid)"), {"s": made["species"]})
    for status_id in made["statuses"].values():
        await session.execute(text("DELETE FROM family_statuses WHERE id = CAST(:s AS uuid)"), {"s": status_id})
    for user_id in made["users"].values():
        await session.execute(text("DELETE FROM users WHERE id = CAST(:u AS uuid)"), {"u": user_id})
    await session.commit()


async def _run() -> dict[str, Any]:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.access_control import RecordNotVisible
    from backend.app.services.family_catalog import (
        FamilyCatalogQuery,
        list_family_catalog_filters,
        list_family_catalog_page,
        list_project_catalog,
    )

    run = uuid4().hex[:10]
    made: dict[str, Any] = {"projects": {}, "families": [], "statuses": {}, "users": {}}
    out: dict[str, Any] = {}
    sm = get_postgres_sessionmaker()
    try:
        async with sm() as session:
            await _seed(session, run, made)
            await session.commit()
        projects = made["projects"]
        out["projects"] = projects
        analyst = _user("analyst", [projects["ALPHA"], projects["BETA"]])
        admin = _user("admin", [])

        async def page(user: Any, **query: Any) -> Any:
            query.setdefault("search", f"CAT{run}")
            async with sm() as session:
                return await list_family_catalog_page(
                    session, FamilyCatalogQuery(page=query.pop("page", 1), page_size=query.pop("page_size", 50), **query), user
                )

        def ids(listed: Any) -> list[str]:
            return [row.family_id.removeprefix(f"CAT{run}-") for row in listed.items]

        out["analyst_all"] = await page(analyst)
        out["analyst_pages"] = [await page(analyst, page=number, page_size=2) for number in (1, 2, 3, 4)]
        out["sorted"] = {
            (sort, descending): ids(await page(analyst, sort=sort, descending=descending))
            for sort in ("family_id", "created_at", "samples")
            for descending in (False, True)
        }
        out["by_sample_any_case"] = ids(await page(analyst, search=f"cat{run}-a1-mother"))
        out["by_inactive_sample"] = ids(await page(analyst, search=f"CAT{run}-A1-FATHER1"))
        out["by_literal_percent"] = ids(await page(analyst, search="T%"))
        out["by_literal_underscore"] = ids(await page(analyst, search=f"CAT{run}_"))
        out["analyst_hidden_sample"] = await page(analyst, search=f"CAT{run}-H-PROBAND")
        out["analyst_hidden_project_name"] = await page(analyst, search=f"catalogue-{run}-hidden")
        out["admin_hidden_project_name"] = ids(await page(admin, search=f"catalogue-{run}-hidden"))
        out["analyst_beta_name"] = ids(await page(analyst, search=f"catalogue-{run}-beta"))
        out["analyst_beta"] = await page(analyst, search="", project_id=projects["BETA"])
        out["admin_hidden"] = ids(await page(admin, search="", project_id=projects["HIDDEN"]))
        out["analyst_unassigned"] = await page(analyst, unassigned=True)
        out["admin_unassigned"] = ids(await page(admin, unassigned=True))
        out["admin_all"] = await page(admin)
        status_key = {name: f"cat{run}-{name.lower()}" for name in _STATUS_ORDER}
        users = made["users"]
        out["by_status"] = ids(await page(analyst, status=status_key["SOLVED"]))
        out["by_status_assignee_reviewer"] = ids(
            await page(analyst, status=status_key["SOLVED"], assigned_to=users["WORKER"], reviewed_by=users["CHECKER"])
        )
        out["by_assignee"] = ids(await page(analyst, assigned_to=users["CHECKER"]))
        out["by_reviewer"] = ids(await page(analyst, reviewed_by=users["CHECKER"]))
        out["analyst_hidden_status"] = await page(analyst, status=status_key["HIDDENONLY"])
        out["admin_hidden_status"] = ids(await page(admin, status=status_key["HIDDENONLY"]))
        out["by_no_assignee"] = ids(await page(analyst, without_assignee=True))
        out["by_analysis_type"] = ids(await page(analyst, analysis_type="monogenic_nipt"))
        out["by_signout"] = {state: ids(await page(analyst, signout=state)) for state in ("signed", "unsigned")}
        out["by_unsigned_long_read"] = ids(await page(analyst, analysis_type="long_read_wgs", signout="unsigned"))
        out["by_import_incomplete"] = ids(await page(analyst, import_incomplete=True))
        async with sm() as session:
            out["analyst_filters"] = await list_family_catalog_filters(session, analyst)
        async with sm() as session:
            out["admin_filters"] = await list_family_catalog_filters(session, admin)
        out["run"] = run
        refusals = {}
        for name, user, project_id in (("hidden", analyst, projects["HIDDEN"]), ("unknown", admin, str(uuid4()))):
            try:
                await page(user, project_id=project_id)
            except HTTPException as refused:
                refusals[name] = (refused.status_code, refused.detail, isinstance(refused, RecordNotVisible))
        out["refusals"] = refusals
        async with sm() as session:
            out["analyst_projects"] = {project.id: project for project in await list_project_catalog(session, analyst)}
            out["admin_projects"] = {
                project.id: project
                for project in await list_project_catalog(session, admin)
                if project.id in projects.values()
            }
    finally:
        async with sm() as session:
            await _remove(session, made)
    return out


@pytest.fixture(scope="module")
def catalogue() -> dict[str, Any]:
    return run_closing_stores(_run, init_schema=True)


def _ids(listed: Any) -> list[str]:
    return [row.family_id.split("-", 1)[1] for row in listed.items]


def test_the_analyst_sees_their_projects_families_only_with_their_totals(catalogue) -> None:
    listed = catalogue["analyst_all"]
    assert _ids(listed) == ["A1", "A2", "A3", "AB", "PCT%"]
    assert listed.total == 5
    # PROBAND and MOTHER of A1, PROBAND of A2 and of PCT%, PROBAND and MOTHER of AB: the inactive
    # FATHER1 and H's and U's samples are not counted.
    assert listed.sample_total == 6


def test_the_pages_follow_one_another_in_a_stable_order(catalogue) -> None:
    pages = catalogue["analyst_pages"]
    assert [_ids(page) for page in pages] == [["A1", "A2"], ["A3", "AB"], ["PCT%"], []]
    assert {(page.total, page.sample_total, page.page_size) for page in pages} == {(5, 6, 2)}
    assert [page.page for page in pages] == [1, 2, 3, 4]


def test_each_sort_orders_the_families_and_family_id_breaks_ties(catalogue) -> None:
    sorted_ = catalogue["sorted"]
    assert sorted_[("family_id", False)] == ["A1", "A2", "A3", "AB", "PCT%"]
    assert sorted_[("family_id", True)] == ["PCT%", "AB", "A3", "A2", "A1"]
    assert sorted_[("created_at", False)] == ["A2", "PCT%", "A3", "A1", "AB"]
    assert sorted_[("created_at", True)] == ["AB", "A1", "A3", "PCT%", "A2"]
    # Two samples each for A1 and AB, one for A2 and PCT%, none for A3.
    assert sorted_[("samples", False)] == ["A3", "A2", "PCT%", "A1", "AB"]
    assert sorted_[("samples", True)] == ["AB", "A1", "PCT%", "A2", "A3"]


def test_the_search_reads_active_sample_ids_in_any_case_and_wildcards_literally(catalogue) -> None:
    assert catalogue["by_sample_any_case"] == ["A1"]
    assert catalogue["by_inactive_sample"] == []
    assert catalogue["by_literal_percent"] == ["PCT%"]
    assert catalogue["by_literal_underscore"] == []


def test_a_family_outside_the_callers_projects_is_never_found_nor_counted(catalogue) -> None:
    for listed in (catalogue["analyst_hidden_sample"], catalogue["analyst_hidden_project_name"]):
        assert (listed.total, listed.sample_total, listed.items) == (0, 0, [])
    # The administrator sees every project: HIDDEN's name finds both its families.
    assert catalogue["admin_hidden_project_name"] == ["AB", "H"]
    assert catalogue["admin_hidden"] == ["AB", "H"]
    assert _ids(catalogue["admin_all"]) == ["A1", "A2", "A3", "AB", "H", "PCT%", "U"]


def test_a_project_name_the_caller_can_see_finds_its_families(catalogue) -> None:
    assert catalogue["analyst_beta_name"] == ["AB"]
    beta = catalogue["analyst_beta"]
    assert _ids(beta) == ["AB"]
    projects = catalogue["projects"]
    # The row names the family's projects the analyst can see, never HIDDEN.
    assert beta.items[0].project_ids == sorted([projects["ALPHA"], projects["BETA"]])
    assert beta.items[0].sample_ids == sorted(beta.items[0].sample_ids, key=str.lower)


def test_another_project_answers_as_an_unknown_one(catalogue) -> None:
    assert catalogue["refusals"] == {
        "hidden": (404, "Project not found", True),
        "unknown": (404, "Project not found", False),
    }


def test_the_families_in_no_project_are_a_superusers_only(catalogue) -> None:
    assert catalogue["admin_unassigned"] == ["U"]
    assert catalogue["analyst_unassigned"].total == 0


def test_the_project_list_counts_each_projects_families_and_active_samples(catalogue) -> None:
    projects = catalogue["projects"]
    analyst = catalogue["analyst_projects"]
    assert set(analyst) == {projects["ALPHA"], projects["BETA"]}
    assert (analyst[projects["ALPHA"]].family_count, analyst[projects["ALPHA"]].sample_count) == (5, 6)
    assert (analyst[projects["BETA"]].family_count, analyst[projects["BETA"]].sample_count) == (1, 2)
    admin = catalogue["admin_projects"]
    assert (admin[projects["HIDDEN"]].family_count, admin[projects["HIDDEN"]].sample_count) == (2, 3)


def test_the_filters_narrow_the_families_to_a_status_an_assignee_and_a_reviewer(catalogue) -> None:
    assert catalogue["by_status"] == ["A1", "AB"]
    assert catalogue["by_status_assignee_reviewer"] == ["A1"]
    assert catalogue["by_assignee"] == ["A2"]
    assert catalogue["by_reviewer"] == ["A1"]
    # A status only a hidden family holds lists nothing for the analyst, H for the administrator.
    listed = catalogue["analyst_hidden_status"]
    assert (listed.total, listed.sample_total, listed.items) == (0, 0, [])
    assert catalogue["admin_hidden_status"] == ["H"]


def test_the_filters_narrow_the_families_to_the_open_work(catalogue) -> None:
    assert catalogue["by_no_assignee"] == ["A3", "PCT%"]
    assert catalogue["by_analysis_type"] == ["A1"]
    # A1's long-read WGS is signed and its NIPT is not; A3 and PCT% hold no analysis.
    assert catalogue["by_signout"] == {"signed": ["A1", "A3"], "unsigned": ["A1", "A2", "AB", "PCT%"]}
    assert catalogue["by_unsigned_long_read"] == []
    # One whose last import failed, one whose import is still running.
    assert catalogue["by_import_incomplete"] == ["A2", "AB"]


def test_a_row_holds_each_analysis_with_its_latest_signed_version(catalogue) -> None:
    rows = {row.family_id.split("-", 1)[1]: row for row in catalogue["analyst_all"].items}
    analyses = {
        family: [(entry.analysis, entry.signed_version, entry.signed_at) for entry in row.analyses]
        for family, row in rows.items()
    }
    assert analyses == {
        "A1": [("long_read_wgs", 2, _START + timedelta(days=32)), ("monogenic_nipt:ZW1", None, None)],
        "A2": [("pgt", None, None)],
        "A3": [(None, 1, _START + timedelta(days=31))],
        "AB": [("pgt", None, None)],
        "PCT%": [(None, None, None)],
    }
    assert {family for family, row in rows.items() if row.import_incomplete} == {"A2", "AB"}


def test_the_filters_offer_what_is_set_on_a_family_the_caller_can_see(catalogue) -> None:
    run = catalogue["run"]

    def own(names: list[str]) -> list[str]:
        return [name.removeprefix(f"cat{run}-") for name in names if name.startswith(f"cat{run}-")]

    analyst = catalogue["analyst_filters"]
    # In catalogue order, and never H's status or people: the analyst cannot see H.
    assert [status.key for status in analyst.statuses] == [f"cat{run}-open", f"cat{run}-solved"]
    assert [status.label for status in analyst.statuses] == ["Open", "Solved"]
    assert [person.username for person in analyst.assigned_to] == [f"cat{run}-checker", f"cat{run}-worker"]
    assert [person.first_name for person in analyst.assigned_to] == ["Checker", "Worker"]
    assert [person.username for person in analyst.reviewed_by] == [f"cat{run}-checker"]
    # H's carrier screening is not among them.
    assert analyst.analysis_types == ["long_read_wgs", "monogenic_nipt", "pgt"]
    admin = catalogue["admin_filters"]
    assert own([status.key for status in admin.statuses]) == ["open", "solved", "hiddenonly"]
    assert own([person.username for person in admin.assigned_to]) == ["checker", "outsider", "worker"]
    assert own([person.username for person in admin.reviewed_by]) == ["checker", "outsider"]
