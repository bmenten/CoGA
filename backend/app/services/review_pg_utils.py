"""Shared helpers for the small- and structural-variant review-PG services.

These were byte-for-byte duplicated across small_variant_review_pg and
structural_variant_review_pg (and re-implemented in several other service
modules); they live here as the single source of truth.
"""
from __future__ import annotations

import json
import logging
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Collection, Iterable, Mapping, Sequence, TypeVar

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ValidationError
from sqlalchemy import text

from ..core.coga_logging import scrub_log
from ..schemas import (
    ClassifiedFor,
    ClassifiedVariantReviewUpdate,
    CnvAcmgClassificationPayload,
    SmallVariantReviewSummaryOut,
)
from . import acmg_points
from .family_lock_order import share_family_row

logger = logging.getLogger(__name__)

_ClassificationT = TypeVar("_ClassificationT", bound=BaseModel)


# The bare class words a review's classification text may hold instead of the class label (the
# review API takes free text), each the ACMG class tag of the class it names: the frontend's
# ``CLASS_WORD_TAG_KEYS`` (smallVariantTags.ts; ``test_acmg_frontend_parity.py`` compares them).
CLASS_WORD_TAG_KEYS: dict[str, str] = {
    "pathogenic": "acmg_class_5",
    "likely pathogenic": "acmg_class_4",
    "vus": "acmg_class_3",
    "likely benign": "acmg_class_2",
    "benign": "acmg_class_1",
}


def review_class_label(classification: str | None, tags: Iterable[Any] | None = None) -> str | None:
    """The class a review shows, from its classification text and its tags, as the family page
    reads it (``normalizeReviewClassification`` in smallVariantTags.ts).

    A bare class word in the text ("VUS", "likely pathogenic") is that class's label; else the
    most severe ACMG class tag the review holds (``acmg_class_5`` … ``acmg_class_1``) is its
    label, so a review classified by its class tag alone shows that class; else the text as
    stored, trimmed. None when there is neither. A VUS tier tag is no class tag, and tags that
    are no list (a JSON object or text) hold none, as in SQL (:func:`review_class_label_sql`).
    """
    text_value = str(classification or "").strip()
    word_tag = CLASS_WORD_TAG_KEYS.get(text_value.lower())
    if word_tag:
        return acmg_points.CLASS_LABELS[word_tag]
    listed = () if isinstance(tags, (str, bytes, Mapping)) else (tags or ())
    held = {str(tag or "").strip() for tag in listed}
    for tag_key, label in acmg_points.CLASS_LABELS.items():
        if tag_key in held:
            return label
    return text_value or None


def review_class_filter(values: Iterable[Any] | None) -> list[str]:
    """The classes a review-classification filter asks for, each once, in the order given.

    Each value is read as a review's text is (:func:`review_class_label`): a bare class word
    ("VUS") asks for its class label, any other value for itself, trimmed. Lowercased: the
    classification is free text, and a filter compares it whatever its case. A blank value asks
    for nothing.
    """
    requested = (review_class_label(str(value)) for value in values or [] if str(value).strip())
    return list(dict.fromkeys(label.lower() for label in requested if label))


def review_shows_class(
    classification: str | None, tags: Iterable[Any] | None, requested: Collection[str]
) -> bool:
    """Whether a review shows one of the ``requested`` classes (:func:`review_class_filter`).

    The rule of the classification filters, the small-variant family search's and the
    Variant Explorer's and the structural-variant search's, the owner's
    decisions of 2026-11-10: a review is kept by the class it shows (:func:`review_class_label`),
    so a class filter keeps every review shown with that class, one classified by its class tag
    alone too, and none shown with another. The Explorer applies it in SQL
    (:func:`review_class_label_sql`).
    """
    shown = review_class_label(classification, tags)
    return shown is not None and shown.lower() in requested


@dataclass(frozen=True, slots=True)
class ReviewReading:
    """One reading of a variant's review that the review summary counts and the review filters
    match: a classification text, its tags and a note. A small variant's review has two, its own
    and its compound-het pair review; an SV's has one."""

    classification: str | None
    tags: Iterable[Any]
    note: str | None


def _holds_note(reading: ReviewReading) -> bool:
    return bool(str(reading.note or "").strip())


def summarize_reviews(
    reviews: Mapping[str, dict[str, Any]],
    readings: Callable[[dict[str, Any]], Sequence[ReviewReading]],
) -> SmallVariantReviewSummaryOut:
    """The review summary of a family's effective reviews (by variant ID, the empty ones left
    out: ``analysis_reviews``): every one of them is a reviewed variant, whatever it holds (an
    ACMG record or a CNV scoring alone too); the variants with a note in any reading; and per
    tag the variants that hold it in any reading."""
    held = [readings(document) for document in reviews.values()]
    tag_counts = Counter(tag for review in held for tag in {t for r in review for t in _normalize_tags(r.tags)})
    return SmallVariantReviewSummaryOut(
        reviewed_variant_count=len(reviews),
        note_count=sum(1 for review in held if any(_holds_note(r) for r in review)),
        tag_counts=dict(sorted(tag_counts.items())),
    )


@dataclass(frozen=True, slots=True)
class ReviewFilter:
    """The review filters of a variant search: the classes (:func:`review_class_filter`), the
    review tags and the note filter it asks for."""

    classes: frozenset[str]
    tags: frozenset[str]
    has_notes: bool

    @classmethod
    def of(cls, *, classifications: Sequence[str] | None, tags: Sequence[str] | None, has_notes: bool) -> ReviewFilter:
        return cls(
            classes=frozenset(review_class_filter(classifications)),
            tags=frozenset(value.strip() for value in tags or [] if str(value).strip()),
            has_notes=has_notes,
        )

    @property
    def is_set(self) -> bool:
        return bool(self.classes or self.tags or self.has_notes)

    def keeps(self, held: Sequence[ReviewReading]) -> bool:
        """Whether a review is kept: each filter that is set holds in some reading of it, not
        necessarily the same one. A classification keeps a reading by the class it shows
        (:func:`review_shows_class`)."""
        return (
            (not self.classes or any(review_shows_class(r.classification, r.tags, self.classes) for r in held))
            and (not self.tags or any(self.tags.intersection(_normalize_tags(r.tags)) for r in held))
            and (not self.has_notes or any(_holds_note(r) for r in held))
        )

    def matching_ids(
        self,
        reviews: Mapping[str, dict[str, Any]],
        readings: Callable[[dict[str, Any]], Sequence[ReviewReading]],
    ) -> set[str]:
        """The variants among a family's effective reviews (by variant ID) the filters keep."""
        return {variant_id for variant_id, document in reviews.items() if self.keeps(readings(document))}


# The characters ``str.strip()`` removes (those ``str.isspace()`` holds; none lies past U+3000),
# for ``btrim`` in the SQL rule to trim what review_class_label trims.
_STRIPPED_CHARACTERS = "".join(character for character in map(chr, range(0x3001)) if character.isspace())
_SQL_COLUMN = re.compile(r"[a-z_]+(?:\.[a-z_]+)?")


def review_class_label_sql(classification_column: str, tags_column: str) -> tuple[str, dict[str, str]]:
    """:func:`review_class_label` as an SQL expression over a review row's classification text
    column and its JSONB tag column, with the parameters it binds.

    For the Variant Explorer's classification filter, which selects its reviews in Postgres:
    the expression is the class the review shows (NULL for none), as the Python rule gives it.
    The class words, the class tags in their order and the labels are bound from the Python
    tables, so the two cannot name a class apart; the integration test of the Explorer's export
    evaluates it on Postgres over the cases of ``review-class-cases.json`` beside the Python
    rule. A tag column that is no JSON array holds no class tag. The columns are the caller's
    own identifiers, never a request's value.
    """
    for column in (classification_column, tags_column):
        if not _SQL_COLUMN.fullmatch(column):
            raise ValueError("review_class_label_sql takes a column name")
    text_value = f"btrim({classification_column}, CAST(:rcl_strip AS text))"
    params: dict[str, str] = {"rcl_strip": _STRIPPED_CHARACTERS}
    cases: list[str] = []
    for index, (word, tag_key) in enumerate(CLASS_WORD_TAG_KEYS.items()):
        params[f"rcl_word_{index}"] = word
        params[f"rcl_word_label_{index}"] = acmg_points.CLASS_LABELS[tag_key]
        cases.append(
            f"WHEN lower({text_value}) = CAST(:rcl_word_{index} AS text) "
            f"THEN CAST(:rcl_word_label_{index} AS text)"
        )
    held_tags = (
        f"jsonb_array_elements_text(CASE WHEN jsonb_typeof({tags_column}) = 'array' "
        f"THEN {tags_column} ELSE '[]'::jsonb END)"
    )
    for index, (tag_key, label) in enumerate(acmg_points.CLASS_LABELS.items()):
        params[f"rcl_tag_{index}"] = tag_key
        params[f"rcl_tag_label_{index}"] = label
        cases.append(
            f"WHEN EXISTS (SELECT 1 FROM {held_tags} AS held(tag) "
            f"WHERE btrim(held.tag, CAST(:rcl_strip AS text)) = CAST(:rcl_tag_{index} AS text)) "
            f"THEN CAST(:rcl_tag_label_{index} AS text)"
        )
    return f"(CASE {' '.join(cases)} ELSE NULLIF({text_value}, '') END)", params


def _stored_classification(value: str | None) -> str | None:
    """A review's classification as a save stores it: the text sent, trimmed; None when empty."""
    return (value or "").strip() or None


def _normalize_tags(tags: Iterable[str]) -> list[str]:
    return sorted({str(tag).strip() for tag in tags if str(tag).strip()})


def _added_tags(tags: Iterable[str], held: Iterable[str] | None) -> list[str]:
    """The tags a save adds to those the stored review already holds.

    A review save checks only these against the tags the family may use. A tag the review
    holds stays whatever became of its definition: the quick tag toggle and the review
    dialog send the stored tags back, so a deleted tag would otherwise refuse every later
    save of the review, the one removing it included.
    """
    kept = set(_normalize_tags(held or []))
    return [tag for tag in _normalize_tags(tags) if tag not in kept]


def _json_payload(value: Any) -> str:
    return json.dumps(jsonable_encoder(value if value is not None else {}))


def _json_payload_or_none(value: Any) -> str | None:
    """A JSONB column's value serialized, or None (SQL NULL) for an empty or absent one."""
    if not value:
        return None
    return _json_payload(value)


async def _lock_review(session: Any, *, scope: str, family_uuid: str, variant_id: str) -> None:
    """Serialize concurrent saves of one variant's review until this transaction ends. The save
    changes the review and then records its event, so it shares the family's row before both
    (``family_lock_order``)."""
    await share_family_row(session, family_uuid)
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
        {"k": f"{scope}:{family_uuid}:{variant_id}"},
    )


def _as_utc(value: Any) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _save_time(*reviews: dict[str, Any] | None) -> datetime:
    """The time a save stamps on the reviews it writes: now, never before one they hold.

    ``updated_at`` is the version a later save is checked against. Read under the
    reviews' locks it is in the past, but a clock that stepped back would make a save older
    than the review it replaces; it is then stamped a microsecond after that review.
    """
    now = datetime.now(timezone.utc)
    held = [
        stamp
        for stamp in (_as_utc((review or {}).get("updated_at")) for review in reviews)
        if stamp is not None
    ]
    latest = max(held, default=None)
    if latest is not None and latest >= now:
        return latest + timedelta(microseconds=1)
    return now


def _raise_on_stale_review(
    payload: Any,
    existing: dict[str, Any] | None,
    serialize: Callable[[dict[str, Any]], Any],
    *,
    expected_field: str = "expected_updated_at",
    partner_variant_id: str | None = None,
) -> None:
    """Refuse a save made against a review that has changed since the client loaded it.

    Two reviewers saving the same variant are never last-write-wins: the client sends the
    ``updated_at`` it loaded (null for "no review yet"); anything else now stored means
    someone saved in between, and the 409 carries the current review so the client can
    show it instead of overwriting.

    A compound-het pair save writes its partner's review too, and checks it the same way
    from ``expected_field`` (``partner_expected_updated_at``); the 409 then names the
    partner (``variant_id``) and carries the partner's current review.
    """
    if expected_field not in payload.model_fields_set:
        return
    expected = _as_utc(getattr(payload, expected_field))
    current = _as_utc((existing or {}).get("updated_at")) if existing else None
    if existing is None and expected is None:
        return
    if existing is not None and expected is not None and current == expected:
        return
    current_review = serialize(existing) if existing is not None else None
    who = (existing or {}).get("updated_by") or "someone"
    subject = (
        f"The review of the compound-het partner {partner_variant_id}"
        if partner_variant_id
        else "This review"
    )
    detail: dict[str, Any] = {
        "code": "review_conflict",
        "message": (
            f"{subject} was changed by {who} after you opened it; your changes were not "
            "saved. The current review has been loaded."
            if existing is not None
            else f"{subject} was removed after you opened it; your changes were not saved."
        ),
        "current": jsonable_encoder(current_review, by_alias=True) if current_review else None,
    }
    if partner_variant_id:
        detail["variant_id"] = partner_variant_id
    raise HTTPException(status_code=409, detail=detail)


def _has_stored_record(value: Any) -> bool:
    """Is a JSON record stored here at all? Empty values and JSON null are not."""
    return bool(value)


def _log_unreadable_classification(kind: str, exc: BaseException) -> None:
    """Record that a stored classification could not be read back.

    The review is still served, with the classification marked unreadable rather than
    failing the page, but never silently: a stored classification dropping out of view
    is a clinical-data event. Only field paths and error types are logged; the stored
    values, free-text evidence included, stay out of the log.
    """
    if isinstance(exc, ValidationError):
        problems = [
            f"{'.'.join(str(part) for part in error['loc']) or '<root>'}: {error['type']}"
            for error in exc.errors(include_url=False, include_context=False, include_input=False)
        ]
        detail = "; ".join(problems[:10])
    else:
        detail = type(exc).__name__
    logger.error(
        "Stored %s could not be read and is served as unreadable (%s)", kind, scrub_log(detail)
    )


def _read_stored_classification(
    value: Any, model: type[_ClassificationT], kind: str
) -> _ClassificationT | None:
    """The stored classification, or None when there is none or it cannot be read.

    ``None`` alone cannot tell those apart, so an unreadable record is logged here and
    the review serializer marks it (``acmg_unreadable``) instead of dropping it.
    ``kind`` names the record in that log line ("ACMG classification").
    """
    if not value:
        return None
    try:
        return model.model_validate(value)
    except Exception as exc:  # noqa: BLE001 - served as unreadable, never raised
        _log_unreadable_classification(kind, exc)
        return None


def _deserialize_cnv_acmg(value: Any) -> CnvAcmgClassificationPayload | None:
    """The stored CNV classification, or None (see ``_read_stored_classification``)."""
    return _read_stored_classification(value, CnvAcmgClassificationPayload, "CNV classification")


def stored_classified_for(review: Mapping[str, Any]) -> ClassifiedFor | None:
    """The condition a stored review's class is for (its ``classified_for`` column)."""
    held = review["classified_for"]
    return ClassifiedFor.model_validate(held) if held is not None else None


def saved_classified_for(
    payload: ClassifiedVariantReviewUpdate, existing: Mapping[str, Any] | None, class_shown: str | None
) -> dict[str, Any] | None:
    """The ``classified_for`` a save stores: the condition it sends, or the stored one when it sends
    none; no condition for a review that shows no class (``class_shown``)."""
    if class_shown is None:
        return None
    if "classified_for" not in payload.model_fields_set:
        return existing["classified_for"] if existing is not None else None
    return payload.classified_for.model_dump() if payload.classified_for is not None else None


def _merge_tag_metadata(
    *,
    existing_metadata: dict[str, Any] | None,
    previous_tags: Sequence[str],
    next_tags: Sequence[str],
    username: str,
    timestamp: datetime,
) -> dict[str, dict[str, Any]]:
    """Who added each of ``next_tags`` and when: a tag the review held keeps its entry, which
    every save records; a tag it adds is this save's."""
    previous = set(_normalize_tags(previous_tags))
    merged: dict[str, dict[str, Any]] = {}
    for tag in _normalize_tags(next_tags):
        if tag in previous:
            kept = (existing_metadata or {})[tag]
            merged[tag] = {"updated_by": kept.get("updated_by"), "updated_at": kept.get("updated_at")}
        else:
            merged[tag] = {
                "updated_by": username,
                "updated_at": timestamp,
            }
    return merged


def _note_authorship(
    *,
    existing: Mapping[str, Any] | None,
    note: str | None,
    username: str,
    timestamp: datetime,
) -> dict[str, Any]:
    """Who wrote the review's ``note`` and when: a note the review held as it is keeps its
    author, a note the save writes or changes is this save's, and no note has none (the
    tables' ``*_note_author_check``)."""
    if note is None:
        return {"note_updated_by": None, "note_updated_at": None}
    if existing is not None and existing.get("note") == note:
        return {"note_updated_by": existing["note_updated_by"], "note_updated_at": existing["note_updated_at"]}
    return {"note_updated_by": username, "note_updated_at": timestamp}


def _classification_held(review: Mapping[str, Any], scoring_columns: tuple[str, str]) -> tuple[Any, ...] | None:
    """What a review holds as its classification: the class it shows, its scoring with the
    evidence that froze, and its condition. None: neither a class nor a scoring."""
    shown = review_class_label(review["classification"], review["tags"])
    scoring, evidence = (review[column] for column in scoring_columns)
    return (shown, scoring, evidence, review["classified_for"]) if shown or scoring else None


def classification_authorship(
    *,
    existing: Mapping[str, Any] | None,
    saved: Mapping[str, Any],
    scoring_columns: tuple[str, str],
    username: str,
    timestamp: datetime,
) -> dict[str, Any]:
    """Who classified the variant last, and when, for the review ``saved`` replaces ``existing``
    with: this save when it changes the class, the scoring or the condition, or scores the
    variant again (which freezes its evidence anew); else, for a note, another tag or a pair, who
    did before. ``scoring_columns``: the scoring's column and that of the evidence it froze."""
    held = _classification_held(saved, scoring_columns)
    if held is None:
        return {"classified_by": None, "classified_at": None}
    if existing is not None and _classification_held(existing, scoring_columns) == held:
        return {"classified_by": existing["classified_by"], "classified_at": existing["classified_at"]}
    return {"classified_by": username, "classified_at": timestamp}
