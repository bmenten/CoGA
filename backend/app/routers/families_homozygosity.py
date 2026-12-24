"""A family's homozygous stretches and parental origin (``family_homozygosity``)."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.postgres import get_postgres_session
from ..dependencies import get_current_user
from ..schemas.homozygosity import FamilyHomozygosityOut
from ..services.access_control import CurrentUser
from ..services.family_analysis_types import ANALYSIS_KEY_MAX_LENGTH
from ..services.family_homozygosity import family_homozygosity
from ..services.family_metadata_context import build_family_metadata_context
from ..services.sample_integrity_service import get_family_sample_integrity_qc
from ..services.signout_scope import signout_scope

router = APIRouter()


@router.get("/{family_id}/qc/homozygosity", response_model=FamilyHomozygosityOut)
async def get_family_homozygosity(
    family_id: str,
    project_id: str | None = None,
    # The analysis whose genotypes are read, by its key; the whole family without one.
    analysis: str | None = Query(default=None, max_length=ANALYSIS_KEY_MAX_LENGTH),
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> FamilyHomozygosityOut:
    """Each member's long homozygous stretches and what they say of its parents' relatedness, and
    the regions where a child shows one parent's alleles alone: a pointer, never a conclusion."""
    context = await build_family_metadata_context(
        session, family_identifier=family_id, user=user, project_id=project_id, analysis=analysis
    )
    qc = await get_family_sample_integrity_qc(
        session,
        family_id=family_id,
        user=user,
        project_id=project_id,
        analysis=analysis,
        # On the analysis's own callset, so the page shows what its sign-out freezes.
        signout_scope=signout_scope(context.family_metadata, analysis),
    )
    return await family_homozygosity(context, qc)
