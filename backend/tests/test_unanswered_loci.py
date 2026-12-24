"""The loci and regions a family's repeat and Paraphase calls leave unanswered
(``unanswered_loci``): named beside the calls on the pages, in the signed record and, per gene, on
the gene coverage page. All samples and values are synthetic."""

from __future__ import annotations

import asyncio
from collections import Counter
from typing import Any

import pytest

from backend.app.schemas import FamilyParaphaseTableOut, FamilyRepeatExpansionTableOut
from backend.app.schemas.tracks import UnansweredLociOut, UnansweredLocusOut
from backend.app.services import gene_coverage, signed_record_findings
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.family_package_records import package_sources
from backend.app.services.paraphase_pg import get_family_paraphase_table_response, paraphase_catalogue_loci
from backend.app.services.repeat_expansion_queries import (
    get_family_repeat_expansion_table_response,
    repeat_catalogue_loci,
)
from backend.app.services.unanswered_loci import samples_without_answer
from backend.tests._query_results import FragmentSession
from backend.tests._repeat_fakes import catalogue_after_a_start, family_context

PROBAND, MOTHER, FATHER = (f"00000000-0000-0000-0000-00000000000{digit}" for digit in "123")


def _family(analyses: dict[str, Any] | None = None) -> FamilyMetadataContext:
    context = family_context(
        (PROBAND, "PROBAND", "proband", True, "female"),
        (MOTHER, "MOTHER", "mother", False, "female"),
        (FATHER, "FATHER1", "father", False, "male"),
    )
    context.family_metadata = analyses or {}
    return context


def _repeat_row(sample_uuid: str, locus_id: str, strchive_id: str | None, counts: list[int]) -> dict[str, Any]:
    """A stored call as the family table's query reads it; without ``counts``, TRGT's no-call."""
    return {
        "sample_uuid": sample_uuid,
        "locus_id": locus_id,
        "gene": locus_id,
        "display_name": locus_id,
        "disease": locus_id,
        "inheritance": "AD",
        "chr": "4",
        "start": 100,
        "end": 160,
        "motif": "CAG",
        "warning_min": 27,
        "pathogenic_min": 36,
        "strchive_id": strchive_id,
        "count_offset": 0,
        "status": "normal" if counts else "unknown",
        "genotype": "0/0" if counts else "./.",
        "allele_count": max(len(counts), 1),
        "alleles": [{"repeat_count": count, "status": "normal"} for count in counts] or [{"status": "unknown"}],
    }


# STRchive's loci as the catalogue query reads them, one of each group of evidence.
_CATALOGUE = [
    {"locus_id": "HD_HTT", "gene": "HTT", "disease": "Huntington disease", "inheritance": "AD", "evidence": ["Definitive"]},
    {"locus_id": "FXS_FMR1", "gene": "FMR1", "disease": "Fragile X syndrome", "inheritance": "XD", "evidence": ["Definitive"]},
    {"locus_id": "TOF_TBX1", "gene": "TBX1", "disease": "Tetralogy of Fallot", "inheritance": "AD", "evidence": ["Limited"]},
]


def _repeat_table(
    rows: list[dict[str, Any]],
    *,
    analyses: dict[str, Any] | None = None,
    catalogue: list[dict[str, Any]] | None = None,
) -> FamilyRepeatExpansionTableOut:
    session = FragmentSession({"FROM repeat_expansions": rows, "FROM repeat_loci": catalogue or _CATALOGUE})
    return asyncio.run(get_family_repeat_expansion_table_response(session, context=_family(analyses)))  # type: ignore[arg-type]


def _unanswered(table: FamilyRepeatExpansionTableOut | FamilyParaphaseTableOut) -> UnansweredLociOut:
    assert table.unanswered is not None
    return table.unanswered


def _gaps(loci: list[UnansweredLocusOut]) -> dict[str, tuple[list[str], list[str]]]:
    return {locus.locus_id: (locus.no_call, locus.not_in_file) for locus in loci}


# --- Repeat loci --------------------------------------------------------------------------------


def test_a_repeat_locus_without_an_answer_is_named_with_the_members_and_why() -> None:
    unanswered = _unanswered(
        _repeat_table(
            [
                _repeat_row(PROBAND, "HD_HTT", "HD_HTT", [18, 20]),
                _repeat_row(PROBAND, "FXS_FMR1", "FXS_FMR1", []),
                _repeat_row(MOTHER, "HD_HTT", "HD_HTT", [18, 20]),
            ]
        )
    )

    # HTT answered in both. A record without a count is a no-call; no record is not in the file.
    assert _gaps(unanswered.loci) == {"FXS_FMR1": (["PROBAND"], ["MOTHER"])}
    [fmr1] = unanswered.loci
    assert (fmr1.name, fmr1.disease) == ("FMR1", "Fragile X syndrome")
    # A locus with limited evidence is kept apart, and a member without any call is named once.
    assert _gaps(unanswered.weak_evidence_loci) == {"TOF_TBX1": ([], ["MOTHER", "PROBAND"])}
    assert unanswered.without_calls == ["FATHER1"]


def test_the_built_in_and_the_strchive_name_of_a_locus_are_one() -> None:
    # TRID HTT finds the built-in row, HD_HTT the STRchive one: either answers the locus, and one
    # answer is enough beside a no-call under the other name.
    unanswered = _unanswered(
        _repeat_table(
            [
                _repeat_row(PROBAND, "HTT", "HD_HTT", [18, 20]),
                _repeat_row(MOTHER, "HD_HTT", "HD_HTT", [18, 20]),
                _repeat_row(MOTHER, "HTT", "HD_HTT", []),
            ]
        )
    )
    assert "HD_HTT" not in _gaps(unanswered.loci)


def test_a_call_no_catalogue_locus_classifies_answers_none() -> None:
    # A TRID that names several tracts (ARX), or none of the catalogue's loci.
    unanswered = _unanswered(_repeat_table([_repeat_row(PROBAND, "ARX", None, [12])]))
    assert _gaps(unanswered.loci) == {"FXS_FMR1": ([], ["PROBAND"]), "HD_HTT": ([], ["PROBAND"])}


def test_a_family_without_a_repeat_call_has_no_list() -> None:
    assert _repeat_table([]).unanswered is None


def test_every_locus_answered_leaves_the_list_empty() -> None:
    rows = [
        _repeat_row(sample, locus["locus_id"], locus["locus_id"], [12, 14])
        for sample in (PROBAND, MOTHER, FATHER)
        for locus in _CATALOGUE
    ]
    unanswered = _unanswered(_repeat_table(rows))
    assert (unanswered.loci, unanswered.weak_evidence_loci, unanswered.without_calls) == ([], [], [])


def test_the_shipped_catalogue_names_the_loci_by_its_level_of_evidence(monkeypatch: pytest.MonkeyPatch) -> None:
    started = asyncio.run(catalogue_after_a_start(monkeypatch))
    rows = [
        {**row, "evidence": row["metadata"]["evidence"]}
        for row in started.values()
        if row["metadata"].get("source") == "STRchive"
    ]
    session = FragmentSession({"FROM repeat_loci": rows})
    catalogue = asyncio.run(repeat_catalogue_loci(session))  # type: ignore[arg-type]
    # Definitive, strong and moderate are named; limited, provisional, disputed and refuted counted.
    assert Counter(locus.weak_evidence for locus in catalogue) == {False: 58, True: 24}
    weak = {locus.locus_id: locus.weak_evidence for locus in catalogue}
    assert not weak["FXS_FMR1"] and not weak["SCA37_DAB1"] and not weak["OPDM5_ABCD3"]
    assert weak["TOF_TBX1"] and weak["CPEO_POLG"] and weak["DMD_DMD"] and weak["MODY8_CEL"]


# --- Paraphase regions --------------------------------------------------------------------------


def _paraphase_row(sample_uuid: str, gene: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "sample_uuid": sample_uuid,
        "gene_symbol": gene,
        "total_cn": payload.get("total_cn"),
        "gene_cn": payload.get("gene_cn"),
        "highest_total_cn": None,
        "sample_sex": "female",
        "phase_region": None,
        "region_depth": {},
        "genome_depth": None,
        "payload": payload,
        "uploaded_at": None,
    }


def _paraphase_table(
    rows: list[dict[str, Any]], *, analyses: dict[str, Any] | None = None
) -> FamilyParaphaseTableOut:
    session = FragmentSession({"FROM sample_paraphase_results": rows})
    return asyncio.run(get_family_paraphase_table_response(session, context=_family(analyses)))  # type: ignore[arg-type]


def test_every_region_of_the_paraphase_catalogue_without_an_answer_is_named() -> None:
    unanswered = _unanswered(
        _paraphase_table(
            [
                _paraphase_row(PROBAND, "smn1", {"smn1_cn": 2, "smn2_cn": 1, "total_cn": 3}),
                _paraphase_row(PROBAND, "gba", {"total_cn": None}),
                _paraphase_row(MOTHER, "smn1", {"smn1_cn": None, "smn2_cn": 1}),
                # A result outside the catalogue answers none of its regions.
                _paraphase_row(MOTHER, "ZZZ1", {"total_cn": 4}),
            ]
        )
    )
    gaps = _gaps(unanswered.loci)
    assert gaps["smn1_smn2"] == (["MOTHER"], [])
    assert gaps["gba"] == (["PROBAND"], ["MOTHER"])
    assert gaps["rccx"] == ([], ["MOTHER", "PROBAND"])
    # All the catalogue's regions are named: none is of weak evidence.
    assert set(gaps) == {region.locus_id for region in paraphase_catalogue_loci()}
    assert unanswered.weak_evidence_loci == []
    assert unanswered.without_calls == ["FATHER1"]
    names = {locus.locus_id: (locus.name, locus.disease) for locus in unanswered.loci}
    assert names["smn1_smn2"] == ("SMN1/SMN2", "Spinal muscular atrophy")


@pytest.mark.parametrize(
    ("payload", "answered"),
    [
        # What Paraphase writes of a region it could not read: every field empty.
        ({"total_cn": None, "annotated_alleles": None, "phasing_success": None}, False),
        ({"total_cn": None, "annotated_alleles": [], "phasing_success": False}, False),
        # A copy number without labels, or a label without a copy number, is an answer to look at.
        ({"total_cn": 4, "annotated_alleles": [], "phasing_success": False}, True),
        ({"total_cn": None, "annotated_alleles": ["WT", "Q319X"], "phasing_success": True}, True),
    ],
    ids=["no field", "no label", "copy number alone", "labels alone"],
)
def test_an_rccx_result_with_neither_a_copy_number_nor_a_label_is_no_answer(
    payload: dict[str, Any], answered: bool
) -> None:
    table = _paraphase_table([_paraphase_row(PROBAND, "rccx", payload)])
    # Its alleles cannot be read, or one is damaging: the call is up for review either way.
    [rccx] = table.genes
    assert rccx.samples["PROBAND"].clinical_status == "review"
    assert _gaps(_unanswered(table).loci).get("rccx") == (None if answered else (["PROBAND"], []))


def test_a_family_without_a_paraphase_result_has_no_list() -> None:
    assert _paraphase_table([]).unanswered is None


# --- An assay that reads its targets --------------------------------------------------------------


def _packages(**datasets: list[str]) -> dict[str, Any]:
    """A family's metadata with an analysis per keyword, each with the datasets its package held."""
    return {
        "analyses": sorted(datasets),
        "package_imports": {analysis: {"sources": package_sources(held, None)} for analysis, held in datasets.items()},
    }


_CALLS = ["repeats_trgt", "paraphase"]


@pytest.mark.parametrize(
    ("metadata", "targeted"),
    [
        (_packages(long_read_wgs=_CALLS), False),
        (_packages(long_read_adaptive_sampling=_CALLS), True),
        # The analysis whose package delivered the calls decides, not another the family holds.
        (_packages(long_read_adaptive_sampling=["coverage"], long_read_wgs=_CALLS), False),
        # An upload's calls, of no package, may be of any analysis the family holds.
        ({"analyses": ["long_read_adaptive_sampling"]}, True),
        ({}, False),
    ],
    ids=["wgs", "adaptive sampling", "wgs beside adaptive sampling", "an upload", "no analysis"],
)
def test_the_list_says_when_the_assay_reads_only_its_targets(metadata: dict[str, Any], targeted: bool) -> None:
    repeats = _repeat_table([_repeat_row(PROBAND, "HD_HTT", "HD_HTT", [18])], analyses=metadata)
    paraphase = _paraphase_table([_paraphase_row(PROBAND, "gba", {"total_cn": 4})], analyses=metadata)
    assert _unanswered(repeats).targeted is targeted
    assert _unanswered(paraphase).targeted is targeted


# --- The signed record -----------------------------------------------------------------------------


def test_the_record_freezes_the_lists_the_pages_show() -> None:
    session = FragmentSession(
        {
            "FROM repeat_expansions": [_repeat_row(PROBAND, "HD_HTT", "HD_HTT", [])],
            "FROM repeat_loci": _CATALOGUE,
            "FROM sample_paraphase_results": [_paraphase_row(PROBAND, "gba", {"total_cn": None})],
        }
    )
    repeats = asyncio.run(signed_record_findings.repeat_expansion_calls(session, _family()))  # type: ignore[arg-type]
    paraphase = asyncio.run(signed_record_findings.paraphase_results(session, _family()))  # type: ignore[arg-type]
    assert repeats.unanswered is not None and paraphase.unanswered is not None
    assert _gaps(repeats.unanswered.loci)["HD_HTT"] == (["PROBAND"], [])
    assert _gaps(paraphase.unanswered.loci)["gba"] == (["PROBAND"], [])


def test_the_record_of_an_analysis_without_the_calls_lists_no_gap() -> None:
    # What build_record_sections passes when the calls are another analysis's.
    session = FragmentSession({"FROM repeat_loci": _CATALOGUE})
    repeats = asyncio.run(
        signed_record_findings.repeat_expansion_calls(session, _family(), FamilyRepeatExpansionTableOut())  # type: ignore[arg-type]
    )
    paraphase = asyncio.run(
        signed_record_findings.paraphase_results(session, _family(), FamilyParaphaseTableOut())  # type: ignore[arg-type]
    )
    assert (repeats.unanswered, paraphase.unanswered) == (None, None)


# --- The gene coverage page ------------------------------------------------------------------------


def test_a_gene_read_by_another_method_says_which_members_have_an_answer_there() -> None:
    session = FragmentSession(
        {
            "FROM repeat_expansions": [
                _repeat_row(PROBAND, "FXS_FMR1", "FXS_FMR1", [29, 30]),
                _repeat_row(MOTHER, "FXS_FMR1", "FXS_FMR1", []),
            ],
            "FROM repeat_loci": _CATALOGUE,
        }
    )
    methods = asyncio.run(
        gene_coverage._other_methods(
            session,  # type: ignore[arg-type]
            _family(),
            # The panel's symbol, which may be an earlier one, with the names it is read under.
            {"FMR1": ["FMR1"], "GBA": ["GBA", "GBA1"], "BRCA1": ["BRCA1"]},
            ["PROBAND", "MOTHER", "FATHER1"],
        )
    )
    [fmr1] = methods["FMR1"]
    assert (fmr1.method, fmr1.read_in, fmr1.no_result_in) == ("repeats", ["PROBAND"], ["MOTHER", "FATHER1"])
    # The family has no Paraphase result: the catalogue alone reads as nobody's answer.
    [gba] = methods["GBA"]
    assert (gba.method, gba.read_in, gba.no_result_in) == ("paraphase", [], ["PROBAND", "MOTHER", "FATHER1"])
    assert "BRCA1" not in methods


def test_a_gene_with_several_tracts_has_an_answer_only_when_each_tract_has() -> None:
    def tract(locus_id: str, not_in_file: list[str]) -> UnansweredLocusOut:
        return UnansweredLocusOut(
            locus_id=locus_id, name="ARX", genes=["ARX"], disease="A disease", no_call=[], not_in_file=not_in_file
        )

    unanswered = UnansweredLociOut(
        loci=[tract("PRTS_ARX", ["MOTHER"])], weak_evidence_loci=[], without_calls=[], targeted=False
    )
    assert samples_without_answer(unanswered, "arx", ["PROBAND", "MOTHER"]) == ["MOTHER"]
