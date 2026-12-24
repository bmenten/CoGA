"""Global Small Variant Explorer aggregation engine.

This service powers a *variant-centric* view of small variants (SNVs/indels)
aggregated across every project a user can access, independent of family
boundaries. Each result row is one unique variant (keyed by the ClickHouse
``UInt64`` variant key) summarising carrier counts across the whole accessible
cohort; the gene, transcript and cohort-frequency views (``variant_explorer_views``)
summarise the same rows by gene, by transcript and by frequency class.

Design notes
------------
* **Counts from the variant carrier summary.** The carriers of each variant are kept per
  family as its rows are written (``variant_carrier_summary``): a page groups one summary
  row per variant, project set and class of rows, not every family's ``entries`` row, so
  it reads the same amount of data whatever the number of families. The summary is
  grouped in its sort order (``xpos, key``), so a query holds one variant's sums at a time.
  A family whose variants are being written, or changed since the summary was last brought
  up to date, is named in ``pending_families``.
* **Permissions.** Every query is scoped to the project GUIDs the user can
  access (admins -> all projects, viewers -> ``metadata_project_ids``).
  ``project_guid`` in ClickHouse equals the Postgres project UUID string and
  ``family_guid`` equals the family UUID string. A summary row names the projects of its
  family, and a page keeps the rows of families linked to a project in scope.
* **Tags / classification** live in Postgres (``small_variant_reviews``,
  per-family, one per analysis that reviewed the variant). We bridge to ClickHouse on
  ``variant_id`` (TEXT, e.g. ``1-1000-A-T``) — the same bridge the family page uses —
  because ``variant_key`` is only stored when it fits a signed BIGINT. A family's row reads
  the reviews of every analysis of the family (``analysis_reviews.review_in_effect_sql``):
  each analysis's own review of the variant, and a shared review an analysis without one of
  its own reads; a shared review every analysis replaced with its own is not read.
* **Filters.** Each filter the explorer shares with the family search is the family
  search's own SQL (``small_variant_locus_filters``, ``small_variant_annotation_filters``,
  ``clickhouse_variant_queries``), read on each summary row as its
  family page reads the rows of that class, so a row counts the carriers of the family
  pages that keep the variant (``_carriers_where``).
* **A broad filter, one window at a time.** A filter read by a subquery gathers the variants
  it keeps, of the whole cohort, into a set its query holds. A search asks first in one query
  whose sets may each hold two million variants; a broader filter (rare only, a large panel)
  is refused there and read one genomic window of the summary at a time
  (:class:`ExplorerWindow`), the windows' counts and pages merged: the same variants, counts
  and order. A page's columns are read for its variants alone (``annotation_keys``).
* **The samples their family shows.** A row holds a call of every sample of the VCF it was
  imported from, also of a member taken out of the family since. The summary counts, in
  each family's rows, the calls of the family's active members alone, as the family search
  does (``_visible_clickhouse_sample_ids``), and so do the carriers and the sample genotype
  filter (the owner's decision of 2026-11-06, ``_shown_members``).
"""

from __future__ import annotations


import asyncio
from dataclasses import dataclass, replace
from typing import Any, Awaitable, Callable, Sequence, TypeVar

from clickhouse_connect.driver.exceptions import ClickHouseError
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.clickhouse import execute_clickhouse
from ..core.csv_export import TRUNCATED_BY_REVIEW_FILTER_LIMIT, TRUNCATED_BY_ROW_LIMIT
from ..schemas import (
    GlobalVariantPageOut,
    GlobalVariantRowOut,
)
from .access_control import CurrentUser
from .clickhouse_family_panels import _fetch_panel_constraints
from .clickhouse_variant_ids import _xpos
from .clickhouse_variant_records import PanelFilterConstraints
from .clinvar_coga import (
    clinvar_classification,
    clinvar_coga_values,
)
from .review_pg_utils import review_class_filter
from .variant_carrier_summary import (
    VARIANT_CARRIER_COUNTS_SQL as _VARIANT_COUNTS,
    pending_variant_carrier_families,
)
from .variant_explorer_carriers import (
    _fetch_annotation_display,
    _review_display_map,
    _review_filter_variant_ids,
    _shown_members,
    get_variant_carriers,
    list_explorer_assemblies,
    list_explorer_samples,
    resolve_scope,
)
from .variant_explorer_filters import (
    GNOMAD_AF_CLASS_CONDITIONS,
    WINDOW_BASES,
    WINDOWS_AT_ONCE,
    ExplorerScope,
    ExplorerWindow,
    GlobalVariantFilters,
    _COLUMN_KEYS_AT_ONCE,
    _DEFAULT_SORT,
    _EXPLORER_COUNT_CAP,
    _IMPACT_RANK,
    _IN_ORDER,
    _RANK_CHROMOSOME,
    _RAW_KEY_COL,
    _RAW_XPOS_COL,
    _SORT_EXPR,
    _SORT_RAW_COL,
    _XPOS_RANK,
    _ShownMember,
    _bounded_total,
    _carriers_table,
    _carriers_where,
    _classification_rank,
    _classify_type,
    _decode_cursor,
    _encode_cursor,
    _filters_fingerprint,
    _first_non_empty,
    _most_severe,
    _most_severe_index,
    _one_query_settings,
    _panel_keeps_nothing,
    _seek_having,
    _set_limit_passed,
    _total_samples_having,
)
from .variant_query_common import _chromosome_options

__all__ = [
    "ExplorerScope",
    "ExplorerWindow",
    "GNOMAD_AF_CLASS_CONDITIONS",
    "GlobalVariantExport",
    "GlobalVariantFilters",
    "WINDOW_BASES",
    "WINDOWS_AT_ONCE",
    "explorer_windows",
    "export_global_small_variants",
    "get_variant_carriers",
    "list_explorer_assemblies",
    "list_explorer_samples",
    "resolve_scope",
    "search_global_small_variants",
]




async def _panel_constraints(
    session: AsyncSession, scope: ExplorerScope, filters: GlobalVariantFilters
) -> PanelFilterConstraints | None:
    """The panel's genes and regions as the family page reads them, for the explorer's
    assembly; None without a panel filter.

    It is the family page's own reading (``_fetch_panel_constraints``): the panel's genes
    and the names of its stored regions, the regions stored for this assembly (PanelApp's
    coordinates), and each gene's loci in this assembly's gene reference. An id that is no
    UUID is refused (400), and a panel that does not exist answers 404, as on the family
    page. So a panel of regions only filters by its regions, and a variant in one of a
    panel's regions is kept.
    """
    if not filters.panel_id:
        return None
    return await _fetch_panel_constraints(session, filters.panel_id, assembly_id=scope.assembly_id)



async def explorer_windows(scope: ExplorerScope, filters: GlobalVariantFilters) -> list[ExplorerWindow]:
    """The windows of the summary's variants within the filters' locus, in genome order: per
    chromosome rank, every :data:`WINDOW_BASES` bases from the first variant to the last. The
    first and the last window of a rank are open where the locus is: a variant written after
    this read lies in a window too."""
    rows = await execute_clickhouse(
        f"""
        SELECT intDiv(xpos, {_XPOS_RANK}) AS rank, groupUniqArray(chrom),
               min(xpos % {_XPOS_RANK}), max(xpos % {_XPOS_RANK})
        FROM {_carriers_table(scope)}
        WHERE key != 0
        GROUP BY rank
        ORDER BY rank
        """,
        {},
    )
    wanted_rank: int | None = None
    options: tuple[str, ...] = ()
    if filters.chromosome:
        options = _chromosome_options(filters.chromosome)
        wanted_rank = _xpos(filters.chromosome, 0) // _XPOS_RANK
    windows: list[ExplorerWindow] = []
    for rank_value, stored_names, first, last in rows or []:
        rank = int(rank_value)
        if wanted_rank is not None and rank != wanted_rank:
            continue
        names = tuple(sorted({str(name) for name in stored_names or ()}))
        if not names:
            continue
        chromosome = filters.chromosome or _RANK_CHROMOSOME.get(rank) or names[0]
        low = max(int(first), filters.start or 0)
        high = int(last) if filters.end is None else min(int(last), filters.end)
        if low > high:
            continue
        first_index, last_index = low // WINDOW_BASES, high // WINDOW_BASES
        for index in range(first_index, last_index + 1):
            windows.append(
                ExplorerWindow(
                    rank=rank,
                    chromosome=chromosome,
                    chromosomes=options or names,
                    start=filters.start if index == first_index else index * WINDOW_BASES,
                    end=filters.end if index == last_index else (index + 1) * WINDOW_BASES - 1,
                )
            )
    return windows



_Read = TypeVar("_Read")


@dataclass(slots=True)
class _Search:
    """A search's scope and filters, with what Postgres resolved them to: the review filter's
    variants, the samples the families show and the gene panel. Its queries are built over the
    whole locus or one window (:meth:`where`), and read in one query until a set passes its
    limit; from then on every query of the search reads window by window (:meth:`read`)."""

    scope: ExplorerScope
    filters: GlobalVariantFilters
    tag_variant_ids: Sequence[str] | None
    shown_members: Sequence[_ShownMember]
    panel_constraints: PanelFilterConstraints | None
    windows: list[ExplorerWindow] | None = None

    def where(
        self, window: ExplorerWindow | None = None, *, keys: Sequence[int] = (), xpos: Sequence[int] = ()
    ) -> tuple[str, str, dict[str, Any]]:
        """The WHERE (:func:`_carriers_where`), the carrier-count bounds that follow
        ``HAVING total_samples > 0`` (:func:`_total_samples_having`) and their parameters, over
        ``window`` (the whole locus when None) and, with ``keys`` (at ``xpos``), for those variants
        alone."""
        params: dict[str, Any] = {}
        scope = (
            replace(
                self.scope,
                annotation_keys=tuple(int(key) for key in keys),
                annotation_xpos=tuple(sorted({int(value) for value in xpos})),
            )
            if keys
            else self.scope
        )
        filters = window.filters(self.filters) if window is not None else self.filters
        clauses = _carriers_where(
            scope,
            filters,
            params,
            tag_variant_ids=self.tag_variant_ids,
            shown_members=self.shown_members,
            panel_constraints=self.panel_constraints,
            window=window,
        )
        return " AND ".join(clauses), _total_samples_having(filters, params), params

    async def read(
        self,
        one_query: Callable[[], Awaitable[_Read]],
        by_window: Callable[[list[ExplorerWindow]], Awaitable[_Read]],
    ) -> _Read:
        """``one_query``'s answer, or, once a set of the search passed its limit,
        ``by_window``'s over the windows of the search's locus."""
        if self.windows is None:
            try:
                return await one_query()
            except ClickHouseError as exc:
                if not _set_limit_passed(exc):
                    raise
                self.windows = await explorer_windows(self.scope, self.filters)
        return await by_window(self.windows)


async def _windows_at_once(
    windows: Sequence[ExplorerWindow],
    run: Callable[[ExplorerWindow], Awaitable[_Read]],
    *,
    enough: Callable[[list[_Read]], bool] = lambda _done: False,
) -> list[_Read]:
    """``run`` over the windows in their order, :data:`WINDOWS_AT_ONCE` at a time, the
    answers in the windows' order; it stops after the batch that makes ``enough`` true."""
    answers: list[_Read] = []
    for first in range(0, len(windows), WINDOWS_AT_ONCE):
        batch = windows[first : first + WINDOWS_AT_ONCE]
        answers.extend(await asyncio.gather(*(run(window) for window in batch)))
        if enough(answers):
            break
    return answers


async def _count_variants(search: _Search) -> int:
    """The distinct variants with a carrier in the rows kept, counted up to the cap (one
    more distinguishes "exactly cap" from "more"): grouped in the summary's order, the count
    stops at the cap. Window by window, the windows' counts are summed until they pass it."""

    async def count(window: ExplorerWindow | None, settings: str) -> int:
        where_sql, having_sql, params = search.where(window)
        rows = await execute_clickhouse(
            f"""
            SELECT count()
            FROM (
                SELECT e.key AS key, {_VARIANT_COUNTS}
                FROM {_carriers_table(search.scope)} AS e
                WHERE {where_sql}
                GROUP BY e.xpos, e.key
                HAVING total_samples > 0 {having_sql}
                LIMIT {_EXPLORER_COUNT_CAP + 1}
            )
            SETTINGS {settings}
            """,
            params,
        )
        return int(rows[0][0]) if rows and rows[0] else 0

    async def by_window(windows: list[ExplorerWindow]) -> int:
        counts = await _windows_at_once(
            windows,
            lambda window: count(window, _IN_ORDER),
            enough=lambda done: sum(done) > _EXPLORER_COUNT_CAP,
        )
        return sum(counts)

    return await search.read(lambda: count(None, _one_query_settings()), by_window)


async def _pending_families(session: AsyncSession, scope: ExplorerScope) -> list[str]:
    """The families of the scope whose variants the summary does not hold as they are now:
    being written, or changed since the summary was last brought up to date."""
    return await pending_variant_carrier_families(
        session, scope.assembly_id, scope.assembly_name, scope.project_ids
    )


async def search_global_small_variants(
    session: AsyncSession,
    *,
    user: CurrentUser,
    filters: GlobalVariantFilters,
    assembly_id: str | None = None,
    cursor: str | None = None,
    page_size: int = 50,
    sort: str = _DEFAULT_SORT,
    order: str = "desc",
) -> GlobalVariantPageOut:
    page_size = max(1, min(page_size, 200))
    # Normalize to the canonical sort/order actually used so the cursor records exactly that
    # (an unknown sort would otherwise be queried as the default but stored verbatim, making
    # every subsequent cursor self-reject).
    sort = sort if sort in _SORT_EXPR else _DEFAULT_SORT
    order = "asc" if str(order).lower() == "asc" else "desc"
    sort_expr = _SORT_EXPR[sort]
    direction = "ASC" if order == "asc" else "DESC"

    scope = await resolve_scope(session, user, assembly_id)
    if scope is None:
        return GlobalVariantPageOut(total=0, page_size=page_size, assembly_id=assembly_id)

    pending = await _pending_families(session, scope)
    empty_page = GlobalVariantPageOut(
        total=0,
        page_size=page_size,
        assembly_id=scope.assembly_id,
        assembly_name=scope.assembly_name,
        pending_families=len(pending),
    )
    # The panel first, as on the family page: a panel that does not exist answers 404.
    panel_constraints = await _panel_constraints(session, scope, filters)
    if _panel_keeps_nothing(panel_constraints):
        return empty_page
    # A capped tag set is reported by the export only: the page has no field for it.
    tag_variant_ids, _review_filter_capped = await _review_filter_variant_ids(
        session, scope, filters
    )
    if tag_variant_ids == []:
        return empty_page
    # No family of the scope shows a sample: nothing to count.
    shown_members = await _shown_members(session, scope.project_ids)
    if not shown_members:
        return empty_page

    search = _Search(
        scope=scope,
        filters=filters,
        tag_variant_ids=tag_variant_ids,
        shown_members=shown_members,
        panel_constraints=panel_constraints,
    )
    total, total_is_estimated = _bounded_total(await _count_variants(search))
    if total == 0:
        return empty_page

    # Keyset (seek) page: the cursor carries the previous page's last (sort_value, xpos,
    # key); a stale cursor (sort/order/filters, or the panel's genes and regions, changed)
    # decodes to None and we start at top.
    fingerprint = _filters_fingerprint(filters, scope.assembly_id, panel_constraints)
    seek_having: str | None = None
    seek_params: dict[str, Any] | None = None
    decoded = _decode_cursor(cursor, sort, order, fingerprint) if cursor else None
    if decoded is not None:
        cur_sort, cur_xpos, cur_key = decoded
        seek_having = _seek_having(sort_expr, direction)
        seek_params = {"cur_sort": cur_sort, "cur_xpos": cur_xpos, "cur_key": cur_key}

    # Fetch one extra row as a "has next page" probe so the last page never advertises a
    # cursor that would land on an empty page (which a bare len==page_size check would).
    variants, row_cursors = await _fetch_variant_rows(
        session,
        search,
        sort_expr=sort_expr,
        direction=direction,
        limit=page_size + 1,
        seek_having=seek_having,
        seek_params=seek_params,
    )

    next_cursor: str | None = None
    if len(variants) > page_size:
        next_cursor = _encode_cursor(sort, order, fingerprint, *row_cursors[page_size - 1])
        variants = variants[:page_size]
    return GlobalVariantPageOut(
        total=total,
        total_is_estimated=total_is_estimated,
        page_size=page_size,
        next_cursor=next_cursor,
        assembly_id=scope.assembly_id,
        assembly_name=scope.assembly_name,
        pending_families=len(pending),
        clinvar_coga_release=scope.clinvar_coga.release,
        variants=variants,
    )


async def _ranked_variants(
    search: _Search,
    *,
    sort_expr: str,
    direction: str,
    limit: int,
    seek_having: str | None = None,
    seek_params: dict[str, Any] | None = None,
) -> list[tuple[Any, ...]]:
    """The page's variants in their order, each as ``(key, xpos, families, hom_samples,
    het_samples, total_samples)``.

    Window by window, a page sorted by position reads the windows in that order, from the
    cursor's, until it is full; a page sorted by a count reads the first ``limit`` of every
    window and keeps the first ``limit`` of those, in the page's order."""
    seek_sql = f" AND {seek_having}" if seek_having else ""

    async def ranked(window: ExplorerWindow | None, settings: str) -> list[tuple[Any, ...]]:
        where_sql, having_sql, params = search.where(window)
        params["limit"] = limit
        if seek_params:
            params.update(seek_params)
        return list(
            await execute_clickhouse(
                f"""
                SELECT key, xpos, families, hom_samples, het_samples, total_samples
                FROM (
                    SELECT e.key AS key, e.xpos AS xpos, {_VARIANT_COUNTS}
                    FROM {_carriers_table(search.scope)} AS e
                    WHERE {where_sql}
                    GROUP BY e.xpos, e.key
                    HAVING total_samples > 0 {having_sql}{seek_sql}
                    ORDER BY {sort_expr} {direction}, xpos ASC, key ASC
                    LIMIT %(limit)s
                )
                ORDER BY {sort_expr} {direction}, xpos ASC, key ASC
                SETTINGS {settings}
                """,
                params,
            )
            or []
        )

    def run(window: ExplorerWindow) -> Awaitable[list[tuple[Any, ...]]]:
        return ranked(window, _IN_ORDER)

    async def by_window(windows: list[ExplorerWindow]) -> list[tuple[Any, ...]]:
        if sort_expr == "xpos":
            # A window wholly before the cursor holds none of the rows after it.
            cursor_xpos = int(seek_params["cur_xpos"]) if seek_params else None
            if direction == "ASC":
                ordered = [w for w in windows if cursor_xpos is None or w.last_xpos >= cursor_xpos]
            else:
                ordered = [w for w in reversed(windows) if cursor_xpos is None or w.first_xpos <= cursor_xpos]
            answers = await _windows_at_once(
                ordered, run, enough=lambda done: sum(len(rows) for rows in done) >= limit
            )
            return [row for rows in answers for row in rows][:limit]
        column = _SORT_RAW_COL[sort_expr]
        sign = -1 if direction == "DESC" else 1

        def order(row: tuple[Any, ...]) -> tuple[int, int, int]:
            return (sign * int(row[column]), int(row[_RAW_XPOS_COL]), int(row[_RAW_KEY_COL]))

        kept: list[tuple[Any, ...]] = []
        for first in range(0, len(windows), WINDOWS_AT_ONCE):
            batch = windows[first : first + WINDOWS_AT_ONCE]
            answers = await asyncio.gather(*(run(window) for window in batch))
            kept = sorted([*kept, *(row for rows in answers for row in rows)], key=order)[:limit]
        return kept

    return await search.read(lambda: ranked(None, _one_query_settings()), by_window)


# The variants whose columns one query reads: an export's 50,001 keys, named in every filter's
# subquery, would make a query text of several MB.
# Rows fetched in one ClickHouse query when reading a page's annotation columns.
async def _variant_columns(search: _Search, rows: Sequence[tuple[Any, ...]]) -> dict[int, tuple[Any, ...]]:
    """Per variant of ``rows``: its ID, chromosome, position, REF and ALT, an rsID of a row it
    is kept by, and the gene symbols of those rows; read from the summary rows the page keeps
    whose carriers have not been taken out. Every filter's subquery gathers these variants
    alone (``ExplorerScope.annotation_keys``), so a query holds that many, whatever the
    filters; :data:`_COLUMN_KEYS_AT_ONCE` variants a query."""
    columns: dict[int, tuple[Any, ...]] = {}
    for first in range(0, len(rows), _COLUMN_KEYS_AT_ONCE):
        columns.update(await _variant_columns_of(search, rows[first : first + _COLUMN_KEYS_AT_ONCE]))
    return columns


async def _variant_columns_of(search: _Search, rows: Sequence[tuple[Any, ...]]) -> dict[int, tuple[Any, ...]]:
    page_keys = tuple(int(row[0]) for row in rows)
    page_xpos = tuple(sorted({int(row[1]) for row in rows}))
    where_sql, _having_sql, column_params = search.where(keys=page_keys, xpos=page_xpos)
    column_params["page_keys"] = page_keys
    column_params["page_xpos"] = page_xpos
    result = await execute_clickhouse(
        f"""
        SELECT
            key,
            min(variant_id),
            min(variant_chrom),
            min(variant_pos),
            min(variant_ref),
            min(variant_alt),
            minIf(row_rsid, row_rsid != ''),
            arraySort(arrayDistinct(arrayFlatten(groupArray(row_gene_symbols))))
        FROM (
            SELECT
                e.key AS key,
                min(e.variantId) AS variant_id,
                min(e.chrom) AS variant_chrom,
                min(e.pos) AS variant_pos,
                min(e.ref) AS variant_ref,
                min(e.alt) AS variant_alt,
                e.rsid AS row_rsid,
                e.gene_symbols AS row_gene_symbols,
                sum(e.samples) AS row_carriers
            FROM {_carriers_table(search.scope)} AS e
            WHERE {where_sql} AND e.xpos IN %(page_xpos)s AND e.key IN %(page_keys)s
            GROUP BY e.xpos, e.key, e.family_guid, e.sample_id, e.projects, e.annotationSetHash, e.rsid,
                     e.gene_symbols, e.imputed
            HAVING row_carriers > 0
        )
        GROUP BY key
        """,
        column_params,
    )
    return {int(row[0]): tuple(row) for row in result or []}


async def _fetch_variant_rows(
    session: AsyncSession,
    search: _Search,
    *,
    sort_expr: str,
    direction: str,
    limit: int,
    seek_having: str | None = None,
    seek_params: dict[str, Any] | None = None,
) -> tuple[list[GlobalVariantRowOut], list[tuple[int, int, int]]]:
    """Run the aggregated variant query and hydrate it into row models.

    Shared by the paginated search and the CSV export so both return identical columns. The
    variants are ranked over the variant carrier summary (:func:`_ranked_variants`), then the
    page's variant columns (:func:`_variant_columns`), annotations and reviews are read for
    its rows alone. ``seek_having`` (with ``seek_params``) keyset-pages forward from a
    cursor; omit it for the first page / full export. Returns ``(rows, row_cursors)`` where
    ``row_cursors[i]`` is the ``(sort_value, xpos, key)`` of ``rows[i]`` for building the
    next cursor.
    """
    scope = search.scope
    ranked = await _ranked_variants(
        search,
        sort_expr=sort_expr,
        direction=direction,
        limit=limit,
        seek_having=seek_having,
        seek_params=seek_params,
    )

    # Per-row keyset cursor (sort_value, xpos, key), parallel to `variants`, so the caller
    # can take the boundary row's cursor after an N+1 probe trim.
    row_cursors = [
        (int(row[_SORT_RAW_COL[sort_expr]]), int(row[_RAW_XPOS_COL]), int(row[_RAW_KEY_COL]))
        for row in ranked
    ]

    columns = await _variant_columns(search, ranked)
    keys = [int(row[0]) for row in ranked]
    variant_ids = [str(columns.get(key, ("", ""))[1]) for key in keys]

    annotation_map = await _fetch_annotation_display(
        scope.assembly_name, {key: (str(columns[key][2]), int(columns[key][3])) for key in keys if key in columns}
    )
    review_map = await _review_display_map(
        session, project_ids=scope.project_ids, variant_ids=variant_ids
    )
    # The classes the class filter asks for, read as the filter reads them; none without one.
    requested_classes = review_class_filter(search.filters.classifications)

    variants: list[GlobalVariantRowOut] = []
    for row in ranked:
        key = int(row[0])
        _key, variant_id, chrom, pos, ref, alt, rsid, row_gene_symbols = columns.get(
            key, (key, "", "", 0, None, None, "", [])
        )
        variant_id = str(variant_id or "")
        annotation = annotation_map.get(key, {})
        review = review_map.get(variant_id, {})

        # Gene symbols come from the rows the page keeps (original case); the
        # annotation_index casefolds them. "-" is an intergenic placeholder we drop.
        gene_symbols = [value for value in (row_gene_symbols or []) if value and value != "-"]
        impacts = annotation.get("impacts", [])
        effects = annotation.get("effects", [])
        # The transcript the row's consequence and HGVS come from: [effect, HGVSc, HGVSp].
        shown = annotation.get("shown", [])
        # The class the row shows: the most severe its reviews show, of those the class filter
        # asks for where one is set, and beside it the text of the review that shows it, as stored.
        shown_classes: list[str] = review.get("classifications", [])
        shown_index = _most_severe_index(
            [
                value if not requested_classes or value.strip().lower() in requested_classes else ""
                for value in shown_classes
            ],
            _classification_rank,
        )
        classification = None if shown_index is None else shown_classes[shown_index].strip()
        classification_text = (
            None if shown_index is None else review["classification_texts"][shown_index]
        )
        most_severe = _most_severe(shown_classes, _classification_rank) or ""
        outranked = _classification_rank(most_severe) > _classification_rank(classification or "")
        impact = _most_severe(impacts, _IMPACT_RANK) or _first_non_empty(impacts)

        variants.append(
            GlobalVariantRowOut(
                key=str(key),
                variant_id=variant_id,
                chr=str(chrom or ""),
                pos=int(pos or 0),
                ref=ref,
                alt=alt,
                rsid=rsid or None,
                type=_classify_type(ref, alt),
                gene=_first_non_empty(gene_symbols)
                or _first_non_empty(annotation.get("gene_ids", [])),
                gene_symbols=gene_symbols,
                impact=impact.upper() if impact else None,
                consequence=_first_non_empty(shown[:1]) or _first_non_empty(effects),
                effects=effects,
                hgvsc=_first_non_empty(shown[1:2]) if shown else _first_non_empty(annotation.get("hgvsc_values", [])),
                hgvsp=_first_non_empty(shown[2:3]) if shown else _first_non_empty(annotation.get("hgvsp_values", [])),
                classification=classification,
                classification_text=classification_text,
                more_severe_classification=most_severe if outranked else None,
                tags=sorted(review.get("tags", set())),
                total_samples=int(row[5] or 0),
                het_samples=int(row[4] or 0),
                hom_samples=int(row[3] or 0),
                total_families=int(row[2] or 0),
                last_seen=review.get("updated_at"),
            )
        )

    # Each row's ClinVar is CoGA's release's (the annotation's is not read): each ALT's value,
    # and the classifications of the ALTs the release holds.
    values = await clinvar_coga_values(
        scope.clinvar_coga, [(v.chr, v.pos, v.ref, v.alt) for v in variants]
    )
    for variant_row, value in zip(variants, values):
        variant_row.clinvar_coga = value
        variant_row.clinvar = (
            "; ".join(dict.fromkeys(c for each in value if (c := clinvar_classification(each)))) or None
        )
    return variants, row_cursors


# Hard cap on rows pulled into a single CSV export, as for the family exports. Generous
# enough for any realistic filtered result set, but bounds memory/response size for an
# unfiltered "download everything" request. A larger result is reported, not cut silently.
_MAX_EXPORT_ROWS = 50_000


@dataclass(slots=True)
class GlobalVariantExport:
    """The rows of a Variant Explorer CSV export, and why, if at all, they are not every
    filtered variant.

    An export is never silently partial, as for the family exports: the route
    names the file and sets the X-CoGA-Export-* headers from this.
    ``truncated_reason`` is ``TRUNCATED_BY_ROW_LIMIT`` when more variants matched than
    ``limit`` (the file holds the first ``limit``), and
    ``TRUNCATED_BY_REVIEW_FILTER_LIMIT`` when the tag / classification filter matched more
    variants than the search takes (a match can be missing however few rows the file has).
    """

    assembly_name: str | None
    rows: list[GlobalVariantRowOut]
    truncated_reason: str | None
    limit: int
    # The families of the scope the carrier summary did not hold as they were: the file may
    # lack their variants or count them as before a change.
    pending_families: int = 0

    @property
    def truncated(self) -> bool:
        return self.truncated_reason is not None


async def export_global_small_variants(
    session: AsyncSession,
    *,
    user: CurrentUser,
    filters: GlobalVariantFilters,
    assembly_id: str | None = None,
    sort: str = _DEFAULT_SORT,
    order: str = "desc",
    limit: int = _MAX_EXPORT_ROWS,
) -> GlobalVariantExport:
    """Fetch up to ``limit`` filtered variants for CSV export, and say whether that is all.

    Applies the same filtering and sorting as the paginated search, without pagination.
    It asks for one row more than ``limit``: when that row comes back, more variants
    matched than the file holds. A capped tag / classification filter makes the export
    truncated too, and that reason wins: it says the file may lack matches anywhere, not
    only past row ``limit``.
    """

    limit = max(1, min(limit, _MAX_EXPORT_ROWS))
    sort_expr = _SORT_EXPR.get(sort, _SORT_EXPR[_DEFAULT_SORT])
    direction = "ASC" if str(order).lower() == "asc" else "DESC"

    scope = await resolve_scope(session, user, assembly_id)
    if scope is None:
        return GlobalVariantExport(assembly_name=None, rows=[], truncated_reason=None, limit=limit)
    pending = len(await _pending_families(session, scope))

    # The panel first, as on the family page and in the search.
    panel_constraints = await _panel_constraints(session, scope, filters)
    if _panel_keeps_nothing(panel_constraints):
        return GlobalVariantExport(
            assembly_name=scope.assembly_name,
            rows=[],
            truncated_reason=None,
            limit=limit,
            pending_families=pending,
        )
    tag_variant_ids, review_filter_capped = await _review_filter_variant_ids(
        session, scope, filters
    )
    review_filter_cut = TRUNCATED_BY_REVIEW_FILTER_LIMIT if review_filter_capped else None
    # Nothing to export when the review filter matched nothing, or when no family of the
    # scope shows a sample.
    shown_members = [] if tag_variant_ids == [] else await _shown_members(session, scope.project_ids)
    if not shown_members:
        return GlobalVariantExport(
            assembly_name=scope.assembly_name,
            rows=[],
            truncated_reason=review_filter_cut,
            limit=limit,
            pending_families=pending,
        )

    search = _Search(
        scope=scope,
        filters=filters,
        tag_variant_ids=tag_variant_ids,
        shown_members=shown_members,
        panel_constraints=panel_constraints,
    )
    variants, _row_cursors = await _fetch_variant_rows(
        session, search, sort_expr=sort_expr, direction=direction, limit=limit + 1
    )
    row_cut = TRUNCATED_BY_ROW_LIMIT if len(variants) > limit else None
    return GlobalVariantExport(
        assembly_name=scope.assembly_name,
        rows=variants[:limit],
        truncated_reason=review_filter_cut or row_cut,
        limit=limit,
        pending_families=pending,
    )

