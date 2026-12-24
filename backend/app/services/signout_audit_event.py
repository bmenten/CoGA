"""The clinical-audit event of a sign-out: which analysis the signed record closes, what its signer
concluded and what it reports, the concerns each gate listed and the acknowledgement that covered
them, and what the record could not capture."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..schemas.signed_record import ReportSnapshotBody
from .family_package_records import analysis_label
from .signout_gate_messages import SignoutGateContext
from .signout_gates import (
    DRIFT_GATE,
    IMPORT_GATE,
    PACKAGE_SOURCE_GATE,
    QC_GATE,
    UNREVIEWED_GATE,
    GateOutcome,
)


def on_the_trail(finding: Mapping[str, Any]) -> dict[str, Any]:
    """An unfinished finding as the trail names it. A possible uniparental disomy is a sensitive
    finding: the trail says that one was acknowledged, and the record alone which."""
    if finding["kind"] != "uniparental_disomy":
        return dict(finding)
    return {"kind": finding["kind"], "reasons": finding["reasons"]}


def sign_out_event(
    body: ReportSnapshotBody,
    snapshot: Mapping[str, Any],
    *,
    content_hash: str,
    report_code: str,
    gates: SignoutGateContext,
    outcomes: Mapping[str, GateOutcome],
    indications_confirmation: str | None,
    gaps: list[dict[str, str]],
) -> tuple[str, dict[str, Any]]:
    """The event's summary and details (``after``) of the record ``snapshot`` as it is stored,
    signed from ``body`` past its ``gates``. ``indications_confirmation``: the fingerprint of the
    PGT indications the signer confirmed; ``gaps``: what the record could not capture
    (``snapshot_gaps``)."""
    # The analysis the record closes, named on the trail as the record names it (none: a family
    # that holds no analysis, signed out whole).
    analysis = body.analysis_type
    analysis_words = f" of the {analysis_label(analysis) or analysis}" if analysis else ""
    outcome = snapshot["outcome"]
    amends = snapshot["amendment"]
    summary = (
        f"Report{analysis_words} signed out (v{snapshot['version']}, report code {report_code})"
        f"{f', amending v{amends['version']} ({amends['category']})' if amends else ''} — "
        f"{f'outcome {outcome['label']}, ' if outcome else ''}"
        f"{len(body.reported_variants)} "
        f"reported variant(s), "
        f"{len(body.reported_structural_variants)} reported structural "
        f"variant(s){', drift acknowledged' if snapshot['acknowledged_drift'] else ''}"
        f"{', QC override acknowledged' if snapshot['acknowledged_qc'] else ''}"
        f"{', incomplete import acknowledged' if snapshot['acknowledged_import_incomplete'] else ''}"
        f"{', changed package folder acknowledged' if snapshot['acknowledged_package_source_change'] else ''}"
        f"{', package source files archived' if gates.package_source_archived else ''}"
        f"{', changed package folder refused as a delivery' if gates.package_source_refused else ''}"
        f"{', unfinished reviews acknowledged' if snapshot['acknowledged_unreviewed_findings'] else ''}"
        f"{', PGT indications confirmed' if indications_confirmation else ''}"
        f"{f', {len(gaps)} part(s) not captured' if gaps else ''}"
    )
    after = {
        "version": snapshot["version"],
        # The analysis the record closes (snapshot.analysis_type).
        "analysis_type": analysis,
        "content_hash": content_hash,
        # The code the EPD report quotes for this record (report_code.py).
        "report_code": report_code,
        # What the signer concluded, what did not fit it and the reason (None: a PGT or a
        # conventional NIPT, whose signer is not asked).
        "outcome": outcome,
        # The version of the analysis it amends, and why (None: the analysis's first).
        "amendment": amends,
        "software_version": body.software.version,
        "git_sha": body.software.git_sha,
        "reported_count": len(body.reported_variants),
        "reported_structural_count": len(body.reported_structural_variants),
        # The repeat and Paraphase reviews the record marks reported.
        "reported_finding_count": sum(
            1 for review in (*body.repeat_expansion_reviews, *body.paraphase_reviews) if review.reported
        ),
        # Every classification the drift gate counted, and how many are SVs or CNVs.
        "drifted_count": gates.drifted_count,
        "structural_drifted_count": gates.structural_drifted_count,
        "finding_drifted_count": gates.finding_drifted_count,
        "drift_acknowledgement_reason": snapshot["drift_acknowledgement_reason"],
        "qc_status": gates.qc_status,
        "acknowledged_qc": snapshot["acknowledged_qc"],
        "qc_acknowledgement_reason": snapshot["qc_acknowledgement_reason"],
        # Each group of concerns the Sample-QC refusal listed, as its dialog showed them
        # and the QC acknowledgement covered them: the checks that failed, those that
        # could not run, the NIPT quality checks that failed, the conventional NIPT's
        # concerns, and the warnings.
        "qc_failed": gates.qc_failed,
        "qc_unverifiable": gates.qc_unverifiable,
        "nipt_failed_checks": gates.nipt_failed,
        "cnipt_concerns": gates.cnipt_concerns,
        "qc_warnings": gates.qc_warnings,
        # What the family's import left out when it was signed (None: nothing), the
        # imports that stopped part-way ({}: none), and the override of that gate.
        "import_incomplete": snapshot["import_incomplete"],
        "import_unfinished": snapshot["import_unfinished"],
        "acknowledged_import_incomplete": snapshot["acknowledged_import_incomplete"],
        "import_incomplete_acknowledgement_reason": snapshot["import_incomplete_acknowledgement_reason"],
        # The change after its import of each package folder the family's data came from
        # ([]: each as imported), and the override of that gate.
        "package_source_changes": snapshot["package_source_changes"],
        "acknowledged_package_source_change": snapshot["acknowledged_package_source_change"],
        "package_source_change_acknowledgement_reason": snapshot["package_source_change_acknowledgement_reason"],
        # The findings whose review is not finished, as the gate listed them, and its override.
        "unreviewed_findings": [on_the_trail(finding) for finding in snapshot["unreviewed_findings"]],
        "acknowledged_unreviewed_findings": snapshot["acknowledged_unreviewed_findings"],
        "unreviewed_findings_acknowledgement_reason": snapshot["unreviewed_findings_acknowledgement_reason"],
        # The fingerprint of the concerns each acknowledgement covered, which its dialog
        # showed: the concerns the record froze, which the sign-out checked
        # against it (None: that gate held nothing to acknowledge).
        "drift_concerns_fingerprint": outcomes[DRIFT_GATE].fingerprint,
        "qc_concerns_fingerprint": outcomes[QC_GATE].fingerprint,
        "import_incomplete_concerns_fingerprint": outcomes[IMPORT_GATE].fingerprint,
        "package_source_change_concerns_fingerprint": outcomes[PACKAGE_SOURCE_GATE].fingerprint,
        "unreviewed_findings_concerns_fingerprint": outcomes[UNREVIEWED_GATE].fingerprint,
        # The fingerprint of the PGT indications the signer confirmed as the request's, and of the
        # conclusions, as the confirmation listed them (None: the record holds no PGT embryo calls).
        "indications_confirmation_fingerprint": indications_confirmation,
        # What the signed record could not capture (a failed lookup), so the trail
        # says the record is incomplete rather than leaving it to be noticed.
        "not_captured": gaps,
    }
    return summary, after
