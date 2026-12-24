"""Every change of a family's indications, written and recorded (``set_family_indications``).

The one writer of ``family_indications`` and ``family_indication_members``: the indication editor,
an import and a PED upload set a family's indications through it, so that each change is on the
family's clinical audit trail with the list before and after and what made it
(``family_indications_set``). The embryo calls and the NIPT coverage check read them.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import FamilyIndicationOut
from .clinical_audit_service import record_clinical_event
from .family_indications import (
    CARRIER_TEST_KEY,
    MAX_INDICATIONS,
    Indication,
    IndicationMember,
    read_family_indications,
)
from .hash_chain import canonical_json

# The clinical audit event of a change of a family's indications.
INDICATIONS_ACTION = "family_indications_set"

# What set a family's indications: the indication editor, an import of a package, a PED upload.
IndicationSource = Literal["editor", "import", "ped_upload"]

_SOURCE_NAMES: dict[IndicationSource, str] = {
    "editor": "the indication editor",
    "import": "an import",
    "ped_upload": "a PED upload",
}


async def set_family_indications(
    session: AsyncSession,
    *,
    family_uuid: str,
    family_identifier: str,
    before: Sequence[FamilyIndicationOut],
    indications: Sequence[Indication],
    source: IndicationSource,
    actor: str,
    actor_id: str | None,
) -> None:
    """Make ``indications`` the family's, in that order, in the caller's transaction, and record
    on its clinical audit trail the list it held (``before``, as the caller read it) and the one it
    holds now (each as ``{"indications": [...]}``), with ``source``. A change that leaves the list
    as it was records nothing, as an unchanged re-save of a review does not: an update import that
    names the same indications writes no event."""
    await _write_indications(session, family_uuid, indications)
    held = [indication.model_dump(mode="json") for indication in before]
    after = await read_family_indications(session, family_uuid)
    holds = [indication.model_dump(mode="json") for indication in after]
    if holds == held:
        return
    labels = ", ".join(indication.label for indication in after)
    await record_clinical_event(
        session,
        family_uuid=family_uuid,
        family_identifier=family_identifier,
        variant_id=None,
        actor=actor,
        actor_id=actor_id,
        action=INDICATIONS_ACTION,
        summary=(
            f"Indications set by {_SOURCE_NAMES[source]}: {labels}"
            if after
            else f"Indications cleared by {_SOURCE_NAMES[source]}"
        ),
        before={"indications": held},
        after={"indications": holds},
        metadata={"source": source},
    )


_DELETE_INDICATIONS = text("DELETE FROM family_indications WHERE family_id = CAST(:family_uuid AS uuid)")

_INSERT_INDICATION = text(
    """
    INSERT INTO family_indications (
        family_id, position, label, roi_query, roi_label, roi_source, roi_assembly_id,
        roi_chr, roi_start, roi_end, inheritance_model, clear_donor, causal_variants
    )
    VALUES (
        CAST(:family_uuid AS uuid), :position, :label, :roi_query, :roi_label, :roi_source,
        CAST(:roi_assembly_id AS uuid), :roi_chr, :roi_start, :roi_end, :inheritance_model, :clear_donor,
        CAST(:causal_variants AS jsonb)
    )
    RETURNING id::text
    """
)

# A member the family does not hold inserts nothing: a writer gives the family's own members.
_INSERT_MEMBER = text(
    """
    INSERT INTO family_indication_members (
        indication_id, family_id, sample_id, clinical_status, carrier_status, carrier_type,
        carrier_evidence, pgt_role
    )
    SELECT CAST(:indication_id AS uuid), fm.family_id, fm.sample_id, :clinical_status, :carrier_status,
           :carrier_type, CAST(:carrier_evidence AS jsonb), :pgt_role
    FROM family_members fm
    JOIN samples s ON s.id = fm.sample_id
    WHERE fm.family_id = CAST(:family_uuid AS uuid) AND s.sample_id = :sample_id
    """
)


def _carrier_evidence(member: IndicationMember) -> str:
    """What the member's carrier status rests on, as it is stored: what the status was derived from, and
    the test as a key of its own."""
    evidence = {key: value for key, value in member.carrier_evidence.items() if key != CARRIER_TEST_KEY}
    if member.carrier_test is not None:
        evidence[CARRIER_TEST_KEY] = member.carrier_test.model_dump(mode="json")
    return canonical_json(evidence)


async def _write_indications(session: AsyncSession, family_uuid: str, indications: Sequence[Indication]) -> None:
    """Replace the family's indications with ``indications``, in that order (positions 1, 2, …),
    in the caller's transaction."""
    if len(indications) > MAX_INDICATIONS:
        raise ValueError(f"a family has at most {MAX_INDICATIONS} indication(s)")
    await session.execute(_DELETE_INDICATIONS, {"family_uuid": family_uuid})
    for position, indication in enumerate(indications, start=1):
        roi = indication.roi or {}
        indication_id = (
            await session.execute(
                _INSERT_INDICATION,
                {
                    "family_uuid": family_uuid,
                    "position": position,
                    "label": indication.label,
                    "roi_query": indication.roi_query,
                    "roi_label": roi.get("label"),
                    "roi_source": roi.get("source"),
                    "roi_assembly_id": roi.get("assembly_id"),
                    "roi_chr": roi.get("chr"),
                    "roi_start": roi.get("start"),
                    "roi_end": roi.get("end"),
                    "inheritance_model": indication.inheritance_model,
                    "clear_donor": indication.clear_donor,
                    "causal_variants": canonical_json(
                        [variant.model_dump(mode="json") for variant in indication.causal_variants]
                    ),
                },
            )
        ).scalar_one()
        if indication.members:
            await session.execute(
                _INSERT_MEMBER,
                [
                    {
                        "indication_id": indication_id,
                        "family_uuid": family_uuid,
                        "sample_id": member.sample_id,
                        "clinical_status": member.clinical_status,
                        "carrier_status": member.carrier_status,
                        "carrier_type": member.carrier_type,
                        "carrier_evidence": _carrier_evidence(member),
                        "pgt_role": member.pgt_role,
                    }
                    for member in indication.members
                ],
            )
