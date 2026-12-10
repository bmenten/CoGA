"""Admin endpoints for clinical catalogues: NIPT artifacts, filter presets, review tags,
family statuses, QC thresholds, and repeat-locus count units."""

from __future__ import annotations

from typing import Dict, List

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.postgres import get_postgres_session
from ..core.sql import require_uuid
from ..dependencies import get_current_admin_user, get_current_superuser
from ..schemas import (
    FamilyStatusCreate,
    FamilyStatusOut,
    FamilyStatusUpdate,
    NiptArtifactAutoSeed,
    NiptArtifactAutoSeedOut,
    NiptArtifactAutoSeedPreviewOut,
    NiptArtifactCreate,
    NiptArtifactDeleteOut,
    NiptArtifactImportOut,
    NiptArtifactOut,
    NiptArtifactScopeOut,
    QcMetricCatalogueOut,
    QcThresholdCatalogueOut,
    QcThresholdChangeOut,
    QcThresholdProfileCreate,
    QcThresholdProfileOut,
    QcThresholdProfileSummaryOut,
    QcThresholdSetOut,
    QcThresholdUpdate,
    RepeatLocusCountUnitsCatalogueOut,
    RepeatLocusCountUnitsSetOut,
    RepeatLocusCountUnitsUpdate,
    SmallVariantFilterPresetOut,
    SmallVariantTagDefinitionCreate,
    SmallVariantTagDefinitionOut,
    SmallVariantTagDefinitionUpdate,
)
from ..services.access_control import CurrentUser
from ..services.family_status_service import (
    create_family_status,
    delete_family_status,
    list_family_statuses,
    update_family_status,
)
from ..services.nipt_artifact_pg import (
    add_nipt_artifact,
    auto_seed_nipt_artifacts,
    delete_nipt_artifact,
    import_nipt_artifact_table,
    list_nipt_artifact_scopes,
    list_nipt_artifacts,
    preview_auto_seed_nipt_artifacts,
)
from ..services.qc_threshold_service import (
    QC_METRICS,
    create_qc_threshold_profile,
    list_qc_threshold_changes,
    list_qc_threshold_profiles,
    set_qc_threshold,
)
from ..services.repeat_count_units import (
    list_repeat_locus_count_units,
    set_repeat_locus_count_units,
)
from ..services.small_variant_review_presets import list_small_variant_filter_presets_for_admin
from ..services.small_variant_review_tags import (
    create_small_variant_tag_definition,
    delete_small_variant_tag_definition,
    list_small_variant_tag_definitions,
    update_small_variant_tag_definition,
)
from ..services.upload_safety import decode_upload_text

router = APIRouter()

@router.get("/nipt/artifacts", response_model=List[NiptArtifactOut])
async def list_nipt_artifacts_endpoint(
    assembly_id: str,
    assay_key: str | None = None,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> List[NiptArtifactOut]:
    rows = await list_nipt_artifacts(session, assembly_id=assembly_id, assay_key=assay_key)
    return [NiptArtifactOut(**row) for row in rows]


@router.get("/nipt/artifacts/scopes", response_model=List[NiptArtifactScopeOut])
async def list_nipt_artifact_scopes_endpoint(
    assembly_id: str,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> List[NiptArtifactScopeOut]:
    """The scopes of the assembly's artifact list: the default ``nipt_cfdna``, each panel a
    cfDNA sample's ``assay_panel`` names and each scope with entries, with their cfDNA
    samples and entries."""
    rows = await list_nipt_artifact_scopes(session, assembly_id=assembly_id)
    return [NiptArtifactScopeOut(**row) for row in rows]


@router.post("/nipt/artifacts", response_model=NiptArtifactOut)
async def add_nipt_artifact_endpoint(
    payload: NiptArtifactCreate,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> NiptArtifactOut:
    row = await add_nipt_artifact(
        session,
        assembly_id=payload.assembly_id,
        assay_key=payload.assay_key,
        variant_id=payload.variant_id,
        label=payload.label,
        source=payload.source,
        recurrence_count=payload.recurrence_count,
        created_by=user.id,
        actor=user.username,
    )
    return NiptArtifactOut(**row)


@router.delete("/nipt/artifacts/{artifact_id}", response_model=NiptArtifactDeleteOut)
async def delete_nipt_artifact_endpoint(
    artifact_id: str,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> Dict[str, bool]:
    deleted = await delete_nipt_artifact(
        session, artifact_id=artifact_id, actor=user.username, actor_id=user.id
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="Artifact not found")
    return {"deleted": True}


@router.post("/nipt/artifacts/auto-seed", response_model=NiptArtifactAutoSeedOut)
async def auto_seed_nipt_artifacts_endpoint(
    payload: NiptArtifactAutoSeed,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> NiptArtifactAutoSeedOut:
    result = await auto_seed_nipt_artifacts(
        session,
        assembly_id=payload.assembly_id,
        assay_key=payload.assay_key,
        min_unexplained_samples=payload.min_unexplained_samples,
        created_by=user.id,
        actor=user.username,
    )
    return NiptArtifactAutoSeedOut(**result)


@router.get("/nipt/artifacts/auto-seed/preview", response_model=NiptArtifactAutoSeedPreviewOut)
async def preview_auto_seed_nipt_artifacts_endpoint(
    assembly_id: str,
    assay_key: str = "nipt_cfdna",
    min_unexplained_samples: int = Query(3, ge=1),
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> NiptArtifactAutoSeedPreviewOut:
    """What ``POST /nipt/artifacts/auto-seed`` would write now with the same assembly, scope
    and threshold, read as the seed reads it, without writing: no entry, no audit event."""
    result = await preview_auto_seed_nipt_artifacts(
        session,
        assembly_id=assembly_id,
        assay_key=assay_key,
        min_unexplained_samples=min_unexplained_samples,
    )
    return NiptArtifactAutoSeedPreviewOut(**result)


@router.post("/nipt/artifacts/import", response_model=NiptArtifactImportOut)
async def import_nipt_artifacts_endpoint(
    file: UploadFile = File(...),
    assembly_id: str = Form(...),
    assay_key: str = Form("nipt_cfdna"),
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> NiptArtifactImportOut:
    """Add a recurrent-artefact table (the R NIPT-M pipeline's
    ``recurrent_cfdna_artifact_filter_*.tsv``, or a list of alleles) to an artifact list."""
    text_value = await decode_upload_text(file, kind="Artifact table")
    result = await import_nipt_artifact_table(
        session,
        assembly_id=assembly_id,
        assay_key=assay_key.strip() or "nipt_cfdna",
        text_value=text_value,
        filename=file.filename or "",
        created_by=user.id,
        actor=user.username,
    )
    return NiptArtifactImportOut(**result)


@router.get(
    "/small-variant-filter-presets",
    response_model=List[SmallVariantFilterPresetOut],
)
async def list_small_variant_filter_presets(
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_superuser),
) -> List[SmallVariantFilterPresetOut]:
    return await list_small_variant_filter_presets_for_admin(
        session=session,
    )


@router.get(
    "/variant-tags",
    response_model=List[SmallVariantTagDefinitionOut],
)
async def list_variant_tags(
    project_id: str | None = Query(default=None),
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_superuser),
) -> List[SmallVariantTagDefinitionOut]:
    del user
    scoped_project_id = require_uuid(project_id, "Invalid project id") if project_id else None
    return await list_small_variant_tag_definitions(
        session,
        family_uuid="",
        project_ids=[scoped_project_id] if scoped_project_id else [],
        project_id=scoped_project_id,
        include_all_project_tags=scoped_project_id is None,
    )


@router.post(
    "/variant-tags",
    response_model=SmallVariantTagDefinitionOut,
)
async def create_variant_tag(
    payload: SmallVariantTagDefinitionCreate,
    project_id: str | None = Query(default=None),
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_superuser),
) -> SmallVariantTagDefinitionOut:
    return await create_small_variant_tag_definition(
        session,
        payload=payload,
        user=user,
        default_project_id=project_id,
    )


@router.put(
    "/variant-tags/{tag_key}",
    response_model=SmallVariantTagDefinitionOut,
)
async def update_variant_tag(
    tag_key: str,
    payload: SmallVariantTagDefinitionUpdate,
    project_id: str | None = Query(default=None),
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_superuser),
) -> SmallVariantTagDefinitionOut:
    return await update_small_variant_tag_definition(
        session,
        tag_key=tag_key,
        payload=payload,
        user=user,
        default_project_id=project_id,
    )


@router.delete("/variant-tags/{tag_key}", status_code=204)
async def delete_variant_tag(
    tag_key: str,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_superuser),
) -> None:
    await delete_small_variant_tag_definition(
        session,
        tag_key=tag_key,
        user=user,
    )


@router.get("/family-statuses", response_model=List[FamilyStatusOut])
async def list_family_statuses_admin(
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> List[FamilyStatusOut]:
    del user
    return await list_family_statuses(session, include_inactive=True)


@router.post("/family-statuses", response_model=FamilyStatusOut, status_code=201)
async def create_family_status_admin(
    payload: FamilyStatusCreate,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> FamilyStatusOut:
    return await create_family_status(session, payload=payload, user=user)


@router.put("/family-statuses/{status_key}", response_model=FamilyStatusOut)
async def update_family_status_admin(
    status_key: str,
    payload: FamilyStatusUpdate,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> FamilyStatusOut:
    del user
    return await update_family_status(session, key=status_key, payload=payload)


@router.delete("/family-statuses/{status_key}", status_code=204)
async def delete_family_status_admin(
    status_key: str,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> None:
    del user
    await delete_family_status(session, key=status_key)


@router.get("/qc-thresholds", response_model=QcThresholdCatalogueOut)
async def list_qc_thresholds_admin(
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_superuser),
) -> QcThresholdCatalogueOut:
    """The gateable sequencing-QC metrics and every configured threshold profile."""
    del user
    return QcThresholdCatalogueOut(
        metrics=[
            QcMetricCatalogueOut(
                key=metric.key,
                label=metric.label,
                unit=metric.unit,
                direction=metric.direction,
                help_text=metric.help_text,
            )
            for metric in QC_METRICS
        ],
        profiles=[
            QcThresholdProfileOut(**profile)
            for profile in await list_qc_threshold_profiles(session)
        ],
        changes=[
            QcThresholdChangeOut(**change)
            for change in await list_qc_threshold_changes(session)
        ],
    )


@router.post("/qc-thresholds/profiles", status_code=201, response_model=QcThresholdProfileSummaryOut)
async def create_qc_threshold_profile_admin(
    payload: QcThresholdProfileCreate,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_superuser),
) -> dict:
    """Add an empty QC threshold profile.

    Creating a profile is not itself a cut-off change — the new profile gates nothing
    until values are entered, each of which goes through `set_qc_threshold` and its
    append-only history. The request log records who added it.
    """
    _ = user
    return await create_qc_threshold_profile(
        session,
        label=payload.label,
        key=payload.key,
        description=payload.description,
    )


@router.put("/qc-thresholds/{profile_key}", response_model=QcThresholdSetOut)
async def set_qc_threshold_admin(
    profile_key: str,
    payload: QcThresholdUpdate,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_superuser),
) -> dict:
    """Set or clear one metric's cut-offs.

    A cut-off change alters what the interface reports as a failed run, so it must be
    traceable in both directions. Two records cover it: the request-logging middleware
    already captures the path, parsed body and acting user, and `set_qc_threshold`
    appends the *replaced* values to the append-only `qc_threshold_changes` history —
    which the request log cannot, having no prior value.
    """
    return await set_qc_threshold(
        session,
        profile_key=profile_key,
        metric_key=payload.metric_key,
        warn_value=payload.warn_value,
        error_value=payload.error_value,
        user_id=user.id,
        user_email=user.email,
        reason=payload.reason,
    )


@router.get("/repeat-loci", response_model=RepeatLocusCountUnitsCatalogueOut)
async def list_repeat_loci_admin(
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> RepeatLocusCountUnitsCatalogueOut:
    """The repeat catalogue's loci, each with its cut-offs from the pinned STRchive release and
    QA's count correction there, and the corrections' history (their clinical audit chain)."""
    del user
    return RepeatLocusCountUnitsCatalogueOut(**await list_repeat_locus_count_units(session))


@router.put("/repeat-loci/{locus_id}/count-units", response_model=RepeatLocusCountUnitsSetOut)
async def set_repeat_locus_count_units_admin(
    locus_id: str,
    payload: RepeatLocusCountUnitsUpdate,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> RepeatLocusCountUnitsSetOut:
    """Record a catalogue locus's count correction.

    The correction is added to TRGT's count before every classification of a call at the
    locus. The reason is required, and the change is a
    hash-chained clinical audit event (chain ``system:repeat-loci``) with the record before
    and after, in the transaction that makes it.
    """
    return RepeatLocusCountUnitsSetOut(
        **await set_repeat_locus_count_units(
            session,
            locus_id=locus_id,
            count_offset=payload.count_offset,
            reason=payload.reason,
            user=user,
        )
    )
