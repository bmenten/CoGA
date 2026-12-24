"""The signed record's check for small variants ClinVar calls (likely) pathogenic
(``signed_record_known_pathogenic``, REQ-TRACE-016), one case per rule: which alleles are named and with
what, which are only counted and under which reason, what can be a second hit, the ACMG list's mark, and
when there was no check. The stores are stood in for here; ``test_known_pathogenic_integration.py`` reads
real ones. All people, genes and variants are synthetic."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from backend.app.schemas.genes import GeneDiseaseLinksOut
from backend.app.schemas.signed_record_known_pathogenic import SnapshotKnownPathogenic
from backend.app.schemas.signed_record_searches import SnapshotMarkedSearches
from backend.app.services import signed_record_known_pathogenic as check
from backend.app.services.clickhouse_variant_records import SmallVariantCall, SmallVariantRecord
from backend.app.services.clinvar_coga import ClinvarCogaRead, locus_allele_keys
from backend.app.services.clinvar_release_store import ClinvarStoredAllele
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.marked_search_genes import MarkedGenes
from backend.app.services.sv_copy_change import copy_change
from backend.app.services.sv_second_hit_partners import PATIENT, SecondHitSv
from backend.tests._second_hit_fakes import family, in_gene, indexed_sv, not_found, sv_call

PROBAND = family("PROBAND")
TRIO = family("PROBAND", parents={"PROBAND": ["MOTHER", "FATHER"]})
SIBLINGS = family("SIB1", "SIB2")
RELEASE = date(2026, 12, 14)
TWO_STARS = "criteria_provided,_multiple_submitters,_no_conflicts"
ONE_STAR = "criteria_provided,_single_submitter"


def _calls(genotypes: dict[str, str], **fields: Any) -> list[SmallVariantCall]:
    values: dict[str, Any] = {"gq": 50, "dp": 30, "af": [0.5], "ad": [], "ps": None, **fields}
    return [SmallVariantCall(sample=sample, gt=gt, **values) for sample, gt in genotypes.items()]


def _record(
    genotypes: dict[str, str] | None = None,
    *,
    gene: str = "SYNA",
    chrom: str = "1",
    pos: int = 500,
    ref: str = "A",
    alt: str = "T",
    source: str = "germline",
    filters: Sequence[str] = ("PASS",),
    **call: Any,
) -> SmallVariantRecord:
    """A stored variant in ``gene``, heterozygous in PROBAND unless ``genotypes`` says otherwise."""
    variant_id = f"{chrom}-{pos}-{ref}-{alt}"
    return SmallVariantRecord(
        variant_key=hash(variant_id),
        variant_id=variant_id,
        chr=chrom,
        start=pos,
        end=pos + len(ref) - 1,
        ref=ref,
        alt=alt,
        source=source,
        rsid=None,
        filters=list(filters),
        gene_symbols=[gene] if gene else [],
        annotations=[{"gene": gene, "gene_id": f"ENSG-{gene}", "hgvsc": f"c.{pos}{ref}>{alt}"}] if gene else [],
        calls=_calls(genotypes or {"PROBAND": "0/1"}, **call),
    )


@dataclass
class _Stores:
    """What the stores answer: every pathogenic variant is an allele of the first ALT with two stars,
    unless ``classified`` says otherwise by (variant ID, ALT)."""

    pathogenic: list[SmallVariantRecord] = field(default_factory=list)
    classified: dict[tuple[str, str], tuple[str, str, tuple[str, ...]] | None] = field(default_factory=dict)
    second_hits: list[SmallVariantRecord] = field(default_factory=list)
    others: list[SmallVariantRecord] = field(default_factory=list)
    svs: dict[str, list[SecondHitSv]] | Exception = field(default_factory=dict)
    recessive: tuple[str, ...] = ()
    modes: dict[str, list[str]] = field(default_factory=dict)
    acmg: dict[str, dict[str, Any]] = field(default_factory=dict)
    marked: MarkedGenes = MarkedGenes(every_gene="no_marked_search")
    release: date | None = RELEASE
    # The samples that hold a call; None: the callsets read hold no variant.
    called: frozenset[str] | None = frozenset({"PROBAND", "MOTHER", "FATHER", "SIB1", "SIB2"})
    searches: list[str] = field(default_factory=list)

    def alleles(self) -> dict[int, ClinvarStoredAllele]:
        stored = {}
        for record in self.pathogenic:
            for alt, key in locus_allele_keys("GRCh38", (record.chr, record.start, record.ref, record.alt)):
                said = self.classified.get((record.variant_id, alt), ("Pathogenic", TWO_STARS, ()))
                if said is None or key is None:
                    continue
                classification, status, genes = said
                stored[key] = ClinvarStoredAllele(
                    variant_id=record.variant_id,
                    classification=classification,
                    classification_terms=(),
                    review_status=status,
                    variation_id=1,
                    included_only=False,
                    conditions=(),
                    conflicting=(),
                    genes=genes,
                    pathogenic_since=RELEASE if "athogenic" in classification else None,
                )
        return stored

    def link(self, symbol: str) -> GeneDiseaseLinksOut:
        modes = self.modes.get(symbol, ["AR"] if symbol in self.recessive else [])
        return GeneDiseaseLinksOut.model_validate(
            {
                "symbol": symbol,
                "monarch": [],
                "omim": [],
                "inheritance": [{"mode": mode, "label": mode, "evidence": []} for mode in modes],
                "dosage": None,
                "dosage_release": None,
                "acmg_secondary_finding": self.acmg.get(symbol, {"status": "not_listed"}),
            }
        )


@pytest.fixture
def stores(monkeypatch: pytest.MonkeyPatch) -> _Stores:
    held = _Stores()

    async def rows(_context: Any, filters: Any, *, every_callset: bool = False, include_variant_ids: Any = None) -> Any:
        assert every_callset
        if include_variant_ids is not None:
            held.searches.append("reviewed")
            return [record for record in held.others if record.variant_id in include_variant_ids]
        assert (filters.clinvar_coga_release, filters.sample_filters) == (RELEASE, [])
        if not filters.gene:
            held.searches.append("pathogenic")
            assert filters.clinvar == ["Pathogenic", "Likely_pathogenic"]
            return held.pathogenic
        held.searches.append(f"second hits in {filters.gene}")
        assert (filters.uncounted_families, filters.max_gnomad_af) == (["another-family"], 0.02)
        return held.second_hits

    async def svs(session: Any, _context: Any, *, use: Any, carriers: Any, genes: Any) -> Any:
        held.searches.append("SVs")
        # On a session of its own: the reading may commit it.
        assert (session, use) == ("own session", PATIENT) and carriers
        if isinstance(held.svs, Exception):
            raise held.svs
        return {gene: found for gene, found in held.svs.items() if gene in genes}

    @asynccontextmanager
    async def own_session() -> Any:
        yield "own session"

    async def links(_session: Any, *, symbols: Any) -> Any:
        return [held.link(symbol) for symbol in symbols]

    async def answer(value: Any) -> Any:
        return value

    monkeypatch.setattr(check, "_fetch_small_variant_rows", rows)
    monkeypatch.setattr(check, "read_second_hit_svs", svs)
    monkeypatch.setattr(check, "get_postgres_sessionmaker", lambda: own_session)
    monkeypatch.setattr(check, "list_gene_disease_links", links)
    monkeypatch.setattr(check, "clinvar_alleles", lambda _assembly, _release, keys: answer(
        {key: allele for key, allele in held.alleles().items() if key in keys}
    ))
    monkeypatch.setattr(check, "clinvar_coga_read", lambda *_args: answer(ClinvarCogaRead("GRCh38", held.release, True)))
    monkeypatch.setattr(check, "marked_search_genes", lambda *_args: answer(held.marked))
    monkeypatch.setattr(check, "uncounted_families", lambda _session: answer(["another-family"]))
    monkeypatch.setattr(check, "family_called_samples", lambda _context, source: answer(held.called))
    return held


def _review(variant_id: str, classification: str | None = None, **fields: Any) -> dict[str, Any]:
    return {"variant_id": variant_id, "classification": classification, "tags": [], "note": None, **fields}


def _check(
    context: FamilyMetadataContext = PROBAND,
    small_reviews: Sequence[dict[str, Any]] = (),
    structural_reviews: Sequence[dict[str, Any]] = (),
) -> SnapshotKnownPathogenic:
    session: Any = None
    return asyncio.run(
        check.known_pathogenic_variants(
            session,
            context,
            searches=SnapshotMarkedSearches(searches=[]),
            small_reviews=small_reviews,
            structural_reviews=structural_reviews,
        )
    )


def _counts(section: SnapshotKnownPathogenic) -> tuple[int, int, int]:
    left_out = section.left_out
    return left_out.fewer_stars, left_out.outside_searches, left_out.recessive_carriers


# Which alleles are named, and who carries them.


def test_a_variant_is_named_with_its_carriers_and_what_clinvar_says(stores: _Stores) -> None:
    stores.pathogenic = [_record({"PROBAND": "0/1", "MOTHER": "0/1"}, dp=31, af=[0.48], filters=["LowQual", "PASS"])]
    section = _check(TRIO)

    assert (section.status, section.clinvar_release, section.min_stars) == ("checked", "2026-12-14", 2)
    assert (section.every_gene, section.panels_not_held, _counts(section)) == ("no_marked_search", [], (0, 0, 0))
    [variant] = section.variants
    assert variant.model_dump() == {
        "variant_id": "1-500-A-T",
        "gene": "SYNA",
        "name": "SYNA c.500A>T",
        "genes": ["SYNA"],
        # The affected member alone, not the mother.
        "carriers": [
            {"sample": "PROBAND", "genotype": "0/1", "depth": 31, "fraction": 0.48, "failed_filters": ["LowQual"]}
        ],
        "clinvar": {"classification": "Pathogenic", "stars": 2},
        "second_hit": None,
        "secondary_finding": None,
        "reviewed": False,
    }


def test_one_affected_member_who_carries_it_is_enough(stores: _Stores) -> None:
    stores.pathogenic = [_record({"SIB1": "0/0", "SIB2": "0/1"}), _record({"SIB1": "0/1", "SIB2": "1/1"}, pos=600)]
    named = _check(SIBLINGS).variants
    assert [[carrier.sample for carrier in variant.carriers] for variant in named] == [["SIB2"], ["SIB1", "SIB2"]]


def test_every_member_is_read_where_none_is_affected(stores: _Stores) -> None:
    stores.pathogenic = [_record({"PERSON1": "0/0", "PERSON2": "0/1"})]
    [variant] = _check(family(unaffected=["PERSON1", "PERSON2"])).variants
    assert [carrier.sample for carrier in variant.carriers] == ["PERSON2"]


def test_a_variant_no_affected_member_carries_is_not_counted(stores: _Stores) -> None:
    stores.pathogenic = [_record({"PROBAND": "0/0", "MOTHER": "0/1"}), _record({"PROBAND": "./.", "MOTHER": "0/1"}, pos=600)]
    section = _check(TRIO)
    assert (section.status, section.variants, _counts(section)) == ("checked", [], (0, 0, 0))


def test_each_allele_of_a_record_is_judged_on_its_own(stores: _Stores) -> None:
    """Of A>G,T only T is pathogenic: the carrier of G alone is not named, and T's share of the reads
    is T's."""
    record = _record({"SIB1": "0/1", "SIB2": "1/2"}, alt="G,T", af=[0.3, 0.6])
    record.annotations = [
        {"gene": "SYNA", "hgvsc": "c.500A>G", "alt_allele": "G"},
        {"gene": "SYNA", "hgvsc": "c.500A>T", "alt_allele": "T"},
    ]
    stores.pathogenic = [record]
    stores.classified = {(record.variant_id, "G"): ("Benign", TWO_STARS, ())}
    [variant] = _check(SIBLINGS).variants
    assert variant.name == "SYNA c.500A>T"
    assert [(carrier.sample, carrier.fraction) for carrier in variant.carriers] == [("SIB2", 0.6)]

    # Both pathogenic: one entry each.
    stores.classified = {}
    assert [variant.name for variant in _check(SIBLINGS).variants] == ["SYNA c.500A>G", "SYNA c.500A>T"]


def test_the_share_of_the_reads_is_counted_where_the_caller_gives_none(stores: _Stores) -> None:
    stores.pathogenic = [_record(dp=None, af=[], ad=[30, 10]), _record(pos=600, dp=None, af=[], ad=[])]
    assert [
        (carrier.depth, carrier.fraction) for variant in _check().variants for carrier in variant.carriers
    ] == [(40, 0.25), (None, None)]


def test_a_carrier_only_a_second_callset_calls_is_named_with_the_filter_it_failed(stores: _Stores) -> None:
    """The callset whose name comes first calls the sibling a carrier and the patient none; the other
    finds the variant in both, and its calls have filters of their own."""
    stores.pathogenic = [
        _record({"SIB1": "0/1", "SIB2": "0/1"}, source="mito", filters=["PASS"], chrom="MT"),
        _record({"SIB1": "0/1", "SIB2": "0/0"}, source="germline", filters=["LowGQ"], chrom="MT"),
    ]
    stores.pathogenic[0].calls = [
        replace(call, filters=[name], af=[0.04])
        for call, name in zip(stores.pathogenic[0].calls, ("strand_bias", "weak_evidence"), strict=True)
    ]
    [variant] = _check(SIBLINGS).variants
    assert [(carrier.sample, carrier.fraction, carrier.failed_filters) for carrier in variant.carriers] == [
        ("SIB1", 0.5, ["LowGQ"]),
        ("SIB2", 0.04, ["weak_evidence"]),
    ]


def test_each_carrier_is_named_with_the_filters_its_own_call_failed(stores: _Stores) -> None:
    """Of two siblings one's file states no filter (``.``), so the site's says nothing of that call;
    the other's call keeps none, a family VCF's, whose filter is the site's."""
    stores.pathogenic = [_record({"SIB1": "0/1", "SIB2": "0/1"}, filters=["LowQual"], chrom="MT")]
    stores.pathogenic[0].calls = [
        replace(call, filters=own) for call, own in zip(stores.pathogenic[0].calls, (["."], []), strict=True)
    ]
    [variant] = _check(SIBLINGS).variants
    assert [(carrier.sample, carrier.failed_filters) for carrier in variant.carriers] == [
        ("SIB1", []),
        ("SIB2", ["LowQual"]),
    ]


def test_of_two_callsets_the_call_with_the_most_copies_is_read(stores: _Stores) -> None:
    """One copy by the first callset and two by the second is no lone copy of a recessive gene."""
    stores.recessive = ("SYNA",)
    stores.pathogenic = [_record(source="clair3"), _record({"PROBAND": "1/1"}, source="deepvariant", dp=22)]
    [variant] = _check().variants
    assert [(carrier.genotype, carrier.depth) for carrier in variant.carriers] == [("1/1", 22)]
    stores.pathogenic.reverse()
    assert [carrier.genotype for carrier in _check().variants[0].carriers] == ["1/1"]


# What is only counted, and under which reason.


def test_fewer_than_two_stars_are_counted(stores: _Stores) -> None:
    stores.pathogenic = [_record(), _record(pos=600), _record(pos=700)]
    stores.classified = {("1-500-A-T", "T"): ("Pathogenic", ONE_STAR, ()), ("1-600-A-T", "T"): ("Pathogenic", "", ())}
    section = _check()
    assert ([variant.variant_id for variant in section.variants], _counts(section)) == (["1-700-A-T"], (2, 0, 0))


def test_genes_outside_the_marked_searches_are_counted_and_the_mtdna_is_named(stores: _Stores) -> None:
    stores.marked = MarkedGenes()  # a mark that covers nothing
    stores.pathogenic = [
        _record({"PROBAND": "0/1"}),
        _record({"PROBAND": "0/1"}, chrom="MT", pos=3243, alt="G", gene="SYNMT", af=[0.07]),
    ]
    section = _check()
    assert (section.every_gene, _counts(section)) == (None, (0, 1, 0))
    [variant] = section.variants
    assert (variant.gene, variant.carriers[0].fraction) == ("SYNMT", 0.07)


def test_a_variant_is_covered_by_its_place_and_by_every_name_of_its_genes(
    stores: _Stores, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[Any] = []
    monkeypatch.setattr(MarkedGenes, "cover", lambda _self, *variant: asked.append(variant) or False)
    stores.pathogenic = [_record(ref="AC", alt="A")]
    stores.classified = {("1-500-AC-A", "A"): ("Pathogenic", TWO_STARS, ("SYNOLD",))}
    _check()
    assert asked == [("1", 500, 501, {"SYNA", "ENSG-SYNA", "SYNOLD"})]


@pytest.mark.parametrize(
    ("record", "modes", "named"),
    [
        pytest.param(_record(), {"SYNA": ["AR"]}, False, id="one copy, recessive alone"),
        pytest.param(_record({"PROBAND": "1/1"}), {"SYNA": ["AR"]}, True, id="both copies"),
        pytest.param(_record({"PROBAND": "1/2"}, alt="T,G"), {"SYNA": ["AR"]}, True, id="another allele on the other copy"),
        pytest.param(_record({"PROBAND": "0|."}), {"SYNA": ["AR"]}, False, id="no carrier"),
        pytest.param(_record({"PROBAND": "1|."}), {"SYNA": ["AR"]}, True, id="the other copy not called"),
        pytest.param(_record(), {"SYNA": ["AR", "AD"]}, True, id="dominant too"),
        pytest.param(_record(), {}, True, id="no curated inheritance"),
        pytest.param(_record({"PROBAND": "0/1"}, chrom="X"), {"SYNA": ["AR"]}, True, id="off the autosomes"),
        pytest.param(_record(gene=""), {}, True, id="no gene"),
    ],
)
def test_one_copy_of_a_gene_known_for_recessive_disease_alone_is_counted(
    stores: _Stores, record: SmallVariantRecord, modes: dict[str, list[str]], named: bool
) -> None:
    stores.pathogenic, stores.modes = [record], modes
    # The second ALT of a record is no pathogenic one.
    stores.classified = {(record.variant_id, "G"): None}
    assert bool(_check().variants) is named


def test_one_affected_member_with_both_copies_names_it(stores: _Stores) -> None:
    stores.recessive = ("SYNA",)
    stores.pathogenic = [_record({"SIB1": "0/1", "SIB2": "1/1"})]
    assert len(_check(SIBLINGS).variants) == 1
    stores.pathogenic = [_record({"SIB1": "0/1", "SIB2": "0/1"})]
    assert _counts(_check(SIBLINGS)) == (0, 0, 1)


def test_every_gene_of_a_variant_has_to_be_recessive_alone(stores: _Stores) -> None:
    stores.recessive = ("SYNA",)
    stores.pathogenic = [_record()]
    stores.classified = {("1-500-A-T", "T"): ("Pathogenic", TWO_STARS, ("SYNA", "SYNB"))}
    assert _check().variants[0].genes == ["SYNA", "SYNB"]


# A second hit.


def _sv(
    *,
    not_counted: str | None = None,
    damages_gene: bool = True,
    calls: Sequence[Any] = (),
    relatives: dict[str, tuple[int, int]] | None = None,
) -> SecondHitSv:
    calls = calls or [sv_call("PROBAND")]
    return SecondHitSv(
        record=indexed_sv("DEL", 1_000, 2_000, *calls, relatives=relatives).record,
        overlap=in_gene(2),
        copy_change=copy_change("DEL", [(call.sample, call.gt, call.copy_number) for call in calls]),
        population_af=None,
        damages_gene=damages_gene,
        not_counted=not_counted,
    )


def test_another_small_variant_of_the_gene_is_a_possible_second_hit(stores: _Stores) -> None:
    stores.recessive = ("SYNA", "SYNB")
    stores.pathogenic = [_record(), _record(pos=600, gene="SYNB")]
    # The search finds each variant itself too, and one in the first gene.
    stores.second_hits = [*stores.pathogenic, _record(pos=510, alt="C")]
    section = _check()
    assert _counts(section) == (0, 0, 1)
    [variant] = section.variants
    assert variant.second_hit and variant.second_hit.model_dump() == {
        "variants": ["SYNA c.510A>C"], "structural_variants_read": True
    }


@pytest.mark.parametrize(
    ("genotypes", "call", "possible"),
    [
        pytest.param({"SIB1": "0/0", "SIB2": "0/1"}, {}, True, id="in one of the affected"),
        pytest.param({"SIB1": "0/1"}, {}, True, id="the other affected member has no call"),
        pytest.param({"SIB1": "0/1", "SIB2": "0/1", "MOTHER": "./."}, {}, True, id="a parent without a call"),
        pytest.param({"SIB1": "1/1", "SIB2": "0/1"}, {}, True, id="on both copies"),
        pytest.param({"SIB1": "0/1"}, {"gq": None, "dp": None, "af": [], "ad": []}, True, id="no quality given"),
        pytest.param({"SIB1": "0/0", "SIB2": "./.", "MOTHER": "0/1"}, {}, False, id="in a parent alone"),
        pytest.param({"SIB1": "0/1", "SIB2": "0/1", "MOTHER": "1/1"}, {}, False, id="on both copies of a parent"),
        pytest.param({"SIB1": "0/1"}, {"gq": 14}, False, id="GQ under the cut-off"),
        pytest.param({"SIB1": "0/1"}, {"dp": 5}, False, id="depth under the cut-off"),
        pytest.param({"SIB1": "0/1"}, {"af": [0.17]}, False, id="share of the reads under the cut-off"),
        pytest.param({"SIB1": "0/1"}, {"ad": [20, 2]}, False, id="reads under the cut-off"),
        pytest.param({"SIB1": "0/1"}, {"gq": 15, "dp": 6, "af": [0.18], "ad": [3, 3]}, True, id="at each cut-off"),
    ],
)
def test_a_small_second_hit_is_ruled_out_by_what_was_read_never_by_what_was_not(
    stores: _Stores, genotypes: dict[str, str], call: dict[str, Any], possible: bool
) -> None:
    stores.recessive = ("SYNA",)
    stores.pathogenic = [_record({"SIB1": "0/1", "SIB2": "0/1"})]
    stores.second_hits = [_record(genotypes, pos=510, **call)]
    siblings = family("SIB1", "SIB2", parents={"SIB1": ["MOTHER"], "SIB2": ["MOTHER"]})
    assert bool(_check(siblings).variants) is possible


def test_a_small_second_hit_is_read_in_every_callset(stores: _Stores) -> None:
    """The first callset reads the call too weakly, the second well."""
    stores.recessive, stores.pathogenic = ("SYNA",), [_record()]
    stores.second_hits = [_record(pos=510, source="clair3", dp=3), _record(pos=510, source="deepvariant")]
    [variant] = _check().variants
    assert variant.second_hit and variant.second_hit.variants == ["SYNA c.510A>T"]


def test_another_pathogenic_variant_of_the_gene_is_one_whatever_its_stars(stores: _Stores) -> None:
    stores.recessive = ("SYNA",)
    stores.pathogenic = [_record(), _record(pos=600)]
    stores.classified = {("1-600-A-T", "T"): ("Likely_pathogenic", ONE_STAR, ("SYNA",))}
    section = _check()
    assert ([variant.variant_id for variant in section.variants], _counts(section)) == (["1-500-A-T"], (1, 0, 0))
    assert section.variants[0].second_hit and section.variants[0].second_hit.variants == ["SYNA c.600A>T"]


@pytest.mark.parametrize(
    ("review", "possible"),
    [
        (_review("1-700-A-T", "VUS"), True),
        (_review("1-700-A-T", note="Seen in IGV"), True),
        (_review("1-700-A-T", "Likely benign"), False),
        (_review("1-700-A-T", tags=["acmg_class_1"]), False),
        (_review("1-700-A-T"), False),
    ],
)
def test_a_reviewed_variant_of_the_gene_is_one_unless_classed_1_or_2(
    stores: _Stores, review: dict[str, Any], possible: bool
) -> None:
    stores.recessive, stores.pathogenic, stores.others = ("SYNA",), [_record()], [_record(pos=700)]
    assert bool(_check(small_reviews=[review]).variants) is possible


def test_a_reviewed_variant_only_a_parent_carries_is_none(stores: _Stores) -> None:
    stores.recessive, stores.pathogenic = ("SYNA",), [_record()]
    stores.others = [_record({"PROBAND": "0/0", "MOTHER": "0/1"}, pos=700)]
    assert _check(TRIO, small_reviews=[_review("1-700-A-T", "VUS")]).variants == []


@pytest.mark.parametrize(
    ("sv", "reviews", "possible"),
    [
        pytest.param(_sv(), [], True, id="of unknown phase"),
        pytest.param(_sv(not_counted="seen in 9 other families"), [], False, id="too common"),
        pytest.param(_sv(not_counted="seen in 9 other families"), [_review("1-1000-2000-DEL", "VUS")], True, id="reviewed"),
        pytest.param(
            _sv(not_counted="seen in 9 other families"), [_review("1-1000-2000-DEL", "Benign")], False, id="classed 1"
        ),
        pytest.param(
            _sv(not_counted="spares the gene", damages_gene=False), [_review("1-1000-2000-DEL", "VUS")], False,
            id="reviewed, spares the gene",
        ),
        pytest.param(
            _sv(calls=[sv_call("PROBAND"), sv_call("MOTHER"), not_found("FATHER")]), [], False, id="on the same copy"
        ),
    ],
)
def test_an_sv_of_the_gene_is_one_when_it_damages_the_other_copy(
    stores: _Stores, sv: SecondHitSv, reviews: list[dict[str, Any]], possible: bool
) -> None:
    """The variant comes from the mother."""
    stores.recessive, stores.svs = ("SYNA",), {"SYNA": [sv]}
    stores.pathogenic = [_record({"PROBAND": "0/1", "MOTHER": "0/1", "FATHER": "0/0"})]
    section = _check(TRIO, structural_reviews=reviews)
    assert [variant.second_hit.variants for variant in section.variants if variant.second_hit] == (
        [["DEL 1:1000-2000"]] if possible else []
    )
    assert _counts(section) == (0, 0, 0 if possible else 1)


def test_an_sv_reviewed_on_a_relatives_row_of_it_is_one(stores: _Stores) -> None:
    """The mother's own file holds the same deletion a little apart, and the review was made there."""
    sv = _sv(not_counted="seen in 9 other families", relatives={"MOTHER": (1_010, 2_010)})
    stores.recessive, stores.svs, stores.pathogenic = ("SYNA",), {"SYNA": [sv]}, [_record()]
    assert _check(structural_reviews=[_review("1-1010-2010-DEL", "VUS")]).variants
    assert not _check(structural_reviews=[_review("1-3000-4000-DEL", "VUS")]).variants


def test_an_sv_of_a_member_is_one_where_nobody_is_affected(stores: _Stores) -> None:
    """Both are of one unaffected member: a family without an affected member places neither."""
    stores.recessive = ("SYNA",)
    stores.svs = {"SYNA": [_sv(calls=[sv_call("PERSON1")])]}
    stores.pathogenic, stores.called = [_record({"PERSON1": "0/1"})], frozenset({"PERSON1"})
    [variant] = _check(family(unaffected=["PERSON1"])).variants
    assert variant.second_hit and variant.second_hit.variants == ["DEL 1:1000-2000"]


def test_an_sv_the_variant_contradicts_is_none(stores: _Stores) -> None:
    """A heterozygous call inside a deletion of the same person: one of the two calls is wrong."""
    stores.recessive, stores.svs = ("SYNA",), {"SYNA": [_sv()]}
    stores.pathogenic = [_record(pos=1_500)]
    assert _counts(_check()) == (0, 0, 1)


def test_the_variant_stays_named_when_the_svs_cannot_be_read(stores: _Stores) -> None:
    stores.recessive, stores.svs = ("SYNA",), RuntimeError("store down")
    stores.pathogenic = [_record()]
    section = _check()
    assert _counts(section) == (0, 0, 0)
    assert section.variants[0].second_hit and section.variants[0].second_hit.model_dump() == {
        "variants": [], "structural_variants_read": False
    }


def test_second_hits_are_read_once_for_all_genes_and_not_without_need(stores: _Stores) -> None:
    stores.recessive = ("SYNA", "SYNB")
    stores.pathogenic = [_record(), _record(pos=600, gene="SYNB")]
    _check()
    assert stores.searches == ["pathogenic", "second hits in SYNA, SYNB", "SVs"]

    stores.searches.clear()
    stores.pathogenic = [_record(gene="SYNC")]
    _check()
    assert stores.searches == ["pathogenic"]


# The ACMG list of secondary findings.


@pytest.mark.parametrize(
    ("genotype", "asks", "possible"),
    [
        ("0/1", "All P and LP", True),
        ("0/1", "All P and LP (see text)", True),
        ("0/1", "P and LP (2 variants)", False),
        ("1/1", "P and LP (2 variants)", True),
        ("0/1", "HFE p.C282Y homozygotes only", False),
        ("0/1", "All hemi, homozygous or 2 het. P and/or LP", False),
        ("0/1", "All hemi, het, homozygous P and LP", True),
        ("0/1", None, True),
    ],
)
def test_a_gene_of_the_acmg_list_is_marked_as_far_as_the_list_asks_for_the_variant(
    stores: _Stores, genotype: str, asks: str | None, possible: bool
) -> None:
    stores.acmg = {"SYNA": {"status": "listed", "version": "3.3", "variants_to_report": asks}}
    stores.pathogenic = [_record({"PROBAND": genotype})]
    [variant] = _check().variants
    assert variant.secondary_finding and variant.secondary_finding.model_dump() == {
        "gene": "SYNA", "list_version": "3.3", "variants_to_report": asks, "possible": possible
    }


def test_every_wording_of_the_list_coga_ships_is_sorted() -> None:
    """Any words but those of ``_TWO_VARIANTS`` are read as asking for one variant: a new wording of the
    list has to be sorted by a person first."""
    listed = json.loads((Path(__file__).parents[2] / "data/ref-data/acmg-sf/acmg-sf-genes.json").read_text("utf-8"))
    assert {gene["variants_to_report"] for gene in listed["genes"]} == check._TWO_VARIANTS | {
        "All P and LP", "All P and LP (see text)", "All hemi, het, homozygous P and LP"
    }


def test_a_possible_second_hit_makes_the_two_the_list_asks_for(stores: _Stores) -> None:
    stores.acmg = {"SYNA": {"status": "listed", "version": "3.3", "variants_to_report": "P and LP (2 variants)"}}
    stores.pathogenic, stores.second_hits = [_record()], [_record(pos=510)]
    [variant] = _check().variants
    assert variant.secondary_finding and variant.secondary_finding.possible


def test_a_gene_whose_place_on_the_list_is_not_known_is_said(stores: _Stores) -> None:
    stores.acmg = {"SYNA": {"status": "not_consulted"}, "SYNB": {"status": "unread"}}
    stores.pathogenic = [_record(), _record(pos=600, gene="SYNB"), _record(pos=700, gene="SYNC")]
    section = _check()
    assert section.secondary_finding_not_known == ["SYNA", "SYNB"]
    assert all(variant.secondary_finding is None for variant in section.variants)


# Reviewed variants, and no check.


@pytest.mark.parametrize(
    "review",
    [
        _review("1-500-A-T", "Benign"),
        _review("1-500-A-T", tags=["excluded"]),
        _review("1-500-A-T", note="Artefact"),
        _review("1-500-A-T", compound_het_tags=["review"]),
        _review("1-499-GA-GT", "VUS"),  # the same variant, written with the base before it
    ],
)
def test_a_reviewed_variant_is_named_as_reviewed_whatever_would_leave_it_out(
    stores: _Stores, review: dict[str, Any]
) -> None:
    stores.marked, stores.recessive, stores.pathogenic = MarkedGenes(), ("SYNA",), [_record()]
    section = _check(small_reviews=[review])
    assert ([variant.reviewed for variant in section.variants], _counts(section)) == ([True], (0, 0, 0))


def test_a_review_without_content_is_none(stores: _Stores) -> None:
    stores.pathogenic = [_record()]
    assert not _check(small_reviews=[_review("1-500-A-T", note=" ")]).variants[0].reviewed


def test_a_reviewed_variant_with_fewer_stars_is_not_counted_as_left_out(stores: _Stores) -> None:
    stores.pathogenic = [_record()]
    stores.classified = {("1-500-A-T", "T"): ("Pathogenic", ONE_STAR, ())}
    section = _check(small_reviews=[_review("1-500-A-T", "VUS")])
    assert (section.variants, _counts(section)) == ([], (0, 0, 0))


@pytest.mark.parametrize(
    ("release", "called", "status", "without_calls"),
    [
        (None, {"SIB1", "SIB2"}, "no_clinvar_release", []),
        (None, None, "no_small_variants", ["SIB1", "SIB2"]),
        (RELEASE, None, "no_small_variants", ["SIB1", "SIB2"]),
        # The callsets hold a parent alone: nothing is known of the affected.
        (RELEASE, {"MOTHER"}, "no_small_variants", ["SIB1", "SIB2"]),
        (RELEASE, {"MOTHER", "SIB1"}, "checked", ["SIB2"]),
        (RELEASE, {"SIB1", "SIB2"}, "checked", []),
    ],
)
def test_whether_there_was_a_check_and_of_whom(
    stores: _Stores, release: date | None, called: set[str] | None, status: str, without_calls: list[str]
) -> None:
    stores.release, stores.called = release, None if called is None else frozenset(called)
    section = _check(family("SIB1", "SIB2", parents={"SIB1": ["MOTHER"]}))
    assert (section.status, section.clinvar_release, section.variants, section.without_calls) == (
        status, release.isoformat() if release else None, [], without_calls
    )


def test_a_person_one_of_whose_samples_was_called_was_checked(stores: _Stores) -> None:
    stores.called = frozenset({"MUSCLE"})
    section = _check(family("BLOOD", "MUSCLE", "SIB2", same=[("BLOOD", "MUSCLE")]))
    assert (section.status, section.without_calls) == ("checked", ["SIB2"])


def test_the_carrier_of_a_variant_found_was_called(stores: _Stores) -> None:
    """The samples with a call are read from a sample of the sites, which may miss a small callset's."""
    stores.called, stores.pathogenic = None, [_record()]
    section = _check()
    assert (section.status, section.without_calls, len(section.variants)) == ("checked", [], 1)
