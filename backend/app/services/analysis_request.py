"""The laboratory's request each of a family's analyses answers (``family_analysis_requests``).

The clinical report in the EPD refers 1:1 to one analysis's signed record, and the laboratory
knows that analysis by its request number. A family may hold several analyses, each asked for on
a request of its own, so the number is the analysis's (its key; '' for a family that holds none),
never the family's. A package that names its request (``coga_package.CogaPackage.request_id``)
gives it to the analysis it imports; one that names none leaves the number the analysis has. An
analyst sets, corrects or clears it on the family page. Every change is a clinical audit event of
the analysis (``request_number_set``), so an analysis submitted for sign-out shows as changed by
it, and the signed record holds the number (``ReportSnapshotBody.request_id``).
"""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import FamilyOut
from ..schemas.families import AnalysisRequestUpdate
from .access_control import CurrentUser
from .clinical_audit_service import audit_actor, lock_clinical_audit_chain, record_clinical_event
from .family_analysis_types import family_analyses
from .family_package_records import analysis_label
from .metadata_service import get_accessible_family_mapping, get_family_record

REQUEST_ACTION = "request_number_set"
REQUEST_CHANGED = (
    "The request number of this analysis was changed after you opened it; your change was not saved. "
    "Check the current number and make the change again."
)

_REQUEST = text(
    """
    SELECT request_id FROM family_analysis_requests
    WHERE family_id = CAST(:family_uuid AS uuid) AND analysis = :analysis
    """
)
_SET_REQUEST = text(
    """
    INSERT INTO family_analysis_requests (family_id, analysis, request_id)
    VALUES (CAST(:family_uuid AS uuid), :analysis, :request_id)
    ON CONFLICT (family_id, analysis) DO UPDATE SET request_id = EXCLUDED.request_id
    """
)
_CLEAR_REQUEST = text(
    "DELETE FROM family_analysis_requests WHERE family_id = CAST(:family_uuid AS uuid) AND analysis = :analysis"
)


async def analysis_request(session: AsyncSession, family_uuid: str, analysis: str | None) -> str | None:
    """The request number of the family's analysis (None: a family that holds none)."""
    number: str | None = (
        await session.execute(_REQUEST, {"family_uuid": family_uuid, "analysis": analysis or ""})
    ).scalar_one_or_none()
    return number


async def set_analysis_request(
    session: AsyncSession,
    *,
    family_uuid: str,
    family_identifier: str,
    analysis: str | None,
    held: str | None,
    request_id: str | None,
    user: CurrentUser,
) -> None:
    """Give the analysis, whose number is ``held``, the number ``request_id`` (None: none), and
    record the change on the family's clinical audit trail; the same number changes and records
    nothing. The caller holds the family's audit chain since it read ``held``, and commits."""
    if request_id == held:
        return
    params = {"family_uuid": family_uuid, "analysis": analysis or ""}
    if request_id is None:
        await session.execute(_CLEAR_REQUEST, params)
    else:
        await session.execute(_SET_REQUEST, {**params, "request_id": request_id})
    label = analysis_label(analysis)
    await record_clinical_event(
        session,
        family_uuid=family_uuid,
        family_identifier=family_identifier,
        variant_id=None,
        actor=audit_actor(user),
        actor_id=user.id,
        action=REQUEST_ACTION,
        summary=f"Request number{f' of the {label}' if label else ''} {held or 'none'} → {request_id or 'none'}",
        before={"request_id": held},
        after={"request_id": request_id},
        metadata={"analysis": analysis or ""},
    )


async def take_package_request(
    session: AsyncSession,
    *,
    family_uuid: str,
    family_identifier: str,
    analysis: str | None,
    request_id: str | None,
    user: CurrentUser,
) -> None:
    """Give the analysis a package is imported for the request the package names, when it names
    one. Not committed: part of the package's registration."""
    if request_id is None:
        return
    await lock_clinical_audit_chain(session, family_identifier)
    await set_analysis_request(
        session,
        family_uuid=family_uuid,
        family_identifier=family_identifier,
        analysis=analysis,
        held=await analysis_request(session, family_uuid, analysis),
        request_id=request_id,
        user=user,
    )


async def update_analysis_request_for_user(
    session: AsyncSession, *, family_id: str, update: AnalysisRequestUpdate, user: CurrentUser
) -> FamilyOut:
    """Save the number of one of the family's analyses, which the save names (none: the family
    holds no analysis). Refused for an analysis the family does not hold (422), and when the
    number it was changed from is no longer the analysis's (409)."""
    family = await get_accessible_family_mapping(session, family_id, user)
    held_analyses = family_analyses(family["metadata"])
    if (update.analysis is None and held_analyses) or (update.analysis and update.analysis not in held_analyses):
        raise HTTPException(status_code=422, detail="Name one of the analyses the family holds.")
    identifier = str(family["family_id"])
    await lock_clinical_audit_chain(session, identifier)
    held = await analysis_request(session, family["id"], update.analysis)
    if held != update.replaces:
        raise HTTPException(status_code=409, detail=REQUEST_CHANGED)
    await set_analysis_request(
        session,
        family_uuid=family["id"],
        family_identifier=identifier,
        analysis=update.analysis,
        held=held,
        request_id=update.request_id,
        user=user,
    )
    await session.commit()
    return await get_family_record(session, family_id, user)
