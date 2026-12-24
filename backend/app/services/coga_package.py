"""The package file a pipeline writes into a package folder, ``coga-package.json``: its format.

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

``CogaPackage`` is the format; ``coga_package_json_schema`` is its JSON Schema, which a pipeline
can check the file against before writing it (``docs/schemas/coga-package-1.schema.json``, written
by ``scripts/generate-json-schemas.py``). Three modules read and check a package file:

- ``coga_package_reader`` reads the file from a package folder;
- ``coga_package_issues`` checks what the schema cannot say;
- ``coga_package_files`` checks the folder against the files the package file lists.

What the package says against CoGA (the project, the family) is checked by the import watcher
(``import_watcher``).
"""

from __future__ import annotations

import hashlib
import json
from typing import Annotated, Any, Literal, get_args

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from ..schemas.causal_variants import MAX_CAUSAL_VARIANTS, CarrierTest, CausalVariant
from ..schemas.families import RequestNumber
from ..schemas.pregnancy import StatedPregnancyFacts
from .family_analysis_types import PREGNANCY_ANALYSIS_TYPES, PREGNANCY_ID_MAX_LENGTH, pregnancy_id_problem
from .family_identifiers import identifier_problem
from .family_indications import MAX_INDICATIONS
from .sample_tissue import Tissue

PACKAGE_FILE_NAME = "coga-package.json"
PACKAGE_SCHEMA = "coga-package/1"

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
    # The test the carrier status rests on: which of the indication's causal variants, and its report.
    carrier_test: CarrierTest | None = None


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
    # The causal variant(s) of the disorder, in order: the first is causal variant 1.
    causal_variants: list[CausalVariant] = Field(default_factory=list, max_length=MAX_CAUSAL_VARIANTS)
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
    # Why they are a couple (``reproductive``, ``carrier screening``), and whether they are related
    # (``consanguineous``, ``related``), which the PGT calls count (``haplotype_pedigree.marks_related``).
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
    # What the request says of that pregnancy at the sampling, a NIPT package's only
    # (``analysis_pregnancy``).
    pregnancy_facts: StatedPregnancyFacts | None = None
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
        # A package of any other analysis names none, and states nothing of one.
        {
            "if": {
                "properties": {"analysis_type": {"type": "string", "not": {"enum": list(PREGNANCY_ANALYSIS_TYPES)}}},
                "required": ["analysis_type"],
            },
            "then": {"properties": {"pregnancy_id": {"type": "null"}, "pregnancy_facts": {"type": "null"}}},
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


def literal_values(alias: Any) -> tuple[str, ...]:
    """The values of one of the ``Literal`` aliases above."""
    return tuple(get_args(alias))
