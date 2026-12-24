"""Each embryo's gains and losses of more than 10 Mb beside its genetic result (REQ-PGT-015).

``pgt_copy_number.embryo_copy_number`` lists them from the calls CoGA stored of the embryo's QDNAseq
and WisecondorX segments, with the bounds they were made with. What matters here is that a list never
reads as more than it says: "none called" is not "not read", and neither is a normal karyotype. The
stores are faked; the real ones run in ``e2e/test_e2e_signed_pgt_analysis.py``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Any

import pytest

from backend.app.core.clickhouse import ClientGone
from backend.app.schemas.pgt import PgtCopyNumberOut
from backend.app.schemas.signed_record_base import Unavailable
from backend.app.services import pgt_copy_number
from backend.app.services.analysis_scope import WHOLE_FAMILY_SCOPE, AnalysisScope
from backend.app.services.clickhouse_variant_records import StructuralVariantCall, StructuralVariantRecord
from backend.app.services.cytoband_labels import CytobandSpan
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.tests._pgt_session_fakes import AnsweringSession

MB = 1_000_000
UUIDS = {name: f"00000000-0000-0000-0000-00000000000{number}" for number, name in enumerate(("EMB1", "EMB2", "FATHER1"))}
PROFILES = {
    "segment_calls.gain_log2": "pgt",
    "segment_calls.loss_log2": "provisional",
    "segment_calls.min_length_kb": "provisional",
}


def _kept(calls: int, **fields: Any) -> dict[str, Any]:
    return {
        "calls": calls,
        "karyotype": "XX",
        "unread_chromosomes": [],
        "gain_log2": 0.35,
        "loss_log2": -0.35,
        "min_length_kb": 10.0,
        "bound_profiles": PROFILES,
        **fields,
    }


def _call(
    chrom: str,
    start: int,
    end: int,
    ratio: float,
    *,
    source: str = "qdnaseq",
    expected: float = 0.0,
    samples: Sequence[str] = ("EMB1",),
) -> StructuralVariantRecord:
    """A stored gain or loss, as ``segment_calls`` makes it: ``ratio`` in the first of ``samples``,
    0.01 more in each next one."""
    sv_type = "DUP" if ratio > expected else "DEL"
    return StructuralVariantRecord(
        variant_key=hash((chrom, start, end, source)),
        variant_id=f"{chrom}-{start}-{end}-{sv_type}-{source}",
        chr=chrom,
        start=start,
        end=end,
        sv_type=sv_type,
        source=source,
        remote_chr=None,
        remote_start=None,
        remote_end=None,
        sv_len=None,
        filters=[],
        gene_symbols=[],
        annotations=[
            {"source": source, "sample": sample, "segment": {"log2_ratio": ratio + 0.01 * number, "expected_log2": expected}}
            for number, sample in enumerate(samples)
        ],
        calls=[StructuralVariantCall(sample=sample, gt="./1", qual=None, read_support=None, filter=None) for sample in samples],
    )


def _context(**fields: Any) -> FamilyMetadataContext:
    return FamilyMetadataContext(
        family_uuid="11111111-1111-1111-1111-111111111111",
        family_id="FAM_PGT",
        project_ids=["p1"],
        sample_rows=[
            {"sample_id": "EMB1", "role": "embryo", "sex": "und"},
            {"sample_id": "EMB2", "role": "embryo", "sex": "und"},
            {"sample_id": "FATHER1", "role": "father", "sex": "male"},
        ],
        sample_uuid_to_name={uuid: name for name, uuid in UUIDS.items()},
        sample_name_to_uuid=UUIDS,
        affected_sample_names=[],
        assembly_id="a1",
        assembly_name="GRCh38",
        **fields,
    )


def _read(
    monkeypatch: pytest.MonkeyPatch,
    *,
    kept: dict[tuple[str, str], dict[str, Any] | None],
    stored: Sequence[StructuralVariantRecord] = (),
    embryos: Sequence[str] = ("EMB1",),
    context: FamilyMetadataContext | None = None,
    seen: dict[str, Any] | None = None,
) -> PgtCopyNumberOut | Unavailable:
    """The copy number of ``embryos``: ``kept``, by sample and source, is what each one's calls were made
    with, and ``stored`` the family's structural variants."""
    asked = {} if seen is None else seen

    async def rows(context: FamilyMetadataContext, _filters: Any, *, call_sample_names: Sequence[str]) -> list[Any]:
        asked.update(scope=context.scope, samples=list(call_sample_names))
        return [record for record in stored if any(call.sample in call_sample_names for call in record.calls)]

    async def annotated(_context: Any, records: Sequence[Any]) -> list[Any]:
        asked["annotated"] = [record.variant_id for record in records]
        return list(records)

    async def bands(_session: Any, *, assembly_id: str, records: Sequence[Any]) -> dict[str, CytobandSpan]:
        return {
            record.variant_id: CytobandSpan(label=f"{record.chr}q11.2-{record.chr}q22.3", whole_chromosome=record.chr == "21")
            for record in records
            if record.chr != "4"
        }

    monkeypatch.setattr(pgt_copy_number, "_fetch_structural_variant_rows", rows)
    monkeypatch.setattr(pgt_copy_number, "_with_structural_annotations", annotated)
    monkeypatch.setattr(pgt_copy_number, "_fetch_structural_cytoband_map", bands)
    session = AnsweringSession(
        {
            "FROM sample_interval_track_sources": [
                {"sample_uuid": UUIDS[sample], "source": source, "record": record}
                for (sample, source), record in kept.items()
            ]
        }
    )
    return asyncio.run(
        pgt_copy_number.embryo_copy_number(session, context or _context(), embryos)  # type: ignore[arg-type]
    )


def _embryo(answer: PgtCopyNumberOut | Unavailable) -> Any:
    assert isinstance(answer, PgtCopyNumberOut)
    [embryo] = answer.embryos
    return embryo


def test_a_large_gain_is_listed_with_its_code_and_what_it_was_called_with(monkeypatch: pytest.MonkeyPatch) -> None:
    trisomy = _call("21", 14 * MB, 46 * MB, 0.58)
    answer = _read(monkeypatch, kept={("EMB1", "qdnaseq"): _kept(1)}, stored=[trisomy])
    assert isinstance(answer, PgtCopyNumberOut) and answer.longer_than == 10 * MB
    assert _embryo(answer).model_dump() == {
        "sample": "EMB1",
        "callers": [
            {
                "source": "qdnaseq",
                "gain_log2": 0.35,
                "loss_log2": -0.35,
                "min_length_kb": 10.0,
                "bound_profiles": PROFILES,
                "gain_mosaic_percent": 55,
                "loss_mosaic_percent": 43,
                "karyotype": "XX",
                "unread_chromosomes": [],
            }
        ],
        "changes": [
            {
                "chr": "21",
                "change": "gain",
                "calls": [
                    {
                        "source": "qdnaseq",
                        "start": 14 * MB,
                        "end": 46 * MB,
                        "log2_ratio": 0.58,
                        "expected_log2": 0.0,
                        "iscn": "seq[GRCh38] (21)x3",
                    }
                ],
            }
        ],
        "shorter_calls": 0,
    }


def test_only_a_change_of_more_than_10_mb_is_listed_and_the_others_are_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    # A gain of the whole of chr5 that was segmented in pieces is no listed change: the count tells that
    # there is more to look at. A change of exactly 10 Mb is not of more than 10 Mb.
    pieces = [_call("5", start * MB, (start + 9) * MB, 0.58) for start in (1, 11, 21)]
    at_the_limit, past_it = _call("7", MB, 11 * MB, -1.0), _call("8", MB, 11 * MB + 1, -1.0)
    seen: dict[str, Any] = {}
    embryo = _embryo(
        _read(
            monkeypatch,
            kept={("EMB1", "qdnaseq"): _kept(5)},
            stored=[*pieces, at_the_limit, past_it],
            seen=seen,
        )
    )
    assert [(change.chr, change.change) for change in embryo.changes] == [("8", "loss")]
    assert embryo.shorter_calls == 4
    # The annotation is read of the listed ones alone.
    assert seen["annotated"] == [past_it.variant_id]


def test_an_embryo_without_a_call_is_not_one_without_data(monkeypatch: pytest.MonkeyPatch) -> None:
    answer = _read(
        monkeypatch,
        kept={("EMB1", "qdnaseq"): _kept(0, unread_chromosomes=["16"])},
        embryos=["EMB1", "EMB2"],
    )
    assert isinstance(answer, PgtCopyNumberOut)
    none_called, no_data = answer.embryos
    assert (none_called.sample, none_called.changes, none_called.shorter_calls) == ("EMB1", [], 0)
    # What the calls could not see stands beside "none".
    assert [(caller.source, caller.unread_chromosomes) for caller in none_called.callers] == [("qdnaseq", ["16"])]
    assert (no_data.sample, no_data.callers, no_data.changes) == ("EMB2", [], [])


def test_two_callers_that_call_one_gain_are_one_change(monkeypatch: pytest.MonkeyPatch) -> None:
    # 32 Mb and 30 Mb inside it: one SV by the rule of 80 % of the longer. WisecondorX's own loss of
    # chr13 is a second change, and its gain within a third of chr21 a shorter call of its own.
    stored = [
        _call("21", 14 * MB, 46 * MB, 0.58),
        _call("21", 15 * MB, 45 * MB, 0.5, source="wisecondorx"),
        _call("13", 20 * MB, 60 * MB, -1.0, source="wisecondorx"),
        _call("21", 20 * MB, 29 * MB, 0.9, source="wisecondorx"),
    ]
    embryo = _embryo(
        _read(
            monkeypatch,
            kept={("EMB1", "wisecondorx"): _kept(3, karyotype=None), ("EMB1", "qdnaseq"): _kept(1)},
            stored=stored,
        )
    )
    assert [(change.chr, [call.source for call in change.calls]) for change in embryo.changes] == [
        ("13", ["wisecondorx"]),
        ("21", ["qdnaseq", "wisecondorx"]),
    ]
    assert embryo.shorter_calls == 1
    assert [caller.source for caller in embryo.callers] == ["qdnaseq", "wisecondorx"]


def test_a_gain_one_caller_calls_shorter_is_listed_with_the_longer_call(monkeypatch: pytest.MonkeyPatch) -> None:
    stored = [_call("3", MB, 12 * MB, 0.58), _call("3", MB, 11 * MB, 0.58, source="wisecondorx")]
    kept = {("EMB1", "qdnaseq"): _kept(1), ("EMB1", "wisecondorx"): _kept(1)}
    embryo = _embryo(_read(monkeypatch, kept=kept, stored=stored))
    [change] = embryo.changes
    assert [call.end - call.start for call in change.calls] == [10 * MB, 11 * MB]
    assert embryo.shorter_calls == 0


def test_a_gain_and_a_loss_and_one_callers_neighbours_stay_apart(monkeypatch: pytest.MonkeyPatch) -> None:
    stored = [
        _call("3", MB, 30 * MB, 0.58),
        _call("3", MB, 30 * MB, -0.6, source="wisecondorx"),
        _call("3", 2 * MB, 31 * MB, 0.9),
    ]
    kept = {("EMB1", "qdnaseq"): _kept(2), ("EMB1", "wisecondorx"): _kept(1)}
    embryo = _embryo(_read(monkeypatch, kept=kept, stored=stored))
    assert [[call.source for call in change.calls] for change in embryo.changes] == [
        ["qdnaseq"],
        ["wisecondorx"],
        ["qdnaseq"],
    ]


def test_each_embryo_shows_its_own_call_of_a_shared_segment(monkeypatch: pytest.MonkeyPatch) -> None:
    # An XY embryo with two X chromosomes reads 0 where one copy reads -1; the code reads each one's ratio.
    shared = _call("X", 3 * MB, 150 * MB, -0.02, expected=-1.0, samples=["EMB1", "EMB2", "FATHER1"])
    answer = _read(
        monkeypatch,
        kept={("EMB1", "qdnaseq"): _kept(1, karyotype="XY"), ("EMB2", "qdnaseq"): _kept(1, karyotype="XY")},
        stored=[shared],
        embryos=["EMB1", "EMB2"],
    )
    assert isinstance(answer, PgtCopyNumberOut)
    calls = [change.calls[0] for embryo in answer.embryos for change in embryo.changes]
    assert [(call.log2_ratio, call.expected_log2) for call in calls] == [(-0.02, -1.0), (-0.01, -1.0)]
    assert calls[0].iscn == "seq[GRCh38] Xq11.2q22.3(3000000_150000000)x2"
    assert [embryo.callers[0].karyotype for embryo in answer.embryos] == ["XY", "XY"]


def test_the_sex_chromosomes_are_listed_against_the_level_their_copies_read_at(monkeypatch: pytest.MonkeyPatch) -> None:
    # One X where two are expected (45,X), and two Y where one is. WisecondorX reads them against a
    # reference of the embryo's own sex, which does not say how many copies there are.
    lost_x = [_call("X", 3 * MB, 150 * MB, -1.0), _call("X", 3 * MB, 150 * MB, -0.9, source="wisecondorx")]
    gained_y = _call("Y", 3 * MB, 26 * MB, 0.0, expected=-1.0, samples=["EMB2"])
    kept = {
        ("EMB1", "qdnaseq"): _kept(1),
        ("EMB1", "wisecondorx"): _kept(1, karyotype=None),
        ("EMB2", "qdnaseq"): _kept(1, karyotype="XY"),
    }
    answer = _read(monkeypatch, kept=kept, stored=[*lost_x, gained_y], embryos=["EMB1", "EMB2"])
    assert isinstance(answer, PgtCopyNumberOut)
    listed = [
        (embryo.sample, change.chr, change.change, [call.iscn for call in change.calls])
        for embryo in answer.embryos
        for change in embryo.changes
    ]
    region = "seq[GRCh38] Xq11.2q22.3(3000000_150000000)"
    assert listed == [
        ("EMB1", "X", "loss", [f"{region}x1", region]),
        ("EMB2", "Y", "gain", ["seq[GRCh38] Yq11.2q22.3(3000000_26000000)x2"]),
    ]


def _findings(monkeypatch: pytest.MonkeyPatch, answer: PgtCopyNumberOut | Unavailable) -> dict[str, str] | None:
    async def read(*_args: Any) -> PgtCopyNumberOut | Unavailable:
        return answer

    monkeypatch.setattr(pgt_copy_number, "embryo_copy_number", read)
    return asyncio.run(
        pgt_copy_number.sex_chromosome_findings(AnsweringSession({}), _context(), list(UUIDS))  # type: ignore[arg-type]
    )


def test_the_sex_check_is_told_of_the_listed_changes_on_x_and_y_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    # EMB1 lost an X, which one caller calls longer than the other; EMB2 has a gain on X and one on Y, and
    # FATHER1 stands in for an embryo with a change on an autosome and one on X too short to be listed.
    stored = [
        _call("X", 3 * MB, 150 * MB, -1.0),
        _call("X", 3 * MB, 155 * MB, -0.9, source="wisecondorx"),
        _call("X", 1, 155 * MB, 0.0, expected=-1.0, samples=["EMB2"]),
        _call("Y", 3 * MB, 26 * MB, 0.0, expected=-1.0, samples=["EMB2"]),
        _call("21", 14 * MB, 46 * MB, 0.58, samples=["FATHER1"]),
        _call("X", 30 * MB, 39 * MB, -1.0, samples=["FATHER1"]),
    ]
    kept = {
        ("EMB1", "qdnaseq"): _kept(1),
        ("EMB1", "wisecondorx"): _kept(1, karyotype=None),
        ("EMB2", "qdnaseq"): _kept(2, karyotype="XY"),
        ("FATHER1", "qdnaseq"): _kept(2),
    }
    listed = _read(monkeypatch, kept=kept, stored=stored, embryos=list(UUIDS))
    judge = "judge its sex chromosomes on its tracks."
    assert _findings(monkeypatch, listed) == {
        "EMB1": f"Its copy-number calls hold a loss of 152.0 Mb on chrX; {judge}",
        "EMB2": f"Its copy-number calls hold a gain of 155.0 Mb on chrX and a gain of 23.0 Mb on chrY; {judge}",
    }


def test_calls_that_could_not_be_read_are_not_an_embryo_without_a_change(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _findings(monkeypatch, Unavailable(unavailable=pgt_copy_number.UNAVAILABLE)) is None


def test_a_change_without_named_bands_has_no_code(monkeypatch: pytest.MonkeyPatch) -> None:
    answer = _read(monkeypatch, kept={("EMB1", "qdnaseq"): _kept(1)}, stored=[_call("4", MB, 90 * MB, -1.0)])
    assert _embryo(answer).changes[0].calls[0].iscn is None


def test_another_callers_sv_is_no_segment_call(monkeypatch: pytest.MonkeyPatch) -> None:
    stored = [_call("9", MB, 90 * MB, -1.0, source="hificnv")]
    embryo = _embryo(_read(monkeypatch, kept={("EMB1", "qdnaseq"): _kept(0)}, stored=stored))
    assert (embryo.changes, embryo.shorter_calls) == ([], 0)


def test_the_calls_of_every_analysis_of_the_family_are_read(monkeypatch: pytest.MonkeyPatch) -> None:
    # Signed out for one analysis, a caller claimed by another one's package would read as "none".
    scope = AnalysisScope(analysis="pgt", left_out={"structural_variants": frozenset({"qdnaseq"})}, asked=True)
    seen: dict[str, Any] = {}
    answer = _read(
        monkeypatch,
        kept={("EMB1", "qdnaseq"): _kept(1)},
        stored=[_call("21", 14 * MB, 46 * MB, 0.58)],
        context=_context(scope=scope),
        seen=seen,
    )
    assert len(_embryo(answer).changes) == 1
    assert (seen["scope"], seen["samples"]) == (WHOLE_FAMILY_SCOPE, ["EMB1"])


@pytest.mark.parametrize(
    ("kept", "stored"),
    [
        # The family's structural variants were deleted after the import.
        ({("EMB1", "qdnaseq"): _kept(1)}, []),
        # Calls whose segments' record is gone.
        ({}, [_call("21", 14 * MB, 46 * MB, 0.58)]),
        # Segments that say nothing of the calls made of them.
        ({("EMB1", "qdnaseq"): None}, []),
    ],
)
def test_a_list_that_would_miss_calls_is_not_read(
    monkeypatch: pytest.MonkeyPatch, kept: dict[tuple[str, str], Any], stored: list[StructuralVariantRecord]
) -> None:
    answer = _read(monkeypatch, kept=kept, stored=stored)
    assert answer == Unavailable(unavailable="The embryos' copy-number calls could not be read.")


def test_a_failed_read_is_logged_without_its_values(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def fails(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("SELECT ... WHERE sample = 'EMB1-secret'")

    monkeypatch.setattr(pgt_copy_number, "_fetch_structural_variant_rows", fails)
    read = pgt_copy_number.embryo_copy_number
    answer = asyncio.run(read(AnsweringSession({}), _context(), ["EMB1"]))  # type: ignore[arg-type]
    assert isinstance(answer, Unavailable)
    assert "could not be read" in caplog.text and "secret" not in caplog.text


def test_a_reader_who_left_is_not_answered(monkeypatch: pytest.MonkeyPatch) -> None:
    async def gone(*_args: Any, **_kwargs: Any) -> Any:
        raise ClientGone

    monkeypatch.setattr(pgt_copy_number, "_fetch_structural_variant_rows", gone)
    with pytest.raises(ClientGone):
        asyncio.run(pgt_copy_number.embryo_copy_number(AnsweringSession({}), _context(), ["EMB1"]))  # type: ignore[arg-type]


def test_a_family_without_an_embryo_reads_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}
    answer = _read(monkeypatch, kept={}, embryos=[], seen=seen)
    assert answer == PgtCopyNumberOut(longer_than=10 * MB, embryos=[]) and not seen


@pytest.mark.parametrize(
    ("bound", "percent"),
    # log2(3 / 2) is a gain in every cell and -1 a loss in every cell: past them, no share is called.
    [(0.35, 55), (-0.35, 43), (0.23, 35), (-0.28, 35), (0.58, 99), (0.6, None), (-1.0, 100), (-1.1, None)],
)
def test_the_share_of_mosaic_cells_is_calculated_from_the_bound(bound: float, percent: int | None) -> None:
    assert pgt_copy_number.mosaic_percent(bound) == percent
