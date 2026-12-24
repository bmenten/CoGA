"""What ClinGen's dosage curation says of a CNV (``cnv_dosage``): the regions and genes its CNV
classification suggests section 2 from, the regions that can make it benign, and what could not be
read. Synthetic regions and genes only.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from typing import Any

import pytest

from backend.app.schemas import CnvDosageOut
from backend.app.schemas.signed_record_base import SnapshotClinicalCnvRelease
from backend.app.services import cnv_dosage as module
from backend.app.services.clickhouse_variant_records import StructuralVariantCall, StructuralVariantRecord
from backend.app.schemas.common import CopyChange
from backend.app.services.cnv_dosage import cnv_dosage, compared_dosage, read_cnv_dosage, record_copy_change
from backend.app.services.compound_het_phase import FamilyPedigree
from backend.app.services.sv_gene_location import Locus, SvGeneLocation, Transcript, gene_location
from backend.app.services.sv_gene_ranking import GeneReference
from backend.app.services.sv_known_cnv_regions import KnownCnvRegion
from backend.tests._sv_fakes import gene_overlap, gene_reference

_PEDIGREE = FamilyPedigree(assembly_name="GRCh38")
_KNOWLEDGEBASE = SnapshotClinicalCnvRelease(
    source="clinical-cnv-kb", release="v2.1", release_date=None, source_url=None, loaded_at="2026-11-01", records=512
)
_FILE = "2026-11-01"  # the release of ClinGen's dosage file every gene here was looked up in


def _region(label: str, start: int, end: int, **fields: Any) -> KnownCnvRegion:
    values: dict[str, Any] = {"recurrent": False, "hi_score": None, "ts_score": None, "chr": "22", **fields}
    return KnownCnvRegion(id=label, label=label, start=start, end=end, cytoband=None, **values)


def _gene(symbol: str, pli: float | None = None, **dosage: Any) -> GeneReference:
    return gene_reference(symbol, pli, **{"dosage_release": _FILE, **dosage})


def _record(
    sv_type: str, start: int, end: int, chrom: str, calls: list[StructuralVariantCall]
) -> StructuralVariantRecord:
    return StructuralVariantRecord(
        variant_key=1,
        variant_id="sv-1",
        chr=f"chr{chrom}",
        start=start,
        end=end,
        sv_type=sv_type,
        source="needlr",
        remote_chr=None,
        remote_start=None,
        remote_end=None,
        sv_len=None,
        filters=[],
        gene_symbols=[],
        annotations=[],
        calls=calls,
    )


def _cnv(
    sv_type: str = "DEL",
    start: int = 1_001,
    end: int = 2_000,
    *,
    chrom: str = "22",
    gt: str = "0/1",
    copies: int | None = None,
    regions: Iterable[KnownCnvRegion] | None = (),
    location: SvGeneLocation | None = SvGeneLocation("intergenic"),
    references: Iterable[GeneReference] = (),
    calls: list[StructuralVariantCall] | None = None,
    change: CopyChange | None = None,
) -> CnvDosageOut:
    record = _record(sv_type, start, end, chrom, calls if calls is not None else [_call("PROBAND", gt, copies)])
    facts = cnv_dosage(
        record,
        change=change if change is not None else record_copy_change(record, _PEDIGREE),
        location=location,
        references={reference.links.symbol: reference for reference in references},
        regions=None if regions is None else list(regions),
        knowledgebase=None if regions is None else _KNOWLEDGEBASE,
    )
    assert facts is not None
    return facts


def _call(sample: str, gt: str, copies: int | None = None) -> StructuralVariantCall:
    return StructuralVariantCall(sample=sample, gt=gt, qual=None, read_support=None, filter=None, copy_number=copies)


def _over(*genes: Any) -> SvGeneLocation:
    return SvGeneLocation("exonic", list(genes))


# --- regions -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "end", "complete"),
    [
        (1, 5_000, True),
        (1_101, 2_000, True),  # 90 % of the region exactly
        (1_102, 2_000, False),
        (1_501, 2_000, False),
        (2_000, 3_000, False),
    ],
)
def test_a_region_is_covered_whole_from_90_percent_of_it(start: int, end: int, complete: bool) -> None:
    [region] = _cnv(start=start, end=end, regions=[_region("A", 1_001, 2_000, hi_score=3)]).regions or []
    assert region.complete is complete


def test_a_loss_reads_haploinsufficiency_and_a_gain_triplosensitivity() -> None:
    regions = [
        _region("HI3", 1_001, 2_000, hi_score=3, ts_score=0),
        _region("TS3", 1_001, 2_000, hi_score=0, ts_score=3),
        _region("TWO", 1_001, 2_000, hi_score=2, ts_score=2),
        _region("ELSEWHERE", 1_001, 2_000, hi_score=3, ts_score=3, chr="21"),
        _region("BESIDE", 2_001, 3_000, hi_score=3, ts_score=3),
    ]
    assert [(region.label, region.score) for region in _cnv("DEL", regions=regions).regions or []] == [("HI3", 3)]
    assert [(region.label, region.score) for region in _cnv("DUP", regions=regions).regions or []] == [("TS3", 3)]


def test_a_recurrent_regions_score_is_the_one_its_dosage_curation_gives_it() -> None:
    # The knowledgebase holds a syndrome as its recurrent region, which carries no score, and as its
    # dosage curation, a few kb apart under one name: the scored record is the one named, so the
    # region never reads as one ClinGen gives no score.
    twin = _region("SYNDROME", 1_051, 2_100, recurrent=True)
    scored = _region("SYNDROME", 1_001, 2_000, hi_score=3, ts_score=1)
    other = _region("OTHER", 1_001, 8_000, recurrent=True)

    loss = _cnv("DEL", regions=[twin, scored, other]).regions or []
    gain = _cnv("DUP", regions=[twin, scored, other]).regions or []
    assert [(region.label, region.score) for region in loss] == [("SYNDROME", 3), ("OTHER", None)]
    assert [(region.label, region.score) for region in gain] == [("SYNDROME", 1), ("OTHER", None)]
    # A recurrent region ClinGen gives no score for the change reads as that, not as unknown.
    assert [(region.label, region.score) for region in _cnv("DEL", regions=[other]).regions or []] == [("OTHER", None)]


def test_a_region_whose_records_disagree_is_named_for_the_change_they_disagree_on() -> None:
    region = _region("A", 1_001, 2_000, ts_score=3, hi_disputed=True)
    assert [(entry.score, entry.disputed) for entry in _cnv("DEL", regions=[region]).regions or []] == [(None, True)]
    assert [(entry.score, entry.disputed) for entry in _cnv("DUP", regions=[region]).regions or []] == [(3, False)]


def test_without_a_knowledgebase_no_region_can_be_matched_and_with_one_none_was() -> None:
    assert (_cnv(regions=None).regions, _cnv(regions=None).knowledgebase) == (None, None)
    assert (_cnv(regions=[]).regions, _cnv(regions=[]).knowledgebase) == ([], _KNOWLEDGEBASE)


# --- genes -------------------------------------------------------------------------------------

_EXONS = ((1_000, 1_100), (2_000, 2_100), (3_000, 3_100))


@pytest.mark.parametrize(
    ("start", "end", "plus", "minus"),
    [
        (500, 5_000, "whole", "whole"),
        (500, 2_050, "five_prime", "three_prime"),
        (500, 1_050, "five_prime", "last_exon"),
        (2_500, 5_000, "last_exon", "five_prime"),
        (1_500, 5_000, "three_prime", "five_prime"),
        # Over every exon: from the 5' side into the last, and from the first past the 3' end.
        (500, 3_050, "five_prime", "three_prime"),
        (1_050, 5_000, "three_prime", "five_prime"),
        (1_050, 3_050, "inside", "inside"),
        (1_900, 2_200, "inside", "inside"),
        (1_200, 1_300, "intron", "intron"),
    ],
)
def test_the_part_of_a_gene_a_cnv_takes_is_read_from_its_ends_and_the_strand(
    start: int, end: int, plus: str, minus: str
) -> None:
    def part(strand: int, exons: tuple[tuple[int, int], ...] = _EXONS) -> str:
        transcript = Transcript("GENEA", "TX", "22", exons[0][0], strand, True, exons)
        location = gene_location([Locus("22", start, end)], [transcript])
        [gene] = _cnv(start=start, end=end, location=location, references=[_gene("GENEA", hi=3)]).genes or []
        return gene.part

    assert (part(1), part(-1)) == (plus, minus)


def test_a_gene_of_one_exon_is_cut_from_the_side_the_cnv_comes_from() -> None:
    def part(start: int, end: int, strand: int) -> str:
        transcript = Transcript("GENEA", "TX", "22", 1_000, strand, True, ((1_000, 2_000),))
        location = gene_location([Locus("22", start, end)], [transcript])
        [gene] = _cnv(start=start, end=end, location=location, references=[_gene("GENEA", hi=3)]).genes or []
        return gene.part

    assert (part(500, 1_500, 1), part(500, 1_500, -1)) == ("five_prime", "last_exon")
    assert (part(1_500, 2_500, 1), part(1_500, 2_500, -1)) == ("last_exon", "five_prime")


def test_the_genes_named_are_those_clingens_own_file_scores_3() -> None:
    location = _over(*(gene_overlap(symbol) for symbol in ("HI", "TS", "TWO", "COPY", "BARE")))
    references = [
        _gene("HI", hi=3),
        _gene("TS", ts=3),
        _gene("TWO", hi=2, ts=2),
        # dbNSFP's copy of the score is not ClinGen's file.
        _gene("COPY", hi=3, dosage_source="dbnsfp"),
        _gene("BARE"),
    ]
    loss = _cnv("DEL", location=location, references=references)
    gain = _cnv("DUP", location=location, references=references)
    assert [(gene.gene, gene.established) for gene in loss.genes or []] == [("HI", ["loss"])]
    # A gain can break a gene whose loss causes disease, and hold one whose gain does.
    assert [(gene.gene, gene.established) for gene in gain.genes or []] == [("HI", ["loss"]), ("TS", ["gain"])]


def test_genes_clingens_file_was_not_read_for_are_counted_and_its_releases_named() -> None:
    location = _over(gene_overlap("A"), gene_overlap("B"), gene_overlap("C", exons=()))
    facts = _cnv(location=location, references=[_gene("A"), _gene("B", dosage_release=None), _gene("C", dosage_release=None)])
    assert facts.genes_not_read == 2
    assert [release.release for release in facts.dosage_releases] == [_FILE]


@pytest.mark.parametrize("location", [None, SvGeneLocation("intergenic", complete=False)])
def test_genes_that_could_not_be_read_are_not_an_empty_list(location: SvGeneLocation | None) -> None:
    assert _cnv(location=location).genes is None


# --- constrained genes ---------------------------------------------------------------------------


def test_the_pli_is_read_of_every_gene_a_loss_hits_an_exon_of() -> None:
    location = _over(gene_overlap("A"), gene_overlap("B"), gene_overlap("LOW"), gene_overlap("INTRON", exons=()), gene_overlap("NONE"))
    references = [_gene("A", 0.9), _gene("B", 0.99), _gene("LOW", 0.89), _gene("INTRON", 1.0), _gene("NONE")]
    loss = _cnv("DEL", location=location, references=references)
    assert [(gene.gene, gene.pli) for gene in loss.constrained_genes] == [("A", 0.9), ("B", 0.99)]
    assert _cnv("DUP", location=location, references=references).constrained_genes == []


def test_the_pli_is_not_read_where_the_loss_hits_an_established_gene_or_region() -> None:
    location = _over(gene_overlap("A"), gene_overlap("HI", exons=()))
    references = [_gene("A", 0.99), _gene("HI", hi=3)]
    assert _cnv(location=location, references=references).constrained_genes == []
    region = _region("R", 2_000, 9_000, hi_score=3)
    alone = {"location": _over(gene_overlap("A")), "references": [_gene("A", 0.99)]}
    assert _cnv(regions=[region], **alone).constrained_genes == []
    # A recurrent region ClinGen does not score 3 for a loss is not established.
    assert len(_cnv(regions=[_region("R", 1_001, 2_000, recurrent=True)], **alone).constrained_genes) == 1


# --- regions whose loss or gain is unlikely to cause disease -------------------------------------

_BENIGN = [_region("QUIET", 1_001, 2_000, hi_score=40, ts_score=40)]


@pytest.mark.parametrize(
    ("start", "end", "held"), [(1_001, 2_000, True), (1_500, 1_600, True), (1_000, 1_999, False), (1_500, 2_001, False)]
)
def test_only_a_region_that_holds_the_whole_cnv_can_make_it_benign(start: int, end: int, held: bool) -> None:
    benign = _cnv(start=start, end=end, regions=_BENIGN).benign
    assert (benign is not None and [region.label for region in benign.regions]) == (["QUIET"] if held else False)
    # It is no region the CNV matches: the other list stays empty.
    assert _cnv(start=start, end=end, regions=_BENIGN).regions == []


def test_a_region_that_holds_the_cnv_and_is_scored_40_is_stated_once() -> None:
    # A recurrent region of score 40 that holds the whole CNV is the benign fact, not a second line
    # beside it saying that it suggests no criterion.
    regions = [_region("QUIET", 1_001, 2_000, hi_score=40, recurrent=True)]
    facts = _cnv("DEL", start=1_100, end=1_200, regions=regions)
    assert facts.regions == []
    assert facts.benign is not None and [region.label for region in facts.benign.regions] == ["QUIET"]
    # One the CNV reaches beyond is no benign region, and reads as the recurrent region it is.
    outside = _cnv("DEL", start=900, end=1_200, regions=regions)
    assert outside.benign is None
    assert [(region.label, region.score) for region in outside.regions or []] == [("QUIET", 40)]


def test_a_region_scored_40_for_the_other_change_says_nothing() -> None:
    region = _region("QUIET", 1_001, 2_000, hi_score=40)
    assert _cnv("DUP", regions=[region]).benign is None


@pytest.mark.parametrize(("ends", "cuts"), [(0, False), (1, True), (2, True)])
def test_a_gene_an_end_lies_in_is_cut_in_an_intron_too(ends: int, cuts: bool) -> None:
    held = {0: (1, 2, 3, 4), 1: (1, 2), 2: ()}[ends]
    location = SvGeneLocation("intronic" if not held else "exonic", [gene_overlap("A", exons=held, whole=not ends, ends_inside=ends)])
    benign = _cnv("DUP", regions=_BENIGN, location=location, references=[_gene("A")]).benign
    assert benign is not None and (benign.cuts_gene, benign.withheld) == (cuts, [])


@pytest.mark.parametrize(
    ("gt", "copies", "withheld"),
    [
        ("0/1", None, []),
        ("0|1", 1, []),
        ("./1", 1, []),
        ("1/1", None, ["no_copy_left"]),
        ("0/1", 0, ["no_copy_left"]),
        ("1", None, ["no_copy_left"]),
        # The call does not say whether the other copy is there.
        ("./1", None, ["copies_not_known"]),
        ("1/2", None, ["copies_not_known"]),
        ("./.", None, ["copies_not_known"]),
    ],
)
def test_a_loss_is_never_benign_where_a_carrier_may_have_no_copy_left(
    gt: str, copies: int | None, withheld: list[str]
) -> None:
    benign = _cnv("DEL", regions=_BENIGN, gt=gt, copies=copies).benign
    assert benign is not None and benign.withheld == withheld


def test_one_carrier_without_a_copy_is_enough_and_a_member_without_the_loss_says_nothing() -> None:
    calls = [_call("MOTHER", "0/1"), _call("FATHER", "0/0"), _call("SISTER", "1/1"), _call("PROBAND", "./1")]
    benign = _cnv(regions=_BENIGN, calls=calls).benign
    assert benign is not None and benign.withheld == ["no_copy_left"]
    # The copies left are asked of a loss alone.
    gain = _cnv("DUP", regions=_BENIGN, gt="1/1").benign
    assert gain is not None and gain.withheld == []


@pytest.mark.parametrize("chrom", ["X", "Y"])
def test_no_cnv_on_a_sex_chromosome_is_called_benign(chrom: str) -> None:
    region = _region("QUIET", 1_001, 2_000, hi_score=40, ts_score=40, chr=chrom)
    for sv_type in ("DEL", "DUP"):
        benign = _cnv(sv_type, chrom=chrom, regions=[region]).benign
        assert benign is not None and benign.withheld == ["sex_chromosome"]


def test_a_gene_or_region_scored_3_for_the_change_withholds_the_benign_criterion() -> None:
    location = _over(gene_overlap("HI", exons=()))
    references = [_gene("HI", hi=3)]
    loss = _cnv("DEL", regions=_BENIGN, location=location, references=references).benign
    gain = _cnv("DUP", regions=_BENIGN, location=location, references=references).benign
    # Scored 3 for a loss: a gain of it is another question.
    assert loss is not None and loss.withheld == ["established"]
    assert gain is not None and gain.withheld == []
    region = _cnv("DUP", regions=[*_BENIGN, _region("TS", 1_900, 5_000, ts_score=3)]).benign
    assert region is not None and region.withheld == ["established"]


@pytest.mark.parametrize(
    "unread",
    [
        {"location": None},
        {"location": _over(gene_overlap("A")), "references": [_gene("A", dosage_release=None)]},
        {"regions": [*_BENIGN, _region("DISPUTED", 1_500, 5_000, hi_disputed=True)]},
    ],
)
def test_what_could_not_be_read_withholds_the_benign_criterion(unread: dict[str, Any]) -> None:
    benign = _cnv(**{"regions": _BENIGN, **unread}).benign
    assert benign is not None and benign.withheld == ["not_read"]


def test_the_facts_read_the_copy_change_the_row_serves() -> None:
    # A CNV with one copy in the mother and three in her son is a loss on her row and a gain on his
    # (``VariantOut.copy_change``): each row reads ClinGen's curation for its own change, as its
    # known regions do. Whether a copy is left is read over every call all the same.
    regions = [_region("HI3", 1_001, 2_000, hi_score=3), _region("TS3", 1_001, 2_000, ts_score=3)]
    calls = [_call("MOTHER", "0/1", 1), _call("PROBAND", "0/1", 3)]
    both = {"sv_type": "CNV", "regions": regions, "calls": calls}
    assert [region.label for region in _cnv(**both).regions or []] == ["HI3"]
    assert [region.label for region in _cnv(**both, change="gain").regions or []] == ["TS3"]
    # An SV the row reads no copy change of has no facts to state.
    no_change = cnv_dosage(
        _record("CNV", 1_001, 2_000, "22", calls),
        change=None,
        location=None,
        references={},
        regions=regions,
        knowledgebase=None,
    )
    assert no_change is None


# --- the read, and what a drift compares ---------------------------------------------------------


def test_one_sv_is_read_on_what_its_assembly_holds_now(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[Any] = []

    async def references(_session: Any, *, assembly_id: str | None, symbols: list[str]) -> dict[str, GeneReference]:
        asked.append((assembly_id, symbols))
        return {"A": _gene("A", hi=3)}

    async def regions(_session: Any, *, assembly_id: str | None) -> list[KnownCnvRegion]:
        asked.append(assembly_id)
        return _BENIGN

    async def release(_session: Any, assembly_id: str | None) -> SnapshotClinicalCnvRelease:
        asked.append(assembly_id)
        return _KNOWLEDGEBASE

    monkeypatch.setattr(module, "fetch_gene_references", references)
    monkeypatch.setattr(module, "fetch_known_cnv_regions", regions)
    monkeypatch.setattr(module, "clinical_cnv_release", release)
    session: Any = None

    def read(sv_type: str) -> CnvDosageOut | None:
        record = StructuralVariantRecord(
            variant_key=1, variant_id="sv-1", chr="22", start=1_500, end=1_600, sv_type=sv_type, source="needlr",
            remote_chr=None, remote_start=None, remote_end=None, sv_len=None, filters=[], gene_symbols=[],
            annotations=[], calls=[_call("PROBAND", "0/1")],
        )
        return asyncio.run(
            read_cnv_dosage(session, record, _PEDIGREE, assembly_id="assembly-1", location=_over(gene_overlap("A")))
        )

    facts = read("DEL")
    assert asked == [("assembly-1", ["A"]), "assembly-1", "assembly-1"]
    assert facts is not None and [gene.gene for gene in facts.genes or []] == ["A"]
    assert facts.benign is not None and facts.benign.withheld == ["established"]
    # An SV that changes no copy has no dosage to read.
    assert read("INV") is None


def test_a_drift_compares_the_regions_and_genes_in_any_order() -> None:
    regions = [_region("A", 1_001, 2_000, hi_score=3), _region("B", 1_001, 2_050, recurrent=True)]
    genes = [gene_overlap("GENEA"), gene_overlap("GENEB")]
    references = [_gene("GENEA", hi=3), _gene("GENEB", hi=3)]
    one = _cnv(regions=regions, location=_over(*genes), references=references)
    other = _cnv(regions=regions[::-1], location=_over(*genes[::-1]), references=references)
    assert compared_dosage(one.model_dump()) == compared_dosage(other.model_dump())
    assert set(compared_dosage(None).values()) == {None}
    assert compared_dosage(None).keys() == compared_dosage(one.model_dump()).keys()
