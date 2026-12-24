from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from contextlib import AsyncExitStack, suppress
from datetime import datetime, timedelta, timezone
import logging
import os
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.postgres import get_postgres_sessionmaker
from ..schemas import (
    FamilyImportDatasetSummary,
    FamilyImportValidationIssue,
    FamilyPackageValidationOut,
)
from .access_control import CurrentUser, has_superuser_rights, is_admin_user
from .bed_service import precompute_family_haplotype_lineage
from .clickhouse_family_snapshot import (
    drop_import_backup_tables,
    is_job_owned,
    list_import_backup_tables,
    orphaned_import_backups,
)
from .family_metadata_context import (
    build_family_metadata_context,
    family_sample_contexts,
)
from .family_package_common import (
    FamilyRecordCallback,
    ImportRefused,
    PackageExecutionResult,
    ProgressCallback,
    _issue,
)
from .family_package_flags import ImportMark, dataset_scopes
from .family_package_import_datasets import (
    _import_family_datasets,
    _put_back_before_datasets,
)
from .family_package_import_messages import (
    FamilyImportNotRecorded,
    _check_queued_package_fingerprint,
    _failure_text,
)
from .family_package_jobs import (
    FAMILY_IMPORT_STALE_HEARTBEAT,
    _beat_family_import_job,
    _record_job_family,
    _update_job_progress,
    claim_next_family_import_job,
    running_family_import_job_ids,
)
from .family_package_marks import (
    _end_import_failed_before_datasets,
    _mark_family_import_unfinished,
)
from .family_package_provenance import _package_family_id
from .family_package_registration import (
    _enabled_dataset_summaries,
    _ensure_family_from_ped,
    _execution_metadata,
    _existing_package_entity_warnings,
    _merge_validation_metadata,
    _normalized_conflict_mode,
)
from .family_package_roi import (
    CAUSAL_VARIANT_MISPLACED,
    causal_variant_issues,
    manifest_indication_issues,
    package_assembly,
    warnings_as_imported,
)
from .family_package_source import package_folder_path
from .family_project_variants import copy_variants_to_linked_projects
from .family_variant_write_lock import (
    VariantWriteHoldLost,
    hold_family_import,
    hold_family_variant_writes,
    watch_family_variant_holds,
)
from .metadata_service import get_current_user_by_id
from .package_file_reads import validated_package
from .stored_values import dict_or_empty, list_or_empty
from .worker_tasks import stop_worker

logger = logging.getLogger(__name__)


FAMILY_IMPORT_WORKER_POLL_SECONDS = 2.0
# How often a running job's heartbeat is written, whatever its import is doing (waiting
# for another writer's locks, copying a snapshot): a heartbeat older than
# FAMILY_IMPORT_STALE_HEARTBEAT means the process running it has stopped, or could not
# write it; such an import is stopped when its heartbeat finds the job ended.
FAMILY_IMPORT_HEARTBEAT_SECONDS = 60.0
# An import whose heartbeat has not reached the database for this long stops itself where it
# is, as a stopped process does: half the stale window, so it has stopped well before a
# worker can take its job for stopped and another write of the family can start. Without it,
# an import would go on for as long as its heartbeat could not be written.
FAMILY_IMPORT_SELF_STOP = FAMILY_IMPORT_STALE_HEARTBEAT / 2
# How often a running import checks the connection that holds its family's variant-write
# locks: Postgres releases them with a lost connection, and an import that did not check
# would go on writing beside the next writer, unaware.
FAMILY_IMPORT_LOCK_CHECK_SECONDS = 10.0
# How long a beat or a lock check may take: one that has not answered by then counts as
# failed, so that a database that does not answer cannot hold the heartbeat up (a lost
# connection can take minutes to say so).
FAMILY_IMPORT_DATABASE_TIMEOUT = 30.0
# Why an import whose variant-write locks were lost was stopped, as its job records it.
LOCKS_LOST_ERROR = (
    "Stopped where it was: the connection that held the family's variant-write locks was "
    "lost, and Postgres released the locks with it, so another write of the family may have "
    "started. Nothing was restored; the family stays marked as not completely imported until "
    "it is imported again with overwrite."
)
# Why a job is not run, as its record says: the import runs as the account that requested
# it, and that account no longer exists, or has been deactivated, which ends its
# access at once (docs/security-posture.md), or is no longer a superuser or an administrator,
# as only they may queue an import (the import routes), or, for an overwrite, no longer an
# administrator. None names the account: the job does.
REQUESTER_GONE_ERROR = "Requesting user no longer exists"
REQUESTER_INACTIVE_ERROR = (
    "Not run: the account that requested this import has been deactivated, and an import runs "
    "as the account that requested it. Nothing of the family was written. To import the "
    "package, an active superuser or administrator queues it again."
)
REQUESTER_NOT_ADMIN_ERROR = (
    "Not run: the account that requested this import is no longer a superuser or an "
    "administrator, and an import runs only for one of them, as the account that requested it. "
    "Nothing of the family was written. To import the package, an active superuser or "
    "administrator queues it again."
)
# An overwrite queued by an account that is no longer an admin (REQ-SEC-002).
REQUESTER_CANNOT_OVERWRITE_ERROR = (
    "Not run: the account that requested this import is no longer an administrator, and only "
    "an administrator overwrites an existing family. Nothing of the family was written. To "
    "import the package, import it with update, or an active administrator queues the "
    "overwrite again."
)
# How long a backup table of an import run outside a job is kept: nothing records whether
# that import still runs (drop_orphaned_import_backups).
IMPORT_BACKUP_GRACE = timedelta(days=1)


async def execute_family_package_import(
    session: AsyncSession | None,
    *,
    folder_path: str | Path,
    project_id: str | None,
    dry_run: bool,
    user: CurrentUser | None,
    requested_family_id: str | None = None,
    conflict_mode: str = "cancel",
    progress: ProgressCallback | None = None,
    job_id: str | None = None,
    record_family: FamilyRecordCallback | None = None,
    manifest_text: str,
    queued_package_fingerprint: str | None = None,
    delivery: dict[str, Any] | None = None,
) -> PackageExecutionResult:
    """Run an import of the package in the local folder ``folder_path``, read where it lies.
    ``job_id`` is the import job running it, if any: an incomplete-import flag names it.
    ``record_family``, if given, is awaited with the family's identifier before anything
    of the family is written; if it raises, the import writes nothing. The job's runner
    records there the family a report sign-out finds the import by. ``progress`` is
    informational: what it fails to record changes nothing a sign-out reads.
    ``manifest_text`` is the manifest the job keeps, the one an approved delivery's package makes:
    the import reads no file of the folder as its manifest, and no PED.
    ``queued_package_fingerprint`` is the package fingerprint the job was queued with: the
    import writes nothing when the folder's differs (``_check_queued_package_fingerprint``).
    ``delivery`` is the delivery of a watched import folder the job imports, which the family's
    package record names."""
    # The existing family the request names, read as every ID is: without the whitespace
    # around it.
    requested_family_id = (requested_family_id or "").strip() or None
    # In a thread: the validation reads every package VCF whole that it has not read as it is
    # now, which for a genome's callset takes minutes, and the job's heartbeat beats meanwhile.
    assembly_name = None
    if session is not None:
        _assembly_id, assembly_name = await package_assembly(
            session, project_id=project_id, family_id=requested_family_id
        )
    validation, bundle = await validated_package(folder_path, manifest_text=manifest_text, assembly=assembly_name)
    conflict_mode = _normalized_conflict_mode(conflict_mode)
    request_metadata = _execution_metadata(
        requested_family_id=requested_family_id,
        conflict_mode=conflict_mode,
    )
    # The job's record is written from the validation's metadata as the import goes, so the
    # delivery it imports is merged in too: the job keeps naming it once it has run.
    if delivery is not None:
        request_metadata["delivery"] = delivery
    validation = _merge_validation_metadata(validation, request_metadata)
    logs = [f"Validated package path {package_folder_path(folder_path)}."]
    validation = _check_queued_package_fingerprint(validation, logs, queued=queued_package_fingerprint)
    if delivery is not None:
        logs.append(
            f"The package was delivered into a watched import folder (delivery {str(delivery.get('id'))[:8]}, "
            f"run {delivery.get('run_id') or 'not named'})."
        )
        if bundle is not None:
            bundle.delivery = delivery
    if requested_family_id and validation.family_id and requested_family_id != validation.family_id:
        validation = validation.model_copy(
            update={
                "valid": False,
                "errors": [
                    *validation.errors,
                    _issue(
                        "selected_family_mismatch",
                        f"Selected existing family '{requested_family_id}' does not match package family_id '{validation.family_id}'.",
                    ),
                ],
            }
        )
    if session is not None and hasattr(session, "execute") and bundle is not None:
        existing_warnings = await _existing_package_entity_warnings(
            session,
            family_id=validation.family_id,
            sample_ids=bundle.ped.sample_ids,
        )
        if existing_warnings:
            validation = validation.model_copy(
                update={"warnings": [*validation.warnings, *existing_warnings]}
            )
            if conflict_mode == "cancel" and not dry_run:
                validation = validation.model_copy(
                    update={
                        "valid": False,
                        "errors": [
                            *validation.errors,
                            _issue(
                                "existing_family_or_samples",
                                "Family or sample IDs already exist; choose update or overwrite to import data.",
                            ),
                        ],
                    }
                )
    if dry_run and session is not None and hasattr(session, "execute") and bundle is not None:
        # The import looks each indication's region of interest up when it registers the family,
        # and leaves the indication without one if it is not found, and it removes an indication of
        # the family's the manifest does not name (a family that holds another analysis keeps its
        # own): the dry run says so. It refuses a causal variant as the import does.
        family_id = _package_family_id(validation, bundle)
        indication_issues = await manifest_indication_issues(
            session, bundle=bundle, project_id=project_id, family_id=family_id
        )
        misplaced, beside_region = await causal_variant_issues(
            session, bundle=bundle, project_id=project_id, family_id=family_id
        )
        refused = [_issue(CAUSAL_VARIANT_MISPLACED, misplaced)] if misplaced is not None else []
        validation = validation.model_copy(
            update={
                "valid": validation.valid and not refused,
                "errors": [*validation.errors, *refused],
                "warnings": [*validation.warnings, *indication_issues, *beside_region],
            }
        )
    datasets = [summary.model_copy() for summary in validation.datasets]
    if progress is not None:
        await progress(validation, datasets, logs, validation.family_id)

    if validation.errors:
        logs.append("Package validation failed; no data were imported.")
        return PackageExecutionResult(
            validation=validation,
            datasets=datasets,
            logs=logs,
            family_id=validation.family_id,
            completed=False,
            error="Package validation failed",
        )
    if dry_run:
        logs.append("Dry run completed successfully; no data were imported.")
        return PackageExecutionResult(
            validation=validation,
            datasets=datasets,
            logs=logs,
            family_id=validation.family_id,
            completed=True,
        )
    if session is None or user is None or bundle is None:
        raise RuntimeError("A database session and user are required for non-dry-run imports")

    # A report sign-out finds a running import by the family its job records, and the
    # pedigree, samples and provenance below are written before the variant-write locks
    # are taken: until then the job is all that keeps a sign-out out (TF-06 H16). So the
    # family is recorded, committed, before anything of it is written, and an import that
    # cannot record it stops here, having written nothing.
    if record_family is not None:
        await record_family(_package_family_id(validation, bundle))
    # The family carries this import's entry in `import_unfinished` from before its first
    # write until the import ends, so an import whose process stops part-way (a restart, a
    # crash, out of memory: nothing below runs then) leaves the family marked, naming what
    # it had not finished. Registration records it, or the import stops having written
    # nothing.
    dataset_types = [summary.dataset_type for summary in _enabled_dataset_summaries(validation)]
    import_mark = ImportMark.begin(
        job_id=job_id,
        datasets=dataset_types,
        # The analysis whose sign-out the import's marks gate: its package's record.
        analysis_type=bundle.manifest.analysis_key,
        scopes=dataset_scopes(bundle, dataset_types),
    )
    # One import of the family at a time (``hold_family_import``), from before its registration to
    # its end, whichever worker runs it: the imports of two analyses of one family (each from a
    # package of its own) would otherwise interleave, one registering while the other writes or
    # restores the family. One that waits ends this session's reads first, so it waits holding
    # nothing.
    async def waiting() -> None:
        await session.commit()
        logs.append("Another import of the family is running: this import waits for it to end.")
        if progress is not None:
            await progress(validation, datasets, logs, validation.family_id)

    async with AsyncExitStack() as stack:
        await stack.enter_async_context(hold_family_import(_package_family_id(validation, bundle), waiting=waiting))
        logs.append("Registering family metadata and package provenance.")
        registration_warnings: list[FamilyImportValidationIssue] = []
        try:
            family_context, family_created = await _ensure_family_from_ped(
                session,
                bundle=bundle,
                project_id=project_id,
                user=user,
                validation=validation,
                conflict_mode=conflict_mode,
                import_mark=import_mark,
                warnings=registration_warnings,
            )
        except Exception:
            # Failed before its first dataset: if it had marked the family, the mark becomes
            # the import_incomplete flag, naming its datasets as failed (it wrote none).
            await _end_import_failed_before_datasets(
                session, family_id=_package_family_id(validation, bundle), mark=import_mark
            )
            raise
        sample_contexts = family_sample_contexts(family_context)
        logs.append(
            f"Family {family_context.family_id} is registered with {len(sample_contexts)} sample(s)."
        )
        warnings = await warnings_as_imported(
            session, family_id=family_context.family_id, bundle=bundle, warnings=validation.warnings
        )
        if registration_warnings or warnings != validation.warnings:
            # What the import did, or did not do, to the family's indications
            # (``_apply_manifest_indications``): in the import's result, with the package's warnings.
            validation = validation.model_copy(update={"warnings": [*warnings, *registration_warnings]})
            logs.append("The family's indications need checking: see the warnings.")
        if progress is not None:
            await progress(validation, datasets, logs, family_context.family_id)

        # One write of the family's variants at a time, and this import is one write from its
        # snapshot to its restore: it commits after its datasets, and a restore puts back the
        # family's rows as they were before the import, so a write that ran in between would
        # be undone. The locks are held for the whole run on the import lock's connection; the
        # dataset loaders take none of their own for this family. Taken after the family's
        # registration has committed, so this session holds no lock another writer waits for.
        try:
            await stack.enter_async_context(
                hold_family_variant_writes(
                    family_context.family_uuid,
                    samples={sample.sample_uuid: sample.sample_id for sample in sample_contexts.values()},
                )
            )
            # The entry is written again now that this import holds the family's variant
            # writes, before its first dataset: while it waited, another import of the
            # family may have completed and removed it, its overwrite having replaced what
            # the entry listed. No other import's ending runs while this one holds them.
            await _mark_family_import_unfinished(
                session, family_uuid=family_context.family_uuid, mark=import_mark
            )
            # Each project an existing family is linked to gets the callsets it holds none
            # of, before the snapshot (in the dataset loop), so a restore keeps them: the
            # import writes only its own datasets, under each of the family's projects, and
            # an update leaves out those stored. A project the import linked the family to
            # would otherwise show only what the import wrote (the owner's decisions of
            # 2026-11-10: before the snapshot, at every import).
            if not family_created and await copy_variants_to_linked_projects(
                session, family_context.family_uuid, family_context.assembly_name
            ):
                logs.append(
                    "Copied the family's stored variants to the projects it is linked to "
                    "that held none of them."
                )
        except Exception:
            # None of its datasets ran: an existing family's package record of the analysis,
            # and what the registration wrote of its samples, are put back, so the record does
            # not name a delivery whose data was never imported.
            if not family_created:
                await _put_back_before_datasets(session, family_context, bundle)
            await _end_import_failed_before_datasets(
                session, family_id=family_context.family_id, mark=import_mark
            )
            raise
        result = await _import_family_datasets(
            session,
            bundle=bundle,
            validation=validation,
            datasets=datasets,
            logs=logs,
            family_context=family_context,
            family_created=family_created,
            sample_contexts=sample_contexts,
            conflict_mode=conflict_mode,
            progress=progress,
            job_id=job_id,
            import_mark=import_mark,
            user=user,
        )
    return result




def _log_unrecorded_job_end(job_id: str, outcome: str) -> None:
    """Say in the log how an import ended that its job could not record: the update matched
    no row. Names the job and the outcome only, nothing of the import."""
    logger.warning(
        "Family package import job %s ended %s, but its job could not record it: the update "
        "matched no row, as the job is no longer this worker's (another worker ended it as "
        "interrupted, or claimed it again). The job keeps the record it has.",
        job_id,
        outcome,
    )


async def _end_job_after_lost_locks(
    session_factory: Callable[[], Any], *, job_id: str, worker_id: str
) -> None:
    """End the job of an import stopped where it was because the connection holding its
    family's variant-write locks was lost: failed, with why, and its family left as a stopped
    process leaves it (its ``import_unfinished`` entry stays). Nothing is restored, since
    another write of the family may have run since the locks went, and the backups its
    import made are dropped, as those of an interrupted job are. An end the job cannot record
    is said in the log; a worker ends the job once its heartbeat is stale."""
    logger.warning(
        "Family package import job %s was stopped where it was: the connection that held its "
        "family's variant-write locks was lost, so another write of the family may have started. "
        "Nothing was restored, and the family stays marked as not completely imported.",
        job_id,
    )
    try:
        async with session_factory() as end_session:
            recorded = await _update_job_progress(
                end_session,
                job_id=job_id,
                worker_id=worker_id,
                status="failed",
                error=LOCKS_LOST_ERROR,
                completed=True,
            )
    except Exception:
        logger.warning("Could not record the end of import job %s", job_id, exc_info=True)
        recorded = False
    if not recorded:
        _log_unrecorded_job_end(job_id, "failed")
        return
    try:
        await drop_import_backup_tables(await list_import_backup_tables(owner=job_id))
    except Exception:  # left for the startup sweep (drop_orphaned_import_backups)
        logger.warning("Could not drop the backup tables of import job %s", job_id, exc_info=True)


async def run_family_import_job(
    *,
    job_id: str,
    worker_id: str,
) -> None:
    """Run a claimed job's import while its heartbeat is written, and record how it ended.

    The import runs as the account that requested the job. A job whose account no longer
    exists, has been deactivated or is no longer an administrator is not run: it ends failed,
    saying why (``REQUESTER_GONE_ERROR``, ``REQUESTER_INACTIVE_ERROR``,
    ``REQUESTER_NOT_ADMIN_ERROR``), having written nothing.

    When the heartbeat finds the job no longer this worker's -- it went stale, as the
    process could not write it for FAMILY_IMPORT_STALE_HEARTBEAT, and another worker ended
    the job as interrupted or claimed it again -- it stops the import where it is, as a
    stopped process would be: none of the import's fail-clean runs and it writes nothing
    more, so its family keeps the import's ``import_unfinished`` entry, as the job's
    "Interrupted" record says, and the variant-write locks go with their connection. A
    progress or final update of the job that matches no row is said in the log.

    The heartbeat stops the import the same way, by itself, when its beats have not reached
    the database for FAMILY_IMPORT_SELF_STOP, before a worker can take the job for stopped,
    and when the connection holding the family's variant-write locks is gone: the job of
    the latter is ended failed (``LOCKS_LOST_ERROR``), and nothing is restored, since
    another write of the family may have run once the locks went.
    """
    session_factory = get_postgres_sessionmaker()
    async with session_factory() as session:
        job_result = await session.execute(
            text(
                """
                SELECT
                    id::text AS id,
                    submitted_path,
                    project_id::text AS project_id,
                    dry_run,
                    requested_by_id::text AS requested_by_id,
                    metadata,
                    logs,
                    manifest_text,
                    package_fingerprint
                FROM family_import_jobs
                WHERE id = CAST(:job_id AS uuid)
                  AND worker_id = :worker_id
                  AND status = 'validating'
                """
            ),
            {"job_id": job_id, "worker_id": worker_id},
        )
        job_row = job_result.mappings().first()
        if job_row is None:
            return
        # A job claimed again after its worker stopped keeps what its earlier attempt
        # logged: this run's lines follow them rather than replace them.
        earlier_logs = [str(line) for line in list_or_empty(job_row.get("logs"))]
        # Set by the heartbeat once it has found the job no longer this worker's, and by
        # the import once it has ended and only its end is left to record.
        job_lost = asyncio.Event()
        ending = asyncio.Event()
        # Set by the heartbeat when it stops the import itself: its beats have not reached
        # the database for FAMILY_IMPORT_SELF_STOP, or the connection holding the family's
        # variant-write locks is gone.
        beat_lost = asyncio.Event()
        locks_lost = asyncio.Event()
        loop = asyncio.get_running_loop()

        async def keep_alive(run: asyncio.Task[None], check_holds: Callable[[], Awaitable[None]]) -> None:
            # The heartbeat, whatever the import is doing (waiting for another writer's
            # locks, copying a snapshot): a stale one means this process has stopped or
            # cannot write it, and the worker that finds it so ends the job or runs it
            # again. A beat that fails is logged and tried again; once none has reached the
            # database for FAMILY_IMPORT_SELF_STOP, the import stops itself where it is,
            # before a worker can take the job for stopped. One that matches no row finds
            # the job no longer this worker's: the import, which may have gone on meanwhile,
            # is stopped where it is -- unless it has ended, and only its end is left to
            # record (an end the job cannot record is said in the log). Between beats, every
            # FAMILY_IMPORT_LOCK_CHECK_SECONDS, each connection holding the family's locks (its
            # import lock, its variant-write locks) is checked, and the import stopped where it
            # is when one is gone.
            tick = min(FAMILY_IMPORT_HEARTBEAT_SECONDS, FAMILY_IMPORT_LOCK_CHECK_SECONDS)
            last_beat = loop.time()
            next_beat = last_beat + FAMILY_IMPORT_HEARTBEAT_SECONDS
            while True:
                await asyncio.sleep(tick)
                try:
                    await asyncio.wait_for(check_holds(), FAMILY_IMPORT_DATABASE_TIMEOUT)
                except (VariantWriteHoldLost, TimeoutError):
                    logger.warning(
                        "Family package import job %s lost the connection that held its "
                        "family's import or variant-write locks",
                        job_id,
                        exc_info=True,
                    )
                    if not ending.is_set():
                        locks_lost.set()
                        run.cancel()
                    return
                if loop.time() < next_beat:
                    continue
                next_beat = loop.time() + FAMILY_IMPORT_HEARTBEAT_SECONDS
                try:
                    async with asyncio.timeout(FAMILY_IMPORT_DATABASE_TIMEOUT):
                        async with session_factory() as heartbeat_session:
                            still_ours = await _beat_family_import_job(
                                heartbeat_session, job_id=job_id, worker_id=worker_id
                            )
                except Exception:
                    logger.warning("Family package import heartbeat failed", exc_info=True)
                    if (
                        loop.time() - last_beat >= FAMILY_IMPORT_SELF_STOP.total_seconds()
                        and not ending.is_set()
                    ):
                        beat_lost.set()
                        run.cancel()
                        return
                    continue
                last_beat = loop.time()
                if not still_ours:
                    if not ending.is_set():
                        job_lost.set()
                        run.cancel()
                    return

        async def record_family(family_id: str) -> None:
            # The job reads `running` on the family, committed, before the import writes
            # anything of it: a report sign-out finds the import by that, and nothing else
            # keeps a sign-out out until the import holds the family's variant-write locks.
            # If it cannot be recorded the import stops, having written nothing, and the job
            # is ended failed (the except below); a job that cannot be ended either stays
            # claimed, until a worker claims it again and runs it from the start.
            try:
                async with session_factory() as job_session:
                    recorded = await _record_job_family(
                        job_session, job_id=job_id, worker_id=worker_id, family_id=family_id
                    )
            except Exception as exc:
                raise FamilyImportNotRecorded(
                    f"Stopped before writing family {family_id}: the import job could not "
                    f"record it as the family it imports ({type(exc).__name__}), so nothing "
                    "of it was written. Re-run the import."
                ) from exc
            if not recorded:
                # Another worker claimed the job once its heartbeat went stale: the job is
                # that worker's, and this one neither runs nor ends it.
                raise FamilyImportNotRecorded(
                    f"Stopped before writing family {family_id}: the import job is no "
                    "longer this worker's (another worker claimed it), so nothing of it "
                    "was written."
                )

        progress_lost = False

        async def progress(
            validation: FamilyPackageValidationOut | None,
            datasets: list[FamilyImportDatasetSummary],
            logs: list[str],
            family_id: str | None,
        ) -> None:
            # Informational, so best-effort: the validation findings, the logs, the dataset
            # summaries and the heartbeat. A sign-out reads the job's status and family,
            # which only record_family sets before the import writes anything, and this
            # leaves as they are.
            nonlocal progress_lost
            try:
                async with session_factory() as progress_session:
                    recorded = await _update_job_progress(
                        progress_session,
                        job_id=job_id,
                        worker_id=worker_id,
                        family_id=family_id,
                        validation=validation,
                        datasets=datasets,
                        logs=[*earlier_logs, *logs],
                    )
            except Exception:
                logger.exception("Family package import progress update failed")
                return
            if not recorded and not progress_lost:
                # Said once: the import reports often, and its heartbeat stops it soon.
                progress_lost = True
                logger.warning(
                    "Family package import job %s: a progress update matched no row, as the "
                    "job is no longer this worker's (another worker ended it as interrupted, "
                    "or claimed it again). The job's record no longer follows the import.",
                    job_id,
                )

        async def record_end(outcome: str, **fields: Any) -> None:
            # The import has ended: only this update is left, which the heartbeat lets be.
            ending.set()
            if not await _update_job_progress(
                session,
                job_id=job_id,
                worker_id=worker_id,
                status=outcome,
                completed=True,
                **fields,
            ):
                _log_unrecorded_job_end(job_id, outcome)

        async def run_import() -> None:
            # The import runs as the account that requested it, found by its id: its e-mail
            # address may have changed since, or be another account's by now. It
            # does not run once that account is gone or deactivated, which ends the account's
            # access at once, nor once it is no longer an administrator, which only the
            # import routes check (the import itself checks the project's access only):
            # the job ends failed, saying why, before anything of the family is
            # written. The account is checked here, as the import starts, and again when a
            # job still validating is claimed again: one deactivated or demoted while its
            # import runs has that import run to its end.
            requester = job_row.get("requested_by_id")
            user = await get_current_user_by_id(session, str(requester)) if requester else None
            if user is None:
                raise ImportRefused(REQUESTER_GONE_ERROR)
            if not user.is_active:
                raise ImportRefused(REQUESTER_INACTIVE_ERROR)
            if not has_superuser_rights(user):
                raise ImportRefused(REQUESTER_NOT_ADMIN_ERROR)
            job_metadata = dict_or_empty(job_row.get("metadata"))
            # The queue records the conflict mode with every job (queue_family_import_job).
            conflict_mode = str(job_metadata["conflict_mode"])
            # Overwriting an existing family replaces its data: an admin's, as every
            # replacement and deletion of a family's data is (REQ-SEC-002). A superuser imports
            # new families and adds missing datasets; the route refuses them the overwrite, and
            # so does the job of an admin demoted to superuser since it queued one.
            if (
                conflict_mode == "overwrite"
                and not bool(job_row["dry_run"])
                and not is_admin_user(user)
            ):
                raise ImportRefused(REQUESTER_CANNOT_OVERWRITE_ERROR)
            result = await execute_family_package_import(
                session,
                folder_path=str(job_row["submitted_path"]),
                project_id=str(job_row["project_id"]) if job_row.get("project_id") else None,
                dry_run=bool(job_row["dry_run"]),
                user=user,
                requested_family_id=job_metadata.get("requested_family_id"),
                conflict_mode=conflict_mode,
                progress=progress,
                job_id=job_id,
                record_family=record_family,
                # A job queued without one reads an empty manifest, which validation refuses.
                manifest_text=str(job_row.get("manifest_text") or ""),
                queued_package_fingerprint=job_row.get("package_fingerprint"),
                delivery=job_metadata.get("delivery") if isinstance(job_metadata.get("delivery"), dict) else None,
            )
            if result.error:
                await record_end(
                    "failed",
                    family_id=result.family_id,
                    validation=result.validation,
                    datasets=result.datasets,
                    logs=[*earlier_logs, *result.logs],
                    error=result.error,
                )
                return
            # Warm the genome-overview lineage cache so the first view is instant and
            # precise (precise relative colours genome-wide). Best-effort and run
            # once per import: a failure here simply leaves the overview on its fast
            # grey-relatives fallback, so it must never fail the import.
            if result.family_id and not bool(job_row["dry_run"]):
                try:
                    lineage_context = await build_family_metadata_context(
                        session, family_identifier=str(result.family_id), user=user
                    )
                    stored_blocks = await precompute_family_haplotype_lineage(session, lineage_context)
                    if stored_blocks is None:
                        logger.info(
                            "Haplotype lineage precompute of import job %s skipped: a write of the "
                            "family's variants is running; the next edit or refused PGT sign-out runs it again",
                            job_id,
                        )
                    else:
                        logger.info(
                            "Precomputed genome-wide haplotype lineage for the family of import "
                            "job %s: %s blocks",
                            job_id,
                            stored_blocks,
                        )
                except Exception:  # precompute is best-effort
                    logger.exception(
                        "Haplotype lineage precompute failed for the family of import job %s; "
                        "genome overview will use the fast grey-relatives fallback",
                        job_id,
                    )
                    await session.rollback()
            await record_end(
                "completed",
                family_id=result.family_id,
                validation=result.validation,
                datasets=result.datasets,
                logs=[*earlier_logs, *result.logs],
            )

        # The import runs as a task of its own, so that its heartbeat can stop it without
        # stopping this worker; the heartbeat checks the locks the import holds.
        with watch_family_variant_holds() as check_holds:
            run = asyncio.create_task(run_import())
            heartbeat = asyncio.create_task(keep_alive(run, check_holds))
        try:
            await run
        except asyncio.CancelledError:
            this_worker = asyncio.current_task()
            if this_worker is None or this_worker.cancelling():
                raise
            # Stopped by its heartbeat, not by this worker's own stop.
            if job_lost.is_set():
                logger.warning(
                    "Family package import job %s was stopped where it was: the job is no "
                    "longer this worker's (another worker ended it as interrupted, or claimed "
                    "it again), so the import wrote nothing more and left its family as a "
                    "stopped process does.",
                    job_id,
                )
                return
            if beat_lost.is_set():
                logger.warning(
                    "Family package import job %s stopped itself where it was: its heartbeat "
                    "had not reached the database for %d minutes, and a worker takes a job "
                    "whose heartbeat is %d minutes old for stopped. The import wrote nothing "
                    "more and left its family as a stopped process does; the job is ended as "
                    "interrupted once a worker finds its heartbeat stale.",
                    job_id,
                    FAMILY_IMPORT_SELF_STOP.total_seconds() // 60,
                    FAMILY_IMPORT_STALE_HEARTBEAT.total_seconds() // 60,
                )
                return
            if locks_lost.is_set():
                await _end_job_after_lost_locks(session_factory, job_id=job_id, worker_id=worker_id)
                return
            raise
        except Exception as exc:
            logger.exception("Family package import job %s failed", job_id)
            await session.rollback()
            # Ends the job only while it is this worker's: the update names the worker. Its
            # error is CoGA's own refusal, or names the error by its kind.
            if not await _update_job_progress(
                session,
                job_id=job_id,
                worker_id=worker_id,
                status="failed",
                error=_failure_text(exc, failed="The import"),
                completed=True,
            ):
                _log_unrecorded_job_end(job_id, "failed")
            raise
        finally:
            heartbeat.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat


async def handle_claimed_family_import_job(job_row: Mapping[str, Any], *, worker_id: str) -> None:
    """Do what a claimed job needs: run it, or, when the claim ended it as interrupted (its
    heartbeat went stale while its import was running on the family), drop the backup
    tables that import made of the family and could not drop itself: its process stopped,
    or its heartbeat stops it once it finds the job ended, and a restore it reaches before
    then deletes nothing without them."""
    if job_row["status"] == "validating":
        await run_family_import_job(job_id=str(job_row["id"]), worker_id=worker_id)
        return
    logger.warning(
        "Family package import job %s stopped part-way; ended it as interrupted",
        job_row["id"],
    )
    try:
        dropped = await drop_import_backup_tables(
            await list_import_backup_tables(owner=str(job_row["id"]))
        )
    except Exception:  # left for the startup sweep (drop_orphaned_import_backups)
        logger.warning(
            "Could not drop the backup tables of stopped import job %s", job_row["id"], exc_info=True
        )
        return
    if dropped:
        logger.info(
            "Dropped %d backup table(s) of stopped import job %s", len(dropped), job_row["id"]
        )


async def drop_orphaned_import_backups(*, grace: timedelta = IMPORT_BACKUP_GRACE) -> list[str]:
    """Drop the import backup tables no running import owns; returns those dropped.

    Run at startup. The worker that ends a stopped job drops its backups, so this finds
    those left when that failed, or when the import ran outside a job (kept for ``grace``,
    as nothing records whether it still runs): see ``orphaned_import_backups``.
    Best-effort: a failure is logged and the tables are left for the next start.
    """
    try:
        tables = await list_import_backup_tables()
        job_owners = {table.owner for table in tables if is_job_owned(table)}
        running: set[str] = set()
        if job_owners:
            async with get_postgres_sessionmaker()() as session:
                running = await running_family_import_job_ids(session, job_owners)
        orphaned = orphaned_import_backups(
            tables, running_jobs=running, now=datetime.now(timezone.utc), grace=grace
        )
        dropped = await drop_import_backup_tables(orphaned)
    except Exception:  # never stops the start
        logger.warning("Could not drop the orphaned import backup tables", exc_info=True)
        return []
    if dropped:
        logger.info("Dropped %d orphaned import backup table(s)", len(dropped))
    return dropped


async def family_package_import_worker(stop_event: asyncio.Event | None = None) -> None:
    session_factory = get_postgres_sessionmaker()
    worker_id = f"{os.getpid()}-{uuid4().hex}"
    while True:
        if stop_event is not None and stop_event.is_set():
            return
        try:
            async with session_factory() as session:
                job_row = await claim_next_family_import_job(session, worker_id=worker_id)
            if job_row is None:
                await asyncio.sleep(FAMILY_IMPORT_WORKER_POLL_SECONDS)
                continue
            # Which worker, of which process, took which job: the job's record names its
            # worker only until the job ends.
            logger.info(
                "Package-import worker %s claimed job %s (it was %s)",
                worker_id,
                job_row["id"],
                job_row.get("claimed_from"),
            )
            await handle_claimed_family_import_job(job_row, worker_id=worker_id)
        except asyncio.CancelledError:
            raise
        except Exception:  # pragma: no cover
            logger.exception("Family package import worker encountered an unexpected error")
            await asyncio.sleep(FAMILY_IMPORT_WORKER_POLL_SECONDS)


stop_family_package_import_worker = stop_worker
