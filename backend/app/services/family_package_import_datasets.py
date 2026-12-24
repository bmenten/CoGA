"""Dataset execution, rollback/restore orchestration, and post-import cleanup for package imports."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import suppress
import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import describe_error, own_error_message
from ..schemas import (
    FamilyImportDatasetSummary,
    FamilyPackageValidationOut,
)
from .access_control import CurrentUser
from .analysis_pregnancy import PREGNANCY_FACTS_NOT_TAKEN, take_package_pregnancy
from .clickhouse_family_snapshot import (
    FamilyRestoreRefused,
    discard_family_clickhouse_snapshot,
    restore_family_clickhouse_state,
    snapshot_family_clickhouse_state,
)
from .clinvar_concordance import with_clinvar_concordances
from .family_metadata_context import FamilyMetadataContext, SampleMetadataContext
from .family_package_common import (
    DatasetLeftMissing,
    FamilyPackageBundle,
    PackageExecutionResult,
    ProgressCallback,
    _issue,
)
from .family_package_datasets import _import_dataset
from .family_package_flags import (
    ImportMark,
    _FINISHED_DATASET_STATUSES,
    _IMPORTED_DATASET_STATUSES,
    datasets_brought_again,
    imported_dataset_scopes,
    is_whole_family_entry,
    scope_with_samples,
)
from .family_package_import_messages import (
    PACKAGE_CHANGED_DURING_IMPORT,
    _datasets_set_out,
    _fail_datasets_of_changed_package,
    _failure_text,
    _package_changed_since_validation,
    _record_left_by_restore,
    _restore_failed_message,
    _still_failed_message,
    _still_not_restored_message,
    _still_unfinished_message,
    _still_unwritten_message,
)
from .family_package_marks import (
    _end_family_import_unfinished,
    _end_import_failed_before_datasets,
    _record_family_import_finished,
    unfinished_entry_writer,
)
from .family_package_provenance import _record_package_reference
from .family_package_qc import clear_analysis_import_records
from .family_package_raw_files import put_back_family_package_record
from .family_package_registration import (
    _clear_family_import_incomplete,
    _delete_family_shell,
    _enabled_dataset_summaries,
    _flag_family_import_incomplete,
    _flag_family_restore_failed,
    _mark_family_import_restoring,
)
from .family_package_source import package_folder_path
from .hpo_service import PACKAGE_IMPORT, PhenotypeImport
from .import_progress import DatasetTimer
from .postgres_family_snapshot import (
    restore_family_postgres_state,
    snapshot_family_postgres_state,
)
from .raw_import_files_pg import unlink_managed_files
from .reviewed_variant_changes import record_interrupted_overwrites, record_reviewed_variant_changes

logger = logging.getLogger(__name__)


async def _put_back_before_datasets(
    session: AsyncSession, family_context: FamilyMetadataContext, bundle: FamilyPackageBundle
) -> bool:
    """Put back the package record of the analysis an import of an existing family registered and
    the keys it wrote of the family's samples (``put_back_family_package_record``): the import
    failed before its first dataset. Best-effort: a record left names the import's delivery, so
    the caller then flags the family import-incomplete, the safe side. True when it was put back."""
    try:
        with suppress(Exception):
            await session.rollback()
        await put_back_family_package_record(
            session, family_context.family_uuid, bundle.manifest.analysis_key
        )
        return True
    except Exception:  # the caller flags the family
        logger.warning(
            "Could not put back the package record of family %s after its import failed before "
            "its first dataset",
            family_context.family_uuid,
            exc_info=True,
        )
        with suppress(Exception):
            await session.rollback()
        return False


async def _import_family_datasets(
    session: AsyncSession,
    *,
    bundle: FamilyPackageBundle,
    validation: FamilyPackageValidationOut,
    datasets: list[FamilyImportDatasetSummary],
    logs: list[str],
    family_context: FamilyMetadataContext,
    family_created: bool,
    sample_contexts: dict[str, SampleMetadataContext],
    conflict_mode: str,
    progress: ProgressCallback | None,
    job_id: str | None,
    user: CurrentUser,
    import_mark: ImportMark | None = None,
) -> PackageExecutionResult:
    """Import the package's datasets into the registered family, and leave it complete,
    restored to its state before the import, or flagged import-incomplete. ``user`` is the
    import's, who a compensating deletion of a new family is recorded as made by.

    ``import_mark`` is this import's entry in the family's ``import_unfinished``: each
    dataset it finishes is recorded there as it goes, and the entry is removed when the
    import ends, whichever way, but one: after a restore that failed part-way it stays,
    naming every dataset of the family. If the import's process stops first, the entry
    stays.

    Each change of the family's phenotypes it makes (the package's, a restore putting them
    back, the family it created removed again) is on the family's clinical audit trail as
    made by ``user``, who runs the import.

    After each dataset the local package folder's fingerprint is taken again. When it differs
    from the one the validation took before reading the folder, the package changed while it
    was imported, and what the import read may be partly the package as it was and partly as
    it is now: the import stops, and is undone (the owner's decision of 2026-11-05). Every
    dataset it wrote, or had still to run, counts as failed: a family it created is removed
    with everything of it; an existing family's datasets are put back from the snapshot taken
    before the loop (for an update as for an overwrite, when the package has a fingerprint),
    and its package record as it was (its ``previous_import``). Where the family cannot be
    put back, it is flagged import-incomplete, as for any failed import. The job ends failed
    with ``package_changed_during_import``, and the package list offers the folder again."""
    import_key = import_mark.key if import_mark is not None else None
    # The analysis each mark this import leaves is of: its package's record.
    analysis_type = bundle.manifest.analysis_key
    # The import as the phenotypes' audit events name it: who runs it, the package (by the
    # folder it was read from, as its log says) and its job.
    phenotype_import = PhenotypeImport(
        user=user,
        via=PACKAGE_IMPORT,
        source=package_folder_path(bundle.root),
        job_id=job_id,
    )
    # What the import records each dataset as replacing (dataset_scopes), from before its
    # first write: each importer is handed its dataset's (an SNV family VCF is stored as
    # the callset its scope names).
    mark_scopes: Mapping[str, Any] = import_mark.scopes if import_mark is not None else {}
    # The scope a failed dataset is flagged for where its failure may have removed the data
    # of samples it does not name (DatasetLeftMissing): its own, with theirs.
    failed_scopes: dict[str, Any] = {}
    finished: set[str] = set()
    # The samples of each dataset an update left as they were, their rows being there
    # (``DatasetImportJob.skipped_samples``).
    skipped_samples: dict[str, set[str]] = {}
    # Overwrite of a PRE-EXISTING family is delete-then-insert, so a mid-import failure
    # can destroy the family's prior data. Snapshot it first so a failed overwrite is
    # atomically rolled back to the pre-import state instead of only being
    # flagged import-incomplete. Two stores are captured: the ClickHouse variant/interval
    # rows, and the Postgres rows the dataset loop writes (repeats / paraphase / interval
    # sources / HPO / annotation manifest) — the importers commit those per-dataset, so a
    # later failure would otherwise leave them out of sync with the restored variants.
    # Overwrite mode is destructive before the first dataset finishes, so a pre-overwrite
    # snapshot is mandatory and fails closed if backup creation fails (leaving prior data
    # untouched). Update mode is skip-if-exists and snapshots only so a mid-read package change
    # can be rolled back; if that snapshot cannot be taken, update mode degrades to the
    # incomplete flag.
    clickhouse_snapshot = None
    postgres_snapshot = None
    if not family_created and (conflict_mode == "overwrite" or bundle.package_fingerprint is not None):
        try:
            postgres_snapshot = await snapshot_family_postgres_state(
                session, family_context.family_uuid
            )
            if family_context.assembly_name:
                # Named after this import, so a backup its stopped process leaves is found
                # and dropped (handle_claimed_family_import_job, drop_orphaned_import_backups).
                clickhouse_snapshot = await snapshot_family_clickhouse_state(
                    family_context.assembly_name,
                    family_context.family_uuid,
                    owner=import_key,
                    project_ids=family_context.project_ids,
                )
            logs.append(
                "Snapshotted the family's existing data for atomic restore on failure."
            )
        except Exception as exc:  # noqa: BLE001 - fail closed for overwrite, degrade for update
            if clickhouse_snapshot is not None:
                await discard_family_clickhouse_snapshot(clickhouse_snapshot)
            clickhouse_snapshot = None
            postgres_snapshot = None
            if conflict_mode == "overwrite":
                logger.error(
                    "Pre-overwrite snapshot failed for family %s (%s); aborting before any destructive write",
                    family_context.family_uuid,
                    describe_error(exc),
                )
                snapshot_error = (
                    "Could not snapshot the family's existing data before overwrite; "
                    "aborted before modifying any stored records."
                )
                logs.append(snapshot_error)
                # None of its datasets ran: the package record of the analysis goes back, so it
                # does not name a delivery whose data was never imported, and the import's entry
                # goes. A record that could not be put back still names it: then the entry becomes
                # the import_incomplete flag, as for any import that failed before its first dataset.
                put_back = await _put_back_before_datasets(session, family_context, bundle)
                if import_mark is not None:
                    if put_back:
                        await _end_family_import_unfinished(session, family_context, import_key=import_mark.key)
                    else:
                        await _end_import_failed_before_datasets(
                            session, family_id=family_context.family_id, mark=import_mark
                        )
                if progress is not None:
                    await progress(validation, datasets, logs, family_context.family_id)
                return PackageExecutionResult(
                    validation=validation,
                    datasets=datasets,
                    logs=logs,
                    family_id=family_context.family_id,
                    completed=False,
                    error=snapshot_error,
                )
            logger.warning(
                "Failed to snapshot family %s before update (%s); a failed import will fall "
                "back to the import-incomplete flag",
                family_context.family_uuid,
                describe_error(exc),
            )

    # What an earlier import of this analysis recorded under its key (its run parameters, each
    # sample's sequencing QC and alignment) goes before the first dataset, so what the family
    # shows of the analysis is this package's: one it does not carry is not left as current.
    # After the snapshot, so an import that is undone puts them back with its package record.
    try:
        if not family_created:
            await clear_analysis_import_records(
                session,
                family_uuid=family_context.family_uuid,
                analysis=bundle.manifest.analysis_key,
            )
            uncompared = await record_interrupted_overwrites(
                session, context=family_context, user=user, import_key=import_key, job_id=job_id
            )
            await session.commit()
            if uncompared:
                logs.append(
                    "An earlier import of the family stopped before it ended: what it changed in the "
                    f"reviewed variants ({uncompared}) is not known. The family's page lists each whose data "
                    "differs now, or cannot be compared."
                )

        package_changed = False
        reference_recorded = False
        for summary in _enabled_dataset_summaries(validation):
            index = next(
                (idx for idx, item in enumerate(datasets) if item.dataset_type == summary.dataset_type),
                None,
            )
            if index is None:
                continue
            # When the dataset began and ended, and while it runs how far it has read and the
            # time it should still take (import_progress).
            timer = DatasetTimer()
            datasets[index] = datasets[index].model_copy(
                update={"status": "running", "progress": timer.progress}
            )
            if progress is not None:
                await progress(validation, datasets, logs, family_context.family_id)
            try:
                async def dataset_progress(
                    partial_summary: FamilyImportDatasetSummary,
                    *,
                    index: int = index,
                    timer: DatasetTimer = timer,
                ) -> None:
                    datasets[index] = partial_summary.model_copy(
                        update={"progress": timer.observe(partial_summary.summary)}
                    )
                    if progress is not None:
                        await progress(validation, datasets, logs, family_context.family_id)

                imported = await _import_dataset(
                    session,
                    bundle=bundle,
                    summary=summary,
                    family_context=family_context,
                    sample_contexts=sample_contexts,
                    conflict_mode=conflict_mode,
                    progress=dataset_progress,
                    skipped_samples=skipped_samples.setdefault(summary.dataset_type, set()),
                    scope=mark_scopes.get(summary.dataset_type),
                    phenotype_import=phenotype_import,
                )
                datasets[index] = with_clinvar_concordances(imported.model_copy(update={"progress": timer.finish()}))
                logs.append(f"Dataset {summary.dataset_type}: {datasets[index].status}.")
            except Exception as exc:  # the dataset is recorded as failed and fails the import
                await session.rollback()
                if isinstance(exc, DatasetLeftMissing):
                    failed_scopes[summary.dataset_type] = scope_with_samples(
                        mark_scopes.get(summary.dataset_type), exc.samples
                    )
                # The dataset's message and the job's log line are CoGA's own refusal, or else
                # name the error by its kind, its frames in the server log.
                message = _failure_text(exc, failed="The dataset")
                if own_error_message(exc) is None:
                    logger.error(
                        "Dataset %s of import job %s failed on an unexpected error (%s)",
                        summary.dataset_type,
                        job_id,
                        describe_error(exc),
                        exc_info=exc,
                    )
                datasets[index] = summary.model_copy(
                    update={
                        "status": "failed",
                        "message": message,
                        "progress": timer.finish(),
                    }
                )
                logs.append(f"Dataset {summary.dataset_type} failed: {message}")
                if progress is not None:
                    await progress(validation, datasets, logs, family_context.family_id)
                continue
            # The reference genome the package names, with the first of its datasets the family
            # holds: inside the loop, so a failed import that is undone takes it away with its data.
            if not reference_recorded and datasets[index].status in _IMPORTED_DATASET_STATUSES:
                await _record_package_reference(session, bundle=bundle, context=family_context)
                reference_recorded = True
            # Recorded on the family once the dataset has finished, never before: one this
            # import stops inside, or fails, stays pending in its entry.
            if import_mark is not None and datasets[index].status in _FINISHED_DATASET_STATUSES:
                finished.add(summary.dataset_type)
                await _record_family_import_finished(session, family_context, import_mark, finished)
            if progress is not None:
                await progress(validation, datasets, logs, family_context.family_id)
            if await _package_changed_since_validation(bundle, logs):
                package_changed = True
                break

        # Once more after the last dataset, whichever way it ended: one that failed is not checked
        # in the loop, and the package may have changed while it ran.
        if not package_changed:
            package_changed = await _package_changed_since_validation(bundle, logs, say_unchanged=True)
        if package_changed:
            _fail_datasets_of_changed_package(datasets, ran=_enabled_dataset_summaries(validation))
            validation = validation.model_copy(
                update={
                    "valid": False,
                    "errors": [
                        *validation.errors,
                        _issue("package_changed_during_import", PACKAGE_CHANGED_DURING_IMPORT, path=bundle.root),
                    ],
                }
            )
            if progress is not None:
                await progress(validation, datasets, logs, family_context.family_id)

        failed_datasets = [dataset.dataset_type for dataset in datasets if dataset.status == "failed"]
        # Imported in full, or with warnings (the rows its input got wrong left out, each named in
        # the job's record): either way its data is the family's now, so a new family holding it is
        # kept and flagged, never deleted with it, and the flag names it as imported.
        imported_datasets = [
            dataset.dataset_type for dataset in datasets if dataset.status in _IMPORTED_DATASET_STATUSES
        ]
        # What each dataset it brought again replaced (dataset_scopes): an earlier import's
        # failure or unfinished entry for the same scope is completed by it. Brought again:
        # imported, imported with warnings, or registered when the package carries nothing for
        # it. Not the samples an update skipped, nor a dataset it skipped whole
        # (`skipped`): a skip imports nothing again, so it completes nothing.
        # Only the datasets the loop ran: validation names its own `warning`s.
        ran = {summary.dataset_type for summary in _enabled_dataset_summaries(validation)}
        imported_scopes = imported_dataset_scopes(
            datasets_brought_again(
                ((dataset.dataset_type, dataset.status) for dataset in datasets if dataset.dataset_type in ran),
                mark_scopes,
            ),
            mark_scopes,
            skipped_samples,
        )
        # What the flag records each failed dataset as: its scope, widened where its failure
        # reached the data of samples it does not name.
        flag_scopes: Mapping[str, Any] = {**mark_scopes, **failed_scopes}

        # Fail-clean. A failed import must not leave a silently-partial family behind:
        #   * NEW family, and NOTHING imported -> compensate by deleting the freshly-created
        #     shell (+ its ClickHouse variant & interval rows) so nothing partial survives.
        #   * Failed OVERWRITE of a PRE-EXISTING family (we took a snapshot above) ->
        #     atomically restore the family's ClickHouse variant/interval rows to their
        #     pre-import state, so a destructive delete-then-insert can't leave prior data
        #     mangled. If the restore itself fails, fall back to the incomplete flag. A restore
        #     refused before its first delete (a backup table was gone) deleted nothing: the
        #     flag names what failed and what imported, as for a partial success. One that
        #     failed in any other way may have deleted rows of any dataset: the flag names every
        #     dataset this import set out to import as failed, and none as imported, and the
        #     import's `import_unfinished` entry stays, naming every dataset of the family.
        #   * Any OTHER failure that left the family in place — a partial success (some
        #     datasets imported, some failed) or a failed update (skip-if-exists, no
        #     snapshot) of a PRE-EXISTING family — is NOT torn down (successfully-imported
        #     datasets are deliberately preserved). Instead the family metadata is flagged
        #     import-incomplete so the partial state is explicit and auditable rather than
        #     silently queryable as if complete.
        #   * In every failed case `error` is set -> the job row ends status='failed'
        #     (never a silent "completed").
        # Whichever way it ends, the import's `import_unfinished` entry goes -- with the family
        # (compensated), once the family is put back (restored), or with the flag or its clear,
        # in one statement -- except after a restore that failed part-way. Only that, and an
        # import whose process stops before this, leave it.
        compensated = False
        restored = False
        if family_created and (package_changed or (failed_datasets and not imported_datasets)):
            await session.rollback()
            # Every dataset counts as pending again until the family is gone: a stop in the
            # middle leaves a family part-removed.
            if import_mark is not None:
                await _record_family_import_finished(session, family_context, import_mark, ())
            # The kept copies of its files (a manifest CoGA kept), unlinked once its rows have gone.
            managed_files = await _delete_family_shell(session, family_context, user, phenotype_import=phenotype_import)
            await session.commit()
            await unlink_managed_files(managed_files or [])
            compensated = True
            logs.append(
                "The package changed while it was imported; removed the newly-created family with "
                "everything the import wrote of it."
                if package_changed
                else "No dataset imported successfully; rolled back the newly-created family shell."
            )
        elif (clickhouse_snapshot is not None or postgres_snapshot is not None) and (
            package_changed or (failed_datasets and conflict_mode == "overwrite")
        ):
            # The restore rewrites every table's rows of the family, table by table, whichever
            # import wrote them: until it has put the family back, every dataset of the family
            # counts as pending, this import's finished ones too and those of other imports.
            # If the process stops in the restore, the entry says so.
            if import_mark is not None:
                await _mark_family_import_restoring(session, family_context, import_mark)
            try:
                if clickhouse_snapshot is not None:
                    await restore_family_clickhouse_state(clickhouse_snapshot)
                if postgres_snapshot is not None:
                    await restore_family_postgres_state(
                        session,
                        postgres_snapshot,
                        family_identifier=family_context.family_id,
                        phenotype_import=phenotype_import,
                    )
                # The family's package record goes back with its data: it names the delivery the
                # family's data was imported from, which a sign-out compares the package folder with
                # (package_changed_after_import).
                await put_back_family_package_record(
                    session, family_context.family_uuid, analysis_type
                )
                restored = True
                logs.append(
                    "The package changed while it was imported; restored the family's data, and its "
                    "package record, to their state before the import."
                    if package_changed
                    else "Import failed; atomically restored the family's data, and its package record, "
                    "to their pre-import state."
                )
            except Exception as exc:  # restore failed; fall back to the flag
                # A restore refused for a missing backup table deleted nothing (and the Postgres
                # restore, which follows it, did not run): the family holds what this import
                # left, so what failed did fail and what it imported did import. Any other
                # failure may have come after one of the restore's deletes, which removes the
                # family's rows from a table whichever dataset wrote them: any dataset of this
                # import may now be missing or part-written, the ones it imported as much as
                # the one that failed and the ones it only registered or skipped. So the flag
                # names every dataset this import set out to import as failed, and none as
                # imported (the owner's decision, 2026-10-09): the family stays flagged until an
                # import has imported each of them again, and none counts as imported again for
                # an earlier failure. Those deletes also remove the rows of datasets this import
                # did not carry (another small-variant source, another package's SV calls),
                # which the flag cannot name: so the import's `import_unfinished` entry stays,
                # naming every dataset the family holds, and the gate holds until each has been
                # imported again with overwrite -- the whole family, not only what failed (the
                # owner's decision, 2026-10-13).
                untouched = isinstance(exc, FamilyRestoreRefused)
                logger.warning(
                    "Failed to restore family %s after a failed overwrite (%s); flagging "
                    "import-incomplete",
                    family_context.family_uuid,
                    "nothing was deleted" if untouched else "rows may have been deleted",
                    exc_info=True,
                )
                # A mid-restore Postgres error leaves the session in a failed transaction;
                # clear it so the flag write below can run.
                with suppress(Exception):
                    await session.rollback()
                if untouched:
                    await _flag_family_import_incomplete(
                        session,
                        family_context,
                        failed_datasets=failed_datasets,
                        imported_datasets=imported_datasets,
                        job_id=job_id,
                        analysis_type=analysis_type,
                        import_key=import_key,
                        scopes=flag_scopes,
                        imported_scopes=imported_scopes,
                    )
                    logs.append(
                        "Import failed, and the family could not be put back: a table of its "
                        "backup was missing, so the restore deleted nothing. Flagged the family "
                        "metadata as import-incomplete; the datasets that imported are kept."
                    )
                else:
                    flagged_failed = sorted({*failed_datasets, *_datasets_set_out(validation, import_mark)})
                    # The job's record says what the flag says: each dataset failed, the ones
                    # whose loader ended well too.
                    _record_left_by_restore(datasets, flagged_failed)
                    failed_datasets = list(flagged_failed)
                    whole: list[str] | None = None
                    if import_mark is not None:
                        whole = await _flag_family_restore_failed(
                            session,
                            family_context,
                            failed_datasets=flagged_failed,
                            job_id=job_id,
                            mark=import_mark,
                            scopes=flag_scopes,
                        )
                    else:  # an import outside the bookkeeping: there is no entry to keep
                        await _flag_family_import_incomplete(
                            session,
                            family_context,
                            failed_datasets=flagged_failed,
                            imported_datasets=[],
                            job_id=job_id,
                            analysis_type=analysis_type,
                            scopes=flag_scopes,
                        )
                    logs.append(_restore_failed_message(flagged_failed, whole))
        elif failed_datasets:
            await _flag_family_import_incomplete(
                session,
                family_context,
                failed_datasets=failed_datasets,
                imported_datasets=imported_datasets,
                job_id=job_id,
                analysis_type=analysis_type,
                import_key=import_key,
                scopes=flag_scopes,
                imported_scopes=imported_scopes,
            )
            logs.append(
                "Import left the family partially populated (some datasets failed); flagged "
                "the family metadata as import-incomplete. Successfully-imported datasets are "
                "kept; re-run the import to complete it."
            )

        # The overwrite's data is the family's now, or what a restore that failed left of it: what
        # changed in the variants the family has reviewed is read from the snapshot while it is
        # still there, and recorded before the marks of an import that completed go.
        if conflict_mode == "overwrite" and clickhouse_snapshot is not None and not restored:
            reviewed = await record_reviewed_variant_changes(
                session,
                context=family_context,
                snapshot=clickhouse_snapshot,
                # A restore rewrites the rows of every analysis.
                analysis=None if package_changed or failed_datasets else analysis_type,
                import_key=import_key,
                job_id=job_id,
                user=user,
            )
            if reviewed.changed:
                logs.append(
                    f"The overwrite changed the data of reviewed variants ({reviewed.changed}). The family's "
                    "page lists each whose data differs from the data before the first overwrite that changed it "
                    "since its review was saved."
                )
            if reviewed.not_compared:
                logs.append(
                    "The data of reviewed variants could not be compared with the data before the overwrite "
                    f"({reviewed.not_compared}). The family's page lists each whose data differs now, or cannot "
                    "be compared."
                )

        # The family's data is this package's now, and what the package states of a NIPT's pregnancy
        # with it: an import that is undone never gives the data put back the facts of its package.
        if not compensated and not restored:
            facts_not_taken = await take_package_pregnancy(
                session,
                family_uuid=family_context.family_uuid,
                family_identifier=family_context.family_id,
                manifest=bundle.manifest,
                user=user,
            )
            if facts_not_taken is not None:
                validation = validation.model_copy(
                    update={"warnings": [*validation.warnings, _issue(PREGNANCY_FACTS_NOT_TAKEN, facts_not_taken)]}
                )
                logs.append(facts_not_taken)

        # Put back as it was before the import, so the import's entry goes; an earlier
        # import's entry stays, with the data it describes.
        if restored and import_key is not None:
            await _end_family_import_unfinished(session, family_context, import_key=import_key)

        # The snapshot has served its purpose (success kept the new data; failure restored
        # the old) -> drop the backup tables. Best-effort so cleanup never fails the import.
        # Only discard on normal completion or Exception (not BaseException / CancelledError):
        # a cancelled/crashed worker must leave backup tables intact for stale-job reclamation.
    except Exception:
        if clickhouse_snapshot is not None:
            await discard_family_clickhouse_snapshot(clickhouse_snapshot)
        raise
    if clickhouse_snapshot is not None:
        await discard_family_clickhouse_snapshot(clickhouse_snapshot)

    if package_changed:
        error = PACKAGE_CHANGED_DURING_IMPORT
        logs.append(error)
    elif failed_datasets:
        error = "Family package import failed for dataset(s): " + ", ".join(
            sorted(set(failed_datasets))
        )
        logs.append(error)
    else:
        error = None
        logs.append("Family package import completed.")
        # A fully-successful (re)import removes its own unfinished-import entry, and what
        # of the family's import-incomplete flag it imported again: a failed dataset stays
        # flagged until an import imports it again. An earlier import that stopped
        # part-way keeps its entry unless this one imported again, replacing them, the
        # datasets it had not finished: only an overwrite replaces what is there. The
        # entry a restore that did not finish left loses what this one replaced, and goes
        # once the whole family has been imported again so.
        if not compensated:
            left = await _clear_family_import_incomplete(
                session,
                family_context,
                analysis_type=analysis_type,
                import_key=import_key,
                rewritten=imported_scopes if conflict_mode == "overwrite" else {},
                imported=imported_scopes,
            )
            if left is None:
                logs.append(
                    "The family's import-incomplete marks could not be cleared, so it stays "
                    "marked import-incomplete; an import that completes clears them."
                )
            else:
                if left.failures.failed:
                    logs.append(_still_failed_message(family_context.family_id, left.failures))
                # A single-file upload's mark, or a deletion's, is said apart from an
                # import's entry.
                writes = {
                    key: entry
                    for key, entry in left.unfinished.items()
                    if unfinished_entry_writer(key) != "import"
                }
                stopped = {
                    key: entry
                    for key, entry in left.unfinished.items()
                    if key not in writes and not is_whole_family_entry(entry)
                }
                not_restored = {
                    key: entry
                    for key, entry in left.unfinished.items()
                    if key not in writes and is_whole_family_entry(entry)
                }
                if stopped:
                    logs.append(_still_unfinished_message(family_context.family_id, stopped))
                if not_restored:
                    logs.append(_still_not_restored_message(family_context.family_id, not_restored))
                if writes:
                    logs.append(_still_unwritten_message(family_context.family_id, writes))

    # (Re)importing variant data changes the prioritised ranking. The cache's input hash
    # covers the family's storage-level data version, so an outdated ranking is already
    # never served; dropping the rows here just frees entries that can no longer
    # be hit. Skip when the family shell was just compensated away (nothing to recache),
    # or when a failed overwrite was restored to its pre-import state (the content is
    # unchanged; the data version still moves, which costs at most one recompute).
    if not compensated and not restored:
        from .variant_ranking_cache import clear_family_ranking_cache

        try:
            await clear_family_ranking_cache(session, family_context.family_uuid)
        except Exception:  # best-effort cache invalidation
            logger.warning(
                "Failed to clear caches after import for family %s",
                family_context.family_uuid,
                exc_info=True,
            )

    return PackageExecutionResult(
        validation=validation,
        datasets=datasets,
        logs=logs,
        family_id=family_context.family_id,
        completed=error is None,
        error=error,
    )

