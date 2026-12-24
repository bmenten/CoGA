"""What an analyst may conclude of a PGT embryo (``pgt_conclusion_rules``, REQ-PGT-017).

Every pair of what CoGA says of an embryo and what may be concluded of it, with the note it needs, and that one
seen with a disease haplotype is never unaffected; the
chromosomes, whose note depends on what CoGA lists of the embryo; what a conclusion was made of, which a
changed result of the embryo changes and another embryo leaves as it is; and what a save is refused for.
Pure: no I/O. Synthetic values only.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, get_args

import pytest

from backend.app.schemas.families import InheritanceModel
from backend.app.schemas.pgt import (
    PgtAnalysisOut,
    PgtConcludedChromosomes,
    PgtConcludedResult,
    PgtOneSideTold,
    PgtRiskState,
)
from backend.app.schemas.pgt_conclusion import PgtEmbryoConclusionIn
from backend.app.services.pgt_conclusion_rules import (
    can_be_carrier,
    conclusion_choices,
    concluded_results,
    embryo_reading,
    result_choices,
    why_refused,
)
from backend.tests._signed_record_fixture import pgt_section

RESULTS = get_args(PgtConcludedResult)

# What may be concluded, by the call and what one parent's side tells of an uninformative embryo: "+" as it
# is, "n" with a note that says why, "-" never. In the order of RESULTS: at risk, carrier, unaffected, not
# affected (carrier status unknown), carrier or affected, inconclusive, no result.
PAIRS: list[tuple[PgtRiskState | None, PgtOneSideTold | None, str]] = [
    ("affected_or_at_risk", None, "+----nn"),
    ("carrier", None, "n+-nnnn"),
    ("unaffected_non_carrier", None, "nn+nnnn"),
    ("uninformative", None, "nnnnn++"),
    (None, None, "nnnnn++"),
    ("uninformative", "not_affected_carrier_unknown", "-nnn-++"),
    ("uninformative", "carrier_or_affected", "nn--n++"),
]


def _told(call: PgtRiskState | None, one_side: PgtOneSideTold | None, *, carrier: bool) -> str:
    needs_note = {choice.result: choice.needs_note for choice in result_choices(call, one_side, carrier=carrier)}
    return "".join("-" if result not in needs_note else "n" if needs_note[result] else "+" for result in RESULTS)


@pytest.mark.parametrize(("call", "one_side", "allowed"), PAIRS)
def test_what_may_be_concluded_beside_each_call(
    call: PgtRiskState | None, one_side: PgtOneSideTold | None, allowed: str
) -> None:
    assert len(allowed) == len(RESULTS)
    assert _told(call, one_side, carrier=True) == allowed


# The same of an embryo that cannot be a carrier: it is at risk or unaffected.
@pytest.mark.parametrize(
    ("call", "allowed"),
    [
        ("affected_or_at_risk", "+----nn"),
        ("unaffected_non_carrier", "n-+--nn"),
        ("uninformative", "n-n--++"),
        (None, "n-n--++"),
    ],
)
def test_no_result_speaks_of_a_carrier_where_the_embryo_cannot_be_one(call: PgtRiskState | None, allowed: str) -> None:
    assert _told(call, None, carrier=False) == allowed


@pytest.mark.parametrize(
    ("model", "carriers"),
    [
        ("AD", set()),
        ("XLD", set()),
        ("XLR", {"female", "und", None}),
        ("AR", {"male", "female", "und", None}),
        # No model the haplotypes trace: nothing tells.
        ("mitochondrial", {"male", "female", "und", None}),
        (None, {"male", "female", "und", None}),
    ],
)
def test_who_can_be_a_carrier(model: InheritanceModel | None, carriers: set[str | None]) -> None:
    assert {sex for sex in ("male", "female", "und", None) if can_be_carrier(model, sex)} == carriers


@pytest.mark.parametrize(("model", "sex", "offered"), [("AR", "male", True), ("XLR", "male", False), ("AD", "female", False)])
def test_the_choices_follow_the_indications_model_and_the_embryos_sex(
    model: InheritanceModel, sex: str, offered: bool
) -> None:
    def change(analysis: dict[str, Any]) -> None:
        _at_indication(inheritance_model=model)(analysis)
        _at_embryo(call="uninformative", sex=sex)(analysis)

    [choices] = conclusion_choices(_analysis(change))
    [at] = choices.indications
    assert ("carrier" in {choice.result for choice in at.results}) is offered


def _seen(homologs: list[tuple[str, str]], **values: Any) -> dict[str, Any]:
    """EMB1 not called, carrying these homologs all over the ROI; ``values`` over that."""
    inherited = [
        {"origin": origin, "homolog": homolog, "start": 117400000, "end": 117700000} for origin, homolog in homologs
    ]
    return {"call": "uninformative", "inherited": inherited, **values}


# Every result; those left for one seen with a disease haplotype, a carrier or affected.
ANY, NOT_CLEAR = "nnnnn++", "nn--n++"


@pytest.mark.parametrize(
    ("indication", "embryo", "offered"),
    [
        # The mother's disease haplotype, and nothing read of the father's side.
        ({}, _seen([("maternal", "1")], roi_not_covered=True), NOT_CLEAR),
        ({}, _seen([("maternal", "0")], roi_not_covered=True), ANY),
        # A daughter under an X-linked recessive model, whose father's side is undecided.
        ({"inheritance_model": "XLR"}, _seen([("paternal", "0"), ("maternal", "1")], undecided_sides=["paternal"]), NOT_CLEAR),
        # Of one whose sex is not recorded, who may be a son, the father's X tells nothing.
        ({"inheritance_model": "XLR"}, _seen([("paternal", "1"), ("maternal", "0")], sex=None), ANY),
        ({"inheritance_model": "XLR"}, _seen([("paternal", "1")], roi_not_covered=True), NOT_CLEAR),
        # Something recorded of the family is wrong, or nothing bears the embryo's block out: nothing is told of it.
        ({"contradictions": [{"side": "paternal", "members": []}]}, _seen([("maternal", "1")]), ANY),
        ({}, _seen([("maternal", "1")], qc=None), ANY),
        ({}, _seen([("maternal", "1")], mixed_homologs=["maternal"]), ANY),
        ({}, _seen([("maternal", "1")], markers_off_block=["maternal"]), ANY),
        ({}, _seen([("maternal", "1")], sides_without_markers=["maternal"]), ANY),
        # The other side's markers say nothing of this one.
        ({}, _seen([("maternal", "1")], mixed_homologs=["paternal"]), NOT_CLEAR),
        # Its call says it already.
        ({}, _seen([("maternal", "1")], call="carrier"), "n+-nnnn"),
    ],
    ids=[
        "seen with it", "seen with the other", "X-linked, a daughter", "X-linked, no sex",
        "the father's X in a daughter", "contradiction", "no markers counted", "mixed",
        "off the block", "no markers", "the other side mixed", "called",
    ],
)
def test_an_embryo_seen_with_a_disease_haplotype_is_never_concluded_unaffected(
    indication: dict[str, Any], embryo: dict[str, Any], offered: str
) -> None:
    def change(analysis: dict[str, Any]) -> None:
        both = [
            {"origin": origin, "homolog": homolog, "kind": "x-linked", "read_from": []}
            for origin, homolog in (("paternal", "1"), ("maternal", "1"))
        ]
        _at_indication(**{"inheritance_model": "AR", "contradictions": [], "disease_haplotypes": both, **indication})(analysis)
        _at_embryo(**{"sex": "female", **embryo})(analysis)

    [choices] = conclusion_choices(_analysis(change))
    needs_note = {choice.result: choice.needs_note for choice in choices.indications[0].results}
    assert "".join("-" if one not in needs_note else "n" if needs_note[one] else "+" for one in RESULTS) == offered


def test_every_call_and_every_line_of_one_side_is_in_the_table() -> None:
    assert {call for call, _side, _allowed in PAIRS} == {*get_args(PgtRiskState), None}
    assert {side for _call, side, _allowed in PAIRS} == {*get_args(PgtOneSideTold), None}


def _analysis(change: Callable[[dict[str, Any]], None] = lambda _analysis: None) -> PgtAnalysisOut:
    """The signed fixture's analysis of the one embryo EMB1, whose chromosome 16 was not read and which has a
    trisomy 21, with ``change`` made to it."""
    analysis = pgt_section()
    change(analysis)
    return PgtAnalysisOut.model_validate(analysis)


def _embryo_copy_number(analysis: dict[str, Any]) -> dict[str, Any]:
    [embryo] = analysis["copy_number"]["embryos"]
    return embryo


def _second_caller(unread: list[str]) -> Callable[[dict[str, Any]], None]:
    def change(analysis: dict[str, Any]) -> None:
        embryo = _embryo_copy_number(analysis)
        embryo["changes"] = []
        embryo["callers"].append({**embryo["callers"][0], "source": "wisecondorx", "unread_chromosomes": unread})

    return change


def _nothing_called(analysis: dict[str, Any]) -> None:
    embryo = _embryo_copy_number(analysis)
    embryo["changes"] = []
    embryo["callers"][0]["unread_chromosomes"] = []


@pytest.mark.parametrize(
    ("change", "nothing_seen_needs_note"),
    [
        (_nothing_called, False),
        # A gain is listed; a chromosome was not read; no segments were imported; the list was not read.
        (lambda analysis: _embryo_copy_number(analysis)["callers"][0].update(unread_chromosomes=[]), True),
        (lambda analysis: _embryo_copy_number(analysis).update(changes=[]), True),
        (lambda analysis: _embryo_copy_number(analysis).update(changes=[], callers=[]), True),
        (lambda analysis: analysis.update(copy_number={"unavailable": "Not read."}), True),
        # The other caller read the chromosome this one could not, or could not either.
        (_second_caller([]), False),
        (_second_caller(["16", "22"]), True),
    ],
    ids=["read and none", "a gain", "chr16 not read", "no segments", "list not read", "read by the other", "read by neither"],
)
def test_nothing_seen_needs_a_note_unless_coga_read_every_chromosome_and_lists_nothing(
    change: Callable[[dict[str, Any]], None], nothing_seen_needs_note: bool
) -> None:
    [choices] = conclusion_choices(_analysis(change))
    assert {choice.chromosomes: choice.needs_note for choice in choices.chromosomes} == {
        **dict.fromkeys(get_args(PgtConcludedChromosomes), True),
        "not_requested": False,
        "no_abnormality_seen": nothing_seen_needs_note,
    }


def _at_indication(**values: Any) -> Callable[[dict[str, Any]], None]:
    return lambda analysis: analysis["indications"][0].update(values)


def _at_embryo(**values: Any) -> Callable[[dict[str, Any]], None]:
    return lambda analysis: analysis["indications"][0]["embryos"][0].update(values)


@pytest.mark.parametrize(
    "change",
    [
        _at_indication(inheritance_model="AD"),
        _at_indication(clear_donor="sperm"),
        _at_indication(label="CFTR (exon 10)"),
        lambda analysis: analysis["indications"][0]["region_of_interest"].update(start=117480026),
        lambda analysis: analysis["indications"][0]["disease_haplotypes"][0].update(origin="maternal"),
        _at_indication(disease_haplotypes=[]),
        _at_indication(contradictions=[]),
        _at_indication(
            phase_corrections=[{"parent": "FATHER1", "side": "father", "chr": "7", "position": 1, "end": 2}]
        ),
        lambda analysis: _at_indication(
            gated_members=[{"sample": "SIB1", "qc": analysis["indications"][0]["embryos"][0]["qc"]}]
        )(analysis),
        _at_embryo(sex="male"),
        _at_embryo(call="uninformative"),
        _at_embryo(one_side="carrier_or_affected"),
        _at_embryo(sex_dependent={"if_male": "affected_or_at_risk", "if_female": "carrier"}),
        _at_embryo(roi_not_covered=True),
        _at_embryo(undecided_sides=["maternal"]),
        _at_embryo(mixed_homologs=["paternal"]),
        _at_embryo(markers_off_block=["paternal"]),
        _at_embryo(sides_without_markers=["maternal"]),
        _at_embryo(recombinations=[117490000]),
        _at_embryo(
            qc_verdict={
                "status": "warning",
                "sides": ["paternal"],
                "findings": [{"measure": "informative_sites", "value": 3, "threshold": 20}],
            }
        ),
        lambda analysis: analysis["indications"].append({**analysis["indications"][0], "position": 2}),
        lambda analysis: _embryo_copy_number(analysis).update(changes=[]),
        lambda analysis: _embryo_copy_number(analysis).update(shorter_calls=3),
        lambda analysis: _embryo_copy_number(analysis)["callers"][0].update(gain_log2=0.2),
        lambda analysis: analysis.update(copy_number={"unavailable": "Not read."}),
    ],
)
def test_a_changed_result_of_the_embryo_is_another_reading(change: Callable[[dict[str, Any]], None]) -> None:
    changed = _analysis(change)
    assert embryo_reading(changed, "EMB1") != embryo_reading(_analysis(), "EMB1")
    assert conclusion_choices(changed)[0].reading != conclusion_choices(_analysis())[0].reading


def _uncalled(homologs: list[tuple[str, str]], **values: Any) -> PgtAnalysisOut:
    """The analysis with EMB1 not called, carrying these homologs at the ROI, in blocks of 100 kb."""
    inherited = [
        {"origin": origin, "homolog": homolog, "start": 117400000 + at * 100000, "end": 117500000 + at * 100000}
        for at, (origin, homolog) in enumerate(homologs)
    ]
    return _analysis(_at_embryo(**{"call": "uninformative", **values, "inherited": inherited}))


def test_the_homologs_of_an_embryo_that_was_not_called_are_what_its_conclusion_was_made_of() -> None:
    concluded_on = embryo_reading(_uncalled([("paternal", "0"), ("maternal", "1")]), "EMB1")
    assert embryo_reading(_uncalled([("paternal", "1"), ("maternal", "1")]), "EMB1") != concluded_on
    # The same homologs in other blocks are the same reading.
    assert embryo_reading(_uncalled([("maternal", "1"), ("paternal", "0"), ("paternal", "0")]), "EMB1") == concluded_on
    # A called embryo's call says what matters of them.
    called = [
        embryo_reading(_uncalled([("paternal", homolog)], call="carrier"), "EMB1") for homolog in ("0", "1")
    ]
    assert called[0] == called[1]


def _numbered_the_other_way_round(analysis: dict[str, Any], call: str | None) -> None:
    _at_embryo(call=call)(analysis)
    indication = analysis["indications"][0]
    for homolog in (*indication["disease_haplotypes"], *indication["embryos"][0]["inherited"]):
        homolog["homolog"] = {"0": "1", "1": "0"}[homolog["homolog"]]


@pytest.mark.parametrize(("call", "stands"), [("carrier", True), ("uninformative", False), (None, False)])
def test_a_new_phased_file_that_exchanges_a_parents_haplotypes_leaves_a_called_embryos_reading(
    call: str | None, stands: bool
) -> None:
    # The number says which of the two the file wrote first. Without a call the analyst read the numbers.
    before = _analysis(_at_embryo(call=call))
    after = _analysis(lambda analysis: _numbered_the_other_way_round(analysis, call))
    assert after.indications[0].disease_haplotypes != before.indications[0].disease_haplotypes
    assert (embryo_reading(after, "EMB1") == embryo_reading(before, "EMB1")) is stands
    assert (conclusion_choices(after)[0].reading == conclusion_choices(before)[0].reading) is stands


def test_which_homolog_has_the_disease_is_what_the_conclusion_of_an_uncalled_embryo_was_made_of() -> None:
    def of_the_other(analysis: dict[str, Any]) -> None:
        _at_embryo(call="uninformative")(analysis)
        analysis["indications"][0]["disease_haplotypes"][0].update(homolog="0")

    concluded_on = embryo_reading(_analysis(_at_embryo(call="uninformative")), "EMB1")
    assert embryo_reading(_analysis(of_the_other), "EMB1") != concluded_on


def _with_a_second_embryo(analysis: dict[str, Any]) -> None:
    analysis["indications"][0]["embryos"].append(
        {**analysis["indications"][0]["embryos"][0], "sample": "EMB2", "call": "affected_or_at_risk"}
    )
    analysis["combined"].append({**analysis["combined"][0], "sample": "EMB2", "call": "affected_or_at_risk"})
    analysis["copy_number"]["embryos"].append({**_embryo_copy_number(analysis), "sample": "EMB2", "changes": []})


@pytest.mark.parametrize(
    "change",
    [
        # An embryo of a later cycle, more sites counted, and the bands' names loaded anew.
        _with_a_second_embryo,
        lambda analysis: analysis["indications"][0]["embryos"][0]["qc"].update(informative_sites=900),
        lambda analysis: _embryo_copy_number(analysis)["changes"][0]["calls"][0].update(iscn=None),
    ],
    ids=["another embryo", "a count", "the ISCN code"],
)
def test_what_is_not_the_embryos_result_leaves_its_reading(change: Callable[[dict[str, Any]], None]) -> None:
    assert embryo_reading(_analysis(change), "EMB1") == embryo_reading(_analysis(), "EMB1")


def _conclusion(**fields: Any) -> PgtEmbryoConclusionIn:
    return PgtEmbryoConclusionIn.model_validate(
        {
            "results": [{"position": 1, "result": "carrier"}],
            "chromosomes": "not_requested",
            "note": None,
            **fields,
        }
    )


@pytest.mark.parametrize(
    ("conclusion", "refusal"),
    [
        (_conclusion(), None),
        (_conclusion(results=[]), "at each of the family's indications"),
        (_conclusion(results=[{"position": 2, "result": "carrier"}]), "at each of the family's indications"),
        # The embryo is a carrier by its call: it is not unaffected, with or without a reason.
        (_conclusion(results=[{"position": 1, "result": "unaffected_non_carrier"}], note="Seen."), "at indication 1"),
        (_conclusion(results=[{"position": 1, "result": "inconclusive"}]), "needs a note"),
        (_conclusion(results=[{"position": 1, "result": "inconclusive"}], note="  "), "needs a note"),
        (_conclusion(results=[{"position": 1, "result": "inconclusive"}], note="Few markers."), None),
        (_conclusion(chromosomes="abnormal"), "needs a note"),
        (_conclusion(chromosomes="abnormal", note="Trisomy 21."), None),
        # CoGA lists a trisomy 21 of it.
        (_conclusion(chromosomes="no_abnormality_seen"), "needs a note"),
    ],
)
def test_what_a_save_is_refused_for(conclusion: PgtEmbryoConclusionIn, refusal: str | None) -> None:
    [choices] = conclusion_choices(_analysis())
    said = why_refused(conclusion, choices)
    assert said is None if refusal is None else said is not None and refusal in said


def test_a_concluded_result_stands_beside_the_call_it_was_made_of() -> None:
    [concluded] = concluded_results(_analysis(), "EMB1", _conclusion())
    assert concluded.model_dump() == {
        "position": 1,
        "label": "CFTR",
        "call": "carrier",
        "one_side": None,
        "result": "carrier",
    }
