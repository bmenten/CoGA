"""A case is assigned to, and recorded as reviewed by, someone who may work on it (E2E).

A family's "Assigned to" and "Reviewed by" name an active analyst of one of the family's
projects or an active administrator. Over the real API (an in-process ``httpx.ASGITransport``
client on one event loop, see test_e2e_api_contract.py) and Postgres:

* the admin makes project A, where Ana and Carl are analysts and Rita a reader, and project B,
  where Ben is an analyst; a family of A; Gil, an analyst of A whose account is deactivated;
* the family's pickers' list (``GET /api/families/{family_id}/assignable-users``) holds Ana,
  Carl and the administrator, not Rita, Ben or Gil; Rita, a reader, reads it too; Ben, outside
  A, is answered 404 as for any family he may not see;
* Ana assigns the case to herself and records Carl as its reviewer; a save that names Rita (a
  reader), Ben (outside the family's projects) or Gil (inactive) is refused with 422 and why,
  and the family keeps what it held;
* with a mail server set, Ana's assignment of herself mails no one, and the admin's assignment
  of the case to Carl mails Carl alone, at his address, naming the family
  (``family_assignment_mail.py``);
* the admin makes Carl a reader: the family still names him as its reviewer, its list no
  longer holds him, a save that leaves him as he is goes through, and naming him anew is
  refused;
* each save names the version of the case it was made from (``FamilyOut.case_version``): Ana
  and the admin read the same case, Ana sets its status, and the admin's save, made from the
  case as it was before hers, is refused with 409 and leaves her status; so is a save made
  before the family's status was deleted from the catalogue; of two saves made from one case
  and sent at the same time, one goes through and the other is refused;
* the family's clinical audit trail holds one ``family_case_set`` event per save that changed
  the case, with who made it and what changed, none for a refused save or one that left the
  case as it was, and its chain verifies.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``e2e`` job sets it. The values
are synthetic, and what the test creates is removed at the end.
"""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import uuid4

import pytest

from backend.tests.e2e._harness import ensure_postgres_schema, status_and_body
from backend.tests._smtp_fakes import FakeSmtp

pytestmark = pytest.mark.integration

HINT = "Choose an analyst of one of the family's projects, a superuser or an administrator."


async def _save(client: Any, path: str, **fields: Any) -> Any:
    """Save ``fields`` of the family's case, made from the case as the client reads it now."""
    version = (await client.get(path)).json()["case_version"]
    return await client.put(f"{path}/metadata", json={**fields, "case_version": version})


def _listed(resp: Any) -> tuple[int, Any]:
    """The list's status and the IDs it holds (its body when it is no list)."""
    status, body = status_and_body(resp)
    return status, [user["id"] for user in body] if status == 200 and isinstance(body, list) else body


async def _exercise(run: str) -> dict[str, Any]:
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy import text

    from backend.app.core.clickhouse import init_clickhouse_schema
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.dependencies import get_password_hash
    from backend.app.main import app
    from backend.app.services.clinical_audit_service import verify_clinical_audit_chain
    from backend.tests.e2e import _harness

    family_id = f"ASSIGNEE_{run}"
    status_label = f"Awaiting sample {run}"
    names = {"ana": "Ana", "carl": "Carl", "rita": "Rita", "ben": "Ben", "gil": "Gil"}
    emails = {who: f"{who}-{run}@example.org" for who in names}
    # Made at run time: the repository holds no password-shaped literal.
    password = uuid4().hex

    await ensure_postgres_schema()
    await init_clickhouse_schema()
    sessionmaker = get_postgres_sessionmaker()
    async with sessionmaker() as session:
        admin, shared_project_id, assembly_id = await _harness.ensure_e2e_project(session)
        species_id = (
            await session.execute(
                text("SELECT species_id::text FROM projects WHERE id = CAST(:id AS uuid)"), {"id": shared_project_id}
            )
        ).scalar_one()
        users: dict[str, str] = {}
        for who, email in emails.items():
            users[who] = (
                await session.execute(
                    text(
                        """
                        INSERT INTO users (username, hashed_password, role, email, first_name, last_name,
                                           is_active, metadata, created_at)
                        VALUES (:email, :hashed_password, 'analyst', :email, :first, 'Test',
                                :active, '{}'::jsonb, now())
                        RETURNING id::text
                        """
                    ),
                    {
                        "email": email,
                        "hashed_password": get_password_hash(password),
                        "first": names[who],
                        "active": who != "gil",
                    },
                )
            ).scalar_one()
        await session.commit()

    out: dict[str, Any] = {
        "users": users,
        "admin": admin.id,
        "admin_name": admin.username,
        "emails": emails,
        "family_id": family_id,
        "status_label": status_label,
    }
    projects: dict[str, str] = {}
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with AsyncClient(transport=transport, base_url="http://e2e") as admin_client:
            admin_client.headers["Authorization"] = f"Bearer {await _harness.login_admin_token(admin_client)}"
            clients: dict[str, AsyncClient] = {}
            for who in ("ana", "rita", "ben"):
                clients[who] = AsyncClient(transport=transport, base_url="http://e2e")
                login = await clients[who].post("/api/auth/login", json={"email": emails[who], "password": password})
                assert login.status_code == 200, login.text
                clients[who].headers["Authorization"] = f"Bearer {login.json()['access_token']}"
            ana, rita, ben = clients["ana"], clients["rita"], clients["ben"]

            for name, members, readers in (
                ("A", [users["ana"], users["carl"], users["rita"], users["gil"]], [users["rita"]]),
                ("B", [users["ben"]], []),
            ):
                created = await admin_client.post(
                    "/api/projects",
                    json={
                        "name": f"assignee-{name}-{run}",
                        "species_id": species_id,
                        "assembly_id": assembly_id,
                        "user_ids": members,
                        "reader_user_ids": readers,
                    },
                )
                assert created.status_code == 201, created.text
                projects[name] = created.json()["id"]
            made = await admin_client.post(
                "/api/ped/manual",
                json={
                    "family_id": family_id,
                    "project_id": projects["A"],
                    "members": [{"sample_id": f"{family_id}_S1", "sex": "female", "is_proband": True}],
                },
            )
            assert made.status_code == 200, made.text

            path = f"/api/families/{family_id}"
            out["listed"] = _listed(await ana.get(f"{path}/assignable-users"))
            out["listed_by_reader"] = _listed(await rita.get(f"{path}/assignable-users"))
            out["listed_by_outsider"] = status_and_body(await ben.get(f"{path}/assignable-users"))
            out["unknown_family"] = status_and_body(await ben.get(f"/api/families/NO_{family_id}/assignable-users"))

            saved = await _save(ana, path, assigned_to=users["ana"], reviewed_by=users["carl"])
            out["saved"] = (
                saved.status_code,
                (saved.json().get("assigned_to") or {}).get("id"),
                (saved.json().get("reviewed_by") or {}).get("id"),
            )
            # Ana assigned the case to herself: no mail. The admin's assignment to Carl mails
            # Carl; Ana then takes the case back, which mails no one.
            out["mails_after_own_assignment"] = len(FakeSmtp.sent)
            out["assigned_to_carl"] = (await _save(admin_client, path, assigned_to=users["carl"])).status_code
            out["taken_back"] = (await _save(ana, path, assigned_to=users["ana"])).status_code
            out["mails"] = [(message["To"], message["Subject"], message.get_content()) for message in FakeSmtp.sent]
            out["refused"] = {
                who: status_and_body(await _save(ana, path, **{field: users[who]}))
                for who, field in (("rita", "reviewed_by"), ("ben", "assigned_to"), ("gil", "assigned_to"))
            }
            # A refused field leaves the others of the save unwritten.
            out["refused_with_status"] = status_and_body(
                await _save(ana, path, status_key="solved", assigned_to=users["rita"])
            )
            out["after_refusals"] = (await ana.get(path)).json()

            # Carl, the reviewer, becomes a reader of A.
            demoted = await admin_client.put(
                f"/api/projects/{projects['A']}", json={"reader_user_ids": [users["rita"], users["carl"]]}
            )
            assert demoted.status_code == 200, demoted.text
            out["kept"] = (await ana.get(path)).json()["reviewed_by"]
            out["listed_after_demotion"] = _listed(await ana.get(f"{path}/assignable-users"))
            out["left_as_he_is"] = status_and_body(
                await _save(ana, path, assigned_to=users["ana"], reviewed_by=users["carl"])
            )
            out["named_anew"] = status_and_body(await _save(ana, path, assigned_to=users["carl"]))

            # Ana and the admin read the same case. Ana sets its status; the admin's save is
            # made from the case as it was before hers.
            opened = (await admin_client.get(path)).json()["case_version"]
            out["first_save"] = (
                await ana.put(f"{path}/metadata", json={"status_key": "solved", "case_version": opened})
            ).status_code
            out["stale_save"] = status_and_body(
                await admin_client.put(f"{path}/metadata", json={"status_key": "closed", "case_version": opened})
            )
            out["after_stale_save"] = (await ana.get(path)).json()["status"]["key"]

            # The admin gives the family a status of the catalogue and then deletes that status,
            # which empties it on the family: a save made before is made from another case.
            created = await admin_client.post("/api/admin/family-statuses", json={"label": status_label})
            assert created.status_code == 201, created.text
            out["status_key"] = created.json()["key"]
            out["given_status"] = (await _save(admin_client, path, status_key=out["status_key"])).status_code
            before_deletion = (await ana.get(path)).json()["case_version"]
            deleted = await admin_client.delete(f"/api/admin/family-statuses/{out['status_key']}")
            assert deleted.status_code == 204, deleted.text
            out["save_made_before_deletion"] = status_and_body(
                await ana.put(f"{path}/metadata", json={"reviewed_by": None, "case_version": before_deletion})
            )
            out["after_deletion"] = (await ana.get(path)).json()["status"]

            # Two saves made from one case, sent at the same time: they wait for each other, so
            # the second one to hold the family's row finds the first one's case and is refused.
            shared = (await ana.get(path)).json()["case_version"]
            at_once = await asyncio.gather(
                ana.put(f"{path}/metadata", json={"status_key": "closed", "case_version": shared}),
                admin_client.put(f"{path}/metadata", json={"status_key": "solved", "case_version": shared}),
            )
            out["at_once"] = sorted(resp.status_code for resp in at_once)
            out["went_through"] = [
                (who, resp.json()["status"]["label"])
                for who, resp in zip((emails["ana"], out["admin_name"]), at_once)
                if resp.status_code == 200
            ]
            out["after_at_once"] = (await ana.get(path)).json()["status"]["label"]

            trail = await admin_client.get(f"{path}/clinical-audit", params={"limit": 50})
            assert trail.status_code == 200, trail.text
            out["case_events"] = [
                (event["actor"], event["summary"], event["before"], event["after"])
                for event in reversed(trail.json()["events"])
                if event["action"] == "family_case_set"
            ]
            for client in clients.values():
                await client.aclose()

        async with sessionmaker() as session:
            out["stored"] = dict(
                (
                    await session.execute(
                        text(
                            "SELECT assigned_to_id::text AS assigned_to, reviewed_by_id::text AS reviewed_by "
                            "FROM families WHERE family_id = :f"
                        ),
                        {"f": family_id},
                    )
                ).mappings().one()
            )
            chain = await verify_clinical_audit_chain(session, family_id)
            out["chain"] = (chain.verified, chain.rows_checked)
    finally:
        async with sessionmaker() as session:
            await session.execute(text("DELETE FROM families WHERE family_id = :f"), {"f": family_id})
            await session.execute(text("DELETE FROM family_statuses WHERE label = :label"), {"label": status_label})
            for project_id in projects.values():
                await session.execute(text("DELETE FROM projects WHERE id = CAST(:id AS uuid)"), {"id": project_id})
            for user_id in users.values():
                await session.execute(text("DELETE FROM users WHERE id = CAST(:id AS uuid)"), {"id": user_id})
            await session.commit()
    return out


@pytest.fixture(scope="module")
def ran() -> dict[str, Any]:
    from backend.tests.e2e import _harness

    from backend.app.core.config import settings
    from backend.app.services import outgoing_mail

    run = uuid4().hex[:12]
    FakeSmtp.sent = []
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(settings, "smtp_host", "mail.e2e.invalid")
        patch.setattr(outgoing_mail.smtplib, "SMTP", FakeSmtp)
        return _harness.run_async(lambda: _exercise(run))


def test_the_pickers_list_the_familys_analysts_and_the_administrators(ran: dict[str, Any]) -> None:
    users = ran["users"]
    status, listed = ran["listed"]
    assert status == 200
    assert {users["ana"], users["carl"], ran["admin"]} <= set(listed)
    # Not a reader, an analyst of another project, nor an inactive account.
    assert not {users["rita"], users["ben"], users["gil"]} & set(listed)
    assert ran["listed_by_reader"] == (200, listed)


def test_a_family_outside_the_users_projects_answers_like_an_unknown_one(ran: dict[str, Any]) -> None:
    assert ran["listed_by_outsider"] == ran["unknown_family"] == (404, {"detail": "Family not found"})


def test_a_save_names_an_analyst_and_is_refused_anyone_else(ran: dict[str, Any]) -> None:
    users = ran["users"]
    assert ran["saved"] == (200, users["ana"], users["carl"])
    assert ran["refused"] == {
        "rita": (
            422,
            {
                "detail": "Rita Test cannot be recorded as this case's reviewer: they are a reader in this "
                f"family's projects. {HINT}"
            },
        ),
        "ben": (
            422,
            {"detail": f"Ben Test cannot be assigned this case: they are not a member of this family's projects. {HINT}"},
        ),
        "gil": (422, {"detail": f"Gil Test cannot be assigned this case: their account is not active. {HINT}"}),
    }
    assert ran["refused_with_status"][0] == 422
    family = ran["after_refusals"]
    assert family["status"] is None
    assert ((family["assigned_to"] or {}).get("id"), (family["reviewed_by"] or {}).get("id")) == (
        users["ana"],
        users["carl"],
    )


def test_the_new_assignee_alone_is_mailed_naming_the_family(ran: dict[str, Any]) -> None:
    assert ran["mails_after_own_assignment"] == 0
    assert (ran["assigned_to_carl"], ran["taken_back"]) == (200, 200)
    ((to, subject, body),) = ran["mails"]
    assert to == ran["emails"]["carl"]
    assert subject == "CoGA: a family is assigned to you"
    assert ran["family_id"] not in subject
    assert body.startswith("Dear Carl Test,\n")
    assert f"Family: {ran['family_id']}\n" in body
    assert "Assigned by: Ana" not in body


def test_a_reviewer_who_became_a_reader_stays_until_changed(ran: dict[str, Any]) -> None:
    users = ran["users"]
    assert (ran["kept"] or {}).get("id") == users["carl"]
    status, listed = ran["listed_after_demotion"]
    assert status == 200 and users["carl"] not in listed
    assert ran["left_as_he_is"][0] == 200
    assert ran["named_anew"] == (
        422,
        {"detail": f"Carl Test cannot be assigned this case: they are a reader in this family's projects. {HINT}"},
    )
    assert ran["stored"] == {"assigned_to": users["ana"], "reviewed_by": users["carl"]}


def test_a_save_made_from_another_version_of_the_case_is_refused(ran: dict[str, Any]) -> None:
    conflict = {
        "detail": "The purpose, status, assignee or reviewer of this family was changed after you opened it; "
        "your change was not saved. Check the current values and make the change again."
    }
    # The first of two saves made from the same case goes through; the second is refused and
    # the first one's status stands.
    assert ran["first_save"] == 200
    assert ran["stale_save"] == (409, conflict)
    assert ran["after_stale_save"] == "solved"
    # A status deleted from the catalogue leaves the family without one: a save made before
    # is refused too.
    assert ran["given_status"] == 200
    assert ran["save_made_before_deletion"] == (409, conflict)
    assert ran["after_deletion"] is None
    # Of two saves made from one case and sent at the same time, one goes through, and its
    # status is the one the family holds.
    assert ran["at_once"] == [200, 409]
    [(_who, status)] = ran["went_through"]
    assert ran["after_at_once"] == status


def test_each_change_of_the_case_is_on_the_clinical_audit_trail(ran: dict[str, Any]) -> None:
    emails, users = ran["emails"], ran["users"]
    ana, carl = emails["ana"], emails["carl"]
    # The saves that changed the case, in order; the refused ones and the one that left the
    # reviewer as he was recorded nothing. The last is the one of the two sent at the same time
    # that went through.
    [(winner, status)] = ran["went_through"]
    assert [(actor, summary) for actor, summary, _before, _after in ran["case_events"]] == [
        (ana, f"Assigned to nobody → {ana}; Reviewed by nobody → {carl}"),
        (ran["admin_name"], f"Assigned to {ana} → {carl}"),
        (ana, f"Assigned to {carl} → {ana}"),
        (ana, "Status none → Solved"),
        (ran["admin_name"], f"Status Solved → {ran['status_label']}"),
        (winner, f"Status none → {status}"),
    ]
    _actor, _summary, before, after = ran["case_events"][4]
    unchanged = {
        "purpose": {"key": "patient", "label": "Patient"},
        "assigned_to": {"id": users["ana"], "username": ana},
        "reviewed_by": {"id": users["carl"], "username": carl},
    }
    assert before == {"status": {"key": "solved", "label": "Solved"}, **unchanged}
    assert after == {"status": {"key": ran["status_key"], "label": ran["status_label"]}, **unchanged}
    # The family's creation (its pedigree) and the six changes of its case, on one chain.
    assert ran["chain"] == (True, 7)

