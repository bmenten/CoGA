"""User account repository, authentication lookups, session revocation, and project memberships."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import describe_error
from ..core.config import settings
from ..core.sql import uuid_list_bindparam, uuid_values
from ..schemas import ApiId, UserRead
from .access_control import ANALYST, READER, CurrentUser, unique_strings

logger = logging.getLogger(__name__)

def organisation_sign_in_name() -> Literal["cas", "microsoft"]:
    """How an account bound to an object ID signs in: through the organisation's CAS
    server when that is the sign-in configured, else with Microsoft."""
    return "cas" if settings.cas_enabled else "microsoft"


def _user_read_from_mapping(mapping: dict[str, Any]) -> UserRead:
    return UserRead(
        id=ApiId(str(mapping["id"])),
        username=mapping["username"],
        email=mapping["email"],
        first_name=mapping.get("first_name") or "",
        last_name=mapping.get("last_name") or "",
        affiliation=mapping.get("affiliation") or "",
        sign_in=organisation_sign_in_name() if mapping.get("azure_object_id") else "password",
        is_active=bool(mapping["is_active"]),
        role=mapping["role"],
        projects=unique_strings(mapping.get("metadata_project_ids")),
        reader_projects=unique_strings(mapping.get("reader_project_ids")),
        created_at=mapping["created_at"],
        activated_at=mapping.get("activated_at"),
        archived_at=mapping.get("archived_at"),
    )

# The columns of a user read with the projects it can use (``_USER_PROJECT_ACCESS``): the
# account's own fields, and for a sign-in the password hash and when its sessions ended.
_USER_COLUMNS = """
                u.id::text AS id,
                u.username,
                u.role,
                u.email,
                u.first_name,
                u.last_name,
                u.affiliation,
                u.is_active,
                u.created_at,
                u.activated_at,
                u.archived_at,
                u.azure_object_id::text AS azure_object_id"""
_USER_SIGN_IN_COLUMNS = """u.hashed_password,
                u.sessions_ended_at"""
_USER_PROJECT_ACCESS = """COALESCE(
                    ARRAY_AGG(DISTINCT pu.project_id::text)
                    FILTER (WHERE pu.project_id IS NOT NULL),
                    '{}'::text[]
                ) AS metadata_project_ids,
                COALESCE(
                    ARRAY_AGG(DISTINCT pu.project_id::text)
                    FILTER (WHERE pu.project_id IS NOT NULL AND pu.access_level = 'reader'),
                    '{}'::text[]
                ) AS reader_project_ids
            FROM users u
            LEFT JOIN project_users pu ON pu.user_id = u.id"""


async def _fetch_user_mapping_by_email(session: AsyncSession, email: str) -> dict[str, Any] | None:
    result = await session.execute(
        text(
            f"""
            SELECT {_USER_COLUMNS}, {_USER_SIGN_IN_COLUMNS}, {_USER_PROJECT_ACCESS}
            WHERE u.email = :email
            GROUP BY u.id
            """
        ),
        {"email": email},
    )
    row = result.mappings().first()
    return dict(row) if row is not None else None


async def _fetch_user_mapping_by_id(session: AsyncSession, user_id: str) -> dict[str, Any] | None:
    result = await session.execute(
        text(
            f"""
            SELECT {_USER_COLUMNS}, {_USER_SIGN_IN_COLUMNS}, {_USER_PROJECT_ACCESS}
            WHERE u.id = CAST(:user_id AS uuid)
            GROUP BY u.id
            """
        ),
        {"user_id": user_id},
    )
    row = result.mappings().first()
    return dict(row) if row is not None else None


async def _fetch_all_user_mappings(session: AsyncSession) -> list[dict[str, Any]]:
    result = await session.execute(
        text(
            f"""
            SELECT {_USER_COLUMNS}, {_USER_PROJECT_ACCESS}
            GROUP BY u.id
            ORDER BY lower(u.email)
            """
        )
    )
    return [dict(row) for row in result.mappings().all()]


async def get_current_user_by_email(session: AsyncSession, email: str) -> CurrentUser | None:
    mapping = await _fetch_user_mapping_by_email(session, email)
    return _current_user_from_mapping(mapping) if mapping is not None else None


async def get_current_user_by_id(session: AsyncSession, user_id: str) -> CurrentUser | None:
    """The account with this id and its projects, or None: how a record keeps its user (an
    import job's requester), as an e-mail address or a user name may change."""
    mapping = await _fetch_user_mapping_by_id(session, user_id)
    return _current_user_from_mapping(mapping) if mapping is not None else None


def _current_user_from_mapping(mapping: dict[str, Any]) -> CurrentUser:
    metadata_project_ids = unique_strings(mapping.get("metadata_project_ids"))
    return CurrentUser(
        id=str(mapping["id"]),
        username=mapping["username"],
        email=mapping["email"],
        first_name=mapping.get("first_name") or "",
        last_name=mapping.get("last_name") or "",
        affiliation=mapping.get("affiliation") or "",
        azure_object_id=mapping.get("azure_object_id"),
        is_active=bool(mapping["is_active"]),
        role=mapping["role"],
        projects=metadata_project_ids,
        metadata_project_ids=metadata_project_ids,
        reader_project_ids=unique_strings(mapping.get("reader_project_ids")),
        created_at=mapping["created_at"],
        activated_at=mapping.get("activated_at"),
        archived_at=mapping.get("archived_at"),
        sessions_ended_at=mapping.get("sessions_ended_at"),
    )


async def get_auth_user_mapping_by_email(
    session: AsyncSession,
    email: str,
) -> dict[str, Any] | None:
    return await _fetch_user_mapping_by_email(session, email)


async def end_account_sessions(
    session: AsyncSession, *, user_id: str, token_issued_at: float | None = None
) -> datetime:
    """End every session of the account: from now on ``get_current_user`` refuses each token
    issued to it before now, on every device, CoGA's own and Microsoft's alike. A sign-in after
    it starts a new session. Returns when the sessions ended.

    The time is this server's clock, as the issue time of CoGA's own tokens is, and at least
    just after ``token_issued_at``, the issue time of the token the logout was made with, so
    that token is refused too: a Microsoft token's is the latest its date allows, which can be
    a little after now. It never moves back, should another instance's clock have run ahead
    when it was last set.
    """
    ended = datetime.now(timezone.utc)
    if token_issued_at is not None:
        ended = max(ended, datetime.fromtimestamp(token_issued_at, timezone.utc) + timedelta(microseconds=1))
    result = await session.execute(
        text(
            "UPDATE users SET sessions_ended_at = GREATEST(sessions_ended_at, :ended) "
            "WHERE id = CAST(:user_id AS uuid) "
            "RETURNING sessions_ended_at"
        ),
        {"ended": ended, "user_id": user_id},
    )
    stored = result.scalar_one()
    await session.commit()
    return stored


async def create_user_account(
    session: AsyncSession,
    *,
    email: str,
    hashed_password: str,
    first_name: str,
    last_name: str,
    affiliation: str,
) -> UserRead | None:
    existing = await session.execute(
        text("SELECT id FROM users WHERE email = :email"),
        {"email": email},
    )
    if existing.scalar_one_or_none() is not None:
        # Return None rather than raising a distinct "already registered" error:
        # the signup handler deliberately renders an identical response for new
        # and existing emails so the endpoint cannot enumerate accounts. Skipping
        # the insert + admin notification is the only difference, and it is not
        # observable by the client.
        return None

    created = await session.execute(
        text(
            """
            INSERT INTO users (
                username,
                hashed_password,
                role,
                email,
                first_name,
                last_name,
                affiliation,
                is_active,
                metadata,
                created_at,
                activated_at
            )
            VALUES (
                :username,
                :hashed_password,
                'viewer',
                :email,
                :first_name,
                :last_name,
                :affiliation,
                false,
                '{}'::jsonb,
                :created_at,
                NULL
            )
            RETURNING id::text
            """
        ),
        {
            "username": email,
            "hashed_password": hashed_password,
            "email": email,
            "first_name": first_name,
            "last_name": last_name,
            "affiliation": affiliation,
            "created_at": datetime.now(timezone.utc),
        },
    )
    user_id = str(created.scalar_one())
    await session.commit()
    mapping = await _fetch_user_mapping_by_id(session, user_id)
    if mapping is None:
        raise HTTPException(status_code=500, detail="Failed to create user")
    return _user_read_from_mapping(mapping)


async def list_user_accounts(session: AsyncSession) -> list[UserRead]:
    return [_user_read_from_mapping(mapping) for mapping in await _fetch_all_user_mappings(session)]


async def get_user_account_mapping(session: AsyncSession, user_id: str) -> dict[str, Any] | None:
    """One account's row as the account list reads it, or None."""
    return await _fetch_user_mapping_by_id(session, user_id)


# An archived account is inactive (users_archived_inactive_check): it is restored first.
ARCHIVED_ACTIVATION_DETAIL = (
    "This account is archived: restore it from the archive before activating it."
)
# Only an account that was never active is deleted: any other has done or been named in what
# the records keep, and is archived instead.
NOT_WAITING_DELETE_DETAIL = (
    "Only an account that was never activated can be deleted. Archive this one instead."
)
KEPT_RECORDS_DELETE_DETAIL = (
    "CoGA keeps records that name this account, so it cannot be deleted. Archive it instead."
)


# A reader project the account is not a member of: the project side's rule, seen from the account.
READER_PROJECT_NOT_MEMBER_DETAIL = (
    "A reader project must be one of the account's projects: add it to its projects too"
)


async def _lock_project_memberships(session: AsyncSession) -> None:
    """Hold the lock every writer of ``project_users`` takes before it reads the memberships it
    replaces, until its transaction ends.

    The memberships are written from two sides: a project's (its members, on *Projects &
    access*) and an account's (its projects, on *Users*). Each side replaces a whole list, so
    without the lock a save from one side could land between the other's read and its write,
    and an account's audit row would record as replaced memberships that were not the ones
    there. Both are rare administrator changes: one lock for all of them costs nothing.
    """
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
        {"k": "project-memberships"},
    )


async def _account_project_access(
    session: AsyncSession,
    *,
    user_id: str,
    project_ids: list[str] | None,
    reader_project_ids: list[str] | None,
) -> tuple[dict[str, str], dict[str, str]]:
    """The account's project memberships now and as the change asks them, each as
    ``{project id: access level}``, refused before any write when the change names a project
    that does not exist (404) or a reader project that is not one of the account's (400).

    The memberships are read under ``_lock_project_memberships``, so they are the ones the
    change replaces."""
    rows = await session.execute(
        text(
            "SELECT project_id::text AS project_id, access_level FROM project_users "
            "WHERE user_id = CAST(:user_id AS uuid)"
        ),
        {"user_id": user_id},
    )
    was = {str(row.project_id): str(row.access_level) for row in rows}
    projects = list(dict.fromkeys(project_ids)) if project_ids is not None else list(was)
    # A project that does not exist is not found, whichever list names it.
    named = list(dict.fromkeys([*(project_ids or []), *(reader_project_ids or [])]))
    if named:
        found = await session.execute(
            text("SELECT id::text AS id FROM projects WHERE id IN :project_ids").bindparams(
                uuid_list_bindparam("project_ids")
            ),
            {"project_ids": uuid_values(named)},
        )
        if len({str(row.id) for row in found}) != len(named):
            raise HTTPException(status_code=404, detail="Project not found")
    if reader_project_ids is not None:
        readers = set(reader_project_ids)
        if not readers <= set(projects):
            raise HTTPException(status_code=400, detail=READER_PROJECT_NOT_MEMBER_DETAIL)
    else:
        # Without a reader list, each project the account stays in keeps its level.
        readers = {project_id for project_id in projects if was.get(project_id) == READER}
    return was, {project_id: READER if project_id in readers else ANALYST for project_id in projects}


async def _write_account_project_access(
    session: AsyncSession,
    *,
    user_id: str,
    was: dict[str, str],
    now: dict[str, str],
) -> dict[str, dict[str, Any]]:
    """Make ``now`` the account's memberships, and say what changed as the account change
    records it: its ``project_ids`` and its ``reader_project_ids``, each from and to."""
    if now == was:
        return {}
    gone = [project_id for project_id in was if project_id not in now]
    if gone:
        await session.execute(
            text(
                "DELETE FROM project_users WHERE user_id = CAST(:user_id AS uuid) "
                "AND project_id IN :project_ids"
            ).bindparams(uuid_list_bindparam("project_ids")),
            {"user_id": user_id, "project_ids": uuid_values(gone)},
        )
    for project_id, level in now.items():
        if was.get(project_id) == level:
            continue
        await session.execute(
            text(
                """
                INSERT INTO project_users (project_id, user_id, access_level)
                VALUES (CAST(:project_id AS uuid), CAST(:user_id AS uuid), :access_level)
                ON CONFLICT (project_id, user_id) DO UPDATE SET access_level = EXCLUDED.access_level
                """
            ),
            {"project_id": project_id, "user_id": user_id, "access_level": level},
        )
    changes: dict[str, dict[str, Any]] = {}
    if set(was) != set(now):
        changes["project_ids"] = {"from": sorted(was), "to": sorted(now)}
    was_readers = sorted(project_id for project_id, level in was.items() if level == READER)
    now_readers = sorted(project_id for project_id, level in now.items() if level == READER)
    if was_readers != now_readers:
        changes["reader_project_ids"] = {"from": was_readers, "to": now_readers}
    return changes


async def update_user_account(
    session: AsyncSession,
    *,
    user_id: str,
    is_active: bool | None,
    role: str | None = None,
    archived: bool | None = None,
    project_ids: list[str] | None = None,
    reader_project_ids: list[str] | None = None,
) -> tuple[UserRead, dict[str, dict[str, Any]]]:
    """Set an account's activation, its global role, whether it is archived, and its
    projects with its level in each.

    Archiving deactivates the account; an archived account is restored before it is
    activated again (409 otherwise). The first activation records when (``activated_at``),
    which ends the account's wait for approval. ``project_ids``, given, are the account's
    projects from now on; ``reader_project_ids`` those among them where it is a reader (see
    ``UserUpdate``). All of it is written in one transaction, or nothing is.

    Returns the account and what changed, each field as ``{"from": ..., "to": ...}``: the
    request audit records it (``request_meta.account_change``). The row is locked while it is
    read and changed, and the memberships with ``_lock_project_memberships``, so the "from" is
    the value the change replaced.
    """
    sets_projects = project_ids is not None or reader_project_ids is not None
    if sets_projects:
        # Before the account's row: a project's save holds this lock while its insert waits
        # for the rows of its members' accounts.
        await _lock_project_memberships(session)
    current = (
        await session.execute(
            text(
                "SELECT role, is_active, activated_at, archived_at FROM users "
                "WHERE id = CAST(:user_id AS uuid) FOR UPDATE"
            ),
            {"user_id": user_id},
        )
    ).mappings().first()
    if current is None:
        raise HTTPException(status_code=404, detail="User not found")

    was_archived = current["archived_at"] is not None
    to_archived = was_archived if archived is None else archived
    to_active = bool(current["is_active"]) if is_active is None else is_active
    if to_archived and not was_archived:
        to_active = False
    if to_active and to_archived:
        await session.rollback()
        raise HTTPException(status_code=409, detail=ARCHIVED_ACTIVATION_DETAIL)

    access: tuple[dict[str, str], dict[str, str]] | None = None
    if sets_projects:
        try:
            access = await _account_project_access(
                session,
                user_id=user_id,
                project_ids=project_ids,
                reader_project_ids=reader_project_ids,
            )
        except HTTPException:
            await session.rollback()
            raise

    changes: dict[str, dict[str, Any]] = {}
    if to_active != bool(current["is_active"]):
        changes["is_active"] = {"from": bool(current["is_active"]), "to": to_active}
    if role is not None and role != current["role"]:
        changes["role"] = {"from": current["role"], "to": role}
    if to_archived != was_archived:
        changes["archived"] = {"from": was_archived, "to": to_archived}
    if access is not None:
        was, now = access
        changes |= await _write_account_project_access(session, user_id=user_id, was=was, now=now)
    if {"is_active", "role", "archived"} & changes.keys():
        await session.execute(
            text(
                """
                UPDATE users
                SET is_active = :is_active,
                    role = :role,
                    activated_at = CASE
                        WHEN :is_active THEN COALESCE(activated_at, timezone('utc', now()))
                        ELSE activated_at
                    END,
                    archived_at = CASE
                        WHEN NOT :archived THEN NULL
                        ELSE COALESCE(archived_at, timezone('utc', now()))
                    END
                WHERE id = CAST(:user_id AS uuid)
                """
            ),
            {
                "user_id": user_id,
                "is_active": to_active,
                "role": changes.get("role", {}).get("to", current["role"]),
                "archived": to_archived,
            },
        )
    await session.commit()

    updated_mapping = await _fetch_user_mapping_by_id(session, user_id)
    if updated_mapping is None:
        raise HTTPException(status_code=404, detail="User not found")
    return _user_read_from_mapping(updated_mapping), changes


async def delete_waiting_user_account(session: AsyncSession, *, user_id: str) -> dict[str, Any]:
    """Delete an account that was never active: a sign-up or a first CAS sign-in an
    administrator does not approve.

    An account that is or was active is refused (409): it is archived instead, so that every
    record naming it still does. A deletion the database refuses, for a record that names the
    account, is refused the same way. Returns what the request audit records of the account
    (``request_meta.account_change``): its row is gone once this returns.
    """
    row = (
        await session.execute(
            text(
                """
                SELECT id::text AS id, email, username, first_name, last_name, affiliation,
                       is_active, activated_at, archived_at, created_at,
                       azure_object_id IS NOT NULL AS organisation_account
                FROM users
                WHERE id = CAST(:user_id AS uuid)
                FOR UPDATE
                """
            ),
            {"user_id": user_id},
        )
    ).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="User not found")
    if row["is_active"] or row["activated_at"] is not None:
        await session.rollback()
        raise HTTPException(status_code=409, detail=NOT_WAITING_DELETE_DETAIL)
    try:
        async with session.begin_nested():
            await session.execute(
                text("DELETE FROM users WHERE id = CAST(:user_id AS uuid)"),
                {"user_id": user_id},
            )
    except DBAPIError as exc:
        await session.rollback()
        logger.warning("account %s not deleted: %s", row["id"], describe_error(exc))
        raise HTTPException(status_code=409, detail=KEPT_RECORDS_DELETE_DETAIL) from exc
    await session.commit()
    return {
        "user_id": row["id"],
        "email": row["email"],
        "deleted": True,
        "username": row["username"],
        "name": f"{row['first_name'] or ''} {row['last_name'] or ''}".strip(),
        "affiliation": row["affiliation"] or "",
        "sign_in": organisation_sign_in_name() if row["organisation_account"] else "password",
        "created_at": row["created_at"].isoformat() if row["created_at"] else None,
        "archived": row["archived_at"] is not None,
    }
