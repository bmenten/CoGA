"""ClickHouse connection and schema helpers for CoGA variant storage."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, contextmanager, suppress
from contextvars import ContextVar
import logging
import os
from pathlib import Path
import re
import tempfile
from typing import Any, AsyncIterator, Iterator, Sequence
import uuid

import clickhouse_connect
from clickhouse_connect.driver.exceptions import StreamClosedError, StreamFailureError

from .coga_logging import describe_error
from .config import settings

logger = logging.getLogger(__name__)

# Characters not allowed in a ClickHouse dataset key (the assembly-name prefix of
# every variant table path, e.g. "GRCh38/SNV_INDEL/entries").
_CLICKHOUSE_DATASET_DISALLOWED = re.compile(r"[^A-Za-z0-9._-]")


def clickhouse_dataset_key(assembly_name: str) -> str:
    """Map an assembly name to a ClickHouse-safe dataset key.

    A name that is already a valid identifier (e.g. ``GRCh38``) is its own key; every
    other character is replaced with ``_``, so an assembly like ``T2T CHM13v2.0`` can be
    ingested and queried. Every service that builds variant table names MUST
    derive the key through this one function — ingestion and the read paths have
    to agree on the prefix or the data becomes invisible. The output always
    matches ``[A-Za-z0-9._-]+``, so it is safe to interpolate into a table path.
    """
    key = _CLICKHOUSE_DATASET_DISALLOWED.sub("_", (assembly_name or "").strip())
    if not key:
        raise ValueError("Assembly name is empty")
    return key


_async_client: Any | None = None
_client_lock: asyncio.Lock | None = None
_INSERT_QUERY_PATTERN = re.compile(
    # `table` is anchored to start with a non-whitespace char and end on a non-`(`,
    # non-whitespace char so the following `\s*\(` boundary is unambiguous. A lazy `.+?`
    # would overlap the surrounding `\s+`/`\s*`, giving cubic backtracking on a long
    # `INSERT INTO ` + whitespace/near-miss run (py/polynomial-redos).
    r"^\s*INSERT\s+INTO\s+(?P<table>\S(?:[^(]*[^(\s])?)\s*\((?P<columns>.*?)\)\s*VALUES\s*$",
    re.IGNORECASE | re.DOTALL,
)
_QUALIFIED_TABLE_PATTERN = re.compile(
    r"^(?P<database>[A-Za-z_][A-Za-z0-9_]*)\.`(?P<table>[^`]+)`$",
)
# Pre-send body-write failures where the request body never reached ClickHouse. Post-send
# disconnects (broken pipe, reset, EOF) may have already committed rows in ClickHouse and
# must not be blindly retried into MergeTree/CollapsingMergeTree tables.
_INSERT_RETRY_ERROR_MARKERS = (
    "can not write request body",
    "cannot write request body",
)
# Transient errors where the shared HTTP client is in a bad state (a dropped
# socket, or a session that another concurrent query left locked). A new client
# and one retry clear these for read queries without surfacing a 500 to the user.
# Timeouts are excluded so slow queries never double-load an overloaded server.
_QUERY_RETRY_ERROR_MARKERS = (
    "broken pipe",
    "connection aborted",
    "connection reset",
    "remote end closed",
    "server disconnected",
    "connection refused",
    "session is locked",
    "session_is_locked",
)


def _clickhouse_query_settings() -> dict[str, Any]:
    """Per-query guardrails so broad variant filters degrade gracefully.

    Allowing large GROUP BY / sort / JOIN state to spill to disk keeps a heavy
    query from being killed for memory, and ``max_execution_time`` bounds its
    runtime so one query cannot hang the request worker indefinitely.
    """
    query_settings: dict[str, Any] = {
        "max_execution_time": settings.clickhouse_max_execution_time,
        # Headroom for large gene-panel filters (Mendeliome) inlined into the query.
        "max_query_size": settings.clickhouse_max_query_size,
        # An ``INSERT … SELECT`` (a family's backup and its restore, the copy of its variants to
        # another project, a rewrite of its entries) writes with one thread. By default
        # ClickHouse writes with a thread per core, each buffering every column of the rows it
        # writes; a family's small-variant rows hold each member's calls, so on a many-core
        # server the copy of a whole-genome family passes the per-query memory cap.
        "max_insert_threads": 1,
    }
    spill_bytes = settings.clickhouse_external_spill_bytes
    if spill_bytes > 0:
        query_settings["max_bytes_before_external_group_by"] = spill_bytes
        query_settings["max_bytes_before_external_sort"] = spill_bytes
        query_settings["join_algorithm"] = "auto"
    if settings.clickhouse_max_memory_usage > 0:
        query_settings["max_memory_usage"] = settings.clickhouse_max_memory_usage
    return query_settings


# Resolved-once path to the CA cert written from inline PEM (clickhouse-connect /
# urllib3 want a file path, not PEM content).
_ca_cert_path: str | None = None


def _resolve_clickhouse_ca_cert() -> str | None:
    """Return a filesystem path to the CA cert for server verification, or None.

    ``CLICKHOUSE_CA_CERT`` may be a path (used as-is) or inline PEM content (written
    once to a temp file, cached for the process)."""
    global _ca_cert_path
    raw = settings.clickhouse_ca_cert
    if not raw or not raw.strip():
        return None
    value = raw.strip()
    if "BEGIN CERTIFICATE" not in value:
        return value  # already a path
    if _ca_cert_path is None:
        handle = tempfile.NamedTemporaryFile(
            prefix="coga-clickhouse-ca-", suffix=".crt", delete=False, mode="w"
        )
        handle.write(value + "\n")
        handle.close()
        _ca_cert_path = handle.name
    return _ca_cert_path


async def _create_clickhouse_client() -> Any:
    tls_kwargs: dict[str, Any] = {}
    if settings.clickhouse_secure:
        ca_cert = _resolve_clickhouse_ca_cert()
        if ca_cert:
            tls_kwargs["ca_cert"] = ca_cert
        if settings.clickhouse_server_host_name:
            tls_kwargs["server_host_name"] = settings.clickhouse_server_host_name
    return await clickhouse_connect.get_async_client(
        host=settings.clickhouse_host,
        port=settings.clickhouse_http_port,
        username=settings.clickhouse_user,
        password=settings.clickhouse_password,
        database="default",
        # TLS (TF-13 S-2): https/secure when CLICKHOUSE_SECURE is set (use port 8443);
        # plain http otherwise. verify checks the server cert when secure; ca_cert +
        # server_host_name let it verify a private CA when connecting by IP.
        interface="https" if settings.clickhouse_secure else "http",
        secure=settings.clickhouse_secure,
        verify=settings.clickhouse_verify,
        **tls_kwargs,
        # A single client is shared across all requests. Auto-generated session
        # ids make ClickHouse serialize the session and reject concurrent queries
        # with SESSION_IS_LOCKED, which surfaces as intermittent 500s under load
        # (worse for slow/complex queries that hold the session longer). Disabling
        # the session lets concurrent requests run independently over HTTP.
        autogenerate_session_id=False,
        connector_limit=100,
        connector_limit_per_host=64,
        send_receive_timeout=settings.clickhouse_send_receive_timeout,
        settings=_clickhouse_query_settings(),
    )


def _get_client_lock() -> asyncio.Lock:
    global _client_lock
    if _client_lock is None:
        _client_lock = asyncio.Lock()
    return _client_lock


async def get_clickhouse_client() -> Any:
    global _async_client
    if _async_client is None:
        async with _get_client_lock():
            if _async_client is None:
                _async_client = await _create_clickhouse_client()
    return _async_client


# The statements running on each client (by its id), and the clients swapped out after a
# transient error, closed once the last statement running on them has ended.
_statements_running: dict[int, int] = {}
_retired_clients: dict[int, Any] = {}
_closing_clients: set[asyncio.Task[None]] = set()


@asynccontextmanager
async def _client_in_use() -> AsyncIterator[Any]:
    """The shared client, counted as in use until the statement run on it has ended."""
    client = await get_clickhouse_client()
    key = id(client)
    _statements_running[key] = _statements_running.get(key, 0) + 1
    try:
        yield client
    finally:
        _statements_running[key] -= 1
        if not _statements_running[key]:
            del _statements_running[key]
            retired = _retired_clients.pop(key, None)
            if retired is not None:
                _close_in_background(retired)


def _retire_client(client: Any) -> None:
    """Swap ``client`` out after a transient error: the next statement gets a new client, and
    ``client`` is closed in the background once the statements still running on it have
    ended. One statement's error neither waits for the others nor breaks them."""
    global _async_client
    if _async_client is client:
        _async_client = None
    if id(client) in _statements_running:
        _retired_clients[id(client)] = client
    else:
        _close_in_background(client)


def _close_in_background(client: Any) -> None:
    task = asyncio.get_running_loop().create_task(_close_retired_client(client))
    _closing_clients.add(task)
    task.add_done_callback(_closing_clients.discard)


async def _close_retired_client(client: Any) -> None:
    try:
        await client.close()
    except Exception as exc:  # noqa: BLE001 - a retired client concerns no statement any more
        logger.warning("Could not close a retired ClickHouse client: %s", describe_error(exc))


class ClientGone(Exception):
    """A read stopped because the client of its request went away (answered 499)."""


# Kills one read by the query_id it was sent with; ASYNC answers without waiting for it to stop.
_KILL_READ = "KILL QUERY WHERE query_id = {query_id:String} ASYNC"


class RequestReads:
    """The ClickHouse reads of one GET request, stopped when its client goes away.

    The disconnect middleware (``middleware/client_disconnect.py``) opens one per GET request
    and calls :meth:`client_left` when the client goes away before the response is sent. Each
    read then running is killed by its query_id: ClickHouse runs a query it was sent over HTTP
    to its end when the connection is closed. The reads the request would still start raise
    :class:`ClientGone` without running, and so does a read that was killed.

    Nothing that writes is ever stopped. A request that has sent a write to ClickHouse is
    settled (:meth:`settle`), as is one that has answered: nothing of it is stopped after
    that, so a writer that reads between its writes, or the background tasks that run after
    the response, run to their end. A request that leaves before its first write stops
    before it has written anything."""

    def __init__(self, *, stoppable: bool = True) -> None:
        self._stoppable = stoppable
        self._client_gone = False
        self._running: set[str] = set()

    def settle(self) -> None:
        """Nothing of this request is stopped from now on: it has written, or answered."""
        self._stoppable = False

    @contextmanager
    def read(self) -> Iterator[dict[str, str] | None]:
        """The settings one read is sent with: the query_id it can be killed by, or None
        when this request's reads are not stopped."""
        if not self._stoppable:
            yield None
            return
        if self._client_gone:
            raise ClientGone
        query_id = f"coga-read-{uuid.uuid4()}"
        self._running.add(query_id)
        try:
            yield {"query_id": query_id}
        except Exception as exc:
            if self._client_gone:
                raise ClientGone from exc
            raise
        finally:
            self._running.discard(query_id)

    async def client_left(self) -> None:
        """Kill this request's running reads, unless it is settled."""
        if not self._stoppable:
            return
        self._client_gone = True
        await asyncio.gather(*(_kill_read(query_id) for query_id in tuple(self._running)))


async def _kill_read(query_id: str) -> None:
    """A kill that fails is logged by its kind and dropped: it concerns only a request whose
    client has gone, and is never raised into another."""
    try:
        async with _client_in_use() as client:
            await client.command(_KILL_READ, parameters={"query_id": query_id})
    except Exception as exc:  # noqa: BLE001 - see the docstring
        logger.warning("Could not stop a ClickHouse read whose client went away: %s", describe_error(exc))


# The reads of the request the current task serves; outside a GET request, reads nothing stops.
_NOT_STOPPED = RequestReads(stoppable=False)
_request_reads: ContextVar[RequestReads] = ContextVar("clickhouse_request_reads", default=_NOT_STOPPED)


@contextmanager
def request_reads() -> Iterator[RequestReads]:
    """Open the reads of one GET request for the code it runs (the disconnect middleware)."""
    reads = RequestReads()
    token = _request_reads.set(reads)
    try:
        yield reads
    finally:
        _request_reads.reset(token)


def detach_from_request() -> None:
    """Run the rest of the current task apart from its request's reads: for a computation
    several requests share, which one client going away must not stop."""
    _request_reads.set(_NOT_STOPPED)


def _query_returns_rows(query: str) -> bool:
    first_token = query.strip().split(None, 1)[0].upper() if query.strip() else ""
    # CHECK TABLE returns rows (one per part with check_query_single_value_result = 0),
    # but clickhouse-connect runs CHECK as a command even through query(): the rows come
    # back as ONE row of tab-split fields. clickhouse_variant_storage._check_table reads
    # that shape; do not read a CHECK result row by row.
    return first_token in {"SELECT", "SHOW", "DESCRIBE", "DESC", "EXISTS", "WITH", "CHECK"}


def _quote_identifier(name: str) -> str:
    return "`" + name.replace("\\", "\\\\").replace("`", "\\`") + "`"


def _driver_table_name(table: str, database: str | None) -> str:
    """The table as clickhouse-connect's ``insert`` must get it: quoted and qualified.

    The driver takes a name holding a dot for an already qualified ``database.table`` and
    sends it unquoted, ignoring ``database``: broken SQL for the table of an assembly whose
    dataset key has a dot (``T2T_CHM13v2.0/SNV_INDEL/entries``). A quoted, qualified name
    passes through as it is."""
    if database is None:
        return table
    return f"{_quote_identifier(database)}.{_quote_identifier(table)}"


def _parse_insert_query(query: str) -> tuple[str, str | None, list[str]]:
    match = _INSERT_QUERY_PATTERN.match(query)
    if match is None:
        raise ValueError("ClickHouse insert queries must be written as INSERT INTO <table> (<columns>) VALUES")
    table_expr = " ".join(match.group("table").strip().split())
    database: str | None = None
    table = table_expr
    qualified_match = _QUALIFIED_TABLE_PATTERN.match(table_expr)
    if qualified_match is not None:
        database = qualified_match.group("database")
        table = qualified_match.group("table")
    columns = [
        column.strip().strip("`")
        for column in match.group("columns").split(",")
        if column.strip()
    ]
    return table, database, columns


# How every insert is sent: stored when it returns. ClickHouse buffers an insert by default
# (``async_insert = 1``) and, waiting for it, answers only once a timer of 50 to 200 ms has
# flushed the buffer. Every writer sends its rows in batches, one at a time, which is what
# an insert of its own is for, so each batch waited for that timer; what is stored is the
# same (docs/database.md, "Inserts are synchronous").
_SYNCHRONOUS_INSERT: dict[str, Any] = {"async_insert": 0}


async def insert_clickhouse(
    query: str,
    data: list[tuple[Any, ...]],
    *,
    settings: dict[str, Any] | None = None,
) -> Any:
    """Insert ``data`` as ``query`` names it, as a synchronous insert. ``settings`` are
    ClickHouse settings for this insert alone, over that default: a writer of tiny inserts
    from many concurrent requests could pass ``{"async_insert": 1}`` to have ClickHouse
    gather them into one part. None does."""
    if not data:
        return None
    table, database, columns = _parse_insert_query(query)
    insert_settings = {**_SYNCHRONOUS_INSERT, **(settings or {})}
    _request_reads.get().settle()
    for attempt in range(2):
        async with _client_in_use() as client:
            try:
                return await client.insert(
                    table=_driver_table_name(table, database),
                    database=None,
                    data=data,
                    column_names=columns,
                    settings=insert_settings,
                )
            except Exception as exc:
                if not (
                    attempt == 0
                    and _is_retryable_error(exc, _INSERT_RETRY_ERROR_MARKERS, allow_stream_errors=False)
                ):
                    raise
                _retire_client(client)
        await asyncio.sleep(0.25)
    return None


async def execute_clickhouse_statement(
    query: str,
    params: dict[str, Any] | None = None,
    data: Sequence[tuple[Any, ...]] | None = None,
    *,
    retry: bool | None = None,
    query_settings: dict[str, Any] | None = None,
) -> Any:
    """Run ``query`` with ``params``, or insert ``data`` (none: nothing is sent). Non-row
    commands default to ``retry=False`` so writes are never re-run after an ambiguous drop."""
    if data is not None:
        if not data:
            return None
        return await execute_clickhouse(query, list(data), query_settings=query_settings)
    if query_settings is not None:
        return await execute_clickhouse(query, params or {}, retry=retry, query_settings=query_settings)
    return await execute_clickhouse(query, params or {}, retry=retry)


def _is_retryable_error(
    exc: Exception,
    markers: tuple[str, ...],
    *,
    allow_stream_errors: bool = True,
) -> bool:
    """A transient failure worth one retry on a fresh client: a broken stream (reads only),
    or an error whose text names one of ``markers``."""
    message = str(exc).lower()
    if allow_stream_errors and isinstance(exc, (StreamClosedError, StreamFailureError)):
        return True
    return any(marker in message for marker in markers)


async def execute_clickhouse(
    query: str,
    parameters: Any = None,
    *,
    retry: bool | None = None,
    query_settings: dict[str, Any] | None = None,
) -> Any:
    """Run ``query``; a transient read error is retried once on a fresh client. Commands that
    do not return rows default to ``retry=False`` so mutations and ``INSERT … SELECT`` never
    run twice after a dropped answer. A read is stopped when the client of the GET request it
    serves goes away (:class:`RequestReads`). ``query_settings`` overrides ClickHouse settings
    for this call alone (e.g. a longer ``max_execution_time`` on snapshot/restore queries)."""
    if isinstance(parameters, list) and _INSERT_QUERY_PATTERN.match(query):
        return await insert_clickhouse(query, parameters, settings=query_settings)
    returns_rows = _query_returns_rows(query)
    effective_retry = returns_rows if retry is None else retry
    reads = _request_reads.get()
    if not returns_rows:
        reads.settle()
    for attempt in range(2):
        async with _client_in_use() as client:
            try:
                if not returns_rows:
                    if query_settings:
                        return await client.command(
                            query,
                            parameters=parameters or {},
                            settings=query_settings,
                        )
                    return await client.command(query, parameters=parameters or {})
                with reads.read() as read_settings:
                    merged_settings = (
                        {**(read_settings or {}), **query_settings}
                        if query_settings
                        else read_settings
                    )
                    result = await client.query(query, parameters=parameters or {}, settings=merged_settings)
                # The result's own list, not a copy: the result outlives this call a while (the
                # client's executor future holds it), so only a reader that takes each row out of
                # this list frees the rows as it reads them.
                return result.result_rows
            except Exception as exc:
                if not (effective_retry and attempt == 0 and _is_retryable_error(exc, _QUERY_RETRY_ERROR_MARKERS)):
                    raise
                # Named, not quoted: a transport error's text can hold the request URL,
                # whose query string carries the query's bound parameters.
                logger.warning(
                    "ClickHouse query failed with a transient error; retrying once on a "
                    "new client: %s",
                    describe_error(exc),
                )
                _retire_client(client)
        await asyncio.sleep(0.25)
    return None


async def close_clickhouse_client() -> None:
    """Close the shared client, wait for retired clients, and remove any inline CA tempfile."""
    global _async_client, _ca_cert_path, _client_lock
    client, _async_client = _async_client, None
    _client_lock = None
    if client is not None:
        await client.close()
    await asyncio.gather(*_closing_clients)
    ca_path, _ca_cert_path = _ca_cert_path, None
    if ca_path is not None:
        with suppress(OSError):
            os.unlink(ca_path)


async def wait_for_clickhouse(max_tries: int = 20, delay: float = 1.0) -> None:
    for attempt in range(max_tries):
        try:
            await execute_clickhouse("SELECT 1")
            return
        except Exception:
            if attempt == max_tries - 1:
                raise
            await asyncio.sleep(delay)


def _schema_files() -> list[Path]:
    schema_dir = Path(__file__).resolve().parents[2] / "db" / "schema" / "clickhouse"
    return sorted(schema_dir.glob("*.sql"))


def _split_sql_script(contents: str) -> list[str]:
    return [statement.strip() for statement in contents.split(";") if statement.strip()]


def _render_sql(contents: str) -> str:
    return contents.replace(
        "CREATE DATABASE IF NOT EXISTS coga",
        f"CREATE DATABASE IF NOT EXISTS {settings.clickhouse_database}",
    )


async def init_clickhouse_schema() -> None:
    for path in _schema_files():
        rendered = _render_sql(path.read_text())
        for statement in _split_sql_script(rendered):
            await execute_clickhouse(statement)
