"""The sign-out check (``signout_check.compare_report_with_latest_signout``) of a signed record
against the record a sign-out would freeze now, both given by the test: the record is built at
every check (input versions that move at every read keep nothing), from the family's context as
the test stands it in, and its package folders' section is read from the record given. Keeping
the record is tested in ``test_signout_check_kept.py``."""

from __future__ import annotations

import asyncio
import contextlib
import copy
import itertools
import json
import types
from collections.abc import AsyncIterator
from typing import Any

import pytest

from backend.app.schemas.signed_record import ReportSnapshotBody, SnapshotPackageSourceChange
from backend.app.services import signout_check
from backend.tests._query_results import SingleRow
from backend.tests._signed_record_fixture import SIGNOUT_FIELDS


class LatestSignout:
    """Answers the check's read of the analysis's latest sign-out: version 3 of ``signed``, stored
    the way ``sign_out_report`` stores it (JSON-encoded, read back from JSONB); none when None."""

    def __init__(self, signed: dict[str, Any] | None) -> None:
        self.row = (
            None
            if signed is None
            else {
                "version": 3,
                "content_hash": "h" * 64,
                "snapshot": json.loads(json.dumps({**SIGNOUT_FIELDS, **signed}, default=str)),
            }
        )

    async def execute(self, *args: Any, **kwargs: Any) -> SingleRow:
        return SingleRow(self.row)


def check_against(
    monkeypatch: pytest.MonkeyPatch, *, family_id: str, signed: dict[str, Any], current: dict[str, Any]
) -> dict[str, Any]:
    """The check of ``family_id``, whose analysis's latest record is ``signed``, when the record a
    sign-out would freeze now is ``current``."""
    reads = itertools.count()

    async def context(session: Any, *, family_identifier: str, user: Any, project_id: str | None = None) -> Any:
        return types.SimpleNamespace(family_uuid="family-uuid", family_id=family_identifier, assembly_name=None, project_ids=[])

    async def no_analyses(session: Any, family_uuid: str) -> list[str]:
        return []

    async def not_nipt(session: Any, context: Any) -> bool:
        return False

    async def moved(context: Any, nipt: bool) -> str:
        return f"read-{next(reads)}"

    @contextlib.asynccontextmanager
    async def own_session() -> AsyncIterator[None]:
        yield None

    async def built_now(
        session: Any,
        *,
        family_id: str,
        user: Any,
        project_id: str | None,
        analysis_type: str | None,
        include_package_source_changes: bool = True,
    ) -> Any:
        return ReportSnapshotBody.model_validate(copy.deepcopy(current))

    async def whole_family(session: Any, family_uuid: str, analysis: str | None) -> None:
        return None

    async def folders(session: Any, family_uuid: str, scope: Any) -> list[SnapshotPackageSourceChange]:
        return [SnapshotPackageSourceChange.model_validate(change) for change in current["package_source_changes"]]

    for name, stand_in in (
        ("build_family_metadata_context", context),
        ("family_signout_analyses", no_analyses),
        ("is_nipt_family", not_nipt),
        ("_input_versions", moved),
        ("get_postgres_sessionmaker", lambda: own_session),
        ("build_report_snapshot", built_now),
        ("family_signout_scope", whole_family),
        ("package_source_changes_of", folders),
    ):
        monkeypatch.setattr(signout_check, name, stand_in)
    return asyncio.run(
        signout_check.compare_report_with_latest_signout(
            LatestSignout(signed),  # type: ignore[arg-type]
            family_id=family_id,
            user=types.SimpleNamespace(username="analyst"),  # type: ignore[arg-type]
        )
    )
