"""Each embryo's large gains and losses, beside its genetic result (REQ-PGT-015).

An embryo unaffected at every indication can still have a trisomy. ``embryo_copy_number`` lists each
embryo's gains and losses longer than ``LONGER_THAN`` from the calls CoGA stored of its QDNAseq and
WisecondorX segments (``segment_calls``), whatever an analyst tagged them and however many families
carry them, on the autosomes and on chrX and chrY, each with its ISCN code (``sv_iscn``). The family
page, the live report and the signed record show the one answer (``pgt_analysis``).

* It gives no verdict. It reads no indication, and no embryo call reads it. The embryo's sex check
  warns of a listed change on chrX or chrY (``sex_chromosome_findings``).
* An embryo without a listed change is one in which none was called, not one with normal chromosomes:
  the bounds its calls were made with stand beside it, with the share of mosaic cells they call from
  (``mosaic_percent``) and the chromosomes no call could be made on. An embryo whose segments were
  never imported has no caller.
* Two callers' calls of one gain or loss are one change, by the rule of one SV called twice
  (``sv_cohort_recurrence.same_sv_span``), which names both.
* A trisomy segmented in pieces of at most ``LONGER_THAN`` is no listed change. The number of the
  other calls tells that there is more to look at.

A sample's calls were stored with their number (``segment_calls.segment_calls_record``). Where the
stored calls are not that many (a deletion of the family's structural variants, say), the list would
miss some without a word: then it is not read.
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.clickhouse import ClientGone
from ..core.coga_logging import describe_error
from ..core.sql import uuid_values
from ..schemas.pgt import (
    PgtCopyNumberChangeOut,
    PgtCopyNumberOut,
    PgtEmbryoCopyNumberOut,
    PgtSegmentCallerOut,
    PgtSegmentCallOut,
)
from ..schemas.signed_record_base import Unavailable
from .analysis_scope import WHOLE_FAMILY_SCOPE
from .clickhouse_family_sv_annotations import _fetch_structural_cytoband_map, _with_structural_annotations
from .clickhouse_family_sv_search import _fetch_structural_variant_rows
from .clickhouse_variant_records import StructuralVariantRecord
from .compound_het_phase import FamilyPedigree
from .cytoband_labels import CytobandSpan
from .data_scope import chromosome_sort_key
from .family_metadata_context import FamilyMetadataContext
from .family_variant_filters import StructuralVariantQueryFilters
from .hash_chain import jsonb_float
from .segment_calls import SEGMENT_CALLERS, SEGMENT_CALLS_KEY
from .small_variant_inheritance_pairs import _family_pedigree
from .sv_cohort_recurrence import same_sv_span
from .sv_copy_change import copy_change
from .sv_iscn import segment_log2_ratios, structural_variant_iscn

logger = logging.getLogger(__name__)

# A gain or a loss is listed when it is longer than this (TF-01 §3.3: structural variants of more
# than 10 Mb), measured END - POS as the SV table measures every call.
LONGER_THAN = 10_000_000

UNAVAILABLE = "The embryos' copy-number calls could not be read."


class StoredCallsDiffer(Exception):
    """An embryo's stored calls are not those its segments' record counts."""


async def embryo_copy_number(
    session: AsyncSession, context: FamilyMetadataContext, embryos: Sequence[str]
) -> PgtCopyNumberOut | Unavailable:
    """The large gains and losses of each of ``embryos`` (sample IDs), in their order; the fixed
    sentence when they could not be read, so that a failure is never an empty list."""
    try:
        async with session.begin_nested():
            return await _read_copy_number(session, context, embryos)
    except ClientGone:
        raise
    except Exception as exc:  # noqa: BLE001 - the page and the record say that the calls could not be read
        logger.warning("The embryos' copy-number calls could not be read: %s", describe_error(exc))
        return Unavailable(unavailable=UNAVAILABLE)


async def sex_chromosome_findings(
    session: AsyncSession, context: FamilyMetadataContext, embryos: Sequence[str]
) -> dict[str, str] | None:
    """What the sex check adds of each of ``embryos`` with a listed change on chrX or chrY: neither the
    genotypes nor the reads' chrY/chrX ratio tells X0 from XX, or XXY from XY. None when the calls
    could not be read."""
    if not embryos:
        return {}
    copy_number = await embryo_copy_number(session, context, embryos)
    if isinstance(copy_number, Unavailable):
        return None
    changes = {
        embryo.sample: [_describe_change(change) for change in embryo.changes if change.chr in ("X", "Y")]
        for embryo in copy_number.embryos
    }
    return {
        embryo: f"Its copy-number calls hold {' and '.join(described)}; judge its sex chromosomes on its tracks."
        for embryo, described in changes.items()
        if described
    }


def _describe_change(change: PgtCopyNumberChangeOut) -> str:
    """The change as the finding names it, as long as its longest call: "a loss of 155.7 Mb on chrX"."""
    length = max(call.end - call.start for call in change.calls)
    return f"a {change.change} of {length / 1_000_000:.1f} Mb on chr{change.chr}"


async def _read_copy_number(
    session: AsyncSession, context: FamilyMetadataContext, embryos: Sequence[str]
) -> PgtCopyNumberOut:
    if not embryos:
        return PgtCopyNumberOut(longer_than=LONGER_THAN, embryos=[])
    # An embryo's segments are the family's, whichever analysis's package delivered them: a list that
    # left one out would read as "none was called".
    context = replace(context, scope=WHOLE_FAMILY_SCOPE)
    kept = await _segment_records(session, context, embryos)
    records = [
        record
        for record in await _fetch_structural_variant_rows(
            context, StructuralVariantQueryFilters(page=1, page_size=1), call_sample_names=embryos
        )
        if record.source in SEGMENT_CALLERS
    ]
    listed: dict[str, list[list[StructuralVariantRecord]]] = {}
    shorter: dict[str, int] = {}
    for embryo in embryos:
        own = [record for record in records if any(call.sample == embryo for call in record.calls)]
        stored = Counter(record.source for record in own)
        if stored != Counter({source: record["calls"] for source, record in kept.get(embryo, {}).items()}):
            raise StoredCallsDiffer
        changes = one_change_each(own)
        listed[embryo] = [change for change in changes if any(map(_is_long, change))]
        shorter[embryo] = len(changes) - len(listed[embryo])
    long_calls = {
        record.variant_id: record for changes in listed.values() for change in changes for record in change
    }
    annotated = {
        record.variant_id: record
        for record in await _with_structural_annotations(context, list(long_calls.values()))
    }
    bands = await _fetch_structural_cytoband_map(
        session, assembly_id=context.assembly_id, records=list(annotated.values())
    )
    pedigree = _family_pedigree(context)
    return PgtCopyNumberOut(
        longer_than=LONGER_THAN,
        embryos=[
            PgtEmbryoCopyNumberOut(
                sample=embryo,
                callers=[_caller(source, record) for source, record in sorted(kept.get(embryo, {}).items())],
                changes=[
                    _change(embryo, [annotated[record.variant_id] for record in change], bands, pedigree)
                    for change in listed[embryo]
                ],
                shorter_calls=shorter[embryo],
            )
            for embryo in embryos
        ],
    )


async def _segment_records(
    session: AsyncSession, context: FamilyMetadataContext, embryos: Sequence[str]
) -> dict[str, dict[str, Any]]:
    """Of each embryo with segments of a segment caller, by the caller's source, what its calls were
    made with (``segment_calls.segment_calls_record``)."""
    names = {context.sample_name_to_uuid[embryo]: embryo for embryo in embryos}
    rows = await session.execute(
        text(
            """
            SELECT sample_id::text AS sample_uuid, source, metadata -> CAST(:record_key AS text) AS record
            FROM sample_interval_track_sources
            WHERE sample_id = ANY(CAST(:sample_uuids AS uuid[]))
              AND track_type = 'segments'
              AND source = ANY(CAST(:sources AS text[]))
            """
        ),
        {"record_key": SEGMENT_CALLS_KEY, "sample_uuids": uuid_values(names), "sources": sorted(SEGMENT_CALLERS)},
    )
    kept: dict[str, dict[str, Any]] = {}
    for row in rows.mappings().all():
        kept.setdefault(names[row["sample_uuid"]], {})[row["source"]] = row["record"]
    return kept


def mosaic_percent(bound: float) -> int | None:
    """From about which percentage of the cells a gain or a loss of one copy beside two is past
    ``bound``, a log2 ratio: ``f`` of the cells with three copies read log2((2 + f) / 2), with one copy
    log2((2 - f) / 2). None when not even every cell is. A calculation, without noise."""
    share = abs(2 * 2**bound - 2)
    return round(100 * share) if share <= 1 else None


def _caller(source: str, record: Mapping[str, Any]) -> PgtSegmentCallerOut:
    return PgtSegmentCallerOut(
        source=source,
        gain_log2=record["gain_log2"],
        loss_log2=record["loss_log2"],
        min_length_kb=record["min_length_kb"],
        bound_profiles=record["bound_profiles"],
        gain_mosaic_percent=mosaic_percent(record["gain_log2"]),
        loss_mosaic_percent=mosaic_percent(record["loss_log2"]),
        karyotype=record["karyotype"],
        unread_chromosomes=record["unread_chromosomes"],
    )


def _is_long(record: StructuralVariantRecord) -> bool:
    return record.end - record.start > LONGER_THAN


def _is_one_change(one: StructuralVariantRecord, other: StructuralVariantRecord) -> bool:
    """Whether two callers' calls are one gain or loss: one caller's two calls never are."""
    return (
        one.source != other.source
        and (one.chr, one.sv_type) == (other.chr, other.sv_type)
        and same_sv_span((one.start, one.end), (other.start, other.end))
    )


def one_change_each(records: Sequence[StructuralVariantRecord]) -> list[list[StructuralVariantRecord]]:
    """An embryo's calls, those of one gain or loss together, in genome order."""
    changes: list[list[StructuralVariantRecord]] = []
    for record in sorted(records, key=lambda call: (chromosome_sort_key(call.chr), call.start, call.end, call.source)):
        for change in changes:
            if all(_is_one_change(called, record) for called in change):
                change.append(record)
                break
        else:
            changes.append([record])
    return changes


def _change(
    embryo: str,
    records: Sequence[StructuralVariantRecord],
    bands: Mapping[str, CytobandSpan],
    pedigree: FamilyPedigree,
) -> PgtCopyNumberChangeOut:
    change = copy_change(records[0].sv_type)
    assert change is not None  # a segment call is a DEL or a DUP
    return PgtCopyNumberChangeOut(
        chr=records[0].chr,
        change=change,
        calls=[
            _segment_call(embryo, record, cytoband=bands.get(record.variant_id), pedigree=pedigree)
            for record in records
        ],
    )


def _segment_call(
    embryo: str, record: StructuralVariantRecord, *, cytoband: CytobandSpan | None, pedigree: FamilyPedigree
) -> PgtSegmentCallOut:
    """The embryo's own call: another member's call of the same segment has a ratio of its own."""
    [segment] = [entry["segment"] for entry in record.annotations if entry.get("sample") == embryo]
    return PgtSegmentCallOut.model_validate(
        {
            "source": record.source,
            "start": record.start,
            "end": record.end,
            "log2_ratio": jsonb_float(segment["log2_ratio"]),
            "expected_log2": jsonb_float(segment["expected_log2"]),
            "iscn": structural_variant_iscn(
                record,
                [call for call in record.calls if call.sample == embryo],
                change=copy_change(record.sv_type),
                cytoband=cytoband,
                log2_ratios=segment_log2_ratios(record),
                pedigree=pedigree,
            ),
        }
    )
