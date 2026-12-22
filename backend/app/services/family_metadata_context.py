from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import uuid_list_bindparam, uuid_values
from .stored_values import dict_or_empty
from .clinical_status import is_affected
from .haplotype_phase_correction import FAMILY_METADATA_KEY as PHASE_CORRECTIONS_KEY, corrections_from_metadata
from .analysis_scope import WHOLE_FAMILY_SCOPE, AnalysisScope, analysis_scope
from .family_people import FamilyPeople, family_people
from .metadata_service import get_accessible_family_mapping, get_accessible_sample_mapping
from .access_control import (
    CurrentUser,
    has_superuser_rights,
    user_metadata_project_ids,
    visible_metadata_project_ids,
)


@dataclass(frozen=True, slots=True)
class IndicationLocus:
    """An indication's resolved region of interest, and the members it records a clinical or a
    carrier status for: a relative of unknown degree among them is read there
    (``haplotype_lineage_service.annotate_lineage``)."""

    chrom: str
    start: int
    end: int
    members: frozenset[str]


@dataclass(slots=True)
class FamilyMetadataContext:
    family_uuid: str
    family_id: str
    project_ids: list[str]
    sample_rows: list[dict[str, Any]]
    sample_uuid_to_name: dict[str, str]
    sample_name_to_uuid: dict[str, str]
    affected_sample_names: list[str]
    assembly_id: str | None
    assembly_name: str | None
    relationship_rows: list[dict[str, Any]] = field(default_factory=list)
    # The parents' phase switches the haplotype blocks undid (haplotype_phase_correction).
    phase_corrections: list[dict[str, Any]] = field(default_factory=list)
    # Each of the family's indications whose region of interest resolved, in order
    # (family_indications).
    indication_loci: tuple[IndicationLocus, ...] = ()
    # Which of the family's analyses its variants are read and reviewed for (analysis_scope.py).
    scope: AnalysisScope = WHOLE_FAMILY_SCOPE
    # The family's ``families.metadata``: its analyses and their package records.
    family_metadata: dict[str, Any] = field(default_factory=dict)
    # Every project the user may read, the family's or not (None: all of them): what a reading
    # that names other families is held to (earlier_classifications.py).
    user_project_ids: frozenset[str] | None = frozenset()

    @property
    def people(self) -> FamilyPeople:
        """The people the variant search reads of the analysis ``scope`` names: its members, joined
        by their same-individual links (``family_people``)."""
        return family_people(
            self.sample_rows,
            self.relationship_rows,
            affected=self.affected_sample_names,
            left_out=self.scope.left_out_members,
        )


@dataclass(slots=True)
class SampleMetadataContext:
    sample_uuid: str
    sample_id: str
    family_uuid: str
    family_id: str
    sex: str
    project_ids: list[str]
    assembly_id: str | None
    assembly_name: str | None


def family_sample_contexts(context: FamilyMetadataContext) -> dict[str, SampleMetadataContext]:
    """Each member of the family as a sample's context, by sample ID: the family's projects and
    assembly, the member's own UUID and sex. What a writer of one sample's data (an upload, a
    package import's per-sample dataset) is given."""
    return {
        row["sample_id"]: SampleMetadataContext(
            sample_uuid=row["sample_uuid"],
            sample_id=row["sample_id"],
            family_uuid=context.family_uuid,
            family_id=context.family_id,
            sex=row["sex"],
            project_ids=context.project_ids,
            assembly_id=context.assembly_id,
            assembly_name=context.assembly_name,
        )
        for row in context.sample_rows
    }


async def _resolve_family_assembly(
    session: AsyncSession,
    *,
    family_uuid: str,
    project_id: str | None = None,
    project_ids: list[str] | None = None,
) -> tuple[str | None, str | None]:
    if project_id is None:
        if project_ids is None:
            result = await session.execute(
                text(
                    """
                    SELECT DISTINCT
                        a.id::text AS assembly_id,
                        a.assembly_name
                    FROM family_projects fp
                    JOIN projects p ON p.id = fp.project_id
                    JOIN assemblies a ON a.id = p.assembly_id
                    WHERE fp.family_id = CAST(:family_uuid AS uuid)
                    ORDER BY a.assembly_name
                    """
                ),
                {"family_uuid": family_uuid},
            )
        else:
            if not project_ids:
                return None, None
            result = await session.execute(
                text(
                    """
                    SELECT DISTINCT
                        a.id::text AS assembly_id,
                        a.assembly_name
                    FROM family_projects fp
                    JOIN projects p ON p.id = fp.project_id
                    JOIN assemblies a ON a.id = p.assembly_id
                    WHERE fp.family_id = CAST(:family_uuid AS uuid)
                      AND fp.project_id IN :project_ids
                    ORDER BY a.assembly_name
                    """
                ).bindparams(uuid_list_bindparam("project_ids")),
                {"family_uuid": family_uuid, "project_ids": uuid_values(project_ids)},
            )
    else:
        result = await session.execute(
            text(
                """
                SELECT
                    a.id::text AS assembly_id,
                    a.assembly_name
                FROM projects p
                JOIN assemblies a ON a.id = p.assembly_id
                WHERE p.id = CAST(:project_id AS uuid)
                """
            ),
            {"project_id": project_id},
        )
    rows = [dict(row) for row in result.mappings().all()]
    if not rows:
        # No assembly linked yet (e.g. a family with no imported data): legitimately
        # empty, not an error.
        return None, None
    if len(rows) > 1:
        # The family's visible projects span more than one assembly and no single
        # project was specified. None here would make every variant/track view render
        # empty (200 OK), indistinguishable from "no variants", so the caller
        # disambiguates with a project_id.
        raise HTTPException(
            status_code=400,
            detail="Could not resolve a single assembly for this family; specify a project to disambiguate.",
        )
    return rows[0]["assembly_id"], rows[0]["assembly_name"]


async def fetch_family_relationship_rows(session: AsyncSession, *, family_uuid: str) -> list[dict[str, Any]]:
    """The family's active relationship rows, each with its two members' sample IDs."""
    result = await session.execute(
        text(
            """
            SELECT
                fr.id::text AS id,
                fr.relationship_type,
                sa.sample_id AS sample_id_a,
                sb.sample_id AS sample_id_b,
                fr.role_a,
                fr.role_b,
                fr.source,
                fr.metadata
            FROM family_relationships fr
            JOIN samples sa ON sa.id = fr.sample_id_a
            JOIN samples sb ON sb.id = fr.sample_id_b
            WHERE fr.family_id = CAST(:family_uuid AS uuid)
              AND fr.active
            ORDER BY fr.relationship_type, lower(sa.sample_id), lower(sb.sample_id)
            """
        ),
        {"family_uuid": family_uuid},
    )
    return [dict(row) for row in result.mappings().all()]


async def build_family_metadata_context(
    session: AsyncSession,
    *,
    family_identifier: str,
    user: CurrentUser,
    project_id: str | None = None,
    analysis: str | None = None,
    holding: tuple[str, str] | None = None,
    variant_kind: str = "small_variants",
) -> FamilyMetadataContext:
    """The family ``family_identifier`` as ``user`` may read it. Its ``scope`` is the analysis
    ``analysis`` (one the family holds), or without one the analysis a reading of the family's
    variants of ``variant_kind`` (its small variants, or its structural variants) is about when
    that is unambiguous, or the one that holds ``holding`` (``analysis_scope.analysis_scope``)."""
    family_row = await get_accessible_family_mapping(session, family_identifier, user)
    family_uuid = str(family_row["id"])
    project_ids = visible_metadata_project_ids(family_row.get("project_ids"), user)

    if project_id is not None and project_id not in set(project_ids):
        raise HTTPException(status_code=400, detail="Project is not linked to this family")

    sample_result = await session.execute(
        text(
            """
            SELECT
                s.id::text AS sample_uuid,
                s.sample_id,
                s.sex,
                s.tissue,
                s.metadata AS sample_metadata,
                fm.role,
                fm.clinical_status,
                fm.carrier_status,
                fm.carrier_type,
                fm.carrier_evidence,
                fm.active
            FROM family_members fm
            JOIN samples s ON s.id = fm.sample_id
            WHERE fm.family_id = CAST(:family_uuid AS uuid)
              AND fm.active
            ORDER BY lower(s.sample_id)
            """
        ),
        {"family_uuid": family_uuid},
    )
    sample_rows = [dict(row) for row in sample_result.mappings().all()]
    relationship_rows = await fetch_family_relationship_rows(session, family_uuid=family_uuid)
    sample_uuid_to_name = {row["sample_uuid"]: row["sample_id"] for row in sample_rows}
    sample_name_to_uuid = {row["sample_id"]: row["sample_uuid"] for row in sample_rows}
    affected_sample_names = [
        row["sample_id"]
        for row in sample_rows
        if is_affected(row["clinical_status"])
    ]
    assembly_id, assembly_name = await _resolve_family_assembly(
        session,
        family_uuid=family_uuid,
        project_id=project_id,
        project_ids=None if project_id is not None else project_ids,
    )
    family_metadata = family_row.get("metadata")
    scope = analysis_scope(
        family_metadata if isinstance(family_metadata, dict) else None,
        analysis,
        kind=variant_kind,
        holding=holding,
    )
    return FamilyMetadataContext(
        family_uuid=family_uuid,
        family_id=str(family_row["family_id"]),
        project_ids=project_ids,
        sample_rows=sample_rows,
        relationship_rows=relationship_rows,
        phase_corrections=corrections_from_metadata(
            family_metadata.get(PHASE_CORRECTIONS_KEY) if isinstance(family_metadata, dict) else None
        ),
        indication_loci=tuple(
            IndicationLocus(str(chrom), int(start), int(end), frozenset(str(name) for name in members))
            for chrom, start, end, members in family_row.get("indication_loci") or []
        ),
        sample_uuid_to_name=sample_uuid_to_name,
        sample_name_to_uuid=sample_name_to_uuid,
        affected_sample_names=affected_sample_names,
        assembly_id=assembly_id,
        assembly_name=assembly_name,
        scope=scope,
        family_metadata=family_metadata if isinstance(family_metadata, dict) else {},
        user_project_ids=None if has_superuser_rights(user) else frozenset(user_metadata_project_ids(user)),
    )


_FAMILY_METADATA_SQL = text("SELECT metadata FROM families WHERE id = CAST(:family_uuid AS uuid)")


async def fetch_family_metadata(session: AsyncSession, family_uuid: str) -> dict[str, Any]:
    """Read ``families.metadata`` for ``family_uuid``, returning an empty dict if absent."""
    metadata = (await session.execute(_FAMILY_METADATA_SQL, {"family_uuid": family_uuid})).scalar_one_or_none()
    return dict_or_empty(metadata)


async def build_sample_metadata_context(
    session: AsyncSession,
    *,
    sample_identifier: str,
    user: CurrentUser,
) -> SampleMetadataContext:
    # A sample is seen through its family's projects: the mapping the access check read.
    row = await get_accessible_sample_mapping(session, sample_identifier, user)
    project_ids = visible_metadata_project_ids(row["family_project_ids"], user)
    assembly_id, assembly_name = await _resolve_family_assembly(
        session,
        family_uuid=str(row["family_uuid"]),
        project_id=None if len(project_ids) != 1 else project_ids[0],
        project_ids=None if len(project_ids) == 1 else project_ids,
    )
    return SampleMetadataContext(
        sample_uuid=str(row["id"]),
        sample_id=row["sample_id"],
        family_uuid=str(row["family_uuid"]),
        family_id=row["family_id"],
        sex=row["sex"],
        project_ids=project_ids,
        assembly_id=assembly_id,
        assembly_name=assembly_name,
    )
