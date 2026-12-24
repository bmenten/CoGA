"""The analyst's conclusions of a family's PGT embryos (``pgt_embryo_conclusions``, REQ-PGT-017).

One per embryo, beside CoGA's calls, which it never changes: what may be concluded is
``pgt_conclusion_rules``. It keeps what it was made of (``embryo_reading``): once CoGA reads the embryo
otherwise, it reads as made of an earlier result (``PgtEmbryoConclusionOut.current``) and the sign-out asks
for the embryo again (``unfinished_reviews``).

Saves are serialized per embryo and refused when the conclusion changed since the client loaded it, or when
CoGA reads the embryo otherwise than the analyst was shown (409, REQ-TRACE-010); each change is a clinical
audit event in the same transaction (REQ-TRACE-004).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas.pgt import (
    PgtAnalysisOut,
    PgtConcludedChromosomes,
    PgtConcludedResult,
    PgtEmbryoConclusionOut,
    ServedPgtAnalysisOut,
)
from ..schemas.pgt_conclusion import PgtEmbryoConclusionUpdate
from .access_control import CurrentUser
from .clinical_audit_service import audit_actor, record_clinical_event
from .family_metadata_context import FamilyMetadataContext
from .pgt_conclusion_rules import concluded_results, embryo_reading, why_refused
from .review_pg_utils import _json_payload, _lock_review, _raise_on_stale_review, _save_time

# A conclusion's stored row by the embryo's sample (its UUID).
ConclusionRows = Mapping[str, Mapping[str, Any]]

_RESULT_WORDS: dict[PgtConcludedResult, str] = {
    "affected_or_at_risk": "affected / at risk",
    "carrier": "carrier",
    "unaffected_non_carrier": "unaffected",
    "not_affected_carrier_unknown": "not affected, carrier status unknown",
    "carrier_or_affected": "carrier or affected",
    "inconclusive": "inconclusive",
    "no_result": "no result",
}
_CHROMOSOME_WORDS: dict[PgtConcludedChromosomes, str] = {
    "no_abnormality_seen": "no abnormality seen",
    "abnormal": "abnormal",
    "not_assessable": "not assessable",
    "mosaic_low": "suggestive of mosaicism, low range",
    "mosaic_high": "suggestive of mosaicism, high range",
    "not_requested": "not part of this request",
}

_COLUMNS = "sample_id::text AS sample_uuid, results, chromosomes, note, made_of, updated_by, updated_at"


async def pgt_conclusion_rows(session: AsyncSession, family_uuid: str) -> ConclusionRows:
    """Every conclusion of the family's embryos."""
    rows = await session.execute(
        text(f"SELECT {_COLUMNS} FROM pgt_embryo_conclusions WHERE family_id = CAST(:family_uuid AS uuid)"),
        {"family_uuid": family_uuid},
    )
    return {row["sample_uuid"]: dict(row) for row in rows.mappings().all()}


def serialize_pgt_conclusion(row: Mapping[str, Any], reading: Mapping[str, Any]) -> PgtEmbryoConclusionOut:
    """A stored conclusion beside CoGA's ``reading`` of its embryo now."""
    return PgtEmbryoConclusionOut(
        results=row["results"],
        chromosomes=row["chromosomes"],
        note=row["note"],
        current=row["made_of"] == reading,
        updated_by=row["updated_by"],
        updated_at=row["updated_at"],
    )


async def attach_pgt_conclusions(
    session: AsyncSession, context: FamilyMetadataContext, analysis: PgtAnalysisOut
) -> None:
    """Give each embryo of ``analysis`` the conclusion it has."""
    rows = await pgt_conclusion_rows(session, context.family_uuid)
    for embryo in analysis.combined:
        row = rows.get(context.sample_name_to_uuid[embryo.sample])
        embryo.conclusion = (
            serialize_pgt_conclusion(row, embryo_reading(analysis, embryo.sample)) if row is not None else None
        )


def _content(row: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """What a conclusion says and what it was made of, as its audit event records it; None is none."""
    return {key: row[key] for key in ("results", "chromosomes", "note", "made_of")} if row is not None else None


def _said(content: Mapping[str, Any] | None) -> str:
    """A conclusion in the words of its audit event: "GENE1 carrier; chromosomes: abnormal"."""
    if content is None:
        return "no conclusion"
    results = [f"{one['label']} {_RESULT_WORDS[one['result']]}" for one in content["results"]]
    return "; ".join([*results, f"chromosomes: {_CHROMOSOME_WORDS[content['chromosomes']]}"])


async def save_pgt_conclusion(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    analysis: ServedPgtAnalysisOut,
    payload: PgtEmbryoConclusionUpdate,
    user: CurrentUser,
) -> None:
    """Save or remove the conclusion of one embryo as ``analysis`` reads it now (no commit: the caller owns
    the transaction). A save that changes nothing leaves its author as it is."""
    sample = payload.sample
    choices = next((one for one in analysis.conclusion_choices if one.sample == sample), None)
    if choices is None:
        raise HTTPException(status_code=404, detail="The PGT analysis holds no such embryo")
    sample_uuid = context.sample_name_to_uuid[sample]
    reading = embryo_reading(analysis, sample)
    await _lock_review(session, scope="pgtc", family_uuid=context.family_uuid, variant_id=sample_uuid)
    found = (await pgt_conclusion_rows(session, context.family_uuid)).get(sample_uuid)
    existing = dict(found) if found is not None else None
    _raise_on_stale_review(payload, existing, lambda row: serialize_pgt_conclusion(row, reading))
    before = _content(existing)
    after = None
    if payload.conclusion is not None:
        if payload.reading != choices.reading:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "review_conflict",
                    "message": "CoGA's results of this embryo changed after you opened them; your conclusion was "
                    "not saved. The results have been loaded again.",
                },
            )
        if refusal := why_refused(payload.conclusion, choices):
            raise HTTPException(status_code=422, detail=refusal)
        after = {
            "results": [
                one.model_dump(mode="json") for one in concluded_results(analysis, sample, payload.conclusion)
            ],
            "chromosomes": payload.conclusion.chromosomes,
            "note": payload.conclusion.note,
            "made_of": reading,
        }
    if before == after:
        return
    if after is None:
        await session.execute(
            text("DELETE FROM pgt_embryo_conclusions WHERE sample_id = CAST(:sample_uuid AS uuid)"),
            {"sample_uuid": sample_uuid},
        )
    else:
        await session.execute(
            text(
                """
                INSERT INTO pgt_embryo_conclusions (
                    family_id, sample_id, results, chromosomes, note, made_of, updated_by, updated_at
                )
                VALUES (
                    CAST(:family_uuid AS uuid), CAST(:sample_uuid AS uuid), CAST(:results_json AS jsonb),
                    :chromosomes, :note, CAST(:made_of_json AS jsonb), :updated_by, :updated_at
                )
                ON CONFLICT (sample_id) DO UPDATE SET
                    results = EXCLUDED.results,
                    chromosomes = EXCLUDED.chromosomes,
                    note = EXCLUDED.note,
                    made_of = EXCLUDED.made_of,
                    updated_by = EXCLUDED.updated_by,
                    updated_at = EXCLUDED.updated_at
                """
            ),
            {
                "family_uuid": context.family_uuid,
                "sample_uuid": sample_uuid,
                "results_json": _json_payload(after["results"]),
                "chromosomes": after["chromosomes"],
                "note": after["note"],
                "made_of_json": _json_payload(after["made_of"]),
                "updated_by": audit_actor(user),
                "updated_at": _save_time(existing),
            },
        )
    await record_clinical_event(
        session,
        family_uuid=context.family_uuid,
        family_identifier=context.family_id,
        variant_id=f"pgt:{sample}",
        actor=audit_actor(user),
        actor_id=user.id,
        action="pgt_embryo_conclusion",
        summary=f"PGT embryo {sample}: {_said(before)} → {_said(after)}",
        before=before,
        after=after,
        metadata={"modality": "pgt"},
    )
