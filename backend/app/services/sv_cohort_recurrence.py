"""How many other families in CoGA carry a family's structural variant.

A caller places an SV's breakpoints a little differently in every sample, so two calls of one
SV seldom share their coordinates, and the SV's id, which holds them, does not find it in
another family. Another family's call is the same SV when the two are of one kind on one
chromosome and

* for an SV that spans the reference (a deletion, a duplication, an inversion, a CNV): the two
  spans overlap by at least 80 % of the longer one (``RECIPROCAL_OVERLAP``, the owner's choice
  of 2026-12-01);
* for an insertion or a breakend, which a breakpoint places: the two breakpoints lie at most
  ``SAME_SV_MAX_DISTANCE`` (1 kb) apart and, for a breakend, so do their mates, on one
  chromosome (or neither names a mate).

The kinds are the types without their subtypes (``sv_kind``), a deletion's (``DEL``,
``LOSS``, ``CNV_LOSS``) one kind, a duplication's (``DUP``, ``GAIN``, ``CNV_GAIN``) another,
and a translocation's (``BND``, ``TRA``) one: so a ``DEL:ME`` is a deletion. A CNV, whose
direction only its copy numbers state, is matched with another CNV.

Every caller counts, whatever its technology, and every family on the assembly, in every
project, the user's or not, a family stored under two projects once: only the counts are
shown, never which families (the owner's decisions of 2026-12-01). A family carries the SV when
a sample of theirs has an alt call of it; the family searched counts nothing.

The match runs in ClickHouse as an equi-join on a bin of the start: each SV of the other
families falls in one bin, of a width (a power of two) its own length sets, and each SV of the
family is listed under the bins a match can fall in (``_BIN_KEYS``). Every pair the join finds
is then held to the rule. Only the other families' rows that start in a stretch of 2^20 bases
where a match can start are read further (``_REGIONS``): the rest of the assembly is passed over
on its chromosome and start alone (``PREWHERE``), before the costlier reading of its calls.
"""

from __future__ import annotations

from typing import Any, Sequence

from .clickhouse_variant_ids import _structural_table_name
from .family_variant_filters import TRANSLOCATION_SV_TYPES
from .genotypes import ALT_CLASSES, clickhouse_genotype_condition
from .sv_copy_change import GAIN_KINDS, LOSS_KINDS
from .sv_gene_index_service import SAME_SV_MAX_DISTANCE

# Two spans are one SV when their overlap is at least 4/5 of the longer span.
RECIPROCAL_OVERLAP = (4, 5)
# The kinds a breakpoint places; every other kind is matched on its span.
_POINT_KINDS = ("BND", "INS")
# The widths a span's bin can take: the powers of two up to the longest span a UInt32 holds.
_SPAN_WIDTHS = [1 << power for power in range(32)]
# The stretch the read of the other families' rows is narrowed by, in bases.
_REGION = 1 << 20


def _bind_rule(params: dict[str, Any]) -> None:
    numerator, denominator = RECIPROCAL_OVERLAP
    params.update(
        {
            "sv_recurrence_loss_kinds": tuple(sorted(LOSS_KINDS)),
            "sv_recurrence_gain_kinds": tuple(sorted(GAIN_KINDS)),
            "sv_recurrence_breakend_kinds": tuple(sorted(TRANSLOCATION_SV_TYPES)),
            "sv_recurrence_point_kinds": _POINT_KINDS,
            "sv_recurrence_widths": _SPAN_WIDTHS,
            "sv_recurrence_distance": SAME_SV_MAX_DISTANCE,
            "sv_recurrence_overlap_numerator": numerator,
            "sv_recurrence_overlap_denominator": denominator,
            "sv_recurrence_region": _REGION,
        }
    )


def _first(alias: str) -> str:
    """The lower of the start and the end of the entries rows ``alias``."""
    return f"least(toInt64({alias}.start), toInt64({alias}.end))"


def _sv_columns(alias: str) -> str:
    """The columns the rule reads of the entries rows ``alias``: the chromosome, the kind (the
    type without its subtypes, a deletion's and a duplication's types each read as one), and
    the span, the lower of start and end first. The type is read as stored, a few distinct
    values, so ClickHouse works out each one's kind once."""
    type_ = f"extract(upperUTF8(trimBoth({alias}.svType)), '^[^:]*')"
    return (
        f"{alias}.chrom AS sv_chrom,"
        f" multiIf({type_} IN %(sv_recurrence_loss_kinds)s, 'DEL',"
        f" {type_} IN %(sv_recurrence_gain_kinds)s, 'DUP',"
        f" {type_} IN %(sv_recurrence_breakend_kinds)s, 'BND', {type_}) AS sv_kind,"
        f" {_first(alias)} AS sv_first,"
        f" greatest(toInt64({alias}.start), toInt64({alias}.end)) AS sv_last"
    )


# The width of an SV's bin: 1 kb for a breakpoint, else the largest power of two not longer
# than the span. A matching span is at most 1.25 times as long, and starts at most a fifth of
# the longer span away: less than half the width of either's bin.
_WIDTH = (
    "if(sv_kind IN %(sv_recurrence_point_kinds)s, toUInt64(%(sv_recurrence_distance)s),"
    " roundDown(toUInt64(sv_last - sv_first + 1), %(sv_recurrence_widths)s))"
)
# The bins a match of the family's SV can fall in: for a breakpoint, its own bin and the two
# beside it; for a span, those three at its own width, half of it and twice it, the widths of
# every span 0.8 to 1.25 times as long.
_BIN_KEYS = (
    "arrayFlatten(arrayMap(width -> arrayMap(step -> (width, intDiv(sv_first, toInt64(width)) + step),"
    " [-1, 0, 1]), if(sv_kind IN %(sv_recurrence_point_kinds)s, [own_width],"
    " arrayFilter(width -> width > 0, [intDiv(own_width, 2), own_width, own_width * 2]))))"
)
def _region_key(chrom: str, region: str) -> str:
    """The stretch of ``_REGION`` bases an SV starts in, with its chromosome, as one number: a
    set of numbers is looked up fast, a set of (chromosome, stretch) pairs is not. Two
    stretches can share a number, and the join then decides."""
    return f"bitXor(cityHash64({chrom}), toUInt64({region}))"


# The stretches a match of the family's SV can start in: within 1 kb of a breakpoint, or a
# quarter of a span's length from its start (a fifth of a span at most 1.25 times as long).
_REGIONS = (
    "arrayMap(region -> " + _region_key("sv_chrom", "region") + ","
    " range(intDiv(greatest(sv_first - reach, 0), %(sv_recurrence_region)s),"
    " intDiv(sv_first + reach, %(sv_recurrence_region)s) + 1))"
)
_REACH = (
    "if(sv_kind IN %(sv_recurrence_point_kinds)s, toInt64(%(sv_recurrence_distance)s),"
    " intDiv(sv_last - sv_first + 1, 4) + 1)"
)
# The rule on a pair the join found, the family's SV ``t`` and another family's ``o``, but for
# a breakend's mate (``_SAME_MATE``): a breakpoint at most 1 kb from the other, or a span
# overlapping the other by 80 % of the longer.
_NEAR = (
    "if(t.sv_kind IN %(sv_recurrence_point_kinds)s,"
    " abs(o.sv_first - t.sv_first) <= %(sv_recurrence_distance)s,"
    " %(sv_recurrence_overlap_denominator)s"
    " * (least(o.sv_last, t.sv_last) - greatest(o.sv_first, t.sv_first) + 1)"
    " >= %(sv_recurrence_overlap_numerator)s"
    " * greatest(o.sv_last - o.sv_first + 1, t.sv_last - t.sv_first + 1))"
)
# The rest of the rule, on a pair ``p`` and the other family's mate ``om``: a breakpoint's mate
# on the chromosome of the family's, at most 1 kb from it, or neither with a mate. Only a
# breakend has one.
_SAME_MATE = (
    "(p.sv_kind NOT IN %(sv_recurrence_point_kinds)s"
    " OR (toString(ifNull(om.remoteChrom, '')) = p.mate_chrom"
    " AND abs(toInt64(ifNull(om.remoteStart, 0)) - p.mate_pos) <= %(sv_recurrence_distance)s))"
)


def _breakend_mates(details_table: str, condition: str) -> str:
    """The mates of the breakends of the ``details`` rows ``d`` that ``condition`` keeps, by the
    SV's key, which hashes its family: only a breakend has a mate."""
    return (
        f"(SELECT d.key AS key, d.remoteChrom AS remoteChrom, d.remoteStart AS remoteStart"
        f" FROM {details_table} AS d"
        f" PREWHERE {condition}"
        " AND upperUTF8(trimBoth(d.svType)) IN %(sv_recurrence_breakend_kinds)s)"
    )


def _carries(params: dict[str, Any]) -> str:
    """A genotype ``gt`` with an alt allele: a call of a sample that carries the SV."""
    return clickhouse_genotype_condition("gt", ALT_CLASSES, param="sv_recurrence_alt_genotypes", params=params)


def _matches(assembly_name: str, family_rows: Sequence[str], *, params: dict[str, Any]) -> str:
    """The pairs of an SV of the family that ``family_rows`` keeps (clauses on the entries rows
    ``e``, binding ``family_guid``) and another family's call of it, alias ``p``: the family's
    SV ``key``, the other ``family`` and that family's calls (``sample_ids``, ``gts``), which a
    query reads only when it counts the samples. The other families' mates are read last, of
    the breakends where a match can start, for the pairs the join keeps: joined to every row of
    the assembly, they would cost more than the rest of the match."""
    _bind_rule(params)
    entries = _structural_table_name(assembly_name, "entries")
    details = _structural_table_name(assembly_name, "variants/details")
    family = f"""
        SELECT
            e.key AS key,
            {_sv_columns("e")},
            toString(ifNull(tm.remoteChrom, '')) AS mate_chrom,
            toInt64(ifNull(tm.remoteStart, 0)) AS mate_pos,
            {_WIDTH} AS own_width,
            {_REACH} AS reach
        FROM {entries} AS e
        LEFT JOIN {_breakend_mates(details, "d.family_guid = %(family_guid)s")} AS tm
          ON tm.key = e.key
        WHERE {" AND ".join(family_rows)}
        LIMIT 1 BY e.key
    """
    def in_regions(alias: str) -> str:
        """The rows ``alias`` that start where a match can start: read first, on their
        chromosome and span alone, before the family (a long text) of the few they keep."""
        region = _region_key(f"{alias}.chrom", f"intDiv({_first(alias)}, %(sv_recurrence_region)s)")
        return f"{region} IN (SELECT arrayJoin({_REGIONS}) FROM ({family}))"

    others = f"""
        SELECT
            o.key AS other_key,
            o.family_guid AS family,
            {_sv_columns("o")},
            {_WIDTH} AS sv_width,
            intDiv(sv_first, toInt64(sv_width)) AS sv_bin,
            o.calls.sampleId AS sample_ids,
            o.calls.gt AS gts
        FROM {entries} AS o
        PREWHERE o.sign = 1 AND {in_regions("o")}
        WHERE o.family_guid != %(family_guid)s AND arrayExists(gt -> {_carries(params)}, o.calls.gt)
    """
    targets = f"""
        SELECT key, sv_chrom, sv_kind, sv_first, sv_last, mate_chrom, mate_pos,
               bin_key.1 AS sv_width, bin_key.2 AS sv_bin
        FROM ({family})
        ARRAY JOIN {_BIN_KEYS} AS bin_key
    """
    pairs = f"""
        SELECT t.key AS key, t.sv_kind AS sv_kind, t.mate_chrom AS mate_chrom, t.mate_pos AS mate_pos,
               o.other_key AS other_key, o.family AS family, o.sample_ids AS sample_ids, o.gts AS gts
        FROM ({others}) AS o
        INNER JOIN ({targets}) AS t
          ON o.sv_chrom = t.sv_chrom AND o.sv_kind = t.sv_kind
         AND o.sv_width = t.sv_width AND o.sv_bin = t.sv_bin
        WHERE {_NEAR}
    """
    return f"""
        ({pairs}) AS p
        LEFT JOIN {_breakend_mates(details, in_regions("d"))} AS om
          ON om.key = p.other_key
        WHERE {_SAME_MATE}
    """


def structural_recurrence_counts(
    assembly_name: str, family_rows: Sequence[str], *, params: dict[str, Any]
) -> str:
    """A query of ``(key, other_families, other_samples)``: for each SV of the family that
    ``family_rows`` keeps (clauses on the entries rows ``e``, binding ``family_guid``) and that
    another family carries, how many other families and how many of their samples carry it.
    An SV no other family carries has no row."""
    matches = _matches(assembly_name, family_rows, params=params)
    carriers = f"arrayFilter((sample, gt) -> {_carries(params)}, p.sample_ids, p.gts)"
    return f"""
        SELECT
            p.key AS key,
            uniqExact(p.family) AS other_families,
            uniqExactArray(arrayMap(sample -> (p.family, sample), {carriers})) AS other_samples
        FROM {matches}
        GROUP BY p.key
    """


def recurrent_structural_variant_clause(
    assembly_name: str,
    family_rows: Sequence[str],
    max_other_families: int,
    *,
    params: dict[str, Any],
) -> str:
    """The clause, on the family's entries rows ``e``, that leaves out an SV more than
    ``max_other_families`` other families carry; ``family_rows`` are the search's clauses of
    the family's rows, which the count reads. It counts families alone: their samples are
    not read."""
    params["max_other_families"] = int(max_other_families)
    matches = _matches(assembly_name, family_rows, params=params)
    return (
        f"e.key NOT IN (SELECT p.key FROM {matches} GROUP BY p.key"
        " HAVING uniqExact(p.family) > %(max_other_families)s)"
    )
