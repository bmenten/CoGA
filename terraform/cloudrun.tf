# ==========================================
# STATELESS SERVICES (CLOUD RUN)
# ==========================================
#
# Both services accept traffic only from the external HTTPS load balancer
# (loadbalancer.tf): the LB routes /api/* -> backend and everything else ->
# frontend. Same-origin, so no CORS hop and the backend is never publicly
# reachable on its run.app URL.

locals {
  # Where the import bucket's imports/ folder is mounted, read-only (the imports volume below):
  # the folder package import reads, and the watched import folder, which holds a folder per
  # project (<project>/<package>). The backend reads it like any local folder; it never reads
  # the bucket by its gs:// URI.
  import_mount_path = "/data/imports"

  # Every container that runs the backend image gets these: the API below and the db-migrate
  # job (migrate.tf). Production mode, and the cross-origin settings that mode requires: the
  # app is same-origin behind the load balancer, so its own origin and no origin pattern.
  # Outside development the backend's settings refuse the default ones, which admit
  # localhost, so a container given APP_ENV without the other two cannot start.
  backend_production_env = {
    APP_ENV           = "production"
    CORS_ORIGINS      = jsonencode(["https://${var.app_domain}"])
    CORS_ORIGIN_REGEX = ""
  }

  # What the API and the import worker (import-worker.tf) both read: the backend image's
  # settings for the folders the packages lie in, Postgres, ClickHouse and the admin bootstrap
  # user. The import worker is a process of the same image and loads the same settings, which in
  # production refuse the placeholder ones.
  backend_runtime_env = {
    # The folder package import may read, and the watched import folder: the mounted imports/
    # folder of the import bucket.
    FAMILY_IMPORT_ROOTS       = local.import_mount_path
    FAMILY_IMPORT_WATCH_ROOTS = local.import_mount_path

    # Postgres. DB privilege separation, var.db_runtime_role. "owner" (default): the app
    # connects as the table owner and applies the schema on startup. "coga_app": it connects as
    # the restricted role, never runs DDL, and the db-migrate job applies the schema first
    # (migrate.tf). See docs/db-runtime-role-runbook.md (change-controlled). The import worker
    # never migrates: it checks the schema revision at its start.
    POSTGRES_HOST                             = google_sql_database_instance.postgres.private_ip_address
    POSTGRES_PORT                             = "5432"
    POSTGRES_DB                               = google_sql_database.coga.name
    POSTGRES_USER                             = local.app_db_user
    POSTGRES_RUN_SCHEMA_MIGRATIONS_ON_STARTUP = tostring(local.app_runs_migrations)
    POSTGRES_SSLMODE                          = "require"
    # Connect via the Cloud SQL Python Connector: mTLS + full server-identity verification
    # (verify-full grade) over private IP, with automatic cert rotation. Supersedes
    # POSTGRES_HOST/SSLMODE above. Uses the runtime account's roles/cloudsql.client and the
    # Cloud SQL Admin API.
    POSTGRES_USE_CLOUD_SQL_CONNECTOR  = "true"
    POSTGRES_INSTANCE_CONNECTION_NAME = google_sql_database_instance.postgres.connection_name
    CLOUD_SQL_IP_TYPE                 = "PRIVATE"

    # ClickHouse over TLS, connected by IP and verified against the certificate's DNS SAN with
    # the private CA (public material).
    CLICKHOUSE_HOST             = google_compute_address.clickhouse.address
    CLICKHOUSE_HTTP_PORT        = "8443"
    CLICKHOUSE_DATABASE         = "coga"
    CLICKHOUSE_USER             = "clickhouse_admin"
    CLICKHOUSE_SECURE           = "true"
    CLICKHOUSE_VERIFY           = "true"
    CLICKHOUSE_SERVER_HOST_NAME = local.clickhouse_tls_dns
    CLICKHOUSE_CA_CERT          = tls_self_signed_cert.ca.cert_pem

    ADMIN_USERNAME = "coga-admin"
    ADMIN_EMAIL    = "admin@${var.app_domain}"
  }

  # The settings read from Secret Manager, each as the secret_ids key holding it (secrets.tf).
  # The same set for the API and the import worker; the access grants follow it.
  backend_runtime_secrets = {
    POSTGRES_PASSWORD            = local.app_db_password_secret
    CLICKHOUSE_PASSWORD          = "clickhouse_password"
    SECRET_KEY                   = "secret_key"
    INTEGRITY_ANCHOR_SIGNING_KEY = "integrity_anchor"
    ADMIN_PASSWORD               = "admin_password"
  }
}

# ---- Backend API ----------------------------------------------------------

resource "google_cloud_run_v2_service" "backend" {
  name     = "${local.name_prefix}-backend"
  location = var.region
  ingress  = "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"

  template {
    service_account = local.backend_sa_email

    # GCS volume mounts require the 2nd-gen execution environment.
    execution_environment            = "EXECUTION_ENVIRONMENT_GEN2"
    max_instance_request_concurrency = var.backend_max_instance_request_concurrency
    timeout                          = "${var.backend_request_timeout_seconds}s"

    scaling {
      # min 1 keeps the in-process workers (gene-refresh, family-import, audit,
      # ui-event) alive; job claims use FOR UPDATE SKIP LOCKED so >1 is safe.
      min_instance_count = 1
      max_instance_count = var.backend_max_instances
    }

    vpc_access {
      connector = google_vpc_access_connector.connector.id
      # Private ranges (Cloud SQL + ClickHouse) via the connector; public
      # reference APIs (HGNC/Ensembl/NCBI/ClinGen/dbNSFP/HPO) egress directly.
      egress = "PRIVATE_RANGES_ONLY"
    }

    containers {
      # Named, because the revision also runs the metrics collector (monitoring.tf).
      name  = "backend"
      image = var.backend_image

      ports {
        container_port = local.backend_port
      }

      resources {
        limits = {
          cpu    = var.backend_cpu
          memory = var.backend_memory
        }
        # Always-allocated CPU so background workers run between requests.
        cpu_idle          = false
        startup_cpu_boost = true
      }

      # Reference data (dbNSFP/HPO/clinical CNVs) persisted in a bucket so it
      # survives cold starts instead of re-downloading into ephemeral memory.
      volume_mounts {
        name       = "refdata"
        mount_path = "/data/ref-data"
      }
      # The import packages, read where they lie (the imports volume below).
      volume_mounts {
        name       = "imports"
        mount_path = local.import_mount_path
      }

      startup_probe {
        http_get {
          path = "/api/health"
          port = local.backend_port
        }
        initial_delay_seconds = 10
        timeout_seconds       = 5
        period_seconds        = 10
        # Boot runs schema init + seeds (+ optional reference bootstrap): allow
        # generous headroom (~5 min) before the revision is marked failed.
        failure_threshold = 30
      }

      liveness_probe {
        http_get {
          path = "/api/health"
          port = local.backend_port
        }
        initial_delay_seconds = 30
        timeout_seconds       = 5
        period_seconds        = 30
        failure_threshold     = 3
      }

      # APP_ENV, CORS_ORIGINS and CORS_ORIGIN_REGEX, as the db-migrate job gets them.
      dynamic "env" {
        for_each = local.backend_production_env
        content {
          name  = env.key
          value = env.value
        }
      }
      env {
        name  = "ENABLE_HSTS"
        value = "true"
      }
      # uvicorn (started with --proxy-headers) only rewrites request.client.host
      # from X-Forwarded-For for peers listed here. Cloud Run terminates the
      # connection at Google's managed front end, so the immediate peer is a
      # Google-internal IP that varies; trusting "*" is safe because the container
      # never receives direct external ingress. Without this, the signup rate-limit
      # bucket collapses to one global bucket and audit remoteIp is a Google IP.
      env {
        name  = "FORWARDED_ALLOW_IPS"
        value = var.forwarded_allow_ips
      }
      # The client address is taken this many X-Forwarded-For entries from the right,
      # past the load balancer, rather than uvicorn's client-settable left-most.
      env {
        name  = "TRUSTED_PROXY_HOPS"
        value = tostring(var.trusted_proxy_hops)
      }

      # --- Shared with the import worker (local.backend_runtime_env, backend_runtime_secrets) ---
      # The folder package import may read and the watched import folder, Postgres and
      # ClickHouse (TLS, TF-13 S-2), the app secrets and the admin bootstrap user.
      dynamic "env" {
        for_each = local.backend_runtime_env
        content {
          name  = env.key
          value = env.value
        }
      }
      dynamic "env" {
        for_each = local.backend_runtime_secrets
        content {
          name = env.key
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.app[env.value].secret_id
              version = "latest"
            }
          }
        }
      }
      # The imports run in the import-worker pool (import-worker.tf), not in this service: the
      # jobs wait, queued, until a worker takes them, and this service's one core serves requests.
      env {
        name  = "FAMILY_IMPORT_WORKER_COUNT"
        value = "0"
      }

      # --- Web / auth (CORS_ORIGINS and CORS_ORIGIN_REGEX: local.backend_production_env) ---
      env {
        name  = "AZURE_TENANT_ID"
        value = var.azure_ad_tenant_id
      }
      env {
        name  = "AZURE_CLIENT_ID"
        value = var.azure_ad_client_id
      }
      env {
        name  = "AZURE_API_SCOPE"
        value = var.azure_ad_api_scope
      }
      env {
        name  = "AZURE_ADMIN_OVERRIDE"
        value = tostring(var.azure_admin_override)
      }
      # Turns GET /metrics on, for the collector below (monitoring.tf, docs/monitoring.md).
      dynamic "env" {
        for_each = var.metrics_collection_enabled ? [1] : []
        content {
          name = "METRICS_TOKEN"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.metrics_token.secret_id
              version = "latest"
            }
          }
        }
      }
    }

    # The metrics collector (monitoring.tf): it scrapes the backend's GET /metrics over the
    # instance's loopback with the metrics token, and writes to Managed Service for
    # Prometheus. It serves no traffic of its own. Its CPU is always allocated, like the
    # backend's, so it keeps scraping between requests.
    dynamic "containers" {
      for_each = var.metrics_collection_enabled ? [1] : []
      content {
        name  = "metrics-collector"
        image = var.metrics_collector_image
        args  = ["--config=env:OTELCOL_CONFIG"]

        resources {
          limits = {
            cpu    = var.metrics_collector_cpu
            memory = var.metrics_collector_memory
          }
          cpu_idle = false
        }

        env {
          name  = "OTELCOL_CONFIG"
          value = local.metrics_collector_config
        }
        env {
          name = "METRICS_TOKEN"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.metrics_token.secret_id
              version = "latest"
            }
          }
        }

        startup_probe {
          http_get {
            path = "/"
            port = local.metrics_collector_health_port
          }
          timeout_seconds   = 5
          period_seconds    = 10
          failure_threshold = 6
        }
        liveness_probe {
          http_get {
            path = "/"
            port = local.metrics_collector_health_port
          }
          timeout_seconds = 5
          period_seconds  = 30
        }
      }
    }

    # Read-only, like the image and compose treat reference data: it is loaded
    # into the bucket out of band. The HPO bootstrap downloads to a temporary directory
    # when this path is not writable.
    volumes {
      name = "refdata"
      gcs {
        bucket    = google_storage_bucket.refdata.name
        read_only = true
      }
    }
    # The import packages: the PHI bucket's imports/ folder alone (only-dir), read-only. The
    # pipelines, or the step that copies their output, write it out of band; CoGA writes
    # nothing into a package folder. Mounted with implicit directories (implicit-dirs), so a
    # folder made by `gcloud storage cp -r` lists without a placeholder object.
    volumes {
      name = "imports"
      gcs {
        bucket        = google_storage_bucket.phi.name
        read_only     = true
        mount_options = ["only-dir=imports", "implicit-dirs"]
      }
    }
  }

  depends_on = [
    google_secret_manager_secret_iam_member.backend,
    google_secret_manager_secret_iam_member.backend_metrics_token,
    # With the restricted DB role, a new image serves only after its schema is applied.
    terraform_data.db_migrate,
    # In owner mode a new image migrates at its first start: only after the backup (migrate.tf).
    terraform_data.pre_migration_backup,
  ]

  lifecycle {
    # The backend refuses to start on half a Microsoft sign-in configuration: say so
    # at plan time instead of after a deploy.
    precondition {
      condition     = (var.azure_ad_tenant_id == "") == (var.azure_ad_client_id == "")
      error_message = "Microsoft sign-in needs both azure_ad_tenant_id and azure_ad_client_id (or neither)."
    }
    precondition {
      condition     = var.azure_ad_tenant_id != "" || (var.azure_ad_api_scope == "" && !var.azure_admin_override)
      error_message = "azure_ad_api_scope and azure_admin_override need Microsoft sign-in (azure_ad_tenant_id, azure_ad_client_id)."
    }
  }
}

# ---- Frontend UI ----------------------------------------------------------

resource "google_cloud_run_v2_service" "frontend" {
  name     = "${local.name_prefix}-frontend"
  location = var.region
  ingress  = "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"

  template {
    service_account = local.frontend_sa_email

    scaling {
      # The frontend only serves static assets (no background workers), so it can
      # scale fully to zero when idle — the first request after a cold period pays a
      # ~1–2s cold start. The backend keeps min 1 because it runs in-process workers.
      min_instance_count = 0
      max_instance_count = var.frontend_max_instances
    }

    containers {
      image = var.frontend_image

      ports {
        container_port = 3000
      }

      resources {
        limits = {
          cpu    = "1"
          memory = "512Mi"
        }
        cpu_idle = true
      }

      # The load balancer ends TLS in front of this service as in front of the backend, so
      # the app page sends HSTS as the API does:
      # Strict-Transport-Security: max-age=63072000; includeSubDomains. The frontend server
      # reads the value as the backend reads its setting (frontend/securityHeaders.mjs).
      env {
        name  = "ENABLE_HSTS"
        value = "true"
      }
      # Where the frontend server's /api proxy sends a request (frontend/server.mjs). The load
      # balancer routes /api to the backend itself, so none reaches this service; without it
      # the proxy would aim at Compose's http://backend:8000 (SEC-23). The backend's ingress
      # admits the load balancer and internal traffic only, so this service, whose traffic
      # does not go through the VPC, would still be refused there.
      env {
        name  = "BACKEND_URL"
        value = google_cloud_run_v2_service.backend.uri
      }
    }
  }
}

# ---- Public invocation (LB is unauthenticated; ingress blocks direct .run.app) ----

resource "google_cloud_run_v2_service_iam_member" "backend_invoker" {
  name     = google_cloud_run_v2_service.backend.name
  location = google_cloud_run_v2_service.backend.location
  role     = "roles/run.invoker"
  member   = "allUsers"
}

resource "google_cloud_run_v2_service_iam_member" "frontend_invoker" {
  name     = google_cloud_run_v2_service.frontend.name
  location = google_cloud_run_v2_service.frontend.location
  role     = "roles/run.invoker"
  member   = "allUsers"
}
