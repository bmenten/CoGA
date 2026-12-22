"""The revision of a family's record (the family's Postgres rows the signed record reads), the
revision of every family's samples, members and purpose (what a monogenic NIPT record's recurrence
counts read of the other families), and the revision of the reference data the record reads.

Every insert, update and delete of those rows adds, by trigger, one row per family and
transaction to ``family_record_changes`` (``04_traceability.sql``), so no writer can leave it
out and a deleted review moves it as an edited one does. The revision is the count of those
rows: a row is added by every transaction that changes the family's record and removed only
with the family, so the count moves when such a transaction commits, whichever commits first.
A result kept under it reads the revision before the rows it versions.

``cohort_membership_changes`` works alike for ``samples``, ``family_members`` and
``families.purpose`` in every family: one row per transaction that changed one of them, never
removed; ``reference_changes`` for the reference tables the record reads: one row per transaction
that wrote one of them, never removed.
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


async def cohort_membership_revision(session: AsyncSession) -> int:
    """The revision of every family's samples, members and purpose: the count of the transactions that
    changed one (``cohort_membership_changes``), which a monogenic NIPT record's recurrence counts
    over the other families' cfDNA samples and fathers read (``nipt_artifact_pg``)."""
    return int((await session.execute(text("SELECT count(*) FROM cohort_membership_changes"))).scalar_one())


async def reference_revision(session: AsyncSession) -> int:
    """The revision of the reference data a signed record reads: the count of the transactions
    that wrote one of its tables (``reference_changes``: the assembly and its chromosomes, the gene
    reference, the reference datasets' releases, ClinVar's included, the gene panels, the HPO
    release, Monarch's gene-disease links, the incomplete-penetrance lists, the repeat catalogue
    and the QC thresholds)."""
    return int((await session.execute(text("SELECT count(*) FROM reference_changes"))).scalar_one())
