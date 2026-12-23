from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Sequence

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import require_uuid
from ..schemas import (
    ApiId,
    CnvAcmgClassificationPayload,
    SmallVariantReviewOut,
    SmallVariantReviewSummaryOut,
    StructuralVariantFilterPresetCreate,
    StructuralVariantFilterPresetOut,
    StructuralVariantReviewUpdate,
)
from . import cnv_acmg_points
from .analysis_reviews import (
    ScopedReview,
    effective_reviews_with_content,
    keeps_own_review,
    scope_review_clause,
    scoped_review,
)
from .analysis_scope import AnalysisScope
from .clinical_audit_service import record_structural_review_changes
from .earlier_classifications import class_difference
from .earlier_sv_classifications import other_structural_variant_reviews
from .family_metadata_context import FamilyMetadataContext
from .access_control import CurrentUser, RecordNotVisible
from .review_pg_utils import (
    _added_tags,
    _has_stored_record,
    _lock_review,
    _raise_on_stale_review,
    _save_time,
    _json_payload,
    _json_payload_or_none,
    _merge_tag_metadata,
    _note_authorship,
    classification_authorship,
    _normalize_tags,
    _deserialize_cnv_acmg,
    _stored_classification,
    ReviewFilter,
    ReviewReading,
    review_class_label,
    saved_classified_for,
    stored_classified_for,
    summarize_reviews,
)
from .small_variant_review_tags import list_small_variant_tag_definitions
from .small_variant_inheritance_pairs import _family_pedigree
from .clickhouse_variant_records import StructuralVariantRecord
from .structural_variant_evidence import (
    build_structural_evidence_snapshot,
    fetch_structural_variant_records,
    read_structural_evidence_versions,
)


def _normalize_cnv_acmg_payload(
    payload: CnvAcmgClassificationPayload | None,
) -> tuple[dict[str, Any] | None, float | None, str | None]:
    """Validate submitted CNV criteria and recompute class/points server-side.

    Returns ``(blob, point_total, class_key)`` — ``blob`` is the JSON to store, or
    ``None`` to clear. The client-supplied total is ignored.

    Each criterion must be one of the kind's catalogue and listed once, as the dialog sends
    them (refused with 400 otherwise); its points are kept within the criterion's range, and
    two accepted rows of which one applies (``cnv_acmg_points.ONE_OF_GROUPS``) or accepted
    criteria that pass the maximum they share (``GROUP_MAXIMA``) are refused (400).
    Only a save is checked: a stored classification is read back as it was written.
    """

    if payload is None or not payload.criteria:
        return None, None, None
    kind = (payload.kind or "loss").strip().lower()
    if not cnv_acmg_points.is_valid_kind(kind):
        raise HTTPException(status_code=400, detail=f"Invalid CNV kind: {payload.kind}")
    normalized_criteria: list[dict[str, Any]] = []
    listed: set[str] = set()
    for criterion in payload.criteria:
        code = (criterion.code or "").strip()
        if not cnv_acmg_points.is_valid_code(kind, code):
            raise HTTPException(status_code=400, detail=f"Unknown CNV criterion: {criterion.code}")
        # The range caps one entry's points; a repeated code would count twice past it
        # (4A at its 0.90 maximum, sent twice, scores 1.80). The dialog sends each code once.
        if code in listed:
            raise HTTPException(status_code=400, detail=f"Repeated CNV criterion: {code}")
        listed.add(code)
        normalized_criteria.append(
            {
                "code": code,
                "points": cnv_acmg_points.clamp_points(kind, code, criterion.points),
                "accepted": bool(criterion.accepted),
                "evidence": (criterion.evidence or "").strip() or None,
                "auto_suggested": bool(criterion.auto_suggested),
                "pmids": list(dict.fromkeys(criterion.pmids)),
            }
        )
    accepted = [
        (criterion["code"], criterion["points"]) for criterion in normalized_criteria if criterion["accepted"]
    ]
    several = cnv_acmg_points.one_of_rows_applied(code for code, _points in accepted)
    if several:
        first, second = several[0][:2]
        raise HTTPException(
            status_code=400, detail=f"CNV criteria {first} and {second} cannot both be applied"
        )
    over = cnv_acmg_points.groups_over_maximum(accepted)
    if over:
        codes, maximum = over[0]
        raise HTTPException(
            status_code=400,
            detail=f"CNV criteria {', '.join(codes)} together count at most {maximum:.2f} points",
        )
    point_total, class_key, class_label = cnv_acmg_points.compute_classification(
        kind, normalized_criteria
    )
    blob = {
        "kind": kind,
        "criteria": normalized_criteria,
        "point_total": point_total,
        "classification": class_label,
    }
    return blob, point_total, class_key


def _serialize_review(document: dict[str, Any]) -> SmallVariantReviewOut:
    cnv_acmg = _deserialize_cnv_acmg(document.get("cnv_acmg"))
    return SmallVariantReviewOut(
        variant_id=str(document.get("variant_id") or ""),
        classification=document.get("classification"),
        tags=_normalize_tags(document.get("tags", [])),
        tag_metadata=document.get("tag_metadata") or {},
        note=document.get("note"),
        note_updated_by=document["note_updated_by"],
        note_updated_at=document["note_updated_at"],
        updated_by=document.get("updated_by"),
        updated_at=document.get("updated_at"),
        cnv_acmg=cnv_acmg,
        acmg_unreadable=cnv_acmg is None and _has_stored_record(document.get("cnv_acmg")),
        classified_for=stored_classified_for(document),
        classified_by=document["classified_by"],
        classified_at=document["classified_at"],
    )


# A structural-variant preset is its owner's, for the family it is saved in (scope 'family')
# or, reusable, for every family they can open (scope 'global', no family): one per family,
# scope, owner and name. The owner is the account (owner_id), whatever its user name is now;
# owner, the user name it was last saved under, is what the preset shows.
_PRESET_COLUMNS = """
    id::text AS id,
    family_id::text AS family_id,
    scope,
    owner,
    name,
    description,
    filters,
    sample_filters,
    sample_templates,
    created_at,
    updated_at
"""


def _serialize_preset(row: dict[str, Any]) -> StructuralVariantFilterPresetOut:
    return StructuralVariantFilterPresetOut(
        id=ApiId(row["id"]),
        family_id=row.get("family_id"),
        scope=row["scope"],
        owner=row["owner"],
        name=row["name"],
        description=row.get("description"),
        filters=row.get("filters") or {},
        sample_filters=row.get("sample_filters") or {},
        sample_templates=row.get("sample_templates") or {},
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _review_has_content(document: dict[str, Any]) -> bool:
    """Whether an SV review holds anything: a classification, a tag, a note or a CNV scoring.
    An empty one is no review (it hides a shared review: ``analysis_reviews``)."""
    return bool(
        str(document.get("classification") or "").strip()
        or _normalize_tags(document.get("tags") or [])
        or str(document.get("note") or "").strip()
        or _has_stored_record(document.get("cnv_acmg"))
    )


# Every column a review read serves, with the analysis it is stored under.
_REVIEW_COLUMNS = """
                id::text AS id,
                analysis,
                variant_id,
                classification,
                tags,
                tag_metadata,
                note,
                note_updated_by,
                note_updated_at,
                cnv_acmg,
                cnv_point_total,
                cnv_class,
                cnv_evidence_snapshot,
                classified_for,
                classified_by,
                classified_at,
                updated_by,
                updated_at
"""


async def _fetch_scoped_review(
    session: AsyncSession,
    *,
    family_uuid: str,
    variant_id: str,
    scope: AnalysisScope,
) -> ScopedReview:
    """The scope's own review of the SV (the one a save in it writes) and the shared one it
    reads when it has none (``analysis_reviews.scoped_review``)."""
    params: dict[str, Any] = {"family_id": family_uuid, "variant_id": variant_id}
    belongs = scope_review_clause(scope, params)
    result = await session.execute(
        text(
            f"""
            SELECT {_REVIEW_COLUMNS}
            FROM structural_variant_reviews
            WHERE family_id = CAST(:family_id AS uuid)
              AND variant_id = :variant_id
              AND {belongs}
            """
        ),
        params,
    )
    return scoped_review((dict(row) for row in result.mappings().all()), scope)


def _review_read(reviews: ScopedReview) -> dict[str, Any] | None:
    """The review a save in a scope reads of an SV (its effective review), or None when it has
    none or that review is empty."""
    review = reviews.effective
    return review if review is not None and _review_has_content(review) else None


async def _effective_family_reviews(
    session: AsyncSession,
    *,
    family_uuid: str,
    scope: AnalysisScope,
    variant_ids: Sequence[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """By SV ID, the family's review the scope reads of each SV (of ``variant_ids``, or of
    every SV), the empty ones left out (``analysis_reviews``).

    The ids go as one text[] parameter, not one parameter per id (an expanding IN): a CSV
    export reads up to 50,001 rows, and asyncpg refuses a statement with more than 32,767
    parameters, so every export of a larger result failed before its row cap."""
    params: dict[str, Any] = {"family_id": family_uuid}
    belongs = scope_review_clause(scope, params)
    of_variants = ""
    if variant_ids is not None:
        params["variant_ids"] = list(variant_ids)
        of_variants = "AND variant_id = ANY(CAST(:variant_ids AS text[]))"
    result = await session.execute(
        text(
            f"""
            SELECT {_REVIEW_COLUMNS}
            FROM structural_variant_reviews
            WHERE family_id = CAST(:family_id AS uuid)
              AND variant_id IS NOT NULL
              {of_variants}
              AND {belongs}
            """
        ),
        params,
    )
    return effective_reviews_with_content(
        (dict(row) for row in result.mappings().all()), scope, _review_has_content
    )


async def get_structural_variant_review_map(
    session: AsyncSession,
    *,
    family_uuid: str,
    variant_ids: Sequence[str],
    scope: AnalysisScope,
) -> dict[str, SmallVariantReviewOut]:
    """The review of each of these SVs the analysis ``scope`` reads: its own, else the shared
    one (``analysis_reviews``)."""
    normalized_variant_ids = [str(variant_id).strip() for variant_id in variant_ids if str(variant_id).strip()]
    if not normalized_variant_ids:
        return {}
    reviews = await _effective_family_reviews(
        session, family_uuid=family_uuid, scope=scope, variant_ids=normalized_variant_ids
    )
    return {variant_id: _serialize_review(document) for variant_id, document in reviews.items()}


def _review_readings(document: dict[str, Any]) -> tuple[ReviewReading]:
    """An SV's review as the summary and the filters read it: one reading (an SV has no
    compound-het pair review)."""
    return (ReviewReading(document.get("classification"), document.get("tags", []), document.get("note")),)


async def list_matching_structural_variant_review_ids(
    session: AsyncSession,
    *,
    family_uuid: str,
    scope: AnalysisScope,
    classifications: Sequence[str] | None = None,
    tags: Sequence[str] | None = None,
    has_notes: bool = False,
) -> set[str]:
    """The SVs of the family whose review the review filters keep: a classification, a review
    tag, a saved note (each set filter must hold: ``review_pg_utils.ReviewFilter``). Each SV's
    review is the one the analysis ``scope`` reads (``analysis_reviews``).

    A classification keeps a review by the class the SV table and cards show for it
    (``review_shows_class``, the small-variant filters' rule, the owner's decision of
    2026-11-10): a bare class word in its text, else its most severe class tag, else its text,
    whatever the case. So *Likely pathogenic - class 4* keeps a review classified by its
    class tag alone, and not one whose text says another class beside that tag. A CNV (ClinGen)
    scoring counts as the page shows it, through the class label the CNV dialog writes as the
    text: its stored class (``cnv_class``) alone is not shown, and not read here.
    """
    review_filter = ReviewFilter.of(classifications=classifications, tags=tags, has_notes=has_notes)
    if not review_filter.is_set:
        return set()
    return review_filter.matching_ids(
        await _effective_family_reviews(session, family_uuid=family_uuid, scope=scope), _review_readings
    )


async def get_structural_variant_review_summary(
    session: AsyncSession,
    *,
    family_uuid: str,
    scope: AnalysisScope,
) -> SmallVariantReviewSummaryOut:
    """The counts of the family's SV reviews in the analysis ``scope`` reads them for: its own
    and the shared ones (``analysis_reviews``). Every review that holds anything is a reviewed
    SV (``_review_has_content``): one that holds only a CNV scoring too, as a small-variant
    review that holds only an ACMG record is (the owner's decision of 2026-12-08)."""
    return summarize_reviews(
        await _effective_family_reviews(session, family_uuid=family_uuid, scope=scope), _review_readings
    )


def _classified_row(rows: Sequence[StructuralVariantRecord]) -> StructuralVariantRecord:
    """The row whose evidence a CNV scoring freezes: that of the caller the save names, or,
    when it names none, the SV's one row.

    Several callers can call one SV under one id and share its review, each with its own
    genes, pLI and inheritance, and the scoring rests on the row it was made on.
    A save that names no caller cannot say which row that was when several callers call the
    SV, so it is refused rather than freezing another caller's evidence: 422, since the
    request lacks what the server needs, not 409, which here means another reviewer's save.
    """
    if len(rows) > 1:
        callers = ", ".join(sorted({row.source or "" for row in rows}))
        raise HTTPException(
            status_code=422,
            detail=(
                f"Several callers called this structural variant ({callers}); the save must "
                "name the caller whose row the CNV classification was made on (source). "
                "Reload the page and save it again."
            ),
        )
    return rows[0]


async def upsert_structural_variant_review(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    variant_id: str,
    payload: StructuralVariantReviewUpdate,
    user: CurrentUser,
) -> SmallVariantReviewOut:
    """Save the SV's review in the analysis the family's SVs are read for (``context.scope``):
    the analysis's own review, stored under it (``analysis_reviews``). A family that holds
    several analyses with SVs of their own names the analysis (``AnalysisNotNamed``, 422
    otherwise). A save in an analysis that has no review of its own of the SV writes one, from
    the shared review it read and the save's values; the shared review stays as it is."""
    scope = context.scope.require_named()
    normalized_variant_id = str(variant_id).strip()
    if not normalized_variant_id:
        raise HTTPException(status_code=400, detail="Variant id is required")
    normalized_tags = _normalize_tags(payload.tags)
    normalized_note = (payload.note or "").strip() or None
    normalized_classification = _stored_classification(payload.classification)
    # The CNV (ClinGen) scoring, as a small-variant save treats ``acmg``: a save that
    # leaves ``cnv_acmg`` out (the tag toggle, the review dialog) keeps the stored scoring;
    # one that sends it replaces the scoring, and sending null or no criteria clears it.
    cnv_requested = "cnv_acmg" in payload.model_fields_set
    cnv_blob, cnv_point_total, cnv_class = _normalize_cnv_acmg_payload(payload.cnv_acmg)
    # A scoring that is saved freezes the evidence it rests on, as an ACMG save does for a
    # small variant: the SV as the family's data holds it, in the row of the caller the
    # scoring was made on, and the annotation versions behind it, read before the lock.
    # An SV the analysis's data does not hold cannot be reviewed, as a small variant cannot.
    # Without SV storage (no assembly) there is nothing to read, and the scoring is saved
    # without it; sign-out counts that as unverified.
    rows: list[StructuralVariantRecord] = []
    if context.assembly_name:
        rows = await fetch_structural_variant_records(
            session, context, normalized_variant_id, source=payload.source
        )
        if not rows:
            raise HTTPException(status_code=404, detail="Structural variant not found")
    evidence_source: tuple[StructuralVariantRecord, dict[str, str]] | None = None
    if cnv_requested and cnv_blob is not None and rows:
        sv_record = _classified_row(rows)
        evidence_source = (
            sv_record,
            await read_structural_evidence_versions(session, context=context, record=sv_record),
        )
    # One save of this variant's review at a time, in every analysis, checked against the
    # version the client loaded: the review the analysis reads, its own else the shared one.
    await _lock_review(
        session, scope="strv", family_uuid=context.family_uuid, variant_id=normalized_variant_id
    )
    reviews = await _fetch_scoped_review(
        session,
        family_uuid=context.family_uuid,
        variant_id=normalized_variant_id,
        scope=scope,
    )
    existing = _review_read(reviews)
    _raise_on_stale_review(payload, existing, _serialize_review)
    # Only a tag the save adds must be one the family may use, and only then is the
    # allowed-tag set (a GROUP BY/ARRAY_AGG join) resolved; one the review holds is
    # kept, a deleted tag included (see _added_tags).
    added_tags = _added_tags(normalized_tags, (existing or {}).get("tags"))
    if added_tags:
        allowed_tags = {
            definition.key
            for definition in await list_small_variant_tag_definitions(
                session,
                family_uuid=context.family_uuid,
                project_ids=context.project_ids,
            )
        }
        unknown_tags = [tag for tag in added_tags if tag not in allowed_tags]
        if unknown_tags:
            raise HTTPException(
                status_code=400,
                detail=f"Unknown structural-variant tag(s): {', '.join(sorted(unknown_tags))}",
            )
    if not cnv_requested and existing is not None:
        # Kept exactly as stored, an unreadable record included.
        cnv_blob = existing.get("cnv_acmg") or None
        cnv_point_total = existing.get("cnv_point_total")
        cnv_class = existing.get("cnv_class")
    class_shown = review_class_label(normalized_classification, normalized_tags)
    classified_for = saved_classified_for(payload, existing, class_shown)
    # Taken under the lock, after the reads: a review this save writes is never stamped
    # earlier than the version it replaces (the review read, and the row written).
    now = _save_time(existing, reviews.own)
    difference = await class_difference(
        other_structural_variant_reviews,
        session,
        context=context,
        variant_id=normalized_variant_id,
        before=review_class_label((existing or {}).get("classification"), (existing or {}).get("tags")),
        shown=class_shown,
        reason=payload.class_difference_reason,
    )

    async def _audit(new_state: dict[str, Any] | None) -> None:
        # The before -> after of this save in the immutable clinical audit trail, on the
        # family's hash chain and in this save's transaction, as for small variants, naming
        # the analysis whose review it is, and a new class that differs from the one CoGA's
        # other reviews of the SV show, with the reviewer's reason.
        await record_structural_review_changes(
            session,
            family_uuid=context.family_uuid,
            family_identifier=context.family_id,
            variant_id=normalized_variant_id,
            user=user,
            existing=existing,
            new_state=new_state,
            analysis=scope.review_analysis,
            class_difference=difference,
        )

    if (
        normalized_note is None
        and normalized_classification is None
        and not normalized_tags
        and cnv_blob is None
    ):
        if existing is not None:
            # The analysis's own review is deleted, or kept empty to hide a shared one.
            await _write_own_review(
                session,
                context=context,
                scope=scope,
                reviews=reviews,
                values={
                    "variant_id": normalized_variant_id,
                    "classification": None,
                    "tags": [],
                    "tag_metadata": {},
                    "note": None,
                    "note_updated_by": None,
                    "note_updated_at": None,
                    "cnv_acmg": None,
                    "cnv_point_total": None,
                    "cnv_class": None,
                    "cnv_evidence_snapshot": None,
                    "classified_for": None,
                    "classified_by": None,
                    "classified_at": None,
                    "updated_by": user.username,
                    "updated_at": now,
                },
            )
            await _audit(None)
            await session.commit()
        return SmallVariantReviewOut(variant_id=normalized_variant_id, tags=[])

    # Kept with a scoring the save leaves out; replaced (or cleared) with one it sends.
    if evidence_source is not None:
        cnv_evidence_snapshot = build_structural_evidence_snapshot(
            *evidence_source, pedigree=_family_pedigree(context), captured_at=now
        )
    elif cnv_requested:
        cnv_evidence_snapshot = None
    else:
        cnv_evidence_snapshot = (existing or {}).get("cnv_evidence_snapshot")
    values: dict[str, Any] = {
        "variant_id": normalized_variant_id,
        "classification": normalized_classification,
        "tags": normalized_tags,
        "tag_metadata": _merge_tag_metadata(
            existing_metadata=(existing or {}).get("tag_metadata"),
            previous_tags=(existing or {}).get("tags", []),
            next_tags=normalized_tags,
            username=user.username,
            timestamp=now,
        ),
        "note": normalized_note,
        **_note_authorship(existing=existing, note=normalized_note, username=user.username, timestamp=now),
        "cnv_acmg": cnv_blob,
        "cnv_point_total": cnv_point_total,
        "cnv_class": cnv_class,
        "cnv_evidence_snapshot": cnv_evidence_snapshot,
        "classified_for": classified_for,
        "updated_by": user.username,
        "updated_at": now,
    }
    values.update(
        classification_authorship(
            existing=existing,
            saved=values,
            scoring_columns=("cnv_acmg", "cnv_evidence_snapshot"),
            username=user.username,
            timestamp=now,
        )
    )
    await _write_own_review(session, context=context, scope=scope, reviews=reviews, values=values)
    await _audit(
        {
            "classification": normalized_classification,
            "classified_for": classified_for,
            "tags": normalized_tags,
            "note": normalized_note,
            "cnv_acmg": cnv_blob,
            "cnv_point_total": cnv_point_total,
            "cnv_class": cnv_class,
        }
    )
    # Read back in the save's transaction, before the commit: a save that did not store the
    # review is refused and commits nothing, the clinical audit events it wrote included.
    refreshed = (
        await _fetch_scoped_review(
            session,
            family_uuid=context.family_uuid,
            variant_id=normalized_variant_id,
            scope=scope,
        )
    ).own
    if refreshed is None:
        raise HTTPException(status_code=500, detail="Review update failed")
    await session.commit()
    return _serialize_review(refreshed)


async def _write_own_review(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    scope: AnalysisScope,
    reviews: ScopedReview,
    values: dict[str, Any],
) -> None:
    """Write ``values`` as the scope's own review of an SV (``reviews``: its own and the shared
    one): its own is updated, or stored when it has none; the shared review stays as it is. A
    review that holds nothing is deleted, or kept empty when it hides a shared review that holds
    something (``analysis_reviews.keeps_own_review``)."""
    keep = keeps_own_review(reviews, _review_has_content, values)
    if reviews.own is not None and not keep:
        await session.execute(
            text("DELETE FROM structural_variant_reviews WHERE id = CAST(:review_id AS uuid)"),
            {"review_id": reviews.own["id"]},
        )
        return
    if not keep:
        return
    fields = {
        "variant_id": values["variant_id"],
        "classification": values["classification"],
        "tags_json": _json_payload(values["tags"]),
        "tag_metadata_json": _json_payload(values["tag_metadata"]),
        "note": values["note"],
        "note_updated_by": values["note_updated_by"],
        "note_updated_at": values["note_updated_at"],
        "cnv_acmg_json": _json_payload_or_none(values["cnv_acmg"]),
        "cnv_point_total": values["cnv_point_total"],
        "cnv_class": values["cnv_class"],
        "cnv_evidence_snapshot_json": _json_payload_or_none(values["cnv_evidence_snapshot"]),
        "classified_for_json": _json_payload_or_none(values["classified_for"]),
        "classified_by": values["classified_by"],
        "classified_at": values["classified_at"],
        "updated_by": values["updated_by"],
        "updated_at": values["updated_at"],
    }
    if reviews.own is not None:
        await session.execute(
            text(
                """
                UPDATE structural_variant_reviews
                SET
                    classification = :classification,
                    tags = CAST(:tags_json AS jsonb),
                    tag_metadata = CAST(:tag_metadata_json AS jsonb),
                    note = :note,
                    note_updated_by = :note_updated_by,
                    note_updated_at = :note_updated_at,
                    cnv_acmg = CAST(:cnv_acmg_json AS jsonb),
                    cnv_point_total = :cnv_point_total,
                    cnv_class = :cnv_class,
                    cnv_evidence_snapshot = CAST(:cnv_evidence_snapshot_json AS jsonb),
                    classified_for = CAST(:classified_for_json AS jsonb),
                    classified_by = :classified_by,
                    classified_at = :classified_at,
                    updated_by = :updated_by,
                    updated_at = :updated_at
                WHERE id = CAST(:review_id AS uuid)
                """
            ),
            {**fields, "review_id": reviews.own["id"]},
        )
        return
    await session.execute(
        text(
            """
            INSERT INTO structural_variant_reviews (
                family_id,
                analysis,
                variant_id,
                classification,
                tags,
                tag_metadata,
                note,
                note_updated_by,
                note_updated_at,
                cnv_acmg,
                cnv_point_total,
                cnv_class,
                cnv_evidence_snapshot,
                classified_for,
                classified_by,
                classified_at,
                updated_by,
                created_at,
                updated_at
            )
            VALUES (
                CAST(:family_id AS uuid),
                :analysis,
                :variant_id,
                :classification,
                CAST(:tags_json AS jsonb),
                CAST(:tag_metadata_json AS jsonb),
                :note,
                :note_updated_by,
                :note_updated_at,
                CAST(:cnv_acmg_json AS jsonb),
                :cnv_point_total,
                :cnv_class,
                CAST(:cnv_evidence_snapshot_json AS jsonb),
                CAST(:classified_for_json AS jsonb),
                :classified_by,
                :classified_at,
                :updated_by,
                :updated_at,
                :updated_at
            )
            """
        ),
        {**fields, "family_id": context.family_uuid, "analysis": scope.review_analysis},
    )


async def list_structural_variant_filter_presets(
    session: AsyncSession,
    *,
    family_uuid: str,
    user: CurrentUser,
) -> list[StructuralVariantFilterPresetOut]:
    result = await session.execute(
        text(
            f"""
            SELECT {_PRESET_COLUMNS}
            FROM structural_variant_filter_presets
            WHERE owner_id = CAST(:owner_id AS uuid)
              AND ((scope = 'family' AND family_id = CAST(:family_id AS uuid)) OR scope = 'global')
            ORDER BY CASE WHEN scope = 'family' THEN 0 ELSE 1 END, lower(name)
            """
        ),
        {"family_id": family_uuid, "owner_id": user.id},
    )
    return [_serialize_preset(dict(row)) for row in result.mappings().all()]


async def save_structural_variant_filter_preset(
    session: AsyncSession,
    *,
    family_uuid: str,
    payload: StructuralVariantFilterPresetCreate,
    user: CurrentUser,
) -> StructuralVariantFilterPresetOut:
    """Create the owner's preset of that name and scope, for this family or reusable, or
    replace its content if it exists."""
    normalized_name = payload.name.strip()
    if not normalized_name:
        raise HTTPException(status_code=400, detail="Preset name cannot be blank")
    now = datetime.now(timezone.utc)
    params = {
        "family_id": family_uuid if payload.scope == "family" else None,
        "scope": payload.scope,
        "owner": user.username,
        "owner_id": user.id,
        "name": normalized_name,
        "description": (payload.description or "").strip() or None,
        "filters_json": _json_payload(payload.filters),
        "sample_filters_json": _json_payload(payload.sample_filters),
        "sample_templates_json": _json_payload(payload.sample_templates),
        "now": now,
    }
    # The conflict target is the table's unique index (idx_structural_variant_filter_presets_unique).
    result = await session.execute(
        text(
            f"""
            INSERT INTO structural_variant_filter_presets (
                family_id,
                scope,
                owner,
                owner_id,
                name,
                description,
                filters,
                sample_filters,
                sample_templates,
                created_at,
                updated_at
            )
            VALUES (
                CAST(:family_id AS uuid),
                :scope,
                :owner,
                CAST(:owner_id AS uuid),
                :name,
                :description,
                CAST(:filters_json AS jsonb),
                CAST(:sample_filters_json AS jsonb),
                CAST(:sample_templates_json AS jsonb),
                :now,
                :now
            )
            ON CONFLICT (
                COALESCE(family_id, '00000000-0000-0000-0000-000000000000'::uuid),
                scope,
                owner_id,
                name
            )
            DO UPDATE SET
                owner = EXCLUDED.owner,
                description = EXCLUDED.description,
                filters = EXCLUDED.filters,
                sample_filters = EXCLUDED.sample_filters,
                sample_templates = EXCLUDED.sample_templates,
                updated_at = EXCLUDED.updated_at
            RETURNING {_PRESET_COLUMNS}
            """
        ),
        params,
    )
    row = result.mappings().first()
    await session.commit()
    if row is None:
        raise HTTPException(status_code=500, detail="Preset update failed")
    return _serialize_preset(dict(row))


async def delete_structural_variant_filter_preset(
    session: AsyncSession,
    *,
    family_uuid: str,
    preset_id: str,
    user: CurrentUser,
) -> None:
    preset_uuid = require_uuid(preset_id, "Preset not found", status_code=404)
    result = await session.execute(
        text(
            """
            SELECT owner_id::text AS owner_id, scope, family_id::text AS family_id
            FROM structural_variant_filter_presets
            WHERE id = CAST(:preset_id AS uuid)
            """
        ),
        {"preset_id": preset_uuid},
    )
    row = result.mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Preset not found")
    if row["owner_id"] != user.id:
        # Another user's preset answers as an unknown one does (REQ-SEC-001).
        raise RecordNotVisible("filter_preset", "Preset not found")
    if row["scope"] == "family" and row["family_id"] != family_uuid:
        raise HTTPException(status_code=404, detail="Preset not found")
    await session.execute(
        text("DELETE FROM structural_variant_filter_presets WHERE id = CAST(:preset_id AS uuid)"),
        {"preset_id": preset_uuid},
    )
    await session.commit()
