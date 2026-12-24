"""Handing an analysis over for sign-out (REQ-TRACE-023).

An analyst submits an analysis once its report is ready; a supervisor signs it out or sends it
back with a reason. Submitting is optional: a supervisor signs an analysis out without it too
(the owner's decision of 2026-12-22). Before submitting, the analyst reads what the sign-out
would have its signer acknowledge now: the sign-out's own gates over the same report
(``read_signable_report``, ``build_signout_gate_context``), so what no acknowledgement lets
through refuses the submission as well. Reading it acknowledges nothing: it carries no
fingerprint, and the sign-out evaluates every gate again.

A submission stays in the queue when the analysis changes afterwards, marked with when it last
did. A submission and a return are each an event on the family's clinical audit trail, in the
same transaction, and are mailed to the other party (``signout_submission_mail``).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import uuid_values
from ..schemas import SignoutConcernOut, SignoutPreviewOut, SignoutQueueOut
from ..schemas.signed_record import ReportSnapshotBody
from .access_control import CurrentUser, has_superuser_rights, require_sign_out_authority, user_metadata_project_ids
from .clinical_audit_service import audit_actor, record_clinical_event
from .family_lock_order import share_family_row
from .family_metadata_context import FamilyMetadataContext, build_family_metadata_context
from .family_package_records import analysis_label
from .report_signout_service import read_signable_report
from .signout_audit_event import on_the_trail
from .signout_gate_messages import build_signout_gate_context
from .signout_gates import QC_GATE, UNREVIEWED_GATE
from .signout_indications import complete_pgt_analysis
from .signout_submission_mail import SignoutNotice
from .signout_submission_pg import (
    RETURNED_ACTION,
    SUBMITTED_ACTION,
    visible_submissions,
    write_return,
    write_submission,
)

_NOT_WAITING = "This analysis does not wait for sign-out: it was signed out, sent back, or never submitted."

# The account a hand-over is told to: the family's reviewer, or who submitted the analysis.
_REVIEWER = text(
    """
    SELECT u.id::text AS id, u.email, u.username, u.first_name, u.last_name
    FROM families f JOIN users u ON u.id = f.reviewed_by_id
    WHERE f.id = CAST(:id AS uuid) AND u.is_active
    """
)
_SUBMITTER = text(
    """
    SELECT u.id::text AS id, u.email, u.username, u.first_name, u.last_name
    FROM users u
    WHERE u.id = CAST(:id AS uuid) AND u.is_active
    """
)

Notify = Callable[[SignoutNotice], None]


def signout_concerns(body: ReportSnapshotBody) -> list[SignoutConcernOut]:
    """Each gate a sign-out of ``body`` has its signer acknowledge, in the sign-out's order."""
    context = build_signout_gate_context(body)
    # The Sample QC's message names no check, that of the unfinished reviews no finding.
    checks = [*context.qc_failed, *context.qc_unverifiable, *context.nipt_failed, *context.cnipt_concerns]
    return [
        SignoutConcernOut.model_validate(
            {
                "gate": gate.spec.gate,
                "message": gate.refusal_detail["message"],
                "details": checks if gate.spec.gate == QC_GATE else [],
                "findings": body.unreviewed_findings if gate.spec.gate == UNREVIEWED_GATE else [],
            }
        )
        for gate in context.gate_inputs
        if gate.gated
    ]


async def preview_signout(
    session: AsyncSession, *, family_id: str, user: CurrentUser, project_id: str | None, analysis_type: str | None
) -> SignoutPreviewOut:
    """What a sign-out of the analysis would have its signer acknowledge now; refused (409) where
    the sign-out would be, whatever is acknowledged."""
    context = await build_family_metadata_context(
        session, family_identifier=family_id, user=user, project_id=project_id
    )
    return await _preview(session, context, user=user, project_id=project_id, analysis_type=analysis_type)


async def _preview(
    session: AsyncSession,
    context: FamilyMetadataContext,
    *,
    user: CurrentUser,
    project_id: str | None,
    analysis_type: str | None,
) -> SignoutPreviewOut:
    body = await read_signable_report(
        session, context, family_id=context.family_id, user=user, project_id=project_id, analysis_type=analysis_type
    )
    complete_pgt_analysis(body.pgt_analysis)
    return SignoutPreviewOut(analysis_type=body.analysis_type, concerns=signout_concerns(body))


async def _hand_over(
    session: AsyncSession,
    context: FamilyMetadataContext,
    user: CurrentUser,
    *,
    action: str,
    analysis: str | None,
    at: datetime,
    done: str,
    after: dict[str, Any],
    told: RowMapping | None,
    notify: Notify,
) -> None:
    """Records a submission or a return on the family's clinical audit trail, commits it, and
    tells ``told`` by mail unless they did it themselves."""
    actor = audit_actor(user)
    await record_clinical_event(
        session,
        family_uuid=context.family_uuid,
        family_identifier=context.family_id,
        variant_id=None,
        actor=actor,
        actor_id=user.id,
        action=action,
        summary=f"Report{f' of the {analysis_label(analysis) or analysis}' if analysis else ''} {done}",
        after={"analysis_type": analysis, **after},
    )
    await session.commit()
    if told is not None and told["id"] != user.id:
        notify(
            SignoutNotice(
                returned=action == RETURNED_ACTION,
                family_id=context.family_id,
                analysis=analysis,
                actor=actor,
                at=at,
                email=told["email"],
                name=f"{told['first_name']} {told['last_name']}".strip() or told["username"],
            )
        )


async def submit_for_signout(
    session: AsyncSession,
    *,
    family_id: str,
    user: CurrentUser,
    project_id: str | None,
    analysis_type: str | None,
    notify: Notify,
) -> None:
    """Hands an analysis over for sign-out, with what its sign-out would have to acknowledge.
    Tells the family's reviewer, when it names one."""
    # Before the report is read: whatever changes from here on is a change since the submission.
    at = datetime.now(timezone.utc)
    context = await build_family_metadata_context(
        session, family_identifier=family_id, user=user, project_id=project_id
    )
    preview = await _preview(session, context, user=user, project_id=project_id, analysis_type=analysis_type)
    concerns = preview.concerns
    await share_family_row(session, context.family_uuid)
    await write_submission(
        session,
        context.family_uuid,
        preview.analysis_type,
        actor=audit_actor(user),
        actor_id=user.id,
        at=at,
        concerns=concerns,
    )
    reviewer = (await session.execute(_REVIEWER, {"id": context.family_uuid})).mappings().first()
    await _hand_over(
        session,
        context,
        user,
        action=SUBMITTED_ACTION,
        analysis=preview.analysis_type,
        at=at,
        done=f"submitted for sign-out, to acknowledge: {', '.join(concern.gate for concern in concerns) or 'nothing'}",
        after={
            "concerns": [
                {**stored, "findings": [on_the_trail(finding) for finding in stored["findings"]]}
                for stored in (concern.model_dump(mode="json") for concern in concerns)
            ]
        },
        told=reviewer,
        notify=notify,
    )


async def return_submission(
    session: AsyncSession,
    *,
    family_id: str,
    user: CurrentUser,
    project_id: str | None,
    analysis_type: str | None,
    reason: str,
    notify: Notify,
) -> None:
    """Sends a submitted analysis back with a reason: a supervisor's, as the sign-out is. Tells
    who submitted it."""
    context = await build_family_metadata_context(
        session, family_identifier=family_id, user=user, project_id=project_id
    )
    require_sign_out_authority(user)
    stated = reason.strip()
    if not stated:
        raise HTTPException(status_code=422, detail="A reason is required to send an analysis back.")
    at = datetime.now(timezone.utc)
    await share_family_row(session, context.family_uuid)
    returned = await write_return(
        session, context.family_uuid, analysis_type, actor=audit_actor(user), at=at, reason=stated
    )
    if returned is None:
        raise HTTPException(status_code=409, detail=_NOT_WAITING)
    submitter = (await session.execute(_SUBMITTER, {"id": returned.submitted_by_id})).mappings().first()
    await _hand_over(
        session,
        context,
        user,
        action=RETURNED_ACTION,
        analysis=analysis_type,
        at=at,
        done=f"sent back before sign-out: {stated}",
        after={"reason": stated},
        told=submitter,
        notify=notify,
    )


async def signout_queue(session: AsyncSession, user: CurrentUser) -> SignoutQueueOut:
    """What waits for sign-out, or was sent back, in the families the user can see. It evaluates
    no gate: each entry holds the concerns of its submission."""
    projects = None if has_superuser_rights(user) else uuid_values(user_metadata_project_ids(user))
    return SignoutQueueOut(items=await visible_submissions(session, projects))
