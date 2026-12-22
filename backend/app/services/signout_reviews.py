"""The family's reviews a sign-out freezes, read once.

A sign-out reads each kind of review once, before its drift gate is evaluated: the analysis's
small-variant and SV/CNV reviews (``analysis_reviews``: its own, else the shared ones) and the
family's repeat and Paraphase reviews (``finding_review_pg``). The drift gate, the reported
variants and SVs, the reported variants the NIPT section classifies, and the repeat and
Paraphase review keys are all built from these rows, so every review the record freezes is one
the drift gate checked, and every section that rests on a review describes the same reading of
it. A review saved while the sign-out runs is in a later record, never half in this one.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas.reviews import AcmgClassificationPayload, CnvAcmgClassificationPayload
from ..schemas.signed_record import (
    SnapshotCompoundHetPair,
    SnapshotReportedStructuralVariant,
    SnapshotReportedVariant,
    SnapshotSmallVariantEvidence,
    SnapshotStructuralEvidenceSnapshot,
)
from .analysis_reviews import read_scoped_reviews
from .classification_drift_service import SMALL_VARIANT_DRIFT_COLUMNS, STRUCTURAL_DRIFT_COLUMNS
from .clinical_audit_service import compound_het_pair_state
from .family_metadata_context import FamilyMetadataContext
from .finding_review_pg import FindingReviewRows, record_finding_review_rows
from .review_pg_utils import review_class_label, stored_classified_for
from .signed_record_variants import REPORT_TAG

# What the record freezes of a review, beside what its drift check reads.
_SMALL_VARIANT_COLUMNS = (
    f"{SMALL_VARIANT_DRIFT_COLUMNS}, classification, acmg, classified_for, tags, note, "
    "compound_het_group_id, compound_het_partner_variant_ids, compound_het_gene, "
    "compound_het_classification, compound_het_tags, compound_het_note, compound_het_phase_status"
)
_STRUCTURAL_COLUMNS = f"{STRUCTURAL_DRIFT_COLUMNS}, cnv_point_total, cnv_acmg, classified_for, tags, note"


@dataclass(frozen=True, slots=True)
class SignoutReviews:
    """The reviews one sign-out reads (:func:`read_signout_reviews`): the analysis's effective
    small-variant and SV/CNV review of each variant, in variant order, and the family's repeat
    and Paraphase reviews by kind and key (``finding_review_pg.FindingReviewRows``)."""

    small: list[dict[str, Any]]
    structural: list[dict[str, Any]]
    findings: FindingReviewRows


async def read_signout_reviews(
    session: AsyncSession, context: FamilyMetadataContext, finding_kinds: Collection[str]
) -> SignoutReviews:
    """The reviews of the analysis ``context`` is read for (``context.scope``), and the repeat
    and Paraphase reviews of the kinds of finding that are its (``finding_kinds``), each read
    once."""
    return SignoutReviews(
        small=await read_scoped_reviews(
            session,
            table="small_variant_reviews",
            columns=_SMALL_VARIANT_COLUMNS,
            family_uuid=context.family_uuid,
            scope=context.scope,
        ),
        structural=await read_scoped_reviews(
            session,
            table="structural_variant_reviews",
            columns=_STRUCTURAL_COLUMNS,
            family_uuid=context.family_uuid,
            scope=context.scope,
        ),
        findings=await record_finding_review_rows(session, context, finding_kinds),
    )


def _classifier(row: Mapping[str, Any]) -> dict[str, str | None]:
    """Who classified a reported variant last, and when, as the signed record stores every time:
    ISO 8601 text."""
    at = row["classified_at"]
    return {"classified_by": row["classified_by"], "classified_at": at.isoformat() if at is not None else None}


def reported_variants(reviews: Sequence[Mapping[str, Any]]) -> list[SnapshotReportedVariant]:
    """The small variants tagged for the report among ``reviews`` (the analysis's effective
    review of each variant, ``SignoutReviews.small``), each with its review as frozen.

    Each variant's review is the analysis's (``analysis_reviews``): its own review, else the
    shared one, made while the family held no analysis. A review of another analysis is not
    its, whether or not that analysis's callset holds the variant (the owner's decision of
    2026-11-20): the report in the EPD refers 1:1 to one analysis's signed record.

    A variant is reported when its review or its compound-het pair review holds the report
    tag: the rule of the review-tag filter (``list_matching_small_variant_review_ids``), by
    which the live report lists its variants and the NIPT page's *Show reported* lists what a
    sign-out freezes: a tag held on the pair only is frozen among the reported variants,
    their descriptions, and the NIPT section's variants and the recessive fetal risk it
    computes from them.
    The pair review that holds the tag is frozen with the variant (``compound_het``: the
    partner, the gene, the pair's classification, tags and note, and its phase), so the record
    says why a variant is reported whose own tags do not; a variant reported by its own tag
    alone holds none. Each holds its classification text as stored and the class its review
    shows (``class_shown``, :func:`review_pg_utils.review_class_label` over that text and the
    tags, as the family page, the Variant Explorer and the classification filters read it; None
    when the review shows no class: the report says *Not classified*). The ACMG record stays in
    the entry as it was, shown beside the class as the score.
    """
    reported: list[SnapshotReportedVariant] = []
    for row in reviews:
        tags = sorted(row["tags"] or [])
        if REPORT_TAG not in tags and REPORT_TAG not in (row["compound_het_tags"] or []):
            continue
        pair = compound_het_pair_state(row)
        evidence = row["acmg_evidence_snapshot"]
        reported.append(
            SnapshotReportedVariant(
                variant_id=row["variant_id"],
                # The classification text as stored, which the class shown is read from.
                classification=row["classification"],
                acmg_class=row["acmg_class"],
                acmg=AcmgClassificationPayload.model_validate(row["acmg"]) if row["acmg"] is not None else None,
                tags=tags,
                note=row["note"],
                evidence_snapshot=(
                    SnapshotSmallVariantEvidence.model_validate(evidence) if evidence is not None else None
                ),
                compound_het=(
                    SnapshotCompoundHetPair.model_validate(pair)
                    if pair is not None and REPORT_TAG in pair["tags"]
                    else None
                ),
                class_shown=review_class_label(row["classification"], tags),
                classified_for=stored_classified_for(row),
                **_classifier(row),
            )
        )
    return reported


def reported_structural_variants(
    reviews: Sequence[Mapping[str, Any]],
) -> list[SnapshotReportedStructuralVariant]:
    """Structural variants / CNVs tagged for the report among ``reviews`` (the analysis's
    effective review of each SV, ``SignoutReviews.structural``), with their classification and
    the evidence its CNV scoring froze.

    The report page renders these beside the small variants, so the signed record freezes
    them too, each with the class the review shows (``class_shown``), as for the small
    variants.
    """
    reported: list[SnapshotReportedStructuralVariant] = []
    for row in reviews:
        tags = sorted(row["tags"] or [])
        if REPORT_TAG not in tags:
            continue
        evidence = row["cnv_evidence_snapshot"]
        reported.append(
            SnapshotReportedStructuralVariant(
                variant_id=row["variant_id"],
                classification=row["classification"],
                cnv_class=row["cnv_class"],
                cnv_point_total=row["cnv_point_total"],
                cnv_acmg=(
                    CnvAcmgClassificationPayload.model_validate(row["cnv_acmg"]) if row["cnv_acmg"] is not None else None
                ),
                tags=tags,
                note=row["note"],
                evidence_snapshot=(
                    SnapshotStructuralEvidenceSnapshot.model_validate(evidence) if evidence is not None else None
                ),
                class_shown=review_class_label(row["classification"], tags),
                classified_for=stored_classified_for(row),
                **_classifier(row),
            )
        )
    return reported
