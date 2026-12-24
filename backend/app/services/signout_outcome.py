"""The analytical outcome of a sign-out (REQ-TRACE-031): what the signer concludes of the analysis.

The signer chooses one of four outcomes, in the words of the application: a finding, only uncertain
findings, no reportable finding, or inconclusive. It is frozen in the record and on the clinical audit
trail. A PGT and a conventional NIPT are not asked: their record holds a result per embryo and per target.

CoGA never proposes an outcome. The refusal (409) that asks for it says, for each option, what on the
report or left off it does not fit it:

* a finding, or only uncertain findings, while nothing is on the report;
* no reportable finding while something is on the report;
* only uncertain findings while something (likely) pathogenic is on the report, not in a carrier screen:
  there it may be one partner's variant beside an uncertain one of the other;
* no reportable finding, or only uncertain findings, while the report leaves off a class 4 or 5
  variant (``signed_record_unreported``), a repeat locus reviewed as a pathogenic expansion or a
  Paraphase region reviewed as affected, or while CoGA could not read which variants it leaves off;
  in a carrier screen also a locus reviewed as a premutation (*FMR1*, X-linked) or a region reviewed as
  a carrier's: its review does not say whether one partner carries it or both;
* in a carrier screen, no increased risk, or only an uncertain one, while the *Carrier couple* page lists
  a gene as at risk, or while the couple could not be read (the record's section ``carrier_couple``).

An outcome that does not fit is never refused: it asks for a reason, which the record holds with what
did not fit. An inconclusive outcome always asks for one. The choice carries the fingerprint of what
the refusal listed; a report that changed since is shown again as it is now.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from fastapi import HTTPException

from ..schemas.signed_record import OutcomeCode, ReportSnapshotBody, SnapshotOutcome, Unavailable
from ..schemas.signed_record_findings import SnapshotParaphaseReview, SnapshotRepeatReview
from ..schemas.traceability import ReportOutcome
from .acmg_points import PATHOGENIC_CLASS_LABELS
from .family_analysis_types import analysis_type_of
from .signed_record_unreported import is_carrier_screen
from .signed_record_variants import small_variant_name, structural_variant_name
from .signout_gates import concerns_fingerprint, gate_refusal

OUTCOME_GATE = "outcome"

_LABELS: Mapping[OutcomeCode, str] = {
    "finding": "Reportable finding",
    "uncertain": "Only uncertain findings",
    "no_finding": "No reportable finding",
    "inconclusive": "Inconclusive",
}
_COUPLE_LABELS: Mapping[OutcomeCode, str] = {
    "finding": "Increased risk for the couple",
    "uncertain": "Uncertain risk for the couple",
    "no_finding": "No increased risk found for the couple",
    "inconclusive": "Inconclusive",
}
_FETUS_LABELS: Mapping[OutcomeCode, str] = {
    "finding": "Reportable finding in the fetus",
    "uncertain": "Only uncertain findings in the fetus",
    "no_finding": "No reportable finding in the fetus",
    "inconclusive": "Inconclusive",
}

# The class of a repeat or Paraphase review that says what a class 5 says of a variant, and those that
# put a couple's children at risk too.
_PATHOGENIC_FINDINGS = frozenset({"pathogenic_expansion", "affected"})
_COUPLE_FINDINGS = _PATHOGENIC_FINDINGS | {"premutation", "carrier"}

_MESSAGE = (
    "Choose what this analysis concludes. This is the analytical outcome; the medical conclusion is "
    "made in the EPD."
)
_NOT_ASKED = "The sign-out of a PGT or a conventional NIPT takes no outcome: its record holds a result per embryo or target."
_REASON_REQUIRED = "This outcome requires a reason."
_NO_REASON = "This outcome fits the report and takes no reason."


def _outcome_labels(body: ReportSnapshotBody) -> Mapping[OutcomeCode, str] | None:
    """The four outcomes in the words of the analysis signed out, or, for a family that holds none, of
    the application whose results its record holds; None when the signer is not asked. The record of a
    named analysis is that analysis's, also when it holds the results of an application no analysis of
    the family is of (``signout_scope.holds_application``)."""
    analysis = analysis_type_of(body.analysis_type)
    if analysis == "monogenic_nipt" or (not analysis and body.nipt is not None):
        return _FETUS_LABELS
    if analysis in {"pgt", "conventional_nipt"} or (
        not analysis and (body.pgt_analysis is not None or body.cnipt is not None)
    ):
        return None
    return _COUPLE_LABELS if is_carrier_screen(body.analysis_type, body.sample_qc.application) else _LABELS


def _named(name: str, class_shown: str | None) -> str:
    return f"{name} ({class_shown or 'Not classified'})"


def _finding_reviews(body: ReportSnapshotBody) -> list[tuple[SnapshotRepeatReview | SnapshotParaphaseReview, str]]:
    """The repeat and Paraphase reviews of the record, each named with its class."""
    return [
        *((review, _named(f"{review.key} repeat", review.classification_label)) for review in body.repeat_expansion_reviews),
        *((review, _named(f"{review.key} by Paraphase", review.classification_label)) for review in body.paraphase_reviews),
    ]


def _reported(body: ReportSnapshotBody) -> list[tuple[str, bool]]:
    """What is on the report, each named with its class, and whether that class is (likely) pathogenic:
    the small variants, the SVs, the repeat loci and the Paraphase regions."""
    small: dict[str, str] = {}
    structural: dict[str, str] = {}
    if not isinstance(body.variant_descriptions, Unavailable):
        small = {
            entry.variant_id: small_variant_name(entry.variant_id, entry.gene, entry.hgvsc, entry.hgvsp)
            for entry in body.variant_descriptions.small
        }
        structural = {
            entry.variant_id: structural_variant_name(
                entry.sv_type, entry.chrom, entry.start, entry.end, entry.annotated_genes
            )
            for entry in body.variant_descriptions.structural
        }
    variants = [
        *((small.get(item.variant_id, item.variant_id), item.class_shown) for item in body.reported_variants),
        *(
            (structural.get(item.variant_id, item.variant_id), item.class_shown)
            for item in body.reported_structural_variants
        ),
    ]
    return [
        *((_named(name, class_shown), class_shown in PATHOGENIC_CLASS_LABELS) for name, class_shown in variants),
        *(
            (name, review.classification in _PATHOGENIC_FINDINGS)
            for review, name in _finding_reviews(body)
            if review.reported
        ),
    ]


def _left_off(body: ReportSnapshotBody, *, couple: bool) -> list[str]:
    """The class 4 and 5 variants and the repeat and Paraphase findings that count as they do
    (``_COUPLE_FINDINGS`` for a ``couple``, else ``_PATHOGENIC_FINDINGS``) that are not on the
    report, in sentences; none, no sentence."""
    counted = _COUPLE_FINDINGS if couple else _PATHOGENIC_FINDINGS
    unread: list[str] = []
    named: list[str] = []
    if isinstance(body.unreported_pathogenic, Unavailable):
        unread = [body.unreported_pathogenic.unavailable]
    else:
        named = [_named(item.name, item.class_shown) for item in body.unreported_pathogenic.variants]
    named += [
        name
        for review, name in _finding_reviews(body)
        if not review.reported and review.classification in counted
    ]
    return [*unread, *([f"Classified but not on the report: {'; '.join(named)}."] if named else [])]


def _couple_at_risk(body: ReportSnapshotBody) -> list[str]:
    """What the record's carrier couple says against an outcome that calls the couple at no or an
    uncertain risk, in sentences; none for another application."""
    couple = body.carrier_couple
    if isinstance(couple, Unavailable):
        return [couple.unavailable]
    if couple is None or not couple.at_risk:
        return []
    return [f"At risk on the Carrier couple page: {', '.join(gene.gene for gene in couple.at_risk)}."]


def _contradictions(body: ReportSnapshotBody, reported: Sequence[tuple[str, bool]]) -> dict[OutcomeCode, list[str]]:
    """What does not fit each outcome, in sentences (this module's docstring)."""
    couple = is_carrier_screen(body.analysis_type, body.sample_qc.application)
    nothing = [] if reported else ["Nothing is on the report."]
    says_more = [*_left_off(body, couple=couple), *_couple_at_risk(body)]

    def on_the_report(names: list[str]) -> list[str]:
        return [f"On the report: {'; '.join(names)}."] if names else []

    return {
        "finding": nothing,
        "uncertain": [
            *nothing,
            *on_the_report([name for name, pathogenic in reported if pathogenic and not couple]),
            *says_more,
        ],
        "no_finding": [*on_the_report([name for name, _ in reported]), *says_more],
        "inconclusive": [],
    }


def confirm_outcome(body: ReportSnapshotBody, outcome: ReportOutcome | None) -> SnapshotOutcome | None:
    """The outcome the signer chose of the report ``body``, as its record freezes it; None for an
    application whose signer is not asked."""
    labels = _outcome_labels(body)
    if labels is None:
        if outcome is not None:
            raise HTTPException(status_code=422, detail=_NOT_ASKED)
        return None
    reported = _reported(body)
    contradictions = _contradictions(body, reported)
    asks_reason = {code: code == "inconclusive" or bool(contradictions[code]) for code in labels}
    concerns = {
        "reported": [name for name, _ in reported],
        "options": [
            {
                "code": code,
                "label": label,
                "contradicted_by": contradictions[code],
                "asks_reason": asks_reason[code],
            }
            for code, label in labels.items()
        ],
    }
    detail = {"message": _MESSAGE, **concerns}
    if outcome is None or outcome.concerns_fingerprint != concerns_fingerprint(OUTCOME_GATE, concerns):
        raise gate_refusal(OUTCOME_GATE, detail, concerns, changed=outcome is not None)
    if asks_reason[outcome.code] != (outcome.reason is not None):
        raise HTTPException(status_code=422, detail=_REASON_REQUIRED if asks_reason[outcome.code] else _NO_REASON)
    return SnapshotOutcome(
        code=outcome.code,
        label=labels[outcome.code],
        contradicted_by=contradictions[outcome.code],
        reason=outcome.reason,
    )
