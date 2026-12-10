"""Pure builders for applying or merging a family-package pedigree into an existing family structure."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from ..schemas import (
    FamilyStructureCoupleUpdate,
    FamilyStructureMemberCreate,
    FamilyStructureMemberUpdate,
    FamilyStructureParentChildUpdate,
    FamilyStructureRelationshipsUpdate,
    FamilyStructureRelativeUpdate,
    FamilyStructureSameIndividualUpdate,
    FamilyStructureUpdate,
)
from .family_structure_validation import (
    CARRIER_STATUS_VALUES,
    CLINICAL_STATUS_VALUES,
    MEMBER_ROLES,
    SEX_VALUES,
    _sample_key,
)
from .same_individual import SAME_INDIVIDUAL_LINK
from .stored_values import dict_or_empty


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
        metadata = dict_or_empty(link.get("metadata"))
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


def _unknown_values_filled(held: Mapping[str, Any], package: Mapping[str, Any]) -> dict[str, Any]:
    """The sex and the tissue a package gives a member that the family holds without one: what a
    merge fills (``_merge_package_pedigree``), each value the family knows kept."""
    filled: dict[str, Any] = {}
    if held.get("sex") not in ("male", "female") and package.get("sex") in ("male", "female"):
        filled["sex"] = package["sex"]
    if held.get("tissue") is None and package.get("tissue") is not None:
        filled["tissue"] = package["tissue"]
    return filled


def build_merged_package_pedigree_update(
    *,
    version: int,
    held: Mapping[str, Mapping[str, Any]],
    package: Mapping[str, Mapping[str, Any]],
    added: Sequence[Mapping[str, Any]],
    current_relationships: Sequence[Mapping[str, Any]],
    relationships: Sequence[Mapping[str, Any]],
    replace: bool,
    kept: Collection[str],
) -> FamilyStructureUpdate | None:
    """Build the merged ``FamilyStructureUpdate`` for a family holding another analysis,
    or ``None`` when nothing changes."""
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

    current = [link for link in current_relationships if not ends(link) & removed_keys]
    known = {_link_identity(link) for link in current}
    parent_roles_taken = {
        (_sample_key(str(link["sample_id_b"])), link.get("role_a"))
        for link in current
        if link.get("relationship_type") == "parent_child" and link.get("role_a") in ("father", "mother")
    }
    parent_pairs = {
        (_sample_key(str(link["sample_id_a"])), _sample_key(str(link["sample_id_b"])))
        for link in current
        if link.get("relationship_type") == "parent_child"
    }
    parent_counts: dict[str, int] = defaultdict(int)
    for _parent_key, child_key in parent_pairs:
        parent_counts[child_key] += 1
    new_links: list[Mapping[str, Any]] = []
    for link in relationships:
        identity = _link_identity(link)
        if identity in known or ends(link) & removed_keys:
            continue
        if link.get("relationship_type") == "parent_child":
            parent_key = _sample_key(str(link["sample_id_a"]))
            child_key = _sample_key(str(link["sample_id_b"]))
            if (parent_key, child_key) in parent_pairs or parent_counts[child_key] >= 2:
                continue
            if link.get("role_a") in ("father", "mother"):
                parent_of = (child_key, link.get("role_a"))
                if parent_of in parent_roles_taken:
                    continue
                parent_roles_taken.add(parent_of)
            parent_pairs.add((parent_key, child_key))
            parent_counts[child_key] += 1
        known.add(identity)
        new_links.append(link)
    if not added and not removed and not updates and not new_links:
        return None
    return FamilyStructureUpdate(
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


def build_package_pedigree_update(
    *,
    version: int,
    held: Mapping[str, Mapping[str, Any]],
    package: Mapping[str, Mapping[str, Any]],
    added: Sequence[Mapping[str, Any]],
    current_relationships: Sequence[Mapping[str, Any]],
    relationships: Sequence[Mapping[str, Any]],
    replace: bool,
) -> FamilyStructureUpdate | None:
    """Build the ``FamilyStructureUpdate`` for a single-analysis package pedigree update or overwrite,
    or ``None`` when nothing changes."""
    active = {key for key, row in held.items() if row.get("active")}
    added_keys = {_sample_key(fields["sample_id"]) for fields in added}
    updates: list[FamilyStructureMemberUpdate] = []
    removed: list[str] = []
    if replace:
        updates = [FamilyStructureMemberUpdate(**fields) for key, fields in package.items() if key in active]
        removed = [str(row["sample_id"]) for key, row in held.items() if key in active and key not in package]
        links = list(relationships)
    else:
        links = [
            *(link for link in current_relationships if link.get("relationship_type") != "relative"),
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
    return FamilyStructureUpdate(
        expected_structure_version=version,
        change_reason=(
            "A package import made the package's members the family's pedigree (overwrite)."
            if replace
            else "A package import added the package's members the family lacked (update)."
        ),
        add_members=[FamilyStructureMemberCreate(**fields) for fields in added],
        members=updates,
        remove_members=removed,
        relationships=payload if replace else payload.model_copy(update={"relatives": None}),
    )
