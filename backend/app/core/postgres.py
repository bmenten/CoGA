"""Postgres connection and schema helpers for CoGA metadata storage."""

from __future__ import annotations

import asyncio
from contextlib import suppress
import inspect
import re
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    AsyncSessionTransaction,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import SessionTransactionOrigin

from .config import READING_METHODS, settings

_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None
_reading_sessionmaker: async_sessionmaker[AsyncSession] | None = None
# Cloud SQL connector instance (created lazily inside the async creator, bound to the
# running loop). None unless POSTGRES_USE_CLOUD_SQL_CONNECTOR is set.
_connector = None
_connector_lock: asyncio.Lock | None = None


async def _cloud_sql_connect():
    """asyncpg connection via the Cloud SQL Python Connector (mTLS + verify-full).

    The connector is created lazily on first use so it binds to the running event
    loop; it is reused across connections and closed in ``close_postgres_engine``."""
    global _connector, _connector_lock
    if _connector is None:
        if _connector_lock is None:
            _connector_lock = asyncio.Lock()
        async with _connector_lock:
            if _connector is None:
                from google.cloud.sql.connector import create_async_connector

                _connector = await create_async_connector()
    return await _connector.connect_async(
        settings.postgres_instance_connection_name,
        "asyncpg",
        user=settings.postgres_user,
        password=settings.postgres_password,
        db=settings.postgres_db,
        ip_type=settings.cloud_sql_ip_type,
    )


def _pool_options() -> dict[str, int | bool]:
    return {
        "pool_size": settings.postgres_pool_size,
        "max_overflow": settings.postgres_max_overflow,
        "pool_timeout": settings.postgres_pool_timeout,
        "pool_recycle": settings.postgres_pool_recycle,
        "pool_pre_ping": True,
    }


# Whether a session's transaction holds nothing that its commit would give up: it has written
# nothing and locked no row (no transaction ID), holds no advisory lock, has no cursor open
# (the unnamed portal is this statement's own), and reads at READ COMMITTED, where every
# statement reads its own snapshot anyway.
_HOLDS_NOTHING_SQL = text(
    """
    SELECT pg_current_xact_id_if_assigned() IS NULL
       AND current_setting('transaction_isolation') = 'read committed'
       AND NOT EXISTS (
           SELECT 1 FROM pg_locks WHERE pid = pg_backend_pid() AND locktype = 'advisory'
       )
       AND NOT EXISTS (SELECT 1 FROM pg_cursors WHERE name <> '')
    """
)


class _SettlingTransaction(AsyncSessionTransaction):
    """Transaction handle that settles any pending ReadingRequestSession release before starting."""

    session: ReadingRequestSession

    async def start(self, is_ctxmanager: bool = False) -> AsyncSessionTransaction:
        await self.session._settle_release()
        return await super().start(is_ctxmanager=is_ctxmanager)


class ReadingRequestSession(AsyncSession):
    """The session of a request that only reads (``READING_METHODS``): whenever the request
    waits on something other than its next statement, such as a ClickHouse read, the session
    commits a transaction that holds nothing, which gives the connection back to the pool.

    After each statement it schedules that release as a task of its own. The task runs only
    when the request yields to the event loop; the request's next use of the session cancels
    it if it has not started (statements in a row keep their connection and pay nothing) and
    waits for it if it has. So a reading request holds a connection while Postgres answers
    it, not while it waits on ClickHouse, and one API process serves more concurrent searches
    than its pool has connections.

    The commit changes nothing the request reads: the server says the transaction wrote
    nothing and holds no lock (``_HOLDS_NOTHING_SQL``), and at READ COMMITTED the next
    statement reads a snapshot of its own whether or not a commit came between. Anything else,
    an answer other than true or an error, keeps the connection: a transaction that wrote,
    took a lock or opened a cursor (the panel-use record, the SV gene index, the ranking cache)
    keeps it until its writer commits, as in any other session; so does a transaction begun
    explicitly or nested. An error of the check is raised by the request's next use of the
    session. The rows a statement returned are read in full before it returns, and the app
    loads no ORM objects, so nothing is read lazily after a commit.

    Every entry point the app reads and writes through (``execute``, ``scalars``, ``stream``,
    ``connection``, ``begin``, ``begin_nested``, ``commit``, ``rollback``, ``close``) settles
    the pending release first, so the release never meets another use of the session.
    """

    _release: asyncio.Task[None] | None = None

    def begin(self) -> AsyncSessionTransaction:
        return _SettlingTransaction(self)

    def begin_nested(self) -> AsyncSessionTransaction:
        return _SettlingTransaction(self, nested=True)

    async def connection(self, *args: Any, **kwargs: Any) -> Any:
        await self._settle_release()
        return await super().connection(*args, **kwargs)

    async def stream(self, *args: Any, **kwargs: Any) -> Any:
        await self._settle_release()
        return await super().stream(*args, **kwargs)

    async def execute(self, *args: Any, **kwargs: Any) -> Any:
        await self._settle_release()
        result = await super().execute(*args, **kwargs)
        self._release = asyncio.create_task(self._release_if_holding_nothing())
        return result

    async def commit(self) -> None:
        await self._settle_release()
        await super().commit()

    async def rollback(self) -> None:
        await self._settle_release()
        await super().rollback()

    async def close(self) -> None:
        try:
            await self._settle_release(shield=True)
        finally:
            await super().close()

    async def _settle_release(self, *, shield: bool = False) -> None:
        release, self._release = self._release, None
        if release is None:
            return
        coroutine = release.get_coro()
        if coroutine is not None and inspect.getcoroutinestate(coroutine) == inspect.CORO_CREATED:
            release.cancel()
            with suppress(asyncio.CancelledError):
                await release
            return
        if shield:
            with suppress(Exception):
                await asyncio.shield(release)
        else:
            await release

    async def _release_if_holding_nothing(self) -> None:
        transaction = self.sync_session.get_transaction()
        if (
            transaction is None
            or transaction.origin is not SessionTransactionOrigin.AUTOBEGIN
            or self.in_nested_transaction()
        ):
            return
        if (await super().execute(_HOLDS_NOTHING_SQL)).scalar_one() is True:
            await super().commit()


def get_postgres_engine() -> AsyncEngine:
    global _engine, _sessionmaker, _reading_sessionmaker
    if _engine is None:
        if settings.postgres_use_cloud_sql_connector:
            # The connector supplies the asyncpg connection (and the TLS identity),
            # so the URL carries only the dialect/driver, no host or sslmode.
            _engine = create_async_engine(
                "postgresql+asyncpg://",
                future=True,
                async_creator=_cloud_sql_connect,
                **_pool_options(),
            )
        else:
            _engine = create_async_engine(
                settings.postgres_dsn,
                future=True,
                connect_args=settings.postgres_connect_args,
                **_pool_options(),
            )
        _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False)
        _reading_sessionmaker = async_sessionmaker(
            _engine, class_=ReadingRequestSession, expire_on_commit=False
        )
    return _engine


def get_postgres_sessionmaker() -> async_sessionmaker[AsyncSession]:
    get_postgres_engine()
    assert _sessionmaker is not None
    return _sessionmaker


async def get_postgres_session(request: Request) -> AsyncIterator[AsyncSession]:
    """The request's session, opened by its first dependency that reads Postgres (the sign-in
    check) and closed when the request ends. A reading request gets a
    ``ReadingRequestSession``; any other keeps its connection from its first statement to the
    end of each transaction, so a write's transaction and its locks are as the route makes
    them."""
    get_postgres_engine()
    session_factory = _reading_sessionmaker if request.method in READING_METHODS else _sessionmaker
    assert session_factory is not None
    async with session_factory() as session:
        yield session


async def wait_for_postgres(max_tries: int = 20, delay: float = 1.0) -> None:
    engine = get_postgres_engine()
    for attempt in range(max_tries):
        try:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            return
        except Exception:
            if attempt == max_tries - 1:
                raise
            await asyncio.sleep(delay)


def _schema_files() -> list[Path]:
    schema_dir = Path(__file__).resolve().parents[2] / "db" / "schema" / "postgres"
    return sorted(schema_dir.glob("*.sql"))


# A PostgreSQL dollar-quote opener/closer: ``$$`` or ``$tag$``.
_DOLLAR_QUOTE_RE = re.compile(r"\$(?:[A-Za-z_]\w*)?\$")


def _split_sql_script(contents: str) -> list[str]:
    """Split a schema file into statements on ``;``.

    Honours ``--`` line comments, single-quoted string literals (including ``''``
    escapes), and ``$$ ... $$`` / ``$tag$ ... $tag$`` dollar-quoted bodies, so
    semicolons or comment markers inside literals or PL/pgSQL function bodies do
    not split or truncate a statement.
    """
    statements: list[str] = []
    buf: list[str] = []
    dollar_tag: str | None = None
    in_single_quote = False
    i, n = 0, len(contents)
    while i < n:
        if dollar_tag is not None:
            if contents.startswith(dollar_tag, i):
                buf.append(dollar_tag)
                i += len(dollar_tag)
                dollar_tag = None
                continue
            buf.append(contents[i])
            i += 1
            continue
        if in_single_quote:
            ch = contents[i]
            buf.append(ch)
            if ch == "'":
                if i + 1 < n and contents[i + 1] == "'":
                    buf.append("'")
                    i += 2
                    continue
                in_single_quote = False
            i += 1
            continue
        if contents[i] == "-" and i + 1 < n and contents[i + 1] == "-":
            newline = contents.find("\n", i + 2)
            if newline == -1:
                break
            i = newline
            continue
        if contents[i] == "'":
            in_single_quote = True
            buf.append("'")
            i += 1
            continue
        match = _DOLLAR_QUOTE_RE.match(contents, i)
        if match:
            dollar_tag = match.group(0)
            buf.append(dollar_tag)
            i += len(dollar_tag)
            continue
        if contents[i] == ";":
            statement = "".join(buf).strip()
            if statement:
                statements.append(statement)
            buf = []
            i += 1
            continue
        buf.append(contents[i])
        i += 1
    tail = "".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements


async def init_postgres_schema() -> None:
    """Bring the database to this version's schema, as the table owner, in one transaction.

    It makes an empty database from the baseline files, refuses one this version did not make,
    and runs the Alembic revisions the ledger lacks (core/postgres_migrations.py).
    """

    # Imported here: postgres_migrations reads the baseline helpers above from this module.
    from .postgres_migrations import apply_postgres_schema

    engine = get_postgres_engine()
    async with engine.begin() as conn:
        await apply_postgres_schema(conn)


async def verify_postgres_schema_revision() -> str:
    """Refuse to start unless the database is at this version's newest schema revision, made
    from this version's baselines.

    For a start that does not migrate (``POSTGRES_RUN_SCHEMA_MIGRATIONS_ON_STARTUP=false``): the
    migration step ran before the rollout, as the owner, and this only reads the ledger and the
    baselines' digest, which the restricted role may (``check_schema_revision`` in
    core/postgres_migrations.py).
    """

    from .postgres_migrations import check_schema_revision

    engine = get_postgres_engine()
    async with engine.connect() as conn:
        return await conn.run_sync(check_schema_revision)


async def close_postgres_engine() -> None:
    global _engine, _sessionmaker, _reading_sessionmaker, _connector, _connector_lock
    if _engine is not None:
        await _engine.dispose()
    if _connector is not None:
        await _connector.close_async()
    _engine = None
    _sessionmaker = None
    _reading_sessionmaker = None
    _connector = None
    _connector_lock = None
