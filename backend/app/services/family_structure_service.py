from __future__ import annotations

import json
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from fastapi import HTTPException
from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import (
    FamilyStructureUpdate,
    FamilyStructureUpdateOut,
)
from .access_control import CurrentUser
from .clickhouse_family_cleanup import delete_family_clickhouse_data as _delete_family_clickhouse_data
from .clickhouse_interval_tracks import (
    INTERVAL_TRACK_TYPES,
    delete_interval_track_sources,
)
from .clickhouse_variant_storage import (
    count_family_small_variants,
    count_family_structural_variants,
)
from .family_metadata_context import fetch_family_relationship_rows
from .family_package_deletions import DataReach, FamilyDeletion, end_failed_deletions
from .family_package_flags import INTERVAL_TRACK_DATA, SMALL_VARIANT_DATA, STRUCTURAL_VARIANT_DATA
from .family_project_variants import family_clickhouse_assemblies
from .family_structure_audit import (
    PACKAGE_IMPORT,
    STRUCTURE_EDIT,
    lock_family_pedigree,
    pedigree_before_renames,
    pedigree_change_by,
    pedigree_state,
)
from .family_structure_package_merge import (
    _link_identity,
    _link_payload,
    _package_member_fields,
    _unknown_values_filled,
    build_merged_package_pedigree_update,
    build_package_pedigree_update,
)
from .family_structure_validation import (
    CARRIER_STATUS_VALUES,
    CLINICAL_STATUS_VALUES,
    MEMBER_ROLES,
    SEX_VALUES,
    _apply_member_update,
    _clean_sample_id,
    _couple_relationship_row,
    _ensure_relationship_member,
    _member_payload,
    _named_samples,
    _nonzero_counts,
    _normalize_carrier_state,
    _parent_child_relationship_row,
    _pedigree_text_from_target,
    _refuse_parent_cycles,
    _refuse_same_individual_conflicts,
    _relationship_key,
    _relationship_rows_from_payload,
    _relative_relationship_row,
    _same_individual_relationship_row,
    _sample_key,
    _validate_member_updates,
    _validate_parent_role,
    _validate_relationship_graph,
    refuse_new_family_conflicts,
)
from .family_variant_write_lock import VARIANT_TYPES, lock_family_variant_writes
from .family_identifiers import visible
from .metadata_service import get_accessible_family_mapping, get_family_record
from .ped_service import _record_family_structure_version
from .same_individual import same_individual_groups

__all__ = [
    "CARRIER_STATUS_VALUES",
    "CLINICAL_STATUS_VALUES",
    "MEMBER_ROLES",
    "SEX_VALUES",
    "_apply_member_update",
    "_clean_sample_id",
    "_couple_relationship_row",
    "_ensure_relationship_member",
    "_link_identity",
    "_link_payload",
    "_member_payload",
    "_named_samples",
    "_nonzero_counts",
    "_normalize_carrier_state",
    "_package_member_fields",
    "_parent_child_relationship_row",
    "_pedigree_text_from_target",
    "_refuse_parent_cycles",
    "_refuse_same_individual_conflicts",
    "_relationship_key",
    "_relationship_rows_from_payload",
    "_relative_relationship_row",
    "_same_individual_relationship_row",
    "_sample_key",
    "_unknown_values_filled",
    "_validate_member_updates",
    "_validate_parent_role",
    "_validate_relationship_graph",
    "refuse_new_family_conflicts",
    "same_individual_groups",
    "take_package_pedigree",
    "update_family_structure_for_admin",
]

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
            SELECT 'gene_depths', COUNT(*)::bigint
            FROM sample_gene_depths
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
            "gene_depths": 0,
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
    for assembly_name, project_ids in (await family_clickhouse_assemblies(session, family_uuid)).items():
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
    # Before the track records go: they name the assemblies of the family's tracks.
    assemblies = await family_clickhouse_assemblies(session, family_uuid)
    await delete_interval_track_sources(session, family_uuid=family_uuid)
    for table_name in (
        "repeat_expansions",
        "sample_paraphase_results",
        "sample_gene_depths",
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
    return counts, list(assemblies)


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
        await lock_family_variant_writes(session, family_uuid, VARIANT_TYPES, samples=())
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
    current_relationships = await fetch_family_relationship_rows(session, family_uuid=family_uuid)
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
    """Apply or merge a package's pedigree into an existing family as a ``PACKAGE_IMPORT``
    structure update. Returns ``None`` when nothing changes."""
    family_row = await get_accessible_family_mapping(session, family_id, user)
    family_uuid = str(family_row["id"])
    version = await _fetch_current_structure_version(session, family_uuid=family_uuid)
    held = await _fetch_family_member_rows(session, family_uuid=family_uuid)
    active = {key for key, row in held.items() if row.get("active")}
    package = {_sample_key(str(member["sample_id"])): _package_member_fields(member) for member in members}
    added = [fields for key, fields in package.items() if key not in active]
    current_relationships = (
        await fetch_family_relationship_rows(session, family_uuid=family_uuid)
        if (merge or not replace)
        else []
    )
    update = (
        build_merged_package_pedigree_update(
            version=version,
            held=held,
            package=package,
            added=added,
            current_relationships=current_relationships,
            relationships=relationships,
            replace=replace,
            kept=kept,
        )
        if merge
        else build_package_pedigree_update(
            version=version,
            held=held,
            package=package,
            added=added,
            current_relationships=current_relationships,
            relationships=relationships,
            replace=replace,
        )
    )
    if update is None:
        return None
    return await update_family_structure_for_admin(
        session, family_id=family_id, update=update, user=user, source=PACKAGE_IMPORT
    )
