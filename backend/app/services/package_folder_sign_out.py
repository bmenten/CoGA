"""A sign-out's own walk of the package folders a family's source files are served from.

The import watcher follows each folder after its import and keeps what changed on the reference
delivery (``package_changed_after_import``), but only at its rounds. A sign-out, and the sign-out
check, also list each folder themselves when they run (the owner's decisions of 2026-11-11), by its
package fingerprint alone: each file's size and modification time (``package_listing``), so a
change the watcher has not seen yet, or a folder that cannot be read now, warns as well. One walk
(``PackageFolderWalk``) gives both what the record says of the folders (``changes``) and their
version (``version``), so a result kept under the version is the result of that walk.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import settings
from .family_package_records import PACKAGE_RECORDS_OF_A_FAMILY
from .family_package_source import local_family_package_folder
from .hash_chain import canonical_hash
from .import_watcher_common import _json_object
from .package_changed_after_import import (
    FolderNow,
    folder_now,
    of_analysis,
    changed_source,
    gone_source,
    listing_difference,
    source_change_out,
)

# The longest a sign-out waits for the listing of a family's package folder (a slow share): one
# not listed by then is a folder that cannot be read, which warns, never one as imported.
SIGN_OUT_FOLDER_CHECK_SECONDS = 30.0


def _checked_folder(folder: str) -> str | None:
    """The folder a sign-out lists: the family's package folder as CoGA serves files from it
    (``local_family_package_folder``: its real path, below an import root). In development with no
    import root configured, any local folder, as the watcher watches any (the owner's decision of
    2026-11-11): its real path, when the record holds an absolute path without NUL."""
    if settings.family_import_roots:
        return local_family_package_folder(folder)
    if "\x00" in folder or not os.path.isabs(folder):
        return None
    return os.path.realpath(folder)


def _folder_now_or_unreadable(folder: str) -> FolderNow:
    """The family's package folder as a sign-out lists it (``_checked_folder``) and as
    ``folder_now`` finds it. A folder CoGA serves nothing from (outside every import root, not an
    absolute path) is one that cannot be read, and is not listed; so is any error reading it (a
    path the file system refuses)."""
    try:
        served = _checked_folder(folder)
        return folder_now(served) if served is not None else FolderNow(gone=True)
    except Exception:  # noqa: BLE001 - never fail open: an error reads as a folder that cannot be read
        return FolderNow(gone=True)


async def _folder_at_sign_out(folder: str) -> FolderNow:
    """The folder as a sign-out finds it, listed off the event loop and waited for at most
    ``SIGN_OUT_FOLDER_CHECK_SECONDS``: a listing not done by then (a slow share; the listing
    thread runs on, and its result is dropped) is a folder that cannot be read."""
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_folder_now_or_unreadable, folder), timeout=SIGN_OUT_FOLDER_CHECK_SECONDS
        )
    except TimeoutError:
        return FolderNow(gone=True)


# Each of the family's package records (one per analysis) and the listing kept with its reference
# delivery, for a sign-out's check.
_FAMILY_PACKAGE_RECORDS = text(
    f"""
    SELECT r.analysis,
           r.record -> 'reference_delivery' AS reference,
           r.record ->> 'folder_path' AS folder_path,
           d.file_listing
    FROM families f {PACKAGE_RECORDS_OF_A_FAMILY}
    LEFT JOIN family_package_deliveries l ON l.family_id = f.id AND l.analysis = r.analysis
    LEFT JOIN import_deliveries d ON d.id = l.reference_delivery_id
    WHERE f.id = CAST(:family_uuid AS uuid)
    ORDER BY r.analysis
    """
)


@dataclass(frozen=True, slots=True)
class PackageFolderWalk:
    """A sign-out's own walk of the package folders the family's source files are served from, one
    per analysis it was imported for (``_FAMILY_PACKAGE_RECORDS``): each package record (its
    ``analysis``, ``reference`` delivery, ``folder_path`` and the ``file_listing`` kept with the
    reference) with its folder as the walk found it (``_folder_at_sign_out``); None for a record of
    no reference delivery, whose folder is not walked. What the record says of the folders is read
    from this one walk (``changes``), so a result kept under its ``version`` is the result of the
    walk the version names."""

    folders: tuple[tuple[Mapping[str, Any], FolderNow | None], ...]

    @property
    def version(self) -> str:
        """The version of the folders: a digest of what the walk found of each (its fingerprint, or
        that it is gone or cannot be read, or too large to fingerprint) with the analysis and the
        path. A file added, removed, or changed in size or modification time changes a folder's
        fingerprint (``package_listing``), so it changes the version. The records the walk read
        (the reference delivery and its listing) are the family's rows, versioned by its record
        revision (``family_record_revision``): the two together fix what ``changes`` gives."""
        return canonical_hash(
            [[row.get("analysis"), row.get("folder_path"), _walked(now)] for row, now in self.folders]
        )

    def changes(self) -> list[dict[str, Any]]:
        """Each folder's change, with the analysis it is the folder of (``analysis_type``), in the
        order of the analyses. Empty when each folder is as imported, or the family was not
        imported from a delivery."""
        return [
            change
            for row, now in self.folders
            if (change := of_analysis(row.get("analysis"), _folder_change(row, now))) is not None
        ]


def _walked(now: FolderNow | None) -> str | None:
    """What a walk found of a folder, as its version reads it."""
    if now is None:
        return None
    if now.gone:
        return "gone"
    return now.fingerprint or "too_large"


async def _walk(row: Mapping[str, Any]) -> FolderNow | None:
    """The folder of a package record as a sign-out finds it; None (not walked) for a record of no
    reference delivery. A record that holds no path has a folder that is gone."""
    if _json_object(row.get("reference")) is None:
        return None
    folder = row.get("folder_path")
    return await _folder_at_sign_out(folder) if isinstance(folder, str) and folder else FolderNow(gone=True)


async def walk_family_package_folders(session: AsyncSession, family_uuid: str) -> PackageFolderWalk:
    """A sign-out's own walk of each package folder the family's source files are served from."""
    rows = (await session.execute(_FAMILY_PACKAGE_RECORDS, {"family_uuid": family_uuid})).mappings().all()
    return PackageFolderWalk(tuple([(dict(row), await _walk(row)) for row in rows]))


async def check_family_package_folders(session: AsyncSession, family_uuid: str) -> list[dict[str, Any]]:
    """A sign-out's own check of each package folder the family's source files are served from,
    one per analysis it was imported for (``check_family_package_folder``), each change with the
    analysis it is the folder of (``analysis_type``), in the order of the analyses. Empty when
    each folder is as imported, or the family was not imported from a delivery."""
    return (await walk_family_package_folders(session, family_uuid)).changes()


async def check_family_package_folder(row: Mapping[str, Any]) -> dict[str, Any] | None:
    """A sign-out's own check of the package folder an analysis's source files are served from
    (its record's ``folder_path``, in ``row`` with its ``reference`` delivery and the
    ``file_listing`` kept with it): its fingerprint now, stat-only, against the fingerprint the
    reference delivery was imported with (the owner's decision of 2026-11-11). None when
    the folder is as imported, or the analysis was not imported from a delivery; else the change,
    in ``source_change_out``'s shape, with ``found_at_sign_out``: what changed (read against the
    reference's listing), or, for a folder that cannot be listed, cannot be read in
    ``SIGN_OUT_FOLDER_CHECK_SECONDS``, whose path the record does not hold, or that CoGA serves no
    file from (outside every import root: it is not listed), that it is gone or cannot be read.
    Never fails open: an error reading the folder is a change, not a pass. A
    folder of more entries than a listing keeps is fingerprinted all the same; one too large to
    fingerprint has changed (the reference was fingerprinted)."""
    return _folder_change(row, await _walk(row))


def _folder_change(row: Mapping[str, Any], now: FolderNow | None) -> dict[str, Any] | None:
    """What ``check_family_package_folder`` says of a package record whose folder was found as
    ``now`` (None: not walked, the record has no reference delivery)."""
    reference = _json_object(row.get("reference"))
    if reference is None or now is None:
        return None
    imported = reference.get("package_fingerprint")
    folder = row.get("folder_path")
    if not now.gone and now.fingerprint is not None and now.fingerprint == imported:
        return None
    if now.gone:
        change = gone_source("")
    else:
        listing = now.listing.entries if now.listing is not None else None
        change = changed_source(now.fingerprint, listing_difference(_json_object(row.get("file_listing")), listing), "")
    return source_change_out(
        {
            **change,
            "delivery_id": reference.get("id"),
            "folder": Path(folder).name if isinstance(folder, str) and folder else "",
            "imported_fingerprint": imported if isinstance(imported, str) else None,
            "detected_at": None,
            "found_at_sign_out": True,
        }
    )


def sign_out_source_changes(
    watcher: Sequence[Mapping[str, Any]], own: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """What a sign-out records of the family's package folders: per analysis (``analysis_type``),
    the watcher's last finding and the sign-out's own check together
    (``sign_out_source_change``), in the order of the analyses."""
    by_watcher = {str(change.get("analysis_type")): change for change in watcher}
    by_own = {str(change.get("analysis_type")): change for change in own}
    changes: list[dict[str, Any]] = []
    for analysis in sorted(set(by_watcher) | set(by_own)):
        change = sign_out_source_change(by_watcher.get(analysis), by_own.get(analysis))
        if change is not None:
            changes.append({**change, "analysis_type": analysis})
    return changes


def sign_out_source_change(
    watcher: Mapping[str, Any] | None, own: Mapping[str, Any] | None
) -> dict[str, Any] | None:
    """What a sign-out records of the package folder: the watcher's last finding (``watcher``,
    ``family_package_source_changes``) and its own check (``own``, ``check_family_package_folder``),
    together. The own check's change, unless the watcher found the same already (the same kind
    and, for a changed folder, the same fingerprint), whose finding it keeps, or the watcher's
    folder was confirmed as archived and the check finds it still gone. With no own change, the
    watcher's finding, a change the watcher raised still warning: the next round ends it."""
    if own is None:
        return dict(watcher) if watcher is not None else None
    if watcher is not None:
        if watcher.get("archived") is not None:
            if own.get("kind") == "gone":
                return dict(watcher)
        elif watcher.get("kind") == own.get("kind") and (
            own.get("kind") == "gone" or watcher.get("fingerprint") == own.get("fingerprint")
        ):
            return dict(watcher)
    return dict(own)
