-- 03_assay.sql — Domain: Families/samples + per-sample assay data + review/curation

-- ---------------------------------------------------------------------------
-- family_statuses (admin-managed catalogue; families.status_id references it)
-- ---------------------------------------------------------------------------
CREATE TABLE family_statuses (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    key text NOT NULL,
    label text NOT NULL,
    description text,
    color text DEFAULT '#5b6b79'::text NOT NULL,
    sort_order integer DEFAULT 500 NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_by uuid,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    updated_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT family_statuses_pkey PRIMARY KEY (id),
    CONSTRAINT family_statuses_key_key UNIQUE (key),
    CONSTRAINT family_statuses_created_by_fkey FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE SET NULL
);

INSERT INTO family_statuses (key, label, color, sort_order) VALUES
    ('solved', 'Solved', '#1f9d57', 10),
    ('strong_candidate', 'Strong candidate', '#3fae6b', 20),
    ('reviewed_no_candidate', 'Reviewed, no clear candidate', '#c08a2d', 30),
    ('closed', 'Closed, no longer under analysis', '#6b7280', 40),
    ('analysis_in_progress', 'Analysis in progress', '#2f6fb0', 50),
    ('data_ready', 'Data ready for analysis', '#3b82a6', 60),
    ('waiting_for_data', 'Waiting for data', '#b08415', 70),
    ('loading_failed', 'Loading failed', '#c61f2d', 80),
    ('no_data_expected', 'No data expected', '#9aa3ad', 90)
ON CONFLICT (key) DO NOTHING;

-- ---------------------------------------------------------------------------
-- families
-- ---------------------------------------------------------------------------
CREATE TABLE families (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    family_id text NOT NULL,
    -- What the family is in CoGA for; only a patient family counts in a recurrence
    -- (services/family_purpose.py).
    purpose text DEFAULT 'patient'::text NOT NULL,
    pedigree text,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    status_id uuid,
    assigned_to_id uuid,
    reviewed_by_id uuid,
    CONSTRAINT families_pkey PRIMARY KEY (id),
    CONSTRAINT families_family_id_key UNIQUE (family_id),
    CONSTRAINT families_purpose_check CHECK ((purpose = ANY (ARRAY['patient'::text, 'control'::text, 'eqa'::text, 'training'::text]))),
    CONSTRAINT families_status_id_fkey FOREIGN KEY (status_id) REFERENCES family_statuses(id) ON DELETE SET NULL,
    CONSTRAINT families_assigned_to_id_fkey FOREIGN KEY (assigned_to_id) REFERENCES users(id) ON DELETE SET NULL,
    CONSTRAINT families_reviewed_by_id_fkey FOREIGN KEY (reviewed_by_id) REFERENCES users(id) ON DELETE SET NULL
);

CREATE INDEX idx_families_status_id ON families USING btree (status_id);
CREATE INDEX idx_families_assigned_to_id ON families USING btree (assigned_to_id);
CREATE INDEX idx_families_reviewed_by_id ON families USING btree (reviewed_by_id);

-- ---------------------------------------------------------------------------
-- samples
-- ---------------------------------------------------------------------------
CREATE TABLE samples (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    sample_id text NOT NULL,
    family_id uuid NOT NULL,
    sex text NOT NULL,
    tissue text,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT samples_pkey PRIMARY KEY (id),
    CONSTRAINT samples_sample_id_key UNIQUE (sample_id),
    CONSTRAINT samples_sex_check CHECK ((sex = ANY (ARRAY['male'::text, 'female'::text, 'und'::text]))),
    CONSTRAINT samples_tissue_check CHECK ((tissue = ANY (ARRAY['blood'::text, 'cord_blood'::text, 'saliva'::text, 'buccal_swab'::text, 'hair_follicles'::text, 'urine'::text, 'skin_fibroblasts'::text, 'muscle'::text, 'liver'::text, 'heart'::text, 'kidney'::text, 'brain'::text, 'amniotic_fluid'::text, 'chorionic_villi'::text, 'placenta'::text, 'fetal_tissue'::text, 'trophectoderm'::text]))),
    CONSTRAINT samples_family_id_fkey FOREIGN KEY (family_id) REFERENCES families(id) ON DELETE CASCADE
);

CREATE INDEX idx_samples_family_id ON samples USING btree (family_id);

-- ---------------------------------------------------------------------------
-- family_members
-- ---------------------------------------------------------------------------
CREATE TABLE family_members (
    family_id uuid NOT NULL,
    sample_id uuid NOT NULL,
    role text NOT NULL,
    clinical_status text DEFAULT 'unknown'::text NOT NULL,
    carrier_status text DEFAULT 'unknown'::text NOT NULL,
    carrier_type text,
    carrier_evidence jsonb DEFAULT '{}'::jsonb NOT NULL,
    active boolean DEFAULT true NOT NULL,
    updated_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT family_members_pkey PRIMARY KEY (family_id, sample_id),
    CONSTRAINT family_members_carrier_status_check CHECK ((carrier_status = ANY (ARRAY['unknown'::text, 'not_carrier'::text, 'carrier'::text]))),
    CONSTRAINT family_members_carrier_type_check CHECK ((carrier_type = ANY (ARRAY['obligate'::text, 'proven'::text, 'reported'::text, 'inferred'::text]))),
    CONSTRAINT family_members_clinical_status_check CHECK ((clinical_status = ANY (ARRAY['unknown'::text, 'unaffected'::text, 'affected'::text]))),
    CONSTRAINT family_members_role_check CHECK ((role = ANY (ARRAY['proband'::text, 'father'::text, 'mother'::text, 'sibling'::text, 'embryo'::text, 'fetus'::text, 'relative'::text]))),
    CONSTRAINT family_members_family_id_fkey FOREIGN KEY (family_id) REFERENCES families(id) ON DELETE CASCADE,
    CONSTRAINT family_members_sample_id_fkey FOREIGN KEY (sample_id) REFERENCES samples(id) ON DELETE CASCADE
);

CREATE INDEX idx_family_members_sample_id ON family_members USING btree (sample_id);

-- ---------------------------------------------------------------------------
-- family_indications: what the family is analysed for, each with its own region of interest
-- (resolved on the assembly when the query names a gene or a region; the locus stays empty while
-- it does not resolve), and in a PGT family its inheritance model, of an X-linked recessive
-- disorder the embryos' egg or sperm donor stated to be without the disease, and its causal
-- variants (at most two; none: not recorded). The embryo calls read the indication and its members'
-- statuses (family_indication_members), never family_members', and never a causal variant.
-- ---------------------------------------------------------------------------
CREATE TABLE family_indications (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    family_id uuid NOT NULL,
    position integer NOT NULL,
    label text NOT NULL,
    roi_query text,
    roi_label text,
    roi_source text,
    roi_assembly_id uuid,
    roi_chr text,
    roi_start bigint,
    roi_end bigint,
    inheritance_model text,
    clear_donor text,
    causal_variants jsonb DEFAULT '[]'::jsonb NOT NULL,
    CONSTRAINT family_indications_pkey PRIMARY KEY (id),
    CONSTRAINT family_indications_family_position_key UNIQUE (family_id, position),
    CONSTRAINT family_indications_id_family_key UNIQUE (id, family_id),
    CONSTRAINT family_indications_position_check CHECK ((position >= 1)),
    CONSTRAINT family_indications_roi_source_check CHECK ((roi_source = ANY (ARRAY['gene'::text, 'region'::text]))),
    CONSTRAINT family_indications_inheritance_model_check CHECK ((inheritance_model = ANY (ARRAY['AD'::text, 'AR'::text, 'XLD'::text, 'XLR'::text, 'mitochondrial'::text]))),
    CONSTRAINT family_indications_clear_donor_check CHECK ((clear_donor = ANY (ARRAY['egg'::text, 'sperm'::text]))),
    CONSTRAINT family_indications_clear_donor_model_check CHECK (((clear_donor IS NULL) OR (inheritance_model IS NOT DISTINCT FROM 'XLR'::text))),
    CONSTRAINT family_indications_causal_variants_check CHECK ((jsonb_array_length(causal_variants) <= 2)),
    CONSTRAINT family_indications_family_id_fkey FOREIGN KEY (family_id) REFERENCES families(id) ON DELETE CASCADE,
    CONSTRAINT family_indications_roi_assembly_id_fkey FOREIGN KEY (roi_assembly_id) REFERENCES assemblies(id) ON DELETE SET NULL
);

CREATE INDEX idx_family_indications_roi_assembly_id ON family_indications USING btree (roi_assembly_id) WHERE (roi_assembly_id IS NOT NULL);

-- ---------------------------------------------------------------------------
-- family_indication_members: a member's statuses for one indication's disorder, and its role in
-- that indication's PGT analysis (the affected parent, or an index). No row is unknown.
-- carrier_evidence: what an import derived the carrier status from and, under a key of its own
-- (test), the test it rests on: the causal variants looked for and the report's number.
-- ---------------------------------------------------------------------------
CREATE TABLE family_indication_members (
    indication_id uuid NOT NULL,
    family_id uuid NOT NULL,
    sample_id uuid NOT NULL,
    clinical_status text DEFAULT 'unknown'::text NOT NULL,
    carrier_status text DEFAULT 'unknown'::text NOT NULL,
    carrier_type text,
    carrier_evidence jsonb DEFAULT '{}'::jsonb NOT NULL,
    pgt_role text,
    CONSTRAINT family_indication_members_pkey PRIMARY KEY (indication_id, sample_id),
    CONSTRAINT family_indication_members_carrier_status_check CHECK ((carrier_status = ANY (ARRAY['unknown'::text, 'not_carrier'::text, 'carrier'::text]))),
    CONSTRAINT family_indication_members_carrier_type_check CHECK ((carrier_type = ANY (ARRAY['obligate'::text, 'proven'::text, 'reported'::text, 'inferred'::text]))),
    CONSTRAINT family_indication_members_clinical_status_check CHECK ((clinical_status = ANY (ARRAY['unknown'::text, 'unaffected'::text, 'affected'::text]))),
    CONSTRAINT family_indication_members_pgt_role_check CHECK ((pgt_role = ANY (ARRAY['affected_parent'::text, 'index'::text]))),
    CONSTRAINT family_indication_members_indication_fkey FOREIGN KEY (indication_id, family_id) REFERENCES family_indications(id, family_id) ON DELETE CASCADE,
    CONSTRAINT family_indication_members_member_fkey FOREIGN KEY (family_id, sample_id) REFERENCES family_members(family_id, sample_id) ON DELETE CASCADE
);

CREATE INDEX idx_family_indication_members_member ON family_indication_members USING btree (family_id, sample_id);

-- ---------------------------------------------------------------------------
-- family_projects
-- ---------------------------------------------------------------------------
CREATE TABLE family_projects (
    family_id uuid NOT NULL,
    project_id uuid NOT NULL,
    CONSTRAINT family_projects_pkey PRIMARY KEY (family_id, project_id),
    CONSTRAINT family_projects_family_id_fkey FOREIGN KEY (family_id) REFERENCES families(id) ON DELETE CASCADE,
    CONSTRAINT family_projects_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE INDEX idx_family_projects_project_id ON family_projects USING btree (project_id);

-- ---------------------------------------------------------------------------
-- family_relationships
-- ---------------------------------------------------------------------------
CREATE TABLE family_relationships (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    family_id uuid NOT NULL,
    relationship_type text NOT NULL,
    sample_id_a uuid NOT NULL,
    sample_id_b uuid NOT NULL,
    role_a text,
    role_b text,
    source text DEFAULT 'manual'::text NOT NULL,
    active boolean DEFAULT true NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT family_relationships_pkey PRIMARY KEY (id),
    CONSTRAINT family_relationships_check CHECK ((sample_id_a <> sample_id_b)),
    CONSTRAINT family_relationships_relationship_type_check CHECK ((relationship_type = ANY (ARRAY['parent_child'::text, 'couple'::text, 'relative'::text, 'same_individual'::text]))),
    CONSTRAINT family_relationships_family_id_fkey FOREIGN KEY (family_id) REFERENCES families(id) ON DELETE CASCADE,
    CONSTRAINT family_relationships_sample_id_a_fkey FOREIGN KEY (sample_id_a) REFERENCES samples(id) ON DELETE CASCADE,
    CONSTRAINT family_relationships_sample_id_b_fkey FOREIGN KEY (sample_id_b) REFERENCES samples(id) ON DELETE CASCADE
);

CREATE INDEX idx_family_relationships_family_type ON family_relationships USING btree (family_id, relationship_type) WHERE active;
CREATE INDEX idx_family_relationships_sample_a ON family_relationships USING btree (sample_id_a) WHERE active;
CREATE INDEX idx_family_relationships_sample_b ON family_relationships USING btree (sample_id_b) WHERE active;

-- ---------------------------------------------------------------------------
-- family_structure_versions
-- ---------------------------------------------------------------------------
-- One row per pedigree change, append-only and hash-chained like the clinical audit trail:
-- its immutability trigger is in 04_traceability, its REVOKE in 05_grants.
-- row_hash binds each row's content to the previous row's hash, per family. The chain is
-- partitioned and ordered on the immutable family_identifier (the family's own ID, kept
-- when the family row is deleted, which nulls family_id) and on created_at, then id. prev_hash
-- is NULL in a family's first row.
CREATE TABLE family_structure_versions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    family_id uuid,
    family_identifier text NOT NULL,
    version integer NOT NULL,
    structure_hash text NOT NULL,
    snapshot jsonb NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_by uuid,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    row_hash text NOT NULL,
    prev_hash text,
    CONSTRAINT family_structure_versions_pkey PRIMARY KEY (id),
    CONSTRAINT family_structure_versions_family_id_version_key UNIQUE (family_id, version),
    CONSTRAINT family_structure_versions_family_id_fkey FOREIGN KEY (family_id) REFERENCES families(id) ON DELETE SET NULL,
    CONSTRAINT family_structure_versions_created_by_fkey FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE SET NULL
);

CREATE INDEX idx_family_structure_versions_chain ON family_structure_versions USING btree (family_identifier, created_at DESC, id DESC);

-- ---------------------------------------------------------------------------
-- family_import_jobs
-- ---------------------------------------------------------------------------
-- A job's requester is the account that asked for it (requested_by_id): the import
-- runs as that account, and a user who is no administrator sees only their own jobs.
-- requested_by is the e-mail address it was asked under, shown with the job; a Microsoft
-- sign-in may change the account's address later. The account's deletion keeps the
-- job, linked to no account (it can then no longer run). manifest_text is the manifest CoGA
-- keeps for the job, which its validation and import read instead of the package folder's own
-- (a folder CoGA cannot write, such as a share mounted read-only), with its SHA-256; both are
-- NULL for a job that reads the folder's manifest. package_fingerprint is the fingerprint of the
-- package folder when the job was queued (family_package_fingerprint.py: SHA-256 over each file's
-- path, size and modification time, and the kept manifest's SHA-256); the job imports nothing
-- when the folder's differs as it starts. NULL for a folder the queue could not read.
CREATE TABLE family_import_jobs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    submitted_path text NOT NULL,
    family_id text,
    project_id uuid,
    status text NOT NULL,
    dry_run boolean DEFAULT false NOT NULL,
    worker_id text,
    requested_by text NOT NULL,
    requested_by_id uuid,
    requested_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    started_at timestamp with time zone,
    heartbeat_at timestamp with time zone,
    completed_at timestamp with time zone,
    validation_errors jsonb DEFAULT '[]'::jsonb NOT NULL,
    validation_warnings jsonb DEFAULT '[]'::jsonb NOT NULL,
    logs jsonb DEFAULT '[]'::jsonb NOT NULL,
    dataset_summaries jsonb DEFAULT '[]'::jsonb NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    error text,
    manifest_text text,
    manifest_sha256 text,
    package_fingerprint text,
    CONSTRAINT family_import_jobs_pkey PRIMARY KEY (id),
    CONSTRAINT family_import_jobs_manifest_check CHECK (((manifest_text IS NULL) = (manifest_sha256 IS NULL))),
    CONSTRAINT family_import_jobs_package_fingerprint_check CHECK (((package_fingerprint IS NULL) OR (package_fingerprint ~ '^[0-9a-f]{64}$'::text))),
    CONSTRAINT family_import_jobs_status_check CHECK ((status = ANY (ARRAY['queued'::text, 'validating'::text, 'running'::text, 'completed'::text, 'failed'::text]))),
    CONSTRAINT family_import_jobs_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE SET NULL,
    CONSTRAINT family_import_jobs_requested_by_id_fkey FOREIGN KEY (requested_by_id) REFERENCES users(id) ON DELETE SET NULL
);

CREATE INDEX idx_family_import_jobs_requested ON family_import_jobs USING btree (requested_at);
CREATE INDEX idx_family_import_jobs_status ON family_import_jobs USING btree (status, requested_at);
CREATE INDEX idx_family_import_jobs_project_id ON family_import_jobs USING btree (project_id) WHERE (project_id IS NOT NULL);
CREATE INDEX idx_family_import_jobs_requested_by_id ON family_import_jobs USING btree (requested_by_id) WHERE (requested_by_id IS NOT NULL);

-- ---------------------------------------------------------------------------
-- package_file_reads
-- ---------------------------------------------------------------------------
-- The package files a validation read whole (package_file_reads.py): per file and reader, the
-- file's size and modification and change times, and what the read found (its sample columns,
-- whether it holds a record, and in content the chromosome lengths and annotation fields its
-- header declares and the chromosomes its records lie on: vcf_content.py). A validation of the file with those three unchanged takes what was
-- found and reads nothing. Only a whole read that succeeded is kept. A cache: a row is replaced
-- when its file is read again, removed when the delivery of its folder is found gone, and no
-- record or report reads it.
CREATE TABLE package_file_reads (
    path text NOT NULL,
    reader text NOT NULL,
    size bigint NOT NULL,
    mtime_ns bigint NOT NULL,
    ctime_ns bigint NOT NULL,
    columns text[] NOT NULL,
    holds_a_line boolean NOT NULL,
    content jsonb NOT NULL,
    read_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT package_file_reads_pkey PRIMARY KEY (path, reader),
    CONSTRAINT package_file_reads_reader_check CHECK ((reader = ANY (ARRAY['loader'::text, 'text'::text, 'track'::text])))
);

CREATE INDEX idx_package_file_reads_path_prefix ON package_file_reads USING btree (path text_pattern_ops);

-- ---------------------------------------------------------------------------
-- import_deliveries
-- ---------------------------------------------------------------------------
-- A package a pipeline delivered into a watched import folder (FAMILY_IMPORT_WATCH_ROOTS): one row
-- per package folder and package fingerprint (family_package_fingerprint.py), so a folder that
-- changes is a new delivery. origin 'manual' is a folder a person added by hand
-- (import_manual_delivery.py): CoGA made its package from the folder, no watcher looks at it, and
-- the folder and fingerprint are unique among the watcher's deliveries only, so a folder imported
-- before can be added again. The import watcher (import_watcher.py) writes it from the folder's
-- package file (coga-package.json: marker holds it, marker_sha256 its bytes' SHA-256, run_id the
-- run it names) and its checks: state is where the delivery stands, issues why it needs
-- attention, warnings what an approver should see. package is the package as the watcher checked
-- it (the file, with what it leaves out proposed by Discover), package_check what reading the
-- folder found (the file checks, the files whose checksum was verified, what was proposed), which
-- a check again after a change in CoGA or a correction reuses. manifest_text is the manifest the
-- import reads, made from the package as last corrected (import_delivery_revisions), with its
-- SHA-256. file_listing is the listing the package fingerprint was taken over, by path in the
-- package: each file's size and modification time (family_package_fingerprint.package_listing),
-- NULL for a folder of more than 5,000 entries. After its import the watcher follows, for each
-- family, the delivery its data was last imported from whole (as a new family or with overwrite:
-- the family record's reference_delivery), against the folder CoGA serves the family's source
-- files from (package_changed_after_import.py): one whose folder differs, or is gone, is
-- changed_after_import, and source_change says what changed (the files added, removed and
-- changed, from file_listing) or that it is gone; a gone one a superuser confirmed as
-- deliberately gone is archived, its source_change keeping who, when and why. source_change is
-- set exactly in those two states. refusal is who refused a delivery, when and why, set exactly
-- in the state refused: a sign-out over a folder in that state freezes it. Mutable state: each
-- change of state is an event on the clinical audit chain system:import-inbox, which is the record.
CREATE TABLE import_deliveries (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    watch_root text NOT NULL,
    folder_path text NOT NULL,
    folder_name text NOT NULL,
    package_fingerprint text NOT NULL,
    marker_sha256 text,
    marker jsonb,
    run_id text,
    family_id text,
    project_id uuid,
    state text NOT NULL,
    issues jsonb DEFAULT '[]'::jsonb NOT NULL,
    warnings jsonb DEFAULT '[]'::jsonb NOT NULL,
    validation jsonb,
    manifest_text text,
    manifest_sha256 text,
    package jsonb,
    package_check jsonb,
    file_listing jsonb,
    source_change jsonb,
    refusal jsonb,
    origin text DEFAULT 'watched'::text NOT NULL,
    job_id uuid,
    missing_rounds integer DEFAULT 0 NOT NULL,
    first_seen_at timestamp with time zone DEFAULT now() NOT NULL,
    last_seen_at timestamp with time zone DEFAULT now() NOT NULL,
    state_changed_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT import_deliveries_pkey PRIMARY KEY (id),
    CONSTRAINT import_deliveries_origin_check CHECK ((origin = ANY (ARRAY['watched'::text, 'manual'::text]))),
    CONSTRAINT import_deliveries_fingerprint_check CHECK ((package_fingerprint ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT import_deliveries_marker_sha256_check CHECK (((marker_sha256 IS NULL) OR (marker_sha256 ~ '^[0-9a-f]{64}$'::text))),
    CONSTRAINT import_deliveries_manifest_check CHECK (((manifest_text IS NULL) = (manifest_sha256 IS NULL))),
    CONSTRAINT import_deliveries_state_check CHECK ((state = ANY (ARRAY['incomplete'::text, 'ready'::text, 'needs_attention'::text, 'queued'::text, 'imported'::text, 'failed'::text, 'refused'::text, 'superseded'::text, 'changed_after_import'::text, 'archived'::text, 'gone'::text]))),
    CONSTRAINT import_deliveries_source_change_check CHECK (((source_change IS NOT NULL) = (state = ANY (ARRAY['changed_after_import'::text, 'archived'::text])))),
    CONSTRAINT import_deliveries_refusal_check CHECK (((refusal IS NOT NULL) = (state = 'refused'::text))),
    CONSTRAINT import_deliveries_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE SET NULL,
    CONSTRAINT import_deliveries_job_id_fkey FOREIGN KEY (job_id) REFERENCES family_import_jobs(id) ON DELETE SET NULL
);

CREATE UNIQUE INDEX import_deliveries_folder_fingerprint_key ON import_deliveries USING btree (folder_path, package_fingerprint) WHERE (origin = 'watched'::text);
CREATE INDEX idx_import_deliveries_folder ON import_deliveries USING btree (folder_path, first_seen_at);
CREATE INDEX idx_import_deliveries_state ON import_deliveries USING btree (state, state_changed_at);
CREATE INDEX idx_import_deliveries_project_id ON import_deliveries USING btree (project_id) WHERE (project_id IS NOT NULL);
CREATE INDEX idx_import_deliveries_job_id ON import_deliveries USING btree (job_id) WHERE (job_id IS NOT NULL);

-- ---------------------------------------------------------------------------
-- family_package_deliveries
-- ---------------------------------------------------------------------------
-- The deliveries a family's package record names (families.metadata.package_imports, one record
-- per analysis: family_package_records.py): the delivery the analysis's data was last imported
-- from (delivery_id), its reference delivery (reference_delivery_id: the last import as a new
-- family or with overwrite, package_changed_after_import.py) and the mode of its last import.
-- One row per record that names a delivery, written from the record in the transaction that
-- writes it, and removed with it (link_package_record_deliveries): an import from a delivery,
-- and the import undone. The watcher follows each reference by it, and the delivery list finds
-- the update imports under a change by it, without reading every family's metadata.
CREATE TABLE family_package_deliveries (
    family_id uuid NOT NULL,
    analysis text NOT NULL,
    delivery_id uuid NOT NULL,
    reference_delivery_id uuid NOT NULL,
    import_mode text NOT NULL,
    CONSTRAINT family_package_deliveries_pkey PRIMARY KEY (family_id, analysis),
    CONSTRAINT family_package_deliveries_import_mode_check CHECK ((import_mode = ANY (ARRAY['new_family'::text, 'update'::text, 'overwrite'::text]))),
    CONSTRAINT family_package_deliveries_family_id_fkey FOREIGN KEY (family_id) REFERENCES families(id) ON DELETE CASCADE,
    CONSTRAINT family_package_deliveries_delivery_id_fkey FOREIGN KEY (delivery_id) REFERENCES import_deliveries(id) ON DELETE RESTRICT,
    CONSTRAINT family_package_deliveries_reference_delivery_id_fkey FOREIGN KEY (reference_delivery_id) REFERENCES import_deliveries(id) ON DELETE RESTRICT
);

CREATE INDEX idx_family_package_deliveries_delivery ON family_package_deliveries USING btree (delivery_id);
CREATE INDEX idx_family_package_deliveries_reference ON family_package_deliveries USING btree (reference_delivery_id);

-- ---------------------------------------------------------------------------
-- A correction of a delivery's package, made in CoGA before it is approved
-- (import_delivery_revisions.py): append-only, one row per revision of a delivery, numbered from
-- 1. The pipeline's file is never changed (import_deliveries.marker); a revision keeps what it
-- changed (changes: each field's path, its value before and after, and the kind of field), the
-- reason, who made it and when, and the whole package after it with that package's SHA-256
-- (base_sha256: the package it was made on). The import reads the latest. Each revision is also
-- an event on the clinical audit chain system:import-inbox. The trigger in 04_traceability.sql
-- refuses UPDATE and DELETE, but for the ON DELETE SET NULL of created_by.
CREATE TABLE import_delivery_revisions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    delivery_id uuid NOT NULL,
    revision integer NOT NULL,
    base_sha256 text NOT NULL,
    package jsonb NOT NULL,
    package_sha256 text NOT NULL,
    changes jsonb NOT NULL,
    reason text NOT NULL,
    created_by uuid,
    created_by_name text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT import_delivery_revisions_pkey PRIMARY KEY (id),
    CONSTRAINT import_delivery_revisions_delivery_revision_key UNIQUE (delivery_id, revision),
    CONSTRAINT import_delivery_revisions_revision_check CHECK ((revision >= 1)),
    CONSTRAINT import_delivery_revisions_sha256_check CHECK (((base_sha256 ~ '^[0-9a-f]{64}$'::text) AND (package_sha256 ~ '^[0-9a-f]{64}$'::text))),
    CONSTRAINT import_delivery_revisions_reason_check CHECK (((char_length(reason) >= 1) AND (char_length(reason) <= 2000))),
    CONSTRAINT import_delivery_revisions_delivery_id_fkey FOREIGN KEY (delivery_id) REFERENCES import_deliveries(id) ON DELETE RESTRICT,
    CONSTRAINT import_delivery_revisions_created_by_fkey FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE SET NULL
);

-- ---------------------------------------------------------------------------
-- individual_hpo
-- ---------------------------------------------------------------------------
CREATE TABLE individual_hpo (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    family_id uuid NOT NULL,
    sample_id uuid NOT NULL,
    hpo_id text NOT NULL,
    status text NOT NULL,
    onset text,
    evidence text,
    source text DEFAULT 'manual'::text NOT NULL,
    note text,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    updated_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT individual_hpo_pkey PRIMARY KEY (id),
    CONSTRAINT individual_hpo_family_id_sample_id_hpo_id_status_key UNIQUE (family_id, sample_id, hpo_id, status),
    CONSTRAINT individual_hpo_status_check CHECK ((status = ANY (ARRAY['present'::text, 'absent'::text, 'unknown'::text]))),
    CONSTRAINT individual_hpo_family_id_fkey FOREIGN KEY (family_id) REFERENCES families(id) ON DELETE CASCADE,
    CONSTRAINT individual_hpo_sample_id_fkey FOREIGN KEY (sample_id) REFERENCES samples(id) ON DELETE CASCADE,
    CONSTRAINT individual_hpo_hpo_id_fkey FOREIGN KEY (hpo_id) REFERENCES hpo_term(hpo_id) ON DELETE RESTRICT
);

CREATE INDEX idx_individual_hpo_sample_id ON individual_hpo USING btree (sample_id);
CREATE INDEX idx_individual_hpo_hpo_id ON individual_hpo USING btree (hpo_id);


-- ---------------------------------------------------------------------------
-- repeat_expansions
-- ---------------------------------------------------------------------------
CREATE TABLE repeat_expansions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    sample_id uuid NOT NULL,
    family_id uuid NOT NULL,
    assembly_id uuid,
    source text DEFAULT 'trgt'::text NOT NULL,
    locus_id text NOT NULL,
    gene text NOT NULL,
    display_name text NOT NULL,
    disease text NOT NULL,
    inheritance text,
    chr text NOT NULL,
    start bigint NOT NULL,
    "end" bigint NOT NULL,
    motif text,
    motifs jsonb DEFAULT '[]'::jsonb NOT NULL,
    motif_index integer DEFAULT 0 NOT NULL,
    genotype text DEFAULT './.'::text NOT NULL,
    allele_count integer DEFAULT 0 NOT NULL,
    alleles jsonb DEFAULT '[]'::jsonb NOT NULL,
    warning_min integer,
    pathogenic_min integer,
    status text DEFAULT 'unknown'::text NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    uploaded_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT repeat_expansions_pkey PRIMARY KEY (id),
    CONSTRAINT repeat_expansions_status_check CHECK ((status = ANY (ARRAY['normal'::text, 'review'::text, 'not_assessed'::text, 'intermediate'::text, 'premutation'::text, 'pathogenic'::text, 'unknown'::text]))),
    CONSTRAINT repeat_expansions_assembly_id_fkey FOREIGN KEY (assembly_id) REFERENCES assemblies(id) ON DELETE SET NULL,
    CONSTRAINT repeat_expansions_family_id_fkey FOREIGN KEY (family_id) REFERENCES families(id) ON DELETE CASCADE,
    CONSTRAINT repeat_expansions_sample_id_fkey FOREIGN KEY (sample_id) REFERENCES samples(id) ON DELETE CASCADE
);

CREATE INDEX idx_repeat_expansions_family_region ON repeat_expansions USING btree (family_id, chr, start);
CREATE INDEX idx_repeat_expansions_locus ON repeat_expansions USING btree (locus_id, gene);
CREATE INDEX idx_repeat_expansions_sample ON repeat_expansions USING btree (sample_id, source);
CREATE INDEX idx_repeat_expansions_assembly_id ON repeat_expansions USING btree (assembly_id) WHERE (assembly_id IS NOT NULL);

-- ---------------------------------------------------------------------------
-- sample_paraphase_results
-- ---------------------------------------------------------------------------
CREATE TABLE sample_paraphase_results (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    sample_id uuid NOT NULL,
    family_id uuid NOT NULL,
    assembly_id uuid,
    gene_symbol text NOT NULL,
    total_cn integer,
    gene_cn integer,
    highest_total_cn integer,
    sample_sex text,
    phase_region text,
    region_depth jsonb DEFAULT '{}'::jsonb NOT NULL,
    genome_depth double precision,
    payload jsonb NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    uploaded_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT sample_paraphase_results_pkey PRIMARY KEY (id),
    CONSTRAINT sample_paraphase_results_sample_id_gene_symbol_key UNIQUE (sample_id, gene_symbol),
    CONSTRAINT sample_paraphase_results_assembly_id_fkey FOREIGN KEY (assembly_id) REFERENCES assemblies(id) ON DELETE SET NULL,
    CONSTRAINT sample_paraphase_results_family_id_fkey FOREIGN KEY (family_id) REFERENCES families(id) ON DELETE CASCADE,
    CONSTRAINT sample_paraphase_results_sample_id_fkey FOREIGN KEY (sample_id) REFERENCES samples(id) ON DELETE CASCADE
);

CREATE INDEX idx_sample_paraphase_results_family_gene ON sample_paraphase_results USING btree (family_id, gene_symbol);
CREATE INDEX idx_sample_paraphase_results_assembly_id ON sample_paraphase_results USING btree (assembly_id) WHERE (assembly_id IS NOT NULL);

-- ---------------------------------------------------------------------------
-- sample_gene_depths
-- ---------------------------------------------------------------------------
-- A sample's depth over each gene's exons, read at import from the per-region depth its package's
-- QC delivered (gene_depth): one row per sample and analysis, the key of the analysis's package
-- record. `genes` holds, by the gene's symbol, its mean, lowest and highest region depth and its
-- measured and all exon bases, for each gene with a measured base.
CREATE TABLE sample_gene_depths (
    sample_id uuid NOT NULL,
    family_id uuid NOT NULL,
    analysis text NOT NULL,
    filename text NOT NULL,
    -- The median length of the regions that lie over exons.
    region_length bigint NOT NULL,
    genes jsonb NOT NULL,
    uploaded_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT sample_gene_depths_pkey PRIMARY KEY (sample_id, analysis),
    CONSTRAINT sample_gene_depths_family_id_fkey FOREIGN KEY (family_id) REFERENCES families(id) ON DELETE CASCADE,
    CONSTRAINT sample_gene_depths_sample_id_fkey FOREIGN KEY (sample_id) REFERENCES samples(id) ON DELETE CASCADE
);

CREATE INDEX idx_sample_gene_depths_family_id ON sample_gene_depths USING btree (family_id);

-- ---------------------------------------------------------------------------
-- nipt_artifact_variants
-- ---------------------------------------------------------------------------
CREATE TABLE nipt_artifact_variants (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    assembly_id uuid NOT NULL,
    assay_key text DEFAULT 'nipt_cfdna'::text NOT NULL,
    variant_id text NOT NULL,
    recurrence_count integer DEFAULT 0 NOT NULL,
    source text DEFAULT 'curated'::text NOT NULL,
    label text,
    created_by uuid,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    updated_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT nipt_artifact_variants_pkey PRIMARY KEY (id),
    CONSTRAINT nipt_artifact_variants_assembly_id_assay_key_variant_id_key UNIQUE (assembly_id, assay_key, variant_id),
    CONSTRAINT nipt_artifact_variants_source_check CHECK ((source = ANY (ARRAY['curated'::text, 'auto'::text]))),
    CONSTRAINT nipt_artifact_variants_assembly_id_fkey FOREIGN KEY (assembly_id) REFERENCES assemblies(id) ON DELETE CASCADE,
    CONSTRAINT nipt_artifact_variants_created_by_fkey FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE SET NULL
);


-- ---------------------------------------------------------------------------
-- sample_interval_track_sources
-- ---------------------------------------------------------------------------
CREATE TABLE sample_interval_track_sources (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    sample_id uuid NOT NULL,
    family_id uuid NOT NULL,
    assembly_id uuid,
    track_type text NOT NULL,
    source text DEFAULT 'web'::text NOT NULL,
    filename text DEFAULT ''::text NOT NULL,
    row_count bigint DEFAULT 0 NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    uploaded_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT sample_interval_track_sources_pkey PRIMARY KEY (id),
    CONSTRAINT sample_interval_track_sources_sample_id_track_type_source_f_key UNIQUE (sample_id, track_type, source, filename),
    CONSTRAINT sample_interval_track_sources_track_type_check CHECK ((track_type = ANY (ARRAY['coverage'::text, 'apcad'::text, 'apcad_pcf'::text, 'segments'::text, 'haplotype'::text, 'target_coverage'::text, 'apcad_segregation'::text]))),
    CONSTRAINT sample_interval_track_sources_assembly_id_fkey FOREIGN KEY (assembly_id) REFERENCES assemblies(id) ON DELETE SET NULL,
    CONSTRAINT sample_interval_track_sources_family_id_fkey FOREIGN KEY (family_id) REFERENCES families(id) ON DELETE CASCADE,
    CONSTRAINT sample_interval_track_sources_sample_id_fkey FOREIGN KEY (sample_id) REFERENCES samples(id) ON DELETE CASCADE
);

CREATE INDEX idx_sample_interval_track_sources_family_type ON sample_interval_track_sources USING btree (family_id, track_type);
CREATE INDEX idx_sample_interval_track_sources_assembly_id ON sample_interval_track_sources USING btree (assembly_id) WHERE (assembly_id IS NOT NULL);

-- ---------------------------------------------------------------------------
-- small_variant_reviews
-- ---------------------------------------------------------------------------
-- A review is one analysis's (services/analysis_reviews.py): analysis is the family's
-- analysis it was made in, by its key (families.metadata analyses: one pregnancy's NIPT is
-- monogenic_nipt:ZW1), '' for one made while the family
-- held none. A variant has a review per analysis that reviewed it; a review stored under no
-- analysis the family holds is read by each analysis that has none of its own.
CREATE TABLE small_variant_reviews (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    family_id uuid NOT NULL,
    analysis text NOT NULL,
    variant_key bigint,
    variant_id text,
    -- The variant's alleles in their minimal form (clickhouse_variant_ids.record_alleles):
    -- the same for a variant however a VCF writes it, which its ID is not. Another family's
    -- review of the variant is found by it (earlier_classifications.py).
    alleles text NOT NULL,
    classification text,
    tags jsonb DEFAULT '[]'::jsonb NOT NULL,
    tag_metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    note text,
    -- Who wrote the note and when (review_pg_utils._note_authorship), set exactly when
    -- the note is: a save that writes or changes the note records itself, one that keeps
    -- it keeps them.
    note_updated_by text,
    note_updated_at timestamp with time zone,
    compound_het_group_id text,
    compound_het_partner_variant_ids jsonb DEFAULT '[]'::jsonb NOT NULL,
    compound_het_gene text,
    compound_het_gene_id text,
    compound_het_classification text,
    compound_het_tags jsonb DEFAULT '[]'::jsonb NOT NULL,
    compound_het_tag_metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    compound_het_note text,
    compound_het_phase_status text,
    compound_het_updated_by text,
    compound_het_updated_at timestamp with time zone,
    updated_by text NOT NULL,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    updated_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    acmg jsonb,
    acmg_point_total integer,
    acmg_class text,
    acmg_evidence_snapshot jsonb,
    -- The condition the classification is for, by name and ontology ID, and its inheritance
    -- (schemas ClassifiedFor); NULL when the reviewer named none, and for a review without a class.
    classified_for jsonb,
    -- Who gave the review the class, scoring and condition it holds, and when
    -- (review_pg_utils.classification_authorship): a save that leaves them keeps both; NULL
    -- for a review with neither a class nor a scoring.
    classified_by text,
    classified_at timestamp with time zone,
    CONSTRAINT small_variant_reviews_pkey PRIMARY KEY (id),
    CONSTRAINT small_variant_reviews_classified_check CHECK (((classified_by IS NULL) = (classified_at IS NULL))),
    CONSTRAINT small_variant_reviews_note_author_check CHECK ((((note IS NULL) = (note_updated_by IS NULL)) AND ((note IS NULL) = (note_updated_at IS NULL)))),
    CONSTRAINT small_variant_reviews_family_id_fkey FOREIGN KEY (family_id) REFERENCES families(id) ON DELETE CASCADE
);

CREATE INDEX idx_small_variant_reviews_family ON small_variant_reviews USING btree (family_id);
CREATE UNIQUE INDEX idx_small_variant_reviews_family_variant_id ON small_variant_reviews USING btree (family_id, analysis, variant_id) WHERE (variant_id IS NOT NULL);
CREATE UNIQUE INDEX idx_small_variant_reviews_family_variant_key ON small_variant_reviews USING btree (family_id, analysis, variant_key) WHERE (variant_key IS NOT NULL);
-- The Variant Explorer reads a page's reviews by variant_id across the families of its projects
-- (variant_explorer_service._review_display_map): the unique index above leads with family_id,
-- so without this one that read scans the table.
CREATE INDEX idx_small_variant_reviews_variant_id ON small_variant_reviews USING btree (variant_id) WHERE (variant_id IS NOT NULL);
CREATE INDEX idx_small_variant_reviews_alleles ON small_variant_reviews USING btree (alleles);

-- ---------------------------------------------------------------------------
-- small_variant_filter_presets
-- ---------------------------------------------------------------------------
-- A small-variant preset is its owner's, reusable in every family they can open. The owner is
-- the account (owner_id), whose deletion deletes its presets; owner is the account's
-- user name when the preset was last saved, shown with it, as a Microsoft sign-in may change
-- the user name later.
CREATE TABLE small_variant_filter_presets (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    owner text NOT NULL,
    owner_id uuid NOT NULL,
    name text NOT NULL,
    description text,
    filters jsonb DEFAULT '{}'::jsonb NOT NULL,
    sample_filters jsonb DEFAULT '{}'::jsonb NOT NULL,
    sample_templates jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    updated_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT small_variant_filter_presets_pkey PRIMARY KEY (id),
    CONSTRAINT small_variant_filter_presets_owner_id_fkey FOREIGN KEY (owner_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE UNIQUE INDEX idx_small_variant_filter_presets_unique ON small_variant_filter_presets USING btree (owner_id, name);

-- ---------------------------------------------------------------------------
-- small_variant_tag_definitions
-- ---------------------------------------------------------------------------
-- A tag is never removed: its key stays on the reviews, signed records and audit events that
-- hold it. A delete deactivates it. A project's deletion deactivates the project's tags, then
-- detaches them (project_id SET NULL): such a tag stays a project tag, inactive, so no reader
-- lists it as global, and its key stays taken.
CREATE TABLE small_variant_tag_definitions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    key text NOT NULL,
    label text NOT NULL,
    description text,
    scope text DEFAULT 'global'::text NOT NULL,
    project_id uuid,
    "group" text DEFAULT 'custom'::text NOT NULL,
    color text DEFAULT '#5b6b79'::text NOT NULL,
    sort_order integer DEFAULT 500 NOT NULL,
    created_by text NOT NULL,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    updated_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    CONSTRAINT small_variant_tag_definitions_pkey PRIMARY KEY (id),
    CONSTRAINT small_variant_tag_definitions_key_key UNIQUE (key),
    CONSTRAINT small_variant_tag_definitions_group_check CHECK (("group" = ANY (ARRAY['collaboration'::text, 'classification'::text, 'custom'::text]))),
    CONSTRAINT small_variant_tag_definitions_scope_check CHECK ((scope = ANY (ARRAY['global'::text, 'project'::text]))),
    CONSTRAINT small_variant_tag_definitions_scope_project_check CHECK ((((scope = 'global'::text) AND (project_id IS NULL)) OR ((scope = 'project'::text) AND ((project_id IS NOT NULL) OR (NOT is_active))))),
    CONSTRAINT small_variant_tag_definitions_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE SET NULL
);

-- ---------------------------------------------------------------------------
-- small_variant_tag_definition_project_links
-- ---------------------------------------------------------------------------
CREATE TABLE small_variant_tag_definition_project_links (
    tag_id uuid NOT NULL,
    project_id uuid NOT NULL,
    CONSTRAINT small_variant_tag_definition_project_links_pkey PRIMARY KEY (tag_id, project_id),
    CONSTRAINT small_variant_tag_definition_project_links_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
    CONSTRAINT small_variant_tag_definition_project_links_tag_id_fkey FOREIGN KEY (tag_id) REFERENCES small_variant_tag_definitions(id) ON DELETE CASCADE
);

-- ---------------------------------------------------------------------------
-- structural_variant_reviews
-- ---------------------------------------------------------------------------
-- One analysis's review of a structural variant, as small_variant_reviews.analysis.
CREATE TABLE structural_variant_reviews (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    family_id uuid NOT NULL,
    analysis text NOT NULL,
    variant_id text,
    classification text,
    tags jsonb DEFAULT '[]'::jsonb NOT NULL,
    tag_metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    note text,
    note_updated_by text,
    note_updated_at timestamp with time zone,
    updated_by text NOT NULL,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    updated_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    cnv_acmg jsonb,
    cnv_point_total double precision,
    cnv_class text,
    -- The evidence a CNV (ClinGen) classification rested on, frozen when it was saved
    -- (services/structural_variant_evidence.py); NULL when the scoring was saved without
    -- it. The sign-out drift gate compares it with the SV as it is now.
    cnv_evidence_snapshot jsonb,
    -- As small_variant_reviews' columns of these names.
    classified_for jsonb,
    classified_by text,
    classified_at timestamp with time zone,
    CONSTRAINT structural_variant_reviews_pkey PRIMARY KEY (id),
    CONSTRAINT structural_variant_reviews_classified_check CHECK (((classified_by IS NULL) = (classified_at IS NULL))),
    CONSTRAINT structural_variant_reviews_note_author_check CHECK ((((note IS NULL) = (note_updated_by IS NULL)) AND ((note IS NULL) = (note_updated_at IS NULL)))),
    CONSTRAINT structural_variant_reviews_family_id_fkey FOREIGN KEY (family_id) REFERENCES families(id) ON DELETE CASCADE
);

CREATE INDEX idx_structural_variant_reviews_family ON structural_variant_reviews USING btree (family_id);
CREATE UNIQUE INDEX idx_structural_variant_reviews_family_variant_id ON structural_variant_reviews USING btree (family_id, analysis, variant_id) WHERE (variant_id IS NOT NULL);

-- ---------------------------------------------------------------------------
-- repeat_expansion_reviews / paraphase_reviews
-- ---------------------------------------------------------------------------
-- The analyst's review of a repeat locus and of a Paraphase region, one per family and
-- assembly (docs/repeat-paraphase-review-design.md, B1): tags, a note and a classification on
-- the scale of its type (B4), beside CoGA's automatic status, which it never changes. The key
-- is the catalogue's locus_id (a TRGT TRID) or Paraphase's region key (gene_symbol), which a
-- re-import keeps, with the family's assembly, so a review made on one assembly never reads
-- as one of another's calls. evidence_snapshot freezes the calls the classification or the
-- Report tag rests on (finding_review_pg.py); the sign-out compares it with the calls as they
-- are then. Each change is a clinical audit event (modality "repeat" / "paraphase").
CREATE TABLE repeat_expansion_reviews (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    family_id uuid NOT NULL,
    assembly_id uuid NOT NULL,
    locus_id text NOT NULL,
    classification text,
    tags jsonb DEFAULT '[]'::jsonb NOT NULL,
    tag_metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    note text,
    note_updated_by text,
    note_updated_at timestamp with time zone,
    evidence_snapshot jsonb,
    updated_by text NOT NULL,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    updated_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT repeat_expansion_reviews_pkey PRIMARY KEY (id),
    CONSTRAINT repeat_expansion_reviews_note_author_check CHECK ((((note IS NULL) = (note_updated_by IS NULL)) AND ((note IS NULL) = (note_updated_at IS NULL)))),
    CONSTRAINT repeat_expansion_reviews_classification_check CHECK ((classification IS NULL) OR (classification = ANY (ARRAY['pathogenic_expansion'::text, 'reduced_penetrance'::text, 'premutation'::text, 'intermediate'::text, 'normal'::text, 'uncertain'::text]))),
    CONSTRAINT repeat_expansion_reviews_family_id_fkey FOREIGN KEY (family_id) REFERENCES families(id) ON DELETE CASCADE,
    CONSTRAINT repeat_expansion_reviews_assembly_id_fkey FOREIGN KEY (assembly_id) REFERENCES assemblies(id) ON DELETE CASCADE
);

CREATE UNIQUE INDEX idx_repeat_expansion_reviews_key ON repeat_expansion_reviews USING btree (family_id, assembly_id, locus_id);

CREATE TABLE paraphase_reviews (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    family_id uuid NOT NULL,
    assembly_id uuid NOT NULL,
    gene_symbol text NOT NULL,
    classification text,
    tags jsonb DEFAULT '[]'::jsonb NOT NULL,
    tag_metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    note text,
    note_updated_by text,
    note_updated_at timestamp with time zone,
    evidence_snapshot jsonb,
    updated_by text NOT NULL,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    updated_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT paraphase_reviews_pkey PRIMARY KEY (id),
    CONSTRAINT paraphase_reviews_note_author_check CHECK ((((note IS NULL) = (note_updated_by IS NULL)) AND ((note IS NULL) = (note_updated_at IS NULL)))),
    CONSTRAINT paraphase_reviews_classification_check CHECK ((classification IS NULL) OR (classification = ANY (ARRAY['affected'::text, 'carrier'::text, 'risk_allele'::text, 'normal'::text, 'uncertain'::text]))),
    CONSTRAINT paraphase_reviews_family_id_fkey FOREIGN KEY (family_id) REFERENCES families(id) ON DELETE CASCADE,
    CONSTRAINT paraphase_reviews_assembly_id_fkey FOREIGN KEY (assembly_id) REFERENCES assemblies(id) ON DELETE CASCADE
);

CREATE UNIQUE INDEX idx_paraphase_reviews_key ON paraphase_reviews USING btree (family_id, assembly_id, gene_symbol);

-- ---------------------------------------------------------------------------
-- cnipt_target_assessments
-- ---------------------------------------------------------------------------
-- The analyst's assessment of a conventional NIPT's target (an autosome, the sex chromosomes or
-- the segmental CNVs), one per maternal plasma and target, beside the automatic result, which it
-- never changes. assessed_verdict and assessed_reasons are the result it was made of: a target
-- whose result is another one now is asked for again at sign-out (cnipt_assessment_pg.py). Each
-- change is a clinical audit event (modality "cnipt").
CREATE TABLE cnipt_target_assessments (
    family_id uuid NOT NULL,
    sample_id uuid NOT NULL,
    target text NOT NULL,
    assessment text NOT NULL,
    note text,
    assessed_verdict text NOT NULL,
    assessed_reasons jsonb NOT NULL,
    updated_by text NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT cnipt_target_assessments_pkey PRIMARY KEY (sample_id, target),
    CONSTRAINT cnipt_target_assessments_assessment_check CHECK ((assessment = ANY (ARRAY['agreed'::text, 'maternal_or_mosaic'::text, 'technical_artifact'::text, 'repeat_needed'::text]))),
    CONSTRAINT cnipt_target_assessments_note_check CHECK (((assessment = 'agreed'::text) OR (note IS NOT NULL))),
    CONSTRAINT cnipt_target_assessments_family_id_fkey FOREIGN KEY (family_id) REFERENCES families(id) ON DELETE CASCADE,
    CONSTRAINT cnipt_target_assessments_sample_id_fkey FOREIGN KEY (sample_id) REFERENCES samples(id) ON DELETE CASCADE
);

CREATE INDEX idx_cnipt_target_assessments_family ON cnipt_target_assessments USING btree (family_id);

-- ---------------------------------------------------------------------------
-- pgt_embryo_conclusions
-- ---------------------------------------------------------------------------
-- The analyst's conclusion of a PGT embryo, one per embryo sample, beside CoGA's calls, which it
-- never changes: results holds the genetic result concluded at each indication with the call it
-- was made beside, chromosomes what was read on the embryo's tracks. made_of is what CoGA read of
-- the embryo then: an embryo it reads otherwise now is asked for again at sign-out
-- (pgt_conclusion_pg.py). Each change is a clinical audit event (modality "pgt").
CREATE TABLE pgt_embryo_conclusions (
    family_id uuid NOT NULL,
    sample_id uuid NOT NULL,
    results jsonb NOT NULL,
    chromosomes text NOT NULL,
    note text,
    made_of jsonb NOT NULL,
    updated_by text NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT pgt_embryo_conclusions_pkey PRIMARY KEY (sample_id),
    CONSTRAINT pgt_embryo_conclusions_chromosomes_check CHECK ((chromosomes = ANY (ARRAY['no_abnormality_seen'::text, 'abnormal'::text, 'not_assessable'::text, 'mosaic_low'::text, 'mosaic_high'::text, 'not_requested'::text]))),
    CONSTRAINT pgt_embryo_conclusions_note_check CHECK (((chromosomes = ANY (ARRAY['no_abnormality_seen'::text, 'not_requested'::text])) OR (note IS NOT NULL))),
    CONSTRAINT pgt_embryo_conclusions_family_id_fkey FOREIGN KEY (family_id) REFERENCES families(id) ON DELETE CASCADE,
    CONSTRAINT pgt_embryo_conclusions_sample_id_fkey FOREIGN KEY (sample_id) REFERENCES samples(id) ON DELETE CASCADE
);

CREATE INDEX idx_pgt_embryo_conclusions_family ON pgt_embryo_conclusions USING btree (family_id);

-- ---------------------------------------------------------------------------
-- structural_variant_filter_presets
-- ---------------------------------------------------------------------------
-- A structural-variant preset is its owner's, for one family or reusable. The owner is the
-- account (owner_id), whose deletion deletes its presets; owner is the account's user
-- name when the preset was last saved, shown with it (as for small_variant_filter_presets).
CREATE TABLE structural_variant_filter_presets (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    family_id uuid,
    scope text NOT NULL,
    owner text NOT NULL,
    owner_id uuid NOT NULL,
    name text NOT NULL,
    description text,
    filters jsonb DEFAULT '{}'::jsonb NOT NULL,
    sample_filters jsonb DEFAULT '{}'::jsonb NOT NULL,
    sample_templates jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    updated_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT structural_variant_filter_presets_pkey PRIMARY KEY (id),
    CONSTRAINT structural_variant_filter_presets_scope_check CHECK ((scope = ANY (ARRAY['family'::text, 'global'::text]))),
    CONSTRAINT structural_variant_filter_presets_family_id_fkey FOREIGN KEY (family_id) REFERENCES families(id) ON DELETE CASCADE,
    CONSTRAINT structural_variant_filter_presets_owner_id_fkey FOREIGN KEY (owner_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE UNIQUE INDEX idx_structural_variant_filter_presets_unique ON structural_variant_filter_presets USING btree (COALESCE(family_id, '00000000-0000-0000-0000-000000000000'::uuid), scope, owner_id, name);
CREATE INDEX idx_structural_variant_filter_presets_family_id ON structural_variant_filter_presets USING btree (family_id) WHERE (family_id IS NOT NULL);
CREATE INDEX idx_structural_variant_filter_presets_owner_id ON structural_variant_filter_presets USING btree (owner_id);

-- ---------------------------------------------------------------------------
-- family_sv_gene_index_status
-- ---------------------------------------------------------------------------
-- A family's SV→gene index (sv_gene_index_service) and what it was built from. Deleting the row
-- deletes the index's rows below.
CREATE TABLE family_sv_gene_index_status (
    family_id uuid NOT NULL,
    -- The family's storage-level SV data version (ClickHouse SV/family_data_version) the index was
    -- built from. Any SV insert, delete or restore moves it, and a read that finds it moved
    -- rebuilds the index; NULL: no SV of the family was ever written.
    sv_data_version text,
    -- The assembly's gene reference the genes were read from: how many loads of it are recorded
    -- (reference_dataset_imports) and when the last was.
    gene_reference text NOT NULL,
    computed_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT family_sv_gene_index_status_pkey PRIMARY KEY (family_id),
    CONSTRAINT family_sv_gene_index_status_family_id_fkey FOREIGN KEY (family_id) REFERENCES families(id) ON DELETE CASCADE
);

-- ---------------------------------------------------------------------------
-- family_sv_gene_index_svs
-- ---------------------------------------------------------------------------
-- Each SV of the index once, with its calls, however many genes it overlaps.
CREATE TABLE family_sv_gene_index_svs (
    family_id uuid NOT NULL,
    sv_number integer NOT NULL,
    sv jsonb NOT NULL,
    CONSTRAINT family_sv_gene_index_svs_pkey PRIMARY KEY (family_id, sv_number),
    CONSTRAINT family_sv_gene_index_svs_family_id_fkey FOREIGN KEY (family_id) REFERENCES family_sv_gene_index_status(family_id) ON DELETE CASCADE
);

-- ---------------------------------------------------------------------------
-- family_sv_gene_index
-- ---------------------------------------------------------------------------
-- A row per gene and SV that overlaps it, with the exons or introns it overlaps.
CREATE TABLE family_sv_gene_index (
    family_id uuid NOT NULL,
    gene_symbol text NOT NULL,
    sv_number integer NOT NULL,
    overlap jsonb NOT NULL,
    CONSTRAINT family_sv_gene_index_pkey PRIMARY KEY (family_id, gene_symbol, sv_number),
    CONSTRAINT family_sv_gene_index_family_id_fkey FOREIGN KEY (family_id) REFERENCES family_sv_gene_index_status(family_id) ON DELETE CASCADE
);

-- ---------------------------------------------------------------------------
-- family_variant_ranking_cache
-- ---------------------------------------------------------------------------
CREATE TABLE family_variant_ranking_cache (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    family_id uuid NOT NULL,
    inputs_hash text NOT NULL,
    total integer NOT NULL,
    total_is_estimated boolean DEFAULT false NOT NULL,
    ranking_truncated boolean DEFAULT false NOT NULL,
    ranking jsonb NOT NULL,
    provenance jsonb DEFAULT '{}'::jsonb NOT NULL,
    computed_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    base_hash text,
    panel_id text,
    CONSTRAINT family_variant_ranking_cache_pkey PRIMARY KEY (id),
    CONSTRAINT family_variant_ranking_cache_family_id_inputs_hash_key UNIQUE (family_id, inputs_hash),
    CONSTRAINT family_variant_ranking_cache_family_id_fkey FOREIGN KEY (family_id) REFERENCES families(id) ON DELETE CASCADE
);

CREATE INDEX idx_family_variant_ranking_cache_base ON family_variant_ranking_cache USING btree (family_id, base_hash);
CREATE INDEX idx_family_variant_ranking_cache_recent ON family_variant_ranking_cache USING btree (family_id, computed_at DESC);

-- ---------------------------------------------------------------------------
-- qc_threshold_profiles / qc_thresholds (admin-managed sequencing-QC cut-offs)
--
-- Thresholds are grouped into named profiles because a single set cannot serve
-- more than one assay: ~18x mean depth is normal for PacBio HiFi WGS and a hard
-- failure on a 100x panel, so one global cut-off would misflag constantly. A
-- family resolves to the profile named in families.metadata->>'qc_profile', and
-- to the profile flagged is_default otherwise.
--
-- The *metric catalogue* (which metrics exist, their units, and whether a low or
-- a high value is the bad one) lives in code — backend/app/services/qc_threshold_service.py
-- QC_METRICS — because it is determined by what the QC parsers emit, not by
-- configuration. Only the cut-off values are admin-settable, which is also what
-- keeps an operator from inverting a comparison direction by accident.
-- ---------------------------------------------------------------------------
CREATE TABLE qc_threshold_profiles (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    key text NOT NULL,
    label text NOT NULL,
    description text,
    is_default boolean DEFAULT false NOT NULL,
    sort_order integer DEFAULT 500 NOT NULL,
    created_by uuid,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    updated_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT qc_threshold_profiles_pkey PRIMARY KEY (id),
    CONSTRAINT qc_threshold_profiles_key_key UNIQUE (key),
    CONSTRAINT qc_threshold_profiles_created_by_fkey FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE SET NULL
);

-- At most one default profile, so threshold resolution is never ambiguous.
CREATE UNIQUE INDEX qc_threshold_profiles_one_default
    ON qc_threshold_profiles ((is_default)) WHERE is_default;

CREATE TABLE qc_thresholds (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    profile_id uuid NOT NULL,
    metric_key text NOT NULL,
    -- Either bound may be null: a metric can carry only a warning, only an error,
    -- or (both null) be listed without gating anything.
    warn_value double precision,
    error_value double precision,
    -- Written through from the code catalogue at save time; never read for evaluation.
    -- It is here for legibility: a threshold row that outlives the code version that
    -- wrote it must still be interpretable as a cut-off without checking out that
    -- commit, which is what an IVDR audit of a historical configuration needs.
    direction text DEFAULT 'lower_is_worse'::text NOT NULL,
    updated_by uuid,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    updated_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT qc_thresholds_pkey PRIMARY KEY (id),
    CONSTRAINT qc_thresholds_direction_check
        CHECK ((direction = ANY (ARRAY['lower_is_worse'::text, 'higher_is_worse'::text]))),
    CONSTRAINT qc_thresholds_profile_metric_key UNIQUE (profile_id, metric_key),
    CONSTRAINT qc_thresholds_profile_id_fkey FOREIGN KEY (profile_id) REFERENCES qc_threshold_profiles(id) ON DELETE CASCADE,
    CONSTRAINT qc_thresholds_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES users(id) ON DELETE SET NULL
);


-- Seed profiles only. The cut-off VALUES are deliberately not seeded: they are a
-- clinical decision for the lab, and shipping invented numbers would make an
-- unreviewed cut-off look authoritative. An empty profile gates nothing, so the
-- QC chip stays neutral until a threshold is entered in the admin page.
INSERT INTO qc_threshold_profiles (key, label, description, is_default, sort_order) VALUES
    ('default', 'Default', 'Applies to any family that does not name a profile.', true, 10),
    ('long_read_wgs', 'Long-read WGS', 'PacBio HiFi / ONT whole-genome runs.', false, 20),
    -- Judged on its depth over the targets (depth.target_mean_depth): its genome-wide depth,
    -- well below 1x, is not read.
    ('long_read_adaptive_sampling', 'Long-read adaptive sampling', 'ONT adaptive sampling over a target set (targeted genes and chrM).', false, 25),
    ('short_read_wgs', 'Short-read WGS', 'Illumina whole-genome runs.', false, 30),
    ('short_read_panel', 'Short-read panel', 'Targeted panels, where expected depth is far higher.', false, 40),
    -- Assays whose adequacy is judged on a different footing entirely: NIPT works
    -- from a low-depth cell-free fraction, and PGT from a handful of amplified
    -- cells. Reusing a WGS depth cut-off on either would report every run as
    -- inadequate. Seeded empty, like every other profile -- the values are the
    -- laboratory's to agree.
    ('nipt_monogenic', 'Monogenic NIPT', 'Cell-free DNA, monogenic (single-gene) NIPT.', false, 50),
    -- The conventional NIPT's result rule reads its bounds here (cnipt_result.py); until QA
    -- sets one, the rule applies its provisional value and says so in every result.
    ('nipt_conventional', 'Conventional NIPT', 'Cell-free DNA, genome-wide copy number (ccnv): the bounds of the result rule.', false, 55),
    ('pgt', 'PGT', 'Preimplantation genetic testing on amplified embryo biopsies.', false, 60)
ON CONFLICT (key) DO NOTHING;

-- ---------------------------------------------------------------------------
-- qc_threshold_changes (append-only record of every cut-off edit)
--
-- A QC cut-off decides whether the device reports a run as inadequate, so an edit
-- has to be attributable and reconstructable. The HTTP request-audit pipeline
-- records the path, body and actor of the change, but not the value that was
-- *replaced* — so "who lowered the depth limit, and from what" was unanswerable.
-- This table keeps both sides of every edit.
--
-- Append-only by trigger, like the clinical audit and report sign-out tables:
-- UPDATE and DELETE are rejected, so the history cannot be rewritten to make a
-- past configuration look different from what was actually in force.
-- ---------------------------------------------------------------------------
CREATE TABLE qc_threshold_changes (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    profile_key text NOT NULL,
    metric_key text NOT NULL,
    previous_warn_value double precision,
    previous_error_value double precision,
    warn_value double precision,
    error_value double precision,
    changed_by uuid,
    changed_by_email text,
    -- Why the cut-off moved, in the changer's own words. The values either side are
    -- recorded automatically, but they cannot say whether a limit was lowered because
    -- a validation study supported it or because a run was inconvenient. The API
    -- requires it (QcThresholdUpdate.reason).
    reason text,
    changed_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT qc_threshold_changes_pkey PRIMARY KEY (id),
    CONSTRAINT qc_threshold_changes_changed_by_fkey FOREIGN KEY (changed_by) REFERENCES users(id) ON DELETE SET NULL
);

CREATE INDEX idx_qc_threshold_changes_recent
    ON qc_threshold_changes USING btree (changed_at DESC);
