"""Error formatting, restore/unfinished log messages, and fingerprint checks for package imports."""

from __future__ import annotations

import asyncio
from collections.abc import Collection, Mapping
from typing import Any

from ..core.coga_logging import describe_error, own_error_message
from ..schemas import FamilyImportDatasetSummary, FamilyPackageValidationOut
from .family_package_common import FamilyPackageBundle, _issue
from .family_package_fingerprint import PackageFolderTooLarge, package_fingerprint
from .family_package_flags import (
    FailuresLeft,
    ImportMark,
    pending_datasets,
)
from .family_package_marks import unfinished_entry_writer
from .family_package_registration import _enabled_dataset_summaries


class FamilyImportNotRecorded(RuntimeError):
    """The import job could not record the family it imports, so the import stopped
    before writing anything of it."""


def _failure_text(exc: BaseException, *, failed: str) -> str:
    """What a failed dataset (``failed``: "The dataset") or import ("The import") says on its
    job's record, which the import pages show: CoGA's own refusal as it is written (an
    ``ImportRefused``, an ``HTTPException`` of a loader, any error of a class CoGA defines;
    ``own_error_message``), any other error by its kind. Such an error's text is not CoGA's
    sentence and can quote what was being read: a failed statement's parameters, a line of a
    package file. The server log has the error's frames."""
    return own_error_message(exc) or (
        f"{failed} failed on an unexpected error ({describe_error(exc)}); the server log shows "
        "where it failed."
    )


def _still_unfinished_message(family_id: str, remaining: Mapping[str, Any]) -> str:
    """The log line of an import that completed while the family stays marked by an
    earlier import that stopped part-way (its `import_unfinished` entry)."""
    stopped: list[str] = []
    for _key, entry in sorted(remaining.items()):
        job_id = entry["job_id"]
        pending = sorted(pending_datasets(entry))
        name = f"import job {job_id}" if job_id else "an import"
        stopped.append(f"{name}, which had not finished {', '.join(pending)}" if pending else name)
    return (
        f"Family {family_id} stays marked import-incomplete: an earlier import stopped "
        f"part-way ({'; '.join(stopped)}), and what it had not finished may be partly "
        "written. This import did not replace it (an update keeps the data already there); "
        "import those datasets again with overwrite to complete the family."
    )


def _still_failed_message(family_id: str, failures: FailuresLeft) -> str:
    """The log line of an import that completed while the family stays flagged by an
    earlier failure it did not import again. A dataset is named with each job that holds
    an error of it still flagged: one that failed for several scopes (callsets, samples)
    can have more than one. A failure no job records is a single-file upload's,
    or an import's run outside a job, and is said so."""
    outside = "outside an import job"
    by_job: dict[str, list[str]] = {}
    for name, latest in sorted(failures.failed.items()):
        for job_id in failures.jobs.get(name) or [latest]:
            names = by_job.setdefault(f"in import job {job_id}" if job_id else outside, [])
            if name not in names:
                names.append(name)
    failed = "; ".join(f"{', '.join(names)} {where}" for where, names in sorted(by_job.items()))
    who = "an earlier import or single-file upload" if outside in by_job else "an earlier import"
    return (
        f"Family {family_id} stays flagged import-incomplete: {who} failed for datasets this "
        "import did not import again, for the callset and samples that failed "
        f"({failed}). Import them again to complete the family."
    )


def _still_not_restored_message(family_id: str, remaining: Mapping[str, Any]) -> str:
    """The log line of an import that completed while the family stays marked by an
    earlier failed overwrite whose restore did not finish (its whole-family entry in
    ``import_unfinished``): what of the family no import, or single-file upload, has
    brought again with overwrite since."""
    restores: list[str] = []
    for _key, entry in sorted(remaining.items()):
        job_id = entry["job_id"]
        name = f"import job {job_id}" if job_id else "an import"
        pending = sorted(pending_datasets(entry))
        restores.append(f"{name}, still to import: {', '.join(pending)}" if pending else name)
    return (
        f"Family {family_id} stays marked import-incomplete: the restore of an earlier "
        f"overwrite that failed did not finish ({'; '.join(restores)}), so the family's "
        "data of each of these datasets may be partly written or missing, whichever import "
        "or upload wrote it. Import each of them again with overwrite to complete the "
        "family, and upload again with overwrite what a single-file upload brought: the "
        "whole family, not only the datasets that failed."
    )


def _still_unwritten_message(family_id: str, remaining: Mapping[str, Any]) -> str:
    """The log line of an import that completed while the family stays marked by a
    single-file upload, or a deletion of the family's data, that did not
    finish (its mark in ``import_unfinished``): what of it no import, or upload, has brought
    again with overwrite since."""
    writes: list[str] = []
    for key, entry in sorted(remaining.items()):
        name = (
            "a single-file upload"
            if unfinished_entry_writer(key) == "upload"
            else "a deletion of this family's data"
        )
        pending = sorted(pending_datasets(entry))
        writes.append(f"{name}, still to bring again: {', '.join(pending)}" if pending else name)
    return (
        f"Family {family_id} stays marked import-incomplete: an earlier write of its data did "
        f"not finish ({'; '.join(writes)}), so the family's data of these datasets may be "
        "partly written or missing. Upload or import each of them again with overwrite to "
        "complete the family."
    )


def _restore_failed_message(flagged_failed: list[str], whole: list[str] | None) -> str:
    """The log line of an overwrite that failed and whose restore failed part-way: its
    flag names every dataset of the import as failed, and its entry, kept,
    every dataset of the family."""
    marked = (
        "the family stays marked import-incomplete until each dataset it holds has been "
        f"imported again with overwrite ({', '.join(whole)})"
        if whole
        else "the family stays marked import-incomplete until it has been imported again "
        "in full with overwrite"
    )
    return (
        "Import failed and the snapshot restore also failed; flagged the family metadata as "
        "import-incomplete. The restore may have removed the family's rows of any dataset, "
        "whichever import or upload wrote them: the flag names every dataset of this import "
        f"as failed, those that imported too ({', '.join(flagged_failed)}), and {marked}. "
        "Import the whole family again with overwrite, not only the datasets that failed, "
        "and upload again with overwrite what a single-file upload brought: an update skips "
        "a dataset whose rows are there."
    )


# How a dataset's loader ended, as the job's record says it once a restore has failed.
_LOADER_ENDINGS = {
    "imported": "imported",
    "warning": "imported with warnings",
    "registered": "registered its files",
    "skipped": "was skipped",
}


def _record_left_by_restore(datasets: list[FamilyImportDatasetSummary], flagged: Collection[str]) -> None:
    """Record, in the job's dataset table, each dataset of ``flagged`` whose loader ended
    well as failed: after a failed overwrite whose restore failed part-way, the flag names
    every dataset of the import as failed and none as imported, as the restore may have
    removed the rows of any of them. The table then says the same, with how the loader had
    ended."""
    for position, dataset in enumerate(datasets):
        if dataset.dataset_type not in flagged or dataset.status == "failed":
            continue
        ending = _LOADER_ENDINGS.get(dataset.status, f"ended {dataset.status}")
        message = (
            f"Its loader {ending}, but the import failed and the restore that followed did not "
            "finish, so its rows may be partly written or missing. Import it again with "
            "overwrite."
        )
        if dataset.message:
            message += f" The loader's message: {dataset.message}"
        datasets[position] = dataset.model_copy(update={"status": "failed", "message": message})


def _datasets_set_out(
    validation: FamilyPackageValidationOut, import_mark: ImportMark | None
) -> list[str]:
    """Every dataset an import set out to import, whatever became of each: the ones its
    dataset loop takes up, which its ``import_unfinished`` entry lists too."""
    names = {summary.dataset_type for summary in _enabled_dataset_summaries(validation)}
    if import_mark is not None:
        names.update(import_mark.datasets)
    return sorted(names)


# Why a job imports nothing when the package folder's fingerprint differs from the one it was
# queued with (family_package_jobs.queue_family_import_job).
PACKAGE_CHANGED_SINCE_QUEUED = (
    "The package changed after the import was queued: a file in the folder was added, removed or "
    "changed (by name, size or modification time) since, or the manifest the import reads is "
    "another. Nothing was imported. Run the dry run again, check its report, then import."
)

# Why a job ends failed, and its import is undone, when the package folder's fingerprint, taken
# again after a dataset, differs from the one its validation took before reading the folder.
PACKAGE_CHANGED_DURING_IMPORT = (
    "The package changed while it was imported: a file in the folder was added, removed or "
    "changed (by name, size or modification time) after the import's validation began reading "
    "the folder, or the folder could no longer be read. What the import read may be partly the "
    "package as it was and partly as it is now, so the import was undone: a family it created "
    "is removed, and an existing family's data are put back as they were. Import the package "
    "again once it is complete: run the dry run, check its report, then import."
)


def _check_queued_package_fingerprint(
    validation: FamilyPackageValidationOut,
    logs: list[str],
    *,
    queued: str | None,
) -> FamilyPackageValidationOut:
    """The validation, refused (``package_changed_since_queued``) when the fingerprint its
    validation took of the local package folder, before reading it, differs from ``queued``, the
    one the job was queued with: the import then writes nothing. The log says which fingerprint
    the import read the folder with, and what it was compared with.

    A folder the validation refuses for another reason (gone, outside the import folders) has
    none: that refusal says why.
    """
    current = validation.package_fingerprint
    if current is not None and queued is None:
        logs.append(f"Package fingerprint {current[:12]}; there is no earlier fingerprint to compare it with.")
        return validation
    if queued is None or current == queued:
        if current is not None:
            logs.append(f"Package fingerprint {current[:12]}: the folder is as it was when the job was queued.")
        return validation
    if current is None and validation.errors:
        return validation
    logs.append(
        f"Package fingerprint {current[:12] if current else 'none'} differs from {queued[:12]}, "
        "taken when the job was queued."
    )
    return validation.model_copy(
        update={
            "valid": False,
            "errors": [*validation.errors, _issue("package_changed_since_queued", PACKAGE_CHANGED_SINCE_QUEUED)],
        }
    )




async def _package_changed_since_validation(
    bundle: FamilyPackageBundle, logs: list[str], *, say_unchanged: bool = False
) -> bool:
    """Whether the local package folder's fingerprint, taken now, differs from the one the
    validation took before reading it, or the folder can no longer be read; said in ``logs``
    when it does, and with ``say_unchanged`` when it does not."""
    if bundle.package_fingerprint is None:
        return False
    try:
        now = await asyncio.to_thread(package_fingerprint, bundle.root, kept_manifest_sha256=bundle.manifest_sha256)
    except (OSError, PackageFolderTooLarge):
        now = None
    if now is not None and now.sha256 == bundle.package_fingerprint:
        if say_unchanged:
            logs.append(f"The package folder did not change while it was imported (fingerprint {now.short}).")
        return False
    logs.append(
        f"The package folder changed while it was imported: its fingerprint is "
        f"{now.short if now is not None else 'unreadable'}, not {bundle.package_fingerprint[:12]}."
    )
    return True


# What a dataset of an import undone for a changed package is recorded as.
_UNDONE_DATASET_MESSAGE = "Not kept: the package changed while it was imported, and the import was undone."


def _fail_datasets_of_changed_package(
    datasets: list[FamilyImportDatasetSummary], *, ran: list[FamilyImportDatasetSummary]
) -> None:
    """Record as failed every dataset the import undone for a changed package wrote or had still
    to run: one that imported, with warnings or not, registered its files, or did not run. One
    an update skipped (its data was there) wrote nothing and stays skipped; one that failed
    keeps its own message."""
    set_out = {summary.dataset_type for summary in ran}
    for index, dataset in enumerate(datasets):
        if dataset.dataset_type not in set_out or dataset.status in {"failed", "skipped"}:
            continue
        datasets[index] = dataset.model_copy(update={"status": "failed", "message": _UNDONE_DATASET_MESSAGE})

