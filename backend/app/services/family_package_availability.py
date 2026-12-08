"""What Discover finds of each dataset in a package folder, and the block it drafts for it: a
family VCF, files per sample (``SampleFiles``), the run records, APCAD and the haplotypes, and
the settings of an SNV callset of a caller's own calls."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any, Literal

from fastapi import HTTPException

from ..schemas import (
    FamilyManifestDatasetAvailability,
    FamilyManifestFileAvailability,
    FamilyImportValidationIssue,
)

from .family_package_common import HAPLOTYPE_ORIGIN_ROLES, LONG_READ_DATASET_ROLES, QC_FAMILY_ROLES, UNREADABLE_FILE_ERRORS, UnreadableVcf, _is_uncompressed_vcf, package_path_within, package_text_handle, unreadable_vcf_issue
from .ccnv_output import CCNV_ROLES
from .family_package_mito_table import MITO_TABLE_PATTERNS, read_mito_table, table_id_member
from .small_variant_callsets import caller_from_vcf_header, header_shows_imputation
from .family_package_patterns import _availability_file, _choose_candidate_path, _format_pattern, _index_beside


def _single_sample_id(sample_ids: list[str]) -> str | None:
    """The one sample id when the family has exactly one, else None.

    Family-level datasets (snv, sv_needlr) are one VCF holding every family member's
    genotypes. The long-read pipeline only writes *per-sample* annotated callsets, so
    for a single-sample family the sample's file is the family callset and the
    ``{sample_id}`` patterns may be rendered. With two or more samples that
    substitution would be wrong (it would pick one member's calls and present them as
    the family's), so those patterns are skipped and the package is reported as
    missing its family VCF.
    """
    return sample_ids[0] if len(sample_ids) == 1 else None


def _patterns_for_family_scope(patterns: list[str], sample_id: str | None) -> list[str]:
    """Drop ``{sample_id}`` patterns when there is no single sample to render them
    with -- otherwise they would render an empty segment (``snv//annotation/...``)
    and could match an unrelated file."""
    if sample_id is not None:
        return patterns
    return [pattern for pattern in patterns if "{sample_id}" not in pattern]


def _family_dataset_availability(
    *,
    root: Path,
    family_id: str,
    dataset_type: str,
    patterns: dict[str, list[str]],
    sample_ids: list[str] | None = None,
) -> tuple[FamilyManifestDatasetAvailability, dict[str, Any]]:
    sample_id = _single_sample_id(sample_ids or [])
    vcf_value, vcf_exists = _choose_candidate_path(
        root,
        _patterns_for_family_scope(patterns["family_vcf"], sample_id),
        family_id=family_id,
        sample_id=sample_id,
    )
    if vcf_exists:
        index_value, index_exists = _index_beside(root, vcf_value)
    else:
        index_value, index_exists = _choose_candidate_path(
            root,
            _patterns_for_family_scope(patterns["index"], sample_id),
            family_id=family_id,
            sample_id=sample_id,
        )
    index_optional = dataset_type == "repeats_trgt" and _is_uncompressed_vcf(vcf_value)
    complete = vcf_exists and (index_exists or index_optional)
    files = [_availability_file(root=root, role="family_vcf", path_value=vcf_value, exists=vcf_exists)]
    if index_exists or not index_optional:
        files.append(_availability_file(root=root, role="index", path_value=index_value, exists=index_exists))
    manifest_block = {
        "enabled": complete,
        "family_vcf": vcf_value,
    }
    if index_exists or not index_optional:
        manifest_block["index"] = index_value
    if "annotation_tsv" in patterns:
        annotation_value, annotation_exists = _choose_candidate_path(
            root,
            _patterns_for_family_scope(patterns["annotation_tsv"], sample_id),
            family_id=family_id,
            sample_id=sample_id,
        )
        if annotation_exists:
            files.append(_availability_file(root=root, role="annotation_tsv", path_value=annotation_value, exists=annotation_exists))
            manifest_block["annotation_tsv"] = annotation_value
    return (
        FamilyManifestDatasetAvailability(
            dataset_type=dataset_type,
            enabled=complete,
            complete=complete,
            files=files,
            message=(
                "Available"
                if complete
                else "Expected family VCF was not found"
                if index_optional
                else "Expected family VCF and index were not both found"
            ),
        ),
        manifest_block,
    )


@dataclass(frozen=True)
class SampleFiles:
    """What Discover looks for of a dataset given as files per sample
    (``_sample_files_availability``), and how it proposes what it found. Where the datasets
    differ, the rule says so:

    - ``required``: the roles a sample's entry needs, all found, for the sample to be proposed;
      with none, any optional role found proposes the sample;
    - ``optional``: the roles proposed when found (an index, an annotation, a coverage bedgraph),
      so a CNV callset is not dropped because its bigwig was not produced;
    - ``list_missing_optional``: whether an optional file not found is listed all the same, as
      expected (QDNAseq's segments, PCF's tables), rather than left out;
    - ``unfound_entries``: what the drafted block holds of a sample whose files were not found:
      nothing (``drop``), every sample's expected files when no sample has its files
      (``when_none_found``, shown to be completed by hand), or always (``keep``);
    - ``none_found``: the message when no sample has its files; None for
      "No <dataset> files were found".
    """

    required: tuple[str, ...]
    optional: tuple[str, ...] = ()
    list_missing_optional: bool = False
    unfound_entries: Literal["drop", "when_none_found", "keep"] = "drop"
    none_found: str | None = None


def _every_file_required(*roles: str) -> SampleFiles:
    """A dataset whose files per sample are all required, its expected files drafted when no
    sample has them."""
    return SampleFiles(required=roles, unfound_entries="when_none_found", none_found="No complete per-sample file set found")


# A VCF per sample with its index beside it, when found.
_VCF_PER_SAMPLE = SampleFiles(required=("vcf",), optional=("index",))


# The datasets Discover proposes as files per sample, by dataset.
SAMPLE_FILES: dict[str, SampleFiles] = {
    "wisecondorx": _every_file_required("bins", "segments"),
    "ccnv": _every_file_required(*CCNV_ROLES),
    "paraphase": _every_file_required("json"),
    # Long-read datasets: primary artefact required, companions recorded when present.
    **{
        dataset_type: SampleFiles(required=required_roles, optional=optional_roles)
        for dataset_type, (required_roles, optional_roles) in LONG_READ_DATASET_ROLES.items()
    },
    "qdnaseq": SampleFiles(
        required=("bins",),
        optional=("segments",),
        list_missing_optional=True,
        unfound_entries="keep",
        none_found="No QDNAseq bin CSV files were found",
    ),
    "pcf": SampleFiles(
        required=(),
        optional=("maternal", "paternal"),
        list_missing_optional=True,
        none_found="No PCF segment CSV files were found",
    ),
}


def _sample_files_availability(
    *,
    root: Path,
    family_id: str,
    sample_ids: list[str],
    dataset_type: str,
    patterns: dict[str, list[str]],
    files: SampleFiles,
) -> tuple[FamilyManifestDatasetAvailability, dict[str, Any]]:
    """A dataset given as files per sample, looked up by ``patterns`` for each sample as
    ``files`` says: each file listed, each sample with its files proposed."""
    listed: list[FamilyManifestFileAvailability] = []
    per_sample: dict[str, dict[str, str]] = {}
    # Every sample's expected files, found or not, for the rule's unfound entries.
    every_entry: dict[str, dict[str, str]] = {}
    complete_samples: list[str] = []
    for sample_id in sample_ids:
        entry: dict[str, str] = {}
        expected: dict[str, str] = {}
        sample_complete = True
        for role in files.required:
            path_value, exists = _choose_candidate_path(
                root,
                patterns[role],
                family_id=family_id,
                sample_id=sample_id,
            )
            listed.append(
                _availability_file(root=root, role=role, path_value=path_value, sample_id=sample_id, exists=exists)
            )
            sample_complete = sample_complete and exists
            entry[role] = path_value
            expected[role] = path_value
        for role in files.optional:
            if role not in patterns:
                continue
            path_value, exists = _choose_candidate_path(
                root,
                patterns[role],
                family_id=family_id,
                sample_id=sample_id,
            )
            expected[role] = path_value
            if exists or files.list_missing_optional:
                listed.append(
                    _availability_file(root=root, role=role, path_value=path_value, sample_id=sample_id, exists=exists)
                )
            if exists:
                entry[role] = path_value
        # With no required roles (qc, pcf), any optional artefact makes the sample usable.
        if not files.required:
            sample_complete = bool(entry)
        every_entry[sample_id] = expected
        if sample_complete and entry:
            complete_samples.append(sample_id)
            per_sample[sample_id] = entry
        elif files.unfound_entries == "keep":
            per_sample[sample_id] = expected
    complete = bool(complete_samples)
    if not complete and files.unfound_entries == "when_none_found":
        per_sample = every_entry
    return (
        FamilyManifestDatasetAvailability(
            dataset_type=dataset_type,
            enabled=complete,
            complete=complete,
            files=listed,
            samples=complete_samples,
            message=(
                f"Available for {len(complete_samples)} sample(s)"
                if complete
                else files.none_found or f"No {dataset_type} files were found"
            ),
        ),
        {"enabled": complete, "per_sample": per_sample},
    )


def _mito_table_availability(
    *,
    root: Path,
    sample_ids: list[str],
    item: FamilyManifestDatasetAvailability,
    block: dict[str, Any],
) -> tuple[FamilyManifestDatasetAvailability, dict[str, Any]]:
    """Without a chrM VCF per sample, the ``mito`` dataset from one mtDNA-Server table for
    all samples (the PGT pipeline's ``mito/variants.annotated.txt``): an entry per member the
    table holds rows for, naming the table and the ID its rows carry (the owner's decision of
    2026-10-30). An ID that names no member is said in the message and not imported."""
    for pattern in MITO_TABLE_PATTERNS:
        path = package_path_within(root, pattern)
        if path is None or not path.is_file():
            continue
        try:
            table_ids = read_mito_table(path).ids()
        except (HTTPException, OSError, UnicodeDecodeError):
            continue
        per_sample: dict[str, dict[str, str]] = {}
        unmatched: list[str] = []
        for table_id in table_ids:
            member = table_id_member(table_id, sample_ids)
            if member is None or member in per_sample:
                unmatched.append(table_id)
                continue
            per_sample[member] = {"table": pattern, "table_id": table_id}
        if not per_sample:
            continue
        message = f"Available as the mtDNA-Server table {pattern} for {len(per_sample)} sample(s)"
        if unmatched:
            message += f"; its rows of {', '.join(unmatched)} name no member and are not imported"
        return (
            FamilyManifestDatasetAvailability(
                dataset_type="mito",
                enabled=True,
                complete=True,
                files=[_availability_file(root=root, role="table", path_value=pattern, sample_id=member) for member in per_sample],
                samples=list(per_sample),
                message=message,
            ),
            {"enabled": True, "per_sample": per_sample},
        )
    return item, block


def _with_family_qc_files(
    *,
    root: Path,
    family_id: str,
    patterns: dict[str, list[str]],
    item: FamilyManifestDatasetAvailability,
    block: dict[str, Any],
) -> tuple[FamilyManifestDatasetAvailability, dict[str, Any]]:
    """Add the PGT pipeline's family-level QC tables (ADO/ADI, concordance, KING) to the
    per-sample ``qc`` availability; the dataset is available when either part is."""
    files = list(item.files)
    block = dict(block)
    found: list[str] = []
    for role in QC_FAMILY_ROLES:
        value, exists = _choose_candidate_path(root, patterns[role], family_id=family_id)
        if not exists:
            continue
        files.append(_availability_file(root=root, role=role, path_value=value, exists=exists))
        block[role] = value
        found.append(role)
    if not found:
        return item, block
    block["enabled"] = True
    sample_part = f" for {len(item.samples)} sample(s)" if item.samples else ""
    return (
        item.model_copy(
            update={
                "enabled": True,
                "complete": True,
                "files": files,
                "message": f"Available{sample_part}, with the family's {', '.join(found)} table(s)",
            }
        ),
        block,
    )


def _per_sample_callset_availability(
    *,
    root: Path,
    family_id: str,
    sample_ids: list[str],
    dataset_type: str,
    patterns: dict[str, list[str]],
    fallback: tuple[FamilyManifestDatasetAvailability, dict[str, Any]],
) -> tuple[FamilyManifestDatasetAvailability, dict[str, Any]]:
    """A family-level dataset (``snv``, ``sv_needlr``) as one VCF per sample, when the
    samples have one (the long-read pipeline's ``sample_vcf`` files); else ``fallback``, the
    family VCF's availability. A sample without a file is named in the message: the import
    reads it as having no calls at all."""
    item, block = _sample_files_availability(
        root=root,
        family_id=family_id,
        sample_ids=sample_ids,
        dataset_type=dataset_type,
        patterns={"vcf": patterns["sample_vcf"], "index": patterns["sample_index"]},
        files=_VCF_PER_SAMPLE,
    )
    if not item.complete:
        return fallback
    missing = [sample_id for sample_id in sample_ids if sample_id not in item.samples]
    message = f"Available as one VCF per sample ({len(item.samples)} samples), read as one callset"
    if missing:
        message += f"; none for {', '.join(missing)}, which would have no calls"
    return item.model_copy(update={"message": message}), block


# DeepVariant's FILTER values for records that carry no variant: reference sites
# (RefCall) and sites without reads (NoCall). A whole-genome callset is half of them.
_NON_VARIANT_FILTERS = ("RefCall", "NoCall")


def _vcf_meta_lines(path: Path, *, label: str) -> list[str]:
    """A VCF's ``##`` header lines, read from its header only. A file it cannot read (a gzip
    file cut short in its header, damaged, or not gzip at all) raises ``UnreadableVcf``, named
    with ``label``."""
    lines: list[str] = []
    try:
        with package_text_handle(path) as handle:
            for line in handle:
                if not line.startswith("##"):
                    break
                lines.append(line.rstrip("\n\r"))
    except UNREADABLE_FILE_ERRORS as exc:
        raise UnreadableVcf(path, label=label) from exc
    return lines


def _declared_filters(lines: list[str]) -> set[str]:
    """The FILTER ids the header ``lines`` of a VCF declare."""
    return {match.group(1) for line in lines if (match := _FILTER_ID.match(line))}


_FILTER_ID = re.compile(r"##FILTER=<ID=([^,>]+)")


def _direct_caller(lines: list[str]) -> str | None:
    """The caller of a VCF of a caller's own calls, not imputed genotypes, read from its header
    ``lines`` (``_vcf_meta_lines``): the one the header names (``caller_from_vcf_header``:
    DeepVariant's, also once merged and phased by read-based phasing, as nf-LRSvar's trio
    callset is; GATK HaplotypeCaller's, a short-read WGS family's joint callset, whose header
    describes its physical phasing; Clair3's; Mutect2's), when the header declares no genotype
    posteriors (FORMAT ``GP``, which the loader reads as imputed) and names no imputation or
    statistical phasing tool. None for any other file, whose callset the delivery is asked to
    name."""
    caller = caller_from_vcf_header(lines)
    if caller is None or header_shows_imputation(lines):
        return None
    return caller


def _with_direct_callset_snv_settings(
    root: Path,
    block: dict[str, Any],
    *,
    sample_ids: list[str],
    patterns: dict[str, list[str]],
    errors: list[FamilyImportValidationIssue],
) -> dict[str, Any]:
    """The ``snv`` block with what a callset of direct calls needs: its caller as its
    ``source_format`` (``_direct_caller``: the callset is stored under its caller's name, and a
    per-sample callset is read only so declared) and ``exclude_filters`` for the DeepVariant
    records without a variant. It applies to the long-read pipeline's per-sample annotated
    callsets and to a family VCF of a caller's own calls (nf-LRSvar's merged, phased trio
    callset, a short-read WGS family's GATK callset), when every file's header names one
    caller. Any other callset's block, imputed genotypes and files whose caller is not named
    among them, is returned as it is, for the delivery to name; what the block already says
    wins.

    A file whose header cannot be read (cut short, damaged, not gzip) is refused by name in
    ``errors`` (``dataset_vcf_unreadable``, naming a per-sample file's sample), as Discover
    refuses a NIPT parent's VCF, and the block is returned as it is."""
    per_sample = block.get("per_sample")
    # The files read, each with the sample it is the file of (None for the family VCF).
    named: list[tuple[str | None, Any]]
    if isinstance(per_sample, dict) and per_sample and not block.get("family_vcf"):
        named = [(str(sample_id), entry.get("vcf")) for sample_id, entry in per_sample.items() if isinstance(entry, dict)]
    else:
        named = [(None, block.get("family_vcf"))]
    files: list[tuple[str | None, Path]] = []
    for sample_id, value in named:
        path = package_path_within(root, value) if isinstance(value, str) else None
        if path is not None and path.is_file():
            files.append((sample_id, path))
    try:
        return _direct_callset_settings(block, files=files, sample_ids=sample_ids, patterns=patterns)
    except UnreadableVcf as refused:
        sample_of = next((sample_id for sample_id, path in files if path == refused.path), None)
        errors.append(unreadable_vcf_issue(root, refused, dataset="snv", sample_id=sample_of))
        return block


def _snv_file_label(sample_id: str | None) -> str:
    """What a refusal calls an SNV file: a sample's file, or the family VCF."""
    return f"The SNV file of {sample_id}" if sample_id is not None else "The SNV family VCF"


def _direct_callset_settings(
    block: dict[str, Any],
    *,
    files: list[tuple[str | None, Path]],
    sample_ids: list[str],
    patterns: dict[str, list[str]],
) -> dict[str, Any]:
    """``_with_direct_callset_snv_settings`` read from the block's ``files`` that lie in the
    package, each ``(its sample, its path)``, the sample None for the family VCF. Raises
    ``UnreadableVcf`` for a file whose header cannot be read. Each file's header is read once."""
    headers = [_vcf_meta_lines(path, label=_snv_file_label(sample_id)) for sample_id, path in files]
    if files and files[0][0] is None:
        # The family VCF: a callset of direct calls when its name is the long-read pipeline's
        # one for a sample's calls, or its header names its caller.
        long_read_paths = {
            _format_pattern(pattern, family_id="", sample_id=sample_id)
            for pattern in patterns["sample_vcf"]
            for sample_id in sample_ids
        }
        if block.get("family_vcf") not in long_read_paths and _direct_caller(headers[0]) is None:
            return block
    callers = {_direct_caller(lines) for lines in headers}
    if not files or len(callers) != 1 or None in callers:
        return block
    settings: dict[str, Any] = {"enabled": block.get("enabled", True), "source_format": callers.pop()}
    declared = set.intersection(*(_declared_filters(lines) for lines in headers))
    excluded = [value for value in _NON_VARIANT_FILTERS if value in declared]
    if excluded:
        settings["exclude_filters"] = excluded
    return {**settings, **{key: value for key, value in block.items() if key != "enabled"}}


def _family_role_dataset_availability(
    *,
    root: Path,
    family_id: str,
    dataset_type: str,
    patterns: dict[str, list[str]],
    chosen: dict[str, str] | None = None,
    chosen_note: str | None = None,
) -> tuple[FamilyManifestDatasetAvailability, dict[str, Any]]:
    """Family-level dataset whose roles are independent optional files (pipeline_info).
    ``chosen`` names a role's file outright (the completed run's, for pipeline_info), in
    place of the first file its patterns find; ``chosen_note`` is added to the message."""
    files: list[FamilyManifestFileAvailability] = []
    block: dict[str, Any] = {}
    for role, candidates in patterns.items():
        if chosen and role in chosen:
            path_value, exists = chosen[role], True
        else:
            path_value, exists = _choose_candidate_path(root, candidates, family_id=family_id)
        if not exists:
            continue
        files.append(_availability_file(root=root, role=role, path_value=path_value))
        block[role] = path_value
    complete = bool(block)
    message = "Available" if complete else f"No {dataset_type} files were found"
    if complete and chosen_note:
        message += f"; {chosen_note}"
    return (
        FamilyManifestDatasetAvailability(
            dataset_type=dataset_type,
            enabled=complete,
            complete=complete,
            files=files,
            message=message,
        ),
        {"enabled": complete, **block},
    )


def _apcad_dataset_availability(
    *,
    root: Path,
    family_id: str,
    sample_ids: list[str],
    patterns: dict[str, list[str]],
) -> tuple[FamilyManifestDatasetAvailability, dict[str, Any]]:
    family_vcf_value, family_vcf_exists = _choose_candidate_path(
        root,
        patterns["family_vcf"],
        family_id=family_id,
    )
    index_value, index_exists = _choose_candidate_path(
        root,
        patterns["index"],
        family_id=family_id,
    )
    if family_vcf_exists:
        files = [_availability_file(root=root, role="family_vcf", path_value=family_vcf_value, exists=family_vcf_exists)]
        if index_exists:
            files.append(_availability_file(root=root, role="index", path_value=index_value, exists=index_exists))
        block: dict[str, Any] = {"enabled": True, "family_vcf": family_vcf_value}
        if index_exists:
            block["index"] = index_value
        return (
            FamilyManifestDatasetAvailability(
                dataset_type="apcad",
                enabled=True,
                complete=True,
                files=files,
                message="Available as family APCAD VCF",
            ),
            block,
        )
    trio_item, trio_block = _sample_files_availability(
        root=root,
        family_id=family_id,
        sample_ids=sample_ids,
        dataset_type="apcad",
        patterns={"vcf": patterns["vcf"], "index": patterns["sample_index"]},
        files=_VCF_PER_SAMPLE,
    )
    table_item, table_block = _sample_files_availability(
        root=root,
        family_id=family_id,
        sample_ids=sample_ids,
        dataset_type="apcad",
        patterns={"file": patterns["parental_table"], "segregation": patterns.get("segregation_table", [])},
        files=SampleFiles(required=("file",), optional=("segregation",)),
    )
    if table_item.complete or trio_item.complete:
        # One file per embryo (nf-cmgg/copgtm). The pipeline's table of the sites its APCAD
        # read, where the run wrote one: the points the laboratory's own plots and the PCF
        # segments rest on (the owner's decision of 2026-10-30). Else the embryo's trio VCF,
        # whose embryo column the importer reads against the parents' columns.
        tables = table_block["per_sample"]
        trios = {sample_id: entry for sample_id, entry in trio_block["per_sample"].items() if sample_id not in tables}
        per_sample = {sample_id: tables.get(sample_id) or trios[sample_id] for sample_id in sample_ids if sample_id in tables or sample_id in trios}
        files = [
            file
            for file in (*table_item.files, *trio_item.files)
            if file.exists
            and (file.sample_id in tables if file.role in ("file", "segregation") else file.sample_id in trios)
        ]
        segregation = [sample_id for sample_id, entry in tables.items() if entry.get("segregation")]
        read_as = [
            f"the pipeline's APCAD table for {len(tables)} embryo(s)" if tables else "",
            f"a trio VCF for {len(trios)} embryo(s)" if trios else "",
        ]
        if segregation:
            read_as[0] += f", with its segregation table for {len(segregation)}"

        item = FamilyManifestDatasetAvailability(
            dataset_type="apcad",
            enabled=True,
            complete=True,
            files=files,
            samples=list(per_sample),
            message="Available as " + " and ".join(part for part in read_as if part),
        )
        return item, {"enabled": True, "per_sample": per_sample}
    return _sample_files_availability(
        root=root,
        family_id=family_id,
        sample_ids=sample_ids,
        dataset_type="apcad",
        patterns=patterns,
        files=_every_file_required("bed"),
    )


def _haplotypes_dataset_availability(
    *,
    root: Path,
    family_id: str,
    sample_ids: list[str],
    patterns: dict[str, list[str]],
) -> tuple[FamilyManifestDatasetAvailability, dict[str, Any]]:
    family_vcf_value, family_vcf_exists = _choose_candidate_path(
        root,
        patterns["family_vcf"],
        family_id=family_id,
    )
    index_value, index_exists = _choose_candidate_path(
        root,
        patterns["index"],
        family_id=family_id,
    )
    if family_vcf_exists:
        files = [_availability_file(root=root, role="family_vcf", path_value=family_vcf_value, exists=family_vcf_exists)]
        if index_exists:
            files.append(_availability_file(root=root, role="index", path_value=index_value, exists=index_exists))
        block: dict[str, Any] = {
            "enabled": True,
            "family_vcf": family_vcf_value,
            "source_format": "glimpse2",
        }
        if index_exists:
            block["index"] = index_value
        for role in HAPLOTYPE_ORIGIN_ROLES:
            role_value, role_exists = _choose_candidate_path(root, patterns[role], family_id=family_id)
            if role_exists:
                files.append(_availability_file(root=root, role=role, path_value=role_value, exists=role_exists))
                block[role] = role_value
        return (
            FamilyManifestDatasetAvailability(
                dataset_type="haplotypes",
                enabled=True,
                complete=True,
                files=files,
                message="Available as a phased family VCF",
            ),
            block,
        )
    return _sample_files_availability(
        root=root,
        family_id=family_id,
        sample_ids=sample_ids,
        dataset_type="haplotypes",
        patterns=patterns,
        files=_every_file_required("file", "bcf_index"),
    )
