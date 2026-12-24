"""What is stated of the pregnancy a NIPT is of, and whether that lies within the population the
test is validated for (``services/pregnancy_population``): what the NIPT pages and reports show and
the signed record holds as its ``pregnancy`` section.

The facts are those of one analysis, not of the pregnancy: the two NIPTs of a pregnancy can be of
separate blood samples. They hold no date, and of the mother's health only this closed list."""

from __future__ import annotations

from typing import Annotated, List, Literal, Optional, get_args

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from ..services.family_analysis_types import ANALYSIS_KEY_MAX_LENGTH

# Weeks and days ("12+3"). The pattern refuses a typing error; it is no clinical limit.
GestationalAge = Annotated[str, Field(pattern=r"^[1-4]?[0-9]\+[0-6]$")]
# What of a pregnancy or its mother can make cell-free DNA misleading: what TF-01 names, and egg
# donation. The values the ``family_analysis_pregnancies`` CHECK constraint admits.
PregnancyCircumstance = Literal[
    "vanishing_twin", "maternal_transplant", "recent_transfusion", "maternal_malignancy", "egg_donation"
]
CIRCUMSTANCES: tuple[str, ...] = get_args(PregnancyCircumstance)


def _in_list_order(circumstances: List[PregnancyCircumstance]) -> List[PregnancyCircumstance]:
    return sorted(set(circumstances), key=CIRCUMSTANCES.index)


# Empty: none is known.
PregnancyCircumstances = Annotated[List[PregnancyCircumstance], AfterValidator(_in_list_order)]
# Whether the pregnancy lies within the validated population: ``unknown`` when a fact is not
# stated, or when the population does not say of one whether it is included.
PopulationStanding = Literal["within", "outside", "unknown"]


class PregnancyFacts(BaseModel):
    """The facts stated for one NIPT; null: not stated."""

    model_config = ConfigDict(extra="forbid")

    # At the sampling of the blood.
    gestational_age: Optional[GestationalAge]
    circumstances: Optional[PregnancyCircumstances]


class StatedPregnancyFacts(PregnancyFacts):
    """The facts as a package states them: one it leaves out is not stated."""

    gestational_age: Optional[GestationalAge] = None
    circumstances: Optional[PregnancyCircumstances] = None


class PregnancyFactsUpdate(BaseModel):
    """Correct the facts of one of the family's NIPTs, both at once. ``replaces`` holds the facts
    the change was made from: a save made from others is refused."""

    model_config = ConfigDict(extra="forbid")

    analysis: str = Field(max_length=ANALYSIS_KEY_MAX_LENGTH)
    facts: PregnancyFacts
    replaces: PregnancyFacts


class PregnancyOut(BaseModel):
    """One NIPT's pregnancy: its facts, the fetuses its package lists, and what they mean for the
    test, as one line (``statement``)."""

    model_config = ConfigDict(extra="forbid")

    analysis: str
    fetuses: List[str]
    facts: PregnancyFacts
    population: PopulationStanding
    statement: str
