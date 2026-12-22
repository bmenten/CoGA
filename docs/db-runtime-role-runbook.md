# Runbook — flip the application to the restricted DB role (`coga_app`)

Schema `05_grants.sql` creates a **restricted runtime role `coga_app`** and revokes
`UPDATE`/`DELETE`/`TRUNCATE` on the thirteen append-only tables: `audit_log_events`,
`clinical_audit_events`, `report_signouts`, `integrity_anchors`, `qc_threshold_changes`,
`family_structure_versions`, `ui_events`, `ancestry_reference_panels`, `ancestry_results`,
`ancestry_sample_choices`, `import_delivery_revisions` (the corrections of a delivered package),
`gene_penetrance_lists` and `gene_penetrance_genes`. It also revokes `TEMPORARY` on the database
from `PUBLIC`, so `coga_app` may make no temporary table or type, and `CREATE` on the `public`
schema, so it may make nothing there either. It ships in **fallback mode**: the role exists
(`NOLOGIN`), but the application connects as the table **owner**, so nothing changes at runtime.

This runbook performs the **coordinated DSN flip** that makes the application connect as
`coga_app`. Only that closes the hash chains' owner-bypass gap. As a non-owner, the runtime
role cannot `ALTER TABLE … DISABLE TRIGGER`, cannot `SET session_replication_role`
(superuser-only), and cannot `UPDATE`/`DELETE` the append-only tables. So it can neither
edit or remove an audit row or signed report, nor re-chain an interior edit.

The switch is a configuration change, with no code change:

- `POSTGRES_RUN_SCHEMA_MIGRATIONS_ON_STARTUP=false` makes the app **skip** the owner-only
  schema DDL and admin seed on startup, so it can boot as `coga_app` without crash-looping on
  DDL it may not run. At its default (`true`) the app migrates itself as the owner, over a
  single DSN.
- An import-worker process (`python -m app.import_worker`, the Compose `import-worker`
  service) never migrates: it reads the same settings as the API and connects as the same role.
- The owner-privileged migration is a standalone entrypoint, `python -m backend.app.db_migrate`
  (`python -m app.db_migrate` inside the backend image). It migrates the schema (an empty
  database made from the baselines, then the Alembic revisions the ledger `alembic_version`
  lacks: [database.md](database.md#schema-migrations)) and seeds the admin user. With
  `POSTGRES_APP_PASSWORD` set it also enables `coga_app`'s login (step 2). The startup path and
  this entrypoint call the same `init_postgres_schema` / `init_postgres_admin_user`, so the
  schema apply has one source of truth.
- On Google Cloud the whole switch is one Terraform variable, `db_runtime_role` (see
  "Google Cloud" below).

> **Regulatory note (IVDR / TF-09b REQ-TRACE-008):** until this flip is done, the running
> application credential *is* the owner, and an owner can rewrite the hash chain without the
> chain showing it. A signed integrity anchor taken before the change makes it visible (see
> [clinical-traceability.md](clinical-traceability.md)); exporting anchors outside the
> database is not implemented yet. Treat the flip as a change-controlled deployment (CMGG SOP
> H11.1-OP5).

## Invariant: migrations stay as owner, the app runs as `coga_app`

| Connection | Role | Why |
| --- | --- | --- |
| Schema migrations / `python -m backend.app.db_migrate` | **owner** (the role in the current `POSTGRES_USER`) | needs `CREATE`/`ALTER TABLE`, trigger management, `GRANT` |
| Application runtime | **`coga_app`** | least privilege; cannot bypass the append-only controls |

Do **not** make migrations run as `coga_app`. By design it cannot create or alter tables or
manage triggers, and it may read the schema ledger (`alembic_version`) but not write it. The
migration step refuses to run as `coga_app`, before it changes anything.

## Steps

1. **Pick a secret.** Generate a strong password for `coga_app` and store it in the secret
   manager the deployment already uses (do **not** commit it).
2. **Enable login.** Do this once, as a role with the rights to do so: a superuser, or a role
   with `CREATEROLE` and `ADMIN OPTION` on `coga_app`. Either give the migration step (step 5)
   the password as `POSTGRES_APP_PASSWORD`, or run it by hand:
   ```sql
   ALTER ROLE coga_app WITH LOGIN PASSWORD '<from-secret-manager>';
   ```
   The migration step enables the login itself and hands Postgres only a SCRAM-SHA-256 verifier
   (as `psql`'s `\password` does), so the plaintext is in no statement or log. The role stays
   `NOLOGIN` until now, so no passwordless login ever existed.
3. **Split the DSNs and disable startup migrations.**
   - Keep the owner's credentials (`POSTGRES_USER` / `POSTGRES_PASSWORD`) for the
     **migration step only** (the step that runs `python -m backend.app.db_migrate`).
   - Point the **application** at `coga_app`: `POSTGRES_USER=coga_app` and
     `POSTGRES_PASSWORD` set to its password.
   - Set `POSTGRES_RUN_SCHEMA_MIGRATIONS_ON_STARTUP=false` on the app (Terraform:
     `run_db_schema_migrations_on_startup = false`), so it no longer attempts owner-only DDL at
     boot.
4. **Connection pooler (PgBouncer / RDS Proxy), if any.** Configure the app's pool to
   authenticate as `coga_app`. Transaction-pooling mode is fine: the app connects *directly*
   as `coga_app` (no `SET ROLE`), so nothing leaks across pooled sessions.
5. **Deploy.**
   - Back up a database that holds data.
   - Run the migration step **as the owner**: `python -m backend.app.db_migrate` (applies the
     schema and seeds the admin user).
   - Start the app as `coga_app`, with startup migrations disabled. It starts only when the
     database is at its own schema revision; without the migration step it refuses to start
     and says to run it ([database.md](database.md#schema-migrations)).
6. **Verify** (see below).
7. **Rollback** (if needed): point the application connection back at the owner role, set
   `POSTGRES_RUN_SCHEMA_MIGRATIONS_ON_STARTUP=true` again, and redeploy. No schema change is
   involved, so rollback is immediate.

## Google Cloud (Terraform)

On Google Cloud the database has only a private address. So the owner-only steps run inside
the VPC as a Cloud Run job, `coga-db-migrate` ([terraform/migrate.tf](../terraform/migrate.tf)),
and the switch is the variable `db_runtime_role`.

**Before** (once):

1. **First deployment in owner mode** (`db_runtime_role = "owner"`, the default). The app
   applies the schema on startup, which creates `coga_app` without a login.
2. **Service account.** The central infra repo creates `coga-db-migrate` with
   `roles/cloudsql.client`, and gives the deploy pipeline's account
   `roles/iam.serviceAccountUser` on it
   ([coga-prerequisites.tf.example](../terraform/main-repo-reference/coga-prerequisites.tf.example)).
   It is separate from the backend's account, so the API never holds the owner's password.
3. **Password.** Add a version to the `coga-postgres-app-password` secret: a generated,
   printable-ASCII value, for example `openssl rand -base64 36 | tr -d '\n'`.

**Switch:** set `db_runtime_role = "coga_app"` (in CI: the `gcp-deploy` environment's
`COGA_TFVARS` variable) and deploy, as a change-controlled deployment. That one apply:

- grants `coga-db-migrate` the secrets it reads and creates the job: the backend image running
  `python -m app.db_migrate` as the owner, over the Cloud SQL connector, in production mode,
  with the backend's cross-origin settings (without them its settings refuse to load);
- takes an on-demand backup of the database and waits for it: the migration's restore point
  ([deployment-gcp.md](deployment-gcp.md), 12.1);
- runs the job and waits for it. The job applies the schema, seeds the admin user and enables
  `coga_app`'s login from `POSTGRES_APP_PASSWORD` (step 2);
- only then rolls the backend out as `coga_app` with startup migrations off, and removes the
  backend account's access to the owner's password.

Every later deploy of a new backend image takes the backup and runs the job first. If either
fails, the apply stops and the running revision keeps serving. A backend started on a database
the job has not brought to its schema revision refuses to start.

**Verify:** run the checks under "Verification" below. Connecting directly as `coga_app` needs
a client inside the VPC, so the automated proof is the CI smoke test, which takes the same
path. Also confirm that the backend's latest revision has `POSTGRES_USER=coga_app`, and that
the backend's service account has no accessor role on `coga-postgres-password`.

**Rotate `coga_app`'s password:**

1. Add a new version to `coga-postgres-app-password`.
2. Run the job (`gcloud run jobs execute coga-db-migrate --region <region> --wait`).
3. Roll the backend, so new instances read the new version.

Between running the job and rolling the backend, running instances cannot open new database
connections, so rotate at a quiet time.

**Rollback:** set `db_runtime_role = "owner"` and deploy. The backend connects as the owner
again and applies the schema on startup, and the job is removed. `coga_app` keeps its login,
unused.

## Verification

- The app boots, reads and writes normally (sign-out, classification and audit all work), and
  **account/family deletion still works**: the `ON DELETE SET NULL` cascades do not need the
  runtime role to hold `UPDATE` on the append-only tables.
- As `coga_app`, the forbidden operations are refused. The most faithful check is to connect
  **directly as the `coga_app` login** (after step 2) and run them. (`SET ROLE coga_app` from
  another session works only if that session is a superuser or a member of `coga_app`; a
  non-superuser owner cannot `SET ROLE` into it.)
  ```sql
  -- connected as coga_app:
  UPDATE clinical_audit_events SET summary = summary;          -- ERROR: permission denied
  DELETE FROM report_signouts;                                  -- ERROR: permission denied
  ALTER TABLE audit_log_events DISABLE TRIGGER USER;            -- ERROR: must be owner
  CREATE TEMP TABLE probe (x int);                              -- ERROR: permission denied to create temporary tables
  CREATE TABLE probe (x int);                                   -- ERROR: permission denied for schema public
  ```
- The automated proof is two integration tests in the CI `smoke` job:
  - `backend/tests/integration/test_app_role_privileges.py` asserts the allow/deny outcomes
    above on every append-only table, plus the `ON DELETE SET NULL` cascade (via `SET ROLE
    coga_app`). It reads the tables with a `*_block_mutation` trigger from the catalogue, and
    fails if one is missing from the test or still grants `coga_app` `UPDATE`/`DELETE`. It also
    asserts that `coga_app` may make no temporary object and none in the `public` schema, and
    that a temporary type of its own never runs in `ensure_event_log_partitions`, the function
    that runs as the owner for it.
  - `backend/tests/integration/test_app_boots_as_restricted_role.py` runs the migration
    out-of-band as the owner, then **boots the whole app as `coga_app`** with startup
    migrations disabled. This proves that the deployed flip serves without owner-only DDL, and
    that the append-only revoke holds on a real `coga_app` login (not just via `SET ROLE`).

## Future schema changes

Every **new append-only table** must get the same `REVOKE UPDATE, DELETE, TRUNCATE … FROM
coga_app;` in `05_grants.sql`, after the broad `GRANT` — the `GRANT … ON ALL TABLES` and
the `ALTER DEFAULT PRIVILEGES` in that file otherwise give the new table full CRUD for
`coga_app`. Add it to `_APPEND_ONLY` in `test_app_role_privileges.py` as well: the test fails
for a trigger-guarded table it does not list.

A schema change reaches a database through the migration step, which in this mode runs as the
owner, before the rollout ([database.md](database.md#schema-migrations)).
