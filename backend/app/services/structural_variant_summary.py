"""The Variant summary's structural variants, counted on the server.

One count per (chromosome, type, caller, size bin) over every SV of the family's view, with no
row cap: the summary's totals, its per-chromosome table and its length histograms are all sums
of these cells.
"""

from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from collections.abc import Iterable

from ..schemas import StructuralVariantSummaryCellOut, StructuralVariantSummaryOut
from .clickhouse_variant_records import StructuralVariantRecord
from .family_variant_filters import structural_variant_length

# The upper edges of the size bins, on the absolute length in bp: 0, 1-10, 11-99, 100-999,
# 1k-9,999, 10k-99,999, 100k-999,999 and 1M and longer.
LENGTH_BIN_UPPER_EDGES: tuple[int, ...] = (1, 11, 100, 1_000, 10_000, 100_000, 1_000_000)
LENGTH_BIN_COUNT = len(LENGTH_BIN_UPPER_EDGES) + 1


def length_bin(length: int) -> int:
    """The size bin of an SV length, deletions' negative lengths by their absolute value."""
    return bisect_right(LENGTH_BIN_UPPER_EDGES, abs(length))


def summarize_structural_variants(records: Iterable[StructuralVariantRecord]) -> StructuralVariantSummaryOut:
    counts: Counter[tuple[str, str, str, int]] = Counter()
    for record in records:
        length = structural_variant_length(sv_len=record.sv_len, start=record.start, end=record.end)
        counts[
            (
                record.chr or "unknown",
                record.sv_type or "unknown",
                record.source or "unknown",
                length_bin(length),
            )
        ] += 1
    cells = [
        StructuralVariantSummaryCellOut(chr=chrom, type=sv_type, source=source, length_bin=bin_index, count=count)
        for (chrom, sv_type, source, bin_index), count in sorted(counts.items())
    ]
    return StructuralVariantSummaryOut(total=sum(counts.values()), cells=cells)
