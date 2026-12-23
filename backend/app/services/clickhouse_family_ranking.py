"""Ranking of small variants: cached serving, sub-panel reuse and the live ranking."""

from __future__ import annotations

from datetime import date, datetime
import logging
from typing import Any, Mapping, Sequence
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import describe_error
from ..schemas import PhenotypeTermRefOut, SmallVariantSummaryOut, VariantPage, VariantPriorityOut
from .family_metadata_context import FamilyMetadataContext
from .family_variant_filters import SmallVariantQueryFilters
from .gene_penetrance import gene_penetrance_of
from .monarch_phenotype_score import score_genes_for_hpo
from .sv_second_hit_partners import SecondHitReading
from .variant_ranking_cache import find_superset_candidates, get_cached_ranking
from .variant_prioritization import (
    RANK_BY_COMBINED_SCORE,
    RankBy,
    priority_order_key,
    score_variant,
)
from .clickhouse_variant_records import PanelFilterConstraints, SmallVariantRecord
from .clinvar_coga import (
    ClinvarCogaRead,
    clinvar_classification,
    clinvar_coga_of,
    clinvar_coga_values,
)
from .small_variant_gene_keys import _gene_count, _gene_match_keys
from .variant_query_common import _SMALL_COUNT_LIMIT
from .variant_record_builders import _small_variant_out
from .clickhouse_variant_storage import get_assembly_small_variant_settled_version
from .clickhouse_family_annotations import _fetch_gene_constraint_metric_map
from .clickhouse_family_panels import _fetch_panel_constraints, _panel_members
from .clickhouse_family_phenotype import _PRIORITIZE_CANDIDATE_LIMIT
from .clickhouse_family_shared import _family_small_variant_data_version
from .clickhouse_family_small_items import (
    _item_key,
    _item_members,
    _item_placement,
    _item_records,
    _ranked_search_items,
    _small_item_outs,
    _SmallResultItem,
)
from .clickhouse_family_small_reads import _fetch_small_variant_rows

logger = logging.getLogger(__name__)


async def _serve_ranking_from_cache(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    cached: dict[str, Any],
    page: int,
    page_size: int,
    rank_by: RankBy,
    pairing: bool,
    small_variant_summary: SmallVariantSummaryOut | None,
    second_hits: SecondHitReading,
) -> VariantPage | None:
    """Rebuild a prioritised page from a cached ranking, without reading the search's
    candidates again.

    The cache holds the ranked variants (id, score breakdown and what its gene is matched
    by), best combined score first, which are put in the order ``rank_by`` asks for
    (``_cached_ranking_in_order``), and for each the results it is listed in
    (``_item_key``): itself, or the compound-het or carrier genes it is in. The results are
    placed and paged as a computed page places them (``_item_placement``). The page's
    variant records and review state are fetched fresh, by id, so annotations and review
    status are never served stale, and its results are listed again from them
    (``_ranked_search_items``): a pair or a couple's gene is found from its own variants and
    the SVs the search read (``second_hits``), whatever else the search kept. Each record
    names the transcript the search's ``filters`` held on as a computed page does. Returns
    None when a result does not come out with the variants the cache recorded, or on any
    other reconstruction problem, so the caller falls back to a live compute.
    """
    ranking = _cached_ranking_in_order(cached.get("ranking") or [], rank_by)
    if ranking is None:
        return None
    priorities: dict[str, VariantPriorityOut] = {}
    members: dict[str, list[str]] = {}
    try:
        for entry in ranking:
            variant_id = str(entry["variant_id"])
            priorities[variant_id] = VariantPriorityOut.model_validate(entry["priority"])
            for key in entry["items"]:
                members.setdefault(str(key), []).append(variant_id)
    except (KeyError, TypeError, ValidationError):
        return None
    total = int(cached.get("total") or 0)
    total_is_estimated = bool(cached.get("total_is_estimated"))
    ranking_truncated = bool(cached.get("ranking_truncated"))
    reported_total = min(total, _SMALL_COUNT_LIMIT)
    unfiltered_total = small_variant_summary.total_variants if small_variant_summary else None

    position = {variant_id: index for index, variant_id in enumerate(priorities)}
    placed = sorted(members, key=lambda key: _item_placement(key, members[key], position))
    skip = max(page - 1, 0) * page_size if page_size else 0
    page_keys = placed[skip : skip + page_size] if page_size else placed[skip:]
    page_ids = list(dict.fromkeys(variant_id for key in page_keys for variant_id in members[key]))

    records: list[SmallVariantRecord] = []
    if page_ids:
        # By id, in the search's own callset: an imputed callset's call of a variant shares
        # its key with another callset's call of it, and a fetch with no callset reads the
        # others only. Without it, a search of an imputed callset served from the cache would
        # lose its variants and show another callset's genotypes.
        fetch_filters = SmallVariantQueryFilters(
            page=1, page_size=len(page_ids) + 5, source=filters.source
        )
        records = await _fetch_small_variant_rows(
            context,
            fetch_filters,
            include_variant_ids=page_ids,
            limit=len(page_ids) + 5,
            # The modes a search that pairs keeps a single variant by: the recessive search's
            # homozygous and X-linked variants.
            segregation_flags=pairing,
        )
    listed = {_item_key(item): item for item in _ranked_search_items(context, filters, records, second_hits)}
    page_items: list[_SmallResultItem] = []
    for key in page_keys:
        item = listed.get(key)
        if item is None or {record.variant_id for record in _item_members(item)} != set(members[key]):
            return None
        page_items.append(item)
    variants, groups, sv_second_hit_unavailable = await _small_item_outs(
        session,
        context=context,
        filters=filters,
        items=page_items,
        second_hits=second_hits,
        priorities=priorities,
    )

    return VariantPage(
        total=reported_total,
        total_is_estimated=total_is_estimated,
        # A search that pairs counts the variants of what it lists, the ranking's; one that
        # keeps each variant for its own record lists variants: its results are its variants.
        variant_total=len(priorities) if pairing else reported_total,
        # Their genes, as the ranking recorded what each is matched by.
        gene_total=_gene_count(
            tuple((str(kind), str(value)) for kind, value in entry["gene_keys"]) for entry in ranking
        ),
        unfiltered_total=unfiltered_total,
        unfiltered_total_is_estimated=False,
        count_limit=_SMALL_COUNT_LIMIT - 1,
        ranking_truncated=ranking_truncated,
        candidates_capped=ranking_truncated and pairing,
        candidate_limit=_PRIORITIZE_CANDIDATE_LIMIT if ranking_truncated else None,
        ranking_cached=True,
        ranking_computed_at=cached.get("computed_at"),
        variants=variants,
        variant_groups=groups,
        small_variant_summary=small_variant_summary,
        sv_second_hit_unavailable=sv_second_hit_unavailable,
    )


def _cached_ranking_in_order(ranking: Any, rank_by: RankBy) -> list[Any] | None:
    """A cached ranking, stored best combined score first, in the order ``rank_by`` ranks
    it, each entry's rank its place in that order (as ``_priorities_in_order`` orders a
    computed one). None when it is no list or an entry's scores cannot be read, so the
    caller computes the ranking afresh."""
    if not isinstance(ranking, list):
        return None
    if rank_by == RANK_BY_COMBINED_SCORE:
        return ranking
    keyed: list[tuple[tuple[float, float], str, dict[str, Any], dict[str, Any]]] = []
    for entry in ranking:
        priority = entry.get("priority") if isinstance(entry, dict) else None
        if not isinstance(priority, dict):
            return None
        try:
            key = priority_order_key(
                combined_score=float(priority["combined_score"]),
                variant_score=float(priority["variant_score"]),
                rank_by=rank_by,
            )
        except (KeyError, TypeError, ValueError):
            return None
        keyed.append((key, str(entry.get("variant_id")), entry, priority))
    keyed.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [
        {**entry, "priority": {**priority, "rank": index}}
        for index, (_key, _variant_id, entry, priority) in enumerate(keyed, start=1)
    ]


def _priorities_in_order(
    priorities: Mapping[str, VariantPriorityOut], rank_by: RankBy
) -> Mapping[str, VariantPriorityOut]:
    """``priorities``, best combined score first, in the order ``rank_by`` ranks them,
    each numbered from 1 in that order. By the variant score, ties go to the combined score,
    then to the variant id, as the combined order breaks its ties
    (``_rank_small_variants``). The priorities given are not changed: a computed ranking is
    cached in the combined order whatever order its page is served in."""
    if rank_by == RANK_BY_COMBINED_SCORE:
        return priorities
    ordered = sorted(
        priorities.items(),
        key=lambda item: (
            priority_order_key(
                combined_score=item[1].combined_score,
                variant_score=item[1].variant_score,
                rank_by=rank_by,
            ),
            item[0],
        ),
        reverse=True,
    )
    return {
        variant_id: priority.model_copy(update={"rank": index})
        for index, (variant_id, priority) in enumerate(ordered, start=1)
    }


def _recorded_panel_members(candidate: dict[str, Any]) -> str | None:
    """What a cached ranking recorded of its panel's genes and regions
    (``panel_members_digest``, which every ranking with a panel records): None for a panel
    that held none."""
    return candidate["provenance"]["panel_members"]


async def _superset_panel_if_unchanged(
    session: AsyncSession,
    candidate: dict[str, Any],
    *,
    assembly_id: str | None,
) -> PanelFilterConstraints | None:
    """A cached ranking's panel as it is now, when it still holds the genes and regions the
    ranking was computed on; None when it does not, or when that cannot be shown.

    The ranking can serve another panel only as a superset: the narrowing can drop its
    variants, never add any. A ranking computed before its panel gained a gene holds none
    of that gene's variants, whatever the panel holds now. A panel that held no genes or
    regions serves none, and a panel deleted since has nothing to compare (its lookup
    answers 404, which must not fail a request for another panel).
    """
    recorded = _recorded_panel_members(candidate)
    try:
        constraints = await _fetch_panel_constraints(
            session, str(candidate["panel_id"]), assembly_id=assembly_id
        )
    except HTTPException:
        return None
    if _panel_members(constraints) != recorded:
        return None
    return constraints


def _recorded_segregation_modes(entry: dict[str, Any]) -> list[str] | None:
    """The segregation modes a cached ranking recorded for one of its variants, if any."""
    priority = entry.get("priority")
    modes = priority.get("segregation_modes") if isinstance(priority, dict) else None
    return [str(mode) for mode in modes] if isinstance(modes, list) else None


def _priorities_from_ranking(
    ranking: Any,
    records: Sequence[SmallVariantRecord],
    segregation_modes: Mapping[str, list[str]],
) -> dict[str, VariantPriorityOut] | None:
    """A cached ranking narrowed to ``records``: each one's priority, numbered from 1 among
    them in the ranking's order, best first. None unless the ranking holds every one of them
    and recorded for each the segregation modes given, or when it cannot be read.

    ``records`` are the variants a fresh computation ranks, and ``segregation_modes`` the
    modes it scores them with, compound-het pairs counted among these variants only. A
    variant's score depends on the other variants only through those pairs, so when the
    modes agree, the ranking's order of these variants is the order a fresh computation
    gives them. A ranking that lacks one of them, or recorded other modes for one,
    a pair the narrower search splits, is passed over rather than re-scored: it
    recorded rounded scores, and a score worked back from them can differ from a fresh one.
    """
    if not isinstance(ranking, list):
        return None
    entries = [entry for entry in ranking if isinstance(entry, dict) and entry.get("variant_id")]
    by_id = {str(entry["variant_id"]): entry for entry in entries}
    wanted = {record.variant_id for record in records}
    if not wanted <= by_id.keys():
        return None
    if any(
        _recorded_segregation_modes(by_id[variant_id]) != list(segregation_modes.get(variant_id, []))
        for variant_id in wanted
    ):
        return None
    priorities: dict[str, VariantPriorityOut] = {}
    for entry in entries:
        variant_id = str(entry["variant_id"])
        if variant_id not in wanted or variant_id in priorities:
            continue
        priority = entry.get("priority")
        if not isinstance(priority, dict):
            return None
        try:
            priorities[variant_id] = VariantPriorityOut.model_validate(
                {**priority, "rank": len(priorities) + 1}
            )
        except Exception as exc:  # noqa: BLE001 - a bad cached blob falls back to a live compute
            logger.warning("Cached variant priority entry invalid (%s); recomputing", describe_error(exc))
            return None
    return priorities


async def _serve_subpanel_from_superset(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    base_hash: str,
    panel_constraints: PanelFilterConstraints,
    records: Sequence[SmallVariantRecord],
    segregation_modes: Mapping[str, list[str]],
    items: Sequence[_SmallResultItem],
    pairing: bool,
    page: int,
    page_size: int,
    rank_by: RankBy,
    small_variant_summary: SmallVariantSummaryOut | None,
    second_hits: SecondHitReading,
) -> VariantPage | None:
    """Serve a gene panel from a broader cached ranking with the same panel-agnostic
    inputs, as a fresh computation of the panel ranks it; otherwise None, for a live
    compute.

    ``records`` are the variants a fresh computation ranks: what this query's own filter
    fetched (by gene symbol and by position) and kept, from a window that did not overflow,
    and ``items`` what the search lists of them, a compound-het pair as one item (for a
    search that keeps a variant for its own record alone, each variant);
    ``segregation_modes`` are the modes it scores them with, compound-het pairs counted
    within these variants only. A variant's score does not depend on the panel, except
    through those pairs, so the panel's ranking is the broader ranking restricted to these
    variants, in the same order, numbered within the panel. A broader ranking is used only
    when:

    - it is complete (not truncated), and has no panel or a panel that still holds exactly
      the genes and regions it was computed on, and whose genes cover the request;
    - it holds every one of the variants, and recorded the same segregation modes for each
      (``_priorities_from_ranking``). Every panel, the Mendeliome included, is matched by
      its genes and its regions, and the broader panel holds the requested genes, whose
      loci it applied as they are now (``_superset_panel_if_unchanged``), so its ranking
      holds every variant the requested panel reaches by a gene or a gene's locus. It can
      still lack one the requested panel reaches by a region of its own only: coordinates
      PanelApp gave for a gene, or a locus stored when the panel was made, that the broader
      panel does not hold. A compound-het pair whose partner
      the panel leaves out is no pair within the panel, so the variant loses that mode, and
      with it, unless another mode is as strong, segregation weight and score.
    """
    request_genes = {gene.lower() for gene in (panel_constraints.genes or []) if gene}
    if not request_genes:
        return None  # no gene panel to narrow from a gene-panel superset

    candidates = await find_superset_candidates(
        session, family_uuid=context.family_uuid, base_hash=base_hash
    )
    for candidate in candidates:
        candidate_panel_id = candidate.get("panel_id")
        if candidate_panel_id:
            candidate_constraints = await _superset_panel_if_unchanged(
                session, candidate, assembly_id=context.assembly_id
            )
            if candidate_constraints is None:
                continue  # computed on other genes or regions than its panel holds now
            candidate_genes = {gene.lower() for gene in (candidate_constraints.genes or []) if gene}
            if not request_genes.issubset(candidate_genes):
                continue  # this superset doesn't cover all the requested genes

        # Its ranking, read only now that its panel passed. A row the cache dropped
        # meanwhile (it keeps a few per family) serves nothing.
        cached = await get_cached_ranking(
            session, family_uuid=context.family_uuid, inputs_hash=str(candidate.get("inputs_hash"))
        )
        if cached is None:
            continue
        priorities = _priorities_from_ranking(cached.get("ranking"), records, segregation_modes)
        if priorities is None:
            continue  # a variant it lacks, or a pair the panel splits
        total = len(items)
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
            total_is_estimated=total >= _SMALL_COUNT_LIMIT,
            capped=False,
            pairing=pairing,
            ranking_cached=True,
            ranking_computed_at=cached.get("computed_at"),
            small_variant_summary=small_variant_summary,
            second_hits=second_hits,
        )
    return None


async def _ranked_small_variant_data_version(
    context: FamilyMetadataContext, filters: SmallVariantQueryFilters
) -> str | None:
    """The small-variant data a ranking reads, as its cache key holds it: the family's version,
    which every write of its rows moves when it begins and when it ends. With the callset
    recurrence filter, which reads every family's rows, also the assembly's settled version,
    which a write of another family moves once a step of it ends, not when it begins: the
    recurrence a cached ranking applies may lag another family's running import, never the
    family's own rows. While a write of the family's own rows runs, its version is one no other
    read gives, and no ranking is stored (``store_ranking``)."""
    family = await _family_small_variant_data_version(context)
    if filters.max_callset_families is None or not context.assembly_name:
        return family
    return f"{family}|{await get_assembly_small_variant_settled_version(context.assembly_name)}"


async def _rank_small_variants(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    records: Sequence[SmallVariantRecord],
    segregation_modes: Mapping[str, list[str]],
    patient_terms: Sequence[str],
    term_labels: Mapping[str, str],
    clinvar_coga_release: date | None,
) -> dict[str, VariantPriorityOut]:
    """Each variant's priority (the Exomiser-style score breakdown and its rank), best first.

    The phenotype score of each gene against the affected members' HPO terms is the costly
    part (~10s for the Mendeliome default view), which the ranking cache saves. ClinVar is read
    by the single ClinVar precedence rule: CoGA's release of the request (``clinvar_coga_release``,
    which the cache key holds with the filters) where it holds the allele, else the annotation.
    """
    segregation_evaluated = bool(context.people.affected)

    # Scored on each variant's primary transcript, whatever the search's filters: the
    # ranking and its cache hold no filter transcript.
    variants = [
        _small_variant_out(record, assembly_name=context.assembly_name, filter_annotation_hashes=None)
        for record in records
    ]
    gene_symbols = {variant.gene for variant in variants if variant.gene}
    phenotype_scores = (
        await score_genes_for_hpo(
            session, gene_symbols=gene_symbols, patient_hpo_ids=patient_terms
        )
        if patient_terms and gene_symbols
        else {}
    )
    # Gene-level constraint (pLI / missense-Z) from gene_info, for all candidates (the
    # hydrate step only covers the page), in the family's assembly.
    constraint_map = await _fetch_gene_constraint_metric_map(session, variants, assembly_id=context.assembly_id)
    # The genes known for incomplete penetrance, on the current list, for all candidates.
    penetrance_genes = await gene_penetrance_of(session, gene_symbols)
    coga_values = (
        await clinvar_coga_values(
            ClinvarCogaRead(context.assembly_name, clinvar_coga_release, True),
            [(variant.chr, variant.start, variant.ref, variant.alt) for variant in variants],
        )
        if clinvar_coga_release is not None and context.assembly_name
        else [[] for _variant in variants]
    )

    for variant, values in zip(variants, coga_values):
        metrics = constraint_map.get(str(variant.id))
        if metrics:
            if variant.gene_pli is None:
                variant.gene_pli = metrics.get("gene_pli")
            if variant.gene_missense_z is None:
                variant.gene_missense_z = metrics.get("gene_missense_z")

        modes = segregation_modes.get(str(variant.id), [])
        gene_score = phenotype_scores.get(variant.gene.upper()) if variant.gene else None
        phenotype_value = gene_score.score if gene_score else None
        scored = score_variant(
            impact=variant.impact,
            clinvar=clinvar_classification(clinvar_coga_of(variant.alt, variant.alt_allele, values)),
            cadd_phred=variant.cadd_phred,
            revel=variant.revel,
            spliceai_max=variant.spliceai_max,
            lof=variant.lof,
            gnomad_popmax_af=variant.population_frequencies.get("gnomad_popmax_af"),
            gnomad_af=variant.gnomad_af,
            segregation_modes=modes,
            segregation_evaluated=segregation_evaluated,
            phenotype_score=phenotype_value,
            alpha_missense_class=variant.alpha_missense_class,
            alpha_missense_pathogenicity=variant.alpha_missense_pathogenicity,
            gene_pli=variant.gene_pli,
            gene_missense_z=variant.gene_missense_z,
            incomplete_penetrance_gene=(variant.gene or "").upper() in penetrance_genes,
        )
        phenotype_matches = (
            [
                PhenotypeTermRefOut(
                    hpo_id=match["hpo_id"], label=term_labels.get(match["hpo_id"])
                )
                for match in gene_score.matched
            ]
            if gene_score
            else []
        )
        variant.priority = VariantPriorityOut(
            combined_score=round(scored.combined_score, 4),
            variant_score=round(scored.variant_score, 4),
            pathogenicity_score=round(scored.pathogenicity, 4),
            frequency_score=round(scored.frequency, 4),
            segregation_weight=round(scored.segregation_weight, 4),
            phenotype_score=round(phenotype_value, 4) if phenotype_value is not None else None,
            segregation_modes=scored.segregation_modes,
            incomplete_penetrance_gene=scored.incomplete_penetrance_gene,
            clinvar_low_penetrance=scored.clinvar_low_penetrance,
            phenotype_gene=variant.gene if gene_score else None,
            phenotype_matches=phenotype_matches,
        )

    variants.sort(
        key=lambda v: (
            v.priority.combined_score if v.priority else 0.0,
            v.priority.variant_score if v.priority else 0.0,
            # Stable, fully-determined final tiebreaker: equal-score variants are
            # ordered by variant id so rank assignment, the page slice, and the
            # persisted ranking-cache order are reproducible run-to-run.
            str(v.id),
        ),
        reverse=True,
    )
    priorities: dict[str, VariantPriorityOut] = {}
    for index, variant in enumerate(variants, start=1):
        if variant.priority:
            variant.priority.rank = index
            priorities[str(variant.id)] = variant.priority
    return priorities


async def _prioritized_items_page(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    items: Sequence[_SmallResultItem],
    priorities: Mapping[str, VariantPriorityOut],
    page: int,
    page_size: int,
    rank_by: RankBy,
    total: int,
    total_is_estimated: bool,
    capped: bool,
    pairing: bool,
    ranking_cached: bool,
    ranking_computed_at: datetime | None,
    small_variant_summary: SmallVariantSummaryOut | None,
    second_hits: SecondHitReading,
) -> VariantPage:
    """A page of a ranked search: its items in the ranking's order (``priorities``, best
    combined score first, put in the order ``rank_by`` asks for by
    ``_priorities_in_order``), each variant with its priority and its rank in that order.

    An item is placed where its best-ranked variant ranks (``_item_placement``). Paged by
    item, as the unranked search pages: a pair is one item, and so is a carrier gene.
    ``capped`` says the candidate window overflowed: the ranking covers only the window, and
    a search that pairs (``pairing``) also missed any pair or carrier gene beyond it.
    """
    priorities = _priorities_in_order(priorities, rank_by)
    position = {variant_id: index for index, variant_id in enumerate(priorities)}
    ranked_items = sorted(
        items,
        key=lambda item: _item_placement(
            _item_key(item), (record.variant_id for record in _item_members(item)), position
        ),
    )
    skip = max(page - 1, 0) * page_size if page_size else 0
    page_items = ranked_items[skip : skip + page_size] if page_size else ranked_items[skip:]
    variants, groups, sv_second_hit_unavailable = await _small_item_outs(
        session,
        context=context,
        filters=filters,
        items=page_items,
        second_hits=second_hits,
        priorities=priorities,
    )
    unfiltered_total = small_variant_summary.total_variants if small_variant_summary else None
    records = _item_records(items)
    return VariantPage(
        total=min(total, _SMALL_COUNT_LIMIT),
        total_is_estimated=total_is_estimated,
        # A search that keeps each variant for its own record lists variants: its results are
        # its variants (a window that overflowed counts them in SQL). One that pairs counts
        # the variants of what it lists.
        variant_total=len(records) if pairing else min(total, _SMALL_COUNT_LIMIT),
        gene_total=_gene_count(map(_gene_match_keys, records)),
        unfiltered_total=unfiltered_total,
        unfiltered_total_is_estimated=False,
        count_limit=_SMALL_COUNT_LIMIT - 1,
        ranking_truncated=capped,
        candidates_capped=capped and pairing,
        candidate_limit=_PRIORITIZE_CANDIDATE_LIMIT if capped else None,
        ranking_cached=ranking_cached,
        ranking_computed_at=ranking_computed_at,
        variants=variants,
        variant_groups=groups,
        small_variant_summary=small_variant_summary,
        sv_second_hit_unavailable=sv_second_hit_unavailable,
    )
