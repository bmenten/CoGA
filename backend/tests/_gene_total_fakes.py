"""A native page's gene total for tests that fake the page's row fetch: read as the list's
records' genes (``_gene_count`` of ``_gene_match_keys``), from the rows the faked fetch gives
up to the count limit, as ``_fetch_small_variant_gene_total`` reads them from ClickHouse."""

from __future__ import annotations

from typing import Any, Awaitable, Callable

from backend.app.services.small_variant_gene_keys import _gene_count, _gene_match_keys
from backend.app.services.variant_query_common import _SMALL_COUNT_LIMIT


def gene_total_from(fetch_rows: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[int]]:
    """A ``_fetch_small_variant_gene_total`` that reads ``fetch_rows``, a faked row fetch."""

    async def gene_total(context: Any, filters: Any, scope: Any) -> int:
        records = await fetch_rows(context, filters, limit=_SMALL_COUNT_LIMIT, **scope.row_filters())
        return _gene_count(map(_gene_match_keys, records))

    return gene_total
