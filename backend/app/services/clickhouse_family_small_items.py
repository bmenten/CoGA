"""The result items of a small-variant search and the review/panel scope they are read under."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Literal, Mapping, Sequence
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import (
    CarrierPartnerOut,
    CompoundHetPairOut,
    SmallVariantCarrierGeneOut,
    SmallVariantCompoundHetGeneOut,
    SmallVariantResultGroupOut,
    VariantOut,
    VariantPriorityOut,
)
from .analysis_scope import AnalysisScope
from .family_metadata_context import FamilyMetadataContext
from .family_variant_filters import SmallVariantQueryFilters
from .small_variant_review_pg import list_matching_small_variant_review_ids
from .variant_list_sort import ListSort, SmallVariantSortColumn, in_list_order
from .clickhouse_variant_records import (
    PanelFilterConstraints,
    Region,
    SmallVariantCarrierGene,
    SmallVariantCompoundHetGene,
    SmallVariantCompoundHetPair,
    SmallVariantRecord,
)
from .clickhouse_variant_queries import _inheritance_result_items, _small_search_keeps_by_pairing
from .small_variant_inheritance_conditions import _SEGREGATION_FLAG_MODES
from .small_variant_inheritance_pairs import (
    _carrier_screening_genes,
    _family_pedigree,
    _filter_expanded_carrier_screening,
)
from .small_variant_sv_pairs import compound_het_svs, small_variant_sv_pairs
from .sv_second_hit_partners import SecondHitReading
from .variant_query_common import _RECESSIVE_INHERITANCE, _parse_interval_regions, _split_gene_terms
from .variant_record_builders import _group_review_for_pair
from .clickhouse_family_annotations import (
    _hydrate_small_variant_outs,
    _small_variant_writer,
)
from .clickhouse_family_panels import _fetch_gene_regions, _fetch_panel_constraints


@dataclass(slots=True)
class _SmallVariantScope:
    """What a small-variant request is narrowed to besides its filters, resolved once and
    handed to every fetch and count: the panel, the review selections, and the regions and
    genes to include or leave out."""

    panel_constraints: PanelFilterConstraints
    review_variant_ids: set[str] | None
    excluded_review_variant_ids: set[str]
    include_review_filter_active: bool
    include_regions: list[Region]
    exclude_regions: list[Region]
    exclude_gene_regions: list[Region]
    exclude_gene_terms: list[str]

    def row_filters(self) -> dict[str, Any]:
        """The keyword arguments the row fetch and the bounded count both take."""
        return {
            "panel_constraints": self.panel_constraints,
            "include_variant_ids": self.review_variant_ids if self.include_review_filter_active else None,
            "exclude_variant_ids": self.excluded_review_variant_ids,
            "include_regions": self.include_regions,
            "exclude_regions": self.exclude_regions,
            "exclude_gene_regions": self.exclude_gene_regions,
            "exclude_gene_terms": self.exclude_gene_terms,
        }


# One result of a small-variant search: ("group", a gene's compound-het pairs), served as a
# group of the gene's variants and pairs, as _inheritance_result_items gives it;
# ("carrier_gene", a gene of an expanded carrier screen), served as a group of its variants
# (_carrier_gene_items); or ("variant", a variant).
_SmallResultItem = tuple[str, SmallVariantCompoundHetGene | SmallVariantCarrierGene | SmallVariantRecord]


def _item_members(item: _SmallResultItem) -> tuple[SmallVariantRecord, ...]:
    """The variants of a result item: a gene's (compound-het or carrier), or the single variant."""
    _item_type, value = item
    if isinstance(value, (SmallVariantCompoundHetGene, SmallVariantCarrierGene)):
        return value.records
    return (value,)


def _items_in_list_order(
    items: Sequence[_SmallResultItem], sort: ListSort[SmallVariantSortColumn] | None
) -> list[_SmallResultItem]:
    """``items``, in position order, as the list shows them: the genes (compound-het or carrier)
    above the single variants, each in the list's order (``in_list_order``)."""
    genes = [item for item in items if item[0] != "variant"]
    variants = [item for item in items if item[0] == "variant"]
    return [*in_list_order(genes, sort), *in_list_order(variants, sort)]


def _item_records(items: Sequence[_SmallResultItem]) -> list[SmallVariantRecord]:
    """Every variant of the items, once each, in the items' order."""
    records: dict[str, SmallVariantRecord] = {}
    for item in items:
        for record in _item_members(item):
            records.setdefault(record.variant_id, record)
    return list(records.values())


def _item_key(item: _SmallResultItem) -> str:
    """The key a ranked search's cache records a result item by: a compound-het or carrier
    gene's group key, or the single variant's id."""
    _item_type, value = item
    if isinstance(value, (SmallVariantCompoundHetGene, SmallVariantCarrierGene)):
        return value.group_key
    return f"variant:{value.variant_id}"


def _item_placement(
    key: str, variant_ids: Iterable[str], position: Mapping[str, int]
) -> tuple[tuple[int, ...], str]:
    """Where a result item is placed in a ranked list, by the ``position`` of each of its
    variants in the ranking: where its best-ranked variant ranks (a compound-het pair at the
    better of its two variants, a carrier screen's gene at the best of its variants); among
    items that share their best variant (a variant in two pairs, or an X-linked variant that
    also pairs), by their next one, a single variant first; and then by the item's key."""
    return tuple(sorted(position[variant_id] for variant_id in variant_ids)), key


def _kept_small_candidates(
    records: Sequence[SmallVariantRecord],
    filters: SmallVariantQueryFilters,
    context: FamilyMetadataContext,
) -> list[SmallVariantRecord]:
    """The fetched candidates a search keeps before an inheritance mode applies. Every
    filter, the review selections and the excluded genes among them, is the SQL's
    (``_small_query_filter_parts``, with the scope's ``row_filters``), which fetched these
    rows: one definition (the roadmap's *One filter definition*). What no SQL decides is
    applied here: with expanded carrier screening, the couple's at-risk findings among them
    (REQ-CARR-002). The unranked and the ranked search both keep these."""
    if filters.expanded_carrier_screening:
        return _filter_expanded_carrier_screening(
            records,
            context.sample_rows,
            context.relationship_rows,
            assembly_name=context.assembly_name,
            left_out=context.scope.left_out_members,
        )
    return list(records)


# The searches that keep a variant by a single-variant mode, the recessive one among them:
# their candidates are read with the modes each fits (``segregation_flags``).
_SEGREGATION_FLAGGED_SEARCHES = frozenset({*_SEGREGATION_FLAG_MODES, _RECESSIVE_INHERITANCE})


def _small_inheritance_items(
    context: FamilyMetadataContext,
    inheritance: str,
    records: Sequence[SmallVariantRecord],
    second_hits: SecondHitReading | None,
) -> list[_SmallResultItem]:
    """What an inheritance mode keeps of ``records``, with the family's pedigree and SVs
    (``second_hits``, None for a mode that does not pair): its compound-het pairs and single
    variants (``_inheritance_result_items``)."""
    pedigree = _family_pedigree(context)
    return list(
        _inheritance_result_items(
            inheritance=inheritance,
            records=records,
            people=context.people,
            sv_pairs=(
                small_variant_sv_pairs(records, second_hits=second_hits, pedigree=pedigree) if second_hits else []
            ),
            pedigree=pedigree,
        )
    )


def _carrier_gene_items(
    context: FamilyMetadataContext,
    records: Sequence[SmallVariantRecord],
) -> list[_SmallResultItem]:
    """An expanded carrier screen's results: the couple's genes (``_carrier_screening_genes``),
    each one item with every variant the screen keeps in it, however many. ``records`` are
    the candidates the screen kept (``_kept_small_candidates``), so the genes hold exactly
    them: the couple rule finds the same genes among the variants it kept."""
    return [
        ("carrier_gene", gene)
        for gene in _carrier_screening_genes(
            records,
            context.sample_rows,
            context.relationship_rows,
            assembly_name=context.assembly_name,
            left_out=context.scope.left_out_members,
        )
    ]


def _small_result_items(
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    records: Sequence[SmallVariantRecord],
    second_hits: SecondHitReading | None,
) -> list[_SmallResultItem]:
    """What a search that keeps a variant for what else it finds lists of the candidates it
    kept (``_kept_small_candidates``): an inheritance mode's pairs and single variants; else,
    with expanded carrier screening, the couple's genes. The unranked and the ranked search
    both list these."""
    if filters.inheritance:
        return _small_inheritance_items(context, filters.inheritance, records, second_hits)
    if filters.expanded_carrier_screening:
        return _carrier_gene_items(context, records)
    return [("variant", record) for record in records]


def _ranked_search_items(
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    records: Sequence[SmallVariantRecord],
    second_hits: SecondHitReading,
) -> list[_SmallResultItem]:
    """What a ranked search lists of the variants it fetched, as the unranked search lists
    them: a search that pairs (``_small_search_keeps_by_pairing``), an inheritance mode's
    pairs and single variants or the couple's genes among the candidates it keeps; any other
    search, whose SQL kept each variant for its own record, each variant. The candidates of a
    computed ranking, and the page's variants of a ranking served from the cache, are listed
    by it alike."""
    if not _small_search_keeps_by_pairing(filters):
        return [("variant", record) for record in records]
    return _small_result_items(context, filters, _kept_small_candidates(records, filters, context), second_hits)


def _pair_phase(
    pair: SmallVariantCompoundHetPair,
) -> tuple[Literal["trans", "unknown"], Literal["read", "segregation"] | None]:
    """A compound-het pair's phase and how it was established, as the response names them.
    The pairing (``_compound_het_pair_verdict``) gives no other, and leaves a pair in cis
    out; a pair with any other is refused here rather than reported."""
    match pair.phase, pair.phase_evidence:
        case ("trans" | "unknown") as phase, ("read" | "segregation" | None) as evidence:
            return phase, evidence
    raise ValueError(f"A compound-het pair has phase {pair.phase!r} with evidence {pair.phase_evidence!r}")


async def _small_item_outs(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    items: Sequence[_SmallResultItem],
    second_hits: SecondHitReading | None,
    priorities: Mapping[str, VariantPriorityOut] | None = None,
) -> tuple[list[VariantOut], list[SmallVariantResultGroupOut], bool]:
    """A page's items as the response carries them: the single variants, each
    compound-het gene as a group of its variants with its pairs (each with its phase and
    pair review), the SVs that pair with one of them (``compound_het_svs``) and the parent
    each variant traces to, and each carrier screen's gene as a group of its variants with the
    partner who carries each. In a ranked search each variant carries its priority. Each is
    written as every page writes it (``_small_variant_writer``) and hydrated like every page."""

    write = await _small_variant_writer(context, filters, _item_records(items))
    pedigree = _family_pedigree(context)

    def variant_out(record: SmallVariantRecord) -> VariantOut:
        variant = write(record)
        priority = priorities.get(record.variant_id) if priorities is not None else None
        if priority is not None:
            variant.priority = priority.model_copy(deep=True)
        return variant

    groups: list[SmallVariantResultGroupOut] = []
    compound_het_genes: list[SmallVariantCompoundHetGeneOut] = []
    group_variants: list[VariantOut] = []
    singles: list[VariantOut] = []
    for _item_type, value in items:
        if isinstance(value, SmallVariantCarrierGene):
            gene_variants = [variant_out(record) for record in value.records]
            group_variants.extend(gene_variants)
            groups.append(
                SmallVariantCarrierGeneOut(
                    group_key=value.group_key,
                    gene=value.gene,
                    gene_id=value.gene_id,
                    variants=gene_variants,
                    partners=[
                        CarrierPartnerOut(
                            samples=list(samples),
                            variant_ids=[
                                record.variant_id for record in value.records if record.variant_id in carried
                            ],
                        )
                        for samples, carried in zip(value.partners, value.carried, strict=True)
                    ],
                    both_partners_carry=value.both_partners,
                    x_linked=value.x_linked,
                )
            )
        elif isinstance(value, SmallVariantCompoundHetGene):
            gene_variants = [variant_out(record) for record in value.records]
            group_variants.extend(gene_variants)
            pairs: list[CompoundHetPairOut] = []
            for pair in value.pairs:
                phase, phase_evidence = _pair_phase(pair)
                pairs.append(
                    CompoundHetPairOut(
                        pair_key=pair.pair_key,
                        variant_ids=[pair.left.variant_id, pair.right.variant_id],
                        phase=phase,
                        phase_evidence=phase_evidence,
                    )
                )
            gene = SmallVariantCompoundHetGeneOut(
                group_key=value.group_key,
                gene=value.gene,
                gene_id=value.gene_id,
                variants=gene_variants,
                pairs=pairs,
                svs=compound_het_svs(value.sv_pairs, pedigree),
                inherited_from=dict(value.inherited_from),
            )
            compound_het_genes.append(gene)
            groups.append(gene)
        else:
            singles.append(variant_out(value))
    sv_second_hit_unavailable = bool(
        await _hydrate_small_variant_outs(
            session,
            context=context,
            variants=[*group_variants, *singles],
            second_hits=second_hits,
        )
    )
    # A pair's review is held by its variants, read once they are hydrated. A carrier gene has
    # no review of its own: each of its variants keeps its own.
    for compound_het_gene in compound_het_genes:
        by_id = {str(variant.id): variant for variant in compound_het_gene.variants}
        for pair_out in compound_het_gene.pairs:
            left_id, right_id = pair_out.variant_ids
            pair_out.review = _group_review_for_pair(by_id[left_id], by_id[right_id])
    return singles, groups, sv_second_hit_unavailable


@dataclass(frozen=True, slots=True)
class ReviewSelection:
    """What a list's review filters select, by variant id: ``include``, the variants a
    review filter keeps (None when no such filter is set: every variant), and ``exclude``,
    the variants an excluded review tag leaves out."""

    include: set[str] | None
    exclude: set[str]

    @property
    def matches_nothing(self) -> bool:
        """A review filter is set, and no variant has what it asks for."""
        return self.include is not None and not self.include


async def resolve_review_selection(
    session: AsyncSession,
    family_uuid: str,
    *,
    scope: AnalysisScope,
    classifications: list[str] | None = None,
    tags: list[str] | None = None,
    exclude_tags: list[str] | None = None,
    has_notes: bool = False,
) -> ReviewSelection:
    """The review filters of a family's variant list, read from its reviews
    (``list_matching_small_variant_review_ids``): the classifications (by the class a review
    shows), the review tags (a variant's own or its compound-het pair's) and the saved
    notes it keeps, and the review tags it leaves out, each variant's review being the one the
    analysis ``scope`` reads (``analysis_reviews``). A filter sent with blank values only
    still counts as set, and matches nothing. The small-variant list and the NIPT variant list
    select by it alike."""
    include: set[str] | None = None
    if classifications or tags or has_notes:
        include = await list_matching_small_variant_review_ids(
            session,
            family_uuid=family_uuid,
            scope=scope,
            classifications=classifications,
            tags=tags,
            has_notes=has_notes,
        )
        if not include:
            return ReviewSelection(include=set(), exclude=set())
    exclude = (
        await list_matching_small_variant_review_ids(
            session,
            family_uuid=family_uuid,
            scope=scope,
            tags=exclude_tags,
        )
        if exclude_tags
        else set()
    )
    return ReviewSelection(include=include, exclude=exclude)


async def _resolve_small_variant_scope(
    session: AsyncSession,
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    *,
    review_classifications: list[str] | None,
    review_tags: list[str] | None,
    exclude_review_tags: list[str] | None,
    has_notes: bool,
) -> _SmallVariantScope | None:
    """The request's scope, or None when it can match nothing: a panel without genes or
    regions, or a review selection no variant has. An interval list that does not parse is
    refused, not answered as empty."""
    panel_constraints = PanelFilterConstraints()
    if filters.panel_id:
        panel_constraints = await _fetch_panel_constraints(
            session,
            filters.panel_id,
            assembly_id=context.assembly_id,
        )
        if not panel_constraints.genes and not panel_constraints.regions:
            return None

    review = await resolve_review_selection(
        session,
        context.family_uuid,
        scope=context.scope,
        classifications=review_classifications,
        tags=review_tags,
        exclude_tags=exclude_review_tags,
        has_notes=has_notes,
    )
    if review.matches_nothing:
        return None

    include_regions = _parse_interval_regions(filters.intervals)
    exclude_regions = _parse_interval_regions(filters.exclude_intervals, label="Excluded interval")
    exclude_gene_regions = (
        await _fetch_gene_regions(session, gene_query=filters.exclude_gene, assembly_id=context.assembly_id)
        if filters.exclude_gene
        else []
    )
    return _SmallVariantScope(
        panel_constraints=panel_constraints,
        review_variant_ids=review.include,
        excluded_review_variant_ids=review.exclude,
        include_review_filter_active=review.include is not None,
        include_regions=include_regions,
        exclude_regions=exclude_regions,
        exclude_gene_regions=exclude_gene_regions,
        exclude_gene_terms=_split_gene_terms(filters.exclude_gene),
    )
