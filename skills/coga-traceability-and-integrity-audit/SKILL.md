---
name: coga-traceability-and-integrity-audit
description: Audit CoGA's frozen signed analysis records, look up analyses by EPD report code, inspect evidence drift and clinical audit trails, verify per-family hash chains, create and verify Ed25519 integrity anchors, and verify stored source-file SHA-256 checksums. Use for QA audits, EPD linkage checks, or integrity verification against a CoGA instance.
---

# Auditing CoGA Signed Records & Tamper Evidence

Use this skill when performing QA verification, EPD-to-CoGA traceability checks, or tamper-evidence monitoring against a CoGA deployment.

Every request carries `Authorization: Bearer <token>`. The token is a signed-in person's session: `POST /api/auth/login` gives one only where the instance uses password sign-in (`GET /api/auth/config` answers neither `microsoft` nor `cas`). With organisation sign-in CoGA has no credential for a machine, so a signed-in person runs these checks.

## 1. Device Boundary Reminder

CoGA's IVDR boundary is _annotated VCF → closed, frozen analysis in CoGA_. The patient's clinical report is drafted and medically signed outside CoGA (in the hospital EPD) and links 1:1 to a frozen CoGA sign-out via its **report code**. CoGA sign-out is the analytical (supervisor) sign-off, never the medical one.

## 2. Traceability & Signed-Record Lookup (Project-Scoped User / Supervisor)

| Check | Endpoint | What It Returns |
| --- | --- | --- |
| Resolve EPD report code | `GET /api/report-codes/{code}` | Maps a report code to its family, signed version and outcome, with the later version of the analysis that supersedes it in `superseded_by`, else `null` (answers `404` if unknown or outside caller's projects). |
| List signed versions | `GET /api/families/{family_id}/report/sign-outs` | All frozen sign-out versions for the family (append-only). |
| Read frozen snapshot | `GET /api/families/{family_id}/report/sign-outs/{version}` | The exact frozen, content-hashed `ReportSnapshot` JSON (software version, git commit, reference/annotation manifest, members with tissues, findings, QC, gates, acknowledgements), under `snapshot`. The record names its format (`record_format`), whose JSON Schema is `docs/schemas/coga-signed-record-1.schema.json`; `outcome` is what the signer concluded: a code (`finding`, `uncertain`, `no_finding`, `inconclusive`), the words shown, what did not fit it (`contradicted_by`) and the reason; `null` for a PGT and a conventional NIPT. It is analytical: `no_finding` does not exclude a disease. A version that amends an earlier one names it with the category and the reason (`amendment`). |
| Check live data vs. signed record | `GET /api/families/{family_id}/report/sign-out-check` | Recomputes sections from current data and lists any section that changed since sign-out (`changed_sections`), and for a PGT family the indications whose embryo calls changed (`changed_indications`), and whether an embryo's copy number (`changed_copy_number`) or the analyst's conclusion on it (`changed_conclusions`) did. |
| Evidence / classification drift | `GET /api/families/{family_id}/classification-drift` | Compares each reviewed variant's frozen evidence snapshot against current data/annotations. |
| Clinical audit trail | `GET /api/families/{family_id}/clinical-audit` | Hash-chained chronological record of clinical reviews, classifications, tags, and sign-outs. |
| Annotation & tool manifest | `GET /api/families/{family_id}/annotation-manifest` | Tool and database versions extracted from VCF headers and package records. |
| Sample integrity QC | `GET /api/families/{family_id}/qc/sample-integrity` | Sex, relatedness, Mendelian, and fetal-sex QC checks; in a PGT family also the pipeline's own kinship of a pair (`pipeline_kinship`), which no check judges. |
| Depth per chromosome | `GET /api/families/{family_id}/qc/chromosome-depth` | Each whole genome's mean depth per chromosome over the median of the sample's autosomes. Shown without a verdict; not in the signed record. |
| Homozygous stretches and parental origin | `GET /api/families/{family_id}/qc/homozygosity` | Each member's long homozygous stretches with what their share says of its parents (a range of relationships, never one), and each child's regions showing one parent's alleles alone, read as a possible uniparental disomy or as a deletion. A pointer, never a conclusion: no check reads it, and only a possible uniparental disomy gates sign-out. Sensitive: keep it out of logs and lists. Frozen in the signed record (`homozygosity`). |

## 3. Tamper-Evidence Verification (Administrator)

All endpoints below require an `admin` bearer token: an administrator's session.

### A. Per-Family Hash-Chain Verification
Re-walks every row's `row_hash` and `prev_row_hash` (and recomputes sign-out content hashes for `report_signouts`):

```http
GET /api/admin/integrity/verify?table=report_signouts&family_id=FAM001
```

Valid `table` values:
- `report_signouts`
- `clinical_audit_events`
- `family_structure_versions`

`verified: false` is a **finding**, not an HTTP error — inspect `first_bad_row` and `reason`. Retained chains remain verifiable by `family_id` even if the live family row was later deleted.

### B. Ed25519 Signed Integrity Anchors
Anchors seal the head of every per-family hash chain with an external Ed25519 key (`INTEGRITY_ANCHOR_SIGNING_KEY`) that Postgres does not hold, making post-anchor database re-chaining or truncation detectable.

1. **Create a new signed anchor.** Nothing in CoGA makes anchors on a schedule, and with organisation sign-in no scheduler can sign in: an administrator makes each one, as often as the laboratory's procedure says.
   ```http
   POST /api/admin/integrity/anchor
   ```
   *(Outside `APP_ENV=development`, CoGA refuses to start without `INTEGRITY_ANCHOR_SIGNING_KEY` and never writes unsigned anchors.)*
2. **Verify live chains against the latest anchor:**
   ```http
   GET /api/admin/integrity/anchor/verify
   ```
   Checks the anchor signature and verifies every live family chain contains the anchored head as a prefix; `diverged` lists any tampered or truncated family.
3. **Verify the anchor chain itself:**
   ```http
   GET /api/admin/integrity/anchor/verify-chain
   ```
   Checks sequence contiguity, `prev_anchor_hash` continuity, and every anchor's Ed25519 signature (detects deletion or editing of an interior anchor).

*Operational limit:* Retain copies of anchor outputs outside the Postgres database (e.g., immutable audit storage or logs) so deletion of the most recent anchor rows cannot go unnoticed.

### C. Source-File Checksum & Activity Log Audit
- **List stored raw source files for a family:** `GET /api/admin/data/families/{family_id}/files`
- **Re-verify a stored file against its recorded SHA-256:** `POST /api/admin/data/files/{file_id}/verify`
- **Inspect HTTP audit log & UI telemetry:** `GET /api/admin/audit-logs`, `GET /api/admin/ui-events` (both append-only, without hash chains).
- **Retention of those two logs:** each is partitioned by month and kept `AUDIT_LOG_RETENTION_MONTHS` / `UI_EVENT_RETENTION_MONTHS` (defaults 120 and 6). Only the owner's `python -m app.event_log_retention` removes a month past its term, after a checksummed export to `EVENT_LOG_EXPORT_DIR`; every removal is an `event_log_month_removed` event on the clinical audit chain `system:event-log-retention` (`GET /api/admin/integrity/verify?table=clinical_audit_events&family_id=system:event-log-retention`). A gap of months in either log without such an event is a finding.

## 4. Database Privilege Separation Check (`coga_app`)

Hash chains alone cannot stop a database table owner from disabling triggers and re-chaining rows between anchors. Verify that production deployments run the API as the restricted role `coga_app`:
- Migrations run separately as the table owner via `python -m app.db_migrate` before rollout.
- The API runs with `POSTGRES_RUN_SCHEMA_MIGRATIONS_ON_STARTUP=false` as `coga_app`, which has `UPDATE`, `DELETE`, and `TRUNCATE` revoked on all append-only tables (`audit_log_events`, `clinical_audit_events`, `report_signouts`, `integrity_anchors`, `qc_threshold_changes`, `family_structure_versions`, `ui_events`, `import_delivery_revisions`, ancestry PCA tables, and gene penetrance tables) and `SELECT`-only access on `alembic_version` and `schema_baselines`.
