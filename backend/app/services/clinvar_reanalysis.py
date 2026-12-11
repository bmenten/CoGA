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
reclassification (B5). CoGA changes nothing of the analysis: a signed version never changes,
and a re-analysis is a new one. Who follows the list up, and how, is the laboratory's procedure;
no mail goes out.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import require_uuid
from ..schemas import ClinvarCogaOut, ClinvarReanalysisItemOut, ClinvarReanalysisOut
from .access_control import CurrentUser, RecordNotVisible, user_can_access_metadata_projects
from .analysis_reviews import effective_reviews
from .analysis_scope import AnalysisScope
from .classification_drift_service import clinvar_coga_move
from .clinvar_coga import Locus, clinvar_coga_read, clinvar_coga_values, locus_of_variant_id
from .family_analysis_types import family_analyses
from ..schemas.signed_record import (
    SnapshotClassificationDrift,
    SnapshotReportedVariant,
)
from .report_code import report_code
from .review_pg_utils import review_class_label

@dataclass(frozen=True, slots=True)
class _Signed:
    """A family analysis's latest signed version: what the list reads of it."""

    family_uuid: str
    family_identifier: str
    analysis: str | None
    version: int
    signed_out_at: datetime
    report_code: str
    assembly: str | None
    reported_variants: list[SnapshotReportedVariant]
    # Each variant's ClinVar (CoGA) at sign-out where the drift section names it: a
    # classification that had drifted or been noted then.
    at_signout: Mapping[str, list[ClinvarCogaOut]]

    def seen(self, variant_id: str, frozen: list[ClinvarCogaOut]) -> list[ClinvarCogaOut]:
        """A variant's ClinVar (CoGA) as this signed version saw it, its value ``frozen`` with
        the classification unless the drift section names another."""
        return self.at_signout.get(variant_id, frozen)


@dataclass(frozen=True, slots=True)
class _Frozen:
    """A variant of a signed analysis, with its class and its ClinVar (CoGA) as frozen."""

    signed: _Signed
    variant_id: str
    reported: bool
    classification: str | None
    clinvar_coga: list[ClinvarCogaOut]


async def _require_project(session: AsyncSession, project_id: str, user: CurrentUser) -> str:
    project = require_uuid(project_id, "Project not found", status_code=404)
    known = (
        await session.execute(
            text("SELECT EXISTS (SELECT 1 FROM projects WHERE id = CAST(:project AS uuid))"), {"project": project}
        )
    ).scalar_one()
    if not known or not user_can_access_metadata_projects([project], user):
        raise RecordNotVisible("project", "Project not found")
    return project


async def _latest_signed(session: AsyncSession, project: str) -> list[_Signed]:
    """Each family analysis of the project in its latest signed version."""
    rows = (
        await session.execute(
            text(
                """
                WITH latest AS (
                    SELECT DISTINCT ON (r.family_id, r.snapshot->>'analysis_type')
                           r.id, r.snapshot->>'analysis_type' AS analysis
                    FROM report_signouts r
                    JOIN family_projects fp ON fp.family_id = r.family_id
                    WHERE fp.project_id = CAST(:project AS uuid)
                    ORDER BY r.family_id, r.snapshot->>'analysis_type', r.version DESC
                )
                SELECT r.family_id::text AS family_uuid, r.family_identifier, r.version,
                       r.signed_out_at, r.content_hash, latest.analysis,
                       r.snapshot->>'assembly' AS assembly,
                       r.snapshot->'reported_variants' AS reported_variants,
                       r.snapshot->'drift'->'drifted' AS drifted
                FROM latest
                JOIN report_signouts r ON r.id = latest.id
                """
            ),
            {"project": project},
        )
    ).mappings().all()
    signed: list[_Signed] = []
    for row in rows:
        code = report_code(row["family_identifier"], row["version"], row["content_hash"])
        assert code is not None  # every sign-out is made with its code (sign_out_report)
        signed.append(
            _Signed(
                family_uuid=str(row["family_uuid"]),
                family_identifier=str(row["family_identifier"]),
                analysis=row["analysis"],
                version=int(row["version"]),
                signed_out_at=row["signed_out_at"],
                report_code=code,
                assembly=row["assembly"],
                # The record's entries, as the signed record holds them.
                reported_variants=[SnapshotReportedVariant.model_validate(entry) for entry in row["reported_variants"]],
                at_signout={
                    entry.variant_id: entry.clinvar_coga_to
                    for entry in (SnapshotClassificationDrift.model_validate(item) for item in row["drifted"])
                    if entry.clinvar_coga_to is not None
                },
            )
        )
    return signed


def _reported(signed: _Signed) -> list[_Frozen]:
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


async def _classified(session: AsyncSession, signed: Sequence[_Signed]) -> list[_Frozen]:
    """The variants each signed analysis's reviews classify and its record does not report, each
    with its ClinVar (CoGA) as the signed version saw it. Each variant's review is the one the
    analysis reads, picked among all its reviews as the drift check picks it; one without an
    ACMG classification, or with one frozen after the sign-out, is not the signed version's."""
    families = sorted({item.family_uuid for item in signed})
    if not families:
        return []
    rows = (
        await session.execute(
            text(
                """
                SELECT r.family_id::text AS family_uuid, r.analysis, r.variant_id, r.classification,
                       r.tags,
                       r.acmg_evidence_snapshot->>'captured_at' AS snapshot_captured_at,
                       r.acmg_evidence_snapshot->'clinvar_coga' AS snapshot_clinvar_coga,
                       r.updated_at
                FROM small_variant_reviews r
                WHERE r.family_id = ANY(CAST(:families AS uuid[]))
                  AND (r.family_id, r.variant_id) IN (
                      SELECT s.family_id, s.variant_id
                      FROM small_variant_reviews s
                      WHERE s.family_id = ANY(CAST(:families AS uuid[]))
                        AND s.acmg_evidence_snapshot IS NOT NULL
                  )
                """
            ),
            {"families": families},
        )
    ).mappings().all()
    metadata: dict[str, Any] = dict(
        (
            await session.execute(
                text("SELECT id::text, metadata FROM families WHERE id = ANY(CAST(:families AS uuid[]))"),
                {"families": families},
            )
        ).all()
    )
    by_family: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_family[str(row["family_uuid"])].append(dict(row))
    frozen: list[_Frozen] = []
    for item in signed:
        reviews = by_family.get(item.family_uuid, [])
        if not reviews:
            continue
        reported = {entry.variant_id for entry in item.reported_variants}
        scope = AnalysisScope(analysis=item.analysis, held=family_analyses(metadata[item.family_uuid]))
        for variant_id, review in sorted(effective_reviews(reviews, scope).items()):
            captured_at = review.get("snapshot_captured_at")
            if variant_id in reported or not captured_at:
                continue
            if datetime.fromisoformat(str(captured_at)) > item.signed_out_at:
                continue
            raw_clinvar = review.get("snapshot_clinvar_coga") or []
            clinvar_coga = [ClinvarCogaOut.model_validate(entry) for entry in raw_clinvar]
            frozen.append(
                _Frozen(
                    signed=item,
                    variant_id=variant_id,
                    reported=False,
                    classification=review_class_label(review["classification"], review["tags"]),
                    clinvar_coga=item.seen(variant_id, clinvar_coga),
                )
            )
    return frozen


async def clinvar_reanalysis_list(session: AsyncSession, *, project_id: str, user: CurrentUser) -> ClinvarReanalysisOut:
    """The project's signed analyses with a variant CoGA's current ClinVar release classifies
    otherwise than it was frozen; 404 for a project outside the caller's, as for an unknown one."""
    project = await _require_project(session, project_id, user)
    signed = await _latest_signed(session, project)
    frozen = [variant for item in signed for variant in _reported(item)] + await _classified(session, signed)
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
