"""Which small variant and which SV make a compound-het pair, and how a gene's pairs are served.

The rule is ``small_variant_sv_pairs``'s, the SVs of a gene are served by ``compound_het_svs``. Which SV
counts as a second hit is decided before (``test_sv_second_hit_partners.py``), and so is on which copy the
two lie (``test_sv_second_hit_phase.py``); here the SVs are given. That a search lists, counts, pages and
ranks what this rule finds is in ``test_prioritized_search_keeps_pairing_rules.py``. All people, genes and
variants are synthetic.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest
from pydantic import ValidationError

from backend.app.services.clickhouse_variant_queries import _inheritance_result_items, _segregation_modes_by_variant
from backend.app.services.clickhouse_variant_records import (
    SmallVariantCall,
    SmallVariantCompoundHetGene,
    SmallVariantRecord,
    SmallVariantSvPair,
    StructuralVariantCall,
)
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.small_variant_inheritance_pairs import _family_pedigree
from backend.app.services.small_variant_sv_pairs import compound_het_svs, small_variant_sv_pairs
from backend.app.services.sv_copy_change import copy_change
from backend.app.services.sv_second_hit_partners import SecondHitReading, SecondHitSv
from backend.app.services.variant_prioritization import (
    MODE_COMPOUND_HET,
    MODE_DOMINANT_INCOMPLETE_PENETRANCE,
    MODE_HOM_RECESSIVE,
)
from backend.tests._second_hit_fakes import family, in_gene, indexed_sv, not_found, sv_call
from backend.tests._segregation_flags import flag, members_of

SINGLETON = family("PROBAND")
DUO = family("PROBAND", parents={"PROBAND": ["MOTHER"]})
TRIO = family("PROBAND", parents={"PROBAND": ["MOTHER", "FATHER"]})
SIBLINGS = family("SIB1", "SIB2", parents={"SIB1": ["MOTHER", "FATHER"], "SIB2": ["MOTHER", "FATHER"]})
# Outside the pseudo-autosomal regions of GRCh38.
X_NON_PAR = 31_000_000


def _small(
    genotypes: Mapping[str, str], *, start: int = 500, chrom: str = "1", gene: str = "GENEA", ps: int | None = None
) -> SmallVariantRecord:
    """A small variant with these genotypes: at 500, before every SV here."""
    return SmallVariantRecord(
        variant_key=None,
        variant_id=f"{chrom}-{start}-A-T",
        chr=chrom,
        start=start,
        end=start,
        ref="A",
        alt="T",
        source="clair3",
        rsid=None,
        filters=[],
        gene_symbols=[gene],
        annotations=[{"gene": gene, "impact": "HIGH"}],
        calls=[
            SmallVariantCall(sample=sample, gt=gt, gq=40.0, dp=30, af=[], ad=[], ps=ps)
            for sample, gt in genotypes.items()
        ],
    )


def _sv(
    *calls: StructuralVariantCall,
    sv_type: str = "DEL",
    start: int = 1_000,
    end: int = 2_000,
    not_counted: str | None = None,
    **fields: Any,
) -> SecondHitSv:
    return SecondHitSv(
        record=indexed_sv(sv_type, start, end, *calls, **fields).record,
        overlap=in_gene(2, 3),
        copy_change=copy_change(sv_type, [(call.sample, call.gt, call.copy_number) for call in calls]),
        population_af=0.002,
        damages_gene=True,
        not_counted=not_counted,
        other_families=1,
    )


def _pairs(
    context: FamilyMetadataContext, *records: SmallVariantRecord, svs: list[SecondHitSv]
) -> list[SmallVariantSvPair]:
    return small_variant_sv_pairs(
        records, second_hits=SecondHitReading({"GENEA": svs}), pedigree=_family_pedigree(context)
    )


def _phases(
    context: FamilyMetadataContext, record: SmallVariantRecord, *svs: SecondHitSv
) -> list[tuple[str, str | None]]:
    return [(pair.phase, pair.phase_evidence) for pair in _pairs(context, record, svs=list(svs))]


TRANS = ("trans", "segregation")
UNKNOWN = ("unknown", None)


# One hit on each copy.


def test_one_hit_from_each_parent_is_a_pair_in_trans() -> None:
    record = _small({"PROBAND": "0/1", "MOTHER": "0/1", "FATHER": "0/0"})
    deletion = _sv(sv_call("PROBAND"), not_found("MOTHER"), sv_call("FATHER"))
    [pair] = _pairs(TRIO, record, svs=[deletion])
    assert (pair.record, pair.sv, pair.gene) == (record, deletion, "GENEA")
    assert (pair.phase, pair.phase_evidence) == TRANS


def test_two_hits_from_one_parent_are_no_pair() -> None:
    # The unaffected mother carries both; an unknown status leaves the copies to say it.
    record = _small({"PROBAND": "0/1", "MOTHER": "0/1", "FATHER": "0/0"})
    deletion = _sv(sv_call("PROBAND"), sv_call("MOTHER"), not_found("FATHER"))
    assert _phases(TRIO, record, deletion) == []
    unexamined = family("PROBAND", parents={"PROBAND": ["MOTHER", "FATHER"]})
    unexamined.sample_rows[1]["clinical_status"] = "unknown"
    assert _phases(unexamined, record, deletion) == []


def test_reads_that_place_both_on_one_copy_leave_no_pair() -> None:
    deletion = _sv(sv_call("PROBAND", "0|1", phase_set=7))
    assert _phases(SINGLETON, _small({"PROBAND": "0|1"}, ps=7), deletion) == []
    assert _phases(SINGLETON, _small({"PROBAND": "1|0"}, ps=7), deletion) == [("trans", "read")]


@pytest.mark.parametrize(
    ("context", "small", "calls"),
    [
        (SINGLETON, {"PROBAND": "0/1"}, [sv_call("PROBAND")]),
        # Her own call of the SV cannot be read: it may be hers or not.
        (DUO, {"PROBAND": "0/1", "MOTHER": "0/0"}, [sv_call("PROBAND"), sv_call("MOTHER", "./.", read_support=2)]),
    ],
    ids=["singleton", "duo"],
)
def test_a_pair_whose_phase_nothing_tells_is_listed_as_such(
    context: FamilyMetadataContext, small: dict[str, str], calls: list[StructuralVariantCall]
) -> None:
    assert _phases(context, _small(small), _sv(*calls)) == [UNKNOWN]


def test_both_affected_siblings_carry_both() -> None:
    parents = {"MOTHER": "0/1", "FATHER": "0/0"}
    record = _small({"SIB1": "0/1", "SIB2": "0/1", **parents})
    both = _sv(sv_call("SIB1"), sv_call("SIB2"), not_found("MOTHER"), sv_call("FATHER"))
    assert _phases(SIBLINGS, record, both) == [TRANS]
    one = _sv(sv_call("SIB1"), not_found("SIB2"), not_found("MOTHER"), sv_call("FATHER"))
    assert _phases(SIBLINGS, record, one) == []
    assert _phases(SIBLINGS, _small({"SIB1": "0/1", "SIB2": "0/0", **parents}), both) == []


def test_an_unaffected_sibling_with_both_leaves_no_pair() -> None:
    context = family("PROBAND", unaffected=["SISTER"])
    deletion = _sv(sv_call("PROBAND"), sv_call("SISTER"))
    assert _phases(context, _small({"PROBAND": "0/1", "SISTER": "0/1"}), deletion) == []
    assert _phases(context, _small({"PROBAND": "0/1", "SISTER": "0/0"}), deletion) == [UNKNOWN]


def test_a_person_of_two_samples_is_read_once() -> None:
    # The small variant is called in the blood, the SV in the buccal swab of the same person.
    context = family("BLOOD", "BUCCAL", same=[("BLOOD", "BUCCAL")])
    assert _phases(context, _small({"BLOOD": "0/1"}), _sv(sv_call("BUCCAL"))) == [UNKNOWN]


# Not half of a pair.


@pytest.mark.parametrize(
    ("gt", "call"),
    [
        ("1/1", sv_call("PROBAND")),  # homozygous beside the deletion
        ("0/0", sv_call("PROBAND")),
        ("0/1", sv_call("PROBAND", "1/1")),  # the deletion on both copies
        ("0/1", sv_call("PROBAND", "0/1", copy_number=0)),
    ],
)
def test_a_hit_on_both_copies_or_none_is_not_half_of_a_pair(gt: str, call: StructuralVariantCall) -> None:
    assert _phases(SINGLETON, _small({"PROBAND": gt}), _sv(call)) == []


def test_an_sv_that_does_not_count_makes_no_pair() -> None:
    record = _small({"PROBAND": "0/1"})
    common = _sv(sv_call("PROBAND"), not_counted="too common")
    weak = _sv(sv_call("PROBAND", read_support=1), not_counted="1 supporting read")
    assert _phases(SINGLETON, record, common, weak) == []
    # One that counts beside them still does.
    assert _phases(SINGLETON, record, common, _sv(sv_call("PROBAND"), start=3_000, end=4_000)) == [UNKNOWN]


def test_a_mans_x_outside_the_shared_regions_has_no_second_copy() -> None:
    deletion = _sv(sv_call("PROBAND"), chr="X", start=X_NON_PAR + 1_000, end=X_NON_PAR + 2_000)
    record = _small({"PROBAND": "0/1"}, chrom="X", start=X_NON_PAR)
    assert _phases(family("PROBAND", males=["PROBAND"]), record, deletion) == []
    assert _phases(SINGLETON, record, deletion) == [UNKNOWN]


def test_a_variant_pairs_in_the_gene_its_card_names() -> None:
    assert _phases(SINGLETON, _small({"PROBAND": "0/1"}, gene="GENEB"), _sv(sv_call("PROBAND"))) == []
    assert _phases(SINGLETON, _small({"PROBAND": "0/1"}, gene="Genea"), _sv(sv_call("PROBAND"))) == [UNKNOWN]


# Inside the deletion.


def test_a_homozygous_call_on_the_only_copy_is_a_pair() -> None:
    inside = _small({"PROBAND": "1/1", "MOTHER": "0/1", "FATHER": "0/0"}, start=1_500)
    deletion = _sv(sv_call("PROBAND"), not_found("MOTHER"), sv_call("FATHER"))
    assert _phases(TRIO, inside, deletion) == [("trans", "only_copy")]
    # Not where an unaffected person has both as well: the sister lives with the same two hits.
    context = family("PROBAND", unaffected=["SISTER"])
    calls = {"PROBAND": "1/1", "SISTER": "1/1"}
    assert _phases(context, _small(calls, start=1_500), _sv(sv_call("PROBAND"), sv_call("SISTER"))) == []


def test_a_heterozygous_call_inside_the_deletion_contradicts_it() -> None:
    inside = _small({"PROBAND": "0/1", "MOTHER": "0/1", "FATHER": "0/0"}, start=1_500)
    assert _phases(TRIO, inside, _sv(sv_call("PROBAND"), not_found("MOTHER"), sv_call("FATHER"))) == []


def test_one_deletion_that_both_callers_found_is_no_pair_with_itself() -> None:
    record = _small({"PROBAND": "0/1"}, start=1_000)
    record.ref, record.alt, record.end = "A" * 61, "A", 1_060
    itself = _sv(sv_call("PROBAND"), end=1_060)
    assert _phases(SINGLETON, record, itself) == []
    assert _phases(SINGLETON, record, itself, _sv(sv_call("PROBAND"), start=3_000, end=4_000)) == [UNKNOWN]


# In a search: the genes, the modes and the ranking.


def _items(
    context: FamilyMetadataContext, inheritance: str, *records: SmallVariantRecord, svs: list[SecondHitSv]
) -> list[tuple[str, Any]]:
    flagged = flag(records, **members_of(context))
    return _inheritance_result_items(
        inheritance=inheritance,
        records=flagged,
        people=context.people,
        sv_pairs=_pairs(context, *flagged, svs=svs),
        pedigree=_family_pedigree(context),
    )


def test_a_genes_pairs_of_both_kinds_are_one_result() -> None:
    # The father's deletion pairs with each of the mother's two variants, and his own small variant too.
    maternal = {"PROBAND": "0/1", "MOTHER": "0/1", "FATHER": "0/0"}
    first, second = _small(maternal), _small(maternal, start=600)
    paternal = _small({"PROBAND": "0/1", "MOTHER": "0/0", "FATHER": "0/1"}, start=700)
    deletion = _sv(sv_call("PROBAND"), not_found("MOTHER"), sv_call("FATHER"))
    [(kind, gene)] = _items(TRIO, "compound_het", first, second, paternal, svs=[deletion])
    assert kind == "group" and isinstance(gene, SmallVariantCompoundHetGene)
    ids = [record.variant_id for record in (first, second, paternal)]
    assert [record.variant_id for record in gene.records] == ids
    assert [(pair.left.variant_id, pair.right.variant_id) for pair in gene.pairs] == [(ids[0], ids[2]), (ids[1], ids[2])]
    # The paternal small variant and the paternal deletion are on one copy.
    assert [pair.record.variant_id for pair in gene.sv_pairs] == ids[:2]
    assert gene.inherited_from == {ids[0]: "MOTHER", ids[1]: "MOTHER", ids[2]: "FATHER"}


def test_a_gene_whose_only_pair_is_with_an_sv_keeps_its_place_in_the_list() -> None:
    maternal = {"PROBAND": "0/1", "MOTHER": "0/1", "FATHER": "0/0"}
    paternal = {"PROBAND": "0/1", "MOTHER": "0/0", "FATHER": "0/1"}
    other = [_small(maternal, start=5_000, gene="GENEB"), _small(paternal, start=5_100, gene="GENEB")]
    deletion = _sv(sv_call("PROBAND"), not_found("MOTHER"), sv_call("FATHER"))
    items = _items(TRIO, "compound_het", *other, _small(maternal), svs=[deletion])
    assert [gene.gene for _kind, gene in items] == ["GENEA", "GENEB"]


@pytest.mark.parametrize("inheritance", ["compound_het", "recessive", "all_compound_het_grouped"])
def test_a_variant_on_the_only_copy_is_listed_once_in_its_gene(inheritance: str) -> None:
    # Called homozygous, it fits homozygous recessive as well: one result, not two.
    inside = _small({"PROBAND": "1/1", "MOTHER": "0/1", "FATHER": "0/0"}, start=1_500)
    deletion = _sv(sv_call("PROBAND"), not_found("MOTHER"), sv_call("FATHER"))
    [(kind, gene)] = _items(TRIO, inheritance, inside, svs=[deletion])
    assert kind == "group" and [record.variant_id for record in gene.records] == [inside.variant_id]


def test_the_ranking_reads_a_pair_with_an_sv_as_a_compound_het_one() -> None:
    maternal = {"PROBAND": "0/1", "MOTHER": "0/1", "FATHER": "0/0"}
    paired, alone = _small(maternal), _small(maternal, start=900, gene="GENEB")
    inside = _small({"PROBAND": "1/1", "MOTHER": "0/1", "FATHER": "0/0"}, start=1_500)
    deletion = _sv(sv_call("PROBAND"), not_found("MOTHER"), sv_call("FATHER"))
    modes = _segregation_modes_by_variant(
        flag([paired, alone, inside], **members_of(TRIO)),
        context=TRIO,
        second_hits=SecondHitReading({"GENEA": [deletion]}),
    )
    assert modes == {
        paired.variant_id: [MODE_COMPOUND_HET],
        alone.variant_id: [MODE_DOMINANT_INCOMPLETE_PENETRANCE],
        inside.variant_id: [MODE_COMPOUND_HET, MODE_HOM_RECESSIVE],
    }


# As the page gets them.


def test_each_sv_is_served_once_with_the_variants_it_pairs_with() -> None:
    maternal = {"PROBAND": "0/1", "MOTHER": "0/1", "FATHER": "0/0"}
    first, inside = _small(maternal), _small({**maternal, "PROBAND": "1/1"}, start=3_500)
    later = _sv(sv_call("PROBAND"), not_found("MOTHER"), sv_call("FATHER"), start=3_000, end=4_000)
    earlier = _sv(sv_call("PROBAND"), sv_type="INS", start=1_200, end=1_200)
    served = compound_het_svs(_pairs(TRIO, first, inside, svs=[later, earlier]), _family_pedigree(TRIO))
    assert [
        (sv.sv_type, sv.start, sv.copy_change, sv.inherited_from, [pair.model_dump() for pair in sv.pairs])
        for sv in served
    ] == [
        (
            "INS", 1_200, None, None,
            [{"variant_id": first.variant_id, "phase": "unknown", "phase_evidence": None}],
        ),
        (
            "DEL", 3_000, "loss", "FATHER",
            [
                {"variant_id": first.variant_id, "phase": "trans", "phase_evidence": "segregation"},
                {"variant_id": inside.variant_id, "phase": "trans", "phase_evidence": "only_copy"},
            ],
        ),
    ]
    [deletion] = [sv for sv in served if sv.sv_type == "DEL"]
    assert (deletion.sv_id, deletion.source, deletion.population_af, deletion.other_families) == (
        later.record.variant_id, "needlr", 0.002, 1,
    )
    assert deletion.overlap == later.overlap


def test_a_phase_the_page_has_no_words_for_is_refused() -> None:
    [pair] = _pairs(SINGLETON, _small({"PROBAND": "0/1"}), svs=[_sv(sv_call("PROBAND"))])
    pair.phase = "cis"
    with pytest.raises(ValidationError):
        compound_het_svs([pair], _family_pedigree(SINGLETON))
