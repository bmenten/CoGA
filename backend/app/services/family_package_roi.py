from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from fastapi import HTTPException
from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import canonical_uuid
from ..schemas import (
    FamilyImportValidationIssue,
    FamilyIndicationMemberOut,
    FamilyIndicationOut,
    FamilyRegionOfInterestOut,
)
from .data_scope import normalize_chromosome
from .family_identifiers import identifier_problem, visible
from .family_metadata_context import (
    FamilyMetadataContext,
    _resolve_family_assembly,
)
from .family_indications import (
    Indication,
    IndicationMember,
    indication_label,
    read_family_indications,
    takes_members_own_statuses,
    write_family_indications,
)
from .family_structure_audit import lock_family_pedigree
from .roi_gene_lookup import resolve_roi
from .stored_values import dict_or_empty

from .family_package_common import FamilyPackageBundle, ManifestIndication, _issue
from .family_package_pgt_metadata import _manifest_indication_statuses
from .family_package_members import (
    _fetch_existing_family,
    other_analyses_of,
)


# A region of interest of the manifest's indications that does not resolve. The PGT calls and the
# NIPT coverage check read the region of the family's indication, so an import whose manifest names
# one gives the family's indication that region or none, never a region the package does not
# name. The warning is in the validation, the dry run and the import's result.
MANIFEST_ROI_UNRESOLVED = "manifest_roi_unresolved"


# A validation or dry run with no assembly to look the manifest's region up in: no project,
# and no existing family in one.
MANIFEST_ROI_NOT_CHECKED = "manifest_roi_not_checked"


_ROI_UNREAD = "so no embryo is called and the NIPT coverage check reads no region"


def _roi_not_found(roi_query: str, number: int) -> str:
    return (
        f"The region of interest of indication {number} ({visible(roi_query)}) was not found: no "
        "gene of the assembly has that name, and it is not a region such as "
        "chr7:117480025-117668665."
    )


def _roi_text(row: Mapping[str, Any]) -> str:
    """An indication's region of interest as the family page names it: its label and its locus."""
    label = visible(str(row.get("roi_label") or row.get("roi_query") or ""))
    if row.get("roi_chr") is None or row.get("roi_start") is None or row.get("roi_end") is None:
        return label
    return f"{label}, {row['roi_chr']}:{row['roi_start']}-{row['roi_end']}"


async def _package_roi_assembly(
    session: AsyncSession,
    *,
    project_id: str | None,
    family_id: str | None,
) -> str | None:
    """The assembly an import looks the manifest's region of interest up in, as its family's
    context reads it (``build_family_metadata_context``): its project's, else the existing
    family's. None when there is neither, or the family's projects span several."""
    project_uuid = canonical_uuid((project_id or "").strip())
    if project_uuid is not None:
        found = await session.execute(
            text("SELECT assembly_id::text FROM projects WHERE id = CAST(:project_id AS uuid)"),
            {"project_id": project_uuid},
        )
        assembly_id = found.scalar_one_or_none()
        return str(assembly_id) if assembly_id else None
    family_id = (family_id or "").strip()
    if not family_id or identifier_problem(family_id) is not None:
        return None
    existing = await _fetch_existing_family(session, family_id=family_id)
    if existing is None:
        return None
    try:
        assembly_id, _assembly_name = await _resolve_family_assembly(
            session, family_uuid=str(existing["family_uuid"])
        )
    except HTTPException:
        return None
    return assembly_id


def _roi_queries(bundle: FamilyPackageBundle) -> list[tuple[int, str]]:
    """The regions of interest the manifest's indications name, each with its indication's
    number (1, 2, …, as the family's indications are numbered)."""
    return [
        (number, query)
        for number, indication in enumerate(bundle.manifest.indications, start=1)
        if (query := (indication.roi or "").strip())
    ]


async def manifest_roi_issues(
    session: AsyncSession,
    *,
    bundle: FamilyPackageBundle,
    project_id: str | None,
    family_id: str | None,
) -> list[FamilyImportValidationIssue]:
    """The warnings of a validation or dry run whose manifest names a region of interest the
    import will not resolve, one per such indication, looked up as the import looks it up
    (``_package_roi_assembly``): the import gives that indication no region, or, of a family that
    holds another analysis and a region (``_keeps_family_roi``), keeps the family's indications.
    Empty when every region the manifest names resolves."""
    queries = _roi_queries(bundle)
    if not queries:
        return []
    assembly_id = await _package_roi_assembly(session, project_id=project_id, family_id=family_id)
    if assembly_id is None:
        return [
            _issue(
                MANIFEST_ROI_NOT_CHECKED,
                f"The region of interest of indication {number} ({visible(query)}) was not checked: it "
                "is looked up in the assembly of the family's project, and none is chosen. Choose the "
                "project the family is imported into.",
            )
            for number, query in queries
        ]
    unresolved = [
        (number, query)
        for number, query in queries
        if await resolve_roi(session, assembly_id=assembly_id, query=query) is None
    ]
    if not unresolved:
        return []
    if family_id and await _keeps_family_roi(session, family_id=family_id, bundle=bundle):
        outcome = (
            "The family holds another analysis and keeps its indications and their regions of "
            "interest: correct the package's indication."
        )
    else:
        outcome = (
            f"The import gives the indication no region of interest, {_ROI_UNREAD}: correct the "
            "package's indication, or set the region on the family page after the import."
        )
    return [_issue(MANIFEST_ROI_UNRESOLVED, f"{_roi_not_found(query, number)} {outcome}") for number, query in unresolved]


# The issue of a package whose indication states what the indication of that number of a family
# holding another analysis does not hold (``indication_conflict_message``).
INDICATION_CONFLICT = "package_indication_conflict"


async def _family_roi_rows(session: AsyncSession, family_id: str) -> dict[int, dict[str, Any]]:
    """The regions of interest of the family's indications, by the indication's number: those that
    resolved."""
    rows = (
        await session.execute(
            text(
                """
                SELECT i.position, i.roi_query, i.roi_label, i.roi_chr, i.roi_start, i.roi_end
                FROM family_indications i
                JOIN families f ON f.id = i.family_id
                WHERE f.family_id = :family_id AND i.roi_chr IS NOT NULL
                ORDER BY i.position
                """
            ),
            {"family_id": family_id},
        )
    ).mappings().all()
    return {int(row["position"]): dict(row) for row in rows}


async def _keeps_family_roi(session: AsyncSession, *, family_id: str, bundle: FamilyPackageBundle) -> bool:
    """Whether an import of ``bundle`` leaves the family's indications as they are: the family
    holds another analysis and an indication with a region (``indication_conflict_message``)."""
    if not bundle.manifest.indications:
        return False
    if not await other_analyses_of(session, family_id=family_id, analysis=bundle.manifest.analysis_key):
        return False
    return bool(await _family_roi_rows(session, family_id))


def _member_differences(
    indication: ManifestIndication, derived: Mapping[str, Mapping[str, Any]], held: FamilyIndicationOut
) -> list[str]:
    """What the package's ``indication`` states or derives (``derived``) for a member that the
    family's indication ``held`` does not hold: its status, its carrier status, its role (the
    affected parent, an index). Read as the import would give them (``_indication_members``),
    over no status of the member's own, so that only what the package itself says is compared."""
    named = {*indication.members, *derived, *indication.affected_parents, *indication.indexes}
    held_members = {member.sample_id: member for member in held.members}
    differences: list[str] = []
    for stated in _indication_members(indication, base={sample_id: {} for sample_id in sorted(named)}, derived=derived):
        own = held_members.get(stated.sample_id, FamilyIndicationMemberOut(sample_id=stated.sample_id))
        name = visible(stated.sample_id)
        if stated.clinical_status != "unknown" and stated.clinical_status != own.clinical_status:
            differences.append(f"{name} {stated.clinical_status}, the family's {own.clinical_status}")
        if stated.carrier_status != "unknown" and (stated.carrier_status, stated.carrier_type) != (
            own.carrier_status,
            own.carrier_type,
        ):
            differences.append(
                f"{name} {_carrier_text(stated.carrier_status, stated.carrier_type)}, "
                f"the family's {_carrier_text(own.carrier_status, own.carrier_type)}"
            )
        if stated.pgt_role is not None and stated.pgt_role != own.pgt_role:
            differences.append(f"{name} {_role_text(stated.pgt_role)}, the family's {_role_text(own.pgt_role)}")
    return differences


def _carrier_text(carrier_status: str, carrier_type: str | None) -> str:
    return f"{carrier_type} {carrier_status}" if carrier_type else carrier_status


def _role_text(role: str | None) -> str:
    return {"affected_parent": "the affected parent", "index": "an index"}.get(role or "", "no role")


def _region_differences(roi: Mapping[str, Any] | None, held: FamilyRegionOfInterestOut | None) -> list[str]:
    """The region of interest the package's indication names (``roi``, as ``resolve_roi`` found
    it; None when it names none or it does not resolve), when it is another locus than the family's
    indication's ``held``."""
    if roi is None:
        return []
    locus = (normalize_chromosome(str(roi["chr"])), int(roi["start"]), int(roi["end"]))
    if held is not None and locus == (normalize_chromosome(held.chr), held.start, held.end):
        return []
    family = "none" if held is None else f"{visible(held.label)}, {held.chr}:{held.start}-{held.end}"
    return [
        f"the region of interest {visible(str(roi['query']))} ({roi['chr']}:{roi['start']}-{roi['end']}), "
        f"the family's {family}"
    ]


def _indication_differences(
    indication: ManifestIndication,
    derived: Mapping[str, Mapping[str, Any]],
    roi: Mapping[str, Any] | None,
    held: FamilyIndicationOut,
) -> list[str]:
    """What the package's ``indication`` states that the family's indication ``held`` does not
    hold: its region of interest (``_region_differences``), its inheritance model, and its
    members' statuses and roles (``_member_differences``)."""
    model = (
        [f"the inheritance model {indication.inheritance_model}, the family's {held.inheritance_model or 'none'}"]
        if indication.inheritance_model is not None and indication.inheritance_model != held.inheritance_model
        else []
    )
    return [*_region_differences(roi, held.roi), *model, *_member_differences(indication, derived, held)]


async def indication_conflict_message(
    session: AsyncSession, *, family_id: str | None, bundle: FamilyPackageBundle, project_id: str | None
) -> str | None:
    """Why a package cannot be imported into the family ``family_id`` that holds another
    analysis and a region (``_keeps_family_roi``): one of its indications states what the family's
    indication of that number does not hold, or the family holds no indication of that number. As
    a member's known values (the owner's decision of 2026-11-20), a family holding another
    analysis keeps the indications it has, and a package only gives them to a family without; a
    package that states otherwise is refused before anything is written (the owner's decision of
    2026-12-21), so that the calls never read an indication other than the one its package states.
    Compared is what the package states or derives: a region of interest that resolves, an
    inheritance model, and each member's status, carrier status and role (``_member_differences``);
    a region that does not resolve is left to the delivery's check and a dry run
    (``manifest_roi_issues``), and a member the package names no status for is not compared.
    None when there is no such difference."""
    if not family_id or identifier_problem(family_id) is not None:
        return None
    if not await _keeps_family_roi(session, family_id=family_id, bundle=bundle):
        return None
    existing = await _fetch_existing_family(session, family_id=family_id)
    if existing is None:
        return None
    held = {item.position: item for item in await read_family_indications(session, str(existing["family_uuid"]))}
    assembly_id = await _package_roi_assembly(session, project_id=project_id, family_id=family_id)
    derived, _errors, _warnings = _manifest_indication_statuses(bundle.manifest, bundle.ped)
    for number, (indication, statuses) in enumerate(zip(bundle.manifest.indications, derived, strict=True), start=1):
        ours = held.get(number)
        if ours is None:
            differences = [f"an indication {number}, which the family does not hold"]
        else:
            query = (indication.roi or "").strip()
            roi = await resolve_roi(session, assembly_id=assembly_id, query=query) if query else None
            differences = _indication_differences(indication, statuses, roi, ours)
        if differences:
            return (
                f"The package's indication {number} states {'; '.join(differences)}, but family "
                f"'{visible(family_id)}' holds another analysis and keeps its indications. A package of one of "
                "its analyses does not change the family's indications: correct the package's indication "
                "(Correct…), or change the indication on the family page first."
            )
    return None


async def _member_statuses(
    session: AsyncSession, *, family_uuid: str, bundle: FamilyPackageBundle
) -> dict[str, dict[str, Any]]:
    """The package's members' own statuses, as the import left them (``family_members``, written
    before): every member an indication lists, and the statuses the manifest's only indication
    takes (``takes_members_own_statuses``)."""
    rows = (
        await session.execute(
            text(
                """
                SELECT s.sample_id, fm.clinical_status, fm.carrier_status, fm.carrier_type, fm.carrier_evidence
                FROM family_members fm
                JOIN samples s ON s.id = fm.sample_id
                WHERE fm.family_id = CAST(:family_uuid AS uuid) AND s.sample_id IN :sample_ids
                ORDER BY s.sample_id
                """
            ).bindparams(bindparam("sample_ids", expanding=True)),
            {"family_uuid": family_uuid, "sample_ids": sorted({member.iid for member in bundle.ped.members})},
        )
    ).mappings().all()
    return {
        str(row["sample_id"]): {
            "clinical_status": str(row["clinical_status"]),
            "carrier_status": str(row["carrier_status"]),
            "carrier_type": row["carrier_type"],
            "carrier_evidence": dict_or_empty(row["carrier_evidence"]),
        }
        for row in rows
    }


def _indication_members(
    indication: ManifestIndication, *, base: Mapping[str, Mapping[str, Any]], derived: Mapping[str, Mapping[str, Any]]
) -> tuple[IndicationMember, ...]:
    """The members of ``base`` as ``indication`` lists them: each with the statuses ``base``
    gives it (the member's own for a manifest's only indication, none otherwise), the statuses the indication
    states for it over them, the statuses its model derives (``derived``) where it is still
    unknown, and the role the indication gives it, the affected parent or an index."""
    roles = {
        **{sample_id: "affected_parent" for sample_id in indication.affected_parents},
        **{sample_id: "index" for sample_id in indication.indexes},
    }
    members: list[IndicationMember] = []
    for sample_id, held in base.items():
        statuses: dict[str, Any] = {"clinical_status": "unknown", "carrier_status": "unknown", **held}
        stated = indication.members.get(sample_id)
        if stated is not None and stated.clinical_status is not None:
            statuses["clinical_status"] = stated.clinical_status
        if stated is not None and (stated.carrier_status is not None or stated.carrier_type is not None):
            statuses.update(
                carrier_status="carrier" if stated.carrier_type else stated.carrier_status,
                carrier_type=stated.carrier_type,
                carrier_evidence={},
            )
        found = derived.get(sample_id, {})
        if "clinical_status" in found and statuses["clinical_status"] == "unknown":
            statuses["clinical_status"] = found["clinical_status"]
        if "carrier_status" in found and statuses["carrier_status"] == "unknown":
            statuses.update(
                carrier_status=found["carrier_status"],
                carrier_type=found.get("carrier_type"),
                carrier_evidence=found.get("carrier_evidence", {}),
            )
        members.append(
            IndicationMember(
                sample_id=sample_id,
                clinical_status=statuses["clinical_status"],
                carrier_status=statuses["carrier_status"],
                carrier_type=statuses.get("carrier_type"),
                carrier_evidence=statuses.get("carrier_evidence") or {},
                pgt_role=roles.get(sample_id),
            )
        )
    return tuple(members)


def _region_left_out(
    context: FamilyMetadataContext, *, number: int, roi_query: str | None, earlier: Mapping[str, Any] | None
) -> FamilyImportValidationIssue | None:
    """The warning of an import that leaves the family's indication ``number`` without a region
    of interest: the manifest's was not found or not looked up, or it names none while the
    family's indication had one (``earlier``). It names the region cleared. None when the
    manifest names none and the family's indication had none."""
    if not roi_query and earlier is None:
        return None
    if not roi_query:
        reason = f"Indication {number} names no region of interest."
    elif context.assembly_id:
        reason = _roi_not_found(roi_query, number)
    else:
        reason = (
            f"The region of interest of indication {number} ({visible(roi_query)}) was not looked up: "
            "the family is in no project with an assembly."
        )
    outcome = (
        f"The region of interest of the family's indication {number} ({_roi_text(earlier)}) was cleared"
        if earlier is not None
        else f"The family's indication {number} has no region of interest"
    )
    return _issue(MANIFEST_ROI_UNRESOLVED, f"{reason} {outcome}, {_ROI_UNREAD}: set it on the family page.")


async def _apply_manifest_indications(
    session: AsyncSession,
    *,
    bundle: FamilyPackageBundle,
    context: FamilyMetadataContext,
    keep_family_roi: bool = False,
) -> list[FamilyImportValidationIssue]:
    """Make the indications the manifest names the family's: each with its region of interest,
    its inheritance model, and each of the package's members with its statuses for it and its
    role (``_indication_members``). The manifest's only indication takes the members' own
    statuses, and none does beside another (``takes_members_own_statuses``); the statuses an
    indication's model derives (``_manifest_indication_statuses``) go into the indication only,
    never into the members' own.
    The indications are the manifest's whole: one whose region does not resolve, or that names
    none, has none, since the PGT calls and the NIPT coverage check read an indication's region
    and the one the family had need not be the one this package is for. The warnings returned
    then say so and name each region cleared (``_region_left_out``); the import puts them in its
    result. A manifest that names no indication leaves the family's indications as they are, as
    does ``keep_family_roi``: the family holds another analysis and a region
    (``_keeps_family_roi``), which it keeps whatever the manifest names (``indication_conflict_message``
    refused one that states otherwise before the import began)."""
    if keep_family_roi or not bundle.manifest.indications:
        return []
    # Under the family's pedigree lock, as the indication editor saves (``save_family_indications``):
    # a save that read the indications before this changes them is refused, never applied over it.
    await lock_family_pedigree(session, context.family_id)
    held = await _family_roi_rows(session, context.family_id)
    own = await _member_statuses(session, family_uuid=context.family_uuid, bundle=bundle)
    derived, _errors, _warnings = _manifest_indication_statuses(bundle.manifest, bundle.ped)
    base = own if takes_members_own_statuses(len(bundle.manifest.indications)) else {sample_id: {} for sample_id in own}
    indications: list[Indication] = []
    issues: list[FamilyImportValidationIssue] = []
    for number, (indication, statuses) in enumerate(zip(bundle.manifest.indications, derived, strict=True), start=1):
        roi_query = (indication.roi or "").strip() or None
        roi = await resolve_roi(session, assembly_id=context.assembly_id, query=roi_query) if roi_query else None
        if roi is None and (
            left_out := _region_left_out(context, number=number, roi_query=roi_query, earlier=held.get(number))
        ):
            issues.append(left_out)
        indications.append(
            Indication(
                label=indication.label or indication_label(roi_query, roi),
                roi_query=roi_query,
                roi=roi,
                inheritance_model=indication.inheritance_model,
                members=_indication_members(indication, base=base, derived=statuses),
            )
        )
    await write_family_indications(session, context.family_uuid, indications)
    await session.commit()
    return issues
