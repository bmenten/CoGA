"""What the parents of a child, and its other relatives, show of its SV beside the calls in its own row.

HiFiCNV, WisecondorX, QDNAseq, Sniffles, Spectre and a manual file call each sample apart, so a
parent whose call lies a few bases from the child's has an SV of another ID, in a row of its own.
Two things are read of such a parent, for the SVs a child with a parent in the family carries
(``structural_variant_inheritance.reads_parent_calls``), each in one query for all the SVs a reader
shows:

* **Their own call** (``with_parent_calls``): the same SV by the rule of the "In CoGA" count
  (``sv_cohort_recurrence``: spans that overlap by 80 % of the longer one, breakpoints 1 kb apart),
  by the same caller, as callers place breakpoints differently, and so in the same analysis. An
  insertion must also state a similar length (``other_sv_length``), and one of unknown length is
  matched with none: two insertions on one spot can be two events. Such a call gives the SV its
  inheritance, so a false match would hide a de novo SV. The SV→gene index reads every relative's call
  of an SV this way (``with_family_calls``), so that one SV called apart in two siblings is one.
* **Their depth over a CNV** (``with_parent_depths``), where no parent has such a call: the median
  log2 ratio of the bins the same caller stored for the parent there, and how many. The bins, not
  the segments: a segment is the caller's own smoothing, and would only repeat the call it missed.
  It is a number for the reader to judge, with no verdict. It is ``not measured`` where the parent
  has no such track, where the track does not hold log2 ratios (``coverage_track_content``: a HiFiCNV
  depth stored as read), and where the bins cover less than half of the CNV: HiFiCNV's bins without
  any read are not stored, so a parent without bins is never read as normal. It is read of losses and
  gains on chromosomes 1 to 22, as the level a caller expects on X and Y differs by caller and sex,
  and not of an embryo's: whether the parent carries the CNV says nothing of how an aneuploidy arose.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import replace
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from .clickhouse_family_shared import _execute_clickhouse
from .clickhouse_interval_tracks import (
    _interval_table_name,
    ensure_clickhouse_interval_table,
    interval_track_normalizations_by_sample,
)
from .clickhouse_variant_records import ParentSvDepth, RelativeSvCall, StructuralVariantRecord
from .compound_het_phase import FamilyPedigree
from .coverage_read_depth import COVERAGE_TRACK_TYPE, LOG2_RATIO, coverage_track_content
from .data_scope import AUTOSOMES
from .family_metadata_context import FamilyMetadataContext
from .hash_chain import jsonb_float
from .structural_variant_inheritance import (
    carrying_children,
    parent_samples,
    reads_parent_calls,
    structural_parents,
)
from .sv_cohort_recurrence import INSERTION_KIND, family_structural_variant_calls, other_sv_length
from .sv_copy_change import GAIN_KINDS, LOSS_KINDS, sv_kind

# The callers whose bins are stored beside their calls, as the coverage track of the same source.
_DEPTH_CALLERS = frozenset({"hificnv", "wisecondorx", "qdnaseq"})
# The share of a CNV a parent's bins cover, at least, for their median to be shown: half.
_MIN_COVERED = (1, 2)
# The width of the windows bins and CNVs are joined on, in bases.
_WINDOW = 1 << 20


def _other_insertion(record: StructuralVariantRecord, length: int | None) -> bool:
    """Whether a call of ``length`` near the insertion ``record`` is another one, or cannot be told
    from one; no SV of another type is."""
    if sv_kind(record.sv_type) != INSERTION_KIND:
        return False
    return record.sv_len is None or other_sv_length(abs(record.sv_len), length)


async def _with_relative_calls(
    context: FamilyMetadataContext,
    records: Sequence[StructuralVariantRecord],
    relatives: Callable[[StructuralVariantRecord], Collection[str]],
) -> list[StructuralVariantRecord]:
    """``records``, the family's SVs, each whose caller calls every sample apart
    (``reads_parent_calls``) with the calls of it that its ``relatives`` have under another ID
    (``relative_calls``): one query for all of them, and none where no SV has a relative to read."""
    asked = {
        record.variant_key: (record, samples)
        for record in records
        if record.variant_key is not None and reads_parent_calls(record) and (samples := relatives(record))
    }
    if not asked or not context.assembly_name:
        return list(records)
    params: dict[str, Any] = {"family_guid": context.family_uuid, "sv_keys": tuple(sorted(asked))}
    query = family_structural_variant_calls(
        context.assembly_name,
        ["e.family_guid = %(family_guid)s", "e.sign = 1", "e.key IN %(sv_keys)s"],
        params=params,
    )
    found: dict[int | None, list[RelativeSvCall]] = defaultdict(list)
    for key, variant_id, first, last, length, carriers in sorted(await _execute_clickhouse(query, params)):
        record, samples = asked[key]
        if not _other_insertion(record, length):
            found[key].extend(
                RelativeSvCall(sample=sample, variant_id=variant_id, start=first, end=last)
                for sample in sorted(carriers)
                if sample in samples
            )
    return [
        replace(record, relative_calls=tuple(found[record.variant_key])) if record.variant_key in found else record
        for record in records
    ]


async def with_parent_calls(
    context: FamilyMetadataContext, records: Sequence[StructuralVariantRecord], pedigree: FamilyPedigree
) -> list[StructuralVariantRecord]:
    """``records``, the family's SVs, each with the parents' own calls of it."""
    shown = context.sample_name_to_uuid.keys()
    return await _with_relative_calls(
        context, records, lambda record: shown & parent_samples(pedigree, carrying_children(record, pedigree))
    )


async def with_family_calls(
    context: FamilyMetadataContext, records: Sequence[StructuralVariantRecord], samples: Collection[str]
) -> list[StructuralVariantRecord]:
    """``records``, the family's SVs, each with the own calls of it of all its ``samples``."""
    return await _with_relative_calls(context, records, lambda _record: samples)


def _depth_parents(
    record: StructuralVariantRecord, pedigree: FamilyPedigree, embryos: frozenset[str]
) -> tuple[str, ...]:
    """The parents' samples whose depth over ``record`` is read; none where it is not."""
    if record.chr not in AUTOSOMES or sv_kind(record.sv_type) not in LOSS_KINDS | GAIN_KINDS:
        return ()
    if any(parent.call for parent in structural_parents(record, pedigree)) or not reads_parent_calls(record):
        return ()
    children = [child for child in carrying_children(record, pedigree) if embryos.isdisjoint(child)]
    return tuple(parent_samples(pedigree, children))


# The bins of the samples' coverage tracks whose middle lies in a CNV, by CNV (its key) and sample. A
# bin has one middle, so it counts once in a CNV, and is found in one window of it.
_BINS_OVER_CNVS = """
    SELECT cnv.key, bin.sample_guid, quantileExact(0.5)(bin.value), count(), sum(bin.length)
    FROM (
        SELECT sample_guid, source, chrom, assumeNotNull(value) AS value, end - start AS length,
               intDiv(start + end, 2) AS middle
        FROM {table}
        WHERE family_guid = %(family_guid)s AND sample_guid IN %(samples)s AND track_type = %(track_type)s
          AND chrom IN %(read_chroms)s AND source IN %(read_sources)s AND value IS NOT NULL
    ) AS bin
    INNER JOIN (
        SELECT span.1 AS key, span.2 AS source, span.3 AS chrom, span.4 AS first, span.5 AS last, cnv_window
        FROM (SELECT arrayJoin(arrayZip(%(keys)s, %(sources)s, %(chroms)s, %(firsts)s, %(lasts)s)) AS span)
        ARRAY JOIN range(intDiv(span.4, %(window)s), intDiv(span.5, %(window)s) + 1) AS cnv_window
    ) AS cnv
      ON bin.chrom = cnv.chrom AND bin.source = cnv.source AND intDiv(bin.middle, %(window)s) = cnv.cnv_window
    WHERE bin.middle BETWEEN cnv.first AND cnv.last
    GROUP BY cnv.key, bin.sample_guid
"""


async def _median_depths(
    context: FamilyMetadataContext,
    assembly_name: str,
    cnvs: Sequence[StructuralVariantRecord],
    samples: Mapping[str, str],
) -> dict[tuple[int | None, str], ParentSvDepth]:
    """The median log2 ratio of the bins that the caller of each of ``cnvs`` stored over it for each
    of ``samples`` (name by uuid), by the CNV's key and the sample, where they cover enough of it."""
    await ensure_clickhouse_interval_table(assembly_name)
    spans = {cnv.variant_key: (min(cnv.start, cnv.end), max(cnv.start, cnv.end)) for cnv in cnvs}
    sources, chroms = [str(cnv.source) for cnv in cnvs], [cnv.chr for cnv in cnvs]
    rows = await _execute_clickhouse(
        _BINS_OVER_CNVS.format(table=_interval_table_name(assembly_name)),
        {
            "family_guid": context.family_uuid,
            "samples": tuple(samples),
            "track_type": COVERAGE_TRACK_TYPE,
            "read_chroms": tuple(sorted(set(chroms))),
            "read_sources": tuple(sorted(set(sources))),
            "keys": list(spans),
            "sources": sources,
            "chroms": chroms,
            "firsts": [first for first, _last in spans.values()],
            "lasts": [last for _first, last in spans.values()],
            "window": _WINDOW,
        },
    )
    share, whole = _MIN_COVERED
    depths: dict[tuple[int | None, str], ParentSvDepth] = {}
    for key, sample_uuid, log2, bins, covered in rows:
        first, last = spans[key]
        if covered * whole >= (last - first) * share:
            depths[key, samples[sample_uuid]] = ParentSvDepth(log2=jsonb_float(round(float(log2), 2)), bins=int(bins))
    return depths


async def with_parent_depths(
    session: AsyncSession,
    context: FamilyMetadataContext,
    records: Sequence[StructuralVariantRecord],
    pedigree: FamilyPedigree,
) -> list[StructuralVariantRecord]:
    """``records``, each with its parents' calls (``with_parent_calls``), with the parents' depth over
    each CNV none of them has a call of (``parent_depths``)."""
    embryos = frozenset(
        str(row["sample_id"]) for row in context.sample_rows if str(row.get("role") or "").lower() == "embryo"
    )
    parents_of = {
        record.variant_key: parents for record in records if (parents := _depth_parents(record, pedigree, embryos))
    }
    cnvs = [record for record in records if record.variant_key in parents_of and record.source in _DEPTH_CALLERS]
    samples = {
        context.sample_name_to_uuid[sample]: sample
        for cnv in cnvs
        for sample in parents_of[cnv.variant_key]
        if sample in context.sample_name_to_uuid
    }
    medians: dict[tuple[int | None, str], ParentSvDepth] = {}
    normalizations: Mapping[str, Mapping[str, Sequence[str]]] = {}
    if samples and context.assembly_name:
        medians = await _median_depths(context, context.assembly_name, cnvs, samples)
        normalizations = await interval_track_normalizations_by_sample(
            session, family_uuid=context.family_uuid, sample_uuid_to_name=samples, track_type=COVERAGE_TRACK_TYPE
        )

    def depth(record: StructuralVariantRecord, sample: str) -> ParentSvDepth:
        source = str(record.source)
        content = coverage_track_content(source, normalizations.get(sample, {}).get(source, ()))
        return medians.get((record.variant_key, sample), ParentSvDepth()) if content == LOG2_RATIO else ParentSvDepth()

    return [
        replace(record, parent_depths={sample: depth(record, sample) for sample in parents_of[record.variant_key]})
        if record.variant_key in parents_of
        else record
        for record in records
    ]
