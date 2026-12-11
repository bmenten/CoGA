"""The import watcher: the packages pipelines deliver into the watched import folders.

A pipeline, or the step that copies its output onto the share, writes a package folder into the
folder of its project in a watched import folder (``FAMILY_IMPORT_WATCH_ROOTS``:
``<watched folder>/<project>/<package>``) with its package file ``coga-package.json``
(``coga_package``, docs/coga-package.md), which says what the package is and, by its ``status``,
whether it is complete. Every ``FAMILY_IMPORT_WATCH_INTERVAL_SECONDS`` the watcher looks into
each watched folder and each project folder in it. A package folder directly in the watched
folder, or in the folder of another project than its package names, needs attention for it
(``package_not_in_project_folder``, ``package_project_folder_differs``). A folder without a
package file is no delivery. One whose file says the run
is under way, or failed, is no delivery either, and an open delivery of that folder before it is
superseded: the pipeline is writing the folder again. A folder whose file says it is complete is
a delivery per package fingerprint (``family_package_fingerprint``): a folder that changes is a
new delivery, and an open one before it of the same folder is superseded. A folder settled with
an import (a delivery imported, none open) is looked at every ``IMPORTED_FOLDERS_EVERY_SECONDS``
instead of each round. A new delivery is
checked once, and its state stored (``import_deliveries``, whose ``marker`` columns hold the
package file). A check reads the folder's files whole (their SHA-256, each VCF to its end), which
for a genome's package takes minutes to an hour, so a round does not wait for it: the round finds
the new deliveries and hands them to the checks (``DeliveryChecks``), which run beside the rounds,
``FAMILY_IMPORT_WATCH_CHECKS`` at a time, the smallest folder first. One large package then holds
neither the smaller ones nor what the rounds do every interval (an import job's end recorded, a
folder followed after its import). A delivery is listed once its check is done:

- ``incomplete``: a file the package file lists is missing or of another size: the copy runs
  still (its folder's fingerprint changes once it has finished, which is a new delivery);
- ``needs_attention``: the package file, a checksum, the project, the assembly, the manifest
  made from the file (``coga_package_manifest``), the package's validation, the family or its
  samples stand in the way, each an issue;
- ``ready``: it can be approved for import (``import_delivery_review``).

A file the import reads that the package file does not list (one put into the folder after the
pipeline wrote its file, which a dataset Discover proposed reads) is listed by CoGA itself, as it
proposes what the file leaves out: with the size and SHA-256 it reads, no checksum of the pipeline,
and a warning an approver acknowledges (``package_files_proposed``).

Some of those issues come from what CoGA holds, not from the folder: a project the package file
names that CoGA lacks, or of another assembly, a family or samples that already exist, and what the
check reads of that family (its members' values, its region, its other analyses). An open delivery
(``ready``, ``needs_attention``) seen again is checked again, as a whole, when that has changed
since its check (a project added, a family imported or deleted, a member's status corrected in the
members editor): its row then holds what the new check found, and the chain the change.

A delivery still open whose folder, or package file, has been missing for ``GONE_AFTER_ROUNDS`` rounds
while its watched folder could be read is ``gone``; one in a project folder that cannot be listed
is not missing. A delivery a round set aside (``superseded``, ``gone``) whose folder is as it was
checked again (a lock file of a document opened on the share, come and gone) is reopened: checked
again, and the folder's open deliveries superseded by it. A watched folder that cannot be read, or that
lists nothing but hidden entries while it had open deliveries (a share not mounted reads as an
empty folder), is skipped for the round: nothing is decided on it. One that lists anything else,
even folders without a package file, is mounted and watched. Each change of a delivery's state is an event on the
clinical audit chain ``system:import-inbox``, by ``system:import-watcher``. Logs name counts,
never a folder or a family.

Before the watched folders, a round records the end of each approved delivery's import job, and
offers each delivery whose import failed again: checked again, it waits for a person as a new one
does (``import_delivery_review``). After them, it follows, for each family's reference delivery
(the one its data was last imported from whole, as a new family or with overwrite), whatever its
origin, the folder CoGA serves the family's source files from: one that is no longer as the
reference was imported, or is gone, makes the reference ``changed_after_import``
(``package_changed_after_import``).

One watcher looks at a time, wherever import workers run, also with no folder watched (a folder
added by hand is a delivery too): it holds a Postgres advisory lock on a connection of its own
(``WatcherLeadership``), and another process's watcher skips its rounds until that connection is
gone.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker

from ..core.coga_logging import describe_error
from ..core.config import settings
from ..core.postgres import get_postgres_engine, get_postgres_sessionmaker
from .import_watcher_assess import _assess_again, _coga_side_changed, latest_revision
from .import_watcher_checks import DeliveryChecks, NewDelivery, check_new_delivery
from .import_watcher_common import _LOOKED_AGAIN_STATES, _REOPENED_STATES, OPEN_STATES
from .import_watcher_folders import (
    WalkedFolder,
    _fingerprint,
    marked_folders,
    walk_folder,
    walk_folders,
    watch_roots,
)
from .import_watcher_store import (
    COGA_CHANGED,
    FOLDER_AS_BEFORE,
    _store_check_again,
    _supersede_for_run,
    mark_missing,
)
from .worker_tasks import stop_worker

logger = logging.getLogger(__name__)


# The advisory lock one watcher holds while it looks.
_LEADER_LOCK = "coga:import-watcher"


# The states of the deliveries of a folder that is settled: imported, and nothing open. A round
# walks such a folder only when it looks at imported folders (``run_watch_round``,
# ``imported_folders``), every ``IMPORTED_FOLDERS_EVERY_SECONDS`` in the watcher.
_SETTLED_STATES = ("imported", "superseded", "refused", "gone", "archived")


IMPORTED_FOLDERS_EVERY_SECONDS = 1800


async def see_folders(
    session_factory: async_sessionmaker[AsyncSession], walked: list[WalkedFolder]
) -> dict[str, dict[str, Any]]:
    """Mark the delivery of each folder in ``walked`` that offers one, under the fingerprint it was
    listed with, as seen (``last_seen_at``, ``missing_rounds`` back to 0), in one statement.
    Returns each delivery seen (its ``id`` and ``state``) by its folder's path; a folder whose state
    no delivery holds is not in it."""
    listed = [(str(w.folder), w.listing.fingerprint.sha256) for w in walked if w.read.offered and w.listing is not None]
    if not listed:
        return {}
    async with session_factory() as session:
        rows = (
            await session.execute(
                text(
                    """
                    UPDATE import_deliveries d
                    SET last_seen_at = now(), missing_rounds = 0
                    FROM unnest(CAST(:folders AS text[]), CAST(:fingerprints AS text[])) AS s(folder, fingerprint)
                    WHERE d.folder_path = s.folder AND d.package_fingerprint = s.fingerprint AND d.origin = 'watched'
                    RETURNING d.id::text AS id, d.folder_path, d.state
                    """
                ),
                {"folders": [folder for folder, _ in listed], "fingerprints": [sha for _, sha in listed]},
            )
        ).mappings().all()
        await session.commit()
    return {str(row["folder_path"]): dict(row) for row in rows}


async def look_at_folder(
    session_factory: async_sessionmaker[AsyncSession],
    root: Path,
    folder: Path,
    *,
    checks: DeliveryChecks | None = None,
) -> tuple[str, str] | None:
    """``look_at_walked`` of one folder, walked and seen on its own (a round walks and sees all the
    folders of a watched folder at once)."""
    walked = await walk_folder(folder)
    seen = await see_folders(session_factory, [walked])
    return await look_at_walked(session_factory, root, walked, seen.get(str(folder)), checks=checks)


async def look_at_walked(
    session_factory: async_sessionmaker[AsyncSession],
    root: Path,
    walked: WalkedFolder,
    seen: Mapping[str, Any] | None,
    *,
    checks: DeliveryChecks | None = None,
) -> tuple[str, str] | None:
    """Look at one package folder of the watched folder ``root``, as walked (``walked``), with the
    delivery that holds its state, ``seen`` (``see_folders``): one whose package file says its run
    is under way, or failed, is no delivery, and the open deliveries of the folder before it are
    superseded (``_supersede_for_run``). Otherwise a new delivery is checked and stored, and an
    open one before it of the folder superseded; a delivery seen before is checked again when it
    is open (``ready`` or ``needs_attention``) and what CoGA holds has changed in what its check
    read (``_coga_side_changed``): its stored check is read only then. One a round set aside
    (``superseded`` by a newer state of the folder, or ``gone``) whose folder is as it was checked
    again, a lock file come and gone, is reopened: checked again, and the open ones of the folder
    superseded (``FOLDER_AS_BEFORE``). Returns ``("new", state)``, ``("checked_again", state)``,
    ``("reopened", state)`` or ``("superseded", count)`` with the number superseded for a run, or
    None when the delivery was only seen again or the folder changed while it was checked (the next
    round takes it). A new delivery keeps the listing its fingerprint was taken over
    (``file_listing``). With ``checks``, a new delivery is handed to them (``DeliveryChecks``) and
    None returned: the round does not wait for its check."""
    folder, read, listing = walked.folder, walked.read, walked.listing
    if not read.offered:
        superseded = await _supersede_for_run(session_factory, folder, read)
        return ("superseded", str(superseded)) if superseded else None
    if listing is None:
        return None
    fingerprint = listing.fingerprint.sha256
    if seen is None:
        new = NewDelivery(root=root, folder=folder, read=read, listing=listing)
        if checks is not None:
            checks.submit(new)
            return None
        stored = await check_new_delivery(session_factory, new)
        return ("new", stored) if stored is not None else None
    if seen["state"] not in _LOOKED_AGAIN_STATES:
        return None
    async with session_factory() as session:
        found = (
            await session.execute(
                text(
                    """
                    SELECT id::text AS id, state, issues, warnings, project_id::text AS project_id, marker,
                           validation, marker_sha256, run_id, family_id, package, package_check
                    FROM import_deliveries
                    WHERE id = CAST(:id AS uuid)
                    """
                ),
                {"id": seen["id"]},
            )
        ).mappings().first()
        if found is None or found["state"] not in _LOOKED_AGAIN_STATES:
            return None
        # The package as corrected in CoGA, if it was: its project is the one compared.
        revision, revised = await latest_revision(session, str(found["id"]))
        delivery = {**found, "effective": revised or found.get("package")}
        why = FOLDER_AS_BEFORE if found["state"] in _REOPENED_STATES else COGA_CHANGED
        check_again = why is FOLDER_AS_BEFORE or await _coga_side_changed(session, delivery)
        await session.commit()
    if not check_again:
        return None
    assessment = await _assess_again(session_factory, folder, delivery, watched_in=root)
    if await _fingerprint(folder) != fingerprint:
        return None
    state = await _store_check_again(
        session_factory, folder, str(delivery["id"]), fingerprint, assessment, why, revision=revision
    )
    kind = "reopened" if why is FOLDER_AS_BEFORE else "checked_again"
    return (kind, state) if state is not None else None


@dataclass(slots=True)
class WatchRound:
    """What a round did, in counts."""

    roots_watched: int = 0
    roots_skipped: int = 0
    deliveries: dict[str, int] = field(default_factory=dict)
    checked_again: dict[str, int] = field(default_factory=dict)
    # Deliveries set aside whose folder was as they were checked again, by state.
    reopened: dict[str, int] = field(default_factory=dict)
    # Open deliveries superseded because a run is under way in their folder, or failed.
    superseded_for_run: int = 0
    gone: int = 0
    jobs_ended: int = 0
    # Deliveries whose import failed, offered again by state (``ready``, ``needs_attention``), and
    # those whose folder changed since, superseded (import_delivery_review.offer_failed_deliveries_again).
    offered_again: dict[str, int] = field(default_factory=dict)
    superseded_after_failure: int = 0
    # Imported deliveries whose folder changed, or went, after their import, and changes that
    # ended (package_changed_after_import).
    changed_after_import: int = 0
    gone_after_import: int = 0
    changes_ended: int = 0
    # The new deliveries waiting for their check, and being checked, as the round ends.
    checks_waiting: int = 0
    checks_running: int = 0


async def _open_deliveries(session_factory: async_sessionmaker[AsyncSession], root: Path) -> int:
    async with session_factory() as session:
        return int(
            (
                await session.execute(
                    text(
                        "SELECT count(*) FROM import_deliveries WHERE watch_root = :root AND origin = 'watched' "
                        "AND state = ANY(CAST(:open AS text[]))"
                    ),
                    {"root": str(root), "open": list(OPEN_STATES)},
                )
            ).scalar_one()
        )


async def _settled_folders(session_factory: async_sessionmaker[AsyncSession], root: Path) -> set[str]:
    """The package folders of the watched folder ``root`` with a delivery imported and every one
    settled (``_SETTLED_STATES``): a round that does not look at imported folders leaves them."""
    async with session_factory() as session:
        rows = (
            await session.execute(
                text(
                    """
                    SELECT folder_path FROM import_deliveries
                    WHERE watch_root = :root AND origin = 'watched'
                    GROUP BY folder_path
                    HAVING bool_or(state = 'imported') AND bool_and(state = ANY(CAST(:settled AS text[])))
                    """
                ),
                {"root": str(root), "settled": list(_SETTLED_STATES)},
            )
        ).all()
    return {str(row[0]) for row in rows}


async def run_watch_round(
    session_factory: async_sessionmaker[AsyncSession],
    roots: list[Path],
    *,
    checks: DeliveryChecks | None = None,
    imported_folders: bool = True,
) -> WatchRound:
    """One round over the watched folders ``roots`` (see the module's docstring), none or more. It
    first records the end of each queued delivery's import job
    (``import_delivery_review.sync_delivery_jobs``) and offers each delivery whose import failed
    again (``import_delivery_review.offer_failed_deliveries_again``), and last follows the package
    folder of each family imported from a delivery, against its reference delivery
    (``package_changed_after_import.follow_imported_deliveries``): those hold for a folder added by
    hand too, so they run with no folder watched.

    Each watched folder's package folders are walked ``WALKS_AT_A_TIME`` at a time
    (``walk_folders``) and their deliveries seen in one statement (``see_folders``). Without
    ``imported_folders`` the round leaves the folders that are settled with an import
    (``_settled_folders``), which are then not missing, and follows only the imported deliveries
    with a change or a missing round: the watcher looks at imported folders every
    ``IMPORTED_FOLDERS_EVERY_SECONDS``.

    The new deliveries it finds are handed to ``checks``, which the watcher keeps from round to
    round: the round does not wait for them, and counts those stored since the last round. With
    none given, the round checks them itself (in the same order, as many at a time) and waits for
    them, each watched folder's before its deliveries are counted missing."""
    if checks is not None:
        return await _watch_round(session_factory, roots, checks, own_checks=False, imported_folders=imported_folders)
    checks = DeliveryChecks(session_factory)
    try:
        return await _watch_round(session_factory, roots, checks, own_checks=True, imported_folders=imported_folders)
    finally:
        # A round that failed leaves no check of its own running.
        await checks.stop()


async def _watch_round(
    session_factory: async_sessionmaker[AsyncSession],
    roots: list[Path],
    checks: DeliveryChecks,
    *,
    own_checks: bool,
    imported_folders: bool,
) -> WatchRound:
    # Imported here: the review module and the following of imported deliveries read this one's
    # chain and list.
    from .import_delivery_review import offer_failed_deliveries_again, sync_delivery_jobs
    from .package_changed_after_import import follow_imported_deliveries

    result = WatchRound()
    result.jobs_ended = await sync_delivery_jobs(session_factory)
    offered = await offer_failed_deliveries_again(session_factory)
    result.offered_again, result.superseded_after_failure = offered.offered, offered.superseded
    result.gone += offered.gone
    skipped: set[str] = set()
    seen_fingerprints: dict[str, str] = {}
    for root in roots:
        settled = set() if imported_folders else await _settled_folders(session_factory, root)
        listing = (
            await asyncio.to_thread(marked_folders, root, skip_folders=settled)
            if settled
            else await asyncio.to_thread(marked_folders, root)
        )
        # Nothing is decided on a folder that cannot be read, or that lists nothing while it had
        # open deliveries: a share that is not mounted. A folder that lists anything else is
        # mounted, so a delivery whose folder or package file is not in it is missing.
        if listing is None or (listing.empty and await _open_deliveries(session_factory, root)):
            result.roots_skipped += 1
            skipped.add(str(root))
            continue
        folders = listing.folders
        result.roots_watched += 1
        walked = await walk_folders([folder for folder in folders if str(folder) not in settled])
        seen = await see_folders(session_factory, walked)
        # Every new delivery of the watched folder is handed over before any is checked.
        with checks.gathering():
            for folder in walked:
                if folder.listing is not None:
                    seen_fingerprints[str(folder.folder)] = folder.listing.fingerprint.sha256
                looked = await look_at_walked(session_factory, root, folder, seen.get(str(folder.folder)), checks=checks)
                if looked is None:
                    continue
                kind, state = looked
                if kind == "superseded":
                    result.superseded_for_run += int(state)
                    continue
                counts = {"new": result.deliveries, "reopened": result.reopened}.get(kind, result.checked_again)
                counts[state] = counts.get(state, 0) + 1
        if own_checks:
            await checks.drain()
        result.gone += await mark_missing(
            session_factory, root, {str(folder) for folder in folders}, unreadable=listing.unreadable
        )
    followed = await follow_imported_deliveries(
        session_factory,
        skipped_roots=skipped,
        seen_fingerprints=seen_fingerprints,
        imported_folders=imported_folders,
    )
    result.changed_after_import = followed.changed
    result.gone_after_import = followed.gone
    result.changes_ended = sum(followed.resolved.values())
    for state, count in checks.taken().items():
        result.deliveries[state] = result.deliveries.get(state, 0) + count
    result.checks_waiting, result.checks_running = checks.waiting, checks.running
    return result


class WatcherLeadership:
    """The advisory lock that lets one watcher look at a time, held on a connection of its own for
    as long as that connection lives."""

    def __init__(self) -> None:
        self._connection: AsyncConnection | None = None

    async def hold(self) -> bool:
        """Whether this watcher holds the lock now: it is checked when held, taken when free."""
        if self._connection is not None:
            try:
                await self._connection.execute(text("SELECT 1"))
                await self._connection.commit()
                return True
            except Exception:  # noqa: BLE001 - a lost connection loses the lock with it
                connection, self._connection = self._connection, None
                await connection.invalidate()
                await connection.close()
        connection = await get_postgres_engine().connect()
        try:
            taken = (
                await connection.execute(text("SELECT pg_try_advisory_lock(hashtext(:key))"), {"key": _LEADER_LOCK})
            ).scalar_one()
            await connection.commit()
        except Exception:
            await connection.close()
            raise
        if not taken:
            await connection.close()
            return False
        self._connection = connection
        return True

    async def release(self) -> None:
        """Give the lock up. The connection goes back to the pool, which keeps it open, so the
        lock is released on it first; a connection that cannot release it is discarded, which
        ends its session and the lock with it."""
        connection, self._connection = self._connection, None
        if connection is None:
            return
        try:
            await connection.execute(text("SELECT pg_advisory_unlock(hashtext(:key))"), {"key": _LEADER_LOCK})
            await connection.commit()
        except Exception:  # noqa: BLE001 - a lost connection: discarded below
            await connection.invalidate()
        try:
            await connection.close()
        except Exception:  # noqa: BLE001 - closing a lost connection
            pass


async def import_watcher(stop: asyncio.Event) -> None:
    """Run a round (``run_watch_round``) every FAMILY_IMPORT_WATCH_INTERVAL_SECONDS until ``stop``
    is set, while this watcher holds the leadership: one that looks at the imported folders too
    when ``IMPORTED_FOLDERS_EVERY_SECONDS`` have passed since the last that did, or none did. It runs wherever import workers run, also
    with no folder watched: a folder added by hand is a delivery too, whose import job's end a
    round records, and whose folder it follows after its import. A round that fails is logged,
    without its values, and the next one runs.

    The new deliveries the rounds find are checked beside them (``DeliveryChecks``), kept from
    round to round while this watcher leads: a watcher that no longer leads, or stops, drops them,
    and the one that leads finds their folders again."""
    roots = watch_roots()
    leadership = WatcherLeadership()
    checks: DeliveryChecks | None = None
    # When a round last looked at the imported folders (``time.monotonic``); None: none did yet.
    imported_looked_at: float | None = None
    logger.info("Import watcher watching %d import folder(s)", len(roots))
    try:
        while not stop.is_set():
            try:
                if await leadership.hold():
                    session_factory = get_postgres_sessionmaker()
                    if checks is None:
                        checks = DeliveryChecks(session_factory)
                    started = time.monotonic()
                    imported = (
                        imported_looked_at is None or started - imported_looked_at >= IMPORTED_FOLDERS_EVERY_SECONDS
                    )
                    done = await run_watch_round(session_factory, roots, checks=checks, imported_folders=imported)
                    if imported:
                        imported_looked_at = started
                    if (
                        done.deliveries
                        or done.checked_again
                        or done.reopened
                        or done.superseded_for_run
                        or done.gone
                        or done.roots_skipped
                        or done.jobs_ended
                        or done.offered_again
                        or done.superseded_after_failure
                        or done.changed_after_import
                        or done.gone_after_import
                        or done.changes_ended
                        or done.checks_waiting
                        or done.checks_running
                    ):
                        logger.info(
                            "Import watch round: new deliveries %s, checked again %s, reopened %s, %d superseded by a "
                            "run, %d gone, %d import job(s) ended, failed imports offered again %s, %d "
                            "superseded after a failed import, %d of %d import folder(s) skipped; "
                            "after their import %d folder(s) changed, %d gone, %d change(s) ended; "
                            "%d new delivery(ies) waiting for their check, %d being checked",
                            dict(sorted(done.deliveries.items())),
                            dict(sorted(done.checked_again.items())),
                            dict(sorted(done.reopened.items())),
                            done.superseded_for_run,
                            done.gone,
                            done.jobs_ended,
                            dict(sorted(done.offered_again.items())),
                            done.superseded_after_failure,
                            done.roots_skipped,
                            len(roots),
                            done.changed_after_import,
                            done.gone_after_import,
                            done.changes_ended,
                            done.checks_waiting,
                            done.checks_running,
                        )
                elif checks is not None:
                    # Another watcher leads now, and finds these folders again.
                    await checks.stop()
                    checks = None
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - a failed round never stops the watcher
                logger.warning("Import watch round failed: %s", describe_error(exc))
            try:
                await asyncio.wait_for(stop.wait(), timeout=settings.family_import_watch_interval_seconds)
            except TimeoutError:
                pass
    finally:
        if checks is not None:
            await checks.stop()
        await leadership.release()


stop_import_watcher = stop_worker
