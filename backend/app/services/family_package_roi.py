from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from fastapi import HTTPException
from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import canonical_uuid
from ..schemas import (
    FamilyImportValidationIssue,
)
from .data_scope import normalize_chromosome
from .family_identifiers import identifier_problem, visible
from .family_metadata_context import (
    FamilyMetadataContext,
    _resolve_family_assembly,
)
from .family_indications import Indication, IndicationMember, indication_label, write_family_indications
from .roi_gene_lookup import resolve_roi
from .stored_values import dict_or_empty

from .family_package_common import FamilyPackageBundle, _issue
from .family_package_manifest import _manifest_roi_value
from .family_package_pgt_metadata import _manifest_affected_parents, _manifest_indexes, _manifest_pgt_metadata
from .family_package_members import (
    _fetch_existing_family,
    other_analyses_of,
)


# A manifest's region of interest that does not resolve. The PGT calls and the NIPT
# coverage check read the region of the family's indication, so an import whose manifest names
# one gives the family's indication that region or none, never a region the package does not
# name. The warning is in the validation, the dry run and the import's result.
MANIFEST_ROI_UNRESOLVED = "manifest_roi_unresolved"


# A validation or dry run with no assembly to look the manifest's region up in: no project,
# and no existing family in one.
MANIFEST_ROI_NOT_CHECKED = "manifest_roi_not_checked"


_ROI_UNREAD = "so no embryo is called and the NIPT coverage check reads no region"


def _roi_not_found(roi_query: str) -> str:
    return (
        f"The manifest's region of interest ({visible(roi_query)}) was not found: no gene of the "
        "assembly has that name, and it is not a region such as chr7:117480025-117668665."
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


async def manifest_roi_issue(
    session: AsyncSession,
    *,
    roi_query: str | None,
    project_id: str | None,
    family_id: str | None,
    bundle: FamilyPackageBundle | None = None,
) -> FamilyImportValidationIssue | None:
    """The warning of a validation or dry run whose manifest names a region of interest the
    import will not resolve, looked up as the import looks it up (``_package_roi_assembly``):
    the import gives the family's indication no region, or, of a family that holds another
    analysis and a region (``_keeps_family_roi`` of ``bundle``), keeps the family's indication.
    None when the manifest names none, or it resolves."""
    roi_query = (roi_query or "").strip()
    if not roi_query:
        return None
    assembly_id = await _package_roi_assembly(session, project_id=project_id, family_id=family_id)
    if assembly_id is None:
        return _issue(
            MANIFEST_ROI_NOT_CHECKED,
            f"The manifest's region of interest ({visible(roi_query)}) was not checked: it is "
            "looked up in the assembly of the family's project, and none is chosen. Choose the "
            "project the family is imported into.",
        )
    if await resolve_roi(session, assembly_id=assembly_id, query=roi_query) is not None:
        return None
    if bundle is not None and family_id and await _keeps_family_roi(session, family_id=family_id, bundle=bundle):
        return _issue(
            MANIFEST_ROI_UNRESOLVED,
            f"{_roi_not_found(roi_query)} The family holds another analysis and keeps its indication "
            "and its region of interest: correct the manifest's roi.",
        )
    return _issue(
        MANIFEST_ROI_UNRESOLVED,
        f"{_roi_not_found(roi_query)} The import gives the family's indication no region of interest, "
        f"{_ROI_UNREAD}: correct the manifest's roi, or set the region on the family page after "
        "the import.",
    )


# The issue of a package that names another region of interest than the one a family holding
# another analysis has (``roi_conflict_message``).
ROI_CONFLICT = "package_roi_conflict"


async def _family_roi_row(session: AsyncSession, family_id: str) -> dict[str, Any] | None:
    """The region of interest of the family's indication, None while it has none that resolved."""
    row = (
        await session.execute(
            text(
                """
                SELECT i.roi_query, i.roi_label, i.roi_chr, i.roi_start, i.roi_end
                FROM family_indications i
                JOIN families f ON f.id = i.family_id
                WHERE f.family_id = :family_id AND i.roi_chr IS NOT NULL
                ORDER BY i.position
                LIMIT 1
                """
            ),
            {"family_id": family_id},
        )
    ).mappings().first()
    return dict(row) if row is not None else None


async def _keeps_family_roi(session: AsyncSession, *, family_id: str, bundle: FamilyPackageBundle) -> bool:
    """Whether an import of ``bundle`` leaves the family's indication as it is: the family holds
    another analysis and its indication has a region (``roi_conflict_message``)."""
    if not _manifest_roi_value(bundle.manifest):
        return False
    if not await other_analyses_of(session, family_id=family_id, analysis=bundle.manifest.analysis_key):
        return False
    return await _family_roi_row(session, family_id) is not None


async def roi_conflict_message(
    session: AsyncSession, *, family_id: str | None, bundle: FamilyPackageBundle, project_id: str | None
) -> str | None:
    """Why a package cannot be imported into the family ``family_id`` that holds another
    analysis: its manifest names a region of interest that resolves to another locus than the
    one the family's indication holds. As a member's known values (the owner's decision of
    2026-11-20), a family holding another analysis keeps the indication it has, and a package
    only gives one to a family without one; a package that states another region is refused
    before anything is written.
    None when the family holds no other analysis, has no region, or the package names none, the
    same one, or one that does not resolve (the import keeps the family's; a delivery's check and
    a dry run say so, ``manifest_roi_issue``)."""
    roi_query = _manifest_roi_value(bundle.manifest)
    if not roi_query or not family_id or identifier_problem(family_id) is not None:
        return None
    if not await other_analyses_of(session, family_id=family_id, analysis=bundle.manifest.analysis_key):
        return None
    held = await _family_roi_row(session, family_id)
    if held is None:
        return None
    assembly_id = await _package_roi_assembly(session, project_id=project_id, family_id=family_id)
    roi = await resolve_roi(session, assembly_id=assembly_id, query=roi_query)
    if roi is None:
        return None
    if (normalize_chromosome(str(roi["chr"])), int(roi["start"]), int(roi["end"])) == (
        normalize_chromosome(str(held["roi_chr"])),
        int(held["roi_start"]),
        int(held["roi_end"]),
    ):
        return None
    return (
        f"The package names the region of interest {visible(roi_query)} ({roi['chr']}:{roi['start']}-{roi['end']}), "
        f"but family '{visible(family_id)}' holds another analysis and its region is {_roi_text(held)}. "
        "A package of one of its analyses does not change the family's indication: correct the package's roi "
        "(Correct…), or change the indication on the family page first."
    )


async def _indication_members(
    session: AsyncSession, *, family_uuid: str, bundle: FamilyPackageBundle
) -> tuple[IndicationMember, ...]:
    """The package's members as its indication lists them: each with the statuses the import left
    it (``family_members``, written before), and the role the manifest's PGT metadata gives it,
    the affected parent or an index."""
    roles = {
        **{sample_id: "affected_parent" for sample_id in _manifest_affected_parents(bundle.manifest)},
        **{sample_id: "index" for sample_id in _manifest_indexes(bundle.manifest)},
    }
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
    return tuple(
        IndicationMember(
            sample_id=str(row["sample_id"]),
            clinical_status=str(row["clinical_status"]),
            carrier_status=str(row["carrier_status"]),
            carrier_type=row["carrier_type"],
            carrier_evidence=dict_or_empty(row["carrier_evidence"]),
            pgt_role=roles.get(str(row["sample_id"])),
        )
        for row in rows
    )


async def _region_left_out(
    session: AsyncSession, *, context: FamilyMetadataContext, roi_query: str | None
) -> FamilyImportValidationIssue | None:
    """The warning of an import that leaves the family's indication without a region of interest:
    the manifest's was not found or not looked up, or it names none while the family had one. It
    names the region cleared. None when the manifest names none and the family had none."""
    earlier = await _family_roi_row(session, context.family_id)
    if not roi_query and earlier is None:
        return None
    if not roi_query:
        reason = "The manifest names no region of interest."
    elif context.assembly_id:
        reason = _roi_not_found(roi_query)
    else:
        reason = (
            f"The manifest's region of interest ({visible(roi_query)}) was not looked up: "
            "the family is in no project with an assembly."
        )
    outcome = (
        f"The region of interest of the family's indication ({_roi_text(earlier)}) was cleared"
        if earlier is not None
        else "The family's indication has no region of interest"
    )
    return _issue(MANIFEST_ROI_UNRESOLVED, f"{reason} {outcome}, {_ROI_UNREAD}: set it on the family page.")


async def _apply_manifest_indication(
    session: AsyncSession,
    *,
    bundle: FamilyPackageBundle,
    context: FamilyMetadataContext,
    keep_family_roi: bool = False,
) -> FamilyImportValidationIssue | None:
    """Make the indication the manifest names the family's: its region of interest, the
    inheritance model of its PGT metadata, and each of the package's members with the statuses
    the import left it and its role (``_indication_members``). The indication is the manifest's
    whole: one whose region does not resolve, or that names none, has none, since the PGT calls and
    the NIPT coverage check read the indication's region and the one the family had need not be
    the one this package is for. The warning returned then says so and names the region cleared
    (``_region_left_out``); the import puts it in its result. A manifest that names no region and
    no PGT metadata leaves the family's indications as they are, as does ``keep_family_roi``: the
    family holds another analysis and a region (``_keeps_family_roi``), which it keeps whatever
    the manifest names (``roi_conflict_message`` refused one that states another before the
    import began)."""
    roi_query = _manifest_roi_value(bundle.manifest)
    pgt_metadata = _manifest_pgt_metadata(bundle.manifest)
    if keep_family_roi or not (roi_query or pgt_metadata):
        return None
    roi = await resolve_roi(session, assembly_id=context.assembly_id, query=roi_query) if roi_query else None
    issue = await _region_left_out(session, context=context, roi_query=roi_query) if roi is None else None
    await write_family_indications(
        session,
        context.family_uuid,
        [
            Indication(
                label=indication_label(roi_query, roi),
                roi_query=roi_query or None,
                roi=roi,
                inheritance_model=pgt_metadata.get("inheritance_model"),
                members=await _indication_members(session, family_uuid=context.family_uuid, bundle=bundle),
            )
        ],
    )
    await session.commit()
    return issue
