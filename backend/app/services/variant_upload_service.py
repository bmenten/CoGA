"""Upload of a family's small-variant VCF into ClickHouse (``upload_family_small_variant_file``):
a whole family's callset, or one sample's calls of a callset stored one file per sample. What a
failure undoes follows how far the upload has written (``_UploadWrite``, ``_UploadPhase``). The
file is read by ``variant_upload_files``; imputed genotypes' haplotype blocks are written by
``haplotype_block_storage``."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from enum import Enum
import logging
from typing import Any, Awaitable, Callable, Collection, Final, Literal, Protocol, Sequence

from fastapi import HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import describe_error
from .access_control import CurrentUser
from .annotation_table_parser import VepAnnotationLookup
from .bed_service import get_track_presence_by_sample
from .clickhouse_variant_records import (
    SmallVariantCall,
    SmallVariantRecord,
)
from .clinvar_concordance import CONCORDANCE_KEY, ClinvarConcordance
from .clickhouse_variant_storage import (
    SmallVariantsNotRestored,
    begin_family_small_variant_write,
    count_family_small_variants,
    delete_family_small_variants,
    drop_staged_family_small_variant_entries,
    insert_small_variant_records,
    refresh_family_small_variant_summaries,
)
from .small_variant_entry_rewrite import (
    rewrite_staged_family_small_variants,
    stage_family_small_variant_entries,
)
from .family_metadata_context import FamilyMetadataContext, SampleMetadataContext
from .family_package_records import UNSPECIFIED_ANALYSIS
from .family_package_common import (
    DatasetLeftMissing,
)
from .family_package_marks import (
    FamilyWriteMark,
    end_family_write_mark,
    mark_family_upload,
    record_family_upload,
    record_family_upload_failure,
    small_variant_upload_scope,
)
from .family_variant_write_lock import (
    SMALL_VARIANTS,
    lock_family_variant_writes,
)
from .haplotype_block_builder import HaplotypeBlockBuilder
from .reviewed_variant_changes import record_interrupted_overwrites
from .haplotype_block_storage import (
    _delete_family_haplotype_blocks,
    _fetch_chromosome_sizes,
    _insert_haplotype_rows,
    record_haplotype_phase_corrections,
)
from .variant_query_common import NIPT_SMALL_VARIANT_SOURCE as _NIPT_SOURCE
from .vcf_fields import parse_format, parse_info
from .vcf_header_provenance import merge_module_maps
from .variant_upload_files import (
    ResolvedSmallVariantFormat,
    SmallVariantUploadFormat,
    _detect_small_variant_format_from_upload,
    excluded_filter_values,
    _open_streaming_vep_tsv_upload,
    _refuse_bgzf_without_its_end,
    _upload_metadata,
    _upload_size,
)
from .variant_upload_stream import (
    SmallVariantFileRead as _SmallVariantFileRead,
    SmallVariantUploadConfig as SmallVariantUploadConfig,
    VcfRecordStreamParser as _VcfRecordStreamParser,
    sample_call_ids,
)

# The callset an upload stores its rows as, which doubles as the ClickHouse ``source`` tag
# that scopes deletes and re-imports: a callset of direct calls named by its caller
# (``haplotypecaller``, ``clair3``, ``deepvariant``…: small_variant_callsets.py), the imputed
# genotypes (``glimpse2``) or the mtDNA calls (``mito``, a separate source so re-importing the
# nuclear callset never deletes the chrM calls), or ``auto``: the caller the VCF header names,
# or imputed genotypes. The caller's version is recorded in the family's annotation manifest
# from the header. "nipt" is the callset of a monogenic NIPT stored one file per sample (the
# cfDNA and the paternal VCF): only the package import writes it, per sample
# (``overwrite_scope="samples"``), so the REST upload, which replaces a whole callset with one
# file, does not offer it.
NIPT_SMALL_VARIANT_SOURCE: Final = _NIPT_SOURCE
# Decides whether a parsed record is stored: (chromosome, start, end of REF, the record's
# calls).
SmallVariantRecordFilter = Callable[[str, int, int, Sequence[SmallVariantCall]], bool]
SMALL_VARIANT_UPLOAD_BATCH_SIZE = 10_000
SMALL_VARIANT_PROGRESS_INTERVAL = 10_000

logger = logging.getLogger(__name__)
_parse_format = parse_format
_parse_info = parse_info
_sample_call_ids = sample_call_ids


async def _rewrite_with_sample_calls(
    context: FamilyMetadataContext,
    *,
    source: str,
    replaced: Collection[str],
    held: Collection[str],
) -> None:
    """Write ``source``'s staged rows back with the ``replaced`` samples' calls swapped for the
    uploaded ones (``small_variant_entry_rewrite``): each stored row keeps its project, its own
    fields and the other samples' calls (one without a FILTER of its own takes the row's, and
    its QUAL, when uploaded calls join it), and takes the uploaded calls of its variant; so each
    variant stays one row per project holding every sample's call.

    ClickHouse writes are not transactional, so when the rewrite fails after its delete the
    staged rows are written back, and the original error is raised. When they cannot be
    written back either, every sample's calls of the callset may be partly written or
    missing, not only the file's: ``DatasetLeftMissing`` is raised from the original error,
    naming each sample whose calls the rows held (``held``), and the import flags its dataset
    for each of them.
    """
    try:
        await rewrite_staged_family_small_variants(
            context.assembly_name or "", context.family_uuid, source=source, replaced=replaced
        )
    except SmallVariantsNotRestored as lost:
        raise DatasetLeftMissing(
            f"The {source} calls could not be written, nor put back as they were: those of "
            "every sample may be partly written or missing",
            samples=set(held),
        ) from lost.__cause__


@dataclass
class SmallVariantWriteState:
    """Whether a load of a small-variant VCF (``upload_family_small_variant_file``'s
    ``write_state``) has begun writing ClickHouse: its delete of the stored rows it replaces,
    or with none its first insert. A caller's clean-up after the load failed deletes only
    what a load that began may have replaced or partly written: one refused before that
    (an annotation file it cannot read, the lock, a check) replaced nothing."""

    began: bool = False


class _UploadPhase(Enum):
    """How far a small-variant upload (``upload_family_small_variant_file``) has written, and
    so what a failure must undo (``_RULES``). A whole-family upload goes from CHECKING to
    WRITING, through REPLACING when it replaces stored rows; a per-sample upload from
    CHECKING through STAGED and WRITING_STAGED to REWRITING."""

    # Nothing written or staged: the lock, the conflict, the check of the file, the mark.
    CHECKING = "checking"
    # Per sample: the callset's stored rows staged; they are untouched.
    STAGED = "staged"
    # Whole family: deleting the stored rows it replaces.
    REPLACING = "replacing"
    # Whole family, nothing stored replaced: its rows written, through its commit.
    WRITING = "writing"
    # Whole family, its stored rows deleted: its rows written, through its commit.
    WRITING_OVER_REPLACED = "writing_over_replaced"
    # Per sample: the file's rows staged beside the callset's.
    WRITING_STAGED = "writing_staged"
    # Per sample: the rewrite holds the staged rows, and puts the stored ones back itself
    # when it fails.
    REWRITING = "rewriting"


# What a mark becomes after a failure: removed (``end``), removed once what the upload
# wrote is deleted again (``end_once_deleted``), turned into the import-incomplete flag
# (``flag``), or left as it is (``keep``).
_MarkUndo = Literal["end", "end_once_deleted", "end_once_dropped", "flag", "keep"]


@dataclass(frozen=True)
class _PhaseRule:
    """What a phase means: whether the upload has begun writing ClickHouse in it
    (``SmallVariantWriteState.began``), and what a failure in it undoes, in this order: the
    staged rows dropped, the rows the upload wrote under its callset deleted, the mark."""

    began: bool
    drop_staged: bool
    delete_written: bool
    mark: _MarkUndo


_RULES: Final[dict[_UploadPhase, _PhaseRule]] = {
    _UploadPhase.CHECKING: _PhaseRule(began=False, drop_staged=False, delete_written=False, mark="end"),
    _UploadPhase.STAGED: _PhaseRule(began=False, drop_staged=True, delete_written=False, mark="end"),
    _UploadPhase.REPLACING: _PhaseRule(began=True, drop_staged=False, delete_written=False, mark="flag"),
    _UploadPhase.WRITING: _PhaseRule(began=True, drop_staged=False, delete_written=True, mark="end_once_deleted"),
    _UploadPhase.WRITING_OVER_REPLACED: _PhaseRule(began=True, drop_staged=False, delete_written=True, mark="flag"),
    _UploadPhase.WRITING_STAGED: _PhaseRule(began=True, drop_staged=True, delete_written=False, mark="end_once_dropped"),
    _UploadPhase.REWRITING: _PhaseRule(began=True, drop_staged=False, delete_written=False, mark="keep"),
}
_Step = Literal["stage", "replace", "write", "rewrite"]
# The phase each step leads to from the phases it may follow; any other step is a fault in
# the upload.
_STEPS: Final[dict[tuple[_Step, _UploadPhase], _UploadPhase]] = {
    ("stage", _UploadPhase.CHECKING): _UploadPhase.STAGED,
    ("replace", _UploadPhase.CHECKING): _UploadPhase.REPLACING,
    ("write", _UploadPhase.CHECKING): _UploadPhase.WRITING,
    ("write", _UploadPhase.REPLACING): _UploadPhase.WRITING_OVER_REPLACED,
    ("write", _UploadPhase.STAGED): _UploadPhase.WRITING_STAGED,
    ("rewrite", _UploadPhase.WRITING_STAGED): _UploadPhase.REWRITING,
}


@dataclass
class _UploadWrite:
    """One small-variant upload's write of its callset (``source``) for the family
    (``family_uuid``, in ``assembly_name``): its phase, entered (``step``) before the phase's
    first statement, and its mark. A failure undoes what its phase says (``undo``)."""

    assembly_name: str
    family_uuid: str
    source: ResolvedSmallVariantFormat
    write_state: SmallVariantWriteState | None
    cleanup_extra: Callable[[AsyncSession], Awaitable[None]] | None = None
    phase: _UploadPhase = _UploadPhase.CHECKING
    # A single-file upload's, written before its first ClickHouse write.
    mark: FamilyWriteMark | None = None

    def step(self, step: _Step) -> None:
        phase = _STEPS.get((step, self.phase))
        if phase is None:
            raise RuntimeError(f"A small-variant upload cannot {step} in its {self.phase.value} phase")
        self.phase = phase
        if self.write_state is not None and _RULES[phase].began:
            self.write_state.began = True

    async def undo(self, session: AsyncSession) -> None:
        """After a failure, what its phase says (``_RULES``). A clean-up of ClickHouse that
        fails is logged; the upload's own error is raised."""
        undo = _RULES[self.phase]
        assembly_name, family_uuid = self.assembly_name, self.family_uuid
        dropped = False
        if undo.drop_staged:
            try:
                await drop_staged_family_small_variant_entries(assembly_name, family_uuid)
                dropped = True
            except Exception as drop_error:  # noqa: BLE001 - the upload's own error is raised
                logger.warning(
                    "Failed to drop a failed upload's staged small-variant rows: %s", describe_error(drop_error)
                )
        deleted = False
        if undo.delete_written:
            try:
                await delete_family_small_variants(assembly_name, family_uuid, source=self.source)
                if self.cleanup_extra is not None:
                    await self.cleanup_extra(session)
                deleted = True
            except Exception:  # cleanup must not mask the original error
                logger.warning(
                    "Failed to clean up partial small-variant rows for family %s "
                    "after an upload error",
                    family_uuid,
                    exc_info=True,
                )
        if self.mark is None:
            return
        if undo.mark == "flag":
            dataset, scope = small_variant_upload_scope(self.source)
            await record_family_upload_failure(
                session,
                family_uuid=family_uuid,
                dataset=dataset,
                scope=scope,
                mark=self.mark,
            )
        elif (
            undo.mark == "end"
            or (undo.mark == "end_once_deleted" and deleted)
            or (undo.mark == "end_once_dropped" and dropped)
        ):
            await end_family_write_mark(session, family_uuid=family_uuid, mark=self.mark)


class RecordObserver:
    """Optional per-format upload observer (no-op base; overridden for imputed haplotype blocks)."""

    def validate_scope(self, overwrite_scope: Literal["source", "samples"]) -> None:
        return None

    async def has_existing(self, session: AsyncSession, context: FamilyMetadataContext) -> bool:
        return False

    async def prepare(self, session: AsyncSession, context: FamilyMetadataContext) -> None:
        return None

    async def delete_existing(self, session: AsyncSession, context: FamilyMetadataContext) -> None:
        return None

    def start_pass(
        self,
        *,
        context: FamilyMetadataContext,
        sample_contexts: dict[str, SampleMetadataContext],
        metadata_json: str,
    ) -> None:
        return None

    def add_sample(self, name: str) -> None:
        return None

    def observe(
        self,
        *,
        chrom: str,
        start: int,
        sample_names: list[str],
        calls: list[SmallVariantCall],
        calls_by_sample: dict[str, SmallVariantCall],
    ) -> None:
        return None

    def finish_check(self) -> None:
        return None

    async def persist(
        self,
        session: AsyncSession,
        *,
        context: FamilyMetadataContext,
        sample_contexts: dict[str, SampleMetadataContext],
        filename: str,
        metadata_json: str,
    ) -> tuple[int, int]:
        await _insert_haplotype_rows(
            session,
            assembly_name=context.assembly_name or "",
            rows=[],
            sample_contexts=sample_contexts,
            filename=filename,
            metadata_json=metadata_json,
            basis=None,
        )
        return 0, 0


class _HaplotypeRecordObserver(RecordObserver):
    """Observer for imputed genotype callsets that build and store haplotype blocks."""

    def __init__(self) -> None:
        self._chromosome_sizes: dict[str, int] = {}
        self._builder: HaplotypeBlockBuilder | None = None

    def validate_scope(self, overwrite_scope: Literal["source", "samples"]) -> None:
        if overwrite_scope == "samples":
            raise HTTPException(
                status_code=400,
                detail="Imputed genotypes and their haplotype blocks are replaced per family, not per sample",
            )

    async def has_existing(self, session: AsyncSession, context: FamilyMetadataContext) -> bool:
        present = await get_track_presence_by_sample(
            session,
            context=context,
            track_type="haplotype",
            chromosomes=[str(value) for value in range(1, 23)] + ["X", "Y", "M"],
        )
        return bool(present)

    async def prepare(self, session: AsyncSession, context: FamilyMetadataContext) -> None:
        self._chromosome_sizes = await _fetch_chromosome_sizes(session, context.assembly_id)

    async def delete_existing(self, session: AsyncSession, context: FamilyMetadataContext) -> None:
        await _delete_family_haplotype_blocks(
            session,
            assembly_name=context.assembly_name or "",
            family_uuid=context.family_uuid,
        )

    def start_pass(
        self,
        *,
        context: FamilyMetadataContext,
        sample_contexts: dict[str, SampleMetadataContext],
        metadata_json: str,
    ) -> None:
        self._builder = HaplotypeBlockBuilder(
            context=context,
            sample_contexts=sample_contexts,
            chromosome_sizes=self._chromosome_sizes,
            metadata_json=metadata_json,
        )

    def add_sample(self, name: str) -> None:
        if self._builder is not None:
            self._builder.add_sample(name)

    def observe(
        self,
        *,
        chrom: str,
        start: int,
        sample_names: list[str],
        calls: list[SmallVariantCall],
        calls_by_sample: dict[str, SmallVariantCall],
    ) -> None:
        if self._builder is not None:
            self._builder.observe(
                chrom=chrom,
                start=start,
                sample_names=sample_names,
                calls=calls,
                calls_by_sample=calls_by_sample,
            )

    def finish_check(self) -> None:
        if self._builder is not None:
            self._builder.finish()

    async def persist(
        self,
        session: AsyncSession,
        *,
        context: FamilyMetadataContext,
        sample_contexts: dict[str, SampleMetadataContext],
        filename: str,
        metadata_json: str,
    ) -> tuple[int, int]:
        assert self._builder is not None
        haplotype_rows = self._builder.finish()
        await _insert_haplotype_rows(
            session,
            assembly_name=context.assembly_name or "",
            rows=haplotype_rows,
            sample_contexts=sample_contexts,
            filename=filename,
            metadata_json=metadata_json,
            basis=self._builder.basis(),
        )
        phase_corrections = self._builder.phase_corrections
        await record_haplotype_phase_corrections(
            session, family_uuid=context.family_uuid, corrections=phase_corrections
        )
        return len(haplotype_rows), len(phase_corrections)


def _observer_for_format(resolved_format: ResolvedSmallVariantFormat) -> RecordObserver:
    return _HaplotypeRecordObserver() if resolved_format == "glimpse2" else RecordObserver()


class _UploadWriteStrategy(Protocol):
    async def prepare_target(
        self,
        session: AsyncSession,
        context: FamilyMetadataContext,
        upload_write: _UploadWrite,
    ) -> tuple[bool, set[str]]: ...

    async def begin_write(
        self,
        session: AsyncSession,
        context: FamilyMetadataContext,
        upload_write: _UploadWrite,
        *,
        replaces_stored: bool,
    ) -> None: ...

    async def finalize_write(
        self,
        context: FamilyMetadataContext,
        upload_write: _UploadWrite,
        read: _SmallVariantFileRead,
        stored_samples: set[str],
    ) -> None: ...

    def upload_scope(self, read: _SmallVariantFileRead) -> tuple[str, dict[str, Any]]: ...


@dataclass(frozen=True)
class _WholeFamilyWriteStrategy:
    source: ResolvedSmallVariantFormat
    overwrite: bool
    observer: RecordObserver

    async def prepare_target(
        self,
        session: AsyncSession,
        context: FamilyMetadataContext,
        upload_write: _UploadWrite,
    ) -> tuple[bool, set[str]]:
        _ = upload_write
        existing_variants = await count_family_small_variants(
            context.assembly_name or "",
            context.family_uuid,
            project_ids=context.project_ids,
            source=self.source,
        )
        existing_extra = await self.observer.has_existing(session, context)
        replaces_stored = bool(existing_variants or existing_extra)
        if replaces_stored and not self.overwrite:
            raise HTTPException(
                status_code=409,
                detail="Small variants or haplotype blocks already exist for this family",
            )
        return replaces_stored, set()

    async def begin_write(
        self,
        session: AsyncSession,
        context: FamilyMetadataContext,
        upload_write: _UploadWrite,
        *,
        replaces_stored: bool,
    ) -> None:
        if replaces_stored:
            upload_write.step("replace")
            await delete_family_small_variants(
                context.assembly_name or "", context.family_uuid, source=self.source
            )
            await self.observer.delete_existing(session, context)
        upload_write.step("write")
        await begin_family_small_variant_write(context.assembly_name or "", context.family_uuid)

    async def finalize_write(
        self,
        context: FamilyMetadataContext,
        upload_write: _UploadWrite,
        read: _SmallVariantFileRead,
        stored_samples: set[str],
    ) -> None:
        _ = (upload_write, read, stored_samples)
        await refresh_family_small_variant_summaries(
            context.assembly_name or "",
            context.family_uuid,
        )

    def upload_scope(self, read: _SmallVariantFileRead) -> tuple[str, dict[str, Any]]:
        _ = read
        return small_variant_upload_scope(self.source)


@dataclass(frozen=True)
class _PerSampleWriteStrategy:
    source: ResolvedSmallVariantFormat

    async def prepare_target(
        self,
        session: AsyncSession,
        context: FamilyMetadataContext,
        upload_write: _UploadWrite,
    ) -> tuple[bool, set[str]]:
        _ = session
        upload_write.step("stage")
        stored_samples = await stage_family_small_variant_entries(
            context.assembly_name or "", context.family_uuid, source=self.source
        )
        return False, stored_samples

    async def begin_write(
        self,
        session: AsyncSession,
        context: FamilyMetadataContext,
        upload_write: _UploadWrite,
        *,
        replaces_stored: bool,
    ) -> None:
        _ = (session, context, replaces_stored)
        upload_write.step("write")

    async def finalize_write(
        self,
        context: FamilyMetadataContext,
        upload_write: _UploadWrite,
        read: _SmallVariantFileRead,
        stored_samples: set[str],
    ) -> None:
        upload_write.step("rewrite")
        await _rewrite_with_sample_calls(
            context,
            source=self.source,
            replaced=read.replaced_call_ids,
            held=stored_samples | set(read.sample_names),
        )

    def upload_scope(self, read: _SmallVariantFileRead) -> tuple[str, dict[str, Any]]:
        dataset, scope = small_variant_upload_scope(self.source)
        return dataset, {**scope, "samples": sorted(set(read.sample_names))}


async def upload_family_small_variant_file(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    sample_contexts: dict[str, SampleMetadataContext],
    file: UploadFile,
    overwrite: bool,
    format_hint: SmallVariantUploadFormat,
    annotation_file: UploadFile | None = None,
    progress: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    sample_aliases: dict[str, str] | None = None,
    exclude_filters: Sequence[str] | None = None,
    vep_annotations: VepAnnotationLookup | None = None,
    overwrite_scope: Literal["source", "samples"] = "source",
    record_filter: SmallVariantRecordFilter | None = None,
    sample_column: str | None = None,
    uploaded_by: CurrentUser | None = None,
    check_before_replacing: bool = True,
    write_state: SmallVariantWriteState | None = None,
    analysis: str = UNSPECIFIED_ANALYSIS,
) -> dict[str, Any]:
    """Load a family's small-variant VCF into ClickHouse. ``uploaded_by`` is the user of a single-file
    upload, which marks the family and records what it brought (``mark_family_upload``,
    ``record_family_upload``); None for a package import, which has a mark and records of its own."""
    if not context.assembly_name:
        raise HTTPException(
            status_code=400,
            detail="Could not resolve a single assembly for this family",
        )
    _refuse_bgzf_without_its_end(file, kind="VCF")

    if annotation_file is not None:
        vep_annotations = await asyncio.to_thread(_open_streaming_vep_tsv_upload, annotation_file)

    upload_write: _UploadWrite | None = None
    try:
        resolved_format = _detect_small_variant_format_from_upload(file, format_hint)
        observer = _observer_for_format(resolved_format)
        observer.validate_scope(overwrite_scope)
        config = SmallVariantUploadConfig(
            resolved_format=resolved_format,
            annotation_version="vep_tsv" if vep_annotations is not None else "vcf_info",
            metadata_json=_upload_metadata(resolved_format, file),
            alias_map={str(key): str(value) for key, value in (sample_aliases or {}).items()},
            excluded_filters=excluded_filter_values(exclude_filters),
            vep_annotations=vep_annotations,
            overwrite=overwrite,
            overwrite_scope=overwrite_scope,
            record_filter=record_filter,
            sample_column=sample_column,
            check_before_replacing=check_before_replacing,
            analysis=analysis,
            bytes_total=_upload_size(file) if progress is not None else None,
            progress=progress,
            batch_size=SMALL_VARIANT_UPLOAD_BATCH_SIZE,
            progress_interval=SMALL_VARIANT_PROGRESS_INTERVAL,
        )
        upload_write = _UploadWrite(
            assembly_name=context.assembly_name,
            family_uuid=context.family_uuid,
            source=resolved_format,
            write_state=write_state,
            cleanup_extra=lambda cleanup_session: observer.delete_existing(cleanup_session, context),
        )
        strategy: _UploadWriteStrategy = (
            _PerSampleWriteStrategy(source=resolved_format)
            if overwrite_scope == "samples"
            else _WholeFamilyWriteStrategy(source=resolved_format, overwrite=overwrite, observer=observer)
        )

        await lock_family_variant_writes(
            session,
            context.family_uuid,
            [SMALL_VARIANTS],
            samples={sample.sample_uuid: sample.sample_id for sample in sample_contexts.values()},
        )
        replaces_stored, stored_samples = await strategy.prepare_target(session, context, upload_write)
        await observer.prepare(session, context)

        async def _insert_batch(
            batch: list[SmallVariantRecord], staged_from: int | None
        ) -> None:
            await insert_small_variant_records(
                context.assembly_name or "",
                context.family_uuid,
                context.project_ids,
                batch,
                annotation_version=config.annotation_version,
                staged_from=staged_from,
            )

        concordance = ClinvarConcordance(context.assembly_name)
        parser = _VcfRecordStreamParser(
            context=context,
            sample_contexts=sample_contexts,
            file=file,
            config=config,
            observer=observer,
            concordance=concordance,
            stored_samples=stored_samples,
            insert_batch=_insert_batch,
        )
        if replaces_stored and check_before_replacing:
            await parser.read_file(write=False)
            observer.finish_check()
        if uploaded_by is not None:
            upload_write.mark = await mark_family_upload(
                family_uuid=context.family_uuid,
                items=[small_variant_upload_scope(resolved_format)],
            )

        await strategy.begin_write(session, context, upload_write, replaces_stored=replaces_stored)
        read = await parser.read_file(write=True)
        await strategy.finalize_write(context, upload_write, read, stored_samples)

        haplotypes_inserted, phase_corrections_count = await observer.persist(
            session,
            context=context,
            sample_contexts=sample_contexts,
            filename=file.filename or "",
            metadata_json=config.metadata_json,
        )
        if uploaded_by is not None:
            if overwrite:
                # The upload may end the mark of an import that stopped while putting the family back.
                await record_interrupted_overwrites(session, context=context, user=uploaded_by)
            dataset, scope = strategy.upload_scope(read)
            await record_family_upload(
                session,
                family_uuid=context.family_uuid,
                dataset=dataset,
                scope=scope,
                overwrite=overwrite,
                mark=upload_write.mark,
            )

        from .annotation_manifest_service import merge_vcf_header_provenance

        annotation_provenance = read.header.provenance_modules()
        if vep_annotations is not None and vep_annotations.provenance_modules:
            annotation_provenance = merge_module_maps(
                vep_annotations.provenance_modules, annotation_provenance
            )
        await merge_vcf_header_provenance(
            session,
            family_uuid=context.family_uuid,
            assembly_id=context.assembly_id,
            modules=annotation_provenance,
            analysis=analysis,
            modality="snv",
        )
        await session.commit()
        upload_write = None

        clinvar_concordance = await concordance.report(
            session,
            modules=annotation_provenance,
            family_uuid=context.family_uuid,
            source=resolved_format,
            samples=list(dict.fromkeys(read.sample_names)),
        )
        if read.skipped_malformed:
            logger.warning(
                "Skipped %d malformed small-variant row(s) (unparseable or out-of-range POS) "
                "during upload for family %s",
                read.skipped_malformed,
                context.family_uuid,
            )
        result = {
            "inserted": read.inserted,
            "skipped_malformed": read.skipped_malformed,
            "skipped_filtered": read.skipped_filtered,
            "skipped_by_filter": read.skipped_by_filter,
            "excluded_filters": sorted(config.excluded_filters),
            "haplotypes_inserted": haplotypes_inserted,
            "haplotype_phase_corrections": phase_corrections_count,
            "source_format": resolved_format,
            "annotation_rows": vep_annotations.row_count if vep_annotations else 0,
            "annotation_source": "vep_tsv" if vep_annotations else None,
            "annotation_version": config.annotation_version,
            "annotation_provenance": annotation_provenance,
            CONCORDANCE_KEY: clinvar_concordance,
            "insert_batch_size": SMALL_VARIANT_UPLOAD_BATCH_SIZE,
        }
        if progress is not None:
            await progress(result)
        return result
    except Exception:
        if upload_write is not None:
            await upload_write.undo(session)
        raise
    finally:
        if annotation_file is not None and vep_annotations is not None:
            vep_annotations.close()
