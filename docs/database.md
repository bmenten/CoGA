# Database Schema

CoGA keeps its metadata in Postgres and the high-volume variant and track rows in
ClickHouse. The API joins the two at request time. This page is the table-by-table
reference.

## Postgres Tables

The schema is five baseline files in
[backend/db/schema/postgres/](../backend/db/schema/postgres/), which create each table in its
final form. Revision `0001` in [backend/db/migrations/versions/](../backend/db/migrations/versions/)
applies them to an empty database, as the table owner, at the first start in the default mode
(see "Startup Behavior"). The ledger table `alembic_version` records the revision a database is
at, and `schema_baselines` the digest of the baselines it was made from
([Schema Migrations](#schema-migrations)).

### Entity-relationship diagrams

Each section below opens with an entity-relationship diagram (ERD) of its tables, drawn from the
baseline files. How to read them:

- Crow's-foot notation: `||` exactly one, `|o` zero or one, `o{` zero or more.
- A solid line is a foreign key, labelled with its column and its `ON DELETE` rule. A dotted line
  is a link the application makes by value, without a foreign key.
- A box shows the table's keys (`PK`, `UK` for a unique column, `FK`) and the columns that link
  it, not every column. A box without columns is drawn in full in another diagram.
- A link to `users` that only records who asked for or changed something, and that the
  account's deletion unlinks (`ON DELETE SET NULL`), is left out, except on the audit trail.
  These are:

| Baseline | Columns that name an account, not drawn |
| --- | --- |
| `02_reference.sql` | `gene_info_refresh_jobs.requested_by_id`, `clinical_cnv_kb_jobs.requested_by_id`, `dgv_load_jobs.requested_by_id`, `clinvar_load_jobs.requested_by_id`, `gene_panel_versions.created_by`, `repeat_locus_count_units.updated_by` |
| `03_assay.sql` | `family_statuses.created_by`, `families.assigned_to_id`, `families.reviewed_by_id`, `family_structure_versions.created_by`, `family_import_jobs.requested_by_id`, `import_delivery_revisions.created_by`, `nipt_artifact_variants.created_by`, `qc_threshold_profiles.created_by`, `qc_thresholds.updated_by`, `qc_threshold_changes.changed_by` |

The core: who sees what. A user reaches a family or a sample through the projects it is linked
to; every record of a family hangs off `families` or `samples`.

```mermaid
erDiagram
    species ||--o{ assemblies : "species_id (cascade)"
    species ||--o{ projects : "species_id (restrict)"
    assemblies ||--o{ projects : "assembly_id (restrict)"
    assemblies ||--o{ chromosomes : "assembly_id (cascade)"
    projects ||--o{ project_users : "project_id (cascade)"
    users ||--o{ project_users : "user_id (cascade)"
    projects ||--o{ family_projects : "project_id (cascade)"
    families ||--o{ family_projects : "family_id (cascade)"
    families ||--o{ samples : "family_id (cascade)"

    species {
        uuid id PK
        text name UK
        integer tax_id UK
    }
    assemblies {
        uuid id PK
        uuid species_id FK
        text assembly_name UK
        text version "GRC patch the last UCSC import stated"
    }
    chromosomes {
        uuid id PK
        uuid assembly_id FK "unique with chr"
        text chr
        jsonb bands "cytobands"
    }
    projects {
        uuid id PK
        text name UK
        uuid species_id FK
        uuid assembly_id FK
    }
    users {
        uuid id PK
        text username UK
        text email UK
        uuid azure_object_id UK
        text role "viewer, analyst, supervisor, superuser or admin"
    }
    project_users {
        uuid project_id PK, FK
        uuid user_id PK, FK
        text access_level "analyst or reader"
    }
    auth_login_attempts {
        text scope_type PK
        text scope_value PK
        integer failure_count
    }
    families {
        uuid id PK
        text family_id UK "the ID people see"
    }
    samples {
        uuid id PK
        text sample_id UK "the ID people see"
        uuid family_id FK
        text sex
    }
    family_projects {
        uuid family_id PK, FK
        uuid project_id PK, FK
    }
```

### 01_access.sql: genome foundation and access

The core diagram above draws every table of this file.

| Table | Holds |
| --- | --- |
| `species` | organisms: name, common name, NCBI taxonomy id |
| `assemblies` | genome assemblies per species, one per name: `assembly_name` is unique, because the ClickHouse variant tables and every lookup by name read the name alone. `version` and `release_date` are what the assembly's last import from UCSC stated: the GRC patch, such as `p14` (the UCSC genome name, `hg38`, for the GRCh38 a start makes when it cannot reach UCSC). An import of an assembly already there keeps its row and id and updates the two (`reference_source_service._store_assembly`; [data-import.md](data-import.md#loading-or-replacing-reference-data)); a name of another species' assembly is refused. Admin → Species & assemblies shows them |
| `chromosomes` | chromosome sizes and cytobands per assembly |
| `users` | accounts: username, password hash, role and active flag. The role is one of five, lowest first, each with every right of the ones before it (`services/access_control.py`): `viewer` (reads the records of their projects), `analyst` (also analyses them), `supervisor` (also signs an analysis out), `superuser` (also every project, and the gene panels, variant tags, filter presets, sequencing QC thresholds and package import) and `admin` (the whole administration). An account made at its first Microsoft sign-in, or at its first sign-in through the organisation's CAS server (which releases that ID; the account starts inactive, waiting for approval), holds the user's Microsoft Entra ID object ID (`azure_object_id`, unique), by which every later sign-in finds it, and no password (`hashed_password` holds a marker no password matches). A local account, such as the emergency administrator, has no object ID. `activated_at` is when the account was first active: its creation's time for an account made active, NULL for a sign-up or a first CAS sign-in until an administrator activates it; only an account with no `activated_at` can be deleted (`DELETE /api/auth/users/{id}`), any other is archived. `archived_at` is when an administrator archived it; `users_archived_inactive_check` holds an archived account inactive. Archiving keeps the row, so every record that names the account still does. `sessions_ended_at` is when the account last signed out (`POST /api/auth/logout`): every token issued to it before then, CoGA's own and Microsoft's, is refused, on every device; NULL until its first logout |
| `projects` | projects, each bound to one species and assembly |
| `project_users` | which users belong to which project, and each member's `access_level`: `analyst` (reads and changes the project's records, as far as their role lets them; the default) or `reader` (only reads them). The level only takes rights away: a member whose role is `viewer` changes nothing. Data access is scoped by project; a `superuser` or an `admin` has every right in every project. Written from two sides, each replacing a whole list: a project's members (`create_project_record`, `update_project_record`) and an account's projects (`update_user_account`, the *Users* page). Every writer, and a project's deletion, takes the transaction lock `pg_advisory_xact_lock(hashtext('project-memberships'))` before it reads the rows it replaces (`metadata_service._lock_project_memberships`), so two saves never deadlock and an account's audit row records the memberships its change really replaced |
| `auth_login_attempts` | failed-login counts and back-off per email and per client address, and sign-up attempts per address; a row whose window and block have both passed is removed at the next recorded failure |

### 02_reference.sql: reference and annotation data

The reference data per assembly, and its jobs:

```mermaid
erDiagram
    genes }o--|| assemblies : "assembly_id (cascade)"
    gene_info }o--|| assemblies : "assembly_id (cascade)"
    blacklist }o--|| assemblies : "assembly_id (cascade)"
    segmental_duplications }o--|| assemblies : "assembly_id (cascade)"
    assemblies ||--o{ clinical_cnvs : "assembly_id (cascade)"
    assemblies ||--o{ clinical_cnv_kb_jobs : "assembly_id (cascade)"
    assemblies ||--o{ dgv_variants : "assembly_id (cascade)"
    assemblies ||--o{ dgv_load_jobs : "assembly_id (cascade)"
    assemblies ||--o{ clinvar_load_jobs : "assembly_id (cascade)"
    assemblies ||--o{ reference_dataset_imports : "assembly_id (cascade)"
    gene_penetrance_lists ||--o{ gene_penetrance_genes : "list_id"
    gene_penetrance_lists |o--o{ gene_penetrance_load_jobs : "list_id"

    genes {
        uuid id PK
        uuid assembly_id FK
        text gene_id
        text hgnc_symbol
        text chr "with start and end"
    }
    gene_info {
        uuid id PK
        uuid assembly_id FK "unique with hgnc_symbol"
        text hgnc_symbol
        text hgnc_id
    }
    gene_names {
        text name PK "in capitals"
        text hgnc_id PK
        text symbol "the present one"
        text kind "current, former or alias"
        text ensembl_gene_id
    }
    gene_info_refresh_jobs {
        uuid id PK
        text scope
        text status
    }
    blacklist {
        uuid id PK
        uuid assembly_id FK
        text chr "with start and end"
    }
    segmental_duplications {
        uuid id PK
        uuid assembly_id FK
        text chr "with start and end"
    }
    clinical_cnvs {
        uuid id PK
        uuid assembly_id FK
        text chr "with start and end"
        text label
    }
    clinical_cnv_kb_jobs {
        uuid id PK
        uuid assembly_id FK
        text status "queued, running, completed or failed"
    }
    dgv_variants {
        uuid id PK
        uuid assembly_id FK
        text accession
        text variant_class "gain, loss, mixed or other"
    }
    dgv_load_jobs {
        uuid id PK
        uuid assembly_id FK
        text release
        text status "queued, running, completed or failed"
    }
    clinvar_load_jobs {
        uuid id PK
        uuid assembly_id FK
        date release
        text status "queued, running, completed, unchanged, refused or failed"
    }
    reference_dataset_imports {
        uuid id PK
        uuid assembly_id FK
        text dataset_type
        text source_version
    }
    gene_penetrance_lists {
        uuid id PK
        date hpo_release
        text content_sha256
        int genes
    }
    gene_penetrance_genes {
        uuid list_id PK, FK
        text gene_symbol PK
        jsonb hpo_diseases
        jsonb panelapp_panels
    }
    gene_penetrance_load_jobs {
        uuid id PK
        uuid list_id FK
        text status "queued, running, completed, unchanged, refused or failed"
    }
```

The gene panels and the repeat catalogue:

```mermaid
erDiagram
    users ||--o{ gene_panels : "created_by (restrict)"
    gene_panels ||--o{ gene_panel_genes : "panel_id (cascade)"
    gene_panels ||--o{ gene_panel_versions : "panel_id (cascade)"
    gene_panels ||--o{ gene_panel_regions : "panel_id (cascade)"
    assemblies ||--o{ gene_panel_regions : "assembly_id (cascade)"
    repeat_loci ||--o| repeat_locus_count_units : "locus_id (cascade)"

    gene_panels {
        uuid id PK
        text name UK
        text source
        text external_id "unique with source and external_selection"
        integer version
        uuid created_by FK
    }
    gene_panel_genes {
        uuid panel_id PK, FK
        text gene PK "an HGNC symbol or an Ensembl gene ID"
        text symbol "an Ensembl gene ID's symbol"
    }
    gene_panel_regions {
        uuid panel_id PK, FK
        uuid assembly_id PK, FK
        text gene PK "with chr, start and end"
    }
    gene_panel_versions {
        uuid id PK
        uuid panel_id FK "unique with version"
        integer version
        jsonb genes
    }
    repeat_loci {
        uuid id PK
        text locus_id UK "the TRGT TRID"
        text gene
    }
    repeat_locus_count_units {
        text locus_id PK, FK
        integer count_offset "from -20 to 20"
        text reason
    }
```

The phenotype ontologies, HPO and Monarch:

```mermaid
erDiagram
    hpo_synonym }o--|| hpo_term : "hpo_id (cascade)"
    monarch_gene_disease }o..o{ monarch_disease_phenotype : "mondo_id"
    hpo_term |o..o{ monarch_disease_phenotype : "hpo_id"
    hpo_term ||--o{ hpo_edge : "child_id (cascade)"
    hpo_term ||--o{ hpo_edge : "parent_id (cascade)"
    hpo_term ||--o{ hpo_closure : "hpo_id (cascade)"
    hpo_term ||--o{ hpo_closure : "ancestor_id (cascade)"

    hpo_term {
        text hpo_id PK
        text label
        text replaced_by
    }
    hpo_synonym {
        text hpo_id PK, FK
        text synonym PK
    }
    hpo_edge {
        text child_id PK, FK
        text parent_id PK, FK
        text relation PK
    }
    hpo_closure {
        text hpo_id PK, FK
        text ancestor_id PK, FK
        integer distance
    }
    monarch_gene_disease {
        text hgnc_id PK
        text mondo_id PK
        text gene_symbol
        boolean causal
    }
    monarch_disease_phenotype {
        text mondo_id PK
        text hpo_id PK
        boolean negated
    }
```

| Table | Holds |
| --- | --- |
| `genes` | gene loci per assembly, one row per transcript (GENCODE for GRCh38). A GENCODE row keeps its gene's Ensembl gene ID in `extra` (`ensembl_gene_id`, without its version; indexed by `idx_genes_ensembl_gene_id`), a RefSeq-derived one (T2T's) none. The gene page and the region of interest find a gene by name (symbol, gene ID, Ensembl transcript and gene IDs, RefSeq accessions with and without the version, in any capitals) with one test, `gene_lookup_keys(hgnc_symbol, gene_id, extra) && names` (`gene_lookup_sql.py`); the immutable function `gene_lookup_keys` returns those names in lower case and the GIN index `idx_genes_lookup_keys` serves it The SV list reads its `exons`, `extra.gene_type` and `extra.tags` (MANE Select, Ensembl canonical) for where each SV lies against the genes (`sv_gene_location.py`) |
| `gene_info` | the cached gene reference per human gene: identifiers, disease links, dosage, constraint, the gene's entry on the ACMG secondary-findings list (`extra.acmg_secondary_finding`), and a status and release per source |
| `gene_names` | HGNC's own names of every human gene, in capitals, a row per name and gene: its present symbol (`kind` `current`), the symbols it had before (`former`) and its aliases (`alias`), with its HGNC ID, present symbol and Ensembl gene ID. A name can be of several genes. A withdrawn entry names none. A whole gene reference sync replaces the table from HGNC's complete set in one transaction, with the file's release (`release_version`) and SHA-256 (`source_sha256`) on every row; a file that could not be read leaves it as it is. Every typed or uploaded gene name is read through it by one rule (`services/gene_names.py`, [data-import.md](data-import.md#gene-names)). `idx_gene_names_prefix` serves the suggestions, which look for the start of a name |
| `gene_info_refresh_jobs` | queued and running gene-reference syncs. `requested_by_id` is the account that asked for the job: a worker runs the job only while that account is an active administrator; otherwise it ends the job `failed`, with the reason, before writing any gene record. `requested_by` is the e-mail address it was asked under, shown with the job, or `startup-bootstrap` for the sync a start queues (no account's; it runs). Deleting the account keeps the job, linked to no account; it can then no longer run. `worker_id` and `heartbeat_at` mark the worker running a job: it writes the heartbeat while it loads the sources and with its progress. Another worker takes up a running job whose heartbeat is five minutes old; the first then stops, and ends a job failed only while it is still its own |
| `blacklist` | problem regions per assembly |
| `clinical_cnvs` | known CNV syndromes per assembly, with their ClinVar support (below) |
| `clinical_cnv_kb_jobs` | admin-triggered rebuilds of the clinical CNV knowledgebase, per assembly: status (`queued`, `running`, `completed` or `failed`), rows inserted, the error (for a failed build, the last reason it gave) and the tail of the build log. At most one job is queued or running (`idx_clinical_cnv_kb_jobs_one_active`, a unique index on a constant). `worker_id` and `heartbeat_at` mark the worker running a job; a job whose heartbeat is ten minutes old is closed as failed. `requested_by_id` is the account that asked for the rebuild. The rebuild runs, and loads what it built, only while that account is an active administrator, checked at the start and before the load; otherwise it ends `failed`, with the reason, and loads nothing. `requested_by` is the e-mail address it was asked under, shown with the job. Deleting the account keeps the job, linked to no account; it can then no longer run. |
| `dgv_variants` | Database of Genomic Variants entries per assembly, with a gain, loss, mixed or other class |
| `dgv_load_jobs` | loads of the pinned DGV release for an assembly (`DGV_PINNED_RELEASES`), asked for on the Reference page or queued by a start or an assembly import: release, source URL, status (`queued`, `running`, `completed` or `failed`), the download's progress (`bytes_read` of `bytes_total`), rows inserted and the error. As for `clinical_cnv_kb_jobs`: at most one job queued or running (`idx_dgv_load_jobs_one_active`), `worker_id` and `heartbeat_at` mark its worker and a job silent for ten minutes is closed as failed, and an administrator's load (`requested_by_id`) runs and commits only while that account is an active administrator. A load a start queues is `startup-bootstrap`'s, no account's. A load commits nothing unless the whole file is the pinned one ([data-import.md](data-import.md#dgv)) |
| `clinvar_load_jobs` | loads of ClinVar's newest weekly VCF for an assembly into the ClickHouse table `SNV_INDEL/clinvar` (below), asked for on the Reference page or queued by a start, an assembly import or the daily check (`clinvar-weekly`): the release and file the job found NCBI's newest (`release`, `source_url`), NCBI's MD5 of it (`source_md5`) and the SHA-256 CoGA computed (`source_sha256`), status (`queued`, `running`, `completed`, `unchanged` when NCBI's newest release was current already, `refused` when the load's checks refused the file, or `failed` when the load could not be completed), when the mail about a release the daily check's load refused went out to the administrators (`mailed_at`), the download's progress (`bytes_read` of `bytes_total`), the records read and stored, those skipped by their reason (`records_skipped`) and the error. As for `dgv_load_jobs`: at most one job queued or running (`idx_clinvar_load_jobs_one_active`), a worker with a heartbeat, a job silent for ten minutes closed as failed, and an administrator's load run and released only while that account is an active administrator. A release is released, that is recorded in `reference_dataset_imports` and made current, only once it is stored and checked whole ([data-import.md](data-import.md#clinvar)) |
| `gene_penetrance_lists` | **append-only**: each list of genes known for incomplete penetrance a load stored (the owner's decisions of 2026-12-01): the genes of the diseases HPO annotates with Incomplete penetrance (HP:0003829) and the genes a PanelApp (Genomics England) panel rates green with penetrance Incomplete. It keeps who loaded it (`loaded_by`), HPO's release read (`hpo_release`), the annotation file's own version (`hpo_annotation_version`) and both HPO files' SHA-256, when PanelApp was read and how many gene entries (`panelapp_entries`), the genes each source named (`hpo_genes`, `panelapp_genes`) and in all (`genes`), and the SHA-256 of its genes as stored (`content_sha256`). The newest list is the current one; a load stores a list only when its genes differ from the current list's ([data-import.md](data-import.md#genes-with-incomplete-penetrance)) |
| `gene_penetrance_genes` | **append-only**: the genes of a list, by HGNC symbol in upper case, with the HGNC ID PanelApp gives (`hgnc_id`), each HPO disease with incomplete penetrance linked to the gene with its association type (`hpo_diseases`: `id`, `name`, `association`) and each PanelApp panel rating it green and Incomplete at the version read (`panelapp_panels`: `id`, `name`, `version`) |
| `gene_penetrance_load_jobs` | loads of the gene penetrance list, asked for on the Reference page or queued by the daily check (`gene-penetrance-weekly`) when no load has ended completed or unchanged in seven days: HPO's release read (`hpo_release`), the PanelApp read's progress (`panelapp_entries_read` of `panelapp_entries_total`), status (`queued`, `running`, `completed` with the list stored, `unchanged` with the current list when the genes were its genes, `refused` when the load's checks refused what a source served, or `failed` when it could not be completed), the list (`list_id`) and the error. As for `dgv_load_jobs`: at most one job queued or running (`idx_gene_penetrance_load_jobs_one_active`), a worker with a heartbeat and a job silent for ten minutes closed as failed. The load reads public sources only, so an administrator's load runs as the check's does |
| `segmental_duplications` | segmental duplications and low-copy repeats per assembly |
| `gene_panels`, `gene_panel_genes` | panels and their gene lists. An external panel's `source` and `external_id` (the PanelApp panel's id; `mendeliome` for the Mendeliome) say where it comes from (a local panel's `external_id` and `external_version`: the number and version of the quality handbook's document that lays it down, NULL without one), and `external_selection` which part of it the panel holds: for a PanelApp panel, the confidence levels it was imported with, lowest first (`3` green only, `2,3` green and amber, `1,2,3` green, amber and red). Each choice of levels of one PanelApp panel is a panel of its own, with its own name, versions and genes: `idx_gene_panels_source_external_selection` holds one panel per source, external id and selection (NULL equal to NULL, so there is one Mendeliome). A panel names each gene (`gene`) by its HGNC symbol or by its Ensembl gene ID (`ENSG` and eleven digits, without a version): a gene added by hand by the symbol or the ID typed, a PanelApp gene by the ID PanelApp gives it, a Mendeliome gene by its symbol. For an ID, `symbol` holds the HGNC symbol the gene reference gives that gene (that of its first loaded assembly, GRCh38 before T2T before GRCh37), or the source panel's for an ID no loaded assembly knows; a CHECK keeps `symbol` NULL for any other gene. A former name or an alias of one gene is kept as that gene's present symbol, whoever writes the panel; a name of several genes is refused in a hand-made panel, and kept as given and without coordinates in an imported one. A saved panel is never rewritten when HGNC renames a gene: its filter matches each gene by every symbol the gene alone has or had (`gene_names`). A symbol that names the gene of one of the panel's IDs is that gene, kept once, by its ID |
| `gene_panel_regions` | a panel's coordinates, one row per gene (or PanelApp region) per assembly (below) |
| `gene_panel_versions` | a snapshot of every version of a panel: genes, each Ensembl gene ID's symbol (`gene_symbols`), regions, source, external version and author; `source_metadata.replaced_names` holds each name that was given for a gene kept by its present symbol. Version 1 is archived when a panel is created by hand, built (the Mendeliome) or first imported from PanelApp. The next version is archived at each hand edit of a local panel (its genes or description), each Mendeliome rebuild that changes its genes (or is forced) and each PanelApp import that changes the panel's genes or regions. The app never rewrites a snapshot, and `UNIQUE (panel_id, version)` refuses a second one under the same number. But no trigger makes the table append-only, and deleting a panel deletes its versions (`ON DELETE CASCADE`). The panel page lists the versions; no screen shows one version's genes. `GET /api/panels/{id}/versions/{version}` returns them, to look up the panel version a report names |
| `hpo_term`, `hpo_synonym`, `hpo_edge`, `hpo_closure` | one HPO release: terms, synonyms, `is_a` links, and every ancestor of a term with its distance |
| `monarch_gene_disease`, `monarch_disease_phenotype` | Monarch gene-to-disease links (predicate, sources, causal or not) and disease-to-HPO annotations, including negated ones |
| `repeat_loci` | the TRGT repeat catalogue (STRchive thresholds, genes, diseases, motifs): the built-in loci and the shipped STRchive release's, rewritten at every start, which removes STRchive loci the release does not list ([data-import.md](data-import.md#the-strchive-release)). `metadata.strchive_id` names the STRchive locus whose page the repeat pages link to: a STRchive row's own ID, a built-in row's gene's one STRchive locus (none where the gene has several) |
| `repeat_locus_count_units` | QA's count correction, per `repeat_loci` row: the repeat units added to TRGT's count before it is classified (`count_offset`, 0 for none), with the `reason`, who (`updated_by`, `updated_by_name`) and when (below) |
| `reference_dataset_imports` | every reference import and upload: dataset, rows inserted, whether it replaced data, source, the release the source states (below), who and when |

`clinical_cnvs` carries ClinGen's dosage scores per region, `hi_score` and `ts_score` (0–3, 30,
40; NULL where ClinGen gives none or the knowledgebase's merged records disagree, which `hi_disputed`
and `ts_disputed` tell apart: true where the records give different scores), and
`recurrent`, true for one of ClinGen's recurrent CNV regions (the named microdeletion and
microduplication syndromes). The SV page matches a loss to a region of HI score 3 or a recurrent
one, and a gain to one of TS score 3 or a recurrent one (`sv_known_cnv_regions`). The CNV classification
reads its section 2 from the same rows (`cnv_dosage`): score 3 for the change, score 40 for a benign
row, and the disputed ones by name. The loader makes a
region's `id` from its assembly, place and name, so a reload of the same region keeps it: signed
records hold it, and the links to a region's page.

`clinical_cnvs` carries the knowledgebase's ClinVar support per region:
`clinvar_pathogenic_loss_count` and `clinvar_pathogenic_gain_count` (pathogenic ClinVar CNVs
that overlap the region by at least 30 % reciprocally, per side) and
`clinvar_pathogenic_accessions` (their VariationIDs). NULL means the knowledgebase recorded
no ClinVar support (built without ClinVar, or loaded from a BED-style file), not zero.

`gene_panel_regions` is keyed on `(panel_id, assembly_id, gene, chr, start, end)`, `gene` being
the panel's name for the gene. A family's panel filter reads only the rows of its own assembly,
plus the loci of the panel's genes resolved in that assembly at query time. With no resolved
assembly it narrows by gene alone. A gene named by its Ensembl gene ID is resolved by that ID in
a reference that gives IDs, never by its symbol there (another gene of the symbol is not the
panel's); in a reference that gives none (T2T's), its symbol stands in. Its variants are kept by
the ID and by its symbol in their annotations, and by its loci. PanelApp's own coordinates are stored for the assembly they were requested for. Each
backend process caches a panel's resolution per panel and assembly while the panel's version,
its gene and region rows and the assembly's gene-reference imports are unchanged
([variant-ranking-cache.md](variant-ranking-cache.md#resolving-a-panel)).

`repeat_locus_count_units` holds the laboratory's own check, not catalogue data. TRGT counts
the motif across the region its own catalogue gives a locus, which need not be the stretch the
clinical repeat number counts (at FMR1 it leaves out the AGG interruptions; see
[data-import.md](data-import.md), section 1). A locus without a row has no correction. No row is
written in advance: a correction exists only once QA enters it.

- `count_offset` is added to TRGT's count before every classification of a call at the locus:
  at import, on the repeat page, in the genome tracks and in the signed record
  (`services/repeat_count_units.py`, `corrected_repeat_count`). A count it would take below 0
  reads 0. TRGT's own count is shown beside the corrected one. A `CHECK` holds it from -20 to 20
  (`repeat_locus_count_units_count_offset_check`).
- At every locus, corrected or not, the repeat page and the genome tracks mark a corrected count
  within 3 repeats of a boundary its classification uses. The mark changes no status.
- The catalogue seed upserts `repeat_loci` at every start but never writes this table, so a
  start keeps QA's record. `locus_id` references `repeat_loci` (a row for a locus the catalogue
  lacks is refused); a `CHECK` refuses a blank `reason`.
- An admin sets it on the *Repeat catalogue* page (`PUT /api/admin/repeat-loci/{locus_id}/count-units`,
  with the correction and a required reason). Each change is a
  hash-chained `clinical_audit_events` row on a chain of its own,
  `family_identifier = system:repeat-loci`, with the record before and after.
- The family table and the genome track read the row in the statement that reads the calls. A
  sign-out freezes it into the signed record beside the counts, statuses and warnings it led to
  (`repeat_expansions`, [clinical-traceability.md](clinical-traceability.md)).
- FMR1 has no constant correction: TRGT leaves out 1 to 3 AGG interruptions per allele. Its
  correction stays 0, and its counts near a boundary are marked.

`reference_dataset_imports.source_version` and `source_release_date` hold the release the
source states about itself:

- A GENCODE gene import takes both from its GTF header.
- A clinical-CNV knowledgebase rebuild, built from the sources as they are on the day, records
  in `source_version` the files it read: first the one pinned file, ClinGen's recurrent CNV
  file, by release, file name and SHA-256 (`ClinGen recurrent CNV V2.1: ClinGen_recurrent_CNV_V2.1-hg38.bed,
  SHA-256 …`), then each file read as published that day by file name and SHA-256 (`read as
  published: UCSC cytobands: cytoBand.txt.gz, SHA-256 …`;
  [data-import.md](data-import.md)).
- A DGV load records the pinned release, the file and its SHA-256 (`2025-12-01
  (GRCh38_hg38_variants_2025-12-01.txt, SHA-256 …)`), and the release's date.
- A ClinVar load (`dataset_type = 'clinvar'`) records the release, the file and its SHA-256
  (`2026-11-22 (clinvar_20261122.vcf.gz, SHA-256 …)`), the release's date (from the file name,
  which its `##fileDate` must equal), the URL and the rows stored. The assembly's newest ClinVar
  row is its current ClinVar release (`clinvar_releases.py`).
- An assembly's cytobands from UCSC record the table read as published that day by file name
  and SHA-256 (`read as published: UCSC cytobands: cytoBandIdeo.txt.gz, SHA-256 …`), or, when
  UCSC could not serve it, the shipped backup by name, the day it was taken and SHA-256
  (`source` `ucsc (coga backup)`; [data/ref-data/cytobands/README.md](../data/ref-data/cytobands/README.md)).
- No other source states one: UCSC gene tables, one band per chromosome built from UCSC's
  chromosome sizes (T2T), a GTF without that header, uploads, the built-in
  reference files and the DGV script. Their `source_version` is `not stated`, and
  `source_release_date` is NULL.

`source` is the label the readers show, such as `gencode v50 (Ensembl 116)`; a built-in
reference file is recorded under its file name.

### 03_assay.sql: families, samples, assay data and review

A family and its pedigree:

```mermaid
erDiagram
    family_statuses |o--o{ families : "status_id (set null)"
    families ||--o{ samples : "family_id (cascade)"
    families ||--o{ family_members : "family_id (cascade)"
    samples ||--o{ family_members : "sample_id (cascade)"
    families ||--o{ family_indications : "family_id (cascade)"
    assemblies |o--o{ family_indications : "roi_assembly_id (set null)"
    family_indications ||--o{ family_indication_members : "indication_id, family_id (cascade)"
    family_members ||--o{ family_indication_members : "family_id, sample_id (cascade)"
    families ||--o{ family_relationships : "family_id (cascade)"
    samples ||--o{ family_relationships : "sample_id_a (cascade)"
    samples ||--o{ family_relationships : "sample_id_b (cascade)"
    families |o--o{ family_structure_versions : "family_id (set null)"
    family_structure_versions |o..o| family_structure_versions : "prev_hash"
    families ||--o{ individual_hpo : "family_id (cascade)"
    samples ||--o{ individual_hpo : "sample_id (cascade)"
    hpo_term ||--o{ individual_hpo : "hpo_id (restrict)"

    family_statuses {
        uuid id PK
        text key UK
        text label
    }
    families {
        uuid id PK
        text family_id UK "the ID people see"
        text purpose "patient, control, eqa or training"
        uuid status_id FK
        text pedigree "the PED text"
        jsonb metadata
    }
    samples {
        uuid id PK
        text sample_id UK "the ID people see"
        uuid family_id FK
    }
    family_members {
        uuid family_id PK, FK
        uuid sample_id PK, FK
        text role
        text clinical_status
        text carrier_status
        boolean active
    }
    family_indications {
        uuid id PK
        uuid family_id FK "unique with position"
        integer position
        text label
        text roi_query
        uuid roi_assembly_id FK
        text inheritance_model "AD, AR, XLD, XLR or mitochondrial"
        text clear_donor "egg or sperm, under XLR"
        jsonb causal_variants "at most two"
    }
    family_indication_members {
        uuid indication_id PK, FK
        uuid sample_id PK, FK
        uuid family_id FK
        text clinical_status
        text carrier_status
        text pgt_role "affected_parent or index"
    }
    family_relationships {
        uuid id PK
        uuid family_id FK
        uuid sample_id_a FK
        uuid sample_id_b FK
        text relationship_type "parent_child, couple, relative or same_individual"
        text source "pedigree, manifest or manual"
    }
    family_structure_versions {
        uuid id PK
        uuid family_id FK "unique with version"
        text family_identifier "kept when the family is deleted"
        integer version
        text row_hash
        text prev_hash
    }
    individual_hpo {
        uuid id PK
        uuid family_id FK "unique with sample_id, hpo_id and status"
        uuid sample_id FK
        text hpo_id FK
        text status "present, absent or unknown"
    }
```

The assay data of each sample. The rows of the interval tracks themselves are in ClickHouse
(`INTERVAL/entries`); `sample_interval_track_sources` holds one record per track:

```mermaid
erDiagram
    families ||--o{ repeat_expansions : "family_id (cascade)"
    samples ||--o{ repeat_expansions : "sample_id (cascade)"
    assemblies |o--o{ repeat_expansions : "assembly_id (set null)"
    repeat_expansions }o..o| repeat_loci : "locus_id"
    families ||--o{ sample_paraphase_results : "family_id (cascade)"
    samples ||--o{ sample_paraphase_results : "sample_id (cascade)"
    assemblies |o--o{ sample_paraphase_results : "assembly_id (set null)"
    families ||--o{ sample_gene_depths : "family_id (cascade)"
    samples ||--o{ sample_gene_depths : "sample_id (cascade)"
    families ||--o{ sample_interval_track_sources : "family_id (cascade)"
    samples ||--o{ sample_interval_track_sources : "sample_id (cascade)"
    assemblies |o--o{ sample_interval_track_sources : "assembly_id (set null)"
    assemblies ||--o{ nipt_artifact_variants : "assembly_id (cascade)"

    repeat_expansions {
        uuid id PK
        uuid sample_id FK
        uuid family_id FK
        uuid assembly_id FK
        text locus_id "the TRGT TRID"
        text source
        text status
    }
    sample_paraphase_results {
        uuid id PK
        uuid sample_id FK "unique with gene_symbol"
        uuid family_id FK
        uuid assembly_id FK
        text gene_symbol
        integer total_cn
    }
    sample_gene_depths {
        uuid sample_id PK "with analysis"
        text analysis PK
        uuid family_id FK
        text filename
        bigint region_length
        jsonb genes
    }
    sample_interval_track_sources {
        uuid id PK
        uuid sample_id FK "unique with track_type, source and filename"
        uuid family_id FK
        uuid assembly_id FK
        text track_type
        text source
        text filename
        bigint row_count
    }
    nipt_artifact_variants {
        uuid id PK
        uuid assembly_id FK "unique with assay_key and variant_id"
        text assay_key
        text variant_id
        text source "curated or auto"
    }
```

The analyst's reviews, and the caches built per family. The reviews attach to the variants in
ClickHouse by their IDs ([ClickHouse Tables](#clickhouse-tables), the diagram of the links
between the two databases):

```mermaid
erDiagram
    families ||--o{ small_variant_reviews : "family_id (cascade)"
    families ||--o{ structural_variant_reviews : "family_id (cascade)"
    families ||--o{ repeat_expansion_reviews : "family_id (cascade)"
    assemblies ||--o{ repeat_expansion_reviews : "assembly_id (cascade)"
    repeat_expansion_reviews }o..o| repeat_loci : "locus_id"
    families ||--o{ paraphase_reviews : "family_id (cascade)"
    assemblies ||--o{ paraphase_reviews : "assembly_id (cascade)"
    families ||--o{ cnipt_target_assessments : "family_id (cascade)"
    samples ||--o{ cnipt_target_assessments : "sample_id (cascade)"
    families ||--o{ pgt_embryo_conclusions : "family_id (cascade)"
    samples ||--o| pgt_embryo_conclusions : "sample_id (cascade)"
    family_sv_gene_index_status |o--|| families : "family_id (cascade)"
    family_sv_gene_index_svs }o--|| family_sv_gene_index_status : "family_id (cascade)"
    family_sv_gene_index }o--|| family_sv_gene_index_status : "family_id (cascade)"
    family_variant_ranking_cache }o--|| families : "family_id (cascade)"

    small_variant_reviews {
        uuid id PK
        uuid family_id FK "unique with analysis and variant_id, and with analysis and variant_key"
        text analysis "the family's analysis the review is of; '' for none"
        text variant_id "the API's variant ID"
        text alleles "its alleles in minimal form"
        bigint variant_key "the ClickHouse key"
        text classification
        jsonb classified_for "the condition the class is for"
        text classified_by "who classified it last, with classified_at"
        jsonb tags
        jsonb acmg_evidence_snapshot
    }
    structural_variant_reviews {
        uuid id PK
        uuid family_id FK "unique with analysis and variant_id"
        text analysis "the family's analysis the review is of; '' for none"
        text variant_id
        text classification
        jsonb classified_for "the condition the class is for"
        text classified_by "who classified it last, with classified_at"
        jsonb cnv_evidence_snapshot
    }
    repeat_expansion_reviews {
        uuid id PK
        uuid family_id FK "unique with assembly_id and locus_id"
        uuid assembly_id FK
        text locus_id
        text classification
        jsonb evidence_snapshot
    }
    paraphase_reviews {
        uuid id PK
        uuid family_id FK "unique with assembly_id and gene_symbol"
        uuid assembly_id FK
        text gene_symbol
        text classification
        jsonb evidence_snapshot
    }
    cnipt_target_assessments {
        uuid sample_id PK, FK
        text target PK
        uuid family_id FK
        text assessment
        text assessed_verdict
        jsonb assessed_reasons
    }
    pgt_embryo_conclusions {
        uuid sample_id PK, FK
        uuid family_id FK
        jsonb results "per indication"
        text chromosomes
        jsonb made_of "what CoGA read then"
    }
    family_sv_gene_index_status {
        uuid family_id PK, FK
        text sv_data_version
        text gene_reference
    }
    family_sv_gene_index_svs {
        uuid family_id PK, FK
        integer sv_number PK
        jsonb sv
    }
    family_sv_gene_index {
        uuid family_id PK, FK
        text gene_symbol PK
        integer sv_number PK
        jsonb overlap
    }
    family_variant_ranking_cache {
        uuid id PK
        uuid family_id FK "unique with inputs_hash"
        text inputs_hash
        jsonb ranking
    }
```

The package imports. A job and a delivery name their family by its `family_id` text, which the
family may not have yet:

```mermaid
erDiagram
    projects |o--o{ family_import_jobs : "project_id (set null)"
    projects |o--o{ import_deliveries : "project_id (set null)"
    family_import_jobs |o--o{ import_deliveries : "job_id (set null)"
    import_deliveries ||--o{ import_delivery_revisions : "delivery_id (restrict)"
    families |o..o{ family_import_jobs : "family_id"
    families |o..o{ import_deliveries : "family_id"
    families ||--o{ family_package_deliveries : "family_id (cascade)"
    import_deliveries ||--o{ family_package_deliveries : "delivery_id (restrict)"
    import_deliveries ||--o{ family_package_deliveries : "reference_delivery_id (restrict)"

    family_import_jobs {
        uuid id PK
        text family_id "families.family_id"
        uuid project_id FK
        text status
        text package_fingerprint
        text manifest_sha256
    }
    import_deliveries {
        uuid id PK
        text folder_path "unique with package_fingerprint, for a watched folder"
        text package_fingerprint
        text origin "watched or manual"
        text state
        text family_id "families.family_id"
        uuid project_id FK
        uuid job_id FK
    }
    family_package_deliveries {
        uuid family_id PK, FK
        text analysis PK
        uuid delivery_id FK
        uuid reference_delivery_id FK
        text import_mode
    }
    import_delivery_revisions {
        uuid id PK
        uuid delivery_id FK "unique with revision"
        integer revision
        text base_sha256
        text package_sha256
        text reason
    }
```

The review tags and the saved filter sets:

```mermaid
erDiagram
    projects |o--o{ small_variant_tag_definitions : "project_id (set null)"
    small_variant_tag_definitions ||--o{ small_variant_tag_definition_project_links : "tag_id (cascade)"
    projects ||--o{ small_variant_tag_definition_project_links : "project_id (cascade)"
    families |o--o{ structural_variant_filter_presets : "family_id (cascade)"
    users ||--o{ structural_variant_filter_presets : "owner_id (cascade)"
    users ||--o{ small_variant_filter_presets : "owner_id (cascade)"

    small_variant_tag_definitions {
        uuid id PK
        text key UK "what reviews and presets hold"
        text scope "global or project"
        uuid project_id FK
        boolean is_active
    }
    small_variant_tag_definition_project_links {
        uuid tag_id PK, FK
        uuid project_id PK, FK
    }
    small_variant_filter_presets {
        uuid id PK
        uuid owner_id FK "unique with name"
        text name
        jsonb filters
    }
    structural_variant_filter_presets {
        uuid id PK
        uuid owner_id FK "unique with family_id, scope and name"
        uuid family_id FK
        text scope "family or global"
        text name
    }
```

The sequencing-QC limits. A family names its profile by key in `metadata`, and each recorded
change names it by key as well:

```mermaid
erDiagram
    qc_threshold_profiles ||--o{ qc_thresholds : "profile_id (cascade)"
    qc_threshold_profiles |o..o{ qc_threshold_changes : "profile_key"
    qc_threshold_profiles |o..o{ families : "metadata qc_profile"

    qc_threshold_profiles {
        uuid id PK
        text key UK
        boolean is_default "one profile at most"
    }
    qc_thresholds {
        uuid id PK
        uuid profile_id FK "unique with metric_key"
        text metric_key
        double warn_value
        double error_value
    }
    qc_threshold_changes {
        uuid id PK
        text profile_key "qc_threshold_profiles.key"
        text metric_key
        text reason
    }
```

| Table | Holds |
| --- | --- |
| `family_statuses` | the admin-managed workflow statuses; `families.status_id` points here. Seeded: `solved`, `strong_candidate`, `reviewed_no_candidate`, `closed`, `analysis_in_progress`, `data_ready`, `waiting_for_data`, `loading_failed`, `no_data_expected` |
| `families` | a family: its `family_id`, `purpose`, PED text, status, assignee, reviewer and `metadata` (below). `purpose` says what the family is in CoGA for: `patient` (the default), `control`, `eqa` (external quality assessment) or `training` (`families_purpose_check`); only a patient family counts among CoGA's families (`family_purpose.COUNTED_FAMILY`; [clinical-traceability.md](clinical-traceability.md), "What a family is in CoGA for"). Each save that changes the purpose, status, assignee or reviewer is a clinical audit event (`family_case_set`). The PED text (`pedigree`) is the one the family's last import or Family Builder save wrote. The family response instead serves a PED text written from the stored members and parent-child relationships (`pedigree_text.py`, as the PED download does), in the stored text's member order; the pages draw that one. The stored text can disagree with the structure (a package import of an existing family replaces the text but not the relationships or sexes) |
| `samples` | a sample: its `sample_id`, family, sex, `tissue` (the tissue its DNA was taken from, one of CoGA's list, `sample_tissue.py`, which `samples_tissue_check` holds; null for none recorded) and `metadata` (below) |
| `family_members` | a sample's place in its family: role (`proband`, `father`, `mother`, `sibling`, `embryo`, `fetus`: a pregnancy's fetus, several in a family of several pregnancies, `relative`), clinical and carrier status, active flag. `clinical_status` (`affected`, `unaffected`, `unknown`) is the one stored phenotype: every reader derives whether a member is affected from it (`services/clinical_status.py`: `affected` only; `unaffected` known not to be; `unknown` neither) |
| `family_indications` | what a family is analysed for: one row per indication, numbered from 1 (`position`, unique in the family; a family holds at most five), with its `label`, its region of interest (`roi_query`, the gene or locus asked for, and where it resolved on the family's assembly: `roi_label` (its name: the gene, or for a region the genes it lies in, at most three and how many more, else the region as written), `roi_source` `gene` or `region`, `roi_assembly_id`, `roi_chr`, `roi_start`, `roi_end`; the locus is null when the query was not found), its `inheritance_model` (`AD`, `AR`, `XLD`, `XLR`, `mitochondrial`, or null) and `clear_donor`, the donor stated to be without its disorder (`egg`: the egg donor is not a carrier; `sperm`: the sperm donor is unaffected; or null), which a CHECK takes only under `XLR`. `causal_variants` lists its causal variants, at most two (a CHECK): each with `chr`, `pos`, `ref` and `alt` in their minimal form or without a position, a `name` (HGVS, or in words) and `carried_by` (`father`, `mother`, `both` or null). They are patient data, and no call reads them. A package import, a PED upload and the family page's indication editor (`PUT /families/{id}/indications`, `family_indication_editor.py`) write it through `family_indication_writer.py`, which records each change on the family's clinical audit trail (`family_indications_set`), and `family_indications.py` reads it; the haplotype view and the NIPT coverage check read every indication's region, the embryo calls each indication's region, model, stated donor and members' statuses. An import fills `causal_variants` in only where the indication holds none |
| `family_indication_members` | each member's statuses for an indication's disorder: `clinical_status`, `carrier_status`, `carrier_type`, `carrier_evidence` and the `pgt_role` (`affected_parent`, `index`, or null), keyed by the indication and the sample, both cascading. `carrier_evidence` holds under `test` the carrier test the status rests on (`variants`, which of the indication's causal variants it looked for, by number, and its `report`'s number), beside the derivation an import writes (`derived_from`, `inheritance_model`), which an edit of the test leaves as it is. The embryo calls read these, never `family_members`: a member the indication does not list is unknown for it. A PED upload copies each member's own statuses into the indication it writes; an import does so for a package's only indication (with more than one, none takes them), and writes over them the statuses each indication of the package states or derives, which never reach `family_members` |
| `family_projects` | which projects can see a family; a sample is seen through its family's projects |
| `family_relationships` | explicit links between two samples: `parent_child` (`role_a` names the parent, `sample_id_a`, as the child's `father` or `mother`), `couple`, `relative` (`sample_id_b` is related through `sample_id_a` by an unknown degree, such as a PGT index known only to be on the mother's side), or `same_individual` (`sample_id_a` and `sample_id_b` are two samples of one person, such as the plasmas of a monogenic and a conventional NIPT of one pregnancy under two sample IDs, or the plasmas of two pregnancies of one woman: one person, never one pregnancy; no roles); `source` says what made it (`pedigree`: the parents a pedigree gives; `manifest`: a package manifest's `family.relationships`; `manual`: a couple typed in, or an edit), `active = false` retires it |
| `family_structure_versions` | **append-only**, hash-chained: one row per change of a family's pedigree (its creation, a structure or member edit, a package import that changes a member's affected or carrier status, a sample deleted with its data): the version, a `structure_hash` over the members (sex, role, affected and carrier status, active) and the relationships, the full snapshot, and the family's own ID (`family_identifier`), which stays when the family is deleted (below) |
| `family_import_jobs` | package-import jobs: status, logs, validation issues and a summary per dataset, with progress (start and end; while running, the share of its files read and the time left). `family_id` is the family a job imports, committed with status `running` before the import writes anything of it (an import that cannot record it writes nothing); the report sign-out refuses a family while a job of it is queued, validating or running. A running job writes `heartbeat_at` every minute, stamped and judged by the database's clock (`now()`). A worker claims a job whose heartbeat is ten minutes old: it runs the job again if it was still `validating`, and ends it `failed` (interrupted) if it was `running`, adding a line to its log either way. An update that names a worker applies only while the job is that worker's, so the heartbeat of an import whose job was ended this way stops the import. `requested_by_id` is the account that asked for the job: the import runs as that account. Every import route needs an admin, so a user who is no admin sees no job. `requested_by` is the e-mail address it was asked under, shown with the job (a Microsoft sign-in may later change an account's address); it decides nothing. Deleting the account keeps the job, linked to no account; it can then no longer run. A job whose account is deactivated, or is no longer an administrator, before a worker takes it up does not run either: the worker ends it `failed`, with the reason, before writing anything of the family. `manifest_text` is the manifest CoGA keeps for the job, which its validation and import read instead of the package folder's own (a folder CoGA cannot write, such as a share mounted read-only), with its SHA-256 in `manifest_sha256`; both are NULL for a job that reads the folder's manifest, and `family_import_jobs_manifest_check` holds both or neither. `package_fingerprint` is the fingerprint of the package folder when the job was queued (`family_package_fingerprint.py`: a SHA-256 over each file's path, size and modification time, each link's target, and the kept manifest's SHA-256; `family_import_jobs_package_fingerprint_check`: NULL or 64 lowercase hexadecimal digits); the job imports nothing when the folder's differs as it starts. It is NULL for a folder the queue could not read |
| `import_deliveries` | packages pipelines delivered into a watched import folder (`FAMILY_IMPORT_WATCH_ROOTS`; `import_watcher*.py`): one row per package folder and package fingerprint among the watcher's deliveries (the partial unique index `import_deliveries_folder_fingerprint_key`, `WHERE origin = 'watched'`; a folder added by hand can be added again), so a folder that changes is a new delivery; an open one is checked again in place when the project its package file names, or its family or samples, change in CoGA, and superseded when the package file says a run is under way in the folder, or failed; one whose import failed is checked again in place and offered again (`ready` or `needs_attention`), superseded when its folder changed since, or gone when its folder is; one superseded or gone whose folder is as it was checked again is reopened in place. It keeps the watched folder (for a folder added by hand, the import root it lies under), the folder's path and name, its `origin` (`watched`, or `manual` for a folder a person added by hand, whose package CoGA made: `import_manual_delivery.py`), the package file as read (`marker`, `coga-package.json`) with its bytes' SHA-256 (`marker_sha256`) and the run it names, the family, the project the package file names, the `state` (`incomplete`, `ready`, `needs_attention`, `superseded`, `gone`; once a person decided, `queued`, `imported`, `failed` (until the next round offers it again) or `refused`; `changed_after_import` for the reference delivery of a family whose package folder changed, or went, after its import; `archived` for one whose gone folder a superuser confirmed as deliberately gone), the `issues` that stand in the way and the `warnings` an approver sees (code, message, path), a summary of the validation (with `family_state`, the SHA-256 of what the check read of the family in CoGA, compared each round), the package as checked, with what the file leaves out proposed by Discover and written into it (`package`), what reading the folder found (`package_check`: the file checks, each listed file's SHA-256 by its path (`sha256`: checked against the package file's checksum, or computed where it gives none, which the import records), the files listed without a checksum (`without_checksum`), what was proposed, and the files the import reads that the package file does not list, which CoGA listed in the package itself with their size and their SHA-256 in `sha256` (`proposed_files`)), which a correction and a check again reuse, the manifest the import reads, made from the package as last corrected (`manifest_text`, JSON, with `manifest_sha256`; both or neither), the last import job it was approved for (a dry run, or the import: `import_delivery_review.py`), the listing its package fingerprint was taken over (`file_listing`: each entry by its path in the package with its kind, and a file's size and modification time; NULL for a folder of more than 5,000 entries; `family_package_fingerprint.package_listing`), what changed, against a family's reference delivery (the one its record names as its data's last import as a new family or with overwrite), of the folder CoGA serves the family's source files from (`source_change`, set exactly while the state is `changed_after_import` or `archived`, a `CHECK`: `changed` with its fingerprint now and the paths added, removed and changed against `file_listing`, each list to 50 paths with its count, or `gone`, with the folder it was found in and when; for `archived`, also when, by whom and why it was confirmed as archived; `package_changed_after_import.py`), who refused a delivery, when and why (`refusal`, set exactly while the state is `refused`, a `CHECK`; the record of a sign-out over that folder state freezes it), how many rounds an open delivery's folder, or a followed imported one's, was missing, and when it was first and last seen and last changed state. Mutable state: each change of state is an event on the clinical audit chain `system:import-inbox`, which is the record |
| `family_package_deliveries` | the deliveries each family's package record names ([family_package_records.py](../backend/app/services/family_package_records.py), `families.metadata.package_imports`, one record per analysis): per family (`family_id`, cascade) and analysis key (`analysis`), the delivery the analysis's last import read (`delivery_id`; CoGA serves its source files from that delivery's folder), its reference delivery (`reference_delivery_id`: the last import as a new family or with overwrite) and that import's mode (`import_mode`: `new_family`, `update`, `overwrite`). One row per record that names a delivery, written from the record as stored in the transaction that writes the record, and removed or rewritten when an import undone puts the record back (`link_package_record_deliveries`). The import watcher follows each reference by it, a family's page and its sign-out read each change by it, and the delivery list finds an update import under a change by it, each by `uuid` and without reading every family's metadata (indexes on both delivery columns) |
| `package_file_reads` | the package files a validation read whole ([package_file_reads.py](../backend/app/services/package_file_reads.py)): per file (`path`, absolute, indexed with `text_pattern_ops` for folder-prefix cleanup) and reader (`loader`, `text`, `track`), the file's `size`, `mtime_ns` and `ctime_ns`, and what the read found (`columns`, the sample columns; `holds_a_line`; `content`, the chromosome lengths and annotation fields its header declares and the chromosomes its records lie on, `vcf_content.py`). A validation of the file with those three unchanged takes what was found and reads nothing; a delivery's correction, checked again inside its request, so reads only what changed. Only a whole read that succeeded is kept. A cache, replaced when its file is read again and removed when the import watcher finds the folder of its delivery gone (a delivery gone, a failed one gone, or a followed folder gone after its import): no record or report reads it |
| `import_delivery_revisions` | the corrections of a delivery's package made in CoGA before it is approved (`import_delivery_revisions.py`): one row per revision of a delivery (`import_delivery_revisions_delivery_revision_key`), numbered from 1, with what it changed (`changes`: each field's path, its kind, its value before and after), the `reason` (1 to 2,000 characters), who made it (`created_by`, `ON DELETE SET NULL`, and `created_by_name`) and when, the whole package after it (`package`) with its SHA-256, and the SHA-256 of the package it was made on (`base_sha256`). The import reads the latest; the family's record names it. **Append-only**: `import_delivery_revisions_block_mutation` refuses UPDATE and DELETE but for the nulling of `created_by`, and `05_grants.sql` revokes UPDATE, DELETE and TRUNCATE from `coga_app`. Each revision is also an event on the `system:import-inbox` chain |
| `individual_hpo` | per-person HPO terms, each `present`, `absent` or `unknown`. An analyst of the family's project or an admin adds, changes and removes them; a package import brings them in. Each change, an import's too, is a `phenotype` event on the clinical audit trail ([clinical-traceability.md](clinical-traceability.md)) |
| `repeat_expansions` | TRGT repeat calls per sample |
| `sample_paraphase_results` | Paraphase copy-number and haplotype results per sample |
| `sample_gene_depths` | how deep a sample was read over each gene's exons, one row per sample and analysis (`analysis`, the key of the analysis's package record), read at import from the per-region depth of the package's QC (`filename`; `services/gene_depth.py`). `genes` holds, by the gene's symbol, its mean, lowest and highest region depth and its measured and all exon bases, for each gene with a measured base; `region_length` is the median length of the regions that lie over exons. The *Gene coverage* page and the signed record read it against the limits of the QC metric `gene_coverage.region_depth` |
| `nipt_artifact_variants` | the recurrent-artifact list for monogenic NIPT, per assembly and assay: entries added one by one, imported from the NIPT-M pipeline's recurrent table (as `curated`) or seeded from the cohort (`auto`) (see [monogenic-nipt.md](monogenic-nipt.md) and [data-import.md](data-import.md#the-nipt-artifact-list)) |
| `sample_interval_track_sources` | one row per sample, track type (`coverage`, `segments`, `apcad`, `apcad_pcf`, `apcad_segregation`, `haplotype`, `target_coverage`), source and file, with its row count; the rows themselves are in ClickHouse. A `haplotype` row's `metadata.pedigree_basis` holds what its blocks were built for besides the genotypes (the index couple, the couple's children in the file, each as its samples, and the samples' sexes), which the PGT analysis compares with the pedigree |
| `small_variant_reviews` | the classification, ACMG criteria, tags, notes and evidence snapshot of a small variant in a family, in one of its analyses: `analysis` is the family's analysis the review was made in, by its key (`families.metadata.analyses`: one pregnancy's NIPT, `monogenic_nipt:ZW1`), '' for one made while the family held none, one review per family, analysis and variant (the unique indexes lead with the family; the Variant Explorer's read of a page's reviews by `variant_id` across the projects' families uses `idx_small_variant_reviews_variant_id`). `alleles` holds the variant's alleles in their minimal form (`clickhouse_variant_ids.record_alleles`), written with every save: the same for a variant however a VCF writes it, so another family's review of the variant is found by it (`services/earlier_classifications.py`, `idx_small_variant_reviews_alleles`). A reading for an analysis reads its own review of a variant, else the one stored under no analysis the family holds; a save writes the analysis's own, kept empty while it hides such a shared review that holds something (`services/analysis_reviews.py`, [clinical-traceability.md](clinical-traceability.md#reviews-per-analysis)). The classification is free text: the dialogs write the class label in sentence case ("Likely pathogenic - class 4"), and a save stores the class label as sent, trimmed; the filters and the Variant Explorer read a class label whatever its case. A review may hold its class as a class tag (`acmg_class_4`) without the text; the family page, its CSV export and the Variant Explorer then show the tag's class (`review_pg_utils.py::review_class_label`, in the frontend `normalizeReviewClassification`), each CSV export with the classification as stored beside it (*Classification text*), and the classification filters, the family search's and the Explorer's, keep a review, or its compound-het pair review, by the class it shows (`review_shows_class`; in the Explorer's SQL `review_class_label_sql`). A quick tag toggle sends the classification back as stored, so it writes no classification change; the review dialog changes it, with the class tags, only when another class is chosen. `classified_for` is the condition the class is given for (`condition`, `condition_id` a MONDO or OMIM number or null, `inheritance` or null), NULL when none is named: a save that leaves it out keeps it, and a review that shows no class holds none (`review_pg_utils.saved_classified_for`). `acmg` holds each criterion with its strength, evidence, the analyst's `note` and its `pmids`. `tag_metadata` holds who added each tag and when; `note_updated_by` and `note_updated_at` who wrote the note and when, set exactly when the note is (`small_variant_reviews_note_author_check`): a save that writes or changes the note records itself, one that leaves it as it is keeps them, while `updated_by` and `updated_at` are the review's last save (`review_pg_utils._note_authorship`). `classified_by` and `classified_at` say who classified the variant last, and when, both or neither set (`small_variant_reviews_classified_check`): the save that changed the class the review shows, its ACMG record or the evidence frozen with it, or `classified_for`; any other save keeps them, and a review with neither a class nor a scoring has none (`review_pg_utils.classification_authorship`) |
| `structural_variant_reviews` | the same for a structural variant or CNV, per analysis as a small variant's (`analysis`), its tags, its note and its class with who wrote them and when as a small variant's (`structural_variant_reviews_classified_check`), with the CNV ACMG points, the condition the class is given for (`classified_for`, as a small variant's) and the evidence snapshot of the CNV classification. The CNV dialog writes its class label as the classification and its class key as `cnv_class`. The SV page shows a review's class from the classification and the tags, as the family page does (`review_class_label`), and the SV search's classification filter keeps an SV by that class (`review_shows_class`); a `cnv_class` without the text shows no class and is not read |
| `repeat_expansion_reviews`, `paraphase_reviews` | the analyst's review of a repeat locus (`locus_id`, the catalogue's TRGT TRID) and of a Paraphase region (`gene_symbol`, Paraphase's region key), one per family and assembly (`UNIQUE (family_id, assembly_id, key)`). It holds tags from the review-tag catalogue, a note (with who wrote it and when, as a small variant's: `note_updated_by`, `note_updated_at`), and a classification on the type's scale (`classification`, checked: for a repeat `pathogenic_expansion`, `reduced_penetrance`, `premutation`, `intermediate`, `normal`, `uncertain`; for a Paraphase region `affected`, `carrier`, `risk_allele`, `normal`, `uncertain`), beside CoGA's automatic status, which it never changes. `evidence_snapshot` holds the calls a classification or the Report tag rests on (`captured_at`, `evidence`: the locus's or region's entry as the signed record freezes it), frozen when a save sets or changes the classification or adds the Report tag; the sign-out compares it with the calls then. A save that says nothing deletes the review. Each change is a clinical audit event (`variant_id` `repeat:<locus_id>` or `paraphase:<gene_symbol>`); see [docs/repeat-paraphase-review-design.md](repeat-paraphase-review-design.md) |
| `cnipt_target_assessments` | the analyst's assessment of a conventional NIPT's target (`target`: an autosome, `sex_chromosomes` or `segmental`), one per maternal plasma and target: `assessment` (checked: `agreed`, `maternal_or_mosaic`, `technical_artifact`, `repeat_needed`), the `note` (checked: required unless `agreed`), and who saved it last and when. It stands beside the automatic result, which it never changes; `assessed_verdict` and `assessed_reasons` are the result it was made of, so a target whose result is another one now is asked for again at sign-out. Removing the assessment deletes the row. Each change is a clinical audit event (`variant_id` `cnipt:<sample>:<target>`); see [conventional-nipt.md](conventional-nipt.md#the-analysts-assessment) |
| `pgt_embryo_conclusions` | the analyst's conclusion of a PGT embryo, one per embryo sample: `results`, per indication the genetic result with the call and the one-sided line it was made beside; `chromosomes` (checked: `no_abnormality_seen`, `abnormal`, `not_assessable`, `mosaic_low`, `mosaic_high`, `not_requested`); the `note` (checked: required unless `no_abnormality_seen` or `not_requested`; the server asks for it in more cases); and who saved it last and when. It stands beside CoGA's calls, which it never changes; `made_of` is what CoGA read of the embryo then, so an embryo it reads otherwise now is asked for again at sign-out. Removing the conclusion deletes the row. An overwrite import never writes the table: the embryo keeps its sample row, and its conclusion stands while CoGA reads the same. Each change is a clinical audit event (`variant_id` `pgt:<sample>`); see [haplotype-segregation-analysis.md](haplotype-segregation-analysis.md#the-analysts-conclusion-per-embryo) |
| `small_variant_filter_presets`, `structural_variant_filter_presets` | saved filter sets, per user. A small-variant one is reusable in every family; a structural-variant one is for one family or all. The owner is the account (`owner_id`), so a preset stays its owner's when a Microsoft sign-in changes the account's user name, and is deleted with the account. One name per owner (for a structural-variant preset, per owner, family and scope). `owner` is the user name the preset was last saved under, shown with it |
| `small_variant_tag_definitions`, `small_variant_tag_definition_project_links` | the review-tag catalogue, global or per project. A tag's `key` is what reviews, saved filter presets and audit events hold. It is set once, from the label at creation (numbered, as `<slug>_2`, when another tag, renamed or deleted, already holds that slug); an edit changes the label, never the key. A delete sets `is_active = false` and keeps the links, so the reviews that hold the tag still show it; no review save adds an inactive tag. No row is ever removed, so a key stays taken. A project's deletion (`delete_project_record`) first deactivates the tags whose `project_id` is the project, under the definitions lock (`pg_advisory_xact_lock(hashtext('small_variant_tag_definitions'))`), in the deletion's transaction; the foreign key then sets their `project_id` to NULL (`ON DELETE SET NULL`). Such a tag stays a `project` tag, inactive and without a project, so no list reads it as global; its links to the deleted project go with it, those to other projects stay. `small_variant_tag_definitions_scope_project_check` holds a `global` tag to no project and an active `project` tag to one: a project still holding an active tag is never deleted. A family's own tag list (`GET /api/families/{family_id}/small-variant-tags` with `include_inactive`) also lists, inactive and without their projects, the tags its reviews hold (`tags` and `compound_het_tags` of `small_variant_reviews`, `tags` of `structural_variant_reviews`, `repeat_expansion_reviews` and `paraphase_reviews`) that its projects do not, so a family that left a project, or whose project was deleted, still shows each tag by its label and colour; it lists no other project's tag |
| `family_sv_gene_index_status`, `family_sv_gene_index_svs`, `family_sv_gene_index` | per family, which genes its structural variants overlap, for the second hits in them ([snv-sv-compound-het.md](snv-sv-compound-het.md)): when and from which SV data version (`sv_data_version`, below) and gene reference the index was built; each SV that overlaps a gene, once, with its calls; and a row per gene and SV with the exons or introns it overlaps. Deleting the status row deletes the other two's. The index is rebuilt at next use once the family's SVs or the gene reference have changed |
| `family_variant_ranking_cache` | cached prioritised rankings (see [variant-ranking-cache.md](variant-ranking-cache.md)) |
| `qc_threshold_profiles` | named sets of sequencing-QC cut-offs, one per assay type (below) |
| `qc_thresholds` | per profile and metric, a warning and an error bound (either may be null) |
| `qc_threshold_changes` | **append-only** history of every cut-off edit (below) |

A `CHECK` (`sample_interval_track_sources_track_type_check`) holds
`sample_interval_track_sources.track_type` to the track types above, `target_coverage` (for the
NIPT-M pair) and `apcad_segregation` (an embryo's segregation table, for the parental-origin view)
among them.

`repeat_expansions.status` is a call's status as its import classified it: `normal`, `review`,
`not_assessed`, `intermediate`, `premutation`, `pathogenic` or `unknown` (no call).
`not_assessed` is a call at a locus without thresholds: no catalogue row names its TRID, or the
row states no intermediate, premutation or pathogenic threshold (a count inside the benign range
such a row states is `normal`). The repeat page and the genome tracks both classify the call
again against the current catalogue, so both show the same status, whatever catalogue the import
read.

A `CHECK` (`repeat_expansions_status_check`) holds the status to these values.

A call whose TRID names several STRchive loci (the gene of ARX or HOXA13) and whose region
picks none of them is stored without thresholds. `repeat_expansions.metadata` holds the reason
under `locus_not_resolved`, and the repeat page shows it with the call.

`sample_paraphase_results.total_cn`, `gene_cn` and `highest_total_cn` are `integer` columns
filled from each sample's Paraphase JSON (Paraphase 4 writes `gene_cn` under a result's
`region_specific_info`, Paraphase 3 at its top level); `payload` holds the result as Paraphase
wrote it. A copy number they cannot hold (below −2,147,483,648
or above 2,147,483,647) fails the `paraphase` dataset before any sample's results are replaced,
as a TRGT position beyond any chromosome fails the TRGT file. A copy number that is not a
number is stored as null.

JSON keys that package import writes into the `metadata` columns:

| Column | Key | Contents |
| --- | --- | --- |
| `samples.metadata` | `sequencing_qc` | the sample's sequencing QC of each analysis, keyed as the family's `package_imports` are (the analysis whose import recorded it, `unspecified` for a package that names none): read metrics (NanoPlot), depth (mosdepth, or the PGT pipeline's mean coverage), alignment metrics (`alignment`, from Qualimap), the sex ngs-bits read (`sex_check`, which the Sample-QC sex check compares for a sample without chrX genotypes, read from the QC of the analyses it checks, sorted by key, then from that of a package that named none: the first holding an ngs-bits call), an embryo's PGT QC (`pgt`: allele drop-out and drop-in, Mendelian concordance before and after imputation, as percentages) and the path of the QC report, package-relative, served from that analysis's package folder and from nowhere else. An import of an analysis clears its own analysis's entry of every sample of the family before its first dataset, and its `qc` dataset writes it again; the others are kept: a sample sequenced short-read and then long-read has the QC of each, each judged against its analysis's cut-offs (*Sequencing-QC limits*, below), and a re-import that carries no QC of a sample leaves none of that analysis |
| `samples.metadata` | `alignments` | the sample's CRAM/BAM of each analysis, keyed as the family's `package_imports` are (the analysis whose import recorded it): the format and the path and index, package-relative (`format`, `path`, `index_path`). IGV reads each in its analysis's package folder, never in another analysis's nor in the family's folders: one whose file is gone is missing; a sample sequenced short-read and then long-read has one of each. An import of an analysis clears its own analysis's entry of every sample of the family before its first dataset, and its `alignments` dataset writes it again; the others are kept |
| `samples.metadata` | `signal_tracks` | per source, the package-relative paths of the HiFiCNV depth, MAF and copy-number files and the analysis whose import recorded them (`package`), served to IGV from that analysis's folder in the family's `package_imports` |
| `samples.metadata` | `package_imports` | per analysis the sample was imported for (the key of the family's record), the package's provenance for the sample: `source` (`family_package`), per dataset the files the sample's entry named (`datasets`, package-relative) and when the import registered them (`registered_at`). An import replaces its own analysis's entry and keeps the others |
| `samples.metadata` | `mtdna` | the mtDNA haplogroup the mutserve annotation of the sample's chrM calls names most often (`haplogroup`) and how many variants name it (`haplogroup_support`); empty when it names none. Each import of the sample's calls replaces it |
| `samples.metadata` | `ccnv` | a conventional NIPT's maternal plasma: its ccnv QC file as ccnv wrote it (`qc`: read metrics, fetal-fraction estimates, fetal sex, sex-chromosome call, limits of detection, warnings) and the file's path in the package (`qc_file`) |
| `samples.metadata` | `sv_files` | the file name per structural-variant source |
| `samples.metadata` | `assays`, `assay_panels` | from the manifest's `samples` entry (kept whole under `package_sample_metadata`): each import adds the entry's `assay` to the sample's `assays`, so one plasma may hold `nipt_cfdna` (the maternal-plasma cfDNA of a monogenic NIPT) and `cnipt_cfdna` (that of a conventional NIPT). `assay_panels` keeps the capture panel each analysis's package named (its `assay_panel`), keyed as the family's package records are: an import sets its own analysis's (none named, for a sample its package lists, removes it) and keeps the others'. The NIPT artifact list is scoped by the plasma's monogenic NIPT's (`nipt.assay_key_for_sample_metadata`; a plasma is one pregnancy's) |
| `sample_interval_track_sources.metadata` | `normalization` | the transform the import applied to a track's values before storing them: `log2_ratio_to_diploid` on a HiFiCNV copy-number track (`segments`: log2 of the copy number over 2); `log2_ratio_to_autosomal_median` on a HiFiCNV depth track (`coverage`: log2 of the depth over the sample's autosomal median, held in `autosomal_median_depth`); or `none` on a depth track whose file gave no usable autosomal median (`autosomal_median_depth` null, or at or below zero), whose depths are stored as read. A track without the key holds its file's values. The track availability serves each coverage track's normalization (`coverage_normalizations`) |
| `sample_interval_track_sources.metadata` | `content` | what a coverage BED (source `web`) declared it holds when it was loaded: `read_depth` or `log2_ratio`, from the BED upload's `content` or the package manifest's coverage entry, or `unknown` for a manifest entry without it. Other tracks' records have none. With `normalization` it decides what each coverage track holds (`coverage_read_depth.py::coverage_track_content`): for a coverage BED, what it declared; for another track, what its transform made of its file (read depth after `none` alone, a log2 ratio after a log2-ratio transform, else unknown; without the key, a WisecondorX or QDNAseq file's log2 ratios, any other caller's unknown). The track availability serves it (`coverage_contents`). The viewers draw read depth on a depth axis, a log2 ratio on their log2-ratio axis, and an unknown track on its own range without an axis. The readers that take coverage values as read depth (the mtDNA coverage and its `mtdna.mean_depth` verdict; the NIPT coverage check without a per-target table) read one `coverage` track per sample that holds read depth: a coverage BED declared as read depth, or a track whose records all name `none`; never a log2 ratio, nor a track of unknown kind. Each track they leave out is named with the reason (the mtDNA QC notes, the NIPT check's `coverage_notes`). A sample with two read-depth tracks is read from its BED |
| `sample_interval_track_sources.metadata` | `uploaded_from` | where the track's file came from: `web` for a single-file upload (the BED upload, the imputed-genotype upload's haplotype blocks), `family_package` for a package import's dataset (its WisecondorX, QDNAseq and HiFiCNV tracks, the APCAD tracks of a VCF or of a BED, the PCF tracks, its coverage BEDs and its per-target coverage tables), `demo-script` for the demo quartet loader. The single-file BED upload and a package's coverage BED share the source `web`, so without this key no record says which of the two loaded a sample's coverage BED. The signed record names it for each coverage track (`coverage_tracks` in `report_signouts.snapshot`: `upload`, `package`, or null when the record says nothing) |
| `sample_interval_track_sources.metadata` | `segment_calls` | on a WisecondorX or QDNAseq `segments` track: what CoGA made the sample's gain and loss calls of its segments with (`segment_calls.py::segment_calls_record`), also for a sample without a call: their number (`calls`), the sex read from chrY (`karyotype`, null for WisecondorX), the chromosomes no call could be made on (`unread_chromosomes`), and the bounds, each with its QC profile. Each import that stores segments writes it anew for every sample of the family. The list of an embryo's large gains and losses reads it (`pgt_copy_number.py`), and is not shown where the stored calls are not that many |
| `families.metadata` | `pipeline` | the Nextflow run parameters of each analysis whose package carried a run record, keyed as the family's `package_imports` are (reference build, callers, annotation caches; for the PGT pipeline the affected parent, ROI and QDNAseq bin size, and the callset and phasing panel it started from); an import of an analysis clears its analysis's before its first dataset, its `pipeline_info` dataset records it again, and the others' are kept, so a family sequenced short-read and then long-read keeps both runs', and a re-import without a run record leaves none of that analysis |
| `families.metadata` | `pipeline_qc` | the QC the PGT pipeline reported for the family as a whole: the KING kinship, IBS0 and SNP count of every pair (`kinship`), the analysis of its package (`analysis`), and the files they came from. The Sample QC shows it beside its own kinship (REQ-QC-009); an import of that analysis removes it first |
| `families.metadata` | `haplotype_phase_corrections` | the parents' phase switches the haplotype blocks undid, one per switch (a short swap in a parent's phase is undone by two, one at each end): the parent and its side, the chromosome, the position from which its two haplotypes are swapped, the end of the children's switches, and how many informative children switched, out of how many. Replaced at every haplotype import; the lineage colouring and the phased markers read the parents' phase through them |
| `families.metadata` | `pipeline_haplotype_origin` | the PGT pipeline's reading of which haplotype of the affected parent is the affected one: the parent, the sites each haplotype shares with the index's affected and normal haplotypes, and the pipeline's conclusion. Taken away when the haplotype blocks are replaced. Evidence only, shown beside the embryo calls (`GET /families/{id}/pgt-analysis`, `pipeline_reading`); CoGA's risk-haplotype inference does not read it |
| `families.metadata` | `package_imports` | the family's package records, one per analysis it was imported for, keyed by the analysis's key: the package's `analysis_type`, for a monogenic or a conventional NIPT with its `pregnancy_id` (`monogenic_nipt:ZW1`; `unspecified` for a package that names no analysis type). An import replaces its own analysis's record and keeps the others ([data-import.md](data-import.md#several-analyses-in-one-family)). A record holds: `source` (`family_package`); `folder_path`, the folder's real path, which the package list reads to name the families imported from each folder (`imported_package_folders.py`); the manifest the import's job kept (`manifest_source`: `coga`; a managed copy among the family's `raw_import_files` as dataset `manifest`) and its SHA-256 (`manifest_sha256`); the datasets, the manifest's `schema_version`, `family_id` and own `metadata`; when the import registered it (`registered_at`); `package_fingerprint`, the folder's fingerprint taken before the import read it; `members`, the sample IDs the package listed, sorted ([data-import.md](data-import.md#the-existing-familys-members)); `sources`, the storage sources its import writes, per kind of data (`small_variants`, `structural_variants`, `tracks`, `repeats`, `paraphase`, each a sorted list, every kind present; `family_package_records.package_sources`, from the package's enabled datasets), which scope the analysis's sign-out ([clinical-traceability.md](clinical-traceability.md#one-sign-out-per-analysis)), stopped by a record whose `sources` or `datasets` are not in this shape; `delivery`, the delivery every import comes from, a watched import folder's or one added by hand (its id and `origin`, the pipeline's run, the package file's SHA-256, the package fingerprint, the revision imported, the SHA-256 of the package imported and every correction); `import_mode` (`new_family`, `update` or `overwrite`) and `reference_delivery`, the delivery the analysis's data was last imported from whole, against which the import watcher and a sign-out check the folder CoGA serves the analysis's source files from ([data-import.md](data-import.md#after-the-import-a-package-folder-that-changes)); and what an import undone puts back (`put_back_family_package_record`): `previous_import`, the analysis's record before this import (without its own `previous_import`; absent for its first import), `previous_analyses`, the family's `analyses` as they were, and `previous_samples`, per sample whose metadata the registration changed, the values of the keys it writes (`package_sample_metadata`, `assays`, `assay_panels`, `package_imports`; null for a key the sample lacked). An import is undone when its package changed while it was read, when it failed and the family was put back from its snapshot, or when it failed after its registration and before its first dataset; it also removes the raw-file rows of its package folder when no record names that folder any more, with the copy of the manifest kept for its job, and leaves the other analyses' records as they are ([data-import.md](data-import.md#a-package-that-changes-after-it-was-checked)). The files recorded on the samples are served from the folder of the analysis whose import recorded them, when it lies below `FAMILY_IMPORT_ROOTS` (`alignments`, `sequencing_qc`, a signal track's `package`) |
| `families.metadata` | `analyses` | each import adds its analysis's key (as `package_imports` keys it) to `analyses`, so one family may hold the monogenic and the conventional NIPT of each pregnancy; the Family Builder sets a monogenic NIPT of the pregnancy it is given (`monogenic_nipt:ZW1`). A reader asks for the analysis types (`family_analysis_types`, the keys up to their pregnancy) or reads an analysis by its key (`family_analyses`) |
| `families.metadata` | `import_incomplete` | set by an import that failed for some datasets and kept the others. It holds the datasets that failed and those that imported, when, and the import job (after a failed overwrite whose restore failed too, other than by refusing without its whole backup: every dataset of that import as failed, none as imported). For each failed dataset it holds every scope it failed for, oldest first, each with the job that holds its error, the analysis of the import it failed in (`analysis_type`: the key of its package record; null for a single-file upload's), when, and what that import did import (`failed_scopes`); the analyses of its failures (`failed_analysis_types`), by which a sign-out of one of the family's analyses keeps only that analysis's failures and those of no analysis; and the job of its latest failure (`failed_jobs`, which the family pages and a sign-out name; null for a failure outside an import job, a single-file upload's, which they name with no job). In `failed_scopes` a later failure keeps an earlier one's; a failure of the same dataset under another callset, other samples or another analysis never replaces it; the same scope failing again in the same analysis is one failure, with its latest job. A completed import of the same analysis removes each failure it brought again for that scope (imported, imported with warnings, or registered when its package carries nothing CoGA imports for the dataset), as does each single-file upload; the flag goes with the last failure. Once what is left is one job's, that job becomes the flag's `job_id`. An admin's deletion of a sample removes the sample from each failure's scope as it commits: a failure that named only that sample goes, one that named others too keeps them, and one of a family-level file (no samples) stays; the flag goes with its last failure (no import or upload can bring a deleted sample's data again, so a failure naming it could never be cleared). A value in any other shape is never read: reading it raises, so a sign-out fails on it and no import, upload or deletion changes it |
| `families.metadata` | `import_unfinished` | the imports that have begun writing the family and not finished, by job: when each began, the analysis it is of (`analysis_type`: the key of its package record; null for an upload's or a deletion's mark, which is every analysis's), its datasets and those it finished. A sign-out of one of the family's analyses is gated by that analysis's entries, those of no analysis and every restore's. An import writes its entry before its first write (and again once it holds the family's variant-write locks) and removes it when it ends, so an entry that stays names an import whose process stopped part-way. The entry records each dataset's scope (`scopes`: the small variants' callset, as `imported_scopes` records it; a per-sample dataset's samples; `empty` for a dataset that carries nothing CoGA imports, which any import of the dataset completes), and `reviews_recorded` once what became of the reviewed variants is on the clinical audit trail ([clinical-traceability.md](clinical-traceability.md#reviewed-variants-an-overwrite-changed)). Only an `overwrite` of the same analysis that imports again, for that scope, what the import had not finished removes it. **A failed overwrite:** once its restore begins, its entry names every dataset of the family that ClickHouse holds (`imported_scopes`: the restore puts Postgres back in one transaction, so a dataset Postgres alone holds cannot be left partly written) and every dataset of the import, none finished, each listed with its scope, one sample at a time, under `whole_family`. A restore that puts the family back or refuses to start removes the entry; one that fails part-way (or whose process stops in it) leaves it. Each `overwrite` that completes, and each single-file upload with `overwrite`, removes from it what it brought again; the entry goes with the last item. **A single-file upload** that writes ClickHouse (small variants, structural variants, interval tracks) writes an entry of its own before its first write there, keyed `upload-` and an id, with no job, committed apart from the upload. In the same `whole_family` shape it lists what the upload may leave partly written or missing (its callset; its caller's calls of every sample its rewrite deletes; the sample's track). The upload's commit removes it. A failure removes it once nothing is missing; otherwise it stays and gates sign-out until each item has been brought again with `overwrite`. **A deletion** of the family's data that deletes or rewrites ClickHouse rows (an admin's deletion of a sample, of its SVs or of the family; a PED upload or manual family that replaces it; a structure change that clears its data) writes an entry keyed `deletion-` and an id the same way, before its first write there. It lists each dataset the family holds that the deletion may leave partly written or missing; an item that stands for one sample's part of a family-level file names the sample (`sample`). Its commit removes it (with the family, for a deletion of the family). The deletion of a sample removes that sample's items from every `whole_family` entry, and the sample from each dataset's scope in an import's own entry: a dataset whose scope named only that sample goes, and the entry goes with its last dataset. A failure leaves exactly what its writes may have left missing, or removes the entry ([data-import.md](data-import.md#the-mark-of-an-upload-that-did-not-finish)) |
| `families.metadata` | `imported_scopes` | what the family's imports imported and its single-file uploads brought, by dataset, each with its scope: `source`, the callset the small variants were stored as (the `source_format` an SNV dataset declares, or with `auto` the one its file holds, read before the import's first write; `auto` itself names no callset and nothing completes it, [data-import.md](data-import.md#the-small-variant-callset-an-import-records)); `samples`, one sample at a time for a per-sample dataset, null for a family-level file; for a coverage BED, `content`, what it declared it holds, which a later record of the same sample's BED replaces and no overwrite compares. A dataset that carried nothing CoGA imports is not recorded: the family holds nothing of it. An import adds what it imported when it ends, with its flag or its clear, and what a stopped import had finished once that import's entry goes. An upload adds what it brought in the transaction that commits it, under the package dataset that brings the same data or under a name of its own (`sv_<caller>`, `bed_<type>`; [data-import.md](data-import.md#what-an-upload-records)). Whatever a failed overwrite's restore may remove besides its own datasets, its entry in `import_unfinished` names all of it |

A family's `metadata` also holds `derived_data_status` (which analyses an edit made stale, and
whether a structure update kept the imported data; see
[family-member-management.md](family-member-management.md)) and `qc_profile` (below).

**Sequencing-QC limits.**

- A family's sequencing QC is judged per analysis, bound by bound
  (`qc_threshold_service.resolve_analysis_qc_thresholds`). Each metric's warning bound and its
  error bound of an analysis each come, on their own, from the analysis's own profile; else from
  the profile the family names (`families.metadata->>'qc_profile'`); else from the `is_default`
  profile. So a warning-only cut-off in the analysis's profile keeps the default's error bound.
  The analyses with a profile of their own are in `ANALYSIS_QC_PROFILES`: `long_read_wgs`,
  `long_read_adaptive_sampling` (judged on its depth over its targets, `depth.target_mean_depth`,
  and records no genome-wide depth: [data-import.md](data-import.md#4-package-layout-and-manifest)),
  `short_read_wgs`, `pgt`, and the NIPTs (`monogenic_nipt` → `nipt_monogenic`,
  `conventional_nipt` → `nipt_conventional`). An analysis without one, such as that of a package
  that names none (`unspecified`), is judged by the family's profile and the default. A verdict
  lists the profiles read, in that order, and names for each metric the profile each bound came
  from (`warn_profile_key`, `error_profile_key`). Two bounds from two profiles may stand in an
  order neither profile alone accepts; the error bound is tested first, so the metric still
  fails. The mtDNA QC is judged the same way, by the profile of the analysis whose package
  record lists the mitochondrial callsets (`mitochondrial_analysis._mtdna_analysis`), or, when no
  record or more than one does, by the family's profile and the default.
- A partial unique index allows only one default profile.
- The seeded profiles (`default`, `long_read_wgs`, `long_read_adaptive_sampling`, `short_read_wgs`,
  `short_read_panel`, `nipt_monogenic`, `nipt_conventional`, `pgt`) are empty, because the
  laboratory agrees the cut-offs. The conventional NIPT's result rule reads the bounds `cnipt.*` from
  `nipt_conventional` and applies a provisional value of its own, marked so in the result, to a
  bound QA has not set ([conventional-nipt.md](conventional-nipt.md#the-result)). The monogenic
  NIPT's QC gate reads `mnipt.expected_fetal_reads` from `nipt_monogenic` the same way, with a
  provisional error bound of 40 ([monogenic-nipt.md](monogenic-nipt.md)). A new profile
  (`POST /admin/qc-thresholds/profiles`) inherits none. Its key comes from the label and never
  changes, since families refer to it.
- Code defines which metrics exist and whether a low or a high value fails
  (`qc_threshold_service.QC_METRICS`); only the bounds are configuration. `direction` is copied
  onto each row so it stays readable.
- Each edit to a bound requires a reason. `qc_threshold_changes` records it with the replaced
  value, the new value, the reason and the user; the request log alone could not say what the
  old value was.

### 04_traceability.sql: provenance, audit and integrity

The provenance of a family's data, and the schema ledger:

```mermaid
erDiagram
    families ||--o{ raw_import_files : "family_id (cascade)"
    samples |o--o{ raw_import_files : "sample_id (cascade)"
    raw_import_files ||--o{ raw_file_download_tickets : "raw_import_file_id (cascade)"
    users ||--o{ raw_file_download_tickets : "user_id (cascade)"
    families ||--o{ family_annotation_manifest : "family_id (cascade)"
    assemblies |o--o{ family_annotation_manifest : "assembly_id (set null)"
    families ||--o{ family_analysis_gene_panels : "family_id (cascade)"
    gene_panels ||--o{ family_analysis_gene_panels : "panel_id (restrict)"
    families ||--o{ family_analysis_requests : "family_id (cascade)"
    families ||--o{ family_analysis_pregnancies : "family_id (cascade)"
    families ||..o{ family_record_changes : "family_id, by trigger"
    samples ||..o{ cohort_membership_changes : "by trigger, every family"
    genes ||..o{ reference_changes : "by trigger, every reference table"

    raw_import_files {
        uuid id PK
        uuid family_id FK "unique with sample_id and storage_path"
        uuid sample_id FK
        text dataset
        text storage_path
        text sha256
    }
    raw_file_download_tickets {
        text ticket_hash PK "SHA-256 of the ticket"
        uuid user_id FK
        uuid raw_import_file_id FK
        timestamptz created_at
        timestamptz expires_at
    }
    family_annotation_manifest {
        uuid id PK
        uuid family_id FK, UK "unique with analysis_type"
        text analysis_type UK "the analysis whose import recorded it"
        uuid assembly_id FK
        jsonb modules
        text source "manifest, vcf_header or manual"
    }
    family_analysis_gene_panels {
        uuid family_id PK, FK
        text analysis PK "the analysis key, empty: the family holds none"
        uuid panel_id PK, FK
        text set_by
        timestamptz set_at
    }
    family_analysis_requests {
        uuid family_id PK, FK
        text analysis PK "empty: the family holds none"
        text request_id
    }
    family_analysis_pregnancies {
        uuid family_id PK, FK
        text analysis PK "the key of a NIPT"
        text gestational_age "null: not stated"
        text_array circumstances "null: not stated, empty: none known"
        boolean set_by_analyst
    }
    family_record_changes {
        uuid family_id PK "no foreign key"
        bigint transaction_id PK
    }
    cohort_membership_changes {
        bigint transaction_id PK
    }
    reference_changes {
        bigint transaction_id PK
    }
    alembic_version {
        varchar version_num PK
    }
    schema_baselines {
        boolean singleton PK
        text digest "SHA-256 of the five baselines"
    }
```

The audit trail. A dotted `prev_hash` loop is a hash chain: each row holds the `row_hash` of the
row before it on its chain, one chain per `family_identifier`. An integrity anchor holds the
head of every chain, `family_structure_versions` included, and the hash of the anchor before it.
The ancestry PCA tables of this file have a diagram of their own
([Exploratory ancestry PCA](#exploratory-ancestry-pca)).

```mermaid
erDiagram
    audit_log_events }o--o| users : "user_id (set null)"
    ui_events }o--o| users : "user_id (set null)"
    users |o--o{ clinical_audit_events : "actor_id (set null)"
    families |o--o{ clinical_audit_events : "family_id (set null)"
    users |o--o{ report_signouts : "signed_out_by_id (set null)"
    families |o--o{ report_signouts : "family_id (set null)"
    families |o--o{ family_structure_versions : "family_id (set null)"
    clinical_audit_events |o..o| clinical_audit_events : "prev_hash"
    report_signouts |o..o| report_signouts : "prev_hash"
    clinical_audit_events }o..o{ integrity_anchors : "heads"
    report_signouts }o..o{ integrity_anchors : "heads"
    families ||--o{ signout_submissions : "family_id (cascade)"
    users |o--o{ signout_submissions : "submitted_by_id (set null)"
    families ||--o{ marked_searches : "family_id (cascade)"
    family_structure_versions }o..o{ integrity_anchors : "heads"
    integrity_anchors |o..o| integrity_anchors : "prev_anchor_hash"

    audit_log_events {
        uuid id PK
        timestamptz created_at PK "partition key, by month"
        uuid event_id UK "with created_at"
        uuid user_id FK
        text route_path
        integer status_code
    }
    ui_events {
        uuid id PK
        timestamptz created_at PK "partition key, by month"
        uuid event_id UK "with created_at"
        uuid user_id FK
        text event_type
        timestamptz occurred_at
    }
    clinical_audit_events {
        uuid id PK
        uuid family_id FK
        text family_identifier "the chain it is on"
        uuid actor_id FK
        text action
        text row_hash
        text prev_hash
    }
    signout_submissions {
        uuid family_id PK, FK
        text analysis PK "empty: the family holds none"
        uuid submitted_by_id FK
        timestamptz submitted_at
        timestamptz returned_at "null while it waits"
    }
    marked_searches {
        uuid id PK
        uuid family_id FK
        text analysis "empty: the family holds none"
        text kind "small_variants or structural_variants"
        jsonb search "filters, what it read, counts"
        timestamptz marked_at
    }
    report_signouts {
        uuid id PK
        uuid family_id FK "unique with version"
        text family_identifier "unique with version"
        integer version
        uuid signed_out_by_id FK
        text content_hash
        jsonb snapshot
        text row_hash
        text prev_hash
    }
    integrity_anchors {
        uuid id PK
        bigint anchor_seq UK
        jsonb heads "each chain's head"
        text anchor_hash
        text prev_anchor_hash
        text signature
    }
```

| Table | Holds |
| --- | --- |
| `alembic_version` | the schema-migration ledger: one row, the revision the database is at. Only the migration step writes it, as the owner; `coga_app` may read it ([Schema Migrations](#schema-migrations)) |
| `schema_baselines` | one row: the SHA-256 of the five baseline files the database was made from (`baseline_digest`), which revision `0001` writes. Every start compares it with its own baselines. Only the migration step writes it; `coga_app` may read it ([Schema Migrations](#schema-migrations)) |
| `audit_log_events` | **append-only** log of every HTTP request: user, route, status, duration, client address, and the request body with sensitive fields masked (an upload, an oversized body and a UI-event batch are recorded by size, the batch with its event count); a value Postgres cannot store is escaped, and each event is stored once, under its `event_id` (below). Partitioned by month and kept `AUDIT_LOG_RETENTION_MONTHS` (below, "Retention of the event logs") |
| `ui_events` | **append-only** log of UI interactions that never reach the backend (clicks, in-app navigation, an idle lock), masked before storage, escaped and stored once like `audit_log_events`; the browser's time of each, within bounds (below). Not hash-chained (below). Partitioned by month and kept `UI_EVENT_RETENTION_MONTHS` (below) |
| `raw_import_files` | every source file an import used, with its size and SHA-256, for download and integrity checks (below); an uploaded coverage BED's `metadata.content` says what it was declared to hold |
| `raw_file_download_tickets` | the single-use tickets of the admin page's raw-file downloads, one per link an admin asked for: its SHA-256 (never the ticket), the admin, the file, when it was minted and when it expires, a minute later. The download deletes its row as it redeems it, so a ticket works once; minting removes the expired rows ([security-posture.md](security-posture.md)) |
| `family_analysis_gene_panels` | the gene panels an analysis of a family is asked to be read on (`analysis`: its key, or empty for a family that holds none): one row per family, analysis and panel, with who set it and when, the current choice. A requested panel stored under no analysis the family holds (requested before the first import, or for one that was undone) is each one's, until the next change stores it with each. A rare-disease analysis may have several requested panels, a carrier screen one (REQ-DIAG-018); a monogenic NIPT (`monogenic_nipt:<pregnancy>`) has at most one, its diagnostic panel, which it is read and reported within (REQ-NIPT-019). The services keep the limits of one. Every change is a clinical audit event (`requested_panels_set`, `diagnostic_panel_set`), and a sign-out freezes each panel's version and what identifies its gene list. A panel an analysis has here cannot be deleted (`RESTRICT`) |
| `family_analysis_requests` | per analysis of a family (`analysis`: its key, or empty for a family that holds none), the laboratory's request number it answers (REQ-TRACE-026): one word of at most 64 characters, as its package named it or an analyst set it. Every change is a clinical audit event (`request_number_set`), and a sign-out freezes the number |
| `family_analysis_pregnancies` | per NIPT of a family (`analysis`: its key, `monogenic_nipt:<pregnancy>`), what is stated of its pregnancy (REQ-NIPT-022): the gestational age at sampling in weeks and days (`12+3`) and the circumstances known, of a closed list; null for one that is not stated, an empty list for none known. No date. Its package states them, or an analyst saved them (`set_by_analyst`), and those no import replaces; a NIPT without a row has nothing stated. An import writes them once its datasets are in, so one that is undone leaves those of the data put back. Every change is a clinical audit event (`pregnancy_facts_set`), and a sign-out freezes them. Deleting the family deletes them |
| `family_record_changes` | the revision of a family's record: one row per family and transaction that changed the family's Postgres rows the signed record reads, added by trigger (below, "The family record's revision") |
| `cohort_membership_changes` | the revision of every family's samples, members and purpose, which a monogenic NIPT record's recurrence counts read of the other families (their cfDNA samples and fathers, and whether the family counts): one row per transaction that changed a row of `samples` or `family_members`, or a family's `purpose`, in any family, added by statement-level triggers (`cohort_membership_changed`; a statement that changes no row adds none) and a trigger per family whose purpose changed (`family_purpose_changed`; any other change of `families` adds none) and never removed, so its count (`cohort_membership_revision`) never returns to an earlier value |
| `reference_changes` | the revision of the reference data a signed record reads (the assembly and its chromosomes, the gene reference with the gene names, the reference datasets' releases, ClinVar's included, the gene panels with their genes and regions, the HPO release, Monarch's gene-disease links, the incomplete-penetrance lists, the repeat catalogue and the QC thresholds): one row per transaction that ran a statement on one of these tables, added by a statement-level trigger on each (`<table>_reference_change`: insert, update, delete or truncate; `reference_changed`) and never removed, so its count (`reference_revision`) never returns to an earlier value. A statement that changes no row adds one too: it only makes a kept sign-out check build its record again. A loader that inserts one row per statement fires the trigger per row: about 2 µs a row, 0.7 s over the 350,000 transcripts of a GENCODE load |
| `family_annotation_manifest` | per analysis of a family (`analysis_type`: its package record's key, `unspecified` for a package that named none and for a single-file upload), the upstream annotation versions (VEP, ClinVar, gnomAD, …) and where they came from (`manifest`, `vcf_header` or `manual`); one row per family and analysis. An import never overwrites a `manual` row, an admin's replacement, and a failed import's restore keeps it, putting back only the other rows ([annotation-provenance.md](annotation-provenance.md#the-update-rules)) |
| `clinical_audit_events` | **append-only**, hash-chained log of clinical actions: classification, tags, notes, phenotype changes, compound-het pair reviews, pedigree changes, each change of a family's indications (`family_indications_set`), each save that changes a family's status, assignee or reviewer (`family_case_set`), an admin's replacement of the annotation manifest (`annotation_manifest`), a family's deletion (its last event), the first search of an analysis that applies each gene-panel version (`panel_applied`), each change of the gene panels requested for an analysis (`requested_panels_set`) and of a monogenic NIPT's diagnostic one (`diagnostic_panel_set`) and sign-out, with before and after; one chain per family, and chains of their own for the NIPT artifact list (`system:nipt-artifacts`), the repeat loci's counting-unit record (`system:repeat-loci`), the deliveries of the watched import folders (`system:import-inbox`, by `system:import-watcher`), the ClinVar releases made current (`system:clinvar-releases`) and the event-log months removed after their export (`system:event-log-retention`) |
| `report_signouts` | **append-only**, hash-chained signed reports: each sign-out is a new version with a content hash and the frozen snapshot (the JSON of `schemas/signed_record.py`'s `ReportSnapshot`, the record's one definition), which names the analysis it closes (`snapshot.analysis_type`, null for a family that holds none: each of a family's analyses is signed out on its own, in the family's one series of versions); its report code is made from the family identifier, the version and the content hash, so no column holds it ([clinical-traceability.md](clinical-traceability.md#the-report-code)). Versions are numbered per family identifier, on across every family made under it, and unique per identifier (`uq_report_signouts_family_identifier_version`); `idx_report_signouts_family_analysis` finds the latest version of each analysis of a family, for the family catalogue |
| `signout_submissions` | the sign-out queue: one row per analysis handed over for sign-out (`analysis`: its key, empty for a family that holds none), with who submitted it and when, what its sign-out would have to acknowledge at that moment, each finding whose review was not finished included (`concerns`), and, when it was sent back, by whom, when and why. Submitting again replaces the row; the sign-out of the analysis removes it. It is a work list, not a record: each submission and return is a clinical audit event (`signout_submitted`, `signout_returned`), and whether the analysis changed since is read from that trail |
| `marked_searches` | the searches analysts marked for an analysis of a family (`analysis`: its key, empty for a family that holds none; REQ-TRACE-032): one row per search of the small-variant or the SV page (`kind`), with the name it was given, its filters and order, what it read that can change (the gene panel's version, the ClinVar and CNV knowledgebase releases, the phenotype) and what it returned (`search`: the JSON of `schemas/signed_record_searches.py`'s `MarkedSearchContent`), the data version of the family's variants and the hash of its pedigree then (`variants_version`, `structure_hash`: whether they changed since), and who marked it and when. At most 20 per analysis. It is a work list, not a record: marking the same search again replaces its row, an analyst may remove one, each is a clinical audit event (`search_marked`, `marked_search_removed`), and a sign-out freezes the rows of its analysis. Deleting the family deletes them |
| `integrity_anchors` | **append-only**, signed snapshots of every hash chain's head |

**The family record's revision.** The signed record (`build_report_snapshot`) reads Postgres
rows of the family that no other version covers: the family row (its metadata: package intake,
import marks, QC profile), `family_projects`, `family_members`, `family_indications` and
`family_indication_members`, `individual_hpo`, `samples`,
`family_relationships`, `family_annotation_manifest`, `family_analysis_gene_panels`,
`family_analysis_requests`, `family_analysis_pregnancies`, `family_package_deliveries` and the `import_deliveries` they name (a folder's `source_change`),
`repeat_expansions`, `sample_paraphase_results`, `sample_gene_depths`, `sample_interval_track_sources` (the coverage
files), the four review tables (`small_variant_reviews` with its tags, notes, pair reviews and
ACMG, `structural_variant_reviews`, `repeat_expansion_reviews`, `paraphase_reviews`), the
searches marked for its analyses (`marked_searches`), the conventional NIPT's assessments (`cnipt_target_assessments`), the
conclusions of its PGT embryos (`pgt_embryo_conclusions`) and
`clinical_audit_events` (the gene panels applied) and `family_structure_versions` (the
pedigree). On each of these tables four statement-level
`AFTER` triggers (`<table>_record_change_insert`, `…_update_new`, `…_update_old`, `…_delete`;
Postgres allows a transition table on a trigger of one event only) pass the changed rows to a
function that adds one row per changed family to `family_record_changes`, keyed by the family
and the transaction (`txid_current()`, `ON CONFLICT DO NOTHING`): `family_record_changed` for a
table with the family's UUID in `family_id`, `family_row_changed` for `families` itself. The
append-only audit trail and structure versions have the insert trigger alone. A delivery has an update trigger alone
(`delivery_record_changed`): a new one is named by no package, and one a package names cannot be
deleted. It moves the revision of each family whose `family_package_deliveries` row names the
delivery, and only when a column the record reads changed (`folder_name`, `package_fingerprint`,
`state`, `source_change`, `file_listing`), not on the watcher's mark of each round
(`last_seen_at`, `missing_rounds`). The revision is the count of the family's rows
(`family_record_revision.py`):

- **No writer leaves it out.** The trigger fires on every statement, whichever service, import,
  restore or admin delete runs it, and a deleted review moves it as an edited one does, which
  neither a row count nor the latest `updated_at` would see.
- **It moves on every commit.** Each transaction that changes the record adds its own row, which
  shows when it commits, whichever of two concurrent writers commits first; rows are removed only
  with the family (`family_row_changed` on its delete), so the count never returns to an earlier
  value. It is not gap-free, and need not be.
- **No new lock.** The table has no foreign key, so a trigger takes no lock on `families` (an
  import holds that row `FOR UPDATE` while other writers add calls or reviews), and two
  writers of one family's rows insert different keys and do not wait for each other. A row is
  added only for a family that still exists: the cascade of a family's delete adds none.
- **Cost.** One insert per statement and family, one row per transaction: about 0.1 ms per
  statement, a few milliseconds over a package import.
- **The app role.** The trigger functions run as the role that writes, `coga_app` included, which
  may insert and delete in `family_record_changes` like any table of its default privileges.

The variant and interval data versions in ClickHouse version the record's other family inputs;
the reference revision (`reference_changes`) its reference data. Every input and its version
are listed in [clinical-traceability.md](clinical-traceability.md), "Versions and the sign-out
check".

**Where a recorded file is read.** `storage_path` is read back as data, so an edited row could
name any file. The admin page lists, downloads and verifies a file only where an import of its
family puts one. Its real path (symlinks resolved) must lie inside a package folder the family's
package records name (`families.metadata.package_imports[<analysis>].folder_path`, one per
analysis the family was imported for, read with the row, each when it lies below a
`FAMILY_IMPORT_ROOTS` entry and is not the root itself, as for the files IGV reads), or the
upload folder `data/raw_imports`, which holds every managed copy: an upload, a manifest kept for
an import's job (`readable_folders` in `services/raw_import_files_pg.py`). The file is read by
that real path. Every file a package import records lies in its package folder, so these folders
hold every file of the family; another family's package in the import area is not read.

- A row naming any other path is listed as unavailable without being looked up; its download
  and **Verify** answer 403. The list marks such a row `outside_read_folders`, and the admin
  page says it is not read and why a Verify was refused.
- A family without a usable package folder (none recorded, the import root itself, outside the
  roots) and, with `FAMILY_IMPORT_ROOTS` empty (the import then takes a package folder
  anywhere), every family has only its upload folder read.
- Each analysis's package folder is the one its latest import read. A file recorded by an
  earlier import of the same analysis from another folder is listed as not read, as IGV does not
  read that folder either.
- Deleting a family or a sample unlinks its `managed` copies only inside the upload folder. A
  managed row naming any other path is skipped with a log line, and nothing is deleted for it.
  A package folder need not be named after its family, nor an upload folder after the family's
  present ID.
- The deletion reads its managed rows in its transaction and unlinks their copies only after it
  commits, so a failed deletion keeps every file its records name. A copy that cannot be unlinked after the commit
  stays on disk and is logged with its record, its path and the error's kind: a file without a
  record, never a record without its file.

**Values Postgres cannot store.** A request can carry what Postgres refuses: a NUL character
(a `%00` in the path or query string reaches the app decoded; `\u0000` in a JSON body), half
of a UTF-16 surrogate pair (`\ud800` in a JSON body), and the JSON numbers `NaN` and
`Infinity`. Such a value would fail the INSERT, and with it the request's row (in the async
mode, every row of its batch). So the writers of `audit_log_events` and
`ui_events` store it as an escape (`core/pg_storable.py`): a NUL as the four characters
`\x00`, half a pair as `\udXXX`, and a number as the string `"NaN"`, `"Infinity"` or
`"-Infinity"`; a JSON key is treated like a value. `_escaped` lists, sorted, the columns where
this happened: in `request_meta` for `audit_log_events`, in `detail` for `ui_events` (where a
client's own `_escaped` is dropped). A row without it is stored as the request sent it. The
escape is not unique, since a request can send the characters `\x00` itself: `_escaped` says
that a column holds an escape, not which one.

**How the admin lists read them.** The two admin lists (`services/event_log_paging.py`) page by
keyset on `(created_at, id)`, newest first, with the id as the tiebreaker, so no page costs more
than the rows it returns: there is no `OFFSET` and no `COUNT(*)`. A list reads the last 7 days
unless the admin widens the window (24 hours, 7, 30 or 90 days, all time) and filters only on what
an index serves: the exact user (`lower(user_email)`), the request method (`audit_log_events`),
the status code (`audit_log_events`), the event type (`ui_events`) and the start of the path.
Each index but the path ones ends in `created_at DESC, id DESC`, so the page reads its rows in
order and stops at its limit: `idx_*_created_at`, `idx_*_user_email`
(`lower(user_email), created_at DESC, id DESC`), `idx_audit_log_events_status_code` and
`idx_ui_events_event_type`. `idx_*_path` (`path text_pattern_ops`) serves the prefix `LIKE 'x%'`.
A method filter has no index of its own: it filters the rows of the window in order. A row takes
the `created_at` the backend gave its event (below), so a row committed after a page was read can carry an
earlier time than that page's last row; a page that is read again from its start shows it. Both
tables are partitioned by month on `created_at` (below), and a list reads only the partitions of
its window: the date window and the cursor bound `created_at`, which prunes the others.

**Each event stored once.** The worker that writes `audit_log_events` and `ui_events`
retries a batch after a failed attempt, and after its last attempt writes the batch's events
one at a time (`services/event_pipeline.py`). A commit whose answer never reached the worker
(the connection dropped as Postgres committed) looks like a failure, and the batch is written
again although its rows are stored. So each event carries an id of its own, `event_id` (a UUID), and a time,
`created_at`, which the backend gives it when it makes the event (a UI event: when it receives
it), before queuing it. Every write of the event carries both, and the writers' INSERT does
nothing for an event the table holds (`ON CONFLICT (event_id, created_at) DO NOTHING`; a
partitioned table's unique key holds its partition column, so the key is the pair). The INSERT
and SELECT that `coga_app` holds on the table are all it needs, and the triggers that refuse
UPDATE never fire. An event the pipeline could not store is logged with its payload,
`event_id` and `created_at` included: a row restored from that line with both is stored once,
also when the event did reach the table.

A UI event's id is the one the browser gave it (`lib/telemetry.ts`); `routers/ui_events.py`
keeps it when it spells a UUID (an event without one gets the backend's). A batch the browser
sends again (one in flight as its page closed, or a page-close keepalive whose answer it never
read) is received again, at another `created_at`. So the UI-event INSERT also does nothing for
an `event_id` the table holds from the day before the event's `created_at` on, and its writers
hold an advisory lock (`ui_events:write`) until they commit, so two writes of one event never
both find it missing: a batch sent again within the day stores each event once.

**A row naming a deleted user.** A row whose user's account was deleted while the row
waited in the queue (only operator SQL deletes accounts) fails the foreign key on `user_id`.
Written alone, as the worker writes a failed batch's events, it is stored
without the link: `user_id` empty, the user's id kept in `request_meta._deleted_user_id` or
`detail._deleted_user_id`, and `user_email` and `user_role` as they were. Only the writers set
that key; a client's own is dropped from `detail`. The log says so in one line that names the
error by its kind and carries no value, and the event is not counted as lost.

**A UI event's time.** `ui_events.occurred_at` is the browser's clock; `created_at` is the
server's, when it received the event. The endpoint (`routers/ui_events.py`) keeps `occurred_at` when it lies between a day
before and five minutes after the moment the server received the event; a value without an
offset is read as UTC. Any other value is stored as that receive time, and
`detail._client_occurred_at` keeps the client's value in ISO 8601 (only the endpoint sets that
key; a client's own is dropped). A row without it holds the browser's time, or none. The bounds
also keep out a value the database driver cannot convert to UTC (`0001-01-01T00:00:00+05:00`
lies before the year 1 in UTC), which would fail the INSERT, in the async mode with every other
row of its batch, and a naive `9999-12-31T23:59:59.999999`, which it would store as `infinity`.

**Retention of the event logs.** `audit_log_events` and `ui_events` are partitioned by calendar
month (UTC) on `created_at`. Each month is a partition of its own, `<table>_pYYYYMM`, with the
table's indexes, foreign key and append-only trigger.

- **Making the partitions.** `ensure_event_log_partitions()` makes the previous, the current and
  the next month's partitions of both tables, by the database's clock, unless they exist. It runs
  as the table owner (`SECURITY DEFINER`); the schema step calls it at every start, the event
  writers before the first write of a month their process has not written
  (`services/event_pipeline.py`, in a transaction of its own, since making a partition locks its
  table), and the retention command at every run. So a month's partition is made a month ahead,
  and an insert finds it also after downtime or with the app running as `coga_app`. The months
  are fixed by the clock: `coga_app` may run that function and nothing else of it.
  `event_log_partition(table, month)`, which makes one given month, is the owner's alone. Both
  set `search_path = pg_catalog, public, pg_temp`: a path that does not name `pg_temp` is
  searched after the caller's temporary schema for table and type names, so a temporary type of
  the caller's named `date` or `text` would run its code as the owner.
- **Who may change a partition.** A partition is reached only through its table: `coga_app`
  holds no privilege on one (`event_log_partition` revokes them as it makes it), and may not
  truncate, detach or drop it, which need the owner. The `ON DELETE SET NULL` unlink still
  reaches a partition's rows through the cloned trigger's carve-out.
- **The terms.** `AUDIT_LOG_RETENTION_MONTHS` (default 120, ten years) and
  `UI_EVENT_RETENTION_MONTHS` (default 6) are the owner's terms, which the DPO and QA confirm
  (open issue SEC-6). A term below its floor, 12 and 3 months, is refused at start
  (`core/config.py`): both floors keep the month being written and the one before it, which the
  writers may still write, out of reach, and the request audit's spans a year of the
  laboratory's audit cycle. A month is past its term once every row it can hold is older: its
  end lies more than the term before now.
- **Removing a month.** Only the retention command removes rows, a month at a time:
  `python -m app.event_log_retention`, run as the table owner, never by the API or as
  `coga_app` (which it refuses). For each month past its term, oldest first, it exports the
  month to `EVENT_LOG_EXPORT_DIR/<table>/<table>_<YYYY-MM>.csv.gz` (every column, a header row,
  the rows in `(created_at, id)` order: Postgres `COPY … CSV HEADER`, UTF-8, gzip) and
  `<file>.sha256` beside it (`sha256sum` format), each written beside its place, synced and then
  renamed. It verifies the export (the file on disk has that SHA-256, its header names the
  table's columns, it holds the rows written), and then, in one transaction, detaches the
  partition, finds it holds the exported rows, appends what it removes to the clinical audit
  trail and drops the partition. The audit entry (chain `system:event-log-retention`, action
  `event_log_month_removed`, actor `event-log-retention`) records the table, month, row count,
  term, export file and its SHA-256, so a removal is itself on a hash chain
  (`GET /admin/integrity/verify?table=clinical_audit_events&family_id=system:event-log-retention`).
  A step that fails stops the run before that month is removed; an unset or missing
  `EVENT_LOG_EXPORT_DIR`, or a partition of a name the command does not know, removes nothing.
  `--dry-run` lists the months a run would export and remove, with their rows, and changes
  nothing. Nothing is removed unless the command runs; how it is scheduled is in
  [deployment-vm.md](deployment-vm.md#retention-of-the-event-logs). The hash-chained tables
  (`clinical_audit_events`, `report_signouts`, `family_structure_versions`, `integrity_anchors`)
  are not partitioned and never removed.

**Records outside the user's projects.** A request for a family, sample or project that exists
outside the user's projects is answered exactly like a request for an unknown ID (404). Its
`audit_log_events` row keeps the difference: `request_meta.record_hidden` names the kind
(`family`, `sample` or `project`), as it does for another user's filter preset
(`filter_preset`). The middleware sets it; a request cannot.

What these records hold and how they are checked is in
[clinical-traceability.md](clinical-traceability.md).

Triggers in this file refuse UPDATE and DELETE on the eight append-only tables
(`audit_log_events`, `ui_events`, `clinical_audit_events`, `report_signouts`,
`integrity_anchors`, `qc_threshold_changes`, `family_structure_versions` and
`import_delivery_revisions`; the last three are made in `03_assay.sql`). On the tables that name a user or a family, the one change they allow
is the `ON DELETE SET NULL` unlink when that user or family is deleted; the rows keep a copy of
the actor and the family identifier. The file's three ancestry PCA tables are append-only too
([Exploratory ancestry PCA](#exploratory-ancestry-pca)), and so are the gene penetrance lists
of `02_reference.sql` (`gene_penetrance_lists` and `gene_penetrance_genes`), which allow no
change at all.

**The structure versions' chain.** Each `family_structure_versions` row carries a
`row_hash` over its content (its id, time, family identifier, version, structure hash, snapshot
and metadata) and the previous row's hash, per family, like `clinical_audit_events`. The chain
is partitioned and ordered on `family_identifier`, then `created_at` and `id`. So a family's
deletion, which nulls `family_id`, leaves the chain whole and
verifiable.

- `GET /admin/integrity/verify?table=family_structure_versions&family_id=…` walks it, and the
  signed anchors record its head.
- Who made each change is in the matching `pedigree` event of the clinical audit trail.
  `created_by` is a user link that the account's deletion nulls, so the chain does not bind it.
- Every version of the family identifier is on the chain: `row_hash` and `family_identifier`
  are `NOT NULL`, and `prev_hash` is NULL in a family's first version only. The same holds for
  the clinical audit events and the sign-outs.
- A family's deletion writes its last clinical audit event (`family_deleted`) before the family
  row goes, so the chains it leaves end with it.

**A family made again under its ID.** The three chains belong to a family identifier,
not a family row: a family deleted and made again under its ID writes on them after the
deletion.

- The structure versions and the clinical audit events are ordered by time, which runs on
  across the two families. The structure versions are numbered per family row, so the new
  family's start again at 1. Its `pedigree` events, and its `family_deleted` event, name how
  many versions the deleted families stored on the chain before it (`deleted_family_versions`),
  so the clinical audit trail names each version once.
- The sign-outs are ordered by version, so their versions are numbered per family identifier:
  the new family's first sign-out is the version after the deleted family's last.
  `uq_report_signouts_family_identifier_version` makes a version unique per identifier, where
  `UNIQUE (family_id, version)` cannot, as the deletion nulls `family_id`.

**Why `ui_events` is not chained.** A UI event is what the browser reports about itself (any
signed-in user can send any event), not the device's record of a clinical action. A chain would
prove only that nobody changed what a client claimed. The HTTP audit log beside it is
append-only without a chain for the same reason; the clinical actions are on the chained
clinical audit trail.

### Postgres indexes

A baseline creates an index only for a query that filters or orders on it, or for a foreign key
whose referenced rows are deleted (the cascade or the `RESTRICT` check reads the referencing
column). Two kinds are left out:

- an index whose columns are a leading prefix of a unique constraint on the same table (the
  constraint's own index serves the lookup, and a `DESC` column is read backwards): the
  `(family_id, version)` of the pedigree versions and of the report sign-outs, the
  `(family_id, sample_id)` of `individual_hpo`, the `(sample_id, gene_symbol)` of
  `sample_paraphase_results`, the `(sample_id, track_type)` of `sample_interval_track_sources`, the
  `(assembly_id, assay_key)` of `nipt_artifact_variants`, the `profile_id` of `qc_thresholds` and the
  `anchor_seq` of `integrity_anchors`;
- an index no statement of the application can use: it costs a write on every insert and
  serves nothing.

The rows of failed sign-ins (`auth_login_attempts`) are removed by `last_failure_at` (the clean-up
in `auth_rate_limit_pg.py`), which `idx_auth_login_attempts_last_failure_at` serves;
`tests/integration/test_auth_login_attempts_index_integration.py` checks that the statement reads
the index.

### 05_grants.sql: the runtime role

Creates the restricted role `coga_app` and grants it normal access to every table, except:
UPDATE, DELETE and TRUNCATE on the eight append-only tables, the three append-only ancestry
PCA tables and the two gene penetrance list tables, and anything but SELECT on the ledger `alembic_version` and on `schema_baselines`. How and when the
application switches to it is in [db-runtime-role-runbook.md](db-runtime-role-runbook.md).

It also revokes `TEMPORARY` on the database from `PUBLIC`, so `coga_app` may make no temporary
table, type or function; the owner keeps it, and the application makes none. Where a
`search_path` does not name `pg_temp`, the session's temporary schema is searched first for
table and type names: a temporary table named `family_record_changes` would take the rows of the
triggers that run as `coga_app`, and a temporary type the place of one a function names. The
statement names the database the baselines are applied to, and the migration stops if the role
that runs it cannot revoke the privilege (one that does not own the database).

It revokes `CREATE` on the `public` schema from `PUBLIC` and `coga_app` too, so `coga_app` may make
no table, type, function or operator there. A function or operator is chosen by its argument types
before its place on the `search_path`, so one of `coga_app`'s in `public` could take the place of a
built-in one that a function or trigger running as the owner calls. The migration stops if
`coga_app` still holds the privilege.

## Schema Migrations

The Postgres schema reaches a database through one migration step,
[postgres_migrations.py](../backend/app/core/postgres_migrations.py), which `init_postgres_schema`
runs. The API runs it at every start when it connects as the table owner
(`POSTGRES_RUN_SCHEMA_MIGRATIONS_ON_STARTUP`, the default); when the API runs as the restricted
role, `python -m app.db_migrate` runs it as the owner before each rollout
([db-runtime-role-runbook.md](db-runtime-role-runbook.md)), and the API checks the database at
its start instead (below). The step is one transaction, so it applies whole or not at all:

1. It takes an advisory lock, so two instances starting together migrate one after the
   other.
2. It refuses to run as `coga_app`.
3. It refuses any database this version did not make, before anything runs. It migrates only
   an empty database (an empty ledger and no table in the `public` schema) or one whose ledger
   names one of its revisions and whose `schema_baselines` digest equals the SHA-256 of its own
   five baseline files (`baseline_digest`). Tables without a ledger, a ledger naming a revision
   this version does not have (another version made or migrated the database), and a database
   made from other baselines are each refused with a message that says which.
4. It runs the Alembic revisions in
   [backend/db/migrations/versions/](../backend/db/migrations/versions/) that the ledger does not
   list yet, and records the last one in `alembic_version`. Revision `0001` applies the five
   baseline files to the empty database and records their digest in `schema_baselines`.

**Before the release candidate.** CoGA holds test data only, and every database is made from
empty. A schema change is an edit of its baseline, never a migration of an existing database:
revision `0001` is the only revision, and a database made from the earlier baselines is refused
at its next start (step 3). Make it again from empty ([development.md](development.md#stop-and-reset))
and import the test data again. As the baselines run once, on an empty database, they create
every table, index, function and trigger with a plain `CREATE`: no `IF NOT EXISTS`, no
`OR REPLACE`, no `DROP … IF EXISTS` before a create, so a name made twice fails the migration.
Only what can exist already is guarded: the `pgcrypto` extension, the ledger `alembic_version`
(Alembic creates it before it runs revision `0001`) and the `coga_app` role, which is
cluster-wide ([test_postgres_migrations.py](../backend/tests/test_postgres_migrations.py)).
The integration test
[test_postgres_migrations.py](../backend/tests/integration/test_postgres_migrations.py) shows that
an empty database ends with exactly the schema the baseline files create (the same catalogue
fingerprint of its columns, constraints, indexes, triggers, functions, sequences, views,
privileges, extensions and owners), that a later start changes nothing, and that each database
step 3 refuses is left as it was.

**A start that does not migrate.** With `POSTGRES_RUN_SCHEMA_MIGRATIONS_ON_STARTUP=false` (the
restricted role) the API only reads the ledger and `schema_baselines` at its start, which
`coga_app` may (`check_schema_revision` in the same module). It starts only on a database at
exactly this version's newest revision, made from this version's baselines:

- An empty ledger or none at all means the migration job has not run for this version. The
  start is refused with "The database is at schema revision …, and this version of CoGA needs
  revision …", which says to run the job first.
- A revision this version does not have means another version made or migrated the database:
  "…, which this version of CoGA does not have …".
- Another digest means the database was made from other baselines: "The database was made from
  other baseline files than this version's …".

Either way the message is logged and nothing else starts.

### Freezing the baselines at the release candidate

This is a proposal for QA to confirm ([TF-18](regulatory/TF-18-change-configuration-management.md),
§3a). The release candidate's pull request freezes the baselines:

1. It pins the SHA-256 of the five baseline files in a test, so they cannot change after the
   release candidate: every database made later is made from the same baselines, and its
   `schema_baselines` digest stays the frozen one.
2. From then on every schema change is a new revision after `0001`, written with
   `alembic revision --rev-id <next number> -m "<what it changes>"` from the repository root
   ([script.py.mako](../backend/db/migrations/script.py.mako)). A revision keeps every stored row
   valid and runs forward only (its `downgrade` refuses). Its change record (TF-18 §8) names the
   revision, its verification runs it on a database at the previous revision, and the release
   record states the release's last revision.
3. Upgrading a database that holds data then takes a backup first. On Google Cloud the deploy
   takes an on-demand Cloud SQL backup before each migration it starts and stops when the backup
   fails ([deployment-gcp.md](deployment-gcp.md), 12.1); that backup is the restore point beside
   the daily backups and point-in-time recovery (12.3). Revisions do not run backwards: a version
   older than the database's revision refuses to start on it. Restore the backup taken before the
   upgrade, or go forward with a fix ([RELEASING.md](../RELEASING.md#rollback)).

`backend/tests/test_postgres_migrations.py` checks that the revisions form one numbered line,
that each runs forward only, that the baselines hold no statement that alters a table they
created, and that Alembic's commands that need a database (`alembic upgrade`, `alembic current`)
stop in `env.py`: the revisions run only through the migration step.

## ClickHouse Tables

[001_coga_variant_storage.sql](../backend/db/schema/clickhouse/001_coga_variant_storage.sql)
only creates the database. Each assembly gets its own tables, created the first time the
backend uses that assembly, by
[clickhouse_variant_ddl.py](../backend/app/services/clickhouse_variant_ddl.py) and
[clickhouse_interval_tracks.py](../backend/app/services/clickhouse_interval_tracks.py). Their
names start with the assembly, for example `GRCh38/SNV_INDEL/entries`.

| Table | Holds |
| --- | --- |
| `SNV_INDEL/variants/details` | one row per small variant and annotation set: position, alleles, the full annotation. Every read looks its rows up by the sort key (`key, annotation_version, annotationSetHash`), for the rows it answers: a page's variants, and the variant record a review save and the sign-out drift check read (`get_small_variant_family_record`). A join of the whole table would build its right side from every variant's annotation JSON |
| `SNV_INDEL/variants/annotations` | per variant and transcript: gene, consequence, HGVS, population frequencies, scores. The Variant Explorer tests its per-transcript filters here, all on one row (one transcript), and each row against its own annotation (its key and annotation set, under any version), here and in the two indexes below. The family search tests the same filters, with the same text, on each `entries` row's own transcripts (`transcripts`, below); it reads this table only for a transcript or HGVS text, which those do not hold, and then only the rows of variants the family carries |
| `SNV_INDEL/variants/annotation_index` | per variant and annotation set: its genes and the fields the filters use, pooled over its transcripts, for what holds for the variant as a whole (the rsID filter reads it). The Variant Explorer shows a row's annotation from it, and from `annotations`, for a page's variants a chunk at a time and by their chromosome and position beside the key (the sort key leads with the version, chromosome and position; the key alone has a bloom filter that, at a few hundred keys, passes every granule), and reads each variant's position here to apply a gene panel's regions to every family at once. The NIPT artifact list's protections pool every annotation of a variant on the assembly here, read by the sort key at the variant's chromosome and position (`clickhouse_variant_ids.small_variant_loci`) |
| `SNV_INDEL/variants/gene_index` | per gene term (symbol or gene id) and variant, for gene searches and the gene panel filter of the family page and the Variant Explorer |
| `SNV_INDEL/entries` | the calls: per family and variant, each sample's genotype and call fields (`calls.*`), and `transcripts`: the values of the row's own annotation (its annotation set) that the per-transcript filters test, as its `variants/annotations` rows hold them under the same names and types, each distinct tuple once, without the transcript and HGVS text (`ENTRY_TRANSCRIPT_FIELDS`). The writer builds them from the annotations it writes those rows from; a rewrite keeps them with the row's annotation set. `allele_keys` holds the allele key of each of the row's ALTs, its minimal form hashed with the assembly (`clickhouse_variant_ids.record_allele_keys`; a multi-allelic row one per ALT, an ALT that names no allele none): it joins the row to a ClinVar release (`SNV_INDEL/clinvar`), the one ClinVar a small variant has: the *ClinVar status* filter, the excluded statuses, the P/LP override and the salient variants read it there, and an import reads it for its concordance ([data-import.md](data-import.md#clinvar)). The family search tests its per-transcript filters and the salient variants' impact there (`arrayExists`), so it reads the family's own rows alone, whatever the cohort's size. The variant summary's small-variant statistics read each row's most severe consequence from its transcripts' `effects`, whose terms together are its annotation set's `annotation_index.effects`, so they too read the family's rows alone. The family page also reads a family's own rows here: by position, to apply a gene panel's regions (a join on 64-kb windows); and by key, so that a panel's genes, the rsID filter and a transcript or HGVS text gather the family's own variants into their set, not every family's (`_small_family_key_condition`). The callset recurrence filter reads every family's rows of an allele, by position and allele, from the table's projection (below, "The callset recurrence projection") |
| `SNV_INDEL/family_variant_summary`, `SNV_INDEL/family_sample_variant_summary` | variant counts per family and per sample, per project, without the imputed callsets: rebuilt from `entries` for every project of the family after each write and each delete of its rows (`refresh_family_small_variant_summaries`). The family page reads them over the projects it shows the family in and takes the largest of each count, as each project holds the same rows; only a family with no summary row there is counted from its `entries` (`_fetch_small_variant_summary`). The admin data inventory of a family reads its count the same way and never from `entries`: none for a family with no summary row, and none while an import of it is running or it is marked import-incomplete (`kept_family_small_variant_total`) |
| `SNV_INDEL/entries_staging` | a family's `entries` rows while a rewrite of them runs (a sample's deletion, a per-sample upload): its stored rows, which are also what a failed rewrite puts back, and an upload's rows (`staged = 'uploaded'`, numbered in file order by `seq`). One partition per family, dropped when the rewrite has written its rows or put them back (below, "A rewrite of a family's small variants") |
| `SNV_INDEL/family_data_version` | one token per write of a family's small variants (below) |
| `SNV_INDEL/carriers` | the Variant Explorer's carrier summary: per variant, the carriers each family adds, kept as the families' rows are written (below, "The variant carrier summary"). Each row also holds the variant's `allele_keys`, as its `entries` rows do, which the Explorer's ClinVar filters and P/LP override read |
| `SNV_INDEL/carrier_generations` | what each family's contribution to the carrier summary was computed from |
| `SNV_INDEL/clinvar` | the ClinVar releases CoGA loaded (`clinvar_release_store.py`): one row per allele of a release, `PARTITION BY release`, `ORDER BY allele_key`, the key of the allele in its minimal form (`clickhouse_variant_ids.small_allele_key`). Each row holds ClinVar's values as published: the classification (CLNSIG) with its terms as the import stores the annotated ClinVar's (`classification_terms`, by `_status_terms`), the conflicting classifications, the review status as words, the conditions, the genes, VariationID and AlleleID, and `included_only` for a variant classified only as part of a combination. `pathogenic_since` is CoGA's own: the release since which every release CoGA loaded classifies the allele (likely) pathogenic, taken over from the release before it at each load, and null for an allele that is not; where ClickHouse no longer holds the release before it, the release itself, so a list of newly pathogenic alleles names too many rather than too few. Created by the first ClinVar load of the assembly. A release is written into its own partition and removed by dropping it, never by a mutation; the current release and the one before it are kept, and Postgres says which is current ([data-import.md](data-import.md#clinvar)) |
| `SV/variants/details` | one row per SV key, that is per family, structural variant and source: type, span, the SVLEN its caller wrote (`svLen`; the SV length filters measure it), the full annotation. A call written as a sequence allele without SVLEN (VCF 4.4 writes it `.`) is stored with the length its alleles state, len(ALT) − len(REF), negative for a deletion; any other call without SVLEN is stored with none and measured by END − POS. Sorted by the family, then the key (`family_guid, key`), and every read filters the family, so it reads the family's own rows: the SV page and an SV's classification evidence the details of the keys of the `entries` rows of their scope (`_structural_row_details`), the write path's read of a family's stored SVs (`fetch_family_structural_variant_rows`) those of its rows. A key is a hash: sorted by the key alone, one family's SVs would lie across the whole table, and a family's page would read about a granule per SV |
| `SV/key_lookup` | maps a family's variant ids, per source, to their internal keys; the reviews of other families' SVs find those SVs by it (`reviewed_structural_variants`) |
| `SV/entries` | the structural-variant calls per family and sample |
| `SV/cohort_sites` | the "In CoGA" count's read of every family's SVs: one row per family, SV (key) and span that a sample of the family carries, with the samples that carry it and a breakend's mate, sorted by chromosome, kind and a bin of the start (below, "The SV cohort sites") |
| `SV/family_data_version` | one token per change to a family's structural variants (below) |
| `INTERVAL/family_data_version` | one token per write of a family's interval rows (below, after the SV version) |
| `INTERVAL/entries` | the interval-track rows: coverage, segments, APCAD, PCF segments, haplotype blocks, a capture panel's per-target coverage (`target_coverage`, below), and the genome-wide haplotype lineage the genome overview reads (`haplotype_lineage`, precomputed from the haplotype blocks; see [haplotype-segregation-analysis.md](haplotype-segregation-analysis.md)) |

An `overwrite` package import of an existing family also makes **backup tables**: a copy of
the family's rows in `SNV_INDEL/entries`, `SV/entries`, `SV/variants/details`, `SV/key_lookup`,
`SV/cohort_sites` and `INTERVAL/entries`, named after the import: `<assembly>/SNAPSHOT/<import job id>/<table>`
(`run-<hex>` for an import run outside a job). They are never served. The import drops them
when it ends. For an import whose process stopped,
the worker that ends its job drops them, and every start drops a backup whose job has ended (or
one made outside a job, a day after it was made). See
[clickhouse_family_snapshot.py](../backend/app/services/clickhouse_family_snapshot.py).

Every table of the lists above, the three `family_data_version` tables and `INTERVAL/entries`
included, is one an assembly's storage status reports (existence, rows, bytes, pending
mutations) and the 6-hourly integrity check judges part by part (`CHECK TABLE`, detached broken
parts). `ensure_clickhouse_variant_tables` creates them all together, so a table that is missing
is one that was dropped.

### Entity-relationship diagrams

The diagrams read as the Postgres ones ([Entity-relationship diagrams](#entity-relationship-diagrams)),
with three differences:

- ClickHouse has no foreign keys, so every line is dotted: a link the application makes by value.
- Each name leaves out the assembly it starts with (`GRCh38/SNV_INDEL/entries` is drawn as
  `SNV_INDEL/entries`).
- `PK` marks the columns of a table's sort key (`ORDER BY`), not a unique key. In a
  `ReplacingMergeTree` or `CollapsingMergeTree` table a merge keeps one row per sort key
  ([Row identity](#row-identity)); in the `SummingMergeTree` `carriers` it sums them. The plain
  `MergeTree` tables (`family_data_version`, `entries_staging`, `SV/cohort_sites`, `INTERVAL/entries`)
  keep every row.

The small variants. The four `variants` tables hold one variant's annotation and serve every
family; `entries` holds each family's calls:

```mermaid
erDiagram
    SNV_annotations }o..|| SNV_details : "key, annotation_version, annotationSetHash"
    SNV_annotation_index |o..|| SNV_details : "key, annotation_version, annotationSetHash"
    SNV_gene_index }o..|| SNV_details : "key, annotation_version, annotationSetHash"
    SNV_details ||..o{ SNV_entries : "key, annotation_version, annotationSetHash"
    SNV_entries }o..o| SNV_family_summary : "counted per family_guid and project_guid"
    SNV_entries }o..o{ SNV_sample_summary : "counted per family_guid, project_guid and sample"
    SNV_entries }o..o{ SNV_data_version : "family_guid: one token per write"
    SNV_entries ||..o{ SNV_staging : "a rewrite's copy of the family's rows"
    SNV_entries }o..o{ SNV_clinvar : "allele_keys: one per ALT, read in one release's partition"

    SNV_details["SNV_INDEL/variants/details"] {
        UInt64 key PK "hash of the assembly and the variant ID"
        String annotation_version PK
        UInt64 annotationSetHash PK
        String variantId
        String chrom
        UInt32 pos
        String annotationsJson "the full annotation"
    }
    SNV_annotations["SNV_INDEL/variants/annotations"] {
        String annotation_version PK
        String chrom PK
        UInt32 pos PK
        UInt64 key PK
        UInt64 annotationSetHash PK
        UInt64 annotationHash PK
        String transcript_id "one row per transcript"
        String gene_symbol
    }
    SNV_annotation_index["SNV_INDEL/variants/annotation_index"] {
        String annotation_version PK
        String chrom PK
        UInt32 pos PK
        UInt64 key PK
        UInt64 annotationSetHash PK
        Array gene_symbols "pooled over the transcripts"
    }
    SNV_gene_index["SNV_INDEL/variants/gene_index"] {
        String annotation_version PK
        String gene_term PK "a gene symbol or ID"
        String chrom PK
        UInt32 pos PK
        UInt64 key PK
        UInt64 annotationSetHash PK
    }
    SNV_entries["SNV_INDEL/entries"] {
        String project_guid PK "partitioned with family bucket (32)"
        String family_guid PK
        UInt64 xpos PK
        UInt64 key PK
        String source PK "the callset"
        String variantId
        String annotation_version
        UInt64 annotationSetHash
        String primary_gene "card gene symbol"
        String primary_gene_id "card Ensembl gene id"
        Array allele_keys "the key of each ALT in its minimal form"
        Array transcripts "the filtered values of its annotation's transcripts"
        Nested calls "calls.sampleId, calls.gt and the other call fields, one per sample"
        Int8 sign "always 1"
    }
    SNV_staging["SNV_INDEL/entries_staging"] {
        String family_guid "the partition"
        String project_guid PK
        UInt64 xpos PK
        UInt64 key PK
        String source PK
        Nested calls "every column of entries"
        Enum8 staged "stored or uploaded"
        UInt64 seq "an upload's file order"
    }
    SNV_clinvar["SNV_INDEL/clinvar"] {
        Date release "the partition"
        UInt64 allele_key PK
        String variantId "the allele in its minimal form"
        String classification "CLNSIG as published"
        Array classification_terms "CLNSIG normalised to its terms"
        UInt32 variation_id
        Date pathogenic_since "null: not (likely) pathogenic"
    }
    SNV_family_summary["SNV_INDEL/family_variant_summary"] {
        String family_guid PK
        String project_guid PK
        UInt64 total_variants
    }
    SNV_sample_summary["SNV_INDEL/family_sample_variant_summary"] {
        String family_guid PK
        String project_guid PK
        String sample_id PK
        UInt64 non_ref_count
    }
    SNV_data_version["SNV_INDEL/family_data_version"] {
        String family_guid PK
        DateTime64 bumped_at PK
        UInt64 token
        UInt8 settled
    }
```

The Variant Explorer's carrier summary ([The variant carrier summary](#the-variant-carrier-summary)).
It is derived: each family's contribution is computed from its `entries` rows and its members
and projects in Postgres, and `carrier_generations` records what it was computed from:

```mermaid
erDiagram
    SNV_entries }o..o{ SNV_carriers : "a family's contribution, per variant and class"
    SNV_carriers }o..|| SNV_carrier_generations : "family_guid, generation (the marker row)"
    SNV_data_version }o..o{ SNV_carrier_generations : "data_version: the family's version it was computed from"
    pg_families ||..o{ SNV_carrier_generations : "family_guid = id"
    pg_families |o..o{ SNV_carriers : "family_guid = id, empty in an aggregate row"

    SNV_carriers["SNV_INDEL/carriers"] {
        UInt64 xpos PK "0 in a marker row"
        UInt64 key PK
        String family_guid PK "empty in an aggregate row"
        String sample_id PK "the person, set in a carrier row"
        Array projects PK "the family's projects"
        UInt64 annotationSetHash PK "the row's class, with the next three"
        String rsid PK
        Array gene_symbols PK
        Bool imputed PK
        UInt64 generation PK "set in a marker row"
        Array allele_keys "the variant's, as its entries rows hold them"
        Int32 families "summed, as are samples, het and hom"
        Int32 applied "1 for the generation the table holds"
    }
    SNV_carrier_generations["SNV_INDEL/carrier_generations"] {
        String family_guid PK "empty: a request to empty the summary"
        UInt64 generation PK
        Array projects
        Array shown_samples
        Array shared_samples "the persons another family shows too"
        Array person_samples "a sample linked as the same individual as another"
        Array person_keys "the person it is: the first of its linked sample IDs"
        String source_project "whose copy was read"
        String data_version
    }
    pg_families["families (Postgres)"] {
        uuid id PK
    }
    SNV_entries["SNV_INDEL/entries"]
    SNV_data_version["SNV_INDEL/family_data_version"]
```

The structural variants and the interval tracks. An SV's key hashes its family and its source,
so these tables hold one family's rows each:

```mermaid
erDiagram
    SV_key_lookup }o..|| SV_details : "key"
    SV_details ||..o{ SV_entries : "key"
    SV_entries }o..o{ SV_data_version : "family_guid: one token per write"
    SV_entries ||..o| SV_cohort_sites : "key: the carried SVs, a family under two projects once"

    SV_key_lookup["SV/key_lookup"] {
        String family_guid PK "its hash, modulo 32, the partition"
        String variantId PK
        String source PK "the caller"
        UInt64 key
    }
    SV_details["SV/variants/details"] {
        String family_guid PK "its hash, modulo 32, the partition"
        UInt64 key PK "hash of the assembly, family, variant ID and source"
        String variantId
        String source
        String svType
        String chrom "with start and end"
        Int32 svLen
        String annotationsJson "the full annotation"
    }
    SV_entries["SV/entries"] {
        String project_guid PK
        String family_guid PK "its hash, modulo 32, the partition"
        String svType PK
        String chrom PK
        UInt32 start PK
        UInt64 key PK
        String source PK
        String variantId
        Nested calls "calls.sampleId, calls.gt, calls.cn and the other call fields, one per sample"
        String phenotypeText "and the other columns the annotation filters read"
        Int8 sign "always 1"
    }
    SV_data_version["SV/family_data_version"] {
        String family_guid PK
        DateTime64 bumped_at PK
        UInt64 token
    }
    SV_cohort_sites["SV/cohort_sites"] {
        String chrom PK
        String kind PK "the type without its subtypes, a deletion's, a duplication's and a breakend's types each one kind"
        UInt64 width PK "the bin's width, a power of two the span sets; 1 kb for a breakpoint"
        Int64 bin PK "the start divided by the width"
        Int64 first_pos "with last_pos: the span, the lower of start and end first"
        String family_guid
        String source
        UInt64 key
        String mate_chrom "with mate_pos: a breakend's mate"
        Array carriers "the samples with an alt call"
    }
    INTERVAL_entries["INTERVAL/entries"] {
        String family_guid PK "its hash, modulo 32, the partition"
        String sample_guid PK
        String track_type PK
        String chrom PK
        UInt64 start PK
        UInt64 end PK
        String source PK
        String filename
        Float64 value
    }
    INTERVAL_data_version["INTERVAL/family_data_version"] {
        String family_guid PK
        DateTime64 bumped_at PK
        UInt64 token
    }
    INTERVAL_entries }o..o{ INTERVAL_data_version : "family_guid: one token per write"
```

The links between the two databases. ClickHouse holds the Postgres UUIDs as text, and a call
names its sample by the `sample_id` people see. The API decides in Postgres which families and
projects the user may read, then passes their UUIDs to ClickHouse as query parameters:

```mermaid
erDiagram
    pg_projects |o..o{ SNV_entries : "project_guid = id, or unassigned"
    pg_projects |o..o{ SV_entries : "project_guid = id, or unassigned"
    pg_families ||..o{ SNV_entries : "family_guid = id"
    pg_families ||..o{ SV_entries : "family_guid = id"
    pg_families ||..o{ INTERVAL_entries : "family_guid = id"
    pg_samples ||..o{ SNV_entries : "calls.sampleId = sample_id"
    pg_samples ||..o{ SV_entries : "calls.sampleId = sample_id"
    pg_samples ||..o{ INTERVAL_entries : "sample_guid = id"
    INTERVAL_entries }o..|| pg_track_sources : "sample, track_type, source, filename"
    SNV_entries }o..o{ pg_small_reviews : "family_guid, variantId, key"
    SV_entries }o..o{ pg_sv_reviews : "family_guid, variantId"
    SNV_entries }o..o{ SNV_data_version : "family_guid"
    SV_entries }o..o{ SV_data_version : "family_guid"
    SNV_data_version }o..o{ pg_ranking_cache : "in inputs_hash"
    SV_data_version }o..o| pg_sv_gene_index_status : "sv_data_version"

    pg_projects["projects (Postgres)"] {
        uuid id PK
    }
    pg_families["families (Postgres)"] {
        uuid id PK
        text family_id UK
    }
    pg_samples["samples (Postgres)"] {
        uuid id PK
        text sample_id UK
    }
    pg_track_sources["sample_interval_track_sources (Postgres)"] {
        uuid sample_id FK
        text track_type
        text source
        text filename
    }
    pg_small_reviews["small_variant_reviews (Postgres)"] {
        uuid family_id FK
        text analysis
        text variant_id
        bigint variant_key
    }
    pg_sv_reviews["structural_variant_reviews (Postgres)"] {
        uuid family_id FK
        text analysis
        text variant_id
    }
    pg_sv_gene_index_status["family_sv_gene_index_status (Postgres)"] {
        uuid family_id PK, FK
        text sv_data_version
        text gene_reference
    }
    pg_ranking_cache["family_variant_ranking_cache (Postgres)"] {
        uuid family_id FK
        text inputs_hash
    }
    SNV_entries["SNV_INDEL/entries"]
    SV_entries["SV/entries"]
    INTERVAL_entries["INTERVAL/entries"]
    SNV_data_version["SNV_INDEL/family_data_version"]
    SV_data_version["SV/family_data_version"]
```

Column-level detail lives with the DDL in `clickhouse_variant_ddl.py`
(`ensure_clickhouse_variant_tables`) and `clickhouse_interval_tracks.py`. Notable columns:

| Table | Column | Why it exists |
| --- | --- | --- |
| `…/SNV_INDEL/entries` | `primary_gene`, `primary_gene_id` | The primary annotation's gene symbol (falling back to the first gene symbol) and Ensembl gene ID computed at write time (`_primary_gene_keys_of`). Used directly by `gene_total` so a family page counts matching genes in SQL without reading `SNV_INDEL/variants/details`. |
| `…/SNV_INDEL/entries` | `calls.dp`, `calls.ad` | The call's read depth and allele depths, `UInt32` (up to 4,294,967,295 reads). A mitochondrial or amplicon call reads far more than the 65,535 a `UInt16` holds. `calls.gq`, a phred score, is `UInt16`. |
| `…/SNV_INDEL/entries` | `calls.ps` | Phase set, for read-based cis/trans against a phased SV |
| `…/SNV_INDEL/entries` | `calls.af` | Per-allele fraction; on chrM this *is* the heteroplasmy level the mtDNA workspace reads |
| `…/SNV_INDEL/entries` | `calls.filters` | The call's own FILTER values (`PASS` and `.` kept as they are). Filled only when the VCF holds one sample, as each file of a monogenic NIPT pair, or of a callset of germline calls read one file per sample, does: the record's FILTER then describes that one call. Filled too for a member whose column of a family's chrM VCF is read by itself: the row's `filters` then join several files' values. A DeepVariant `RefCall` kept as a partner's call says the caller read that partner as reference there. A call from a multi-sample VCF read whole has none, since its record's FILTER describes the site: a reader judges such a call by the row's `filters`, and every other by its own. The monogenic NIPT alone counts such a plasma call as passed (the owner's decision of 2026-12-24). When a later per-sample upload joins another file's calls to the row, a call without a FILTER of its own takes the stored row's ([A rewrite of a family's small variants](#a-rewrite-of-a-familys-small-variants)). |
| `…/SNV_INDEL/entries` | `calls.metrics` | The caller's metrics of the call, a map from the INFO key to a number, filled the same way ([vcf_call_metrics.py](../backend/app/services/vcf_call_metrics.py)): Mutect2's `TLOD`, `FS`, `SOR`, `MQ`, `ECNT` and others, and VarDict's `SBF`, `NM`, `MSI` and others; for a key with one value per allele (`MMQ`, `MBQ`, `MFRL`, `RPA`) the first ALT's value under the key and the reference's under `<key>_REF`; `QUAL` when the record has one (the only metric kept for a member's column of a family's chrM VCF, and for a call that took its row's FILTER in a rewrite); `STR` = 1 for Mutect2's short-tandem-repeat flag, and `RU_LEN`, the length of the repeat unit. A Mutect2 tumour-only call has no QUAL: its quality is `TLOD`. The NIPT quality filter, the father's genotype class and the de novo triage read them. |
| `…/SV/entries` | `calls.ps` | Phase set for a structural call |
| `…/SV/entries` | `phenotypeText`, `hpoText`, `moiText`, `genccSupportText`, `regionFlags`, `controlAf`, `populationAf`, `maxPopulationAf`, `pli` | What the SV search's annotation filters and its ranking read, filled by the writer from the SV's annotation ([sv_annotation_info.py](../backend/app/services/sv_annotation_info.py)): the phenotype, HPO and mode-of-inheritance terms and the GenCC support as case-folded text, the region flags present (case-folded), the control frequency, the population frequency the page shows, the highest of the population and control frequencies, and the highest pLI; a frequency or pLI the annotation does not state is NULL. A search filters on them in SQL and decodes the annotation JSON (`SV/variants/details`) of the page it shows alone. |
| `…/SV/entries` | `calls.cn` | Copy number from a call's `FORMAT/CN`: a depth-based CNV caller's (HiFiCNV), and an uploaded Sniffles or Spectre call's. `GT=1/1` on a duplication cannot tell CN=3 from CN=6; the ClinGen CNV dosage scoring needs the actual number, and a CNV's gain or loss is read from it (`sv_copy_change`). Null for callers that report none. |
| `…/INTERVAL/entries` | `value`, `record_id`, `metadata_json` | On a `target_coverage` row (source `coverage_table`), one capture target of a per-target coverage table, at the table's BED coordinates: its mean depth, its gene (the first field of the table's `attribute`), and the table's `attribute`, `median`, `min`, `max`, `proportion_covered` (the percentage of its bases with any coverage) and `zero_coverage_bases`. The NIPT coverage check, the plasma's sex profile and the plasma's depth where it has no call read them ([nipt_target_coverage.py](../backend/app/services/nipt_target_coverage.py)); the track viewers do not draw this track. |

Every value a loader writes is bound to its column first
([clickhouse_column_bounds.py](../backend/app/services/clickhouse_column_bounds.py), applied by
`clickhouse_variant_rows.py` and `clickhouse_interval_tracks.py`). The ClickHouse client refuses
a whole insert when one value falls outside its column. So a value its column cannot hold, or
one that is not a finite number, is stored as missing: a GQ above 65,535 or written `inf`, a
depth above 4,294,967,295, a negative phase set, a QUAL, allele fraction, caller metric or
annotation score beyond the largest `Float32` (about 3.4 × 10³⁸), an SVLEN outside `Int32`, a
copy number above 65,535, a gnomAD count outside `UInt32`.

- A call's allele fractions, one per alternate allele, are stored all or none. One so missing,
  or missing or unreadable in the file, leaves the call without fractions; its allele balance
  is then read from its depths. Leaving out only that one would move each later fraction onto
  the allele before it.
- An allele depth so missing is stored as 0, as a missing or unreadable one already is, so the
  other alleles keep their places.
- The common-variant flag (`is_gnomad_gt_5_percent`) reads each population frequency as its
  column stores it, so one so missing is no frequency over 5 %.
- A record whose position (a POS or END, a track row's start or end) no column holds cannot be
  placed. Its loader skips it as malformed, as it skips a POS that is not a number, and counts
  it with those (the small-variant upload's `skipped_malformed`, a track's `skipped`).
- A contig named by a negative or an enormous number is ranked with the other contigs in
  `xpos`.

The `source` column on both `entries` tables scopes deletes and re-imports, so one family can
hold several callsets side by side:

- Small variants: a callset of direct calls is named by the caller that made it
  (`small_variant_callsets.py`, [data-import.md](data-import.md#small-variant-callsets)):
  `haplotypecaller` (GATK HaplotypeCaller, short-read WGS), `mutect2` (GATK Mutect2, a NIPT
  plasma's calls), `clair3` and `deepvariant` (long-read WGS), or any other caller's name a
  package or an upload gives (lower-case letters, digits and underscores, starting with a letter).
  Such a callset is one joint VCF, or the long-read pipeline's one VCF per sample read side by
  side, a site being one row holding the call of each sample whose file has a record there (see
  [data-import.md](data-import.md#per-sample-callsets-of-a-long-read-couple)). So short-read and
  long-read WGS of the same DNA are two callsets of one family. Beside them: `glimpse2` and
  `shapeit` (imputed; hidden from the diagnostic lists by default), `mito` (chrM) and `nipt` (a
  monogenic NIPT pair: the plasma's and the father's single-sample VCFs, each merged into the
  callset for its own sample, so a variant is one row holding each sample's call where its file
  has one; stored as its pregnancy's own, below).
- Structural variants: `needlr`, `hificnv`, `wisecondorx` and `qdnaseq` (the gains and losses CoGA
  calls from each caller's segments, `segment_calls.py`), `ccnv` (a conventional NIPT's gains and
  losses, ccnv's values in the record's annotations) and `mito_sv` (chrM deletions and
  duplications, each sample's heteroplasmy in the record's annotations) from packages, and
  `manual_upload`, `sniffles` or `spectre` from a direct upload.

The `source` of an interval track (on its `INTERVAL/entries` rows and its
`sample_interval_track_sources` record) scopes its deletes the same way. A sample can hold
several callers' tracks of one type, and each loader deletes and replaces only its own source's
track, rows and record. Sources per track type:

- `coverage`: `web` (a BED upload, and a package's coverage BED), `wisecondorx`, `qdnaseq`,
  `hificnv` and `ccnv` (a conventional NIPT's maternal plasma);
- `segments`: the same;
- `apcad`: `apcad` (the package's APCAD dataset), `hificnv` (the minor allele fraction) and
  `web`;
- `apcad_pcf`: `pcf` and `web`;
- `apcad_segregation`: `apcad` (the APCAD dataset, from an embryo's segregation table);
- `haplotype`: `glimpse2`;
- `target_coverage`: `coverage_table`.

A NIPT's data are its pregnancy's own. Every monogenic or conventional NIPT package names its
pregnancy (`pregnancy_id`), and its `snv`, `coverage` and `ccnv` datasets are stored under the
source above followed by `_p` and the first eight hex digits of the SHA-256 of the pregnancy ID
(`family_package_records.suffixed_source`, `PREGNANCY_DATASETS`): `nipt_p1a2b3c4d`, `ccnv_p…`,
`web_p…`, `coverage_table_p…`. The readers read such a source as the one above it is kept for
(`source_base`). So a NIPT's callset is never the bare `nipt`, a NIPT package's coverage BED
shares no source with a BED upload, and an import of one pregnancy replaces nothing of another's
([data-import.md](data-import.md#several-analyses-in-one-family)).

Only these delete every source's tracks: the admin deletes (a sample's track type, a sample, a
family), a structure edit that clears the family's genomic data, the removal of a family a
failed import created, and a failed overwrite's restore (which writes its backup back).

Deleting a sample (`DELETE /admin/samples/{sample_id}`) rewrites the family's
`SNV_INDEL/entries` from the stored rows: every callset, project and column comes back as
stored, minus that sample's calls. The shared `SNV_INDEL/variants/*` tables are left alone, so
each row keeps its annotation version and annotation-set hash.

#### A rewrite of a family's small variants

A sample's deletion and a per-sample upload (a package's chrM or NIPT files) rewrite the
family's `entries` rows inside ClickHouse (`small_variant_entry_rewrite`); no row passes through
the application. Under the family's write lock:

1. The rows of the rewrite's scope (every callset for a deletion, the upload's callset for an
   upload) are copied, every column as stored, to the family's partition of
   `SNV_INDEL/entries_staging` (`staged = 'stored'`), after dropping whatever an earlier rewrite
   left there. An upload then stages its file's rows as it reads them, a batch at a time
   (`staged = 'uploaded'`, each row numbered by its record in the file, so that of one
   identity's rows the later record's is numbered higher, in its batch or a later one).
2. The rewrite begins a write in steps (below), deletes the scope's `entries` rows
   (`mutations_sync = 1`) and writes the merged rows with one `INSERT … SELECT` from the
   staging partition, grouped by the row identity in the partition's sort order
   (`optimize_aggregation_in_order`), so one identity's rows are held at a time. Per identity:
   the stored rows are one row (the row with the most calls, with each other row's calls of
   samples it has none of, as a merge of `entries` parts keeps one); the replaced samples'
   calls are taken out; an uploaded row (the last in file order) joins a stored row left with
   calls (its own values, the calls sorted by sample, the FILTER values and genes of both, its
   own first; a call left that keeps no FILTER of its own, as of a family's chrM VCF read whole,
   takes the stored row's FILTER, `.` for none, and its QUAL, which were its record's) or takes
   the place of one left with none; a stored row left with no call and no uploaded row is
   dropped. The family summaries are then rebuilt, which ends the write.
3. The staging partition is dropped.

When a step of 2 fails, the rewrite deletes the scope's rows again and writes the stored rows
back from the staging partition, exactly as they were stored, and raises the step's error. They
are written back with `optimize_on_insert = 0`: `entries` would otherwise collapse the rows of
one identity in the insert to the last, and a variant stored twice would come back as one row,
without the other's calls.
When they cannot be written back either, it raises `SmallVariantsNotRestored` and keeps the
staging partition, with the only copy of the rows, until the family's next rewrite or its
deletion; the family stays marked as being written.

An SV delete (`delete_family_structural_variants`) covers a family, or one source of it: the
delete half of a per-sample upload's rewrite and of a package dataset's re-import. It deletes the
scope's `SV/entries` rows first, then the scope's `SV/variants/details`, `SV/key_lookup` and
`SV/cohort_sites` rows: an SV's key hashes its source, so no other source's entry reaches them.
Unlike the small-variant annotation tables, these are not shared between families: an SV's key hashes the family
([Row identity](#row-identity)), every row carries `family_guid`, and every write that keeps a
stored key (a per-sample upload, the admin sample delete, a snapshot restore) writes it back to
the family it read it from. No other family's entry can reach them, so the delete reads only the
family's own entries. After a family delete no entry is left, and all of the family's rows go.

A rewrite of the family's SV rows (`rewrite_family_structural_variants`: a per-sample upload,
the admin deletes of a sample's SVs or of a sample, a package's chrM SVs) deletes its scope and
writes the rows again. It is handed the rows it deletes, as read under the family's lock.

- A write that fails after the delete deletes the scope again, with what it had stored, and
  writes those rows back. One that cannot put them back raises `StructuralVariantsNotRestored`,
  and the caller marks the family for what may be missing
  ([data-import.md](data-import.md#the-mark-of-an-upload-that-did-not-finish)).
- The rewrites of the small-variant rows put back what they deleted from their staging
  partition (above): the admin delete of a sample (`SmallVariantsNotRestored` when it cannot)
  and a per-sample upload of a package's chrM or NIPT files (`DatasetLeftMissing`, naming each
  sample whose calls the rows held, when it cannot).
- Other sources' and other families' rows are never touched.

`SNV_INDEL/family_data_version` (plain `MergeTree`) is not variant data. Every write of a
family's small variants appends a row with a random token: a full or source-scoped delete and
the summary refresh (which ends every write of `entries`: an import or upload, a rewrite, a
source-scoped delete, a project link or unlink, a snapshot restore) once they complete, and a
write in steps also when it begins. The count and sum of the family's tokens are its
small-variant data version, which the ranking cache puts in its key, a kept monogenic NIPT
analysis and list, the kept Variant summary statistics, the kept Sample QC report and the kept
sign-out check among their inputs (`kept_computations`), and
each API process the members without calls the family list names
(`small_variant_called_samples`) beside. Rows are never collapsed, so the version never returns
to an earlier value. `settled` is 1 for the row that ends a step of a write (the summary
refresh, the whole-family delete) and 0 for the row that begins a write in steps
(`begin_family_small_variant_write`: an import's or upload's insert batches, a rewrite). Its
insert batches append none: a batch of 10,000 records writes each table once and nothing else.

A write in steps marks the family as being written from its first row until the settled row
that ends it: while the family's latest row (by `bumped_at`, in microseconds) is unsettled,
each read of its data version (`get_family_small_variant_data_version`) is a value no other
read gives (`small_variant_data_version_being_written`). So nothing computed from part of the
family's rows is served later: the ranking cache stores no ranking then, and a kept result is
answered but not kept. A write that stops before its end leaves the mark until the family's
next write ends: its rows are partly written. What a step of a write compares with what it
recorded (the carrier summary's contribution, an ancestry run) reads the token count and sum
alone (`get_family_small_variant_written_version`).

The count and sum of every family's settled tokens on the assembly
(`get_assembly_small_variant_settled_version`) are the cohort's version, which a ranking with
the callset recurrence filter puts in its key beside the family's own: another family's
running import does not move it until a step of it ends
([variant-ranking-cache.md](variant-ranking-cache.md#the-cache-key)). The family page's search
reads the family's version before and after it runs, and runs once more when it moved (not
while the family is being written, when every read differs). Reason: its subqueries (a panel's
window join, the annotation and sample subqueries) read the family's rows apart from its main
read, so a write landing between two of them could make the answer miss a row.

`SV/family_data_version` does the same for structural variants: every SV insert and delete, and
a snapshot restore, appends a token. The SV→gene index stores the version it was built from in
`family_sv_gene_index_status.sv_data_version` and is rebuilt when the family's version has moved, or
when the assembly's gene reference was loaded again (`gene_reference`).

`INTERVAL/family_data_version` does the same for the interval rows (every track type: coverage,
segments, APCAD, haplotype blocks, the lineage, per-target coverage), which the PGT, cNIPT and NIPT
sections of the signed record read. `insert_interval_track_rows` appends a token for each family
whose rows it writes and `delete_interval_tracks`, which always names the family, for that family,
after the statement and also when it failed part-way (an insert can have stored some blocks, a
mutation can have run); the import's snapshot restore appends one after it rewrites the family's
rows. Every interval writer goes through those two functions or the restore, so none can leave it
out, and an import's batches of 50,000 rows add one token each. A result kept under it reads the
version (`get_family_interval_data_version`) before the rows: one token after each write then
suffices, since what was read while the rows changed is kept under a version no later read
returns.

### The variant carrier summary

The Variant Explorer counts, per variant, the families and samples that carry it in the
projects a user may read. It reads them from `SNV_INDEL/carriers`
([variant_carrier_summary.py](../backend/app/services/variant_carrier_summary.py)), not from
every family's `entries` rows, which at three or four whole genomes no longer fit a page's 110 s
([clickhouse-scale-benchmark.md](clickhouse-scale-benchmark.md#variant-explorer)). Only patient
families contribute (`families.purpose`): a family given another purpose is taken out as one whose
members are no longer shown, and added again when it is a patient's. It is derived
data: every row can be computed again from `entries` and the families' members and projects in
Postgres.

A family's **contribution** is read from its rows under one project it is linked to (the first
in sorted order that holds rows; every write stores a family's rows under each of its projects,
so each copy holds the same rows, "A family's rows follow its projects"), with `FINAL`. It
counts the calls with an ALT allele of the members the family shows (its active members), each
row's class kept apart: its annotation set (`annotationSetHash`), rsID, gene symbols and whether
its callset is imputed, the columns the explorer's filters read on a row.

| Row | Sort key | Holds |
| --- | --- | --- |
| aggregate | `xpos, key, '', '', projects, class…, 0` | the families (1), carriers, heterozygous and homozygous carriers that families of the same projects add to a variant of one class, summed over those families. A family adds one when all its rows of the variant share one class and no carrier is a sample another family shows too; its carriers are deduplicated over its callsets and project copies, a person homozygous when any of their calls is and heterozygous otherwise, so `het + hom = samples` |
| carrier | `xpos, key, family, sample, projects, class…, 0` | one person's call, in one class: a family whose rows of the variant fall in several classes (two callsets annotated apart, a called and an imputed callset), or a person two families show. The explorer counts a person once over the rows its filters keep. `sample_id` names the person: two samples linked as the same individual (a person sampled twice) by the first of their sample IDs, over the links of every family of the assembly. `hom` when any of the person's calls in the class is homozygous, else `het`; the explorer counts the person once, homozygous when any carrier row of theirs it keeps is |
| marker | `0, 0, family, '', [], …, generation` | `applied` = 1 for the generation of the family's contribution the table holds |

`SummingMergeTree((families, samples, het, hom, applied))` sums the rows of one sort key. A
contribution is written to a staging table of the same structure
(`<assembly>/SNV_INDEL/carriers_stage/<unix seconds>-<hex>`), merged into one part (`OPTIMIZE …
FINAL`), checked to hold its marker once, and attached in one step (`ALTER TABLE … ATTACH
PARTITION tuple() FROM`): the table holds a contribution with its marker, or neither. None of
these statements is retried after a lost answer: a second run of an `INSERT … SELECT` could
write its rows twice; a failed attach is read back from the markers. The staging table is
dropped with `SYNC`, its parts removed at once rather than after the eight minutes ClickHouse
otherwise keeps a dropped table's data, so writes failing on a full disk do not keep it full. A
staging table left by a stopped process is dropped after an hour.

A contribution is taken out by writing the same rows negated, its marker at -1: the sums net out
whether or not the parts have merged, and merges drop the rows that sum to zero (a row of a
table with a nested column would stay; the summary has none). The explorer reads the table
without `FINAL`, grouped by `xpos, key` in the table's order (`optimize_aggregation_in_order`),
so it holds one variant's sums at a time; a carrier row counts while its person's rows sum above
zero. A filter read by a subquery holds the variants it keeps in a set; a search whose set would
pass two million variants (`max_rows_in_set`) reads the table one genomic window at a time
instead (`ExplorerWindow` in
[variant_explorer_service.py](../backend/app/services/variant_explorer_service.py)), as the
gene, transcript and cohort-frequency views always do.

`carrier_generations` (`ReplacingMergeTree`, by family and generation) holds, per generation,
the family's projects, the samples it showed, the persons among them another family shows, the
person each linked sample is (`person_samples`, `person_keys`), the project whose copy was read
and the family's data version. A row of an empty `family_guid` asks
for the summary to be emptied. The records of generations the table no longer holds are deleted
synchronously once the next one is in.

**Who keeps it.**

- Every function that writes a family's `entries` rows takes its contribution out first
  (`detach_family_variant_carriers`, called by `clickhouse_variant_storage` and the snapshot
  restore), under the family's write lock ("One write at a time per family"). It recomputes the
  contribution from the rows it was computed from, which the data version proves unchanged.
  The hook never stops the write: a contribution it cannot take out exactly (the rows changed
  while it was in, or a ClickHouse error) has the summary emptied and rebuilt.
- The reconciler (`reconcile_variant_carriers`) adds the contribution of every family whose
  rows, shown members, shared samples or projects differ from what the table holds, taking out
  the old one first, each under the family's write lock, which it only tries: a family a writer
  holds (an import in progress) waits for the next round. The variant-carrier worker runs it
  every 5 s where the package imports run (the API or the import-worker processes); several may
  run, each family refreshed by one. After a failed round it waits twice as long for each failed
  round in a row, up to 5 minutes, so a failure that repeats (a full disk, ClickHouse down) is
  not tried again every few seconds.
- The reconciler and the explorer compare each family's state with the generations the table
  holds ([variant_carrier_state.py](../backend/app/services/variant_carrier_state.py)). The
  comparison is kept per assembly with a fingerprint of what it was read from, and read again
  only when a fresh fingerprint differs: one Postgres statement (a digest of the families'
  project links on the assembly, their active members by sample ID and their active
  same-individual links) and one ClickHouse statement (a digest of each family's data version
  and of the marker sums, and whether the summary was asked to be emptied). A digest hashes the
  rows themselves, so a change by any writer moves it; the whole comparison reads each input
  with its digest in one statement, so the comparison kept is the one its fingerprint describes.
- Emptying (`TRUNCATE` of both tables) takes the summary's Postgres advisory lock
  (`variant-carriers:<assembly>`) exclusively and only when free; every change of a
  contribution holds it shared. The reconciler then adds every family again.
- A family whose contribution the table does not hold as it is now is *pending*: the explorer
  names how many of the families in scope are, and counts them as the table holds them (left
  out while a write runs, as before a member or project change until the next round).

**The gene and transcript views kept.** A gene or transcript view sums every variant its filters
keep before it sorts and pages, so each API process keeps the sums of its last 16 views, of at
most 500,000 rows in all (about 125 MB; a larger view is answered but not kept)
([variant_explorer_views.py](../backend/app/services/variant_explorer_views.py), on
[kept_computations.py](../backend/app/services/kept_computations.py)), and their next page or
another sort reads no variant. A kept view serves only the same view over exactly the same
projects, read with the same filters, gene panel (its genes and regions), review filter variants
and ClinVar release; and only while the comparison's fingerprint (above) is the one it was summed
under. That fingerprint moves with every write of a family's variants (each insert batch too),
every contribution added or taken out, every link of a family to a project and every member or
same-individual link taken in or out. It is read before the members the view reads and again
once the view is summed: a view during whose sum it moved is answered and not kept.

### One write at a time per family

ClickHouse has no transactions, and a write of a family's variants replaces rows it has read:

- a per-sample upload merges its file's calls into its source's stored rows and writes them
  back;
- the admin sample delete writes the family's rows back without the sample;
- a package dataset replaces its source;
- a failed package import restores the rows it snapshotted.

So each writer holds a transaction-scoped Postgres advisory lock
(`pg_advisory_xact_lock(hashtext('family-variant-writes:<type>:<family uuid>'))`, `<type>`
being `small_variants` or `structural_variants`) from before its first read of the rows until
its transaction ends. Before its first write of the family's `entries` rows it takes the family's
contribution out of the variant carrier summary, and the reconciler adds it again under the same
lock ("The variant carrier summary")
([family_variant_write_lock.py](../backend/app/services/family_variant_write_lock.py)). A second
write of the same family and type waits for the first to commit or roll back, in any worker or
process. Readers take no lock. A write that needs both locks takes the small-variant lock first.

| Writer | Holds |
| --- | --- |
| per-sample SV upload (`POST /structural-variants/upload/{sample_id}`) | SVs |
| family small-variant upload (`POST /families/{family_id}/small-variants/upload`) | small variants |
| admin SV delete of a sample (`DELETE /admin/data/samples/{sample_id}/structural_variants`) | SVs |
| admin small-variant delete (`DELETE /admin/data/families/{family_id}/small_variants`) | small variants |
| admin sample and family deletes (`DELETE /admin/samples/{sample_id}`, `DELETE /admin/families/{family_id}`) | both |
| a change of the family's projects (`PUT /admin/families/{family_id}/projects`), in each of its two steps ("A family's rows follow its projects") | both |
| PED overwrite of an existing family; a structure change that clears the family's data | both |
| package import, from before its snapshot until it has finished or restored the family | both |
| per-sample repeat-expansion and interval-track uploads (`POST /repeat-expansions/upload/{sample_id}`, `POST /bed/upload/{sample_id}/{bed_type}`): the import's restore rewrites those rows too | both |
| admin delete of a sample's interval track, every caller's or (`?source=…`) one caller's, or its repeat calls (`DELETE /admin/data/samples/{sample_id}/{track type}`, `…/repeat_expansions`): the import's restore rewrites those rows too, and would undo the delete | both |
| the genome-overview lineage precompute (`bed_service.precompute_family_haplotype_lineage`, run after a pedigree, member or region-of-interest edit, an upload of phased genotypes or a PGT sign-out refused for want of it, and at the end of a package import), which rewrites the family's `haplotype_lineage` track: it tries for the locks (`try_lock_family_variant_writes`) instead of waiting, and while a writer or a sign-out holds one it writes nothing, since the next edit, the import itself at its end, or a PGT sign-out refused for want of it, runs it again | both |
| the rename of a family member (`PUT /families/{family_id}/members/{sample_id}`, `PUT /families/{family_id}/structure`), from before it counts the member's data until it commits: it writes no variant, but ClickHouse names a call's sample by its ID (`calls.sampleId`), so an upload that had read the old ID would store its calls under one no member has. It does not wait: while a writer or a sign-out holds one of the locks it is refused (409, `nowait`), except in a structure change that also clears the family's data, which waits as every clear does | both |
| the demo loader (`scripts/load_demo_quartet.py`), for each upload it makes | as the upload's route |

A package import holds one more lock, its family's import lock
(`pg_advisory_xact_lock(hashtext('family-import:<family ID>'))`, `hold_family_import`), from
before its registration until it ends: one import of a family at a time, in any worker or
process. Its registration writes the family's pedigree, its samples' metadata and its package
record before it takes the variant-write locks, so the imports of two analyses of one family
would otherwise interleave (one registering while the other's loaders write the samples'
metadata, or while it restores the family or removes the family it created). The key is the
family ID, which a new family has before its row exists. An import that finds the lock held says
so in its log and waits, holding nothing else. The import lock is taken before every other lock
of the family, by imports only.

The package import commits after its datasets, so it holds its locks on a Postgres connection
of its own (one for the import lock, one for the variant-write locks); the dataset loaders it runs take none of their own for the family. That connection
stays idle in its transaction for the whole import, so the server must not end idle
transactions (`idle_in_transaction_session_timeout`, off by default): ending it would release
the locks while the import runs.

An upload, a package import or an admin's delete checks, once it holds the lock, that its family
and samples are still stored, each sample under the ID it read before (`samples`, the sample IDs by
sample uuid): when the write before it deleted them, or renamed a sample, it writes nothing and
answers 404.

A single-file upload writes its mark in `families.metadata.import_unfinished` before its first
write to ClickHouse. It writes the mark on a connection of its own, committed while the upload's
transaction holds its locks: an UPDATE of the family row, which waits for no advisory lock. It
writes the mark before its own transaction locks that row (its record of what it brings), since
the mark's write would wait for that lock. A deletion of the family's data writes its mark the
same way, under its locks and before its transaction updates or deletes the family row.

### The order of a family's locks

A transaction that needs two locks another one also needs, and takes them the other way round, waits
for it while it waits back: Postgres then ends one of the two as a deadlock's victim. So every writer
of a family takes the Postgres locks it needs in one order, skips the ones it does not need, and
holds each until its transaction ends
([family_lock_order.py](../backend/app/services/family_lock_order.py)):

| | Lock | Taken by |
| --- | --- | --- |
| 1 | the import lock (`family-import:<family ID>`) | a package import, on a connection of its own |
| 2 | the variant-write locks, small variants before SVs | the writers in the table above; a sign-out shares them |
| 3 | the sign-out chain (`rs:<family ID>`) | a sign-out |
| 4 | the phenotype lock (`hpo:<family uuid>`) | a change of the family's HPO terms, a restore, a deletion |
| 5 | the pedigree lock (`fsv:<family ID>`) | a change of the pedigree, a package's registration, a deletion; a sign-out shares it |
| 6 | the `families` row | see below |
| 7 | the family's `samples` rows, the annotation manifest lock (`fam-manifest:<family uuid>`), the lock of a variant's review | whoever writes them |
| 8 | the clinical audit chain (`cae:<family ID>`) | every writer that records an event, with the event |

The `families` row is taken in one of three strengths:

- **Shared** (`share_family_row`, `FOR KEY SHARE`), as the insert of a row that references the family
  takes it: it keeps out a deletion and no one else. A save that changes a row of the family's (a
  review, a cNIPT assessment, the annotation manifest, a sign-out submission) takes it before that
  row, and `lock_clinical_audit_chain` takes it before the chain, since the event's foreign key needs
  it.
- **Held** (`lock_family_row`, `FOR NO KEY UPDATE`), as an `UPDATE` of the row holds it: one writer
  of the row at a time, while events and rows that reference the family are still written. A writer of
  the row, or of more than one of the family's `samples` rows, takes it first: the save of a family's
  case, a structure edit and a member's rename, a package's registration and what its datasets record
  on the samples, a failed import's restore. A single-file upload takes it with its record of what it
  brings, before the sample's row.
- **For a deletion** (`lock_family_for_deletion`, `FOR UPDATE`), against every other writer: the
  deletion of the family or of one of its samples takes the locks 4, 5 and 6 together, before its
  first event. Its cascade reaches every row that references the family, after its events took the
  audit chain.

A write's mark (above) is written on a connection of its own and needs the `families` row free, so a
transaction that writes one takes the row only after it. Postgres sees no deadlock between two
connections of one writer. That is why a members' edit that renames a member and clears the family's
data renames under the variant-write and pedigree locks alone: they keep out every writer that holds
the row and waits for a sample's.

A writer that reads what its event records as before (a request number, a gene panel asked for) takes
the audit chain before its own row, which no one else writes.

A new writer takes its locks in this order. `test_family_lock_order_integration.py` runs the pairs of
writers against each other on a real Postgres: the first is stopped between two of its locks, the
second runs until it waits, and both must end.

### A reading request gives its connection back while it waits

A request's Postgres session is opened by its sign-in check and closed when the request ends
(`get_postgres_session`, `core/postgres.py`). A request that only reads (GET, HEAD, OPTIONS)
gets a `ReadingRequestSession`, which **commits on its own**: whenever the request waits on
something other than its next statement (a ClickHouse read, mostly), it commits the request's
transaction if the transaction holds nothing, and the connection goes back to the pool. The next
statement begins a new transaction on a connection from the pool.

- **When.** After each statement the session schedules the release as a task. The task runs only
  when the request yields to the event loop; the request's next use of the session (a statement,
  a commit, a rollback, the close) cancels it if it has not started and waits for it if it has.
  Statements in a row keep their connection and run no check.
- **Holds nothing** is asked of the server, in one statement: no transaction ID (the transaction
  wrote nothing and locked no row), no advisory lock (`pg_locks`), no open cursor
  (`pg_cursors`, apart from the statement's own unnamed portal), and READ COMMITTED. Only a
  transaction the session began on its own (not one begun with `begin()`, and none with a
  savepoint open) is committed.
- **Fails closed.** An answer other than true keeps the connection and the transaction. An error
  of the check is raised by the request's next use of the session, and nothing is committed.
- **What it changes.** Nothing the request reads: at READ COMMITTED each statement reads a
  snapshot of its own, whether or not a commit came between, and the transaction held no lock
  and no write. A statement's rows are read in full before it returns, and the app loads no ORM
  objects, so nothing is read lazily after the commit.
- **What keeps its transaction.** A transaction that wrote or took a lock keeps its connection
  until its writer commits it, as in any session: in a reading request, the panel-use record on
  the clinical audit trail, the SV gene index and the ranking cache (each under an advisory
  lock), and the account a first Microsoft sign-in makes. A request that changes something
  (POST, PUT, PATCH, DELETE) gets a plain session, which never commits on its own: the family's
  write lock, the import lock, a sign-out's chain locks and every write keep their transaction
  as the route makes it.

`test_reading_session_release_integration.py` checks the rule against the server, and
`test_e2e_postgres_connection_released.py` shows more searches waiting on ClickHouse at once than
the pool has connections, none of them holding one.

### Deletes are synchronous

The `entries` tables are `CollapsingMergeTree(sign)`, but CoGA never uses the collapse: no
writer stores a `sign = -1` row. Every delete or rewrite of a family's rows runs `ALTER TABLE …
DELETE … SETTINGS mutations_sync = 1`, which returns once the old rows are gone, so the readers
that filter `sign = 1` without `FINAL` (the family views, the variant explorer's sample
genotype filter and carriers, `count_cfdna_recurrence`) never see a stale row. The variant
carrier summary reads a family's rows with `FINAL`, so a contribution is the same rows whatever
has merged, and takes its own rows out by negation, not by a delete. A new writer deletes synchronously before it
inserts. One that stored cancel rows, or a replacement that relies on a merge to drop the old
row, would need `FINAL` on all of those reads.

A delete rewrites every part that holds a row it deletes, and gives each other part of the table a
new version (a hard link). So the family-scoped SV tables (`SV/entries`, `SV/variants/details`,
`SV/key_lookup`) and `INTERVAL/entries` are partitioned by a bucket of families,
`modulo(cityHash64(family_guid), 32)` (`FAMILY_BUCKET_PARTITION` in
[clickhouse_variant_ids.py](../backend/app/services/clickhouse_variant_ids.py)). Merges join parts
within a partition only, so a family's rows share parts with the other families of its bucket, a
32nd of the cohort, and a delete of the family, of one of its sources or of one sample's track
rewrites those parts alone. The old parts leave the disk once ClickHouse removes inactive parts, as
for any mutation; no lightweight delete is used, as it would keep the rows on disk until a merge.
One partition per family would keep a part or more per family: every read and every delete passes
over the parts, and at 1,000 families both became slower than the rewrites spared. Every sort key of these tables holds
`family_guid`, so a merge never had rows of two families to join, and the partition changes no
row a merge keeps. `SV/cohort_sites` stays in its cohort order (below, "The SV cohort sites"), so a
family's delete rewrites its parts as merges left them. The measurements are in
[clickhouse-scale-benchmark.md](clickhouse-scale-benchmark.md#a-familys-delete-from-the-sv-and-interval-tables).

### Inserts are synchronous

ClickHouse buffers an insert by default (`async_insert = 1`, waiting for it) and answers only
once a timer of 50 to 200 ms has flushed the buffer. CoGA sends every insert with
`async_insert = 0`, so it is stored as one part when it returns. The setting is the default of
`core/clickhouse.insert_clickhouse`, the one function that hands rows to the driver
(`execute_clickhouse` passes it an `INSERT … VALUES` with its rows, and no other module takes
the driver's client). Every writer sends its rows in batches, one batch at a time, and each
batch would wait for that timer:

| Writer | What it inserts |
| --- | --- |
| `clickhouse_variant_storage` | the small-variant and SV tables, a batch of 10,000 small-variant records to each of five tables (a per-sample upload's `entries` rows to `entries_staging`), one insert per table; the family's data version, a row at the start and at the end of a write; the family summaries |
| `clickhouse_interval_tracks.insert_interval_track_rows` | the interval tracks: a package's coverage, segments, APCAD, PCF and segregation tracks 50,000 rows at a time (`family_package_tracks.INTERVAL_INSERT_BATCH_ROWS`); a BED upload, a capture panel's target coverage, the haplotype blocks and the lineage, each in one insert |

The rows stored are the same either way, and so are the parts: a single client's insert that
waits for the buffer is flushed in a part of its own. Two kinds of insert never use the
buffer: one whose rows exceed `async_insert_max_data_size` (10 MiB), and an `INSERT … SELECT`
(an import's snapshot and its restore, the gene-index rebuild, the copy of a family's rows
to a project it is added to, a rewrite's staging and its merged rows).

A writer's own `settings` override the default. `{"async_insert": 1}` would suit tiny inserts
sent by many requests at once, which ClickHouse can gather into one part. No writer passes it:
ClickHouse is written only by imports, uploads, the lineage precompute (one insert per
pedigree edit, run after the edit), the admin's gene-index rebuild, and the deletes of a
family's data: an admin's (deleting a sample, or a sample's SVs, writes the family's other rows
back), a PED upload or Family Builder save that replaces a family, and a structure change that
clears its data. A writer that needs the buffer is listed here with the reason.

### Reads nobody waits for are stopped

The browser gives up on a search a newer one has replaced, but ClickHouse runs a query it was
sent over HTTP to its end when the connection closes: the driver's
`cancel_http_readonly_queries_on_client_close` applies only to a read sent as read-only, and
the driver sends every statement as a POST. So a GET request's reads are stopped by CoGA:

- `middleware/client_disconnect.py` reads each GET request's ASGI messages beside the app
  (uvicorn reports a client that has gone only to the app's next `receive`, which a GET
  endpoint never calls) and, when the client goes before the response has been sent, calls
  `RequestReads.client_left` for the request.
- `core/clickhouse.execute_clickhouse` sends each read of such a request with a query_id of its
  own (`coga-read-…`). `client_left` kills each read then running with
  `KILL QUERY WHERE query_id = {query_id:String} ASYNC`; the read the endpoint waits on raises
  `ClientGone`, and so does each read the request would still start, without being sent.
  `ClientGone` is answered 499, the status the request's log line and audit row record. A
  kill that fails is logged by its kind and dropped.
- Nothing that writes is stopped. A request that has sent a statement that writes (an insert,
  an `INSERT … SELECT`, a mutation, a `CREATE`) is settled: none of its reads is stopped after
  that, so a writer that reads between its writes, under `lock_family_variant_writes` or not,
  runs to its end. A request that leaves before its first write stops before it has written.
  Requests other than GET are not watched, and a request is settled once it has sent its
  response, so the background tasks that run after it are not stopped either.
- A computation that several requests share runs apart from the request that started it
  (`detach_from_request`): a result kept per worker (`kept_computations.py`: the NIPT
  analysis and list, the Variant summary's statistics, the Sample QC report, the sign-out
  check, the Explorer's views) serves every request that asks for it, whichever client goes
  away.

The Python code of the request is not cancelled: it sees the error of its read, as of any
failed read, and its Postgres session closes as usual. A read already answered when the
client goes is not undone, and the endpoint's Python work after it (building the page) runs
until its next read.

### A retry leaves the other statements alone

All requests of a worker share one client (`get_clickhouse_client`). A statement that meets a
transient error (a dropped connection, a broken stream) is sent once more on a new client;
an `INSERT … SELECT` that may have taken effect is not (`retry=False`). The failed client is
swapped out (`_retire_client`) and closed in the background once the statements still
running on it have ended (`_client_in_use` counts them), so the retry neither waits for the
other requests' statements nor breaks them.

### Shared rows are written once

The four `variants` tables of the small variants (`details`, `annotations`,
`annotation_index`, `gene_index`) hold a variant's rows per annotation version and annotation
set, whatever family wrote them. Those rows hold the variant (its key, position and alleles),
its annotations and its rsID (its INFO `RS` or `dbSNP`, else its annotation's), nothing
else, so two writes of one variant with the same annotation set and rsID write the same rows.

Before it writes a batch, the writer looks the batch's variants up in `annotation_index` by its
sort key (annotation version, chromosome, position, key, annotation set), and reads back each
stored row's rsID (`_stored_shared_rows` in
[clickhouse_variant_storage.py](../backend/app/services/clickhouse_variant_storage.py)). A
variant found with the same rsID gets its `entries` rows alone; a variant with another
annotation set or rsID is written whole. The lookups of a batch's 10,000 records, 2,000 a
query, read the granules at their positions alone.

The writer inserts the shared rows first, `annotation_index` last of them, then the family's
`entries` rows. A variant's `annotation_index` row thus means its other shared rows are
stored: a write that stopped before it leaves its variants to the next write, which writes
them whole, and an `entries` row is only written once its shared rows are. No writer deletes a
shared row. Two writes of a new variant at the same moment both write it; the merges fold the
duplicates, as they fold every repeated sort key ("Row identity").

The gene index holds the gene symbols and gene IDs of the variant's annotations, the terms its
rebuild reads out of `annotation_index` (`rebuild_small_variant_gene_index`).

### Row identity

A stored row is one callset's call of one variant, in one family and one project. When
ClickHouse merges a table's parts it keeps one row per sort key, so the sort key of each of
these tables ends with the callset (`source`):

| Table | Sort key |
| --- | --- |
| `SNV_INDEL/entries` | `project_guid, family_guid, xpos, key, source` |
| `SV/entries` | `project_guid, family_guid, svType, chrom, start, key, source` |
| `SV/key_lookup` | `family_guid, variantId, source` |

- A small variant's `key` is a hash of the assembly and the variant id. It is the same for
  every family and callset, so the shared annotation tables (`variants/details`,
  `annotations`, `annotation_index`, `gene_index`) serve them all. A caller's direct call and a
  GLIMPSE2 imputation of one variant, or a short-read (`haplotypecaller`) and a long-read
  (`deepvariant`) call of it, are two `entries` rows with one key.
- An SV's `key` is a hash of the assembly, the family, the variant id and the source. A
  per-sample upload names an SV `chrom-start-end-type---`, a breakend's with its mate
  (`…-BND-5-3000000-3000000`), without its caller, and a package's NeedlR import names its calls
  the same way, never by the record's ID, which its annotation keeps. So a Sniffles, a Spectre and
  a NeedlR call at the same breakpoints have one id but three keys. Each has its own `entries`,
  `variants/details` and `key_lookup` row.
- The variant id does not depend on the callset, with two exceptions whose id names their
  source: every HiFiCNV call, named by its coordinates like the others and never by its record
  ID, and every mtDNA SV (`build_structural_variant_id(..., source=...)` in
  `family_package_variants.py`). Reviews, classification evidence snapshots, the ranking cache
  and the SV→gene index attach by the id, so they cover every callset's row of a variant.
- Two calls of one position, type and mate with other alleles or another length (insertions in
  particular) are two SVs: one keeps the id, each other one gets a suffix, its length
  (`…-INS----7`), then `.2`, `.3` (`clickhouse_variant_ids.event_discriminators`). Which one keeps
  the id follows the events, not the lines: the one this source already stores under it, else
  the shortest (then by REF and ALT), so a file read in another order gives each event the id it
  had. A NeedlR import reads its files together; an upload, which stores no alleles, matches a
  call to the SV of its length.

When several callsets hold one small variant, the diagnostic lists show the direct call; an
imputed callset shows only when it is asked for. Reviews and the drift check read the direct
call, and among several direct callsets the one first in name order. The SV list shows an SV
once per caller, each row with that caller's calls.

#### A family's rows follow its projects

A family's `entries` rows, small and structural, are stored once per project it is linked to:
every writer writes each row under each of the family's projects, or under `unassigned` when it
has none, and every reader of the family reads the rows of its projects only. The small-variant
summaries are counted per project from them. So a change of the family's projects
(`PUT /admin/families/{family_id}/projects`) moves its rows with it, in two steps, each under
the family's variant-write locks (both types)
([family_project_variants.py](../backend/app/services/family_project_variants.py)):

1. Before the new links commit, each project the family is added to gets, per callset, a copy
   of the rows of a project it is linked to (`copy_family_variants_to_projects`). Rows a new
   project held already are replaced: no write kept them current. A linked project's rows are
   never deleted in this step, but one that holds none of a callset gets it.
2. Once the links have committed, the rows under the projects the family left are deleted
   (`prune_family_variant_projects`). A failure there leaves only rows no reader looks at; it is
   logged, and the next change of the family's projects removes them.

A project on another assembly than the family's stored variants is refused (409): the
family's reads look in the tables of its projects' assembly.

The family's rows are looked for on the assemblies of its projects before and after the
change. A family in no project (its projects saved as none) has no project that names the
assembly its rows are on, so for it every assembly in `assemblies` is searched: a project on
another one is refused, and the copy and the prune run where the rows are.

Every path that counts or deletes a family's ClickHouse data (a structure change that clears
it, a PED upload or manual family that replaces the family, the administrator's deletes of the
family, a sample or one kind of their data, and their counts) finds the assemblies that hold
it with `family_clickhouse_assemblies`, under the family's variant-write locks: its projects'
assemblies, each counted under those projects, or for a family in no project every assembly
where it has variant rows, counted under any project; with them, the assemblies its
interval-track records (`sample_interval_track_sources.assembly_id`) name, read before the
records go.

A package import into an existing family links it to the import's project too, when
registering the family, and then writes only the datasets it imports, under each of the
family's projects; an update leaves out those stored. So once the import holds the family's
variant-write locks, before its snapshot, each project the family is linked to gets, per
callset, a copy of the rows it holds none of (`copy_variants_to_linked_projects`, at every
import of an existing family). The snapshot then holds the copies, and a failed import's
restore keeps them, as it keeps the link. A callset the import then rewrites is copied for
nothing; only the first import into a new project pays that. An import into a project on
another assembly than the family's stored variants is refused before the family is marked
or linked (owner's decisions, 2026-11-10). A PED upload never links an existing family to
a project: it refuses the family (409) or replaces it, with its variants, by a new one.

A copy whose `INSERT … SELECT` fails deletes what the project then holds of that callset,
which it held none of before, and raises: ClickHouse writes the insert in blocks, and a part
left in a linked project would read as the whole callset, which no later copy replaces.

A project that families are linked to is not deleted (`DELETE /api/projects/{project_id}`
answers 409, naming how many; the owner's decision, 2026-11-10). The deletion drops the
project's `family_projects` rows (`ON DELETE CASCADE`), and the families' rows would stay
under the deleted project: a family whose only project it was would have no project, so no
assembly to read, and its pages would show no small or structural variants; a family with
other projects would keep a copy no reader looks at. So each family is moved to other
projects, or to none (its rows then go to `unassigned`), or deleted first, which moves or
deletes its rows. `delete_project_record` locks the project's row before it counts the
families: a link being written holds a share lock on that row (its foreign-key check), so it
commits before the count, and one written after waits and then finds no project.

### The callset recurrence projection

`SNV_INDEL/entries` carries a projection, `callset_recurrence`
([clickhouse_variant_ddl.py](../backend/app/services/clickhouse_variant_ddl.py),
`_SMALL_VARIANT_RECURRENCE_PROJECTION`): in every part, a second copy of the six columns the
family search's callset recurrence filter reads (`source`, `xpos`, `key`, `family_guid`, `sign`,
`calls.gt`), sorted by position, allele and callset (`xpos, key, source`). ClickHouse writes it
with each insert and builds it again from the part's rows at each merge and mutation.

The filter (`max_callset_families`, `_small_callset_recurrence_clause`) reads the other families'
rows at the positions and alleles the search's other filters keep, and leaves out the families that
count in no recurrence (`family_purpose.uncounted_families`, read from Postgres with each search). In the table, sorted by
project and family, that costs a granule of every family for each allele; in the projection,
where every family's rows of an allele lie together, a granule of every part. ClickHouse reads
the projection when it reads fewer granules (marks) there than in the table, so a search that
keeps few alleles reads in proportion to them and to the parts, not to the families; a broad
one (rare over the whole genome) keeps an allele in nearly every granule and reads the table as
before. The source comes last in its sort key: a pregnancy's callset is read from its source
(`nipt_p1a2b3c4d` is `nipt`), so sorted by the source first, an allele's rows would lie apart per
pregnancy. The projection takes 6 to 9 % of the table's disk; the costs and the reads are in
[clickhouse-scale-benchmark.md](clickhouse-scale-benchmark.md#callset-recurrence-filter).

- A `CollapsingMergeTree` takes a projection only with `deduplicate_merge_projection_mode` set.
  The table sets `rebuild`: a merge builds the merged part's projection again from its rows.
  CoGA stores no `sign = -1` row ("Deletes are synchronous"), so a merge drops none and the
  projection holds the table's rows.
- A family's delete rebuilds the projection of every part it rewrites.
- The import's backup tables are made `AS` the table, so they carry the projection and build it
  as the family's rows are copied in.
- A read with `FINAL` (the carrier summary's) reads the table, not the projection.

### The skip indexes of `entries`

`SNV_INDEL/entries` is sorted by project, family, position, allele and callset. A read of a
family's rows by position needs nothing more; four skip indexes serve the readers whose bound
the sort key leaves open, each over four granules
([clickhouse_variant_ddl.py](../backend/app/services/clickhouse_variant_ddl.py)):

| Index | Column | Readers it narrows |
| --- | --- | --- |
| `idx_entry_variant` | `variantId` (bloom filter) | a variant's rows in its family (its detail, a review's record); the counts of a page's variants over the families of the projects (the internal cohort of the ACMG evidence, `_fetch_internal_cohort_map`) or of the assay (the cfDNA recurrence), where the sort key reaches only each family's whole range |
| `idx_entry_annotation_set` | `annotationSetHash` (bloom filter) | a transcript or HGVS text filter, whose annotations' keys and sets the family's rows are matched against (`(e.key, e.annotationSetHash) IN …`) |
| `idx_entry_source` | `source` (set) | one callset's rows of a family: the mitochondrial callset, a ClinVar concordance's callset |
| `idx_entry_sample_ids` | `calls.sampleId` (bloom filter) | a family's rows read without its projects, at the edges of its range, where the granules hold another family's rows |

No reader filters the annotation version, and none can use an index on the rsID or the gene
symbols: the rsID filter matches part of the text (`positionCaseInsensitive`) and the gene
filter each symbol lowercased (`arrayExists(gene -> lower(gene) IN …)`). The table has no
index on them. On a synthetic cohort of 100 genomes (60 M rows), every reader's query under
`EXPLAIN indexes = 1`: a variant's family record reads 5 of its family's 204 granules, the
counts by variant two in three of their families' granules, a transcript filter a
third of the family's range and the mitochondrial callset one granule; the figures are in
[clickhouse-scale-benchmark.md](clickhouse-scale-benchmark.md#skip-indexes-of-entries).

### The SV cohort sites

The "In CoGA" count of an SV ([sv_cohort_recurrence.py](../backend/app/services/sv_cohort_recurrence.py))
matches the family's SVs against every other family's: of one kind on one chromosome, spans
overlapping by 80 % of the longer, breakpoints (and a breakend's mates) at most 1 kb apart, every
caller and every project, a family stored under two projects once, and no embryo's calls nor those
of a family that is no patient's (`uncounted_carriers`: the search reads these samples as it reads
the count, so an edited role or purpose holds from the next count). `SV/entries`, sorted by
project and family, has no order that serves it, so the count reads `SV/cohort_sites`
([clickhouse_variant_ddl.py](../backend/app/services/clickhouse_variant_ddl.py)), a
plain `MergeTree` sorted by `chrom, kind, width, bin` with `index_granularity = 1024`:

- One row per family, source, key and span that a sample of the family carries
  (`cohort_site_rows`), its project rows read together, so a family under two projects is one
  row. `carriers` holds the samples with an alt call in any of them; an SV no sample carries has
  no row. A breakend's mate (`mate_chrom`, `mate_pos`) is copied from its `SV/variants/details`
  row, so the count reads no other family's details.
- `width` is 1 kb for an insertion or a breakend, else the largest power of two not longer than
  the span; `bin` is the start divided by it. A match of an SV lies in the SV's own bin or one
  beside it, at the SV's width, or for a span also at half or twice it (`_BIN_KEYS`), so the
  count reads those bins alone, by the sort key, and holds each pair it finds to the rule.
- The classes other reviews in CoGA give an SV are read by the same rule and bins
  (`reviewed_structural_variants`, for `services/earlier_sv_classifications.py`): Postgres names the
  classed SVs of the families the reader's projects hold and of this family's other analyses,
  `SV/key_lookup` gives their keys, and only the matching reviews are then read in full.
- A relative's own call of an SV is read by the same rule and bins, in the family's own rows
  and by the SV's caller (`family_structural_variant_calls`, for `services/sv_parent_evidence.py`):
  one query for a page of SVs, for a search that filters or ranks on the inheritance (the parents'
  calls), or for a build of the SV→gene index (every member's), with the ID and the length of each
  match from `SV/variants/details`. The parents' depth over a page's CNVs is
  one more query, on `INTERVAL/entries`.
- The page's counts read the bins of the page's SVs. The search's `max_other_families` reads
  the bins of every SV of the family's scope once per search, counting families only
  (`recurrent_structural_variant_keys`), and each of the search's queries leaves those keys out
  (`e.key NOT IN …`).

Every write of a family's SVs keeps the table, under the family's SV write lock ("One write at
a time per family"):

| Write | Keeps `SV/cohort_sites` |
| --- | --- |
| an insert of SV rows (`insert_structural_variant_records`): a package dataset or a family's SV import, a per-sample upload's and a sample delete's rewrite, a failed rewrite's write-back | adds the rows of the keys it stored, read from the family's `entries` with an `INSERT … SELECT` (`_write_family_cohort_sites`); a row written twice counts once, as the count reads distinct families and samples |
| a delete of a family's SVs, or of one source (`delete_family_structural_variants`): the admin deletes, a rewrite's delete half, a dataset's replacement | deletes the scope's rows (`mutations_sync = 1`) |
| a change of the family's projects: the copy and the prune ("A family's rows follow its projects") | builds the family's rows again from its `entries` (`_rebuild_family_cohort_sites`): a copy replaces, and a prune deletes, rows left under a project the family is not linked to, which may hold SVs no linked project does |
| an import's restore from its backup (`restore_family_clickhouse_state`) | puts back the family's rows from the backup table, as for the other tables |

A projection of `SV/entries` was not used: ClickHouse reads a projection part by part, so a page
would read a granule of every part for each SV, and a projection holds the table's own rows, one
per project and without the mate, which is in `SV/variants/details`. The table's rows take
about 80 % of the disk of `SV/entries`; the reads before and after are in
[clickhouse-scale-benchmark.md](clickhouse-scale-benchmark.md#sv-recurrence).

## Identifier Rules

- Metadata rows use UUID primary keys.
- API-facing variant IDs are stable string identifiers.
- People see `family_id` and `sample_id`.

## Startup Behavior

When `POSTGRES_RUN_SCHEMA_MIGRATIONS_ON_STARTUP` is true (the default), every start runs the
Postgres schema migration (it makes an empty database from the baselines, refuses one this
version did not make, and runs the revisions the ledger lacks: [Schema Migrations](#schema-migrations))
and makes sure the admin user exists. With the restricted runtime role a separate migration step
(`backend/app/db_migrate.py`) does this instead, as the table owner, and the start refuses to go
on unless the database is at this version's own schema revision and baselines
([A start that does not migrate](#schema-migrations)).

In ClickHouse, startup creates the database. Each assembly's tables are created at first use,
with the row identity of [Row identity](#row-identity) and the columns of
[ClickHouse Tables](#clickhouse-tables). The full startup order is in
[application-scheme.md](application-scheme.md), "Startup and background work"; the reference
data it loads is listed in [data-import.md](data-import.md), section 1.

### Exploratory ancestry PCA

Four tables in `04_traceability.sql` hold the exploratory ancestry PCA, which is outside the
intended purpose and never enters a sign-out or the signed record ([ancestry-pca.md](ancestry-pca.md)).
A projection reads the family's stored small variants in ClickHouse at the reference markers.
The tables name the family, the project and the accounts by value, without foreign keys:

```mermaid
erDiagram
    ancestry_reference_panels ||--o{ ancestry_runs : "reference_sha256 (no action)"
    ancestry_reference_panels ||--o{ ancestry_results : "reference_sha256 (no action)"
    ancestry_runs ||--o| ancestry_results : "run_id (no action)"
    families |o..o{ ancestry_runs : "family_uuid"
    families |o..o{ ancestry_sample_choices : "family_uuid"

    ancestry_reference_panels {
        text sha256 PK "of the model NPZ"
        jsonb snapshot
    }
    ancestry_runs {
        uuid id PK
        uuid family_uuid "families.id"
        uuid project_id "projects.id"
        text reference_sha256 FK
        uuid requested_by "users.id"
        text storage_version
        text status
    }
    ancestry_results {
        uuid run_id PK, FK
        text reference_sha256 FK
        jsonb samples
    }
    ancestry_sample_choices {
        uuid id PK
        uuid family_uuid "families.id"
        uuid project_id "projects.id"
        text sample_id "samples.sample_id"
        text mode "auto, callset or exclude"
        uuid chosen_by "users.id"
    }
```

| Table | Holds |
| --- | --- |
| `ancestry_reference_panels` | Append-only public reference snapshots keyed by the model NPZ's SHA-256: metadata, PC variance, population labels, the exome mask's checksum and definition, and reference coordinates |
| `ancestry_runs` | Project-scoped jobs pinning the reference checksum: a user's (`trigger = 'user'`, with `requested_by`) or the worker's own once the family's genotypes changed (`trigger = 'automatic'`, no requester; a check makes a user's run name its requester). `storage_version` is the family's small-variant data version the run was queued for, then the one it read: the worker's sweep queues no second run for a version. Queued, running, completed, failed or interrupted |
| `ancestry_results` | One append-only snapshot per completed run: each individual's four PCs or why there are none, the callset it was read from and how (genome, exome, a call at every marker), every callset's scan, the `storage_version` read, the calculation version and the rules, with a digest of the rows read |
| `ancestry_sample_choices` | Append-only choices of how one individual is read, the latest per individual holding: CoGA's own reading (`auto`), one callset (`callset`, which also includes an embryo) with the regions it covers, or left out (`exclude`). `regions` holds the regions' source (a gene panel's id and version, or a BED file's name and SHA-256), their interval count and the reference markers inside them (`loci`); never the BED file |

`ancestry_reference_panels`, `ancestry_results` and `ancestry_sample_choices` have mutation-blocking triggers,
and `coga_app` may not UPDATE, DELETE or TRUNCATE them (`05_grants.sql`). A running job holds its
own row lock until it ends; a job whose process stopped loses it, and the next worker ends it as
interrupted. Publication is checked again under the family's variant-write locks, so a family,
genotype, member, choice or permission change in between publishes nothing. Earlier projections keep
their own reference snapshot.
