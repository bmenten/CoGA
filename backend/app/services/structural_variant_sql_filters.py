"""The SQL where clauses of a structural-variant search: scope, locus, region, panel, rarity and
annotation filters."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Collection, Sequence
from .analysis_scope import left_out_source_clauses
from .clickhouse_variant_ids import _structural_table_name
from .family_metadata_context import FamilyMetadataContext
from .family_variant_filters import StructuralVariantQueryFilters
from .clickhouse_variant_records import Region, PanelFilterConstraints, _casefold
from .variant_query_common import (
    _chromosome_match_key,
    _chromosome_options,
    _clickhouse_chromosome_match_expr,
    _split_gene_terms,
    _visible_clickhouse_sample_ids,
)
from .structural_variant_record_matching import _structural_region_bounds
from .small_variant_locus_filters import _REGION_WINDOW, _region_window_rows, _small_gene_filter_condition


def _structural_region_filter_condition(
    regions: Sequence[Region],
    *,
    prefix: str,
    params: dict[str, Any],
) -> str | None:
    """SQL for "this SV overlaps any of these regions", tested against each region
    (``_structural_region_bounds``): on the same chromosome (by match key), with the SV's
    start at or before the region's end and its end at or after the region's start. None
    without a region.

    This is the overlap rule of every structural-variant region filter. It tests the regions
    of a search without an assembly; with one, a gene filter's loci and a gene panel's
    regions, which can be thousands (the Mendeliome's), are found by a join that keeps the
    same rows (``_structural_family_region_condition``).
    The small-variant equivalent works off ``e.pos``/``e.ref``; an SV carries an explicit
    span, so the overlap is between ``e.start``/``e.end`` and the region. An SV's breakend
    mate (its remote locus) is not read.
    """
    region_chromosomes, region_starts, region_ends = _structural_region_bounds(regions)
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
        "AND e.start <= region_end "
        "AND e.end >= region_start, "
        f"%({chroms_param})s, %({starts_param})s, %({ends_param})s)"
    )


def _structural_variant_windows(alias: str) -> tuple[str, str]:
    """What a region join reads of the SV rows ``alias``: the columns (``chrom_key``, the
    chromosome's match key; ``sv_start`` and ``sv_end``, all that the overlap rule reads of
    the SV's span; ``variant_window``), and the ARRAY JOIN that lists each row under each
    64-kb window its span touches, from the lower of its start and end to the higher (an END
    stored before its POS included)."""
    chromosome = _clickhouse_chromosome_match_expr(f"{alias}.chrom")
    first = f"least(toInt64({alias}.start), toInt64({alias}.end))"
    last = f"greatest(toInt64({alias}.start), toInt64({alias}.end))"
    columns = f"{chromosome} AS chrom_key, {alias}.start AS sv_start, {alias}.end AS sv_end, variant_window"
    windows = (
        f"ARRAY JOIN range(intDiv({first}, {_REGION_WINDOW}), intDiv({last}, {_REGION_WINDOW}) + 1)"
        " AS variant_window"
    )
    return columns, windows


# The join of the SV rows (v, _structural_variant_windows) and the region rows (r,
# _region_window_rows over _structural_region_bounds) that share a window, keeping a pair
# that overlaps by the rule of _structural_region_filter_condition.
_STRUCTURAL_REGION_WINDOW_MATCH = (
    "ON v.chrom_key = r.region_chrom AND v.variant_window = r.region_window"
    " WHERE v.sv_start <= r.region_end AND v.sv_end >= r.region_start"
)


def _structural_locus_clauses(
    filters: StructuralVariantQueryFilters, *, alias: str, params: dict[str, Any]
) -> list[str]:
    """The search's chromosome and locus on the SV rows ``alias``: an SV on the chromosome,
    and starting at or after the locus's start and ending at or before its end or, with
    ``overlap`` and both given, overlapping the locus."""
    clauses: list[str] = []
    if filters.chromosome:
        clauses.append(f"{alias}.chrom IN %(chromosomes)s")
        params["chromosomes"] = _chromosome_options(filters.chromosome)
    if filters.start is not None:
        if filters.overlap and filters.end is not None:
            clauses.append(f"({alias}.start <= %(end)s AND {alias}.end >= %(start)s)")
            params["start"] = filters.start
            params["end"] = filters.end
        else:
            clauses.append(f"{alias}.start >= %(start)s")
            params["start"] = filters.start
    if filters.end is not None and not (filters.overlap and filters.start is not None):
        clauses.append(f"{alias}.end <= %(end)s")
        params["end"] = filters.end
    return clauses


def _structural_family_region_condition(
    context: FamilyMetadataContext,
    filters: StructuralVariantQueryFilters,
    regions: Sequence[Region],
    *,
    prefix: str,
    params: dict[str, Any],
) -> str | None:
    """The SV search's condition for a gene panel's regions, on its entry rows (alias
    ``e``): the rows that overlap a region by the rule of
    ``_structural_region_filter_condition``, found by a join on 64-kb windows over the
    family's own SV rows, as the small-variant family page finds its rows
    (``_small_family_region_condition``). None without a region.

    Tested against every region for each row (``arrayExists`` over the regions), the
    Mendeliome's thousands of loci cost each SV row thousands of tests, and the region arrays,
    repeated for every row ClickHouse reads, could run it out of memory. The join lists each
    region under the windows it touches and each SV under the windows its span touches, and
    keeps a pair that shares a window when the two overlap by the rule. An SV and a region
    that overlap share a window: one of a base they share or, for an SV stored with its END
    before its POS, every window from its END to its POS, all inside the region.

    A row is kept when its chromosome, start and end, all that the rule reads of it, are
    those of a row the join keeps. It is then kept exactly when it overlaps a region itself,
    provided the join reads every row the search reads: it reads the family's rows (``sign =
    1``) in the family's projects and within the search's chromosome and locus, each a clause
    of the search's own WHERE (``_structural_variant_where_clauses``). A clause left out
    would make the join read more rows, never keep another row. For the same reason a search
    of one chromosome (a genome track's) binds only the regions on that chromosome: no other
    can overlap a row it reads."""
    if filters.chromosome:
        keys = {_chromosome_match_key(option) for option in _chromosome_options(filters.chromosome)}
        regions = [region for region in regions if _chromosome_match_key(region.chr) in keys]
    if not context.assembly_name:
        # No entries table to join without an assembly: the rule, tested per row.
        return _structural_region_filter_condition(regions, prefix=prefix, params=params)
    region_rows = _region_window_rows(_structural_region_bounds(regions), prefix=prefix, params=params)
    if region_rows is None:
        return None
    family_param = f"{prefix}_family_guid"
    params[family_param] = context.family_uuid
    rows_where = [f"fe.family_guid = %({family_param})s", "fe.sign = 1"]
    if context.project_ids:
        projects_param = f"{prefix}_project_ids"
        params[projects_param] = tuple(context.project_ids)
        rows_where.append(f"fe.project_guid IN %({projects_param})s")
    rows_where.extend(_structural_locus_clauses(filters, alias="fe", params=params))
    columns, windows = _structural_variant_windows("fe")
    entries_table = _structural_table_name(context.assembly_name, "entries")
    return (
        "(e.chrom, e.start, e.end) IN (SELECT v.chrom, v.sv_start, v.sv_end FROM ("
        f"SELECT fe.chrom AS chrom, {columns}"
        f" FROM {entries_table} AS fe {windows} WHERE {' AND '.join(rows_where)})"
        f" AS v INNER JOIN ({region_rows}) AS r {_STRUCTURAL_REGION_WINDOW_MATCH})"
    )


def _structural_panel_filter_condition(
    context: FamilyMetadataContext,
    filters: StructuralVariantQueryFilters,
    panel: PanelFilterConstraints,
    *,
    prefix: str,
    params: dict[str, Any],
) -> str:
    """An SV that overlaps one of the panel's regions (``_structural_family_region_condition``)
    or whose annotation names one of its genes (the entry row's gene symbols, in any
    capitals): the rule of ``_StructuralPanelMatch``, whatever the panel's size, in SQL and so
    before the candidate cap. A panel with neither keeps no SV. The gene filter is applied
    by the same rule, with its own ``prefix``."""
    conditions: list[str] = []
    in_regions = _structural_family_region_condition(
        context, filters, panel.regions, prefix=f"{prefix}_region", params=params
    )
    if in_regions:
        conditions.append(in_regions)
    gene_condition = _small_gene_filter_condition(panel.genes, prefix=f"{prefix}_gene", params=params)
    if gene_condition:
        conditions.append(gene_condition)
    return f"({' OR '.join(conditions)})" if conditions else "0"


@dataclass(frozen=True, slots=True)
class SvRarityKeys:
    """What an SV search read for its rarity filters before its query, by key
    (``clickhouse_family_sv_rarity.read_sv_rarity_keys``): the SVs more other families carry than
    ``max_other_families`` allows (``recurrent``), and the known CNVs ``keep_known_cnvs`` keeps
    although a rarity filter leaves them out (``known_cnvs``). ``no_known_regions``: the search
    asks to keep them, on an assembly whose known CNV regions CoGA does not hold."""

    recurrent: frozenset[int] = frozenset()
    known_cnvs: frozenset[int] = frozenset()
    no_known_regions: bool = False


NO_RARITY_KEYS = SvRarityKeys()


def _structural_variant_where_clauses(
    context: FamilyMetadataContext,
    filters: StructuralVariantQueryFilters,
    gene: PanelFilterConstraints | None = None,
    include_variant_ids: Collection[str] | None = None,
    exclude_variant_ids: Collection[str] = (),
    panel: PanelFilterConstraints | None = None,
    rarity: SvRarityKeys = NO_RARITY_KEYS,
) -> tuple[list[str], dict[str, Any]]:
    """The WHERE of the family's SV rows (alias ``e``): its scope
    (``_structural_variant_scope_clauses``), then its gene filter, panel, rarity and annotation
    filters (``_structural_variant_filter_clauses``)."""
    where_clauses, params = _structural_variant_scope_clauses(
        context, filters, include_variant_ids=include_variant_ids, exclude_variant_ids=exclude_variant_ids
    )
    where_clauses.extend(
        _structural_variant_filter_clauses(context, filters, gene, panel, rarity=rarity, params=params)
    )
    return where_clauses, params


def _structural_variant_filter_clauses(
    context: FamilyMetadataContext,
    filters: StructuralVariantQueryFilters,
    gene: PanelFilterConstraints | None,
    panel: PanelFilterConstraints | None,
    *,
    rarity: SvRarityKeys,
    params: dict[str, Any],
) -> list[str]:
    """The clauses of a search's gene filter and gene panel, each by the panel rule
    (``_structural_panel_filter_condition``), of its rarity filters
    (``_structural_rarity_clauses``) and of its annotation filters. On the rows of its scope
    (alias ``e``), binding their values in ``params``.

    These filters are applied in SQL. Pushing them into SQL is what makes a candidate cap
    safe: the cap then bounds the ranking of an already-narrowed set rather than deciding,
    before the filter runs, which rows the filter gets to see."""
    where_clauses = [
        _structural_panel_filter_condition(context, filters, constraints, prefix=prefix, params=params)
        for prefix, constraints in (("sv_gene", gene), ("sv_panel", panel))
        if constraints is not None
    ]
    where_clauses.extend(_structural_rarity_clauses(filters, rarity, params=params))
    where_clauses.extend(_structural_annotation_filter_clauses(filters, params=params))
    return where_clauses


def _structural_too_common_clauses(
    filters: StructuralVariantQueryFilters, recurrent: frozenset[int], *, params: dict[str, Any]
) -> list[str]:
    """One condition per rarity filter, met by the SVs it leaves out: above
    ``max_population_af`` (one without the frequency is not), or of the ``recurrent`` keys, which
    more other families carry than ``max_other_families`` allows."""
    clauses: list[str] = []
    if filters.max_population_af is not None:
        params["sv_max_population_af"] = filters.max_population_af
        clauses.append("ifNull(e.maxPopulationAf > %(sv_max_population_af)s, 0)")
    if recurrent:
        params["sv_recurrent_keys"] = tuple(sorted(recurrent))
        clauses.append("e.key IN %(sv_recurrent_keys)s")
    return clauses


def _structural_rarity_clauses(
    filters: StructuralVariantQueryFilters, rarity: SvRarityKeys, *, params: dict[str, Any]
) -> list[str]:
    """The search's rarity filters: an SV that none of them finds too common, or that is one of
    the known CNVs the search keeps."""
    too_common = _structural_too_common_clauses(filters, rarity.recurrent, params=params)
    if not too_common:
        return []
    rare = f"NOT ({' OR '.join(too_common)})"
    if not rarity.known_cnvs:
        return [rare]
    params["sv_kept_known_cnv_keys"] = tuple(sorted(rarity.known_cnvs))
    return [f"({rare} OR e.key IN %(sv_kept_known_cnv_keys)s)"]


def _structural_annotation_filter_clauses(
    filters: StructuralVariantQueryFilters, *, params: dict[str, Any]
) -> list[str]:
    """The clauses of a search's annotation filters, on the columns of ``SV/entries`` (alias
    ``e``) the writer fills from each SV's annotation (``sv_annotation_info``), binding their
    values in ``params``. The text filters look for case-folded terms in case-folded text, so
    ``position`` finds exactly what a case-folded ``in`` finds; a frequency or pLI the annotation
    does not state is NULL, and ``ifNull`` keeps or drops it as the filter's rule says."""
    clauses: list[str] = []
    for name, column, query in (
        ("phenotype", "phenotypeText", filters.phenotype),
        ("hpo", "hpoText", filters.hpo),
        ("moi", "moiText", filters.moi),
    ):
        # Every term of the filter in the SV's terms.
        for index, term in enumerate(_split_gene_terms(query)):
            params[f"sv_{name}_{index}"] = _casefold(term)
            clauses.append(f"position(e.{column}, %(sv_{name}_{index})s) > 0")
    if filters.gencc_support:
        params["sv_gencc_support"] = _casefold(filters.gencc_support)
        clauses.append("position(e.genccSupportText, %(sv_gencc_support)s) > 0")
    if requested_flags := sorted({_casefold(flag) for flag in filters.region_flags if str(flag).strip()}):
        params["sv_region_flags"] = requested_flags
        clauses.append("hasAny(e.regionFlags, %(sv_region_flags)s)")
    # Above the threshold leaves an SV out; one without the frequency stays.
    if filters.max_control_af is not None:
        params["sv_max_control_af"] = filters.max_control_af
        clauses.append("NOT ifNull(e.controlAf > %(sv_max_control_af)s, 0)")
    # Below the minimum, or without a pLI, leaves an SV out.
    if filters.min_pli is not None:
        params["sv_min_pli"] = filters.min_pli
        clauses.append("ifNull(NOT (e.pli < %(sv_min_pli)s), 0)")
    return clauses


def _structural_variant_scope_clauses(
    context: FamilyMetadataContext,
    filters: StructuralVariantQueryFilters,
    *,
    include_variant_ids: Collection[str] | None = None,
    exclude_variant_ids: Collection[str] = (),
) -> tuple[list[str], dict[str, Any]]:
    """The family's SV rows (alias ``e``) a search reads before its regions and panel: the
    family's live rows in its projects with a call of a visible member, within the
    search's chromosome and locus, and of its review selection. A search of one of the family's
    analyses, named or chosen by its structural variants, leaves out the other analyses' SV
    sources (``AnalysisScope.left_out_sources``, analysis_scope.py)."""
    where_clauses = ["e.family_guid = %(family_guid)s", "e.sign = 1"]
    params: dict[str, Any] = {"family_guid": context.family_uuid}
    if context.project_ids:
        where_clauses.append("e.project_guid IN %(project_ids)s")
        params["project_ids"] = tuple(context.project_ids)
    where_clauses.extend(left_out_source_clauses(context.scope.left_out_sources("structural_variants"), params))
    visible_sample_ids = _visible_clickhouse_sample_ids(context)
    if visible_sample_ids:
        where_clauses.append("hasAny(e.calls.sampleId, %(visible_sample_ids)s)")
        params["visible_sample_ids"] = visible_sample_ids
    else:
        where_clauses.append("0")
    where_clauses.extend(_structural_locus_clauses(filters, alias="e", params=params))
    # A review selection (the report's "report" tag, a classification, notes) resolves to
    # variant ids in Postgres. In SQL, like the regions, it narrows the rows before the
    # candidate cap, so the cap cannot decide which reviewed SVs the search sees: a
    # reported SV beyond the first 50,000 rows of the callset is in the report too.
    # ``None`` means no selection; an empty selection matches nothing.
    if include_variant_ids is not None:
        normalized_include_ids = sorted(
            {str(variant_id).strip() for variant_id in include_variant_ids if str(variant_id).strip()}
        )
        if normalized_include_ids:
            where_clauses.append("e.variantId IN %(sv_include_variant_ids)s")
            params["sv_include_variant_ids"] = tuple(normalized_include_ids)
        else:
            where_clauses.append("0")
    normalized_exclude_ids = sorted(
        {str(variant_id).strip() for variant_id in exclude_variant_ids if str(variant_id).strip()}
    )
    if normalized_exclude_ids:
        where_clauses.append("e.variantId NOT IN %(sv_exclude_variant_ids)s")
        params["sv_exclude_variant_ids"] = tuple(normalized_exclude_ids)
    return where_clauses, params


def _structural_row_details(assembly_name: str, where_clauses: Sequence[str], columns: Sequence[str]) -> str:
    """The SV ``variants/details`` rows (``key`` and ``columns``) of the ``entries`` rows,
    alias ``e``, that ``where_clauses`` keep: the right side of a join on ``d.key = e.key``
    that answers exactly as the whole table does.

    ``where_clauses`` are a family's scope (``_structural_variant_scope_clauses``), which
    binds ``family_guid``. The details are read by their sort key, the family and then the
    key, for those rows' keys only: a key's details row is its family's, as the key hashes
    the family, so the read is the family's own rows. Joined whole, the right side is built
    from every family's SVs, with their annotation JSON, to answer one family's page or one
    SV."""
    entries_table = _structural_table_name(assembly_name, "entries")
    details_table = _structural_table_name(assembly_name, "variants/details")
    return (
        f"(SELECT key, {', '.join(columns)} FROM {details_table}"
        " WHERE family_guid = %(family_guid)s"
        f" AND key IN (SELECT e.key FROM {entries_table} AS e WHERE {' AND '.join(where_clauses)}))"
    )
