"""The SV summary's counts equal what the browser counted from the rows (the length histogram's
edges and each group's tally), and an SV without a type, caller or chromosome counts as "unknown"."""

from __future__ import annotations

import math
import random
from collections import Counter

import pytest

from backend.app.services.clickhouse_variant_records import StructuralVariantRecord
from backend.app.services.structural_variant_summary import LENGTH_BIN_COUNT, length_bin, summarize_structural_variants

# The histogram edges the summary was first drawn on, in the browser: a bin takes v >= edge and
# v < the next edge.
_BROWSER_EDGES = [-0.5, 0.5, 10.5, 100, 1000, 10000, 100000, 1000000, math.inf]


def _browser_bin(length: int) -> int:
    value = abs(length)
    return next(i for i in range(len(_BROWSER_EDGES) - 1) if _BROWSER_EDGES[i] <= value < _BROWSER_EDGES[i + 1])


def _record(chrom: str, sv_type: str, source: str | None, sv_len: int | None, start: int = 100, end: int = 200):
    return StructuralVariantRecord(
        variant_key=None, variant_id="v", chr=chrom, start=start, end=end, sv_type=sv_type, source=source,
        remote_chr=None, remote_start=None, remote_end=None, sv_len=sv_len, filters=[], gene_symbols=[],
        annotations=[], calls=[],
    )


@pytest.mark.parametrize(
    ("length", "expected"),
    [(0, 0), (1, 1), (10, 1), (11, 2), (99, 2), (100, 3), (999, 3), (1_000, 4), (9_999, 4), (10_000, 5),
     (99_999, 5), (100_000, 6), (999_999, 6), (1_000_000, 7), (250_000_000, 7), (-5_000, 4), (-1, 1)],
)
def test_bin_edges(length: int, expected: int) -> None:
    assert length_bin(length) == expected


def test_bins_match_the_browser_edges() -> None:
    lengths = [0, 1, 10, 11, 99, 100, 999, 1000, 9999, 10000, 99999, 100000, 999999, 1000000, 5 * 10**9]
    assert all(length_bin(v) == _browser_bin(v) for v in [*lengths, *(-v for v in lengths)])
    assert LENGTH_BIN_COUNT == 8


def test_counts_equal_the_old_browser_tally_and_pass_the_old_cap() -> None:
    rng = random.Random(7)
    records = [
        _record(
            rng.choice(["1", "2", "X", ""]),
            rng.choice(["DEL", "DUP", "INS", ""]),
            rng.choice(["sniffles", "hificnv", None]),
            rng.choice([None, rng.randint(-3_000_000, 3_000_000)]),
            start=1000,
            end=1000 + rng.randint(0, 20_000),
        )
        for _ in range(100_050)
    ]
    summary = summarize_structural_variants(records)
    assert summary.total == 100_050
    reference: Counter[tuple[str, str, str, int]] = Counter()
    for record in records:
        length = record.sv_len if record.sv_len is not None else record.end - record.start
        reference[(record.chr or "unknown", record.sv_type or "unknown", record.source or "unknown", _browser_bin(length))] += 1
    got = {(c.chr, c.type, c.source, c.length_bin): c.count for c in summary.cells}
    assert got == dict(reference)
