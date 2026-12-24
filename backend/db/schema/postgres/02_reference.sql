-- 02_reference.sql — Reference and annotation data (genome annotation, panels, HPO, Monarch, the
-- clinical CNV knowledgebase). The tables its foreign keys name (assemblies, users) are in
-- 01_access.sql.

-- ---------------------------------------------------------------------------
-- genes
-- ---------------------------------------------------------------------------
CREATE TABLE genes (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    assembly_id uuid NOT NULL,
    gene_id text NOT NULL,
    hgnc_symbol text NOT NULL,
    chr text NOT NULL,
    start bigint NOT NULL,
    "end" bigint NOT NULL,
    exons jsonb DEFAULT '[]'::jsonb NOT NULL,
    strand integer NOT NULL,
    biotype text NOT NULL,
    description text NOT NULL,
    source text NOT NULL,
    extra jsonb DEFAULT '{}'::jsonb NOT NULL,
    CONSTRAINT genes_pkey PRIMARY KEY (id),
    CONSTRAINT genes_assembly_id_fkey FOREIGN KEY (assembly_id) REFERENCES assemblies(id) ON DELETE CASCADE
);

-- The names a gene is looked up by, in lower case: its symbol, its gene ID, its Ensembl transcript
-- and gene IDs, and each RefSeq accession with and without its version. `gene_lookup_sql.py`
-- reads it as `gene_lookup_keys(...) && candidates`, which `idx_genes_lookup_keys` serves.
CREATE FUNCTION gene_lookup_keys(symbol text, gene_id text, extra jsonb) RETURNS text[]
    LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT array_remove(
        ARRAY[
            lower(symbol),
            lower(gene_id),
            lower(extra ->> 'ensembl_transcript_id'),
            lower(extra ->> 'ensembl_gene_id')
        ] || COALESCE(
            (
                SELECT array_agg(key)
                FROM jsonb_array_elements_text(
                    CASE WHEN jsonb_typeof(extra -> 'refseq_accessions') = 'array'
                         THEN extra -> 'refseq_accessions' ELSE '[]'::jsonb END
                ) AS accession
                CROSS JOIN LATERAL unnest(
                    ARRAY[lower(accession), lower(split_part(accession, '.', 1))]
                ) AS key
            ),
            ARRAY[]::text[]
        ),
        NULL
    )
$$;

CREATE INDEX idx_genes_assembly_region ON genes USING btree (assembly_id, chr, start, "end");
CREATE INDEX idx_genes_assembly_symbol_prefix ON genes USING btree (assembly_id, upper(hgnc_symbol) text_pattern_ops);
-- A gene panel names a gene by its Ensembl gene ID, which a GENCODE row keeps in `extra`
-- (gencode_import.py); a RefSeq-derived reference has none.
CREATE INDEX idx_genes_ensembl_gene_id ON genes USING btree (((extra ->> 'ensembl_gene_id'::text)));
CREATE INDEX idx_genes_lookup_keys ON genes USING gin (gene_lookup_keys(hgnc_symbol, gene_id, extra));
CREATE INDEX idx_genes_lower_gene_id ON genes USING btree (lower(gene_id));
CREATE INDEX idx_genes_lower_symbol ON genes USING btree (lower(hgnc_symbol));
CREATE INDEX idx_genes_lower_transcript_id ON genes USING btree (lower(COALESCE((extra ->> 'transcript_id'::text), ''::text)));
CREATE INDEX idx_genes_symbol ON genes USING btree (hgnc_symbol);
CREATE INDEX idx_genes_upper_gene_id ON genes USING btree (upper(gene_id));
CREATE INDEX idx_genes_upper_symbol ON genes USING btree (upper(hgnc_symbol));

-- ---------------------------------------------------------------------------
-- gene_info
-- ---------------------------------------------------------------------------
CREATE TABLE gene_info (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    assembly_id uuid NOT NULL,
    hgnc_symbol text NOT NULL,
    gene_id text,
    display_name text,
    summary text,
    aliases jsonb DEFAULT '[]'::jsonb NOT NULL,
    previous_symbols jsonb DEFAULT '[]'::jsonb NOT NULL,
    ensembl_gene_id text,
    ncbi_gene_id text,
    hgnc_id text,
    omim_gene_id text,
    gene_type text,
    location text,
    homologs jsonb DEFAULT '[]'::jsonb NOT NULL,
    source_status jsonb DEFAULT '{}'::jsonb NOT NULL,
    extra jsonb DEFAULT '{}'::jsonb NOT NULL,
    updated_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT gene_info_pkey PRIMARY KEY (id),
    CONSTRAINT gene_info_assembly_id_hgnc_symbol_key UNIQUE (assembly_id, hgnc_symbol),
    CONSTRAINT gene_info_assembly_id_fkey FOREIGN KEY (assembly_id) REFERENCES assemblies(id) ON DELETE CASCADE
);

CREATE INDEX idx_gene_info_gene_id ON gene_info USING btree (gene_id);
CREATE INDEX idx_gene_info_updated_at ON gene_info USING btree (updated_at);
CREATE INDEX idx_gene_info_upper_symbol ON gene_info USING btree (upper(hgnc_symbol));

-- ---------------------------------------------------------------------------
-- gene_names
-- ---------------------------------------------------------------------------
-- HGNC's own names of every human gene, in capitals, a row per name and gene: its present symbol
-- (`current`), the symbols it had before (`former`) and its aliases. `services/gene_names.py`
-- holds the one rule that reads a name through it. A whole gene reference sync replaces the table
-- from one file in one transaction, so all its rows are of one release and one moment.
CREATE TABLE gene_names (
    name text NOT NULL,
    hgnc_id text NOT NULL,
    symbol text NOT NULL,
    kind text NOT NULL,
    ensembl_gene_id text,
    release_version text,
    source_sha256 text NOT NULL,
    loaded_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT gene_names_pkey PRIMARY KEY (name, hgnc_id),
    CONSTRAINT gene_names_kind_check CHECK ((kind = ANY (ARRAY['current'::text, 'former'::text, 'alias'::text])))
);

CREATE INDEX idx_gene_names_hgnc_id ON gene_names USING btree (hgnc_id);
CREATE INDEX idx_gene_names_prefix ON gene_names USING btree (name text_pattern_ops);

-- ---------------------------------------------------------------------------
-- gene_info_refresh_jobs
-- ---------------------------------------------------------------------------
-- A refresh an administrator asks for keeps them by the account's id (requested_by_id):
-- the worker runs it only while that account is an active administrator.
-- requested_by is the e-mail address it was asked under, shown with the job, or
-- startup-bootstrap for the refresh a start queues, which is no account's. The account's
-- deletion keeps the job, linked to no account (it can then no longer run).
CREATE TABLE gene_info_refresh_jobs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    scope text NOT NULL,
    symbol text,
    status text NOT NULL,
    active_slot text,
    worker_id text,
    requested_by text NOT NULL,
    requested_by_id uuid,
    requested_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    started_at timestamp with time zone,
    heartbeat_at timestamp with time zone,
    completed_at timestamp with time zone,
    total_symbols integer DEFAULT 0 NOT NULL,
    completed_symbols integer DEFAULT 0 NOT NULL,
    updated_records integer DEFAULT 0 NOT NULL,
    human_assemblies integer DEFAULT 0 NOT NULL,
    current_symbol text,
    error text,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    CONSTRAINT gene_info_refresh_jobs_pkey PRIMARY KEY (id),
    CONSTRAINT gene_info_refresh_jobs_active_slot_key UNIQUE (active_slot),
    CONSTRAINT gene_info_refresh_jobs_scope_check CHECK ((scope = ANY (ARRAY['symbol'::text, 'all_human'::text]))),
    CONSTRAINT gene_info_refresh_jobs_status_check CHECK ((status = ANY (ARRAY['queued'::text, 'running'::text, 'completed'::text, 'failed'::text]))),
    CONSTRAINT gene_info_refresh_jobs_requested_by_id_fkey FOREIGN KEY (requested_by_id) REFERENCES users(id) ON DELETE SET NULL
);

CREATE INDEX idx_gene_info_refresh_jobs_requested ON gene_info_refresh_jobs USING btree (requested_at);
CREATE INDEX idx_gene_info_refresh_jobs_status ON gene_info_refresh_jobs USING btree (status, requested_at);

-- ---------------------------------------------------------------------------
-- blacklist
-- ---------------------------------------------------------------------------
CREATE TABLE blacklist (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    assembly_id uuid NOT NULL,
    chr text NOT NULL,
    start bigint NOT NULL,
    "end" bigint NOT NULL,
    label text NOT NULL,
    CONSTRAINT blacklist_pkey PRIMARY KEY (id),
    CONSTRAINT blacklist_assembly_id_fkey FOREIGN KEY (assembly_id) REFERENCES assemblies(id) ON DELETE CASCADE
);

CREATE INDEX idx_blacklist_assembly_region ON blacklist USING btree (assembly_id, chr, start);

-- ---------------------------------------------------------------------------
-- clinical_cnvs
-- ---------------------------------------------------------------------------
CREATE TABLE clinical_cnvs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    assembly_id uuid NOT NULL,
    chr text NOT NULL,
    start bigint NOT NULL,
    "end" bigint NOT NULL,
    type text,
    label text NOT NULL,
    details_html text,
    omim_id text,
    decipher_id text,
    description text,
    cytoband text,
    source_id text,
    omim_title text,
    orpha_id text,
    orpha_name text,
    -- Pathogenic ClinVar CNVs overlapping the region by >= 30 % reciprocally, per side, and
    -- their VariationIDs, from the knowledgebase build. NULL: the knowledgebase recorded
    -- none (built without ClinVar, or a file without the columns), not zero.
    clinvar_pathogenic_loss_count integer,
    clinvar_pathogenic_gain_count integer,
    clinvar_pathogenic_accessions text[],
    -- ClinGen's haploinsufficiency and triplosensitivity scores of a dosage-curated region
    -- (0-3, 30, 40); NULL where ClinGen gives none or the knowledgebase's merged records
    -- disagree, which hi_disputed and ts_disputed tell apart. recurrent: one of ClinGen's
    -- recurrent CNV regions, the named microdeletion and microduplication syndromes. The SV page
    -- matches a loss to a region of HI score 3 or a recurrent one, a gain to TS score 3 or a
    -- recurrent one (sv_known_cnv_regions); the CNV classification reads score 40 too (cnv_dosage).
    hi_score smallint,
    ts_score smallint,
    hi_disputed boolean NOT NULL,
    ts_disputed boolean NOT NULL,
    recurrent boolean NOT NULL,
    CONSTRAINT clinical_cnvs_pkey PRIMARY KEY (id),
    CONSTRAINT clinical_cnvs_assembly_id_fkey FOREIGN KEY (assembly_id) REFERENCES assemblies(id) ON DELETE CASCADE
);

CREATE INDEX idx_clinical_cnvs_assembly_region ON clinical_cnvs USING btree (assembly_id, chr, start);

-- ---------------------------------------------------------------------------
-- clinical_cnv_kb_jobs
-- ---------------------------------------------------------------------------
-- A rebuild keeps the administrator who asked for it by the account's id (requested_by_id):
-- it runs, and loads what it built, only while that account is an active
-- administrator. requested_by is the e-mail address it was asked under, shown with the job.
-- The account's deletion keeps the job, linked to no account (it can then no longer run).
CREATE TABLE clinical_cnv_kb_jobs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    assembly_id uuid NOT NULL,
    assembly_name text NOT NULL,
    status text DEFAULT 'queued'::text NOT NULL,
    skip_clinvar boolean DEFAULT false NOT NULL,
    requested_by text,
    requested_by_id uuid,
    requested_at timestamp with time zone DEFAULT now() NOT NULL,
    started_at timestamp with time zone,
    completed_at timestamp with time zone,
    inserted integer DEFAULT 0 NOT NULL,
    error text,
    log text,
    -- The worker running the job and its last sign of life: a running job whose heartbeat is
    -- older than the stale window has lost its worker, and is closed as failed.
    worker_id text,
    heartbeat_at timestamp with time zone,
    CONSTRAINT clinical_cnv_kb_jobs_pkey PRIMARY KEY (id),
    CONSTRAINT clinical_cnv_kb_jobs_status_check CHECK ((status = ANY (ARRAY['queued'::text, 'running'::text, 'completed'::text, 'failed'::text]))),
    CONSTRAINT clinical_cnv_kb_jobs_assembly_id_fkey FOREIGN KEY (assembly_id) REFERENCES assemblies(id) ON DELETE CASCADE,
    CONSTRAINT clinical_cnv_kb_jobs_requested_by_id_fkey FOREIGN KEY (requested_by_id) REFERENCES users(id) ON DELETE SET NULL
);

-- One active rebuild at a time: the index key is a constant, so a second queued or running
-- job collides with the first. Keyed on the status instead, a job could be queued beside a
-- running one; its switch to running then failed, and it stayed queued, refusing every later
-- rebuild.
CREATE UNIQUE INDEX idx_clinical_cnv_kb_jobs_one_active ON clinical_cnv_kb_jobs USING btree ((true)) WHERE (status = ANY (ARRAY['queued'::text, 'running'::text]));
CREATE INDEX idx_clinical_cnv_kb_jobs_requested_at ON clinical_cnv_kb_jobs USING btree (requested_at DESC);

-- ---------------------------------------------------------------------------
-- dgv_variants
-- ---------------------------------------------------------------------------
CREATE TABLE dgv_variants (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    assembly_id uuid NOT NULL,
    chr text NOT NULL,
    start bigint NOT NULL,
    "end" bigint NOT NULL,
    accession text,
    variant_type text,
    variant_subtype text,
    variant_class text DEFAULT 'other'::text NOT NULL,
    frequency double precision,
    observed_gains integer,
    observed_losses integer,
    sample_size integer,
    source text,
    CONSTRAINT dgv_variants_pkey PRIMARY KEY (id),
    CONSTRAINT dgv_variants_assembly_id_fkey FOREIGN KEY (assembly_id) REFERENCES assemblies(id) ON DELETE CASCADE
);

CREATE INDEX idx_dgv_variants_assembly_region ON dgv_variants USING btree (assembly_id, chr, start);

-- ---------------------------------------------------------------------------
-- dgv_load_jobs
-- ---------------------------------------------------------------------------
-- Loads of the pinned DGV release for an assembly (DGV_PINNED_RELEASES in core/config.py),
-- asked for on the Reference page or queued by a start (requested_by startup-bootstrap, no
-- account). As for clinical_cnv_kb_jobs: one job queued or running at a time, a worker with a
-- heartbeat, and an administrator's load run and committed only while that account is an
-- active administrator. bytes_read and bytes_total are the download's progress.
CREATE TABLE dgv_load_jobs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    assembly_id uuid NOT NULL,
    assembly_name text NOT NULL,
    release text NOT NULL,
    source_url text NOT NULL,
    status text DEFAULT 'queued'::text NOT NULL,
    requested_by text NOT NULL,
    requested_by_id uuid,
    requested_at timestamp with time zone DEFAULT now() NOT NULL,
    started_at timestamp with time zone,
    completed_at timestamp with time zone,
    bytes_read bigint DEFAULT 0 NOT NULL,
    bytes_total bigint,
    inserted integer DEFAULT 0 NOT NULL,
    error text,
    worker_id text,
    heartbeat_at timestamp with time zone,
    CONSTRAINT dgv_load_jobs_pkey PRIMARY KEY (id),
    CONSTRAINT dgv_load_jobs_status_check CHECK ((status = ANY (ARRAY['queued'::text, 'running'::text, 'completed'::text, 'failed'::text]))),
    CONSTRAINT dgv_load_jobs_assembly_id_fkey FOREIGN KEY (assembly_id) REFERENCES assemblies(id) ON DELETE CASCADE,
    CONSTRAINT dgv_load_jobs_requested_by_id_fkey FOREIGN KEY (requested_by_id) REFERENCES users(id) ON DELETE SET NULL
);

CREATE UNIQUE INDEX idx_dgv_load_jobs_one_active ON dgv_load_jobs USING btree ((true)) WHERE (status = ANY (ARRAY['queued'::text, 'running'::text]));
CREATE INDEX idx_dgv_load_jobs_requested_at ON dgv_load_jobs USING btree (requested_at DESC);

-- ---------------------------------------------------------------------------
-- clinvar_load_jobs
-- ---------------------------------------------------------------------------
-- Loads of ClinVar's newest weekly VCF for an assembly into ClickHouse
-- (<assembly>/SNV_INDEL/clinvar, one partition per release), asked for on the Reference page or
-- queued by a start (requested_by startup-bootstrap, no account) or the daily check
-- (clinvar-weekly). release and source_url are the file the job found NCBI's newest; source_md5
-- is NCBI's MD5 of it, which the download matched, and source_sha256 the SHA-256 CoGA computed.
-- records_skipped counts the records not stored by their reason. completed: the release became
-- the current one, recorded in reference_dataset_imports (dataset_type clinvar); unchanged:
-- NCBI's newest release was the current one already; refused: the load's checks refused the
-- file; failed: the load could not be completed. mailed_at: when the mail about a release the
-- daily check's load refused went out to the administrators. As for dgv_load_jobs: one job
-- queued or running at a time, a worker with a heartbeat, and an administrator's load run and
-- released only while that account is an active administrator.
CREATE TABLE clinvar_load_jobs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    assembly_id uuid NOT NULL,
    assembly_name text NOT NULL,
    release date,
    source_url text,
    source_md5 text,
    source_sha256 text,
    status text DEFAULT 'queued'::text NOT NULL,
    requested_by text NOT NULL,
    requested_by_id uuid,
    requested_at timestamp with time zone DEFAULT now() NOT NULL,
    started_at timestamp with time zone,
    completed_at timestamp with time zone,
    bytes_read bigint DEFAULT 0 NOT NULL,
    bytes_total bigint,
    records_read integer DEFAULT 0 NOT NULL,
    records_stored integer DEFAULT 0 NOT NULL,
    records_skipped jsonb DEFAULT '{}'::jsonb NOT NULL,
    error text,
    worker_id text,
    heartbeat_at timestamp with time zone,
    mailed_at timestamp with time zone,
    CONSTRAINT clinvar_load_jobs_pkey PRIMARY KEY (id),
    CONSTRAINT clinvar_load_jobs_status_check CHECK ((status = ANY (ARRAY['queued'::text, 'running'::text, 'completed'::text, 'unchanged'::text, 'refused'::text, 'failed'::text]))),
    CONSTRAINT clinvar_load_jobs_assembly_id_fkey FOREIGN KEY (assembly_id) REFERENCES assemblies(id) ON DELETE CASCADE,
    CONSTRAINT clinvar_load_jobs_requested_by_id_fkey FOREIGN KEY (requested_by_id) REFERENCES users(id) ON DELETE SET NULL
);

CREATE UNIQUE INDEX idx_clinvar_load_jobs_one_active ON clinvar_load_jobs USING btree ((true)) WHERE (status = ANY (ARRAY['queued'::text, 'running'::text]));
CREATE INDEX idx_clinvar_load_jobs_requested_at ON clinvar_load_jobs USING btree (requested_at DESC);

-- ---------------------------------------------------------------------------
-- gene_penetrance_lists
-- ---------------------------------------------------------------------------
-- Each list of genes known for incomplete penetrance that a load stored
-- (services/gene_penetrance_jobs.py): the genes of the diseases HPO annotates with HP:0003829
-- (phenotype.hpoa and genes_to_disease.txt of hpo_release) and the green genes PanelApp
-- (Genomics England) rates Incomplete. The newest list is the current one. A load stores a list
-- only when its genes differ from the current list's (content_sha256). Append-only: a list is
-- kept as it was stored (04_traceability.sql, 05_grants.sql).
CREATE TABLE gene_penetrance_lists (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    loaded_at timestamp with time zone DEFAULT now() NOT NULL,
    loaded_by text NOT NULL,
    hpo_release date NOT NULL,
    hpo_annotation_version text NOT NULL,
    hpo_phenotype_sha256 text NOT NULL,
    hpo_genes_to_disease_sha256 text NOT NULL,
    panelapp_read_at timestamp with time zone NOT NULL,
    panelapp_entries integer NOT NULL,
    content_sha256 text NOT NULL,
    hpo_genes integer NOT NULL,
    panelapp_genes integer NOT NULL,
    genes integer NOT NULL,
    CONSTRAINT gene_penetrance_lists_pkey PRIMARY KEY (id)
);

CREATE INDEX idx_gene_penetrance_lists_loaded_at ON gene_penetrance_lists USING btree (loaded_at DESC);

-- ---------------------------------------------------------------------------
-- gene_penetrance_genes
-- ---------------------------------------------------------------------------
-- The genes of a gene_penetrance_lists list, by HGNC symbol in upper case. hpo_diseases: each
-- disease HPO annotates with incomplete penetrance that genes_to_disease links to the gene
-- ({id, name, association}); panelapp_panels: each panel that rates the gene green and
-- Incomplete ({id, name, version}). Append-only, as its list.
CREATE TABLE gene_penetrance_genes (
    list_id uuid NOT NULL,
    gene_symbol text NOT NULL,
    hgnc_id text,
    hpo_diseases jsonb DEFAULT '[]'::jsonb NOT NULL,
    panelapp_panels jsonb DEFAULT '[]'::jsonb NOT NULL,
    CONSTRAINT gene_penetrance_genes_pkey PRIMARY KEY (list_id, gene_symbol),
    CONSTRAINT gene_penetrance_genes_list_id_fkey FOREIGN KEY (list_id) REFERENCES gene_penetrance_lists(id)
);

-- ---------------------------------------------------------------------------
-- gene_penetrance_load_jobs
-- ---------------------------------------------------------------------------
-- Loads of the gene penetrance list, asked for on the Reference page or queued by the daily
-- check (requested_by gene-penetrance-weekly), which loads the list when no load has completed
-- in the past week. hpo_release: HPO's newest release, which the load read; panelapp_entries_read
-- of panelapp_entries_total: the download's progress. completed: the load stored a new list
-- (list_id); unchanged: the genes were the current list's (list_id); refused: the load's checks
-- refused what a source served; failed: the load could not be completed. As for dgv_load_jobs:
-- one job queued or running at a time, and a worker with a heartbeat.
CREATE TABLE gene_penetrance_load_jobs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    status text DEFAULT 'queued'::text NOT NULL,
    requested_by text NOT NULL,
    requested_at timestamp with time zone DEFAULT now() NOT NULL,
    started_at timestamp with time zone,
    completed_at timestamp with time zone,
    hpo_release date,
    panelapp_entries_read integer DEFAULT 0 NOT NULL,
    panelapp_entries_total integer,
    list_id uuid,
    error text,
    worker_id text,
    heartbeat_at timestamp with time zone,
    CONSTRAINT gene_penetrance_load_jobs_pkey PRIMARY KEY (id),
    CONSTRAINT gene_penetrance_load_jobs_status_check CHECK ((status = ANY (ARRAY['queued'::text, 'running'::text, 'completed'::text, 'unchanged'::text, 'refused'::text, 'failed'::text]))),
    CONSTRAINT gene_penetrance_load_jobs_list_id_fkey FOREIGN KEY (list_id) REFERENCES gene_penetrance_lists(id)
);

CREATE UNIQUE INDEX idx_gene_penetrance_load_jobs_one_active ON gene_penetrance_load_jobs USING btree ((true)) WHERE (status = ANY (ARRAY['queued'::text, 'running'::text]));
CREATE INDEX idx_gene_penetrance_load_jobs_requested_at ON gene_penetrance_load_jobs USING btree (requested_at DESC);

-- ---------------------------------------------------------------------------
-- segmental_duplications
-- ---------------------------------------------------------------------------
CREATE TABLE segmental_duplications (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    assembly_id uuid NOT NULL,
    chr text NOT NULL,
    start bigint NOT NULL,
    "end" bigint NOT NULL,
    label text NOT NULL,
    source text,
    CONSTRAINT segmental_duplications_pkey PRIMARY KEY (id),
    CONSTRAINT segmental_duplications_assembly_id_fkey FOREIGN KEY (assembly_id) REFERENCES assemblies(id) ON DELETE CASCADE
);

CREATE INDEX idx_segmental_duplications_assembly_region ON segmental_duplications USING btree (assembly_id, chr, start);

-- ---------------------------------------------------------------------------
-- gene_panels
-- ---------------------------------------------------------------------------
CREATE TABLE gene_panels (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    name text NOT NULL,
    description text,
    source text DEFAULT 'local'::text NOT NULL,
    external_id text,
    external_version text,
    external_url text,
    source_updated_at timestamp with time zone,
    source_metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_by uuid NOT NULL,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    version integer DEFAULT 1 NOT NULL,
    -- The part of the external panel the panel holds: for a PanelApp panel, the confidence
    -- levels it was imported with, lowest first ('3', '2,3', '1,2,3'). NULL for a panel that
    -- holds all of its source (the Mendeliome, a local panel).
    external_selection text,
    CONSTRAINT gene_panels_pkey PRIMARY KEY (id),
    CONSTRAINT gene_panels_name_key UNIQUE (name),
    CONSTRAINT gene_panels_created_by_fkey FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE RESTRICT
);

-- One panel per external panel and selection: one PanelApp panel imported green only, green
-- and amber, and green, amber and red is three panels.
CREATE UNIQUE INDEX idx_gene_panels_source_external_selection ON gene_panels USING btree (source, external_id, external_selection) NULLS NOT DISTINCT WHERE (external_id IS NOT NULL);

-- ---------------------------------------------------------------------------
-- gene_panel_genes
-- ---------------------------------------------------------------------------
-- A panel's genes, each as the panel names it: an HGNC symbol, or an Ensembl gene ID
-- (ENSG plus eleven digits, without a version). For an Ensembl gene ID, `symbol` holds the HGNC
-- symbol the gene reference (or the source panel, for an ID no loaded assembly knows) gives
-- that gene; it is NULL for a gene named by its symbol, and for an ID nothing names.
CREATE TABLE gene_panel_genes (
    panel_id uuid NOT NULL,
    gene text NOT NULL,
    symbol text,
    CONSTRAINT gene_panel_genes_pkey PRIMARY KEY (panel_id, gene),
    CONSTRAINT gene_panel_genes_symbol_names_an_ensembl_gene CHECK (symbol IS NULL OR gene ~ '^ENSG[0-9]{11}$'),
    CONSTRAINT gene_panel_genes_panel_id_fkey FOREIGN KEY (panel_id) REFERENCES gene_panels(id) ON DELETE CASCADE
);

-- ---------------------------------------------------------------------------
-- gene_panel_regions
-- ---------------------------------------------------------------------------
-- A panel's coordinates, one row per gene (or PanelApp region) per assembly. A family's
-- panel filter reads only its own assembly's rows (TF-06 H12). The mtDNA has the
-- same coordinates in GRCh38 and T2T, so the assembly is part of the key.
CREATE TABLE gene_panel_regions (
    panel_id uuid NOT NULL,
    assembly_id uuid NOT NULL,
    gene text NOT NULL,
    chr text NOT NULL,
    start bigint NOT NULL,
    "end" bigint NOT NULL,
    CONSTRAINT gene_panel_regions_pkey PRIMARY KEY (panel_id, assembly_id, gene, chr, start, "end"),
    CONSTRAINT gene_panel_regions_panel_id_fkey FOREIGN KEY (panel_id) REFERENCES gene_panels(id) ON DELETE CASCADE,
    CONSTRAINT gene_panel_regions_assembly_id_fkey FOREIGN KEY (assembly_id) REFERENCES assemblies(id) ON DELETE CASCADE
);

-- ---------------------------------------------------------------------------
-- gene_panel_versions
-- ---------------------------------------------------------------------------
CREATE TABLE gene_panel_versions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    panel_id uuid NOT NULL,
    version integer NOT NULL,
    name text NOT NULL,
    description text,
    source text,
    external_version text,
    gene_count integer NOT NULL,
    genes jsonb DEFAULT '[]'::jsonb NOT NULL,
    -- The HGNC symbol of each Ensembl gene ID in `genes` that has one, by the ID
    -- (gene_panel_genes.symbol).
    gene_symbols jsonb DEFAULT '{}'::jsonb NOT NULL,
    regions jsonb DEFAULT '[]'::jsonb NOT NULL,
    source_metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_by uuid,
    created_by_email text,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT gene_panel_versions_pkey PRIMARY KEY (id),
    CONSTRAINT gene_panel_versions_panel_id_version_key UNIQUE (panel_id, version),
    CONSTRAINT gene_panel_versions_created_by_fkey FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE SET NULL,
    CONSTRAINT gene_panel_versions_panel_id_fkey FOREIGN KEY (panel_id) REFERENCES gene_panels(id) ON DELETE CASCADE
);

CREATE INDEX idx_gene_panel_versions_panel ON gene_panel_versions USING btree (panel_id, version DESC);

-- ---------------------------------------------------------------------------
-- hpo_term
-- ---------------------------------------------------------------------------
CREATE TABLE hpo_term (
    hpo_id text NOT NULL,
    label text NOT NULL,
    definition text,
    is_obsolete boolean DEFAULT false NOT NULL,
    replaced_by text,
    release_version text,
    release_date date,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    updated_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT hpo_term_pkey PRIMARY KEY (hpo_id),
    CONSTRAINT hpo_term_hpo_id_check CHECK ((hpo_id ~ '^HP:[0-9]{7}$'::text))
);

CREATE INDEX idx_hpo_term_label_lower ON hpo_term USING btree (lower(label));

-- ---------------------------------------------------------------------------
-- hpo_synonym
-- ---------------------------------------------------------------------------
CREATE TABLE hpo_synonym (
    hpo_id text NOT NULL,
    synonym text NOT NULL,
    CONSTRAINT hpo_synonym_pkey PRIMARY KEY (hpo_id, synonym),
    CONSTRAINT hpo_synonym_hpo_id_fkey FOREIGN KEY (hpo_id) REFERENCES hpo_term(hpo_id) ON DELETE CASCADE
);

CREATE INDEX idx_hpo_synonym_lower ON hpo_synonym USING btree (lower(synonym));

-- ---------------------------------------------------------------------------
-- hpo_edge
-- ---------------------------------------------------------------------------
CREATE TABLE hpo_edge (
    child_id text NOT NULL,
    parent_id text NOT NULL,
    relation text DEFAULT 'is_a'::text NOT NULL,
    CONSTRAINT hpo_edge_pkey PRIMARY KEY (child_id, parent_id, relation),
    CONSTRAINT hpo_edge_child_id_fkey FOREIGN KEY (child_id) REFERENCES hpo_term(hpo_id) ON DELETE CASCADE,
    CONSTRAINT hpo_edge_parent_id_fkey FOREIGN KEY (parent_id) REFERENCES hpo_term(hpo_id) ON DELETE CASCADE
);

CREATE INDEX idx_hpo_edge_parent ON hpo_edge USING btree (parent_id);

-- ---------------------------------------------------------------------------
-- hpo_closure
-- ---------------------------------------------------------------------------
CREATE TABLE hpo_closure (
    hpo_id text NOT NULL,
    ancestor_id text NOT NULL,
    distance integer NOT NULL,
    CONSTRAINT hpo_closure_pkey PRIMARY KEY (hpo_id, ancestor_id),
    CONSTRAINT hpo_closure_distance_check CHECK ((distance >= 0)),
    CONSTRAINT hpo_closure_ancestor_id_fkey FOREIGN KEY (ancestor_id) REFERENCES hpo_term(hpo_id) ON DELETE CASCADE,
    CONSTRAINT hpo_closure_hpo_id_fkey FOREIGN KEY (hpo_id) REFERENCES hpo_term(hpo_id) ON DELETE CASCADE
);

CREATE INDEX idx_hpo_closure_ancestor ON hpo_closure USING btree (ancestor_id);

-- ---------------------------------------------------------------------------
-- monarch_gene_disease
-- ---------------------------------------------------------------------------
CREATE TABLE monarch_gene_disease (
    hgnc_id text NOT NULL,
    gene_symbol text NOT NULL,
    mondo_id text NOT NULL,
    disease_label text,
    predicate text NOT NULL,
    predicates jsonb DEFAULT '[]'::jsonb NOT NULL,
    sources jsonb DEFAULT '[]'::jsonb NOT NULL,
    causal boolean DEFAULT false NOT NULL,
    release_version text,
    updated_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT monarch_gene_disease_pkey PRIMARY KEY (hgnc_id, mondo_id)
);

CREATE INDEX idx_monarch_gene_disease_mondo ON monarch_gene_disease USING btree (mondo_id);
CREATE INDEX idx_monarch_gene_disease_symbol ON monarch_gene_disease USING btree (upper(gene_symbol));

-- ---------------------------------------------------------------------------
-- monarch_disease_phenotype
-- ---------------------------------------------------------------------------
CREATE TABLE monarch_disease_phenotype (
    mondo_id text NOT NULL,
    disease_label text,
    hpo_id text NOT NULL,
    phenotype_label text,
    negated boolean DEFAULT false NOT NULL,
    sources jsonb DEFAULT '[]'::jsonb NOT NULL,
    release_version text,
    updated_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT monarch_disease_phenotype_pkey PRIMARY KEY (mondo_id, hpo_id)
);

CREATE INDEX idx_monarch_disease_phenotype_hpo ON monarch_disease_phenotype USING btree (hpo_id);

-- ---------------------------------------------------------------------------
-- repeat_loci
-- ---------------------------------------------------------------------------
CREATE TABLE repeat_loci (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    locus_id text NOT NULL,
    gene text NOT NULL,
    display_name text NOT NULL,
    disease text NOT NULL,
    inheritance text,
    motif text,
    motif_index integer DEFAULT 0 NOT NULL,
    warning_min integer,
    pathogenic_min integer,
    x_linked boolean DEFAULT false NOT NULL,
    aliases jsonb DEFAULT '[]'::jsonb NOT NULL,
    notes text,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    updated_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT repeat_loci_pkey PRIMARY KEY (id),
    CONSTRAINT repeat_loci_locus_id_key UNIQUE (locus_id)
);

CREATE INDEX idx_repeat_loci_gene ON repeat_loci USING btree (gene);

-- ---------------------------------------------------------------------------
-- repeat_locus_count_units
-- ---------------------------------------------------------------------------
-- QA's count correction per catalogue locus: the repeat units added to TRGT's count before
-- it is classified (owner's decision, 2026-11-04; 0 for none, at most 20 either way,
-- repeat_count_units.py). The catalogue seed never writes it, so a start keeps it; a locus
-- without a row has no correction. An admin sets it with a reason, and each change is a
-- hash-chained clinical audit event (chain `system:repeat-loci`).
CREATE TABLE repeat_locus_count_units (
    locus_id text NOT NULL,
    count_offset integer DEFAULT 0 NOT NULL,
    reason text NOT NULL,
    updated_by uuid,
    updated_by_name text,
    updated_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT repeat_locus_count_units_pkey PRIMARY KEY (locus_id),
    CONSTRAINT repeat_locus_count_units_count_offset_check CHECK (((count_offset >= '-20'::integer) AND (count_offset <= 20))),
    CONSTRAINT repeat_locus_count_units_reason_check CHECK ((btrim(reason) <> ''::text)),
    CONSTRAINT repeat_locus_count_units_locus_id_fkey FOREIGN KEY (locus_id) REFERENCES repeat_loci(locus_id) ON DELETE CASCADE,
    CONSTRAINT repeat_locus_count_units_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES users(id) ON DELETE SET NULL
);

-- ---------------------------------------------------------------------------
-- reference_dataset_imports
-- ---------------------------------------------------------------------------
CREATE TABLE reference_dataset_imports (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    assembly_id uuid NOT NULL,
    dataset_type text NOT NULL,
    inserted integer DEFAULT 0 NOT NULL,
    replaced boolean DEFAULT false NOT NULL,
    source text,
    performed_by text,
    performed_at timestamp with time zone DEFAULT now() NOT NULL,
    source_version text,
    source_release_date date,
    source_url text,
    CONSTRAINT reference_dataset_imports_pkey PRIMARY KEY (id),
    CONSTRAINT reference_dataset_imports_assembly_id_fkey FOREIGN KEY (assembly_id) REFERENCES assemblies(id) ON DELETE CASCADE
);

CREATE INDEX idx_reference_dataset_imports_latest ON reference_dataset_imports USING btree (assembly_id, dataset_type, performed_at DESC);
