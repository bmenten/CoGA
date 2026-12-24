"""The checks that run beside the rounds of the import watcher (``import_watcher``): a new
delivery is checked once, ``FAMILY_IMPORT_WATCH_CHECKS`` at a time, the smallest folder first."""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..core.coga_logging import describe_error
from ..core.config import settings
from .coga_package_reader import PackageRead
from .family_package_fingerprint import PackageListing
from .import_watcher_assess import _assess
from .import_watcher_folders import _fingerprint
from .import_watcher_store import _store_new_delivery

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class NewDelivery:
    """A package folder as a round found it, whose state no delivery holds yet: its package file
    as read (``read``) and its listing (``listing``), whose fingerprint the delivery is stored
    under, in the watched folder ``root``."""

    root: Path
    folder: Path
    read: PackageRead
    listing: PackageListing

    @property
    def fingerprint(self) -> str:
        return self.listing.fingerprint.sha256

    @property
    def size(self) -> float:
        """The bytes of the files its listing names, by which the checks are ordered: a folder
        too large to be listed whole comes last."""
        if self.listing.entries is None:
            return math.inf
        return float(
            sum(
                int(record[1])
                for record in self.listing.entries.values()
                if len(record) > 1 and record[0] == "file" and isinstance(record[1], int)
            )
        )


async def check_new_delivery(session_factory: async_sessionmaker[AsyncSession], new: NewDelivery) -> str | None:
    """Check the new delivery ``new`` and store it (``_store_new_delivery``), with the listing its
    fingerprint was taken over (``file_listing``). Returns its state, or None when its folder
    changed while it was checked (what was checked is not what is there: the next round takes it)
    or it was stored already."""
    # The package file as read before the fingerprint: a folder changed since then is left below.
    assessment = await _assess(session_factory, new.folder, new.read, watched_in=new.root)
    if await _fingerprint(new.folder) != new.fingerprint:
        return None
    assessment.file_listing = new.listing.entries
    return await _store_new_delivery(session_factory, new.root, new.folder, new.fingerprint, assessment)


class DeliveryChecks:
    """The checks of the new deliveries the rounds find, run beside the rounds: at most ``limit``
    at a time (``FAMILY_IMPORT_WATCH_CHECKS``), the smallest folder first, so one large package
    holds neither the smaller ones nor the rounds.

    One check of a folder at a time: a folder found again with the fingerprint it is being checked
    under is left to that check; one found changed waits for it, as the folder is now (its check
    finds the change and stores nothing). A check that waited takes the folder's fingerprint again
    first, and leaves a folder changed or gone since it was found to the next round. Each check's
    end is counted by state (``taken``): the round logs the new deliveries, never a folder.

    A round hands over all it finds before any of them starts (``gathering``): so the smallest of
    them goes first, not a large one the round happened to list first."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession], limit: int | None = None) -> None:
        self._session_factory = session_factory
        self._limit = max(1, limit if limit is not None else settings.family_import_watch_checks)
        self._waiting: dict[str, NewDelivery] = {}
        self._running: dict[str, tuple[str, asyncio.Task[None]]] = {}
        self._checked: dict[str, int] = {}
        # Rounds handing their new deliveries over: no check starts meanwhile.
        self._gathering = 0

    @property
    def waiting(self) -> int:
        """The new deliveries waiting for their check."""
        return len(self._waiting)

    @property
    def running(self) -> int:
        """The new deliveries being checked."""
        return len(self._running)

    def submit(self, new: NewDelivery) -> None:
        """Have the new delivery ``new`` checked, unless its folder is being checked as it is now."""
        key = str(new.folder)
        running = self._running.get(key)
        if running is not None and running[0] == new.fingerprint:
            self._waiting.pop(key, None)
            return
        self._waiting[key] = new
        self._start()

    @contextmanager
    def gathering(self) -> Iterator[None]:
        """Hold the start of checks while a round hands its new deliveries over (a check that ends
        meanwhile starts no other), and start them, the smallest first, once it has."""
        self._gathering += 1
        try:
            yield
        finally:
            self._gathering -= 1
            self._start()

    def _start(self) -> None:
        if self._gathering:
            return
        while len(self._running) < self._limit:
            free = [new for key, new in self._waiting.items() if key not in self._running]
            if not free:
                return
            # The smallest first; of equal ones, the one found first.
            new = min(free, key=lambda item: item.size)
            key = str(new.folder)
            del self._waiting[key]
            self._running[key] = (new.fingerprint, asyncio.create_task(self._check(new)))

    async def _check(self, new: NewDelivery) -> None:
        key = str(new.folder)
        try:
            # It may have waited for others: a folder changed or gone since is the next round's.
            if await _fingerprint(new.folder) != new.fingerprint:
                return
            state = await check_new_delivery(self._session_factory, new)
            if state is not None:
                self._checked[state] = self._checked.get(state, 0) + 1
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - one folder's failure never stops the others
            logger.warning("Import watcher could not check a delivery: %s", describe_error(exc))
        finally:
            self._running.pop(key, None)
            self._start()

    def taken(self) -> dict[str, int]:
        """The new deliveries stored since the last call, by state."""
        checked, self._checked = self._checked, {}
        return checked

    async def drain(self) -> None:
        """Wait until every delivery handed over is checked."""
        while self._running:
            await asyncio.wait([task for _fingerprint, task in self._running.values()])

    async def stop(self) -> None:
        """Drop the waiting checks and cancel the running ones: another watcher, or the next start,
        finds their folders again. A check's thread that is reading a file ends with that read;
        what it found is not stored."""
        self._waiting.clear()
        tasks = [task for _fingerprint, task in self._running.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._running.clear()
