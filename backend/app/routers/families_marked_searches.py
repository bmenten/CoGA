"""The searches marked for one of a family's analyses (``services/marked_searches.py``): mark one of
the small-variant or the structural-variant page, list them, remove one.

A search is marked by the list's own query: its filters, order, project and analysis are read by the
list's own dependencies, never sent as a body. Whoever may review the family's variants marks and
removes; a reader sees the list.
"""

from dataclasses import replace
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.postgres import get_postgres_session
from ..core.sql import require_uuid
from ..dependencies import get_current_user
from ..schemas.signed_record_searches import MarkedSearchCreate, MarkedSearchKind, MarkedSearchOut
from ..services.access_control import CurrentUser
from ..services.family_metadata_context import FamilyMetadataContext, build_family_metadata_context
from ..services.family_variant_filters import StructuralVariantQueryFilters
from ..services.marked_searches import (
    UNKNOWN,
    mark_small_variant_search,
    mark_structural_variant_search,
    read_marked_searches,
    remove_marked_search,
)
from ..services.variant_list_sort import ListSort, SmallVariantSortColumn, StructuralVariantSortColumn
from ..services.variant_prioritization import RANK_BY_COMBINED_SCORE, RankBy
from .families_small_variants import _family_small_variant_filters
from .families_structural_variants import _family_structural_variant_filters
from .query_params import AnalysisParam, small_variant_list_sort, structural_variant_list_sort

router = APIRouter()


async def _analysis_context(
    session: AsyncSession,
    user: CurrentUser,
    family_id: str,
    *,
    kind: MarkedSearchKind,
    analysis: str | None,
    project_id: str | None,
) -> FamilyMetadataContext:
    """The family read for one analysis, told by its variants of ``kind`` when none is named."""
    context = await build_family_metadata_context(
        session, family_identifier=family_id, user=user, project_id=project_id, analysis=analysis, variant_kind=kind
    )
    context.scope.require_named()
    return context


@router.get("/{family_id}/marked-searches", response_model=List[MarkedSearchOut])
async def list_family_marked_searches(
    family_id: str,
    kind: MarkedSearchKind | None = None,
    project_id: str | None = None,
    analysis: AnalysisParam = None,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> List[MarkedSearchOut]:
    """The searches marked for the analysis, of one kind of variants or of both, each with whether
    the family's variants or its pedigree changed since."""
    context = await _analysis_context(
        session, user, family_id, kind=kind or "small_variants", analysis=analysis, project_id=project_id
    )
    return await read_marked_searches(session, context, kind=kind)


@router.post("/{family_id}/small-variants/marked-searches", response_model=MarkedSearchOut, status_code=201)
async def mark_family_small_variant_search(
    family_id: str,
    payload: MarkedSearchCreate,
    project_id: str | None = None,
    require_sv_second_hit: bool = False,
    prioritize: bool = False,
    rank_by: RankBy = RANK_BY_COMBINED_SCORE,
    analysis: AnalysisParam = None,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
    filters: Dict[str, Any] = Depends(_family_small_variant_filters),
    sort: ListSort[SmallVariantSortColumn] | None = Depends(small_variant_list_sort),
) -> MarkedSearchOut:
    """Mark the small-variant search this query is, in place of an earlier mark of the same search."""
    context = await _analysis_context(
        session, user, family_id, kind="small_variants", analysis=analysis, project_id=project_id
    )
    return await mark_small_variant_search(
        session,
        context=context,
        user=user,
        name=payload.name,
        filters=filters,
        require_sv_second_hit=require_sv_second_hit,
        prioritize=prioritize,
        rank_by=rank_by,
        sort=sort,
    )


@router.post("/{family_id}/structural-variants/marked-searches", response_model=MarkedSearchOut, status_code=201)
async def mark_family_structural_variant_search(
    family_id: str,
    payload: MarkedSearchCreate,
    project_id: str | None = None,
    prioritize: bool = False,
    rank_by: RankBy = RANK_BY_COMBINED_SCORE,
    analysis: AnalysisParam = None,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
    filters: StructuralVariantQueryFilters = Depends(_family_structural_variant_filters),
    sort: ListSort[StructuralVariantSortColumn] | None = Depends(structural_variant_list_sort),
) -> MarkedSearchOut:
    """Mark the SV search this query is, in place of an earlier mark of the same search."""
    context = await _analysis_context(
        session, user, family_id, kind="structural_variants", analysis=analysis, project_id=project_id
    )
    return await mark_structural_variant_search(
        session,
        context=context,
        user=user,
        name=payload.name,
        filters=replace(filters, sort=sort),
        prioritize=prioritize,
        rank_by=rank_by,
    )


@router.delete("/{family_id}/marked-searches/{marked_id}", status_code=204)
async def remove_family_marked_search(
    family_id: str,
    marked_id: str,
    project_id: str | None = None,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> Response:
    """Remove a mark; the search and its removal stay on the family's clinical audit trail."""
    context = await build_family_metadata_context(
        session, family_identifier=family_id, user=user, project_id=project_id
    )
    await remove_marked_search(
        session, context=context, user=user, marked_id=require_uuid(marked_id, UNKNOWN, status_code=404)
    )
    return Response(status_code=204)
