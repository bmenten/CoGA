"""Whether a NIPT's pregnancy lies within the population the test is validated for
(``pregnancy_population``), and the facts it is read from (``schemas/pregnancy``). All values are
synthetic."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from backend.app.schemas.pregnancy import CIRCUMSTANCES, PregnancyFacts
from backend.app.services.pregnancy_population import CIRCUMSTANCE_WORDS, population_statement

MONOGENIC, CONVENTIONAL = "monogenic_nipt", "conventional_nipt"
NAMED = ["vanishing_twin", "maternal_transplant", "recent_transfusion", "maternal_malignancy"]


def _facts(age: str | None = "13+2", circumstances: Any = ()) -> PregnancyFacts:
    return PregnancyFacts(
        gestational_age=age, circumstances=None if circumstances is None else list(circumstances)
    )


def _standing(analysis_type: str, *, fetuses: int = 1, **facts: Any) -> str:
    return population_statement(analysis_type, facts=_facts(**facts), fetuses=fetuses)[0]


def _statement(analysis_type: str, *, fetuses: int = 1, **facts: Any) -> str:
    return population_statement(analysis_type, facts=_facts(**facts), fetuses=fetuses)[1]


@pytest.mark.parametrize("analysis_type", [MONOGENIC, CONVENTIONAL])
def test_a_pregnancy_is_within_the_population_only_when_every_fact_is_stated(analysis_type: str) -> None:
    assert population_statement(analysis_type, facts=_facts(), fetuses=1) == (
        "within",
        "Within the validated population: 13 weeks + 2 days at sampling; 1 fetus; no special circumstances known.",
    )
    assert _statement(analysis_type, age=None) == (
        "Not known to be within the validated population: gestational age at sampling not stated; 1 fetus; "
        "no special circumstances known."
    )
    assert _statement(analysis_type, fetuses=0) == (
        "Not known to be within the validated population: 13 weeks + 2 days at sampling; number of fetuses not "
        "stated; no special circumstances known."
    )
    assert _statement(analysis_type, circumstances=None) == (
        "Not known to be within the validated population: 13 weeks + 2 days at sampling; 1 fetus; special "
        "circumstances not stated."
    )


@pytest.mark.parametrize("analysis_type", [MONOGENIC, CONVENTIONAL])
def test_twelve_weeks_exactly_is_not_more_than_twelve_weeks(analysis_type: str) -> None:
    ages = ("9+6", "11+6", "12+0", "12+1", "13+0", "24+0")
    assert [_standing(analysis_type, age=age) for age in ages] == ["outside"] * 3 + ["within"] * 3
    assert "12 weeks + 0 days at sampling (validated: more than 12 weeks)" in _statement(analysis_type, age="12+0")
    assert "12 weeks + 1 day at sampling;" in _statement(analysis_type, age="12+1")


def test_each_test_has_its_own_number_of_fetuses() -> None:
    assert [_standing(MONOGENIC, fetuses=count) for count in (1, 2, 3)] == ["within", "outside", "outside"]
    assert [_standing(CONVENTIONAL, fetuses=count) for count in (1, 2, 3)] == ["within", "within", "outside"]
    assert "2 fetuses (validated: a singleton pregnancy)" in _statement(MONOGENIC, fetuses=2)
    assert "3 fetuses (validated: a singleton or a twin pregnancy)" in _statement(CONVENTIONAL, fetuses=3)


def test_a_circumstance_counts_as_the_technical_file_names_it_for_the_test() -> None:
    # TF-01 §3.7 names four for the conventional NIPT; §3.1 none for the monogenic NIPT.
    assert [_standing(CONVENTIONAL, circumstances=[name]) for name in CIRCUMSTANCES] == ["outside"] * 4 + ["unknown"]
    assert [_standing(MONOGENIC, circumstances=[name]) for name in CIRCUMSTANCES] == ["unknown"] * 5
    assert "vanishing twin (outside the validated population)" in _statement(CONVENTIONAL, circumstances=NAMED)
    assert _statement(MONOGENIC, circumstances=["egg_donation"]) == (
        "Not known to be within the validated population: 13 weeks + 2 days at sampling; 1 fetus; egg donation (the "
        "validated population does not say whether it is included)."
    )


def test_outside_wins_over_a_fact_that_is_not_stated_and_both_are_named() -> None:
    standing, statement = population_statement(CONVENTIONAL, facts=_facts(age="11+3", circumstances=None), fetuses=0)
    assert standing == "outside"
    assert statement == (
        "Outside the validated population: 11 weeks + 3 days at sampling (validated: more than 12 weeks); number of "
        "fetuses not stated; special circumstances not stated."
    )


def test_every_circumstance_has_its_words() -> None:
    assert tuple(CIRCUMSTANCE_WORDS) == CIRCUMSTANCES


def test_circumstances_are_held_once_and_in_the_order_of_the_list() -> None:
    assert _facts(circumstances=["egg_donation", "vanishing_twin", "egg_donation"]).circumstances == [
        "vanishing_twin",
        "egg_donation",
    ]
    assert _facts(circumstances=[]) != _facts(circumstances=None)


@pytest.mark.parametrize("age", ["12", "12+7", "12.3", "50+0", "112+3", "12 +3", "", "12+3 "])
def test_a_gestational_age_is_weeks_and_days(age: str) -> None:
    with pytest.raises(ValidationError):
        _facts(age=age)


def test_a_circumstance_off_the_list_is_refused() -> None:
    with pytest.raises(ValidationError):
        _facts(circumstances=["heparin"])
