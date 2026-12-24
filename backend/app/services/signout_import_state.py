"""The state of a family's data at sign-out: what its imports left incomplete or unfinished, what
became of the package folders it was imported from, and whether it is being written now.

The first two are frozen into the signed record and gate the sign-out, each acknowledged with a
reason (``signout_gate_messages``). A family being written is refused outright, which no
acknowledgement lets through.
"""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas.signed_record import (
    SnapshotImportIncomplete,
    SnapshotPackageSourceChange,
    SnapshotUnfinishedImport,
)
from .family_metadata_context import FamilyMetadataContext
from .family_package_jobs import active_import_job
from .family_variant_write_lock import try_share_family_variant_writes
from .package_changed_after_import import family_package_source_changes
from .package_folder_sign_out import check_family_package_folders, sign_out_source_changes
from .signout_gate_messages import frozen_import_flag, frozen_unfinished_entries
from .signout_scope import SignoutScope


async def import_incomplete_state(
    session: AsyncSession, family_uuid: str, scope: SignoutScope
) -> SnapshotImportIncomplete | None:
    """What the family's package imports left incomplete of the analysis signed out
    (``scope``), or None when nothing is (``frozen_import_flag``).

    A family-package import that partly fails keeps the family and the datasets that did
    import, and stamps ``families.metadata.import_incomplete`` with when it ran, which
    datasets failed, which imported and the import job whose record holds each dataset's
    error (``family_package_registration._flag_family_import_incomplete``); a later,
    fully successful import of the same analysis removes it. Frozen into the snapshot and
    gating sign-out, so a report on partly loaded data is never released as if it were
    complete. A flag in a shape the import does not write raises ``ImportMarkShapeError``, so
    the sign-out fails and its gate stays closed."""
    raw = (
        await session.execute(
            text(
                "SELECT metadata -> 'import_incomplete' FROM families "
                "WHERE id = CAST(:family_uuid AS uuid)"
            ),
            {"family_uuid": family_uuid},
        )
    ).scalar_one_or_none()
    return frozen_import_flag(raw, scope)


async def import_unfinished_state(
    session: AsyncSession, family_uuid: str, scope: SignoutScope
) -> dict[str, SnapshotUnfinishedImport]:
    """The writes of the family's data that began and did not finish, of the analysis signed
    out (``scope``), by their key in ``families.metadata.import_unfinished``; empty when there
    are none (``frozen_unfinished_entries``).

    An import records its entry there before its first write of the family and removes it
    when it ends, completed, failed (and flagged import_incomplete) or put back
    (``family_package_flags.ImportMark``). So an entry outlives only an import whose
    process stopped part-way -- a restart, a crash, running out of memory -- and the
    datasets it had not finished may be partly written or missing. A later import of the
    same analysis removes it only by importing those again with overwrite. Frozen into the
    snapshot beside ``import_incomplete`` and gating sign-out with it, as one gate.

    A single-file upload marks the family the same way before its first ClickHouse write
    (``family_package_marks.FamilyWriteMark``), and so does a deletion of the
    family's data that deletes or rewrites ClickHouse rows: an entry under a key
    that says which (``unfinished_entry_writer``), with no job and of no analysis, listing
    what may be partly written or missing. It reads and gates as an import's, for every
    analysis. An entry in a shape its writer does not write raises ``ImportMarkShapeError``,
    as the flag does."""
    raw = (
        await session.execute(
            text(
                "SELECT metadata -> 'import_unfinished' FROM families "
                "WHERE id = CAST(:family_uuid AS uuid)"
            ),
            {"family_uuid": family_uuid},
        )
    ).scalar_one_or_none()
    return frozen_unfinished_entries(raw, scope)


async def package_source_changes_state(session: AsyncSession, family_uuid: str) -> list[SnapshotPackageSourceChange]:
    """The change of each package folder the family's source files are served from, one per
    analysis it was imported for (``family_package_records``), against the delivery that
    analysis's data was last imported from whole (as a new family or with overwrite), each naming
    its analysis (``analysis_type``); empty when each folder is as so imported (or the family was
    not imported from a delivery).

    CoGA serves the family's read files (IGV), signal tracks and QC report from that folder, where
    it lies. The import watcher follows it after the import and marks the reference delivery
    ``changed_after_import`` when the folder's fingerprint differs (the files added, removed and
    changed) or it is gone, or ``archived`` once a superuser confirmed a gone folder as
    deliberately gone (``package_changed_after_import``). The sign-out also takes the folder's
    fingerprint itself (``package_folder_sign_out``), so a change the watcher has not seen
    yet, or a folder that cannot be read now, warns as well (``sign_out_source_change``). Frozen
    into the snapshot, and gating sign-out unless the folder is archived or its state was refused as
    a delivery (``refused``), so a record is never signed over source files that are no longer those
    imported without a warning or a superuser's decision (the owner's decisions of 2026-11-11 and
    2026-12-24). Read outside any savepoint: a read that fails stops the sign-out, never lets the
    gate pass."""
    watcher = await family_package_source_changes(session, family_uuid)
    own = await check_family_package_folders(session, family_uuid)
    return [SnapshotPackageSourceChange.model_validate(change) for change in sign_out_source_changes(watcher, own)]


async def package_source_changes_of(
    session: AsyncSession, family_uuid: str, scope: SignoutScope
) -> list[SnapshotPackageSourceChange]:
    """The record's ``package_source_changes``: the change of each package folder of the analysis
    signed out (``scope``), read now (``package_source_changes_state``)."""
    return [
        change
        for change in await package_source_changes_state(session, family_uuid)
        if scope.holds_record(change.analysis_type)
    ]


async def refuse_while_family_is_written(
    session: AsyncSession, context: FamilyMetadataContext
) -> None:
    """Refuse (409) a sign-out of a family whose data is being written, and keep every
    writer of its variants out until the sign-out's transaction ends.

    A package import writes a family over minutes: its pedigree and samples, then dataset
    after dataset, committing as it goes, and on a failure it restores or flags the
    family. It holds the family's variant-write locks from its first dataset to its end,
    and its job reads ``running`` from before its first write to its end. A snapshot read
    in between would freeze a half-imported family, with no import-incomplete flag yet, as
    a complete signed record. So a sign-out is refused while the family has an import job
    queued or running, or while any writer holds the family's variant-write locks; shares
    those locks for the rest of its transaction, so no write of the family's variants
    starts while the snapshot is read; and checks the import jobs once more after the
    snapshot (:func:`refuse_if_import_started`). Nothing waits: a sign-out refused here
    can be retried once the write has finished.
    """
    await refuse_if_import_started(session, context)
    if not await try_share_family_variant_writes(session, context.family_uuid):
        raise HTTPException(
            status_code=409,
            detail={
                "gate": "variant_writes_in_progress",
                "message": (
                    "This family's variants are being written (by an import, an upload or a "
                    "deletion) or its relatives' haplotypes are being read, so the report would be "
                    "signed out from data that is changing. Sign out once that has finished."
                ),
            },
        )


async def refuse_if_import_started(
    session: AsyncSession, context: FamilyMetadataContext
) -> None:
    """Refuse (409) while a package import of the family is queued or running.

    Run before the snapshot and again after it: an import whose job was claimed while the
    snapshot was read may already have rewritten the pedigree or samples it read (it
    writes those before it takes the variant-write locks). Its job reads ``running`` on
    the family before it writes anything (an import whose job cannot record that writes
    nothing), and each statement reads what is committed, so the check after the snapshot
    sees every import that wrote during it.
    """
    job = await active_import_job(session, context.family_id)
    if job is None:
        return
    state = "queued" if job["status"] == "queued" else "in progress"
    raise HTTPException(
        status_code=409,
        detail={
            "gate": "import_in_progress",
            "message": (
                f"An import of this family's data is {state} (import job {job['id']}), so "
                "the report would be signed out from data that is incomplete or changing. "
                "Sign out once the import has finished."
            ),
            "import_job": {"id": job["id"], "status": job["status"]},
        },
    )
