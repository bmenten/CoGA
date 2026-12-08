"""The Variant Explorer's gene and transcript views, kept between requests.

A gene or transcript view sums every variant its filters keep over the cohort's carrier summary,
joined to the variants' own annotation, window by window (``variant_explorer_views``): the same
reading for its first page, its next page and every sort. So each worker process keeps the last
few views it summed, and a request for another page or another sort of a view kept reads no
variant.

A kept view is served only to a request of the same view (:class:`KeptViewKey`): the same
assembly and **the same set of projects in scope**, first, so that no user is served a view
summed over projects that are not exactly theirs; and the same digest of everything else the sum
was read with, as the request reads it again: the filters, the genes and regions of the gene
panel, the variants the review filter kept, the members the families show, the same-individual
links and CoGA's ClinVar release. It is also served only while the cohort's variants are as they
were (:class:`KeptViewVersion`): the families' contributions the carrier summary holds, which a
writer of a family's variants takes out before its first write and the reconciler adds again
after it, and the assembly's settled data version, which a write moves when it ends a step. A
view during whose sum either moved is answered, as it was read, but not kept.

A worker keeps at most :data:`MAX_KEPT_VIEWS` views of at most :data:`MAX_KEPT_ROWS` rows in
all, the least recently read going first, and serves one for :data:`KEPT_SECONDS` at most.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Sized
from dataclasses import dataclass
import time
from typing import Generic, TypeVar

from .clickhouse_variant_storage import get_assembly_small_variant_settled_version
from .variant_carrier_summary import _applied_generations

# How many views a worker process keeps, how many rows (genes or transcripts) in all, about
# 250 B each, and for how long.
MAX_KEPT_VIEWS = 16
MAX_KEPT_ROWS = 500_000
KEPT_SECONDS = 600.0

T = TypeVar("T", bound=Sized)


@dataclass(frozen=True, slots=True)
class KeptViewKey:
    """Which view: the view (``genes``, ``transcripts:<selection>``), on one assembly, over
    exactly these projects (sorted), read with inputs of this digest."""

    view: str
    assembly_id: str
    project_ids: tuple[str, ...]
    inputs: str


@dataclass(frozen=True, slots=True)
class KeptViewVersion:
    """The cohort's variants as a view reads them: the families' contributions the carrier
    summary holds, as (family, generation, sum of its markers), sorted, and the assembly's
    settled data version."""

    contributions: tuple[tuple[str, int, int], ...]
    settled: str


async def kept_view_version(assembly_name: str) -> KeptViewVersion:
    """The cohort's variants of ``assembly_name`` as a view reads them now: two reads of a few
    rows (the summary's family markers and the data versions)."""
    applied, settled = await asyncio.gather(
        _applied_generations(assembly_name), get_assembly_small_variant_settled_version(assembly_name)
    )
    contributions = tuple(
        sorted(
            (family, generation, net)
            for family, generations in applied.items()
            for generation, net in generations.items()
        )
    )
    return KeptViewVersion(contributions, settled)


@dataclass(slots=True)
class _Kept(Generic[T]):
    version: KeptViewVersion
    kept_at: float
    rows: T


class KeptExplorerViews(Generic[T]):
    """The views one worker process keeps (see the module's docstring), the most recently read
    last."""

    def __init__(
        self,
        *,
        max_views: int = MAX_KEPT_VIEWS,
        max_rows: int = MAX_KEPT_ROWS,
        seconds: float = KEPT_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_views = max_views
        self._max_rows = max_rows
        self._seconds = seconds
        self._clock = clock
        self._kept: OrderedDict[KeptViewKey, _Kept[T]] = OrderedDict()

    async def view(
        self,
        key: KeptViewKey,
        version: Callable[[], Awaitable[KeptViewVersion]],
        compute: Callable[[], Awaitable[T]],
    ) -> T:
        """The view ``key`` names: the one kept at the cohort's present ``version``, else
        ``compute``'s, kept when the version did not move while it was computed."""
        before = await version()
        kept = self._kept.get(key)
        if kept is not None and kept.version == before and self._clock() - kept.kept_at < self._seconds:
            self._kept.move_to_end(key)
            return kept.rows
        self._kept.pop(key, None)
        rows = await compute()
        if await version() == before and len(rows) <= self._max_rows:
            self._kept[key] = _Kept(before, self._clock(), rows)
            self._let_go_of_oldest()
        return rows

    def _let_go_of_oldest(self) -> None:
        """Forget the least recently read views past the bounds."""
        while len(self._kept) > self._max_views or sum(len(kept.rows) for kept in self._kept.values()) > self._max_rows:
            self._kept.popitem(last=False)

    def clear(self) -> None:
        """Forget every kept view: the next request sums its own."""
        self._kept.clear()
