"""The copy-number datasets of a package: WisecondorX, QDNAseq and the conventional-NIPT ``ccnv``
output, each as tracks and as gain and loss calls (WisecondorX's and QDNAseq's made from their
segments, ``segment_calls``; ccnv's as it writes them)."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any, Awaitable, Callable
from ..core.coga_logging import error_text
from ..schemas import FamilyImportDatasetSummary
from .clickhouse_variant_storage import (
    count_family_structural_variants,
    replace_family_structural_variants,
)
from .family_metadata_context import SampleMetadataContext
from .family_variant_write_lock import STRUCTURAL_VARIANTS, lock_family_variant_writes
from .family_package_common import (
    ImportRefused,
    _display_path,
    _read_package_text,
    _resolve_package_path,
)
from .clickhouse_interval_tracks import fetch_interval_track_rows
from .segment_calls import (
    QDNASEQ_SOURCE,
    WISECONDORX_SOURCE,
    resolve_segment_call_bounds,
    segment_calls,
    segment_calls_record,
    store_segment_calls_record,
)
from .family_package_qc import record_sample_ccnv_metadata
from .family_package_registration import _register_only
from .family_package_tracks import (
    _import_ccnv_track,
    _import_copy_number_track,
    _import_wisecondorx_track,
)
from .structural_variant_ingest import SkippedRecords
from .sv_gene_location import fetch_sv_gene_locations
from .family_package_variants import (
    _iter_cnv_structural_records,
    _merge_sv_records_by_id,
    _update_sv_file_metadata,
)
from .ccnv_output import CCNV_CALL_GENOTYPE, CCNV_SOURCE, CcnvOutputError, ccnv_vcf_header_problems
from .family_package_ccnv import ccnv_entry_paths, read_ccnv_qc_file
from .family_package_dataset_job import (
    DatasetImportJob,
    _check_track_unless_present,
    _dataset_importer,
    _import_interval_track_unless_present,
    _is_update_skip,
    _sample_by_sample_outcome,
    _stored_track_rows,
    _without_extent_clause,
    _without_extent_count,
)


async def _import_bins_and_segments(
    job: DatasetImportJob,
    *,
    caller: str,
    source: str,
    role_paths: Callable[[dict[str, Any]], dict[str, Any]],
    track_importer: Callable[..., Awaitable[dict[str, int]]],
) -> FamilyImportDatasetSummary:
    """A per-sample copy-number caller's files (WisecondorX, QDNAseq): each sample's bins
    as its ``coverage`` track and its segments as its ``segments`` track, under
    ``source``. ``role_paths`` gives a sample entry's two manifest paths, and
    ``track_importer`` reads one file into its track."""
    session, bundle, dataset, summary = job.session, job.bundle, job.dataset, job.summary
    sample_contexts, conflict_mode = job.sample_contexts, job.conflict_mode
    progress = job.progress
    sample_results: dict[str, Any] = {}
    tracks: list[tuple[str, SampleMetadataContext, str, str, Callable[..., Awaitable[dict[str, int]]]]] = []
    for sample_id, raw_entry in dataset.per_sample.items():
        sample_context = sample_contexts.get(sample_id)
        if sample_context is None or not isinstance(raw_entry, dict):
            continue
        sample_results[sample_id] = {}

        # sample_id is bound now, so the callback reports the sample it was made for.
        async def report_track(
            role: str, stats: dict[str, int], *, sample_id: str = sample_id
        ) -> None:
            sample_results.setdefault(sample_id, {})[role] = stats
            if progress is not None:
                await progress(
                    summary.model_copy(
                        update={
                            "status": "running",
                            "message": f"Importing {caller} {role} for {sample_id}",
                            "summary": sample_results,
                        }
                    )
                )

        # bins carry a per-bin ratio (a coverage axis); segments carry the called
        # level. Both go through the shared guard so a re-import owns its whole
        # (track_type, source) pair rather than only the filename it happens to read.
        paths = role_paths(raw_entry)
        for role, track_type in (("bins", "coverage"), ("segments", "segments")):
            path = _resolve_package_path(bundle.root, paths[role])
            if path is None:
                continue
            importer: Callable[..., Awaitable[dict[str, int]]] = partial(
                track_importer,
                session,
                sample_context=sample_context,
                path=path,
                track_type=track_type,
                progress=partial(report_track, role),
            )
            tracks.append((sample_id, sample_context, role, track_type, importer))
    for _sample_id, sample_context, _role, track_type, importer in tracks:
        await _check_track_unless_present(
            sample_context=sample_context,
            track_type=track_type,
            source=source,
            conflict_mode=conflict_mode,
            importer=importer,
        )
    for sample_id, sample_context, role, track_type, importer in tracks:
        sample_results[sample_id][role] = await _import_interval_track_unless_present(
            session,
            sample_context=sample_context,
            track_type=track_type,
            source=source,
            conflict_mode=conflict_mode,
            importer=importer,
        )
        if _is_update_skip(sample_results[sample_id][role]):
            # A sample whose bins or segments were skipped is not imported again whole.
            job.skipped_samples.add(sample_id)
    track_results = [
        (f"{sample_id}:{role}", stats)
        for sample_id, roles in sample_results.items()
        for role, stats in roles.items()
    ]
    calls = await _replace_segment_calls(
        job,
        source=source,
        segments_stored=any(
            role == "segments" and not _is_update_skip(sample_results[sample_id][role])
            for sample_id, _context, role, _track_type, _importer in tracks
        ),
    )
    calls_clause = "" if calls is None else f", and {calls} gain or loss call(s) from the segments"
    return _sample_by_sample_outcome(
        summary,
        sample_results,
        skipped=[name for name, stats in track_results if _is_update_skip(stats)],
        imported_any=any(not _is_update_skip(stats) for _name, stats in track_results),
        imported=f"Imported {caller} bins as coverage and segments as segment interval tracks{calls_clause}",
        partly=f"Imported {caller} data{calls_clause}; skipped existing tracks in update mode:",
        skipped_all=f"Skipped {caller} import in update mode because these tracks already exist:",
    )


async def _replace_segment_calls(job: DatasetImportJob, *, source: str, segments_stored: bool) -> int | None:
    """Make the family's gain and loss calls from every sample's stored ``source`` segments
    (``segment_calls``), with the bounds of the import's analysis, and store them in place of the
    family's earlier ``source`` calls; how many it stored. None where it left them: the family has
    no single assembly, or the import stored no segments (``segments_stored``: an update that
    found every sample's stored) and the family holds calls of ``source``. The calls are made from
    the stored segments of every sample, not only of the samples this package delivered, so they
    stay the calls of the segments the genome and chromosome views draw: an update that adds a
    sample's segments makes them anew. A call names the genes it
    overlaps, read from the assembly's stored transcripts (``sv_gene_location``) as its card places
    it: a segment caller annotates none, and the readers of an SV's own gene list (the table, the
    export, the report, the signed record) read the ones it names. What each sample's calls were
    made with is kept with its segments (``segment_calls_record``), a sample without a call included."""
    session, family_context = job.session, job.family_context
    if not family_context.assembly_name:
        return None
    if not segments_stored and await count_family_structural_variants(
        family_context.assembly_name,
        family_context.family_uuid,
        project_ids=family_context.project_ids,
        source=source,
    ):
        return None
    sample_names = {
        **family_context.sample_uuid_to_name,
        **{context.sample_uuid: sample_id for sample_id, context in job.sample_contexts.items()},
    }
    # Held until the import's commit, from before the read of the segments the calls are made of.
    await lock_family_variant_writes(
        session, family_context.family_uuid, [STRUCTURAL_VARIANTS], samples=sample_names
    )
    rows_by_sample: dict[str, list[dict[str, Any]]] = {}
    for row in await fetch_interval_track_rows(
        family_context.assembly_name,
        family_uuid=family_context.family_uuid,
        sample_uuids=list(sample_names),
        track_type="segments",
        chromosomes=[],
        source=source,
    ):
        rows_by_sample.setdefault(sample_names[str(row["sample_uuid"])], []).append(row)
    bounds = await resolve_segment_call_bounds(
        session, family_uuid=family_context.family_uuid, analysis=job.analysis
    )
    records = _merge_sv_records_by_id(
        segment_calls(rows_by_sample, source=source, bounds=bounds, assembly_name=family_context.assembly_name)
    )
    locations = await fetch_sv_gene_locations(session, assembly_id=family_context.assembly_id, records=records)
    for record in records:
        if (location := locations.get(record.variant_id)) is not None:
            record.gene_symbols = [gene.gene for gene in location.genes]
    await replace_family_structural_variants(
        family_context.assembly_name,
        family_context.family_uuid,
        family_context.project_ids,
        records,
        source=source,
    )
    calls = Counter(call.sample for record in records for call in record.calls)
    for sample_uuid, sample_id in sample_names.items():
        if (rows := rows_by_sample.get(sample_id)) is None:
            continue
        kept = segment_calls_record(
            rows,
            source=source,
            bounds=bounds,
            assembly_name=family_context.assembly_name,
            calls=calls[sample_id],
        )
        await store_segment_calls_record(session, sample_uuid=sample_uuid, source=source, record=kept)
    return len(records)


@_dataset_importer("wisecondorx")
async def _import_wisecondorx_dataset(job: DatasetImportJob) -> FamilyImportDatasetSummary:
    return await _import_bins_and_segments(
        job,
        caller="WisecondorX",
        source=WISECONDORX_SOURCE,
        role_paths=lambda entry: {"bins": entry.get("bins"), "segments": entry.get("segments")},
        track_importer=_import_wisecondorx_track,
    )


@_dataset_importer("qdnaseq")
async def _import_qdnaseq_dataset(job: DatasetImportJob) -> FamilyImportDatasetSummary:
    return await _import_bins_and_segments(
        job,
        caller="QDNAseq",
        source=QDNASEQ_SOURCE,
        role_paths=lambda entry: {
            "bins": entry.get("bins") or entry.get("file"),
            "segments": entry.get("segments"),
        },
        track_importer=partial(_import_copy_number_track, source=QDNASEQ_SOURCE),
    )


@dataclass(frozen=True, slots=True)
class _CcnvSample:
    """One sample's ccnv output, read and checked before anything of the dataset is written."""

    sample_id: str
    context: SampleMetadataContext
    paths: dict[str, Path]
    qc: dict[str, Any]


@_dataset_importer("ccnv")
async def _import_ccnv_dataset(job: DatasetImportJob) -> FamilyImportDatasetSummary:
    """ccnv's prenatal output of each maternal plasma (a conventional NIPT): its bins as the
    sample's ``coverage`` track and its segments as its ``segments`` track, both log2 ratios,
    source ``ccnv``; its gain and loss calls as structural variants, source ``ccnv``, each with
    the values ccnv states for it (FORMAT and INFO) in its annotation; and its QC file under
    ``samples.metadata["ccnv"]``.

    Every sample's files are read and checked first (the QC file, the calls VCF and its
    agreement with the QC file, the bins and segments up to their first row): a later sample's
    refused file fails the dataset with every sample's data as it was. An update leaves the
    dataset as it is when the family holds ccnv tracks or calls of any of its samples, as the
    calls of every sample are replaced together."""
    session, bundle, dataset, summary = job.session, job.bundle, job.dataset, job.summary
    family_context, sample_contexts = job.family_context, job.sample_contexts
    conflict_mode = job.conflict_mode
    # The pregnancy's own source (family_package_records.suffixed_source): an import of another
    # pregnancy's conventional NIPT never replaces this one's tracks and calls.
    source = job.own_source(CCNV_SOURCE)
    if not family_context.assembly_name:
        return await _register_only(summary, "Registered only; family is not linked to a single assembly")
    if not dataset.per_sample:
        return await _register_only(summary, "Registered only; the ccnv dataset has no per_sample entries")
    named = [
        (sample_id, sample_contexts[sample_id], raw_entry)
        for sample_id, raw_entry in dataset.per_sample.items()
        if sample_id in sample_contexts and isinstance(raw_entry, dict)
    ]
    if conflict_mode == "update":
        stored_tracks = 0
        for _sample_id, sample_context, _entry in named:
            stored_tracks += await _stored_track_rows(sample_context, track_type="coverage", source=source)
        stored_calls = await count_family_structural_variants(
            family_context.assembly_name,
            family_context.family_uuid,
            project_ids=family_context.project_ids,
            source=source,
        )
        if stored_tracks or stored_calls:
            return summary.model_copy(
                update={
                    "status": "skipped",
                    "message": "Skipped the ccnv import in update mode because the family holds ccnv data",
                    "summary": {"existing_bins": stored_tracks, "existing_calls": stored_calls},
                }
            )

    from .annotation_manifest_service import merge_vcf_header_provenance
    from .vcf_header_provenance import extract_header_provenance, merge_module_maps

    records: list[Any] = []
    modules: dict[str, dict[str, Any]] = {}
    sample_results: dict[str, Any] = {}
    prepared: list[_CcnvSample] = []
    for sample_id, sample_context, entry in named:
        paths: dict[str, Path] = {}
        for role, value in ccnv_entry_paths(entry).items():
            path = _resolve_package_path(bundle.root, value)
            if path is None or not path.is_file():
                raise ImportRefused(f"The ccnv entry of {sample_id} names no {role} file in the package")
            paths[role] = path
        qc_file = _display_path(bundle.root, paths["qc"])
        vcf_file = _display_path(bundle.root, paths["calls"])
        try:
            qc = read_ccnv_qc_file(paths["qc"], file=qc_file)
        except CcnvOutputError as exc:
            raise ImportRefused(error_text(exc)) from exc
        text_value = _read_package_text(paths["calls"])
        header_lines = [line for line in text_value.splitlines() if line.startswith("##")]
        problems = ccnv_vcf_header_problems(header_lines, qc, file=vcf_file)
        if problems:
            raise ImportRefused(problems[0])
        columns = next(
            (line.rstrip("\r").split("\t")[9:] for line in text_value.splitlines() if line.startswith("#CHROM")),
            None,
        )
        if columns is None or len(columns) != 1 or columns[0].strip() != qc.sample:
            raise ImportRefused(
                f"The ccnv calls VCF of {sample_id} ({vcf_file}) does not hold the one sample its QC "
                f"file names ({qc_file})"
            )
        skipped = SkippedRecords()
        sample_records = _iter_cnv_structural_records(
            text_value,
            sample_id=sample_id,
            source=source,
            sample_column=0,
            skipped=skipped,
            keep_format=True,
            # ccnv states no genotype: its call is the plasma's event, of no stated zygosity.
            genotype_without_gt=CCNV_CALL_GENOTYPE,
        )
        if not sample_records and skipped.without_extent:
            raise ImportRefused(
                f"No ccnv call was replaced: the calls VCF of {sample_id} ({vcf_file}) holds no call "
                f"it can read{_without_extent_clause(skipped)}"
            )
        modules = merge_module_maps(
            modules,
            extract_header_provenance(header_lines, modality="cnv").as_modules(),
        )
        records.extend(sample_records)
        for role, track_type in (("bins", "coverage"), ("segments", "segments")):
            await _check_track_unless_present(
                sample_context=sample_context,
                track_type=track_type,
                source=source,
                conflict_mode=conflict_mode,
                importer=partial(
                    _import_ccnv_track,
                    session,
                    sample_context=sample_context,
                    path=paths[role],
                    track_type=track_type,
                    source=source,
                ),
            )
        sample_results[sample_id] = {
            "calls": len(sample_records),
            "filename": paths["calls"].name,
            "vcf_column": columns[0],
            **_without_extent_count(skipped),
        }
        prepared.append(
            _CcnvSample(
                sample_id=sample_id,
                context=sample_context,
                paths=paths,
                qc={"qc": qc.payload, "qc_file": qc_file},
            )
        )
    if not prepared:
        return await _register_only(summary, "Registered only; no ccnv output of a family sample could be found")

    for sample in prepared:
        for role, track_type in (("bins", "coverage"), ("segments", "segments")):
            sample_results[sample.sample_id][role] = await _import_interval_track_unless_present(
                session,
                sample_context=sample.context,
                track_type=track_type,
                source=source,
                conflict_mode=conflict_mode,
                importer=partial(
                    _import_ccnv_track,
                    session,
                    sample_context=sample.context,
                    path=sample.paths[role],
                    track_type=track_type,
                    source=source,
                ),
            )
        await record_sample_ccnv_metadata(session, sample_context=sample.context, ccnv=sample.qc)

    # Held until the commit that records the SV files (the import holds it for its whole run).
    await lock_family_variant_writes(
        session,
        family_context.family_uuid,
        [STRUCTURAL_VARIANTS],
        samples={sample.context.sample_uuid: sample.context.sample_id for sample in prepared},
    )
    # Only ccnv's calls are replaced: a family can hold other callers' SVs beside them. A
    # sample whose calls VCF holds no call (no gain or loss) leaves none.
    await replace_family_structural_variants(
        family_context.assembly_name,
        family_context.family_uuid,
        family_context.project_ids,
        _merge_sv_records_by_id(records),
        source=source,
    )
    await _update_sv_file_metadata(
        session,
        family_uuid=family_context.family_uuid,
        sample_contexts=sample_contexts,
        source=source,
        filename=", ".join(str(result["filename"]) for result in sample_results.values()),
    )
    await merge_vcf_header_provenance(
        session,
        family_uuid=family_context.family_uuid,
        assembly_id=family_context.assembly_id,
        modules=modules,
        analysis=job.analysis,
        modality="cnv",
    )
    return summary.model_copy(
        update={
            "status": "imported",
            "message": (
                "Imported ccnv bins as coverage and segments as segment interval tracks, its QC, "
                + ("and its calls into structural variant storage" if records else "and no call (none was made)")
            ),
            "summary": {"processed": len(records), "source": source, "samples": sample_results},
        }
    )
