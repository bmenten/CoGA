"""On which copy of the gene a small variant and an SV lie, and the badge drawn from it.

The verdict of one SV is ``second_hit_phase``'s, the badge's ``second_hit_badge``'s, and
``attach_sv_second_hits`` puts it on a page's variants. The SVs come from the shared rule
(``sv_second_hit_partners``), which has tests of its own; here they are given. All people, genes and
variants are synthetic.
"""

from __future__ import annotations

import asyncio
from collections.abc import Collection, Mapping
from dataclasses import replace
from typing import Any

import pytest

from backend.app.schemas import GenotypeOut, SvSecondHitOut, VariantOut
from backend.app.services import sv_second_hit_phase as phasing
from backend.app.services.clickhouse_variant_records import StructuralVariantCall
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.small_variant_inheritance_pairs import _family_pedigree
from backend.app.services.structural_variant_inheritance import structural_inheritance_text
from backend.app.services.sv_copy_change import copy_change
from backend.app.services.sv_second_hit_partners import SecondHitReading, SecondHitSv
from backend.app.services.sv_second_hit_phase import SecondHitPhase, SmallVariantSite, second_hit_badge, second_hit_phase
from backend.tests._second_hit_fakes import family, in_gene, indexed_sv, not_found, sv_call

_NO_SESSION: Any = None
SINGLETON = family("PROBAND")
DUO = family("PROBAND", parents={"PROBAND": ["MOTHER"]})
TRIO = family("PROBAND", parents={"PROBAND": ["MOTHER", "FATHER"]})
SIBLINGS = family("SIB1", "SIB2", parents={"SIB1": ["MOTHER", "FATHER"], "SIB2": ["MOTHER", "FATHER"]})

UNKNOWN = SecondHitPhase()
TRANS = SecondHitPhase("trans", "segregation")
CIS = SecondHitPhase("cis", "segregation")


def _site(
    genotypes: Mapping[str, str] | None = None,
    *,
    position: int = 500,
    chrom: str = "1",
    ref: str = "A",
    alt: str = "T",
    ps: int | None = None,
    dp: Mapping[str, int] | None = None,
) -> SmallVariantSite:
    """A small variant with these genotypes: at 500, before every SV here."""
    calls = {
        sample: GenotypeOut(sample=sample, gt=gt, dp=(dp or {}).get(sample, 30), ps=ps)
        for sample, gt in (genotypes or {}).items()
    }
    return SmallVariantSite(chrom, position, position + len(ref) - 1, alt, calls)


def _sv(
    sv_type: str,
    *calls: StructuralVariantCall,
    start: int = 1_000,
    end: int = 2_000,
    not_counted: str | None = None,
    damages_gene: bool = True,
    **fields: Any,
) -> SecondHitSv:
    record = indexed_sv(sv_type, start, end, *calls, **fields).record
    change = copy_change(sv_type, [(call.sample, call.gt, call.copy_number) for call in calls])
    return SecondHitSv(
        record=record,
        overlap=in_gene(2),
        copy_change=change,
        population_af=None,
        damages_gene=damages_gene,
        not_counted=not_counted,
    )


def _phase(site: SmallVariantSite, sv: SecondHitSv, context: FamilyMetadataContext) -> SecondHitPhase:
    return second_hit_phase(site, sv, _family_pedigree(context))


# From the parents.


@pytest.mark.parametrize(
    ("small", "mother", "father", "phase"),
    [
        # One hit from each parent.
        ({"MOTHER": "0/0", "FATHER": "0/1"}, sv_call("MOTHER"), not_found("FATHER"), TRANS),
        # The father's call says nothing, but the mother is the one parent shown to carry the SV.
        ({"MOTHER": "0/0", "FATHER": "0/1"}, sv_call("MOTHER"), sv_call("FATHER", "./."), TRANS),
        # Both from the mother.
        ({"MOTHER": "0/1", "FATHER": "0/0"}, sv_call("MOTHER"), not_found("FATHER"), CIS),
        # Neither parent has the SV: it arose anew, on either copy.
        ({"MOTHER": "0/1", "FATHER": "0/0"}, not_found("MOTHER"), not_found("FATHER"), UNKNOWN),
        ({"MOTHER": "0/0", "FATHER": "0/0"}, not_found("MOTHER"), not_found("FATHER"), UNKNOWN),
    ],
)
def test_a_trio_places_the_two_hits(
    small: dict[str, str], mother: StructuralVariantCall, father: StructuralVariantCall, phase: SecondHitPhase
) -> None:
    deletion = _sv("DEL", sv_call("PROBAND"), mother, father)
    assert _phase(_site({"PROBAND": "0/1", **small}), deletion, TRIO) == phase


@pytest.mark.parametrize(
    ("mother", "source", "phase"),
    [
        (not_found("MOTHER"), "needlr", TRANS),  # NeedlR looked and found no read: she lacks it
        (sv_call("MOTHER", "./.", read_support=2), "needlr", UNKNOWN),
        (sv_call("MOTHER", "0/0"), "sniffles", UNKNOWN),  # no other caller's call shows a parent lacks it
        (None, "sniffles", UNKNOWN),
    ],
)
def test_one_parent_who_lacks_the_sv_places_it_on_the_other_copy(
    mother: StructuralVariantCall | None, source: str, phase: SecondHitPhase
) -> None:
    calls = [sv_call("PROBAND"), *([mother] if mother else [])]
    assert _phase(_site({"PROBAND": "0/1", "MOTHER": "0/1"}), _sv("DEL", *calls, source=source), DUO) == phase


def test_a_parents_own_call_of_the_sv_places_it_as_its_inheritance_does() -> None:
    # HiFiCNV calls each sample apart: the mother's own call lies 40 bases on, in a row of its own.
    deletion = _sv("DEL", sv_call("PROBAND"), source="hificnv", relatives={"MOTHER": (1_040, 2_000)})
    site = _site({"PROBAND": "0/1", "MOTHER": "0/0", "FATHER": "0/1"})
    assert _phase(site, deletion, TRIO) == TRANS
    assert structural_inheritance_text(deletion.record, _family_pedigree(TRIO)) == "maternal"


@pytest.mark.parametrize(("depth", "phase"), [(3, UNKNOWN), (30, TRANS)])
def test_a_parents_shallow_reference_call_is_not_evidence(depth: int, phase: SecondHitPhase) -> None:
    site = _site({"PROBAND": "0/1", "MOTHER": "0/0"}, dp={"MOTHER": depth})
    assert _phase(site, _sv("DEL", sv_call("PROBAND"), sv_call("MOTHER")), DUO) == phase


def test_a_singleton_without_read_phase_stays_unknown() -> None:
    assert _phase(_site({"PROBAND": "0/1"}), _sv("DEL", sv_call("PROBAND")), SINGLETON) == UNKNOWN


@pytest.mark.parametrize(
    ("sibling", "phase"), [("0/0", UNKNOWN), ("0/1", CIS)], ids=["carries neither", "carries both"]
)
def test_an_unaffected_sibling_is_evidence_only_when_they_carry_both(sibling: str, phase: SecondHitPhase) -> None:
    context = family("PROBAND", unaffected=["SISTER"])
    sv = sv_call("SISTER") if sibling == "0/1" else not_found("SISTER")
    assert _phase(_site({"PROBAND": "0/1", "SISTER": sibling}), _sv("DUP", sv_call("PROBAND"), sv), context) == phase


def test_two_siblings_have_to_carry_both() -> None:
    site = _site({"SIB1": "0/1", "SIB2": "0/1", "MOTHER": "0/0", "FATHER": "0/1"})
    parents = [sv_call("MOTHER"), not_found("FATHER")]
    assert _phase(site, _sv("DEL", sv_call("SIB1"), sv_call("SIB2"), *parents), SIBLINGS) == TRANS
    assert _phase(site, _sv("DEL", sv_call("SIB1"), sv_call("SIB2", "0/0"), *parents), SIBLINGS) == UNKNOWN


def test_a_son_is_not_traced_on_his_one_x() -> None:
    context = family("PROBAND", parents={"PROBAND": ["MOTHER", "FATHER"]}, males=["PROBAND"])
    site = _site({"PROBAND": "0/1", "MOTHER": "0/0", "FATHER": "0/1"}, chrom="X", position=49_999_000)
    deletion = _sv("DEL", sv_call("PROBAND"), sv_call("MOTHER"), chr="X", start=50_000_000, end=50_010_000)
    assert _phase(site, deletion, context) == UNKNOWN


def test_the_samples_of_one_person_are_read_together() -> None:
    # The small variant is called in one sample of the proband, the SV in the other.
    context = family("SHORT", "LONG", parents={"SHORT": ["MOTHER", "FATHER"]}, same=[("SHORT", "LONG")])
    site = _site({"SHORT": "0/1", "MOTHER": "0/0", "FATHER": "0/1"})
    assert _phase(site, _sv("DEL", sv_call("LONG"), sv_call("MOTHER"), not_found("FATHER")), context) == TRANS


# From the reads.


@pytest.mark.parametrize(
    ("small", "sv", "phase"),
    [("0|1", "1|0", "trans"), ("1|0", "0|1", "trans"), ("0|1", "0|1", "cis"), ("0|1", "2|0", "trans")],
)
def test_two_calls_of_one_phase_set_are_placed_by_the_reads(small: str, sv: str, phase: Any) -> None:
    deletion = _sv("DEL", sv_call("PROBAND", sv, phase_set=7))
    assert _phase(_site({"PROBAND": small}, ps=7), deletion, SINGLETON) == SecondHitPhase(phase, "read")


@pytest.mark.parametrize(
    ("small", "small_ps", "sv", "sv_ps"),
    [
        ("0|1", 7, "1|0", 8),
        ("0|1", 7, "1|0", None),
        ("0|1", None, "1|0", None),
        ("0|1", 7, "0/1", 7),
        # A half call places nothing: the missing allele may be the SV as well.
        *(("0|1", 7, half, 7) for half in ("1|.", ".|1", "|1", "1|", "2|.", ".|2")),
        ("1|.", 7, "1|0", 7),
        (".|1", 7, "1|0", 7),
    ],
)
def test_calls_the_reads_do_not_place_leave_a_singleton_unknown(
    small: str, small_ps: int | None, sv: str, sv_ps: int | None
) -> None:
    deletion = _sv("DEL", sv_call("PROBAND", sv, phase_set=sv_ps))
    assert _phase(_site({"PROBAND": small}, ps=small_ps), deletion, SINGLETON) == UNKNOWN


def test_calls_the_reads_do_not_place_are_left_to_the_parents() -> None:
    site = _site({"PROBAND": "1|0", "MOTHER": "0/0", "FATHER": "0/1"}, ps=7)
    deletion = _sv("DEL", sv_call("PROBAND", ".|1", phase_set=7), sv_call("MOTHER"), not_found("FATHER"))
    assert _phase(site, deletion, TRIO) == TRANS


def test_cis_by_the_reads_in_one_sibling_rules_the_sv_out() -> None:
    deletion = _sv("DEL", sv_call("SIB1", "1|0", phase_set=7), sv_call("SIB2", "0|1", phase_set=7))
    assert _phase(_site({"SIB1": "0|1", "SIB2": "0|1"}, ps=7), deletion, SIBLINGS) == SecondHitPhase("cis", "read")


# From the place: a small variant inside the deletion.

ONLY_COPY = SecondHitPhase("trans", "only_copy")
CONTRADICTED = SecondHitPhase(contradiction="a heterozygous call inside this deletion contradicts it")
BOTH_GONE = SecondHitPhase(contradiction="a call inside this deletion of both copies contradicts it")


@pytest.mark.parametrize(
    ("small", "alt", "deletion", "phase"),
    [
        ("1/1", "T", {}, ONLY_COPY),
        ("1", "T", {}, ONLY_COPY),
        ("0/1", "T", {}, CONTRADICTED),
        ("1/2", "T,G", {}, CONTRADICTED),
        ("1/2", "T,*", {}, ONLY_COPY),  # the other allele is the deletion itself
        ("./1", "T", {}, UNKNOWN),  # half a call names no second allele
        ("0/0", "T", {}, UNKNOWN),
        ("1/1", "T", {"gt": "1/1"}, BOTH_GONE),
        ("1/1", "T", {"copy_number": 0}, BOTH_GONE),
    ],
)
def test_the_calls_inside_a_deletion(small: str, alt: str, deletion: dict[str, Any], phase: SecondHitPhase) -> None:
    site = _site({"PROBAND": small}, alt=alt, position=1_500)
    assert _phase(site, _sv("DEL", sv_call("PROBAND", **deletion)), SINGLETON) == phase


def test_the_place_comes_before_the_reads_and_the_parents() -> None:
    # Every other sign says trans.
    site = _site({"PROBAND": "0|1", "MOTHER": "0/0", "FATHER": "0/1"}, position=1_500, ps=7)
    deletion = _sv("DEL", sv_call("PROBAND", "1|0", phase_set=7), sv_call("MOTHER"), not_found("FATHER"))
    assert _phase(site, deletion, TRIO) == CONTRADICTED


@pytest.mark.parametrize(
    ("position", "inside"), [(1_000, False), (1_001, True), (2_000, True), (2_001, False)]
)
def test_a_deletion_starts_after_its_first_position(position: int, inside: bool) -> None:
    phase = _phase(_site({"PROBAND": "1/1"}, position=position), _sv("DEL", sv_call("PROBAND")), SINGLETON)
    assert phase == (ONLY_COPY if inside else UNKNOWN)


def test_the_place_says_nothing_of_a_gain_or_another_chromosome() -> None:
    heterozygous = _site({"PROBAND": "0/1"}, position=1_500)
    assert _phase(heterozygous, _sv("DUP", sv_call("PROBAND")), SINGLETON) == UNKNOWN
    assert _phase(replace(heterozygous, chrom="2"), _sv("DEL", sv_call("PROBAND")), SINGLETON) == UNKNOWN
    assert _phase(replace(heterozygous, chrom="chr1"), _sv("DEL", sv_call("PROBAND")), SINGLETON) == CONTRADICTED


def test_the_only_copy_has_to_be_so_in_every_affected_sibling() -> None:
    both = _sv("DEL", sv_call("SIB1"), sv_call("SIB2"))
    assert _phase(_site({"SIB1": "1/1", "SIB2": "1/1"}, position=1_500), both, SIBLINGS) == ONLY_COPY
    assert _phase(_site({"SIB1": "1/1", "SIB2": "0/1"}, position=1_500), both, SIBLINGS) == CONTRADICTED
    one = _sv("DEL", sv_call("SIB1"))
    assert _phase(_site({"SIB1": "1/1", "SIB2": "1/1"}, position=1_500), one, SIBLINGS) == UNKNOWN


# The SV caller's own call of the small variant: one change, not two.

SAME_CHANGE = SecondHitPhase(contradiction="the same change as this small variant")
_LOSES_60 = {"ref": "A" * 61, "alt": "A"}
_GAINS_60 = {"ref": "A", "alt": "A" * 61}


@pytest.mark.parametrize(
    ("small", "sv_type", "place", "phase"),
    [
        (_LOSES_60, "DEL", (1_000, 1_060), SAME_CHANGE),
        # The SV caller places it a few bases aside, and around it: no call inside a deletion.
        (_LOSES_60, "DEL", (1_005, 1_066), SAME_CHANGE),
        (_LOSES_60, "DEL:ME", (995, 1_063), SAME_CHANGE),
        (_GAINS_60, "INS", (1_004, 1_004, 58), SAME_CHANGE),
        (_GAINS_60, "DUP", (1_000, 1_060), SAME_CHANGE),
        # Another change: elsewhere, of another length or another kind.
        (_LOSES_60, "DEL", (1_030, 1_090), UNKNOWN),
        (_LOSES_60, "DEL", (1_000, 1_200), UNKNOWN),
        (_LOSES_60, "INS", (1_000, 1_000, 60), UNKNOWN),
        (_LOSES_60, "INV", (1_000, 1_060), UNKNOWN),
        (_GAINS_60, "DEL", (1_000, 1_060), UNKNOWN),
        (_GAINS_60, "INS", (1_000, 1_000, 600), UNKNOWN),
        (_GAINS_60, "INS", (1_000, 1_000, None), UNKNOWN),  # its length is not known
        (_GAINS_60, "INS", (2_001, 2_001, 60), UNKNOWN),
        ({"ref": "A", "alt": "T"}, "INS", (1_000, 1_000, 60), UNKNOWN),
        # Two alleles of one record: only one is the SV.
        ({"ref": "A" * 61, "alt": f"A,{'T' * 61}"}, "DEL", (1_000, 1_060), UNKNOWN),
        ({"ref": "A" * 61, "alt": "A,*"}, "DEL", (1_000, 1_060), SAME_CHANGE),
        ({"ref": "A", "alt": "*"}, "INS", (1_000, 1_000, 60), UNKNOWN),
    ],
)
def test_an_sv_that_is_the_small_variant_itself_is_no_second_hit(
    small: dict[str, str], sv_type: str, place: tuple[int | None, ...], phase: SecondHitPhase
) -> None:
    start, end, *length = place
    assert start is not None and end is not None
    sv = _sv(sv_type, sv_call("PROBAND"), start=start, end=end, sv_len=length[0] if length else None)
    site = _site({"PROBAND": "0/1"}, position=1_000, **small)
    assert _phase(site, sv, SINGLETON) == phase
    assert _phase(replace(site, chrom="2"), sv, SINGLETON) == UNKNOWN


def test_the_badge_says_that_an_sv_is_the_small_variant_itself() -> None:
    badge = _badge(_sv("DEL", sv_call("PROBAND"), end=1_060), site=_site({"PROBAND": "0/1"}, position=1_000, **_LOSES_60))
    assert (badge.counted, badge.svs[0].not_counted) == (False, "the same change as this small variant")


# The badge.

_DUP_IN_CIS = _sv("DUP", sv_call("PROBAND", "0|1", phase_set=7), start=3_000, end=3_500)
_DEL_IN_TRANS = _sv("DEL", sv_call("PROBAND", "1|0", phase_set=7), start=5_000, end=9_000)
_DEL_IN_CIS = _sv("DEL", sv_call("PROBAND", "0|1", phase_set=7), start=5_000, end=9_000)
_DUP_IN_TRANS = _sv("DUP", sv_call("PROBAND", "1|0", phase_set=7), start=3_000, end=3_500)
_UNPLACED_DEL = _sv("DEL", sv_call("PROBAND"), start=5_000, end=9_000)
_PHASED = _site({"PROBAND": "0|1"}, ps=7)


def _badge(*svs: SecondHitSv, site: SmallVariantSite = _PHASED, context: FamilyMetadataContext = SINGLETON) -> SvSecondHitOut:
    return second_hit_badge(site, "GENEA", svs, _family_pedigree(context))


@pytest.mark.parametrize(
    ("svs", "phase", "evidence", "unmasked"),
    [
        ((_DUP_IN_CIS, _DEL_IN_TRANS), "trans", "read", True),  # the cis does not hide the deletion
        ((_DUP_IN_TRANS, _DEL_IN_CIS), "trans", "read", False),
        ((_DUP_IN_CIS, _DEL_IN_CIS), "cis", "read", False),
        ((_DUP_IN_CIS, _UNPLACED_DEL), "unknown", None, False),  # nor stands for one no one placed
    ],
)
def test_the_badges_phase_is_drawn_from_each_svs(
    svs: tuple[SecondHitSv, ...], phase: str, evidence: str | None, unmasked: bool
) -> None:
    badge = _badge(*svs)
    assert (badge.phase, badge.phase_evidence, badge.deletion_unmasked) == (phase, evidence, unmasked)
    assert (badge.counted, badge.sv_count, badge.sv_types, badge.has_deletion) == (True, 2, ["DEL", "DUP"], True)


def test_the_badges_evidence_is_that_of_the_deletion_it_rests_on() -> None:
    inside = _site({"PROBAND": "1/1", "FATHER": "0/1"}, position=1_500)
    only_copy = _sv("DEL", sv_call("PROBAND"))
    badge = _badge(only_copy, site=inside)
    assert (badge.phase, badge.phase_evidence, badge.deletion_unmasked) == ("trans", "only_copy", True)
    # A cis by the reads beside one by the family is not called read-backed.
    context = family("PROBAND", unaffected=["SISTER"])
    insertion = _sv("INS", sv_call("PROBAND"), sv_call("SISTER"), start=6_000, end=6_000)
    badge = _badge(_DUP_IN_CIS, insertion, site=_site({"PROBAND": "0|1", "SISTER": "0/1"}, ps=7), context=context)
    assert (badge.phase, badge.phase_evidence) == ("cis", "segregation")


def test_an_sv_that_does_not_count_is_listed_with_its_reason_and_gives_the_badge_nothing() -> None:
    common = replace(_DEL_IN_TRANS, not_counted="seen in 7 other families")
    badge = _badge(_DUP_IN_CIS, common)
    assert (badge.counted, badge.sv_count, badge.sv_types, badge.has_deletion) == (True, 1, ["DUP"], False)
    assert (badge.phase, badge.deletion_unmasked, badge.start, badge.end) == ("cis", False, 3_000, 3_500)
    # Its own phase is shown all the same: the reader judges it.
    assert [(sv.sv_type, sv.phase, sv.not_counted) for sv in badge.svs] == [
        ("DUP", "cis", None),
        ("DEL", "trans", "seen in 7 other families"),
    ]


def test_a_badge_without_an_sv_that_counts_stands_for_them_all_and_has_no_phase() -> None:
    spared = _sv("DEL", sv_call("PROBAND", "1|0", phase_set=7), not_counted="only in an intron", damages_gene=False)
    badge = _badge(spared, replace(_DEL_IN_TRANS, not_counted="2 supporting reads"))
    assert (badge.counted, badge.sv_count, badge.phase, badge.deletion_unmasked) == (False, 2, "unknown", False)
    assert (badge.start, badge.end) == (1_000, 9_000)
    # An SV that spares the gene is on no copy of it to speak of.
    assert [sv.phase for sv in badge.svs] == ["unknown", "trans"]


def test_a_contradicted_deletion_does_not_count_for_this_variant() -> None:
    badge = _badge(_sv("DEL", sv_call("PROBAND")), site=_site({"PROBAND": "0/1"}, position=1_500))
    assert badge.counted is False
    assert badge.svs[0].not_counted == "a heterozygous call inside this deletion contradicts it"


@pytest.mark.parametrize(
    ("genotypes", "zygosity"),
    [(["0/1"], "het"), (["1/1"], "hom"), (["0/1", "1/1"], "mixed"), (["0/0"], None)],
)
def test_the_zygosity_is_that_of_the_affected_people(genotypes: list[str], zygosity: str | None) -> None:
    svs = [_sv("DUP", sv_call("PROBAND", gt), start=1_000 * index) for index, gt in enumerate(genotypes, start=1)]
    assert _badge(*svs).affected_zygosity == zygosity


def test_two_siblings_of_different_zygosity_read_mixed() -> None:
    badge = _badge(_sv("DEL", sv_call("SIB1"), sv_call("SIB2", "1/1")), context=SIBLINGS)
    assert (badge.svs[0].affected_zygosity, badge.affected_zygosity) == ("mixed", "mixed")


def test_the_link_spans_the_svs_of_one_chromosome() -> None:
    reversed_span = _sv("INV", sv_call("PROBAND"), start=900, end=100)
    breakend = _sv("BND", sv_call("PROBAND"), chr="9", start=70, end=70)
    badge = _badge(reversed_span, _sv("DEL", sv_call("PROBAND")), breakend)
    assert (badge.chr, badge.start, badge.end, badge.sv_count) == ("1", 100, 2_000, 3)
    assert (badge.svs[0].start, badge.svs[0].end) == (100, 900)


# A page's badges.


def _variant(gene: str, *others: str) -> VariantOut:
    return VariantOut(
        id=f"1-500-A-T-{gene}", chr="1", start=500, end=500, type="SNV", gene=gene, gene_symbols=[gene, *others],
        genotypes=[GenotypeOut(sample="PROBAND", gt="0|1", ps=7)],
    )


def test_a_page_reads_its_genes_once_and_badges_the_gene_with_an_sv_that_counts(monkeypatch) -> None:
    asked: list[Collection[str]] = []

    async def read(_session: Any, context: Any, *, genes: Collection[str]) -> SecondHitReading:
        asked.append(genes)
        weak = replace(_DEL_IN_TRANS, not_counted="2 supporting reads")
        return SecondHitReading({"GENEA": [weak], "GENEB": [_DEL_IN_TRANS]})

    monkeypatch.setattr(phasing, "read_patient_second_hits", read)
    variants = [_variant("GENEA", "GENEB"), _variant("GENEA"), _variant("GENEC")]
    unavailable = asyncio.run(
        phasing.attach_sv_second_hits(_NO_SESSION, context=SINGLETON, variants=variants, second_hits=None)
    )
    assert unavailable is False
    assert asked == [{"GENEA", "GENEB", "GENEC"}]
    badges = [variant.sv_second_hit for variant in variants]
    assert [(badge.gene, badge.counted) if badge else None for badge in badges] == [
        ("GENEB", True), ("GENEA", False), None,
    ]


@pytest.mark.parametrize(
    ("reading", "badge"),
    [(SecondHitReading({"GENEA": [_DEL_IN_TRANS]}), "GENEA"), (SecondHitReading({}, unavailable=True), None)],
)
def test_a_page_takes_the_svs_its_search_read(monkeypatch, reading: SecondHitReading, badge: str | None) -> None:
    async def never(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("the SVs were read a second time")

    monkeypatch.setattr(phasing, "read_patient_second_hits", never)
    variant = _variant("GENEA")
    unavailable = asyncio.run(
        phasing.attach_sv_second_hits(_NO_SESSION, context=SINGLETON, variants=[variant], second_hits=reading)
    )
    # A page whose search could not read them says so.
    assert unavailable is reading.unavailable
    assert (variant.sv_second_hit.gene if variant.sv_second_hit else None) == badge
