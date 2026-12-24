"""The findings of a carrier screen's two partners from each data type, and the weight of each
(``couple_findings``, REQ-CARR-005). The repeat and Paraphase calls take CoGA's own way through the
family tables, against the shipped catalogues; the variant reads are stood in for
(``integration/test_couple_screen_integration.py`` reads the stores). Samples and values are synthetic.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.schemas import FindingReviewOut
from backend.app.schemas.tracks import ParaphaseGeneResultOut, ParaphaseMetricOut, ParaphaseRegionInfoOut, ParaphaseSampleResultOut
from backend.app.schemas.tracks import FamilyParaphaseTableOut, UnansweredLociOut, UnansweredLocusOut
from backend.app.services import couple_findings
from backend.app.services.clickhouse_variant_records import PanelFilterConstraints, SmallVariantCall, SmallVariantRecord
from backend.app.services.couple_rule import CoupleFinding
from backend.app.services.requested_panels import CARRIER_PANEL
from backend.app.services.repeat_expansion_queries import get_family_repeat_expansion_table_response
from backend.app.services.sv_gene_location import Locus, SvGeneLocation
from backend.app.services.sv_second_hit_partners import SecondHitSv
from backend.app.services.unanswered_loci import CatalogueLocus
from backend.tests._repeat_fakes import Allele, RowsSession, family_context, stored_repeat_call
from backend.tests._second_hit_fakes import family, in_gene, indexed_sv, sv_call

_NO_SESSION: Any = None
_COUPLE = (("WOMAN",), ("MAN",))
_UUIDS = {"WOMAN": "00000000-0000-4000-8000-000000000001", "MAN": "00000000-0000-4000-8000-000000000002"}


def test_the_limits_are_those_of_the_expanded_carrier_screening_preset() -> None:
    # smallVariantSearch.test.ts holds the preset to the same file, so that the page and the screen's gene
    # cards list the same small variants.
    preset = json.loads(
        (Path(__file__).parents[2] / "frontend/src/pages/families/__tests__/fixtures/carrier-screen-limits.json").read_text()
    )
    limits = couple_findings._small_variant_limits()
    assert preset == {
        "panel_name": CARRIER_PANEL,
        "impact": ", ".join(limits.impact),
        "max_gnomad_af": str(limits.max_gnomad_af),
        "max_gnomad_popmax_af": str(limits.max_gnomad_popmax_af),
        "clinvar_pathogenic_override": str(limits.clinvar_pathogenic_override).lower(),
        "exclude_clinvar": ", ".join(limits.exclude_clinvar),
        "max_callset_families": str(limits.max_callset_families),
    }
    assert limits.expanded_carrier_screening is True


# --- Small variants ---


def _small(variant_id: str, *, woman: str = "0/0", man: str = "0/0", gene: str | None = "GENEA", chrom: str = "1") -> SmallVariantRecord:
    return SmallVariantRecord(
        variant_key=None,
        variant_id=variant_id,
        chr=chrom,
        start=60_000_000,
        end=60_000_000,
        ref="A",
        alt="G",
        source="clair3",
        rsid=None,
        filters=[],
        gene_symbols=[gene] if gene else [],
        annotations=[{"gene": gene, "hgvsc": "NM_1:c.1A>G"}] if gene else [],
        calls=[
            SmallVariantCall(sample=sample, gt=gt, gq=None, dp=None, af=[], ad=[], ps=None)
            for sample, gt in (("WOMAN", woman), ("MAN", man))
        ],
    )


class _Reads:
    """What the small-variant reading asks the stores for."""

    def __init__(self) -> None:
        self.passing: list[SmallVariantRecord] = []
        self.by_id: list[SmallVariantRecord] = []
        self.clinvar: dict[str, str] = {}
        self.reviews: list[dict[str, Any]] = []
        self.asked: list[dict[str, Any]] = []


@pytest.fixture
def reads(monkeypatch: pytest.MonkeyPatch) -> _Reads:
    held = _Reads()

    async def rows(_context: Any, filters: Any, **asked: Any) -> list[SmallVariantRecord]:
        held.asked.append({"filters": filters, **asked})
        wanted = asked.get("include_variant_ids")
        return list(held.passing) if wanted is None else [row for row in held.by_id if row.variant_id in wanted]

    async def reviews(_session: Any, *, table: str, **_asked: Any) -> list[dict[str, Any]]:
        return [row for row in held.reviews if row.get("table", "small_variant_reviews") == table]

    async def release(_session: Any, _assembly: Any) -> Any:
        return SimpleNamespace(release="2026-12")

    async def values(_read: Any, records: list[SmallVariantRecord]) -> dict[str, Any]:
        return {record.variant_id: held.clinvar.get(record.variant_id) for record in records}

    async def nobody(_session: Any) -> list[str]:
        return ["OTHER-PURPOSE"]

    monkeypatch.setattr(couple_findings, "_fetch_small_variant_rows", rows)
    monkeypatch.setattr(couple_findings, "read_scoped_reviews", reviews)
    monkeypatch.setattr(couple_findings, "clinvar_coga_read", release)
    monkeypatch.setattr(couple_findings, "clinvar_coga_by_variant", values)
    monkeypatch.setattr(couple_findings, "clinvar_classification", lambda value: value)
    monkeypatch.setattr(couple_findings, "uncounted_families", nobody)
    return held


def _review(variant_id: str, classification: str | None, *tags: str, table: str = "small_variant_reviews") -> dict[str, Any]:
    return {"variant_id": variant_id, "classification": classification, "tags": list(tags), "table": table}


def _small_findings(reads: _Reads) -> dict[str, CoupleFinding]:
    found = asyncio.run(
        couple_findings.small_variant_findings(
            _NO_SESSION, family("WOMAN", "MAN"), _COUPLE, PanelFilterConstraints(genes=("GENEA",))
        )
    )
    assert reads.asked[0]["filters"].uncounted_families == ["OTHER-PURPOSE"]
    assert reads.asked[0]["filters"].clinvar_coga_release == "2026-12"
    assert reads.asked[0]["panel_constraints"].genes == ("GENEA",)
    return {finding.key: finding for finding in found.findings}


@pytest.mark.parametrize(
    ("clinvar", "review", "weight", "basis", "set_aside"),
    [
        ("Pathogenic", None, "known", "ClinVar Pathogenic", False),
        ("Likely_pathogenic", None, "known", "ClinVar Likely pathogenic", False),
        ("Conflicting classifications of pathogenicity", None, "uncertain", None, False),
        (None, None, "uncertain", "not classified", False),
        # The analysis's own class goes before ClinVar's.
        ("Pathogenic", _review("v", "VUS"), "uncertain", "VUS - class 3", False),
        ("Pathogenic", _review("v", None, "acmg_class_2"), "not_counted", "Likely benign - class 2", True),
        ("Pathogenic", _review("v", None, "excluded"), "not_counted", "excluded in the review", True),
        ("Pathogenic", _review("v", "Pathogenic", "excluded"), "not_counted", "excluded in the review", True),
        ("Uncertain significance", _review("v", "Pathogenic"), "known", "Pathogenic - class 5", False),
        # A review without a class or the tag Exclude says nothing here.
        ("Pathogenic", _review("v", None, "report"), "known", "ClinVar Pathogenic", False),
    ],
)
def test_a_small_variant_weighs_by_the_class_of_the_analysis_then_by_clinvar(
    reads: _Reads, clinvar: str | None, review: dict[str, Any] | None, weight: str, basis: str | None, set_aside: bool
) -> None:
    reads.passing = [_small("v", woman="0/1")]
    reads.by_id = reads.passing
    reads.clinvar = {"v": clinvar} if clinvar else {}
    reads.reviews = [review] if review else []
    finding = _small_findings(reads)["v"]
    assert (finding.weight, finding.set_aside) == (weight, set_aside)
    assert basis is None or finding.basis == basis
    assert finding.name == "GENEA NM_1:c.1A>G"
    # Its place opens it on its page, whatever name the annotation gives the gene.
    assert finding.locus == "1:60000000-60000000"
    assert finding.carriers == {0: "0/1"}


def test_a_class_4_or_5_variant_is_read_whatever_its_impact_or_frequency(reads: _Reads) -> None:
    reads.by_id = [_small("common", man="1/1"), _small("other", woman="0/1")]
    reads.reviews = [_review("common", "Likely pathogenic"), _review("other", "VUS")]
    assert {key: finding.carriers for key, finding in _small_findings(reads).items()} == {"common": {1: "1/1"}}


def test_a_variant_no_partner_carries_or_without_a_gene_or_on_the_mtdna_is_no_finding(reads: _Reads) -> None:
    reads.passing = [_small("child"), _small("nowhere", woman="0/1", gene=None), _small("mt", woman="1/1", chrom="chrM")]
    assert _small_findings(reads) == {}


def test_a_variant_of_two_callsets_is_one_finding_of_every_partner_they_call(reads: _Reads) -> None:
    reads.passing = [_small("v", woman="0/1"), _small("v", man="0/1")]
    assert _small_findings(reads)["v"].carriers == {0: "0/1", 1: "0/1"}


def test_more_variants_than_are_read_are_said(reads: _Reads, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(couple_findings, "_SMALL_INHERITANCE_MAX_CANDIDATE_ROWS", 1)
    reads.passing = [_small("a", woman="0/1"), _small("b", woman="0/1")]
    found = asyncio.run(
        couple_findings.small_variant_findings(_NO_SESSION, family("WOMAN", "MAN"), _COUPLE, PanelFilterConstraints())
    )
    assert found.cut_short
    assert reads.asked[0]["limit"] == 2


# --- Structural variants ---


def _sv_findings(
    monkeypatch: pytest.MonkeyPatch,
    reads: _Reads,
    svs: dict[str, list[SecondHitSv]],
    genes: set[str],
    places: dict[str, Locus] | None = None,
) -> list[CoupleFinding]:
    async def second_hits(_session: Any, _context: Any, *, use: Any, carriers: Any, genes: list[str]) -> Any:
        assert use is couple_findings.COUPLE
        assert carriers == _COUPLE
        return {gene: found for gene, found in svs.items() if gene in genes}

    async def rows(_context: Any, _filters: Any, *, include_variant_ids: list[str]) -> list[Any]:
        records = {hit.record.variant_id: hit.record for found in svs.values() for hit in found}
        return [records[key] for key in include_variant_ids if key in records]

    async def gene_places(_session: Any, *, assembly_id: str, symbols: Any) -> dict[str, Locus]:
        assert (assembly_id, set(symbols)) == ("assembly-uuid", svs.keys() & set(symbols))
        return {gene: place for gene, place in (places or {}).items() if gene in symbols}

    async def gene_locations(_session: Any, *, assembly_id: str, records: list[Any]) -> dict[str, SvGeneLocation]:
        assert assembly_id == "assembly-uuid"
        return {
            record.variant_id: SvGeneLocation(
                location="exonic",
                genes=[in_gene(2, gene=gene) for gene, found in svs.items() if record in [hit.record for hit in found]],
            )
            for record in records
        }

    monkeypatch.setattr(couple_findings, "read_second_hit_svs", second_hits)
    monkeypatch.setattr(couple_findings, "fetch_gene_places", gene_places)
    monkeypatch.setattr(couple_findings, "fetch_sv_gene_locations", gene_locations)
    monkeypatch.setattr(couple_findings, "_fetch_structural_variant_rows", rows)
    return asyncio.run(
        couple_findings.structural_variant_findings(_NO_SESSION, family("WOMAN", "MAN"), _COUPLE, genes)
    )


def _second_hit(sv: Any, *, not_counted: str | None = None, damages: bool = True, af: float | None = None) -> SecondHitSv:
    return SecondHitSv(
        record=sv.record,
        overlap=in_gene(2),
        copy_change=None,
        population_af=af,
        damages_gene=damages,
        not_counted=not_counted,
        other_families=None if not_counted else 7,
    )


@pytest.mark.parametrize(
    ("not_counted", "classification", "weight", "basis"),
    [
        (None, None, "uncertain", "not classified"),
        (None, "Pathogenic", "known", "Pathogenic - class 5"),
        (None, "Benign", "not_counted", "Benign - class 1"),
        ("2 supporting reads", None, "not_counted", "not classified; not counted: 2 supporting reads"),
        ("2 supporting reads", "Benign", "not_counted", "Benign - class 1; not counted: 2 supporting reads"),
        # Class and rule disagree: never dropped, and never taken for known.
        ("2 supporting reads", "Pathogenic", "uncertain", "Pathogenic - class 5; not counted: 2 supporting reads"),
    ],
)
def test_an_sv_weighs_by_the_shared_rule_and_the_class_of_the_analysis(
    monkeypatch: pytest.MonkeyPatch,
    reads: _Reads,
    not_counted: str | None,
    classification: str | None,
    weight: str,
    basis: str,
) -> None:
    sv = indexed_sv("DEL", 1_000, 2_000, sv_call("WOMAN"), sv_call("MAN", "0/0"))
    if classification:
        reads.reviews = [_review(sv.record.variant_id, classification, table="structural_variant_reviews")]
    [finding] = _sv_findings(monkeypatch, reads, {"GENEA": [_second_hit(sv, not_counted=not_counted)]}, {"GENEA"})
    assert (finding.weight, finding.basis) == (weight, basis)
    assert finding.carriers == {0: "0/1"}
    assert finding.locus == "1:1000-2000"
    assert finding.other_families == (None if not_counted else 7)
    # A review alone sets it aside, not one of an SV the rule leaves out anyway.
    # A review answers for a weak call too: the gene is not left to assess for it.
    assert finding.set_aside == (classification == "Benign")


def test_an_sv_that_spares_the_gene_or_is_common_is_no_finding_unless_it_is_classed(
    monkeypatch: pytest.MonkeyPatch, reads: _Reads
) -> None:
    intron = indexed_sv("DEL", 1_000, 1_100, sv_call("MAN"))
    common = indexed_sv("DEL", 3_000, 4_000, sv_call("MAN"))
    svs = {
        "GENEA": [
            _second_hit(intron, damages=False, not_counted="only in an intron"),
            _second_hit(common, af=0.2, not_counted="population frequency 20.0%"),
        ]
    }
    assert _sv_findings(monkeypatch, reads, svs, {"GENEA"}) == []
    reads.reviews = [_review(intron.record.variant_id, "Likely pathogenic", table="structural_variant_reviews")]
    [finding] = _sv_findings(monkeypatch, reads, svs, {"GENEA"})
    assert (finding.key, finding.weight) == (intron.record.variant_id, "uncertain")


def test_a_review_made_on_the_other_partners_row_is_the_svs(monkeypatch: pytest.MonkeyPatch, reads: _Reads) -> None:
    sv = indexed_sv("DEL", 1_000, 2_000, sv_call("WOMAN"), relatives={"MAN": (1_005, 2_004)})
    reads.reviews = [
        _review(sv.record.variant_id, None, "report", table="structural_variant_reviews"),
        _review("1-1005-2004-DEL", "Pathogenic", table="structural_variant_reviews"),
    ]
    [finding] = _sv_findings(monkeypatch, reads, {"GENEA": [_second_hit(sv)]}, {"GENEA"})
    assert finding.weight == "known"


def test_a_classed_sv_off_the_panel_is_read_in_its_own_genes_and_no_second_time(
    monkeypatch: pytest.MonkeyPatch, reads: _Reads
) -> None:
    """The genes are those the SV lies in, not the caller's list, which may name none of them."""
    beside = indexed_sv("DEL", 1_000, 2_000, sv_call("WOMAN"))
    elsewhere = indexed_sv("DEL", 5_000, 6_000, sv_call("MAN"), gene_symbols=["NEIGHBOUR"])
    reads.reviews = [
        _review(sv.record.variant_id, "Pathogenic", table="structural_variant_reviews") for sv in (beside, elsewhere)
    ]
    svs = {"GENEA": [_second_hit(beside)], "GENEB": [_second_hit(beside)], "GENEC": [_second_hit(elsewhere)]}
    found = _sv_findings(monkeypatch, reads, svs, {"GENEA"})
    assert [(finding.key, finding.gene_names) for finding in found] == [
        (beside.record.variant_id, (("gene", "GENEA"),)),
        (elsewhere.record.variant_id, (("gene", "GENEC"),)),
    ]


def test_an_sv_is_x_linked_by_the_place_of_the_gene_it_hits(monkeypatch: pytest.MonkeyPatch, reads: _Reads) -> None:
    """A translocation whose row lies on chromosome 1 breaks DMD all the same, and a deletion that starts in
    the regions X and Y share may reach a gene beyond them: one partner is then enough."""
    broken = indexed_sv("BND", 1_000, 1_000, sv_call("WOMAN"), remote_chr="X", remote_start=32_000_000)
    from_par = indexed_sv("DEL", 2_000_000, 3_000_000, sv_call("MAN"), chr="X")
    places = {
        "GENEA": Locus("1", 500, 5_000),
        "DMD": Locus("X", 31_000_000, 33_000_000),
        "GENEPAR": Locus("X", 2_100_000, 2_200_000),
        "GENEX": Locus("X", 2_900_000, 2_950_000),
    }
    svs = {
        "GENEA": [_second_hit(broken)],
        "DMD": [_second_hit(broken)],
        "GENEPAR": [_second_hit(from_par)],
        "GENEX": [_second_hit(from_par)],
        "NOPLACE": [_second_hit(from_par)],
    }
    found = _sv_findings(monkeypatch, reads, svs, set(svs), places)
    assert {finding.gene_names[0][1]: finding.x_linked for finding in found} == {
        "GENEA": False,
        "DMD": True,
        "GENEPAR": False,
        "GENEX": True,
        # The reference gives the gene no symbol: by the SV's own place.
        "NOPLACE": False,
    }


# --- Paraphase ---


def _region(region_id: str, *, review: str | None = None, tags: tuple[str, ...] = (), **results: tuple[str, float | None]) -> FamilyParaphaseTableOut:
    """A Paraphase table of one region with each sample's status and the copy number it rests on."""
    region = next(
        region for region in couple_findings.load_paraphase_medical_regions() if region["region_id"] == region_id
    )
    field = (region["status_rule"] or {}).get("field", "total_cn")
    return FamilyParaphaseTableOut(
        genes=[
            ParaphaseGeneResultOut(
                gene_symbol=region_id,
                region_info=ParaphaseRegionInfoOut.model_construct(region_id=region_id),
                samples={
                    sample: ParaphaseSampleResultOut(
                        sample=sample,
                        clinical_status=status,
                        copy_number_metrics=[ParaphaseMetricOut(key=field, label=field, value=copies)],
                    )
                    for sample, (status, copies) in results.items()
                },
                review=FindingReviewOut(key=region_id, classification=review, tags=list(tags)) if review or tags else None,
            )
        ]
    )


@pytest.mark.parametrize(
    ("status", "weight"),
    [("carrier", "known"), ("pathogenic", "known"), ("review", "uncertain"), ("normal", None), ("no_call", None)],
)
def test_a_paraphase_status_is_a_finding_of_the_regions_couple_genes(status: str, weight: str | None) -> None:
    found = couple_findings.paraphase_findings(_region("smn1_smn2", WOMAN=(status, 1), MAN=("normal", 2)), _COUPLE)
    assert [finding.weight for finding in found] == ([weight] if weight else [])
    if found:
        assert found[0].name == "SMN1: 1 copy"
        assert found[0].gene_names == (("gene", "SMN1"),)
        assert found[0].carriers == {0: None}
        assert not found[0].x_linked


def test_a_result_that_does_not_answer_its_region_is_no_finding() -> None:
    """RCCX without its allele labels reads *review* where Paraphase gave nothing at all: the page says that
    the gene was not read, and lists no uncertain finding there."""
    table = _region("rccx", WOMAN=("review", None), MAN=("review", None))
    rccx = {"locus_id": "rccx", "name": "RCCX", "genes": ["CYP21A2"], "disease": "", "not_in_file": []}
    table.unanswered = UnansweredLociOut(
        loci=[UnansweredLocusOut(**rccx, no_call=["WOMAN"])], weak_evidence_loci=[], without_calls=[], targeted=False
    )
    assert [finding.carriers for finding in couple_findings.paraphase_findings(table, _COUPLE)] == [{1: None}]


def test_a_region_without_a_couple_rule_is_not_read_for_a_couple() -> None:
    assert couple_findings.paraphase_findings(_region("pms2", WOMAN=("review", 3), MAN=("review", 3)), _COUPLE) == []


def test_a_region_on_the_x_chromosome_is_x_linked() -> None:
    [finding] = couple_findings.paraphase_findings(_region("f8", MAN=("review", 2)), _COUPLE)
    assert finding.x_linked


@pytest.mark.parametrize(("copies", "minor"), [(3, True), (2, False), (1, False)])
def test_three_of_the_four_alpha_globin_copies_are_a_minor_loss(copies: int, minor: bool) -> None:
    status = "carrier" if copies > 1 else "pathogenic"
    [finding] = couple_findings.paraphase_findings(_region("hba", WOMAN=(status, copies)), _COUPLE)
    assert finding.minor is minor
    assert {value for _, value in finding.gene_names} == {"HBA1", "HBA2"}


@pytest.mark.parametrize(
    ("review", "tags", "weight", "basis", "set_aside"),
    [
        ("carrier", (), "known", "Paraphase: carrier; reviewed as Carrier", False),
        ("normal", (), "not_counted", "Paraphase: carrier; reviewed as Normal", True),
        (None, ("excluded",), "not_counted", "Paraphase: carrier; excluded in the review", True),
        (None, ("report",), "known", "Paraphase: carrier", False),
    ],
)
def test_the_familys_review_of_a_region_is_shown_and_sets_aside_only_as_normal_or_excluded(
    review: str | None, tags: tuple[str, ...], weight: str, basis: str, set_aside: bool
) -> None:
    [finding] = couple_findings.paraphase_findings(
        _region("smn1_smn2", review=review, tags=tags, WOMAN=("carrier", 1)), _COUPLE
    )
    assert (finding.weight, finding.basis, finding.set_aside) == (weight, basis, set_aside)


def test_a_partner_sampled_twice_is_read_by_the_worst_of_their_results() -> None:
    [finding] = couple_findings.paraphase_findings(
        _region("smn1_smn2", BLOOD=("review", 2), SALIVA=("carrier", 1)), (("BLOOD", "SALIVA"), ("MAN",))
    )
    assert (finding.weight, finding.name) == ("known", "SMN1: 1 copy")


def test_every_couple_gene_of_the_catalogue_is_a_gene_of_its_region() -> None:
    regions = couple_findings.paraphase_couple_regions()
    assert {"smn1_smn2", "rccx", "hba", "f8"} <= regions.keys()
    for region in regions.values():
        assert set(region["couple"]["genes"]) <= set(region["genes"])


# --- Repeats ---


def _repeats(locus_id: str, *, weak: bool = False, woman: list[Allele] | None = None, man: list[Allele] | None = None) -> list[CoupleFinding]:
    context = family_context(
        (_UUIDS["WOMAN"], "WOMAN", "mother", False, "female"), (_UUIDS["MAN"], "MAN", "father", False, "male")
    )
    rows = [
        stored_repeat_call(locus_id, alleles, sample_uuid=_UUIDS[sample])
        for sample, alleles in (("WOMAN", woman), ("MAN", man))
        if alleles is not None
    ]
    table = asyncio.run(get_family_repeat_expansion_table_response(RowsSession(rows), context=context))  # type: ignore[arg-type]
    locus = CatalogueLocus(locus_id=locus_id, name="", genes=(), disease="", weak_evidence=weak)
    return couple_findings.repeat_findings(table, [locus], _COUPLE, "GRCh38")


@pytest.mark.parametrize(
    ("count", "weight", "basis"),
    [
        (51, None, None),
        (52, "uncertain", "within 3 repeats of a premutation"),
        (54, "uncertain", "within 3 repeats of a premutation"),
        (55, "known", "premutation"),
        (199, "known", "premutation"),
        (300, "known", "pathogenic expansion"),
    ],
)
def test_an_fmr1_count_is_known_from_55_repeats_and_uncertain_from_52(
    count: int, weight: str | None, basis: str | None
) -> None:
    woman = _repeats("FXS_FMR1", woman=[30, count])
    man = _repeats("FXS_FMR1", man=[count])
    assert [finding.weight for finding in woman + man] == ([weight, weight] if weight else [])
    if weight:
        assert woman[0].basis == basis
        # The man's premutation is named as his: it is his daughters who get it.
        assert man[0].basis == f"{basis}, in a man"
        assert woman[0].name == f"FMR1: 30 / {count} repeats"
        assert woman[0].x_linked and man[0].x_linked


@pytest.mark.parametrize(
    ("locus_id", "alleles", "weights"),
    [
        ("FRDA_FXN", [9, 800], ["known"]),
        ("FRDA_FXN", [9, 9], []),
        # The grey zone is one repeat wide: a count beside it is near the pathogenic allele too.
        ("RCPS_EIF4A3", [8, 10], []),
        ("RCPS_EIF4A3", [8, 11], ["uncertain"]),
        ("RCPS_EIF4A3", [8, 13], ["uncertain"]),
        ("RCPS_EIF4A3", [8, 14], ["known"]),
        # Dominant, or dominant too: a disorder of the carrier, not of the couple's children alone.
        ("HD_HTT", [18, 42], []),
        ("SCA2_ATXN2", [22, 40], []),
        # No inheritance stated.
        ("aFTLD-U_GOLGA8A", [10, 300], []),
    ],
)
def test_only_a_recessive_or_x_linked_locus_is_read_for_a_couple(
    locus_id: str, alleles: list[Allele], weights: list[str]
) -> None:
    found = _repeats(locus_id, woman=alleles)
    assert [finding.weight for finding in found] == weights
    assert all(not finding.x_linked for finding in found)


def test_a_locus_with_weak_evidence_makes_a_disease_allele_uncertain_and_a_near_count_nothing() -> None:
    [finding] = _repeats("FXS_FMR1", weak=True, woman=[30, 60])
    assert (finding.weight, finding.basis) == ("uncertain", "premutation; weak evidence for the locus")
    assert _repeats("FXS_FMR1", weak=True, woman=[30, 53]) == []
