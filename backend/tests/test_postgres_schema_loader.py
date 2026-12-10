from __future__ import annotations

from pathlib import Path

from backend.app.core.postgres import _split_sql_script


def test_split_preserves_dollar_quoted_function_body() -> None:
    # A PL/pgSQL function body has semicolons that must not split the statement.
    sql = """
    CREATE TABLE t (id int);  -- trailing comment
    CREATE FUNCTION f() RETURNS trigger AS $$
    BEGIN
        IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'append-only; no deletes';
        END IF;
        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql;
    CREATE TRIGGER x BEFORE DELETE ON t FOR EACH ROW EXECUTE FUNCTION f();
    """
    stmts = _split_sql_script(sql)
    assert len(stmts) == 3
    assert stmts[0].startswith("CREATE TABLE")
    fn = stmts[1]
    assert fn.startswith("CREATE FUNCTION")
    assert "RAISE EXCEPTION 'append-only; no deletes'" in fn  # internal ; kept
    assert fn.rstrip().endswith("LANGUAGE plpgsql")
    assert stmts[2].startswith("CREATE TRIGGER x")


def test_split_handles_tagged_dollar_quote() -> None:
    sql = "CREATE FUNCTION g() RETURNS text AS $body$ SELECT 'a;b'; $body$ LANGUAGE sql; SELECT 1;"
    stmts = _split_sql_script(sql)
    assert len(stmts) == 2
    assert "SELECT 'a;b';" in stmts[0] and stmts[0].rstrip().endswith("LANGUAGE sql")
    assert stmts[1] == "SELECT 1"


def test_split_plain_statements_unchanged() -> None:
    stmts = _split_sql_script("CREATE TABLE a (id int);\nCREATE TABLE b (id int);\n")
    assert stmts == ["CREATE TABLE a (id int)", "CREATE TABLE b (id int)"]


def test_split_ignores_a_semicolon_in_a_line_comment() -> None:
    # Comments are dropped before the split, so a baseline's comment may hold a semicolon.
    sql = """
    -- a note; with a semicolon
    CREATE TABLE a (
        id int  -- the key; never null
    );
    """
    assert _split_sql_script(sql) == ["CREATE TABLE a (\n        id int  \n    )"]


def test_traceability_immutable_trigger_parses_with_dollar_quoted_body() -> None:
    # The append-only audit immutability (block-mutation function + trigger) lives in
    # 04_traceability.sql. Its dollar-quoted PL/pgSQL body has internal semicolons
    # (RAISE EXCEPTION) that must not split the statement.
    path = (
        Path(__file__).resolve().parents[1]
        / "db" / "schema" / "postgres" / "04_traceability.sql"
    )
    stmts = _split_sql_script(path.read_text())
    fn = next(
        s
        for s in stmts
        if s.startswith("CREATE FUNCTION audit_log_events_block_mutation")
    )
    assert "append-only" in fn  # internal ; inside the RAISE EXCEPTION body is kept
    assert fn.rstrip().endswith("LANGUAGE plpgsql")
    assert any(s.startswith("CREATE TRIGGER audit_log_events_immutable") for s in stmts)


def test_the_tag_definitions_baseline_holds_no_update_of_rows() -> None:
    # The baselines make an empty database: they define the tables, their defaults and checks,
    # and update no row. Project-scoped tags rest on the scope column's DEFAULT 'global' and its
    # CHECK constraints.
    path = (
        Path(__file__).resolve().parents[1]
        / "db" / "schema" / "postgres" / "03_assay.sql"
    )
    stmts = _split_sql_script(path.read_text())
    kinds = [s.split()[0].upper() for s in stmts]
    assert "UPDATE" not in kinds
    joined = "\n".join(stmts)
    # The scope column, its constraints and the project-links table are there.
    assert "scope text DEFAULT 'global'::text NOT NULL" in joined
    assert "small_variant_tag_definitions_scope_check" in joined
    assert "small_variant_tag_definitions_scope_project_check" in joined
    assert (
        "CREATE TABLE small_variant_tag_definition_project_links" in joined
    )


def test_split_preserves_semicolons_and_dashes_in_single_quoted_strings() -> None:
    sql = """
    CREATE TABLE notes (
        a text DEFAULT 'foo;bar',
        b text DEFAULT 'it''s;still -- text'
    );
    INSERT INTO notes (a) VALUES ('x -- not a comment; y');
    """
    stmts = _split_sql_script(sql)
    assert len(stmts) == 2
    assert "'foo;bar'" in stmts[0]
    assert "'it''s;still -- text'" in stmts[0]
    assert stmts[1] == "INSERT INTO notes (a) VALUES ('x -- not a comment; y')"


def test_reading_request_session_settles_release_across_all_entry_points(monkeypatch) -> None:
    import asyncio
    from sqlalchemy.ext.asyncio import AsyncSession, AsyncSessionTransaction
    from backend.app.core.postgres import ReadingRequestSession

    events: list[str] = []

    async def fake_start(self, is_ctxmanager: bool = False):
        events.append(f"start:{self.nested}")
        return self

    async def fake_connection(self, *args, **kwargs):
        events.append("connection")
        return "conn"

    async def fake_stream(self, *args, **kwargs):
        events.append("stream")
        return "stream"

    async def fake_close(self):
        events.append("close")

    monkeypatch.setattr(AsyncSessionTransaction, "start", fake_start)
    monkeypatch.setattr(AsyncSession, "connection", fake_connection)
    monkeypatch.setattr(AsyncSession, "stream", fake_stream)
    monkeypatch.setattr(AsyncSession, "close", fake_close)

    async def run() -> None:
        session = ReadingRequestSession()

        def schedule_release(tag: str) -> None:
            async def _release() -> None:
                events.append(f"settled:{tag}")

            session._release = asyncio.create_task(_release())

        schedule_release("begin")
        await asyncio.sleep(0)
        await session.begin()

        schedule_release("nested")
        await asyncio.sleep(0)
        await session.begin_nested()

        schedule_release("conn")
        await asyncio.sleep(0)
        assert await session.connection() == "conn"

        schedule_release("stream")
        await asyncio.sleep(0)
        assert await session.stream("SELECT 1") == "stream"

        # close() shields an in-flight release even if it raises, then still closes.
        async def _failing_release() -> None:
            events.append("settled:close")
            raise RuntimeError("transient release error")

        session._release = asyncio.create_task(_failing_release())
        await asyncio.sleep(0)
        await session.close()

    asyncio.run(run())
    assert events == [
        "settled:begin",
        "start:False",
        "settled:nested",
        "start:True",
        "settled:conn",
        "connection",
        "settled:stream",
        "stream",
        "settled:close",
        "close",
    ]


def test_cloud_sql_connector_initializes_once_under_concurrency(monkeypatch) -> None:
    import asyncio
    import sys
    import types
    from backend.app.core import postgres as pg

    created = 0

    class _FakeConnector:
        async def connect_async(self, *_args, **_kwargs):
            return "conn"

        async def close_async(self) -> None:
            pass

    async def fake_create_async_connector():
        nonlocal created
        await asyncio.sleep(0.01)
        created += 1
        return _FakeConnector()

    fake_mod = types.ModuleType("google.cloud.sql.connector")
    fake_mod.create_async_connector = fake_create_async_connector  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "google.cloud.sql.connector", fake_mod)
    monkeypatch.setattr(pg, "_connector", None)
    monkeypatch.setattr(pg, "_connector_lock", None)

    async def run() -> list[str]:
        return list(await asyncio.gather(pg._cloud_sql_connect(), pg._cloud_sql_connect(), pg._cloud_sql_connect()))

    assert asyncio.run(run()) == ["conn", "conn", "conn"]
    assert created == 1
    monkeypatch.setattr(pg, "_connector", None)
    monkeypatch.setattr(pg, "_connector_lock", None)
