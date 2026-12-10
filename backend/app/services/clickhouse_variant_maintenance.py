"""ClickHouse variant storage inspection, integrity checks, gene-index rebuild, and optimization."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from ..core.clickhouse import execute_clickhouse_statement as _execute
from ..core.config import settings
from .clickhouse_variant_ddl import ensure_clickhouse_variant_tables
from .clickhouse_variant_ids import (
    _expected_clickhouse_variant_tables,
    _require_clickhouse_identifier,
    _small_table_name,
)

logger = logging.getLogger(__name__)


async def list_clickhouse_variant_assemblies() -> list[str]:
    rows = await _execute(
        """
        SELECT name
        FROM system.tables
        WHERE database = %(database)s
          AND (name LIKE %(small_pattern)s OR name LIKE %(structural_pattern)s)
        """,
        {
            "database": settings.clickhouse_database,
            "small_pattern": "%/SNV_INDEL/%",
            "structural_pattern": "%/SV/%",
        },
    )
    assemblies = {
        table_name.split("/", 1)[0]
        for (table_name,) in rows
        if isinstance(table_name, str) and "/" in table_name
    }
    return sorted(assemblies)


async def get_clickhouse_variant_storage_status(assembly_name: str) -> dict[str, Any]:
    dataset = _require_clickhouse_identifier(assembly_name)
    expected_tables = _expected_clickhouse_variant_tables(dataset)
    table_names = tuple(table_name for _variant_type, _kind, table_name in expected_tables)
    params = {
        "database": settings.clickhouse_database,
        "table_names": table_names,
    }
    table_rows, part_rows, mutation_rows = await asyncio.gather(
        _execute(
            """
            SELECT name, engine
            FROM system.tables
            WHERE database = %(database)s
              AND name IN %(table_names)s
            """,
            params,
        ),
        _execute(
            """
            SELECT table, sum(rows) AS row_count, sum(bytes_on_disk) AS bytes_on_disk
            FROM system.parts
            WHERE active
              AND database = %(database)s
              AND table IN %(table_names)s
            GROUP BY table
            """,
            params,
        ),
        _execute(
            """
            SELECT table, countIf(NOT is_done) AS pending_mutations
            FROM system.mutations
            WHERE database = %(database)s
              AND table IN %(table_names)s
            GROUP BY table
            """,
            params,
        ),
    )

    table_engines = {str(name): str(engine) for name, engine in table_rows}
    table_metrics = {
        str(name): {
            "row_count": int(row_count or 0),
            "bytes_on_disk": int(bytes_on_disk or 0),
        }
        for name, row_count, bytes_on_disk in part_rows
    }
    table_mutations = {
        str(name): int(pending_mutations or 0) for name, pending_mutations in mutation_rows
    }

    tables: list[dict[str, Any]] = []
    missing_tables: list[str] = []
    total_rows = 0
    total_bytes_on_disk = 0
    pending_mutations = 0
    small_variant_rows = 0
    structural_variant_rows = 0

    for variant_type, kind, table_name in expected_tables:
        exists = table_name in table_engines
        metrics = table_metrics.get(table_name, {})
        row_count = int(metrics.get("row_count") or 0)
        bytes_on_disk = int(metrics.get("bytes_on_disk") or 0)
        table_pending_mutations = int(table_mutations.get(table_name) or 0)
        if not exists:
            missing_tables.append(table_name)
        total_rows += row_count
        total_bytes_on_disk += bytes_on_disk
        pending_mutations += table_pending_mutations
        if table_name == f"{dataset}/SNV_INDEL/entries":
            small_variant_rows = row_count
        elif table_name == f"{dataset}/SV/entries":
            structural_variant_rows = row_count
        tables.append(
            {
                "name": table_name,
                "variant_type": variant_type,
                "kind": kind,
                "exists": exists,
                "engine": table_engines.get(table_name),
                "row_count": row_count,
                "bytes_on_disk": bytes_on_disk,
                "pending_mutations": table_pending_mutations,
            }
        )

    health = "missing"
    if not missing_tables:
        health = "mutating" if pending_mutations else "ready"

    return {
        "assembly_name": dataset,
        "health": health,
        "expected_table_count": len(expected_tables),
        "existing_table_count": len(expected_tables) - len(missing_tables),
        "missing_tables": missing_tables,
        "pending_mutations": pending_mutations,
        "total_rows": total_rows,
        "total_bytes_on_disk": total_bytes_on_disk,
        "small_variant_rows": small_variant_rows,
        "structural_variant_rows": structural_variant_rows,
        "tables": tables,
    }


async def ensure_clickhouse_variant_storage_ready(assembly_name: str) -> dict[str, Any]:
    await ensure_clickhouse_variant_tables(assembly_name)
    return await get_clickhouse_variant_storage_status(assembly_name)


# A non-empty term on at least one of the gene_symbols / gene_ids arrays makes a
# key "gene-bearing" — i.e. it contributes at least one row to gene_index. Used
# both to rebuild the index and to detect drift between it and annotation_index.
_GENE_BEARING_KEY_PREDICATE = (
    "arrayExists(term -> length(term) > 0, "
    "arrayMap(t -> lowerUTF8(t), arrayConcat(gene_symbols, gene_ids)))"
)


async def _gene_bearing_annotation_key_count(annotation_index_table: str) -> int:
    rows = await _execute(
        f"SELECT uniqExact(key) FROM {annotation_index_table} WHERE {_GENE_BEARING_KEY_PREDICATE}"
    )
    return int(rows[0][0]) if rows and rows[0] else 0


async def _distinct_key_count(table: str) -> int:
    rows = await _execute(f"SELECT uniqExact(key) FROM {table}")
    return int(rows[0][0]) if rows and rows[0] else 0


# CHECK TABLE, as the ClickHouse client hands its result back. clickhouse-connect runs
# CHECK as a command and splits the tab-separated body on tabs only. A part-by-part result
# (check_query_single_value_result = 0) therefore arrives as ONE flattened row, each next
# part starting with the newline left in front of its path, and a table without active
# parts as a single empty value. Read row by row, a table would be judged on its first part
# alone, and a table without parts would raise IndexError. The helpers below read every shape.
_CHECK_PASSED = {"1": True, "true": True, "0": False, "false": False}
_TSV_ESCAPES = {"\\": "\\", "t": "\t", "n": "\n", "r": "\r", "0": "\0", "'": "'", "b": "\b", "f": "\f"}


def _tsv_unescape(value: str) -> str:
    out: list[str] = []
    chars = iter(value)
    for char in chars:
        if char == "\\":
            escaped = next(chars, "")
            out.append(_TSV_ESCAPES.get(escaped, "\\" + escaped))
        else:
            out.append(char)
    return "".join(out)


def _read_check_verdict(rows: Any) -> bool | None:
    """The single value of ``CHECK TABLE … check_query_single_value_result = 1``: the
    server's verdict on the whole table, every active part. None when it cannot be read."""
    try:
        (row,) = list(rows or [])
        (value,) = list(row)
    except (TypeError, ValueError):
        return None
    return _CHECK_PASSED.get(str(value).strip().lower())


def _read_check_parts(rows: Any) -> list[tuple[str, bool, str]] | None:
    """The part-by-part result of ``CHECK TABLE … check_query_single_value_result = 0``:
    one ``(part_path, passed, message)`` per active part, whatever row shape the client
    returned (rows of three fields, or the one flattened row); ``[]`` for a table without
    active parts. None when the output is not that result.

    Tab-separated values escape tabs and newlines, so re-joining the fields on tabs and
    the rows on newlines restores the text the server sent.
    """
    try:
        text = "\n".join(
            "\t".join("" if field is None else str(field) for field in row) for row in rows or []
        )
    except TypeError:
        return None
    parts: list[tuple[str, bool, str]] = []
    for line in text.split("\n"):
        if not line:
            continue
        fields = line.split("\t")
        passed = _CHECK_PASSED.get(fields[1].strip().lower()) if len(fields) == 3 else None
        if passed is None or not fields[0]:
            return None
        parts.append((fields[0], passed, _tsv_unescape(fields[2])))
    return parts


def _maintenance_query_settings() -> dict[str, int]:
    """Extended execution timeout for non-interactive ClickHouse maintenance queries."""
    return {"max_execution_time": int(settings.clickhouse_snapshot_timeout_seconds)}


async def _check_table_parts(qualified_table: str) -> list[tuple[str, bool, str]] | None:
    """Every active part of a table with its CHECK TABLE result (see _read_check_parts)."""
    return _read_check_parts(
        await _execute(
            f"CHECK TABLE {qualified_table} SETTINGS check_query_single_value_result = 0",
            retry=False,
            query_settings=_maintenance_query_settings(),
        )
    )


async def _check_table(qualified_table: str) -> dict[str, Any]:
    """CHECK TABLE one table: ``passed``, ``failed_parts`` and ``messages``.

    The verdict is the server's own for the whole table (one value, whatever the number
    of parts), so it never rests on how a list was read. Only a table that did not pass
    is checked part by part, to name its failed parts. A result that cannot be read never
    passes: it is reported as not passed, with the reason.
    """
    verdict = _read_check_verdict(
        await _execute(
            f"CHECK TABLE {qualified_table} SETTINGS check_query_single_value_result = 1",
            retry=False,
            query_settings=_maintenance_query_settings(),
        )
    )
    if verdict is True:
        return {"passed": True, "failed_parts": 0, "messages": []}
    parts = await _check_table_parts(qualified_table)
    if verdict is None and parts and all(passed for _path, passed, _message in parts):
        # The verdict could not be read, but every part was, and every part passed.
        return {"passed": True, "failed_parts": 0, "messages": []}
    failed = [
        f"{path}: {message or '(no message)'}" for path, passed, message in parts or [] if not passed
    ]
    if verdict is None:
        messages = failed or ["CHECK TABLE returned a result that could not be read."]
    else:
        messages = failed or [
            "CHECK TABLE failed the table, and its failed parts could not be listed."
        ]
    return {
        "passed": False,
        # A failing verdict means at least one part failed, listed or not.
        "failed_parts": max(len(failed), 1 if verdict is False else 0),
        "messages": messages,
    }


async def rebuild_small_variant_gene_index(assembly_name: str) -> dict[str, Any]:
    dataset = _require_clickhouse_identifier(assembly_name)
    await ensure_clickhouse_variant_tables(dataset)
    gene_index_table = _small_table_name(dataset, "variants/gene_index")
    rebuild_table = _small_table_name(dataset, "variants/gene_index_rebuild")
    annotation_index_table = _small_table_name(dataset, "variants/annotation_index")

    # Build into a shadow table and atomically swap it in, so gene/panel queries
    # never observe an empty gene_index during the rebuild (the window a plain
    # TRUNCATE + INSERT leaves open). The swap relies on the Atomic database
    # engine's EXCHANGE TABLES.
    await _execute(f"DROP TABLE IF EXISTS {rebuild_table} SYNC")
    await _execute(f"CREATE TABLE {rebuild_table} AS {gene_index_table}")
    try:
        await _execute(
            f"""
            INSERT INTO {rebuild_table} (
                key, variantId, annotation_version, annotationSetHash,
                gene_term, chrom, pos, ref, alt
            )
            SELECT DISTINCT
                key, variantId, annotation_version, annotationSetHash,
                gene_term, chrom, pos, ref, alt
            FROM {annotation_index_table}
            ARRAY JOIN arrayDistinct(
                arrayFilter(
                    term -> length(term) > 0,
                    arrayMap(term -> lowerUTF8(term), arrayConcat(gene_symbols, gene_ids))
                )
            ) AS gene_term
            """,
            retry=False,
            query_settings=_maintenance_query_settings(),
        )
        # Never swap a bad index over good data: the shadow must pass its part
        # checks, every part of it, and cover exactly the gene-bearing keys of
        # annotation_index.
        shadow_check = await _check_table(rebuild_table)
        if not shadow_check["passed"]:
            raise RuntimeError(
                f"gene_index rebuild produced {shadow_check['failed_parts']} corrupt part(s) "
                f"({'; '.join(shadow_check['messages'])}); not swapping"
            )
        rebuilt_keys = await _distinct_key_count(rebuild_table)
        source_keys = await _gene_bearing_annotation_key_count(annotation_index_table)
        if rebuilt_keys != source_keys:
            raise RuntimeError(
                "gene_index rebuild key mismatch: "
                f"{rebuilt_keys} rebuilt vs {source_keys} gene-bearing annotation keys; not swapping"
            )
        await _execute(f"EXCHANGE TABLES {gene_index_table} AND {rebuild_table}")
    finally:
        # After a successful swap this holds the old index; after a failure it
        # holds the rejected rebuild. Either way it is safe to drop.
        await _execute(f"DROP TABLE IF EXISTS {rebuild_table} SYNC")
    return await get_clickhouse_variant_storage_status(dataset)


async def check_clickhouse_variant_integrity(assembly_name: str) -> dict[str, Any]:
    """Detect ClickHouse corruption before it surfaces as query 500s.

    Runs three guards over an assembly's variant tables:
      * ``CHECK TABLE`` on each read-path table to find corrupt active parts
        (e.g. the UNKNOWN_CODEC / CHECKSUM_DOESNT_MATCH failures that only break
        gene/panel queries), every part judged, a table without parts passing
        (``_check_table``);
      * a scan of ``system.detached_parts`` for ``broken-on-start`` parts, which
        signal storage-volume damage even when the live read path looks intact;
      * a key-count comparison between ``gene_index`` and the gene-bearing keys of
        ``annotation_index`` it is derived from, to catch a stale/partial index.
    """
    dataset = _require_clickhouse_identifier(assembly_name)
    expected = _expected_clickhouse_variant_tables(dataset)
    data_tables = [name for _variant_type, kind, name in expected if kind == "table"]
    params = {
        "database": settings.clickhouse_database,
        "table_names": tuple(data_tables),
    }

    existing_rows = await _execute(
        """
        SELECT name FROM system.tables
        WHERE database = %(database)s AND name IN %(table_names)s
        """,
        params,
    )
    existing = {str(name) for (name,) in existing_rows}

    table_checks: list[dict[str, Any]] = []
    corrupt = False
    for name in data_tables:
        if name not in existing:
            table_checks.append(
                {"name": name, "exists": False, "passed": None, "failed_parts": 0, "messages": []}
            )
            continue
        # Every active part is judged; a table without parts passes (nothing to check).
        checked = await _check_table(f"{settings.clickhouse_database}.`{name}`")
        if not checked["passed"]:
            corrupt = True
        table_checks.append(
            {
                "name": name,
                "exists": True,
                "passed": checked["passed"],
                "failed_parts": checked["failed_parts"],
                "messages": checked["messages"][:5],
            }
        )

    detached_rows = await _execute(
        """
        SELECT table, reason, count() AS broken_parts
        FROM system.detached_parts
        WHERE database = %(database)s AND table IN %(table_names)s AND reason != ''
        GROUP BY table, reason
        ORDER BY table, reason
        """,
        params,
    )
    detached_broken_parts: list[dict[str, Any]] = [
        {"table": str(table), "reason": str(reason), "count": int(count or 0)}
        for table, reason, count in detached_rows
    ]

    consistency = await _gene_index_consistency(dataset, existing)

    existing_data_tables = [name for name in data_tables if name in existing]
    notes: list[str] = []
    if not existing_data_tables:
        status = "missing"
        notes.append("No variant tables exist for this assembly.")
    elif corrupt:
        status = "corrupt"
        notes.append("One or more active parts failed CHECK TABLE — rebuild or restore affected tables.")
    elif detached_broken_parts or (consistency["checked"] and not consistency["consistent"]):
        status = "degraded"
        if detached_broken_parts:
            total = sum(item["count"] for item in detached_broken_parts)
            notes.append(
                f"{total} detached broken part(s) found — investigate storage-volume health."
            )
        if consistency["checked"] and not consistency["consistent"]:
            notes.append(
                "gene_index keys differ from annotation_index — rebuild the small-variant gene index."
            )
    else:
        status = "ok"

    return {
        "assembly_name": dataset,
        "status": status,
        "table_checks": table_checks,
        "detached_broken_parts": detached_broken_parts,
        "gene_index_consistency": consistency,
        "notes": notes,
    }


async def _gene_index_consistency(dataset: str, existing: set[str]) -> dict[str, Any]:
    gene_index = f"{dataset}/SNV_INDEL/variants/gene_index"
    annotation_index = f"{dataset}/SNV_INDEL/variants/annotation_index"
    if gene_index not in existing or annotation_index not in existing:
        return {
            "checked": False,
            "gene_index_keys": 0,
            "annotation_index_gene_keys": 0,
            "consistent": True,
            "drift": 0,
        }
    gene_index_keys, annotation_keys = await asyncio.gather(
        _distinct_key_count(_small_table_name(dataset, "variants/gene_index")),
        _gene_bearing_annotation_key_count(
            _small_table_name(dataset, "variants/annotation_index")
        ),
    )
    return {
        "checked": True,
        "gene_index_keys": gene_index_keys,
        "annotation_index_gene_keys": annotation_keys,
        "consistent": gene_index_keys == annotation_keys,
        "drift": gene_index_keys - annotation_keys,
    }


async def optimize_clickhouse_variant_tables(
    assembly_name: str,
    *,
    final: bool = False,
) -> dict[str, Any]:
    dataset = _require_clickhouse_identifier(assembly_name)
    await ensure_clickhouse_variant_tables(dataset)
    optimize_targets = [
        table_name
        for _variant_type, kind, table_name in _expected_clickhouse_variant_tables(dataset)
        if kind == "table"
    ]
    for table_name in optimize_targets:
        query = f"OPTIMIZE TABLE {settings.clickhouse_database}.`{table_name}`"
        if final:
            query += " FINAL"
        await _execute(query, retry=False, query_settings=_maintenance_query_settings())
    return await get_clickhouse_variant_storage_status(dataset)
