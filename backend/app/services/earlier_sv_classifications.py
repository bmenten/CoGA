"""How CoGA's other reviews classify the structural variant a family's page shows
(``earlier_classifications``, whose rules on families, classes and signed versions hold here).

Two families' calls of one SV seldom share their breakpoints, so the other reviews of an SV are
those of the SVs the "In CoGA" count finds the same (``sv_cohort_recurrence``): of one kind,
overlapping by 80 %, or for an insertion or breakend within 1 kb, and carried by a sample that
is no embryo. Each is served with the place of its own family's call.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import EarlierClassificationsOut, EarlierSvCallOut
from .acmg_points import CLASS_LABELS
from .clickhouse_family_shared import _execute_clickhouse
from .earlier_classifications import (
    OTHER_REVIEW_COLUMNS,
    OtherReview,
    newest_first,
    other_review,
    other_reviews_from,
    other_reviews_params,
    served_classifications,
)
from .family_metadata_context import FamilyMetadataContext
from .review_pg_utils import _deserialize_cnv_acmg
from .sv_cohort_recurrence import reviewed_structural_variants, uncounted_carriers

_OTHER_REVIEWS_FROM = other_reviews_from("structural_variant_reviews")
# The SVs that another review gives a class, by its text or a class tag.
_CLASSED_VARIANTS = text(
    f"""
    SELECT DISTINCT r.family_id::text, r.variant_id
    {_OTHER_REVIEWS_FROM}
      AND (r.classification IS NOT NULL OR jsonb_exists_any(r.tags, CAST(:class_tags AS text[])))
    """
)
_OTHER_REVIEWS = text(
    f"""
    SELECT {OTHER_REVIEW_COLUMNS}, r.cnv_acmg, r.cnv_point_total AS point_total,
           r.cnv_evidence_snapshot->>'captured_at' AS captured_at
    {_OTHER_REVIEWS_FROM}
      AND (r.family_id, r.variant_id) IN (
          SELECT * FROM unnest(CAST(:families AS uuid[]), CAST(:variant_ids AS text[]))
      )
    """
)


async def _same_svs(
    session: AsyncSession, context: FamilyMetadataContext, variant_ids: list[str]
) -> dict[tuple[str, str], dict[str, EarlierSvCallOut]]:
    """The SVs other reviews class that are one of ``variant_ids``: by the other family and its
    variant ID, the variants of this family it is, each with where the other's call lies."""
    if context.assembly_id is None or not context.assembly_name or not variant_ids:
        return {}
    classed = await session.execute(
        _CLASSED_VARIANTS, {**other_reviews_params(context), "class_tags": list(CLASS_LABELS)}
    )
    reviewed = [(family, variant_id) for family, variant_id in classed.all()]
    if not reviewed:
        return {}
    params: dict[str, Any] = {"family_guid": context.family_uuid, "sv_reviewed_here": tuple(variant_ids)}
    query = reviewed_structural_variants(
        context.assembly_name,
        ["e.family_guid = %(family_guid)s", "e.sign = 1", "e.variantId IN %(sv_reviewed_here)s"],
        reviewed=reviewed,
        uncounted=await uncounted_carriers(session),
        params=params,
    )
    same: dict[tuple[str, str], dict[str, EarlierSvCallOut]] = defaultdict(dict)
    for variant_id, family, other_id, kind, chrom, first, last in await _execute_clickhouse(query, params):
        same[family, other_id][variant_id] = EarlierSvCallOut(type=kind, chr=chrom, start=first, end=last)
    return dict(same)


async def other_structural_variant_reviews(
    session: AsyncSession, *, context: FamilyMetadataContext, variant_ids: Iterable[str]
) -> dict[str, list[OtherReview]]:
    """:class:`earlier_classifications.ReadOtherReviews` of structural variants."""
    same = await _same_svs(session, context, list(dict.fromkeys(variant_ids)))
    if not same:
        return {}
    rows = await session.execute(
        _OTHER_REVIEWS,
        {
            **other_reviews_params(context),
            "families": [family for family, _variant_id in same],
            "variant_ids": [variant_id for _family, variant_id in same],
        },
    )
    found: dict[str, list[OtherReview]] = defaultdict(list)
    for row in rows.mappings().all():
        scoring = _deserialize_cnv_acmg(row["cnv_acmg"])
        accepted = [criterion for criterion in scoring.criteria if criterion.accepted] if scoring else []
        for variant_id, call in same[row["family_uuid"], row["variant_id"]].items():
            review = other_review(dict(row), cnv_criteria=accepted, sv_call=call)
            if review is not None:
                found[variant_id].append(review)
    return newest_first(found)


async def earlier_structural_variant_classifications(
    session: AsyncSession, *, context: FamilyMetadataContext, variant_ids: Iterable[str]
) -> dict[str, EarlierClassificationsOut]:
    """By variant ID, how CoGA's other reviews classify each of the SVs ``variant_ids``; an SV
    none of them classifies is left out."""
    found = await other_structural_variant_reviews(session, context=context, variant_ids=variant_ids)
    return await served_classifications(session, found, section="reported_structural_variants")
