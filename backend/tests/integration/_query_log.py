"""What a read cost ClickHouse, from ``system.query_log``: the integration tests that bound a
read tag its queries with a label (``log_comment``), then ask what the queries so tagged read."""

from __future__ import annotations

from collections.abc import Awaitable
from typing import TypeVar

_T = TypeVar("_T")


async def measured(label: str, read: Awaitable[_T], *, projections: bool = True) -> _T:
    """``read``'s result, its queries tagged with ``label`` (``log_comment``); with
    ``projections`` off, ClickHouse reads every table without its projections
    (``optimize_use_projections``)."""
    from backend.app.core.clickhouse import get_clickhouse_client

    client = await get_clickhouse_client()
    client.set_client_setting("log_comment", label)
    client.set_client_setting("optimize_use_projections", int(projections))
    try:
        return await read
    finally:
        client.set_client_setting("log_comment", "")
        client.set_client_setting("optimize_use_projections", 1)


async def read_rows(label: str) -> int:
    """The rows the queries tagged ``label`` read."""
    from backend.app.core.clickhouse import execute_clickhouse

    await execute_clickhouse("SYSTEM FLUSH LOGS")
    rows = await execute_clickhouse(
        "SELECT count(), sum(read_rows) FROM system.query_log"
        " WHERE type = 'QueryFinish' AND log_comment = %(label)s",
        {"label": label},
    )
    assert rows and int(rows[0][0]) > 0, f"no query logged for {label}"
    return int(rows[0][1])


async def projections_read(label: str) -> frozenset[str]:
    """The projections (``database.table.projection``) the queries tagged ``label`` read."""
    from backend.app.core.clickhouse import execute_clickhouse

    await execute_clickhouse("SYSTEM FLUSH LOGS")
    rows = await execute_clickhouse(
        "SELECT groupUniqArrayArray(projections) FROM system.query_log"
        " WHERE type = 'QueryFinish' AND log_comment = %(label)s",
        {"label": label},
    )
    return frozenset(str(projection) for projection in rows[0][0])


async def queries_reading(label: str, table: str) -> int:
    """How many of the queries tagged ``label`` read ``table``."""
    from backend.app.core.clickhouse import execute_clickhouse

    await execute_clickhouse("SYSTEM FLUSH LOGS")
    rows = await execute_clickhouse(
        "SELECT count() FROM system.query_log"
        " WHERE type = 'QueryFinish' AND log_comment = %(label)s AND has(tables, %(table)s)",
        {"label": label, "table": table},
    )
    return int(rows[0][0])
