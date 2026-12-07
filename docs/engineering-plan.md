# Engineering plan: scale, redundancy and clean-up

The engineering work that keeps CoGA correct, fast and small as the database grows to thousands
of families. It lists what a whole-codebase review found and could not be settled by a small,
behaviour-preserving change. Defects and decisions that block a release stay ranked in
[open-issues.md](open-issues.md); this plan refers to them by ID where they overlap (OPS-9 for
scale, SEC-6 for the request audit).

Every item names where the code is, what is wrong, and the approach. "Decision" marks an item
that changes behaviour, the API contract, the schema or the signed record and therefore needs
the owner (or QA) before work starts. Nothing here was measured on the real stack: the scale
items rest on the SQL, the sort keys and [clickhouse-scale-benchmark.md](clickhouse-scale-benchmark.md),
and each one starts with a measurement under OPS-9.

## Order of work

| Wave | What | Why first |
|---|---|---|
| 1 | Section 1 (correctness decisions) | Wrong or missing results, however rare |
| 2 | 2.1 project catalogue, 2.2 connection pool, 2.3 cancelled searches, 2.12 compression and memory | Every page load pays for these; they fail first as families are added |
| 3 | 2.4 family search, 2.5 ranking cache, 2.6 SV search, 2.7 NIPT | The pages analysts wait on |
| 4 | 2.8 Explorer, 2.9 writes and import, 2.10 audit tables, 2.11 other reads | Cohort-wide and background work |
| 5 | Sections 3 to 5 (schema, legacy, redundancy) | One module per PR, no behaviour change |

## 1. Correctness: decisions needed

| Item | Where | What happens | Approach | Decision |
|---|---|---|---|---|
| `snv.vcf_sample` on a multi-sample VCF | `family_package_common.py` (`resolve_vcf_sample_id`, `vcf_sample_alias_map`), `family_package_datasets.py` | A declared sample that is a family member is returned for every column, so a trio VCF with `vcf_sample` set maps mother and father onto the declared sample | Honour the declared sample only for a single-column file (as `per_sample_vcf_column` does); refuse in validation and in the loader when two columns resolve to one sample; test with a trio VCF | Owner: refuse or ignore |
| SV gene filter | `clickhouse_variant_queries.py` (`_structural_record_matches`, `_fetch_gene_regions_for_terms`) | A hit must overlap the gene's locus and the annotation must name the typed term, so a search by Ensembl ID or transcript accession returns nothing, and an overlapping SV whose annotation lacks the symbol is dropped | Follow the panel rule (overlaps the locus or the annotation names it) in SQL and in the record filter; never compare an ID or accession with symbols | Owner |
| Locked NIPT diagnostic candidates | `nipt_service.py` (`_scoped_diagnostic_candidates`), `signed_record_nipt.py` | The first 5,000 rows of the scope are read in genomic order before the locked criteria apply; a capped list does not hold back sign-out | (1) a capped list becomes a sign-out concern; (2) pre-filter in SQL on the criteria's outer bounds, after showing that the class of a kept row never depends on a dropped one | Owner, lab director |
| Family in no project | `family_structure_service.py` (clear and replace paths) | The assemblies to delete on are found through `family_projects`; a family in no project keeps its ClickHouse variants and tracks when its data is cleared or replaced | One helper "assemblies holding this family's ClickHouse data" used by the counts, the clear and the replace | Developer |
| Explorer carrier dialog | `variant_explorer_service.py` (`get_variant_carriers`), `VariantCarrierModal.tsx` | The row counts persons; the dialog sums (family, sample) pairs, so a person in two families counts twice | Count the dialog's totals per person through `same_individual.person_of` | Owner: wording |
| Sign-out snapshot isolation | `report_signout_service.py` | The snapshot is built from many READ COMMITTED statements with no lock against a review saved at the same moment | A family review-state advisory lock (shared for saves, exclusive for sign-out), or one REPEATABLE READ transaction | Owner, QA |
| Compound-het pair review | `FamilySmallVariantsPage.tsx`, review dialog | The page shows stored pair reviews but no component can create or edit one | Add the entry point or remove the path | Owner |
| Saved SV preset with prioritisation off | `structuralVariantSearch.ts` (preset payload) | Loading a preset saved with phenotype prioritisation off turns it back on: the stored payload holds no explicit off value | Store the off value in the preset payload | Owner: stored preset format |
| Table sort | `SmallVariantTable.tsx`, `smallVariantResultUtils.ts` | A column sort orders only the 100 rows of the page; nothing says so | Say it on the header now; a server-side sort is a new parameter and query | Owner |
| Classification drift | `classification_drift_service.py` (`_evidence_values`) | A snapshot that lacks an evidence group reads as current, although the writer always writes every group | A missing group or transcript makes the snapshot unreadable, not current | Developer |
| Endpoints no client calls | `routers/lookups.py`, `routers/families.py` (`PUT …/members/batch`), `routers/panels.py` (`GET …/versions/{version}`), `routers/admin.py` (`GET /admin/data`), the family-scoped tag write routes in `families_small_variants.py` | Routes kept alive only by tests; some are named in TF-09b | Decide per route; remove the route, its schema, its tests and its TF-09b reference together | Owner, QA |
| `derived_data_status.hpo_annotations` | `hpo_service.py` | Written on every phenotype edit, read nowhere | Remove the marker or give it a reader | Owner |
| UI-event bodies stored twice | `middleware/request_logging.py` | `POST /api/ui-events` bodies are also kept, unmasked, in `audit_log_events.request_body` | Record a placeholder (count and bytes) for this route | Owner, DPO (with SEC-6) |
| Raw file download | `RawFileProvenanceTable.tsx`, `routers/admin.py` | The browser buffers a multi-GB source file in memory before saving | A native download through a short-lived, single-use URL | Owner, security |

## 2. Scale

### 2.1 The project catalogue

`GET /projects` (`metadata_service.list_project_dashboards`) returns every project with a full
family record (members, relationships, pedigree, metadata) for every family, unpaginated.
`useProjectCatalog` calls it from the breadcrumbs, the case header and `useFamilyReference` on
every family page, only to read one family's project and assembly; the admin pickers read `id`
and `name`. The dashboard (`ProjectCatalogWorkspace.tsx`) also calls `GET /families`, which
returns every family again.

- A light project list (id, name, assembly, read-only flag, counts) for breadcrumbs, pickers and
  reference lookups.
- A family's project and assembly come from `GET /families/{id}`.
- One paginated, server-searched family list with a slim row; a project's families load when its
  row is opened. The second `/families` call goes.
- API contract and generated types change. Decision: paging and search of the catalogue.

### 2.2 Postgres connections

`core/postgres.py` creates the engine with SQLAlchemy's defaults (5 connections, 10 overflow,
30 s wait, no pre-ping) and no setting. Each request keeps its session, opened by the user
lookup, for its whole life, ClickHouse time included, so one API process serves 15 concurrent
authenticated requests and then queues.

- `POSTGRES_POOL_SIZE`, `POSTGRES_MAX_OVERFLOW`, `POSTGRES_POOL_TIMEOUT`, pre-ping and recycle as
  settings, in `.env.example` and the VM tuning table, sized against `max_connections` across
  API and import-worker processes.
- Release the connection before a long ClickHouse read in the variant, SV, NIPT and Explorer
  routes. Review each route: advisory-lock and write paths keep their transaction.

### 2.3 Searches nobody waits for

`lib/queryClient.ts` sets no `retry`, so a failed request, a 404 or a 110 s ClickHouse timeout
included, is sent three more times. Only the track charts pass React Query's `signal`; a
superseded list search keeps running in ClickHouse.

- A global retry rule: never retry a 4xx, retry a network or 5xx error once.
- Pass `signal` in the small-variant, SV and Explorer list queries.
- Server side: stop the ClickHouse query when the client is gone (a `query_id` per request and
  `KILL QUERY`, or the driver's cancellation).
- `core/clickhouse.py`: on a transient error the retry closes the shared client and waits for
  every other in-flight query; close the old client in the background instead.

### 2.4 Family small-variant search

| Item | Where | Approach |
|---|---|---|
| Each native page reads up to 10,001 full records with annotation JSON to count genes | `clickhouse_family_variants.py` (`_small_variants_native_page`) | A narrow read (key, annotation set, gene symbols), or keep the gene total per (filters, data version); run page, count and gene count concurrently |
| `family_members_without_calls` scans the family twice per list request | same module, `routers/families_small_variants.py` | Keep the answer per (family, analysis, source, data version) |
| A family in two projects recounts its summary live on every request | `_fetch_small_variant_summary` | Read the kept summary rows of all visible projects and combine them. Decision: confirm the per-project copies are always identical |
| The list groups every matching row's 23-column tuple before taking one page | `_fetch_small_variant_rows` | A two-stage read when a limit is given: keys first, wide columns for the page |
| Variant summary: one full scan per trio, all at once (OPS-9) | `family_variant_statistics.py` | Count every trio in one pass; keep the result per data version |
| The position bound on the filter-transcript lookup, the `xpos` bounds of the X-linked mode and the intervals filter, and the narrowed call arrays of a sample filter are row-identical in the parity tests; their gain is unmeasured | `clickhouse_variant_queries.py`, `clickhouse_family_variants.py` | `EXPLAIN indexes = 1` and timings on a loaded instance (OPS-9) |
| The chain-head reads of the audit, sign-out and pedigree chains compare with `=`; index use is unconfirmed | `clinical_audit_service.py`, `report_signout_service.py`, `family_structure_audit.py` | An integration check with `enable_seqscan = off` |
| Four skip indexes on `SNV_INDEL/entries` serve no reader | `clickhouse_variant_storage.py` | Drop after `EXPLAIN indexes = 1` on a loaded instance |

### 2.5 The ranking cache

The prioritised ranking is keyed on the assembly-wide data version whenever
`max_callset_families` is set, which every family preset but ClinVar review does. The version
moves with every insert batch of any family, so one running import empties the cache for all
families (`clickhouse_family_variants.py`, `_ranked_small_variant_data_version`). Each HPO or
member edit also starts its own background recompute (`routers/families.py`), so entering ten
terms starts ten.

- Key on the family's own version plus a token that moves once per finished import.
  Decision: how stale the recurrence filter may be.
- One recompute per family at a time, with one rerun pending (a Postgres try-lock holds across
  API processes).
- Bump the data version at the start and end of a write, not per batch (see 2.9).

### 2.6 Structural variants

| Item | Where | Approach |
|---|---|---|
| "In CoGA" recurrence reads every family's SV rows per page and per preset search; no sort key serves it | `sv_cohort_recurrence.py`; `SV/entries` is ordered (project, family, type, chrom, start) | A cohort-ordered projection or side table (chrom, kind, start) written under the family's write lock; run the clause once per search; add the case to the scale benchmark |
| Any filtered search reads and decodes the annotation JSON of up to 50,001 SVs on every page | `clickhouse_family_variants.py` (`_can_use_structural_native_page` and the candidate read) | Filter in SQL first, read annotations for the page only; the values filters read become columns (baseline edit) |
| The SV summary downloads up to 100,000 rows to count them in the browser and truncates silently | `VariantSummaryStructuralVariants.tsx` | A server-side aggregate (chrom, type, source, size bin) with the true total |
| The longest-transcript read repeats per SV gene lookup across the filter, the gene read and the page | `sv_gene_location.py`, `sv_prioritization.py` | One read per request, or a per-assembly cache keyed by the gene reference load |

### 2.7 NIPT

| Item | Where | Approach |
|---|---|---|
| cfDNA recurrence and artifact candidates scan the entries of every family on the assembly | `clickhouse_family_variants.py` (`count_cfdna_recurrence`, `_count_other_fathers`, `fetch_recurrent_artifact_candidates`) | Bind `family_guid IN` the assay's families, resolved in Postgres; first show the count stays identical (sample IDs across families, a family under several projects counts once) |
| The list recomputes the whole search (5,001 annotated records, classification, recurrence) for every page, sort and export | `nipt_service.py` (`get_family_nipt_variants`) | Classify on un-annotated rows and annotate the page; a kept list must be keyed on reviews, panel version, ClinVar release, data version and artifact list |
| Analysis inputs are re-read and re-parsed per request; statistics run on the event loop | `nipt_service.py` | Move the statistics to a thread; keep the full input comparison for sign-out |

### 2.8 Variant Explorer and cohort reads

| Item | Where | Approach |
|---|---|---|
| Gene and transcript views recompute the whole cohort join for every page, sort and offset | `variant_explorer_views.py` | Keep the aggregated rows per (projects, filter fingerprint, data version), or a per-gene summary beside the carrier summary; benchmark at 1,000 genomes |
| Every request and every 5 s worker round re-reads the state of all families | `variant_carrier_summary.py` | A cheap fingerprint first; the full comparison only when it moved |
| Annotation display and the callset recurrence filter read cohort tables without the position (OPS-9) | `variant_explorer_service.py` (`_fetch_annotation_display`), `clickhouse_variant_queries.py` | Add the position to the key lookup and chunk an export's keys; a projection for the recurrence read |
| No index on `small_variant_reviews.variant_id` | `03_assay.sql` | A partial index, if measured |
| The admin data inventory counts by `GROUP BY (family, key)` over entries | `clickhouse_variant_storage.py`, `admin_service.py` | Read the kept summary once every writer is shown to refresh it. Decision: what a family shows mid-import |
| The ancestry sweep re-reads every family's version every 30 s in each worker | `ancestry_service.py` | Exclude unfinished and out-of-scope families in SQL |

### 2.9 Writes, import and the watcher

| Item | Where | Approach |
|---|---|---|
| Sample delete and per-sample upload load every entries row of the family into Python (6.3 M rows for a WGS trio) | `clickhouse_variant_storage.py` (`fetch_family_small_variant_entries`), `admin_service.py`, `variant_upload_service.py` | Rewrite inside ClickHouse: `INSERT … SELECT` with `arrayFilter` into a staging table that is also the restore source |
| About nine round trips and up to seven small parts per 1,000 records | `variant_upload_service.py`, `clickhouse_variant_storage.py` | Larger batches (10,000 to 50,000), the carrier marker once per write, the data version at start and end |
| The VEP TSV lookup stores every annotation twice and builds its index before loading | `annotation_table_parser.py` | One annotation table plus a narrow key table; index after the load; no journal for the throwaway file |
| Family deletes rewrite cohort-wide parts of the interval and SV tables (OPS-9) | `clickhouse_interval_tracks.py`, `clickhouse_variant_storage.py` | Measure first; then a finer partition. A lightweight delete leaves patient rows on disk until a merge |
| A single-file SV upload parses on the event loop and compares every record with every gene | `variant_upload_service.py` | Parse in a thread; sort genes per chromosome once and bisect |
| Track batches are built on the event loop | `family_package_tracks.py` | Build them in a worker thread, as the small-variant loader does |
| Each watch round walks and rewrites every delivered folder, one after another | `import_watcher.py`, `package_changed_after_import.py` | One batched update per root; heavy JSON only for rows that need a re-check; bounded parallel walks; imported folders on a slower cadence |
| The delivery-to-family link lives only in `families.metadata` JSONB and is joined by text casts | `package_changed_after_import.py`, `import_watcher.py` | Compare as `uuid`; then a link column or table (baseline edit) so the delivery list no longer scans every family |
| The job list polled every 5 s carries full logs and dataset reports for up to 100 jobs | `ImportJobsPanel.tsx`, the jobs route | A summary model for the list, the full job on the detail route |
| `package_file_reads` keeps rows of folders that are gone | `package_file_reads.py` | Prune with the delivery |

### 2.10 Audit and traceability tables

| Item | Where | Approach |
|---|---|---|
| Admin audit-log and UI-event lists: `COUNT(*)` per page, `OFFSET`, `ILIKE '%x%'`, no tiebreaker in the order (SEC-6) | `audit_log_pg.py`, `ui_event_pg.py`, `04_traceability.sql` | Keyset paging on (created_at, id), a default date window, exact or prefix filters; retention and monthly partitions follow SEC-6 |
| Idle polling writes an audit row every 15 to 30 s per open tab | `ImportJobsPanel.tsx`, `ImportDeliveriesPanel.tsx`, `GeneReferenceAdminPage.tsx` | A longer idle interval. Decision: whether polls are audited |
| Anchor verification runs one query per chain head and loads every anchor with all heads | `integrity_anchor_service.py` | One statement per table; walk the anchor chain in keyset pages |
| `sign-out-check` rebuilds the whole snapshot on every view of a signed report | `report_signout_service.py` | Only with a cache keyed on every input of the snapshot |
| The ClinVar re-analysis list reads every signed snapshot and review of a project | `clinvar_reanalysis.py` | Select fewer columns now; an `analysis_type` column on `report_signouts` is a traceability baseline change. Decision |
| The integrity sweep and storage status skip the interval and data-version tables | `clickhouse_variant_ids.py` | Add them |

### 2.11 Other reads

| Item | Where | Approach |
|---|---|---|
| Every CRAM, BAM, bigWig range request and QC-report read builds a full family record (about seven queries) to check membership | `routers/cram.py`, `routers/signal_tracks.py`, `routers/family_qc_reports.py` | One access query that also returns the recorded paths |
| `GET /panels` returns every panel with all genes and regions; seven pages fetch it for a picker | `panel_metadata_service.py` | A summary list; genes and regions on `GET /panels/{id}`; one `usePanels` hook |
| Windowed coverage is binned in Python from every stored row | `bed_service.py` | Bin in ClickHouse, as APCAD is; compare with the Python result in a test |
| Sample QC re-reads about 110,000 genotype sites per request | `sample_integrity_service.py` | Measure; then keep the report per data version, structure version and thresholds |
| Gene lookup by symbol or ID scans `genes`; the predicate exists twice | `gene_metadata_service.py`, ROI resolution | One shared fragment and an index that serves it |
| The gene reference refresh asks NCBI one gene at a time | `gene_info_external.py` | Batch `esummary` |
| A filter change re-renders up to 100 cards | `FamilySmallVariantsPage.tsx` | Profile; memoise the results with stable callbacks |

### 2.12 Deployment

| Item | Where | Approach |
|---|---|---|
| No HTTP compression: JSON answers and bundles go out uncompressed | `frontend/server.mjs`, `main.py`, the nginx site in `deployment-vm.md`, `terraform/loadbalancer.tf` | Compress in one layer; leave the range-served routes alone |
| On the single VM Postgres runs with stock memory settings and ClickHouse may take 90 % of the RAM it shares | `docker-compose.vm.yml`, `clickhouse/` | `max_server_memory_usage_to_ram_ratio` and Postgres `shared_buffers`, `effective_cache_size`, `work_mem`; validate on the VM |
| The VM stack runs the API and import workers as root | `docker-compose.yml`, `docker-compose.vm.yml` | Run as uid 10001; make `./data` and the import temp folder writable for it |
| One uvicorn process per container; Google Cloud runs imports inside the API (OPS-9) | `backend/Dockerfile`, Terraform | A Cloud Run import-worker service; measure API replicas on the VM |

## 3. Schema (baseline edits)

| Item | Where | Approach |
|---|---|---|
| `sample_projects` is a derived copy of `family_projects` with four writers and one reader | `03_assay.sql`, `family_metadata_context.py` | Build the sample context from the family mapping; remove the table and its writers |
| `family_members.affected` duplicates `clinical_status`; readers disagree on which to trust | `03_assay.sql`, `ped_service.py` | Derive it in every reader; drop the column |
| Indexes that duplicate a unique constraint or serve no query (nine in the assay baselines, seven on the traceability tables, four on the audit lists) | `03_assay.sql`, `04_traceability.sql` | Remove them from the baselines and `database.md` |
| The baselines carry re-apply guards although they only run on an empty database | `01_access.sql` to `05_grants.sql` | Plain `CREATE` for tables, indexes, functions and triggers; keep the guarded role and extension |
| Rows of failed sign-ins: the index does not serve the clean-up | `01_access.sql`, `auth_rate_limit_pg.py` | An index on `last_failure_at` |

## 4. Legacy

| Item | Where | Approach |
|---|---|---|
| The HPO service probes for tables that always exist | `hpo_service.py` (`_postgres_tables_available`, the 503 and empty fallbacks, `is_missing_postgres_schema_error`) | Delete the probe and its branches; "ontology not loaded" is a row count of 0 |
| Read paths for hand-written manifests, although CoGA writes every manifest | `import_watcher.py`, `coga_package_manifest.py`, validation | One PR: the draft parameter, the member sections, the phenotype-file block and their parsers |
| About 30 decoders for "JSONB may arrive as text", a case the driver never produces | `stored_values.py` and callers | Per call site: confirm the column is JSONB, delete the string branch |
| The API serves ids as `_id` and the frontend copies them to `id` | `schemas/common.py`, `lib/entity.ts` | Serve `id`. Decision: API contract |
| The trailing-slash middleware exists only because six collection roots are declared as `"/"` | `main.py` | Declare them `""`; delete the middleware |

## 5. Redundancy and structure

One module per PR, no behaviour change, messages and signed text byte-identical.

### Backend

- **Import modules over the 1,000-line boundary**: `family_package_registration.py` (4,600),
  `family_package_datasets.py` (3,600), validation, discovery, `import_watcher.py`,
  `variant_upload_service.py`. Split registration into marks and flags, ROI, members and raw-file
  records; datasets into one module per dataset family; turn the four flags of
  `upload_family_small_variant_file` into a write-state object with explicit phases.
- **Discovery and validation** repeat one per-sample routine: fold the role-table validators into
  one with a per-dataset label and a registry.
- **Six interval-track importers** repeat check, delete, store, record: one flow with a
  per-track reader. **Upload and package paths** keep near-copies of the same logic.
- **Search modules**: `clickhouse_family_variants.py` (5,000) and `clickhouse_variant_queries.py`
  (4,300) are next; the SV and small-variant review summaries and filters are near-copies that
  have diverged (`structural_variant_review_pg.py`): share the matcher and the counting in
  `review_pg_utils`.
- **Reference load jobs**: the requester check, the HTTPS-only client and the download are copied
  per source (`clinvar_load_jobs.py`, `clinical_cnv_kb_jobs.py`, DGV, penetrance): one
  `requester_refusal`, one `https_only_client` in `reference_load_jobs.py`.
- **Small helpers with several copies**, each to one home: ordered-unique string list
  (`access_control`), canonical JSON and SHA-256 (`hash_chain`; the annotation-row hash stays
  apart), chromosome tests and sort key (`data_scope`), finite-float and whole-number readers
  (`vcf_fields`), phased-genotype parsers (lineage, block builder, QC), the repeated `SELECT`
  lists of `metadata_service`, the two `_execute` wrappers around `execute_clickhouse`, `is_autosome`
  of `haplotype_phase_correction` beside the one in `data_scope`, the single-entry
  `NAMING_SCHEMES` registry of discovery, `getattr` reads of `assembly_id` and `assembly_name`
  on a typed context (the test doubles lack the fields).
- **`REFERENCE_MODULE_KEYS`** states a signed-record guarantee no code implements and is cited in
  TF-09b: implement or remove, with QA.

### Frontend

- **Variant review save** (optimistic update, rollback, conflict refetch) exists on three list
  pages: one `useVariantReviewMutation`.
- **Filter forms and search-state hooks** of SV and small variants are parallel
  implementations: a shared form shell first, then a generic draft-filter state.
- **Results toolbar and CSV export** exist three times: `useCsvExport` and one toolbar.
- **The family record query** is defined in 21 places with four types: one `useFamilyRecord`.
- **Live report and live NIPT report** duplicate the sign-out wiring and three queries.
- **71 hand-written API interfaces** mirror the generated types (`lib/apiTypes.ts`): replace
  them with aliases, module by module.
- **Files over the boundary**: `smallVariantFilterSections.tsx` (2,600), `smallVariantSearch.ts`
  (2,200), `SignedFamilyReport.tsx` (1,900), `GeneInfoPage.tsx`, `Pedigree.tsx`,
  `FamilyReportPage.tsx`, `FamilyMitoDNAAnalysisPage.tsx`, `ReferenceCatalogPage.tsx`,
  `FamilyIntakePanel.tsx`, `DeliveryCorrectionDialog.tsx`, `FamilyNiptReportPage.tsx`.
- **Per-family track queries** stay cached after a re-import: invalidate them with the family.
- **Chromosome view**: repeated filter parameters (review tags, classes, region flags) do not
  reach the SV track; type the filters as `string | string[]` through the workspace.
- **Canonical URLs** for the page pairs that answer on two routes (`index.tsx`).
- **Startup bundle**: the catch-all `vendor` chunk carries the Markdown stack (`vite.config.mts`); a separate chunk pulls React's core into it under the current bundler, so it needs the docs pages' Markdown import made lazy first.
- **Small leftovers**: the SV table's Review, Exclude and Report buttons beside `ReviewQuickTags` (needs a per-tag title); the `formatBp` copies of the CNV pages; a review save on the variant pages does not mark the review summaries stale.
- **CSS**: the repeat, Paraphase and mtDNA toolbars are three near-copies; status tints are
  literals where tokens exist; the selector test's suffix exclusion hides unused rules.

### Tests

- The golden-trio staging fixture is copied into 24 e2e modules: one fixture.
- e2e modules re-implement the import-job row reader of `_import_jobs.py`.
- About 44 unit test files define their own fake rows beside the shared `MappingRows`.
- Identical family-context builders across the ClinVar and penetrance tests.
