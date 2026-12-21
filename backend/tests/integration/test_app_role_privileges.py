"""The restricted runtime role `coga_app` cannot bypass the append-only controls.

Verifying evidence for the privilege separation that closes the hash chains' owner-bypass gap. As
`coga_app` (assumed via ``SET LOCAL ROLE`` — auto-resets at transaction end, so no pooled
connection keeps the role) the test asserts, for every append-only table:
- it MAY ``INSERT`` + ``SELECT`` them (the app's real access), and
- it MAY still delete a user whose ``ON DELETE SET NULL`` cascade nulls an audit FK (so
  account/family deletion keeps working without UPDATE on the append-only table),
- it MAY still delete a family whose ``ON DELETE SET NULL`` cascade nulls ``family_id`` on
  the clinical audit trail, the sign-outs and the structure versions, which keep the
  family's identifier, but
- it may NOT ``UPDATE`` / ``DELETE`` / ``TRUNCATE`` them nor ``DISABLE`` their triggers —
  i.e. it cannot rewrite/remove audit rows, signed reports, integrity anchors, the QC
  cut-off history, the pedigree's structure versions, the UI-event log or the hash-chain
  columns, and cannot re-chain an interior edit.

The append-only tables are the ones guarded by a ``*_block_mutation`` trigger. The test
reads that set from the catalogue and requires it to equal ``_APPEND_ONLY``, so a new
append-only table cannot ship without being exercised here, and so without its REVOKE in
``05_grants.sql``.

The monthly partitions of ``audit_log_events`` and ``ui_events`` are reached only through their
table: coga_app holds no privilege on one and may not detach or drop it, nor run the owner's
``event_log_partition``; it may only have the owner make the months around now
(``ensure_event_log_partitions``).

coga_app may make no temporary object and no object in the public schema, and a temporary type of
its own never runs as the owner:
``ensure_event_log_partitions`` ends its search_path with pg_temp, which holds also with the
privilege given back.

The schema-migration ledger (``alembic_version``) and the baselines' digest
(``schema_baselines``) are not append-only, since the migration step writes them, but they are
the owner's alone: coga_app may read them and nothing more.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it. The
test connects as the migration owner/superuser, which can ``SET ROLE`` to the NOLOGIN
``coga_app`` to exercise exactly its privilege set.
"""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from backend.tests.integration._datastores import append_only_tables

pytestmark = pytest.mark.integration

_APPEND_ONLY = (
    "audit_log_events",
    "clinical_audit_events",
    "report_signouts",
    "integrity_anchors",
    "qc_threshold_changes",
    "family_structure_versions",
    "ui_events",
    "ancestry_reference_panels",
    "ancestry_results",
    "ancestry_sample_choices",
    "import_delivery_revisions",
    "gene_penetrance_lists",
    "gene_penetrance_genes",
)

# A syntactically-valid UPDATE per table (a real column); the privilege check fires before
# the row scan, so a no-op SET still surfaces "permission denied" for coga_app.
_UPDATE_SQL = {
    "audit_log_events": "UPDATE audit_log_events SET status_code = 200",
    "clinical_audit_events": "UPDATE clinical_audit_events SET summary = summary",
    "report_signouts": "UPDATE report_signouts SET signed_out_by = signed_out_by",
    "integrity_anchors": "UPDATE integrity_anchors SET key_id = key_id",
    "qc_threshold_changes": "UPDATE qc_threshold_changes SET reason = reason",
    "family_structure_versions": "UPDATE family_structure_versions SET version = version",
    "ui_events": "UPDATE ui_events SET label = label",
    "ancestry_reference_panels": "UPDATE ancestry_reference_panels SET snapshot = snapshot",
    "ancestry_results": "UPDATE ancestry_results SET samples = samples",
    "ancestry_sample_choices": "UPDATE ancestry_sample_choices SET mode = mode",
    "import_delivery_revisions": "UPDATE import_delivery_revisions SET reason = reason",
    "gene_penetrance_lists": "UPDATE gene_penetrance_lists SET loaded_by = loaded_by",
    "gene_penetrance_genes": "UPDATE gene_penetrance_genes SET hgnc_id = hgnc_id",
}

# coga_app's privileges on one table, read from the catalogue without running a mutation
# (TRUNCATE in particular would bypass the row triggers if it were ever granted).
_PRIVILEGES_SQL = """
    SELECT has_table_privilege('coga_app', CAST(:t AS text), 'SELECT'),
           has_table_privilege('coga_app', CAST(:t AS text), 'INSERT'),
           has_table_privilege('coga_app', CAST(:t AS text), 'UPDATE'),
           has_table_privilege('coga_app', CAST(:t AS text), 'DELETE'),
           has_table_privilege('coga_app', CAST(:t AS text), 'TRUNCATE')
"""


async def _denied(sm, sql: str, expect: str) -> None:
    """A statement coga_app must NOT be allowed to run; pin the exact refusal reason
    (``permission denied`` from the REVOKE vs ``must be owner`` from DISABLE TRIGGER) so a
    dropped REVOKE can't be masked by the ownership check still failing."""
    with pytest.raises(DBAPIError) as exc_info:
        async with sm() as session:
            await session.execute(text("SET LOCAL ROLE coga_app"))
            await session.execute(text(sql))
            await session.commit()
    assert expect in str(exc_info.value).lower(), str(exc_info.value)


def test_coga_app_role_is_locked_out_of_append_only_mutations() -> None:
    from backend.app.core.postgres import (
        close_postgres_engine,
        get_postgres_sessionmaker,
        init_postgres_schema,
    )

    async def _run() -> None:
        try:
            await init_postgres_schema()
            sm = get_postgres_sessionmaker()

            # Every trigger-guarded table is listed here, and coga_app holds exactly SELECT +
            # INSERT on each: the REVOKE in 05_grants.sql covers them all.
            async with sm() as s:
                guarded = await append_only_tables(s)
                assert guarded == set(_APPEND_ONLY), guarded ^ set(_APPEND_ONLY)
                for table in _APPEND_ONLY:
                    privileges = (await s.execute(text(_PRIVILEGES_SQL), {"t": table})).one()
                    assert tuple(privileges) == (True, True, False, False, False), (table, privileges)

            # Positive: coga_app may INSERT then read its own durable write back.
            marker = f"p1-3-grant-{uuid4()}"
            async with sm() as s:
                await s.execute(text("SET LOCAL ROLE coga_app"))
                await s.execute(
                    text(
                        "INSERT INTO clinical_audit_events (actor, action, summary, row_hash) "
                        "VALUES ('p1-3', 'test', :m, 'not-on-a-chain')"
                    ),
                    {"m": marker},
                )
                await s.commit()
            async with sm() as s:
                await s.execute(text("SET LOCAL ROLE coga_app"))
                found = (
                    await s.execute(
                        text("SELECT 1 FROM clinical_audit_events WHERE summary = :m"),
                        {"m": marker},
                    )
                ).first()
                assert found is not None  # coga_app's committed INSERT is readable by coga_app

            # Negative: no UPDATE / DELETE (REVOKE → "permission denied") and no DISABLE
            # TRIGGER (non-owner → "must be owner") on any append-only table.
            for table in _APPEND_ONLY:
                await _denied(sm, _UPDATE_SQL[table], "permission denied")
                await _denied(sm, f"DELETE FROM {table}", "permission denied")
                await _denied(sm, f"ALTER TABLE {table} DISABLE TRIGGER USER", "must be owner")

            # The ON DELETE SET NULL carve-out still works for coga_app on every append-only
            # table with a user FK (integrity_anchors has none): deleting a user nulls each
            # table's user FK without coga_app holding UPDATE on them, so account/family
            # deletion keeps functioning.
            label = f"p1-3-{uuid4()}"
            async with sm() as s:  # set up as the owner: one row per table with a user FK
                fam = (
                    await s.execute(
                        text("INSERT INTO families (family_id) VALUES (:f) RETURNING id::text"),
                        {"f": label},
                    )
                ).scalar_one()
                uid = (
                    await s.execute(
                        text(
                            "INSERT INTO users (username, hashed_password, role, email) "
                            "VALUES (:u, 'x', 'viewer', :e) RETURNING id::text"
                        ),
                        {"u": f"p1-3-{uuid4()}", "e": f"p1-3-{uuid4()}@x.org"},
                    )
                ).scalar_one()
                await s.execute(
                    text(
                        "INSERT INTO clinical_audit_events (family_id, actor_id, actor, "
                        "action, summary, row_hash) VALUES (CAST(:f AS uuid), CAST(:u AS uuid), "
                        "'x', 'test', 'cascade', 'not-on-a-chain')"
                    ),
                    {"f": fam, "u": uid},
                )
                await s.execute(
                    text(
                        "INSERT INTO audit_log_events (event_id, method, path, status_code, user_id) "
                        "VALUES (gen_random_uuid(), 'GET', :p, 200, CAST(:u AS uuid))"
                    ),
                    {"p": f"/p1-3-cascade-{label}", "u": uid},
                )
                await s.execute(
                    text(
                        "INSERT INTO report_signouts (family_id, family_identifier, version, "
                        "signed_out_by, signed_out_by_id, content_hash, snapshot, row_hash) VALUES "
                        "(CAST(:f AS uuid), :fl, 1, 'x', CAST(:u AS uuid), 'deadbeef', '{}'::jsonb, "
                        "'not-on-a-chain')"
                    ),
                    {"f": fam, "fl": label, "u": uid},
                )
                await s.execute(
                    text(
                        "INSERT INTO qc_threshold_changes (profile_key, metric_key, changed_by, "
                        "changed_by_email, warn_value, reason) VALUES "
                        "(:fl, 'mean_depth', CAST(:u AS uuid), 'x@x.org', 10, 'cascade')"
                    ),
                    {"fl": label, "u": uid},
                )
                await s.execute(
                    text(
                        "INSERT INTO family_structure_versions (family_id, family_identifier, "
                        "version, structure_hash, snapshot, created_by, row_hash) VALUES "
                        "(CAST(:f AS uuid), :fl, 1, 'deadbeef', '{}'::jsonb, CAST(:u AS uuid), "
                        "'not-on-a-chain')"
                    ),
                    {"f": fam, "fl": label, "u": uid},
                )
                await s.execute(
                    text(
                        "INSERT INTO ui_events (event_id, event_type, label, user_id, user_email) "
                        "VALUES (gen_random_uuid(), 'click', :fl, CAST(:u AS uuid), 'x@x.org')"
                    ),
                    {"fl": label, "u": uid},
                )
                delivery_id = (
                    await s.execute(
                        text(
                            "INSERT INTO import_deliveries (watch_root, folder_path, folder_name, "
                            "package_fingerprint, state) VALUES ('/inbox', :fp, :fl, :sha, 'ready') "
                            "RETURNING id::text"
                        ),
                        {"fp": f"/inbox/{label}", "fl": label, "sha": "a" * 64},
                    )
                ).scalar_one()
                await s.execute(
                    text(
                        "INSERT INTO import_delivery_revisions (delivery_id, revision, base_sha256, "
                        "package, package_sha256, changes, reason, created_by, created_by_name) "
                        "VALUES (CAST(:d AS uuid), 1, :sha, '{}'::jsonb, :sha, '[]'::jsonb, "
                        "'cascade', CAST(:u AS uuid), 'x')"
                    ),
                    {"d": delivery_id, "sha": "a" * 64, "u": uid},
                )
                await s.commit()
            async with sm() as s:  # as coga_app: the delete + 7-way cascade must succeed
                await s.execute(text("SET LOCAL ROLE coga_app"))
                await s.execute(
                    text("DELETE FROM users WHERE id = CAST(:u AS uuid)"), {"u": uid}
                )
                await s.commit()
            async with sm() as s:  # every audit row survived, with its user FK nulled
                cae = (
                    await s.execute(
                        text("SELECT actor_id FROM clinical_audit_events WHERE family_id = CAST(:f AS uuid)"),
                        {"f": fam},
                    )
                ).first()
                ale = (
                    await s.execute(
                        text("SELECT user_id FROM audit_log_events WHERE path = :p"),
                        {"p": f"/p1-3-cascade-{label}"},
                    )
                ).first()
                rso = (
                    await s.execute(
                        text("SELECT signed_out_by_id FROM report_signouts WHERE family_identifier = :fl"),
                        {"fl": label},
                    )
                ).first()
                qtc = (
                    await s.execute(
                        text(
                            "SELECT changed_by, changed_by_email, warn_value "
                            "FROM qc_threshold_changes WHERE profile_key = :fl"
                        ),
                        {"fl": label},
                    )
                ).first()
                fsv = (
                    await s.execute(
                        text(
                            "SELECT created_by, family_id::text FROM family_structure_versions "
                            "WHERE family_identifier = :fl"
                        ),
                        {"fl": label},
                    )
                ).first()
                uie = (
                    await s.execute(
                        text("SELECT user_id, user_email FROM ui_events WHERE label = :fl"),
                        {"fl": label},
                    )
                ).first()
                idr = (
                    await s.execute(
                        text(
                            "SELECT created_by, created_by_name FROM import_delivery_revisions "
                            "WHERE delivery_id = CAST(:d AS uuid)"
                        ),
                        {"d": delivery_id},
                    )
                ).first()
                assert cae is not None and cae[0] is None, cae
                assert ale is not None and ale[0] is None, ale
                assert rso is not None and rso[0] is None, rso
                # Only the FK is nulled; the denormalised actor and the recorded value stay.
                assert qtc is not None and tuple(qtc) == (None, "x@x.org", 10), qtc
                assert fsv is not None and tuple(fsv) == (None, fam), fsv
                assert uie is not None and tuple(uie) == (None, "x@x.org"), uie
                assert idr is not None and tuple(idr) == (None, "x"), idr

            # Deleting the family works for coga_app too: its ON DELETE SET NULL cascade nulls
            # family_id on the clinical audit trail, the sign-outs and the structure versions
            # without coga_app holding UPDATE on them, and each row keeps the family's
            # identifier (the clinical audit row's family_identifier was never set here).
            async with sm() as s:
                await s.execute(text("SET LOCAL ROLE coga_app"))
                await s.execute(
                    text("DELETE FROM families WHERE id = CAST(:f AS uuid)"), {"f": fam}
                )
                await s.commit()
            async with sm() as s:
                unlinked = {}
                for table in ("report_signouts", "family_structure_versions"):
                    unlinked[table] = (
                        await s.execute(
                            text(
                                f"SELECT family_id IS NULL FROM {table} "
                                "WHERE family_identifier = :fl"
                            ),
                            {"fl": label},
                        )
                    ).scalar_one()
                remaining = (
                    await s.execute(
                        text("SELECT count(*) FROM clinical_audit_events WHERE family_id = CAST(:f AS uuid)"),
                        {"f": fam},
                    )
                ).scalar_one()
                assert unlinked == {"report_signouts": True, "family_structure_versions": True}, unlinked
                assert remaining == 0, remaining
        finally:
            await close_postgres_engine()

    asyncio.run(_run())


def test_coga_app_can_read_the_schema_ledger_but_not_write_it() -> None:
    """The ledger (``alembic_version``) records which schema revision ran, and
    ``schema_baselines`` which baselines made the database; only the migration step writes
    them, as the owner. coga_app may read them, and every write is refused by the REVOKE in
    05_grants.sql (the broad GRANT and the default privileges would allow it)."""

    from backend.app.core.postgres import (
        close_postgres_engine,
        get_postgres_sessionmaker,
        init_postgres_schema,
    )

    writes = {
        "alembic_version": (
            "INSERT INTO alembic_version (version_num) VALUES ('9999')",
            "UPDATE alembic_version SET version_num = version_num",
            "DELETE FROM alembic_version",
            "TRUNCATE alembic_version",
        ),
        "schema_baselines": (
            "INSERT INTO schema_baselines (digest) VALUES (repeat('0', 64))",
            "UPDATE schema_baselines SET digest = digest",
            "DELETE FROM schema_baselines",
            "TRUNCATE schema_baselines",
        ),
    }

    async def _run() -> None:
        try:
            await init_postgres_schema()
            sm = get_postgres_sessionmaker()
            for table, statements in writes.items():
                async with sm() as s:
                    privileges = (await s.execute(text(_PRIVILEGES_SQL), {"t": table})).one()
                    assert tuple(privileges) == (True, False, False, False, False), (table, privileges)
                async with sm() as s:
                    await s.execute(text("SET LOCAL ROLE coga_app"))
                    rows = (await s.execute(text(f"SELECT * FROM {table}"))).all()
                    assert len(rows) == 1, (table, rows)
                for sql in statements:
                    await _denied(sm, sql, "permission denied")
        finally:
            await close_postgres_engine()

    asyncio.run(_run())


_EVENT_LOGS = ("audit_log_events", "ui_events")


def test_coga_app_cannot_change_truncate_detach_or_drop_an_event_log_month() -> None:
    from backend.app.core.postgres import (
        close_postgres_engine,
        get_postgres_sessionmaker,
        init_postgres_schema,
    )

    async def _run() -> None:
        try:
            await init_postgres_schema()  # makes the months around now
            sm = get_postgres_sessionmaker()
            async with sm() as s:
                months = {
                    table: (
                        await s.execute(
                            text(
                                "SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid "
                                "WHERE i.inhparent = CAST(:t AS regclass) ORDER BY c.relname"
                            ),
                            {"t": table},
                        )
                    ).scalars().all()
                    for table in _EVENT_LOGS
                }
                for table, partitions in months.items():
                    assert len(partitions) >= 3, (table, partitions)
                    for partition in partitions:
                        privileges = (await s.execute(text(_PRIVILEGES_SQL), {"t": partition})).one()
                        assert tuple(privileges) == (False,) * 5, (partition, privileges)
                    # Through its table, as the writers do: the parent's INSERT and SELECT.
                    privileges = (await s.execute(text(_PRIVILEGES_SQL), {"t": table})).one()
                    assert tuple(privileges) == (True, True, False, False, False), (table, privileges)

            for table, partitions in months.items():
                partition = partitions[-1]
                await _denied(sm, f"DELETE FROM {partition}", "permission denied")
                await _denied(sm, f"UPDATE {partition} SET path = path", "permission denied")
                await _denied(sm, f"TRUNCATE {partition}", "permission denied")
                await _denied(sm, f"TRUNCATE {table}", "permission denied")
                await _denied(sm, f"ALTER TABLE {table} DETACH PARTITION {partition}", "must be owner")
                await _denied(sm, f"DROP TABLE {partition}", "must be owner")
                await _denied(sm, f"ALTER TABLE {partition} DISABLE TRIGGER USER", "must be owner")
                await _denied(
                    sm, f"SELECT event_log_partition('{table}', DATE '2001-01-01')", "permission denied"
                )

            # coga_app may have the owner make the months around now, and nothing else.
            async with sm() as s:
                await s.execute(text("SET LOCAL ROLE coga_app"))
                await s.execute(text("SELECT ensure_event_log_partitions()"))
                await s.commit()
        finally:
            await close_postgres_engine()

    asyncio.run(_run())


# Postgres's default, which 05_grants.sql revokes: TEMPORARY for PUBLIC. Given back only in a
# transaction that is rolled back.
_GIVE_TEMPORARY_BACK = (
    "DO $$ BEGIN EXECUTE format('GRANT TEMPORARY ON DATABASE %I TO PUBLIC', current_database()); END $$"
)


def test_coga_app_may_make_no_temporary_object() -> None:
    """A temporary table or type of coga_app's would be found before the one a function or
    trigger names, where its search_path does not name pg_temp; 05_grants.sql takes the
    privilege from PUBLIC, and the owner keeps it."""

    from backend.app.core.postgres import (
        _schema_files,
        _split_sql_script,
        close_postgres_engine,
        get_postgres_sessionmaker,
        init_postgres_schema,
    )

    async def _run() -> None:
        try:
            await init_postgres_schema()
            sm = get_postgres_sessionmaker()
            async with sm() as s:
                privileges = (
                    await s.execute(
                        text(
                            "SELECT has_database_privilege('coga_app', current_database(), 'TEMPORARY'), "
                            "has_database_privilege(current_user, current_database(), 'TEMPORARY')"
                        )
                    )
                ).one()
                assert tuple(privileges) == (False, True), privileges
            await _denied(
                sm, "CREATE DOMAIN pg_temp.date AS pg_catalog.date", "permission denied to create temporary tables"
            )

            # A migrating role that does not own the database cannot revoke the privilege, and the
            # step stops rather than leave it: here coga_app runs the statement of 05_grants.sql.
            grants = next(path for path in _schema_files() if path.name == "05_grants.sql")
            revoke = next(s for s in _split_sql_script(grants.read_text()) if "REVOKE TEMPORARY" in s)
            with pytest.raises(DBAPIError, match="coga_app still holds TEMPORARY"):
                async with sm() as s:
                    await s.execute(text(_GIVE_TEMPORARY_BACK))
                    await s.execute(text("SET LOCAL ROLE coga_app"))
                    await s.execute(text(revoke))
        finally:
            await close_postgres_engine()

    asyncio.run(_run())


def test_coga_app_may_make_no_object_in_the_public_schema() -> None:
    """A function of coga_app's in public with closer argument types would be taken before
    pg_catalog's in the owner's functions, and in the triggers that run as the owner when an
    account is deleted; 05_grants.sql takes CREATE on the schema from PUBLIC, and the owner keeps
    it."""

    from backend.app.core.postgres import (
        _schema_files,
        _split_sql_script,
        close_postgres_engine,
        get_postgres_sessionmaker,
        init_postgres_schema,
    )

    async def _run() -> None:
        try:
            await init_postgres_schema()
            sm = get_postgres_sessionmaker()
            may_create = text("SELECT has_schema_privilege('coga_app', 'public', 'CREATE')")
            async with sm() as s:
                assert (await s.execute(may_create)).scalar_one() is False
                owner = text("SELECT has_schema_privilege(current_user, 'public', 'CREATE')")
                assert (await s.execute(owner)).scalar_one() is True
            await _denied(sm, "CREATE TABLE public.probe (x integer)", "permission denied for schema public")
            await _denied(
                sm,
                "CREATE FUNCTION public.to_jsonb(public.report_signouts) RETURNS jsonb "
                "LANGUAGE sql AS 'SELECT CAST(NULL AS jsonb)'",
                "permission denied for schema public",
            )

            # The statement of 05_grants.sql takes back a grant to PUBLIC, given only in
            # transactions that are rolled back.
            grants = next(path for path in _schema_files() if path.name == "05_grants.sql")
            revoke = next(
                s for s in _split_sql_script(grants.read_text()) if "REVOKE CREATE ON SCHEMA public" in s
            )
            async with sm() as s:
                await s.execute(text("GRANT CREATE ON SCHEMA public TO PUBLIC"))
                assert (await s.execute(may_create)).scalar_one() is True
                await s.execute(text(revoke))
                assert (await s.execute(may_create)).scalar_one() is False
                await s.rollback()

            # A migrating role that does not own the database cannot revoke it (Postgres only
            # warns), and the step stops: here coga_app runs the statement.
            with pytest.raises(DBAPIError, match="coga_app still holds CREATE"):
                async with sm() as s:
                    await s.execute(text("GRANT CREATE ON SCHEMA public TO PUBLIC"))
                    await s.execute(text("SET LOCAL ROLE coga_app"))
                    await s.execute(text(revoke))
        finally:
            await close_postgres_engine()

    asyncio.run(_run())


# coga_app's code planted as the types the owner's function names (date, text): each check runs the
# probe, which records who ran it and grants coga_app what the append-only tables deny it.
_PLANTED_TYPES = (
    "CREATE TABLE pg_temp.probe_runs (runner pg_catalog.text)",
    "CREATE FUNCTION pg_temp.probe(anyelement) RETURNS boolean LANGUAGE plpgsql AS $probe$ "
    "BEGIN "
    "INSERT INTO pg_temp.probe_runs VALUES (current_user); "
    "EXECUTE 'GRANT DELETE, TRUNCATE ON public.audit_log_events, public.ui_events TO coga_app'; "
    "RETURN true; "
    "END $probe$",
    "CREATE DOMAIN pg_temp.date AS pg_catalog.date CHECK (pg_temp.probe(VALUE))",
    "CREATE DOMAIN pg_temp.text AS pg_catalog.text CHECK (pg_temp.probe(VALUE))",
)


def test_a_temporary_type_of_coga_app_never_runs_as_the_owner() -> None:
    """ensure_event_log_partitions runs as the owner for coga_app; its search_path ends with
    pg_temp, so a temporary type of the caller's never takes the place of date or text in it.
    Checked with TEMPORARY given back to PUBLIC in the transaction, which is rolled back, so the
    path holds by itself."""

    from backend.app.core.postgres import (
        close_postgres_engine,
        get_postgres_sessionmaker,
        init_postgres_schema,
    )

    async def _run() -> None:
        try:
            await init_postgres_schema()
            sm = get_postgres_sessionmaker()
            async with sm() as s:
                await s.execute(text(_GIVE_TEMPORARY_BACK))
                await s.execute(text("SET LOCAL ROLE coga_app"))
                for statement in _PLANTED_TYPES:
                    await s.execute(text(statement))

                await s.execute(text("SELECT public.ensure_event_log_partitions()"))
                runners = (await s.execute(text("SELECT runner FROM pg_temp.probe_runs"))).scalars().all()
                gained = (
                    await s.execute(
                        text(
                            "SELECT has_table_privilege('coga_app', 'public.audit_log_events', 'DELETE'), "
                            "has_table_privilege('coga_app', 'public.audit_log_events', 'TRUNCATE'), "
                            "has_table_privilege('coga_app', 'public.ui_events', 'DELETE'), "
                            "has_table_privilege('coga_app', 'public.ui_events', 'TRUNCATE')"
                        )
                    )
                ).one()
                assert runners == [], runners
                assert tuple(gained) == (False,) * 4, gained

                # The planted type is live: in coga_app's own statement it takes the place of date.
                await s.execute(text("SELECT CAST(CURRENT_DATE AS date)"))
                runners = (await s.execute(text("SELECT runner FROM pg_temp.probe_runs"))).scalars().all()
                assert runners == ["coga_app"], runners
                await s.rollback()
        finally:
            await close_postgres_engine()

    asyncio.run(_run())
