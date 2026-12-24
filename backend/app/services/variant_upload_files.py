"""Reading an uploaded variant file: its lines, bounded and decoded (a BGZF file refused when it
does not end with its end-of-file block), the callset a small-variant VCF is stored as, its
fields, and a reader run off the event loop a step at a time. Also what both writers of a
family's small variants read the same way, the upload's (``variant_upload_service``) and a
package's per-sample callsets (``per_sample_small_variants``): the meta-header
(``SnvMetaHeader``), the FILTER values a load excludes, a sample's call of a record
(``small_variant_call``) and the refusal of a file without a record it stores."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timezone
import gzip
import io
import json
from typing import Any, Awaitable, Callable, Collection, Generator, Iterable, Iterator, TypeVar, cast
import zlib

from fastapi import HTTPException, UploadFile

from ..core.coga_logging import error_text
from .annotation_table_parser import (
    StreamingVepAnnotationLookup,
    VepAnnotationLookup,
    _parse_vep_tsv_annotation_lines,
    open_streaming_vep_tsv_lookup,
)
from .clickhouse_column_bounds import column_float32
from .clickhouse_variant_records import SmallVariantCall
from .bounded_download import TruncatedBgzfError, require_bgzf_file_end
from .small_variant_callsets import (
    AMBIGUOUS_CALLER_MESSAGE,
    UNNAMED_CALLER_MESSAGE,
    caller_from_vcf_header,
    header_shows_imputation,
    is_callset_name,
)
from .variant_annotation_parser import (
    AnnotationHeaderState,
    clinvar_file_annotated,
    update_annotation_header_state,
)
from .vcf_call_metrics import record_filter_values, single_sample_call_filters, single_sample_call_metrics
from .vcf_content import contig_length
from .vcf_fields import field_float, field_int
from .vcf_header_provenance import extract_header_provenance

# The callset a small-variant upload names (``auto`` or a callset name), and the one it is
# stored as (``variant_upload_service``).
SmallVariantUploadFormat = str
ResolvedSmallVariantFormat = str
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
# Upper bound on a single streamed upload line. Real VCF lines are KB-scale even with
# thousands of samples; this only trips on a pathological un-newlined / bomb line.
MAX_UPLOAD_LINE_BYTES = 16 * 1024 * 1024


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


def _open_streaming_vep_tsv_upload(file: UploadFile) -> StreamingVepAnnotationLookup:
    return open_streaming_vep_tsv_lookup(
        lambda: _iter_upload_text_lines(file, kind="VEP TSV annotation"),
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
    numbers = [number for number in parsed if number is not None]
    return numbers if len(numbers) == len(parsed) else []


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
            # Discover refuses it (family_package_availability._direct_caller): stored as either,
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


@dataclass
class SnvMetaHeader:
    """What a small-variant VCF's meta-header (its ``##`` lines) tells the writer: the INFO
    fields its records' annotation is read by (``annotation_state``), and the lines that name
    tool and database versions (``provenance_lines``, at most ``_PROVENANCE_HEADER_CAP``),
    for the family's annotation manifest, and the primary chromosomes' lengths it declares
    (``contig_lengths``)."""

    annotation_state: AnnotationHeaderState = field(default_factory=AnnotationHeaderState)
    provenance_lines: list[str] = field(default_factory=list)
    contig_lengths: dict[str, int] = field(default_factory=dict)

    def observe(self, line: str) -> None:
        """Take in one ``##`` line of the header."""
        if line.startswith("##INFO"):
            update_annotation_header_state(self.annotation_state, line.strip())
        elif (declared := contig_length(line)) is not None:
            self.contig_lengths[declared[0]] = declared[1]
        elif not line.startswith(_PROVENANCE_SKIP_PREFIXES) and len(self.provenance_lines) < _PROVENANCE_HEADER_CAP:
            self.provenance_lines.append(line.rstrip())

    def provenance_modules(self) -> dict[str, dict[str, Any]]:
        """The tool and database versions the header names, as the manifest's modules."""
        return extract_header_provenance(
            self.provenance_lines,
            modality="snv",
            clinvar_file_annotated=clinvar_file_annotated(self.annotation_state),
            clinvar_file_name=self.annotation_state.clinvar_file_name,
        ).as_modules()


def excluded_filter_values(values: Iterable[str] | None) -> set[str]:
    """The FILTER values whose records a load leaves out (its ``exclude_filters``), each
    without its surrounding blanks; an empty one names none."""
    return {str(value).strip() for value in (values or []) if str(value).strip()}


def all_filters_excluded(filt: str, excluded_filters: Collection[str]) -> bool:
    """Whether a record's FILTER column holds values, every one of them excluded: a record
    excluded only in part (a genuine variant that also picked up an excluded flag) is kept."""
    record_filters = record_filter_values(filt)
    return bool(record_filters) and all(value in excluded_filters for value in record_filters)


def small_variant_call(
    sample: str,
    fmt_vals: dict[str, str],
    *,
    filt: str,
    info: str,
    qual: str,
    single_sample: bool,
) -> SmallVariantCall:
    """A sample's call of a VCF record, from its FORMAT values (``fmt_vals``). When the VCF is
    read for that one sample (``single_sample``), the record's FILTER values and the caller
    metrics of ``info`` and ``qual`` are kept with the call (``vcf_call_metrics``)."""
    return SmallVariantCall(
        sample=sample,
        gt=fmt_vals.get("GT", "./."),
        gq=_first_present_float(fmt_vals, "GQ"),
        dp=_first_present_int(fmt_vals, "DP", "MED_DP", "MIN_DP"),
        # DeepVariant writes the per-allele alt fraction as VAF, not AF. On chrM that fraction
        # *is* the heteroplasmy level the mtDNA workspace reads out of calls.af, so it must not
        # be dropped.
        af=_parse_float_list(fmt_vals.get("AF") or fmt_vals.get("VAF")),
        ad=_parse_int_list(fmt_vals.get("AD")),
        ps=_first_present_int(fmt_vals, "PS"),
        filters=single_sample_call_filters(filt) if single_sample else [],
        metrics=single_sample_call_metrics(info, qual) if single_sample else {},
    )


def no_small_variant_records_detail(
    *, skipped_filtered: int, skipped_by_filter: int, excluded_filters: Collection[str]
) -> str:
    """Why a small-variant load stored no record (400): every record it read was left out by
    the FILTER values it excludes (named first), or by its record filter; or it read none."""
    if skipped_filtered:
        return (
            f"No small-variant records remained after excluding FILTER "
            f"{sorted(excluded_filters)} ({skipped_filtered} record(s) dropped)"
        )
    if skipped_by_filter:
        return (
            f"No small-variant records remained after the import's record filter "
            f"({skipped_by_filter} record(s) left out)"
        )
    return "No valid small-variant records found"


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


async def _in_worker_thread(function: Callable[..., _StepT], *args: Any, **kwargs: Any) -> _StepT:
    """``function(*args, **kwargs)`` in a worker thread, as ``asyncio.to_thread`` runs it. Cancelled
    meanwhile, it waits for the thread before it raises: a thread cannot be stopped, and the
    upload's way out (its clean-up, the caller closing the file the thread reads) must not
    run beside it."""
    work = asyncio.ensure_future(asyncio.to_thread(function, *args, **kwargs))
    try:
        return await asyncio.shield(work)
    except asyncio.CancelledError:
        while not work.done():
            with suppress(asyncio.CancelledError):
                await asyncio.wait({work})
        if not work.cancelled():
            work.exception()  # retrieved: the cancellation is what is raised
        raise
