"""The pickers' lists: the active family-status catalogue, which the family-detail page's status
picker reads, and what the family catalogue's filters offer.

Both are open to any signed-in user; the admin endpoints manage the full status catalogue. The
family page's "Assigned to" and "Reviewed by" pickers read the family's own list, its projects'
analysts and the administrators (``GET /families/{family_id}/assignable-users``).
"""

from typing import List

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.postgres import get_postgres_session
from ..dependencies import get_current_user
from ..schemas import FamilyCatalogFiltersOut, FamilyStatusOut
from ..services.family_catalog import list_family_catalog_filters
from ..services.family_status_service import list_family_statuses
from ..services.access_control import CurrentUser

router = APIRouter(tags=["lookups"])


@router.get("/family-statuses", response_model=List[FamilyStatusOut])
async def get_family_statuses(
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> List[FamilyStatusOut]:
    del user
    return await list_family_statuses(session)


@router.get("/family-catalog/filters", response_model=FamilyCatalogFiltersOut)
async def get_family_catalog_filters(
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> FamilyCatalogFiltersOut:
    """Each status, assignee and reviewer set on at least one family the caller can see: what the
    dashboard's catalogue filters (``GET /families``) offer."""
    return await list_family_catalog_filters(session, user)
