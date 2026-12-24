"""Family and sample metadata queries, RBAC visibility lookups, and facade re-exports."""

from __future__ import annotations

import logging
from collections import defaultdict
from typing import Any, Iterable, Literal

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import describe_error
from ..core.sql import require_uuid, uuid_values
from ..schemas import (
    ApiId,
    FamilyMemberOut,
    FamilyOut,
    FamilyPackageSourceChangeOut,
    FamilyRelationshipOut,
    FamilyStatusRef,
    FamilyStructureVersionOut,
    SampleSequencingQcEvaluationOut,
    UserRefOut,
)
from ..schemas.families import AnalysisRequestOut
from .access_control import (
    CurrentUser,
    RecordNotVisible,
    require_change_access,
    unique_strings,
    user_can_access_metadata_projects,
    user_can_change_metadata_projects,
    user_can_sign_out_metadata_projects,
    visible_metadata_project_ids,
)
from .clinical_status import is_affected
from .family_indications import read_family_indications
from .family_package_records import family_package_records
from .family_variant_write_lock import VARIANT_TYPES, lock_family_variant_writes
from .pedigree_text import PedMember, pedigree_text
from .project_metadata_service import (
    _ASSEMBLY_COLUMNS,
    _PROJECT_SELECT,
    _SPECIES_COLUMNS,
    _assembly_out_from_mapping,
    _fetch_project_mapping,
    _project_families_refusal,
    _project_out_from_mapping,
    _project_reader_ids,
    _set_project_user_links,
    _species_out_from_mapping,
    _validate_project_user_ids,
    _validate_species_and_assembly,
    create_assembly_record,
    create_project_record,
    create_species_record,
    delete_project_record,
    fetch_project_mappings,
    get_assembly_mapping,
    get_species_mapping,
    list_assembly_records,
    list_species_records,
    update_project_record,
)
from .requested_panels import carrier_screen_panel, family_requested_panels
from .stored_values import dict_or_empty
from .user_account_service import (
    ARCHIVED_ACTIVATION_DETAIL,
    KEPT_RECORDS_DELETE_DETAIL,
    NOT_WAITING_DELETE_DETAIL,
    READER_PROJECT_NOT_MEMBER_DETAIL,
    _USER_COLUMNS,
    _USER_PROJECT_ACCESS,
    _USER_SIGN_IN_COLUMNS,
    _account_project_access,
    _current_user_from_mapping,
    _fetch_all_user_mappings,
    _fetch_user_mapping_by_email,
    _fetch_user_mapping_by_id,
    _lock_project_memberships,
    _user_read_from_mapping,
    _write_account_project_access,
    create_user_account,
    delete_waiting_user_account,
    end_account_sessions,
    get_auth_user_mapping_by_email,
    get_current_user_by_email,
    get_current_user_by_id,
    get_user_account_mapping,
    list_user_accounts,
    organisation_sign_in_name,
    update_user_account,
)

logger = logging.getLogger(__name__)

__all__ = [
    "ARCHIVED_ACTIVATION_DETAIL",
    "KEPT_RECORDS_DELETE_DETAIL",
    "NOT_WAITING_DELETE_DETAIL",
    "READER_PROJECT_NOT_MEMBER_DETAIL",
    "_ASSEMBLY_COLUMNS",
    "_PROJECT_SELECT",
    "_SPECIES_COLUMNS",
    "_USER_COLUMNS",
    "_USER_PROJECT_ACCESS",
    "_USER_SIGN_IN_COLUMNS",
    "_account_project_access",
    "_assembly_out_from_mapping",
    "_current_user_from_mapping",
    "_fetch_all_user_mappings",
    "_fetch_project_mapping",
    "_fetch_user_mapping_by_email",
    "_fetch_user_mapping_by_id",
    "_lock_project_memberships",
    "_project_families_refusal",
    "_project_out_from_mapping",
    "_project_reader_ids",
    "_set_project_user_links",
    "_species_out_from_mapping",
    "_user_read_from_mapping",
    "_validate_project_user_ids",
    "_validate_species_and_assembly",
    "_write_account_project_access",
    "create_assembly_record",
    "create_project_record",
    "create_species_record",
    "create_user_account",
    "delete_project_record",
    "delete_waiting_user_account",
    "end_account_sessions",
    "family_status_ref_from_mapping",
    "fetch_project_mappings",
    "get_accessible_family_mapping",
    "get_accessible_sample_mapping",
    "get_assembly_mapping",
    "get_auth_user_mapping_by_email",
    "get_current_user_by_email",
    "get_current_user_by_id",
    "get_family_record",
    "get_species_mapping",
    "get_user_account_mapping",
    "list_assembly_records",
    "list_species_records",
    "list_user_accounts",
    "organisation_sign_in_name",
    "update_family_project_assignments",
    "update_project_record",
    "update_user_account",
    "user_ref_from_mapping",
]

def _structure_pedigree_text(
    family_id: str,
    members: Iterable[FamilyMemberOut],
    relationships: Iterable[FamilyRelationshipOut],
    stored: str | None,
) -> str | None:
    """The family's PED text as its stored structure has it: its active members and
    their parents, as the family page draws them; None without a member. The text stored on
    the family (``stored``), its last import's or Family Builder save's, could disagree with
    the structure, and the drawing showed what it said. Only its order of the members is kept,
    which the drawing places siblings and couples by."""
    order = [fields[1] for fields in (line.split() for line in (stored or "").splitlines()) if len(fields) > 1]
    fathers: dict[str, str] = {}
    mothers: dict[str, str] = {}
    for relationship in relationships:
        if relationship.relationship_type != "parent_child":
            continue
        if relationship.role_a == "father":
            fathers[relationship.sample_id_b] = relationship.sample_id_a
        elif relationship.role_a == "mother":
            mothers[relationship.sample_id_b] = relationship.sample_id_a
    text_value = pedigree_text(
        family_id,
        (
            PedMember(
                sample_id=member.sample_id,
                sex=member.sex,
                clinical_status=member.clinical_status,
                role=member.role,
            )
            for member in members
            if member.active
        ),
        fathers=fathers,
        mothers=mothers,
        order=order,
    )
    return text_value or None


def _api_id_list(values: Iterable[Any] | None) -> list[ApiId]:
    return [ApiId(value) for value in unique_strings(values)]


def _clinical_status_from_row(row: dict[str, Any]) -> Literal["unknown", "unaffected", "affected"]:
    status = str(row.get("clinical_status") or "").strip().lower()
    if status == "unaffected":
        return "unaffected"
    if status == "affected":
        return "affected"
    return "unknown"


def _carrier_status_from_row(row: dict[str, Any]) -> Literal["unknown", "not_carrier", "carrier"]:
    status = str(row.get("carrier_status") or "").strip().lower()
    if status == "not_carrier":
        return "not_carrier"
    if status == "carrier":
        return "carrier"
    return "unknown"


def _family_member_out_from_row(row: dict[str, Any]) -> FamilyMemberOut:
    clinical_status = _clinical_status_from_row(row)
    return FamilyMemberOut(
        sample_id=row["sample_id"],
        role=row["role"],
        affected=is_affected(clinical_status),
        sex=row["sex"],
        tissue=row.get("tissue"),
        clinical_status=clinical_status,
        carrier_status=_carrier_status_from_row(row),
        carrier_type=row.get("carrier_type"),
        carrier_evidence=dict_or_empty(row.get("carrier_evidence")),
        active=bool(row.get("active", True)),
        sample_metadata=dict_or_empty(row.get("sample_metadata")),
    )


def user_ref_from_mapping(family_mapping: dict[str, Any], prefix: str) -> UserRefOut | None:
    user_id = family_mapping.get(f"{prefix}id")
    if not user_id:
        return None
    return UserRefOut(
        id=ApiId(str(user_id)),
        username=family_mapping.get(f"{prefix}username") or "",
        email=family_mapping[f"{prefix}email"],
        first_name=family_mapping.get(f"{prefix}first_name") or "",
        last_name=family_mapping.get(f"{prefix}last_name") or "",
    )


def family_status_ref_from_mapping(family_mapping: dict[str, Any]) -> FamilyStatusRef | None:
    if not family_mapping.get("status_key"):
        return None
    return FamilyStatusRef(
        key=family_mapping["status_key"],
        label=family_mapping.get("status_label") or family_mapping["status_key"],
        color=family_mapping.get("status_color") or "#5b6b79",
    )


def _family_out_from_mapping(
    family_mapping: dict[str, Any],
    members: list[FamilyMemberOut],
    project_ids: list[str],
    relationships: list[FamilyRelationshipOut] | None = None,
    structure_version: FamilyStructureVersionOut | None = None,
    *,
    read_only: bool = False,
    can_sign_out: bool = False,
) -> FamilyOut:
    return FamilyOut(
        id=ApiId(str(family_mapping["id"])),
        family_id=family_mapping["family_id"],
        created_at=family_mapping["created_at"],
        members=members,
        relationships=relationships or [],
        structure_version=structure_version,
        pedigree=_structure_pedigree_text(
            family_mapping["family_id"], members, relationships or [], family_mapping.get("pedigree")
        ),
        projects=[ApiId(project_id) for project_id in project_ids],
        purpose=family_mapping["purpose"],
        requests=[AnalysisRequestOut.model_validate(request) for request in family_mapping["requests"]],
        status=family_status_ref_from_mapping(family_mapping),
        assigned_to=user_ref_from_mapping(family_mapping, "assigned_to_"),
        reviewed_by=user_ref_from_mapping(family_mapping, "reviewed_by_"),
        metadata=dict_or_empty(family_mapping.get("metadata")),
        read_only=read_only,
        can_sign_out=can_sign_out,
    )


async def _fetch_family_rows(
    session: AsyncSession,
    *,
    family_identifiers: list[str],
) -> list[dict[str, Any]]:
    if not family_identifiers:
        return []
    # One text[] parameter, not one per family (an expanding IN): asyncpg takes at most 32,767
    # per statement, and a caller may name every family.
    stmt = text(
        """
        SELECT
            f.id::text AS id,
            f.family_id,
            f.pedigree,
            -- Each indication's resolved region of interest, in order, and the members it records
            -- a status for: the haplotype view colours a relative of unknown degree among them
            -- there (FamilyMetadataContext.indication_loci).
            COALESCE(
                (
                    SELECT json_agg(
                        json_build_array(
                            i.roi_chr,
                            i.roi_start,
                            i.roi_end,
                            COALESCE(
                                (
                                    SELECT json_agg(s.sample_id ORDER BY s.sample_id)
                                    FROM family_indication_members m
                                    JOIN family_members fm
                                      ON fm.family_id = m.family_id AND fm.sample_id = m.sample_id AND fm.active
                                    JOIN samples s ON s.id = m.sample_id
                                    WHERE m.indication_id = i.id
                                      AND (m.clinical_status <> 'unknown' OR m.carrier_status <> 'unknown')
                                ),
                                '[]'::json
                            )
                        )
                        ORDER BY i.position
                    )
                    FROM family_indications i
                    WHERE i.family_id = f.id AND i.roi_chr IS NOT NULL
                ),
                '[]'::json
            ) AS indication_loci,
            f.created_at,
            f.metadata,
            f.purpose,
            -- The laboratory's request of each analysis that has one (analysis_request.py).
            COALESCE(
                (
                    SELECT jsonb_agg(
                        jsonb_build_object('analysis', NULLIF(r.analysis, ''), 'request_id', r.request_id)
                        ORDER BY r.analysis
                    )
                    FROM family_analysis_requests r
                    WHERE r.family_id = f.id
                ),
                '[]'::jsonb
            ) AS requests,
            fs.key AS status_key,
            fs.label AS status_label,
            fs.color AS status_color,
            au.id::text AS assigned_to_id,
            au.username AS assigned_to_username,
            au.email AS assigned_to_email,
            au.first_name AS assigned_to_first_name,
            au.last_name AS assigned_to_last_name,
            ru.id::text AS reviewed_by_id,
            ru.username AS reviewed_by_username,
            ru.email AS reviewed_by_email,
            ru.first_name AS reviewed_by_first_name,
            ru.last_name AS reviewed_by_last_name,
            COALESCE(
                ARRAY_AGG(DISTINCT fp.project_id::text)
                FILTER (WHERE fp.project_id IS NOT NULL),
                '{}'::text[]
            ) AS project_ids
        FROM families f
        LEFT JOIN family_projects fp ON fp.family_id = f.id
        LEFT JOIN family_statuses fs ON fs.id = f.status_id
        LEFT JOIN users au ON au.id = f.assigned_to_id
        LEFT JOIN users ru ON ru.id = f.reviewed_by_id
        WHERE f.family_id = ANY(CAST(:family_identifiers AS text[]))
        GROUP BY f.id, fs.id, au.id, ru.id
        ORDER BY lower(f.family_id)
        """
    )
    result = await session.execute(stmt, {"family_identifiers": family_identifiers})
    return [dict(row) for row in result.mappings().all()]


async def _fetch_family_sample_rows(
    session: AsyncSession,
    family_uuids: list[str],
) -> dict[str, list[dict[str, Any]]]:
    if not family_uuids:
        return {}

    # One uuid[] parameter, not one per family (an expanding IN): asyncpg takes at most 32,767
    # per statement, and a caller may name every family.
    stmt = text(
        """
        SELECT
            fm.family_id::text AS family_uuid,
            s.id::text AS sample_uuid,
            s.sample_id,
            s.sex,
            s.tissue,
            fm.role,
            fm.clinical_status,
            fm.carrier_status,
            fm.carrier_type,
            fm.carrier_evidence,
            fm.active,
            s.metadata AS sample_metadata
        FROM family_members fm
        JOIN samples s ON s.id = fm.sample_id
        WHERE fm.family_id = ANY(CAST(:family_uuids AS uuid[]))
          AND fm.active
        ORDER BY lower(s.sample_id)
        """
    )
    result = await session.execute(stmt, {"family_uuids": uuid_values(family_uuids)})
    rows_by_family: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in result.mappings().all():
        payload = dict(row)
        rows_by_family[payload["family_uuid"]].append(payload)
    return rows_by_family


async def _fetch_family_relationship_rows(
    session: AsyncSession,
    family_uuids: list[str],
) -> dict[str, list[FamilyRelationshipOut]]:
    if not family_uuids:
        return {}
    # One uuid[] parameter, not one per family (an expanding IN): asyncpg takes at most 32,767
    # per statement, and a caller may name every family.
    stmt = text(
        """
        SELECT
            fr.id::text AS id,
            fr.family_id::text AS family_uuid,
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
        WHERE fr.family_id = ANY(CAST(:family_uuids AS uuid[]))
          AND fr.active
        ORDER BY fr.relationship_type, lower(sa.sample_id), lower(sb.sample_id)
        """
    )
    result = await session.execute(stmt, {"family_uuids": uuid_values(family_uuids)})
    rows_by_family: dict[str, list[FamilyRelationshipOut]] = defaultdict(list)
    for row in result.mappings().all():
        payload = dict(row)
        rows_by_family[payload["family_uuid"]].append(
            FamilyRelationshipOut(
                id=payload["id"],
                relationship_type=payload["relationship_type"],
                sample_id_a=payload["sample_id_a"],
                sample_id_b=payload["sample_id_b"],
                role_a=payload.get("role_a"),
                role_b=payload.get("role_b"),
                source=payload.get("source") or "manual",
                metadata=dict_or_empty(payload.get("metadata")),
            )
        )
    return rows_by_family


async def _fetch_family_structure_version_rows(
    session: AsyncSession,
    family_uuids: list[str],
) -> dict[str, FamilyStructureVersionOut]:
    if not family_uuids:
        return {}
    # One uuid[] parameter, not one per family (an expanding IN): asyncpg takes at most 32,767
    # per statement, and a caller may name every family.
    stmt = text(
        """
        SELECT DISTINCT ON (family_id)
            family_id::text AS family_uuid,
            version,
            structure_hash,
            metadata
        FROM family_structure_versions
        WHERE family_id = ANY(CAST(:family_uuids AS uuid[]))
        ORDER BY family_id, version DESC
        """
    )
    result = await session.execute(stmt, {"family_uuids": uuid_values(family_uuids)})
    return {
        str(row["family_uuid"]): FamilyStructureVersionOut(
            version=int(row["version"]),
            structure_hash=row.get("structure_hash"),
            metadata=dict_or_empty(row.get("metadata")),
        )
        for row in result.mappings().all()
    }


def _family_out_from_rows(
    family_row: dict[str, Any],
    sample_rows: list[dict[str, Any]],
    project_ids: list[str],
    user: CurrentUser,
) -> FamilyOut:
    members: list[FamilyMemberOut] = []
    for row in sample_rows:
        members.append(_family_member_out_from_row(row))
    return _family_out_from_mapping(
        family_row,
        members,
        unique_strings(project_ids),
        family_row.get("relationships", []),
        family_row.get("structure_version"),
        read_only=not user_can_change_metadata_projects(project_ids, user),
        can_sign_out=user_can_sign_out_metadata_projects(project_ids, user),
    )


async def get_accessible_family_mapping(
    session: AsyncSession,
    family_identifier: str,
    user: CurrentUser,
) -> dict[str, Any]:
    rows = await _fetch_family_rows(session, family_identifiers=[family_identifier])
    if not rows:
        raise HTTPException(status_code=404, detail="Family not found")
    # A family outside the user's projects answers exactly like an unknown one, so a family ID
    # tells nobody whether a family they may not see exists (REQ-SEC-001).
    if not user_can_access_metadata_projects(rows[0].get("project_ids"), user):
        raise RecordNotVisible("family", "Family not found")
    # Every family route passes here, so a reader's change to the family is refused here and
    # no route can leave the check out.
    require_change_access(rows[0].get("project_ids"), user)
    return rows[0]


async def get_family_record(
    session: AsyncSession,
    family_identifier: str,
    user: CurrentUser,
) -> FamilyOut:
    family_row = await get_accessible_family_mapping(session, family_identifier, user)
    sample_rows_by_family = await _fetch_family_sample_rows(session, [family_row["id"]])
    relationships_by_family = await _fetch_family_relationship_rows(session, [family_row["id"]])
    structure_versions_by_family = await _fetch_family_structure_version_rows(session, [family_row["id"]])
    family_out = _family_out_from_rows(
        {
            **family_row,
            "relationships": relationships_by_family.get(family_row["id"], []),
            "structure_version": structure_versions_by_family.get(family_row["id"]),
        },
        sample_rows_by_family.get(family_row["id"], []),
        visible_metadata_project_ids(family_row.get("project_ids"), user),
        user,
    )
    family_out.indications = await read_family_indications(session, str(family_row["id"]))
    family_out.requested_panels = await family_requested_panels(
        session, str(family_row["id"]), family_out.metadata
    )
    family_out.carrier_panel = await carrier_screen_panel(session, family_out.requested_panels, family_out.metadata)
    await _attach_sequencing_qc_verdicts(session, family_uuid=str(family_row["id"]), family=family_out)
    await _attach_package_source_changes(session, family_uuid=str(family_row["id"]), family=family_out)
    return family_out


async def _attach_package_source_changes(session: AsyncSession, *, family_uuid: str, family: FamilyOut) -> None:
    """The change after its import of each package folder the family's data came from (one per
    analysis it was imported for), which every family page shows (package_changed_after_import.py).
    Only a family one of whose package records names the delivery it was imported from is looked
    up; not best-effort: the notice is never left out silently."""
    records = family_package_records(family.metadata)
    if not any(isinstance(record.get("delivery"), dict) for record in records.values()):
        return
    from .package_changed_after_import import family_package_source_changes

    family.package_source_changes = [
        FamilyPackageSourceChangeOut.model_validate(change)
        for change in await family_package_source_changes(session, family_uuid)
    ]


async def _attach_sequencing_qc_verdicts(
    session: AsyncSession,
    *,
    family_uuid: str,
    family: FamilyOut,
) -> None:
    """Judge each member's recorded sequencing QC of each analysis against that analysis's
    cut-offs (``resolve_analysis_qc_thresholds``: the analysis's own profile, else the
    family's named one, else the default, metric by metric).

    Only the single-family read does this: the family *list* does not show QC, and
    resolving profiles per family there would add queries per row for nothing.

    Best-effort — a failure here must not take down the family workspace, which is
    readable and useful without a QC verdict.
    """
    recorded = {
        member.sample_id: dict_or_empty(member.sample_metadata.get("sequencing_qc")) for member in family.members
    }
    analyses = sorted({analysis for by_analysis in recorded.values() for analysis in by_analysis})
    if not analyses:
        return
    try:
        from .qc_threshold_service import evaluate_sequencing_qc, resolve_analysis_qc_thresholds

        async with session.begin_nested():
            for analysis in analyses:
                resolved = await resolve_analysis_qc_thresholds(session, family_uuid=family_uuid, analysis=analysis)
                for member in family.members:
                    evaluation = evaluate_sequencing_qc(
                        dict_or_empty(recorded[member.sample_id].get(analysis)), resolved["thresholds"]
                    )
                    if evaluation is None:
                        continue
                    member.sequencing_qc[analysis] = SampleSequencingQcEvaluationOut(
                        **evaluation, profiles=resolved["profiles"]
                    )
    except Exception as exc:  # noqa: BLE001 - a QC verdict must never break the workspace
        logger.warning(
            "Sequencing-QC threshold evaluation failed for family %s (%s)",
            family_uuid,
            describe_error(exc),
        )


async def _validate_project_ids(session: AsyncSession, project_ids: list[str]) -> list[str]:
    deduped = list(
        dict.fromkeys(require_uuid(project_id, f"Invalid project id: {project_id}") for project_id in project_ids)
    )
    if not deduped:
        return []
    existing = await fetch_project_mappings(session, project_ids=deduped)
    if len(existing) != len(deduped):
        raise HTTPException(status_code=404, detail="One or more projects were not found")
    return deduped


async def update_family_project_assignments(
    session: AsyncSession,
    family_identifier: str,
    project_ids: list[str],
) -> dict[str, Any]:
    """Link the family, and every sample of it, to exactly ``project_ids``.

    Its small and structural variants move with it (``family_project_variants``): before the
    new links commit, each project it is added to gets a copy of them, and once they have,
    the rows under the projects it left go.

    The change waits for a write of the family's variants that is running (an import holds the
    locks for its whole run) and keeps the next one out until it has committed. A project on
    another assembly than the family's stored variants is refused (409).
    """
    # Here, not at the top: the ClickHouse storage modules import this one.
    from .family_project_variants import (
        copy_variants_to_projects,
        family_variant_assemblies,
        linked_project_ids,
        prune_left_project_variants,
    )

    family_rows = await _fetch_family_rows(session, family_identifiers=[family_identifier])
    if not family_rows:
        raise HTTPException(status_code=404, detail="Family not found")
    family_row = family_rows[0]
    validated_project_ids = await _validate_project_ids(session, project_ids)
    # Before the family's projects are read, so no import or other change of them falls in
    # between; a family deleted while this waited answers 404.
    await lock_family_variant_writes(session, family_row["id"], VARIANT_TYPES, samples={})
    linked = await linked_project_ids(session, family_row["id"]) or []
    assemblies = await family_variant_assemblies(
        session,
        family_row["id"],
        linked=linked,
        project_ids=validated_project_ids,
    )

    await session.execute(
        text("DELETE FROM family_projects WHERE family_id = CAST(:family_uuid AS uuid)"),
        {"family_uuid": family_row["id"]},
    )
    for project_id in validated_project_ids:
        await session.execute(
            text(
                """
                INSERT INTO family_projects (family_id, project_id)
                VALUES (CAST(:family_uuid AS uuid), CAST(:project_id AS uuid))
                ON CONFLICT DO NOTHING
                """
            ),
            {"family_uuid": family_row["id"], "project_id": project_id},
        )

    await copy_variants_to_projects(
        family_row["id"], assemblies, linked=linked, project_ids=validated_project_ids
    )
    await session.commit()
    await prune_left_project_variants(session, family_row["id"], assemblies)
    return {
        "family_id": family_identifier,
        "project_ids": validated_project_ids,
        "message": "Family projects updated",
    }


async def _fetch_sample_access_mapping(
    session: AsyncSession,
    sample_identifier: str,
) -> dict[str, Any] | None:
    result = await session.execute(
        text(
            """
            SELECT
                s.id::text AS id,
                s.sample_id,
                s.sex,
                f.id::text AS family_uuid,
                f.family_id,
                COALESCE(
                    ARRAY_AGG(DISTINCT fp.project_id::text)
                    FILTER (WHERE fp.project_id IS NOT NULL),
                    '{}'::text[]
                ) AS family_project_ids
            FROM samples s
            JOIN families f ON f.id = s.family_id
            LEFT JOIN family_projects fp ON fp.family_id = f.id
            WHERE s.sample_id = :sample_id
            GROUP BY s.id, f.id
            """
        ),
        {"sample_id": sample_identifier},
    )
    row = result.mappings().first()
    return dict(row) if row is not None else None


async def get_accessible_sample_mapping(
    session: AsyncSession,
    sample_identifier: str,
    user: CurrentUser,
) -> dict[str, Any]:
    mapping = await _fetch_sample_access_mapping(session, sample_identifier)
    if mapping is None:
        raise HTTPException(status_code=404, detail="Sample not found")
    # A sample is seen through its family's projects; one outside the user's projects answers
    # exactly like an unknown one (REQ-SEC-001).
    if not user_can_access_metadata_projects(mapping.get("family_project_ids"), user):
        raise RecordNotVisible("sample", "Sample not found")
    # As for a family: a reader's change to the sample is refused at its checkpoint.
    require_change_access(mapping.get("family_project_ids"), user)
    return mapping
