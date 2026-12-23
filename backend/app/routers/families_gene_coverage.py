"""How deep a family's members were read over the genes of a panel (``gene_coverage``)."""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.postgres import get_postgres_session
from ..dependencies import get_current_user
from ..schemas.gene_coverage import FamilyGeneCoverageOut
from ..services.access_control import CurrentUser
from ..services.family_metadata_context import build_family_metadata_context
from ..services.gene_coverage import family_gene_coverage
from .query_params import AnalysisParam

router = APIRouter()


@router.get("/{family_id}/gene-coverage", response_model=FamilyGeneCoverageOut)
async def get_family_gene_coverage(
    family_id: str,
    project_id: str | None = None,
    analysis: AnalysisParam = None,
    panel_id: str | None = None,
    include_assessed: bool = False,
    count_only: bool = False,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> FamilyGeneCoverageOut:
    """Per gene of a panel, or of every panel the analysis applied, and per member: assessed, partly
    or not assessed, by the depth of the regions over the gene's exons."""
    context = await build_family_metadata_context(
        session, family_identifier=family_id, user=user, project_id=project_id, analysis=analysis
    )
    return await family_gene_coverage(
        session, context, user=user, panel_id=panel_id, include_assessed=include_assessed, count_only=count_only
    )
