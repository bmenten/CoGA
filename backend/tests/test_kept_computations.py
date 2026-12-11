"""The size limit of the results a worker process keeps (``kept_computations.SizeLimit``).

The results kept count toward the limit by their size once computed: the least recently read
are let go while the sizes add up to more than it, a result larger than the limit on its own is
answered but not kept, and a computation that a newer one replaced counts for nothing. What
the results are served from (equal inputs, the data version, shared computations) is tested on
the monogenic NIPT analyses (``test_nipt_analysis_cache``). Synthetic values only.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

import pytest

from backend.app.services.kept_computations import KeptComputations, SizeLimit


@dataclass(frozen=True, slots=True)
class _Inputs:
    data_version: str | None = "1:7"


_Kept = KeptComputations[str, _Inputs, list[int]]


class _Rows:
    """Computations of a result of ``size`` rows, counted."""

    def __init__(self) -> None:
        self.computed: list[str] = []

    def of(self, name: str, size: int, release: asyncio.Event | None = None):
        async def compute() -> list[int]:
            self.computed.append(name)
            if release is not None:
                await release.wait()
            return list(range(size))

        return compute


async def _version() -> str | None:
    return "1:7"


async def _read(kept: _Kept, rows: _Rows, name: str, size: int, inputs: _Inputs = _Inputs()) -> list[int]:
    return await kept.result(name, inputs, rows.of(name, size), _version)


@pytest.mark.asyncio
async def test_the_least_recently_read_results_go_while_their_sizes_add_up_to_more_than_the_limit() -> None:
    kept: _Kept = KeptComputations(10, SizeLimit(len, 5))
    rows = _Rows()
    await _read(kept, rows, "a", 2)
    await _read(kept, rows, "b", 2)
    await _read(kept, rows, "a", 2)
    # 2 + 2 + 2 rows: b, read least recently, goes.
    await _read(kept, rows, "c", 2)
    await _read(kept, rows, "a", 2)
    await _read(kept, rows, "c", 2)
    await _read(kept, rows, "b", 2)
    assert rows.computed == ["a", "b", "c", "b"]


@pytest.mark.asyncio
async def test_a_result_larger_than_the_limit_is_answered_but_not_kept() -> None:
    kept: _Kept = KeptComputations(10, SizeLimit(len, 5))
    rows = _Rows()
    await _read(kept, rows, "small", 1)
    assert await _read(kept, rows, "large", 6) == list(range(6))
    assert await _read(kept, rows, "large", 6) == list(range(6))
    await _read(kept, rows, "small", 1)
    # Nothing else is let go for it.
    assert rows.computed == ["small", "large", "large"]


@pytest.mark.asyncio
async def test_a_result_within_the_limit_is_kept_with_the_others() -> None:
    kept: _Kept = KeptComputations(10, SizeLimit(len, 5))
    rows = _Rows()
    for name, size in (("a", 1), ("b", 2), ("c", 2)):
        await _read(kept, rows, name, size)
    for name, size in (("a", 1), ("b", 2), ("c", 2)):
        await _read(kept, rows, name, size)
    assert rows.computed == ["a", "b", "c"]


@pytest.mark.asyncio
async def test_a_computation_a_newer_one_replaced_counts_for_nothing() -> None:
    kept: _Kept = KeptComputations(10, SizeLimit(len, 5))
    rows = _Rows()
    older_release = asyncio.Event()
    older = asyncio.ensure_future(kept.result("a", _Inputs("1:7"), rows.of("older", 5, older_release), _version))
    await asyncio.sleep(0)
    newer = await kept.result("a", _Inputs("2:9"), rows.of("newer", 1), _version_after_write)
    older_release.set()
    # Answered, at its own size, to the request that asked for it.
    assert await older == list(range(5))
    assert newer == [0]
    # The newer result stays, and the older one's five rows let nothing else go.
    await _read(kept, rows, "b", 4)
    assert await kept.result("a", _Inputs("2:9"), rows.of("again", 1), _version_after_write) == [0]
    await _read(kept, rows, "b", 4)
    assert rows.computed == ["older", "newer", "b"]


async def _version_after_write() -> str | None:
    return "2:9"


@pytest.mark.asyncio
async def test_a_superseded_computation_with_no_waiters_is_cancelled() -> None:
    kept: _Kept = KeptComputations(10)
    cancelled = asyncio.Event()
    started = asyncio.Event()

    async def slow() -> list[int]:
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return [1]

    caller = asyncio.create_task(kept.result("a", _Inputs("1:7"), slow, _version))
    await asyncio.wait_for(started.wait(), timeout=2)
    # Waiter disconnects while the computation is still active: entry stays running until superseded.
    caller.cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller
    assert not cancelled.is_set()

    # Newer inputs arrive and supersede the zero-waiter computation: it is cancelled immediately.
    result = await kept.result("a", _Inputs("2:9"), _Rows().of("newer", 1), _version_after_write)
    await asyncio.wait_for(cancelled.wait(), timeout=2)
    assert result == [0]
