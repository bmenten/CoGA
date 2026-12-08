"""The revision of a family's record: the family's Postgres rows the signed record reads.

Every insert, update and delete of those rows adds, by trigger, one row per family and
transaction to ``family_record_changes`` (``04_traceability.sql``), so no writer can leave it
out and a deleted review moves it as an edited one does. The revision is the count of those
rows: a row is added by every transaction that changes the family's record and removed only
with the family, so the count moves when such a transaction commits, whichever commits first.
A result kept under it reads the revision before the rows it versions.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def family_record_revision(session: AsyncSession, family_uuid: str) -> int:
    """The family's record revision: 0 for a family whose record rows were never written."""
    return int(
        (
            await session.execute(
                text("SELECT count(*) FROM family_record_changes WHERE family_id = CAST(:family_uuid AS uuid)"),
                {"family_uuid": family_uuid},
            )
        ).scalar_one()
    )
