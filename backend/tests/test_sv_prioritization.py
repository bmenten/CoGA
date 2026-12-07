"""The SV ranking's score (``sv_prioritization``, the owner's decisions of 2 December 2026): what an
SV does to each gene it lies in, never its caller's gene list or pLI.

An SV over a gene's exons scores by its event (a loss 0.7, a gain 0.5, a breakend 0.6, an insertion
0.5, an inversion 0.45, any other 0.4), at least 0.9 in a dosage-sensitive gene, with 0.1 from three
changed genes and 0.2 from 25; one that lies in a gene but changes none 0.2; one outside every gene
0.15; never above 0.9; by its event alone without transcripts. The phenotype is matched on every gene
it lies in, else on the genes beside it. Synthetic genes only (``GENEA``…).
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services import clickhouse_family_variants as cfv
from backend.app.services.clickhouse_variant_records import StructuralVariantCall, StructuralVariantRecord
from backend.app.services.family_variant_filters import StructuralVariantQueryFilters
from backend.app.services.monarch_phenotype_score import GenePhenotypeScore
from backend.app.services.sv_copy_change import CopyChange
from backend.app.services.sv_gene_location import SvGeneLocation
from backend.app.services.sv_gene_ranking import GeneReference
from backend.app.services.sv_prioritization import (
    SvGenes,
    changes_gene,
    event_value,
    read_sv_genes,
    score_structural_variant,
    structural_pathogenicity_score,
)
from backend.app.services.variant_prioritization import MODE_DE_NOVO, MODE_DOMINANT_INCOMPLETE_PENETRANCE
from backend.tests._sv_fakes import (
    SV_SEARCH,
    gene_overlap,
    gene_reference,
    place_svs_in_genes,
    proband_family,
)

SEIZURE = "HP:0001250"


def _pathogenicity(
    sv_type: str,
    copy_change: CopyChange | None,
    location: SvGeneLocation | None,
    *references: GeneReference,
) -> float:
    genes = SvGenes(
        locations={} if location is None else {"sv": location},
        references={
            gene.gene.upper(): next(
                (reference for reference in references if reference.links.symbol == gene.gene),
                gene_reference(gene.gene),
            )
            for gene in (location.genes if location else [])
        },
        flanking={},
    )
    return structural_pathogenicity_score(
        sv_type=sv_type, copy_change=copy_change, location=genes.located("sv", copy_change)
    )


def _exonic(*genes: str, whole: bool = False) -> SvGeneLocation:
    return SvGeneLocation("exonic", [gene_overlap(gene, whole=whole) for gene in genes])


def _intronic(*genes: str) -> SvGeneLocation:
    return SvGeneLocation("intronic", [gene_overlap(gene, exons=()) for gene in genes])


INTERGENIC = SvGeneLocation("intergenic")


# --- what an SV does to a gene -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("sv_type", "copy_change", "exons", "whole", "changes"),
    [
        ("DEL", "loss", (2,), False, True),
        ("DEL", "loss", (), False, False),  # in an intron
        ("DUP", "gain", (1, 2, 3, 4), True, True),
        ("BND", None, (), False, True),  # an end in an intron cuts the gene
        ("TRA", None, (3,), False, True),
        ("INV", None, (3,), False, True),  # an end in the gene
        ("INV", None, (1, 2, 3, 4), True, False),  # moved whole, intact
        ("INS", None, (2,), False, True),
        ("INS", None, (), False, False),
        ("CNV", None, (2,), False, False),  # its carriers keep their copies
        ("CPX", None, (2,), False, True),
    ],
)
def test_which_genes_an_sv_changes(
    sv_type: str, copy_change: CopyChange | None, exons: tuple[int, ...], whole: bool, changes: bool
) -> None:
    gene = gene_overlap("GENEA", exons=exons, whole=whole)
    assert changes_gene(gene, sv_type=sv_type, copy_change=copy_change) is changes


@pytest.mark.parametrize(
    ("sv_type", "copy_change", "value"),
    [
        ("DEL", "loss", 0.7),
        ("CNV", "loss", 0.7),
        ("DUP:TANDEM", "gain", 0.5),
        ("BND", None, 0.6),
        ("TRA", None, 0.6),
        ("INS:ME", None, 0.5),
        ("INV", None, 0.45),
        ("CPX", None, 0.4),
        (None, None, 0.4),
    ],
)
def test_an_sv_scores_by_its_event_where_it_changes_a_gene(
    sv_type: str | None, copy_change: CopyChange | None, value: float
) -> None:
    assert event_value(sv_type, copy_change) == value
    assert _pathogenicity(sv_type or "", copy_change, _exonic("GENEA")) == value


# --- where it lies -----------------------------------------------------------------------------


def test_an_sv_in_an_intron_scores_low_even_in_a_lof_intolerant_gene() -> None:
    assert _pathogenicity("DEL", "loss", _intronic("GENEA"), gene_reference("GENEA", 1.0)) == 0.2
    assert _pathogenicity("INS", None, _intronic("GENEA"), gene_reference("GENEA", 1.0)) == 0.2


def test_an_sv_outside_every_gene_scores_lowest_whatever_its_caller_names() -> None:
    assert _pathogenicity("DEL", "loss", INTERGENIC) == 0.15
    assert _pathogenicity("BND", None, INTERGENIC) == 0.15


def test_an_sv_that_changes_none_of_the_genes_it_lies_in_scores_as_in_a_gene() -> None:
    # An inversion holding two genes whole, its ends outside them.
    assert _pathogenicity("INV", None, _exonic("GENEA", "GENEB", whole=True), gene_reference("GENEA", 1.0)) == 0.2
    # A CNV whose carriers keep their copies.
    assert _pathogenicity("CNV", None, _exonic("GENEA"), gene_reference("GENEA", 1.0)) == 0.2


def test_without_transcripts_an_sv_scores_by_its_event_alone() -> None:
    assert _pathogenicity("DEL", "loss", None) == 0.7
    assert _pathogenicity("DUP", "gain", None) == 0.5
    assert _pathogenicity("BND", None, None) == 0.6
    assert _pathogenicity("CNV", None, None) == 0.4


# --- the gene's dosage sensitivity -------------------------------------------------------------


@pytest.mark.parametrize(
    ("reference", "pathogenicity"),
    [
        (gene_reference("GENEA", 0.2), 0.7),
        (gene_reference("GENEA", 0.9), 0.9),
        (gene_reference("GENEA", 0.99), 0.9),
        (gene_reference("GENEA", 1.5), 0.7),  # out of range: malformed
        (gene_reference("GENEA", hi=3), 0.9),
        (gene_reference("GENEA", hi=2), 0.9),
        (gene_reference("GENEA", hi=1), 0.7),
        (gene_reference("GENEA", hi=30), 0.7),  # autosomal recessive: not dosage sensitive
        (gene_reference("GENEA", ts=3), 0.7),  # a loss reads haploinsufficiency
    ],
)
def test_a_loss_of_a_dosage_sensitive_gene_scores_at_least_0_9(reference: GeneReference, pathogenicity: float) -> None:
    assert _pathogenicity("DEL", "loss", _exonic("GENEA"), reference) == pathogenicity


def test_a_gain_reads_triplosensitivity_for_a_gene_it_spans_whole() -> None:
    whole = SvGeneLocation("exonic", [gene_overlap("GENEA", exons=(1, 2, 3, 4), whole=True)])
    assert _pathogenicity("DUP", "gain", whole, gene_reference("GENEA", ts=3)) == 0.9
    assert _pathogenicity("DUP", "gain", whole, gene_reference("GENEA", ts=2)) == 0.9
    assert _pathogenicity("DUP", "gain", whole, gene_reference("GENEA", 0.99, hi=3)) == 0.5


@pytest.mark.parametrize(
    ("exons", "pathogenicity"),
    [
        ((2, 3), 0.9),  # inside the gene: it can knock it out (ACMG 2I)
        ((1, 2), 0.5),  # an end outside the gene, before it: a whole copy is left (2J, 2K)
        ((3, 4), 0.5),  # after it
    ],
)
def test_a_gain_over_part_of_a_gene_reads_its_haploinsufficiency_only_inside_it(
    exons: tuple[int, ...], pathogenicity: float
) -> None:
    location = SvGeneLocation("exonic", [gene_overlap("GENEA", exons=exons)])
    assert _pathogenicity("DUP", "gain", location, gene_reference("GENEA", 0.99)) == pathogenicity
    assert _pathogenicity("DUP", "gain", location, gene_reference("GENEA", hi=3)) == pathogenicity
    assert _pathogenicity("DUP", "gain", location, gene_reference("GENEA", ts=3)) == 0.5
    # A loss over the same exons reads it wherever its ends lie.
    assert _pathogenicity("DEL", "loss", location, gene_reference("GENEA", 0.99)) == 0.9


def test_a_break_in_a_lof_intolerant_gene_scores_as_its_loss() -> None:
    assert _pathogenicity("BND", None, _intronic("GENEA"), gene_reference("GENEA", 0.99)) == 0.9
    assert _pathogenicity("INV", None, _exonic("GENEA"), gene_reference("GENEA", hi=3)) == 0.9


def test_only_a_changed_gene_is_read_for_its_dosage() -> None:
    # The deletion covers GENEA's exons and lies in an intron of GENEB, the LoF-intolerant one.
    location = SvGeneLocation("exonic", [gene_overlap("GENEA"), gene_overlap("GENEB", exons=())])
    assert _pathogenicity("DEL", "loss", location, gene_reference("GENEB", 1.0)) == 0.7


# --- how many genes it changes -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("changed", "loss", "gain"),
    [(1, 0.7, 0.5), (2, 0.7, 0.5), (3, 0.8, 0.6), (24, 0.8, 0.6), (25, 0.9, 0.7), (40, 0.9, 0.7)],
)
def test_more_changed_genes_score_higher(changed: int, loss: float, gain: float) -> None:
    genes = [f"GENE{index}" for index in range(changed)]
    assert _pathogenicity("DEL", "loss", _exonic(*genes)) == pytest.approx(loss)
    assert _pathogenicity("DUP", "gain", _exonic(*genes, whole=True)) == pytest.approx(gain)


def test_only_changed_genes_count_and_no_sv_scores_above_0_9() -> None:
    # Three genes: exons of one, an intron of another.
    location = SvGeneLocation("exonic", [gene_overlap("GENEA"), gene_overlap("GENEB", exons=()), gene_overlap("GENEC")])
    assert _pathogenicity("DEL", "loss", location) == 0.7
    genes = [f"GENE{index}" for index in range(30)]
    assert _pathogenicity("DEL", "loss", _exonic(*genes), gene_reference("GENE0", 1.0)) == 0.9


# --- the genes its phenotype is matched on -----------------------------------------------------


def test_the_phenotype_is_matched_on_every_gene_it_lies_in_else_on_the_genes_beside_it() -> None:
    genes = SvGenes(
        locations={
            "exonic": SvGeneLocation("exonic", [gene_overlap("GENEA"), gene_overlap("GENEB", exons=())]),
            "intronic": _intronic("GENEC"),
            "intergenic": INTERGENIC,
            "alone": INTERGENIC,
        },
        references={},
        flanking={"intergenic": ["LEFT", "RIGHT"], "exonic": ["NEVER"]},
    )

    assert genes.phenotype_genes("exonic") == ["GENEA", "GENEB"]
    assert genes.phenotype_genes("intronic") == ["GENEC"]
    assert genes.phenotype_genes("intergenic") == ["LEFT", "RIGHT"]
    assert genes.phenotype_genes("alone") == []
    # Without transcripts nothing is known about the genes.
    assert genes.phenotype_genes("unplaced") == []
    assert genes.located("unplaced", "loss") is None


# --- the score ---------------------------------------------------------------------------------


def _scored(**overrides: Any):
    arguments: dict[str, Any] = dict(
        sv_type="DEL",
        copy_change="loss",
        location=None,
        control_af=1e-6,
        population_af=1e-6,
        segregation_modes=[MODE_DE_NOVO],
        phenotype_score=None,
    )
    return score_structural_variant(**{**arguments, **overrides})


def test_a_phenotype_match_raises_the_combined_score_not_the_variant_score() -> None:
    with_phenotype = _scored(phenotype_score=0.9)
    without = _scored()
    assert with_phenotype.combined_score > without.combined_score
    assert with_phenotype.variant_score == without.variant_score == 0.7


def test_a_common_event_scores_low() -> None:
    common = _scored(control_af=0.2, population_af=0.2, segregation_modes=[])
    assert common.frequency == 0.0
    assert common.combined_score < _scored(segregation_modes=[]).combined_score


def test_rarity_and_segregation_weigh_as_for_a_small_variant() -> None:
    scored = _scored(population_af=0.004, segregation_modes=[MODE_DOMINANT_INCOMPLETE_PENETRANCE])
    assert (scored.frequency, scored.segregation_weight) == (0.4, 0.7)
    assert scored.variant_score == pytest.approx(0.7 * 0.4 * 0.7)
    assert _scored(segregation_evaluated=False, segregation_modes=[]).segregation_weight == 1.0


# --- the ranking -------------------------------------------------------------------------------


def _sv(variant_id: str, sv_type: str, *, start: int, callers_genes: list[str]) -> StructuralVariantRecord:
    return StructuralVariantRecord(
        variant_key=None,
        variant_id=variant_id,
        chr="1",
        start=start,
        end=start + 5_000,
        sv_type=sv_type,
        source="test",
        remote_chr=None,
        remote_start=None,
        remote_end=None,
        sv_len=5_000,
        filters=["PASS"],
        gene_symbols=callers_genes,
        # The caller's pLI, which the score does not read.
        annotations=[{"pLI": "1.0"}],
        calls=[StructuralVariantCall(sample="PROBAND", gt="0/1", qual=None, read_support=None, filter="PASS")],
    )


# A deletion in an intron of a LoF-intolerant gene; one 3 kb beside it, which its caller lists the
# gene with; and one over the exons of three genes that are not.
INTRONIC = _sv("sv-intronic", "DEL", start=1_000_000, callers_genes=["GENEA"])
BESIDE = _sv("sv-beside", "DEL", start=2_000_000, callers_genes=["GENEA"])
THREE_GENES = _sv("sv-three-genes", "DEL", start=3_000_000, callers_genes=["GENEB", "GENEC", "GENED"])


@pytest.mark.asyncio
async def test_the_ranking_reads_the_genes_each_sv_lies_in_and_those_beside_one_outside_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: dict[str, list[str]] = {}
    longest_reads: list[str] = []
    longest_given: list[int | None] = []

    async def _longest(_session: Any, assembly_id: str) -> int:
        longest_reads.append(assembly_id)
        return 2_000_000

    async def _locations(
        _session: Any, *, assembly_id: str | None, records: Any, longest: int | None
    ) -> dict[str, SvGeneLocation]:
        longest_given.append(longest)
        asked["located"] = [record.variant_id for record in records]
        return {INTRONIC.variant_id: _intronic("GENEA"), BESIDE.variant_id: INTERGENIC}

    async def _references(_session: Any, *, assembly_id: str | None, symbols: Any) -> dict[str, GeneReference]:
        asked["references"] = list(symbols)
        return {"GENEA": gene_reference("GENEA", 1.0)}

    async def _flanking(
        _session: Any, *, assembly_id: str | None, records: Any, longest: int | None
    ) -> dict[str, list[str]]:
        longest_given.append(longest)
        asked["beside"] = [record.variant_id for record in records]
        return {BESIDE.variant_id: ["GENEZ"]}

    module = "backend.app.services.sv_prioritization."
    monkeypatch.setattr(module + "fetch_sv_gene_locations", _locations)
    monkeypatch.setattr(module + "fetch_gene_references", _references)
    monkeypatch.setattr(module + "fetch_flanking_genes", _flanking)
    monkeypatch.setattr(module + "longest_transcript", _longest)

    genes = await read_sv_genes(None, assembly_id="assembly-uuid", records=[INTRONIC, BESIDE, THREE_GENES])  # type: ignore[arg-type]

    # The assembly's longest transcript is read once, for both reads by locus.
    assert (longest_reads, longest_given) == (["assembly-uuid"], [2_000_000, 2_000_000])

    # The reference is read for the genes the SVs lie in, and the genes beside for the SV outside
    # them only; the SV the assembly's transcripts do not place reads none.
    assert asked == {
        "located": ["sv-intronic", "sv-beside", "sv-three-genes"],
        "references": ["GENEA"],
        "beside": ["sv-beside"],
    }
    assert [genes.phenotype_genes(sv.variant_id) for sv in (INTRONIC, BESIDE, THREE_GENES)] == [["GENEA"], ["GENEZ"], []]
    intronic = genes.located(INTRONIC.variant_id, None)
    assert intronic is not None and intronic.genes[0].pli == 1.0
    assert genes.located(THREE_GENES.variant_id, None) is None


async def _ranked(monkeypatch: pytest.MonkeyPatch, phenotype: dict[str, float]) -> dict[str, Any]:
    async def _rows(*_a: Any, **_k: Any) -> list[StructuralVariantRecord]:
        return [INTRONIC, BESIDE, THREE_GENES]

    async def _nothing(*_a: Any, **_k: Any) -> dict:
        return {}

    async def _no_ids(*_a: Any, **_k: Any) -> set:
        return set()

    async def _seizures(*_a: Any, **_k: Any) -> tuple[list[str], dict[str, str]]:
        return [SEIZURE], {SEIZURE: "Seizure"}

    asked: dict[str, set[str]] = {}

    async def _phenotype_scores(_session: Any, *, gene_symbols: set[str], patient_hpo_ids: list[str]) -> dict:
        asked["genes"] = set(gene_symbols)
        return {gene: GenePhenotypeScore(score=score, matched=[{"hpo_id": SEIZURE}]) for gene, score in phenotype.items()}

    monkeypatch.setattr(SV_SEARCH + "_fetch_structural_variant_rows", _rows)
    monkeypatch.setattr(SV_SEARCH + "_structural_record_matches", lambda *a, **k: True)
    monkeypatch.setattr(SV_SEARCH + "_affected_present_hpo", _seizures)
    monkeypatch.setattr(SV_SEARCH + "score_genes_for_hpo", _phenotype_scores)
    monkeypatch.setattr(SV_SEARCH + "list_matching_structural_variant_review_ids", _no_ids)
    monkeypatch.setattr(SV_SEARCH + "get_structural_variant_review_map", _nothing)
    monkeypatch.setattr(SV_SEARCH + "_fetch_structural_cytoband_map", _nothing)
    place_svs_in_genes(
        monkeypatch,
        {
            INTRONIC.variant_id: _intronic("GENEA"),
            BESIDE.variant_id: INTERGENIC,
            THREE_GENES.variant_id: _exonic("GENEB", "GENEC", "GENED"),
        },
        [gene_reference("GENEA", 1.0), gene_reference("GENEB", 0.3)],
        flanking={BESIDE.variant_id: ["GENEA", "GENEZ"]},
    )
    page = await cfv._prioritized_structural_variants_page(
        None,  # type: ignore[arg-type]
        context=proband_family(),
        filters=StructuralVariantQueryFilters(page=1, page_size=50),
        page=1,
        page_size=50,
        selected_samples=["PROBAND"],
    )
    return {"page": page, "asked": asked["genes"]}


@pytest.mark.asyncio
async def test_an_sv_over_exons_outranks_one_in_an_intron_or_beside_a_gene(monkeypatch: pytest.MonkeyPatch) -> None:
    ranked = await _ranked(monkeypatch, phenotype={})
    page = ranked["page"]

    assert [str(variant.id) for variant in page.variants] == ["sv-three-genes", "sv-intronic", "sv-beside"]
    scores = {str(variant.id): variant.priority.pathogenicity_score for variant in page.variants if variant.priority}
    assert scores == {"sv-three-genes": 0.8, "sv-intronic": 0.2, "sv-beside": 0.15}
    # The phenotype is matched on the genes each SV lies in, and beside the one outside them.
    assert ranked["asked"] == {"GENEA", "GENEB", "GENEC", "GENED", "GENEZ"}


@pytest.mark.asyncio
async def test_a_regulatory_sv_beside_a_gene_that_fits_the_phenotype_can_rise(monkeypatch: pytest.MonkeyPatch) -> None:
    ranked = await _ranked(monkeypatch, phenotype={"GENEZ": 0.9})
    page = ranked["page"]

    assert str(page.variants[0].id) == "sv-beside"
    priority = page.variants[0].priority
    assert priority is not None
    assert (priority.phenotype_gene, priority.phenotype_score) == ("GENEZ", 0.9)
    assert priority.pathogenicity_score == 0.15
    assert priority.combined_score == pytest.approx(0.5 * priority.variant_score + 0.5 * 0.9, abs=1e-4)
