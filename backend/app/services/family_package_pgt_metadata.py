"""The statuses a manifest's indications give their members (REQ-PGT-013).

Each indication the manifest names (``PackageManifest.indications``) states, for its disorder,
the parent(s) whose condition the PGT tests for (``affected_parents``), the relative(s) the risk
haplotype is read from (``indexes``), its inheritance model, and the statuses it gives a member
(``members``). ``_manifest_indication_statuses`` gives each affected parent and each index the
status the model asks, beneath what is recorded for the member, with the errors and warnings that
explain it: the validation reports them, and the import writes them into the indication
(``family_package_roi._apply_manifest_indications``), never into the family's members.

What is recorded for a member, for an indication, is what the indication states for it, and for
a manifest's only indication also the member's own statuses (under ``family.members``, in
``family.add_members`` or in the PED), which it takes (``takes_members_own_statuses``).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..schemas import FamilyImportValidationIssue
from .causal_variants import carrier_test_refusal
from .clinical_status import is_affected
from .family_indications import takes_clear_donor, takes_members_own_statuses
from .family_package_common import PackageManifest, ParsedPed, PedMember, _issue
from .family_package_manifest import (
    _manifest_member_overrides,
    _ped_embryo_sample_ids,
    _ped_is_carrier,
    _ped_records_not_carrier,
)
from .family_package_members import _known_member_value

# The carrier statuses a test gives, as a warning names them.
_AS_TESTED = {"carrier": "a carrier", "not_carrier": "not a carrier"}


def _affected_parent_status(inheritance_model: str, *, is_father: bool) -> dict[str, str] | None:
    """The status an affected parent has under an inheritance model, as the haplotype
    analysis reads it: affected under a dominant model, and under X-linked recessive
    inheritance a father; a proven carrier under a recessive model, and under X-linked
    recessive inheritance a mother. Mitochondrial inheritance is not traced through
    haplotypes, so it gives none."""
    if inheritance_model in {"AD", "XLD"} or (inheritance_model == "XLR" and is_father):
        return {"clinical_status": "affected"}
    if inheritance_model in {"AR", "XLR"}:
        return {"carrier_status": "carrier", "carrier_type": "proven"}
    return None


def _index_status(inheritance_model: str, *, sex: str) -> dict[str, str] | None:
    """The status an index has under an inheritance model: affected, as the relative whose
    haplotypes the risk haplotype is read from (under a recessive model, the affected child
    or relative); under X-linked recessive inheritance affected if male and a proven carrier if
    female, and none while its sex is not recorded. Mitochondrial inheritance gives none."""
    if inheritance_model in {"AD", "XLD", "AR"}:
        return {"clinical_status": "affected"}
    if inheritance_model == "XLR":
        if sex == "1":
            return {"clinical_status": "affected"}
        if sex == "2":
            return {"carrier_status": "carrier", "carrier_type": "proven"}
    return None


def _recorded_statuses(
    manifest: PackageManifest, member: PedMember, *, position: int, overrides: dict[str, dict[str, Any]]
) -> tuple[str | None, str | None]:
    """The clinical and the carrier status recorded for ``member`` for the indication at
    ``position``: what the indication states for it, and for the manifest's only indication also
    the member's own (``overrides``, the manifest's ``family.members``, then the PED). None where
    none is."""
    stated = manifest.indications[position].members.get(member.iid)
    clinical: str | None = stated.clinical_status if stated is not None else None
    carrier: str | None = (
        stated.carrier_status or ("carrier" if stated.carrier_type else None) if stated is not None else None
    )
    if takes_members_own_statuses(len(manifest.indications)):
        override = overrides.get(member.iid, {})
        clinical = clinical or override.get("clinical_status") or (
            member.clinical_status if member.clinical_status != "unknown" else None
        )
        carrier = carrier or override.get("carrier_status") or (
            "carrier"
            if override.get("carrier_type") or _ped_is_carrier(member)
            else "not_carrier"
            if _ped_records_not_carrier(member)
            else None
        )
    return clinical, carrier


def _indication_derived_statuses(
    manifest: PackageManifest, ped: ParsedPed, position: int, *, overrides: dict[str, dict[str, Any]]
) -> tuple[dict[str, dict[str, Any]], list[FamilyImportValidationIssue], list[FamilyImportValidationIssue]]:
    """The status each affected parent and each index of the indication at ``position`` gets
    from its inheritance model, with the errors and warnings that explain it.

    A status recorded for the member (``_recorded_statuses``) wins: a derived value only fills
    what none states, and where a recorded status contradicts the model, a warning says so. So under
    no model is affected derived for a parent recorded as not a carrier, or for an index recorded with
    a carrier status: a relative who was tested, and the disease haplotype may be read from it as such.
    Each status derived is reported as a warning too, so the user sees it before the import."""
    indication = manifest.indications[position]
    where = f"indications[{position}]"
    number = position + 1
    parents = sorted(set(indication.affected_parents))
    indexes = sorted(set(indication.indexes))
    errors: list[FamilyImportValidationIssue] = [
        _issue(
            "manifest_indication_member_unknown",
            f"{where}.members names '{sample_id}', which is not a member of the family",
            sample_id=sample_id,
        )
        for sample_id in sorted(set(indication.members) - set(ped.sample_ids))
    ]
    if indication.clear_donor is not None and not takes_clear_donor(indication.inheritance_model):
        errors.append(
            _issue(
                "manifest_clear_donor_model",
                f"{where}.clear_donor states that the {indication.clear_donor} donor is without the disorder, "
                "which only an indication with the inheritance_model XLR does",
            )
        )
    if not parents and not indexes:
        return {}, errors, []
    members = {member.iid: member for member in ped.members}
    fathers = {member.pid for member in ped.members if member.pid not in {"", "0"}}
    mothers = {member.mid for member in ped.members if member.mid not in {"", "0"}}
    inheritance_model = indication.inheritance_model
    derived: dict[str, dict[str, Any]] = {}
    warnings: list[FamilyImportValidationIssue] = []

    def derive(
        sample_id: str, member: PedMember, status: dict[str, str], *, role: str, code: str, key: str, hint: str = ""
    ) -> None:
        clinical, carrier = _recorded_statuses(manifest, member, position=position, overrides=overrides)
        asked = "affected" if "clinical_status" in status else "carrier"
        recorded = carrier if asked == "carrier" or (clinical is None and carrier == "not_carrier") else clinical
        if recorded == asked:
            return
        if recorded is not None:
            warnings.append(
                _issue(
                    f"{code}_status_conflict",
                    f"{sample_id} is recorded as {_AS_TESTED.get(recorded, recorded)} for indication {number}, though "
                    f"the {role} is {_AS_TESTED.get(asked, asked)} under {inheritance_model} inheritance; the "
                    "recorded status is kept.",
                    sample_id=sample_id,
                )
            )
            return
        derived[sample_id] = dict(status)
        if asked == "carrier":
            derived[sample_id]["carrier_evidence"] = {
                "derived_from": f"{where}.{key}",
                "inheritance_model": inheritance_model,
            }
        warnings.append(
            _issue(
                f"{code}_status",
                f"{sample_id} is recorded as {'a proven carrier' if asked == 'carrier' else asked} for "
                f"indication {number}: the {role} under {inheritance_model} inheritance.{hint}",
                sample_id=sample_id,
            )
        )

    for sample_id in parents:
        member = members.get(sample_id)
        if member is None:
            errors.append(
                _issue(
                    "manifest_affected_parent_unknown",
                    f"{where}.affected_parents names '{sample_id}', which is not a member of the family",
                    sample_id=sample_id,
                )
            )
            continue
        if sample_id not in fathers and sample_id not in mothers:
            errors.append(
                _issue(
                    "manifest_affected_parent_not_parent",
                    f"{where}.affected_parents names '{sample_id}', who is no one's parent in the PED",
                    sample_id=sample_id,
                )
            )
            continue
        if inheritance_model is None:
            warnings.append(
                _issue(
                    "pgt_affected_parent_needs_model",
                    f"{sample_id} is the affected parent of indication {number}, but "
                    f"{where}.inheritance_model is not set, so its statuses for the indication stay "
                    "as recorded. With the model set (AD, AR, XLD or XLR), the affected parent is "
                    "recorded as affected or as a proven carrier, as the model asks.",
                    sample_id=sample_id,
                )
            )
            continue
        status = _affected_parent_status(inheritance_model, is_father=sample_id in fathers)
        if status is None:
            warnings.append(
                _issue(
                    "pgt_affected_parent_no_status",
                    f"No status is derived for the affected parent {sample_id} under "
                    f"{inheritance_model} inheritance; record it under {where}.members.",
                    sample_id=sample_id,
                )
            )
            continue
        derive(sample_id, member, status, role="affected parent", code="pgt_affected_parent", key="affected_parents")

    for sample_id in indexes:
        member = members.get(sample_id)
        if member is None:
            errors.append(
                _issue(
                    "manifest_index_unknown",
                    f"{where}.indexes names '{sample_id}', which is not a member of the family",
                    sample_id=sample_id,
                )
            )
            continue
        if sample_id in parents:
            errors.append(
                _issue(
                    "manifest_index_is_affected_parent",
                    f"{where}.indexes names '{sample_id}', which is also the affected parent",
                    sample_id=sample_id,
                )
            )
            continue
        if inheritance_model is None:
            warnings.append(
                _issue(
                    "pgt_index_needs_model",
                    f"{sample_id} is the index of indication {number}, but {where}.inheritance_model "
                    "is not set, so its statuses for the indication stay as recorded. With the model "
                    "set, the index is recorded as affected (or, under XLR, a female index as a "
                    "proven carrier).",
                    sample_id=sample_id,
                )
            )
            continue
        status = _index_status(inheritance_model, sex=member.sex)
        if status is None:
            reason = (
                "its sex is not recorded, and under XLR it decides"
                if inheritance_model == "XLR"
                else f"{inheritance_model} inheritance gives none"
            )
            warnings.append(
                _issue(
                    "pgt_index_no_status",
                    f"No status is derived for the index {sample_id}: {reason}. Record it under "
                    f"{where}.members.",
                    sample_id=sample_id,
                )
            )
            continue
        clinical, carrier = _recorded_statuses(manifest, member, position=position, overrides=overrides)
        tested = _AS_TESTED.get(carrier or "")
        if "clinical_status" in status and tested and not is_affected(clinical):
            # Read as affected, a relative who was tested would name the haplotype it shares as the disease haplotype.
            warnings.append(
                _issue(
                    "pgt_index_tested_relative",
                    f"{sample_id}, the index of indication {number}, is recorded as {tested}, so it is not recorded as "
                    f"affected. If it has the disorder, record it as affected under {where}.members.",
                    sample_id=sample_id,
                )
            )
            continue
        derive(
            sample_id,
            member,
            status,
            role="index",
            code="pgt_index",
            key="indexes",
            hint=f" If the index is an unaffected relative, record its status under {where}.members.",
        )

    # Under AR, both parents of an affected child are obligate carriers. Where the index is the
    # embryos' parents' affected child, the parent the run did not trace is recorded as a proven
    # carrier too (the owner's decision of 2026-10-30); an index that is not their child says
    # nothing of the other parent.
    if inheritance_model == "AR":
        couples = {
            (member.pid, member.mid)
            for member in ped.members
            if member.pid not in {"", "0"}
            and member.mid not in {"", "0"}
            and (overrides.get(member.iid, {}).get("role") == "embryo" or member.iid in _ped_embryo_sample_ids(ped))
        }
        for sample_id in indexes:
            member = members.get(sample_id)
            if member is None or sample_id in parents or (member.pid, member.mid) not in couples:
                continue
            clinical, _carrier = _recorded_statuses(manifest, member, position=position, overrides=overrides)
            if not is_affected(clinical or derived.get(sample_id, {}).get("clinical_status")):
                continue
            for parent_id in (member.pid, member.mid):
                parent = members.get(parent_id)
                if parent is None or parent_id in parents or parent_id in derived:
                    continue
                derive(
                    parent_id,
                    parent,
                    {"carrier_status": "carrier", "carrier_type": "proven"},
                    role=f"parent of the affected index {sample_id}, an obligate carrier,",
                    code="pgt_index_parent",
                    key="indexes",
                )
    return derived, errors, warnings


def _carrier_test_errors(
    manifest: PackageManifest,
    ped: ParsedPed,
    position: int,
    derived: dict[str, dict[str, Any]],
    *,
    overrides: dict[str, dict[str, Any]],
) -> list[FamilyImportValidationIssue]:
    """The tests the indication at ``position`` states that it cannot hold (``carrier_test_refusal``):
    read with the carrier status recorded for the member, or derived."""
    indication = manifest.indications[position]
    errors: list[FamilyImportValidationIssue] = []
    for member in ped.members:
        stated = indication.members.get(member.iid)
        if stated is None or stated.carrier_test is None:
            continue
        _clinical, recorded = _recorded_statuses(manifest, member, position=position, overrides=overrides)
        carrier_status = recorded or derived.get(member.iid, {}).get("carrier_status")
        refused = carrier_test_refusal(stated.carrier_test, carrier_status, len(indication.causal_variants))
        if refused is not None:
            errors.append(
                _issue(
                    "manifest_carrier_test",
                    f"indications[{position}].members gives {member.iid} {refused}",
                    sample_id=member.iid,
                )
            )
    return errors


def _manifest_indication_statuses(
    manifest: PackageManifest, ped: ParsedPed, *, own: Mapping[str, Mapping[str, Any]] | None = None
) -> tuple[list[dict[str, dict[str, Any]]], list[FamilyImportValidationIssue], list[FamilyImportValidationIssue]]:
    """The statuses each of the manifest's indications derives for its members, in its order
    (``_indication_derived_statuses``), with the errors and warnings of all of them. ``own``: the members'
    own statuses as the import left them, which hold what the family knew where the package states none
    (``merge_member_values``)."""
    overrides = _manifest_member_overrides(manifest)
    for sample_id, statuses in (own or {}).items():
        known = {field: value for field, value in statuses.items() if _known_member_value(value)}
        overrides[sample_id] = {**overrides.get(sample_id, {}), **known}
    derived: list[dict[str, dict[str, Any]]] = []
    errors: list[FamilyImportValidationIssue] = []
    warnings: list[FamilyImportValidationIssue] = []
    for position in range(len(manifest.indications)):
        statuses, indication_errors, indication_warnings = _indication_derived_statuses(
            manifest, ped, position, overrides=overrides
        )
        derived.append(statuses)
        errors.extend(indication_errors)
        errors.extend(_carrier_test_errors(manifest, ped, position, statuses, overrides=overrides))
        warnings.extend(indication_warnings)
    return derived, errors, warnings
