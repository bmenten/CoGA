from __future__ import annotations

from pathlib import Path
import re
from typing import Any, Iterable

from fastapi import HTTPException
import yaml

from ..schemas import (
    FamilyManifestDatasetAvailability,
    FamilyImportValidationIssue,
    FamilyPackageManifestBuildOut,
    FamilyPackageManifestBuildRequest,
)

from .family_identifiers import visible
from .family_package_common import IDENTIFIER_ISSUE_CODES, LONG_READ_DATASET_ROLES, PED_FOLDER, ParsedPed, _display_path, _issue, family_id_issue, package_path_within, sample_id_issues
from .family_package_ccnv import apply_ccnv_package, ccnv_family_block, ccnv_sample_ids
from .family_package_long_read import long_read_family_block, long_read_sample_ids
from .family_package_manifest import _parse_ped_text_strict, ped_member_entries, ped_relatives
from .family_package_nipt import NiptPackageFiles, discover_nipt_package_files, nipt_draft_column_issues
from .family_analysis_types import FETUS_ROLE
from .nipt import MONOGENIC_NIPT_ANALYSIS_TYPE, NIPT_CFDNA_ASSAY
from .family_package_pgt import pgt_ped_indexes, pgt_roi_phasing_issue, pgt_run_context
from .family_package_source import _ensure_authorized_package_path, package_folder_link_issues, package_folder_path
from .family_package_patterns import DATASET_PATTERNS, SHORT_READ_WGS_CALLSET_PATTERNS, _availability_file, _candidate_paths, _glob_candidate_paths, _natural_sort_key
from .family_package_availability import SAMPLE_FILES, SampleFiles, _apcad_dataset_availability, _family_dataset_availability, _family_role_dataset_availability, _haplotypes_dataset_availability, _mito_table_availability, _per_sample_callset_availability, _sample_files_availability, _with_direct_callset_snv_settings, _with_family_qc_files


def _package_ped(root: Path, relative_path: str) -> Path | None:
    """The PED ``relative_path`` names, a path built from the family ID, when it is a file
    in the package; None otherwise. A path the ID leads out of the package is not looked
    up, and a symlink that leads out is not followed: Discover reads no PED from elsewhere."""
    path = package_path_within(root, relative_path)
    return path if path is not None and path.is_file() else None


def _package_peds(root: Path, found: Iterable[Path]) -> list[Path]:
    """The PED files a listing of the package found, in name order, but for one that is a
    symlink leading out of the package, and for a folder named like one (``FAM1.ped/``),
    which is no file to read."""
    return sorted(
        path
        for path in found
        if package_path_within(root, path.relative_to(root).as_posix()) is not None and path.is_file()
    )


def _detect_ped_path(
    root: Path,
    *,
    family_id: str,
    pipeline_ped_folder: bool = False,
) -> tuple[Path | None, list[FamilyImportValidationIssue], list[FamilyImportValidationIssue]]:
    """The family's PED: the one at the top of the package folder, ``<family ID>.ped`` or its
    only ``*.ped``. A PED in the ``ped/`` folder is the PGT pipeline's working copy (it lacks
    the index and does not mark the embryos), which Discover does not read; with
    ``pipeline_ped_folder`` it is found when the top holds none, to compare the package file's
    members with what the pipeline read (``import_watcher_assess._folder_ped_differences``)."""
    errors: list[FamilyImportValidationIssue] = []
    warnings: list[FamilyImportValidationIssue] = []
    preferred = _package_ped(root, f"{family_id}.ped")
    if preferred is not None:
        return preferred, errors, warnings
    ped_files = _package_peds(root, root.glob("*.ped"))
    ped_folder = root / PED_FOLDER
    pipeline_peds = _package_peds(root, ped_folder.glob("*.ped")) if not ped_files and ped_folder.is_dir() else []
    if pipeline_ped_folder and pipeline_peds:
        preferred = _package_ped(root, f"{PED_FOLDER}/{family_id}.ped")
        ped_files = [preferred] if preferred is not None else pipeline_peds
    if len(ped_files) == 1:
        return ped_files[0], errors, warnings
    if len(ped_files) > 1:
        warnings.append(
            _issue(
                "ped_multiple_candidates",
                "Multiple PED files were found: leave one in the folder, or name the members in the package file",
                path=root,
            )
        )
        return None, errors, warnings
    message = "No PED file was found at the top of the family folder"
    if pipeline_peds:
        message = (
            f"{message}: the PED in {PED_FOLDER}/ is the pipeline's working copy and is not read. Put the "
            f"family's pedigree at the top of the folder as {family_id}.ped, with the couple, the embryos "
            "(role=embryo in a column after the sixth) and the index"
        )
    errors.append(_issue("ped_file_missing", message, path=root))
    return None, errors, warnings


# Nextflow names its run records after the run's start: ``execution_report_<stamp>.html``,
# ``execution_trace_<stamp>.txt``, and ``params_<stamp>.json`` a few seconds later.
_NEXTFLOW_STAMP = re.compile(r"_(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})\.[a-z]+$")


_NEXTFLOW_COMPLETED = b"Workflow execution completed successfully"


# The report says how the run ended after its inlined scripts and styles, about 140 kB into
# a report of some MB: a prefix this long holds it, and no report is read whole.
_NEXTFLOW_REPORT_PREFIX_BYTES = 1024 * 1024


def _nextflow_stamped(root: Path, pattern: str) -> dict[str, str]:
    """The package's run records ``pattern`` matches, by the stamp in their names."""
    stamped: dict[str, str] = {}
    for value in _glob_candidate_paths(root, pattern):
        match = _NEXTFLOW_STAMP.search(value)
        if match:
            stamped[match.group(1)] = value
    return stamped


def _nextflow_report_completed(root: Path, value: str) -> bool:
    """Whether a Nextflow execution report says its run completed, from a bounded prefix."""
    path = package_path_within(root, value)
    if path is None or not path.is_file():
        return False
    try:
        with path.open("rb") as handle:
            return _NEXTFLOW_COMPLETED in handle.read(_NEXTFLOW_REPORT_PREFIX_BYTES)
    except OSError:
        return False


def _completed_nextflow_run(root: Path) -> tuple[dict[str, str], str | None]:
    """The run records of the last Nextflow run that completed, by ``pipeline_info`` role,
    and a note saying which run it is; nothing when no report says a run completed.

    A resumed Nextflow session writes a report, a trace and a params file for every start,
    failed ones included, so the newest of each can come from three different runs. The
    run is the newest one whose report says it completed: its report, the trace of the same
    stamp, and the params written at its start (the first params at or after its stamp and
    before the next start; else the last before it)."""
    reports = _nextflow_stamped(root, "pipeline_info/execution_report_*.html")
    completed = [stamp for stamp in sorted(reports) if _nextflow_report_completed(root, reports[stamp])]
    if not completed:
        return {}, None
    stamp = completed[-1]
    traces = _nextflow_stamped(root, "pipeline_info/execution_trace_*.txt")
    params = _nextflow_stamped(root, "pipeline_info/params_*.json")
    later_starts = sorted(value for value in {*reports, *traces} if value > stamp)
    next_start = later_starts[0] if later_starts else None
    chosen = {"execution_report": reports[stamp]}
    if stamp in traces:
        chosen["execution_trace"] = traces[stamp]
    in_run = [value for value in sorted(params) if value >= stamp and (next_start is None or value < next_start)]
    before = [value for value in sorted(params) if value < stamp]
    if in_run or before:
        chosen["params"] = params[in_run[0] if in_run else before[-1]]
    return chosen, f"the records of the run started {stamp}, the last that completed"


def _without_ambiguous_short_read_wgs_callsets(
    root: Path,
    *,
    family_id: str,
    patterns: dict[str, list[str]],
    errors: list[FamilyImportValidationIssue],
) -> dict[str, list[str]]:
    """The ``snv`` patterns, but for a short-read WGS family's annotated callset when the folder
    holds two or more (``SHORT_READ_WGS_CALLSET_PATTERNS``: ``<family>.GRCh38.annotated.vcf.gz``
    beside ``<family>.GRCh38.annotated.gnomad41j.vcf.gz``, say). Which of them is the family's
    callset is not Discover's to guess: it proposes none and refuses by name in ``errors``, so a
    delivery is not imported without its SNVs."""
    found = sorted(
        {
            value
            for pattern in SHORT_READ_WGS_CALLSET_PATTERNS
            for value in _candidate_paths(root, pattern, family_id=family_id)
        },
        key=_natural_sort_key,
    )
    if len(found) < 2:
        return patterns
    errors.append(
        _issue(
            "snv_multiple_candidates",
            f"The folder holds {len(found)} annotated callsets of the family ({', '.join(found)}): leave one "
            "in the folder, or name the family's SNV callset in the package file's snv dataset",
            dataset="snv",
            path=root,
        )
    )
    return {
        **patterns,
        "family_vcf": [pattern for pattern in patterns["family_vcf"] if pattern not in SHORT_READ_WGS_CALLSET_PATTERNS],
    }


def _build_manifest_payload(
    *,
    root: Path,
    family_id: str,
    sample_ids: list[str],
    errors: list[FamilyImportValidationIssue],
    newest_run_records: bool = False,
) -> tuple[dict[str, Any], list[FamilyManifestDatasetAvailability]]:
    """The manifest's datasets as Discover drafts them, and what it found for each.
    ``pipeline_info`` names the records of the last Nextflow run that completed
    (``_completed_nextflow_run``), or with ``newest_run_records`` the newest of each. An SNV
    file whose header cannot be read is refused in ``errors``."""
    scheme = DATASET_PATTERNS
    datasets: dict[str, Any] = {}
    availability: list[FamilyManifestDatasetAvailability] = []
    for dataset_type in ("snv", "sv_needlr", "repeats_trgt"):
        patterns = scheme[dataset_type]
        if dataset_type == "snv":
            patterns = _without_ambiguous_short_read_wgs_callsets(
                root, family_id=family_id, patterns=patterns, errors=errors
            )
        item, block = _family_dataset_availability(
            root=root,
            family_id=family_id,
            dataset_type=dataset_type,
            patterns=patterns,
            sample_ids=sample_ids,
        )
        if not item.complete and dataset_type in ("snv", "sv_needlr") and len(sample_ids) > 1:
            # No joint VCF: the long-read pipeline's one VCF per sample, which the import
            # reads as one callset.
            item, block = _per_sample_callset_availability(
                root=root,
                family_id=family_id,
                sample_ids=sample_ids,
                dataset_type=dataset_type,
                patterns=scheme[dataset_type],
                fallback=(item, block),
            )
        if dataset_type == "snv" and item.complete:
            block = _with_direct_callset_snv_settings(
                root, block, sample_ids=sample_ids, patterns=scheme["snv"], errors=errors
            )
        if not item.complete and dataset_type == "repeats_trgt":
            # No joint TRGT VCF: fall back to the pipeline's per-sample repeat calls.
            sample_item, sample_block = _sample_files_availability(
                root=root,
                family_id=family_id,
                sample_ids=sample_ids,
                dataset_type=dataset_type,
                patterns={
                    "file": scheme[dataset_type]["file"],
                    "index": scheme[dataset_type]["sample_index"],
                },
                files=SampleFiles(required=("file",), optional=("index",)),
            )
            if sample_item.complete:
                item, block = sample_item, sample_block
        availability.append(item)
        datasets[dataset_type] = block

    for dataset_type in ("wisecondorx", "ccnv", "paraphase", *LONG_READ_DATASET_ROLES):
        item, block = _sample_files_availability(
            root=root,
            family_id=family_id,
            sample_ids=sample_ids,
            dataset_type=dataset_type,
            patterns=scheme[dataset_type],
            files=SAMPLE_FILES[dataset_type],
        )
        if dataset_type == "qc":
            item, block = _with_family_qc_files(
                root=root, family_id=family_id, patterns=scheme["qc"], item=item, block=block
            )
        if dataset_type == "mito" and not item.complete:
            item, block = _mito_table_availability(root=root, sample_ids=sample_ids, item=item, block=block)
        availability.append(item)
        datasets[dataset_type] = block

    run_files, run_note = ({}, None) if newest_run_records else _completed_nextflow_run(root)
    item, block = _family_role_dataset_availability(
        root=root,
        family_id=family_id,
        dataset_type="pipeline_info",
        patterns=scheme["pipeline_info"],
        chosen=run_files,
        chosen_note=run_note,
    )
    availability.append(item)
    datasets["pipeline_info"] = block

    item, block = _sample_files_availability(
        root=root,
        family_id=family_id,
        sample_ids=sample_ids,
        dataset_type="qdnaseq",
        patterns=scheme["qdnaseq"],
        files=SAMPLE_FILES["qdnaseq"],
    )
    availability.append(item)
    datasets["qdnaseq"] = block

    item, block = _apcad_dataset_availability(
        root=root,
        family_id=family_id,
        sample_ids=sample_ids,
        patterns=scheme["apcad"],
    )
    availability.append(item)
    datasets["apcad"] = block

    item, block = _sample_files_availability(
        root=root,
        family_id=family_id,
        sample_ids=sample_ids,
        dataset_type="pcf",
        patterns=scheme["pcf"],
        files=SAMPLE_FILES["pcf"],
    )
    availability.append(item)
    datasets["pcf"] = block

    item, block = _haplotypes_dataset_availability(
        root=root,
        family_id=family_id,
        sample_ids=sample_ids,
        patterns=scheme["haplotypes"],
    )
    availability.append(item)
    datasets["haplotypes"] = block

    payload: dict[str, Any] = {
        "schema_version": 1,
        "family_id": family_id,
    }
    payload["samples"] = {sample_id: {} for sample_id in sample_ids}
    payload["datasets"] = datasets
    return payload, availability


def _added_member_ids(family_block: dict[str, Any]) -> list[str]:
    """The sample ids a manifest ``family`` block adds under ``add_members``, stripped of the
    whitespace around them as the validation reads them."""
    raw = family_block.get("add_members")
    if isinstance(raw, dict):
        ids = [str(sample_id).strip() for sample_id in raw]
    elif isinstance(raw, list):
        ids = [
            str(entry.get("sample_id") or entry.get("id")).strip()
            for entry in raw
            if isinstance(entry, dict) and (entry.get("sample_id") or entry.get("id"))
        ]
    else:
        ids = []
    return [sample_id for sample_id in ids if sample_id]


# The order a discovered manifest is written in: who the family is before where its data
# are. Keys not listed (analysis_type) follow in the order they were set.
_MANIFEST_KEY_ORDER = (
    "schema_version",
    "family_id",
    "ped",
    "indications",
    "family",
    "phenotypes",
    "individuals",
    "samples",
    "datasets",
)


def _apply_nipt_package_files(
    payload: dict[str, Any],
    availability: list[FamilyManifestDatasetAvailability],
    *,
    root: Path,
    files: NiptPackageFiles,
) -> None:
    """Make the manifest a monogenic NIPT one: the analysis type, the plasma sample's
    assay tag, the per-sample SNV files, the per-target coverage tables and the parents'
    aligned reads."""
    payload["analysis_type"] = MONOGENIC_NIPT_ANALYSIS_TYPE
    samples = payload.setdefault("samples", {})
    samples[files.cfdna_sample_id] = {**samples.get(files.cfdna_sample_id, {}), "assay": NIPT_CFDNA_ASSAY}
    datasets = payload.setdefault("datasets", {})
    datasets["snv"] = {
        "enabled": True,
        "per_sample": {sample_id: {"vcf": path} for sample_id, path in files.vcfs.items()},
    }
    blocks = {
        "snv": FamilyManifestDatasetAvailability(
            dataset_type="snv",
            enabled=True,
            complete=True,
            files=[
                _availability_file(root=root, role="vcf", path_value=path, sample_id=sample_id)
                for sample_id, path in files.vcfs.items()
            ],
            samples=list(files.vcfs),
            message="Monogenic NIPT: one VCF per parent",
        )
    }
    if files.coverage_tables:
        datasets["coverage"] = {
            "enabled": True,
            "per_sample": {
                sample_id: {"target_table": path} for sample_id, path in files.coverage_tables.items()
            },
        }
        blocks["coverage"] = FamilyManifestDatasetAvailability(
            dataset_type="coverage",
            enabled=True,
            complete=True,
            files=[
                _availability_file(root=root, role="target_table", path_value=path, sample_id=sample_id)
                for sample_id, path in files.coverage_tables.items()
            ],
            samples=list(files.coverage_tables),
            message="Per-target coverage tables",
        )
    if files.alignments:
        # The plasma's and the father's reads, for the genome browser under their calls.
        datasets["alignments"] = {"enabled": True, "per_sample": dict(files.alignments)}
        blocks["alignments"] = FamilyManifestDatasetAvailability(
            dataset_type="alignments",
            enabled=True,
            complete=True,
            files=[
                _availability_file(root=root, role=role, path_value=path, sample_id=sample_id)
                for sample_id, entry in files.alignments.items()
                for role, path in entry.items()
            ],
            samples=list(files.alignments),
            message="The parents' aligned reads",
        )
    for dataset_type, item in blocks.items():
        index = next((i for i, existing in enumerate(availability) if existing.dataset_type == dataset_type), None)
        if index is None:
            availability.append(item)
        else:
            availability[index] = item


def _ordered_manifest(payload: dict[str, Any]) -> dict[str, Any]:
    ordered = {key: payload[key] for key in _MANIFEST_KEY_ORDER if key in payload}
    ordered.update({key: value for key, value in payload.items() if key not in ordered})
    return ordered


def _no_draft_for_an_id(
    *,
    family_id: str | None,
    errors: list[FamilyImportValidationIssue],
    warnings: list[FamilyImportValidationIssue],
) -> FamilyPackageManifestBuildOut:
    """No draft for a package that names a family or sample ID CoGA cannot store (see
    family_identifiers): Discover looks up no file under it (a NUL could not even name
    one), and the ID is corrected where it comes from."""
    return FamilyPackageManifestBuildOut(
        valid=False,
        family_id=family_id,
        manifest_yaml="",
        errors=errors,
        warnings=warnings,
    )


def _absent_parent_id_issues(ped: ParsedPed, *, path: Path | None) -> list[FamilyImportValidationIssue]:
    """A ``sample_id_invalid`` error for each father or mother the PED names but lacks as a
    member, whose ID cannot be stored (see family_identifiers); the message names the first
    member it is a parent of.

    The PED check reports such a parent as missing (``ped_missing_father``,
    ``ped_missing_mother``), but Discover still uses its ID: it looks a NIPT parent's VCF up
    under it, and drafts the parent the PGT pipeline traced into the manifest. So it is held
    to the rule every other ID is, before Discover looks anything up under it or drafts."""
    members = set(ped.sample_ids)
    child_of: dict[str, str] = {}
    for member in ped.members:
        for parent_id in (member.pid, member.mid):
            if parent_id not in {"", "0"} and parent_id not in members:
                child_of.setdefault(parent_id, member.iid)
    return [
        issue
        for parent_id, child_id in child_of.items()
        for issue in sample_id_issues([parent_id], source=f"a parent of {visible(child_id)} in the PED", path=path)
    ]


def discover_family_package_manifest(request: FamilyPackageManifestBuildRequest) -> FamilyPackageManifestBuildOut:
    """Discover's draft of the manifest for the package folder ``request.folder_path``: the
    members from the PED at the top of the folder (or from a long-read package's per-sample
    folders), the datasets from its layout, for the family ``request.family_id`` (the folder's
    name when None). It proposes what a delivery's package file leaves out
    (``import_watcher_assess._proposal``); it reads no manifest in the folder and writes nothing."""
    try:
        root = _ensure_authorized_package_path(Path(request.folder_path))
    except HTTPException as exc:
        # The folder as typed, `~` expanded as a string: a `~` naming no home folder is why
        # the guard refused it, and Path.expanduser would raise on it again.
        typed_folder = package_folder_path(request.folder_path)
        return FamilyPackageManifestBuildOut(
            valid=False,
            manifest_yaml="",
            errors=[
                _issue(
                    "package_folder_not_allowed",
                    str(exc.detail),
                    path=typed_folder,
                )
            ],
        )
    errors: list[FamilyImportValidationIssue] = []
    warnings: list[FamilyImportValidationIssue] = []
    if not root.exists() or not root.is_dir():
        errors.append(
            _issue(
                "package_folder_missing",
                "Family package folder does not exist",
                path=root,
            )
        )
        return FamilyPackageManifestBuildOut(
            valid=False,
            family_id=request.family_id,
            manifest_yaml="",
            errors=errors,
        )
    # A PED folder or a long-read folder that is a symbolic link is followed below, wherever
    # it leads; the user is told which and where.
    warnings.extend(package_folder_link_issues(root))

    # The family the package file names, else the folder's name.
    family_id = (request.family_id or root.name).strip()
    family_source = "the family_id of the request" if request.family_id else "the folder name"
    # An ID the rule takes is one name (no `/` or `\`, not `.` or `..`), so no file
    # Discover names after it lies outside the package.
    family_issue = family_id_issue(family_id, source=family_source)
    if family_issue is not None:
        return _no_draft_for_an_id(family_id=None, errors=[family_issue], warnings=warnings)
    ped_path, ped_errors, ped_warnings = _detect_ped_path(root, family_id=family_id)
    parsed_ped: ParsedPed | None = None
    # A long-read package without a PED (the pipeline writes none for a couple screened
    # for carriership): the members are its per-sample folders.
    folder_sample_ids = long_read_sample_ids(root) if ped_path is None and not ped_warnings else []
    # Nor for a conventional NIPT's ccnv output: its member is the maternal plasma the files are
    # named after.
    ccnv_folder_ids = (
        ccnv_sample_ids(root) if ped_path is None and not ped_warnings and not folder_sample_ids else []
    )
    if not folder_sample_ids and not ccnv_folder_ids:
        errors.extend(ped_errors)
        warnings.extend(ped_warnings)
        if ped_path is not None:
            try:
                parsed_ped, ped_parse_errors = _parse_ped_text_strict(
                    ped_path.read_text(encoding="utf-8")
                )
                errors.extend(ped_parse_errors)
            except UnicodeDecodeError as exc:
                # Where, never the bytes the error's text quotes.
                errors.append(
                    _issue("ped_decode_failed", f"PED file is not UTF-8 text (byte {exc.start + 1}).", path=ped_path)
                )

    if parsed_ped is not None:
        sample_ids = parsed_ped.sample_ids
        errors.extend(sample_id_issues(sample_ids, source="in the PED", path=ped_path))
        errors.extend(_absent_parent_id_issues(parsed_ped, path=ped_path))
    else:
        sample_ids = []
    if parsed_ped is not None:
        if len(parsed_ped.family_ids) > 1:
            errors.append(
                _issue(
                    "ped_multiple_families",
                    f"PED contains multiple family IDs: {', '.join(parsed_ped.family_ids)}",
                    path=ped_path,
                )
            )
        for ped_family_id in parsed_ped.family_ids:
            if ped_family_id != family_id:
                errors.append(
                    _issue(
                        "ped_family_mismatch",
                        f"PED family ID '{ped_family_id}' does not match selected family_id '{family_id}'",
                        path=ped_path,
                    )
                )
                ped_family_issue = family_id_issue(ped_family_id, source="in the PED", path=ped_path)
                if ped_family_issue is not None:
                    errors.append(ped_family_issue)

    # The family block: a long-read package's per-sample folders. Members it adds count as
    # samples for the per-sample datasets below.
    parent_ids = (
        {member.pid for member in parsed_ped.members if member.pid not in {"", "0"}}
        | {member.mid for member in parsed_ped.members if member.mid not in {"", "0"}}
        if parsed_ped is not None
        else set()
    )
    if any(issue.code in IDENTIFIER_ISSUE_CODES for issue in errors):
        return _no_draft_for_an_id(family_id=family_id, errors=errors, warnings=warnings)
    roi, traced_parent, run_warnings = pgt_run_context(root, sample_ids=sample_ids, parent_ids=parent_ids)
    warnings.extend(run_warnings)
    family_block: dict[str, Any] = {}
    added_source = "the name of its per-sample folder"
    if folder_sample_ids:
        family_block, folder_warnings = long_read_family_block(root, folder_sample_ids)
        warnings.extend(folder_warnings)
    elif ccnv_folder_ids:
        family_block, ccnv_warnings = ccnv_family_block(ccnv_folder_ids)
        warnings.extend(ccnv_warnings)
        added_source = "the name of its ccnv output"
    added_ids = [sample_id for sample_id in _added_member_ids(family_block) if sample_id not in sample_ids]
    added_issues = sample_id_issues(added_ids, source=added_source)
    if added_issues:
        return _no_draft_for_an_id(family_id=family_id, errors=[*errors, *added_issues], warnings=warnings)
    sample_ids = [*sample_ids, *added_ids]

    # The PED Discover read, said with the draft; the draft names its members itself.
    ped_relative_path = _display_path(root, ped_path) if ped_path is not None else None
    manifest_payload, availability = _build_manifest_payload(
        root=root,
        family_id=family_id,
        sample_ids=sample_ids,
        errors=errors,
        # The PGT pipeline's region and traced parent are read from its newest params
        # (pgt_run_context): its run records stay the newest too, so both name one run.
        newest_run_records=roi is not None or traced_parent is not None,
    )
    # A conventional NIPT's ccnv output makes the draft a conventional NIPT one.
    apply_ccnv_package(manifest_payload)
    nipt_files: NiptPackageFiles | None = None
    if parsed_ped is not None and not manifest_payload["datasets"].get("snv", {}).get("enabled"):
        # No joint VCF: a monogenic NIPT pair has one VCF per parent instead. A parent's VCF
        # that cannot be read is refused by name.
        nipt_files = discover_nipt_package_files(root, parsed_ped, errors)
        if nipt_files is not None:
            _apply_nipt_package_files(manifest_payload, availability, root=root, files=nipt_files)
            warnings.append(
                _issue(
                    "nipt_pair_detected",
                    f"Found a monogenic NIPT pair: {nipt_files.cfdna_sample_id} (the mother) is taken as "
                    f"the maternal-plasma cfDNA and {nipt_files.father_sample_id} as the father of "
                    f"{nipt_files.fetus_sample_id}. Check both before importing.",
                    dataset="snv",
                )
            )
            for sample_id, note in nipt_files.alignment_notes.items():
                warnings.append(
                    _issue(
                        "nipt_alignment_not_proposed",
                        f"No aligned reads are proposed for {sample_id}: {note}. Name its alignment in "
                        "the package to see its reads in the genome browser.",
                        dataset="alignments",
                    )
                )
    # A PGT family's indexes, from its PED (one with embryos; a NIPT pair's fetus is none): with
    # the inheritance model set, the import derives their status for the indication as it does
    # the affected parent's.
    index_roles: dict[str, str] = {}
    indexes: list[str] = []
    if parsed_ped is not None and nipt_files is None:
        index_roles, indexes, index_warnings = pgt_ped_indexes(parsed_ped)
        warnings.extend(index_warnings)
    # The run's region and the parent it traced make indication 1: a run knows one region.
    if roi or traced_parent or indexes:
        indication: dict[str, Any] = {}
        if roi:
            indication["roi"] = roi
        if traced_parent:
            indication["affected_parents"] = [traced_parent]
        if indexes:
            indication["indexes"] = indexes
        manifest_payload["indications"] = [indication]
    if parsed_ped is not None:
        # The PED's members as the draft names them (the import reads no PED), an index without a
        # role in the PED with the one its place in the pedigree gives it; the carriers its rows
        # mark, and the relatives its related_to columns link.
        entries, carriers = ped_member_entries(parsed_ped)
        for entry in entries:
            if "role" not in entry and entry["sample_id"] in index_roles:
                entry["role"] = index_roles[entry["sample_id"]]
            # A monogenic NIPT pair's child is its pregnancy's fetus.
            if "role" not in entry and nipt_files is not None and entry["sample_id"] == nipt_files.fetus_sample_id:
                entry["role"] = FETUS_ROLE
        family_block["add_members"] = entries
        if carriers:
            family_block["members"] = carriers
        relatives = ped_relatives(parsed_ped)
        if relatives:
            family_block["relationships"] = {"relatives": relatives}
    if family_block:
        manifest_payload["family"] = family_block
    # A NIPT file whose one column is named neither as its member nor in its entry, which the
    # import reads as the member's calls all the same: said before the manifest is written,
    # as the validation says it.
    warnings.extend(nipt_draft_column_issues(root, manifest_payload, family_sample_ids=sample_ids))
    haplotypes_block = manifest_payload.get("datasets", {}).get("haplotypes")
    if isinstance(haplotypes_block, dict) and haplotypes_block.get("enabled") and isinstance(roi, str):
        roi_issue = pgt_roi_phasing_issue(
            root, roi=roi, family_vcf=haplotypes_block.get("family_vcf"), index=haplotypes_block.get("index")
        )
        if roi_issue is not None:
            warnings.append(roi_issue)
    manifest_yaml = yaml.safe_dump(
        _ordered_manifest(manifest_payload),
        sort_keys=False,
        default_flow_style=False,
    )
    for item in availability:
        if not item.complete:
            warnings.append(
                _issue(
                    "dataset_not_detected",
                    item.message or f"{item.dataset_type} files were not detected",
                    dataset=item.dataset_type,
                )
            )

    return FamilyPackageManifestBuildOut(
        valid=not errors,
        family_id=family_id,
        ped_path=ped_relative_path,
        sample_ids=sample_ids,
        manifest_yaml=manifest_yaml,
        datasets=availability,
        errors=errors,
        warnings=warnings,
    )
