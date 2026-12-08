# ==========================================
# IMPORT WORKER (CLOUD RUN WORKER POOL)
# ==========================================
#
# The package imports, the import watcher, the variant-carrier summary and the ancestry PCA run
# in processes of their own (backend/app/import_worker.py), as the `import-worker` service of
# docker-compose.yml does; the API on Cloud Run runs none (FAMILY_IMPORT_WORKER_COUNT=0,
# cloudrun.tf). An import's CPU work then neither holds up the API's requests nor shares one
# core with the API's event loop.
#
# A worker pool, not a service or a job: the process polls Postgres for queued jobs and
# serves nothing, so it needs no port, no ingress, no health endpoint and no invoker (a
# service would need all four, and would be scaled on requests it never receives), and it
# runs for as long as it is deployed (a job ends, and would have to be started for every
# import). A worker pool is billed per instance-time and always has its CPU allocated,
# so the process works between requests there are none of. It scales manually: the number of
# instances is var.import_worker_instances. The queue is in Postgres, and each instance
# claims jobs with FOR UPDATE SKIP LOCKED, so any number of instances is safe.
#
# The same image, network and settings as the API's, from the same locals, so the process loads
# the same configuration. What it does not get: the reference-data bucket, the metrics token,
# the Microsoft sign-in settings, and ingress. Its own service account holds the Cloud SQL
# client role, log writing, the secrets named in secrets.tf and read access to the imports/
# folder (storage.tf), nothing else.
#
# The pool stops an instance with SIGTERM. An import that is running stops where it is, and its
# job is taken over, or ended as interrupted, once its heartbeat is stale
# (docs/data-import.md, "The import job").

resource "google_cloud_run_v2_worker_pool" "import_worker" {
  name     = "${local.name_prefix}-import-worker"
  location = var.region

  scaling {
    scaling_mode          = "MANUAL"
    manual_instance_count = var.import_worker_instances
  }

  template {
    service_account = local.import_worker_sa_email

    vpc_access {
      connector = google_vpc_access_connector.connector.id
      # As the API: private ranges (Cloud SQL + ClickHouse) via the connector; the public
      # reference APIs the watcher and the knowledgebase loads reach egress directly.
      egress = "PRIVATE_RANGES_ONLY"
    }

    containers {
      name    = "import-worker"
      image   = var.backend_image
      command = ["python", "-m", "app.import_worker"]

      resources {
        limits = {
          cpu    = var.import_worker_cpu
          memory = var.import_worker_memory
        }
      }

      volume_mounts {
        name       = "imports"
        mount_path = local.import_mount_path
      }

      # APP_ENV, CORS_ORIGINS and CORS_ORIGIN_REGEX: the settings in production mode refuse the
      # default cross-origin ones, as for every container of the backend image.
      dynamic "env" {
        for_each = local.backend_production_env
        content {
          name  = env.key
          value = env.value
        }
      }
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
      env {
        name  = "FAMILY_IMPORT_WORKER_COUNT"
        value = tostring(var.import_worker_concurrency)
      }
    }

    # The import packages, as in the API: the PHI bucket's imports/ folder alone, read-only.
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
    google_secret_manager_secret_iam_member.import_worker,
    google_storage_bucket_iam_member.import_worker_phi_reader,
    # The worker only checks the Postgres schema revision and never migrates: it starts after
    # the migration job (restricted role) and after the API, which migrates in owner mode.
    terraform_data.db_migrate,
    google_cloud_run_v2_service.backend,
  ]
}
