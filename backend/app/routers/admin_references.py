"""Admin endpoints for reference data loads (gene info, HPO, Monarch, CNV KB, DGV, ClinVar)
and operational audit/UI event logs."""

from __future__ import annotations

import logging
from typing import Any, List

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import describe_error, error_text, own_error_message
from ..core.postgres import get_postgres_session
from ..dependencies import get_current_admin_user
from ..schemas import (
    AuditLogPageOut,
    ClinicalCnvKbJobOut,
    ClinicalCnvKbRebuildRequest,
    ClinicalCnvKbStatusOut,
    ClinvarLoadJobOut,
    ClinvarLoadRequest,
    ClinvarLoadStatusOut,
    DgvLoadJobOut,
    DgvLoadRequest,
    DgvLoadStatusOut,
    GeneInfoRefreshJobOut,
    GeneReferenceAdminStatusOut,
    HpoAdminSummaryOut,
    HpoAdminTermOut,
    HpoOntologySyncOut,
    HpoOntologySyncRequest,
    HpoReleaseCheckOut,
    MonarchRefreshSummaryOut,
    MonarchSearchOut,
    MonarchStatusOut,
    UiEventPageOut,
)
from ..services.access_control import CurrentUser
from ..services.audit_log_pg import list_audit_log_events
from ..services.clinical_cnv_kb_jobs import (
    get_clinical_cnv_kb_status,
    queue_clinical_cnv_kb_rebuild,
)
from ..services.clinvar_load_jobs import get_clinvar_load_status, queue_clinvar_load
from ..services.dgv_load_jobs import get_dgv_load_status, queue_dgv_load
from ..services.event_log_paging import DEFAULT_WINDOW, EVENT_CURSOR_REFUSED, EventWindow, InvalidEventCursor
from ..services.gene_info_jobs_pg import (
    list_gene_reference_admin_status,
    queue_gene_reference_refresh_job,
)
from ..services.hpo_release_download import (
    HpoReleaseUnavailable,
    download_hpo_release,
    hpo_release_date,
)
from ..services.hpo_service import (
    ensure_authorized_hpo_ontology_path,
    get_hpo_admin_summary,
    hpo_release_check,
    list_hpo_admin_terms,
    sync_hpo_ontology,
)
from ..services.monarch_ingest import (
    MonarchSourceError,
    monarch_status,
    refresh_monarch,
    search_monarch_associations,
)
from ..services.panel_panelapp_mendeliome import regenerate_mendeliome
from ..services.ui_event_pg import list_ui_events

logger = logging.getLogger(__name__)

router = APIRouter()

@router.get("/gene-reference/status", response_model=GeneReferenceAdminStatusOut)
async def get_gene_reference_status(
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> GeneReferenceAdminStatusOut:
    return await list_gene_reference_admin_status(
        session=session,
    )


@router.get("/audit-logs", response_model=AuditLogPageOut)
async def list_audit_logs(
    page_size: int = Query(50, ge=1, le=200),
    cursor: str | None = Query(default=None, max_length=200),
    window: EventWindow = Query(default=DEFAULT_WINDOW),
    method: str | None = Query(default=None),
    status_code: int | None = Query(default=None, ge=100, le=599),
    user_email: str | None = Query(default=None),
    path_prefix: str | None = Query(default=None),
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> AuditLogPageOut:
    try:
        return await list_audit_log_events(
            session=session,
            page_size=page_size,
            cursor=cursor,
            window=window,
            method=method,
            status_code=status_code,
            user_email=user_email,
            path_prefix=path_prefix,
        )
    except InvalidEventCursor as exc:
        raise HTTPException(status_code=400, detail=EVENT_CURSOR_REFUSED) from exc


@router.get("/ui-events", response_model=UiEventPageOut)
async def list_ui_event_log(
    page_size: int = Query(50, ge=1, le=200),
    cursor: str | None = Query(default=None, max_length=200),
    window: EventWindow = Query(default=DEFAULT_WINDOW),
    event_type: str | None = Query(default=None),
    user_email: str | None = Query(default=None),
    path_prefix: str | None = Query(default=None),
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> UiEventPageOut:
    del user
    try:
        return await list_ui_events(
            session=session,
            page_size=page_size,
            cursor=cursor,
            window=window,
            event_type=event_type,
            user_email=user_email,
            path_prefix=path_prefix,
        )
    except InvalidEventCursor as exc:
        raise HTTPException(status_code=400, detail=EVENT_CURSOR_REFUSED) from exc


@router.get("/hpo/summary", response_model=HpoAdminSummaryOut)
async def get_hpo_summary(
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> dict[str, Any]:
    del user
    return await get_hpo_admin_summary(session)


@router.get("/hpo/terms", response_model=List[HpoAdminTermOut])
async def list_hpo_terms_for_admin(
    q: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> list[dict[str, Any]]:
    del user
    return await list_hpo_admin_terms(session, query=q, limit=limit)


@router.get("/hpo/release-check", response_model=HpoReleaseCheckOut)
async def check_hpo_release(
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> dict[str, Any]:
    """The newest HPO release beside the loaded one; HPO unreachable is said in ``error``."""
    del user
    return await hpo_release_check(session)


@router.post("/hpo/sync", response_model=HpoOntologySyncOut)
async def sync_hpo_terms(
    payload: HpoOntologySyncRequest,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> dict[str, Any]:
    """Preview, or apply, an ontology file on the server or an HPO release downloaded from its
    own PURL. A downloaded release must state the release asked for."""
    del user
    try:
        if payload.download_release is not None:
            release = hpo_release_date(payload.download_release)
            return await sync_hpo_ontology(
                session,
                ontology_bytes=await download_hpo_release(release),
                release_version=release.isoformat(),
                expected_sha256=payload.expected_sha256,
                preview_only=payload.preview_only,
            )
        return await sync_hpo_ontology(
            session,
            path=ensure_authorized_hpo_ontology_path(payload.path or ""),
            release_version=payload.release_version,
            release_date=payload.release_date,
            expected_sha256=payload.expected_sha256,
            preview_only=payload.preview_only,
        )
    except HpoReleaseUnavailable as exc:
        raise HTTPException(status_code=502, detail=error_text(exc)) from exc
    except (OSError, ValueError) as exc:
        # CoGA's refusal as it is written; any other error by its kind: its text can quote the
        # file read or the path given.
        raise HTTPException(
            status_code=400,
            detail=own_error_message(exc) or f"The HPO ontology file could not be read ({describe_error(exc)}).",
        ) from exc


@router.post("/gene-reference/refresh-all", response_model=GeneInfoRefreshJobOut)
async def refresh_all_gene_reference(
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> GeneInfoRefreshJobOut:
    return await queue_gene_reference_refresh_job(
        session=session,
        scope="all_human",
        requested_by=user,
    )


@router.post("/gene-reference/refresh-gene", response_model=GeneInfoRefreshJobOut)
async def refresh_gene_reference(
    symbol: str,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> GeneInfoRefreshJobOut:
    return await queue_gene_reference_refresh_job(
        session=session,
        scope="symbol",
        symbol=symbol,
        requested_by=user,
    )


@router.get("/monarch/status", response_model=MonarchStatusOut)
async def get_monarch_status(
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> MonarchStatusOut:
    """Return the currently loaded Monarch release and table sizes."""
    del user
    return MonarchStatusOut(**await monarch_status(session))


@router.get("/monarch/search", response_model=MonarchSearchOut)
async def search_monarch(
    q: str = Query(default="", description="Disease name, MONDO id, phenotype name, or HP id"),
    limit: int = Query(default=25, ge=1, le=100),
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> MonarchSearchOut:
    """Search Monarch diseases/phenotypes and return their linked genes and phenotypes."""
    del user
    return MonarchSearchOut(
        **await search_monarch_associations(session, query=q, limit=limit)
    )


@router.post("/monarch/refresh", response_model=MonarchRefreshSummaryOut)
async def refresh_monarch_associations(
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> MonarchRefreshSummaryOut:
    """Download the latest Monarch associations and replace the Monarch tables.

    Refreshes both gene -> disease and disease -> phenotype. Runs inline: the
    source files are small (a few MB gzipped) so the full refresh completes in
    seconds, unlike the per-gene gene-reference sync.
    """
    try:
        summary = await refresh_monarch(session)
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Failed to download Monarch data ({describe_error(exc)}).",
        ) from exc
    except MonarchSourceError as exc:
        # Nothing was committed: the loaded release stays.
        raise HTTPException(
            status_code=502,
            detail=f"Monarch data could not be loaded, and the loaded release was kept: {error_text(exc)}",
        ) from exc
    # A new Monarch release means a new Mendeliome: re-version the generated panel
    # (a no-op if the gene set is unchanged). It never fails the refresh, but the admin
    # is told when it did not happen, instead of only a log line.
    mendeliome_error: str | None = None
    try:
        await regenerate_mendeliome(session, user)
    except Exception as exc:
        logger.warning("Mendeliome regeneration after Monarch refresh failed", exc_info=True)
        # The Monarch load is already committed; discard the half-built panel version.
        await session.rollback()
        mendeliome_error = type(exc).__name__
    return MonarchRefreshSummaryOut(
        **summary,
        mendeliome_regenerated=mendeliome_error is None,
        mendeliome_error=mendeliome_error,
    )


@router.get("/clinical-cnv-kb/status", response_model=ClinicalCnvKbStatusOut)
async def get_clinical_cnv_kb_rebuild_status(
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> ClinicalCnvKbStatusOut:
    return await get_clinical_cnv_kb_status(session)


@router.get("/dgv/status", response_model=DgvLoadStatusOut)
async def get_dgv_load_status_route(
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> DgvLoadStatusOut:
    del user
    return await get_dgv_load_status(session)


@router.post("/dgv/load", response_model=DgvLoadJobOut)
async def request_dgv_load(
    request: DgvLoadRequest,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> DgvLoadJobOut:
    """Load the DGV release pinned for the assembly, replacing its DGV variants once the whole
    file has been read and checked."""
    return await queue_dgv_load(session, assembly=request.assembly, requested_by=user)


@router.get("/clinvar/status", response_model=ClinvarLoadStatusOut)
async def get_clinvar_load_status_route(
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> ClinvarLoadStatusOut:
    del user
    return await get_clinvar_load_status(session)


@router.post("/clinvar/load", response_model=ClinvarLoadJobOut)
async def request_clinvar_load(
    request: ClinvarLoadRequest,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> ClinvarLoadJobOut:
    """Load ClinVar's newest weekly VCF for the assembly; it becomes the current ClinVar release
    once the whole file has been read, stored and checked."""
    return await queue_clinvar_load(session, assembly=request.assembly, requested_by=user)


@router.post("/clinical-cnv-kb/rebuild", response_model=ClinicalCnvKbJobOut)
async def rebuild_clinical_cnv_kb(
    request: ClinicalCnvKbRebuildRequest,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> ClinicalCnvKbJobOut:
    return await queue_clinical_cnv_kb_rebuild(
        session,
        assembly=request.assembly,
        skip_clinvar=request.skip_clinvar,
        requested_by=user,
    )
