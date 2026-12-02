from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from fastapi import HTTPException, UploadFile
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import require_uuid
from ..schemas import ManualPedFamilyCreate, ManualPedMemberCreate, PedFamilyResult, PedUploadResult
from .clinical_audit_service import audit_actor
from .family_identifiers import IDENTIFIER_RULE, identifier_problem, visible
from .family_structure_audit import (
    FAMILY_CREATED,
    PEDIGREE_REPLACED,
    PedigreeChange,
    record_family_deleted,
    record_structure_version,
)
from .family_variant_write_lock import VARIANT_TYPES, lock_family_variant_writes
from .family_analysis_types import (
    FAMILY_ANALYSES_KEY,
    FETUS_ROLE,
    SAMPLE_ASSAYS_KEY,
    analysis_type_of,
    pregnancy_id_problem,
    pregnancy_of,
)
from .nipt import MONOGENIC_NIPT_ANALYSIS_TYPE, NIPT_CFDNA_ASSAY
from .pedigree_text import PedMember, pedigree_text, phenotype_code, sex_code
from .upload_safety import decode_upload_text
from .hpo_service import (
    FAMILY_BUILDER,
    PED_UPLOAD,
    PHENOTYPES_REPLACED,
    PhenotypeImport,
    record_phenotypes_deleted_with_family,
)
from .access_control import (
    CurrentUser,
    RecordNotVisible,
    has_superuser_rights,
    is_admin_user,
    require_change_access,
    user_can_access_metadata_projects,
)

INHERITANCE_MODELS = {"AD", "AR", "XLD", "XLR", "mitochondrial"}


def _require_storable_id(value: str, *, kind: str) -> None:
    """Refuse (400) a family or sample ID that CoGA cannot store (see family_identifiers)."""
    problem = identifier_problem(value)
    if problem is not None:
        raise HTTPException(status_code=400, detail=f"{kind} '{visible(value)}' {problem}. {IDENTIFIER_RULE}")


def _parse_ped_text(text_value: str) -> dict[str, list[dict[str, str]]]:
    lines = [line for line in text_value.splitlines() if line.strip()]
    if not lines:
        raise HTTPException(status_code=400, detail="PED file is empty")
    families: dict[str, list[dict[str, str]]] = {}
    for line in lines:
        parts = line.strip().split()
        if len(parts) < 6:
            continue
        family_id, individual_id, father_id, mother_id, sex, phenotype = parts[:6]
        families.setdefault(family_id, []).append(
            {
                "iid": individual_id,
                "pid": father_id,
                "mid": mother_id,
                "sex": sex,
                "phen": phenotype,
            }
        )
    # A PED field holds no whitespace, but it can hold another control character.
    for family_id, members in families.items():
        _require_storable_id(family_id, kind="Family ID")
        for member in members:
            _require_storable_id(member["iid"], kind="Sample ID")
            for parent_id in (member["pid"], member["mid"]):
                if parent_id not in {"", "0"}:
                    _require_storable_id(parent_id, kind="Parent ID")
    return families


# PED's sex and phenotype columns, by the one rule the family's PED text is written with
# (``pedigree_text``).
_sex_code_from_label = sex_code
_phenotype_code_from_clinical_status = phenotype_code


def _pedigree_status_from_phenotype(phenotype: str) -> str:
    normalized = phenotype.strip().lower()
    if normalized == "1":
        return "unaffected"
    if normalized == "2":
        return "affected"
    if normalized in {"0", "-9"}:
        return "unknown"
    raise HTTPException(
        status_code=400,
        detail=f"Unsupported PED phenotype '{visible(phenotype)}'. Use 0/-9 for missing, 1 for unaffected, or 2 for affected.",
    )


def _split_sample_id_list(value: str | None) -> list[str]:
    if value is None:
        return []
    return [
        item.strip()
        for item in value.replace(";", ",").split(",")
        if item.strip()
    ]


def _normalize_inheritance_model(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    cleaned = value.strip()
    normalized = cleaned.upper()
    if normalized in {"MITO", "MITOCHONDRIAL"}:
        return "mitochondrial"
    if normalized in INHERITANCE_MODELS:
        return normalized
    raise HTTPException(
        status_code=400,
        detail="Inheritance model must be one of AD, AR, XLD, XLR, or mitochondrial",
    )


def _carrier_annotations(
    sample_id: str,
    *,
    obligate_carriers: set[str],
    proven_carriers: set[str],
) -> dict[str, Any]:
    if sample_id in proven_carriers:
        return {"carrier_status": "carrier", "carrier_type": "proven"}
    if sample_id in obligate_carriers:
        return {"carrier_status": "carrier", "carrier_type": "obligate"}
    return {"carrier_status": "unknown", "carrier_type": None}


def _build_ped_text_from_manual_family(family: ManualPedFamilyCreate) -> str:
    return "\n".join(
        [
            " ".join(
                [
                    family.family_id,
                    member.sample_id,
                    member.father_id or "0",
                    member.mother_id or "0",
                    _sex_code_from_label(member.sex),
                    _phenotype_code_from_clinical_status(
                        _manual_clinical_status(member)
                    ),
                ]
            )
            for member in family.members
        ]
    )


async def build_pedigree_text(session: AsyncSession, *, family_id: str) -> str:
    """Reconstruct PED text for a family from its current database structure.

    Uses the live ``family_members`` / ``family_relationships`` / ``samples`` rows
    rather than the stored ``families.pedigree`` blob, so the result reflects any
    edits made through the family workspace after the original import: the text the
    family page draws (``pedigree_text``).
    """
    member_result = await session.execute(
        text(
            """
            SELECT
                s.sample_id,
                s.sex,
                fm.clinical_status,
                fm.role
            FROM families f
            JOIN family_members fm ON fm.family_id = f.id
            JOIN samples s ON s.id = fm.sample_id
            WHERE f.family_id = :family_id
              AND fm.active IS NOT FALSE
            """
        ),
        {"family_id": family_id},
    )
    members = member_result.mappings().all()
    if not members:
        raise HTTPException(
            status_code=404,
            detail=f"Family '{visible(family_id)}' was not found or has no members",
        )

    relationship_result = await session.execute(
        text(
            """
            SELECT
                sa.sample_id AS parent_id,
                sb.sample_id AS child_id,
                fr.role_a
            FROM families f
            JOIN family_relationships fr ON fr.family_id = f.id
            JOIN samples sa ON sa.id = fr.sample_id_a
            JOIN samples sb ON sb.id = fr.sample_id_b
            WHERE f.family_id = :family_id
              AND fr.relationship_type = 'parent_child'
              AND fr.active IS NOT FALSE
            """
        ),
        {"family_id": family_id},
    )
    father_by_child: dict[str, str] = {}
    mother_by_child: dict[str, str] = {}
    for row in relationship_result.mappings().all():
        if row["role_a"] == "father":
            father_by_child[row["child_id"]] = row["parent_id"]
        elif row["role_a"] == "mother":
            mother_by_child[row["child_id"]] = row["parent_id"]

    return pedigree_text(
        family_id,
        (
            PedMember(
                sample_id=member["sample_id"],
                sex=member["sex"],
                clinical_status=member["clinical_status"],
                role=member["role"],
            )
            for member in members
        ),
        fathers=father_by_child,
        mothers=mother_by_child,
    )


def _manual_clinical_status(member: ManualPedMemberCreate) -> str:
    if member.clinical_status != "unknown":
        return member.clinical_status
    if member.affected:
        return "affected"
    return "unknown"


def _normalize_carrier_status(status: str | None, carrier_type: str | None = None) -> str:
    normalized = (status or "").strip().lower()
    if normalized in {"unknown", "not_carrier", "carrier"}:
        return "carrier" if carrier_type and normalized != "carrier" else normalized
    return "carrier" if carrier_type else "unknown"


def _stripped_or_none(value: str | None) -> str | None:
    """An optional ID without the whitespace around it, or None when nothing is left."""
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


async def _resolve_accessible_project_id(
    session: AsyncSession,
    user: CurrentUser,
    project_id: str | None,
) -> str | None:
    normalized_project_id = _stripped_or_none(project_id)
    if normalized_project_id is None:
        if has_superuser_rights(user):
            return None
        raise HTTPException(status_code=400, detail="Project assignment is required")

    normalized_project_id = require_uuid(normalized_project_id, "Invalid project id")
    result = await session.execute(
        text("SELECT id::text AS id FROM projects WHERE id = CAST(:project_id AS uuid)"),
        {"project_id": normalized_project_id},
    )
    found_project_id = result.scalar_one_or_none()
    if found_project_id is None:
        raise HTTPException(status_code=404, detail="Project not found")
    # A project outside the user's projects answers exactly like an unknown one (REQ-SEC-001).
    if not user_can_access_metadata_projects([found_project_id], user):
        raise RecordNotVisible("project", "Project not found")
    # A family is added to a project only by an analyst of it or an admin.
    require_change_access([found_project_id], user)
    return normalized_project_id


def _resolve_manual_family_roles(
    members: list[ManualPedMemberCreate],
    *,
    fetal: bool = False,
) -> dict[str, str]:
    """Each member's role in a family the Family Builder makes: the members named as a parent
    are the father and the mother, the member marked proband (else the first that is no parent)
    the proband, the others siblings. In a monogenic NIPT family (``fetal``) that child is the
    pregnancy's fetus (``nipt.FETUS_ROLE``), not a proband."""
    father_ids = {member.father_id for member in members if member.father_id}
    mother_ids = {member.mother_id for member in members if member.mother_id}
    explicit_proband = next((member.sample_id for member in members if member.is_proband), None)
    fallback_proband = next(
        (
            member.sample_id
            for member in members
            if member.sample_id not in father_ids and member.sample_id not in mother_ids
        ),
        members[0].sample_id,
    )
    proband_id = explicit_proband or fallback_proband
    roles: dict[str, str] = {}
    for member in members:
        if member.sample_id in father_ids:
            roles[member.sample_id] = "father"
        elif member.sample_id in mother_ids:
            roles[member.sample_id] = "mother"
        elif member.sample_id == proband_id:
            roles[member.sample_id] = FETUS_ROLE if fetal else "proband"
        else:
            roles[member.sample_id] = "sibling"
    return roles


def _ped_upload_proband_id(members: list[dict[str, str]], *, parent_ids: set[str]) -> str | None:
    """The proband of an uploaded PED family: its first affected member that no member names as
    a parent, as a package's PED is read (``_ped_members_for_import``); with none affected, its
    first member not named as a parent, as the Family Builder falls back
    (``_resolve_manual_family_roles``). Where the parents' rows stand does not matter: a PED that
    lists them first still gives its affected child the role. None when every member is a parent.
    """
    candidates = [member for member in members if member["iid"] not in parent_ids]
    affected = (
        member["iid"] for member in candidates if _pedigree_status_from_phenotype(member["phen"]) == "affected"
    )
    return next(affected, None) or next((member["iid"] for member in candidates), None)


def _is_manual_family_analysis(value: str) -> bool:
    """Whether ``value`` is an analysis the Family Builder may set: the monogenic NIPT of a
    pregnancy, by its key (``monogenic_nipt:ZW1``, family_analysis_types.analysis_key)."""
    pregnancy = pregnancy_of(value)
    return (
        analysis_type_of(value) == MONOGENIC_NIPT_ANALYSIS_TYPE
        and pregnancy is not None
        and pregnancy_id_problem(pregnancy) is None
    )


# The metadata the Family Builder may set, each key a list of the values it may hold and how a
# message names them: what its page sends for a monogenic NIPT family (its analysis, the monogenic
# NIPT of the pregnancy the page names) and the mother's cfDNA sample (its assays). Every other key
# is written by an import or by an edit the audit trail records (the package folder a family was
# imported from, a sample's sequencing QC, the import state), and is trusted where it is read, so a
# request does not set it.
MANUAL_FAMILY_METADATA: dict[str, tuple[Callable[[str], bool], str]] = {
    FAMILY_ANALYSES_KEY: (
        _is_manual_family_analysis,
        f"{MONOGENIC_NIPT_ANALYSIS_TYPE}:<pregnancy ID>",
    ),
}
MANUAL_SAMPLE_METADATA: dict[str, tuple[Callable[[str], bool], str]] = {
    SAMPLE_ASSAYS_KEY: (lambda value: value == NIPT_CFDNA_ASSAY, NIPT_CFDNA_ASSAY),
}


def _require_manual_metadata(
    metadata: dict[str, Any], allowed: dict[str, tuple[Callable[[str], bool], str]], what: str
) -> None:
    for key, value in metadata.items():
        rule = allowed.get(key)
        if (
            rule is None
            or not isinstance(value, list)
            or not value
            or not all(isinstance(item, str) and rule[0](item) for item in value)
            or len(set(value)) != len(value)
        ):
            accepted = "; ".join(f"{name}: a list of {words}" for name, (_test, words) in allowed.items())
            raise HTTPException(
                status_code=400,
                detail=f"{what} metadata may hold only {accepted}; other keys are set by an import or an audited edit",
            )


def _validate_manual_family(family: ManualPedFamilyCreate) -> list[ManualPedMemberCreate]:
    _require_storable_id(family.family_id, kind="Family ID")
    _require_manual_metadata(family.metadata, MANUAL_FAMILY_METADATA, "Family")
    normalized_members: list[ManualPedMemberCreate] = []
    sample_ids: list[str] = []
    for member in family.members:
        sample_id = member.sample_id.strip()
        if not sample_id:
            raise HTTPException(status_code=400, detail="Sample id is required for every member")
        _require_storable_id(sample_id, kind="Sample ID")
        _require_manual_metadata(member.metadata, MANUAL_SAMPLE_METADATA, f"Sample {visible(sample_id)}")
        clinical_status = _manual_clinical_status(member)
        carrier_status = _normalize_carrier_status(member.carrier_status, member.carrier_type)
        normalized_members.append(
            member.model_copy(
                update={
                    "sample_id": sample_id,
                    "father_id": _stripped_or_none(member.father_id),
                    "mother_id": _stripped_or_none(member.mother_id),
                    "clinical_status": clinical_status,
                    "affected": clinical_status == "affected",
                    "carrier_status": carrier_status,
                    "carrier_type": member.carrier_type if carrier_status == "carrier" else None,
                }
            )
        )
        sample_ids.append(sample_id)
    if len(sample_ids) != len(set(sample_ids)):
        raise HTTPException(status_code=400, detail="Sample ids must be unique within a family")

    member_map = {member.sample_id: member for member in normalized_members}
    probands = [member.sample_id for member in normalized_members if member.is_proband]
    if len(probands) > 1:
        raise HTTPException(status_code=400, detail="Only one proband can be selected")
    for member in normalized_members:
        if member.father_id == member.sample_id or member.mother_id == member.sample_id:
            raise HTTPException(status_code=400, detail="A member cannot reference themselves as a parent")
        if member.father_id and member.mother_id and member.father_id == member.mother_id:
            raise HTTPException(status_code=400, detail="Father and mother must be different individuals")
        if member.father_id and member.father_id not in member_map:
            raise HTTPException(status_code=400, detail=f"Father id not found: {visible(member.father_id)}")
        if member.mother_id and member.mother_id not in member_map:
            raise HTTPException(status_code=400, detail=f"Mother id not found: {visible(member.mother_id)}")
        if member.father_id and member_map[member.father_id].sex == "female":
            raise HTTPException(status_code=400, detail="Father must not have female sex")
        if member.mother_id and member_map[member.mother_id].sex == "male":
            raise HTTPException(status_code=400, detail="Mother must not have male sex")
    for couple in family.couples:
        left, right = [partner.strip() for partner in couple.partners]
        if not left or not right or left == right:
            raise HTTPException(status_code=400, detail="Couple relationships require two different sample ids")
        if left not in member_map or right not in member_map:
            raise HTTPException(status_code=400, detail="Couple partners must be members of the family")
    return normalized_members


async def _existing_family_rows(
    session: AsyncSession,
    family_ids: list[str],
) -> list[dict[str, Any]]:
    if not family_ids:
        return []
    # One text[] parameter, not one per family (an expanding IN): asyncpg takes at most 32,767
    # per statement, and a PED file names any number of families.
    result = await session.execute(
        text(
            """
            SELECT
                f.id::text AS family_uuid,
                f.family_id,
                fp.project_id::text AS project_id,
                a.assembly_name
            FROM families f
            LEFT JOIN family_projects fp ON fp.family_id = f.id
            LEFT JOIN projects p ON p.id = fp.project_id
            LEFT JOIN assemblies a ON a.id = p.assembly_id
            WHERE f.family_id = ANY(CAST(:family_ids AS text[]))
            """
        ),
        {"family_ids": family_ids},
    )
    return [dict(row) for row in result.mappings().all()]


def _ensure_user_can_replace_existing_families(user: CurrentUser) -> None:
    # Replacing existing families/samples is admin-only — a role-based policy,
    # not a per-project one.
    if is_admin_user(user):
        return
    raise HTTPException(
        status_code=403,
        detail="Only admins can overwrite existing families or samples",
    )


async def _replace_existing_families(
    session: AsyncSession,
    family_ids: list[str],
    overwrite: bool,
    user: CurrentUser,
    *,
    via: str,
    source: str | None = None,
    deletions: list[Any] | None = None,
) -> list[tuple[str, str]]:
    """Delete the stored families of these IDs (with ``overwrite``; else refuse, 409), in
    the caller's transaction, and return their data in ClickHouse, (assembly, family uuid),
    for the caller to delete with ``_delete_replaced_family_data`` once the rest of the
    replacement is written, just before it commits. ClickHouse has no transactions:
    deleted here, the variants would be gone when a check after this refused the upload,
    while the rollback brought the family back.

    Under the family's variant-write locks, before its row is touched, each family is marked
    for its small and structural variants and its interval tracks (``FamilyDeletion``, added
    to ``deletions``): a commit that fails, or a process that stops, after
    their delete brings the family back without them, and marked. The commit removes the
    family, and its mark with it; a replacement that fails removes the mark, or leaves it
    listing what the deletes it began may have left missing (``_end_replacement``).

    Before each family goes, the phenotypes it goes with are recorded as removed on its
    clinical audit trail, then its deletion, as made by ``user`` through ``via`` (a PED
    upload, its file ``source``, or the Family Builder)."""
    existing_rows = await _existing_family_rows(session, family_ids)
    if not existing_rows:
        return []
    existing_family_ids = sorted({row["family_id"] for row in existing_rows if row["family_id"]})
    if not overwrite:
        raise HTTPException(
            status_code=409,
            detail=f"Family id already exists: {', '.join(map(visible, existing_family_ids))}",
        )
    _ensure_user_can_replace_existing_families(user)
    assembly_rows_by_family: dict[str, set[str]] = {}
    family_uuid_by_id: dict[str, str] = {}
    for row in existing_rows:
        family_id = str(row["family_id"])
        family_uuid_by_id[family_id] = str(row["family_uuid"])
        assembly_name = row.get("assembly_name")
        if assembly_name:
            assembly_rows_by_family.setdefault(family_id, set()).add(str(assembly_name))
    # Each family's variant writes wait for this replacement to commit, and it for theirs.
    # Taken family by family in one order, so two replacements never wait for each other.
    for family_uuid in sorted(family_uuid_by_id.values()):
        await lock_family_variant_writes(session, family_uuid, VARIANT_TYPES)
    if deletions is not None:
        # Imported here: family_package_registration imports this module.
        from .family_package_registration import (
            INTERVAL_TRACK_DATA,
            SMALL_VARIANT_DATA,
            STRUCTURAL_VARIANT_DATA,
            DataReach,
            FamilyDeletion,
        )

        for family_id, family_uuid in sorted(family_uuid_by_id.items(), key=lambda item: item[1]):
            deletions.append(
                await FamilyDeletion.begin(
                    session,
                    family_uuid=family_uuid,
                    family_id=family_id,
                    reaches=[
                        DataReach(SMALL_VARIANT_DATA),
                        DataReach(STRUCTURAL_VARIANT_DATA),
                        DataReach(INTERVAL_TRACK_DATA),
                    ],
                )
            )
    replaced: list[tuple[str, str]] = []
    replaced_by = PhenotypeImport(user=user, via=via, source=source)
    for family_id, family_uuid in family_uuid_by_id.items():
        replaced.extend(
            (assembly_name, family_uuid)
            for assembly_name in sorted(assembly_rows_by_family.get(family_id, set()))
        )
        # The phenotypes the replaced family goes with, then its deletion, its last clinical
        # audit event, in this transaction, before its row goes; the new family's pedigree
        # follows them on the same chain.
        await record_phenotypes_deleted_with_family(
            session,
            family_uuid=family_uuid,
            family_identifier=family_id,
            origin=replaced_by,
            change=PHENOTYPES_REPLACED,
        )
        await record_family_deleted(
            session,
            family_uuid=family_uuid,
            family_identifier=family_id,
            user=user,
            source=PEDIGREE_REPLACED,
        )
        await session.execute(
            text("DELETE FROM families WHERE id = CAST(:family_uuid AS uuid)"),
            {"family_uuid": family_uuid},
        )
    return replaced


async def _delete_replaced_family_data(
    replaced: list[tuple[str, str]] | None, deletions: list[Any] | None = None
) -> None:
    """Delete the ClickHouse data of the families a PED upload or a manual family replaced
    (``_replace_existing_families``) -- their small variants, structural variants and
    interval tracks, as a structure change that clears a family's data deletes them
    (``family_structure_service._delete_family_clickhouse_data``) -- last, after everything
    else of the replacement is written and just before its commit: a check that refuses the
    upload leaves them, with the family the rollback brings back. The variant-write locks
    taken with the replacement are still held. Each delete is recorded on its family's
    ``FamilyDeletion`` (``deletions``) as it begins.

    The interval tracks go too, so none stays in ClickHouse under a family that is gone.
    Postgres's records of them (``sample_interval_track_sources``) go with the family's row,
    which they reference ``ON DELETE CASCADE``."""
    # Imported here: family_structure_service imports this module.
    from .family_structure_service import _delete_family_clickhouse_data

    by_family = {deletion.family_uuid: deletion for deletion in deletions or ()}
    for assembly_name, family_uuid in replaced or ():
        await _delete_family_clickhouse_data(family_uuid, [assembly_name], by_family.get(family_uuid))


async def _end_replacement(session: AsyncSession, deletions: list[Any]) -> None:
    """After a PED upload or a manual family that failed once it had marked the families it
    replaces: the transaction is rolled back, which brings them back, and each one's mark goes,
    or lists what the deletes it began may have left partly written or missing."""
    from .family_package_registration import end_failed_deletions

    await end_failed_deletions(session, deletions)


async def _ensure_sample_ids_are_available(
    session: AsyncSession,
    sample_ids: list[str],
) -> None:
    if not sample_ids:
        return
    # One text[] parameter, not one per sample (an expanding IN): asyncpg takes at most 32,767
    # per statement, and a PED file names any number of samples.
    result = await session.execute(
        text(
            """
            SELECT sample_id
            FROM samples
            WHERE sample_id = ANY(CAST(:sample_ids AS text[]))
            """
        ),
        {"sample_ids": sample_ids},
    )
    existing_sample_ids = [str(row[0]) for row in result.all() if row[0]]
    if existing_sample_ids:
        raise HTTPException(
            status_code=409,
            detail=f"Sample id already exists: {', '.join(map(visible, existing_sample_ids))}",
        )


def _relationship_key(
    relationship_type: str,
    sample_id_a: str,
    sample_id_b: str,
    role_a: str | None,
    role_b: str | None,
) -> tuple[str, str, str, str, str]:
    if relationship_type == "couple" and sample_id_b < sample_id_a:
        sample_id_a, sample_id_b = sample_id_b, sample_id_a
        role_a, role_b = role_b, role_a
    return (
        relationship_type,
        sample_id_a,
        sample_id_b,
        role_a or "",
        role_b or "",
    )


def _relationships_from_members(
    members: list[dict[str, Any]],
    explicit_couples: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    relationships: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str, str]] = set()

    def add_relationship(
        relationship_type: str,
        sample_id_a: str,
        sample_id_b: str,
        *,
        role_a: str | None = None,
        role_b: str | None = None,
        source: str = "pedigree",
        metadata: dict[str, Any] | None = None,
    ) -> None:
        key = _relationship_key(relationship_type, sample_id_a, sample_id_b, role_a, role_b)
        if key in seen:
            return
        seen.add(key)
        relationships.append(
            {
                "relationship_type": relationship_type,
                "sample_id_a": key[1],
                "sample_id_b": key[2],
                "role_a": role_a,
                "role_b": role_b,
                "source": source,
                "metadata": metadata or {},
            }
        )

    for member in members:
        child_id = member["sample_id"]
        father_id = member.get("father_id")
        mother_id = member.get("mother_id")
        if father_id:
            add_relationship(
                "parent_child",
                father_id,
                child_id,
                role_a="father",
                role_b="child",
            )
        if mother_id:
            add_relationship(
                "parent_child",
                mother_id,
                child_id,
                role_a="mother",
                role_b="child",
            )
        if father_id and mother_id:
            add_relationship(
                "couple",
                father_id,
                mother_id,
                role_a="partner",
                role_b="partner",
                source="pedigree",
                metadata={"has_children": True},
            )

    for couple in explicit_couples or []:
        partners = couple.get("partners") or []
        if len(partners) != 2:
            continue
        metadata = dict(couple.get("metadata") or {})
        if couple.get("context"):
            metadata["context"] = couple["context"]
        add_relationship(
            "couple",
            str(partners[0]),
            str(partners[1]),
            role_a="partner",
            role_b="partner",
            source=couple.get("source") or "manual",
            metadata=metadata,
        )
    return relationships


async def _record_family_structure_version(
    session: AsyncSession,
    *,
    family_uuid: str,
    family_identifier: str,
    created_by: str | None = None,
    metadata: dict[str, Any] | None = None,
    change: PedigreeChange | None = None,
) -> None:
    """Store the family's pedigree as its next structure version, on the family's hash
    chain, and record ``change``, the change that led to it, on the clinical audit trail.
    No commit: the caller owns the transaction."""
    await record_structure_version(
        session,
        family_uuid=family_uuid,
        family_identifier=family_identifier,
        created_by=created_by,
        metadata=metadata,
        change=change,
    )


async def _create_family(
    session: AsyncSession,
    *,
    family_id: str,
    pedigree: str,
    members: list[dict[str, Any]],
    project_id: str | None,
    family_metadata: dict[str, Any] | None = None,
    roi: dict[str, Any] | None = None,
    relationships: list[dict[str, Any]] | None = None,
    created_by: str | None = None,
    actor: str | None = None,
) -> dict[str, Any]:
    """Create a family with its members and relationships, store its pedigree as its first
    structure version and record it on the family's clinical audit trail as made by
    ``actor`` (the user ``created_by``). No commit: the caller owns the transaction."""
    created = await session.execute(
        text(
            """
            INSERT INTO families (
                family_id,
                pedigree,
                metadata,
                roi_query,
                roi_label,
                roi_source,
                roi_assembly_id,
                roi_chr,
                roi_start,
                roi_end
            )
            VALUES (
                :family_id,
                :pedigree,
                CAST(:metadata_json AS jsonb),
                :roi_query,
                :roi_label,
                :roi_source,
                CAST(:roi_assembly_id AS uuid),
                :roi_chr,
                :roi_start,
                :roi_end
            )
            RETURNING id::text AS family_uuid, family_id
            """
        ),
        {
            "family_id": family_id,
            "pedigree": pedigree,
            "metadata_json": json.dumps(family_metadata or {}),
            "roi_query": roi.get("query") if roi else None,
            "roi_label": roi.get("label") if roi else None,
            "roi_source": roi.get("source") if roi else None,
            "roi_assembly_id": roi.get("assembly_id") if roi else None,
            "roi_chr": roi.get("chr") if roi else None,
            "roi_start": roi.get("start") if roi else None,
            "roi_end": roi.get("end") if roi else None,
        },
    )
    family_row = dict(created.mappings().one())
    sample_ids = [member["sample_id"] for member in members]
    sample_rows: list[dict[str, str]] = []
    for member in members:
        sample_result = await session.execute(
            text(
                """
                INSERT INTO samples (sample_id, family_id, sex, tissue, metadata)
                VALUES (
                    :sample_id,
                    CAST(:family_uuid AS uuid),
                    :sex,
                    :tissue,
                    CAST(:metadata_json AS jsonb)
                )
                RETURNING id::text AS sample_uuid, sample_id
                """
            ),
            {
                "sample_id": member["sample_id"],
                "family_uuid": family_row["family_uuid"],
                "sex": member["sex"],
                "tissue": member.get("tissue"),
                "metadata_json": json.dumps(member.get("metadata") or {}),
            },
        )
        sample_rows.append(dict(sample_result.mappings().one()))
    sample_uuid_by_id = {row["sample_id"]: row["sample_uuid"] for row in sample_rows}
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
                affected
            )
            VALUES (
                CAST(:family_uuid AS uuid),
                CAST(:sample_uuid AS uuid),
                :role,
                :clinical_status,
                :carrier_status,
                :carrier_type,
                CAST(:carrier_evidence AS jsonb),
                :affected
            )
            """
        ),
        [
            {
                "family_uuid": family_row["family_uuid"],
                "sample_uuid": sample_uuid_by_id[member["sample_id"]],
                "role": member["role"],
                "clinical_status": member.get("clinical_status") or (
                    "affected" if bool(member.get("affected")) else "unknown"
                ),
                "carrier_status": _normalize_carrier_status(
                    member.get("carrier_status"),
                    member.get("carrier_type"),
                ),
                "carrier_type": member.get("carrier_type"),
                "carrier_evidence": json.dumps(member.get("carrier_evidence") or {}),
                "affected": (member.get("clinical_status") == "affected") or bool(member.get("affected")),
            }
            for member in members
        ],
    )
    family_relationships = relationships if relationships is not None else _relationships_from_members(members)
    relationship_params = [
        {
            "family_uuid": family_row["family_uuid"],
            "relationship_type": relationship["relationship_type"],
            "sample_uuid_a": sample_uuid_by_id[relationship["sample_id_a"]],
            "sample_uuid_b": sample_uuid_by_id[relationship["sample_id_b"]],
            "role_a": relationship.get("role_a"),
            "role_b": relationship.get("role_b"),
            "source": relationship.get("source") or "manual",
            "metadata": json.dumps(relationship.get("metadata") or {}),
        }
        for relationship in family_relationships
        if relationship.get("sample_id_a") in sample_uuid_by_id
        and relationship.get("sample_id_b") in sample_uuid_by_id
    ]
    if relationship_params:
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
            relationship_params,
        )
    if project_id is not None:
        await session.execute(
            text(
                """
                INSERT INTO family_projects (family_id, project_id)
                VALUES (CAST(:family_uuid AS uuid), CAST(:project_id AS uuid))
                ON CONFLICT DO NOTHING
                """
            ),
            {"family_uuid": family_row["family_uuid"], "project_id": project_id},
        )
        sample_project_rows = [
            {"sample_uuid": sample_row["sample_uuid"], "project_id": project_id}
            for sample_row in sample_rows
        ]
        if sample_project_rows:
            # One batched (executemany) statement instead of a per-sample await loop.
            await session.execute(
                text(
                    """
                    INSERT INTO sample_projects (sample_id, project_id)
                    VALUES (CAST(:sample_uuid AS uuid), CAST(:project_id AS uuid))
                    ON CONFLICT DO NOTHING
                    """
                ),
                sample_project_rows,
            )
    await _record_family_structure_version(
        session,
        family_uuid=family_row["family_uuid"],
        family_identifier=family_id,
        created_by=created_by,
        change=PedigreeChange(source=FAMILY_CREATED, actor=actor or "unknown", actor_id=created_by),
    )
    return {"family_id": family_id, "samples": sample_ids}


async def upload_ped_data(
    session: AsyncSession,
    file: UploadFile,
    overwrite: bool,
    user: CurrentUser,
    project_id: str | None,
    roi_query: str | None = None,
    inheritance_model: str | None = None,
    obligate_carriers: str | None = None,
    proven_carriers: str | None = None,
) -> PedUploadResult:
    # The families the upload replaces, each marked before its variants go.
    deletions: list[Any] = []
    try:
        return await _upload_ped_data(
            session,
            file,
            overwrite,
            user,
            project_id,
            roi_query=roi_query,
            inheritance_model=inheritance_model,
            obligate_carriers=obligate_carriers,
            proven_carriers=proven_carriers,
            deletions=deletions,
        )
    except Exception:
        await _end_replacement(session, deletions)
        raise


async def _upload_ped_data(
    session: AsyncSession,
    file: UploadFile,
    overwrite: bool,
    user: CurrentUser,
    project_id: str | None,
    *,
    roi_query: str | None,
    inheritance_model: str | None,
    obligate_carriers: str | None,
    proven_carriers: str | None,
    deletions: list[Any],
) -> PedUploadResult:
    resolved_project_id = await _resolve_accessible_project_id(session, user, project_id)
    text_value = await decode_upload_text(file, kind="PED")
    families = _parse_ped_text(text_value)
    replaced = await _replace_existing_families(
        session,
        list(families.keys()),
        overwrite,
        user,
        via=PED_UPLOAD,
        source=file.filename,
        deletions=deletions,
    )
    sample_ids = sorted({member["iid"] for members in families.values() for member in members})
    await _ensure_sample_ids_are_available(session, sample_ids)
    inheritance = _normalize_inheritance_model(inheritance_model)
    obligate_carrier_ids = set(_split_sample_id_list(obligate_carriers))
    proven_carrier_ids = set(_split_sample_id_list(proven_carriers))
    unknown_carrier_ids = sorted((obligate_carrier_ids | proven_carrier_ids) - set(sample_ids))
    if unknown_carrier_ids:
        raise HTTPException(
            status_code=400,
            detail=f"Carrier sample IDs are not present in the PED: {', '.join(map(visible, unknown_carrier_ids))}",
        )
    roi_payload: dict[str, Any] | None = None
    if roi_query and roi_query.strip():
        if resolved_project_id is None:
            raise HTTPException(status_code=400, detail="Project assignment is required when setting an ROI")
        project_result = await session.execute(
            text(
                """
                SELECT assembly_id::text AS assembly_id
                FROM projects
                WHERE id = CAST(:project_id AS uuid)
                """
            ),
            {"project_id": resolved_project_id},
        )
        assembly_id = project_result.scalar_one_or_none()
        if assembly_id is None:
            raise HTTPException(status_code=404, detail="Project assembly not found")
        from .family_service import _build_family_roi_payload

        roi_payload = await _build_family_roi_payload(
            session,
            assembly_id=str(assembly_id),
            query=roi_query,
        )
    family_metadata: dict[str, Any] = {}
    if inheritance or obligate_carrier_ids or proven_carrier_ids:
        family_metadata["pgt"] = {
            "inheritance_model": inheritance,
            "obligate_carriers": sorted(obligate_carrier_ids),
            "proven_carriers": sorted(proven_carrier_ids),
        }

    inserted: list[dict[str, Any]] = []
    for family_id, members in families.items():
        fathers = {member["pid"] for member in members if member["pid"] not in {"", "0"}}
        mothers = {member["mid"] for member in members if member["mid"] not in {"", "0"}}
        proband_id = _ped_upload_proband_id(members, parent_ids=fathers | mothers)
        family_members: list[dict[str, Any]] = []
        for member in members:
            sample_id = member["iid"]
            if sample_id in fathers:
                role = "father"
            elif sample_id in mothers:
                role = "mother"
            elif sample_id == proband_id:
                role = "proband"
            else:
                role = "sibling"
            pedigree_status = _pedigree_status_from_phenotype(member["phen"])
            carrier_metadata = _carrier_annotations(
                sample_id,
                obligate_carriers=obligate_carrier_ids,
                proven_carriers=proven_carrier_ids,
            )
            family_members.append(
                {
                    "sample_id": sample_id,
                    "father_id": member["pid"] if member["pid"] not in {"", "0"} else None,
                    "mother_id": member["mid"] if member["mid"] not in {"", "0"} else None,
                    "sex": {"1": "male", "2": "female"}.get(member["sex"], "und"),
                    "role": role,
                    "clinical_status": pedigree_status,
                    "carrier_status": carrier_metadata["carrier_status"],
                    "carrier_type": carrier_metadata.get("carrier_type"),
                    "affected": pedigree_status == "affected",
                    "metadata": {},
                }
            )
        inserted.append(
            await _create_family(
                session,
                family_id=family_id,
                pedigree="\n".join(
                    " ".join(
                        [
                            family_id,
                            member["iid"],
                            member["pid"],
                            member["mid"],
                            member["sex"],
                            member["phen"],
                        ]
                    )
                    for member in members
                ),
                members=family_members,
                project_id=resolved_project_id,
                family_metadata=family_metadata,
                roi=roi_payload,
                created_by=user.id,
                actor=audit_actor(user),
            )
        )
    await _delete_replaced_family_data(replaced, deletions)
    await session.commit()
    return PedUploadResult(families=[PedFamilyResult.model_validate(family) for family in inserted])


async def create_manual_family_data(
    session: AsyncSession,
    family: ManualPedFamilyCreate,
    overwrite: bool,
    user: CurrentUser,
) -> PedUploadResult:
    # The family it replaces, marked before its variants go.
    deletions: list[Any] = []
    try:
        return await _create_manual_family_data(session, family, overwrite, user, deletions=deletions)
    except Exception:
        await _end_replacement(session, deletions)
        raise


async def _create_manual_family_data(
    session: AsyncSession,
    family: ManualPedFamilyCreate,
    overwrite: bool,
    user: CurrentUser,
    *,
    deletions: list[Any],
) -> PedUploadResult:
    # The family ID, read as its members' IDs are: without the whitespace around it.
    family = family.model_copy(update={"family_id": family.family_id.strip()})
    resolved_project_id = await _resolve_accessible_project_id(session, user, family.project_id)
    normalized_members = _validate_manual_family(family)
    replaced = await _replace_existing_families(
        session, [family.family_id], overwrite, user, via=FAMILY_BUILDER, deletions=deletions
    )
    await _ensure_sample_ids_are_available(
        session,
        [member.sample_id for member in normalized_members],
    )
    roles = _resolve_manual_family_roles(
        normalized_members,
        # A monogenic NIPT family: the analysis the Family Builder sets (_is_manual_family_analysis).
        fetal=any(
            _is_manual_family_analysis(value)
            for value in (family.metadata or {}).get(FAMILY_ANALYSES_KEY, [])
            if isinstance(value, str)
        ),
    )
    inserted = await _create_family(
        session,
        family_id=family.family_id,
        family_metadata=family.metadata or None,
        pedigree=_build_ped_text_from_manual_family(family),
        members=[
            {
                "sample_id": member.sample_id,
                "father_id": member.father_id,
                "mother_id": member.mother_id,
                "sex": member.sex,
                "role": roles[member.sample_id],
                "clinical_status": member.clinical_status,
                "carrier_status": member.carrier_status,
                "carrier_type": member.carrier_type,
                "carrier_evidence": member.carrier_evidence,
                "affected": member.clinical_status == "affected",
                "metadata": member.metadata,
            }
            for member in normalized_members
        ],
        relationships=_relationships_from_members(
            [
                {
                    "sample_id": member.sample_id,
                    "father_id": member.father_id,
                    "mother_id": member.mother_id,
                }
                for member in normalized_members
            ],
            explicit_couples=[
                {
                    "partners": [partner.strip() for partner in couple.partners],
                    "context": couple.context,
                    "metadata": couple.metadata,
                    "source": "manual",
                }
                for couple in family.couples
            ],
        ),
        project_id=resolved_project_id,
        created_by=user.id,
        actor=audit_actor(user),
    )
    await _delete_replaced_family_data(replaced, deletions)
    await session.commit()
    return PedUploadResult(families=[PedFamilyResult.model_validate(inserted)])
