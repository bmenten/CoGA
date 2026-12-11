"""The Variant Explorer's gene, transcript and cohort-frequency views.

Each view summarises the variants the variant view keeps under the same filters, from the
same rows: the variant carrier summary (``variant_carrier_summary``) in the user's projects,
filtered by ``variant_explorer_service._carriers_where``. What the owner chose (2026-11-12):

* **Genes**: one row per gene a kept variant's own annotation names (VEP's gene symbol): the
  number of variants, by their most severe impact on the gene, and the carriers *summed over
  those variants* (a sample with two variants in the gene counts twice). A variant counts
  for a gene over the rows whose annotation names that gene, as the variant view with that
  gene filter counts it, so a gene's row is the sum of that view's rows.
* **Transcripts**: one row per transcript a kept variant's annotation names, every
  transcript (MANE and canonical marked, and selectable), with the variants by their most
  severe consequence class on it (loss of function, missense or in-frame, splice region,
  synonymous, other) and the carriers summed over them.
* **Cohort frequency**: the kept variants counted by the class of their carriers in the
  projects in scope (1, 2–5, 6–20, 21–100, more than 100 samples) against the class of their
  own annotation's gnomAD allele frequency (absent, below 0.1 %, 0.1–1 %, 1–5 %, 5 % and
  over). A cell is read back on the variant view by its two filters
  (``min_total_samples``/``max_total_samples`` and ``gnomad_af_class``).

A view joins the summary's rows to their own annotation (key and annotation set) one genomic
window at a time (``variant_explorer_service.ExplorerWindow``), as the variant view reads a
broad filter: each window's query holds that window's variants alone, whatever the cohort's
size, and the windows' rows are summed, a variant lying in one window.

**Kept sums.** The gene and transcript views sum every row before they sort and page, so each
API worker keeps a view's sums for the next page and the next sort (``kept_computations``). A
kept view is named by the view, the assembly and the user's exact set of projects (the scope
first: a user whose projects differ is never served another's sums), and served only from equal
inputs: a digest of what the view reads beside the summary (the filters, the panel's genes and
regions, the review filter's variants and the ClinVar release) and the carrier summary's cohort
fingerprint (``variant_carrier_state.cohort_fingerprint``). That fingerprint moves with every
write of a family's variants (each insert batch too), every attached or detached contribution,
every link of a family to a project and every member or same-individual link taken in or out,
so a view is never served once any of them changed. A worker keeps up to
:data:`MAX_KEPT_VIEWS` views of up to :data:`MAX_KEPT_ROWS` rows (genes or transcripts) in all,
about 250 B each; a view larger than that alone is answered but not kept.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from typing import Any, Awaitable, Callable, NamedTuple, Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.clickhouse import execute_clickhouse
from ..core.postgres import get_postgres_sessionmaker
from ..core.sql import canonical_uuid
from ..schemas import (
    ExplorerFrequencyCellOut,
    ExplorerFrequencyOut,
    ExplorerGenePageOut,
    ExplorerGeneRowOut,
    ExplorerTranscriptPageOut,
    ExplorerTranscriptRowOut,
)
from .access_control import CurrentUser
from .clickhouse_variant_ids import _small_table_name
from .clickhouse_variant_records import PanelFilterConstraints
from .clickhouse_variant_storage import ensure_clickhouse_variant_tables
from .kept_computations import KeptComputations, SizeLimit
from .variant_carrier_state import cohort_fingerprint
from .variant_explorer_service import (
    _VARIANT_COUNTS,
    GNOMAD_AF_CLASS_CONDITIONS,
    ExplorerScope,
    ExplorerWindow,
    GlobalVariantFilters,
    _carriers_table,
    _carriers_where,
    _panel_constraints,
    _panel_keeps_nothing,
    _pending_families,
    _review_filter_variant_ids,
    _ShownMember,
    _shown_members,
    _total_samples_having,
    _windows_at_once,
    explorer_windows,
    resolve_scope,
)
from .variant_ranking_cache import panel_members_digest

# The carrier classes of the cohort-frequency view: (label, fewest, most) samples.
CARRIER_CLASSES: tuple[tuple[str, int, int | None], ...] = (
    ("1", 1, 1),
    ("2-5", 2, 5),
    ("6-20", 6, 20),
    ("21-100", 21, 100),
    (">100", 101, None),
)
# The gnomAD allele-frequency classes, as conditions on ``annotation_index.max_gnomad_af``
# (alias ``ai``), in the view's order: the classes the variant view reads back as its
# ``gnomad_af_class`` filter.
GNOMAD_AF_CLASSES: tuple[tuple[str, str], ...] = tuple(GNOMAD_AF_CLASS_CONDITIONS.items())

# The consequence classes of the transcript view, most severe first, by VEP's terms.
_LOF_TERMS = (
    "transcript_ablation",
    "splice_acceptor_variant",
    "splice_donor_variant",
    "stop_gained",
    "frameshift_variant",
    "stop_lost",
    "start_lost",
)
_MISSENSE_TERMS = ("missense_variant", "inframe_insertion", "inframe_deletion", "protein_altering_variant")
_SPLICE_TERMS = (
    "splice_region_variant",
    "splice_donor_5th_base_variant",
    "splice_donor_region_variant",
    "splice_polypyrimidine_tract_variant",
)
_SYNONYMOUS_TERMS = ("synonymous_variant", "start_retained_variant", "stop_retained_variant")
TRANSCRIPT_SELECTIONS = ("all", "mane", "canonical")

GENE_SORTS = {"variants", "carriers", "gene"}
TRANSCRIPT_SORTS = {"variants", "carriers", "transcript", "gene"}


# A view's query over one window: built over the window's WHERE, its parameters bound in
# ``params``.
_Joined = Callable[[ExplorerScope, ExplorerWindow, dict[str, Any]], str]


@dataclass(slots=True)
class _ViewInputs:
    """What a view reads, as Postgres resolved it: the scope, the cohort's carrier fingerprint
    when they were read (``cohort_version``), the families pending, the filters, the gene
    panel, the review filter's variants and the members the families show. Nothing can be kept
    (a panel without genes or regions, a review filter that matched nothing, no member shown)
    when ``keeps_nothing``."""

    scope: ExplorerScope
    cohort_version: str
    pending: int
    filters: GlobalVariantFilters
    panel_constraints: PanelFilterConstraints | None
    tag_variant_ids: list[str] | None
    shown_members: list[_ShownMember]

    @property
    def keeps_nothing(self) -> bool:
        return _panel_keeps_nothing(self.panel_constraints) or self.tag_variant_ids == [] or not self.shown_members

    async def rows(self, joined: _Joined) -> list[tuple[Any, ...]]:
        """``joined``'s rows over every window of the filters' locus, in the windows' order,
        read a few windows at a time (``_windows_at_once``, as the variant view reads them)."""
        if self.keeps_nothing:
            return []

        async def run(window: ExplorerWindow) -> list[tuple[Any, ...]]:
            window_filters = window.filters(self.filters)
            params: dict[str, Any] = {}
            where = " AND ".join(
                _carriers_where(
                    self.scope,
                    window_filters,
                    params,
                    tag_variant_ids=self.tag_variant_ids,
                    shown_members=self.shown_members,
                    panel_constraints=self.panel_constraints,
                    window=window,
                )
            )
            having = _total_samples_having(window_filters, params)
            query = joined(self.scope, window, params).format(where=where, having=having)
            return list(await execute_clickhouse(query, params) or [])

        results = await _windows_at_once(await explorer_windows(self.scope, self.filters), run)
        return [row for rows in results for row in rows]


async def _view_inputs(
    session: AsyncSession, user: CurrentUser, filters: GlobalVariantFilters, assembly_id: str | None
) -> _ViewInputs | None:
    """What a view reads (:class:`_ViewInputs`); None without a scope."""
    scope = await resolve_scope(session, user, assembly_id)
    if scope is None:
        return None
    # Read before the members and the summary's rows: a change after it moves the fingerprint
    # read again once the view is summed, and the view is then not kept.
    cohort_version = await _cohort_version(scope)
    pending = len(await _pending_families(session, scope))
    panel_constraints = await _panel_constraints(session, scope, filters)
    tag_variant_ids, _capped = await _review_filter_variant_ids(session, scope, filters)
    shown_members = await _shown_members(session, scope.project_ids)
    return _ViewInputs(
        scope=scope,
        cohort_version=cohort_version,
        pending=pending,
        filters=filters,
        panel_constraints=panel_constraints,
        tag_variant_ids=None if tag_variant_ids is None else list(tag_variant_ids),
        shown_members=list(shown_members),
    )


# How many gene and transcript views a worker process keeps, and how many rows in all.
MAX_KEPT_VIEWS = 16
MAX_KEPT_ROWS = 500_000

_KeptTotals = dict[str, tuple[Any, ...]]


@dataclass(frozen=True, slots=True)
class _KeptViewKey:
    """A kept view: which view, of which assembly, over exactly which projects and filters."""

    project_ids: tuple[str, ...]
    assembly_id: str
    view: str
    read_with: str


@dataclass(frozen=True, slots=True)
class _KeptViewInputs:
    """What a kept view was summed from: the cohort's carrier fingerprint (``data_version``)."""

    data_version: str


_KEPT_VIEWS: KeptComputations[_KeptViewKey, _KeptViewInputs, _KeptTotals] = KeptComputations(
    MAX_KEPT_VIEWS, SizeLimit(len, MAX_KEPT_ROWS)
)


def forget_kept_explorer_views() -> None:
    """Forget the views this worker keeps: the next request sums its own."""
    _KEPT_VIEWS.clear()


async def _cohort_version(scope: ExplorerScope) -> str:
    """The carrier summary's cohort fingerprint now, read on a session of its own: the sum that
    reads it again may outlive the request."""
    await ensure_clickhouse_variant_tables(scope.assembly_name)
    async with get_postgres_sessionmaker()() as session:
        fingerprint, rebuild = await cohort_fingerprint(session, scope.assembly_id, scope.assembly_name)
    return json.dumps([*fingerprint, rebuild])


async def _kept_totals(inputs: _ViewInputs, view: str, compute: Callable[[], Awaitable[_KeptTotals]]) -> _KeptTotals:
    """The view's sums (``compute``'s), as kept for the same view of exactly the same projects
    from equal inputs (the module's docstring, "Kept sums")."""
    scope = inputs.scope
    read_with = json.dumps(
        {
            "filters": asdict(inputs.filters),
            "panel": panel_members_digest(inputs.panel_constraints),
            "reviewed": None if inputs.tag_variant_ids is None else sorted(inputs.tag_variant_ids),
            "clinvar": asdict(scope.clinvar_coga),
        },
        sort_keys=True,
        default=str,
    )
    read_digest = hashlib.sha256(read_with.encode()).hexdigest()
    key = _KeptViewKey(
        project_ids=tuple(sorted(scope.project_ids)),
        assembly_id=scope.assembly_id,
        view=view,
        read_with=read_digest,
    )
    kept_inputs = _KeptViewInputs(inputs.cohort_version)
    return await _KEPT_VIEWS.result(key, kept_inputs, compute, lambda: _cohort_version(scope))


def _window_scope(window: ExplorerWindow, params: dict[str, Any], alias: str) -> str:
    """The window, on an annotation table's rows (alias ``alias``): under the names its rows
    are read under, between its bounds."""
    params["window_chromosomes"] = window.chromosomes
    clauses = [f"{alias}.chrom IN %(window_chromosomes)s"]
    if window.start is not None:
        params["window_start"] = window.start
        clauses.append(f"{alias}.pos >= %(window_start)s")
    if window.end is not None:
        params["window_end"] = window.end
        clauses.append(f"{alias}.pos <= %(window_end)s")
    return " AND ".join(clauses)


# The per-variant counts over the kept rows joined to an annotation part, and the variant's
# total (``total_samples > 0``: it has a carrier in those rows).
def _counted(scope: ExplorerScope, part_key: str, part_sql: str, extra: str) -> str:
    return f"""
        SELECT e.key AS key, {part_key}, {extra}, {_VARIANT_COUNTS}
        FROM {_carriers_table(scope)} AS e
        INNER JOIN ({part_sql}) AS part
            ON part.key = e.key AND part.annotationSetHash = e.annotationSetHash
        WHERE {{where}}
        GROUP BY e.key, {part_key.split(' AS ')[0]}
        HAVING total_samples > 0 {{having}}
    """


def _rank_sql(column: str) -> str:
    return (
        f"multiIf(lower({column}) = 'high', 4, lower({column}) = 'moderate', 3, "
        f"lower({column}) = 'low', 2, 1)"
    )


def _consequence_rank_sql() -> str:
    def any_of(terms: Sequence[str]) -> str:
        return "hasAny(a.effects, [" + ", ".join(f"'{term}'" for term in terms) + "])"

    return (
        f"multiIf({any_of(_LOF_TERMS)}, 5, {any_of(_MISSENSE_TERMS)}, 4, {any_of(_SPLICE_TERMS)}, 3, "
        f"{any_of(_SYNONYMOUS_TERMS)}, 2, 1)"
    )


async def _reference_symbols(session: AsyncSession, assembly_id: str, stored: set[str]) -> dict[str, str]:
    """The gene reference's symbol (``genes.hgnc_symbol`` of the assembly) of each gene
    symbol the annotation tables store casefolded; a symbol the reference lacks is shown as
    stored."""
    assembly = canonical_uuid(assembly_id)
    if not stored or assembly is None:
        return {}
    result = await session.execute(
        text(
            """
            SELECT DISTINCT ON (lower(hgnc_symbol)) lower(hgnc_symbol) AS stored, hgnc_symbol
            FROM genes
            WHERE assembly_id = CAST(:assembly_id AS uuid)
              AND lower(hgnc_symbol) = ANY(CAST(:symbols AS text[]))
            ORDER BY lower(hgnc_symbol), hgnc_symbol
            """
        ),
        # One array parameter: asyncpg takes at most 32,767 parameters a statement.
        {"assembly_id": assembly, "symbols": sorted(stored)},
    )
    return {str(row[0]): str(row[1]) for row in result.all()}


def _page(rows: list[Any], offset: int, page_size: int) -> list[Any]:
    offset = max(0, int(offset))
    return rows[offset : offset + max(1, min(int(page_size), 500))]


class _GeneRow(NamedTuple):
    gene: str
    variants: int
    high: int
    moderate: int
    low: int
    modifier: int
    carriers: int
    het: int
    hom: int


class _TranscriptRow(NamedTuple):
    transcript_id: str
    gene: str | None
    mane: bool
    canonical: bool
    variants: int
    lof: int
    missense: int
    splice: int
    synonymous: int
    other: int
    carriers: int


async def explorer_gene_view(
    session: AsyncSession,
    *,
    user: CurrentUser,
    filters: GlobalVariantFilters,
    assembly_id: str | None = None,
    sort: str = "variants",
    order: str = "desc",
    offset: int = 0,
    page_size: int = 100,
) -> ExplorerGenePageOut:
    """One row per gene a kept variant's own annotation names (see the module docstring)."""

    def joined(scope: ExplorerScope, window: ExplorerWindow, params: dict[str, Any]) -> str:
        annotations = _small_table_name(scope.assembly_name, "variants/annotations")
        part = (
            f"SELECT a.key AS key, a.annotationSetHash AS annotationSetHash, a.gene_symbol AS gene, "
            f"max({_rank_sql('a.impact')}) AS impact_rank FROM {annotations} AS a "
            f"WHERE {_window_scope(window, params, 'a')} AND a.gene_symbol != '' "
            "GROUP BY key, annotationSetHash, gene"
        )
        return f"""
            SELECT gene, count(), countIf(impact_rank = 4), countIf(impact_rank = 3),
                   countIf(impact_rank = 2), countIf(impact_rank = 1),
                   sum(total_samples), sum(het_samples), sum(hom_samples)
            FROM ({_counted(scope, 'part.gene AS gene', part, 'max(part.impact_rank) AS impact_rank')})
            GROUP BY gene
        """

    inputs = await _view_inputs(session, user, filters, assembly_id)
    if inputs is None:
        return ExplorerGenePageOut(total=0, assembly_id=assembly_id)

    async def summed() -> dict[str, tuple[Any, ...]]:
        totals: dict[str, list[int]] = {}
        for gene, *counts in await inputs.rows(joined):
            sums = totals.setdefault(str(gene), [0] * len(counts))
            for index, value in enumerate(counts):
                sums[index] += int(value or 0)
        return {gene: tuple(sums) for gene, sums in totals.items()}

    totals = await _kept_totals(inputs, "genes", summed)
    symbols = await _reference_symbols(session, inputs.scope.assembly_id, set(totals))
    rows = [_GeneRow(symbols.get(gene, gene), *counts) for gene, counts in totals.items()]
    sort = sort if sort in GENE_SORTS else "variants"
    reverse = str(order).lower() != "asc"
    if sort == "gene":
        rows.sort(key=lambda row: (row.gene.lower(), row.gene), reverse=reverse)
    else:
        rows.sort(key=lambda row: (row.gene.lower(), row.gene))
        rows.sort(key=lambda row: getattr(row, sort), reverse=reverse)
    return ExplorerGenePageOut(
        total=len(rows),
        assembly_id=inputs.scope.assembly_id,
        assembly_name=inputs.scope.assembly_name,
        pending_families=inputs.pending,
        sort=sort,
        order="desc" if reverse else "asc",
        offset=max(0, int(offset)),
        genes=[ExplorerGeneRowOut(**row._asdict()) for row in _page(rows, offset, page_size)],
    )


async def explorer_transcript_view(
    session: AsyncSession,
    *,
    user: CurrentUser,
    filters: GlobalVariantFilters,
    assembly_id: str | None = None,
    transcripts: str = "all",
    sort: str = "variants",
    order: str = "desc",
    offset: int = 0,
    page_size: int = 100,
) -> ExplorerTranscriptPageOut:
    """One row per transcript a kept variant's own annotation names; ``transcripts`` keeps
    every one, the MANE ones (Select or Plus Clinical) or the canonical ones."""
    selection = transcripts if transcripts in TRANSCRIPT_SELECTIONS else "all"
    chosen = {
        "all": "",
        "mane": " AND (a.mane_select OR a.mane_plus_clinical)",
        "canonical": " AND a.canonical",
    }[selection]

    def joined(scope: ExplorerScope, window: ExplorerWindow, params: dict[str, Any]) -> str:
        annotations = _small_table_name(scope.assembly_name, "variants/annotations")
        part = (
            "SELECT a.key AS key, a.annotationSetHash AS annotationSetHash, a.transcript_id AS transcript, "
            "min(a.gene_symbol) AS gene, max(a.mane_select OR a.mane_plus_clinical) AS mane, "
            f"max(a.canonical) AS canonical, max({_consequence_rank_sql()}) AS consequence_rank "
            f"FROM {annotations} AS a WHERE {_window_scope(window, params, 'a')} AND a.transcript_id != ''"
            f"{chosen} GROUP BY key, annotationSetHash, transcript"
        )
        extra = (
            "min(part.gene) AS gene, max(part.mane) AS mane, max(part.canonical) AS canonical, "
            "max(part.consequence_rank) AS consequence_rank"
        )
        return f"""
            SELECT transcript, min(gene), max(mane), max(canonical), count(),
                   countIf(consequence_rank = 5), countIf(consequence_rank = 4),
                   countIf(consequence_rank = 3), countIf(consequence_rank = 2),
                   countIf(consequence_rank = 1), sum(total_samples)
            FROM ({_counted(scope, 'part.transcript AS transcript', part, extra)})
            GROUP BY transcript
        """

    inputs = await _view_inputs(session, user, filters, assembly_id)
    if inputs is None:
        return ExplorerTranscriptPageOut(total=0, assembly_id=assembly_id, transcripts=selection)

    async def summed() -> dict[str, tuple[Any, ...]]:
        totals: dict[str, dict[str, Any]] = {}
        for transcript, gene, mane, canonical, *counts in await inputs.rows(joined):
            entry = totals.setdefault(
                str(transcript),
                {"gene": str(gene or ""), "mane": False, "canonical": False, "counts": [0] * len(counts)},
            )
            entry["gene"] = min(entry["gene"], str(gene or "")) or entry["gene"] or str(gene or "")
            entry["mane"] = entry["mane"] or bool(mane)
            entry["canonical"] = entry["canonical"] or bool(canonical)
            for index, value in enumerate(counts):
                entry["counts"][index] += int(value or 0)
        return {
            transcript: (entry["gene"], entry["mane"], entry["canonical"], *entry["counts"])
            for transcript, entry in totals.items()
        }

    totals = await _kept_totals(inputs, f"transcripts:{selection}", summed)
    symbols = await _reference_symbols(session, inputs.scope.assembly_id, {gene for gene, *_ in totals.values() if gene})
    rows = [
        _TranscriptRow(transcript, symbols.get(gene, gene) or None, *flags_and_counts)
        for transcript, (gene, *flags_and_counts) in totals.items()
    ]
    sort = sort if sort in TRANSCRIPT_SORTS else "variants"
    reverse = str(order).lower() != "asc"
    rows.sort(key=lambda row: row.transcript_id)
    if sort == "transcript":
        rows.sort(key=lambda row: row.transcript_id, reverse=reverse)
    elif sort == "gene":
        rows.sort(key=lambda row: ((row.gene or "").lower(), row.gene or ""), reverse=reverse)
    else:
        rows.sort(key=lambda row: getattr(row, sort), reverse=reverse)
    return ExplorerTranscriptPageOut(
        total=len(rows),
        assembly_id=inputs.scope.assembly_id,
        assembly_name=inputs.scope.assembly_name,
        pending_families=inputs.pending,
        transcripts=selection,
        sort=sort,
        order="desc" if reverse else "asc",
        offset=max(0, int(offset)),
        rows=[ExplorerTranscriptRowOut(**row._asdict()) for row in _page(rows, offset, page_size)],
    )


def _carrier_class_sql() -> str:
    parts = []
    for index, (_label, fewest, most) in enumerate(CARRIER_CLASSES):
        condition = f"total_samples >= {fewest}" + (f" AND total_samples <= {most}" if most is not None else "")
        parts.append(f"{condition}, {index}")
    return "multiIf(" + ", ".join(parts) + ", -1)"


async def explorer_frequency_view(
    session: AsyncSession,
    *,
    user: CurrentUser,
    filters: GlobalVariantFilters,
    assembly_id: str | None = None,
) -> ExplorerFrequencyOut:
    """The kept variants by carrier class and gnomAD frequency class (see the module
    docstring): every cell, zeros included."""

    def joined(scope: ExplorerScope, window: ExplorerWindow, params: dict[str, Any]) -> str:
        annotation_index = _small_table_name(scope.assembly_name, "variants/annotation_index")
        af_class = "multiIf(" + ", ".join(
            f"{condition}, {index}" for index, (_label, condition) in enumerate(GNOMAD_AF_CLASSES)
        ) + ", -1)"
        part = (
            f"SELECT ai.key AS key, ai.annotationSetHash AS annotationSetHash, min({af_class}) AS af_class "
            f"FROM {annotation_index} AS ai WHERE {_window_scope(window, params, 'ai')} "
            "GROUP BY key, annotationSetHash"
        )
        return f"""
            SELECT {_carrier_class_sql()} AS carrier_class, af_class, count()
            FROM ({_counted(scope, 'part.af_class AS af_class', part, 'count() AS joined_rows')})
            GROUP BY carrier_class, af_class
        """

    inputs = await _view_inputs(session, user, filters, assembly_id)
    counts: dict[tuple[int, int], int] = {}
    if inputs is not None:
        for carrier_class, af_class, variants in await inputs.rows(joined):
            cell = (int(carrier_class), int(af_class))
            counts[cell] = counts.get(cell, 0) + int(variants or 0)
    return ExplorerFrequencyOut(
        assembly_id=inputs.scope.assembly_id if inputs else assembly_id,
        assembly_name=inputs.scope.assembly_name if inputs else None,
        pending_families=inputs.pending if inputs else 0,
        carrier_classes=[label for label, _fewest, _most in CARRIER_CLASSES],
        gnomad_af_classes=[label for label, _condition in GNOMAD_AF_CLASSES],
        cells=[
            ExplorerFrequencyCellOut(
                carrier_class=carrier_label,
                carrier_min=fewest,
                carrier_max=most,
                gnomad_af_class=af_label,
                variants=counts.get((carrier_index, af_index), 0),
            )
            for carrier_index, (carrier_label, fewest, most) in enumerate(CARRIER_CLASSES)
            for af_index, (af_label, _condition) in enumerate(GNOMAD_AF_CLASSES)
        ],
    )
