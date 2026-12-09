"""The small-variant counts of a family in several projects are read from the kept summaries,
against real ClickHouse.

Every write stores the family's rows under each of its projects and rebuilds each project's
summary rows, so the projects hold the same counts. ``_fetch_small_variant_summary`` takes
the largest of each over the projects it reads, never their sum, and reads no ``entries``:
the counts equal what the live count from the entries gives. A family whose summaries were
never written is counted live.

Synthetic data only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py).
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any
from uuid import uuid4

import pytest

from backend.tests.integration._datastores import proband_context, run_closing_stores, small_variant
from backend.app.services import clickhouse_family_shared
from backend.app.services import clickhouse_family_small_reads

pytestmark = pytest.mark.integration

_ASSEMBLY = "GRCh38"


def _records() -> list[Any]:
    """Two SNVs (one homozygous), an indel, and an imputed SNV the counts leave out."""
    from backend.app.services.clickhouse_variant_records import SmallVariantCall

    hom = small_variant("1-2000-C-T", [])
    hom = replace(hom, calls=[SmallVariantCall(sample="PROBAND", gt="1/1", gq=99.0, dp=30, af=[1.0], ad=[0, 30], ps=None)])
    return [
        small_variant("1-1000-A-G", []),
        hom,
        small_variant("2-3000-GA-G", []),
        small_variant("3-4000-T-C", [], source="glimpse2"),
    ]


def _counts(summary: Any) -> tuple[Any, ...]:
    return (
        summary.total_variants,
        summary.snv_count,
        summary.indel_count,
        [(s.sample_id, s.non_ref_count, s.het_count, s.hom_alt_count) for s in summary.sample_counts],
    )


async def _read(context: Any, *, live: bool, monkeypatch: pytest.MonkeyPatch) -> tuple[tuple[Any, ...], list[str]]:
    """The family's counts and the queries that read them; with ``live``, counted from the
    entries as for a family without summary rows."""
    from backend.tests._family_variant_patching import patch_family_variant_name

    queries: list[str] = []
    execute = clickhouse_family_shared._execute_clickhouse

    async def _recorded(query: str, params: dict[str, Any]) -> Any:
        queries.append(query)
        return await execute(query, params)

    async def _no_kept_rows(*_args: Any) -> list[Any]:
        return []

    with monkeypatch.context() as patch:
        patch_family_variant_name(patch, "_execute_clickhouse", _recorded)
        if live:
            patch_family_variant_name(patch, "_kept_small_variant_summary_rows", _no_kept_rows)
        summary = await clickhouse_family_small_reads._fetch_small_variant_summary(context)
    return _counts(summary), queries


def _reads_entries(queries: list[str]) -> bool:
    return any("SNV_INDEL/entries" in query for query in queries)


def test_a_family_in_two_projects_reads_its_kept_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.services.clickhouse_variant_storage import (
        delete_family_small_variants,
        ensure_clickhouse_variant_tables,
        insert_small_variant_records,
        refresh_family_small_variant_summaries,
    )

    family_uuid, projects = str(uuid4()), [str(uuid4()), str(uuid4())]
    context = replace(proband_context(family_uuid, "SUMMARY1", projects[0]), project_ids=projects)

    async def _run() -> dict[str, Any]:
        await ensure_clickhouse_variant_tables(_ASSEMBLY)
        try:
            await insert_small_variant_records(_ASSEMBLY, family_uuid, projects, _records())
            await refresh_family_small_variant_summaries(_ASSEMBLY, family_uuid)
            return {
                "kept": await _read(context, live=False, monkeypatch=monkeypatch),
                "live": await _read(context, live=True, monkeypatch=monkeypatch),
                "one project": await _read(replace(context, project_ids=projects[:1]), live=False, monkeypatch=monkeypatch),
            }
        finally:
            await delete_family_small_variants(_ASSEMBLY, family_uuid)

    answers = run_closing_stores(_run)
    kept, kept_queries = answers["kept"]
    live, live_queries = answers["live"]
    assert kept == (3, 2, 1, [("PROBAND", 3, 2, 1)])
    assert kept == live
    assert answers["one project"][0] == kept
    assert not _reads_entries(kept_queries)
    assert _reads_entries(live_queries)


def test_a_family_without_summary_rows_is_counted_live(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.services.clickhouse_variant_storage import (
        delete_family_small_variants,
        ensure_clickhouse_variant_tables,
        insert_small_variant_records,
    )

    family_uuid, projects = str(uuid4()), [str(uuid4()), str(uuid4())]
    context = replace(proband_context(family_uuid, "SUMMARY2", projects[0]), project_ids=projects)

    async def _run() -> tuple[tuple[Any, ...], list[str]]:
        await ensure_clickhouse_variant_tables(_ASSEMBLY)
        try:
            # Written without the refresh that follows every import: no summary row.
            await insert_small_variant_records(_ASSEMBLY, family_uuid, projects, _records())
            return await _read(context, live=False, monkeypatch=monkeypatch)
        finally:
            await delete_family_small_variants(_ASSEMBLY, family_uuid)

    counts, queries = run_closing_stores(_run)
    assert counts == (3, 2, 1, [("PROBAND", 3, 2, 1)])
    assert _reads_entries(queries)
