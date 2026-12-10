from __future__ import annotations

import logging
from typing import Dict

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.content_disposition import content_disposition
from ..core.postgres import get_postgres_session
from ..dependencies import get_current_admin_user
from ..schemas import (
    ClickHouseIntegrityMonitorOut,
    ClickHouseVariantAssemblyListOut,
    ClickHouseVariantAssemblyStatusOut,
    ClickHouseVariantIntegrityOut,
    DataDeletionOut,
    FamilyDeleteRequest,
    FamilyDeletionOut,
    FamilyInventoryDetailOut,
    FamilyProjectsUpdateOut,
    FamilyRawFilesOut,
    IntegrityAnchorOut,
    IntegrityAnchorVerifyOut,
    IntegrityVerifyOut,
    ProjectsUpdate,
    RawImportFileVerifyOut,
    SampleDeletionOut,
)
from ..services.access_control import CurrentUser
from ..services.admin_service import (
    check_clickhouse_variant_integrity_status,
    delete_family_data_by_type,
    delete_family_with_data,
    delete_sample_data_by_type,
    delete_sample_with_data,
    ensure_clickhouse_variant_status,
    get_clickhouse_integrity_monitor_status,
    get_family_data_inventory_detail,
    get_family_raw_files,
    list_clickhouse_variant_status,
    optimize_clickhouse_variant_status,
    rebuild_clickhouse_small_variant_gene_index_status,
    verify_raw_import_file_by_id,
)
from ..services.clinical_audit_service import verify_clinical_audit_chain
from ..services.family_metadata_context import build_family_metadata_context
from ..services.family_structure_audit import verify_family_structure_chain
from ..services.integrity_anchor_service import (
    AnchorVerification,
    create_integrity_anchor,
    verify_against_latest_anchor,
    verify_anchor_chain,
)
from ..services.metadata_service import update_family_project_assignments
from ..services.ped_service import build_pedigree_text
from ..services.report_signout_service import verify_report_signout_chain
from .admin_clinical import router as admin_clinical_router
from .admin_references import router as admin_references_router

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin", tags=["admin"])
router.include_router(admin_clinical_router)
router.include_router(admin_references_router)

# Per-table verifiers for the append-only tamper-evidence hash chains, the
# pedigree's structure versions among them.
_INTEGRITY_VERIFIERS = {
    "report_signouts": verify_report_signout_chain,
    "clinical_audit_events": verify_clinical_audit_chain,
    "family_structure_versions": verify_family_structure_chain,
}


@router.get("/integrity/verify", response_model=IntegrityVerifyOut)
async def verify_integrity_chain(
    table: str = Query(
        ..., description="report_signouts | clinical_audit_events | family_structure_versions"
    ),
    family_id: str = Query(..., description="Family identifier whose chain to verify"),
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> IntegrityVerifyOut:
    """Re-walk a family's per-family tamper-evidence hash chain and report integrity.

    The operator/auditor tool behind the append-only chains: it recomputes each row's
    hash and the prev-links, localising the first divergent row if any link is broken
    (a deleted, reordered or edited row). ``verified: false`` is a finding, not an error.
    """
    verifier = _INTEGRITY_VERIFIERS.get(table)
    if verifier is None:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown table '{table}' (expected one of {sorted(_INTEGRITY_VERIFIERS)})",
        )
    # The verifiers partition on the immutable family_identifier (it survives the family
    # row's deletion). Resolve the live family for scope; if the family row is gone (e.g.
    # deleted) its retained append-only chain is still verifiable by the passed identifier.
    try:
        context = await build_family_metadata_context(
            session, family_identifier=family_id, user=user, project_id=None
        )
        family_identifier = context.family_id
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        family_identifier = family_id
    result = await verifier(session, family_identifier)
    return IntegrityVerifyOut(
        table=table,
        family_id=family_identifier,
        verified=result.verified,
        rows_checked=result.rows_checked,
        first_bad_row=result.first_bad_row,
        reason=result.reason,
    )


@router.post("/integrity/anchor", response_model=IntegrityAnchorOut)
async def create_integrity_anchor_endpoint(
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> IntegrityAnchorOut:
    """Capture every per-family chain head and append one Ed25519-signed anchor.

    Sealing the heads with a key the DB role does not hold makes a later owner-bypass
    re-chain or truncation detectable (the live head will diverge from the signed one and
    a replacement anchor cannot be forged). This is the cron/scheduler target.
    """
    record = await create_integrity_anchor(session)
    return IntegrityAnchorOut(**{k: record[k] for k in IntegrityAnchorOut.model_fields})


def _anchor_verify_out(result: AnchorVerification) -> IntegrityAnchorVerifyOut:
    return IntegrityAnchorVerifyOut(
        status=result.status,
        anchor_seq=result.anchor_seq,
        chain_count=result.chain_count,
        diverged=result.diverged,
        reason=result.reason,
    )


@router.get("/integrity/anchor/verify", response_model=IntegrityAnchorVerifyOut)
async def verify_integrity_anchor_endpoint(
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> IntegrityAnchorVerifyOut:
    """Verify the live chains against the latest signed anchor (signature + per-family
    prefix check). ``diverged`` localises any re-chained / truncated family since the
    anchor; ``status`` is a finding, not an error."""
    return _anchor_verify_out(await verify_against_latest_anchor(session))


@router.get("/integrity/anchor/verify-chain", response_model=IntegrityAnchorVerifyOut)
async def verify_integrity_anchor_chain_endpoint(
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> IntegrityAnchorVerifyOut:
    """Verify the anchor chain itself: sequence contiguity, prev_anchor_hash continuity,
    and every signed anchor's signature. Detects deletion/re-linking of an INTERIOR anchor
    — which the latest-anchor check cannot see. ``status`` is a finding, not an error."""
    return _anchor_verify_out(await verify_anchor_chain(session))




@router.put("/families/{family_id}/projects", response_model=FamilyProjectsUpdateOut)
async def update_family_projects(
    family_id: str,
    update: ProjectsUpdate,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> Dict:
    return await update_family_project_assignments(session, family_id, update.project_ids)


@router.get("/clickhouse/variants", response_model=ClickHouseVariantAssemblyListOut)
async def list_clickhouse_variants(
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> ClickHouseVariantAssemblyListOut:
    return await list_clickhouse_variant_status(session)


_ASSEMBLY_NAME_PATH = Path(..., min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


@router.post(
    "/clickhouse/variants/{assembly_name}/ensure",
    response_model=ClickHouseVariantAssemblyStatusOut,
)
async def ensure_clickhouse_variants(
    assembly_name: str = _ASSEMBLY_NAME_PATH,
    user: CurrentUser = Depends(get_current_admin_user),
) -> ClickHouseVariantAssemblyStatusOut:
    return await ensure_clickhouse_variant_status(assembly_name)


@router.post(
    "/clickhouse/variants/{assembly_name}/optimize",
    response_model=ClickHouseVariantAssemblyStatusOut,
)
async def optimize_clickhouse_variants(
    assembly_name: str = _ASSEMBLY_NAME_PATH,
    final: bool = Query(False),
    user: CurrentUser = Depends(get_current_admin_user),
) -> ClickHouseVariantAssemblyStatusOut:
    return await optimize_clickhouse_variant_status(assembly_name, final=final)


@router.post(
    "/clickhouse/variants/{assembly_name}/rebuild-small-variant-gene-index",
    response_model=ClickHouseVariantAssemblyStatusOut,
)
async def rebuild_clickhouse_small_variant_gene_index(
    assembly_name: str = _ASSEMBLY_NAME_PATH,
    user: CurrentUser = Depends(get_current_admin_user),
) -> ClickHouseVariantAssemblyStatusOut:
    return await rebuild_clickhouse_small_variant_gene_index_status(assembly_name)


@router.get(
    "/clickhouse/variants/integrity-monitor",
    response_model=ClickHouseIntegrityMonitorOut,
)
async def get_clickhouse_integrity_monitor_endpoint(
    user: CurrentUser = Depends(get_current_admin_user),
) -> ClickHouseIntegrityMonitorOut:
    """The scheduled integrity check's last result per assembly, without running a check.

    Whether the check is on and how often it runs, when the last sweep ran, and per
    assembly when it was checked and the report, or that the check could not run. The
    result is held by this server process, so it is empty until its first sweep.
    """
    return get_clickhouse_integrity_monitor_status()


@router.get(
    "/clickhouse/variants/{assembly_name}/integrity",
    response_model=ClickHouseVariantIntegrityOut,
)
async def check_clickhouse_variant_integrity_endpoint(
    assembly_name: str = _ASSEMBLY_NAME_PATH,
    user: CurrentUser = Depends(get_current_admin_user),
) -> ClickHouseVariantIntegrityOut:
    return await check_clickhouse_variant_integrity_status(assembly_name)


@router.get("/data/families/{family_id}", response_model=FamilyInventoryDetailOut)
async def get_family_data(
    family_id: str,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> FamilyInventoryDetailOut:
    return await get_family_data_inventory_detail(
        session,
        family_id=family_id,
    )


@router.get("/families/{family_id}/ped")
async def download_family_pedigree(
    family_id: str,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> Response:
    ped_text = await build_pedigree_text(session, family_id=family_id)
    return Response(
        content=ped_text,
        media_type="text/plain; charset=utf-8",
        headers={
            "Content-Disposition": content_disposition("attachment", f"{family_id}.ped"),
        },
    )


@router.get("/data/families/{family_id}/files", response_model=FamilyRawFilesOut)
async def list_family_raw_files(
    family_id: str,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> FamilyRawFilesOut:
    return await get_family_raw_files(session, family_id=family_id)


@router.post("/data/files/{file_id}/verify", response_model=RawImportFileVerifyOut)
async def verify_raw_import_file(
    file_id: str,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> RawImportFileVerifyOut:
    return await verify_raw_import_file_by_id(session, file_id=file_id)


@router.delete("/data/samples/{sample_id}/{data_type}", response_model=DataDeletionOut)
async def delete_sample_data(
    sample_id: str,
    data_type: str,
    confirm: bool = False,
    source: str | None = Query(
        default=None,
        description=(
            "Delete only this caller's interval track (`track_source_counts` names them), "
            "keeping the other callers' of the same type."
        ),
    ),
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> Dict:
    return await delete_sample_data_by_type(
        session,
        sample_id,
        data_type,
        confirm,
        source=source,
    )


@router.delete("/data/families/{family_id}/{data_type}", response_model=DataDeletionOut)
async def delete_family_data(
    family_id: str,
    data_type: str,
    confirm: bool = False,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> Dict:
    return await delete_family_data_by_type(
        session,
        family_id,
        data_type,
        confirm,
    )


@router.delete("/samples/{sample_id}", response_model=SampleDeletionOut)
async def delete_sample(
    sample_id: str,
    confirm: bool = False,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> Dict:
    return await delete_sample_with_data(
        session,
        sample_id,
        confirm,
        user=user,
    )


@router.delete("/families/{family_id}", response_model=FamilyDeletionOut)
async def delete_family(
    family_id: str,
    confirm: bool = False,
    # The reason goes in the body, not the query string: it is free text.
    payload: FamilyDeleteRequest | None = None,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> Dict:
    return await delete_family_with_data(
        session,
        family_id,
        confirm,
        user=user,
        reason=payload.reason if payload is not None else None,
    )

