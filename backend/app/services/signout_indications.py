"""The indications of a PGT sign-out (REQ-PGT-014): what the embryo calls were made for.

A sign-out whose record holds the PGT embryo calls (``pgt_analysis``) freezes them at each of the
family's indications. Two rules guard what they were made for (the owner's decisions of
2026-12-17):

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

A record without the PGT embryo calls passes both.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from ..schemas.pgt import PgtAnalysisOut, PgtIndicationOut
from ..schemas.signed_record import Unavailable
from .pgt_analysis import indication_lacks
from .signout_gates import concerns_fingerprint, gate_refusal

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
