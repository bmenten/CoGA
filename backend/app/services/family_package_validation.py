from __future__ import annotations

from contextlib import suppress
import csv
import json
from pathlib import Path
from typing import Any, Literal
import zlib

from fastapi import HTTPException
from pydantic import ValidationError
import yaml

from ..core.coga_logging import error_text
from ..schemas import (
    FamilyImportDatasetSummary,
    FamilyImportValidationIssue,
    FamilyPackageValidationOut,
)
from .hpo_service import (
    HpoAnnotationImportIssue,
    HpoAnnotationImportRow,
    parse_hpo_tsv_path,
    parse_manifest_inline_hpo,
)

from .family_package_common import CORE_DATASETS, HAPLOTYPE_ORIGIN_ROLES, IDENTIFIER_ISSUE_CODES, LONG_READ_DATASET_ROLES, MANIFEST_KEPT_IN_COGA, PCF_ROLE_KEYS, QC_FAMILY_ROLES, UNREADABLE_FILE_ERRORS, FamilyPackageBundle, ManifestDataset, PackageManifest, PackageVcfRead, PackageVcfReader, ParsedPed, SUPPORTED_DATASETS, _display_path, _is_uncompressed_vcf, _issue, _package_path_or_none, _resolve_package_path, _unreadable_reason, _vcf_index_candidates, family_id_issue, manifest_text_problem, manifest_text_sha256, read_package_vcf_whole, unreadable_vcf_issue, UnreadableVcf, VcfSampleColumnError, vcf_holds_a_data_line, vcf_sample_alias_map, whole_package_text_handle
from .family_package_manifest import _manifest_added_member_entries, _manifest_added_ped_rows, _manifest_derived_statuses, _manifest_pgt_metadata, _manifest_relationship_issues, _manifest_roi_value, _normalize_manifest_samples, _parse_ped_text_strict
from .family_package_fingerprint import PackageFingerprint, PackageFolderTooLarge, package_fingerprint
from .family_package_mito_table import MitoTable, mito_sample_calls, read_mito_table
from .family_package_pgt import pgt_roi_phasing_issue
from .family_package_source import _ensure_authorized_package_path, manifest_parse_problem, package_folder_link_issues, package_folder_path, parse_manifest_text
from .family_package_nipt import nipt_vcf_column_issue
from .ccnv_output import CcnvOutputError, ccnv_vcf_header_problems
from .family_package_ccnv import CCNV_DATASET, ccnv_entry_paths, ccnv_sample_issues, check_ccnv_track_header, read_ccnv_qc_file, read_ccnv_vcf_header
from .nipt import CONVENTIONAL_NIPT_ANALYSIS_TYPE, MONOGENIC_NIPT_ANALYSIS_TYPE
from .family_analysis_types import PREGNANCY_ANALYSIS_TYPES, is_pregnancy_analysis_type, pregnancy_id_problem
from .family_identifiers import visible
from .small_variant_callsets import is_callset_name, is_direct_callset, is_family_vcf_callset
from .nipt_target_coverage import target_table_missing_columns
from .coverage_content import COVERAGE_CONTENT_KEY, DECLARED_COVERAGE_CONTENTS


def _add_missing_optional_dataset_warnings(
    warnings: list[FamilyImportValidationIssue],
    summaries: list[FamilyImportDatasetSummary],
    present_datasets: set[str],
) -> None:
    for dataset_type in SUPPORTED_DATASETS:
        if dataset_type in present_datasets:
            continue
        # Every supported dataset still gets a "skipped" summary row so the import
        # report shows the full dataset table, but only the datasets a package is
        # actually expected to carry raise a warning. Assay-specific ones (PGT's
        # apcad/pcf, the long-read cnv/mito/qc/…) are absent by design in most
        # packages, and warning on each of them buries the real warnings.
        if dataset_type in CORE_DATASETS:
            warnings.append(
                _issue(
                    "optional_dataset_missing",
                    f"Optional dataset '{dataset_type}' is not present in the manifest",
                    dataset=dataset_type,
                )
            )
        summaries.append(
            FamilyImportDatasetSummary(
                dataset_type=dataset_type,
                enabled=False,
                status="skipped",
                message="Optional dataset not present in manifest",
            )
        )


def _require_file(
    *,
    root: Path,
    dataset_type: str,
    value: str | None,
    field_name: str,
    errors: list[FamilyImportValidationIssue],
    files: list[str],
    sample_id: str | None = None,
) -> Path | None:
    """Resolve a manifest path and require the file."""
    path = _resolve_package_path(root, value)
    if path is None:
        errors.append(
            _issue(
                "dataset_missing_path",
                f"Dataset '{dataset_type}' is missing required path '{field_name}'",
                dataset=dataset_type,
                sample_id=sample_id,
            )
        )
        return None
    files.append(_display_path(root, path))
    if not path.is_file():
        errors.append(
            _issue(
                "dataset_file_missing",
                f"Referenced file does not exist for '{dataset_type}': {_display_path(root, path)}",
                dataset=dataset_type,
                sample_id=sample_id,
                path=path,
            )
        )
    return path


def _validate_vcf_index(
    *,
    root: Path,
    dataset_type: str,
    vcf_path: Path | None,
    index_value: str | None,
    errors: list[FamilyImportValidationIssue],
    files: list[str],
) -> None:
    if vcf_path is None:
        return
    if index_value:
        _require_file(
            root=root,
            dataset_type=dataset_type,
            value=index_value,
            field_name="index",
            errors=errors,
            files=files,
        )
        return
    for candidate in _vcf_index_candidates(vcf_path):
        if candidate.is_file():
            files.append(_display_path(root, candidate))
            return
    errors.append(
        _issue(
            "dataset_vcf_index_missing",
            f"VCF dataset '{dataset_type}' is missing an index file (.tbi/.csi/.idx)",
            dataset=dataset_type,
            path=vcf_path,
        )
    )


def _note_family_vcf_index(
    *,
    root: Path,
    dataset_type: str,
    vcf_path: Path | None,
    index_value: str | None,
    errors: list[FamilyImportValidationIssue],
    files: list[str],
) -> None:
    """The index of a family VCF the import reads without one (APCAD, the phased
    haplotypes): required when the dataset declares it, else listed when one lies beside
    the VCF."""
    if index_value:
        _require_file(
            root=root,
            dataset_type=dataset_type,
            value=index_value,
            field_name="index",
            errors=errors,
            files=files,
        )
    elif vcf_path is not None:
        for candidate in _vcf_index_candidates(vcf_path):
            if candidate.is_file():
                files.append(_display_path(root, candidate))
                break


def _warn_file_without_a_record(
    *,
    root: Path,
    dataset_type: str,
    path: Path | None,
    warnings: list[FamilyImportValidationIssue] | None,
    sample_id: str | None = None,
    read: PackageVcfRead | None = None,
) -> None:
    """A warning for a data file with nothing after its header, which the import refuses: it
    fails the dataset with the stored data as it was. A VCF is told by its whole read
    (``read``, from ``_whole_vcf_or_refusal``, which refuses one it cannot read); another file
    (a BED, an APCAD file read as one) is read here up to its first line after its header, and
    one that cannot be read so is left to the import, which says what is wrong with it."""
    if warnings is None or path is None or not path.is_file():
        return
    if read is not None:
        if read.holds_a_line:
            return
    else:
        try:
            if vcf_holds_a_data_line(path):
                return
        except (OSError, EOFError, ValueError, zlib.error):
            return
    of_sample = f" of {sample_id}" if sample_id else ""
    warnings.append(
        _issue(
            "dataset_file_without_record",
            f"The '{dataset_type}' file{of_sample} ({_display_path(root, path)}) holds nothing after "
            "its header: the import will fail the dataset and keep its stored data as it was",
            dataset=dataset_type,
            sample_id=sample_id,
            path=path,
        )
    )


# The per-sample datasets whose required file the import refuses when it holds no record
#: a sample's TRGT VCF, NeedlR VCF and chrM VCF. A HiFiCNV VCF or a chrM SV VCF
# without a call is a result, and neither is warned of.
_RECORD_REQUIRED_DATASETS = frozenset({"repeats_trgt", "sv_needlr", "mito"})

# What a refusal calls a dataset's family VCF.
_FAMILY_VCF_LABELS = {
    "snv": "The SNV family VCF",
    "sv_needlr": "The NeedlR family VCF",
    "repeats_trgt": "The TRGT family VCF",
}

# The VCFs of a sample's entry the validation reads whole, by dataset and role, with what a
# refusal calls each ({sample} the entry's sample).
_SAMPLE_VCF_LABELS = {
    ("sv_needlr", "vcf"): "The NeedlR file of {sample}",
    ("repeats_trgt", "file"): "The TRGT VCF of {sample}",
    ("mito", "vcf"): "The chrM VCF of {sample}",
    ("mito", "sv_vcf"): "The chrM SV VCF of {sample}",
    ("cnv", "vcf"): "The CNV VCF of {sample}",
}


def _validate_family_vcf_dataset(
    *,
    root: Path,
    dataset_type: str,
    dataset: ManifestDataset,
    ped_sample_ids: set[str],
    errors: list[FamilyImportValidationIssue],
    warnings: list[FamilyImportValidationIssue] | None = None,
) -> FamilyImportDatasetSummary:
    files: list[str] = []
    before = len(errors)
    vcf_path = _require_file(
        root=root,
        dataset_type=dataset_type,
        value=dataset.family_vcf,
        field_name="family_vcf",
        errors=errors,
        files=files,
    )
    # Read whole as the import reads it, before anything is written: one it cannot read whole
    # is refused by name. Every dataset read through here (snv, sv_needlr, repeats_trgt)
    # refuses a family VCF without a record.
    read = _whole_vcf_or_refusal(
        root, vcf_path, dataset=dataset_type, label=_FAMILY_VCF_LABELS[dataset_type], errors=errors
    )
    if read is not None:
        _warn_file_without_a_record(
            root=root, dataset_type=dataset_type, path=vcf_path, warnings=warnings, read=read
        )
    # An uncompressed .vcf without a declared index is accepted for every
    # family-VCF dataset (the small-variant loader reads plain text and needs no
    # tabix index); a .gz still requires its index.
    index_optional = (
        vcf_path is not None
        and _is_uncompressed_vcf(vcf_path)
        and not dataset.index
    )
    if not index_optional:
        _validate_vcf_index(
            root=root,
            dataset_type=dataset_type,
            vcf_path=vcf_path,
            index_value=dataset.index,
            errors=errors,
            files=files,
        )
    if dataset_type == "snv" and dataset.annotation_tsv:
        _require_file(
            root=root,
            dataset_type=dataset_type,
            value=dataset.annotation_tsv,
            field_name="annotation_tsv",
            errors=errors,
            files=files,
        )
    if dataset_type == "snv":
        _check_snv_callset_named(dataset, vcf_path, errors)
        if read is not None:
            _check_snv_columns_one_sample_each(dataset, read.columns, ped_sample_ids, errors)
    return FamilyImportDatasetSummary(
        dataset_type=dataset_type,
        enabled=True,
        status="error" if len(errors) > before else "valid",
        files=list(dict.fromkeys(files)),
    )


def _check_snv_columns_one_sample_each(
    dataset: ManifestDataset,
    columns: list[str],
    ped_sample_ids: set[str],
    errors: list[FamilyImportValidationIssue],
) -> None:
    """Refuse an SNV family VCF whose columns do not each resolve to a sample of their own:
    the import would store one person's genotypes as another's."""
    extra = dataset.model_extra or {}
    try:
        vcf_sample_alias_map(
            columns, ped_sample_ids, declared=extra.get("vcf_sample") or extra.get("sample_name")
        )
    except VcfSampleColumnError as refused:
        errors.append(_issue("dataset_vcf_sample_shared", f"The SNV family VCF: {error_text(refused)}", dataset="snv"))


def _check_snv_callset_named(
    dataset: ManifestDataset, vcf_path: Path | None, errors: list[FamilyImportValidationIssue]
) -> None:
    """A family VCF of small variants is stored under its caller's name
    (small_variant_callsets.py): the dataset's ``source_format``, a callset's name, or with
    ``auto`` the caller the VCF header names, or imputed genotypes. One whose caller neither
    names is refused before anything is written; a file that cannot be read is said by the
    checks of its own."""
    source_format = str((dataset.model_extra or {}).get("source_format") or "auto")
    if source_format != "auto":
        if not is_callset_name(source_format):
            errors.append(
                _issue(
                    "dataset_callset_invalid",
                    "The SNV dataset's source_format names its caller in lower-case letters, digits "
                    "and underscores (haplotypecaller, deepvariant, clair3, glimpse2…)",
                    dataset="snv",
                )
            )
        elif not is_family_vcf_callset(source_format):
            errors.append(
                _issue(
                    "dataset_callset_invalid",
                    f"The SNV dataset's family VCF cannot be stored as '{source_format}': a family VCF "
                    "holds a caller's direct calls (named by its caller) or GLIMPSE2's imputed "
                    "genotypes (glimpse2). The mtDNA calls, a monogenic NIPT's calls and SHAPEIT's "
                    "phased markers are read by rules of their own.",
                    dataset="snv",
                )
            )
        return
    if vcf_path is None:
        return
    # Imported here: the loader imports the package modules this one is read by.
    from fastapi import UploadFile

    from .variant_upload_service import UnnamedCallerHTTPError, _detect_small_variant_format_from_upload

    try:
        with vcf_path.open("rb") as handle:
            _detect_small_variant_format_from_upload(UploadFile(file=handle, filename=vcf_path.name), "auto")
    except UnnamedCallerHTTPError as refused:
        errors.append(_issue("dataset_callset_unnamed", str(refused.detail), dataset="snv"))
    except Exception:  # noqa: BLE001 - a file that cannot be read is said by its own checks
        return


def _whole_vcf_or_refusal(
    root: Path,
    path: Path | None,
    *,
    dataset: str,
    label: str,
    errors: list[FamilyImportValidationIssue],
    sample_id: str | None = None,
) -> PackageVcfRead | None:
    """A package VCF read whole, to its end, by the import's readers of the dataset's files
    (``read_package_vcf_whole``, ``_VCF_READERS``), before the import writes anything; None
    when there is no file here to read, or when it cannot be read whole: a gzip file cut
    short or damaged, a BGZF file without its end-of-file block, wherever it was cut, a file
    named ``.gz`` that is not gzip, one whose last record is cut short, one larger than the
    import reads. Such a file is refused by name in ``errors`` (``dataset_vcf_unreadable``,
    ``dataset_vcf_record_cut``, ``dataset_vcf_too_large``, naming ``sample_id`` where given),
    never by the error's text, which can quote the file."""
    if path is None or not path.is_file():
        return None
    try:
        return read_package_vcf_whole(path, label=label, readers=_VCF_READERS[dataset])
    except UnreadableVcf as refused:
        errors.append(unreadable_vcf_issue(root, refused, dataset=dataset, sample_id=sample_id))
        return None


# The import's readers of each dataset's VCFs (``PackageVcfReader``), with which the validation
# reads each whole: the small-variant loader's for the SNV files and the phased family VCF; the
# whole-text read for NeedlR, TRGT and HiFiCNV VCFs; both for a chrM VCF, which the import
# checks whole before the loader stores it (and its chrM SV VCF, read so too); the track reader
# for an APCAD VCF.
_VCF_READERS: dict[str, tuple[PackageVcfReader, ...]] = {
    "snv": ("loader",),
    "haplotypes": ("loader",),
    "sv_needlr": ("text",),
    "repeats_trgt": ("text",),
    "cnv": ("text",),
    "mito": ("text", "loader"),
    "apcad": ("track",),
}


def _sample_entry_mapping(
    *,
    dataset_type: str,
    sample_id: str,
    entry: Any,
    errors: list[FamilyImportValidationIssue],
) -> dict[str, Any]:
    if isinstance(entry, dict):
        return entry
    errors.append(
        _issue(
            "dataset_sample_entry_invalid",
            f"Dataset '{dataset_type}' entry for sample '{sample_id}' must be an object",
            dataset=dataset_type,
            sample_id=sample_id,
        )
    )
    return {}


def _validate_per_sample_id(
    *,
    dataset_type: str,
    sample_id: str,
    ped_sample_ids: set[str],
    errors: list[FamilyImportValidationIssue],
) -> None:
    if sample_id not in ped_sample_ids:
        errors.append(
            _issue(
                "dataset_unknown_sample",
                f"Dataset '{dataset_type}' references sample '{sample_id}', which is not present in the PED",
                dataset=dataset_type,
                sample_id=sample_id,
            )
        )


def _validate_wisecondorx_dataset(
    *,
    root: Path,
    dataset: ManifestDataset,
    ped_sample_ids: set[str],
    errors: list[FamilyImportValidationIssue],
) -> FamilyImportDatasetSummary:
    files: list[str] = []
    samples: list[str] = []
    before = len(errors)
    if not dataset.per_sample:
        errors.append(
            _issue(
                "dataset_per_sample_missing",
                "WisecondorX dataset must define per_sample entries",
                dataset="wisecondorx",
            )
        )
    for sample_id, raw_entry in dataset.per_sample.items():
        samples.append(sample_id)
        _validate_per_sample_id(
            dataset_type="wisecondorx",
            sample_id=sample_id,
            ped_sample_ids=ped_sample_ids,
            errors=errors,
        )
        entry = _sample_entry_mapping(
            dataset_type="wisecondorx",
            sample_id=sample_id,
            entry=raw_entry,
            errors=errors,
        )
        _require_file(
            root=root,
            dataset_type="wisecondorx",
            value=entry.get("bins"),
            field_name="bins",
            errors=errors,
            files=files,
            sample_id=sample_id,
        )
        _require_file(
            root=root,
            dataset_type="wisecondorx",
            value=entry.get("segments"),
            field_name="segments",
            errors=errors,
            files=files,
            sample_id=sample_id,
        )
    return FamilyImportDatasetSummary(
        dataset_type="wisecondorx",
        enabled=True,
        status="error" if len(errors) > before else "valid",
        files=list(dict.fromkeys(files)),
        samples=samples,
    )



def manifest_pregnancy_issues(manifest: PackageManifest) -> list[FamilyImportValidationIssue]:
    """What is wrong with the pregnancy a package names (``pregnancy_id``, the owner's decision of
    2026-11-21): a monogenic or a conventional NIPT names the pregnancy it is of, by the rule of a
    family ID and of at most ``PREGNANCY_ID_MAX_LENGTH`` characters (``pregnancy_id_problem``), and
    a package of any other analysis names none."""
    analysis_type = (manifest.analysis_type or "").strip()
    pregnancy = manifest.pregnancy_id
    if not analysis_type:
        if pregnancy is not None:
            return [_issue("pregnancy_without_analysis", "The package names a pregnancy but no analysis_type")]
        return []
    if not is_pregnancy_analysis_type(analysis_type):
        if pregnancy is not None:
            return [
                _issue(
                    "pregnancy_not_nipt",
                    f"The package names a pregnancy (pregnancy_id), which only a "
                    f"{' or a '.join(PREGNANCY_ANALYSIS_TYPES)} package names; this is a {analysis_type} package",
                )
            ]
        return []
    if pregnancy is None or not pregnancy.strip():
        return [
            _issue(
                "pregnancy_missing",
                f"A {analysis_type} package names the pregnancy it is of (pregnancy_id): a family may "
                "hold several pregnancies, each pregnancy's NIPT an analysis of its own",
            )
        ]
    problem = pregnancy_id_problem(pregnancy)
    if problem is not None:
        return [_issue("pregnancy_id_invalid", f"The pregnancy ID {visible(pregnancy)} {problem}")]
    return []


def _validate_ccnv_dataset(
    *,
    root: Path,
    dataset: ManifestDataset,
    ped_sample_ids: set[str],
    errors: list[FamilyImportValidationIssue],
    warnings: list[FamilyImportValidationIssue] | None,
    analysis_type: str | None,
) -> FamilyImportDatasetSummary:
    """A ccnv dataset (family_package_ccnv.py): ccnv's prenatal output, read for a conventional
    NIPT only. Each sample's entry names its bins, segments, calls VCF and QC file. The QC file is
    read whole and the other files' headers: a file that is no ccnv prenatal output, a calls VCF
    whose header states another result than its QC file, and two files that name different
    samples are errors; a sample named otherwise than its member is a warning. Whether the bins
    and segments hold a row is the import's check, made before it replaces anything."""
    files: list[str] = []
    samples: list[str] = []
    before = len(errors)
    if (analysis_type or "").strip() != CONVENTIONAL_NIPT_ANALYSIS_TYPE:
        errors.append(
            _issue(
                "ccnv_analysis_type",
                "The ccnv dataset is ccnv's prenatal output: it is read for a conventional NIPT "
                f"(analysis_type: {CONVENTIONAL_NIPT_ANALYSIS_TYPE})",
                dataset=CCNV_DATASET,
            )
        )
    if not dataset.per_sample:
        errors.append(
            _issue(
                "dataset_per_sample_missing",
                "The ccnv dataset must define per_sample entries",
                dataset=CCNV_DATASET,
            )
        )
    for sample_id, raw_entry in dataset.per_sample.items():
        samples.append(sample_id)
        _validate_per_sample_id(
            dataset_type=CCNV_DATASET,
            sample_id=sample_id,
            ped_sample_ids=ped_sample_ids,
            errors=errors,
        )
        entry = _sample_entry_mapping(
            dataset_type=CCNV_DATASET,
            sample_id=sample_id,
            entry=raw_entry,
            errors=errors,
        )
        paths = {
            role: _require_file(
                root=root,
                dataset_type=CCNV_DATASET,
                value=value,
                field_name=role,
                errors=errors,
                files=files,
                sample_id=sample_id,
            )
            for role, value in ccnv_entry_paths(entry).items()
        }
        for role, track_type in (("bins", "coverage"), ("segments", "segments")):
            path = paths[role]
            if path is None or not path.is_file():
                continue
            try:
                check_ccnv_track_header(path, track_type=track_type, file=_display_path(root, path))
            except CcnvOutputError as exc:
                errors.append(
                    _issue("ccnv_file_invalid", error_text(exc), dataset=CCNV_DATASET, sample_id=sample_id, path=path)
                )
        qc_path, calls_path = paths["qc"], paths["calls"]
        if qc_path is None or not qc_path.is_file():
            continue
        qc_file = _display_path(root, qc_path)
        try:
            qc = read_ccnv_qc_file(qc_path, file=qc_file)
        except CcnvOutputError as exc:
            errors.append(
                _issue("ccnv_qc_invalid", error_text(exc), dataset=CCNV_DATASET, sample_id=sample_id, path=qc_path)
            )
            continue
        if calls_path is None or not calls_path.is_file():
            continue
        vcf_file = _display_path(root, calls_path)
        try:
            meta_lines, columns = read_ccnv_vcf_header(calls_path, file=vcf_file)
        except CcnvOutputError as exc:
            errors.append(
                _issue("ccnv_file_invalid", error_text(exc), dataset=CCNV_DATASET, sample_id=sample_id, path=calls_path)
            )
            continue
        for problem in ccnv_vcf_header_problems(meta_lines, qc, file=vcf_file):
            errors.append(
                _issue("ccnv_results_disagree", problem, dataset=CCNV_DATASET, sample_id=sample_id, path=calls_path)
            )
        name_errors, name_warnings = ccnv_sample_issues(
            sample_id=sample_id,
            entry=entry,
            qc=qc,
            vcf_columns=columns,
            family_sample_ids=ped_sample_ids,
            qc_file=qc_file,
            vcf_file=vcf_file,
            path=calls_path,
        )
        errors.extend(name_errors)
        if warnings is not None:
            warnings.extend(name_warnings)
    return FamilyImportDatasetSummary(
        dataset_type=CCNV_DATASET,
        enabled=True,
        status="error" if len(errors) > before else "valid",
        files=list(dict.fromkeys(files)),
        samples=samples,
    )

def _validate_per_sample_snv_dataset(
    *,
    root: Path,
    dataset: ManifestDataset,
    ped_sample_ids: set[str],
    errors: list[FamilyImportValidationIssue],
    analysis_type: str | None,
    warnings: list[FamilyImportValidationIssue] | None = None,
) -> FamilyImportDatasetSummary:
    """Validate ``snv.per_sample``: an SNV callset of one file per sample.

    Two kinds are read. A monogenic NIPT's files (the plasma and the father, Mutect2
    tumour-only calls whose GT says nothing of the genotype), and a callset of germline calls
    made one sample at a time (the long-read pipeline's), which the dataset declares by its
    caller (``source_format: deepvariant``, ``clair3``…: a direct callset's name,
    small_variant_callsets.py). Anything else is refused: a NIPT pair's files read as germline
    calls would give every call the genotype Mutect2 wrote.
    Each file must hold exactly one sample (it is bound to its entry's sample).
    """
    files: list[str] = []
    samples: list[str] = []
    before = len(errors)
    source_format = str((dataset.model_extra or {}).get("source_format") or "").strip()
    if analysis_type != MONOGENIC_NIPT_ANALYSIS_TYPE and not is_direct_callset(source_format):
        errors.append(
            _issue(
                "dataset_per_sample_unsupported",
                "A per-sample SNV callset (snv.per_sample) is read for a monogenic NIPT family "
                "(analysis_type: monogenic_nipt), or as a callset of germline calls made one "
                "sample at a time when the dataset names the caller that made it (source_format: "
                "deepvariant, clair3, haplotypecaller…); otherwise give a joint VCF as snv.family_vcf",
                dataset="snv",
            )
        )
    for sample_id, raw_entry in dataset.per_sample.items():
        samples.append(sample_id)
        _validate_per_sample_id(
            dataset_type="snv",
            sample_id=sample_id,
            ped_sample_ids=ped_sample_ids,
            errors=errors,
        )
        entry = _sample_entry_mapping(
            dataset_type="snv",
            sample_id=sample_id,
            entry=raw_entry,
            errors=errors,
        )
        vcf_path = _require_file(
            root=root,
            dataset_type="snv",
            value=entry.get("vcf") or entry.get("file"),
            field_name="vcf",
            errors=errors,
            files=files,
            sample_id=sample_id,
        )
        # Read whole as the import reads it: one it cannot read whole (a BGZF file cut in its
        # records included) is refused by name, before anything is written.
        read = _whole_vcf_or_refusal(
            root, vcf_path, dataset="snv", label=f"The SNV file of {sample_id}", errors=errors, sample_id=sample_id
        )
        if read is not None:
            _warn_file_without_a_record(
                root=root, dataset_type="snv", path=vcf_path, warnings=warnings, sample_id=sample_id, read=read
            )
            columns = read.columns
            if len(columns) != 1:
                errors.append(
                    _issue(
                        "dataset_vcf_not_single_sample",
                        f"The SNV file of {sample_id} must hold exactly one sample; it has {len(columns)}",
                        dataset="snv",
                        sample_id=sample_id,
                        path=vcf_path,
                    )
                )
            elif analysis_type == MONOGENIC_NIPT_ANALYSIS_TYPE and warnings is not None:
                # The import reads a NIPT file's one column as the entry's sample whatever its
                # name: a column named otherwise is warned of, not refused.
                column_issue = nipt_vcf_column_issue(
                    root,
                    sample_id,
                    entry,
                    vcf_path=vcf_path,
                    column=columns[0],
                    family_sample_ids=ped_sample_ids,
                )
                if column_issue is not None:
                    warnings.append(column_issue)
    return FamilyImportDatasetSummary(
        dataset_type="snv",
        enabled=True,
        status="error" if len(errors) > before else "valid",
        files=list(dict.fromkeys(files)),
        samples=samples,
    )


def _validate_coverage_dataset(
    *,
    root: Path,
    dataset: ManifestDataset,
    ped_sample_ids: set[str],
    errors: list[FamilyImportValidationIssue],
    warnings: list[FamilyImportValidationIssue] | None = None,
) -> FamilyImportDatasetSummary:
    """A coverage entry names a BED (``bed``) with what it holds (``content``: ``read_depth``
    or ``log2_ratio``), or a per-target table (``target_table``). A ``content`` that
    is neither is an error: a misspelt declaration must not import as unknown without a word.
    A BED without one is imported as ``unknown`` -- drawn without a depth or log2-ratio axis,
    never read as depth -- and validation says so (``coverage_content_undeclared``)."""
    files: list[str] = []
    samples: list[str] = []
    before = len(errors)
    if not dataset.per_sample:
        errors.append(
            _issue(
                "dataset_per_sample_missing",
                "Coverage dataset must define per_sample entries",
                dataset="coverage",
            )
        )
    for sample_id, raw_entry in dataset.per_sample.items():
        samples.append(sample_id)
        _validate_per_sample_id(
            dataset_type="coverage",
            sample_id=sample_id,
            ped_sample_ids=ped_sample_ids,
            errors=errors,
        )
        entry = _sample_entry_mapping(
            dataset_type="coverage",
            sample_id=sample_id,
            entry=raw_entry,
            errors=errors,
        )
        if entry.get("target_table"):
            # A capture panel's per-target coverage table (monogenic NIPT); its header
            # must name the columns the parser reads.
            table_path = _require_file(
                root=root,
                dataset_type="coverage",
                value=entry.get("target_table"),
                field_name="target_table",
                errors=errors,
                files=files,
                sample_id=sample_id,
            )
            if table_path is not None and table_path.is_file():
                try:
                    missing = target_table_missing_columns(table_path)
                except UNREADABLE_FILE_ERRORS:
                    errors.append(
                        _issue(
                            "dataset_table_unreadable",
                            f"The coverage table of {sample_id} ({_display_path(root, table_path)}) could not be"
                            f" read{_unreadable_reason(table_path)}. Copy it again from where the pipeline wrote it.",
                            dataset="coverage",
                            sample_id=sample_id,
                            path=table_path,
                        )
                    )
                    continue
                if missing:
                    errors.append(
                        _issue(
                            "coverage_target_table_columns",
                            f"The coverage table of {sample_id} has no column {', '.join(missing)}",
                            dataset="coverage",
                            sample_id=sample_id,
                            path=table_path,
                        )
                    )
            continue
        bed_path = _require_file(
            root=root,
            dataset_type="coverage",
            value=entry.get("bed") or entry.get("file"),
            field_name="bed",
            errors=errors,
            files=files,
            sample_id=sample_id,
        )
        # The import refuses a BED without a record. A per-target table is not checked so:
        # its first line is its header, which this check would take for a record.
        _warn_file_without_a_record(
            root=root, dataset_type="coverage", path=bed_path, warnings=warnings, sample_id=sample_id
        )
        content = entry.get(COVERAGE_CONTENT_KEY)
        if content is None:
            if warnings is not None:
                warnings.append(
                    _issue(
                        "coverage_content_undeclared",
                        f"The coverage BED of {sample_id} does not declare what it holds "
                        "(content: read_depth or log2_ratio): it is imported as unknown, drawn "
                        "without a depth or log2-ratio axis and never read as depth",
                        dataset="coverage",
                        sample_id=sample_id,
                    )
                )
        elif content not in DECLARED_COVERAGE_CONTENTS:
            errors.append(
                _issue(
                    "coverage_content_invalid",
                    f"The coverage BED of {sample_id} declares content {content!r}: it must be "
                    "read_depth or log2_ratio",
                    dataset="coverage",
                    sample_id=sample_id,
                )
            )
    return FamilyImportDatasetSummary(
        dataset_type="coverage",
        enabled=True,
        status="error" if len(errors) > before else "valid",
        files=list(dict.fromkeys(files)),
        samples=samples,
    )


def _validate_qdnaseq_dataset(
    *,
    root: Path,
    dataset: ManifestDataset,
    ped_sample_ids: set[str],
    errors: list[FamilyImportValidationIssue],
) -> FamilyImportDatasetSummary:
    files: list[str] = []
    samples: list[str] = []
    before = len(errors)
    if not dataset.per_sample:
        errors.append(
            _issue(
                "dataset_per_sample_missing",
                "QDNAseq dataset must define per_sample entries",
                dataset="qdnaseq",
            )
        )
    for sample_id, raw_entry in dataset.per_sample.items():
        samples.append(sample_id)
        _validate_per_sample_id(
            dataset_type="qdnaseq",
            sample_id=sample_id,
            ped_sample_ids=ped_sample_ids,
            errors=errors,
        )
        entry = _sample_entry_mapping(
            dataset_type="qdnaseq",
            sample_id=sample_id,
            entry=raw_entry,
            errors=errors,
        )
        bins_value = entry.get("bins") or entry.get("file")
        if bins_value is None:
            errors.append(
                _issue(
                    "dataset_missing_path",
                    "QDNAseq sample entries must define bins or file",
                    dataset="qdnaseq",
                    sample_id=sample_id,
                )
            )
        else:
            _require_file(
                root=root,
                dataset_type="qdnaseq",
                value=bins_value,
                field_name="bins",
                errors=errors,
                files=files,
                sample_id=sample_id,
            )
        if entry.get("segments"):
            _require_file(
                root=root,
                dataset_type="qdnaseq",
                value=entry.get("segments"),
                field_name="segments",
                errors=errors,
                files=files,
                sample_id=sample_id,
            )
    return FamilyImportDatasetSummary(
        dataset_type="qdnaseq",
        enabled=True,
        status="error" if len(errors) > before else "valid",
        files=list(dict.fromkeys(files)),
        samples=samples,
    )


def _validate_apcad_dataset(
    *,
    root: Path,
    dataset: ManifestDataset,
    ped_sample_ids: set[str],
    errors: list[FamilyImportValidationIssue],
    warnings: list[FamilyImportValidationIssue] | None = None,
    ped: ParsedPed | None = None,
) -> FamilyImportDatasetSummary:
    files: list[str] = []
    samples: list[str] = []
    before = len(errors)
    # The import refuses an APCAD file without a record, the family VCF and each embryo's file.
    if dataset.family_vcf:
        family_vcf_path = _require_file(
            root=root,
            dataset_type="apcad",
            value=dataset.family_vcf,
            field_name="family_vcf",
            errors=errors,
            files=files,
        )
        # Read whole as the import reads it: one it cannot read whole is refused by name.
        read = _whole_vcf_or_refusal(
            root, family_vcf_path, dataset="apcad", label="The family APCAD VCF", errors=errors
        )
        if read is not None:
            _warn_file_without_a_record(
                root=root, dataset_type="apcad", path=family_vcf_path, warnings=warnings, read=read
            )
        _note_family_vcf_index(
            root=root,
            dataset_type="apcad",
            vcf_path=family_vcf_path,
            index_value=dataset.index,
            errors=errors,
            files=files,
        )
    elif dataset.per_sample:
        for sample_id, raw_entry in dataset.per_sample.items():
            samples.append(sample_id)
            _validate_per_sample_id(
                dataset_type="apcad",
                sample_id=sample_id,
                ped_sample_ids=ped_sample_ids,
                errors=errors,
            )
            entry = _sample_entry_mapping(
                dataset_type="apcad",
                sample_id=sample_id,
                entry=raw_entry,
                errors=errors,
            )
            sample_path = _require_file(
                root=root,
                dataset_type="apcad",
                value=entry.get("bed") or entry.get("file") or entry.get("vcf"),
                field_name="vcf" if entry.get("vcf") and not entry.get("bed") else "bed",
                errors=errors,
                files=files,
                sample_id=sample_id,
            )
            _warn_file_without_a_record(
                root=root, dataset_type="apcad", path=sample_path, warnings=warnings, sample_id=sample_id
            )
            if entry.get("index"):
                _require_file(
                    root=root,
                    dataset_type="apcad",
                    value=entry.get("index"),
                    field_name="index",
                    errors=errors,
                    files=files,
                    sample_id=sample_id,
                )
            # The embryo's segregation table (nf-cmgg/copgtm), read beside its APCAD.
            if entry.get("segregation"):
                _require_file(
                    root=root,
                    dataset_type="apcad",
                    value=entry.get("segregation"),
                    field_name="segregation",
                    errors=errors,
                    files=files,
                    sample_id=sample_id,
                )
            _check_apcad_sample_vcf_columns(
                root=root,
                sample_id=sample_id,
                entry=entry,
                ped=ped,
                errors=errors,
                warnings=warnings,
            )
            _check_apcad_table_sample(root=root, sample_id=sample_id, entry=entry, errors=errors)
    elif dataset.bed:
        _require_file(
            root=root,
            dataset_type="apcad",
            value=dataset.bed,
            field_name="bed",
            errors=errors,
            files=files,
        )
    else:
        errors.append(_issue("dataset_missing_path", "APCAD dataset must define bed or per_sample entries", dataset="apcad"))
    return FamilyImportDatasetSummary(
        dataset_type="apcad",
        enabled=True,
        status="error" if len(errors) > before else "valid",
        files=list(dict.fromkeys(files)),
        samples=samples,
    )


def _check_apcad_sample_vcf_columns(
    *,
    root: Path,
    sample_id: str,
    entry: dict[str, Any],
    ped: ParsedPed | None,
    errors: list[FamilyImportValidationIssue],
    warnings: list[FamilyImportValidationIssue] | None,
) -> None:
    """A per-sample APCAD VCF must hold the sample's column. A trio VCF (the PGT
    pipeline's) also holds the parents' columns, which give each site its parental
    origin: without one, the import still runs but cannot say which parent an allele
    came from, so that is a warning. It is read whole as the import reads it: one it cannot
    read whole (cut short, damaged, not gzip) is refused, naming the sample and the file. One
    without sample columns is read from its records' INFO, and one without a VCF record as a
    BED, by the import."""
    value = entry.get("vcf") or entry.get("bed") or entry.get("file")
    if not isinstance(value, str) or not value.lower().endswith((".vcf", ".vcf.gz")):
        return
    path = _package_path_or_none(root, value)
    read = _whole_vcf_or_refusal(
        root, path, dataset="apcad", label=f"The APCAD VCF of {sample_id}", errors=errors, sample_id=sample_id
    )
    columns = read.columns if read is not None else []
    if not columns:
        return
    column = entry.get("vcf_sample") or entry.get("sample_name") or sample_id
    if column not in columns:
        errors.append(
            _issue(
                "dataset_vcf_sample_missing",
                f"APCAD VCF {value} has no column '{column}' (it has {', '.join(columns)}); "
                "name the sample's column with vcf_sample",
                dataset="apcad",
                sample_id=sample_id,
                path=path,
            )
        )
        return
    member = next((member for member in (ped.members if ped else []) if member.iid == sample_id), None)
    if member is None or warnings is None or len(columns) < 2:
        return
    for parent in (member.pid, member.mid):
        if parent not in {"", "0"} and parent not in columns:
            warnings.append(
                _issue(
                    "apcad_parent_column_missing",
                    f"APCAD VCF {value} has no column for {sample_id}'s parent {parent}: "
                    "its sites cannot be given that parent's origin",
                    dataset="apcad",
                    sample_id=sample_id,
                    path=path,
                )
            )


def _check_apcad_table_sample(
    *,
    root: Path,
    sample_id: str,
    entry: dict[str, Any],
    errors: list[FamilyImportValidationIssue],
) -> None:
    """The PGT pipeline's APCAD table of an embryo, and its segregation table, name the embryo
    in their ``Indiv`` column: a table naming another (an embryo's file under its sibling's
    entry) is refused, as a per-sample VCF without the sample's column is, before anything is
    written. Each one's first record is read for it, and the table read to its end: one that
    cannot be read is refused (``_check_table_names_sample``); a table without that column is
    left to the import."""
    for kind, value in (("APCAD table", entry.get("file") or entry.get("bed")), ("segregation table", entry.get("segregation"))):
        _check_table_names_sample(root=root, sample_id=sample_id, entry=entry, kind=kind, value=value, errors=errors)


# The names of an embryo's APCAD table and segregation table: a CSV or a BED, gzipped or not.
_APCAD_TABLE_SUFFIXES = (".csv", ".csv.gz", ".bed", ".bed.gz")


def _check_table_names_sample(
    *,
    root: Path,
    sample_id: str,
    entry: dict[str, Any],
    kind: str,
    value: Any,
    errors: list[FamilyImportValidationIssue],
) -> None:
    """An embryo's table (``kind``: its APCAD table or its segregation table) read whole, as
    the import reads it (``whole_package_text_handle``), before anything is written: one that
    cannot be read to its end (a gzip file cut short or damaged, a BGZF file without its
    end-of-file block, a file named ``.gz`` that is not gzip) is refused, naming the embryo and
    the file (``dataset_table_unreadable``), never by the error's text. Then the ``Indiv``
    column of its first record (see ``_check_apcad_table_sample``)."""
    if not isinstance(value, str) or not value.lower().endswith(_APCAD_TABLE_SUFFIXES):
        return
    path = _package_path_or_none(root, value)
    if path is None or not path.is_file():
        return
    header: list[str] = []
    first: list[str] | None = None
    try:
        with whole_package_text_handle(path) as handle:
            rows = csv.reader(handle)
            # A first row CSV cannot read is left to the import.
            with suppress(csv.Error):
                header = [cell.strip().lower() for cell in next(rows, [])]
                first = next(rows, None)
            # The rest of the table, read to its end.
            for _line in handle:
                pass
    except UNREADABLE_FILE_ERRORS:
        errors.append(
            _issue(
                "dataset_table_unreadable",
                f"The {kind} of {sample_id} ({_display_path(root, path)}) could not be read"
                f"{_unreadable_reason(path)}. Copy it again from where the pipeline wrote it.",
                dataset="apcad",
                sample_id=sample_id,
                path=path,
            )
        )
        return
    if "indiv" not in header or not first or len(first) <= header.index("indiv"):
        return
    named = first[header.index("indiv")].strip()
    expected = {sample_id, entry.get("vcf_sample"), entry.get("sample_name")} - {None}
    if named and named not in expected:
        errors.append(
            _issue(
                "apcad_table_sample_mismatch",
                f"{kind[:1].upper()}{kind[1:]} {value} is {named}'s (its Indiv column), not {sample_id}'s; "
                "name the right file, or the table's sample with vcf_sample",
                dataset="apcad",
                sample_id=sample_id,
                path=path,
            )
        )


def _pcf_role_path(entry: dict[str, Any], role: str) -> Any:
    """The segment table a ``pcf`` entry names for one parent (``role``: ``maternal`` or
    ``paternal``), under the first of its names (``PCF_ROLE_KEYS``) that gives one."""
    value = None
    for key in PCF_ROLE_KEYS[role]:
        value = entry.get(key)
        if value:
            break
    return value


def _validate_pcf_dataset(
    *,
    root: Path,
    dataset: ManifestDataset,
    ped_sample_ids: set[str],
    errors: list[FamilyImportValidationIssue],
) -> FamilyImportDatasetSummary:
    files: list[str] = []
    samples: list[str] = []
    before = len(errors)
    for sample_id, raw_entry in dataset.per_sample.items():
        entry = _sample_entry_mapping(
            dataset_type="pcf",
            sample_id=sample_id,
            entry=raw_entry,
            errors=errors,
        )
        sample_files = 0
        _validate_per_sample_id(
            dataset_type="pcf",
            sample_id=sample_id,
            ped_sample_ids=ped_sample_ids,
            errors=errors,
        )
        for role in ("maternal", "paternal"):
            value = _pcf_role_path(entry, role)
            if value is None:
                continue
            sample_files += 1
            _require_file(
                root=root,
                dataset_type="pcf",
                value=value,
                field_name=role,
                errors=errors,
                files=files,
                sample_id=sample_id,
            )
        if sample_files:
            samples.append(sample_id)
    if not samples:
        return FamilyImportDatasetSummary(
            dataset_type="pcf",
            enabled=True,
            status="skipped",
            message="No PCF files were provided",
        )
    return FamilyImportDatasetSummary(
        dataset_type="pcf",
        enabled=True,
        status="error" if len(errors) > before else "valid",
        files=list(dict.fromkeys(files)),
        samples=samples,
    )


def _validate_haplotypes_dataset(
    *,
    root: Path,
    dataset: ManifestDataset,
    ped_sample_ids: set[str],
    errors: list[FamilyImportValidationIssue],
) -> FamilyImportDatasetSummary:
    files: list[str] = []
    samples: list[str] = []
    before = len(errors)
    if dataset.family_vcf:
        family_vcf_path = _require_file(
            root=root,
            dataset_type="haplotypes",
            value=dataset.family_vcf,
            field_name="family_vcf",
            errors=errors,
            files=files,
        )
        _note_family_vcf_index(
            root=root,
            dataset_type="haplotypes",
            vcf_path=family_vcf_path,
            index_value=dataset.index,
            errors=errors,
            files=files,
        )
        # Read whole as the import reads it: one it cannot read whole is refused by name.
        read = _whole_vcf_or_refusal(
            root, family_vcf_path, dataset="haplotypes", label="The phased family VCF", errors=errors
        )
        columns = read.columns if read is not None else None
        if columns == [] and family_vcf_path is not None:
            # The import reads each member's genotypes from the member's own column: from a
            # file naming none it could give no member one.
            errors.append(
                _issue(
                    "dataset_vcf_no_sample_columns",
                    f"The phased family VCF ({_display_path(root, family_vcf_path)}) has no #CHROM line "
                    "naming its samples, so the import could give no member a genotype from it. Copy it "
                    "again from where the pipeline wrote it.",
                    dataset="haplotypes",
                    path=family_vcf_path,
                )
            )
        # The loader binds every column to a member and stops at the first it cannot: a PGT
        # index the members lack would otherwise fail the import after the other datasets were
        # written. One issue per column, naming it: Deliveries offers each as a member to add.
        errors.extend(
            _issue(
                "dataset_vcf_sample_unknown",
                f"The phased family VCF has a sample column {column} that is no member of the "
                "family: add it as a member (Correct… in Deliveries), or leave the haplotypes out "
                "of the import",
                dataset="haplotypes",
                sample_id=column,
                path=family_vcf_path,
            )
            for column in dict.fromkeys(columns or [])
            if column not in ped_sample_ids
        )
        extra = dataset.model_extra or {}
        for role in HAPLOTYPE_ORIGIN_ROLES:
            if extra.get(role):
                _require_file(
                    root=root,
                    dataset_type="haplotypes",
                    value=extra.get(role),
                    field_name=role,
                    errors=errors,
                    files=files,
                )
        return FamilyImportDatasetSummary(
            dataset_type="haplotypes",
            enabled=True,
            status="error" if len(errors) > before else "valid",
            files=list(dict.fromkeys(files)),
        )
    if not dataset.per_sample:
        errors.append(
            _issue(
                "dataset_per_sample_missing",
                "Haplotype dataset must define family_vcf or per_sample entries",
                dataset="haplotypes",
            )
        )
    for sample_id, raw_entry in dataset.per_sample.items():
        samples.append(sample_id)
        _validate_per_sample_id(
            dataset_type="haplotypes",
            sample_id=sample_id,
            ped_sample_ids=ped_sample_ids,
            errors=errors,
        )
        entry = _sample_entry_mapping(
            dataset_type="haplotypes",
            sample_id=sample_id,
            entry=raw_entry,
            errors=errors,
        )
        _require_file(
            root=root,
            dataset_type="haplotypes",
            value=entry.get("file"),
            field_name="file",
            errors=errors,
            files=files,
            sample_id=sample_id,
        )
        _require_file(
            root=root,
            dataset_type="haplotypes",
            value=entry.get("index") or entry.get("bcf_index"),
            field_name="index",
            errors=errors,
            files=files,
            sample_id=sample_id,
        )
    return FamilyImportDatasetSummary(
        dataset_type="haplotypes",
        enabled=True,
        status="error" if len(errors) > before else "valid",
        files=list(dict.fromkeys(files)),
        samples=samples,
    )


def _validate_paraphase_dataset(
    *,
    root: Path,
    dataset: ManifestDataset,
    ped_sample_ids: set[str],
    errors: list[FamilyImportValidationIssue],
) -> FamilyImportDatasetSummary:
    files: list[str] = []
    samples: list[str] = []
    before = len(errors)
    if not dataset.per_sample:
        errors.append(
            _issue(
                "dataset_per_sample_missing",
                "Paraphase dataset must define per_sample entries",
                dataset="paraphase",
            )
        )
    for sample_id, raw_entry in dataset.per_sample.items():
        samples.append(sample_id)
        _validate_per_sample_id(
            dataset_type="paraphase",
            sample_id=sample_id,
            ped_sample_ids=ped_sample_ids,
            errors=errors,
        )
        entry = _sample_entry_mapping(
            dataset_type="paraphase",
            sample_id=sample_id,
            entry=raw_entry,
            errors=errors,
        )
        json_path = _require_file(
            root=root,
            dataset_type="paraphase",
            value=entry.get("json"),
            field_name="json",
            errors=errors,
            files=files,
            sample_id=sample_id,
        )
        if json_path is not None and json_path.is_file():
            try:
                json.loads(json_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                errors.append(
                    _issue(
                        "dataset_json_invalid",
                        f"Paraphase JSON for sample '{sample_id}' does not parse: {exc.msg}",
                        dataset="paraphase",
                        sample_id=sample_id,
                        path=json_path,
                    )
                )
            except UNREADABLE_FILE_ERRORS + (UnicodeDecodeError,):
                errors.append(
                    _issue(
                        "dataset_json_invalid",
                        f"Paraphase JSON for sample '{sample_id}' ({_display_path(root, json_path)}) could not be"
                        f" read as UTF-8 text. Copy it again from where the pipeline wrote it.",
                        dataset="paraphase",
                        sample_id=sample_id,
                        path=json_path,
                    )
                )
    return FamilyImportDatasetSummary(
        dataset_type="paraphase",
        enabled=True,
        status="error" if len(errors) > before else "valid",
        files=list(dict.fromkeys(files)),
        samples=samples,
    )


# Per-sample roles each per-sample dataset expects: (required roles, optional roles). The
# optional companions (index, annotation, auxiliary output) are validated only when the
# manifest declares them.
_PER_SAMPLE_DATASET_ROLES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    **LONG_READ_DATASET_ROLES,
    # repeats_trgt is family-level by default; the long-read pipeline writes it per
    # sample (repeats/<sample>/<sample>_tr.vcf.gz), so both shapes are accepted.
    "repeats_trgt": (("file",), ("index",)),
    # So is sv_needlr: sv/<sample>/needlr/<sample>_sv_phased.needLR.<version>.vcf.gz.
    "sv_needlr": (("vcf",), ("index",)),
}


def _validate_per_sample_file_dataset(
    *,
    root: Path,
    dataset_type: str,
    dataset: ManifestDataset,
    ped_sample_ids: set[str],
    errors: list[FamilyImportValidationIssue],
    warnings: list[FamilyImportValidationIssue] | None = None,
) -> FamilyImportDatasetSummary:
    """Validate a dataset declared as ``per_sample: {<sample_id>: {<role>: <path>}}``.

    Shared by the long-read datasets (cnv, mito, alignments, qc), which the pipeline
    all writes per sample. Required roles must resolve to an existing file; optional
    roles are only checked when declared, so a package that ran without (say) mosdepth
    still validates.
    """
    required_roles, optional_roles = _PER_SAMPLE_DATASET_ROLES[dataset_type]
    files: list[str] = []
    samples: list[str] = []
    before = len(errors)
    # The PGT pipeline writes part of its QC per family (one ADO/ADI table, one KING
    # table for all samples), so a qc dataset may declare those files beside, or
    # instead of, its per-sample entries.
    family_roles = QC_FAMILY_ROLES if dataset_type == "qc" else ()
    extra = dataset.model_extra or {}
    declared_family_roles = [role for role in family_roles if extra.get(role)]
    for role in declared_family_roles:
        _require_file(
            root=root,
            dataset_type=dataset_type,
            value=extra.get(role),
            field_name=role,
            errors=errors,
            files=files,
        )
    if not dataset.per_sample and not declared_family_roles:
        errors.append(
            _issue(
                "dataset_per_sample_missing",
                f"Dataset '{dataset_type}' must define per_sample entries",
                dataset=dataset_type,
            )
        )
    # An mtDNA-Server table holds every sample's rows: it is read once for all its entries.
    mito_tables: dict[Path, MitoTable] = {}
    for sample_id, raw_entry in dataset.per_sample.items():
        samples.append(sample_id)
        _validate_per_sample_id(
            dataset_type=dataset_type,
            sample_id=sample_id,
            ped_sample_ids=ped_sample_ids,
            errors=errors,
        )
        entry = _sample_entry_mapping(
            dataset_type=dataset_type,
            sample_id=sample_id,
            entry=raw_entry,
            errors=errors,
        )
        # A mito entry may read its sample's rows of one mtDNA-Server table for all samples
        # instead of a chrM VCF (family_package_mito_table).
        from_table = dataset_type == "mito" and bool(entry.get("table")) and not (entry.get("vcf") or entry.get("file"))
        if from_table:
            _check_mito_table_entry(
                root=root, sample_id=sample_id, entry=entry, errors=errors, files=files, tables=mito_tables
            )
        for role in () if from_table else required_roles:
            path = _require_file(
                root=root,
                dataset_type=dataset_type,
                value=entry.get(role),
                field_name=role,
                errors=errors,
                files=files,
                sample_id=sample_id,
            )
            read = _read_sample_vcf(
                root, path, dataset_type=dataset_type, role=role, sample_id=sample_id, errors=errors
            )
            if dataset_type in _RECORD_REQUIRED_DATASETS and read is not None:
                _warn_file_without_a_record(
                    root=root, dataset_type=dataset_type, path=path, warnings=warnings, sample_id=sample_id, read=read
                )
        for role in optional_roles:
            if entry.get(role):
                path = _require_file(
                    root=root,
                    dataset_type=dataset_type,
                    value=entry.get(role),
                    field_name=role,
                    errors=errors,
                    files=files,
                    sample_id=sample_id,
                )
                _read_sample_vcf(root, path, dataset_type=dataset_type, role=role, sample_id=sample_id, errors=errors)
        if dataset_type == "qc" and not any(entry.get(role) for role in optional_roles):
            errors.append(
                _issue(
                    "dataset_missing_path",
                    f"QC dataset for sample '{sample_id}' declares no QC artefact",
                    dataset=dataset_type,
                    sample_id=sample_id,
                )
            )
    return FamilyImportDatasetSummary(
        dataset_type=dataset_type,
        enabled=True,
        status="error" if len(errors) > before else "valid",
        files=list(dict.fromkeys(files)),
        samples=samples,
    )


def _read_sample_vcf(
    root: Path,
    path: Path | None,
    *,
    dataset_type: str,
    role: str,
    sample_id: str,
    errors: list[FamilyImportValidationIssue],
) -> PackageVcfRead | None:
    """A sample's VCF under ``role`` read whole (``_whole_vcf_or_refusal``) when the dataset's
    entry holds one there (``_SAMPLE_VCF_LABELS``); None for any other file (an alignment, an
    index, a QC file), one not here, and one refused."""
    label = _SAMPLE_VCF_LABELS.get((dataset_type, role))
    if label is None:
        return None
    return _whole_vcf_or_refusal(
        root, path, dataset=dataset_type, label=label.format(sample=sample_id), errors=errors, sample_id=sample_id
    )


def _check_mito_table_entry(
    *,
    root: Path,
    sample_id: str,
    entry: dict[str, Any],
    errors: list[FamilyImportValidationIssue],
    files: list[str],
    tables: dict[Path, MitoTable],
) -> None:
    """A mito entry reading the mtDNA-Server table names the table and the ID of its
    sample's rows (``table_id``), and the table holds a row for that ID the loader stores: the
    import refuses a sample without one, as it refuses a chrM VCF without a record. ``tables``
    keeps each table read, by its path, for the dataset's other entries."""
    path = _require_file(
        root=root,
        dataset_type="mito",
        value=entry.get("table"),
        field_name="table",
        errors=errors,
        files=files,
        sample_id=sample_id,
    )
    table_id = entry.get("table_id")
    if not isinstance(table_id, str) or not table_id.strip():
        errors.append(
            _issue(
                "mito_table_id_missing",
                f"The mito entry of {sample_id} reads {entry.get('table')} but names no table_id: "
                "the ID its sample's rows carry",
                dataset="mito",
                sample_id=sample_id,
            )
        )
        return
    if path is None or not path.is_file():
        return
    try:
        if path not in tables:
            tables[path] = read_mito_table(path)
        calls = mito_sample_calls(tables[path], table_id=table_id, sample_id=sample_id, source=entry["table"])
    except (HTTPException, OSError, UnicodeDecodeError):
        return
    if not calls.records:
        errors.append(
            _issue(
                "mito_table_rows_missing",
                f"{entry['table']} holds no call of {sample_id} under the ID {table_id}"
                + (f" ({calls.skipped} row(s) it cannot read as a call)" if calls.skipped else ""),
                dataset="mito",
                sample_id=sample_id,
                path=path,
            )
        )


def _validate_pipeline_info_dataset(
    *,
    root: Path,
    dataset: ManifestDataset,
    errors: list[FamilyImportValidationIssue],
) -> FamilyImportDatasetSummary:
    """Validate the family-level ``pipeline_info`` block (Nextflow run record).

    Both artefacts are optional individually, but declaring the dataset with neither
    is a manifest mistake worth reporting rather than a silent no-op.
    """
    files: list[str] = []
    before = len(errors)
    extra = dataset.model_extra or {}
    declared = {
        role: extra.get(role)
        for role in ("params", "versions", "execution_trace", "execution_report")
    }
    if not any(declared.values()):
        errors.append(
            _issue(
                "dataset_missing_path",
                "Dataset 'pipeline_info' declares neither params nor versions",
                dataset="pipeline_info",
            )
        )
    for role, value in declared.items():
        if value:
            _require_file(
                root=root,
                dataset_type="pipeline_info",
                value=value,
                field_name=role,
                errors=errors,
                files=files,
            )
    return FamilyImportDatasetSummary(
        dataset_type="pipeline_info",
        enabled=True,
        status="error" if len(errors) > before else "valid",
        files=list(dict.fromkeys(files)),
    )


def _validate_dataset(
    *,
    root: Path,
    dataset_type: str,
    dataset: ManifestDataset,
    ped_sample_ids: set[str],
    errors: list[FamilyImportValidationIssue],
    warnings: list[FamilyImportValidationIssue] | None = None,
    ped: ParsedPed | None = None,
    analysis_type: str | None = None,
) -> FamilyImportDatasetSummary:
    if not dataset.enabled:
        return FamilyImportDatasetSummary(
            dataset_type=dataset_type,
            enabled=False,
            status="disabled",
            message="Dataset disabled in manifest",
        )
    if dataset_type == "snv" and dataset.per_sample and not dataset.family_vcf:
        return _validate_per_sample_snv_dataset(
            root=root,
            dataset=dataset,
            ped_sample_ids=ped_sample_ids,
            errors=errors,
            analysis_type=analysis_type,
            warnings=warnings,
        )
    if dataset_type in {"snv", "sv_needlr", "repeats_trgt"}:
        # TRGT and NeedlR are family-level when a joint VCF exists and per-sample
        # otherwise (the long-read pipeline writes repeats/<sample>/<sample>_tr.vcf.gz and
        # one annotated SV VCF per sample).
        if dataset_type in {"repeats_trgt", "sv_needlr"} and not dataset.family_vcf and dataset.per_sample:
            return _validate_per_sample_file_dataset(
                root=root,
                dataset_type=dataset_type,
                dataset=dataset,
                ped_sample_ids=ped_sample_ids,
                errors=errors,
                warnings=warnings,
            )
        return _validate_family_vcf_dataset(
            root=root,
            dataset_type=dataset_type,
            dataset=dataset,
            ped_sample_ids=ped_sample_ids,
            errors=errors,
            warnings=warnings,
        )
    if dataset_type in _PER_SAMPLE_DATASET_ROLES:
        return _validate_per_sample_file_dataset(
            root=root,
            dataset_type=dataset_type,
            dataset=dataset,
            ped_sample_ids=ped_sample_ids,
            errors=errors,
            warnings=warnings,
        )
    if dataset_type == "pipeline_info":
        return _validate_pipeline_info_dataset(root=root, dataset=dataset, errors=errors)
    if dataset_type == "wisecondorx":
        return _validate_wisecondorx_dataset(
            root=root,
            dataset=dataset,
            ped_sample_ids=ped_sample_ids,
            errors=errors,
        )
    if dataset_type == CCNV_DATASET:
        return _validate_ccnv_dataset(
            root=root,
            dataset=dataset,
            ped_sample_ids=ped_sample_ids,
            errors=errors,
            warnings=warnings,
            analysis_type=analysis_type,
        )
    if dataset_type == "coverage":
        return _validate_coverage_dataset(
            root=root,
            dataset=dataset,
            ped_sample_ids=ped_sample_ids,
            errors=errors,
            warnings=warnings,
        )
    if dataset_type == "qdnaseq":
        return _validate_qdnaseq_dataset(
            root=root,
            dataset=dataset,
            ped_sample_ids=ped_sample_ids,
            errors=errors,
        )
    if dataset_type == "apcad":
        return _validate_apcad_dataset(
            root=root,
            dataset=dataset,
            ped_sample_ids=ped_sample_ids,
            errors=errors,
            warnings=warnings,
            ped=ped,
        )
    if dataset_type == "pcf":
        return _validate_pcf_dataset(
            root=root,
            dataset=dataset,
            ped_sample_ids=ped_sample_ids,
            errors=errors,
        )
    if dataset_type == "haplotypes":
        return _validate_haplotypes_dataset(
            root=root,
            dataset=dataset,
            ped_sample_ids=ped_sample_ids,
            errors=errors,
        )
    if dataset_type == "paraphase":
        return _validate_paraphase_dataset(
            root=root,
            dataset=dataset,
            ped_sample_ids=ped_sample_ids,
            errors=errors,
        )
    # A dataset listed in SUPPORTED_DATASETS but with no validator branch: report it
    # as an error instead of returning status="error" with nothing in `errors`, which
    # would leave the package "valid" while its dataset row says otherwise.
    errors.append(
        _issue(
            "dataset_validator_missing",
            f"Dataset '{dataset_type}' is supported but has no validator",
            dataset=dataset_type,
        )
    )
    return FamilyImportDatasetSummary(
        dataset_type=dataset_type,
        enabled=True,
        status="error",
        message="Supported dataset has no validator",
    )


def _manifest_individuals(manifest: PackageManifest) -> Any:
    return getattr(manifest, "individuals", None)


def _hpo_issue_to_validation_issue(
    issue: HpoAnnotationImportIssue,
    *,
    path: Path | None = None,
) -> FamilyImportValidationIssue:
    location = f"line {issue.line_no}: " if issue.line_no else ""
    return _issue(
        issue.code,
        f"{location}{issue.message}",
        dataset="phenotypes",
        sample_id=issue.sample_id,
        path=path,
    )


def _manifest_hpo_rows(
    *,
    root: Path,
    manifest: PackageManifest,
    family_id: str,
) -> tuple[list[HpoAnnotationImportRow], list[HpoAnnotationImportIssue], list[str], list[FamilyImportValidationIssue]]:
    rows: list[HpoAnnotationImportRow] = []
    issues: list[HpoAnnotationImportIssue] = []
    files: list[str] = []
    fatal_errors: list[FamilyImportValidationIssue] = []

    phenotype_config = manifest.phenotypes
    if phenotype_config is not None and phenotype_config.enabled:
        phenotype_format = phenotype_config.format.strip().lower()
        if phenotype_format != "hpo_tsv":
            fatal_errors.append(
                _issue(
                    "phenotype_format_unsupported",
                    f"Unsupported phenotypes format '{phenotype_config.format}'; expected hpo_tsv",
                    dataset="phenotypes",
                )
            )
        elif not phenotype_config.file:
            fatal_errors.append(
                _issue(
                    "phenotype_file_missing_path",
                    "Phenotypes manifest must define a file path",
                    dataset="phenotypes",
                )
            )
        else:
            phenotype_path = _resolve_package_path(root, phenotype_config.file)
            if phenotype_path is None:
                fatal_errors.append(
                    _issue(
                        "phenotype_file_missing_path",
                        "Phenotypes manifest must define a file path",
                        dataset="phenotypes",
                    )
                )
            else:
                files.append(_display_path(root, phenotype_path))
                if not phenotype_path.is_file():
                    fatal_errors.append(
                        _issue(
                            "phenotype_file_missing",
                            f"Phenotype TSV does not exist: {_display_path(root, phenotype_path)}",
                            dataset="phenotypes",
                            path=phenotype_path,
                        )
                    )
                else:
                    parsed_rows, parsed_issues = parse_hpo_tsv_path(
                        phenotype_path,
                        expected_family_id=family_id,
                        default_source=f"family_package:{phenotype_path.name}",
                    )
                    rows.extend(parsed_rows)
                    issues.extend(parsed_issues)
    inline_rows, inline_issues = parse_manifest_inline_hpo(
        _manifest_individuals(manifest),
        family_id=family_id,
    )
    rows.extend(inline_rows)
    issues.extend(inline_issues)
    return rows, issues, files, fatal_errors


def _validate_manifest_hpo_annotations(
    *,
    root: Path,
    manifest: PackageManifest,
    family_id: str,
    ped_sample_ids: set[str],
    errors: list[FamilyImportValidationIssue],
    warnings: list[FamilyImportValidationIssue],
) -> FamilyImportDatasetSummary | None:
    has_phenotype_block = manifest.phenotypes is not None
    has_inline_block = _manifest_individuals(manifest) is not None
    if not has_phenotype_block and not has_inline_block:
        return None
    if manifest.phenotypes is not None and not manifest.phenotypes.enabled and not has_inline_block:
        return FamilyImportDatasetSummary(
            dataset_type="phenotypes",
            enabled=False,
            status="disabled",
            message="Phenotype import disabled in manifest",
        )
    before_errors = len(errors)
    before_warnings = len(warnings)
    rows, issues, files, fatal_errors = _manifest_hpo_rows(
        root=root,
        manifest=manifest,
        family_id=family_id,
    )
    errors.extend(fatal_errors)
    for issue in issues:
        warnings.append(_hpo_issue_to_validation_issue(issue))
    for row in rows:
        if row.individual_id not in ped_sample_ids:
            warnings.append(
                _issue(
                    "phenotype_sample_unknown",
                    f"Phenotype annotation references '{row.individual_id}', which is not present in the PED",
                    dataset="phenotypes",
                    sample_id=row.individual_id,
                )
            )
    status: Literal["error", "warning", "valid"] = (
        "error" if len(errors) > before_errors else "warning" if len(warnings) > before_warnings else "valid"
    )
    return FamilyImportDatasetSummary(
        dataset_type="phenotypes",
        enabled=True,
        status=status,
        files=list(dict.fromkeys(files)),
        samples=sorted({row.individual_id for row in rows}),
        message=(
            f"Validated {len(rows)} HPO phenotype annotation row(s)"
            if rows
            else "No valid HPO phenotype annotation rows were found"
        ),
        summary={
            "rows": len(rows),
            "issues": len(issues),
            "assumption": "PED files remain structural; per-individual HPO annotations are imported from phenotypes.tsv or manifest individuals.*.hpo.",
        },
    )


def load_validated_family_package(
    folder_path: str | Path,
    *,
    manifest_text: str,
    proposal: bool = False,
) -> tuple[FamilyPackageValidationOut, FamilyPackageBundle | None]:
    """Validate the package at ``folder_path`` and load it for import.

    ``manifest_text`` is the manifest CoGA keeps for the import's job, the one a delivery's
    package makes (``_validate_and_load_package``): the import reads no file of the folder as its
    manifest, and no PED. A ``proposal`` is Discover's draft of a folder, read for the members and
    datasets it proposes a package that leaves them out: the pregnancy of a NIPT is the package's,
    which the delivery's check reads (``coga_package.package_issues``), and is not read here.

    The fingerprint of a local package folder, read with that manifest, is taken before the
    validation reads anything in it (``take_package_fingerprint``), and given with the report
    (``package_fingerprint``) and the bundle: a change while the validation reads the folder
    then shows as a fingerprint the folder no longer has. A folder too large to be a package,
    or one that cannot be listed, is refused before anything in it is read.
    """
    fingerprint, refusal = take_package_fingerprint(folder_path, manifest_text=manifest_text)
    if refusal is not None:
        return FamilyPackageValidationOut(valid=False, errors=[refusal]), None
    validation, bundle = _validate_and_load_package(folder_path, manifest_text=manifest_text, proposal=proposal)
    if fingerprint is not None:
        validation = validation.model_copy(update={"package_fingerprint": fingerprint.sha256})
        if bundle is not None:
            bundle.package_fingerprint = fingerprint.sha256
    return validation, bundle


def take_package_fingerprint(
    folder_path: str | Path, *, manifest_text: str
) -> tuple[PackageFingerprint | None, FamilyImportValidationIssue | None]:
    """The fingerprint of the local package folder ``folder_path``, read with the manifest CoGA
    keeps for the import (``manifest_text``), and why the folder is refused.

    None and no refusal for a folder the validation refuses or reports itself: one outside the
    import folders, one that does not exist or is no folder, and a kept manifest no text can
    hold. Refused, with no fingerprint: a folder that holds more entries than a package does
    (``package_folder_too_large``) and one that cannot be listed (``package_folder_unreadable``).
    """
    try:
        root = _ensure_authorized_package_path(Path(folder_path))
    except HTTPException:
        return None, None
    if not root.is_dir():
        return None, None
    if manifest_text_problem(manifest_text) is not None:
        return None, None
    try:
        return package_fingerprint(root, kept_manifest_sha256=manifest_text_sha256(manifest_text)), None
    except PackageFolderTooLarge as exc:
        return None, _issue("package_folder_too_large", error_text(exc), path=root)
    except OSError as exc:
        reason = exc.strerror or type(exc).__name__
        return None, _issue("package_folder_unreadable", f"The package folder could not be listed: {reason}", path=root)


def _validate_and_load_package(
    folder_path: str | Path,
    *,
    manifest_text: str,
    proposal: bool = False,
) -> tuple[FamilyPackageValidationOut, FamilyPackageBundle | None]:
    """Validate the package at ``folder_path`` and load it for import.

    The manifest is ``manifest_text``, the one CoGA keeps for the import's job: a file in the
    folder is never read as the manifest. Its paths are read relative to the package folder,
    and a file is read only when it lies in the package. Its members are the pedigree: the
    entries of ``family.add_members``, each one PED row for every check a PED's rows get; a
    manifest that names a PED (``ped``) is refused, for the import reads none. The report's
    metadata names the manifest read (``manifest_source``) and its SHA-256 (``manifest_sha256``),
    as the job and the family's package record keep them.
    """
    try:
        root = _ensure_authorized_package_path(Path(folder_path))
    except HTTPException as exc:
        refusal = [
            _issue(
                "package_folder_not_allowed",
                str(exc.detail),
                # As typed, `~` expanded as a string: Path.expanduser raises on a `~` that
                # names no home folder, which is why the guard refused it.
                path=package_folder_path(folder_path),
            )
        ]
        return FamilyPackageValidationOut(valid=False, errors=refusal), None
    errors: list[FamilyImportValidationIssue] = []
    warnings: list[FamilyImportValidationIssue] = []
    summaries: list[FamilyImportDatasetSummary] = []
    metadata: dict[str, Any] = {"schema_version": 1}

    if not root.exists():
        errors.append(_issue("package_folder_missing", "Family package folder does not exist", path=root))
        return FamilyPackageValidationOut(valid=False, errors=errors, warnings=warnings, datasets=summaries), None
    if not root.is_dir():
        errors.append(_issue("package_folder_not_directory", "Family package path is not a directory", path=root))
        return FamilyPackageValidationOut(valid=False, errors=errors, warnings=warnings, datasets=summaries), None

    # A PED folder or a long-read folder that is a symbolic link, reported as Discover reports
    # it. A file the manifest names through one is still read only when it lies in the package
    # (_resolve_package_path).
    warnings.extend(package_folder_link_issues(root))

    manifest_source = MANIFEST_KEPT_IN_COGA
    problem = manifest_text_problem(manifest_text)
    if problem is not None:
        errors.append(_issue("manifest_parse_failed", f"Manifest could not be parsed: {problem}"))
        return FamilyPackageValidationOut(valid=False, errors=errors, warnings=warnings, datasets=summaries), None
    try:
        manifest_payload, manifest = parse_manifest_text(manifest_text)
    except (json.JSONDecodeError, ValueError, ValidationError, yaml.YAMLError) as exc:
        # Told without quoting the manifest: a YAML error's text quotes it around the fault.
        errors.append(_issue("manifest_parse_failed", f"Manifest could not be parsed: {manifest_parse_problem(exc)}"))
        return FamilyPackageValidationOut(valid=False, errors=errors, warnings=warnings, datasets=summaries), None
    manifest_sha256 = manifest_text_sha256(manifest_text)

    metadata = {
        "schema_version": manifest.schema_version,
        "manifest_metadata": manifest.metadata,
        "manifest_source": manifest_source,
        "manifest_sha256": manifest_sha256,
    }
    roi_query = _manifest_roi_value(manifest)
    if roi_query:
        metadata["roi"] = roi_query
    pgt_metadata = _manifest_pgt_metadata(manifest)
    if pgt_metadata:
        metadata["pgt"] = pgt_metadata
    if "schema_version" not in manifest_payload:
        warnings.append(
            _issue(
                "manifest_schema_version_missing",
                "Manifest did not specify schema_version; defaulting to schema_version 1",
            )
        )
    if manifest.schema_version != 1:
        errors.append(
            _issue(
                "manifest_schema_version_unsupported",
                f"Unsupported manifest schema_version {manifest.schema_version}; expected 1",
            )
        )

    family_id = (manifest.family_id or root.name).strip()
    family_issue = family_id_issue(
        family_id, source="the manifest's family_id" if manifest.family_id else "the folder name"
    )
    if family_issue is not None:
        # Nothing else is read under an ID the family cannot be stored under: the PED rows
        # family.add_members adds would carry it too.
        errors.append(family_issue)
        return (
            FamilyPackageValidationOut(
                valid=False,
                errors=errors,
                warnings=warnings,
                datasets=summaries,
                metadata=metadata,
            ),
            None,
        )
    ped: ParsedPed | None = None
    if "ped" in manifest_payload:
        errors.append(
            _issue(
                "manifest_names_a_ped",
                "The manifest names a PED, which the import does not read: name the family's members "
                "under family.add_members",
            )
        )
    elif not _manifest_added_member_entries(manifest):
        errors.append(_issue("members_missing", "The manifest names no members under family.add_members"))
    else:
        # The members are the manifest's alone: each one a PED row, so every PED check (duplicate
        # IDs, parents) is made of them; one without a role gets one from the pedigree, as a PED
        # row does.
        added_rows, added_errors = _manifest_added_ped_rows(manifest, family_id=family_id)
        errors.extend(added_errors)
        if any(issue.code in IDENTIFIER_ISSUE_CODES for issue in added_errors):
            # Nothing else is read under an ID that cannot be stored: its rows are not checked.
            pass
        elif added_rows:
            ped, ped_errors = _parse_ped_text_strict("\n".join(added_rows))
            errors.extend(ped_errors)
        elif not added_errors:
            errors.append(_issue("ped_empty", "family.add_members names no member the package can import"))

    if not proposal:
        errors.extend(manifest_pregnancy_issues(manifest))

    if ped is not None and any(issue.code in IDENTIFIER_ISSUE_CODES for issue in errors):
        # Nothing else is read under an ID that cannot be stored: the dataset summaries and the
        # job's record would carry it.
        ped = None

    if ped is not None:
        errors.extend(_manifest_relationship_issues(manifest, set(ped.sample_ids), ped))
        _derived_statuses, status_errors, status_warnings = _manifest_derived_statuses(manifest, ped)
        errors.extend(status_errors)
        warnings.extend(status_warnings)

        sample_metadata = _normalize_manifest_samples(manifest.samples)
        for sample_id in sample_metadata:
            if sample_id not in set(ped.sample_ids):
                errors.append(
                    _issue(
                        "manifest_sample_unknown",
                        f"Manifest samples section references '{sample_id}', which is not present in the PED",
                        sample_id=sample_id,
                    )
                )

        supported_set = set(SUPPORTED_DATASETS)
        present_datasets = set(manifest.datasets)
        for dataset_type in sorted(present_datasets - supported_set):
            errors.append(
                _issue(
                    "dataset_unsupported",
                    f"Unsupported dataset type in manifest: {dataset_type}",
                    dataset=dataset_type,
                )
            )
            summaries.append(
                FamilyImportDatasetSummary(
                    dataset_type=dataset_type,
                    enabled=True,
                    status="error",
                    message="Unsupported dataset type",
                )
            )

        ped_sample_ids = set(ped.sample_ids)
        for dataset_type in SUPPORTED_DATASETS:
            dataset = manifest.datasets.get(dataset_type)
            if dataset is None:
                continue
            summaries.append(
                _validate_dataset(
                    root=root,
                    dataset_type=dataset_type,
                    dataset=dataset,
                    ped_sample_ids=ped_sample_ids,
                    errors=errors,
                    warnings=warnings,
                    ped=ped,
                    analysis_type=manifest.analysis_type,
                )
            )
        haplotypes = manifest.datasets.get("haplotypes")
        if roi_query and haplotypes is not None and haplotypes.enabled:
            roi_issue = pgt_roi_phasing_issue(
                root, roi=roi_query, family_vcf=haplotypes.family_vcf, index=haplotypes.index
            )
            if roi_issue is not None:
                warnings.append(roi_issue)
        phenotype_summary = _validate_manifest_hpo_annotations(
            root=root,
            manifest=manifest,
            family_id=family_id,
            ped_sample_ids=ped_sample_ids,
            errors=errors,
            warnings=warnings,
        )
        if phenotype_summary is not None:
            summaries.append(phenotype_summary)
        _add_missing_optional_dataset_warnings(warnings, summaries, present_datasets)

    validation = FamilyPackageValidationOut(
        valid=not errors,
        family_id=family_id,
        sample_ids=ped.sample_ids if ped is not None else [],
        errors=errors,
        warnings=warnings,
        datasets=summaries,
        metadata=metadata,
    )
    if errors or ped is None:
        return validation, None
    return validation, FamilyPackageBundle(
        root=root,
        manifest=manifest,
        ped=ped,
        kept_manifest_text=manifest_text,
        manifest_sha256=manifest_sha256,
    )


