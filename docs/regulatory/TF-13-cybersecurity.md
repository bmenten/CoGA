# TF-13 — Cybersecurity Management & SBOM

| Field | Value |
| --- | --- |
| Document ID | TF-13 |
| Version | v0.1 DRAFT |
| Status | Draft for internal review |
| Owner | ‹CMGG software lead + UZ Gent IT security› |
| Approver | ‹Lab director / CISO delegate› |
| Date | 2026-06-25 |
| Standards | IEC 81001-5-1 (health software security lifecycle); MDCG 2019-16 (medical device cybersecurity); IVDR Annex I §16.2 & §16.4 |

> Cybersecurity for CoGA protects (a) **patient-data confidentiality/integrity** (PHI:
> genomes) and (b) the **integrity of the clinical result**. This file builds on the
> [security-posture.md](../security-posture.md) review and adds the lifecycle, SBOM and
> vulnerability-management framing the standards expect. Data-protection (GDPR) aspects are
> in [TF-14 DPIA](TF-14-dpia.md).

---

## 1. Security risk management
Security risks are managed within the ISO 14971 process (TF-06): hazard **H11
(unauthorized access / integrity / confidentiality breach)** and the integrity of clinical
outputs. Threats are assessed for their impact on safety (wrong or leaked result),
confidentiality and availability.

The **ISO/IEC 27001** confidentiality-integrity-availability (CIA) analysis that the governing
SOP H11.1-OP5 requires is part of the risk analysis ([TF-06](TF-06-risk-management-plan.md)).
IEC 81001-5-1 / MDCG 2019-16 below give the device-specific security detail.

## 2. Security capabilities already implemented (from security-posture.md)
- **AuthN:**
  - At go-live users sign in with their hospital or university Microsoft account (Microsoft Entra ID / Azure AD), which carries the password policy, MFA (Conditional Access), password reset and leavers.
  - The browser uses MSAL (`@azure/msal-browser`, authorization code flow with PKCE) and sends Entra ID's RS256 access token for CoGA's API scope. The backend checks it with **PyJWT** against the directory's published keys: version 2.0, CoGA's own directory (`iss`, `tid`), CoGA's API asked for by CoGA (`aud`, `azp`), CoGA's scope (`scp`, so no application token), lifetime.
  - Accounts are bound to the Entra object ID (`oid`). An account is made at the first sign-in as a viewer in no project, never linked to an existing account by e-mail address.
  - Or users sign in through their organisation's CAS server, such as Ghent University's `login.ugent.be`, which signs them in with Entra ID behind it (`CAS_SERVER_URL`, `CAS_SERVICE_URL`). The browser comes back to CoGA's /login page with a one-time service ticket; the backend checks it with the CAS server over HTTPS, for CoGA's own service, reads the answer only when it is a CAS answer of reasonable size without a document type declaration, and binds the account to the Entra object ID the server releases (`azureObjectId`), so it is the account a Microsoft sign-in would find. CAS admits every account of the organisation, so a first sign-in makes an inactive account that an administrator approves (the administrator is e-mailed). A refused ticket answers 401 and counts against the source address, which is throttled. The session is then CoGA's own HS256 token, which signs in only an account bound to an object ID.
  - One local account, the emergency (break-glass) administrator, signs in with its password only while `AZURE_ADMIN_OVERRIDE` is on (default off). Each use is logged and flagged in the request audit.
  - A half Azure or CAS configuration, a CAS address that is not HTTPS, a CAS service other than CoGA's /login page, and both organisation sign-ins at once are refused at startup. Without an organisation sign-in (development) the password sign-in issues HS256 tokens. Algorithm allow-list per path (no `alg=none` or key confusion).
  - A session that no tab used for an hour (`SESSION_IDLE_MINUTES`, 5 to 120, never off) locks: it ends in every tab, unsaved work stays behind an opaque dialog, and the sign-in after it asks for the credentials (CAS `renew=true`, Microsoft `prompt=login`, REQ-SEC-009). The lock runs in the browser. It does not stop someone who copied a token, which stays valid on the server until it expires, someone who uses the browser's own tools (developer tools, clearing the site's data), nor someone at the open screen before the hour has passed; CoGA asks for no PIN. Its limits are listed in [security-posture.md](../security-posture.md) §1, "The idle lock". That `login.ugent.be` asks for the password again is to be witnessed on the test server ([SEC-42](../open-issues.md)).
  - Five global roles, lowest first, each with the rights of the ones below it (REQ-SEC-008): a viewer reads the records of their projects; an analyst also changes them; a supervisor also signs an analysis out (TF-06 H15); a superuser also has every project and the configuration the analyses read (gene panels, variant tags, filter presets, sequencing QC thresholds) and package import; an admin, the whole administration. A superuser does not count as an admin anywhere.
  - An administrator sets global roles in the UI (not their own, not the emergency administrator's). Each change is recorded with its before and after in the request audit.
- **AuthZ:**
  - Project-scoped RBAC enforced at one checkpoint on every PHI endpoint; SQL-level filtering, not post-filtering.
  - A record the caller may not see is answered exactly as an unknown one, so no answer tells whether it exists. A family or sample outside the caller's projects, a project outside them named to the Family Builder or the gene profile, and another user's filter preset named by its ID get the 404 an unknown ID gets, with the same body and headers. Only the request's audit row records that the record exists (`request_meta.record_hidden`, flagged on the admin *Audit logs* page). The one exception, a family or sample ID that is taken, is an accepted residual (below).
  - A UUID that names a record is read where the record is looked up, after the sign-in, role and project checks. A value that spells no UUID is answered as the route answers an unknown record, or with the 400 it gives an invalid ID; it is never bound into a query and never answered with a 500. The assembly of a NIPT artifact add, auto-seed or table import, and the project of an import request, are refused as unknown (404) before anything is written when they spell no UUID or name no record.
  - Admin-gated mutations (`get_current_admin_user`), and superuser-gated configuration and package import (`get_current_superuser`); overwriting an existing family stays an admin's.
  - A per-project access level (analyst: read and change; reader: read only), which only takes rights away: a viewer changes nothing whatever their level. A viewer's or reader's change and their request for the clinical audit trail are refused at the same checkpoint.
  - A case is assigned to, and recorded as reviewed by, only an active analyst of one of the family's projects whose role is not viewer, or an active superuser or admin; a save naming anyone else is refused (422).
  - A 2026-06 review found no exploitable cross-project PHI access (IDOR); all reference and genomic-data endpoints require authentication.
- **Accountability:**
  - An append-only (immutability-trigger-protected) HTTP audit log of who accessed what and when, and an append-only UI-event log beside it. Neither can be switched off outside development, nor kept from recording a request by what the request carries (S-5). A month past its retention term is removed only by the owner's retention command, after a verified export, and the removal is recorded on the hash-chained clinical audit trail ([security-posture.md](../security-posture.md) §2, "Retention").
  - A durable async pipeline (S-5). `GET /metrics` exposes its backlog and unpersisted events (token-guarded, never routed by the load balancer, no identifiers in its labels). Cloud Monitoring alerts on these, and on a damaged variant store, server errors, stuck imports and an uptime check (`terraform/monitoring.tf`; pending the first apply).
  - Failed-login throttling **and per-IP signup throttling**.
  - PII minimization: query keys only, secrets masked; no request body or error text in the application log, where an error is named by its kind.
- **Input hardening (DoS/traversal):**
  - Bounded upload read and decompression (anti gzip-bomb, HTTP 413 past a configurable cap); capped variant `page_size`.
  - Family-package manifest paths, and the file names Discover builds from a family or sample ID, are contained to the authorised package root. No arbitrary host-file read: an ID that is an absolute path or climbs out with `..` names no file Discover looks up. A manifest file in the package folder that is a symlink out of the package is refused, and CoGA writes nothing into a package folder: the import reads the manifest CoGA keeps.
  - The package list shows only the package folders the import's folder guard accepts. A folder that is a symlink leading out of the import roots, or that loops, is neither listed nor looked into.
  - A manifest path starting with `~` is refused, not expanded to a home folder. A symlink loop in a package path is refused, never answered with a 500.
  - The files the CRAM/BAM, signal-track and QC-report endpoints serve are contained to the package folder the import of the analysis that recorded them read, when it lies below an import root (the path recorded on the sample: a CRAM/BAM or index only with that file's extension), and to the family's own folders for the alignments by their layouts, only of a sample no import recorded an alignment of. A recorded alignment, QC report or signal track whose file is gone, or a signal track whose analysis has no package folder, is missing, never looked for elsewhere. An ID or recorded path that climbs out or names an absolute path elsewhere, a package folder outside the import roots, or a symlink into another family's folder or out of the data directory, finds no file.
  - The source files the admin page downloads and verifies, at the path recorded in `raw_import_files`, are contained to the package folder the family's own import read, when it lies below an import root, and the upload folder, symlinks resolved. Any other recorded path is refused with 403. The managed copies a family or sample delete unlinks are contained to the upload folder. So an edited row allows no arbitrary host-file read or delete, and cannot point at another family's package.
  - Refused with 400 at sign-in, before any lookup, with the same answer for every caller: a control character (C0 or DEL) in a path parameter, a query parameter's name or a family or sample ID query value, and a NUL from `%00` in any other query value. The QC-report download, the one route with a path or query value that does not sign its caller in, checks its own signed link first.
- **Secrets/integrity:**
  - Refuse-to-start on default or weak secrets in prod, on an integrity-anchor signing key equal to `SECRET_KEY`, on CORS settings that admit a loopback origin or any site, and on a build without its commit (`GIT_SHA`, recorded in every signed report).
  - The image carries only the two scripts the backend runs, no test seeder.
  - bcrypt password hashing.
  - Content-hashed immutable clinical sign-out and audit (result integrity). The hash-chained clinical audit trail records every review save (a compound-het pair review included), every change of a family's pedigree and members with its before and after, every save that changes a family's status, assignee or reviewer, and every sign-out. The pedigree's structure versions are append-only and hash-chained per family.
- **PHI download scoping:** CRAM/BAM, signal tracks and QC reports served by the backend only after family+sample access checks; no browser gets a bucket's address.
- **Outgoing mail:** only through the mail server `SMTP_HOST` names (at Ghent University ICT's central relay, `smtprelay.ugent.be`), encrypted with STARTTLS when `SMTP_STARTTLS` is set; outside development CoGA signs in to the server only after STARTTLS. Four mails go out: to every active administrator about an account that waits for approval (no patient data); to the user whose account an administrator makes active, at that account's address, saying it can sign in, who activated it and how it signs in (no patient data); to the user a family is newly assigned to; and to the other party of an analysis handed over for sign-out (the family's reviewer when it is submitted, who submitted it when it is sent back). The last two name the family's ID (the lab's pseudonymous ID, the owner's choice), who did it and when, with a link to the family or its report; their subject names no family, and no other patient data is in them, nor the reason of a return. An administrator can send a test of the first mail to every active administrator from *Users*. The log names neither an address, nor the family, nor the mail server's text.
- **Import-worker processes (process boundary):** the package imports may run in processes of their own beside the API (`python -m app.import_worker`, TF-02 §7).
  - Such a process adds no inbound interface: it serves nothing and listens on no port.
  - It runs the backend's image with the backend's settings and secrets, so the same refusals apply at its start (placeholder or weak secrets, an integrity-anchor key equal to `SECRET_KEY`, a build without its commit). It also refuses a database at another schema revision or made from other schema baselines. It never migrates, so it can run as the restricted database role `coga_app`.
  - It runs only jobs queued through the API, which only a superuser or an administrator may queue. Each job runs as the account that queued it, while that account is an active superuser or administrator, and an overwrite only while it is an administrator. It reads packages only below `FAMILY_IMPORT_ROOTS`, as the API's own workers do.
  - Its log carries no values: JSON lines, an exception by its kind and frames, a job by its ID.
- **Supply chain:** hash-locked, audited dependencies (S-7); CodeQL SAST + gitleaks secret-scan + dependency-audit as **required** CI gates (S-6).

**Accepted residual — taken family and sample IDs (owner's decision of 2026-10-28).**
Family and sample IDs are unique across all projects. So the Family Builder
(`POST /api/ped/manual`), which an analyst of a project may use, refuses an ID that is already
in use, also by a family or sample the analyst cannot see: `409 Family id already exists: <ID>`
or `409 Sample id already exists: <IDs>`. With `overwrite=true`, a non-admin gets
`403 Only admins can overwrite existing families or samples` when the family ID is in use; a
free ID creates the family.

- **What is disclosed:** that an ID the request gave is taken, and nothing else. The answers
  name only the request's own IDs and nothing of the record: not its project, members,
  phenotypes, variants or reports. The PED upload (`POST /api/ped/upload`) gives the same 409s,
  but only an admin may call it, and an admin sees every project (as does a superuser).
- **Why it is accepted:** only a signed-in analyst of the project the request names, or a
  superuser or an admin, reaches the check. A reader, a viewer in no project and a request naming another
  team's project are refused before it (the last as an unknown project). The request audit
  records each attempt with its caller and its answer. Closing it would take IDs scoped per
  project, whereas an ID names one family or sample in every record, folder and audit entry
  that carries it.

The behaviour stays as it is ([security-posture.md](../security-posture.md) §1).

## 3. Open security items (deployment) — must close before clinical go-live
Also summarised in [security-posture.md](../security-posture.md).

> **Status vocabulary.** Several controls below are **implemented in Terraform under
> `terraform/` but have never been applied**: no GCP project is configured, the `deploy` job
> skips on every run, and no state exists. They read **🟡 In IaC, pending first apply**: the
> configuration is written and reviewable, but there is no deployed evidence, so none may be
> claimed as closed. Closing one requires the first apply plus captured evidence.

| # | Item | Action |
| --- | --- | --- |
| S-1 | Encryption at rest for Postgres/ClickHouse | 🟡 **In IaC, pending first apply.** CMEK is applied uniformly and is mandatory: a required, regex-validated variable with no default and no Google-managed-key fallback (`terraform/main.tf`, `variables.tf`). It covers Cloud SQL Postgres, the ClickHouse data and boot disks, and both GCS buckets (`database.tf`, `storage.tf`). **Action:** apply, then capture the key resource names and per-resource evidence. |
| S-2 | TLS between services & to datastores | 🟡 **In IaC, pending first apply.** Postgres is reached through the Cloud SQL connector (mTLS) with `sslmode=require`; ClickHouse over HTTPS (port 8443) with a private CA that the backend verifies (`terraform/cloudrun.tf`, `tls.tf`). Local development defaults to plain connections. **Action:** apply, then capture evidence. |
| S-3 | Secrets management | 🟡 **In IaC, pending first apply.** Six application secrets, the metrics-scrape token and the ClickHouse TLS key and certificate live in Secret Manager with region-pinned replication. Cloud Run reads them by reference, never as literals; the ClickHouse VM fetches its password and TLS material at boot; the values of the application secrets and the metrics token are added outside Terraform (`terraform/secrets.tf`, `monitoring.tf`, `tls.tf`, `cloudrun.tf`). The anchor key (`INTEGRITY_ANCHOR_SIGNING_KEY`) and the session-token secret (`SECRET_KEY`) are always two secrets: outside development the backend refuses to start when they are equal (§2). The Terraform state and plan hold no password or private key: Terraform reads the Cloud SQL owner's password through an ephemeral resource and sets it through a write-only argument, and generates the ClickHouse CA and server keys as ephemeral values that reach the certificates and Secret Manager only through write-only arguments (`terraform/secrets.tf`, `database.tf`, `tls.tf`; Terraform 1.11+, google provider 8.x). **Residual actions:** (a) **no rotation automation**: rotating `SECRET_KEY` remains a manual, unscheduled act; (b) the CA's key is kept nowhere, so every ClickHouse certificate re-issue brings a new CA and needs a VM restart ([deployment-gcp.md §12.4](../deployment-gcp.md)). |
| S-4 | Byte-level PHI download audit | 🔲 **Open.** The browser reads no bucket: the backend serves every byte of a CRAM/BAM, signal track or QC report through its own endpoints, after the access checks, and each request is a row of the API audit log (`audit_log_events`) with its user. The backend reads the mounted PHI bucket as its own service account. GCS Data Access audit logs (`storage.googleapis.com` DATA_READ/DATA_WRITE) of those reads are specified only in the **central-infra template** (`terraform/main-repo-reference/coga-prerequisites.tf.example`), which belongs to another repository; CoGA's own configuration does not set them. The buckets have no access logging of their own, and the load-balancer logs are sampled and are **not** the clinical audit trail. **Action:** apply the central-infra template. |
| S-5 | Audit-queue durability | ✅ Done. A full async queue applies backpressure, then writes the event synchronously. The worker retries batch writes, then writes a failed batch's events one at a time, so one event the database refuses costs only itself; it records (never silently drops) any unpersistable event at ERROR with its payload. So does an event written without the queue (`AUDIT_LOG_MODE=sync`, or no worker running): its failed write counts toward the same alert and fails neither its request nor a UI-event batch, which is still answered 202. The queue bound is `AUDIT_LOG_QUEUE_SIZE` (default 10000). Production refuses silent drops (`AUDIT_LOG_DROP_ALLOWED=false`) and switching the request and UI-event logs off (`AUDIT_LOG_MODE=off`). What an event holds cannot make it unpersistable or fail its batch: a value Postgres cannot store (a NUL, half a surrogate pair, `NaN`) is written as an escape and named in `_escaped`; a UI event's `occurred_at` more than a day before or five minutes after the server received it is stored as the receive time, with the client's value in `detail._client_occurred_at`. A failed write is logged by its error type and SQLSTATE, not by the error's text, which quotes the row. See [security-posture.md](../security-posture.md) §2. |
| S-6 | Branch-protection required checks | ✅ Done — see [TF-18 §6](TF-18-change-configuration-management.md). |
| S-7 | Dependency pinning | ✅ Done. Backend deps are hash-locked (`pip-compile --generate-hashes`) and audited by a **blocking** `pip-audit --require-hashes` gate. Every CI job that installs the backend, and the image build, installs them on Python 3.12, where pip refuses a file whose hash differs from the lock's (the `coverage` job installs coverage.py alone, with the lock's pin and hashes). CI's `lock` job (not a required check) runs `scripts/compile-requirements.sh` (pip-compile in Docker, Python 3.12 on amd64) on every pull request, push to `main` and merge-queue group, and fails when either lock then differs. pip-compile keeps each pin that still meets the `.in` files and reuses the hashes listed for it. So the job finds a lock not compiled again after an `.in` change, and a lock edited by hand or compiled another way (as Dependabot's own pip-compile does), wherever pip-compile would write it otherwise: a pin, a package missing or left over, a `# via` line, the Python it names, the layout, the header's `pip-compile` command line (click renders it, and the script pins click, so it is the same on every run). The job does not check a listed hash against PyPI; pip does, for each file it installs. The frontend has `package-lock.json` + a blocking `npm audit` (production tree). Dependabot is on. The JWT stack is PyJWT, which does not depend on `ecdsa`, so the no-fix `ecdsa` advisory does not apply (see TF-08 / SECURITY-AUDIT-ALLOWLIST.md). |
| S-8 | Network posture | 🟡 **In IaC, pending first apply.** Custom VPC; Cloud SQL on a private IP only, accepting encrypted connections only; the ClickHouse VM has no external IP and **no SSH ingress**, and its firewall admits only the TLS port (8443) from the Cloud Run connector range and its own subnet; egress through Cloud NAT with Private Google Access; both Cloud Run services are reachable only through the load balancer; buckets with uniform access and public access prevention; Cloud Armor with adaptive DDoS protection, per-IP rate limiting and the OWASP CRS WAF (`terraform/network.tf`, `database.tf`, `cloudrun.tf`, `storage.tf`, `armor.tf`). **Residual actions:** go-live switches 1, 3 and 4 below; the PHI bucket read grant is bucket-wide (`objectViewer`), not per prefix. See [security-posture.md](../security-posture.md) §4. |

**Go-live switches.** Five settings ship off by default. Each is switched on before clinical
go-live, in its own change-controlled deployment
([deployment-gcp.md §12.7–§12.11](../deployment-gcp.md)):

1. **Enforce the web-application firewall** (`cloud_armor_waf_enforce`). Until then the OWASP
   rules only log.
2. **Run the API as the restricted database role** `coga_app` (`db_runtime_role`). Until then
   the API connects as the table owner, who can disable the append-only triggers, so the
   append-only guarantee rests on the triggers and the hash chains alone (TF-09b
   REQ-TRACE-008).
3. **Restrict the load balancer to UZ Gent/UGent networks** (`allowed_ingress_cidrs`). Until
   then the app is reachable from anywhere, with application login only.
4. **Lock down the ClickHouse VM's outbound traffic** to Google APIs
   (`clickhouse_restrict_egress`). Until then it reaches the internet through Cloud NAT.
5. **Sign in with Microsoft** (`azure_ad_tenant_id`, `azure_ad_client_id`), once IT has
   registered the app (assignment to the lab's group required, MFA by Conditional Access).
   Until then every account signs in with a local password, without MFA. The emergency
   administrator's password sign-in (`azure_admin_override`) stays off after the go-live
   deployment that bootstraps the first administrators.

**Accepted residual — integrity anchors (OPS-7, owner's decision of 2026-10-14).** A signed
integrity anchor records the head of every hash chain, so an owner who later rebuilds or
shortens a chain is detected ([clinical-traceability.md](../clinical-traceability.md),
"Tamper evidence and its limits"; TF-09b REQ-TRACE-008). Four gaps:

- anchors are made only when an admin asks for one: nothing schedules them;
- no copy of an anchor leaves the database (the `export_anchor()` hook does nothing);
- verification trusts the one configured signing key;
- that key sits in Secret Manager, not in an HSM.

So while the API connects as the database owner, deleting the newest anchors goes unnoticed,
and a change made after the last anchor is covered by none.

- **What is accepted:** these four gaps, until after the release candidate; the anchors stay
  manual.
- **Why:** the anchors are the outermost layer of the tamper evidence, and the layers beneath
  them stay in force. The append-only triggers refuse every update and deletion of the audit
  and sign-out records (only the database owner can switch them off). The per-family hash
  chains expose a changed, removed or reordered record whenever an admin verifies them. Once
  go-live switch 2 is on, the API's database role can neither switch the triggers off nor
  delete an anchor. Choosing the schedule, the store outside the database and the custody of
  the key is left until after the release candidate.
- **Compensating measure:** an admin creates anchors by hand (`POST /admin/integrity/anchor`;
  there is no page for it) and verifies the chains against the latest one
  (`GET /admin/integrity/anchor/verify` and `/verify-chain`).
- **Re-evaluate** after the release candidate: decide the schedule, the export target and the
  key custody, or renew this acceptance. Pending QA approval.

## 4. Secure development lifecycle (IEC 81001-5-1)
- Security requirements captured in the SRS ([TF-09a §3.7](TF-09a-software-requirements-specification.md), REQ-SEC) and traced (RTM).
- Secure coding & review: changes land through pull requests gated by the required status checks; security-relevant dependencies are flagged (TF-08 §A). Pull requests need no approval: the four-eyes review is QA's, per release, signed before the tag ([TF-18 §6](TF-18-change-configuration-management.md)). Only the pull requests that QA's signed review of a release includes (every change to a clinical-critical module and a sample of the rest) count as independently reviewed, so this item must not be read as evidence that every PR was.
- Verification: access-control tests (`test_access_control.py`), audit immutability tests, refuse-to-start tests; CI gates.
- Threat modeling: **🔲 ACTION** — produce a lightweight threat model (data flow and trust boundaries: browser ↔ load balancer and Cloud Armor ↔ API ↔ Cloud SQL / ClickHouse VM ↔ GCS (mounted read-only); the import-worker processes ↔ Cloud SQL / ClickHouse VM ↔ GCS, with no inbound interface (§2); auth boundary; admin vs viewer) and review it per significant change.

## 5. SBOM (Software Bill of Materials)
✅ **Done for dependencies.** The `sbom` job in `.github/workflows/ci.yml` generates a
**CycloneDX 1.6 JSON** inventory on every build, from the hash-locked `backend/requirements.txt`
(via `cyclonedx-bom`) and `frontend/package-lock.json` (via `@cyclonedx/cyclonedx-npm`). It is
uploaded as the `sbom-cyclonedx` artifact with 90-day retention, reproducible on demand with
[`scripts/generate-sbom.sh`](../../scripts/generate-sbom.sh) in pinned containers, and
reconciled against the SOUP register ([TF-08](TF-08-soup-register.md)).

Three limits, so the artifact is not overread:

- **Container base images are not inventoried**: only the two dependency lockfiles are covered.
  **🔲 ACTION:** add a container/base-image SBOM (e.g. syft against the pushed image digests).
- Only **CycloneDX** is produced; there is no SPDX output.
- The `sbom` job is **not** a required status check. The release build (`build.yml`, which
  runs on `release: published`) makes the release's SBOMs itself, from the release commit with
  the same script, generator pins and runtimes. It attaches them with their SHA-256 sums to the
  GitHub release (job `release-sbom`), where they stay as long as the release does, not the 90
  days of the CI artifact; the release record cites their sums
  ([`RELEASING.md`](../../RELEASING.md), [TF-18](TF-18-change-configuration-management.md)).
  Deleting the release deletes them.

## 6. Vulnerability management
- **Monitoring:** Dependabot (in use) + CVE feeds for layer-A SOUP, especially security-critical items (`PyJWT`/`cryptography`, `bcrypt`, `axios`, `@azure/msal-browser`, FastAPI/Starlette, drivers).
- **Triage:** assess each advisory for exploitability in CoGA's deployment and impact on safety/PHI; rank by severity.
- **Remediation:** patch under change control (TF-18) with CI + review; emergency path for actively-exploited criticals.
- **Receiving reports:** a public [`SECURITY.md`](../../SECURITY.md) states the intake route: GitHub **private vulnerability reporting** (enabled on the repository), which keeps a report confidential to the maintainers until an advisory is published. It also sets the scope of a report, forbids attaching real patient data to it, and directs suspected patient-safety incidents to the vigilance route (TF-17), not a GitHub advisory.
- **Disclosure/coordination:** the contact is the **project lead and developer**, reached through the GitHub private-reporting route or, as [`SECURITY.md`](../../SECURITY.md) says, through the CMGG, with a five-working-day acknowledgement aim. **🔲 INPUT NEEDED** — formal response/remediation targets and the UZ Gent IT security escalation path, still to be agreed and aligned with vigilance (TF-17); due with the first beta release.

## 7. Minimum IT/security requirements for operation (IVDR Annex I §16.4)
Stated in the IFU: [TF-15 §6](TF-15-instructions-for-use.md).

## 8. Records
Threat model, SBOMs, vulnerability triage log, security test results, and security-relevant
change records are retained per the CMGG QMS.
