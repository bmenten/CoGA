"""The small-variant datasets of a package: the family VCF (``snv``), the per-sample and NIPT VCFs it takes in, and the phased haplotype blocks."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from functools import partial
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from fastapi import UploadFile
from ..core.coga_logging import error_text
from ..schemas import FamilyImportDatasetSummary
from .bounded_download import require_bgzf_path_end
from .clickhouse_interval_tracks import (
    count_interval_track_rows,
    delete_interval_track_sources,
    delete_interval_tracks,
)
from .clickhouse_variant_storage import count_family_small_variants, delete_family_small_variants
from .family_metadata_context import FamilyMetadataContext
from .upload_safety import read_path_text_bounded
from .variant_upload_files import _detect_small_variant_format_from_upload
from .variant_upload_service import (
    NIPT_SMALL_VARIANT_SOURCE,
    SmallVariantWriteState,
    upload_family_small_variant_file,
)
from .family_package_common import (
    HAPLOTYPE_ORIGIN_ROLES,
    QC_FAMILY_ROLES,
    FamilyPackageBundle,
    ImportRefused,
    ManifestDataset,
    _display_path,
    _resolve_package_path,
    _run_with_periodic_progress,
    known_vcf_sample_ids,
    per_sample_vcf_column,
    read_vcf_sample_columns,
    vcf_holds_a_data_line,
    vcf_sample_alias_map,
    VcfSampleColumnError,
)
from .family_package_nipt import (
    nipt_import_order,
    nipt_package_cfdna_sample,
    paternal_record_filter,
    scan_vcf_positions,
)
from .family_package_records import suffixed_source
from .family_package_qc import (
    parse_haplotype_origin_text,
    record_family_haplotype_origin as _record_family_haplotype_origin,
)
from .family_package_registration import _register_only
from .family_package_flags import UNRESOLVED_SNV_SOURCE
from .family_package_validation import _manifest_hpo_rows
from .import_progress import FilesReadInTurn
from .nipt import MONOGENIC_NIPT_ANALYSIS_TYPE
from .per_sample_small_variants import PerSampleVcf, upload_family_per_sample_small_variant_files
from .family_package_dataset_job import (
    DatasetImportJob,
    _PER_SAMPLE_COLUMN_REMEDY,
    _dataset_importer,
    _local_upload,
)


async def _stored_imputed_blocks(family_context: FamilyMetadataContext) -> int:
    """The family's haplotype blocks made from imputed genotypes, as the store holds them:
    what an update of the imputed genotypes reads beside their small variants, as the
    glimpse2 loader writes both and either is the dataset's data. Not what Postgres records
    of the track, which a failed overwrite's restore that stopped part-way can leave for rows
    it deleted. A family with no single assembly has no track rows."""
    if not family_context.assembly_name:
        return 0
    return await count_interval_track_rows(
        family_context.assembly_name,
        family_uuid=family_context.family_uuid,
        sample_uuid=None,
        track_type="haplotype",
        source="glimpse2",
    )


def _exclude_filters(dataset: ManifestDataset) -> Sequence[Any] | None:
    """The SNV dataset's ``exclude_filters``, one value or a list: FILTER values whose
    records carry no variant to review. DeepVariant marks reference blocks RefCall and
    zero-depth sites NoCall; on a whole-genome long-read callset those are half the file."""
    value = (dataset.model_extra or {}).get("exclude_filters")
    if isinstance(value, str):
        return [value]
    return value if isinstance(value, (list, tuple)) else None


def _small_variant_callset(upload: UploadFile) -> str:
    """The callset the small-variant loader stores the family VCF in ``upload`` as when
    its format is ``auto``: the caller its header names, else ``glimpse2`` (imputed
    genotypes) when the first record's FORMAT has genotype posteriors, or phased genotypes in
    a file whose header or name says it was phased. The loader's own reading of the file,
    from its start; raises as the loader does on a file it cannot read, one without a
    record, or one whose caller it cannot tell (``UnnamedCallerHTTPError``)."""
    return _detect_small_variant_format_from_upload(upload, "auto")


def snv_dataset_callset(bundle: FamilyPackageBundle) -> str:
    """The callset a package's ``snv`` dataset is stored as, as ``_import_snv_dataset``
    stores it: a monogenic NIPT's per-sample files as ``nipt``, a per-sample germline
    callset as the caller its dataset declares (``source_format``), and a family VCF as the
    ``source_format`` its dataset declares or, with ``auto`` (the default), as the callset
    the small-variant loader works out from the file (``_small_variant_callset``): the caller
    its header names, or ``glimpse2`` for imputed genotypes. The import's bookkeeping names
    it before anything is written (``dataset_scopes``), so it is read from the file here, as
    the loader reads it. ``auto`` (``UNRESOLVED_SNV_SOURCE``) when it cannot be
    told: no family VCF, one that cannot be read, or one whose caller neither the package nor
    the header names (which validation refuses). A pregnancy's package stores it as the
    pregnancy's own (``family_package_records.suffixed_source``: ``nipt_p1a2b3c4d``)."""
    dataset = bundle.manifest.datasets.get("snv")
    if dataset is None:
        return UNRESOLVED_SNV_SOURCE
    pregnancy = bundle.manifest.pregnancy
    source_format = str((dataset.model_extra or {}).get("source_format") or "auto")
    if dataset.per_sample and not dataset.family_vcf:
        if (bundle.manifest.analysis_type or "").strip() == MONOGENIC_NIPT_ANALYSIS_TYPE:
            return suffixed_source(NIPT_SMALL_VARIANT_SOURCE, pregnancy)
        # The caller its package declares, which validation requires.
        return suffixed_source(source_format, pregnancy)
    if source_format != "auto":
        return suffixed_source(source_format, pregnancy)
    try:
        vcf_path = _resolve_package_path(bundle.root, dataset.family_vcf)
        if vcf_path is None:
            return UNRESOLVED_SNV_SOURCE
        with vcf_path.open("rb") as handle:
            return suffixed_source(_small_variant_callset(UploadFile(file=handle, filename=vcf_path.name)), pregnancy)
    except Exception:  # noqa: BLE001 - the loader reads the file again, and says why it cannot
        return UNRESOLVED_SNV_SOURCE


def _declares_no_file(dataset: ManifestDataset) -> bool:
    return not dataset.family_vcf and not dataset.per_sample


def _declares_no_sample(dataset: ManifestDataset) -> bool:
    return not dataset.per_sample


def _extra_declares_none(dataset: ManifestDataset, keys: Sequence[str]) -> bool:
    extra = dataset.model_extra or {}
    return not any(extra.get(key) for key in keys)


# A package's dataset that carries nothing CoGA imports, by the test its importer applies
# before it registers the dataset only: no file and no sample entry, or only a file CoGA does
# not import (a per-sample GLIMPSE2 BCF, a family-level APCAD BED, a pipeline run record
# without its versions or parameters). Such a dataset brings nothing, so nothing of it can be
# missing: its scope says so (``dataset_scopes``), and an import that registers it brings it
# again. Only what the manifest declares is read: a dataset registered because a
# file it declares could not be found or read, or because the family has no single assembly,
# may lack data, and does not carry nothing. Validation refuses most datasets that declare
# no file at all (and skips a PCF dataset without one, which is then not imported); each
# test here follows its importer all the same.
_CARRIES_NOTHING: dict[str, Callable[[ManifestDataset], bool]] = {
    "snv": _declares_no_file,
    "sv_needlr": _declares_no_file,
    "repeats_trgt": _declares_no_file,
    "apcad": _declares_no_file,
    "haplotypes": lambda dataset: not dataset.family_vcf,
    "coverage": _declares_no_sample,
    "pcf": _declares_no_sample,
    "cnv": _declares_no_sample,
    "mito": _declares_no_sample,
    "alignments": _declares_no_sample,
    "qc": lambda dataset: _declares_no_sample(dataset) and _extra_declares_none(dataset, QC_FAMILY_ROLES),
    "pipeline_info": lambda dataset: _extra_declares_none(dataset, ("versions", "params")),
}


def dataset_carries_nothing(bundle: FamilyPackageBundle, dataset_type: str) -> bool:
    """Whether the package's ``dataset_type`` carries nothing CoGA imports, so that its
    importer registers it only (``_CARRIES_NOTHING``): the phenotypes when the package holds
    no HPO row (and no row with an error), any other dataset by what its manifest entry
    declares. False whenever that cannot be told (the HPO rows cannot be read): the safe
    side, as such a dataset may lack data."""
    if dataset_type == "phenotypes":
        try:
            rows = _manifest_hpo_rows(bundle.manifest, bundle.manifest.family_id or "")
        except Exception:  # noqa: BLE001 - the importer reads them again, and says why it cannot
            return False
        return not rows
    dataset = bundle.manifest.datasets.get(dataset_type)
    carries_nothing = _CARRIES_NOTHING.get(dataset_type)
    return dataset is not None and carries_nothing is not None and carries_nothing(dataset)


class SnvCallsetChanged(RuntimeError):
    """The family VCF of an ``snv`` dataset no longer reads as the callset its import
    recorded for it when it began: refused before anything of it was written."""


def _snv_callset_to_store(
    upload: UploadFile,
    source_format: str,
    scope: Mapping[str, Any] | None,
    own: Callable[[str], str] = lambda callset: callset,
) -> str:
    """The callset the SNV loader is to store the family VCF in ``upload`` as: the
    ``source_format`` the dataset declares, or with ``auto`` the one the loader would work
    out from the file, read on the handle it then reads; a pregnancy's own
    (``own``: ``DatasetImportJob.own_source``). The import recorded a callset for the dataset
    before its first write (``scope``, from ``snv_dataset_callset``); a file that no longer
    reads as that callset changed while the import ran, and is refused, so the import never
    stores a callset its bookkeeping does not name. Without a recorded callset (``auto``: the
    file could not be read then, or an import without bookkeeping) the file's own is stored."""
    if source_format != "auto":
        return own(source_format)
    callset = own(_small_variant_callset(upload))
    recorded = scope.get("source") if isinstance(scope, Mapping) else None
    if recorded not in (None, UNRESOLVED_SNV_SOURCE) and recorded != callset:
        raise SnvCallsetChanged(
            f"The SNV family VCF now reads as the {callset} callset, not the {recorded} callset "
            "this import recorded for it when it began: the file changed while the import ran. "
            "Nothing of it was imported; import the package again."
        )
    return callset


def _snv_dataset_source(job: DatasetImportJob, vcf_path: Path, source_format: str) -> str:
    """The callset the SNV importer stores its family VCF as: the rows its update check
    counts, and the only rows its clean-up after a failure removes. The
    ``source_format`` the dataset declares, or with ``auto`` the callset the import recorded
    for it before its first write (``job.scope``, from ``snv_dataset_callset``): never
    assumed, so an update of imputed genotypes reads the family's imputed genotypes, not its
    direct calls, and a failed import of one callset removes none of another. An import
    that recorded none (``auto``: it could not read the file when it began, or an import
    without its bookkeeping) reads it from the file here, as the loader reads it, and raises
    as the loader does on a file it cannot read: before anything is written or removed."""
    if source_format != "auto":
        return job.own_source(source_format)
    recorded = job.scope.get("source") if isinstance(job.scope, Mapping) else None
    if isinstance(recorded, str) and recorded and recorded != UNRESOLVED_SNV_SOURCE:
        return recorded
    with vcf_path.open("rb") as handle:
        return job.own_source(_small_variant_callset(UploadFile(file=handle, filename=vcf_path.name)))


@_dataset_importer("snv")
async def _import_snv_dataset(job: DatasetImportJob) -> FamilyImportDatasetSummary:
    session, bundle, dataset, summary = job.session, job.bundle, job.dataset, job.summary
    family_context, sample_contexts = job.family_context, job.sample_contexts
    conflict_mode, progress = job.conflict_mode, job.progress
    if not family_context.assembly_name:
        return await _register_only(summary, "Registered only; family is not linked to a single assembly")
    if dataset.per_sample and not dataset.family_vcf:
        # One VCF per sample: a monogenic NIPT's plasma and father, or the long-read
        # pipeline's per-sample callsets (a couple screened for carriership).
        if (bundle.manifest.analysis_type or "").strip() == MONOGENIC_NIPT_ANALYSIS_TYPE:
            return await _import_nipt_per_sample_snv(job)
        return await _import_per_sample_snv(job)
    vcf_path = _resolve_package_path(bundle.root, dataset.family_vcf)
    if vcf_path is None:
        return await _register_only(summary, "Registered only; family_vcf path is unavailable")
    extra = dataset.model_extra or {}
    source_format = str(extra.get("source_format") or "auto")
    # A family holds more than one small-variant callset, apart by source: the update check
    # and the clean-up below read only the callset this dataset stores, so neither touches
    # another. With auto that is the callset the import recorded from the file, never an
    # assumed clair3: an assumed callset would skip an update of imputed genotypes when the
    # family holds direct calls, replace the stored imputed genotypes in an update when it
    # holds none, and make the clean-up of a failed import of imputed genotypes delete the
    # direct calls. A declared source_format is used verbatim.
    snv_source = await asyncio.to_thread(_snv_dataset_source, job, vcf_path, source_format)
    exclude_filters = _exclude_filters(dataset)
    if conflict_mode == "update":
        existing_count = await count_family_small_variants(
            family_context.assembly_name,
            family_context.family_uuid,
            project_ids=family_context.project_ids,
            source=snv_source,
        )
        # Imputed genotypes come with the haplotype blocks made from them, which the loader
        # writes too: either is the dataset's data, as the haplotypes dataset's update reads
        # it, so blocks stored without their genotypes are left as they are.
        existing_blocks = await _stored_imputed_blocks(family_context) if snv_source == "glimpse2" else 0
        if existing_count or existing_blocks:
            what = (
                f"small variants of the {snv_source} callset"
                if existing_count
                else "haplotype blocks made from imputed genotypes"
            )
            return summary.model_copy(
                update={
                    "status": "skipped",
                    "message": f"Skipped SNV import in update mode because {what} already exist for this family",
                    "summary": {
                        "existing": existing_count,
                        **({"existing_haplotypes": existing_blocks} if snv_source == "glimpse2" else {}),
                    },
                }
            )
    annotation_path = _resolve_package_path(bundle.root, dataset.annotation_tsv)
    progress_lock = asyncio.Lock()

    async def report_snv_progress(stats: dict[str, Any]) -> None:
        if progress is None:
            return
        async with progress_lock:
            await progress(
                summary.model_copy(
                    update={
                        "status": "running",
                        "message": "Importing SNV VCF and VEP annotations",
                        "summary": stats,
                    }
                )
            )

    if progress is not None:
        await report_snv_progress(
            {
                "stage": "starting",
                "family_vcf": _display_path(bundle.root, vcf_path),
                "annotation_tsv": _display_path(bundle.root, annotation_path) if annotation_path else None,
            }
        )

    # Callers name the VCF's sample column after their own input file rather than the
    # sample; resolve those to family sample ids up front so the loader does not reject
    # the file outright.
    try:
        vcf_columns = await asyncio.to_thread(read_vcf_sample_columns, vcf_path, label="The SNV family VCF")
        sample_aliases, unresolved_samples = vcf_sample_alias_map(
            vcf_columns,
            set(sample_contexts),
            declared=extra.get("vcf_sample") or extra.get("sample_name"),
        )
    except VcfSampleColumnError as refused:
        raise ImportRefused(f"The SNV family VCF: {error_text(refused)}") from refused
    if unresolved_samples:
        raise ImportRefused(
            f"SNV VCF sample column(s) {unresolved_samples} match no sample in the family"
        )

    # With overwrite the VCF is read once, not first checked whole before the callset it
    # replaces is deleted (check_before_replacing): the import has snapshotted an existing
    # family and puts it back when a dataset fails, and a whole-genome callset is the
    # import's longest read. An update takes no snapshot, and reads the file whole first.
    check_before_replacing = conflict_mode != "overwrite"
    # Whether the loader began writing ClickHouse: the clean-up below deletes the callset
    # only then. A file the loader refused before it replaced anything (an annotation table
    # it cannot read, say) leaves the stored callset as it was, which an overwrite whose
    # snapshot could not be taken has nothing else to put back from.
    write_state = SmallVariantWriteState()

    async def run_upload() -> dict[str, Any]:
        async with _local_upload(vcf_path) as upload:
            # Stored as the callset the import recorded for it before its first write, and
            # nothing else: the one the update check counted and the clean-up
            # removes. One read from the file above (none was recorded) must still be it.
            callset = await asyncio.to_thread(
                _snv_callset_to_store, upload, source_format, job.scope, job.own_source
            )
            if callset != snv_source:
                raise SnvCallsetChanged(
                    f"The SNV family VCF now reads as the {callset} callset, not the {snv_source} "
                    "callset it read as when its dataset began: the file changed while the import "
                    "ran. Nothing of it was imported; import the package again."
                )
            if annotation_path is not None:
                async with _local_upload(annotation_path) as annotation_upload:
                    return await upload_family_small_variant_file(
                        session,
                        context=family_context,
                        sample_contexts=sample_contexts,
                        file=upload,
                        annotation_file=annotation_upload,
                        overwrite=True,
                        format_hint=callset,  # type: ignore[arg-type]
                        progress=report_snv_progress,
                        sample_aliases=sample_aliases,
                        exclude_filters=exclude_filters,
                        check_before_replacing=check_before_replacing,
                        write_state=write_state,
                        analysis=job.analysis,
                    )
            return await upload_family_small_variant_file(
                session,
                context=family_context,
                sample_contexts=sample_contexts,
                file=upload,
                overwrite=True,
                format_hint=callset,  # type: ignore[arg-type]
                progress=report_snv_progress,
                sample_aliases=sample_aliases,
                exclude_filters=exclude_filters,
                check_before_replacing=check_before_replacing,
                write_state=write_state,
                analysis=job.analysis,
            )

    try:
        result = await _run_with_periodic_progress(
            run_upload(),
            report=report_snv_progress if progress is not None else None,
            stats={
                "family_vcf": _display_path(bundle.root, vcf_path),
                "annotation_tsv": _display_path(bundle.root, annotation_path) if annotation_path else None,
            },
        )
    except SnvCallsetChanged:
        raise  # refused before the loader wrote anything: there is nothing to clean up
    except Exception:
        # Only the callset this dataset stores, which the loader replaces and writes (the
        # loader's own clean-up removes the haplotype blocks of imputed genotypes it was
        # writing): a failed import of imputed genotypes leaves the direct calls, and one of
        # direct calls the imputed genotypes. The flag the import leaves names
        # this callset, the dataset's scope. And only once the loader began writing it:
        # before that it replaced nothing.
        if write_state.began:
            with suppress(Exception):
                await delete_family_small_variants(
                    family_context.assembly_name,
                    family_context.family_uuid,
                    source=snv_source,
                )
        raise
    return summary.model_copy(
        update={
            "status": "imported",
            "message": "Imported through existing family small-variant loader",
            "summary": result,
        }
    )


@_dataset_importer("haplotypes")
async def _import_haplotypes_dataset(job: DatasetImportJob) -> FamilyImportDatasetSummary:
    session, bundle, dataset, summary = job.session, job.bundle, job.dataset, job.summary
    family_context, sample_contexts = job.family_context, job.sample_contexts
    conflict_mode, progress = job.conflict_mode, job.progress
    if not dataset.family_vcf:
        return await _register_only(
            summary,
            "Registered only; direct per-sample GLIMPSE2 BCF haplotype import is not implemented yet",
        )
    if not family_context.assembly_name:
        return await _register_only(summary, "Registered only; family is not linked to a single assembly")
    vcf_path = _resolve_package_path(bundle.root, dataset.family_vcf)
    if vcf_path is None:
        return await _register_only(summary, "Registered only; family_vcf path is unavailable")
    if conflict_mode == "update":
        existing_count = await count_family_small_variants(
            family_context.assembly_name,
            family_context.family_uuid,
            project_ids=family_context.project_ids,
            source="glimpse2",
        )
        # The stored blocks, not Postgres's record of them, as every update reads.
        existing_haplotype_count = await _stored_imputed_blocks(family_context)
        if existing_count or existing_haplotype_count:
            return summary.model_copy(
                update={
                    "status": "skipped",
                    "message": "Skipped the phased family VCF in update mode because small variants or haplotypes already exist",
                    "summary": {
                        "existing_small_variants": existing_count,
                        "existing_haplotypes": existing_haplotype_count,
                    },
                }
            )

    progress_lock = asyncio.Lock()

    async def report_haplotype_progress(stats: dict[str, Any]) -> None:
        if progress is None:
            return
        async with progress_lock:
            await progress(
                summary.model_copy(
                    update={
                        "status": "running",
                        "message": "Importing the phased family VCF and haplotype blocks",
                        "summary": stats,
                    }
                )
            )

    # With overwrite read once, as the SNV dataset's VCF: the import's snapshot puts an
    # existing family back when a dataset fails (check_before_replacing). The clean-up
    # below runs once the loader began writing, as the SNV dataset's.
    write_state = SmallVariantWriteState()

    async def run_upload() -> dict[str, Any]:
        async with _local_upload(vcf_path) as upload:
            return await upload_family_small_variant_file(
                session,
                context=family_context,
                sample_contexts=sample_contexts,
                file=upload,
                annotation_file=None,
                overwrite=True,
                format_hint="glimpse2",
                progress=report_haplotype_progress,
                check_before_replacing=conflict_mode != "overwrite",
                write_state=write_state,
                analysis=job.analysis,
            )

    try:
        result = await _run_with_periodic_progress(
            run_upload(),
            report=report_haplotype_progress if progress is not None else None,
            stats={"family_vcf": _display_path(bundle.root, vcf_path)},
        )
    except Exception:
        # The glimpse2 loader owns the imputed small-variant source and the haplotype
        # interval tracks, so scope the small-variant cleanup to glimpse2 (leaving the
        # annotated clair3 SNVs intact) while still clearing its own haplotype blocks,
        # of its own source as every track loader's. Only once the loader began
        # writing: a file it refused before that replaced nothing.
        if write_state.began:
            with suppress(Exception):
                await delete_family_small_variants(
                    family_context.assembly_name,
                    family_context.family_uuid,
                    source="glimpse2",
                )
            with suppress(Exception):
                await delete_interval_tracks(
                    family_context.assembly_name,
                    family_uuid=family_context.family_uuid,
                    track_type="haplotype",
                    source="glimpse2",
                )
            with suppress(Exception):
                await delete_interval_track_sources(
                    session,
                    family_uuid=family_context.family_uuid,
                    track_type="haplotype",
                    source="glimpse2",
                )
                await session.commit()
        raise
    haplotype_origin = await _record_pipeline_haplotype_origin(job)
    return summary.model_copy(
        update={
            "status": "imported",
            "message": (
                "Imported the phased family VCF as small variants and haplotype blocks"
                + ("; the pipeline's haplotype-origin reading on the family" if haplotype_origin else "")
            ),
            "summary": {**result, **({"haplotype_origin": haplotype_origin} if haplotype_origin else {})},
        }
    )


# The PGT pipeline names its haplotype-origin files after the affected parent.
_HAPLOTYPE_ORIGIN_SUFFIXES = ("_affected_normal_haplotype.csv", "_haplotype_conclusion.txt")


_HAPLOTYPE_CONCLUSION_MAX_CHARS = 2000


async def _record_pipeline_haplotype_origin(job: DatasetImportJob) -> dict[str, Any] | None:
    """Record the pipeline's reading of which haplotype of the affected parent is the
    affected one, when the haplotypes dataset declares it. The table counts, per
    haplotype of the parent, the sites it shares with the index's affected and normal
    haplotypes; the conclusion is the pipeline's own sentence. Both are kept verbatim
    as evidence: CoGA infers the risk haplotype itself, from the members' states."""
    extra = job.dataset.model_extra or {}
    root = job.bundle.root
    record: dict[str, Any] = {}
    files: dict[str, str] = {}
    for role in HAPLOTYPE_ORIGIN_ROLES:
        path = _resolve_package_path(root, extra.get(role))
        if path is None or not path.is_file():
            continue
        files[role] = _display_path(root, path)
        text_value = read_path_text_bounded(path, kind="Haplotype origin")
        if role == "haplotype_origin":
            rows = parse_haplotype_origin_text(text_value)
            if rows:
                record["haplotypes"] = rows
        else:
            conclusion = text_value.strip()[:_HAPLOTYPE_CONCLUSION_MAX_CHARS]
            if conclusion:
                record["conclusion"] = conclusion
        for suffix in _HAPLOTYPE_ORIGIN_SUFFIXES:
            if path.name.endswith(suffix) and len(path.name) > len(suffix):
                record.setdefault("parent", path.name[: -len(suffix)])
    if not record:
        return None
    record["files"] = files
    await _record_family_haplotype_origin(
        job.session,
        family_uuid=job.family_context.family_uuid,
        haplotype_origin=record,
    )
    return record


async def _import_nipt_per_sample_snv(job: DatasetImportJob) -> FamilyImportDatasetSummary:
    """Import a monogenic NIPT's SNV files, one per sample (``datasets.snv.per_sample``),
    as one callset, the pregnancy's ``nipt`` source (``DatasetImportJob.own_source``; see
    family_package_nipt): the father's calls of one pregnancy are never another's.

    The plasma file goes first, then every other file merges its calls into the stored
    rows (``overwrite_scope="samples"``), so each variant is one row holding each sample's
    call. A paternal file keeps only its calls at a plasma call position or at
    ``NIPT_PATERNAL_KEEP_MIN_VAF`` or more; the others are counted per sample
    (``skipped_by_filter``). Each file replaces its own sample's earlier calls, so a
    re-import of one file leaves the other sample's calls as they were.

    Each file's one sample column is read as its entry's sample, whatever it is named: the
    laboratory maps verified tubes to files named after other tubes. Validation warns of a
    column named neither as the member nor as the entry's ``vcf_sample``
    (``nipt_vcf_column_warning``); the summary records each sample's column.
    """
    session, bundle, dataset, summary = job.session, job.bundle, job.dataset, job.summary
    family_context, sample_contexts = job.family_context, job.sample_contexts
    assembly_name = family_context.assembly_name or ""
    callset = job.own_source(NIPT_SMALL_VARIANT_SOURCE)
    if job.conflict_mode == "update":
        existing_count = await count_family_small_variants(
            assembly_name,
            family_context.family_uuid,
            project_ids=family_context.project_ids,
            source=callset,
        )
        if existing_count:
            return summary.model_copy(
                update={
                    "status": "skipped",
                    "message": "Skipped the NIPT SNV import in update mode because its calls already exist",
                    "summary": {"existing": existing_count},
                }
            )
    cfdna_sample_id = nipt_package_cfdna_sample(bundle)
    plasma_positions: set[tuple[str, int]] = set()
    sample_results: dict[str, Any] = {}
    sample_files: list[tuple[str, Path]] = []
    for sample_id in nipt_import_order(cfdna_sample_id, dataset.per_sample):
        raw_entry = dataset.per_sample.get(sample_id)
        sample_context = sample_contexts.get(sample_id)
        if sample_context is None or not isinstance(raw_entry, dict):
            continue
        vcf_path = _resolve_package_path(bundle.root, raw_entry.get("vcf") or raw_entry.get("file"))
        if vcf_path is not None:
            sample_files.append((sample_id, vcf_path))
    # Every file is checked, its one sample column and a record, before the plasma's calls
    # are written, so a refused father's file fails the dataset with the plasma's calls as
    # they were. The loader refuses a file without a record as well; here it is found
    # before anything is written. So is a BGZF file that
    # does not end with BGZF's end-of-file block, which the loader refuses too.
    sample_columns: dict[str, list[str]] = {}
    for sample_id, vcf_path in sample_files:
        await asyncio.to_thread(
            require_bgzf_path_end, vcf_path, label=f"The NIPT SNV file of {sample_id} ({vcf_path.name})"
        )
        vcf_columns = await asyncio.to_thread(
            read_vcf_sample_columns, vcf_path, label=f"The NIPT SNV file of {sample_id}"
        )
        if len(vcf_columns) != 1:
            raise ImportRefused(
                f"The NIPT SNV file of {sample_id} must hold one sample; it has {len(vcf_columns)}"
            )
        if not await asyncio.to_thread(
            vcf_holds_a_data_line, vcf_path, label=f"The NIPT SNV file of {sample_id}"
        ):
            raise ImportRefused(
                f"The NIPT SNV file of {sample_id} ({vcf_path.name}) holds no record; "
                "no NIPT call was replaced"
            )
        sample_columns[sample_id] = vcf_columns
    files_read = FilesReadInTurn(path for _sample_id, path in sample_files)

    async def report_file_progress(stats: dict[str, Any], *, sample_id: str) -> None:
        if job.progress is None:
            return
        await job.progress(
            summary.model_copy(
                update={
                    "status": "running",
                    "message": "Importing the NIPT per-sample SNV files",
                    "summary": {"importing": sample_id, **stats, **files_read.stats(stats)},
                }
            )
        )

    for sample_id, vcf_path in sample_files:
        aliases, _unresolved = vcf_sample_alias_map(
            sample_columns[sample_id], set(sample_contexts), target_sample_id=sample_id
        )
        is_plasma = sample_id == cfdna_sample_id
        if is_plasma:
            plasma_positions = await asyncio.to_thread(scan_vcf_positions, vcf_path)
        async with _local_upload(vcf_path) as upload:
            result = await upload_family_small_variant_file(
                session,
                context=family_context,
                sample_contexts=sample_contexts,
                file=upload,
                overwrite=True,
                format_hint=callset,
                sample_aliases=aliases,
                overwrite_scope="samples",
                record_filter=None if is_plasma else paternal_record_filter(plasma_positions),
                analysis=job.analysis,
                progress=(
                    partial(report_file_progress, sample_id=sample_id)
                    if job.progress is not None
                    else None
                ),
            )
        files_read.next_file()
        sample_results[sample_id] = {
            **result,
            "role": "cfdna" if is_plasma else "paired_sample",
            "vcf": _display_path(bundle.root, vcf_path),
            # The column read as the sample's calls, whatever it is named.
            "vcf_column": sample_columns[sample_id][0],
        }
    if not sample_results:
        return await _register_only(summary, "Registered only; no per-sample SNV file is readable")
    return summary.model_copy(
        update={
            "status": "imported",
            "message": "Imported the NIPT per-sample SNV files as one callset",
            "summary": sample_results,
        }
    )


async def _import_per_sample_snv(job: DatasetImportJob) -> FamilyImportDatasetSummary:
    """Import ``datasets.snv.per_sample`` of a family that is not a monogenic NIPT: the
    long-read pipeline's per-sample callsets, read side by side as one callset named by the
    caller the dataset declares (see per_sample_small_variants).

    Every file is checked to hold its entry's sample (``per_sample_vcf_column``) before
    anything is written. With ``update`` the dataset is skipped when the family holds a
    callset of the caller the dataset declares; with ``overwrite`` the files replace it.
    """
    session, bundle, dataset, summary = job.session, job.bundle, job.dataset, job.summary
    family_context, sample_contexts = job.family_context, job.sample_contexts
    assembly_name = family_context.assembly_name or ""
    # The caller the dataset declares, which validation requires (a direct callset's name); a
    # pregnancy's own (DatasetImportJob.own_source).
    callset = job.own_source(str((dataset.model_extra or {}).get("source_format") or ""))
    if job.conflict_mode == "update":
        existing_count = await count_family_small_variants(
            assembly_name,
            family_context.family_uuid,
            project_ids=family_context.project_ids,
            source=callset,
        )
        if existing_count:
            return summary.model_copy(
                update={
                    "status": "skipped",
                    "message": "Skipped SNV import in update mode because small variants already exist for this family",
                    "summary": {"existing": existing_count},
                }
            )
    exclude_filters = _exclude_filters(dataset)
    files: list[PerSampleVcf] = []
    for sample_id, raw_entry in dataset.per_sample.items():
        if sample_id not in sample_contexts or not isinstance(raw_entry, dict):
            continue
        vcf_path = _resolve_package_path(bundle.root, raw_entry.get("vcf") or raw_entry.get("file"))
        if vcf_path is None:
            continue
        header = await asyncio.to_thread(read_vcf_sample_columns, vcf_path, label=f"The SNV file of {sample_id}")
        if len(header) != 1:
            raise ImportRefused(f"The SNV file of {sample_id} must hold one sample; it has {len(header)}")
        column = per_sample_vcf_column(
            header,
            target_sample_id=sample_id,
            known_sample_ids=await known_vcf_sample_ids(
                session,
                family_uuid=family_context.family_uuid,
                header_samples=header,
            ),
            declared=raw_entry.get("vcf_sample") or raw_entry.get("sample_name"),
            label=f"The SNV file of {sample_id}",
            remedy=_PER_SAMPLE_COLUMN_REMEDY,
        )
        files.append(PerSampleVcf(sample_id=sample_id, path=vcf_path, column=column))
    if not files:
        return await _register_only(summary, "Registered only; no per-sample SNV file is readable")
    progress_lock = asyncio.Lock()

    async def report_progress(stats: dict[str, Any]) -> None:
        if job.progress is None:
            return
        async with progress_lock:
            await job.progress(
                summary.model_copy(
                    update={
                        "status": "running",
                        "message": "Importing the per-sample SNV files as one callset",
                        "summary": stats,
                    }
                )
            )

    paths = {file.sample_id: _display_path(bundle.root, file.path) for file in files}
    if job.progress is not None:
        await report_progress({"stage": "starting", "per_sample": paths})
    result = await _run_with_periodic_progress(
        upload_family_per_sample_small_variant_files(
            session,
            context=family_context,
            sample_contexts=sample_contexts,
            files=files,
            overwrite=True,
            source=callset,
            analysis=job.analysis,
            exclude_filters=exclude_filters,
            progress=report_progress if job.progress is not None else None,
        ),
        report=report_progress if job.progress is not None else None,
        stats={"per_sample": paths},
    )
    return summary.model_copy(
        update={
            "status": "imported",
            "message": "Imported the per-sample SNV files as one callset",
            "summary": {**result, "per_sample": paths},
        }
    )
