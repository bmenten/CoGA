from pathlib import Path
import base64
import binascii
import ipaddress
import re
from urllib.parse import urlsplit
from typing import NamedTuple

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
# allele rules drive Paraphase clinical status classification and whose couple rules say which
# genes a carrier couple is read on. The file states no release of
# its own, so its SHA-256 is its identity. Every start reads PARAPHASE_MEDICAL_REGIONS_PATH,
# else the repository's copy, only if its SHA-256 matches this pin, and refuses any other
# file or none; no setting overrides it.
PARAPHASE_PINNED_REGIONS_SHA256 = (
    "a1663e14ae1b62e2f308b80e6ec56cf5ebbb02b63761b3d6d2433af16f345a0c"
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

