"""A package's APCAD files: a VCF of an embryo's (or a family's) sites, a BED or a table,
stored as the samples' ``apcad`` track, source ``apcad``. Unlike the other tracks
(``family_package_tracks``), one file can replace the tracks of several samples."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any, Awaitable, Callable, Iterable, Iterator, NamedTuple

from sqlalchemy.ext.asyncio import AsyncSession

from .clickhouse_interval_tracks import upsert_interval_track_source
from .data_scope import normalize_chromosome
from .family_metadata_context import SampleMetadataContext
from .family_package_common import (
    APCAD_SOURCE,
    ImportRefused,
    ParsedPed,
    _is_vcf_file,
    _jsonb_safe,
    _missing_scalar,
    _normalize_header_key,
    _open_package_text,
    whole_package_text_handle,
)
from .family_package_track_readers import (
    _coordinate,
    _looks_like_interval_header,
    _normalized_header_map,
    _normalized_header_value,
    _split_delimited_line,
)
from .family_package_tracks import (
    INTERVAL_INSERT_BATCH_ROWS,
    EmptyTrackFileError,
    _delete_sample_interval_source,
    _first_stored_row,
    _insert_interval_track_rows,
    _store_track_rows,
)
from .import_progress import bytes_read_on_disk, file_size, read_stats
from .variant_upload_files import _in_worker_thread
from .vcf_fields import field_float, field_int, parse_format, parse_info

# How often an APCAD VCF's import reports the bytes it has read, in records.
APCAD_PROGRESS_RECORDS = 50_000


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
        parsed = field_float(item)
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
    value = field_float(value_raw)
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
        while (step := await _in_worker_thread(next, steps, None)) is not None:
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
        found, any_record = await _in_worker_thread(
            _apcad_vcf_samples_with_values,
            path,
            sample_contexts=sample_contexts,
            selected_sample_id=selected_sample_id,
            selected_vcf_sample=selected_vcf_sample,
        )
        if not any_record and selected_sample_id is not None:
            return {}
    else:
        holds_a_row = await _in_worker_thread(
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
