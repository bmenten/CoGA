"""Whose carrier tests the disease haplotypes rest on (``pgt_carrier_tests``, REQ-PGT-016): the people a
sign-out asks for the variant tested and the report's number, and nobody else.

The rule itself is read with a plain ``tell`` of three relatives; what the analysis names in a family is read
from its phased genotypes to the calls (``_pgt_haplotype_pipeline``, the couple of
``test_pgt_carrier_relatives.py``). Synthetic IDs and genotypes only.
"""

from __future__ import annotations

import threading
from collections.abc import Sequence
from typing import Any
from unittest.mock import Mock

import pytest

from backend.app.services import pgt_analysis, pgt_disease_haplotype
from backend.app.services.pgt_carrier_tests import MOST_TESTED, whose_tests_count
from backend.app.services.pgt_disease_haplotype import DiseaseModel
from backend.tests.test_pgt_carrier_relatives import (
    COUPLE,
    COUPLE_CARRIERS,
    EMBRYOS,
    GRANDFATHERS,
    NEITHER_GRANDFATHER,
    _misread_grandfather,
    analysis,
)
from backend.tests.test_pgt_x_linked_relatives import _indication as _x_linked

TOLD = DiseaseModel(mode="recessive", signatures=(), informative=True)
UNTOLD = DiseaseModel(mode="recessive", signatures=(), informative=False)


def _member(name: str, carrier_status: str = "not_carrier", **fields: Any) -> dict[str, Any]:
    return {"sample_id": name, "clinical_status": "unknown", "carrier_status": carrier_status, **fields}


def _told_by(*enough: set[str]):
    """The haplotypes are told as soon as the carrier statuses of any of these sets of people are known."""

    def tell(members: Sequence[Any]) -> DiseaseModel:
        known = {str(m.get("person_id") or m["sample_id"]) for m in members if m["carrier_status"] != "unknown"}
        return TOLD if any(some <= known for some in enough) else UNTOLD

    return tell


@pytest.mark.parametrize(
    ("enough", "expected"),
    [
        # The affected relatives alone tell it.
        ([set()], set()),
        ([{"A"}], {"A"}),
        ([{"A", "B"}], {"A", "B"}),
        # Either would do: the calls rest on each of them.
        ([{"A"}, {"B"}], {"A", "B"}),
        ([{"A"}, {"B", "C"}], {"A", "B", "C"}),
        # C only comes beside those who tell it already.
        ([{"A", "B"}, {"A", "B", "C"}], {"A", "B"}),
    ],
)
def test_a_test_counts_where_some_tests_tell_the_haplotypes_and_no_longer_do_without_it(
    enough: list[set[str]], expected: set[str]
) -> None:
    assert whose_tests_count([_member(name) for name in "ABC"], _told_by(*enough)) == expected


@pytest.mark.parametrize(
    ("clearing", "expected"), [("B", {"B"}), ("BC", {"B", "C"})], ids=["one clears it", "either clears it"]
)
def test_a_test_counts_that_only_takes_away_the_doubt_another_s_brings(clearing: str, expected: set[str]) -> None:
    """The affected relatives alone tell it, but A's record puts it in doubt unless a clearing one is known too."""

    def tell(members: Sequence[Any]) -> DiseaseModel:
        known = {m["sample_id"] for m in members if m["carrier_status"] != "unknown"}
        return UNTOLD if "A" in known and not known.intersection(clearing) else TOLD

    assert whose_tests_count([_member(name) for name in "ABC"], tell) == expected


@pytest.mark.parametrize(
    ("member", "tested"),
    [
        (_member("A"), True),
        (_member("A", "carrier", carrier_type="proven"), True),
        # It follows from the pedigree, or was only told: there is no report to ask for.
        (_member("A", "carrier", carrier_type="obligate"), False),
        (_member("A", "carrier", carrier_type="reported"), False),
        (_member("A", "carrier", carrier_type="proven", clinical_status="affected"), False),
        # The donor an indication states to be without the disease.
        (_member("A", donor=True), False),
    ],
    ids=["not a carrier", "proven", "obligate", "reported", "affected", "stated donor"],
)
def test_only_a_carrier_test_is_asked_for(member: dict[str, Any], tested: bool) -> None:
    assert whose_tests_count([member], _told_by({"A"})) == ({"A"} if tested else set())


def test_the_samples_of_one_person_are_one_person_with_one_test() -> None:
    twice = [_member("MOTHER", person_id="MOTHER"), _member("MOTHER2", person_id="MOTHER")]
    assert whose_tests_count(twice, _told_by({"MOTHER"})) == {"MOTHER"}


def test_a_family_with_very_many_tested_relatives_is_asked_for_all_of_them() -> None:
    names = [f"R{number:02}" for number in range(MOST_TESTED + 1)]

    def never(_members: Sequence[Any]) -> DiseaseModel:
        raise AssertionError("trying each set of them would take seconds")

    assert whose_tests_count([_member(name) for name in names], never) == set(names)


def test_the_analysis_works_out_whose_tests_count_without_holding_the_server(monkeypatch: pytest.MonkeyPatch) -> None:
    # An X-linked recessive family with as many tested people as are tried: the father, and the mother's father and
    # sisters. Whom the calls rest on is worked out for the calls, not again at each set of the tested, and the sets
    # are tried beside the event loop, which answers everybody's requests.
    rests_on = Mock(wraps=pgt_disease_haplotype.sides_read)
    monkeypatch.setattr(pgt_disease_haplotype, "sides_read", rests_on)
    threads: list[threading.Thread] = []

    def counting(*read: Any) -> set[str]:
        threads.append(threading.current_thread())
        return whose_tests_count(*read)

    monkeypatch.setattr(pgt_analysis, "whose_tests_count", counting)
    sisters = [f"SISTER{number}" for number in range(MOST_TESTED - 2)]
    indication = _x_linked(
        monkeypatch, {"GRANDMOTHER": ("M1", "G1"), "GRANDFATHER": ("M0",), **dict.fromkeys(sisters, ("M0", "G1"))},
        dict.fromkeys(["MOTHER", *sisters], ("GRANDFATHER", "GRANDMOTHER")),
        affected=["SON"], clear=["GRANDFATHER", "FATHER", *sisters],
    )

    assert indication.disease_haplotype_resolved is True and indication.carrier_tests_of == []
    assert rests_on.call_count <= 3
    [thread] = threads
    assert thread is not threading.main_thread()


def test_a_test_is_asked_for_where_a_relative_whose_block_is_not_used_leaves_the_calls_to_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    family = {"MGF": GRANDFATHERS["MGF"], "MGM": ("GM0", "GM1"), **COUPLE, **EMBRYOS}
    carriers = {**COUPLE_CARRIERS, "MGF": "not_carrier", "MGM": "carrier"}
    # The mother's father tells the haplotype without her mother; with his markers off his block, only with her.
    assert analysis(monkeypatch, family, carriers).carrier_tests_of == ["MGF", "MOTHER"]
    misread = analysis(monkeypatch, family, carriers, genotypes=_misread_grandfather(family))
    assert misread.carrier_tests_of == ["MGF", "MGM", "MOTHER"]


def test_the_analysis_names_those_a_couples_calls_rest_on(monkeypatch: pytest.MonkeyPatch) -> None:
    family = {**GRANDFATHERS, **COUPLE, **EMBRYOS}
    carriers = {**COUPLE_CARRIERS, **NEITHER_GRANDFATHER}
    # No affected relative: the couple's own tests and the two grandfathers' tell the haplotypes.
    assert analysis(monkeypatch, family, carriers).carrier_tests_of == ["FATHER", "MGF", "MOTHER", "PGF"]
    # An affected child tells them alone, whatever else is recorded: nothing is asked.
    with_child = analysis(monkeypatch, {**family, "CHILD": ("F0", "GM0")}, carriers, affected=("CHILD",))
    assert with_child.disease_haplotype_resolved is True and with_child.carrier_tests_of == []
    # Nothing is told, so no call rests on a test.
    untold = analysis(monkeypatch, {**COUPLE, **EMBRYOS}, COUPLE_CARRIERS)
    assert untold.disease_haplotype_resolved is False and untold.carrier_tests_of == []


def test_the_analysis_names_the_one_whose_test_keeps_the_others_from_contradicting_each_other(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The affected child tells GM0 as the mother's disease haplotype. Her father, a proven carrier, has given her the
    # other one: with his test alone the two would contradict each other. That her mother, who gave her GM0, is a proven
    # carrier too takes that away: every call rests on the grandmother's test, though the child alone tells the same.
    family = {**COUPLE, "CHILD": ("F0", "GM0"), "MGF": ("GF0", "GF1"), "MGM": ("GM0", "GM1"), **EMBRYOS}
    proven = {**COUPLE_CARRIERS, "MGF": "carrier"}
    with_both = analysis(monkeypatch, family, {**proven, "MGM": "carrier"}, affected=("CHILD",))
    without_hers = analysis(monkeypatch, family, proven, affected=("CHILD",))

    assert with_both.disease_haplotype_resolved is True and with_both.contradictions == []
    assert [one.side for one in without_hers.contradictions] == ["maternal"]
    assert with_both.carrier_tests_of == ["MGM"]


def test_the_tests_one_side_is_told_by_are_asked_for_too(monkeypatch: pytest.MonkeyPatch) -> None:
    # The embryos stay uninformative, but each has the line the mother's side gives it.
    family = {"MGF": GRANDFATHERS["MGF"], **COUPLE, **EMBRYOS}
    indication = analysis(monkeypatch, family, {**COUPLE_CARRIERS, "MGF": "not_carrier"})
    assert all(embryo.one_side for embryo in indication.embryos)
    assert indication.carrier_tests_of == ["MGF", "MOTHER"]
