"""The known CNV regions an SV's loss or gain matches, and how much of each it covers.

Synthetic regions only. The knowledgebase's ClinGen dosage scores and its recurrent regions
reach ``clinical_cnvs`` (``reference_parsers``); a loss matches a region of HI score 3 or a
recurrent one, a gain one of TS score 3 or a recurrent one (``sv_known_cnv_regions``).
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from backend.app.services.reference_parsers import parse_clinical_cnv_rows
from backend.app.services.sv_known_cnv_regions import (
    KnownCnvRegion,
    fetch_known_cnv_regions,
    known_cnv_region_overlaps,
)

_HEADER = "cnv_id\tsyndrome_name\tchromosome\tstart\tend\tcytoband\tsource\tsource_id\thi_score\tts_score"


def _parsed(*lines: str) -> list[dict[str, Any]]:
    return parse_clinical_cnv_rows("\n".join([_HEADER, *lines]), assembly_id="assembly-1")


def test_a_region_keeps_its_id_through_a_reload_that_leaves_its_place_and_name() -> None:
    line = "{0}\tREGION_A\tchr22\t100\t200\t22q11\tClinGen\tISCA-1\t{1}\t0".format
    first, second = _parsed(line("kb1", 3), line("kb2", 3))
    assert first["id"] != second["id"]
    # A new score is a change of the region, not another region.
    assert [row["id"] for row in _parsed(line("kb1", 2), line("kb2", 3))] == [first["id"], second["id"]]
    assert _parsed(line("kb1", 3).replace("200", "201"))[0]["id"] != first["id"]
    elsewhere = parse_clinical_cnv_rows("\n".join([_HEADER, line("kb1", 3)]), assembly_id="assembly-2")
    assert elsewhere[0]["id"] != first["id"]


def test_the_knowledgebase_dosage_scores_and_recurrent_regions_are_loaded() -> None:
    rows = _parsed(
        "kb1\tREGION_A\tchr7\t1000\t5000\t7q11.23\tClinGen;ClinGen recurrent CNV\tISCA-1\t3\t3",
        "kb2\tREGION_B\tchr1\t1000\t5000\t1p36.33\tClinGen\tISCA-2\t2\t0",
        "kb3\tREGION_C\tchr2\t1000\t5000\t2p25.3\tClinGen recurrent CNV\t\t\t",
        # Merged records that disagree give no score; a score ClinGen has not given is none.
        "kb4\tREGION_D\tchr3\t1000\t5000\t3p26.3\tClinGen\tISCA-4\t2;3\tNot yet evaluated",
    )
    assert [(row["hi_score"], row["ts_score"], row["recurrent"]) for row in rows] == [
        (3, 3, True),
        (2, 0, False),
        (None, None, True),
        (None, None, False),
    ]
    # Records that disagree are told apart from a region without a score.
    assert [(row["hi_disputed"], row["ts_disputed"]) for row in rows] == [(False, False)] * 3 + [(True, False)]


def test_a_bed_style_row_is_recurrent_where_its_source_says_so() -> None:
    rows = parse_clinical_cnv_rows(
        "chr7\t1000\t5000\tREGION_A\tClinGen recurrent CNV\nchr1\t1000\t5000\tREGION_B\tother\n",
        assembly_id="assembly-1",
    )
    assert [(row["recurrent"], row["hi_score"], row["ts_score"]) for row in rows] == [
        (True, None, None),
        (False, None, None),
    ]


def _region(
    label: str,
    start: int = 1_001,
    end: int = 2_000,
    *,
    chrom: str = "22",
    recurrent: bool = False,
    hi: int | None = None,
    ts: int | None = None,
) -> KnownCnvRegion:
    return KnownCnvRegion(
        id=label, label=label, chr=chrom, start=start, end=end, cytoband="22q11.21", recurrent=recurrent, hi_score=hi, ts_score=ts
    )


@pytest.mark.parametrize(
    ("region", "loss", "gain"),
    [
        (_region("HI3", hi=3), True, False),
        (_region("TS3", ts=3), False, True),
        (_region("RECURRENT", recurrent=True), True, True),
        # Emerging evidence, or none: not an established region.
        (_region("HI2_TS2", hi=2, ts=2), False, False),
        (_region("HI30", hi=30), False, False),
    ],
)
def test_a_loss_matches_an_hi_region_a_gain_a_ts_region_and_both_a_recurrent_one(
    region: KnownCnvRegion, loss: bool, gain: bool
) -> None:
    assert (region.matches("loss"), region.matches("gain")) == (loss, gain)


def test_each_match_states_how_much_of_the_region_the_sv_covers_the_most_covered_first() -> None:
    regions = [
        _region("PART", 1_001, 2_000, hi=3),
        _region("WHOLE", 1_201, 1_300, recurrent=True),
        _region("TS_ONLY", 1_001, 2_000, ts=3),
        _region("OTHER_CHROMOSOME", 1_001, 2_000, chrom="21", hi=3),
        _region("BEYOND", 5_001, 6_000, hi=3),
    ]
    overlaps = known_cnv_region_overlaps(chrom="chr22", start=1_101, end=1_350, change="loss", regions=regions)
    assert overlaps is not None
    assert [(region.label, region.covered) for region in overlaps] == [("WHOLE", 1.0), ("PART", 0.25)]
    assert overlaps[0].model_dump() == {
        "id": "WHOLE",
        "label": "WHOLE",
        "chr": "22",
        "start": 1_201,
        "end": 1_300,
        "cytoband": "22q11.21",
        "recurrent": True,
        "hi_score": None,
        "ts_score": None,
        "covered": 1.0,
    }


def test_a_region_the_sv_overhangs_is_covered_whole_and_one_bp_in_it_is_still_a_match() -> None:
    region = [_region("REGION", 1_001, 2_000, hi=3)]
    whole = known_cnv_region_overlaps(chrom="22", start=1, end=10_000, change="loss", regions=region)
    edge = known_cnv_region_overlaps(chrom="22", start=2_000, end=3_000, change="loss", regions=region)
    assert [r.covered for r in whole or []] == [1.0]
    assert [r.covered for r in edge or []] == [0.001]


def test_an_sv_that_changes_no_copy_matches_none_and_without_a_knowledgebase_there_is_no_answer() -> None:
    regions = [_region("RECURRENT", recurrent=True)]
    assert known_cnv_region_overlaps(chrom="22", start=1, end=5_000, change=None, regions=regions) == []
    assert known_cnv_region_overlaps(chrom="22", start=1, end=5_000, change="loss", regions=None) is None


class _Result:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def mappings(self) -> "_Result":
        return self

    def all(self) -> list[dict[str, Any]]:
        return self._rows


class _Session:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.params: list[dict[str, Any]] = []

    async def execute(self, _statement: Any, params: dict[str, Any]) -> _Result:
        self.params.append(params)
        return _Result(self.rows)


def test_the_knowledgebase_is_read_once_for_the_assembly_its_chromosomes_without_a_prefix() -> None:
    session = _Session(
        [
            {
                "id": "kb-1",
                "chr": "chr22",
                "start": 1_001,
                "end": 2_000,
                "label": "REGION",
                "cytoband": "22q11.21",
                "recurrent": True,
                "hi_score": 3,
                "ts_score": None,
                "hi_disputed": False,
                "ts_disputed": True,
            }
        ]
    )
    regions = asyncio.run(fetch_known_cnv_regions(session, assembly_id="assembly-1"))  # type: ignore[arg-type]
    assert regions == [
        KnownCnvRegion(
            id="kb-1", label="REGION", chr="22", start=1_001, end=2_000, cytoband="22q11.21", recurrent=True, hi_score=3, ts_score=None,
            ts_disputed=True,
        )
    ]
    assert session.params == [{"assembly_id": "assembly-1"}]


def test_an_assembly_without_a_knowledgebase_gives_no_regions_to_match_against() -> None:
    assert asyncio.run(fetch_known_cnv_regions(_Session([]), assembly_id="assembly-1")) is None  # type: ignore[arg-type]
    assert asyncio.run(fetch_known_cnv_regions(_Session([]), assembly_id=None)) is None  # type: ignore[arg-type]
