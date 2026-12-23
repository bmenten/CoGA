"""The prioritized small-variant page and the ranking warm-up."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from functools import partial
from typing import Any, Sequence
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import SmallVariantSummaryOut, VariantPage
from .family_metadata_context import FamilyMetadataContext
from .family_purpose import uncounted_families
from .family_variant_filters import SmallVariantQueryFilters
from .sv_second_hit_partners import SecondHitReading, read_patient_second_hits, resolve_sv_hit_genes
from .variant_ranking_cache import (
    canonical_filters,
    compute_ranking_hashes,
    get_cached_ranking,
    one_ranking_warm_at_a_time,
    store_ranking,
)
from .variant_prioritization import RANK_BY_COMBINED_SCORE, RankBy
from .clickhouse_variant_records import PanelFilterConstraints, Region
from .clinvar_coga import clinvar_coga_read
from .clickhouse_variant_queries import (
    _segregation_modes_by_variant,
    _small_search_keeps_by_pairing,
)
from .small_variant_gene_keys import _gene_match_keys
from .variant_query_common import _SMALL_COUNT_LIMIT
from .clickhouse_family_panels import _panel_members
from .clickhouse_family_phenotype import _affected_present_hpo, _PRIORITIZE_CANDIDATE_LIMIT
from .clickhouse_family_ranking import (
    _prioritized_items_page,
    _rank_small_variants,
    _ranked_small_variant_data_version,
    _serve_ranking_from_cache,
    _serve_subpanel_from_superset,
)
from .clickhouse_family_small_items import (
    _item_key,
    _item_members,
    _item_records,
    _ranked_search_items,
    _resolve_small_variant_scope,
    _SmallVariantScope,
)
from .clickhouse_family_small_reads import (
    _count_small_variant_rows_bounded,
    _fetch_small_variant_rows,
)

logger = logging.getLogger(__name__)


async def _prioritized_small_variants_page(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    page: int,
    page_size: int,
    panel_constraints: PanelFilterConstraints,
    review_variant_ids: set[str] | None,
    excluded_review_variant_ids: set[str],
    include_review_filter_active: bool,
    include_regions: list[Region],
    exclude_regions: Sequence[Region],
    exclude_gene_regions: Sequence[Region],
    exclude_gene_terms: Sequence[str],
    small_variant_summary: SmallVariantSummaryOut | None,
    second_hits: SecondHitReading,
    rank_by: RankBy = RANK_BY_COMBINED_SCORE,
) -> VariantPage:
    """The search ranked by phenotype priority: the variants and compound-het pairs the
    same search keeps unranked, ordered by the ranking.

    *Phenotype prioritization* changes the order of a search, never what it keeps. The
    ranking is computed and cached in the combined-score order; ``rank_by`` orders the page
    by the combined or the variant score (``_priorities_in_order``), from the same ranking.
    The variants are fetched with the search's filters, as the unranked search fetches them:
    the SQL is the one definition of the filters, applied nowhere again (the roadmap's *One
    filter definition*). A search that keeps a variant for what else it
    finds (``_small_search_keeps_by_pairing``) then applies the rules the unranked search
    applies (``_small_variants_candidate_page``): the couple's gene rule of expanded carrier
    screening (``_filter_expanded_carrier_screening``), and the inheritance mode's pairs and
    single variants (``_inheritance_result_items``), so a compound-het, recessive or
    carrier-screening search lists only what it keeps, not every candidate the SQL prefilter
    lets through. Only the variants kept are ranked, with the segregation modes
    they have among themselves, and a pair is listed as a group of its two variants, placed
    at its better-ranked one, and a carrier screen's gene as a group of its variants, placed
    at its best-ranked one (``_prioritized_items_page``).

    Such a search reads one window of candidates, ``_PRIORITIZE_CANDIDATE_LIMIT`` (the
    largest the unranked search reads). When it overflows, the page flags the ranking
    truncated and the candidates capped, and counts what it found within the window, a
    lower bound.
    """
    # The gene filter keeps the variants annotated with the gene, as the unranked search
    # keeps them: it adds none of the gene's loci to the regions. Kept to the loci the gene
    # reference gives, it would lose a variant VEP assigns to the gene outside them, an
    # upstream or downstream one.
    scope = _SmallVariantScope(
        panel_constraints=panel_constraints,
        review_variant_ids=review_variant_ids,
        excluded_review_variant_ids=excluded_review_variant_ids,
        include_review_filter_active=include_review_filter_active,
        include_regions=list(include_regions),
        exclude_regions=list(exclude_regions),
        exclude_gene_regions=list(exclude_gene_regions),
        exclude_gene_terms=list(exclude_gene_terms),
    )
    pairing = _small_search_keeps_by_pairing(filters)

    # The phenotype-prioritised ranking is expensive (~10s); serve a cached ranking
    # when its inputs are unchanged — filters, HPO, pedigree, panel, reference releases and
    # the variant data it reads (the storage-level data version: the family's, and with the
    # callset recurrence filter the cohort's settled one) — and the genes
    # and regions this query applies, read here from the panel and the gene reference, and the
    # SVs that count as a second hit, which the pairs and the segregation read. The
    # filters include the inheritance mode and expanded carrier screening, and the pedigree
    # the couple and each member's sex: every input of what the search keeps.
    patient_terms, term_labels = await _affected_present_hpo(session, context)
    variant_data_version = await _ranked_small_variant_data_version(context, filters)
    panel_members = _panel_members(panel_constraints) if filters.panel_id else None
    inputs_hash, base_hash = await compute_ranking_hashes(
        session,
        context=context,
        filters=filters,
        patient_terms=patient_terms,
        variant_data_version=variant_data_version,
        review_variant_ids=review_variant_ids if include_review_filter_active else None,
        excluded_review_variant_ids=excluded_review_variant_ids,
        include_review_filter_active=include_review_filter_active,
        panel_members=panel_members,
        include_regions=scope.include_regions,
        exclude_regions=scope.exclude_regions,
        exclude_gene_regions=scope.exclude_gene_regions,
        exclude_gene_terms=scope.exclude_gene_terms,
        second_hits=second_hits,
    )
    provenance = {
        "hpo_count": len(patient_terms),
        "panel_id": filters.panel_id,
        # What the panel held when this ranking was computed: it serves another panel only
        # while its panel still holds exactly this (_serve_subpanel_from_superset).
        "panel_members": panel_members,
        "filters": canonical_filters(filters),
        # The analysis it ranked, of a family with several: the warm replays it for that one.
        "analysis": context.scope.analysis,
    }
    cached = await get_cached_ranking(
        session, family_uuid=context.family_uuid, inputs_hash=inputs_hash
    )
    # The cached ranking of this search (the same inputs) serves its page from the cached order
    # and results alone, the page's variants fetched by id: its candidates are not read again.
    if cached is not None:
        served = await _serve_ranking_from_cache(
            session,
            context=context,
            filters=filters,
            cached=cached,
            page=page,
            page_size=page_size,
            rank_by=rank_by,
            pairing=pairing,
            small_variant_summary=small_variant_summary,
            second_hits=second_hits,
        )
        if served is not None:
            return served

    records = await _fetch_small_variant_rows(
        context,
        filters,
        # Fetch one extra to detect overflow without dropping a genuine candidate when
        # the set is exactly at the limit.
        limit=_PRIORITIZE_CANDIDATE_LIMIT + 1,
        # The modes each variant fits, which its segregation scores and a search that pairs
        # keeps (_segregation_modes_by_variant, _small_inheritance_items).
        segregation_flags=True,
        **scope.row_filters(),
    )
    capped = len(records) > _PRIORITIZE_CANDIDATE_LIMIT
    if capped:
        records = records[:_PRIORITIZE_CANDIDATE_LIMIT]

    items = _ranked_search_items(context, filters, records, second_hits)
    ranked_records = _item_records(items)
    # Compound-het pairs count within the variants the search keeps only: a pair whose
    # partner the filters leave out is no pair here.
    modes_by_variant = _segregation_modes_by_variant(ranked_records, context=context, second_hits=second_hits)

    # No exact hit, or one whose page could not be rebuilt: a narrower panel can be served
    # from a broader cached ranking with the same panel-agnostic inputs, when that ranking
    # holds every variant kept here and ranks them as this computation would
    # (_serve_subpanel_from_superset). Fetching them first is what shows it, and the phenotype
    # scoring after this is the costly part. A window that overflowed ranks a truncated set,
    # which no complete ranking reproduces.
    if not capped:
        served = await _serve_subpanel_from_superset(
            session,
            context=context,
            filters=filters,
            base_hash=base_hash,
            panel_constraints=panel_constraints,
            records=ranked_records,
            segregation_modes=modes_by_variant,
            items=items,
            pairing=pairing,
            page=page,
            page_size=page_size,
            rank_by=rank_by,
            small_variant_summary=small_variant_summary,
            second_hits=second_hits,
        )
        if served is not None:
            return served

    if not items:
        await store_ranking(
            session,
            family_uuid=context.family_uuid,
            inputs_hash=inputs_hash,
            variant_data_version=variant_data_version,
            base_hash=base_hash,
            panel_id=filters.panel_id,
            total=0,
            total_is_estimated=capped,
            ranking_truncated=capped,
            ranking=[],
            provenance=provenance,
        )
        # Nothing in the window survived the filters, but when the window overflowed a
        # match may lie beyond it: the empty ranking is as incomplete as a full one.
        return VariantPage(
            total=0,
            total_is_estimated=capped,
            variant_total=0,
            gene_total=0,
            count_limit=_SMALL_COUNT_LIMIT - 1,
            ranking_truncated=capped,
            candidates_capped=capped and pairing,
            candidate_limit=_PRIORITIZE_CANDIDATE_LIMIT if capped else None,
            variants=[],
            small_variant_summary=small_variant_summary,
        )

    priorities = await _rank_small_variants(
        session,
        context=context,
        records=ranked_records,
        segregation_modes=modes_by_variant,
        patient_terms=patient_terms,
        term_labels=term_labels,
        clinvar_coga_release=filters.clinvar_coga_release,
    )

    # When the candidate set overflowed the ranking window, the ranking only covers the
    # window — report the true filtered count (not the window size) and flag the
    # truncation so the UI can prompt the user to narrow filters. No SQL count counts a
    # search that pairs (it would count the candidates before pairing): its count is what
    # it found within the window.
    if capped and not pairing:
        true_total, _true_estimated = await _count_small_variant_rows_bounded(
            context, filters, **scope.row_filters()
        )
        total = max(true_total, len(items))
        total_is_estimated = True
    else:
        total = len(items)
        total_is_estimated = capped or total >= _SMALL_COUNT_LIMIT

    # Cache the full ranked order (variant id + score breakdown, what its gene is matched by,
    # which the gene count of a page served from the cache reads, and the results it is
    # listed in, by which that page is placed and paged) so the next open of an unchanged
    # view is served without re-scoring or reading the candidates again. The page records +
    # review state are re-fetched fresh on a cache hit (_serve_ranking_from_cache).
    gene_keys = {record.variant_id: _gene_match_keys(record) for record in ranked_records}
    item_keys: dict[str, list[str]] = {}
    for item in items:
        for record in _item_members(item):
            item_keys.setdefault(record.variant_id, []).append(_item_key(item))
    await store_ranking(
        session,
        family_uuid=context.family_uuid,
        inputs_hash=inputs_hash,
        variant_data_version=variant_data_version,
        base_hash=base_hash,
        panel_id=filters.panel_id,
        total=min(total, _SMALL_COUNT_LIMIT),
        total_is_estimated=total_is_estimated,
        ranking_truncated=capped,
        ranking=[
            {
                "variant_id": variant_id,
                "priority": priority.model_dump(mode="json"),
                "gene_keys": [list(key) for key in gene_keys[variant_id]],
                "items": item_keys[variant_id],
            }
            for variant_id, priority in priorities.items()
        ],
        provenance=provenance,
    )

    return await _prioritized_items_page(
        session,
        context=context,
        filters=filters,
        items=items,
        priorities=priorities,
        page=page,
        page_size=page_size,
        rank_by=rank_by,
        total=total,
        total_is_estimated=total_is_estimated,
        capped=capped,
        pairing=pairing,
        ranking_cached=False,
        ranking_computed_at=datetime.now(timezone.utc),
        small_variant_summary=small_variant_summary,
        second_hits=second_hits,
    )


async def precompute_family_ranking_safe(
    family_identifier: str, user: Any, *, project_id: str | None = None
) -> None:
    """Best-effort background warm of the prioritised-ranking cache after an HPO or
    pedigree edit.

    Replays the family's most recent prioritised query with the now-current inputs, so
    the next open of that view is served from cache instead of recomputing (~10s). Opens
    its own session (the triggering request is long gone); logs and swallows every error.
    Does nothing until a family has opened the prioritised view at least once (there is no
    query to replay yet), so it never guesses filters. One warm of a family runs at a time,
    with one more waiting to run (``one_ranking_warm_at_a_time``): ten quick edits compute at
    most two rankings, each on the inputs as they are when it starts.
    """
    from ..core.postgres import get_postgres_engine, get_postgres_sessionmaker
    from .family_metadata_context import build_family_metadata_context

    # The log names the family by its UUID once it is known, never by the ID the request
    # gave.
    family_uuid: str | None = None
    try:
        get_postgres_engine()
        async with get_postgres_sessionmaker()() as session:
            family_uuid = (
                await build_family_metadata_context(
                    session, family_identifier=family_identifier, user=user, project_id=project_id
                )
            ).family_uuid
        await one_ranking_warm_at_a_time(
            family_uuid, partial(_warm_family_ranking, family_identifier, user, project_id=project_id)
        )
    except Exception:  # pragma: no cover - background best-effort
        logger.exception(
            "Background ranking-cache warm failed for family %s", family_uuid or "(not found)"
        )


async def _warm_family_ranking(family_identifier: str, user: Any, *, project_id: str | None) -> None:
    """Replay the family's most recent prioritised query on its inputs as they are now: the
    warm of :func:`precompute_family_ranking_safe`, in its turn."""
    from ..core.postgres import get_postgres_sessionmaker
    from .family_metadata_context import build_family_metadata_context

    async with get_postgres_sessionmaker()() as session:
        context = await build_family_metadata_context(
            session, family_identifier=family_identifier, user=user, project_id=project_id
        )
        family_uuid = context.family_uuid
        row = (
            await session.execute(
                text(
                    """
                    SELECT provenance
                    FROM family_variant_ranking_cache
                    WHERE family_id = CAST(:family_uuid AS uuid)
                    ORDER BY computed_at DESC
                    LIMIT 1
                    """
                ),
                {"family_uuid": context.family_uuid},
            )
        ).mappings().first()
        provenance = dict(row)["provenance"] if row else None
        stored_filters = provenance.get("filters") if isinstance(provenance, dict) else None
        if not stored_filters:
            return  # nothing to replay yet — leave the first open as a (lazy) miss
        # Replayed for the analysis it ranked (of a family with several analyses with small
        # variants, analysis_scope.py).
        ranked_analysis = provenance.get("analysis") if isinstance(provenance, dict) else None
        if ranked_analysis is not None:
            context = await build_family_metadata_context(
                session,
                family_identifier=family_identifier,
                user=user,
                project_id=project_id,
                analysis=str(ranked_analysis),
            )

        filters = SmallVariantQueryFilters(**{**stored_filters, "page": 1, "page_size": 100})
        # Prepared as a live request prepares it, so the ranking goes under the key the
        # next live request of that view reads. The family's SVs are read again, and the SV hit
        # genes resolved from them, not replayed from the stored filters: a live request does
        # so, and its key reads them. The scope comes from the filters' intervals, excluded
        # intervals and excluded genes: without them the warm would compute a ranking no live
        # request matches, in one of the family's few cache rows.
        second_hits = await read_patient_second_hits(session, context, genes=None)
        resolve_sv_hit_genes(filters, second_hits)
        # So is CoGA's ClinVar release, which the override and the ClinVar (CoGA) filter
        # read: the current one, as a live request reads it.
        filters.clinvar_coga_release = (await clinvar_coga_read(session, context.assembly_name)).release
        # And the families the callset recurrence filter leaves out of its count.
        if filters.max_callset_families is not None:
            filters.uncounted_families = await uncounted_families(session)
        # The no-review default view: the high-value cached case.
        scope = await _resolve_small_variant_scope(
            session,
            context,
            filters,
            review_classifications=None,
            review_tags=None,
            exclude_review_tags=None,
            has_notes=False,
        )
        if scope is None:
            return  # a query that matches nothing ranks nothing
        # Computing it stores the ranking under the now-current inputs hash.
        await _prioritized_small_variants_page(
            session,
            context=context,
            filters=filters,
            page=1,
            page_size=100,
            panel_constraints=scope.panel_constraints,
            review_variant_ids=scope.review_variant_ids,
            excluded_review_variant_ids=scope.excluded_review_variant_ids,
            include_review_filter_active=scope.include_review_filter_active,
            include_regions=scope.include_regions,
            exclude_regions=scope.exclude_regions,
            exclude_gene_regions=scope.exclude_gene_regions,
            exclude_gene_terms=scope.exclude_gene_terms,
            small_variant_summary=None,
            second_hits=second_hits,
        )
        logger.info("Warmed prioritised-ranking cache for family %s", family_uuid)
