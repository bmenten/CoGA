"""What an SV search reads before its query for its rarity filters: the SVs too many other
families carry, and the known CNV syndromes those filters would leave out.

A recurrent microdeletion or microduplication (16p11.2, 22q11.2) arises again and again, so it
is common by nature: the population frequency and the count of other families in CoGA would hide
the syndrome from the search that looks for it. With ``keep_known_cnvs`` an SV above either
cut-off stays when its loss or gain is a known region's (``KnownCnvRegion.matches``) and covers
at least half of it (``KNOWN_CNV_SHARE``). No other filter is lifted: the genotypes, the gene
panel, the control frequency and the rest decide as for every SV.

Both sets are read once per search and applied in its SQL (``_structural_rarity_clauses``), so
the count, the pages, the ranking and the export hold the same SVs.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from .clickhouse_family_shared import _execute_clickhouse
from .clickhouse_family_sv_annotations import _uncounted_carriers
from .clickhouse_variant_ids import _structural_table_name
from .compound_het_phase import FamilyPedigree
from .family_metadata_context import FamilyMetadataContext
from .family_variant_filters import StructuralVariantQueryFilters
from .structural_variant_record_matching import _STRUCTURAL_CALL_COLUMNS, _structural_calls
from .structural_variant_sql_filters import (
    SvRarityKeys,
    _structural_too_common_clauses,
    _structural_variant_scope_clauses,
)
from .sv_cohort_recurrence import recurrent_structural_variant_keys
from .sv_copy_change import copy_change
from .sv_known_cnv_regions import KNOWN_CNV_SHARE, KnownCnvRegion, fetch_known_cnv_regions
from .variant_query_common import _chromosome_match_key, _clickhouse_chromosome_match_expr

# The indexes, from 0, of the regions the SV ``e`` covers at least ``KNOWN_CNV_SHARE`` of.
_COVERED_REGIONS = (
    "arrayFilter((region, region_chrom, region_start, region_end) ->"
    f" region_chrom = {_clickhouse_chromosome_match_expr('e.chrom')}"
    " AND %(sv_region_share_denominator)s"
    " * (least(toInt64(e.end), region_end) - greatest(toInt64(e.start), region_start) + 1)"
    " >= %(sv_region_share_numerator)s * (region_end - region_start + 1),"
    " range(length(%(sv_region_chroms)s)),"
    " %(sv_region_chroms)s, %(sv_region_starts)s, %(sv_region_ends)s)"
)


async def _recurrent_structural_variant_keys(
    session: AsyncSession, context: FamilyMetadataContext, filters: StructuralVariantQueryFilters
) -> frozenset[int]:
    """The SVs of the family's scope (``_structural_variant_scope_clauses``) that more other
    families in CoGA carry than the search's ``max_other_families`` allows, by key
    (``sv_cohort_recurrence``, embryos not counted). None without the filter."""
    if filters.max_other_families is None or not context.assembly_name:
        return frozenset()
    scope_clauses, params = _structural_variant_scope_clauses(context, filters)
    keys = recurrent_structural_variant_keys(
        context.assembly_name,
        scope_clauses,
        filters.max_other_families,
        uncounted=await _uncounted_carriers(session),
        params=params,
    )
    return frozenset(int(key) for (key,) in await _execute_clickhouse(keys, params))


async def _common_known_cnv_keys(
    context: FamilyMetadataContext,
    filters: StructuralVariantQueryFilters,
    recurrent: frozenset[int],
    regions: Sequence[KnownCnvRegion],
    *,
    selected_samples: Collection[str],
    pedigree: FamilyPedigree,
) -> frozenset[int]:
    """The SVs of the family's scope a rarity filter would leave out that are a known CNV
    region's loss or gain over at least ``KNOWN_CNV_SHARE`` of it, by key. The copy change is
    the one the SV's row shows, read from the calls of ``selected_samples``."""
    scope_clauses, params = _structural_variant_scope_clauses(context, filters)
    too_common = _structural_too_common_clauses(filters, recurrent, params=params)
    if not too_common or not context.assembly_name:
        return frozenset()
    numerator, denominator = KNOWN_CNV_SHARE
    params.update(
        sv_region_share_numerator=numerator,
        sv_region_share_denominator=denominator,
        sv_region_chroms=[_chromosome_match_key(region.chr) for region in regions],
        sv_region_starts=[region.start for region in regions],
        sv_region_ends=[region.end for region in regions],
    )
    rows = await _execute_clickhouse(
        f"""
        SELECT
            e.key, any(e.svType), any(e.chrom), any(e.start), any(e.end), any({_COVERED_REGIONS}),
            {_STRUCTURAL_CALL_COLUMNS}
        FROM {_structural_table_name(context.assembly_name, 'entries')} AS e
        WHERE {' AND '.join(scope_clauses)} AND ({' OR '.join(too_common)}) AND notEmpty({_COVERED_REGIONS})
        GROUP BY e.key
        """,
        params,
    )
    kept = set()
    for key, sv_type, chrom, start, end, covered, *call_columns in rows:
        change = copy_change(
            sv_type,
            [
                (call.sample, call.gt, call.copy_number)
                for call in _structural_calls(context, call_columns)
                if call.sample in selected_samples
            ],
            chrom=chrom,
            start=start,
            end=end,
            pedigree=pedigree,
        )
        if change is not None and any(regions[index].matches(change) for index in covered):
            kept.add(int(key))
    return frozenset(kept)


async def read_sv_rarity_keys(
    session: AsyncSession,
    context: FamilyMetadataContext,
    filters: StructuralVariantQueryFilters,
    *,
    selected_samples: Collection[str],
    pedigree: FamilyPedigree,
) -> SvRarityKeys:
    """What the search's rarity filters read before its query (``SvRarityKeys``)."""
    recurrent = await _recurrent_structural_variant_keys(session, context, filters)
    asks_rarity = filters.max_population_af is not None or filters.max_other_families is not None
    if not (filters.keep_known_cnvs and asks_rarity):
        return SvRarityKeys(recurrent=recurrent)
    regions = await fetch_known_cnv_regions(session, assembly_id=context.assembly_id)
    if regions is None:
        return SvRarityKeys(recurrent=recurrent, no_known_regions=True)
    kept = await _common_known_cnv_keys(
        context, filters, recurrent, regions, selected_samples=selected_samples, pedigree=pedigree
    )
    return SvRarityKeys(recurrent=recurrent, known_cnvs=kept)
