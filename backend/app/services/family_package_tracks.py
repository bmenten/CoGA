from __future__ import annotations

import asyncio
import csv
from itertools import chain
import json
from pathlib import Path
import re
from typing import Any, Awaitable, Callable, Iterable, Iterator, NamedTuple

from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import error_text
from .clickhouse_interval_tracks import (
    delete_interval_track_sources,
    delete_interval_tracks,
    insert_interval_track_rows,
    upsert_interval_track_source,
)
from .data_scope import normalize_chromosome
from .family_package_bigwig import iter_bigwig_intervals, open_bigwig
from .family_metadata_context import (
    SampleMetadataContext,
)

from .family_package_common import APCAD_PCF_SOURCE, APCAD_PCF_TRACK_TYPE, APCAD_SEGREGATION_TRACK_TYPE, APCAD_SOURCE, ImportRefused, ParsedPed, _coerce_finite_float, _is_vcf_file, _jsonb_safe, _missing_scalar, _normalize_header_key, _open_package_text, whole_package_text_handle
from .ccnv_output import CCNV_TRACK_FILE_LABEL, CcnvOutputError, ccnv_track_rows
from .clickhouse_column_bounds import UINT64, column_int
from .import_progress import bytes_read_on_disk, file_size, read_stats
from .vcf_fields import field_int, parse_format, parse_info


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


def _coordinate(value: Any) -> int | None:
    """A track row's start, end or position: a whole number the interval table's UInt64
    columns hold, else None, and the row is left out as malformed: a negative coordinate
    would fail the insert of the whole batch."""
    return column_int(field_int(value), UINT64)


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


# Rows per ClickHouse insert of an interval track. Each insert is a part, and the interval
# table is partitioned by track type: a per-embryo APCAD VCF holds about six million sites,
# so 5,000-row inserts made over a thousand parts per file. ClickHouse delayed the inserts
# while it merged them, until the client's read of the socket timed out and the dataset
# failed. A batch of this size is a few tens of megabytes in Python.
INTERVAL_INSERT_BATCH_ROWS = 50_000
# Lines read between two progress reports of a track file's import.
TRACK_PROGRESS_LINES = 50_000
# How often an APCAD VCF's import reports the bytes it has read, in records.
APCAD_PROGRESS_RECORDS = 50_000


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


def _header_map(parts: list[str]) -> dict[str, int]:
    return {part.strip().lower(): index for index, part in enumerate(parts)}


def _normalized_header_map(parts: list[str]) -> dict[str, int]:
    return {_normalize_header_key(part): index for index, part in enumerate(parts)}


def _header_value(parts: list[str], header: dict[str, int], *names: str) -> str | None:
    for name in names:
        index = header.get(name)
        if index is not None and index < len(parts):
            return parts[index]
    return None


def _normalized_header_value(parts: list[str], header: dict[str, int], *names: str) -> str | None:
    for name in names:
        index = header.get(_normalize_header_key(name))
        if index is not None and index < len(parts):
            return parts[index]
    return None


def _split_delimited_line(line: str) -> list[str]:
    stripped = line.strip()
    if "," in stripped:
        return next(csv.reader([stripped]))
    if ";" in stripped:
        return next(csv.reader([stripped], delimiter=";"))
    if "\t" in stripped:
        return stripped.split("\t")
    return stripped.split()


def _looks_like_interval_header(parts: list[str]) -> bool:
    normalized = {_normalize_header_key(part) for part in parts}
    has_chrom = bool(normalized & {"chr", "chrom", "chromosome"})
    has_start = bool(normalized & {"start", "windowstart", "from", "pos", "position"})
    has_end = bool(normalized & {"end", "stop", "windowend", "to", "pos", "position"})
    return has_chrom and has_start and has_end


_COPY_NUMBER_VALUE_COLUMNS = (
    "ratio",
    "value",
    "log2",
    "log2ratio",
    "log2copyratio",
    "copynumber",
    "copy",
    "cn",
    "segmented",
    "segmentedratio",
    "segmean",
    "mean",
)


_COPY_NUMBER_SEGMENT_VALUE_COLUMNS = (
    "segmented",
    "segmentedratio",
    "segmean",
    "segmentmean",
    "segment",
    "ratio",
    "value",
    "log2",
    "log2ratio",
    "log2copyratio",
    "copynumber",
    "copy",
    "cn",
    "mean",
)


_COPY_NUMBER_METADATA_COLUMNS = (
    "zscore",
    "z",
    "call",
    "probes",
    "nprobes",
    "reads",
    "gc",
    "mappability",
    "blacklist",
    "residual",
    "use",
)


def _first_header_value(
    parts: list[str],
    header: dict[str, int],
    names: tuple[str, ...],
) -> str | None:
    return _normalized_header_value(parts, header, *names)


def _parse_copy_number_interval_row(
    parts: list[str],
    *,
    header: dict[str, int] | None,
    sample_context: SampleMetadataContext,
    track_type: str,
    source: str,
    path: Path,
    line_no: int,
) -> dict[str, Any] | None:
    if header is not None:
        chrom = _first_header_value(parts, header, ("chr", "chrom", "chromosome"))
        start_raw = _first_header_value(parts, header, ("start", "window_start", "from"))
        end_raw = _first_header_value(parts, header, ("end", "stop", "window_end", "to"))
        record_id = _first_header_value(parts, header, ("id", "record_id", "name", "bin"))
        value_raw = _first_header_value(
            parts,
            header,
            _COPY_NUMBER_SEGMENT_VALUE_COLUMNS if track_type == "segments" else _COPY_NUMBER_VALUE_COLUMNS,
        )
    else:
        if len(parts) < 4:
            return None
        chrom, start_raw, end_raw = parts[:3]
        record_id = parts[3] if len(parts) > 4 and _coerce_finite_float(parts[3]) is None else None
        value_candidates = parts[4:] if record_id is not None else parts[3:]
        value_raw = next(
            (value for value in value_candidates if _coerce_finite_float(value) is not None),
            None,
        )

    start = _coordinate(start_raw)
    end = _coordinate(end_raw)
    value = _coerce_finite_float(value_raw)
    if chrom is None or start is None or end is None or value is None:
        return None

    metadata: dict[str, Any] = {
        "source": source,
        "filename": path.name,
        "line_no": line_no,
    }
    if header is not None:
        for column in _COPY_NUMBER_METADATA_COLUMNS:
            raw_value = _normalized_header_value(parts, header, column)
            if raw_value in (None, ""):
                continue
            numeric_value = _coerce_finite_float(raw_value)
            metadata[_normalize_header_key(column)] = numeric_value if numeric_value is not None else raw_value

    return {
        "sample_id": sample_context.sample_uuid,
        "family_id": sample_context.family_uuid,
        "assembly_id": sample_context.assembly_id or "",
        "assembly_name": sample_context.assembly_name or "",
        "track_type": track_type,
        "source": source,
        "chr": normalize_chromosome(str(chrom)),
        "start": start,
        "end": end,
        "record_id": record_id or f"{chrom}:{start}-{end}",
        "value": value,
        "origin": None,
        "metadata_json": json.dumps(_jsonb_safe(metadata)),
    }


def _parse_wisecondorx_interval_row(
    parts: list[str],
    *,
    header: dict[str, int] | None,
    sample_context: SampleMetadataContext,
    track_type: str,
    path: Path,
    line_no: int,
) -> dict[str, Any] | None:
    if header is not None:
        chrom = _header_value(parts, header, "chr", "chrom", "chromosome")
        start_raw = _header_value(parts, header, "start", "window_start")
        end_raw = _header_value(parts, header, "end", "stop", "window_end")
        record_id = _header_value(parts, header, "id", "record_id", "name")
        value_raw = _header_value(parts, header, "ratio", "value", "log2", "log2ratio")
        zscore_raw = _header_value(parts, header, "zscore", "z_score", "z")
    else:
        if len(parts) < 4:
            return None
        chrom, start_raw, end_raw = parts[:3]
        record_id = parts[3] if track_type == "coverage" and len(parts) > 4 else None
        value_raw = parts[4] if track_type == "coverage" and len(parts) > 4 else parts[3]
        zscore_raw = (
            parts[5]
            if track_type == "coverage" and len(parts) > 5
            else (parts[4] if len(parts) > 4 else None)
        )

    start = _coordinate(start_raw)
    end = _coordinate(end_raw)
    value = _coerce_finite_float(value_raw)
    if chrom is None or start is None or end is None or value is None:
        return None

    zscore = _coerce_finite_float(zscore_raw)
    metadata: dict[str, Any] = {
        "source": "wisecondorx",
        "filename": path.name,
        "line_no": line_no,
    }
    if zscore is not None:
        metadata["zscore"] = zscore

    return {
        "sample_id": sample_context.sample_uuid,
        "family_id": sample_context.family_uuid,
        "assembly_id": sample_context.assembly_id or "",
        "assembly_name": sample_context.assembly_name or "",
        "track_type": track_type,
        "source": "wisecondorx",
        "chr": normalize_chromosome(str(chrom)),
        "start": start,
        "end": end,
        "record_id": record_id or f"{chrom}:{start}-{end}",
        "value": value,
        "origin": None,
        "metadata_json": json.dumps(metadata),
    }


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
    while (batch := await asyncio.to_thread(next, batches, None)) is not None:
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


def _wisecondorx_rows(
    handle: Iterable[str],
    *,
    sample_context: SampleMetadataContext,
    track_type: str,
    path: Path,
) -> Iterator[dict[str, Any] | None]:
    """Each data line of a WisecondorX bins or segments file as the row it is stored as,
    None for a line left out. A header line names the columns of the lines after it."""
    header: dict[str, int] | None = None
    for line_no, line in enumerate(handle, start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split("\t") if "\t" in stripped else stripped.split()
        lowered = [part.strip().lower() for part in parts]
        if header is None and {"chr", "start", "end"}.issubset(set(lowered)):
            header = _header_map(parts)
            continue
        yield _parse_wisecondorx_interval_row(
            parts,
            header=header,
            sample_context=sample_context,
            track_type=track_type,
            path=path,
            line_no=line_no,
        )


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
    source ``wisecondorx``, in place of the one stored from that file.

    The file is read up to its first row before anything is deleted: one without a row is
    refused (``EmptyTrackFileError``) with the stored track as it was.
    ``check_only`` stops there, deleting and storing nothing: the check of the file before
    its track is replaced (``_import_interval_track_unless_present``)."""
    if not sample_context.assembly_name:
        raise ImportRefused("Cannot import WisecondorX interval tracks without an assembly name")
    with path.open("r", encoding="utf-8") as handle:
        rows = _wisecondorx_rows(handle, sample_context=sample_context, track_type=track_type, path=path)
        first, left_out = _first_stored_row(rows)
        if first is None:
            raise EmptyTrackFileError(
                f"The WisecondorX file {path.name} holds no record of the {track_type} track; "
                "its track was not replaced"
            )
        if check_only:
            return {}
        await _delete_sample_interval_source(
            session,
            sample_context=sample_context,
            track_type=track_type,
            source="wisecondorx",
            filename=path.name,
        )
        result = await _store_track_rows(
            session, chain([first], rows), left_out=left_out, progress=progress
        )
    await upsert_interval_track_source(
        session,
        sample_context=sample_context,
        track_type=track_type,
        source="wisecondorx",
        filename=path.name,
        row_count=result["inserted"],
        metadata={
            "source": "wisecondorx",
            "filename": path.name,
            "uploaded_from": "family_package",
        },
    )
    await session.commit()
    if progress is not None:
        await progress(result)
    return result


def _copy_number_rows(
    handle: Iterable[str],
    *,
    sample_context: SampleMetadataContext,
    track_type: str,
    source: str,
    path: Path,
) -> Iterator[dict[str, Any] | None]:
    """Each data line of a delimited copy-number file as the row it is stored as (its value
    as the file gives it), None for a line left out. A header line names the columns of the
    lines after it."""
    header: dict[str, int] | None = None
    for line_no, line in enumerate(handle, start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = _split_delimited_line(stripped)
        if header is None and _looks_like_interval_header(parts):
            header = _normalized_header_map(parts)
            continue
        yield _parse_copy_number_interval_row(
            parts,
            header=header,
            sample_context=sample_context,
            track_type=track_type,
            source=source,
            path=path,
            line_no=line_no,
        )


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
    """Import a delimited copy-number file as interval-track rows.

    ``value_transform`` converts each value before storage, for a caller whose file
    holds a different quantity from the track's axis -- HiFiCNV's bedGraph carries
    integer copy number where the segments track holds a log2 ratio. A transformed
    track must record what it was transformed by: pass it in ``extra_metadata``, which
    is recorded with the track's source, as :func:`_import_bigwig_interval_track`
    records its own.

    The file is read up to its first row before anything is deleted: one without a row is
    refused (``EmptyTrackFileError``) with the stored track as it was.
    ``check_only`` stops there, deleting and storing nothing.
    """

    if not sample_context.assembly_name:
        raise ImportRefused("Cannot import copy-number interval tracks without an assembly name")
    async with _open_package_text(path) as handle:
        rows = _copy_number_rows(
            handle, sample_context=sample_context, track_type=track_type, source=source, path=path
        )
        first, left_out = _first_stored_row(rows)
        if first is None:
            raise EmptyTrackFileError(
                f"The copy-number file {path.name} holds no record of the {track_type} track; "
                "its track was not replaced"
            )
        if check_only:
            return {}
        await _delete_sample_interval_source(
            session,
            sample_context=sample_context,
            track_type=track_type,
            source=source,
            filename=path.name,
        )
        result = await _store_track_rows(
            session,
            chain([first], rows),
            left_out=left_out,
            value_transform=value_transform,
            progress=progress,
        )
    await upsert_interval_track_source(
        session,
        sample_context=sample_context,
        track_type=track_type,
        source=source,
        filename=path.name,
        row_count=result["inserted"],
        metadata={
            "source": source,
            "filename": path.name,
            "uploaded_from": "family_package",
            # The transform the stored values went through, when they went through one:
            # without it a stored log2 ratio cannot be traced back to the file's value.
            **(extra_metadata or {}),
        },
    )
    await session.commit()
    if progress is not None:
        await progress(result)
    return result


def _ccnv_rows(
    handle: Iterable[str],
    *,
    sample_context: SampleMetadataContext,
    track_type: str,
    path: Path,
    source: str,
) -> Iterator[dict[str, Any] | None]:
    """Each data line of a ccnv bins or segments file (``ccnv_track_rows``) as the row it is
    stored as, None for a line left out: its log2 ratio as the value, and the columns ccnv
    gives beside it (the z-score, weight and branch of a bin; the z-score, call, expected
    ratio, implied fetal fraction, discordance and origin call of a segment) in its
    ``metadata_json``, stored under ``source``."""
    for row in ccnv_track_rows(handle, track_type=track_type, file=path.name):
        if row is None:
            yield None
            continue
        yield {
            "sample_id": sample_context.sample_uuid,
            "family_id": sample_context.family_uuid,
            "assembly_id": sample_context.assembly_id or "",
            "assembly_name": sample_context.assembly_name or "",
            "track_type": track_type,
            "source": source,
            "chr": row.chrom,
            "start": row.start,
            "end": row.end,
            "record_id": row.record_id,
            "value": row.value,
            "origin": None,
            "metadata_json": json.dumps(
                _jsonb_safe(
                    {"source": source, "filename": path.name, "line_no": row.line_no, **row.kept}
                )
            ),
        }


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
    ``family_package_records.suffixed_source``), in place of the one stored from that file. Both hold
    log2 ratios of the maternal plasma, as ccnv wrote them.

    The file is read up to its first row before anything is deleted: one that is no ccnv
    prenatal output (``CcnvOutputError``) or holds no row is refused with the stored track as
    it was. ``check_only`` stops there, deleting and storing nothing."""
    if not sample_context.assembly_name:
        raise ImportRefused("Cannot import ccnv interval tracks without an assembly name")
    label = CCNV_TRACK_FILE_LABEL[track_type]
    async with _open_package_text(path) as handle:
        rows = _ccnv_rows(handle, sample_context=sample_context, track_type=track_type, path=path, source=source)
        try:
            first, left_out = _first_stored_row(rows)
        except CcnvOutputError as exc:
            raise ImportRefused(error_text(exc)) from exc
        if first is None:
            raise EmptyTrackFileError(
                f"The ccnv {label} file {path.name} holds no record of the {track_type} track; "
                "its track was not replaced"
            )
        if check_only:
            return {}
        await _delete_sample_interval_source(
            session,
            sample_context=sample_context,
            track_type=track_type,
            source=source,
            filename=path.name,
        )
        result = await _store_track_rows(
            session, chain([first], rows), left_out=left_out, progress=progress
        )
    await upsert_interval_track_source(
        session,
        sample_context=sample_context,
        track_type=track_type,
        source=source,
        filename=path.name,
        row_count=result["inserted"],
        metadata={
            "source": source,
            "filename": path.name,
            "uploaded_from": "family_package",
        },
    )
    await session.commit()
    if progress is not None:
        await progress(result)
    return result


def _bigwig_rows(
    intervals: Iterable[tuple[str, int, int, float]],
    *,
    sample_context: SampleMetadataContext,
    track_type: str,
    source: str,
    origin: str | None,
    path: Path,
) -> Iterator[dict[str, Any]]:
    """Each interval of a bigWig (``iter_bigwig_intervals``) as the row it is stored as."""
    # Deliberately no per-row line number: a bigWig has no lines, and a synthetic index
    # would only invite someone to grep for it. So the metadata is one value for the file.
    metadata_json = json.dumps(_jsonb_safe({"source": source, "filename": path.name}))
    for chrom, start, end, value in intervals:
        yield {
            "sample_id": sample_context.sample_uuid,
            "family_id": sample_context.family_uuid,
            "assembly_id": sample_context.assembly_id or "",
            "assembly_name": sample_context.assembly_name or "",
            "track_type": track_type,
            "source": source,
            "chr": chrom,
            "start": start,
            "end": end,
            "record_id": f"{chrom}:{start}-{end}",
            "value": value,
            "origin": origin,
            "metadata_json": metadata_json,
        }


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
    """Import a bigWig signal file as interval-track rows.

    Same contract as :func:`_import_copy_number_track` -- replace this
    (track_type, source, filename) triple, stream rows in batches, then record
    the source -- but reading a binary signal file instead of a delimited one.
    A file with no interval on a primary chromosome (with ``skip_zero``, none with a
    value other than zero) is refused before anything is deleted, and ``check_only``
    stops at its first interval, as there.

    ``origin`` is written to every row when given. bigWig has nowhere to put a
    parent-of-origin call, so a track fed from one is unphased by construction;
    passing ``"und"`` states that explicitly rather than leaving the column null
    and letting a reader infer a missing value means something.

    ``value_transform`` converts each value before it is stored -- read depth to a
    log2 ratio, say. A transformed track must record what it was transformed by:
    pass the normaliser in ``extra_metadata`` so the stored numbers can be traced
    back to the file they came from.
    """

    if not sample_context.assembly_name:
        raise ImportRefused("Cannot import bigWig interval tracks without an assembly name")
    reader = open_bigwig(path)
    try:
        rows = _bigwig_rows(
            iter_bigwig_intervals(reader, skip_zero=skip_zero),
            sample_context=sample_context,
            track_type=track_type,
            source=source,
            origin=origin,
            path=path,
        )
        first = next(rows, None)
        if first is None:
            raise EmptyTrackFileError(
                f"The bigWig file {path.name} holds no interval on a primary chromosome"
                + (" with a value other than zero" if skip_zero else "")
                + "; its track was not replaced"
            )
        if check_only:
            return {}
        await _delete_sample_interval_source(
            session,
            sample_context=sample_context,
            track_type=track_type,
            source=source,
            filename=path.name,
        )
        result = await _store_track_rows(session, chain([first], rows), value_transform=value_transform)
    finally:
        reader.close()

    await upsert_interval_track_source(
        session,
        sample_context=sample_context,
        track_type=track_type,
        source=source,
        filename=path.name,
        row_count=result["inserted"],
        metadata={
            "source": source,
            "filename": path.name,
            "uploaded_from": "family_package",
            "format": "bigwig",
            **(extra_metadata or {}),
        },
    )
    await session.commit()
    return result


_APCAD_VALUE_KEYS = (
    "APCAD",
    "AP",
    "BAF",
    "AF",
    "AB",
    "VAF",
    "RATIO",
    "VALUE",
)


_APCAD_ORIGIN_KEYS = (
    "ORIGIN",
    "PO",
    "POO",
    "PARENT",
    "PARENT_ORIGIN",
    "PARENTAL_ORIGIN",
    "PARENT_OF_ORIGIN",
    "TRANSMITTED_FROM",
)


def _first_mapping_value(mapping: dict[str, str], keys: tuple[str, ...]) -> str | None:
    normalized_keys = {_normalize_header_key(key): value for key, value in mapping.items()}
    for key in keys:
        value = normalized_keys.get(_normalize_header_key(key))
        if not _missing_scalar(value):
            return value
    return None


def _first_finite_from_list(value: str | None) -> float | None:
    if value is None:
        return None
    for item in str(value).replace("|", ",").split(","):
        parsed = _coerce_finite_float(item)
        if parsed is not None:
            return parsed
    return None


def _normalize_origin(value: str | None) -> str:
    if value is None:
        return "und"
    token = str(value).split(",", 1)[0].strip().lower()
    if token in {"paternal", "pat", "father", "dad", "p", "fa"}:
        return "paternal"
    if token in {"maternal", "mat", "mother", "mom", "m", "mo"}:
        return "maternal"
    return "und"


def _apcad_value(
    info: dict[str, str],
    fmt_vals: dict[str, str],
    *,
    allow_info_fallback: bool = True,
) -> float | None:
    value = _first_finite_from_list(_first_mapping_value(fmt_vals, _APCAD_VALUE_KEYS))
    if value is not None:
        return value
    ad_raw = _first_mapping_value(fmt_vals, ("AD",))
    if ad_raw is not None:
        coerced = [field_int(item) for item in ad_raw.split(",")]
        depths = [depth for depth in coerced if depth is not None]
        if len(depths) >= 2:
            total = sum(depths)
            return depths[1] / total if total > 0 else None
    if not allow_info_fallback:
        return None
    return _first_finite_from_list(_first_mapping_value(info, _APCAD_VALUE_KEYS))


def _apcad_origin(info: dict[str, str], fmt_vals: dict[str, str]) -> str:
    return _normalize_origin(
        _first_mapping_value(fmt_vals, _APCAD_ORIGIN_KEYS)
        or _first_mapping_value(info, _APCAD_ORIGIN_KEYS)
    )


def _gt_has_alt_allele(fmt_vals: dict[str, str], allele: str = "1") -> bool:
    gt = _first_mapping_value(fmt_vals, ("GT",))
    if gt in (None, "", "."):
        return False
    return allele in {token for token in re.split(r"[\/|]", gt) if token not in {"", "."}}


def _infer_apcad_origin_from_parent_genotypes(
    *,
    father_fmt: dict[str, str] | None,
    mother_fmt: dict[str, str] | None,
) -> str:
    paternal = _gt_has_alt_allele(father_fmt or {})
    maternal = _gt_has_alt_allele(mother_fmt or {})
    if paternal and not maternal:
        return "paternal"
    if maternal and not paternal:
        return "maternal"
    return "und"


def _apcad_metadata(
    *,
    source: str,
    path: Path,
    line_no: int,
    extra: dict[str, Any] | None = None,
) -> str:
    return json.dumps(
        _jsonb_safe(
            {
                "source": source,
                "filename": path.name,
                "line_no": line_no,
                "uploaded_from": "family_package",
                **(extra or {}),
            }
        )
    )


def _apcad_row(
    *,
    sample_context: SampleMetadataContext,
    path: Path,
    line_no: int,
    chrom: str,
    start: int,
    end: int,
    record_id: str | None,
    value: float,
    origin: str,
    extra_metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "sample_id": sample_context.sample_uuid,
        "family_id": sample_context.family_uuid,
        "assembly_id": sample_context.assembly_id or "",
        "assembly_name": sample_context.assembly_name or "",
        "track_type": "apcad",
        "source": APCAD_SOURCE,
        "chr": normalize_chromosome(chrom),
        "start": start,
        "end": end,
        "record_id": record_id,
        "value": value,
        "origin": origin,
        "metadata_json": _apcad_metadata(
            source=APCAD_SOURCE,
            path=path,
            line_no=line_no,
            extra=extra_metadata,
        ),
    }


def _parse_apcad_interval_row(
    parts: list[str],
    *,
    header: dict[str, int] | None,
    sample_context: SampleMetadataContext,
    path: Path,
    line_no: int,
) -> dict[str, Any] | None:
    extra: dict[str, Any] = {}
    if header is not None:
        chrom = _normalized_header_value(parts, header, "chr", "chrom", "chromosome")
        start_raw = _normalized_header_value(parts, header, "start", "window_start")
        end_raw = _normalized_header_value(parts, header, "end", "stop", "window_end")
        pos_raw = _normalized_header_value(parts, header, "pos", "position")
        record_id = _normalized_header_value(parts, header, "id", "record_id", "name")
        # The PGT pipeline's table of an embryo's informative sites (nf-cmgg/copgtm,
        # apcad/<embryo>_APCAD_parental_data.csv) holds the cohort's AF beside the
        # embryo's own allele fraction (raw_AF), and the parent the alternate allele came
        # from as `source` (mat, pat): those are read, never the cohort's AF.
        pipeline_table = _normalize_header_key("raw_AF") in header
        value_raw = (
            _normalized_header_value(parts, header, "raw_AF")
            if pipeline_table
            else _normalized_header_value(parts, header, *_APCAD_VALUE_KEYS)
        )
        origin_raw = _normalized_header_value(parts, header, *_APCAD_ORIGIN_KEYS) or (
            _normalized_header_value(parts, header, "source") if pipeline_table else None
        )
        ref = _normalized_header_value(parts, header, "ref")
        alt = _normalized_header_value(parts, header, "alt")
        # Its FILTER and QUAL, where the table has them, as a VCF's sites carry theirs: the
        # APCAD view keeps the sites that passed.
        for key in ("filter", "qual"):
            column_value = _normalized_header_value(parts, header, key)
            if column_value is not None:
                extra[key] = column_value
    else:
        if len(parts) >= 7 and field_int(parts[1]) is not None and field_int(parts[2]) is None:
            chrom = parts[0]
            pos_raw = parts[1]
            start_raw = None
            end_raw = None
            ref = parts[2]
            alt = parts[3]
            record_id = parts[4]
            origin_raw = parts[5]
            value_raw = parts[6]
        elif len(parts) >= 6:
            chrom, start_raw, end_raw, record_id, value_raw, origin_raw = parts[:6]
            pos_raw = None
            ref = None
            alt = None
        else:
            return None
    if chrom is None:
        return None
    pos = _coordinate(pos_raw)
    start = _coordinate(start_raw)
    end = _coordinate(end_raw)
    if pos is not None and (start is None or end is None):
        start = max(0, pos - 1)
        end = pos
    value = _coerce_finite_float(value_raw)
    if start is None or end is None or value is None:
        return None
    return _apcad_row(
        sample_context=sample_context,
        path=path,
        line_no=line_no,
        chrom=chrom,
        start=start,
        end=end,
        record_id=None if record_id in (None, "", ".") else str(record_id),
        value=value,
        origin=_normalize_origin(origin_raw),
        extra_metadata={"ref": ref, "alt": alt, **extra},
    )


def _apcad_interval_rows(
    handle: Iterable[str],
    *,
    sample_context: SampleMetadataContext,
    path: Path,
) -> Iterator[dict[str, Any] | None]:
    """Each data line of an APCAD BED or table as the row it is stored as, None for a line
    left out. A header line names the columns of the lines after it."""
    header: dict[str, int] | None = None
    for line_no, line in enumerate(handle, start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = _split_delimited_line(stripped)
        if header is None and _looks_like_interval_header(parts):
            header = _normalized_header_map(parts)
            continue
        yield _parse_apcad_interval_row(
            parts,
            header=header,
            sample_context=sample_context,
            path=path,
            line_no=line_no,
        )


async def _import_apcad_interval_file(
    session: AsyncSession,
    *,
    sample_context: SampleMetadataContext,
    path: Path,
) -> dict[str, int]:
    if not sample_context.assembly_name:
        raise ImportRefused("Cannot import APCAD interval tracks without an assembly name")
    async with _open_package_text(path) as handle:
        return await _store_track_rows(
            session, _apcad_interval_rows(handle, sample_context=sample_context, path=path)
        )


def _apcad_vcf_targets(
    fields: list[str],
    *,
    sample_names: list[str],
    sample_index_by_name: dict[str, int],
    sample_contexts: dict[str, SampleMetadataContext],
    selected_sample_id: str | None,
    selected_vcf_sample: str | None,
) -> list[tuple[str, SampleMetadataContext, dict[str, str]]]:
    """The samples an APCAD VCF record is read for, each with its FORMAT values: the
    selected sample, with the values of its column (``selected_vcf_sample``, else its id;
    no values when the file has no such column); else each column named after a sample of
    ``sample_contexts``; else, in a VCF without sample columns, every sample, whose value
    the record's INFO gives."""
    fmt_keys = fields[8].split(":") if len(fields) > 8 else []
    sample_fields = fields[9:] if len(fields) > 9 else []
    targets: list[tuple[str, SampleMetadataContext, dict[str, str]]] = []
    if selected_sample_id is not None:
        sample_context = sample_contexts.get(selected_sample_id)
        if sample_context is None:
            return targets
        vcf_sample_name = selected_vcf_sample or selected_sample_id
        sample_index = sample_index_by_name.get(vcf_sample_name)
        fmt_vals = (
            parse_format(":".join(fmt_keys), sample_fields[sample_index])
            if sample_index is not None and sample_index < len(sample_fields)
            else {}
        )
        targets.append((selected_sample_id, sample_context, fmt_vals))
    elif sample_names:
        for sample_name, sample_field in zip(sample_names, sample_fields):
            sample_context = sample_contexts.get(sample_name)
            if sample_context is None:
                continue
            targets.append((sample_name, sample_context, parse_format(":".join(fmt_keys), sample_field)))
    else:
        for sample_id, sample_context in sample_contexts.items():
            targets.append((sample_id, sample_context, {}))
    return targets


def _apcad_vcf_samples_with_values(
    path: Path,
    *,
    sample_contexts: dict[str, SampleMetadataContext],
    selected_sample_id: str | None = None,
    selected_vcf_sample: str | None = None,
) -> tuple[set[str], bool]:
    """Read the APCAD VCF ``path`` as ``_import_apcad_vcf_file`` reads it, storing nothing,
    until every sample it is read for (``_apcad_vcf_targets``) has a value it would store,
    or to its end: the samples it found a value for, and whether the file holds a record the
    reader reads at all."""
    wanted = {selected_sample_id} if selected_sample_id is not None else set(sample_contexts)
    found: set[str] = set()
    any_record = False
    sample_names: list[str] = []
    sample_index_by_name: dict[str, int] = {}
    with whole_package_text_handle(path) as handle:
        for line in handle:
            if line.startswith("#CHROM"):
                sample_names = line.strip().split("\t")[9:]
                sample_index_by_name = {name: index for index, name in enumerate(sample_names)}
                continue
            if not line or line.startswith("#"):
                continue
            fields = line.rstrip("\n\r").split("\t")
            if len(fields) < 8 or field_int(fields[1]) is None:
                continue
            any_record = True
            info = parse_info(fields[7], flags=True)
            for sample_id, _context, fmt_vals in _apcad_vcf_targets(
                fields,
                sample_names=sample_names,
                sample_index_by_name=sample_index_by_name,
                sample_contexts=sample_contexts,
                selected_sample_id=selected_sample_id,
                selected_vcf_sample=selected_vcf_sample,
            ):
                if sample_id not in found and _apcad_value(
                    info, fmt_vals, allow_info_fallback=not bool(sample_names)
                ) is not None:
                    found.add(sample_id)
            if wanted <= found:
                break
    return found, any_record


def _apcad_interval_file_holds_a_row(path: Path, *, sample_context: SampleMetadataContext) -> bool:
    """Whether an APCAD BED or table holds a row its reader stores, read up to the first."""
    with whole_package_text_handle(path) as handle:
        first, _left_out = _first_stored_row(
            _apcad_interval_rows(handle, sample_context=sample_context, path=path)
        )
    return first is not None



def _apcad_vcf_steps(
    handle: Iterable[str],
    *,
    path: Path,
    sample_contexts: dict[str, SampleMetadataContext],
    sample_results: dict[str, dict[str, int]],
    ped: ParsedPed | None,
    selected_sample_id: str | None,
    selected_vcf_sample: str | None,
    bytes_total: int | None,
    reports_progress: bool,
) -> Iterator[_ApcadBatch | dict[str, int]]:
    """Read a VCF's sites into the rows of the samples' ``apcad`` track, a step at a time:
    a full batch of one sample's rows (``_ApcadBatch``), a report of the bytes read every
    ``APCAD_PROGRESS_RECORDS`` records, and last the batch each sample still holds. Fills
    ``sample_results`` with the records read and left out per sample. Runs in a worker
    thread (``_import_apcad_vcf_file``): millions of records per embryo."""
    sample_names: list[str] = []
    sample_index_by_name: dict[str, int] = {}
    batches: dict[str, list[dict[str, Any]]] = {}
    parent_ids_by_sample = (
        {
            member.iid: {
                "father": None if member.pid in {"", "0"} else member.pid,
                "mother": None if member.mid in {"", "0"} else member.mid,
            }
            for member in ped.members
        }
        if ped is not None
        else {}
    )

    records_read = 0
    for line_no, line in enumerate(handle, start=1):
        if line.startswith("#CHROM"):
            header = line.strip().split("\t")
            sample_names = header[9:]
            sample_index_by_name = {name: index for index, name in enumerate(sample_names)}
            continue
        if not line or line.startswith("#"):
            continue
        records_read += 1
        if reports_progress and records_read % APCAD_PROGRESS_RECORDS == 0:
            yield read_stats(bytes_read_on_disk(handle), bytes_total)
        fields = line.rstrip("\n\r").split("\t")
        if len(fields) < 8:
            continue
        chrom, pos_raw, record_id, ref, alt, qual, filt, info_raw = fields[:8]
        pos = _coordinate(pos_raw)
        if pos is None:
            continue
        info = parse_info(info_raw, flags=True)
        fmt_keys = fields[8].split(":") if len(fields) > 8 else []
        sample_fields = fields[9:] if len(fields) > 9 else []
        targets = _apcad_vcf_targets(
            fields,
            sample_names=sample_names,
            sample_index_by_name=sample_index_by_name,
            sample_contexts=sample_contexts,
            selected_sample_id=selected_sample_id,
            selected_vcf_sample=selected_vcf_sample,
        )

        for sample_id, sample_context, fmt_vals in targets:
            sample_results.setdefault(sample_id, {"processed": 0, "inserted": 0, "skipped": 0})
            sample_results[sample_id]["processed"] += 1
            value = _apcad_value(
                info,
                fmt_vals,
                allow_info_fallback=not bool(sample_names),
            )
            if value is None:
                sample_results[sample_id]["skipped"] += 1
                continue
            origin = _apcad_origin(info, fmt_vals)
            if origin == "und" and sample_names:
                parent_ids = parent_ids_by_sample.get(sample_id) or {}
                father_fmt: dict[str, str] | None = None
                mother_fmt: dict[str, str] | None = None
                father_id = parent_ids.get("father")
                if father_id:
                    father_index = sample_index_by_name.get(father_id)
                    if father_index is not None and father_index < len(sample_fields):
                        father_fmt = parse_format(":".join(fmt_keys), sample_fields[father_index])
                mother_id = parent_ids.get("mother")
                if mother_id:
                    mother_index = sample_index_by_name.get(mother_id)
                    if mother_index is not None and mother_index < len(sample_fields):
                        mother_fmt = parse_format(":".join(fmt_keys), sample_fields[mother_index])
                origin = _infer_apcad_origin_from_parent_genotypes(
                    father_fmt=father_fmt,
                    mother_fmt=mother_fmt,
                )
            row = _apcad_row(
                sample_context=sample_context,
                path=path,
                line_no=line_no,
                chrom=chrom,
                start=max(0, pos - 1),
                end=pos,
                record_id=None if record_id in {"", "."} else record_id,
                value=value,
                origin=origin,
                extra_metadata={
                    "ref": ref,
                    "alt": alt,
                    "qual": qual,
                    "filter": filt,
                    "vcf_sample": selected_vcf_sample or sample_id,
                },
            )
            batches.setdefault(sample_id, []).append(row)
            if len(batches[sample_id]) >= INTERVAL_INSERT_BATCH_ROWS:
                yield _ApcadBatch(sample_id, batches.pop(sample_id))
    for sample_id, rows in batches.items():
        if rows:
            yield _ApcadBatch(sample_id, rows)


class _ApcadBatch(NamedTuple):
    """A batch of one sample's rows, a step of ``_apcad_vcf_steps``."""

    sample_id: str
    rows: list[dict[str, Any]]


async def _import_apcad_vcf_file(
    session: AsyncSession,
    *,
    path: Path,
    sample_contexts: dict[str, SampleMetadataContext],
    ped: ParsedPed | None = None,
    selected_sample_id: str | None = None,
    selected_vcf_sample: str | None = None,
    progress: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    """Store the APCAD of a VCF's sites as the samples' ``apcad`` track. ``progress`` is
    told the bytes of the file read (``bytes_read`` of ``bytes_total``) every
    ``APCAD_PROGRESS_RECORDS`` records: millions per embryo, minutes per file. The file is
    read and its rows built in a worker thread, a step at a time, so the event loop stays
    free for the progress and the cancel."""
    sample_results: dict[str, dict[str, int]] = {}
    async with _open_package_text(path) as handle:
        steps = _apcad_vcf_steps(
            handle,
            path=path,
            sample_contexts=sample_contexts,
            sample_results=sample_results,
            ped=ped,
            selected_sample_id=selected_sample_id,
            selected_vcf_sample=selected_vcf_sample,
            bytes_total=file_size(path) if progress is not None else None,
            reports_progress=progress is not None,
        )
        while (step := await asyncio.to_thread(next, steps, None)) is not None:
            if isinstance(step, dict):
                if progress is not None:
                    await progress(step)
                continue
            await _insert_interval_track_rows(session, step.rows)
            sample_results[step.sample_id]["inserted"] += len(step.rows)
    return sample_results


async def _import_apcad_track_file(
    session: AsyncSession,
    *,
    sample_contexts: dict[str, SampleMetadataContext],
    path: Path,
    ped: ParsedPed | None = None,
    selected_sample_id: str | None = None,
    selected_vcf_sample: str | None = None,
    progress: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    check_only: bool = False,
) -> dict[str, Any]:
    """Store an APCAD file as the samples' ``apcad`` track, source ``apcad``, in place of the
    one this source stored before. HiFiCNV's minor allele fraction, on the same track type
    (source ``hificnv``), and a BED upload's APCAD (``web``) stay.

    The file is read before any track is deleted. It replaces the track of each
    sample it holds a value for: the selected sample, or each sample of ``sample_contexts``
    a VCF column is named after (every one for a BED or table, which names no sample, or a
    VCF without sample columns). A sample it holds no value for keeps its track, and a file
    that holds none for any of them is refused (``EmptyTrackFileError``) with every track as
    it was. A VCF in which the reader finds no record at all, read for a selected sample,
    deletes and stores nothing and returns ``{}``: the ``apcad`` dataset then reads it as a
    BED (``upload_bed_data``, which refuses a file without a BED record before it deletes).

    ``check_only`` stops before the delete, deleting and storing nothing, and returns an
    empty result for each sample whose track the file would replace (``{}`` for a VCF read
    as a BED, as above): the check a dataset of one APCAD file per embryo makes of every
    embryo's file before it clears any embryo's track.
    """
    target_contexts = (
        {selected_sample_id: sample_contexts[selected_sample_id]}
        if selected_sample_id is not None and selected_sample_id in sample_contexts
        else sample_contexts
    )
    if not target_contexts:
        return {}
    if _is_vcf_file(path):
        found, any_record = await asyncio.to_thread(
            _apcad_vcf_samples_with_values,
            path,
            sample_contexts=sample_contexts,
            selected_sample_id=selected_sample_id,
            selected_vcf_sample=selected_vcf_sample,
        )
        if not any_record and selected_sample_id is not None:
            return {}
    else:
        holds_a_row = await asyncio.to_thread(
            _apcad_interval_file_holds_a_row,
            path,
            sample_context=next(iter(target_contexts.values())),
        )
        found = set(target_contexts) if holds_a_row else set()
    replaced = {
        sample_id: sample_context
        for sample_id, sample_context in target_contexts.items()
        if sample_id in found
    }
    if not replaced:
        raise EmptyTrackFileError(
            f"The APCAD file {path.name} holds no APCAD value for "
            f"{', '.join(sorted(target_contexts))}; no track was replaced"
        )
    if check_only:
        return {sample_id: {} for sample_id in replaced}
    for sample_context in replaced.values():
        await _delete_sample_interval_source(
            session,
            sample_context=sample_context,
            track_type="apcad",
            source=APCAD_SOURCE,
        )
    if _is_vcf_file(path):
        sample_results = await _import_apcad_vcf_file(
            session,
            path=path,
            sample_contexts=replaced,
            ped=ped,
            selected_sample_id=selected_sample_id,
            selected_vcf_sample=selected_vcf_sample,
            progress=progress,
        )
    else:
        sample_results = {}
        for sample_id, sample_context in replaced.items():
            sample_results[sample_id] = await _import_apcad_interval_file(
                session,
                sample_context=sample_context,
                path=path,
            )
    for sample_id, stats in sample_results.items():
        stats_context = sample_contexts.get(sample_id)
        if stats_context is None:
            continue
        inserted = int(stats.get("inserted", 0)) if isinstance(stats, dict) else 0
        await upsert_interval_track_source(
            session,
            sample_context=stats_context,
            track_type="apcad",
            source=APCAD_SOURCE,
            filename=path.name,
            row_count=inserted,
            metadata={
                "source": APCAD_SOURCE,
                "filename": path.name,
                "uploaded_from": "family_package",
            },
        )
    await session.commit()
    return sample_results


def _pcf_value(row: dict[str, Any], *names: str) -> str | None:
    normalized = {_normalize_header_key(str(key)): value for key, value in row.items()}
    for name in names:
        value = normalized.get(_normalize_header_key(name))
        if not _missing_scalar(value):
            return str(value)
    return None


def _parse_pcf_segment_row(
    row: dict[str, Any],
    *,
    sample_context: SampleMetadataContext,
    path: Path,
    line_no: int,
    origin: str,
) -> dict[str, Any] | None:
    chrom = _pcf_value(row, "CHROM", "chr", "chromosome")
    start = _coordinate(_pcf_value(row, "start.pos", "start", "start_pos"))
    end = _coordinate(_pcf_value(row, "end.pos", "end", "end_pos", "stop"))
    value = _coerce_finite_float(_pcf_value(row, "mean", "value", "seg.mean", "segment_mean"))
    if chrom is None or start is None or end is None or value is None:
        return None
    if end < start:
        return None

    sample_id_from_file = _pcf_value(row, "sampleID", "sample_id", "sample")
    arm = _pcf_value(row, "arm")
    n_probes = field_int(_pcf_value(row, "n.probes", "n_probes", "probes"))
    normalized_chrom = normalize_chromosome(chrom)
    record_id_parts = [sample_context.sample_id, origin, normalized_chrom]
    if arm:
        record_id_parts.append(arm)
    record_id_parts.append(f"{start}-{end}")
    metadata = {
        "source": APCAD_PCF_SOURCE,
        "filename": path.name,
        "line_no": line_no,
        "uploaded_from": "family_package",
        "sample_id": sample_id_from_file,
        "arm": arm,
        "n_probes": n_probes,
    }
    return {
        "sample_id": sample_context.sample_uuid,
        "family_id": sample_context.family_uuid,
        "assembly_id": sample_context.assembly_id or "",
        "assembly_name": sample_context.assembly_name or "",
        "track_type": APCAD_PCF_TRACK_TYPE,
        "source": APCAD_PCF_SOURCE,
        "chr": normalized_chrom,
        "start": start,
        "end": end,
        "record_id": ":".join(record_id_parts),
        "value": value,
        "origin": origin,
        "metadata_json": json.dumps(_jsonb_safe(metadata)),
    }


def _pcf_segment_rows(
    handle: Iterable[str],
    *,
    sample_context: SampleMetadataContext,
    path: Path,
    origin: str,
) -> Iterator[dict[str, Any] | None]:
    """Each row of a PCF segment table (CSV with a header) as the row it is stored as,
    None for a row left out."""
    reader = csv.DictReader(handle)
    for raw_row in reader:
        yield _parse_pcf_segment_row(
            raw_row,
            sample_context=sample_context,
            path=path,
            line_no=reader.line_num,
            origin=origin,
        )


async def _import_pcf_segment_file(
    session: AsyncSession,
    *,
    sample_context: SampleMetadataContext,
    path: Path,
    origin: str,
    check_only: bool = False,
) -> dict[str, int]:
    """Store one parent's PCF segment table as rows of the sample's ``apcad_pcf`` track; the
    ``pcf`` dataset has deleted the sample's track first. A table without a segment is
    refused (``EmptyTrackFileError``): the dataset reads each of a sample's tables
    with ``check_only``, up to its first segment, before it deletes the track."""
    if not sample_context.assembly_name:
        raise ImportRefused("Cannot import PCF segment tracks without an assembly name")
    async with _open_package_text(path) as handle:
        rows = _pcf_segment_rows(handle, sample_context=sample_context, path=path, origin=origin)
        first, left_out = _first_stored_row(rows)
        if first is None:
            raise EmptyTrackFileError(
                f"The PCF file {path.name} holds no segment; its track was not replaced"
            )
        if check_only:
            return {}
        result = await _store_track_rows(session, chain([first], rows), left_out=left_out)
    await upsert_interval_track_source(
        session,
        sample_context=sample_context,
        track_type=APCAD_PCF_TRACK_TYPE,
        source=APCAD_PCF_SOURCE,
        filename=path.name,
        row_count=result["inserted"],
        metadata={
            "source": APCAD_PCF_SOURCE,
            "filename": path.name,
            "origin": origin,
            "uploaded_from": "family_package",
        },
    )
    await session.commit()
    return result


# The segregation table's site groups (nf-cmgg/copgtm): 2, the mother heterozygous and the
# father homozygous, for the reference allele (B) or the alternate one (A); 3, the father
# heterozygous and the mother homozygous, alike. The parent whose two homologs a site tells
# apart is the heterozygous one.
_SEGREGATION_GROUP_ORIGIN = {"2": "maternal", "3": "paternal"}


def _parse_segregation_row(
    row: dict[str, Any],
    *,
    sample_context: SampleMetadataContext,
    path: Path,
    line_no: int,
) -> dict[str, Any] | None:
    """A site of the segregation table as the row it is stored as; None for a row left out (a
    group other than 2A, 2B, 3A or 3B, or no allele fraction).

    Its value is the embryo's fraction of the allele the homozygous parent does not carry: the
    embryo's alternate-allele fraction (``raw_AF``) where that parent is homozygous for the
    reference allele (B), one minus it where for the alternate (A). So it reads alike for both:
    0 or 1/2 for an embryo with one homolog of the heterozygous parent, 1/3 where it carries
    both of them beside one of the other parent's (heterodisomy), 0 or 2/3 where it carries two
    copies of one (isodisomy). Its origin is the heterozygous parent."""
    group = (_pcf_value(row, "source") or "").strip().upper()
    origin = _SEGREGATION_GROUP_ORIGIN.get(group[:1]) if len(group) == 2 and group[1] in "AB" else None
    chrom = _pcf_value(row, "CHROM", "chr", "chromosome")
    pos = _coordinate(_pcf_value(row, "POS", "position"))
    fraction = _coerce_finite_float(_pcf_value(row, "raw_AF"))
    if origin is None or chrom is None or pos is None or fraction is None or not 0 <= fraction <= 1:
        return None
    normalized_chrom = normalize_chromosome(chrom)
    metadata = {
        "source": APCAD_SOURCE,
        "filename": path.name,
        "line_no": line_no,
        "uploaded_from": "family_package",
        "group": group,
        "raw_af": fraction,
        "dp": field_int(_pcf_value(row, "gt_DP", "DP")),
        "qual": _coerce_finite_float(_pcf_value(row, "QUAL")),
        "filter": _pcf_value(row, "FILTER"),
        "ref": _pcf_value(row, "REF"),
        "alt": _pcf_value(row, "ALT"),
        "sample_id": _pcf_value(row, "Indiv"),
    }
    return {
        "sample_id": sample_context.sample_uuid,
        "family_id": sample_context.family_uuid,
        "assembly_id": sample_context.assembly_id or "",
        "assembly_name": sample_context.assembly_name or "",
        "track_type": APCAD_SEGREGATION_TRACK_TYPE,
        "source": APCAD_SOURCE,
        "chr": normalized_chrom,
        "start": max(0, pos - 1),
        "end": pos,
        "record_id": f"{normalized_chrom}:{pos}:{group}",
        "value": fraction if group[1] == "B" else 1 - fraction,
        "origin": origin,
        "metadata_json": json.dumps(_jsonb_safe(metadata)),
    }


def _segregation_rows(
    handle: Iterable[str], *, sample_context: SampleMetadataContext, path: Path
) -> Iterator[dict[str, Any] | None]:
    """Each row of a segregation table (CSV with a header) as the row it is stored as, None for
    a row left out."""
    reader = csv.DictReader(handle)
    for raw_row in reader:
        yield _parse_segregation_row(raw_row, sample_context=sample_context, path=path, line_no=reader.line_num)


async def _import_segregation_table(
    session: AsyncSession,
    *,
    sample_context: SampleMetadataContext,
    path: Path,
    check_only: bool = False,
) -> dict[str, int]:
    """Replace the embryo's ``apcad_segregation`` track with its segregation table. A table
    without a site of group 2 or 3 is refused (``EmptyTrackFileError``); with
    ``check_only`` it is read up to its first site and nothing is deleted or stored, as the
    ``apcad`` dataset reads every table before it replaces any track."""
    if not sample_context.assembly_name:
        raise ImportRefused("Cannot import a segregation table without an assembly name")
    async with _open_package_text(path) as handle:
        rows = _segregation_rows(handle, sample_context=sample_context, path=path)
        first, left_out = _first_stored_row(rows)
        if first is None:
            raise EmptyTrackFileError(
                f"The segregation table {path.name} holds no site; its track was not replaced"
            )
        if check_only:
            return {}
        await _delete_sample_interval_source(
            session, sample_context=sample_context, track_type=APCAD_SEGREGATION_TRACK_TYPE, source=APCAD_SOURCE
        )
        result = await _store_track_rows(session, chain([first], rows), left_out=left_out)
    await upsert_interval_track_source(
        session,
        sample_context=sample_context,
        track_type=APCAD_SEGREGATION_TRACK_TYPE,
        source=APCAD_SOURCE,
        filename=path.name,
        row_count=result["inserted"],
        metadata={"source": APCAD_SOURCE, "filename": path.name, "uploaded_from": "family_package"},
    )
    await session.commit()
    return result
