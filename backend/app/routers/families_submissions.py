"""Handing a family's analysis over for sign-out: the preview of its gates, the submission and the
return (``services/signout_submissions.py``). The queue is ``GET /sign-out-queue``."""

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.postgres import get_postgres_session
from ..dependencies import get_current_user
from ..schemas import SignoutPreviewOut, SignoutReturnRequest, SignoutSubmissionRequest
from ..services.access_control import CurrentUser
from ..services.family_analysis_types import ANALYSIS_KEY_MAX_LENGTH
from ..services.signout_submission_mail import SignoutNotice, notify_signout_handover
from ..services.signout_submissions import Notify, preview_signout, return_submission, submit_for_signout

router = APIRouter()


def _by_mail(background_tasks: BackgroundTasks) -> Notify:
    """Tells the other party by mail, after the answer."""

    def notify(notice: SignoutNotice) -> None:
        background_tasks.add_task(notify_signout_handover, notice)

    return notify


@router.get("/{family_id}/report/sign-out-preview", response_model=SignoutPreviewOut)
async def preview_family_signout_endpoint(
    family_id: str,
    project_id: str | None = None,
    analysis_type: str | None = Query(default=None, max_length=ANALYSIS_KEY_MAX_LENGTH),
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> SignoutPreviewOut:
    """What a sign-out of the analysis would have its signer acknowledge now. It acknowledges
    nothing; 409 where the sign-out would be refused whatever is acknowledged."""
    return await preview_signout(
        session, family_id=family_id, user=user, project_id=project_id, analysis_type=analysis_type
    )


@router.post("/{family_id}/report/submission", status_code=204)
async def submit_family_for_signout_endpoint(
    family_id: str,
    payload: SignoutSubmissionRequest,
    background_tasks: BackgroundTasks,
    project_id: str | None = None,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> Response:
    """Hand an analysis over for sign-out."""
    await submit_for_signout(
        session,
        family_id=family_id,
        user=user,
        project_id=project_id,
        analysis_type=payload.analysis_type,
        notify=_by_mail(background_tasks),
    )
    return Response(status_code=204, background=background_tasks)


@router.post("/{family_id}/report/submission/return", status_code=204)
async def return_family_submission_endpoint(
    family_id: str,
    payload: SignoutReturnRequest,
    background_tasks: BackgroundTasks,
    project_id: str | None = None,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> Response:
    """Send a submitted analysis back with a reason: a supervisor's."""
    await return_submission(
        session,
        family_id=family_id,
        user=user,
        project_id=project_id,
        analysis_type=payload.analysis_type,
        reason=payload.reason,
        notify=_by_mail(background_tasks),
    )
    return Response(status_code=204, background=background_tasks)
