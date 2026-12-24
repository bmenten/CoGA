"""A package folder checked against the files its package file lists (``coga_package``).

``check_package_files`` looks for each listed file: there, of its size (else the copy runs still)
and, when the file gives one, of its checksum (else the copy is not what the pipeline made; without
one CoGA computes the SHA-256 and the copy is unchecked), and names the files the folder holds that
the package file does not list. ``read_unlisted_files`` reads such files that the import reads, so
that CoGA lists them itself (``import_watcher_assess.assess_delivery``).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path, PurePosixPath
import stat

from .coga_package import PACKAGE_FILE_NAME, PackageFile
from .coga_package_issues import PackageIssue
from .family_package_fingerprint import PACKAGE_FINGERPRINT_MAX_ENTRIES, PackageFolderTooLarge

# Written by a file browser, never by a pipeline, and the package file itself (and its temporary
# name while it is written): not reported as unlisted.
_IGNORED_NAMES = frozenset({".DS_Store", "Thumbs.db", "desktop.ini", PACKAGE_FILE_NAME})
_IGNORED_PREFIXES = ("._", f".{PACKAGE_FILE_NAME}")


@dataclass(slots=True)
class FileCheck:
    """A folder checked against its package file's ``files``: the issues that keep it from import
    (``location``: the file's path), whether the copy is still running (``incomplete``: a file
    missing or of another size), the files present that the package file does not list, each
    listed file's SHA-256 as computed, and the listed files the package file gives no checksum
    for (``without_checksum``: their SHA-256 is CoGA's alone, not checked against the pipeline's)."""

    issues: list[PackageIssue] = field(default_factory=list)
    incomplete: bool = False
    unlisted: list[str] = field(default_factory=list)
    sha256: dict[str, str] = field(default_factory=dict)
    without_checksum: list[str] = field(default_factory=list)


def _path_in_folder(folder: Path, written: str) -> bool:
    """Whether the listed path ``written`` (one the format allows) stays in the folder once its
    links are followed."""
    resolved = os.path.realpath(folder / PurePosixPath(written))
    return resolved.startswith(os.path.realpath(folder) + os.sep)


def _checksums(path: Path, *, md5: bool) -> tuple[str, str | None]:
    """The file's SHA-256, and its MD5 when asked, in one read."""
    sha256_digest = hashlib.sha256()
    md5_digest = hashlib.md5(usedforsecurity=False) if md5 else None
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(8 * 1024 * 1024), b""):
            sha256_digest.update(block)
            if md5_digest is not None:
                md5_digest.update(block)
    return sha256_digest.hexdigest(), md5_digest.hexdigest() if md5_digest is not None else None


def _folder_files(folder: Path) -> list[str]:
    """Every regular file in the package folder, as a path in it, but those a file browser writes
    and the package file itself; links are not followed."""
    found: list[str] = []
    pending = [(folder, "")]
    seen = 0
    while pending:
        current, relative = pending.pop()
        try:
            with os.scandir(current) as listing:
                entries = list(listing)
        except OSError:
            continue
        for entry in entries:
            if entry.name in _IGNORED_NAMES or entry.name.startswith(_IGNORED_PREFIXES):
                continue
            seen += 1
            if seen > PACKAGE_FINGERPRINT_MAX_ENTRIES:
                raise PackageFolderTooLarge(PACKAGE_FINGERPRINT_MAX_ENTRIES)
            path = f"{relative}/{entry.name}" if relative else entry.name
            try:
                if entry.is_dir(follow_symlinks=False):
                    pending.append((Path(entry.path), path))
                elif entry.is_file(follow_symlinks=False):
                    found.append(path)
            except OSError:
                continue
    return sorted(found)


def check_package_files(folder: Path, files: Iterable[PackageFile], *, checksums: bool) -> FileCheck:
    """Check the package folder ``folder`` against the files its package file lists (paths the
    format allows, each listed once: ``package_issues``); with ``checksums`` each file is read once:
    its SHA-256 is compared with the package file's, or its MD5 when the file gives only that, and
    kept; a file the package file gives no checksum for has its SHA-256 computed and kept, and is
    named in ``without_checksum``. Without ``checksums``, only paths and sizes are compared (a
    cheap look whether the copy has finished)."""
    check = FileCheck()
    listed: dict[str, PackageFile] = {}
    for entry in files:
        if not _path_in_folder(folder, entry.path):
            check.issues.append(
                PackageIssue("file_outside", f"A file {PACKAGE_FILE_NAME} lists leads out of the package folder.", entry.path)
            )
            continue
        listed.setdefault(entry.path, entry)
    for path, entry in sorted(listed.items()):
        try:
            info = os.lstat(folder / path)
        except OSError:
            check.incomplete = True
            check.issues.append(PackageIssue("file_missing", f"A file {PACKAGE_FILE_NAME} lists is not in the folder yet.", path))
            continue
        if not stat.S_ISREG(info.st_mode):
            check.issues.append(PackageIssue("file_not_regular", f"A file {PACKAGE_FILE_NAME} lists is a link or a folder.", path))
            continue
        if info.st_size != entry.size:
            check.incomplete = True
            check.issues.append(
                PackageIssue(
                    "file_size_differs", f"A file has another size than {PACKAGE_FILE_NAME} lists: the copy may still run.", path
                )
            )
            continue
        if not checksums:
            continue
        try:
            sha256, md5 = _checksums(folder / path, md5=entry.sha256 is None and entry.md5 is not None)
        except OSError:
            check.issues.append(PackageIssue("file_unreadable", f"A file {PACKAGE_FILE_NAME} lists could not be read.", path))
            continue
        if entry.sha256 is None and entry.md5 is None:
            check.without_checksum.append(path)
        elif (entry.sha256 is not None and sha256 != entry.sha256) or (entry.sha256 is None and md5 != entry.md5):
            check.issues.append(
                PackageIssue(
                    "file_checksum_differs",
                    f"A file's checksum differs from the one in {PACKAGE_FILE_NAME}: the copy is not what the pipeline made.",
                    path,
                )
            )
            continue
        check.sha256[path] = sha256
    present = set(_folder_files(folder))
    check.unlisted = sorted(present - set(listed))
    return check


@dataclass(slots=True)
class UnlistedRead:
    """Files of a package folder its package file does not list, read for CoGA to list them:
    each file read (``listed``: its entry in ``files``, with its size and no checksum, as the
    pipeline gave none) with its SHA-256, and the paths that are no regular file in the folder, or
    could not be read (``unreadable``)."""

    listed: list[PackageFile] = field(default_factory=list)
    sha256: dict[str, str] = field(default_factory=dict)
    unreadable: list[str] = field(default_factory=list)


def read_unlisted_files(folder: Path, paths: Iterable[str]) -> UnlistedRead:
    """Read the files ``paths`` of the package folder ``folder``, which its package file does not
    list, once each: its size and SHA-256. A path the format does not allow, that leads out of the
    folder, or that is a link, a folder or a file that cannot be read is ``unreadable``."""
    read = UnlistedRead()
    for path in sorted(set(paths)):
        try:
            if not _path_in_folder(folder, path):
                raise OSError(path)
            info = os.lstat(folder / path)
            if not stat.S_ISREG(info.st_mode):
                raise OSError(path)
            entry = PackageFile(path=path, size=info.st_size)
            sha256, _md5 = _checksums(folder / path, md5=False)
        except (OSError, ValueError):  # a ValidationError is a ValueError: a path the format refuses
            read.unreadable.append(path)
            continue
        read.listed.append(entry)
        read.sha256[path] = sha256
    return read
