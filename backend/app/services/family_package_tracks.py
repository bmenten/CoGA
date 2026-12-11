"""A package's interval-track files stored as a sample's tracks: one flow
(``_replace_track``) that reads a file up to its first row, deletes the track it replaces,
stores its rows in batches and records it, and per track the file's definition
(``_TrackFile``) that the flow is run with. The readers are in
``family_package_track_readers``; the APCAD files, of which one can replace several samples'
tracks, in ``family_package_apcad``."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from functools import partial
from itertools import chain
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Iterable, Iterator, Literal, NamedTuple

from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import error_text
from .ccnv_output import CCNV_TRACK_FILE_LABEL, CcnvOutputError
from .clickhouse_interval_tracks import (
    delete_interval_track_sources,
    delete_interval_tracks,
    insert_interval_track_rows,
    upsert_interval_track_source,
)
from .family_metadata_context import SampleMetadataContext
from .family_package_bigwig import iter_bigwig_intervals, open_bigwig
from .family_package_common import (
    APCAD_PCF_SOURCE,
    APCAD_PCF_TRACK_TYPE,
    APCAD_SEGREGATION_TRACK_TYPE,
    APCAD_SOURCE,
    ImportRefused,
    _open_package_text,
)
from .family_package_track_readers import (
    _bigwig_rows,
    _ccnv_rows,
    _copy_number_rows,
    _pcf_segment_rows,
    _segregation_rows,
    _wisecondorx_rows,
)
from .variant_upload_files import _in_worker_thread

#: A reader's row for each line of its file, None for a line it leaves out.
_Rows = Iterator[dict[str, Any] | None]


class EmptyTrackFileError(RuntimeError):
    """A track file in which its reader finds no row to store: no record, or none it can
    read. Every reader of a package's track files measures its sample across the genome
    (bins, segments, depth, allele fractions), so such a file is no result. It is refused
    before anything is deleted: its dataset fails, and the stored track stays as it was,
    rather than replaced by none with the dataset reading as imported."""


def _first_stored_row(rows: Iterator[dict[str, Any] | None]) -> tuple[dict[str, Any] | None, int]:
    """Read ``rows`` (a reader's row for each line, None for a line it leaves out) up to
    the first row it stores: that row, None when there is none, and the lines left out
    before it. The rest of ``rows`` is left to read."""
    left_out = 0
    for row in rows:
        if row is not None:
            return row, left_out
        left_out += 1
    return None, left_out


async def _delete_sample_interval_source(
    session: AsyncSession,
    *,
    sample_context: SampleMetadataContext,
    track_type: str,
    source: str,
    filename: str | None = None,
) -> None:
    """Delete one source's ``track_type`` track of a sample (of one of its files, with
    ``filename``): its rows and Postgres's record of it. A sample can carry several callers'
    tracks of one type (the coverage of a BED, WisecondorX, QDNAseq and HiFiCNV; HiFiCNV's
    minor allele fraction beside the APCAD), so a loader replaces its own source's track and
    no other. The admin deletes of a sample's or a family's data remove every
    source."""
    if not sample_context.assembly_name:
        raise ImportRefused("Cannot delete interval tracks without an assembly name")
    await delete_interval_tracks(
        sample_context.assembly_name,
        family_uuid=sample_context.family_uuid,
        sample_uuid=sample_context.sample_uuid,
        track_type=track_type,
        source=source,
        filename=filename,
    )
    await delete_interval_track_sources(
        session,
        sample_uuid=sample_context.sample_uuid,
        track_type=track_type,
        source=source,
        filename=filename,
    )


# Rows per ClickHouse insert of an interval track. Each insert is a part: a per-embryo APCAD
# VCF holds about six million sites, so 5,000-row inserts made over a thousand parts per file. ClickHouse delayed the inserts
# while it merged them, until the client's read of the socket timed out and the dataset
# failed. A batch of this size is a few tens of megabytes in Python.
INTERVAL_INSERT_BATCH_ROWS = 50_000
# Lines read between two progress reports of a track file's import.
TRACK_PROGRESS_LINES = 50_000




async def _insert_interval_track_rows(
    session: AsyncSession,
    rows: list[dict[str, Any]],
) -> None:
    _ = session
    if not rows:
        return
    assembly_names = {str(row.get("assembly_name") or "") for row in rows}
    assembly_names.discard("")
    if len(assembly_names) != 1:
        raise RuntimeError("Interval-track rows must belong to exactly one assembly")
    await insert_interval_track_rows(next(iter(assembly_names)), rows)

class _TrackBatch(NamedTuple):
    """A batch of ``_track_batches``, with the lines read and left out up to its last."""

    rows: list[dict[str, Any]]
    processed: int
    skipped: int


def _track_batches(
    rows: Iterable[dict[str, Any] | None],
    *,
    left_out: int,
    value_transform: Callable[[float], float] | None,
) -> Iterator[_TrackBatch]:
    """``rows`` (a reader's row for each line, None for a line it leaves out) in batches of
    ``INTERVAL_INSERT_BATCH_ROWS``, each value through ``value_transform`` when given, the
    last batch the remainder (possibly empty: it carries the lines read after the previous one). ``left_out`` counts the lines left out before the first of
    ``rows``. Runs in a worker thread (``_store_track_rows``): the reader's parsing is the
    work."""
    processed = left_out
    skipped = left_out
    batch: list[dict[str, Any]] = []
    for row in rows:
        processed += 1
        if row is None:
            skipped += 1
            continue
        if value_transform is not None and row.get("value") is not None:
            row["value"] = value_transform(float(row["value"]))
        batch.append(row)
        if len(batch) >= INTERVAL_INSERT_BATCH_ROWS:
            yield _TrackBatch(batch, processed, skipped)
            batch = []
    yield _TrackBatch(batch, processed, skipped)


async def _store_track_rows(
    session: AsyncSession,
    rows: Iterable[dict[str, Any] | None],
    *,
    left_out: int = 0,
    value_transform: Callable[[float], float] | None = None,
    progress: Callable[[dict[str, int]], Awaitable[None]] | None = None,
) -> dict[str, int]:
    """Insert ``rows`` (a reader's row for each line, None for a line it leaves out) in
    batches built in a worker thread, so the event loop stays free for the progress and the
    cancel; each value goes through ``value_transform`` when given. ``progress`` is told
    after a batch every ``TRACK_PROGRESS_LINES`` lines. ``left_out`` counts the lines left out before the
    first of ``rows`` (``_first_stored_row``). Returns the lines read (``processed``), the
    rows stored and the lines left out (``skipped``)."""
    result = {"processed": left_out, "inserted": 0, "skipped": left_out}
    last_reported = 0
    batches = _track_batches(rows, left_out=left_out, value_transform=value_transform)
    while (batch := await _in_worker_thread(next, batches, None)) is not None:
        await _insert_interval_track_rows(session, batch.rows)
        result = {
            "processed": batch.processed,
            "inserted": result["inserted"] + len(batch.rows),
            "skipped": batch.skipped,
        }
        if progress is not None and batch.processed - last_reported >= TRACK_PROGRESS_LINES:
            last_reported = batch.processed
            await progress(result)
    return result


#: What storing a file deletes first: the sample's track of this source from this file, the
#: sample's whole track of this source, or nothing (its dataset deletes the track before it
#: stores the track's files).
_Replaces = Literal["the_file", "the_source", "nothing"]


@dataclass(frozen=True)
class _TrackFile:
    """A file stored as one source's track of a sample, as ``_replace_track`` stores it: how
    its rows are read, what it replaces, and what it says when it cannot be stored. The
    importers below differ only in these fields."""

    sample_context: SampleMetadataContext
    path: Path
    track_type: str
    source: str
    #: Opens the file, as its rows; closes it on leaving.
    open_rows: Callable[[], AbstractAsyncContextManager[_Rows]]
    replaces: _Replaces
    #: The track source's record (``upsert_interval_track_source``), as it is stored.
    record_metadata: dict[str, Any]
    #: Why a sample without an assembly cannot have the track (``ImportRefused``).
    without_assembly: str
    #: Why a file without a row to store is refused (``EmptyTrackFileError``).
    without_rows: str
    #: Converts each value before it is stored.
    value_transform: Callable[[float], float] | None = None
    #: What reading the file up to its first row raises for a file that is not the track's
    #: format: refused as ``ImportRefused``, with the error's text.
    refused_formats: tuple[type[Exception], ...] = ()


async def _replace_track(
    session: AsyncSession,
    track: _TrackFile,
    *,
    progress: Callable[[dict[str, int]], Awaitable[None]] | None = None,
    check_only: bool = False,
) -> dict[str, int]:
    """Store ``track``'s file as the sample's track, in place of what it replaces.

    The file is read up to its first row before anything is deleted: one without a row is
    refused (``EmptyTrackFileError``) with the stored track as it was. ``check_only`` stops
    there, deleting and storing nothing: the check of the file before its track is replaced
    (``_import_interval_track_unless_present``). ``progress`` is told the lines read while
    the rows are stored, and the result once the track is recorded."""
    sample_context = track.sample_context
    if not sample_context.assembly_name:
        raise ImportRefused(track.without_assembly)
    async with track.open_rows() as rows:
        try:
            first, left_out = _first_stored_row(rows)
        except track.refused_formats as exc:
            raise ImportRefused(error_text(exc)) from exc
        if first is None:
            raise EmptyTrackFileError(track.without_rows)
        if check_only:
            return {}
        if track.replaces != "nothing":
            await _delete_sample_interval_source(
                session,
                sample_context=sample_context,
                track_type=track.track_type,
                source=track.source,
                filename=track.path.name if track.replaces == "the_file" else None,
            )
        result = await _store_track_rows(
            session,
            chain([first], rows),
            left_out=left_out,
            value_transform=track.value_transform,
            progress=progress,
        )
    await upsert_interval_track_source(
        session,
        sample_context=sample_context,
        track_type=track.track_type,
        source=track.source,
        filename=track.path.name,
        row_count=result["inserted"],
        metadata=track.record_metadata,
    )
    await session.commit()
    if progress is not None:
        await progress(result)
    return result


@asynccontextmanager
async def _package_text_rows(path: Path, read: Callable[[Iterable[str]], _Rows]) -> AsyncIterator[_Rows]:
    """The rows ``read`` reads of the package's text file ``path`` (gzip or BGZF read as such)."""
    async with _open_package_text(path) as handle:
        yield read(handle)


@asynccontextmanager
async def _utf8_text_rows(path: Path, read: Callable[[Iterable[str]], _Rows]) -> AsyncIterator[_Rows]:
    """The rows ``read`` reads of ``path``, read as UTF-8 text whatever its name."""
    with path.open("r", encoding="utf-8") as handle:
        yield read(handle)


@asynccontextmanager
async def _bigwig_file_rows(
    path: Path, *, skip_zero: bool, read: Callable[[Iterable[tuple[str, int, int, float]]], _Rows]
) -> AsyncIterator[_Rows]:
    """The rows ``read`` reads of the bigWig ``path``'s primary-contig intervals (with
    ``skip_zero``, those with a value other than zero)."""
    reader = open_bigwig(path)
    try:
        yield read(iter_bigwig_intervals(reader, skip_zero=skip_zero))
    finally:
        reader.close()


async def _import_wisecondorx_track(
    session: AsyncSession,
    *,
    sample_context: SampleMetadataContext,
    path: Path,
    track_type: str,
    progress: Callable[[dict[str, int]], Awaitable[None]] | None = None,
    check_only: bool = False,
) -> dict[str, int]:
    """Store a WisecondorX bins or segments file as the sample's ``track_type`` track,
    source ``wisecondorx``, in place of the one stored from that file (``_replace_track``)."""
    track = _TrackFile(
        sample_context=sample_context,
        path=path,
        track_type=track_type,
        source="wisecondorx",
        open_rows=partial(
            _utf8_text_rows,
            path,
            partial(_wisecondorx_rows, sample_context=sample_context, track_type=track_type, path=path),
        ),
        replaces="the_file",
        record_metadata={"source": "wisecondorx", "filename": path.name, "uploaded_from": "family_package"},
        without_assembly="Cannot import WisecondorX interval tracks without an assembly name",
        without_rows=(
            f"The WisecondorX file {path.name} holds no record of the {track_type} track; "
            "its track was not replaced"
        ),
    )
    return await _replace_track(session, track, progress=progress, check_only=check_only)


async def _import_copy_number_track(
    session: AsyncSession,
    *,
    sample_context: SampleMetadataContext,
    path: Path,
    track_type: str,
    source: str,
    value_transform: Callable[[float], float] | None = None,
    extra_metadata: dict[str, Any] | None = None,
    progress: Callable[[dict[str, int]], Awaitable[None]] | None = None,
    check_only: bool = False,
) -> dict[str, int]:
    """Store a delimited copy-number file as the sample's ``track_type`` track of ``source``,
    in place of the one stored from that file (``_replace_track``).

    ``value_transform`` converts each value before storage, for a caller whose file
    holds a different quantity from the track's axis -- HiFiCNV's bedGraph carries
    integer copy number where the segments track holds a log2 ratio. A transformed
    track must record what it was transformed by: pass it in ``extra_metadata``, which
    is recorded with the track's source, as :func:`_import_bigwig_interval_track`
    records its own."""
    track = _TrackFile(
        sample_context=sample_context,
        path=path,
        track_type=track_type,
        source=source,
        open_rows=partial(
            _package_text_rows,
            path,
            partial(_copy_number_rows, sample_context=sample_context, track_type=track_type, source=source, path=path),
        ),
        replaces="the_file",
        record_metadata={
            "source": source,
            "filename": path.name,
            "uploaded_from": "family_package",
            # The transform the stored values went through, when they went through one:
            # without it a stored log2 ratio cannot be traced back to the file's value.
            **(extra_metadata or {}),
        },
        without_assembly="Cannot import copy-number interval tracks without an assembly name",
        without_rows=(
            f"The copy-number file {path.name} holds no record of the {track_type} track; "
            "its track was not replaced"
        ),
        value_transform=value_transform,
    )
    return await _replace_track(session, track, progress=progress, check_only=check_only)


async def _import_ccnv_track(
    session: AsyncSession,
    *,
    sample_context: SampleMetadataContext,
    path: Path,
    track_type: str,
    source: str,
    progress: Callable[[dict[str, int]], Awaitable[None]] | None = None,
    check_only: bool = False,
) -> dict[str, int]:
    """Store a ccnv bins file as the sample's ``coverage`` track or its segments file as its
    ``segments`` track, under ``source`` (the pregnancy's ``ccnv`` source,
    ``family_package_records.suffixed_source``), in place of the one stored from that file
    (``_replace_track``). Both hold log2 ratios of the maternal plasma, as ccnv wrote them. A
    file that is no ccnv prenatal output (``CcnvOutputError``) is refused before anything is
    deleted."""
    track = _TrackFile(
        sample_context=sample_context,
        path=path,
        track_type=track_type,
        source=source,
        open_rows=partial(
            _package_text_rows,
            path,
            partial(_ccnv_rows, sample_context=sample_context, track_type=track_type, path=path, source=source),
        ),
        replaces="the_file",
        record_metadata={"source": source, "filename": path.name, "uploaded_from": "family_package"},
        without_assembly="Cannot import ccnv interval tracks without an assembly name",
        without_rows=(
            f"The ccnv {CCNV_TRACK_FILE_LABEL[track_type]} file {path.name} holds no record of the "
            f"{track_type} track; its track was not replaced"
        ),
        refused_formats=(CcnvOutputError,),
    )
    return await _replace_track(session, track, progress=progress, check_only=check_only)


async def _import_bigwig_interval_track(
    session: AsyncSession,
    *,
    sample_context: SampleMetadataContext,
    path: Path,
    track_type: str,
    source: str,
    origin: str | None = None,
    skip_zero: bool = False,
    value_transform: Callable[[float], float] | None = None,
    extra_metadata: dict[str, Any] | None = None,
    check_only: bool = False,
) -> dict[str, int]:
    """Store a bigWig signal file as the sample's ``track_type`` track of ``source``, in place
    of the one stored from that file (``_replace_track``). A file with no interval on a
    primary chromosome (with ``skip_zero``, none with a value other than zero) is refused.

    ``origin`` is written to every row when given. bigWig has nowhere to put a
    parent-of-origin call, so a track fed from one is unphased by construction;
    passing ``"und"`` states that explicitly rather than leaving the column null
    and letting a reader infer a missing value means something.

    ``value_transform`` converts each value before it is stored -- read depth to a
    log2 ratio, say. A transformed track must record what it was transformed by:
    pass the normaliser in ``extra_metadata`` so the stored numbers can be traced
    back to the file they came from."""
    track = _TrackFile(
        sample_context=sample_context,
        path=path,
        track_type=track_type,
        source=source,
        open_rows=partial(
            _bigwig_file_rows,
            path,
            skip_zero=skip_zero,
            read=partial(
                _bigwig_rows,
                sample_context=sample_context,
                track_type=track_type,
                source=source,
                origin=origin,
                path=path,
            ),
        ),
        replaces="the_file",
        record_metadata={
            "source": source,
            "filename": path.name,
            "uploaded_from": "family_package",
            "format": "bigwig",
            **(extra_metadata or {}),
        },
        without_assembly="Cannot import bigWig interval tracks without an assembly name",
        without_rows=(
            f"The bigWig file {path.name} holds no interval on a primary chromosome"
            + (" with a value other than zero" if skip_zero else "")
            + "; its track was not replaced"
        ),
        value_transform=value_transform,
    )
    return await _replace_track(session, track, check_only=check_only)


async def _import_pcf_segment_file(
    session: AsyncSession,
    *,
    sample_context: SampleMetadataContext,
    path: Path,
    origin: str,
    check_only: bool = False,
) -> dict[str, int]:
    """Store one parent's PCF segment table as rows of the sample's ``apcad_pcf`` track
    (``_replace_track``), deleting nothing: the ``pcf`` dataset reads each of a sample's
    tables with ``check_only``, up to its first segment, then deletes the track before it
    stores them."""
    track = _TrackFile(
        sample_context=sample_context,
        path=path,
        track_type=APCAD_PCF_TRACK_TYPE,
        source=APCAD_PCF_SOURCE,
        open_rows=partial(
            _package_text_rows,
            path,
            partial(_pcf_segment_rows, sample_context=sample_context, path=path, origin=origin),
        ),
        replaces="nothing",
        record_metadata={
            "source": APCAD_PCF_SOURCE,
            "filename": path.name,
            "origin": origin,
            "uploaded_from": "family_package",
        },
        without_assembly="Cannot import PCF segment tracks without an assembly name",
        without_rows=f"The PCF file {path.name} holds no segment; its track was not replaced",
    )
    return await _replace_track(session, track, check_only=check_only)


async def _import_segregation_table(
    session: AsyncSession,
    *,
    sample_context: SampleMetadataContext,
    path: Path,
    check_only: bool = False,
) -> dict[str, int]:
    """Replace the embryo's whole ``apcad_segregation`` track with its segregation table
    (``_replace_track``). A table without a site of group 2 or 3 is refused; the ``apcad``
    dataset reads every table with ``check_only`` before it replaces any track."""
    track = _TrackFile(
        sample_context=sample_context,
        path=path,
        track_type=APCAD_SEGREGATION_TRACK_TYPE,
        source=APCAD_SOURCE,
        open_rows=partial(
            _package_text_rows, path, partial(_segregation_rows, sample_context=sample_context, path=path)
        ),
        replaces="the_source",
        record_metadata={"source": APCAD_SOURCE, "filename": path.name, "uploaded_from": "family_package"},
        without_assembly="Cannot import a segregation table without an assembly name",
        without_rows=f"The segregation table {path.name} holds no site; its track was not replaced",
    )
    return await _replace_track(session, track, check_only=check_only)
