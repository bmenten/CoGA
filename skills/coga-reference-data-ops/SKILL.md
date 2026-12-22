---
name: coga-reference-data-ops
description: Bootstrap, refresh, upload, and troubleshoot CoGA's reference assemblies, cytobands, gene loci, ClinVar, clinical CNV knowledgebase, DGV, HPO, Monarch, gene reference cache, incomplete-penetrance lists, TRGT repeat count-unit corrections, and NIPT artifact lists. Use when preparing or maintaining reference data in a CoGA instance.
---

# Operating CoGA Reference Data & Knowledgebases

Use this skill when checking, bootstrapping, refreshing, or troubleshooting reference data on a CoGA deployment. All mutation endpoints below require an `admin` account (`Authorization: Bearer <token>`). The token is a signed-in person's session: `POST /api/auth/login` gives one only where the instance uses password sign-in (`GET /api/auth/config` answers neither `microsoft` nor `cas`). With organisation sign-in CoGA has no credential for a machine: an administrator does these steps in the interface, and an agent relies on what CoGA loads by itself (section 2).

## 1. Check Reference Readiness Before Importing Families

Before importing any family package, verify that its assembly exists and has its reference layers loaded:

```http
GET /api/assemblies/reference-status
```

An empty genome viewer or empty gene search almost always means cytobands or gene loci are missing for that assembly.

## 2. Startup Bootstrap vs. Admin Actions

On startup, CoGA automatically fills missing reference tables (leaving populated tables untouched) according to `REFERENCE_BOOTSTRAP_*` settings in `.env`:

- **GRCh38** (default): cytobands (UCSC `hg38`, or pinned backup `data/ref-data/cytobands/hg38.cytoBandIdeo.txt.gz`), GENCODE gene loci, GRCh38 segmental duplications (ClinGen V2.1 BED — **must match pinned SHA-256 byte for byte**), background Clinical CNV KB build, pinned DGV release, weekly ClinVar load (`CLINVAR_WEEKLY_LOAD`), HPO ontology (latest release or pinned backup `data/ref-data/hpo/hp.obo`), Monarch associations, incomplete-penetrance gene list (`GENE_PENETRANCE_WEEKLY_LOAD`), and first gene-reference sync.
- **TRGT repeat catalogue (`STRchive-loci.json`)**: refreshed on every start; CoGA **refuses to start** if `TRGT_STRCHIVE_LOCI_PATH` does not match the shipped release byte for byte.
- **T2T-CHM13v2.0**: off by default (`REFERENCE_BOOTSTRAP_T2T=true` to enable). Segmental duplications from the shipped GRCh38 file are intentionally skipped for non-GRCh38 assemblies—upload that assembly's own file instead.

## 3. Admin API Endpoints by Dataset

### Assemblies & Per-Assembly Uploads
- **List assemblies & status:** `GET /api/assemblies`, `GET /api/assemblies/reference-status`, `GET /api/assemblies/reference-import/recent`
- **Auto-import assembly from UCSC:** `POST /api/assemblies/reference-import` (also queues missing Clinical CNV KB and DGV loads for GRCh37/GRCh38).
- **Create assembly:** `POST /api/assemblies`
- **Upload a specific dataset for an assembly:**
  ```http
  POST /api/assemblies/{assembly_id}/reference-upload/{dataset_type}?overwrite=false
  ```
  `dataset_type` ∈ `{cytobands, genes, blacklist, clinical_cnvs, segmental_duplications, dgv}`.

### Knowledgebases & Ontologies
| Source | Status / Inspect | Trigger Load / Refresh |
| --- | --- | --- |
| ClinVar (ClickHouse, per assembly) | `GET /api/admin/clinvar/status` | `POST /api/admin/clinvar/load` |
| Clinical CNV KB (ClinGen + ClinVar + cytobands) | `GET /api/admin/clinical-cnv-kb/status` | `POST /api/admin/clinical-cnv-kb/rebuild` |
| DGV | `GET /api/admin/dgv/status` | `POST /api/admin/dgv/load` |
| HPO ontology | `GET /api/admin/hpo/summary`, `GET /api/admin/hpo/release-check` | `POST /api/admin/hpo/sync` |
| Monarch (gene–disease, disease–phenotype) | `GET /api/admin/monarch/status`, `GET /api/admin/monarch/search` | `POST /api/admin/monarch/refresh` |
| Gene reference cache (HGNC, ClinGen, GenCC, ClinVar, dbNSFP) | `GET /api/admin/gene-reference/status` | `POST /api/admin/gene-reference/refresh-all`, `POST /api/admin/gene-reference/refresh-gene` |
| Incomplete-penetrance gene list (HPO + PanelApp) | `GET /api/admin/gene-penetrance/status` | `POST /api/admin/gene-penetrance/load` |

### Clinical Calibration & Artifact Lists
- **TRGT repeat count-unit corrections** (QA-controlled offsets added to TRGT counts before classification; never overwritten on startup):
  - `GET /api/admin/repeat-loci`
  - `PUT /api/admin/repeat-loci/{locus_id}/count-units`
- **NIPT artifact list** (scoped by capture panel / `assay_panel`):
  - `GET /api/admin/nipt/artifacts`, `GET /api/admin/nipt/artifacts/scopes`
  - `POST /api/admin/nipt/artifacts`, `DELETE /api/admin/nipt/artifacts/{artifact_id}`
  - Bulk import: `POST /api/admin/nipt/artifacts/import`
  - Auto-seed from cohort recurrence: `GET /api/admin/nipt/artifacts/auto-seed/preview`, then `POST /api/admin/nipt/artifacts/auto-seed`

## 4. Helper Scripts (Container / CLI)

When preparing files offline or loading custom reference datasets in the backend container:
- **GENCODE GTF → CCDS gene BED:** `python scripts/gtf_to_ccds_gene_bed.py ...`
- **Stream a custom DGV file into Postgres:**
  ```bash
  PYTHONPATH=/app python /app/scripts/import_dgv.py --assembly GRCh38 --file /data/ref-data/<dgv-file>.txt
  ```
- **Clinical CNV KB builder:** `scripts/clinical_cnv_knowledgebase.py` (enforces pinned `CLINGEN_RECURRENT_CNV_SHA256` for GRCh38 and GRCh37 and records full SHA-256 digests of every source file it reads).

## 5. Common Failure Modes & Fixes

- **Pinned SHA-256 mismatch (STRchive, segmental duplications, HPO backup, ClinGen recurrent CNV):** CoGA refuses modified files and logs both expected and observed digests. Restore the exact repository-shipped or pinned release file unchanged.
- **Clinical CNV KB rebuild fails mid-run:** The rebuild runs up to 2 hours and verifies the initiating admin account is still an active admin both at start and before committing; it also aborts cleanly (leaving existing rows intact) if ClinGen dosage curation or recurrent CNV files cannot be loaded.
- **Slow initial gene-reference sync:** Without a local dbNSFP gene file (`GENE_REFERENCE_DBNSFP_GENE_PATH`), every gene costs an NCBI request and dbNSFP fields stay empty. Mount the dbNSFP file before starting the sync.
- **Monarch loaded but no Mendeliome panel:** Startup never creates user-owned gene panels; generate the Mendeliome panel via the Gene Panels workflow under an account.
