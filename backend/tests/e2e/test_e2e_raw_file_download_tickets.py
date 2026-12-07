"""A raw import file is downloaded through a single-use ticket (E2E).

The admin page saves a source file natively: an admin's authenticated request mints a ticket
for one file (``POST /api/admin/data/files/<id>/download-link``) and the browser opens the URL
it returns, which carries the ticket instead of the bearer header
(``services/raw_file_download_tickets.py``).

Over the real API (an in-process ``httpx.ASGITransport`` client, one event loop, see
test_e2e_api_contract.py) and Postgres, with the seeded admin and a second admin made for the
test, a family made through the Family Builder and an upload recorded in ``raw_import_files``:

* the link downloads the file without a bearer header, and its audit row names the admin who
  minted the ticket;
* the ticket works once: a second use, an expired ticket, a ticket at another file's URL and a
  made-up one answer 404 as an unknown file does;
* the ticket is its minter's: a ticket of the second admin is audited under that admin, and is
  refused once that admin signed out, was deactivated or is no longer an admin; a non-admin
  mints none;
* only the ticket's SHA-256 is stored, and the ticket is in no audit row and no log record.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``e2e`` job sets it. The IDs and
files are synthetic, and the family and the test's accounts are dropped at the end.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import logging
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest

from backend.tests.e2e._harness import ensure_postgres_schema, place_file

pytestmark = pytest.mark.integration

UNKNOWN_FILE = (404, "File not found")
CONTENT = b"synthetic raw import file\n"


# The test's own HTTP client, which stands in for the browser, logs the URL it requests; the
# backend does not reach this ticket through it.
_CLIENT_LOGGERS = ("httpx", "httpcore")


class _Records(logging.Handler):
    """Every log record of the backend, as written and with its extra fields."""

    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.texts: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        if record.name.split(".")[0] in _CLIENT_LOGGERS:
            return
        self.texts.append(f"{record.getMessage()} {vars(record)!r}")


def _ticket(url: str) -> str:
    return parse_qs(urlsplit(url).query)["token"][0]


async def _exercise(run: str, base: Path) -> dict[str, Any]:
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy import text

    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.dependencies import get_password_hash
    from backend.app.main import app
    from backend.tests.e2e import _harness

    family, sample = f"RAWTICKET_{run}_F1", f"RAWTICKET_{run}_S1"
    second = {"email": f"e2e-ticket-admin-{run}@example.com", "password": f"admin-password-{run}"}
    reader = {"email": f"e2e-ticket-analyst-{run}@example.com", "password": f"analyst-password-{run}"}
    upload = place_file(base / "raw_imports" / family / "0a1b2c__trio.vcf", CONTENT)
    other_upload = place_file(base / "raw_imports" / family / "3d4e5f__other.vcf", b"another file\n")

    await ensure_postgres_schema()
    sessionmaker = get_postgres_sessionmaker()
    async with sessionmaker() as session:
        _admin, project_id, _assembly_id = await _harness.ensure_e2e_project(session)
        for account, role in ((second, "admin"), (reader, "analyst")):
            await session.execute(
                text(
                    """
                    INSERT INTO users (username, hashed_password, role, email, metadata, created_at)
                    VALUES (:email, :hashed, :role, :email, '{}'::jsonb, :created_at)
                    """
                ),
                {
                    "email": account["email"],
                    "hashed": get_password_hash(account["password"]),
                    "role": role,
                    "created_at": datetime.now(timezone.utc),
                },
            )
        await session.commit()

    records = _Records()
    root = logging.getLogger()
    saved_level = root.level
    root.addHandler(records)
    root.setLevel(logging.DEBUG)
    out: dict[str, Any] = {"tickets": []}
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with (
            AsyncClient(transport=transport, base_url="http://e2e") as admin,
            AsyncClient(transport=transport, base_url="http://e2e") as other_admin,
            AsyncClient(transport=transport, base_url="http://e2e") as analyst,
            AsyncClient(transport=transport, base_url="http://e2e") as browser,
        ):
            admin.headers["Authorization"] = f"Bearer {await _harness.login_admin_token(admin)}"
            for client, account in ((other_admin, second), (analyst, reader)):
                login = await client.post("/api/auth/login", json=account)
                assert login.status_code == 200, login.text
                client.headers["Authorization"] = f"Bearer {login.json()['access_token']}"

            created = await admin.post(
                "/api/ped/manual",
                json={
                    "family_id": family,
                    "project_id": project_id,
                    "members": [{"sample_id": sample, "sex": "female", "is_proband": True}],
                },
            )
            out["created"] = created.status_code
            async with sessionmaker() as session:
                family_uuid = (
                    await session.execute(text("SELECT id::text FROM families WHERE family_id = :f"), {"f": family})
                ).scalar_one()
                file_ids = [
                    (
                        await session.execute(
                            text(
                                """
                                INSERT INTO raw_import_files (
                                    family_id, scope, dataset, file_name, file_type, storage_path, managed
                                )
                                VALUES (CAST(:family AS uuid), 'family', 'small_variants', :name, 'VCF', :path, TRUE)
                                RETURNING id::text
                                """
                            ),
                            {"family": family_uuid, "name": path.name, "path": str(path)},
                        )
                    ).scalar_one()
                    for path in (upload, other_upload)
                ]
                await session.commit()
            file_id, other_file_id = file_ids
            out["file_id"] = file_id

            async def mint(client: Any, which: str = file_id) -> str:
                link = await client.post(f"/api/admin/data/files/{which}/download-link")
                assert link.status_code == 200, link.text
                url = link.json()["url"]
                out["tickets"].append(_ticket(url))
                return url

            async def open_link(url: str) -> tuple[int, Any]:
                # A browser navigation: no bearer header.
                response = await browser.get(f"/api{url}")
                return response.status_code, response.content if response.status_code == 200 else response.json()["detail"]

            async def ticket_row(url: str) -> dict[str, Any] | None:
                async with sessionmaker() as session:
                    row = (
                        await session.execute(
                            text(
                                "SELECT ticket_hash, user_id::text AS user_id, raw_import_file_id::text AS file_id, "
                                "expires_at - created_at AS lifetime FROM raw_file_download_tickets "
                                "WHERE ticket_hash = :h"
                            ),
                            {"h": hashlib.sha256(_ticket(url).encode()).hexdigest()},
                        )
                    ).mappings().first()
                return dict(row) if row else None

            # --- once ------------------------------------------------------------------
            url = await mint(admin)
            out["url"] = url
            out["stored"] = await ticket_row(url)
            response = await browser.get(f"/api{url}")
            out["download"] = (response.status_code, response.content)
            out["download_headers"] = {
                key: response.headers.get(key) for key in ("content-disposition", "cache-control", "referrer-policy")
            }
            out["consumed"] = await ticket_row(url)
            out["second_use"] = await open_link(url)

            # --- expired, another file's URL, made up ------------------------------------
            expired = await mint(admin)
            async with sessionmaker() as session:
                await session.execute(
                    text(
                        "UPDATE raw_file_download_tickets SET expires_at = now() - interval '1 second' "
                        "WHERE ticket_hash = :h"
                    ),
                    {"h": hashlib.sha256(_ticket(expired).encode()).hexdigest()},
                )
                await session.commit()
            out["expired"] = await open_link(expired)
            for_other_file = await mint(admin, other_file_id)
            out["at_another_file"] = await open_link(for_other_file.replace(other_file_id, file_id))
            out["for_its_file_after"] = await open_link(for_other_file)
            out["made_up"] = await open_link(url.split("?")[0] + "?token=not-a-ticket")
            out["not_a_uuid"] = await open_link(f"/admin/data/files/NOT-A-UUID-{run}/download?token=not-a-ticket")
            out["no_ticket"] = (await browser.get(f"/api/admin/data/files/{file_id}/download")).status_code
            # The bearer header is not the download's authorisation.
            out["bearer_only"] = (await admin.get(f"/api/admin/data/files/{file_id}/download")).status_code

            # --- whose ticket ------------------------------------------------------------
            out["analyst_mints"] = (await analyst.post(f"/api/admin/data/files/{file_id}/download-link")).status_code
            out["second_admin"] = await open_link(await mint(other_admin))
            signed_out = await mint(other_admin)
            out["logout"] = (await other_admin.post("/api/auth/logout")).status_code
            out["after_logout"] = await open_link(signed_out)
            login = await other_admin.post("/api/auth/login", json=second)
            other_admin.headers["Authorization"] = f"Bearer {login.json()['access_token']}"
            demoted = await mint(other_admin)
            deactivated = await mint(other_admin)
            async with sessionmaker() as session:
                await session.execute(
                    text("UPDATE users SET role = 'superuser' WHERE email = :e"), {"e": second["email"]}
                )
                await session.commit()
            out["after_demotion"] = await open_link(demoted)
            async with sessionmaker() as session:
                await session.execute(
                    text("UPDATE users SET role = 'admin', is_active = FALSE WHERE email = :e"),
                    {"e": second["email"]},
                )
                await session.commit()
            out["after_deactivation"] = await open_link(deactivated)

        async with sessionmaker() as session:
            rows = (
                await session.execute(
                    text(
                        """
                        SELECT method, status_code, user_email, query_string, row_to_json(a)::text AS row_text
                        FROM audit_log_events a
                        WHERE path LIKE :prefix
                        ORDER BY created_at, id
                        """
                    ),
                    {"prefix": f"/api/admin/data/files/{file_id}/download%"},
                )
            ).mappings().all()
            out["audit"] = [dict(row) for row in rows]
            out["left"] = (
                await session.execute(
                    text("SELECT ticket_hash FROM raw_file_download_tickets WHERE raw_import_file_id = CAST(:f AS uuid)"),
                    {"f": file_id},
                )
            ).scalars().all()
    finally:
        root.removeHandler(records)
        root.setLevel(saved_level)
        async with sessionmaker() as session:
            await session.execute(text("DELETE FROM families WHERE family_id = :f"), {"f": family})
            await session.execute(
                text("DELETE FROM users WHERE email IN (:a, :b)"), {"a": second["email"], "b": reader["email"]}
            )
            await session.commit()
    out["log"] = records.texts
    return out


@pytest.fixture(scope="module")
def exercised(tmp_path_factory: pytest.TempPathFactory, request: pytest.FixtureRequest) -> dict[str, Any]:
    from backend.app.core.config import settings
    from backend.app.services import raw_import_files_pg
    from backend.tests.e2e import _harness

    base = tmp_path_factory.mktemp("raw-file-tickets").resolve()
    mp = pytest.MonkeyPatch()
    mp.setattr(raw_import_files_pg, "DATA_DIR", base)
    request.addfinalizer(mp.undo)
    run = uuid4().hex[:12]
    out = _harness.run_async(lambda: _exercise(run, base))
    out["admin_email"] = settings.admin_email
    out["second_email"] = f"e2e-ticket-admin-{run}@example.com"
    return out


def test_the_link_downloads_the_file_without_a_bearer_header(exercised: dict[str, Any]) -> None:
    assert exercised["created"] == 200
    assert exercised["url"].startswith(f"/admin/data/files/{exercised['file_id']}/download?token=")
    assert exercised["download"] == (200, CONTENT)
    headers = exercised["download_headers"]
    assert headers["content-disposition"].startswith("attachment;")
    assert headers["cache-control"] == "private, no-store"
    assert headers["referrer-policy"] == "no-referrer"


def test_only_the_tickets_hash_is_stored_bound_to_its_admin_and_file(exercised: dict[str, Any]) -> None:
    stored = exercised["stored"]
    ticket = _ticket(exercised["url"])
    assert stored["ticket_hash"] == hashlib.sha256(ticket.encode()).hexdigest() != ticket
    assert stored["file_id"] == exercised["file_id"]
    assert stored["lifetime"].total_seconds() == 60


def test_a_ticket_works_once(exercised: dict[str, Any]) -> None:
    assert exercised["consumed"] is None
    assert exercised["second_use"] == UNKNOWN_FILE


def test_an_expired_misplaced_or_made_up_ticket_is_an_unknown_file(exercised: dict[str, Any]) -> None:
    assert exercised["expired"] == UNKNOWN_FILE
    assert exercised["at_another_file"] == UNKNOWN_FILE
    # Presented at another file's URL it is not used up.
    assert exercised["for_its_file_after"] == (200, b"another file\n")
    assert exercised["made_up"] == UNKNOWN_FILE
    assert exercised["not_a_uuid"] == UNKNOWN_FILE
    assert exercised["no_ticket"] == 422
    assert exercised["bearer_only"] == 422


def test_a_ticket_is_its_minters_and_only_while_they_may_download(exercised: dict[str, Any]) -> None:
    assert exercised["analyst_mints"] == 403
    assert exercised["second_admin"] == (200, CONTENT)
    assert exercised["logout"] == 204
    assert exercised["after_logout"] == UNKNOWN_FILE
    assert exercised["after_demotion"] == UNKNOWN_FILE
    assert exercised["after_deactivation"] == UNKNOWN_FILE


def test_the_download_is_audited_under_the_minters_name(exercised: dict[str, Any]) -> None:
    def callers(method: str) -> list[tuple[str, int]]:
        return [
            (row["user_email"], row["status_code"])
            for row in exercised["audit"]
            if row["method"] == method and row["status_code"] == 200
        ]

    admin, second = exercised["admin_email"], exercised["second_email"]
    # The file's two downloads, each under the name of the admin whose ticket it carried.
    assert callers("GET") == [(admin, 200), (second, 200)]
    assert {email for email, _status in callers("POST")} == {admin, second}


def test_no_ticket_reaches_the_audit_or_the_log(exercised: dict[str, Any]) -> None:
    tickets = exercised["tickets"]
    assert len(tickets) == 7
    for row in exercised["audit"]:
        assert all(ticket not in row["row_text"] for ticket in tickets), row["row_text"]
    assert exercised["log"], "no log record was captured"
    leaked = [text[:300] for text in exercised["log"] if any(ticket in text for ticket in tickets)]
    assert leaked == []
    # Every ticket of the file was used, or removed expired by a later mint.
    assert exercised["left"] == []
