"""Structural-variant rows, candidates and the prioritized structural-variant page."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Collection, Sequence
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import PhenotypeTermRefOut, VariantPage, VariantPriorityOut
from .family_metadata_context import FamilyMetadataContext
from .family_variant_filters import StructuralVariantQueryFilters
from .monarch_phenotype_score import score_genes_for_hpo
from .structural_variant_inheritance import structural_segregation_modes
from .sv_copy_change import copy_change
from .sv_gene_location import fetch_sv_gene_locations, kept_over_exons
from .sv_parent_evidence import with_parent_calls
from .sv_prioritization import read_sv_genes, score_structural_variant
from .sv_second_hit_pairs import attach_second_hits, read_second_hits_by_row
from .variant_list_sort import structural_variant_order_by
from .variant_prioritization import MODE_COMPOUND_HET, RANK_BY_COMBINED_SCORE, RankBy, priority_order_key
from .structural_variant_review_pg import list_matching_structural_variant_review_ids
from .clickhouse_variant_records import PanelFilterConstraints, StructuralVariantRecord
from .clickhouse_variant_queries import _append_limit_offset
from .small_variant_inheritance_pairs import _family_pedigree
from .structural_variant_record_matching import (
    _StructuralPanelMatch,
    _structural_record,
    _structural_record_columns,
    _structural_record_matches,
)
from .structural_variant_sql_filters import (
    NO_RARITY_KEYS,
    SvRarityKeys,
    _structural_row_details,
    _structural_variant_filter_clauses,
    _structural_variant_scope_clauses,
)
from .variant_query_common import _clickhouse_sample_ids
from .clickhouse_variant_ids import _structural_table_name
from .compound_het_phase import FamilyPedigree
from .clickhouse_family_panels import _fetch_structural_gene_filter, _structural_search_panel
from .clickhouse_family_phenotype import _affected_present_hpo, _PRIORITIZE_CANDIDATE_LIMIT
from .clickhouse_family_shared import _execute_clickhouse, _SV_NON_NATIVE_STRUCTURAL_CANDIDATE_CAP
from .clickhouse_family_sv_annotations import (
    _structural_page_variants,
    _structural_rank_frequencies,
)


async def _fetch_structural_variant_rows(
    context: FamilyMetadataContext,
    filters: StructuralVariantQueryFilters,
    *,
    limit: int | None = None,
    offset: int = 0,
    gene: PanelFilterConstraints | None = None,
    call_sample_names: Sequence[str] = (),
    include_variant_ids: Collection[str] | None = None,
    exclude_variant_ids: Collection[str] = (),
    panel: PanelFilterConstraints | None = None,
    rarity: SvRarityKeys = NO_RARITY_KEYS,
) -> list[StructuralVariantRecord]:
    """The family view of its SVs: the visible projects and samples, grouped per SV, in the
    order of the search's sort (``structural_variant_order_by``: by position without one).

    ``gene`` (the gene filter, ``_fetch_structural_gene_filter``) and ``panel`` (a gene
    panel) are each applied by the panel rule (``_structural_panel_filter_condition``): the
    SVs whose annotation names one of its genes or that overlap one of its regions. ``rarity``
    holds the keys the rarity filters read before (``SvRarityKeys``), and the annotation filters
    apply to the columns the writer fills (``sv_annotation_info``).

    The records hold no annotation: a reader that shows it reads the (multi-KB-per-variant)
    annotation JSON of the records it shows alone (``_with_structural_annotations``), and
    ClickHouse reads it off disk for no other row.

    For display only. A write path that rewrites stored rows reads them with
    ``clickhouse_variant_storage.fetch_family_structural_variant_rows`` instead: this read
    drops what the view does not show (inactive members' calls, phase sets, remote ends).
    """
    if not context.assembly_name:
        return []
    entries_table = _structural_table_name(context.assembly_name, "entries")
    scope_clauses, params = _structural_variant_scope_clauses(
        context,
        filters,
        include_variant_ids=include_variant_ids,
        exclude_variant_ids=exclude_variant_ids,
    )
    if call_sample_names:
        # Only the SVs with a call for these samples, the rule the record filter applies
        # afterwards anyway; in SQL, a row limit counts those samples' SVs instead of the
        # whole family's.
        call_sample_ids = _clickhouse_sample_ids(call_sample_names)
        scope_clauses.append("hasAny(e.calls.sampleId, %(call_sample_ids)s)")
        params["call_sample_ids"] = call_sample_ids
    where_clauses = [
        *scope_clauses,
        *_structural_variant_filter_clauses(
            context, filters, gene, panel, rarity=rarity, params=params
        ),
    ]
    detail_columns = ["remoteChrom", "remoteStart", "svLen", "filters"]
    # The details of the rows of the page's scope: without its regions and panel, which keep
    # fewer rows, they hold every key the page joins, and the panel's region join, which
    # ClickHouse would build again for a second copy of it, runs once.
    details = _structural_row_details(context.assembly_name, scope_clauses, detail_columns)
    query = f"""
        SELECT
            {_structural_record_columns("''")}
        FROM {entries_table} AS e
        LEFT JOIN {details} AS d ON d.key = e.key
        WHERE {' AND '.join(where_clauses)}
        GROUP BY e.key, e.variantId
        ORDER BY {structural_variant_order_by(filters.sort, params)}
    """
    query = _append_limit_offset(query, params, limit=limit, offset=offset)
    rows = await _execute_clickhouse(query, params)
    records: list[StructuralVariantRecord] = []
    for row in rows:
        record = _structural_record(context, row)
        if record.calls:
            records.append(record)
    return records


@dataclass(frozen=True, slots=True)
class _StructuralCandidates:
    """The SVs a search the SQL cannot answer alone keeps (``records``), of a candidate read capped
    at ``_SV_NON_NATIVE_STRUCTURAL_CANDIDATE_CAP``, and whether that read held more
    (``overflowed``), when a match may lie beyond it."""

    records: list[StructuralVariantRecord]
    overflowed: bool


async def _structural_candidates(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    filters: StructuralVariantQueryFilters,
    selected_samples: Sequence[str],
    pedigree: FamilyPedigree,
    track_mode: bool = False,
    rarity: SvRarityKeys = NO_RARITY_KEYS,
) -> _StructuralCandidates | None:
    """The family's SVs ``filters`` keeps, for the ranked and the unranked search alike; None
    when none can: an empty gene panel, a gene filter the reference knows no gene of, a review
    selection no review meets. The inheritance filter reads each SV's inheritance through the family's ``pedigree``.

    The read is narrowed in SQL by the gene filter, the panel, the review selection, the
    rarity filters and the annotation filters, and capped only after them: capping first
    would decide which rows a filter may see, so a gene-filtered search would return nothing
    whenever that gene's SV fell outside the first rows, which reads as "no such SV" rather than
    "only part of the callset was read". The report's list of reported SVs is such a review
    search. The read holds no annotation: the filters that read the calls, the type, the source,
    the length and the mate run in Python over it, and the exon filter last, on the gene
    locations Postgres gives the SVs left (``sv_gene_location``). Each SV has its parents' own
    calls (``sv_parent_evidence``), which the inheritance filter, the ranking and the page read;
    a track shows no inheritance, so its SVs have none."""
    panel = await _structural_search_panel(session, filters, context)
    if panel is not None and not panel.genes and not panel.regions:
        return None
    gene = (
        await _fetch_structural_gene_filter(session, gene_query=filters.gene, assembly_id=context.assembly_id)
        if filters.gene
        else None
    )
    if gene is not None and not gene.genes and not gene.regions:
        return None
    review_variant_ids = await list_matching_structural_variant_review_ids(
        session,
        family_uuid=context.family_uuid,
        scope=context.scope,
        classifications=filters.review_classifications,
        tags=filters.review_tags,
        has_notes=filters.has_notes,
    )
    include_review_filter_active = bool(
        filters.review_classifications or filters.review_tags or filters.has_notes
    )
    if include_review_filter_active and not review_variant_ids:
        return None
    excluded_review_variant_ids = (
        await list_matching_structural_variant_review_ids(
            session,
            family_uuid=context.family_uuid,
            scope=context.scope,
            tags=filters.exclude_review_tags,
        )
        if filters.exclude_review_tags
        else set()
    )
    records = await _fetch_structural_variant_rows(
        context,
        filters,
        limit=_SV_NON_NATIVE_STRUCTURAL_CANDIDATE_CAP + 1,
        gene=gene,
        include_variant_ids=review_variant_ids if include_review_filter_active else None,
        exclude_variant_ids=excluded_review_variant_ids,
        # A track draws one sample: the cap should count that sample's SVs.
        call_sample_names=selected_samples if track_mode and filters.selected_samples else (),
        panel=panel,
        rarity=rarity,
    )
    candidates = records[:_SV_NON_NATIVE_STRUCTURAL_CANDIDATE_CAP]
    if not track_mode:
        candidates = await with_parent_calls(context, candidates, pedigree)
    gene_match = _StructuralPanelMatch(gene) if gene is not None else None
    panel_match = _StructuralPanelMatch(panel) if panel is not None else None
    kept = [
        record
        for record in candidates
        if record.variant_id not in excluded_review_variant_ids
        and ((not include_review_filter_active) or record.variant_id in review_variant_ids)
        and _structural_record_matches(
            record, filters, selected_samples, pedigree=pedigree, gene=gene_match, panel=panel_match
        )
    ]
    if filters.exonic_only:
        locations = await fetch_sv_gene_locations(session, assembly_id=context.assembly_id, records=kept)
        kept = [record for record in kept if kept_over_exons(locations.get(record.variant_id))]
    return _StructuralCandidates(
        records=kept, overflowed=len(records) > _SV_NON_NATIVE_STRUCTURAL_CANDIDATE_CAP
    )


async def _prioritized_structural_variants_page(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    filters: StructuralVariantQueryFilters,
    page: int,
    page_size: int,
    selected_samples: Sequence[str],
    rank_by: RankBy = RANK_BY_COMBINED_SCORE,
    rarity: SvRarityKeys = NO_RARITY_KEYS,
) -> VariantPage:
    """Phenotype-aware ranking of structural variants (Exomiser-style).

    Mirrors ``_prioritized_small_variants_page``: fetch a candidate window, score each SV by
    what it does to the genes it lies in, rarity and segregation (``sv_prioritization``),
    blend with the best HPO phenotype match of its genes, sort by the combined score or, for
    ``rank_by`` the variant score, by the variant score, then paginate.
    """
    # The males, who keep a single copy of chrX and chrY outside the PARs (a CNV that leaves
    # one of them one copy there removes none), and each child's parents, whose calls give an
    # SV its inheritance (the filter's, and the ranking's segregation), read per person.
    pedigree = _family_pedigree(context)
    # A candidate window the size the unranked page reads, as it reads it.
    candidates = await _structural_candidates(
        session,
        context=context,
        filters=filters,
        selected_samples=selected_samples,
        pedigree=pedigree,
        rarity=rarity,
    )
    if candidates is None:
        return VariantPage(total=0, variants=[], summary={})
    filtered, fetch_overflowed = candidates.records, candidates.overflowed
    if not filtered:
        # An overflowed read may hold a match beyond the window, even when none of the
        # window survived the filters: flag the empty ranking as truncated.
        return VariantPage(
            total=0,
            total_is_estimated=fetch_overflowed,
            ranking_truncated=fetch_overflowed,
            candidate_limit=_SV_NON_NATIVE_STRUCTURAL_CANDIDATE_CAP if fetch_overflowed else None,
            variants=[],
            summary={},
        )
    # The cap bounds the ranking work over the filtered set: scoring every SV in a large
    # callset is the expensive part.
    capped = fetch_overflowed or len(filtered) > _PRIORITIZE_CANDIDATE_LIMIT
    # The window that cut the ranking: the ranked set when more matched than it holds,
    # else the candidate read that overflowed.
    ranked_window = (
        _PRIORITIZE_CANDIDATE_LIMIT
        if len(filtered) > _PRIORITIZE_CANDIDATE_LIMIT
        else _SV_NON_NATIVE_STRUCTURAL_CANDIDATE_CAP
    )
    filtered = filtered[:_PRIORITIZE_CANDIDATE_LIMIT]

    segregation_evaluated = bool(pedigree.people.affected)
    patient_terms, term_labels = await _affected_present_hpo(session, context)

    # The genes each SV's pathogenicity and phenotype match read (``sv_prioritization``).
    sv_genes = await read_sv_genes(session, assembly_id=context.assembly_id, records=filtered)

    # One phenotype-scoring pass over the union of every SV's genes; each SV then takes its
    # best-matching gene.
    all_gene_symbols = {symbol for record in filtered for symbol in sv_genes.phenotype_genes(record.variant_id)}
    phenotype_scores = (
        await score_genes_for_hpo(
            session, gene_symbols=all_gene_symbols, patient_hpo_ids=patient_terms
        )
        if patient_terms and all_gene_symbols
        else {}
    )

    frequencies = await _structural_rank_frequencies(context, filtered)
    # An SV with a second hit weighs as compound het, as a small variant in a pair does. Where they
    # cannot be read, the page says so.
    second_hits = await read_second_hits_by_row(session, context, genes=None)

    scored_records: list[tuple[StructuralVariantRecord, VariantPriorityOut]] = []
    for record, (control_af, population_af) in zip(filtered, frequencies, strict=True):
        best_gene: str | None = None
        best_gene_score = None
        for symbol in sv_genes.phenotype_genes(record.variant_id):
            candidate = phenotype_scores.get(symbol.upper())
            if candidate and (best_gene_score is None or candidate.score > best_gene_score.score):
                best_gene_score = candidate
                best_gene = symbol
        phenotype_value = best_gene_score.score if best_gene_score else None

        # Whether the SV removes or adds a copy, by the rule of the SNV + SV second hit: a
        # DEL:ME is a deletion, and a CNV goes by its copy number.
        change = copy_change(
            record.sv_type,
            [(call.sample, call.gt, call.copy_number) for call in record.calls],
            chrom=record.chr,
            start=record.start,
            end=record.end,
            pedigree=pedigree,
        )
        scored = score_structural_variant(
            sv_type=record.sv_type,
            copy_change=change,
            location=sv_genes.located(record.variant_id, change),
            control_af=control_af,
            population_af=population_af,
            segregation_modes=[
                *structural_segregation_modes(record, pedigree),
                *([MODE_COMPOUND_HET] if record.variant_key in (second_hits or {}) else []),
            ],
            segregation_evaluated=segregation_evaluated,
            phenotype_score=phenotype_value,
        )
        phenotype_matches = (
            [
                PhenotypeTermRefOut(
                    hpo_id=match["hpo_id"], label=term_labels.get(match["hpo_id"])
                )
                for match in best_gene_score.matched
            ]
            if best_gene_score
            else []
        )
        priority = VariantPriorityOut(
            combined_score=round(scored.combined_score, 4),
            variant_score=round(scored.variant_score, 4),
            pathogenicity_score=round(scored.pathogenicity, 4),
            frequency_score=round(scored.frequency, 4),
            segregation_weight=round(scored.segregation_weight, 4),
            phenotype_score=round(phenotype_value, 4) if phenotype_value is not None else None,
            segregation_modes=scored.segregation_modes,
            phenotype_gene=best_gene if best_gene_score else None,
            phenotype_matches=phenotype_matches,
        )
        scored_records.append((record, priority))

    scored_records.sort(
        key=lambda item: (
            priority_order_key(
                combined_score=item[1].combined_score,
                variant_score=item[1].variant_score,
                rank_by=rank_by,
            ),
            # Stable, fully-determined final tiebreaker (see small-variant sort):
            # equal-score SVs are ordered by variant id for reproducible ranks.
            item[0].variant_id,
        ),
        reverse=True,
    )
    for index, (_record, priority) in enumerate(scored_records, start=1):
        priority.rank = index

    summary: dict[str, dict[str, int]] = {}
    for record, _priority in scored_records:
        bucket = summary.setdefault(record.sv_type or "", {})
        source_key = record.source or ""
        bucket[source_key] = bucket.get(source_key, 0) + 1

    total = len(scored_records)
    skip = max(page - 1, 0) * page_size if page_size else 0
    page_items = scored_records[skip : skip + page_size] if page_size else scored_records[skip:]
    variants = await _structural_page_variants(
        session,
        context=context,
        records=[record for record, _priority in page_items],
        selected_samples=selected_samples,
        pedigree=pedigree,
        rarity=rarity,
    )
    for variant, (_record, priority) in zip(variants, page_items, strict=True):
        variant.priority = priority

    return VariantPage(
        total=total,
        total_is_estimated=capped,
        count_limit=_PRIORITIZE_CANDIDATE_LIMIT if capped else None,
        ranking_truncated=capped,
        candidate_limit=ranked_window if capped else None,
        variants=variants,
        summary=summary,
        sv_second_hit_unavailable=attach_second_hits(
            [record for record, _priority in page_items], variants, second_hits
        ),
    )
