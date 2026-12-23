"""Declarative sign-out gate evaluation and concern fingerprinting.

Every acknowledgable sign-out gate shares the same four-step contract:
1. If not gated, pass with an empty outcome.
2. If gated and not acknowledged, raise HTTP 409 carrying the gate detail and concerns fingerprint.
3. If acknowledged without a non-empty reason, raise HTTP 422 with the gate's required-reason detail.
4. If the acknowledgement fingerprint is missing (HTTP 422) or no longer matches the current concerns
   (HTTP 409 with ``concerns_changed=True``), refuse so every acknowledgement covers exactly the
   concerns the dialog showed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from fastapi import HTTPException

from .hash_chain import canonical_hash, canonical_json

# The gates an analyst acknowledges, each in its own dialog (reportSignOut.tsx), and the
# request field that carries the fingerprint of the concerns that dialog showed.
DRIFT_GATE = "evidence_drift"
QC_GATE = "sample_qc"
IMPORT_GATE = "import_incomplete"
PACKAGE_SOURCE_GATE = "package_source_change"
UNREVIEWED_GATE = "unreviewed_findings"

FINGERPRINT_FIELDS: dict[str, str] = {
    DRIFT_GATE: "drift_concerns_fingerprint",
    QC_GATE: "qc_concerns_fingerprint",
    IMPORT_GATE: "import_incomplete_concerns_fingerprint",
    PACKAGE_SOURCE_GATE: "package_source_change_concerns_fingerprint",
    UNREVIEWED_GATE: "unreviewed_findings_concerns_fingerprint",
}


@dataclass(frozen=True, slots=True)
class SignOutGateSpec:
    """Static definition of an acknowledgable sign-out gate."""

    gate: str
    fingerprint_field: str
    missing_reason_detail: str


DRIFT_GATE_SPEC = SignOutGateSpec(
    gate=DRIFT_GATE,
    fingerprint_field=FINGERPRINT_FIELDS[DRIFT_GATE],
    missing_reason_detail="A reason is required to acknowledge evidence drift.",
)
QC_GATE_SPEC = SignOutGateSpec(
    gate=QC_GATE,
    fingerprint_field=FINGERPRINT_FIELDS[QC_GATE],
    missing_reason_detail="A reason is required to acknowledge a sample-integrity QC concern.",
)
IMPORT_GATE_SPEC = SignOutGateSpec(
    gate=IMPORT_GATE,
    fingerprint_field=FINGERPRINT_FIELDS[IMPORT_GATE],
    missing_reason_detail="A reason is required to acknowledge an incomplete import.",
)
PACKAGE_SOURCE_GATE_SPEC = SignOutGateSpec(
    gate=PACKAGE_SOURCE_GATE,
    fingerprint_field=FINGERPRINT_FIELDS[PACKAGE_SOURCE_GATE],
    missing_reason_detail="A reason is required to acknowledge a package folder that changed after its import.",
)
UNREVIEWED_GATE_SPEC = SignOutGateSpec(
    gate=UNREVIEWED_GATE,
    fingerprint_field=FINGERPRINT_FIELDS[UNREVIEWED_GATE],
    missing_reason_detail="A reason is required to acknowledge findings whose review is not finished.",
)


@dataclass(frozen=True, slots=True)
class GateEvaluationInput:
    """Per-request inputs and evaluated concerns for one sign-out gate."""

    spec: SignOutGateSpec
    gated: bool
    concerns: Mapping[str, Any]
    refusal_detail: Mapping[str, Any]
    acknowledge: bool
    reason: str | None
    fingerprint: str | None


@dataclass(frozen=True, slots=True)
class GateOutcome:
    """Resolved outcome for a single sign-out gate after passing validation."""

    gated: bool
    acknowledged: bool
    reason: str | None
    fingerprint: str | None


def _as_json(value: Any) -> Any:
    """``value`` as JSON reads it back: as the refusal carries it, and as the record holds it."""
    return json.loads(json.dumps(value, default=str))


def concerns_fingerprint(gate: str, concerns: Mapping[str, Any]) -> str:
    """Return the canonical SHA-256 fingerprint of a gate's concerns.

    Lists are sorted by their items' canonical JSON so equivalent concerns in different order
    produce the same fingerprint.
    """
    canonical = {
        key: sorted(value, key=canonical_json) if isinstance(value, list) else value
        for key, value in _as_json(concerns).items()
    }
    return canonical_hash({"gate": gate, "concerns": canonical})


def gate_refusal(
    gate: str, detail: Mapping[str, Any], concerns: Mapping[str, Any], *, changed: bool = False
) -> HTTPException:
    """Build the HTTP 409 exception for a gate refusal carrying its concerns fingerprint."""
    return HTTPException(
        status_code=409,
        detail={
            "gate": gate,
            **detail,
            "concerns_fingerprint": concerns_fingerprint(gate, concerns),
            "concerns_changed": changed,
        },
    )


def refuse_unless_shown(
    gate: str,
    acknowledged: str | None,
    detail: Mapping[str, Any],
    concerns: Mapping[str, Any],
) -> str:
    """Validate that an acknowledgement fingerprint covers the current concerns and return it."""
    if not acknowledged:
        raise HTTPException(
            status_code=422,
            detail=(
                f"An acknowledgement must carry the fingerprint of the concerns its dialog "
                f"showed ({FINGERPRINT_FIELDS[gate]}, from the refusal that listed them)."
            ),
        )
    expected = concerns_fingerprint(gate, concerns)
    if acknowledged != expected:
        raise gate_refusal(gate, detail, concerns, changed=True)
    return expected


def evaluate_signout_gate(entry: GateEvaluationInput) -> GateOutcome:
    """Evaluate one acknowledgable sign-out gate, raising HTTP 409/422 on refusal."""
    if not entry.gated:
        return GateOutcome(gated=False, acknowledged=False, reason=None, fingerprint=None)
    if not entry.acknowledge:
        raise gate_refusal(entry.spec.gate, entry.refusal_detail, entry.concerns)
    clean_reason = (entry.reason or "").strip()
    if not clean_reason:
        raise HTTPException(status_code=422, detail=entry.spec.missing_reason_detail)
    verified_fp = refuse_unless_shown(
        entry.spec.gate,
        entry.fingerprint,
        entry.refusal_detail,
        entry.concerns,
    )
    return GateOutcome(
        gated=True,
        acknowledged=True,
        reason=clean_reason,
        fingerprint=verified_fp,
    )


def evaluate_signout_gates(entries: Sequence[GateEvaluationInput]) -> dict[str, GateOutcome]:
    """Evaluate all sign-out gates in declared order and return outcomes keyed by gate name."""
    return {entry.spec.gate: evaluate_signout_gate(entry) for entry in entries}
