"""A recessive disorder's embryo calls when a parent is recorded as affected (REQ-PGT-005, TF-06 H5):
the parent's own status counts for their homologs, and a homolog the recorded statuses do not
settle leaves the embryo uncalled. From the phased genotypes to the calls, with only the stores
stubbed (``_pgt_haplotype_pipeline``).

Each member is written by the homologs they hold: the father's F0 and F1 (F0 alone on chrX), the
mother's M0 and M1.
"""

from __future__ import annotations

import asyncio
from collections.abc import Collection, Mapping
from typing import Any

import pytest

from backend.app.schemas.pgt import PgtIndicationOut
from backend.app.services import haplotype_view_service
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.haplotype_view_service import (
    get_family_haplotypes_batch_response,
    get_family_haplotypes_response,
)
from backend.tests._pgt_haplotype_pipeline import analysed_indication, pgt_context, phased_genotypes, stored_blocks

MB = 1_000_000
AT_RISK, CARRIER, UNAFFECTED, WITHHELD = "affected_or_at_risk", "carrier", "unaffected_non_carrier", "uninformative"

ROLES = {
    "FATHER": ("father", "male"),
    "MOTHER": ("mother", "female"),
    "SON": ("proband", "male"),
    "DAUGHTER": ("sibling", "female"),
    "GRANDMOTHER": ("mother", "female"),
    # On chrX an embryo of each sex with each of the mother's homologs.
    "EMB_SON_M0": ("embryo", "male"),
    "EMB_SON_M1": ("embryo", "male"),
}
AUTOSOMES = {
    "FATHER": ("F0", "F1"), "MOTHER": ("M0", "M1"), "SON": ("F0", "M0"),
    "EMB_F0M0": ("F0", "M0"), "EMB_F0M1": ("F0", "M1"), "EMB_F1M0": ("F1", "M0"), "EMB_F1M1": ("F1", "M1"),
}
CHR_X = {
    "FATHER": ("F0",), "MOTHER": ("M0", "M1"),
    "EMB_SON_M0": ("M0",), "EMB_SON_M1": ("M1",), "EMB_DAUGHTER_M0": ("F0", "M0"), "EMB_DAUGHTER_M1": ("F0", "M1"),
}
SON_M1 = {"SON": ("M1",)}
DAUGHTER_M1 = {"DAUGHTER": ("F0", "M1")}


def _context(
    homologs: Mapping[str, tuple[str, ...]],
    *,
    affected: Collection[str],
    carrier_status: Mapping[str, str] | None = None,
    grandmother_of: str | None = None,
    fathers_link: str = "father",
) -> FamilyMetadataContext:
    """The couple and their children, each with the two as parents, and with ``grandmother_of`` that
    parent's mother, who is not in the phased file. ``fathers_link``: what his links call him."""
    links: list[dict[str, Any]] = [
        {
            "relationship_type": "parent_child", "sample_id_a": parent, "sample_id_b": child,
            "role_a": fathers_link if parent == "FATHER" else "mother",
        }
        for child in homologs
        if child not in ("FATHER", "MOTHER")
        for parent in ("FATHER", "MOTHER")
    ]
    members = [*homologs]
    if grandmother_of:
        members.append("GRANDMOTHER")
        links.append(
            {"relationship_type": "parent_child", "sample_id_a": "GRANDMOTHER", "sample_id_b": grandmother_of, "role_a": "mother"}
        )
    return pgt_context(
        {name: ROLES.get(name, ("embryo", "female")) for name in members},
        links,
        affected=affected,
        carrier_status=carrier_status,
    )


def _indication(
    monkeypatch: pytest.MonkeyPatch,
    model: str,
    homologs: Mapping[str, tuple[str, ...]],
    *,
    affected: Collection[str],
    carrier_status: Mapping[str, str] | None = None,
    **pedigree: str,
) -> PgtIndicationOut:
    chrom = "X" if model == "XLR" else "1"
    context = _context(homologs, affected=affected, carrier_status=carrier_status, **pedigree)
    genotypes = phased_genotypes(homologs, start=4 * MB, end=30 * MB, step=4_000)
    return analysed_indication(
        monkeypatch,
        context,
        genotypes,
        stored_blocks(context, genotypes, chrom=chrom, chrom_size=156_040_895),
        model=model,
        roi={
            "roi_query": "GENE", "roi_label": "GENE", "roi_source": "gene",
            "roi_chr": chrom, "roi_start": 15 * MB, "roi_end": 15 * MB + 100_000,
        },
    )


def _calls(indication: PgtIndicationOut) -> dict[str, str | None]:
    return {embryo.sample: embryo.call for embryo in indication.embryos}


@pytest.mark.parametrize(
    ("affected", "expected"),
    [
        # The son has F0 and M0, and the mother the disease on both homologs.
        pytest.param(
            ["MOTHER", "SON"],
            {"EMB_F0M0": AT_RISK, "EMB_F0M1": AT_RISK, "EMB_F1M0": CARRIER, "EMB_F1M1": CARRIER},
            id="mother",
        ),
        pytest.param(
            ["FATHER", "SON"],
            {"EMB_F0M0": AT_RISK, "EMB_F0M1": CARRIER, "EMB_F1M0": AT_RISK, "EMB_F1M1": CARRIER},
            id="father",
        ),
        pytest.param(
            ["FATHER", "MOTHER", "SON"],
            dict.fromkeys(["EMB_F0M0", "EMB_F0M1", "EMB_F1M0", "EMB_F1M1"], AT_RISK),
            id="both parents",
        ),
        # The affected child alone names one homolog of each parent.
        pytest.param(
            ["SON"],
            {"EMB_F0M0": AT_RISK, "EMB_F0M1": CARRIER, "EMB_F1M0": CARRIER, "EMB_F1M1": UNAFFECTED},
            id="neither parent",
        ),
    ],
)
def test_an_affected_parent_has_the_recessive_disease_on_both_homologs(monkeypatch, affected, expected) -> None:
    assert _calls(_indication(monkeypatch, "AR", AUTOSOMES, affected=affected)) == expected


@pytest.mark.parametrize("mother", ["carrier", "unknown"])
def test_an_affected_father_s_x_linked_family_calls_no_embryo_until_the_mother_s_side_is_settled(
    monkeypatch, mother: str
) -> None:
    # Only the father's X is told apart: nothing says which of the mother's homologs a carrier has
    # the disease on, or that she has it on neither.
    indication = _indication(monkeypatch, "XLR", CHR_X, affected=["FATHER"], carrier_status={"MOTHER": mother})
    assert [homolog.origin for homolog in indication.disease_haplotypes] == ["paternal"]
    assert set(_calls(indication).values()) == {WITHHELD}
    assert {tuple(embryo.undecided_sides) for embryo in indication.embryos} == {("maternal",)}


@pytest.mark.parametrize(
    ("relatives", "affected", "mother", "expected"),
    [
        pytest.param(
            {}, ["FATHER"], "not_carrier", [UNAFFECTED, UNAFFECTED, CARRIER, CARRIER], id="the mother is no carrier"
        ),
        # The affected child has M1; a daughter may be ill through her father's X alone.
        pytest.param(SON_M1, ["FATHER", "SON"], "carrier", [UNAFFECTED, AT_RISK, CARRIER, AT_RISK], id="affected son"),
        pytest.param(
            DAUGHTER_M1, ["FATHER", "DAUGHTER"], "carrier", [WITHHELD, AT_RISK, WITHHELD, AT_RISK],
            id="affected daughter",
        ),
        # Her father's X explains the disease of the daughter.
        pytest.param(
            DAUGHTER_M1, ["FATHER", "DAUGHTER"], "not_carrier", [UNAFFECTED, UNAFFECTED, CARRIER, CARRIER],
            id="affected daughter, the mother is no carrier",
        ),
        pytest.param(
            {**SON_M1, **DAUGHTER_M1}, ["FATHER", "SON", "DAUGHTER"], "carrier",
            [UNAFFECTED, AT_RISK, CARRIER, AT_RISK], id="affected son and daughter",
        ),
        # The mother's other X, M0, may carry the disease too.
        pytest.param(
            SON_M1, ["MOTHER", "SON"], "unknown", [WITHHELD, AT_RISK, WITHHELD, CARRIER], id="affected mother and son"
        ),
        # Without an affected parent. The father's status is not recorded: he may be affected, as
        # the daughter has his X.
        pytest.param(SON_M1, ["SON"], "carrier", [UNAFFECTED, AT_RISK, UNAFFECTED, CARRIER], id="affected son alone"),
        pytest.param(
            {**SON_M1, **DAUGHTER_M1}, ["SON", "DAUGHTER"], "carrier", [UNAFFECTED, AT_RISK, WITHHELD, WITHHELD],
            id="affected son and daughter, the father not recorded",
        ),
    ],
)
def test_x_linked_recessive_reads_each_parent_s_side_from_who_tells_it(
    monkeypatch, relatives, affected, mother, expected
) -> None:
    calls = _calls(
        _indication(monkeypatch, "XLR", {**CHR_X, **relatives}, affected=affected, carrier_status={"MOTHER": mother})
    )
    embryos = ["EMB_SON_M0", "EMB_SON_M1", "EMB_DAUGHTER_M0", "EMB_DAUGHTER_M1"]
    assert calls == dict(zip(embryos, expected, strict=True))


@pytest.mark.parametrize(
    ("grandmother_of", "daughters"), [("MOTHER", [UNAFFECTED, CARRIER]), ("FATHER", [WITHHELD, WITHHELD])]
)
def test_an_affected_grandmother_who_is_not_read_holds_back_the_daughters_only_as_the_father_s_mother(
    monkeypatch, grandmother_of: str, daughters: list[str]
) -> None:
    # The father's status is not recorded, and only his own relatives may have his X.
    indication = _indication(
        monkeypatch, "XLR", {**CHR_X, **SON_M1}, affected=["SON", "GRANDMOTHER"],
        carrier_status={"MOTHER": "carrier"}, grandmother_of=grandmother_of,
    )
    embryos = ["EMB_SON_M0", "EMB_SON_M1", "EMB_DAUGHTER_M0", "EMB_DAUGHTER_M1"]
    assert _calls(indication) == dict(zip(embryos, [UNAFFECTED, AT_RISK, *daughters], strict=True))


@pytest.mark.parametrize("affected", [["FATHER", "SON"], ["SON", "DAUGHTER"]])
def test_a_father_whose_link_does_not_say_so_is_no_unknown_donor(monkeypatch, affected: list[str]) -> None:
    # No lane names his X, so what is recorded of him, or not, leaves every daughter open.
    indication = _indication(
        monkeypatch, "XLR", {**CHR_X, **SON_M1, **DAUGHTER_M1}, affected=affected,
        carrier_status={"MOTHER": "carrier"}, fathers_link="parent",
    )
    embryos = ["EMB_SON_M0", "EMB_SON_M1", "EMB_DAUGHTER_M0", "EMB_DAUGHTER_M1"]
    assert _calls(indication) == dict(zip(embryos, [UNAFFECTED, AT_RISK, WITHHELD, WITHHELD], strict=True))


def test_the_analysis_and_the_haplotype_views_name_the_same_parents(monkeypatch) -> None:
    # The browser's haplotype tracks read the parents' statuses for the samples the views name.
    sides = {"FATHER": "paternal", "MOTHER": "maternal"}
    indication = _indication(monkeypatch, "AR", AUTOSOMES, affected=["MOTHER", "SON"])
    assert {member.sample: member.parent_side for member in indication.members if member.parent_side} == sides

    async def no_rows(*_args: Any, **_kwargs: Any) -> list[dict[str, Any]]:
        return []

    async def none_stored(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(haplotype_view_service, "fetch_interval_track_rows", no_rows)
    monkeypatch.setattr(haplotype_view_service, "haplotype_source_rows", no_rows)
    monkeypatch.setattr(haplotype_view_service, "_fetch_precomputed_lineage", none_stored)
    context = _context(AUTOSOMES, affected=["MOTHER", "SON"], grandmother_of="MOTHER")
    region = asyncio.run(get_family_haplotypes_response(None, context=context, chr="1"))
    genome = asyncio.run(get_family_haplotypes_batch_response(None, context=context, chromosomes=["1"]))
    for response in (region, genome):
        assert {sample.sample for sample in response.samples} == {*AUTOSOMES, "GRANDMOTHER"}
        assert {sample.sample for sample in response.samples if sample.mothers_family} == {"MOTHER", "GRANDMOTHER"}
        assert {sample.sample: sample.parent_side for sample in response.samples if sample.parent_side} == sides
