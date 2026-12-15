"""A PGT's structural-variant page lists each sample's QDNAseq segments (``copy_number_segments``).

QDNAseq stores its segmentation bin by bin, each bin at the log2 ratio of its segment, and a bin
it filtered out is not stored. The list joins a sample's bins that follow each other on a
chromosome at one ratio into one segment, across the gaps, and lists every segment, whatever its
ratio, with the copies the ratio stands for against two. Synthetic IDs, a fake interval store.
"""

from __future__ import annotations

import math
from typing import Any

import pytest

from backend.app.services import copy_number_segments
from backend.app.services.copy_number_segments import (
    QDNASEQ_SOURCE,
    Segment,
    copies_for_ratio,
    family_copy_number_segments,
    join_segment_bins,
)
from backend.app.services.family_metadata_context import FamilyMetadataContext

MB = 1_000_000


def _bin(chrom: str, index: int, ratio: float, *, sample: str = "uuid-EMB1") -> dict[str, Any]:
    """The stored segment row of a 0.5-Mb QDNAseq bin, ``index`` bins into the chromosome."""
    start = index * MB // 2
    return {"sample_uuid": sample, "chr": chrom, "start": start + 1, "end": start + MB // 2, "value": ratio}


def test_bins_at_one_ratio_are_one_segment_across_a_filtered_gap() -> None:
    # Bins 0-3 at one ratio, 4-5 filtered (not stored), 6-7 at the same ratio: one segment.
    rows = [_bin("1", index, 0.01) for index in (0, 1, 2, 3, 6, 7)]
    assert join_segment_bins(rows) == [Segment("1", 1, 4 * MB, 0.01, 6)]


def test_a_change_of_ratio_or_chromosome_starts_a_new_segment() -> None:
    rows = [
        _bin("1", 0, 0.01),
        _bin("1", 1, 0.01),
        _bin("1", 2, -0.98),
        _bin("2", 0, -0.98),
    ]
    assert join_segment_bins(rows) == [
        Segment("1", 1, MB, 0.01, 2),
        Segment("1", MB + 1, 3 * MB // 2, -0.98, 1),
        Segment("2", 1, MB // 2, -0.98, 1),
    ]


@pytest.mark.parametrize(
    ("ratio", "copies"),
    [
        (0.0, 2.0),
        (-1.0, 1.0),
        (math.log2(1.5), 3.0),
        # A trisomy in 40 % of the cells: 2.4 copies on average, not a whole number.
        (math.log2(1.2), 2.4),
    ],
)
def test_the_copies_a_ratio_stands_for_against_two(ratio: float, copies: float) -> None:
    assert copies_for_ratio(ratio) == copies


@pytest.mark.asyncio
async def test_every_segment_is_listed_by_sample_then_in_karyotype_order(monkeypatch: pytest.MonkeyPatch) -> None:
    reads: list[dict[str, Any]] = []

    async def rows(assembly: str, **kwargs: Any) -> list[dict[str, Any]]:
        reads.append({"assembly": assembly, **kwargs})
        # As the store orders them, by chromosome name and start: the samples interleave, and
        # chromosome 10 comes before 2.
        return [
            _bin("1", 0, 0.0, sample="uuid-MOTHER"),
            _bin("1", 0, 0.02),
            _bin("10", 0, 0.58),
            _bin("10", 1, 0.58),
            _bin("2", 0, -0.01),
            _bin("X", 0, -1.0),
        ]

    monkeypatch.setattr(copy_number_segments, "fetch_interval_track_rows", rows)
    context = FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="FAM1",
        project_ids=["project-uuid"],
        sample_rows=[],
        sample_uuid_to_name={"uuid-EMB1": "EMB1", "uuid-MOTHER": "MOTHER"},
        sample_name_to_uuid={"EMB1": "uuid-EMB1", "MOTHER": "uuid-MOTHER"},
        affected_sample_names=[],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
    )

    result = await family_copy_number_segments(context)

    assert reads == [
        {
            "assembly": "GRCh38",
            "family_uuid": "family-uuid",
            "sample_uuids": ["uuid-EMB1", "uuid-MOTHER"],
            "track_type": "segments",
            "chromosomes": [],
            "source": QDNASEQ_SOURCE,
        }
    ]
    assert [
        (segment.sample_id, segment.chrom, segment.start, segment.end, segment.length, segment.log2_ratio, segment.copies, segment.bins)
        for segment in result.segments
    ] == [
        ("EMB1", "1", 1, MB // 2, MB // 2, 0.02, 2.03, 1),
        ("EMB1", "2", 1, MB // 2, MB // 2, -0.01, 1.99, 1),
        # Two 0.5-Mb bins, counted from 1 with both ends in: 1 Mb exactly.
        ("EMB1", "10", 1, MB, MB, 0.58, 2.99, 2),
        ("EMB1", "X", 1, MB // 2, MB // 2, -1.0, 1.0, 1),
        ("MOTHER", "1", 1, MB // 2, MB // 2, 0.0, 2.0, 1),
    ]


@pytest.mark.asyncio
async def test_a_family_without_an_assembly_lists_none_and_reads_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    async def rows(*_args: Any, **_kwargs: Any) -> list[dict[str, Any]]:
        raise AssertionError("the store is not read")

    monkeypatch.setattr(copy_number_segments, "fetch_interval_track_rows", rows)
    context = FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="FAM1",
        project_ids=[],
        sample_rows=[],
        sample_uuid_to_name={"uuid-EMB1": "EMB1"},
        sample_name_to_uuid={"EMB1": "uuid-EMB1"},
        affected_sample_names=[],
        assembly_id=None,
        assembly_name=None,
    )
    assert (await family_copy_number_segments(context)).segments == []
