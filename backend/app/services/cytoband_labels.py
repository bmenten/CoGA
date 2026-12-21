"""The cytoband a region lies in, read from the assembly's cytoband track (the ideogram's).

Small variants, structural variants and the clinical CNV catalogue carry no band of their
own: each is looked up against the bands of its assembly's chromosomes when it is shown.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from .data_scope import normalize_chromosome


def _band_bound(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def band_position_contains(band: dict[str, Any], position: int) -> bool:
    """Whether a 1-based position lies in a band. Bands are stored as the cytoband files give
    them: zero-based and half-open, so a band's end is the first base of the next."""
    start = _band_bound(band.get("start"))
    end = _band_bound(band.get("end"))
    if start is None or end is None:
        return False
    zero_based_position = max(0, position - 1)
    return start <= zero_based_position < end


def band_name_for_position(bands: Sequence[dict[str, Any]], position: int) -> str | None:
    for band in bands:
        name = str(band.get("name") or "").strip()
        if name and band_position_contains(band, position):
            return name
    return None


# The bands that hold no unique sequence, so no caller reads them: a centromere (acen),
# heterochromatin (gvar: an acrocentric chromosome's short arm, Yq12) and an acrocentric
# chromosome's satellite stalks.
_UNREAD_STAINS = frozenset({"acen", "gvar", "stalk"})


# How far inside each end of its chromosome's unique sequence a region may start or end and still
# be the whole chromosome: a caller's first and last bins seldom reach the ends, but a region that
# leaves out more is written with its bands and coordinates (the owner's decision of 2026-12-21).
WHOLE_CHROMOSOME_MARGIN = 1_000_000


def spans_chromosome(bands: Sequence[dict[str, Any]], start: int, end: int) -> bool:
    """Whether a region (1-based, inclusive) spans its chromosome: it starts at most
    ``WHOLE_CHROMOSOME_MARGIN`` after the first base of the chromosome's unique sequence (its first
    band that holds any) and ends at most that much before its last. So a trisomy 22 read from
    22q11.1 on spans chromosome 22, its short arm and centromere unread; chrX read from 4.3 to
    148 Mb does not, though it starts in its first band and ends in its last, and neither does a
    region of chrY that leaves out PAR1."""
    read = [
        (band_start, band_end)
        for band in bands
        if str(band.get("stain") or "") not in _UNREAD_STAINS
        and (band_start := _band_bound(band.get("start"))) is not None
        and (band_end := _band_bound(band.get("end"))) is not None
    ]
    if not read:
        return False
    # The bands are zero-based and half-open: a band's start is the base before its first, its end
    # its last base.
    first_base = min(band_start for band_start, _band_end in read) + 1
    last_base = max(band_end for _band_start, band_end in read)
    return start <= first_base + WHOLE_CHROMOSOME_MARGIN and end >= last_base - WHOLE_CHROMOSOME_MARGIN


def format_cytoband_label(chromosome: str, start_band: str | None, end_band: str | None) -> str | None:
    if not start_band and not end_band:
        return None
    chrom = normalize_chromosome(chromosome)
    if start_band and end_band and start_band != end_band:
        return f"{chrom}{start_band}-{chrom}{end_band}"
    return f"{chrom}{start_band or end_band}"


def _is_named_band(chromosome: str, band: dict[str, Any]) -> bool:
    """Whether a band has a name of its own. An assembly without cytobands (T2T) stores one
    band per chromosome, named after the chromosome (`chr21`): it names no band, and the
    mitochondrion has none."""
    name = str(band.get("name") or "").strip()
    if not name or chromosome.upper() in {"M", "MT"}:
        return False
    return normalize_chromosome(name) != chromosome


@dataclass(frozen=True)
class CytobandSpan:
    """The bands a region lies in: its label (``format_cytoband_label``), and whether it spans
    its chromosome (``spans_chromosome``)."""

    label: str
    whole_chromosome: bool


async def fetch_cytoband_labels(
    session: AsyncSession,
    *,
    assembly_id: str | None,
    loci: Sequence[tuple[str, str, int, int]],
) -> dict[str, str]:
    """Cytoband label per locus, keyed by the caller's id (``fetch_cytoband_spans``)."""
    spans = await fetch_cytoband_spans(session, assembly_id=assembly_id, loci=loci)
    return {key: span.label for key, span in spans.items()}


async def fetch_cytoband_spans(
    session: AsyncSession,
    *,
    assembly_id: str | None,
    loci: Sequence[tuple[str, str, int, int]],
) -> dict[str, CytobandSpan]:
    """The bands per locus, keyed by the caller's id.

    ``loci`` is ``(key, chromosome, start, end)``, both 1-based and inclusive. A locus whose
    chromosome has no named bands gets none.
    """
    if not assembly_id or not loci:
        return {}
    chromosomes = list(
        dict.fromkeys(
            alias
            for _key, chrom, _start, _end in loci
            for alias in (normalize_chromosome(chrom), f"chr{normalize_chromosome(chrom)}")
        )
    )
    result = await session.execute(
        text(
            """
            SELECT chr, bands
            FROM chromosomes
            WHERE assembly_id = CAST(:assembly_id AS uuid)
              AND chr IN :chromosomes
            """
        ).bindparams(bindparam("chromosomes", expanding=True)),
        {
            "assembly_id": assembly_id,
            "chromosomes": chromosomes or [""],
        },
    )
    band_map: dict[str, list[dict[str, Any]]] = {}
    for row in result.mappings().all():
        bands = row.get("bands") or []
        if not isinstance(bands, list):
            continue
        normalized = normalize_chromosome(str(row["chr"]))
        band_map[normalized] = [
            band for band in bands if isinstance(band, dict) and _is_named_band(normalized, band)
        ]

    spans: dict[str, CytobandSpan] = {}
    for key, chrom, start, end in loci:
        bands = band_map.get(normalize_chromosome(chrom))
        if not bands:
            continue
        start_band = band_name_for_position(bands, start)
        end_band = band_name_for_position(bands, end)
        label = format_cytoband_label(chrom, start_band, end_band)
        if label:
            spans[key] = CytobandSpan(label, spans_chromosome(bands, start, end))
    return spans
