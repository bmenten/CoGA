"""Structural-variant annotation reads and the family SV gene index."""

from __future__ import annotations

import logging
import asyncio
from dataclasses import replace
from itertools import zip_longest
from typing import Any, Sequence
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.clickhouse import execute_clickhouse
from ..core.coga_logging import describe_error
from ..schemas import SmallVariantReviewOut, SvRecurrenceOut, SvSecondHitOut, VariantOut
from .cytoband_labels import CytobandSpan, fetch_cytoband_spans
from .family_metadata_context import FamilyMetadataContext
from .family_variant_filters import StructuralVariantQueryFilters
from .sv_cohort_recurrence import recurrent_structural_variant_keys, structural_recurrence_counts, uncounted_carrier
from .sv_gene_location import SvGeneLocation, fetch_sv_gene_locations
from .sv_gene_ranking import GeneReference, fetch_gene_references, ranked_location
from .sv_known_cnv_regions import KnownCnvRegion, fetch_known_cnv_regions, known_cnv_region_overlaps
from .sv_gene_index_service import (
    get_sv_second_hits,
    is_index_current,
    store_sv_gene_index,
    summarize_second_hit,
)
from .structural_variant_review_pg import get_structural_variant_review_map
from .clickhouse_variant_records import StructuralVariantRecord, _coerce_float
from .small_variant_inheritance_pairs import _family_pedigree
from .structural_variant_sql_filters import _structural_variant_scope_clauses
from .variant_query_common import _collect_annotations, _decode_json_payload
from .variant_record_builders import _structural_variant_out, _variant_gene_keys
from .clickhouse_variant_ids import _structural_table_name
from .compound_het_phase import FamilyPedigree
from .clickhouse_variant_storage import (
    ensure_clickhouse_variant_tables,
    get_family_structural_variant_data_version,
)
from .clickhouse_family_shared import _execute_clickhouse

logger = logging.getLogger(__name__)


async def _fetch_structural_cytoband_map(
    session: AsyncSession,
    *,
    assembly_id: str | None,
    records: Sequence[StructuralVariantRecord],
) -> dict[str, CytobandSpan]:
    return await fetch_cytoband_spans(
        session,
        assembly_id=assembly_id,
        loci=[(record.variant_id, record.chr, record.start, record.end) for record in records],
    )


async def _uncounted_carriers(session: AsyncSession) -> list[str]:
    """The samples whose calls count for no family in the recurrence: every family's embryos
    (``sv_cohort_recurrence.uncounted_carrier``)."""
    rows = await session.execute(
        text(
            "SELECT fm.family_id::text, s.sample_id FROM family_members fm"
            " JOIN samples s ON s.id = fm.sample_id WHERE fm.role = 'embryo'"
        )
    )
    return [uncounted_carrier(family, sample) for family, sample in rows.all()]


async def _recurrent_structural_variant_keys(
    session: AsyncSession, context: FamilyMetadataContext, filters: StructuralVariantQueryFilters
) -> frozenset[int]:
    """The SVs of the family's scope (``_structural_variant_scope_clauses``) that more other
    families in CoGA carry than the search's ``max_other_families`` allows, by key
    (``sv_cohort_recurrence``, embryos not counted): what that filter leaves out, read once per
    search and left out of each of its queries. None without the filter."""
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


async def _fetch_structural_recurrence_map(
    context: FamilyMetadataContext,
    records: Sequence[StructuralVariantRecord],
    uncounted: Sequence[str],
) -> dict[str, SvRecurrenceOut]:
    """How many other families in CoGA carry each of these SVs of the family, by its variant
    id (``sv_cohort_recurrence``), none of the samples ``uncounted`` names counted: none when no
    other family does. Two callers' rows of one id hold one SV, so they count alike."""
    variant_ids = {record.variant_key: record.variant_id for record in records if record.variant_key is not None}
    if not variant_ids or not context.assembly_name:
        return {}
    params: dict[str, Any] = {"family_guid": context.family_uuid, "sv_recurrence_keys": sorted(variant_ids)}
    family_rows = ["e.family_guid = %(family_guid)s", "e.sign = 1", "e.key IN %(sv_recurrence_keys)s"]
    counts = structural_recurrence_counts(context.assembly_name, family_rows, uncounted=uncounted, params=params)
    rows = await _execute_clickhouse(
        f"SELECT key, other_families, other_samples FROM ({counts})", params
    )
    recurrence = {
        int(key): SvRecurrenceOut(other_families=int(families), other_samples=int(samples))
        for key, families, samples in rows
    }
    return {
        variant_id: recurrence.get(key, SvRecurrenceOut()) for key, variant_id in variant_ids.items()
    }


async def _with_structural_annotations(
    context: FamilyMetadataContext, records: Sequence[StructuralVariantRecord]
) -> list[StructuralVariantRecord]:
    """``records``, which the SV read gives without their annotation
    (``_fetch_structural_variant_rows``), each with it: the JSON of these SVs alone, read from
    their details rows by the details' sort key, the family and then the key. A record without
    a details row has none."""
    keys = sorted({record.variant_key for record in records if record.variant_key is not None})
    rows = (
        await _execute_clickhouse(
            f"SELECT key, any(annotationsJson) FROM {_structural_table_name(context.assembly_name, 'variants/details')}"
            " WHERE family_guid = %(family_guid)s AND key IN %(sv_annotation_keys)s GROUP BY key",
            {"family_guid": context.family_uuid, "sv_annotation_keys": keys},
        )
        if keys and context.assembly_name
        else []
    )
    payloads: dict[int | None, Any] = {int(key): payload for key, payload in rows}
    return [
        replace(record, annotations=_collect_annotations(_decode_json_payload(payloads.get(record.variant_key))))
        for record in records
    ]


async def _structural_rank_frequencies(
    context: FamilyMetadataContext, records: Sequence[StructuralVariantRecord]
) -> list[tuple[float | None, float | None]]:
    """The control and population frequencies the SV ranking scores (``controlAf``,
    ``populationAf``: ``sv_annotation_info``) of each of the family's ``records``, in their
    order; None where the annotation states none."""
    keys = sorted({record.variant_key for record in records if record.variant_key is not None})
    frequencies: dict[int | None, tuple[float | None, float | None]] = {}
    if keys and context.assembly_name:
        rows = await _execute_clickhouse(
            f"SELECT key, any(controlAf), any(populationAf) FROM {_structural_table_name(context.assembly_name, 'entries')}"
            " WHERE family_guid = %(family_guid)s AND sign = 1 AND key IN %(sv_rank_keys)s GROUP BY key",
            {"family_guid": context.family_uuid, "sv_rank_keys": keys},
        )
        frequencies = {int(key): (_coerce_float(control), _coerce_float(population)) for key, control, population in rows}
    return [frequencies.get(record.variant_key, (None, None)) for record in records]


async def _structural_page_variants(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    records: Sequence[StructuralVariantRecord],
    selected_samples: Sequence[str],
    pedigree: FamilyPedigree,
    track_mode: bool = False,
) -> list[VariantOut]:
    """A page's SVs as served, in the order of ``records``, which are read without their
    annotation (``_fetch_structural_variant_rows``): each with its annotation, its review, its
    cytoband, where it lies against the genes (``sv_gene_location``) with those genes ranked for
    reading (``sv_gene_ranking``), the known CNV regions its loss or gain matches
    (``sv_known_cnv_regions``), and how many other families in CoGA carry it
    (``sv_cohort_recurrence``). A track shows none of these, so its rows read none of them:
    Postgres round trips over thousands of variant ids, and a ClickHouse join."""
    if track_mode:
        return [
            _structural_variant_out(record, selected_samples, track_mode=True, pedigree=pedigree)
            for record in records
        ]

    async def postgres_lookups() -> tuple[
        dict[str, SmallVariantReviewOut],
        dict[str, CytobandSpan],
        dict[str, SvGeneLocation],
        dict[str, GeneReference],
        list[KnownCnvRegion] | None,
    ]:
        reviews = await get_structural_variant_review_map(
            session,
            family_uuid=context.family_uuid,
            scope=context.scope,
            variant_ids=[record.variant_id for record in records],
        )
        cytobands = await _fetch_structural_cytoband_map(
            session, assembly_id=context.assembly_id, records=records
        )
        gene_locations = await fetch_sv_gene_locations(
            session, assembly_id=context.assembly_id, records=records
        )
        # What the gene reference says of every gene the page's SVs overlap, which ranks them.
        references = await fetch_gene_references(
            session,
            assembly_id=context.assembly_id,
            symbols=(gene.gene for location in gene_locations.values() for gene in location.genes),
        )
        known_regions = await fetch_known_cnv_regions(session, assembly_id=context.assembly_id)
        return reviews, cytobands, gene_locations, references, known_regions

    # The recurrence and the annotations are read from ClickHouse while Postgres answers the rest;
    # the samples the recurrence leaves out are read first, the session serving one query at once.
    uncounted = await _uncounted_carriers(session)
    (
        (review_map, cytoband_map, gene_locations, references, known_regions),
        recurrence_map,
        annotated,
    ) = await asyncio.gather(
        postgres_lookups(),
        _fetch_structural_recurrence_map(context, records, uncounted),
        _with_structural_annotations(context, records),
    )

    rows: list[VariantOut] = []
    for record in annotated:
        row = _structural_variant_out(
            record,
            selected_samples,
            review_map.get(record.variant_id),
            cytoband_map.get(record.variant_id),
            sv_recurrence=recurrence_map.get(record.variant_id),
            pedigree=pedigree,
        )
        # Its genes, ranked for the copy change the row serves.
        location = gene_locations.get(record.variant_id)
        if location is not None:
            row.gene_location = ranked_location(location, references, row.copy_change)
        row.known_cnv_regions = known_cnv_region_overlaps(
            chrom=record.chr, start=record.start, end=record.end, change=row.copy_change, regions=known_regions
        )
        rows.append(row)
    return rows


async def _scan_family_sv_gene_map(
    context: FamilyMetadataContext,
) -> tuple[dict[str, list[dict[str, Any]]], int]:
    """Scan the family's structural variants and group them by overlapped gene.

    An SV is stored once per project of the family; it is listed once per gene, with the
    calls of every stored row (the second-hit badge lists each SV with its own phase)."""
    if not context.assembly_name:
        return {}, 0
    entries_table = _structural_table_name(context.assembly_name, "entries")
    rows = await execute_clickhouse(
        f"""
        SELECT e.key, e.variantId, e.svType, e.chrom, e.start, e.end, e.gene_symbols,
               e.calls.sampleId, e.calls.gt, e.calls.ps, e.calls.cn
        FROM {entries_table} AS e
        WHERE e.family_guid = %(family_guid)s AND e.sign = 1 AND length(e.gene_symbols) > 0
        """,
        {"family_guid": context.family_uuid},
    )
    gene_map: dict[str, list[dict[str, Any]]] = {}
    sv_ids: set[str] = set()
    svs_by_key: dict[Any, dict[str, Any]] = {}
    listed: set[tuple[str, Any]] = set()
    for (
        key,
        variant_id,
        sv_type,
        chrom,
        start,
        end,
        genes,
        sample_ids,
        gts,
        phase_sets,
        copy_numbers,
    ) in rows:
        sv_ids.add(str(variant_id))
        sv = svs_by_key.get(key)
        if sv is None:
            sv = {
                "sv_id": str(variant_id),
                "sv_type": str(sv_type or ""),
                "chr": str(chrom or ""),
                "start": int(start) if start is not None else None,
                "end": int(end) if end is not None else None,
                "gt": {},
                "ps": {},
                "cn": {},
            }
            svs_by_key[key] = sv
        for gene in genes or []:
            symbol = str(gene).strip().upper()
            if symbol and (symbol, key) not in listed:
                listed.add((symbol, key))
                gene_map.setdefault(symbol, []).append(sv)
        for sample, gt, phase_set, copy_number in zip_longest(
            sample_ids or [], gts or [], phase_sets or [], copy_numbers or []
        ):
            if sample in (None, ""):
                continue
            name = str(sample)
            if gt is not None:
                sv["gt"].setdefault(name, str(gt))
            if phase_set is not None:
                sv["ps"].setdefault(name, int(phase_set))
            if copy_number is not None:
                sv["cn"].setdefault(name, int(copy_number))
    return gene_map, len(sv_ids)


async def _ensure_family_sv_gene_index(
    session: AsyncSession, context: FamilyMetadataContext
) -> None:
    """Build the family's SV→gene index, or rebuild it once the family's SVs have changed.

    The index records the storage-level SV data version it was built from, which every SV
    insert, delete and snapshot restore moves (``clickhouse_variant_storage``), whatever
    code path made the write: after a per-sample SV upload or an admin SV delete, as after
    a package import, the next read rebuilds it, so the second-hit badge never describes
    SVs the family no longer has.

    The version is read before the scan: a write that lands while the index is being
    built leaves it stamped with a version that has already moved on, so the next read
    rebuilds it again rather than keeping a half-updated index.
    """
    sv_data_version: str | None = None
    if context.assembly_name:
        # The assembly's variant tables, the SV data-version table among them, are made
        # if they do not exist yet before they are read.
        await ensure_clickhouse_variant_tables(context.assembly_name)
        sv_data_version = await get_family_structural_variant_data_version(
            context.assembly_name, context.family_uuid
        )
    if await is_index_current(session, context.family_uuid, sv_data_version):
        return
    gene_map, sv_total = await _scan_family_sv_gene_map(context)
    await store_sv_gene_index(
        session,
        family_uuid=context.family_uuid,
        gene_map=gene_map,
        sv_total=sv_total,
        sv_data_version=sv_data_version,
    )


async def _attach_sv_second_hits(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    variants: Sequence[VariantOut],
) -> bool:
    """Flag small variants whose gene is also hit by a structural variant.

    Returns ``True`` when the SV second-hit overlay could not be loaded so callers can surface
    an explicit warning rather than showing an unannotated page silently.
    """
    try:
        await _ensure_family_sv_gene_index(session, context)
        genes: set[str] = set()
        for variant in variants:
            genes.update(_variant_gene_keys(variant))
        second_hits = await get_sv_second_hits(
            session, family_uuid=context.family_uuid, gene_symbols=genes
        )
        if not second_hits:
            return False
        people = context.people
        pedigree = _family_pedigree(context)
        for variant in variants:
            # A variant can hit several genes and the SV may be on any of them, so record
            # which one matched. The badge's link needs that gene, not the variant's
            # primary symbol — those differ whenever the SV sits on a secondary gene.
            matched_gene = next(
                (gene for gene in _variant_gene_keys(variant) if gene in second_hits),
                None,
            )
            if matched_gene:
                hit = second_hits[matched_gene]
                snv_gt = {gt.sample: gt.gt for gt in (variant.genotypes or []) if gt.sample}
                snv_ps = {
                    gt.sample: int(gt.ps)
                    for gt in (variant.genotypes or [])
                    if gt.sample and gt.ps is not None
                }
                snv_dp = {
                    gt.sample: int(gt.dp)
                    for gt in (variant.genotypes or [])
                    if gt.sample and gt.dp is not None
                }
                variant.sv_second_hit = SvSecondHitOut.model_validate(
                    {
                        **summarize_second_hit(
                            hit["svs"],
                            list(people.affected_samples),
                            unaffected_samples=list(people.unaffected_samples),
                            snv_gt_by_sample=snv_gt,
                            snv_ps_by_sample=snv_ps,
                            snv_dp_by_sample=snv_dp,
                            pedigree=pedigree,
                            snv_locus=(variant.chr, variant.start),
                        ),
                        "gene": matched_gene,
                    }
                )
        return False
    except Exception as exc:  # noqa: BLE001 — surface unavailability without failing the page
        logger.warning(
            "SV second-hit overlay failed for family %s (%s)",
            context.family_uuid,
            describe_error(exc),
        )
        return True
