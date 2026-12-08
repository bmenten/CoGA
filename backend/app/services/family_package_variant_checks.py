"""The validation of a package's variant datasets: the family VCFs of SNVs, NeedlR SVs and TRGT
repeats, a per-sample SNV callset, the phased haplotypes, Paraphase's results and the
long-read datasets given per sample (CNV, mito, alignments, QC)."""

from __future__ import annotations

from functools import partial
import json
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from ..core.coga_logging import error_text
from ..schemas import (
    FamilyImportDatasetSummary,
    FamilyImportValidationIssue,
)

from .family_package_common import HAPLOTYPE_ORIGIN_ROLES, LONG_READ_DATASET_ROLES, QC_FAMILY_ROLES, UNREADABLE_FILE_ERRORS, ManifestDataset, _display_path, _is_uncompressed_vcf, _issue, VcfSampleColumnError, vcf_sample_alias_map
from .family_package_mito_table import MitoTable, mito_sample_calls, read_mito_table
from .family_package_nipt import nipt_vcf_column_issue
from .nipt import MONOGENIC_NIPT_ANALYSIS_TYPE
from .small_variant_callsets import is_callset_name, is_direct_callset, is_family_vcf_callset
from .family_package_dataset_check import DatasetCheck, EntryCheck, _RECORD_REQUIRED_DATASETS, _note_family_vcf_index, _read_sample_vcf, _require_file, _validate_vcf_index, _warn_file_without_a_record, _whole_vcf_or_refusal


# What a refusal calls a dataset's family VCF.
_FAMILY_VCF_LABELS = {
    "snv": "The SNV family VCF",
    "sv_needlr": "The NeedlR family VCF",
    "repeats_trgt": "The TRGT family VCF",
}


def _validate_family_vcf_dataset(check: DatasetCheck) -> FamilyImportDatasetSummary | None:
    """The family VCF of ``snv``, ``sv_needlr`` and ``repeats_trgt``; None when the dataset is
    given as entries per sample and no family VCF: the long-read pipeline writes
    repeats/<sample>/<sample>_tr.vcf.gz and one annotated SV VCF per sample, and a per-sample SNV
    callset is read as one."""
    dataset, dataset_type, root, errors = check.dataset, check.dataset_type, check.root, check.errors
    if dataset.per_sample and not dataset.family_vcf:
        return None
    vcf_path = check.require(dataset.family_vcf, "family_vcf")
    # Read whole as the import reads it, before anything is written: one it cannot read whole
    # is refused by name. Every dataset read through here (snv, sv_needlr, repeats_trgt)
    # refuses a family VCF without a record.
    read = _whole_vcf_or_refusal(
        root, vcf_path, dataset=dataset_type, label=_FAMILY_VCF_LABELS[dataset_type], errors=errors
    )
    if read is not None:
        _warn_file_without_a_record(
            root=root, dataset_type=dataset_type, path=vcf_path, warnings=check.warnings, read=read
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
            files=check.files,
        )
    if dataset_type == "snv" and dataset.annotation_tsv:
        check.require(dataset.annotation_tsv, "annotation_tsv")
    if dataset_type == "snv":
        _check_snv_callset_named(dataset, vcf_path, errors)
        if read is not None:
            _check_snv_columns_one_sample_each(dataset, read.columns, check.ped_sample_ids, errors)
    return check.summary()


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


def _check_per_sample_snv_caller(check: DatasetCheck) -> bool:
    """``snv.per_sample``: an SNV callset of one file per sample.

    Two kinds are read. A monogenic NIPT's files (the plasma and the father, Mutect2
    tumour-only calls whose GT says nothing of the genotype), and a callset of germline calls
    made one sample at a time (the long-read pipeline's), which the dataset declares by its
    caller (``source_format: deepvariant``, ``clair3``…: a direct callset's name,
    small_variant_callsets.py). Anything else is refused: a NIPT pair's files read as germline
    calls would give every call the genotype Mutect2 wrote.
    """
    source_format = str((check.dataset.model_extra or {}).get("source_format") or "").strip()
    if check.analysis_type != MONOGENIC_NIPT_ANALYSIS_TYPE and not is_direct_callset(source_format):
        check.errors.append(
            _issue(
                "dataset_per_sample_unsupported",
                "A per-sample SNV callset (snv.per_sample) is read for a monogenic NIPT family "
                "(analysis_type: monogenic_nipt), or as a callset of germline calls made one "
                "sample at a time when the dataset names the caller that made it (source_format: "
                "deepvariant, clair3, haplotypecaller…); otherwise give a joint VCF as snv.family_vcf",
                dataset="snv",
            )
        )
    return False


def _check_per_sample_snv_entry(check: DatasetCheck, sample_id: str, entry: dict[str, Any]) -> None:
    """Each file of a per-sample SNV callset must hold exactly one sample (it is bound to its
    entry's sample)."""
    root, errors, warnings = check.root, check.errors, check.warnings
    vcf_path = check.require(entry.get("vcf") or entry.get("file"), "vcf", sample_id)
    # Read whole as the import reads it: one it cannot read whole (a BGZF file cut in its
    # records included) is refused by name, before anything is written.
    read = _whole_vcf_or_refusal(
        root, vcf_path, dataset="snv", label=f"The SNV file of {sample_id}", errors=errors, sample_id=sample_id
    )
    if read is None or vcf_path is None:
        return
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
    elif check.analysis_type == MONOGENIC_NIPT_ANALYSIS_TYPE and warnings is not None:
        # The import reads a NIPT file's one column as the entry's sample whatever its
        # name: a column named otherwise is warned of, not refused.
        column_issue = nipt_vcf_column_issue(
            root,
            sample_id,
            entry,
            vcf_path=vcf_path,
            column=columns[0],
            family_sample_ids=check.ped_sample_ids,
        )
        if column_issue is not None:
            warnings.append(column_issue)


def _validate_haplotype_family_vcf(check: DatasetCheck) -> FamilyImportDatasetSummary | None:
    """The phased family VCF of the ``haplotypes`` dataset; None when the dataset names none."""
    dataset, root, errors = check.dataset, check.root, check.errors
    if not dataset.family_vcf:
        return None
    family_vcf_path = check.require(dataset.family_vcf, "family_vcf")
    _note_family_vcf_index(
        root=root,
        dataset_type="haplotypes",
        vcf_path=family_vcf_path,
        index_value=dataset.index,
        errors=errors,
        files=check.files,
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
        if column not in check.ped_sample_ids
    )
    extra = dataset.model_extra or {}
    for role in HAPLOTYPE_ORIGIN_ROLES:
        if extra.get(role):
            check.require(extra.get(role), role)
    return check.summary()


def _check_haplotype_entry(check: DatasetCheck, sample_id: str, entry: dict[str, Any]) -> None:
    check.require(entry.get("file"), "file", sample_id)
    check.require(entry.get("index") or entry.get("bcf_index"), "index", sample_id)


def _check_paraphase_entry(check: DatasetCheck, sample_id: str, entry: dict[str, Any]) -> None:
    json_path = check.require(entry.get("json"), "json", sample_id)
    if json_path is None or not json_path.is_file():
        return
    try:
        json.loads(json_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        check.errors.append(
            _issue(
                "dataset_json_invalid",
                f"Paraphase JSON for sample '{sample_id}' does not parse: {exc.msg}",
                dataset="paraphase",
                sample_id=sample_id,
                path=json_path,
            )
        )
    except UNREADABLE_FILE_ERRORS + (UnicodeDecodeError,):
        check.errors.append(
            _issue(
                "dataset_json_invalid",
                f"Paraphase JSON for sample '{sample_id}' ({_display_path(check.root, json_path)}) could not be"
                f" read as UTF-8 text. Copy it again from where the pipeline wrote it.",
                dataset="paraphase",
                sample_id=sample_id,
                path=json_path,
            )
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


def _check_role_entry(
    check: DatasetCheck,
    sample_id: str,
    entry: dict[str, Any],
    *,
    required_roles: tuple[str, ...],
    optional_roles: tuple[str, ...],
) -> None:
    """An entry of a dataset the pipeline writes per sample (the long-read datasets, and TRGT
    and NeedlR given per sample): its required roles must resolve to an existing file; its
    optional roles are checked only when declared, so a package that ran without (say) mosdepth
    still validates."""
    for role in required_roles:
        path = check.require(entry.get(role), role, sample_id)
        read = _read_sample_vcf(
            check.root, path, dataset_type=check.dataset_type, role=role, sample_id=sample_id, errors=check.errors
        )
        if check.dataset_type in _RECORD_REQUIRED_DATASETS and read is not None:
            _warn_file_without_a_record(
                root=check.root,
                dataset_type=check.dataset_type,
                path=path,
                warnings=check.warnings,
                sample_id=sample_id,
                read=read,
            )
    for role in optional_roles:
        if entry.get(role):
            path = check.require(entry.get(role), role, sample_id)
            _read_sample_vcf(
                check.root, path, dataset_type=check.dataset_type, role=role, sample_id=sample_id, errors=check.errors
            )


def _role_entry(dataset_type: str) -> EntryCheck:
    """The entry check of a dataset whose entries name its ``_PER_SAMPLE_DATASET_ROLES``."""
    required_roles, optional_roles = _PER_SAMPLE_DATASET_ROLES[dataset_type]
    return partial(_check_role_entry, required_roles=required_roles, optional_roles=optional_roles)


def _check_mito_entry(check: DatasetCheck, sample_id: str, entry: dict[str, Any]) -> None:
    """A mito entry names its chrM VCF, or its sample's rows of one mtDNA-Server table for all
    samples (family_package_mito_table), which take the place of the VCF's required role."""
    required_roles, optional_roles = _PER_SAMPLE_DATASET_ROLES["mito"]
    from_table = bool(entry.get("table")) and not (entry.get("vcf") or entry.get("file"))
    if from_table:
        _check_mito_table_entry(
            root=check.root, sample_id=sample_id, entry=entry, errors=check.errors, files=check.files, tables=check.mito_tables
        )
    _check_role_entry(
        check, sample_id, entry, required_roles=() if from_table else required_roles, optional_roles=optional_roles
    )


def _check_qc_family_tables(check: DatasetCheck) -> bool:
    """The PGT pipeline writes part of its QC per family (one ADO/ADI table, one KING table for
    all samples), so a qc dataset may declare those files beside, or instead of, its per-sample
    entries."""
    extra = check.dataset.model_extra or {}
    declared_family_roles = [role for role in QC_FAMILY_ROLES if extra.get(role)]
    for role in declared_family_roles:
        check.require(extra.get(role), role)
    return bool(declared_family_roles)


def _check_qc_entry(check: DatasetCheck, sample_id: str, entry: dict[str, Any]) -> None:
    """A qc entry names one QC artefact at least: none is required, each is read when named."""
    required_roles, optional_roles = _PER_SAMPLE_DATASET_ROLES["qc"]
    _check_role_entry(check, sample_id, entry, required_roles=required_roles, optional_roles=optional_roles)
    if not any(entry.get(role) for role in optional_roles):
        check.errors.append(
            _issue(
                "dataset_missing_path",
                f"QC dataset for sample '{sample_id}' declares no QC artefact",
                dataset="qc",
                sample_id=sample_id,
            )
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
