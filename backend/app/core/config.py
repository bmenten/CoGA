from pathlib import Path
import base64
import binascii
import ipaddress
import json
import re
from urllib.parse import urlsplit
from typing import Annotated, NamedTuple
from pydantic import Field
from pydantic import field_validator
from pydantic import model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy.engine import URL

# Every application router is mounted under this prefix (see ``app/main.py``). Kept here
# as the single source of truth so request-scoped consumers (e.g. the audit-entity
# derivation in request_logging) can strip it without re-hardcoding the path.
API_PATH_PREFIX = "/api"

# The HTTP methods that only read; a request with any other method changes something. The
# access checks (services/access_control.py) and the Postgres session a request is given
# (core/postgres.py) both go by it.
READING_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

# The shortest retention terms of the request audit and the UI-event log, in months
# (docs/security-posture.md, "Retention"). A shorter term is refused at start. Both keep the month
# being written and the one before it, which the event writers may still write, out of the
# retention command's reach; the request audit also spans a year of the laboratory's audit cycle.
AUDIT_LOG_RETENTION_FLOOR_MONTHS = 12
UI_EVENT_RETENTION_FLOOR_MONTHS = 3

# The repository's VERSION file, the single source of truth for the version (TF-18 §2): the
# directory above `backend/` in a checkout, and `/VERSION` in the image, which copies it there
# so the dev stack's bind mount of `backend/` over `/app` cannot hide it.
_VERSION_FILE = Path(__file__).resolve().parents[3] / "VERSION"
# The version of a build that could not establish one: never blank, and never a real release.
_UNKNOWN_APP_VERSION = "0.0.0+unknown"
# The SemVer pre-release identifier that marks a build that is not a release (TF-18 §2). Only
# a release build stamps VERSION as it is (scripts/build-version.sh --release); every other
# build reports VERSION with this identifier added, so it is never mistaken for a release.
# scripts/check-release-version.sh refuses a VERSION that carries it.
_DEVELOPMENT_IDENTIFIER = "dev"

_DEVELOPMENT_ENVIRONMENTS = {"dev", "development", "local", "test"}
_INSECURE_SECRET_VALUES = {"secret", "change-me"}
_INSECURE_PASSWORD_VALUES = {"admin", "change-me"}
# HS256 wants at least 256 bits of key material (RFC 7518 §3.2); a short or guessable
# SECRET_KEY lets anyone mint session tokens.
_MIN_SECRET_KEY_LENGTH = 32
# libpq/asyncpg SSL modes for the Postgres connection (TF-13 S-2).
_POSTGRES_SSLMODES = {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}
# Origins tried against CORS_ORIGIN_REGEX outside development: a loopback origin in each
# form a browser sends, and an arbitrary site. A deployment admits none of them.
_CORS_PROBE_ORIGINS = (
    "http://localhost",
    "https://localhost:3000",
    "http://app.localhost",
    "http://127.0.0.1:8000",
    "http://0.0.0.0:5173",
    "http://[::1]:3000",
    "https://unrelated-site.example",
)
# The commit a build was made from, as build.yml and ci/cloudbuild.backend.yaml stamp it
# (`git rev-parse --short=12 HEAD`); a full 40-character hash is accepted too.
_GIT_SHA_PATTERN = re.compile(r"[0-9a-f]{7,40}")
# A directory (tenant) ID and an application (client) ID, as the Azure portal shows them.
_GUID_PATTERN = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
# CoGA's API scope: the application ID URI the app registration exposes, then the scope's
# name (`api://<client id>/access_as_user`). The name is what a token's `scp` claim lists.
_AZURE_API_SCOPE_PATTERN = re.compile(r"(?:api|https)://[^\s/]+(?:/[^\s/]+)*/[A-Za-z0-9_-][A-Za-z0-9._-]*")
# The scope IT exposes on CoGA's app registration (docs/deployment-gcp.md), when
# AZURE_API_SCOPE names none.
AZURE_DEFAULT_SCOPE_NAME = "access_as_user"
# The algorithm of the tokens CoGA issues itself, the password sign-in's session and a QC
# report's link, signed with SECRET_KEY: fixed, not a setting, so no environment
# variable changes how they are signed or which algorithm a check accepts.
LOCAL_TOKEN_ALGORITHM = "HS256"
# The vendored HPO release, the startup's backup: the release of the committed
# data/ref-data/hpo/hp.obo (its `data-version:` header) and that file's SHA-256. A start on an
# empty database imports HPO's newest release, downloaded from its own versioned PURL
# (HPO_LATEST_RELEASE_API_URL and HPO_RELEASE_URL_TEMPLATE below, as the admin sync does), and
# records the release and SHA-256 of the file it imported. Only when that download fails, or
# HPO_DOWNLOAD_LATEST_ON_STARTUP is off, does it import an ontology file it finds, and then only
# if its SHA-256 is this one. With no file in place it fetches this release from its own PURL,
# which never floats, and uses the file only if its SHA-256 is this one. These two values are the
# pin, and the URL is built from the release. No setting overrides them: the backup release
# changes only through a reviewed code change, with the vendored file.
# data/ref-data/hpo/README.md says how, and test_hpo_download_pin.py fails until the file, the
# pin and that README agree.
HPO_PINNED_RELEASE = "hp/releases/2026-02-16"
HPO_PINNED_ONTOLOGY_SHA256 = "8d6c23798667d4506767ce643fc3c028f0d1c85e7e1d8810e491181a345d53cd"
HPO_PINNED_ONTOLOGY_URL = f"https://purl.obolibrary.org/obo/{HPO_PINNED_RELEASE}/hp.obo"
# Where the HPO admin page and a start on an empty database read which HPO release is the
# newest (the release check), and the URL a release's ontology file is downloaded from: its own
# versioned PURL, which never floats. Neither is a setting. A downloaded file is imported only if
# it states the release asked for, and its SHA-256 is kept with the terms; the admin
# sync also previews it and applies it with the SHA-256 the preview showed.
HPO_LATEST_RELEASE_API_URL = (
    "https://api.github.com/repos/obophenotype/human-phenotype-ontology/releases/latest"
)
HPO_RELEASE_URL_TEMPLATE = "https://purl.obolibrary.org/obo/hp/releases/{release}/hp.obo"


class CytobandBackup(NamedTuple):
    """One shipped cytoband file, the backup of UCSC's table for a UCSC genome."""

    file_name: str  # in data/ref-data/cytobands/
    sha256: str
    served_on: str  # the day the copy was taken from UCSC, as UCSC served it


# The cytoband backups: UCSC's cytoBandIdeo table for each human genome CoGA imports, as UCSC
# served it on the day named (hg38's last changed at UCSC in October 2022, hg19's in March
# 2020). Adding the assembly from UCSC, at a start or by an administrator, reads UCSC's table as
# published that day; only when UCSC cannot be reached, or serves no table, does it load this
# file instead, and only if its SHA-256 is the one here: another file is refused with a logged
# error. Without either, the genes cannot be loaded either, since both come in one import. No
# setting overrides the pins; they move with the files, in a reviewed change
# (data/ref-data/cytobands/README.md), and test_cytoband_backup.py fails until they agree.
CYTOBAND_BACKUP_FILES: dict[str, CytobandBackup] = {
    "hg38": CytobandBackup(
        "hg38.cytoBandIdeo.txt.gz",
        "c092fd7f0c1d0a3a543d1d826b3ae07a55bc9c8a9818580232ff9c8f13c60865",
        "2026-11-06",
    ),
    "hg19": CytobandBackup(
        "hg19.cytoBandIdeo.txt.gz",
        "ba056331d70e840f6874bf7211a6483e2e4ed01f9e3e36c4b9def6966f50ffd2",
        "2026-11-06",
    ),
}


class DgvPinnedRelease(NamedTuple):
    """One DGV release file as the reference loader downloads it."""

    release: str
    url: str
    sha256: str
    size_bytes: int


# The Database of Genomic Variants release the reference loader downloads for an assembly, per
# assembly: DGV's "variants" file of release 2025-12-01, DGV's newest, published 2025-12-18 (the
# release is in the file's name; the file states none of its own). Each was downloaded from
# DGV on 2026-11-04 and is pinned by its SHA-256 and size: a load reads the file only if both
# are these, and refuses another file with nothing written. No setting overrides a pin; a new
# DGV release moves it in a reviewed change (docs/data-import.md, "DGV"), and
# test_dgv_load_jobs.py checks the pins' form. An assembly with no pin has no automatic DGV
# load: its DGV is uploaded by hand, or loaded with scripts/import_dgv.py.
DGV_PINNED_RELEASES: dict[str, DgvPinnedRelease] = {
    "GRCh38": DgvPinnedRelease(
        release="2025-12-01",
        url="https://dgv.tcag.ca/dgv/docs/GRCh38_hg38_variants_2025-12-01.txt",
        sha256="bb22031500549a7abdb00dd96eb28a24891174ad52960bf555ec0df608d836e6",
        size_bytes=364191405,
    ),
    "GRCh37": DgvPinnedRelease(
        release="2025-12-01",
        url="https://dgv.tcag.ca/dgv/docs/GRCh37_hg19_variants_2025-12-01.txt",
        sha256="90027539a673aabee9eddf78a81ac3291418cb2bb3dd6fe213da583847dcdf5e",
        size_bytes=367419437,
    ),
}
# The STRchive release the repeat catalogue is built from: the shipped
# data/ref-data/STRchive-loci.json, whose thresholds are CoGA's repeat cut-offs as STRchive
# publishes them (the built-in repeat loci carry the same thresholds). The file states no
# release of its own, so its SHA-256 is its identity.
# Every start reads the STRchive file (TRGT_STRCHIVE_LOCI_PATH, else the repository's copy)
# only if its SHA-256 is this one, and refuses to start on any other file, or on none: no
# setting overrides it. The pin moves only with the file, in a reviewed change
# (docs/data-import.md, "The STRchive release"); test_strchive_release_pin.py fails until
# the file, the pin and that section agree.
STRCHIVE_PINNED_LOCI_SHA256 = "16301ecb00239f0e3c684913aefc2f48c6f5a7c2a481958aab4db55d282bca86"
# The upstream STRchive release that file is: byte-identical to the `STRchive-loci-v2.28.0.json`
# STRchive published with release v2.28.0 (2026-10-08), whose SHA-256 is the digest GitHub lists
# for that release asset. It moves with the pin.
STRCHIVE_PINNED_RELEASE = "v2.28.0"
# The Paraphase medical-regions catalogue: the shipped
# data/ref-data/paraphase-medical-regions.json, whose copy-number norms, status rules and
# allele rules drive Paraphase clinical status classification. The file states no release of
# its own, so its SHA-256 is its identity. Every start reads PARAPHASE_MEDICAL_REGIONS_PATH,
# else the repository's copy, only if its SHA-256 matches this pin, and refuses any other
# file or none; no setting overrides it.
PARAPHASE_PINNED_REGIONS_SHA256 = (
    "a1d0d4f0e70f332e78b0357984c5bf1ad07be09459736f0ad2b090ce802c43cd"
)
# The segmental-duplication file the startup loads: the shipped
# data/ref-data/clinical_cnv_syndromes_hg38_bundle/ClinGen_recurrent_CNV_V2.1-hg38.bed, ClinGen's
# V2.1 recurrent-CNV file for GRCh38, checked byte-identical with ClinGen's download on 2026-10-14
# (TF-08). While the assembly holds no segmental duplications, the startup reads the
# file REFERENCE_SEGMENTAL_DUPLICATIONS_PATH names (on Cloud Run the reference-data bucket's
# copy), else the repository's, and loads it only if its SHA-256 is this one: another file is
# refused with a logged error, and the start goes on without it. No setting overrides the pin;
# it moves only with the file, in a reviewed change (COGA-PROVENANCE.md beside the file), and
# test_reference_file_pins.py fails until the file, the pin and TF-08 agree. The clinical CNV
# knowledgebase build pins the same file for GRCh38 (CLINGEN_RECURRENT_CNV_SHA256 in
# scripts/clinical_cnv_knowledgebase.py).
SEGMENTAL_DUPLICATIONS_PINNED_SHA256 = "e6a7428f58b055e51a956941da85cdc984d9519ea7839c365c9b557ccc76a763"


def _read_version_file() -> str:
    """The VERSION file's version, or the unknown sentinel when it is missing or empty."""
    try:
        version = _VERSION_FILE.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return _UNKNOWN_APP_VERSION
    return version or _UNKNOWN_APP_VERSION


def _development_version(version: str) -> str:
    """``version`` as a build that is not a release reports it: with the SemVer pre-release
    identifier ``dev`` added, ``0.1.0`` → ``0.1.0-dev``, ``0.1.0-rc.1`` → ``0.1.0-rc.1.dev``.

    The rule of ``scripts/build-version.sh``, for an image built without APP_VERSION. Build
    metadata, which VERSION never carries, stays at the end.
    """
    release, plus, metadata = version.partition("+")
    separator = "." if "-" in release else "-"
    return f"{release}{separator}{_DEVELOPMENT_IDENTIFIER}{plus}{metadata}"


def _unstamped_app_version() -> str:
    """The version of a build that stamped no APP_VERSION: the VERSION file's, as a build that
    is not a release, since only a release build stamps one (TF-18 §2). The unknown sentinel
    when there is no VERSION file to read."""
    version = _read_version_file()
    if version == _UNKNOWN_APP_VERSION:
        return version
    return _development_version(version)


def _is_loopback_host(host: str | None) -> bool:
    """Does this host name the user's own machine (localhost, 127.0.0.0/8, ::1, 0.0.0.0)?"""
    if not host:
        return False
    name = host.strip("[]").lower()
    if name == "localhost" or name.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(name)
    except ValueError:
        return False
    return address.is_loopback or address.is_unspecified


def _cross_origin_exposures(origins: list[str], origin_regex: str) -> list[str]:
    """The CORS settings that let a loopback origin, or any origin, make credentialed
    requests: each described for the start-up error, or none."""
    exposures: list[str] = []
    for origin in origins:
        value = origin.strip()
        if value == "*" or _is_loopback_host(urlsplit(value).hostname):
            exposures.append(f"CORS_ORIGINS entry {value!r}")
    if origin_regex:
        pattern = re.compile(origin_regex)
        matched = [probe for probe in _CORS_PROBE_ORIGINS if pattern.fullmatch(probe)]
        if matched:
            exposures.append("CORS_ORIGIN_REGEX, which matches " + ", ".join(matched))
    return exposures


def _is_ed25519_seed(value: str) -> bool:
    """Is this the base64 of a 32-byte Ed25519 seed (INTEGRITY_ANCHOR_SIGNING_KEY)?"""
    try:
        return len(base64.b64decode(value.strip(), validate=True)) == 32
    except (binascii.Error, ValueError):
        return False


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    app_env: str = Field(default="production", alias="APP_ENV")
    # Build identity, injected at image-build time via the APP_VERSION/GIT_SHA
    # build-args. Only a release build stamps the release's version; every other build
    # stamps, or (without APP_VERSION) reports, the VERSION file's version marked as a
    # development build (0.1.0-dev), so a local build names the version it was built from
    # and is never taken for that release. Free-form strings with permissive
    # defaults so a missing/malformed value never crash-loops the clinical app; "unknown"
    # is recorded honestly (and frozen into every signed report's content hash).
    app_version: str = Field(default="", alias="APP_VERSION", validate_default=True)
    git_sha: str = Field(default="unknown", alias="GIT_SHA")
    # Emit HSTS only where TLS terminates in front of the app (never over plain HTTP),
    # so it is safe to leave off for the no-TLS local/compose stack.
    enable_hsts: bool = Field(default=False, alias="ENABLE_HSTS")
    secret_key: str = Field(default="change-me", alias="SECRET_KEY")
    # Ed25519 private signing key (base64 of the 32-byte seed) for integrity anchors —
    # MUST be distinct from SECRET_KEY (refused outside development/test) and stored
    # outside the DB. Unset ⇒ anchors are written 'unsigned' (a non-owner-only
    # checkpoint; see integrity_anchor_service.py).
    integrity_anchor_signing_key: str = Field(default="", alias="INTEGRITY_ANCHOR_SIGNING_KEY")
    # The bearer token a scraper sends to GET /metrics (services/operational_metrics.py).
    # Unset, the endpoint is off (404). Outside development it needs at least 32 characters
    # and must differ from SECRET_KEY and INTEGRITY_ANCHOR_SIGNING_KEY.
    metrics_token: str = Field(default="", alias="METRICS_TOKEN")
    # Session token lifetime. Kept short (2h) to bound the blast radius of a leaked
    # token, since tokens live in localStorage (no HttpOnly cookie); see
    # security-posture.md §1. Tunable per deployment.
    access_token_expire_minutes: int = Field(
        default=120, ge=1, alias="ACCESS_TOKEN_EXPIRE_MINUTES"
    )
    postgres_host: str = Field(default="localhost", alias="POSTGRES_HOST")
    postgres_port: int = Field(default=5432, alias="POSTGRES_PORT")
    postgres_db: str = Field(default="coga", alias="POSTGRES_DB")
    postgres_user: str = Field(default="coga", alias="POSTGRES_USER")
    postgres_password: str = Field(default="change-me", alias="POSTGRES_PASSWORD")
    # Whether the API applies the Postgres schema (DDL) + admin seed on startup.
    #   True  (default): the app boots as the table OWNER and self-migrates — the current
    #                    single-DSN deployment, unchanged.
    #   False: schema migrations are run out-of-band as the owner (``python -m
    #          backend.app.db_migrate``) and the app boots as the restricted runtime role
    #          ``coga_app``, which cannot run DDL. This is the switch that closes the owner bypass of the audit hash chains
    #          (see docs/db-runtime-role-runbook.md). The app then only checks at startup that
    #          the database is at its own schema revision, and refuses to start otherwise.
    postgres_run_schema_migrations_on_startup: bool = Field(
        default=True, alias="POSTGRES_RUN_SCHEMA_MIGRATIONS_ON_STARTUP"
    )
    # Password of the restricted runtime role ``coga_app``, given to the owner-privileged
    # migration only (``python -m app.db_migrate``; on Google Cloud the db-migrate job in
    # terraform/migrate.tf). When set, the migration lets ``coga_app`` log in with it, so
    # the switch to the restricted role needs no hand-run SQL. Never set it on the API.
    postgres_app_password: str = Field(default="", alias="POSTGRES_APP_PASSWORD")
    # Connection pool of the API's Postgres engine (SQLAlchemy's own defaults). Size it
    # against the server's max_connections across the API and import-worker processes.
    postgres_pool_size: int = Field(default=5, ge=1, alias="POSTGRES_POOL_SIZE")
    postgres_max_overflow: int = Field(default=10, ge=0, alias="POSTGRES_MAX_OVERFLOW")
    postgres_pool_timeout: int = Field(default=30, ge=1, alias="POSTGRES_POOL_TIMEOUT")
    # Seconds after which a connection is replaced; -1 never recycles.
    postgres_pool_recycle: int = Field(default=-1, ge=-1, alias="POSTGRES_POOL_RECYCLE")
    clickhouse_host: str = Field(default="localhost", alias="CLICKHOUSE_HOST")
    clickhouse_http_port: int = Field(default=8123, alias="CLICKHOUSE_HTTP_PORT")
    clickhouse_database: str = Field(default="coga", alias="CLICKHOUSE_DATABASE")
    clickhouse_user: str = Field(default="default", alias="CLICKHOUSE_USER")
    clickhouse_password: str = Field(default="", alias="CLICKHOUSE_PASSWORD")
    # TLS to the datastores (TF-13 S-2). Defaults preserve the plain local/dev
    # connection; production sets these to require encrypted links.
    #   POSTGRES_SSLMODE: libpq mode — disable|allow|prefer|require|verify-ca|verify-full
    #   CLICKHOUSE_SECURE: connect to ClickHouse over HTTPS (set CLICKHOUSE_HTTP_PORT=8443)
    #   CLICKHOUSE_VERIFY: verify the ClickHouse server certificate when secure
    postgres_sslmode: str = Field(default="disable", alias="POSTGRES_SSLMODE")
    # Cloud SQL Python Connector. When enabled, connect through the connector (mTLS +
    # full server-identity verification — verify-full grade — over private IP, with
    # automatic ephemeral-cert rotation) instead of a direct DSN, which avoids the
    # Cloud SQL hostname/CN mismatch that blocks plain sslmode=verify-full. Requires
    # the instance connection name (project:region:instance).
    postgres_use_cloud_sql_connector: bool = Field(
        default=False, alias="POSTGRES_USE_CLOUD_SQL_CONNECTOR"
    )
    postgres_instance_connection_name: str | None = Field(
        default=None, alias="POSTGRES_INSTANCE_CONNECTION_NAME"
    )
    cloud_sql_ip_type: str = Field(default="PRIVATE", alias="CLOUD_SQL_IP_TYPE")
    clickhouse_secure: bool = Field(default=False, alias="CLICKHOUSE_SECURE")
    clickhouse_verify: bool = Field(default=True, alias="CLICKHOUSE_VERIFY")
    # CA certificate used to verify the ClickHouse server cert when CLICKHOUSE_SECURE
    # is set. Accepts inline PEM content or a file path. Required to verify a private
    # CA (e.g. the self-managed ClickHouse VM); unset falls back to the system CA bundle.
    clickhouse_ca_cert: str | None = Field(default=None, alias="CLICKHOUSE_CA_CERT")
    # Hostname checked against the server cert (SNI + verification). Set to a DNS SAN
    # present in the cert when connecting by IP, so verification succeeds over an IP host.
    clickhouse_server_host_name: str | None = Field(
        default=None, alias="CLICKHOUSE_SERVER_HOST_NAME"
    )
    # Per-query ClickHouse guardrails. These let heavy variant-filter queries
    # spill to disk instead of being killed for memory, and bound their runtime
    # so a single broad query cannot hang the request indefinitely.
    clickhouse_max_execution_time: int = Field(
        default=110,
        ge=1,
        alias="CLICKHOUSE_MAX_EXECUTION_TIME",
    )
    clickhouse_snapshot_timeout_seconds: int = Field(
        default=600,
        ge=30,
        alias="CLICKHOUSE_SNAPSHOT_TIMEOUT_SECONDS",
    )
    clickhouse_send_receive_timeout: int = Field(
        default=120,
        ge=1,
        alias="CLICKHOUSE_SEND_RECEIVE_TIMEOUT",
    )
    # Scheduled ClickHouse variant-integrity monitor (CHECK TABLE sweep). Detects
    # corruption proactively (logs ERROR on 'corrupt'/'missing') before it surfaces as 500s.
    clickhouse_integrity_monitor_enabled: bool = Field(
        default=True, alias="CLICKHOUSE_INTEGRITY_MONITOR_ENABLED"
    )
    clickhouse_integrity_interval_seconds: int = Field(
        default=21_600, ge=60, alias="CLICKHOUSE_INTEGRITY_INTERVAL_SECONDS"  # 6h
    )
    clickhouse_integrity_startup_delay_seconds: int = Field(
        default=60, ge=0, alias="CLICKHOUSE_INTEGRITY_STARTUP_DELAY_SECONDS"
    )
    clickhouse_max_memory_usage: int = Field(
        default=0,
        ge=0,
        alias="CLICKHOUSE_MAX_MEMORY_USAGE",
    )
    clickhouse_external_spill_bytes: int = Field(
        default=2 * 1024 * 1024 * 1024,
        ge=0,
        alias="CLICKHOUSE_EXTERNAL_SPILL_BYTES",
    )
    # Large gene panels (e.g. the ~5,300-gene Mendeliome) expand into the query text
    # as gene/region arrays; the ClickHouse default of 256 KiB overflows, so raise it.
    clickhouse_max_query_size: int = Field(
        default=16 * 1024 * 1024,
        ge=262144,
        alias="CLICKHOUSE_MAX_QUERY_SIZE",
    )
    admin_username: str = Field(default="admin", alias="ADMIN_USERNAME")
    admin_password: str = Field(default="change-me", alias="ADMIN_PASSWORD")
    admin_email: str = Field(default="admin@example.com", alias="ADMIN_EMAIL")
    # The mail server CoGA sends its mail through (services/outgoing_mail.py): to the
    # administrators about an account that waits for approval (a sign-up, a first CAS
    # sign-in), to the user whose account an administrator activates, and to the user a family
    # is assigned to. No mail goes out without SMTP_HOST.
    # SMTP_FROM is the sender, ADMIN_EMAIL when it is not set; with SMTP_USERNAME the server
    # is signed in to, which needs SMTP_STARTTLS outside development.
    smtp_host: str = Field(default="", alias="SMTP_HOST")
    smtp_port: int = Field(default=25, ge=1, le=65535, alias="SMTP_PORT")
    smtp_starttls: bool = Field(default=False, alias="SMTP_STARTTLS")
    smtp_username: str = Field(default="", alias="SMTP_USERNAME")
    smtp_password: str = Field(default="", alias="SMTP_PASSWORD")
    smtp_from: str = Field(default="", alias="SMTP_FROM")
    login_rate_limit_window_seconds: int = Field(default=900, ge=60, alias="LOGIN_RATE_LIMIT_WINDOW_SECONDS")
    login_rate_limit_threshold: int = Field(default=5, ge=1, alias="LOGIN_RATE_LIMIT_THRESHOLD")
    login_rate_limit_base_backoff_seconds: int = Field(
        default=30,
        ge=1,
        alias="LOGIN_RATE_LIMIT_BASE_BACKOFF_SECONDS",
    )
    login_rate_limit_max_backoff_seconds: int = Field(
        default=900,
        ge=1,
        alias="LOGIN_RATE_LIMIT_MAX_BACKOFF_SECONDS",
    )
    # Outbound resilience for the gene-info refresh's per-gene NCBI E-utilities requests
    # (core/http_resilience.py): per-phase timeouts + capped exponential-backoff retry
    # (idempotent requests only). The bulk reference downloads keep their own timeouts.
    external_http_connect_timeout_seconds: float = Field(
        default=5.0, gt=0, alias="EXTERNAL_HTTP_CONNECT_TIMEOUT_SECONDS"
    )
    external_http_read_timeout_seconds: float = Field(
        default=25.0, gt=0, alias="EXTERNAL_HTTP_READ_TIMEOUT_SECONDS"
    )
    external_http_max_attempts: int = Field(
        default=3, ge=1, le=10, alias="EXTERNAL_HTTP_MAX_ATTEMPTS"
    )
    external_http_backoff_base_seconds: float = Field(
        default=0.5, ge=0, alias="EXTERNAL_HTTP_BACKOFF_BASE_SECONDS"
    )
    external_http_backoff_max_seconds: float = Field(
        default=8.0, ge=0, alias="EXTERNAL_HTTP_BACKOFF_MAX_SECONDS"
    )
    audit_log_mode: str = Field(default="async", alias="AUDIT_LOG_MODE")
    audit_log_batch_size: int = Field(default=50, ge=1, le=500, alias="AUDIT_LOG_BATCH_SIZE")
    audit_log_flush_interval_seconds: float = Field(
        default=1.0,
        gt=0,
        le=30.0,
        alias="AUDIT_LOG_FLUSH_INTERVAL_SECONDS",
    )
    audit_log_queue_size: int = Field(default=10_000, ge=1, le=100_000, alias="AUDIT_LOG_QUEUE_SIZE")
    # When false (production default) the async pipeline never silently drops: a
    # full queue applies backpressure and then writes the event synchronously.
    # True is a dev/test-only escape hatch (refused in production below) that
    # drops an event when the queue is full, for low overhead.
    audit_log_drop_allowed: bool = Field(default=False, alias="AUDIT_LOG_DROP_ALLOWED")
    audit_log_backpressure_timeout_seconds: float = Field(
        default=5.0,
        gt=0,
        le=60.0,
        alias="AUDIT_LOG_BACKPRESSURE_TIMEOUT_SECONDS",
    )
    audit_log_max_write_attempts: int = Field(
        default=3, ge=1, le=10, alias="AUDIT_LOG_MAX_WRITE_ATTEMPTS"
    )
    # How long the request audit (audit_log_events) and the UI-event log (ui_events) are kept,
    # in months: the retention command (python -m app.event_log_retention) exports, then removes
    # each month whose every row is older than its table's term. The owner's terms, which the
    # DPO and QA confirm (TF-14 §3, open issue SEC-6); never below the floors above.
    audit_log_retention_months: int = Field(
        default=120, ge=AUDIT_LOG_RETENTION_FLOOR_MONTHS, alias="AUDIT_LOG_RETENTION_MONTHS"
    )
    ui_event_retention_months: int = Field(
        default=6, ge=UI_EVENT_RETENTION_FLOOR_MONTHS, alias="UI_EVENT_RETENTION_MONTHS"
    )
    # The folder the retention command writes each month's export to, before it removes the
    # month (docs/database.md, "Retention of the event logs"). Empty: the command removes nothing.
    event_log_export_dir: str = Field(default="", alias="EVENT_LOG_EXPORT_DIR")
    # Empty uses the bundled, checksummed public 1000 Genomes PCA model.
    ancestry_reference_path: str = Field(default="", alias="ANCESTRY_REFERENCE_PATH")
    # Upload caps: bound the bytes read from an upload and the size it may expand to
    # once decompressed, so a small gzip "bomb" cannot exhaust memory. Generous by
    # default (real genomic files sit well under these); tune down per deployment.
    max_upload_bytes: int = Field(
        default=1024 * 1024 * 1024, ge=1, alias="MAX_UPLOAD_BYTES"
    )
    max_decompressed_upload_bytes: int = Field(
        default=2 * 1024 * 1024 * 1024, ge=1, alias="MAX_DECOMPRESSED_UPLOAD_BYTES"
    )
    # "keys" records which query parameters a request used (e.g. the filters on a
    # variant search) without their values, so searches are logged structurally
    # while clinical identifiers stay out of the audit trail. Override with
    # "none" to disable or "sanitized" to keep masked values.
    audit_log_query_string_mode: str = Field(default="keys", alias="AUDIT_LOG_QUERY_STRING_MODE")
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default=[
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:4173",
            "http://127.0.0.1:4173",
        ],
        alias="CORS_ORIGINS",
    )
    cors_origin_regex: str = Field(
        default=r"^https?://(localhost|127\.0\.0\.1|0\.0\.0\.0)(:\d+)?$",
        alias="CORS_ORIGIN_REGEX",
    )
    gene_reference_clingen_validity_url: str = Field(
        default="https://search.clinicalgenome.org/kb/gene-validity/download",
        alias="GENE_REFERENCE_CLINGEN_VALIDITY_URL",
    )
    gene_reference_clingen_dosage_url: str = Field(
        default="https://search.clinicalgenome.org/kb/gene-dosage/download",
        alias="GENE_REFERENCE_CLINGEN_DOSAGE_URL",
    )
    gene_reference_gencc_url: str = Field(
        default="https://search.thegencc.org/download/action/submissions-export-csv",
        alias="GENE_REFERENCE_GENCC_URL",
    )
    gene_reference_clinvar_gene_condition_url: str = Field(
        default="https://ftp.ncbi.nlm.nih.gov/pub/clinvar/gene_condition_source_id",
        alias="GENE_REFERENCE_CLINVAR_GENE_CONDITION_URL",
    )
    # HGNC is the naming authority, so its complete set defines which human genes exist
    # and which symbols they used to carry. Every other gene source is joined onto it.
    gene_reference_hgnc_complete_set_url: str = Field(
        default="https://storage.googleapis.com/public-download-files/hgnc/tsv/tsv/hgnc_complete_set.txt",
        alias="GENE_REFERENCE_HGNC_COMPLETE_SET_URL",
    )
    # Human gene loci come from GENCODE rather than a UCSC track: it is the annotation
    # the rest of the pipeline is built on (dbNSFP 5.4 is GENCODE 50 / Ensembl 116), so
    # the coordinates agree with the variant annotation, and it carries real biotypes,
    # Ensembl + HGNC identifiers and MANE tags. Pinned by release in the URL.
    reference_gencode_gtf_url: str = Field(
        default=(
            "https://ftp.ebi.ac.uk/pub/databases/gencode/Gencode_human/release_50/"
            "gencode.v50.basic.annotation.gtf.gz"
        ),
        alias="REFERENCE_GENCODE_GTF_URL",
    )
    # Maps Ensembl transcripts to RefSeq accessions, so lookups that name an NM_/NR_
    # accession keep resolving after the swap away from the refGene-derived table.
    reference_gencode_refseq_metadata_url: str = Field(
        default=(
            "https://ftp.ebi.ac.uk/pub/databases/gencode/Gencode_human/release_50/"
            "gencode.v50.metadata.RefSeq.gz"
        ),
        alias="REFERENCE_GENCODE_REFSEQ_METADATA_URL",
    )
    # T2T-CHM13v2.0 (UCSC hs1) gene loci. GENCODE publishes no CHM13 annotation and UCSC
    # serves none of the gene tables the refGene-era importer looked for, so this
    # RefSeq-derived GTF is the available source. It carries coordinates but no
    # biotypes, Ensembl identifiers or MANE tags — see docs/data-import.md.
    reference_t2t_gtf_url: str = Field(
        default="https://hgdownload.soe.ucsc.edu/goldenPath/hs1/bigZips/genes/hs1.ncbiRefSeq.gtf.gz",
        alias="REFERENCE_T2T_GTF_URL",
    )
    # Off by default: a second assembly roughly doubles the reference footprint and not
    # every deployment reports on T2T. The gene page's T2T rows stay empty until it is on.
    reference_bootstrap_t2t: bool = Field(default=False, alias="REFERENCE_BOOTSTRAP_T2T")
    # The reference assemblies CoGA is validated on (TF-01 §4 item 6, TF-06 H12). A family
    # on any other assembly can be analysed, but its report cannot be signed out and the
    # family and report pages say it is not validated for clinical use. Adding an assembly
    # here is a change-controlled step (TF-18) that follows its validation, not a switch.
    validated_assemblies: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["GRCh38"], alias="VALIDATED_ASSEMBLIES"
    )
    github_repository: str = Field(default="bmenten/coga", alias="GITHUB_REPOSITORY")
    github_repository_url: str = Field(
        default="https://github.com/bmenten/coga",
        alias="GITHUB_REPOSITORY_URL",
    )
    github_releases_url: str = Field(
        default="https://github.com/bmenten/coga/releases",
        alias="GITHUB_RELEASES_URL",
    )
    github_issues_url: str = Field(
        default="https://github.com/bmenten/coga/issues/new/choose",
        alias="GITHUB_ISSUES_URL",
    )
    github_api_token: str | None = Field(default=None, alias="GITHUB_API_TOKEN")
    github_repo_visibility: str = Field(default="private", alias="GITHUB_REPO_VISIBILITY")
    github_release_cache_ttl_seconds: int = Field(
        default=300,
        alias="GITHUB_RELEASE_CACHE_TTL_SECONDS",
    )
    gene_reference_dbnsfp_gene_path: str | None = Field(
        default="/data/ref-data/dbNSFP5.4_gene.gz",
        alias="GENE_REFERENCE_DBNSFP_GENE_PATH",
    )
    gene_reference_bootstrap_on_startup: bool = Field(
        default=True,
        alias="GENE_REFERENCE_BOOTSTRAP_ON_STARTUP",
    )
    hpo_bootstrap_on_startup: bool = Field(default=True, alias="HPO_BOOTSTRAP_ON_STARTUP")
    # The backup ontology file: what a start on an empty database imports when it cannot
    # download HPO's newest release, or is not to (below). It must be the vendored release, byte
    # for byte (HPO_PINNED_ONTOLOGY_SHA256 above), or nothing is imported.
    hpo_ontology_path: str | None = Field(
        default="/data/ref-data/hpo/hp.obo",
        alias="HPO_ONTOLOGY_PATH",
    )
    # Whether a start on an empty database downloads HPO's newest release and imports it (the
    # default), and, when that fails and no backup file is in place, the vendored release from
    # its PURL. Off (an air-gapped deployment), the start downloads nothing and imports the
    # backup file. Which release is the newest, and where it comes from, is not a setting.
    hpo_download_latest_on_startup: bool = Field(default=True, alias="HPO_DOWNLOAD_LATEST_ON_STARTUP")
    # The folders package import may read family folders from, comma-separated or a JSON list:
    # local paths only. A bucket is read through a folder it is mounted on (on Cloud Run, a Cloud
    # Storage volume), never by its gs:// or s3:// URI. Defaults to /data/families.
    family_import_roots: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["/data/families"], alias="FAMILY_IMPORT_ROOTS"
    )
    # The package-import workers this process runs, each one job at a time: the API's, and each
    # import-worker process's (python -m app.import_worker). 0 in the API leaves every job to
    # import-worker processes, as docker-compose.yml does; such a process refuses 0.
    family_import_worker_count: int = Field(default=1, ge=0, le=8, alias="FAMILY_IMPORT_WORKER_COUNT")
    # The import folders the import watcher looks into, every FAMILY_IMPORT_WATCH_INTERVAL_SECONDS,
    # for packages a pipeline delivered with their package file (coga-package.json): local folders under
    # FAMILY_IMPORT_ROOTS, comma-separated or a JSON list, each holding a folder per project with the
    # package folders in it (<watched folder>/<project>/<package>). Empty, the default: no watcher.
    family_import_watch_roots: Annotated[list[str], NoDecode] = Field(
        default_factory=list, alias="FAMILY_IMPORT_WATCH_ROOTS"
    )
    family_import_watch_interval_seconds: int = Field(
        default=300, ge=30, le=86_400, alias="FAMILY_IMPORT_WATCH_INTERVAL_SECONDS"
    )
    # How many new deliveries the import watcher checks at a time, beside its rounds, the smallest
    # folder first. A check reads the folder's files whole (their SHA-256, each VCF to its end).
    family_import_watch_checks: int = Field(default=2, ge=1, le=8, alias="FAMILY_IMPORT_WATCH_CHECKS")
    # Reverse proxies in front of the backend that each append to X-Forwarded-For; the
    # client address is taken that many entries from the right. 0 leaves it to
    # uvicorn. Google's external Application Load Balancer appends two (client, LB).
    trusted_proxy_hops: int = Field(default=0, ge=0, le=5, alias="TRUSTED_PROXY_HOPS")
    # The STRchive file the repeat catalogue reads first; the repository's copy when this one
    # does not exist. Whichever is read must be the shipped release, byte for byte
    # (STRCHIVE_PINNED_LOCI_SHA256), or the backend refuses to start.
    trgt_strchive_loci_path: str | None = Field(
        default="/data/ref-data/STRchive-loci.json",
        alias="TRGT_STRCHIVE_LOCI_PATH",
    )
    reference_bootstrap_enabled: bool = Field(
        default=True,
        alias="REFERENCE_BOOTSTRAP_ENABLED",
    )
    reference_bootstrap_assembly_name: str = Field(
        default="GRCh38",
        alias="REFERENCE_BOOTSTRAP_ASSEMBLY_NAME",
    )
    # Whether a start builds the clinical CNV knowledgebase, and loads the pinned DGV release,
    # for a GRCh37 or GRCh38 assembly that has none yet (with REFERENCE_BOOTSTRAP_ENABLED): each
    # in the background, as the Reference page's rebuild and load buttons run them, and each
    # downloads from its sources (ClinGen, UCSC, ClinVar, Orphanet; dgv.tcag.ca).
    reference_bootstrap_clinical_cnvs: bool = Field(
        default=True,
        alias="REFERENCE_BOOTSTRAP_CLINICAL_CNVS",
    )
    reference_bootstrap_dgv: bool = Field(default=True, alias="REFERENCE_BOOTSTRAP_DGV")
    # Whether a start on a database without Monarch associations loads Monarch's newest release
    # (with REFERENCE_BOOTSTRAP_ENABLED), as the admin page's refresh does: a few megabytes
    # from data.monarchinitiative.org, loaded during the start.
    reference_bootstrap_monarch: bool = Field(default=True, alias="REFERENCE_BOOTSTRAP_MONARCH")
    # A DGV load longer than this is stopped and its job marked failed, with nothing loaded; a
    # normal one takes minutes, so the bound only catches a load that hangs.
    dgv_load_timeout_seconds: int = Field(
        default=7200,
        ge=60,
        alias="DGV_LOAD_TIMEOUT_SECONDS",
    )
    # Whether a start loads ClinVar's newest weekly VCF for a GRCh37 or GRCh38 assembly that
    # has no ClinVar release yet (with REFERENCE_BOOTSTRAP_ENABLED), in the background as the
    # Reference page's load runs it: about 190 MB per assembly from NCBI.
    reference_bootstrap_clinvar: bool = Field(default=True, alias="REFERENCE_BOOTSTRAP_CLINVAR")
    # Where NCBI publishes ClinVar, over HTTPS: an assembly's weekly VCF is in its vcf_GRCh37/ or
    # vcf_GRCh38/ folder, with the file's MD5 beside it.
    clinvar_source_url: str = Field(
        default="https://ftp.ncbi.nlm.nih.gov/pub/clinvar",
        alias="CLINVAR_SOURCE_URL",
    )
    # Whether CoGA looks each day for a newer weekly ClinVar release of each GRCh37 or GRCh38
    # assembly that has a current one and loads it, released only when the load's checks pass; a
    # refused one is mailed to the administrators, a load not completed is tried again the next
    # day (services/clinvar_weekly_load.py). On by default (the owner's decision); false leaves a
    # newer release to an administrator.
    clinvar_weekly_load: bool = Field(default=True, alias="CLINVAR_WEEKLY_LOAD")
    # A ClinVar load longer than this is stopped and its job marked failed, with nothing of the
    # release kept; a normal one takes minutes, so the bound only catches a load that hangs.
    clinvar_load_timeout_seconds: int = Field(
        default=7200,
        ge=60,
        alias="CLINVAR_LOAD_TIMEOUT_SECONDS",
    )
    # Whether CoGA loads the list of genes known for incomplete penetrance (HPO and PanelApp) once
    # a week: a daily check loads it when no load has completed in the past seven days, and a
    # load refused or not completed is tried again the next day
    # (services/gene_penetrance_jobs.py). On by default (the owner's decision); false leaves the
    # load to an administrator, on the Reference page.
    gene_penetrance_weekly_load: bool = Field(default=True, alias="GENE_PENETRANCE_WEEKLY_LOAD")
    # The segmental-duplication file the startup reads first; the repository's copy when this
    # one does not exist. Whichever is read must be the shipped file, byte for byte
    # (SEGMENTAL_DUPLICATIONS_PINNED_SHA256 above), or it is not loaded.
    reference_segmental_duplications_path: str | None = Field(
        default="/data/ref-data/clinical_cnv_syndromes_hg38_bundle/ClinGen_recurrent_CNV_V2.1-hg38.bed",
        alias="REFERENCE_SEGMENTAL_DUPLICATIONS_PATH",
    )
    clinical_cnv_kb_script_path: str | None = Field(
        default="/app/scripts/clinical_cnv_knowledgebase.py",
        alias="CLINICAL_CNV_KB_SCRIPT_PATH",
    )
    # A build longer than this is stopped and its job marked failed; a normal one takes
    # minutes, so the bound only catches a build that hangs (a stalled download).
    clinical_cnv_kb_build_timeout_seconds: int = Field(
        default=7200,
        ge=60,
        alias="CLINICAL_CNV_KB_BUILD_TIMEOUT_SECONDS",
    )
    # Verified against PARAPHASE_PINNED_REGIONS_SHA256; startup fails if unreadable or mismatched.
    paraphase_medical_regions_path: str | None = Field(
        default="/data/ref-data/paraphase-medical-regions.json",
        alias="PARAPHASE_MEDICAL_REGIONS_PATH",
    )
    # Microsoft sign-in (Azure AD / Microsoft Entra ID). With the directory (tenant) ID
    # and the application (client) ID of the app registration IT made for CoGA, users sign in
    # with their Microsoft account and the API accepts only Microsoft's access tokens for
    # CoGA's API scope (core/azure.py); without them, the local password sign-in serves every
    # account. Both or neither: a half configuration is refused at startup.
    azure_tenant_id: str | None = Field(default=None, alias="AZURE_TENANT_ID")
    azure_client_id: str | None = Field(default=None, alias="AZURE_CLIENT_ID")
    # The API scope the browser asks Microsoft for, whose name every access token must carry
    # in its `scp` claim. Blank: api://<AZURE_CLIENT_ID>/access_as_user, the scope IT exposes
    # (docs/deployment-gcp.md).
    azure_api_scope: str | None = Field(default=None, alias="AZURE_API_SCOPE")
    # The emergency (break-glass) sign-in. Off (the default), Microsoft sign-in is the only
    # one. On, the emergency administrator (the local account ADMIN_USERNAME names) may also
    # sign in with its password at /login/emergency; every such sign-in, and every request
    # made with it, is logged and flagged in the request audit. It needs an organisation
    # sign-in: Microsoft's, or the CAS server's below.
    azure_admin_override: bool = Field(default=False, alias="AZURE_ADMIN_OVERRIDE")
    # Sign-in through the organisation's CAS server, such as Ghent University's
    # login.ugent.be (core/cas.py). The browser goes to CAS_SERVER_URL/login with
    # CAS_SERVICE_URL, the app's own /login page, as the service; the backend checks the
    # ticket it returns with the CAS server and reads the user's attributes from the answer.
    # Both or neither, and not beside Microsoft sign-in: one organisation sign-in at a time.
    cas_server_url: str | None = Field(default=None, alias="CAS_SERVER_URL")
    cas_service_url: str | None = Field(default=None, alias="CAS_SERVICE_URL")
    # What the sign-in button names, as in "Sign in with UGent".
    cas_display_name: str = Field(default="UGent", alias="CAS_DISPLAY_NAME")
    # The attributes the CAS server releases for CoGA: the user's object ID in the
    # organisation's Microsoft Entra ID, which binds the account (users.azure_object_id), so a
    # later Microsoft sign-in finds the same account; the e-mail address; and the name.
    cas_object_id_attribute: str = Field(default="azureObjectId", alias="CAS_OBJECT_ID_ATTRIBUTE")
    cas_email_attribute: str = Field(default="mail", alias="CAS_EMAIL_ATTRIBUTE")
    cas_given_name_attribute: str = Field(default="givenName", alias="CAS_GIVEN_NAME_ATTRIBUTE")
    cas_family_name_attribute: str = Field(default="surname", alias="CAS_FAMILY_NAME_ATTRIBUTE")

    # Resolve the project root .env if present (repo root), otherwise fallback to CWD
    _env_path = Path(__file__).resolve().parents[3] / ".env"
    model_config = SettingsConfigDict(
        env_file=str(_env_path) if _env_path.exists() else ".env",
        extra="ignore",
    )

    @field_validator("cors_origin_regex")
    @classmethod
    def validate_cors_origin_regex(cls, value: str) -> str:
        # `allow_credentials=True` combined with a broad origin regex is a CORS
        # bypass (a hostile origin could be matched and receive credentialed
        # responses). Reject anything that does not compile or is not fully
        # anchored so an operator can't accidentally widen it to a substring match.
        if not value:
            # Empty pattern matches nothing under Starlette's fullmatch — safe.
            return value
        try:
            re.compile(value)
        except re.error as exc:
            # Where it fails, never re's text: it is not CoGA's sentence.
            where = f" (at position {exc.pos})" if exc.pos is not None else ""
            raise ValueError(f"CORS_ORIGIN_REGEX is not a valid regular expression{where}") from exc
        if not (value.startswith("^") and value.endswith("$")):
            raise ValueError(
                "CORS_ORIGIN_REGEX must be fully anchored (start with '^' and end "
                "with '$') so it cannot match a hostile origin as a substring"
            )
        return value

    # List settings are annotated ``NoDecode``: pydantic-settings would otherwise JSON-decode
    # an environment value before these validators see it, and reject the documented
    # comma-separated form (``FAMILY_IMPORT_ROOTS=/data/families`` would fail at startup).
    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return []
            if stripped.startswith("["):
                return json.loads(stripped)
            return [origin.strip() for origin in stripped.split(",") if origin.strip()]
        return value

    @field_validator("family_import_roots", "family_import_watch_roots", "validated_assemblies", mode="before")
    @classmethod
    def parse_family_import_roots(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return []
            if stripped.startswith("["):
                return json.loads(stripped)
            return [entry.strip() for entry in stripped.split(",") if entry.strip()]
        return value

    @field_validator("azure_tenant_id", "azure_client_id", "azure_api_scope", mode="before")
    @classmethod
    def normalize_blank_azure_values(cls, value: object) -> object:
        # Terraform passes an unset variable as an empty value: that is no value. A GUID is
        # compared as Microsoft writes it in a token, in lower case.
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return None
            return stripped.lower() if _GUID_PATTERN.fullmatch(stripped) else stripped
        return value

    @field_validator("cas_server_url", "cas_service_url", mode="before")
    @classmethod
    def normalize_blank_cas_values(cls, value: object) -> object:
        # An unset variable arrives as an empty value: that is no value. A trailing slash is
        # dropped from the server, whose paths CoGA appends.
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return value

    @field_validator("app_env", mode="before")
    @classmethod
    def normalize_app_env(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower() or "production"
        return value

    @field_validator("app_version")
    @classmethod
    def default_app_version_to_version_file(cls, value: str) -> str:
        # No APP_VERSION, or the empty one the image carries when no build-arg was given:
        # report the VERSION file's version as a development build (TF-18 §2), never as the
        # release it names: only a release build stamps APP_VERSION with that.
        return value.strip() or _unstamped_app_version()

    @field_validator("audit_log_mode", mode="before")
    @classmethod
    def normalize_audit_log_mode(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower() or "async"
        return value

    @field_validator("audit_log_query_string_mode", mode="before")
    @classmethod
    def normalize_audit_log_query_string_mode(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower() or "keys"
        return value

    @model_validator(mode="after")
    def validate_azure_ad(self) -> "Settings":
        """Refuse a half Microsoft sign-in configuration, in every environment.

        A tenant without a client ID (or the reverse), or an override without an organisation
        sign-in, would leave the deployment signing in otherwise than it was configured to.
        """
        tenant, client = self.azure_tenant_id, self.azure_client_id
        if bool(tenant) != bool(client):
            missing = "AZURE_CLIENT_ID" if tenant else "AZURE_TENANT_ID"
            raise ValueError(
                "Microsoft sign-in needs both AZURE_TENANT_ID and AZURE_CLIENT_ID, and "
                f"{missing} is not set. Set both (the directory (tenant) ID and the application "
                "(client) ID of CoGA's app registration), or neither for the local sign-in."
            )
        if tenant and not _GUID_PATTERN.fullmatch(tenant):
            raise ValueError(
                "AZURE_TENANT_ID must be the directory (tenant) ID of the organisation, a GUID "
                "such as 00000000-0000-0000-0000-000000000000. 'common', 'organizations', "
                "'consumers' and a domain name are refused: CoGA admits accounts of one "
                "directory only."
            )
        if client and not _GUID_PATTERN.fullmatch(client):
            raise ValueError(
                "AZURE_CLIENT_ID must be the application (client) ID of CoGA's app "
                "registration, a GUID such as 00000000-0000-0000-0000-000000000000."
            )
        if self.azure_api_scope and not tenant:
            raise ValueError(
                "AZURE_API_SCOPE is set without AZURE_TENANT_ID and AZURE_CLIENT_ID: the scope "
                "is used only with Microsoft sign-in."
            )
        if self.azure_api_scope and not _AZURE_API_SCOPE_PATTERN.fullmatch(self.azure_api_scope):
            raise ValueError(
                "AZURE_API_SCOPE must be CoGA's application ID URI followed by the scope's "
                "name, such as api://<AZURE_CLIENT_ID>/access_as_user, or be left blank for "
                "that default."
            )
        cas_server, cas_service = self.cas_server_url, self.cas_service_url
        if bool(cas_server) != bool(cas_service):
            missing = "CAS_SERVICE_URL" if cas_server else "CAS_SERVER_URL"
            raise ValueError(
                f"The CAS sign-in needs both CAS_SERVER_URL and CAS_SERVICE_URL, and {missing} "
                "is not set."
            )
        if cas_server and tenant:
            raise ValueError(
                "CAS_SERVER_URL and AZURE_TENANT_ID are both set: CoGA uses one organisation "
                "sign-in at a time. Leave one of them empty."
            )
        if cas_server and cas_service:
            self.cas_server_url = cas_server.rstrip("/")
            self._check_cas_url("CAS_SERVER_URL", self.cas_server_url, path=None)
            self._check_cas_url("CAS_SERVICE_URL", cas_service, path="/login")
        if self.azure_admin_override and not tenant and not cas_server:
            raise ValueError(
                "AZURE_ADMIN_OVERRIDE=true opens the emergency administrator's password "
                "sign-in beside the organisation's sign-in, and neither Microsoft sign-in "
                "(AZURE_TENANT_ID, AZURE_CLIENT_ID) nor the CAS sign-in (CAS_SERVER_URL, "
                "CAS_SERVICE_URL) is configured. Without one, every local account signs in "
                "with its password already: set AZURE_ADMIN_OVERRIDE=false."
            )
        return self

    def _check_cas_url(self, name: str, url: str, *, path: str | None) -> None:
        """A CAS address: HTTPS (plain HTTP in development only, for a local test server), a
        host, no user name, query or fragment; the service is the app's /login page."""
        parts = urlsplit(url)
        allowed = {"https", "http"} if self.is_development else {"https"}
        if parts.scheme not in allowed or not parts.hostname:
            raise ValueError(f"{name} must be an https:// address with a host name, such as https://login.example.org.")
        if parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError(f"{name} must not carry a user name, a query string or a fragment.")
        if path is not None and parts.path != path:
            raise ValueError(
                f"{name} must be the app's own sign-in page, https://<host name>{path}: the "
                "CAS server sends the browser back there with the ticket."
            )

    @property
    def azure_ad_enabled(self) -> bool:
        """Whether users sign in with Microsoft (Azure AD) rather than with a password."""
        return bool(self.azure_tenant_id and self.azure_client_id)

    @property
    def cas_enabled(self) -> bool:
        """Whether users sign in through the organisation's CAS server."""
        return bool(self.cas_server_url and self.cas_service_url)

    @property
    def organisation_sign_in_enabled(self) -> bool:
        """Whether users sign in through their organisation (Microsoft or its CAS server), so
        that no password sign-in or sign-up serves them."""
        return self.azure_ad_enabled or self.cas_enabled

    @property
    def azure_api_scope_value(self) -> str:
        """The API scope the browser asks for: AZURE_API_SCOPE, else the default one."""
        return self.azure_api_scope or f"api://{self.azure_client_id}/{AZURE_DEFAULT_SCOPE_NAME}"

    @property
    def azure_api_scope_name(self) -> str:
        """The scope's name, as an access token's `scp` claim lists it."""
        return self.azure_api_scope_value.rsplit("/", 1)[-1]

    @model_validator(mode="after")
    def validate_security_defaults(self) -> "Settings":
        if self.audit_log_mode not in {"async", "sync", "off"}:
            raise ValueError("AUDIT_LOG_MODE must be one of: async, sync, off")
        if self.audit_log_query_string_mode not in {"none", "keys", "sanitized"}:
            raise ValueError("AUDIT_LOG_QUERY_STRING_MODE must be one of: none, keys, sanitized")
        if self.postgres_sslmode not in _POSTGRES_SSLMODES:
            raise ValueError(
                "POSTGRES_SSLMODE must be one of: " + ", ".join(sorted(_POSTGRES_SSLMODES))
            )
        if self.postgres_use_cloud_sql_connector and not self.postgres_instance_connection_name:
            raise ValueError(
                "POSTGRES_USE_CLOUD_SQL_CONNECTOR=true requires "
                "POSTGRES_INSTANCE_CONNECTION_NAME (project:region:instance)."
            )
        for name, entries in (
            ("FAMILY_IMPORT_ROOTS", self.family_import_roots),
            ("FAMILY_IMPORT_WATCH_ROOTS", self.family_import_watch_roots),
        ):
            if any("://" in entry for entry in entries):
                raise ValueError(
                    f"{name} names local folders only: mount a bucket (gs://, s3://) as a folder "
                    "and name that folder."
                )
        if self.login_rate_limit_base_backoff_seconds > self.login_rate_limit_max_backoff_seconds:
            raise ValueError(
                "LOGIN_RATE_LIMIT_BASE_BACKOFF_SECONDS must be less than or equal to LOGIN_RATE_LIMIT_MAX_BACKOFF_SECONDS"
            )
        if self.is_development:
            return self

        # A mail server's password would cross the network in the clear.
        if self.smtp_username.strip() and not self.smtp_starttls:
            raise ValueError(
                "Refusing to start outside development/test with SMTP_USERNAME set and "
                "SMTP_STARTTLS off: the mail server's password would be sent unencrypted. Set "
                "SMTP_STARTTLS=true, or leave SMTP_USERNAME empty for a relay that needs no "
                "sign-in."
            )
        if self.audit_log_drop_allowed:
            raise ValueError(
                "AUDIT_LOG_DROP_ALLOWED=true is only permitted in development/test: "
                "production must not silently drop accountability events. Set "
                "APP_ENV=development for local work or AUDIT_LOG_DROP_ALLOWED=false."
            )
        # 'off' makes audit_log_pg and ui_event_pg write nothing: no request audit log and
        # no UI-event log. Every action in the interface must stay auditable.
        if self.audit_log_mode == "off":
            raise ValueError(
                "Refusing to start outside development/test with AUDIT_LOG_MODE=off: it "
                "switches off the request audit log and the UI-event log, and every action "
                "in the interface must stay auditable. Use AUDIT_LOG_MODE=async (the "
                "default) or sync. Set APP_ENV=development for local-only work."
            )

        insecure_fields: list[str] = []
        secret_key = self.secret_key.strip()
        if secret_key in _INSECURE_SECRET_VALUES or len(secret_key) < _MIN_SECRET_KEY_LENGTH:
            insecure_fields.append("SECRET_KEY")
        # A real environment's ClickHouse holds every genotype; it must have a password,
        # and not the .env.example placeholder.
        if self.clickhouse_password.strip() in {"", *_INSECURE_PASSWORD_VALUES}:
            insecure_fields.append("CLICKHOUSE_PASSWORD")
        # Without it, integrity anchors are unsigned and give no tamper-evidence against a
        # database owner; it must be the base64 of a 32-byte Ed25519 seed.
        if not _is_ed25519_seed(self.integrity_anchor_signing_key):
            insecure_fields.append("INTEGRITY_ANCHOR_SIGNING_KEY")
        if self.postgres_password.strip() in {"", *_INSECURE_PASSWORD_VALUES}:
            insecure_fields.append("POSTGRES_PASSWORD")
        if self.postgres_app_password and self.postgres_app_password.strip() in {
            "",
            *_INSECURE_PASSWORD_VALUES,
        }:
            insecure_fields.append("POSTGRES_APP_PASSWORD")
        admin_password = self.admin_password.strip()
        if admin_password in {"", *_INSECURE_PASSWORD_VALUES} or len(admin_password) < 15:
            insecure_fields.append("ADMIN_PASSWORD")
        if self.admin_username.strip().lower() == "admin" and admin_password in {"", *_INSECURE_PASSWORD_VALUES}:
            insecure_fields.append("ADMIN_USERNAME")
        # Optional; when it is given it guards the metrics endpoint, so not a short one.
        metrics_token = self.metrics_token.strip()
        if metrics_token and (
            metrics_token in _INSECURE_SECRET_VALUES or len(metrics_token) < _MIN_SECRET_KEY_LENGTH
        ):
            insecure_fields.append("METRICS_TOKEN")
        if insecure_fields:
            raise ValueError(
                "Refusing to start outside development/test with missing or weak secrets: "
                + ", ".join(sorted(set(insecure_fields)))
                + f". SECRET_KEY needs at least {_MIN_SECRET_KEY_LENGTH} characters "
                "(python -c 'import secrets; print(secrets.token_urlsafe(48))'); "
                "CLICKHOUSE_PASSWORD must be set; INTEGRITY_ANCHOR_SIGNING_KEY must be the "
                "base64 of a 32-byte Ed25519 seed (python -c 'import base64, os; "
                "print(base64.b64encode(os.urandom(32)).decode())'); METRICS_TOKEN, when set, "
                f"needs at least {_MIN_SECRET_KEY_LENGTH} characters. "
                "Set APP_ENV=development for local-only work."
            )
        # The anchor key must be a separate secret: with the same value, whoever can mint
        # a session token can also sign an integrity anchor (see integrity_anchor_service).
        if self.integrity_anchor_signing_key.strip() == secret_key:
            raise ValueError(
                "Refusing to start outside development/test: INTEGRITY_ANCHOR_SIGNING_KEY "
                "is the same value as SECRET_KEY. The integrity-anchor signing key must be a "
                "separate secret, so that whoever can mint session tokens cannot also sign "
                "integrity anchors. Generate a new one (python -c 'import base64, os; "
                "print(base64.b64encode(os.urandom(32)).decode())'). "
                "Set APP_ENV=development for local-only work."
            )
        # A scraper holds the metrics token: it must not also be able to mint session
        # tokens or sign integrity anchors.
        if metrics_token and metrics_token in {secret_key, self.integrity_anchor_signing_key.strip()}:
            raise ValueError(
                "Refusing to start outside development/test: METRICS_TOKEN is the same value as "
                "SECRET_KEY or INTEGRITY_ANCHOR_SIGNING_KEY. The token a metrics scraper holds "
                "must be a separate secret (python -c 'import secrets; "
                "print(secrets.token_urlsafe(48))'). Set APP_ENV=development for local-only work."
            )
        # A deployment serves the UI from the API's own origin (the load balancer routes
        # /api to the backend), so it needs no cross-origin access. The development
        # defaults admit localhost origins with credentials: left in place, a page served
        # on the user's own machine could call the API as the signed-in user and read
        # the answers.
        exposures = _cross_origin_exposures(self.cors_origins, self.cors_origin_regex)
        if exposures:
            raise ValueError(
                "Refusing to start outside development/test with cross-origin access open "
                "to the user's own machine or to any site: "
                + "; ".join(exposures)
                + ". A deployment serves the UI from its own origin and needs none: set "
                "CORS_ORIGINS to that origin (or []) and CORS_ORIGIN_REGEX to an empty value. "
                "Set APP_ENV=development for local-only work."
            )
        if not any(entry.strip() for entry in self.family_import_roots):
            raise ValueError(
                "Refusing to start outside development/test with empty FAMILY_IMPORT_ROOTS: "
                "configure at least one local import root folder. Set APP_ENV=development for local-only work."
            )
        # Every report this instance signs names the commit it ran (TF-18 §2). An
        # unstamped build ("unknown") cannot be traced to its source.
        if not _GIT_SHA_PATTERN.fullmatch(self.git_sha.strip().lower()):
            raise ValueError(
                "Refusing to start outside development/test without the commit this build "
                f"was made from: GIT_SHA is {self.git_sha!r}. Every report this instance "
                "signs names that commit (TF-18 §2), so build the image with "
                '--build-arg GIT_SHA="$(git rev-parse --short=12 HEAD)", as build.yml and '
                "ci/cloudbuild.backend.yaml do (for docker compose, export GIT_SHA before "
                "building). Set APP_ENV=development for local-only work."
            )
        return self

    @property
    def is_development(self) -> bool:
        return self.app_env in _DEVELOPMENT_ENVIRONMENTS

    @property
    def postgres_dsn(self) -> URL:
        return URL.create(
            "postgresql+asyncpg",
            username=self.postgres_user,
            password=self.postgres_password,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )

    @property
    def postgres_connect_args(self) -> dict[str, str]:
        """asyncpg connect args. Passes the libpq SSL mode through as `ssl` when
        TLS is requested; empty (plain connection) when `POSTGRES_SSLMODE=disable`."""
        if self.postgres_sslmode == "disable":
            return {}
        return {"ssl": self.postgres_sslmode}


settings = Settings()
