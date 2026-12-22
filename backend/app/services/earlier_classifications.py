"""How CoGA's other reviews classify the variant a family's page shows.

A review is one family's, in one of its analyses (``analysis_reviews``), so two families can
hold two classes of one variant and neither page would say so. Each variant is served with the
classes the other reviews give it: other families', and this family's in its other analyses.
Nothing is taken over from them: the page shows them, and the ACMG dialog offers the criteria
that are about the variant itself, for the analyst to confirm.

* Only the families the reader may open, on the page's assembly
  (``FamilyMetadataContext.user_project_ids``): of any other nothing is said, not even that
  there is one. And only patient families: a class given in a control, an EQA or a training
  family is no experience with patients (``family_purpose``).
* The same small variant is the same alleles in their minimal form (``record_alleles``),
  however each VCF writes them. The same structural variant is the one the "In CoGA" count
  finds (``earlier_sv_classifications``).
* The class is the one the review shows (``review_class_label``), its own and not its
  compound-het pair's, which is the family's. A review with none says nothing.
* A class is *signed* when the latest signed version of the review's analysis reports the
  variant with it (:class:`SignedClassificationOut`); any other can still change.

A save that gives a review another class than one of the other reviews is never refused; the
clinical audit trail keeps that it differs, and the reviewer's reason (``class_difference``).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Awaitable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal, Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import (
    EarlierClassCountOut,
    EarlierClassificationOut,
    EarlierClassificationsOut,
    SignedClassificationOut,
)
from .acmg_points import CLASS_LABELS
from .analysis_reviews import review_in_effect_sql
from .analysis_scope import NO_ANALYSIS
from .clickhouse_variant_ids import record_alleles
from .clinical_audit_service import ClassDifference
from .family_metadata_context import FamilyMetadataContext
from .family_purpose import COUNTED_FAMILY
from .review_pg_utils import review_class_label, stored_classified_for
from .small_variant_review_acmg import _deserialize_acmg

# How many of a variant's other reviews are listed; the class counts hold them all.
LISTED_REVIEWS = 10

# The section of a signed record that reports the variants.
_ReportedSection = Literal["reported_variants", "reported_structural_variants"]

_CLASS_ORDER = {label: rank for rank, label in enumerate(CLASS_LABELS.values())}
_CLASS_TAGS = {label: tag for tag, label in CLASS_LABELS.items()}


@dataclass(frozen=True, slots=True)
class OtherReview:
    """A review the page does not read that classifies the variant."""

    family_uuid: str
    # The variant as the other review names it, which its signed record names too.
    variant_id: str
    analysis: str
    out: EarlierClassificationOut


class ReadOtherReviews(Protocol):
    """Reads, by variant ID, the other reviews that classify each of ``variant_ids``, the newest
    class first; a variant with none is left out."""

    def __call__(
        self, session: AsyncSession, *, context: FamilyMetadataContext, variant_ids: Iterable[str]
    ) -> Awaitable[dict[str, list[OtherReview]]]: ...


# What :func:`other_review` reads of the rows ``other_reviews_from`` gives, beside the class's
# points (``point_total``) and the time its evidence was frozen (``captured_at``).
OTHER_REVIEW_COLUMNS = """r.id::text AS review_id, r.family_id::text AS family_uuid, f.family_id,
    project.id AS project_id, r.analysis, r.variant_id, r.classification, r.tags, r.tag_metadata,
    r.note, r.classified_for, r.updated_at"""


def other_reviews_from(table: str) -> str:
    """The reviews ``r`` of ``table`` another page than this one reads: in effect in an analysis
    of their family ``f``, which one of the reader's projects on the assembly holds
    (``project``), and not in the page's own scope. Binds ``other_reviews_params``."""
    return f"""
    FROM {table} r
    JOIN families f ON f.id = r.family_id
    JOIN LATERAL (
        SELECT p.id::text AS id
        FROM family_projects fp
        JOIN projects p ON p.id = fp.project_id
        WHERE fp.family_id = r.family_id
          AND p.assembly_id = CAST(:assembly_id AS uuid)
          AND (CAST(:projects AS uuid[]) IS NULL OR p.id = ANY(CAST(:projects AS uuid[])))
        ORDER BY p.id
        LIMIT 1
    ) AS project ON TRUE
    WHERE (
          (r.family_id <> CAST(:family_id AS uuid) AND {COUNTED_FAMILY})
          OR (r.analysis = ANY(CAST(:held AS text[])) AND r.analysis <> :own_analysis)
      )
      AND {review_in_effect_sql("r", table)}
    """


def other_reviews_params(context: FamilyMetadataContext) -> dict[str, Any]:
    projects = context.user_project_ids
    return {
        "assembly_id": context.assembly_id,
        "projects": None if projects is None else sorted(projects),
        "family_id": context.family_uuid,
        "held": sorted(context.scope.held),
        "own_analysis": context.scope.review_analysis,
    }


_OTHER_SMALL_VARIANT_REVIEWS = text(
    f"""
    SELECT {OTHER_REVIEW_COLUMNS}, r.alleles, r.acmg, r.acmg_point_total AS point_total,
           r.acmg_evidence_snapshot->>'captured_at' AS captured_at
    {other_reviews_from("small_variant_reviews")}
      AND r.alleles = ANY(CAST(:alleles AS text[]))
    """
)

# What the latest signed version of each analysis of the families reports of the variants.
_SIGNED_CLASSES = text(
    """
    WITH latest AS (
        SELECT DISTINCT ON (family_id, snapshot->>'analysis_type') id
        FROM report_signouts
        WHERE family_id = ANY(CAST(:families AS uuid[]))
        ORDER BY family_id, snapshot->>'analysis_type', version DESC
    )
    SELECT s.family_id::text AS family_uuid, COALESCE(s.snapshot->>'analysis_type', '') AS analysis,
           s.version, s.signed_out_at, reported.entry->>'variant_id' AS variant_id,
           reported.entry->>'class_shown' AS classification
    FROM latest
    JOIN report_signouts s ON s.id = latest.id
    CROSS JOIN LATERAL jsonb_array_elements(s.snapshot->CAST(:section AS text)) AS reported(entry)
    WHERE reported.entry->>'variant_id' = ANY(CAST(:variant_ids AS text[]))
    ORDER BY s.signed_out_at
    """
)


def _classified_at(row: Mapping[str, Any], label: str) -> datetime:
    """When the review was given the class it shows: the last of its ACMG classification and its
    class tag, each of which a save of the class stamps; else its last save."""
    tag = (row["tag_metadata"] or {}).get(_CLASS_TAGS.get(label, ""), {})
    stamps = [datetime.fromisoformat(str(stamp)) for stamp in (row["captured_at"], tag.get("updated_at")) if stamp]
    return max((stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc) for stamp in stamps), default=row["updated_at"])


def other_review(row: Mapping[str, Any], **shown: Any) -> OtherReview | None:
    """The review of a row of ``OTHER_REVIEW_COLUMNS``, with what its type of variant shows
    beside its class (``shown``); None for a review with no class."""
    label = review_class_label(row["classification"], row["tags"])
    if label is None:
        return None
    return OtherReview(
        family_uuid=row["family_uuid"],
        variant_id=row["variant_id"],
        analysis=row["analysis"],
        out=EarlierClassificationOut(
            id=row["review_id"],
            family_id=row["family_id"],
            project_id=row["project_id"],
            analysis=row["analysis"] or None,
            classification=label,
            classified_for=stored_classified_for(row),
            classified_at=_classified_at(row, label),
            point_total=row["point_total"],
            note=row["note"],
            **shown,
        ),
    )


def newest_first(found: Mapping[str, list[OtherReview]]) -> dict[str, list[OtherReview]]:
    return {
        variant_id: sorted(reviews, key=lambda review: (review.out.classified_at, review.out.id), reverse=True)
        for variant_id, reviews in found.items()
    }


async def other_small_variant_reviews(
    session: AsyncSession, *, context: FamilyMetadataContext, variant_ids: Iterable[str]
) -> dict[str, list[OtherReview]]:
    """:class:`ReadOtherReviews` of small variants, mtDNA's included."""
    ids_of: dict[str, list[str]] = defaultdict(list)
    for variant_id in dict.fromkeys(variant_ids):
        ids_of[record_alleles(variant_id)].append(variant_id)
    if not ids_of or context.assembly_id is None:
        return {}
    rows = await session.execute(
        _OTHER_SMALL_VARIANT_REVIEWS, {**other_reviews_params(context), "alleles": list(ids_of)}
    )
    found: dict[str, list[OtherReview]] = defaultdict(list)
    for row in rows.mappings().all():
        acmg = _deserialize_acmg(row["acmg"])
        review = other_review(
            dict(row), criteria=[criterion for criterion in acmg.criteria if criterion.accepted] if acmg else []
        )
        if review is not None:
            for variant_id in ids_of[row["alleles"]]:
                found[variant_id].append(review)
    return newest_first(found)


def _listed(reviews: Sequence[OtherReview]) -> list[OtherReview]:
    """The reviews of a variant (the newest first) that are listed: the newest of each class,
    then the newest of the rest, in their order."""
    newest = {review.out.classification: review for review in reversed(reviews)}
    of_each_class = {review.out.id for review in newest.values()}
    rest = [review.out.id for review in reviews if review.out.id not in of_each_class]
    kept = of_each_class | set(rest[: max(0, LISTED_REVIEWS - len(of_each_class))])
    return [review for review in reviews if review.out.id in kept]


async def _with_signed_class(
    session: AsyncSession, listed: Mapping[str, Sequence[OtherReview]], section: _ReportedSection
) -> None:
    """Give each listed review the class the latest signed version of its analysis reports in
    ``section``. A review stored under no analysis is each one's of its family: the version signed last."""
    reviews = {review.out.id: review for listing in listed.values() for review in listing}
    rows = await session.execute(
        _SIGNED_CLASSES,
        {
            "families": sorted({review.family_uuid for review in reviews.values()}),
            "variant_ids": sorted({review.variant_id for review in reviews.values()}),
            "section": section,
        },
    )
    signed: dict[tuple[str, str, str], SignedClassificationOut] = {}
    for row in rows.mappings().all():
        version = SignedClassificationOut(
            version=row["version"], signed_out_at=row["signed_out_at"], classification=row["classification"]
        )
        for analysis in (row["analysis"], NO_ANALYSIS):
            signed[row["family_uuid"], analysis, row["variant_id"]] = version
    for review in reviews.values():
        review.out.signed = signed.get((review.family_uuid, review.analysis, review.variant_id))


async def served_classifications(
    session: AsyncSession, found: Mapping[str, Sequence[OtherReview]], *, section: _ReportedSection
) -> dict[str, EarlierClassificationsOut]:
    """The other reviews ``found`` of each variant as its card and the classification dialogs
    show them, each listed one with what the signed records hold of it in ``section``."""
    if not found:
        return {}
    listed = {variant_id: _listed(reviews) for variant_id, reviews in found.items()}
    await _with_signed_class(session, listed, section)
    return {
        variant_id: EarlierClassificationsOut(
            classes=[
                EarlierClassCountOut(classification=label, reviews=count)
                for label, count in sorted(
                    Counter(review.out.classification for review in reviews).items(),
                    key=lambda item: (_CLASS_ORDER.get(item[0], len(_CLASS_ORDER)), item[0]),
                )
            ],
            reviews=[review.out for review in listed[variant_id]],
        )
        for variant_id, reviews in found.items()
    }


async def earlier_small_variant_classifications(
    session: AsyncSession, *, context: FamilyMetadataContext, variant_ids: Iterable[str]
) -> dict[str, EarlierClassificationsOut]:
    """By variant ID, how CoGA's other reviews classify each of ``variant_ids``; a variant none
    of them classifies is left out."""
    found = await other_small_variant_reviews(session, context=context, variant_ids=variant_ids)
    return await served_classifications(session, found, section="reported_variants")


async def class_difference(
    read_others: ReadOtherReviews,
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    variant_id: str,
    before: str | None,
    shown: str | None,
    reason: str | None,
) -> ClassDifference | None:
    """What the clinical audit trail keeps of a save that changes the class a review shows from
    ``before`` to ``shown``: the other reviews of the variant that show another class
    (``read_others``), and the reviewer's reason. None when they all show the same, and for a
    save that gives no class or keeps the one the review had."""
    if shown is None or shown == before:
        return None
    others = await read_others(session, context=context, variant_ids=[variant_id])
    differing = tuple(review.out.id for review in others.get(variant_id, []) if review.out.classification != shown)
    return ClassDifference(differing, (reason or "").strip() or None) if differing else None
