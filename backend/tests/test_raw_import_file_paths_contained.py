"""Raw-file download, Verify, the list and the purges keep to the family's own folders.

Every importer records the source file it read in ``raw_import_files``. The admin page lists
the rows, downloads a file and verifies its SHA-256 at the recorded ``storage_path``, and a
family or sample delete unlinks the family's ``managed`` copies (web uploads, written under
``data/raw_imports``). The path is read back from the database as data; used as found, an
edited row would let an admin download or hash any file the backend can read, and turn a
family or sample delete into deleting any file the backend may write.

A recorded local path is read only when its real path, symlinks resolved, lies inside the
package folder the family's own import read (``families.metadata.package_import.folder_path``,
below a local import root, as the IGV endpoints serve a sample's files) or the upload folder,
which holds every managed copy (an upload, a manifest kept for an import); the file is then
read by that real path. Any other path, another family's package in the import area among
them, is refused before anything is read: the download and Verify answer 403 and log it, and the
list shows the file unavailable. A purge unlinks a managed copy only inside the upload folder, skips any
other row with a log line, and never unlinks its path. A package folder need not be named after
its family, nor an upload folder after the family's present ID.

The paths and IDs are synthetic, under ``tmp_path``: ``imports`` is the import root, holding
F1's package ``run-2026-10`` and F2's ``run-other``; ``data`` the data directory and
``elsewhere`` a folder the backend may read and write that is none of them.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import logging
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException
import httpx
import pytest

from backend.app.core.config import settings
from backend.app.core.postgres import get_postgres_session
from backend.app.main import app
from backend.app.middleware import request_logging
from backend.app.routers import admin, raw_file_downloads
from backend.app.services import admin_service
from backend.app.services import raw_import_files_pg as rif
from backend.app.services.access_control import CurrentUser

OUTSIDE = (
    "The file's recorded storage path lies outside its family's package folders (below "
    "FAMILY_IMPORT_ROOTS) and CoGA's upload folder, so the file is not read."
)


def _place(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    return path


@pytest.fixture()
def where(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The folders, with a file in each: F1's package file in a package folder that is not
    named after its family, F2's package file beside it, a file at the import root itself, an
    upload in the family's upload folder, and a secret elsewhere; a link in the
    package to the secret, one to the package file and one to F2's package file. ``folder`` is
    F1's package folder, as its import recorded it."""
    base = Path(os.path.realpath(tmp_path))
    imports, data, elsewhere = (base / name for name in ("imports", "data", "elsewhere"))
    monkeypatch.setattr(settings, "family_import_roots", [str(imports)])
    monkeypatch.setattr(rif, "DATA_DIR", data)
    found = SimpleNamespace(
        package=_place(imports / "run-2026-10" / "F1.vcf.gz", "package file"),
        other_package=_place(imports / "run-other" / "F2.vcf.gz", "another family's package"),
        at_root=_place(imports / "loose.vcf.gz", "a file at the import root"),
        upload=_place(data / "raw_imports" / "F1" / "0a1b2c__upload.vcf", "upload"),
        secret=_place(elsewhere / "secret.txt", "secret"),
        folder=str(imports / "run-2026-10"),
        imports=imports,
        data=data,
        elsewhere=elsewhere,
        base=base,
    )
    (imports / "run-2026-10" / "linked-out.txt").symlink_to(found.secret)
    (imports / "run-2026-10" / "linked-in.vcf.gz").symlink_to(found.package)
    (imports / "run-2026-10" / "linked-across.vcf.gz").symlink_to(found.other_package)
    return found


# Recorded paths outside the folders, as an edited row could hold them.
def _outside_paths(where: SimpleNamespace) -> dict[str, str]:
    return {
        "an absolute path elsewhere": str(where.secret),
        "`..` that climbs out of the import root": str(where.imports / "run-2026-10" / ".." / ".." / "elsewhere" / "secret.txt"),
        "a symlink in the package that leads out": str(where.imports / "run-2026-10" / "linked-out.txt"),
        "a folder beside the import root sharing its name": str(_place(where.base / "imports-old" / "F1.vcf.gz", "old")),
        "a folder beside the upload folder sharing its name": str(_place(where.data / "raw_imports-old" / "x.vcf", "old")),
        "the data directory outside the upload folder": str(_place(where.data / "F1" / "F1.vcf.gz", "flat")),
        "a relative path": "elsewhere/secret.txt",
    }


OUTSIDE_CASES = [
    "an absolute path elsewhere",
    "`..` that climbs out of the import root",
    "a symlink in the package that leads out",
    "a folder beside the import root sharing its name",
    "a folder beside the upload folder sharing its name",
    "the data directory outside the upload folder",
    "a relative path",
]


# Recorded paths in the import area outside the family's own package, as an edited row could
# hold them: below the import root.
def _other_package_paths(where: SimpleNamespace) -> dict[str, str]:
    return {
        "another family's package": str(where.other_package),
        "`..` from the package into another's": str(where.imports / "run-2026-10" / ".." / "run-other" / "F2.vcf.gz"),
        "a symlink in the package into another's": str(where.imports / "run-2026-10" / "linked-across.vcf.gz"),
        "a file at the import root": str(where.at_root),
    }


OTHER_PACKAGE_CASES = [
    "another family's package",
    "`..` from the package into another's",
    "a symlink in the package into another's",
    "a file at the import root",
]


def _record(
    storage_path: str, record_id: str = "rec-1", sha256: str | None = None, *, package_folder: Any
) -> dict[str, Any]:
    """A raw-file record as the admin page reads it, with its family's package folder."""
    return {
        "id": record_id,
        "storage_path": storage_path,
        "file_name": "F1.vcf.gz",
        "sha256": sha256,
        "package_folders": [package_folder],
    }


def _sha256(content: str) -> str:
    return hashlib.sha256(content.encode()).hexdigest()


# --------------------------------------------------------------------------- #
# Download, through the app
# --------------------------------------------------------------------------- #


@pytest.fixture()
def records(monkeypatch: pytest.MonkeyPatch) -> dict[str, dict[str, Any]]:
    """The app with a signed-in admin; the raw-file records it finds, by id, are the returned
    mapping's."""
    found: dict[str, dict[str, Any]] = {}

    async def record_by_id(session: Any, *, file_id: str) -> dict[str, Any]:
        if file_id not in found:
            raise HTTPException(status_code=404, detail="File not found")
        return found[file_id]

    async def no_session():
        yield None

    async def an_admin() -> CurrentUser:
        return CurrentUser(
            id="user-admin",
            username="admin@example.com",
            email="admin@example.com",
            role="admin",
            created_at=datetime.now(timezone.utc),
        )

    async def keep_audit_row(payload: Any) -> None:
        return None

    async def a_redeemed_ticket(session: Any, *, ticket: str, file_id: str) -> CurrentUser:
        return await an_admin()

    # The download reads the record through its router's name, Verify through the service's;
    # the download's ticket is test_raw_file_download_tickets.py's.
    monkeypatch.setattr(raw_file_downloads, "get_raw_import_file_record", record_by_id)
    monkeypatch.setattr(raw_file_downloads, "redeem_download_ticket", a_redeemed_ticket)
    monkeypatch.setattr(admin_service, "get_raw_import_file_record", record_by_id)
    monkeypatch.setattr(request_logging, "write_audit_log_event", keep_audit_row)
    monkeypatch.setitem(app.dependency_overrides, get_postgres_session, no_session)
    monkeypatch.setitem(app.dependency_overrides, admin.get_current_admin_user, an_admin)
    return found


async def _download(records: dict[str, dict[str, Any]], storage_path: str, package_folder: Any) -> tuple[int, Any]:
    records["rec-1"] = _record(storage_path, package_folder=package_folder)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://coga.test") as client:
        response = await client.get("/api/admin/data/files/rec-1/download", params={"token": "ticket"})
    if response.status_code == 200:
        return 200, response.text
    return response.status_code, response.json()["detail"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("which", "content"),
    [
        ("package", "package file"),
        ("upload", "upload"),
        ("link to the package file", "package file"),
    ],
)
async def test_a_file_in_the_folders_is_downloaded(
    where: SimpleNamespace, records: dict[str, dict[str, Any]], which: str, content: str
) -> None:
    path = {
        "package": where.package,
        "upload": where.upload,
        "link to the package file": where.imports / "run-2026-10" / "linked-in.vcf.gz",
    }[which]

    assert await _download(records, str(path), where.folder) == (200, content)


@pytest.mark.asyncio
@pytest.mark.parametrize("case", OTHER_PACKAGE_CASES)
async def test_a_file_in_the_import_area_outside_the_familys_package_is_not_downloaded(
    where: SimpleNamespace, records: dict[str, dict[str, Any]], case: str
) -> None:
    # refused, another family's package file among them.
    assert await _download(records, _other_package_paths(where)[case], where.folder) == (403, OUTSIDE)


@pytest.mark.asyncio
async def test_a_family_whose_package_folder_is_unusable_has_only_its_uploads_read(
    where: SimpleNamespace, records: dict[str, dict[str, Any]]
) -> None:
    # The family's package folder comes back from the database as data, and is used only when
    # it lies below a local import root, as the IGV endpoints use it.
    for package_folder in (
        None,  # never imported from a package (a family made in the Family Builder)
        str(where.imports),  # the import root itself, with every family's package below it
        str(where.elsewhere),  # outside the import roots
        "run-2026-10",  # a relative path
        42,  # not text
    ):
        assert await _download(records, str(where.package), package_folder) == (403, OUTSIDE), package_folder
        assert await _download(records, str(where.upload), package_folder) == (200, "upload"), package_folder


@pytest.mark.asyncio
@pytest.mark.parametrize("case", OUTSIDE_CASES)
async def test_a_recorded_path_outside_the_folders_is_not_downloaded(
    where: SimpleNamespace, records: dict[str, dict[str, Any]], case: str, caplog: pytest.LogCaptureFixture
) -> None:
    storage_path = _outside_paths(where)[case]

    with caplog.at_level(logging.WARNING, logger=rif.__name__):
        answer = await _download(records, storage_path, where.folder)

    # Refused, the relative path too: it is not looked up from the backend's working directory.
    assert answer == (403, OUTSIDE)
    # The line names the record and the kind of place, never the path: it can name another
    # family's folder (the owner's decision of 2026-11-10).
    kind = "a relative local path" if case == "a relative path" else "an absolute local path"
    messages = [record.getMessage() for record in caplog.records if record.name == rif.__name__]
    assert messages == [
        f"Raw file rec-1 was not read: its recorded storage path ({kind}) is outside its "
        "family's package folder and the upload folder"
    ]
    assert storage_path not in messages[0]



@pytest.mark.parametrize(
    ("storage_path", "kind"),
    [
        ("/data/families/OTHER_FAMILY/snv/OTHER_FAMILY.vcf.gz", "an absolute local path"),
        ("OTHER_FAMILY/snv.vcf.gz", "a relative local path"),
        ("", "no path"),
        (None, "no path"),
    ],
)
def test_a_refused_path_is_logged_by_its_kind_never_as_written(storage_path: object, kind: str) -> None:
    # A refused path can name another family's folder, and so its ID: the log line gives its
    # kind; the record, by its ID, keeps the path (the owner's decision of 2026-11-10).
    assert rif._storage_path_kind(storage_path) == kind

@pytest.mark.asyncio
async def test_a_missing_file_is_gone(
    where: SimpleNamespace, records: dict[str, dict[str, Any]]
) -> None:
    assert await _download(records, str(where.imports / "run-2026-10" / "gone.vcf.gz"), where.folder) == (
        410,
        "The source file is no longer available at its storage path.",
    )
    assert await _download(records, "", where.folder) == (410, "The source file is no longer available at its storage path.")


@pytest.mark.asyncio
async def test_with_no_import_roots_only_the_upload_folder_is_read(
    where: SimpleNamespace, records: dict[str, dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    # FAMILY_IMPORT_ROOTS empty: the import takes a package folder anywhere (development
    # mode). A recorded path is still bounded: by the upload folder alone, as the IGV
    # endpoints serve nothing from a package folder no root lists.
    monkeypatch.setattr(settings, "family_import_roots", [])

    assert await _download(records, str(where.package), where.folder) == (403, OUTSIDE)
    assert await _download(records, str(where.secret), where.folder) == (403, OUTSIDE)
    assert await _download(records, str(where.upload), where.folder) == (200, "upload")


# --------------------------------------------------------------------------- #
# Verify
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
@pytest.mark.parametrize("case", OUTSIDE_CASES + OTHER_PACKAGE_CASES)
async def test_verify_refuses_a_recorded_path_outside_the_folders_without_reading_it(
    where: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    def no_read(path: Path) -> Any:
        raise AssertionError(f"{path} was read")

    monkeypatch.setattr(rif, "_hash_and_size", no_read)
    storage_path = {**_outside_paths(where), **_other_package_paths(where)}[case]

    with pytest.raises(HTTPException) as refused:
        # Refused before the file is hashed (a path outside the import area,
        # one in it outside the family's package).
        await rif.verify_raw_import_file(_record(storage_path, sha256=_sha256("secret"), package_folder=where.folder))

    assert (refused.value.status_code, refused.value.detail) == (403, OUTSIDE)


@pytest.mark.asyncio
async def test_verify_reads_a_file_in_the_folders_by_its_real_path(where: SimpleNamespace) -> None:
    for path, content in (
        (where.package, "package file"),
        (where.upload, "upload"),
        (where.imports / "run-2026-10" / "linked-in.vcf.gz", "package file"),
    ):
        result = await rif.verify_raw_import_file(_record(str(path), sha256=_sha256(content), package_folder=where.folder))
        assert (result["status"], result["computed_sha256"]) == ("verified", _sha256(content)), path

    missing = await rif.verify_raw_import_file(
        _record(str(where.imports / "run-2026-10" / "gone.vcf.gz"), sha256="ab" * 32, package_folder=where.folder)
    )
    assert missing["status"] == "missing"


@pytest.mark.asyncio
async def test_verify_through_the_app_answers_403_for_a_path_outside_the_folders(
    where: SimpleNamespace, records: dict[str, dict[str, Any]]
) -> None:
    records["rec-1"] = _record(str(where.secret), sha256=_sha256("secret"), package_folder=where.folder)
    records["rec-2"] = _record(
        str(where.package), record_id="rec-2", sha256=_sha256("package file"), package_folder=where.folder
    )
    records["rec-3"] = _record(
        str(where.other_package),
        record_id="rec-3",
        sha256=_sha256("another family's package"),
        package_folder=where.folder,
    )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://coga.test") as client:
        refused = await client.post("/api/admin/data/files/rec-1/verify")
        verified = await client.post("/api/admin/data/files/rec-2/verify")
        across = await client.post("/api/admin/data/files/rec-3/verify")

    # The secret and the other package's file are refused; the family's own is verified.
    assert (refused.status_code, refused.json()) == (403, {"detail": OUTSIDE})
    assert (verified.status_code, verified.json()["status"]) == (200, "verified")
    assert (across.status_code, across.json()) == (403, {"detail": OUTSIDE})


# --------------------------------------------------------------------------- #
# The list
# --------------------------------------------------------------------------- #


class _ListSession:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    async def execute(self, statement: Any, params: Any) -> Any:
        return SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: self.rows))


@pytest.mark.asyncio
async def test_the_list_shows_a_file_outside_the_folders_unavailable(where: SimpleNamespace) -> None:
    outside = {**_outside_paths(where), **_other_package_paths(where)}
    cases = OUTSIDE_CASES + OTHER_PACKAGE_CASES
    paths = [
        str(where.package),
        str(where.upload),
        str(where.imports / "run-2026-10" / "gone.vcf.gz"),
        *(outside[case] for case in cases),
    ]
    # Each row is read with its family's package folders (one per analysis it was imported for).
    rows = [{"storage_path": path, "created_at": None, "package_folders": [where.folder]} for path in paths]

    listed = await rif.list_raw_import_files(_ListSession(rows), "family-uuid")  # type: ignore[arg-type]

    availability = [(row["exists"], row["download_available"]) for row in listed]
    # A file outside the folders is listed neither present nor downloadable, whether it lies
    # outside the import area, in another family's package or at the import root.
    assert availability == [(True, True), (True, True)] + [(False, False)] * (1 + len(cases))
    # And the row says why: a file that is gone is not a location CoGA does not read.
    assert [row["outside_read_folders"] for row in listed] == [False, False, False] + [True] * len(cases)


# --------------------------------------------------------------------------- #
# The purges: the managed rows read in a delete's transaction, their copies unlinked once
# it has committed (test_deletions_unlink_files_after_commit.py)
# --------------------------------------------------------------------------- #


class _PurgeSession:
    """Answers the read of the managed rows with ``(storage_path, record id)`` rows."""

    def __init__(self, rows: list[tuple[str, str]]) -> None:
        self.rows = rows
        self.params: list[Any] = []

    async def execute(self, statement: Any, params: Any) -> Any:
        self.params.append(params)
        return SimpleNamespace(fetchall=lambda: self.rows)


@pytest.mark.asyncio
async def test_a_family_delete_unlinks_only_managed_copies_in_the_upload_folder(
    where: SimpleNamespace, caplog: pytest.LogCaptureFixture
) -> None:
    uploads = where.data / "raw_imports"
    # The family's upload under an ID it no longer has: its folder is not named after it.
    renamed = _place(uploads / "F1-OLD" / "3d4e5f__upload.vcf", "upload under the former ID")
    kept_target = _place(uploads / "F1" / "6a7b8c__other.vcf", "another upload")
    (uploads / "F1" / "linked-in.vcf").symlink_to(kept_target)
    victims = {name: _place(where.elsewhere / f"{name}.txt", name) for name in ("victim", "climbed", "linked")}
    (uploads / "F1" / "linked-out.vcf").symlink_to(victims["linked"])
    # An upload folder that is a link to a folder elsewhere.
    victims["folder"] = _place(where.elsewhere / "folder-target" / "folder.txt", "folder")
    (uploads / "F9").symlink_to(where.elsewhere / "folder-target")

    rows = [
        (str(where.upload), "rec-upload"),
        (str(renamed), "rec-renamed"),
        (str(uploads / "F1" / "linked-in.vcf"), "rec-link-in"),
        # As an edited managed row could hold them:
        (str(where.package), "rec-package"),
        (str(victims["victim"]), "rec-elsewhere"),
        (str(uploads / "F1" / ".." / ".." / ".." / "elsewhere" / "climbed.txt"), "rec-climbed"),
        (str(uploads / "F1" / "linked-out.vcf"), "rec-link-out"),
        (str(uploads / "F9" / "folder.txt"), "rec-folder-link"),
    ]
    session = _PurgeSession(rows)

    with caplog.at_level(logging.WARNING, logger=rif.__name__):
        listed = await rif.family_managed_files(session, "family-uuid")  # type: ignore[arg-type]
        removed = await rif.unlink_managed_files(listed)

    assert session.params == [{"family_uuid": "family-uuid"}]
    assert listed == rows
    assert removed == 3
    assert not where.upload.exists() and not renamed.exists()
    # The link inside the folder is unlinked, never its target.
    assert not (uploads / "F1" / "linked-in.vcf").is_symlink() and kept_target.read_text() == "another upload"
    # The package file, the file elsewhere, the one reached by `..` and the one reached
    # through the linked folder are kept.
    assert where.package.read_text() == "package file"
    assert {name: path.read_text() for name, path in victims.items()} == {name: name for name in victims}
    assert (uploads / "F1" / "linked-out.vcf").is_symlink()
    skipped = ("rec-package", "rec-elsewhere", "rec-climbed", "rec-link-out", "rec-folder-link")
    paths = dict((record_id, path) for path, record_id in rows)
    messages = [record.getMessage() for record in caplog.records if record.name == rif.__name__]
    assert messages == [
        f"The file of raw-file record {record_id} was not deleted: its recorded storage path "
        "(an absolute local path) is outside the upload folder"
        for record_id in skipped
    ]
    # Never the path: it can name another family's folder.
    assert not any(paths[record_id] in message for record_id in skipped for message in messages)


@pytest.mark.asyncio
async def test_a_sample_delete_unlinks_only_managed_copies_in_the_upload_folder(where: SimpleNamespace) -> None:
    session = _PurgeSession([(str(where.upload), "rec-upload"), (str(where.secret), "rec-secret")])

    listed = await rif.sample_managed_files(session, "sample-uuid")  # type: ignore[arg-type]
    removed = await rif.unlink_managed_files(listed)

    assert session.params == [{"sample_uuid": "sample-uuid"}]
    assert removed == 1 and not where.upload.exists()
    # Kept: it is outside the upload folder.
    assert where.secret.read_text() == "secret"
