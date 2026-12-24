"""The analytical outcome of a sign-out (``signout_outcome``, REQ-TRACE-031): which applications are
asked, in which words, what does not fit an outcome, when a reason is asked, and that the choice covers
the report its dialog showed. What the record names as not reported is in
test_signed_record_unreported.py.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from backend.app.schemas.signed_record import ReportSnapshotBody, SnapshotOutcome
from backend.app.schemas.traceability import ReportOutcome, ReportSignoutRequest
from backend.app.services.finding_review_pg import PARAPHASE_CLASSIFICATION_LABELS, REPEAT_CLASSIFICATION_LABELS
from backend.app.services.signout_audit_event import sign_out_event
from backend.app.services.signout_gates import (
    DRIFT_GATE,
    IMPORT_GATE,
    PACKAGE_SOURCE_GATE,
    QC_GATE,
    UNREVIEWED_GATE,
    GateOutcome,
)
from backend.app.services.signout_gate_messages import build_signout_gate_context
from backend.app.services.signout_outcome import confirm_outcome
from backend.tests._signed_record_fixture import (
    built,
    cnipt_section,
    complete_body,
    complete_snapshot,
    couple_section,
    nipt_section,
    quiet_body,
    reported_structural_variant,
    reported_variant,
    sample_qc,
)

_UNREPORTED = {
    "kind": "small_variant",
    "variant_id": "1-5-A-G",
    "name": "GENE1 c.10A>G p.(Arg4Gly)",
    "class_shown": "Pathogenic - class 5",
}
_LEFT_OFF = "Classified but not on the report: GENE1 c.10A>G p.(Arg4Gly) (Pathogenic - class 5)."
_NOTHING = "Nothing is on the report."


def _body(**overrides: Any) -> ReportSnapshotBody:
    return built(ReportSnapshotBody, quiet_body(**overrides))


def _refused(body: ReportSnapshotBody, outcome: ReportOutcome | None = None) -> tuple[int, Any]:
    with pytest.raises(HTTPException) as refusal:
        confirm_outcome(body, outcome)
    return refusal.value.status_code, refusal.value.detail


def _choice(body: ReportSnapshotBody, code: str, reason: str | None = None) -> ReportOutcome:
    """The outcome a signer picks in the dialog of ``body``."""
    _status, detail = _refused(body)
    return ReportOutcome.model_validate(
        {"code": code, "reason": reason, "concerns_fingerprint": detail["concerns_fingerprint"]}
    )


def _options(body: ReportSnapshotBody) -> dict[str, dict[str, Any]]:
    return {option["code"]: option for option in _refused(body)[1]["options"]}


def test_a_sign_out_without_an_outcome_is_asked_for_one_and_none_is_proposed() -> None:
    status, detail = _refused(_body())

    assert (status, detail["gate"], detail["concerns_changed"]) == (409, "outcome", False)
    assert detail["message"] == (
        "Choose what this analysis concludes. This is the analytical outcome; the medical conclusion is made in the EPD."
    )
    assert detail["reported"] == []
    assert detail["options"] == [
        {"code": "finding", "label": "Reportable finding", "contradicted_by": [_NOTHING], "asks_reason": True},
        {"code": "uncertain", "label": "Only uncertain findings", "contradicted_by": [_NOTHING], "asks_reason": True},
        {"code": "no_finding", "label": "No reportable finding", "contradicted_by": [], "asks_reason": False},
        {"code": "inconclusive", "label": "Inconclusive", "contradicted_by": [], "asks_reason": True},
    ]


@pytest.mark.parametrize(
    ("overrides", "no_finding"),
    [
        ({"analysis_type": "long_read_wgs"}, "No reportable finding"),
        ({"analysis_type": "expanded_carrier_screening"}, "No increased risk found for the couple"),
        ({"analysis_type": "monogenic_nipt:ZW1"}, "No reportable finding in the fetus"),
        ({"sample_qc": sample_qc(application="couple")}, "No increased risk found for the couple"),
        ({"nipt": nipt_section()}, "No reportable finding in the fetus"),
    ],
    ids=["diagnostic", "carrier screen", "monogenic NIPT", "couple, no analysis named", "monogenic NIPT, no analysis named"],
)
def test_the_outcome_is_asked_in_the_words_of_the_application(overrides: dict[str, Any], no_finding: str) -> None:
    body = _body(**overrides)
    assert _options(body)["no_finding"]["label"] == no_finding
    signed = confirm_outcome(body, _choice(body, "no_finding"))
    assert signed == SnapshotOutcome(code="no_finding", label=no_finding, contradicted_by=[], reason=None)


@pytest.mark.parametrize(
    "overrides",
    [
        {"analysis_type": "pgt"},
        {"analysis_type": "conventional_nipt:ZW1"},
        {"pgt_analysis": complete_body()["pgt_analysis"]},
        {"cnipt": cnipt_section()},
    ],
    ids=["PGT", "conventional NIPT", "PGT, no analysis named", "conventional NIPT, no analysis named"],
)
def test_a_pgt_and_a_conventional_nipt_are_not_asked(overrides: dict[str, Any]) -> None:
    body = _body(**overrides)
    assert confirm_outcome(body, None) is None
    given = ReportOutcome(code="finding", concerns_fingerprint="0" * 64)
    status, detail = _refused(body, given)
    assert status == 422 and "takes no outcome" in detail


@pytest.mark.parametrize(
    ("analysis", "finding"),
    [
        ("long_read_wgs", "Reportable finding"),
        ("expanded_carrier_screening", "Increased risk for the couple"),
        ("monogenic_nipt:ZW1", "Reportable finding in the fetus"),
    ],
)
@pytest.mark.parametrize(
    "section", [{"pgt_analysis": complete_body()["pgt_analysis"]}, {"cnipt": cnipt_section()}], ids=["PGT", "cNIPT"]
)
def test_a_named_analysis_is_asked_whatever_other_results_its_record_holds(
    analysis: str, finding: str, section: dict[str, Any]
) -> None:
    """The embryo calls or the targets of a family that holds no PGT or conventional NIPT analysis are
    frozen in the record of the analysis it does hold."""
    assert _options(_body(analysis_type=analysis, **section))["finding"]["label"] == finding


def test_a_finding_on_the_report_fits_and_no_finding_names_it() -> None:
    body = _body(
        reported_variants=[reported_variant(variant_id="1-2000-C-T", class_shown="Pathogenic - class 5")],
        reported_structural_variants=[reported_structural_variant(variant_id="sv-1", class_shown=None)],
        repeat_expansion_reviews=complete_body()["repeat_expansion_reviews"],
        paraphase_reviews=complete_body()["paraphase_reviews"],
    )
    detail = _refused(body)[1]
    options = _options(body)
    # Named as the record describes it, by its ID where it holds no description.
    assert detail["reported"][:2] == ["1-2000-C-T (Pathogenic - class 5)", "sv-1 (Not classified)"]
    assert options["finding"]["contradicted_by"] == []
    assert options["no_finding"]["contradicted_by"] == [f"On the report: {'; '.join(detail['reported'])}."]


def test_only_uncertain_findings_names_what_the_report_calls_pathogenic_but_not_for_a_couple() -> None:
    [repeat, *_] = complete_body()["repeat_expansion_reviews"]
    [region, *_] = complete_body()["paraphase_reviews"]
    reported = {
        "reported_variants": [
            reported_variant(variant_id="1-2000-C-T", class_shown="Likely pathogenic - class 4"),
            reported_variant(variant_id="1-3000-C-T", class_shown="VUS - class 3"),
        ],
        "reported_structural_variants": [
            reported_structural_variant(variant_id="sv-1", class_shown="Pathogenic - class 5"),
            reported_structural_variant(variant_id="sv-2", class_shown=None),
        ],
        "repeat_expansion_reviews": [
            {**repeat, "key": "HTT", "reported": True, "classification": "pathogenic_expansion"},
        ],
        "paraphase_reviews": [{**region, "key": "SMN1", "reported": True, "classification": "carrier"}],
    }
    uncertain = _options(_body(**reported))["uncertain"]
    [named] = uncertain["contradicted_by"]
    assert uncertain["asks_reason"] and named.startswith("On the report: 1-2000-C-T (Likely pathogenic - class 4); sv-1 (")
    assert "HTT repeat" in named and not any(name in named for name in ("1-3000-C-T", "sv-2", "SMN1"))
    # One partner's class 5 beside the other's uncertain variant is an uncertain risk.
    couple = _options(_body(analysis_type="expanded_carrier_screening", **reported))["uncertain"]
    assert couple["contradicted_by"] == [] and not couple["asks_reason"]


def test_a_reported_variant_is_named_as_the_record_describes_it() -> None:
    complete = complete_body()
    body = _body(
        variant_descriptions=complete["variant_descriptions"],
        reported_variants=complete["reported_variants"],
        reported_structural_variants=complete["reported_structural_variants"],
        repeat_expansion_reviews=[
            {**review, "reported": True} for review in complete["repeat_expansion_reviews"]
        ],
        paraphase_reviews=[{**review, "reported": True} for review in complete["paraphase_reviews"]],
    )
    small, structural = complete["variant_descriptions"]["small"][0], complete["variant_descriptions"]["structural"][0]
    reported = _refused(body)[1]["reported"]
    assert any(f"{small['gene']} {small['hgvsc']}" in name for name in reported)
    assert any(f"{structural['sv_type']} {structural['chrom']}:{structural['start']}" in name for name in reported)
    assert any(" repeat (" in name for name in reported) and any(" by Paraphase (" in name for name in reported)


def test_a_class_4_or_5_variant_that_is_not_reported_does_not_fit_an_outcome_that_says_less() -> None:
    body = _body(
        reported_variants=[reported_variant(class_shown="VUS - class 3")],
        unreported_pathogenic={"variants": [_UNREPORTED], "one_partner_only": 0},
    )
    options = _options(body)
    assert options["finding"]["contradicted_by"] == []
    assert options["uncertain"]["contradicted_by"] == [_LEFT_OFF]
    assert options["no_finding"]["contradicted_by"][1:] == [_LEFT_OFF]


@pytest.mark.parametrize(
    ("analysis", "repeat", "paraphase", "named"),
    [
        (
            "long_read_wgs",
            "pathogenic_expansion",
            "affected",
            "FXS_FMR1 repeat (Pathogenic expansion); SMN1 by Paraphase (Affected)",
        ),
        ("long_read_wgs", "premutation", "carrier", None),
        # A premutation is X-linked, and a carrier region may be both partners'.
        (
            "expanded_carrier_screening",
            "premutation",
            "carrier",
            "FXS_FMR1 repeat (Premutation); SMN1 by Paraphase (Carrier)",
        ),
        (
            "expanded_carrier_screening",
            "pathogenic_expansion",
            "affected",
            "FXS_FMR1 repeat (Pathogenic expansion); SMN1 by Paraphase (Affected)",
        ),
        ("expanded_carrier_screening", "intermediate", "normal", None),
    ],
)
def test_a_repeat_or_paraphase_finding_that_is_not_reported_counts_by_its_class(
    analysis: str, repeat: str, paraphase: str, named: str | None
) -> None:
    def off_the_report(section: str, key: str, classification: str, labels: dict[str, str]) -> dict[str, Any]:
        [review, *_] = complete_body()[section]
        label = labels[classification]
        return {**review, "key": key, "reported": False, "classification": classification, "classification_label": label}

    options = _options(
        _body(
            analysis_type=analysis,
            repeat_expansion_reviews=[
                off_the_report("repeat_expansion_reviews", "FXS_FMR1", repeat, REPEAT_CLASSIFICATION_LABELS)
            ],
            paraphase_reviews=[off_the_report("paraphase_reviews", "SMN1", paraphase, PARAPHASE_CLASSIFICATION_LABELS)],
        )
    )
    left_off = [f"Classified but not on the report: {named}."] if named else []
    assert options["no_finding"]["contradicted_by"] == left_off
    assert options["uncertain"]["contradicted_by"] == [_NOTHING, *left_off]


_AT_RISK = "At risk on the Carrier couple page: GENE1, SMN1."


@pytest.mark.parametrize(
    ("couple", "said"),
    [
        (couple_section(), [_AT_RISK]),
        # What is still to assess, or not read, is no risk found.
        (couple_section(at_risk=[], to_assess=couple_section()["at_risk"]), []),
        (
            {"unavailable": "The gene panel BeGECS v3 is not in CoGA, so the couple was not read."},
            ["The gene panel BeGECS v3 is not in CoGA, so the couple was not read."],
        ),
    ],
    ids=["genes at risk", "none at risk", "not read"],
)
def test_no_increased_risk_does_not_fit_a_couple_its_page_lists_as_at_risk(couple: dict[str, Any], said: list[str]) -> None:
    body = _body(analysis_type="expanded_carrier_screening", carrier_couple=couple)
    options = _options(body)
    assert options["no_finding"]["contradicted_by"] == said
    assert options["uncertain"]["contradicted_by"] == [_NOTHING, *said]
    assert options["finding"]["contradicted_by"] == [_NOTHING]
    # It is signed with a reason all the same, which the record holds beside what did not fit.
    assert options["no_finding"]["asks_reason"] is bool(said)
    signed = confirm_outcome(body, _choice(body, "no_finding", "GENE1 is a pseudogene call." if said else None))
    assert signed is not None and signed.contradicted_by == said


def test_unreported_variants_that_could_not_be_read_ask_for_a_reason_too() -> None:
    sentence = "The class 4 and 5 variants that are not on the report could not be read."
    options = _options(_body(unreported_pathogenic={"unavailable": sentence}))
    assert options["no_finding"] == {
        "code": "no_finding",
        "label": "No reportable finding",
        "contradicted_by": [sentence],
        "asks_reason": True,
    }


def test_an_outcome_that_does_not_fit_is_signed_with_its_reason_and_never_without() -> None:
    body = _body(unreported_pathogenic={"variants": [_UNREPORTED], "one_partner_only": 0})
    status, detail = _refused(body, _choice(body, "no_finding"))
    assert (status, detail) == (422, "This outcome requires a reason.")

    signed = confirm_outcome(body, _choice(body, "no_finding", "  Carrier of a recessive condition. "))
    assert signed == SnapshotOutcome(
        code="no_finding",
        label="No reportable finding",
        contradicted_by=[_LEFT_OFF],
        reason="Carrier of a recessive condition.",
    )


def test_an_inconclusive_outcome_always_needs_a_reason_and_one_that_fits_takes_none() -> None:
    body = _body()
    assert _refused(body, _choice(body, "inconclusive"))[0] == 422
    signed = confirm_outcome(body, _choice(body, "inconclusive", "The proband's coverage is too low."))
    assert signed is not None and signed.reason == "The proband's coverage is too low."
    assert _refused(body, _choice(body, "no_finding", "All is well."))[0] == 422


def test_an_outcome_chosen_of_a_report_that_changed_since_is_asked_again() -> None:
    chosen = _choice(_body(), "no_finding")
    changed = _body(unreported_pathogenic={"variants": [_UNREPORTED], "one_partner_only": 0})
    status, detail = _refused(changed, chosen)
    assert (status, detail["gate"], detail["concerns_changed"]) == (409, "outcome", True)
    assert _LEFT_OFF in detail["options"][2]["contradicted_by"]


@pytest.mark.parametrize(
    "asked", [{"code": "negative"}, {"reason": "   "}, {"reason": "x" * 2001}, {"concerns_fingerprint": "abc"}]
)
def test_the_request_takes_a_known_outcome_a_reason_that_says_something_and_a_fingerprint(asked: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ReportSignoutRequest.model_validate(
            {"outcome": {"code": "inconclusive", "reason": "Low coverage.", "concerns_fingerprint": "0" * 64, **asked}}
        )


@pytest.mark.parametrize("outcome", [complete_snapshot()["outcome"], None], ids=["asked", "not asked"])
def test_the_audit_event_records_the_outcome(outcome: dict[str, Any] | None) -> None:
    body = built(ReportSnapshotBody, complete_body())
    none = GateOutcome(gated=False, acknowledged=False, reason=None, fingerprint=None)
    summary, after = sign_out_event(
        body,
        {**complete_snapshot(), "outcome": outcome},
        content_hash="5f" * 32,
        report_code="7KQM2X-2-4PHT",
        gates=build_signout_gate_context(body),
        outcomes={gate: none for gate in (DRIFT_GATE, QC_GATE, IMPORT_GATE, PACKAGE_SOURCE_GATE, UNREVIEWED_GATE)},
        indications_confirmation=None,
        gaps=[],
    )
    assert after["outcome"] == outcome
    assert (" — outcome Reportable finding in the fetus, " in summary) == (outcome is not None)
