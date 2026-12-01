"""The list of genes known for incomplete penetrance on the Reference page: its loads and the
current list (services/gene_penetrance_jobs.py). Administrators only."""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.postgres import get_postgres_session
from ..dependencies import get_current_admin_user
from ..schemas import GenePenetranceLoadJobOut, GenePenetranceStatusOut
from ..services.access_control import CurrentUser
from ..services.gene_penetrance_jobs import get_gene_penetrance_status, queue_gene_penetrance_load

router = APIRouter(prefix="/admin/gene-penetrance", tags=["admin"])


@router.get("/status", response_model=GenePenetranceStatusOut)
async def get_gene_penetrance_status_route(
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> GenePenetranceStatusOut:
    del user
    return await get_gene_penetrance_status(session)


@router.post("/load", response_model=GenePenetranceLoadJobOut)
async def request_gene_penetrance_load(
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> GenePenetranceLoadJobOut:
    """Load the list from HPO's newest release and PanelApp; it becomes the current list when
    its genes differ from the current list's and its checks pass."""
    return await queue_gene_penetrance_load(session, requested_by=user)
