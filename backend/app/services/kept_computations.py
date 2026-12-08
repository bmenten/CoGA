"""Results a worker process keeps between requests, each from the inputs it was computed from.

A result that reads a family's whole callset (the monogenic NIPT analysis, the Variant summary's
statistics) costs seconds and memory on each visit, while its inputs change only when the
family's data or its metadata do. So each worker process keeps the last few results it
computed.

A kept result is served only to a request that names the same result (its key) and reads inputs
equal to those it was computed from: the family's small-variant data version
(``get_family_small_variant_data_version``), which every write of the family's variants moves
(and which, while a write of them runs, each read gives a value of its own, so nothing computed
meanwhile is kept), and every other input the result depends on, read again for each request. A result is therefore
never served once any of them changed. One computation of a result from given inputs runs at a
time, and the requests that ask for it meanwhile share it; it runs on when they go away. A
computation during which the family's data version moved is answered, as each request would
have read it without the keeping, but not kept, and a failed one is not kept either.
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


@dataclass(slots=True)
class _Entry(Generic[InputsT, ResultT]):
    """A result computed, or being computed, from ``inputs``."""

    inputs: InputsT
    task: asyncio.Task[ResultT]


class KeptComputations(Generic[KeyT, InputsT, ResultT]):
    """The results one worker process keeps (see the module's docstring), the most recently
    read last."""

    def __init__(self, max_kept: int) -> None:
        self._max_kept = max_kept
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
        family's data version again once it is computed."""
        entry = self._entries.get(key)
        if entry is None or entry.inputs != inputs:
            entry = _Entry(inputs, asyncio.ensure_future(self._computed(key, inputs, compute, data_version)))
            self._entries[key] = entry
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_kept:
            self._entries.popitem(last=False)
        # Shielded: a request that goes away leaves the computation running for the others.
        return await asyncio.shield(entry.task)

    async def _computed(
        self,
        key: KeyT,
        inputs: InputsT,
        compute: Callable[[], Awaitable[ResultT]],
        data_version: Callable[[], Awaitable[str | None]],
    ) -> ResultT:
        """The result ``compute`` gives; let go when it failed or when the family's data
        version moved while it was computed. Shared by the requests that read it, so no one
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
        return result

    def _let_go(self, key: KeyT) -> None:
        """Forget the running computation's entry, unless a newer one has replaced it."""
        entry = self._entries.get(key)
        if entry is not None and entry.task is asyncio.current_task():
            del self._entries[key]

    def clear(self) -> None:
        """Forget every kept and running result: the next request computes its own."""
        self._entries.clear()
