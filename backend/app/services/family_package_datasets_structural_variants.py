"""The structural-variant datasets of a package: the NeedlR calls and the copy-number caller outputs (``cnv``)."""

from __future__ import annotations

import asyncio
from functools import partial
from math import log2
from pathlib import Path
from typing import Any, Callable
from ..schemas import FamilyImportDatasetSummary
from .clickhouse_variant_storage import (
    count_family_structural_variants,
    replace_family_structural_variants,
)
from .family_metadata_context import SampleMetadataContext
from .family_identifiers import visible
from .family_variant_write_lock import STRUCTURAL_VARIANTS, lock_family_variant_writes
from .family_package_bigwig import autosomal_median, open_bigwig
from .family_package_common import (
    CNV_SOURCE,
    FamilyPackageBundle,
    ImportRefused,
    _display_path,
    _read_package_text,
    _resolve_package_path,
    known_vcf_sample_ids,
    per_sample_vcf_column,
    resolve_vcf_sample_id,
)
from .family_package_records import PACKAGE_KEY
from .family_package_qc import record_sample_signal_tracks as _record_sample_signal_tracks
from .family_package_registration import _register_only
from .family_package_tracks import _import_bigwig_interval_track, _import_copy_number_track
from .structural_variant_ingest import SkippedRecords
from .family_package_variants import (
    _iter_cnv_structural_records,
    _iter_needlr_per_sample_records,
    _iter_needlr_structural_records,
    _merge_sv_records_by_id,
    _update_sv_file_metadata,
    needlr_query_ids,
)
from .family_package_dataset_job import (
    DatasetImportJob,
    _PER_SAMPLE_COLUMN_REMEDY,
    _check_track_unless_present,
    _dataset_importer,
    _import_interval_track_unless_present,
    _is_update_skip,
    _without_extent_clause,
    _without_extent_count,
    _without_extent_note,
)


@_dataset_importer("sv_needlr")
async def _import_sv_needlr_dataset(job: DatasetImportJob) -> FamilyImportDatasetSummary:
    session, bundle, dataset, summary = job.session, job.bundle, job.dataset, job.summary
    family_context, sample_contexts = job.family_context, job.sample_contexts
    conflict_mode = job.conflict_mode
    if not family_context.assembly_name:
        return await _register_only(summary, "Registered only; family is not linked to a single assembly")
    per_sample = not dataset.family_vcf and bool(dataset.per_sample)
    vcf_path = _resolve_package_path(bundle.root, dataset.family_vcf)
    if vcf_path is None and not per_sample:
        return await _register_only(summary, "Registered only; family_vcf path is unavailable")
    if conflict_mode == "update":
        existing_count = await count_family_structural_variants(
            family_context.assembly_name,
            family_context.family_uuid,
            project_ids=family_context.project_ids,
            source="needlr",
        )
        if existing_count:
            return summary.model_copy(
                update={
                    "status": "skipped",
                    "message": "Skipped Needlr SV import in update mode because Needlr SVs already exist for this family",
                    "summary": {"existing": existing_count},
                }
            )
    # The files read: the family VCF, or one VCF per sample (the long-read pipeline's).
    texts: dict[str, str] = {}
    filenames: str | dict[str, str]
    skipped = SkippedRecords()
    if per_sample:
        sample_files = await _needlr_sample_files(job)
        if not sample_files:
            return await _register_only(summary, "Registered only; no per-sample NeedlR file is readable")
        texts = {_display_path(bundle.root, path): text_value for _sample_id, path, text_value in sample_files}
        filenames = {sample_id: path.name for sample_id, path, _text in sample_files}
        records = _iter_needlr_per_sample_records(
            [(sample_id, text_value) for sample_id, _path, text_value in sample_files],
            ped=bundle.ped,
            sample_contexts=sample_contexts,
            skipped=skipped,
        )
    else:
        assert vcf_path is not None
        text_value = _read_package_text(vcf_path)
        texts = {_display_path(bundle.root, vcf_path): text_value}
        filenames = vcf_path.name
        records = _iter_needlr_structural_records(
            text_value,
            ped=bundle.ped,
            sample_contexts=sample_contexts,
            skipped=skipped,
        )
    if not records:
        raise ImportRefused(
            "No Needlr structural variants with PED sample calls were found" + _without_extent_clause(skipped)
        )
    # Held until the commit that records the SV file (the import holds it for its whole run).
    await lock_family_variant_writes(
        session,
        family_context.family_uuid,
        [STRUCTURAL_VARIANTS],
        samples={sample.sample_uuid: sample.sample_id for sample in sample_contexts.values()},
    )
    await replace_family_structural_variants(
        family_context.assembly_name,
        family_context.family_uuid,
        family_context.project_ids,
        records,
        source="needlr",
    )
    await _update_sv_file_metadata(
        session,
        family_uuid=family_context.family_uuid,
        sample_contexts=sample_contexts,
        source="needlr",
        filename=filenames,
    )
    # Capture SV provenance into the family's annotation manifest (best-effort;
    # joins the import transaction). The NeedlR SV VCF carries no structured version
    # header lines — its annotation-database releases (GENCODE/OMIM/GenCC/gnomAD/
    # GIAB) live in the ``##INFO`` descriptions — so mine those too.
    from .annotation_manifest_service import merge_vcf_header_provenance
    from .vcf_header_provenance import (
        extract_header_provenance,
        extract_info_description_provenance,
        merge_module_maps,
    )

    sv_modules: dict[str, dict[str, Any]] = {}
    for text_value in texts.values():
        sv_lines = [line for line in text_value.splitlines() if line.startswith("#")]
        sv_modules = merge_module_maps(
            sv_modules,
            merge_module_maps(
                extract_header_provenance(sv_lines, modality="sv").as_modules(),
                extract_info_description_provenance(sv_lines),
            ),
        )
    await merge_vcf_header_provenance(
        session,
        family_uuid=family_context.family_uuid,
        assembly_id=family_context.assembly_id,
        modules=sv_modules,
        analysis=job.analysis,
        modality="sv",
    )
    return summary.model_copy(
        update={
            "status": "imported",
            "message": (
                "Imported the per-sample Needlr SV VCFs into structural variant storage"
                if per_sample
                else "Imported Needlr family SV VCF into structural variant storage"
            )
            + _without_extent_note(skipped),
            "summary": {
                "processed": len(records),
                "source": "needlr",
                **({"per_sample": sorted(texts)} if per_sample else {}),
                **_without_extent_count(skipped),
            },
        }
    )


async def _needlr_sample_files(job: DatasetImportJob) -> list[tuple[str, Path, str]]:
    """Each per-sample NeedlR entry's ``(sample id, path, text)``, checked to hold that
    sample's calls before anything is written.

    NeedlR has no sample column: each record names its query sample in ``Query_ID``,
    after the caller's input file (``<sample>_sv_phased``). A file whose query names
    another sample of CoGA -- a family member's file under this entry, or another
    family's -- is refused, as a per-sample VCF column is (``per_sample_vcf_column``); a
    query that names no known sample is the entry's.

    So is a file without a record the reader reads: a sample's structural
    variants called across its genome are never none, and such a file would replace the
    sample's NeedlR calls with none."""
    bundle, family_context = job.bundle, job.family_context
    files: list[tuple[str, Path, str]] = []
    for sample_id, raw_entry in job.dataset.per_sample.items():
        if sample_id not in job.sample_contexts or not isinstance(raw_entry, dict):
            continue
        path = _resolve_package_path(bundle.root, raw_entry.get("vcf") or raw_entry.get("file"))
        if path is None:
            continue
        text_value = _read_package_text(path)
        skipped = SkippedRecords()
        if not _iter_needlr_per_sample_records(
            [(sample_id, text_value)], ped=bundle.ped, sample_contexts=job.sample_contexts, skipped=skipped
        ):
            raise ImportRefused(
                f"The NeedlR file of {sample_id} ({path.name}) holds no structural variant"
                + _without_extent_clause(skipped)
                + "; no NeedlR call was replaced"
            )
        queries = sorted(needlr_query_ids(text_value))
        known = await known_vcf_sample_ids(
            job.session, family_uuid=family_context.family_uuid, header_samples=queries
        )
        for query in queries:
            named = resolve_vcf_sample_id(query, known | {sample_id})
            if named is not None and named != sample_id:
                raise ImportRefused(
                    f"The NeedlR file of {sample_id} holds another sample's calls: its query "
                    f"'{visible(query)}' is {named}. {_PER_SAMPLE_COLUMN_REMEDY}"
                )
        files.append((sample_id, path, text_value))
    return files


# A 2^-10 floor: far below any real single-copy loss (-1), so anything at or below
# it reads as "no coverage" rather than as a measurement.
_MIN_LOG2_RATIO = -10.0


def _autosomal_median_depth(path: Path) -> float | None:
    """Autosomal median of a depth bigWig, for normalising it to a log2 ratio.

    Its own pass over the file: the median has to be known before the first row is
    written, and a second streaming pass costs well under a second even for a
    whole-genome track.
    """

    reader = open_bigwig(path)
    try:
        return autosomal_median(reader)
    finally:
        reader.close()


def _log2_copy_number_transform(copy_number: float) -> float:
    """Integer copy number -> log2 ratio against a diploid baseline.

    CN 2 -> 0, CN 1 -> -1, CN 4 -> +1: the same scale the ratio-reporting callers
    use, so a HiFiCNV segment can be read against a WisecondorX or QDNAseq one and
    against the coverage bins underneath it.

    A homozygous deletion is CN 0, and log2(0) is -inf; it takes the same floor as
    the depth track, which sits far below any single-copy loss.
    """

    if copy_number <= 0:
        return _MIN_LOG2_RATIO
    return max(log2(copy_number / 2.0), _MIN_LOG2_RATIO)


def _log2_ratio_transform(normaliser: float | None) -> Callable[[float], float] | None:
    """Convert read depth to log2(depth / ``normaliser``), or don't convert at all.

    Returns ``None`` when there is no usable normaliser, which leaves the values
    raw rather than inventing a baseline -- a track drawn against a made-up
    reference would look like a genome-wide gain or loss. The track's record then
    says ``normalization: none``, so nothing reads the raw values as a log2 ratio.
    """

    if not normaliser or normaliser <= 0:
        return None

    def transform(value: float) -> float:
        # log2(0) is -inf, which ClickHouse cannot store and no axis can draw. The
        # floor also catches the near-zero depths a smoothed assembly gap leaves
        # behind (0.0005x against a 20x median is -15.3), which would otherwise
        # stretch the plotted range by an order of magnitude to show nothing.
        if value <= 0:
            return _MIN_LOG2_RATIO
        return max(log2(value / normaliser), _MIN_LOG2_RATIO)

    return transform


def _signal_track_entry(bundle: FamilyPackageBundle, paths: dict[str, Path | None]) -> dict[str, Any]:
    """Where a sample's signal files sit, for the browser to stream: their package-relative
    paths, which the endpoint serves from the family's package folder
    (routers/signal_tracks.py). Only files the package holds are recorded."""
    return {
        kind: _display_path(bundle.root, path)
        for kind, path in paths.items()
        if path is not None and path.is_file()
    }


@_dataset_importer("cnv")
async def _import_cnv_dataset(job: DatasetImportJob) -> FamilyImportDatasetSummary:
    """Import depth-based CNV calls (HiFiCNV) as structural variants, plus the
    caller's per-bin copy-number track."""
    session, bundle, dataset, summary = job.session, job.bundle, job.dataset, job.summary
    family_context, sample_contexts = job.family_context, job.sample_contexts
    conflict_mode = job.conflict_mode
    if not family_context.assembly_name:
        return await _register_only(summary, "Registered only; family is not linked to a single assembly")
    if not dataset.per_sample:
        return await _register_only(summary, "Registered only; CNV dataset has no per_sample entries")
    if conflict_mode == "update":
        existing_count = await count_family_structural_variants(
            family_context.assembly_name,
            family_context.family_uuid,
            project_ids=family_context.project_ids,
            source=CNV_SOURCE,
        )
        if existing_count:
            return summary.model_copy(
                update={
                    "status": "skipped",
                    "message": "Skipped CNV import in update mode because CNV calls already exist for this family",
                    "summary": {"existing": existing_count},
                }
            )

    from .annotation_manifest_service import merge_vcf_header_provenance
    from .vcf_header_provenance import extract_header_provenance, merge_module_maps

    records: list[Any] = []
    sample_results: dict[str, Any] = {}
    # HiFiCNV states its version in its VCF header (``##source=HiFiCNV v1.0.1-…``): it goes
    # into the family's annotation manifest, as the other callers' versions do.
    cnv_modules: dict[str, dict[str, Any]] = {}
    # Every sample's VCF is read and checked (its column, its records), and each of its
    # signal files up to its first value, before anything of the dataset is written: a later
    # sample's refused file fails the dataset with every sample's tracks as they were. The
    # calls are few, and kept.
    entries: list[tuple[str, SampleMetadataContext, dict[str, Any]]] = []
    for sample_id, raw_entry in dataset.per_sample.items():
        sample_context = sample_contexts.get(sample_id)
        if sample_context is None or not isinstance(raw_entry, dict):
            continue
        vcf_path = _resolve_package_path(bundle.root, raw_entry.get("vcf") or raw_entry.get("file"))
        if vcf_path is None:
            continue
        text_value = _read_package_text(vcf_path)
        cnv_modules = merge_module_maps(
            cnv_modules,
            extract_header_provenance(
                [line for line in text_value.splitlines() if line.startswith("#")], modality="cnv"
            ).as_modules(),
        )
        vcf_columns = next(
            (
                line.rstrip("\r").split("\t")[9:]
                for line in text_value.splitlines()
                if line.startswith("#CHROM")
            ),
            [],
        )
        # HiFiCNV names its column after its own sample slot (``Sample0``), which binds to
        # the entry's sample; a column naming another sample fails the dataset.
        sample_column = per_sample_vcf_column(
            vcf_columns,
            target_sample_id=sample_id,
            known_sample_ids=await known_vcf_sample_ids(
                session,
                family_uuid=family_context.family_uuid,
                header_samples=vcf_columns,
            ),
            declared=raw_entry.get("vcf_sample") or raw_entry.get("sample_name"),
            label=f"CNV VCF of {sample_id}",
            remedy=_PER_SAMPLE_COLUMN_REMEDY,
        )
        skipped = SkippedRecords()
        sample_records = _iter_cnv_structural_records(
            text_value,
            sample_id=sample_id,
            source=CNV_SOURCE,
            sample_column=sample_column,
            skipped=skipped,
        )
        if not sample_records and skipped.without_extent:
            # Records were called, none of them readable: no answer that no CNV was called,
            # which would remove the sample's earlier calls.
            raise ImportRefused(
                f"No HiFiCNV call was replaced: the CNV VCF of {sample_id} ({vcf_path.name}) "
                f"holds no call it can read{_without_extent_clause(skipped)}"
            )
        records.extend(sample_records)
        sample_results[sample_id] = {
            "calls": len(sample_records),
            "filename": vcf_path.name,
            **_without_extent_count(skipped),
        }
        for role, track_type, reader in (
            ("copy_number_bedgraph", "segments", _import_copy_number_track),
            ("depth_bigwig", "coverage", partial(_import_bigwig_interval_track, skip_zero=True)),
            ("maf_bigwig", "apcad", _import_bigwig_interval_track),
        ):
            signal_path = _resolve_package_path(bundle.root, raw_entry.get(role))
            if signal_path is None:
                continue
            await _check_track_unless_present(
                sample_context=sample_context,
                track_type=track_type,
                source=CNV_SOURCE,
                conflict_mode=conflict_mode,
                importer=partial(
                    reader,
                    session,
                    sample_context=sample_context,
                    path=signal_path,
                    track_type=track_type,
                    source=CNV_SOURCE,
                ),
            )
        entries.append((sample_id, sample_context, raw_entry))

    for sample_id, sample_context, raw_entry in entries:
        # HiFiCNV ships two signal files per sample and they measure different
        # things, so they land on different tracks:
        #
        #   depth.bw          read depth per 2 kb bin  -> `coverage`
        #   copynum.bedgraph  called integer copy number -> `segments`
        #
        # As the `coverage` track, the bedgraph would put copy number on an axis every
        # other caller uses for depth or log2 ratio, and a HiFiCNV track could not be
        # compared with the WisecondorX or QDNAseq track stacked beside it.
        bedgraph_path = _resolve_package_path(bundle.root, raw_entry.get("copy_number_bedgraph"))
        if bedgraph_path is not None:
            sample_results[sample_id]["copy_number_track"] = await _import_interval_track_unless_present(
                session,
                sample_context=sample_context,
                track_type="segments",
                source=CNV_SOURCE,
                conflict_mode=conflict_mode,
                importer=partial(
                    _import_copy_number_track,
                    session,
                    sample_context=sample_context,
                    path=bedgraph_path,
                    track_type="segments",
                    source=CNV_SOURCE,
                    # The bedGraph holds an integer copy number; the segments track
                    # holds a log2 ratio, which is what WisecondorX and QDNAseq write
                    # and what the chart's axis is calibrated for. Stored raw, a
                    # normal CN of 2 would plot above the top of a +-1.5 axis as a
                    # solid line across the genome at the clip boundary.
                    value_transform=_log2_copy_number_transform,
                    extra_metadata={"normalization": "log2_ratio_to_diploid"},
                ),
            )

        depth_path = _resolve_package_path(bundle.root, raw_entry.get("depth_bigwig"))
        if depth_path is not None:
            # Stored as a log2 ratio against the sample's own autosomal median, not as
            # raw depth. The coverage track is drawn on one axis per sample and
            # compared with the WisecondorX and QDNAseq tracks stacked beside it,
            # which are themselves log2 ratios; a 1-copy loss then sits at -1 in all
            # three instead of at a depth that means nothing without knowing the
            # sample's own baseline. The raw bigWig is untouched and is what IGV gets.
            # A file without autosomal depth gives no median, and its depths are stored
            # as read rather than against an invented baseline (_log2_ratio_transform).
            normaliser = await asyncio.to_thread(_autosomal_median_depth, depth_path)
            depth_transform = _log2_ratio_transform(normaliser)
            sample_results[sample_id]["depth_track"] = await _import_interval_track_unless_present(
                session,
                sample_context=sample_context,
                track_type="coverage",
                source=CNV_SOURCE,
                conflict_mode=conflict_mode,
                importer=partial(
                    _import_bigwig_interval_track,
                    session,
                    sample_context=sample_context,
                    path=depth_path,
                    track_type="coverage",
                    source=CNV_SOURCE,
                    # A depth bigWig spans the whole genome, so ~half its bins are
                    # the zero-depth telomeric/centromeric gaps. They plot as a
                    # flat line on the axis and cost ~600k rows per sample.
                    skip_zero=True,
                    value_transform=depth_transform,
                    # The normaliser is part of what the stored numbers mean, so it is
                    # recorded with the track rather than left to be re-derived. The record
                    # names the transform the stored values went through, not the one
                    # intended: depths stored as read record `none`, which the views read
                    # as not a log2 ratio.
                    extra_metadata={
                        "normalization": (
                            "log2_ratio_to_autosomal_median" if depth_transform is not None else "none"
                        ),
                        "autosomal_median_depth": normaliser,
                    },
                ),
            )

        # Minor allele fraction is BAF-like, so it belongs on the APCAD track the
        # views already draw. It carries no parent-of-origin -- bigWig has nowhere
        # to record one -- hence `und`, which the readers treat as unphased rather
        # than as a missing paternal/maternal call.
        maf_path = _resolve_package_path(bundle.root, raw_entry.get("maf_bigwig"))
        if maf_path is not None:
            sample_results[sample_id]["maf_track"] = await _import_interval_track_unless_present(
                session,
                sample_context=sample_context,
                track_type="apcad",
                source=CNV_SOURCE,
                conflict_mode=conflict_mode,
                importer=partial(
                    _import_bigwig_interval_track,
                    session,
                    sample_context=sample_context,
                    path=maf_path,
                    track_type="apcad",
                    source=CNV_SOURCE,
                    origin="und",
                ),
            )
        if any(_is_update_skip(stats) for stats in sample_results[sample_id].values()):
            # Its calls are imported again, but not the tracks an update left as stored.
            job.skipped_samples.add(sample_id)

        # Where the signal files sit, for the browser to stream directly. Recorded
        # rather than re-derived at serve time: HiFiCNV names them after its own run
        # (`HG002.Sample0.depth.bw`, `HG002.HG002.maf.bw`), which no fixed path
        # pattern predicts. Recorded whether or not the file produced ClickHouse
        # rows -- the binned track and the file IGV streams are different artefacts,
        # and the raw depth here is absolute where the binned copy is a log2 ratio.
        signal_tracks = _signal_track_entry(
            bundle,
            {
                "depth_bigwig": depth_path,
                "maf_bigwig": maf_path,
                "copy_number_bedgraph": bedgraph_path,
            },
        )
        if signal_tracks:
            # The analysis whose import recorded them: they are read in that analysis's package
            # folder (family_package_records).
            await _record_sample_signal_tracks(
                session,
                sample_context=sample_context,
                signal_tracks={
                    CNV_SOURCE: {**signal_tracks, PACKAGE_KEY: bundle.manifest.analysis_key}
                },
            )

    if not sample_results:
        return await _register_only(summary, "Registered only; no CNV VCF of a family sample could be found")
    # A VCF that calls no CNV is the caller's answer for its sample, not a file that carries
    # nothing: the dataset is imported, its tracks with it, and the family's earlier HiFiCNV
    # calls go, as a VCF with calls replaces them.
    # Held until the commit that records the SV files (the import holds it for its whole run).
    await lock_family_variant_writes(
        session,
        family_context.family_uuid,
        [STRUCTURAL_VARIANTS],
        samples={sample.sample_uuid: sample.sample_id for sample in sample_contexts.values()},
    )
    # Replace only this source: a family can carry NeedlR SVs and HiFiCNV calls at once. One
    # event in two samples' VCFs is one SV with both calls, merged into one record: stored as
    # two records under one id, a part merge would keep one of them.
    await replace_family_structural_variants(
        family_context.assembly_name,
        family_context.family_uuid,
        family_context.project_ids,
        _merge_sv_records_by_id(records),
        source=CNV_SOURCE,
    )
    await _update_sv_file_metadata(
        session,
        family_uuid=family_context.family_uuid,
        sample_contexts=sample_contexts,
        source=CNV_SOURCE,
        filename=", ".join(
            str(result.get("filename")) for result in sample_results.values() if result.get("filename")
        ),
    )
    await merge_vcf_header_provenance(
        session,
        family_uuid=family_context.family_uuid,
        assembly_id=family_context.assembly_id,
        modules=cnv_modules,
        analysis=job.analysis,
        modality="cnv",
    )
    skipped_tracks = [
        f"{sample_id}:{track}"
        for sample_id, result in sample_results.items()
        for track, stats in result.items()
        if _is_update_skip(stats)
    ]
    return summary.model_copy(
        update={
            "status": "imported",
            "message": (
                "Imported CNV calls into structural variant storage"
                if records
                else "Imported the CNV VCFs, which call no CNV"
            )
            + (
                f"; skipped existing tracks in update mode: {', '.join(skipped_tracks)}"
                if skipped_tracks
                else ""
            )
            + _without_extent_note(
                SkippedRecords(
                    without_extent=sum(
                        int(result.get("skipped_without_extent") or 0) for result in sample_results.values()
                    )
                )
            ),
            "summary": {"processed": len(records), "source": CNV_SOURCE, "samples": sample_results},
        }
    )
