"""Every write of a family's interval rows moves the family's interval data version, against
real ClickHouse.

The interval rows (coverage, segments, APCAD, haplotype blocks, every track type) are written
through ``insert_interval_track_rows`` and deleted through ``delete_interval_tracks``, whichever
loader, upload or admin delete runs; the import's snapshot restore rewrites them directly. Each
of those moves the version of the family whose rows it writes
(``get_family_interval_data_version``) and leaves another family's as it was; an insert of two
families' rows moves both.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

from backend.app.services.clickhouse_family_snapshot import (
    discard_family_clickhouse_snapshot,
    restore_family_clickhouse_state,
    snapshot_family_clickhouse_state,
)
from backend.app.services.clickhouse_interval_tracks import (
    delete_interval_tracks,
    get_family_interval_data_version,
    insert_interval_track_rows,
)
from backend.tests.integration._datastores import drop_assembly_tables, run_closing_stores

pytestmark = pytest.mark.integration


def _row(family: str, sample: str, track_type: str = "coverage", source: str = "bed") -> dict[str, Any]:
    return {
        "family_id": family,
        "sample_id": sample,
        "track_type": track_type,
        "source": source,
        "filename": f"{track_type}.bed",
        "chr": "chr1",
        "start": 100,
        "end": 200,
        "value": 30.0,
    }


def test_each_interval_write_moves_its_family_version_and_no_other() -> None:
    assembly = f"IV{uuid4().hex[:10]}"
    a, b = str(uuid4()), str(uuid4())
    a_sample, b_sample = str(uuid4()), str(uuid4())

    async def _versions() -> tuple[str, str]:
        return (
            await get_family_interval_data_version(assembly, a),
            await get_family_interval_data_version(assembly, b),
        )

    async def _body() -> dict[str, tuple[tuple[str, str], tuple[str, str]]]:
        moved: dict[str, tuple[tuple[str, str], tuple[str, str]]] = {}

        async def step(name: str, write: Any) -> None:
            before = await _versions()
            await write
            moved[name] = (before, await _versions())

        try:
            await step("insert both", insert_interval_track_rows(assembly, [_row(a, a_sample), _row(b, b_sample)]))
            await step("insert", insert_interval_track_rows(assembly, [_row(a, a_sample, "segments", "qdnaseq")]))
            await step(
                "delete a file",
                delete_interval_tracks(
                    assembly, family_uuid=a, sample_uuid=a_sample, track_type="segments", source="qdnaseq",
                    filename="segments.bed",
                ),
            )
            await step("delete a sample's", delete_interval_tracks(assembly, family_uuid=a, sample_uuid=a_sample))
            await step("delete the family's", delete_interval_tracks(assembly, family_uuid=a))
            await insert_interval_track_rows(assembly, [_row(a, a_sample, "haplotype", "glimpse2")])
            snapshot = await snapshot_family_clickhouse_state(assembly, a)
            try:
                await step("restore", restore_family_clickhouse_state(snapshot))
            finally:
                await discard_family_clickhouse_snapshot(snapshot)
            return moved
        finally:
            await drop_assembly_tables(assembly)

    moved = run_closing_stores(_body)
    assert moved["insert both"][0] == ("0:0", "0:0")
    assert all(after != before for before, after in zip(*moved["insert both"], strict=True))
    for name in ("insert", "delete a file", "delete a sample's", "delete the family's", "restore"):
        (a_before, b_before), (a_after, b_after) = moved[name]
        assert a_after != a_before, name
        assert b_after == b_before, name
