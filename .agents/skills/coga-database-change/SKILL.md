---
name: coga-database-change
description: Make Postgres schema, append-only traceability table, or ClickHouse storage and writer changes in CoGA safely. Use when editing backend/db/schema/postgres/ baselines, adding append-only or hash-chained tables, modifying ClickHouse variant or interval-track tables, or adding any writer of family variants.
---

# CoGA Database Change (Postgres & ClickHouse)

Use this skill whenever changing Postgres tables, grants, triggers, or ClickHouse storage/writers in CoGA. `docs/database.md` is the table-by-table source of truth; keep it current in the same change.

## Storage Boundary

- **Postgres** is authoritative for metadata, RBAC, reference data, reviews, classifications, QC limits, ranking cache, interval-track source records, and IVDR traceability records (annotation manifests, evidence snapshots, append-only audit/UI/QC tables, hash-chained clinical audit, sign-outs, pedigree structure versions, integrity anchors).
- **ClickHouse** stores per-assembly variant payloads (`small_variants`, `structural_variants`, `entries`, family summaries, `SNV_INDEL/carriers`) and interval tracks (coverage, capture target coverage, copy-number segments, APCAD, PCF, embryo segregation, haplotypes).

## Part A — Postgres Schema Changes (Pre-Release-Candidate Rule)

CoGA is in development with test data only; every instance starts from an empty database.

1. **Edit the baseline files directly — do not add an Alembic revision.**
   - Schema lives in five domain baselines under `backend/db/schema/postgres/`:
     - `01_access.sql` — genome foundation, users, roles, project access
     - `02_reference.sql` — reference and annotation data
     - `03_assay.sql` — families, samples, assay data, reviews
     - `04_traceability.sql` — provenance, clinical audit, sign-out, integrity anchors, migration ledger
     - `05_grants.sql` — restricted runtime role `coga_app` grants and revokes
   - Alembic revision `0001` applies these five files to an empty database and records their SHA-256 digest in `schema_baselines` and the revision in `alembic_version` (`backend/app/core/postgres_migrations.py`).
   - **Never put `ALTER TABLE` or upgrade statements inside a baseline file.** `backend/tests/test_postgres_migrations.py` explicitly fails if a baseline alters a table it created.
   - **Create with a plain `CREATE`.** The baselines run once, on an empty database: no `IF NOT EXISTS`, `OR REPLACE`, `DROP … IF EXISTS` before a create, or `DO $$ … IF NOT EXISTS` block around a table, index, function, trigger or constraint. Only what can exist already is guarded: `CREATE EXTENSION IF NOT EXISTS pgcrypto` (`01_access.sql`), the ledger `alembic_version` that Alembic creates before revision `0001` runs (`04_traceability.sql`), and the cluster-wide `coga_app` role (`05_grants.sql`); `test_postgres_migrations.py` fails on any other guard.
   - **Never write read shims, fallback reads, or backfills** for columns an earlier build lacked.
   - **A function that sets a `search_path` ends it with `pg_temp`** (`SET search_path = pg_catalog, public, pg_temp`), and every `SECURITY DEFINER` function sets one: a path that does not name `pg_temp` is searched after the caller's temporary schema for table and type names, so the caller's temporary type would run its code as the owner. `coga_app` holds no `TEMPORARY` on the database (`05_grants.sql`); `backend/tests/test_postgres_migrations.py` checks the path.
   - After editing a baseline, recreate local/test databases from empty (`docker compose down -v`); the migration step refuses any database made from different baseline files.
   - *(Post-RC only: once the release candidate freezes the baselines' SHA-256, every schema change becomes a forward-only Alembic revision via `alembic revision --rev-id <next> -m "<summary>"`, run only through `postgres_migrations.py` as the table owner, never as `coga_app`.)*

2. **Adding an append-only or hash-chained table (IVDR data integrity):**
   Every append-only table MUST wire all four layers:
   1. Define its table in `04_traceability.sql` (or its owning baseline) with a `BEFORE UPDATE OR DELETE` trigger named `*_block_mutation`.
   2. Add `REVOKE UPDATE, DELETE, TRUNCATE ON <table_name> FROM coga_app;` in `backend/db/schema/postgres/05_grants.sql` (default privileges otherwise grant `UPDATE`/`DELETE` to `coga_app`).
   3. Register `<table_name>` in `_APPEND_ONLY` and `_UPDATE_SQL` in `backend/tests/integration/test_app_role_privileges.py` (this integration test reads every `*_block_mutation` trigger from the Postgres catalogue and fails if the table is missing; a partition, which carries its table's trigger, is not counted).
   - `audit_log_events` and `ui_events` are partitioned by month on `created_at`: their keys hold `created_at`, their partitions are made by `event_log_partition` / `ensure_event_log_partitions()` (never a hand-written `CREATE TABLE … PARTITION OF`), and only `app/event_log_retention.py` removes one (`docs/database.md`, "Retention of the event logs").
   4. If the table is hash-chained (like `clinical_audit_events`, `report_signouts`, `family_structure_versions`), take the per-family advisory lock before reading the previous `row_hash` and inserting the next row, preserve `ON DELETE SET NULL` carve-outs where user/family deletion must still work under `coga_app`, and wire chain verification + anchor coverage.

## Part B — ClickHouse Storage & Writer Rules

`backend/db/schema/clickhouse/001_coga_variant_storage.sql` only creates the database; per-assembly tables are created at runtime in `backend/app/services/clickhouse_variant_ddl.py` and `backend/app/services/clickhouse_interval_tracks.py`.

1. **Hold the family variant write lock.** ClickHouse has no transactions. Every writer of a family's variants, repeat expansions, or interval tracks MUST hold `lock_family_variant_writes` (or `hold_family_variant_writes` for multi-transaction imports; `try_lock_family_variant_writes` only for skippable precomputes) from `backend/app/services/family_variant_write_lock.py`:
   - Acquire the lock **before** the first read of rows to be replaced, and hold it until the transaction commits or rolls back.
   - When a writer needs both locks, always acquire `small_variants` **before** `structural_variants` to prevent deadlocks.
   - Package imports also take `hold_family_import` (keyed by family identifier) before every other family lock.
   - Take a family's other Postgres locks in the one order of `backend/app/services/family_lock_order.py` (`docs/database.md`, "The order of a family's locks"): variant-write → sign-out chain → phenotypes → pedigree → the `families` row → `samples` rows, manifest or review lock → clinical audit chain. Call `lock_family_row` before writing the row or more than one sample, `share_family_row` before writing another row of the family's that the transaction then records as an event, and `lock_family_for_deletion` before a deletion's first event. A new pair of writers gets a case in `backend/tests/integration/test_family_lock_order_integration.py`.
   - Pass `samples` (`{sample uuid: sample ID}`, as read before the lock): once the lock is held, the family and samples must still be stored, each under that ID, or the write is refused with `404`. A concurrent delete may have removed them, and a rename may have changed the ID that `calls.sampleId` is written with.
2. **Deletes are synchronous — never write `sign = -1` rows.**
   - Even though `entries` tables use `CollapsingMergeTree(sign)`, CoGA never stores cancel rows because readers filter `sign = 1` without `FINAL`.
   - Every delete or rewrite MUST run `ALTER TABLE … DELETE … SETTINGS mutations_sync = 1` before inserting replacement rows.
   - The family-scoped SV tables (`SV/entries`, `SV/variants/details`, `SV/key_lookup`) and `INTERVAL/entries` are partitioned by a bucket of families (`FAMILY_BUCKET_PARTITION` in `clickhouse_variant_ids.py`), so such a delete rewrites the parts of the family's bucket alone. A new family-scoped table does the same, with `family_guid` in its sort key; never one partition per family (a part or more per family slows every read and mutation).
3. **Inserts are synchronous.**
   - Route inserts through `core/clickhouse.insert_clickhouse` (which defaults to `async_insert = 0`). Do not bypass it or enable `async_insert = 1` without documenting the writer and rationale in `docs/database.md`.
4. **Maintain derived state and upload safety marks:**
   - Remove the family's contribution from the variant carrier summary before writing `entries` so the carrier worker reconciles cleanly under the same lock.
   - A small-variant write in steps (an import's or upload's insert batches) calls `begin_family_small_variant_write` before its first write (it takes the carrier contribution out and adds the unsettled data-version token, so nothing computed meanwhile is cached) and ends with `refresh_family_small_variant_summaries`; `insert_small_variant_records` itself moves neither. A test that writes rows whose data version or carrier summary it then reads makes a whole write: `write_small_variants` in `backend/tests/integration/_datastores.py`.
   - Never read a family's `entries` rows into Python to write them back: a rewrite (a sample's deletion, a per-sample upload) stages them in `SNV_INDEL/entries_staging` and writes the merged rows with one `INSERT … SELECT` (`backend/app/services/small_variant_entry_rewrite.py`), which is also its restore source.
   - Single-file uploads and data deletions write `families.metadata.import_unfinished` on a separate committed connection while holding the write locks, before locking the family row in the main transaction.
5. **Parameterized queries only.** Never interpolate values into ClickHouse SQL; allowlist `ORDER BY` and int-coerce `LIMIT`/`OFFSET`.
6. **Columns derived from the annotation are written with the row.** `SV/entries` holds what the SV search's annotation filters and ranking read (`SV_ANNOTATION_FILTER_COLUMNS`, filled by `sv_annotation_filter_values` in `backend/app/services/sv_annotation_info.py`), so no search decodes the annotation JSON to filter. A new SV writer goes through `insert_structural_variant_records`, or fills those columns the same way; a filter on another annotation field becomes such a column, not a Python filter over decoded JSON.

## Documentation & Verification

1. Update `docs/database.md` (table definitions, ERD if applicable, writer lock table under *One write at a time per family*, and `05_grants.sql` summary) and handleiding chapter 3 (`docs/handleiding/03-databankstructuren.md` and `docs/handleiding/en/03-database-structures.md`, then rebuild `coga-handleiding.html`).
2. Run verification tests:
   ```bash
   # Unit checks (baseline rules, migration ledger, ClickHouse storage/query tests)
   ruff check . && mypy
   python -m pytest backend/tests/test_postgres_migrations.py -q
   python -m pytest -q

   # Integration checks (against a clean Postgres + ClickHouse)
   RUN_INTEGRATION=1 python -m pytest backend/tests/integration/test_postgres_migrations.py backend/tests/integration/test_app_role_privileges.py -q
   ```
