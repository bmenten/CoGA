"""The calls CoGA makes from a copy-number caller's segments: WisecondorX's and QDNAseq's.

Both callers write each sample's segmentation as log2 ratios, which the import stores as the
sample's ``segments`` track (``family_package_datasets_copy_number``). Neither writes a gain or a
loss call of its own, as HiFiCNV and ccnv do in their VCFs, so CoGA makes one from each segment
beyond the bounds, stored as a structural variant under the caller's source: the SV table, its
filters, the review and the CNV classification read a WisecondorX or QDNAseq gain or loss as they
read HiFiCNV's.

* A segment is a run of a sample's stored segment rows on one chromosome at one ratio, from the
  first row's start to the last row's end. QDNAseq writes its segmentation bin by bin, each bin at
  the ratio of its segment, and a bin it filtered out is not stored, so a run reaches across the
  gaps those leave (a centromere). The call spans the segment as the caller wrote it, and its
  length is its END less its POS, as the SV table measures every call.
* A segment's ratio is read against the level the copies a sample usually has there read at: 0 on
  chromosomes 1 to 22. On chrX and chrY that level depends on what the caller compares a sample
  with. WisecondorX compares it with a reference of its own sex, so its chrX and chrY read 0 too.
  QDNAseq compares every sample with two copies, so the sex chromosomes are read from the sample's
  own chrY (``karyotype``): a chrY present (its rows' median ratio above ``CHR_Y_PRESENT_LOG2``)
  makes the sample XY, its chrY and its chrX read at −1 (one copy), but chrX's pseudo-autosomal
  regions at 0: an XY sample has them twice, on X and on Y, and the reference masks chrY's, so
  both copies' reads land on chrX (the owner's decision of 2026-12-21). An XY sample's chrX segment
  is cut at the PARs' edges and each piece read at its level; on an assembly whose PARs are not
  known its chrX gets no call. A chrY absent makes the sample XX, its chrX read at 0, and none of
  its chrY is called. A sample whose segments hold no chrY gets no chrX or chrY call.
* A segment at least the minimum length long is a duplication (DUP) where its ratio less that
  level is above the gain bound, and a deletion (DEL) where below the loss bound. The bounds are QC
  thresholds an admin sets per profile (``resolve_segment_call_bounds``).
* A call states no zygosity and no copy number (the ratio of a mosaic stands for no whole number
  of copies): its genotype is ``./1``, and its annotation keeps the ratio, the level it was read
  against, the karyotype a QDNAseq chrX or chrY call was read with, and the bounds with the
  profile each came from (``segment_annotation``).
* What each sample's calls were made with is kept on the record of its segments track, a sample
  without a call included (``segment_calls_record``): only that tells a sample in which nothing was
  called from one whose segments were never read, and which chromosomes no call could be made on.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Iterable, Literal, Mapping, Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .clickhouse_variant_ids import build_structural_variant_id
from .clickhouse_variant_records import StructuralVariantCall, StructuralVariantRecord
from .data_scope import AUTOSOMES, chromosome_sort_key
from .qc_threshold_service import resolve_analysis_qc_thresholds
from .sex_chromosomes import Interval, pseudoautosomal_regions

# The sources the import stores each caller's tracks and calls under.
QDNASEQ_SOURCE = "qdnaseq"
WISECONDORX_SOURCE = "wisecondorx"

# What a segment caller compares a sample with: two copies of every chromosome (QDNAseq), or a
# reference of the sample's own sex (WisecondorX).
SegmentReference = Literal["two_copies", "own_sex"]
SEGMENT_CALLERS: dict[str, SegmentReference] = {
    QDNASEQ_SOURCE: "two_copies",
    WISECONDORX_SOURCE: "own_sex",
}

# A segment call's genotype: the event is in the sample, of no stated zygosity.
SEGMENT_CALL_GENOTYPE = "./1"

# A chrY whose rows' median log2 ratio against two copies is above this is present (a quarter of
# a copy): one copy reads −1, and a sample without chrY reads far below.
CHR_Y_PRESENT_LOG2 = -3.0

Karyotype = Literal["XX", "XY"]

# The QC thresholds that bound the calls (``qc_threshold_service.QC_METRICS``), each with the
# provisional value that applies until an admin sets one.
GAIN_BOUND = "segment_calls.gain_log2"
LOSS_BOUND = "segment_calls.loss_log2"
MIN_LENGTH_BOUND = "segment_calls.min_length_kb"
PROVISIONAL_BOUNDS: dict[str, float] = {GAIN_BOUND: 0.35, LOSS_BOUND: -0.35, MIN_LENGTH_BOUND: 10.0}
# The profile a bound no profile sets is read from.
PROVISIONAL = "provisional"


@dataclass(frozen=True, slots=True)
class SegmentCallBounds:
    """The bounds a family's calls are made with, each with the profile it came from (bound key
    → profile key, ``PROVISIONAL`` for a bound no profile sets)."""

    gain_log2: float
    loss_log2: float
    min_length_kb: float
    profiles: Mapping[str, str]


@dataclass(slots=True)
class Segment:
    """A run of one sample's stored segment rows on one chromosome at one log2 ratio."""

    chrom: str
    start: int
    end: int
    log2_ratio: float


async def resolve_segment_call_bounds(
    session: AsyncSession, *, family_uuid: str, analysis: str | None
) -> SegmentCallBounds:
    """The bounds of the calls of a family's analysis: each the error bound of its QC threshold
    as the analysis's own profile, the family's and the default set it
    (``resolve_analysis_qc_thresholds``), else its provisional value."""
    resolved = (
        await resolve_analysis_qc_thresholds(session, family_uuid=family_uuid, analysis=analysis)
    )["thresholds"]
    values: dict[str, float] = {}
    profiles: dict[str, str] = {}
    for key, provisional in PROVISIONAL_BOUNDS.items():
        bound = resolved.get(key) or {}
        if bound.get("error_value") is None:
            values[key], profiles[key] = provisional, PROVISIONAL
        else:
            values[key], profiles[key] = float(bound["error_value"]), str(bound["error_profile_key"])
    return SegmentCallBounds(
        gain_log2=values[GAIN_BOUND],
        loss_log2=values[LOSS_BOUND],
        min_length_kb=values[MIN_LENGTH_BOUND],
        profiles=profiles,
    )


def join_segment_rows(rows: Iterable[Mapping[str, Any]]) -> list[Segment]:
    """One sample's segments from its stored segment rows, given in chromosome and start order."""
    segments: list[Segment] = []
    for row in rows:
        chrom = str(row["chr"])
        ratio = float(row["value"])
        last = segments[-1] if segments else None
        if last is not None and last.chrom == chrom and last.log2_ratio == ratio:
            last.end = max(last.end, int(row["end"]))
        else:
            segments.append(Segment(chrom, int(row["start"]), int(row["end"]), ratio))
    return segments


def karyotype(segments: Sequence[Segment]) -> Karyotype | None:
    """XY where the sample's chrY is present against two copies, XX where it is absent; None for
    segments that hold no chrY. The median is over the chrY bases, so a short segment weighs as
    little as it reaches."""
    chr_y = sorted((segment for segment in segments if segment.chrom == "Y"), key=lambda s: s.log2_ratio)
    if not chr_y:
        return None
    half = sum(segment.end - segment.start for segment in chr_y) / 2
    reached = 0
    for segment in chr_y:
        reached += segment.end - segment.start
        if reached >= half:
            break
    return "XY" if segment.log2_ratio > CHR_Y_PRESENT_LOG2 else "XX"


def expected_log2(
    chrom: str, *, reference: SegmentReference, sex: Karyotype | None, in_par: bool
) -> float | None:
    """The log2 ratio the copies a sample usually has of ``chrom`` read at, ``in_par`` in one of
    chrX's pseudo-autosomal regions or not; None where no call is made (a chrY that is not there,
    sex chromosomes read without a karyotype, any other contig)."""
    if chrom in AUTOSOMES:
        return 0.0
    if chrom not in ("X", "Y"):
        return None
    if reference == "own_sex":
        return 0.0
    if sex == "XY":
        return 0.0 if chrom == "X" and in_par else -1.0
    if sex == "XX" and chrom == "X":
        return 0.0
    return None


def read_pieces(
    segment: Segment,
    *,
    reference: SegmentReference,
    sex: Karyotype | None,
    x_pars: Sequence[Interval] | None,
    bin_length: int,
) -> list[tuple[Segment, float]]:
    """The pieces of ``segment`` a call is read from, each with the level its ratio is read against
    (``expected_log2``): the segment whole, but an XY sample's chrX under QDNAseq cut at the edges
    of the PARs ``x_pars`` (the assembly's, None where they are not known: then none), which read
    at another level than the rest of chrX; each piece is read where its middle lies. An edge
    less than ``bin_length`` (one of the sample's bins) from the segment's ends cuts nothing off:
    the bin across it reads both levels mixed, and the segmentation puts it on either side."""
    if segment.chrom != "X" or reference != "two_copies" or sex != "XY":
        level = expected_log2(segment.chrom, reference=reference, sex=sex, in_par=False)
        return [] if level is None else [(segment, level)]
    if x_pars is None:
        return []
    edges = {bound for start, end in x_pars for bound in (start, end + 1)}
    cuts = sorted(edge for edge in edges if segment.start + bin_length <= edge <= segment.end + 1 - bin_length)
    starts = [segment.start, *cuts]
    pieces: list[tuple[Segment, float]] = []
    for start, after in zip(starts, [*cuts, segment.end + 1]):
        middle = (start + after - 1) // 2
        in_par = any(par_start <= middle <= par_end for par_start, par_end in x_pars)
        level = expected_log2("X", reference=reference, sex=sex, in_par=in_par)
        if level is not None:
            pieces.append((Segment("X", start, after - 1, segment.log2_ratio), level))
    return pieces


@dataclass(frozen=True, slots=True)
class ReadSegments:
    """One sample's segments as its calls read them: its karyotype (two copies as the reference
    alone), and each piece with the level its ratio is read against (``read_pieces``)."""

    sex: Karyotype | None
    pieces: list[tuple[Segment, float]]


def read_segments(
    rows: Sequence[Mapping[str, Any]], *, reference: SegmentReference, assembly_name: str | None
) -> ReadSegments:
    """One sample's stored segment rows, in chromosome and start order, read on ``assembly_name``."""
    segments = join_segment_rows(rows)
    sex = karyotype(segments) if reference == "two_copies" else None
    pars = pseudoautosomal_regions(assembly_name)
    x_pars = pars["X"] if pars is not None else None
    # QDNAseq stores a row per bin, all of one length.
    bin_length = max((int(row["end"]) - int(row["start"]) + 1 for row in rows), default=0)
    return ReadSegments(
        sex=sex,
        pieces=[
            piece
            for segment in segments
            for piece in read_pieces(
                segment, reference=reference, sex=sex, x_pars=x_pars, bin_length=bin_length
            )
        ],
    )


# The decimals a segment's log2 ratio less its level is read to: far below any a caller writes, so
# that the subtraction's float error does not carry a ratio at a bound past it (−1.35 against −1
# reads −0.35, not −0.3500000000000001).
RELATIVE_LOG2_DECIMALS = 9


def segment_sv_type(log2_ratio: float, level: float, bounds: SegmentCallBounds) -> str | None:
    """DUP where ``log2_ratio`` less ``level`` is above the gain bound, DEL where it is below the
    loss bound, None between them and at either."""
    relative_log2 = round(log2_ratio - level, RELATIVE_LOG2_DECIMALS)
    if relative_log2 > bounds.gain_log2:
        return "DUP"
    if relative_log2 < bounds.loss_log2:
        return "DEL"
    return None


def _bounds_record(bounds: SegmentCallBounds) -> dict[str, Any]:
    return {
        "gain_log2": bounds.gain_log2,
        "loss_log2": bounds.loss_log2,
        "min_length_kb": bounds.min_length_kb,
        "bound_profiles": dict(bounds.profiles),
    }


def segment_annotation(
    segment: Segment, *, level: float, sex: Karyotype | None, bounds: SegmentCallBounds
) -> dict[str, Any]:
    """What a call keeps of the segment it was made from and the bounds that made it."""
    return {
        "log2_ratio": segment.log2_ratio,
        "expected_log2": level,
        **({"karyotype": sex} if sex is not None and segment.chrom in ("X", "Y") else {}),
        **_bounds_record(bounds),
    }


# The key of a segments track's record (``sample_interval_track_sources.metadata``) that holds what
# the sample's calls were made with.
SEGMENT_CALLS_KEY = "segment_calls"


def _unread_chromosomes(read: ReadSegments) -> list[str]:
    """The chromosomes no call could be made on, of 1 to 22, X and Y: the segments hold none of
    them, or the sample's sex, which chrX and chrY are read against, is not told. chrY is named only
    beside a chrX that was not read: a sample without chrY has none to read."""
    was_read = {segment.chrom for segment, _level in read.pieces}
    unread = (AUTOSOMES | {"X"}) - was_read
    if "X" in unread and "Y" not in was_read and read.sex != "XX":
        unread |= {"Y"}
    return sorted(unread, key=chromosome_sort_key)


def segment_calls_record(
    rows: Sequence[Mapping[str, Any]],
    *,
    source: str,
    bounds: SegmentCallBounds,
    assembly_name: str | None,
    calls: int,
) -> dict[str, Any]:
    """What one sample's ``calls`` calls were made with, kept on the record of its segments track
    (``SEGMENT_CALLS_KEY``): the bounds with the profile each came from, the karyotype read from its
    chrY and the chromosomes no call could be made on."""
    read = read_segments(rows, reference=SEGMENT_CALLERS[source], assembly_name=assembly_name)
    return {
        "calls": calls,
        "karyotype": read.sex,
        "unread_chromosomes": _unread_chromosomes(read),
        **_bounds_record(bounds),
    }


async def store_segment_calls_record(
    session: AsyncSession, *, sample_uuid: str, source: str, record: Mapping[str, Any]
) -> None:
    """Keep ``record`` (``segment_calls_record``) with the sample's stored ``source`` segments."""
    await session.execute(
        text(
            """
            UPDATE sample_interval_track_sources
            SET metadata = metadata || CAST(:record_json AS jsonb)
            WHERE sample_id = CAST(:sample_uuid AS uuid)
              AND track_type = 'segments'
              AND source = :source
            """
        ),
        {
            "sample_uuid": sample_uuid,
            "source": source,
            "record_json": json.dumps({SEGMENT_CALLS_KEY: record}),
        },
    )


def segment_call_extra(annotations: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """What an SV row shows of the segments a call was made from (``annotation_extra``): each
    sample's ratio and the level it was read against (``segment_calls``), and the bounds with the
    profile each came from (``segment_call_bounds``); nothing for another caller's SV."""
    kept = [
        (str(annotation["sample"]), annotation["segment"])
        for annotation in annotations
        if isinstance(annotation.get("segment"), dict) and annotation.get("sample")
    ]
    if not kept:
        return {}
    lines = []
    for sample, segment in kept:
        karyotype_text = f", {segment['karyotype']}" if segment.get("karyotype") else ""
        lines.append(
            f"{sample}: log2 ratio {segment['log2_ratio']:.2f} against "
            f"{segment['expected_log2']:g}{karyotype_text}"
        )
    _sample, first = kept[0]
    profiles = first["bound_profiles"]
    return {
        "segment_calls": lines,
        "segment_call_bounds": (
            f"DUP above {first['gain_log2']:+g} ({profiles[GAIN_BOUND]}); "
            f"DEL below {first['loss_log2']:+g} ({profiles[LOSS_BOUND]}); "
            f"at least {first['min_length_kb']:g} kb ({profiles[MIN_LENGTH_BOUND]})"
        ),
    }


def segment_calls(
    rows_by_sample: Mapping[str, Sequence[Mapping[str, Any]]],
    *,
    source: str,
    bounds: SegmentCallBounds,
    assembly_name: str | None,
) -> list[StructuralVariantRecord]:
    """Each sample's calls from its stored segment rows (sample ID → rows in chromosome and start
    order) on ``assembly_name``, one record per call, under ``source``: ``WISECONDORX_SOURCE`` or
    ``QDNASEQ_SOURCE``."""
    min_length = bounds.min_length_kb * 1000
    records: list[StructuralVariantRecord] = []
    for sample_id, rows in rows_by_sample.items():
        read = read_segments(rows, reference=SEGMENT_CALLERS[source], assembly_name=assembly_name)
        for segment, level in read.pieces:
            # Its length by the SV list's rule (END − POS), as the list shows the call's.
            if segment.end - segment.start < min_length:
                continue
            sv_type = segment_sv_type(segment.log2_ratio, level, bounds)
            if sv_type is None:
                continue
            records.append(
                StructuralVariantRecord(
                    variant_key=None,
                    variant_id=build_structural_variant_id(
                        segment.chrom, segment.start, segment.end, sv_type, source=source
                    ),
                    chr=segment.chrom,
                    start=segment.start,
                    end=segment.end,
                    sv_type=sv_type,
                    source=source,
                    remote_chr=None,
                    remote_start=None,
                    remote_end=None,
                    sv_len=None,
                    filters=[],
                    gene_symbols=[],
                    annotations=[
                        {
                            "source": source,
                            "sample": sample_id,
                            "segment": segment_annotation(segment, level=level, sex=read.sex, bounds=bounds),
                        }
                    ],
                    calls=[
                        StructuralVariantCall(
                            sample=sample_id,
                            gt=SEGMENT_CALL_GENOTYPE,
                            qual=None,
                            read_support=None,
                            filter=None,
                        )
                    ],
                )
            )
    return records
