"""The depth per chromosome of the Sample QC (``services/chromosome_depth``): each chromosome's mean
depth against the median of the sample's autosomes, of its whole-genome analyses alone, and the
route that serves it.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from backend.app.routers import families_chromosome_depth
from backend.app.services.chromosome_depth import family_chromosome_depth, sample_chromosome_depth
from backend.app.services.family_metadata_context import FamilyMetadataContext

EVEN = {f"chr{number}": 30.0 for number in range(1, 23)}


def _context(*samples: tuple[str, dict[str, Any] | None]) -> FamilyMetadataContext:
    return FamilyMetadataContext(
        family_uuid="fam-uuid",
        family_id="FAM1",
        project_ids=[],
        sample_rows=[{"sample_id": sample_id, "sample_metadata": metadata} for sample_id, metadata in samples],
        sample_uuid_to_name={},
        sample_name_to_uuid={},
        affected_sample_names=[],
        assembly_id="asm",
        assembly_name="GRCh38",
    )


def _qc(**by_analysis: dict[str, float]) -> dict[str, Any]:
    return {
        "sequencing_qc": {
            analysis: {"depth": {"mean_depth_by_chromosome": depths}} for analysis, depths in by_analysis.items()
        }
    }


def test_each_chromosome_is_read_against_the_median_autosome() -> None:
    # A trisomy moves the mean of the autosomes, not their median.
    depth = sample_chromosome_depth(
        "PROBAND", "long_read_wgs", {**EVEN, "chr21": 45.0, "chrX": 15.0, "chrY": 6.6, "chrM": 9000.0, "chrUn_1": 80.0}
    )
    assert depth is not None
    assert depth.autosome_depth == 30.0
    ratios = {row.chromosome: row.ratio for row in depth.chromosomes}
    assert ratios == {**{str(number): 1.0 for number in range(1, 23)}, "21": 1.5, "X": 0.5, "Y": 0.22}
    # 1 to 22, X, Y: neither chrM nor another contig.
    assert list(ratios) == [*(str(number) for number in range(1, 23)), "X", "Y"]
    assert depth.chromosomes[20].mean_depth == 45.0


@pytest.mark.parametrize("depths", [{}, {"chrX": 15.0}, {"chr1": 0.0, "chr2": 0.0, "chrX": 3.0}])
def test_without_a_depth_on_the_autosomes_there_is_nothing_to_read_against(depths: dict[str, float]) -> None:
    assert sample_chromosome_depth("PROBAND", "long_read_wgs", depths) is None


def test_only_a_whole_genomes_depth_is_read() -> None:
    answer = family_chromosome_depth(
        _context(
            ("PROBAND", _qc(short_read_wgs=EVEN, long_read_wgs=EVEN, long_read_adaptive_sampling=EVEN)),
            ("MOTHER", _qc(long_read_wgs={"chrX": 3.0})),
            ("FATHER1", {"sequencing_qc": {"long_read_wgs": {"depth": {"mean_depth": 30.0}}, "short_read_wgs": {}}}),
            ("SIB", {}),
            ("AUNT", None),
        )
    )
    assert [(row.sample_id, row.analysis) for row in answer.samples] == [
        ("PROBAND", "long_read_wgs"),
        ("PROBAND", "short_read_wgs"),
    ]


def test_the_route_reads_the_family_the_caller_sees(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: dict[str, Any] = {}

    async def context(_session: Any, **kwargs: Any) -> FamilyMetadataContext:
        asked.update(kwargs)
        return _context(("PROBAND", _qc(long_read_wgs=EVEN)))

    monkeypatch.setattr(families_chromosome_depth, "build_family_metadata_context", context)
    answer = asyncio.run(
        families_chromosome_depth.get_family_chromosome_depth("FAM1", "p1", session=None, user="caller")  # type: ignore[arg-type]
    )
    assert asked == {"family_identifier": "FAM1", "user": "caller", "project_id": "p1"}
    assert [row.sample_id for row in answer.samples] == ["PROBAND"]
