"""The analyses handed over for sign-out, across the caller's projects."""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.postgres import get_postgres_session
from ..dependencies import get_current_user
from ..schemas import SignoutQueueOut
from ..services.access_control import CurrentUser
from ..services.signout_submissions import signout_queue

router = APIRouter(prefix="/sign-out-queue", tags=["sign_out_queue"])


@router.get("", response_model=SignoutQueueOut)
async def get_signout_queue(
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> SignoutQueueOut:
    """Each analysis that waits for sign-out or was sent back, the longest waiting first."""
    return await signout_queue(session, user)
