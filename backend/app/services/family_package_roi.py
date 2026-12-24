from __future__ import annotations

from collections.abc import Mapping, Sequence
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
from ..schemas.families import ClearDonor
from .causal_variants import misplaced_variant, variants_outside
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
)
from .family_indication_writer import set_family_indications
from .family_structure_audit import lock_family_pedigree
from .pgt_embryo_calls import is_embryo
from .roi_gene_lookup import resolve_roi, why_no_region
from .stored_values import dict_or_empty

from .family_package_causal_variants import same_region, with_the_familys
from .family_package_common import FamilyPackageBundle, ManifestIndication, _issue
from .family_package_pgt_metadata import _manifest_indication_statuses
from .family_package_provenance import _package_members
from .family_package_members import (
    _fetch_existing_family,
    other_analyses_of,
)


# A region of interest of the manifest's indications that does not resolve. The PGT calls and the
# NIPT coverage check read the region of the family's indication, so an import whose manifest names
# one gives the family's indication that region or none, never a region the package does not
# name. The warning is in the validation, the dry run and the import's result.
MANIFEST_ROI_UNRESOLVED = "manifest_roi_unresolved"


# An indication of the family that the manifest's do not include: the import removes it, since the
# family's indications are the manifest's whole. The warning is in the import's result.
MANIFEST_INDICATION_REMOVED = "manifest_indication_removed"


# A donor an indication the family keeps states to be without its disorder, which the manifest does not
# state: the calls read the statement for the package's embryos too, and they may have another donor. The
# warning is in the validation, the dry run and the import's result.
MANIFEST_CLEAR_DONOR_KEPT = "manifest_clear_donor_kept"


# A causal variant the manifest names on another chromosome than its indication's region of interest,
# or that is on none: the package is refused, as the variant or the region is not the request's.
CAUSAL_VARIANT_MISPLACED = "package_causal_variant_misplaced"


# One on that chromosome, outside the region: the import takes it.
CAUSAL_VARIANT_OUTSIDE = "package_causal_variant_outside"


# A validation or dry run with no assembly to look the manifest's region up in: no project,
# and no existing family in one.
MANIFEST_ROI_NOT_CHECKED = "manifest_roi_not_checked"


_ROI_UNREAD = "so no embryo is called and the NIPT coverage check reads no region"


async def _roi_not_found(session: AsyncSession, roi_query: str, number: int) -> str:
    why = await why_no_region(session, roi_query)
    return f"The region of interest of indication {number} ({visible(roi_query)}) was not found: {why}"


def _region_text(roi: FamilyRegionOfInterestOut) -> str:
    """An indication's region of interest as the family page names it: its label and its locus."""
    return f"{visible(roi.label)}, {roi.chr}:{roi.start}-{roi.end}"


async def package_assembly(
    session: AsyncSession,
    *,
    project_id: str | None,
    family_id: str | None,
) -> tuple[str | None, str | None]:
    """The assembly (its id and its name) an import stores a package under, as its family's
    context reads it (``build_family_metadata_context``): its project's, else the existing
    family's. Neither when there is no such project or family, or the family's projects span
    several."""
    project_uuid = canonical_uuid((project_id or "").strip())
    if project_uuid is not None:
        found = await session.execute(
            text(
                """
                SELECT a.id::text AS assembly_id, a.assembly_name
                FROM projects p
                JOIN assemblies a ON a.id = p.assembly_id
                WHERE p.id = CAST(:project_id AS uuid)
                """
            ),
            {"project_id": project_uuid},
        )
        row = found.mappings().first()
        return (row["assembly_id"], row["assembly_name"]) if row is not None else (None, None)
    family_id = (family_id or "").strip()
    if not family_id or identifier_problem(family_id) is not None:
        return None, None
    existing = await _fetch_existing_family(session, family_id=family_id)
    if existing is None:
        return None, None
    try:
        return await _resolve_family_assembly(session, family_uuid=str(existing["family_uuid"]))
    except HTTPException:
        return None, None


def _roi_queries(bundle: FamilyPackageBundle) -> list[tuple[int, str]]:
    """The regions of interest the manifest's indications name, each with its indication's
    number (1, 2, …, as the family's indications are numbered)."""
    return [
        (number, query)
        for number, indication in enumerate(bundle.manifest.indications, start=1)
        if (query := (indication.roi or "").strip())
    ]


async def causal_variant_issues(
    session: AsyncSession, *, bundle: FamilyPackageBundle, project_id: str | None, family_id: str | None
) -> tuple[str | None, list[FamilyImportValidationIssue]]:
    """Why a package cannot be imported for a causal variant it names (``misplaced_variant``), or None,
    and a warning for each indication with one outside its region of interest. The region is looked up
    as the import looks it up; one that does not resolve tells no chromosome."""
    outside: list[FamilyImportValidationIssue] = []
    if not any(indication.causal_variants for indication in bundle.manifest.indications):
        return None, outside
    assembly_id, assembly_name = await package_assembly(session, project_id=project_id, family_id=family_id)
    for number, indication in enumerate(bundle.manifest.indications, start=1):
        query = (indication.roi or "").strip()
        roi = await resolve_roi(session, assembly_id=assembly_id, query=query) if query else None
        misplaced = misplaced_variant(indication.causal_variants, roi, assembly_name)
        if misplaced is not None:
            return f"The package's indication {number}: {misplaced}. Correct the package's indication (Correct…).", []
        beside = variants_outside(indication.causal_variants, roi)
        if beside:
            outside.append(
                _issue(
                    CAUSAL_VARIANT_OUTSIDE,
                    f"The package's indication {number}: causal variant {' and '.join(map(str, beside))} "
                    "outside the region of interest. Check the variant and the region.",
                )
            )
    return None, outside


async def manifest_indication_issues(
    session: AsyncSession,
    *,
    bundle: FamilyPackageBundle,
    project_id: str | None,
    family_id: str | None,
) -> list[FamilyImportValidationIssue]:
    """The warnings of a validation or dry run of what the import will do to the family's
    indications, read as the import reads them: a region of interest it will not resolve
    (``_roi_issues``), and each indication of the family's beyond the manifest's, which it removes
    (``_indications_removed``). None is removed by a manifest that names none, or of a family that
    holds another analysis and a region (``_keeps_family_roi``): it keeps its indications, and each
    donor they state that the manifest does not is named (``_clear_donors_kept``)."""
    named = len(bundle.manifest.indications)
    keeps = not named or bool(family_id and await _keeps_family_roi(session, family_id=family_id, bundle=bundle))
    issues = await _roi_issues(session, bundle=bundle, project_id=project_id, family_id=family_id, keeps=keeps)
    if not family_id:
        return issues
    if keeps:
        return [*issues, *await _clear_donors_kept(session, family_id=family_id, bundle=bundle)]
    return [*issues, *_indications_removed(await _held_indications(session, family_id), kept=named)]


async def _roi_issues(
    session: AsyncSession, *, bundle: FamilyPackageBundle, project_id: str | None, family_id: str | None, keeps: bool
) -> list[FamilyImportValidationIssue]:
    """One warning per region of interest the manifest names that the import will not resolve,
    looked up as the import looks it up (``package_assembly``): the import gives that
    indication no region, or, of a family that ``keeps`` its indications, keeps them."""
    queries = _roi_queries(bundle)
    if not queries:
        return []
    assembly_id, _assembly_name = await package_assembly(session, project_id=project_id, family_id=family_id)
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
    if keeps:
        outcome = (
            "The family holds another analysis and keeps its indications and their regions of "
            "interest: correct the package's indication."
        )
    else:
        outcome = (
            f"The import gives the indication no region of interest, {_ROI_UNREAD}: correct the "
            "package's indication, or set the region on the family page after the import."
        )
    return [
        _issue(MANIFEST_ROI_UNRESOLVED, f"{await _roi_not_found(session, query, number)} {outcome}")
        for number, query in unresolved
    ]


# The issue of a package whose indication states what the indication of that number of a family
# holding another analysis does not hold (``indication_conflict_message``).
INDICATION_CONFLICT = "package_indication_conflict"


async def _held_indications(session: AsyncSession, family_id: str) -> list[FamilyIndicationOut]:
    """The indications of the family ``family_id`` names, as the family page reads them: none when
    CoGA holds no such family."""
    existing = await _fetch_existing_family(session, family_id=family_id)
    return [] if existing is None else await read_family_indications(session, str(existing["family_uuid"]))


async def _keeps_family_roi(session: AsyncSession, *, family_id: str, bundle: FamilyPackageBundle) -> bool:
    """Whether an import of ``bundle`` leaves the family's indications as they are: the family
    holds another analysis and an indication with a region (``indication_conflict_message``)."""
    if not bundle.manifest.indications:
        return False
    if not await other_analyses_of(session, family_id=family_id, analysis=bundle.manifest.analysis_key):
        return False
    return any(item.roi is not None for item in await _held_indications(session, family_id))


def _member_differences(
    indication: ManifestIndication, derived: Mapping[str, Mapping[str, Any]], held: FamilyIndicationOut
) -> list[str]:
    """What the package's ``indication`` states or derives (``derived``) for a member that the
    family's indication ``held`` does not hold: its status, its carrier status and test, its role (the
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
        if stated.carrier_test is not None and stated.carrier_test != own.carrier_test:
            differences.append(f"{name} another carrier test than the family's")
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
    if held is not None and same_region(roi, held):
        return []
    family = "none" if held is None else _region_text(held)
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
    hold: its region of interest (``_region_differences``), its inheritance model, the donor stated
    to be without its disorder, its causal variants, and its members' statuses and roles (``_member_differences``)."""
    model = (
        [f"the inheritance model {indication.inheritance_model}, the family's {held.inheritance_model or 'none'}"]
        if indication.inheritance_model is not None and indication.inheritance_model != held.inheritance_model
        else []
    )
    donor = (
        [f"the {indication.clear_donor} donor without the disorder, the family's {held.clear_donor or 'none'}"]
        if indication.clear_donor is not None and indication.clear_donor != held.clear_donor
        else []
    )
    variants = (
        ["other causal variants than the family's"]
        if indication.causal_variants and indication.causal_variants != held.causal_variants
        else []
    )
    return [*_region_differences(roi, held.roi), *model, *donor, *variants, *_member_differences(indication, derived, held)]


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
    inheritance model, a donor without the disorder, causal variants, and each member's status, carrier
    status, carrier test and role (``_member_differences``); a region that does not resolve is left to the delivery's check and
    a dry run (``manifest_indication_issues``), and a member the package names no status for is not
    compared. What a model derives is derived over what the family knows of its members, as the import
    that gave the family its indications derived it. None when there is no such difference."""
    if not family_id or identifier_problem(family_id) is not None:
        return None
    if not await _keeps_family_roi(session, family_id=family_id, bundle=bundle):
        return None
    held = {item.position: item for item in await _held_indications(session, family_id)}
    assembly_id, _assembly_name = await package_assembly(session, project_id=project_id, family_id=family_id)
    own = await _member_statuses(session, family_id=family_id, bundle=bundle)
    derived, _errors, _warnings = _manifest_indication_statuses(bundle.manifest, bundle.ped, own=own)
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
    session: AsyncSession, *, family_id: str, bundle: FamilyPackageBundle
) -> dict[str, dict[str, Any]]:
    """The own statuses the family holds of the package's members (``family_members``): in an import,
    which writes them first, every member an indication lists, and the statuses the manifest's only
    indication takes (``takes_members_own_statuses``)."""
    rows = (
        await session.execute(
            text(
                """
                SELECT s.sample_id, fm.clinical_status, fm.carrier_status, fm.carrier_type, fm.carrier_evidence
                FROM family_members fm
                JOIN samples s ON s.id = fm.sample_id
                JOIN families f ON f.id = fm.family_id
                WHERE f.family_id = :family_id AND s.sample_id IN :sample_ids
                ORDER BY s.sample_id
                """
            ).bindparams(bindparam("sample_ids", expanding=True)),
            {"family_id": family_id, "sample_ids": sorted({member.iid for member in bundle.ped.members})},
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


async def warnings_as_imported(
    session: AsyncSession, *, family_id: str, bundle: FamilyPackageBundle, warnings: list[FamilyImportValidationIssue]
) -> list[FamilyImportValidationIssue]:
    """The validation's ``warnings`` with what the import derived of the members' statuses in place of what
    the validation announced: it read the package alone, and the family may know more of a member
    (``merge_member_values``)."""
    if not bundle.manifest.indications:
        return warnings
    own = await _member_statuses(session, family_id=family_id, bundle=bundle)
    _derived, _errors, announced = _manifest_indication_statuses(bundle.manifest, bundle.ped)
    _derived, _errors, given = _manifest_indication_statuses(bundle.manifest, bundle.ped, own=own)
    return [
        *(warning for warning in warnings if warning not in announced or warning in given),
        *(warning for warning in given if warning not in announced),
    ]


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
                carrier_test=stated.carrier_test if stated is not None else None,
                pgt_role=roles.get(sample_id),
            )
        )
    return tuple(members)


async def _region_left_out(
    session: AsyncSession,
    context: FamilyMetadataContext,
    *,
    number: int,
    roi_query: str | None,
    earlier: FamilyRegionOfInterestOut | None,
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
        reason = await _roi_not_found(session, roi_query, number)
    else:
        reason = (
            f"The region of interest of indication {number} ({visible(roi_query)}) was not looked up: "
            "the family is in no project with an assembly."
        )
    outcome = (
        f"The region of interest of the family's indication {number} ({_region_text(earlier)}) was cleared"
        if earlier is not None
        else f"The family's indication {number} has no region of interest"
    )
    return _issue(MANIFEST_ROI_UNRESOLVED, f"{reason} {outcome}, {_ROI_UNREAD}: set it on the family page.")


async def _apply_manifest_indications(
    session: AsyncSession,
    *,
    bundle: FamilyPackageBundle,
    context: FamilyMetadataContext,
    actor: str,
    actor_id: str | None,
    keep_family_roi: bool = False,
) -> list[FamilyImportValidationIssue]:
    """Make the indications the manifest names the family's: each with its region of interest,
    its inheritance model, the donor it states to be without its disorder, and each of the package's
    members with its statuses for it and its role (``_indication_members``). The manifest's only
    indication takes the members' own statuses, and none does beside another
    (``takes_members_own_statuses``); the statuses an indication's model derives
    (``_manifest_indication_statuses``, over the members' own as the import left them) go into the
    indication only, never into the members' own. The
    causal variants and carrier tests the family's indication of that number holds stay in place of the
    manifest's (``with_the_familys``).
    The indications are the manifest's whole: one whose region does not resolve, or that names
    none, has none, since the PGT calls and the NIPT coverage check read an indication's region
    and the one the family had need not be the one this package is for. The warnings returned
    then say so and name each region cleared (``_region_left_out``), as they name each indication of
    the family's the manifest's do not include, which the import removes (``_indications_removed``);
    the import puts them in its result. The family's clinical audit trail records the indications
    before and after (``set_family_indications``). A manifest that names no indication leaves the
    family's indications as they are, as does ``keep_family_roi``: the family holds another analysis
    and a region (``_keeps_family_roi``), which it keeps whatever the manifest names
    (``indication_conflict_message`` refused one that states otherwise before the import began). A
    donor they state and the manifest does not is then named (``_clear_donors_kept``)."""
    if keep_family_roi or not bundle.manifest.indications:
        return await _clear_donors_kept(session, family_id=context.family_id, bundle=bundle)
    # Under the family's pedigree lock, as the indication editor saves (``save_family_indications``):
    # a save that read the indications before this changes them is refused, never applied over it.
    await lock_family_pedigree(session, context.family_id)
    before = await read_family_indications(session, context.family_uuid)
    earlier = {item.position: item for item in before}
    own = await _member_statuses(session, family_id=context.family_id, bundle=bundle)
    derived, _errors, _warnings = _manifest_indication_statuses(bundle.manifest, bundle.ped, own=own)
    base = own if takes_members_own_statuses(len(bundle.manifest.indications)) else {sample_id: {} for sample_id in own}
    indications: list[Indication] = []
    issues: list[FamilyImportValidationIssue] = []
    for number, (indication, statuses) in enumerate(zip(bundle.manifest.indications, derived, strict=True), start=1):
        roi_query = (indication.roi or "").strip() or None
        roi = await resolve_roi(session, assembly_id=context.assembly_id, query=roi_query) if roi_query else None
        held = earlier.get(number)
        if roi is None and (
            left_out := await _region_left_out(
                session, context, number=number, roi_query=roi_query, earlier=held.roi if held is not None else None
            )
        ):
            issues.append(left_out)
        kept, not_the_packages = with_the_familys(
            Indication(
                label=indication.label or indication_label(roi_query, roi),
                roi_query=roi_query,
                roi=roi,
                inheritance_model=indication.inheritance_model,
                clear_donor=indication.clear_donor,
                causal_variants=tuple(indication.causal_variants),
                members=_indication_members(indication, base=base, derived=statuses),
            ),
            held,
            number=number,
            assembly_name=context.assembly_name,
        )
        indications.append(kept)
        issues.extend(not_the_packages)
    await set_family_indications(
        session,
        family_uuid=context.family_uuid,
        family_identifier=context.family_id,
        before=before,
        indications=indications,
        source="import",
        actor=actor,
        actor_id=actor_id,
    )
    await session.commit()
    return [*issues, *_indications_removed(before, kept=len(indications))]


_DONOR_TEXT: Mapping[ClearDonor, str] = {"egg": "egg donor is not a carrier", "sperm": "sperm donor is unaffected"}


async def _clear_donors_kept(
    session: AsyncSession, *, family_id: str, bundle: FamilyPackageBundle
) -> list[FamilyImportValidationIssue]:
    """The warnings of an import into a family that keeps its indications, one for each that states a
    donor to be without its disorder and whose number the manifest states none for. None for a package
    without an embryo: the statement is read for embryos only."""
    if not any(is_embryo(member) for member in _package_members(bundle)):
        return []
    stating = {
        number for number, indication in enumerate(bundle.manifest.indications, start=1) if indication.clear_donor
    }
    return [
        _issue(
            MANIFEST_CLEAR_DONOR_KEPT,
            f"The family's indication {item.position} ({visible(item.label)}) states that the "
            f"{_DONOR_TEXT[item.clear_donor]}, which the package does not state. The family keeps its "
            "indications, so the calls read it for this package's embryos too: change the indication on the "
            "family page if they have another donor.",
        )
        for item in await _held_indications(session, family_id)
        if item.clear_donor is not None and item.position not in stating
    ]


def _indications_removed(held: Sequence[FamilyIndicationOut], *, kept: int) -> list[FamilyImportValidationIssue]:
    """The warnings of an import whose manifest names ``kept`` indications, one for each of the
    family's (``held``) beyond them, which the import removes."""
    return [
        _issue(
            MANIFEST_INDICATION_REMOVED,
            f"The family's indication {item.position} ({visible(item.label)}) is not among the package's "
            "indications: the import removes it. Set it again on the family page if the family is still "
            "analysed for it.",
        )
        for item in held
        if item.position > kept
    ]
