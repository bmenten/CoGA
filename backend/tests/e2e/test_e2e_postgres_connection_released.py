"""A request that waits on ClickHouse holds no Postgres connection meanwhile (E2E, real stores).

A reading request (GET) gives its Postgres connection back to the pool whenever it waits on
something other than its next statement and its transaction holds nothing
(``ReadingRequestSession``, core/postgres.py). So more requests wait on ClickHouse at once than
the pool has connections, and while they wait no connection is checked out: one API process is
not limited to its pool's size of concurrent searches.

The test shrinks the pool to two connections without overflow and fires six family searches at
once over HTTP (an in-process ``httpx.ASGITransport`` client on one event loop). Each ClickHouse
read waits until all six requests are waiting on ClickHouse, or a few seconds when they never
are. With the pool held for a request's whole life only two requests ever reach ClickHouse at
once and the rest queue on the pool; with the connection given back all six do, and the pool
has nothing checked out at that moment. The searches then answer as usual: the small-variant
page reads Postgres again after its ClickHouse reads (the reviews, CoGA's ClinVar release), the
structural-variant page reads Postgres beside a ClickHouse read in one ``gather``.

The family is made through the Family Builder in the e2e project; its IDs are synthetic.
Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``e2e`` job sets it.
"""

from __future__ import annotations

import asyncio
import contextvars
from collections import Counter
from contextlib import suppress
from typing import Any
from uuid import uuid4

import pytest

from backend.tests.e2e._harness import ensure_postgres_schema, run_async

pytestmark = pytest.mark.integration

_POOL_SIZE = 2
_REQUESTS = 6
# How long a ClickHouse read waits for the other requests: only reached when they never all
# wait at once, as when the pool queues them.
_GATE_TIMEOUT_SECONDS = 3.0

# The request a ClickHouse read belongs to: set per HTTP request, copied into its tasks.
_REQUEST: contextvars.ContextVar[object | None] = contextvars.ContextVar("e2e_request", default=None)


def _per_request(app: Any) -> Any:
    async def tagged(scope: dict[str, Any], receive: Any, send: Any) -> None:
        _REQUEST.set(object())
        await app(scope, receive, send)

    return tagged


class _ClickHouseGate:
    """Holds every ClickHouse read until ``expected`` requests wait on ClickHouse at once."""

    def __init__(self, expected: int) -> None:
        self.expected = expected
        self.waiting: Counter[object] = Counter()
        self.peak = 0
        self.checked_out_at_peak: int | None = None
        self.all_waiting = asyncio.Event()

    async def wait(self) -> None:
        from backend.app.core.postgres import get_postgres_engine

        request = _REQUEST.get()
        self.waiting[request] += 1
        try:
            if len(self.waiting) > self.peak:
                self.peak = len(self.waiting)
                if self.peak == self.expected:
                    # The last request gives its connection back once it waits, as the others did.
                    pool = get_postgres_engine().pool
                    for _ in range(100):
                        if not pool.checkedout():  # type: ignore[attr-defined]
                            break
                        await asyncio.sleep(0.01)
                    self.checked_out_at_peak = pool.checkedout()  # type: ignore[attr-defined]
                    self.all_waiting.set()
            with suppress(TimeoutError):
                await asyncio.wait_for(self.all_waiting.wait(), _GATE_TIMEOUT_SECONDS)
        finally:
            self.waiting[request] -= 1
            if not self.waiting[request]:
                del self.waiting[request]


class _GatedClient:
    def __init__(self, client: Any, gate: _ClickHouseGate) -> None:
        self._client = client
        self._gate = gate

    async def query(self, *args: Any, **kwargs: Any) -> Any:
        await self._gate.wait()
        return await self._client.query(*args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)


async def _exercise(monkeypatch: pytest.MonkeyPatch, path: str) -> dict[str, Any]:
    from httpx import ASGITransport, AsyncClient

    from backend.app.core import clickhouse
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.main import app
    from backend.tests.e2e import _harness

    await ensure_postgres_schema()
    async with get_postgres_sessionmaker()() as session:
        _admin, project_id, _assembly_id = await _harness.ensure_e2e_project(session)

    family_id = f"POOL_{uuid4().hex[:8].upper()}"
    transport = ASGITransport(app=_per_request(app), raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://e2e") as client:
        client.headers["Authorization"] = f"Bearer {await _harness.login_admin_token(client)}"
        created = await client.post(
            "/api/ped/manual",
            json={
                "family_id": family_id,
                "project_id": project_id,
                "members": [
                    {"sample_id": f"{family_id}_MOTHER", "sex": "female"},
                    {
                        "sample_id": f"{family_id}_PROBAND",
                        "sex": "female",
                        "is_proband": True,
                        "mother_id": f"{family_id}_MOTHER",
                    },
                ],
            },
        )
        assert created.status_code in (200, 201), created.text

        gate = _ClickHouseGate(_REQUESTS)
        real_client = clickhouse.get_clickhouse_client

        async def gated_client() -> Any:
            return _GatedClient(await real_client(), gate)

        monkeypatch.setattr(clickhouse, "get_clickhouse_client", gated_client)
        answers = await asyncio.gather(
            *(client.get(f"/api/families/{family_id}/{path}") for _ in range(_REQUESTS))
        )
        monkeypatch.setattr(clickhouse, "get_clickhouse_client", real_client)

    return {
        "statuses": [answer.status_code for answer in answers],
        "bodies": {answer.text for answer in answers if answer.status_code != 200},
        "peak": gate.peak,
        "checked_out_at_peak": gate.checked_out_at_peak,
    }


@pytest.mark.parametrize("path", ["small-variants", "structural-variants"])
def test_more_searches_wait_on_clickhouse_than_the_pool_has_connections(
    monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    from backend.app.core.config import settings

    monkeypatch.setattr(settings, "postgres_pool_size", _POOL_SIZE)
    monkeypatch.setattr(settings, "postgres_max_overflow", 0)
    # Long enough that the pool queues a request rather than refusing it, as before the fix.
    monkeypatch.setattr(settings, "postgres_pool_timeout", 120)

    out = run_async(lambda: _exercise(monkeypatch, path))

    # Every request waited on ClickHouse at once, three times the pool's connections, none of
    # them held a connection meanwhile, and each answered.
    assert (out["peak"], out["checked_out_at_peak"], out["statuses"]) == (_REQUESTS, 0, [200] * _REQUESTS), out[
        "bodies"
    ]
