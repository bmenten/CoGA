"""The deliveries as the import watcher stores them (``import_watcher``): a new delivery, a delivery
checked again, the deliveries a new one supersedes, and the ones whose folder is missing."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..core.coga_logging import describe_error
from .coga_package_reader import PackageRead
from .family_package_common import manifest_text_sha256
from .import_watcher_common import (
    _CHECKED_AGAIN_STATES,
    _REOPENED_STATES,
    OPEN_STATES,
    DeliveryAssessment,
    _issue,
    _issues_json,
    _record,
    _text,
)
from .package_file_reads import forget_folder_reads
from .stored_values import dict_or_empty, list_or_empty

logger = logging.getLogger(__name__)


GONE_AFTER_ROUNDS = 2


async def _supersede_for_run(
    session_factory: async_sessionmaker[AsyncSession], folder: Path, read: PackageRead
) -> int:
    """Supersede the open deliveries of ``folder``, whose package file says a run is under way in
    it or failed (``read.status``): the pipeline is writing the folder again, so nothing checked
    before is what it will deliver. Each is recorded on the chain with the run. Returns how many."""
    run_id = _text(dict_or_empty((read.payload or {}).get("pipeline")).get("run_id"))
    async with session_factory() as session:
        rows = (
            await session.execute(
                text(
                    """
                    UPDATE import_deliveries
                    SET state = 'superseded', state_changed_at = now()
                    WHERE folder_path = :folder AND state = ANY(CAST(:open AS text[]))
                    RETURNING id::text, package_fingerprint
                    """
                ),
                {"folder": str(folder), "open": list(OPEN_STATES)},
            )
        ).all()
        for delivery_id, old_fingerprint in rows:
            await _record(
                session,
                action="import_delivery_superseded",
                delivery_id=str(delivery_id),
                after={
                    "folder": folder.name,
                    "package_fingerprint": old_fingerprint,
                    "package_status": read.status,
                    "run_id": run_id,
                    "package_sha256": read.sha256,
                },
                summary=f"Delivery {folder.name}: superseded, a pipeline run in its folder is {read.status}",
            )
        await session.commit()
    return len(rows)


async def _store_new_delivery(
    session_factory: async_sessionmaker[AsyncSession],
    root: Path,
    folder: Path,
    fingerprint: str,
    assessment: DeliveryAssessment,
) -> str | None:
    """``_store_delivery``; when that fails, the delivery without what its check found, so it is
    not checked again each round."""
    try:
        return await _store_delivery(session_factory, root, folder, fingerprint, assessment)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - kept without what it could not store, never retried each round
        logger.warning("Import watcher could not store a delivery: %s", describe_error(exc))
    unstored = DeliveryAssessment(
        state="needs_attention",
        issues=[_issue("watch_store_failed", "CoGA could not keep what the delivery's check found; it checks again when the folder changes.")],
        file_listing=assessment.file_listing,
    )
    try:
        return await _store_delivery(session_factory, root, folder, fingerprint, unstored)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - one folder's failure never stops the round
        logger.warning("Import watcher could not store a delivery: %s", describe_error(exc))
        return None


async def _store_delivery(
    session_factory: async_sessionmaker[AsyncSession],
    root: Path,
    folder: Path,
    fingerprint: str,
    assessment: DeliveryAssessment,
) -> str | None:
    """Store a new delivery as checked, record it on the chain, and supersede the open ones of
    the folder before it, in one transaction. Returns its state, or None when it was stored
    already."""
    async with session_factory() as session:
        inserted = (
            await session.execute(
                text(
                    """
                    INSERT INTO import_deliveries (
                        watch_root, folder_path, folder_name, package_fingerprint, marker_sha256,
                        marker, run_id, family_id, project_id, state, issues, warnings, validation,
                        manifest_text, manifest_sha256, package, package_check, file_listing
                    )
                    VALUES (
                        :root, :folder, :name, :fingerprint, :marker_sha256, CAST(:marker AS jsonb),
                        :run_id, :family_id, CAST(:project_id AS uuid), :state, CAST(:issues AS jsonb),
                        CAST(:warnings AS jsonb), CAST(:validation AS jsonb), :manifest_text, :manifest_sha256,
                        CAST(:package AS jsonb), CAST(:package_check AS jsonb), CAST(:file_listing AS jsonb)
                    )
                    ON CONFLICT (folder_path, package_fingerprint) WHERE origin = 'watched' DO NOTHING
                    RETURNING id::text
                    """
                ),
                {
                    "root": str(root),
                    "folder": str(folder),
                    "name": folder.name,
                    "fingerprint": fingerprint,
                    "marker_sha256": assessment.marker_sha256,
                    "marker": json.dumps(assessment.marker) if assessment.marker is not None else None,
                    "run_id": assessment.run_id,
                    "family_id": assessment.family_id,
                    "project_id": assessment.project_id,
                    "state": assessment.state,
                    "issues": _issues_json(assessment.issues),
                    "warnings": _issues_json(assessment.warnings),
                    "validation": json.dumps(assessment.validation) if assessment.validation is not None else None,
                    "manifest_text": assessment.manifest_text,
                    "manifest_sha256": (
                        manifest_text_sha256(assessment.manifest_text) if assessment.manifest_text is not None else None
                    ),
                    "package": json.dumps(assessment.package) if assessment.package is not None else None,
                    "package_check": json.dumps(assessment.package_check) if assessment.package_check is not None else None,
                    "file_listing": json.dumps(assessment.file_listing) if assessment.file_listing is not None else None,
                },
            )
        ).first()
        if inserted is None:
            return None
        delivery_id = str(inserted[0])
        summary = {
            "folder": folder.name,
            "watch_root": str(root),
            "package_fingerprint": fingerprint,
            "marker_sha256": assessment.marker_sha256,
            "run_id": assessment.run_id,
            "family_id": assessment.family_id,
        }
        await _record(
            session,
            action=f"import_delivery_{assessment.state}",
            delivery_id=delivery_id,
            after={**summary, "state": assessment.state, "issues": [issue.code for issue in assessment.issues]},
            summary=f"Delivery {folder.name}: {assessment.state.replace('_', ' ')}",
        )
        await _supersede_others(session, folder, delivery_id)
        await session.commit()
    return assessment.state


async def _supersede_others(session: AsyncSession, folder: Path, delivery_id: str) -> None:
    """Supersede the open deliveries of ``folder`` but ``delivery_id``, the one of the folder as it
    is now, each recorded on the chain."""
    superseded = await session.execute(
        text(
            """
            UPDATE import_deliveries
            SET state = 'superseded', state_changed_at = now()
            WHERE folder_path = :folder AND id <> CAST(:id AS uuid) AND state = ANY(CAST(:open AS text[]))
            RETURNING id::text, package_fingerprint
            """
        ),
        {"folder": str(folder), "id": delivery_id, "open": list(OPEN_STATES)},
    )
    for old_id, old_fingerprint in superseded.all():
        await _record(
            session,
            action="import_delivery_superseded",
            delivery_id=str(old_id),
            after={"folder": folder.name, "package_fingerprint": old_fingerprint, "superseded_by": delivery_id},
            summary=f"Delivery {folder.name}: superseded, the folder changed",
        )


@dataclass(frozen=True, slots=True)
class CheckAgain:
    """Why a delivery is checked again, in place: the states it is checked again in (one in another
    state, decided meanwhile, is left as it is), the event that records it, what its summary says,
    and what else the event keeps."""

    states: tuple[str, ...]
    action: str
    reason: str
    after: Mapping[str, Any] = field(default_factory=dict)
    # The delivery is the folder as it is now: the open ones of the folder are superseded with it.
    supersede_others: bool = False


# An open delivery seen again, when what CoGA holds has changed since its check.
COGA_CHANGED = CheckAgain(
    states=_CHECKED_AGAIN_STATES, action="import_delivery_checked_again", reason="checked again, what CoGA holds changed"
)


# A delivery a round set aside whose folder is as it was checked again.
FOLDER_AS_BEFORE = CheckAgain(
    states=_REOPENED_STATES,
    action="import_delivery_reopened",
    reason="its folder is as it was checked again, reopened",
    supersede_others=True,
)


async def _store_check_again(
    session_factory: async_sessionmaker[AsyncSession],
    folder: Path,
    delivery_id: str,
    fingerprint: str,
    assessment: DeliveryAssessment,
    why: CheckAgain = COGA_CHANGED,
    *,
    revision: int,
) -> str | None:
    """``_update_checked_again``; when that fails, the delivery without what its check found, so it
    is not checked again each round."""
    try:
        return await _update_checked_again(
            session_factory, folder, delivery_id, fingerprint, assessment, why, revision=revision
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - kept without what it could not store, never retried each round
        logger.warning("Import watcher could not store a delivery: %s", describe_error(exc))
    unstored = DeliveryAssessment(
        state="needs_attention",
        issues=[_issue("watch_store_failed", "CoGA could not keep what the delivery's check found; it checks again when the folder changes.")],
    )
    try:
        return await _update_checked_again(
            session_factory, folder, delivery_id, fingerprint, unstored, why, revision=revision
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - one folder's failure never stops the round
        logger.warning("Import watcher could not store a delivery: %s", describe_error(exc))
        return None


async def _update_checked_again(
    session_factory: async_sessionmaker[AsyncSession],
    folder: Path,
    delivery_id: str,
    fingerprint: str,
    assessment: DeliveryAssessment,
    why: CheckAgain = COGA_CHANGED,
    *,
    revision: int,
) -> str | None:
    """Store what checking the delivery ``delivery_id`` again found, in its row, and record it on
    the chain with what it replaced (``why``: its event), in one transaction. The row is locked
    first: a delivery no longer in one of ``why.states`` (approved, refused meanwhile), or
    corrected since the check read its package at ``revision`` (the correction checked it, with the
    package the import will read, and its manifest must stay), is left as it is. What the package
    file said is kept when the check could not read it (the folder is the same). Returns its state,
    or None when it was left."""
    async with session_factory() as session:
        before = (
            await session.execute(
                text(
                    """
                    SELECT state, issues, marker_sha256, run_id, family_id
                    FROM import_deliveries
                    WHERE id = CAST(:id AS uuid) AND package_fingerprint = :fingerprint
                    FOR UPDATE
                    """
                ),
                {"id": delivery_id, "fingerprint": fingerprint},
            )
        ).mappings().first()
        if before is None or before["state"] not in why.states:
            return None
        latest = (
            await session.execute(
                text(
                    "SELECT COALESCE(max(revision), 0) FROM import_delivery_revisions "
                    "WHERE delivery_id = CAST(:id AS uuid)"
                ),
                {"id": delivery_id},
            )
        ).scalar_one()
        if int(latest) != revision:
            return None
        await session.execute(
            text(
                """
                UPDATE import_deliveries
                SET marker_sha256 = COALESCE(:marker_sha256, marker_sha256),
                    marker = COALESCE(CAST(:marker AS jsonb), marker),
                    run_id = COALESCE(:run_id, run_id),
                    family_id = COALESCE(:family_id, family_id),
                    project_id = CAST(:project_id AS uuid),
                    state = :state,
                    issues = CAST(:issues AS jsonb),
                    warnings = CAST(:warnings AS jsonb),
                    validation = CAST(:validation AS jsonb),
                    manifest_text = :manifest_text,
                    manifest_sha256 = :manifest_sha256,
                    package = COALESCE(CAST(:package AS jsonb), package),
                    package_check = COALESCE(CAST(:package_check AS jsonb), package_check),
                    missing_rounds = 0,
                    state_changed_at = CASE WHEN state = :state THEN state_changed_at ELSE now() END
                WHERE id = CAST(:id AS uuid)
                """
            ),
            {
                "id": delivery_id,
                "marker_sha256": assessment.marker_sha256,
                "marker": json.dumps(assessment.marker) if assessment.marker is not None else None,
                "run_id": assessment.run_id,
                "family_id": assessment.family_id,
                "project_id": assessment.project_id,
                "state": assessment.state,
                "issues": _issues_json(assessment.issues),
                "warnings": _issues_json(assessment.warnings),
                "validation": json.dumps(assessment.validation) if assessment.validation is not None else None,
                "manifest_text": assessment.manifest_text,
                "manifest_sha256": (
                    manifest_text_sha256(assessment.manifest_text) if assessment.manifest_text is not None else None
                ),
                "package": json.dumps(assessment.package) if assessment.package is not None else None,
                "package_check": json.dumps(assessment.package_check) if assessment.package_check is not None else None,
            },
        )
        previous = [str(item.get("code")) for item in list_or_empty(before["issues"]) if isinstance(item, dict)]
        await _record(
            session,
            action=why.action,
            delivery_id=delivery_id,
            after={
                "folder": folder.name,
                "package_fingerprint": fingerprint,
                "marker_sha256": assessment.marker_sha256 or before["marker_sha256"],
                "run_id": assessment.run_id or before["run_id"],
                "family_id": assessment.family_id or before["family_id"],
                "state": assessment.state,
                "issues": [issue.code for issue in assessment.issues],
                "previous_state": before["state"],
                "previous_issues": previous,
                **why.after,
            },
            summary=f"Delivery {folder.name}: {why.reason}; {assessment.state.replace('_', ' ')}",
        )
        if why.supersede_others:
            await _supersede_others(session, folder, delivery_id)
        await session.commit()
    return assessment.state


async def mark_missing(
    session_factory: async_sessionmaker[AsyncSession],
    root: Path,
    seen: set[str],
    unreadable: Collection[Path] = (),
) -> int:
    """Count a round against each open delivery of the watched folder ``root`` whose folder, or
    package file, was not seen, but those in a project folder that could not be listed
    (``unreadable``); one missing for ``GONE_AFTER_ROUNDS`` rounds is gone, and the reads remembered
    of its folder's files forgotten (``forget_folder_reads``). Returns how many went."""
    async with session_factory() as session:
        rows = (
            await session.execute(
                text(
                    """
                    UPDATE import_deliveries
                    SET missing_rounds = missing_rounds + 1
                    WHERE watch_root = :root AND origin = 'watched' AND state = ANY(CAST(:open AS text[]))
                      AND NOT (folder_path = ANY(CAST(:seen AS text[])))
                      AND NOT EXISTS (
                          SELECT 1 FROM unnest(CAST(:unreadable AS text[])) AS u(prefix)
                          WHERE starts_with(folder_path, u.prefix || '/')
                      )
                    RETURNING id::text, folder_path, folder_name, package_fingerprint, missing_rounds
                    """
                ),
                {
                    "root": str(root),
                    "open": list(OPEN_STATES),
                    "seen": sorted(seen),
                    "unreadable": sorted(str(folder) for folder in unreadable),
                },
            )
        ).all()
        went: list[str] = []
        for delivery_id, folder_path, name, fingerprint, missing in rows:
            if missing < GONE_AFTER_ROUNDS:
                continue
            await session.execute(
                text("UPDATE import_deliveries SET state = 'gone', state_changed_at = now() WHERE id = CAST(:id AS uuid)"),
                {"id": delivery_id},
            )
            await _record(
                session,
                action="import_delivery_gone",
                delivery_id=str(delivery_id),
                after={"folder": name, "package_fingerprint": fingerprint},
                summary=f"Delivery {name}: gone, its folder or package file is no longer there",
            )
            went.append(str(folder_path))
        await forget_folder_reads(session, went)
        await session.commit()
    return len(went)
