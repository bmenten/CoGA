"""The check of one package dataset (``DatasetCheck``) and the routine of a dataset given as
entries per sample (``PerSampleRule``, ``_validate_per_sample_dataset``), with the file
checks the datasets' checks share: a required file, a VCF's index, a VCF read whole as the
import reads it, a data file without a record."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
import zlib


from ..schemas import (
    FamilyImportDatasetSummary,
    FamilyImportValidationIssue,
)

from .family_package_common import ManifestDataset, PackageVcfRead, PackageVcfReader, ParsedPed, _display_path, _issue, _resolve_package_path, _vcf_index_candidates, read_package_vcf_whole, unreadable_vcf_issue, UnreadableVcf, vcf_holds_a_data_line
from .assembly_lengths import assembly_contradiction
from .family_package_mito_table import MitoTable
from .vcf_content import VcfContent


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
    (``read``, from ``DatasetCheck.read_vcf``, which refuses one it cannot read); another file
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


# The VCFs of a sample's entry the validation reads whole, by dataset and role, with what a
# refusal calls each ({sample} the entry's sample).
_SAMPLE_VCF_LABELS = {
    ("sv_needlr", "vcf"): "The NeedlR file of {sample}",
    ("repeats_trgt", "file"): "The TRGT VCF of {sample}",
    ("mito", "vcf"): "The chrM VCF of {sample}",
    ("mito", "sv_vcf"): "The chrM SV VCF of {sample}",
    ("cnv", "vcf"): "The CNV VCF of {sample}",
}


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


@dataclass
class DatasetCheck:
    """One dataset of a package as the validation reads it (``_validate_dataset``), and what the
    check found: the files the dataset names (``files``), the samples it has entries for
    (``samples``), and the errors and warnings it adds to the package's."""

    root: Path
    dataset_type: str
    dataset: ManifestDataset
    ped_sample_ids: set[str]
    errors: list[FamilyImportValidationIssue]
    warnings: list[FamilyImportValidationIssue] | None
    ped: ParsedPed | None
    analysis_type: str | None
    # The assembly the package is stored under; None when it is not known yet (Discover's draft).
    assembly: str | None = None
    files: list[str] = field(default_factory=list)
    samples: list[str] = field(default_factory=list)
    # An mtDNA-Server table holds every sample's rows: it is read once for all the mito entries.
    mito_tables: dict[Path, MitoTable] = field(default_factory=dict)
    # What each VCF read whole says of its genome and annotation, with the sample it is the file of
    # (None for a family VCF): the checks of the dataset's content read it.
    contents: list[tuple[str | None, VcfContent]] = field(default_factory=list)
    errors_before: int = field(init=False)

    def __post_init__(self) -> None:
        self.errors_before = len(self.errors)

    def require(self, value: str | None, field_name: str, sample_id: str | None = None) -> Path | None:
        """The dataset's file ``value``, required (``_require_file``)."""
        return _require_file(
            root=self.root,
            dataset_type=self.dataset_type,
            value=value,
            field_name=field_name,
            errors=self.errors,
            files=self.files,
            sample_id=sample_id,
        )

    def read_vcf(self, path: Path | None, *, label: str, sample_id: str | None = None) -> PackageVcfRead | None:
        """A package VCF read whole, to its end, by the import's readers of the dataset's files
        (``read_package_vcf_whole``, ``_VCF_READERS``), before the import writes anything; None
        when there is no file here to read, or when it cannot be read whole: a gzip file cut
        short or damaged, a BGZF file without its end-of-file block, wherever it was cut, a file
        named ``.gz`` that is not gzip, one whose last record is cut short, one larger than the
        import reads. Such a file is refused by name in ``errors`` (``dataset_vcf_unreadable``,
        ``dataset_vcf_record_cut``, ``dataset_vcf_too_large``, naming ``sample_id`` where given),
        never by the error's text, which can quote the file. So is one called on another genome
        build than the package's (``refuse_another_assembly``)."""
        if path is None or not path.is_file():
            return None
        try:
            read = read_package_vcf_whole(path, label=label, readers=_VCF_READERS[self.dataset_type])
        except UnreadableVcf as refused:
            self.errors.append(
                unreadable_vcf_issue(self.root, refused, dataset=self.dataset_type, sample_id=sample_id)
            )
            return None
        self.refuse_another_assembly(read.content.contig_lengths, path=path, label=label, sample_id=sample_id)
        self.contents.append((sample_id, read.content))
        return read

    def refuse_another_assembly(
        self, declared: Mapping[str, int], *, path: Path, label: str, sample_id: str | None = None
    ) -> None:
        """An error for a VCF whose header's chromosome lengths (``declared``) are not those of the
        package's assembly (``assembly_contradiction``): each variant would be stored at another
        place of the genome."""
        contradiction = assembly_contradiction(declared, self.assembly)
        if contradiction is not None:
            self.errors.append(
                _issue(
                    "dataset_vcf_other_assembly",
                    f"{label} ({_display_path(self.root, path)}) {contradiction}. Every variant would be "
                    "stored at another place of the genome: deliver it for a project of its own assembly, or "
                    "the VCF called on this one.",
                    dataset=self.dataset_type,
                    sample_id=sample_id,
                    path=path,
                )
            )

    def summary(self) -> FamilyImportDatasetSummary:
        """The dataset's row in the report: an error when the check added one."""
        return FamilyImportDatasetSummary(
            dataset_type=self.dataset_type,
            enabled=True,
            status="error" if len(self.errors) > self.errors_before else "valid",
            files=list(dict.fromkeys(self.files)),
            samples=self.samples,
        )


# What is checked of one sample's entry: (the dataset's check, the sample, its entry).
EntryCheck = Callable[[DatasetCheck, str, dict[str, Any]], None]


def _names_no_files_of_its_own(check: DatasetCheck) -> bool:
    return False


def _given_as_entries(check: DatasetCheck) -> FamilyImportDatasetSummary | None:
    return None


@dataclass(frozen=True)
class PerSampleRule:
    """How a dataset given as one entry per sample (``per_sample: {<sample>: {<role>: <path>}}``)
    is validated (``_validate_per_sample_dataset``). Every entry's sample must be a member and
    its entry an object; what else differs between the datasets, the rule says:

    - ``check_entry``: what is checked of each sample's entry;
    - ``per_sample_missing``: the error for a dataset without an entry, in the dataset's own
      words; None where the dataset is validated as entries only when it has them;
    - ``check_dataset``: what is checked of the dataset before its entries (its analysis type,
      its caller, files of its own); it says whether the dataset names files of its own beside its
      entries, which make a dataset without an entry whole (the PGT pipeline's family QC tables);
    - ``family_level``: for a dataset that may be given as family files instead (a family VCF,
      an APCAD BED), their validation and its summary; None when the dataset is given as entries.
    """

    check_entry: EntryCheck
    per_sample_missing: str | None = None
    check_dataset: Callable[[DatasetCheck], bool] = _names_no_files_of_its_own
    family_level: Callable[[DatasetCheck], FamilyImportDatasetSummary | None] = _given_as_entries


def _validate_per_sample_dataset(check: DatasetCheck, rule: PerSampleRule) -> FamilyImportDatasetSummary:
    """A dataset's entries per sample validated by its ``rule``, one sample after the other."""
    family_summary = rule.family_level(check)
    if family_summary is not None:
        return family_summary
    names_files_of_its_own = rule.check_dataset(check)
    if rule.per_sample_missing is not None and not check.dataset.per_sample and not names_files_of_its_own:
        check.errors.append(_issue("dataset_per_sample_missing", rule.per_sample_missing, dataset=check.dataset_type))
    for sample_id, raw_entry in check.dataset.per_sample.items():
        check.samples.append(sample_id)
        _validate_per_sample_id(
            dataset_type=check.dataset_type,
            sample_id=sample_id,
            ped_sample_ids=check.ped_sample_ids,
            errors=check.errors,
        )
        entry = _sample_entry_mapping(
            dataset_type=check.dataset_type,
            sample_id=sample_id,
            entry=raw_entry,
            errors=check.errors,
        )
        rule.check_entry(check, sample_id, entry)
    return check.summary()


def _read_sample_vcf(check: DatasetCheck, path: Path | None, *, role: str, sample_id: str) -> PackageVcfRead | None:
    """A sample's VCF under ``role`` read whole (``DatasetCheck.read_vcf``) when the dataset's
    entry holds one there (``_SAMPLE_VCF_LABELS``); None for any other file (an alignment, an
    index, a QC file), one not here, and one refused."""
    label = _SAMPLE_VCF_LABELS.get((check.dataset_type, role))
    if label is None:
        return None
    return check.read_vcf(path, label=label.format(sample=sample_id), sample_id=sample_id)
