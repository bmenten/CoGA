"""A project's signed analyses, each in its latest signed version, for the re-analysis lists after
sign-out (``clinvar_reanalysis``, ``clinvar_new_pathogenic``): what the record froze, and the
reviews the analysis reads now. Read only: a signed version never changes, and a re-analysis is
a new one."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from pydantic import TypeAdapter
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import require_uuid
from ..schemas import ClinvarCogaOut
from ..schemas.signed_record import (
    SnapshotClassificationDrift,
    SnapshotClinvarRelease,
    SnapshotGenePanels,
    SnapshotMembers,
    SnapshotReportedVariant,
    Unavailable,
)
from .access_control import CurrentUser, RecordNotVisible, user_can_access_metadata_projects
from .analysis_reviews import effective_reviews
from .analysis_scope import AnalysisScope, analysis_scope
from .family_analysis_types import family_analyses
from .family_purpose import COUNTED_FAMILY
from .report_code import report_code

_CLINVAR_RELEASE: TypeAdapter[SnapshotClinvarRelease | Unavailable | None] = TypeAdapter(
    SnapshotClinvarRelease | Unavailable | None
)
_MEMBERS: TypeAdapter[SnapshotMembers | Unavailable] = TypeAdapter(SnapshotMembers | Unavailable)
_GENE_PANELS: TypeAdapter[SnapshotGenePanels | Unavailable] = TypeAdapter(SnapshotGenePanels | Unavailable)


@dataclass(frozen=True, slots=True)
class SignedAnalysis:
    """A family analysis's latest signed version: what the re-analysis lists read of it."""

    family_uuid: str
    family_identifier: str
    family_metadata: Mapping[str, Any]
    analysis: str | None
    version: int
    signed_out_at: datetime
    report_code: str
    assembly: str | None
    reported_variants: list[SnapshotReportedVariant]
    # Each variant's ClinVar (CoGA) at sign-out where the drift section names it: a
    # classification that had drifted or been noted then.
    at_signout: Mapping[str, list[ClinvarCogaOut]]
    # The ClinVar release the version was signed with; None when it read none.
    clinvar_release: date | None
    members: SnapshotMembers | Unavailable
    gene_panels: SnapshotGenePanels | Unavailable

    @property
    def key(self) -> tuple[str, str | None]:
        return self.family_uuid, self.analysis

    @property
    def scope(self) -> AnalysisScope:
        """The analysis's data among those of the family's other analyses."""
        return analysis_scope(self.family_metadata, self.analysis)

    def seen(self, variant_id: str, frozen: list[ClinvarCogaOut]) -> list[ClinvarCogaOut]:
        """A variant's ClinVar (CoGA) as this signed version saw it, its value ``frozen`` with
        the classification unless the drift section names another."""
        return self.at_signout.get(variant_id, frozen)


async def require_visible_project(session: AsyncSession, project_id: str, user: CurrentUser) -> str:
    """The project's UUID; 404 for one outside the caller's, as for an unknown one."""
    project = require_uuid(project_id, "Project not found", status_code=404)
    known = (
        await session.execute(
            text("SELECT EXISTS (SELECT 1 FROM projects WHERE id = CAST(:project AS uuid))"), {"project": project}
        )
    ).scalar_one()
    if not known or not user_can_access_metadata_projects([project], user):
        raise RecordNotVisible("project", "Project not found")
    return project


async def latest_signed_analyses(session: AsyncSession, project: str) -> list[SignedAnalysis]:
    """Each analysis of the project's patient families (``family_purpose``) in its latest signed
    version."""
    rows = (
        await session.execute(
            text(
                f"""
                WITH latest AS (
                    SELECT DISTINCT ON (r.family_id, r.snapshot->>'analysis_type')
                           r.id, r.snapshot->>'analysis_type' AS analysis
                    FROM report_signouts r
                    JOIN family_projects fp ON fp.family_id = r.family_id
                    WHERE fp.project_id = CAST(:project AS uuid)
                    ORDER BY r.family_id, r.snapshot->>'analysis_type', r.version DESC
                )
                SELECT r.family_id::text AS family_uuid, r.family_identifier, f.metadata AS family_metadata,
                       r.version, r.signed_out_at, r.content_hash, latest.analysis,
                       r.snapshot->>'assembly' AS assembly,
                       r.snapshot->'reported_variants' AS reported_variants,
                       r.snapshot->'drift'->'drifted' AS drifted,
                       r.snapshot->'reference_data'->'clinvar_coga' AS clinvar_release,
                       r.snapshot->'members' AS members,
                       r.snapshot->'gene_panels' AS gene_panels
                FROM latest
                JOIN report_signouts r ON r.id = latest.id
                JOIN families f ON f.id = r.family_id
                WHERE {COUNTED_FAMILY}
                """
            ),
            {"project": project},
        )
    ).mappings().all()
    signed: list[SignedAnalysis] = []
    for row in rows:
        code = report_code(row["family_identifier"], row["version"], row["content_hash"])
        assert code is not None  # every sign-out is made with its code (sign_out_report)
        release = _CLINVAR_RELEASE.validate_python(row["clinvar_release"])
        signed.append(
            SignedAnalysis(
                family_uuid=str(row["family_uuid"]),
                family_identifier=str(row["family_identifier"]),
                family_metadata=row["family_metadata"],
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
                clinvar_release=(
                    date.fromisoformat(release.release) if isinstance(release, SnapshotClinvarRelease) else None
                ),
                members=_MEMBERS.validate_python(row["members"]),
                gene_panels=_GENE_PANELS.validate_python(row["gene_panels"]),
            )
        )
    return signed


async def classified_variant_reviews(
    session: AsyncSession, signed: Sequence[SignedAnalysis]
) -> dict[tuple[str, str | None], dict[str, dict[str, Any]]]:
    """Per signed analysis (``SignedAnalysis.key``), each small variant whose review it reads holds
    an ACMG classification now, with that review. The review is the one the analysis reads (its
    own, else the shared one), picked among all the variant's reviews as the drift check picks it,
    so an own review without an ACMG classification hides the shared one."""
    families = sorted({item.family_uuid for item in signed})
    if not families:
        return {}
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
    by_family: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_family[str(row["family_uuid"])].append(dict(row))
    return {
        item.key: {
            variant_id: review
            for variant_id, review in effective_reviews(
                by_family[item.family_uuid],
                AnalysisScope(analysis=item.analysis, held=family_analyses(item.family_metadata)),
            ).items()
            if review["snapshot_captured_at"]
        }
        for item in signed
    }
