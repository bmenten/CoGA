"""The watched folders as the import watcher reads them: the roots, the package folders in a root,
the project folder of a package folder, its fingerprint and file listing, and the batched walk of
several folders at once (``import_watcher``)."""

from __future__ import annotations

import asyncio
from collections.abc import Collection
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

from ..core.config import settings
from .coga_package import PACKAGE_FILE_NAME
from .coga_package_reader import PackageRead, read_package_file
from .family_package_fingerprint import (
    PackageFolderTooLarge,
    PackageListing,
    package_fingerprint,
    package_listing,
)
from .family_package_source import _authorized_local_roots, _listed_package_folder

logger = logging.getLogger(__name__)


# The package folders a round walks at a time (reads its package file, lists it): a share answers
# several at once faster than one after another.
WALKS_AT_A_TIME = 4


def watch_roots() -> list[Path]:
    """The watched import folders: each local folder of FAMILY_IMPORT_WATCH_ROOTS that lies under
    FAMILY_IMPORT_ROOTS (any folder, in development with no roots configured), resolved. One
    outside the import roots is left out, and the log says how many."""
    roots: list[Path] = []
    import_roots = _authorized_local_roots()
    left_out = 0
    for written in settings.family_import_watch_roots:
        path = Path(written).expanduser().resolve()
        if settings.family_import_roots and not any(path == root or root in path.parents for root in import_roots):
            left_out += 1
            continue
        if path not in roots:
            roots.append(path)
    if left_out:
        logger.warning(
            "%d of FAMILY_IMPORT_WATCH_ROOTS is not watched: a folder outside FAMILY_IMPORT_ROOTS",
            left_out,
        )
    return roots


@dataclass(slots=True)
class WatchedFolderListing:
    """A watched folder as a round lists it: ``folders``, the package folders in it that hold a
    package file (in its project folders, and directly in it); ``empty``, whether it lists nothing
    but hidden entries (a share that is not mounted reads as an empty folder; one that lists any
    other entry is mounted)."""

    folders: list[Path]
    empty: bool
    # The project folders in it that could not be listed: what lies in them is not missing.
    unreadable: list[Path] = field(default_factory=list)


def _names_in(folder: Path) -> list[str] | None:
    """The entries of ``folder`` but its hidden ones, sorted; None when it cannot be read."""
    try:
        with os.scandir(folder) as listing:
            return sorted(entry.name for entry in listing if not entry.name.startswith("."))
    except OSError:
        return None


def _holds_package_file(folder: Path) -> bool:
    try:
        os.lstat(folder / PACKAGE_FILE_NAME)
    except OSError:
        return False
    return True


def marked_folders(root: Path, *, skip_folders: Collection[str] = ()) -> WatchedFolderListing | None:
    """The package folders in the watched folder ``root`` that hold a package file, as selection
    takes them (``_listed_package_folder``: links resolved, none out of the import roots), and
    whether ``root`` lists nothing but hidden entries; None when ``root`` cannot be read.

    The watched folder holds a folder per project, named as the project, and a pipeline delivers
    each package folder into the folder of its project (``<root>/<project>/<package>``, the owner's
    decision of 2026-11-10). A folder directly in ``root`` that holds a package file is a package
    folder too, outside any project folder: its delivery needs attention for it
    (``package_not_in_project_folder``). A project folder that cannot be listed is named
    (``unreadable``): the deliveries in it are not missing, as for a watched folder that cannot be
    read.

    Entries matching ``skip_folders`` (already settled imported folders on an incremental round)
    bypass ``_holds_package_file`` ``lstat`` calls while staying present in ``folders`` so
    ``mark_missing`` does not treat them as gone."""
    if not root.is_dir():
        return None
    names = _names_in(root)
    if names is None:
        return None
    skipped = set(skip_folders) if skip_folders else None
    folders: list[Path] = []
    seen: set[Path] = set()
    unreadable: list[Path] = []
    for name in names:
        raw_child = root / name
        if skipped is not None and str(raw_child) in skipped:
            if raw_child not in seen:
                seen.add(raw_child)
                folders.append(raw_child)
            continue
        child = _listed_package_folder(raw_child)
        if child is None or not child.is_dir():
            continue
        if (skipped is not None and str(child) in skipped) or _holds_package_file(child):
            if child not in seen:
                seen.add(child)
                folders.append(child)
            continue
        inner_names = _names_in(child)
        if inner_names is None:
            unreadable.append(child)
            continue
        for inner in inner_names:
            raw_inner = child / inner
            if skipped is not None and str(raw_inner) in skipped:
                if raw_inner not in seen:
                    seen.add(raw_inner)
                    folders.append(raw_inner)
                continue
            folder = _listed_package_folder(raw_inner)
            if folder is None or not folder.is_dir():
                continue
            if (skipped is not None and str(folder) in skipped) or _holds_package_file(folder):
                if folder not in seen:
                    seen.add(folder)
                    folders.append(folder)
    return WatchedFolderListing(folders=folders, empty=not names, unreadable=unreadable)


def project_folder_of(root: Path, folder: Path) -> str | None:
    """The name of the project folder the package folder ``folder`` lies in under the watched
    folder ``root``; None when it lies directly in ``root``."""
    return None if folder.parent.resolve() == root.resolve() else folder.parent.name


async def _fingerprint(folder: Path) -> str | None:
    try:
        return (await asyncio.to_thread(package_fingerprint, folder, kept_manifest_sha256=None)).sha256
    except (OSError, PackageFolderTooLarge):
        return None


async def _listing(folder: Path) -> PackageListing | None:
    """The folder's fingerprint and its listing, from one walk (``package_listing``); None when it
    cannot be read whole."""
    try:
        return await asyncio.to_thread(package_listing, folder)
    except (OSError, PackageFolderTooLarge):
        return None


@dataclass(frozen=True, slots=True)
class WalkedFolder:
    """A package folder as a round walked it: its package file as read (``read``) and, for one
    that offers a delivery, its listing (``listing``: None when it cannot be read whole)."""

    folder: Path
    read: PackageRead
    listing: PackageListing | None = None


async def walk_folder(folder: Path) -> WalkedFolder:
    """Read the folder's package file and, when it offers a delivery, list the folder."""
    read = await asyncio.to_thread(read_package_file, folder)
    return WalkedFolder(folder, read, await _listing(folder) if read.offered else None)


async def walk_folders(folders: list[Path]) -> list[WalkedFolder]:
    """``walk_folder`` of each of ``folders``, ``WALKS_AT_A_TIME`` at a time, in their order."""
    walks = asyncio.Semaphore(WALKS_AT_A_TIME)

    async def walk(folder: Path) -> WalkedFolder:
        async with walks:
            return await walk_folder(folder)

    return list(await asyncio.gather(*(walk(folder) for folder in folders)))
