"""The indication editor: an administrator saves the family's whole list of indications in one
transaction (``PUT /families/{family_id}/indications``), each region looked up on the family's
assembly, and the family's clinical audit trail records the list before and after
(``family_indications_set``)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import FamilyIndicationMemberOut, FamilyIndicationMemberUpdate, FamilyIndicationsUpdate
from .clinical_audit_service import record_clinical_event
from .family_identifiers import visible
from .family_indications import (
    MAX_INDICATIONS,
    Indication,
    IndicationMember,
    read_family_indications,
    write_family_indications,
)
from .roi_gene_lookup import resolve_roi
from .stored_values import text_or_none

# The clinical audit event of a save of the indication editor.
INDICATIONS_ACTION = "family_indications_set"


async def resolve_indication_roi(session: AsyncSession, *, assembly_id: str, query: str) -> dict[str, Any]:
    """The region of interest ``query`` names on ``assembly_id`` (``roi_gene_lookup.resolve_roi``),
    as the indication editor and the PED upload set it: one that does not resolve is refused."""
    roi = await resolve_roi(session, assembly_id=assembly_id, query=query)
    if roi is None:
        raise HTTPException(status_code=404, detail="ROI gene or genomic location could not be resolved")
    return roi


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
        pgt_role=member.pgt_role,
    )


async def save_family_indications(
    session: AsyncSession,
    *,
    family_uuid: str,
    family_identifier: str,
    member_ids: Sequence[str],
    assembly_id: str | None,
    update: FamilyIndicationsUpdate,
    actor: str,
    actor_id: str | None,
) -> None:
    """Save the indication editor's list: each region looked up on ``assembly_id`` (one that does
    not resolve is refused, so the editor never saves a region it cannot show), each member one
    of ``member_ids``, the family's members. A member whose statuses and role the save leaves as
    they were keeps the evidence recorded for them (what the import derived them from). The
    family's clinical audit trail records the indications before and after. Commits."""
    if len(update.indications) > MAX_INDICATIONS:
        raise HTTPException(status_code=400, detail=f"A family has at most {MAX_INDICATIONS} indication.")
    known = set(member_ids)
    before = await read_family_indications(session, family_uuid)
    held = {
        (indication.position, member.sample_id): member
        for indication in before
        for member in indication.members
    }
    indications: list[Indication] = []
    for position, entry in enumerate(update.indications, start=1):
        query = text_or_none(entry.roi_query)
        roi: dict[str, Any] | None = None
        if query is not None:
            if assembly_id is None:
                raise HTTPException(status_code=400, detail="Family does not define an assembly")
            roi = await resolve_indication_roi(session, assembly_id=assembly_id, query=query)
        seen: set[str] = set()
        for member in entry.members:
            if member.sample_id not in known:
                raise HTTPException(status_code=400, detail=f"{visible(member.sample_id)} is not a member of the family")
            if member.sample_id in seen:
                raise HTTPException(status_code=400, detail=f"{visible(member.sample_id)} is listed twice")
            seen.add(member.sample_id)
        indications.append(
            Indication(
                label=entry.label.strip(),
                roi_query=query,
                roi=roi,
                inheritance_model=entry.inheritance_model,
                members=tuple(_edited_member(member, held.get((position, member.sample_id))) for member in entry.members),
            )
        )
    await write_family_indications(session, family_uuid, indications)
    after = await read_family_indications(session, family_uuid)
    await record_clinical_event(
        session,
        family_uuid=family_uuid,
        family_identifier=family_identifier,
        variant_id=None,
        actor=actor,
        actor_id=actor_id,
        action=INDICATIONS_ACTION,
        summary=(
            f"Indications set: {', '.join(indication.label for indication in after)}"
            if after
            else "Indications cleared"
        ),
        before=[indication.model_dump(mode="json") for indication in before],
        after=[indication.model_dump(mode="json") for indication in after],
    )
    await session.commit()
