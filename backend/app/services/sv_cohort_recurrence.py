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

Every caller counts, whatever its technology, and every patient family on the assembly, in every
project, the user's or not, a family stored under two projects once: only the counts are
shown, never which families (the owner's decisions of 2026-12-01). By the same rule a family's SV
finds the reviews of it in the families the reader may open, which are named
(``earlier_sv_classifications``, ``reviewed_structural_variants``), an SV the family had before an
import the call that replaced it (``same_structural_variants_now``), and a child's SV its parents'
own calls of it (``family_structural_variant_calls``). A family carries the SV when a sample of
theirs has an alt call of it; the family searched counts nothing, and neither does an embryo
(``uncounted_carrier``, the owner's decision of 2026-12-21): an embryo's aneuploidy or large CNV
says nothing about an SV being common, and PGT families' embryos would otherwise hide
a proband's matching call from a list that leaves out SVs many families carry. Nor does any sample
of a control, an EQA or a training family (``family_purpose``).

The other families' SVs are read from ``SV/cohort_sites`` (``cohort_site_rows``): one row per
family, SV and span, of the SVs a sample of the family carries, with the samples that carry it
and a breakend's mate, sorted by chromosome, kind and a bin of the start. Each SV falls in one
bin, of a width (a power of two) its own length sets; each SV of the family is listed under the
bins a match can fall in (``_BIN_KEYS``), and the read takes the rows of those bins alone, by
the table's sort key. Every pair it finds is then held to the rule. The SV writers keep the
table (``clickhouse_variant_storage``): the rows of every SV a family's write stores, gone with
its delete, and built again from the family's ``entries`` after a change of its projects.
"""

from __future__ import annotations

from typing import Any, Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .clickhouse_variant_ids import _structural_table_name
from .family_purpose import COUNTED_FAMILY
from .family_variant_filters import TRANSLOCATION_SV_TYPES
from .genotypes import ALT_CLASSES, clickhouse_genotype_condition
from .sv_copy_change import GAIN_KINDS, LOSS_KINDS

# Two spans are one SV when their overlap is at least 4/5 of the longer span.
RECIPROCAL_OVERLAP = (4, 5)
# How far apart the breakpoints of two insertions or breakends may lie and still be one SV, a
# distance commonly used to merge SV calls across samples: a caller run on each sample apart places
# them a little differently in each.
SAME_SV_MAX_DISTANCE = 1_000
# The kinds a breakpoint places; every other kind is matched on its span.
INSERTION_KIND = "INS"
_POINT_KINDS = ("BND", INSERTION_KIND)
# The widths a span's bin can take: the powers of two up to the longest span a UInt32 holds.
_SPAN_WIDTHS = [1 << power for power in range(32)]
# The columns of ``SV/cohort_sites``, in the order ``cohort_site_rows`` selects them.
COHORT_SITE_COLUMNS = (
    "chrom",
    "kind",
    "width",
    "bin",
    "first_pos",
    "last_pos",
    "family_guid",
    "source",
    "key",
    "mate_chrom",
    "mate_pos",
    "carriers",
)


def same_sv_span(one: tuple[int, int], other: tuple[int, int]) -> bool:
    """Whether two spans of one kind on one chromosome, each its first and its last base, are one SV:
    they overlap by at least 80 % of the longer one (``RECIPROCAL_OVERLAP``)."""
    numerator, denominator = RECIPROCAL_OVERLAP
    shared = min(one[1], other[1]) - max(one[0], other[0]) + 1
    longest = max(last - first + 1 for first, last in (one, other))
    return shared * denominator >= longest * numerator


def other_sv_length(one: int | None, other: int | None) -> bool:
    """Whether two lengths, without their signs, are of another event: one is not known, or the
    shorter is less than 80 % of the longer, as two spans that are the same SV overlap
    (``RECIPROCAL_OVERLAP``). Two runs of a caller state an insertion's length a few bases apart."""
    if one is None or other is None:
        return one != other
    numerator, denominator = RECIPROCAL_OVERLAP
    return min(one, other) * denominator < max(one, other) * numerator


def uncounted_carrier(family_guid: str, sample: str) -> str:
    """A sample whose calls count for no family, as the count names it: its family's id
    and its own, a tab between them, which a sample id never holds (``family_identifiers``)."""
    return f"{family_guid}\t{sample}"


async def uncounted_carriers(session: AsyncSession) -> list[str]:
    """The samples whose calls count for no family: every family's embryos, and every member of a
    family that is no patient's (``family_purpose.COUNTED_FAMILY``)."""
    rows = await session.execute(
        text(
            "SELECT fm.family_id::text, s.sample_id FROM family_members fm"
            " JOIN samples s ON s.id = fm.sample_id JOIN families f ON f.id = fm.family_id"
            f" WHERE fm.role = 'embryo' OR NOT ({COUNTED_FAMILY})"
        )
    )
    return [uncounted_carrier(family, sample) for family, sample in rows.all()]


# The carriers of a site that count: those ``uncounted_carrier`` does not name.
_COUNTED = "arrayFilter(sample -> concat(family_guid, '\\t', sample) NOT IN %(sv_recurrence_uncounted)s, carriers)"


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
        }
    )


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
        f" least(toInt64({alias}.start), toInt64({alias}.end)) AS sv_first,"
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
# The rule on a pair, the family's SV ``t`` and another family's ``o``: a breakpoint at most
# 1 kb from the other, or a span overlapping the other by 80 % of the longer.
_NEAR = (
    "if(t.sv_kind IN %(sv_recurrence_point_kinds)s,"
    " abs(o.first_pos - t.sv_first) <= %(sv_recurrence_distance)s,"
    " %(sv_recurrence_overlap_denominator)s"
    " * (least(o.last_pos, t.sv_last) - greatest(o.first_pos, t.sv_first) + 1)"
    " >= %(sv_recurrence_overlap_numerator)s"
    " * greatest(o.last_pos - o.first_pos + 1, t.sv_last - t.sv_first + 1))"
)
# The rest of the rule: a breakpoint's mate on the chromosome of the family's, at most 1 kb
# from it, or neither with a mate. Only a breakend has one (``_breakend_mates``).
_SAME_MATE = (
    "(t.sv_kind NOT IN %(sv_recurrence_point_kinds)s"
    " OR (o.mate_chrom = t.mate_chrom AND abs(o.mate_pos - t.mate_pos) <= %(sv_recurrence_distance)s))"
)


def _breakend_mates(details_table: str) -> str:
    """The mates of the family's breakends, by the SV's key, from the ``details`` rows of the
    family ``%(family_guid)s``: only a breakend has a mate."""
    return (
        f"(SELECT d.key AS key, d.remoteChrom AS remoteChrom, d.remoteStart AS remoteStart"
        f" FROM {details_table} AS d"
        " PREWHERE d.family_guid = %(family_guid)s"
        " AND upperUTF8(trimBoth(d.svType)) IN %(sv_recurrence_breakend_kinds)s)"
    )


def _stored_tables(assembly_name: str) -> tuple[str, str]:
    """The ``entries`` and ``details`` tables of the assembly's SVs."""
    return _structural_table_name(assembly_name, "entries"), _structural_table_name(assembly_name, "variants/details")


def _family_svs(tables: tuple[str, str], family_rows: Sequence[str]) -> str:
    """The rows ``e`` of the family's entries (``tables``: ``entries`` and ``details``) that
    ``family_rows`` keeps, each with the columns the rule reads and its mate (``mate_chrom``,
    ``mate_pos``: none, ``''`` and 0, but a breakend's), grouped by ``GROUP BY`` or ``LIMIT 1 BY``
    of the caller."""
    entries, details = tables
    return f"""
        FROM {entries} AS e
        LEFT JOIN {_breakend_mates(details)} AS m ON m.key = e.key
        WHERE {" AND ".join(family_rows)}
    """


_MATE = "toString(ifNull(m.remoteChrom, '')) AS mate_chrom, toInt64(ifNull(m.remoteStart, 0)) AS mate_pos"


def _carries(params: dict[str, Any]) -> str:
    """A genotype ``gt`` with an alt allele: a call of a sample that carries the SV."""
    return clickhouse_genotype_condition("gt", ALT_CLASSES, param="sv_recurrence_alt_genotypes", params=params)


def cohort_site_rows(assembly_name: str, family_rows: Sequence[str], *, params: dict[str, Any]) -> str:
    """A query of ``SV/cohort_sites`` rows (``COHORT_SITE_COLUMNS``) from the rows of the
    family's entries that ``family_rows`` keeps (clauses on ``e``, binding ``family_guid``):
    one per SV and span (its key, its project's rows together, a family under two projects once)
    that a sample of the family carries, with the samples that carry it in any of the rows, its
    kind, its bin and a breakend's mate."""
    _bind_rule(params)
    carriers = f"arrayFilter((sample, gt) -> {_carries(params)}, e.calls.sampleId, e.calls.gt)"
    return f"""
        SELECT sv_chrom, sv_kind, {_WIDTH} AS width, intDiv(sv_first, toInt64(width)), sv_first, sv_last,
               family_guid, source, key, mate_chrom, mate_pos, carriers
        FROM (
            SELECT e.family_guid AS family_guid, e.source AS source, e.key AS key, {_sv_columns("e")}, {_MATE},
                   groupUniqArrayArray({carriers}) AS carriers
            {_family_svs(_stored_tables(assembly_name), family_rows)}
            GROUP BY family_guid, source, key, sv_chrom, sv_kind, sv_first, sv_last, mate_chrom, mate_pos
            HAVING notEmpty(carriers)
        )
    """


# The other calls the count compares a family's SVs with: every other family's.
_OTHER_FAMILIES = "family_guid != %(family_guid)s"


def _matches(
    assembly_name: str,
    family_rows: Sequence[str],
    *,
    others: str,
    uncounted: Sequence[str],
    params: dict[str, Any],
    tables: tuple[str, str] | None = None,
) -> str:
    """The pairs of an SV of the family that ``family_rows`` keeps (clauses on the entries rows
    ``e``, binding ``family_guid``) and another call of it, among the ``cohort_sites`` rows the
    clause ``others`` keeps, alias ``p``: the family's SV (``key``, ``variant_id``, ``source``), the
    other's ``family``, ``other_key``, ``other_source`` and place, and the samples of theirs that
    carry it and count (``carriers``, none that ``uncounted`` names). A query reads only the columns
    it names. A family none of whose carriers count does not carry it. The family's rows are read
    from ``tables`` (``entries`` and ``details``), the stored ones unless the caller names others."""
    _bind_rule(params)
    params["sv_recurrence_uncounted"] = sorted(uncounted)
    sites = _structural_table_name(assembly_name, "cohort_sites")
    targets = f"""
        SELECT key, variant_id, source, sv_chrom, sv_kind, sv_first, sv_last, mate_chrom, mate_pos,
               bin_key.1 AS sv_width, bin_key.2 AS sv_bin
        FROM (
            SELECT e.key AS key, e.variantId AS variant_id, e.source AS source, {_sv_columns("e")}, {_MATE},
                   {_WIDTH} AS own_width
            {_family_svs(tables or _stored_tables(assembly_name), family_rows)}
            LIMIT 1 BY e.key
        )
        ARRAY JOIN {_BIN_KEYS} AS bin_key
    """
    others = f"""
        SELECT chrom, kind, width, bin, first_pos, last_pos, family_guid, source, key, mate_chrom,
               mate_pos, {_COUNTED} AS counted
        FROM {sites}
        WHERE (chrom, kind, width, bin) IN (SELECT sv_chrom, sv_kind, sv_width, sv_bin FROM ({targets}))
          AND {others}
    """
    return f"""
        (
            SELECT t.key AS key, t.variant_id AS variant_id, t.source AS source,
                   o.family_guid AS family, o.key AS other_key, o.source AS other_source, o.kind AS kind,
                   o.chrom AS chrom, o.first_pos AS first_pos, o.last_pos AS last_pos, o.counted AS carriers
            FROM ({others}) AS o
            INNER JOIN ({targets}) AS t
              ON o.chrom = t.sv_chrom AND o.kind = t.sv_kind AND o.width = t.sv_width AND o.bin = t.sv_bin
            WHERE notEmpty(o.counted) AND {_NEAR} AND {_SAME_MATE}
        ) AS p
    """


def structural_recurrence_counts(
    assembly_name: str, family_rows: Sequence[str], *, uncounted: Sequence[str], params: dict[str, Any]
) -> str:
    """A query of ``(key, other_families, other_samples)``: for each SV of the family that
    ``family_rows`` keeps (clauses on the entries rows ``e``, binding ``family_guid``) and that
    another family carries, how many other families and how many of their samples carry it,
    none that ``uncounted`` names counted. An SV no other family carries has no row."""
    matches = _matches(assembly_name, family_rows, others=_OTHER_FAMILIES, uncounted=uncounted, params=params)
    return f"""
        SELECT
            p.key AS key,
            uniqExact(p.family) AS other_families,
            uniqExactArray(arrayMap(sample -> (p.family, sample), p.carriers)) AS other_samples
        FROM {matches}
        GROUP BY p.key
    """


def recurrent_structural_variant_keys(
    assembly_name: str,
    family_rows: Sequence[str],
    max_other_families: int,
    *,
    uncounted: Sequence[str],
    params: dict[str, Any],
) -> str:
    """A query of the ``key`` of each SV of the family that ``family_rows`` keeps (clauses on the
    entries rows ``e``, binding ``family_guid``) that more than ``max_other_families`` other
    families carry, none that ``uncounted`` names counted: what the search's
    ``max_other_families`` leaves out. It counts the families alone."""
    matches = _matches(assembly_name, family_rows, others=_OTHER_FAMILIES, uncounted=uncounted, params=params)
    params["sv_recurrence_max_families"] = max_other_families
    return f"""
        SELECT p.key AS key
        FROM {matches}
        GROUP BY p.key
        HAVING uniqExact(p.family) > %(sv_recurrence_max_families)s
    """


def reviewed_structural_variants(
    assembly_name: str,
    family_rows: Sequence[str],
    *,
    reviewed: Sequence[tuple[str, str]],
    uncounted: Sequence[str],
    params: dict[str, Any],
) -> str:
    """A query of ``(variant_id, family, other_variant_id, kind, chrom, first, last)``: each SV
    of the family that ``family_rows`` keeps (clauses on the entries rows ``e``, binding
    ``family_guid``) that is the same SV as one of ``reviewed``, a family and the ID its SV has
    there, and where that family's call of it lies. This family's own calls are among the
    others when ``reviewed`` names them (its reviews in another analysis)."""
    params["sv_reviewed"] = tuple(reviewed)
    lookup = f"""(
        SELECT DISTINCT variantId, key FROM {_structural_table_name(assembly_name, "key_lookup")}
        WHERE (family_guid, variantId) IN %(sv_reviewed)s
    )"""
    matches = _matches(
        assembly_name,
        family_rows,
        others=f"key IN (SELECT key FROM {lookup})",
        uncounted=uncounted,
        params=params,
    )
    return f"""
        SELECT DISTINCT p.variant_id, p.family, r.variantId, p.kind, p.chrom, p.first_pos, p.last_pos
        FROM {matches}
        INNER JOIN {lookup} AS r ON r.key = p.other_key
    """


def same_structural_variants_now(
    assembly_name: str, family_rows: Sequence[str], *, tables: tuple[str, str], params: dict[str, Any]
) -> str:
    """A query of ``(variant_id, now, source)``: each SV that ``family_rows`` keeps (clauses on the
    rows ``e`` of ``tables``, a copy of the family's ``entries`` and ``details`` made before they
    were replaced, binding ``family_guid``), and each call of another ID the family holds now that is
    the same SV, with its caller. A new run of a caller places a breakpoint a little differently,
    so the SV's ID changes with it."""
    matches = _matches(
        assembly_name,
        family_rows,
        others="family_guid = %(family_guid)s",
        uncounted=(),
        params=params,
        tables=tables,
    )
    return f"""
        SELECT DISTINCT p.variant_id, now.variantId, toString(now.source)
        FROM {matches}
        INNER JOIN (
            SELECT DISTINCT variantId, source, key FROM {_structural_table_name(assembly_name, "key_lookup")}
            WHERE family_guid = %(family_guid)s
        ) AS now ON now.key = p.other_key
        WHERE now.variantId != p.variant_id
    """


def family_structural_variant_calls(assembly_name: str, family_rows: Sequence[str], *, params: dict[str, Any]) -> str:
    """A query of ``(key, variant_id, first, last, length, carriers)``: for each SV of the family
    that ``family_rows`` keeps (clauses on the entries rows ``e``, binding ``family_guid``), each
    call of another ID that the same caller made of it in the family, with its place, its stated
    length without its sign, and the family's samples that carry it, embryos among them: a relative
    whose caller placed the breakpoints a little differently is in a row of their own. No two analyses
    of a family share a caller's source (``analysis_scope``), so each call is of the SV's analysis."""
    matches = _matches(
        assembly_name, family_rows, others="family_guid = %(family_guid)s", uncounted=(), params=params
    )
    return f"""
        SELECT p.key, own.variantId, p.first_pos, p.last_pos, own.length, p.carriers
        FROM {matches}
        INNER JOIN (
            SELECT key, any(variantId) AS variantId, any(abs(svLen)) AS length
            FROM {_structural_table_name(assembly_name, "variants/details")}
            WHERE family_guid = %(family_guid)s
            GROUP BY key
        ) AS own ON own.key = p.other_key
        WHERE p.source = p.other_source AND p.other_key != p.key
    """
