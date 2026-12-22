from typing import List

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.postgres import get_postgres_session
from ..core.sql import require_uuid
from ..dependencies import get_current_admin_user, get_current_user
from ..schemas import (
    ClinvarNewPathogenicOut,
    ClinvarReanalysisOut,
    NewGeneCandidatesOut,
    ProjectCreate,
    ProjectCatalogOut,
    ProjectOut,
    ProjectSummaryOut,
    ProjectUpdate,
)
from ..services.metadata_service import (
    create_project_record,
    delete_project_record,
    update_project_record,
)
from ..services.access_control import CurrentUser
from ..services.clinvar_new_pathogenic import clinvar_new_pathogenic_list
from ..services.clinvar_reanalysis import clinvar_reanalysis_list
from ..services.family_catalog import list_project_catalog
from ..services.new_gene_candidates import new_gene_candidates
from ..services.project_summaries import list_project_summaries

router = APIRouter(prefix="/projects", tags=["projects"])


@router.post("", response_model=ProjectOut, status_code=201)
async def create_project(
    project_in: ProjectCreate,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> ProjectOut:
    species_id = require_uuid(project_in.species_id, "Invalid species id")
    assembly_id = require_uuid(project_in.assembly_id, "Invalid assembly id")
    user_ids = [require_uuid(user_id, f"Invalid user id: {user_id}") for user_id in project_in.user_ids]
    reader_user_ids = [
        require_uuid(user_id, f"Invalid user id: {user_id}") for user_id in project_in.reader_user_ids
    ]
    return await create_project_record(
        session,
        name=project_in.name,
        description=project_in.description,
        species_id=species_id,
        assembly_id=assembly_id,
        user_ids=user_ids,
        reader_user_ids=reader_user_ids,
    )


@router.put("/{project_id}", response_model=ProjectOut)
async def update_project(
    project_id: str,
    project_in: ProjectUpdate,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> ProjectOut:
    project_uuid = require_uuid(project_id, "Invalid project id")
    species_id = None
    if project_in.species_id is not None:
        species_id = require_uuid(project_in.species_id, "Invalid species id")
    assembly_id = None
    if project_in.assembly_id is not None:
        assembly_id = require_uuid(project_in.assembly_id, "Invalid assembly id")
    user_ids = None
    if project_in.user_ids is not None:
        user_ids = [require_uuid(user_id, f"Invalid user id: {user_id}") for user_id in project_in.user_ids]
    reader_user_ids = None
    if project_in.reader_user_ids is not None:
        reader_user_ids = [
            require_uuid(user_id, f"Invalid user id: {user_id}") for user_id in project_in.reader_user_ids
        ]
    return await update_project_record(
        session,
        project_id=project_uuid,
        name=project_in.name,
        description=project_in.description,
        species_id=species_id,
        assembly_id=assembly_id,
        user_ids=user_ids,
        reader_user_ids=reader_user_ids,
    )


@router.get("", response_model=List[ProjectCatalogOut])
async def list_projects(
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> List[ProjectCatalogOut]:
    """The caller's projects with their family and sample counts; ``GET /families?project_id=``
    pages through a project's families."""
    return await list_project_catalog(session, user)


@router.get("/summaries", response_model=List[ProjectSummaryOut])
async def list_project_summaries_route(
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> List[ProjectSummaryOut]:
    """The caller's projects without their families, for pickers and a family page's
    reference; ``GET /projects`` adds each project's members and counts."""
    return await list_project_summaries(session, user)


@router.get("/{project_id}/clinvar-reanalysis", response_model=ClinvarReanalysisOut)
async def get_project_clinvar_reanalysis(
    project_id: str,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> ClinvarReanalysisOut:
    """The project's signed analyses with a variant CoGA's current ClinVar release classifies
    otherwise than it was frozen; read only (the ClinVar design's phase 3, B10)."""
    return await clinvar_reanalysis_list(session, project_id=project_id, user=user)


@router.get("/{project_id}/clinvar-new-pathogenic", response_model=ClinvarNewPathogenicOut)
async def get_project_clinvar_new_pathogenic(
    project_id: str,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> ClinvarNewPathogenicOut:
    """The project's signed analyses with an allele ClinVar classifies (likely) pathogenic since
    their sign-out, that a member carries and nobody reviewed; read only."""
    return await clinvar_new_pathogenic_list(session, project_id=project_id, user=user)


@router.get("/{project_id}/new-gene-candidates", response_model=NewGeneCandidatesOut)
async def get_project_new_gene_candidates(
    project_id: str,
    offset: int = Query(0, ge=0, le=1_000_000),
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> NewGeneCandidatesOut:
    """The next batch of the project's signed analyses, searched for variants in genes linked to a
    disease since their sign-out; read only."""
    return await new_gene_candidates(session, project_id=project_id, user=user, offset=offset)


@router.delete("/{project_id}", status_code=204)
async def delete_project(
    project_id: str,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> None:
    project_uuid = require_uuid(project_id, "Invalid project id")
    await delete_project_record(session, project_id=project_uuid)
