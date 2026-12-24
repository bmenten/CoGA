"""Wire the monogenic NIPT analysis core to family data: variant lists, diagnostic candidates,
signed-record snapshots, and public facade re-exports."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import Iterable

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from .access_control import CurrentUser
from .clickhouse_family_cfdna import CarrierCallRows, CfdnaRecurrence
from .clickhouse_family_panels import _fetch_gene_regions, _fetch_panel_constraints
from .clickhouse_family_shared import _family_small_variant_data_version
from .clickhouse_family_small_items import ReviewSelection, resolve_review_selection
from .clickhouse_family_small_reads import _fetch_small_variant_rows
from .clickhouse_variant_records import PanelFilterConstraints, Region
from .clickhouse_variant_storage import get_assembly_small_variant_settled_version
from .family_metadata_context import FamilyMetadataContext
from .family_purpose import uncounted_families
from .family_variant_filters import SmallVariantQueryFilters
from .hash_chain import canonical_json
from .kept_computations import KeptComputations, SizeLimit
from .nipt import NIPT_TRIO_UNRESOLVED, NiptTrio
from .nipt_analysis import MATERNAL_ALLELE_VAF_BOUNDARY, FetalFractionEstimate, NiptQualityThresholds
from .nipt_coverage import TargetRegion
from .nipt_coverage_service import (
    _coverage_tracks_over,
    _fetch_labeled_gene_regions,
    _load_coverage_intervals,
    _panel_genes_and_regions,
    _resolve_nipt_target_regions,
    get_family_nipt_coverage,
    get_family_nipt_diagnostic_panel,
    get_family_nipt_gene_targets,
    nipt_coverage_notes,
    nipt_panel_target_regions,
    set_family_nipt_diagnostic_panel,
)
from .nipt_diagnostic_bound import DiagnosticBound
from .nipt_diagnostic_filters import NiptDiagnosticCriteria
from .nipt_kept_list import (
    MAX_KEPT_LISTS,
    MAX_KEPT_LIST_VARIANTS,
    NiptListInputs,
    NiptListKey,
    refuse_kept_list,
)
from .nipt_list_annotation import ListAnnotation
from .nipt_loading import (
    _KEPT_ANALYSES,
    SharedNiptAnalysis,
    _FamilyAnalysis,
    _RecurrenceScope,
    _attach_recurrence,
    _de_novo_view,
    _family_analysis,
    _kept_family_analysis,
    _load_family_inputs,
    _load_family_records,
    _load_listed_artifacts,
    _load_target_rows,
    _recurrence_scope,
    _resolve_family_trio_context,
    _resolve_trio_and_context,
    _serve_variant_outs,
    _triage_de_novo_candidates,
    get_family_nipt_summary,
    get_family_nipt_summary_with_artifacts,
    run_family_nipt_analysis,
)
from .nipt_observations import (
    ARTIFACT_LIST_PROTECTED_FLAG,
    ARTIFACT_PROTECTION_COMMON_AF,
    PATERNAL_CARRIER_PROTECTION_MAX_RECURRENCE,
    PATERNAL_CARRIER_PROTECTION_MAX_VAF,
    NiptCandidateConfidence,
    NiptCounterparts,
    NiptNotClassifiedReason,
    NiptProtection,
    artifact_protection,
    build_nipt_observations,
    clinvar_read,
    derive_father_state,
    family_artifact_ids,
    listed_artifact_protection,
    nipt_counterparts,
    paternal_carrier_protection,
    restored_site_depths,
    triage_annotation,
)
from .gene_names import read_search_genes
from .nipt_query_filters import build_nipt_query_filters
from .nipt_views import (
    _CARRIER_ROW_VIEWS,
    _DE_NOVO_PRIORITY_LABELS,
    _FETAL_WINDOWS,
    _INHERITANCE_VIEWS,
    CLINVAR_PATHOGENIC_FLAG,
    DE_NOVO,
    MATERNAL_INHERITED,
    NO_PLASMA_CALL,
    NOT_IN_DATA,
    ON_ARTIFACT_LIST,
    PATERNAL_INHERITED,
    RECESSIVE_AT_RISK,
    REPEAT_CONTEXT_FLAG,
    NiptArtifactCounts,
    NiptClassifiedVariant,
    NiptCoverageResult,
    NiptDiagnosticCandidate,
    NiptDiagnosticCandidates,
    NiptDiagnosticCandidatesResult,
    NiptFamilyRecord,
    NiptFamilySummary,
    NiptGeneTargets,
    NiptRecessiveGene,
    NiptRecurrence,
    NiptVariantsResult,
    _analyse_family_sites,
    _analysis_key,
    _classify_candidates,
    _de_novo_candidates,
    _family_sites,
    _is_paternal_allele,
    _maternal_view,
    _page_of,
    _pairing_father_state,
    _paternal_view,
    _plasma_carries,
    _recessive_view,
    _summarize_family,
    _technically_retained,
    _trusted_father,
    diagnostic_annotation,
    hidden_as_recurrent,
    nipt_analysis_key,
    indication_target_regions,
    nipt_coverage_source,
    select_diagnostic_candidates,
)
from .panel_use_audit import record_family_panel_use
from .variant_query_common import _parse_interval_regions, _split_gene_terms

__all__ = [
    "ARTIFACT_LIST_PROTECTED_FLAG",
    "ARTIFACT_PROTECTION_COMMON_AF",
    "CLINVAR_PATHOGENIC_FLAG",
    "CfdnaRecurrence",
    "DE_NOVO",
    "MATERNAL_INHERITED",
    "NIPT_TRIO_UNRESOLVED",
    "NIPT_VARIANT_FETCH_LIMIT",
    "NOT_IN_DATA",
    "NO_PLASMA_CALL",
    "ON_ARTIFACT_LIST",
    "PATERNAL_CARRIER_PROTECTION_MAX_RECURRENCE",
    "PATERNAL_CARRIER_PROTECTION_MAX_VAF",
    "PATERNAL_INHERITED",
    "RECESSIVE_AT_RISK",
    "REPEAT_CONTEXT_FLAG",
    "NiptArtifactCounts",
    "NiptCandidateConfidence",
    "NiptClassifiedVariant",
    "NiptCounterparts",
    "NiptCoverageResult",
    "NiptDiagnosticCandidate",
    "NiptDiagnosticCandidates",
    "NiptDiagnosticCandidatesResult",
    "NiptFamilyRecord",
    "NiptFamilySummary",
    "NiptGeneTargets",
    "NiptNotClassifiedReason",
    "NiptProtection",
    "NiptRecessiveGene",
    "NiptRecurrence",
    "NiptVariantsResult",
    "SharedNiptAnalysis",
    "TargetRegion",
    "_KEPT_ANALYSES",
    "_KEPT_LISTS",
    "_analyse_family_sites",
    "_analysis_key",
    "_classify_candidates",
    "_coverage_tracks_over",
    "_de_novo_candidates",
    "_family_sites",
    "_fetch_labeled_gene_regions",
    "_is_paternal_allele",
    "_kept_family_analysis",
    "_load_coverage_intervals",
    "_load_family_inputs",
    "_load_family_records",
    "_load_listed_artifacts",
    "_load_target_rows",
    "_maternal_view",
    "_page_of",
    "_pairing_father_state",
    "_panel_genes_and_regions",
    "_paternal_view",
    "_plasma_carries",
    "_recessive_view",
    "_resolve_family_trio_context",
    "_resolve_nipt_target_regions",
    "_resolve_trio_and_context",
    "_summarize_family",
    "_technically_retained",
    "_trusted_father",
    "artifact_protection",
    "build_nipt_observations",
    "clinvar_read",
    "derive_father_state",
    "diagnostic_annotation",
    "diagnostic_candidates",
    "family_artifact_ids",
    "get_family_nipt_coverage",
    "get_family_nipt_diagnostic_candidates",
    "get_family_nipt_diagnostic_panel",
    "get_family_nipt_gene_targets",
    "get_family_nipt_record",
    "get_family_nipt_summary",
    "get_family_nipt_summary_with_artifacts",
    "get_family_nipt_variants",
    "hidden_as_recurrent",
    "indication_target_regions",
    "listed_artifact_protection",
    "nipt_analysis_key",
    "nipt_counterparts",
    "nipt_coverage_notes",
    "nipt_coverage_source",
    "nipt_panel_target_regions",
    "paternal_carrier_protection",
    "restored_site_depths",
    "run_family_nipt_analysis",
    "select_diagnostic_candidates",
    "set_family_nipt_diagnostic_panel",
    "triage_annotation",
]

# Bounds the in-memory classification for the variant list: the first variants of the
# scope, in genomic order. Clinical use narrows by gene/panel/region, so this is a safety
# cap, not a normal limit; a list cut by it says so (total_is_estimated, count_limit).
NIPT_VARIANT_FETCH_LIMIT = 5000


async def get_family_nipt_variants(
    session: AsyncSession,
    *,
    family_id: str,
    user: CurrentUser,
    project_id: str | None = None,
    query_filters: dict | None = None,
    categories: list[int] | None = None,
    min_confidence: float | None = None,
    inheritance: str | None = None,
    include_not_inherited: bool = False,
    de_novo_priority: str = "low",
    page: int = 1,
    page_size: int | None = 100,
    qc: NiptQualityThresholds | None = None,
    review_tags: list[str] | None = None,
    exclude_review_tags: list[str] | None = None,
    max_unexplained_recurrence: int | None = None,
    panel_search: str = "nipt_variants",
    analysis: str | None = None,
) -> NiptVariantsResult:
    """The family's cfDNA variants in a search, classified, in an inheritance view:

    - ``de_novo``: the triaged de novo candidates in the fetal window, highest score first;
    - ``paternal_dominant``: the father's alleles the fetus inherited (with
      ``include_not_inherited``, also those it did not);
    - ``maternal_dominant``: the mother's alleles the fetus inherited (idem);
    - ``recessive_at_risk``: the genes of ``_recessive_view`` (``recessive_genes``), each with
      its fetal status and its carrier variants; a page holds genes.

    ``categories`` keeps the given maternal/fetal categories (within a view, both apply); in
    the recessive view it keeps the genes with a carrier variant in one of them, the pairing
    reading every carrier variant.
    ``review_tags`` keeps the variants with one of the review tags, and
    ``exclude_review_tags`` leaves out those with one of these, as the small-variant list
    reads them (``resolve_review_selection``); a selected variant the analysis does not
    classify is named in ``not_classified``, with why. With ``review_tags=["report"]`` and
    no other filter, the list holds the variants a sign-out freezes, as it classifies them
    (``get_family_nipt_record``).

    Each listed variant carries its recurrence in the other cfDNA samples of the assay
    (``NiptRecurrence``). ``max_unexplained_recurrence`` leaves out, after the view and the
    categories, the variants that are an unexplained low-VAF call in more of them
    (``hidden_as_recurrent``), as recurrent artefacts; in the recessive view, the genes with no
    other carrier variant. The other families of the ``nipt`` callset that carry an allele are
    the search's own callset recurrence filter (``max_callset_families``, in the SQL of step 2);
    the report's cohort rule (``nipt_diagnostic_filters.is_cohort_common``) is the locked
    criteria's alone, which ``get_family_nipt_diagnostic_candidates`` applies.

    ``page_size`` None gives every classified variant of the search, as the CSV export
    writes them; ``panel_search`` names the search on the family's audit trail when it
    applies a gene panel (``PANEL_SEARCHES``).
    """
    qc = qc or NiptQualityThresholds()
    if max_unexplained_recurrence is not None and max_unexplained_recurrence < 0:
        raise HTTPException(status_code=400, detail="max_unexplained_recurrence must be 0 or more")
    if inheritance and inheritance not in _INHERITANCE_VIEWS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported NIPT inheritance preset: {inheritance}",
        )
    if de_novo_priority not in _DE_NOVO_PRIORITY_LABELS:
        raise HTTPException(status_code=400, detail=f"Unsupported de novo priority: {de_novo_priority}")
    wanted: set[int] = set(categories or [])

    trio, context, assay_key = await _resolve_trio_and_context(
        session, family_id=family_id, user=user, project_id=project_id, analysis=analysis
    )

    # The location filters, as the family search applies them: the interval list, the
    # excluded intervals and the excluded genes. Read before the cohort work, so an
    # unreadable interval fails fast.
    query_filters = query_filters or {}
    genes = await read_search_genes(
        session, gene=query_filters.get("gene"), exclude_gene=query_filters.get("exclude_gene")
    )
    filters = build_nipt_query_filters({**query_filters, "gene": genes.gene, "exclude_gene": genes.exclude_gene})
    include_regions = _parse_interval_regions(filters.intervals)
    exclude_regions = _parse_interval_regions(filters.exclude_intervals, label="Excluded interval")
    exclude_gene_regions = (
        await _fetch_gene_regions(session, gene_query=filters.exclude_gene, assembly_id=context.assembly_id)
        if filters.exclude_gene
        else []
    )
    # The review tags, as the family search selects by them: the ids go into the variant
    # load itself, so a tagged variant is never one the classification limit cut off.
    review = await resolve_review_selection(
        session, context.family_uuid, scope=context.scope, tags=review_tags, exclude_tags=exclude_review_tags
    )

    # Fetal fraction is estimated cohort-wide (the FF/2 category-7 sites are rarely inside
    # the clinical filter): the summary's, and the fetal sex it classifies chrX with in this
    # pregnancy. The filtered subset is classified against them.
    family = await _kept_family_analysis(session, context, trio, assay_key, qc)
    ff_estimate = family.summary.analysis.fetal_fraction
    # The ClinVar filters, their exclusion and the P/LP override read CoGA's release the analysis
    # reads, as on the family page.
    filters.clinvar_coga_release = family.inputs.clinvar_coga.release
    if filters.max_callset_families is not None:
        filters.uncounted_families = await uncounted_families(session)
    if review.matches_nothing:
        return NiptVariantsResult(
            fetal_fraction=ff_estimate, total=0, variants=[], trio=trio, gene_name_notes=genes.notes
        )

    panel_constraints = PanelFilterConstraints()
    if filters.panel_id:
        # On the family's clinical audit trail before it is applied (REQ-CARR-003), by every
        # request, whether its list is kept or not.
        await record_family_panel_use(
            session, context=context, panel_id=filters.panel_id, user=user, search=panel_search
        )
        panel_constraints = await _fetch_panel_constraints(
            session, filters.panel_id, assembly_id=context.assembly_id
        )
    recurrence_scope = await _recurrence_scope(session, context, assay_key, qc)
    search = _ListSearch(
        filters=filters,
        include_regions=include_regions,
        exclude_regions=exclude_regions,
        exclude_gene_regions=exclude_gene_regions,
        review=review,
        panel=panel_constraints,
        wanted=wanted,
        min_confidence=min_confidence,
        inheritance=inheritance,
        include_not_inherited=include_not_inherited,
        de_novo_priority=de_novo_priority,
        max_unexplained_recurrence=max_unexplained_recurrence,
    )
    kept = await _kept_list(context, trio, assay_key, qc, family, search, recurrence_scope)

    # The page: copies of the kept variants, given their annotation, recurrence and payload for
    # this request alone.
    annotation = ListAnnotation(context, annotated=kept.annotated)
    page_genes = [
        replace(gene, variants=[replace(item) for item in gene.variants])
        for gene in _page_of(kept.recessive_genes, page, page_size)
    ]
    listed = [replace(item) for item in _page_of(kept.variants, page, page_size)]
    page_items = [*listed, *(item for gene in page_genes for item in gene.variants)]
    await annotation.items(page_items)
    await _attach_recurrence(page_items, recurrence_scope)
    await _serve_variant_outs(session, context, filters, page_items, family.inputs.clinvar_coga)

    recessive = inheritance == RECESSIVE_AT_RISK
    return NiptVariantsResult(
        fetal_fraction=ff_estimate,
        total=len(kept.recessive_genes) if recessive else len(kept.variants),
        variants=listed,
        trio=trio,
        total_is_estimated=kept.capped,
        count_limit=NIPT_VARIANT_FETCH_LIMIT if kept.capped else None,
        recessive_genes=page_genes,
        gene_total=len(kept.recessive_genes) if recessive else None,
        variant_total=sum(len(gene.variants) for gene in kept.recessive_genes) if recessive else None,
        not_classified=kept.not_classified,
        clinvar_coga_release=family.inputs.clinvar_coga.release,
        gene_name_notes=genes.notes,
    )


@dataclass(slots=True)
class _ListSearch:
    """A NIPT list's search, resolved: its filters and the regions they read, the review
    selection, the gene panel's genes and regions, and what the classification keeps."""

    filters: SmallVariantQueryFilters
    include_regions: list[Region]
    exclude_regions: list[Region]
    exclude_gene_regions: list[Region]
    review: ReviewSelection
    panel: PanelFilterConstraints
    wanted: set[int]
    min_confidence: float | None
    inheritance: str | None
    include_not_inherited: bool
    de_novo_priority: str
    max_unexplained_recurrence: int | None

    def canonical(self) -> str:
        """What names the list besides its analysis (``NiptListKey.search``): the search the
        request sent. The review selection and the panel it resolves to are inputs."""
        return canonical_json(
            {
                "filters": asdict(self.filters),
                "categories": sorted(self.wanted),
                "min_confidence": self.min_confidence,
                "inheritance": self.inheritance,
                "include_not_inherited": self.include_not_inherited,
                "de_novo_priority": self.de_novo_priority,
                "max_unexplained_recurrence": self.max_unexplained_recurrence,
            }
        )


@dataclass(slots=True)
class _ClassifiedList:
    """A NIPT list before its page: the variants of its view (``variants``), or the recessive
    view's genes (``recessive_genes``), in order; whether the search matched more rows than the
    list classifies; the selected variants it does not classify and why; and the variant ids
    whose record holds its annotation."""

    variants: list[NiptClassifiedVariant]
    recessive_genes: list[NiptRecessiveGene]
    capped: bool
    not_classified: dict[str, NiptNotClassifiedReason]
    annotated: frozenset[str]

    @property
    def size(self) -> int:
        """The classified variants it holds: the kept lists' bound (``MAX_KEPT_LIST_VARIANTS``)."""
        return len(self.variants) + sum(len(gene.variants) for gene in self.recessive_genes)


# The lists this worker process keeps (nipt_kept_list).
_KEPT_LISTS: KeptComputations[NiptListKey, NiptListInputs, _ClassifiedList] = KeptComputations(
    MAX_KEPT_LISTS, SizeLimit(lambda kept: kept.size, MAX_KEPT_LIST_VARIANTS)
)


async def _list_data_version(context: FamilyMetadataContext) -> str | None:
    """The small-variant data a NIPT list reads: the family's version, then the assembly's
    settled one, which the other families' rows its recurrence counts read move once a write of
    them ends (nipt_kept_list)."""
    family = await _family_small_variant_data_version(context)
    if not context.assembly_name:
        return family
    return f"{family}|{await get_assembly_small_variant_settled_version(context.assembly_name)}"


async def _kept_list(
    context: FamilyMetadataContext,
    trio: NiptTrio,
    assay_key: str,
    qc: NiptQualityThresholds,
    family: _FamilyAnalysis,
    search: _ListSearch,
    scope: _RecurrenceScope,
) -> _ClassifiedList:
    """The classified list of ``search``, kept by this worker process from equal inputs or
    computed (``_classified_list``); never within a sign-out (``refuse_kept_list``)."""
    refuse_kept_list()
    inputs = NiptListInputs(
        # The data version first: a write of the rows after it moves it.
        data_version=await _list_data_version(context),
        analysis=family.inputs,
        review=search.review,
        panel=search.panel,
        excluded_gene_regions=tuple(search.exclude_gene_regions),
        recurrence_samples=(tuple(scope.carrier_samples), tuple(scope.father_samples), tuple(scope.families)),
    )
    return await _KEPT_LISTS.result(
        NiptListKey(analysis=_analysis_key(context, trio, assay_key, qc), search=search.canonical()),
        inputs,
        lambda: _classified_list(context, trio, qc, family, search, scope),
        lambda: _list_data_version(context),
    )


async def _classified_list(
    context: FamilyMetadataContext,
    trio: NiptTrio,
    qc: NiptQualityThresholds,
    family: _FamilyAnalysis,
    search: _ListSearch,
    scope: _RecurrenceScope,
) -> _ClassifiedList:
    """The search's variants classified against the family's analysis, in its view, less those
    the categories and the recurrence filter leave out: every page of the list."""
    review = search.review
    # The selected variants no list can show, whatever the other filters: the analysis
    # does not classify them. Read as the signed record reads the reported ones.
    not_classified: dict[str, NiptNotClassifiedReason] = {}
    if review.include:
        _selected, not_classified = await _classify_selected(context, review.include - review.exclude, family, trio, qc)
    panel = search.panel
    if search.filters.panel_id and not panel.genes and not panel.regions:
        return _ClassifiedList([], [], False, not_classified, frozenset())

    # One row past the limit tells a cut list from a complete one: a list stopped at the
    # limit with a total that looked exact would have the page and the report read as
    # complete while the rest of the genome was never classified.
    fetch_limit = NIPT_VARIANT_FETCH_LIMIT
    carrier_calls = (
        CarrierCallRows(
            plasma_sample_id=trio.cfdna_sample_id,
            father_sample_id=trio.father_sample_id,
            maternal_vaf=MATERNAL_ALLELE_VAF_BOUNDARY,
        )
        if search.inheritance in _CARRIER_ROW_VIEWS
        else None
    )
    records = await _fetch_small_variant_rows(
        context,
        search.filters,
        panel_constraints=panel,
        include_variant_ids=sorted(review.include) if review.include is not None else None,
        exclude_variant_ids=sorted(review.exclude),
        include_regions=search.include_regions,
        exclude_regions=search.exclude_regions,
        exclude_gene_regions=search.exclude_gene_regions,
        exclude_gene_terms=_split_gene_terms(search.filters.exclude_gene),
        limit=fetch_limit + 1,
        carrier_calls=carrier_calls,
        annotated=False,
    )
    capped = len(records) > fetch_limit
    if capped:
        records = records[:fetch_limit]
    # Read without their annotation: each step that reads a record's annotation annotates it
    # first (nipt_list_annotation).
    annotation = ListAnnotation(context)
    classified = await family.classify(records, trio, qc, min_confidence=search.min_confidence)

    inheritance = search.inheritance
    max_unexplained = search.max_unexplained_recurrence
    genes: list[NiptRecessiveGene] = []
    if inheritance == RECESSIVE_AT_RISK:
        # The pairing reads every carrier variant of the search, as the report and the signed
        # record pair them; the categories and the recurrence filter choose the genes listed,
        # each with every carrier variant of its own. A page holds genes.
        await annotation.items(classified)
        genes = _recessive_view(classified, qc)
        carriers = [item for gene in genes for item in gene.variants]
        shown = {
            item.record.variant_id
            for item in await _shown(carriers, search.wanted, max_unexplained, scope, annotation)
        }
        genes = [gene for gene in genes if any(item.record.variant_id in shown for item in gene.variants)]
        classified = []
    else:
        if inheritance == PATERNAL_INHERITED:
            classified = _paternal_view(classified, qc, include_not_inherited=search.include_not_inherited)
        elif inheritance == MATERNAL_INHERITED:
            classified = _maternal_view(classified, include_not_inherited=search.include_not_inherited)
        elif inheritance == DE_NOVO:
            await annotation.items(_de_novo_candidates(classified))
            classified = await _de_novo_view(
                classified,
                family.summary.analysis.fetal_fraction,
                scope=scope,
                min_priority=search.de_novo_priority,
            )
        classified = await _shown(classified, search.wanted, max_unexplained, scope, annotation)
    return _ClassifiedList(classified, genes, capped, not_classified, annotation.annotated)


async def _shown(
    items: list[NiptClassifiedVariant],
    wanted: set[int],
    max_unexplained_recurrence: int | None,
    scope: _RecurrenceScope,
    annotation: ListAnnotation,
) -> list[NiptClassifiedVariant]:
    """The ``items`` in one of the ``wanted`` categories (every item without), less those the
    recurrence filter leaves out (``hidden_as_recurrent``), whose protection reads their
    annotation."""
    shown = [item for item in items if item.classification.category in wanted] if wanted else items
    if max_unexplained_recurrence is None:
        return shown
    await annotation.items(shown)
    await _attach_recurrence(shown, scope)
    return [item for item in shown if not hidden_as_recurrent(item, max_unexplained_recurrence)]


async def diagnostic_candidates(
    classified: list[NiptClassifiedVariant],
    ff_estimate: FetalFractionEstimate,
    qc: NiptQualityThresholds,
    *,
    scope: _RecurrenceScope,
    criteria: NiptDiagnosticCriteria | None = None,
) -> NiptDiagnosticCandidates:
    """The locked diagnostic candidates among ``classified`` (``nipt_diagnostic_filters``)."""
    await _attach_recurrence(classified, scope)
    triaged = await _triage_de_novo_candidates(list(classified), ff_estimate, scope=scope)
    return select_diagnostic_candidates(classified, triaged, qc, criteria=criteria)


async def _scoped_diagnostic_candidates(
    session: AsyncSession,
    context: FamilyMetadataContext,
    trio: NiptTrio,
    assay_key: str,
    qc: NiptQualityThresholds,
    *,
    family: _FamilyAnalysis,
    panel_id: str | None,
    gene: str | None,
) -> tuple[NiptDiagnosticCandidates, SmallVariantQueryFilters]:
    """The diagnostic candidates of the family's variants in a gene panel and/or gene (every
    variant without either), classified as the variant list classifies them
    (``_FamilyAnalysis.classify``). The NIPT report's list and the signed record's both come
    from here. The rows are read within the criteria's outer bound (``nipt_diagnostic_bound``),
    which leaves out no row the criteria keep, so the first ``NIPT_VARIANT_FETCH_LIMIT`` rows
    read are those of the scope the criteria can keep; ``capped`` when the scope holds more."""
    ff_estimate = family.summary.analysis.fetal_fraction
    criteria = NiptDiagnosticCriteria()
    filters = build_nipt_query_filters({"panel_id": panel_id or None, "gene": gene or None})
    panel_constraints = PanelFilterConstraints()
    if panel_id:
        panel_constraints = await _fetch_panel_constraints(session, panel_id, assembly_id=context.assembly_id)
        if not panel_constraints.genes and not panel_constraints.regions:
            scope = await _recurrence_scope(session, context, assay_key, qc)
            empty = await diagnostic_candidates([], ff_estimate, qc, scope=scope, criteria=criteria)
            return empty, filters
    records = await _fetch_small_variant_rows(
        context,
        filters,
        panel_constraints=panel_constraints,
        diagnostic_bound=DiagnosticBound(criteria, family.inputs.clinvar_coga),
        limit=NIPT_VARIANT_FETCH_LIMIT + 1,
    )
    capped = len(records) > NIPT_VARIANT_FETCH_LIMIT
    records = records[:NIPT_VARIANT_FETCH_LIMIT]
    classified = await family.classify(records, trio, qc)
    scope = await _recurrence_scope(session, context, assay_key, qc)
    candidates = await diagnostic_candidates(classified, ff_estimate, qc, scope=scope, criteria=criteria)
    candidates.capped = capped
    return candidates, filters


async def get_family_nipt_diagnostic_candidates(
    session: AsyncSession,
    *,
    family_id: str,
    user: CurrentUser,
    project_id: str | None = None,
    analysis: str | None = None,
    panel_id: str | None = None,
    gene: str | None = None,
    qc: NiptQualityThresholds | None = None,
) -> NiptDiagnosticCandidatesResult:
    """The locked diagnostic candidates of the NIPT report's scope (REQ-NIPT-020), each
    serialised as the variant list serialises a variant. A panel is recorded on the family's
    clinical audit trail before it is applied, as every search records it."""
    qc = qc or NiptQualityThresholds()
    trio, context, assay_key = await _resolve_trio_and_context(
        session, family_id=family_id, user=user, project_id=project_id, analysis=analysis
    )
    if panel_id:
        await record_family_panel_use(
            session, context=context, panel_id=panel_id, user=user, search="nipt_diagnostic_candidates"
        )
    family = await _kept_family_analysis(session, context, trio, assay_key, qc)
    genes = await read_search_genes(session, gene=gene)
    candidates, filters = await _scoped_diagnostic_candidates(
        session,
        context,
        trio,
        assay_key,
        qc,
        family=family,
        panel_id=panel_id,
        gene=genes.gene,
    )
    await _serve_variant_outs(session, context, filters, candidates.all_items(), family.inputs.clinvar_coga)
    return NiptDiagnosticCandidatesResult(
        candidates=candidates,
        trio=trio,
        fetal_fraction=family.summary.analysis.fetal_fraction,
        gene_name_notes=genes.notes,
    )


async def _classify_selected(
    context: FamilyMetadataContext,
    wanted: set[str],
    family: _FamilyAnalysis,
    trio: NiptTrio,
    qc: NiptQualityThresholds,
) -> tuple[list[NiptClassifiedVariant], dict[str, NiptNotClassifiedReason]]:
    """``wanted`` among the family's variants, with their annotation, each classified as the
    variant list classifies it (no filter, no minimum confidence), and
    why the analysis classifies none of the others (variant id -> reason): not in the family's
    data, removed by the artifact list, or without a plasma call. The signed record's
    reported variants and the variant list's review-tag selection both come from here."""
    read = await _fetch_small_variant_rows(
        context, SmallVariantQueryFilters(page=1, page_size=100), include_variant_ids=sorted(wanted), limit=None
    )
    # By their exact ids: the query reads an id without its surrounding spaces.
    records = [record for record in read if record.variant_id in wanted]
    classified = await family.classify(records, trio, qc)
    found = {record.variant_id for record in records}
    classified_ids = {item.record.variant_id for item in classified}
    unclassified: dict[str, NiptNotClassifiedReason] = {}
    for variant_id in sorted(wanted - classified_ids):
        if variant_id not in found:
            unclassified[variant_id] = NOT_IN_DATA
        elif variant_id in family.removed:
            unclassified[variant_id] = ON_ARTIFACT_LIST
        else:
            unclassified[variant_id] = NO_PLASMA_CALL
    return classified, unclassified


async def get_family_nipt_record(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    trio: NiptTrio,
    assay_key: str,
    variant_ids: Iterable[str],
    qc: NiptQualityThresholds | None = None,
    shared_nipt: SharedNiptAnalysis | None = None,
    diagnostic_panel_id: str | None = None,
) -> NiptFamilyRecord:
    """The family's NIPT analysis as the NIPT page computes it, for the signed record: the
    summary (``get_family_nipt_summary``) and each of ``variant_ids`` classified as the
    NIPT variant list classifies it (``get_family_nipt_variants``), against the one fetal
    fraction, with its de novo triage when it is a candidate in the fetal window, and the
    recessive fetal risk of the genes they make both parents carriers in. One load of the
    family's data serves every part: ``shared_nipt``'s, when the sign-out's Sample QC has
    read it."""
    qc = qc or NiptQualityThresholds()
    family = await _family_analysis(session, context, trio, assay_key, qc, shared_nipt)
    summary = family.summary
    wanted = {str(variant_id) for variant_id in variant_ids if variant_id}
    classified, unclassified = await _classify_selected(context, wanted, family, trio, qc)
    # Each reported variant's recurrence, which the record freezes as the list showed it, in
    # one count that the de novo triage then reads.
    scope = await _recurrence_scope(session, context, assay_key, qc)
    await _attach_recurrence(classified, scope)
    for item in await _triage_de_novo_candidates(classified, summary.analysis.fetal_fraction, scope=scope):
        # A de novo candidate is one in the fetal window (nipt_triage): a maternal
        # allele above it, or a call below it, is none, and the page triages neither.
        if item.de_novo is not None and item.de_novo.window not in _FETAL_WINDOWS:
            item.de_novo = None
    recessive_genes = [gene.risk for gene in _recessive_view(classified, qc)]
    diagnostic, _filters = await _scoped_diagnostic_candidates(
        session,
        context,
        trio,
        assay_key,
        qc,
        family=family,
        panel_id=diagnostic_panel_id,
        gene=None,
    )
    return NiptFamilyRecord(
        summary=summary,
        listed_artifacts=family.inputs.listed,
        removed_artifacts=family.removed,
        protected_artifacts=family.protected,
        variants=classified,
        unclassified=unclassified,
        recessive_genes=recessive_genes,
        plasma_targets=list(family.inputs.plasma_targets),
        diagnostic_candidates=diagnostic,
    )
