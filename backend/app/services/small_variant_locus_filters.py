"""The SQL where clauses of a small-variant search over the entries rows: variant type, scope, callset,
locus, gene, region and panel."""

from __future__ import annotations

from typing import Any, Protocol, Sequence
from .analysis_scope import left_out_source_clauses
from .clickhouse_variant_ids import _small_table_name, _xpos
from .family_metadata_context import FamilyMetadataContext
from .genotypes import ALT_CLASSES, clickhouse_genotype_condition
from .family_variant_filters import SmallVariantQueryFilters
from .clickhouse_variant_records import Region, PanelFilterConstraints, _casefold
from .variant_query_common import (
    IMPUTED_SMALL_VARIANT_SOURCES,
    _SearchAssembly,
    _XPOS_LAST_POSITION,
    _chromosome_match_key,
    _chromosome_options,
    _clickhouse_chromosome_match_expr,
    _visible_clickhouse_sample_ids,
)
from .small_variant_inheritance_conditions import _small_native_inheritance_clauses
from .small_variant_annotation_filters import (
    _small_annotation_gene_membership_condition,
    _small_annotation_key_membership_condition,
    _small_annotation_scope_clauses,
    _small_native_sample_filter_clauses,
)
from .vcf_call_metrics import PASSING_FILTER_VALUES


_SITE_PASSED = "arrayAll(value -> value IN %(passing_filter_values)s, e.filters)"


def call_passed_condition(own: str, params: dict[str, Any]) -> str:
    """Whether a call of the entries row ``e`` passed its caller's FILTER (PASS, ``.`` or none).
    ``own``, the SQL of its ``calls.filters``, decides: a callset read one sample at a time keeps
    the record's FILTER with the call. A call that keeps none, a multi-sample VCF's, is read by
    the row's, which is every sample's (the owner's decision of 2026-11-03)."""
    params["passing_filter_values"] = PASSING_FILTER_VALUES
    return f"if(empty({own}), {_SITE_PASSED}, arrayAll(value -> value IN %(passing_filter_values)s, {own}))"


def _small_pass_only_condition(params: dict[str, Any]) -> str:
    """*Pass variants only*, on the entries row ``e``: every call that carries the ALT allele
    passed (``call_passed_condition``). A row none of whose calls keeps a FILTER is a multi-sample
    VCF's site: its FILTER counts whoever carries the ALT allele.
    Only the calls of the family's members are read (``%(visible_sample_ids)s``, which the
    caller binds), as the record a search reads holds their calls alone. A member the family
    does not show neither holds a variant back nor decides how its calls are read (the
    owner's decision of 2026-11-06)."""
    carries_alt = clickhouse_genotype_condition(
        "gt", ALT_CLASSES, param="pass_only_alt_genotypes", params=params
    )
    visible = "sample_id IN %(visible_sample_ids)s"
    return (
        f"if(arrayExists((sample_id, own) -> {visible} AND notEmpty(own), e.calls.sampleId, e.calls.filters), "
        f"arrayAll((sample_id, gt, own) -> NOT ({visible}) OR NOT ({carries_alt}) "
        f"OR {call_passed_condition('own', params)}, "
        f"e.calls.sampleId, e.calls.gt, e.calls.filters), {_SITE_PASSED})"
    )


def _small_variant_where_clauses(
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    *,
    include_variant_ids: Sequence[str] | None = None,
    exclude_variant_ids: Sequence[str] = (),
    exclude_imputed: bool = False,
) -> tuple[list[str], dict[str, Any]]:
    where_clauses = ["e.family_guid = %(family_guid)s", "e.sign = 1"]
    params: dict[str, Any] = {"family_guid": context.family_uuid}
    if context.project_ids:
        where_clauses.append("e.project_guid IN %(project_ids)s")
        params["project_ids"] = tuple(context.project_ids)
    where_clauses.extend(_small_analysis_scope_clauses(context, params=params))
    visible_sample_ids = _visible_clickhouse_sample_ids(context)
    if visible_sample_ids:
        where_clauses.append("hasAny(e.calls.sampleId, %(visible_sample_ids)s)")
        params["visible_sample_ids"] = visible_sample_ids
    else:
        where_clauses.append("0")
    sample_filter_clauses, sample_filter_params = _small_native_sample_filter_clauses(context, filters)
    where_clauses.extend(sample_filter_clauses)
    params.update(sample_filter_params)
    inheritance_clauses, inheritance_params = _small_native_inheritance_clauses(context, filters)
    where_clauses.extend(inheritance_clauses)
    params.update(inheritance_params)
    if include_variant_ids is not None:
        normalized_include_ids = tuple(
            str(variant_id).strip()
            for variant_id in include_variant_ids
            if str(variant_id).strip()
        )
        if normalized_include_ids:
            where_clauses.append("e.variantId IN %(include_variant_ids)s")
            params["include_variant_ids"] = normalized_include_ids
        else:
            where_clauses.append("0")
    normalized_exclude_ids = tuple(
        str(variant_id).strip()
        for variant_id in exclude_variant_ids
        if str(variant_id).strip()
    )
    if normalized_exclude_ids:
        where_clauses.append("e.variantId NOT IN %(exclude_variant_ids)s")
        params["exclude_variant_ids"] = normalized_exclude_ids
    # The phase set and the callers' FILTER are read on the calls of the family's members
    # alone, as the record a search reads holds their calls alone: a member the family does
    # not show (a sample taken out of it, or not yet added) neither keeps nor holds back a
    # variant (the owner's decision of 2026-11-06). Without a member the search keeps nothing.
    if visible_sample_ids and filters.phase_set is not None:
        where_clauses.append(
            "arrayExists((sample_id, ps) -> sample_id IN %(visible_sample_ids)s AND ps = %(phase_set)s, "
            "e.calls.sampleId, e.calls.ps)"
        )
        params["phase_set"] = filters.phase_set
    if visible_sample_ids and filters.pass_only:
        where_clauses.append(_small_pass_only_condition(params))
    where_clauses.extend(
        _small_row_filter_clauses(context, filters, params=params, exclude_imputed=exclude_imputed)
    )
    return where_clauses, params


def _small_variant_type_condition(variant_type: str | None, *, alias: str = "e") -> str | None:
    """The variant type filter on the rows ``alias``: SNV one base for one, MNV REF and ALT
    of one length longer than one base, INDEL every variant that is no SNV (an MNV
    included). Another value, or none, asks nothing (None)."""
    normalized = _casefold(variant_type or "").upper()
    if normalized == "SNV":
        return f"length({alias}.ref) = 1 AND length({alias}.alt) = 1"
    if normalized == "MNV":
        return f"length({alias}.ref) = length({alias}.alt) AND length({alias}.ref) > 1"
    if normalized == "INDEL":
        return f"NOT (length({alias}.ref) = 1 AND length({alias}.alt) = 1)"
    return None


def _small_analysis_scope_clauses(context: FamilyMetadataContext, *, params: dict[str, Any]) -> list[str]:
    """The rows of the analysis the family is read for (``context.scope``): the callsets of the
    family's other analyses are left out, so a variant both an analysis's and another's callset
    hold is read from its own (analysis_scope.py). A reading of a family that holds several
    analyses with small variants of their own names the analysis, or is refused, whether or not
    it names a callset. A reading that names one callset reads that callset alone
    (``_small_callset_clauses``) among the analysis's own: a callset of another analysis reads
    nothing, in the list, its count and its export alike."""
    return left_out_source_clauses(context.scope.require_named().left_out_sources("small_variants"), params)


def _small_callset_clauses(
    filters: SmallVariantQueryFilters,
    *,
    params: dict[str, Any],
    exclude_imputed: bool,
    alias: str = "e",
) -> list[str]:
    """The callset filter on the rows ``alias``: the callset (``source``) named, whole, in any
    case and but for the spaces around it, so one callset's name never selects another whose
    name holds it (``deepvariant`` and ``deepvariant_sr``). Without one, ``exclude_imputed``
    hides the imputed callsets (GLIMPSE2, SHAPEIT), as the family page's list and count and the
    Variant Explorer do by default; the phased-marker and sample-QC readers see every callset.
    A blank callset asks nothing, so the imputed-callset default applies to it."""
    source = (filters.source or "").strip()
    if source:
        params["source"] = source.lower()
        return [f"lowerUTF8({alias}.source) = %(source)s"]
    if exclude_imputed:
        params["imputed_sources"] = tuple(IMPUTED_SMALL_VARIANT_SOURCES)
        return [f"lowerUTF8({alias}.source) NOT IN %(imputed_sources)s"]
    return []


def _small_locus_clauses(
    filters: SmallVariantQueryFilters, *, params: dict[str, Any], alias: str = "e"
) -> list[str]:
    """The location filters on the rows ``alias``: the chromosome with or without ``chr``,
    and chrM by any of its names (``_chromosome_options``); a variant that starts at or after
    the start or, with ``overlap``, whose REF reaches it (from a start alone too); one that
    starts at or before the end; and, with a
    chromosome, the ``xpos`` range of the locus, which the sort key reads. The annotation
    subqueries repeat the locus as these clauses bind it (``_small_annotation_scope_clauses``,
    ``_small_family_key_condition``)."""
    clauses: list[str] = []
    if filters.chromosome:
        clauses.append(f"{alias}.chrom IN %(chromosomes)s")
        params["chromosomes"] = _chromosome_options(filters.chromosome)
    if filters.start is not None:
        clauses.append(
            f"({alias}.pos + length({alias}.ref) - 1) >= %(start)s"
            if filters.overlap
            else f"{alias}.pos >= %(start)s"
        )
        params["start"] = filters.start
    if filters.end is not None:
        clauses.append(f"{alias}.pos <= %(end)s")
        params["end"] = filters.end
    if filters.chromosome:
        xpos_start = 0 if filters.overlap else (filters.start or 0)
        xpos_end = filters.end if filters.end is not None else _XPOS_LAST_POSITION
        clauses.append(f"{alias}.xpos BETWEEN %(xpos_start)s AND %(xpos_end)s")
        params["xpos_start"] = _xpos(filters.chromosome, xpos_start)
        params["xpos_end"] = _xpos(filters.chromosome, xpos_end)
    return clauses


def _small_row_filter_clauses(
    context: _SearchAssembly,
    filters: SmallVariantQueryFilters,
    *,
    params: dict[str, Any],
    exclude_imputed: bool,
) -> list[str]:
    """The filters on an entries row (alias ``e``) that need no family: the variant type, the
    callset, the location and the rsID. The family search (``_small_variant_where_clauses``)
    and the Variant Explorer (``variant_explorer_service._carriers_where``) read them here.

    The rsID is found, as typed but for the spaces around it, in the row's own rsID or in
    its own annotation's (the row's annotation set, ``_small_annotation_key_membership_condition``).
    It comes after the locus, which the annotation subquery's scope repeats."""
    clauses: list[str] = []
    variant_type = _small_variant_type_condition(filters.variant_type)
    if variant_type:
        clauses.append(variant_type)
    clauses.extend(_small_callset_clauses(filters, params=params, exclude_imputed=exclude_imputed))
    clauses.extend(_small_locus_clauses(filters, params=params))
    rsid = (filters.rsid or "").strip()
    if rsid:
        params["rsid"] = rsid
        annotation_rsid_condition = _small_annotation_key_membership_condition(
            context,
            filters,
            params=params,
            condition="positionCaseInsensitive(ifNull(ai.rsid, ''), %(rsid)s) > 0",
        )
        clauses.append(
            f"(positionCaseInsensitive(ifNull(e.rsid, ''), %(rsid)s) > 0 OR {annotation_rsid_condition})"
        )
    return clauses


def _small_gene_filter_condition(
    gene_values: Sequence[str],
    *,
    prefix: str,
    params: dict[str, Any],
) -> str | None:
    normalized_gene_values = [str(value).strip() for value in gene_values if str(value).strip()]
    if not normalized_gene_values:
        return None
    terms_param = f"{prefix}_terms"
    params[terms_param] = tuple(_casefold(term) for term in normalized_gene_values)
    entry_gene_condition = f"arrayExists(gene -> lower(gene) IN %({terms_param})s, e.gene_symbols)"
    return entry_gene_condition


def _small_region_bounds(regions: Sequence[Region]) -> tuple[list[str], list[int], list[int]]:
    """The regions as the small-variant region condition reads them, as three parallel
    lists: each chromosome by its match key (``_chromosome_match_key``), each start and end
    in order, and the regions of a chromosome that share a base merged into one, in order of
    chromosome and start. A region without a chromosome is left out.

    A variant overlaps a merged region by the rule of ``_small_region_filter_condition``
    exactly when it overlaps one of the regions merged into it: each base of the merged
    region lies in one of them. (A REF of no base, which no VCF record has, overlaps by the
    rule a region holding the bases on both sides of its position; the merged region holds
    both only when one of its regions does, as regions that merely touch stay apart.) A
    panel lists each gene's locus once per transcript in a gene reference of one row per
    transcript, some 42,000 loci for the Mendeliome's 5,300 genes, which merge into about one
    region per gene: a query about five times smaller, and a join over about an eighth as many
    regions (measured in docs/variant-ranking-cache.md, "Applying a panel")."""
    by_chromosome: dict[str, list[tuple[int, int]]] = {}
    for region in regions:
        chrom = _chromosome_match_key(region.chr)
        if not chrom:
            continue
        start, end = sorted((int(region.start), int(region.end)))
        by_chromosome.setdefault(chrom, []).append((start, end))
    region_chromosomes: list[str] = []
    region_starts: list[int] = []
    region_ends: list[int] = []
    for chrom in sorted(by_chromosome):
        merged: list[list[int]] = []
        for start, end in sorted(by_chromosome[chrom]):
            if merged and start <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end])
        for start, end in merged:
            region_chromosomes.append(chrom)
            region_starts.append(start)
            region_ends.append(end)
    return region_chromosomes, region_starts, region_ends


def _small_region_filter_condition(
    regions: Sequence[Region],
    *,
    prefix: str,
    params: dict[str, Any],
) -> str | None:
    """The entry row (alias ``e``) overlaps one of ``regions``, tested against each region:
    on the same chromosome (by match key), with the REF's first base at or before the
    region's end and its last base (``pos + length(ref) - 1``) at or after its start. None
    without a region.

    This is the overlap rule of every small-variant region filter. The intervals and the
    excluded genes and intervals are tested this way; a gene panel's regions, which can be
    thousands (the Mendeliome's), are found by a join that keeps the same rows
    (``_small_region_window_rows``)."""
    region_chromosomes, region_starts, region_ends = _small_region_bounds(regions)
    if not region_chromosomes:
        return None

    chroms_param = f"{prefix}_chromosomes"
    starts_param = f"{prefix}_starts"
    ends_param = f"{prefix}_ends"
    params[chroms_param] = region_chromosomes
    params[starts_param] = region_starts
    params[ends_param] = region_ends
    chrom_expr = _clickhouse_chromosome_match_expr("e.chrom")
    return (
        "arrayExists((region_chrom, region_start, region_end) -> "
        f"{chrom_expr} = region_chrom "
        "AND e.pos <= region_end "
        "AND (e.pos + length(e.ref) - 1) >= region_start, "
        f"%({chroms_param})s, %({starts_param})s, %({ends_param})s)"
    )


def _small_region_xpos_bounds(regions: Sequence[Region], *, prefix: str, params: dict[str, Any]) -> str:
    """The ``xpos`` ranges every entry row (alias ``e``) that overlaps one of ``regions`` lies
    in, one per chromosome of the regions: from the chromosome's first position to the last
    end of its regions. It keeps every row ``_small_region_filter_condition`` keeps, which
    starts at or before a region's end on a chromosome of the region's rank, and lets the sort
    key leave out the other chromosomes; the condition itself decides the rows. ``regions``
    name a chromosome."""
    last_end: dict[str, int] = {}
    region_chromosomes, _region_starts, region_ends = _small_region_bounds(regions)
    for chrom, end in zip(region_chromosomes, region_ends, strict=True):
        last_end[chrom] = max(last_end.get(chrom, 0), end)
    ranges: list[str] = []
    for index, (chrom, end) in enumerate(last_end.items()):
        start_param = f"{prefix}_xpos_start_{index}"
        end_param = f"{prefix}_xpos_end_{index}"
        params[start_param] = _xpos(chrom, 0)
        params[end_param] = _xpos(chrom, end)
        ranges.append(f"e.xpos BETWEEN %({start_param})s AND %({end_param})s")
    return f"({' OR '.join(ranges)})"


# The window of the region joins (_small_region_window_rows), in bases.
_REGION_WINDOW = 1 << 16


def _small_region_window_rows(
    regions: Sequence[Region], *, prefix: str, params: dict[str, Any]
) -> str | None:
    """The regions, read as ``_small_region_bounds`` reads them, as the rows a join on
    64-kb windows reads: ``region_chrom``, ``region_start``, ``region_end`` and
    ``region_window``, one row for each window a region touches. None without a region.

    Testing each variant against every region (``_small_region_filter_condition``) costs
    the number of variants times the number of regions. A join lists each region under the
    windows it touches and each variant under the windows its REF touches
    (``_small_variant_windows``), and keeps a pair that shares a window when the two overlap
    by that rule (``_SMALL_REGION_WINDOW_MATCH``). A variant and a region that overlap share
    the window of a base they share, so no pair is missed, and the rule decides each pair,
    so none is added. The Variant Explorer joins its annotation index this way
    (``variant_explorer_service._region_key_condition``), and the family page its
    family's own rows (``_small_family_region_condition``)."""
    return _region_window_rows(_small_region_bounds(regions), prefix=prefix, params=params)


def _region_window_rows(
    bounds: tuple[list[str], list[int], list[int]], *, prefix: str, params: dict[str, Any]
) -> str | None:
    """Regions read as a region condition binds them (``_small_region_bounds``,
    ``_structural_region_bounds``: chromosomes by match key, starts, ends), bound once as
    three array parameters, as the rows a join on 64-kb windows reads: ``region_chrom``,
    ``region_start``, ``region_end`` and ``region_window``, one row for each window a region
    touches. None without a region."""
    chromosomes, starts, ends = bounds
    if not chromosomes:
        return None
    chromosomes_param, starts_param, ends_param = (
        f"{prefix}_chromosomes",
        f"{prefix}_starts",
        f"{prefix}_ends",
    )
    params[chromosomes_param] = chromosomes
    params[starts_param] = starts
    params[ends_param] = ends
    return (
        "SELECT region.1 AS region_chrom, region.2 AS region_start, region.3 AS region_end,"
        " region_window"
        f" FROM (SELECT arrayJoin(arrayZip(%({chromosomes_param})s, %({starts_param})s,"
        f" %({ends_param})s)) AS region)"
        f" ARRAY JOIN range(intDiv(toInt64(region.2), {_REGION_WINDOW}),"
        f" intDiv(toInt64(region.3), {_REGION_WINDOW}) + 1) AS region_window"
    )


def _small_variant_windows(alias: str) -> tuple[str, str]:
    """What a region join reads of the variant rows ``alias``: the columns (``chrom_key``,
    the chromosome's match key; ``pos``; ``ref_end``, the REF's last base as the overlap
    rule counts it; ``variant_window``), and the ARRAY JOIN that lists each row under each
    window its REF touches.

    The windows of a REF are counted in signed numbers: a row without a REF at position 0
    (no VCF record has one) falls in window 0 instead of wrapping to every window."""
    chromosome = _clickhouse_chromosome_match_expr(f"{alias}.chrom")
    ref_first = f"toInt64({alias}.pos)"
    ref_last = f"toInt64({alias}.pos) + length({alias}.ref) - 1"
    columns = (
        f"{chromosome} AS chrom_key, {alias}.pos AS pos,"
        f" {alias}.pos + length({alias}.ref) - 1 AS ref_end, variant_window"
    )
    windows = (
        f"ARRAY JOIN range(intDiv(least({ref_first}, {ref_last}), {_REGION_WINDOW}),"
        f" intDiv(greatest({ref_first}, {ref_last}), {_REGION_WINDOW}) + 1) AS variant_window"
    )
    return columns, windows


# The join of the variant rows (v, _small_variant_windows) and the region rows (r,
# _small_region_window_rows) that share a window, keeping a pair that overlaps by the rule
# of _small_region_filter_condition.
_SMALL_REGION_WINDOW_MATCH = (
    "ON v.chrom_key = r.region_chrom AND v.variant_window = r.region_window"
    " WHERE v.pos <= r.region_end AND v.ref_end >= r.region_start"
)


class _SmallRegionCondition(Protocol):
    """Builds "the variant overlaps one of these regions", as ``_small_region_filter_condition``
    does, or None without a region."""

    def __call__(
        self, regions: Sequence[Region], *, prefix: str, params: dict[str, Any]
    ) -> str | None: ...


def _small_family_region_condition(
    context: FamilyMetadataContext, filters: SmallVariantQueryFilters
) -> _SmallRegionCondition:
    """The family page's condition for a gene panel's regions, on the search's entry rows
    (alias ``e``): the rows that overlap a region by the rule of
    ``_small_region_filter_condition``, found by a join on 64-kb windows over the family's
    own rows (``_small_region_window_rows``).

    Tested against every region for each row (``arrayExists`` over the regions), the rule costs
    1.3 s at 500 regions and 2.1 s at 1,000 for a family of about 190,000 rows, and longer for
    a whole genome; the region arrays, repeated for every row ClickHouse reads, could
    also run it out of memory. The join costs about one more read of the family's rows.

    A row is kept when its chromosome, position and REF length, all that the rule reads of
    it, are those of a row the join keeps. It is then kept exactly when it overlaps a region
    itself, provided the join reads every row the search reads: it reads the family's rows
    (``sign = 1``) in the family's projects and within the search's locus, each a clause the
    search's own WHERE holds (``_small_variant_where_clauses``, mirrored as the annotation
    subqueries mirror it: ``_small_annotation_scope_clauses``). A clause left out would make
    the join read more rows, never keep another row."""

    def in_regions(regions: Sequence[Region], *, prefix: str, params: dict[str, Any]) -> str | None:
        if not context.assembly_name:
            # No entries table to join without an assembly: the rule, tested per row.
            return _small_region_filter_condition(regions, prefix=prefix, params=params)
        region_rows = _small_region_window_rows(regions, prefix=prefix, params=params)
        if region_rows is None:
            return None
        family_param = f"{prefix}_family_guid"
        params[family_param] = context.family_uuid
        rows_where = [f"fe.family_guid = %({family_param})s", "fe.sign = 1"]
        if context.project_ids:
            projects_param = f"{prefix}_project_ids"
            params[projects_param] = tuple(context.project_ids)
            rows_where.append(f"fe.project_guid IN %({projects_param})s")
        rows_where.extend(_small_annotation_scope_clauses(filters, params=params, alias="fe"))
        if filters.chromosome and "xpos_start" in params and "xpos_end" in params:
            rows_where.append("fe.xpos BETWEEN %(xpos_start)s AND %(xpos_end)s")
        columns, windows = _small_variant_windows("fe")
        entries_table = _small_table_name(context.assembly_name, "entries")
        return (
            "(e.chrom, e.pos, length(e.ref)) IN (SELECT v.chrom, v.pos, v.ref_length FROM ("
            f"SELECT fe.chrom AS chrom, length(fe.ref) AS ref_length, {columns}"
            f" FROM {entries_table} AS fe {windows} WHERE {' AND '.join(rows_where)})"
            f" AS v INNER JOIN ({region_rows}) AS r {_SMALL_REGION_WINDOW_MATCH})"
        )

    return in_regions


def _small_panel_filter_condition(
    context: _SearchAssembly,
    filters: SmallVariantQueryFilters,
    panel_constraints: PanelFilterConstraints,
    *,
    params: dict[str, Any],
    region_condition: _SmallRegionCondition = _small_region_filter_condition,
) -> str | None:
    """A variant in one of the panel's regions, or annotated with one of its genes: in the
    entry row's own gene symbols or in the gene index. Every panel is matched both ways,
    whatever its size, the Mendeliome included: matched on gene symbols alone, a panel would
    miss a variant it reaches by position only (the owner's decision of 2026-10-14).

    ``region_condition`` builds the regions' condition; by default, the overlap rule tested
    against each region (``_small_region_filter_condition``). The family page passes a join
    over the family's own rows that keeps the same rows (``_small_family_region_condition``),
    and the Variant Explorer one over the annotation index, for every family's
    variants at once (``variant_explorer_service._region_key_condition``). Both
    bind the region arrays once, as parameters of the join."""
    conditions: list[str] = []
    in_regions = region_condition(panel_constraints.regions, prefix="panel_region", params=params)
    if in_regions:
        conditions.append(in_regions)
    gene_condition = _small_gene_filter_condition(
        panel_constraints.genes,
        prefix="panel_gene",
        params=params,
    )
    if gene_condition:
        conditions.append(gene_condition)
    annotation_gene_membership = _small_annotation_gene_membership_condition(
        context,
        filters,
        panel_constraints.genes,
        prefix="panel_annotation_gene",
        params=params,
    )
    if annotation_gene_membership:
        conditions.append(annotation_gene_membership)
    return f"({' OR '.join(conditions)})" if conditions else None
