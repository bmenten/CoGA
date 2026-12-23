"""How deep each chromosome of a family's genomes was read (``chromosome_depth``)."""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.postgres import get_postgres_session
from ..dependencies import get_current_user
from ..schemas.chromosome_depth import FamilyChromosomeDepthOut
from ..services.access_control import CurrentUser
from ..services.chromosome_depth import family_chromosome_depth
from ..services.family_metadata_context import build_family_metadata_context

router = APIRouter()


@router.get("/{family_id}/qc/chromosome-depth", response_model=FamilyChromosomeDepthOut)
async def get_family_chromosome_depth(
    family_id: str,
    project_id: str | None = None,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> FamilyChromosomeDepthOut:
    """Per sample and whole-genome analysis: the mean depth of chromosomes 1 to 22, X and Y, and
    its ratio to the median of the autosomes. Shown without a verdict."""
    context = await build_family_metadata_context(
        session, family_identifier=family_id, user=user, project_id=project_id
    )
    return family_chromosome_depth(context)
