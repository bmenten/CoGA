"""An embryo's QC at an X-linked region (REQ-PGT-005), through ``pgt_analysis.family_pgt_analysis``: the marker
counts read a man's one X as one copy, however the file writes it, and only there do the sites stand for the
father's markers, which none can be on.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

import pytest

from backend.app.schemas import (
    HaplotypeResponse,
    PhasedMarker,
    PhasedMarkerResponse,
    PhasedMarkerSample,
    PhasedSampleQc,
)
from backend.app.services import pgt_analysis, phased_marker_service
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.tests.test_pgt_analysis import _context, _only, _patch_reads, _session, _verdict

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
        {"sample": "FATHER", "has_blocks": True, "segments": [_x_block("0", "1", ("paternal", "paternal"))]},
        {"sample": "MOTHER", "has_blocks": True, "segments": [_x_block("0", "1", ("maternal", "maternal"))]},
        {"sample": "INDEX", "has_blocks": True, "segments": [_x_block("0", "1", ("paternal", "maternal"))]},
        {"sample": "E_SON", "has_blocks": True, "segments": [_x_block("0", "1", ("paternal", "maternal"))]},
        {"sample": "E_DAUGHTER", "has_blocks": True, "segments": [_x_block("0", "0", ("paternal", "maternal"))]},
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
        {"sample": name, "has_blocks": True, "segments": [
            {**_x_block(*lane), "start": 0, "end": 32_100_000, "hemizygous_in_males": not without}]}
        for name, lane in lanes.items()
    ]}
    sites = PhasedSampleQc(informative_sites=60)
    index = [
        PhasedMarker(pos=beside + step * 1_000, hap1=1, hap2=0)
        for beside in (position - 10_000, position + 11_000)
        for step in range(6)
    ]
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
