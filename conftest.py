import os
from pathlib import Path
import sys

import pytest

os.environ.setdefault("APP_ENV", "test")

# A unit run reaches no database. The suite mocks Postgres and ClickHouse, but a
# route test that leaves the request audit on writes its row itself when no worker runs,
# to whatever Postgres listens on localhost:5432: the dev stack publishes its database
# there, whose request audit is append-only. Without RUN_INTEGRATION=1 both datastores
# are a closed loopback port, so such a write fails at once. The environment outranks the
# repository's .env, which holds the dev stack's credentials.
UNIT_RUN_DATASTORE = ("127.0.0.1", "1")
if os.environ.get("RUN_INTEGRATION") != "1":
    os.environ["POSTGRES_HOST"], os.environ["POSTGRES_PORT"] = UNIT_RUN_DATASTORE
    os.environ["CLICKHOUSE_HOST"], os.environ["CLICKHOUSE_HTTP_PORT"] = UNIT_RUN_DATASTORE
    os.environ["POSTGRES_USE_CLOUD_SQL_CONNECTOR"] = "false"

ROOT_DIR = Path(__file__).resolve().parent


def _own_databases_for_the_worker(worker: str) -> None:
    """Point this process at a Postgres and a ClickHouse database of its own.

    The integration and end-to-end suites read whole databases and leave rows behind, so
    parallel workers (``pytest -n``) never share one: each works in ``coga_<worker>`` on the
    same two servers, empty as the servers are. Made here, before a test module imports the
    settings. The app role belongs to the Postgres server, not to a database: the first worker
    makes it, one worker at a time, because of two schema loads making it at once one fails."""
    import asyncio

    import asyncpg
    import clickhouse_connect

    env = os.environ
    postgres_database = f"{env['POSTGRES_DB']}_{worker}"
    clickhouse_database = f"{env['CLICKHOUSE_DATABASE']}_{worker}"

    async def make_postgres_database() -> None:
        connection = await asyncpg.connect(
            host=env["POSTGRES_HOST"],
            port=int(env["POSTGRES_PORT"]),
            user=env["POSTGRES_USER"],
            password=env["POSTGRES_PASSWORD"],
            database=env["POSTGRES_DB"],
        )
        try:
            await connection.execute("SELECT pg_advisory_lock(hashtext('coga test workers'))")
            if not await connection.fetchval("SELECT 1 FROM pg_roles WHERE rolname = 'coga_app'"):
                await connection.execute("CREATE ROLE coga_app NOLOGIN")
            await connection.execute(f'CREATE DATABASE "{postgres_database}"')
        finally:
            await connection.close()

    asyncio.run(make_postgres_database())
    with clickhouse_connect.get_client(
        host=env["CLICKHOUSE_HOST"],
        port=int(env["CLICKHOUSE_HTTP_PORT"]),
        username=env["CLICKHOUSE_USER"],
        password=env["CLICKHOUSE_PASSWORD"],
    ) as client:
        client.command(f"CREATE DATABASE `{clickhouse_database}`")
    env["POSTGRES_DB"], env["CLICKHOUSE_DATABASE"] = postgres_database, clickhouse_database


if os.environ.get("RUN_INTEGRATION") == "1" and "PYTEST_XDIST_WORKER" in os.environ:
    _own_databases_for_the_worker(os.environ["PYTEST_XDIST_WORKER"])

if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


@pytest.fixture(autouse=True)
def _reset_process_memoization_caches():
    """Reset per-process schema/probe memoization caches between tests so their
    module-level state does not leak. These caches make DDL/probes run once per
    process in production, but several tests assert the first-call behaviour."""
    from backend.app.services import clickhouse_interval_tracks, nipt_service

    clickhouse_interval_tracks._ensured_interval_table_assemblies.clear()
    nipt_service._KEPT_ANALYSES.clear()
    yield
