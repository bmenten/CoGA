"""TRGT repeat-expansion ingest, locus resolution, and facade re-exports."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import re
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import error_text
from ..core.config import settings
from .assembly_lengths import refuse_another_assembly
from .data_scope import normalize_chromosome
from .family_lock_order import lock_family_row
from .family_metadata_context import SampleMetadataContext
from .family_package_common import (
    VcfSampleColumnError,
    known_vcf_sample_ids,
    per_sample_vcf_column,
    resolve_vcf_sample_id,
)
from .family_package_records import UNSPECIFIED_ANALYSIS
from .repeat_count_units import corrected_repeat_count
from .repeat_expansion_classifier import (
    MALE_X_DISTINCT_ALLELES_NOTE,
    REPEAT_STATUS_RANK,
    _call_status,
    _classified_call,
    _distinct_allele_sizes,
    _has_triplet_interruption,
    _is_male_hemizygous_locus,
    _known_interruption_motifs,
    _male_x_allele_note,
    _motif_count_label,
    _motif_count_summary,
    _normalize_x_male_alleles,
    _reclassify_repeat_alleles,
    _review_reason,
    _with_count_unit_warnings,
    catalogue_motif_indices,
    classify_repeat_count,
    decode_repeat_upload_text,
    parse_float_list,
    parse_int_list,
    parse_mc_field,
    parse_ms_field,
    summarize_repeat_status,
)
from .repeat_expansion_queries import (
    _CALL_CATALOGUE_COLUMNS,
    _CALL_CATALOGUE_JOINS,
    get_family_repeat_expansion_table_response,
    get_sample_repeat_expansion_track_response,
)
from .repeat_expansion_seeding import (
    REPO_STRCHIVE_LOCI_PATH,
    StrchiveReleaseRefused,
    _as_text,
    _configured_strchive_loci_paths,
    _first_text,
    _json_payload,
    _load_configured_strchive_repeat_loci,
    _normalize_strchive_repeat_locus,
    _refuse_strchive_release,
    _seed_repeat_catalog_entries,
    _strchive_repeat_loci_from_payload,
    _text_list,
    _unique_texts,
    _with_strchive_pages,
    read_shipped_strchive_release,
    seed_builtin_repeat_catalog,
)
from .sex_chromosomes import grc_build, is_t2t_chm13
from .stored_values import dict_or_empty, int_or_none as _as_int, list_or_empty
from .vcf_content import contig_lengths
from .vcf_fields import parse_format, parse_info
from .vcf_header_provenance import extract_header_provenance

logger = logging.getLogger(__name__)

__all__ = [
    "MALE_X_DISTINCT_ALLELES_NOTE",
    "REPEAT_STATUS_RANK",
    "REPO_STRCHIVE_LOCI_PATH",
    "RepeatLocusLookup",
    "StrchiveReleaseRefused",
    "TrgtSampleCalls",
    "_CALL_CATALOGUE_COLUMNS",
    "_CALL_CATALOGUE_JOINS",
    "_as_text",
    "_call_status",
    "_classified_call",
    "_configured_strchive_loci_paths",
    "_distinct_allele_sizes",
    "_first_text",
    "_has_triplet_interruption",
    "_is_male_hemizygous_locus",
    "_json_payload",
    "_known_interruption_motifs",
    "_load_configured_strchive_repeat_loci",
    "_male_x_allele_note",
    "_motif_count_label",
    "_motif_count_summary",
    "_normalize_strchive_repeat_locus",
    "_normalize_x_male_alleles",
    "_reclassify_repeat_alleles",
    "_refuse_strchive_release",
    "_review_reason",
    "_seed_repeat_catalog_entries",
    "_strchive_repeat_loci_from_payload",
    "_text_list",
    "_unique_texts",
    "_with_count_unit_warnings",
    "_with_strchive_pages",
    "catalogue_motif_indices",
    "classify_repeat_count",
    "clear_sample_repeat_expansions",
    "decode_repeat_upload_text",
    "get_family_repeat_expansion_table_response",
    "get_sample_repeat_expansion_track_response",
    "ingest_family_trgt_text",
    "ingest_trgt_text",
    "parse_float_list",
    "parse_format",
    "parse_info",
    "parse_int_list",
    "parse_mc_field",
    "parse_ms_field",
    "read_shipped_strchive_release",
    "read_trgt_sample_calls",
    "seed_builtin_repeat_catalog",
    "settings",
    "store_trgt_sample_calls",
    "summarize_repeat_status",
]

# The catalogue the import resolves a call's TRID against, each row with QA's correction for it
# (repeat_count_units, CLIN-57), so the status the import stores is read from the corrected
# count as every later read reads it.
_REPEAT_LOCI_LOOKUP_SQL = text(
    """
    SELECT
        repeat_loci.locus_id,
        repeat_loci.gene,
        repeat_loci.display_name,
        repeat_loci.disease,
        repeat_loci.inheritance,
        repeat_loci.motif,
        repeat_loci.motif_index,
        repeat_loci.warning_min,
        repeat_loci.pathogenic_min,
        repeat_loci.aliases,
        repeat_loci.notes,
        repeat_loci.metadata,
        COALESCE(units.count_offset, 0) AS count_offset
    FROM repeat_loci
    LEFT JOIN repeat_locus_count_units AS units ON units.locus_id = repeat_loci.locus_id
    ORDER BY repeat_loci.locus_id
    """
)


def _coerce_locus_aliases(value: Any) -> list[str]:
    """A ``repeat_loci.aliases`` JSONB value (a list) as a list of strings for in-memory matching."""
    return [str(item) for item in list_or_empty(value) if isinstance(item, (str, int, float))]


class RepeatLocusLookup(dict[str, dict[str, Any]]):
    """The repeat catalogue for TRGT ingest: each lowercased locus_id, gene, display name and
    alias maps to the row it names (``_build_repeat_locus_lookup``).

    A name that names several STRchive loci -- the gene of a locus with several repeat tracts
    (ARX, HOXA13), or a tag several loci share -- maps to none of them. ``tracts`` lists them
    instead, and the import picks one by the call's position (``_resolve_repeat_locus``).
    """

    def __init__(self) -> None:
        super().__init__()
        self.tracts: dict[str, list[dict[str, Any]]] = {}


def _row_metadata(row: dict[str, Any]) -> dict[str, Any]:
    """A catalogue row's metadata as a dict."""
    return dict_or_empty(row.get("metadata"))


def _is_strchive_row(row: dict[str, Any]) -> bool:
    return _row_metadata(row).get("source") == "STRchive"


async def _build_repeat_locus_lookup(session: AsyncSession) -> RepeatLocusLookup:
    """Load the (small, static) repeat catalog once and index it by lowercased
    locus_id / gene / display_name / alias so TRGT ingest can resolve a locus in
    memory instead of issuing a sequential-scan SELECT per VCF line.

    On a key collision an exact field match wins in the order
    locus_id > gene > display_name > alias; within a field the first locus in
    catalog order keeps the key. This is at least as precise as the previous
    per-row ``OR ... LIMIT 1`` query, which returned an arbitrary matching row.

    Except where the rows a key names in its best field include several STRchive loci: the
    tracts of ARX or HOXA13 under the gene's name, or the loci a tag names. The first of those
    by locus_id is one tract among several, with thresholds of its own, so such a key names
    no row; its loci are in ``tracts``, for the call's position to choose. A
    built-in row and its STRchive row (``HD``: HTT and HD_HTT) are one locus, with the same
    thresholds, and keep the rule above.
    """
    result = await session.execute(_REPEAT_LOCI_LOOKUP_SQL)
    lookup = RepeatLocusLookup()
    best_priority: dict[str, int] = {}
    named: dict[str, list[dict[str, Any]]] = {}

    def _register(value: Any, priority: int, row: dict[str, Any]) -> None:
        if not isinstance(value, str) or not value:
            return
        key = value.lower()
        if key not in best_priority or priority < best_priority[key]:
            best_priority[key] = priority
            lookup[key] = row
            named[key] = [row]
        elif priority == best_priority[key] and all(other is not row for other in named[key]):
            named[key].append(row)

    for row in result.mappings().all():
        row_dict = dict(row)
        _register(row_dict.get("locus_id"), 0, row_dict)
        _register(row_dict.get("gene"), 1, row_dict)
        _register(row_dict.get("display_name"), 2, row_dict)
        for alias in _coerce_locus_aliases(row_dict.get("aliases")):
            _register(alias, 3, row_dict)
    for key, rows in named.items():
        strchive_loci = [row for row in rows if _is_strchive_row(row)]
        if len(strchive_loci) > 1:
            del lookup[key]
            lookup.tracts[key] = strchive_loci
    return lookup


# STRchive places each locus on three assemblies: GRCh38 (start_hg38/stop_hg38), GRCh37
# (_hg19) and T2T-CHM13v2.0 (_t2t). Another assembly has no STRchive coordinates.
_STRCHIVE_SUFFIX_OF_BUILD = {"GRCh38": "hg38", "GRCh37": "hg19"}


def _strchive_coordinates_of(assembly_name: str | None) -> str | None:
    """The suffix of STRchive's coordinates on this assembly, or None.

    The assembly is read by the rules the rest of the backend reads it by: ``grc_build`` for
    GRCh38 and GRCh37, ``is_t2t_chm13`` for T2T-CHM13v2.0 under any of its names."""
    build = grc_build(assembly_name)
    if build is not None:
        return _STRCHIVE_SUFFIX_OF_BUILD[build]
    if is_t2t_chm13(assembly_name):
        return "t2t"
    return None


def _strchive_locus_span(row: dict[str, Any], suffix: str) -> tuple[str, int, int] | None:
    """A STRchive locus's chromosome, start and stop on an assembly, or None."""
    metadata = _row_metadata(row)
    raw = metadata.get("raw")
    entry = raw if isinstance(raw, dict) else metadata
    chrom = _as_text(entry.get("chrom"))
    start = _as_int(entry.get(f"start_{suffix}"))
    stop = _as_int(entry.get(f"stop_{suffix}"))
    if not chrom or start is None or stop is None:
        return None
    return normalize_chromosome(chrom).upper(), start, stop


def _resolve_repeat_locus(
    locus_lookup: RepeatLocusLookup,
    trid: str | None,
    *,
    chrom: str,
    start: int,
    end: int,
    assembly_name: str | None,
) -> tuple[dict[str, Any] | None, str | None]:
    """The catalogue row that classifies a call, or None; and why none, where its TRID names
    several STRchive loci.

    A TRID names one row, or none. The gene of a locus with several repeat tracts (ARX,
    HOXA13) names each tract (``RepeatLocusLookup.tracts``): the call's region picks the one
    it overlaps on the family's assembly (the owner's decision of 2026-10-14). If it
    overlaps none of them, or several, or the assembly has no STRchive coordinates, no row
    classifies the call: it reads *not assessed*, never by another tract's thresholds, and
    the reason says why.
    """
    if not trid:
        return None, None
    tracts = locus_lookup.tracts.get(trid.lower())
    if not tracts:
        return locus_lookup.get(trid.lower()), None

    named = (
        f"TRID {trid} names {len(tracts)} STRchive loci "
        f"({', '.join(str(row.get('locus_id')) for row in tracts)})"
    )
    suffix = _strchive_coordinates_of(assembly_name)
    if suffix is None:
        where = f"on {assembly_name}" if assembly_name else "without the family's assembly"
        return None, f"{named}, and STRchive gives no coordinates {where}, so none of their thresholds applies."
    call_chrom = normalize_chromosome(chrom).upper()
    overlapping = [
        row
        for row in tracts
        if (span := _strchive_locus_span(row, suffix)) is not None
        and span[0] == call_chrom
        and span[1] <= end
        and start <= span[2]
    ]
    if len(overlapping) == 1:
        return overlapping[0], None
    region = f"{chrom}:{start}-{end}"
    if not overlapping:
        return None, (
            f"{named}, and the call's region, {region}, overlaps none of them, so none of their "
            "thresholds applies."
        )
    return None, (
        f"{named}, and the call's region, {region}, overlaps {len(overlapping)} of them "
        f"({', '.join(str(row.get('locus_id')) for row in overlapping)}), so none of their "
        "thresholds applies."
    )


def _fallback_locus_document(trid: str, motifs: list[str]) -> dict[str, Any]:
    motif = motifs[0] if motifs else None
    return {
        "locus_id": trid or "UNKNOWN",
        "gene": trid or "UNKNOWN",
        "display_name": trid or "UNKNOWN",
        "disease": trid or "Uncatalogued repeat locus",
        "inheritance": None,
        "motif": motif,
        "motif_index": 0,
        "warning_min": None,
        "pathogenic_min": None,
        "aliases": [],
        "notes": "No catalog thresholds available",
    }


async def clear_sample_repeat_expansions(
    session: AsyncSession,
    *,
    sample_uuid: str,
) -> None:
    await session.execute(
        text(
            """
            DELETE FROM repeat_expansions
            WHERE sample_id = CAST(:sample_id AS uuid)
              AND source = 'trgt'
            """
        ),
        {"sample_id": sample_uuid},
    )


_INSERT_REPEAT_EXPANSION_SQL = text(
    """
    INSERT INTO repeat_expansions (
        sample_id,
        family_id,
        assembly_id,
        source,
        locus_id,
        gene,
        display_name,
        disease,
        inheritance,
        chr,
        start,
        "end",
        motif,
        motifs,
        motif_index,
        genotype,
        allele_count,
        alleles,
        warning_min,
        pathogenic_min,
        status,
        metadata,
        uploaded_at
    )
    VALUES (
        CAST(:sample_id AS uuid),
        CAST(:family_id AS uuid),
        CAST(:assembly_id AS uuid),
        :source,
        :locus_id,
        :gene,
        :display_name,
        :disease,
        :inheritance,
        :chr,
        :start,
        :end,
        :motif,
        CAST(:motifs_json AS jsonb),
        :motif_index,
        :genotype,
        :allele_count,
        CAST(:alleles_json AS jsonb),
        :warning_min,
        :pathogenic_min,
        :status,
        CAST(:metadata_json AS jsonb),
        :uploaded_at
    )
    """
)

# Bound to keep a single executemany statement reasonable for genome-wide catalogs.
_REPEAT_EXPANSION_INSERT_CHUNK = 500


async def _insert_repeat_expansion_batch(
    session: AsyncSession, records: list[dict[str, Any]]
) -> None:
    """Insert TRGT records with one batched (executemany) statement per chunk,
    instead of one round-trip per VCF line."""
    for start in range(0, len(records), _REPEAT_EXPANSION_INSERT_CHUNK):
        chunk = records[start : start + _REPEAT_EXPANSION_INSERT_CHUNK]
        if chunk:
            await session.execute(_INSERT_REPEAT_EXPANSION_SQL, chunk)


# The largest position a TRGT record may name: a chromosome's, which 32 bits count.
_TRGT_POSITION_MAX = 2**32 - 1


def _trgt_position(value: Any) -> int:
    """A TRGT record's position (``POS``, ``END``) as the whole number it writes; ValueError
    for any other value, a fraction or one no chromosome reaches among them."""
    text_value = str(value).strip()
    if not re.fullmatch(r"[0-9]+", text_value) or int(text_value) > _TRGT_POSITION_MAX:
        raise ValueError(f"{text_value!r} is no chromosome position")
    return int(text_value)


def _trgt_record(line_number: int, *, chrom: str, pos: str, **fields: Any) -> dict[str, Any]:
    """``_build_trgt_insert_params`` for the record on ``line_number``, refused (400) when a
    value it reads as a number is none. The file is refused before any stored call is
    deleted."""
    try:
        return _build_trgt_insert_params(chrom=chrom, pos=pos, **fields)
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            # The line, not its value: a malformed value can be of any length.
            detail=(
                f"TRGT VCF line {line_number} holds a value that cannot be read where a number "
                "is expected; nothing was stored"
            ),
        ) from exc


def _build_trgt_insert_params(
    *,
    sample_context: SampleMetadataContext,
    locus_lookup: RepeatLocusLookup,
    chrom: str,
    pos: str,
    ref: str,
    info_field: str,
    format_field: str,
    sample_field: str,
    header_sample: str,
    metadata: dict[str, Any],
) -> dict[str, Any]:
    info = parse_info(info_field)
    sample_values = parse_format(format_field, sample_field)

    trid = info.get("TRID") or header_sample
    start_position = _trgt_position(pos)
    end = _trgt_position(info.get("END", start_position + len(ref) - 1))
    motifs = [item for item in info.get("MOTIFS", "").split(",") if item]
    locus_document, locus_not_resolved = _resolve_repeat_locus(
        locus_lookup,
        trid,
        chrom=chrom,
        start=start_position,
        end=end,
        assembly_name=sample_context.assembly_name,
    )
    if locus_document is None:
        locus_document = _fallback_locus_document(trid, motifs)

    allele_bp_lengths = parse_int_list(sample_values.get("AL"))
    allele_length_ranges = (
        []
        if sample_values.get("ALLR") in (None, "", ".")
        else [None if item in ("", ".") else item for item in sample_values.get("ALLR", "").split(",")]
    )
    allele_support = parse_int_list(sample_values.get("SD"))
    allele_purity = parse_float_list(sample_values.get("AP"))
    allele_methylation = parse_float_list(sample_values.get("AM"))
    motif_copy_counts = parse_mc_field(sample_values.get("MC"))
    motif_spans = parse_ms_field(sample_values.get("MS"), motifs)
    catalog_motif = _as_text(locus_document.get("motif"))
    # The motifs whose counts make the repeat's count: the catalogue's motif in each rotation
    # the call lists, else the row's own index.
    counted_motifs = catalogue_motif_indices(catalog_motif, motifs) or [
        int(locus_document.get("motif_index") or 0)
    ]
    motif_index = counted_motifs[0]
    warning_min = locus_document.get("warning_min")
    pathogenic_min = locus_document.get("pathogenic_min")
    locus_metadata = locus_document.get("metadata")
    if not isinstance(locus_metadata, dict):
        locus_metadata = {}
    # QA's correction for the catalogue row (CLIN-57): the stored allele keeps TRGT's count, and
    # its status is read from the corrected count, as every later read reads it.
    count_offset = _as_int(locus_document.get("count_offset")) or 0
    interruption_motifs = _known_interruption_motifs(locus_document)

    alleles: list[dict[str, Any]] = []
    allele_total = max(
        len(allele_bp_lengths),
        len(allele_length_ranges),
        len(allele_support),
        len(allele_purity),
        len(allele_methylation),
        len(motif_copy_counts),
    )
    for index in range(allele_total):
        repeat_count = None
        allele_motif_counts = motif_copy_counts[index] if index < len(motif_copy_counts) else []
        counted_values = [
            count
            for motif in counted_motifs
            if motif < len(allele_motif_counts) and (count := allele_motif_counts[motif]) is not None
        ]
        bp_length = allele_bp_lengths[index] if index < len(allele_bp_lengths) else None
        if counted_values:
            repeat_count = sum(counted_values)
        elif (
            not any(count is not None for count in allele_motif_counts)
            and bp_length is not None
            and locus_document.get("motif")
        ):
            motif = str(locus_document["motif"])
            if motif and set(motif) != {"N"}:
                repeat_count = max(
                    int(round(bp_length / max(len(motif), 1))),
                    0,
                )
        status = classify_repeat_count(
            corrected_repeat_count(repeat_count, count_offset),
            warning_min,
            pathogenic_min,
            benign_min=_as_int(locus_metadata.get("benign_min")),
            benign_max=_as_int(locus_metadata.get("benign_max")),
            pathogenic_max=_as_int(locus_metadata.get("pathogenic_max")),
            premutation_min=_as_int(locus_metadata.get("premutation_min")),
        )
        motif_counts = (
            _motif_count_summary(motifs, motif_copy_counts[index])
            if index < len(motif_copy_counts)
            else []
        )
        interrupted = _has_triplet_interruption(
            motif_counts=motif_counts,
            canonical_motif=catalog_motif or (motifs[motif_index] if motif_index < len(motifs) else None),
            interruption_motifs=interruption_motifs,
        )
        interruption_label = _motif_count_label(motif_counts)
        if interrupted and not interruption_label:
            interruption_parts = [
                f"{item['motif']} {item['count']}"
                for item in motif_counts
                if str(item.get("motif", "")).upper() in interruption_motifs
                and int(item.get("count") or 0) > 0
            ]
            interruption_label = " + ".join(interruption_parts) if interruption_parts else None
        alleles.append(
            {
                "repeat_count": repeat_count,
                "bp_length": allele_bp_lengths[index] if index < len(allele_bp_lengths) else None,
                "length_range": allele_length_ranges[index] if index < len(allele_length_ranges) else None,
                "support_reads": allele_support[index] if index < len(allele_support) else None,
                "purity": allele_purity[index] if index < len(allele_purity) else None,
                "methylation": allele_methylation[index] if index < len(allele_methylation) else None,
                "motif_counts": motif_counts,
                "motif_spans": motif_spans[index] if index < len(motif_spans) else [],
                "interrupted": interrupted,
                "interruption_label": interruption_label,
                "status": status,
            }
        )

    alleles = _normalize_x_male_alleles(
        alleles,
        sex=sample_context.sex,
        chrom=chrom,
        position=start_position,
        assembly_name=sample_context.assembly_name,
    )
    if not alleles:
        alleles = [{"status": "unknown"}]

    status = _call_status(
        alleles,
        note=_male_x_allele_note(
            alleles,
            sex=sample_context.sex,
            chrom=chrom,
            position=start_position,
            assembly_name=sample_context.assembly_name,
        ),
    )
    genotype = sample_values.get("GT", "./.")
    return {
        "sample_id": sample_context.sample_uuid,
        "family_id": sample_context.family_uuid,
        "assembly_id": sample_context.assembly_id,
        "source": "trgt",
        "locus_id": locus_document.get("locus_id") or trid,
        "gene": locus_document.get("gene") or trid,
        "display_name": locus_document.get("display_name") or trid,
        "disease": locus_document.get("disease") or trid,
        "inheritance": locus_document.get("inheritance"),
        "chr": normalize_chromosome(chrom),
        "start": start_position,
        "end": end,
        "motif": locus_document.get("motif") or (motifs[0] if motifs else None),
        "motifs_json": _json_payload(motifs),
        "motif_index": motif_index,
        "genotype": genotype,
        "allele_count": len(alleles),
        "alleles_json": _json_payload(alleles),
        "warning_min": warning_min,
        "pathogenic_min": pathogenic_min,
        "status": status,
        "metadata_json": _json_payload(
            {
                **metadata,
                "trid": trid,
                "motifs": motifs,
                "vcf_sample": header_sample,
                "raw_format": sample_values,
                # Why the call's TRID, naming several STRchive loci, classified it by none:
                # the family table shows it with the call.
                **({"locus_not_resolved": locus_not_resolved} if locus_not_resolved else {}),
            }
        ),
        "uploaded_at": datetime.now(timezone.utc),
    }


async def _update_sample_repeat_file(
    session: AsyncSession,
    *,
    sample_uuid: str,
    filename: str,
) -> None:
    await session.execute(
        text(
            """
            UPDATE samples
            SET metadata = jsonb_set(
                COALESCE(metadata, '{}'::jsonb),
                '{repeat_files,trgt}',
                to_jsonb(CAST(:filename AS text)),
                true
            )
            WHERE id = CAST(:sample_id AS uuid)
            """
        ),
        {
            "sample_id": sample_uuid,
            "filename": filename,
        },
    )


# A TRGT VCF holds a record for every locus of the catalogue TRGT genotyped, a no-call
# included, so one without a record for a sample is no result for it: a header alone, a
# file cut short before its records, or nothing at all.
NO_TRGT_RECORDS = "No valid TRGT records found"


@dataclass(frozen=True)
class TrgtSampleCalls:
    """One sample's TRGT calls as ``read_trgt_sample_calls`` read them from its file, each
    built as it is stored, before anything is written."""

    records: list[dict[str, Any]]
    processed: int
    header_lines: list[str]


async def read_trgt_sample_calls(
    session: AsyncSession,
    *,
    sample_context: SampleMetadataContext,
    text_value: str,
    metadata: dict[str, Any],
    declared: str | None = None,
) -> TrgtSampleCalls:
    """One sample's TRGT calls, read from that sample's column of ``text_value`` and built
    as they are stored. Nothing is written: the caller deletes the calls they replace only
    after this read, so a file it refuses leaves them as they were.

    The column is chosen by ``per_sample_vcf_column`` (``declared`` is a package entry's
    ``vcf_sample``): a file with no column for the sample, or whose column names another
    sample, is refused (400). So is a file with no record for the sample, which would
    replace the sample's calls with none.
    """
    lines = text_value.splitlines()
    header_samples: list[str] = []
    # The meta-information lines before the #CHROM line: the caller's version is in them.
    header_lines: list[str] = []
    in_header = True
    sample_column = 0
    processed = 0
    locus_lookup = await _build_repeat_locus_lookup(session)
    insert_records: list[dict[str, Any]] = []

    for line_number, line in enumerate(lines, 1):
        if line.startswith("#CHROM"):
            in_header = False
            refuse_another_assembly(
                contig_lengths(header_lines), sample_context.assembly_name, label="The TRGT VCF"
            )
            header_samples = line.strip().split("\t")[9:]
            if header_samples:
                # Decided before any row is written: a refused file leaves the stored
                # calls as they were.
                try:
                    sample_column = per_sample_vcf_column(
                        header_samples,
                        target_sample_id=sample_context.sample_id,
                        known_sample_ids=await known_vcf_sample_ids(
                            session,
                            family_uuid=sample_context.family_uuid,
                            header_samples=header_samples,
                        ),
                        declared=declared,
                        label="TRGT VCF",
                        remedy="Upload this sample's own file.",
                    )
                except VcfSampleColumnError as exc:
                    raise HTTPException(status_code=400, detail=error_text(exc)) from exc
            continue
        if not line or line.startswith("#"):
            if in_header and line.startswith("##"):
                header_lines.append(line)
            continue
        in_header = False

        fields = line.rstrip().split("\t")
        if len(fields) < 10:
            continue
        if not header_samples:
            raise HTTPException(status_code=400, detail="TRGT VCF header is missing a sample column")

        sample_fields = fields[9:]
        if sample_column >= len(sample_fields):
            continue
        processed += 1
        chrom, pos, _vid, ref, _alt, _qual, _filter, info_field, format_field = fields[:9]
        insert_records.append(
            _trgt_record(
                line_number,
                sample_context=sample_context,
                locus_lookup=locus_lookup,
                chrom=chrom,
                pos=pos,
                ref=ref,
                info_field=info_field,
                format_field=format_field,
                sample_field=sample_fields[sample_column],
                header_sample=header_samples[sample_column],
                metadata=metadata,
            )
        )

    if not insert_records:
        raise HTTPException(status_code=400, detail=NO_TRGT_RECORDS)
    return TrgtSampleCalls(records=insert_records, processed=processed, header_lines=header_lines)


async def store_trgt_sample_calls(
    session: AsyncSession,
    *,
    sample_context: SampleMetadataContext,
    calls: TrgtSampleCalls,
    metadata: dict[str, Any],
    analysis: str = UNSPECIFIED_ANALYSIS,
) -> dict[str, int | str]:
    """Store the calls ``read_trgt_sample_calls`` read, record the file on the sample and
    the caller's version in the annotation manifest of ``analysis`` (a package import's;
    a single-file upload belongs to none), and commit."""
    await _insert_repeat_expansion_batch(session, calls.records)
    await _update_sample_repeat_file(
        session,
        sample_uuid=sample_context.sample_uuid,
        filename=metadata.get("filename") or "uploaded.vcf",
    )
    # Capture the TRGT caller version into the analysis's annotation manifest, as the
    # family-level path does. Long-read packages take this per-sample route (the
    # pipeline writes no joint TRGT VCF), so without it the repeat caller's version
    # would be missing from every long-read family's provenance record.
    from .annotation_manifest_service import merge_vcf_header_provenance

    await merge_vcf_header_provenance(
        session,
        family_uuid=sample_context.family_uuid,
        assembly_id=sample_context.assembly_id,
        modules=extract_header_provenance(calls.header_lines, modality="repeats").as_modules(),
        analysis=analysis,
        modality="repeats",
    )
    await session.commit()
    return {
        "processed": calls.processed,
        "inserted": len(calls.records),
        "source_format": "trgt",
    }


async def ingest_trgt_text(
    session: AsyncSession,
    *,
    sample_context: SampleMetadataContext,
    text_value: str,
    metadata: dict[str, Any],
    declared: str | None = None,
    replace: bool = False,
    analysis: str = UNSPECIFIED_ANALYSIS,
) -> dict[str, int | str]:
    """One sample's TRGT calls, read from that sample's column of ``text_value``
    (``read_trgt_sample_calls``) and stored, the caller's version in the annotation manifest
    of ``analysis``. With ``replace`` the sample's stored TRGT calls are deleted once the file
    has been read: a file that is refused leaves them as they were."""
    calls = await read_trgt_sample_calls(
        session,
        sample_context=sample_context,
        text_value=text_value,
        metadata=metadata,
        declared=declared,
    )
    if replace:
        await clear_sample_repeat_expansions(session, sample_uuid=sample_context.sample_uuid)
    return await store_trgt_sample_calls(
        session, sample_context=sample_context, calls=calls, metadata=metadata, analysis=analysis
    )


async def ingest_family_trgt_text(
    session: AsyncSession,
    *,
    sample_contexts: dict[str, SampleMetadataContext],
    text_value: str,
    metadata: dict[str, Any],
    analysis: str = UNSPECIFIED_ANALYSIS,
) -> dict[str, int | str]:
    """The TRGT calls of every family sample a column of the family VCF ``text_value``
    names, each sample's in place of its stored TRGT calls, the caller's version in the
    annotation manifest of ``analysis``. The whole file is read before
    any of them is deleted: a file none of whose columns names a family sample, or with no
    record for a sample it names, is refused (400) with the stored calls as they were."""
    lines = text_value.splitlines()
    header_samples: list[str] = []
    matched_samples: dict[str, SampleMetadataContext] = {}
    inserted = 0
    processed = 0
    locus_lookup = await _build_repeat_locus_lookup(session)
    insert_records: list[dict[str, Any]] = []

    for line_number, line in enumerate(lines, 1):
        if line.startswith("#CHROM"):
            header_samples = line.strip().split("\t")[9:]
            matched_samples = {}
            for sample_name in header_samples:
                # TRGT names the column after its input alignment ("HG002_sort"), so an
                # exact match is not enough; resolve through the shared alias rules.
                resolved = resolve_vcf_sample_id(sample_name, set(sample_contexts))
                if resolved is not None:
                    matched_samples[sample_name] = sample_contexts[resolved]
            if not matched_samples:
                # Inserting zero rows here would report "imported" with no repeat call.
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "TRGT VCF sample column(s) "
                        f"{header_samples} match no sample in this family"
                    ),
                )
            continue
        if not line or line.startswith("#"):
            continue

        fields = line.rstrip().split("\t")
        if len(fields) < 10:
            continue
        if not header_samples:
            raise HTTPException(status_code=400, detail="TRGT VCF header is missing sample columns")

        processed += 1
        chrom, pos, _vid, ref, _alt, _qual, _filter, info_field, format_field = fields[:9]
        sample_fields = fields[9:]
        for header_sample, sample_field in zip(header_samples, sample_fields):
            sample_context = matched_samples.get(header_sample)
            if sample_context is None:
                continue
            insert_records.append(
                _trgt_record(
                    line_number,
                    sample_context=sample_context,
                    locus_lookup=locus_lookup,
                    chrom=chrom,
                    pos=pos,
                    ref=ref,
                    info_field=info_field,
                    format_field=format_field,
                    sample_field=sample_field,
                    header_sample=header_sample,
                    metadata=metadata,
                )
            )
            inserted += 1

    with_records = {str(record["sample_id"]) for record in insert_records}
    without_records = sorted(
        {
            sample_context.sample_id
            for sample_context in matched_samples.values()
            if sample_context.sample_uuid not in with_records
        }
    )
    if not insert_records or without_records:
        raise HTTPException(
            status_code=400,
            detail=NO_TRGT_RECORDS + (f" for {', '.join(without_records)}" if without_records else ""),
        )
    family_sample = next(iter(matched_samples.values()))
    await lock_family_row(session, family_sample.family_uuid)
    # Only now, the file read whole: a refused file leaves every sample's calls as stored.
    for sample_context in matched_samples.values():
        await clear_sample_repeat_expansions(
            session,
            sample_uuid=sample_context.sample_uuid,
        )
    await _insert_repeat_expansion_batch(session, insert_records)
    filename = metadata.get("filename") or "family.trgt.vcf"
    for sample_context in matched_samples.values():
        await _update_sample_repeat_file(
            session,
            sample_uuid=sample_context.sample_uuid,
            filename=filename,
        )
    # Capture the TRGT caller version (and any tool versions in the header) into
    # the analysis's annotation manifest (best-effort; joins this transaction).
    from .annotation_manifest_service import merge_vcf_header_provenance

    await merge_vcf_header_provenance(
        session,
        family_uuid=family_sample.family_uuid,
        assembly_id=family_sample.assembly_id,
        modules=extract_header_provenance(lines, modality="repeats").as_modules(),
        analysis=analysis,
        modality="repeats",
    )
    await session.commit()
    return {
        "processed": processed,
        "inserted": inserted,
        "samples": len(matched_samples),
        "source_format": "trgt_family",
    }
