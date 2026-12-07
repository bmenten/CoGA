"""Windowed coverage, binned in ClickHouse.

A windowed coverage read serves one mean per window. The rows of a whole-genome coverage track
run to millions, so the binning is the server's: only the windows leave it.
"""

from __future__ import annotations

from typing import Any, Sequence

from .clickhouse_column_bounds import UINT64
from .clickhouse_interval_tracks import _execute, _interval_table_name, ensure_clickhouse_interval_table
from .data_scope import chromosome_aliases, normalize_chromosome


def requested_chromosome_by_alias(chromosomes: Sequence[str]) -> dict[str, str]:
    """Each chromosome spelling a stored row can carry (``1``, ``MT``/``M``, ...) with the
    requested chromosome it is read for. A spelling two requested chromosomes share (``M`` and
    ``MT``) belongs to the one requested last."""
    by_alias: dict[str, str] = {}
    for chrom in chromosomes:
        for alias in chromosome_aliases(chrom):
            by_alias[normalize_chromosome(alias)] = chrom
    return by_alias


async def fetch_coverage_windows(
    assembly_name: str,
    *,
    sample_uuid: str,
    family_uuid: str | None = None,
    chromosomes: Sequence[str],
    window: int,
    source: str | None = None,
    start: int | None = None,
    end: int | None = None,
    limit: int,
) -> list[dict[str, Any]]:
    """The mean of a coverage track per window, binned in ClickHouse.

    A row belongs to the window its ``start`` falls in (``start // window * window``), whatever
    its ``end``; a row that spans two windows counts in its first only. A window's value is the
    unweighted mean of its rows' values, rows without a value left out (null where none has
    one). A row is read under the stored spelling of its chromosome, so ``chr`` is that
    spelling, and rows of one spelling never share a window with another's. Windows come
    ordered by requested chromosome (in the order given), stored chromosome and start, at most
    ``limit`` per requested chromosome: the windows of every spelling of a chromosome (``M``
    and ``MT``) count against that chromosome's limit together.

    ClickHouse sums the values in an order of its own, not the rows' order, so a mean can
    differ from a sequential sum in its last digits (relative difference below 1e-12): far
    below what a drawn track resolves.
    """
    await ensure_clickhouse_interval_table(assembly_name)
    by_alias = requested_chromosome_by_alias(chromosomes)
    if not by_alias:
        return []
    ranks = {chrom: rank for rank, chrom in enumerate(chromosomes)}
    clauses = ["track_type = 'coverage'", "sample_guid = %(sample_uuid)s", "chrom IN %(chromosomes)s"]
    params: dict[str, Any] = {
        "sample_uuid": str(sample_uuid),
        "chromosomes": tuple(by_alias),
        "aliases": list(by_alias),
        "ranks": [ranks[chrom] for chrom in by_alias.values()],
        "window": min(int(window), UINT64[1]),
        "limit": int(limit),
    }
    if family_uuid is not None:
        # The first column of the table's sort key: the read stays on its family's parts.
        clauses.append("family_guid = %(family_uuid)s")
        params["family_uuid"] = str(family_uuid)
    if source is not None:
        clauses.append("source = %(source)s")
        params["source"] = source
    if start is not None and end is not None:
        clauses.append("start <= %(window_end)s AND end >= %(window_start)s")
        params["window_start"] = int(start)
        params["window_end"] = int(end)
    rows = await _execute(
        f"""
        SELECT
            transform(chrom, %(aliases)s, %(ranks)s, toUInt32(0)) AS rank,
            chrom AS chr,
            intDiv(start, %(window)s) * %(window)s AS bin_start,
            avg(value) AS mean
        FROM {_interval_table_name(assembly_name)}
        WHERE {' AND '.join(clauses)}
        GROUP BY rank, chr, bin_start
        ORDER BY rank, chr, bin_start
        LIMIT %(limit)s BY rank
        """,
        params,
    )
    return [
        {
            "chr": chrom,
            "start": int(bin_start),
            "end": int(bin_start) + int(window),
            "value": None if mean is None else float(mean),
        }
        for _rank, chrom, bin_start, mean in rows
    ]
