"""Results a worker process keeps between requests, each from the inputs it was computed from.

A result that reads a family's whole callset (the monogenic NIPT analysis, the Variant summary's
statistics) or a sample of its genotypes (the Sample QC report), or sums the whole cohort (the
Variant Explorer's gene and transcript views) costs seconds and memory on each visit, while its
inputs change only when the data or the metadata it reads do. So each worker process keeps the last few results it computed.

A kept result is served only to a request that names the same result (its key) and reads inputs
equal to those it was computed from: a data version that every write of what it reads moves
(the family's small-variant data version, ``get_family_small_variant_data_version``, of which,
while a write of the family's variants runs, each read gives a value of its own, so nothing
computed meanwhile is kept; for the Explorer's views the carrier summary's cohort fingerprint,
``cohort_fingerprint``), and every other input the result depends on, read again for each
request. A result is therefore never served once any of them changed. One computation of a
result from given inputs runs at a time, and the requests that ask for it meanwhile share it; it
runs on when they go away. A computation during which the data version moved is answered, as
each request would have read it without the keeping, but not kept, and a failed one is not kept
either.

A worker keeps at most a number of results, the least recently read let go first, and, with a
:class:`SizeLimit`, results whose sizes add up to at most its bound (a result larger than the
bound on its own is answered but not kept).
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Hashable
from dataclasses import dataclass
from typing import Generic, Protocol, TypeVar

from ..core.clickhouse import detach_from_request


class KeptInputs(Protocol):
    """What a kept result is computed from: compared whole, and its data version read again
    once the computation ends."""

    @property
    def data_version(self) -> str | None: ...


KeyT = TypeVar("KeyT", bound=Hashable)
InputsT = TypeVar("InputsT", bound=KeptInputs)
ResultT = TypeVar("ResultT")


@dataclass(frozen=True, slots=True)
class SizeLimit(Generic[ResultT]):
    """The kept results' ``size``, added up, is at most ``most``."""

    size: Callable[[ResultT], int]
    most: int


@dataclass(slots=True)
class _Entry(Generic[InputsT, ResultT]):
    """A result computed, or being computed, from ``inputs``; its size once computed."""

    inputs: InputsT
    task: asyncio.Task[ResultT]
    size: int = 0
    waiters: int = 0
    superseded: bool = False


class KeptComputations(Generic[KeyT, InputsT, ResultT]):
    """The results one worker process keeps (see the module's docstring), the most recently
    read last."""

    def __init__(self, max_kept: int, size_limit: SizeLimit[ResultT] | None = None) -> None:
        self._max_kept = max_kept
        self._size_limit = size_limit
        self._entries: OrderedDict[KeyT, _Entry[InputsT, ResultT]] = OrderedDict()

    async def result(
        self,
        key: KeyT,
        inputs: InputsT,
        compute: Callable[[], Awaitable[ResultT]],
        data_version: Callable[[], Awaitable[str | None]],
    ) -> ResultT:
        """The result ``key`` names, computed from ``inputs`` (``compute``): the one kept or
        being computed from equal inputs, else a new computation. ``data_version`` reads the
        data version again once it is computed."""
        entry = self._entries.get(key)
        if entry is None or entry.inputs != inputs:
            if entry is not None:
                entry.superseded = True
                if entry.waiters == 0 and not entry.task.done():
                    entry.task.cancel()
            entry = _Entry(inputs, asyncio.ensure_future(self._computed(key, inputs, compute, data_version)))
            self._entries[key] = entry
        self._entries.move_to_end(key)
        self._let_go_of_oldest()
        # Shielded while active so one request disconnecting does not abort a shared entry,
        # while a superseded entry whose last waiter leaves is cancelled immediately.
        entry.waiters += 1
        try:
            return await asyncio.shield(entry.task)
        finally:
            entry.waiters -= 1
            if entry.superseded and entry.waiters == 0 and not entry.task.done():
                entry.task.cancel()

    async def _computed(
        self,
        key: KeyT,
        inputs: InputsT,
        compute: Callable[[], Awaitable[ResultT]],
        data_version: Callable[[], Awaitable[str | None]],
    ) -> ResultT:
        """The result ``compute`` gives; let go when it failed or when the data version
        moved while it was computed. Shared by the requests that read it, so no one
        request's client going away stops its reads."""
        detach_from_request()
        try:
            result = await compute()
            moved = await data_version() != inputs.data_version
        except BaseException:
            self._let_go(key)
            raise
        if moved:
            self._let_go(key)
        else:
            self._weigh(key, result)
        return result

    def _own_entry(self, key: KeyT) -> _Entry[InputsT, ResultT] | None:
        """The running computation's entry, unless a newer one has replaced it."""
        entry = self._entries.get(key)
        return entry if entry is not None and entry.task is asyncio.current_task() else None

    def _let_go(self, key: KeyT) -> None:
        """Forget the running computation's entry, unless a newer one has replaced it."""
        if self._own_entry(key) is not None:
            del self._entries[key]

    def _weigh(self, key: KeyT, result: ResultT) -> None:
        """Count the computed result's size toward the limit, if there is one: one larger than
        the limit on its own is let go, the others kept."""
        entry = self._own_entry(key)
        if entry is None or self._size_limit is None:
            return
        entry.size = self._size_limit.size(result)
        if entry.size > self._size_limit.most:
            del self._entries[key]
        else:
            self._let_go_of_oldest()

    def _let_go_of_oldest(self) -> None:
        """Let go of the least recently read results while they are more, or larger, than
        the bounds allow."""
        while self._over_bounds():
            _key, evicted = self._entries.popitem(last=False)
            evicted.superseded = True
            if evicted.waiters == 0 and not evicted.task.done():
                evicted.task.cancel()

    def _over_bounds(self) -> bool:
        if len(self._entries) > self._max_kept:
            return True
        limit = self._size_limit
        return limit is not None and sum(entry.size for entry in self._entries.values()) > limit.most

    def clear(self) -> None:
        """Forget every kept and running result: the next request computes its own."""
        self._entries.clear()
