# Development

How to run CoGA on your own machine, reset it, and find out what went wrong. Local data is
synthetic. The checks to run before a pull request are in
[CONTRIBUTING.md](../CONTRIBUTING.md#before-you-open-a-pr); the architecture is in
[application-scheme.md](application-scheme.md).

## What you need

- Docker with Docker Compose.
- Python 3.12, the version CI and the backend image use.
- Node.js 22, at least the version in `engines` in `frontend/package.json`. `.nvmrc` pins only
  the major version, so `nvm use` can pick an older 22.x you have installed; if npm warns about
  the engine, run `nvm install 22`.

## First-time setup

```bash
cp .env.example .env
```

`.env.example` lists every setting with its default. For local work, set
`APP_ENV=development` in `.env`. The backend then accepts the placeholder passwords and keys,
and serves the interactive API docs at <http://localhost:8000/docs>. With any other value it
refuses to start until `SECRET_KEY`, `INTEGRITY_ANCHOR_SIGNING_KEY`, `POSTGRES_PASSWORD`,
`CLICKHOUSE_PASSWORD` and `ADMIN_PASSWORD` hold real values, with the first two different
(`.env.example` shows how to generate those two). It also refuses:

- `AUDIT_LOG_MODE=off`, and `AUDIT_LOG_DROP_ALLOWED=true`;
- the local origins `.env.example` allows (`CORS_ORIGINS`, and the default
  `CORS_ORIGIN_REGEX`);
- a build without its commit (`GIT_SHA`);
- `SMTP_USERNAME` without `SMTP_STARTTLS=true`.

The same check applies to anything that loads the backend settings on your machine, such as
the demo loader.

## Run everything in Docker

The development stack runs the backend with auto-reload and the frontend on the Vite dev
server:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build -d
```

- Web app: <http://localhost:3000>. Sign in with `ADMIN_EMAIL` and `ADMIN_PASSWORD` from
  `.env`.
- API: <http://localhost:8000/api/health>, with the API docs at <http://localhost:8000/docs>.
- Postgres on `localhost:5432`; ClickHouse on `localhost:8123` (HTTP) and `localhost:9000`
  (native). Only the web app is reachable from other machines.

The development stack mounts `backend/`, `frontend/`, `scripts/` and `data/` into the
containers, so code changes apply without a rebuild, and sets `APP_ENV=development` for the
backend and the import worker.

The dev images run as root, so `data/` needs no ownership. Without the second file the
production images run as uid 10001: on Linux, `sudo chown -R 10001:10001 data` first (Docker
Desktop on macOS maps the owner and needs nothing).

On macOS a bind mount is case-insensitive by default. Two family IDs that differ only in case
(`FAM1`, `fam1`) then share every folder named after an ID, such as a family's data folders
under `data/`. The ID rule leaves case alone, since production storage is case-sensitive.
To test with such families locally, give them IDs that differ in more than case.

Without the second file, `docker compose up --build -d` runs the production images instead:
no reload, and the built frontend served by `frontend/server.mjs`. That frontend takes the
`VITE_…` settings in `.env` when it is built. Its footer links **Report a problem** only when
`VITE_PROBLEM_REPORT_URL` is set; the Vite dev server links the GitHub issue form when it is
not.

The package imports run in the `import-worker` service, a process of its own
([application-scheme.md](application-scheme.md#import-worker-processes)); the backend runs
none. The worker runs the same mounted code but does not reload when it changes, so an edit
cannot stop a running import. To take a change, run `docker compose restart import-worker`.
An import it was running stops where it is; once its heartbeat is ten minutes old, its job is
ended as interrupted, or run again if it had written nothing. A backend run outside Docker
(below) runs the imports itself, unless `FAMILY_IMPORT_WORKER_COUNT=0`; then run
`python -m app.import_worker` from `backend/` beside it.

- **Watched import folders.** The import watcher runs only when `FAMILY_IMPORT_WATCH_ROOTS`
  names a folder (empty by default), in the process that runs the imports
  ([data-import.md](data-import.md#watched-import-folders)).
- **Mail.** Without `SMTP_HOST` (the default) CoGA sends no mail.

The first start downloads the GRCh38 cytobands (UCSC), the GENCODE gene annotations, HPO and
Monarch, and in the background builds the clinical CNV knowledgebase and loads DGV (about
360 MB), so it needs internet access. Everything the backend does at startup is listed in
[application-scheme.md](application-scheme.md#startup-and-background-work).

## Run the backend or frontend on your machine

Start only the databases in Docker:

```bash
docker compose up -d postgres clickhouse
```

Backend, from `backend/`. It reads the `.env` at the repository root, which points it at the
databases on `localhost`:

```bash
cd backend
python3.12 -m venv .venv
. .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload --port 8000
```

`requirements-dev.txt` is the runtime lock plus the test, lint and type-check tools.

Frontend, from `frontend/`:

```bash
cd frontend
npm ci
npm run dev
```

The Vite dev server listens on <http://localhost:5173> and forwards `/api` to the backend on
`localhost:8000`; set `VITE_DEV_API_PROXY_TARGET` to use another backend. Run npm commands
from `frontend/`, the only Node package in the repository.

## Load demo data

Two synthetic families come with the repository; [demo/README.md](../demo/README.md) says
what they contain and how to load them.

## Stop and reset

```bash
docker compose down      # stop; the data stays
docker compose down -v   # stop and delete the local Postgres and ClickHouse data
```

After `down -v`, the next start makes the database again from empty and re-runs the reference
bootstrap. Until the release candidate a Postgres schema change is an edit of a baseline, and a
database made from the earlier baselines is not migrated: its start is refused ("The database was
made from other baseline files than this version's"). Reset with `docker compose down -v` and
import the test data again ([database.md](database.md#schema-migrations)).

### Upgrading the ClickHouse image

When the ClickHouse image changes, the next start upgrades the `clickhouse_data` volume in
place, and the older image may then fail to read it. Stop the stack cleanly first
(`docker compose stop`; ClickHouse gets five minutes to finish its merges). The local data is
synthetic and can be imported again; to keep it anyway, copy the volume before upgrading.

## Troubleshooting

Check the containers and their logs:

```bash
docker compose ps
docker compose logs backend --tail=100
docker compose logs import-worker --tail=100
docker compose logs postgres --tail=100
docker compose logs clickhouse --tail=100
```

Check the backend's connection settings without printing any secret:

```bash
docker compose exec -T backend printenv | grep -E '^(APP_ENV|POSTGRES_(HOST|PORT|DB|USER)|CLICKHOUSE_(HOST|HTTP_PORT|DATABASE|USER))='
```

- **"Refusing to start … with missing or weak secrets"** — `APP_ENV` is not `development`
  and a secret still holds a placeholder; see [First-time setup](#first-time-setup).
- **"The database was made from other baseline files than this version's"**, **"… which this
  version of CoGA does not have"** or **"… holds … table(s) in its public schema but no schema
  ledger"** — your local Postgres was made by another branch or build. The data is synthetic:
  reset (`docker compose down -v`) and import it again
  ([database.md](database.md#schema-migrations)).
- **The web app cannot reach the API** — the backend is still starting or keeps restarting;
  read its log.
- **Families, samples or users look wrong** — that data is in Postgres; look for schema errors
  near the start of the backend log.
- **Variants do not list or import** — the cause is usually in an assembly's ClickHouse
  tables. An admin can check them under Administration → ClickHouse tables & operations
  (`/admin/operations/clickhouse`): table status, the last result of the scheduled integrity
  check, an integrity check to run now, and buttons to create missing tables, rebuild the
  small-variant gene index and optimize the tables. The API offers the same:
  - `GET /api/admin/clickhouse/variants` lists the assemblies;
  - `GET /api/admin/clickhouse/variants/integrity-monitor` returns the scheduled check's last
    result per assembly;
  - under `/api/admin/clickhouse/variants/{assembly_name}/` are `ensure`, `optimize` and
    `rebuild-small-variant-gene-index` (POST) and `integrity` (GET).
