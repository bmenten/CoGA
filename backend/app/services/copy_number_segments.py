"""Each sample's QDNAseq segments: the list the structural-variant page of a PGT shows.

A PGT pipeline (nf-cmgg/copgtm) calls no structural variant. Its copy-number analysis is
QDNAseq's, which the import stores as each sample's ``coverage`` track (each bin's log2 ratio)
and ``segments`` track (``family_package_datasets_copy_number``). QDNAseq writes its segmentation
bin by bin: each bin holds the log2 ratio of the segment it lies in (its ``segmented`` column),
and a bin it filtered out holds none and is not stored. A segment is a sample's stored bins that
follow each other on a chromosome at one ratio, joined into one from the first bin's start to the
last bin's end, across the gaps the filtered bins leave (a centromere). QDNAseq's CSV, a PGT's,
counts a bin's start and end from 1, both in the bin, so a segment's length is its end less its
start, plus one.

Every segment is listed, whatever its ratio, with the copies that ratio stands for against two
(2 × 2^ratio: one copy reads 1, three copies 3, a trisomy in 40 % of the cells 2.4). CoGA makes
no gain or loss call from it (REQ-PGT-008): the analyst filters the list by length and ratio and
judges each segment, as on the tracks.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from ..schemas import CopyNumberSegmentOut, FamilyCopyNumberSegmentsOut
from .clickhouse_interval_tracks import fetch_interval_track_rows
from .data_scope import chromosome_sort_key
from .family_metadata_context import FamilyMetadataContext

# The source the import stores QDNAseq's tracks under.
QDNASEQ_SOURCE = "qdnaseq"


@dataclass(slots=True)
class Segment:
    """A run of one sample's segment rows on one chromosome at one log2 ratio."""

    chrom: str
    start: int
    end: int
    log2_ratio: float
    bins: int


def join_segment_bins(rows: Iterable[Mapping[str, Any]]) -> list[Segment]:
    """One sample's segments from its stored segment rows, given in chromosome and start order:
    each run of rows on one chromosome at one ratio is one segment."""
    segments: list[Segment] = []
    for row in rows:
        chrom = str(row["chr"])
        ratio = float(row["value"])
        last = segments[-1] if segments else None
        if last is not None and last.chrom == chrom and last.log2_ratio == ratio:
            last.end = max(last.end, int(row["end"]))
            last.bins += 1
        else:
            segments.append(Segment(chrom, int(row["start"]), int(row["end"]), ratio, 1))
    return segments


def copies_for_ratio(log2_ratio: float) -> float:
    """The copies a log2 ratio stands for against two, to two decimals."""
    return round(2 * 2**log2_ratio, 2)


async def family_copy_number_segments(context: FamilyMetadataContext) -> FamilyCopyNumberSegmentsOut:
    """Every QDNAseq segment of the family's samples, by sample, then in karyotype order."""
    if not context.assembly_name or not context.sample_uuid_to_name:
        return FamilyCopyNumberSegmentsOut(segments=[])
    rows = await fetch_interval_track_rows(
        context.assembly_name,
        family_uuid=context.family_uuid,
        sample_uuids=list(context.sample_uuid_to_name),
        track_type="segments",
        chromosomes=[],
        source=QDNASEQ_SOURCE,
    )
    rows_by_sample: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        rows_by_sample.setdefault(str(row["sample_uuid"]), []).append(row)
    return FamilyCopyNumberSegmentsOut(
        segments=[
            CopyNumberSegmentOut(
                sample_id=sample_id,
                chrom=segment.chrom,
                start=segment.start,
                end=segment.end,
                length=segment.end - segment.start + 1,
                log2_ratio=segment.log2_ratio,
                copies=copies_for_ratio(segment.log2_ratio),
                bins=segment.bins,
            )
            for sample_uuid, sample_id in context.sample_uuid_to_name.items()
            for segment in sorted(
                join_segment_bins(rows_by_sample.get(sample_uuid, [])),
                key=lambda segment: (chromosome_sort_key(segment.chrom), segment.start),
            )
        ]
    )
