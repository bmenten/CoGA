"""The gene panels requested for one of a family's analyses (``requested_panels``): set them, and read
which of its marked searches read them."""

from typing import Union

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.postgres import get_postgres_session
from ..dependencies import get_current_user
from ..schemas import FamilyOut
from ..schemas.families import RequestedPanelsUpdate
from ..schemas.signed_record_base import Unavailable
from ..schemas.signed_record_requested_panels import SnapshotRequestedPanels
from ..services.access_control import CurrentUser
from ..services.family_metadata_context import build_family_metadata_context
from ..services.marked_searches import marked_searches_record
from ..services.requested_panel_update import update_requested_panels_for_user
from ..services.signed_record_requested_panels import requested_panels_read
from .query_params import AnalysisParam

router = APIRouter()


@router.put("/{family_id}/requested-panels", response_model=FamilyOut)
async def update_family_requested_panels(
    family_id: str,
    update: RequestedPanelsUpdate,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> FamilyOut:
    return await update_requested_panels_for_user(session, family_id=family_id, update=update, user=user)


@router.get("/{family_id}/requested-panels", response_model=Union[Unavailable, SnapshotRequestedPanels])
async def get_family_requested_panels(
    family_id: str,
    project_id: str | None = None,
    analysis: AnalysisParam = None,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> SnapshotRequestedPanels | Unavailable:
    """The panels requested for the analysis as a sign-out would freeze them now: the marked searches
    that read each, and what they and the members' depth leave out of its genes."""
    context = await build_family_metadata_context(
        session, family_identifier=family_id, user=user, project_id=project_id, analysis=analysis
    )
    context.scope.require_named()
    return await requested_panels_read(session, context, await marked_searches_record(session, context))
