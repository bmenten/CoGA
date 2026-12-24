"""Which parent each repeat allele of a child fits, by its length (REQ-DIAG-016).

The family table reads it of the calls it classified (``read_parental_alleles``):

- with both parents called, one allele must fit the mother and the other the father; with one, one
  allele must fit that parent, and the other may be the parent's who is not compared;
- an allele fits within one repeat unit in length, whatever its count, and only an allele on the same
  side of the locus's cut-offs; an abnormal allele that changed length is laid at a parent's abnormal
  one; an allele as long as a pathogenic one is abnormal, unless the reference allele is that long;
- CoGA abstains where a call shows a single length, as an allele may not have been read, and does not
  compare a son's X with his father's, a child of unknown sex on chrX, a man's two alleles there, a
  call without a length, or files that read the locus over another region;
- a person's samples are one person, and each child's sample is read alone;
- no status changes, and a changed pedigree changes the review of a locus only where its reading did.

The catalogue rows are the shipped STRchive release's. All calls and samples are synthetic.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from backend.app.schemas import FamilyRepeatExpansionTableOut, RepeatExpansionSampleCallOut
from backend.app.services import repeat_expansion_pg
from backend.app.services.finding_review_pg import finding_drift, repeat_locus_evidence
from backend.app.services.signed_record_findings import repeat_expansion_calls
from backend.tests._query_results import FragmentSession
from backend.tests._repeat_fakes import (
    SIGNED_CATALOGUE_ROWS,
    Allele,
    RowsSession,
    family_context,
    shipped_strchive_loci,
    stored_repeat_call,
)

_SAMPLES = ["CHILD", "CHILD-SALIVA", "SIBLING", "MOTHER", "MOTHER-SALIVA", "FATHER"]
_UUID = {name: f"00000000-0000-4000-8000-00000000000{index}" for index, name in enumerate(_SAMPLES, start=1)}
Link = tuple[str, str, str]
_TRIO: list[Link] = [("MOTHER", "mother", "CHILD"), ("FATHER", "father", "CHILD")]
MOTHER_ONLY = _TRIO[:1]

Calls = dict[str, list[Allele]]


def _table(
    *loci: tuple[str, Calls],
    links: list[Link] = _TRIO,
    same_person: list[tuple[str, str]] | None = None,
    sex: str = "female",
    father_region: tuple[int, int] | None = None,
    **columns: Any,
) -> FamilyRepeatExpansionTableOut:
    """The family table of the calls at each of ``loci``, by sample; ``sex`` is the child's."""
    context = family_context(
        *((_UUID[name], name, "relative", False, {"MOTHER": "female", "FATHER": "male"}.get(name, sex)) for name in _SAMPLES)
    )
    context.relationship_rows = [
        {"relationship_type": "parent_child", "sample_id_a": parent, "role_a": role, "sample_id_b": child, "role_b": "child"}
        for parent, role, child in links
    ] + [
        {"relationship_type": "same_individual", "sample_id_a": one, "sample_id_b": other}
        for one, other in same_person or []
    ]
    rows = [
        {**stored_repeat_call(locus_id, alleles, sample_uuid=_UUID[sample]), **columns}
        for locus_id, calls in loci
        for sample, alleles in calls.items()
    ]
    for row in rows:
        if father_region and row["sample_uuid"] == _UUID["FATHER"]:
            row["start"], row["end"] = father_region
    return asyncio.run(
        repeat_expansion_pg.get_family_repeat_expansion_table_response(
            RowsSession(rows),  # type: ignore[arg-type]
            context=context,
        )
    )


def _call(locus_id: str, calls: Calls, *, sample: str = "CHILD", **family: Any) -> RepeatExpansionSampleCallOut:
    [locus] = _table((locus_id, calls), **family).loci
    return locus.calls[sample]


def _read(locus_id: str, calls: Calls, **options: Any) -> tuple[str, list[list[tuple[str, str, int | None]]]] | None:
    """The fit of a child's call, and the parents each of its alleles may be from, each with the
    count of the parent's allele that says so; None where the call is not compared."""
    call = _call(locus_id, calls, **options)
    if call.parental_fit is None:
        assert [allele.parents for allele in call.alleles] == [None] * len(call.alleles)
        return None
    return call.parental_fit.result, [
        [(parent.role, parent.match, parent.repeat_count) for parent in allele.parents or []] for allele in call.alleles
    ]


def test_one_allele_fits_each_parent() -> None:
    calls: Calls = {"CHILD": [19, 42], "MOTHER": [19, 23], "FATHER": [16, 42]}
    assert _read("HD_HTT", calls) == ("fits", [[("mother", "fits", 19)], [("father", "fits", 42)]])
    fit = _call("HD_HTT", calls).parental_fit
    assert fit is not None and fit.compared_with == ["mother", "father"]
    # The parents themselves have no recorded parent.
    assert _read("HD_HTT", calls, sample="MOTHER") is None


def test_an_allele_only_one_parent_can_have_given_places_the_other() -> None:
    # Both parents have 42, but only the mother has 19: the child's 42 is the father's.
    calls: Calls = {"CHILD": [19, 42], "MOTHER": [19, 42], "FATHER": [16, 42]}
    assert _read("HD_HTT", calls) == ("fits", [[("mother", "fits", 19)], [("father", "fits", 42)]])


def test_an_allele_both_parents_may_have_given_names_both() -> None:
    calls: Calls = {"CHILD": [19, 42], "MOTHER": [19, 42], "FATHER": [19, 41]}
    from_either = [[("mother", "fits", 19), ("father", "fits", 19)], [("mother", "fits", 42), ("father", "fits", 41)]]
    assert _read("HD_HTT", calls) == ("fits", from_either)


@pytest.mark.parametrize(
    ("locus_id", "bases", "fits"),
    [
        ("HD_HTT", 60, True),
        ("HD_HTT", 63, True),  # one CAG more
        ("HD_HTT", 64, False),
        ("HD_HTT", 57, True),
        ("HD_HTT", 56, False),
        ("CANVAS_RFC1", 65, True),  # one AAGGG more
        ("CANVAS_RFC1", 66, False),
    ],
)
def test_an_allele_fits_within_one_repeat_unit_in_bases(locus_id: str, bases: int, fits: bool) -> None:
    calls: Calls = {"CHILD": [(5, 90), (5, bases)], "MOTHER": [(5, 90), (5, 120)], "FATHER": [(5, 60), (5, 30)]}
    reading = _read(locus_id, calls)
    assert reading is not None
    assert reading[0] == ("fits" if fits else "does_not_fit")


def test_lengths_are_compared_not_counts() -> None:
    # An interruption changes the count TRGT gives, not the length.
    calls: Calls = {"CHILD": [(17, 57), 23], "MOTHER": [(19, 57), 30], "FATHER": [16, 23]}
    assert _read("HD_HTT", calls) == ("fits", [[("mother", "fits", 19)], [("father", "fits", 23)]])


@pytest.mark.parametrize(
    ("calls", "fit", "alleles"),
    [
        # The other allele is the father's, and the mother has an allele in the grey zone or above.
        ({"CHILD": [12, 300], "MOTHER": [5, 82], "FATHER": [12, 14]}, "fits", [("father", "fits", 12), ("mother", "changed", 82)]),
        ({"CHILD": [12, 60], "MOTHER": [5, 82], "FATHER": [12, 14]}, "fits", [("father", "fits", 12), ("mother", "changed", 82)]),
        # The mother's alleles are all normal: the long allele is in neither parent.
        ({"CHILD": [12, 300], "MOTHER": [5, 20], "FATHER": [12, 14]}, "does_not_fit", [("father", "fits", 12), None]),
        # The mother's abnormal allele is the child's other one.
        ({"CHILD": [82, 300], "MOTHER": [5, 82], "FATHER": [12, 14]}, "does_not_fit", [("mother", "fits", 82), ("mother", "changed", 82)]),
        # A normal allele is no change of an abnormal one.
        ({"CHILD": [12, 25], "MOTHER": [5, 82], "FATHER": [12, 14]}, "does_not_fit", [("father", "fits", 12), None]),
    ],
)
def test_an_abnormal_allele_may_have_changed_length(calls: Calls, fit: str, alleles: list[Any]) -> None:
    assert _read("DM1_DMPK", calls) == (fit, [[parent] if parent else [] for parent in alleles])


def test_two_expanded_alleles_may_have_changed_from_either_parent() -> None:
    calls: Calls = {"CHILD": [600, 900], "MOTHER": [9, 700], "FATHER": [10, 850]}
    changed = [("mother", "changed", 700), ("father", "changed", 850)]
    assert _read("FRDA_FXN", calls) == ("fits", [changed, changed])


def test_an_allele_across_a_cut_off_is_read_as_changed() -> None:
    # One unit apart, but 11 GCN of PABPN1 are in the grey zone and 10 are normal.
    calls: Calls = {"CHILD": [10, 11], "MOTHER": [10, 10], "FATHER": [10, 11]}
    assert _read("OPMD_PABPN1", calls) == ("fits", [[("mother", "fits", 10)], [("father", "fits", 11)]])
    calls["FATHER"] = [9, 10]
    assert _read("OPMD_PABPN1", calls) == (
        "fits",
        [[("mother", "fits", 10), ("father", "fits", 10)], [("mother", "changed", 10), ("father", "changed", 10)]],
    )


def test_an_allele_as_long_as_a_pathogenic_one_may_change_length_whatever_its_motif() -> None:
    # CoGA counts RFC1's AAGGG alone: an ACAGG expansion counts 0. The cut-off is 2,000 bases.
    calls: Calls = {"CHILD": [(0, 55), (0, 4_500)], "MOTHER": [(0, 65), (0, 4_000)], "FATHER": [(0, 55), (0, 80)]}
    assert _read("CANVAS_RFC1", calls) == ("fits", [[("father", "fits", 0)], [("mother", "changed", 0)]])


@pytest.mark.parametrize(
    ("locus_id", "calls"),
    [
        # 9 TTTCA are pathogenic, an insertion in a TTTTA repeat that is longer than 45 bases in everyone.
        ("FAME8_RAI1", {"CHILD": [(0, 90), (0, 115)], "MOTHER": [(0, 90), (0, 100)], "FATHER": [(0, 80), (0, 90)]}),
        # Pathogenic by contraction: 4 repeats are normal and 3 pathogenic.
        ("CHNG3_MIR7-2", {"CHILD": [4, 9], "MOTHER": [4, 6], "FATHER": [3, 4]}),
    ],
)
def test_a_length_says_nothing_where_the_reference_allele_is_as_long(locus_id: str, calls: Calls) -> None:
    reading = _read(locus_id, calls)
    assert reading is not None
    assert (reading[0], reading[1][1]) == ("does_not_fit", [])


def test_alleles_that_both_fit_the_same_parent_do_not_fit() -> None:
    calls: Calls = {"CHILD": [19, 23], "MOTHER": [19, 23], "FATHER": [12, 15]}
    assert _read("HD_HTT", calls) == ("does_not_fit", [[("mother", "fits", 19)], [("mother", "fits", 23)]])


@pytest.mark.parametrize("shown", [[9, 9], [9]])
def test_a_parent_who_shows_one_length_may_have_an_allele_that_was_not_read(shown: list[Allele]) -> None:
    calls: Calls = {"CHILD": [12, 800], "MOTHER": shown, "FATHER": [12, 15]}
    assert _read("FRDA_FXN", calls) == ("not_told", [[("father", "fits", 12)], [("mother", "one_length", 9)]])
    # Two lengths are two alleles that were read.
    assert _read("FRDA_FXN", {**calls, "MOTHER": [9, 10]}) == ("does_not_fit", [[("father", "fits", 12)], []])
    # An allele that fits needs no other.
    assert _read("FRDA_FXN", {**calls, "CHILD": [9, 15]}) == ("fits", [[("mother", "fits", 9)], [("father", "fits", 15)]])
    # Both parents show the child's normal length: either may have the long allele.
    assert _read("FRDA_FXN", {"CHILD": [9, 800], "MOTHER": shown, "FATHER": [9, 9]}) == (
        "not_told",
        [
            [("mother", "fits", 9), ("father", "fits", 9)],
            [("mother", "one_length", 9), ("father", "one_length", 9)],
        ],
    )


@pytest.mark.parametrize("shown", [[9, 9], [9], [9, (None, None)]])
def test_a_child_who_shows_one_length_may_have_an_allele_that_was_not_read(shown: list[Allele]) -> None:
    calls: Calls = {"CHILD": shown, "MOTHER": [9, 12], "FATHER": [15, 800]}
    call = _call("FRDA_FXN", calls)
    assert call.parental_fit is not None and call.parental_fit.result == "not_told"
    for allele in call.alleles:
        # An allele without a length is compared with nothing.
        roles = None if allele.bp_length is None else ["mother"]
        assert (allele.parents and [parent.role for parent in allele.parents]) == roles
    # Both parents have it, or neither has.
    both = _call("FRDA_FXN", {**calls, "FATHER": [9, 800]}).parental_fit
    assert both is not None and both.result == "fits"
    assert _call("FRDA_FXN", {**calls, "MOTHER": [12, 20]}).parental_fit.result == "does_not_fit"  # type: ignore[union-attr]


NOT_COMPARED = ("father", "not_compared", None)


@pytest.mark.parametrize(
    ("child", "mother", "fit", "alleles"),
    [
        ([9, 14], [9, 20], "fits", [[("mother", "fits", 9)], [NOT_COMPARED]]),
        # Either may be hers.
        ([9, 20], [9, 20], "fits", [[("mother", "fits", 9), NOT_COMPARED], [("mother", "fits", 20), NOT_COMPARED]]),
        # A normal allele she lacks is the father's, though she shows one length.
        ([9, 14], [9, 9], "fits", [[("mother", "fits", 9)], [NOT_COMPARED]]),
        # An abnormal one may be hers: it changed length, or was not read in her.
        ([9, 800], [9, 700], "fits", [[("mother", "fits", 9), NOT_COMPARED], [("mother", "changed", 700), NOT_COMPARED]]),
        ([9, 800], [9, 9], "fits", [[("mother", "fits", 9), NOT_COMPARED], [("mother", "one_length", 9), NOT_COMPARED]]),
        ([9, 800], [9, 20], "fits", [[("mother", "fits", 9)], [NOT_COMPARED]]),
        ([12, 15], [9, 20], "does_not_fit", [[], []]),
        ([12, 15], [9, 9], "not_told", [[("mother", "one_length", 9), NOT_COMPARED]] * 2),
    ],
)
def test_with_one_parent_one_allele_must_fit(child: list[Allele], mother: list[Allele], fit: str, alleles: list[Any]) -> None:
    calls: Calls = {"CHILD": child, "MOTHER": mother}
    assert _read("FRDA_FXN", calls, links=MOTHER_ONLY) == (fit, alleles)
    # A father of whom there is no call, or none with a length, reads as one not in the analysis.
    assert _read("FRDA_FXN", calls) == (fit, alleles)
    assert _read("FRDA_FXN", {**calls, "FATHER": [(9, None)]}) == (fit, alleles)
    call = _call("FRDA_FXN", calls)
    assert call.parental_fit is not None and call.parental_fit.compared_with == ["mother"]


def test_a_child_without_a_parent_to_compare_has_no_reading() -> None:
    assert _read("FRDA_FXN", {"CHILD": [9, 14]}) is None
    assert _read("FRDA_FXN", {"CHILD": [9, 14], "MOTHER": [9, 14]}, links=[]) is None
    assert _read("FRDA_FXN", {"CHILD": [(9, None)], "MOTHER": [9, 14]}) is None


def test_a_sons_x_is_his_mothers() -> None:
    calls: Calls = {"CHILD": [300], "MOTHER": [30, 82], "FATHER": [28]}
    assert _read("FXS_FMR1", calls, sex="male") == ("fits", [[("mother", "changed", 82)]])
    assert _read("FXS_FMR1", {**calls, "CHILD": [30, 30]}, sex="male") == ("fits", [[("mother", "fits", 30)]] * 2)
    # His father's allele explains nothing.
    assert _read("FXS_FMR1", {**calls, "CHILD": [28]}, sex="male") == ("does_not_fit", [[]])
    fit = _call("FXS_FMR1", calls, sex="male").parental_fit
    assert fit is not None and fit.compared_with == ["mother"]
    assert _read("FXS_FMR1", {**calls, "CHILD": [300], "MOTHER": [30, 30]}, sex="male") == (
        "not_told",
        [[("mother", "one_length", 30)]],
    )


def test_a_daughter_has_her_fathers_single_x() -> None:
    calls: Calls = {"CHILD": [28, 300], "MOTHER": [20, 82], "FATHER": [28]}
    assert _read("FXS_FMR1", calls) == ("fits", [[("father", "fits", 28)], [("mother", "changed", 82)]])
    # His one allele is all he has: an allele that is not his is not one he may hide.
    assert _read("FXS_FMR1", {**calls, "CHILD": [20, 32]}) == ("does_not_fit", [[("mother", "fits", 20)], []])


def test_an_x_that_cannot_be_read_is_not_compared() -> None:
    calls: Calls = {"CHILD": [28, 300], "MOTHER": [20, 82], "FATHER": [28]}
    assert _read("FXS_FMR1", calls, sex="und") is None
    # A man with two different alleles: a son's reading, or his father's.
    assert _read("FXS_FMR1", calls, sex="male") is None
    assert _read("FXS_FMR1", {**calls, "FATHER": [28, 34]}) == (
        "fits",
        [[NOT_COMPARED], [("mother", "changed", 82)]],
    )


def test_an_x_locus_in_a_pseudo_autosomal_region_is_read_as_an_autosome() -> None:
    calls: Calls = {"CHILD": [28, 34], "MOTHER": [20, 34], "FATHER": [28, 40]}
    par1 = {"start": 1_000_000, "end": 1_000_060}
    assert _read("FXS_FMR1", calls, sex="male", **par1) == ("fits", [[("father", "fits", 28)], [("mother", "fits", 34)]])


def test_the_catalogue_has_no_locus_on_the_y() -> None:
    """A son's Y is his father's: a release with such a locus needs that rule here."""
    assert "chrY" not in {locus["metadata"]["chrom"] for locus in shipped_strchive_loci()}


def test_a_parents_two_samples_are_one_parent() -> None:
    calls: Calls = {"CHILD": [12, 800], "MOTHER": [9, 9], "MOTHER-SALIVA": [9, 801], "FATHER": [12, 15]}
    linked = [("MOTHER", "MOTHER-SALIVA")]
    assert _read("FRDA_FXN", calls, same_person=linked) == (
        "fits",
        [[("father", "fits", 12)], [("mother", "fits", 801)]],
    )
    # One of the samples shows both her alleles: none is left that was not read.
    assert _read("FRDA_FXN", {**calls, "MOTHER-SALIVA": [9, 20]}, same_person=linked) == (
        "does_not_fit",
        [[("father", "fits", 12)], []],
    )
    # The second sample alone was read: it is the mother's all the same.
    del calls["MOTHER"]
    assert _read("FRDA_FXN", calls, same_person=linked) == (
        "fits",
        [[("father", "fits", 12)], [("mother", "fits", 801)]],
    )


def test_each_sample_of_each_child_is_read_alone() -> None:
    calls: Calls = {
        "CHILD": [9, 12],
        "CHILD-SALIVA": [9, 25],
        "SIBLING": [15, 20],
        "MOTHER": [9, 20],
        "FATHER": [12, 15],
    }
    family = {
        "links": [*_TRIO, ("MOTHER", "mother", "SIBLING"), ("FATHER", "father", "SIBLING")],
        "same_person": [("CHILD", "CHILD-SALIVA")],
    }
    fits = {sample: _call("FRDA_FXN", calls, sample=sample, **family).parental_fit for sample in calls}
    assert {sample: fit.result for sample, fit in fits.items() if fit} == {
        "CHILD": "fits",
        "CHILD-SALIVA": "does_not_fit",
        "SIBLING": "fits",
    }


def test_a_locus_outside_the_catalogue_is_left_out() -> None:
    calls: Calls = {"CHILD": [9, 12], "MOTHER": [9, 20], "FATHER": [12, 15]}
    assert _read("FRDA_FXN", calls) is not None
    assert _read("FRDA_FXN", calls, strchive_id=None) is None
    assert _read("FRDA_FXN", calls, motif=None) is None


def test_a_file_that_read_another_region_is_not_compared() -> None:
    # Its lengths are of other bases. The father's file reads 30 bases more than the family's.
    calls: Calls = {"CHILD": [9, 12], "MOTHER": [9, 20], "FATHER": [12, 15]}
    assert _read("FRDA_FXN", calls, father_region=(60_000_000, 60_000_090)) == (
        "fits",
        [[("mother", "fits", 9)], [NOT_COMPARED]],
    )


def test_no_status_changes() -> None:
    calls: Calls = {"CHILD": [12, 800], "MOTHER": [9, 20], "FATHER": [12, 15]}
    [alone] = _table(("FRDA_FXN", calls), links=[]).loci
    [read] = _table(("FRDA_FXN", calls)).loci
    assert read.calls["CHILD"].parental_fit is not None
    reading = {"parental_fit": True, "alleles": {"__all__": {"parents"}}}
    assert read.status == alone.status
    for sample, call in read.calls.items():
        assert call.model_dump(exclude=reading) == alone.calls[sample].model_dump(exclude=reading)


def _evidence(table: FamilyRepeatExpansionTableOut, locus_id: str) -> dict[str, Any]:
    """What a review of the locus freezes: its entry in the signed record's section."""
    session = FragmentSession({"FROM repeat_loci": SIGNED_CATALOGUE_ROWS})
    section = asyncio.run(repeat_expansion_calls(session, family_context(), table))  # type: ignore[arg-type]
    evidence = repeat_locus_evidence(section, locus_id)
    assert evidence is not None
    return evidence


def test_a_changed_pedigree_changes_the_reviews_of_the_loci_whose_reading_changed() -> None:
    fxn: Calls = {"CHILD": [12, 800], "MOTHER": [9, 700], "FATHER": [12, 15]}
    fmr1: Calls = {"CHILD": [300], "MOTHER": [30, 82], "FATHER": [28]}
    trio = _table(("FRDA_FXN", fxn), ("FXS_FMR1", fmr1), sex="male")
    frozen = _evidence(trio, "FRDA_FXN")
    [child] = [call for call in frozen["calls"] if call["sample"] == "CHILD"]
    assert child["parental_fit"] == {"compared_with": ["mother", "father"], "result": "fits"}
    assert child["alleles"][1]["parents"] == [
        {"role": "mother", "match": "changed", "repeat_count": 700, "bp_length": 2_100}
    ]

    # The man recorded as the father turns out not to be.
    corrected = _table(("FRDA_FXN", fxn), ("FXS_FMR1", fmr1), sex="male", links=MOTHER_ONLY)
    drift = finding_drift({"evidence": frozen}, _evidence(corrected, "FRDA_FXN"))
    assert drift["status"] == "changed"
    assert all(change.startswith("calls[CHILD].") for change in drift["changes"])
    # A son's X is read from his mother alone, so his FMR1 reading, and its review, stand.
    assert finding_drift({"evidence": _evidence(trio, "FXS_FMR1")}, _evidence(corrected, "FXS_FMR1")) == {
        "status": "unchanged",
        "changes": [],
    }
