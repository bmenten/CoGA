from __future__ import annotations

import asyncio
from datetime import date
import hashlib
import logging
import os
from pathlib import Path
import tempfile
from typing import Any, Iterable, Mapping
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from fastapi import HTTPException
from sqlalchemy import bindparam, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import describe_error, error_text, scrub_log
from ..core.config import (
    HPO_PINNED_ONTOLOGY_SHA256,
    HPO_PINNED_ONTOLOGY_URL,
    HPO_PINNED_RELEASE,
    settings,
)
from ..core.sql import canonical_uuid, require_uuid, rows_matched
from . import hpo_release_download
from .access_control import CurrentUser
from .bounded_download import DownloadTooLargeError
from .hpo_admin_service import (
    get_hpo_admin_summary,
    get_loaded_hpo_release,
    hpo_release_check,
    import_hpo_ontology,
    list_hpo_admin_terms,
    preview_hpo_ontology_sync,
    search_hpo_terms,
    sync_hpo_ontology,
)
from .hpo_ontology_parser import (
    ABSENT_STATUS_VALUES,
    ANNOTATION_STATUSES,
    HPO_ID_PATTERN,
    HPO_ID_SEARCH_PATTERN,
    HPO_RELEASE_DATE_PATTERN,
    HPO_URI_PATTERN,
    PRESENT_STATUS_VALUES,
    UNKNOWN_STATUS_VALUES,
    HpoAnnotationImportIssue,
    HpoAnnotationImportRow,
    HpoFileRelease,
    HpoOntologyReleaseMetadata,
    ParsedHpoEdge,
    ParsedHpoOntology,
    ParsedHpoTerm,
    _SHA256_HEX_PATTERN,
    _hpo_source_format,
    _issue_dict,
    checked_hpo_file_release,
    compute_hpo_closure,
    normalize_annotation_status,
    normalize_hpo_id,
    parse_hpo_json_text,
    parse_hpo_obo_text,
    parse_hpo_ontology_path,
    parse_hpo_ontology_release_metadata_path,
    parse_hpo_ontology_release_metadata_text,
    parse_hpo_ontology_text,
    parse_manifest_inline_hpo,
)
from .hpo_phenotype_audit import (
    ADMIN_DELETION,
    FAMILY_BUILDER,
    PACKAGE_IMPORT,
    PED_UPLOAD,
    PHENOTYPES_DELETED_WITH_FAMILY,
    PHENOTYPES_DELETED_WITH_SAMPLE,
    PHENOTYPES_IMPORTED,
    PHENOTYPES_PUT_BACK,
    PHENOTYPES_REPLACED,
    PHENOTYPES_ROLLED_BACK,
    PhenotypeImport,
    PhenotypeKey,
    _lock_family_phenotypes,
    _record_phenotype_change,
    family_phenotype_states,
    imported_phenotype_changes,
    imported_phenotypes_side,
    imported_phenotypes_summary,
    list_family_hpo_annotations,
    lock_family_phenotype_states,
    phenotype_audit_state,
    phenotype_change_summary,
    record_imported_phenotype_changes,
    record_phenotypes_deleted_with_family,
    record_phenotypes_deleted_with_sample,
)

# hp.obo is ~10 MB; the ceiling only stops a runaway response exhausting the disk.
MAX_HPO_ONTOLOGY_BYTES = 256 * 1024 * 1024
_HPO_DOWNLOAD_CHUNK = 1 << 20

logger = logging.getLogger(__name__)

__all__ = [
    "ABSENT_STATUS_VALUES",
    "ADMIN_DELETION",
    "ANNOTATION_STATUSES",
    "FAMILY_BUILDER",
    "HPO_ID_PATTERN",
    "HPO_ID_SEARCH_PATTERN",
    "HPO_RELEASE_DATE_PATTERN",
    "HPO_URI_PATTERN",
    "HpoAnnotationImportIssue",
    "HpoAnnotationImportRow",
    "HpoFileRelease",
    "HpoOntologyChecksumMismatch",
    "HpoOntologyReleaseMetadata",
    "MAX_HPO_ONTOLOGY_BYTES",
    "PACKAGE_IMPORT",
    "PED_UPLOAD",
    "PHENOTYPES_DELETED_WITH_FAMILY",
    "PHENOTYPES_DELETED_WITH_SAMPLE",
    "PHENOTYPES_IMPORTED",
    "PHENOTYPES_PUT_BACK",
    "PHENOTYPES_REPLACED",
    "PHENOTYPES_ROLLED_BACK",
    "PRESENT_STATUS_VALUES",
    "ParsedHpoEdge",
    "ParsedHpoOntology",
    "ParsedHpoTerm",
    "PhenotypeImport",
    "PhenotypeKey",
    "UNKNOWN_STATUS_VALUES",
    "checked_hpo_file_release",
    "compute_hpo_closure",
    "create_individual_hpo_annotation",
    "delete_individual_hpo_annotation",
    "ensure_authorized_hpo_ontology_path",
    "ensure_hpo_ontology_on_startup",
    "family_phenotype_states",
    "get_hpo_admin_summary",
    "get_loaded_hpo_release",
    "hpo_ontology_candidate_paths",
    "hpo_release_check",
    "import_family_hpo_annotations",
    "import_hpo_ontology",
    "imported_phenotype_changes",
    "imported_phenotypes_side",
    "imported_phenotypes_summary",
    "list_family_hpo_annotations",
    "list_hpo_admin_terms",
    "lock_family_phenotype_states",
    "normalize_annotation_status",
    "normalize_hpo_id",
    "parse_hpo_json_text",
    "parse_hpo_obo_text",
    "parse_hpo_ontology_path",
    "parse_hpo_ontology_release_metadata_path",
    "parse_hpo_ontology_release_metadata_text",
    "parse_hpo_ontology_text",
    "parse_manifest_inline_hpo",
    "phenotype_audit_state",
    "phenotype_change_summary",
    "preview_hpo_ontology_sync",
    "read_pinned_hpo_ontology",
    "record_imported_phenotype_changes",
    "record_phenotypes_deleted_with_family",
    "record_phenotypes_deleted_with_sample",
    "resolve_hpo_ontology_path",
    "search_hpo_terms",
    "sync_hpo_ontology",
    "update_individual_hpo_annotation",
    "urlopen",
]


class _HttpsOnlyRedirects(HTTPRedirectHandler):
    """urllib's redirect handling, following a redirect only to another HTTPS URL: the
    ontology is fetched over TLS only, so a redirect from HTTPS to plain HTTP is refused. The
    pinned SHA-256 is checked whatever the transport."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        if urlparse(newurl).scheme.lower() != "https":
            raise URLError(f"redirected to {newurl}, which is not HTTPS")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


# The HPO download's opener: urllib's, with HTTPS-only redirects.
urlopen = build_opener(_HttpsOnlyRedirects).open


def hpo_ontology_candidate_paths(ontology_path: str | Path | None = None) -> list[Path]:
    repo_root = Path(__file__).resolve().parents[3]
    candidates = [
        Path(ontology_path).expanduser() if ontology_path else None,
        Path("/data/ref-data/hpo/hpo.obo"),
        Path("/data/ref-data/hpo/hp.obo"),
        repo_root / "data" / "ref-data" / "hpo" / "hpo.obo",
        repo_root / "data" / "ref-data" / "hpo" / "hp.obo",
        # Last resort for the bootstrap download when the reference-data mount is
        # read-only (Cloud Run): the file is only needed until it is imported.
        Path(tempfile.gettempdir()) / "coga-ref-data" / "hpo" / "hp.obo",
    ]
    resolved: list[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        if candidate is None:
            continue
        key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        resolved.append(candidate)
    return resolved


def resolve_hpo_ontology_path(ontology_path: str | Path | None = None) -> Path | None:
    for candidate in hpo_ontology_candidate_paths(ontology_path):
        if candidate.exists() and candidate.is_file():
            return candidate
    return None


def ensure_authorized_hpo_ontology_path(path: str | Path) -> Path:
    """Confirm an API-supplied ontology path resolves inside an authorized HPO ontology
    directory before it is opened.

    ``/admin/hpo/sync`` accepts a raw filesystem path from the request
    body; without this guard a request could point ``read_text`` at any host file (e.g.
    ``/etc/passwd``) — an admin-gated arbitrary-file read that violates least privilege
    on a clinical platform. The authorized roots are the directories of the known
    ontology locations (the configured ``HPO_ONTOLOGY_PATH`` plus the default ref-data
    dirs), so routine updates that drop a new ``hp.obo``/``hpo.json`` in place still work.
    """
    authorized_roots = {
        os.path.normpath(os.path.expanduser(str(candidate.parent)))
        for candidate in hpo_ontology_candidate_paths(settings.hpo_ontology_path)
    }
    # Validate with pure string normalization — no Path.resolve()/read_text() touches the
    # raw admin-supplied value before it is checked. os.path.normpath collapses '..' so a
    # traversal cannot escape, and requiring the file's directory to be one of the
    # authorized roots rejects absolute or relative paths pointing anywhere else.
    normalized = os.path.normpath(os.path.expanduser(str(path)))
    if os.path.dirname(normalized) in authorized_roots:
        return Path(normalized)
    raise hpo_release_download.HpoFileRefused("HPO ontology path is outside the authorized ontology directory")


def _read_bounded(response: Any, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = response.read(_HPO_DOWNLOAD_CHUNK)
        if not chunk:
            return b"".join(chunks)
        total += len(chunk)
        if total > max_bytes:
            raise DownloadTooLargeError(f"HPO ontology download exceeds {max_bytes} bytes")
        chunks.append(chunk)


class HpoOntologyChecksumMismatch(RuntimeError):
    """The backup ontology, downloaded or found in place, is not the vendored file, so it was
    refused."""


_HPO_PINNED_FILE_REMEDY = (
    "Copy the repository's data/ref-data/hpo/hp.obo there unchanged (on Cloud Run: gcloud storage "
    "cp data/ref-data/hpo/hp.obo gs://<reference-data bucket>/hpo/), or set HPO_ONTOLOGY_PATH to "
    "such a copy. A start that can reach HPO imports its newest release instead, and an "
    "administrator can apply any release under Administration, HPO terminology. Another backup "
    "release needs a reviewed change that moves HPO_PINNED_RELEASE and HPO_PINNED_ONTOLOGY_SHA256 "
    "with the vendored file (data/ref-data/hpo/README.md)."
)


def read_pinned_hpo_ontology(path: Path) -> bytes:
    """The backup ontology file's bytes, if it is the vendored release byte for byte.

    A file already in place is held to the pin (``HPO_PINNED_ONTOLOGY_SHA256``, which no setting
    overrides) as the backup download is. Any other file raises ``HpoOntologyChecksumMismatch``
    before anything is written; one that cannot be read raises ``OSError``. The bytes checked are
    the bytes returned, so the import parses exactly what was checked."""
    payload = path.read_bytes()
    digest = hashlib.sha256(payload).hexdigest()
    if digest != HPO_PINNED_ONTOLOGY_SHA256:
        raise HpoOntologyChecksumMismatch(
            f"Refused the HPO ontology file {scrub_log(path)}: it is not the vendored release "
            f"{HPO_PINNED_RELEASE}, the backup. Its SHA-256 is {digest}, the vendored file's is "
            f"{HPO_PINNED_ONTOLOGY_SHA256}. Nothing was imported, and no file was downloaded "
            f"in its place: the HPO terminology stays empty until a release is loaded. "
            f"{_HPO_PINNED_FILE_REMEDY}"
        )
    return payload


def _download_hpo_ontology_file(
    url: str,
    candidate_paths: list[Path],
    *,
    expected_sha256: str = HPO_PINNED_ONTOLOGY_SHA256,
    max_bytes: int = MAX_HPO_ONTOLOGY_BYTES,
) -> Path:
    """Download the vendored HPO release, the startup's backup, over HTTPS, bounded, checked,
    and written atomically.

    The bootstrap trusts this file as the phenotype ontology, so it is fetched over TLS
    only, capped in size, must look like an OBO file (an HTML error page would otherwise
    be imported as an empty ontology), and never leaves a partial file behind. It
    must be the pinned file: its SHA-256 must be ``expected_sha256``, by default the vendored
    file's (``HPO_PINNED_ONTOLOGY_SHA256``, which no setting overrides), checked before
    anything is written. Another file, such as a later release, is refused and no file on
    disk is touched. There is no unchecked download: without a SHA-256 to check
    against, nothing is requested.
    """
    if urlparse(url).scheme.lower() != "https":
        raise RuntimeError(f"Refusing to download the HPO ontology over a non-HTTPS URL: {url}")
    pinned = expected_sha256.strip().lower()
    if not _SHA256_HEX_PATTERN.fullmatch(pinned):
        raise RuntimeError(
            "Refusing to download the HPO ontology without a pinned SHA-256 to check it against "
            "(the pin must be 64 hexadecimal characters)"
        )
    request = Request(url, headers={"User-Agent": "CoGA-HPO-bootstrap/1.0"})
    try:
        with urlopen(request, timeout=60) as response:
            payload = _read_bounded(response, max_bytes)
    except Exception as exc:
        raise RuntimeError(
            f"Failed to download HPO ontology from {url} ({error_text(exc)})"
        ) from exc
    if not payload.lstrip().startswith(b"format-version:"):
        raise RuntimeError(f"The download from {url} is not an OBO ontology file")
    digest = hashlib.sha256(payload).hexdigest()
    if digest != pinned:
        raise HpoOntologyChecksumMismatch(
            f"Refused the HPO ontology downloaded from {url}: its SHA-256 is {digest}, not the "
            f"pinned {pinned}. Nothing was written."
        )
    logger.info(
        "Downloaded the HPO ontology from %s (%d bytes, sha256 %s, the pinned digest)",
        url,
        len(payload),
        digest,
    )

    errors: list[str] = []
    for target in candidate_paths:
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            partial = target.with_name(target.name + ".partial")
            partial.write_bytes(payload)
            os.replace(partial, target)
            return target
        except OSError as exc:
            errors.append(f"{target}: {describe_error(exc)}")
    detail = "; ".join(errors) if errors else "no candidate download target"
    raise RuntimeError(f"Failed to store the HPO ontology downloaded from {url}: {detail}")


async def _hpo_term_count(session: AsyncSession) -> int:
    result = await session.execute(text("SELECT COUNT(*)::int FROM hpo_term"))
    return int(result.scalar_one() or 0)


async def ensure_hpo_ontology_on_startup(
    session: AsyncSession,
    *,
    ontology_path: str | Path | None = None,
    download_latest: bool = True,
    enabled: bool = True,
) -> dict[str, Any] | None:
    """Import the HPO ontology when no terms are loaded yet: HPO's newest release, with the
    vendored release as the backup.

    With ``download_latest`` (``HPO_DOWNLOAD_LATEST_ON_STARTUP``, the default) the start reads
    which release HPO published last and downloads it from the release's own PURL, which never
    floats (``hpo_release_download``, as the admin sync does). The file is imported only if it
    states that release. The terms keep the release and the SHA-256 of the bytes imported,
    and every sign-out freezes both. Neither the release nor the URL is a setting.

    When HPO cannot be reached, or what it serves is refused, or ``download_latest`` is off, the
    start imports the backup instead: the ontology file it finds (the vendored ``hp.obo``), only
    if its SHA-256 is the vendored file's. With no file in place, and
    ``download_latest``, it downloads the vendored release from its PURL, held to the same
    SHA-256. Another file, or one that cannot be read, is refused with one logged error,
    and nothing is imported. The start goes on: the terminology stays empty, which the admin HPO
    page shows, until a later start or an administrator loads a release.
    """
    if not enabled:
        return None
    if await _hpo_term_count(session) > 0:
        return None

    if download_latest:
        try:
            source, latest = await _download_latest_hpo_release()
        except (hpo_release_download.HpoReleaseUnavailable, ValueError) as exc:
            # The expected failures, in messages written here: what failed, and the URL. Any
            # other error is named by its kind.
            logger.warning(
                "HPO's newest release was not downloaded (%s). Importing the vendored release %s, "
                "the backup.",
                error_text(exc),
                HPO_PINNED_RELEASE,
            )
        except Exception:
            # A defect: logged with its traceback, and the start still gets the backup.
            logger.exception(
                "HPO's newest release was not downloaded. Importing the vendored release %s, the backup.",
                HPO_PINNED_RELEASE,
            )
        else:
            return await _import_startup_ontology(
                session,
                source=source,
                path=None,
                ontology_text=latest.text,
                source_format="obo",
                release_version=latest.release_version,
                release_date=latest.release_date,
                release_sha256=latest.sha256,
            )
    return await _import_backup_hpo_ontology(session, ontology_path=ontology_path, download=download_latest)


async def _download_latest_hpo_release() -> tuple[str, HpoFileRelease]:
    """HPO's newest release: the release's PURL, and the ontology file HPO serves there, checked
    to state that release, with the SHA-256 of its bytes. HpoReleaseUnavailable when
    HPO cannot be reached or serves no OBO file; ValueError when HPO has no such file, or it
    states another release, or none."""
    latest = await hpo_release_download.fetch_latest_hpo_release()
    payload = await hpo_release_download.download_hpo_release(latest.release_date)
    checked = await asyncio.to_thread(
        checked_hpo_file_release,
        payload,
        source_format="obo",
        expected_version=latest.release_version,
        expected_date=latest.release_date,
    )
    return latest.download_url, checked


async def _import_backup_hpo_ontology(
    session: AsyncSession,
    *,
    ontology_path: str | Path | None,
    download: bool,
) -> dict[str, Any] | None:
    """Import the vendored release, the backup: the ontology file in place, or, with none and
    ``download``, the vendored release from its PURL; either only if it is the vendored file byte
    for byte."""
    candidate_paths = hpo_ontology_candidate_paths(ontology_path)
    resolved_path = resolve_hpo_ontology_path(ontology_path)
    if resolved_path is None and download:
        try:
            resolved_path = await asyncio.to_thread(
                _download_hpo_ontology_file,
                HPO_PINNED_ONTOLOGY_URL,
                candidate_paths,
                expected_sha256=HPO_PINNED_ONTOLOGY_SHA256,
            )
            logger.info("Downloaded HPO ontology to %s", resolved_path)
        except Exception as exc:
            if isinstance(exc, HpoOntologyChecksumMismatch):
                # Not the vendored file: an expected refusal, logged without a traceback.
                logger.error("%s The HPO ontology was not imported.", error_text(exc))
            else:
                logger.exception("Failed to download HPO ontology from %s", HPO_PINNED_ONTOLOGY_URL)
            try:
                await session.rollback()
            except Exception:  # pragma: no cover
                logger.exception("Failed to roll back after failed HPO ontology download")
            return None
    if resolved_path is None:
        logger.warning(
            "HPO bootstrap skipped because no ontology file was found. Checked: %s",
            ", ".join(str(path) for path in candidate_paths),
        )
        return None

    # Reading, checking and parsing the ontology file is CPU and disk work: keep it off the
    # event loop. The file is imported only if it is the vendored release, whether it was
    # found in place or just downloaded.
    try:
        payload = await asyncio.to_thread(read_pinned_hpo_ontology, resolved_path)
    except HpoOntologyChecksumMismatch as exc:
        # An expected refusal, logged once without a traceback: its message is the fix.
        logger.error("%s", error_text(exc))
        return None
    except OSError as exc:
        logger.error(
            "Refused the HPO ontology file %s: it cannot be read (%s), so it cannot be checked "
            "against the vendored release %s (SHA-256 %s). Nothing was imported. %s",
            scrub_log(resolved_path),
            type(exc).__name__,
            HPO_PINNED_RELEASE,
            HPO_PINNED_ONTOLOGY_SHA256,
            _HPO_PINNED_FILE_REMEDY,
        )
        return None
    ontology_text = payload.decode("utf-8")
    source_format = _hpo_source_format(resolved_path)
    metadata = parse_hpo_ontology_release_metadata_text(ontology_text, source_format=source_format)
    return await _import_startup_ontology(
        session,
        source=str(resolved_path),
        path=resolved_path,
        ontology_text=ontology_text,
        source_format=source_format,
        release_version=metadata.release_version,
        release_date=metadata.release_date,
        # read_pinned_hpo_ontology returned these bytes only because this is their SHA-256.
        release_sha256=HPO_PINNED_ONTOLOGY_SHA256,
    )


async def _import_startup_ontology(
    session: AsyncSession,
    *,
    source: str,
    path: Path | None,
    ontology_text: str,
    source_format: str,
    release_version: str | None,
    release_date: date | None,
    release_sha256: str,
) -> dict[str, Any] | None:
    """Import the checked ontology text the start chose; None, rolled back and logged, when the
    import fails."""
    try:
        imported = await import_hpo_ontology(
            session,
            path=path,
            ontology_text=ontology_text,
            source_format=source_format,
            release_version=release_version,
            release_date=release_date,
            release_sha256=release_sha256,
        )
    except Exception:
        logger.exception("Failed to bootstrap HPO ontology from %s", scrub_log(source))
        try:
            await session.rollback()
        except Exception:  # pragma: no cover
            logger.exception("Failed to roll back failed HPO bootstrap")
        return None
    logger.info(
        "Bootstrapped HPO ontology from %s (%s terms, release=%s, release_date=%s, sha256=%s)",
        scrub_log(source),
        imported["terms"],
        release_version or "unknown",
        release_date.isoformat() if release_date else "unknown",
        release_sha256,
    )
    return {
        **imported,
        "source": source,
        "release_version": release_version,
        "release_date": release_date,
        "release_sha256": release_sha256,
    }


def _payload_has_field(payload: Any, field_name: str) -> bool:
    fields_set = getattr(payload, "model_fields_set", None)
    if isinstance(fields_set, set):
        return field_name in fields_set
    return hasattr(payload, field_name)


def _payload_value(payload: Any, field_name: str, default: Any = None) -> Any:
    if not _payload_has_field(payload, field_name):
        return default
    return getattr(payload, field_name, default)


async def _existing_hpo_terms(session: AsyncSession, hpo_ids: Iterable[str]) -> set[str]:
    ids = sorted({hpo_id for hpo_id in hpo_ids if hpo_id})
    if not ids:
        return set()
    result = await session.execute(
        text(
            """
            SELECT hpo_id
            FROM hpo_term
            WHERE hpo_id IN :hpo_ids
            """
        ).bindparams(bindparam("hpo_ids", expanding=True)),
        {"hpo_ids": ids},
    )
    return {str(row[0]) for row in result.all()}


async def _sample_uuid_for(
    session: AsyncSession,
    *,
    family_uuid: str,
    sample_id: str,
) -> str:
    result = await session.execute(
        text(
            """
            SELECT id::text
            FROM samples
            WHERE family_id = CAST(:family_uuid AS uuid)
              AND sample_id = :sample_id
            """
        ),
        {"family_uuid": family_uuid, "sample_id": sample_id},
    )
    sample_uuid = result.scalar_one_or_none()
    if sample_uuid is None:
        raise HTTPException(status_code=404, detail="Family member was not found")
    return str(sample_uuid)


_ANNOTATION_NOT_FOUND = "HPO annotation was not found"


async def _annotation_by_id(
    session: AsyncSession,
    *,
    family_uuid: str,
    annotation_id: str,
) -> dict[str, Any] | None:
    annotation_uuid = canonical_uuid(annotation_id)
    if annotation_uuid is None:
        return None
    result = await session.execute(
        text(
            """
            SELECT
                ih.id::text AS id,
                s.sample_id AS sample_id,
                ih.hpo_id AS hpo_id,
                COALESCE(t.label, ih.hpo_id) AS label,
                t.definition AS definition,
                ih.status AS status,
                ih.onset AS onset,
                ih.evidence AS evidence,
                ih.source AS source,
                ih.note AS note,
                ih.created_at AS created_at,
                ih.updated_at AS updated_at
            FROM individual_hpo ih
            JOIN samples s ON s.id = ih.sample_id
            LEFT JOIN hpo_term t ON t.hpo_id = ih.hpo_id
            WHERE ih.family_id = CAST(:family_uuid AS uuid)
              AND ih.id = CAST(:annotation_id AS uuid)
            """
        ),
        {"family_uuid": family_uuid, "annotation_id": annotation_uuid},
    )
    row = result.mappings().first()
    return dict(row) if row is not None else None


async def create_individual_hpo_annotation(
    session: AsyncSession,
    *,
    family_uuid: str,
    family_identifier: str,
    sample_id: str,
    payload: Any,
    user: CurrentUser,
) -> dict[str, Any]:
    """Add a phenotype to a family member, or update the one of that term and status they
    have, and record the change on the family's clinical audit trail."""
    await _lock_family_phenotypes(session, family_uuid)
    sample_uuid = await _sample_uuid_for(session, family_uuid=family_uuid, sample_id=sample_id)
    hpo_id = normalize_hpo_id(str(getattr(payload, "hpo_id", None) or ""))
    if not hpo_id:
        raise HTTPException(status_code=400, detail="Invalid HPO identifier")
    if hpo_id not in await _existing_hpo_terms(session, [hpo_id]):
        raise HTTPException(status_code=404, detail="HPO term was not found")
    status = normalize_annotation_status(getattr(payload, "status", None)) or "present"
    # The member's annotation of this term and status, which the insert below updates.
    held = await session.execute(
        text(
            """
            SELECT id::text
            FROM individual_hpo
            WHERE family_id = CAST(:family_uuid AS uuid)
              AND sample_id = CAST(:sample_uuid AS uuid)
              AND hpo_id = :hpo_id
              AND status = :status
            """
        ),
        {"family_uuid": family_uuid, "sample_uuid": sample_uuid, "hpo_id": hpo_id, "status": status},
    )
    held_id = held.scalar_one_or_none()
    before = (
        await _annotation_by_id(session, family_uuid=family_uuid, annotation_id=str(held_id))
        if held_id is not None
        else None
    )
    result = await session.execute(
        text(
            """
            INSERT INTO individual_hpo (
                family_id, sample_id, hpo_id, status, onset, evidence, source, note, updated_at
            )
            VALUES (
                CAST(:family_uuid AS uuid), CAST(:sample_uuid AS uuid), :hpo_id, :status,
                :onset, :evidence, :source, :note, timezone('utc', now())
            )
            ON CONFLICT (family_id, sample_id, hpo_id, status) DO UPDATE SET
                onset = EXCLUDED.onset,
                evidence = EXCLUDED.evidence,
                source = EXCLUDED.source,
                note = EXCLUDED.note,
                updated_at = timezone('utc', now())
            RETURNING id::text
            """
        ),
        {
            "family_uuid": family_uuid,
            "sample_uuid": sample_uuid,
            "hpo_id": hpo_id,
            "status": status,
            "onset": getattr(payload, "onset", None),
            "evidence": getattr(payload, "evidence", None),
            "source": getattr(payload, "source", None) or "manual",
            "note": getattr(payload, "note", None),
        },
    )
    annotation_id = str(result.scalar_one())
    annotation = await _annotation_by_id(session, family_uuid=family_uuid, annotation_id=annotation_id)
    assert annotation is not None
    await _record_phenotype_change(
        session,
        family_uuid=family_uuid,
        family_identifier=family_identifier,
        annotation_id=annotation_id,
        before=before,
        after=annotation,
        user=user,
    )
    await session.commit()
    return annotation


async def update_individual_hpo_annotation(
    session: AsyncSession,
    *,
    family_uuid: str,
    family_identifier: str,
    annotation_id: str,
    payload: Any,
    user: CurrentUser,
) -> dict[str, Any]:
    """Change a family member's phenotype and record the change on the family's clinical
    audit trail."""
    await _lock_family_phenotypes(session, family_uuid)
    existing = await _annotation_by_id(session, family_uuid=family_uuid, annotation_id=annotation_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=_ANNOTATION_NOT_FOUND)
    annotation_id = str(existing["id"])
    status_value = _payload_value(payload, "status")
    status = normalize_annotation_status(status_value) if status_value is not None else existing["status"]
    if not status:
        raise HTTPException(status_code=400, detail="Annotation status must be present, absent, or unknown")
    hpo_id_value = _payload_value(payload, "hpo_id")
    hpo_id = normalize_hpo_id(str(hpo_id_value)) if hpo_id_value is not None else existing["hpo_id"]
    if not hpo_id:
        raise HTTPException(status_code=400, detail="Invalid HPO identifier")
    if hpo_id != existing["hpo_id"] and hpo_id not in await _existing_hpo_terms(session, [hpo_id]):
        raise HTTPException(status_code=404, detail="HPO term was not found")

    try:
        await session.execute(
            text(
                """
                UPDATE individual_hpo
                SET hpo_id = :hpo_id,
                    status = :status,
                    onset = :onset,
                    evidence = :evidence,
                    source = :source,
                    note = :note,
                    updated_at = timezone('utc', now())
                WHERE family_id = CAST(:family_uuid AS uuid)
                  AND id = CAST(:annotation_id AS uuid)
                """
            ),
            {
                "family_uuid": family_uuid,
                "annotation_id": annotation_id,
                "hpo_id": hpo_id,
                "status": status,
                "onset": _payload_value(payload, "onset", existing["onset"]),
                "evidence": _payload_value(payload, "evidence", existing["evidence"]),
                "source": _payload_value(payload, "source", existing["source"]) or "manual",
                "note": _payload_value(payload, "note", existing["note"]),
            },
        )
    except DBAPIError as exc:
        await session.rollback()
        orig = getattr(exc, "orig", None)
        text_repr = " ".join(
            str(p)
            for p in (type(exc).__name__, exc, type(orig).__name__ if orig is not None else "", orig or "")
        ).lower()
        if "uniqueviolation" in text_repr or "duplicate key" in text_repr:
            raise HTTPException(
                status_code=409,
                detail="An annotation with this HPO term and status already exists for this sample",
            ) from exc
        raise
    updated = await _annotation_by_id(session, family_uuid=family_uuid, annotation_id=annotation_id)
    assert updated is not None
    await _record_phenotype_change(
        session,
        family_uuid=family_uuid,
        family_identifier=family_identifier,
        annotation_id=annotation_id,
        before=existing,
        after=updated,
        user=user,
    )
    await session.commit()
    return updated


async def delete_individual_hpo_annotation(
    session: AsyncSession,
    *,
    family_uuid: str,
    family_identifier: str,
    annotation_id: str,
    user: CurrentUser,
) -> None:
    """Remove a family member's phenotype and record the removal on the family's clinical
    audit trail."""
    annotation_uuid = require_uuid(annotation_id, _ANNOTATION_NOT_FOUND, status_code=404)
    await _lock_family_phenotypes(session, family_uuid)
    existing = await _annotation_by_id(session, family_uuid=family_uuid, annotation_id=annotation_uuid)
    if existing is None:
        raise HTTPException(status_code=404, detail=_ANNOTATION_NOT_FOUND)
    result = await session.execute(
        text(
            """
            DELETE FROM individual_hpo
            WHERE family_id = CAST(:family_uuid AS uuid)
              AND id = CAST(:annotation_id AS uuid)
            """
        ),
        {"family_uuid": family_uuid, "annotation_id": annotation_uuid},
    )
    if rows_matched(result) == 0:
        raise HTTPException(status_code=404, detail=_ANNOTATION_NOT_FOUND)
    await _record_phenotype_change(
        session,
        family_uuid=family_uuid,
        family_identifier=family_identifier,
        annotation_id=annotation_uuid,
        before=existing,
        after=None,
        user=user,
    )
    await session.commit()


async def import_family_hpo_annotations(
    session: AsyncSession,
    *,
    family_uuid: str,
    family_id: str,
    sample_uuids_by_id: Mapping[str, str],
    rows: Iterable[HpoAnnotationImportRow],
    origin: PhenotypeImport,
) -> dict[str, Any]:
    """Write a package's phenotype rows to the family (each one added, or the member's
    annotation of its term and status updated), and record what that changed on the family's
    clinical audit trail as made by ``origin``, in the same transaction, under the family's
    phenotype lock. A row naming another family, an unknown member or a term the HPO release
    does not hold is skipped with an issue."""
    row_list = list(rows)
    issue_list: list[HpoAnnotationImportIssue] = []
    existing_terms = await _existing_hpo_terms(session, [row.hpo_id for row in row_list])
    imported = 0
    skipped = 0
    imported_by_sample: dict[str, int] = {}
    # Accumulate validated rows and upsert them in a single batched statement
    # instead of one round-trip per row. Keyed by the ON CONFLICT target so a
    # duplicate within one import collapses to the last value (matching the
    # per-row upsert order) and the batch never touches the same row twice.
    insert_rows: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in row_list:
        if row.family_id and row.family_id != family_id:
            skipped += 1
            issue_list.append(
                HpoAnnotationImportIssue(
                    line_no=row.line_no,
                    code="phenotype_family_mismatch",
                    message=f"Phenotype row family_id '{row.family_id}' does not match family '{family_id}'",
                    sample_id=row.individual_id,
                    hpo_id=row.hpo_id,
                )
            )
            continue
        sample_uuid = sample_uuids_by_id.get(row.individual_id)
        if sample_uuid is None:
            skipped += 1
            issue_list.append(
                HpoAnnotationImportIssue(
                    line_no=row.line_no,
                    code="phenotype_sample_unknown",
                    message=f"Phenotype row references unknown individual '{row.individual_id}'",
                    sample_id=row.individual_id,
                    hpo_id=row.hpo_id,
                )
            )
            continue
        if row.hpo_id not in existing_terms:
            skipped += 1
            issue_list.append(
                HpoAnnotationImportIssue(
                    line_no=row.line_no,
                    code="phenotype_hpo_unknown",
                    message=f"HPO term '{row.hpo_id}' is not loaded in the HPO ontology table",
                    sample_id=row.individual_id,
                    hpo_id=row.hpo_id,
                )
            )
            continue
        insert_rows[(sample_uuid, row.hpo_id, row.status)] = {
            "family_uuid": family_uuid,
            "sample_uuid": sample_uuid,
            "hpo_id": row.hpo_id,
            "status": row.status,
            "onset": row.onset,
            "evidence": row.evidence,
            "source": row.source or "family_package",
            "note": row.note,
        }
        imported += 1
        imported_by_sample[row.individual_id] = imported_by_sample.get(row.individual_id, 0) + 1
    if insert_rows:
        # What the rows replace, read under the lock each edit of the family's phenotypes
        # takes, so the audit events say what this import changed and nothing else.
        phenotypes_before = await lock_family_phenotype_states(session, family_uuid)
        await session.execute(
            text(
                """
                INSERT INTO individual_hpo (
                    family_id, sample_id, hpo_id, status, onset, evidence, source, note, updated_at
                )
                VALUES (
                    CAST(:family_uuid AS uuid), CAST(:sample_uuid AS uuid), :hpo_id, :status,
                    :onset, :evidence, :source, :note, timezone('utc', now())
                )
                ON CONFLICT (family_id, sample_id, hpo_id, status) DO UPDATE SET
                    onset = EXCLUDED.onset,
                    evidence = EXCLUDED.evidence,
                    source = EXCLUDED.source,
                    note = EXCLUDED.note,
                    updated_at = timezone('utc', now())
                """
            ),
            list(insert_rows.values()),
        )
        await record_imported_phenotype_changes(
            session,
            family_uuid=family_uuid,
            family_identifier=family_id,
            before=phenotypes_before,
            after=await family_phenotype_states(session, family_uuid),
            origin=origin,
            change=PHENOTYPES_IMPORTED,
        )
    await session.commit()
    return {
        "imported": imported,
        "skipped": skipped,
        "samples": imported_by_sample,
        "errors": [_issue_dict(issue) for issue in issue_list],
    }
