from __future__ import annotations

from collections.abc import Callable
import json
from pathlib import Path
from typing import Any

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
    HpoAnnotationImportRow,
    parse_manifest_inline_hpo,
)

from .family_package_common import CORE_DATASETS, IDENTIFIER_ISSUE_CODES, MANIFEST_KEPT_IN_COGA, FamilyPackageBundle, ManifestDataset, PackageManifest, ParsedPed, SUPPORTED_DATASETS, _issue, family_id_issue, manifest_text_problem, manifest_text_sha256
from .family_package_manifest import _manifest_added_member_entries, _manifest_added_ped_rows, _manifest_relationship_issues, _normalize_manifest_samples, _parse_ped_text_strict
from .family_indications import MAX_INDICATIONS
from .family_package_pgt_metadata import _manifest_indication_statuses
from .family_package_fingerprint import PackageFingerprint, PackageFolderTooLarge, package_fingerprint
from .family_package_pgt import pgt_roi_phasing_issue
from .family_package_source import _ensure_authorized_package_path, manifest_parse_problem, package_folder_link_issues, package_folder_path, parse_manifest_text
from .family_package_ccnv import CCNV_DATASET
from .family_analysis_types import PREGNANCY_ANALYSIS_TYPES, is_pregnancy_analysis_type, pregnancy_id_problem
from .family_identifiers import visible
from .family_package_content_checks import content_warnings
from .family_package_dataset_check import DatasetCheck, PerSampleRule, _validate_per_sample_dataset
from .family_package_variant_checks import _check_haplotype_entry, _check_mito_entry, _check_paraphase_entry, _check_per_sample_snv_caller, _check_per_sample_snv_entry, _check_qc_entry, _check_qc_family_tables, _role_entry, _validate_family_vcf_dataset, _validate_haplotype_family_vcf
from .family_package_track_checks import _check_apcad_entry, _check_ccnv_analysis_type, _check_ccnv_entry, _check_coverage_entry, _check_qdnaseq_entry, _check_wisecondorx_entry, _validate_apcad_family_files, _validate_pcf_dataset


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


def manifest_pregnancy_issues(manifest: PackageManifest) -> list[FamilyImportValidationIssue]:
    """What is wrong with the pregnancy a package names (``pregnancy_id``, the owner's decision of
    2026-11-21): a monogenic or a conventional NIPT names the pregnancy it is of, by the rule of a
    family ID and of at most ``PREGNANCY_ID_MAX_LENGTH`` characters (``pregnancy_id_problem``), and
    a package of any other analysis names none and states nothing of one (``pregnancy_facts``)."""
    analysis_type = (manifest.analysis_type or "").strip()
    pregnancy = manifest.pregnancy_id
    stated = [name for name in ("pregnancy_id", "pregnancy_facts") if getattr(manifest, name) is not None]
    if not analysis_type:
        if stated:
            return [_issue("pregnancy_without_analysis", "The package names a pregnancy but no analysis_type")]
        return []
    if not is_pregnancy_analysis_type(analysis_type):
        if stated:
            return [
                _issue(
                    "pregnancy_not_nipt",
                    f"The package names a pregnancy ({', '.join(stated)}), which only a "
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


def _validate_pipeline_info_dataset(check: DatasetCheck) -> FamilyImportDatasetSummary:
    """Validate the family-level ``pipeline_info`` block (Nextflow run record).

    Both artefacts are optional individually, but declaring the dataset with neither
    is a manifest mistake worth reporting rather than a silent no-op.
    """
    extra = check.dataset.model_extra or {}
    declared = {
        role: extra.get(role)
        for role in ("params", "versions", "execution_trace", "execution_report")
    }
    if not any(declared.values()):
        check.errors.append(
            _issue(
                "dataset_missing_path",
                "Dataset 'pipeline_info' declares neither params nor versions",
                dataset="pipeline_info",
            )
        )
    for role, value in declared.items():
        if value:
            check.require(value, role)
    return check.summary()


def _per_sample_missing(dataset_type: str) -> str:
    return f"Dataset '{dataset_type}' must define per_sample entries"


# The datasets given as one entry per sample, each validated by its rule
# (``_validate_per_sample_dataset``). The rules keep each dataset's own words for a dataset
# without an entry, and the checks some make first (``PerSampleRule``).
_PER_SAMPLE_RULES: dict[str, PerSampleRule] = {
    "snv": PerSampleRule(
        check_entry=_check_per_sample_snv_entry,
        check_dataset=_check_per_sample_snv_caller,
        family_level=_validate_family_vcf_dataset,
    ),
    "sv_needlr": PerSampleRule(
        check_entry=_role_entry("sv_needlr"),
        per_sample_missing=_per_sample_missing("sv_needlr"),
        family_level=_validate_family_vcf_dataset,
    ),
    "repeats_trgt": PerSampleRule(
        check_entry=_role_entry("repeats_trgt"),
        per_sample_missing=_per_sample_missing("repeats_trgt"),
        family_level=_validate_family_vcf_dataset,
    ),
    "wisecondorx": PerSampleRule(
        check_entry=_check_wisecondorx_entry,
        per_sample_missing="WisecondorX dataset must define per_sample entries",
    ),
    "qdnaseq": PerSampleRule(
        check_entry=_check_qdnaseq_entry,
        per_sample_missing="QDNAseq dataset must define per_sample entries",
    ),
    CCNV_DATASET: PerSampleRule(
        check_entry=_check_ccnv_entry,
        per_sample_missing="The ccnv dataset must define per_sample entries",
        check_dataset=_check_ccnv_analysis_type,
    ),
    "apcad": PerSampleRule(check_entry=_check_apcad_entry, family_level=_validate_apcad_family_files),
    "haplotypes": PerSampleRule(
        check_entry=_check_haplotype_entry,
        per_sample_missing="Haplotype dataset must define family_vcf or per_sample entries",
        family_level=_validate_haplotype_family_vcf,
    ),
    "paraphase": PerSampleRule(
        check_entry=_check_paraphase_entry,
        per_sample_missing="Paraphase dataset must define per_sample entries",
    ),
    "coverage": PerSampleRule(
        check_entry=_check_coverage_entry,
        per_sample_missing="Coverage dataset must define per_sample entries",
    ),
    "cnv": PerSampleRule(check_entry=_role_entry("cnv"), per_sample_missing=_per_sample_missing("cnv")),
    "mito": PerSampleRule(check_entry=_check_mito_entry, per_sample_missing=_per_sample_missing("mito")),
    "alignments": PerSampleRule(
        check_entry=_role_entry("alignments"), per_sample_missing=_per_sample_missing("alignments")
    ),
    "qc": PerSampleRule(
        check_entry=_check_qc_entry,
        per_sample_missing=_per_sample_missing("qc"),
        check_dataset=_check_qc_family_tables,
    ),
}


# The datasets of a shape of their own.
_DATASET_VALIDATORS: dict[str, Callable[[DatasetCheck], FamilyImportDatasetSummary]] = {
    "pipeline_info": _validate_pipeline_info_dataset,
    "pcf": _validate_pcf_dataset,
}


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
    assembly: str | None = None,
) -> FamilyImportDatasetSummary:
    if not dataset.enabled:
        return FamilyImportDatasetSummary(
            dataset_type=dataset_type,
            enabled=False,
            status="disabled",
            message="Dataset disabled in manifest",
        )
    check = DatasetCheck(
        root=root,
        dataset_type=dataset_type,
        dataset=dataset,
        ped_sample_ids=ped_sample_ids,
        errors=errors,
        warnings=warnings,
        ped=ped,
        analysis_type=analysis_type,
        assembly=assembly,
    )
    validate = _DATASET_VALIDATORS.get(dataset_type)
    rule = _PER_SAMPLE_RULES.get(dataset_type)
    if validate is not None:
        summary = validate(check)
    elif rule is not None:
        summary = _validate_per_sample_dataset(check, rule)
    else:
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
    if warnings is not None:
        warnings.extend(content_warnings(check))
    return summary


def _manifest_hpo_rows(manifest: PackageManifest, family_id: str) -> list[HpoAnnotationImportRow]:
    """The HPO terms the kept manifest gives its members (its ``individuals`` section)."""
    return parse_manifest_inline_hpo(getattr(manifest, "individuals", None), family_id=family_id)


def _validate_manifest_hpo_annotations(
    *,
    manifest: PackageManifest,
    family_id: str,
    ped_sample_ids: set[str],
    warnings: list[FamilyImportValidationIssue],
) -> FamilyImportDatasetSummary | None:
    if getattr(manifest, "individuals", None) is None:
        return None
    before_warnings = len(warnings)
    rows = _manifest_hpo_rows(manifest, family_id)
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
    return FamilyImportDatasetSummary(
        dataset_type="phenotypes",
        enabled=True,
        status="warning" if len(warnings) > before_warnings else "valid",
        samples=sorted({row.individual_id for row in rows}),
        message=(
            f"Validated {len(rows)} HPO phenotype annotation row(s)"
            if rows
            else "No valid HPO phenotype annotation rows were found"
        ),
        summary={
            "rows": len(rows),
            "assumption": "PED files remain structural; per-individual HPO annotations are imported from manifest individuals.*.hpo.",
        },
    )


def load_validated_family_package(
    folder_path: str | Path,
    *,
    manifest_text: str,
    assembly: str | None = None,
    proposal: bool = False,
) -> tuple[FamilyPackageValidationOut, FamilyPackageBundle | None]:
    """Validate the package at ``folder_path`` and load it for import.

    ``manifest_text`` is the manifest CoGA keeps for the import's job, the one a delivery's
    package makes (``_validate_and_load_package``): the import reads no file of the folder as its
    manifest, and no PED. ``assembly`` is the one the package is stored under: a VCF called on
    another is refused (``DatasetCheck.refuse_another_assembly``); without one, none is. A ``proposal`` is Discover's draft of a folder, read for the members and
    datasets it proposes a package that leaves them out: the pregnancy of a NIPT is the package's,
    which the delivery's check reads (``coga_package_issues.package_issues``), and is not read here.

    The fingerprint of a local package folder, read with that manifest, is taken before the
    validation reads anything in it (``take_package_fingerprint``), and given with the report
    (``package_fingerprint``) and the bundle: a change while the validation reads the folder
    then shows as a fingerprint the folder no longer has. A folder too large to be a package,
    or one that cannot be listed, is refused before anything in it is read.
    """
    fingerprint, refusal = take_package_fingerprint(folder_path, manifest_text=manifest_text)
    if refusal is not None:
        return FamilyPackageValidationOut(valid=False, errors=[refusal]), None
    validation, bundle = _validate_and_load_package(
        folder_path, manifest_text=manifest_text, assembly=assembly, proposal=proposal
    )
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
    assembly: str | None,
    proposal: bool,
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
    if len(manifest.indications) > MAX_INDICATIONS:
        errors.append(
            _issue(
                "manifest_indications_too_many",
                f"The manifest names {len(manifest.indications)} indications; a family has at most "
                f"{MAX_INDICATIONS}.",
            )
        )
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
        _derived_statuses, status_errors, status_warnings = _manifest_indication_statuses(manifest, ped)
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
                    assembly=assembly,
                )
            )
        haplotypes = manifest.datasets.get("haplotypes")
        if haplotypes is not None and haplotypes.enabled:
            # Each indication's region: the embryos are called at each.
            for indication in manifest.indications:
                roi_issue = pgt_roi_phasing_issue(
                    root, roi=indication.roi, family_vcf=haplotypes.family_vcf, index=haplotypes.index
                )
                if roi_issue is not None:
                    warnings.append(roi_issue)
        phenotype_summary = _validate_manifest_hpo_annotations(
            manifest=manifest,
            family_id=family_id,
            ped_sample_ids=ped_sample_ids,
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
