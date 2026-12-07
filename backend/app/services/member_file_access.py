"""The one read a request for a family member's recorded file starts with.

The aligned reads (``routers/cram.py``), the signal tracks (``routers/signal_tracks.py``) and
the sequencing-QC report link (``routers/family_qc_reports.py``) serve a file an import recorded
on a sample. IGV sends many range requests per view, so each request asks Postgres once: one
statement gives the family's projects, its package records and, for each active member asked
for, what the import recorded under one key of ``samples.metadata``. The decision is the
family checkpoint's (``metadata_service.get_accessible_family_mapping``), made on the same
projects with the same predicates: an unknown family answers 404 "Family not found", one
outside the caller's projects the same 404 as ``RecordNotVisible`` (its audit row names the
hidden family), and a reader's change is refused (``require_change_access``). A member taken
out of the family is no member here, as it is in the family record.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .access_control import (
    CurrentUser,
    RecordNotVisible,
    require_change_access,
    user_can_access_metadata_projects,
)

# The ``samples.metadata`` key an import records a kind of file under.
RecordedKey = Literal["alignments", "signal_tracks", "sequencing_qc"]

NOT_A_MEMBER = "Sample not found in family"


@dataclass(frozen=True, slots=True)
class MemberFiles:
    """What the import recorded on each active member asked for, under one key, and the
    family's package records (``families.metadata.package_imports``), in whose folders the
    recorded paths are looked up. Both are data from the database, checked before use."""

    package_records: Any
    recorded: dict[str, Any]

    def require_member(self, sample_id: str) -> Any:
        """What the import recorded on ``sample_id``; 404 when it is no active member."""
        if sample_id not in self.recorded:
            raise HTTPException(status_code=404, detail=NOT_A_MEMBER)
        return self.recorded[sample_id]


_MEMBER_FILES_SQL = text(
    """
    SELECT ARRAY(
               SELECT fp.project_id::text FROM family_projects fp WHERE fp.family_id = f.id
           ) AS project_ids,
           f.metadata -> 'package_imports' AS package_records,
           m.sample_id,
           m.recorded
    FROM families f
    LEFT JOIN LATERAL (
        SELECT s.sample_id, s.metadata -> CAST(:key AS text) AS recorded
        FROM family_members fm
        JOIN samples s ON s.id = fm.sample_id
        WHERE fm.family_id = f.id
          AND fm.active
          AND (CAST(:sample_ids AS text[]) IS NULL OR s.sample_id = ANY(CAST(:sample_ids AS text[])))
    ) m ON TRUE
    WHERE f.family_id = :family_id
    ORDER BY lower(m.sample_id)
    """
)


async def accessible_member_files(
    session: AsyncSession,
    family_id: str,
    user: CurrentUser,
    key: RecordedKey,
    sample_ids: Sequence[str] | None = None,
) -> MemberFiles:
    """The family ``family_id`` as ``user`` may read it, with what the import recorded under
    ``key`` on each of its active members in ``sample_ids`` (every one without), in the family
    record's member order. One statement; the rows of a family the user may not see are
    dropped unread."""
    result = await session.execute(
        _MEMBER_FILES_SQL,
        {
            "family_id": family_id,
            "key": key,
            "sample_ids": None if sample_ids is None else list(sample_ids),
        },
    )
    rows = result.all()
    if not rows:
        raise HTTPException(status_code=404, detail="Family not found")
    project_ids = rows[0].project_ids
    if not user_can_access_metadata_projects(project_ids, user):
        raise RecordNotVisible("family", "Family not found")
    require_change_access(project_ids, user)
    return MemberFiles(
        package_records=rows[0].package_records,
        recorded={str(row.sample_id): row.recorded for row in rows if row.sample_id is not None},
    )
