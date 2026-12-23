"""The QC, alignment and pipeline-information datasets of a package."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any, Callable
from ..core.coga_logging import error_text
from ..schemas import FamilyImportDatasetSummary
from .family_analysis_types import TARGETED_ANALYSIS_TYPES
from .upload_safety import read_path_text_bounded
from .family_package_common import (
    QC_FAMILY_ROLES,
    ImportRefused,
    _display_path,
    _resolve_package_path,
    whole_package_text_handle,
)
from .family_package_qc import (
    extract_pipeline_versions,
    parse_ado_adi_text,
    parse_king_kin0_text,
    parse_mosdepth_summary_text,
    parse_nanostats_text,
    parse_ngsbits_sample_gender_text,
    parse_pipeline_params,
    parse_qualimap_genome_results_text,
    parse_sample_value_csv,
    record_family_pipeline_metadata as _record_family_pipeline_metadata,
    record_family_pipeline_qc as _record_family_pipeline_qc,
    record_sample_alignment_metadata as _record_sample_alignment_metadata,
    record_sample_qc_metadata as _record_sample_qc_metadata,
)
from .family_package_registration import _register_only
from .family_package_dataset_job import (
    DatasetImportJob,
    _dataset_importer,
)
from .gene_depth import GeneExons, RegionDepthFormatError, RegionDepths, region_gene_depths
from .gene_depth_pg import fetch_gene_exons, replace_sample_gene_depths
from .variant_upload_files import _in_worker_thread


@_dataset_importer("qc")
async def _import_qc_dataset(job: DatasetImportJob) -> FamilyImportDatasetSummary:
    """Record sequencing QC.

    The read-level numbers (NanoPlot/NanoStats) and per-chromosome depth (mosdepth)
    are parsed at import and stored on the sample, so the workspace shows them without
    re-reading pipeline output; a targeted analysis's depth is read over its targets
    (``TARGETED_ANALYSIS_TYPES``). mosdepth's per-region depth is kept as each gene's
    (``_import_gene_depths``). The rendered HTML report is recorded by path only --
    it is untrusted pipeline output and is never inlined into the application.

    The PGT pipeline (nf-cmgg/copgtm) adds, per sample, a Qualimap summary, a mean
    coverage and an ngs-bits sex check, and per family the tables covering every embryo
    (allele drop-out/drop-in, Mendelian concordance before and after imputation) and the
    KING kinship of every pair. The embryo rows go onto each embryo's QC; the kinship
    table onto the family, under the analysis whose package holds it.
    """
    session, bundle, dataset, summary = job.session, job.bundle, job.dataset, job.summary
    sample_contexts = job.sample_contexts
    extra = dataset.model_extra or {}
    family_tables = _read_family_qc_tables(bundle.root, extra)
    pgt_metrics = _pgt_metrics_by_sample(family_tables)
    if not dataset.per_sample and not family_tables:
        return await _register_only(summary, "Registered only; QC dataset has no per_sample entries")
    sample_results: dict[str, Any] = {}
    sample_ids = list(dict.fromkeys([*dataset.per_sample, *pgt_metrics]))
    over_targets = bundle.manifest.analysis_type in TARGETED_ANALYSIS_TYPES
    for sample_id in sample_ids:
        sample_context = sample_contexts.get(sample_id)
        raw_entry = dataset.per_sample.get(sample_id, {})
        if sample_context is None or not isinstance(raw_entry, dict):
            continue
        metrics = _sample_qc_metrics(bundle.root, sample_id, raw_entry, over_targets=over_targets)
        if sample_id in pgt_metrics:
            metrics["pgt"] = pgt_metrics[sample_id]
        if not metrics:
            continue
        # Recorded under the analysis whose import read it, beside the sample's other analyses'
        # QC: its report is read in that analysis's package folder (family_package_records).
        await _record_sample_qc_metadata(
            session,
            sample_context=sample_context,
            analysis=bundle.manifest.analysis_key,
            metrics=metrics,
        )
        sample_results[sample_id] = metrics
    region_files = _depth_region_files(job)
    genes = await fetch_gene_exons(session, job.family_context.assembly_id) if region_files else []
    if genes:
        for sample_id, path in region_files.items():
            read = await _import_gene_depths(job, sample_id, path, genes)
            sample_results[sample_id] = {**sample_results.get(sample_id, {}), "gene_depths": read}
    family_result: dict[str, Any] = {}
    kinship = family_tables.get("kinship")
    if kinship:
        family_result = {
            "analysis": bundle.manifest.analysis_key,
            "kinship": kinship["pairs"],
            "files": {role: table["file"] for role, table in family_tables.items()},
        }
        await _record_family_pipeline_qc(
            session,
            family_uuid=job.family_context.family_uuid,
            pipeline_qc=family_result,
        )
    unread_depths = (
        "; the depth per gene was not read: the assembly has no gene reference, load one and import the package again"
        if region_files and not genes
        else ""
    )
    if not sample_results and not family_result:
        return await _register_only(summary, f"Registered only; no QC artefacts were readable{unread_depths}")
    return summary.model_copy(
        update={
            "status": "imported",
            "message": (
                "Recorded sequencing QC metrics and report location on each sample"
                + ("; the pipeline's kinship table on the family" if family_result else "")
                + unread_depths
            ),
            "summary": {
                **sample_results,
                # Beside the per-sample entries, under a key no sample id takes.
                **({"pipeline_qc": {"kinship_pairs": len(family_result["kinship"])}} if family_result else {}),
            },
        }
    )


def _depth_region_files(job: DatasetImportJob) -> dict[str, Path]:
    """The per-region depth file of each family member whose QC names one."""
    files: dict[str, Path] = {}
    for sample_id, entry in job.dataset.per_sample.items():
        path = _resolve_package_path(job.bundle.root, entry.get("depth_regions")) if isinstance(entry, dict) else None
        if sample_id in job.sample_contexts and path is not None and path.is_file():
            files[sample_id] = path
    return files


def _read_gene_depths(path: Path, genes: Sequence[GeneExons]) -> RegionDepths:
    with whole_package_text_handle(path) as handle:
        return region_gene_depths(handle, genes)


async def _import_gene_depths(
    job: DatasetImportJob, sample_id: str, path: Path, genes: Sequence[GeneExons]
) -> dict[str, int]:
    """Keep the sample's depth over each gene's exons, read from mosdepth's per-region file, under
    the import's analysis. A file that is none is refused, named by its path in the package."""
    try:
        depths = await _in_worker_thread(_read_gene_depths, path, genes)
    except RegionDepthFormatError as exc:
        file = _display_path(job.bundle.root, path)
        raise ImportRefused(f"The per-region depth of {sample_id} ({file}): {error_text(exc)}") from exc
    await replace_sample_gene_depths(
        job.session,
        sample_context=job.sample_contexts[sample_id],
        analysis=job.analysis,
        filename=path.name,
        depths=depths,
    )
    return {"genes": len(depths.genes), "region_length": depths.region_length}


def _sample_qc_metrics(root: Path, sample_id: str, entry: dict[str, Any], *, over_targets: bool) -> dict[str, Any]:
    """One sample's QC from its per-sample artefacts; its depth over the targets of a targeted
    analysis (``over_targets``)."""
    metrics: dict[str, Any] = {}
    read_stats_path = _resolve_package_path(root, entry.get("read_stats"))
    if read_stats_path is not None and read_stats_path.is_file():
        metrics["reads"] = parse_nanostats_text(
            read_path_text_bounded(read_stats_path, kind="NanoStats")
        )
    depth_summary_path = _resolve_package_path(root, entry.get("depth_summary"))
    if depth_summary_path is not None and depth_summary_path.is_file():
        metrics["depth"] = parse_mosdepth_summary_text(
            read_path_text_bounded(depth_summary_path, kind="mosdepth summary"), over_targets=over_targets
        )
    qualimap_path = _resolve_package_path(root, entry.get("qualimap_summary"))
    if qualimap_path is not None and qualimap_path.is_file():
        alignment = parse_qualimap_genome_results_text(
            read_path_text_bounded(qualimap_path, kind="Qualimap summary")
        )
        if alignment:
            metrics["alignment"] = alignment
    mean_coverage_path = _resolve_package_path(root, entry.get("mean_coverage"))
    mean_coverage: float | None = None
    if mean_coverage_path is not None and mean_coverage_path.is_file():
        values = parse_sample_value_csv(read_path_text_bounded(mean_coverage_path, kind="Mean coverage"))
        # The file is per sample; a single row under another name is still this sample's.
        mean_coverage = values.get(sample_id) if sample_id in values else (
            next(iter(values.values())) if len(values) == 1 else None
        )
    if mean_coverage is None:
        qualimap_mean = metrics.get("alignment", {}).get("mean_coverage")
        mean_coverage = qualimap_mean if isinstance(qualimap_mean, (int, float)) else None
    if mean_coverage is not None and "mean_depth" not in metrics.get("depth", {}):
        metrics.setdefault("depth", {})["mean_depth"] = mean_coverage
    sex_check_path = _resolve_package_path(root, entry.get("sex_check"))
    if sex_check_path is not None and sex_check_path.is_file():
        sex_check = parse_ngsbits_sample_gender_text(
            read_path_text_bounded(sex_check_path, kind="ngs-bits sex check")
        )
        if sex_check:
            metrics["sex_check"] = sex_check
    report_path = _resolve_package_path(root, entry.get("report"))
    if report_path is not None and report_path.is_file():
        metrics["report"] = _display_path(root, report_path)
    return metrics


def _read_family_qc_tables(root: Path, extra: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The family-level QC tables a ``qc`` dataset declares, parsed, each with its
    package-relative file."""
    parsers: dict[str, tuple[str, Callable[[str], Any]]] = {
        "ado_adi": ("ADO/ADI summary", parse_ado_adi_text),
        "concordance": ("Mendelian concordance", parse_sample_value_csv),
        "imputed_concordance": ("Mendelian concordance", parse_sample_value_csv),
        "kinship": ("KING kinship", parse_king_kin0_text),
    }
    tables: dict[str, dict[str, Any]] = {}
    for role in QC_FAMILY_ROLES:
        path = _resolve_package_path(root, extra.get(role))
        if path is None or not path.is_file():
            continue
        kind, parser = parsers[role]
        parsed = parser(read_path_text_bounded(path, kind=kind))
        if parsed:
            key = "pairs" if role == "kinship" else "values"
            tables[role] = {key: parsed, "file": _display_path(root, path)}
    return tables


def _pgt_metrics_by_sample(tables: dict[str, dict[str, Any]]) -> dict[str, dict[str, float]]:
    """The per-embryo numbers of the family-level tables, keyed by embryo, under the
    metric names ``sequencing_qc.pgt`` holds (percentages, as the pipeline reports)."""
    metrics: dict[str, dict[str, float]] = {}
    for sample_id, rates in (tables.get("ado_adi", {}).get("values") or {}).items():
        metrics.setdefault(sample_id, {}).update(rates)
    for role, metric in (
        ("concordance", "mendelian_concordance"),
        ("imputed_concordance", "mendelian_concordance_imputed"),
    ):
        for sample_id, value in (tables.get(role, {}).get("values") or {}).items():
            metrics.setdefault(sample_id, {})[metric] = value
    return metrics


def _local_alignment_entry(
    root: Path, alignment_path: Path, index_path: Path | None
) -> dict[str, str] | None:
    if not alignment_path.is_file():
        return None
    entry = {
        "path": _display_path(root, alignment_path),
        "format": "cram" if alignment_path.name.endswith(".cram") else "bam",
    }
    if index_path is not None and index_path.is_file():
        entry["index_path"] = _display_path(root, index_path)
    return entry


@_dataset_importer("alignments")
async def _import_alignments_dataset(job: DatasetImportJob) -> FamilyImportDatasetSummary:
    """Record each sample's aligned-reads file so the CRAM/IGV endpoint can find it.

    The alignment itself is never copied or re-read. Its package-relative path, and its
    index's, is recorded on the sample: the endpoint serves the file from the family's
    package folder, where the import read it (routers/cram.py).
    """
    session, bundle, dataset, summary = job.session, job.bundle, job.dataset, job.summary
    sample_contexts = job.sample_contexts
    if not dataset.per_sample:
        return await _register_only(summary, "Registered only; alignments dataset has no per_sample entries")
    sample_results: dict[str, Any] = {}
    for sample_id, raw_entry in dataset.per_sample.items():
        sample_context = sample_contexts.get(sample_id)
        if sample_context is None or not isinstance(raw_entry, dict):
            continue
        alignment_path = _resolve_package_path(bundle.root, raw_entry.get("file"))
        if alignment_path is None:
            continue
        index_path = _resolve_package_path(bundle.root, raw_entry.get("index"))
        entry = _local_alignment_entry(bundle.root, alignment_path, index_path)
        if entry is None:
            continue
        # Recorded under the analysis whose import read it: it is read in that analysis's package
        # folder (family_package_records), beside the alignments of the sample's other analyses.
        await _record_sample_alignment_metadata(
            session,
            sample_context=sample_context,
            analysis=bundle.manifest.analysis_key,
            alignment=entry,
        )
        sample_results[sample_id] = entry
    if not sample_results:
        return await _register_only(summary, "Registered only; no alignment files were found")
    return summary.model_copy(
        update={
            "status": "imported",
            "message": "Recorded aligned-read file locations for the genome browser",
            "summary": sample_results,
        }
    )


@_dataset_importer("pipeline_info")
async def _import_pipeline_info_dataset(job: DatasetImportJob) -> FamilyImportDatasetSummary:
    """Capture the Nextflow run record into the family's annotation manifest.

    Every tool version behind the callset lives in ``software_versions.yaml``, and the
    run's parameters (reference build, callers, VEP cache, repeat catalogue) in
    ``params_*.json``. Recording them per family is what makes a released report
    traceable back to the exact pipeline that produced its evidence.
    """
    session, bundle, dataset, summary = job.session, job.bundle, job.dataset, job.summary
    family_context = job.family_context
    from .annotation_manifest_service import merge_vcf_header_provenance

    extra = dataset.model_extra or {}
    modules: dict[str, Any] = {}
    captured: dict[str, Any] = {}

    versions_path = _resolve_package_path(bundle.root, extra.get("versions"))
    if versions_path is not None and versions_path.is_file():
        modules = extract_pipeline_versions(
            read_path_text_bounded(versions_path, kind="Pipeline versions")
        )
        captured["versions"] = _display_path(bundle.root, versions_path)
        captured["modules"] = sorted(modules)

    params_path = _resolve_package_path(bundle.root, extra.get("params"))
    parameters: dict[str, Any] = {}
    if params_path is not None and params_path.is_file():
        parameters = parse_pipeline_params(
            read_path_text_bounded(params_path, kind="Pipeline params")
        )
        captured["params"] = _display_path(bundle.root, params_path)
        captured["parameters"] = parameters

    if not modules and not parameters:
        return await _register_only(summary, "Registered only; no pipeline run record was readable")

    if modules:
        await merge_vcf_header_provenance(
            session,
            family_uuid=family_context.family_uuid,
            assembly_id=family_context.assembly_id,
            modules=modules,
            analysis=job.analysis,
            modality="pipeline",
            source="manifest",
        )
    if parameters:
        # Under the analysis whose import read it, beside the family's other analyses' run records.
        await _record_family_pipeline_metadata(
            session,
            family_uuid=family_context.family_uuid,
            analysis=bundle.manifest.analysis_key,
            parameters=parameters,
        )
    return summary.model_copy(
        update={
            "status": "imported",
            "message": "Recorded pipeline tool versions and run parameters for traceability",
            "summary": captured,
        }
    )
