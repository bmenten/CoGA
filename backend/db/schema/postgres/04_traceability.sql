-- 04_traceability.sql — Import-provenance + append-only, hash-chained clinical audit + integrity

-- ---------------------------------------------------------------------------
-- alembic_version — the schema-migration ledger
-- ---------------------------------------------------------------------------
-- One row: the Alembic revision (backend/db/migrations/versions) the database is at. Only
-- the migration step writes it, as the owner (backend/app/core/postgres_migrations.py);
-- 05_grants.sql leaves coga_app read access only. The ledger is empty only in an empty database,
-- which revision 0001 makes from these baselines. Alembic creates this same table before it runs
-- revision 0001, so it exists already in a migration and is the one table created only if it does
-- not; it is defined here as well so that the baselines alone, without Alembic, make it and
-- 05_grants.sql finds it.
CREATE TABLE IF NOT EXISTS alembic_version (
    version_num VARCHAR(32) NOT NULL,
    CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
);

-- ---------------------------------------------------------------------------
-- schema_baselines — the baseline files the database was made from
-- ---------------------------------------------------------------------------
-- One row: the SHA-256 of the five baseline files (baseline_digest in
-- backend/app/core/postgres_migrations.py), which revision 0001 writes when it makes the
-- database. Every start compares it with its own baselines and refuses a database made from
-- other ones: until the release candidate a schema change is an edit of a baseline, and a
-- database is made again from empty rather than migrated (docs/database.md, "Schema
-- Migrations"). Only the migration step writes it, as the owner; 05_grants.sql leaves coga_app
-- read access only.
CREATE TABLE schema_baselines (
    singleton boolean DEFAULT true NOT NULL,
    digest text NOT NULL,
    created_at timestamp with time zone DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT schema_baselines_pkey PRIMARY KEY (singleton),
    CONSTRAINT schema_baselines_singleton_check CHECK (singleton),
    CONSTRAINT schema_baselines_digest_check CHECK ((digest ~ '^[0-9a-f]{64}$'::text))
);

-- ---------------------------------------------------------------------------
-- audit_log_events — HTTP access audit trail (append-only)
-- ---------------------------------------------------------------------------
-- Partitioned by month on created_at (event_log_partition, below), so the retention command
-- (app/event_log_retention.py) removes a month whole, as the owner, after exporting it. A
-- partitioned table's keys hold its partition column: the row is (id, created_at), the event
-- (event_id, created_at).
CREATE TABLE audit_log_events (
    id UUID NOT NULL DEFAULT gen_random_uuid(),
    -- The moment the backend made the event, which every write of it carries.
    created_at TIMESTAMPTZ NOT NULL DEFAULT timezone('utc', now()),
    user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    user_email TEXT,
    user_role TEXT,
    method TEXT NOT NULL,
    route_path TEXT,
    path TEXT NOT NULL,
    query_string TEXT,
    status_code INTEGER NOT NULL,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    remote_ip TEXT,
    user_agent TEXT,
    referer TEXT,
    protocol TEXT,
    request_body JSONB,
    request_meta JSONB NOT NULL DEFAULT '{}'::jsonb,
    db_update JSONB,
    error TEXT,
    -- The event's own id, which the backend gives it with created_at when it makes the event,
    -- before the event is queued. Every write of the event carries both, and the writer's INSERT
    -- does nothing for an event the table holds (ON CONFLICT (event_id, created_at) DO NOTHING):
    -- a batch written again after a commit whose outcome was unknown stores each event once.
    event_id UUID NOT NULL,
    CONSTRAINT audit_log_events_pkey PRIMARY KEY (id, created_at),
    CONSTRAINT audit_log_events_event_id_key UNIQUE (event_id, created_at)
) PARTITION BY RANGE (created_at);

-- The admin list pages on (created_at, id), newest first (services/event_log_paging.py); each
-- filter it offers has an index that ends in the same two columns, so the page reads its rows
-- in order and stops at the limit. A filter a plain index cannot serve (a substring) is not offered.
CREATE INDEX idx_audit_log_events_created_at
    ON audit_log_events (created_at DESC, id DESC);

-- The exact user (compared as lower(user_email)).
CREATE INDEX idx_audit_log_events_user_email
    ON audit_log_events (lower(user_email), created_at DESC, id DESC);

-- The path prefix (LIKE 'x%').
CREATE INDEX idx_audit_log_events_path
    ON audit_log_events (path text_pattern_ops);

CREATE INDEX idx_audit_log_events_status_code
    ON audit_log_events (status_code, created_at DESC, id DESC);

CREATE INDEX idx_audit_log_events_user_id
    ON audit_log_events (user_id) WHERE (user_id IS NOT NULL);

-- Make the access audit trail append-only at the database level so the record
-- of who-accessed-what-when cannot be quietly altered or erased -- a baseline
-- expectation for a PHI system. The application only ever INSERTs here, so this
-- does not affect normal operation.
--
-- DELETE is blocked outright. UPDATE is blocked too, with one carve-out: the
-- `user_id` foreign key is `ON DELETE SET NULL`, so deleting a user account
-- triggers a cascade UPDATE that nulls `user_id` on their audit rows. We allow
-- exactly that nulling (and nothing else) so account removal still works; the
-- denormalised user_email / user_role columns preserve the actor's identity.
CREATE FUNCTION audit_log_events_block_mutation() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'audit_log_events is append-only; DELETE is not permitted';
    END IF;
    -- UPDATE: permit only the ON DELETE SET NULL user unlink (user_id -> NULL,
    -- every other column unchanged). Compare the rest of the row column-agnostically
    -- so new columns stay protected automatically.
    IF NEW.user_id IS NOT NULL
        OR (to_jsonb(NEW) - 'user_id') IS DISTINCT FROM (to_jsonb(OLD) - 'user_id') THEN
        RAISE EXCEPTION 'audit_log_events is append-only; UPDATE is not permitted';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER audit_log_events_immutable
    BEFORE UPDATE OR DELETE ON audit_log_events
    FOR EACH ROW EXECUTE FUNCTION audit_log_events_block_mutation();

-- ---------------------------------------------------------------------------
-- ui_events — client-side UI interaction events
-- ---------------------------------------------------------------------------
-- Client-side UI interaction events (button/link clicks, in-app navigation).
-- Complements audit_log_events. That table captures every HTTP request the
-- backend handles. This one captures interactions that never reach the backend,
-- so platform usage can be inspected and optimised. Values are masked client- and
-- server-side (identifiers reduced to id, query strings to keys) by
-- routers/ui_events.py before storage.
-- Partitioned by month on created_at like audit_log_events.
CREATE TABLE ui_events (
    id UUID NOT NULL DEFAULT gen_random_uuid(),
    -- The moment the backend received the event, which every write of it carries.
    created_at TIMESTAMPTZ NOT NULL DEFAULT timezone('utc', now()),
    occurred_at TIMESTAMPTZ,
    user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    user_email TEXT,
    user_role TEXT,
    event_type TEXT NOT NULL,
    category TEXT,
    label TEXT,
    target_id TEXT,
    path TEXT,
    to_path TEXT,
    href TEXT,
    component TEXT,
    session_id TEXT,
    detail JSONB NOT NULL DEFAULT '{}'::jsonb,
    remote_ip TEXT,
    user_agent TEXT,
    -- The event's own id, the browser's (routers/ui_events.py). A batch written again after a
    -- commit whose outcome was unknown carries the same created_at and is held off by the key;
    -- a batch the browser sends again is received again, at another created_at, so the writer
    -- also skips an event id the table holds from the day before on, under a lock of its own
    -- (services/ui_event_pg.py).
    event_id UUID NOT NULL,
    CONSTRAINT ui_events_pkey PRIMARY KEY (id, created_at),
    CONSTRAINT ui_events_event_id_key UNIQUE (event_id, created_at)
) PARTITION BY RANGE (created_at);

-- As for audit_log_events: the admin list pages on (created_at, id) and each filter has an
-- index that ends in the same two columns.
CREATE INDEX idx_ui_events_created_at
    ON ui_events (created_at DESC, id DESC);

CREATE INDEX idx_ui_events_user_email
    ON ui_events (lower(user_email), created_at DESC, id DESC);

CREATE INDEX idx_ui_events_event_type
    ON ui_events (event_type, created_at DESC, id DESC);

CREATE INDEX idx_ui_events_path
    ON ui_events (path text_pattern_ops);

CREATE INDEX idx_ui_events_user_id
    ON ui_events (user_id) WHERE (user_id IS NOT NULL);

-- Append-only like audit_log_events, which it complements: the application only
-- ever INSERTs here, and no job deletes or rewrites a UI event. DELETE is blocked
-- outright, UPDATE too except the ON DELETE SET NULL unlink of user_id when an account is
-- removed (user_email and user_role keep the actor). It is not hash-chained: its rows are
-- what the browser reports of itself, not the device's own record of a clinical action,
-- and the HTTP audit log beside it is not chained either.
CREATE FUNCTION ui_events_block_mutation() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'ui_events is append-only; DELETE is not permitted';
    END IF;
    IF NEW.user_id IS NOT NULL
        OR (to_jsonb(NEW) - 'user_id') IS DISTINCT FROM (to_jsonb(OLD) - 'user_id') THEN
        RAISE EXCEPTION 'ui_events is append-only; UPDATE is not permitted';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER ui_events_immutable
    BEFORE UPDATE OR DELETE ON ui_events
    FOR EACH ROW EXECUTE FUNCTION ui_events_block_mutation();

-- ---------------------------------------------------------------------------
-- Monthly partitions of audit_log_events and ui_events
-- ---------------------------------------------------------------------------
-- One partition per calendar month in UTC, named <table>_pYYYYMM. A partition carries its
-- table's indexes, foreign key and append-only trigger. It is reached only through its table:
-- coga_app holds no privilege on it, so it cannot write, change, truncate, detach or drop one
-- (the last two need the owner anyway).
--
-- event_log_partition makes one month's partition, as the owner, unless it exists. Only the owner
-- may run it (the retention tests make past months with it).
CREATE FUNCTION event_log_partition(parent text, month date) RETURNS void
LANGUAGE plpgsql
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    first_day date := date_trunc('month', month)::date;
    next_day date := (date_trunc('month', month) + interval '1 month')::date;
    partition_name text := parent || '_p' || to_char(first_day, 'YYYYMM');
BEGIN
    IF parent NOT IN ('audit_log_events', 'ui_events') THEN
        RAISE EXCEPTION 'event_log_partition: % is not a partitioned event log', parent;
    END IF;
    IF to_regclass('public.' || quote_ident(partition_name)) IS NOT NULL THEN
        RETURN;
    END IF;
    EXECUTE format(
        'CREATE TABLE public.%I PARTITION OF public.%I FOR VALUES FROM (%L) TO (%L)',
        partition_name, parent, first_day || ' 00:00:00+00', next_day || ' 00:00:00+00'
    );
    -- The default privileges of 05_grants.sql gave coga_app UPDATE and DELETE on the new table.
    EXECUTE format('REVOKE ALL ON public.%I FROM PUBLIC, coga_app', partition_name);
EXCEPTION WHEN duplicate_table THEN
    -- Another session made it between the check and the CREATE.
    NULL;
END;
$$;

-- ensure_event_log_partitions makes the previous, the current and the next month's partitions of
-- both tables, by the database's clock, unless they exist. It runs as the owner (SECURITY
-- DEFINER) for coga_app, which 05_grants.sql lets call it and nothing else of the two functions:
-- the event writers call it before the first write of a month they have not seen
-- (services/event_pipeline.py), the schema step at every start (core/postgres_migrations.py) and
-- the retention command at every run. So the month's partition is made a month ahead, and an
-- insert finds it also after downtime. Its months are fixed by the clock: coga_app cannot make
-- any other.
--
-- Both functions end their search_path with pg_temp. A path that does not name pg_temp is
-- searched after the session's temporary schema for table and type names, so a temporary type
-- of the caller's named date or text would take the place of the one the body means and run the
-- caller's code as the owner. coga_app may make no temporary object either (05_grants.sql).
CREATE FUNCTION ensure_event_log_partitions() RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    this_month date := date_trunc('month', now() AT TIME ZONE 'UTC')::date;
    parent text;
    step integer;
BEGIN
    FOREACH parent IN ARRAY ARRAY['audit_log_events', 'ui_events'] LOOP
        FOR step IN -1..1 LOOP
            PERFORM event_log_partition(parent, (this_month + make_interval(months => step))::date);
        END LOOP;
    END LOOP;
END;
$$;

REVOKE ALL ON FUNCTION event_log_partition(text, date) FROM PUBLIC;
REVOKE ALL ON FUNCTION ensure_event_log_partitions() FROM PUBLIC;

-- ---------------------------------------------------------------------------
-- raw_import_files — raw import file provenance
-- ---------------------------------------------------------------------------
-- Raw import file provenance: tracks every source file used to import data for a
-- family or one of its samples. Supports download, file-size display, and
-- SHA-256 integrity verification from the Admin -> Data -> Families page.
CREATE TABLE raw_import_files (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    family_id UUID NOT NULL REFERENCES families(id) ON DELETE CASCADE,
    sample_id UUID REFERENCES samples(id) ON DELETE CASCADE,
    scope TEXT NOT NULL CHECK (scope IN ('family', 'individual')),
    dataset TEXT NOT NULL DEFAULT '',
    file_name TEXT NOT NULL,
    file_type TEXT NOT NULL DEFAULT '',
    storage_path TEXT NOT NULL,
    managed BOOLEAN NOT NULL DEFAULT FALSE,
    file_size BIGINT,
    sha256 TEXT,
    source TEXT NOT NULL DEFAULT '',
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT timezone('utc', now())
);


CREATE INDEX idx_raw_import_files_sample
    ON raw_import_files (sample_id);

-- A given physical file is recorded once per (family, sample, storage path).
-- Re-imports refresh the existing row instead of accumulating duplicates.
CREATE UNIQUE INDEX uq_raw_import_files_identity
    ON raw_import_files (
        family_id,
        COALESCE(sample_id, '00000000-0000-0000-0000-000000000000'::uuid),
        storage_path
    );

-- ---------------------------------------------------------------------------
-- raw_file_download_tickets — single-use links for a raw import file's download
-- ---------------------------------------------------------------------------
-- A source file is downloaded natively by the browser, by a navigation that cannot carry the
-- bearer header: an admin's authenticated request mints a ticket for one file and the download
-- URL carries it (services/raw_file_download_tickets.py). Only the ticket's SHA-256 is kept.
-- The download consumes the row (DELETE ... RETURNING), so a ticket works once, and only
-- before expires_at; minting removes the expired rows.
CREATE TABLE raw_file_download_tickets (
    ticket_hash TEXT PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    raw_import_file_id UUID NOT NULL REFERENCES raw_import_files(id) ON DELETE CASCADE,
    -- When it was minted: a logout of its account after then refuses it.
    created_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX idx_raw_file_download_tickets_expires_at
    ON raw_file_download_tickets (expires_at);

CREATE INDEX idx_raw_file_download_tickets_user_id
    ON raw_file_download_tickets (user_id);

CREATE INDEX idx_raw_file_download_tickets_file_id
    ON raw_file_download_tickets (raw_import_file_id);

-- ---------------------------------------------------------------------------
-- family_annotation_manifest — per-analysis upstream annotation provenance
-- ---------------------------------------------------------------------------
-- Phase 0 of clinical-grade traceability (see docs/clinical-traceability.md):
-- record, per analysis of a family, which upstream annotation modules/versions
-- produced its annotated input (VEP, ClinVar, gnomAD, dbNSFP, SpliceAI, …) so a
-- report can state its provenance and a sign-out of that analysis can freeze it.
--
-- `analysis_type` is the analysis whose import recorded the row: the key of its
-- package record (families.metadata.package_imports), 'unspecified' for a package
-- that named none and for a single-file upload. A family sequenced short-read and
-- then long-read keeps one row of each, so one analysis's import never replaces
-- another's versions.
--
-- `modules` is a free-form map of moduleKey -> {version, ...} so new annotation
-- sources can be recorded without a schema change. One row per family and
-- analysis (the current manifest); history lives in the audit trail / report
-- snapshots.
CREATE TABLE family_annotation_manifest (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    family_id     UUID NOT NULL REFERENCES families(id) ON DELETE CASCADE,
    analysis_type TEXT NOT NULL,
    assembly_id   UUID REFERENCES assemblies(id) ON DELETE SET NULL,
    modules       JSONB NOT NULL DEFAULT '{}'::jsonb,
    source        TEXT NOT NULL DEFAULT 'manual',   -- 'manifest' | 'vcf_header' | 'manual'
    recorded_by   TEXT,
    recorded_at   TIMESTAMPTZ NOT NULL DEFAULT timezone('utc', now()),
    UNIQUE (family_id, analysis_type)
);

CREATE INDEX idx_family_annotation_manifest_assembly_id
    ON family_annotation_manifest (assembly_id) WHERE (assembly_id IS NOT NULL);

-- ---------------------------------------------------------------------------
-- family_analysis_gene_panels — the gene panels an analysis is asked to be read on
-- ---------------------------------------------------------------------------
-- The gene panels requested for a family's analysis (`analysis`: its key, '' for a family that
-- holds none), in the order they were set: any number, one for a carrier screen, and one for a
-- monogenic NIPT (`monogenic_nipt:<pregnancy>`), its diagnostic scope. The current choice; every
-- change is on the family's clinical audit trail (`requested_panels_set`, `diagnostic_panel_set`),
-- and a sign-out freezes each panel's version and gene list. A panel an analysis is asked to be
-- read on cannot be deleted (RESTRICT).
CREATE TABLE family_analysis_gene_panels (
    family_id   UUID NOT NULL REFERENCES families(id) ON DELETE CASCADE,
    analysis    TEXT NOT NULL,
    panel_id    UUID NOT NULL REFERENCES gene_panels(id) ON DELETE RESTRICT,
    set_by      TEXT NOT NULL,         -- denormalised actor identity (survives account removal)
    set_at      TIMESTAMPTZ NOT NULL DEFAULT timezone('utc', now()),
    PRIMARY KEY (family_id, analysis, panel_id)
);

CREATE INDEX idx_family_analysis_gene_panels_panel ON family_analysis_gene_panels (panel_id);

-- ---------------------------------------------------------------------------
-- family_analysis_requests — the laboratory's request an analysis answers
-- ---------------------------------------------------------------------------
-- The request number of a family's analysis (`analysis`: the analysis key; '' for a family that
-- holds none), as its package named it or an analyst set it. The clinical report in the EPD
-- refers 1:1 to one analysis's signed record, which freezes the number. Who set it and every
-- change are on the family's clinical audit trail (`request_number_set`).
CREATE TABLE family_analysis_requests (
    family_id   UUID NOT NULL REFERENCES families(id) ON DELETE CASCADE,
    analysis    TEXT NOT NULL,
    request_id  TEXT NOT NULL CHECK (request_id ~ '^\S{1,64}$'),
    PRIMARY KEY (family_id, analysis)
);

-- ---------------------------------------------------------------------------
-- family_analysis_pregnancies — what is stated of the pregnancy a NIPT is of
-- ---------------------------------------------------------------------------
-- The facts the validated population depends on, per NIPT of a family (`analysis`: its key): the
-- gestational age at sampling in weeks and days, and the circumstances known (an empty list: none).
-- NULL: not stated. Its package states them; those an analyst saved (`set_by_analyst`) no import
-- replaces. No date is kept. Who set them and every change are on the family's clinical audit
-- trail (`pregnancy_facts_set`).
CREATE TABLE family_analysis_pregnancies (
    family_id        UUID NOT NULL REFERENCES families(id) ON DELETE CASCADE,
    analysis         TEXT NOT NULL,
    gestational_age  TEXT CHECK (gestational_age ~ '^[1-4]?[0-9]\+[0-6]$'),
    circumstances    TEXT[] CHECK (circumstances <@ ARRAY[
                         'vanishing_twin', 'maternal_transplant', 'recent_transfusion', 'maternal_malignancy', 'egg_donation'
                     ]),
    set_by_analyst   BOOLEAN NOT NULL,
    PRIMARY KEY (family_id, analysis)
);

-- ---------------------------------------------------------------------------
-- clinical_audit_events — immutable, hash-chained clinical action log
-- ---------------------------------------------------------------------------
-- Phase 2 of clinical-grade traceability (see docs/clinical-traceability.md):
-- an immutable, append-only record of clinical decisions — who classified, tagged
-- or annotated which variant, when, and what changed (before -> after).
--
-- This is the *clinical action* log, distinct from audit_log_events (the HTTP
-- access log). Events are written in the same transaction as the change they
-- describe, so the trail can never drift from the data.
--
-- row_hash / prev_hash: per-family tamper-evidence hash chain. row_hash binds
-- each row's immutable content to the previous row's hash (per family), so
-- deleting/reordering/editing a row becomes detectable. prev_hash is NULL in the
-- first event of a chain.
CREATE TABLE clinical_audit_events (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    created_at        TIMESTAMPTZ NOT NULL DEFAULT timezone('utc', now()),
    family_id         UUID REFERENCES families(id) ON DELETE SET NULL,
    family_identifier TEXT,            -- denormalised human family id (survives family deletion)
    variant_id        TEXT,            -- null for family-level events
    actor_id          UUID REFERENCES users(id) ON DELETE SET NULL,
    actor             TEXT NOT NULL,   -- denormalised actor identity (survives account removal)
    action            TEXT NOT NULL,   -- 'classification' | 'tags' | 'note' | 'sign_out' | ...
    summary           TEXT,            -- human-readable one-liner
    before            JSONB,
    after             JSONB,
    metadata          JSONB NOT NULL DEFAULT '{}'::jsonb,
    row_hash          TEXT NOT NULL,
    prev_hash         TEXT
);

CREATE INDEX idx_clinical_audit_events_family
    ON clinical_audit_events (family_id, created_at DESC);

-- The chain is partitioned + ordered on the IMMUTABLE family_identifier (not family_id,
-- which the ON DELETE SET NULL cascade nulls). Index it to keep the per-write chain-head
-- read and the verifier walk cheap.
CREATE INDEX idx_clinical_audit_events_chain
    ON clinical_audit_events (family_identifier, created_at DESC, id DESC);

CREATE INDEX idx_clinical_audit_events_actor_id
    ON clinical_audit_events (actor_id) WHERE (actor_id IS NOT NULL);

-- Append-only at the database level: DELETE is blocked outright; UPDATE is blocked
-- except for the ON DELETE SET NULL cascades that null actor_id / family_id when an
-- account or family is removed (the denormalised actor / family_identifier preserve
-- the record). Compare the rest of the row column-agnostically so new columns stay
-- protected automatically.
CREATE FUNCTION clinical_audit_events_block_mutation() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'clinical_audit_events is append-only; DELETE is not permitted';
    END IF;
    IF (NEW.actor_id IS NOT NULL AND NEW.actor_id IS DISTINCT FROM OLD.actor_id)
        OR (NEW.family_id IS NOT NULL AND NEW.family_id IS DISTINCT FROM OLD.family_id)
        OR (to_jsonb(NEW) - 'actor_id' - 'family_id')
             IS DISTINCT FROM (to_jsonb(OLD) - 'actor_id' - 'family_id') THEN
        RAISE EXCEPTION 'clinical_audit_events is append-only; UPDATE is not permitted';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER clinical_audit_events_immutable
    BEFORE UPDATE OR DELETE ON clinical_audit_events
    FOR EACH ROW EXECUTE FUNCTION clinical_audit_events_block_mutation();

-- ---------------------------------------------------------------------------
-- report_signouts — immutable, hash-chained case sign-out
-- ---------------------------------------------------------------------------
-- Phase 3 of clinical-grade traceability (see docs/clinical-traceability.md):
-- case sign-out. Freeze the reported result to exactly what produced it — the
-- annotation/reference versions, the reported variant list, each classification and
-- its evidence snapshot, and the evidence-drift state at the moment of sign-out — as
-- an immutable, versioned, content-hashed record.
--
-- Each sign-out is a new version (amendments append; nothing is ever overwritten).
-- content_hash is the SHA-256 of the canonical snapshot, so tampering is detectable.
-- row_hash / prev_hash chain content_hash + the immutable identity across a
-- family's sign-out versions; prev_hash is NULL in a family's first version.
CREATE TABLE report_signouts (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    family_id         UUID REFERENCES families(id) ON DELETE SET NULL,
    family_identifier TEXT NOT NULL,
    version           INTEGER NOT NULL,
    signed_out_by     TEXT NOT NULL,   -- denormalised actor identity (survives account removal)
    signed_out_by_id  UUID REFERENCES users(id) ON DELETE SET NULL,
    signed_out_at     TIMESTAMPTZ NOT NULL DEFAULT timezone('utc', now()),
    content_hash      TEXT NOT NULL,
    snapshot          JSONB NOT NULL,
    row_hash          TEXT NOT NULL,
    prev_hash         TEXT,
    UNIQUE (family_id, version)
);


-- The chain is partitioned on the IMMUTABLE family_identifier (not family_id, which the
-- ON DELETE SET NULL cascade nulls) so a deleted family's signed history stays
-- verifiable, and it is ordered by version. A family deleted and made again under its ID
-- signs on the same chain, its versions numbered on from the deleted family's, so a
-- version names one signed record of the family ID, and so does its report code. This
-- unique index holds that: UNIQUE (family_id, version) above cannot, as the family's
-- deletion nulls family_id. It also serves the chain-head read and the verifier walk.
CREATE UNIQUE INDEX uq_report_signouts_family_identifier_version
    ON report_signouts (family_identifier, version);

-- The latest signed version of each analysis of a family, as the family catalogue reads and
-- filters on it: found without reading the snapshots ('' for a sign-out of no analysis).
CREATE INDEX idx_report_signouts_family_analysis
    ON report_signouts (family_id, (COALESCE(snapshot->>'analysis_type', '')), version DESC);

CREATE INDEX idx_report_signouts_signed_out_by_id
    ON report_signouts (signed_out_by_id) WHERE (signed_out_by_id IS NOT NULL);

-- Append-only at the database level (a signed-out report must never change). DELETE
-- is blocked; UPDATE is blocked except the ON DELETE SET NULL cascades that null
-- signed_out_by_id / family_id when an account or family is removed.
CREATE FUNCTION report_signouts_block_mutation() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'report_signouts is append-only; DELETE is not permitted';
    END IF;
    IF (NEW.signed_out_by_id IS NOT NULL AND NEW.signed_out_by_id IS DISTINCT FROM OLD.signed_out_by_id)
        OR (NEW.family_id IS NOT NULL AND NEW.family_id IS DISTINCT FROM OLD.family_id)
        OR (to_jsonb(NEW) - 'signed_out_by_id' - 'family_id')
             IS DISTINCT FROM (to_jsonb(OLD) - 'signed_out_by_id' - 'family_id') THEN
        RAISE EXCEPTION 'report_signouts is append-only; UPDATE is not permitted';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER report_signouts_immutable
    BEFORE UPDATE OR DELETE ON report_signouts
    FOR EACH ROW EXECUTE FUNCTION report_signouts_block_mutation();

-- ---------------------------------------------------------------------------
-- signout_submissions — the analyses handed over for sign-out
-- ---------------------------------------------------------------------------
-- One row per analysis an analyst submitted (analysis '' for a family that holds none): it
-- waits for a supervisor until it is signed out, which removes the row, or sent back with a
-- reason, which stays here until it is submitted again. The work list only: each submission
-- and return is a clinical_audit_events row, and the sign-out reads none of this.
CREATE TABLE signout_submissions (
    family_id       UUID NOT NULL REFERENCES families(id) ON DELETE CASCADE,
    analysis        TEXT NOT NULL,
    submitted_by    TEXT NOT NULL,   -- denormalised actor identity (survives account removal)
    submitted_by_id UUID REFERENCES users(id) ON DELETE SET NULL,
    submitted_at    TIMESTAMPTZ NOT NULL,
    concerns        JSONB NOT NULL,  -- what the sign-out would have to acknowledge, as submitted
    returned_by     TEXT,
    returned_at     TIMESTAMPTZ,
    return_reason   TEXT,
    PRIMARY KEY (family_id, analysis),
    CHECK (num_nonnulls(returned_by, returned_at, return_reason) IN (0, 3))
);

CREATE INDEX idx_signout_submissions_submitted_by_id
    ON signout_submissions (submitted_by_id) WHERE (submitted_by_id IS NOT NULL);

-- ---------------------------------------------------------------------------
-- marked_searches — the searches an analyst marked for an analysis
-- ---------------------------------------------------------------------------
-- One row per search of the small-variant or the structural-variant page marked for one of the
-- family's analyses (analysis '' for a family that holds none): what the server's own search read
-- and found at that moment (services/marked_searches.py, schemas/signed_record_searches.py), and
-- the state of the family's variants and pedigree then, which says whether they changed since. A
-- working table: marking the same search again replaces its row, and an analyst may remove one.
-- Each marking and removal is a clinical_audit_events row; a sign-out freezes the rows of its
-- analysis into the signed record.
CREATE TABLE marked_searches (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    family_id        UUID NOT NULL REFERENCES families(id) ON DELETE CASCADE,
    analysis         TEXT NOT NULL,
    kind             TEXT NOT NULL CHECK (kind IN ('small_variants', 'structural_variants')),
    name             TEXT NOT NULL,
    search           JSONB NOT NULL,        -- the filters, what it read and what it returned
    variants_version TEXT NOT NULL,         -- the data version of the family's variants it read
    structure_hash   TEXT NOT NULL,         -- the family's pedigree it read
    marked_by        TEXT NOT NULL,         -- denormalised actor identity (survives account removal)
    marked_at        TIMESTAMPTZ NOT NULL
);

CREATE INDEX idx_marked_searches_family_id ON marked_searches (family_id, analysis);

-- ---------------------------------------------------------------------------
-- integrity_anchors — external SIGNED CHAIN-HEAD ANCHOR
-- ---------------------------------------------------------------------------
-- The per-family hash chains (clinical_audit_events/report_signouts/
-- family_structure_versions) detect tampering
-- by anyone who cannot recompute them, but an OWNER who DISABLEs the trigger can
-- re-chain an interior edit (recompute row_hash/prev_hash for it and every successor)
-- into a self-consistent chain, and can truncate a chain to zero rows — both pass
-- verify_*_chain. This table records every chain's HEAD (per family, per table) each time
-- an administrator takes an anchor (POST /api/admin/integrity/anchor, which nothing
-- schedules yet, OPS-7) and SIGNS the snapshot with an Ed25519 key the database role does
-- not hold, so re-chaining or truncation SINCE a retained signed anchor becomes detectable
-- by a verifier that does not trust the DB.
--
-- One row = one whole-system anchor (all families, every chained table, captured atomically).
-- Append-only. The chain of anchors (prev_anchor_hash/anchor_hash) makes
-- deletion/replacement of an INTERIOR anchor detectable; deletion of the TAIL anchors is
-- only caught by an out-of-band retained copy (the deferred export seam). See
-- services/integrity_anchor_service.py for the honest trust boundary.
CREATE TABLE integrity_anchors (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    anchor_seq       BIGINT NOT NULL UNIQUE,             -- total order over anchors (clock-independent)
    created_at       TIMESTAMPTZ NOT NULL DEFAULT timezone('utc', now()),
    prev_anchor_hash TEXT,                               -- anchor_hash of anchor_seq-1 (NULL = genesis)
    anchor_root      TEXT NOT NULL,                      -- sha256 over the canonical sorted heads
    anchor_hash      TEXT NOT NULL,                      -- chain_row_hash(prev_anchor_hash, signed_core)
    heads            JSONB NOT NULL,                     -- sorted [{family_identifier, table, height, head_row_hash}]
    chain_count      INTEGER NOT NULL,                   -- len(heads)
    key_id           TEXT NOT NULL,                      -- signing key id (or 'unsigned')
    algo             TEXT NOT NULL DEFAULT 'ed25519'     -- signature algorithm ('ed25519' | 'unsigned')
                         CHECK (algo IN ('ed25519', 'unsigned')),
    public_key       TEXT,                               -- base64 raw Ed25519 public key (auditor reference)
    signature        TEXT,                               -- base64 Ed25519 signature over canonical_json(signed_core)
    CHECK (
        (algo = 'ed25519' AND signature IS NOT NULL AND public_key IS NOT NULL)
        OR (algo = 'unsigned' AND signature IS NULL AND public_key IS NULL)
    )
);


-- Append-only: a signed anchor must never change. No FK carve-out (no nullable FKs), so
-- ANY update or delete is rejected.
CREATE FUNCTION integrity_anchors_block_mutation() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'integrity_anchors is append-only; DELETE is not permitted';
    END IF;
    RAISE EXCEPTION 'integrity_anchors is append-only; UPDATE is not permitted';
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER integrity_anchors_immutable
    BEFORE UPDATE OR DELETE ON integrity_anchors
    FOR EACH ROW EXECUTE FUNCTION integrity_anchors_block_mutation();

-- The runtime role's (coga_app) grants and REVOKEs for the append-only tables are in
-- 05_grants.sql, after its broad GRANT ON ALL TABLES.

-- ---------------------------------------------------------------------------
-- qc_threshold_changes — append-only QC cut-off history
-- ---------------------------------------------------------------------------
-- The table lives in 03_assay (next to the thresholds it records); the
-- immutability trigger lives here with the other append-only guards. A cut-off
-- decides whether the device reports a run as inadequate, so its history must not
-- be rewritable — otherwise a past configuration could be made to look like
-- something other than what was actually in force when a case was released.
-- The FK-to-NULL unlink on user deletion is the one permitted change, mirroring
-- the carve-out the clinical-audit guard makes.
CREATE FUNCTION qc_threshold_changes_block_mutation() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'qc_threshold_changes is append-only; DELETE is not permitted';
    END IF;
    IF (NEW.changed_by IS NOT NULL AND NEW.changed_by IS DISTINCT FROM OLD.changed_by)
        OR (to_jsonb(NEW) - 'changed_by') IS DISTINCT FROM (to_jsonb(OLD) - 'changed_by') THEN
        RAISE EXCEPTION 'qc_threshold_changes is append-only; UPDATE is not permitted';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER qc_threshold_changes_immutable
    BEFORE UPDATE OR DELETE ON qc_threshold_changes
    FOR EACH ROW EXECUTE FUNCTION qc_threshold_changes_block_mutation();

-- ---------------------------------------------------------------------------
-- import_delivery_revisions — append-only corrections of a delivered package
-- ---------------------------------------------------------------------------
-- The table lives in 03_assay (next to the deliveries it corrects). A revision is the record of
-- what a person changed in a pipeline's package before its import, and why: the import reads the
-- package it ends with, and the family's record names it. It must not be rewritable. DELETE is
-- blocked; UPDATE is blocked but for the ON DELETE SET NULL that nulls created_by when an account
-- is removed (created_by_name keeps who it was).
CREATE FUNCTION import_delivery_revisions_block_mutation() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'import_delivery_revisions is append-only; DELETE is not permitted';
    END IF;
    IF (NEW.created_by IS NOT NULL AND NEW.created_by IS DISTINCT FROM OLD.created_by)
        OR (to_jsonb(NEW) - 'created_by') IS DISTINCT FROM (to_jsonb(OLD) - 'created_by') THEN
        RAISE EXCEPTION 'import_delivery_revisions is append-only; UPDATE is not permitted';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER import_delivery_revisions_immutable
    BEFORE UPDATE OR DELETE ON import_delivery_revisions
    FOR EACH ROW EXECUTE FUNCTION import_delivery_revisions_block_mutation();

-- ---------------------------------------------------------------------------
-- family_structure_versions — append-only, hash-chained pedigree history
-- ---------------------------------------------------------------------------
-- The table lives in 03_assay (next to the pedigree it records). A structure version is
-- the record of a family's pedigree at a change (members, their sex, role and status, and
-- the relationships), which the segregation, the haplotypes and the ranking rest on, so it
-- must not be rewritable. DELETE is blocked. UPDATE is blocked except the
-- ON DELETE SET NULL cascades that null created_by or family_id when an account or the
-- family is removed (family_identifier keeps the family, and the chain is partitioned on
-- it).
CREATE FUNCTION family_structure_versions_block_mutation() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'family_structure_versions is append-only; DELETE is not permitted';
    END IF;
    IF (NEW.created_by IS NOT NULL AND NEW.created_by IS DISTINCT FROM OLD.created_by)
        OR (NEW.family_id IS NOT NULL AND NEW.family_id IS DISTINCT FROM OLD.family_id)
        OR (to_jsonb(NEW) - 'created_by' - 'family_id')
             IS DISTINCT FROM (to_jsonb(OLD) - 'created_by' - 'family_id') THEN
        RAISE EXCEPTION 'family_structure_versions is append-only; UPDATE is not permitted';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER family_structure_versions_immutable
    BEFORE UPDATE OR DELETE ON family_structure_versions
    FOR EACH ROW EXECUTE FUNCTION family_structure_versions_block_mutation();

-- The exploratory ancestry PCA (outside the intended purpose; docs/ancestry-pca.md): its
-- public reference snapshots, jobs and results. A projection reads the family's stored
-- callsets. Nothing here enters a sign-out. The references and results are append-only.
CREATE TABLE ancestry_reference_panels (
    sha256 text PRIMARY KEY CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    snapshot jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE ancestry_runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    family_uuid uuid NOT NULL,
    family_identifier text NOT NULL,
    project_id uuid NOT NULL,
    reference_sha256 text NOT NULL REFERENCES ancestry_reference_panels(sha256),
    -- A user's request, or the worker's own once the family's genotypes changed (no user).
    requested_by uuid,
    trigger text NOT NULL DEFAULT 'user' CONSTRAINT ancestry_runs_trigger_check CHECK (trigger IN ('user','automatic')),
    CONSTRAINT ancestry_runs_requester_check CHECK (trigger = 'automatic' OR requested_by IS NOT NULL),
    -- The family's small-variant data version the run was queued for, then the one it read.
    storage_version text,
    status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','completed','failed','interrupted')),
    error text,
    requested_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    finished_at timestamptz
);
CREATE INDEX ancestry_runs_queue ON ancestry_runs(status, requested_at);
CREATE INDEX ancestry_runs_family ON ancestry_runs(family_uuid, project_id, requested_at DESC);
CREATE TABLE ancestry_results (
    run_id uuid PRIMARY KEY REFERENCES ancestry_runs(id),
    -- The family's small-variant data version the projection read.
    storage_version text,
    reference_sha256 text NOT NULL REFERENCES ancestry_reference_panels(sha256),
    samples jsonb NOT NULL,
    calculation_version text NOT NULL,
    assumptions jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE FUNCTION ancestry_reference_panels_block_mutation() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'ancestry_reference_panels is append-only; % is not permitted', TG_OP;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER ancestry_reference_panels_no_mutation BEFORE UPDATE OR DELETE ON ancestry_reference_panels
    FOR EACH ROW EXECUTE FUNCTION ancestry_reference_panels_block_mutation();
CREATE FUNCTION ancestry_results_block_mutation() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'ancestry_results is append-only; % is not permitted', TG_OP;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER ancestry_results_no_mutation BEFORE UPDATE OR DELETE ON ancestry_results
    FOR EACH ROW EXECUTE FUNCTION ancestry_results_block_mutation();
-- A user's choice, per individual, of how the ancestry PCA reads it (ancestry_choices.py):
-- CoGA's own reading (auto), one callset, possibly with the regions it covers, or left out.
-- The latest choice of an individual holds; append-only, so each calculation's is kept.
CREATE TABLE ancestry_sample_choices (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    family_uuid uuid NOT NULL,
    project_id uuid NOT NULL,
    sample_id text NOT NULL,
    mode text NOT NULL CONSTRAINT ancestry_sample_choices_mode_check CHECK (mode IN ('auto','callset','exclude')),
    -- A stored callset.
    callset text CONSTRAINT ancestry_sample_choices_callset_check
        CHECK (callset IN ('clair3','nipt','glimpse2')),
    -- The regions the chosen callset covers, as the reference markers inside them; never a file.
    regions jsonb,
    chosen_by uuid NOT NULL,
    chosen_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT ancestry_sample_choices_callset_mode_check CHECK ((mode = 'callset') = (callset IS NOT NULL)),
    CONSTRAINT ancestry_sample_choices_regions_check CHECK (regions IS NULL OR mode = 'callset')
);
CREATE INDEX ancestry_sample_choices_family
    ON ancestry_sample_choices(family_uuid, project_id, sample_id, chosen_at DESC);
CREATE FUNCTION ancestry_sample_choices_block_mutation() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'ancestry_sample_choices is append-only; % is not permitted', TG_OP;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER ancestry_sample_choices_no_mutation BEFORE UPDATE OR DELETE ON ancestry_sample_choices
    FOR EACH ROW EXECUTE FUNCTION ancestry_sample_choices_block_mutation();
-- The gene penetrance lists (02_reference.sql) are kept as each load stored them: which list
-- named a gene, and from which HPO release and PanelApp read, stays readable.
CREATE FUNCTION gene_penetrance_lists_block_mutation() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'gene_penetrance_lists is append-only; % is not permitted', TG_OP;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER gene_penetrance_lists_no_mutation BEFORE UPDATE OR DELETE ON gene_penetrance_lists
    FOR EACH ROW EXECUTE FUNCTION gene_penetrance_lists_block_mutation();
CREATE FUNCTION gene_penetrance_genes_block_mutation() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'gene_penetrance_genes is append-only; % is not permitted', TG_OP;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER gene_penetrance_genes_no_mutation BEFORE UPDATE OR DELETE ON gene_penetrance_genes
    FOR EACH ROW EXECUTE FUNCTION gene_penetrance_genes_block_mutation();

-- ---------------------------------------------------------------------------
-- family_record_changes — the revision of a family's record
-- ---------------------------------------------------------------------------
-- The family's Postgres rows the signed record reads (report_signout_service.build_report_snapshot)
-- and nothing else versions: the family row (its metadata: intake, import marks, QC profile, ROI),
-- its projects, members (their phenotype included), samples and relationships, its indications,
-- its annotation manifest, its analyses' gene panels, request numbers and packages
-- (family_package_deliveries, and the deliveries they name, whose source_change says what changed
-- in a folder since its import), its repeat and Paraphase calls, its coverage files
-- (sample_interval_track_sources), the four review tables (tags, notes, pair reviews and ACMG
-- included), its marked searches, its conventional NIPT's assessments, its PGT embryos'
-- conclusions, the clinical audit trail (panel use) and the pedigree's structure versions. Every
-- insert, update and delete of those rows adds one row per family and transaction here, by the
-- statement-level triggers below, so no writer can leave it out and a deleted review moves it as an
-- edited one does. The family's revision is the count of its rows
-- (family_record_revision.py): every transaction that changes the family's record adds one, which
-- shows when it commits, whichever commits first, and rows are removed only with the family, so the
-- count never returns to an earlier value. One row per transaction, not per statement: an import's
-- many statements add one.
-- No foreign key: the triggers take no lock on families (an import holds its row FOR UPDATE while
-- other writers add calls or reviews), and they skip a family that is being deleted, whose rows
-- the families trigger removes. Not a traceability record: a cache of results kept under it reads
-- the revision before the rows it versions.
CREATE TABLE family_record_changes (
    family_id uuid NOT NULL,
    transaction_id bigint DEFAULT txid_current() NOT NULL,
    CONSTRAINT family_record_changes_pkey PRIMARY KEY (family_id, transaction_id)
);

-- A change to rows that hold the family's UUID in family_id.
CREATE FUNCTION family_record_changed() RETURNS trigger AS $$
BEGIN
    INSERT INTO family_record_changes (family_id)
    SELECT f.id FROM families f WHERE f.id IN (SELECT family_id FROM changed_rows)
    ON CONFLICT DO NOTHING;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

-- A change to the family row itself; a deleted family's revision goes with it.
CREATE FUNCTION family_row_changed() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        DELETE FROM family_record_changes WHERE family_id IN (SELECT id FROM changed_rows);
    ELSE
        INSERT INTO family_record_changes (family_id)
        SELECT f.id FROM families f WHERE f.id IN (SELECT id FROM changed_rows)
        ON CONFLICT DO NOTHING;
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

-- A change to what the record reads of a delivery (its folder, fingerprint, state, source change
-- and listing), which is the record's for each family whose package names it. The watcher marks
-- every watched delivery seen each round (last_seen_at, missing_rounds): that moves no revision.
-- Only an update: a new delivery is named by no package yet, and one a package names cannot be
-- deleted (family_package_deliveries, ON DELETE RESTRICT).
CREATE FUNCTION delivery_record_changed() RETURNS trigger AS $$
BEGIN
    INSERT INTO family_record_changes (family_id)
    SELECT DISTINCT p.family_id
    FROM old_rows o
    JOIN changed_rows n ON n.id = o.id
    JOIN family_package_deliveries p ON n.id IN (p.delivery_id, p.reference_delivery_id)
    WHERE (o.folder_name, o.package_fingerprint, o.state, o.source_change, o.file_listing)
        IS DISTINCT FROM (n.folder_name, n.package_fingerprint, n.state, n.source_change, n.file_listing)
    ON CONFLICT DO NOTHING;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER families_record_change_insert AFTER INSERT ON families REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_row_changed();
CREATE TRIGGER families_record_change_update_new AFTER UPDATE ON families REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_row_changed();
CREATE TRIGGER families_record_change_update_old AFTER UPDATE ON families REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_row_changed();
CREATE TRIGGER families_record_change_delete AFTER DELETE ON families REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_row_changed();
CREATE TRIGGER import_deliveries_record_change_update AFTER UPDATE ON import_deliveries REFERENCING OLD TABLE AS old_rows NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION delivery_record_changed();
CREATE TRIGGER family_projects_record_change_insert AFTER INSERT ON family_projects REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_projects_record_change_update_new AFTER UPDATE ON family_projects REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_projects_record_change_update_old AFTER UPDATE ON family_projects REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_projects_record_change_delete AFTER DELETE ON family_projects REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_members_record_change_insert AFTER INSERT ON family_members REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_members_record_change_update_new AFTER UPDATE ON family_members REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_members_record_change_update_old AFTER UPDATE ON family_members REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_members_record_change_delete AFTER DELETE ON family_members REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_indications_record_change_insert AFTER INSERT ON family_indications REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_indications_record_change_update_new AFTER UPDATE ON family_indications REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_indications_record_change_update_old AFTER UPDATE ON family_indications REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_indications_record_change_delete AFTER DELETE ON family_indications REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_indication_members_record_change_insert AFTER INSERT ON family_indication_members REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_indication_members_record_change_update_new AFTER UPDATE ON family_indication_members REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_indication_members_record_change_update_old AFTER UPDATE ON family_indication_members REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_indication_members_record_change_delete AFTER DELETE ON family_indication_members REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER samples_record_change_insert AFTER INSERT ON samples REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER samples_record_change_update_new AFTER UPDATE ON samples REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER samples_record_change_update_old AFTER UPDATE ON samples REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER samples_record_change_delete AFTER DELETE ON samples REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_relationships_record_change_insert AFTER INSERT ON family_relationships REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_relationships_record_change_update_new AFTER UPDATE ON family_relationships REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_relationships_record_change_update_old AFTER UPDATE ON family_relationships REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_relationships_record_change_delete AFTER DELETE ON family_relationships REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_annotation_manifest_record_change_insert AFTER INSERT ON family_annotation_manifest REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_annotation_manifest_record_change_update_new AFTER UPDATE ON family_annotation_manifest REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_annotation_manifest_record_change_update_old AFTER UPDATE ON family_annotation_manifest REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_annotation_manifest_record_change_delete AFTER DELETE ON family_annotation_manifest REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_analysis_gene_panels_record_change_insert AFTER INSERT ON family_analysis_gene_panels REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_analysis_gene_panels_record_change_update_new AFTER UPDATE ON family_analysis_gene_panels REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_analysis_gene_panels_record_change_update_old AFTER UPDATE ON family_analysis_gene_panels REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_analysis_gene_panels_record_change_delete AFTER DELETE ON family_analysis_gene_panels REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER individual_hpo_record_change_insert AFTER INSERT ON individual_hpo REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER individual_hpo_record_change_update_new AFTER UPDATE ON individual_hpo REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER individual_hpo_record_change_update_old AFTER UPDATE ON individual_hpo REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER individual_hpo_record_change_delete AFTER DELETE ON individual_hpo REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_analysis_requests_record_change_insert AFTER INSERT ON family_analysis_requests REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_analysis_requests_record_change_update_new AFTER UPDATE ON family_analysis_requests REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_analysis_requests_record_change_update_old AFTER UPDATE ON family_analysis_requests REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_analysis_requests_record_change_delete AFTER DELETE ON family_analysis_requests REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_analysis_pregnancies_record_change_insert AFTER INSERT ON family_analysis_pregnancies REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_analysis_pregnancies_record_change_update_new AFTER UPDATE ON family_analysis_pregnancies REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_analysis_pregnancies_record_change_update_old AFTER UPDATE ON family_analysis_pregnancies REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_analysis_pregnancies_record_change_delete AFTER DELETE ON family_analysis_pregnancies REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_package_deliveries_record_change_insert AFTER INSERT ON family_package_deliveries REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_package_deliveries_record_change_update_new AFTER UPDATE ON family_package_deliveries REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_package_deliveries_record_change_update_old AFTER UPDATE ON family_package_deliveries REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_package_deliveries_record_change_delete AFTER DELETE ON family_package_deliveries REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER repeat_expansions_record_change_insert AFTER INSERT ON repeat_expansions REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER repeat_expansions_record_change_update_new AFTER UPDATE ON repeat_expansions REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER repeat_expansions_record_change_update_old AFTER UPDATE ON repeat_expansions REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER repeat_expansions_record_change_delete AFTER DELETE ON repeat_expansions REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER sample_paraphase_results_record_change_insert AFTER INSERT ON sample_paraphase_results REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER sample_paraphase_results_record_change_update_new AFTER UPDATE ON sample_paraphase_results REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER sample_paraphase_results_record_change_update_old AFTER UPDATE ON sample_paraphase_results REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER sample_paraphase_results_record_change_delete AFTER DELETE ON sample_paraphase_results REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER sample_gene_depths_record_change_insert AFTER INSERT ON sample_gene_depths REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER sample_gene_depths_record_change_update_new AFTER UPDATE ON sample_gene_depths REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER sample_gene_depths_record_change_update_old AFTER UPDATE ON sample_gene_depths REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER sample_gene_depths_record_change_delete AFTER DELETE ON sample_gene_depths REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER sample_interval_track_sources_record_change_insert AFTER INSERT ON sample_interval_track_sources REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER sample_interval_track_sources_record_change_update_new AFTER UPDATE ON sample_interval_track_sources REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER sample_interval_track_sources_record_change_update_old AFTER UPDATE ON sample_interval_track_sources REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER sample_interval_track_sources_record_change_delete AFTER DELETE ON sample_interval_track_sources REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER small_variant_reviews_record_change_insert AFTER INSERT ON small_variant_reviews REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER small_variant_reviews_record_change_update_new AFTER UPDATE ON small_variant_reviews REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER small_variant_reviews_record_change_update_old AFTER UPDATE ON small_variant_reviews REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER small_variant_reviews_record_change_delete AFTER DELETE ON small_variant_reviews REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER structural_variant_reviews_record_change_insert AFTER INSERT ON structural_variant_reviews REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER structural_variant_reviews_record_change_update_new AFTER UPDATE ON structural_variant_reviews REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER structural_variant_reviews_record_change_update_old AFTER UPDATE ON structural_variant_reviews REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER structural_variant_reviews_record_change_delete AFTER DELETE ON structural_variant_reviews REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER repeat_expansion_reviews_record_change_insert AFTER INSERT ON repeat_expansion_reviews REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER repeat_expansion_reviews_record_change_update_new AFTER UPDATE ON repeat_expansion_reviews REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER repeat_expansion_reviews_record_change_update_old AFTER UPDATE ON repeat_expansion_reviews REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER repeat_expansion_reviews_record_change_delete AFTER DELETE ON repeat_expansion_reviews REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER paraphase_reviews_record_change_insert AFTER INSERT ON paraphase_reviews REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER paraphase_reviews_record_change_update_new AFTER UPDATE ON paraphase_reviews REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER paraphase_reviews_record_change_update_old AFTER UPDATE ON paraphase_reviews REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER paraphase_reviews_record_change_delete AFTER DELETE ON paraphase_reviews REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER marked_searches_record_change_insert AFTER INSERT ON marked_searches REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER marked_searches_record_change_update_new AFTER UPDATE ON marked_searches REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER marked_searches_record_change_update_old AFTER UPDATE ON marked_searches REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER marked_searches_record_change_delete AFTER DELETE ON marked_searches REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER cnipt_target_assessments_record_change_insert AFTER INSERT ON cnipt_target_assessments REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER cnipt_target_assessments_record_change_update_new AFTER UPDATE ON cnipt_target_assessments REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER cnipt_target_assessments_record_change_update_old AFTER UPDATE ON cnipt_target_assessments REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER cnipt_target_assessments_record_change_delete AFTER DELETE ON cnipt_target_assessments REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER pgt_embryo_conclusions_record_change_insert AFTER INSERT ON pgt_embryo_conclusions REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER pgt_embryo_conclusions_record_change_update_new AFTER UPDATE ON pgt_embryo_conclusions REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER pgt_embryo_conclusions_record_change_update_old AFTER UPDATE ON pgt_embryo_conclusions REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER pgt_embryo_conclusions_record_change_delete AFTER DELETE ON pgt_embryo_conclusions REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
-- The clinical audit trail and the pedigree's structure versions are append-only: only their
-- inserts change them.
CREATE TRIGGER clinical_audit_events_record_change_insert AFTER INSERT ON clinical_audit_events REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();
CREATE TRIGGER family_structure_versions_record_change_insert AFTER INSERT ON family_structure_versions REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION family_record_changed();

-- ---------------------------------------------------------------------------
-- cohort_membership_changes — the revision of every family's samples, members and purpose
-- ---------------------------------------------------------------------------
-- What a monogenic NIPT record's recurrence counts read of the other families: the cfDNA samples
-- of every patient family (samples.metadata: their assays and capture panel; families.purpose), the
-- active fathers of their families (family_members) and the families that own those samples
-- (nipt_artifact_pg). Every insert, update and delete of samples or family_members and every
-- change of a purpose, in any family, adds one row per transaction here, by the triggers below, so
-- no writer can leave it out. The revision is the count of the rows (cohort_membership_revision,
-- family_record_revision.py): every transaction that changes one of them adds one, which shows when
-- it commits, whichever commits first, and no row is ever removed, so the count never returns to an
-- earlier value (a digest of the other families' revisions could: a sample tagged nipt_cfdna and
-- untagged again leaves the cohort as it was). A statement that changes no row adds none. Not a
-- traceability record: a cache of results kept under it reads the revision before the rows it
-- versions.
CREATE TABLE cohort_membership_changes (
    transaction_id bigint DEFAULT txid_current() NOT NULL,
    CONSTRAINT cohort_membership_changes_pkey PRIMARY KEY (transaction_id)
);

CREATE FUNCTION cohort_membership_changed() RETURNS trigger AS $$
BEGIN
    INSERT INTO cohort_membership_changes (transaction_id)
    SELECT txid_current() WHERE EXISTS (SELECT 1 FROM changed_rows)
    ON CONFLICT DO NOTHING;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER samples_cohort_change_insert AFTER INSERT ON samples REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION cohort_membership_changed();
CREATE TRIGGER samples_cohort_change_update AFTER UPDATE ON samples REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION cohort_membership_changed();
CREATE TRIGGER samples_cohort_change_delete AFTER DELETE ON samples REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION cohort_membership_changed();
CREATE TRIGGER family_members_cohort_change_insert AFTER INSERT ON family_members REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION cohort_membership_changed();
CREATE TRIGGER family_members_cohort_change_update AFTER UPDATE ON family_members REFERENCING NEW TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION cohort_membership_changed();
CREATE TRIGGER family_members_cohort_change_delete AFTER DELETE ON family_members REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT EXECUTE FUNCTION cohort_membership_changed();

-- A family's purpose says whether its samples count at all. By row, on that column alone: the
-- family row is written at every status, mark and import, which moves no other family's counts.
CREATE FUNCTION family_purpose_changed() RETURNS trigger AS $$
BEGIN
    INSERT INTO cohort_membership_changes DEFAULT VALUES ON CONFLICT DO NOTHING;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER families_cohort_change_purpose AFTER UPDATE OF purpose ON families
    FOR EACH ROW WHEN (OLD.purpose IS DISTINCT FROM NEW.purpose) EXECUTE FUNCTION family_purpose_changed();

-- ---------------------------------------------------------------------------
-- reference_changes — the revision of the reference data a signed record reads
-- ---------------------------------------------------------------------------
-- The reference rows a signed record reads beside the family's own: the assembly and its
-- chromosomes (cytobands), the gene reference (genes, gene_info, gene_names), the loaded releases
-- of every reference dataset, ClinVar's included (reference_dataset_imports), the gene panels with
-- their genes and regions, the HPO release (hpo_term), Monarch's gene-disease links, the lists of
-- genes with incomplete penetrance, the repeat catalogue and the QC thresholds. Every statement that
-- writes one of these tables adds one row per transaction here, by the statement-level triggers
-- below (a TRUNCATE included), so no writer can leave it out. The revision is the count of the
-- rows (reference_revision, family_record_revision.py): it moves when such a transaction commits,
-- whichever commits first, and no row is ever removed, so it never returns to an earlier value.
-- A statement that changes no row adds one too: it only makes a kept result be computed again.
-- Not a traceability record: a cache of results kept under it reads the revision before the rows
-- it versions.
CREATE TABLE reference_changes (
    transaction_id bigint DEFAULT txid_current() NOT NULL,
    CONSTRAINT reference_changes_pkey PRIMARY KEY (transaction_id)
);

CREATE FUNCTION reference_changed() RETURNS trigger AS $$
BEGIN
    INSERT INTO reference_changes (transaction_id) VALUES (txid_current()) ON CONFLICT DO NOTHING;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER assemblies_reference_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON assemblies FOR EACH STATEMENT EXECUTE FUNCTION reference_changed();
CREATE TRIGGER chromosomes_reference_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON chromosomes FOR EACH STATEMENT EXECUTE FUNCTION reference_changed();
CREATE TRIGGER genes_reference_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON genes FOR EACH STATEMENT EXECUTE FUNCTION reference_changed();
CREATE TRIGGER gene_info_reference_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON gene_info FOR EACH STATEMENT EXECUTE FUNCTION reference_changed();
CREATE TRIGGER gene_names_reference_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON gene_names FOR EACH STATEMENT EXECUTE FUNCTION reference_changed();
CREATE TRIGGER reference_dataset_imports_reference_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON reference_dataset_imports FOR EACH STATEMENT EXECUTE FUNCTION reference_changed();
CREATE TRIGGER gene_panels_reference_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON gene_panels FOR EACH STATEMENT EXECUTE FUNCTION reference_changed();
CREATE TRIGGER gene_panel_genes_reference_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON gene_panel_genes FOR EACH STATEMENT EXECUTE FUNCTION reference_changed();
CREATE TRIGGER gene_panel_regions_reference_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON gene_panel_regions FOR EACH STATEMENT EXECUTE FUNCTION reference_changed();
CREATE TRIGGER hpo_term_reference_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON hpo_term FOR EACH STATEMENT EXECUTE FUNCTION reference_changed();
CREATE TRIGGER monarch_gene_disease_reference_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON monarch_gene_disease FOR EACH STATEMENT EXECUTE FUNCTION reference_changed();
CREATE TRIGGER gene_penetrance_lists_reference_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON gene_penetrance_lists FOR EACH STATEMENT EXECUTE FUNCTION reference_changed();
CREATE TRIGGER gene_penetrance_genes_reference_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON gene_penetrance_genes FOR EACH STATEMENT EXECUTE FUNCTION reference_changed();
CREATE TRIGGER repeat_loci_reference_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON repeat_loci FOR EACH STATEMENT EXECUTE FUNCTION reference_changed();
CREATE TRIGGER repeat_locus_count_units_reference_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON repeat_locus_count_units FOR EACH STATEMENT EXECUTE FUNCTION reference_changed();
CREATE TRIGGER qc_threshold_profiles_reference_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON qc_threshold_profiles FOR EACH STATEMENT EXECUTE FUNCTION reference_changed();
CREATE TRIGGER qc_thresholds_reference_change AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON qc_thresholds FOR EACH STATEMENT EXECUTE FUNCTION reference_changed();
