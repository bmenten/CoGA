"""A carrier couple with no affected relative: an autosomal recessive disorder's haplotypes read from the relatives
who were tested, from the phased genotypes to the calls (REQ-PGT-005, TF-06 H5; ``pgt_recessive_haplotype``).

Which families are told, and which are not, is in the shared cases ("recessive, tested relatives", run by
``test_pgt_embryo_calls.py``). Here is what the analysis serves and a sign-out freezes beside the calls: whom each
haplotype was read from, who contradicts whom, what one side tells of an embryo, and that a relative whose
markers do not bear out its block is not used. Synthetic IDs and genotypes only, with only the stores stubbed
(``_pgt_haplotype_pipeline``).
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.schemas.pgt import PgtContradictionOut, PgtIndicationOut, PgtReadMemberOut
from backend.app.services import pgt_analysis
from backend.tests._pgt_haplotype_pipeline import (
    Genotypes,
    analysed_indication,
    pgt_context,
    phased_genotypes,
    stored_blocks,
)
from backend.tests.test_pgt_aunts_and_uncles import ROLES, Homologs, _links

MB = 1_000_000
ROI = {"roi_query": "GENE1", "roi_label": "GENE1", "roi_source": "gene", "roi_chr": "1", "roi_start": 15 * MB,
       "roi_end": 15 * MB + 100_000}
MEMBERS = {**ROLES, "E3": ("embryo", "female"), "E4": ("embryo", "female")}
AT_RISK, CARRIER, UNAFFECTED, WITHHELD = "affected_or_at_risk", "carrier", "unaffected_non_carrier", "uninformative"

# The father has F0 of his mother and F1 of his father, the mother GF0 of her father and GM0 of her mother: P1 and
# P2, M1 and M2. The disease is on F0 and on GM0.
COUPLE: Homologs = {"FATHER": ("F0", "F1"), "MOTHER": ("GF0", "GM0")}
EMBRYOS: Homologs = {"E1": ("F0", "GM0"), "E2": ("F1", "GF0"), "E3": ("F0", "GF0"), "E4": ("F1", "GM0")}
GRANDFATHERS: Homologs = {"PGF": ("F1", "PF1"), "MGF": ("GF0", "GF1")}
CALLS = {"E1": AT_RISK, "E2": UNAFFECTED, "E3": CARRIER, "E4": CARRIER}
NOT_CALLED = dict.fromkeys(EMBRYOS, WITHHELD)
COUPLE_CARRIERS = {"FATHER": "carrier", "MOTHER": "carrier"}
NEITHER_GRANDFATHER = {"PGF": "not_carrier", "MGF": "not_carrier"}


def _genotypes(homologs: Homologs) -> Genotypes:
    return phased_genotypes(homologs, start=4_000, end=30 * MB, step=10_000)


def analysis(
    monkeypatch: pytest.MonkeyPatch,
    homologs: Homologs,
    carriers: dict[str, str],
    *,
    affected: tuple[str, ...] = (),
    genotypes: Genotypes | None = None,
    not_in_the_file: tuple[str, ...] = (),
    reported: tuple[str, ...] = (),
    model: str = "AR",
) -> PgtIndicationOut:
    """The couple's indication, recessive but for another ``model``, of a family in whose phased file each member has
    these ``homologs``, with ``carriers`` recorded; every carrier's type is proven, but of those ``reported``."""
    names = [*homologs, *not_in_the_file]
    links = _links(names, tuple((parent, one) for one in ("E3", "E4") if one in names for parent in COUPLE))
    context = pgt_context(
        {name: MEMBERS[name] for name in names}, links, affected=affected, carrier_status=carriers,
        carrier_type={
            name: "reported" if name in reported else "proven" for name, status in carriers.items() if status == "carrier"
        },
    )
    genotypes = genotypes or _genotypes(homologs)
    blocks = stored_blocks(context, genotypes, chrom="1", chrom_size=30 * MB)
    return analysed_indication(monkeypatch, context, genotypes, blocks, model=model, roi=ROI)


def _calls(indication: PgtIndicationOut) -> dict[str, str | None]:
    return {embryo.sample: embryo.call for embryo in indication.embryos}


def _lines(indication: PgtIndicationOut) -> dict[str, str]:
    return {embryo.sample: embryo.one_side for embryo in indication.embryos if embryo.one_side}


def _haplotypes(indication: PgtIndicationOut) -> dict[tuple[str, str], list[tuple[str, str | None, list[str]]]]:
    """Each disease haplotype, with the members it was read from, by sample."""
    return {
        (one.origin, one.homolog): [(member.sample, member.status, member.homologs) for member in one.read_from]
        for one in indication.disease_haplotypes
    }


def test_the_grandparents_tell_the_haplotypes_an_affected_child_tells(monkeypatch) -> None:
    # A solved family: the child has the disease on F0 and GM0. Then the same family without the child.
    solved = analysis(monkeypatch, {**COUPLE, "CHILD": ("F0", "GM0"), **EMBRYOS}, {}, affected=("CHILD",))
    hidden = analysis(
        monkeypatch, {**GRANDFATHERS, **COUPLE, **EMBRYOS}, {**COUPLE_CARRIERS, **NEITHER_GRANDFATHER}
    )

    # A homolog may bear another number in another file, so the calls are compared.
    assert _calls(solved) == _calls(hidden) == CALLS
    assert _haplotypes(solved)[("maternal", "1")] == [("CHILD", "affected", ["1"])]
    # Whom each was read from, with what is recorded of them and what they show.
    assert _haplotypes(hidden) == {
        ("paternal", "0"): [("FATHER", "carrier", ["0", "1"]), ("PGF", "not_carrier", ["1"])],
        ("maternal", "1"): [("MGF", "not_carrier", ["0"]), ("MOTHER", "carrier", ["0", "1"])],
    }
    assert (hidden.contradictions, hidden.unused_relatives, _lines(hidden)) == ([], [], {})


def test_a_grandparent_who_counts_by_status_alone_is_named_without_a_haplotype(monkeypatch) -> None:
    indication = analysis(
        monkeypatch, {"MGM": ("GM0", "GM1"), **COUPLE, **EMBRYOS},
        {**COUPLE_CARRIERS, "MGM": "carrier", "MGF": "not_carrier"}, not_in_the_file=("MGF",),
    )

    assert _haplotypes(indication) == {
        ("maternal", "1"): [("MGF", "not_carrier", []), ("MGM", "carrier", ["1"]), ("MOTHER", "carrier", ["0", "1"])]
    }


def test_with_one_side_told_each_embryo_stays_uninformative_and_has_that_side_s_line(monkeypatch) -> None:
    indication = analysis(
        monkeypatch, {"MGF": GRANDFATHERS["MGF"], **COUPLE, **EMBRYOS}, {**COUPLE_CARRIERS, "MGF": "not_carrier"}
    )

    assert _calls(indication) == NOT_CALLED
    assert _lines(indication) == {
        "E1": "carrier_or_affected", "E2": "not_affected_carrier_unknown",
        "E3": "not_affected_carrier_unknown", "E4": "carrier_or_affected",
    }
    # The calls read together do not read it.
    combined = pgt_analysis._combined_calls([{"sample_id": name} for name in EMBRYOS], [indication])
    assert {one.sample: one.call for one in combined} == NOT_CALLED


def test_a_family_with_one_known_parent_has_that_side_s_line(monkeypatch) -> None:
    # The other half of each embryo is a donor's, in the file under no parent.
    homologs = {"MGF": GRANDFATHERS["MGF"], "MOTHER": COUPLE["MOTHER"], **EMBRYOS}
    indication = analysis(monkeypatch, homologs, {"MOTHER": "carrier", "MGF": "not_carrier"})

    assert _calls(indication) == NOT_CALLED
    assert set(_haplotypes(indication)) == {("maternal", "1")}
    assert _lines(indication)["E1"] == "carrier_or_affected"
    assert _lines(indication)["E2"] == "not_affected_carrier_unknown"


def test_an_embryo_whose_markers_fail_on_the_side_told_has_no_line(monkeypatch) -> None:
    # At every other site near the region E2 reads as the mother's other homolog, as a trisomy does.
    homologs = {"MGF": GRANDFATHERS["MGF"], **COUPLE, **EMBRYOS}
    genotypes = _genotypes(homologs)
    place = genotypes[0][1].index("E2")
    hers = genotypes[0][1].index("MOTHER")
    for number, (pos, _names, calls) in enumerate(genotypes):
        if number % 2 and abs(pos - ROI["roi_start"]) < 2 * MB:
            calls[place] = f"{calls[place].split('|')[0]}|{calls[hers].split('|')[1]}"
    indication = analysis(
        monkeypatch, homologs, {**COUPLE_CARRIERS, "MGF": "not_carrier"}, genotypes=genotypes
    )

    [mixed] = [embryo for embryo in indication.embryos if embryo.sample == "E2"]
    assert (mixed.call, mixed.mixed_homologs, mixed.one_side) == (WITHHELD, ["maternal"], None)
    assert set(_lines(indication)) == {"E1", "E3", "E4"}


# --- relatives who disagree ----------------------------------------------------------------------


def test_relatives_who_disagree_are_named_and_no_embryo_is_called(monkeypatch) -> None:
    # The grandfather has GF0 and the aunt GM0, and neither is recorded as a carrier.
    indication = analysis(
        monkeypatch, {**GRANDFATHERS, "MGM": ("GM0", "GM1"), **COUPLE, "AUNT": ("GF1", "GM0"), **EMBRYOS},
        {**COUPLE_CARRIERS, **NEITHER_GRANDFATHER, "AUNT": "not_carrier"},
    )

    assert indication.contradictions == [
        PgtContradictionOut(
            side="maternal",
            members=[
                PgtReadMemberOut(sample="AUNT", status="not_carrier", homologs=["1"], recombinations=[]),
                PgtReadMemberOut(sample="MGF", status="not_carrier", homologs=["0"], recombinations=[]),
                PgtReadMemberOut(sample="MOTHER", status="carrier", homologs=["0", "1"], recombinations=[]),
            ],
        )
    ]
    # The father's side is told still, and yet no embryo has its line: something recorded is wrong.
    assert set(_haplotypes(indication)) == {("paternal", "0")}
    assert (_calls(indication), _lines(indication)) == (NOT_CALLED, {})


def _contradicting(indication: PgtIndicationOut) -> list[tuple[str, str | None, list[str]]]:
    [contradiction] = indication.contradictions
    assert (contradiction.side, _calls(indication), _lines(indication)) == ("maternal", NOT_CALLED, {})
    return [(one.sample, one.status, one.homologs) for one in contradiction.members]


def test_a_relative_who_contradicts_by_status_alone_is_named_too(monkeypatch) -> None:
    # The mother is a carrier and neither of her parents is: her father, who was not sequenced, counts too. The
    # father's affected brother, who was not either, says nothing of her side.
    homologs = {"PGF": GRANDFATHERS["PGF"], "MGM": ("GM0", "GM1"), **COUPLE, **EMBRYOS}
    parents = analysis(
        monkeypatch, homologs, {**COUPLE_CARRIERS, **NEITHER_GRANDFATHER, "MGM": "not_carrier"},
        affected=("PUNCLE",), not_in_the_file=("MGF", "PUNCLE"),
    )
    assert _contradicting(parents) == [
        ("MGF", "not_carrier", []), ("MGM", "not_carrier", ["1"]), ("MOTHER", "carrier", ["0", "1"])
    ]

    # An affected sister who was not sequenced has a haplotype of the father's, who is not a carrier.
    sister = analysis(
        monkeypatch, {**GRANDFATHERS, **COUPLE, **EMBRYOS}, {**COUPLE_CARRIERS, **NEITHER_GRANDFATHER},
        affected=("AUNT",), not_in_the_file=("AUNT",),
    )
    assert _contradicting(sister) == [
        ("AUNT", "affected", []), ("MGF", "not_carrier", ["0"]), ("MOTHER", "carrier", ["0", "1"])
    ]

    # An affected mother has one from each of her parents.
    mother = analysis(
        monkeypatch, {"PGF": GRANDFATHERS["PGF"], **COUPLE, **EMBRYOS}, {"FATHER": "carrier", **NEITHER_GRANDFATHER},
        affected=("MOTHER",), not_in_the_file=("MGF",),
    )
    assert _contradicting(mother) == [("MGF", "not_carrier", []), ("MOTHER", "affected", ["0", "1"])]


@pytest.mark.parametrize("grandmother", [None, "carrier"])
def test_a_grandparent_whose_status_does_not_count_tells_nothing_and_may_contradict(
    monkeypatch, grandmother: str | None
) -> None:
    # The mother's father is not a carrier and not in the file, so she has the variant from her mother, with GM0.
    # Her mother was not tested, or is a carrier by what the family reported alone.
    recorded = {"MGM": grandmother} if grandmother else {}

    def analysed(child: str) -> PgtIndicationOut:
        return analysis(
            monkeypatch, {"MGM": ("GM0", "GM1"), **COUPLE, "CHILD": ("F0", child), **EMBRYOS},
            {**COUPLE_CARRIERS, "MGF": "not_carrier", **recorded}, affected=("CHILD",), not_in_the_file=("MGF",),
            reported=("MGM",),
        )

    agreeing = analysed("GM0")
    assert (_calls(agreeing), agreeing.contradictions) == (CALLS, [])
    # The affected child alone tells it, and she is not among those it was read from.
    assert _haplotypes(agreeing)[("maternal", "1")] == [("CHILD", "affected", ["1"])]

    # The child numbers the homologs: now M2 is GF0, her father's.
    assert _contradicting(analysed("GF0")) == [
        ("CHILD", "affected", ["1"]), ("MGF", "not_carrier", []), ("MGM", grandmother, ["0"])
    ]


# --- the marker check ----------------------------------------------------------------------------


def _misread_grandfather(homologs: Homologs) -> Genotypes:
    """The phased file in which the mother's father has her other homolog from the region on: the block he is given
    is not the one his markers bear out."""
    before, after = _genotypes(homologs), _genotypes({**homologs, "MGF": ("GM0", "GF1")})
    return [early if early[0] < ROI["roi_start"] - 300_000 else late for early, late in zip(before, after)]


def test_a_grandparent_whose_markers_do_not_bear_out_the_block_is_not_used(monkeypatch) -> None:
    homologs = {**GRANDFATHERS, **COUPLE, **EMBRYOS}
    indication = analysis(
        monkeypatch, homologs, {**COUPLE_CARRIERS, **NEITHER_GRANDFATHER}, genotypes=_misread_grandfather(homologs)
    )

    assert [(one.sample, one.side) for one in indication.unused_relatives] == [("MGF", "maternal")]
    # He alone told the mother's side.
    assert set(_haplotypes(indication)) == {("paternal", "0")}
    assert _calls(indication) == NOT_CALLED
    assert _lines(indication)["E3"] == "carrier_or_affected"


def test_a_grandparent_whose_block_is_not_used_is_named_where_the_test_still_counts(monkeypatch) -> None:
    # The mother's mother is a carrier, and her father is not: she tells GM0 by his test, whatever his block shows.
    homologs = {"MGF": GRANDFATHERS["MGF"], "MGM": ("GM0", "GM1"), **COUPLE, **EMBRYOS}
    indication = analysis(
        monkeypatch, homologs, {**COUPLE_CARRIERS, "MGF": "not_carrier", "MGM": "carrier"},
        genotypes=_misread_grandfather(homologs),
    )

    assert [(one.sample, one.side) for one in indication.unused_relatives] == [("MGF", "maternal")]
    assert _haplotypes(indication) == {
        ("maternal", "1"): [("MGF", "not_carrier", []), ("MGM", "carrier", ["1"]), ("MOTHER", "carrier", ["0", "1"])]
    }


def test_a_contradiction_stands_though_a_relative_in_it_is_not_used(monkeypatch) -> None:
    # The affected child tells GM0. The grandfather, not a carrier, is read with it too, and his markers fail: his
    # block, or his status, may be wrong, and nobody can tell which.
    homologs = {"MGF": ("GM0", "GF1"), **COUPLE, "CHILD": ("F0", "GM0"), **EMBRYOS}
    genotypes = [
        early if early[0] < ROI["roi_start"] - 300_000 else late
        for early, late in zip(_genotypes(homologs), _genotypes({**homologs, "MGF": GRANDFATHERS["MGF"]}))
    ]
    indication = analysis(
        monkeypatch, homologs, {**COUPLE_CARRIERS, "MGF": "not_carrier"}, affected=("CHILD",), genotypes=genotypes
    )

    assert [one.sample for one in indication.unused_relatives] == ["MGF"]
    [contradiction] = indication.contradictions
    assert [(one.sample, one.homologs) for one in contradiction.members] == [("CHILD", ["1"]), ("MGF", ["1"])]
    assert _calls(indication) == NOT_CALLED


def test_a_healthy_child_is_held_to_the_embryos_marker_gates(monkeypatch) -> None:
    # Not a carrier, with F1 and GF0: it tells both sides alone. Its markers mix both of the mother's homologs.
    homologs = {**COUPLE, "CHILD": ("F1", "GF0"), **EMBRYOS}
    carriers = {**COUPLE_CARRIERS, "CHILD": "not_carrier"}
    assert _calls(analysis(monkeypatch, homologs, carriers)) == CALLS

    genotypes = _genotypes(homologs)
    child, mother = (genotypes[0][1].index(name) for name in ("CHILD", "MOTHER"))
    for number, (pos, _names, calls) in enumerate(genotypes):
        if number % 2 and abs(pos - ROI["roi_start"]) < 2 * MB:
            calls[child] = f"{calls[child].split('|')[0]}|{calls[mother].split('|')[1]}"
    indication = analysis(monkeypatch, homologs, carriers, genotypes=genotypes)

    assert [member.sample for member in indication.gated_members] == ["CHILD"]
    assert (indication.disease_haplotypes, _calls(indication), _lines(indication)) == ([], NOT_CALLED, {})


# --- the other models ----------------------------------------------------------------------------


def test_the_other_models_name_whom_the_haplotype_was_read_from_too(monkeypatch) -> None:
    homologs = {"MGM": ("GM0", "GM1"), "MGF": GRANDFATHERS["MGF"], **COUPLE, **EMBRYOS}
    names = list(homologs)
    links = _links(names, tuple((parent, one) for one in ("E3", "E4") for parent in COUPLE))
    context = pgt_context(
        {name: MEMBERS[name] for name in names}, links, affected=("MGM", "MOTHER"), carrier_status={"MGF": "not_carrier"}
    )
    genotypes = _genotypes(homologs)
    blocks = stored_blocks(context, genotypes, chrom="1", chrom_size=30 * MB)
    indication: Any = analysed_indication(monkeypatch, context, genotypes, blocks, model="AD", roi=ROI)

    assert _haplotypes(indication) == {
        ("maternal", "1"): [
            ("MGF", "not_carrier", ["0"]), ("MGM", "affected", ["1"]), ("MOTHER", "affected", ["0", "1"])
        ]
    }
    # No line: under a dominant model one side is all a call needs.
    assert (indication.contradictions, _lines(indication)) == ([], {})


def test_a_child_who_is_not_used_for_one_side_is_named_on_neither(monkeypatch) -> None:
    # The father and his father tell F1. The affected child has it too, and a crossover of the mother's so close to the
    # region that too few markers lie between: none of the child's blocks is read, that on the father's side neither.
    homologs = {"PGF": GRANDFATHERS["PGF"], **COUPLE, "CHILD": ("F1", "GF0"), **EMBRYOS}
    before, after = (
        phased_genotypes({**homologs, "CHILD": child}, start=4_000, end=30 * MB, step=2_500)
        for child in (("F1", "GM0"), homologs["CHILD"])
    )
    genotypes = [early if early[0] < ROI["roi_start"] - 10_000 else late for early, late in zip(before, after)]
    indication = analysis(
        monkeypatch, homologs, {}, affected=("PGF", "FATHER", "CHILD"), genotypes=genotypes, model="AD"
    )

    assert indication.gated_members == []
    assert [(one.sample, one.side, one.reason) for one in indication.unused_relatives] == [
        ("CHILD", "maternal", "too_few_markers")
    ]
    assert _haplotypes(indication) == {
        ("paternal", "1"): [("FATHER", "affected", ["0", "1"]), ("PGF", "affected", ["1"])]
    }
