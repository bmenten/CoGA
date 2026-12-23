# Application Scheme

How CoGA is put together: its parts, which database holds what, what happens on a request
and at startup, and where to find the code. Every table is in [database.md](database.md); the
Google Cloud setup is in [deployment-gcp.md](deployment-gcp.md).

```mermaid
flowchart LR
    UI["React frontend<br/>workspace, explorers, tracks, admin"] --> API["FastAPI routers under /api"]

    API --> AUTH["Auth + project-scoped access"]
    API --> META["Families, samples, pedigrees"]
    API --> VAR["Variant queries<br/>family-scoped + cross-project explorer"]
    API --> GENE["Genes, HPO, panels, Monarch"]
    API --> REF["Reference data"]
    API --> REVIEW["Review, classification, sign-out"]
    API --> IMPORT["Uploads + family-package import"]

    AUTH --> PG["Postgres"]
    META --> PG
    GENE --> PG
    REF --> PG
    REVIEW --> PG
    REVIEW --> CH["ClickHouse"]
    VAR --> CH
    VAR --> PG
    IMPORT --> PG
    IMPORT --> CH

    IMPORT --> FS["Mounted folders<br/>packages, BAM/CRAM, reference files"]
    REF --> FS
    AUTH -. "account mail" .-> MAIL["Mail server<br/>SMTP_HOST"]
    META -. "assignment mail" .-> MAIL

    JOBS["Startup + background workers<br/>schema, seeds, reference bootstrap,<br/>gene refresh, audit + UI-event writers,<br/>ClickHouse integrity check"] --> PG
    JOBS --> CH

    IMPORT -. "queued jobs" .-> WORKERS["Import-worker processes, or the API's own:<br/>package imports, import watcher,<br/>carrier summary, ancestry PCA"]
    WORKERS --> PG
    WORKERS --> CH
    WORKERS --> FS
```

## Storage boundary

Postgres is authoritative for metadata and state, ClickHouse for variant payloads.

- **Postgres** holds the users and their project access; species, assemblies, chromosomes,
  genes and the other reference data; families, samples, pedigrees and their projects;
  reviews, classifications, tags and filter presets; repeat expansions, Paraphase results and
  the NIPT artifact list; gene panels, HPO and Monarch data; the sequencing-QC limits and
  their append-only change history; the ranking cache; the source records of the interval
  tracks; and the traceability records: the annotation manifest, the append-only,
  hash-chained clinical audit and sign-out tables, and the integrity anchors. The schema is
  five baseline files in `backend/db/schema/postgres/` (`01_access.sql` to `05_grants.sql`),
  which Alembic revision `0001` in `backend/db/migrations/versions/` applies to an empty
  database; the ledger table `alembic_version` records the revision and `schema_baselines` the
  baselines' digest ([database.md](database.md#schema-migrations)).
- **ClickHouse** holds, for each assembly, the small variants (details, annotations and their
  indexes, the per-sample calls in `entries`, and per-family summaries), the structural
  variants and CNVs, and the interval tracks: coverage, a capture panel's per-target
  coverage, copy-number segments, APCAD, PCF APCAD segments, an embryo's APCAD segregation
  (from the PGT pipeline's table) and haplotypes. The SQL file in
  `backend/db/schema/clickhouse/` only creates the database. `clickhouse_variant_ddl.py`
  and `clickhouse_interval_tracks.py` create an assembly's tables at its first use.

[database.md](database.md) lists every table and the file that defines it. Metadata IDs are
UUIDs.

### Storage identity

A variant is known everywhere by its variant ID, a string that depends neither on the storage
nor on the callset. Reviews, classification evidence snapshots, the ranking cache and the
SV→gene index attach by it. A ClickHouse row is one callset's call of one variant, in one
family and one project: its sort key ends with the callset (`source`). So a direct and an
imputed call of one variant, or two callers' calls of one SV, are separate rows, and a part
merge keeps both. The diagnostic lists show the direct call; the SV list shows an SV once per
caller. The sort keys and how storage keys are built are in
[database.md](database.md#row-identity).

## Runtime flow

1. The browser calls the API under `/api`. Locally the frontend server (or the Vite dev
   server) forwards these calls to the backend; on Google Cloud the load balancer sends `/api`
   to the backend service.
2. The backend identifies the user and checks the requested family, sample or project
   against the user's projects in Postgres.
3. Metadata, reference, gene, HPO and panel endpoints, and the Gene Explorer, read Postgres
   only.
4. Variant endpoints read the family's records from ClickHouse and join the review state
   (classifications, tags, notes) from Postgres. The Global Small Variant Explorer counts
   carriers from the variant carrier summary (`SNV_INDEL/carriers`,
   [database.md](database.md#the-variant-carrier-summary)): per variant, what each family of
   the projects the user can access adds, counting the calls of the members the family shows
   (its active members, read from Postgres), as the family search does. Its gene, transcript
   and cohort-frequency views read the same rows joined to their own annotation.
5. Uploads and package imports write metadata to Postgres and the variant and interval rows
   to ClickHouse. They record each source file with its SHA-256 checksum.
   - Package sources are read from local folders under `FAMILY_IMPORT_ROOTS`, where they lie: a
     share or a bucket is mounted as a folder (on Google Cloud, a read-only Cloud Storage volume).
     The backend serves the genome browser's alignments (BAM/CRAM), signal tracks and the QC
     report from the package folder the import read.
   - The import watcher looks into the watched import folders (`FAMILY_IMPORT_WATCH_ROOTS`,
     `<watched folder>/<project>/<package>`) every `FAMILY_IMPORT_WATCH_INTERVAL_SECONDS` for
     packages a pipeline delivered with their package file `coga-package.json`. It checks each new
     one beside its rounds (`FAMILY_IMPORT_WATCH_CHECKS` at a time, the smallest first), lists it
     as a delivery and imports nothing until a person approves it
     ([data-import.md](data-import.md#watched-import-folders)).
   - Writes of one family's variants (uploads, package imports, and the admin, PED and
     structure-change deletes) run one at a time. Each holds the family's write lock in
     Postgres from its first read of the rows it replaces until it commits, whichever worker
     or process runs it ([database.md](database.md#one-write-at-a-time-per-family)).
6. Sign-out freezes the report's content, with the software and reference versions, into an
   append-only, hash-chained record ([clinical-traceability.md](clinical-traceability.md)).
7. Mail goes out only through the mail server `SMTP_HOST` names (`services/outgoing_mail.py`):
   to the administrators about an account that waits for approval, to a user whose account an
   administrator activates, to the user a family is assigned to, to the other party of an analysis
   handed over for sign-out or sent back, and the test of the
   account-request mail an administrator sends to the administrators
   (`POST /api/auth/account-request-mail/test`). Without `SMTP_HOST` no mail goes out.

## Startup and background work

On start the backend (`backend/app/main.py`):

1. waits for Postgres, migrates its schema (an empty database made from the baseline files, a
   database another version or other baselines made refused, then the revisions its ledger
   lacks) and makes sure the admin user exists. With
   `POSTGRES_RUN_SCHEMA_MIGRATIONS_ON_STARTUP=false` it skips this and only reads the ledger and
   the baselines' digest: it refuses to start unless the database is at its own schema revision
   and baselines
   ([database.md](database.md#schema-migrations)). This lets the schema be applied separately
   and the API run as the restricted database role
   ([db-runtime-role-runbook.md](db-runtime-role-runbook.md));
2. starts the writers for the audit log and the UI events;
3. loads the reference data:
   - seeds the built-in repeat catalogue, and refuses to start unless the STRchive file is the
     shipped release byte for byte ([data-import.md](data-import.md#the-strchive-release));
   - makes sure GRCh38 exists, with its cytobands (from UCSC, or the shipped backup when UCSC
     cannot serve them) and gene loci (from GENCODE, or the UCSC gene track when GENCODE cannot
     be fetched), and imports T2T-CHM13 when `REFERENCE_BOOTSTRAP_T2T` is set;
   - loads the HPO ontology if none is loaded (HPO's newest release, downloaded; the vendored
     release as the backup), and Monarch's newest release if no Monarch data is loaded
     (`REFERENCE_BOOTSTRAP_MONARCH`);
   - loads GRCh38's segmental duplications from the shipped file, into a GRCh38 assembly only;
   - queues the first gene-reference sync when no gene information is cached (with or without
     the local dbNSFP gene file), or when the file is there and no cached gene was synced with
     it;
4. waits for ClickHouse and creates the database; drops the backup tables of
   `overwrite` imports that no running import owns (left by one whose process stopped;
   [database.md](database.md#clickhouse-tables)); for a GRCh37 or GRCh38 assembly that has none
   yet, queues the clinical CNV knowledgebase build, the load of the pinned DGV release and the
   load of ClinVar's newest weekly release (which ClickHouse stores), in the background
   (`REFERENCE_BOOTSTRAP_CLINICAL_CNVS`, `REFERENCE_BOOTSTRAP_DGV`,
   `REFERENCE_BOOTSTRAP_CLINVAR`); and starts the scheduled ClickHouse integrity check and, with
   `CLINVAR_WEEKLY_LOAD`, the daily check for a newer ClinVar release
   ([data-import.md](data-import.md#clinvar)) and, with `GENE_PENETRANCE_WEEKLY_LOAD`, the
   weekly load of the genes known for incomplete penetrance
   ([data-import.md](data-import.md#genes-with-incomplete-penetrance));
5. starts the gene-reference refresh worker and the family-package import workers
   (`FAMILY_IMPORT_WORKER_COUNT`; with 0 it starts none and leaves the jobs to
   [import-worker processes](#import-worker-processes), as Docker Compose does). With import
   workers it also starts the ancestry PCA worker, the variant-carrier worker and, when
   `FAMILY_IMPORT_WATCH_ROOTS` names a folder, the import watcher.

All of this runs inside the one uvicorn process that serves the API.

### Import-worker processes

`python -m app.import_worker` ([import_worker.py](../backend/app/import_worker.py)) runs the
family-package import workers in a process of their own, without the API: it serves nothing and
listens on no port. Docker Compose runs it as the `import-worker` service, from the backend's
image with the backend's settings and its `/data`, and starts the API with no import worker
(`FAMILY_IMPORT_WORKER_COUNT=0` on the `backend` service). Each replica is one process running
`FAMILY_IMPORT_WORKER_COUNT` jobs at a time (1 by default); `IMPORT_WORKER_REPLICAS` (1 by
default) sets how many replicas run. On Google Cloud it is the `coga-import-worker` Cloud Run
worker pool (`terraform/import-worker.tf`, `import_worker_instances`), and the API service sets
`FAMILY_IMPORT_WORKER_COUNT=0`. The process also runs:

- the worker of the exploratory ancestry PCA ([ancestry-pca.md](ancestry-pca.md)), which queues
  a projection for each family whose stored genotypes changed and reads them at the reference
  markers;
- the variant-carrier worker, which every 5 s brings the Variant Explorer's carrier summary up
  to date for each family a write or a member or project change has left behind
  ([database.md](database.md#the-variant-carrier-summary));
- the import watcher, when `FAMILY_IMPORT_WATCH_ROOTS` names a folder. One watcher looks at a
  time, whichever process runs it: it holds a Postgres advisory lock on a connection of its own.

The API runs these workers only when it runs import workers itself.

On start it makes the checks the API makes before its workers run, and nothing else:

1. waits for Postgres and refuses to start unless the database is at this version's schema
   revision. It never migrates; Compose starts it once the backend, which migrates, is healthy;
2. waits for ClickHouse and creates the database when it is missing;
3. drops the backup tables of `overwrite` imports that no running import owns;
4. starts its workers.

On SIGTERM (`docker compose stop`) or SIGINT it stops its workers as the API's shutdown does,
closes its database clients and exits 0. An import it was running stops where it is; the next
worker to look takes the job over once its heartbeat is stale
([data-import.md](data-import.md#the-import-job)). A start that fails, or a worker that ends by
itself, exits 1, and Compose starts the process again. With `FAMILY_IMPORT_WORKER_COUNT=0` it
refuses to start (exit 2).

Workers in all processes share state only through Postgres, so it holds across processes and
hosts as it does within one process:

- the claim of a job (`FOR UPDATE SKIP LOCKED`: one worker per job);
- its heartbeat, stamped and judged stale by the database's clock, and the end of a job whose
  heartbeat went stale;
- the family's variant-write locks: advisory locks on the import's own connection, which
  Postgres releases with it ([database.md](database.md#one-write-at-a-time-per-family)).

The context variable those locks keep only spares the import's own tasks from taking locks
they already hold; another process never sees it, so it takes the locks. An import's self-stop
and its check of the locks' connection run in its own process. The clinical audit trail and
the pedigree's structure versions an import writes go in its own transactions, each chain
under its family's advisory lock; the API audits the request that queued the job. A worker
logs each job it claims with its worker ID, which starts with its process ID. A job's record
names its worker only while the job runs.

Measured with two synthetic one-sample families of 30,000 records each (three VEP CSQ entries
per record), imported at once into Postgres 16 and ClickHouse 26.8 containers, on a shared
10-core machine (load average 11 to 15 from other work); three runs, in both orders:

| Layout | Both families imported | CPU time of each process |
| --- | --- | --- |
| One process, two workers | 25 to 33 s (median 29 s) | 18 to 21 s |
| Two processes, one worker each | 19 to 21 s (median 20.5 s) | 11 s |

The one process used about two thirds of its one core and waited on the databases for the
rest, which its two workers already overlap. The gain grows with an import's share of CPU work
and with the cores left free.

## Performance

The API and the refresh worker share the process's one event loop, as do the import workers
when the API runs them ([import-worker processes](#import-worker-processes) run them apart).
CPU work that a request or an import runs on the loop holds every other request until it ends.
So these run in a worker thread (`asyncio.to_thread`), with their queries and writes on the
loop, each giving the result it would give on the loop:

- **Sample QC**: the read of the sampled sites' genotypes, their parse (each distinct genotype
  string parsed once), the checks (relatedness over every pair, Mendelian, sex) and the
  contamination estimate. Each worker
  process keeps its last 64 reports (`sample_integrity_service._KEPT_REPORTS`,
  `kept_computations`): one is served only while the family's small-variant data version and
  every other input, read again for each request, are those it was computed from (the family's
  members, their recorded sex, roles and stored ngs-bits sex, the relationships, the analysis
  and its callsets, the projects, a sign-out's scope, the NIPT checks), and a report one of
  whose reads failed is never kept. On a synthetic family of 5 million sites, a fresh report
  took a median 3.7 s for four samples and 9.5 s for ten; a kept one 6 and 15 ms.
- **Small-variant VCF uploads and imports**: the file is read and its lines parsed a batch at a
  time (`variant_upload_files._read_off_the_event_loop`), and each batch's rows are built for
  the insert. The loop awaits each insert and progress report before the reader reads on, so an
  upload holds one batch. A cancelled upload waits for its reader's batch before it
  cleans up. The family's write lock, the check of a file before it replaces stored rows and the
  upload's mark work as for any other write.
- **NIPT analysis**: the analysis of the family's whole callset (`nipt_service._analyse_family`).
  A sign-out's Sample QC and NIPT section read it once per snapshot
  (`nipt_service.SharedNiptAnalysis`), and each worker process keeps it between requests
  ([below](#monogenic-nipt-analysis)).

Measured on synthetic data with Postgres and ClickHouse faked (each ClickHouse write awaits
2 ms), with the work on the loop and in a worker thread in turn, on a shared 10-core machine (Python 3.13), median of 6
runs. The longest stall is the longest wait of a coroutine that wakes every millisecond:

| Work | On the loop: time / longest stall | In a worker thread: time / longest stall |
| --- | --- | --- |
| Sample QC of ten samples (90,000 autosomal and 20,000 chrX sites) | 2.90 s / 2.90 s | 1.28 s / 0.05 s |
| VCF upload of 50,000 records (a trio, VEP-annotated, gzipped) | 9.4 s / 0.21 s, 50 stalls over 50 ms | 9.5 s / 0.04 s, none over 50 ms |
| NIPT sign-out snapshot of 50,000 sites | 1.74 s, the analysis run twice | 0.95 s, run once |

Both gave the same results: the frozen Sample QC, every row written, every
progress report, and the record's Sample QC and NIPT section. What is left of a stall is a
garbage collection, which stops every thread.
[clickhouse-scale-benchmark.md](clickhouse-scale-benchmark.md) measures how ClickHouse storage
and queries scale towards 1,000 whole genomes, where they fail and the hardware they need. Not
done:

- the refresh worker in a process of its own;
- the ranked view's limit of 5,000 SVs, which a family with more than 50,000 SVs can reach: a
  gene panel on the SV page keeps every SV it matches, not only those among the
  first 50,000.

### Postgres connections

A request's Postgres session is opened by its first dependency that reads Postgres (the
sign-in check) and closed when the request ends (`get_postgres_session`, `core/postgres.py`).
Each API process has one connection pool (`POSTGRES_POOL_SIZE` plus `POSTGRES_MAX_OVERFLOW`
connections, 15 by default); a request that finds none free waits up to
`POSTGRES_POOL_TIMEOUT` seconds and then fails.

- **A reading request** (GET, HEAD, OPTIONS) gets a `ReadingRequestSession`. Whenever the
  request waits on something other than its next statement, such as a ClickHouse read, the
  session commits a transaction that holds nothing, which gives the connection back to the pool;
  the next statement takes one again. Statements in a row keep their connection. So the request
  holds a connection while Postgres answers it, not while it waits on ClickHouse. The rule, and
  why the commit changes nothing the request reads, is in
  [database.md](database.md#a-reading-request-gives-its-connection-back-while-it-waits).
- **A request that changes something** (POST, PUT, PATCH, DELETE) gets a plain session: its
  transaction runs from its first statement to its commit, as the route makes it, with its
  locks (the family's write lock, the sign-out's chain locks, the import lock).

So the pool bounds the number of reading requests that run Postgres statements at the same
moment, not the number of searches waiting on ClickHouse. The pool still bounds the writes, and
a reading request that runs a statement while the pool is full waits for a connection. A reading
request pays one more statement (the check) for each wait, and a commit in place of the
rollback that ends it; measured on the e2e stack, the family page, a family's small-variant
page and the family list each run one statement more, with the same number of transactions,
in the same time within the run-to-run spread.

`test_e2e_postgres_connection_released.py` fires six family searches at once at a pool of two
connections, with every ClickHouse read held until all six wait on ClickHouse: all six wait at
once, with no connection checked out, and answer.

### Variant Explorer gene and transcript views

A gene or transcript view sums every variant its filters keep in the carrier summary, joined to
the variants' own annotation window by window, before it sorts and pages. Each worker process
keeps the sums of its last views (`kept_computations`, [database.md](database.md#the-variant-carrier-summary)),
each for exactly the projects in scope and the inputs it was read with, while the carrier
summary's cohort fingerprint is unchanged: the next page and another sort read the kept sums.

### Monogenic NIPT analysis

Every NIPT view reads the family's analysis of its whole callset, and a plasma's per-sample
Mutect2 callset holds every low-level call. Each worker process keeps its last 8 analyses
without their records (`nipt_analysis_cache`, [monogenic-nipt.md](monogenic-nipt.md)): a view
whose inputs are unchanged reads the kept analysis, and views that ask at once (the NIPT page's
summary and variant list) share one computation. The computation reads the records without their
annotation, takes each stored row out of the query's result as its record is built
(`clickhouse_family_small_reads._drained`), and observes the records one at a time.

Measured on the synthetic demo NIPT family with 1.55 million low-level plasma rows added
(plasma-only calls, 2 to 10 alt reads of 1,000), against Postgres 16 and ClickHouse 26.8
containers on a shared 10-core machine; the memory is the Python process's peak:

| View | Computing the analysis | Reading the kept analysis |
| --- | --- | --- |
| Summary | 50 to 53 s, 3.9 GB | 0.0 s |
| Variant list, first page | 54 s, 3.8 GB | 1.6 to 1.8 s |
| Summary and variant list at once | 54 s, 3.9 GB: one computation | |

Of a computation, the read of the records takes 26 to 28 s (ClickHouse 17 to 20 s of it), and
their observation and analysis 10 to 20 s.

### Small-variant import

A whole-genome SNV import took 2 h 49 min (the public GIAB HG002 long-read package: 10.76
million records, 5.37 million stored, about 530 a second). It was profiled with a synthetic,
seeded VCF shaped like that callset: one sample, DeepVariant's RefCall and NoCall records
(half of them) left out, VEP CSQ entries (2.8 per stored record). It ran through the package
import as the import worker runs it, into its own Postgres 16 and ClickHouse 26.8 containers.
Of a 200,000-record import (100,000 stored, 50 s), reading the lines and their CSQ entries took
12 s, building the five tables' rows 19 s and the inserts 18 s, one after the other. Three
measures save time, none changing what is stored:

- each annotation is read once for its `annotations` row and its variant's `annotation_index`
  and `gene_index` rows, and serialized once for both hashes;
- a CSQ or ANN entry is read by the alias tables narrowed to the fields its header declares;
  a record's INFO without an annotation field is not read;
- the variant tables are written as synchronous inserts
  ([database.md](database.md#inserts-are-synchronous)), so no batch waits for ClickHouse's
  async-insert timer.

Without and with the three measures, on the same 1,000,000-record file (500,004 records stored),
on a shared 10-core machine that other work was loading:

| | Without | With |
| --- | --- | --- |
| Time | 394 s | 179 s |
| CPU time of the process | 238 s | 127 s |
| Records stored a second | 1,270 | 2,790 |
| ClickHouse's time answering the inserts | 107 s, 45 s of it async-insert flushes | 27 s |
| Event-loop lag, 99th percentile / longest | 51 ms / 594 ms | 35 ms / 357 ms |

Every table held the same rows without and with them (the count and a checksum of each, leaving
out the run's family and project UUIDs and the write times). The progress reports, the
dataset's summary and the job log were the same too. The check fixes `PYTHONHASHSEED`: the
annotation index's effect and ClinVar term arrays are gathered from Python sets, so their order
follows the process's hash seed.

What is left is CPU. The imports of one process share its one GIL (Python's global interpreter
lock), so together they use one core, whatever `FAMILY_IMPORT_WORKER_COUNT` says; in the API's
process they share it with the requests too. So the import workers run in
[import-worker processes](#import-worker-processes) of their own, one core each, and the API
runs none (Docker Compose and the Google Cloud Run import-worker pool). A process pool inside one import would
speed up that import alone, and would end the reader's one-batch bound (above).

### Interval-track import

The interval tracks, like the variant tables, are written as synchronous inserts
([database.md](database.md#inserts-are-synchronous)), so they do not wait for ClickHouse's
async-insert timer. A synthetic, seeded package went through the package import, into its own Postgres 16 and
ClickHouse 26.8 containers. It held:

- three long-read genomes, each with HiFiCNV's depth bigWig (1.5 million 2 kb bins), MAF bigWig
  and copy-number bedGraph, a coverage BED (10 kb bins) and an APCAD BED (a million sites);
- six shallow PGT samples with WisecondorX and QDNAseq bins (100 kb), WisecondorX segments and
  a small APCAD BED.

That is 10.4 million rows in 213 inserts. As async inserts, 110 of them go into the buffer;
the others, over 10 MiB each, never do.

Async and synchronous inserts, three runs each, one after the other, on a shared 10-core machine
that other work was loading (load average 12 to 20):

| | Async inserts (median) | Synchronous inserts (median) |
| --- | --- | --- |
| Time | 287 s (238–373) | 211 s (169–236) |
| CPU time of the process | 127 s | 123 s |
| Time the import waited for the interval inserts | 105 s | 68 s |
| ClickHouse's time answering them | 55 s, with 110 async-insert flushes | 30 s, no flush |

The same package at a twentieth of its rows (520,254 rows in 42 inserts, 37 of them buffered
as async inserts) took 25.8 s with async inserts and 16.2 s with synchronous ones. Every run
stored the same rows (the count and a
checksum of each track's rows per sample, with the run's family and sample UUIDs mapped to
their IDs and the write times left out), and the same `sample_interval_track_sources` records,
dataset summaries and job log. Each run made one part per insert, either way.

## Main code areas

Backend, under `backend/app/`:

- `core/` — shared runtime code: settings, the Postgres and ClickHouse clients, Microsoft
  (Azure) and CAS sign-in, logging, the family folders, and timeouts and retries for outbound
  requests.
- `routers/` — the API, registered in `routers/__init__.py`.
- `services/access_control.py`, `services/family_metadata_context.py` — the project-scoped
  access check every family and sample request passes, with each member's level (an analyst
  reads and changes the project's records, a reader only reads them).
- `services/metadata_service.py` — families, samples and projects;
  `services/family_catalog.py` — the catalogue the dashboard and the Projects page read: the
  projects with their family and sample counts, and the families a page at a time, searched,
  filtered, scoped to the user's projects and ordered in SQL, each with its analyses and their
  latest signed version.
- `services/clickhouse_family_variants.py` (the family variant pages and exports), the
  `services/clickhouse_family_*.py` modules it calls (panels, annotations, ranking, cfDNA, small
  reads, SV search and the rest), `services/clickhouse_variant_queries.py` (the assembly) and the filter modules it builds on
  (`services/small_variant_*.py`, `services/structural_variant_*.py`, `services/variant_query_common.py`,
  `services/variant_record_builders.py`) — family-scoped variant queries and filters; `services/variant_explorer_service.py` — the
  cross-project explorer, and `services/variant_carrier_summary.py` its carrier summary;
  `services/variant_ranking_cache.py` — the phenotype-prioritised ranking cache.
- `services/family_package_*.py` — the folder-based family-package import;
  `services/import_watcher*.py` — the watched import folders;
  `import_worker.py` — its workers in a process of their own;
  `services/variant_upload_service.py` (small variants: `variant_upload_files.py` reads the file,
  `haplotype_block_storage.py` writes imputed genotypes' haplotype blocks),
  `services/structural_variant_upload.py` and `services/bed_service.py` — single-file uploads;
  `services/family_variant_write_lock.py` — one write at a time to each family's variants.
- `services/acmg_points.py`, `services/cnv_acmg_points.py` — ACMG/AMP scoring for small
  variants and CNVs.
- `services/annotation_manifest_service.py`, `services/classification_drift_service.py`,
  `services/report_signout_service.py`, `services/clinical_audit_service.py`,
  `services/hash_chain.py`, `services/integrity_anchor_service.py` — traceability and
  sign-out.
- `services/nipt_*.py` — monogenic NIPT; `services/ccnv_output.py` and
  `services/family_package_ccnv.py` — a conventional NIPT's ccnv output;
  `services/haplotype_lineage_service.py` and
  `services/phased_marker_service.py` — PGT haplotypes; `services/sample_integrity_*.py` —
  sample QC.
- `services/gene_metadata_service.py`, `services/hpo_service.py`, `services/monarch_*.py` —
  the Gene Explorer, HPO and Monarch.
- `services/repeat_expansion_pg.py`, `services/paraphase_pg.py`,
  `services/mitochondrial_analysis.py` — repeat expansions, Paraphase and mtDNA.
- `services/outgoing_mail.py` — the mail CoGA sends.

Frontend, under `frontend/src/`: `pages/` for the screens, `components/visualizations/` for
the tracks and plots, `lib/api.ts` and `lib/apiPath.ts` for API calls, and `content/docs/` for
the in-app user guide and reference docs.
