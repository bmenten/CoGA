"""The indication editor: an administrator saves the family's whole list of indications in one
transaction (``PUT /families/{family_id}/indications``), each indication named by the position it
had (none for a new one), each changed region looked up on the family's assembly, and the
family's clinical audit trail records the list before and after (``set_family_indications``)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas.families import indications_version
from ..schemas import (
    FamilyIndicationMemberOut,
    FamilyIndicationMemberUpdate,
    FamilyIndicationOut,
    FamilyIndicationsUpdate,
)
from .causal_variants import carrier_test_refusal, misplaced_variant
from .family_identifiers import visible
from .family_indication_writer import set_family_indications
from .family_indications import (
    MAX_INDICATIONS,
    Indication,
    IndicationMember,
    indication_label,
    read_family_indications,
    takes_clear_donor,
)
from .roi_gene_lookup import resolve_roi, why_no_region
from .stored_values import text_or_none

FIRST_INDICATION_UNCONFIRMED = (
    "A second indication keeps indication 1's statuses, which may be the members' own: "
    "confirm that they are those of its disorder."
)


async def resolve_indication_roi(session: AsyncSession, *, assembly_id: str, query: str) -> dict[str, Any]:
    """The region of interest ``query`` names on ``assembly_id`` (``roi_gene_lookup.resolve_roi``),
    as the indication editor and the PED upload set it: one that does not resolve is refused, with
    why (``why_no_region``)."""
    roi = await resolve_roi(session, assembly_id=assembly_id, query=query)
    if roi is None:
        raise HTTPException(
            status_code=404,
            detail=f"The region of interest {visible(query)} was not found: {await why_no_region(session, query)}",
        )
    return roi


def _held_indications(
    before: Sequence[FamilyIndicationOut], update: FamilyIndicationsUpdate
) -> list[FamilyIndicationOut | None]:
    """For each indication the save lists, the family's indication it names by the position it
    had, None for a new one: a position the family has, named at most once. Refused (400)
    otherwise."""
    held = {indication.position: indication for indication in before}
    positions = [entry.position for entry in update.indications if entry.position is not None]
    for position in positions:
        if position not in held:
            raise HTTPException(status_code=400, detail=f"The family has no indication {position}")
        if positions.count(position) > 1:
            raise HTTPException(status_code=400, detail=f"Indication {position} is listed twice")
    return [held[entry.position] if entry.position is not None else None for entry in update.indications]


def _require_first_indication_confirmed(
    before: Sequence[FamilyIndicationOut],
    held: Sequence[FamilyIndicationOut | None],
    update: FamilyIndicationsUpdate,
) -> None:
    """A save that adds an indication to a family with one, keeping that one, keeps its members'
    statuses. An import or a PED upload that names one indication gives it the members' own
    statuses, which need not be those of its disorder once there is another: the save is refused
    (400) unless the administrator confirms they are (``first_indication_confirmed``, the owner's
    decision of 2026-12-21). An import that names several starts each unknown."""
    keeps_first = any(indication is not None for indication in held)
    if len(before) == 1 and len(held) > 1 and keeps_first and not update.first_indication_confirmed:
        raise HTTPException(status_code=400, detail=FIRST_INDICATION_UNCONFIRMED)


def _edited_member(member: FamilyIndicationMemberUpdate, held: FamilyIndicationMemberOut | None) -> IndicationMember:
    carrier_type = member.carrier_type if member.carrier_status == "carrier" else None
    unchanged = held is not None and (
        held.clinical_status, held.carrier_status, held.carrier_type, held.pgt_role
    ) == (member.clinical_status, member.carrier_status, carrier_type, member.pgt_role)
    return IndicationMember(
        sample_id=member.sample_id,
        clinical_status=member.clinical_status,
        carrier_status=member.carrier_status,
        carrier_type=carrier_type,
        carrier_evidence=held.carrier_evidence if unchanged and held is not None else {},
        carrier_test=member.carrier_test,
        pgt_role=member.pgt_role,
    )


async def save_family_indications(
    session: AsyncSession,
    *,
    family_uuid: str,
    family_identifier: str,
    member_ids: Sequence[str],
    assembly_id: str | None,
    assembly_name: str | None,
    update: FamilyIndicationsUpdate,
    actor: str,
    actor_id: str | None,
) -> None:
    """Save the indication editor's list, each indication named by the position it had
    (``FamilyIndicationUpdate.position``). An indication whose query the save leaves as it was
    keeps its region as it was looked up, found or not; any other region is looked up on
    ``assembly_id``, and one that does not resolve is refused, so the editor never saves a region
    it cannot show. A save that adds an indication to a family with one needs the confirmation
    that indication 1's statuses are those of its disorder
    (``_require_first_indication_confirmed``). An indication saved without a label is named by its region
    (``indication_label``). Only an X-linked recessive one states a donor to be without the disease
    (``takes_clear_donor``). Its causal variants, and each member's test for them, are those the save
    gives, refused where they do not agree with it (``causal_variants``). Each member is one of ``member_ids``, the family's members; one whose statuses
    and role the save leaves as they were in that indication keeps the evidence recorded for them
    (what the import derived them from). A save made from another version of the family's
    indications than it holds (``indications_version``: another save or an import changed them
    since the list was read) is refused (409), so that it never puts back what they changed. The
    family's clinical audit trail records the indications before and after. Commits."""
    if len(update.indications) > MAX_INDICATIONS:
        raise HTTPException(status_code=400, detail=f"A family has at most {MAX_INDICATIONS} indications.")
    known = set(member_ids)
    before = await read_family_indications(session, family_uuid)
    if indications_version(before) != update.indications_version:
        raise HTTPException(
            status_code=409,
            detail="The family's indications changed since they were read: reload the family page and make the change again.",
        )
    held_indications = _held_indications(before, update)
    _require_first_indication_confirmed(before, held_indications, update)
    indications: list[Indication] = []
    for entry, held_indication in zip(update.indications, held_indications, strict=True):
        held = {member.sample_id: member for member in held_indication.members} if held_indication else {}
        query = text_or_none(entry.roi_query)
        roi: dict[str, Any] | None = None
        if held_indication is not None and query == held_indication.roi_query:
            roi = held_indication.roi.model_dump() if held_indication.roi else None
        elif query is not None:
            if assembly_id is None:
                raise HTTPException(status_code=400, detail="Family does not define an assembly")
            roi = await resolve_indication_roi(session, assembly_id=assembly_id, query=query)
        if entry.clear_donor is not None and not takes_clear_donor(entry.inheritance_model):
            raise HTTPException(status_code=400, detail="Only an XLR indication states a donor's status")
        misplaced = misplaced_variant(entry.causal_variants, roi, assembly_name)
        if misplaced is not None:
            raise HTTPException(status_code=400, detail=f"{misplaced[0].upper()}{misplaced[1:]}.")
        seen: set[str] = set()
        for member in entry.members:
            if member.sample_id not in known:
                raise HTTPException(status_code=400, detail=f"{visible(member.sample_id)} is not a member of the family")
            if member.sample_id in seen:
                raise HTTPException(status_code=400, detail=f"{visible(member.sample_id)} is listed twice")
            seen.add(member.sample_id)
            if member.carrier_test is not None and (
                refused := carrier_test_refusal(member.carrier_test, member.carrier_status, len(entry.causal_variants))
            ):
                raise HTTPException(status_code=400, detail=f"{visible(member.sample_id)} has {refused}")
        indications.append(
            Indication(
                label=entry.label.strip() or indication_label(query, roi),
                roi_query=query,
                roi=roi,
                inheritance_model=entry.inheritance_model,
                clear_donor=entry.clear_donor,
                causal_variants=tuple(entry.causal_variants),
                members=tuple(_edited_member(member, held.get(member.sample_id)) for member in entry.members),
            )
        )
    await set_family_indications(
        session,
        family_uuid=family_uuid,
        family_identifier=family_identifier,
        before=before,
        indications=indications,
        source="editor",
        actor=actor,
        actor_id=actor_id,
    )
    await session.commit()
