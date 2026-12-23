"""The re-analysis signal after sign-out (the ClinVar design's phase 3, §6.7; the owner's decision
B10): a read-only list, per project, of the signed analyses one of whose small variants CoGA's
current ClinVar release classifies otherwise than it was frozen.

Each family analysis is read in its latest signed version (``report_signouts``, the newest
version of each ``analysis_type``), and each of its variants at the ClinVar (CoGA) value that
version saw: the value its drift section names where the classification had drifted or been
noted at sign-out (``clinvar_coga_to``), else the one frozen with the classification. The
variants are:

- those its record reports (their ``evidence_snapshot``);
- those the analysis's review classifies and the record does not report: the review the
  analysis reads (its own, else the shared one, ``effective_reviews``, as the drift check picks
  it), where it holds an ACMG classification frozen before the sign-out. A classification made
  or changed after the sign-out is not the signed version's: the next sign-out checks it.

A variant is listed when an ALT's classification differs, read as the drift check reads it
(``clinvar_coga_move``: by its terms; one where there was none, or none where there was one,
included). Another review status or other stars of the same classification is not a
reclassification. CoGA changes nothing of the analysis: a signed version never changes,
and a re-analysis is a new one. Who follows the list up, and how, is the laboratory's procedure;
no mail goes out.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import ClinvarCogaOut, ClinvarReanalysisItemOut, ClinvarReanalysisOut
from .access_control import CurrentUser
from .classification_drift_service import clinvar_coga_move
from .clinvar_coga import Locus, clinvar_coga_read, clinvar_coga_values, locus_of_variant_id
from .review_pg_utils import review_class_label
from .signed_analyses import (
    SignedAnalysis,
    classified_variant_reviews,
    latest_signed_analyses,
    require_visible_project,
)


@dataclass(frozen=True, slots=True)
class _Frozen:
    """A variant of a signed analysis, with its class and its ClinVar (CoGA) as frozen."""

    signed: SignedAnalysis
    variant_id: str
    reported: bool
    classification: str | None
    clinvar_coga: list[ClinvarCogaOut]


def _reported(signed: SignedAnalysis) -> list[_Frozen]:
    """The variants the signed record reports, each with its ClinVar (CoGA) as the signed
    version saw it; a variant with no evidence frozen has none to compare, and is left out."""
    frozen: list[_Frozen] = []
    for entry in signed.reported_variants:
        if entry.evidence_snapshot is None:
            continue
        frozen.append(
            _Frozen(
                signed=signed,
                variant_id=entry.variant_id,
                reported=True,
                classification=entry.class_shown,
                clinvar_coga=signed.seen(entry.variant_id, entry.evidence_snapshot.clinvar_coga),
            )
        )
    return frozen


def _classified(signed: SignedAnalysis, reviews: Mapping[str, Mapping[str, Any]]) -> list[_Frozen]:
    """The variants the analysis's ``reviews`` classify (``classified_variant_reviews``) and its
    record does not report, each with its ClinVar (CoGA) as the signed version saw it; a
    classification frozen after the sign-out is not the signed version's."""
    reported = {entry.variant_id for entry in signed.reported_variants}
    return [
        _Frozen(
            signed=signed,
            variant_id=variant_id,
            reported=False,
            classification=review_class_label(review["classification"], review["tags"]),
            clinvar_coga=signed.seen(
                variant_id, [ClinvarCogaOut.model_validate(entry) for entry in review["snapshot_clinvar_coga"] or []]
            ),
        )
        for variant_id, review in sorted(reviews.items())
        if variant_id not in reported
        and datetime.fromisoformat(str(review["snapshot_captured_at"])) <= signed.signed_out_at
    ]


async def clinvar_reanalysis_list(session: AsyncSession, *, project_id: str, user: CurrentUser) -> ClinvarReanalysisOut:
    """The project's signed analyses with a variant CoGA's current ClinVar release classifies
    otherwise than it was frozen; 404 for a project outside the caller's, as for an unknown one."""
    project = await require_visible_project(session, project_id, user)
    signed = await latest_signed_analyses(session, project)
    reviews = await classified_variant_reviews(session, signed)
    frozen = [
        variant for item in signed for variant in (*_reported(item), *_classified(item, reviews[item.key]))
    ]
    by_assembly: dict[str, list[tuple[_Frozen, Locus]]] = defaultdict(list)
    for variant in frozen:
        locus = locus_of_variant_id(variant.variant_id)
        if variant.signed.assembly and locus is not None:
            by_assembly[variant.signed.assembly].append((variant, locus))
    releases: dict[str, date | None] = {}
    items: list[ClinvarReanalysisItemOut] = []
    for assembly, pairs in sorted(by_assembly.items()):
        read = await clinvar_coga_read(session, assembly)
        releases[assembly] = read.release
        if read.release is None:
            continue
        now = await clinvar_coga_values(read, [locus for _variant, locus in pairs])
        for (variant, _locus), values in zip(pairs, now):
            # Compared as the drift check compares them: each ALT's value as JSON.
            frozen_values = [value.model_dump(mode="json") for value in variant.clinvar_coga]
            current = [value.model_dump(mode="json") for value in values]
            if clinvar_coga_move(frozen_values, current) != "classification":
                continue
            items.append(
                ClinvarReanalysisItemOut(
                    family_id=variant.signed.family_identifier,
                    analysis=variant.signed.analysis,
                    version=variant.signed.version,
                    signed_out_at=variant.signed.signed_out_at,
                    report_code=variant.signed.report_code,
                    variant_id=variant.variant_id,
                    reported=variant.reported,
                    classification=variant.classification,
                    clinvar_coga_frozen=variant.clinvar_coga,
                    clinvar_coga_now=values,
                )
            )
    items.sort(key=lambda item: (item.family_id, item.analysis or "", not item.reported, item.variant_id))
    return ClinvarReanalysisOut(project_id=project, releases=releases, items=items)
