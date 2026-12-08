# ==========================================
# SECRET MANAGER
# ==========================================
#
# Terraform creates the secret *containers* only. The secret *values* (versions)
# are added out-of-band so plaintext never flows through Terraform variables for the
# app secrets:
#
#   printf '%s' "$SECRET_KEY"   | gcloud secrets versions add coga-secret-key            --data-file=- --project <p>
#   printf '%s' "$ANCHOR_KEY"   | gcloud secrets versions add coga-integrity-anchor-key  --data-file=- --project <p>
#   printf '%s' "$ADMIN_PW"     | gcloud secrets versions add coga-admin-password        --data-file=- --project <p>
#   printf '%s' "$PG_PW"        | gcloud secrets versions add coga-postgres-password      --data-file=- --project <p>
#   printf '%s' "$CH_PW"        | gcloud secrets versions add coga-clickhouse-password    --data-file=- --project <p>
#   printf '%s' "$APP_PG_PW"    | gcloud secrets versions add coga-postgres-app-password  --data-file=- --project <p>
#
# Versions MUST exist before the full `terraform apply` (docs/deployment-gcp.md §5.5).
# Terraform reads coga-postgres-password itself, through the ephemeral resource below, when
# it plans or applies, and sets the Cloud SQL user's password from it. Cloud Run resolves
# each `latest` env-var secret when an instance starts, not at apply: an instance cannot
# start while a secret it reads has no version, and keeps the value it started with
# (rotation: §12.2). The ClickHouse VM fetches its password when it boots. coga_app's
# password (the last command above; printable ASCII) is needed only before switching to
# db_runtime_role = "coga_app": docs/db-runtime-role-runbook.md, "Google Cloud".

resource "google_secret_manager_secret" "app" {
  for_each  = local.secret_ids
  secret_id = each.value
  labels    = var.labels

  # Pin replication to the deployment region for data residency.
  replication {
    user_managed {
      replicas {
        location = var.region
      }
    }
  }
}

# The Cloud SQL user password is read from Secret Manager so there is a single
# source of truth shared with the backend's POSTGRES_PASSWORD env. It never enters the
# Terraform state or plan: this data source reads only which version is the latest, and
# the ephemeral resource reads that version's value for the user's write-only password
# (database.tf), keeping no copy.
data "google_secret_manager_secret_version" "postgres_password" {
  secret            = google_secret_manager_secret.app["postgres_password"].id
  fetch_secret_data = false
}

ephemeral "google_secret_manager_secret_version" "postgres_password" {
  secret  = google_secret_manager_secret.app["postgres_password"].id
  version = data.google_secret_manager_secret_version.postgres_password.version
}

# --- Access grants ----------------------------------------------------------
#
# RESOURCE-level grants on the secrets this config creates, so they stay here (they
# cannot escalate to project-level roles). The SAs are created in the central infra
# repo; we grant them by email.

# Backend reads every app secret it injects via secret_key_ref, and one Postgres password:
# the owner's, or with db_runtime_role = "coga_app" only coga_app's. The API then cannot
# fetch the owner's password with its own credentials either.
resource "google_secret_manager_secret_iam_member" "backend" {
  for_each  = setsubtract(keys(local.secret_ids), [local.restricted_db_role ? "postgres_password" : "postgres_app_password"])
  secret_id = google_secret_manager_secret.app[each.key].id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${local.backend_sa_email}"
}

# The import worker reads the secrets the API injects through the same settings
# (local.backend_runtime_secrets), and no other: not the metrics token, and with
# db_runtime_role = "coga_app" not the owner's Postgres password.
resource "google_secret_manager_secret_iam_member" "import_worker" {
  for_each  = toset(values(local.backend_runtime_secrets))
  secret_id = google_secret_manager_secret.app[each.key].id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${local.import_worker_sa_email}"
}

# The ClickHouse VM reads only its own password at boot.
resource "google_secret_manager_secret_iam_member" "clickhouse_vm" {
  secret_id = google_secret_manager_secret.app["clickhouse_password"].id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${local.clickhouse_vm_sa_email}"
}
