from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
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
from .roi_gene_lookup import resolve_roi

from .family_package_common import FamilyPackageBundle, _issue
from .family_package_manifest import _manifest_roi_value
from .family_package_members import (
    _fetch_existing_family,
    other_analyses_of,
)


# A manifest's region of interest that does not resolve. The PGT calls and the NIPT
# coverage check read the family's region of interest, so an import whose manifest names one
# leaves the family with that region or with none, never with a region the package does not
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
    """A family's region of interest as the family page names it: its label and its locus."""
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
    the import leaves the family without one, or, of a family that holds another analysis and a
    region (``_keeps_family_roi`` of ``bundle``), keeps the family's. None when the manifest
    names none, or it resolves."""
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
            f"{_roi_not_found(roi_query)} The family holds another analysis and keeps its region of "
            "interest: correct the manifest's roi.",
        )
    return _issue(
        MANIFEST_ROI_UNRESOLVED,
        f"{_roi_not_found(roi_query)} The import leaves the family without a region of interest, "
        f"{_ROI_UNREAD}: correct the manifest's roi, or set the region on the family page after "
        "the import.",
    )


# The issue of a package that names another region of interest than the one a family holding
# another analysis has (``roi_conflict_message``).
ROI_CONFLICT = "package_roi_conflict"


async def _family_roi_row(session: AsyncSession, family_id: str) -> dict[str, Any] | None:
    row = (
        await session.execute(
            text(
                """
                SELECT roi_query, roi_label, roi_chr, roi_start, roi_end
                FROM families
                WHERE family_id = :family_id
                """
            ),
            {"family_id": family_id},
        )
    ).mappings().first()
    return dict(row) if row is not None and row.get("roi_chr") is not None else None


async def _keeps_family_roi(session: AsyncSession, *, family_id: str, bundle: FamilyPackageBundle) -> bool:
    """Whether an import of ``bundle`` leaves the family's region of interest as it is: the
    family holds another analysis and has a region (``roi_conflict_message``)."""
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
    one the family holds. As a member's known values (the owner's decision of 2026-11-20), a
    family holding another analysis keeps the region it has, and a package only gives one to a
    family without one; a package that states another is refused before anything is written.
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
        "A package of one of its analyses does not change the family's region: correct the package's roi "
        "(Correct…), or change the region on the family page first."
    )


async def _apply_manifest_roi(
    session: AsyncSession,
    *,
    bundle: FamilyPackageBundle,
    context: FamilyMetadataContext,
    keep_family_roi: bool = False,
) -> FamilyImportValidationIssue | None:
    """Give the family the region of interest its manifest names. One that does not resolve
    clears the family's: the PGT calls and the NIPT coverage check read the family's
    region, and the one it had need not be the one this package names. The warning returned
    then says so and names the region cleared; the import puts it in its result.
    ``keep_family_roi``: the family holds another analysis and a region (``_keeps_family_roi``),
    which it keeps whatever the manifest names."""
    roi_query = _manifest_roi_value(bundle.manifest)
    if not roi_query:
        return None
    # A family that holds another analysis keeps the region it has (``roi_conflict_message``
    # refused one that states another before the import began): a package gives one only to a
    # family without one, and one that does not resolve clears nothing.
    if keep_family_roi:
        return None
    roi = await resolve_roi(
        session,
        assembly_id=context.assembly_id,
        query=roi_query,
    )
    issue: FamilyImportValidationIssue | None = None
    if roi is None:
        earlier = (
            await session.execute(
                text(
                    """
                    SELECT roi_query, roi_label, roi_chr, roi_start, roi_end
                    FROM families
                    WHERE id = CAST(:family_uuid AS uuid)
                    """
                ),
                {"family_uuid": context.family_uuid},
            )
        ).mappings().first()
        reason = (
            _roi_not_found(roi_query)
            if context.assembly_id
            else (
                f"The manifest's region of interest ({visible(roi_query)}) was not looked up: "
                "the family is in no project with an assembly."
            )
        )
        if earlier is not None and earlier.get("roi_query"):
            outcome = (
                f"The family's region of interest ({_roi_text(dict(earlier))}) was cleared, "
                f"{_ROI_UNREAD}: set it on the family page."
            )
        else:
            outcome = f"The family has no region of interest, {_ROI_UNREAD}: set it on the family page."
        issue = _issue(MANIFEST_ROI_UNRESOLVED, f"{reason} {outcome}")
        # Cleared, and nothing goes into the family's metadata: the warning is in the
        # import's result.
        roi = dict.fromkeys(("query", "label", "source", "assembly_id", "chr", "start", "end"))
    await session.execute(
        text(
            """
            UPDATE families
            SET roi_query = :query,
                roi_label = :label,
                roi_source = :source,
                roi_assembly_id = CAST(:assembly_id AS uuid),
                roi_chr = :chr,
                roi_start = :start,
                roi_end = :end
            WHERE id = CAST(:family_uuid AS uuid)
            """
        ),
        {
            "family_uuid": context.family_uuid,
            "query": roi["query"],
            "label": roi["label"],
            "source": roi["source"],
            "assembly_id": roi["assembly_id"],
            "chr": roi["chr"],
            "start": roi["start"],
            "end": roi["end"],
        },
    )
    await session.commit()
    return issue
