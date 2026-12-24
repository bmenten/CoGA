from __future__ import annotations

from collections.abc import Mapping
import json
import logging
from typing import Any

from fastapi import HTTPException
from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import (
    FamilyImportDatasetSummary,
    FamilyImportValidationIssue,
    FamilyPackageValidationOut,
)
from .clickhouse_interval_tracks import (
    count_interval_track_source_rows,
    delete_interval_tracks,
)
from .clickhouse_variant_storage import (
    delete_family_small_variants,
    delete_family_structural_variants,
)
from .clinical_audit_service import audit_actor
from .family_structure_audit import (
    IMPORT_FAILED,
    record_family_deleted,
)
from .family_metadata_context import (
    FamilyMetadataContext,
    SampleMetadataContext,
    build_family_metadata_context,
)
from .family_lock_order import lock_family_for_deletion
from .family_project_variants import refuse_project_on_other_assembly
from .family_purpose import PATIENT, purpose_conflict_message
from .family_variant_write_lock import VARIANT_TYPES, lock_family_variant_writes
from .hpo_service import PHENOTYPES_ROLLED_BACK, PhenotypeImport, record_phenotypes_deleted_with_family
from .access_control import CurrentUser
from . import ped_service
from .raw_import_files_pg import (
    family_managed_files,
)

from .family_package_common import FamilyPackageBundle, ImportRefused, _issue
from .family_package_members import (
    SAME_INDIVIDUAL_NOT_MADE,
    _fetch_existing_family,
    family_member_differences,
    family_samples_held,
    member_values_conflict_message,
    members_differ_message,
    other_analyses_of,
    package_same_individual_links,
    same_individual_not_made,
    same_individual_not_made_message,
    same_individual_outside_message,
)
from .family_package_provenance import (
    _package_family_id,
    _package_members,
    _package_relationships,
    _register_package_provenance,
    shared_with_another_analysis,
)
from .family_package_roi import (
    _apply_manifest_indications,
    _keeps_family_roi,
    causal_variant_issues,
    indication_conflict_message,
)
from .family_package_flags import (
    IMPORT_UNFINISHED_KEY,
    ImportMark,
    ImportStateLeft,
    MARK_ANALYSIS_KEY,
    _completes,
    _scope_covers,
    failures_left_after,
    is_whole_family_entry,
    merged_imported_scopes,
    pending_datasets,
    read_unfinished_entries,
    whole_family_entry,
    whole_family_left,
)
from .family_package_marks import (
    _FAILURE_ROW_BY_UUID,
    _WITH_IMPORT_STATE,
    _mark_family_import_unfinished,
    _record_family_import_finished,
    _write_import_failure,
)


logger = logging.getLogger(__name__)


async def _take_package_pedigree(
    session: AsyncSession,
    *,
    family_id: str,
    bundle: FamilyPackageBundle,
    user: CurrentUser,
    overwrite: bool,
) -> None:
    """Give the existing family the package's pedigree (``family_structure_service.
    take_package_pedigree``): an update adds the members the family lacks, an overwrite makes the
    package's members and links the family's. A family that holds another analysis
    (``other_analyses_of``) keeps the members the import keeps, active with their links, and every
    value it knows of a member it holds: the package adds members and links, and fills unknown
    values. Committed; a structure change it cannot make (one made since it read the family, a
    sample ID another family holds) refuses the import."""
    # Imported here: family_structure_service imports this module.
    from .family_structure_service import take_package_pedigree

    members = _package_members(bundle)
    others = await other_analyses_of(session, family_id=family_id, analysis=bundle.manifest.analysis_key)
    try:
        await take_package_pedigree(
            session,
            family_id=family_id,
            members=members,
            relationships=_package_relationships(bundle, members),
            user=user,
            replace=overwrite,
            kept=others.kept,
            merge=bool(others),
        )
    except HTTPException as refused:
        raise ImportRefused(f"The family's pedigree could not take the package's members: {refused.detail}") from None


async def _ensure_family_from_ped(
    session: AsyncSession,
    *,
    bundle: FamilyPackageBundle,
    project_id: str | None,
    user: CurrentUser,
    validation: FamilyPackageValidationOut,
    conflict_mode: str = "cancel",
    import_mark: ImportMark | None = None,
    warnings: list[FamilyImportValidationIssue] | None = None,
) -> tuple[FamilyMetadataContext, bool]:
    """Create the package's family, or check the existing one may take the import, then
    register the package (provenance, ROI). Returns the family and whether it was created.
    What the import is to warn of (a region of interest that did not resolve) is added to
    ``warnings``.

    ``import_mark``, when given, is recorded before anything of the family is written: a
    new family is created with it, an existing one marked (committed) once its checks
    pass. If that cannot be done the import stops here, having written nothing."""
    resolved_project_id = await ped_service._resolve_accessible_project_id(session, user, project_id)
    family_id = _package_family_id(validation, bundle)
    existing = await _fetch_existing_family(session, family_id=family_id)
    created = existing is None
    added_project_link: tuple[str, str] | None = None
    misplaced, beside_region = await causal_variant_issues(
        session, bundle=bundle, project_id=resolved_project_id, family_id=family_id
    )
    if misplaced is not None:
        raise ImportRefused(misplaced)
    if existing is None:
        outside = await same_individual_outside_message(session, family_id=family_id, bundle=bundle)
        if outside is not None:
            raise ImportRefused(outside)
        await ped_service._ensure_sample_ids_are_available(session, bundle.ped.sample_ids)
        members = _package_members(bundle)
        relationships = _package_relationships(bundle, members)
        # Imported here: family_structure_service imports this module.
        from .family_structure_service import refuse_new_family_conflicts

        try:
            refuse_new_family_conflicts(members, relationships)
        except HTTPException as refused:
            raise ImportRefused(f"The package's members cannot be the family's pedigree: {refused.detail}") from None
        await ped_service._create_family(
            session,
            family_id=family_id,
            pedigree=bundle.ped.text,
            members=members,
            relationships=relationships,
            project_id=resolved_project_id,
            # Created with the import's entry: the family never exists without it.
            family_metadata=(
                {IMPORT_UNFINISHED_KEY: {import_mark.key: import_mark.entry()}}
                if import_mark is not None
                else None
            ),
            purpose=bundle.manifest.purpose or PATIENT,
            created_by=user.id,
            actor=audit_actor(user),
        )
        await session.commit()
    else:
        if conflict_mode == "cancel":
            raise ImportRefused(
                f"Family '{family_id}' already exists; choose update or overwrite to import data."
            )
        # The package's members are the pedigree the import reads (the owner's decision of
        # 2026-11-10): an update adds the members the family lacks and is refused when the
        # package changes one it holds (another sex or other parents) or lacks one; an
        # overwrite makes the package's members the family's pedigree. A family that holds
        # another analysis keeps every value it knows of a member (the owner's decision of
        # 2026-11-20): a package that states one otherwise is refused, whatever the mode,
        # before anything of the family is written.
        differences = await family_member_differences(
            session,
            family_id=family_id,
            ped=bundle.ped,
            analysis=bundle.manifest.analysis_key,
            members=_package_members(bundle),
        )
        if differences.conflicting:
            raise ImportRefused(member_values_conflict_message(family_id, differences.others, differences.conflicting))
        overwrite = conflict_mode == "overwrite"
        if not overwrite and not differences.kept_by_an_update:
            raise ImportRefused(members_differ_message(family_id, differences))
        outside = await same_individual_outside_message(
            session, family_id=family_id, bundle=bundle, overwrite=overwrite
        )
        if outside is not None:
            raise ImportRefused(outside)
        shared = shared_with_another_analysis(existing.get("metadata"), bundle)
        if shared is not None:
            raise ImportRefused(shared)
        purpose_conflict = purpose_conflict_message(
            family_id, held=existing["purpose"], stated=bundle.manifest.purpose
        )
        if purpose_conflict is not None:
            raise ImportRefused(purpose_conflict)
        indication_conflict = await indication_conflict_message(
            session, family_id=family_id, bundle=bundle, project_id=resolved_project_id
        )
        if indication_conflict is not None:
            raise ImportRefused(indication_conflict)
        # A member the package adds whose sample ID another family holds: refused here, before
        # the family is marked, not when the pedigree takes the members (which would leave the
        # import's datasets flagged as failed).
        held_ids = {str(sample_id) for sample_id in existing.get("sample_ids") or []}
        try:
            await ped_service._ensure_sample_ids_are_available(
                session, [sample_id for sample_id in bundle.ped.sample_ids if sample_id not in held_ids]
            )
        except HTTPException as refused:
            raise ImportRefused(f"The package's members cannot be the family's: {refused.detail}") from None
        # The package's same-individual links between two members the family holds already,
        # which the family lacks: an overwrite makes them (the links are the package's), an
        # update does not and says so.
        links = package_same_individual_links(bundle)
        not_made = (
            same_individual_not_made(links, held=await family_samples_held(session, family_id=family_id))
            if links
            else []
        )
        if not_made and not overwrite and warnings is not None:
            warnings.append(
                _issue(SAME_INDIVIDUAL_NOT_MADE, same_individual_not_made_message(not_made, family_id=family_id))
            )
        existing_uuid = str(existing["family_uuid"])
        if resolved_project_id is not None:
            # Check assembly compatibility under the family's write lock before marking the family.
            await lock_family_variant_writes(session, existing_uuid, VARIANT_TYPES, samples={})
            try:
                await refuse_project_on_other_assembly(session, existing_uuid, resolved_project_id)
            except HTTPException as refused:
                raise ImportRefused(str(refused.detail)) from None
        if import_mark is not None:
            # Before the first write of the family.
            await _mark_family_import_unfinished(
                session, family_uuid=existing_uuid, mark=import_mark
            )
        if differences or (overwrite and not_made):
            await _take_package_pedigree(session, family_id=family_id, bundle=bundle, user=user, overwrite=overwrite)
        if resolved_project_id is not None:
            # Re-verify under the variant-write lock in the same transaction as the insert so
            # no concurrent variant write on another assembly races the project link.
            await lock_family_variant_writes(session, existing_uuid, VARIANT_TYPES, samples={})
            try:
                await refuse_project_on_other_assembly(session, existing_uuid, resolved_project_id)
            except HTTPException as refused:
                raise ImportRefused(str(refused.detail)) from None
            inserted_link = (
                await session.execute(
                    text(
                        """
                        INSERT INTO family_projects (family_id, project_id)
                        VALUES (CAST(:family_uuid AS uuid), CAST(:project_id AS uuid))
                        ON CONFLICT DO NOTHING
                        RETURNING project_id::text
                        """
                    ),
                    {"family_uuid": existing_uuid, "project_id": resolved_project_id},
                )
            ).first()
            if inserted_link is not None:
                added_project_link = (existing_uuid, resolved_project_id)
            await session.commit()

    try:
        context = await build_family_metadata_context(
            session,
            family_identifier=family_id,
            user=user,
            project_id=resolved_project_id,
        )
        await _register_package_provenance(
            session,
            bundle=bundle,
            validation=validation,
            family_uuid=context.family_uuid,
            family_identifier=context.family_id,
            user=user,
            import_mode="new_family" if created else conflict_mode,
        )
        roi_issues = await _apply_manifest_indications(
            session,
            bundle=bundle,
            context=context,
            actor=audit_actor(user),
            actor_id=user.id,
            keep_family_roi=await _keeps_family_roi(session, family_id=context.family_id, bundle=bundle),
        )
    except Exception:
        if added_project_link is not None:
            link_family_uuid, link_project_id = added_project_link
            try:
                await session.rollback()
                await session.execute(
                    text(
                        """
                        DELETE FROM family_projects
                        WHERE family_id = CAST(:family_uuid AS uuid)
                          AND project_id = CAST(:project_id AS uuid)
                        """
                    ),
                    {"family_uuid": link_family_uuid, "project_id": link_project_id},
                )
                await session.commit()
            except Exception:  # noqa: BLE001 - best-effort rollback of the new project link
                logger.warning("Failed to roll back new family_projects link after registration error")
        raise
    if warnings is not None:
        warnings.extend([*beside_region, *roi_issues])
    return context, created


async def _delete_family_shell(
    session: AsyncSession,
    family_context: FamilyMetadataContext,
    user: CurrentUser | None = None,
    *,
    phenotype_import: PhenotypeImport,
) -> list[tuple[str, str]]:
    """Compensating cleanup for a failed import that created a fresh family.

    Removes the family's ClickHouse variant rows and the Postgres family shell
    (samples / members / other family-scoped rows cascade via ``ON DELETE
    CASCADE``) so a failed import leaves no orphan partial state. Mirrors the
    deletion recipe in ``ped_service``. The deletion is the family's last clinical audit
    event, as made by ``user``, the import's; the phenotypes the family goes with are
    recorded as removed just before it, as made by ``phenotype_import``, the failed import.

    Returns the kept copies of the family's files (a manifest CoGA kept for the import), read
    before its rows go: the caller unlinks them once the deletion has committed
    (``unlink_managed_files``), as an administrator's deletion does.
    """
    assembly_name = family_context.assembly_name
    family_uuid = family_context.family_uuid
    # The import that calls this holds the lock already; any other caller takes it here.
    await lock_family_variant_writes(session, family_uuid, VARIANT_TYPES)
    await lock_family_for_deletion(
        session, family_uuid=family_uuid, family_identifier=family_context.family_id
    )
    # Before anything of the family goes, in the transaction that deletes it: the
    # phenotypes it goes with, then its deletion, the last event of its chain.
    await record_phenotypes_deleted_with_family(
        session,
        family_uuid=family_uuid,
        family_identifier=family_context.family_id,
        origin=phenotype_import,
        change=PHENOTYPES_ROLLED_BACK,
    )
    await record_family_deleted(
        session,
        family_uuid=family_uuid,
        family_identifier=family_context.family_id,
        user=user,
        source=IMPORT_FAILED,
    )
    if assembly_name:
        try:
            await delete_family_small_variants(assembly_name, family_uuid)
            await delete_family_structural_variants(assembly_name, family_uuid)
            # Coverage/segment/haplotype interval tracks are keyed by family_guid in
            # a separate ClickHouse table; without this they survive the family delete
            # as orphan rows pointing at a now-deleted family.
            await delete_interval_tracks(assembly_name, family_uuid=family_uuid)
        except Exception:  # best-effort store cleanup
            logger.warning(
                "Failed to clear ClickHouse rows during import compensation for family %s",
                family_uuid,
                exc_info=True,
            )
    managed_files = await family_managed_files(session, family_uuid)
    await session.execute(
        text("DELETE FROM families WHERE id = CAST(:family_uuid AS uuid)"),
        {"family_uuid": family_uuid},
    )
    return managed_files


async def _flag_family_import_incomplete(
    session: AsyncSession,
    family_context: FamilyMetadataContext,
    *,
    failed_datasets: list[str],
    imported_datasets: list[str],
    scopes: Mapping[str, Any],
    analysis_type: str,
    job_id: str | None = None,
    import_key: str | None = None,
    imported_scopes: Mapping[str, Any] | None = None,
) -> None:
    """Stamp a family as import-incomplete after an import of the package record
    ``analysis_type`` that failed for some datasets and left the family in place: each
    failure records that analysis, whose sign-out it then gates (``MARK_ANALYSIS_KEY``).

    The family is left in place by an import that imported some datasets (a new family is
    deleted only when none imported), a failed update (it takes no snapshot: it skips what
    is there, so it replaced nothing), an overwrite whose snapshot could not be taken, and
    one whose restore was refused before its first delete (``FamilyRestoreRefused``). A
    restore that puts the family back leaves no flag, and one that fails part-way flags it
    through ``_flag_family_restore_failed``. Rather than let that state be silently
    queryable as if complete, record it in the family metadata so it is explicit and
    auditable.
    Best-effort and self-committing: a flag-write failure must not mask the original
    import failure.

    The flag names the import job (``job_id``, None for an import run outside a job):
    the job's record holds each dataset's error. The error texts are not copied here, as
    they can carry file paths and grow long. It records each failed dataset's scope (from
    ``scopes``, as ``dataset_scopes`` gives it) and, merged with a flag already there, keeps
    an earlier import's failures this import did not import again (``imported_scopes``),
    those of the same dataset under another scope too, each with the job that holds its
    error (``failed_scopes``; ``failed_jobs`` names each dataset's latest): the flag clears
    only once each failure has been imported again, for its scope, by an import that can
    complete it (``failures_left_after``).

    The import has ended, so its ``import_unfinished`` entry (``import_key``) goes in the
    same transaction: the family is never without one or the other. If the write fails,
    the entry stays and still marks the family. What it imported is added to the family's
    ``imported_scopes`` in the same transaction.

    Read back by report sign-out (``signout_import_state.import_incomplete_state``),
    which refuses a flagged family -- a sign-out of one of its analyses, for that analysis's
    failures and those of no analysis -- unless the signer acknowledges it with a reason, and
    by the family pages, which warn while it is set. Keep the payload's keys in step.
    """
    try:
        await _write_import_failure(
            session,
            family_uuid=family_context.family_uuid,
            failed_datasets=failed_datasets,
            imported_datasets=imported_datasets,
            job_id=job_id,
            analysis_type=analysis_type,
            import_key=import_key,
            scopes=scopes,
            imported_scopes=imported_scopes or {},
        )
    except Exception:  # flag write must not mask the import failure
        logger.warning(
            "Failed to flag family %s as import-incomplete",
            family_context.family_uuid,
            exc_info=True,
        )
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001 - best-effort; nothing else to do
            pass


async def _mark_family_import_restoring(
    session: AsyncSession,
    family_context: FamilyMetadataContext,
    mark: ImportMark,
) -> None:
    """Before a failed overwrite's restore: this import's entry becomes the whole-family
    one (``whole_family_entry``, over the family's active members: those of every analysis it
    holds, not only the package's), read and written under the family row's lock. The restore
    rewrites every table, whichever import wrote its rows, so a restore that fails part-way
    -- or a process that stops in it -- leaves the family marked until it has been
    imported again in full; one that puts the family back, or refuses to start, removes the
    entry. Best-effort: if it cannot be written, every dataset of this import is recorded
    as pending instead, and the flag of a restore that fails keeps the entry whole-family
    all the same (``_flag_family_restore_failed``)."""
    try:
        row = (
            await session.execute(
                text(_FAILURE_ROW_BY_UUID), {"family_uuid": family_context.family_uuid}
            )
        ).mappings().first()
        if row is None:
            raise LookupError("The family's row is gone")
        entry = whole_family_entry(
            mark,
            imported=row.get("imported_scopes"),
            unfinished=read_unfinished_entries(row["unfinished"]),
            family_samples=row.get("family_samples"),
        )
        await _mark_family_import_unfinished(
            session, family_uuid=family_context.family_uuid, mark=mark, entry=entry
        )
    except Exception:  # every dataset of the import recorded as pending instead
        logger.warning(
            "Failed to mark the restore of family %s as rewriting all of its data",
            family_context.family_uuid,
            exc_info=True,
        )
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001 - best-effort; nothing else to do
            pass
        await _record_family_import_finished(session, family_context, mark, ())


async def _flag_family_restore_failed(
    session: AsyncSession,
    family_context: FamilyMetadataContext,
    *,
    failed_datasets: list[str],
    job_id: str | None,
    mark: ImportMark,
    scopes: Mapping[str, Any],
) -> list[str] | None:
    """Flag a family whose failed overwrite's restore failed part-way (any way but
    refusing to start): ``failed_datasets`` (every dataset of the import) as failed and
    none as imported, and keep the import's ``import_unfinished`` entry as the
    whole-family one -- the restore may have removed the family's rows of any dataset,
    whichever import wrote them -- in one transaction under the row's lock. The gate then
    holds until each dataset the entry lists has been imported again with ``overwrite``.

    Returns the datasets the entry lists, or None when nothing could be written; the entry
    written before the restore (``_mark_family_import_restoring``) then stays. Best-effort,
    as ``_flag_family_import_incomplete``: a write that fails must not mask the import's
    failure."""
    try:
        entries = await _write_import_failure(
            session,
            family_uuid=family_context.family_uuid,
            failed_datasets=failed_datasets,
            imported_datasets=[],
            job_id=job_id,
            analysis_type=mark.analysis_type,
            import_key=mark.key,
            scopes=scopes,
            imported_scopes={},
            keep=mark,
        )
    except Exception:  # the flag write must not mask the import failure
        logger.warning(
            "Failed to flag family %s as import-incomplete after its restore failed",
            family_context.family_uuid,
            exc_info=True,
        )
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001 - best-effort; nothing else to do
            pass
        return None
    entry = (entries or {}).get(mark.key)
    return sorted(entry["datasets"]) if entry is not None else None


async def _clear_family_import_incomplete(
    session: AsyncSession,
    family_context: FamilyMetadataContext,
    *,
    analysis_type: str,
    import_key: str | None = None,
    rewritten: Mapping[str, Any] | None = None,
    imported: Mapping[str, Any] | None = None,
) -> ImportStateLeft | None:
    """After a fully-successful (re)import of the package record ``analysis_type``: remove
    what of the ``import_incomplete`` flag it imported again, and this import's
    ``import_unfinished`` entry (``import_key``).

    The flag shrinks by each failure this import imported again, in any mode, for the
    scope the failure records (``imported``: the scope of each dataset it imported, as
    ``dataset_scopes`` gives it), of its own analysis or of none (``_completes``), and goes
    with the last (``failures_left_after``); an import that does not import a failed
    dataset, or not for each scope it failed for, leaves it flagged, as does another
    analysis's import.

    An earlier import's entry goes when this import completed what that one may have left
    partly written: every dataset it had not finished is one this import imported again,
    replacing all of what that one was writing (``rewritten``: as ``imported``, but only
    for an ``overwrite``; an ``update`` replaces nothing, so passes none), an import of the
    same analysis (``_completes``), or it had finished them all. Any other entry stays. The
    whole-family entry of an import whose
    restore did not finish shrinks instead by what this import replaced, one dataset (and
    sample) at a time, and goes with the last (``whole_family_left``). Returns what is
    left, so the import can say why the family stays marked, or None when nothing could be
    cleared.

    What this import imported, and what an entry it removes had finished, is added to the
    family's ``imported_scopes``.

    Read and written under the row's lock, so no other mark written meanwhile is lost.
    Best-effort: a flag or an entry left in place keeps the family marked, the safe side.
    """
    replaced = dict(rewritten or {})
    try:
        row = (
            await session.execute(
                text(
                    "SELECT metadata -> 'import_incomplete' AS flag, "
                    "metadata -> 'import_unfinished' AS unfinished, "
                    "metadata -> 'imported_scopes' AS imported_scopes "
                    "FROM families WHERE id = CAST(:family_uuid AS uuid) FOR UPDATE"
                ),
                {"family_uuid": family_context.family_uuid},
            )
        ).mappings().first()
        stored_flag = row["flag"] if row is not None else None
        remaining: dict[str, Any] = {}
        recorded: list[tuple[str, Any]] = list((imported or {}).items())
        for key, entry in read_unfinished_entries(row["unfinished"] if row is not None else None).items():
            if key == import_key:
                continue
            if is_whole_family_entry(entry):
                left = whole_family_left(entry, replaced)
                if left is not None:
                    remaining[key] = left
                continue
            scopes = entry["scopes"]
            pending = pending_datasets(entry)
            if not pending or (
                _completes(analysis_type, entry[MARK_ANALYSIS_KEY])
                and all(_scope_covers(replaced.get(name), scopes.get(name)) for name in pending)
            ):
                # What it had finished stays the family's: this import replaced the rest.
                recorded.extend((name, scopes.get(name)) for name in sorted(set(entry["finished_datasets"])))
                continue
            remaining[key] = entry
        failures = failures_left_after(stored_flag, dict(imported or {}), analysis_type=analysis_type)
        holds = merged_imported_scopes(row.get("imported_scopes") if row is not None else None, recorded)
        await session.execute(
            text(
                f"""
                UPDATE families
                SET metadata = {_WITH_IMPORT_STATE}
                WHERE id = CAST(:family_uuid AS uuid)
                """
            ),
            {
                "family_uuid": family_context.family_uuid,
                "flag": json.dumps(failures.flag),
                "unfinished": json.dumps(remaining or None),
                "imported_scopes": json.dumps(holds or None),
            },
        )
        await session.commit()
        return ImportStateLeft(unfinished=remaining, failures=failures)
    except Exception:  # best-effort flag clear
        logger.warning(
            "Failed to clear import-incomplete flag for family %s",
            family_context.family_uuid,
            exc_info=True,
        )
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001 - best-effort; nothing else to do
            pass
        return None


def _enabled_dataset_summaries(validation: FamilyPackageValidationOut) -> list[FamilyImportDatasetSummary]:
    return [
        summary
        for summary in validation.datasets
        if summary.enabled and summary.status in {"valid", "warning"}
    ]


async def _register_only(summary: FamilyImportDatasetSummary, message: str) -> FamilyImportDatasetSummary:
    return summary.model_copy(
        update={
            "status": "registered",
            "message": message,
        }
    )


def _normalized_conflict_mode(value: str | None) -> str:
    return value if value in {"cancel", "update", "overwrite"} else "cancel"


def _execution_metadata(
    *,
    requested_family_id: str | None,
    conflict_mode: str,
) -> dict[str, Any]:
    return {
        "requested_family_id": requested_family_id,
        "conflict_mode": conflict_mode,
    }


def _merge_validation_metadata(
    validation: FamilyPackageValidationOut,
    metadata: dict[str, Any],
) -> FamilyPackageValidationOut:
    return validation.model_copy(
        update={
            "metadata": {
                **validation.metadata,
                **metadata,
            }
        }
    )


async def _existing_sample_ids(
    session: AsyncSession,
    sample_ids: list[str],
) -> list[str]:
    if not sample_ids:
        return []
    result = await session.execute(
        text(
            """
            SELECT sample_id
            FROM samples
            WHERE sample_id IN :sample_ids
            ORDER BY sample_id
            """
        ).bindparams(bindparam("sample_ids", expanding=True)),
        {"sample_ids": list(dict.fromkeys(sample_ids))},
    )
    return [str(row["sample_id"]) for row in result.mappings().all()]


async def _existing_package_entity_warnings(
    session: AsyncSession,
    *,
    family_id: str | None,
    sample_ids: list[str],
) -> list[FamilyImportValidationIssue]:
    warnings: list[FamilyImportValidationIssue] = []
    if family_id:
        existing_family = await _fetch_existing_family(session, family_id=family_id)
        if existing_family is not None:
            warnings.append(
                _issue(
                    "existing_family",
                    f"Family '{family_id}' already exists. Choose update, overwrite, or cancel before importing data.",
                )
            )
    existing_samples = await _existing_sample_ids(session, sample_ids)
    if existing_samples:
        preview = ", ".join(existing_samples[:10])
        suffix = "" if len(existing_samples) <= 10 else f", and {len(existing_samples) - 10} more"
        warnings.append(
            _issue(
                "existing_samples",
                f"Sample ID(s) already exist in the system: {preview}{suffix}.",
            )
        )
    return warnings


async def _interval_track_count(
    session: AsyncSession,
    *,
    sample_context: SampleMetadataContext,
    track_type: str,
    source: str | None = None,
) -> int:
    return await count_interval_track_source_rows(
        session,
        sample_uuid=sample_context.sample_uuid,
        track_type=track_type,
        source=source,
    )


async def _repeat_expansion_count(
    session: AsyncSession,
    *,
    sample_contexts: dict[str, SampleMetadataContext],
) -> int:
    sample_uuids = [context.sample_uuid for context in sample_contexts.values()]
    if not sample_uuids:
        return 0
    result = await session.execute(
        text(
            """
            SELECT COUNT(*)
            FROM repeat_expansions
            WHERE sample_id::text IN :sample_uuids
              AND source = 'trgt'
            """
        ).bindparams(bindparam("sample_uuids", expanding=True)),
        {"sample_uuids": sample_uuids},
    )
    return int(result.scalar_one() or 0)


async def _paraphase_count(
    session: AsyncSession,
    *,
    sample_context: SampleMetadataContext,
) -> int:
    result = await session.execute(
        text(
            """
            SELECT COUNT(*)
            FROM sample_paraphase_results
            WHERE sample_id = CAST(:sample_id AS uuid)
            """
        ),
        {"sample_id": sample_context.sample_uuid},
    )
    return int(result.scalar_one() or 0)
