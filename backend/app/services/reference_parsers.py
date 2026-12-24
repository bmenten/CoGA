"""Pure parsers and typed dataset loaders for tabular reference datasets.

Each supported dataset type (``cytobands``, ``genes``, ``blacklist``,
``clinical_cnvs``, ``segmental_duplications``, ``dgv``) registers a single
:class:`ReferenceDatasetLoader` entry specifying its count SQL, delete SQL,
and load callable. Unknown dataset keys fail fast with HTTP 400 rather than
falling through to a default branch.
"""

from __future__ import annotations

import csv
from collections import Counter
from collections.abc import Awaitable, Callable, Iterable, Iterator
from dataclasses import dataclass
import io
import json
from typing import Any, Literal
from uuid import UUID, uuid5

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.html_sanitize import sanitize_reference_html
from .data_scope import normalize_chromosome

ReferenceDatasetType = Literal[
    "cytobands", "genes", "blacklist", "clinical_cnvs", "segmental_duplications", "dgv"
]

# Named-column aliases for header-aware clinical CNV ingestion. Lets the loader
# accept the knowledgebase builder's TSV (chromosome/syndrome_name/clinical_description/...)
# directly, in addition to the positional bedDetail/simplified formats.
_CLINICAL_CNV_FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "chr": ("chr", "chrom", "chromosome"),
    "start": ("start", "begin"),
    "end": ("end", "stop"),
    "label": ("label", "name", "syndrome_name", "region_name", "syndrome"),
    "type": ("type", "cnv_type", "variant_type"),
    "omim_id": ("omim_id", "omim"),
    "omim_title": ("omim_title",),
    "decipher_id": ("decipher_id", "decipher"),
    "description": ("description", "clinical_description"),
    "cytoband": ("cytoband", "cyto_band", "cytogenetic_location"),
    "source_id": ("source_id", "isca_id", "isca"),
    "orpha_id": ("orpha_id", "orphanet_id", "orpha"),
    "orpha_name": ("orpha_name", "orphanet_name"),
    "details_html": ("details_html", "details"),
    "source": ("source",),
    "source_detail": ("source_url", "clingen_url", "source_detail"),
    "clinvar_loss": ("clinvar_pathogenic_loss_count", "clinvar_loss_count"),
    "clinvar_gain": ("clinvar_pathogenic_gain_count", "clinvar_gain_count"),
    "clinvar_accessions": ("clinvar_pathogenic_accessions", "clinvar_accessions"),
    "hi_score": ("hi_score",),
    "ts_score": ("ts_score",),
}

# A region's ID is made from its place and name, so a reload gives the same region the same ID:
# a signed record holds it, and a reload that changes nothing must not read as a change of it.
_CLINICAL_CNV_IDS = UUID("0b8a3c1e-6d52-4f0f-9a57-3f7c2f1d8e64")
# The knowledgebase's source of a ClinGen recurrent CNV region (scripts/clinical_cnv_knowledgebase.py).
CLINGEN_RECURRENT_CNV_SOURCE = "ClinGen recurrent CNV"

# DGV is huge (~2M variants for hg38), so rows are inserted in bounded batches
# rather than one giant statement to keep memory and statement size in check.
_DGV_INSERT_CHUNK = 20000
_DGV_GAIN_TOKENS = ("gain", "duplication", "insertion", "tandem")
_DGV_LOSS_TOKENS = ("loss", "deletion")


def _reader_from_text(text_value: str) -> Iterable[list[str]]:
    return csv.reader(io.StringIO(text_value), delimiter="\t")


def _is_interval_header_row(row: list[str]) -> bool:
    return len(row) >= 3 and row[0].strip().lower() in {"chrom", "chr"} and row[1].strip().lower() == "start"


def _is_black_rgb(value: str | None) -> bool:
    if value is None:
        return False
    rgb_text = value.strip().replace(" ", "")
    return rgb_text in {"0", "0,0,0"}


def _clinvar_count(value: str | None) -> int | None:
    """A knowledgebase ClinVar count, or None when the file records none."""
    if value is None:
        return None
    try:
        return max(int(float(value)), 0)
    except ValueError:
        return None


def _clingen_dosage_score(value: str | None) -> tuple[int | None, bool]:
    """A region's ClinGen dosage score, None where it has none, and whether its records disagree.
    The knowledgebase joins the scores of records it merges with ``;``: records that disagree give no
    score, as none can be read from them."""
    scores = {part.strip() for part in (value or "").split(";") if part.strip()}
    if len(scores) > 1:
        return None, True
    try:
        return int(float("".join(scores))), False
    except ValueError:
        return None, False


def _is_recurrent_cnv_source(value: str | None) -> bool:
    """Whether a knowledgebase record's sources (joined with ``;``) name ClinGen's recurrent CNV
    regions."""
    return CLINGEN_RECURRENT_CNV_SOURCE in {part.strip() for part in (value or "").split(";")}


def _clinvar_accessions(value: str | None) -> list[str]:
    return [part.strip() for part in (value or "").split(";") if part.strip()]


def _clinical_cnv_header_index(row: list[str]) -> dict[str, int] | None:
    """Return field->column index if ``row`` looks like a named CNV header, else None."""
    normalized: dict[str, int] = {}
    for idx, cell in enumerate(row):
        key = str(cell or "").strip().lstrip("#").strip().lower()
        if key and key not in normalized:
            normalized[key] = idx
    field_index: dict[str, int] = {}
    for field, aliases in _CLINICAL_CNV_FIELD_ALIASES.items():
        for alias in aliases:
            if alias in normalized:
                field_index[field] = normalized[alias]
                break
    if all(field in field_index for field in ("chr", "start", "end")):
        return field_index
    return None


def dgv_variant_class(subtype: str | None, variant_type: str | None = None) -> str:
    """Normalize a DGV variantsubtype into a colour bucket: gain / loss / mixed / other."""
    haystack = f"{subtype or ''} {variant_type or ''}".lower()
    has_gain = any(token in haystack for token in _DGV_GAIN_TOKENS)
    has_loss = any(token in haystack for token in _DGV_LOSS_TOKENS)
    if (has_gain and has_loss) or "complex" in haystack:
        return "mixed"
    if has_loss:
        return "loss"
    if has_gain:
        return "gain"
    return "other"


def _opt_int(value: str | None) -> int | None:
    value = (value or "").strip()
    if not value:
        return None
    try:
        return int(float(value))
    except ValueError:
        return None


def _opt_float(value: str | None) -> float | None:
    value = (value or "").strip()
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def parse_dgv_row(
    row: list[str],
    *,
    header_index: dict[str, int] | None,
    assembly_id: str,
) -> dict[str, Any] | None:
    """Build a ``dgv_variants`` insert dict from one TSV row, or None to skip it.

    Columns are resolved by header name when a header is present, otherwise by
    the fixed DGV column order (variantaccession, chr, start, end, varianttype,
    variantsubtype, reference, ..., frequency, samplesize, observedgains,
    observedlosses).
    """

    def col(name: str, pos: int) -> str:
        idx = header_index.get(name) if header_index is not None else pos
        if idx is None or idx >= len(row):
            return ""
        return row[idx].strip()

    chrom = col("chr", 1)
    start_raw = col("start", 2)
    end_raw = col("end", 3)
    if not chrom or not start_raw or not end_raw:
        return None
    try:
        start_i = int(start_raw.replace(",", ""))
        end_i = int(end_raw.replace(",", ""))
    except ValueError:
        return None
    if end_i < start_i:
        start_i, end_i = end_i, start_i

    subtype = col("variantsubtype", 5) or None
    variant_type = col("varianttype", 4) or None
    return {
        "assembly_id": assembly_id,
        "chr": normalize_chromosome(chrom),
        "start": start_i,
        "end": end_i,
        "accession": col("variantaccession", 0) or None,
        "variant_type": variant_type,
        "variant_subtype": subtype,
        "variant_class": dgv_variant_class(subtype, variant_type),
        "frequency": _opt_float(col("frequency", 13)),
        "observed_gains": _opt_int(col("observedgains", 15)),
        "observed_losses": _opt_int(col("observedlosses", 16)),
        "sample_size": _opt_int(col("samplesize", 14)),
        "source": col("reference", 6) or None,
    }


async def insert_dgv_batch(session: AsyncSession, rows: list[dict[str, Any]]) -> None:
    await session.execute(
        text(
            """
            INSERT INTO dgv_variants (
                assembly_id, chr, start, "end", accession, variant_type,
                variant_subtype, variant_class, frequency, observed_gains,
                observed_losses, sample_size, source
            )
            VALUES (
                CAST(:assembly_id AS uuid), :chr, :start, :end, :accession, :variant_type,
                :variant_subtype, :variant_class, :frequency, :observed_gains,
                :observed_losses, :sample_size, :source
            )
            """
        ),
        rows,
    )


def parse_cytoband_rows(text_value: str, *, assembly_id: str) -> list[dict[str, Any]]:
    chromosomes: dict[str, dict[str, Any]] = {}
    for row in _reader_from_text(text_value):
        if len(row) < 5 or row[0].startswith("#"):
            continue
        chrom, start, end, band, stain = row[:5]
        try:
            start_i = int(start)
            end_i = int(end)
        except ValueError:
            continue
        chrom = normalize_chromosome(chrom)
        entry = chromosomes.setdefault(chrom, {"size": 0, "bands": []})
        bands = entry["bands"]
        assert isinstance(bands, list)
        bands.append({"name": band, "start": start_i, "end": end_i, "stain": stain})
        entry["size"] = max(int(entry["size"]), end_i)

    chromosome_rows = [
        {
            "assembly_id": assembly_id,
            "chr": chrom,
            "size": int(data["size"]),
            "bands": json.dumps(data["bands"]),
        }
        for chrom, data in chromosomes.items()
    ]
    if not chromosome_rows:
        raise HTTPException(status_code=400, detail="No valid cytoband rows found")
    return chromosome_rows


def parse_gene_rows(text_value: str, *, assembly_id: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for row in _reader_from_text(text_value):
        if not row or row[0].startswith("#") or len(row) < 12:
            continue
        (
            chrom,
            start,
            end,
            gene,
            score,
            strand,
            ccds_id,
            transcript_id,
            exon_count,
            exon_intervals,
            intron_count,
            intron_intervals,
        ) = row[:12]
        try:
            start_i = int(start)
            end_i = int(end)
        except ValueError:
            continue

        exons = []
        if exon_intervals:
            for idx, interval in enumerate(filter(None, exon_intervals.split(","))):
                try:
                    exon_start, exon_end = interval.split("-")
                    exons.append({"name": f"exon{idx + 1}", "start": int(exon_start), "end": int(exon_end)})
                except ValueError:
                    continue

        rows.append(
            {
                "assembly_id": assembly_id,
                "gene_id": transcript_id or gene,
                "hgnc_symbol": gene,
                "chr": normalize_chromosome(chrom),
                "start": start_i,
                "end": end_i,
                "exons": json.dumps(exons),
                "strand": 1 if strand == "+" else -1,
                "biotype": "unknown",
                "description": "",
                "source": "refgene",
                "extra": json.dumps(
                    {
                        "score": score,
                        "ccds_id": ccds_id,
                        "transcript_id": transcript_id,
                        "exon_count": int(exon_count) if exon_count else 0,
                        "intron_count": int(intron_count) if intron_count else 0,
                        "intron_intervals": intron_intervals,
                    }
                ),
            }
        )
    if not rows:
        raise HTTPException(status_code=400, detail="No valid gene rows found")
    return rows


def parse_blacklist_rows(text_value: str, *, assembly_id: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for row in _reader_from_text(text_value):
        if not row or row[0].startswith("#") or _is_interval_header_row(row) or len(row) < 4:
            continue
        chrom, start, end, label = row[:4]
        try:
            start_i = int(start)
            end_i = int(end)
        except ValueError:
            continue
        rows.append(
            {
                "assembly_id": assembly_id,
                "chr": normalize_chromosome(chrom),
                "start": start_i,
                "end": end_i,
                "label": label,
            }
        )
    if not rows:
        raise HTTPException(status_code=400, detail="No valid blacklist rows found")
    return rows


def _optional_cell(cells: list[str], idx: int | None) -> str | None:
    if idx is None or len(cells) <= idx or cells[idx] is None:
        return None
    value = str(cells[idx]).strip()
    return value or None


def _parse_named_clinical_cnv_row(
    row: list[str], header_index: dict[str, int], *, assembly_id: str
) -> dict[str, Any] | None:
    chrom_cell = _optional_cell(row, header_index.get("chr"))
    start_cell = _optional_cell(row, header_index.get("start"))
    end_cell = _optional_cell(row, header_index.get("end"))
    if chrom_cell is None or start_cell is None or end_cell is None:
        return None
    try:
        start_i = int(str(start_cell).replace(",", ""))
        end_i = int(str(end_cell).replace(",", ""))
    except ValueError:
        return None
    clinvar_loss = _clinvar_count(_optional_cell(row, header_index.get("clinvar_loss")))
    clinvar_gain = _clinvar_count(_optional_cell(row, header_index.get("clinvar_gain")))
    # The VariationIDs belong to the counts: recorded with them, or not at all.
    clinvar_accessions = (
        _clinvar_accessions(_optional_cell(row, header_index.get("clinvar_accessions")))
        if clinvar_loss is not None or clinvar_gain is not None
        else None
    )
    source = _optional_cell(row, header_index.get("source"))
    hi_score, hi_disputed = _clingen_dosage_score(_optional_cell(row, header_index.get("hi_score")))
    ts_score, ts_disputed = _clingen_dosage_score(_optional_cell(row, header_index.get("ts_score")))
    html = _optional_cell(row, header_index.get("details_html"))
    if html is None:
        parts = [source, _optional_cell(row, header_index.get("source_detail"))]
        html_parts = [part for part in parts if part]
        html = "<br/>".join(html_parts) if html_parts else None
    return {
        "assembly_id": assembly_id,
        "chr": normalize_chromosome(chrom_cell),
        "start": start_i,
        "end": end_i,
        "type": _optional_cell(row, header_index.get("type")),
        "label": _optional_cell(row, header_index.get("label")) or chrom_cell,
        "details_html": sanitize_reference_html(html),
        "omim_id": _optional_cell(row, header_index.get("omim_id")),
        "decipher_id": _optional_cell(row, header_index.get("decipher_id")),
        "description": _optional_cell(row, header_index.get("description")),
        "cytoband": _optional_cell(row, header_index.get("cytoband")),
        "source_id": _optional_cell(row, header_index.get("source_id")),
        "omim_title": _optional_cell(row, header_index.get("omim_title")),
        "orpha_id": _optional_cell(row, header_index.get("orpha_id")),
        "orpha_name": _optional_cell(row, header_index.get("orpha_name")),
        "clinvar_pathogenic_loss_count": clinvar_loss,
        "clinvar_pathogenic_gain_count": clinvar_gain,
        "clinvar_pathogenic_accessions": clinvar_accessions,
        "hi_score": hi_score,
        "ts_score": ts_score,
        "hi_disputed": hi_disputed,
        "ts_disputed": ts_disputed,
        "recurrent": _is_recurrent_cnv_source(source),
    }


def _parse_positional_clinical_cnv_row(
    row: list[str], *, assembly_id: str
) -> dict[str, Any] | None:
    if _is_interval_header_row(row) or len(row) < 4:
        return None
    chrom, start, end, name = row[:4]
    try:
        start_i = int(start)
        end_i = int(end)
    except ValueError:
        return None
    if len(row) >= 11:
        cnv_type = name or None
        label = row[9] or name
        html = row[10] or None
        detail_base = 11
        recurrent = False
    else:
        row_source = row[4] if len(row) > 4 else None
        source_detail = row[5] if len(row) > 5 else None
        cnv_type = row_source or None
        label = name
        html_parts = [part for part in [row_source, source_detail] if part]
        html = "<br/>".join(html_parts) if html_parts else None
        detail_base = 9
        recurrent = _is_recurrent_cnv_source(row_source)
    return {
        "assembly_id": assembly_id,
        "chr": normalize_chromosome(chrom),
        "start": start_i,
        "end": end_i,
        "type": cnv_type,
        "label": label,
        "details_html": sanitize_reference_html(html),
        "omim_id": _optional_cell(row, detail_base),
        "decipher_id": _optional_cell(row, detail_base + 1),
        "description": _optional_cell(row, detail_base + 2),
        "cytoband": None,
        "source_id": None,
        "omim_title": None,
        "orpha_id": None,
        "orpha_name": None,
        "clinvar_pathogenic_loss_count": None,
        "clinvar_pathogenic_gain_count": None,
        "clinvar_pathogenic_accessions": None,
        "hi_score": None,
        "ts_score": None,
        "hi_disputed": False,
        "ts_disputed": False,
        "recurrent": recurrent,
    }


def parse_clinical_cnv_rows(text_value: str, *, assembly_id: str) -> list[dict[str, Any]]:
    usable_rows = [
        row
        for row in _reader_from_text(text_value)
        if row and not row[0].startswith("#") and not row[0].startswith("track")
    ]
    header_index = _clinical_cnv_header_index(usable_rows[0]) if usable_rows else None
    body_rows = usable_rows[1:] if header_index else usable_rows

    rows: list[dict[str, Any]] = []
    for row in body_rows:
        parsed = (
            _parse_named_clinical_cnv_row(row, header_index, assembly_id=assembly_id)
            if header_index is not None
            else _parse_positional_clinical_cnv_row(row, assembly_id=assembly_id)
        )
        if parsed is not None:
            rows.append(parsed)
    if not rows:
        raise HTTPException(status_code=400, detail="No valid clinical CNV rows found")
    seen: Counter[str] = Counter()
    for parsed in rows:
        region = "|".join(str(parsed[key]) for key in ("assembly_id", "chr", "start", "end", "label"))
        parsed["id"] = str(uuid5(_CLINICAL_CNV_IDS, f"{region}|{seen[region]}"))
        seen[region] += 1
    return rows


def parse_segmental_duplication_rows(text_value: str, *, assembly_id: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for row in _reader_from_text(text_value):
        if (
            not row
            or row[0].startswith("#")
            or row[0].startswith("track")
            or _is_interval_header_row(row)
            or len(row) < 4
        ):
            continue
        chrom, start, end, label = row[:4]
        try:
            start_i = int(start)
            end_i = int(end)
        except ValueError:
            continue
        item_rgb = row[8] if len(row) > 8 else None
        normalized_label = (label or "").strip()
        row_source = row[4].strip() if len(row) > 4 and row[4].strip() not in {"", ".", "0"} else None

        # ClinGen recurrent-CNV BED encodes LCR/segmental duplication anchors
        # in black and recurrent CNV intervals in orange.
        if item_rgb is not None and item_rgb.strip():
            if not _is_black_rgb(item_rgb):
                continue
        elif normalized_label:
            label_upper = normalized_label.upper()
            if not any(token in label_upper for token in ("LCR", "SEG", "DUP", "REP")):
                continue

        rows.append(
            {
                "assembly_id": assembly_id,
                "chr": normalize_chromosome(chrom),
                "start": start_i,
                "end": end_i,
                "label": normalized_label or "Segmental duplication",
                "source": row_source,
            }
        )
    if not rows:
        raise HTTPException(status_code=400, detail="No valid segmental duplication rows found")
    return rows


def iter_dgv_row_batches(
    text_value: str,
    *,
    assembly_id: str,
    chunk_size: int = _DGV_INSERT_CHUNK,
) -> Iterator[list[dict[str, Any]]]:
    header_index: dict[str, int] | None = None
    batch: list[dict[str, Any]] = []
    for row in _reader_from_text(text_value):
        if not row:
            continue
        first = row[0].strip().lower()
        if header_index is None and first in {"variantaccession", "variant_accession"}:
            header_index = {name.strip().lower(): idx for idx, name in enumerate(row)}
            continue
        if first.startswith("#") or first.startswith("track"):
            continue
        parsed = parse_dgv_row(row, header_index=header_index, assembly_id=assembly_id)
        if parsed is None:
            continue
        batch.append(parsed)
        if len(batch) >= chunk_size:
            yield batch
            batch = []
    if batch:
        yield batch


_CYTOBAND_INSERT_SQL = text(
    """
    INSERT INTO chromosomes (assembly_id, chr, size, bands)
    VALUES (CAST(:assembly_id AS uuid), :chr, :size, CAST(:bands AS jsonb))
    """
)
_GENE_INSERT_SQL = text(
    """
    INSERT INTO genes (
        assembly_id, gene_id, hgnc_symbol, chr, start, "end",
        exons, strand, biotype, description, source, extra
    )
    VALUES (
        CAST(:assembly_id AS uuid), :gene_id, :hgnc_symbol, :chr, :start, :end,
        CAST(:exons AS jsonb), :strand, :biotype, :description, :source, CAST(:extra AS jsonb)
    )
    """
)
_BLACKLIST_INSERT_SQL = text(
    """
    INSERT INTO blacklist (assembly_id, chr, start, "end", label)
    VALUES (CAST(:assembly_id AS uuid), :chr, :start, :end, :label)
    """
)
_CLINICAL_CNV_INSERT_SQL = text(
    """
    INSERT INTO clinical_cnvs (
        id, assembly_id, chr, start, "end", type, label, details_html,
        omim_id, decipher_id, description,
        cytoband, source_id, omim_title, orpha_id, orpha_name,
        clinvar_pathogenic_loss_count, clinvar_pathogenic_gain_count,
        clinvar_pathogenic_accessions, hi_score, ts_score, hi_disputed, ts_disputed, recurrent
    )
    VALUES (
        CAST(:id AS uuid),
        CAST(:assembly_id AS uuid),
        :chr,
        :start,
        :end,
        :type,
        :label,
        :details_html,
        :omim_id,
        :decipher_id,
        :description,
        :cytoband,
        :source_id,
        :omim_title,
        :orpha_id,
        :orpha_name,
        :clinvar_pathogenic_loss_count,
        :clinvar_pathogenic_gain_count,
        :clinvar_pathogenic_accessions,
        :hi_score,
        :ts_score,
        :hi_disputed,
        :ts_disputed,
        :recurrent
    )
    """
)
_SEGMENTAL_DUPLICATION_INSERT_SQL = text(
    """
    INSERT INTO segmental_duplications (assembly_id, chr, start, "end", label, source)
    VALUES (CAST(:assembly_id AS uuid), :chr, :start, :end, :label, :source)
    """
)


async def _load_dgv(session: AsyncSession, assembly_id: str, text_value: str) -> int:
    inserted = 0
    for batch in iter_dgv_row_batches(text_value, assembly_id=assembly_id):
        await insert_dgv_batch(session, batch)
        inserted += len(batch)
    if inserted == 0:
        raise HTTPException(status_code=400, detail="No valid DGV variant rows found")
    return inserted


@dataclass(frozen=True)
class ReferenceDatasetLoader:
    """Table queries and text-to-rows loader for one reference dataset type."""

    table: str
    count_sql: str
    delete_sql: str
    load: Callable[[AsyncSession, str, str], Awaitable[int]]


def _dataset_loader(
    table: str,
    load: Callable[[AsyncSession, str, str], Awaitable[int]],
) -> ReferenceDatasetLoader:
    return ReferenceDatasetLoader(
        table=table,
        count_sql=f"SELECT COUNT(*) FROM {table} WHERE assembly_id = CAST(:assembly_id AS uuid)",
        delete_sql=f"DELETE FROM {table} WHERE assembly_id = CAST(:assembly_id AS uuid)",
        load=load,
    )


def _batch_dataset_loader(
    table: str,
    parser: Callable[..., list[dict[str, Any]]],
    insert_sql: Any,
) -> ReferenceDatasetLoader:
    async def _load(session: AsyncSession, assembly_id: str, text_value: str) -> int:
        rows = parser(text_value, assembly_id=assembly_id)
        await session.execute(insert_sql, rows)
        return len(rows)

    return _dataset_loader(table, _load)


REFERENCE_DATASET_LOADERS: dict[str, ReferenceDatasetLoader] = {
    "cytobands": _batch_dataset_loader("chromosomes", parse_cytoband_rows, _CYTOBAND_INSERT_SQL),
    "genes": _batch_dataset_loader("genes", parse_gene_rows, _GENE_INSERT_SQL),
    "blacklist": _batch_dataset_loader("blacklist", parse_blacklist_rows, _BLACKLIST_INSERT_SQL),
    "clinical_cnvs": _batch_dataset_loader("clinical_cnvs", parse_clinical_cnv_rows, _CLINICAL_CNV_INSERT_SQL),
    "segmental_duplications": _batch_dataset_loader(
        "segmental_duplications", parse_segmental_duplication_rows, _SEGMENTAL_DUPLICATION_INSERT_SQL
    ),
    "dgv": _dataset_loader("dgv_variants", _load_dgv),
}


def get_reference_dataset_loader(dataset_type: str) -> ReferenceDatasetLoader:
    """Return the registered loader for ``dataset_type``, failing fast with HTTP 400 on unknown keys."""
    loader = REFERENCE_DATASET_LOADERS.get(dataset_type)
    if loader is None:
        raise HTTPException(status_code=400, detail=f"Unsupported reference dataset type: {dataset_type}")
    return loader
