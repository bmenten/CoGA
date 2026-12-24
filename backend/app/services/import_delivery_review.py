"""A person's decision on a delivery of a watched import folder: approve it, or refuse it.

The import watcher (``import_watcher``) checks each package a pipeline delivers and records it
as ``ready`` or ``needs_attention`` (``import_deliveries``); nothing is imported until a person
decides. A superuser approves a delivery from the Package Import page, as a dry run or for real,
or refuses it with a reason; overwriting an existing family stays an administrator's (the
route's check, as for every overwrite).

- **Approve.** A delivery that is ``ready``, or that needs attention only because its family
  exists (``existing_family``, with ``existing_samples``) and the approver chooses update or
  overwrite. One whose package's members differ from the family beyond the members it adds
  (``package_members_differ_from_family``) is approved only with overwrite, which makes the
  package's members the family's pedigree. An ``imported`` delivery is approved again only with
  overwrite, when its family's record names it as its last import, made with update, while the
  family's reference delivery is ``changed_after_import``: only an overwrite ends that change (a
  failed overwrite leaves it ``imported``). Its warnings must be acknowledged, as the approver saw
  them (their SHA-256 as the list gave it: one a check again changed since is refused). Its folder must be
  as it was checked (the same package fingerprint); one that changed is left to the watcher's next
  round, which makes it a new delivery. The approval names the revision of the package the approver saw
  (``import_delivery_revisions``: 0 when it was not corrected); one corrected since is refused.
  The import job is queued as the approver, into the project the package names, with the
  manifest the delivery keeps (made from the package as last corrected), and names the delivery
  (its id, run, package file's SHA-256 and fingerprint, the revision, the SHA-256 of the package
  it imports, and every correction: what it changed, why, by whom and when), which the family's
  package record keeps. A real approval makes the delivery ``queued``; a dry run leaves it as it
  is. The delivery is locked while it is decided, and the job, the delivery's change and its
  audit event are one transaction.
- **Refuse.** An open delivery (``incomplete``, ``ready``, ``needs_attention``), with a reason.
  Refusing the new delivery of a folder that changed after its import refuses that change: the
  imported delivery whose change is to the refused fingerprint is ``imported`` again, and the
  watcher never raises that folder state again (``package_changed_after_import.resolve_refused``).
  The delivery keeps who refused it, when and why (``refusal``), which the record of a sign-out
  over that folder state freezes (``package_changed_after_import.refused_delivery``).
  Approving it instead ends the change only with overwrite: an update skips the datasets the family
  holds, so the family's record keeps the delivery its data was imported from whole as the one the
  folder is compared with, and the change stays raised. A gone folder is confirmed as archived
  apart (``package_changed_after_import.archive_gone_delivery``).
- **The job's end.** A queued delivery whose import job has ended is ``imported`` or ``failed``
  (``sync_delivery_jobs``, at the start of each watch round).
- **A failed import, offered again** (the owner's decision of 2026-11-23). A delivery whose import
  failed (a full disk, a database that went away) waits for a person again: in the same round it
  is checked again as a whole, in place (``offer_failed_deliveries_again``), for what it failed
  may have left (a family kept with the datasets that imported, flagged import-incomplete, which
  an update completes), and is ``ready`` or ``needs_attention`` with the failed job still named.
  One whose folder changed since is ``superseded``: a watched folder's new delivery is the offer,
  a folder added by hand is added again. One whose folder cannot be read now is tried again in
  the next round; one whose folder is not there while the folder it lies under lists something is
  ``gone`` after ``GONE_AFTER_ROUNDS`` rounds, as an open delivery goes.

Each decision is an event on the clinical audit chain ``system:import-inbox``, by the person
who made it, and is in the request audit too.
"""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..core.sql import require_uuid
from ..schemas import FamilyPackageImportJobOut, ImportDeliveryOut
from .access_control import CurrentUser
from .clinical_audit_service import audit_actor, record_clinical_event
from .stored_values import list_or_empty
from .family_package_fingerprint import PackageFolderTooLarge, package_fingerprint
from .family_package_jobs import queue_family_import_job
from .package_file_reads import forget_folder_reads
from .coga_package import package_document_sha256
from .import_watcher_assess import _assess_again, latest_revision
from .import_watcher_common import IMPORT_INBOX_CHAIN, WATCHER_ACTOR
from .import_watcher_common import warnings_sha256 as warnings_digest
from .import_watcher_deliveries import UPDATE_IMPORT_UNDER_A_CHANGE, get_import_delivery
from .import_watcher_folders import _fingerprint, _names_in
from .import_watcher_store import GONE_AFTER_ROUNDS, CheckAgain, _store_check_again

DELIVERY_NOT_FOUND = "Delivery not found"
# The issues an approver resolves by choosing update or overwrite: the family exists.
_RESOLVED_BY_A_CHOICE = frozenset({"existing_family", "existing_samples"})
# The issue an approver resolves only by choosing overwrite: the package's members differ from
# the family's beyond the members it adds, and an overwrite makes them the family's pedigree.
_RESOLVED_BY_AN_OVERWRITE = frozenset({"package_members_differ_from_family"})
OPEN_STATES = ("incomplete", "ready", "needs_attention")

DELIVERY_CHANGED = (
    "The delivery's folder changed since it was checked: nothing was queued. The watcher checks "
    "it again in its next round, as a new delivery."
)
# The same for a folder added by hand, which no watcher looks at before its import.
DELIVERY_CHANGED_BY_HAND = (
    "The delivery's folder changed since it was added: nothing was queued. Refuse this delivery, "
    "and add the folder again by hand."
)


def delivery_changed(origin: Any) -> str:
    """Why a delivery whose folder changed since its check is not approved or corrected, by its
    origin: a watched folder's is checked again as a new delivery, one added by hand is not."""
    return DELIVERY_CHANGED_BY_HAND if origin == "manual" else DELIVERY_CHANGED
DELIVERY_REVISED_SINCE = (
    "The delivery's package was corrected since you looked at it: look at it again, and approve "
    "it as it is now."
)
WARNINGS_NOT_ACKNOWLEDGED = (
    "The delivery has warnings: check them, and confirm that you did (acknowledge_warnings), to "
    "approve it."
)
WARNINGS_NOT_NAMED = (
    "The delivery has warnings: name the ones you checked by their SHA-256, as the list gives it "
    "(warnings_sha256), to approve it."
)
WARNINGS_CHANGED = (
    "The delivery's warnings changed since you looked at them: look at it again, and check its "
    "warnings as they are now."
)
REAPPROVAL_NEEDS_AN_OVERWRITE = (
    "The delivery is imported: it is approved again only to overwrite its family's data, after an "
    "update import of it left the family's package folder warning of a change."
)
NOT_REAPPROVABLE = (
    "The delivery is imported. Only a delivery imported with update, whose family's package folder "
    "still warns of a change since its last import as a new family or with overwrite, can be "
    "approved again, with overwrite."
)
MEMBERS_DIFFER_NEED_AN_OVERWRITE = (
    "The package's members differ from the family in CoGA beyond the members it adds: an update "
    "changes none the family holds. Correct the package, or overwrite, which makes its members the "
    "family's pedigree."
)


def _issue_codes(value: Any) -> set[str]:
    return {str(item.get("code")) for item in list_or_empty(value) if isinstance(item, dict)}


async def _locked_delivery(session: AsyncSession, delivery_id: str) -> dict[str, Any]:
    delivery_uuid = require_uuid(delivery_id, DELIVERY_NOT_FOUND, status_code=404)
    row = (
        await session.execute(
            text(
                """
                SELECT id::text AS id, folder_path, folder_name, state, package_fingerprint,
                       marker_sha256, run_id, family_id, project_id::text AS project_id, issues,
                       warnings, manifest_text, package, origin
                FROM import_deliveries
                WHERE id = CAST(:id AS uuid)
                FOR UPDATE
                """
            ),
            {"id": delivery_uuid},
        )
    ).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail=DELIVERY_NOT_FOUND)
    return dict(row)


async def _folder_fingerprint(folder: str) -> str | None:
    try:
        return (await asyncio.to_thread(package_fingerprint, Path(folder), kept_manifest_sha256=None)).sha256
    except (OSError, PackageFolderTooLarge):
        return None


async def _record(
    session: AsyncSession, *, user: CurrentUser | None, action: str, delivery: dict[str, Any], summary: str, after: dict[str, Any]
) -> None:
    await record_clinical_event(
        session,
        family_uuid=None,
        family_identifier=IMPORT_INBOX_CHAIN,
        variant_id=None,
        actor=audit_actor(user) if user is not None else WATCHER_ACTOR,
        actor_id=getattr(user, "id", None),
        action=action,
        summary=summary,
        after={"folder": delivery["folder_name"], "package_fingerprint": delivery["package_fingerprint"], **after},
        metadata={"delivery_id": delivery["id"]},
    )


async def _corrections(session: AsyncSession, delivery_id: str) -> list[dict[str, Any]]:
    """The corrections of the delivery's package, as the family's record keeps them."""
    rows = (
        await session.execute(
            text(
                """
                SELECT revision, changes, reason, created_by_name, created_at
                FROM import_delivery_revisions
                WHERE delivery_id = CAST(:id AS uuid)
                ORDER BY revision
                """
            ),
            {"id": delivery_id},
        )
    ).mappings().all()
    return [
        {
            "revision": int(row["revision"]),
            "changes": list_or_empty(row["changes"]),
            "reason": row["reason"],
            "by": row["created_by_name"],
            "at": row["created_at"].isoformat(),
        }
        for row in rows
    ]


async def approve_delivery(
    session: AsyncSession,
    *,
    delivery_id: str,
    user: CurrentUser,
    revision: int,
    dry_run: bool,
    conflict_mode: str,
    acknowledge_warnings: bool,
    warnings_sha256: str | None = None,
) -> tuple[ImportDeliveryOut, FamilyPackageImportJobOut]:
    """Approve the delivery ``delivery_id`` (see the module's docstring) as its package is at
    ``revision``: queue its import job, or its dry run, as ``user``. Its warnings, when it has any,
    are acknowledged as the list gave them (``warnings_sha256``, ``import_watcher_common.warnings_sha256``):
    a check again since may have changed them. Refused: 404 for no such delivery; 409 for one in
    another state, one whose issues a choice does not resolve, one corrected since ``revision``,
    one whose warnings changed, or one whose folder changed; 400 for a choice that does not fit
    it, or warnings not acknowledged or not named."""
    delivery = await _locked_delivery(session, delivery_id)
    codes = _issue_codes(delivery["issues"])
    state = delivery["state"]
    # An imported delivery is approved again only to overwrite, after an update import of it left
    # its family's package folder warning of a change (the owner's decision of 2026-11-11).
    reapproval = state == "imported"
    if reapproval:
        if conflict_mode != "overwrite":
            raise HTTPException(status_code=400, detail=REAPPROVAL_NEEDS_AN_OVERWRITE)
        if not await _imported_with_update_under_a_change(session, delivery["id"]):
            raise HTTPException(status_code=409, detail=NOT_REAPPROVABLE)
    elif state not in ("ready", "needs_attention"):
        raise HTTPException(
            status_code=409,
            detail=f"The delivery is {state.replace('_', ' ')}: only one that is ready, or whose family exists, can be approved.",
        )
    existing = reapproval or "existing_family" in codes
    if state == "needs_attention" and not (existing and codes <= _RESOLVED_BY_A_CHOICE | _RESOLVED_BY_AN_OVERWRITE):
        raise HTTPException(
            status_code=409,
            detail=(
                "The delivery needs attention: resolve its issues in the package, which makes a new "
                "delivery, or, for its project, in CoGA, after which the watcher checks it again."
            ),
        )
    if existing and conflict_mode == "cancel":
        raise HTTPException(
            status_code=400,
            detail="The delivery's family exists: choose update (add missing datasets) or overwrite.",
        )
    if not existing and conflict_mode != "cancel":
        raise HTTPException(status_code=400, detail="The delivery is a new family: it is imported with cancel.")
    if codes & _RESOLVED_BY_AN_OVERWRITE and conflict_mode != "overwrite":
        raise HTTPException(status_code=400, detail=MEMBERS_DIFFER_NEED_AN_OVERWRITE)
    has_warnings = bool(list_or_empty(delivery["warnings"]))
    if has_warnings and not acknowledge_warnings:
        raise HTTPException(status_code=400, detail=WARNINGS_NOT_ACKNOWLEDGED)
    if has_warnings and warnings_sha256 is None:
        raise HTTPException(status_code=400, detail=WARNINGS_NOT_NAMED)
    if has_warnings and warnings_sha256 != warnings_digest(delivery["warnings"]):
        raise HTTPException(status_code=409, detail=WARNINGS_CHANGED)
    if delivery["project_id"] is None:
        raise HTTPException(status_code=409, detail="The delivery names no project CoGA has.")
    current, revised = await latest_revision(session, delivery["id"])
    if revision != current:
        raise HTTPException(status_code=409, detail=DELIVERY_REVISED_SINCE)
    if await _folder_fingerprint(delivery["folder_path"]) != delivery["package_fingerprint"]:
        raise HTTPException(status_code=409, detail=delivery_changed(delivery["origin"]))
    package = revised or delivery["package"]
    corrections = await _corrections(session, delivery["id"]) if current else []

    job = await queue_family_import_job(
        session,
        folder_path=delivery["folder_path"],
        project_id=delivery["project_id"],
        dry_run=dry_run,
        requested_family_id=delivery["family_id"] if existing else None,
        conflict_mode=conflict_mode,
        requested_by=user,
        manifest_text=delivery["manifest_text"],
        delivery={
            "id": delivery["id"],
            "run_id": delivery["run_id"],
            "marker_sha256": delivery["marker_sha256"],
            "package_fingerprint": delivery["package_fingerprint"],
            "revision": current,
            "package_sha256": package_document_sha256(package) if isinstance(package, dict) else None,
            "corrections": corrections,
            # ``manual``: a folder a person added by hand, whose package CoGA made.
            "origin": delivery["origin"],
            # Approved again, to overwrite, after its update import.
            **({"reapproval": True} if reapproval else {}),
        },
        commit=False,
    )
    await session.execute(
        text(
            """
            UPDATE import_deliveries
            SET job_id = CAST(:job AS uuid),
                state = CASE WHEN :dry_run THEN state ELSE 'queued' END,
                state_changed_at = CASE WHEN :dry_run THEN state_changed_at ELSE now() END
            WHERE id = CAST(:id AS uuid)
            """
        ),
        {"job": str(job.id), "dry_run": dry_run, "id": delivery["id"]},
    )
    await _record(
        session,
        user=user,
        action="import_delivery_dry_run" if dry_run else "import_delivery_queued",
        delivery=delivery,
        summary=f"Delivery {delivery['folder_name']}: {'dry run queued' if dry_run else 'approved, import queued'}",
        after={
            "state": state if dry_run else "queued",
            "job_id": str(job.id),
            "dry_run": dry_run,
            "conflict_mode": conflict_mode,
            "project_id": delivery["project_id"],
            "family_id": delivery["family_id"],
            "run_id": delivery["run_id"],
            "marker_sha256": delivery["marker_sha256"],
            "revision": current,
            "warnings_acknowledged": bool(acknowledge_warnings),
            **({"warnings_sha256": warnings_sha256} if has_warnings else {}),
            **({"reapproval": True} if reapproval else {}),
        },
    )
    await session.commit()
    return await _delivery(session, delivery["id"]), job


async def _imported_with_update_under_a_change(session: AsyncSession, delivery_id: str) -> bool:
    """Whether the imported delivery ``delivery_id`` is the one a family's record names as its
    last import, made with update, while the family's reference delivery (its data's last import
    as a new family or with overwrite) is ``changed_after_import``: the folder CoGA serves the
    family's source files from is not the one imported whole, and only an overwrite ends that."""
    found = (
        await session.execute(
            text(f"SELECT {UPDATE_IMPORT_UNDER_A_CHANGE} FROM import_deliveries d WHERE d.id = CAST(:delivery_id AS uuid)"),
            {"delivery_id": delivery_id},
        )
    ).scalar_one_or_none()
    return bool(found)


async def refuse_delivery(session: AsyncSession, *, delivery_id: str, user: CurrentUser, reason: str) -> ImportDeliveryOut:
    """Refuse the open delivery ``delivery_id`` with ``reason``: it is ``refused``, and the watcher
    leaves its folder as it is until it changes; the delivery keeps who refused it, when and why
    (``refusal``). The change after its import of an imported
    delivery of the folder to this folder state ends with it (``resolve_refused``). 404 for no
    such delivery, 409 for one decided."""
    # Imported here: it reads the watcher's chain, as this module does.
    from .package_changed_after_import import resolve_refused

    delivery = await _locked_delivery(session, delivery_id)
    if delivery["state"] not in OPEN_STATES:
        raise HTTPException(
            status_code=409,
            detail=f"The delivery is {delivery['state'].replace('_', ' ')}: only an open one can be refused.",
        )
    refusal = {"refused_at": datetime.now(UTC).isoformat(), "refused_by": audit_actor(user), "reason": reason}
    await session.execute(
        text(
            """
            UPDATE import_deliveries
            SET state = 'refused', refusal = CAST(:refusal AS jsonb), state_changed_at = now()
            WHERE id = CAST(:id AS uuid)
            """
        ),
        {"refusal": json.dumps(refusal), "id": delivery["id"]},
    )
    await _record(
        session,
        user=user,
        action="import_delivery_refused",
        delivery=delivery,
        summary=f"Delivery {delivery['folder_name']}: refused",
        after={"state": "refused", "reason": reason, "family_id": delivery["family_id"], "run_id": delivery["run_id"]},
    )
    await resolve_refused(session, refused=delivery, user=user, reason=reason)
    await session.commit()
    return await _delivery(session, delivery["id"])


async def _delivery(session: AsyncSession, delivery_id: str) -> ImportDeliveryOut:
    found = await get_import_delivery(session, delivery_id)
    if found is None:  # pragma: no cover - the row was locked and updated in this request
        raise HTTPException(status_code=404, detail=DELIVERY_NOT_FOUND)
    return found


async def sync_delivery_jobs(session_factory: async_sessionmaker[AsyncSession]) -> int:
    """Record the end of each queued delivery's import job: ``imported`` when it completed,
    ``failed`` when it failed. Returns how many changed."""
    async with session_factory() as session:
        rows = (
            await session.execute(
                text(
                    """
                    SELECT d.id::text AS id, d.folder_name, d.package_fingerprint, j.id::text AS job_id, j.status,
                           COALESCE((j.metadata -> 'delivery' ->> 'reapproval')::boolean, FALSE) AS reapproval
                    FROM import_deliveries d
                    JOIN family_import_jobs j ON j.id = d.job_id
                    WHERE d.state = 'queued' AND NOT j.dry_run AND j.status IN ('completed', 'failed')
                    FOR UPDATE OF d SKIP LOCKED
                    """
                )
            )
        ).mappings().all()
        for row in rows:
            completed = row["status"] == "completed"
            # A delivery approved again to overwrite, whose overwrite failed, is still the one
            # imported with update: the failed import put the family back as it was.
            state = "imported" if completed or row["reapproval"] else "failed"
            action = (
                "import_delivery_overwrite_failed"
                if row["reapproval"] and not completed
                else f"import_delivery_{'imported' if completed else 'failed'}"
            )
            await session.execute(
                text("UPDATE import_deliveries SET state = :state, state_changed_at = now() WHERE id = CAST(:id AS uuid)"),
                {"state": state, "id": row["id"]},
            )
            await _record(
                session,
                user=None,
                action=action,
                delivery=dict(row),
                summary=f"Delivery {row['folder_name']}: {'its overwrite failed, imported with update still' if action == 'import_delivery_overwrite_failed' else state}",
                after={"state": state, "job_id": row["job_id"], **({"reapproval": True} if row["reapproval"] else {})},
            )
        await session.commit()
    return len(rows)


@dataclass(slots=True)
class OfferedAgain:
    """What ``offer_failed_deliveries_again`` did: the deliveries offered again, by the state their
    check again found, and those superseded because their folder changed since."""

    offered: dict[str, int] = field(default_factory=dict)
    superseded: int = 0
    gone: int = 0


async def offer_failed_deliveries_again(session_factory: async_sessionmaker[AsyncSession]) -> OfferedAgain:
    """Offer each delivery whose import failed again (see the module's docstring): one whose
    folder is as it was checked is checked again as a whole, in place, and is ``ready`` or
    ``needs_attention``, recorded as ``import_delivery_offered_again`` with the failed job; one
    whose folder changed since is ``superseded``; one whose folder cannot be read now is left for
    the next round, and one whose folder is not there is ``gone`` once it has been missing for
    ``GONE_AFTER_ROUNDS`` rounds (``_count_failed_missing``)."""
    done = OfferedAgain()
    async with session_factory() as session:
        rows = (
            await session.execute(
                text(
                    """
                    SELECT id::text AS id, watch_root, folder_path, folder_name, state, package_fingerprint, issues, warnings,
                           project_id::text AS project_id, marker, validation, marker_sha256, run_id, family_id,
                           package, package_check, job_id::text AS job_id
                    FROM import_deliveries
                    WHERE state = 'failed'
                    ORDER BY state_changed_at, id
                    """
                )
            )
        ).mappings().all()
    for row in rows:
        folder = Path(row["folder_path"])
        fingerprint = await _fingerprint(folder)
        if fingerprint is None:
            done.gone += await _count_failed_missing(session_factory, dict(row), folder)
            continue
        if fingerprint != row["package_fingerprint"]:
            done.superseded += await _supersede_failed(session_factory, dict(row))
            continue
        async with session_factory() as session:
            revision, revised = await latest_revision(session, row["id"])
        seen = {**row, "effective": revised or row["package"]}
        assessment = await _assess_again(session_factory, folder, seen)
        # Changed while it was checked: the next round finds it changed.
        if await _fingerprint(folder) != fingerprint:
            continue
        state = await _store_check_again(
            session_factory,
            folder,
            row["id"],
            fingerprint,
            assessment,
            CheckAgain(
                states=("failed",),
                action="import_delivery_offered_again",
                reason="its import failed, offered again",
                after={"failed_job_id": row["job_id"]},
            ),
            revision=revision,
        )
        if state is not None:
            done.offered[state] = done.offered.get(state, 0) + 1
    return done


async def _supersede_failed(session_factory: async_sessionmaker[AsyncSession], delivery: dict[str, Any]) -> int:
    """Supersede the failed delivery ``delivery``, whose folder changed since it was checked: it can
    no longer be approved as it was. Returns 1, or 0 when it was decided meanwhile."""
    async with session_factory() as session:
        superseded = (
            await session.execute(
                text(
                    """
                    UPDATE import_deliveries
                    SET state = 'superseded', state_changed_at = now()
                    WHERE id = CAST(:id AS uuid) AND state = 'failed'
                    RETURNING id::text
                    """
                ),
                {"id": delivery["id"]},
            )
        ).first()
        if superseded is None:
            return 0
        await _record(
            session,
            user=None,
            action="import_delivery_superseded",
            delivery=delivery,
            summary=f"Delivery {delivery['folder_name']}: superseded, its folder changed after its import failed",
            after={"state": "superseded", "failed_job_id": delivery["job_id"], "folder_changed": True},
        )
        await session.commit()
    return 1


async def _count_failed_missing(
    session_factory: async_sessionmaker[AsyncSession], delivery: dict[str, Any], folder: Path
) -> int:
    """Count a round against the failed delivery ``delivery`` whose folder could not be
    fingerprinted, when the folder is not there while the folder it lies under (its watched
    folder, or the import root of one added by hand) lists something: a share that is not mounted,
    or a folder that cannot be read, decides nothing. One missing for ``GONE_AFTER_ROUNDS`` rounds
    is ``gone``, recorded on the chain. Returns 1 when it went, else 0."""
    if await asyncio.to_thread(os.path.lexists, folder) or not await asyncio.to_thread(
        _names_in, Path(delivery["watch_root"])
    ):
        return 0
    async with session_factory() as session:
        missing = (
            await session.execute(
                text(
                    """
                    UPDATE import_deliveries
                    SET missing_rounds = missing_rounds + 1,
                        state = CASE WHEN missing_rounds + 1 >= :rounds THEN 'gone' ELSE state END,
                        state_changed_at = CASE WHEN missing_rounds + 1 >= :rounds THEN now() ELSE state_changed_at END
                    WHERE id = CAST(:id AS uuid) AND state = 'failed'
                    RETURNING state
                    """
                ),
                {"id": delivery["id"], "rounds": GONE_AFTER_ROUNDS},
            )
        ).first()
        went = missing is not None and missing[0] == "gone"
        if went:
            await _record(
                session,
                user=None,
                action="import_delivery_gone",
                delivery=delivery,
                summary=f"Delivery {delivery['folder_name']}: gone, its folder is no longer there after its import failed",
                after={"state": "gone", "failed_job_id": delivery["job_id"]},
            )
            await forget_folder_reads(session, [str(folder)])
        await session.commit()
    return 1 if went else 0

