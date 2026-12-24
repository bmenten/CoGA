"""Which SVs count as a second hit in a gene, and what is said of one that does not.

The rule sits in ``sv_second_hit_partners``. The family's index, the count of other families, the known CNV
regions and the reviews are stood in for here; ``test_sv_second_hit_integration.py`` reads them from the
real stores. The families, the genes and the SVs are synthetic.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Collection, Mapping, Sequence
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from backend.app.core.clickhouse import ClientGone
from backend.app.schemas import SvGeneOverlapBase, SvRecurrenceOut, SvSecondHitFilterOut
from backend.app.services import sv_second_hit_partners as partners
from backend.app.services.analysis_scope import AnalysisScope
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.family_variant_filters import SmallVariantQueryFilters
from backend.app.services.structural_variant_inheritance import sv_carriage
from backend.app.services.sv_gene_index_service import GeneSv, IndexedSv
from backend.app.services.sv_known_cnv_regions import KnownCnvRegion
from backend.app.services.sv_second_hit_partners import COUPLE, PATIENT, SecondHitSv, SecondHitUse
from backend.tests._second_hit_fakes import family, in_gene, indexed_sv, sv_call

_NO_SESSION: Any = None
PROBAND = family("PROBAND")
_IN_AN_EXON = in_gene(2, 3)


class _Stores:
    """What the rule reads beside the index: how many other families have each SV, the known CNV regions
    and the classes reviews give, by variant ID; and the SVs each was asked for."""

    def __init__(self) -> None:
        self.families: dict[str, int] = {}
        self.regions: list[KnownCnvRegion] | None = None
        self.own_classes: dict[str, tuple[str | None, list[str]]] = {}
        self.other_classes: dict[str, str] = {}
        self.counted: list[list[str]] = []
        self.reviewed: list[list[str]] = []


@pytest.fixture
def stores(monkeypatch: pytest.MonkeyPatch) -> _Stores:
    held = _Stores()

    async def uncounted(_session: Any) -> list[str]:
        return []

    async def families(_context: Any, records: Sequence[Any], _uncounted: Any) -> dict[str, SvRecurrenceOut]:
        held.counted.append([record.variant_id for record in records])
        return {
            record.variant_id: SvRecurrenceOut(other_families=held.families.get(record.variant_id, 0))
            for record in records
        }

    async def regions(_session: Any, *, assembly_id: str | None) -> list[KnownCnvRegion] | None:
        return held.regions

    async def own_reviews(_session: Any, *, variant_ids: Sequence[str], **_scope: Any) -> dict[str, Any]:
        held.reviewed.append(list(variant_ids))
        return {
            name: SimpleNamespace(classification=label, tags=tags)
            for name, (label, tags) in held.own_classes.items()
            if name in variant_ids
        }

    async def other_reviews(_session: Any, *, context: Any, variant_ids: Collection[str]) -> dict[str, list[Any]]:
        return {
            name: [SimpleNamespace(out=SimpleNamespace(classification=label))]
            for name, label in held.other_classes.items()
            if name in variant_ids
        }

    monkeypatch.setattr(partners, "uncounted_carriers", uncounted)
    monkeypatch.setattr(partners, "_fetch_structural_recurrence_map", families)
    monkeypatch.setattr(partners, "fetch_known_cnv_regions", regions)
    monkeypatch.setattr(partners, "get_structural_variant_review_map", own_reviews)
    monkeypatch.setattr(partners, "other_structural_variant_reviews", other_reviews)
    return held


def _index(monkeypatch: pytest.MonkeyPatch, genes: Mapping[str, Sequence[tuple[IndexedSv, SvGeneOverlapBase]]]) -> None:
    """Put ``genes``, the SVs of each gene, in the family's index."""

    async def current(_session: Any, _context: Any) -> None:
        return None

    async def read(_session: Any, *, family_uuid: str, genes: Collection[str] | None) -> dict[str, list[GeneSv]]:
        assert family_uuid == "family-uuid"
        return {gene: svs for gene, svs in stored.items() if genes is None or gene in genes}

    stored = {gene: [GeneSv(sv=sv, overlap=overlap) for sv, overlap in svs] for gene, svs in genes.items()}
    monkeypatch.setattr(partners, "ensure_family_sv_gene_index", current)
    monkeypatch.setattr(partners, "read_gene_svs", read)


def _read(
    monkeypatch: pytest.MonkeyPatch,
    *svs: IndexedSv | tuple[IndexedSv, SvGeneOverlapBase],
    context: FamilyMetadataContext = PROBAND,
    use: SecondHitUse = PATIENT,
) -> list[SecondHitSv]:
    """The SVs of one gene as the rule reads them, each over two of its exons but where said."""
    placed = [sv if isinstance(sv, tuple) else (sv, _IN_AN_EXON) for sv in svs]
    _index(monkeypatch, {"GENEA": placed})
    found = asyncio.run(
        partners.read_second_hit_svs(
            _NO_SESSION, context, use=use, carriers=context.people.affected, genes={"GENEA"}
        )
    )
    return found.get("GENEA", [])


def _reason(monkeypatch: pytest.MonkeyPatch, sv: Any, **reading: Any) -> str | None:
    [read] = _read(monkeypatch, sv, **reading)
    return read.not_counted


# 1. It damages the gene.


@pytest.mark.parametrize(
    ("sv_type", "overlap", "reason"),
    [
        ("DEL", in_gene(2), None),
        ("DEL:ME", in_gene(1, 2, 3, 4, 5), None),
        ("DEL", in_gene(introns=[2]), "only in an intron"),
        ("DUP", in_gene(2, 3), None),  # inside the gene: it breaks the copy it lies on
        ("DUP", in_gene(1, 2, 3, 4, 5), "a gain that leaves a working copy"),
        ("DUP", in_gene(1, 2), "a gain that leaves a working copy"),  # an end outside the gene
        ("DUP:TANDEM", in_gene(4, 5), "a gain that leaves a working copy"),
        ("DUP:TANDEM", in_gene(5, within=True), None),  # both ends in the last exon
        ("DUP", in_gene(1, of=1, within=True), None),  # or in the one exon of the gene
        ("DUP", in_gene(introns=[2]), "only in an intron"),
        ("INS", in_gene(3), None),
        ("INV", in_gene(3, 4, 5), None),
        ("INV", in_gene(1, 2, 3, 4, 5), "an inversion around the whole gene"),
        ("BND", in_gene(introns=[1]), None),  # a break in an intron cuts the gene
    ],
)
def test_an_sv_counts_only_where_it_damages_the_gene(
    monkeypatch, stores: _Stores, sv_type: str, overlap: SvGeneOverlapBase, reason: str | None
) -> None:
    [read] = _read(monkeypatch, (indexed_sv(sv_type, 1_000, 2_000, sv_call("PROBAND")), overlap))
    assert read.not_counted == reason
    assert read.damages_gene is (reason is None)


@pytest.mark.parametrize(
    ("copies", "change", "reason"),
    [
        (1, "loss", None),
        (None, "loss", None),  # no copy number stored: it may be a loss, and counts as one
        (2, None, "no copy lost or gained"),
        (3, "gain", None),
    ],
)
def test_a_cnv_is_read_by_the_copies_of_the_affected_person(
    monkeypatch, stores: _Stores, copies: int | None, change: str | None, reason: str | None
) -> None:
    # The mother's own copy number is of another change, and is not the patient's.
    context = family("PROBAND", parents={"PROBAND": ["MOTHER"]})
    sv = indexed_sv("CNV", 1_000, 2_000, sv_call("PROBAND", copy_number=copies), sv_call("MOTHER", copy_number=1))
    [read] = _read(monkeypatch, sv, context=context)
    assert (read.copy_change, read.not_counted) == (change, reason)


# 2. A person it is read for carries it.


def test_an_sv_of_a_relative_alone_does_not_count(monkeypatch, stores: _Stores) -> None:
    context = family("PROBAND", parents={"PROBAND": ["MOTHER"]})
    sv = indexed_sv("DEL", 1_000, 2_000, sv_call("PROBAND", "0/0"), sv_call("MOTHER"))
    [read] = _read(monkeypatch, sv, context=context)
    assert (read.not_counted, read.damages_gene) == ("no affected person carries it", False)
    assert stores.counted == []  # nor is it looked up in the other families


def test_a_person_carries_it_in_any_of_their_samples(monkeypatch, stores: _Stores) -> None:
    context = family("BLOOD", "MUSCLE", same=[("BLOOD", "MUSCLE")])
    assert _reason(monkeypatch, indexed_sv("DEL", 1_000, 2_000, sv_call("MUSCLE")), context=context) is None


def test_an_sv_only_a_hidden_member_carries_is_not_shown(monkeypatch, stores: _Stores) -> None:
    hidden = indexed_sv("DEL", 1_000, 2_000, sv_call("HIDDEN"))
    shared = indexed_sv("DEL", 5_000, 6_000, sv_call("PROBAND"), sv_call("HIDDEN"), relatives={"HIDDEN": (5_010, 6_000)})
    [read] = _read(monkeypatch, hidden, shared)
    assert [call.sample for call in read.record.calls] == ["PROBAND"]
    assert read.record.relative_calls == ()


# 3. There is another copy to hit.


@pytest.mark.parametrize(
    ("chrom", "start", "male", "reason"),
    [
        ("X", 50_000_000, True, "a male has one copy of this gene"),
        ("X", 50_000_000, False, None),
        ("X", 1_000_000, True, None),  # in PAR1, on X and Y alike
        ("Y", 10_000_000, True, "a male has one copy of this gene"),
        ("MT", 8_000, False, "mitochondrial DNA has no second copy"),
    ],
)
def test_a_gene_with_one_copy_has_no_second_hit(
    monkeypatch, stores: _Stores, chrom: str, start: int, male: bool, reason: str | None
) -> None:
    context = family("PROBAND", males=["PROBAND"] if male else [])
    sv = indexed_sv("DEL", start, start + 500, sv_call("PROBAND"), chr=chrom)
    [read] = _read(monkeypatch, sv, context=context)
    assert (read.not_counted, read.damages_gene) == (reason, reason is None)


def test_an_affected_sister_has_a_second_copy_her_brother_lacks(monkeypatch, stores: _Stores) -> None:
    context = family("SON", "DAUGHTER", males=["SON"])
    sv = indexed_sv("DEL", 50_000_000, 50_001_000, sv_call("SON", "1/1"), sv_call("DAUGHTER"), chr="X")
    assert _reason(monkeypatch, sv, context=context) is None


@pytest.mark.parametrize(
    ("chrom", "start", "reason"),
    [("X", 50_000_000, None), ("MT", 8_000, "mitochondrial DNA has no second copy")],
)
def test_the_one_copy_of_a_man_counts_for_a_couple(
    monkeypatch, stores: _Stores, chrom: str, start: int, reason: str | None
) -> None:
    sv = indexed_sv("DEL", start, start + 500, sv_call("PROBAND", "1/1"), chr=chrom)
    assert _reason(monkeypatch, sv, context=family("PROBAND", males=["PROBAND"]), use=COUPLE) == reason


# 4. The call is sure enough.


@pytest.mark.parametrize(
    ("call", "reason"),
    [
        ({"read_support": 4}, None),
        ({"read_support": 3}, "3 supporting reads"),
        ({"read_support": 1}, "1 supporting read"),
        ({"read_support": None}, None),  # the caller gives no reads
        ({"filter": "PASS"}, None),
        ({"filter": "LowQual"}, "flagged LowQual by its caller"),
    ],
)
def test_a_weak_call_does_not_count(monkeypatch, stores: _Stores, call: dict[str, Any], reason: str | None) -> None:
    [read] = _read(monkeypatch, indexed_sv("DEL", 1_000, 2_000, sv_call("PROBAND", **call)))
    # It damages the gene all the same: it was left out for its quality.
    assert (read.not_counted, read.damages_gene) == (reason, True)


@pytest.mark.parametrize("source", ["wisecondorx", "qdnaseq"])
def test_a_loss_seen_by_depth_alone_is_a_hint(monkeypatch, stores: _Stores, source: str) -> None:
    sv = indexed_sv("DEL", 1_000, 900_000, sv_call("PROBAND", "./1", read_support=None), source=source)
    [read] = _read(monkeypatch, sv)
    assert (read.not_counted, read.damages_gene) == ("seen by depth alone, a hint", True)


def test_one_sure_call_is_enough_and_a_relatives_is_none(monkeypatch, stores: _Stores) -> None:
    weak = sv_call("SIB1", read_support=2)
    siblings = family("SIB1", "SIB2")
    assert _reason(monkeypatch, indexed_sv("DEL", 1_000, 2_000, weak, sv_call("SIB2")), context=siblings) is None
    child = family("SIB1", parents={"SIB1": ["MOTHER"]})
    with_mother = indexed_sv("DEL", 1_000, 2_000, weak, sv_call("MOTHER"))
    assert _reason(monkeypatch, with_mother, context=child) == "2 supporting reads"


# 5. It is rare enough.


@pytest.mark.parametrize(
    ("use", "population_af", "families", "reason"),
    [
        (PATIENT, None, 3, None),  # no population frequency: the families decide
        (PATIENT, 0.0099, 3, None),
        (PATIENT, 0.01, 0, "population frequency 1.0%"),
        (PATIENT, 0.0099, 4, "seen in 4 other families"),
        (COUPLE, 0.05, 40, None),
        (COUPLE, 0.051, 0, "population frequency 5.1%"),
    ],
)
def test_each_use_has_its_own_limit(
    monkeypatch, stores: _Stores, use: SecondHitUse, population_af: float | None, families: int, reason: str | None
) -> None:
    sv = indexed_sv("DEL", 1_000, 2_000, sv_call("PROBAND"), population_af=population_af)
    stores.families[sv.record.variant_id] = families
    [read] = _read(monkeypatch, sv, use=use)
    assert (read.not_counted, read.damages_gene) == (reason, True)
    # The other families are shown, but for an SV its population frequency already leaves out.
    assert read.other_families == (None if reason and reason.startswith("population") else families)


def _region(start: int, end: int, *, hi_score: int | None = 3) -> KnownCnvRegion:
    return KnownCnvRegion(
        id="r", label="Known", chr="1", start=start, end=end, cytoband=None, recurrent=False, hi_score=hi_score, ts_score=None
    )


_COMMON = indexed_sv("DEL", 1_000, 2_000, sv_call("PROBAND"), population_af=0.02, relatives={"PROBAND": (1_010, 2_000)})
_COMMON_ID = _COMMON.record.variant_id


@pytest.mark.parametrize(
    ("held", "counts"),
    [
        ({"regions": [_region(1_000, 3_000)]}, True),  # half of the known region
        ({"regions": [_region(1_000, 3_002)]}, False),
        ({"regions": [_region(1_000, 2_000, hi_score=1)]}, False),
        ({"own_classes": {_COMMON_ID: ("Likely pathogenic - class 4", [])}}, True),
        ({"own_classes": {_COMMON_ID: (None, ["acmg_class_5"])}}, True),
        ({"own_classes": {_COMMON_ID: ("VUS - class 3", [])}}, False),
        ({"own_classes": {"1-1010-2000-DEL": ("Pathogenic - class 5", [])}}, True),  # on its other row
        ({"other_classes": {_COMMON_ID: "Pathogenic - class 5"}}, True),
        ({"other_classes": {_COMMON_ID: "Benign - class 1"}}, False),
    ],
)
def test_a_known_syndrome_and_class_4_or_5_count_however_common(
    monkeypatch, stores: _Stores, held: dict[str, Any], counts: bool
) -> None:
    for name, value in held.items():
        setattr(stores, name, value)
    assert _reason(monkeypatch, _COMMON) == (None if counts else "population frequency 2.0%")


def test_a_class_5_holds_for_every_callers_call_of_the_place(monkeypatch, stores: _Stores) -> None:
    callers = [
        indexed_sv("DEL", 1_000, 2_000, sv_call("PROBAND"), source=source, population_af=0.02)
        for source in ("hificnv", "needlr")
    ]
    stores.own_classes[callers[0].record.variant_id] = ("Pathogenic - class 5", [])
    assert [sv.not_counted for sv in _read(monkeypatch, *callers)] == [None, None]


def test_a_class_5_does_not_make_a_weak_call_count(monkeypatch, stores: _Stores) -> None:
    sv = indexed_sv("DEL", 1_000, 2_000, sv_call("PROBAND", read_support=2), population_af=0.02)
    stores.own_classes[sv.record.variant_id] = ("Pathogenic - class 5", [])
    assert _reason(monkeypatch, sv) == "2 supporting reads"


def test_only_the_svs_that_pass_the_rest_are_looked_up(monkeypatch, stores: _Stores) -> None:
    rare = indexed_sv("DEL", 1_000, 2_000, sv_call("PROBAND"))
    common = indexed_sv("DEL", 3_000, 4_000, sv_call("PROBAND"), population_af=0.2)
    weak = indexed_sv("DEL", 5_000, 6_000, sv_call("PROBAND", read_support=1))
    _read(monkeypatch, rare, common, weak)
    assert stores.counted == [[rare.record.variant_id]]
    assert stores.reviewed == [[common.record.variant_id]]


# The analysis in view, and one SV in several files.


def test_only_the_analysis_in_view_is_read(monkeypatch, stores: _Stores) -> None:
    scope = AnalysisScope(analysis="lr_wgs", left_out={"structural_variants": frozenset({"sniffles"})})
    here = indexed_sv("DEL", 1_000, 2_000, sv_call("PROBAND"))
    there = indexed_sv("DEL", 3_000, 4_000, sv_call("PROBAND"), source="sniffles")
    read = _read(monkeypatch, here, there, context=replace(PROBAND, scope=scope))
    assert [sv.record.variant_id for sv in read] == [here.record.variant_id]


def test_one_sv_in_two_siblings_files_is_one_sv_with_one_verdict(monkeypatch, stores: _Stores) -> None:
    siblings = family("SIB1", "SIB2", parents={"SIB1": ["MOTHER"], "SIB2": ["MOTHER"]})
    places = {"SIB1": (1_000, 2_000), "SIB2": (1_020, 2_010), "MOTHER": (990, 2_000)}

    def own_file(sample: str, **fields: Any) -> IndexedSv:
        start, end = places[sample]
        others = {other: place for other, place in places.items() if other != sample}
        return indexed_sv("DEL", start, end, sv_call(sample, **fields), relatives=others, source="hificnv")

    [read] = _read(
        monkeypatch, own_file("SIB1", read_support=2), own_file("SIB2"), own_file("MOTHER"), context=siblings
    )
    # An affected person's place, the calls of all, and the surest of the siblings' calls.
    assert read.record.variant_id == "1-1000-2000-DEL"
    assert {call.sample for call in read.record.calls} == set(places)
    assert read.not_counted is None


def test_one_sv_in_two_files_is_read_on_the_row_that_damages_the_gene(monkeypatch, stores: _Stores) -> None:
    siblings = family("SIB1", "SIB2")
    first = indexed_sv(
        "DEL", 1_000, 2_000, sv_call("SIB1"), relatives={"SIB2": (1_000, 2_100)}, source="hificnv", population_af=0.001
    )
    second = indexed_sv(
        "DEL", 1_000, 2_100, sv_call("SIB2"), relatives={"SIB1": (1_000, 2_000)}, source="hificnv", population_af=0.03
    )
    [read] = _read(monkeypatch, (first, in_gene(introns=[2])), (second, in_gene(3)), context=siblings)
    assert read.overlap.exons == [3]
    # The highest frequency either row gives.
    assert read.not_counted == "population frequency 3.0%"


def test_a_parents_call_is_matched_to_the_childs_never_to_the_other_parents(monkeypatch, stores: _Stores) -> None:
    # The mother's call is the child's SV, and the father's is the mother's, but not the child's: the SV
    # page reads it as maternal.
    trio = family("PROBAND", parents={"PROBAND": ["MOTHER", "FATHER"]})
    child, mother, father = (1_000, 2_000), (1_150, 2_050), (1_300, 2_100)
    rows = [
        indexed_sv("DEL", *child, sv_call("PROBAND"), relatives={"MOTHER": mother}, source="hificnv"),
        indexed_sv("DEL", *mother, sv_call("MOTHER"), relatives={"PROBAND": child, "FATHER": father}, source="hificnv"),
        indexed_sv("DEL", *father, sv_call("FATHER"), relatives={"MOTHER": mother}, source="hificnv"),
    ]
    [deletion, fathers] = _read(monkeypatch, *rows, context=trio)
    assert [sv_carriage(deletion.record, (parent,)) for parent in ("MOTHER", "FATHER")] == ["carrier", "unknown"]
    assert fathers.not_counted == "no affected person carries it"


def test_two_rows_of_one_person_are_read_on_the_surer_call(monkeypatch, stores: _Stores) -> None:
    # One caller placed the insertion twice in one sample, 40 bases apart, the weaker call first.
    places = [(1_000, 1_000), (1_040, 1_040)]
    weak, sure = (
        indexed_sv("INS", *place, sv_call("PROBAND", read_support=reads), relatives={"PROBAND": other}, source="sniffles")
        for place, other, reads in ((places[0], places[1], 2), (places[1], places[0], 20))
    )
    [read] = _read(monkeypatch, weak, sure)
    assert read.not_counted is None
    assert [call.read_support for call in read.record.calls] == [20]


def test_two_callers_calls_of_one_place_stay_two_svs(monkeypatch, stores: _Stores) -> None:
    read = _read(
        monkeypatch,
        indexed_sv("DEL", 1_000, 2_000, sv_call("PROBAND"), source="needlr"),
        indexed_sv("DEL", 1_000, 2_000, sv_call("PROBAND"), source="hificnv"),
    )
    assert [sv.record.source for sv in read] == ["hificnv", "needlr"]


# The filter "Also hit by an SV".


def _resolve(filters: SmallVariantQueryFilters) -> SvSecondHitFilterOut | None:
    reading = asyncio.run(partners.read_search_second_hits(_NO_SESSION, PROBAND, filters, ranked=False))
    return partners.resolve_sv_hit_genes(filters, reading)


def test_the_filter_keeps_the_genes_with_an_sv_that_counts_and_says_what_it_left_out(
    monkeypatch, stores: _Stores
) -> None:
    counted = indexed_sv("DEL", 1_000, 2_000, sv_call("PROBAND"))
    weak = indexed_sv("DEL", 3_000, 4_000, sv_call("PROBAND", read_support=1))
    gain = indexed_sv("DUP", 5_000, 9_000, sv_call("PROBAND"))
    whole = in_gene(1, 2, 3, 4, 5)
    _index(
        monkeypatch,
        {
            "GENEB": [(counted, _IN_AN_EXON), (weak, _IN_AN_EXON)],
            "GENEA": [(counted, _IN_AN_EXON)],
            "GENEC": [(weak, _IN_AN_EXON)],
            "GENED": [(gain, whole)],
        },
    )
    filters = SmallVariantQueryFilters(page=1, page_size=10, require_sv_second_hit=True, sv_hit_genes=["STALE"])
    # Each SV once, in however many genes it lies; a gain of a whole gene damages none and is not
    # reported as left out.
    assert _resolve(filters) == SvSecondHitFilterOut(svs=1, left_out=1)
    assert filters.sv_hit_genes == ["GENEA", "GENEB"]


def test_a_search_without_the_filter_reads_no_sv(monkeypatch) -> None:
    async def never(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("the SVs were read")

    monkeypatch.setattr(partners, "read_second_hit_svs", never)
    filters = SmallVariantQueryFilters(page=1, page_size=10, sv_hit_genes=["STALE"])
    assert _resolve(filters) is None
    assert filters.sv_hit_genes == []


def test_the_filter_refuses_the_search_when_the_svs_cannot_be_read(monkeypatch, caplog) -> None:
    async def fails(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("PROBAND 0/1")

    monkeypatch.setattr(partners, "read_second_hit_svs", fails)
    with caplog.at_level(logging.WARNING), pytest.raises(HTTPException) as refused:
        _resolve(SmallVariantQueryFilters(page=1, page_size=10, require_sv_second_hit=True))
    assert refused.value.status_code == 503
    assert "could not be read" in refused.value.detail
    assert "PROBAND" not in caplog.text


@pytest.mark.parametrize(
    ("search", "ranked", "reads"),
    [
        ({"inheritance": "compound_het"}, False, True),
        ({"inheritance": "recessive"}, False, True),
        ({"inheritance": "all_compound_het_grouped"}, False, True),
        ({"require_sv_second_hit": True}, False, True),
        ({}, True, True),
        # The page reads the genes of its own variants.
        ({}, False, False),
        ({"inheritance": "de_novo_dominant"}, False, False),
    ],
)
def test_a_search_that_pairs_ranks_or_filters_on_svs_reads_them_in_every_gene(
    monkeypatch, search: dict[str, Any], ranked: bool, reads: bool
) -> None:
    asked: list[dict[str, Any]] = []

    async def read(_session: Any, _context: Any, **kwargs: Any) -> dict[str, Any]:
        asked.append(kwargs)
        return {}

    monkeypatch.setattr(partners, "read_second_hit_svs", read)
    filters = SmallVariantQueryFilters(page=1, page_size=10, **search)
    reading = asyncio.run(partners.read_search_second_hits(_NO_SESSION, PROBAND, filters, ranked=ranked))
    assert reading == (partners.SecondHitReading({}) if reads else None)
    assert asked == ([{"use": PATIENT, "carriers": (("PROBAND",),), "genes": None}] if reads else [])


def test_svs_that_cannot_be_read_are_said_to_be_missing(monkeypatch, caplog) -> None:
    async def fails(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("PROBAND 0/1")

    monkeypatch.setattr(partners, "read_second_hit_svs", fails)
    with caplog.at_level(logging.WARNING):
        reading = asyncio.run(partners.read_patient_second_hits(_NO_SESSION, PROBAND, genes={"GENEA"}))
    assert (reading.svs, reading.unavailable) == ({}, True)
    assert "not read" in caplog.text and "PROBAND" not in caplog.text


def test_a_search_whose_client_has_gone_is_no_failure(monkeypatch, caplog) -> None:
    # It is answered and audited as the client's leaving (499), never as SVs that could not be read.
    async def stopped(*_args: Any, **_kwargs: Any) -> None:
        raise ClientGone

    monkeypatch.setattr(partners, "read_second_hit_svs", stopped)
    with caplog.at_level(logging.WARNING), pytest.raises(ClientGone):
        _resolve(SmallVariantQueryFilters(page=1, page_size=10, require_sv_second_hit=True))
    assert caplog.text == ""
