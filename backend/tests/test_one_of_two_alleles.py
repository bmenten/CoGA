"""The label *One of two alleles (recessive disease)* (``one_of_two_alleles``): which variants of a
page have it, and what it says of the second hit. All people, genes and variants are synthetic."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

import pytest

from backend.app.schemas import (
    CompoundHetPairOut,
    GeneAcmgSecondaryFindingOut,
    GeneDiseaseLinksOut,
    GenotypeOut,
    GeneInheritanceOut,
    SmallVariantCompoundHetGeneOut,
    SmallVariantCompoundHetReviewOut,
    SmallVariantReviewOut,
    VariantOut,
    VariantPage,
    VariantPriorityOut,
)
from backend.app.services import one_of_two_alleles as label
from backend.app.services.analysis_scope import AnalysisScope
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.family_variant_filters import SmallVariantQueryFilters
from backend.tests._second_hit_fakes import family

_NO_SESSION: Any = None
TRIO = family("PROBAND", parents={"PROBAND": ["MOTHER", "FATHER"]})

# Each gene's curated modes; GENE_NONE has none.
CURATED: Mapping[str, Sequence[Any]] = {
    "GENE1": ["AR"],
    "GENE2": ["AR"],
    "GENE_AD": ["AD"],
    "GENE_BOTH": ["AD", "AR"],
    "GENE_XLR": ["XLR"],
}


@pytest.fixture(autouse=True)
def asked(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """The gene reference's answer on each gene's modes; returns the genes each read asked for."""
    reads: list[list[str]] = []

    async def links(_session: Any, *, symbols: Sequence[str]) -> list[GeneDiseaseLinksOut]:
        reads.append(list(symbols))
        return [
            GeneDiseaseLinksOut(
                symbol=symbol,
                monarch=[],
                omim=[],
                inheritance=[
                    GeneInheritanceOut(mode=mode, label=mode, evidence=["ClinGen Definitive", "GenCC Strong"])
                    for mode in CURATED.get(symbol, ())
                ],
                limited_dominant=["GenCC Limited"] if symbol == "GENE2" else [],
                dosage=None,
                dosage_release=None,
                acmg_secondary_finding=GeneAcmgSecondaryFindingOut(status="not_listed"),
            )
            for symbol in symbols
        ]

    monkeypatch.setattr(label, "list_gene_disease_links", links)
    return reads


def _variant(
    genotypes: Mapping[str, str] | None = None, *, genes: Sequence[str] = ("GENE1",), chrom: str = "1", name: str = "v1"
) -> VariantOut:
    calls = {"PROBAND": "0/1"} if genotypes is None else genotypes
    return VariantOut(
        id=name,
        chr=chrom,
        start=100,
        end=100,
        length=1,
        type="SNV",
        gene=genes[0] if genes else None,
        gene_symbols=list(genes),
        genotypes=[GenotypeOut(sample=sample, gt=gt) for sample, gt in calls.items()],
    )


def _label(
    page: VariantPage, context: FamilyMetadataContext = TRIO, **filters: Any
) -> dict[str, dict[str, Any] | None]:
    asyncio.run(
        label.attach_one_of_two_alleles(
            _NO_SESSION, context=context, filters=SmallVariantQueryFilters(1, 100, **filters), page=page
        )
    )
    return {
        variant.id: variant.one_of_two_alleles and variant.one_of_two_alleles.model_dump() for variant in page.variants
    }


def _labelled(variant: VariantOut, context: FamilyMetadataContext = TRIO, **filters: Any) -> bool:
    return _label(VariantPage(total=1, variants=[variant]), context, **filters)[variant.id] is not None


def test_one_copy_in_a_recessive_only_gene_has_the_label_and_names_its_curations() -> None:
    page = VariantPage(total=2, variants=[_variant(), _variant(genes=["GENE2"], name="v2")])

    assert _label(page) == {
        "v1": {
            "genes": [
                {"gene": "GENE1", "recessive": ["ClinGen Definitive", "GenCC Strong"], "limited_dominant": []}
            ],
            "second_small_variant": "not_sought",
            "svs_not_read": False,
        },
        "v2": {
            "genes": [
                {
                    "gene": "GENE2",
                    "recessive": ["ClinGen Definitive", "GenCC Strong"],
                    "limited_dominant": ["GenCC Limited"],
                }
            ],
            "second_small_variant": "not_sought",
            "svs_not_read": False,
        },
    }


@pytest.mark.parametrize(
    ("genes", "labelled"),
    [
        (["GENE1"], True),
        # Every gene the variant is annotated with, the first or not.
        (["GENE1", "GENE2"], True),
        (["GENE1", "GENE_AD"], False),
        (["GENE1", "GENE_NONE"], False),
        (["GENE_AD"], False),
        (["GENE_BOTH"], False),
        (["GENE_XLR"], False),
        (["GENE_NONE"], False),
        ([], False),
    ],
)
def test_every_gene_of_the_variant_is_known_for_recessive_disease_alone(genes: list[str], labelled: bool) -> None:
    assert _labelled(_variant(genes=genes)) is labelled


@pytest.mark.parametrize(
    ("genotype", "labelled"),
    [
        ("0/1", True),
        ("1|0", True),
        ("0/2", True),
        # Two copies, two different ALTs, a half call, a haploid call, and none.
        ("1/1", False),
        ("1/2", False),
        ("./1", False),
        ("1", False),
        ("0/0", False),
        ("./.", False),
    ],
)
def test_one_copy_is_one_alt_beside_a_reference_allele(genotype: str, labelled: bool) -> None:
    assert _labelled(_variant({"PROBAND": genotype, "MOTHER": "0/1"})) is labelled


@pytest.mark.parametrize(("chrom", "labelled"), [("1", True), ("22", True), ("X", False), ("Y", False), ("M", False)])
def test_only_an_autosome_has_the_label(chrom: str, labelled: bool) -> None:
    assert _labelled(_variant(chrom=chrom)) is labelled


def test_every_affected_person_who_carries_it_has_one_copy() -> None:
    siblings = family("SIB1", "SIB2", unaffected=["SIB3"])

    assert _labelled(_variant({"SIB1": "0/1", "SIB2": "0/1", "SIB3": "0/0"}), siblings)
    # A sibling without the variant does not decide, and neither does an unaffected one with two copies.
    assert _labelled(_variant({"SIB1": "0/1", "SIB2": "0/0", "SIB3": "1/1"}), siblings)
    assert not _labelled(_variant({"SIB1": "0/1", "SIB2": "1/1", "SIB3": "0/0"}), siblings)
    # A variant only an unaffected member carries is none of the affected.
    assert not _labelled(_variant({"SIB1": "0/0", "SIB2": "0/0", "SIB3": "0/1"}), siblings)


def test_two_samples_of_one_person_are_read_as_one() -> None:
    # The second sample has no clinical status of its own: it takes its person's.
    patient = family("BLOOD", unaffected=["LIVER"], same=[("BLOOD", "LIVER")])

    assert _labelled(_variant({"BLOOD": "0/0", "LIVER": "0/1"}), patient)
    assert _labelled(_variant({"BLOOD": "0/1", "LIVER": "0/1"}), patient)
    assert not _labelled(_variant({"BLOOD": "0/1", "LIVER": "1/1"}), patient)


def test_a_family_without_an_affected_member_has_no_label(asked: list[list[str]]) -> None:
    assert not _labelled(_variant({"MOTHER": "0/1"}), family(unaffected=["MOTHER"]))
    assert asked == [[]]


@pytest.mark.parametrize("analysis", ["monogenic_nipt", "conventional_nipt", "pgt", "expanded_carrier_screening"])
def test_an_analysis_whose_question_is_the_one_copy_has_no_label(analysis: str) -> None:
    scoped = replace(TRIO, scope=AnalysisScope(analysis))
    whole_family = replace(TRIO, family_metadata={"analyses": [analysis]})

    assert not _labelled(_variant(), scoped)
    assert not _labelled(_variant(), whole_family)


def test_a_family_with_an_embryo_that_holds_no_analysis_is_a_pgt_and_has_no_label() -> None:
    embryo = {"sample_id": "EMB1", "role": "embryo", "clinical_status": "unknown", "sex": None}
    with_embryo = replace(TRIO, sample_rows=[*TRIO.sample_rows, embryo])

    assert not _labelled(_variant(), with_embryo)
    # The genome of such a family, read as the analysis it is, asks what any patient's asks.
    assert _labelled(_variant(), replace(with_embryo, scope=AnalysisScope("short_read_wgs")))


def test_a_carrier_screen_of_any_family_has_no_label() -> None:
    assert not _labelled(_variant(), expanded_carrier_screening=True)


def test_a_variant_in_a_compound_het_pair_has_no_label() -> None:
    pair = SmallVariantCompoundHetGeneOut(
        group_key="GENE1",
        gene="GENE1",
        variants=[_variant(name="v1"), _variant(name="v2")],
        pairs=[
            CompoundHetPairOut(pair_key="p", variant_ids=["v1", "v2"], phase="trans", phase_evidence="segregation")
        ],
    )
    page = VariantPage(total=3, variants=[_variant(name="v3")], variant_groups=[pair])

    assert list(_label(page, inheritance="all_compound_het_grouped")) == ["v3"]
    assert [variant.one_of_two_alleles for variant in pair.variants] == [None, None]


def _priority(*modes: str) -> VariantPriorityOut:
    return VariantPriorityOut(
        combined_score=0.5,
        variant_score=0.5,
        pathogenicity_score=0.5,
        frequency_score=0.5,
        segregation_weight=1.0,
        segregation_modes=list(modes),
    )


def test_a_ranked_search_without_pair_groups_labels_neither_variant_of_a_pair_its_ranking_found() -> None:
    page = VariantPage(
        total=3,
        ranked_by="combined_score",
        variants=[
            _variant(name=name).model_copy(update={"priority": _priority(*modes)})
            for name, modes in {"v1": ["compound_het"], "v2": ["compound_het", "dominant"], "v3": ["dominant"]}.items()
        ],
    )

    given = _label(page)

    assert [given["v1"], given["v2"]] == [None, None]
    # The ranking did look for a pair among the variants it ranked.
    assert given["v3"] and given["v3"]["second_small_variant"] == "none_found"


def test_a_ranking_that_stopped_at_its_window_can_have_missed_a_pair() -> None:
    page = VariantPage(total=1, ranked_by="variant_score", ranking_truncated=True, variants=[_variant()])

    given = _label(page, inheritance="de_novo_dominant")["v1"]

    assert given and given["second_small_variant"] == "search_cut_short"


def test_a_variant_reviewed_as_one_of_a_pair_has_no_label() -> None:
    pair = SmallVariantCompoundHetReviewOut(group_id="pair", partner_variant_ids=["v2"], phase_status="unknown")

    assert not _labelled(_variant().model_copy(update={"review": SmallVariantReviewOut(variant_id="v1", compound_het=pair)}))
    assert _labelled(_variant().model_copy(update={"review": SmallVariantReviewOut(variant_id="v1", note="one hit")}))


@pytest.mark.parametrize(
    ("inheritance", "capped", "said"),
    [
        (None, False, "not_sought"),
        ("de_novo_dominant", False, "not_sought"),
        ("all_compound_het_grouped", False, "none_found"),
        ("recessive", False, "none_found"),
        ("all_compound_het_grouped", True, "search_cut_short"),
        (None, True, "not_sought"),
    ],
)
def test_the_label_says_what_the_search_did_about_a_second_variant(
    inheritance: str | None, capped: bool, said: str
) -> None:
    page = VariantPage(total=1, variants=[_variant()], candidates_capped=capped)

    given = _label(page, inheritance=inheritance)["v1"]

    assert given and given["second_small_variant"] == said


def test_the_label_says_when_the_svs_could_not_be_read() -> None:
    page = VariantPage(total=1, variants=[_variant()], sv_second_hit_unavailable=True)

    given = _label(page)["v1"]

    assert given and given["svs_not_read"] is True


def test_the_genes_of_the_page_are_read_in_one_lookup(asked: list[list[str]]) -> None:
    page = VariantPage(
        total=3,
        variants=[
            _variant(genes=["GENE2", "GENE1"]),
            _variant(name="v2"),
            # Two copies: its gene is not asked for.
            _variant({"PROBAND": "1/1"}, genes=["GENE_AD"], name="v3"),
        ],
    )

    given = _label(page)

    assert asked == [["GENE1", "GENE2"]]
    # The genes in the variant's own order.
    assert given["v1"] and [gene["gene"] for gene in given["v1"]["genes"]] == ["GENE2", "GENE1"]
