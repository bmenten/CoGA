"""The second hit of an SV, read from its side (``sv_second_hit_pairs``, REQ-DIAG-003): which two SVs of one
gene make a pair, when two callers' calls are one SV, and what each SV of the page is given.

Which SV counts is decided before (``test_sv_second_hit_partners.py``), and which small variant pairs with
one is ``small_variant_sv_pairs``'s (``test_small_variant_sv_pairs.py``). All people, genes and variants are
synthetic.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

import pytest

from backend.app.core.clickhouse import ClientGone
from backend.app.schemas import VariantOut
from backend.app.services import sv_second_hit_pairs as pairs_module
from backend.app.services.analysis_scope import AnalysisScope
from backend.app.services.clickhouse_variant_records import (
    SmallVariantCall,
    SmallVariantRecord,
    SmallVariantSvPair,
    StructuralVariantCall,
)
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.family_variant_filters import SmallVariantQueryFilters
from backend.app.services.small_variant_inheritance_pairs import _family_pedigree
from backend.app.services.sv_copy_change import copy_change
from backend.app.services.sv_second_hit_pairs import (
    SvPairs,
    attach_page_second_hits,
    attach_second_hits,
    read_second_hits_by_row,
    read_sv_pairs,
    second_hits_by_row,
    structural_variant_pairs,
)
from backend.app.services.sv_second_hit_partners import PATIENT, SecondHitSv
from backend.tests._second_hit_fakes import family, in_gene, indexed_sv, not_found, sv_call

SINGLETON = family("PROBAND")
TRIO = family("PROBAND", parents={"PROBAND": ["MOTHER", "FATHER"]})
SIBLINGS = family("SIB1", "SIB2")
TRANS = ("trans", "segregation")
UNKNOWN = ("unknown", None)


def _sv(
    *calls: StructuralVariantCall,
    sv_type: str = "DEL",
    start: int = 1_000,
    end: int = 2_000,
    gene: str = "GENEA",
    not_counted: str | None = None,
    **fields: Any,
) -> SecondHitSv:
    record = indexed_sv(sv_type, start, end, *(calls or (sv_call("PROBAND"),)), **fields).record
    return SecondHitSv(
        record=record,
        overlap=in_gene(2, 3, gene=gene),
        copy_change=copy_change(sv_type, [(call.sample, call.gt, call.copy_number) for call in record.calls]),
        population_af=None,
        damages_gene=True,
        not_counted=not_counted,
        rows=frozenset({record.variant_key}),
    )


def _other(*calls: StructuralVariantCall, **fields: Any) -> SecondHitSv:
    """A deletion past the first one."""
    return _sv(*calls, **{"start": 5_000, "end": 6_000, **fields})


def _phases(context: FamilyMetadataContext, *svs: SecondHitSv) -> list[tuple[str, str | None]]:
    found = structural_variant_pairs({"GENEA": svs}, _family_pedigree(context))
    return [(pair.phase, pair.phase_evidence) for pair in found]


# One hit on each copy, carried by the same people as two small variants.


def test_a_deletion_from_each_parent_is_a_pair_in_trans() -> None:
    maternal = _sv(sv_call("PROBAND"), sv_call("MOTHER"), not_found("FATHER"))
    paternal = _other(sv_call("PROBAND"), not_found("MOTHER"), sv_call("FATHER"))
    assert _phases(TRIO, maternal, paternal) == [TRANS]


def test_two_svs_an_unaffected_parent_carries_are_no_pair() -> None:
    both = [sv_call("PROBAND"), sv_call("MOTHER"), not_found("FATHER")]
    assert _phases(TRIO, _sv(*both), _other(*both)) == []


def test_without_the_parents_the_phase_is_unknown_and_the_pair_listed() -> None:
    assert _phases(SINGLETON, _sv(), _other()) == [UNKNOWN]


@pytest.mark.parametrize(("genotype", "expected"), [("1|0", [("trans", "read")]), ("0|1", [])])
def test_the_reads_say_on_which_copy_each_lies(genotype: str, expected: list[tuple[str, str]]) -> None:
    first = _sv(sv_call("PROBAND", "0|1", phase_set=7))
    second = _other(sv_call("PROBAND", genotype, phase_set=7))
    assert _phases(SINGLETON, first, second) == expected


def test_every_affected_person_carries_both_each_on_one_copy() -> None:
    first = _sv(sv_call("SIB1"), sv_call("SIB2"))
    assert _phases(SIBLINGS, first, _other(sv_call("SIB1"), sv_call("SIB2"))) == [UNKNOWN]
    assert _phases(SIBLINGS, first, _other(sv_call("SIB1"))) == []
    assert _phases(SIBLINGS, first, _other(sv_call("SIB1"), sv_call("SIB2", "1/1"))) == []


def test_a_person_is_read_over_all_their_samples() -> None:
    context = family("PROBAND", "PROBAND-LR", same=[("PROBAND", "PROBAND-LR")])
    assert _phases(context, _sv(sv_call("PROBAND")), _other(sv_call("PROBAND-LR"))) == [UNKNOWN]


def test_a_mans_single_copy_of_x_makes_no_pair() -> None:
    siblings = family("SIB1", "SIB2", males=["SIB2"])
    calls = [sv_call("SIB1"), sv_call("SIB2")]
    places = {"chr": "X", "start": 31_000_000, "end": 31_001_000}, {"chr": "X", "start": 31_100_000, "end": 31_101_000}
    svs = [_sv(*calls, **place) for place in places]
    assert _phases(siblings, *svs) == []
    assert _phases(SIBLINGS, *svs) == [UNKNOWN]


@pytest.mark.parametrize("breakend_on_x", [True, False])
def test_a_breakend_between_x_and_the_gene_is_read_at_the_gene(breakend_on_x: bool) -> None:
    """A man has two copies of a gene on chromosome 1, whichever end of the breakend its record names."""
    context = family("PROBAND", parents={"PROBAND": ["MOTHER", "FATHER"]}, males=["PROBAND"])
    on_x, in_gene_1 = ("X", 31_000_000), ("1", 1_500)
    (chrom, place), (mate, mate_place) = (on_x, in_gene_1) if breakend_on_x else (in_gene_1, on_x)
    maternal = _sv(
        sv_call("PROBAND"), sv_call("MOTHER"), not_found("FATHER"),
        sv_type="BND", chr=chrom, start=place, end=place, remote_chr=mate, remote_start=mate_place,
    )
    paternal = _other(sv_call("PROBAND"), not_found("MOTHER"), sv_call("FATHER"))
    assert _phases(context, maternal, paternal) == [TRANS]


def test_two_breakends_in_a_gene_on_a_mans_x_are_no_pair() -> None:
    """Also when both are recorded at their other end, on a chromosome he has two copies of."""
    ends = {"sv_type": "BND", "remote_chr": "X"}
    svs = [
        _sv(chr="9", start=500, end=500, remote_start=31_000_000, **ends),
        _sv(chr="9", start=90_000, end=90_000, remote_start=31_100_000, **ends),
    ]
    assert _phases(family("PROBAND", males=["PROBAND"]), *svs) == []
    assert _phases(SINGLETON, *svs) == [UNKNOWN]


def test_an_sv_that_does_not_count_pairs_with_none() -> None:
    assert _phases(SINGLETON, _sv(), _other(not_counted="seen in 7 other families")) == []


# An SV inside a deletion has one copy left to lie on.


def test_a_homozygous_sv_inside_a_deletion_is_on_the_only_copy_left() -> None:
    outer, inner = _sv(end=9_000), _sv(sv_call("PROBAND", "1/1"), start=4_000, end=4_500)
    assert _phases(SINGLETON, outer, inner) == [("trans", "only_copy")]


def test_a_heterozygous_sv_inside_a_deletion_contradicts_it() -> None:
    assert _phases(SINGLETON, _sv(end=9_000), _sv(start=4_000, end=8_500)) == []


# Two callers' calls of one SV are one hit.

_SNIFFLES = {"source": "sniffles"}


@pytest.mark.parametrize(
    ("first", "second"),
    [
        pytest.param({}, {"end": 2_200, **_SNIFFLES}, id="a deletion over 80 % of the longer one"),
        pytest.param({}, {"sv_type": "CNV", "end": 2_010, "source": "hificnv"}, id="a loss called as a CNV"),
        pytest.param(
            {"sv_type": "INS", "end": 1_000, "sv_len": 300},
            {"sv_type": "INS", "start": 1_400, "end": 1_400, "sv_len": 280, **_SNIFFLES},
            id="an insertion 1 kb apart at most, of a like length",
        ),
        pytest.param(
            {"sv_type": "INS", "end": 1_000, "sv_len": 300},
            {"sv_type": "INS", "end": 1_000, **_SNIFFLES},
            id="an insertion whose length one caller does not give",
        ),
        pytest.param(
            {"sv_type": "DUP"},
            {"sv_type": "INS", "start": 2_010, "end": 2_010, "sv_len": 990, **_SNIFFLES},
            id="a duplication called as an insertion at its end",
        ),
        pytest.param(
            {"sv_type": "BND", "end": 1_000, "remote_chr": "9", "remote_start": 500},
            {"sv_type": "BND", "chr": "9", "start": 700, "end": 700, "remote_chr": "chr1", "remote_start": 1_100},
            id="a translocation from its other end",
        ),
        pytest.param(
            {}, {"sv_type": "BND", "end": 1_000, "remote_chr": "1", "remote_start": 2_020}, id="a deletion as a breakend"
        ),
        pytest.param({}, {"sv_type": "BND", "end": 1_000}, id="a breakend without its mate"),
    ],
)
def test_one_sv_two_callers_found_is_no_pair(first: Mapping[str, Any], second: Mapping[str, Any]) -> None:
    assert _phases(SINGLETON, _sv(**first), _sv(**second)) == []


@pytest.mark.parametrize(
    ("first", "second"),
    [
        pytest.param({}, {"start": 1_500, "end": 3_000}, id="deletions that overlap by less than 80 %"),
        pytest.param({}, {"sv_type": "DUP", "start": 950, "end": 1_950}, id="a loss and a gain"),
        pytest.param(
            {}, {"sv_type": "INS", "start": 950, "end": 950, "sv_len": 1_000}, id="a loss and an insertion"
        ),
        pytest.param({}, {"sv_type": "INV", "start": 950, "end": 1_950}, id="a deletion and an inversion"),
        pytest.param(
            {"sv_type": "INS", "end": 1_000, "sv_len": 300},
            {"sv_type": "INS", "end": 1_000, "sv_len": 900},
            id="insertions of another length",
        ),
        pytest.param(
            {"sv_type": "INS", "end": 1_000, "sv_len": 300},
            {"sv_type": "INS", "start": 2_500, "end": 2_500, "sv_len": 300},
            id="insertions more than 1 kb apart",
        ),
        pytest.param(
            {"sv_type": "BND", "end": 1_000, "remote_chr": "9", "remote_start": 500},
            {"sv_type": "BND", "end": 1_000, "remote_chr": "8", "remote_start": 500},
            id="translocations to two chromosomes",
        ),
    ],
)
def test_two_svs_at_one_place_stay_two(first: Mapping[str, Any], second: Mapping[str, Any]) -> None:
    assert _phases(SINGLETON, _sv(**first), _sv(**second)) == [UNKNOWN]


def test_svs_on_two_chromosomes_stay_two() -> None:
    # A gene has one place; a breakend is read at both of its ends, any other SV on its own chromosome.
    assert _phases(SINGLETON, _sv(), _sv(chr="2")) == [UNKNOWN]


# What each SV of the page is given.


def _small(variant_id: str = "1-500-A-T", *, start: int = 500) -> SmallVariantRecord:
    return SmallVariantRecord(
        variant_key=None,
        variant_id=variant_id,
        chr="1",
        start=start,
        end=start,
        ref="A",
        alt="T",
        source="clair3",
        rsid=None,
        filters=[],
        gene_symbols=["GENEA"],
        annotations=[{"gene": "GENEA", "impact": "HIGH", "hgvsc": "NM_1.1:c.5A>T", "hgvsp": "NP_1.1:p.Lys2Ter"}],
        calls=[SmallVariantCall(sample="PROBAND", gt="0/1", gq=40.0, dp=30, af=[], ad=[], ps=None)],
    )


def _small_pair(sv: SecondHitSv, record: SmallVariantRecord, phase: str = "unknown") -> SmallVariantSvPair:
    return SmallVariantSvPair(
        gene="GENEA",
        gene_id=None,
        record=record,
        sv=sv,
        phase=phase,
        phase_evidence="segregation" if phase == "trans" else None,
    )


def test_each_sv_is_given_its_partners_by_gene_those_in_trans_first() -> None:
    first, second = _sv(), _other(source="sniffles")
    early, late = _small(), _small("1-900-A-T", start=900)
    structural = structural_variant_pairs({"GENEA": [first, second]}, _family_pedigree(SINGLETON))
    found = second_hits_by_row(SvPairs([_small_pair(first, early), _small_pair(first, late, "trans")], structural))

    [gene] = found[first.record.variant_key]
    assert (gene.gene, [partner.variant_id for partner in gene.small_variants]) == ("GENEA", ["1-900-A-T", "1-500-A-T"])
    small = gene.small_variants[0]
    assert (small.hgvsc, small.hgvsp, small.phase, small.phase_evidence) == (
        "NM_1.1:c.5A>T",
        "NP_1.1:p.Lys2Ter",
        *TRANS,
    )
    [other] = gene.structural_variants
    assert (other.variant_id, other.source, other.sv_type, other.start, other.copy_change) == (
        second.record.variant_id,
        "sniffles",
        "DEL",
        5_000,
        "loss",
    )
    [gene] = found[second.record.variant_key]
    assert gene.small_variants == []
    assert [partner.variant_id for partner in gene.structural_variants] == [first.record.variant_id]


def test_an_sv_over_two_genes_has_the_second_hits_of_each() -> None:
    wide_a = _sv()
    wide_b = replace(wide_a, overlap=in_gene(1, 1, gene="GENEB"))
    svs = {"GENEB": [wide_b, _other(gene="GENEB")], "GENEA": [wide_a, _other()]}
    structural = structural_variant_pairs(svs, _family_pedigree(SINGLETON))
    found = second_hits_by_row(SvPairs([], structural))
    assert [gene.gene for gene in found[wide_a.record.variant_key]] == ["GENEA", "GENEB"]
    # The gene whose other copy is known to be hit comes first.
    known = second_hits_by_row(SvPairs([_small_pair(wide_b, _small(), "trans")], structural))
    assert [gene.gene for gene in known[wide_a.record.variant_key]] == ["GENEB", "GENEA"]


def _row(sv: SecondHitSv) -> VariantOut:
    record = sv.record
    return VariantOut.model_validate(
        {"id": record.variant_id, "chr": record.chr, "start": record.start, "end": record.end, "type": record.sv_type}
    )


def test_a_page_whose_second_hits_were_not_read_says_so() -> None:
    sv = _sv()
    row = _row(sv)
    assert attach_second_hits([sv.record], [row], None) is True
    assert row.second_hit_genes is None
    assert attach_second_hits([sv.record], [row], {}) is False
    assert row.second_hit_genes == []


# The reading.


class _Reading:
    """The stores ``read_sv_pairs`` reads: the SVs it is given, and the small variants, with what it asked."""

    def __init__(self, svs: Mapping[str, Sequence[SecondHitSv]], small: Sequence[SmallVariantRecord] = ()) -> None:
        self.svs, self.small = svs, small
        self.genes: Any = "not asked"
        self.small_asked: list[tuple[FamilyMetadataContext, SmallVariantQueryFilters, Any]] = []

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def _svs(_session: Any, _context: Any, *, use: Any, carriers: Any, genes: Any) -> Any:
            assert use is PATIENT and carriers == (("PROBAND",),)
            self.genes = genes
            return self.svs

        async def _small(context: Any, filters: Any, *, include_variant_ids: Any) -> Any:
            self.small_asked.append((context, filters, include_variant_ids))
            return list(self.small)

        async def _release(_session: Any, _assembly: str) -> Any:
            return type("Read", (), {"release": "2026-12-01"})

        async def _uncounted(_session: Any) -> Any:
            return ["family-control"]

        monkeypatch.setattr(pairs_module, "read_second_hit_svs", _svs)
        monkeypatch.setattr(pairs_module, "_fetch_small_variant_rows", _small)
        monkeypatch.setattr(pairs_module, "clinvar_coga_read", _release)
        monkeypatch.setattr(pairs_module, "uncounted_families", _uncounted)


def _read(context: FamilyMetadataContext = SINGLETON, **asked: Any) -> SvPairs:
    return asyncio.run(read_sv_pairs(None, context, **{"genes": None, **asked}))  # type: ignore[arg-type]


def test_the_small_variants_are_read_by_the_shared_cut_offs_in_the_genes_of_the_svs_that_count(monkeypatch) -> None:
    reading = _Reading({"GENEA": [_sv()], "GENEB": [_sv(gene="GENEB", not_counted="only in an intron")]}, [_small()])
    reading.install(monkeypatch)
    found = _read(genes={"GENEA", "GENEB"})
    assert reading.genes == {"GENEA", "GENEB"}
    [(_, filters, variant_ids)] = reading.small_asked
    assert (filters.gene, filters.max_gnomad_popmax_af, filters.keep_spliceai) == ("GENEA", 0.02, 0.2)
    assert (filters.clinvar_coga_release, filters.uncounted_families, variant_ids) == (
        "2026-12-01",
        ["family-control"],
        None,
    )
    assert [(pair.record.variant_id, pair.phase) for pair in found.small] == [("1-500-A-T", "unknown")]


def test_only_the_small_variants_of_the_analysis_in_view_are_read(monkeypatch) -> None:
    """The SV page of a family with one analysis with SVs names none: its scope is chosen by its SVs, and the
    other analysis's small variants are left out all the same."""
    scope = AnalysisScope(
        analysis="long_read_wgs", left_out={"small_variants": frozenset({"deepvariant"})}, kind="structural_variants"
    )
    assert scope.left_out_sources("small_variants") == frozenset()
    reading = _Reading({"GENEA": [_sv()]})
    reading.install(monkeypatch)
    _read(family("PROBAND", scope=scope))
    [(context, _, _)] = reading.small_asked
    assert context.scope.left_out_sources("small_variants") == {"deepvariant"}


def test_no_small_variant_is_read_where_none_can_pair(monkeypatch) -> None:
    reading = _Reading({"GENEA": [_sv(not_counted="only in an intron")]})
    reading.install(monkeypatch)
    _read()
    reading.svs = {"GENEA": [_sv(), _other()]}
    assert len(_read(small_variant_ids=[]).structural) == 1
    assert reading.small_asked == []
    _read(small_variant_ids={"b", "a"})
    assert reading.small_asked[0][2] == ["a", "b"]


def test_second_hits_that_cannot_be_read_are_not_none_found(monkeypatch, caplog) -> None:
    async def _fails(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("GENEA 1-500-A-T")

    monkeypatch.setattr(pairs_module, "read_second_hit_svs", _fails)
    assert asyncio.run(read_second_hits_by_row(None, SINGLETON, genes=None)) is None  # type: ignore[arg-type]
    assert "GENEA" not in caplog.text

    async def _gone(*_args: Any, **_kwargs: Any) -> Any:
        raise ClientGone

    monkeypatch.setattr(pairs_module, "read_second_hit_svs", _gone)
    with pytest.raises(ClientGone):
        asyncio.run(read_second_hits_by_row(None, SINGLETON, genes=None))  # type: ignore[arg-type]


def test_a_page_without_svs_reads_nothing(monkeypatch) -> None:
    monkeypatch.setattr(pairs_module, "read_second_hit_svs", None)
    assert asyncio.run(attach_page_second_hits(None, SINGLETON, [], [])) is False  # type: ignore[arg-type]
