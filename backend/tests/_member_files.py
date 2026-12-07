"""A stand-in for the one access read of the routers that serve a member's recorded file.

``member_file_access.accessible_member_files`` reads, in one statement, whether the caller may
see the family, which samples are its active members and what the import recorded on each.
Tests of what those routers serve give the families, their members and the recorded values
themselves: any family they list is readable, any other answers "Family not found". The values
are read as each request asks, so a test may fill them after it signs the viewer in.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from types import ModuleType
from typing import Any

from fastapi import HTTPException
import pytest

from backend.app.services.member_file_access import MemberFiles


def fake_member_files(
    monkeypatch: pytest.MonkeyPatch,
    families: Mapping[str, Iterable[str]],
    *routers: ModuleType,
    recorded: Callable[[str, str], Mapping[str, Any]] | None = None,
    package_records: Callable[[str], Any] | None = None,
) -> None:
    """Answer the routers' access read from ``families`` (a family ID to its active members'
    sample IDs), ``recorded`` (a member's ``samples.metadata``; nothing without it) and
    ``package_records`` (a family's ``families.metadata.package_imports``; none without it)."""

    async def member_files(
        session: Any, family_id: str, user: Any, key: str, sample_ids: Sequence[str] | None = None
    ) -> MemberFiles:
        if family_id not in families:
            raise HTTPException(status_code=404, detail="Family not found")
        return MemberFiles(
            package_records=package_records(family_id) if package_records is not None else None,
            recorded={
                sample_id: recorded(family_id, sample_id).get(key) if recorded is not None else None
                for sample_id in families[family_id]
                if sample_ids is None or sample_id in sample_ids
            },
        )

    for router in routers:
        monkeypatch.setattr(router, "accessible_member_files", member_files)
