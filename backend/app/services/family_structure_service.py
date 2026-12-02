from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from fastapi import HTTPException
from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import (
    FamilyStructureCoupleUpdate,
    FamilyStructureMemberCreate,
    FamilyStructureMemberUpdate,
    FamilyStructureParentChildUpdate,
    FamilyStructureRelationshipsUpdate,
    FamilyStructureRelativeUpdate,
    FamilyStructureSameIndividualUpdate,
    FamilyStructureUpdate,
    FamilyStructureUpdateOut,
)
from .clickhouse_interval_tracks import (
    INTERVAL_TRACK_TYPES,
    delete_interval_track_sources,
    delete_interval_tracks,
)
from .clickhouse_variant_storage import (
    count_family_small_variants,
    count_family_structural_variants,
    delete_family_small_variants,
    delete_family_structural_variants,
)
from .family_package_registration import (
    INTERVAL_TRACK_DATA,
    SMALL_VARIANT_DATA,
    STRUCTURAL_VARIANT_DATA,
    DataReach,
    FamilyDeletion,
    end_failed_deletions,
)
from .family_structure_audit import (
    PACKAGE_IMPORT,
    STRUCTURE_EDIT,
    lock_family_pedigree,
    pedigree_before_renames,
    pedigree_change_by,
    pedigree_state,
)
from .family_identifiers import visible
from .family_variant_write_lock import VARIANT_TYPES, lock_family_variant_writes
from .metadata_service import get_accessible_family_mapping, get_family_record
from .same_individual import SAME_INDIVIDUAL_LINK, person_of, person_value_conflict, same_individual_groups
from .access_control import CurrentUser
from .ped_service import (
    _phenotype_code_from_clinical_status,
    _record_family_structure_version,
    _require_storable_id,
    _sex_code_from_label,
)

CLINICAL_STATUS_VALUES = {"unknown", "unaffected", "affected"}
CARRIER_STATUS_VALUES = {"unknown", "not_carrier", "carrier"}
MEMBER_ROLES = {"proband", "father", "mother", "sibling", "embryo", "fetus", "relative"}
SEX_VALUES = {"male", "female", "und"}


def _clean_sample_id(value: str, *, field_name: str = "sample_id") -> str:
    sample_id = str(value or "").strip()
    if not sample_id:
        raise HTTPException(status_code=400, detail=f"{field_name} is required")
    return sample_id


def _sample_key(sample_id: str) -> str:
    return sample_id.strip().lower()


def _normalize_carrier_state(
    carrier_status: str | None,
    carrier_type: str | None,
) -> tuple[str, str | None]:
    status = (carrier_status or "unknown").strip().lower()
    if status not in CARRIER_STATUS_VALUES:
        status = "unknown"
    carrier_type_value = (carrier_type or "").strip().lower() or None
    if carrier_type_value and status != "carrier":
        status = "carrier"
    if status != "carrier":
        carrier_type_value = None
    return status, carrier_type_value


async def _fetch_current_structure_version(
    session: AsyncSession,
    *,
    family_uuid: str,
) -> int:
    result = await session.execute(
        text(
            """
            SELECT COALESCE(MAX(version), 0)
            FROM family_structure_versions
            WHERE family_id = CAST(:family_uuid AS uuid)
            """
        ),
        {"family_uuid": family_uuid},
    )
    return int(result.scalar_one() or 0)


async def _fetch_family_member_rows(
    session: AsyncSession,
    *,
    family_uuid: str,
) -> dict[str, dict[str, Any]]:
    result = await session.execute(
        text(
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
                fm.active
            FROM family_members fm
            JOIN samples s ON s.id = fm.sample_id
            WHERE fm.family_id = CAST(:family_uuid AS uuid)
            ORDER BY lower(s.sample_id)
            """
        ),
        {"family_uuid": family_uuid},
    )
    return {
        _sample_key(row["sample_id"]): dict(row)
        for row in result.mappings().all()
    }


async def _fetch_current_relationship_rows(
    session: AsyncSession,
    *,
    family_uuid: str,
) -> list[dict[str, Any]]:
    result = await session.execute(
        text(
            """
            SELECT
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


async def _family_assembly_groups(
    session: AsyncSession,
    *,
    family_uuid: str,
) -> dict[str, list[str]]:
    result = await session.execute(
        text(
            """
            SELECT
                a.assembly_name,
                fp.project_id::text AS project_id
            FROM family_projects fp
            JOIN projects p ON p.id = fp.project_id
            JOIN assemblies a ON a.id = p.assembly_id
            WHERE fp.family_id = CAST(:family_uuid AS uuid)
            ORDER BY a.assembly_name, fp.project_id
            """
        ),
        {"family_uuid": family_uuid},
    )
    groups: dict[str, list[str]] = defaultdict(list)
    for row in result.mappings().all():
        assembly_name = str(row["assembly_name"] or "").strip()
        project_id = str(row["project_id"] or "").strip()
        if assembly_name and project_id:
            groups[assembly_name].append(project_id)
    return groups


async def _family_postgres_data_counts(
    session: AsyncSession,
    *,
    family_uuid: str,
) -> dict[str, int]:
    result = await session.execute(
        text(
            """
            SELECT 'repeat_expansions' AS data_type, COUNT(*)::bigint AS count
            FROM repeat_expansions
            WHERE family_id = CAST(:family_uuid AS uuid)
            UNION ALL
            SELECT 'paraphase', COUNT(*)::bigint
            FROM sample_paraphase_results
            WHERE family_id = CAST(:family_uuid AS uuid)
            UNION ALL
            SELECT 'small_variant_reviews', COUNT(*)::bigint
            FROM small_variant_reviews
            WHERE family_id = CAST(:family_uuid AS uuid)
            UNION ALL
            SELECT 'structural_variant_reviews', COUNT(*)::bigint
            FROM structural_variant_reviews
            WHERE family_id = CAST(:family_uuid AS uuid)
            UNION ALL
            SELECT track_type, COALESCE(SUM(row_count), 0)::bigint
            FROM sample_interval_track_sources
            WHERE family_id = CAST(:family_uuid AS uuid)
            GROUP BY track_type
            """
        ),
        {"family_uuid": family_uuid},
    )
    counts = {track_type: 0 for track_type in INTERVAL_TRACK_TYPES}
    counts.update(
        {
            "small_variants": 0,
            "structural_variants": 0,
            "repeat_expansions": 0,
            "paraphase": 0,
            "small_variant_reviews": 0,
            "structural_variant_reviews": 0,
        }
    )
    for row in result.mappings().all():
        counts[str(row["data_type"])] = int(row["count"] or 0)
    return counts


async def _family_genomic_data_counts(
    session: AsyncSession,
    *,
    family_uuid: str,
) -> dict[str, int]:
    counts = await _family_postgres_data_counts(session, family_uuid=family_uuid)
    for assembly_name, project_ids in (await _family_assembly_groups(session, family_uuid=family_uuid)).items():
        counts["small_variants"] += await count_family_small_variants(
            assembly_name,
            family_uuid,
            project_ids=project_ids,
        )
        counts["structural_variants"] += await count_family_structural_variants(
            assembly_name,
            family_uuid,
            project_ids=project_ids,
        )
    return counts


async def _clear_family_genomic_data(
    session: AsyncSession,
    *,
    family_uuid: str,
) -> tuple[dict[str, int], list[str]]:
    """Clear the family's genomic data held in Postgres, in the structure change's
    transaction, and return what the family held and the assemblies whose ClickHouse data
    the caller deletes with ``_delete_family_clickhouse_data``, last, just before it commits.

    ClickHouse has no transactions: deleted here, the variants and tracks would be gone when
    a write of the structure change after this failed (a member or relationship row, the
    pedigree, the structure version) and the rollback brought the family back with its
    reviews and its Postgres data."""
    # Until the structure change commits, so no write that read the family's variants
    # before the clear writes them back after it.
    await lock_family_variant_writes(session, family_uuid, VARIANT_TYPES)
    counts = await _family_genomic_data_counts(session, family_uuid=family_uuid)
    assembly_groups = await _family_assembly_groups(session, family_uuid=family_uuid)
    await delete_interval_track_sources(session, family_uuid=family_uuid)
    for table_name in (
        "repeat_expansions",
        "sample_paraphase_results",
        "small_variant_reviews",
        "structural_variant_reviews",
    ):
        await session.execute(
            text(
                f"""
                DELETE FROM {table_name}
                WHERE family_id = CAST(:family_uuid AS uuid)
                """
            ),
            {"family_uuid": family_uuid},
        )
    return counts, sorted(assembly_groups)


async def _delete_family_clickhouse_data(
    family_uuid: str, assembly_names: list[str], deletion: FamilyDeletion | None = None
) -> None:
    """Delete the family's small variants, structural variants and interval tracks in
    ClickHouse, for a structure change that clears its genomic data
    (``_clear_family_genomic_data``), and for a PED upload or manual family that replaces it
    (``ped_service._delete_replaced_family_data``): once everything else of the
    change is written, just before its commit, so a write that fails before this leaves them,
    with the family the rollback brings back. The variant-write locks the clear or the
    replacement took are still held. Each delete is recorded on the change's ``deletion`` as
    it begins."""
    for assembly_name in assembly_names:
        if deletion is not None:
            deletion.reach(DataReach(SMALL_VARIANT_DATA))
        await delete_family_small_variants(assembly_name, family_uuid)
        if deletion is not None:
            deletion.reach(DataReach(STRUCTURAL_VARIANT_DATA))
        await delete_family_structural_variants(assembly_name, family_uuid)
        if deletion is not None:
            deletion.reach(DataReach(INTERVAL_TRACK_DATA))
        await delete_interval_tracks(assembly_name, family_uuid=family_uuid)


async def _sample_id_conflicts(
    session: AsyncSession,
    *,
    sample_ids: list[str],
) -> list[dict[str, Any]]:
    if not sample_ids:
        return []
    result = await session.execute(
        text(
            """
            SELECT sample_id, family_id::text AS family_uuid
            FROM samples
            WHERE lower(sample_id) IN :sample_ids
            """
        ).bindparams(bindparam("sample_ids", expanding=True)),
        {"sample_ids": [_sample_key(sample_id) for sample_id in sample_ids]},
    )
    return [dict(row) for row in result.mappings().all()]


def _member_payload(
    member: FamilyStructureMemberCreate,
    *,
    family_uuid: str,
) -> dict[str, Any]:
    carrier_status, carrier_type = _normalize_carrier_state(
        member.carrier_status,
        member.carrier_type,
    )
    # The ID the new member is stored under, refused (400) before it is looked up or
    # written if CoGA cannot store it.
    sample_id = _clean_sample_id(member.sample_id)
    _require_storable_id(sample_id, kind="Sample ID")
    return {
        "family_uuid": family_uuid,
        "sample_uuid": None,
        "sample_id": sample_id,
        "sex": member.sex,
        "tissue": member.tissue,
        "role": member.role,
        "clinical_status": member.clinical_status,
        "carrier_status": carrier_status,
        "carrier_type": carrier_type,
        "carrier_evidence": dict(member.carrier_evidence or {}),
        "active": True,
        "is_new": True,
    }


def _apply_member_update(
    target: dict[str, Any],
    update_fields: dict[str, Any],
) -> tuple[bool, bool]:
    status_changed = False
    structure_changed = False
    if "sex" in update_fields and update_fields["sex"] is not None:
        if update_fields["sex"] not in SEX_VALUES:
            raise HTTPException(status_code=400, detail="Invalid sex value")
        structure_changed = structure_changed or target.get("sex") != update_fields["sex"]
        target["sex"] = update_fields["sex"]
    # A tissue given, even as None (none recorded), is set: an update that leaves it out keeps it.
    # The update's model (``FamilyStructureMemberUpdate``) admits only a tissue of the list. It
    # changes the member, not its pedigree or statuses: no analysis reads it.
    if "tissue" in update_fields:
        target["tissue"] = update_fields["tissue"]
    if "role" in update_fields and update_fields["role"] is not None:
        if update_fields["role"] not in MEMBER_ROLES:
            raise HTTPException(status_code=400, detail="Invalid family member role")
        structure_changed = structure_changed or target.get("role") != update_fields["role"]
        target["role"] = update_fields["role"]
    if "clinical_status" in update_fields and update_fields["clinical_status"] is not None:
        if update_fields["clinical_status"] not in CLINICAL_STATUS_VALUES:
            raise HTTPException(status_code=400, detail="Invalid clinical status")
        status_changed = status_changed or target.get("clinical_status") != update_fields["clinical_status"]
        target["clinical_status"] = update_fields["clinical_status"]
    if "carrier_status" in update_fields or "carrier_type" in update_fields:
        carrier_status = update_fields.get("carrier_status", target.get("carrier_status"))
        carrier_type = update_fields.get("carrier_type", target.get("carrier_type"))
        if "carrier_status" in update_fields and carrier_status != "carrier" and "carrier_type" not in update_fields:
            carrier_type = None
        normalized_status, normalized_type = _normalize_carrier_state(carrier_status, carrier_type)
        status_changed = status_changed or target.get("carrier_status") != normalized_status
        status_changed = status_changed or target.get("carrier_type") != normalized_type
        target["carrier_status"] = normalized_status
        target["carrier_type"] = normalized_type
    if "carrier_evidence" in update_fields and update_fields["carrier_evidence"] is not None:
        evidence = dict(update_fields["carrier_evidence"] or {})
        status_changed = status_changed or target.get("carrier_evidence") != evidence
        target["carrier_evidence"] = evidence
    if "active" in update_fields and update_fields["active"] is not None:
        structure_changed = structure_changed or bool(target.get("active")) != bool(update_fields["active"])
        target["active"] = bool(update_fields["active"])
    return status_changed, structure_changed


def _validate_member_updates(
    *,
    add_members: list[FamilyStructureMemberCreate],
    updates: list[dict[str, Any]],
    remove_members: list[str],
) -> None:
    seen_adds: set[str] = set()
    for member in add_members:
        key = _sample_key(_clean_sample_id(member.sample_id))
        if key in seen_adds:
            raise HTTPException(status_code=400, detail="Added member sample ids must be unique")
        seen_adds.add(key)
    seen_updates: set[str] = set()
    for update in updates:
        key = _sample_key(_clean_sample_id(update["sample_id"]))
        if key in seen_updates:
            raise HTTPException(status_code=400, detail="Member updates must be unique by sample id")
        if key in seen_adds:
            raise HTTPException(status_code=400, detail="Do not add and update the same member in one request")
        seen_updates.add(key)
    seen_removals: set[str] = set()
    for sample_id in remove_members:
        key = _sample_key(_clean_sample_id(sample_id, field_name="remove_members"))
        if key in seen_removals:
            raise HTTPException(status_code=400, detail="Removed member sample ids must be unique")
        if key in seen_adds:
            raise HTTPException(status_code=400, detail="Do not add and remove the same member in one request")
        seen_removals.add(key)


def _validate_parent_role(
    *,
    parent: str,
    child: str,
    parent_role: str,
    target_members: dict[str, dict[str, Any]],
) -> None:
    parent_row = target_members[_sample_key(parent)]
    if parent_role == "father" and parent_row.get("sex") == "female":
        raise HTTPException(
            status_code=400,
            detail=f"{parent} cannot be recorded as father because the member sex is female",
        )
    if parent_role == "mother" and parent_row.get("sex") == "male":
        raise HTTPException(
            status_code=400,
            detail=f"{parent} cannot be recorded as mother because the member sex is male",
        )
    if _sample_key(parent) == _sample_key(child):
        raise HTTPException(status_code=400, detail="A member cannot be their own parent")


def _relationship_rows_from_payload(
    relationships: FamilyStructureUpdate,
    *,
    target_members: dict[str, dict[str, Any]],
    current_relationships: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if relationships.relationships is None:
        raise ValueError("relationships payload is required")
    rows: list[dict[str, Any]] = []
    for relationship in relationships.relationships.parent_child:
        rows.append(_parent_child_relationship_row(relationship, target_members=target_members))
    for couple in relationships.relationships.couples:
        rows.append(_couple_relationship_row(couple, target_members=target_members))
    if relationships.relationships.relatives is None:
        # A payload without the links of unknown degree keeps them (for members still in
        # the family), so an editor that does not show them cannot drop them.
        rows.extend(
            relationship
            for relationship in current_relationships
            if relationship.get("relationship_type") == "relative"
            and target_members.get(_sample_key(str(relationship["sample_id_a"])), {}).get("active")
            and target_members.get(_sample_key(str(relationship["sample_id_b"])), {}).get("active")
        )
    else:
        for relative in relationships.relationships.relatives:
            rows.append(_relative_relationship_row(relative, target_members=target_members))
    if relationships.relationships.same_individual is None:
        # As for the links of unknown degree: a payload without them keeps them.
        rows.extend(
            relationship
            for relationship in current_relationships
            if relationship.get("relationship_type") == SAME_INDIVIDUAL_LINK
            and target_members.get(_sample_key(str(relationship["sample_id_a"])), {}).get("active")
            and target_members.get(_sample_key(str(relationship["sample_id_b"])), {}).get("active")
        )
    else:
        for link in relationships.relationships.same_individual:
            rows.append(_same_individual_relationship_row(link, target_members=target_members))
    return rows


def _relative_relationship_row(
    relationship: FamilyStructureRelativeUpdate,
    *,
    target_members: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    # sample_id_a is the member the link goes through, sample_id_b the relative.
    related_to = _ensure_relationship_member(relationship.related_to, target_members=target_members)
    member = _ensure_relationship_member(relationship.member, target_members=target_members)
    return {
        "relationship_type": "relative",
        "sample_id_a": related_to,
        "sample_id_b": member,
        "role_a": "relative",
        "role_b": "relative",
        "source": "manual",
        "metadata": dict(relationship.metadata or {}),
    }


def _same_individual_relationship_row(
    link: FamilyStructureSameIndividualUpdate,
    *,
    target_members: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    first, second = (_ensure_relationship_member(sample_id, target_members=target_members) for sample_id in link.samples)
    return {
        "relationship_type": SAME_INDIVIDUAL_LINK,
        "sample_id_a": first,
        "sample_id_b": second,
        "role_a": None,
        "role_b": None,
        "source": "manual",
        "metadata": dict(link.metadata or {}),
    }


def _ensure_relationship_member(
    sample_id: str,
    *,
    target_members: dict[str, dict[str, Any]],
) -> str:
    cleaned = _clean_sample_id(sample_id)
    row = target_members.get(_sample_key(cleaned))
    if row is None:
        raise HTTPException(status_code=400, detail=f"Relationship member '{visible(cleaned)}' is not in this family")
    if not row.get("active"):
        raise HTTPException(status_code=400, detail=f"Relationship member '{visible(cleaned)}' is inactive")
    return str(row["sample_id"])


def _parent_child_relationship_row(
    relationship: FamilyStructureParentChildUpdate,
    *,
    target_members: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    parent = _ensure_relationship_member(relationship.parent, target_members=target_members)
    child = _ensure_relationship_member(relationship.child, target_members=target_members)
    _validate_parent_role(
        parent=parent,
        child=child,
        parent_role=relationship.parent_role,
        target_members=target_members,
    )
    return {
        "relationship_type": "parent_child",
        "sample_id_a": parent,
        "sample_id_b": child,
        "role_a": relationship.parent_role,
        "role_b": "child",
        "source": "manual",
        "metadata": dict(relationship.metadata or {}),
    }


def _couple_relationship_row(
    relationship: FamilyStructureCoupleUpdate,
    *,
    target_members: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    partners = [_ensure_relationship_member(sample_id, target_members=target_members) for sample_id in relationship.partners]
    if _sample_key(partners[0]) == _sample_key(partners[1]):
        raise HTTPException(status_code=400, detail="A couple relationship needs two different members")
    metadata = dict(relationship.metadata or {})
    if relationship.context:
        metadata["context"] = relationship.context
    return {
        "relationship_type": "couple",
        "sample_id_a": partners[0],
        "sample_id_b": partners[1],
        "role_a": "partner",
        "role_b": "partner",
        "source": "manual",
        "metadata": metadata,
    }


def _validate_relationship_graph(
    relationships: list[dict[str, Any]],
    *,
    target_members: dict[str, dict[str, Any]],
) -> None:
    parent_edges: set[tuple[str, str]] = set()
    couple_edges: set[tuple[str, str]] = set()
    relative_edges: set[tuple[str, str]] = set()
    same_individual_edges: set[tuple[str, str]] = set()
    parents_by_child: dict[str, list[dict[str, Any]]] = defaultdict(list)
    children_by_parent: dict[str, list[str]] = defaultdict(list)

    for relationship in relationships:
        relationship_type = relationship.get("relationship_type")
        sample_a = _ensure_relationship_member(str(relationship.get("sample_id_a")), target_members=target_members)
        sample_b = _ensure_relationship_member(str(relationship.get("sample_id_b")), target_members=target_members)
        key_a = _sample_key(sample_a)
        key_b = _sample_key(sample_b)
        if relationship_type == "parent_child":
            if key_a == key_b:
                raise HTTPException(status_code=400, detail="A member cannot be their own parent")
            edge_key = (key_a, key_b)
            if edge_key in parent_edges:
                raise HTTPException(status_code=400, detail=f"Duplicate parent-child relationship for {sample_a} and {sample_b}")
            parent_edges.add(edge_key)
            parent_role = str(relationship.get("role_a") or "parent")
            _validate_parent_role(
                parent=sample_a,
                child=sample_b,
                parent_role=parent_role,
                target_members=target_members,
            )
            parents_by_child[key_b].append({"sample_id": sample_a, "role": parent_role})
            children_by_parent[key_a].append(key_b)
        elif relationship_type == "couple":
            if key_a == key_b:
                raise HTTPException(status_code=400, detail="A couple relationship needs two different members")
            low_key, high_key = sorted((key_a, key_b))
            edge_key = (low_key, high_key)
            if edge_key in couple_edges:
                raise HTTPException(status_code=400, detail=f"Duplicate couple relationship for {sample_a} and {sample_b}")
            couple_edges.add(edge_key)
        elif relationship_type == "relative":
            if key_a == key_b:
                raise HTTPException(status_code=400, detail="A member cannot be related to themselves")
            low_key, high_key = sorted((key_a, key_b))
            edge_key = (low_key, high_key)
            if edge_key in relative_edges:
                raise HTTPException(status_code=400, detail=f"Duplicate relative link for {sample_a} and {sample_b}")
            relative_edges.add(edge_key)
        elif relationship_type == SAME_INDIVIDUAL_LINK:
            if key_a == key_b:
                raise HTTPException(status_code=400, detail="A sample is not linked to itself as the same individual")
            edge_key = (min(key_a, key_b), max(key_a, key_b))
            if edge_key in same_individual_edges:
                raise HTTPException(
                    status_code=400, detail=f"{sample_a} and {sample_b} are linked as the same individual twice"
                )
            same_individual_edges.add(edge_key)
        else:
            raise HTTPException(status_code=400, detail=f"Unsupported relationship type '{relationship_type}'")

    # A link of unknown degree between two members whose relationship is recorded says
    # less than the record, and would draw both.
    known_pairs = {tuple(sorted(edge)) for edge in parent_edges} | couple_edges
    for edge_key in sorted(relative_edges & known_pairs):
        sample_a, sample_b = (target_members[key]["sample_id"] for key in edge_key)
        raise HTTPException(
            status_code=400,
            detail=f"{sample_a} and {sample_b} are already linked as parent and child or as a couple",
        )
    _refuse_same_individual_conflicts(
        same_individual_edges,
        target_members=target_members,
        parents_by_child=parents_by_child,
        related_pairs=known_pairs | relative_edges,
    )

    for child_key, parents in parents_by_child.items():
        if len(parents) > 2:
            child = target_members[child_key]["sample_id"]
            raise HTTPException(status_code=400, detail=f"{child} cannot have more than two parents")
        father_count = sum(1 for parent in parents if parent["role"] == "father")
        mother_count = sum(1 for parent in parents if parent["role"] == "mother")
        if father_count > 1 or mother_count > 1:
            child = target_members[child_key]["sample_id"]
            raise HTTPException(status_code=400, detail=f"{child} has duplicate father or mother relationships")

    _refuse_parent_cycles(
        children_by_parent,
        target_members=target_members,
        person=person_of(same_individual_edges),
    )


def _refuse_parent_cycles(
    children_by_parent: Mapping[str, Collection[str]],
    *,
    target_members: Mapping[str, Mapping[str, Any]],
    person: Mapping[str, str],
) -> None:
    """Refuse parent-child links that come back to where they start, read per person (``person``:
    a sample by the person it is, its same-individual links read): A parent of C and C parent of
    B, where A and B are one person, is a person who is their own grandparent. Raises 400."""

    def of(key: str) -> str:
        return person.get(key, key)

    children_of: dict[str, set[str]] = defaultdict(set)
    for parent_key, child_keys in children_by_parent.items():
        children_of[of(parent_key)].update(of(child_key) for child_key in child_keys)
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(person_key: str) -> None:
        if person_key in visiting:
            sample_id = target_members[person_key]["sample_id"]
            raise HTTPException(status_code=400, detail=f"Parent-child relationships contain a cycle near {sample_id}")
        if person_key in visited:
            return
        visiting.add(person_key)
        for child_key in sorted(children_of.get(person_key, ())):
            visit(child_key)
        visiting.remove(person_key)
        visited.add(person_key)

    for member_key in target_members:
        if target_members[member_key].get("active"):
            visit(of(member_key))


# The parent role each sex refuses.
_PARENT_ROLE_REFUSED = {"female": "father", "male": "mother"}


def _named_samples(samples: Sequence[str]) -> str:
    return f"{', '.join(samples[:-1])} and {samples[-1]}"


def _refuse_same_individual_conflicts(
    edges: Collection[tuple[str, str]],
    *,
    target_members: Mapping[str, Mapping[str, Any]],
    parents_by_child: Mapping[str, Sequence[Mapping[str, Any]]],
    related_pairs: Collection[tuple[str, ...]],
) -> None:
    """Refuse a same-individual link between samples that differ on what the person is (the
    owner's decision of 2026-11-20), read over each group the links join (``edges``, of sample
    keys), directly or through another sample:

    - two samples of one person also recorded as relatives (``related_pairs``: parent and child,
      a couple, or of an unknown degree);
    - a child whose two recorded parents are samples of one person;
    - another known sex, clinical status or carrier status (``same_individual.PERSON_FIELDS``);
    - a known sex that contradicts the father or mother role one of the samples holds for a child;
    - another recorded father or mother, a person recorded as both, or more than two parents.

    A parent is read as the person it is: the two mothers recorded for two samples of one child
    may be two samples of one mother. Raises 400."""
    person = person_of(edges)

    def of(key: str) -> str:
        return person.get(key, key)

    def sample_id(key: str) -> str:
        return str(target_members[key]["sample_id"])

    for low_key, high_key in sorted(related_pairs):
        if of(low_key) == of(high_key):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"{sample_id(low_key)} and {sample_id(high_key)} are linked as the same individual and also as "
                    "relatives (parent and child, a couple, or of an unknown degree)"
                ),
            )
    for child_key, parents in sorted(parents_by_child.items()):
        parent_keys = [_sample_key(str(parent["sample_id"])) for parent in parents]
        for index, parent_key in enumerate(parent_keys):
            other_key = next((key for key in parent_keys[index + 1:] if of(key) == of(parent_key)), None)
            if other_key is not None:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"{sample_id(child_key)}'s parents {sample_id(parent_key)} and {sample_id(other_key)} "
                        "are linked as the same individual"
                    ),
                )
    for group in same_individual_groups(edges):
        named = _named_samples([sample_id(key) for key in group])
        conflict = person_value_conflict(target_members[key] for key in group)
        if conflict is not None:
            label, known = conflict
            raise HTTPException(
                status_code=400,
                detail=f"{named} are linked as the same individual but their {label} differs ({', '.join(known)})",
            )
        # The person's sex, known on one of its samples, holds for every sample: none of them is a
        # father of a child if she is female, or a mother if he is male.
        sex = next(
            (str(target_members[key]["sex"]) for key in group if target_members[key].get("sex") in _PARENT_ROLE_REFUSED),
            None,
        )
        for child_key, parents in sorted(parents_by_child.items()):
            for parent in parents:
                parent_key = _sample_key(str(parent["sample_id"]))
                if sex is not None and parent_key in group and parent.get("role") == _PARENT_ROLE_REFUSED[sex]:
                    raise HTTPException(
                        status_code=400,
                        detail=(
                            f"{sample_id(parent_key)} cannot be recorded as {parent['role']} of {sample_id(child_key)} "
                            f"because {named} are linked as the same individual and their sex is {sex}"
                        ),
                    )
        recorded = [
            (of(_sample_key(str(parent["sample_id"]))), str(parent.get("role") or "parent"))
            for key in group
            for parent in parents_by_child.get(key, ())
        ]
        by_role = {role: {parent for parent, held in recorded if held == role} for role in ("father", "mother")}
        for role, parents_in_role in by_role.items():
            if len(parents_in_role) > 1:
                raise HTTPException(
                    status_code=400,
                    detail=f"{named} are linked as the same individual but another {role} is recorded for each",
                )
        if by_role["father"] & by_role["mother"]:
            raise HTTPException(
                status_code=400,
                detail=f"{named} are linked as the same individual but one person is recorded as their father and their mother",
            )
        if len({parent for parent, _role in recorded}) > 2:
            raise HTTPException(
                status_code=400,
                detail=f"{named} are linked as the same individual but more than two parents are recorded for them",
            )


def refuse_package_same_individual_conflicts(
    members: Sequence[Mapping[str, Any]], relationships: Sequence[Mapping[str, Any]]
) -> None:
    """The same-individual links of a package that makes a new family (``members`` and
    ``relationships`` as ``family_package_registration`` makes them), checked as an edit checks
    them (``_refuse_same_individual_conflicts``, and the parent-child links read per person,
    ``_refuse_parent_cycles``). Raises 400."""
    target_members = {_sample_key(str(member["sample_id"])): {**member, "active": True} for member in members}
    edges: set[tuple[str, str]] = set()
    related_pairs: set[tuple[str, ...]] = set()
    parents_by_child: dict[str, list[dict[str, Any]]] = defaultdict(list)
    children_by_parent: dict[str, list[str]] = defaultdict(list)
    for link in relationships:
        key_a, key_b = _sample_key(str(link["sample_id_a"])), _sample_key(str(link["sample_id_b"]))
        if not {key_a, key_b} <= target_members.keys() or key_a == key_b:
            continue
        pair = (min(key_a, key_b), max(key_a, key_b))
        if link.get("relationship_type") == SAME_INDIVIDUAL_LINK:
            edges.add(pair)
            continue
        related_pairs.add(pair)
        if link.get("relationship_type") == "parent_child":
            parents_by_child[key_b].append({"sample_id": link["sample_id_a"], "role": link.get("role_a") or "parent"})
            children_by_parent[key_a].append(key_b)
    if not edges:
        return
    _refuse_same_individual_conflicts(
        edges, target_members=target_members, parents_by_child=parents_by_child, related_pairs=related_pairs
    )
    _refuse_parent_cycles(children_by_parent, target_members=target_members, person=person_of(edges))


def _pedigree_text_from_target(
    *,
    family_id: str,
    target_members: dict[str, dict[str, Any]],
    relationships: list[dict[str, Any]],
) -> str:
    parents_by_child: dict[str, dict[str, str | None]] = defaultdict(lambda: {"father": None, "mother": None})
    generic_parents: dict[str, list[str]] = defaultdict(list)
    for relationship in relationships:
        if relationship.get("relationship_type") != "parent_child":
            continue
        parent = str(relationship["sample_id_a"])
        child = str(relationship["sample_id_b"])
        parent_key = _sample_key(parent)
        child_key = _sample_key(child)
        role = str(relationship.get("role_a") or "parent")
        parent_sex = str(target_members[parent_key].get("sex") or "und")
        if role == "father" or (role == "parent" and parent_sex == "male"):
            parents_by_child[child_key]["father"] = parent
        elif role == "mother" or (role == "parent" and parent_sex == "female"):
            parents_by_child[child_key]["mother"] = parent
        else:
            generic_parents[child_key].append(parent)

    for child_key, other_parents in generic_parents.items():
        for parent in other_parents:
            if parents_by_child[child_key]["father"] is None:
                parents_by_child[child_key]["father"] = parent
            elif parents_by_child[child_key]["mother"] is None:
                parents_by_child[child_key]["mother"] = parent

    lines: list[str] = []
    active_members = [
        row
        for row in target_members.values()
        if row.get("active")
    ]
    for row in sorted(active_members, key=lambda item: str(item["sample_id"]).lower()):
        sample_id = str(row["sample_id"])
        parents = parents_by_child[_sample_key(sample_id)]
        lines.append(
            " ".join(
                [
                    family_id,
                    sample_id,
                    parents.get("father") or "0",
                    parents.get("mother") or "0",
                    _sex_code_from_label(str(row.get("sex") or "und")),
                    _phenotype_code_from_clinical_status(str(row.get("clinical_status") or "unknown")),
                ]
            )
        )
    return "\n".join(lines)


def _relationship_key(relationship: dict[str, Any]) -> tuple[Any, ...]:
    """What a link is, for telling whether a change of the family's pedigree changes its links:
    its type, its samples and roles, and its metadata. Not what made it (``source``): saving the
    members editor over a package's links, or a package naming a link the editor made, is no
    change, and writes no structure version."""
    metadata_key = json.dumps(relationship.get("metadata") or {}, sort_keys=True, default=str)
    if relationship.get("relationship_type") == SAME_INDIVIDUAL_LINK:
        sample_keys = sorted([
            _sample_key(str(relationship.get("sample_id_a"))),
            _sample_key(str(relationship.get("sample_id_b"))),
        ])
        return (SAME_INDIVIDUAL_LINK, *sample_keys, metadata_key)
    if relationship.get("relationship_type") == "relative":
        return (
            "relative",
            _sample_key(str(relationship.get("sample_id_a"))),
            _sample_key(str(relationship.get("sample_id_b"))),
            metadata_key,
        )
    if relationship.get("relationship_type") == "couple":
        partner_keys = sorted([
            _sample_key(str(relationship.get("sample_id_a"))),
            _sample_key(str(relationship.get("sample_id_b"))),
        ])
        return ("couple", *partner_keys, metadata_key)
    return (
        "parent_child",
        _sample_key(str(relationship.get("sample_id_a"))),
        _sample_key(str(relationship.get("sample_id_b"))),
        relationship.get("role_a") or "parent",
        metadata_key,
    )


def _nonzero_counts(counts: dict[str, int]) -> dict[str, int]:
    return {
        data_type: count
        for data_type, count in counts.items()
        if count > 0
    }


async def _insert_new_member(
    session: AsyncSession,
    *,
    family_uuid: str,
    member: dict[str, Any],
) -> None:
    sample_result = await session.execute(
        text(
            """
            INSERT INTO samples (sample_id, family_id, sex, tissue, metadata)
            VALUES (
                :sample_id,
                CAST(:family_uuid AS uuid),
                :sex,
                :tissue,
                '{}'::jsonb
            )
            RETURNING id::text AS sample_uuid
            """
        ),
        {
            "sample_id": member["sample_id"],
            "family_uuid": family_uuid,
            "sex": member["sex"],
            "tissue": member.get("tissue"),
        },
    )
    member["sample_uuid"] = str(sample_result.scalar_one())
    await session.execute(
        text(
            """
            INSERT INTO family_members (
                family_id,
                sample_id,
                role,
                clinical_status,
                carrier_status,
                carrier_type,
                carrier_evidence,
                affected,
                active
            )
            VALUES (
                CAST(:family_uuid AS uuid),
                CAST(:sample_uuid AS uuid),
                :role,
                :clinical_status,
                :carrier_status,
                :carrier_type,
                CAST(:carrier_evidence AS jsonb),
                :affected,
                TRUE
            )
            """
        ),
        {
            "family_uuid": family_uuid,
            "sample_uuid": member["sample_uuid"],
            "role": member["role"],
            "clinical_status": member["clinical_status"],
            "carrier_status": member["carrier_status"],
            "carrier_type": member["carrier_type"],
            "carrier_evidence": json.dumps(member.get("carrier_evidence") or {}),
            "affected": member["clinical_status"] == "affected",
        },
    )
    await session.execute(
        text(
            """
            INSERT INTO sample_projects (sample_id, project_id)
            SELECT CAST(:sample_uuid AS uuid), project_id
            FROM family_projects
            WHERE family_id = CAST(:family_uuid AS uuid)
            ON CONFLICT DO NOTHING
            """
        ),
        {
            "sample_uuid": member["sample_uuid"],
            "family_uuid": family_uuid,
        },
    )


async def _update_member_row(
    session: AsyncSession,
    *,
    member: dict[str, Any],
) -> None:
    await session.execute(
        text(
            """
            UPDATE samples
            SET sex = :sex,
                tissue = :tissue
            WHERE id = CAST(:sample_uuid AS uuid)
            """
        ),
        {
            "sample_uuid": member["sample_uuid"],
            "sex": member["sex"],
            "tissue": member.get("tissue"),
        },
    )
    await session.execute(
        text(
            """
            UPDATE family_members
            SET role = :role,
                clinical_status = :clinical_status,
                carrier_status = :carrier_status,
                carrier_type = :carrier_type,
                carrier_evidence = CAST(:carrier_evidence AS jsonb),
                affected = :affected,
                active = :active,
                updated_at = timezone('utc', now())
            WHERE family_id = CAST(:family_uuid AS uuid)
              AND sample_id = CAST(:sample_uuid AS uuid)
            """
        ),
        {
            "family_uuid": member["family_uuid"],
            "sample_uuid": member["sample_uuid"],
            "role": member["role"],
            "clinical_status": member["clinical_status"],
            "carrier_status": member["carrier_status"],
            "carrier_type": member["carrier_type"],
            "carrier_evidence": json.dumps(member.get("carrier_evidence") or {}),
            "affected": member["clinical_status"] == "affected",
            "active": bool(member.get("active")),
        },
    )


async def _replace_relationship_rows(
    session: AsyncSession,
    *,
    family_uuid: str,
    target_members: dict[str, dict[str, Any]],
    relationships: list[dict[str, Any]],
) -> None:
    await session.execute(
        text(
            """
            UPDATE family_relationships
            SET active = FALSE
            WHERE family_id = CAST(:family_uuid AS uuid)
              AND active
            """
        ),
        {"family_uuid": family_uuid},
    )
    if not relationships:
        return
    params = []
    for relationship in relationships:
        sample_a = target_members[_sample_key(str(relationship["sample_id_a"]))]
        sample_b = target_members[_sample_key(str(relationship["sample_id_b"]))]
        params.append(
            {
                "family_uuid": family_uuid,
                "relationship_type": relationship["relationship_type"],
                "sample_uuid_a": sample_a["sample_uuid"],
                "sample_uuid_b": sample_b["sample_uuid"],
                "role_a": relationship.get("role_a"),
                "role_b": relationship.get("role_b"),
                "source": relationship.get("source") or "manual",
                "metadata": json.dumps(relationship.get("metadata") or {}),
            }
        )
    await session.execute(
        text(
            """
            INSERT INTO family_relationships (
                family_id,
                relationship_type,
                sample_id_a,
                sample_id_b,
                role_a,
                role_b,
                source,
                metadata
            )
            VALUES (
                CAST(:family_uuid AS uuid),
                :relationship_type,
                CAST(:sample_uuid_a AS uuid),
                CAST(:sample_uuid_b AS uuid),
                :role_a,
                :role_b,
                :source,
                CAST(:metadata AS jsonb)
            )
            """
        ),
        params,
    )


def _warning_payload(
    *,
    added_sample_ids: list[str],
    removed_sample_ids: list[str],
    status_changed: bool,
    structure_changed: bool,
    relationships_changed: bool,
    cleared_data_counts: dict[str, int] | None = None,
) -> tuple[list[str], list[str]]:
    warnings: list[str] = []
    stale_scopes: list[str] = []
    cleared_counts = _nonzero_counts(cleared_data_counts or {})
    clear_stated = False
    if added_sample_ids:
        warnings.append("New family members have no genomic tracks until sample data are imported.")
        stale_scopes.append("sample-data")
    if removed_sample_ids:
        if cleared_counts:
            warnings.append("Removed family members are inactive and previously imported genomic data was cleared for reload.")
            clear_stated = True
        else:
            warnings.append("Removed family members are inactive; imported genomic datasets were preserved.")
        stale_scopes.append("sample-data")
    if relationships_changed:
        if cleared_counts:
            warnings.append("Relationship-dependent data was cleared; reload genomic datasets before review.")
            clear_stated = True
        else:
            warnings.append("Relationship-dependent analyses were marked stale; imported genomic datasets were preserved.")
        stale_scopes.extend(["segregation", "haplotypes", "phasing"])
    elif structure_changed:
        if cleared_counts:
            warnings.append("Family structure changed and genomic data was cleared; reload datasets before review.")
            clear_stated = True
        else:
            warnings.append("Family structure metadata changed; relationship-dependent outputs were marked stale without reloading raw datasets.")
        stale_scopes.extend(["segregation", "haplotypes"])
    if status_changed:
        warnings.append("Phenotype and carrier labels were updated; downstream interpretation views were marked stale without reloading raw datasets.")
        stale_scopes.append("variant-interpretation")
    if cleared_counts:
        # The imported data is gone, whatever else changed: it has to be imported again,
        # and the response says so even when the request changed nothing else.
        if not clear_stated:
            warnings.append("Imported genomic data was cleared; reload the datasets before review.")
        stale_scopes.append("sample-data")
    deduped_scopes = list(dict.fromkeys(stale_scopes))
    return warnings, deduped_scopes


async def update_family_structure_for_admin(
    session: AsyncSession,
    *,
    family_id: str,
    update: FamilyStructureUpdate,
    user: CurrentUser,
    renamed_members: Mapping[str, str] | None = None,
    source: str = STRUCTURE_EDIT,
) -> FamilyStructureUpdateOut:
    """Change a family's members and relationships, store the result as its next structure
    version and record the change, with what each changed member and link was and is, on
    the family's clinical audit trail, as made through ``source`` (an edit of the family's
    structure, or a package import, ``take_package_pedigree``).

    ``renamed_members`` maps the new sample ID of each member the caller renamed in this
    transaction (a member edit) to its old one, so the audit event names the rename.

    A change that clears the family's genomic data deletes its ClickHouse data last, just
    before its commit, and marks the family before that, for each of its datasets held
    there (``FamilyDeletion``): a commit that fails, or a process that stops,
    after the deletes brings the family back without that data, marked. The commit removes
    the mark; a change that fails removes it, or leaves it listing what the deletes it began
    may have left missing."""
    deletions: list[FamilyDeletion] = []
    try:
        return await _update_family_structure(
            session,
            family_id=family_id,
            update=update,
            user=user,
            renamed_members=renamed_members,
            deletions=deletions,
            source=source,
        )
    except Exception:
        await end_failed_deletions(session, deletions)
        raise


async def _update_family_structure(
    session: AsyncSession,
    *,
    family_id: str,
    update: FamilyStructureUpdate,
    user: CurrentUser,
    renamed_members: Mapping[str, str] | None,
    deletions: list[FamilyDeletion],
    source: str = STRUCTURE_EDIT,
) -> FamilyStructureUpdateOut:
    # A member's new sample ID is written before this update, which then names the member by
    # it (update_family_structure_with_renames_for_admin): one still here would go unwritten.
    if any(member.new_sample_id for member in update.members):
        raise ValueError("A member's new_sample_id is applied before the structure update")
    family_row = await get_accessible_family_mapping(session, family_id, user)
    family_uuid = str(family_row["id"])
    # One change of the family's pedigree at a time, from before its state is read until
    # the change commits, so its audit event's before is what it replaced. A clear of
    # the imported data takes the family's variant-write locks first, in the order every
    # writer that holds both takes them.
    if update.clear_existing_genomic_data:
        await lock_family_variant_writes(session, family_uuid, VARIANT_TYPES)
    await lock_family_pedigree(session, str(family_row["family_id"]))
    current_version = await _fetch_current_structure_version(session, family_uuid=family_uuid)
    if update.expected_structure_version is not None and update.expected_structure_version != current_version:
        raise HTTPException(
            status_code=409,
            detail=f"Family structure changed since it was loaded; current version is {current_version}",
        )

    update_dicts = [
        {**member.model_dump(exclude_unset=True), "sample_id": _clean_sample_id(member.sample_id)}
        for member in update.members
    ]
    remove_members = [_clean_sample_id(sample_id, field_name="remove_members") for sample_id in update.remove_members]
    _validate_member_updates(
        add_members=update.add_members,
        updates=update_dicts,
        remove_members=remove_members,
    )

    current_members = await _fetch_family_member_rows(session, family_uuid=family_uuid)
    current_relationships = await _fetch_current_relationship_rows(session, family_uuid=family_uuid)
    # The pedigree as it was, for the change's clinical audit event: a member the caller
    # renamed earlier in this change is read under its new ID, and put back under its old one.
    pedigree_before = pedigree_before_renames(
        pedigree_state(current_members.values(), current_relationships), renamed_members or {}
    )
    target_members = {key: dict(row) for key, row in current_members.items()}
    # Track which members actually changed so only they are re-written below —
    # avoids re-UPDATEing every member (2 UPDATEs each) and bumping updated_at on
    # unchanged rows for a single-field edit.
    dirty_member_keys: set[str] = set()

    new_member_payloads = [_member_payload(member, family_uuid=family_uuid) for member in update.add_members]
    true_new_members: list[dict[str, Any]] = []
    added_sample_ids: list[str] = []
    reactivated_sample_ids: list[str] = []
    for member in new_member_payloads:
        key = _sample_key(member["sample_id"])
        existing = target_members.get(key)
        if existing and existing.get("active"):
            raise HTTPException(status_code=409, detail=f"Family member '{member['sample_id']}' already exists")
        if existing and not existing.get("active"):
            member["sample_uuid"] = existing["sample_uuid"]
            member["is_new"] = False
            target_members[key] = {**existing, **member, "active": True}
            reactivated_sample_ids.append(member["sample_id"])
            dirty_member_keys.add(key)
        else:
            target_members[key] = member
            true_new_members.append(member)
            added_sample_ids.append(member["sample_id"])
            dirty_member_keys.add(key)

    conflicts = await _sample_id_conflicts(
        session,
        sample_ids=[member["sample_id"] for member in true_new_members],
    )
    if conflicts:
        conflicting_ids = ", ".join(sorted({str(row["sample_id"]) for row in conflicts}))
        raise HTTPException(status_code=409, detail=f"Sample id already exists: {conflicting_ids}")

    status_changed = False
    structure_changed = bool(new_member_payloads)
    removed_sample_ids: list[str] = []
    for update_fields in update_dicts:
        sample_id = _clean_sample_id(str(update_fields["sample_id"]))
        key = _sample_key(sample_id)
        target = target_members.get(key)
        if target is None:
            raise HTTPException(status_code=404, detail=f"Family member '{visible(sample_id)}' not found")
        was_active = bool(target.get("active"))
        held = dict(target)
        changed_status, changed_structure = _apply_member_update(target, update_fields)
        status_changed = status_changed or changed_status
        structure_changed = structure_changed or changed_structure
        if target != held:
            dirty_member_keys.add(key)
        if was_active and not target.get("active"):
            removed_sample_ids.append(str(target["sample_id"]))

    for sample_id in remove_members:
        key = _sample_key(sample_id)
        target = target_members.get(key)
        if target is None:
            raise HTTPException(status_code=404, detail=f"Family member '{visible(sample_id)}' not found")
        if target.get("active"):
            dirty_member_keys.add(key)
            if str(target["sample_id"]) not in removed_sample_ids:
                removed_sample_ids.append(str(target["sample_id"]))
                structure_changed = True
        target["active"] = False

    active_members = [row for row in target_members.values() if row.get("active")]
    if not active_members:
        raise HTTPException(status_code=400, detail="A family must have at least one active member")
    active_probands = [row["sample_id"] for row in active_members if row.get("role") == "proband"]
    if len(active_probands) > 1:
        raise HTTPException(status_code=400, detail="A family can have only one active proband")

    if update.relationships is not None:
        target_relationships = _relationship_rows_from_payload(
            update, target_members=target_members, current_relationships=current_relationships
        )
    else:
        target_relationships = [
            relationship
            for relationship in current_relationships
            if target_members.get(_sample_key(str(relationship["sample_id_a"])), {}).get("active")
            and target_members.get(_sample_key(str(relationship["sample_id_b"])), {}).get("active")
        ]
    _validate_relationship_graph(target_relationships, target_members=target_members)

    current_relationship_keys = {_relationship_key(relationship) for relationship in current_relationships}
    target_relationship_keys = {_relationship_key(relationship) for relationship in target_relationships}
    relationships_changed = current_relationship_keys != target_relationship_keys
    data_counts: dict[str, int] = {}
    cleared_data_counts: dict[str, int] = {}
    # The assemblies whose ClickHouse data the clear deletes, last.
    cleared_assemblies: list[str] = []
    # The change's deletion of the family's ClickHouse data, marked before it.
    deletion: FamilyDeletion | None = None
    if update.clear_existing_genomic_data:
        data_counts = await _family_genomic_data_counts(session, family_uuid=family_uuid)
        if _nonzero_counts(data_counts):
            cleared_data_counts, cleared_assemblies = await _clear_family_genomic_data(
                session, family_uuid=family_uuid
            )
    if cleared_assemblies:
        # Before the change locks the family row (its pedigree's update below): the mark is
        # committed on a connection of its own.
        deletion = await FamilyDeletion.begin(
            session,
            family_uuid=family_uuid,
            family_id=str(family_row["family_id"]),
            reaches=[
                DataReach(SMALL_VARIANT_DATA),
                DataReach(STRUCTURAL_VARIANT_DATA),
                DataReach(INTERVAL_TRACK_DATA),
            ],
        )
        deletions.append(deletion)

    for member in true_new_members:
        await _insert_new_member(session, family_uuid=family_uuid, member=member)
    for key, member in target_members.items():
        if key not in dirty_member_keys:
            continue
        if member.get("sample_uuid") is None:
            raise HTTPException(status_code=500, detail=f"Missing sample id for '{member['sample_id']}'")
        await _update_member_row(session, member=member)

    if relationships_changed:
        await _replace_relationship_rows(
            session,
            family_uuid=family_uuid,
            target_members=target_members,
            relationships=target_relationships,
        )
    pedigree = _pedigree_text_from_target(
        family_id=str(family_row["family_id"]),
        target_members=target_members,
        relationships=target_relationships,
    )
    warnings, stale_scopes = _warning_payload(
        added_sample_ids=[*added_sample_ids, *reactivated_sample_ids],
        removed_sample_ids=removed_sample_ids,
        status_changed=status_changed,
        structure_changed=structure_changed,
        relationships_changed=relationships_changed,
        cleared_data_counts=cleared_data_counts,
    )
    # `derived_data_status` is built whole rather than with a nested jsonb_set: that returns
    # its input unchanged when the parent key is missing, as it is until the first marker.
    await session.execute(
        text(
            """
            UPDATE families
            SET pedigree = :pedigree,
                metadata = CASE
                    WHEN :stale_scopes = '[]' THEN metadata
                    ELSE jsonb_set(
                        COALESCE(metadata, '{}'::jsonb),
                        '{derived_data_status}',
                        CASE
                            WHEN jsonb_typeof(metadata -> 'derived_data_status') = 'object'
                                THEN metadata -> 'derived_data_status'
                            ELSE '{}'::jsonb
                        END
                        || jsonb_build_object(
                            'family_metadata', jsonb_build_object(
                                'state', 'stale',
                                'reason', CAST(:reason AS text),
                                'scopes', CAST(:stale_scopes AS jsonb),
                                'raw_datasets_preserved', CAST(:raw_datasets_preserved AS boolean),
                                'updated_at', timezone('utc', now())
                            ),
                            'updated_at', timezone('utc', now())
                        ),
                        TRUE
                    )
                END
            WHERE id = CAST(:family_uuid AS uuid)
            """
        ),
        {
            "family_uuid": family_uuid,
            "pedigree": pedigree,
            "reason": update.change_reason or "family_structure_metadata_updated",
            "stale_scopes": json.dumps(stale_scopes),
            # False once this update deleted imported data (clear_existing_genomic_data).
            "raw_datasets_preserved": not _nonzero_counts(cleared_data_counts),
        },
    )

    await _record_family_structure_version(
        session,
        family_uuid=family_uuid,
        family_identifier=str(family_row["family_id"]),
        created_by=str(user.id),
        change=pedigree_change_by(
            user,
            source=source,
            before=pedigree_before,
            renamed=renamed_members,
            reason=update.change_reason,
        ),
        metadata={
            "reason": update.change_reason,
            "warnings": warnings,
            "stale_analysis_scopes": stale_scopes,
            "data_counts_before_change": data_counts,
            "cleared_data_counts": cleared_data_counts,
        },
    )
    # ClickHouse has no transactions: its data goes once everything else of the change is
    # written, just before the commit, so a write that fails before this leaves the family's
    # variants and tracks with the family the rollback brings back. The mark goes with the
    # commit.
    await _delete_family_clickhouse_data(family_uuid, cleared_assemblies, deletion)
    if deletion is not None:
        await deletion.finished(session)
    await session.commit()
    family = await get_family_record(session, family_id, user)
    return FamilyStructureUpdateOut(
        family=family,
        warnings=warnings,
        stale_analysis_scopes=stale_scopes,
        data_counts=data_counts,
        cleared_data_counts=cleared_data_counts,
    )


def _link_identity(relationship: Mapping[str, Any]) -> tuple[str, ...]:
    """What makes two relationship rows one link, as ``_validate_relationship_graph`` counts
    them: a parent and its child, or the unordered pair of a couple, of a link of unknown degree
    or of two samples of one person. Whatever their source, roles and metadata: the package's
    link and the family's of one pair are one link."""
    kind = str(relationship.get("relationship_type") or "")
    ends = (_sample_key(str(relationship.get("sample_id_a"))), _sample_key(str(relationship.get("sample_id_b"))))
    return (kind, *ends) if kind == "parent_child" else (kind, *sorted(ends))


def _link_payload(
    links: Sequence[Mapping[str, Any]],
) -> FamilyStructureRelationshipsUpdate:
    """Relationship rows (``relationship_type``, ``sample_id_a``/``_b``, ``role_a``, ``metadata``)
    as a structure update names them, each link once (``_link_identity``): its first row."""
    parent_child: list[FamilyStructureParentChildUpdate] = []
    couples: list[FamilyStructureCoupleUpdate] = []
    relatives: list[FamilyStructureRelativeUpdate] = []
    same_individual: list[FamilyStructureSameIndividualUpdate] = []
    seen: set[tuple[str, ...]] = set()
    for link in links:
        key = _link_identity(link)
        if key in seen:
            continue
        seen.add(key)
        kind = link.get("relationship_type")
        metadata = dict(_json_metadata(link.get("metadata")))
        if kind == "parent_child":
            role = link.get("role_a")
            parent_child.append(
                FamilyStructureParentChildUpdate(
                    parent=str(link["sample_id_a"]),
                    child=str(link["sample_id_b"]),
                    parent_role=role if role in ("father", "mother") else "parent",
                    metadata=metadata,
                )
            )
        elif kind == "couple":
            context = metadata.pop("context", None)
            couples.append(
                FamilyStructureCoupleUpdate(
                    partners=[str(link["sample_id_a"]), str(link["sample_id_b"])],
                    context=str(context) if context else None,
                    metadata=metadata,
                )
            )
        elif kind == "relative":
            relatives.append(
                FamilyStructureRelativeUpdate(
                    related_to=str(link["sample_id_a"]), member=str(link["sample_id_b"]), metadata=metadata
                )
            )
        elif kind == SAME_INDIVIDUAL_LINK:
            same_individual.append(
                FamilyStructureSameIndividualUpdate(
                    samples=[str(link["sample_id_a"]), str(link["sample_id_b"])], metadata=metadata
                )
            )
    return FamilyStructureRelationshipsUpdate(
        parent_child=parent_child, couples=couples, relatives=relatives, same_individual=same_individual
    )


def _json_metadata(value: Any) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return value
    if isinstance(value, str) and value.strip():
        try:
            loaded = json.loads(value)
        except ValueError:
            return {}
        return loaded if isinstance(loaded, Mapping) else {}
    return {}


def _package_member_fields(member: Mapping[str, Any]) -> dict[str, Any]:
    """A package member (``family_package_manifest._ped_members_for_import``) as a structure
    update names its fields. Its tissue only when the package names one: a package that names
    none leaves a member's recorded tissue as it is."""
    tissue = member.get("tissue")
    return {
        **({"tissue": tissue} if tissue is not None else {}),
        "sample_id": str(member["sample_id"]),
        "sex": member.get("sex") if member.get("sex") in SEX_VALUES else "und",
        "role": member.get("role") if member.get("role") in MEMBER_ROLES else "relative",
        "clinical_status": member.get("clinical_status")
        if member.get("clinical_status") in CLINICAL_STATUS_VALUES
        else "unknown",
        "carrier_status": member.get("carrier_status")
        if member.get("carrier_status") in CARRIER_STATUS_VALUES
        else "unknown",
        "carrier_type": member.get("carrier_type") or None,
        "carrier_evidence": dict(member.get("carrier_evidence") or {}),
    }


async def take_package_pedigree(
    session: AsyncSession,
    *,
    family_id: str,
    members: Sequence[Mapping[str, Any]],
    relationships: Sequence[Mapping[str, Any]],
    user: CurrentUser,
    replace: bool,
    kept: Collection[str] = (),
    merge: bool = False,
) -> FamilyStructureUpdateOut | None:
    """Give the existing family ``family_id`` the pedigree of a package an import reads: its
    ``members`` and ``relationships`` (as ``family_package_registration`` makes them for a new
    family), as a structure change made by a package import (``PACKAGE_IMPORT``), through
    ``update_family_structure_for_admin``: the next structure version, the change on the family's
    clinical audit trail, and its analyses marked stale. Returns None when nothing changes.

    - ``replace=False`` (an update): the members the family lacks are added, with the package's
      links that name one of them; the family's members and links stay as they are. The members
      the family holds agree with the package's (``family_member_differences``).
    - ``replace=True`` (an overwrite) of a family that holds only this analysis: the package's
      members and links become the family's: a member the family lacks is added (one it holds
      inactive is made active again), one it holds takes the package's sex, role and statuses (and
      its tissue, where the package names one), one
      the package lacks is made inactive (its data stays, as a structure edit leaves it), and the
      links are the package's.

    ``merge``: the family holds another analysis (a monogenic and a conventional NIPT of one
    pregnancy, each with its own package; ``family_package_registration.other_analyses_of``), whose
    members keep every value the family knows (the owner's decision of 2026-11-20). Then, in either
    mode, a member the family holds keeps its sex, role, statuses and links: the package fills a sex
    or a tissue the family does not know and adds the links the family lacks, but none that gives a child a
    second father or mother (``family_member_differences`` refused a package that names another one
    before the import marked the family); the statuses are the registration's to fill
    (``_register_package_samples``). ``kept``: the members the import keeps though the package does
    not list them (every active member but those only this analysis's record lists). An overwrite
    leaves them active with their links, and makes inactive only a member the package lacks that
    the import does not keep, with its links.

    The same-individual links are always given (``same_individual``): an update adds the package's
    that name a member it adds to the family's.

    The change is made against the structure version read here: a change made since refuses it
    (409), as for an edit. A member's sample ID held by another family refuses it (409)."""
    family_row = await get_accessible_family_mapping(session, family_id, user)
    family_uuid = str(family_row["id"])
    version = await _fetch_current_structure_version(session, family_uuid=family_uuid)
    held = await _fetch_family_member_rows(session, family_uuid=family_uuid)
    active = {key for key, row in held.items() if row.get("active")}
    package = {_sample_key(str(member["sample_id"])): _package_member_fields(member) for member in members}
    added = [fields for key, fields in package.items() if key not in active]
    added_keys = {_sample_key(fields["sample_id"]) for fields in added}
    if merge:
        return await _merge_package_pedigree(
            session,
            family_id=family_id,
            family_uuid=family_uuid,
            version=version,
            held=held,
            package=package,
            added=added,
            relationships=relationships,
            user=user,
            replace=replace,
            kept=kept,
        )
    updates: list[FamilyStructureMemberUpdate] = []
    removed: list[str] = []
    if replace:
        updates = [FamilyStructureMemberUpdate(**fields) for key, fields in package.items() if key in active]
        removed = [str(row["sample_id"]) for key, row in held.items() if key in active and key not in package]
        links = list(relationships)
    else:
        current = await _fetch_current_relationship_rows(session, family_uuid=family_uuid)
        links = [
            *(link for link in current if link.get("relationship_type") != "relative"),
            *(
                link
                for link in relationships
                if link.get("relationship_type") != "relative"
                and (
                    _sample_key(str(link["sample_id_a"])) in added_keys
                    or _sample_key(str(link["sample_id_b"])) in added_keys
                )
            ),
        ]
    if not added and not removed and not replace:
        return None
    payload = _link_payload(links)
    update = FamilyStructureUpdate(
        expected_structure_version=version,
        change_reason=(
            "A package import made the package's members the family's pedigree (overwrite)."
            if replace
            else "A package import added the package's members the family lacked (update)."
        ),
        add_members=[FamilyStructureMemberCreate(**fields) for fields in added],
        members=updates,
        remove_members=removed,
        # An update keeps the family's links of unknown degree; an overwrite takes the package's.
        relationships=payload if replace else payload.model_copy(update={"relatives": None}),
    )
    return await update_family_structure_for_admin(
        session, family_id=family_id, update=update, user=user, source=PACKAGE_IMPORT
    )


def _unknown_values_filled(held: Mapping[str, Any], package: Mapping[str, Any]) -> dict[str, Any]:
    """The sex and the tissue a package gives a member that the family holds without one: what a
    merge fills (``_merge_package_pedigree``), each value the family knows kept."""
    filled: dict[str, Any] = {}
    if held.get("sex") not in ("male", "female") and package.get("sex") in ("male", "female"):
        filled["sex"] = package["sex"]
    if held.get("tissue") is None and package.get("tissue") is not None:
        filled["tissue"] = package["tissue"]
    return filled


async def _merge_package_pedigree(
    session: AsyncSession,
    *,
    family_id: str,
    family_uuid: str,
    version: int,
    held: Mapping[str, Mapping[str, Any]],
    package: Mapping[str, Mapping[str, Any]],
    added: Sequence[Mapping[str, Any]],
    relationships: Sequence[Mapping[str, Any]],
    user: CurrentUser,
    replace: bool,
    kept: Collection[str],
) -> FamilyStructureUpdateOut | None:
    """``take_package_pedigree`` for a family that holds another analysis (``merge``): the members
    the family lacks added, the sexes it does not know filled, the package's links it lacks added
    (never a second father or mother of a child), its own members and links kept; an overwrite
    makes inactive the members the package lacks that the import does not keep (``kept``), with
    their links. None when nothing changes."""
    active = {key for key, row in held.items() if row.get("active")}
    kept_keys = {_sample_key(sample_id) for sample_id in kept}
    removed = (
        [str(row["sample_id"]) for key, row in held.items() if key in active and key not in package and key not in kept_keys]
        if replace
        else []
    )
    removed_keys = {_sample_key(sample_id) for sample_id in removed}
    updates = [
        FamilyStructureMemberUpdate(sample_id=str(fields["sample_id"]), **filled)
        for key, fields in package.items()
        if key in active and (filled := _unknown_values_filled(held[key], fields))
    ]

    def ends(link: Mapping[str, Any]) -> set[str]:
        return {_sample_key(str(link["sample_id_a"])), _sample_key(str(link["sample_id_b"]))}

    current = [
        link for link in await _fetch_current_relationship_rows(session, family_uuid=family_uuid) if not ends(link) & removed_keys
    ]
    known = {_link_identity(link) for link in current}
    parents = {
        (_sample_key(str(link["sample_id_b"])), link.get("role_a"))
        for link in current
        if link.get("relationship_type") == "parent_child" and link.get("role_a") in ("father", "mother")
    }
    new_links: list[Mapping[str, Any]] = []
    for link in relationships:
        identity = _link_identity(link)
        if identity in known or ends(link) & removed_keys:
            continue
        if link.get("relationship_type") == "parent_child" and link.get("role_a") in ("father", "mother"):
            parent_of = (_sample_key(str(link["sample_id_b"])), link.get("role_a"))
            if parent_of in parents:
                continue
            parents.add(parent_of)
        known.add(identity)
        new_links.append(link)
    if not added and not removed and not updates and not new_links:
        return None
    update = FamilyStructureUpdate(
        expected_structure_version=version,
        change_reason=(
            "A package import of one of the family's analyses added the package's members and links the family "
            "lacked and filled the values it did not know, keeping its other analyses' members and values"
            + (
                "; the members only this analysis listed that the package lacks were made inactive (overwrite)."
                if replace
                else " (update)."
            )
        ),
        add_members=[FamilyStructureMemberCreate(**fields) for fields in added],
        members=updates,
        remove_members=removed,
        relationships=_link_payload([*current, *new_links]),
    )
    return await update_family_structure_for_admin(
        session, family_id=family_id, update=update, user=user, source=PACKAGE_IMPORT
    )
