"""The package file a pipeline writes into a package folder: ``coga-package.json``.

One file describes a delivered package: the run that made it, where it belongs (the project, the
assembly, the analysis), the family and its members (the pedigree), the datasets the import reads,
every file with its size (and, optionally, its checksum), and the pipeline's QC (format ``coga-package/1``,
docs/coga-package.md).

The pipeline writes the file whole each time, under a temporary name renamed over it, and may write
it more than once. Its ``status`` says whether the package is there: ``running`` while the run is
under way (written when it starts, so that a run into a folder delivered before tells CoGA that
folder is changing), ``failed`` when it stopped, and ``complete`` as its last step. Only a
``complete`` file is offered for import; the others are read for their status and run only.

A field the format does not know is refused, never kept unread: a misspelt field
(``clinical_staus``) would otherwise leave its member's status unset without a word. Free
information goes under ``extra``, which CoGA keeps and never reads.

- ``read_package_file`` reads the file in a package folder (a regular file, never a link, at most
  ``PACKAGE_MAX_BYTES``) and ``read_coga_package`` its bytes: UTF-8 JSON, one object, no key twice,
  no NaN or Infinity, no NUL or lone surrogate. The status is read even from a file that breaks
  the format, so that a run under way is never offered.
- ``CogaPackage`` is the format; ``coga_package_json_schema`` is its JSON Schema, which a
  pipeline can check the file against before writing it
  (``docs/schemas/coga-package-1.schema.json``, written by
  ``scripts/generate-coga-package-schema.py``).
- ``package_issues`` checks what the schema cannot say: the fields a complete file needs, and that
  every member, file and dataset named is the one meant.
- ``check_package_files`` checks the folder against the file's ``files``: each listed file there,
  of its size (else the copy runs still) and, when the file gives one, its checksum (else the copy
  is not what the pipeline made; without one CoGA computes the SHA-256 and the copy is unchecked),
  and the files the folder holds that it does not list. ``read_unlisted_files`` reads such files
  that the import reads, so that CoGA lists them itself (``import_watcher_assess.assess_delivery``).

What the package says against CoGA (the project, the family) is checked by the import watcher
(``import_watcher``).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import stat
from typing import Annotated, Any, Literal, get_args

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, field_validator

from ..schemas.families import RequestNumber
from .family_analysis_types import (
    PREGNANCY_ANALYSIS_TYPES,
    PREGNANCY_ID_MAX_LENGTH,
    is_pregnancy_analysis_type,
    pregnancy_id_problem,
)
from .family_identifiers import identifier_problem
from .family_indications import MAX_INDICATIONS
from .family_package_common import manifest_text_problem
from .family_package_fingerprint import PACKAGE_FINGERPRINT_MAX_ENTRIES, PackageFolderTooLarge
from .sample_tissue import Tissue

PACKAGE_FILE_NAME = "coga-package.json"
PACKAGE_SCHEMA = "coga-package/1"
# A package lists its files: a few hundred, at most some thousands.
PACKAGE_MAX_BYTES = 20 * 1024 * 1024

PackageStatus = Literal["running", "complete", "failed"]
# The analyses a package may name: the laboratory's LR-WGS, LR-AS (long-read adaptive sampling),
# SR-WGS (conventional short-read Illumina WGS), PGT, expanded carrier screening, mNIPT and
# cNIPT (conventional NIPT: genome-wide copy number of the maternal plasma, from ccnv).
AnalysisType = Literal[
    "long_read_wgs",
    "long_read_adaptive_sampling",
    "short_read_wgs",
    "pgt",
    "expanded_carrier_screening",
    "monogenic_nipt",
    "conventional_nipt",
]
# The datasets the import reads (family_package_common.SUPPORTED_DATASETS).
DatasetName = Literal[
    "snv",
    "sv_needlr",
    "repeats_trgt",
    "wisecondorx",
    "qdnaseq",
    "ccnv",
    "apcad",
    "pcf",
    "haplotypes",
    "paraphase",
    "coverage",
    "cnv",
    "mito",
    "alignments",
    "qc",
    "pipeline_info",
]
Sex = Literal["male", "female", "unknown"]
# A member's role in the family (family_package_manifest._PED_ROLE_VALUES).
# A ``fetus`` is a pregnancy's, of a monogenic or a conventional NIPT: a family may hold several,
# each listed by its pregnancy's package (the owner's decision of 2026-11-21).
Role = Literal["proband", "father", "mother", "sibling", "embryo", "fetus", "relative"]
# In the order of ``schemas/families``: typing keeps one ``Optional`` per set of values, so with two
# orders the published JSON Schema would follow whichever module is imported first.
ClinicalStatus = Literal["unknown", "unaffected", "affected"]
FamilyPurpose = Literal["patient", "control", "eqa", "training"]
CarrierStatus = Literal["unknown", "not_carrier", "carrier"]
CarrierType = Literal["obligate", "proven", "reported", "inferred"]
InheritanceModel = Literal["AD", "AR", "XLD", "XLR", "mitochondrial"]
ClearDonor = Literal["egg", "sperm"]
QcStatus = Literal["pass", "warn", "fail"]

# What a complete file must hold beyond what every file holds (``schema``, ``status``,
# ``written_at``, ``pipeline``): where the package belongs and what is in it.
COMPLETE_REQUIRED_FIELDS = ("project", "assembly", "analysis_type", "family", "files")

# The JSON Schema's approximation of the ID rule (family_identifiers.identifier_problem, which
# CoGA applies): printable, no whitespace, no '/' or '\', not '.' or '..'.
IDENTIFIER_PATTERN = r"^(?!\.\.?$)[^\s/\\\u0000-\u001f\u007f-\u009f]+$"
# A path in the package folder: relative, '/' between its parts, none of them empty, '.' or '..',
# no '\', no leading '~', no control character.
PACKAGE_PATH_PATTERN = r"^(?![/~])(?!.*//)(?!.*/$)(?!(?:.*/)?\.\.?(?:/|$))[^\\\u0000-\u001f\u007f]+$"
HPO_PATTERN = r"^HP:[0-9]{7}$"


def _identifier(value: str) -> str:
    problem = identifier_problem(value)
    if problem is not None:
        raise ValueError(f"is no family or sample ID: it {problem}")
    return value


def _pregnancy_identifier(value: str) -> str:
    problem = pregnancy_id_problem(value)
    if problem is not None:
        raise ValueError(f"is no pregnancy ID: it {problem}")
    return value


def _package_path(value: str) -> str:
    if not value:
        raise ValueError("is empty")
    if any(ord(character) < 0x20 or ord(character) == 0x7F for character in value):
        raise ValueError("holds a control character")
    if "\\" in value:
        raise ValueError("holds a backslash: write '/' between a path's parts")
    if value.startswith("/"):
        raise ValueError("is an absolute path: write it relative to the package folder")
    if value.startswith("~"):
        raise ValueError("starts with '~': write it relative to the package folder")
    if any(part in {"", ".", ".."} for part in value.split("/")):
        raise ValueError("has an empty, '.' or '..' part: name the file in the package folder itself")
    return value


Identifier = Annotated[
    str, AfterValidator(_identifier), Field(min_length=1, json_schema_extra={"pattern": IDENTIFIER_PATTERN})
]
# The pregnancy a monogenic or a conventional NIPT is of: an ID by the rule of a family or sample
# ID, given by the laboratory (the owner's decision of 2026-11-21).
PregnancyId = Annotated[
    str,
    AfterValidator(_pregnancy_identifier),
    Field(min_length=1, max_length=PREGNANCY_ID_MAX_LENGTH, json_schema_extra={"pattern": IDENTIFIER_PATTERN}),
]
PackagePath = Annotated[
    str, AfterValidator(_package_path), Field(min_length=1, json_schema_extra={"pattern": PACKAGE_PATH_PATTERN})
]
Text = Annotated[str, Field(min_length=1)]
HpoTerm = Annotated[str, Field(pattern=HPO_PATTERN)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PackagePipeline(_Strict):
    """The pipeline and its run. ``run_id`` is one per run: a run that writes the file again (as
    ``running``, then ``complete``) keeps it."""

    name: Text
    version: Text
    run_id: Text


class PackageIndicationStatuses(_Strict):
    """A member's statuses for one indication's disorder."""

    clinical_status: ClinicalStatus | None = None
    carrier_status: CarrierStatus | None = None
    carrier_type: CarrierType | None = None


class PackageIndication(_Strict):
    """One indication: what the family is analysed for."""

    # Its name on the family page; by default the gene or region of its region of interest.
    label: Text | None = None
    # The region of interest: a gene (symbol, Ensembl or RefSeq ID) or a region (chr7:1000-2000).
    roi: Text | None = None
    inheritance_model: InheritanceModel | None = None
    # The embryos' donor stated to be without an XLR disorder: an egg donor who is not a carrier, or
    # a sperm donor who is unaffected.
    clear_donor: ClearDonor | None = None
    # The parent(s) whose condition the PGT tests for.
    affected_parents: list[Identifier] = Field(default_factory=list)
    # The relative(s) the risk haplotype is read from.
    indexes: list[Identifier] = Field(default_factory=list)
    # Each member's statuses for this indication's disorder, where the package states them.
    members: dict[Identifier, PackageIndicationStatuses] = Field(default_factory=dict)

    @field_validator("members")
    @classmethod
    def _stated(cls, members: dict[str, PackageIndicationStatuses]) -> dict[str, PackageIndicationStatuses]:
        """A member listed without any status is not listed: the package states nothing of it."""
        return {sample_id: statuses for sample_id, statuses in members.items() if statuses.model_dump(exclude_none=True)}


class PackageFamily(_Strict):
    family_id: Identifier
    # What the family is in CoGA for; a family made without one is a patient family.
    purpose: FamilyPurpose | None = None
    # What the family is analysed for, in order: the first is indication 1. The schema states the
    # most a family has; a package that names more is still read, so that the manifest's validation
    # refuses it (``manifest_indications_too_many``) and it can be corrected.
    indications: list[PackageIndication] = Field(
        default_factory=list, json_schema_extra={"maxItems": MAX_INDICATIONS}
    )


class PackageHpo(_Strict):
    present: list[HpoTerm] = Field(default_factory=list)
    absent: list[HpoTerm] = Field(default_factory=list)


class PackageMember(_Strict):
    """One member of the family: the only place the package describes them. ``father`` and
    ``mother`` are members; a member without data (a fetus) is listed too."""

    sample_id: Identifier
    sex: Sex
    father: Identifier | None = None
    mother: Identifier | None = None
    role: Role | None = None
    # Not given: unknown.
    clinical_status: ClinicalStatus | None = None
    carrier_status: CarrierStatus | None = None
    carrier_type: CarrierType | None = None
    # The sample's assay where it is not the family's (``nipt_cfdna`` for a maternal plasma) and
    # its capture panel.
    assay: Text | None = None
    assay_panel: Text | None = None
    # The tissue the sample's DNA was taken from (``sample_tissue``): one person's samples of
    # several tissues are members linked as the same individual, told apart by it.
    tissue: Tissue | None = None
    hpo: PackageHpo | None = None
    # Members this one is related to by an unknown degree (a PGT index on the mother's side).
    related_to: list[Identifier] = Field(default_factory=list)
    # Other samples of the same person: the plasma of the monogenic NIPT of the same pregnancy
    # under another sample ID, say. It may name a member of another analysis's package, which the
    # family must then hold when this package is imported.
    same_individual_as: list[Identifier] = Field(default_factory=list)


class PackageCouple(_Strict):
    partners: list[Identifier] = Field(min_length=2, max_length=2)
    # Why they are a couple: ``reproductive``, ``carrier screening``.
    context: Text | None = None


class PackageFile(_Strict):
    """A file of the package: its path in the folder, its size in bytes and, optionally, its
    checksum as the pipeline made it (SHA-256 preferred; MD5 read where a pipeline has only that).
    A file without one is still checked by its size, and CoGA computes its SHA-256 at the
    delivery's check, but the copy is then not checked against what the pipeline made (the owner's
    decision of 2026-11-11: optional, with a warning)."""

    model_config = ConfigDict(extra="forbid")

    path: PackagePath
    size: int = Field(ge=0)
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    md5: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")


class PackageQc(_Strict):
    status: QcStatus
    # The pipeline's QC report, a file of the package.
    report: PackagePath | None = None


class CogaPackage(_Strict):
    """``coga-package/1``. Every file holds ``schema``, ``status``, ``written_at`` and
    ``pipeline``; a complete one also ``COMPLETE_REQUIRED_FIELDS``. ``members``, ``couples``,
    ``datasets`` and ``pipeline_used_pedigree`` may be left out: CoGA then proposes them from the
    folder, as Discover does, and a person checks them before the import."""

    schema_: Literal["coga-package/1"] = Field(alias="schema")
    status: PackageStatus
    written_at: AwareDatetime
    pipeline: PackagePipeline
    project: Text | None = None
    assembly: Text | None = None
    analysis_type: AnalysisType | None = None
    # The pregnancy of a monogenic or a conventional NIPT (``PREGNANCY_ANALYSIS_TYPES``), which a
    # complete NIPT package names and no other package does: a family may hold several pregnancies
    # of one woman, each pregnancy's NIPT an analysis of its own. A monogenic and a conventional
    # NIPT that name the same pregnancy are one pregnancy.
    pregnancy_id: PregnancyId | None = None
    family: PackageFamily | None = None
    members: list[PackageMember] | None = None
    couples: list[PackageCouple] = Field(default_factory=list)
    # Each dataset's entry, as the manifest's ``datasets`` block holds it (docs/data-import.md,
    # "The manifest"); its paths are files of the package.
    datasets: dict[DatasetName, dict[str, Any]] | None = None
    # The datasets the pipeline computed with the pedigree or the members' sex (phasing with the
    # PED, a trio filter, APCAD): a change of either in CoGA does not change them.
    pipeline_used_pedigree: list[DatasetName] = Field(default_factory=list)
    files: list[PackageFile] | None = None
    qc: PackageQc | None = None
    # The laboratory's request the analysis answers: its number, without spaces.
    request_id: RequestNumber | None = None
    # The reference genome the run used (its FASTA's name).
    reference: Text | None = None
    notes: str | None = None
    # Kept with the package, never read.
    extra: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class PackageIssue:
    """What is wrong with a package file: a code, a sentence, and where (``members[2].sex``)."""

    code: str
    message: str
    location: str | None = None


@dataclass(frozen=True, slots=True)
class PackageRead:
    """A package file as read: its bytes' SHA-256 (None when there were none to read), the package
    (None when it is no valid ``coga-package/1`` file) and what is wrong with it. ``status`` is the
    file's own ``status`` wherever it is one of the format's, also in a file that breaks the format
    otherwise; ``payload`` the parsed object, when it is one CoGA can store."""

    sha256: str | None
    package: CogaPackage | None
    issues: list[PackageIssue] = field(default_factory=list)
    status: str | None = None
    payload: dict[str, Any] | None = None

    @property
    def offered(self) -> bool:
        """Whether the package is offered for import: its file says it is complete, or says no
        status the format knows (it is then offered with what is wrong with it)."""
        return self.status not in ("running", "failed")


class _DuplicateKey(ValueError):
    pass


def _object_without_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    keys = Counter(key for key, _ in pairs)
    twice = sorted(key for key, count in keys.items() if count > 1)
    if twice:
        raise _DuplicateKey(twice[0])
    return dict(pairs)


def _refuse_constant(name: str) -> Any:
    raise ValueError(name)


def _unstorable(value: Any) -> bool:
    """Whether a key or a string anywhere in the parsed file holds a NUL or a lone surrogate."""
    if isinstance(value, str):
        return manifest_text_problem(value) is not None
    if isinstance(value, dict):
        return any(_unstorable(key) or _unstorable(item) for key, item in value.items())
    if isinstance(value, list):
        return any(_unstorable(item) for item in value)
    return False


def _non_finite(value: Any) -> bool:
    if isinstance(value, float):
        return not math.isfinite(value)
    if isinstance(value, dict):
        return any(_non_finite(item) for item in value.values())
    if isinstance(value, list):
        return any(_non_finite(item) for item in value)
    return False


def _location(loc: tuple[int | str, ...]) -> str:
    text = ""
    for part in loc:
        if isinstance(part, int):
            text += f"[{part}]"
        else:
            text += f".{part}" if text else str(part)
    return text


def _validation_issues(error: ValidationError) -> list[PackageIssue]:
    issues: list[PackageIssue] = []
    for item in error.errors(include_url=False, include_input=False):
        location = _location(tuple(part for part in item["loc"] if part != "[key]"))
        message = str(item["msg"])
        if message.startswith("Value error, "):
            message = message[len("Value error, ") :]
        code = {
            "extra_forbidden": "package_field_unknown",
            "missing": "package_field_missing",
        }.get(str(item["type"]), "package_field_invalid")
        if code == "package_field_unknown":
            message = "the format has no such field; free information goes under extra"
        issues.append(PackageIssue(code, f"{location}: {message}", location))
    return issues


def read_coga_package(raw: bytes) -> PackageRead:
    """Read a package file's bytes. A file of another format, or one that is no JSON object, is
    no package; one that is but breaks the format is read with its issues."""
    digest = hashlib.sha256(raw).hexdigest()
    if len(raw) > PACKAGE_MAX_BYTES:
        return PackageRead(digest, None, [_too_large()])
    try:
        payload = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_object_without_duplicate_keys,
            parse_constant=_refuse_constant,
        )
    except _DuplicateKey:
        return PackageRead(
            digest, None, [PackageIssue("package_duplicate_key", f"{PACKAGE_FILE_NAME} gives a key twice in one object.")]
        )
    except (UnicodeDecodeError, ValueError):
        return PackageRead(digest, None, [PackageIssue("package_not_json", f"{PACKAGE_FILE_NAME} is no JSON text.")])
    if not isinstance(payload, dict):
        return PackageRead(digest, None, [PackageIssue("package_not_json", f"{PACKAGE_FILE_NAME} is no JSON object.")])
    written_status = payload.get("status")
    status = written_status if written_status in literal_values(PackageStatus) else None
    # A NUL or a lone surrogate (JSON escapes can carry both) is no text Postgres stores.
    if _unstorable(payload):
        return PackageRead(
            digest,
            None,
            [PackageIssue("package_unstorable_text", f"{PACKAGE_FILE_NAME} holds a NUL or a lone surrogate.")],
            status,
        )
    # A number too large for a float reads as infinity, which no stored JSON holds.
    if _non_finite(payload):
        return PackageRead(
            digest,
            None,
            [PackageIssue("package_number_invalid", f"{PACKAGE_FILE_NAME} holds a number out of range.")],
            status,
        )
    if payload.get("schema") != PACKAGE_SCHEMA:
        return PackageRead(
            digest,
            None,
            [PackageIssue("package_schema_unknown", f"{PACKAGE_FILE_NAME} is not of the format {PACKAGE_SCHEMA}.")],
            status,
            payload,
        )
    try:
        package = CogaPackage.model_validate(payload)
    except ValidationError as error:
        return PackageRead(digest, None, _validation_issues(error), status, payload)
    return PackageRead(digest, package, package_issues(package), status, payload)


def _too_large() -> PackageIssue:
    return PackageIssue("package_too_large", f"{PACKAGE_FILE_NAME} is larger than {PACKAGE_MAX_BYTES // (1024 * 1024)} MB.")


def read_package_file(folder: Path) -> PackageRead:
    """Read ``coga-package.json`` in the package folder ``folder``: a regular file, never a link,
    never more than ``PACKAGE_MAX_BYTES``."""
    path = folder / PACKAGE_FILE_NAME
    try:
        info = os.lstat(path)
    except OSError:
        return PackageRead(None, None, [PackageIssue("package_missing", f"The folder holds no {PACKAGE_FILE_NAME}.")])
    if not stat.S_ISREG(info.st_mode):
        return PackageRead(
            None, None, [PackageIssue("package_not_a_file", f"{PACKAGE_FILE_NAME} is a link or no regular file, and is not read.")]
        )
    if info.st_size > PACKAGE_MAX_BYTES:
        return PackageRead(None, None, [_too_large()])
    try:
        # Opened without following a link: one put in the file's place after the look above is
        # not read.
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(descriptor, "rb") as handle:
            raw = handle.read(PACKAGE_MAX_BYTES + 1)
    except OSError:
        return PackageRead(None, None, [PackageIssue("package_unreadable", f"{PACKAGE_FILE_NAME} could not be read.")])
    return read_coga_package(raw)


def _duplicates(values: list[str]) -> list[str]:
    return sorted(value for value, count in Counter(values).items() if count > 1)


def package_issues(package: CogaPackage) -> list[PackageIssue]:
    """What the schema cannot say: the fields a complete file needs, and that every member,
    file and dataset the file names is one it describes."""
    issues: list[PackageIssue] = []
    if package.status == "complete":
        for name in COMPLETE_REQUIRED_FIELDS:
            if getattr(package, name) in (None, []):
                issues.append(PackageIssue("package_field_missing", f"{name}: a complete package needs it", name))

    issues.extend(_pregnancy_issues(package))
    issues.extend(_pgt_model_issues(package))

    if package.files is not None:
        paths = [entry.path for entry in package.files]
        for path in _duplicates(paths):
            issues.append(PackageIssue("package_file_listed_twice", f"files: {path} is listed twice", "files"))
        if PACKAGE_FILE_NAME in paths:
            issues.append(
                PackageIssue("package_lists_itself", f"files: {PACKAGE_FILE_NAME} cannot list itself", "files")
            )

    members = package.members
    if members is None:
        if package.couples:
            issues.append(PackageIssue("package_members_missing", "couples: name the members to link them", "couples"))
    else:
        issues.extend(_member_issues(package, members))

    if package.datasets is not None:
        for name in package.pipeline_used_pedigree:
            if name not in package.datasets:
                issues.append(
                    PackageIssue(
                        "package_dataset_unknown",
                        f"pipeline_used_pedigree: {name} is no dataset of the package",
                        "pipeline_used_pedigree",
                    )
                )
    return issues


def _pregnancy_issues(package: CogaPackage) -> list[PackageIssue]:
    """A complete monogenic or conventional NIPT package names its pregnancy (``pregnancy_id``),
    and a package of any other analysis names none."""
    if package.analysis_type is None:
        return []
    if is_pregnancy_analysis_type(package.analysis_type):
        if package.pregnancy_id is None and package.status == "complete":
            return [
                PackageIssue(
                    "package_pregnancy_missing",
                    f"pregnancy_id: a {package.analysis_type} package names the pregnancy it is of",
                    "pregnancy_id",
                )
            ]
        return []
    if package.pregnancy_id is not None:
        return [
            PackageIssue(
                "package_pregnancy_not_nipt",
                "pregnancy_id: only a monogenic_nipt or conventional_nipt package names a pregnancy",
                "pregnancy_id",
            )
        ]
    return []


def _pgt_model_issues(package: CogaPackage) -> list[PackageIssue]:
    """A complete PGT package names each indication's inheritance model: its embryo calls read
    it, and none is assumed."""
    if package.status != "complete" or package.analysis_type != "pgt" or package.family is None:
        return []
    return [
        PackageIssue(
            "package_indication_model_missing",
            f"family.indications[{position}].inheritance_model: a pgt package names each indication's "
            "inheritance model, which its embryo calls read",
            f"family.indications[{position}].inheritance_model",
        )
        for position, indication in enumerate(package.family.indications)
        if indication.inheritance_model is None
    ]


def _same_individual_issues(member: PackageMember, here: str, known: dict[str, PackageMember]) -> list[PackageIssue]:
    """A member's ``same_individual_as``: not itself, each once, and, for one this package lists,
    not its parent or relative and of no other known sex. A sample is named as its ID is written:
    one that differs from a member's ID only in case is refused. One the package does not list is
    checked against the family when the package is imported."""
    location = f"{here}.same_individual_as"
    issues = [
        PackageIssue("package_same_individual_twice", f"{location}: {sample_id} is named twice", location)
        for sample_id in _duplicates(member.same_individual_as)
    ]
    by_case = {sample_id.lower(): sample_id for sample_id in known}
    for other_id in dict.fromkeys(member.same_individual_as):
        other = known.get(other_id)
        if other_id == member.sample_id:
            message = "a sample is not linked to itself"
        elif other is None and other_id.lower() in by_case:
            message = f"{other_id} differs from member {by_case[other_id.lower()]} only in case"
        elif other is None:
            continue
        elif other_id in (member.father, member.mother) or member.sample_id in (other.father, other.mother):
            message = f"{other_id} is also recorded as a parent or child of {member.sample_id}"
        elif other_id in member.related_to or member.sample_id in other.related_to:
            message = f"{other_id} is also recorded as a relative of {member.sample_id}"
        elif "unknown" not in (member.sex, other.sex) and member.sex != other.sex:
            message = f"{other_id} is {other.sex}, {member.sample_id} {member.sex}"
        else:
            continue
        issues.append(PackageIssue("package_same_individual_invalid", f"{location}: {message}", location))
    return issues


def _member_issues(package: CogaPackage, members: list[PackageMember]) -> list[PackageIssue]:
    issues: list[PackageIssue] = []
    sample_ids = [member.sample_id for member in members]
    for sample_id in _duplicates(sample_ids):
        issues.append(PackageIssue("package_member_twice", f"members: {sample_id} is listed twice", "members"))
    known = {member.sample_id: member for member in members}

    def unknown(location: str, sample_id: str) -> None:
        issues.append(PackageIssue("package_member_unknown", f"{location}: {sample_id} is no member", location))

    for position, member in enumerate(members):
        here = f"members[{position}]"
        for parent, sex in (("father", "female"), ("mother", "male")):
            parent_id = getattr(member, parent)
            if parent_id is None:
                continue
            if parent_id == member.sample_id:
                issues.append(
                    PackageIssue("package_member_own_parent", f"{here}.{parent}: a member is not its own parent", f"{here}.{parent}")
                )
            elif parent_id not in known:
                unknown(f"{here}.{parent}", parent_id)
            elif known[parent_id].sex == sex:
                issues.append(
                    PackageIssue(
                        "package_parent_sex",
                        f"{here}.{parent}: {parent_id} is {sex}",
                        f"{here}.{parent}",
                    )
                )
        for related in member.related_to:
            if related == member.sample_id:
                issues.append(
                    PackageIssue(
                        "package_member_own_relative", f"{here}.related_to: a member is not its own relative", f"{here}.related_to"
                    )
                )
            elif related not in known:
                unknown(f"{here}.related_to", related)
        issues.extend(_same_individual_issues(member, here, known))

    for position, couple in enumerate(package.couples):
        here = f"couples[{position}]"
        if couple.partners[0] == couple.partners[1]:
            issues.append(PackageIssue("package_couple_invalid", f"{here}: a couple is two members", here))
        for partner in couple.partners:
            if partner not in known:
                unknown(f"{here}.partners", partner)

    for position, indication in enumerate(package.family.indications if package.family is not None else []):
        here = f"family.indications[{position}]"
        for name, sample_ids in (
            ("affected_parents", indication.affected_parents),
            ("indexes", indication.indexes),
            ("members", list(indication.members)),
        ):
            for sample_id in sample_ids:
                if sample_id not in known:
                    unknown(f"{here}.{name}", sample_id)

    for name, entry in (package.datasets or {}).items():
        per_sample = entry.get("per_sample")
        if isinstance(per_sample, dict):
            for sample_id in per_sample:
                if sample_id not in known:
                    unknown(f"datasets.{name}.per_sample", str(sample_id))
    return issues


def coga_package_json_schema() -> dict[str, Any]:
    """The JSON Schema of ``coga-package/1`` (draft 2020-12), with what a complete file needs."""
    schema = CogaPackage.model_json_schema(by_alias=True, mode="validation")
    schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "coga-package-1.schema.json",
        **schema,
    }
    schema["title"] = PACKAGE_SCHEMA
    schema["description"] = (
        "The package file a pipeline writes into a package folder for CoGA to import "
        "(docs/coga-package.md). Only a file whose status is complete is offered for import. "
        "CoGA also checks what a schema cannot say: that every member, file and dataset named "
        "is one the file describes, and the ID rule in full."
    )
    schema["allOf"] = [
        {
            "if": {"properties": {"status": {"const": "complete"}}, "required": ["status"]},
            "then": {
                "required": list(COMPLETE_REQUIRED_FIELDS),
                "properties": {
                    name: {"not": {"type": "null"}} for name in COMPLETE_REQUIRED_FIELDS
                }
                | {"files": {"type": "array", "minItems": 1}},
            },
        },
        # A complete NIPT package names its pregnancy.
        {
            "if": {
                "properties": {
                    "status": {"const": "complete"},
                    "analysis_type": {"enum": list(PREGNANCY_ANALYSIS_TYPES)},
                },
                "required": ["status", "analysis_type"],
            },
            "then": {"required": ["pregnancy_id"], "properties": {"pregnancy_id": {"type": "string"}}},
        },
        # A package of any other analysis names none.
        {
            "if": {
                "properties": {"analysis_type": {"type": "string", "not": {"enum": list(PREGNANCY_ANALYSIS_TYPES)}}},
                "required": ["analysis_type"],
            },
            "then": {"properties": {"pregnancy_id": {"type": "null"}}},
        },
        # A complete PGT package names each indication's inheritance model.
        {
            "if": {
                "properties": {"status": {"const": "complete"}, "analysis_type": {"const": "pgt"}},
                "required": ["status", "analysis_type"],
            },
            "then": {
                "properties": {
                    "family": {
                        "properties": {
                            "indications": {
                                "items": {
                                    "required": ["inheritance_model"],
                                    "properties": {"inheritance_model": {"not": {"type": "null"}}},
                                }
                            }
                        }
                    }
                }
            },
        },
    ]
    return schema


def package_document(package: CogaPackage) -> dict[str, Any]:
    """The package as CoGA keeps it: JSON, its fields by their names in the format, none that is
    unset."""
    return package.model_dump(mode="json", by_alias=True, exclude_none=True)


def package_document_sha256(document: dict[str, Any]) -> str:
    """The SHA-256 of a kept package: of its JSON with sorted keys and no spaces, so the same
    package always has the same digest."""
    text = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def coga_package_json_schema_text() -> str:
    """The JSON Schema as docs/schemas/coga-package-1.schema.json holds it."""
    return json.dumps(coga_package_json_schema(), indent=2, ensure_ascii=False) + "\n"


def literal_values(alias: Any) -> tuple[str, ...]:
    """The values of one of the ``Literal`` aliases above, for the tests that hold them to the
    sets the import reads."""
    return tuple(get_args(alias))


# Written by a file browser, never by a pipeline, and the package file itself (and its temporary
# name while it is written): not reported as unlisted.
_IGNORED_NAMES = frozenset({".DS_Store", "Thumbs.db", "desktop.ini", PACKAGE_FILE_NAME})
_IGNORED_PREFIXES = ("._", f".{PACKAGE_FILE_NAME}")


@dataclass(slots=True)
class FileCheck:
    """A folder checked against its package file's ``files``: the issues that keep it from import
    (``location``: the file's path), whether the copy is still running (``incomplete``: a file
    missing or of another size), the files present that the package file does not list, each
    listed file's SHA-256 as computed, and the listed files the package file gives no checksum
    for (``without_checksum``: their SHA-256 is CoGA's alone, not checked against the pipeline's)."""

    issues: list[PackageIssue] = field(default_factory=list)
    incomplete: bool = False
    unlisted: list[str] = field(default_factory=list)
    sha256: dict[str, str] = field(default_factory=dict)
    without_checksum: list[str] = field(default_factory=list)


def _path_in_folder(folder: Path, written: str) -> bool:
    """Whether the listed path ``written`` (one the format allows) stays in the folder once its
    links are followed."""
    resolved = os.path.realpath(folder / PurePosixPath(written))
    return resolved.startswith(os.path.realpath(folder) + os.sep)


def _checksums(path: Path, *, md5: bool) -> tuple[str, str | None]:
    """The file's SHA-256, and its MD5 when asked, in one read."""
    sha256_digest = hashlib.sha256()
    md5_digest = hashlib.md5(usedforsecurity=False) if md5 else None
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(8 * 1024 * 1024), b""):
            sha256_digest.update(block)
            if md5_digest is not None:
                md5_digest.update(block)
    return sha256_digest.hexdigest(), md5_digest.hexdigest() if md5_digest is not None else None


def _folder_files(folder: Path) -> list[str]:
    """Every regular file in the package folder, as a path in it, but those a file browser writes
    and the package file itself; links are not followed."""
    found: list[str] = []
    pending = [(folder, "")]
    seen = 0
    while pending:
        current, relative = pending.pop()
        try:
            with os.scandir(current) as listing:
                entries = list(listing)
        except OSError:
            continue
        for entry in entries:
            if entry.name in _IGNORED_NAMES or entry.name.startswith(_IGNORED_PREFIXES):
                continue
            seen += 1
            if seen > PACKAGE_FINGERPRINT_MAX_ENTRIES:
                raise PackageFolderTooLarge(PACKAGE_FINGERPRINT_MAX_ENTRIES)
            path = f"{relative}/{entry.name}" if relative else entry.name
            try:
                if entry.is_dir(follow_symlinks=False):
                    pending.append((Path(entry.path), path))
                elif entry.is_file(follow_symlinks=False):
                    found.append(path)
            except OSError:
                continue
    return sorted(found)


def check_package_files(folder: Path, files: Iterable[PackageFile], *, checksums: bool) -> FileCheck:
    """Check the package folder ``folder`` against the files its package file lists (paths the
    format allows, each listed once: ``package_issues``); with ``checksums`` each file is read once:
    its SHA-256 is compared with the package file's, or its MD5 when the file gives only that, and
    kept; a file the package file gives no checksum for has its SHA-256 computed and kept, and is
    named in ``without_checksum``. Without ``checksums``, only paths and sizes are compared (a
    cheap look whether the copy has finished)."""
    check = FileCheck()
    listed: dict[str, PackageFile] = {}
    for entry in files:
        if not _path_in_folder(folder, entry.path):
            check.issues.append(
                PackageIssue("file_outside", f"A file {PACKAGE_FILE_NAME} lists leads out of the package folder.", entry.path)
            )
            continue
        listed.setdefault(entry.path, entry)
    for path, entry in sorted(listed.items()):
        try:
            info = os.lstat(folder / path)
        except OSError:
            check.incomplete = True
            check.issues.append(PackageIssue("file_missing", f"A file {PACKAGE_FILE_NAME} lists is not in the folder yet.", path))
            continue
        if not stat.S_ISREG(info.st_mode):
            check.issues.append(PackageIssue("file_not_regular", f"A file {PACKAGE_FILE_NAME} lists is a link or a folder.", path))
            continue
        if info.st_size != entry.size:
            check.incomplete = True
            check.issues.append(
                PackageIssue(
                    "file_size_differs", f"A file has another size than {PACKAGE_FILE_NAME} lists: the copy may still run.", path
                )
            )
            continue
        if not checksums:
            continue
        try:
            sha256, md5 = _checksums(folder / path, md5=entry.sha256 is None and entry.md5 is not None)
        except OSError:
            check.issues.append(PackageIssue("file_unreadable", f"A file {PACKAGE_FILE_NAME} lists could not be read.", path))
            continue
        if entry.sha256 is None and entry.md5 is None:
            check.without_checksum.append(path)
        elif (entry.sha256 is not None and sha256 != entry.sha256) or (entry.sha256 is None and md5 != entry.md5):
            check.issues.append(
                PackageIssue(
                    "file_checksum_differs",
                    f"A file's checksum differs from the one in {PACKAGE_FILE_NAME}: the copy is not what the pipeline made.",
                    path,
                )
            )
            continue
        check.sha256[path] = sha256
    present = set(_folder_files(folder))
    check.unlisted = sorted(present - set(listed))
    return check


@dataclass(slots=True)
class UnlistedRead:
    """Files of a package folder its package file does not list, read for CoGA to list them:
    each file read (``listed``: its entry in ``files``, with its size and no checksum, as the
    pipeline gave none) with its SHA-256, and the paths that are no regular file in the folder, or
    could not be read (``unreadable``)."""

    listed: list[PackageFile] = field(default_factory=list)
    sha256: dict[str, str] = field(default_factory=dict)
    unreadable: list[str] = field(default_factory=list)


def read_unlisted_files(folder: Path, paths: Iterable[str]) -> UnlistedRead:
    """Read the files ``paths`` of the package folder ``folder``, which its package file does not
    list, once each: its size and SHA-256. A path the format does not allow, that leads out of the
    folder, or that is a link, a folder or a file that cannot be read is ``unreadable``."""
    read = UnlistedRead()
    for path in sorted(set(paths)):
        try:
            if not _path_in_folder(folder, path):
                raise OSError(path)
            info = os.lstat(folder / path)
            if not stat.S_ISREG(info.st_mode):
                raise OSError(path)
            entry = PackageFile(path=path, size=info.st_size)
            sha256, _md5 = _checksums(folder / path, md5=False)
        except (OSError, ValueError):  # a ValidationError is a ValueError: a path the format refuses
            read.unreadable.append(path)
            continue
        read.listed.append(entry)
        read.sha256[path] = sha256
    return read
