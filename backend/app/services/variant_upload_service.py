"""Upload of a family's small-variant VCF into ClickHouse (``upload_family_small_variant_file``):
a whole family's callset, or one sample's calls of a callset stored one file per sample. What a
failure undoes follows how far the upload has written (``_UploadWrite``, ``_UploadPhase``). The
file is read by ``variant_upload_files``; imputed genotypes' haplotype blocks are written by
``haplotype_block_storage``."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from enum import Enum
import logging
from typing import Any, Awaitable, Callable, Collection, Final, Generator, Iterable, Literal, Sequence

from fastapi import HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import describe_error, scrub_log
from .annotation_table_parser import VepAnnotationLookup
from .bed_service import get_track_presence_by_sample
from .clickhouse_column_bounds import UINT32, column_int
from .clickhouse_variant_records import (
    SmallVariantCall,
    SmallVariantRecord,
)
from .clickhouse_variant_ids import build_small_variant_id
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
from .data_scope import normalize_chromosome
from .family_identifiers import visible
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
from .genotypes import genotype_notation_refusal, is_vcf_genotype
from .haplotype_block_builder import HaplotypeBlockBuilder
from .haplotype_block_storage import (
    _delete_family_haplotype_blocks,
    _fetch_chromosome_sizes,
    _insert_haplotype_rows,
    record_haplotype_phase_corrections,
)
from .import_progress import bytes_read_on_disk, read_stats
from .variant_annotation_parser import (
    AnnotationHeaderState,
    clinvar_file_annotated,
    extract_small_variant_annotations,
    update_annotation_header_state,
)
from .clickhouse_variant_queries import NIPT_SMALL_VARIANT_SOURCE as _NIPT_SOURCE
from .vcf_call_metrics import record_filter_values, single_sample_call_metrics
# Under the names this module's readers, per_sample_small_variants and the tests use.
from .vcf_fields import parse_format as _parse_format, parse_info as _parse_info
from .vcf_header_provenance import (
    extract_header_provenance,
    merge_module_maps,
)
from .variant_upload_files import (
    ResolvedSmallVariantFormat,
    SmallVariantUploadFormat,
    _LoopStep,
    _detect_small_variant_format_from_upload,
    _first_present_float,
    _first_present_int,
    _iter_upload_text_lines,
    _parse_float_list,
    _parse_int_list,
    _parse_qual,
    _parse_vep_tsv_annotation_upload,
    _read_off_the_event_loop,
    _refuse_bgzf_without_its_end,
    _upload_metadata,
    _upload_size,
)

# Meta-header lines that occur in bulk (one per contig/field) and carry no
# provenance — skipped from the capture buffer so only version-bearing lines are
# kept (the parser also ignores them, this just bounds memory).
_PROVENANCE_SKIP_PREFIXES = (
    "##FORMAT",
    "##FILTER",
    "##contig",
    "##ALT",
    "##SAMPLE",
    "##PEDIGREE",
    "##GVCFBlock",
)
_PROVENANCE_HEADER_CAP = 200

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


def _sample_call_ids(samples: Iterable[SampleMetadataContext]) -> set[str]:
    """The IDs the stored calls of these samples name them by."""
    return {sample.sample_id for sample in samples if sample.sample_id}


async def _rewrite_with_sample_calls(
    context: FamilyMetadataContext,
    *,
    source: str,
    replaced: Collection[str],
    held: Collection[str],
) -> None:
    """Write ``source``'s staged rows back with the ``replaced`` samples' calls swapped for the
    uploaded ones (``small_variant_entry_rewrite``): each stored row keeps its project, its own
    fields and the other samples' calls as stored, and takes the uploaded calls of its variant;
    so each variant stays one row per project holding every sample's call.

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
_MarkUndo = Literal["end", "end_once_deleted", "flag", "keep"]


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
    _UploadPhase.WRITING_STAGED: _PhaseRule(began=True, drop_staged=True, delete_written=False, mark="keep"),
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
    first statement, and its mark. A failure undoes what its phase says (``undo``). Steps: ``stage`` (a per-sample upload stages the
    callset's stored rows), ``replace`` (a whole-family upload deletes the stored rows it
    replaces), ``write`` (the file's rows are written), ``rewrite`` (a per-sample upload
    merges its staged rows into the stored ones)."""

    assembly_name: str
    family_uuid: str
    source: ResolvedSmallVariantFormat
    write_state: SmallVariantWriteState | None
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
        if undo.drop_staged:
            # A per-sample upload that failed before its rewrite: the stored rows were never
            # touched, and what it staged goes.
            try:
                await drop_staged_family_small_variant_entries(assembly_name, family_uuid)
            except Exception as drop_error:  # noqa: BLE001 - the upload's own error is raised
                logger.warning(
                    "Failed to drop a failed upload's staged small-variant rows: %s", describe_error(drop_error)
                )
        deleted = False
        if undo.delete_written:
            # Rows the upload wrote (a DB error mid-batch, a malformed annotation, etc.) must
            # not stay queryable under this family: its own callset is deleted, best-effort.
            try:
                await delete_family_small_variants(assembly_name, family_uuid, source=self.source)
                if self.source == "glimpse2":
                    await _delete_family_haplotype_blocks(
                        session,
                        assembly_name=assembly_name,
                        family_uuid=family_uuid,
                    )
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
            # The upload had begun deleting the stored rows it replaces, and failed: the
            # family may hold neither those nor its own, so it is flagged import-incomplete
            # for what the upload was to bring, and does not read as complete. The mark goes
            # with that write.
            dataset, scope = small_variant_upload_scope(self.source)
            await record_family_upload_failure(
                session,
                family_uuid=family_uuid,
                dataset=dataset,
                scope=scope,
                mark=self.mark,
            )
        elif undo.mark == "end" or (undo.mark == "end_once_deleted" and deleted):
            # Nothing stored was replaced, and what the upload wrote is removed again (or it
            # wrote nothing): the family is as it was before the upload. Otherwise the mark
            # stays, as the upload's rows may be left partly written.
            await end_family_write_mark(session, family_uuid=family_uuid, mark=self.mark)


@dataclass
class _SmallVariantFileRead:
    """What one read of a small-variant VCF found (``upload_family_small_variant_file``):
    its samples and meta-header, the records it stored (or, read to check the file, would
    have stored) and those it left out, and the haplotype blocks its records make."""

    haplotype_blocks: HaplotypeBlockBuilder | None
    sample_names: list[str] = field(default_factory=list)
    annotation_state: AnnotationHeaderState = field(default_factory=AnnotationHeaderState)
    provenance_header_lines: list[str] = field(default_factory=list)
    # A per-sample upload: the ids the replaced samples' calls may be stored under; the file's
    # own rows are staged, and merged into the stored ones at its end.
    replaced_call_ids: set[str] = field(default_factory=set)
    inserted: int = 0
    skipped_malformed: int = 0
    skipped_filtered: int = 0
    skipped_by_filter: int = 0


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
    record_upload: bool = False,
    check_before_replacing: bool = True,
    write_state: SmallVariantWriteState | None = None,
    analysis: str = UNSPECIFIED_ANALYSIS,
) -> dict[str, Any]:
    """Load a family's small-variant VCF into ClickHouse.

    ``sample_aliases`` maps a VCF ``#CHROM`` sample column onto a family sample id, for
    callers that name the column after the input file rather than the sample (the
    long-read CNV caller writes ``Sample0``, TRGT writes ``<sample>_sort``). Without it
    such a column is rejected as "not found in family".

    ``exclude_filters`` drops records carrying any of the named FILTER values before
    they are stored. The long-read DeepVariant callset marks reference blocks and
    no-call sites with ``RefCall``/``NoCall``; those are half of a 10.7M-record
    whole-genome VCF and carry no variant to review.

    ``vep_annotations`` supplies an already-parsed annotation lookup, for callers whose
    annotation file is not a VEP TSV (the mitochondrial callset is annotated by
    mutserve). It is mutually exclusive with ``annotation_file``, which parses one. The
    upload closes only a lookup it parsed itself: a caller's stays open, for the caller
    to read after the upload and close.

    ``overwrite_scope`` says what the upload replaces. ``"source"``, the default, is the
    family's rows of the upload's callset: a family VCF holds every sample's calls.
    ``"samples"`` is for a callset stored one file per sample (the mitochondrial calls):
    only the calls of the samples the file's ``#CHROM`` line names are replaced, every
    other call of the callset is written back as stored, and each variant stays one row
    holding every sample's call. The conflict (409) is then about those samples' calls,
    and the file's rows are merged into the stored ones at its end, in one rewrite.

    ``sample_column`` reads that one ``#CHROM`` column and ignores the others: a file stored
    as one sample's (the per-sample mitochondrial files), whose sample the caller chose with
    ``per_sample_vcf_column``. Without it every column is read.

    ``record_filter`` decides, per parsed record, whether it is stored; the records it
    drops are counted (``skipped_by_filter``). The NIPT import uses it to leave out the
    paternal file's low-level noise (see ``family_package_datasets_small_variants``).

    When the VCF holds one sample, its record's FILTER values and caller metrics (TLOD,
    FS, ...) are that call's own, and are kept with the call (``vcf_call_metrics``).

    ``progress`` is told, every ``SMALL_VARIANT_PROGRESS_INTERVAL`` records read, the
    records read (``processed``, the ones left out included), those stored so far
    (``inserted``) and the bytes of the file read (``bytes_read`` of ``bytes_total``),
    from which a package import estimates the time left (import_progress).

    ``record_upload`` is for the single-file upload: what it brought is recorded for the
    family, and with ``overwrite`` struck off a whole-family entry, in the transaction that
    commits its rows (``record_family_upload``). A package import records what it imported
    itself, when it ends.

    A BGZF file that does not end with BGZF's end-of-file block (cut short, perhaps exactly
    where one of its blocks ends) is refused (400) before anything is read or replaced,
    whatever ``check_before_replacing`` says.

    An upload that replaces stored rows (with ``overwrite``, the family's rows of its
    callset, and for imputed genotypes the family's haplotype blocks) reads and checks the
    whole file before it deletes them (``check_before_replacing``): a first read
    builds every record as the write builds it, and the haplotype blocks, and stores
    nothing, so a file the upload refuses (400, 413) or cannot read leaves the stored rows
    as they were. Then the rows are deleted and the file is read again and written: the
    file streams through both reads, and is never held in memory. The check reports no
    progress. ClickHouse has no transactions, so a write that fails after the delete (an
    insert error) leaves the callset without its rows: the clean-up below removes what the
    write stored, and a single-file upload then flags the family import-incomplete for
    what it was to bring (``record_family_upload_failure``), as an import flags a dataset
    that failed. A package import passes ``check_before_replacing=False``: when one of its
    datasets fails it puts the family back from the snapshot it took first, and it reads a
    whole-genome callset once.

    A single-file upload (``record_upload``) also marks the family before its first
    ClickHouse write -- the delete of what it replaces, or with nothing stored its first
    insert -- in a transaction of its own (``mark_family_upload``): a process that
    stops after that write (a restart, a crash, running out of memory) runs none of the
    clean-up below, and leaves the family marked for the callset, which gates its sign-out.
    The upload's commit removes the mark; a failure removes it once the clean-up has removed
    what the upload wrote, with nothing stored before, or turns it into the flag above.

    ``write_state`` is told when the load begins writing ClickHouse (``began``), at the same
    point: a package import's clean-up after a failed load deletes its callset only then,
    never after a file the load refused before it replaced anything.

    ``analysis`` is the analysis whose annotation manifest the file's versions go into: a
    package import's (its package record's key); a single-file upload belongs to none
    (``UNSPECIFIED_ANALYSIS``).
    """
    if not context.assembly_name:
        raise HTTPException(
            status_code=400,
            detail="Could not resolve a single assembly for this family",
        )
    # A BGZF file cut where one of its blocks ends is refused before anything else: a
    # package import reads its file only after the delete.
    _refuse_bgzf_without_its_end(file, kind="VCF")

    alias_map = {str(key): str(value) for key, value in (sample_aliases or {}).items()}
    excluded_filters = {str(value).strip() for value in (exclude_filters or []) if str(value).strip()}
    if annotation_file is not None:
        vep_annotations = await asyncio.to_thread(
            _parse_vep_tsv_annotation_upload,
            annotation_file,
        )
    annotation_version = "vep_tsv" if vep_annotations is not None else "vcf_info"
    # The upload's write of its callset, once the callset is known: what a failure undoes
    # follows its phase (_UploadWrite). A failure before it (the callset refused) wrote
    # nothing.
    upload_write: _UploadWrite | None = None
    samples_scope = overwrite_scope == "samples"
    # A per-sample upload: the samples whose calls the callset's rows hold as stored, staged
    # for the rewrite at its end, which merges the file's rows into them.
    stored_samples: set[str] = set()
    try:
        resolved_format = _detect_small_variant_format_from_upload(file, format_hint)
        upload_write = _UploadWrite(
            assembly_name=context.assembly_name,
            family_uuid=context.family_uuid,
            source=resolved_format,
            write_state=write_state,
        )
        # A family holds more than one small-variant callset at once (annotated
        # clair3 SNVs plus imputed glimpse2 genotypes), distinguished by ``source``.
        # Scope the overwrite to this upload's own source so re-importing one loader
        # never deletes the other's rows. Haplotype blocks belong to glimpse2 only.
        loads_haplotype_blocks = resolved_format == "glimpse2"
        if samples_scope and loads_haplotype_blocks:
            raise HTTPException(
                status_code=400,
                detail="Imputed genotypes and their haplotype blocks are replaced per family, not per sample",
            )
        # One write of the family's small variants at a time, from the first read below
        # until the commit at the end: no other write's read, delete or insert falls in
        # between. The family's samples must still be stored once it is this upload's turn.
        await lock_family_variant_writes(
            session,
            context.family_uuid,
            [SMALL_VARIANTS],
            samples=[sample.sample_uuid for sample in sample_contexts.values()],
        )
        if samples_scope:
            # Exactly the rows the rewrite at the end replaces, staged. The conflict check reads
            # their samples once the #CHROM line names the file's.
            upload_write.step("stage")
            stored_samples = await stage_family_small_variant_entries(
                context.assembly_name, context.family_uuid, source=resolved_format
            )
        existing_variants = (
            0
            if samples_scope
            else await count_family_small_variants(
                context.assembly_name,
                context.family_uuid,
                project_ids=context.project_ids,
                source=resolved_format,
            )
        )
        existing_haplotypes = (
            len(
                await get_track_presence_by_sample(
                    session,
                    context=context,
                    track_type="haplotype",
                    chromosomes=[str(value) for value in range(1, 23)] + ["X", "Y", "M"],
                )
            )
            if loads_haplotype_blocks
            else 0
        )
        replaces_stored = bool(existing_variants or existing_haplotypes)
        if replaces_stored and not overwrite:
            raise HTTPException(
                status_code=409,
                detail="Small variants or haplotype blocks already exist for this family",
            )

        metadata_json = _upload_metadata(resolved_format, file)
        # Haplotype blocks come only from the imputed glimpse2 genotypes.
        chromosome_sizes = (
            await _fetch_chromosome_sizes(session, context.assembly_id) if loads_haplotype_blocks else {}
        )
        bytes_total = _upload_size(file) if progress is not None else None
        concordance = ClinvarConcordance(context.assembly_name or "")

        def read_records(*, write: bool) -> Generator[_LoopStep, None, _SmallVariantFileRead]:
            """Read the whole file, record by record, and build each record as it is stored.
            With ``write``, store them a batch at a time and report the progress; without,
            store nothing: the check of a file before it replaces stored rows.

            Run by ``read_file`` in a worker thread, a step at a time: a step reads
            and parses lines until the event loop must await something, which it yields: a
            full batch to insert, or a progress report that is due. The file's read is
            returned at its end."""
            read = _SmallVariantFileRead(
                haplotype_blocks=(
                    HaplotypeBlockBuilder(
                        context=context,
                        sample_contexts=sample_contexts,
                        chromosome_sizes=chromosome_sizes,
                        metadata_json=metadata_json,
                    )
                    if loads_haplotype_blocks
                    else None
                )
            )
            haplotype_blocks = read.haplotype_blocks
            # The #CHROM line's sample-column count, and the one column read when the
            # upload reads a single column of the file (``sample_column``).
            header_column_count = 0
            selected_column: int | None = None
            records_read = 0
            last_reported = 0
            variant_batch: list[SmallVariantRecord] = []

            async def report_read_progress() -> None:
                nonlocal last_reported
                last_reported = records_read
                if progress is None or not write:
                    return
                await progress(
                    {
                        "processed": records_read,
                        "inserted": read.inserted - len(variant_batch),
                        "annotation_rows": vep_annotations.row_count if vep_annotations else 0,
                        **read_stats(bytes_read_on_disk(file.file), bytes_total),
                    }
                )

            async def flush_variant_batch() -> None:
                if not variant_batch:
                    return
                if write:
                    concordance.observe(variant_batch)
                    await insert_small_variant_records(
                        context.assembly_name or "",
                        context.family_uuid,
                        context.project_ids,
                        variant_batch,
                        annotation_version=annotation_version,
                        # A per-sample upload's rows are staged, numbered in file order.
                        staged_from=read.inserted - len(variant_batch) if samples_scope else None,
                    )
                variant_batch.clear()

            for line_number, line in enumerate(_iter_upload_text_lines(file, kind="VCF"), start=1):
                if line.startswith("##INFO"):
                    update_annotation_header_state(read.annotation_state, line.strip())
                elif (
                    line.startswith("##")
                    and not line.startswith(_PROVENANCE_SKIP_PREFIXES)
                    and len(read.provenance_header_lines) < _PROVENANCE_HEADER_CAP
                ):
                    read.provenance_header_lines.append(line.rstrip())
                if line.startswith("#CHROM"):
                    header = line.strip().split("\t")
                    header_columns = header[9:]
                    header_column_count = len(header_columns)
                    if sample_column is not None:
                        if sample_column not in header_columns:
                            raise HTTPException(
                                status_code=400,
                                detail=f"The VCF has no sample column '{visible(sample_column)}'",
                            )
                        selected_column = header_columns.index(sample_column)
                        header_columns = [sample_column]
                    # Rewrite each VCF sample column to its family sample id up front, so
                    # every downstream lookup (calls, haplotype state, parent roles) works
                    # in family-sample-id space and never has to know about the alias.
                    read.sample_names = [alias_map.get(name, name) for name in header_columns]
                    unique_names = list(dict.fromkeys(read.sample_names))
                    for name in unique_names:
                        if name not in sample_contexts:
                            raise HTTPException(status_code=400, detail=f"Sample '{visible(name)}' not found in family")
                        if haplotype_blocks is not None:
                            haplotype_blocks.add_sample(name)
                    if samples_scope:
                        read.replaced_call_ids = _sample_call_ids(
                            sample_contexts[name] for name in unique_names
                        )
                        if not overwrite and stored_samples & read.replaced_call_ids:
                            raise HTTPException(
                                status_code=409,
                                detail="Small variants already exist for this file's samples in this callset",
                            )
                    continue
                if not line or line.startswith("#"):
                    continue
                records_read += 1
                # Counted before any is left out, so a file whose records mostly are
                # (RefCall blocks, a NIPT father's noise) still reports as it goes.
                if progress is not None and records_read - last_reported >= SMALL_VARIANT_PROGRESS_INTERVAL:
                    yield report_read_progress
                fields = line.strip().split("\t")
                if len(fields) < 10:
                    continue
                if samples_scope and not read.sample_names:
                    # Without the #CHROM line the file names no sample whose calls it
                    # replaces.
                    raise HTTPException(
                        status_code=400, detail="The VCF has no #CHROM line naming its samples"
                    )

                chrom, pos, _vid, ref, alt, qual, filt, info_field, fmt = fields[:9]
                # Drop caller-declared non-variant records (DeepVariant RefCall/NoCall)
                # before any parsing work: they are half of a whole-genome long-read VCF
                # and carry nothing to review. A record is excluded only when every one
                # of its FILTER values is excluded, so a genuine variant that also picked
                # up an excluded flag is kept.
                if excluded_filters:
                    record_filters = record_filter_values(filt)
                    if record_filters and all(value in excluded_filters for value in record_filters):
                        read.skipped_filtered += 1
                        continue
                sample_fields = fields[9:]
                # A data row whose sample-column count doesn't match the #CHROM header is
                # malformed: a bare zip() would silently truncate to the shorter side and
                # attach genotype calls to the wrong samples. Skip it (counted) instead.
                if read.sample_names and len(sample_fields) != header_column_count:
                    read.skipped_malformed += 1
                    continue
                if selected_column is not None:
                    sample_fields = [sample_fields[selected_column]]
                chrom = normalize_chromosome(chrom)
                # A malformed POS can't position the variant. Skip the row (counted +
                # reported below) rather than aborting the whole ingest with a 500 and
                # leaving partially-flushed rows behind (mirrors the package-import path,
                # which coerces + skips unparseable records). So is a POS that is no whole
                # number the UInt32 position column holds: negative, beyond
                # 4,294,967,295, infinite.
                start = column_int(pos, UINT32)
                if start is None:
                    read.skipped_malformed += 1
                    continue
                end = start + len(ref) - 1

                calls: list[SmallVariantCall] = []
                calls_by_sample: dict[str, SmallVariantCall] = {}
                # A one-sample VCF's record is that call's own: its FILTER and caller
                # metrics go with the call (a Mutect2 tumour-only call's quality is TLOD; it
                # has no QUAL). One column read from a multi-sample file is not: its record
                # is every sample's.
                single_sample = header_column_count == 1
                for sample_name, sample_field in zip(read.sample_names, sample_fields):
                    fmt_vals = _parse_format(fmt, sample_field)
                    gt_val = fmt_vals.get("GT", "./.")
                    if not is_vcf_genotype(gt_val):
                        # A word such as HET, which only a malformed VCF holds: refused, not
                        # stored for each reader to read its own way.
                        raise HTTPException(
                            status_code=400,
                            detail=(
                                f"The VCF {scrub_log(file.filename or 'upload', max_len=120)}, line "
                                f"{line_number}: the genotype (GT) of {sample_name} "
                                f"{genotype_notation_refusal(gt_val)}"
                            ),
                        )
                    call = SmallVariantCall(
                        sample=sample_name,
                        gt=gt_val,
                        gq=_first_present_float(fmt_vals, "GQ"),
                        dp=_first_present_int(fmt_vals, "DP", "MED_DP", "MIN_DP"),
                        # DeepVariant writes the per-allele alt fraction as VAF, not AF.
                        # On chrM that fraction *is* the heteroplasmy level the mtDNA
                        # workspace reads out of calls.af, so it must not be dropped.
                        af=_parse_float_list(fmt_vals.get("AF") or fmt_vals.get("VAF")),
                        ad=_parse_int_list(fmt_vals.get("AD")),
                        ps=_first_present_int(fmt_vals, "PS"),
                        filters=record_filter_values(filt) if single_sample else [],
                        metrics=single_sample_call_metrics(info_field, qual) if single_sample else {},
                    )
                    calls.append(call)
                    calls_by_sample[sample_name] = call
                if record_filter is not None and not record_filter(chrom, start, end, calls):
                    # Before the annotation is parsed: a NIPT father's file drops over a
                    # million noise calls here, and their VEP annotation is most of a
                    # record's parsing.
                    read.skipped_by_filter += 1
                    continue
                info = _parse_info(info_field)
                variant_id = build_small_variant_id(chrom, start, ref, alt)
                annotations = (
                    vep_annotations.get(variant_id, chrom, start, ref, alt)
                    if vep_annotations
                    else None
                ) or extract_small_variant_annotations(info, read.annotation_state, ref=ref, alt=alt)
                if haplotype_blocks is not None:
                    haplotype_blocks.observe(
                        chrom=chrom,
                        start=start,
                        sample_names=read.sample_names,
                        calls=calls,
                        calls_by_sample=calls_by_sample,
                    )

                variant_batch.append(
                    SmallVariantRecord(
                        variant_key=None,
                        variant_id=variant_id,
                        chr=chrom,
                        start=start,
                        end=end,
                        ref=ref,
                        alt=alt,
                        source=resolved_format,
                        rsid=info.get("RS") or info.get("dbSNP") or None,
                        filters=[] if filt in {"", "."} else [filt],
                        gene_symbols=[],
                        annotations=annotations,
                        calls=calls,
                        qual=_parse_qual(qual),
                    )
                )
                read.inserted += 1
                if len(variant_batch) >= SMALL_VARIANT_UPLOAD_BATCH_SIZE:
                    yield flush_variant_batch

            if read.inserted == 0:
                detail = "No valid small-variant records found"
                if read.skipped_by_filter and not read.skipped_filtered:
                    detail = (
                        f"No small-variant records remained after the import's record filter "
                        f"({read.skipped_by_filter} record(s) left out)"
                    )
                if read.skipped_filtered:
                    detail = (
                        f"No small-variant records remained after excluding FILTER "
                        f"{sorted(excluded_filters)} ({read.skipped_filtered} record(s) dropped)"
                    )
                raise HTTPException(status_code=400, detail=detail)

            yield flush_variant_batch
            return read

        async def read_file(*, write: bool) -> _SmallVariantFileRead:
            # Read and parsed in a worker thread, a batch at a time, while the event loop
            # serves other requests and awaits each insert.
            return await _read_off_the_event_loop(read_records(write=write))

        async def check_file() -> None:
            """The whole file read as the write reads it, the haplotype blocks made as the
            write makes them, and nothing stored or kept."""
            checked = await read_file(write=False)
            if checked.haplotype_blocks is not None:
                checked.haplotype_blocks.finish()

        if replaces_stored and check_before_replacing:
            # A file the upload refuses, or cannot read, is refused here, before the
            # delete below: the stored rows stay as they were.
            await check_file()
        if record_upload:
            # Before the first ClickHouse write, committed whatever becomes of this
            # transaction: a process that stops after it leaves the family marked for the
            # callset. An upload that cannot mark the family writes nothing.
            upload_write.mark = await mark_family_upload(
                family_uuid=context.family_uuid,
                items=[small_variant_upload_scope(resolved_format)],
            )
        if replaces_stored:
            # A failure from here on leaves the family without the rows it replaces.
            upload_write.step("replace")
            await delete_family_small_variants(
                context.assembly_name, context.family_uuid, source=resolved_format
            )
            if loads_haplotype_blocks:
                await _delete_family_haplotype_blocks(
                    session,
                    assembly_name=context.assembly_name,
                    family_uuid=context.family_uuid,
                )

        # Past the conflict gate and the check of the file: from here a failure may have
        # flushed rows, so a whole-family upload's clean-up deletes its callset. A per-sample
        # upload writes the callset's rows only at its end, in a rewrite that puts them back
        # itself when it fails; cleaning the source would delete every other sample's calls.
        upload_write.step("write")
        if not samples_scope:
            # Its insert batches are one write, which the summary refresh below ends.
            await begin_family_small_variant_write(context.assembly_name, context.family_uuid)
        read = await read_file(write=True)
        if samples_scope:
            # The rewrite also rebuilds the family summaries, and drops what was staged.
            upload_write.step("rewrite")
            await _rewrite_with_sample_calls(
                context,
                source=resolved_format,
                replaced=read.replaced_call_ids,
                held=stored_samples | set(read.sample_names),
            )
        else:
            await refresh_family_small_variant_summaries(
                context.assembly_name,
                context.family_uuid,
            )

        haplotype_rows = read.haplotype_blocks.finish() if read.haplotype_blocks is not None else []

        await _insert_haplotype_rows(
            session,
            assembly_name=context.assembly_name,
            rows=haplotype_rows,
            sample_contexts=sample_contexts,
            filename=file.filename or "",
            metadata_json=metadata_json,
            basis=read.haplotype_blocks.basis() if read.haplotype_blocks is not None else None,
        )
        phase_corrections = (
            read.haplotype_blocks.phase_corrections if read.haplotype_blocks is not None else []
        )
        if loads_haplotype_blocks:
            # Replaced with the blocks, so no view swaps a parent's alleles where another
            # callset's phase switched.
            await record_haplotype_phase_corrections(
                session, family_uuid=context.family_uuid, corrections=phase_corrections
            )
        if record_upload:
            # What the upload brought, recorded for the family in the transaction
            # that commits it, once its rows are written: the family row is not held for the
            # whole file, and a record that cannot be written fails the upload, whose rows the
            # clean-up below removes. A per-sample upload brought its file's samples' calls.
            dataset, scope = small_variant_upload_scope(resolved_format)
            if samples_scope:
                scope = {**scope, "samples": sorted(set(read.sample_names))}
            await record_family_upload(
                session,
                family_uuid=context.family_uuid,
                dataset=dataset,
                scope=scope,
                overwrite=overwrite,
                mark=upload_write.mark,
            )
        # Capture annotation/tool provenance from the VCF header into the family's
        # annotation manifest (best-effort; never fails the upload). Joins this
        # transaction so provenance commits iff the variants do.
        from .annotation_manifest_service import merge_vcf_header_provenance

        annotation_provenance = extract_header_provenance(
            read.provenance_header_lines,
            modality="snv",
            clinvar_file_annotated=clinvar_file_annotated(read.annotation_state),
            clinvar_file_name=read.annotation_state.clinvar_file_name,
        ).as_modules()
        if vep_annotations is not None and vep_annotations.provenance_modules:
            # The VCF header carries the caller; a separate VEP TSV carries the
            # annotation-database releases (VEP/gnomAD/ClinVar/…). Combine both.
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
        # The file's own alleles on both sides: a per-sample upload's, its samples' alone.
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
            "excluded_filters": sorted(excluded_filters),
            "haplotypes_inserted": len(haplotype_rows),
            "haplotype_phase_corrections": len(phase_corrections),
            "source_format": resolved_format,
            "annotation_rows": vep_annotations.row_count if vep_annotations else 0,
            "annotation_source": "vep_tsv" if vep_annotations else None,
            "annotation_version": annotation_version,
            "annotation_provenance": annotation_provenance,
            CONCORDANCE_KEY: clinvar_concordance,
            "insert_batch_size": SMALL_VARIANT_UPLOAD_BATCH_SIZE,
        }
        if progress is not None:
            await progress(result)
        return result
    except Exception:
        # What the upload wrote is undone as far as its phase says; the original error is
        # raised unchanged.
        if upload_write is not None:
            await upload_write.undo(session)
        raise
    finally:
        # The lookup parsed from ``annotation_file`` is this upload's; a caller's is not.
        if annotation_file is not None and vep_annotations is not None:
            vep_annotations.close()
