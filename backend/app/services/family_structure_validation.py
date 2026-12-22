"""Pure member, relationship-graph, parent-cycle, and same-individual conflict validation for family structures."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from fastapi import HTTPException

from ..schemas import (
    FamilyStructureCoupleUpdate,
    FamilyStructureMemberCreate,
    FamilyStructureParentChildUpdate,
    FamilyStructureRelativeUpdate,
    FamilyStructureSameIndividualUpdate,
    FamilyStructureUpdate,
)
from .family_identifiers import visible
from .ped_service import (
    _phenotype_code_from_clinical_status,
    _require_storable_id,
    _sex_code_from_label,
)
from .same_individual import SAME_INDIVIDUAL_LINK, person_of, person_value_conflict, same_individual_groups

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
            parents_by_child[key_b].append({"key": key_a, "role": parent_role})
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
        parent_keys = [str(parent["key"]) for parent in parents]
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
                parent_key = str(parent["key"])
                if sex is not None and parent_key in group and parent.get("role") == _PARENT_ROLE_REFUSED[sex]:
                    raise HTTPException(
                        status_code=400,
                        detail=(
                            f"{sample_id(parent_key)} cannot be recorded as {parent['role']} of {sample_id(child_key)} "
                            f"because {named} are linked as the same individual and their sex is {sex}"
                        ),
                    )
        recorded = [
            (of(str(parent["key"])), str(parent.get("role") or "parent"))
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


def refuse_new_family_conflicts(
    members: Sequence[Mapping[str, Any]], relationships: Sequence[Mapping[str, Any]]
) -> None:
    """The links of a new family (``members`` and ``relationships`` as ``ped_service._create_family``
    stores them), checked as an edit checks them: no member their own parent, its
    same-individual links (``_refuse_same_individual_conflicts``), and its parent-child links,
    read per person, for a cycle (``_refuse_parent_cycles``). The sample IDs are read as they
    are stored: two that differ in case are two members. Raises 400."""
    target_members = {str(member["sample_id"]): {**member, "active": True} for member in members}
    edges: set[tuple[str, str]] = set()
    related_pairs: set[tuple[str, ...]] = set()
    parents_by_child: dict[str, list[dict[str, Any]]] = defaultdict(list)
    children_by_parent: dict[str, list[str]] = defaultdict(list)
    for link in relationships:
        key_a, key_b = str(link["sample_id_a"]), str(link["sample_id_b"])
        parent_and_child = link.get("relationship_type") == "parent_child"
        if key_a == key_b and parent_and_child:
            raise HTTPException(status_code=400, detail="A member cannot be their own parent")
        if not {key_a, key_b} <= target_members.keys() or key_a == key_b:
            continue
        pair = (min(key_a, key_b), max(key_a, key_b))
        if link.get("relationship_type") == SAME_INDIVIDUAL_LINK:
            edges.add(pair)
            continue
        related_pairs.add(pair)
        if parent_and_child:
            parents_by_child[key_b].append({"key": key_a, "role": link.get("role_a") or "parent"})
            children_by_parent[key_a].append(key_b)
    if edges:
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
            if parents_by_child[child_key]["father"] is None:
                parents_by_child[child_key]["father"] = parent
            else:
                generic_parents[child_key].append(parent)
        elif role == "mother" or (role == "parent" and parent_sex == "female"):
            if parents_by_child[child_key]["mother"] is None:
                parents_by_child[child_key]["mother"] = parent
            else:
                generic_parents[child_key].append(parent)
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
