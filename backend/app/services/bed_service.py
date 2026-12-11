from __future__ import annotations

from contextlib import suppress
from datetime import datetime, timezone
import json
import logging
from typing import Any, Iterator

from fastapi import HTTPException, UploadFile
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from .upload_safety import decode_upload_text
from .clickhouse_column_bounds import UINT64, column_int
from .coverage_content import COVERAGE_CONTENT_KEY, declared_coverage_content
from .clickhouse_interval_tracks import (
    count_interval_track_rows,
    delete_interval_track_sources,
    delete_interval_tracks,
    fetch_apcad_downsampled,
    fetch_interval_track_rows,
    get_interval_track_presence_by_sample,
    get_interval_track_sources_by_sample,
    insert_interval_track_rows,
    upsert_interval_track_source,
)
from .clickhouse_coverage_windows import fetch_coverage_windows, requested_chromosome_by_alias
from .data_scope import normalize_chromosome
from .family_metadata_context import FamilyMetadataContext, SampleMetadataContext
from .family_package_marks import (
    end_family_write_mark,
    interval_track_upload_scope,
    mark_family_upload,
    record_family_upload,
)
from .haplotype_view_service import (
    LINEAGE_PHASED_FETCH_LIMIT as LINEAGE_PHASED_FETCH_LIMIT,
    LINEAGE_PRECOMPUTE_FETCH_LIMIT as LINEAGE_PRECOMPUTE_FETCH_LIMIT,
    LINEAGE_TRACK_TYPE as LINEAGE_TRACK_TYPE,
    _apply_haplotype_lineage as _apply_haplotype_lineage,
    _apply_haplotype_lineage_genomewide as _apply_haplotype_lineage_genomewide,
    _compute_genomewide_lineage as _compute_genomewide_lineage,
    _fetch_precomputed_lineage as _fetch_precomputed_lineage,
    _lineage_hash as _lineage_hash,
    _lineage_interval_rows as _lineage_interval_rows,
    get_family_haplotypes_batch_response as get_family_haplotypes_batch_response,
    get_family_haplotypes_response as get_family_haplotypes_response,
    haplotype_source_rows as haplotype_source_rows,
    precompute_family_haplotype_lineage as precompute_family_haplotype_lineage,
    precompute_family_lineage_safe as precompute_family_lineage_safe,
)

logger = logging.getLogger(__name__)

VALID_BED_TYPES = {"coverage", "apcad", "apcad_pcf", "segments"}

# The track types that are read but never uploaded as a BED: an embryo's segregation table
# (``apcad_segregation``) comes from the PGT pipeline's own table, read by a package import's
# ``apcad`` dataset, and a BED holds none of what its rows mean.
READ_ONLY_BED_TYPES = {"apcad_segregation"}

# The segregation table's site groups: the heterozygous parent (2 the mother, 3 the father) and
# the other parent's homozygous allele (A alternate, B reference).
_SEGREGATION_GROUPS = frozenset({"2A", "2B", "3A", "3B"})

# The source of a track read from a BED file by ``upload_bed_data``: the single-file BED
# upload's, and a package's coverage BED's (its ``coverage`` dataset), which replace each
# other. A sample can carry other callers' tracks of the same types (WisecondorX, QDNAseq,
# HiFiCNV, a package's APCAD VCF or PCF tables): each loader replaces only its own source's
# track, so this one leaves theirs.
BED_UPLOAD_SOURCE = "web"


def validate_bed_type(bed_type: str, *, allow_haplotype: bool = False, reading: bool = False) -> None:
    """Refuse (400) a track type the request may not name: an upload names one of
    ``VALID_BED_TYPES``; a read (``reading``) also one of ``READ_ONLY_BED_TYPES``."""
    valid_types = (
        VALID_BED_TYPES
        | ({"haplotype"} if allow_haplotype else set())
        | (READ_ONLY_BED_TYPES if reading else set())
    )
    if bed_type not in valid_types:
        raise HTTPException(status_code=400, detail="Invalid bed type")


async def _decode_bed_upload(file: UploadFile) -> str:
    return await decode_upload_text(file, kind="BED")


def _upload_metadata(
    track_type: str, file: UploadFile, *, source: str, content: str | None = None
) -> str:
    metadata: dict[str, Any] = {
        "track_type": track_type,
        "source": source,
        "filename": file.filename,
        "uploaded_at": datetime.now(timezone.utc).isoformat(),
    }
    if content is not None:
        metadata[COVERAGE_CONTENT_KEY] = content
    return json.dumps(metadata)


def _storable_coordinates(start: int, end: int) -> bool:
    """Whether the interval table's UInt64 columns hold a line's start and end. A line with
    a negative coordinate, or one beyond them, is not a record and is left out: it would
    fail the insert of the whole file after the stored track was deleted."""
    return column_int(start, UINT64) is not None and column_int(end, UINT64) is not None


def _build_apcad_row(
    sample_context: SampleMetadataContext,
    parts: list[str],
    *,
    track_type: str,
    source: str,
    metadata_json: str,
) -> dict[str, Any] | None:
    if len(parts) < 6:
        return None
    chrom, start_str, end_str, record_id, value_str, origin_raw = parts[:6]
    try:
        start = int(start_str)
        end = int(end_str)
        value = float(value_str)
    except ValueError:
        return None
    if not _storable_coordinates(start, end):
        return None
    origin = {
        "paternal": "paternal",
        "maternal": "maternal",
        "pat": "paternal",
        "mat": "maternal",
        "und": "und",
    }.get(origin_raw.lower(), "und")
    return {
        "sample_id": sample_context.sample_uuid,
        "family_id": sample_context.family_uuid,
        "assembly_id": sample_context.assembly_id,
        "track_type": track_type,
        "source": source,
        "chr": normalize_chromosome(chrom),
        "start": start,
        "end": end,
        "record_id": record_id or None,
        "value": value,
        "origin": origin,
        "metadata_json": metadata_json,
    }


def _build_numeric_row(
    sample_context: SampleMetadataContext,
    track_type: str,
    parts: list[str],
    *,
    source: str,
    metadata_json: str,
) -> dict[str, Any] | None:
    if len(parts) < 4:
        return None
    chrom, start_str, end_str = parts[:3]
    try:
        start = int(start_str)
        end = int(end_str)
    except ValueError:
        return None
    if not _storable_coordinates(start, end):
        return None

    value = None
    for part in parts[3:]:
        try:
            value = float(part)
            break
        except ValueError:
            continue
    if value is None:
        return None

    return {
        "sample_id": sample_context.sample_uuid,
        "family_id": sample_context.family_uuid,
        "assembly_id": sample_context.assembly_id,
        "track_type": track_type,
        "source": source,
        "chr": normalize_chromosome(chrom),
        "start": start,
        "end": end,
        "record_id": None,
        "value": value,
        "origin": None,
        "metadata_json": metadata_json,
    }


def _bed_rows(
    sample_context: SampleMetadataContext,
    bed_type: str,
    text_value: str,
    *,
    source: str,
    metadata_json: str,
) -> Iterator[dict[str, Any]]:
    """The track rows of a BED file's text, read as they are asked for. A line that is not a
    record of ``bed_type`` is left out."""
    for line in text_value.splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.strip().split()
        row = (
            _build_apcad_row(
                sample_context, parts, track_type=bed_type, source=source, metadata_json=metadata_json
            )
            if bed_type in {"apcad", "apcad_pcf"}
            else _build_numeric_row(sample_context, bed_type, parts, source=source, metadata_json=metadata_json)
        )
        if row is not None:
            yield row


async def _forget_track_after_failed_write(
    session: AsyncSession,
    sample_context: SampleMetadataContext,
    *,
    bed_type: str,
    source: str,
) -> None:
    """Remove Postgres's record of the sample's ``bed_type`` track of ``source`` after an
    overwrite failed once it may have deleted the track's rows. The upload's transaction
    rolls back, and with it the record's delete: the record would name rows that are gone,
    which the coverage readers and the signed record read. Removed in a
    transaction of its own, after the upload's is rolled back. Best-effort: the upload's own
    error is what the caller raises, and a single-file upload's mark still marks the family."""
    try:
        await session.rollback()
        await delete_interval_track_sources(
            session,
            sample_uuid=sample_context.sample_uuid,
            track_type=bed_type,
            source=source,
        )
        await session.commit()
    except Exception:  # the upload's own error is the one raised
        # A fixed sentence: the track type is the request's, and a request's value is never
        # written into a log line.
        logger.warning(
            "Failed to remove the record of a track whose rows a failed upload may have deleted",
            exc_info=True,
        )
        with suppress(Exception):
            await session.rollback()


async def upload_bed_data(
    session: AsyncSession,
    *,
    sample_context: SampleMetadataContext,
    bed_type: str,
    file: UploadFile,
    overwrite: bool,
    record_upload: bool = False,
    source: str = BED_UPLOAD_SOURCE,
    content: str | None = None,
    uploaded_from: str | None = None,
    check_only: bool = False,
) -> dict[str, int]:
    """Store one sample's ``bed_type`` track from a BED file under ``source``, replacing
    (with ``overwrite``) the track of that type the sample has from that source. The tracks
    of other sources stay: the coverage and segments of WisecondorX, QDNAseq or
    HiFiCNV, HiFiCNV's minor allele fraction, a package's APCAD or PCF tracks.

    Without ``overwrite`` the upload is refused (409) when rows of that source's track are
    stored: read from the store, as an update reads them, not from Postgres's record of the
    track, which a failed overwrite's restore that stopped part-way can leave for rows it
    deleted. The file is read and checked whole before anything is replaced: one
    that is not text, or holds no record of ``bed_type``, is refused (400), and the stored
    track and its record stay as they were.

    ``check_only`` stops there, once the file has been decoded whole and its first record
    read, deleting and storing nothing: the check a package's dataset of one BED per sample
    makes of every sample's file before it replaces any sample's track.

    ``source`` is ``web`` (``BED_UPLOAD_SOURCE``), except for a package's ``apcad`` dataset,
    which reads a file its own reader finds no record in as a BED, into its own track
    (``APCAD_SOURCE``).

    ``content`` is what a coverage BED declares it holds: ``read_depth`` or
    ``log2_ratio``, which the single-file upload requires (``routers/bed.py``) and a package's
    coverage entry gives as its ``content`` key. Its track's record keeps it, as ``unknown``
    when the BED declares neither (``declared_coverage_content``): such a track is drawn
    without a depth or log2-ratio axis and never read as depth (``coverage_read_depth``).
    What the upload brought is recorded with it (``interval_track_upload_scope``). The other
    track types declare nothing.

    ``uploaded_from`` says where the file came from, kept in the track's record as the other
    loaders keep it (``metadata.uploaded_from``): ``web`` for the single-file upload,
    ``family_package`` for a package's dataset. The single-file upload and a package's
    coverage BED share the source ``web``, so without it the signed record could not say which
    of the two loaded a sample's coverage BED (``signed_record_sections.coverage_tracks``,
    owner decision of 2026-10-20). None records nothing.

    ``record_upload`` is for the single-file upload, which holds the family's variant-write
    locks in this transaction before it calls this (``routers/bed.py``), as a package import
    holds them for the datasets that call it: what the upload brought is recorded for the
    family, and with ``overwrite`` struck off a whole-family entry, in the transaction that
    commits its track (``record_family_upload``).

    ClickHouse has no transactions: the track this replaces is gone once deleted, and rows
    written before a failure stay. So a single-file upload marks the family before its first
    ClickHouse write, for the sample's track it brings (``mark_family_upload``): a
    process that stops after that write, or a failure after it, leaves the family marked,
    which gates its sign-out until the track has been uploaded again with ``overwrite``. The
    upload's commit removes the mark, and so does a failure before that write."""
    validate_bed_type(bed_type)
    declared = declared_coverage_content(content) if bed_type == "coverage" else None
    if not sample_context.assembly_name:
        raise HTTPException(
            status_code=400,
            detail="Could not resolve a single assembly for this sample",
        )
    if not overwrite and await count_interval_track_rows(
        sample_context.assembly_name,
        family_uuid=sample_context.family_uuid,
        sample_uuid=sample_context.sample_uuid,
        track_type=bed_type,
        source=source,
    ):
        raise HTTPException(
            status_code=409,
            detail="BED data already exists for this sample",
        )
    text_value = await _decode_bed_upload(file)
    metadata_json = _upload_metadata(bed_type, file, source=source, content=declared)
    records = _bed_rows(sample_context, bed_type, text_value, source=source, metadata_json=metadata_json)
    first = next(records, None)
    if first is None:
        raise HTTPException(status_code=400, detail="No valid BED records found")
    if check_only:
        return {}
    rows = [first, *records]
    if record_upload:
        dataset, scope = interval_track_upload_scope(
            bed_type, sample_context.sample_id, content=declared
        )
        # Before the first ClickHouse write, committed whatever becomes of this transaction;
        # before the record below too, which locks the family row this write
        # needs. An upload that cannot mark the family writes nothing.
        upload_mark = await mark_family_upload(
            family_uuid=sample_context.family_uuid, items=[(dataset, scope)]
        )
        try:
            # What the upload brings, recorded for the family before its first
            # write, in the transaction that commits its track: an upload that fails takes
            # the record with it, and a record that cannot be written stops the upload first.
            await record_family_upload(
                session,
                family_uuid=sample_context.family_uuid,
                dataset=dataset,
                scope=scope,
                overwrite=overwrite,
                mark=upload_mark,
            )
        except Exception:
            # Nothing of the track was deleted or written: the family is as it was. From the
            # first write on, a failure keeps the mark.
            await end_family_write_mark(
                session,
                family_uuid=sample_context.family_uuid,
                mark=upload_mark,
            )
            raise
    try:
        if overwrite:
            await delete_interval_tracks(
                sample_context.assembly_name,
                family_uuid=sample_context.family_uuid,
                sample_uuid=sample_context.sample_uuid,
                track_type=bed_type,
                source=source,
            )
        # The source's record goes with or without overwrite: without, none of its rows is
        # stored (the check above), so a record left would name rows that are gone.
        await delete_interval_track_sources(
            session,
            sample_uuid=sample_context.sample_uuid,
            track_type=bed_type,
            source=source,
        )
        await insert_interval_track_rows(sample_context.assembly_name, rows)
    except Exception:
        if overwrite:
            await _forget_track_after_failed_write(session, sample_context, bed_type=bed_type, source=source)
        raise
    await upsert_interval_track_source(
        session,
        sample_context=sample_context,
        track_type=bed_type,
        source=source,
        filename=file.filename or "",
        row_count=len(rows),
        metadata={
            **json.loads(metadata_json),
            # Where the file came from, in the record alone, as the other loaders keep it.
            **({"uploaded_from": uploaded_from} if uploaded_from else {}),
        },
    )
    await session.commit()
    return {"inserted": len(rows)}


async def _require_one_coverage_source(
    sample_context: SampleMetadataContext,
    *,
    bed_type: str,
    source: str | None,
    chroms: list[str],
    start: int | None,
    end: int | None,
) -> None:
    """Refuse (400) a read of coverage that names no caller (``source``) where the sample holds
    coverage of several there (TRACE-10). Their rows would come back merged, and a window
    would average them: independent measurements, a depth and log2 ratios, made one value
    that is none of them. The views always name the caller; a read where the sample holds
    one caller's coverage is answered without one."""
    if bed_type != "coverage" or source is not None or not sample_context.assembly_name:
        return
    sources = (
        await get_interval_track_sources_by_sample(
            sample_context.assembly_name,
            family_uuid=sample_context.family_uuid,
            sample_uuid_to_name={sample_context.sample_uuid: sample_context.sample_id},
            track_type="coverage",
            chromosomes=chroms,
            start=start,
            end=end,
        )
    ).get(sample_context.sample_id, [])
    if len(sources) > 1:
        raise HTTPException(
            status_code=400,
            detail=(
                f"The sample holds coverage of several callers here ({', '.join(sorted(sources))}): "
                "name one with source"
            ),
        )


# The keys of a row's ``metadata_json`` that say where the row came from rather than what its
# caller measured: never served as its details.
_ROW_PROVENANCE_KEYS = frozenset({"source", "filename", "line_no"})


def _segment_details(metadata_json: Any) -> dict[str, Any] | None:
    """A segment row's details: the values its caller gives beside it, as the import kept them
    in its ``metadata_json`` (a WisecondorX segment's z-score; a ccnv segment's z-score, call,
    expected ratio, implied fetal fraction, discordance and origin call), without the row's
    provenance. None when its caller gives none."""
    if not isinstance(metadata_json, str) or not metadata_json:
        return None
    try:
        metadata = json.loads(metadata_json)
    except ValueError:
        return None
    if not isinstance(metadata, dict):
        return None
    details = {
        str(key): value
        for key, value in metadata.items()
        if key not in _ROW_PROVENANCE_KEYS and isinstance(value, (bool, int, float, str))
    }
    return details or None


def _serialize_bed_record(track_type: str, row: dict[str, Any]) -> dict[str, Any]:
    payload = {
        "chr": row["chr"],
        "start": int(row["start"]),
        "end": int(row["end"]),
        "value": float(row["value"]) if row.get("value") is not None else None,
    }
    if track_type == "segments":
        payload["details"] = _segment_details(row.get("metadata_json"))
    if track_type in {"apcad", "apcad_pcf", "apcad_segregation"}:
        payload["origin"] = row.get("origin") or "und"
    if track_type == "apcad_segregation":
        # The site's group (2A, 2B, 3A, 3B), the last part of its record id: the view draws the
        # embryo's own allele fraction again from the stored value with it, as the PGT pipeline's
        # plots do (``family_package_track_readers._parse_segregation_row``).
        group = str(row.get("record_id") or "").rsplit(":", 1)[-1]
        payload["group"] = group if group in _SEGREGATION_GROUPS else None
    return payload


async def _fetch_bed_records(
    session: AsyncSession,
    *,
    sample_context: SampleMetadataContext,
    bed_type: str,
    chroms: list[str],
    window: int | None,
    start: int | None,
    end: int | None,
    limit: int,
    source: str | None = None,
) -> list[dict[str, Any]]:
    """Fetch BED records for one or more chromosomes using a single ClickHouse query.

    For a single chromosome, ``limit`` is applied directly in ClickHouse; for multiple
    chromosomes, rows are grouped back into requested chromosome order and capped per
    chromosome at ``limit``. Windowed coverage and APCAD delegate to their ClickHouse
    binning/downsampling helpers directly.
    """
    _ = session
    ordered: list[str] = []
    seen: set[str] = set()
    for chrom in chroms:
        chrom_clean = normalize_chromosome(chrom)
        if chrom_clean and chrom_clean not in seen:
            seen.add(chrom_clean)
            ordered.append(chrom_clean)
    if not ordered or not sample_context.assembly_name:
        return []
    await _require_one_coverage_source(
        sample_context, bed_type=bed_type, source=source, chroms=ordered, start=start, end=end
    )
    if bed_type == "coverage" and window:
        return await fetch_coverage_windows(
            sample_context.assembly_name,
            sample_uuid=sample_context.sample_uuid,
            family_uuid=sample_context.family_uuid,
            chromosomes=ordered,
            window=window,
            source=source,
            start=start,
            end=end,
            limit=limit,
        )
    if bed_type == "apcad" and window:
        return await fetch_apcad_downsampled(
            sample_context.assembly_name,
            sample_uuid=sample_context.sample_uuid,
            family_uuid=sample_context.family_uuid,
            chromosomes=ordered,
            origins=["paternal", "maternal"],
            budget=limit,
            start=start,
            end=end,
        )

    origins = ["paternal", "maternal"] if bed_type in {"apcad", "apcad_pcf"} else None
    single_chrom = len(ordered) == 1
    rows = await fetch_interval_track_rows(
        sample_context.assembly_name,
        sample_uuid=sample_context.sample_uuid,
        family_uuid=sample_context.family_uuid,
        track_type=bed_type,
        chromosomes=ordered,
        origins=origins,
        source=source,
        start=start,
        end=end,
        limit=limit if single_chrom else None,
        include_metadata=bed_type == "segments",
    )
    if single_chrom:
        return [_serialize_bed_record(bed_type, row) for row in rows]

    alias_to_chrom = requested_chromosome_by_alias(ordered)
    grouped: dict[str, list[dict[str, Any]]] = {chrom: [] for chrom in ordered}
    for row in rows:
        row_chrom = alias_to_chrom.get(normalize_chromosome(str(row.get("chr") or "")))
        if row_chrom is not None:
            grouped[row_chrom].append(row)

    records: list[dict[str, Any]] = []
    for chrom in ordered:
        chrom_rows = grouped[chrom]
        if chrom_rows:
            records.extend(_serialize_bed_record(bed_type, row) for row in chrom_rows[:limit])
    return records


async def fetch_bed_json(
    session: AsyncSession,
    *,
    sample_context: SampleMetadataContext,
    bed_type: str,
    chrom: str,
    window: int | None,
    start: int | None,
    end: int | None,
    limit: int,
    source: str | None = None,
) -> JSONResponse:
    validate_bed_type(bed_type, reading=True)
    records = await _fetch_bed_records(
        session,
        sample_context=sample_context,
        bed_type=bed_type,
        chroms=[chrom],
        window=window,
        start=start,
        end=end,
        limit=limit,
        source=source,
    )
    if not records:
        raise HTTPException(status_code=404, detail="No BED data found")
    return JSONResponse({"bed_type": bed_type, "items": records})


async def fetch_bed_batch_json(
    session: AsyncSession,
    *,
    sample_context: SampleMetadataContext,
    bed_type: str,
    chroms: list[str],
    window: int | None,
    start: int | None,
    end: int | None,
    limit: int,
    source: str | None = None,
) -> JSONResponse:
    validate_bed_type(bed_type, reading=True)
    if not chroms:
        raise HTTPException(status_code=400, detail="At least one chromosome is required")
    records = await _fetch_bed_records(
        session,
        sample_context=sample_context,
        bed_type=bed_type,
        chroms=chroms,
        window=window,
        start=start,
        end=end,
        limit=limit,
        source=source,
    )
    if not records:
        raise HTTPException(status_code=404, detail="No BED data found")
    return JSONResponse({"bed_type": bed_type, "items": records})


async def get_track_sources_by_sample(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    track_type: str,
    chromosomes: list[str],
    start: int | None = None,
    end: int | None = None,
) -> dict[str, list[str]]:
    """Sample name → the callers that have rows for ``track_type``.

    For the track types more than one caller can write, presence alone does not do:
    being told a sample "has coverage" is not enough to draw it: HiFiCNV,
    WisecondorX and QDNAseq each produce their own, and they are separate tracks.
    """

    validate_bed_type(track_type, allow_haplotype=True, reading=True)
    if not context.sample_uuid_to_name or not context.assembly_name:
        return {}
    _ = session
    return await get_interval_track_sources_by_sample(
        context.assembly_name,
        family_uuid=context.family_uuid,
        sample_uuid_to_name=context.sample_uuid_to_name,
        track_type=track_type,
        chromosomes=chromosomes,
        start=start,
        end=end,
    )


async def get_track_presence_by_sample(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    track_type: str,
    chromosomes: list[str],
    start: int | None = None,
    end: int | None = None,
) -> set[str]:
    validate_bed_type(track_type, allow_haplotype=True, reading=True)
    sample_ids = list(context.sample_uuid_to_name)
    if not sample_ids or not context.assembly_name:
        return set()
    _ = session
    return await get_interval_track_presence_by_sample(
        context.assembly_name,
        family_uuid=context.family_uuid,
        sample_uuid_to_name=context.sample_uuid_to_name,
        track_type=track_type,
        chromosomes=chromosomes,
        start=start,
        end=end,
    )
