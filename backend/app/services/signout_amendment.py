"""The amendment of a signed analysis (REQ-TRACE-028): why it is signed out again.

A signed version is never changed. A sign-out of an analysis that has one makes a new version
that supersedes it, while the report in the EPD may already refer to the version before by its
report code. So the signer says why: the sign-out names the version it amends, a category
(``AmendmentCategory``) and a reason, frozen in the new record and on the clinical audit trail.
Without them, or when the analysis was signed again since the signer's dialog named its latest
version, it is refused (409) with the version it amends as it is now.

Each analysis of a family is signed out on its own, in the family's one series of versions: a
version amends the latest one of its own analysis, never another analysis's.
"""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas.signed_record import SnapshotAmendment
from ..schemas.traceability import ReportAmendment
from .report_code import report_code
from .signout_queries import latest_signout

AMENDMENT_GATE = "amendment"

_MESSAGE = (
    "This sign-out makes a new version that amends the analysis's signed one: give a category and "
    "the reason, which the EPD report's author reads beside what changed."
)
_NOTHING_TO_AMEND = "This analysis has no signed version to amend. Sign it out without an amendment."


async def confirm_amendment(
    session: AsyncSession, family_uuid: str, analysis: str | None, amendment: ReportAmendment | None
) -> SnapshotAmendment | None:
    """What the sign-out of ``analysis`` amends, as its record freezes it: None for the analysis's
    first. Called while the family's sign-out chain is locked, so the version it names is the
    latest when the new one is written."""
    signed = await latest_signout(session, family_uuid, analysis)
    if signed is None:
        if amendment is not None:
            raise HTTPException(status_code=422, detail=_NOTHING_TO_AMEND)
        return None
    code = report_code(signed["family_identifier"], signed["version"], signed["content_hash"])
    if amendment is None or amendment.version != signed["version"]:
        raise HTTPException(
            status_code=409,
            detail={
                "gate": AMENDMENT_GATE,
                "message": _MESSAGE,
                "amends": {
                    "version": signed["version"],
                    "report_code": code,
                    "signed_out_by": signed["signed_out_by"],
                    "signed_out_at": signed["signed_out_at"].isoformat(),
                },
                # The signer's dialog named an earlier version than the latest now.
                "changed": amendment is not None,
            },
        )
    return SnapshotAmendment(
        version=signed["version"], report_code=code, category=amendment.category, reason=amendment.reason
    )
