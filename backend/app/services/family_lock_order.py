"""The one order in which a transaction takes a family's Postgres locks.

Two transactions that need the same two locks wait for each other when each takes first the one
the other takes second, and Postgres then ends one of them as a deadlock's victim. So every writer
of a family takes the locks it needs in this order, each held until its transaction ends:

1. the family's import lock, an import only, then its variant-write locks, small variants before
   SVs (``family_variant_write_lock``);
2. its sign-out chain (``report_signout_service``);
3. its phenotype lock (``hpo_phenotype_audit``);
4. its pedigree lock (``family_structure_audit``);
5. its ``families`` row: :func:`lock_family_row` before a write of that row or of more than one of
   its ``samples`` rows, :func:`share_family_row` before a write of any other row of the family's
   that the transaction then records on the audit chain;
6. its ``samples`` rows, its annotation manifest lock (``annotation_manifest_service``) or the
   locks of the reviews it saves (``review_pg_utils``);
7. its clinical audit chain (``clinical_audit_service.lock_clinical_audit_chain``, which shares the
   family's row itself, as the event's foreign key does).

A write's mark (``family_package_marks``) updates the family's row on a connection of its own. A
transaction that writes one takes the row (5) only after it: Postgres sees no deadlock between two
connections of one writer.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .family_structure_audit import lock_family_pedigree
from .hpo_phenotype_audit import _lock_family_phenotypes


async def share_family_row(session: AsyncSession, family_uuid: str) -> None:
    """Keep the family from being deleted until the transaction ends, as the insert of a row that
    references it does. It keeps no other writer of the family waiting."""
    await session.execute(
        text("SELECT 1 FROM families WHERE id = CAST(:family_uuid AS uuid) FOR KEY SHARE"),
        {"family_uuid": family_uuid},
    )


async def lock_family_row(session: AsyncSession, family_uuid: str) -> None:
    """Hold the family's row until the transaction ends, as an UPDATE of it holds it: one writer of
    the row, and of several of the family's samples, at a time. A transaction that only records an
    event, or writes a row that references the family, does not wait for it."""
    await session.execute(
        text("SELECT 1 FROM families WHERE id = CAST(:family_uuid AS uuid) FOR NO KEY UPDATE"),
        {"family_uuid": family_uuid},
    )


async def lock_family_for_deletion(session: AsyncSession, *, family_uuid: str, family_identifier: str) -> None:
    """Hold what the deletion of the family, or of one of its samples, takes until it commits: the
    phenotype and pedigree locks its events are recorded under, then the family's row against every
    writer of a row that references it. The deletion's cascade reaches those rows after its events
    took the audit chain, so a writer that holds one and still records its event has to end first.

    Called under the family's variant-write locks, once the deletion is marked
    (``FamilyDeletion.begin``) and before its first event."""
    await _lock_family_phenotypes(session, family_uuid)
    await lock_family_pedigree(session, family_identifier)
    await session.execute(
        text("SELECT 1 FROM families WHERE id = CAST(:family_uuid AS uuid) FOR UPDATE"),
        {"family_uuid": family_uuid},
    )
