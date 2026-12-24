"""Immutable clinical audit trail.

Records who classified / tagged / annotated which variant, when, and what changed
(before -> after), in the same transaction as the change itself, into the
append-only ``clinical_audit_events`` table (see docs/clinical-traceability.md).
Small-variant and structural-variant (SV / CNV) review saves, the reviews of a repeat locus
and of a Paraphase region, compound-het pair reviews, pedigree changes (``family_structure_audit``),
saves that change a family's status, assignee or reviewer (``family_status_service``) and report
sign-out write here, all on the one per-family hash chain.

This is the clinical *action* log; ``audit_log_pg`` remains the HTTP *access* log.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.sql.elements import TextClause
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import require_uuid
from . import cnv_acmg_points
from .family_metadata_context import build_family_metadata_context
from .hash_chain import (
    ChainVerification,
    canonical_timestamp,
    chain_row_hash,
    verify_table_chain_in_batches,
)
from .access_control import CurrentUser, require_audit_trail_access


def _clinical_chain_payload(row: dict[str, Any]) -> dict[str, Any]:
    """The immutable content of a clinical_audit_event that the hash chain binds.

    EXCLUDES the FK columns the append-only trigger lets the SET-NULL cascade mutate
    (``actor_id`` / ``family_id``) and binds the denormalised identity (``actor`` /
    ``family_identifier``) instead, so a legitimate account/family deletion does not
    break the chain. ``created_at`` is rendered identically at write and verify time.
    """
    created_at = row["created_at"]
    return {
        "id": str(row["id"]),
        "created_at": canonical_timestamp(created_at),
        "family_identifier": row.get("family_identifier"),
        "variant_id": row.get("variant_id"),
        "actor": row.get("actor"),
        "action": row.get("action"),
        "summary": row.get("summary"),
        "before": row.get("before"),
        "after": row.get("after"),
        "metadata": row.get("metadata"),
    }

_ACMG_CLASS_LABELS: dict[str, str] = {
    "acmg_class_5": "Pathogenic (class 5)",
    "acmg_class_4": "Likely pathogenic (class 4)",
    "acmg_class_3": "VUS (class 3)",
    "acmg_class_2": "Likely benign (class 2)",
    "acmg_class_1": "Benign (class 1)",
}


def _acmg_label(value: Any) -> str:
    return _ACMG_CLASS_LABELS.get(value, value) if value else "unclassified"


def _criteria_codes(acmg: Any) -> list[str]:
    if not isinstance(acmg, dict):
        return []
    codes = [
        str(criterion.get("code"))
        for criterion in acmg.get("criteria", [])
        if isinstance(criterion, dict) and criterion.get("accepted") and criterion.get("code")
    ]
    return sorted(codes)


def _json_record(value: Any) -> dict[str, Any] | None:
    """A stored JSON record as a dict, or None."""
    return value if isinstance(value, dict) else None


def _audit_total(value: Any) -> int | float | None:
    """A point total as the chained payload records it: an integer stays one."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return _audit_points(value)


# What a criterion says in words, by its weight: an ACMG criterion holds the reviewer's note beside
# the evidence CoGA read, a CNV criterion one text.
_CRITERION_TEXTS: dict[str, tuple[str, ...]] = {"strength": ("evidence", "note"), "points": ("evidence",)}


def _criteria_detail(record: dict[str, Any] | None, value_key: str) -> list[dict[str, Any]]:
    """Every criterion the stored record holds, as stored, in a fixed order.

    ``value_key`` is the criterion's weight: ``strength`` (ACMG) or ``points`` (ClinGen
    CNV). With whether it was accepted, its texts, its publications and whether it was an
    automatic suggestion, this is the whole record: any change to it is a change to the
    classification, so the audit sees it.
    """
    raw = (record or {}).get("criteria")
    entries: list[dict[str, Any]] = []
    for criterion in raw if isinstance(raw, list) else []:
        if not isinstance(criterion, dict) or not criterion.get("code"):
            continue
        weight = criterion.get(value_key)
        entries.append(
            {
                "code": str(criterion["code"]),
                value_key: _audit_points(weight) if value_key == "points" else (
                    str(weight) if weight is not None else None
                ),
                "accepted": bool(criterion.get("accepted")),
                **{key: str(criterion.get(key) or "").strip() or None for key in _CRITERION_TEXTS[value_key]},
                "pmids": list(criterion.get("pmids") or []),
                "auto_suggested": bool(criterion.get("auto_suggested")),
            }
        )
    return sorted(
        entries,
        key=lambda item: (
            item["code"],
            str(item[value_key]),
            item["accepted"],
            item["evidence"] or "",
            item["auto_suggested"],
        ),
    )


def _acmg_state(review: dict[str, Any]) -> dict[str, Any]:
    """What a small-variant ``classification`` event records: the class, the accepted
    codes, the point total, the VUS tier and every stored criterion, the review's
    classification text (the label the review dialog writes with the class tag, or a text
    the API was sent), as the review stores it, and the condition the class is for."""
    record = _json_record(review.get("acmg"))
    return {
        "acmg_class": review.get("acmg_class"),
        "criteria": _criteria_codes(record),
        "point_total": _audit_total((record or {}).get("point_total")),
        "vus_tier": (record or {}).get("vus_tier") or None,
        "criteria_detail": _criteria_detail(record, "strength"),
        "classification": str(review.get("classification") or "").strip() or None,
        "classified_for": review.get("classified_for"),
    }


def _condition_text(classified_for: dict[str, Any] | None) -> str:
    if classified_for is None:
        return "none"
    condition_id, inheritance = classified_for["condition_id"], classified_for["inheritance"]
    named = f"{classified_for['condition']} ({condition_id})" if condition_id else str(classified_for["condition"])
    return f"{named}, {inheritance}" if inheritance else named


def _condition_changes(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """The phrase for a change of the condition the class is for; none when it is the same."""
    was, now = _condition_text(before["classified_for"]), _condition_text(after["classified_for"])
    return [f"condition {was} → {now}"] if was != now else []


# What the ACMG record itself holds, beside the class it gives.
_ACMG_RECORD_FIELDS = ("criteria", "point_total", "vus_tier", "criteria_detail")


def _small_variant_classification_summary(before: dict[str, Any], after: dict[str, Any]) -> str:
    """The summary of a small variant's ``classification`` event: the ACMG class's change,
    else the ACMG record's, then the classification text's change and the condition's."""
    phrases: list[str] = []
    old_class, new_class = before["acmg_class"], after["acmg_class"]
    if old_class != new_class:
        phrases.append(f"Classification {_acmg_label(old_class)} → {_acmg_label(new_class)}")
    elif any(before[key] != after[key] for key in _ACMG_RECORD_FIELDS):
        phrases.append(
            _criteria_update_summary(
                f"ACMG criteria updated ({_acmg_label(new_class)})",
                before,
                after,
                detail_key="criteria_detail",
                value_key="strength",
                total_key="point_total",
                tier_key="vus_tier",
            )
        )
    if before["classification"] != after["classification"]:
        phrases.append(
            f"classification text {before['classification'] or 'none'} → "
            f"{after['classification'] or 'none'}"
        )
    return _sentence([*phrases, *_condition_changes(before, after)])


def _sentence(phrases: list[str]) -> str:
    """The phrases as one summary line, its first letter a capital."""
    summary = "; ".join(phrases)
    return summary[:1].upper() + summary[1:]


_MAX_SUMMARY_CHANGES = 5


def _format_weight(value: Any, value_key: str) -> str:
    if value is None:
        return "none"
    if value_key == "points" and isinstance(value, (int, float)):
        return f"{value:g}"
    return str(value)


def _criteria_changes(
    before: list[dict[str, Any]], after: list[dict[str, Any]], value_key: str
) -> list[str]:
    """One phrase per criterion that changed, for the event's one-line summary."""
    old = {item["code"]: item for item in before}
    new = {item["code"]: item for item in after}
    phrases: list[str] = []
    for code in sorted(old.keys() | new.keys()):
        was, now = old.get(code), new.get(code)
        if was == now:
            continue
        if now is None:
            phrases.append(f"{code} removed")
            continue
        if was is None:
            state = "accepted" if now["accepted"] else "suggested" if now["auto_suggested"] else "added"
            phrases.append(f"{code} {state}")
            continue
        bits: list[str] = []
        if was["accepted"] != now["accepted"]:
            bits.append("accepted" if now["accepted"] else "rejected")
        if was[value_key] != now[value_key]:
            change = f"{_format_weight(was[value_key], value_key)} → {_format_weight(now[value_key], value_key)}"
            bits.append(f"{change} points" if value_key == "points" else change)
        for key in _CRITERION_TEXTS[value_key]:
            if was[key] != now[key]:
                bits.append(f"{key} {'added' if not was[key] else 'removed' if not now[key] else 'edited'}")
        for change, pmids, other in (("added", now["pmids"], was["pmids"]), ("removed", was["pmids"], now["pmids"])):
            bits.extend(f"PMID {pmid} {change}" for pmid in pmids if pmid not in other)
        if was["auto_suggested"] != now["auto_suggested"]:
            bits.append("now suggested" if now["auto_suggested"] else "no longer suggested")
        phrases.append(f"{code} {', '.join(bits)}")
    return phrases


def _criteria_update_summary(
    headline: str,
    before: dict[str, Any],
    after: dict[str, Any],
    *,
    detail_key: str,
    value_key: str,
    total_key: str,
    kind_key: str | None = None,
    tier_key: str | None = None,
) -> str:
    """``headline: what changed`` for a save that kept the class but changed its basis."""
    if kind_key and before[kind_key] != after[kind_key]:
        # Another kind is scored on another catalogue: every criterion differs.
        phrases = [f"kind {before[kind_key] or 'none'} → {after[kind_key] or 'none'}"]
    else:
        phrases = _criteria_changes(before[detail_key], after[detail_key], value_key)
        if len(phrases) > _MAX_SUMMARY_CHANGES:
            hidden = len(phrases) - _MAX_SUMMARY_CHANGES
            phrases = phrases[:_MAX_SUMMARY_CHANGES] + [f"and {hidden} more"]
    if before[total_key] != after[total_key]:
        phrases.append(
            f"total {_format_weight(before[total_key], 'points')} → "
            f"{_format_weight(after[total_key], 'points')}"
        )
    if tier_key and before[tier_key] != after[tier_key]:
        phrases.append(f"VUS tier {before[tier_key] or 'none'} → {after[tier_key] or 'none'}")
    return f"{headline}: {'; '.join(phrases)}" if phrases else headline


def diff_review_changes(
    existing: dict[str, Any] | None, new_state: dict[str, Any]
) -> list[dict[str, Any]]:
    """Compute the clinical audit events implied by a review save (before -> after).

    The ``classification`` event covers the whole stored ACMG record, not only the class
    and the accepted codes: a criterion added or removed, a strength or evidence text
    changed, a suggestion accepted or rejected. It covers the review's classification text
    too, whichever way the save changed it. An unchanged re-save writes nothing.
    """
    prior = existing or {}
    events: list[dict[str, Any]] = []

    before = _acmg_state(prior)
    after = _acmg_state(new_state)
    if before != after:
        summary = _small_variant_classification_summary(before, after)
        events.append({"action": "classification", "summary": summary, "before": before, "after": after})

    events.extend(_tags_and_note_events(prior, new_state))
    return events


def _tags_and_note_events(prior: dict[str, Any], new_state: dict[str, Any]) -> list[dict[str, Any]]:
    """The ``tags`` and ``note`` events of a review save; shared by every variant type."""
    events: list[dict[str, Any]] = []
    old_tags = sorted(prior.get("tags") or [])
    new_tags = sorted(new_state.get("tags") or [])
    if old_tags != new_tags:
        added = [tag for tag in new_tags if tag not in old_tags]
        removed = [tag for tag in old_tags if tag not in new_tags]
        parts = []
        if added:
            parts.append("added " + ", ".join(added))
        if removed:
            parts.append("removed " + ", ".join(removed))
        events.append(
            {
                "action": "tags",
                "summary": "Tags " + "; ".join(parts) if parts else "Tags updated",
                "before": {"tags": old_tags},
                "after": {"tags": new_tags},
            }
        )

    old_note = (prior.get("note") or "").strip()
    new_note = (new_state.get("note") or "").strip()
    if old_note != new_note:
        if not new_note:
            note_summary = "Note removed"
        elif not old_note:
            note_summary = "Note added"
        else:
            note_summary = "Note updated"
        events.append(
            {
                "action": "note",
                "summary": note_summary,
                "before": {"note": old_note or None},
                "after": {"note": new_note or None},
            }
        )

    return events


# What a structural-variant review's ``classification`` event records: the reviewer's
# classification and, for a CNV, the ClinGen 2019 scoring behind it. Both are frozen
# into the signed report (``reported_structural_variants``), so both are audited.
_STRUCTURAL_CLASSIFICATION_FIELDS = (
    "classification",
    "cnv_class",
    "cnv_kind",
    "cnv_point_total",
    "cnv_criteria",
    "cnv_criteria_detail",
    "classified_for",
)


def _cnv_label(value: Any) -> str:
    return cnv_acmg_points.CLASS_LABELS.get(value, value) if value else "unclassified"


def _audit_points(value: Any) -> float | None:
    """A CNV point value as the chained payload records it: finite, and never -0.0.

    The payload is hashed when it is written and again after the JSONB round-trip when
    the chain is verified. Postgres numerics have no negative zero, so a -0.0 would read
    back as 0 and break the chain — and one is easy to reach: 0.30 + 0.15 - 0.45 sums to
    a hair below zero, which rounds to -0.0. Adding 0.0 turns -0.0 into 0.0 and leaves
    every other value exactly as it is.
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        points = float(value)
    except (TypeError, ValueError):
        return None
    return points + 0.0 if math.isfinite(points) else None


def _accepted_cnv_criteria(cnv: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The accepted CNV criteria with the points given, in a fixed order: what the class
    rests on. The whole stored record is ``cnv_criteria_detail``."""
    raw = (cnv or {}).get("criteria")
    accepted = [
        {"code": str(criterion["code"]), "points": _audit_points(criterion.get("points"))}
        for criterion in (raw if isinstance(raw, list) else [])
        if isinstance(criterion, dict) and criterion.get("accepted") and criterion.get("code")
    ]
    return sorted(
        accepted,
        key=lambda item: (item["code"], -math.inf if item["points"] is None else item["points"]),
    )


def structural_review_state(review: dict[str, Any] | None) -> dict[str, Any]:
    """The audited content of a structural-variant (SV / CNV) review.

    ``review`` is a stored ``structural_variant_reviews`` row or the values a save writes
    (``classification``, ``cnv_acmg``, ``cnv_point_total``, ``cnv_class``, ``tags``,
    ``note``); ``None`` is no review.
    """
    prior = review or {}
    cnv = _json_record(prior.get("cnv_acmg"))
    return {
        "classification": str(prior.get("classification") or "").strip() or None,
        "cnv_class": prior.get("cnv_class") or None,
        "cnv_kind": (cnv or {}).get("kind") or None,
        "cnv_point_total": _audit_points(prior.get("cnv_point_total")),
        "cnv_criteria": _accepted_cnv_criteria(cnv),
        "cnv_criteria_detail": _criteria_detail(cnv, "points"),
        "classified_for": prior.get("classified_for"),
        "tags": sorted(prior.get("tags") or []),
        "note": str(prior.get("note") or "").strip() or None,
    }


def _structural_classification_summary(before: dict[str, Any], after: dict[str, Any]) -> str:
    parts: list[str] = []
    if before["classification"] != after["classification"]:
        parts.append(
            f"Classification {before['classification'] or 'unclassified'} → "
            f"{after['classification'] or 'unclassified'}"
        )
    if before["cnv_class"] != after["cnv_class"]:
        parts.append(
            f"CNV classification {_cnv_label(before['cnv_class'])} → "
            f"{_cnv_label(after['cnv_class'])}"
        )
    elif any(
        before[key] != after[key]
        for key in ("cnv_kind", "cnv_point_total", "cnv_criteria", "cnv_criteria_detail")
    ):
        parts.append(
            _criteria_update_summary(
                f"CNV criteria updated ({_cnv_label(after['cnv_class'])})",
                before,
                after,
                detail_key="cnv_criteria_detail",
                value_key="points",
                total_key="cnv_point_total",
                kind_key="cnv_kind",
            )
        )
    return _sentence([*parts, *_condition_changes(before, after)])


def diff_structural_review_changes(
    existing: dict[str, Any] | None, new_state: dict[str, Any] | None
) -> list[dict[str, Any]]:
    """The clinical audit events a structural-variant (SV / CNV) review save implies.

    As for small variants: one ``classification`` event when the reviewer's
    classification or the CNV (ClinGen) scoring changes, one ``tags`` and one ``note``
    event, each before -> after. ``new_state`` None is a review that was deleted.
    """
    before = structural_review_state(existing)
    after = structural_review_state(new_state)
    events: list[dict[str, Any]] = []
    if any(before[key] != after[key] for key in _STRUCTURAL_CLASSIFICATION_FIELDS):
        events.append(
            {
                "action": "classification",
                "summary": _structural_classification_summary(before, after),
                "before": {key: before[key] for key in _STRUCTURAL_CLASSIFICATION_FIELDS},
                "after": {key: after[key] for key in _STRUCTURAL_CLASSIFICATION_FIELDS},
            }
        )
    events.extend(_tags_and_note_events(before, after))
    return events


def audit_actor(user: Any) -> str:
    """The name the clinical audit trail records for a user (an event's ``actor``): the user
    name, else the e-mail address, else "unknown". Every writer of a clinical audit event
    names its user so."""
    return getattr(user, "username", None) or getattr(user, "email", "") or "unknown"


async def lock_clinical_audit_chain(session: AsyncSession, family_identifier: str | None) -> None:
    """Hold the lock of a family's clinical audit chain (the orphan chain for no family) until
    the transaction ends. :func:`record_clinical_event` takes it for every event; a writer that
    reads what its event records as before takes it ahead of that read.

    The family's row is shared first, as the event's insert shares it (its foreign key), so that a
    deletion of the family, which holds the row and then takes the chain, is waited for before the
    chain is held (``family_lock_order``)."""
    if family_identifier is not None:
        await session.execute(
            text("SELECT 1 FROM families WHERE family_id = :family_identifier FOR KEY SHARE"),
            {"family_identifier": family_identifier},
        )
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
        {"k": f"cae:{family_identifier or 'orphan'}"},
    )


def _chain_rows(family_identifier: str | None) -> tuple[str, dict[str, Any]]:
    """The WHERE clause and its parameters for the events of one chain: a family ID's, or the
    orphan chain's (no family ID). Either clause is one the chain index serves."""
    if family_identifier is None:
        return "family_identifier IS NULL", {}
    return "family_identifier = :family_identifier", {"family_identifier": family_identifier}


def chain_head_statement(family_identifier: str | None) -> tuple[TextClause, dict[str, Any]]:
    """The statement that reads the newest event of a chain, and its parameters."""
    chain_filter, chain_params = _chain_rows(family_identifier)
    return (
        text(
            "SELECT created_at, row_hash FROM clinical_audit_events "
            f"WHERE {chain_filter} "
            "ORDER BY created_at DESC, id DESC LIMIT 1"
        ),
        chain_params,
    )


async def record_clinical_event(
    session: AsyncSession,
    *,
    family_uuid: str | None,
    family_identifier: str | None,
    variant_id: str | None,
    actor: str,
    actor_id: str | None,
    action: str,
    summary: str | None,
    before: Mapping[str, Any] | None = None,
    after: Mapping[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    """Append one immutable clinical audit event (no commit — the caller owns the tx).
    ``before`` and ``after`` are objects, as the trail serves them (``ClinicalAuditEventOut``).

    Hash-chained per family: under a per-family advisory lock we read the chain head,
    compute this row's ``row_hash = H(prev_row_hash ‖ canonical(content))`` and store
    it, so later deletion / reordering / editing of any event becomes detectable.
    """
    # Partition the chain on the IMMUTABLE family_identifier, not the mutable family_id
    # (an ON DELETE SET NULL cascade nulls family_id, which would otherwise fold a
    # deleted family's chain into the orphan partition and break verification).
    await lock_clinical_audit_chain(session, family_identifier)
    head = (await session.execute(*chain_head_statement(family_identifier))).mappings().first()

    now = datetime.now(timezone.utc)
    # Strictly-monotonic per family so the chain order is unambiguous even for events
    # written in the same microsecond (the advisory lock serialises writers per family).
    if head is not None and head["created_at"] is not None and now <= head["created_at"]:
        created_at = head["created_at"] + timedelta(microseconds=1)
    else:
        created_at = now
    prev_hash = head["row_hash"] if head is not None else None

    event_id = uuid4()
    meta = metadata or {}
    row_hash = chain_row_hash(
        prev_hash,
        _clinical_chain_payload(
            {
                "id": event_id,
                "created_at": created_at,
                "family_identifier": family_identifier,
                "variant_id": variant_id,
                "actor": actor,
                "action": action,
                "summary": summary,
                "before": before,
                "after": after,
                "metadata": meta,
            }
        ),
    )

    await session.execute(
        text(
            """
            INSERT INTO clinical_audit_events
                (id, created_at, family_id, family_identifier, variant_id, actor_id,
                 actor, action, summary, before, after, metadata, row_hash, prev_hash)
            VALUES
                (CAST(:id AS uuid), :created_at, CAST(:family_id AS uuid),
                 :family_identifier, :variant_id, CAST(:actor_id AS uuid), :actor,
                 :action, :summary, CAST(:before AS jsonb), CAST(:after AS jsonb),
                 CAST(:metadata AS jsonb), :row_hash, :prev_hash)
            """
        ),
        {
            "id": str(event_id),
            "created_at": created_at,
            "family_id": family_uuid,
            "family_identifier": family_identifier,
            "variant_id": variant_id,
            "actor_id": actor_id,
            "actor": actor,
            "action": action,
            "summary": summary,
            "before": json.dumps(before) if before is not None else None,
            "after": json.dumps(after) if after is not None else None,
            "metadata": json.dumps(meta),
            "row_hash": row_hash,
            "prev_hash": prev_hash,
        },
    )


async def verify_clinical_audit_chain(
    session: AsyncSession, family_identifier: str | None
) -> ChainVerification:
    """Re-walk a family's clinical-audit hash chain in 1,000-row keyset batches off-loop."""
    chain_filter, chain_params = _chain_rows(family_identifier)
    return await verify_table_chain_in_batches(
        session,
        table="clinical_audit_events",
        columns=(
            "id::text AS id, created_at, family_identifier, variant_id, "
            "actor, action, summary, before, after, metadata, row_hash, prev_hash"
        ),
        chain_filter=chain_filter,
        chain_params=chain_params,
        payload_of=_clinical_chain_payload,
    )


# The key of a review event's metadata that names the family's analysis whose review it is
# (analysis_reviews.py): '' for a review of a family that holds none. A page of the trail
# serves it as the event's ``analysis``.
REVIEW_ANALYSIS_KEY = "analysis"


@dataclass(frozen=True, slots=True)
class ClassDifference:
    """A save's new class differs from the one other reviews in CoGA give the variant
    (``earlier_classifications.class_difference``): those reviews, by their row's ID, and the
    reason the reviewer gave, None for a save that gave none."""

    review_ids: tuple[str, ...]
    reason: str | None


def _with_class_difference(
    events: list[dict[str, Any]], difference: ClassDifference | None
) -> list[dict[str, Any]]:
    """``events`` with the difference on the one that records the class, the first: its summary
    says the reason, and its metadata names the reviews by ID alone, as the trail's readers need
    not be readers of the other families."""
    if difference is None or not events:
        return events
    said = f"reason: {difference.reason}" if difference.reason else "no reason given"
    first, *rest = events
    return [
        {
            **first,
            "summary": f"{first['summary']}; differs from an earlier class in CoGA, {said}",
            "metadata": {
                "class_difference": {"review_ids": list(difference.review_ids), "reason": difference.reason}
            },
        },
        *rest,
    ]


async def record_review_changes(
    session: AsyncSession,
    *,
    family_uuid: str | None,
    family_identifier: str | None,
    variant_id: str,
    user: CurrentUser,
    existing: dict[str, Any] | None,
    new_state: dict[str, Any],
    analysis: str,
    class_difference: ClassDifference | None = None,
) -> None:
    """Record the clinical audit events for a small-variant review save, each naming the
    family's analysis whose review it is (``metadata.analysis``; '' for a family that holds
    none: analysis_reviews.py), the class's event with ``class_difference``."""
    await _record_review_events(
        session,
        _with_class_difference(diff_review_changes(existing, new_state), class_difference),
        family_uuid=family_uuid,
        family_identifier=family_identifier,
        variant_id=variant_id,
        user=user,
        metadata={REVIEW_ANALYSIS_KEY: analysis},
    )


async def record_structural_review_changes(
    session: AsyncSession,
    *,
    family_uuid: str | None,
    family_identifier: str | None,
    variant_id: str,
    user: CurrentUser,
    existing: dict[str, Any] | None,
    new_state: dict[str, Any] | None,
    analysis: str,
    class_difference: ClassDifference | None = None,
) -> None:
    """Record the clinical audit events for a structural-variant (SV / CNV) review save.

    On the family's one chain, like the small-variant events; each is marked
    ``metadata.modality = "sv"`` so an SV id is never read as a small-variant id, and names the
    analysis whose review it is (``metadata.analysis``), the class's event with
    ``class_difference``. ``new_state`` None records the deletion of the review.
    """
    await _record_review_events(
        session,
        _with_class_difference(diff_structural_review_changes(existing, new_state), class_difference),
        family_uuid=family_uuid,
        family_identifier=family_identifier,
        variant_id=variant_id,
        user=user,
        metadata={"modality": "sv", REVIEW_ANALYSIS_KEY: analysis},
    )


async def _record_review_events(
    session: AsyncSession,
    events: list[dict[str, Any]],
    *,
    family_uuid: str | None,
    family_identifier: str | None,
    variant_id: str,
    user: CurrentUser,
    metadata: dict[str, Any],
) -> None:
    for event in events:
        await record_clinical_event(
            session,
            family_uuid=family_uuid,
            family_identifier=family_identifier,
            variant_id=variant_id,
            actor=audit_actor(user),
            actor_id=getattr(user, "id", None),
            action=event["action"],
            summary=event["summary"],
            before=event["before"],
            after=event["after"],
            metadata={**metadata, **event.get("metadata", {})},
        )


def finding_review_state(review: Mapping[str, Any] | None) -> dict[str, Any]:
    """The audited content of a repeat-locus or Paraphase-region review: its classification,
    tags and note (``review`` a stored row or the values a save writes; None is no review)."""
    prior = review or {}
    return {
        "classification": str(prior.get("classification") or "").strip() or None,
        "tags": sorted(prior.get("tags") or []),
        "note": str(prior.get("note") or "").strip() or None,
    }


def diff_finding_review_changes(
    existing: Mapping[str, Any] | None,
    new_state: Mapping[str, Any] | None,
    *,
    labels: Mapping[str, str],
) -> list[dict[str, Any]]:
    """The clinical audit events a repeat or Paraphase review save implies: one
    ``classification`` event when the analyst's classification changes (``labels`` names its
    scale's values), one ``tags`` and one ``note`` event, each before -> after, as for the
    variant reviews. ``new_state`` None is a review that was deleted."""
    before = finding_review_state(existing)
    after = finding_review_state(new_state)
    events: list[dict[str, Any]] = []
    if before["classification"] != after["classification"]:

        def label(value: str | None) -> str:
            return labels.get(value, value) if value else "unclassified"

        events.append(
            {
                "action": "classification",
                "summary": f"Classification {label(before['classification'])} → {label(after['classification'])}",
                "before": {"classification": before["classification"]},
                "after": {"classification": after["classification"]},
            }
        )
    events.extend(_tags_and_note_events(before, after))
    return events


async def record_finding_review_changes(
    session: AsyncSession,
    *,
    family_uuid: str | None,
    family_identifier: str | None,
    modality: str,
    key: str,
    assembly_id: str,
    evidence_digest: str | None,
    labels: Mapping[str, str],
    user: CurrentUser,
    existing: Mapping[str, Any] | None,
    new_state: Mapping[str, Any] | None,
) -> None:
    """Record the clinical audit events of a repeat-locus or Paraphase-region review save.

    On the family's one chain. ``variant_id`` is ``<modality>:<key>`` (``repeat:FXS_FMR1``,
    ``paraphase:smn1``), so no such id is read as a variant's; ``metadata`` names the modality,
    the assembly the review is of, and the digest of the calls it rests on as the save left
    them (None: none frozen).
    """
    await _record_review_events(
        session,
        diff_finding_review_changes(existing, new_state, labels=labels),
        family_uuid=family_uuid,
        family_identifier=family_identifier,
        variant_id=f"{modality}:{key}",
        user=user,
        metadata={"modality": modality, "assembly_id": assembly_id, "evidence_digest": evidence_digest},
    )


COMPOUND_HET_PAIR_ACTION = "compound_het_pair"


def _pair_text(value: Any) -> str | None:
    return str(value or "").strip() or None


def compound_het_pair_state(review: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The audited content of a compound-heterozygous pair review, as the review row of one
    of its two variants holds it: the partner, the gene, the pair's classification, tags
    and note, and its phase. ``None`` is no pair review."""
    if not review or not review.get("compound_het_group_id"):
        return None
    return {
        "partner_variant_ids": sorted(
            {str(variant_id) for variant_id in review.get("compound_het_partner_variant_ids") or [] if variant_id is not None}
        ),
        "gene": _pair_text(review.get("compound_het_gene")),
        "classification": _pair_text(review.get("compound_het_classification")),
        "tags": sorted({str(tag).strip() for tag in review.get("compound_het_tags") or [] if str(tag).strip()}),
        "note": _pair_text(review.get("compound_het_note")),
        "phase_status": _pair_text(review.get("compound_het_phase_status")),
    }


def _pair_name(state: Mapping[str, Any]) -> str:
    partners = state.get("partner_variant_ids") or []
    return f"Compound-het pair with {', '.join(partners) if partners else 'no partner'}"


def _pair_recorded_details(state: Mapping[str, Any]) -> list[str]:
    details: list[str] = []
    for key, label in (("gene", "gene"), ("classification", "classification")):
        if state.get(key):
            details.append(f"{label} {state[key]}")
    if state.get("tags"):
        details.append("tags " + ", ".join(state["tags"]))
    if state.get("note"):
        details.append("note added")
    return details


def diff_compound_het_pair(
    before: Mapping[str, Any] | None, after: Mapping[str, Any] | None
) -> dict[str, Any] | None:
    """The clinical audit event a save of a compound-het pair review implies, before ->
    after (``compound_het_pair_state``), or None when the pair review is unchanged.

    A new pair names what it was recorded with, a removed pair names its partner, and a
    changed one names each field that changed: an unchanged re-save writes nothing.
    """
    if before == after:
        return None
    if before is None:
        assert after is not None
        details = _pair_recorded_details(after)
        summary = f"{_pair_name(after)} recorded" + (f": {'; '.join(details)}" if details else "")
    elif after is None:
        summary = f"{_pair_name(before)} removed"
    else:
        phrases: list[str] = []
        if before["partner_variant_ids"] != after["partner_variant_ids"]:
            phrases.append(
                f"partner {', '.join(before['partner_variant_ids']) or 'none'} → "
                f"{', '.join(after['partner_variant_ids']) or 'none'}"
            )
        for key, label in (("gene", "gene"), ("classification", "classification"), ("phase_status", "phase")):
            if before[key] != after[key]:
                phrases.append(f"{label} {before[key] or 'none'} → {after[key] or 'none'}")
        added = [tag for tag in after["tags"] if tag not in before["tags"]]
        removed = [tag for tag in before["tags"] if tag not in after["tags"]]
        if added:
            phrases.append("tags added " + ", ".join(added))
        if removed:
            phrases.append("tags removed " + ", ".join(removed))
        if before["note"] != after["note"]:
            phrases.append(
                "note added" if not before["note"] else "note removed" if not after["note"] else "note updated"
            )
        summary = f"{_pair_name(after)}: {'; '.join(phrases)}"
    return {
        "action": COMPOUND_HET_PAIR_ACTION,
        "summary": summary,
        "before": dict(before) if before is not None else None,
        "after": dict(after) if after is not None else None,
    }


@dataclass(frozen=True, slots=True)
class CompoundHetPairChange:
    """A compound-het pair review a save changed, as one of its variants' review row held
    it (``variant_id``) before and holds it after, with the pair's group."""

    variant_id: str
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    group_id: str | None = None


async def record_compound_het_pair_changes(
    session: AsyncSession,
    *,
    family_uuid: str | None,
    family_identifier: str | None,
    user: CurrentUser,
    changes: Sequence[CompoundHetPairChange],
    analysis: str,
) -> None:
    """Record the compound-het pair reviews a small-variant review save changed: one
    ``compound_het_pair`` event per pair that changed, on the family's one chain, in the
    save's transaction. The event is filed under the variant whose review row held the
    pair (the saved variant, or for a pair the save broke up, the variant that held it)
    and names the partner; ``metadata.compound_het_group_id`` names the pair's group and
    ``metadata.analysis`` the analysis whose pair it is."""
    for change in changes:
        event = diff_compound_het_pair(change.before, change.after)
        if event is None:
            continue
        await record_clinical_event(
            session,
            family_uuid=family_uuid,
            family_identifier=family_identifier,
            variant_id=change.variant_id,
            actor=audit_actor(user),
            actor_id=getattr(user, "id", None),
            action=event["action"],
            summary=event["summary"],
            before=event["before"],
            after=event["after"],
            metadata={
                REVIEW_ANALYSIS_KEY: analysis,
                **({"compound_het_group_id": change.group_id} if change.group_id else {}),
            },
        )


# A page of a family's clinical audit trail holds this many events unless the caller asks
# for fewer, and never more than the maximum.
CLINICAL_AUDIT_PAGE_SIZE = 200
CLINICAL_AUDIT_MAX_PAGE_SIZE = 500

_AUDIT_EVENT_NOT_FOUND = "Audit event not found"
_AUDIT_EVENT_FIELDS = (
    "id", "created_at", "variant_id", "actor", "action", "summary", "before", "after", "analysis",
)

# The event a page starts after: an event of this family's trail, or none.
_AUDIT_PAGE_ANCHOR = text(
    """
    SELECT created_at, id::text AS id
    FROM clinical_audit_events
    WHERE id = CAST(:event_id AS uuid)
      AND family_id = CAST(:family_uuid AS uuid)
    """
)

# A page of a family's trail, newest first, with the number of events the trail holds. One
# statement, so the count and the page come from one snapshot and agree; the count's row
# comes back when the page is empty too. The order is the hash chain's own, reversed:
# created_at, then id, so it is total and the same on every read. The page reads one event
# more than it holds, to tell whether older events remain.
_AUDIT_PAGE = text(
    """
    SELECT counted.total,
           page.id::text AS id, page.created_at, page.variant_id, page.actor,
           page.action, page.summary, page.before, page.after,
           NULLIF(page.metadata ->> 'analysis', '') AS analysis
    FROM (
        SELECT COUNT(*) AS total
        FROM clinical_audit_events
        WHERE family_id = CAST(:family_uuid AS uuid)
    ) AS counted
    LEFT JOIN (
        SELECT id, created_at, variant_id, actor, action, summary, before, after, metadata
        FROM clinical_audit_events
        WHERE family_id = CAST(:family_uuid AS uuid)
          AND (
              CAST(:before_id AS uuid) IS NULL
              OR (created_at, id)
                  < (CAST(:before_created_at AS timestamptz), CAST(:before_id AS uuid))
          )
        ORDER BY created_at DESC, id DESC
        LIMIT :limit
    ) AS page ON TRUE
    ORDER BY page.created_at DESC, page.id DESC
    """
)


async def list_clinical_audit(
    session: AsyncSession,
    *,
    family_id: str,
    user: CurrentUser,
    limit: int = CLINICAL_AUDIT_PAGE_SIZE,
    before: str | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    """A page of a family's clinical audit trail, most recent first.

    At most ``limit`` events (``CLINICAL_AUDIT_MAX_PAGE_SIZE`` at most). ``before`` is the
    id of the last event of the previous page; the page holds the events recorded before
    it, so an event written in the meantime shifts nothing: no event is listed twice or
    skipped. A ``before`` that names no event of this family's trail is answered 404, as
    an unknown record is. ``has_more`` says whether older events remain and ``total`` how
    many events the trail holds, so a reader can say when it shows only part of the trail.
    """
    context = await build_family_metadata_context(
        session, family_identifier=family_id, user=user, project_id=project_id
    )
    # The trail is for analysts and admins: a reader in the family's projects may read the
    # family, not its audit trail.
    require_audit_trail_access(context.project_ids, user)
    page_size = max(1, min(int(limit), CLINICAL_AUDIT_MAX_PAGE_SIZE))
    anchor: dict[str, Any] = {"created_at": None, "id": None}
    if before is not None:
        event_id = require_uuid(before, _AUDIT_EVENT_NOT_FOUND, status_code=404)
        found = (
            await session.execute(
                _AUDIT_PAGE_ANCHOR, {"event_id": event_id, "family_uuid": context.family_uuid}
            )
        ).mappings().first()
        if found is None:
            raise HTTPException(status_code=404, detail=_AUDIT_EVENT_NOT_FOUND)
        anchor = dict(found)
    rows = (
        await session.execute(
            _AUDIT_PAGE,
            {
                "family_uuid": context.family_uuid,
                "before_created_at": anchor["created_at"],
                "before_id": anchor["id"],
                "limit": page_size + 1,
            },
        )
    ).mappings().all()
    events = [
        {field: row[field] for field in _AUDIT_EVENT_FIELDS}
        for row in rows
        if row["id"] is not None
    ]
    return {
        "family_id": context.family_id,
        "total": int(rows[0]["total"]) if rows else 0,
        "has_more": len(events) > page_size,
        "events": events[:page_size],
    }
