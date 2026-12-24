"""Whether the pregnancy of a NIPT lies within the population the test is validated for.

The population is the technical file's: for the monogenic NIPT TF-01 §3.1, for the conventional
NIPT TF-01 §3.7 and TF-10 §3.7. It is only shown (the owner's decision of 2026-12-23): on the NIPT
pages, on both reports and in the signed record. It changes no result, holds back no sign-out and
asks no reason.

A pregnancy reads as within the population only when every fact is stated and none is outside it. A
fact that is not stated is named as such, and so is a circumstance the technical file does not
mention for the test: neither is taken for within.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from ..schemas.pregnancy import PopulationStanding, PregnancyCircumstance, PregnancyFacts
from .nipt import CONVENTIONAL_NIPT_ANALYSIS_TYPE, MONOGENIC_NIPT_ANALYSIS_TYPE


@dataclass(frozen=True, slots=True)
class ValidatedPopulation:
    """What the technical file says of one test's pregnancies. Both tests are validated from more
    than ``AFTER_WEEKS`` weeks."""

    most_fetuses: int
    # How a sentence names the numbers of fetuses that are included.
    fetuses: str
    # The circumstances named as outside the population. Of another one the file says nothing.
    excluded: frozenset[PregnancyCircumstance]


# "More than 12 weeks": 12 weeks + 0 days is not.
AFTER_WEEKS = 12
VALIDATED_POPULATIONS: dict[str, ValidatedPopulation] = {
    MONOGENIC_NIPT_ANALYSIS_TYPE: ValidatedPopulation(1, "a singleton pregnancy", frozenset()),
    CONVENTIONAL_NIPT_ANALYSIS_TYPE: ValidatedPopulation(
        2,
        "a singleton or a twin pregnancy",
        frozenset({"vanishing_twin", "maternal_transplant", "recent_transfusion", "maternal_malignancy"}),
    ),
}

CIRCUMSTANCE_WORDS: dict[PregnancyCircumstance, str] = {
    "vanishing_twin": "vanishing twin",
    "maternal_transplant": "organ or bone-marrow transplant of the mother",
    "recent_transfusion": "recent blood transfusion of the mother",
    "maternal_malignancy": "malignancy of the mother",
    "egg_donation": "egg donation",
}
POPULATION_WORDS: dict[PopulationStanding, str] = {
    "within": "Within the validated population",
    "outside": "Outside the validated population",
    "unknown": "Not known to be within the validated population",
}


def _gestational_age(age: str | None) -> tuple[str, PopulationStanding]:
    if age is None:
        return "gestational age at sampling not stated", "unknown"
    weeks, days = (int(part) for part in age.split("+"))
    words = f"{weeks} weeks + {days} {'day' if days == 1 else 'days'} at sampling"
    if (weeks, days) > (AFTER_WEEKS, 0):
        return words, "within"
    return f"{words} (validated: more than {AFTER_WEEKS} weeks)", "outside"


def _fetuses(fetuses: int, population: ValidatedPopulation) -> tuple[str, PopulationStanding]:
    if not fetuses:
        return "number of fetuses not stated", "unknown"
    words = f"{fetuses} {'fetus' if fetuses == 1 else 'fetuses'}"
    if fetuses <= population.most_fetuses:
        return words, "within"
    return f"{words} (validated: {population.fetuses})", "outside"


def _circumstances(
    circumstances: list[PregnancyCircumstance] | None, population: ValidatedPopulation
) -> Iterator[tuple[str, PopulationStanding]]:
    if circumstances is None:
        yield "special circumstances not stated", "unknown"
    elif not circumstances:
        yield "no special circumstances known", "within"
    for circumstance in circumstances or []:
        words = CIRCUMSTANCE_WORDS[circumstance]
        if circumstance in population.excluded:
            yield f"{words} (outside the validated population)", "outside"
        else:
            yield f"{words} (the validated population does not say whether it is included)", "unknown"


def population_statement(
    analysis_type: str, *, facts: PregnancyFacts, fetuses: int
) -> tuple[PopulationStanding, str]:
    """Whether a pregnancy with these ``facts``, whose package lists ``fetuses`` fetuses (0: none,
    so their number is not stated), lies within the validated population of the NIPT of
    ``analysis_type``, and the line that says it with every fact."""
    population = VALIDATED_POPULATIONS[analysis_type]
    read = [
        _gestational_age(facts.gestational_age),
        _fetuses(fetuses, population),
        *_circumstances(facts.circumstances, population),
    ]
    found = {standing for _words, standing in read}
    standing: PopulationStanding = (
        "outside" if "outside" in found else "unknown" if "unknown" in found else "within"
    )
    return standing, f"{POPULATION_WORDS[standing]}: {'; '.join(words for words, _standing in read)}."
