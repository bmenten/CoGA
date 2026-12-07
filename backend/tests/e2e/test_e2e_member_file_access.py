"""Who may read a member's recorded file, asked of Postgres once per request (E2E).

The aligned reads (``/api/cram``), the signal tracks (``/api/signal-tracks``) and the
sequencing-QC report link (``/api/families/{family}/qc-report/{sample}/link``) serve a file an
import recorded on a sample. IGV sends many range requests per view, so each request reads the
access check, the membership and the recorded path in one statement
(``services/member_file_access.py``). The answers are the family checkpoint's:

* a member of a family in the caller's project gets the file;
* a family of another project answers 404 "Family not found", byte for byte as an unknown
  family; only the request's audit row names the hidden family (``record_hidden``);
* an unknown sample, and a member taken out of the family, answer 404 "Sample not found in
  family"; the manifests leave the taken-out member out.

Over the real API (an in-process ``httpx.ASGITransport`` client, one event loop, see
test_e2e_api_contract.py) as a viewer of one of two projects the test makes, with the families
made through the Family Builder by the seeded admin. Each family records its package folder for
the analysis, below the test's own import root, and each member its reads, depth track and QC
report there, so a missing check would serve a file. The statements of one request are counted
on the engine. The IDs and files are synthetic, and what the test makes is dropped at the end.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``e2e`` job sets it.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any
from uuid import uuid4

import pytest

from backend.tests.e2e._harness import ensure_postgres_schema

pytestmark = pytest.mark.integration

ANALYSIS = "long_read_wgs"
FAMILY_NOT_FOUND = (404, '{"detail":"Family not found"}')
NOT_A_MEMBER = (404, '{"detail":"Sample not found in family"}')
# The tables a request reads the family, its members and their records from.
_FAMILY_TABLES = re.compile(r"\b(families|family_members|family_projects|samples)\b")


def _content(family_id: str, sample_id: str, what: str) -> bytes:
    return f"{what} of {family_id} | {sample_id}".encode()


def _package(data: Path, family_id: str, sample_ids: list[str]) -> str:
    """The family's package folder with each member's reads, index, depth track and report."""
    folder = data / "families" / family_id
    for sample_id in sample_ids:
        for relative, what in (
            (f"bams/{sample_id}.cram", "reads"),
            (f"bams/{sample_id}.cram.crai", "index"),
            (f"cnv/{sample_id}.depth.bw", "track"),
            (f"qc/{sample_id}.html", "report"),
        ):
            path = folder / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(_content(family_id, sample_id, what))
    return str(folder)


def _recorded(sample_id: str) -> dict[str, Any]:
    """What the import of the analysis records on a member (``samples.metadata``)."""
    return {
        "alignments": {
            ANALYSIS: {"format": "cram", "path": f"bams/{sample_id}.cram", "index_path": f"bams/{sample_id}.cram.crai"}
        },
        "signal_tracks": {"hificnv": {"depth_bigwig": f"cnv/{sample_id}.depth.bw", "package": ANALYSIS}},
        "sequencing_qc": {ANALYSIS: {"report": f"qc/{sample_id}.html"}},
    }


def _routes(family_id: str, sample_id: str) -> dict[str, tuple[str, dict[str, str]]]:
    """Each router's request for one member's file, as (path, query)."""
    return {
        "cram": (f"/api/cram/{family_id}/{sample_id}.cram", {"analysis": ANALYSIS}),
        "signal track": (f"/api/signal-tracks/{family_id}/{sample_id}/hificnv/depth_bigwig", {}),
        "qc report link": (f"/api/families/{family_id}/qc-report/{sample_id}/link", {"analysis": ANALYSIS}),
    }


async def _exercise(run: str, data: Path) -> dict[str, Any]:
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy import event, text

    from backend.app.core.config import settings
    from backend.app.core.postgres import get_postgres_engine, get_postgres_sessionmaker
    from backend.app.dependencies import get_password_hash
    from backend.app.main import app
    from backend.tests.e2e import _harness

    mine, theirs = f"MEMBER_FILES_{run}_MINE", f"MEMBER_FILES_{run}_THEIRS"
    s1, s2, s3 = (f"MEMBER_FILES_{run}_S{number}" for number in range(1, 4))
    unknown_family, unknown_sample = f"NO_FAMILY_{run}", f"NO_SAMPLE_{run}"
    email = f"viewer-{run}@example.org"
    # Made at run time: the repository holds no password-shaped literal.
    password = uuid4().hex
    members = {mine: [s1, s2], theirs: [s3]}

    await ensure_postgres_schema()
    sessionmaker = get_postgres_sessionmaker()
    async with sessionmaker() as session:
        _admin, shared_project_id, _assembly_id = await _harness.ensure_e2e_project(session)
        projects = {}
        for owner in ("mine", "theirs"):
            projects[owner] = (
                await session.execute(
                    text(
                        """
                        INSERT INTO projects (name, description, species_id, assembly_id, metadata)
                        SELECT :name, 'member-files', species_id, assembly_id, '{}'::jsonb
                        FROM projects WHERE id = CAST(:shared AS uuid)
                        RETURNING id::text
                        """
                    ),
                    {"name": f"member-files-{owner}-{run}", "shared": shared_project_id},
                )
            ).scalar_one()
        viewer_id = (
            await session.execute(
                text(
                    """
                    INSERT INTO users (username, hashed_password, role, email, metadata, created_at)
                    VALUES (:username, :hashed_password, 'viewer', :email, '{}'::jsonb, now())
                    RETURNING id::text
                    """
                ),
                {"username": f"viewer-{run}", "hashed_password": get_password_hash(password), "email": email},
            )
        ).scalar_one()
        await session.execute(
            text("INSERT INTO project_users (project_id, user_id) VALUES (CAST(:p AS uuid), CAST(:u AS uuid))"),
            {"p": projects["mine"], "u": viewer_id},
        )
        await session.commit()

    statements: list[str] = []

    def keep(_conn: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        statements.append(statement)

    engine = get_postgres_engine().sync_engine
    out: dict[str, Any] = {}
    saved = settings.family_import_roots
    settings.family_import_roots = [str(data / "families")]
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with AsyncClient(transport=transport, base_url="http://e2e") as admin, AsyncClient(
            transport=transport, base_url="http://e2e"
        ) as viewer:
            admin.headers["Authorization"] = f"Bearer {await _harness.login_admin_token(admin)}"
            out["created"] = [
                (
                    await admin.post(
                        "/api/ped/manual",
                        json={
                            "family_id": family_id,
                            "project_id": projects[owner],
                            "members": [
                                {"sample_id": sample_id, "sex": "female", "is_proband": index == 0}
                                for index, sample_id in enumerate(members[family_id])
                            ],
                        },
                    )
                ).status_code
                for owner, family_id in (("mine", mine), ("theirs", theirs))
            ]
            async with sessionmaker() as session:
                for family_id, sample_ids in members.items():
                    folder = _package(data, family_id, sample_ids)
                    await session.execute(
                        text("UPDATE families SET metadata = metadata || CAST(:patch AS jsonb) WHERE family_id = :family_id"),
                        {"patch": json.dumps({"package_imports": {ANALYSIS: {"folder_path": folder}}}), "family_id": family_id},
                    )
                    for sample_id in sample_ids:
                        await session.execute(
                            text("UPDATE samples SET metadata = metadata || CAST(:patch AS jsonb) WHERE sample_id = :sample_id"),
                            {"patch": json.dumps(_recorded(sample_id)), "sample_id": sample_id},
                        )
                # S2 is taken out of its family, as a structure edit's remove_members does.
                await session.execute(
                    text(
                        """
                        UPDATE family_members fm SET active = FALSE
                        FROM samples s WHERE s.id = fm.sample_id AND s.sample_id = :sample_id
                        """
                    ),
                    {"sample_id": s2},
                )
                await session.commit()

            login = await viewer.post("/api/auth/login", json={"email": email, "password": password})
            assert login.status_code == 200, login.text
            viewer.headers["Authorization"] = f"Bearer {login.json()['access_token']}"

            cases = {
                "visible": (mine, s1),
                "invisible family": (theirs, s3),
                "unknown family": (unknown_family, s1),
                "unknown sample": (mine, unknown_sample),
                "taken-out member": (mine, s2),
            }
            out["answers"] = {}
            out["family statements"] = {}
            for case, (family_id, sample_id) in cases.items():
                for route, (path, query) in _routes(family_id, sample_id).items():
                    statements.clear()
                    event.listen(engine, "before_cursor_execute", keep)
                    try:
                        response = await viewer.get(path, params=query)
                    finally:
                        event.remove(engine, "before_cursor_execute", keep)
                    body = response.content if response.status_code == 200 and route != "qc report link" else response.text
                    out["answers"][(case, route)] = (response.status_code, body)
                    out["family statements"][(case, route)] = [s for s in statements if _FAMILY_TABLES.search(s)]
            # The link the visible member's report link hands out serves its report.
            link_path, link_query = _routes(mine, s1)["qc report link"]
            link = await viewer.get(link_path, params=link_query)
            out["report"] = (await viewer.get(f"/api{link.json()['url']}")).content
            out["manifests"] = {
                "cram": [
                    entry["sample_id"]
                    for entry in (await viewer.get(f"/api/cram/{mine}/manifest", params={"sample": [s1, s2]})).json()
                ],
                "signal tracks": [
                    entry["sample_id"] for entry in (await viewer.get(f"/api/signal-tracks/{mine}/manifest")).json()
                ],
            }

        async with sessionmaker() as session:
            audited = (
                await session.execute(
                    text(
                        """
                        SELECT path, status_code, request_meta->>'record_hidden' AS record_hidden
                        FROM audit_log_events
                        WHERE user_email = :email
                        """
                    ),
                    {"email": email},
                )
            ).mappings().all()
        out["audit"] = {
            case: {
                route: {(row["status_code"], row["record_hidden"]) for row in audited if row["path"] == path}
                for route, (path, _query) in _routes(*cases[case]).items()
            }
            for case in ("invisible family", "unknown family")
        }
    finally:
        settings.family_import_roots = saved
        async with sessionmaker() as session:
            await session.execute(text("DELETE FROM families WHERE family_id IN (:mine, :theirs)"), {"mine": mine, "theirs": theirs})
            for project_id in projects.values():
                await session.execute(text("DELETE FROM projects WHERE id = CAST(:id AS uuid)"), {"id": project_id})
            await session.execute(text("DELETE FROM users WHERE id = CAST(:id AS uuid)"), {"id": viewer_id})
            await session.commit()
    out["ids"] = {"mine": mine, "s1": s1}
    return out


@pytest.fixture(scope="module")
def asked(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    from backend.tests.e2e import _harness

    run = uuid4().hex[:12]
    data = tmp_path_factory.mktemp("member-files-data")
    return _harness.run_async(lambda: _exercise(run, data))


ROUTES = ("cram", "signal track", "qc report link")


def test_the_families_are_made(asked: dict[str, Any]) -> None:
    # Without this the refusals below could come from families that do not exist.
    assert asked["created"] == [200, 200]


def test_a_member_of_a_family_in_the_callers_project_gets_its_files(asked: dict[str, Any]) -> None:
    ids = asked["ids"]
    answers = {route: asked["answers"][("visible", route)] for route in ROUTES}
    assert answers["cram"] == (200, _content(ids["mine"], ids["s1"], "reads"))
    assert answers["signal track"] == (200, _content(ids["mine"], ids["s1"], "track"))
    assert answers["qc report link"][0] == 200
    assert asked["report"] == _content(ids["mine"], ids["s1"], "report")


@pytest.mark.parametrize("route", ROUTES)
def test_a_family_of_another_project_answers_like_an_unknown_one(asked: dict[str, Any], route: str) -> None:
    assert asked["answers"][("invisible family", route)] == FAMILY_NOT_FOUND
    assert asked["answers"][("unknown family", route)] == FAMILY_NOT_FOUND


@pytest.mark.parametrize("route", ROUTES)
def test_only_the_audit_row_names_the_hidden_family(asked: dict[str, Any], route: str) -> None:
    assert asked["audit"]["invisible family"][route] == {(404, "family")}
    assert asked["audit"]["unknown family"][route] == {(404, None)}


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("case", ["unknown sample", "taken-out member"])
def test_a_sample_that_is_no_active_member_is_refused(asked: dict[str, Any], route: str, case: str) -> None:
    assert asked["answers"][(case, route)] == NOT_A_MEMBER


def test_the_manifests_leave_the_taken_out_member_out(asked: dict[str, Any]) -> None:
    s1 = asked["ids"]["s1"]
    assert asked["manifests"] == {"cram": [s1], "signal tracks": [s1]}


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("case", ["visible", "invisible family", "unknown family", "unknown sample", "taken-out member"])
def test_one_statement_reads_the_family_its_members_and_their_records(
    asked: dict[str, Any], route: str, case: str
) -> None:
    family_statements = asked["family statements"][(case, route)]
    assert len(family_statements) == 1, family_statements
