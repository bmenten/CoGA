"""Which of the genes a structural variant overlaps is read first (``sv_gene_ranking``): ClinGen's
dosage score for what the SV does, then a disease (dominant first), then pLI, then genomic order;
each gene served with the gene reference's facts, and one lookup for a page of SVs."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Any

import pytest

from backend.app.schemas import (
    GeneAcmgSecondaryFindingOut,
    GeneDiseaseLinksOut,
    GeneDiseaseMonarchOut,
    GeneDiseaseOmimOut,
    GeneDosageSensitivityOut,
    GeneInheritanceOut,
    SvGeneOverlapBase,
    SvGeneOverlapOut,
)
from backend.app.services import sv_gene_ranking
from backend.app.services.sv_gene_location import SvGeneLocation
from backend.app.services.sv_gene_ranking import (
    GeneReference,
    fetch_gene_references,
    gene_with_reference,
    rank_sv_genes,
    ranked_dosage,
    ranked_location,
)


def dosage(hi: int | None = None, ts: int | None = None) -> GeneDosageSensitivityOut:
    return GeneDosageSensitivityOut(
        source="clingen",
        haploinsufficiency_score=hi,
        haploinsufficiency=None,
        triplosensitivity_score=ts,
        triplosensitivity=None,
        gene_url="https://search.clinicalgenome.org/kb/genes/HGNC:1",
        report_url=None,
    )


def links(
    symbol: str,
    *,
    monarch: Sequence[tuple[str, bool]] = (),
    omim: Sequence[str] = (),
    modes: Sequence[Any] = (),
    gene_dosage: GeneDosageSensitivityOut | None = None,
    acmg_sf: Any = "not_listed",
) -> GeneDiseaseLinksOut:
    return GeneDiseaseLinksOut(
        symbol=symbol,
        monarch=[
            GeneDiseaseMonarchOut(
                mondo_id=f"MONDO:{index}",
                disease_label=label,
                causal=causal,
                sources=["omim"],
                monarch_url=f"https://monarchinitiative.org/MONDO:{index}",
            )
            for index, (label, causal) in enumerate(monarch)
        ],
        omim=[GeneDiseaseOmimOut(label=label) for label in omim],
        inheritance=[GeneInheritanceOut(mode=mode, label=mode, evidence=["GenCC Definitive"]) for mode in modes],
        dosage=gene_dosage,
        dosage_release=None,
        acmg_secondary_finding=GeneAcmgSecondaryFindingOut(status=acmg_sf),
    )


def overlap(gene: str, *, exons: Sequence[int] = (1, 2), whole: bool = False) -> SvGeneOverlapBase:
    return SvGeneOverlapBase(
        gene=gene,
        transcript_id=f"ENST_{gene}",
        mane_select=True,
        exon_count=4,
        exons=list(exons),
        introns=[] if exons else [1],
        whole_transcript=whole,
        ends_inside=0 if whole else 1,
        covers_five_prime_end=True,
    )


def served(
    gene: str,
    pli: float | None = None,
    *,
    copy_change: Any = "loss",
    exons: Sequence[int] = (1, 2),
    whole: bool = False,
    **facts: Any,
) -> SvGeneOverlapOut:
    """An overlapped gene as served for an SV making ``copy_change``, with the gene reference's
    facts ``facts`` names."""
    return gene_with_reference(overlap(gene, exons=exons, whole=whole), GeneReference(links(gene, **facts), pli), copy_change)


def genes_of(genes: Sequence[SvGeneOverlapOut]) -> list[str]:
    return [gene.gene for gene in genes]


def test_the_ranking_reads_triplosensitivity_only_for_a_gene_a_gain_spans_whole() -> None:
    assert ranked_dosage(overlap("A", whole=True), "gain") == "triplosensitivity"
    # A gain's breakpoint in a gene can disrupt it: its haploinsufficiency counts.
    assert ranked_dosage(overlap("A"), "gain") == "haploinsufficiency"
    assert ranked_dosage(overlap("A", whole=True), "loss") == "haploinsufficiency"
    # An inversion or a breakend changes no copy, but its breakpoints can disrupt a gene.
    assert ranked_dosage(overlap("A", whole=True), None) == "haploinsufficiency"


def test_a_loss_ranks_by_haploinsufficiency() -> None:
    genes = [
        served("PLAIN"),
        served("SOME", gene_dosage=dosage(hi=1), modes=["AD"]),
        served("HI3", gene_dosage=dosage(hi=3)),
        served("HI2", gene_dosage=dosage(hi=2, ts=3)),
    ]
    assert genes_of(rank_sv_genes(genes)) == ["HI3", "HI2", "SOME", "PLAIN"]


def test_a_gain_ranks_a_gene_it_spans_whole_by_triplosensitivity_one_it_breaks_by_haploinsufficiency() -> None:
    genes = [
        served("TS3_PARTLY", copy_change="gain", gene_dosage=dosage(ts=3)),
        served("PLAIN", copy_change="gain", whole=True),
        served("HI3_WHOLE", copy_change="gain", whole=True, gene_dosage=dosage(hi=3, ts=1)),
        served("HI3_PARTLY", copy_change="gain", gene_dosage=dosage(hi=3)),
        served("TS3_WHOLE", copy_change="gain", whole=True, gene_dosage=dosage(ts=3)),
    ]
    # A score of 3 either way ranks alike; genes equal on everything keep genomic order.
    assert genes_of(rank_sv_genes(genes)) == ["HI3_PARTLY", "TS3_WHOLE", "HI3_WHOLE", "TS3_PARTLY", "PLAIN"]


def test_a_gene_whose_exons_it_overlaps_comes_before_one_it_lies_in_an_intron_of() -> None:
    genes = [served("INTRON_HI3", exons=(), gene_dosage=dosage(hi=3)), served("EXON_PLAIN")]
    assert genes_of(rank_sv_genes(genes)) == ["EXON_PLAIN", "INTRON_HI3"]


@pytest.mark.parametrize("score", [0, 30, 40])
def test_a_score_of_no_evidence_recessive_or_unlikely_ranks_as_none(score: int) -> None:
    genes = [served("SCORED", gene_dosage=dosage(hi=score)), served("DOMINANT", modes=["XLD"])]
    assert genes[0].ranked_dosage_score is None
    assert genes_of(rank_sv_genes(genes)) == ["DOMINANT", "SCORED"]


def test_a_dominant_disease_before_any_disease_before_none_then_pli_then_genomic_order() -> None:
    genes = [
        served("NONE_HIGH_PLI", pli=1.0),
        served("ANY", pli=0.2, omim=["Some syndrome"]),
        served("DOMINANT", modes=["AD"]),
        served("NONE_LOW_PLI", pli=0.1),
        served("NONE_B"),
        served("NONE_A"),
    ]
    assert genes_of(rank_sv_genes(genes)) == [
        "DOMINANT",
        "ANY",
        "NONE_HIGH_PLI",
        "NONE_LOW_PLI",
        "NONE_B",
        "NONE_A",
    ]


def test_a_gene_is_served_with_the_gene_references_facts_its_diseases_named_once() -> None:
    entry = served(
        "GENE1",
        0.97,
        monarch=[("Disease A", True), ("Only associated", False)],
        omim=["disease a", "Disease B"],
        modes=["AR", "AD"],
        gene_dosage=dosage(hi=3, ts=0),
        acmg_sf="listed",
    )
    assert entry.diseases == ["Disease A", "Disease B"]
    assert entry.disease == "dominant"
    assert [mode.mode for mode in entry.inheritance] == ["AR", "AD"]
    assert entry.dosage == dosage(hi=3, ts=0)
    # A loss reads its haploinsufficiency score.
    assert (entry.ranked_dosage, entry.ranked_dosage_score) == ("haploinsufficiency", 3)
    assert entry.pli == 0.97
    assert entry.acmg_secondary_finding.status == "listed"
    # Its overlap as read.
    assert (entry.transcript_id, entry.mane_select, entry.exon_count, entry.exons) == ("ENST_GENE1", True, 4, [1, 2])


def test_a_disease_without_a_dominant_mode_reads_as_any_and_none_without_one() -> None:
    assert served("A", omim=["Some syndrome"]).disease == "any"
    assert served("B", modes=["AR"]).disease == "any"
    # A Monarch association that is not causal is no disease the ranking reads.
    assert served("C", monarch=[("Associated", False)]).disease == "none"


def test_an_acmg_sf_list_that_could_not_be_read_stays_unread() -> None:
    # No chip must never stand for a list nobody read.
    assert served("A", acmg_sf="unread").acmg_secondary_finding.status == "unread"


def test_a_location_is_served_with_its_genes_ranked_for_its_copy_change() -> None:
    # The gain spans SMAD4 whole and has a breakpoint in TCF4 and MBD1.
    location = SvGeneLocation(location="exonic", genes=[overlap("MBD1"), overlap("TCF4"), overlap("SMAD4", whole=True)])
    references = {
        "MBD1": GeneReference(links("MBD1", modes=["AR"]), None),
        "TCF4": GeneReference(links("TCF4", gene_dosage=dosage(hi=3)), None),
        "SMAD4": GeneReference(links("SMAD4", gene_dosage=dosage(ts=3)), None),
    }

    loss = ranked_location(location, references, "loss")
    gain = ranked_location(location, references, "gain")

    assert genes_of(loss.genes) == ["TCF4", "MBD1", "SMAD4"]
    assert {gene.ranked_dosage for gene in loss.genes} == {"haploinsufficiency"}
    assert genes_of(gain.genes) == ["TCF4", "SMAD4", "MBD1"]
    assert [gene.ranked_dosage for gene in gain.genes] == ["haploinsufficiency", "triplosensitivity", "haploinsufficiency"]
    # The location as read keeps its genomic order.
    assert [gene.gene for gene in location.genes] == ["MBD1", "TCF4", "SMAD4"]


def test_the_gene_references_facts_are_read_once_for_every_gene_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[Any] = []

    async def disease_links(_session: Any, *, symbols: list[str]) -> list[GeneDiseaseLinksOut]:
        # As list_gene_disease_links answers: one entry per gene asked, whatever its case.
        asked.append(("links", symbols))
        genes: dict[str, str] = {}
        for symbol in symbols:
            if symbol.strip():
                genes.setdefault(symbol.strip().upper(), symbol.strip())
        return [links(symbol) for symbol in genes.values()]

    async def constraint(_session: Any, genes: list[Any], *, assembly_id: str | None) -> dict[str, dict]:
        asked.append(("constraint", [key for key, _symbol, _id in genes], assembly_id))
        return {"NEDD4L": {"gene_pli": 0.99, "gene_missense_z": None}}

    monkeypatch.setattr(sv_gene_ranking, "list_gene_disease_links", disease_links)
    monkeypatch.setattr(sv_gene_ranking, "fetch_gene_constraint_metrics", constraint)

    references = asyncio.run(
        fetch_gene_references(None, assembly_id="asm", symbols=["MBD1", "NEDD4L", "mbd1", " "])  # type: ignore[arg-type]
    )

    assert asked == [("links", ["MBD1", "NEDD4L", "mbd1", " "]), ("constraint", ["MBD1", "NEDD4L"], "asm")]
    assert (references["NEDD4L"].pli, references["MBD1"].pli) == (0.99, None)
    # Every gene asked holds an entry: one the lookup gives none for, none of the facts.
    assert sorted(references) == ["", "MBD1", "NEDD4L"]
    blank = references[""].links
    assert (blank.dosage, blank.inheritance, blank.acmg_secondary_finding.status) == (None, [], "not_consulted")


def test_no_gene_asks_the_gene_reference_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    async def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("no gene to look up")

    monkeypatch.setattr(sv_gene_ranking, "list_gene_disease_links", refuse)
    monkeypatch.setattr(sv_gene_ranking, "fetch_gene_constraint_metrics", refuse)
    assert asyncio.run(fetch_gene_references(None, assembly_id="asm", symbols=[])) == {}  # type: ignore[arg-type]

