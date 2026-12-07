"""A search nobody waits for stops in ClickHouse; a write never does; a retry leaves the other
statements alone — real ClickHouse behind a real uvicorn server.

A GET whose client goes away has its running ClickHouse read killed (``KILL QUERY`` by its
query_id) while an unrelated read beside it answers; a GET that writes runs its write, and
the read after it, to their end although its client has gone; and the retry of a statement
that met a transient error swaps the shared client without failing a read still running on
the old one (core/clickhouse.py, middleware/client_disconnect.py).

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import asyncio
import socket
from typing import Any

from fastapi import FastAPI, Request
import httpx
import pytest
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response
import uvicorn

pytestmark = pytest.mark.integration

# Runs for minutes unless it is killed.
_HEAVY_READ = "SELECT count() FROM numbers_mt(1000000000000) WHERE sipHash64(number) % 7 = {residue:UInt8}"
_PROBE_TABLE = "coga.client_gone_probe"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def _running_reads() -> list[tuple[str, str]]:
    from backend.app.core.clickhouse import execute_clickhouse

    return await execute_clickhouse(
        "SELECT query_id, query FROM system.processes WHERE query_id LIKE 'coga-read-%'"
    )


async def _until(condition, *, seconds: float = 10.0) -> None:
    for _ in range(int(seconds / 0.1)):
        if await condition():
            return
        await asyncio.sleep(0.1)
    raise AssertionError("condition never held")


def _probe_app(statuses: list[int], finished: list[str]) -> FastAPI:
    from backend.app.core.clickhouse import ClientGone, execute_clickhouse
    from backend.app.main import app as coga_app
    from backend.app.middleware.client_disconnect import ClientDisconnectMiddleware

    app = FastAPI()

    @app.get("/heavy")
    async def heavy() -> Any:
        return await execute_clickhouse(_HEAVY_READ, {"residue": 3})

    @app.get("/light")
    async def light() -> Any:
        return await execute_clickhouse("SELECT sleep(2)")

    @app.get("/write")
    async def write() -> Any:
        await execute_clickhouse(
            f"INSERT INTO {_PROBE_TABLE} SELECT number FROM numbers(3) WHERE sleepEachRow(1) = 0",
            retry=False,
        )
        rows = await execute_clickhouse(f"SELECT count() FROM {_PROBE_TABLE} WHERE sleep(1) = 0")
        finished.append("write")
        return rows

    async def record_status(request: Request, call_next) -> Response:
        # As the request logging does: the status the request's audit row records.
        response = await call_next(request)
        statuses.append(response.status_code)
        return response

    app.add_exception_handler(ClientGone, coga_app.exception_handlers[ClientGone])
    app.add_middleware(BaseHTTPMiddleware, dispatch=record_status)
    app.add_middleware(ClientDisconnectMiddleware)
    return app


async def _serving(app: FastAPI) -> tuple[uvicorn.Server, asyncio.Task[None], str]:
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, lifespan="off", log_level="warning"))
    task = asyncio.ensure_future(server.serve())
    while not server.started:
        await asyncio.sleep(0.05)
    return server, task, f"http://127.0.0.1:{port}"


async def _abandon(http: httpx.AsyncClient, url: str, started) -> None:
    """Send a GET and go away once ``started`` holds: the connection is closed unanswered."""
    request = asyncio.ensure_future(http.get(url))
    await _until(started)
    request.cancel()
    with pytest.raises(asyncio.CancelledError):
        await request


def test_an_abandoned_search_stops_in_clickhouse_and_a_write_runs_to_its_end() -> None:
    from backend.app.core.clickhouse import close_clickhouse_client, execute_clickhouse

    statuses: list[int] = []
    finished: list[str] = []

    async def _run() -> None:
        await execute_clickhouse(f"DROP TABLE IF EXISTS {_PROBE_TABLE}")
        await execute_clickhouse(f"CREATE TABLE {_PROBE_TABLE} (n UInt64) ENGINE = MergeTree ORDER BY n")
        server, serving, base = await _serving(_probe_app(statuses, finished))
        try:
            async with httpx.AsyncClient(base_url=base, timeout=30) as http:
                light = asyncio.ensure_future(http.get("/light"))

                async def heavy_running() -> bool:
                    return any("numbers_mt" in query for _, query in await _running_reads())

                await _abandon(http, "/heavy", heavy_running)
                await _until(lambda: _not(heavy_running))
                # The unrelated read beside it answers.
                assert (await light).status_code == 200
                await _until(lambda: _true(statuses.count(499) == 1))

                # A GET that writes: its client goes while the insert runs.
                async def inserting() -> bool:
                    rows = await execute_clickhouse(
                        "SELECT count() FROM system.processes WHERE query LIKE 'INSERT INTO coga.client_gone_probe%'"
                    )
                    return rows[0][0] > 0

                await _abandon(http, "/write", inserting)
                await _until(lambda: _true(finished == ["write"]))
                assert await execute_clickhouse(f"SELECT count() FROM {_PROBE_TABLE}") == [(3,)]
                assert sorted(statuses) == [200, 200, 499]
        finally:
            server.should_exit = True
            await serving
            await execute_clickhouse(f"DROP TABLE IF EXISTS {_PROBE_TABLE}")
            await close_clickhouse_client()

    asyncio.run(_run())


async def _not(condition) -> bool:
    return not await condition()


async def _true(value: bool) -> bool:
    return value


def test_a_retry_after_a_transient_error_does_not_fail_a_read_running_beside_it() -> None:
    from clickhouse_connect.driver.exceptions import OperationalError

    from backend.app.core import clickhouse

    async def _run() -> None:
        try:
            old = await clickhouse.get_clickhouse_client()
            running = asyncio.ensure_future(clickhouse.execute_clickhouse("SELECT sleep(2), 'running'"))
            await _until(lambda: _true(id(old) in clickhouse._statements_running))
            await asyncio.sleep(0.3)

            real_query = old.query

            async def disconnected_once(query: str, parameters=None, settings=None) -> Any:
                if "'retried'" in query:
                    raise OperationalError("Network Error: Server disconnected")
                return await real_query(query, parameters=parameters, settings=settings)

            old.query = disconnected_once
            assert await clickhouse.execute_clickhouse("SELECT 'retried'") == [("retried",)]
            assert clickhouse._async_client is not old
            assert not running.done()

            assert await running == [(0, "running")]
            await _until(lambda: _true(id(old) not in clickhouse._retired_clients and not clickhouse._closing_clients))
            # The old client is closed now that its last read has ended.
            with pytest.raises(Exception):
                await real_query("SELECT 1")
        finally:
            await clickhouse.close_clickhouse_client()

    asyncio.run(_run())
