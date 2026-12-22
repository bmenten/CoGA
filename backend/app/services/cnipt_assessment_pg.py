"""The analyst's assessment of a conventional NIPT's targets (``cnipt_target_assessments``).

One per maternal plasma and target, beside the target's automatic result (``cnipt_result``),
which it never changes. It keeps the verdict and the reasons it was made of: when a new import or
a new bound gives the target another result, it reads as made of an earlier one
(``CniptAssessmentOut.current``), and the sign-out asks for the target again
(``unfinished_reviews``).

Saves are serialized per target and refused when the assessment changed since the client loaded it
(409, REQ-TRACE-010); each change is a clinical audit event in the same transaction
(REQ-TRACE-004).
"""

from __future__ import annotations

from typing import Any, Mapping

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import CniptAssessmentOut, CniptAssessmentUpdate, CniptTargetOut
from ..schemas.cnipt import CniptAssessment, CniptVerdict
from .access_control import CurrentUser
from .clinical_audit_service import REVIEW_ANALYSIS_KEY, audit_actor, record_clinical_event
from .family_metadata_context import FamilyMetadataContext
from .review_pg_utils import _json_payload, _lock_review, _raise_on_stale_review, _save_time

# An assessment by the plasma's sample (its UUID) and the target.
AssessmentRows = Mapping[tuple[str, str], Mapping[str, Any]]

CNIPT_ASSESSMENT_LABELS: dict[CniptAssessment, str] = {
    "agreed": "Agreed with the result",
    "maternal_or_mosaic": "Maternal or mosaic signal",
    "technical_artifact": "Technical artefact",
    "repeat_needed": "Repeat or new sample needed",
}
_VERDICT_WORDS: dict[CniptVerdict, str] = {
    "high_risk": "high risk",
    "inconclusive": "inconclusive",
    "low_risk": "low risk",
    "no_result": "no result",
    "not_assessed": "not assessed",
}

_COLUMNS = "sample_id::text AS sample_uuid, target, assessment, note, assessed_verdict, assessed_reasons, updated_by, updated_at"


async def cnipt_assessment_rows(session: AsyncSession, family_uuid: str) -> AssessmentRows:
    """Every assessment of the family's conventional NIPT results, of every pregnancy."""
    result = await session.execute(
        text(f"SELECT {_COLUMNS} FROM cnipt_target_assessments WHERE family_id = CAST(:family_uuid AS uuid)"),
        {"family_uuid": family_uuid},
    )
    return {(row["sample_uuid"], row["target"]): dict(row) for row in result.mappings()}


def serialize_cnipt_assessment(
    row: Mapping[str, Any], *, verdict: str, reasons: list[str]
) -> CniptAssessmentOut:
    """A stored assessment beside its target's result now (``verdict`` for ``reasons``)."""
    return CniptAssessmentOut(
        assessment=row["assessment"],
        note=row["note"],
        assessed_verdict=row["assessed_verdict"],
        current=(row["assessed_verdict"], row["assessed_reasons"]) == (verdict, reasons),
        updated_by=row["updated_by"],
        updated_at=row["updated_at"],
    )


def _content(row: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """What an assessment says, as its audit event records it; None is no assessment."""
    if row is None:
        return None
    return {key: row[key] for key in ("assessment", "note", "assessed_verdict", "assessed_reasons")}


def _said(content: Mapping[str, Any] | None) -> str:
    """An assessment in the words of its audit event: "Technical artefact (of high risk)"."""
    if content is None:
        return "no assessment"
    return f"{CNIPT_ASSESSMENT_LABELS[content['assessment']]} (of {_VERDICT_WORDS[content['assessed_verdict']]})"


async def save_cnipt_assessment(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    analysis: str,
    sample_uuid: str,
    target: CniptTargetOut,
    payload: CniptAssessmentUpdate,
    user: CurrentUser,
) -> None:
    """Save or remove the assessment of ``target`` as the plasma's result in the conventional NIPT
    ``analysis`` gives it now (no commit: the caller owns the transaction). A save that changes
    nothing leaves its author as it is."""
    key = {"sample_uuid": sample_uuid, "target": target.target}
    await _lock_review(
        session, scope="cnpt", family_uuid=context.family_uuid, variant_id=f"{sample_uuid}:{target.target}"
    )
    stored = await session.execute(
        text(
            f"SELECT {_COLUMNS} FROM cnipt_target_assessments "
            "WHERE sample_id = CAST(:sample_uuid AS uuid) AND target = :target"
        ),
        key,
    )
    found = stored.mappings().first()
    existing = dict(found) if found is not None else None
    _raise_on_stale_review(
        payload,
        existing,
        lambda row: serialize_cnipt_assessment(row, verdict=target.verdict, reasons=target.reasons),
    )
    before = _content(existing)
    after = (
        {
            "assessment": payload.assessment,
            "note": payload.note,
            "assessed_verdict": target.verdict,
            "assessed_reasons": target.reasons,
        }
        if payload.assessment is not None
        else None
    )
    if before == after:
        return
    if after is None:
        await session.execute(
            text(
                "DELETE FROM cnipt_target_assessments "
                "WHERE sample_id = CAST(:sample_uuid AS uuid) AND target = :target"
            ),
            key,
        )
    else:
        await session.execute(
            text(
                """
                INSERT INTO cnipt_target_assessments (
                    family_id, sample_id, target, assessment, note, assessed_verdict, assessed_reasons,
                    updated_by, updated_at
                )
                VALUES (
                    CAST(:family_uuid AS uuid), CAST(:sample_uuid AS uuid), :target, :assessment, :note,
                    :assessed_verdict, CAST(:reasons_json AS jsonb), :updated_by, :updated_at
                )
                ON CONFLICT (sample_id, target) DO UPDATE SET
                    assessment = EXCLUDED.assessment,
                    note = EXCLUDED.note,
                    assessed_verdict = EXCLUDED.assessed_verdict,
                    assessed_reasons = EXCLUDED.assessed_reasons,
                    updated_by = EXCLUDED.updated_by,
                    updated_at = EXCLUDED.updated_at
                """
            ),
            {
                **key,
                "family_uuid": context.family_uuid,
                "assessment": payload.assessment,
                "note": payload.note,
                "assessed_verdict": target.verdict,
                "reasons_json": _json_payload(target.reasons),
                "updated_by": user.username,
                "updated_at": _save_time(existing),
            },
        )
    await record_clinical_event(
        session,
        family_uuid=context.family_uuid,
        family_identifier=context.family_id,
        variant_id=f"cnipt:{payload.sample_id}:{target.target}",
        actor=audit_actor(user),
        actor_id=user.id,
        action="cnipt_assessment",
        summary=f"cNIPT target {target.target} of {payload.sample_id}: {_said(before)} → {_said(after)}",
        before=before,
        after=after,
        metadata={"modality": "cnipt", REVIEW_ANALYSIS_KEY: analysis},
    )
