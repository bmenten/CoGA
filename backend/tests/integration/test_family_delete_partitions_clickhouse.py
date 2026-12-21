"""A family's delete from the SV and interval-track tables removes its rows from every part and
rewrites no part outside its bucket of families — real ClickHouse.

``SV/entries``, ``SV/variants/details``, ``SV/key_lookup`` and ``INTERVAL/entries`` are
partitioned by a bucket of families (``FAMILY_BUCKET_PARTITION``). Three families' SVs (the
deleted one under two projects) and interval tracks are written through the write paths: the
family deleted, a neighbour in its bucket and another family outside it. Every table is merged to
its final parts (``OPTIMIZE … FINAL``), as a server's merges leave them. Then:

* the deleted family and the family outside its bucket share no part of those tables;
* one sample's track is deleted (``delete_interval_tracks`` by the sample alone, as the admin
  delete of a sample runs it), then the whole family (``delete_family_structural_variants``,
  ``delete_interval_tracks`` by the family). No part of any table, ``SV/cohort_sites``
  included, holds a row of the family afterwards, and the other two families' rows are all there;
* every part a mutation of those tables read rows of (``MutatePart`` in ``system.part_log``) is
  in the deleted family's bucket: no part of the family outside it was rewritten.

The test writes to a ClickHouse dataset of its own (an assembly named for the run). Synthetic
data only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

from backend.tests.integration._datastores import drop_assembly_tables, run_closing_stores

pytestmark = pytest.mark.integration

_SAMPLES = ("PROBAND", "MOTHER", "FATHER1")
# The tables partitioned by a bucket of families.
_FAMILY_PARTITIONED = ("SV/entries", "SV/variants/details", "SV/key_lookup", "INTERVAL/entries")
_FAMILY_TABLES = (*_FAMILY_PARTITIONED, "SV/cohort_sites")


def _sv(index: int, source: str) -> Any:
    from backend.app.services.clickhouse_variant_records import StructuralVariantCall, StructuralVariantRecord

    start = 1_000_001 + index * 10_000
    return StructuralVariantRecord(
        variant_key=None, variant_id=f"8-{start}-{start + 5_000}-DEL", chr="8", start=start, end=start + 5_000,
        sv_type="DEL", source=source, remote_chr=None, remote_start=None, remote_end=None,
        sv_len=-5_000, filters=["PASS"], gene_symbols=["FAMSV"], annotations=[{"gene": "FAMSV"}],
        calls=[StructuralVariantCall(sample=sample, gt="0/1", qual=30.0, read_support=12, filter="PASS") for sample in _SAMPLES],
    )


def _track_rows(family: str, samples: dict[str, str], track_type: str) -> list[dict[str, Any]]:
    return [
        {
            "family_id": family, "sample_id": sample_uuid, "track_type": track_type, "source": "benchmark",
            "chr": chrom, "start": 1 + index * 1_000, "end": 1_000 + index * 1_000, "value": 0.5,
        }
        for sample_uuid in samples.values()
        for chrom in ("1", "2", "X")
        for index in range(200)
    ]


async def _write_family(assembly: str, family: str, projects: list[str], samples: dict[str, str]) -> None:
    from backend.app.services.clickhouse_interval_tracks import insert_interval_track_rows
    from backend.app.services.clickhouse_variant_storage import insert_structural_variant_records

    await insert_structural_variant_records(assembly, family, projects, [_sv(i, "sniffles") for i in range(40)])
    await insert_structural_variant_records(assembly, family, projects, [_sv(i, "spectre") for i in range(20)])
    for track_type in ("coverage", "apcad", "segments"):
        await insert_interval_track_rows(assembly, _track_rows(family, samples, track_type))


def _table(assembly: str, suffix: str) -> str:
    from backend.app.core.config import settings

    return f"{settings.clickhouse_database}.`{assembly}/{suffix}`"


async def _rows_by_part(assembly: str, suffix: str, family: str) -> dict[str, int]:
    from backend.app.core.clickhouse import execute_clickhouse

    rows = await execute_clickhouse(
        f"SELECT _part, count() FROM {_table(assembly, suffix)} WHERE family_guid = %(family)s GROUP BY _part",
        {"family": family},
    )
    return {str(part): int(count) for part, count in rows}


async def _families_by_bucket() -> tuple[str, str, str]:
    """Three family UUIDs: two in one bucket of ``FAMILY_BUCKET_PARTITION``, one in another."""
    from backend.app.core.clickhouse import execute_clickhouse
    from backend.app.services.clickhouse_variant_ids import FAMILY_BUCKET_PARTITION

    candidates = [str(uuid4()) for _ in range(200)]
    rows = await execute_clickhouse(
        f"SELECT family_guid, {FAMILY_BUCKET_PARTITION} FROM (SELECT arrayJoin(%(families)s) AS family_guid)",
        {"families": candidates},
    )
    by_bucket: dict[int, list[str]] = {}
    for family, value in rows:
        by_bucket.setdefault(int(value), []).append(str(family))
    # 200 families in 32 buckets: some bucket holds two of them, whatever the UUIDs drawn.
    deleted, neighbour = next(families for families in by_bucket.values() if len(families) > 1)[:2]
    outside = next(family for families in by_bucket.values() if deleted not in families for family in families)
    return deleted, neighbour, outside


async def _scenario(assembly: str) -> None:
    from backend.app.core.clickhouse import execute_clickhouse
    from backend.app.core.config import settings
    from backend.app.services.clickhouse_interval_tracks import delete_interval_tracks
    from backend.app.services.clickhouse_variant_storage import delete_family_structural_variants

    deleted, neighbour, outside = await _families_by_bucket()
    deleted_samples = {name: str(uuid4()) for name in _SAMPLES}
    await _write_family(assembly, deleted, [str(uuid4()), str(uuid4())], deleted_samples)
    for family in (neighbour, outside):
        await _write_family(assembly, family, [str(uuid4())], {name: str(uuid4()) for name in _SAMPLES})
    for suffix in _FAMILY_TABLES:
        await execute_clickhouse(f"OPTIMIZE TABLE {_table(assembly, suffix)} FINAL")
    kept_before = {
        (family, suffix): sum((await _rows_by_part(assembly, suffix, family)).values())
        for family in (neighbour, outside)
        for suffix in _FAMILY_TABLES
    }
    assert all(kept_before.values()), kept_before

    # Merged to their final parts, the deleted family shares no part with the family outside its bucket.
    for suffix in _FAMILY_PARTITIONED:
        shared = set(await _rows_by_part(assembly, suffix, deleted)) & set(await _rows_by_part(assembly, suffix, outside))
        assert not shared, f"{suffix}: parts shared with a family of another bucket {shared}"
    outside_partitions = {
        str(row[0])
        for suffix in _FAMILY_PARTITIONED
        for row in await execute_clickhouse(
            f"SELECT DISTINCT _partition_id FROM {_table(assembly, suffix)} WHERE family_guid = %(family)s",
            {"family": outside},
        )
    }
    assert outside_partitions
    started = (await execute_clickhouse("SELECT now64(6)"))[0][0]

    # One sample's track, then the whole family.
    await delete_interval_tracks(
        assembly, family_uuid=deleted, sample_uuid=deleted_samples["MOTHER"], track_type="coverage"
    )
    assert not await execute_clickhouse(
        f"SELECT 1 FROM {_table(assembly, 'INTERVAL/entries')} WHERE sample_guid = %(sample)s"
        " AND track_type = 'coverage' LIMIT 1",
        {"sample": deleted_samples["MOTHER"]},
    )
    await delete_family_structural_variants(assembly, deleted)
    await delete_interval_tracks(assembly, family_uuid=deleted)

    for suffix in _FAMILY_TABLES:
        assert await _rows_by_part(assembly, suffix, deleted) == {}, f"{suffix} keeps rows of the deleted family"
    for (family, suffix), rows in kept_before.items():
        assert sum((await _rows_by_part(assembly, suffix, family)).values()) == rows, suffix

    # Every part the deletes rewrote is in the deleted family's bucket: none of the family outside it.
    await execute_clickhouse("SYSTEM FLUSH LOGS")
    rewritten = await execute_clickhouse(
        "SELECT table, partition_id FROM system.part_log WHERE database = %(db)s AND table IN %(tables)s"
        " AND event_type = 'MutatePart' AND read_rows > 0 AND event_time_microseconds >= %(started)s",
        {
            "db": settings.clickhouse_database,
            "tables": tuple(f"{assembly}/{suffix}" for suffix in _FAMILY_PARTITIONED),
            "started": started,
        },
    )
    assert rewritten, "the deletes rewrote no part"
    assert not [row for row in rewritten if str(row[1]) in outside_partitions], rewritten


def test_a_family_delete_leaves_no_row_in_any_part_and_rewrites_only_its_bucket() -> None:
    assembly = f"ITEST_fdel_{uuid4().hex[:10]}"

    async def _run() -> None:
        try:
            await _scenario(assembly)
        finally:
            await drop_assembly_tables(assembly)

    run_closing_stores(_run)
