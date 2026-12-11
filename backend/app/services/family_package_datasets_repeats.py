"""The repeat-expansion and Paraphase datasets of a package."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from ..core.coga_logging import error_text
from ..schemas import FamilyImportDatasetSummary
from .family_metadata_context import SampleMetadataContext
from .repeat_expansion_pg import (
    decode_repeat_upload_text,
    ingest_family_trgt_text,
    ingest_trgt_text,
    read_trgt_sample_calls,
)
from .family_package_common import ImportRefused, _display_path, _resolve_package_path
from .family_package_registration import _paraphase_count, _register_only, _repeat_expansion_count
from .family_package_variants import (
    ParaphaseValueError,
    _paraphase_rows_for_sample,
    _replace_sample_paraphase_rows,
)
from .paraphase_pg import ParaphaseLayoutError
from .family_package_dataset_job import (
    DatasetImportJob,
    _dataset_importer,
    _is_update_skip,
    _local_upload,
    _refusal_naming,
    _sample_by_sample_outcome,
)


@_dataset_importer("repeats_trgt")
async def _import_repeats_dataset(job: DatasetImportJob) -> FamilyImportDatasetSummary:
    session, bundle, dataset, summary = job.session, job.bundle, job.dataset, job.summary
    sample_contexts, conflict_mode = job.sample_contexts, job.conflict_mode
    if conflict_mode == "update":
        existing_count = await _repeat_expansion_count(session, sample_contexts=sample_contexts)
        if existing_count:
            return summary.model_copy(
                update={
                    "status": "skipped",
                    "message": "Skipped TRGT repeat import in update mode because repeat expansions already exist for this family",
                    "summary": {"existing": existing_count},
                }
            )
    family_vcf_path = _resolve_package_path(bundle.root, dataset.family_vcf)
    if family_vcf_path is not None:
        # A refusal names the file, by its path in the package; the loader's words name the
        # samples.
        with _refusal_naming(f"The family TRGT VCF ({_display_path(bundle.root, family_vcf_path)})"):
            async with _local_upload(family_vcf_path) as upload:
                text_value = await decode_repeat_upload_text(upload)
                result = await ingest_family_trgt_text(
                    session,
                    sample_contexts=sample_contexts,
                    text_value=text_value,
                    metadata={
                        "source": "trgt_family",
                        "filename": family_vcf_path.name,
                        "uploaded_from": "family_package",
                        "family_vcf": _display_path(bundle.root, family_vcf_path),
                    },
                    analysis=job.analysis,
                )
        return summary.model_copy(
            update={
                "status": "imported",
                "message": "Imported family TRGT VCF through existing repeat-expansion storage",
                "summary": result,
            }
        )
    if not dataset.per_sample:
        return await _register_only(
            summary,
            "Registered only; no family VCF or per-sample TRGT files were provided",
        )
    entries: list[tuple[str, SampleMetadataContext, Path, str | None]] = []
    for sample_id, raw_entry in dataset.per_sample.items():
        sample_context = sample_contexts.get(sample_id)
        if sample_context is None or not isinstance(raw_entry, dict):
            continue
        vcf_path = _resolve_package_path(bundle.root, raw_entry.get("file") or raw_entry.get("vcf"))
        if vcf_path is None:
            continue
        declared = raw_entry.get("vcf_sample") or raw_entry.get("sample_name")
        entries.append((sample_id, sample_context, vcf_path, declared))

    def metadata_of(vcf_path: Path) -> dict[str, Any]:
        return {"source": "trgt", "filename": vcf_path.name, "uploaded_from": "family_package"}

    def file_of(sample_id: str, vcf_path: Path) -> str:
        """What a refusal of the sample's file names: the sample, and the file by its path in
        the package."""
        return f"The TRGT VCF of {sample_id} ({_display_path(bundle.root, vcf_path)})"

    # Every sample's file is read whole, and refused or accepted, before any sample's calls
    # are replaced: a later sample's refused file fails the dataset with every sample's
    # calls as they were. Each file is read again to be stored, so only
    # one sample's calls are held at a time: a genome-wide TRGT catalogue is large.
    for sample_id, sample_context, vcf_path, declared in entries:
        with _refusal_naming(file_of(sample_id, vcf_path)):
            async with _local_upload(vcf_path) as upload:
                text_value = await decode_repeat_upload_text(upload)
            await read_trgt_sample_calls(
                session,
                sample_context=sample_context,
                text_value=text_value,
                metadata=metadata_of(vcf_path),
                declared=declared,
            )
    sample_results: dict[str, Any] = {}
    for sample_id, sample_context, vcf_path, declared in entries:
        with _refusal_naming(file_of(sample_id, vcf_path)):
            async with _local_upload(vcf_path) as upload:
                text_value = await decode_repeat_upload_text(upload)
                # The sample's stored calls are deleted once its file has been read whole: a
                # file with no record for it fails the dataset with them as they were.
                sample_results[sample_id] = await ingest_trgt_text(
                    session,
                    sample_context=sample_context,
                    text_value=text_value,
                    metadata=metadata_of(vcf_path),
                    declared=declared,
                    replace=True,
                    analysis=job.analysis,
                )
    return summary.model_copy(
        update={
            "status": "imported",
            "message": "Imported sample-scoped TRGT files through existing repeat-expansion loader",
            "summary": sample_results,
        }
    )


@_dataset_importer("paraphase")
async def _import_paraphase_dataset(job: DatasetImportJob) -> FamilyImportDatasetSummary:
    session, bundle, dataset, summary = job.session, job.bundle, job.dataset, job.summary
    sample_contexts, conflict_mode = job.sample_contexts, job.conflict_mode
    sample_results: dict[str, Any] = {}
    # Every sample's JSON is read, and refused or accepted, before any sample's results are
    # replaced, as a package's TRGT files are: a later sample's refused JSON fails the
    # dataset with every sample's results as they were.
    checked: list[tuple[str, SampleMetadataContext, Path, list[dict[str, Any]]]] = []
    for sample_id, raw_entry in dataset.per_sample.items():
        sample_context = sample_contexts.get(sample_id)
        if sample_context is None or not isinstance(raw_entry, dict):
            continue
        # Paraphase results are stored in Postgres: the table read here is their store.
        if conflict_mode == "update" and (
            existing_count := await _paraphase_count(session, sample_context=sample_context)
        ):
            sample_results[sample_id] = {"skipped": True, "existing": existing_count}
            job.skipped_samples.add(sample_id)
            continue
        json_path = _resolve_package_path(bundle.root, raw_entry.get("json"))
        if json_path is None:
            continue
        payload = json.loads(await asyncio.to_thread(json_path.read_text, encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ImportRefused(f"Paraphase JSON for {sample_id} must contain an object")
        try:
            rows = _paraphase_rows_for_sample(
                sample_context=sample_context,
                path=json_path,
                payload=payload,
            )
        except ParaphaseValueError as exc:
            # Refused, as a TRGT value that cannot be read as a number is, before the
            # sample's results are deleted: a copy number its integer column cannot hold
            # would fail the insert with a database error.
            raise ImportRefused(
                f"Paraphase JSON for {sample_id} holds a value that cannot be read where a number "
                f"is expected ({error_text(exc)}); nothing was stored"
            ) from exc
        except ParaphaseLayoutError as exc:
            # Refused before the sample's results are deleted: a result in neither of
            # Paraphase's layouts could hide a fusion or a gene copy number.
            raise ImportRefused(
                f"Paraphase JSON for {sample_id} is in neither of Paraphase's layouts "
                f"({error_text(exc)}); nothing was stored"
            ) from exc
        if not rows:
            # Paraphase reports every region it analysed: a JSON without one is no result.
            raise ImportRefused(
                f"Paraphase JSON for {sample_id} holds no gene result; its results were not replaced"
            )
        checked.append((sample_id, sample_context, json_path, rows))
    for sample_id, sample_context, json_path, rows in checked:
        await _replace_sample_paraphase_rows(
            session,
            sample_context=sample_context,
            rows=rows,
        )
        sample_results[sample_id] = {
            "genes": len(rows),
            "filename": json_path.name,
        }
    return _sample_by_sample_outcome(
        summary,
        sample_results,
        skipped=[sample_id for sample_id, stats in sample_results.items() if _is_update_skip(stats)],
        imported_any=any(not _is_update_skip(stats) for stats in sample_results.values()),
        imported="Imported Paraphase JSON into sample paraphase result storage",
        partly="Imported Paraphase JSON; skipped existing samples in update mode:",
        skipped_all="Skipped Paraphase import in update mode because Paraphase results already exist for",
    )
