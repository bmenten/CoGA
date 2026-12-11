variable "project_id" {
  description = "GCP project ID that hosts the CoGA deployment."
  type        = string
}

variable "region" {
  description = "Primary region for Cloud Run, Cloud SQL, ClickHouse, and buckets. Keep in the EU for IVDR data residency."
  type        = string
  default     = "europe-west1"
}

variable "zone" {
  description = "Zone for the ClickHouse Compute Engine instance and its data disk."
  type        = string
  default     = "europe-west1-b"
}

variable "backend_image" {
  description = "Full backend container image URL, by digest so the revision runs exactly the image that was built: e.g. europe-west1-docker.pkg.dev/<project>/<repo>/coga-backend@sha256:<digest>. build.yml passes the digest its build pushed."
  type        = string
}

variable "frontend_image" {
  description = "Full frontend container image URL, by digest: e.g. europe-west1-docker.pkg.dev/<project>/<repo>/coga-frontend@sha256:<digest>. build.yml passes the digest its build pushed."
  type        = string
}

variable "app_domain" {
  description = "Public domain served by the external HTTPS load balancer. A managed TLS cert is provisioned for it; point an A record at the LB IP output."
  type        = string
  default     = "coga.cmgg.be"
}

# ---------------------------------------------------------------------------
# Encryption (CMEK) — mandatory (organization policy), always on
# ---------------------------------------------------------------------------

variable "cmek_key_self_link" {
  description = "Resource id of the KMS crypto key used for CMEK on Cloud SQL, Compute disks, and GCS buckets, in the form projects/<p>/locations/<region>/keyRings/<ring>/cryptoKeys/<key>. Must live in the same region as the resources it protects. Encryption is mandatory, so this is required. The key is created/managed and granted to the Google service agents in the central infra repo (terraform/main-repo-reference/)."
  type        = string

  validation {
    condition     = can(regex("^projects/[^/]+/locations/[^/]+/keyRings/[^/]+/cryptoKeys/[^/]+$", var.cmek_key_self_link))
    error_message = "cmek_key_self_link must be a fully-qualified crypto key id: projects/<p>/locations/<loc>/keyRings/<ring>/cryptoKeys/<key>."
  }
}

# ---------------------------------------------------------------------------
# Runtime service accounts (created + IAM-granted in the central infra repo)
# ---------------------------------------------------------------------------

variable "backend_service_account_email" {
  description = "Email of the backend Cloud Run runtime service account. Created and IAM-granted in the central infra repo. Empty = derive the default name coga-backend-run@<project>.iam.gserviceaccount.com."
  type        = string
  default     = ""
}

variable "import_worker_service_account_email" {
  description = "Email of the service account the import-worker Cloud Run worker pool runs as. Its own account, so the API's account holds no more than the API needs. Created and IAM-granted (roles/cloudsql.client, roles/logging.logWriter) in the central infra repo. Empty = derive the default name coga-import-worker@<project>.iam.gserviceaccount.com."
  type        = string
  default     = ""
}

variable "frontend_service_account_email" {
  description = "Email of the frontend Cloud Run runtime service account. Created and IAM-granted in the central infra repo. Empty = derive the default name coga-frontend-run@<project>.iam.gserviceaccount.com."
  type        = string
  default     = ""
}

variable "clickhouse_vm_service_account_email" {
  description = "Email of the ClickHouse VM service account. Created and IAM-granted in the central infra repo. Empty = derive the default name coga-clickhouse-vm@<project>.iam.gserviceaccount.com."
  type        = string
  default     = ""
}

variable "db_migrate_service_account_email" {
  description = "Email of the service account the db-migrate Cloud Run job runs as (used only with db_runtime_role = \"coga_app\"). Its own account, so the API's account never holds the Postgres owner's password. Created and IAM-granted (roles/cloudsql.client) in the central infra repo. Empty = derive the default name coga-db-migrate@<project>.iam.gserviceaccount.com."
  type        = string
  default     = ""
}

# ---------------------------------------------------------------------------
# Database sizing
# ---------------------------------------------------------------------------

variable "db_tier" {
  description = "Cloud SQL machine tier. db-custom-1-3840 (1 vCPU / 3.75GB) is a small-but-real default; scale up for production load."
  type        = string
  default     = "db-custom-1-3840"
}

variable "db_availability_type" {
  description = "Cloud SQL availability: ZONAL (single zone, cheaper) or REGIONAL (HA failover). Defaults to REGIONAL for production reliability."
  type        = string
  default     = "REGIONAL"

  validation {
    condition     = contains(["ZONAL", "REGIONAL"], var.db_availability_type)
    error_message = "db_availability_type must be ZONAL or REGIONAL."
  }
}

variable "db_max_connections" {
  description = "PostgreSQL max_connections flag for Cloud SQL (>= 250 recommended for multi-replica Cloud Run + import workers)."
  type        = number
  default     = 250

  validation {
    condition     = var.db_max_connections >= 100 && floor(var.db_max_connections) == var.db_max_connections
    error_message = "db_max_connections must be a whole number >= 100."
  }
}

variable "db_backup_retained_count" {
  description = "Number of automated Cloud SQL backups to retain."
  type        = number
  default     = 30
}

# ---------------------------------------------------------------------------
# ClickHouse VM
# ---------------------------------------------------------------------------

variable "clickhouse_machine_type" {
  description = "Compute Engine machine type for the self-hosted ClickHouse VM. e2-standard-16 (16 vCPU / 64GB) is sized for 1,000+ whole genomes."
  type        = string
  default     = "e2-standard-16"
}

variable "clickhouse_data_disk_gb" {
  description = "Size (GB) of the dedicated, snapshot-backed ClickHouse data disk (1000 GB sized for 1,000+ whole genomes)."
  type        = number
  default     = 1000
}

variable "clickhouse_image" {
  description = "ClickHouse server container image, digest-pinned to match the local stack (tag kept for readability). Bump the digest alongside the tag."
  type        = string
  default     = "clickhouse/clickhouse-server:26.8@sha256:d426d2f612e1e189c90f9a3f8dcd85a03c6851273833817a296bb327e63aa7a7"
}

variable "clickhouse_restrict_egress" {
  description = "Limit the ClickHouse VM's outbound traffic to Google APIs (private.googleapis.com) and block everything else (egress.tf). Needs the ClickHouse image mirrored into Artifact Registry (clickhouse_image on a *-docker.pkg.dev host), the Cloud DNS API enabled, and the VM's service account allowed to read the registry. false = outbound through Cloud NAT, as today."
  type        = bool
  default     = false
}

variable "clickhouse_snapshot_retention_days" {
  description = "Days to retain daily ClickHouse data-disk snapshots."
  type        = number
  default     = 14
}

# ---------------------------------------------------------------------------
# Cloud Run sizing
# ---------------------------------------------------------------------------

variable "backend_cpu" {
  description = "CPU limit for the backend Cloud Run service."
  type        = string
  default     = "2"
}

variable "backend_memory" {
  description = "Memory limit for the backend Cloud Run service. Reference bootstrap (dbNSFP/HPO) and ClickHouse client buffers want headroom."
  type        = string
  default     = "2Gi"
}

variable "backend_max_instances" {
  description = "Max backend instances. Job workers use FOR UPDATE SKIP LOCKED, so multiple instances are safe."
  type        = number
  default     = 4
}

variable "backend_max_instance_request_concurrency" {
  description = "Max concurrent HTTP requests per backend Cloud Run instance (bounds per-replica memory and event-loop contention)."
  type        = number
  default     = 16

  validation {
    condition     = var.backend_max_instance_request_concurrency >= 1 && var.backend_max_instance_request_concurrency <= 80
    error_message = "backend_max_instance_request_concurrency must be between 1 and 80."
  }
}

variable "backend_request_timeout_seconds" {
  description = "Request timeout (seconds) for the backend Cloud Run service and HTTPS load balancer."
  type        = number
  default     = 300

  validation {
    condition     = var.backend_request_timeout_seconds >= 60 && var.backend_request_timeout_seconds <= 3600
    error_message = "backend_request_timeout_seconds must be between 60 and 3600."
  }
}

variable "import_worker_instances" {
  description = "Instances of the import-worker pool, each one process on its own CPUs importing FAMILY_IMPORT_WORKER_COUNT families at a time. The pool does not scale on load (manual scaling): raise it for a backfill of many families, and lower it to 0 to hold every import (the jobs wait, queued). Jobs are claimed with FOR UPDATE SKIP LOCKED, so any number is safe."
  type        = number
  default     = 1

  validation {
    condition     = var.import_worker_instances >= 0 && floor(var.import_worker_instances) == var.import_worker_instances
    error_message = "import_worker_instances must be a whole number, 0 or more."
  }
}

variable "import_worker_concurrency" {
  description = "FAMILY_IMPORT_WORKER_COUNT of each import-worker instance: the imports it runs at once. A Python process uses one core however many it runs (docs/application-scheme.md, \"Performance\"), so more instances beat more concurrency; each import needs its memory (see import_worker_memory)."
  type        = number
  default     = 1

  validation {
    condition     = var.import_worker_concurrency >= 1 && var.import_worker_concurrency <= 8 && floor(var.import_worker_concurrency) == var.import_worker_concurrency
    error_message = "import_worker_concurrency must be a whole number from 1 to 8 (the process refuses 0)."
  }
}

variable "import_worker_cpu" {
  description = "CPU limit of an import-worker instance. Cloud Run worker pools always allocate CPU."
  type        = string
  default     = "2"
}

variable "import_worker_memory" {
  description = "Memory limit of an import-worker instance (handles streaming VEP joins, SV/TRGT parsing, and ClickHouse batches; see docs/deployment-gcp.md, section 11)."
  type        = string
  default     = "8Gi"
}

variable "frontend_max_instances" {
  description = "Max frontend instances."
  type        = number
  default     = 5
}

# ---------------------------------------------------------------------------
# Identity provider (Azure AD / Entra) — optional, wired into the backend env
# ---------------------------------------------------------------------------

variable "azure_ad_tenant_id" {
  description = "Directory (tenant) ID of the organisation, a GUID, for Microsoft sign-in (docs/deployment-gcp.md §12.11). Set together with azure_ad_client_id, or leave both empty for the password sign-in."
  type        = string
  default     = ""

  validation {
    condition     = var.azure_ad_tenant_id == "" || can(regex("^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$", var.azure_ad_tenant_id))
    error_message = "azure_ad_tenant_id must be the directory (tenant) ID, a GUID; 'common', 'organizations' and a domain name are refused."
  }
}

variable "azure_ad_client_id" {
  description = "Application (client) ID of CoGA's app registration, a GUID (Microsoft sign-in)."
  type        = string
  default     = ""

  validation {
    condition     = var.azure_ad_client_id == "" || can(regex("^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$", var.azure_ad_client_id))
    error_message = "azure_ad_client_id must be the application (client) ID of CoGA's app registration, a GUID."
  }
}

variable "azure_ad_api_scope" {
  description = "CoGA's API scope as the app registration exposes it. Empty: api://<azure_ad_client_id>/access_as_user."
  type        = string
  default     = ""

  validation {
    condition     = var.azure_ad_api_scope == "" || can(regex("^(api|https)://[^\\s/]+(/[^\\s/]+)*/[A-Za-z0-9_-][A-Za-z0-9._-]*$", var.azure_ad_api_scope))
    error_message = "azure_ad_api_scope must be the application ID URI followed by the scope's name, such as api://<client id>/access_as_user."
  }
}

variable "azure_admin_override" {
  description = "Emergency (break-glass) sign-in: true lets the emergency administrator (the coga-admin account) sign in with its password at /login/emergency beside Microsoft sign-in, every use logged and flagged in the audit. Keep false; switch on only for an emergency, as a change-controlled deploy (docs/deployment-gcp.md §12.11)."
  type        = bool
  default     = false
}

# ---------------------------------------------------------------------------
# Cloud Armor (WAF / edge protection)
# ---------------------------------------------------------------------------

variable "enable_cloud_armor" {
  description = "Attach a Cloud Armor security policy (adaptive L7 DDoS, per-IP rate limiting, OWASP CRS WAF) to the load balancer's backend services."
  type        = bool
  default     = true
}

variable "cloud_armor_waf_enforce" {
  description = "Enforce the OWASP CRS WAF rules. false = preview/log-only (recommended until tuned against the genomics API's traffic, to avoid false-positive blocks); true = block matches with 403."
  type        = bool
  default     = false
}

variable "cloud_armor_rate_limit_per_minute" {
  description = "Per-client-IP request budget per minute before throttling (429). Tune to expected peak interactive use."
  type        = number
  default     = 600
}

variable "allowed_ingress_cidrs" {
  description = "Source IP ranges (CIDR) allowed to reach the app through the load balancer — e.g. UGent / UZ Gent public ranges and institutional VPN egress. When non-empty, Cloud Armor denies every other source at the edge (highest-priority rule), so the app is only reachable on-network. Empty = no IP restriction (open to the internet; app authentication still applies). Requires enable_cloud_armor = true."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for cidr in var.allowed_ingress_cidrs : can(cidrhost(cidr, 0))])
    error_message = "Every allowed_ingress_cidrs entry must be a CIDR range, such as 192.0.2.0/24."
  }
}

# ---------------------------------------------------------------------------
# Database privilege separation
# ---------------------------------------------------------------------------

variable "db_runtime_role" {
  description = "Postgres login the API runs as. \"owner\" = the table owner (coga_admin), which also applies the schema on startup: the single-login mode every deployment starts in. \"coga_app\" = the restricted runtime role, which cannot run DDL or change the append-only audit tables (TF-09b REQ-TRACE-008). The db-migrate Cloud Run job (migrate.tf) then applies the schema as the owner before each backend rollout, after an on-demand backup of the database, and enables coga_app's login from the coga-postgres-app-password secret, and the API does not receive the owner's password. Needs a version in that secret and the db-migrate service account: docs/db-runtime-role-runbook.md, \"Google Cloud\"."
  type        = string
  default     = "owner"

  validation {
    condition     = contains(["owner", "coga_app"], var.db_runtime_role)
    error_message = "db_runtime_role must be \"owner\" or \"coga_app\"."
  }
}

variable "run_db_schema_migrations_on_startup" {
  description = "Whether the API applies Postgres schema DDL + admin seed on startup, when it runs as the owner (db_runtime_role = \"owner\"). false = something else runs 'python -m app.db_migrate' as the owner before each rollout, after taking a backup (the apply takes none in this mode), and the API refuses to start unless the database is at its own schema revision. Ignored with db_runtime_role = \"coga_app\": that role cannot run DDL, so the db-migrate job always does it (migrate.tf)."
  type        = bool
  default     = true
}

variable "forwarded_allow_ips" {
  description = "Peers uvicorn trusts X-Forwarded-For from (FORWARDED_ALLOW_IPS). Cloud Run terminates the connection at Google's managed front end, so the immediate peer is a Google-internal IP that varies and the container gets no direct external ingress, so '*' is the standard value there. With '*' uvicorn would take the left-most X-Forwarded-For entry, which a client sets itself; the backend therefore re-derives the client from the right using trusted_proxy_hops, and uvicorn is only relied on for the scheme."
  type        = string
  default     = "*"
}

variable "trusted_proxy_hops" {
  description = "Proxies in front of the backend that each append to X-Forwarded-For (TRUSTED_PROXY_HOPS). The external Application Load Balancer appends '<client-ip>,<lb-ip>', so the client is 2 entries from the right. The audit log remoteIp and the signup/login throttles use it. After the first deploy, check that your own request's remoteIp is your public address; adjust if another proxy is added in front."
  type        = number
  default     = 2

  validation {
    condition     = var.trusted_proxy_hops >= 0 && var.trusted_proxy_hops <= 5
    error_message = "trusted_proxy_hops must be between 0 and 5."
  }
}

# ---------------------------------------------------------------------------
# Monitoring and alerting (monitoring.tf, docs/monitoring.md)
# ---------------------------------------------------------------------------

variable "metrics_collection_enabled" {
  description = "Run the metrics collector beside the backend: it scrapes GET /metrics with the metrics token and writes to Managed Service for Prometheus, which the alert policies read. Needs a version in the coga-metrics-token secret (docs/deployment-gcp.md 5.5). Off, the backend gets no METRICS_TOKEN and its /metrics endpoint is off; the uptime check still runs."
  type        = bool
  default     = true
}

variable "metrics_collector_image" {
  description = "The Google-Built OpenTelemetry Collector, pinned by digest (the tag is for reading). Updated by hand, like the ClickHouse image."
  type        = string
  default     = "us-docker.pkg.dev/cloud-ops-agents-artifacts/google-cloud-opentelemetry-collector/otelcol-google:0.166.0@sha256:0636f9e9b777de1ac52107ee3d527ba01ac58667b609638cccaa80d7e9c916f8"

  validation {
    condition     = can(regex("@sha256:[0-9a-f]{64}$", var.metrics_collector_image))
    error_message = "metrics_collector_image must be pinned by digest (…@sha256:<64 hex>)."
  }
}

variable "metrics_collector_cpu" {
  description = "CPU limit for the collector sidecar. The backend's CPU is always allocated, and Cloud Run allows a fraction of a vCPU only with request-based billing, so this stays at a whole vCPU."
  type        = string
  default     = "1"
}

variable "metrics_collector_memory" {
  description = "Memory limit for the collector sidecar."
  type        = string
  default     = "512Mi"
}

variable "alert_notification_emails" {
  description = "Email addresses the alert policies notify. Empty, incidents open in Cloud Monitoring but nobody is told (Terraform warns)."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for email in var.alert_notification_emails : can(regex("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", email))])
    error_message = "Every alert_notification_emails entry must be an email address."
  }
}

variable "uptime_check_enabled" {
  description = "Check https://<app_domain>/api/health from Google's uptime checkers every minute, and alert when it fails. The checkers come from Google's own address ranges: with allowed_ingress_cidrs set, Cloud Armor denies them unless those ranges are allowed (gcloud monitoring uptime list-ips), so turn this off or allow them (Terraform warns)."
  type        = bool
  default     = true
}

# ---------------------------------------------------------------------------
# Labels
# ---------------------------------------------------------------------------

variable "labels" {
  description = "Labels applied to created resources."
  type        = map(string)
  default = {
    app        = "coga"
    managed-by = "terraform"
  }
}
