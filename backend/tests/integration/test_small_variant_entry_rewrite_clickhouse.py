"""A rewrite of a family's small-variant rows inside ClickHouse, against real ClickHouse.

A sample's deletion and a per-sample upload rewrite the family's ``entries`` rows through
``SNV_INDEL/entries_staging`` with one ``INSERT … SELECT`` (``small_variant_entry_rewrite``).
These tests check, on synthetic families:

* that the rows they store are the rows a reference model in Python makes of the stored rows
  (below: the stored rows read, a variant's rows of one project and callset joined into one,
  the sample's calls taken out, the uploaded rows merged in), column for column; the family
  also holds a variant stored twice, the other callset, a second project, calls with caller
  metrics, per-call filters and phase sets, and an upload naming one variant twice, across two
  batches; a call that keeps no FILTER of its own takes its record's, and its QUAL, when another
  file's calls join its row;
* that a rewrite whose ``INSERT … SELECT`` fails puts the stored rows back exactly as they were
  stored (the variant stored twice as two rows), ends the write and drops its staging
  partition, and that one whose rows cannot be put back raises ``SmallVariantsNotRestored`` and
  keeps the staging partition;
* the storage invariants: no ``sign = -1`` row, no mutation left running, the family marked as
  being written from the start of a write in steps until its end, insert batches bumping
  nothing, and the cohort's settled version moving only when a write ends.

Synthetic data only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke``
job sets it.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Collection, Sequence
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any
from uuid import uuid4

import pytest

from backend.tests.integration._datastores import run_closing_stores

pytestmark = pytest.mark.integration

_ASSEMBLY = "GRCh38"
_SIB = "SIB"


@asynccontextmanager
async def _entries_unmerged() -> AsyncIterator[None]:
    """``entries`` unmerged meanwhile: a merge folds the rows of one identity into the last (a
    collapsing merge keeps one ``sign = 1`` row), and the family's variant stored twice is to
    stay two rows until the test has read and staged them. Never around a delete: a mutation
    runs where merges run, and waits while they are stopped."""
    await _merges("STOP")
    try:
        yield
    finally:
        await _merges("START")


async def _merges(action: str) -> None:
    from backend.app.core.clickhouse import execute_clickhouse
    from backend.app.services import clickhouse_variant_storage as cvs

    await cvs.ensure_clickhouse_variant_tables(_ASSEMBLY)
    await execute_clickhouse(f"SYSTEM {action} MERGES {_table('entries')}")


def _call(sample: str, gt: str, *, af: float = 0.5, ps: int | None = None, filters=(), metrics=None) -> Any:
    from backend.app.services.clickhouse_variant_records import SmallVariantCall

    return SmallVariantCall(
        sample=sample, gt=gt, gq=60.0, dp=30, af=[af], ad=[15, 15], ps=ps,
        filters=list(filters), metrics=dict(metrics or {}),
    )


def _record(
    variant_id: str, calls: list[Any], *, source: str = "clair3", filters=("PASS",), genes=("GENE1",),
    qual: float | None = 50.0,
) -> Any:
    from backend.app.services.clickhouse_variant_records import SmallVariantRecord

    chrom, pos, ref, alt = variant_id.split("-")
    return SmallVariantRecord(
        variant_key=None, variant_id=variant_id, chr=chrom, start=int(pos), end=int(pos), ref=ref, alt=alt,
        source=source, rsid=None, filters=list(filters), gene_symbols=list(genes),
        annotations=[{"gene": genes[0] if genes else "", "consequence": "missense_variant", "impact": "MODERATE"}],
        calls=calls, qual=qual,
    )


def _stored_writes() -> list[tuple[list[str], list[Any]]]:
    """The family's writes, as ``(projects, records)``: each is one write in steps, as an import
    makes it. The second write stores 1-1000 a second time (with fewer calls, one of them the
    sibling's), which the rewrite joins into the first row."""
    clair3 = [
        _record("1-1000-A-G", [_call("PROBAND", "0/1", ps=7), _call("MOTHER", "0/1"), _call(_SIB, "1/1")]),
        _record("1-2000-C-T", [_call(_SIB, "0/1", filters=["LowQual"], metrics={"TLOD": 12.5})]),
        _record("1-3000-G-A", [_call("FATHER1", "1/1"), _call("PROBAND", "0/1")], filters=("PASS", "LowGQ")),
        _record("2-4000-T-C", [_call(_SIB, "0/1"), _call("MOTHER", "0/0")], genes=()),
        _record("2-5000-A-G", [_call("MOTHER", "0/1"), _call("PROBAND", "0/1", filters=["PASS"])], filters=("QD2;FS60",)),
        _record("2-6000-A-G", [_call("MOTHER", "0/1")], filters=(), qual=None),
    ]
    glimpse2 = [
        _record("1-1000-A-G", [_call("PROBAND", "0|1"), _call(_SIB, "1|0")], source="glimpse2"),
        _record("1-5000-A-C", [_call(_SIB, "0|1")], source="glimpse2"),
    ]
    twice = [_record("1-1000-A-G", [_call("FATHER1", "0/1", af=0.25), _call(_SIB, "0/1")])]
    return [(["P1", "P2"], clair3 + glimpse2), (["P1"], twice)]


def _uploaded() -> list[Any]:
    """The sibling's per-sample clair3 file: a variant the family has, one stored with the
    sibling's call alone, one only it has (named twice: the second is the one kept), one with
    FILTER values and genes of its own, one the family's file failed on two filters, and one
    it gave neither a FILTER nor a QUAL."""
    return [
        _record("1-1000-A-G", [_call(_SIB, "0/1", af=0.4)], filters=("PASS", "Upload")),
        _record("1-2000-C-T", [_call(_SIB, "1/1")]),
        _record("1-6000-G-T", [_call(_SIB, "0/1", af=0.1)]),
        _record("1-6000-G-T", [_call(_SIB, "1/1", af=0.9)]),
        _record("1-3000-G-A", [_call(_SIB, "0/1")], filters=("Upload", "PASS"), genes=("GENE2", "GENE1")),
        _record("2-5000-A-G", [_call(_SIB, "0/1", filters=["PASS"], metrics={"QUAL": 30.0})], qual=30.0),
        _record("2-6000-A-G", [_call(_SIB, "0/1", filters=["LowQual"])], filters=("LowQual",)),
    ]


# --------------------------------------------------------------------------------------------
# The reference model: the rewrite, in Python, of the stored rows.
# --------------------------------------------------------------------------------------------

_CALL_DEFAULTS: dict[str, Any] = {
    "calls.sampleId": "", "calls.gt": "", "calls.gq": None, "calls.dp": None, "calls.ab": None,
    "calls.af": [], "calls.ad": [], "calls.ps": None, "calls.filters": [], "calls.metrics": {},
}


def _call_value(entry: dict[str, Any], column: str, index: int) -> Any:
    values = entry.get(column) or []
    return values[index] if index < len(values) else _CALL_DEFAULTS[column]


def _joined(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """The stored rows with a variant's rows of one project and callset joined: the row with
    the most calls, with each other row's calls of samples it has none of."""
    entries: list[dict[str, Any]] = []
    by_identity: dict[tuple[Any, Any, Any], dict[str, Any]] = {}
    for entry in sorted(rows, key=lambda row: -len(row["calls.sampleId"])):
        identity = (entry["project_guid"], entry["source"], entry["key"])
        existing = by_identity.get(identity)
        if existing is None:
            by_identity[identity] = entry = dict(entry)
            entries.append(entry)
            continue
        known = set(existing["calls.sampleId"])
        for index, sample_id in enumerate(entry["calls.sampleId"]):
            if sample_id not in known:
                for column in _CALL_DEFAULTS:
                    existing[column] = [*existing[column], _call_value(entry, column, index)]
    return entries


def _without(entry: dict[str, Any], samples: Collection[str]) -> dict[str, Any] | None:
    keep = [index for index, sample in enumerate(entry["calls.sampleId"]) if sample not in samples]
    if not keep:
        return None
    return {**entry, **{column: [_call_value(entry, column, index) for index in keep] for column in _CALL_DEFAULTS}}


def _with_own_record(entry: dict[str, Any]) -> dict[str, Any]:
    """``entry`` with its FILTER and QUAL kept with each call that has no FILTER of its own."""
    own = [value for joined in entry["filters"] for value in joined.split(";")] or ["."]
    qual = {} if entry["qual"] is None else {"QUAL": entry["qual"]}
    calls = [(_call_value(entry, "calls.filters", index), _call_value(entry, "calls.metrics", index))
             for index in range(len(entry["calls.sampleId"]))]
    return {
        **entry,
        "calls.filters": [filters or own for filters, _ in calls],
        "calls.metrics": [metrics if filters else {**metrics, **qual} for filters, metrics in calls],
    }


def _with_calls(entry: dict[str, Any], other: dict[str, Any]) -> dict[str, Any]:
    entry = _with_own_record(entry)
    calls = [(entry, index) for index in range(len(entry["calls.sampleId"]))]
    calls += [(other, index) for index in range(len(other["calls.sampleId"]))]
    calls.sort(key=lambda call: str(_call_value(call[0], "calls.sampleId", call[1])))
    merged = {**entry, **{column: [_call_value(row, column, index) for row, index in calls] for column in _CALL_DEFAULTS}}
    merged["filters"] = list(dict.fromkeys([*entry["filters"], *other["filters"]]))
    merged["gene_symbols"] = list(dict.fromkeys([*entry["gene_symbols"], *other["gene_symbols"]]))
    merged["is_annotated_in_any_gene"] = bool(entry["is_annotated_in_any_gene"] or other["is_annotated_in_any_gene"])
    return merged


def _reference(
    stored: Sequence[dict[str, Any]], replaced: Collection[str], uploaded: Sequence[dict[str, Any]] = ()
) -> list[dict[str, Any]]:
    uploaded_by_identity = {(row["project_guid"], row["key"]): row for row in uploaded}
    rows: list[dict[str, Any]] = []
    covered: set[tuple[Any, Any]] = set()
    for entry in _joined(stored):
        identity = (entry["project_guid"], entry["key"])
        new = uploaded_by_identity.get(identity)
        kept = _without(entry, replaced)
        if new is not None:
            covered.add(identity)
            rows.append(new if kept is None else _with_calls(kept, new))
        elif kept is not None:
            rows.append(kept)
    rows.extend(row for identity, row in uploaded_by_identity.items() if identity not in covered)
    return rows


# --------------------------------------------------------------------------------------------
# Reading and writing the tables.
# --------------------------------------------------------------------------------------------


async def _rows(query: str, params: dict[str, Any] | None = None) -> list[Any]:
    from backend.app.core.clickhouse import execute_clickhouse

    return list(await execute_clickhouse(query, params or {}) or [])


def _table(suffix: str) -> str:
    from backend.app.services.clickhouse_variant_ids import _small_table_name

    return _small_table_name(_ASSEMBLY, suffix)


def _columns() -> tuple[str, ...]:
    from backend.app.services.clickhouse_variant_storage import SMALL_VARIANT_ENTRY_COLUMNS

    return SMALL_VARIANT_ENTRY_COLUMNS


def _column_list(columns: Sequence[str]) -> str:
    return ", ".join(f"`{column}`" for column in columns)


async def _entries(family: str, *, source: str | None = None) -> list[dict[str, Any]]:
    """The family's live ``entries`` rows as stored, every column."""
    scope = " AND source = %(source)s" if source else ""
    rows = await _rows(
        f"SELECT {_column_list(_columns())} FROM {_table('entries')} "
        f"WHERE family_guid = %(family)s AND sign = 1{scope}",
        {"family": family, "source": source},
    )
    return [dict(zip(_columns(), row)) for row in rows]


async def _as_stored(family: str, rows: Sequence[dict[str, Any]]) -> list[tuple[Any, ...]]:
    """``rows`` as ClickHouse stores them (written to a staging partition of their own and read
    back), the family left out and sorted: comparable with :func:`_stored`."""
    from backend.app.core.clickhouse import execute_clickhouse

    reference = f"reference-{uuid4().hex}"
    await execute_clickhouse(
        f"INSERT INTO {_table('entries_staging')} ({_column_list(_columns())}, staged, seq) VALUES",
        [(*(reference if column == "family_guid" else row[column] for column in _columns()), "stored", 0) for row in rows],
    )
    try:
        return await _stored(reference, table="entries_staging")
    finally:
        await execute_clickhouse(f"ALTER TABLE {_table('entries_staging')} DROP PARTITION %(family)s", {"family": reference})


async def _stored(family: str, *, table: str = "entries") -> list[tuple[Any, ...]]:
    columns = [column for column in _columns() if column != "family_guid"]
    rows = await _rows(
        f"SELECT {_column_list(columns)} FROM {_table(table)} WHERE family_guid = %(family)s"
        + (" AND sign = 1" if table == "entries" else ""),
        {"family": family},
    )
    return sorted((tuple(repr(value) for value in row) for row in rows))


async def _write_family(family: str) -> None:
    from backend.app.services import clickhouse_variant_storage as cvs

    await cvs.ensure_clickhouse_variant_tables(_ASSEMBLY)
    for projects, records in _stored_writes():
        await cvs.begin_family_small_variant_write(_ASSEMBLY, family)
        await cvs.insert_small_variant_records(_ASSEMBLY, family, projects, records, annotation_version="vcf_info")
        await cvs.refresh_family_small_variant_summaries(_ASSEMBLY, family)


def _uploaded_rows(family: str) -> list[dict[str, Any]]:
    """The ``entries`` rows the writer builds of the uploaded records, in file order."""
    from backend.app.services.clickhouse_variant_rows import _small_variant_entry_rows

    built = _small_variant_entry_rows(_ASSEMBLY, family, ["P1", "P2"], _uploaded(), annotation_version="vcf_info")
    return [dict(zip(_columns(), row)) for row in built.entries]


async def _version_rows(family: str) -> list[tuple[int, int]]:
    return [
        (int(token), int(settled))
        for token, settled in await _rows(
            f"SELECT token, settled FROM {_table('family_data_version')} WHERE family_guid = %(family)s "
            "ORDER BY bumped_at, settled",
            {"family": family},
        )
    ]


async def _invariants_hold(family: str) -> None:
    from backend.app.core.config import settings

    ((negative,),) = await _rows(f"SELECT count() FROM {_table('entries')} WHERE sign != 1 AND family_guid = %(family)s", {"family": family})
    assert negative == 0
    ((running,),) = await _rows(
        "SELECT count() FROM system.mutations"
        " WHERE database = %(database)s AND NOT is_done AND table LIKE '%%SNV_INDEL%%'",
        {"database": settings.clickhouse_database},
    )
    assert running == 0


# --------------------------------------------------------------------------------------------
# The tests.
# --------------------------------------------------------------------------------------------


def test_a_sample_deletion_stores_the_rows_the_reference_model_makes() -> None:
    from backend.app.services import small_variant_entry_rewrite as rw

    family = str(uuid4())

    async def _run() -> None:
        async with _entries_unmerged():
            await _write_family(family)
            stored = await _entries(family)
            # The fixture holds what the rewrite must join: a variant stored twice in P1.
            assert len(stored) == len({(row["project_guid"], row["source"], row["key"]) for row in stored}) + 1
            expected = await _as_stored(family, _reference(stored, {_SIB}))
            held = await rw.stage_family_small_variant_entries(_ASSEMBLY, family)
        assert held == {"PROBAND", "MOTHER", "FATHER1", _SIB}
        await rw.rewrite_staged_family_small_variants(_ASSEMBLY, family, source=None, replaced={_SIB})

        assert await _stored(family) == expected
        assert all(_SIB not in row["calls.sampleId"] for row in await _entries(family))
        # Its staging partition is gone, and the write ended.
        assert await _rows(f"SELECT 1 FROM {_table('entries_staging')} WHERE family_guid = %(family)s", {"family": family}) == []
        assert (await _version_rows(family))[-1][1] == 1
        await _invariants_hold(family)

    run_closing_stores(_run)


def test_a_per_sample_upload_stores_the_rows_the_reference_model_makes() -> None:
    from backend.app.services import clickhouse_variant_storage as cvs
    from backend.app.services import small_variant_entry_rewrite as rw

    family = str(uuid4())

    async def _run() -> None:
        async with _entries_unmerged():
            await _write_family(family)
            stored = await _entries(family, source="clair3")
            others = await _stored(family)
            expected = await _as_stored(family, _reference(stored, {_SIB}, _uploaded_rows(family)))
            held = await rw.stage_family_small_variant_entries(_ASSEMBLY, family, source="clair3")
        assert held == {"PROBAND", "MOTHER", "FATHER1", _SIB}
        # Two batches, numbered on in file order, as the upload stages them.
        records = _uploaded()
        await cvs.insert_small_variant_records(
            _ASSEMBLY, family, ["P1", "P2"], records[:3], annotation_version="vcf_info", staged_from=0
        )
        await cvs.insert_small_variant_records(
            _ASSEMBLY, family, ["P1", "P2"], records[3:], annotation_version="vcf_info", staged_from=3
        )
        await rw.rewrite_staged_family_small_variants(_ASSEMBLY, family, source="clair3", replaced={_SIB})

        assert sorted(await _stored_source(family, "clair3")) == expected
        # The other callset's rows are as they were.
        glimpse2 = [row for row in others if repr("glimpse2") in row]
        assert sorted(row for row in await _stored(family) if repr("glimpse2") in row) == glimpse2
        await _invariants_hold(family)

    run_closing_stores(_run)


async def _stored_source(family: str, source: str) -> list[tuple[Any, ...]]:
    return [row for row in await _stored(family) if repr(source) in row]


def test_a_rewrite_whose_insert_fails_puts_the_stored_rows_back(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.services import small_variant_entry_rewrite as rw

    family = str(uuid4())
    execute = rw._execute

    async def fail_the_merge(query: str, *args: Any, **kwargs: Any) -> Any:
        if "groupArrayIf" in query:
            raise RuntimeError("ClickHouse went away")
        if query.startswith(f"INSERT INTO {_table('entries')} "):
            # The write-back, after the deletes: merges wait from here until the rows are read.
            await _merges("STOP")
        return await execute(query, *args, **kwargs)

    async def _run() -> None:
        async with _entries_unmerged():
            await _write_family(family)
            before = await _stored(family)
            await rw.stage_family_small_variant_entries(_ASSEMBLY, family)
        try:
            with monkeypatch.context() as patch:
                patch.setattr(rw, "_execute", fail_the_merge)
                with pytest.raises(RuntimeError, match="ClickHouse went away"):
                    await rw.rewrite_staged_family_small_variants(_ASSEMBLY, family, source=None, replaced={_SIB})
            # Exactly as stored, the variant stored twice as two rows.
            restored = await _stored(family)
        finally:
            await _merges("START")

        assert restored == before
        # The write ended, nothing staged.
        assert (await _version_rows(family))[-1][1] == 1
        assert await _rows(f"SELECT 1 FROM {_table('entries_staging')} WHERE family_guid = %(family)s", {"family": family}) == []
        await _invariants_hold(family)

    run_closing_stores(_run)


def test_a_rewrite_whose_rows_cannot_be_put_back_keeps_them_staged(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.services import clickhouse_variant_storage as cvs
    from backend.app.services import small_variant_entry_rewrite as rw

    family = str(uuid4())
    execute = rw._execute

    async def fail_every_insert(query: str, *args: Any, **kwargs: Any) -> Any:
        if query.startswith(f"INSERT INTO {_table('entries')} "):
            raise RuntimeError("ClickHouse went away")
        return await execute(query, *args, **kwargs)

    async def _run() -> None:
        async with _entries_unmerged():
            await _write_family(family)
            stored = await _entries(family)
            await rw.stage_family_small_variant_entries(_ASSEMBLY, family)
        with monkeypatch.context() as patch:
            patch.setattr(rw, "_execute", fail_every_insert)
            with pytest.raises(cvs.SmallVariantsNotRestored) as raised:
                await rw.rewrite_staged_family_small_variants(_ASSEMBLY, family, source=None, replaced={_SIB})
        assert str(raised.value.__cause__) == "ClickHouse went away"
        # The staging partition holds the only copy of the rows; the family reads as being
        # written, so nothing computed from what is left is cached.
        ((staged,),) = await _rows(
            f"SELECT count() FROM {_table('entries_staging')} WHERE family_guid = %(family)s AND staged = 'stored'",
            {"family": family},
        )
        assert staged == len(stored)
        version = await cvs.get_family_small_variant_data_version(_ASSEMBLY, family)
        assert cvs.small_variant_data_version_being_written(version)
        # The family's deletion drops them.
        await cvs.delete_family_small_variants(_ASSEMBLY, family)
        assert await _rows(f"SELECT 1 FROM {_table('entries_staging')} WHERE family_guid = %(family)s", {"family": family}) == []

    run_closing_stores(_run)


def test_a_write_in_steps_marks_the_family_as_being_written_until_it_ends() -> None:
    from backend.app.services import clickhouse_variant_storage as cvs

    family = str(uuid4())
    projects, records = _stored_writes()[0]

    async def _run() -> None:
        await _write_family(family)
        settled = await cvs.get_family_small_variant_data_version(_ASSEMBLY, family)
        cohort = await cvs.get_assembly_small_variant_settled_version(_ASSEMBLY)
        assert not cvs.small_variant_data_version_being_written(settled)
        assert await cvs.get_family_small_variant_data_version(_ASSEMBLY, family) == settled

        await cvs.begin_family_small_variant_write(_ASSEMBLY, family)
        bumps = len(await _version_rows(family))
        first = await cvs.get_family_small_variant_data_version(_ASSEMBLY, family)
        for batch in (records[:3], records[3:]):
            await cvs.insert_small_variant_records(
                _ASSEMBLY, family, projects, [replace(record, start=record.start + 1, variant_id=None) for record in batch],
                annotation_version="vcf_info",
            )
            read = await cvs.get_family_small_variant_data_version(_ASSEMBLY, family)
            # Each read part-way is a value of its own, marked as being written.
            assert cvs.small_variant_data_version_being_written(read) and read != first
        # The batches bumped nothing; the start of the write did not move the cohort's version.
        assert len(await _version_rows(family)) == bumps
        assert await cvs.get_assembly_small_variant_settled_version(_ASSEMBLY) == cohort

        await cvs.refresh_family_small_variant_summaries(_ASSEMBLY, family)
        ended = await cvs.get_family_small_variant_data_version(_ASSEMBLY, family)
        assert not cvs.small_variant_data_version_being_written(ended) and ended != settled
        assert await cvs.get_family_small_variant_data_version(_ASSEMBLY, family) == ended
        assert await cvs.get_assembly_small_variant_settled_version(_ASSEMBLY) != cohort
        assert await cvs.get_family_small_variant_written_version(_ASSEMBLY, family) == ended

    run_closing_stores(_run)
