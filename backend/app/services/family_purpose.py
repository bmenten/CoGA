"""What a family is in CoGA for (``families.purpose``): a patient, a control, an external quality
assessment (EQA) or training.

Every family is analysed and signed alike; only a patient family counts. A count over CoGA's
families, or a list of what its other families hold, says how often a variant occurs among the
lab's patients and what the lab made of it there: a reference sample, an EQA case or a training
copy of a family counted among them would hide a patient's variant as recurrent. So each of them
reads one rule, ``COUNTED_FAMILY`` in SQL and ``uncounted_families`` in ClickHouse (the owner's
decision of 2026-12-22).
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas.families import FamilyPurpose

# The purpose a family has until another is recorded: the column's default.
PATIENT: FamilyPurpose = "patient"
PURPOSE_LABELS: dict[FamilyPurpose, str] = {
    "patient": "Patient",
    "control": "Control",
    "eqa": "EQA",
    "training": "Training",
}

# The family ``f`` of a query counts among CoGA's families.
COUNTED_FAMILY = f"f.purpose = '{PATIENT}'"

# The issue of a delivery whose package gives its family another purpose than CoGA holds.
PURPOSE_CONFLICT = "package_purpose_conflict"

_PURPOSE = text("SELECT purpose FROM families WHERE id = CAST(:family_uuid AS uuid)")
_UNCOUNTED_FAMILIES = text(f"SELECT f.id::text FROM families f WHERE NOT ({COUNTED_FAMILY}) ORDER BY 1")


async def uncounted_families(session: AsyncSession) -> list[str]:
    """The UUIDs of the families that count in no recurrence, sorted."""
    return list((await session.execute(_UNCOUNTED_FAMILIES)).scalars().all())


async def family_purpose(session: AsyncSession, family_uuid: str) -> FamilyPurpose:
    """What the family is in CoGA for."""
    purpose: FamilyPurpose = (await session.execute(_PURPOSE, {"family_uuid": family_uuid})).scalar_one()
    return purpose


def purpose_conflict_message(family_id: str, *, held: FamilyPurpose, stated: FamilyPurpose | None) -> str | None:
    """Why a package that states the purpose ``stated`` is not imported into the family, which
    CoGA holds as ``held``: an import never changes whether a family counts. None when the
    package states none, or the same."""
    if stated is None or stated == held:
        return None
    return (
        f"The package gives family '{family_id}' the purpose {PURPOSE_LABELS[stated]}; CoGA holds it as "
        f"{PURPOSE_LABELS[held]}. Change the purpose on the family page, or correct the package."
    )
