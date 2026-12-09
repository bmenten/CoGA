"""The track loaders store the same rows whether their batches are built in a worker thread
or inline, against real ClickHouse.

An APCAD VCF and an APCAD table (a header, a left-out line and a malformed one among the
sites) are imported twice, each time for a sample of its own, with batches of four rows:
once as the loaders run, once with ``asyncio.to_thread`` replaced by a call on the event
loop. The interval table then holds, for the two samples, the same rows apart from the
sample and family IDs, and the loaders report the same counts.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from backend.app.core.clickhouse import execute_clickhouse
from backend.app.services import family_package_apcad, family_package_tracks
from backend.app.services.clickhouse_interval_tracks import _interval_table_name
from backend.app.services.family_metadata_context import SampleMetadataContext
from backend.tests.integration._datastores import run_closing_stores

pytestmark = pytest.mark.integration

_ASSEMBLY = "GRCh38"
_VCF = "##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n" + "".join(
    f"1\t{100 + position}\t.\tA\tG\t50\tPASS\t{'APCAD=0.%d;ORIGIN=mat' % (position % 9 + 1) if position % 7 else 'DP=5'}\n"
    for position in range(23)
)
_TABLE = "chr\tstart\tend\tapcad\torigin\n" + "".join(
    f"2\t{10 * position}\t{10 * position + 1}\t0.{position % 9 + 1}\tpat\n" for position in range(1, 14)
) + "2\tnot-a-number\t5\t0.5\tpat\n"


def _context(name: str) -> SampleMetadataContext:
    return SampleMetadataContext(
        sample_uuid=str(uuid4()),
        sample_id=name,
        family_uuid=str(uuid4()),
        family_id="FAM",
        sex="U",
        project_ids=[str(uuid4())],
        assembly_id=str(uuid4()),
        assembly_name=_ASSEMBLY,
    )


async def _import_both(folder: Path, context: SampleMetadataContext) -> list[dict[str, Any]]:
    vcf = folder / "EMB.vcf"
    vcf.write_text(_VCF)
    table = folder / "EMB_APCAD.tsv"
    table.write_text(_TABLE)
    reported = [
        await family_package_apcad._import_apcad_vcf_file(
            object(),  # type: ignore[arg-type]
            path=vcf,
            sample_contexts={context.sample_id: context},
            selected_sample_id=context.sample_id,
        ),
        await family_package_apcad._import_apcad_interval_file(
            object(),  # type: ignore[arg-type]
            sample_context=context,
            path=table,
        ),
    ]
    return reported


async def _stored(sample_uuid: str) -> list[tuple[Any, ...]]:
    result = await execute_clickhouse(
        f"""
        SELECT track_type, source, filename, chrom, start, end, record_id, value, origin,
               hap1, hap2, ps, metadata_json
        FROM {_interval_table_name(_ASSEMBLY)}
        WHERE sample_guid = %(sample)s
        ORDER BY chrom, start, end, record_id
        """,
        {"sample": sample_uuid},
    )
    return [tuple(row) for row in result]


def test_the_rows_stored_are_the_same_built_in_a_thread_or_inline(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The VCF's batches are built in family_package_apcad, the table's in _store_track_rows.
    for module in (family_package_apcad, family_package_tracks):
        monkeypatch.setattr(module, "INTERVAL_INSERT_BATCH_ROWS", 4)
    threaded, inline = _context("EMB"), _context("EMB")

    async def _run() -> None:
        in_thread_reports = await _import_both(tmp_path, threaded)

        async def on_the_loop(function: Any, *args: Any) -> Any:
            return function(*args)

        for module in (family_package_apcad, family_package_tracks):
            monkeypatch.setattr(module, "asyncio", SimpleNamespace(to_thread=on_the_loop))
        inline_reports = await _import_both(tmp_path, inline)

        assert in_thread_reports[0][threaded.sample_id]["inserted"] > 4
        assert in_thread_reports[1] == inline_reports[1]
        assert in_thread_reports[0][threaded.sample_id] == inline_reports[0][inline.sample_id]
        stored = await _stored(threaded.sample_uuid)
        assert len(stored) == in_thread_reports[0][threaded.sample_id]["inserted"] + in_thread_reports[1]["inserted"]
        assert stored == await _stored(inline.sample_uuid)

    run_closing_stores(_run)
