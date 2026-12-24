---
name: coga-import-and-deliveries-api
description: Drive CoGA's HTTP API to list, register, inspect, correct, dry-run, approve, refuse, or archive family package deliveries, monitor import jobs, and perform admin single-file uploads (PED, small variants, SVs, TRGT repeats, BED tracks). Use when automating CoGA data ingestion with a signed-in account or troubleshooting import API calls.
---

# Importing Data Into CoGA via the HTTP API

Use this skill when interacting with a running CoGA instance's `/api` to manage package deliveries, trigger or monitor imports, or upload individual files.

## 1. Authentication & Role Requirements

Every request carries `Authorization: Bearer <token>`: the session of a signed-in person. CoGA has no API key, service account or other credential for a machine. Ask the instance how its users sign in (`GET /api/auth/config`, which needs no sign-in):

| Answer | How a token is obtained | What an agent can do |
| --- | --- | --- |
| `microsoft` and `cas` both `null` (password sign-in) | `POST /api/auth/login` with JSON `email` and `password` returns `access_token` | Sign in with the account an administrator activated and gave the role below |
| `microsoft` or `cas` set (organisation sign-in) | Only in the browser, by the person. `POST /api/auth/login` answers `403` | No API sign-in of its own: deliver through the watched import folder, and leave the API steps to a signed-in superuser or administrator |

- With organisation sign-in, never use the emergency administrator's password for automation: it works only while an operator has switched the emergency sign-in on, and every use is flagged in the audit log. Never ask a person for their password or their session's token: every request is recorded as that person's act.
- A delivery through a watched import folder needs no API sign-in (skill `coga-package-delivery`). A superuser or administrator then approves it on the Package Import page.
- A token from `POST /api/auth/login` lasts two hours by default and cannot be refreshed: on `401`, sign in again. `429` carries `Retry-After`. `POST /api/auth/logout` ends every session of the account, on every device.

Always percent-encode path segments (`family_id`, `sample_id`, `delivery_id`, `job_id`) so IDs containing special characters cannot alter the route.

| Operation | Required Role |
| --- | --- |
| List/add/correct/refuse/archive deliveries; approve `cancel` or `update`; dry-run; poll import jobs | `superuser` or `admin` |
| Approve `overwrite` (non-dry-run); upload PED or single data files; replace existing family | `admin` only |

*Note:* Records outside a caller's project scope answer `404` identically to non-existent records.

## 2. Package Deliveries Workflow (Recommended Path)

### A. List & Register Deliveries
- **List deliveries:** `GET /api/family-imports/deliveries?state=ready&state=needs_attention&limit=100` (`state` is repeatable).
- **Discover folders under import roots:** `GET /api/family-imports/packages`
- **Register a folder by hand** (creates a `manual` delivery from a folder under `FAMILY_IMPORT_ROOTS` without modifying the folder):
  ```http
  POST /api/family-imports/deliveries
  Content-Type: application/json

  {
    "folder_path": "/data/imports/LR-WGS/FAM001",
    "project_id": "<project-uuid>",
    "family_id": "FAM001",
    "analysis_type": "long_read_wgs"
  }
  ```
  Include `"pregnancy_id": "ZW2026-001"` when `analysis_type` is `monogenic_nipt` or `conventional_nipt` (omit for all others).

### B. Inspect & Correct a Delivery Before Approval
1. **Read current package & revisions:** `GET /api/family-imports/deliveries/{delivery_id}/package`
   - Returns the effective package, original pipeline file, CoGA proposals, validation issues, `revision` number, and `warnings_sha256`.
2. **Submit a correction (append-only revision):** `POST /api/family-imports/deliveries/{delivery_id}/revisions`
   ```json
   {
     "revision": 0,
     "reason": "Set clinical status and HPO terms from laboratory order",
     "changes": [
       { "path": ["members", "PROBAND", "clinical_status"], "value": "affected" },
       { "path": ["family", "roi"], "value": "CFTR" }
     ]
   }
   ```
   - Provide **either** `changes` (list of `{path, value}`, `value: null` removes a field) **or** `package` (the whole edited package object) — never both.
   - `revision` must match the latest revision you inspected (optimistic concurrency guard; `0` if uncorrected).
   - `reason` is mandatory plain text (recorded on the audit trail and frozen into signed records).
   - **Field editability rules:**
     - **Fixed (refused):** `schema`, `pipeline`, `assembly`, `family.family_id`, `sample_id`, `files`, `qc`. Refuse the delivery and re-run the pipeline instead.
     - **Pipeline-pedigree-guarded:** `sex`, `father`, `mother`, `couples` (and adding/removing members with parents) are refused while any dataset listed in `pipeline_used_pedigree` remains enabled in the import.
     - **Laboratory-correctable:** `project` (same assembly), `analysis_type`, `pregnancy_id`, `pregnancy_facts`, `role`, `clinical_status`, carrier fields, `tissue`, `hpo`, `related_to`, `same_individual_as`, `family.indications` (the whole list, one change: path `["family", "indications"]`), dataset enable/disable and options (`vcf_sample`, `source_format`, `exclude_filters`, coverage `content`).

### C. Dry-Run, Approve, Refuse, or Archive
- **Approve (dry-run first, then real import):** `POST /api/family-imports/deliveries/{delivery_id}/approve`
  ```json
  {
    "revision": 1,
    "dry_run": true,
    "conflict_mode": "cancel",
    "acknowledge_warnings": true,
    "warnings_sha256": "<64-char sha256 from delivery>"
  }
  ```
  - `conflict_mode`: `"cancel"` (new family), `"update"` (existing family: add/update without destructive overwrite), or `"overwrite"` (admin-only full replacement for non-dry-run).
  - If the delivery has warnings, both `acknowledge_warnings: true` and the exact `warnings_sha256` from the delivery are required; if warnings changed since inspection, CoGA refuses approval.
- **Poll import job until terminal state:** `GET /api/family-imports/{job_id}` (the full job: log, validation issues, dataset reports). `GET /api/family-imports?limit=25` lists recent jobs as summaries (id, family, status, timestamps, requester, the running dataset's progress) without those; read a job's own route for its log and reports.
- **Refuse an open delivery:** `POST /api/family-imports/deliveries/{delivery_id}/refuse` with `{ "reason": "..." }` (for the new delivery of a folder that changed after its import, this settles that change: sign-out asks for no reason, and the signed record states the refusal and its reason).
- **Confirm an archived (gone) package folder** after import: `POST /api/family-imports/deliveries/{delivery_id}/archive` with `{ "reason": "..." }` (clears the gone-folder warning on sign-out).
- **After an import:** a package folder that is settled with an import (a delivery imported, none open) is looked at every 30 minutes, not each watch round: its change after import (`changed_after_import`) or a new delivery of it can take that long to be listed. A sign-out checks the folder itself.

## 3. Admin Single-File Uploads

Use only when loading or replacing a single dataset outside package import (`admin` role required). All endpoints refuse to replace existing data (`409`) unless `overwrite=true` is passed; files are validated in full before replacing stored rows.

| Data | Endpoint | Required / Key Parameters |
| --- | --- | --- |
| PED file | `POST /api/ped/upload` | Multipart file; creates/replaces pedigree metadata |
| Manual pedigree JSON | `POST /api/ped/manual` | `ManualPedFamilyCreate` JSON body (`family_id`, `members[]`, optional `project_id`, `couples`, `metadata`) |
| Family small variants (VCF) | `POST /api/families/{family_id}/small-variants/upload` | `source_format` (`auto`, `haplotypecaller`, `mutect2`, `clair3`, `deepvariant`, `glimpse2`, `mito`), `overwrite` (`bool`). Note: `nipt` callset is package-import only (`422` here). |
| Structural variants (VCF) | `POST /api/structural-variants/upload/{sample_id}` | Multipart VCF, `overwrite` (`bool`); reads that sample's own column (`per_sample_vcf_column`). |
| Repeat expansions (TRGT VCF) | `POST /api/repeat-expansions/upload/{sample_id}` | Multipart TRGT VCF, `overwrite` (`bool`); must contain ≥ 1 valid TRGT record for the sample. |
| Interval tracks (BED) | `POST /api/bed/upload/{sample_id}/{bed_type}` | `bed_type` ∈ `{coverage, segments, apcad, apcad_pcf}` (haplotypes cannot be uploaded as BED). **When `bed_type=coverage`, query param `content=read_depth` or `content=log2_ratio` is mandatory (`422` if missing or passed for other track types).** |

## 4. Handling Incomplete / Interrupted Uploads

Single-file uploads and data deletions stamp `families.metadata.import_unfinished` before writing to ClickHouse and clear it on commit. If a network drop or process crash interrupts a write mid-way, the family carries an unfinished-import banner and sign-out warns until the affected dataset is re-uploaded cleanly with `overwrite=true`.
