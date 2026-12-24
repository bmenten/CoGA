"""The indications of a PGT sign-out (REQ-PGT-014): what the embryo calls were made for, and what was concluded.

A sign-out whose record holds the PGT embryo calls (``pgt_analysis``) freezes them at each of the
family's indications. One rule guards what they were read from, the others what they were made
for (the owner's decisions of 2026-12-17, 2026-12-23 and 2026-12-24):

- **A relative of unknown degree is read first.** After an import or an edit of the family the
  lineage precompute works out which parental haplotype such a relative has, and until then an
  embryo may read as unaffected that reads as uninformative afterwards. The sign-out is refused
  meanwhile, with no acknowledgement, and the refusal has the relatives read again
  (:class:`RelativesUnread`): the precompute is best effort, and may have been skipped or have failed.
- **Incomplete indications are refused**, and no acknowledgement lets them through: a family
  without an indication, an indication without a region of interest or without a model the
  haplotypes trace (``pgt_analysis.indication_lacks``), or a PGT analysis that could not be built.
  The analysis is then not the one of the request.
- **The carrier tests the calls rest on are recorded** (``PgtIndicationOut.carrier_tests_of``; the
  owner's decision of 2026-12-23): of each of those people the report's number and, where the
  indication names its causal variants, which one was tested for. The calls show without them; the
  sign-out is refused until they are filled in, naming the people. Nothing is asked of a family whose
  calls rest on affected relatives alone.
- **The signer confirms the indications** as exactly those of the request, each with its region,
  model, stated donor, causal variants and members' statuses and tests as the calls read them: CoGA
  cannot know whether one is missing. A causal variant that is not recorded, or lies outside the region,
  is said, never refused.
- **The signer sees what the analyst concluded of each embryo** (REQ-PGT-017): the same dialog lists the
  conclusions the record will hold, as one may have been replaced since the signer's page read it. CoGA's
  own calls are not listed: a conclusion CoGA reads otherwise since, and an embryo without one, are
  findings whose review is not finished (``unfinished_reviews``).

The confirmation carries the fingerprint of the indications and the conclusions its dialog listed
(``concerns_fingerprint``); a sign-out in which one of them is no longer the same is refused with them as
they are now.

A record without the PGT embryo calls passes all of them.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from ..schemas.pgt import PgtAnalysisOut, PgtIndicationOut
from ..schemas.signed_record import Unavailable
from .access_control import CurrentUser
from .pgt_analysis import indication_lacks
from .signed_record_sections import PGT_RELATIVES_UNREAD
from .signout_gates import concerns_fingerprint, gate_refusal

RELATIVES_UNREAD_GATE = "pgt_relatives_unread"
INDICATIONS_INCOMPLETE_GATE = "pgt_indications_incomplete"
INDICATIONS_CONFIRMATION_GATE = "pgt_indications_confirmation"

_LACK_WORDS = {
    "region_of_interest": "no region of interest",
    "inheritance_model": "no inheritance model the haplotypes trace",
}
_ANALYSIS_UNAVAILABLE = (
    "Not signed out: the PGT analysis could not be built, so the embryo calls and the indications "
    "they were made for cannot be frozen. Sign out once it can be built."
)
_NO_INDICATION = (
    "Not signed out: this PGT family has no indication, so no embryo was called. Set the "
    "indication of the request on the family page first."
)
_CONFIRM = (
    "Sign-out freezes the PGT embryo calls at these indications. Confirm that they are exactly "
    "the indications of the request, with their regions, models, causal variants, stated donors "
    "and members' statuses and tests: CoGA cannot know whether one is missing."
)


class RelativesUnread(HTTPException):
    """The refusal (409) of a sign-out whose family has a relative of unknown degree that is not read
    yet. ``main`` answers it and then has the relatives read: the precompute writes under the variant
    locks the sign-out shares, which end with the refused request's transaction. It reads the family in
    the project the request named, which alone tells the assembly of a family in projects on two."""

    def __init__(self, family_id: str, user: CurrentUser, project_id: str | None) -> None:
        super().__init__(
            status_code=409,
            detail={
                "gate": RELATIVES_UNREAD_GATE,
                "message": f"{PGT_RELATIVES_UNREAD.unavailable} Try again in a moment.",
            },
        )
        self.family_id = family_id
        self.user = user
        self.project_id = project_id


def refuse_unread_relatives(
    pgt_analysis: PgtAnalysisOut | Unavailable | None,
    *,
    family_id: str,
    user: CurrentUser,
    project_id: str | None,
) -> None:
    """Refuses a sign-out (:class:`RelativesUnread`) by the section it would freeze, so that the
    record and this check are one reading."""
    if pgt_analysis == PGT_RELATIVES_UNREAD:
        raise RelativesUnread(family_id, user, project_id)


def _incomplete_message(lacking: list[tuple[PgtIndicationOut, tuple[str, ...]]]) -> str:
    named = "; ".join(
        f"indication {indication.position} ({indication.label}) has "
        + " and ".join(_LACK_WORDS[lack] for lack in lacks)
        for indication, lacks in lacking
    )
    return f"Not signed out: {named}. Complete it on the family page first."


def _tests_not_recorded(indication: PgtIndicationOut) -> list[str]:
    """The members whose carrier test the calls rest on, without its report's number or, where the
    indication names its causal variants, the one it looked for."""
    tests = {member.sample: member.carrier_test for member in indication.members}
    return [
        sample
        for sample in indication.carrier_tests_of
        if (test := tests[sample]) is None or (indication.causal_variants and not test.variants)
    ]


def _tests_message(lacking: list[tuple[PgtIndicationOut, list[str]]]) -> str:
    named = "; ".join(
        f"indication {indication.position} ({indication.label}): {', '.join(samples)}" for indication, samples in lacking
    )
    return (
        f"Not signed out: the embryo calls rest on carrier tests that are not recorded in full, at {named}. "
        "On the family page an administrator opens the indication with Edit and gives each of them the "
        "report number and, where the indication names its causal variants, which one was tested."
    )


def _confirmed_item(indication: PgtIndicationOut) -> dict[str, Any]:
    """An indication as the confirmation lists it: what its calls were made for, and nothing the
    analysis found (``risk_state``), which is no part of the request the signer confirms."""
    return indication.model_dump(
        mode="json",
        include={
            "position",
            "label",
            "region_of_interest",
            "inheritance_model",
            "clear_donor",
            "causal_variants",
            "causal_variants_outside",
            "members",
            "carrier_tests_of",
        },
        exclude={"members": {"__all__": {"risk_state"}}},
    )


def _incomplete(message: str) -> HTTPException:
    return HTTPException(status_code=409, detail={"gate": INDICATIONS_INCOMPLETE_GATE, "message": message})


def complete_pgt_analysis(pgt_analysis: PgtAnalysisOut | Unavailable | None) -> PgtAnalysisOut | None:
    """The PGT analysis the record freezes; None for a record without the PGT embryo calls.
    Refuses (409) incomplete indications, and calls that rest on a carrier test that is not recorded, which
    no acknowledgement lets through."""
    if pgt_analysis is None:
        return None
    if isinstance(pgt_analysis, Unavailable):
        raise _incomplete(_ANALYSIS_UNAVAILABLE)
    indications = pgt_analysis.indications
    if not indications:
        raise _incomplete(_NO_INDICATION)
    lacking = [
        (indication, lacks)
        for indication in indications
        if (lacks := indication_lacks(indication.region_of_interest, indication.inheritance_model))
    ]
    if lacking:
        raise _incomplete(_incomplete_message(lacking))
    untested = [(indication, samples) for indication in indications if (samples := _tests_not_recorded(indication))]
    if untested:
        raise _incomplete(_tests_message(untested))
    return pgt_analysis


def confirm_pgt_indications(
    pgt_analysis: PgtAnalysisOut | Unavailable | None, confirmation: str | None
) -> str | None:
    """The fingerprint of the indications the signer confirmed and of the conclusions listed with them, or
    None for a record without the PGT embryo calls. Refuses (409) incomplete indications, and indications
    or conclusions the signer has not seen as they are now (``confirmation``, the fingerprint of the
    refusal that listed them)."""
    analysis = complete_pgt_analysis(pgt_analysis)
    if analysis is None:
        return None
    concerns = {
        "indications": [_confirmed_item(indication) for indication in analysis.indications],
        "conclusions": [
            embryo.model_dump(mode="json", include={"sample", "conclusion"})
            for embryo in analysis.combined
            if embryo.conclusion is not None
        ],
    }
    detail = {"message": _CONFIRM, **concerns}
    if confirmation is None:
        raise gate_refusal(INDICATIONS_CONFIRMATION_GATE, detail, concerns)
    expected = concerns_fingerprint(INDICATIONS_CONFIRMATION_GATE, concerns)
    if confirmation != expected:
        raise gate_refusal(INDICATIONS_CONFIRMATION_GATE, detail, concerns, changed=True)
    return expected
