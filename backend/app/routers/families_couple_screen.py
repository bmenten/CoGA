"""What the two partners of a carrier screen carry together (``couple_screen``)."""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.postgres import get_postgres_session
from ..dependencies import get_current_user
from ..schemas.couple_screen import CoupleScreenOut
from ..services.access_control import CurrentUser
from ..services.couple_screen import family_couple_screen
from ..services.family_metadata_context import build_family_metadata_context
from .query_params import AnalysisParam

router = APIRouter()


@router.get("/{family_id}/couple-screen", response_model=CoupleScreenOut)
async def get_family_couple_screen(
    family_id: str,
    project_id: str | None = None,
    analysis: AnalysisParam = None,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> CoupleScreenOut:
    """The genes that put the children of a carrier screen's couple at risk, over the small variants,
    SVs, Paraphase results and repeats together, those still to assess, and what was not read."""
    context = await build_family_metadata_context(
        session, family_identifier=family_id, user=user, project_id=project_id, analysis=analysis
    )
    return await family_couple_screen(session, context, user=user)
