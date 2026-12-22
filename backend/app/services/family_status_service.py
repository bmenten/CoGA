"""Admin-managed family status catalogue and per-family workflow metadata.

The status catalogue is a small lookup table (``family_statuses``) that admins
curate from the admin dashboard. Individual families reference a status by UUID
(``families.status_id``) plus optional ``assigned_to`` / ``reviewed_by`` users,
all editable from the family-detail page by an analyst of the family's projects or
an admin (a reader is refused at the family checkpoint).

The case is assigned to, and recorded as reviewed by, someone who may work on it: an
active analyst of one of the family's projects, or an active administrator. The pickers
offer only them (``list_family_assignable_users``) and a save that names anyone else is
refused (422); a value the family already holds stays until it is changed, even when its
user has since become a reader.

The case also says what the family is in CoGA for (``family_purpose``): a patient, or a control,
an EQA case or training, which count in no recurrence.

Each save that changes a family's purpose, status, assignee or reviewer is on the family's clinical
audit trail (``family_case_set``) with the case before and after. A save names the version of the
case it was made from (``FamilyOut.case_version``), and one made from another is refused (409), so
that it never replaces what another save set since the page was read.

A save that assigns the case to someone the family did not already name there, other than the
user saving it, hands that assignment to the caller once it is committed (``on_assignment``):
the route e-mails the assignee (``family_assignment_mail.py``).
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from fastapi import HTTPException
from sqlalchemy import RowMapping, String, bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import canonical_uuid, require_uuid, uuid_list_bindparam, uuid_values
from ..schemas.families import FamilyPurpose, case_version
from ..schemas import (
    ApiId,
    FamilyMetadataUpdate,
    FamilyOut,
    FamilyStatusCreate,
    FamilyStatusOut,
    FamilyStatusUpdate,
    UserRefOut,
)
from .metadata_service import get_accessible_family_mapping, get_family_record
from .access_control import ANALYST, CHANGING_ROLES, READER, SUPERUSER_ROLES, CurrentUser
from .clinical_audit_service import audit_actor, record_clinical_event
from .family_purpose import PURPOSE_LABELS
from .family_assignment_mail import FamilyAssignment

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_DEFAULT_STATUS_COLOR = "#5b6b79"


def _normalize_color(color: str | None) -> str:
    candidate = (color or "").strip()
    if _HEX_COLOR_RE.match(candidate):
        return candidate.lower()
    return _DEFAULT_STATUS_COLOR


def _slugify_status(label: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", label.strip().lower()).strip("_")
    return slug or "status"


def _status_out_from_row(row: dict[str, Any]) -> FamilyStatusOut:
    return FamilyStatusOut(
        id=ApiId(str(row["id"])),
        key=row["key"],
        label=row["label"],
        description=row.get("description"),
        color=row["color"],
        sort_order=int(row["sort_order"]),
        is_active=bool(row["is_active"]),
    )


async def list_family_statuses(
    session: AsyncSession,
    *,
    include_inactive: bool = False,
) -> list[FamilyStatusOut]:
    where_clause = "" if include_inactive else "WHERE is_active"
    result = await session.execute(
        text(
            f"""
            SELECT id::text AS id, key, label, description, color, sort_order, is_active
            FROM family_statuses
            {where_clause}
            ORDER BY sort_order, lower(label)
            """
        )
    )
    return [_status_out_from_row(dict(row)) for row in result.mappings().all()]


async def _unique_status_key(session: AsyncSession, label: str) -> str:
    base = _slugify_status(label)
    candidate = base
    suffix = 2
    while True:
        existing = await session.execute(
            text("SELECT 1 FROM family_statuses WHERE key = :key"),
            {"key": candidate},
        )
        if existing.scalar_one_or_none() is None:
            return candidate
        candidate = f"{base}_{suffix}"
        suffix += 1


async def create_family_status(
    session: AsyncSession,
    *,
    payload: FamilyStatusCreate,
    user: CurrentUser,
) -> FamilyStatusOut:
    label = payload.label.strip()
    if not label:
        raise HTTPException(status_code=400, detail="Status label is required")
    key = await _unique_status_key(session, label)

    sort_order = payload.sort_order
    if sort_order is None:
        max_row = await session.execute(
            text("SELECT COALESCE(MAX(sort_order), 0) AS max_sort FROM family_statuses")
        )
        sort_order = int(max_row.scalar_one()) + 10

    now = datetime.now(timezone.utc)
    created_by = canonical_uuid(user.id)
    result = await session.execute(
        text(
            """
            INSERT INTO family_statuses (
                key, label, description, color, sort_order, is_active,
                created_by, created_at, updated_at
            )
            VALUES (
                :key, :label, :description, :color, :sort_order, TRUE,
                CAST(:created_by AS uuid), :created_at, :updated_at
            )
            RETURNING id::text AS id, key, label, description, color, sort_order, is_active
            """
        ),
        {
            "key": key,
            "label": label,
            "description": (payload.description or "").strip() or None,
            "color": _normalize_color(payload.color),
            "sort_order": int(sort_order),
            "created_by": created_by,
            "created_at": now,
            "updated_at": now,
        },
    )
    mapping = result.mappings().one()
    await session.commit()
    return _status_out_from_row(dict(mapping))


async def update_family_status(
    session: AsyncSession,
    *,
    key: str,
    payload: FamilyStatusUpdate,
) -> FamilyStatusOut:
    fields = payload.model_fields_set
    assignments: list[str] = ["updated_at = :updated_at"]
    params: dict[str, Any] = {"key": key, "updated_at": datetime.now(timezone.utc)}

    if "label" in fields and payload.label is not None:
        label = payload.label.strip()
        if not label:
            raise HTTPException(status_code=400, detail="Status label cannot be empty")
        assignments.append("label = :label")
        params["label"] = label
    if "description" in fields:
        assignments.append("description = :description")
        params["description"] = (payload.description or "").strip() or None
    if "color" in fields:
        assignments.append("color = :color")
        params["color"] = _normalize_color(payload.color)
    if "sort_order" in fields and payload.sort_order is not None:
        assignments.append("sort_order = :sort_order")
        params["sort_order"] = int(payload.sort_order)
    if "is_active" in fields and payload.is_active is not None:
        assignments.append("is_active = :is_active")
        params["is_active"] = bool(payload.is_active)

    result = await session.execute(
        text(
            f"""
            UPDATE family_statuses
            SET {", ".join(assignments)}
            WHERE key = :key
            RETURNING id::text AS id, key, label, description, color, sort_order, is_active
            """
        ),
        params,
    )
    mapping = result.mappings().one_or_none()
    if mapping is None:
        raise HTTPException(status_code=404, detail="Family status not found")
    await session.commit()
    return _status_out_from_row(dict(mapping))


async def delete_family_status(session: AsyncSession, *, key: str) -> None:
    # ON DELETE SET NULL on families.status_id clears the status from any family
    # that referenced it, so deleting is non-destructive to family rows.
    result = await session.execute(
        text("DELETE FROM family_statuses WHERE key = :key RETURNING id"),
        {"key": key},
    )
    if result.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="Family status not found")
    await session.commit()


def _user_ref(row: RowMapping) -> UserRefOut:
    return UserRefOut(
        id=row["id"],
        username=row["username"],
        email=row["email"],
        first_name=row.get("first_name") or "",
        last_name=row.get("last_name") or "",
    )


# The users a family's case may be assigned to, or recorded as reviewed by: every active
# superuser and administrator, and every active analyst of one of the family's projects whose
# role lets them change records. A viewer, and a reader of the projects, is not one of them: they
# read the family and change nothing.
_FAMILY_ASSIGNABLE_USERS = text(
    """
    SELECT u.id::text AS id, u.username, u.email, u.first_name, u.last_name
    FROM users u
    WHERE u.is_active
      AND (
          u.role IN :superuser_roles
          OR (
              u.role IN :changing_roles
              AND EXISTS (
                  SELECT 1
                  FROM project_users pu
                  WHERE pu.user_id = u.id
                    AND pu.access_level = :analyst
                    AND pu.project_id IN :project_ids
              )
          )
      )
    ORDER BY lower(u.first_name), lower(u.last_name), lower(u.username), u.id
    """
).bindparams(
    bindparam("superuser_roles", expanding=True, type_=String()),
    bindparam("changing_roles", expanding=True, type_=String()),
    uuid_list_bindparam("project_ids"),
)

# A user a save names for the case, with what decides whether they may be named: whether
# the account is active, its role, and its access level in each of the family's projects
# it is a member of.
_CANDIDATE_USER = text(
    """
    SELECT
        u.id::text AS id,
        u.username,
        u.email,
        u.first_name,
        u.last_name,
        u.is_active,
        u.role,
        ARRAY(
            SELECT DISTINCT pu.access_level
            FROM project_users pu
            WHERE pu.user_id = u.id
              AND pu.project_id IN :project_ids
        ) AS access_levels
    FROM users u
    WHERE u.id = CAST(:user_id AS uuid)
    """
).bindparams(uuid_list_bindparam("project_ids"))

# What the user a save names would be, per field, in the refusal.
_CASE_ROLE = {"assigned_to": "assigned this case", "reviewed_by": "recorded as this case's reviewer"}
_ELIGIBLE_USERS_HINT = (
    "Choose an analyst of one of the family's projects, a superuser or an administrator."
)


def _family_project_ids(family_row: Mapping[str, Any]) -> list[str]:
    return [str(project_id) for project_id in family_row.get("project_ids") or [] if project_id]


async def list_family_assignable_users(
    session: AsyncSession,
    *,
    family_id: str,
    user: CurrentUser,
) -> list[UserRefOut]:
    """The users the family's case may be assigned to or recorded as reviewed by: its pickers'
    list. Answered like the family itself: 404 for a family outside the user's projects."""
    family_row = await get_accessible_family_mapping(session, family_id, user)
    result = await session.execute(
        _FAMILY_ASSIGNABLE_USERS,
        {
            "superuser_roles": sorted(SUPERUSER_ROLES),
            "changing_roles": sorted(CHANGING_ROLES),
            "analyst": ANALYST,
            "project_ids": uuid_values(_family_project_ids(family_row)),
        },
    )
    return [_user_ref(row) for row in result.mappings().all()]


def _shown_name(row: RowMapping) -> str:
    name = f"{row.get('first_name') or ''} {row.get('last_name') or ''}".strip()
    return name or str(row.get("username") or row.get("email") or row["id"])


def _why_not_assignable(candidate: RowMapping) -> str | None:
    """Why this user may not be named for a family's case, or None when they may: an active
    superuser or administrator, or an active analyst of one of the family's projects whose role
    lets them change records."""
    if not candidate.get("is_active"):
        return "their account is not active"
    if candidate.get("role") in SUPERUSER_ROLES:
        return None
    if candidate.get("role") not in CHANGING_ROLES:
        return "their role is viewer"
    levels = set(candidate.get("access_levels") or [])
    if ANALYST in levels:
        return None
    if READER in levels:
        return "they are a reader in this family's projects"
    return "they are not a member of this family's projects"


async def _assignable_user(
    session: AsyncSession,
    family_row: Mapping[str, Any],
    *,
    field: str,
    user_id: str,
) -> tuple[str, RowMapping | None]:
    """The user a save names for the case's ``field`` (``assigned_to`` or ``reviewed_by``),
    refused unless the case may be theirs: 404 for an unknown user, 422 saying why for one
    who is not an active analyst of one of the family's projects or an active administrator.
    Returns their id, and their row when the family did not already name them there.

    The user the family already holds there is kept as it is: a save that leaves the field
    as it was is not refused because its user has since become a reader."""
    user_uuid = require_uuid(user_id, "Invalid user id")
    if user_uuid == canonical_uuid(family_row.get(f"{field}_id")):
        return user_uuid, None
    candidate = (
        await session.execute(
            _CANDIDATE_USER,
            {"user_id": user_uuid, "project_ids": uuid_values(_family_project_ids(family_row))},
        )
    ).mappings().first()
    if candidate is None:
        raise HTTPException(status_code=404, detail="User not found")
    problem = _why_not_assignable(candidate)
    if problem is not None:
        raise HTTPException(
            status_code=422,
            detail=f"{_shown_name(candidate)} cannot be {_CASE_ROLE[field]}: {problem}. {_ELIGIBLE_USERS_HINT}",
        )
    return str(candidate["id"]), candidate


async def _resolve_status_id(session: AsyncSession, status_key: str) -> str:
    result = await session.execute(
        text("SELECT id::text AS id FROM family_statuses WHERE key = :key"),
        {"key": status_key},
    )
    status_id = result.scalar_one_or_none()
    if status_id is None:
        raise HTTPException(status_code=404, detail=f"Unknown family status: {status_key}")
    return status_id


def _same_account(first: object, second: object) -> bool:
    return (canonical_uuid(first) or str(first)) == (canonical_uuid(second) or str(second))


def _newly_assigned(
    family_row: Mapping[str, Any], assignee: RowMapping | None, user: CurrentUser
) -> FamilyAssignment | None:
    """The assignment a save made, to be told to its assignee: None when it named no one new,
    or when the user saving it assigned the case to themselves."""
    if assignee is None:
        return None
    if _same_account(assignee["id"], user.id):
        return None
    assigned_by = f"{user.first_name} {user.last_name}".strip() or user.username or user.email
    return FamilyAssignment(
        family_id=str(family_row["family_id"]),
        assignee_email=str(assignee.get("email") or ""),
        assignee_name=_shown_name(assignee),
        assigned_by=assigned_by,
        assigned_at=datetime.now(timezone.utc),
    )


# The clinical audit event of a change of a family's case: its purpose, status, assignee or reviewer.
CASE_ACTION = "family_case_set"

CASE_CHANGED = (
    "The purpose, status, assignee or reviewer of this family was changed after you opened it; your "
    "change was not saved. Check the current values and make the change again."
)

# The fields of a save that set a part of the case.
_CASE_FIELDS = frozenset({"purpose", "status_key", "assigned_to", "reviewed_by"})

# Each part of the case in an audit event's summary: its name there, the entry of its recorded
# state (``_case_state``) that says which value or user it is, the entry the summary shows, and
# how an empty one reads.
_CASE_PARTS = (
    ("purpose", "Purpose", "key", "label", "none"),
    ("status", "Status", "key", "label", "none"),
    ("assigned_to", "Assigned to", "id", "username", "nobody"),
    ("reviewed_by", "Reviewed by", "id", "username", "nobody"),
)

# The family's row, held as the save's own UPDATE holds it: another save of the case waits for it,
# and so does a deleted status or account emptying one of the three columns. Unlike FOR UPDATE, it
# does not wait for the key-share lock that the insert of a row referencing the family takes: a
# writer that holds the family's audit-chain lock and then inserts its event would otherwise wait
# for this save, while this save waits for the chain.
_LOCK_FAMILY_ROW = text("SELECT 1 FROM families WHERE id = CAST(:family_uuid AS uuid) FOR NO KEY UPDATE")


def _case_state(family_row: Mapping[str, Any]) -> dict[str, dict[str, str] | None]:
    """The family's case as an audit event records it: the purpose and the status each by its
    key and label, the assignee and the reviewer each by their id and user name; None for one that
    is not set."""

    def person(field: str) -> dict[str, str] | None:
        if not family_row.get(f"{field}_id"):
            return None
        return {"id": str(family_row[f"{field}_id"]), "username": str(family_row[f"{field}_username"])}

    purpose: FamilyPurpose = family_row["purpose"]
    return {
        "purpose": {"key": purpose, "label": PURPOSE_LABELS[purpose]},
        "status": (
            {"key": str(family_row["status_key"]), "label": str(family_row["status_label"])}
            if family_row.get("status_key")
            else None
        ),
        "assigned_to": person("assigned_to"),
        "reviewed_by": person("reviewed_by"),
    }


async def _record_case_change(
    session: AsyncSession,
    *,
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    user: CurrentUser,
) -> None:
    """Record on the family's clinical audit trail the case as a save found it (``before``, the
    family's row) and as it left it (``after``), naming what changed: another purpose, status,
    assignee or reviewer. A save that left them all as they were records nothing, as an unchanged
    re-save of a review does not."""
    was, now = _case_state(before), _case_state(after)
    changes: list[str] = []
    for part, title, identity, shown, empty in _CASE_PARTS:
        old, new = was[part], now[part]
        if (old and old[identity]) != (new and new[identity]):
            changes.append(f"{title} {old[shown] if old else empty} → {new[shown] if new else empty}")
    if not changes:
        return
    await record_clinical_event(
        session,
        family_uuid=str(after["id"]),
        family_identifier=str(after["family_id"]),
        variant_id=None,
        actor=audit_actor(user),
        actor_id=user.id,
        action=CASE_ACTION,
        summary="; ".join(changes),
        before=was,
        after=now,
    )


async def update_family_metadata_for_user(
    session: AsyncSession,
    *,
    family_id: str,
    update: FamilyMetadataUpdate,
    user: CurrentUser,
    on_assignment: Callable[[FamilyAssignment], None] | None = None,
) -> FamilyOut:
    """Save the family's purpose, status, *Assigned to* and *Reviewed by*, and record the change on
    the family's clinical audit trail in the same transaction. A save made from another version of
    the case than the family holds (``case_version``: another save, or the removal of its status
    or of a user's account, changed it since it was read) is refused (409), whatever it names.
    Once the save is committed, an assignment to someone the family did not name there, other
    than ``user``, is handed to ``on_assignment``."""
    # 404 if the family is unknown or outside the user's projects; 403 for a reader. Decided
    # before the family's row is held, so a caller who may not change the family never waits.
    family_row = await get_accessible_family_mapping(session, family_id, user)
    fields = update.model_fields_set & _CASE_FIELDS
    if not fields:
        return await get_family_record(session, family_id, user)

    # One save of a family's case at a time: the row is held until the transaction ends, and the
    # case read under it is the one this save is compared with and recorded against.
    await session.execute(_LOCK_FAMILY_ROW, {"family_uuid": family_row["id"]})
    before = await get_accessible_family_mapping(session, family_id, user)
    if update.case_version != case_version(
        before["purpose"], before["status_key"], before["assigned_to_id"], before["reviewed_by_id"]
    ):
        raise HTTPException(status_code=409, detail=CASE_CHANGED)

    # Every field is checked before anything is written: a refused save changes nothing.
    values: dict[str, str | None] = {}
    assignee: RowMapping | None = None
    if "status_key" in fields:
        values["status_id"] = (
            await _resolve_status_id(session, update.status_key) if update.status_key else None
        )
    for field in ("assigned_to", "reviewed_by"):
        if field not in fields:
            continue
        named = getattr(update, field)
        values[f"{field}_id"] = None
        if named:
            values[f"{field}_id"], candidate = await _assignable_user(
                session, before, field=field, user_id=named
            )
            if field == "assigned_to":
                assignee = candidate

    assignments = [f"{column} = CAST(:{column} AS uuid)" for column in values]
    if "purpose" in fields:
        if update.purpose is None:
            raise HTTPException(status_code=422, detail="Every family has a purpose: it cannot be cleared.")
        assignments.append("purpose = :purpose")
        values["purpose"] = update.purpose
    await session.execute(
        text(f"UPDATE families SET {', '.join(assignments)} WHERE id = CAST(:family_uuid AS uuid)"),
        {"family_uuid": before["id"], **values},
    )
    after = await get_accessible_family_mapping(session, family_id, user)
    await _record_case_change(session, before=before, after=after, user=user)
    await session.commit()
    assignment = _newly_assigned(before, assignee, user)
    if assignment is not None and on_assignment is not None:
        on_assignment(assignment)

    return await get_family_record(session, family_id, user)
