"""Sign a family out as the sign-out dialogs do.

An acknowledgement covers the concerns its dialog showed: it carries the fingerprint of the
concerns its gate's refusal listed, and a sign-out whose concerns are no longer those is
refused with them as they are now (``report_signout_service.concerns_fingerprint``). So no
test acknowledges a gate blind. It signs out with no acknowledgement first and, each time a
gate refuses that it acknowledges, again with that acknowledgement and the fingerprint the
refusal carried, as the analyst does in the dialogs (``reportSignOut.tsx``). It answers the
outcome every analysis is asked too: the test's own, else ``INCONCLUSIVE``, which any report takes.

``sign_out_report_through_the_dialogs`` calls the service, as the unit and integration tests
do, and ``sign_out_report_with_an_outcome`` answers the outcome alone;
``backend/tests/e2e/_harness.py::sign_out`` posts to the API with the same steps.
``FirstSignoutSession`` is the fake session the unit tests sign a family out through.
"""

from __future__ import annotations

from typing import Any, Awaitable, Callable, Mapping

import pytest
from fastapi import HTTPException

from backend.app.schemas.traceability import ReportAmendment, ReportOutcome
from backend.app.services import report_signout_service as rss
from backend.app.services.finding_review_pg import FindingReviews
from backend.tests._signed_record_fixture import built

# Each gate an analyst acknowledges in a dialog: the request's acknowledgement, its reason
# and the fingerprint of the concerns the dialog showed.
GATE_FIELDS: dict[str, tuple[str, str, str]] = {
    "evidence_drift": ("acknowledge_drift", "drift_acknowledgement_reason", "drift_concerns_fingerprint"),
    "sample_qc": ("acknowledge_qc", "qc_acknowledgement_reason", "qc_concerns_fingerprint"),
    "import_incomplete": (
        "acknowledge_import_incomplete",
        "import_incomplete_acknowledgement_reason",
        "import_incomplete_concerns_fingerprint",
    ),
    "package_source_change": (
        "acknowledge_package_source_change",
        "package_source_change_acknowledgement_reason",
        "package_source_change_concerns_fingerprint",
    ),
    "unreviewed_findings": (
        "acknowledge_unreviewed_findings",
        "unreviewed_findings_acknowledgement_reason",
        "unreviewed_findings_concerns_fingerprint",
    ),
}
# The PGT indications the signer confirms in their dialog (signout_indications.py): the request
# carries the fingerprint of the indications the dialog listed, and no reason. A test confirms
# them with ``confirm_indications=True``, which is no request field.
CONFIRMATION_GATE = "pgt_indications_confirmation"
CONFIRMATION_FINGERPRINT = "indications_confirmation_fingerprint"
CONFIRM = "confirm_indications"
# What the signer concludes (signout_outcome.py): a code, with a reason where the option asks one, and
# the fingerprint of the options the refusal listed. A test gives the first two in ``outcome``, or None
# there to see the refusal.
OUTCOME_GATE = "outcome"
OUTCOME = "outcome"
INCONCLUSIVE = {"code": "inconclusive", "reason": "Signed by the test."}
# Why an analysis with a signed version is signed again (signout_amendment.py): the category and the
# reason the signer gives in their dialog, for the version it named. A test gives the two in
# ``amendment``; the version is the refusal's.
AMENDMENT_GATE = "amendment"
AMENDMENT = "amendment"
SIGNED_AGAIN = {"category": "correction", "reason": "Signed again by the test."}


def amending(version: int, **overrides: Any) -> ReportAmendment:
    """What the signer gives to amend ``version``, for a test that calls the service itself."""
    return ReportAmendment.model_validate({"version": version, **SIGNED_AGAIN, **overrides})


_ACKNOWLEDGEMENT_FIELDS = frozenset(
    {
        *(field for fields in GATE_FIELDS.values() for field in fields),
        CONFIRM,
        CONFIRMATION_FINGERPRINT,
        OUTCOME,
        AMENDMENT,
    }
)


def without_acknowledgements(body: Mapping[str, Any]) -> dict[str, Any]:
    """``body`` with no gate acknowledged: what the dialogs send first."""
    return {key: value for key, value in body.items() if key not in _ACKNOWLEDGEMENT_FIELDS}


def acknowledging(
    sent: Mapping[str, Any],
    status: int,
    detail: Any,
    acknowledgements: Mapping[str, Any],
) -> dict[str, Any] | None:
    """What the dialogs send after a refusal: ``sent`` with the refused gate acknowledged as
    ``acknowledgements`` acknowledges it, with the fingerprint the refusal carried; for the
    PGT indications ``acknowledgements`` confirms, with the fingerprint of those listed; for the
    outcome, with the one ``acknowledgements`` gives, else ``INCONCLUSIVE``; or, for the signed
    version ``acknowledgements`` amends, with its number.

    None when the refusal is no gate ``acknowledgements`` acknowledges, and when that gate
    was acknowledged already: its concerns changed since, and the test sees that refusal.
    """
    if status != 409 or not isinstance(detail, Mapping):
        return None
    if detail.get("gate") == CONFIRMATION_GATE:
        if not acknowledgements.get(CONFIRM) or CONFIRMATION_FINGERPRINT in sent:
            return None
        return {**sent, CONFIRMATION_FINGERPRINT: detail.get("concerns_fingerprint")}
    if detail.get("gate") == OUTCOME_GATE:
        chosen = acknowledgements.get(OUTCOME, INCONCLUSIVE)
        if chosen is None or OUTCOME in sent:
            return None
        return {**sent, OUTCOME: {**chosen, "concerns_fingerprint": detail["concerns_fingerprint"]}}
    if detail.get("gate") == AMENDMENT_GATE:
        if AMENDMENT not in acknowledgements or AMENDMENT in sent:
            return None
        return {**sent, AMENDMENT: {"version": detail["amends"]["version"], **acknowledgements[AMENDMENT]}}
    fields = GATE_FIELDS.get(str(detail.get("gate")))
    if fields is None:
        return None
    acknowledge, reason, fingerprint = fields
    if not acknowledgements.get(acknowledge) or fingerprint in sent:
        return None
    return {
        **sent,
        acknowledge: True,
        reason: acknowledgements.get(reason),
        fingerprint: detail.get("concerns_fingerprint"),
    }


# The parts of a request the service takes as their models.
_MODELS = {OUTCOME: ReportOutcome, AMENDMENT: ReportAmendment}


async def sign_out_report_through_the_dialogs(
    sign_out_report: Callable[..., Awaitable[dict[str, Any]]],
    session: Any,
    **kwargs: Any,
) -> dict[str, Any]:
    """``sign_out_report(session, **kwargs)`` as the dialogs call it: each gate that
    ``kwargs`` acknowledges is acknowledged once it refuses, with the fingerprint its refusal
    carried. A refusal of any other kind is raised, as is one of a gate ``kwargs`` does not
    acknowledge."""
    sent = without_acknowledgements(kwargs)
    while True:
        asked = {
            field: _MODELS[field].model_validate(value) if field in _MODELS else value for field, value in sent.items()
        }
        try:
            return await sign_out_report(session, **asked)
        except HTTPException as exc:
            following = acknowledging(sent, exc.status_code, exc.detail, kwargs)
            if following is None:
                raise
            sent = following


async def sign_out_report_with_an_outcome(
    sign_out_report: Callable[..., Awaitable[dict[str, Any]]],
    session: Any,
    **kwargs: Any,
) -> dict[str, Any]:
    """``sign_out_report(session, **kwargs)`` for a test of anything but the outcome: once that is
    all the sign-out asks for, it is answered ``INCONCLUSIVE``. Every other refusal is raised."""
    try:
        return await sign_out_report(session, **kwargs)
    except HTTPException as exc:
        answered = acknowledging({}, exc.status_code, exc.detail, {})
        if answered is None:
            raise
    return await sign_out_report(session, **kwargs, outcome=ReportOutcome.model_validate(answered[OUTCOME]))


def stub_no_finding_reviews(monkeypatch: pytest.MonkeyPatch) -> None:
    """A sign-out of a family that holds no repeat or Paraphase call, no review of one and no
    finding whose review is not finished: its record holds none, and nothing gates.

    A test that stubs the family's context gets the record's repeat and Paraphase sections as
    unavailable, which the gate of unfinished reviews lists as calls that could not be read; a
    test of another gate stubs that away here."""
    none = built(FindingReviews, {
        "repeat_expansion_reviews": [],
        "paraphase_reviews": [],
        "finding_review_drift": {"checked": 0, "drifted_count": 0, "drifted": []},
    })
    monkeypatch.setattr(rss, "finding_reviews_for_record", lambda review_rows, sections: none)
    monkeypatch.setattr(rss, "unfinished_reviews", lambda reviews, sections: [])


class NoEarlierSignout:
    """What a fake session answers every statement with for a family's first sign-out: no
    earlier sign-out (the next version is 1), no chain head (its row links to genesis) and no
    review."""

    def mappings(self) -> "NoEarlierSignout":
        return self

    def all(self) -> list[Any]:
        return []

    def first(self) -> None:
        return None

    def scalar_one(self) -> int:
        return 0

    def scalar_one_or_none(self) -> None:
        return None


class FirstSignoutSession:
    """A session for a family's first sign-out: it records every statement it is given, with
    its parameters, answers each with :class:`NoEarlierSignout`, and commits nothing."""

    def __init__(self) -> None:
        self.executed: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    async def execute(self, *args: Any, **kwargs: Any) -> NoEarlierSignout:
        self.executed.append((args, kwargs))
        return NoEarlierSignout()

    async def commit(self) -> None:
        return None
