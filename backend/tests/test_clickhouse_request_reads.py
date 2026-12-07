"""The ClickHouse reads of a GET request stop when its client goes away, writes never do, and
a transient error's retry swaps the shared client without disturbing the statements running
on it (core/clickhouse.py, middleware/client_disconnect.py)."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from backend.app.core import clickhouse
from backend.app.main import app as coga_app
from backend.app.middleware.client_disconnect import ClientDisconnectMiddleware


class _QueryResult:
    def __init__(self, rows: list[tuple[object, ...]]) -> None:
        self.result_rows = rows


class _Client:
    """Reads wait on ``release`` (a read killed by its query_id fails, as ClickHouse answers
    a killed query); commands and inserts answer at once."""

    def __init__(self) -> None:
        self.release = asyncio.Event()
        self.read_settings: list[dict[str, Any] | None] = []
        self.commands: list[tuple[str, Any]] = []
        self.killed: set[str] = set()
        self.closed = False
        self.reading = asyncio.Event()

    async def query(self, query: str, parameters=None, settings=None):
        self.read_settings.append(settings)
        self.reading.set()
        query_id = (settings or {}).get("query_id")
        while not self.release.is_set():
            if query_id in self.killed:
                raise RuntimeError("Code: 394. DB::Exception: Query was cancelled. (QUERY_WAS_CANCELLED)")
            await asyncio.sleep(0)
        return _QueryResult([(query,)])

    async def command(self, query: str, parameters=None):
        self.commands.append((query, parameters))
        if query.startswith("KILL QUERY"):
            self.killed.add(parameters["query_id"])
        return "ok"

    async def insert(self, **_kwargs):
        return "inserted"

    async def close(self) -> None:
        self.closed = True


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> _Client:
    fake = _Client()
    monkeypatch.setattr(clickhouse, "_async_client", fake)
    return fake


async def _until(condition) -> None:
    for _ in range(1000):
        if condition():
            return
        await asyncio.sleep(0)
    raise AssertionError("condition never held")


@pytest.mark.asyncio
async def test_a_read_outside_a_request_is_sent_without_a_query_id(client: _Client) -> None:
    client.release.set()
    await clickhouse.execute_clickhouse("SELECT 1")
    assert client.read_settings == [None]


@pytest.mark.asyncio
async def test_the_client_leaving_kills_the_running_read_and_refuses_the_next(client: _Client) -> None:
    with clickhouse.request_reads() as reads:
        read = asyncio.ensure_future(clickhouse.execute_clickhouse("SELECT {x:UInt8}", {"x": 1}))
        await client.reading.wait()
        query_id = client.read_settings[0]["query_id"]

        await reads.client_left()

        with pytest.raises(clickhouse.ClientGone):
            await read
        assert client.commands == [(clickhouse._KILL_READ, {"query_id": query_id})]
        # A read the request would still start is not sent.
        with pytest.raises(clickhouse.ClientGone):
            await clickhouse.execute_clickhouse("SELECT 2")
    assert len(client.read_settings) == 1


@pytest.mark.asyncio
async def test_a_request_that_wrote_is_never_stopped(client: _Client) -> None:
    with clickhouse.request_reads() as reads:
        await clickhouse.execute_clickhouse("INSERT INTO t (a) VALUES", [(1,)])
        read = asyncio.ensure_future(clickhouse.execute_clickhouse("SELECT 1"))
        await client.reading.wait()

        await reads.client_left()
        client.release.set()

        assert await read == [("SELECT 1",)]
    assert client.read_settings == [None]
    assert client.commands == []


@pytest.mark.asyncio
async def test_a_statement_that_writes_settles_the_request(client: _Client) -> None:
    with clickhouse.request_reads() as reads:
        await clickhouse.execute_clickhouse("ALTER TABLE t DELETE WHERE a = {a:UInt8}", {"a": 1})
        await reads.client_left()
        client.release.set()
        assert await clickhouse.execute_clickhouse("SELECT 1") == [("SELECT 1",)]
    assert client.read_settings == [None]


@pytest.mark.asyncio
async def test_a_computation_detached_from_its_request_runs_on(client: _Client) -> None:
    async def shared() -> Any:
        clickhouse.detach_from_request()
        return await clickhouse.execute_clickhouse("SELECT 1")

    with clickhouse.request_reads() as reads:
        computation = asyncio.ensure_future(shared())
        await client.reading.wait()
        await reads.client_left()
        client.release.set()
        assert await computation == [("SELECT 1",)]
    assert client.commands == []


@pytest.mark.asyncio
async def test_a_kill_that_fails_is_logged_by_its_kind_and_never_raised(
    client: _Client, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def refuse(query: str, parameters=None):
        raise RuntimeError(f"refused {parameters}")

    monkeypatch.setattr(client, "command", refuse)
    caplog.set_level(logging.WARNING, logger=clickhouse.logger.name)
    with clickhouse.request_reads() as reads:
        read = asyncio.ensure_future(clickhouse.execute_clickhouse("SELECT 1"))
        await client.reading.wait()
        await reads.client_left()
        client.release.set()
        # The kill did not reach ClickHouse: the read answers; the next is not sent.
        assert await read == [("SELECT 1",)]
        with pytest.raises(clickhouse.ClientGone):
            await clickhouse.execute_clickhouse("SELECT 2")
    assert [record.getMessage() for record in caplog.records] == [
        "Could not stop a ClickHouse read whose client went away: RuntimeError"
    ]


@pytest.mark.asyncio
async def test_a_retry_swaps_the_client_and_closes_the_old_one_after_its_statements(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old = _Client()
    new = _Client()
    new.release.set()

    async def failing_query(query: str, parameters=None, settings=None):
        raise RuntimeError("Network Error: Server disconnected")

    monkeypatch.setattr(clickhouse, "_async_client", old)
    monkeypatch.setattr(clickhouse, "_create_clickhouse_client", lambda: _created(new))
    monkeypatch.setattr(clickhouse, "_client_lock", None)

    running = asyncio.ensure_future(clickhouse.execute_clickhouse("SELECT 'running'"))
    await old.reading.wait()
    monkeypatch.setattr(old, "query", failing_query)

    # The failing read is retried on a new client at once, without waiting for the read
    # still running on the old one, which is neither closed nor broken meanwhile.
    assert await clickhouse.execute_clickhouse("SELECT 'retried'") == [("SELECT 'retried'",)]
    assert clickhouse._async_client is new
    assert not old.closed and not running.done()

    old.release.set()
    assert await running == [("SELECT 'running'",)]
    await _until(lambda: old.closed)
    assert not new.closed


async def _created(client: _Client) -> _Client:
    return client


@pytest.mark.asyncio
async def test_closing_waits_for_the_retired_clients_being_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    current = _Client()
    retired = _Client()
    monkeypatch.setattr(clickhouse, "_async_client", current)
    clickhouse._retire_client(retired)
    await clickhouse.close_clickhouse_client()
    assert current.closed and retired.closed


# --- The middleware --------------------------------------------------------------------


def _scope(method: str) -> dict[str, Any]:
    return {"type": "http", "method": method, "path": "/", "headers": []}


@pytest.mark.asyncio
async def test_a_get_whose_client_leaves_before_its_answer_has_its_reads_stopped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    left: list[bool] = []
    disconnect = asyncio.Event()

    async def client_left(self) -> None:
        left.append(True)

    monkeypatch.setattr(clickhouse.RequestReads, "client_left", client_left)
    incoming = [{"type": "http.request", "body": b"", "more_body": False}]

    async def receive() -> dict[str, Any]:
        if incoming:
            return incoming.pop()
        await disconnect.wait()
        return {"type": "http.disconnect"}

    received: list[dict[str, Any]] = []

    async def endpoint(scope, app_receive, send) -> None:
        received.append(await app_receive())
        disconnect.set()
        received.append(await app_receive())
        received.append(await app_receive())

    async def send(message) -> None:
        raise AssertionError("nothing is answered")

    await ClientDisconnectMiddleware(endpoint)(_scope("GET"), receive, send)

    assert left == [True]
    assert [message["type"] for message in received] == ["http.request", "http.disconnect", "http.disconnect"]


@pytest.mark.asyncio
async def test_a_get_that_has_answered_is_not_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    killed: list[str] = []

    async def kill(query_id: str) -> None:
        killed.append(query_id)

    monkeypatch.setattr(clickhouse, "_kill_read", kill)
    answered = asyncio.Event()
    reads_seen: list[clickhouse.RequestReads] = []

    async def receive() -> dict[str, Any]:
        # uvicorn answers a disconnect once the response is complete.
        await answered.wait()
        return {"type": "http.disconnect"}

    async def endpoint(scope, app_receive, send) -> None:
        reads_seen.append(clickhouse._request_reads.get())
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})
        answered.set()
        # A background task that reads after the answer.
        with reads_seen[0].read() as read_settings:
            assert read_settings is None
            await asyncio.sleep(0.01)

    async def send(message) -> None:
        return None

    await ClientDisconnectMiddleware(endpoint)(_scope("GET"), receive, send)
    assert killed == []
    assert clickhouse._request_reads.get() is clickhouse._NOT_STOPPED


@pytest.mark.asyncio
async def test_a_request_that_is_not_a_get_is_passed_through() -> None:
    seen: list[Any] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"x", "more_body": False}

    async def endpoint(scope, app_receive, send) -> None:
        seen.append((app_receive is receive, clickhouse._request_reads.get()))

    await ClientDisconnectMiddleware(endpoint)(_scope("POST"), receive, receive)
    assert seen == [(True, clickhouse._NOT_STOPPED)]


def test_coga_answers_a_request_whose_client_has_gone_499_through_its_middleware() -> None:
    assert any(middleware.cls is ClientDisconnectMiddleware for middleware in coga_app.user_middleware)
    probe = FastAPI()
    probe.add_exception_handler(clickhouse.ClientGone, coga_app.exception_handlers[clickhouse.ClientGone])

    @probe.get("/gone")
    async def gone() -> None:
        raise clickhouse.ClientGone

    assert TestClient(probe).get("/gone").status_code == 499
