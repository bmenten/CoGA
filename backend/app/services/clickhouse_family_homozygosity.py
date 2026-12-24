"""The reads of a family's genotypes that its homozygous stretches and parental origin rest on
(``homozygosity``): one pass over one callset, counted per window in ClickHouse, and the deletions
CoGA holds over a region.

A genome holds millions of rows, so no row leaves ClickHouse: the pass gives a row per 100 kb window
of the autosomes, with each member's counts and each trio's. A worker process keeps what they show
(``kept_computations``) for as long as the family's small-variant data version stands.

What counts, at an SNV (one base for one base):

* a heterozygous or homozygous ALT call that passed its caller's FILTER, from a genotype quality of
  ``MIN_GENOTYPE_QUALITY`` and a depth of ``MIN_DEPTH``, each where the caller gives it;
* a reference call from the same genotype quality, for the trios alone. A member without a call at a
  site of a callset of one file per sample is read as reference, as the Sample QC reads it: its own
  file has no record there. A joint callset calls every member at every site, so there it never
  happens. A window in which a child or a parent has no call of its own at all is not read for the
  trio: a file cut short, or a region without reads, would read as reference throughout.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .assembly_lengths import chromosome_lengths
from .clickhouse_family_shared import _execute_clickhouse
from .clickhouse_family_sv_search import _fetch_structural_variant_rows
from .clickhouse_variant_ids import _small_table_name, _xpos
from .clickhouse_variant_storage import get_family_small_variant_data_version
from .family_metadata_context import FamilyMetadataContext
from .family_variant_filters import StructuralVariantQueryFilters
from .genotypes import HET, HOM_ALT, HOM_REF, clickhouse_genotype_condition, genotype_has_alt
from .homozygosity import (
    AUTOSOMES,
    MIN_DEPTH,
    WINDOW,
    MemberReading,
    MemberWindow,
    OneParentRegion,
    TrioReading,
    TrioWindow,
    read_member,
    read_trio,
)
from .kept_computations import KeptComputations
from .sample_integrity_qc import MIN_GENOTYPE_QUALITY
from .small_variant_locus_filters import _PASSING_FILTER_VALUES
from .sv_copy_change import COPY_LOSS, copy_change
from .variant_query_common import _XPOS_LAST_POSITION, _visible_clickhouse_sample_ids

# A child, its father and its mother, each by the sample read of it.
Trio = tuple[str, str, str]

# What a member's call says at a site: nothing usable, or its genotype; or that it has no call there.
_UNUSABLE, _REFERENCE, _HETEROZYGOUS, _HOMOZYGOUS, _NO_RECORD = range(5)
_BASES_PER_RANK = _XPOS_LAST_POSITION + 1


@dataclass(frozen=True, slots=True)
class GenotypeReading:
    """What a callset's genotypes show: each member's stretches (no entry: the member has no call in
    the callset), and each trio's regions."""

    members: dict[str, MemberReading]
    trios: dict[Trio, TrioReading]


@dataclass(frozen=True, slots=True)
class _ReadingKey:
    family_uuid: str
    assembly_name: str
    project_ids: tuple[str, ...]
    source: str


@dataclass(frozen=True, slots=True)
class _ReadingInputs:
    """What a reading is made from besides the family's rows: their data version, the members read,
    those whose own FILTER a row can hold, and the trios."""

    data_version: str | None
    members: tuple[str, ...]
    visible: tuple[str, ...]
    trios: tuple[Trio, ...]


# How many readings a worker process keeps, each a few kilobytes.
MAX_KEPT_READINGS = 64
_KEPT_READINGS: KeptComputations[_ReadingKey, _ReadingInputs, GenotypeReading] = KeptComputations(MAX_KEPT_READINGS)


async def read_family_genotypes(
    context: FamilyMetadataContext, *, assembly_name: str, source: str, members: Sequence[str], trios: Sequence[Trio]
) -> GenotypeReading:
    """What the callset ``source`` shows of ``members`` and ``trios`` (whose samples are among them),
    kept by this worker process until the family's small variants change."""

    async def data_version() -> str:
        return await get_family_small_variant_data_version(assembly_name, context.family_uuid)

    inputs = _ReadingInputs(
        # First: a write of the family's variants after it moves it.
        data_version=await data_version(),
        members=tuple(members),
        visible=tuple(_visible_clickhouse_sample_ids(context)),
        trios=tuple(trios),
    )
    key = _ReadingKey(context.family_uuid, assembly_name, tuple(sorted(context.project_ids)), source)
    return await _KEPT_READINGS.result(key, inputs, lambda: _read(key, inputs), data_version)


async def _read(key: _ReadingKey, inputs: _ReadingInputs) -> GenotypeReading:
    query, params = _window_query(key, inputs)
    rows = await _execute_clickhouse(query, params)
    # A row per window of the genome, tens of thousands: read in a worker thread, off the event loop.
    return await asyncio.to_thread(_reading, rows, inputs, chromosome_lengths(key.assembly_name) or {})


def _window_query(key: _ReadingKey, inputs: _ReadingInputs) -> tuple[str, dict[str, Any]]:
    """The one pass over the callset: per window, each member's heterozygous and homozygous SNVs,
    their mean depth and its calls, then each trio's sites that tell, by what the child shows."""
    params: dict[str, Any] = {
        "family_guid": key.family_uuid,
        "project_ids": key.project_ids,
        "source": key.source,
        "first": _xpos(AUTOSOMES[0], 1),
        "last": _xpos(AUTOSOMES[-1], _XPOS_LAST_POSITION),
        "min_genotype_quality": MIN_GENOTYPE_QUALITY,
        "min_depth": MIN_DEPTH,
        "passing_filter_values": _PASSING_FILTER_VALUES,
        "visible_sample_ids": inputs.visible,
    }
    # The columns' numbers are this function's own; every value is bound.
    calls: list[str] = []
    counts: list[str] = []
    for number, member in enumerate(inputs.members):
        params[f"member_{number}"] = member
        gt = f"arrayElement(e.calls.gt, at_{number})"
        is_het = clickhouse_genotype_condition(gt, {HET}, param="gt_het", params=params)
        is_hom = clickhouse_genotype_condition(gt, {HOM_ALT}, param="gt_hom", params=params)
        is_reference = clickhouse_genotype_condition(gt, {HOM_REF}, param="gt_ref", params=params)
        # A call has passed when its own FILTER has (a callset of one file per sample), else its row's.
        passed = (
            f"arrayAll(value -> value IN %(passing_filter_values)s, "
            f"if(own_filtered, arrayElement(e.calls.filters, at_{number}), e.filters))"
        )
        calls.append(
            f"indexOf(e.calls.sampleId, %(member_{number})s) AS at_{number}, "
            f"arrayElement(e.calls.dp, at_{number}) AS depth_{number}, "
            f"multiIf(at_{number} = 0, {_NO_RECORD}, "
            f"ifNull(arrayElement(e.calls.gq, at_{number}) < %(min_genotype_quality)s, 0), {_UNUSABLE}, "
            f"{is_reference}, {_REFERENCE}, "
            f"ifNull(depth_{number} < %(min_depth)s, 0) OR NOT {passed}, {_UNUSABLE}, "
            f"{is_het}, {_HETEROZYGOUS}, {is_hom}, {_HOMOZYGOUS}, {_UNUSABLE}) AS call_{number}"
        )
        counts.append(
            f"countIf(call_{number} = {_HETEROZYGOUS}), countIf(call_{number} = {_HOMOZYGOUS}), "
            f"avgIf(depth_{number}, call_{number} IN ({_HETEROZYGOUS}, {_HOMOZYGOUS})), "
            f"countIf(call_{number} != {_NO_RECORD})"
        )
    reference = f"IN ({_REFERENCE}, {_NO_RECORD})"
    for trio in inputs.trios:
        child, father, mother = (f"call_{inputs.members.index(sample)}" for sample in trio)
        father_alone = f"({father} = {_HOMOZYGOUS} AND {mother} {reference})"
        mother_alone = f"({mother} = {_HOMOZYGOUS} AND {father} {reference})"
        counts.append(
            f"countIf(({father_alone} OR {mother_alone}) AND {child} = {_HETEROZYGOUS}), "
            f"countIf(({father_alone} AND {child} = {_HOMOZYGOUS}) OR ({mother_alone} AND {child} {reference})), "
            f"countIf(({mother_alone} AND {child} = {_HOMOZYGOUS}) OR ({father_alone} AND {child} {reference}))"
        )
    # A family of no project is read whole, as every reader of its rows reads it.
    in_projects = "AND e.project_guid IN %(project_ids)s" if key.project_ids else ""
    query = f"""
        SELECT rank, window, {', '.join(counts)}
        FROM (
            SELECT
                intDiv(e.xpos, {_BASES_PER_RANK}) AS rank,
                intDiv(modulo(e.xpos, {_BASES_PER_RANK}) - 1, {WINDOW}) AS window,
                arrayExists(
                    (sample, own) -> sample IN %(visible_sample_ids)s AND notEmpty(own),
                    e.calls.sampleId, e.calls.filters
                ) AS own_filtered,
                {', '.join(calls)}
            FROM {_small_table_name(key.assembly_name, 'entries')} AS e
            WHERE e.family_guid = %(family_guid)s
              {in_projects}
              AND e.source = %(source)s
              AND e.sign = 1
              AND e.xpos BETWEEN %(first)s AND %(last)s
              AND length(e.ref) = 1 AND length(e.alt) = 1 AND e.alt != '*'
            -- A family linked to two projects holds each variant once in each.
            LIMIT 1 BY e.key
        )
        GROUP BY rank, window
        ORDER BY rank, window
    """
    return query, params


def _reading(
    rows: Sequence[Sequence[Any]], inputs: _ReadingInputs, lengths: Mapping[str, int]
) -> GenotypeReading:
    members: dict[str, dict[str, list[MemberWindow]]] = {name: defaultdict(list) for name in inputs.members}
    trios: dict[Trio, dict[str, list[TrioWindow]]] = {trio: defaultdict(list) for trio in inputs.trios}
    called: set[str] = set()
    for rank, window, *counts in rows:
        chromosome, index = AUTOSOMES[int(rank) - 1], int(window)
        values = iter(counts)
        called_here: set[str] = set()
        for name in inputs.members:
            het, hom, depth, calls = (next(values) for _ in range(4))
            if calls:
                called_here.add(name)
            if het or hom:
                members[name][chromosome].append(MemberWindow(index, int(het), int(hom), _depth(depth)))
        for trio in inputs.trios:
            both, only_father, only_mother = (int(next(values)) for _ in range(3))
            if called_here.issuperset(trio):
                trios[trio][chromosome].append(TrioWindow(index, both, only_father, only_mother))
        called |= called_here
    return GenotypeReading(
        members={name: read_member(windows, lengths) for name, windows in members.items() if name in called},
        trios={trio: read_trio(windows, members[trio[0]], lengths) for trio, windows in trios.items()},
    )


def _depth(value: float | None) -> float | None:
    """A window's mean depth: None, or not a number, where no call gives one."""
    return float(value) if value is not None and value == value else None


# A deletion names a region when it alone covers this share of it.
MIN_DELETION_OVERLAP = 0.5


async def deletions_over(context: FamilyMetadataContext, sample: str, region: OneParentRegion) -> list[str]:
    """The deletions CoGA holds for ``sample`` over at least half of ``region``, in words: their type
    and place, and their caller. Of every analysis the reading is of."""
    filters = StructuralVariantQueryFilters(
        page=1, page_size=1, chromosome=region.chromosome, start=region.start, end=region.end, overlap=True
    )
    records = await _fetch_structural_variant_rows(context, filters, call_sample_names=[sample])
    held = []
    for record in records:
        overlap = min(record.end, region.end) - max(record.start, region.start)
        own = [(call.sample, call.gt, call.copy_number) for call in record.calls if call.sample == sample]
        if (
            overlap >= (region.end - region.start) * MIN_DELETION_OVERLAP
            and copy_change(record.sv_type, own) == COPY_LOSS
            and any(genotype_has_alt(gt) for _sample, gt, _copies in own)
        ):
            held.append(f"{record.sv_type} {region.chromosome}:{record.start:,}-{record.end:,} ({record.source})")
    return sorted(held)
