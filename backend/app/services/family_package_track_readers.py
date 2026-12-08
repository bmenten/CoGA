"""The readers of a package's interval-track files: each data line (or bigWig interval) of
a file as the row it is stored as, None for a line left out. ``family_package_tracks`` stores
their rows; ``family_package_apcad`` reads its BEDs and tables with their line helpers."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Iterable, Iterator

from .ccnv_output import ccnv_track_rows
from .clickhouse_column_bounds import UINT64, column_int
from .data_scope import normalize_chromosome
from .family_metadata_context import SampleMetadataContext
from .family_package_common import (
    APCAD_PCF_SOURCE,
    APCAD_PCF_TRACK_TYPE,
    APCAD_SEGREGATION_TRACK_TYPE,
    APCAD_SOURCE,
    _jsonb_safe,
    _missing_scalar,
    _normalize_header_key,
)
from .vcf_fields import field_float, field_int


def _coordinate(value: Any) -> int | None:
    """A track row's start, end or position: a whole number the interval table's UInt64
    columns hold, else None, and the row is left out as malformed: a negative coordinate
    would fail the insert of the whole batch."""
    return column_int(field_int(value), UINT64)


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
        record_id = parts[3] if len(parts) > 4 and field_float(parts[3]) is None else None
        value_candidates = parts[4:] if record_id is not None else parts[3:]
        value_raw = next(
            (value for value in value_candidates if field_float(value) is not None),
            None,
        )

    start = _coordinate(start_raw)
    end = _coordinate(end_raw)
    value = field_float(value_raw)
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
            numeric_value = field_float(raw_value)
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
    value = field_float(value_raw)
    if chrom is None or start is None or end is None or value is None:
        return None

    zscore = field_float(zscore_raw)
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
    value = field_float(_pcf_value(row, "mean", "value", "seg.mean", "segment_mean"))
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
    fraction = field_float(_pcf_value(row, "raw_AF"))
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
        "qual": field_float(_pcf_value(row, "QUAL")),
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
