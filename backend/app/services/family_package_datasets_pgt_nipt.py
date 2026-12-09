"""The PGT and NIPT specific datasets of a package: the APCAD calls, the PCF segments and the target-coverage tables."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from sqlalchemy.ext.asyncio import AsyncSession
from ..core.coga_logging import error_text
from ..schemas import FamilyImportDatasetSummary
from .bed_service import BED_UPLOAD_SOURCE, upload_bed_data
from .coverage_content import COVERAGE_CONTENT_KEY, declared_coverage_content
from .clickhouse_interval_tracks import insert_interval_track_rows, upsert_interval_track_source
from .family_metadata_context import SampleMetadataContext
from .upload_safety import read_path_text_bounded
from .family_package_common import (
    APCAD_PCF_SOURCE,
    APCAD_PCF_TRACK_TYPE,
    APCAD_SOURCE,
    ImportRefused,
    _display_path,
    _resolve_package_path,
    _run_with_periodic_progress,
)
from .family_package_manifest import _ped_embryo_sample_ids
from .nipt_target_coverage import (
    TARGET_COVERAGE_SOURCE,
    TARGET_COVERAGE_TRACK_TYPE,
    TargetCoverageFormatError,
    parse_target_coverage_table,
    target_row_metadata,
)
from .family_package_registration import _register_only
from .family_package_apcad import _import_apcad_track_file
from .family_package_tracks import (
    _delete_sample_interval_source,
    _import_pcf_segment_file,
    _import_segregation_table,
)
from .family_package_track_checks import _pcf_role_path
from .import_progress import FilesReadInTurn
from .family_package_dataset_job import (
    DatasetImportJob,
    _dataset_importer,
    _is_update_skip,
    _local_upload,
    _refusal_naming,
    _sample_by_sample_outcome,
    _skip_stored_sample,
    _stored_track_rows,
)


@_dataset_importer("apcad")
async def _import_apcad_dataset(job: DatasetImportJob) -> FamilyImportDatasetSummary:
    session, bundle, dataset, summary = job.session, job.bundle, job.dataset, job.summary
    sample_contexts, conflict_mode = job.sample_contexts, job.conflict_mode
    progress = job.progress
    sample_results: dict[str, Any] = {}

    async def report_apcad_progress(stats: dict[str, Any]) -> None:
        # An APCAD VCF holds every SNV the embryo was called at, millions per embryo,
        # so one sample can take minutes: report, and keep the job's heartbeat fresh.
        if progress is None:
            return
        await progress(
            summary.model_copy(
                update={
                    "status": "running",
                    "message": "Importing APCAD into embryo APCAD tracks",
                    "summary": {**sample_results, **stats},
                }
            )
        )

    reporter = report_apcad_progress if progress is not None else None
    if dataset.family_vcf:
        vcf_path = _resolve_package_path(bundle.root, dataset.family_vcf)
        if vcf_path is None:
            return await _register_only(summary, "Registered only; family_vcf path is unavailable")
        embryo_sample_ids = _ped_embryo_sample_ids(bundle.ped)
        target_sample_contexts = (
            {
                sample_id: sample_context
                for sample_id, sample_context in sample_contexts.items()
                if sample_id in embryo_sample_ids
            }
            or sample_contexts
        )
        if conflict_mode == "update":
            # One file for every embryo: skipped whole when any embryo's track is stored.
            # This dataset's track, not HiFiCNV's minor allele fraction on the same track
            # type, nor a BED upload's.
            existing_by_sample = {
                sample_id: await _stored_track_rows(sample_context, track_type="apcad", source=APCAD_SOURCE)
                for sample_id, sample_context in target_sample_contexts.items()
            }
            if any(existing_by_sample.values()):
                return summary.model_copy(
                    update={
                        "status": "skipped",
                        "message": "Skipped APCAD import in update mode because APCAD tracks already exist",
                        "summary": {"existing": existing_by_sample},
                    }
                )
        family_vcf_read = FilesReadInTurn([vcf_path])

        async def report_family_vcf_read(stats: dict[str, Any]) -> None:
            await report_apcad_progress(family_vcf_read.stats(stats))

        sample_results = await _run_with_periodic_progress(
            _import_apcad_track_file(
                session,
                sample_contexts=target_sample_contexts,
                path=vcf_path,
                ped=bundle.ped,
                progress=report_family_vcf_read if reporter is not None else None,
            ),
            report=reporter,
            stats={"family_vcf": _display_path(bundle.root, vcf_path)},
        )
        return summary.model_copy(
            update={
                "status": "imported",
                "message": "Imported APCAD VCF into embryo APCAD interval tracks",
                "summary": sample_results,
            }
        )
    if not dataset.per_sample:
        return await _register_only(
            summary,
            "Registered only; this manifest uses a family-level APCAD BED and existing loaders are sample-scoped",
        )
    # The files to read, known before the first is, so their bytes add up to the dataset's
    # progress.
    sample_files: list[tuple[str, dict[str, Any], Path]] = []
    for sample_id, raw_entry in dataset.per_sample.items():
        sample_context = sample_contexts.get(sample_id)
        if sample_context is None or not isinstance(raw_entry, dict):
            continue
        bed_path = _resolve_package_path(
            bundle.root,
            raw_entry.get("bed") or raw_entry.get("file") or raw_entry.get("vcf"),
        )
        if bed_path is None:
            continue
        skip = await _skip_stored_sample(
            job, sample_id, sample_context, track_type="apcad", source=APCAD_SOURCE
        )
        if skip is not None:
            sample_results[sample_id] = skip
            continue
        sample_files.append((sample_id, raw_entry, bed_path))
    files_read = FilesReadInTurn(path for _sample_id, _entry, path in sample_files)

    async def report_file_read(stats: dict[str, Any]) -> None:
        await report_apcad_progress(files_read.stats(stats))

    async def import_sample_file(
        sample_id: str, raw_entry: dict[str, Any], bed_path: Path, *, check_only: bool = False
    ) -> Any:
        """The embryo's file into its ``apcad`` track; with ``check_only``, read as it is
        read before the track is cleared, and nothing deleted or stored."""
        # A per-embryo trio VCF (nf-cmgg/copgtm) carries the embryo's column beside the
        # parents' columns, which give each site its parental origin.
        import_result = await _run_with_periodic_progress(
            _import_apcad_track_file(
                session,
                sample_contexts=sample_contexts,
                path=bed_path,
                ped=bundle.ped,
                selected_sample_id=sample_id,
                selected_vcf_sample=raw_entry.get("sample_name") or raw_entry.get("vcf_sample"),
                progress=report_file_read if reporter is not None else None,
                check_only=check_only,
            ),
            report=reporter,
            stats={
                "checking" if check_only else "importing": sample_id,
                "file": _display_path(bundle.root, bed_path),
            },
        )
        if import_result:
            return (
                import_result.get(sample_id, import_result)
                if isinstance(import_result, dict)
                else import_result
            )
        # Read as a BED, into this dataset's own track: a BED upload's APCAD stays. Its
        # record says a package loaded it, as every package loader's does. A
        # refusal names the embryo and its file.
        with _refusal_naming(
            f"The APCAD file of {sample_id} ({_display_path(bundle.root, bed_path)}), read as a BED"
        ):
            async with _local_upload(bed_path) as upload:
                return await upload_bed_data(
                    session,
                    sample_context=sample_contexts[sample_id],
                    bed_type="apcad",
                    file=upload,
                    overwrite=True,
                    source=APCAD_SOURCE,
                    uploaded_from="family_package",
                    check_only=check_only,
                )

    # Every embryo's file is checked, as it is checked before its embryo's track is cleared,
    # before any embryo's track is: a later embryo's file without a value for it fails the
    # dataset with every embryo's track as it was. The check reads a file up to
    # the embryo's first value (a VCF without a record, read as a BED, whole), so a file is
    # read twice only that far.
    # An embryo's segregation table (nf-cmgg/copgtm), where its entry names one, goes into a
    # track of its own beside the APCAD: checked with the APCAD files, before any track is
    # replaced, and replaced with its embryo's APCAD.
    segregation_paths = {
        sample_id: path
        for sample_id, raw_entry, _bed_path in sample_files
        if (path := _resolve_package_path(bundle.root, raw_entry.get("segregation"))) is not None
    }
    for sample_id, raw_entry, bed_path in sample_files:
        await import_sample_file(sample_id, raw_entry, bed_path, check_only=True)
        if sample_id in segregation_paths:
            with _refusal_naming(
                f"The segregation table of {sample_id} ({_display_path(bundle.root, segregation_paths[sample_id])})"
            ):
                await _import_segregation_table(
                    session, sample_context=sample_contexts[sample_id], path=segregation_paths[sample_id], check_only=True
                )
    for sample_id, raw_entry, bed_path in sample_files:
        result = await import_sample_file(sample_id, raw_entry, bed_path)
        if sample_id in segregation_paths:
            segregation = await _import_segregation_table(
                session, sample_context=sample_contexts[sample_id], path=segregation_paths[sample_id]
            )
            result = {**result, "segregation": segregation} if isinstance(result, dict) else {"apcad": result, "segregation": segregation}
        sample_results[sample_id] = result
        files_read.next_file()
        if reporter is not None:
            await reporter({})
    return _sample_by_sample_outcome(
        summary,
        sample_results,
        skipped=[sample_id for sample_id, stats in sample_results.items() if _is_update_skip(stats)],
        imported_any=any(not _is_update_skip(stats) for stats in sample_results.values()),
        imported="Imported APCAD data into interval tracks",
        partly="Imported APCAD data; skipped existing samples in update mode:",
        skipped_all="Skipped APCAD import in update mode because APCAD tracks already exist for",
    )


async def _import_target_coverage_table(
    session: AsyncSession,
    *,
    sample_context: SampleMetadataContext,
    table_path: Path,
    bundle_root: Path,
    source: str,
    check_only: bool = False,
) -> dict[str, Any]:
    """Store a per-target coverage table as the sample's ``target_coverage`` track under
    ``source`` (the pregnancy's ``coverage_table`` source, ``DatasetImportJob.own_source``), in
    place of the one stored there before (see nipt_target_coverage). The table is read and
    parsed whole first: one that cannot be, or holds no target, is refused with the track
    as it was, the refusal naming the sample and the table, by its path in the package.
    ``check_only`` stops there, deleting and storing nothing."""
    assembly_name = sample_context.assembly_name or ""
    file_of = (
        f"The per-target coverage table of {sample_context.sample_id} "
        f"({_display_path(bundle_root, table_path)})"
    )
    with _refusal_naming(file_of):
        text_value = await asyncio.to_thread(read_path_text_bounded, table_path, kind="Coverage table")
    try:
        targets = parse_target_coverage_table(text_value.splitlines())
    except TargetCoverageFormatError as exc:
        raise ImportRefused(f"{file_of}: {error_text(exc)}") from exc
    if not targets:
        raise ImportRefused(f"{file_of} holds no target")
    if check_only:
        return {}
    await _delete_sample_interval_source(
        session,
        sample_context=sample_context,
        track_type=TARGET_COVERAGE_TRACK_TYPE,
        source=source,
    )
    rows = [
        {
            "sample_id": sample_context.sample_uuid,
            "family_id": sample_context.family_uuid,
            "track_type": TARGET_COVERAGE_TRACK_TYPE,
            "source": source,
            "filename": table_path.name,
            "chr": target.chrom,
            "start": target.start,
            "end": target.end,
            "record_id": target.gene or None,
            "value": target.mean,
            "metadata_json": target_row_metadata(target),
        }
        for target in targets
    ]
    await insert_interval_track_rows(assembly_name, rows)
    await upsert_interval_track_source(
        session,
        sample_context=sample_context,
        track_type=TARGET_COVERAGE_TRACK_TYPE,
        source=source,
        filename=table_path.name,
        row_count=len(rows),
        # Where the table came from, as every package loader's record says.
        metadata={
            "format": "per_target_coverage_table",
            "targets": len(rows),
            "uploaded_from": "family_package",
        },
    )
    return {"inserted": len(rows), "track_type": TARGET_COVERAGE_TRACK_TYPE}


@_dataset_importer("coverage")
async def _import_coverage_dataset(job: DatasetImportJob) -> FamilyImportDatasetSummary:
    """Import coverage: a BED (``bed``) into the ``coverage`` track, or a capture panel's
    per-target coverage table (``target_table``, monogenic NIPT) into the
    ``target_coverage`` track.

    A BED is stored as a BED upload stores it (``upload_bed_data``), under source ``web``:
    it replaces that source's coverage of the sample, and no other caller's (the bins of
    WisecondorX and QDNAseq, imported before it, and HiFiCNV's depth). The entry's
    ``content`` declares what the BED holds, ``read_depth`` or ``log2_ratio``, and its
    track's record keeps it; an entry without it is stored as ``unknown``, which is never
    read as depth. The sample's result names it.

    With ``update`` a sample whose track from this dataset's source is stored is skipped, as
    the store holds it: not as Postgres records it, which a failed overwrite's restore that
    stopped part-way can leave for rows it deleted. A dataset that skipped every sample ends
    ``skipped``.

    Every sample's file is read and checked, as it is before its track is replaced, before
    any sample's track is: a later sample's refused file fails the dataset with every
    sample's track as it was."""
    session, bundle, dataset, summary = job.session, job.bundle, job.dataset, job.summary
    sample_contexts = job.sample_contexts
    if not dataset.per_sample:
        return await _register_only(
            summary, "Registered only; coverage dataset has no per_sample entries"
        )
    sample_results: dict[str, Any] = {}
    # Each sample's file and the track it goes into: a per-target table, or a BED with what
    # it declares it holds.
    sample_files: list[tuple[str, SampleMetadataContext, str, Path, str]] = []
    for sample_id, raw_entry in dataset.per_sample.items():
        sample_context = sample_contexts.get(sample_id)
        if sample_context is None or not isinstance(raw_entry, dict):
            continue
        table_path = _resolve_package_path(bundle.root, raw_entry.get("target_table"))
        if table_path is not None:
            track_type, source = TARGET_COVERAGE_TRACK_TYPE, job.own_source(TARGET_COVERAGE_SOURCE)
            path = table_path
        else:
            bed_path = _resolve_package_path(
                bundle.root, raw_entry.get("bed") or raw_entry.get("file")
            )
            if bed_path is None:
                continue
            track_type, source, path = "coverage", job.own_source(BED_UPLOAD_SOURCE), bed_path
        skip = await _skip_stored_sample(
            job, sample_id, sample_context, track_type=track_type, source=source
        )
        if skip is not None:
            sample_results[sample_id] = skip
            continue
        sample_files.append(
            (
                sample_id,
                sample_context,
                track_type,
                path,
                declared_coverage_content(raw_entry.get(COVERAGE_CONTENT_KEY)),
            )
        )

    async def import_sample_file(
        sample_context: SampleMetadataContext,
        track_type: str,
        path: Path,
        content: str,
        *,
        check_only: bool = False,
    ) -> dict[str, Any]:
        """The sample's file into its track; with ``check_only``, read and checked as it is
        before the track is replaced, and nothing deleted or stored."""
        if track_type == TARGET_COVERAGE_TRACK_TYPE:
            stored = await _import_target_coverage_table(
                session,
                sample_context=sample_context,
                table_path=path,
                bundle_root=bundle.root,
                source=job.own_source(TARGET_COVERAGE_SOURCE),
                check_only=check_only,
            )
            if not check_only:
                await session.commit()
            return stored
        # A refusal names the sample and its file.
        with _refusal_naming(
            f"The coverage BED of {sample_context.sample_id} ({_display_path(bundle.root, path)})"
        ):
            async with _local_upload(path) as upload:
                stored = await upload_bed_data(
                    session,
                    sample_context=sample_context,
                    bed_type="coverage",
                    file=upload,
                    overwrite=True,
                    content=content,
                    # Its record says a package loaded it, as the other package tracks' records
                    # do: the single-file upload shares its source (`web`), a pregnancy keeps its
                    # own (DatasetImportJob.own_source).
                    uploaded_from="family_package",
                    source=job.own_source(BED_UPLOAD_SOURCE),
                    check_only=check_only,
                )
        return {**stored, COVERAGE_CONTENT_KEY: content}

    # Each file is read twice: the check decodes a BED whole, as its loader does, and stops at
    # its first record; a per-target table holds a row per capture target.
    for _sample_id, sample_context, track_type, path, content in sample_files:
        await import_sample_file(sample_context, track_type, path, content, check_only=True)
    for sample_id, sample_context, track_type, path, content in sample_files:
        sample_results[sample_id] = await import_sample_file(sample_context, track_type, path, content)
    return _sample_by_sample_outcome(
        summary,
        sample_results,
        skipped=[sample_id for sample_id, stats in sample_results.items() if _is_update_skip(stats)],
        imported_any=any(not _is_update_skip(stats) for stats in sample_results.values()),
        imported="Imported coverage into interval tracks",
        partly="Imported coverage; skipped existing samples in update mode:",
        skipped_all="Skipped coverage import in update mode because coverage already exists for",
    )


@_dataset_importer("pcf")
async def _import_pcf_dataset(job: DatasetImportJob) -> FamilyImportDatasetSummary:
    session, bundle, dataset, summary = job.session, job.bundle, job.dataset, job.summary
    sample_contexts = job.sample_contexts
    if not dataset.per_sample:
        return await _register_only(summary, "No PCF segment files were provided")
    sample_results: dict[str, Any] = {}
    samples: list[tuple[str, SampleMetadataContext, list[tuple[str, Path]]]] = []
    for sample_id, raw_entry in dataset.per_sample.items():
        sample_context = sample_contexts.get(sample_id)
        if sample_context is None or not isinstance(raw_entry, dict):
            continue
        role_paths: list[tuple[str, Path]] = []
        for role, origin in (("maternal", "maternal"), ("paternal", "paternal")):
            path = _resolve_package_path(bundle.root, _pcf_role_path(raw_entry, role))
            if path is not None:
                role_paths.append((origin, path))
        if not role_paths:
            continue

        skip = await _skip_stored_sample(
            job, sample_id, sample_context, track_type=APCAD_PCF_TRACK_TYPE, source=APCAD_PCF_SOURCE
        )
        if skip is not None:
            sample_results[sample_id] = skip
            continue
        samples.append((sample_id, sample_context, role_paths))

    # Each table of every sample is read up to its first segment before any sample's track is
    # deleted: one without a segment fails the dataset with every track as it was.
    for _sample_id, sample_context, role_paths in samples:
        for origin, path in role_paths:
            await _import_pcf_segment_file(
                session, sample_context=sample_context, path=path, origin=origin, check_only=True
            )
    for sample_id, sample_context, role_paths in samples:
        await _delete_sample_interval_source(
            session,
            sample_context=sample_context,
            track_type=APCAD_PCF_TRACK_TYPE,
            source=APCAD_PCF_SOURCE,
        )
        sample_results[sample_id] = {}
        for origin, path in role_paths:
            sample_results[sample_id][origin] = await _import_pcf_segment_file(
                session,
                sample_context=sample_context,
                path=path,
                origin=origin,
            )

    if not sample_results:
        return summary.model_copy(
            update={
                "status": "skipped",
                "message": "No PCF segment files were imported",
                "summary": sample_results,
            }
        )
    return _sample_by_sample_outcome(
        summary,
        sample_results,
        skipped=[sample_id for sample_id, stats in sample_results.items() if _is_update_skip(stats)],
        imported_any=any(not _is_update_skip(stats) for stats in sample_results.values()),
        imported="Imported PCF APCAD segment overlays into interval tracks",
        partly="Imported PCF data; skipped existing samples in update mode:",
        skipped_all="Skipped PCF import in update mode because PCF segment overlays already exist for",
    )
