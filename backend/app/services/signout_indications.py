"""The indications of a PGT sign-out (REQ-PGT-014): what the embryo calls were made for.

A sign-out whose record holds the PGT embryo calls (``pgt_analysis``) freezes them at each of the
family's indications. One rule guards what they were read from, two what they were made for (the
owner's decisions of 2026-12-17 and 2026-12-24):

- **A relative of unknown degree is read first.** After an import or an edit of the family the
  lineage precompute works out which parental haplotype such a relative has, and until then an
  embryo may read as unaffected that reads as uninformative afterwards. The sign-out is refused
  meanwhile, with no acknowledgement, and the refusal has the relatives read again
  (:class:`RelativesUnread`): the precompute is best effort, and may have been skipped or have failed.
- **Incomplete indications are refused**, and no acknowledgement lets them through: a family
  without an indication, an indication without a region of interest or without a model the
  haplotypes trace (``pgt_analysis.indication_lacks``), or a PGT analysis that could not be built.
  The analysis is then not the one of the request.
- **The signer confirms the indications** as exactly those of the request, each with its region,
  model, stated donor and members' statuses as the calls read them: CoGA cannot know whether one is
  missing.
  The confirmation carries the fingerprint of the indications its dialog listed
  (``concerns_fingerprint``); a sign-out whose indications are no longer those is refused with
  them as they are now.

A record without the PGT embryo calls passes all three.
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
    "the indications of the request, with their regions, models, stated donors and members' "
    "statuses: CoGA cannot know whether one is missing."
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


def _confirmed_item(indication: PgtIndicationOut) -> dict[str, Any]:
    """An indication as the confirmation lists it: what its calls were made for, and nothing the
    analysis found (``risk_state``), which is no part of the request the signer confirms."""
    return indication.model_dump(
        mode="json",
        include={"position", "label", "region_of_interest", "inheritance_model", "clear_donor", "members"},
        exclude={"members": {"__all__": {"risk_state"}}},
    )


def complete_pgt_indications(pgt_analysis: PgtAnalysisOut | Unavailable | None) -> list[PgtIndicationOut]:
    """The indications the PGT embryo calls were made for; none for a record without those calls.
    Refuses (409) incomplete ones, which no acknowledgement lets through."""
    if pgt_analysis is None:
        return []
    if isinstance(pgt_analysis, Unavailable):
        raise HTTPException(
            status_code=409, detail={"gate": INDICATIONS_INCOMPLETE_GATE, "message": _ANALYSIS_UNAVAILABLE}
        )
    if not pgt_analysis.indications:
        raise HTTPException(status_code=409, detail={"gate": INDICATIONS_INCOMPLETE_GATE, "message": _NO_INDICATION})
    lacking = [
        (indication, lacks)
        for indication in pgt_analysis.indications
        if (lacks := indication_lacks(indication.region_of_interest, indication.inheritance_model))
    ]
    if lacking:
        raise HTTPException(
            status_code=409,
            detail={"gate": INDICATIONS_INCOMPLETE_GATE, "message": _incomplete_message(lacking)},
        )
    return pgt_analysis.indications


def confirm_pgt_indications(
    pgt_analysis: PgtAnalysisOut | Unavailable | None, confirmation: str | None
) -> str | None:
    """The fingerprint of the indications the signer confirmed, or None for a record without the
    PGT embryo calls. Refuses (409) incomplete indications, and indications the signer has not
    confirmed as they are now (``confirmation``, the fingerprint of the refusal that listed them)."""
    indications = complete_pgt_indications(pgt_analysis)
    if not indications:
        return None
    concerns = {"indications": [_confirmed_item(indication) for indication in indications]}
    detail = {"message": _CONFIRM, **concerns}
    if confirmation is None:
        raise gate_refusal(INDICATIONS_CONFIRMATION_GATE, detail, concerns)
    expected = concerns_fingerprint(INDICATIONS_CONFIRMATION_GATE, concerns)
    if confirmation != expected:
        raise gate_refusal(INDICATIONS_CONFIRMATION_GATE, detail, concerns, changed=True)
    return expected
