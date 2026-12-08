"""Shared pieces of the family variant reads: the ClickHouse executor, the page limits and the data version."""

from __future__ import annotations

import logging
from typing import Any
from fastapi import HTTPException
from clickhouse_connect.driver.exceptions import ClickHouseError

from ..core.clickhouse import execute_clickhouse
from ..core.coga_logging import describe_error
from .family_metadata_context import FamilyMetadataContext
from .clickhouse_variant_storage import get_family_small_variant_data_version

logger = logging.getLogger(__name__)


# ClickHouse error substrings that mean "this query was too broad/expensive to
# run", not "the server is broken". We turn these into an actionable 422 so the
# user can narrow their filters instead of seeing an opaque 500.
_CLICKHOUSE_QUERY_TOO_HEAVY_MARKERS = (
    "memory_limit_exceeded",
    "memory limit",
    "timeout_exceeded",
    "timeout exceeded",
    "max_execution_time",
    "too_many_rows",
    "too_many_bytes",
    "too_many_parts",
    "set_size_limit",
)


# Safety cap on the non-native structural-variant page, where a filter no SQL applies (the
# calls, the type, the length, the exons) forces a fetch-all-then-filter-in-Python path. Far
# above any realistic per-family SV count, so results are identical below the cap; above it
# the total is reported as estimated.
_SV_NON_NATIVE_STRUCTURAL_CANDIDATE_CAP = 50000


_SMALL_TRACK_RESULT_LIMIT = 10000


# Upper bound on a single variant page. Set to the track-result ceiling because the
# variant endpoints are shared with genome-track rendering, which legitimately fetches
# up to _SMALL_TRACK_RESULT_LIMIT rows; ordinary paginated UI requests are far smaller
# (<=500). Caps unbounded scan/hydration from an oversized page_size without truncating
# any real request. Mirrors the existing _SMALL_COUNT_LIMIT ceiling.
MAX_VARIANT_PAGE_SIZE = _SMALL_TRACK_RESULT_LIMIT


async def _execute_clickhouse(query: str, params: dict[str, Any]) -> list[tuple[Any, ...]]:
    try:
        return await execute_clickhouse(query, params)
    except ClickHouseError as exc:
        message = str(exc)
        if "UNKNOWN_TABLE" in message or "doesn't exist" in message:
            return []
        # The error is named by its code, not quoted: ClickHouse's text can hold a value it
        # could not convert, a filter value from the request. The parameters are named only.
        logger.error(
            "ClickHouse variant query failed: %s | params=%s | query=%s",
            describe_error(exc),
            sorted(params.keys()),
            " ".join(query.split()),
        )
        lowered = message.lower()
        if any(marker in lowered for marker in _CLICKHOUSE_QUERY_TOO_HEAVY_MARKERS):
            raise HTTPException(
                status_code=422,
                detail=(
                    "This filter combination matches too many variants to evaluate. "
                    "Narrow the search with a region, gene, or stricter frequency/impact "
                    "thresholds and try again."
                ),
            ) from exc
        raise


def _merge_params(target: dict[str, Any], source: dict[str, Any]) -> None:
    """Bind ``source``'s query parameters in ``target``: a name bound already to another value
    is a builder's mistake, which would silently change the other's condition."""
    for name, value in source.items():
        if name in target and target[name] != value:
            raise ValueError(f"query parameter {name!r} is bound twice")
        target[name] = value


async def _family_small_variant_data_version(context: FamilyMetadataContext) -> str | None:
    """The family's storage-level small-variant data version — a ranking-cache input."""
    if not context.assembly_name:
        return None
    return await get_family_small_variant_data_version(context.assembly_name, context.family_uuid)
