# Security & PHI posture

CoGA is built to hold patient genomes, so it is treated as a system that handles protected
health information (PHI); its data is synthetic. This page lists the application's security
controls and the state of the deployment items S-1 to S-8, which
[TF-13 §3](regulatory/TF-13-cybersecurity.md) tracks and [deployment-gcp.md](deployment-gcp.md)
puts in place.

Legend: ✅ enforced in code · 🟡 partial, or depends on configuration or a first deployment
· ⛔ not done.

## 1. Authentication & RBAC

- ✅ **Sign-in with Microsoft.** With Azure AD (Microsoft Entra ID) configured
  (`AZURE_TENANT_ID`, `AZURE_CLIENT_ID`), users sign in with their hospital or university
  Microsoft account. Entra ID checks the password and MFA; IT handles password resets and
  leavers. The browser (MSAL, `frontend/src/lib/microsoftSignIn.ts`) uses the authorization
  code flow with PKCE and sends Microsoft's access token for CoGA's API scope as the bearer.
  `core/azure.py` accepts the token only when it:
  - is signed (RS256) with one of the directory's published keys (fetched from its OpenID
    configuration, kept a day, fetched again for an unknown key at most every five minutes);
  - is a version 2.0 token of CoGA's own directory (`iss`, `tid`);
  - is for CoGA's API and asked for by CoGA itself (`aud` and `azp`, the application ID);
  - carries CoGA's scope (`scp`: an application's own token has none);
  - is within its lifetime (one minute's leeway).

  The account is the one bound to the token's object ID (`oid`, `users.azure_object_id`),
  never one found by e-mail address. A first sign-in makes it: a viewer in no project, who sees
  no patient data until an administrator adds them to a project. A first sign-in whose e-mail
  address or user name another account has is refused (403), not linked
  (`services/user_accounts.py`). A deactivated account gets a 401 that says so. Password sign-in
  and sign-up are refused, except for the emergency administrator (below). A half configuration
  is refused at startup, in every environment: a tenant without a client ID, a tenant that is no
  GUID (such as `common`), a scope without Azure AD, one CAS setting without the other, CAS
  beside Azure AD, and the override without either (`Settings.validate_azure_ad`).
- ✅ **Sign-in through the organisation's CAS server**, where the organisation offers CAS
  rather than an Entra app registration, such as Ghent University's `login.ugent.be`
  (`CAS_SERVER_URL`, `CAS_SERVICE_URL`; not beside Microsoft sign-in). The browser goes to the
  CAS login page for CoGA's service and comes back to /login with a one-time service ticket.
  - `core/cas.py` refuses a value that is no service ticket before asking, then checks the
    ticket with the CAS server (`/serviceValidate`, over HTTPS, for that same service,
    ten-second timeout, no redirects followed). It reads the answer only when it is a CAS answer
    of at most 64 KiB without a document type declaration, so no entity is expanded.
  - The account is bound to the Entra object ID the server releases (`azureObjectId`,
    `users.azure_object_id`), the account a Microsoft sign-in finds, never linked by e-mail
    address.
  - CAS admits every account of the organisation, so a first sign-in makes an **inactive**
    viewer account in no project that waits for approval, and every active administrator is
    e-mailed (with `SMTP_HOST`). It signs in once an administrator activates it, which e-mails
    the account.
  - An account that was never active can be deleted; any other is archived (inactive, out of
    the default list, its row kept so every record that names it still does). *Users* asks to
    confirm each activation, archive, restore and deletion, and the request audit records it
    (`request_meta.account_change`).
  - A refused ticket answers 401 and counts against the source address (`auth_login_attempts`,
    scope `cas_ip`), which is throttled.
  - The session is CoGA's own HS256 token, which then signs in only an account bound to an
    object ID, or the emergency administrator while `AZURE_ADMIN_OVERRIDE` is on (logged and
    flagged). There is no password sign-in or sign-up, and neither the ticket nor the CAS answer
    reaches the log.
- ✅ **A user's own records stay with the account.** A later Microsoft sign-in updates
  the account's e-mail address and user name from the token, so what a user owns is found by
  the account's id, never by either:
  - an import job keeps its requester (`family_import_jobs.requested_by_id`); the worker runs
    the import as that account while it is an active superuser or administrator (*Session
    tokens*, below);
  - so do a gene-reference refresh, a clinical CNV knowledgebase rebuild, a DGV load and a
    ClinVar load (`requested_by_id` on `gene_info_refresh_jobs`, `clinical_cnv_kb_jobs`,
    `dgv_load_jobs` and `clinvar_load_jobs`);
  - a user's filter presets belong to the account (`owner_id`).

  A changed address or user name keeps them the user's. An account that later signs in with an
  address or user name another account left behind gets none of them. Each record keeps, and
  shows, the address and user name as they were when it was made.
- ✅ **Without an organisation sign-in** (neither Microsoft nor CAS; development), the password
  sign-in issues JWT bearer tokens (HS256) for every account. See `backend/app/dependencies.py`
  (`get_current_user`, `get_current_superuser`, `get_current_admin_user`).
- ⛔ **No credential for a machine (SEC-41).** Every `/api` request needs a person's session:
  there is no API key, service account or client-credentials sign-in, and an Entra application
  token is refused (it carries no `scp`). A pipeline delivers through a watched import folder,
  which needs no API sign-in; a person approves the delivery. The emergency administrator is not
  for automation.
- ✅ **Five global roles, each with the rights of the ones below it** (the owner's decision of
  2026-11-04; `users.role`, `services/access_control.py`):
  - a **viewer** reads the records of their projects and changes none of them, whatever their
    access level there (`403`, "your role is viewer"); every new account starts as one;
  - an **analyst** also analyses them in the projects where they are an analyst: reviews, tags,
    classifications, phenotypes, workflow fields, new families;
  - a **supervisor** also signs an analysis out (TF-06 H15, below);
  - a **superuser** also has every project, member or not, and the configuration the analyses
    read: gene panels, variant tags, filter presets, sequencing QC thresholds, and package import
    (`get_current_superuser`, `403 Superuser access required`);
  - an **admin** also has the rest of the administration (`get_current_admin_user`,
    `403 Admin access required`): accounts and roles, projects, reference data, data and
    deletions, uploads, the annotation manifest, audit logs.

  Every check asks `access_control` by what it guards (`is_admin_user`, `has_superuser_rights`,
  `role_changes_records`, `may_sign_out`); `test_admin_role_checks.py` fails on any comparison
  of a role with a literal role name elsewhere. The project access level (below) only takes
  rights away. A role CoGA does not know has no right at all.
- ✅ **Signing out is a supervisor's (TF-06 H15).** `sign_out_report` calls
  `require_sign_out_authority` after the family's checkpoint (so a family the user may not see
  still answers 404, and a viewer or reader is still told they only read) and before every
  gate: an analyst is refused with `403` and the reason, and nothing is written. The family
  record says whether the caller may sign it out (`can_sign_out`), so the report pages disable
  *Sign out* with the reason; the server's refusal is the guard. Which supervisors the
  laboratory authorises to sign out stays a procedural control (TF-15 §3 item 8).
- ✅ **Roles are set in the UI, and audited.** An administrator sets an account's global role
  (viewer, analyst, supervisor, superuser, admin) on the *Users* page
  (`PATCH /api/auth/users/{id}` with `role`; any other value is refused, `422`),
  confirming each change. Nobody changes their own role. The emergency administrator keeps its
  role and cannot be deactivated. Each change is audited, field by field
  (`request_meta.account_change`, §2). The same page sets an account's project access, below.
  A role change takes effect at the account's next request, also for the jobs it queued that
  have not started: an import of an account no longer a superuser or an admin, and a
  gene-reference refresh or knowledgebase rebuild of one no longer an admin, is not run
  (*Session tokens*, below).
- ✅ **Access is scoped by project.** Every family, sample and variant endpoint resolves
  access through one checkpoint: `build_family_metadata_context`
  (`services/family_metadata_context.py`) → `get_accessible_family_mapping`
  (`services/metadata_service.py`), which asks `user_can_access_metadata_projects`
  (`services/access_control.py`); for samples, `get_accessible_sample_mapping`. A user below
  superuser reaches only the families and samples of their own projects; superusers and admins
  see all. List endpoints filter in SQL, not afterwards. `backend/tests/test_access_control.py` covers the cross-user
  and multi-project cases.
- ✅ **A record outside your projects looks unknown.** A family or sample of another project
  answers exactly like an ID nobody uses: `404 {"detail":"Family not found"}` or
  `404 {"detail":"Sample not found"}`, raised at the checkpoint for both. A viewer therefore
  cannot learn which family and sample IDs exist in other projects. A project ID given to the
  Family Builder or the gene profile is treated the same way (`404 Project not found`). The
  request audit still tells the two apart: the `audit_log_events` row names the kind in
  `request_meta.record_hidden` (`family`, `sample` or `project`), which the response never
  carries (`main._answer_record_not_visible`); the admin *Audit logs* page flags it (§2). The
  same holds for deleting another user's filter preset (`404 Preset not found`, row naming
  `filter_preset`). Import jobs are a superuser's or an admin's, who see every job: the
  routes and the import-job service refuse anyone else (403).
  `backend/tests/e2e/test_e2e_inaccessible_records_look_unknown.py` calls every route with a
  family or sample ID in its path, on real Postgres, for a family of another project and for an
  unknown one, and requires the same status and body. Refusals for the caller's role
  (`403 Admin access required`) say nothing about the record.
- ✅ **Read-only project access: analyst or reader.** Each project membership has an
  access level (`project_users.access_level`):
  - an **analyst** reads and changes the project's records, as far as their role lets them (a
    viewer changes nothing);
  - a **reader** (a student, say) only reads them, whatever their role;
  - a superuser or an admin has every right in every project, member or not.

  One person may be an analyst in one project and a reader in another. An analyst of any one
  of a record's projects may change it. An admin sets each member's level on the *Projects &
  access* page (`reader_user_ids` in the project API), or each of an account's projects and its
  level there on the *Users* page (`project_ids` and `reader_project_ids` in
  `PATCH /api/auth/users/{id}`): the same `project_users` rows, from either side. A change from
  the account's side is audited field by field (`request_meta.account_change`); one naming a
  project that does not exist (404) or a reader project that is not one of the account's (400)
  changes nothing, and a field the change does not take is refused (422), so no change of
  access is silently dropped. Every writer of the memberships, from either side, takes
  one transaction lock first (`_lock_project_memberships`), so two saves at once never deadlock
  and the audit's "from" is what the change replaced. A membership made without a level is an
  analyst's.

  `get_current_user` records whether a request changes something: any method but GET, HEAD and
  OPTIONS, unless its route is marked `changes_only_own_data` (`services/access_control.py`:
  the caller's own filter presets and interface events). The family, sample and project
  checkpoints (`get_accessible_family_mapping`, `get_accessible_sample_mapping`, and the Family
  Builder's `_resolve_accessible_project_id`) then refuse the change of a reader, or of a
  viewer, with `403` and the reason (`require_change_access`), after the visibility check, so a
  record outside the caller's projects still looks unknown. Every route that names a record
  passes there, so none can skip the check. A reader and a viewer are also refused a family's clinical audit
  trail (`403`).

  A reader may view and search their projects' families, variants, tracks, reports and signed
  versions, export CSV, print the report and a signed version, and save their own filter
  presets. A change to anything clinical is refused: phenotypes, reviews, tags, ACMG and CNV
  classifications, sign-out, the case's workflow fields, a new family, and every upload,
  import, edit and deletion an admin's route guards. Family and project records from the API
  say whether they are read-only for the caller (`read_only`), so the screens hide or disable
  what a reader may not use; the server's refusal is the guard.

  `test_project_access_levels.py` keeps the catalogue of every route that changes something
  (an admin's, a superuser's, the caller's own data, or refused at a checkpoint).
  `e2e/test_e2e_project_reader_role.py` calls each one as a reader on real Postgres. It then
  calls every route that reads a family or sample as a reader and as an analyst, and requires
  the same answer, except for the audit trail.

  A case is assigned to, and recorded as reviewed by, an active analyst of one of the family's
  projects whose role is not viewer, or an active superuser or admin. The family page's pickers
  read the family's own list (`GET /api/families/{family_id}/assignable-users`, answered like
  the family: 404 outside the caller's projects). A save naming a reader, a viewer, a user outside the family's projects or
  an inactive account is refused (`422`, saying why) and changes nothing. A value the family
  already holds stays until it is changed, so a member made a reader stays named, marked
  *(not eligible)* (`test_case_assignee_eligibility.py`,
  `e2e/test_e2e_case_assignee_eligibility.py`).
- ✅ **No control characters in what a request looks up.** A `%00` in a URL arrives decoded,
  and Postgres cannot compare a NUL, so a path such as `/api/families/FAM%00X`, or any path or
  query value holding one, would fail with a 500 at the database. `get_current_user` answers
  400, naming the parameter, when:
  - a path parameter, a query parameter's name, or a `family_id` or `sample_id` query value
    holds a C0 control character or DEL, which no family or sample ID may hold
    (`services/family_identifiers.py`);
  - any other query value holds a NUL.

  A gene or interval list typed one per line keeps its line breaks. The check runs after
  sign-in, so the 401 comes first and the refusal's audit row names the caller. It runs before
  any route looks a value up, with the same answer for every caller, so it reveals nothing about
  which families exist or who may see them. Every route that takes a path or query value signs
  its caller in, except the QC-report download, which checks its own signed link first, and the
  raw-file download, which redeems its own single-use ticket first (below;
  `test_request_control_characters.py`).
- ✅ **Admin-only and superuser changes.** These require `get_current_admin_user`: structure
  changes and deletions of families and data (member and structure edits, region of interest,
  project assignment, family and sample deletions), replacing a family's annotation manifest,
  reference data and uploads. These require `get_current_superuser`: gene panels, variant tag
  definitions, sequencing QC thresholds and package import. An analyst of a family's project can
  edit its phenotypes, reviews and workflow fields; a supervisor can also sign its report out; a
  reader and a viewer can do none of these. Each phenotype change, also one an import makes, and
  each save that changes a workflow field (status, assignee, reviewer) is an event on the family's
  clinical audit trail. Every member saves their own filter presets.
- ✅ **A UUID a request names a record by is read once.** asyncpg's uuid codec takes only hex
  digits and hyphens, so a path or query value that is no UUID
  (`/api/admin/data/files/PROBEX/download`) would fail with a 500 if bound as received, as would
  a UUID in braces or after `urn:uuid:` that `uuid.UUID` accepts. Every such value (a raw file, an import job, an HPO annotation, a NIPT artifact, a panel, a filter
  preset, a user, a project, an assembly, a clinical CNV, the `panel_id` filter) is read by
  `core/sql.py` (`canonical_uuid`, `require_uuid`):
  - one that spells no UUID gets an unknown record's answer (the route's own 404, or its 400
    for an invalid id), before any query;
  - one that does is bound as its canonical text, so each spelling of a record's id names that
    record;
  - what `uuid.UUID` merely tolerates spells no UUID: an underscore, a space or a sign among
    the digits, `0x`, digits of another script. Read as a number, it would name a
    different-looking record.

  The value is read where the record is looked up, after the sign-in, role and project checks,
  so the answer is an unknown record's whether or not that id exists in a project the caller
  cannot see (`test_request_uuid.py`, `e2e/test_e2e_request_malformed_uuid.py`). Body ids are
  read the same way: those of a project, assembly, family-project or family-status body, the
  `assembly_id` of a NIPT artifact (its add, auto-seed and table import) and the `project_id`
  of an import request. One that spells no UUID or names no record is refused as an unknown
  assembly or project (404) before anything is written, so the artifact list's audit chain holds
  no event for it; each audit event records the canonical id (`test_request_body_uuid.py`,
  `e2e/test_e2e_request_body_uuid.py`, which also sweeps every UUID a request body carries).
- ✅ **Scoped downloads.** The CRAM/BAM, signal-track and QC-report endpoints
  (`routers/cram.py`, `routers/signal_tracks.py`, `routers/family_qc_reports.py`) check family
  and sample access before they serve a byte, in one read per request
  (`services/member_file_access.py`: the family checkpoint's decision, active members only), and the backend serves every file itself: no
  browser gets a bucket's or a share's address. They look a file up first at the path the
  import recorded on the sample, in the package folder of the analysis whose import recorded it
  (a family holds one package record per analysis it was imported for; a sample's alignments and
  sequencing QC, with its QC report, are kept under that analysis's key, and a signal track names
  it in `package`; a file is never looked up in another analysis's folder). A recorded alignment
  or QC report is read there alone: one whose file is gone is missing, never looked for in the
  family's folders, which could hold another analysis's file of that name. The family's own
  folders, `data/<family>/` and `data/families/<family>/` (`core/family_folders.py`), serve a
  sample's reads by the layouts only when no import recorded an alignment of the sample, and its
  signal files at the recorded path. Nothing outside the recorded path and the layouts is tried.
  - The package folder (`families.metadata.package_imports[<analysis>].folder_path`) is used
    only when it lies, symlinks resolved, below a `FAMILY_IMPORT_ROOTS` entry, and is not the
    root itself (`local_family_package_folder` in `services/family_package_source.py`). With no
    root configured, nothing is served from it. A recorded file must lie, symlinks resolved, inside
    it, and a recorded CRAM/BAM or index must have that file's extension: a changed database
    row can point at most at another file of that kind in one of the family's own packages,
    never at another family's package in the import area.
  - A path built from the IDs or read back from `samples.metadata` is normalised, and dropped
    before any look-up when it leaves the family's folder: a sample ID such as `../F2/S2`, a
    recorded path holding `..` or naming an absolute path elsewhere, a family ID that is no
    single folder name.
  - A file whose real path lies outside the family's folders (a linked folder leading into
    another family's folder or out of the data directory) is neither listed in a manifest nor
    served (404).
  - A QC report must also lie, symlinks resolved, inside the folder it is found in, below
    `FAMILY_IMPORT_ROOTS`.

  The admin page's raw-file download and **Verify** read the path recorded in
  `raw_import_files` only when its real path, symlinks resolved, lies inside a package folder
  the family's own package records name
  (`families.metadata.package_imports[<analysis>].folder_path`, one per analysis, each below a
  `FAMILY_IMPORT_ROOTS` entry, as above) or the upload folder `data/raw_imports`, which holds
  every managed copy (`readable_folders` in `services/raw_import_files_pg.py`). Any other path
  answers 403 and is logged; the file list shows it unavailable without looking it up and marks
  the row as recorded outside what CoGA reads (`outside_read_folders`), and the page gives the
  reason a Verify was refused. A family or sample delete unlinks a managed copy only inside the
  upload folder, and skips any other path a managed row names, with a log line. So an edited row
  can neither download any file the backend can read, nor make a delete remove any file it may
  write, nor name another family's package.
- ✅ **Raw-file download through a single-use ticket.** A source file can be many gigabytes, so
  the admin page has the browser save it natively, streamed to disk, by a navigation, which
  cannot carry the bearer header (`routers/raw_file_downloads.py`,
  `services/raw_file_download_tickets.py`):
  - The admin's signed-in, audited request (`POST /api/admin/data/files/<id>/download-link`,
    `get_current_admin_user`) checks that the file can be served (403 outside the folders above,
    410 gone) and mints a ticket bound to that admin and that one file: 256 random bits
    (`secrets.token_urlsafe(32)`), stored only as their SHA-256 in `raw_file_download_tickets`,
    valid for 60 seconds. It answers a URL that carries the ticket as `token`.
  - The download (`GET /api/admin/data/files/<id>/download?token=…`) takes the ticket instead
    of the bearer header and consumes it in one statement (`DELETE … RETURNING`, with the file
    and the expiry in its condition), so of two requests with it only one finds it. It then
    re-reads the account and serves the file only while it is active, still an admin and has
    not signed out since the ticket was minted, and checks the file's path again. A ticket that
    is unknown, used, expired, for another file or of an account that may no longer download is
    answered as an unknown file (404). The answer is `Cache-Control: private, no-store` and
    `Referrer-Policy: no-referrer`.
  - The download's audit row names the admin the ticket was minted for. The ticket is in no
    log line and no audit row: uvicorn's access log masks a `token` query value
    (`RedactQueryTokenFilter`), and the request log and audit row record the query string by its
    keys, or with `token` masked (`AUDIT_LOG_QUERY_STRING_MODE`). Expired rows are removed at
    the next mint (`e2e/test_e2e_raw_file_download_tickets.py`, `test_raw_file_download_tickets.py`).
  - The URL, with its ticket, does reach the browser's history and download list; it is spent
    by then, and expires within the minute if it was not used.
- ✅ **A package import reads only its own folder.** Package Import takes a folder only below
  `FAMILY_IMPORT_ROOTS` (`package_folder_not_allowed`), local folders only: a bucket is read
  through the folder it is mounted on, and a root with a scheme (`gs://`, `s3://`) stops the
  backend at start. The import watcher looks only into the `FAMILY_IMPORT_WATCH_ROOTS` entries
  that lie under `FAMILY_IMPORT_ROOTS`, and logs how many it left out (`watch_roots` in
  `services/import_watcher*.py`); a delivery it finds is imported only once a person approves
  it. The package list leaves out, and reads nothing in, a folder that is a symlink leading out
  of the roots. Every path a manifest names
  must lie inside the package folder (`_resolve_package_path` in
  `services/family_package_common.py`). Validation refuses with 400, before anything is read:
  an absolute path elsewhere, `..` that climbs out, a symlink that leads out, a path starting
  with `~` (never expanded to a home folder), and one that runs through a symlink loop.
  - The import opens no file of the package folder as its manifest, and no PED: it reads the
    manifest CoGA keeps, made from the delivery's package. CoGA writes nothing into a package
    folder ([data-import.md](data-import.md)).
  - A package's `ped/` folder or long-read folder (a dataset's, a sample's) that is a symlink
    is followed wherever it leads, by the package list and by Discover, which may propose a
    member from it; the owner chose a warning over a refusal. Discover and validation report
    each such link (`package_folder_link`): where it leads relative to the import roots, or
    that it leads outside them, never as an absolute path. A file read through such a link must
    still lie in the package.
- ✅ **No weak secrets outside development.** `Settings.validate_security_defaults` refuses to
  start when:
  - `SECRET_KEY` is a placeholder or shorter than 32 characters;
  - `CLICKHOUSE_PASSWORD` is empty or a placeholder;
  - `POSTGRES_PASSWORD` or `ADMIN_PASSWORD` is a placeholder, or `POSTGRES_APP_PASSWORD` is
    one when set;
  - `INTEGRITY_ANCHOR_SIGNING_KEY` is not the base64 of a 32-byte Ed25519 seed, or equals
    `SECRET_KEY` (then whoever can mint a session token could also sign an integrity anchor);
  - `SMTP_USERNAME` is set without `SMTP_STARTTLS=true`, which would send the mail server's
    password unencrypted.

  An unsigned integrity anchor is refused as well. Passwords are stored as bcrypt hashes (§3).
- ✅ **No cross-origin access outside development.** The deployed UI is served from the API's
  own origin, so the backend refuses to start while `CORS_ORIGINS` or `CORS_ORIGIN_REGEX`
  admits a loopback origin (`localhost`, `127.0.0.1`, `::1`, `0.0.0.0`) or any site (`*`, or a
  pattern matching an unrelated origin). The development defaults admit localhost with
  credentials, which would let a page served on the user's own machine call the API as the
  signed-in user. Terraform sets the app's origin and an empty pattern for every container of
  the backend image: the API and the schema-migration job.
- ✅ **Every running build names its commit.** Outside development the backend refuses to
  start without a `GIT_SHA` (7–40 hex characters), which every signed report records
  (TF-18 §2). `build.yml` and `ci/cloudbuild.backend.yaml` stamp it.
- ✅ **Metrics without identifiers, behind a token.** `GET /metrics` is off unless
  `METRICS_TOKEN` is set; then it answers only that bearer token (32+ characters outside
  development, distinct from the other secrets). It sits outside `/api`, the only path the load
  balancer and the frontend server pass to the backend, so it is never served to the internet.
  Requests are labelled by route template, never by path, so no family, sample or variant
  identifier reaches a metric ([monitoring.md](monitoring.md)). In the deployment a collector
  in the backend's own Cloud Run service scrapes it over the instance's loopback, with the token
  from Secret Manager, which only the backend's account may read (`terraform/monitoring.tf`).
- 🟡 **Alerts on what matters, pending the first apply.** Cloud Monitoring policies page on a
  damaged variant store, lost accountability events and an unreachable app. They warn on a
  stalled integrity check, a backed-up audit queue, server errors, a stuck import and missing
  metrics. An uptime check fetches `/api/health` through the load balancer
  ([monitoring.md](monitoring.md)).
- ✅ **The image ships only the scripts it runs:** `clinical_cnv_knowledgebase.py` (the admin
  rebuild) and `import_dgv.py` (an operator import). The test seeders (one creates a sign-in
  with a default password), the demo loaders and the CI checks stay out.
- ✅ **Passwords at sign-up** need at least 15 characters (`SIGNUP_PASSWORD_MIN_LENGTH`,
  following NIST SP 800-63B-4 for a single-factor password); a shorter one gets a 422 before
  any throttling or hashing. The device owner confirmed this policy on 2026-09-29.
- ✅ **Reference routers need a signed-in user**, the species list included. Reference data
  (genes, assemblies, the CNV catalogue) is not project-scoped: it is public and not PHI. Every
  route signs its caller in except the sign-in and sign-up, the sign-in configuration, health,
  version, metrics and the QC-report download. Every admin route refuses anyone else before it
  reads anything (`test_routes_require_sign_in.py`, `test_admin_route_gating.py`, both walking
  the app).
- ✅ **Outbound downloads.** The HPO bootstrap, on a database without HPO terms, reads HPO's
  newest release from GitHub and downloads it from the release's versioned PURL: every request,
  each redirect included, over HTTPS only, each answer capped in size, and the file imported
  only if it is an OBO file that states the release asked for; its SHA-256 is kept with the
  terms. Its backup download fetches the vendored file's release from its versioned URL and uses
  the file only if its SHA-256 is the vendored file's; another file is refused and logged before
  anything is written. The URLs and the backup's SHA-256 are fixed in the code; no setting
  changes them. An accepted backup file is written atomically
  ([data/ref-data/hpo/README.md](../data/ref-data/hpo/README.md#how-a-start-loads-hpo)). The
  clinical-CNV knowledgebase script runs with an allowlisted environment: no database
  passwords, signing keys or cloud credentials; `OMIM_API_KEY` is its one credential. It reads
  ClinGen's recurrent CNV file only if its SHA-256 is pinned for the assembly, and stops
  otherwise ([data-import.md](data-import.md)).
- ✅ **Bounded input sizes and decompression.** A file read whole is read up to
  `MAX_UPLOAD_BYTES` (1 GiB by default) and unpacked up to `MAX_DECOMPRESSED_UPLOAD_BYTES`
  (2 GiB), so a small gzip "bomb" cannot fill the memory (`services/upload_safety.py`). That
  covers the uploads of an SV file, a BED, a TRGT file, a PED, reference data and the NIPT
  artifact table, and the package files read the same way. Above either limit an upload is
  refused with 413; gzip that is not whole, or a BGZF file without its end-of-file block, with
  400. The small-variant upload streams its file and refuses a line longer than 16 MiB (413). A
  reference download is read up to 1 GiB and unpacked up to 4 GiB
  (`services/bounded_download.py`). The paths a request or a package may read are bounded as
  above.
- 🟡 **QC-report links** carry a 5-minute token, scoped to the family, the sample and the analysis
  whose report it opens, in the query string, because a browser navigation cannot send a bearer
  token. The report is served with
  `Referrer-Policy: no-referrer`, `Cache-Control: no-store` and a sandbox CSP. The token is
  masked in the access log, and the request audit keeps query keys only. It can still sit in
  the browser history until it expires.

**IDOR review.** Every endpoint that takes a `family_id`, `sample_id` or `project_id` goes
through the checkpoint above. No unscoped PHI endpoint was found.

**Accepted residual: IDs that are taken.** Family and sample IDs are unique across all
projects. So the Family Builder (`POST /api/ped/manual`), which an analyst of a project may
use, refuses an ID already in use, also by a family or sample the analyst cannot see:
`409 Family id already exists: <ID>` or `409 Sample id already exists: <IDs>`. With
`overwrite=true`, a non-admin gets `403 Only admins can overwrite existing families or samples`
when the family ID is in use; a free ID creates the family. The page offers the overwrite to an
admin only and tells anyone else to ask one. Each answer tells the analyst only that an ID they
gave is taken, naming none of the record's project, members, phenotypes, variants or reports.
The PED upload (`POST /api/ped/upload`) gives the same 409s, but only an admin, who sees every
project, may call it. The owner accepted the residual on 2026-10-28 and kept the behaviour:

- only a signed-in analyst of the project the request names, or an admin, reaches the check.
  A reader, a viewer in no project and a request naming another team's project are refused
  before it, the last as an unknown project;
- the request audit records each attempt with its caller and its answer;
- closing it would take IDs scoped per project, where an ID now names one family or sample in
  every record, folder and audit entry that carries it
  ([TF-13 §2](regulatory/TF-13-cybersecurity.md)).

**Session tokens.** Tokens are bearer JWTs kept in `localStorage`. Moving them to HttpOnly
cookies would add CSRF surface and rework the Microsoft sign-in and telemetry paths. Instead,
three things bound the damage an XSS, or a token copied from the browser, could do:

- the app's CSP, which allows no inline or outside scripts (§4a);
- the token lifetime: about an hour for Microsoft's access token, 2 hours for a local token
  (`ACCESS_TOKEN_EXPIRE_MINUTES`). MSAL renews Microsoft's token silently with its refresh
  token (kept in the tab's `sessionStorage`, gone when the tab closes) before each request,
  the API client's and the IGV viewer's alike (IGV asks for the session's token at each of its
  requests). MSAL answers for the account its own tab signed in with, so its token replaces the
  session's only when it is of the same account and issued later (`renewsToken` in
  `lib/accessToken.ts`): no tab puts an earlier user's token, or one a logout ended, in the
  session of a later sign-in;
- the logout, which ends every session of the account on the server: `POST /api/auth/logout`
  records when the account signed out (`users.sessions_ended_at`), and every request refuses a
  token issued to the account before then, CoGA's own and Microsoft's, on every device
  (`_refuse_if_signed_out` in `dependencies.py`).
  - CoGA's own tokens say when they were issued to the microsecond (`iat`), so a sign-in right
    after a logout is not taken for one before it; a token that does not say is refused, as no
    logout could refuse it.
  - Entra ID dates its tokens about five minutes early, so a Microsoft token counts as issued
    at its `iat` plus five minutes, the latest it can have been (`TOKEN_DATED_EARLY_SECONDS` in
    `core/azure.py`): a sign-in right after a logout works.
  - The logout ends the sessions at least just after the issue time of the token it was made
    with, so that token is refused whatever its date. The time is never moved back, should
    another instance's clock have run ahead.

Every request re-checks `is_active`, so deactivating a user ends their access at once, and the
role, so a role change takes effect at the account's next request (`get_current_superuser`,
`get_current_admin_user`). The jobs an administrator queues are held to the same (owner's
decision, 2026-10-28). Each keeps its requester by the account's id, and is not run when that
account is deactivated, gone, or no longer holds the role the job needs (an import: superuser
or admin; a gene-reference refresh or knowledgebase rebuild: admin) when the job starts. The job
then ends failed, saying why, with nothing written; the log names neither the account nor its
address:

- an import job (`family_package_import.run_family_import_job`), which runs as the account
  that requested it, is checked as a worker takes it up, and again when a job still validating
  is claimed again after its worker stopped. Nothing of the family is written.
- a gene-reference refresh (`gene_info_jobs_pg.run_gene_reference_refresh_job`) is checked as
  a worker takes it up, also again after its worker stopped. It frees its slot for the next
  refresh, and the gene records stay as they were. The refresh a start queues
  (`startup-bootstrap`) is no account's, and runs.
- a clinical CNV knowledgebase rebuild (`clinical_cnv_kb_jobs._run_job`) is checked as it
  starts and again before its load, its one write. It starts when queued, and its build, which
  writes nothing, runs for up to two hours. Nothing is loaded, and the previous knowledgebase
  stays. The rebuild a start queues (`startup-bootstrap`) is no account's, and runs.
- a DGV load (`dgv_load_jobs._run_job`) is checked as it starts and again before it commits.
  Nothing is committed, and the DGV variants from before stay. The load a start queues
  (`startup-bootstrap`) is no account's, and runs.
- a ClinVar load (`clinvar_load_jobs._run_job`) is checked as it starts and again before it
  releases its release. Its partition is dropped, and the current ClinVar release stays. The load
  a start queues (`startup-bootstrap`), and the one the daily check runs with
  `CLINVAR_WEEKLY_LOAD` (`clinvar-weekly`), is no account's, and runs.

A load of the genes known for incomplete penetrance (`gene_penetrance_jobs._run_job`) is not
checked: it reads public sources only (HPO's newest release and PanelApp) and stores what they
name, whoever asked, so an administrator's load runs as the weekly check's does
(`gene-penetrance-weekly`).

An import or a refresh already running when its account is deactivated or demoted runs to its
end: the account is checked as it starts, and stopping an import part-way would leave its
family to the import's fail-clean restore. A leaked token of an active user stays valid until
it expires or the user logs out, which ends every session of the account. There is no list of
single tokens to revoke: a logout ends them all, and an administrator stops an account at once
by deactivating it. Were Entra ID to date a token less than five minutes early, another
Microsoft token issued in the minutes before the logout would stay valid until it expires (the
one the logout was made with never does). CoGA's sign-out does
not end the Microsoft session in the browser (the sign-in page offers *Sign out of Microsoft*),
and someone who copied MSAL's refresh token from a tab can still get new Microsoft tokens,
issued after the logout, until that refresh token expires; ending the user's sessions in Entra
ID (*Revoke sessions*) stops that. For a single-lab internal deployment this is an **accepted
residual**.

**The idle lock** (REQ-SEC-009). A session nobody used for `SESSION_IDLE_MINUTES` (60 by default;
5 to 120, so no value switches it off, and the backend refuses to start on another) locks: it ends
in every tab of the browser, and the sign-in after it asks for the credentials (`lib/idleLock.ts`,
mounted in `Layout`).

- Use is the user's own input in any tab: a pointer, a key, the wheel. What a page does by itself
  is not: a list it asks for again, telemetry, a renewed token.
- The time of the last use and the limit (`GET /auth/config`) are in the `localStorage` the tabs
  share, and are read against the clock (`isSessionLocked` in `lib/auth.ts`). So a tab in use keeps
  the others open; a computer that slept locks as it wakes, before its first touch counts as use;
  and a tab opened again asks to sign in first. The API client sends no request with the token of a
  locked session, also before a tab has noticed the lock (`sessionAccessToken` in `lib/api.ts`). A
  last use or a limit that is missing or cannot be read locks, and so does a clock set back by more
  than the limit.
- A minute before, every tab says so; any use keeps the session open.
- A page without unsaved work goes to the sign-in page, which returns to it. One with unsaved work,
  or with an upload of sample data under way, stays, and an opaque dialog covers it
  (`SessionEndedDialog`): nothing of the page can be read, selected, searched or printed, and the
  tab's title names no family. It opens again only once the same account has signed in; a sign-in of
  another account ends it.
- That sign-in, and only that one, asks for the credentials: the CAS server gets `renew=true`, at
  its login page and as it checks the ticket (`core/cas.py`); Microsoft gets `prompt=login`; the
  password form asks by itself. An ordinary sign-in goes on with a session that is open at the
  organisation. A session that expired and was then left unused for as long counts as locked; one
  that was logged out does not.
- The lock is recorded in the UI-event log, under the user who left the session open (`lock`).

What the lock does not protect against:

- **The server knows nothing of it.** The token stays valid there until it expires (2 hours for
  CoGA's own, about an hour for Microsoft's), and MSAL's refresh token stays in a tab that keeps
  unsaved work. Someone who copied a token, or who opens the browser's developer tools on the
  unattended computer, is not stopped. Nor is someone who clears the site's data in the browser:
  CoGA then knows of no lock, and the next sign-in is an ordinary one, which an open session at the
  organisation lets through. Only a logout ends the session on the server; the lock does
  not log out, because that would also end the user's session on another computer.
- **Until it locks, the screen is open.** For up to the limit anyone at the computer reads, reviews
  and signs out as its user: CoGA asks for no PIN or password at a review or at the sign-out. Users
  lock their computer when they leave it (TF-15 §3 item 8).
- **The sign-in is as strong as the organisation makes it.** Whether it asks for a second factor is
  its policy, and a browser that keeps passwords may fill one in. After a colleague has signed in
  at the lock with their own Microsoft account and logged out, Microsoft's list of accounts still
  offers the first user's, as after any logout: on a shared computer, *Sign out of Microsoft* too.
- **Whether the credentials were asked** is for the CAS server to say, by its protocol, as it
  checks the ticket. For Microsoft, `prompt=login` is the browser's request, and CoGA does not
  check that it was followed. That `login.ugent.be` asks for the password while its own session is
  open is to be witnessed on the test server ([SEC-42](open-issues.md)).
- **A question of the browser's own** (*Leave it and lose them?*, a replacement to confirm) stops the
  page while it is open: the page beneath stays in view, and locks once it is answered. What the
  answer sends after the limit goes without the user's token, and is refused.
- **What is outside CoGA's pages** stays: a pipeline QC report opened in a tab of its own (reading
  it is no use of CoGA either), a downloaded or printed report, and the address bar and the
  history, which name the page with its family ID.

The UI telemetry sends its last events, as the page is hidden or closed, with a `keepalive`
request that cannot wait for a renewal: it sends the token the session holds. So the flush
timer renews a Microsoft session's token that expires within five minutes, also when nothing
is queued, and again when the page is hidden or shown (`lib/telemetry.ts`).

Events that would go with an expired token (the device slept, or MSAL needs the user), a
batch the API refuses for its session (401), and the events queued when another request's 401
ended the session are neither sent nor dropped. They wait in the browser's `localStorage` under
the account they were queued under (the token's Microsoft object ID, else its subject), at most
200 per account, and go out with that account's next flush the API takes, after a renewal or
its next sign-in, never under another account. A batch stays queued until the API acknowledges
it, so the flush at page close also sends one still in flight. The browser gives each event its
id (`event_id`), under which the API stores it once (§2), so a batch sent again stores nothing
twice.

The page-close `keepalive` keeps its events the same way: they leave the browser only once the
API has taken them (a 2xx answer). A keepalive that fails, is refused, or whose answer the
closing page never reads goes out again with the account's next flush; an event that did
arrive is stored once. Each kept event has its own key (`coga.ui-events.kept.<event_id>`), so
tabs keeping or sending events at once cannot undo each other's writes; at worst two tabs send
an event, which the API stores once. Only the limit of 200 per account (oldest first) removes a
kept event the API has not answered. An event made with no session (on the sign-in page, or
once the session has ended) is not recorded: the API records every event of a batch as the act
of the user whose token sends it, and no account made this one.

**Emergency (break-glass) administrator.** With Microsoft or CAS sign-in there is one local
account, the emergency administrator: the account `ADMIN_USERNAME` names (`coga-admin` on
Google Cloud). The deployment seeds it; it is bound to no Microsoft object ID. CoGA will not change
its administrator role or deactivate it, so the break-glass sign-in works whenever the
override is on. Its password is `ADMIN_PASSWORD` (Secret Manager); the seed replaces the stored
hash whenever it no longer matches, so rotating the secret rotates the password. It signs in
with that password at `/login/emergency`, and only while `AZURE_ADMIN_OVERRIDE` is on (default
off, deployment-gcp.md §12.11). Any other account's password, and any local token not its own,
is refused. Every such sign-in and every request made with it is logged
(`azure_admin_override`, WARNING) and flagged in its audit row
(`request_meta.emergency_sign_in`, §2). While the override is on, the admin trust boundary
includes anyone holding `SECRET_KEY` or the emergency password, without MFA: switch it on only
for an emergency, and off afterwards. The sign-in page does not link to it, so nobody is led
to type a Microsoft password into CoGA.

**The account list is for administrators.** `GET /api/auth/users` returns the names and
e-mail addresses of the accounts, to administrators only (`get_current_admin_user`; a
superuser is refused too). Anyone else gets the 403 of the other admin routes; an inactive
administrator gets the 401 of every inactive account. The family page's assignee and reviewer
pickers read the family's own list, its projects' analysts, the superusers and the admins (§1),
not this one. So a member of the directory who can sign in with Microsoft without being
assigned to the lab's group (deployment-gcp.md §12.11) does not see the staff roster (owner's
decision, 2026-10-28).

## 2. Access / audit logging

- ✅ **Who accessed what, and when.** The request middleware (`middleware/request_logging.py`)
  records every API request in `audit_log_events`: the user (when signed in), method, path,
  status, time and client address. Failed logins are counted apart (`auth_login_attempts`).
- ✅ **Requests for other projects' records stay visible in the audit.** Such a request is
  answered as for an unknown ID, but its row carries `request_meta.record_hidden` (§1), so the
  audit shows who asked for families, samples or projects outside their own. The admin
  *Audit logs* page flags the row in its *Flags* column (*Family outside the user's projects*)
  and shows nothing else of `request_meta`, which also holds two request headers
  (`AdminAuditLogsPage.tsx`).
- ✅ **Accounts made and changed, and the emergency sign-in, stay visible in the audit.**
  The row of a request that made an account at a first Microsoft or CAS sign-in, changed an
  account's role, activation, archive state or project access, or deleted an account, carries
  `request_meta.account_change`: the account, and each field from and to. The emergency administrator's password sign-in, and
  every request made with it, carries `request_meta.emergency_sign_in`. The *Audit logs* page
  flags both in its *Flags* column (*Account …: role viewer → admin*, *… project access
  changed*, *Emergency sign-in*).
- ✅ **Minimal personal data.** Query strings are reduced to their keys by default
  (`AUDIT_LOG_QUERY_STRING_MODE=keys`), and secret-like body fields are masked. The body of `POST /api/ui-events` is not copied: its
  audit row records the event count and the byte size, and the masked events are kept once, in
  `ui_events`.
- ✅ **The admin lists read the trails without changing them.** *Audit logs* (`GET
  /api/admin/audit-logs`, `GET /api/admin/ui-events`; administrators only) page by keyset on
  `(created_at, id)` with an opaque cursor, read the last 7 days unless the administrator widens
  the window, and filter on the exact user, the method, the status code, the event type or the
  start of the path; they hold no total and no substring search, so a page costs what it returns
  (`services/event_log_paging.py`). Every value is a bound parameter and the cursor is validated;
  nothing here writes either table.
- ✅ **Append-only.** Triggers in `04_traceability.sql` block DELETE and UPDATE on
  `audit_log_events` and on the UI-event log `ui_events`, and `05_grants.sql` revokes
  UPDATE, DELETE and TRUNCATE on both from the runtime role `coga_app`, which holds no
  privilege at all on their monthly partitions and may not detach or drop one. The function it
  may call to make the months around now runs as the owner with a `search_path` that ends with
  `pg_temp`, and `coga_app` may make no temporary object (`TEMPORARY` is revoked from `PUBLIC`)
  and no object in the `public` schema (`CREATE` is revoked), so no code of the caller's runs as
  the owner. The one exception is the
  `ON DELETE SET NULL` unlink when a user account is deleted; the copied `user_email` and
  `user_role` keep the actor. Neither table is hash-chained: a request row and a UI event record
  access and use, not a clinical decision, and a UI event is what the browser reports of itself.
- ✅ **Retention.** Both tables are partitioned by calendar month (UTC). The request audit is
  kept `AUDIT_LOG_RETENTION_MONTHS` (default 120, ten years) and the UI-event log
  `UI_EVENT_RETENTION_MONTHS` (default 6): the owner's terms, which the DPO and QA confirm
  (open issue SEC-6). A term below its floor (12 and 3 months) is refused at start. Only the
  retention command removes rows, a month past its term at a time, as the table owner, never the
  API or `coga_app`: it exports the month to a checksummed CSV file in `EVENT_LOG_EXPORT_DIR`,
  verifies it, and in one transaction detaches and drops the month and records the removal
  (table, month, row count, the export's SHA-256) on the hash-chained clinical audit trail. A
  dry run lists what it would remove. Nothing is removed unless it runs, nor while the export
  folder is unset ([database.md](database.md#04_traceabilitysql-provenance-audit-and-integrity),
  "Retention of the event logs"; scheduling in [deployment-vm.md](deployment-vm.md#retention-of-the-event-logs)).
  The exports hold what the tables held, user e-mail addresses and client addresses included:
  their folder is kept with the access of the database's backups.
- ✅ **No silent loss (S-5).**
  - A full queue applies backpressure for up to `AUDIT_LOG_BACKPRESSURE_TIMEOUT_SECONDS`, then
    writes the event directly.
  - The worker retries failed writes (`AUDIT_LOG_MAX_WRITE_ATTEMPTS`), then writes the batch's
    events one at a time.
  - An event that still cannot be stored is logged at ERROR with its (already masked) payload
    and counted for alerting.
  - The same holds without the queue, with `AUDIT_LOG_MODE=sync` or while no worker runs
    (before startup completes, after shutdown): each event is written as its request runs, and
    a failed write is logged and counted the same way.
  - Neither the request nor a batch of UI events fails because of it: the UI-event endpoint
    still answers 202, so the browser does not resend the events already stored.
  - One event the database refuses for its own sake (a constraint, or a value its driver
    cannot encode, such as a UI event's time before the year 1 in UTC) fails every attempt of
    its batch's INSERT, which holds up to `AUDIT_LOG_BATCH_SIZE` events of any user's. Written
    one at a time, each once and without waiting, it costs only itself.
  - A write that cannot reach the database at all (no connection) ends that pass; the events
    not yet written are recorded without being tried.
  - Outside development the backend refuses to start with `AUDIT_LOG_DROP_ALLOWED=true`, which
    drops events (`services/event_pipeline.py`), or with `AUDIT_LOG_MODE=off`, which writes no
    request or UI-event log at all (`core/config.py`).
- ✅ **Each event stored once, and a deleted user's row kept.** A commit whose answer
  never reaches the worker (the connection dropped as Postgres committed) looks like a failed
  write, and the batch is written again. So each event carries its own id, `event_id`, and
  time, `created_at`, given when the event is made, before it is queued, and the writers' INSERT
  does nothing for an event the table holds (`ON CONFLICT (event_id, created_at) DO NOTHING`,
  unique in both tables).
  - A UI event's id is the one the browser gave it (a UUID; an event without one gets the
    server's), so a batch the browser sends again within the day, such as one in flight as its
    page closed, is stored once too: the INSERT also skips an id the table holds from the day
    before on, under a lock its writers share. An id the table holds stores and changes nothing:
    with one, a client can keep out only its own event, as it could by not sending it
    (`routers/ui_events.py`).
  - A row naming a user whose account was deleted while the row waited in the queue (operator
    SQL only) fails the foreign key on `user_id`. Written alone, it is stored without the link:
    the user's id is kept in `request_meta._deleted_user_id` (`detail._deleted_user_id` for a UI
    event), and `user_email` and `user_role` keep the actor. The log says so by the error's
    kind, without values; the event is stored, so it is not counted as lost
    ([database.md](database.md)).
- ✅ **No request escapes the audit table.** Postgres refuses a NUL, half a surrogate pair,
  `NaN` and `Infinity` in TEXT or JSONB. A signed-in user can put one in a JSON field the
  endpoint ignores, or `%00` in the URL. Such a value is stored as a visible escape, with the
  columns named in `request_meta._escaped` ([database.md](database.md)); the UI-event log does
  the same, in `detail._escaped`. The *Audit logs* page shows the flag, with the columns, in
  the *Flags* column of both views. A NUL in the URL is refused at sign-in (§1), and the
  refusal's row is kept the same way, under the caller's name. A UI event's `occurred_at` (the
  browser's clock) is kept only from a day before to five minutes after the server received
  the event; any other value, such as one the database driver cannot convert to UTC
  (`0001-01-01T00:00:00+05:00`), is stored as the receive time, with the client's value in
  `detail._client_occurred_at`, which a client cannot set (`routers/ui_events.py`).
- ✅ **A failed audit write is logged by its kind.** The log line names the exception by its
  type and SQLSTATE (`describe_error` in `core/coga_logging.py`), never by the error's text,
  which quotes the statement and the row it could not insert. The row itself is logged once,
  as its masked payload (S-5).
- ✅ **No request body and no error text in the application log.** The request body and an
  error's text, which for a failed statement quotes its SQL and parameters (values from the
  request, or read for it), are written only to `audit_log_events`.
  - An unhandled error's 500 line gives the error's kind (`describe_error`: the exception type
    with the driver's error and SQLSTATE, or ClickHouse's error code and name), the route
    template and the frames of every exception in its chain, without their messages
    (`describe_traceback`).
  - Starlette raises the error again to uvicorn once it has answered the 500, and uvicorn logs
    it with its traceback; a filter writes that traceback the same way
    (`RedactServerErrorFilter`, installed by `main.py`). The full text stays in the request's
    audit row (`audit_log_events.error`), which only an admin reads.
  - The other lines that log a failed query on a request path (Sample QC, the ClickHouse
    variant query and its retry) name it the same way.
  - A failed gene-reference refresh ends its job with a fixed sentence that names the error's
    kind, which the admin page shows, and logs the job and the kind: the error's text can quote
    a source's address or a statement's values (`gene_info_jobs_pg.py`).
  - Every other line that carries an exception (`logger.exception()`, `exc_info=True`), from
    any logger (CoGA's or a library's) and at any level, is written the same way by the JSON
    formatter (`JsonLogFormatter`): the exception's kind in `error`, the frames of its chain in
    `traceback`, never its message. If the traceback cannot be written, the line still goes out
    with the kind, because a formatter that fails makes `logging` print the logged exception's
    full text to stderr.
  - The one exception is a row the audit table cannot store: it is logged at ERROR with its
    masked payload, body and error text included, so it can be restored (S-5).
  - What an event loop reports to its exception handler (a task's exception that nobody
    retrieved, a callback that raised, a transport's error) is logged by
    `log_event_loop_exception`, installed by the lifespan on the loop uvicorn runs the app on,
    where every background worker runs as a task, and by an import-worker process
    (`backend/app/import_worker.py`) on its own loop, which writes the same JSON log.
    asyncio's own handler, and uvloop's, write each object's repr into the message: a task's
    repr holds its exception's message, and the callback's line quotes its arguments (uvloop;
    asyncio on Python 3.12). The line gives asyncio's fixed message up to the first object
    it quotes (a message it does not know is not written), the task by its name and coroutine,
    other objects by their type, and the exception by its kind and frames. asyncio's debug
    mode, which writes reprs in lines of its own, is never turned on.
- ✅ **No family or sample ID in the application log.** The family and sample IDs are
  the lab's identifiers of a patient's samples, and a log line never carries them (the owner,
  2026-11-10). A line names a family by its UUID (`families.id`) or by the import job that
  writes it, and a sample by its UUID or not at all.
  - The import's bookkeeping when a write of a family fails, the uploads' clean-ups, Sample
    QC's warnings, the lineage and ranking warm-ups, and the sign-out's tamper alarm, which
    gives `family_uuid` in its fields, name no family ID. An ambiguous pedigree's warning gives
    the counts of its couples and their children.
  - A path that holds an ID is not logged either. A package file that cannot be read is
    named by its kind (the PGT reader's KING table is named after the family ID), and a
    raw-file provenance record that was not written by its family's UUID and dataset, without
    the file's name. A managed copy left behind is named by the random prefix of its name,
    which finds it in the upload folder.
  - The two lines that refuse a recorded storage path outside the folders CoGA reads or
    deletes a raw file in name the record by its ID and the kind of place the path names (an
    absolute or a relative path), never the path: it can name another family's package folder
    (the owner, 2026-11-10). The record, by its ID, still holds the
    path, so an edited row leaves its trace (`raw_import_files_pg.py`).
  - A unit test reads every logging call in `backend/app` and refuses one that reads a value
    held under a family's or a sample's ID name (`test_logs_name_no_family_or_sample.py`).
- ✅ **A stored, answered or logged error is CoGA's sentence or the error's kind.** The
  message of a failed dataset and its line in the job's log, the import job's error, the status
  of a gene reference source that could not be read (which each gene's record keeps and the gene
  and admin pages show), the error of a DGV load and of a clinical CNV knowledgebase rebuild,
  the HPO release check, an HTTP answer and a log line hold CoGA's own refusal as it is
  written, and any other error by its kind (`describe_error`), its frames in the server log.
  Never the error's text: a failed statement's SQL and the values it was given, a line of a
  package file, the address a source was read from. CoGA's own refusal is an `HTTPException`
  or an error of a class CoGA defines (`own_error_message` in `core/coga_logging.py`;
  `error_text` gives the one or the other); the import's refusals raise `ImportRefused`.
  - An error class of CoGA's that wraps another error (a Monarch, HPO or GTF download, the
    schema migration) names that error by its kind, so its sentence quotes no other text.
  - A manifest that does not parse is told by where it fails (a YAML error's line and column,
    a model error's field), and a PED that is not UTF-8 by the byte, never by the text the
    error quotes. A refusal that quotes a manifest's `vcf_sample` or a file's column names
    shows each character a reader cannot see as its escape (`visible`).
  - A unit test reads every `except … as` handler in `backend/app` and refuses an error read
    as text, or whole into a log line, an answer or an error raised, other than through these
    functions (`test_error_text_kept_out.py`).
- 🟡 **Request bodies are logged with their clinical content**; only secret-like keys are
  masked. Consider masking PHI fields if bodies are kept long-term.
- ⛔ **Byte-level downloads (S-4).** The browser reads no bucket: the backend serves every
  byte of a CRAM/BAM, signal track or QC report itself, and each request (IGV's byte ranges
  included) is a row of `audit_log_events`, with its user, route and status. The backend reads
  the mounted PHI bucket as its own service account (the import worker, as its own); the bucket's data-access audit log of
  those reads is configured only in the central infra template (§4).

The clinical audit trail is separate: classifications, tags and notes, phenotype changes,
compound-het pair reviews, pedigree and member changes, saves that change a family's status,
assignee or reviewer, a family's deletion and sign-outs. It
is append-only and hash-chained per family, with the pedigree's structure versions on a chain
of their own; see [clinical-traceability.md](clinical-traceability.md).

## 3. Encryption

- ✅ **Passwords** are bcrypt-hashed.
- 🟡 **To the datastores (S-2).** The backend supports TLS to both: `POSTGRES_SSLMODE`
  (for example `require` or `verify-full`) and `CLICKHOUSE_SECURE=true` with
  `CLICKHOUSE_HTTP_PORT=8443` and `CLICKHOUSE_VERIFY=true`. The defaults stay plain for local
  work. The Terraform target reaches Cloud SQL through the Cloud SQL connector, on an instance
  that accepts encrypted connections only, and serves ClickHouse over HTTPS on 8443 with a
  private CA the backend verifies.
- 🟡 **At rest (S-1).** Docker Compose, for local work, keeps Postgres and ClickHouse on plain
  Docker volumes. The Terraform target encrypts Cloud SQL, both ClickHouse disks and both
  buckets with a customer-managed key (CMEK), a required variable with no fallback.
- ✅ **In transit at the edge.** The HTTPS load balancer accepts TLS 1.2 and later, with the
  `MODERN` profile. Behind it the app page and the API both send
  `Strict-Transport-Security: max-age=63072000; includeSubDomains`: Terraform sets
  `ENABLE_HSTS=true` on both Cloud Run services, so a browser that has opened the app keeps to
  HTTPS for that host for two years. The API's 500 for an exception nothing else answers
  carries it too. The load balancer's HTTPS URL map sets the same header on every answer it
  relays, in place of the services' own, so Cloud Run's own error pages carry it as well. Whether it reaches the answers the load balancer and Cloud Armor give themselves (a
  refusal, a rate limit) is to be checked on the deployed load balancer. Docker Compose serves
  plain HTTP and leaves it off.
- ✅ **Compression and BREACH.** The API gzips a whole JSON answer of 1 KiB or more for a client
  that accepts gzip (`middleware/compression.py`); the frontend server gzips its build files and
  the app shell. Streamed and file-served answers (CSV exports, CRAM and signal-track ranges, QC
  reports, the admin download) are never compressed. BREACH needs a secret and attacker-chosen
  text in the same compressed body. Session tokens travel in the `Authorization` header and, for
  the Microsoft sign-in, in the browser's storage, never in a response body that reflects a
  request value; the one body that holds a token (the sign-in answer) is under the 1 KiB floor
  and echoes no input. A new endpoint that returns a secret beside request input must be listed
  as uncompressed in that middleware.

## 4. Object storage / deployment path & PHI scoping

The deployment is written as Terraform in [`terraform/`](../terraform/) (Cloud Run, Cloud SQL,
a ClickHouse VM, buckets, Cloud Armor) and has not been applied: there is no GCP project. Each
item below is written and reviewable, without deployed evidence.

| Item | State |
| --- | --- |
| S-1 encryption at rest | 🟡 CMEK on the database, the disks and both buckets, in Terraform |
| S-2 TLS to the datastores | 🟡 supported by the app; set in Terraform |
| S-3 secrets | 🟡 seven application secrets in Secret Manager (the metrics token among them), values added by hand, plus the ClickHouse TLS key and certificate that Terraform generates; Cloud Run reads them by reference; the Terraform state and plan hold no password or private key (the owner's password and the TLS keys pass through write-only arguments); no rotation automation |
| S-4 byte-level download audit | ⛔ open: the bucket's data-access audit log is configured only in the central infra template; every byte a user gets is served by the backend, one audited request each |
| S-8 network | 🟡 private database and ClickHouse, no SSH, Cloud Run reachable only through the load balancer, Cloud Armor; the WAF enforcement, the institutional IP allowlist and the ClickHouse egress lockdown are go-live switches |

What the application relies on there:

- **Buckets.** A PHI bucket (the import packages, under `imports/<project>/<package>`) and a
  reference-data bucket, both with uniform bucket-level access, public access prevention and
  CMEK. Neither has a CORS policy: no browser reads them.
- **Least privilege.** The backend's service account holds `roles/storage.objectViewer`
  (read-only) on both buckets, and the backend mounts each as a read-only Cloud Storage
  volume: the PHI bucket's `imports/` folder at `/data/imports` (`FAMILY_IMPORT_ROOTS`,
  `FAMILY_IMPORT_WATCH_ROOTS`), the reference data at `/data/ref-data`. Nothing in the app
  writes to either bucket; the pipelines deliver the packages and the operator loads the
  reference files. The grant covers the whole bucket, not a prefix. The account signs no URL,
  so it needs no token-creator role on itself. The import worker (the `coga-import-worker`
  Cloud Run worker pool, which runs the imports; `terraform/import-worker.tf`) runs as an account
  of its own: `roles/cloudsql.client`, log writing, the secrets the API's settings read (the
  Postgres, ClickHouse and admin passwords, the signing and anchor keys, never the metrics token)
  and `roles/storage.objectViewer` on the PHI bucket alone, read through the same `imports/`
  mount. It has no reference-data bucket, no port and no ingress, and reaches Cloud SQL and
  ClickHouse over the same private connector and TLS as the API.
- **Mail.** CoGA sends mail only through the mail server `SMTP_HOST` names
  (`services/outgoing_mail.py`), encrypted with `SMTP_STARTTLS` and signed in to with
  `SMTP_USERNAME` only after STARTTLS outside development. Terraform sets no `SMTP_*`, so the
  Google Cloud deployment sends none. Five mails go out, none with patient data beyond a
  family's ID:
  - to every active administrator, about an account that waits for approval: the account's
    name, address and affiliation;
  - to the user whose account an administrator makes active (approved, or activated again), at
    that account's address: that it can sign in, who activated it and how it signs in, with a
    link to the sign-in page;
  - to the user a family is newly assigned to: the family's ID, the lab's pseudonymous ID (the
    owner's choice), who assigned it and when, with a link to the family; its subject names no
    family. No mail goes out when someone assigns a family to themselves;
  - to the family's reviewer when someone else submits an analysis for sign-out, and to who
    submitted it when someone else sends it back: the family's ID, the analysis, who did it and
    when, with a link to the report; its subject names no family. The reason of a return is on the
    report page only;
  - to every active administrator, the test an administrator sends from the Users page
    (`POST /api/auth/account-request-mail/test`): a fixed text saying the account-request mail
    reaches that address, with no account's or family's data.

  A link is given only when CoGA knows its own address, from `CAS_SERVICE_URL`. The log names
  neither an address, nor the family, nor the mail server's text.
- **Client address.** Behind the load balancer the backend takes the client address
  `TRUSTED_PROXY_HOPS` entries from the right of `X-Forwarded-For` (Terraform sets 2), never the
  left-most entry, which a client can set. The audit log and the sign-up and login throttles
  use it.

### 4a. Web tier: the single-page app and its `/api` proxy

- ✅ **Logout leaves nothing behind.** It flushes the pending UI telemetry, clears the query
  cache (which holds family data), and only then the session; after a Microsoft sign-in, also
  MSAL's accounts and tokens in the tab. Only UI events the API has not taken (their token had
  expired by the logout, or the logout's keepalive did not arrive) stay, under their account,
  for its next sign-in (*Session tokens*, §1).
  - It then ends the session on the server (`endServerSession` in `lib/api.ts`,
    `POST /api/auth/logout`): every token issued to the account before it is refused, on every
    device, so a copy of the token stops working at the logout, not at its expiry. The request
    goes once the API has answered the flushed UI events (which it would otherwise refuse), or
    after two seconds, or at once when the page closes; as a keepalive it survives the page.
    When it does not arrive (offline, or the token had already expired), the account's tokens
    stay valid until they expire.
  - A logout in one tab ends the session in every tab of the browser, since they share it:
    told by the browser that the token is gone, each other tab clears its query cache and
    MSAL's account and tokens, and opens the sign-in page (`onSessionEndedElsewhere` in
    `lib/auth.ts`, used by `Layout`). The storage wrapper keeps a
    page's own copy of a write only where the browser's storage did not take it
    (`lib/storage.ts`). Copying every write would let a tab that had written the token itself
    (it signed in, or renewed a Microsoft token) read it back after another tab's logout, go on
    showing the user's data, and sign every tab in again at its next renewal.
  - A sign-in of another account in another tab (on a sign-in page left open there) ends the
    session the same way: the other tabs see the user name (the account's address) change and
    clear that account's session, so no tab goes on as an account it does not show; the
    account signs in again. A token renewal, and a sign-in of the same account, keep the user
    name, and the session goes on.
  - A session the API refuses (401) has expired, in every tab (`expireSession`, `endExpiredSession`):
    each tab opens the sign-in page, which returns to its page. The token is emptied, while the
    account's name, role and way of signing in stay in `localStorage` until the next sign-in or a
    logout: by them a tab tells a new sign-in of the same account from one of another, which ends
    the page as above. A refusal of a token that has been replaced since ends nothing. A sign-in page
    opened without a session forgets the Microsoft account an ended one left in its tab.
  - A page that holds unsaved work (`lib/unsavedWork.ts`) stays open when its session expires, with
    the family's data on it (covered once the session has locked, *The idle lock*, §1), and asks the
    user to sign in again in a new tab and save, or to leave without saving (`SessionEndedDialog`). It reads and saves nothing more until then: every
    request without a session is refused, and a refused read waits for the sign-in, because a
    failed one would take the place of the page and its unsaved work. That read is sent again for the
    same account only: a logout, or a sign-in of another account, ends the wait (`sessionGoesOn` in
    `lib/api.ts`). Any page stays on screen until its first refused request; this one stays until the
    user decides. A logout, or a sign-in of another account, ends it at once, in every tab.
  - Login starts with an empty cache. The Microsoft sign-in always asks which account
    continues, so a shared workstation never silently signs the next person in as the previous
    one. A page that Back brings as the browser had kept it is loaded again (`lib/idleLock.ts`), so
    it shows nothing of a session that has ended. The page CoGA asked for travels to Microsoft only
    as a random key (the path, with any family ID in it, stays in the tab).
- ✅ **A sign-in returns only to a page of this site.** The login page follows a `next` only in
  the form the route guards and the expired-session handler write (`signInPath` in
  `lib/auth.ts`): a `/`, a letter or a digit, then printable ASCII without a backslash
  (`SAME_SITE_PATH` in `pages/auth/LoginPage.tsx`, REQ-UI-006). Any other value opens the
  dashboard, as an absent one does: a scheme, `//`, a backslash, whitespace or a control
  character, and a path that starts with a percent-encoded character, such as `/%09/host`,
  which a browser reads as `//host` once the query string is decoded. The backend reads no
  `next` and builds no redirect from user input. The proxy rewrites only a redirect on the
  backend's own internal origin, into a path on this site with one leading slash, so it never
  turns one into `//host` or `/\host` (`frontend/proxyLocation.mjs`).
- ✅ **Encoded path segments.** API paths are built with `apiPath` (`lib/apiPath.ts`), which
  percent-encodes every identifier, so an imported id such as `../families/F1` cannot redirect
  a call. Query strings go through `raw()`.
  - The URLs the backend hands the browser to follow (the alignment and signal-track
    manifests IGV reads, the QC-report link) encode each ID the same way
    (`backend/app/core/url_path.py`): an ID holding `?`, `#` or `%` reaches its own file, and
    one holding `../` cannot reach another family's.
  - Two kinds of ID cannot be reached through a path segment: one that is exactly `.` or `..`
    (a browser resolves it whatever its encoding) and one holding `/` (the backend matches its
    routes on the decoded path). Such a request answers 404. The ID rule refuses both, along
    with a `\` and every character a reader cannot see (a C1 control, a text-direction or
    zero-width character, any other non-printable character), wherever an ID is written
    (`services/family_identifiers.py`). A refusal that quotes an ID it could not match (a member
    the family lacks, a VCF column that names none) shows each such character as its escape, as
    the rule's own refusals do (`visible`).
  - On a case-insensitive file system (a macOS bind mount in development), two family IDs that
    differ only in case share every folder named after an ID. Production storage is
    case-sensitive, and the rule leaves case alone.
  - In-app routes are built the same way, with `routePath` (`lib/routePath.ts`), so a link or
    a navigation to a family, panel, CNV or report code keeps an ID holding `?`, `#`, `%` or
    `/` whole. Raw, `?` and `#` would cut the path short and `/` would add a segment no route
    matches. A guard test finds any route template left raw.
  - The IGV page's Back link takes its `back_path` only when it is one of the family pages, as
    the HPO page's does: a link could send it to another site.
  - A file named after an ID (the PED download, a variant export, a CRAM or QC report) carries
    its name in `Content-Disposition` encoded as RFC 6266 has it
    (`backend/app/core/content_disposition.py`). A name with a quote, a backslash, a percent
    sign or a character outside ASCII goes in `filename*`, with an ASCII stand-in in
    `filename`. Raw, a quote would end the name early, and an ID beyond Latin-1 would fail the
    PED download with a 500.
- ✅ **Escaped tooltips.** The d3 tooltips built as HTML escape their values
  (`lib/escapeHtml.ts`).
- ✅ **Proxy robustness** (`frontend/server.mjs`, `proxyRequest.mjs`). A reset mid-stream ends
  that response instead of crashing. The backend must start answering within
  `API_PROXY_TIMEOUT_MS` (else 504). A client that goes away aborts the upstream request. The
  502/504 body does not name the internal backend. Every answer the server gives itself carries
  its security headers (below), HSTS as `ENABLE_HSTS` says: that 502 or 504, the 500 to an
  error nothing else handled (what went wrong is in the server log only), and the
  400, 408 or 431 to a request Node cannot read. An answer the proxy relays carries the
  backend's own.
- ✅ **Forwarded headers.** The proxy sends the backend one clean `X-Forwarded-For` (its peer,
  or what the trusted proxy in front of it added) plus `X-Forwarded-Proto` and `-Host`, so a
  browser cannot choose the address the backend throttles and audits. On Cloud Run the load
  balancer sends `/api` straight to the backend; this proxy is the path for Docker Compose.
  Terraform gives the frontend service the backend service's address as `BACKEND_URL`
  (SEC-23), but the backend's ingress admits only the load balancer and internal traffic, and
  the frontend's traffic does not go through the VPC, so on Cloud Run the proxy would be
  refused there.
- ✅ **Headers** (`frontend/securityHeaders.mjs`): a CSP that allows scripts only from the app
  itself (`script-src 'self'`), no framing and no plugins, and a `Permissions-Policy` that
  denies the camera, microphone, geolocation, payment, USB and the other device APIs. API
  responses carry `default-src 'none'` (`backend/app/middleware/security_headers.py`), the 500
  for an exception nothing else answers included. Where TLS ends in front of the app,
  `ENABLE_HSTS=true` adds the HSTS header the API sends (§3). The frontend server reads the
  setting as the backend does, so `1`, `True` or `yes` turn on both headers.
- 🟡 **CSP `connect-src`** is `'self' https:` by default, because IGV loads genomes from a
  changing set of hosts. A deployment that knows its hosts narrows it with `CSP_CONNECT_SRC`,
  keeping `https://login.microsoftonline.com` with Microsoft sign-in (the browser fetches its
  tokens there). `style-src` keeps `'unsafe-inline'` because IGV injects inline styles.
- ✅ **Docker Compose** publishes Postgres, ClickHouse and the backend on loopback only, and the
  frontend container gets only the settings its server reads. The API and the import workers
  run as the unprivileged uid 10001 of the production image (`backend/Dockerfile`), in Compose
  and on the VM as on Cloud Run: a flaw in either reaches only `/data`, the import temp folder
  and the app tree, not the host's other files, and no process of CoGA can write a delivered
  package on a share mounted read-only. The development stack runs the dev image as root, on
  the developer's own checkout.

## 5. CI enforcement of the gates

Every pull request, push to `main` and merge-queue group runs the gates in:

- `ci.yml`: backend, frontend, smoke, e2e, e2e-playwright, catalogue, plus coverage, the SBOM,
  a build of both production images that pushes nothing, and `lock`, which compiles the
  backend locks again with `scripts/compile-requirements.sh` and fails when they differ (S-7);
- `security.yml`: `deps` (blocking `pip-audit --require-hashes` and production `npm audit`),
  `secret-scan` (gitleaks over the full history) and `codeql` (Python and
  JavaScript/TypeScript).

All of these except the SBOM, the image build and `lock`, plus GitHub's `CodeQL`
code-scanning result, are the twelve required status checks on `main` (S-6, the ruleset
`CoGA_branch_protect`). A branch need not be up to date with `main` before it merges. The
ruleset does not require GitHub's merge queue (OPS-22), for which the workflows are ready. Pull
requests need no approving review: the four-eyes review is QA's, per release, signed before the
tag. The list is in [docs/testing.md](testing.md); the
policy, QA's review and the open gaps are in
[TF-18 §6](regulatory/TF-18-change-configuration-management.md). `build.yml` checks the
Terraform (`fmt`, `validate`) on pull requests and deploys from `main`. Every suppressed
advisory is recorded in [SECURITY-AUDIT-ALLOWLIST.md](../SECURITY-AUDIT-ALLOWLIST.md).

## Summary

The application layer applies project-scoped access consistently (no cross-project IDOR
found) and refuses every change to a reader (a member with read-only access to a project). It
keeps a durable append-only audit trail, needs a signed-in user for reference data, throttles
sign-ups and logins, and bounds input sizes, decompression and paths. It refuses a control
character in what a request looks up, and refuses to start on weak or shared secrets or with
the request audit log switched off. S-5 (audit durability), S-6 (required checks) and S-7
(dependency pinning) are closed. The open items are deployment-level: S-1, S-2, S-3 and S-8
are written in Terraform and wait for the first deployment and its evidence; S-4 is open. See
[TF-13 §3](regulatory/TF-13-cybersecurity.md).
