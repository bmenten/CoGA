"""The validation of a package's interval-track datasets: the copy-number bins and segments
(WisecondorX, QDNAseq, ccnv), coverage, APCAD and PCF."""

from __future__ import annotations

from contextlib import suppress
import csv
from pathlib import Path
from typing import Any


from ..core.coga_logging import error_text
from ..schemas import (
    FamilyImportDatasetSummary,
    FamilyImportValidationIssue,
)

from .family_package_common import PCF_ROLE_KEYS, UNREADABLE_FILE_ERRORS, ParsedPed, _display_path, _issue, _package_path_or_none, _unreadable_reason, whole_package_text_handle
from .ccnv_output import CcnvOutputError, ccnv_vcf_header_problems
from .family_package_ccnv import CCNV_DATASET, ccnv_entry_paths, ccnv_sample_issues, check_ccnv_track_header, read_ccnv_qc_file, read_ccnv_vcf_header
from .nipt import CONVENTIONAL_NIPT_ANALYSIS_TYPE
from .nipt_target_coverage import target_table_missing_columns
from .coverage_content import COVERAGE_CONTENT_KEY, DECLARED_COVERAGE_CONTENTS
from .family_package_dataset_check import DatasetCheck, _note_family_vcf_index, _sample_entry_mapping, _validate_per_sample_id, _warn_file_without_a_record, _whole_vcf_or_refusal


def _check_wisecondorx_entry(check: DatasetCheck, sample_id: str, entry: dict[str, Any]) -> None:
    check.require(entry.get("bins"), "bins", sample_id)
    check.require(entry.get("segments"), "segments", sample_id)


def _check_ccnv_analysis_type(check: DatasetCheck) -> bool:
    """A ccnv dataset (family_package_ccnv.py): ccnv's prenatal output, read for a conventional
    NIPT only."""
    if (check.analysis_type or "").strip() != CONVENTIONAL_NIPT_ANALYSIS_TYPE:
        check.errors.append(
            _issue(
                "ccnv_analysis_type",
                "The ccnv dataset is ccnv's prenatal output: it is read for a conventional NIPT "
                f"(analysis_type: {CONVENTIONAL_NIPT_ANALYSIS_TYPE})",
                dataset=CCNV_DATASET,
            )
        )
    return False


def _check_ccnv_entry(check: DatasetCheck, sample_id: str, entry: dict[str, Any]) -> None:
    """Each sample's entry names its bins, segments, calls VCF and QC file. The QC file is
    read whole and the other files' headers: a file that is no ccnv prenatal output, a calls VCF
    whose header states another result than its QC file, and two files that name different
    samples are errors; a sample named otherwise than its member is a warning. Whether the bins
    and segments hold a row is the import's check, made before it replaces anything."""
    root, errors = check.root, check.errors
    paths = {role: check.require(value, role, sample_id) for role, value in ccnv_entry_paths(entry).items()}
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
        return
    qc_file = _display_path(root, qc_path)
    try:
        qc = read_ccnv_qc_file(qc_path, file=qc_file)
    except CcnvOutputError as exc:
        errors.append(
            _issue("ccnv_qc_invalid", error_text(exc), dataset=CCNV_DATASET, sample_id=sample_id, path=qc_path)
        )
        return
    if calls_path is None or not calls_path.is_file():
        return
    vcf_file = _display_path(root, calls_path)
    try:
        meta_lines, columns = read_ccnv_vcf_header(calls_path, file=vcf_file)
    except CcnvOutputError as exc:
        errors.append(
            _issue("ccnv_file_invalid", error_text(exc), dataset=CCNV_DATASET, sample_id=sample_id, path=calls_path)
        )
        return
    for problem in ccnv_vcf_header_problems(meta_lines, qc, file=vcf_file):
        errors.append(
            _issue("ccnv_results_disagree", problem, dataset=CCNV_DATASET, sample_id=sample_id, path=calls_path)
        )
    name_errors, name_warnings = ccnv_sample_issues(
        sample_id=sample_id,
        entry=entry,
        qc=qc,
        vcf_columns=columns,
        family_sample_ids=check.ped_sample_ids,
        qc_file=qc_file,
        vcf_file=vcf_file,
        path=calls_path,
    )
    errors.extend(name_errors)
    if check.warnings is not None:
        check.warnings.extend(name_warnings)


def _check_coverage_entry(check: DatasetCheck, sample_id: str, entry: dict[str, Any]) -> None:
    """A coverage entry names a BED (``bed``) with what it holds (``content``: ``read_depth``
    or ``log2_ratio``), or a per-target table (``target_table``). A ``content`` that
    is neither is an error: a misspelt declaration must not import as unknown without a word.
    A BED without one is imported as ``unknown`` -- drawn without a depth or log2-ratio axis,
    never read as depth -- and validation says so (``coverage_content_undeclared``)."""
    root, errors, warnings = check.root, check.errors, check.warnings
    if entry.get("target_table"):
        # A capture panel's per-target coverage table (monogenic NIPT); its header
        # must name the columns the parser reads.
        table_path = check.require(entry.get("target_table"), "target_table", sample_id)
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
                return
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
        return
    bed_path = check.require(entry.get("bed") or entry.get("file"), "bed", sample_id)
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


def _check_qdnaseq_entry(check: DatasetCheck, sample_id: str, entry: dict[str, Any]) -> None:
    bins_value = entry.get("bins") or entry.get("file")
    if bins_value is None:
        check.errors.append(
            _issue(
                "dataset_missing_path",
                "QDNAseq sample entries must define bins or file",
                dataset="qdnaseq",
                sample_id=sample_id,
            )
        )
    else:
        check.require(bins_value, "bins", sample_id)
    if entry.get("segments"):
        check.require(entry.get("segments"), "segments", sample_id)


def _validate_apcad_family_files(check: DatasetCheck) -> FamilyImportDatasetSummary | None:
    """An APCAD dataset given as the family's APCAD VCF or one BED; None when it is given as
    entries per embryo. The import refuses an APCAD file without a record, the family VCF and
    each embryo's file."""
    dataset, root, errors = check.dataset, check.root, check.errors
    if dataset.family_vcf:
        family_vcf_path = check.require(dataset.family_vcf, "family_vcf")
        # Read whole as the import reads it: one it cannot read whole is refused by name.
        read = _whole_vcf_or_refusal(
            root, family_vcf_path, dataset="apcad", label="The family APCAD VCF", errors=errors
        )
        if read is not None:
            _warn_file_without_a_record(
                root=root, dataset_type="apcad", path=family_vcf_path, warnings=check.warnings, read=read
            )
        _note_family_vcf_index(
            root=root,
            dataset_type="apcad",
            vcf_path=family_vcf_path,
            index_value=dataset.index,
            errors=errors,
            files=check.files,
        )
    elif dataset.per_sample:
        return None
    elif dataset.bed:
        check.require(dataset.bed, "bed")
    else:
        errors.append(_issue("dataset_missing_path", "APCAD dataset must define bed or per_sample entries", dataset="apcad"))
    return check.summary()


def _check_apcad_entry(check: DatasetCheck, sample_id: str, entry: dict[str, Any]) -> None:
    sample_path = check.require(
        entry.get("bed") or entry.get("file") or entry.get("vcf"),
        "vcf" if entry.get("vcf") and not entry.get("bed") else "bed",
        sample_id,
    )
    _warn_file_without_a_record(
        root=check.root, dataset_type="apcad", path=sample_path, warnings=check.warnings, sample_id=sample_id
    )
    if entry.get("index"):
        check.require(entry.get("index"), "index", sample_id)
    # The embryo's segregation table (nf-cmgg/copgtm), read beside its APCAD.
    if entry.get("segregation"):
        check.require(entry.get("segregation"), "segregation", sample_id)
    _check_apcad_sample_vcf_columns(
        root=check.root,
        sample_id=sample_id,
        entry=entry,
        ped=check.ped,
        errors=check.errors,
        warnings=check.warnings,
    )
    _check_apcad_table_sample(root=check.root, sample_id=sample_id, entry=entry, errors=check.errors)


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


def _validate_pcf_dataset(check: DatasetCheck) -> FamilyImportDatasetSummary:
    """The PCF segment tables, per embryo one per parent. Not a per-sample rule's dataset: an
    entry is read as an object before its sample is checked to be a member, only an embryo whose
    entry names a table is listed, a dataset naming no table is skipped, and one without entries
    is no error."""
    for sample_id, raw_entry in check.dataset.per_sample.items():
        entry = _sample_entry_mapping(
            dataset_type="pcf",
            sample_id=sample_id,
            entry=raw_entry,
            errors=check.errors,
        )
        sample_files = 0
        _validate_per_sample_id(
            dataset_type="pcf",
            sample_id=sample_id,
            ped_sample_ids=check.ped_sample_ids,
            errors=check.errors,
        )
        for role in ("maternal", "paternal"):
            value = _pcf_role_path(entry, role)
            if value is None:
                continue
            sample_files += 1
            check.require(value, role, sample_id)
        if sample_files:
            check.samples.append(sample_id)
    if not check.samples:
        return FamilyImportDatasetSummary(
            dataset_type="pcf",
            enabled=True,
            status="skipped",
            message="No PCF files were provided",
        )
    return check.summary()
