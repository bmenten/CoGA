"""A windowed coverage read is binned in ClickHouse and agrees with binning the rows in Python.

``fetch_coverage_windows`` returns one mean per window from one grouped query. The reference
here is the binning in Python over every stored row: a row belongs to the
window its start falls in, a window's value is the mean of its rows' values (rows without one left out), windows are
ordered by chromosome and start, and the limit holds per requested chromosome after rows are
regrouped by chromosome alias. The track is synthetic: several chromosomes, both spellings of
the mitochondrial one, rows with no value (a window of only such rows has a null mean), rows that span window edges, a second caller's rows
and a second family's rows that a read must not touch.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import asyncio
import random
from typing import Any
from uuid import uuid4

import pytest

from backend.app.services.clickhouse_interval_tracks import (
    delete_interval_tracks,
    fetch_interval_track_rows,
    insert_interval_track_rows,
)
from backend.app.services.clickhouse_coverage_windows import fetch_coverage_windows, requested_chromosome_by_alias

pytestmark = pytest.mark.integration

ASSEMBLY = "ITEST_covwin"


def _reference(rows: list[dict[str, Any]], chromosomes: list[str], window: int, limit: int) -> list[dict[str, Any]]:
    """The Python binning: regroup the rows by requested chromosome, then bin each group."""
    by_alias = requested_chromosome_by_alias(chromosomes)
    groups: dict[str, list[dict[str, Any]]] = {chrom: [] for chrom in chromosomes}
    for row in rows:
        groups[by_alias[str(row["chr"])]].append(row)
    records: list[dict[str, Any]] = []
    for chrom in chromosomes:
        grouped: dict[tuple[str, int], list[float]] = {}
        for row in groups[chrom]:
            values = grouped.setdefault((str(row["chr"]), (int(row["start"]) // window) * window), [])
            if row["value"] is not None:
                values.append(float(row["value"]))
        binned = [
            {"chr": c, "start": b, "end": b + window, "value": sum(v) / len(v) if v else None}
            for (c, b), v in sorted(grouped.items())
        ]
        records.extend(binned[:limit])
    return records


def _track(family: str, sample: str, source: str, seed: int) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    rows: list[dict[str, Any]] = []
    for chrom in ("1", "2", "X", "MT", "M"):
        for index in range(300):
            start = index * 250 + rng.choice((0, 0, 249, 499, 999))
            rows.append(
                {
                    "family_id": family,
                    "sample_id": sample,
                    "track_type": "coverage",
                    "source": source,
                    "chr": chrom,
                    "start": start,
                    # Some rows span a window edge: the row counts in the window it starts in.
                    "end": start + rng.choice((100, 250, 1200)),
                    "value": None if rng.random() < 0.1 else rng.uniform(-3, 400),
                }
            )
    # A window whose rows all lack a value.
    rows += [
        {"family_id": family, "sample_id": sample, "track_type": "coverage", "source": source, "chr": "2",
         "start": 900_000 + i, "end": 900_100 + i, "value": None}
        for i in range(3)
    ]
    return rows


CASES = [
    (["1"], 1000, 10**6, None, None),
    (["1"], 1000, 7, None, None),
    (["2", "1", "X"], 500, 10**6, None, None),
    (["X", "2"], 1, 25, None, None),
    (["MT"], 1000, 10**6, None, None),
    (["M", "MT"], 1000, 10**6, None, None),
    (["MT", "M", "1"], 3000, 40, None, None),
    (["1", "2"], 750, 10**6, 20_000, 40_000),
    (["1"], 10**12, 10**6, None, None),
]


def test_sql_windows_match_the_python_binning() -> None:
    from backend.app.core.clickhouse import close_clickhouse_client

    family, other_family, sample = str(uuid4()), str(uuid4()), str(uuid4())

    async def _run() -> None:
        try:
            await insert_interval_track_rows(
                ASSEMBLY,
                _track(family, sample, "web", 1)
                + _track(family, sample, "wisecondorx", 2)
                + _track(other_family, sample, "web", 3),
            )
            seen_rows = seen_windows = 0
            for chromosomes, window, limit, start, end in CASES:
                for source in ("web", "wisecondorx"):
                    raw = await fetch_interval_track_rows(
                        ASSEMBLY,
                        sample_uuid=sample,
                        family_uuid=family,
                        track_type="coverage",
                        chromosomes=chromosomes,
                        source=source,
                        start=start,
                        end=end,
                    )
                    expected = _reference(raw, chromosomes, window, limit)
                    got = await fetch_coverage_windows(
                        ASSEMBLY,
                        sample_uuid=sample,
                        family_uuid=family,
                        chromosomes=chromosomes,
                        window=window,
                        source=source,
                        start=start,
                        end=end,
                        limit=limit,
                    )
                    label = (chromosomes, window, limit, start, end, source)
                    assert [(r["chr"], r["start"], r["end"]) for r in got] == [
                        (r["chr"], r["start"], r["end"]) for r in expected
                    ], label
                    for record, want in zip(got, expected):
                        if want["value"] is None:
                            assert record["value"] is None, label
                        else:
                            assert record["value"] == pytest.approx(want["value"], rel=1e-12, abs=1e-12), label
                    seen_rows += len(raw)
                    seen_windows += len(got)
            assert seen_rows > 3000 and seen_windows > 100
            # The other family's rows never appear.
            leaked = await fetch_coverage_windows(
                ASSEMBLY, sample_uuid=sample, family_uuid=family, chromosomes=["1"], window=10**6, source="web", limit=10
            )
            assert len(leaked) == 1
            assert await fetch_coverage_windows(
                ASSEMBLY, sample_uuid=sample, family_uuid=str(uuid4()), chromosomes=["1"], window=1000, limit=10
            ) == []
        finally:
            for fam in (family, other_family):
                await delete_interval_tracks(ASSEMBLY, family_uuid=fam)
            await close_clickhouse_client()

    asyncio.run(_run())
