"""The conventional NIPT's result for a family and an analyst's assessment of it
(``cnipt_service``)."""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.postgres import get_postgres_session
from ..dependencies import get_current_user
from ..schemas import CniptAssessmentUpdate, FamilyCniptOut
from ..services.access_control import CurrentUser
from ..services.cnipt_service import assess_cnipt_target, get_family_cnipt_result
from .query_params import NiptAnalysisParam

router = APIRouter()


@router.get("/{family_id}/cnipt", response_model=FamilyCniptOut)
async def get_family_cnipt(
    family_id: str,
    project_id: str | None = None,
    analysis: NiptAnalysisParam = None,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> FamilyCniptOut:
    """Each maternal plasma's conventional NIPT result of one pregnancy (``analysis``; named when
    the family holds the conventional NIPT of several): per target (each autosome, the sex
    chromosomes, segmental CNVs) high risk, inconclusive, low risk, no result or not assessed,
    with the findings, the fetal fractions and the bounds it applied (QA's or provisional)."""
    return await get_family_cnipt_result(
        session, family_id=family_id, user=user, project_id=project_id, analysis=analysis
    )


@router.put("/{family_id}/cnipt/assessment", response_model=FamilyCniptOut)
async def put_family_cnipt_assessment(
    family_id: str,
    payload: CniptAssessmentUpdate,
    project_id: str | None = None,
    analysis: NiptAnalysisParam = None,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> FamilyCniptOut:
    """Save an analyst's assessment of one target of a maternal plasma, or remove it
    (``assessment`` null), and answer the results with it. It stands beside the automatic result,
    which it never changes. A reader is refused (403) by the family context; an assessment that
    changed since it was loaded, 409."""
    return await assess_cnipt_target(
        session, family_id=family_id, payload=payload, user=user, project_id=project_id, analysis=analysis
    )
