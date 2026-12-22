"""Pure filter, cursor, genotype, and ClickHouse SQL builders for the Global Variant Explorer."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Callable, Mapping, Sequence

from .clickhouse_variant_ids import _small_table_name
from .clickhouse_variant_queries import _small_annotation_filter_clauses
from .clickhouse_variant_records import PanelFilterConstraints, Region
from .clinvar_coga import NO_CLINVAR_COGA, ClinvarCogaRead
from .family_variant_filters import (
    SmallVariantQueryFilters,
    SmallVariantSampleFilter,
    parse_genotype_filter,
)
from .genotypes import ALT_CLASSES, HET, HOM_ALT, clickhouse_genotype_condition
from .small_variant_annotation_filters import (
    _small_annotation_key_membership_condition,
    _small_annotation_scope_clauses,
    _small_sample_call_condition,
)
from .small_variant_locus_filters import (
    _SMALL_REGION_WINDOW_MATCH,
    _small_callset_clauses,
    _small_locus_clauses,
    _small_panel_filter_condition,
    _small_region_window_rows,
    _small_row_filter_clauses,
    _small_variant_windows,
)
from .variant_carrier_state import CARRIERS_SUFFIX
from .variant_query_common import (
    _clickhouse_sample_ids,
    xpos_positions,
)
from .variant_ranking_cache import panel_members_digest

_COLUMN_KEYS_AT_ONCE = 5_000


# Carrier / homozygous / heterozygous conditions on a genotype column, from the one
# genotype classification: a carrier has an ALT allele (a haploid "0" is not one),
# and a haploid "1" or a "2/2" counts as homozygous.
def _gt_is_carrier(column: str, params: dict[str, Any]) -> str:
    return clickhouse_genotype_condition(column, ALT_CLASSES, param="gt_alt", params=params)


def _gt_is_hom(column: str, params: dict[str, Any]) -> str:
    return clickhouse_genotype_condition(column, {HOM_ALT}, param="gt_hom", params=params)


def _gt_is_het(column: str, params: dict[str, Any]) -> str:
    return clickhouse_genotype_condition(column, {HET}, param="gt_het", params=params)

_SORT_EXPR = {
    "total_samples": "total_samples",
    "het_samples": "het_samples",
    "hom_samples": "hom_samples",
    "total_families": "families",
    "position": "xpos",
}
_DEFAULT_SORT = "total_samples"
# Cap the cohort-wide distinct-key count so the explorer never pays an unbounded
# uniqExact over millions of keys per page. Past the cap the total is reported as the cap
# with total_is_estimated=True (the UI renders "N+").
_EXPLORER_COUNT_CAP = 10_000


def _bounded_total(raw_count: int) -> tuple[int, bool]:
    """Map the (cap+1)-capped distinct-key count to (total, is_estimated): past the cap the
    true total is unknown, so report the cap with the estimate flag set (UI shows "N+")."""
    if raw_count > _EXPLORER_COUNT_CAP:
        return _EXPLORER_COUNT_CAP, True
    return raw_count, False


# Keyset (seek) pagination. The ORDER BY is `{sort_expr} {dir}, xpos ASC, key ASC`,
# so a page boundary is fully described by the last row's (sort_value, xpos, key) — all
# integers (carrier counts or xpos; key is the UInt64 variant key). The cursor encodes that
# triple plus the sort/order it was issued for, so a stale cursor (after the user changes
# sort) is detected and ignored rather than silently mis-paging.
_CURSOR_VERSION = "v1"
# Column index of each sort_expr in a row of `_ranked_variants` (see that query).
_SORT_RAW_COL = {
    "families": 2,
    "hom_samples": 3,
    "het_samples": 4,
    "total_samples": 5,
    "xpos": 1,
}
_RAW_XPOS_COL = 1
_RAW_KEY_COL = 0


def _filters_fingerprint(
    filters: GlobalVariantFilters,
    assembly_id: str | None,
    panel_constraints: PanelFilterConstraints | None = None,
) -> str:
    """A short stable hash of everything that changes the result set (filter surface,
    assembly, and the genes and regions the panel filter applied). Bound into the cursor so
    a cursor leaked across a filter change (e.g. clicked during an in-flight refetch), or
    across an edit of the panel, is rejected rather than silently mis-paging."""
    payload = json.dumps(
        {"f": asdict(filters), "a": assembly_id, "p": panel_members_digest(panel_constraints)},
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def _encode_cursor(
    sort: str, order: str, fingerprint: str, sort_value: int, xpos: int, key: int
) -> str:
    raw = f"{_CURSOR_VERSION}:{sort}:{order}:{fingerprint}:{sort_value}:{xpos}:{key}"
    return base64.urlsafe_b64encode(raw.encode()).decode()


def _decode_cursor(
    cursor: str, sort: str, order: str, fingerprint: str
) -> tuple[int, int, int] | None:
    """Decode a cursor to (sort_value, xpos, key), or None if it is malformed or was issued
    for a different sort/order/filter set (treated as "start from the first page")."""
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        parts = raw.split(":")
    except (ValueError, UnicodeDecodeError, binascii.Error):
        return None
    if len(parts) != 7:
        return None
    version, c_sort, c_order, c_fingerprint, sort_value, xpos, key = parts
    if (version, c_sort, c_order, c_fingerprint) != (_CURSOR_VERSION, sort, order, fingerprint):
        return None
    try:
        parsed_sort, parsed_xpos, parsed_key = int(sort_value), int(xpos), int(key)
    except ValueError:
        return None
    uint64_max = (1 << 64) - 1
    if not (
        -(1 << 63) <= parsed_sort <= uint64_max
        and 0 <= parsed_xpos <= uint64_max
        and 0 <= parsed_key <= uint64_max
    ):
        return None
    return parsed_sort, parsed_xpos, parsed_key


def _seek_having(sort_expr: str, direction: str) -> str:
    """The HAVING predicate selecting rows strictly after the cursor under the ORDER BY
    `{sort_expr} {direction}, xpos ASC, key ASC`. Bound params: cur_sort/cur_xpos/cur_key.
    Correct even when sort_expr is `xpos` (the redundant middle term collapses cleanly)."""
    cmp = "<" if direction == "DESC" else ">"
    return (
        f"( {sort_expr} {cmp} %(cur_sort)s "
        f"OR ({sort_expr} = %(cur_sort)s AND xpos > %(cur_xpos)s) "
        f"OR ({sort_expr} = %(cur_sort)s AND xpos = %(cur_xpos)s AND key > %(cur_key)s) )"
    )

# Keys are lowercased to match _most_severe's case-insensitive lookup (and the
# casefolded impacts stored in annotation_index).
_IMPACT_RANK = {"high": 4, "moderate": 3, "low": 2, "modifier": 1}
# A review's classification is free text. The review dialog stores the class label
# ("Pathogenic - class 5", the same for ACMG and CNV classes); a review saved by another
# client may hold a class key ("acmg_class_4", "cnv_class_4") or the bare class word in any
# case or spelling ("Likely_Pathogenic", "VUS"). Each reads as the class it names:
# the class number when the text ends in one, else the class word. What is ranked is the class
# each review shows (review_class_label, as the family page reads it: a class word as its label,
# else the review's class tag, else the text).
_CLASS_NUMBER = re.compile(r"(?:^|_)class_([1-5])$")
_CLASSIFICATION_WORD_RANK = {
    "pathogenic": 5,
    "likely_pathogenic": 4,
    "uncertain_significance": 3,
    "variant_of_uncertain_significance": 3,
    "vus": 3,
    "likely_benign": 2,
    "benign": 1,
}
# The tag / classification filter reaches ClickHouse as a variant_id list inlined into the
# query, so it holds at most this many ids. Past it a search can miss matches: the export
# then reports itself truncated.
_MAX_TAG_FILTER_VARIANT_IDS = 200_000


def _classify_type(ref: str | None, alt: str | None) -> str:
    ref = ref or ""
    alt = alt or ""
    if len(ref) == 1 and len(alt) == 1:
        return "SNV"
    if len(ref) == len(alt) and len(ref) > 1:
        return "MNV"
    return "INDEL"


def _most_severe(
    values: Sequence[str], rank: Mapping[str, int] | Callable[[str], int]
) -> str | None:
    """The value of highest rank, as given; of two that rank alike, the first. ``rank`` is
    a table of lowercased values (an unlisted one ranks 0) or a function of the value."""
    index = _most_severe_index(values, rank)
    return None if index is None else str(values[index] or "").strip()


def _most_severe_index(
    values: Sequence[str], rank: Mapping[str, int] | Callable[[str], int]
) -> int | None:
    """The position in ``values`` of :func:`_most_severe`'s value; None when every value is
    empty."""
    best_index: int | None = None
    best_rank = -1
    for index, value in enumerate(values):
        text_value = str(value or "").strip()
        if not text_value:
            continue
        if callable(rank):
            value_rank = rank(text_value)
        else:
            value_rank = rank.get(text_value.lower(), 0)
        if value_rank > best_rank:
            best_rank = value_rank
            best_index = index
    return best_index


def _classification_rank(value: str) -> int:
    """The class a stored classification names, 5 (pathogenic) to 1 (benign); 0 for text
    that names no class, which any class outranks."""
    slug = re.sub(r"[^a-z0-9]+", "_", str(value or "").lower()).strip("_")
    match = _CLASS_NUMBER.search(slug)
    if match:
        return int(match.group(1))
    return _CLASSIFICATION_WORD_RANK.get(slug, 0)


def _first_non_empty(values: Sequence[str]) -> str | None:
    for value in values:
        text_value = str(value or "").strip()
        if text_value:
            return text_value
    return None


@dataclass(slots=True)
class GlobalVariantFilters:
    """The explorer's filters: those it shares with the family search, read by the family
    search's builders (``_carriers_where``), the review filter and the per-sample genotype
    filter; no family, inheritance, callset or callers' FILTER filter."""

    chromosome: str | None = None
    start: int | None = None
    end: int | None = None
    variant_type: str | None = None
    gene: str | None = None
    # The gene panel's id, as the request names it. The search reads the panel's genes and
    # regions for its assembly as the family page does (_panel_constraints).
    panel_id: str | None = None
    impacts: list[str] = field(default_factory=list)
    effects: list[str] = field(default_factory=list)
    clinvar: list[str] = field(default_factory=list)
    exclude_clinvar: list[str] = field(default_factory=list)
    rsid: str | None = None
    hgvsc: str | None = None
    hgvsp: str | None = None
    canonical_only: bool = False
    mane_only: bool = False
    lof_only: bool = False
    max_gnomad_af: float | None = None
    max_gnomad_exomes_af: float | None = None
    max_gnomad_genomes_af: float | None = None
    max_gnomad_popmax_af: float | None = None
    max_topmed_af: float | None = None
    max_gnomad_ac: int | None = None
    max_gnomad_hom_count: int | None = None
    max_gnomad_hemi_count: int | None = None
    # ClinVar P/LP keeps a variant past the consequence, in-silico and frequency filters, as
    # in the family search.
    clinvar_pathogenic_override: bool = False
    min_cadd: float | None = None
    min_revel: float | None = None
    min_spliceai: float | None = None
    keep_spliceai: float | None = None
    sift: str | None = None
    polyphen: str | None = None
    classifications: list[str] = field(default_factory=list)
    review_tags: list[str] = field(default_factory=list)
    # When False (default), imputed entries (GLIMPSE2/SHAPEIT) are excluded.
    include_imputed: bool = False
    # Per-sample genotype constraints, AND-ed together: the variant must satisfy
    # every constraint. Each is (sample_id, mode) with mode in
    # {"het", "hom", "het_hom"}.
    sample_genotype_filters: list[tuple[str, str]] = field(default_factory=list)
    # A cell of the cohort-frequency view (``variant_explorer_views``), read back: the
    # variant's carriers in scope between these bounds, and the gnomAD allele-frequency
    # class of the rows' own annotation (``GNOMAD_AF_CLASS_CONDITIONS``).
    min_total_samples: int | None = None
    max_total_samples: int | None = None
    gnomad_af_class: str | None = None

    def has_review_filter(self) -> bool:
        return bool(self.classifications) or bool(self.review_tags)


@dataclass(slots=True)
class ExplorerScope:
    assembly_id: str
    assembly_name: str
    project_ids: list[str]
    # CoGA's ClinVar release the request reads, once (design §6.1): its filters and its rows'
    # ClinVar read it.
    clinvar_coga: ClinvarCogaRead = NO_CLINVAR_COGA
    # The keys of the variants a query reads, when it reads only some (one page's columns,
    # :func:`_variant_columns`): every filter's subquery then gathers those variants alone
    # (``_small_family_key_condition``).
    annotation_keys: tuple[int, ...] = ()
    # Their positions in xpos, which the annotation tables' and ``entries``' sort keys are read by.
    annotation_xpos: tuple[int, ...] = ()




# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class _ShownMember:
    """A sample its family shows: an active member of a family of the scope's projects,
    with its role and phenotype in that family."""

    family_uuid: str
    sample_id: str
    sample_uuid: str
    role: str | None = None
    phenotype_summary: str | None = None


def _phenotype_summary(clinical_status: str) -> str | None:
    """A member's phenotype as the carriers list shows it: its clinical status, None when it is
    unknown."""
    return None if clinical_status == "unknown" else clinical_status



def _shown_calls(members: Sequence[_ShownMember]) -> tuple[tuple[str, str], ...]:
    """The (family UUID, sample ID) pair of every call the families show: each member's
    calls in its own family's rows, as the family search reads a family's members
    (``_clickhouse_sample_ids``)."""
    by_family: dict[str, list[str]] = {}
    for member in members:
        by_family.setdefault(member.family_uuid, []).append(member.sample_id)
    return tuple(
        (family_uuid, sample_id)
        for family_uuid, names in sorted(by_family.items())
        for sample_id in _clickhouse_sample_ids(names)
    )


def _shown_call(sample_column: str, *, family_column: str = "e.family_guid") -> str:
    """The call of ``sample_column`` in the row of ``family_column`` is one of a member its
    family shows (``%(shown_calls)s``, the pairs of :func:`_shown_calls`)."""
    return f"({family_column}, {sample_column}) IN %(shown_calls)s"



# --------------------------------------------------------------------------- #
# The family search's filters                                                 #
# --------------------------------------------------------------------------- #


# The Explorer's genotype modes, as the family page's genotype filter names them.
_GENOTYPE_MODE_FILTERS = {"het": "het", "hom": "hom", "het_hom": "het|hom"}


def _family_search_filters(filters: GlobalVariantFilters, scope: ExplorerScope) -> SmallVariantQueryFilters:
    """The explorer's filters as the family search's filter set, so both pages build each
    filter they share with one function (the filter modules ``small_variant_*``): the location, the
    variant type, the rsID, the gene, the excluded ClinVar classes and the per-transcript
    annotation filters. The explorer offers no transcript, interval list, callset, excluded
    genes or intervals, and none of a family's inheritance, phase set or callers' FILTER."""
    return SmallVariantQueryFilters(
        page=1,
        page_size=1,
        chromosome=filters.chromosome,
        start=filters.start,
        end=filters.end,
        variant_type=filters.variant_type,
        gene=filters.gene,
        rsid=filters.rsid,
        exclude_clinvar=list(filters.exclude_clinvar),
        impact=list(filters.impacts),
        effect=list(filters.effects),
        clinvar=list(filters.clinvar),
        clinvar_pathogenic_override=filters.clinvar_pathogenic_override,
        clinvar_coga_release=scope.clinvar_coga.release,
        hgvsc=filters.hgvsc,
        hgvsp=filters.hgvsp,
        canonical_only=filters.canonical_only,
        mane_only=filters.mane_only,
        lof_only=filters.lof_only,
        max_gnomad_af=filters.max_gnomad_af,
        max_gnomad_exomes_af=filters.max_gnomad_exomes_af,
        max_gnomad_genomes_af=filters.max_gnomad_genomes_af,
        max_gnomad_popmax_af=filters.max_gnomad_popmax_af,
        max_topmed_af=filters.max_topmed_af,
        max_gnomad_ac=filters.max_gnomad_ac,
        max_gnomad_hom_count=filters.max_gnomad_hom_count,
        max_gnomad_hemi_count=filters.max_gnomad_hemi_count,
        min_cadd=filters.min_cadd,
        min_revel=filters.min_revel,
        min_spliceai=filters.min_spliceai,
        keep_spliceai=filters.keep_spliceai,
        sift=filters.sift,
        polyphen=filters.polyphen,
    )


def _sample_genotype_condition(
    scope: ExplorerScope,
    query_filters: SmallVariantQueryFilters,
    sample_id: str,
    mode: str,
    *,
    index: int,
    include_imputed: bool,
    shown_members: Sequence[_ShownMember],
    params: dict[str, Any],
) -> str:
    """The variant (alias ``e``) is one that ``sample_id`` carries with ``mode``'s genotype
    (het, hom, or either: ``het_hom``, also for an unknown mode) in one of its rows in the
    scope's projects, imputed callsets left out unless included.

    The sample's call is read by the family page's sample filter
    (``_small_sample_call_condition``): the same genotype classes, so a haploid ``1`` is
    homozygous and a ``1/2`` heterozygous. It is read by variant, not by row: the explorer
    keeps a variant the sample carries and counts every carrier of the cohort, where the
    family page keeps the rows of its family alone (the owner's decision of 2026-11-06). The
    locus narrows the scan of the sample's rows; a variant's position is the same in every
    row, so it changes no result.

    Only the sample's calls in the rows of a family that shows it are read
    (``shown_members``); the sample may be named by its ID or its UUID. A sample no family
    of the scope shows, such as a member taken out of its family, keeps no variant (the
    owner's decision of 2026-11-06)."""
    member_of = [member for member in shown_members if sample_id in (member.sample_id, member.sample_uuid)]
    if not member_of:
        return "0"
    params[f"explorer_sample_{index}_families"] = tuple(sorted({member.family_uuid for member in member_of}))
    token = _GENOTYPE_MODE_FILTERS.get(str(mode or "").strip().lower(), _GENOTYPE_MODE_FILTERS["het_hom"])
    genotype_classes, _include_absent = parse_genotype_filter(token)
    call_condition = _small_sample_call_condition(
        tuple(_clickhouse_sample_ids(member.sample_id for member in member_of)),
        SmallVariantSampleFilter(sample_name=sample_id, genotype_classes=genotype_classes),
        prefix=f"explorer_sample_{index}",
        params=params,
        alias="gs",
    )
    sample_rows = [
        "gs.sign = 1",
        "gs.project_guid IN %(project_guids)s",
        f"gs.family_guid IN %(explorer_sample_{index}_families)s",
        *_small_callset_clauses(
            query_filters, params=params, exclude_imputed=not include_imputed, alias="gs"
        ),
        *_small_locus_clauses(query_filters, params=params, alias="gs"),
        call_condition,
    ]
    if scope.annotation_keys:
        # The page's variants alone, as the annotation subqueries (``_small_family_key_condition``).
        params["annotation_keys"] = scope.annotation_keys
        params["annotation_xpos"] = scope.annotation_xpos
        sample_rows.append("gs.xpos IN %(annotation_xpos)s AND gs.key IN %(annotation_keys)s")
    entries_table = _small_table_name(scope.assembly_name, "entries")
    return f"e.key IN (SELECT gs.key FROM {entries_table} AS gs WHERE {' AND '.join(sample_rows)})"


# --------------------------------------------------------------------------- #


def _panel_keeps_nothing(panel_constraints: PanelFilterConstraints | None) -> bool:
    """A panel with neither genes nor regions for the assembly keeps no variant, as on the
    family page."""
    return panel_constraints is not None and not (
        panel_constraints.genes or panel_constraints.regions
    )


def _region_key_condition(
    scope: ExplorerScope,
    query_filters: SmallVariantQueryFilters,
    regions: Sequence[Region],
    *,
    prefix: str,
    params: dict[str, Any],
) -> str | None:
    """``key IN`` the variants of the assembly that overlap one of ``regions`` by the family
    page's rule (``_small_region_filter_condition``), each variant at its position in the
    annotation index; None without a region.

    Testing each row against every region took minutes across every family of the cohort
    for a panel of a thousand genes. Here the annotation index is joined to the regions on
    64-kb windows (``_small_region_window_rows``), the join the family page makes over a
    family's own rows (``_small_family_region_condition``): each region is listed under
    every window it touches and each variant under every window its REF touches, and a pair
    that shares a window is kept when the two overlap by that rule. The regions are read as
    the family page reads them (``_small_region_bounds``).

    The annotation index is read within the search's locus, as the annotation subqueries read
    it (``_small_annotation_scope_clauses``), and, for a query that reads some variants alone,
    for their keys (``ExplorerScope.annotation_keys``): every variant the search reads lies
    there, so the set keeps the same rows.
    """
    region_rows = _small_region_window_rows(regions, prefix=prefix, params=params)
    if region_rows is None:
        return None
    columns, windows = _small_variant_windows("ai")
    annotation_index = _small_table_name(scope.assembly_name, "variants/annotation_index")
    index_where = _small_annotation_scope_clauses(query_filters, params=params, alias="ai")
    if scope.annotation_keys:
        params["annotation_keys"] = scope.annotation_keys
        params["annotation_positions"] = xpos_positions(scope.annotation_xpos)
        index_where.append("ai.pos IN %(annotation_positions)s AND ai.key IN %(annotation_keys)s")
    where_sql = f" WHERE {' AND '.join(index_where)}" if index_where else ""
    return (
        f"key IN (SELECT v.key FROM (SELECT ai.key AS key, {columns}"
        f" FROM {annotation_index} AS ai {windows}{where_sql})"
        f" AS v INNER JOIN ({region_rows}) AS r {_SMALL_REGION_WINDOW_MATCH})"
    )


def _panel_condition(
    scope: ExplorerScope,
    query_filters: SmallVariantQueryFilters,
    panel_constraints: PanelFilterConstraints,
    params: dict[str, Any],
) -> str | None:
    """The family page's panel condition (``_small_panel_filter_condition``) on the
    explorer's entry rows (alias ``e``): a variant in one of the panel's regions, or
    annotated with one of its genes in the row's own gene symbols or in the gene index.
    Every panel is matched both ways, whatever its size, as on the family page: a panel of
    more than 1,000 regions, such as the Mendeliome, was matched on gene symbols alone
    (owner decision 2026-10-14). Only the regions are tested another way, with the same
    answer (:func:`_region_key_condition`)."""

    def region_condition(
        regions: Sequence[Region], *, prefix: str, params: dict[str, Any]
    ) -> str | None:
        return _region_key_condition(scope, query_filters, regions, prefix=prefix, params=params)

    return _small_panel_filter_condition(
        scope,
        # The locus narrows the scan of the gene index, as on the family page.
        query_filters,
        panel_constraints,
        params=params,
        region_condition=region_condition,
    )


def _carriers_where(
    scope: ExplorerScope,
    filters: GlobalVariantFilters,
    params: dict[str, Any],
    *,
    tag_variant_ids: Sequence[str] | None,
    shown_members: Sequence[_ShownMember],
    panel_constraints: PanelFilterConstraints | None = None,
    window: ExplorerWindow | None = None,
) -> list[str]:
    """The WHERE clauses on the rows of the variant carrier summary (alias ``e``,
    ``variant_carrier_summary``) for these filters. ``panel_constraints`` is the panel as
    :func:`_panel_constraints` read it, and ``shown_members`` the samples the scope's families
    show (:func:`_shown_members`). With ``window`` (and ``filters`` its own,
    :meth:`ExplorerWindow.filters`), the rows and every subquery's are those of the window,
    under each name of its chromosome it holds (:class:`ExplorerWindow`).

    A row of the summary holds the carriers of one family's rows of one class: their
    annotation set, rsID, gene symbols and whether their callset is imputed, the columns the
    filters read on a row. The carriers are the members its family shows (the owner's decision
    of 2026-11-06), so a sample its family does not show, such as a member taken out of it, is
    neither counted nor keeps a variant. A family is in scope when it is linked to one of the
    scope's projects (``hasAny(e.projects, …)``).

    Each filter the explorer shares with the family search is read by the family search's own
    builder (the filter modules ``small_variant_*``), on each row as the family page reads it: the
    variant type, the location (the chromosome with or without ``chr``, chrM by any of its
    names), the rsID (``_small_row_filter_clauses``); the gene, the per-transcript annotation
    filters and the excluded ClinVar classes, each on the row's own annotation
    (``_small_annotation_filter_clauses``); and the gene panel (:func:`_panel_condition`). A
    variant's row is so kept exactly when its family's page keeps the rows of that class, and
    the explorer counts the carriers of the rows it keeps: a variant two families carry under
    two annotations (two VEP runs) is counted, under an annotation filter, in the family whose
    own annotation meets it (the owner's decision of 2026-11-06). The imputed callsets are left
    out unless included.

    The explorer's own filters are the review (tag and classification) filter, across the
    accessible families, and the sample genotype filter, read by variant
    (:func:`_sample_genotype_condition`)."""
    clauses = ["e.key != 0", "hasAny(e.projects, %(scope_projects)s)"]
    params["project_guids"] = tuple(scope.project_ids)
    params["scope_projects"] = list(scope.project_ids)
    if not filters.include_imputed:
        clauses.append("NOT e.imputed")

    if tag_variant_ids is not None:
        # An empty set means "review filter matched nothing".
        params["tag_variant_ids"] = tuple(tag_variant_ids) or ("",)
        clauses.append("e.variantId IN %(tag_variant_ids)s")

    query_filters = _family_search_filters(filters, scope)
    # First: the annotation and panel subqueries repeat the locus these clauses bind. The
    # imputed callsets are the summary's own column, above.
    clauses.extend(_small_row_filter_clauses(scope, query_filters, params=params, exclude_imputed=False))

    # Each sample is its own membership subquery; AND-ing them means the variant must
    # satisfy every per-sample genotype constraint.
    for index, (sample_id, mode) in enumerate(filters.sample_genotype_filters):
        sample_id = str(sample_id).strip()
        if not sample_id:
            continue
        clauses.append(
            _sample_genotype_condition(
                scope,
                query_filters,
                sample_id,
                mode,
                index=index,
                include_imputed=filters.include_imputed,
                shown_members=shown_members,
                params=params,
            )
        )

    clauses.extend(_small_annotation_filter_clauses(scope, query_filters, params=params))

    if panel_constraints is not None:
        # A panel with neither genes nor regions keeps nothing ("0"); the search returns
        # before it asks ClickHouse.
        clauses.append(_panel_condition(scope, query_filters, panel_constraints, params) or "0")

    if filters.gnomad_af_class is not None:
        # An unknown class keeps nothing.
        condition = GNOMAD_AF_CLASS_CONDITIONS.get(filters.gnomad_af_class)
        clauses.append(
            _small_annotation_key_membership_condition(scope, query_filters, params=params, condition=condition)
            if condition
            else "0"
        )

    if window is not None:
        # The locus clauses above bind the chromosome's names as the family page's filter
        # names them; a window reads every name its chromosome has in the summary.
        params["chromosomes"] = window.chromosomes
    return clauses


# The gnomAD allele-frequency classes of the cohort-frequency view, on the annotation index
# (alias ``ai``): absent, below 0.1 %, 0.1–1 %, 1–5 %, 5 % and over.
GNOMAD_AF_CLASS_CONDITIONS: dict[str, str] = {
    "absent": "ai.max_gnomad_af IS NULL",
    "below_0.1": "ai.max_gnomad_af < 0.001",
    "0.1_1": "ai.max_gnomad_af >= 0.001 AND ai.max_gnomad_af < 0.01",
    "1_5": "ai.max_gnomad_af >= 0.01 AND ai.max_gnomad_af < 0.05",
    "above_5": "ai.max_gnomad_af >= 0.05",
}


def _total_samples_having(filters: GlobalVariantFilters, params: dict[str, Any]) -> str:
    """The carrier-count bounds of a cohort-frequency cell, after the variant's counts
    (``AND …`` to follow ``HAVING total_samples > 0``), or ''."""
    parts: list[str] = []
    if filters.min_total_samples is not None:
        params["min_total_samples"] = int(filters.min_total_samples)
        parts.append("total_samples >= %(min_total_samples)s")
    if filters.max_total_samples is not None:
        params["max_total_samples"] = int(filters.max_total_samples)
        parts.append("total_samples <= %(max_total_samples)s")
    return "".join(f" AND {part}" for part in parts)


# The summary is sorted by ``xpos, key``: grouped in that order, a query holds one variant's
# sums at a time, however many variants it reads.
_IN_ORDER = "optimize_aggregation_in_order = 1"


def _carriers_table(scope: ExplorerScope) -> str:
    return _small_table_name(scope.assembly_name, CARRIERS_SUFFIX)


# --------------------------------------------------------------------------- #
# A broad filter, one genomic window at a time                                #
# --------------------------------------------------------------------------- #

# A filter read by a subquery (an annotation filter, the gene panel, the rsID, a sample's
# genotype) gathers the variants it keeps, of every family of the cohort, into a set that its
# query holds whole while it reads the summary. A broad filter (rare only, a panel of thousands
# of genes) keeps most of the cohort's variants: tens of millions at 1,000 genomes. So a search
# asks first in one query whose every set may hold this many variants. Past it ClickHouse
# refuses the query (SET_SIZE_LIMIT_EXCEEDED, never a cut set: ``set_overflow_mode`` throws)
# and the search reads the summary window by window, each query's sets holding that window's
# variants alone (:class:`ExplorerWindow`).
_ONE_QUERY_SET_ROWS = 2_000_000
# The length of a window, in bases: about a million variants of 1,000 genomes.
WINDOW_BASES = 50_000_000
# Windows read at once.
WINDOWS_AT_ONCE = 4
# ``xpos`` is the chromosome's rank times this, plus the position (``_xpos``).
_XPOS_RANK = 1_000_000_000
# The chromosome of each rank, as ``_xpos`` ranks it; other contigs share rank 99.
_RANK_CHROMOSOME = {**{rank: str(rank) for rank in range(1, 23)}, 23: "X", 24: "Y", 25: "M"}


@dataclass(frozen=True, slots=True)
class ExplorerWindow:
    """The summary's variants of one chromosome rank (``xpos`` divided by 10⁹) from position
    ``start`` to ``end``, either open when None.

    ``chromosome`` is the name the locus filters compute ``xpos`` from, and ``chromosomes`` the
    names the window's rows are read under: every name the summary holds for the rank (``1`` and
    ``chr1``; every contig of rank 99), or, under the chromosome filter, the names it reads
    (``_chromosome_options``). Each variant of the summary so lies in exactly one window of
    :func:`explorer_windows`, and the windows' counts add up to one query's. A variant's
    annotation rows were written by the import of its rows, at its name and position, so a
    subquery read within the window gathers every annotation row the window's variants have:
    it keeps the same rows."""

    rank: int
    chromosome: str
    chromosomes: tuple[str, ...]
    start: int | None
    end: int | None

    def filters(self, filters: GlobalVariantFilters) -> GlobalVariantFilters:
        """``filters`` with the window as their locus."""
        return replace(filters, chromosome=self.chromosome, start=self.start, end=self.end)

    @property
    def first_xpos(self) -> int:
        return self.rank * _XPOS_RANK + (self.start or 0)

    @property
    def last_xpos(self) -> int:
        return self.rank * _XPOS_RANK + (self.end if self.end is not None else _XPOS_RANK - 1)



def _one_query_settings() -> str:
    """The settings of a search's query over its whole locus: in the summary's order, each set
    held to :data:`_ONE_QUERY_SET_ROWS`."""
    return f"{_IN_ORDER}, max_rows_in_set = {_ONE_QUERY_SET_ROWS}, set_overflow_mode = 'throw'"


def _set_limit_passed(exc: Exception) -> bool:
    """ClickHouse refused the query: one of its sets passed ``max_rows_in_set``."""
    return "SET_SIZE_LIMIT_EXCEEDED" in str(exc)

