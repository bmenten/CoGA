"""The PGT analysis the family page shows and a sign-out freezes (REQ-PGT-005).

``pgt_analysis.family_pgt_analysis`` reads the family's ROI, inheritance model and members,
the haplotype blocks over the ROI and 1 Mb on each side as the haplotype endpoint serves
them, and each child's phasing QC over that same window as the ROI marker review counts it,
the markers left and right of the ROI apart; it calls the
embryos (``pgt_embryo_calls``) and names its inputs. The reads are stubbed here; the real
ones run in ``e2e/test_e2e_signed_pgt_analysis.py``.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

import pytest

from backend.app.schemas import (
    FamilyIndicationOut,
    FamilyRegionOfInterestOut,
    HaplotypeResponse,
    PgtAnalysisOut,
    PhasedMarker,
    PhasedMarkerResponse,
    PhasedMarkerSample,
    PhasedSampleQc,
)
from backend.app.schemas.pgt import PgtIndicationOut
from backend.app.schemas.tracks import HaplotypeSegment
from backend.app.services import pgt_analysis, phased_marker_service
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.tests._pgt_session_fakes import AnsweringSession, indication_answers


MEMBERS = [
    {"sample_id": "E_RISK", "role": "embryo", "sex": "female", "clinical_status": "unknown",
     "carrier_status": "unknown", "carrier_type": None},
    {"sample_id": "FATHER", "role": "father", "sex": "male", "clinical_status": "affected",
     "carrier_status": "unknown", "carrier_type": None},
    {"sample_id": "E_CLEAR", "role": "embryo", "sex": "und", "clinical_status": "unknown",
     "carrier_status": "unknown", "carrier_type": None},
    {"sample_id": "MOTHER", "role": "mother", "sex": "female", "clinical_status": "unaffected",
     "carrier_status": "unknown", "carrier_type": None},
    {"sample_id": "INDEX", "role": "proband", "sex": "female", "clinical_status": "affected",
     "carrier_status": "unknown", "carrier_type": None},
]

ROI = {"roi_query": "GENE1", "roi_label": "GENE1", "roi_source": "gene", "roi_chr": "7", "roi_start": 30_500_000,
       "roi_end": 30_600_000}


def _context(**overrides: Any) -> FamilyMetadataContext:
    values: dict[str, Any] = {
        "family_uuid": "11111111-1111-1111-1111-111111111111",
        "family_id": "FAM_PGT",
        "project_ids": ["p1"],
        "sample_rows": MEMBERS,
        "sample_uuid_to_name": {f"u-{row['sample_id']}": row["sample_id"] for row in MEMBERS},
        "sample_name_to_uuid": {row["sample_id"]: f"u-{row['sample_id']}" for row in MEMBERS},
        "affected_sample_names": ["FATHER", "INDEX"],
        "assembly_id": "a1",
        "assembly_name": "GRCh38",
        "phase_corrections": [
            {"parent": "FATHER", "side": "father", "chr": "7", "position": 30_400_000, "end": 30_450_000,
             "children_switching": 3, "children": 3},
            {"parent": "MOTHER", "side": "mother", "chr": "7", "position": 60_000_000, "end": 60_100_000,
             "children_switching": 3, "children": 3},
        ],
    }
    values.update(overrides)
    return FamilyMetadataContext(**values)


def _block(hap1: str, hap2: str, lineage: tuple[str, str] = ("paternal", "maternal"), start: int = 29_000_000,
           end: int = 32_000_000) -> dict[str, Any]:
    return {"chr": "7", "start": start, "end": end, "hap1": hap1, "hap2": hap2, "ps": None,
            "hap1_lineage": lineage[0], "hap2_lineage": lineage[1], "hemizygous_in_males": False}


def _haplotypes(order: str = "as stored") -> HaplotypeResponse:
    samples = [
        {"sample": "E_CLEAR", "parent_side": None, "parent_role": None, "parents": [], "mothers_family": False, "open_sides": [], "parents_related": None, "has_blocks": True, "segments": [_block("0", "1")]},
        {"sample": "E_RISK", "parent_side": None, "parent_role": None, "parents": [], "mothers_family": False, "open_sides": [], "parents_related": None, "has_blocks": True, "segments": [
            _block("1", "1", end=30_550_000),
            _block("1", "0", start=30_550_000),
        ]},
        {"sample": "FATHER", "parent_side": "paternal", "parent_role": None, "parents": [], "mothers_family": False, "open_sides": [], "parents_related": None, "has_blocks": True, "segments": [_block("0", "1", ("paternal", "paternal"))]},
        {"sample": "INDEX", "parent_side": None, "parent_role": None, "parents": [], "mothers_family": False, "open_sides": [], "parents_related": None, "has_blocks": True, "segments": [_block("1", "0")]},
        {"sample": "MOTHER", "parent_side": "maternal", "parent_role": None, "parents": [], "mothers_family": True, "open_sides": [], "parents_related": None, "has_blocks": True, "segments": [_block("0", "1", ("maternal", "maternal"))]},
    ]
    if order == "reversed":
        samples = [{**sample, "segments": list(reversed(sample["segments"]))} for sample in samples]
    return HaplotypeResponse.model_validate({"chr": "7", "start": 29_500_000, "end": 31_600_000, "samples": samples})


def _markers(*, truncated: bool = False) -> PhasedMarkerResponse:
    if truncated:
        return PhasedMarkerResponse(chr="7", start=29_500_000, end=31_600_000, truncated=True, covered=[1, 2])
    return PhasedMarkerResponse(
        chr="7",
        start=29_500_000,
        end=31_600_000,
        samples=[
            PhasedMarkerSample(sample="FATHER", reference=True),
            PhasedMarkerSample(
                sample="E_RISK",
                # One paternal marker left of the ROI, one inside it, one right of it.
                markers=[
                    PhasedMarker(pos=30_400_000, hap1=1, hap2=None),
                    PhasedMarker(pos=30_510_000, hap1=1, hap2=0),
                    PhasedMarker(pos=30_700_000, hap1=1, hap2=None),
                ],
                qc=PhasedSampleQc(informative_sites=40, mendel_errors=1, mendel_rate=0.025),
            ),
            PhasedMarkerSample(
                sample="E_CLEAR",
                # One marker of each parent, inside the ROI.
                markers=[PhasedMarker(pos=30_510_000, hap1=0, hap2=1)],
                qc=PhasedSampleQc(informative_sites=38, mendel_errors=0, mendel_rate=0.0),
            ),
            PhasedMarkerSample(
                sample="INDEX",
                markers=[PhasedMarker(pos=30_510_000, hap1=1, hap2=0)],
                qc=PhasedSampleQc(informative_sites=39),
            ),
        ],
    )


SOURCES = [
    {"sample": "MOTHER", "source": "glimpse2", "filename": "family.vcf.gz", "row_count": 12,
     "uploaded_at": datetime(2026, 10, 1, 9, 0, tzinfo=timezone.utc)},
    {"sample": "E_RISK", "source": "glimpse2", "filename": "family.vcf.gz", "row_count": 30,
     "uploaded_at": datetime(2026, 10, 1, 9, 0, tzinfo=timezone.utc)},
    # A sample that is no longer a member of the family is not an input of its calls.
    {"sample": "REMOVED", "source": "glimpse2", "filename": "family.vcf.gz", "row_count": 9, "uploaded_at": None},
]


def _patch_reads(monkeypatch, *, haplotypes: HaplotypeResponse | None = None, markers: PhasedMarkerResponse | None = None) -> dict[str, Any]:
    asked: dict[str, Any] = {}

    async def _haplotype_read(session, *, context, chr, start=None, end=None):
        asked["haplotypes"] = (chr, start, end)
        return haplotypes if haplotypes is not None else _haplotypes()

    async def _marker_read(context, *, chr, start, end):
        asked["markers"] = (chr, start, end)
        return markers if markers is not None else _markers()

    monkeypatch.setattr(pgt_analysis, "get_family_haplotypes_response", _haplotype_read)
    monkeypatch.setattr(pgt_analysis, "get_family_phased_markers_response", _marker_read)
    # The blocks were built for the family's pedigree as it is: test_outdated_haplotype_blocks.py
    # covers blocks built for another.
    monkeypatch.setattr(pgt_analysis, "blocks_outdated", lambda context, rows: False)
    return asked


def _session(
    roi: dict[str, Any] | None = ROI, model: str | None = "AD", members: list[dict[str, Any]] = MEMBERS
) -> AnsweringSession:
    """The family's indication: its ``roi``, its ``model`` and its ``members``' statuses."""
    return AnsweringSession(
        {**indication_answers(roi, model=model, members=members), "FROM sample_interval_track_sources": SOURCES}
    )


def _only(out: PgtAnalysisOut) -> PgtIndicationOut:
    """The analysis at the family's one indication."""
    [indication] = out.indications
    return indication


def test_each_embryo_is_called_at_the_roi_from_the_blocks_the_haplotype_view_reads(monkeypatch) -> None:
    asked = _patch_reads(monkeypatch)
    out = asyncio.run(pgt_analysis.family_pgt_analysis(_session(), _context()))
    at = _only(out)

    # The blocks and the QC are read over the same window: the ROI and 1 Mb on each side.
    assert asked["haplotypes"] == ("7", 29_500_000, 31_600_000)
    assert asked["markers"] == ("7", 29_500_000, 31_600_000)
    assert (at.position, at.label) == (1, "GENE1")
    assert at.region_of_interest is not None and at.region_of_interest.label == "GENE1"
    assert (at.window.chrom, at.window.start, at.window.end) == ("7", 29_500_000, 31_600_000)
    assert at.inheritance_model == "AD"
    # The affected father and index share paternal homolog 1: the dominant haplotype.
    assert at.disease_haplotype_resolved is True
    assert [(h.origin, h.homolog, h.kind) for h in at.disease_haplotypes] == [("paternal", "1", "dominant")]

    risk, clear = at.embryos[1], at.embryos[0]
    assert [embryo.sample for embryo in at.embryos] == ["E_CLEAR", "E_RISK"]
    assert (risk.call, risk.roi_not_covered, risk.sex_dependent) == ("affected_or_at_risk", False, None)
    assert (clear.call, clear.sex) == ("unaffected_non_carrier", "und")
    # What the call rests on: the homologs carried at the ROI and the crossover inside it.
    assert [(h.origin, h.homolog, h.start, h.end) for h in risk.inherited] == [
        ("maternal", "1", 29_000_000, 30_550_000),
        ("paternal", "1", 29_000_000, 30_550_000),
        ("maternal", "0", 30_550_000, 32_000_000),
        ("paternal", "1", 30_550_000, 32_000_000),
    ]
    assert risk.recombinations == [30_550_000] and clear.recombinations == []
    # The phasing QC the ROI marker review shows for each embryo.
    assert risk.qc is not None and (risk.qc.informative_sites, risk.qc.mendel_errors, risk.qc.mendel_rate) == (40, 1, 0.025)
    assert (risk.qc.paternal_markers, risk.qc.maternal_markers) == (3, 1)
    # Left and right of the ROI apart; a marker inside the ROI is on neither flank.
    assert (
        risk.qc.paternal_markers_left,
        risk.qc.paternal_markers_right,
        risk.qc.maternal_markers_left,
        risk.qc.maternal_markers_right,
    ) == (1, 1, 0, 0)
    assert clear.qc is not None and (clear.qc.paternal_markers, clear.qc.maternal_markers) == (1, 1)
    # The father's phase correction next to the ROI; the mother's far away is not named.
    assert [(c.parent, c.position) for c in at.phase_corrections] == [("FATHER", 30_400_000)]
    # The members as the inference read them, and the inputs.
    assert [member.sample for member in at.members] == ["E_CLEAR", "E_RISK", "FATHER", "INDEX", "MOTHER"]
    assert at.members[2].affected is True and at.members[2].role == "father"
    assert [(s.sample, s.filename, s.blocks, s.loaded_at) for s in out.inputs.haplotype_sources] == [
        ("E_RISK", "family.vcf.gz", 30, "2026-10-01T09:00:00+00:00"),
        ("MOTHER", "family.vcf.gz", 12, "2026-10-01T09:00:00+00:00"),
    ]
    assert at.blocks_read == 6 and len(at.blocks_digest or "") == 64
    assert at.markers_truncated is False
    assert (out.rules.window_flank, out.rules.recombination_flank, out.rules.phase_switch_uncertainty) == (
        1_000_000, 250_000, 2_000_000)
    # With one indication, each embryo's combined call is its call there.
    assert [(c.sample, c.sex, c.call, c.indications) for c in out.combined] == [
        ("E_CLEAR", "und", "unaffected_non_carrier", [1]),
        ("E_RISK", "female", "affected_or_at_risk", [1]),
    ]


def _verdict(embryo) -> tuple[str, list[str], list[tuple[str, float, float, str | None]]]:
    verdict = embryo.qc_verdict
    return (
        verdict.status,
        verdict.sides,
        [(finding.measure, finding.value, finding.threshold, finding.flank) for finding in verdict.findings],
    )


def test_each_embryo_gets_its_qc_verdict_checked_on_the_side_its_call_reads(monkeypatch) -> None:
    _patch_reads(monkeypatch)
    out = asyncio.run(pgt_analysis.family_pgt_analysis(_session(), _context()))
    at = _only(out)

    clear, risk = at.embryos
    # The dominant haplotype is the father's: his side is checked, the mother's is not.
    assert _verdict(risk) == (
        "warning",
        ["paternal"],
        [
            ("informative_sites", 40, 50, None),
            ("mendel_rate", 0.025, 0.02, None),
            ("paternal_markers", 1, 6, "left"),
            ("paternal_markers", 1, 6, "right"),
        ],
    )
    assert _verdict(clear) == (
        "warning",
        ["paternal"],
        [("informative_sites", 38, 50, None), ("paternal_markers", 0, 6, "left"), ("paternal_markers", 0, 6, "right")],
    )
    # The call stands: a warning beside it, never a change to it.
    assert (risk.call, clear.call) == ("affected_or_at_risk", "unaffected_non_carrier")
    # The thresholds in force travel with the analysis.
    assert out.rules.qc_thresholds.model_dump() == {
        "min_informative_sites": 50,
        "max_mendel_rate": 0.02,
        "min_markers_per_flank": 6,
        "max_marker_discordance": 0.1,
        "min_discordance_markers": 20,
    }



def _interleaved(*, paternal: bool, maternal: bool, count: int = 40) -> list[PhasedMarker]:
    """Markers over the window whose homolog alternates on the sides given (both of that
    parent's homologs, as imputation reads an embryo that carries both) and stays 1 on the
    others."""
    return [
        PhasedMarker(
            pos=29_600_000 + index * 40_000,
            hap1=index % 2 if paternal else 1,
            hap2=index % 2 if maternal else 1,
        )
        for index in range(count)
    ]


def test_markers_mixing_both_homologs_of_the_parent_the_call_reads_leave_the_embryo_uncalled(
    monkeypatch,
) -> None:
    markers = _markers()
    risk = markers.samples[1]
    risk.markers = _interleaved(paternal=True, maternal=False)
    _patch_reads(monkeypatch, markers=markers)
    out = asyncio.run(pgt_analysis.family_pgt_analysis(_session(), _context()))
    at = _only(out)

    risk_out = at.embryos[1]
    assert risk_out.sample == "E_RISK"
    # Its blocks read the father's risk homolog, but its markers carry both of his homologs:
    # it may carry both, which the blocks cannot show, so no call is made.
    assert (risk_out.call, risk_out.mixed_homologs) == ("uninformative", ["paternal"])
    assert risk_out.qc.paternal_discordance == pytest.approx(19 / 40)
    assert risk_out.qc.maternal_discordance == 0.0
    # What the blocks read is still served, for the analyst to see.
    assert ("paternal", "1") in [(h.origin, h.homolog) for h in risk_out.inherited]


def test_markers_mixing_both_homologs_of_a_parent_the_call_does_not_read_leave_the_call(
    monkeypatch,
) -> None:
    markers = _markers()
    risk = markers.samples[1]
    risk.markers = _interleaved(paternal=False, maternal=True)
    _patch_reads(monkeypatch, markers=markers)
    out = asyncio.run(pgt_analysis.family_pgt_analysis(_session(), _context()))
    at = _only(out)

    risk_out = at.embryos[1]
    # A dominant paternal haplotype: the mother's side is not read, so it does not gate the call.
    assert (risk_out.call, risk_out.mixed_homologs) == ("affected_or_at_risk", [])
    assert risk_out.qc.maternal_discordance == pytest.approx(19 / 40)


def test_markers_near_the_roi_off_the_block_the_call_reads_leave_the_embryo_uncalled(monkeypatch) -> None:
    # E_RISK's blocks read the father's homolog 1 across the ROI; its markers within 250 kb of
    # the ROI name his homolog 0, one homolog throughout (so they do not mix both). Markers
    # further out are not compared with the block.
    markers = _markers()
    risk = markers.samples[1]
    risk.markers = [PhasedMarker(pos=30_260_000 + index * 10_000, hap1=0, hap2=None) for index in range(55)] + [
        PhasedMarker(pos=29_600_000, hap1=1, hap2=None)
    ]
    _patch_reads(monkeypatch, markers=markers)
    out = asyncio.run(pgt_analysis.family_pgt_analysis(_session(), _context()))
    risk_out = _only(out).embryos[1]

    assert risk_out.sample == "E_RISK"
    assert (risk_out.call, risk_out.markers_off_block, risk_out.mixed_homologs) == (
        "uninformative",
        ["paternal"],
        [],
    )
    assert (risk_out.qc.paternal_block_markers, risk_out.qc.paternal_block_discordance) == (55, 1.0)
    assert risk_out.qc.maternal_block_markers == 0
    # What the blocks read is still served, for the analyst to see.
    assert ("paternal", "1") in [(h.origin, h.homolog) for h in risk_out.inherited]


def test_markers_off_the_block_on_a_side_the_call_does_not_read_leave_the_call(monkeypatch) -> None:
    markers = _markers()
    risk = markers.samples[1]
    risk.markers = [PhasedMarker(pos=30_260_000 + index * 10_000, hap1=1, hap2=1) for index in range(55)]
    _patch_reads(monkeypatch, markers=markers)
    out = asyncio.run(pgt_analysis.family_pgt_analysis(_session(), _context()))
    risk_out = _only(out).embryos[1]

    # Its block reads the mother's homolog 1 left of 30.55 Mb and 0 from there; the dominant
    # paternal call does not read her side.
    assert risk_out.qc.maternal_block_discordance > 0.10
    assert (risk_out.call, risk_out.markers_off_block) == ("affected_or_at_risk", [])


def _with_markers(sample: str, markers: list[PhasedMarker]) -> PhasedMarkerResponse:
    """The window's markers, those of ``sample`` as given."""
    response = _markers()
    [entry] = [entry for entry in response.samples if entry.sample == sample]
    entry.markers = markers
    return response


@pytest.mark.parametrize("sites", [0, 40], ids=["no site counted", "sites counted"])
def test_an_embryo_without_a_marker_on_the_side_the_call_reads_is_not_called(monkeypatch, sites: int) -> None:
    # Its block reads the father's risk homolog, but no marker of his was counted at the ROI or
    # its flanks: the other gates have nothing to judge, so nothing bears the block out.
    markers = _with_markers("E_RISK", [PhasedMarker(pos=30_510_000, hap1=None, hap2=0)] if sites else [])
    markers.samples[1].qc = PhasedSampleQc(informative_sites=sites)
    _patch_reads(monkeypatch, markers=markers)
    out = asyncio.run(pgt_analysis.family_pgt_analysis(_session(), _context()))
    clear, risk = _only(out).embryos

    assert (risk.sample, risk.call, risk.sides_without_markers) == ("E_RISK", "uninformative", ["paternal"])
    assert (risk.mixed_homologs, risk.markers_off_block, risk.roi_not_covered) == ([], [], False)
    # What the blocks read is still served, for the analyst to see.
    assert ("paternal", "1") in [(h.origin, h.homolog) for h in risk.inherited]
    # One marker is below the thresholds: that call stands, with its warning.
    assert (clear.call, clear.sides_without_markers) == ("unaffected_non_carrier", [])
    assert clear.qc_verdict is not None and clear.qc_verdict.status == "warning"
    assert [(c.sample, c.call) for c in out.combined] == [
        ("E_CLEAR", "unaffected_non_carrier"),
        ("E_RISK", "uninformative"),
    ]


def test_an_embryo_without_markers_on_a_side_the_call_does_not_read_is_called(monkeypatch) -> None:
    # The dominant haplotype is the father's: no marker of the mother's was counted.
    _patch_reads(monkeypatch, markers=_with_markers("E_RISK", [PhasedMarker(pos=30_510_000, hap1=1, hap2=None)]))
    risk = _only(asyncio.run(pgt_analysis.family_pgt_analysis(_session(), _context()))).embryos[1]

    assert risk.qc is not None and risk.qc.maternal_markers == 0
    assert (risk.call, risk.sides_without_markers) == ("affected_or_at_risk", [])


def test_an_embryo_without_blocks_is_uninformative_for_its_missing_data_not_for_its_markers(monkeypatch) -> None:
    # An embryo the phased file does not hold: no block, and no marker.
    haplotypes = _haplotypes()
    haplotypes.samples[1].segments = []
    _patch_reads(monkeypatch, haplotypes=haplotypes, markers=_with_markers("E_RISK", []))
    risk = _only(asyncio.run(pgt_analysis.family_pgt_analysis(_session(), _context()))).embryos[1]

    assert (risk.sample, risk.call, risk.roi_not_covered) == ("E_RISK", "uninformative", True)
    assert risk.sides_without_markers == []


# --- The members the disease haplotype is read from ----------------------------------------


def test_a_reference_member_off_its_block_near_the_roi_withholds_the_disease_haplotype(monkeypatch) -> None:
    # The index's block reads the father's homolog 1 across the ROI, which with his own makes
    # it the dominant haplotype; her markers within 250 kb of the ROI name his homolog 0. The
    # haplotype may be read from the wrong homolog: none is resolved, and no embryo is called.
    off = [PhasedMarker(pos=30_260_000 + index * 10_000, hap1=0, hap2=None) for index in range(55)]
    _patch_reads(monkeypatch, markers=_with_markers("INDEX", off))
    out = asyncio.run(pgt_analysis.family_pgt_analysis(_session(), _context()))
    at = _only(out)

    assert (at.disease_haplotype_resolved, at.disease_haplotypes) == (False, [])
    [gated] = at.gated_members
    assert (gated.sample, gated.markers_off_block, gated.mixed_homologs) == ("INDEX", ["paternal"], [])
    assert (gated.qc.paternal_block_markers, gated.qc.paternal_block_discordance) == (55, 1.0)
    # Uninformative for the disease haplotype, not for the embryos' own data.
    assert [(embryo.sample, embryo.call, embryo.roi_not_covered) for embryo in at.embryos] == [
        ("E_CLEAR", "uninformative", False),
        ("E_RISK", "uninformative", False),
    ]
    assert [(c.sample, c.call) for c in out.combined] == [("E_CLEAR", "uninformative"), ("E_RISK", "uninformative")]


def test_a_reference_member_mixing_both_homologs_withholds_the_disease_haplotype(monkeypatch) -> None:
    _patch_reads(monkeypatch, markers=_with_markers("INDEX", _interleaved(paternal=True, maternal=False)))
    at = _only(asyncio.run(pgt_analysis.family_pgt_analysis(_session(), _context())))

    assert at.disease_haplotype_resolved is False
    assert [(gated.sample, gated.mixed_homologs) for gated in at.gated_members] == [("INDEX", ["paternal"])]
    assert {embryo.call for embryo in at.embryos} == {"uninformative"}


@pytest.mark.parametrize(
    ("markers", "gate"),
    [
        (_interleaved(paternal=False, maternal=True), "mixed_homologs"),
        ([PhasedMarker(pos=30_510_000, hap1=1, hap2=None)], "sides_without_markers"),
    ],
    ids=["mixing her mother's homologs", "none of her mother's"],
)
def test_a_reference_member_s_markers_on_the_side_of_no_disease_haplotype_withhold_it_too(monkeypatch, markers, gate) -> None:
    # The dominant haplotype is the father's, but a homolog of the mother's read wrongly in the index
    # may hide one of hers (the owner's decision of 2026-12-23).
    _patch_reads(monkeypatch, markers=_with_markers("INDEX", markers))
    at = _only(asyncio.run(pgt_analysis.family_pgt_analysis(_session(), _context())))

    # The father has no phasing QC of his own and is not judged.
    assert [(gated.sample, getattr(gated, gate)) for gated in at.gated_members] == [("INDEX", ["maternal"])]
    assert at.disease_haplotype_resolved is False
    assert {embryo.call for embryo in at.embryos} == {"uninformative"}


def test_a_reference_member_without_a_marker_on_the_side_it_is_read_on_withholds_the_disease_haplotype(
    monkeypatch,
) -> None:
    _patch_reads(monkeypatch, markers=_with_markers("INDEX", [PhasedMarker(pos=30_510_000, hap1=None, hap2=0)]))
    at = _only(asyncio.run(pgt_analysis.family_pgt_analysis(_session(), _context())))

    assert at.disease_haplotype_resolved is False
    assert [(gated.sample, gated.sides_without_markers) for gated in at.gated_members] == [("INDEX", ["paternal"])]
    assert {embryo.call for embryo in at.embryos} == {"uninformative"}


def test_an_affected_child_read_wrongly_on_one_side_hides_no_disease_haplotype_there(monkeypatch) -> None:
    # Two affected children, their parents' statuses not recorded: both have the father's homolog 1, but
    # the sibling's block near the ROI names his other one, so the two seem to share the mother's 0 alone.
    # Read from that, an embryo with the disease haplotype and her other homolog would read unaffected.
    members = [{**member, "clinical_status": "unknown"} if member["sample_id"] == "FATHER" else member for member in MEMBERS]
    members.append({**MEMBERS[-1], "sample_id": "SIBLING", "role": "sibling"})
    haplotypes = _haplotypes()
    haplotypes.samples.append(
        haplotypes.samples[3].model_copy(update={"sample": "SIBLING", "segments": [HaplotypeSegment(**_block("0", "0"))]})
    )
    off = [PhasedMarker(pos=30_260_000 + index * 10_000, hap1=1, hap2=0) for index in range(55)]
    markers = _markers()
    markers.samples.append(PhasedMarkerSample(sample="SIBLING", markers=off, qc=PhasedSampleQc(informative_sites=55)))
    _patch_reads(monkeypatch, haplotypes=haplotypes, markers=markers)
    at = _only(
        asyncio.run(pgt_analysis.family_pgt_analysis(_session(members=members), _context(sample_rows=members)))
    )

    assert [(gated.sample, gated.markers_off_block) for gated in at.gated_members] == [("SIBLING", ["paternal"])]
    assert at.disease_haplotypes == []
    assert {embryo.call for embryo in at.embryos} == {"uninformative"}


def test_an_affected_member_without_blocks_does_not_withhold_the_disease_haplotype(monkeypatch) -> None:
    # An affected sibling the phased file does not hold: no block, so the disease haplotype is
    # not read from it, and its having no marker says nothing about the haplotype.
    sibling = {**MEMBERS[-1], "sample_id": "SIBLING", "role": "sibling"}
    haplotypes = _haplotypes()
    haplotypes.samples.append(haplotypes.samples[0].model_copy(update={"sample": "SIBLING", "has_blocks": False, "segments": []}))
    markers = _markers()
    markers.samples.append(PhasedMarkerSample(sample="SIBLING", qc=PhasedSampleQc()))
    _patch_reads(monkeypatch, haplotypes=haplotypes, markers=markers)
    members = [*MEMBERS, sibling]
    at = _only(
        asyncio.run(pgt_analysis.family_pgt_analysis(_session(members=members), _context(sample_rows=members)))
    )

    assert at.gated_members == []
    assert [embryo.call for embryo in at.embryos] == ["unaffected_non_carrier", "affected_or_at_risk"]


def test_the_pipelines_reading_stands_beside_calls_that_do_not_read_it(monkeypatch) -> None:
    _patch_reads(monkeypatch)
    without = asyncio.run(pgt_analysis.family_pgt_analysis(_session(), _context()))
    assert without.pipeline_reading is None

    # The pipeline names the haplotype CoGA finds clear the affected one: shown, and no call moves.
    reading = {
        "parent": "FATHER",
        "haplotypes": [{"haplotype": "H1", "affected": 400, "normal": 0}, {"haplotype": "H2", "affected": 0, "normal": None}],
        "conclusion": "FATHER: H1 is affected haplotype.",
    }
    stored = {"pipeline_haplotype_origin": {**reading, "files": {"haplotype_conclusion": "FATHER_haplotype_conclusion.txt"}}}
    out = asyncio.run(pgt_analysis.family_pgt_analysis(_session(), _context(family_metadata=stored)))
    assert out.pipeline_reading is not None and out.pipeline_reading.model_dump() == reading
    assert out.model_copy(update={"pipeline_reading": None}) == without


def test_an_embryo_whose_qc_meets_every_threshold_passes(monkeypatch) -> None:
    markers = _markers()
    risk = markers.samples[1]
    risk.qc = PhasedSampleQc(informative_sites=60, mendel_errors=1, mendel_rate=1 / 60)
    # Six paternal markers on each flank of the ROI.
    risk.markers = [
        PhasedMarker(pos=position + index, hap1=1, hap2=None)
        for position in (30_400_000, 30_700_000)
        for index in range(6)
    ]
    _patch_reads(monkeypatch, markers=markers)
    out = asyncio.run(pgt_analysis.family_pgt_analysis(_session(), _context()))
    at = _only(out)

    assert at.embryos[1].sample == "E_RISK"
    assert _verdict(at.embryos[1]) == ("pass", ["paternal"], [])


def test_a_qc_not_counted_at_the_roi_reads_as_not_counted_never_as_a_pass(monkeypatch) -> None:
    _patch_reads(monkeypatch, markers=_markers(truncated=True))
    out = asyncio.run(pgt_analysis.family_pgt_analysis(_session(), _context()))
    at = _only(out)
    assert [_verdict(embryo) for embryo in at.embryos] == [
        ("not_counted", ["paternal"], []),
        ("not_counted", ["paternal"], []),
    ]


def test_an_embryo_not_called_has_no_qc_verdict(monkeypatch) -> None:
    _patch_reads(monkeypatch)
    out = asyncio.run(pgt_analysis.family_pgt_analysis(_session(roi=None), _context()))
    at = _only(out)
    assert [embryo.qc_verdict for embryo in at.embryos] == [None, None]
    # The thresholds are stated all the same: they are the analysis's rules.
    assert out.rules.qc_thresholds.min_informative_sites == 50


def test_the_analysis_does_not_depend_on_the_order_the_store_returns_blocks_in(monkeypatch) -> None:
    _patch_reads(monkeypatch)
    stored = asyncio.run(pgt_analysis.family_pgt_analysis(_session(), _context()))
    _patch_reads(monkeypatch, haplotypes=_haplotypes("reversed"))
    reversed_order = asyncio.run(pgt_analysis.family_pgt_analysis(_session(), _context()))
    assert reversed_order.model_dump(mode="json") == stored.model_dump(mode="json")


def test_the_digest_names_the_blocks_read(monkeypatch) -> None:
    _patch_reads(monkeypatch)
    before = asyncio.run(pgt_analysis.family_pgt_analysis(_session(), _context()))
    before_at = _only(before)
    moved = _haplotypes()
    moved.samples[0].segments[0].hap2_lineage = "untransmitted"
    _patch_reads(monkeypatch, haplotypes=moved)
    after = asyncio.run(pgt_analysis.family_pgt_analysis(_session(), _context()))
    after_at = _only(after)
    assert after_at.blocks_digest != before_at.blocks_digest


def test_without_an_roi_no_embryo_is_called_and_nothing_is_read(monkeypatch) -> None:
    asked = _patch_reads(monkeypatch)
    out = asyncio.run(pgt_analysis.family_pgt_analysis(_session(roi=None), _context()))
    at = _only(out)

    assert at.region_of_interest is None and at.window is None
    assert asked == {}
    assert [(embryo.sample, embryo.call, embryo.qc, embryo.inherited) for embryo in at.embryos] == [
        ("E_CLEAR", None, None, []),
        ("E_RISK", None, None, []),
    ]
    assert at.disease_haplotypes == [] and at.disease_haplotype_resolved is False
    assert at.blocks_digest is None and at.blocks_read == 0
    assert [(c.sample, c.call, c.indications) for c in out.combined] == [("E_CLEAR", None, []), ("E_RISK", None, [])]
    # The inputs it would read are still named.
    assert [source.sample for source in out.inputs.haplotype_sources] == ["E_RISK", "MOTHER"]


def test_without_haplotypes_to_read_no_embryo_is_called(monkeypatch) -> None:
    asked = _patch_reads(monkeypatch, haplotypes=HaplotypeResponse(chr="7", samples=[]))
    out = asyncio.run(pgt_analysis.family_pgt_analysis(_session(), _context(assembly_name=None)))
    at = _only(out)

    assert at.window is not None
    assert "markers" not in asked
    assert all(embryo.call is None for embryo in at.embryos)
    assert at.blocks_read == 0 and at.blocks_digest is None


def test_an_roi_with_more_sites_than_the_marker_review_reads_counts_no_qc(monkeypatch) -> None:
    _patch_reads(monkeypatch, markers=_markers(truncated=True))
    out = asyncio.run(pgt_analysis.family_pgt_analysis(_session(), _context()))
    at = _only(out)

    assert at.markers_truncated is True
    assert all(embryo.qc is None for embryo in at.embryos)
    # Fail-closed: without verified ROI marker QC, mixed homologs cannot be ruled out.
    assert [embryo.call for embryo in at.embryos] == ["uninformative", "uninformative"]
    assert all(embryo.sex_dependent is None for embryo in at.embryos)


def test_missing_qc_for_one_embryo_fails_closed_for_that_embryo_only(monkeypatch) -> None:
    markers = _markers()
    markers.samples = [sample for sample in markers.samples if sample.sample != "E_CLEAR"]
    _patch_reads(monkeypatch, markers=markers)
    out = asyncio.run(pgt_analysis.family_pgt_analysis(_session(), _context()))
    at = _only(out)

    by_sample = {embryo.sample: embryo for embryo in at.embryos}
    assert by_sample["E_CLEAR"].qc is None
    assert by_sample["E_CLEAR"].call == "uninformative"
    assert by_sample["E_RISK"].call == "affected_or_at_risk"


@pytest.mark.parametrize("model", ["XLR", "AR"])
def test_the_calls_read_the_indications_model(monkeypatch, model) -> None:
    _patch_reads(monkeypatch)
    out = asyncio.run(pgt_analysis.family_pgt_analysis(_session(model=model), _context()))
    assert _only(out).inheritance_model == model


@pytest.mark.parametrize("model", [None, "mitochondrial"])
def test_without_a_model_the_haplotypes_trace_no_model_is_assumed_and_no_embryo_is_called(
    monkeypatch, model
) -> None:
    asked = _patch_reads(monkeypatch)
    out = asyncio.run(pgt_analysis.family_pgt_analysis(_session(model=model), _context()))
    at = _only(out)

    assert at.inheritance_model == model
    assert at.region_of_interest is not None and at.window is None
    assert asked == {}
    assert [(embryo.sample, embryo.call) for embryo in at.embryos] == [("E_CLEAR", None), ("E_RISK", None)]
    assert at.disease_haplotypes == [] and at.disease_haplotype_resolved is False
    assert [(c.sample, c.call) for c in out.combined] == [("E_CLEAR", None), ("E_RISK", None)]


def test_an_indication_whose_roi_did_not_resolve_has_no_roi() -> None:
    def indication(roi: dict[str, Any] | None) -> FamilyIndicationOut:
        return FamilyIndicationOut(
            position=1,
            label="GENE1",
            roi_query="GENE1",
            roi=(
                FamilyRegionOfInterestOut(query="GENE1", label="GENE1", source="gene", **roi)
                if roi is not None
                else None
            ),
        )

    assert pgt_analysis._region_of_interest(indication(None)) is None
    resolved = pgt_analysis._region_of_interest(indication({"chr": "7", "start": 30_500_000, "end": 30_600_000}))
    assert resolved is not None and (resolved.label, resolved.chrom, resolved.start) == ("GENE1", "7", 30_500_000)


def test_the_calls_read_the_indications_statuses_never_the_members_own(monkeypatch) -> None:
    """The members' own statuses (family_members) are their general ones: the calls read the
    indication's, and a member it does not list is unknown for its disorder."""
    _patch_reads(monkeypatch)
    listed = [member for member in MEMBERS if member["sample_id"] != "INDEX"]
    out = asyncio.run(pgt_analysis.family_pgt_analysis(_session(members=listed), _context()))
    at = _only(out)
    by_sample = {member.sample: member for member in at.members}
    assert by_sample["INDEX"].clinical_status == "unknown"
    assert by_sample["INDEX"].affected is False


def test_two_samples_of_one_affected_person_resolve_no_dominant_haplotype(monkeypatch) -> None:
    """The dominant rule needs two people: INDEX and INDEX_2 share the father's homolog 1, and
    linked as the same individual they are one person; without the link they are two."""
    statuses = {"FATHER": {"clinical_status": "unknown"}, "MOTHER": {"carrier_status": "not_carrier"}}
    members = [{**row, **statuses.get(row["sample_id"], {})} for row in MEMBERS]
    members.append({**members[-1], "sample_id": "INDEX_2", "role": "sibling"})
    haplotypes = _haplotypes()
    index = next(sample for sample in haplotypes.samples if sample.sample == "INDEX")
    haplotypes.samples.append(index.model_copy(update={"sample": "INDEX_2"}))
    _patch_reads(monkeypatch, haplotypes=haplotypes)
    link = {"relationship_type": "same_individual", "sample_id_a": "INDEX", "sample_id_b": "INDEX_2"}

    def resolved(relationship_rows: list[dict[str, Any]]) -> bool | None:
        context = _context(sample_rows=members, relationship_rows=relationship_rows)
        return _only(
            asyncio.run(pgt_analysis.family_pgt_analysis(_session(members=members), context))
        ).disease_haplotype_resolved

    assert resolved([]) is True
    assert resolved([link]) is False


def test_a_family_without_an_indication_calls_no_embryo_and_reads_no_blocks(monkeypatch) -> None:
    asked = _patch_reads(monkeypatch)
    session = AnsweringSession({"FROM sample_interval_track_sources": SOURCES})
    out = asyncio.run(pgt_analysis.family_pgt_analysis(session, _context()))

    assert out.indications == [] and asked == {}
    assert [(c.sample, c.call, c.indications) for c in out.combined] == [("E_CLEAR", None, []), ("E_RISK", None, [])]
    assert [source.sample for source in out.inputs.haplotype_sources] == ["E_RISK", "MOTHER"]


def _two_indications(second_members: list[dict[str, Any]]) -> AnsweringSession:
    """Indication 1 as ``_session``; indication 2 at the same ROI, its model AD, with
    ``second_members``' statuses for its disorder."""
    first = indication_answers(ROI, model="AD", members=MEMBERS)
    second = indication_answers(ROI, model="AD", members=second_members, position=2)
    return AnsweringSession(
        {
            **{fragment: first[fragment] + second[fragment] for fragment in first},
            "FROM sample_interval_track_sources": SOURCES,
        }
    )


def test_each_indication_reads_its_own_statuses_and_the_worst_call_wins(monkeypatch) -> None:
    """The members' statuses for one disorder never reach another indication's calls: with no
    affected member listed for indication 2, it resolves no disease haplotype, so its every
    embryo is uninformative, while indication 1 calls them from its own statuses."""
    _patch_reads(monkeypatch)
    unknown = [{**member, "clinical_status": "unknown"} for member in MEMBERS]
    out = asyncio.run(pgt_analysis.family_pgt_analysis(_two_indications(unknown), _context()))

    first, second = out.indications
    assert (first.position, second.position) == (1, 2)
    assert [embryo.call for embryo in first.embryos] == ["unaffected_non_carrier", "affected_or_at_risk"]
    assert second.disease_haplotype_resolved is False
    assert [embryo.call for embryo in second.embryos] == ["uninformative", "uninformative"]
    assert {member.sample: member.affected for member in second.members}["FATHER"] is False
    # E_CLEAR is unaffected at 1 but uninformative at 2; E_RISK is at risk at 1.
    assert [(c.sample, c.call, c.indications) for c in out.combined] == [
        ("E_CLEAR", "uninformative", [2]),
        ("E_RISK", "affected_or_at_risk", [1]),
    ]


AT_RISK, CARRIER, UNAFFECTED, UNINFORMATIVE = (
    "affected_or_at_risk",
    "carrier",
    "unaffected_non_carrier",
    "uninformative",
)


@pytest.mark.parametrize(
    ("calls", "combined"),
    [
        # The worst wins, whatever the order of the indications.
        ({1: UNAFFECTED, 2: AT_RISK}, (AT_RISK, [2])),
        ({1: AT_RISK, 2: UNINFORMATIVE}, (AT_RISK, [1])),
        ({1: UNINFORMATIVE, 2: CARRIER}, (UNINFORMATIVE, [1])),
        ({1: CARRIER, 2: UNAFFECTED}, (CARRIER, [1])),
        ({1: CARRIER, 2: CARRIER, 3: UNAFFECTED}, (CARRIER, [1, 2])),
        ({1: UNAFFECTED, 2: UNAFFECTED}, (UNAFFECTED, [1, 2])),
        # An indication that did not call the embryo (no ROI) is never read as unaffected.
        ({1: UNAFFECTED, 2: None}, (UNINFORMATIVE, [2])),
        ({1: None, 2: UNINFORMATIVE}, (UNINFORMATIVE, [1, 2])),
        ({1: CARRIER, 2: None}, (UNINFORMATIVE, [2])),
        # No indication called it, or there is none: no combined call.
        ({1: None, 2: None}, (None, [])),
        ({}, (None, [])),
    ],
)
def test_the_combined_call_is_the_worst_and_names_the_indications_whose_call_it_is(calls, combined) -> None:
    assert pgt_analysis.combined_call(calls) == combined


def test_a_family_is_a_pgt_family_when_a_member_is_an_embryo() -> None:
    assert pgt_analysis.is_pgt_family(_context()) is True
    assert pgt_analysis.is_pgt_family(_context(sample_rows=[MEMBERS[1], MEMBERS[3]])) is False


# --- An X-linked ROI: the QC counts a man's one X ------------------------------------------

X_MEMBERS = [
    {"sample_id": "FATHER", "role": "father", "sex": "male", "clinical_status": "unaffected",
     "carrier_status": "unknown", "carrier_type": None},
    {"sample_id": "MOTHER", "role": "mother", "sex": "female", "clinical_status": "unaffected",
     "carrier_status": "carrier", "carrier_type": "obligate"},
    {"sample_id": "INDEX", "role": "proband", "sex": "male", "clinical_status": "affected",
     "carrier_status": "unknown", "carrier_type": None},
    {"sample_id": "E_SON", "role": "embryo", "sex": "male", "clinical_status": "unknown",
     "carrier_status": "unknown", "carrier_type": None},
    {"sample_id": "E_DAUGHTER", "role": "embryo", "sex": "female", "clinical_status": "unknown",
     "carrier_status": "unknown", "carrier_type": None},
]
X_ROI = {"roi_query": "DMD", "roi_label": "DMD", "roi_source": "gene", "roi_chr": "X", "roi_start": 31_000_000,
         "roi_end": 31_100_000}


def _x_context() -> FamilyMetadataContext:
    return _context(
        sample_rows=X_MEMBERS,
        sample_uuid_to_name={f"u-{row['sample_id']}": row["sample_id"] for row in X_MEMBERS},
        sample_name_to_uuid={row["sample_id"]: f"u-{row['sample_id']}" for row in X_MEMBERS},
        affected_sample_names=["INDEX"],
        phase_corrections=[],
        relationship_rows=[
            {"relationship_type": "parent_child", "sample_id_a": parent, "sample_id_b": child, "role_a": role}
            for child in ("INDEX", "E_SON", "E_DAUGHTER")
            for parent, role in (("FATHER", "father"), ("MOTHER", "mother"))
        ],
    )


def _x_block(hap1: str, hap2: str, lineage: tuple[str, str]) -> dict[str, Any]:
    # chrX outside the PARs: a male's block is one-copy, as the haplotype endpoint marks it.
    return {"chr": "X", "start": 30_000_000, "end": 32_000_000, "hap1": hap1, "hap2": hap2, "ps": None,
            "hap1_lineage": lineage[0], "hap2_lineage": lineage[1], "hemizygous_in_males": True}


def _x_haplotypes() -> HaplotypeResponse:
    # The affected brother and the son carry their mother's homolog 1; the daughter her homolog 0.
    samples = [
        {"sample": "FATHER", "parent_side": "paternal", "parent_role": None, "parents": [], "mothers_family": False, "open_sides": [], "parents_related": None, "has_blocks": True, "segments": [_x_block("0", "1", ("paternal", "paternal"))]},
        {"sample": "MOTHER", "parent_side": "maternal", "parent_role": None, "parents": [], "mothers_family": True, "open_sides": [], "parents_related": None, "has_blocks": True, "segments": [_x_block("0", "1", ("maternal", "maternal"))]},
        {"sample": "INDEX", "parent_side": None, "parent_role": None, "parents": [], "mothers_family": False, "open_sides": [], "parents_related": None, "has_blocks": True, "segments": [_x_block("0", "1", ("paternal", "maternal"))]},
        {"sample": "E_SON", "parent_side": None, "parent_role": None, "parents": [], "mothers_family": False, "open_sides": [], "parents_related": None, "has_blocks": True, "segments": [_x_block("0", "1", ("paternal", "maternal"))]},
        {"sample": "E_DAUGHTER", "parent_side": None, "parent_role": None, "parents": [], "mothers_family": False, "open_sides": [], "parents_related": None, "has_blocks": True, "segments": [_x_block("0", "0", ("paternal", "maternal"))]},
    ]
    return HaplotypeResponse.model_validate({"chr": "X", "start": 30_000_000, "end": 32_100_000, "samples": samples})


@pytest.mark.parametrize("written", ["one allele", "twice"])
def test_at_an_x_linked_roi_a_man_one_x_raises_no_qc_warning(monkeypatch, written) -> None:
    # 60 sites around the ROI, 30 on each flank. The mother is heterozygous at each (homolog 1 carries the ALT); the
    # father's one X carries the REF at half of them and the ALT at the other half. The son
    # and his affected brother carry her homolog 1, the daughter her father's X and her
    # mother's homolog 0. Read as two copies, the men's calls written once would leave no
    # site, and written twice would make the son's every site where his father's allele is not
    # his an error.
    def man(allele: str) -> str:
        return allele if written == "one allele" else f"{allele}|{allele}"

    members = ["FATHER", "MOTHER", "INDEX", "E_SON", "E_DAUGHTER"]
    rows = [
        (
            (30_970_000 + 1_000 * i) if i < 30 else (31_110_000 + 1_000 * (i - 30)),
            "A",
            "G",
            members,
            [man(f), "0|1", man("1"), man("1"), f"{f}|0"],
        )
        for i, f in enumerate(["0", "1"] * 30)
    ]

    async def _haplotype_read(session, *, context, chr, start=None, end=None):
        return _x_haplotypes()

    async def _fetch(context, *, chrom, start, end, limit):
        return rows

    async def _shade_maps(context, *, chr, father, mother, start, end):
        return {}, {}

    # The marker counting runs for real on these genotypes, as the ROI marker review reads them.
    monkeypatch.setattr(pgt_analysis, "get_family_haplotypes_response", _haplotype_read)
    monkeypatch.setattr(phased_marker_service, "fetch_imputed_phased_genotypes", _fetch)
    monkeypatch.setattr(phased_marker_service, "_parent_block_shade_maps", _shade_maps)
    monkeypatch.setattr(pgt_analysis, "blocks_outdated", lambda context, rows: False)
    out = asyncio.run(pgt_analysis.family_pgt_analysis(_session(X_ROI, "XLR", X_MEMBERS), _x_context()))
    at = _only(out)

    daughter, son = at.embryos
    assert (son.sample, son.call, daughter.sample, daughter.call) == (
        "E_SON", "affected_or_at_risk", "E_DAUGHTER", "unaffected_non_carrier")
    for embryo in (son, daughter):
        assert embryo.qc is not None
        assert (embryo.qc.informative_sites, embryo.qc.mendel_errors, embryo.qc.mendel_rate) == (60, 0, 0.0)
        # Each reads its mother's homolog at every site; no father's homolog is told apart.
        assert (embryo.qc.paternal_markers, embryo.qc.maternal_markers) == (0, 60)
        assert (embryo.qc.maternal_markers_left, embryo.qc.maternal_markers_right) == (30, 30)
        assert _verdict(embryo) == ("pass", ["maternal"], [])


@pytest.mark.parametrize(
    ("position", "call", "without"),
    [(31_000_000, "affected_or_at_risk", []), (650_000, "uninformative", ["paternal"])],
    ids=["the father's one X", "PAR1"],
)
def test_sites_stand_for_the_father_s_markers_on_his_one_x_alone(monkeypatch, position: int, call: str, without) -> None:
    # An affected father and his affected daughter share his homolog 1, which the embryo carries
    # too. No marker of his was counted, though sites were: none can be on his one X, but in a PAR
    # he has two copies, and nothing bears the embryo's block out there.
    members = [
        {**row, "sex": "female" if row["role"] in ("proband", "embryo") else row["sex"], "carrier_status": "unknown",
         "carrier_type": None, "clinical_status": "affected" if row["sample_id"] in ("FATHER", "INDEX") else "unknown"}
        for row in X_MEMBERS
        if row["sample_id"] != "E_SON"
    ]
    lanes = {"FATHER": ("0" if without else "1", "1", ("paternal", "paternal")), "MOTHER": ("0", "1", ("maternal", "maternal")),
             "INDEX": ("1", "0", ("paternal", "maternal")), "E_DAUGHTER": ("1", "1", ("paternal", "maternal"))}
    haplotypes = {"chr": "X", "start": 0, "end": 32_100_000, "samples": [
        {"sample": name, "parent_side": {"FATHER": "paternal", "MOTHER": "maternal"}.get(name),
         "parent_role": None, "parents": [], "mothers_family": name == "MOTHER", "open_sides": [], "parents_related": None, "has_blocks": True, "segments": [
            {**_x_block(*lane), "start": 0, "end": 32_100_000, "hemizygous_in_males": not without}]}
        for name, lane in lanes.items()
    ]}
    sites = PhasedSampleQc(informative_sites=60)
    index = [PhasedMarker(pos=position, hap1=1, hap2=0)]
    markers = PhasedMarkerResponse(chr="X", start=0, end=32_100_000, samples=[
        PhasedMarkerSample(sample="INDEX", markers=index, qc=sites),
        PhasedMarkerSample(sample="E_DAUGHTER", markers=[PhasedMarker(pos=position, hap1=None, hap2=1)], qc=sites),
    ])
    _patch_reads(monkeypatch, haplotypes=HaplotypeResponse.model_validate(haplotypes), markers=markers)
    roi = {**X_ROI, "roi_start": position, "roi_end": position + 10_000}

    context = replace(_x_context(), sample_rows=members)
    out = asyncio.run(pgt_analysis.family_pgt_analysis(_session(roi, "XLD", members), context))

    [daughter] = _only(out).embryos
    assert _only(out).gated_members == []
    assert (daughter.call, daughter.sides_without_markers) == (call, without)
