from __future__ import annotations

import asyncio
import bisect
from contextlib import suppress
from dataclasses import dataclass, field, replace
from enum import Enum
from datetime import datetime, timezone
import gzip
import io
import itertools
import json
import logging
from typing import Any, Awaitable, Callable, Collection, Final, Generator, Iterable, Iterator, Literal, Sequence, TypeVar, cast
import zlib

from fastapi import HTTPException, UploadFile
from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import describe_error, error_text, scrub_log
from .annotation_table_parser import VepAnnotationLookup, _parse_vep_tsv_annotation_lines
from .bed_service import get_track_presence_by_sample
from .clickhouse_column_bounds import UINT32, column_float32, column_int
from .bounded_download import TruncatedBgzfError, require_bgzf_file_end
from .upload_safety import decode_upload_text
from .clickhouse_variant_records import (
    SmallVariantCall,
    SmallVariantRecord,
    StoredStructuralVariantRow,
    StructuralVariantCall,
    StructuralVariantRecord,
)
from .clickhouse_variant_ids import build_small_variant_id, build_structural_variant_id, event_discriminators
from .clickhouse_variant_rows import _normalized_project_ids
from .clinvar_concordance import CONCORDANCE_KEY, ClinvarConcordance
from .clickhouse_variant_storage import (
    SmallVariantsNotRestored,
    StructuralVariantsNotRestored,
    begin_family_small_variant_write,
    count_family_small_variants,
    delete_family_small_variants,
    drop_staged_family_small_variant_entries,
    fetch_family_structural_variant_rows,
    insert_small_variant_records,
    refresh_family_small_variant_summaries,
    rewrite_family_structural_variants,
)
from .clickhouse_interval_tracks import (
    delete_interval_track_sources,
    delete_interval_tracks,
    insert_interval_track_rows,
    upsert_interval_track_source,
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
    VcfSampleColumnError,
    known_vcf_sample_ids,
    per_sample_vcf_column,
)
from .family_package_marks import (
    FamilyWriteMark,
    end_family_write_mark,
    mark_family_upload,
    record_family_upload,
    record_family_upload_failure,
    small_variant_upload_scope,
    structural_variant_upload_scope,
)
from .family_variant_write_lock import (
    SMALL_VARIANTS,
    STRUCTURAL_VARIANTS,
    lock_family_variant_writes,
)
from .genotypes import genotype_notation_refusal, is_vcf_genotype
from .haplotype_block_builder import HaplotypeBlockBuilder
from .haplotype_phase_correction import FAMILY_METADATA_KEY as PHASE_CORRECTIONS_KEY, PhaseCorrection
from .import_progress import bytes_read_on_disk, read_stats
from .structural_variant_ingest import (
    ParsedStructuralVariant,
    SkippedRecords,
    StructuralVariantRecordFormat,
    iter_structural_variant_records,
    sv_event,
)
from .variant_annotation_parser import (
    AnnotationHeaderState,
    clinvar_file_annotated,
    extract_small_variant_annotations,
    update_annotation_header_state,
)
from .clickhouse_variant_queries import NIPT_SMALL_VARIANT_SOURCE as _NIPT_SOURCE
from .small_variant_callsets import (
    AMBIGUOUS_CALLER_MESSAGE,
    UNNAMED_CALLER_MESSAGE,
    caller_from_vcf_header,
    header_shows_imputation,
    is_callset_name,
)
from .vcf_call_metrics import record_filter_values, single_sample_call_metrics
# Under the names this module's readers, per_sample_small_variants and the tests use.
from .vcf_fields import field_float, field_int, parse_format as _parse_format, parse_info as _parse_info
from .vcf_header_provenance import (
    extract_header_provenance,
    extract_info_description_provenance,
    merge_module_maps,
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
SmallVariantUploadFormat = str
ResolvedSmallVariantFormat = str
# Decides whether a parsed record is stored: (chromosome, start, end of REF, the record's
# calls).
SmallVariantRecordFilter = Callable[[str, int, int, Sequence[SmallVariantCall]], bool]
StructuralVariantFormat = Literal["auto", "manual", "sniffles", "spectre"]
# The ClickHouse ``source`` label each per-sample SV upload format is stored under. The
# upload's "already exists" check, its merge and its delete all match this label exactly,
# so one upload reads and rewrites only its own callset's rows and never the package
# imports' ("needlr", "hificnv") or another upload format's.
STRUCTURAL_VARIANT_SOURCE_LABELS: dict[str, str] = {
    "manual": "manual_upload",
    "sniffles": "sniffles",
    "spectre": "spectre",
}
# How a refusal names an uploaded SV VCF whose sample columns do not hold the sample, and
# what it asks of the admin (the TRGT upload's words).
_STRUCTURAL_VARIANT_VCF_LABELS: dict[str, str] = {
    "sniffles": "Sniffles VCF",
    "spectre": "Spectre VCF",
}
_SV_UPLOAD_COLUMN_REMEDY = "Upload this sample's own file."
SMALL_VARIANT_UPLOAD_BATCH_SIZE = 10_000
SMALL_VARIANT_PROGRESS_INTERVAL = 10_000
# Upper bound on a single streamed upload line. Real VCF lines are KB-scale even with
# thousands of samples; this only trips on a pathological un-newlined / bomb line.
MAX_UPLOAD_LINE_BYTES = 16 * 1024 * 1024

logger = logging.getLogger(__name__)


def _upload_metadata(source: str, file: UploadFile) -> str:
    return json.dumps(
        {
            "source": source,
            "filename": file.filename,
            "uploaded_from": "web",
            "uploaded_at": datetime.now(timezone.utc).isoformat(),
        }
    )


def _iter_bounded_lines(handle, *, kind: str):
    # `for line in handle` buffers a whole line before yielding, so a VCF with no
    # newlines (or a gzip that inflates to one enormous line) could exhaust memory
    # even though the file streams. readline(cap+1) stops at the cap: a chunk that
    # reaches the cap without a trailing newline is a too-long line and is rejected.
    while True:
        line = handle.readline(MAX_UPLOAD_LINE_BYTES + 1)
        if not line:
            break
        if len(line) > MAX_UPLOAD_LINE_BYTES and not line.endswith("\n"):
            raise HTTPException(
                status_code=413,
                detail=f"{kind} file contains a line exceeding the maximum allowed length",
            )
        yield line


def _upload_size(file: UploadFile) -> int | None:
    """The upload's size in bytes, told before it is read: of a gzip file, the compressed
    bytes. None when the file cannot seek."""
    raw = file.file
    try:
        size = raw.seek(0, io.SEEK_END)
        raw.seek(0)
    except (AttributeError, OSError, ValueError):
        return None
    return int(size)


def _refuse_bgzf_without_its_end(file: UploadFile, *, kind: str) -> None:
    """400 for an upload that is a BGZF file without BGZF's end-of-file block: cut short,
    perhaps exactly where one of its blocks ends, which gzip reads as a whole file, the
    records after the cut gone without a word. Read from the file's first header
    and last bytes, so before any of its records. A file that cannot seek is left to its
    read, which refuses it."""
    try:
        require_bgzf_file_end(file.file, label=f"{kind} file")
    except TruncatedBgzfError as exc:
        raise HTTPException(status_code=400, detail=error_text(exc)) from exc
    except (AttributeError, OSError):
        return


def _iter_upload_text_lines(file: UploadFile, *, kind: str):
    raw = file.file
    try:
        raw.seek(0)
    except (AttributeError, OSError):
        raise HTTPException(status_code=400, detail=f"{kind} file is not seekable") from None

    magic = raw.read(2)
    raw.seek(0)
    is_gzip = magic == b"\x1f\x8b" or (file.filename or "").endswith(".gz")
    if is_gzip:
        _refuse_bgzf_without_its_end(file, kind=kind)
    try:
        if is_gzip:
            with gzip.open(raw, mode="rt", encoding="utf-8", errors="replace") as handle:
                yield from _iter_bounded_lines(handle, kind=kind)
        else:
            wrapper = io.TextIOWrapper(raw, encoding="utf-8", errors="replace")
            try:
                yield from _iter_bounded_lines(wrapper, kind=kind)
            finally:
                wrapper.detach()
    # A gzip file cut short (an interrupted copy) ends in EOFError, and a damaged one can end
    # in a zlib error; neither is an OSError, and each is the file's fault, as a bad header
    # or checksum is.
    except (OSError, EOFError, zlib.error) as exc:
        raise HTTPException(status_code=400, detail=f"{kind} file must be plain text or gzipped") from exc


def _parse_vep_tsv_annotation_upload(file: UploadFile) -> VepAnnotationLookup:
    return _parse_vep_tsv_annotation_lines(
        _iter_upload_text_lines(file, kind="VEP TSV annotation"),
    )


def _parse_float_list(value: str | None) -> list[float]:
    """A call's allele fractions, one per alternate allele (FORMAT AF or VAF): all of them, or
    none when one is missing or no finite number. Leaving that one out would move each later
    allele's fraction onto the allele before it; without them the call's fraction
    comes from its allele depths, where it has them. Never an error: a bad value does not
    fail the ingest."""
    if value in (None, ".", ""):
        return []
    parsed = [field_float(item) for item in value.split(",")]
    return [] if None in parsed else parsed


def _parse_int_list(value: str | None) -> list[int]:
    # Tolerant of malformed entries: a missing/bad token maps to 0 so positional AD
    # alignment is preserved without raising.
    if value in (None, ".", ""):
        return []
    parsed: list[int] = []
    for item in value.split(","):
        if not item:
            continue
        parsed.append(field_int(item) or 0)
    return parsed


def _parse_qual(value: str | None) -> float | None:
    """Parse the site-level VCF QUAL column (a float, or '.'/'' when missing); None, as
    missing, for a QUAL that is no finite number (``inf``, ``nan``), as the other loaders
    read one, or that no Float32 column holds."""
    if value in (None, ".", ""):
        return None
    return column_float32(value)


def _format_has_phased_gt(format_keys: list[str], sample_fields: list[str]) -> bool:
    try:
        gt_index = format_keys.index("GT")
    except ValueError:
        return False
    for sample_field in sample_fields:
        values = sample_field.split(":")
        if gt_index < len(values) and "|" in values[gt_index]:
            return True
    return False


def _has_phasing_source_hint(header_lines: list[str], filename: str | None = None) -> bool:
    header_preview = "\n".join(header_lines).lower()
    file_name = (filename or "").lower()
    return any(
        marker in header_preview or marker in file_name
        for marker in ("glimpse", "shapeit", "phased")
    )


def _detect_small_variant_format_from_upload(
    file: UploadFile,
    format_hint: SmallVariantUploadFormat,
) -> ResolvedSmallVariantFormat:
    """The callset the upload's rows are stored as: ``format_hint`` as named, else
    (``auto``) the caller the VCF header names (``caller_from_vcf_header``), else imputed
    genotypes (``glimpse2``) when the first record carries genotype posteriors, or phased
    genotypes in a file whose header or name says it was phased. A file that is neither, or a
    caller's header over imputed or statistically phased genotypes, is refused
    (``UnnamedCallerHTTPError``, a 400): its callset is named, never guessed."""
    if format_hint != "auto":
        if not is_callset_name(format_hint):
            raise HTTPException(status_code=400, detail="A callset is named in lower-case letters, digits and underscores")
        return format_hint
    header_lines: list[str] = []
    for line in _iter_upload_text_lines(file, kind="VCF"):
        if not line:
            continue
        if line.startswith("#"):
            header_lines.append(line.rstrip("\n\r"))
            continue
        parts = line.rstrip("\n\r").split("\t")
        if len(parts) < 9:
            break
        caller = caller_from_vcf_header(header_lines)
        fmt = parts[8].split(":")
        if caller is not None:
            # A caller's header over imputed or statistically phased genotypes is refused, as
            # Discover refuses it (family_package_discovery._direct_caller): stored as either,
            # imputed genotypes would read as calls, or calls as imputed.
            if "GP" in fmt or header_shows_imputation(header_lines):
                raise UnnamedCallerHTTPError(AMBIGUOUS_CALLER_MESSAGE)
            return caller
        if "GP" in fmt or (
            _has_phasing_source_hint(header_lines, file.filename)
            and _format_has_phased_gt(fmt, parts[9:])
        ):
            return "glimpse2"
        raise UnnamedCallerHTTPError()
    raise HTTPException(status_code=400, detail="No valid VCF records found")


class UnnamedCallerHTTPError(HTTPException):
    """A small-variant VCF whose callset neither the request nor its header names
    unambiguously: refused (400) with ``UNNAMED_CALLER_MESSAGE``, or with ``detail``."""

    def __init__(self, detail: str = UNNAMED_CALLER_MESSAGE) -> None:
        super().__init__(status_code=400, detail=detail)


def _text_lines(text: str) -> Iterator[str]:
    """The lines of ``text`` one at a time, without their line ends, as ``str.splitlines``
    gives them for ``\\n``, ``\\r\\n`` and ``\\r``, but without building the whole list."""
    for line in io.StringIO(text, newline=None):
        yield line.rstrip("\n")


def _detect_structural_variant_format(
    text: str,
    filename: str | None,
    format_hint: StructuralVariantFormat,
) -> StructuralVariantRecordFormat:
    if format_hint != "auto":
        # The router passes the query value through unchecked, and the label it maps to
        # scopes this upload's read and delete: accept the upload's own formats only.
        if format_hint not in STRUCTURAL_VARIANT_SOURCE_LABELS:
            raise HTTPException(
                status_code=400,
                detail="Unsupported structural-variant source_format; use auto, manual, sniffles or spectre",
            )
        return format_hint
    file_name = (filename or "").lower()
    if file_name.endswith(".tsv") or file_name.endswith(".txt"):
        return "manual"

    header_preview = "\n".join(line.lower() for line in itertools.islice(_text_lines(text), 20))
    if "spectre" in file_name or "##source=spectre" in header_preview:
        return "spectre"
    if "sniffles" in file_name or "##source=sniffles" in header_preview:
        return "sniffles"

    for line in _text_lines(text):
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 8:
            return "manual"
        pos = parts[1]
        info = _parse_info(parts[7])
        end_val = info.get("END", "")
        if ":" in pos or ":" in end_val:
            return "spectre"
        return "sniffles"
    raise HTTPException(status_code=400, detail="No valid structural variant records found")


def _first_present_int(mapping: dict[str, str], *keys: str) -> int | None:
    """The first of ``keys`` whose value is a number, as an int; a value that is not one
    (``abc``, ``inf``, ``nan``) is passed over as a missing one is."""
    for key in keys:
        value = mapping.get(key)
        if value in (None, "", "."):
            continue
        try:
            return int(float(value))
        except (ValueError, OverflowError):
            continue
    return None


def _first_present_float(mapping: dict[str, str], *keys: str) -> float | None:
    """The first of ``keys`` whose value is a finite number; a value that is not one
    (``abc``, ``inf``, ``nan``) is passed over as a missing one is."""
    for key in keys:
        number = field_float(mapping.get(key))
        if number is not None:
            return number
    return None


async def _delete_family_haplotype_blocks(
    session: AsyncSession,
    *,
    assembly_name: str,
    family_uuid: str,
) -> None:
    """Delete the family's haplotype blocks this loader made (source ``glimpse2``): their
    rows and Postgres's record of them. A track loader deletes only its own source's track."""
    await delete_interval_tracks(
        assembly_name,
        family_uuid=family_uuid,
        track_type="haplotype",
        source="glimpse2",
    )
    await delete_interval_track_sources(
        session,
        family_uuid=family_uuid,
        track_type="haplotype",
        source="glimpse2",
    )


async def _fetch_chromosome_sizes(
    session: AsyncSession,
    assembly_id: str | None,
) -> dict[str, int]:
    if not assembly_id:
        return {}
    result = await session.execute(
        text(
            """
            SELECT chr, size
            FROM chromosomes
            WHERE assembly_id = CAST(:assembly_id AS uuid)
            """
        ),
        {"assembly_id": assembly_id},
    )
    return {
        normalize_chromosome(str(row["chr"])): int(row["size"])
        for row in result.mappings().all()
        if row["chr"] is not None and row["size"] is not None
    }


async def record_haplotype_phase_corrections(
    session: AsyncSession,
    *,
    family_uuid: str,
    corrections: Sequence[PhaseCorrection],
) -> None:
    """Keep on the family the parents' phase switches its haplotype blocks undid
    (``families.metadata.haplotype_phase_corrections``), replacing an earlier upload's:
    the lineage and marker views swap those parents' alleles there."""
    await session.execute(
        text(
            """
            UPDATE families
            SET metadata = jsonb_set(
                metadata,
                CAST(:path AS text[]),
                CAST(:corrections AS jsonb),
                true
            )
            WHERE id = CAST(:family_uuid AS uuid)
            """
        ),
        {
            "family_uuid": family_uuid,
            "path": [PHASE_CORRECTIONS_KEY],
            "corrections": json.dumps([correction.as_metadata() for correction in corrections]),
        },
    )


async def _insert_haplotype_rows(
    session: AsyncSession,
    *,
    assembly_name: str,
    rows: list[dict[str, Any]],
    sample_contexts: dict[str, SampleMetadataContext],
    filename: str,
    metadata_json: str,
    basis: dict[str, Any] | None = None,
) -> None:
    if not rows:
        return
    await insert_interval_track_rows(assembly_name, rows)
    sample_context_by_uuid = {
        sample_context.sample_uuid: sample_context
        for sample_context in sample_contexts.values()
    }
    counts_by_sample: dict[str, int] = {}
    for row in rows:
        sample_uuid = str(row["sample_id"])
        counts_by_sample[sample_uuid] = counts_by_sample.get(sample_uuid, 0) + 1
    metadata = json.loads(metadata_json)
    if basis is not None:
        # The pedigree the blocks were built for, which the PGT analysis compares with the
        # current one before it calls an embryo from them.
        metadata = {**metadata, "pedigree_basis": basis}
    for sample_uuid, row_count in counts_by_sample.items():
        sample_context = sample_context_by_uuid.get(sample_uuid)
        if sample_context is None:
            continue
        await upsert_interval_track_source(
            session,
            sample_context=sample_context,
            track_type="haplotype",
            source="glimpse2",
            filename=filename,
            row_count=row_count,
            metadata=metadata,
        )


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


# What a file reader run off the event loop yields: the insert or progress report the event
# loop awaits before the reader reads on.
_LoopStep = Callable[[], Awaitable[None]]
_ReadT = TypeVar("_ReadT")
_StepT = TypeVar("_StepT")


async def _read_off_the_event_loop(steps: Generator[_LoopStep, None, _ReadT]) -> _ReadT:
    """Run a file reader (``steps``) in a worker thread, a step at a time, and return what it
    returns.

    Parsing a VCF's lines is CPU work that would hold the event loop, and with it every other
    request, for as long as the file is read. Each step reads and parses lines in a
    worker thread until the reader yields what the event loop must await -- a batch to
    insert, a progress report -- which is awaited here before the next step. The reader
    holds at most one batch, reads nothing ahead of the insert, and its records, inserts and
    progress reports are those it made when it read on the event loop, in the same order."""
    try:
        while True:
            done, step, value = await _in_worker_thread(_advance, steps)
            # _advance gives what the reader returned once it has ended, else its next step.
            if done:
                return cast(_ReadT, value)
            await cast(_LoopStep, step)()
    finally:
        # An insert that failed leaves the reader waiting at its batch: its file is let go
        # now. No step runs in the thread by then (_in_worker_thread waits for it).
        steps.close()


def _advance(steps: Generator[_StepT, None, _ReadT]) -> tuple[bool, _StepT | None, _ReadT | None]:
    """The reader's next step, or, when it has ended, what it returned. Its StopIteration
    cannot be raised through the event loop's future."""
    try:
        return False, next(steps), None
    except StopIteration as stop:
        return True, None, stop.value


async def _in_worker_thread(function: Callable[..., _StepT], *args: Any) -> _StepT:
    """``function(*args)`` in a worker thread, as ``asyncio.to_thread`` runs it. Cancelled
    meanwhile, it waits for the thread before it raises: a thread cannot be stopped, and the
    upload's way out (its clean-up, the caller closing the file the thread reads) must not
    run beside it."""
    work = asyncio.ensure_future(asyncio.to_thread(function, *args))
    try:
        return await asyncio.shield(work)
    except asyncio.CancelledError:
        while not work.done():
            with suppress(asyncio.CancelledError):
                await asyncio.wait({work})
        if not work.cancelled():
            work.exception()  # retrieved: the cancellation is what is raised
        raise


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
    paternal file's low-level noise (see ``family_package_datasets``).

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


async def _fetch_genes_for_chroms(
    session: AsyncSession,
    *,
    assembly_id: str | None,
    chroms: list[str],
) -> dict[str, list[tuple[int, int, str]]]:
    """Load (start, end, hgnc_symbol) for every gene on the given (normalized)
    chromosomes, grouped by chromosome, for in-memory interval overlap. One query
    replaces the previous per-structural-variant-record range query."""
    genes_by_chrom: dict[str, list[tuple[int, int, str]]] = {}
    if not assembly_id or not chroms:
        return genes_by_chrom
    stmt = text(
        """
        SELECT chr, start, "end", hgnc_symbol
        FROM genes
        WHERE assembly_id = CAST(:assembly_id AS uuid)
          AND chr IN :chroms
          AND hgnc_symbol IS NOT NULL
        """
    ).bindparams(bindparam("chroms", expanding=True))
    result = await session.execute(
        stmt,
        {"assembly_id": assembly_id, "chroms": chroms},
    )
    for chr_value, start, end, symbol in result.all():
        if not symbol:
            continue
        genes_by_chrom.setdefault(str(chr_value), []).append((int(start), int(end), str(symbol)))
    return genes_by_chrom


class _GeneIndex:
    """One chromosome's genes sorted by start, for the overlap lookup of a window without a
    scan of every gene. A gene overlaps ``[start, end)`` when it starts before ``end`` and
    ends after ``start``: bisect bounds the first by the sorted starts, and the longest gene
    bounds how far back one can start and still reach ``start``."""

    def __init__(self, genes: Iterable[tuple[int, int, str]]) -> None:
        self._genes = sorted(genes)
        self._starts = [gene[0] for gene in self._genes]
        self._longest = max((gene_end - gene_start for gene_start, gene_end, _ in self._genes), default=0)

    def symbols_overlapping(self, start: int, end: int) -> list[str]:
        low = bisect.bisect_right(self._starts, start - self._longest)
        high = bisect.bisect_left(self._starts, end)
        return sorted(
            {
                symbol
                for gene_start, gene_end, symbol in self._genes[low:high]
                if gene_start < end and gene_end > start
            }
        )


def _gene_symbols_for_window(
    genes_by_chrom: dict[str, list[tuple[int, int, str]]],
    *,
    chrom: str,
    start: int,
    end: int,
) -> list[str]:
    """Distinct, sorted gene symbols overlapping [start, end) on ``chrom`` —
    the in-memory equivalent of the range query ``start < window_end AND end > window_start``.
    A scan of every gene: the reference ``_GeneIndex.symbols_overlapping`` must agree with.
    """
    return sorted(
        {
            symbol
            for gene_start, gene_end, symbol in genes_by_chrom.get(chrom, ())
            if gene_start < end and gene_end > start
        }
    )


def _structural_record_call(
    sample_id: str,
    record: ParsedStructuralVariant,
) -> StructuralVariantCall:
    """The uploaded sample's call of ``record``, with its copy number (FORMAT/CN): without it
    a CNV would name no direction, count as a possible deletion in the second-hit badge and
    rank as a loss whatever it called."""
    return StructuralVariantCall(
        sample=sample_id,
        gt=str(record.gt or "./."),
        qual=record.qual,
        read_support=_first_present_int(record.info, "SUPPORT", "RE", "READS"),
        filter=None if record.filter in (None, "", ".") else str(record.filter),
        phase_set=record.phase_set,
        copy_number=record.copy_number,
    )


def _with_uploaded_calls(
    record: StructuralVariantRecord, uploaded: StructuralVariantRecord
) -> StructuralVariantRecord:
    """``record`` with the uploaded sample's calls added. Its own fields are kept, the
    filters and genes are joined, and the calls are sorted by sample."""
    return replace(
        record,
        filters=list(dict.fromkeys([*record.filters, *uploaded.filters])),
        gene_symbols=list(dict.fromkeys([*record.gene_symbols, *uploaded.gene_symbols])),
        calls=sorted([*record.calls, *uploaded.calls], key=lambda item: item.sample),
    )


def _rows_with_uploaded_calls(
    stored_rows: Sequence[StoredStructuralVariantRow],
    other_calls_by_row: Sequence[list[StructuralVariantCall]],
    uploaded: dict[str, StructuralVariantRecord],
    *,
    project_ids: Sequence[str],
) -> list[StoredStructuralVariantRow]:
    """The source's rows after a per-sample upload.

    Each stored row keeps its project and the other samples' calls as stored, and takes the
    uploaded calls for its SV; a row with no other call is replaced by the uploaded record,
    or dropped when the upload does not have that SV. An uploaded SV gets a row in each of
    the family's projects that has none, with the stored record's fields when another
    project holds it.
    """
    rows: list[StoredStructuralVariantRow] = []
    covered: set[tuple[str, str]] = set()
    templates: dict[str, StructuralVariantRecord] = {}
    for row, other_calls in zip(stored_rows, other_calls_by_row):
        variant_id = row.record.variant_id
        new = uploaded.get(variant_id)
        if other_calls:
            record = replace(row.record, calls=other_calls)
            templates.setdefault(variant_id, record)
            if new is not None:
                record = _with_uploaded_calls(record, new)
        elif new is not None:
            record = replace(new, variant_key=row.record.variant_key)
        else:
            continue
        if new is not None:
            covered.add((row.project_id, variant_id))
        rows.append(replace(row, record=record))
    for project_id in project_ids:
        for variant_id, new in uploaded.items():
            if (project_id, variant_id) in covered:
                continue
            template = templates.get(variant_id)
            record = new if template is None else _with_uploaded_calls(replace(template, calls=[]), new)
            rows.append(StoredStructuralVariantRow(project_id=project_id, record=record))
    return rows


def _structural_variant_upload_items(
    record_format: StructuralVariantRecordFormat,
    rows: Sequence[StoredStructuralVariantRow],
) -> list[tuple[str, dict[str, Any]]]:
    """What a structural-variant upload's rewrite may leave partly written or missing if it
    stops, or fails without putting the stored rows back: the caller's calls of each sample
    the rewritten rows hold, the upload's own sample among them, each as an upload of that
    sample's file from that caller records it (``structural_variant_upload_scope``)."""
    samples = {call.sample for row in rows for call in row.record.calls if call.sample}
    return [structural_variant_upload_scope(record_format, sample) for sample in sorted(samples)]


def _structural_variant_header_provenance(text_value: str) -> dict[str, dict[str, Any]]:
    """The tool and database versions a structural-variant VCF's meta-header names: the
    caller (``##source=Sniffles2_2.2``, ``##source=Spectre``), ``##reference``, and the
    database releases in the ``##INFO`` descriptions, as the NeedlR package import reads
    them. A manual TSV has no meta-header and yields nothing."""
    header_lines = list(itertools.takewhile(lambda line: line.startswith("##"), io.StringIO(text_value)))
    return merge_module_maps(
        extract_header_provenance(header_lines, modality="sv").as_modules(),
        extract_info_description_provenance(header_lines),
    )


def _structural_variant_vcf_columns(text_value: str, *, label: str) -> list[str]:
    """The sample columns an uploaded SV VCF's ``#CHROM`` line names. The line must come
    once, before every record the reader reads (a line of ten fields or more), so that it
    describes them all. A file without it, with a record before it or with a second one is
    refused (400): whose calls the file holds cannot be checked."""
    columns: list[str] | None = None
    record_before_header = False
    for line in _text_lines(text_value):
        if line.startswith("#CHROM"):
            if columns is not None:
                raise HTTPException(status_code=400, detail=f"{label} has more than one #CHROM line")
            columns = line.strip().split("\t")[9:]
        elif columns is None and not line.startswith("#") and len(line.strip().split("\t")) >= 10:
            record_before_header = True
    if columns is None:
        raise HTTPException(status_code=400, detail=f"{label} has no #CHROM line")
    if record_before_header:
        raise HTTPException(status_code=400, detail=f"{label} has a record before its #CHROM line")
    return columns


async def _structural_variant_sample_column(
    session: AsyncSession,
    *,
    text_value: str,
    record_format: StructuralVariantRecordFormat,
    sample_context: SampleMetadataContext,
) -> int:
    """The ``#CHROM`` column of an uploaded Sniffles or Spectre VCF that holds the sample's
    calls, by the rule of the TRGT upload and a package's per-sample files
    (``per_sample_vcf_column``): the column named after the sample, at any position; a lone
    column that names no known sample. A file whose columns name other samples and none
    this one -- another member's, or a joint VCF without it -- or two columns for it, is
    refused (400). A manual TSV has no sample column: each row is the sample's call."""
    if record_format == "manual":
        return 0
    label = _STRUCTURAL_VARIANT_VCF_LABELS[record_format]
    columns = _structural_variant_vcf_columns(text_value, label=label)
    try:
        return per_sample_vcf_column(
            columns,
            target_sample_id=sample_context.sample_id,
            known_sample_ids=await known_vcf_sample_ids(
                session,
                family_uuid=sample_context.family_uuid,
                header_samples=columns,
            ),
            label=label,
            remedy=_SV_UPLOAD_COLUMN_REMEDY,
        )
    except VcfSampleColumnError as exc:
        raise HTTPException(status_code=400, detail=error_text(exc)) from exc


async def upload_structural_variant_file(
    session: AsyncSession,
    *,
    family_context: FamilyMetadataContext,
    sample_context: SampleMetadataContext,
    file: UploadFile,
    overwrite: bool,
    format_hint: StructuralVariantFormat,
    record_upload: bool = False,
) -> dict[str, Any]:
    """Store one sample's SV calls from one caller's file, replacing (with ``overwrite``)
    that sample's calls from that source only. A Sniffles or Spectre VCF is read from the
    sample's own column (``_structural_variant_sample_column``).

    ``record_upload`` is for the single-file upload: what it brought is recorded for the
    family, and with ``overwrite`` struck off a whole-family entry, in the transaction that
    commits its records (``record_family_upload``).

    The upload rewrites the source's rows of every sample: it deletes them, then writes
    them back with this sample's calls changed. A rewrite that fails after its delete puts
    the stored rows back (``rewrite_family_structural_variants``). A single-file
    upload also marks the family before it, for the source's calls of every sample the rows
    hold (``mark_family_upload``): a process that stops in the rewrite, or a rewrite that
    could not put the rows back, leaves the family marked, which gates its sign-out until
    each sample's calls have been uploaded again with ``overwrite``. The upload's commit
    removes the mark, and so does a failure that changed nothing of the family's SVs."""
    if not family_context.assembly_name:
        raise HTTPException(
            status_code=400,
            detail="Could not resolve a single assembly for this family",
        )

    text_value = await decode_upload_text(file, kind="Structural variant")
    resolved_format = _detect_structural_variant_format(text_value, file.filename, format_hint)
    source_label = STRUCTURAL_VARIANT_SOURCE_LABELS[resolved_format]
    # The file's column for this sample, chosen before anything is read or written: a joint
    # VCF, or another member's file, must never be stored as this sample's calls.
    sample_column = await _structural_variant_sample_column(
        session,
        text_value=text_value,
        record_format=resolved_format,
        sample_context=sample_context,
    )
    # One write of the family's SVs at a time, from the read below until the commit at the
    # end: no other write's read, delete or insert falls in between. The sample must still
    # be stored once it is this upload's turn.
    await lock_family_variant_writes(
        session,
        family_context.family_uuid,
        [STRUCTURAL_VARIANTS],
        samples=[sample_context.sample_uuid],
    )
    sample_ids = {sample_context.sample_id}
    # This source's rows as stored, in every project and with every call: the conflict
    # check is about them, and they are exactly what the source-scoped rewrite below
    # deletes. Everything in them but this sample's calls is written back unchanged.
    stored_rows = await fetch_family_structural_variant_rows(
        family_context.assembly_name,
        family_context.family_uuid,
        source=source_label,
    )
    sample_has_existing = any(
        call.sample in sample_ids for row in stored_rows for call in row.record.calls
    )
    if sample_has_existing and not overwrite:
        raise HTTPException(
            status_code=409,
            detail="Structural variants already exist for this sample and source",
        )
    other_calls_by_row = [
        [call for call in row.record.calls if call.sample not in sample_ids] for row in stored_rows
    ]
    variants_with_other_calls = {
        row.record.variant_id for row, calls in zip(stored_rows, other_calls_by_row) if calls
    }

    uploaded: dict[str, StructuralVariantRecord] = {}
    # A deletion, duplication, inversion or CNV that states neither END nor SVLEN is left out
    # and counted: stored on its POS it would read as 0 bp, and a gene or panel search would
    # miss the genes it spans (the owner's decision, 2026-10-27).
    skipped = SkippedRecords()
    # In a worker thread: parsing a file of tens of thousands of records would hold the event
    # loop, and with it every other request.
    parsed_records = await asyncio.to_thread(
        lambda: list(
            iter_structural_variant_records(text_value, resolved_format, sample_column=sample_column, skipped=skipped)
        )
    )
    # Resolve overlapping gene symbols up front: one query for the genes on the
    # chromosomes this file touches, then in-memory interval overlap, instead of a
    # per-record range query against `genes`.
    genes_by_chrom = {
        chrom: _GeneIndex(genes)
        for chrom, genes in (
            await _fetch_genes_for_chroms(
                session,
                assembly_id=sample_context.assembly_id,
                chroms=sorted({normalize_chromosome(record.chrom) for record in parsed_records}),
            )
        ).items()
    }
    no_genes = _GeneIndex(())
    gene_symbol_cache: dict[tuple[str, int, int], list[str]] = {}

    processed = 0
    created = 0
    merged_count = 0

    def base_id(parsed: ParsedStructuralVariant, discriminator: str | None = None) -> str:
        return build_structural_variant_id(
            parsed.chrom,
            parsed.start,
            parsed.end,
            parsed.svtype,
            remote_chr=parsed.remote_chr,
            remote_start=parsed.remote_start,
            remote_end=parsed.remote_end,
            discriminator=discriminator,
        )

    # Two calls of one position, type and mate with other alleles or another length are two
    # SVs, as a package's NeedlR calls are (``event_discriminators``), not one with the first
    # one's length and both calls of the sample. The SV this source already
    # stores under the id keeps it, by its length, so another sample's file of it attaches
    # to it; an upload stores no alleles, so a call of that length is that SV.
    events = [
        (
            base_id(parsed),
            sv_event(ref=parsed.ref, alt=parsed.alt, sv_len=parsed.svlen, start=parsed.start, end=parsed.end),
        )
        for parsed in parsed_records
    ]
    discriminators = event_discriminators(
        events,
        plain_lengths={
            row.record.variant_id: abs(
                row.record.sv_len if row.record.sv_len is not None else row.record.end - row.record.start
            )
            for row in stored_rows
        },
    )
    for parsed, (parsed_base_id, event) in zip(parsed_records, events):
        processed += 1
        discriminator = discriminators[(parsed_base_id, event)]
        variant_id = parsed_base_id if discriminator is None else base_id(parsed, discriminator)
        call = _structural_record_call(sample_context.sample_id, parsed)
        window_key = (normalize_chromosome(parsed.chrom), int(parsed.start), int(parsed.end))
        gene_symbols = gene_symbol_cache.get(window_key)
        if gene_symbols is None:
            gene_symbols = genes_by_chrom.get(window_key[0], no_genes).symbols_overlapping(
                window_key[1], window_key[2]
            )
            gene_symbol_cache[window_key] = gene_symbols
        record = uploaded.get(variant_id)
        if record is None:
            uploaded[variant_id] = StructuralVariantRecord(
                variant_key=None,
                variant_id=variant_id,
                chr=normalize_chromosome(parsed.chrom),
                start=int(parsed.start),
                end=int(parsed.end),
                sv_type=str(parsed.svtype or ""),
                source=source_label,
                remote_chr=normalize_chromosome(parsed.remote_chr) if parsed.remote_chr else None,
                remote_start=parsed.remote_start,
                remote_end=parsed.remote_end,
                sv_len=parsed.svlen,
                filters=[] if parsed.filter in (None, "", ".") else [str(parsed.filter)],
                gene_symbols=gene_symbols,
                annotations=[{"info": parsed.info}] if parsed.info else [],
                calls=[call],
            )
            if variant_id in variants_with_other_calls:
                merged_count += 1
            else:
                created += 1
            continue
        # The same event again in the sample's file: one call of the sample, the later line's.
        updated_calls = [*(item for item in record.calls if item.sample != call.sample), call]
        uploaded[variant_id] = replace(
            record,
            filters=list(dict.fromkeys([*record.filters, *([] if parsed.filter in (None, "", ".") else [str(parsed.filter)])])),
            gene_symbols=list(dict.fromkeys([*record.gene_symbols, *gene_symbols])),
            calls=sorted(updated_calls, key=lambda item: item.sample),
        )
        merged_count += 1

    if processed == 0:
        detail = "No valid structural-variant records found"
        if skipped.without_extent:
            detail += (
                f": {skipped.without_extent} record(s) of a deletion, duplication, inversion or CNV "
                "state neither END nor SVLEN, so how far they reach is not known"
            )
        raise HTTPException(status_code=400, detail=detail)

    rows = _rows_with_uploaded_calls(
        stored_rows,
        other_calls_by_row,
        uploaded,
        project_ids=_normalized_project_ids(family_context.project_ids),
    )
    upload_mark: FamilyWriteMark | None = None
    if record_upload:
        # Before the rewrite, which deletes every sample's calls of this caller before it
        # writes them back, committed whatever becomes of this transaction: a process that
        # stops in the rewrite leaves the family marked for each of them. Before
        # the record below too, which locks the family row this write needs. An upload that
        # cannot mark the family writes nothing.
        upload_mark = await mark_family_upload(
            family_uuid=family_context.family_uuid,
            items=_structural_variant_upload_items(resolved_format, rows),
        )
    try:
        if record_upload:
            # What the upload brings, recorded for the family before its rows are
            # rewritten, in the transaction that commits them: a rewrite that fails takes the
            # record with it, and a record that cannot be written stops the upload first.
            dataset, scope = structural_variant_upload_scope(resolved_format, sample_context.sample_id)
            await record_family_upload(
                session,
                family_uuid=family_context.family_uuid,
                dataset=dataset,
                scope=scope,
                overwrite=overwrite,
                mark=upload_mark,
            )
        await rewrite_family_structural_variants(
            family_context.assembly_name,
            family_context.family_uuid,
            rows,
            source=source_label,
            stored=stored_rows,
        )
    except StructuralVariantsNotRestored:
        # The stored rows could not be put back: the mark stays, naming each sample's calls.
        raise
    except Exception:
        if upload_mark is not None:
            # Nothing of the family's SVs changed: the upload failed before its rewrite, or
            # its rewrite put the stored rows back. (A failure after the rewrite keeps the
            # mark: the new calls are stored, but this transaction does not record them.)
            await end_family_write_mark(
                session,
                family_uuid=family_context.family_uuid,
                mark=upload_mark,
            )
        raise
    metadata_result = await session.execute(
        text("SELECT metadata FROM samples WHERE id = CAST(:sample_id AS uuid)"),
        {"sample_id": sample_context.sample_uuid},
    )
    metadata = dict(metadata_result.scalar_one_or_none() or {})
    sv_files = dict(metadata.get("sv_files") or {})
    sv_files[source_label] = file.filename or ""
    metadata["sv_files"] = sv_files
    await session.execute(
        text(
            """
            UPDATE samples
            SET metadata = CAST(:metadata_json AS jsonb)
            WHERE id = CAST(:sample_id AS uuid)
            """
        ),
        {
            "sample_id": sample_context.sample_uuid,
            "metadata_json": json.dumps(metadata),
        },
    )
    # The caller and database versions the VCF header names go into the family's
    # annotation manifest, as for a small-variant upload (best-effort; never fails the
    # upload). It joins this transaction, so it commits with the upload's records.
    from .annotation_manifest_service import merge_vcf_header_provenance

    annotation_provenance = _structural_variant_header_provenance(text_value)
    await merge_vcf_header_provenance(
        session,
        family_uuid=family_context.family_uuid,
        assembly_id=family_context.assembly_id,
        modules=annotation_provenance,
        analysis=UNSPECIFIED_ANALYSIS,
        modality="sv",
    )
    await session.commit()
    return {
        "processed": processed,
        "created": created,
        "merged": merged_count,
        "skipped_without_extent": skipped.without_extent,
        "source_format": resolved_format,
        "annotation_provenance": annotation_provenance,
    }
