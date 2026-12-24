"""The rows of ``signout_submissions``: the analyses handed over for sign-out, each keyed by the
family and the analysis's key ('' for a family that holds none). ``signout_submissions`` hands
them over and sends them back; a sign-out removes its own (``close_submission``)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import SignoutConcernOut, SignoutQueueItemOut, SignoutSubmissionOut
from .family_status_service import CASE_ACTION

SUBMITTED_ACTION = "signout_submitted"
RETURNED_ACTION = "signout_returned"
# The events of a family's clinical audit trail that change nothing of an analysis, but for a case
# change that gives the family another purpose, which its signed record states.
_NOT_A_CHANGE = [CASE_ACTION, "sign_out", SUBMITTED_ACTION, RETURNED_ACTION]

# A submission changed when the trail holds a later event of its analysis, or of none (it names none,
# or ''): a review, a pair, a gene panel applied, the pedigree, a phenotype, the family's purpose, the
# annotation manifest. One of a family that held no analysis is of the whole family: any later event
# is its.
_SELECT = """
    SELECT f.family_id, NULLIF(s.analysis, '') AS analysis_type, s.submitted_by, s.submitted_at,
           s.concerns, s.returned_by, s.returned_at, s.return_reason,
           (
               SELECT max(e.created_at)
               FROM clinical_audit_events e
               WHERE e.family_id = s.family_id AND e.created_at > s.submitted_at
                 AND (e.action <> ALL(CAST(:not_a_change AS text[]))
                      OR e.before->'purpose' IS DISTINCT FROM e.after->'purpose')
                 AND s.analysis IN ('', COALESCE(NULLIF(e.metadata->>'analysis', ''), s.analysis))
           ) AS changed_at
    FROM signout_submissions s
    JOIN families f ON f.id = s.family_id
"""

_OF_FAMILY = text(f"{_SELECT} WHERE s.family_id = CAST(:family AS uuid) ORDER BY s.analysis")

_VISIBLE = text(
    f"""{_SELECT}
    WHERE CAST(:projects AS uuid[]) IS NULL
       OR EXISTS (
           SELECT 1 FROM family_projects fp
           WHERE fp.family_id = s.family_id AND fp.project_id = ANY(CAST(:projects AS uuid[]))
       )
    ORDER BY s.submitted_at, f.family_id, s.analysis
    """
)

_SUBMIT = text(
    """
    INSERT INTO signout_submissions
        (family_id, analysis, submitted_by, submitted_by_id, submitted_at, concerns)
    VALUES (CAST(:family AS uuid), :analysis, :actor, CAST(:actor_id AS uuid), :at, CAST(:concerns AS jsonb))
    ON CONFLICT (family_id, analysis) DO UPDATE
    SET submitted_by = EXCLUDED.submitted_by, submitted_by_id = EXCLUDED.submitted_by_id,
        submitted_at = EXCLUDED.submitted_at, concerns = EXCLUDED.concerns,
        returned_by = NULL, returned_at = NULL, return_reason = NULL
    """
)

_RETURN = text(
    """
    UPDATE signout_submissions
    SET returned_by = :actor, returned_at = :at, return_reason = :reason
    WHERE family_id = CAST(:family AS uuid) AND analysis = :analysis AND returned_at IS NULL
    RETURNING submitted_by_id::text AS submitted_by_id
    """
)

_CLOSE = text("DELETE FROM signout_submissions WHERE family_id = CAST(:family AS uuid) AND analysis = :analysis")


async def family_submissions(session: AsyncSession, family_uuid: str) -> list[SignoutSubmissionOut]:
    """The family's analyses handed over for sign-out and not signed since, in key order."""
    rows = await session.execute(_OF_FAMILY, {"family": family_uuid, "not_a_change": _NOT_A_CHANGE})
    return [SignoutSubmissionOut.model_validate(dict(row)) for row in rows.mappings().all()]


async def visible_submissions(session: AsyncSession, project_ids: Sequence[Any] | None) -> list[SignoutQueueItemOut]:
    """The submissions of the families in ``project_ids`` (None: every family), the longest
    waiting first."""
    rows = await session.execute(_VISIBLE, {"projects": project_ids, "not_a_change": _NOT_A_CHANGE})
    return [SignoutQueueItemOut.model_validate(dict(row)) for row in rows.mappings().all()]


async def write_submission(
    session: AsyncSession,
    family_uuid: str,
    analysis: str | None,
    *,
    actor: str,
    actor_id: str,
    at: datetime,
    concerns: Sequence[SignoutConcernOut],
) -> None:
    """Hands an analysis over, in place of an earlier submission or return of it."""
    await session.execute(
        _SUBMIT,
        {
            "family": family_uuid,
            "analysis": analysis or "",
            "actor": actor,
            "actor_id": actor_id,
            "at": at,
            "concerns": json.dumps([concern.model_dump(mode="json") for concern in concerns]),
        },
    )


async def write_return(
    session: AsyncSession, family_uuid: str, analysis: str | None, *, actor: str, at: datetime, reason: str
) -> Row[Any] | None:
    """Sends an analysis back: the account that submitted it (``submitted_by_id``, None once it is
    deleted), or None when the analysis was not waiting."""
    returned = await session.execute(
        _RETURN, {"family": family_uuid, "analysis": analysis or "", "actor": actor, "at": at, "reason": reason}
    )
    return returned.first()


async def close_submission(session: AsyncSession, family_uuid: str, analysis: str | None) -> None:
    """Takes a signed analysis off the queue, in the sign-out's own transaction."""
    await session.execute(_CLOSE, {"family": family_uuid, "analysis": analysis or ""})
