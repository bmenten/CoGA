from __future__ import annotations

import asyncio
import logging
import math
from collections import OrderedDict
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from functools import partial
from itertools import batched, zip_longest
from typing import Any, Collection, Iterable, Iterator, Literal, Mapping, Sequence

from fastapi import HTTPException
from clickhouse_connect.driver.exceptions import ClickHouseError
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.clickhouse import execute_clickhouse
from ..core.coga_logging import describe_error
from ..core.csv_export import TRUNCATED_BY_CANDIDATE_LIMIT, TRUNCATED_BY_ROW_LIMIT
from ..core.sql import require_uuid
from ..schemas import (
    FamilyGenePhenotypeScoreOut,
    MemberWithoutCallsOut,
    PhenotypeTermRefOut,
    CarrierPartnerOut,
    CompoundHetPairOut,
    SmallVariantCarrierGeneOut,
    SmallVariantCompoundHetGeneOut,
    SmallVariantResultGroupOut,
    SmallVariantReviewOut,
    SmallVariantSampleSummaryOut,
    SmallVariantSummaryOut,
    VariantInternalCohortOut,
    SvRecurrenceOut,
    SvSecondHitOut,
    VariantOut,
    VariantPage,
    VariantPriorityOut,
)
from .access_control import unique_strings
from .cytoband_labels import fetch_cytoband_labels
from .data_scope import normalize_chromosome
from .ensembl_gene_ids import ensembl_gene_id
from .analysis_scope import AnalysisScope, left_out_source_clauses
from .family_metadata_context import FamilyMetadataContext
from .family_package_records import source_base
from .family_variant_filters import (
    SmallVariantQueryFilters,
    StructuralVariantQueryFilters,
)
from .gene_constraint_metrics import fetch_gene_constraint_metrics
from .gene_penetrance import gene_penetrance_of
from .small_variant_review_pg import (
    get_small_variant_review_map,
    list_matching_small_variant_review_ids,
)
from .small_variant_rows import STORED_COLUMNS, read_small_variant_rows
from .monarch_phenotype_score import score_genes_for_hpo
from .structural_variant_inheritance import structural_segregation_modes
from .sv_cohort_recurrence import recurrent_structural_variant_keys, structural_recurrence_counts
from .sv_copy_change import copy_change
from .sv_gene_location import SvGeneLocation, fetch_sv_gene_locations, kept_over_exons
from .sv_gene_ranking import GeneReference, fetch_gene_references, ranked_location
from .sv_prioritization import read_sv_genes, score_structural_variant
from .sv_gene_index_service import (
    get_sv_hit_genes,
    get_sv_second_hits,
    is_index_current,
    store_sv_gene_index,
    summarize_second_hit,
)
from .variant_list_sort import (
    ListSort,
    SmallVariantSortColumn,
    in_list_order,
    structural_variant_order_by,
)
from .variant_ranking_cache import (
    canonical_filters,
    compute_ranking_hashes,
    find_superset_candidates,
    get_cached_ranking,
    one_ranking_warm_at_a_time,
    panel_members_digest,
    store_ranking,
)
from .nipt_diagnostic_bound import DiagnosticBound, diagnostic_bound_condition
from .nipt_diagnostic_filters import clinvar_strictly_pathogenic
from .variant_prioritization import (
    RANK_BY_COMBINED_SCORE,
    RankBy,
    priority_order_key,
    score_variant,
)
from .structural_variant_review_pg import (
    get_structural_variant_review_map,
    list_matching_structural_variant_review_ids,
)

from .clickhouse_variant_records import (
    AnnotationSetIdentity as _AnnotationSetIdentity,
    PanelFilterConstraints,
    annotation_set_identity,
    Region,
    SmallSegregationFlags,
    SmallVariantCall,
    SmallVariantCarrierGene,
    SmallVariantCompoundHetGene,
    SmallVariantCompoundHetPair,
    SmallVariantRecord,
    StructuralVariantRecord,
    _call_metrics,
    _coerce_float,
)

from .clinvar_coga import (
    ClinvarCogaRead,
    clinvar_classification,
    clinvar_coga_by_variant_id,
    clinvar_coga_of,
    clinvar_coga_read,
    clinvar_coga_values,
)
from .clickhouse_variant_queries import (
    _append_limit_offset,
    _can_use_small_native_page,
    _can_use_structural_native_page,
    _clamp_small_variant_page,
    _inheritance_result_items,
    _page_offset,
    _segregation_modes_by_variant,
    _selected_structural_samples,
    _small_pair_inheritance_candidate_limit,
    _small_query_filter_parts,
    _small_search_keeps_by_pairing,
    _small_track_limit_response,
)
from .clickhouse_variant_ids import _xpos
from .small_variant_annotation_filters import _small_annotation_filter_condition
from .small_variant_gene_keys import _gene_count, _gene_match_keys, _sample_small_track_records
from .small_variant_inheritance_conditions import (
    _SEGREGATION_FLAG_MODES,
    _small_hemizygous_position_condition,
    _small_segregation_flag_columns,
)
from .small_variant_inheritance_pairs import (
    _carrier_screening_genes,
    _family_pedigree,
    _filter_expanded_carrier_screening,
    _normalize_small_variant_inheritance,
)
from .structural_variant_record_matching import (
    _StructuralPanelMatch,
    _structural_record,
    _structural_record_columns,
    _structural_record_matches,
)
from .structural_variant_sql_filters import (
    _structural_row_details,
    _structural_variant_filter_clauses,
    _structural_variant_scope_clauses,
    _structural_variant_where_clauses,
)
from .variant_query_common import (
    IMPUTED_SMALL_VARIANT_SOURCES,
    PER_SAMPLE_SMALL_VARIANT_SOURCES,
    vaf_genotype,
    _RECESSIVE_INHERITANCE,
    _SMALL_COUNT_LIMIT,
    _collect_annotations,
    _clickhouse_sample_ids,
    _decode_json_payload,
    _float_list,
    _indexed,
    _int_list,
    _listify,
    _normalize_gt,
    _parse_interval_regions,
    _split_gene_terms,
    _stored_sample_id,
    _stored_set_annotations,
    _string_list,
    _visible_clickhouse_sample_ids,
    _XPOS_LAST_POSITION,
)
from .variant_record_builders import (
    _dedupe_regions,
    _group_review_for_pair,
    _small_variant_out,
    _structural_variant_out,
    _variant_gene_keys,
)
from .clickhouse_variant_ids import _small_table_name, _structural_table_name, small_variant_loci
from .compound_het_phase import FamilyPedigree
from .small_variant_called_samples import (
    MEMBERS_WITHOUT_CALLS_SITES,
    CalledSamples,
    called_samples_of,
    called_samples_query,
    kept_called_samples,
)
from .small_variant_gene_total import gene_key_rows, gene_key_rows_query, gene_total
from .clickhouse_variant_rows import _normalized_project_ids
from .clickhouse_variant_storage import (
    ensure_clickhouse_variant_tables,
    get_assembly_small_variant_settled_version,
    get_family_small_variant_data_version,
    small_variant_data_version_being_written,
    get_family_structural_variant_data_version,
)
from .genotypes import ALT_CLASSES, HET, HOM_ALT, HOM_REF, clickhouse_genotype_condition
from .sample_integrity_qc import MIN_GENOTYPE_QUALITY
from .vcf_fields import field_int

logger = logging.getLogger(__name__)


# ClickHouse error substrings that mean "this query was too broad/expensive to
# run", not "the server is broken". We turn these into an actionable 422 so the
# user can narrow their filters instead of seeing an opaque 500.
_CLICKHOUSE_QUERY_TOO_HEAVY_MARKERS = (
    "memory_limit_exceeded",
    "memory limit",
    "timeout_exceeded",
    "timeout exceeded",
    "max_execution_time",
    "too_many_rows",
    "too_many_bytes",
    "too_many_parts",
    "set_size_limit",
)

# Safety cap on the non-native structural-variant page, where a filter no SQL applies (the
# calls, the type, the length, the exons) forces a fetch-all-then-filter-in-Python path. Far
# above any realistic per-family SV count, so results are identical below the cap; above it
# the total is reported as estimated.
_SV_NON_NATIVE_STRUCTURAL_CANDIDATE_CAP = 50000
_SMALL_TRACK_RESULT_LIMIT = 10000
# Upper bound on a single variant page. Set to the track-result ceiling because the
# variant endpoints are shared with genome-track rendering, which legitimately fetches
# up to _SMALL_TRACK_RESULT_LIMIT rows; ordinary paginated UI requests are far smaller
# (<=500). Caps unbounded scan/hydration from an oversized page_size without truncating
# any real request. Mirrors the existing _SMALL_COUNT_LIMIT ceiling.
MAX_VARIANT_PAGE_SIZE = _SMALL_TRACK_RESULT_LIMIT


async def _fetch_structural_cytoband_map(
    session: AsyncSession,
    *,
    assembly_id: str | None,
    records: Sequence[StructuralVariantRecord],
) -> dict[str, str]:
    return await fetch_cytoband_labels(
        session,
        assembly_id=assembly_id,
        loci=[(record.variant_id, record.chr, record.start, record.end) for record in records],
    )


async def _recurrent_structural_variant_keys(
    context: FamilyMetadataContext, filters: StructuralVariantQueryFilters
) -> frozenset[int]:
    """The SVs of the family's scope (``_structural_variant_scope_clauses``) that more other
    families in CoGA carry than the search's ``max_other_families`` allows, by key
    (``sv_cohort_recurrence``): what that filter leaves out, read once per search and left out
    of each of its queries. None without the filter."""
    if filters.max_other_families is None or not context.assembly_name:
        return frozenset()
    scope_clauses, params = _structural_variant_scope_clauses(context, filters)
    keys = recurrent_structural_variant_keys(
        context.assembly_name, scope_clauses, filters.max_other_families, params=params
    )
    return frozenset(int(key) for (key,) in await _execute_clickhouse(keys, params))


async def _fetch_structural_recurrence_map(
    context: FamilyMetadataContext,
    records: Sequence[StructuralVariantRecord],
) -> dict[str, SvRecurrenceOut]:
    """How many other families in CoGA carry each of these SVs of the family, by its variant
    id (``sv_cohort_recurrence``): none when no other family does. Two callers' rows of one
    id hold one SV, so they count alike."""
    variant_ids = {record.variant_key: record.variant_id for record in records if record.variant_key is not None}
    if not variant_ids or not context.assembly_name:
        return {}
    params: dict[str, Any] = {"family_guid": context.family_uuid, "sv_recurrence_keys": sorted(variant_ids)}
    family_rows = ["e.family_guid = %(family_guid)s", "e.sign = 1", "e.key IN %(sv_recurrence_keys)s"]
    counts = structural_recurrence_counts(context.assembly_name, family_rows, params=params)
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
    reading (``sv_gene_ranking``), and how many other families in CoGA carry it
    (``sv_cohort_recurrence``). A track shows none of these, so its rows read none of them:
    Postgres round trips over thousands of variant ids, and a ClickHouse join."""
    if track_mode:
        return [
            _structural_variant_out(record, selected_samples, track_mode=True, pedigree=pedigree)
            for record in records
        ]

    async def postgres_lookups() -> tuple[
        dict[str, SmallVariantReviewOut], dict[str, str], dict[str, SvGeneLocation], dict[str, GeneReference]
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
        return reviews, cytobands, gene_locations, references

    # The recurrence and the annotations are read from ClickHouse while Postgres answers the rest.
    (review_map, cytoband_map, gene_locations, references), recurrence_map, annotated = await asyncio.gather(
        postgres_lookups(),
        _fetch_structural_recurrence_map(context, records),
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
        rows.append(row)
    return rows


async def _fetch_gene_regions(
    session: AsyncSession,
    *,
    gene_query: str,
    assembly_id: str | None,
) -> list[Region]:
    loci = await _fetch_gene_loci_for_terms(session, terms=_split_gene_terms(gene_query), assembly_id=assembly_id)
    return [region for region, _symbol in loci]


async def _fetch_structural_gene_filter(
    session: AsyncSession,
    *,
    gene_query: str,
    assembly_id: str | None,
) -> PanelFilterConstraints:
    """The SV gene filter as a panel of the genes its terms name: their symbols and their loci
    in the assembly's gene reference (``_fetch_gene_loci_for_terms``). The SV search applies it
    by the panel rule (``_StructuralPanelMatch``): an SV that overlaps one of the loci or whose
    annotation names one of the symbols. A term is never compared with the annotation itself,
    so an Ensembl gene ID or a transcript accession finds the SVs its gene's symbol finds;
    a term the reference does not know finds no gene."""
    loci = await _fetch_gene_loci_for_terms(
        session, terms=_split_gene_terms(gene_query), assembly_id=assembly_id
    )
    return PanelFilterConstraints(
        genes=tuple(unique_strings([symbol for _region, symbol in loci], strip=True)),
        regions=_dedupe_regions([region for region, _symbol in loci]),
    )


async def _fetch_gene_loci_for_terms(
    session: AsyncSession,
    *,
    terms: Sequence[str],
    assembly_id: str | None,
    stand_in_symbols: Sequence[str] = (),
) -> list[tuple[Region, str | None]]:
    """The loci of the genes the terms name, each with its gene's symbol: by symbol, by
    transcript accession, or, for a term that is an Ensembl gene ID (``ensembl_gene_id``), by
    that ID.

    ``stand_in_symbols`` are the symbols of a panel's Ensembl gene IDs. They are looked up only
    among the genes the reference gives no Ensembl ID, those of a RefSeq-derived reference
    (T2T's), where they stand in for the IDs: in a reference that gives its genes IDs, a gene of
    the same symbol under another ID is not the panel's gene.
    """
    terms = [str(term).strip() for term in terms if str(term).strip()]
    stand_ins = [str(symbol).strip().upper() for symbol in stand_in_symbols if str(symbol).strip()]
    if not terms and not stand_ins:
        return []
    # The terms go as one text[] parameter, however many there are. An expanding
    # IN binds one parameter per term, which asyncpg caps at 32,767, and Postgres plans
    # each such lookup anew: for the Mendeliome's 5,300 genes in a GENCODE-size reference,
    # a sequential scan of the assembly's transcripts, 0.2 s and more. One array lets it
    # keep a plan that reads the upper(hgnc_symbol) and upper(gene_id) indexes (0.05 s), and
    # the Ensembl gene ID index only when a term is one.
    matches = [
        "upper(hgnc_symbol) = ANY(CAST(:terms AS text[]))",
        "upper(gene_id) = ANY(CAST(:terms AS text[]))",
    ]
    params: dict[str, Any] = {"terms": [term.upper() for term in terms]}
    gene_ids = list(dict.fromkeys(gene_id for gene_id in map(ensembl_gene_id, terms) if gene_id))
    if gene_ids:
        matches.append("(extra ->> 'ensembl_gene_id') = ANY(CAST(:ensembl_gene_ids AS text[]))")
        params["ensembl_gene_ids"] = gene_ids
    if stand_ins:
        matches.append(
            "(upper(hgnc_symbol) = ANY(CAST(:stand_in_symbols AS text[])) "
            "AND (extra ->> 'ensembl_gene_id') IS NULL)"
        )
        params["stand_in_symbols"] = list(dict.fromkeys(stand_ins))
    clauses = [f"({' OR '.join(matches)})"]
    if assembly_id:
        clauses.append("assembly_id = CAST(:assembly_id AS uuid)")
        params["assembly_id"] = assembly_id
    result = await session.execute(
        text(
            f"""
            SELECT chr, start, "end", hgnc_symbol
            FROM genes
            WHERE {' AND '.join(clauses)}
            """
        ),
        params,
    )
    return [
        (Region(chr=row["chr"], start=int(row["start"]), end=int(row["end"])), row.get("hgnc_symbol"))
        for row in result.mappings().all()
    ]


# A panel's genes and regions as one assembly resolves them, kept per panel and assembly
# while nothing they are read from has changed. The Mendeliome resolves to its
# 5,300 genes and, in a gene reference of one row per transcript, some 40,000 loci: reading
# them, and the digest of them the ranking cache keys on, takes 0.3 to 1.7 s on every
# Mendeliome request and in the check that serves a sub-panel from the Mendeliome's ranking,
# more than computing a small sub-panel's ranking.
#
# A kept resolution is used only while its token, read on every use, is unchanged: the
# panel's version, a SHA-256 of its gene rows and of its region rows in the assembly, and
# the gene-reference imports recorded for the assembly (_PANEL_RESOLUTION_TOKEN_SQL). Any
# change of the panel's rows, by an edit or otherwise, and every gene-reference load (each
# import records itself in the transaction that writes its rows) reads the panel again. A
# resolution is kept only when the token read after its rows is the one read before them,
# so it holds no change committed while it was read. The cache is per process and bounded;
# each process reads the token from the database, so every process sees a change at once.
_PANEL_RESOLUTION_CACHE_SIZE = 8

_PANEL_RESOLUTION_TOKEN_SQL = """
    SELECT
        gp.version,
        (
            SELECT encode(sha256(convert_to(
                array_agg(ARRAY[g.gene, coalesce(g.symbol, '')] ORDER BY g.gene)::text,
                'UTF8')), 'hex')
            FROM gene_panel_genes g
            WHERE g.panel_id = gp.id
        ) AS genes_sha256,
        (
            SELECT encode(sha256(convert_to(
                array_agg(
                    ARRAY[r.gene, r.chr, r.start::text, r."end"::text]
                    ORDER BY r.gene, r.chr, r.start, r."end"
                )::text, 'UTF8')), 'hex')
            FROM gene_panel_regions r
            WHERE r.panel_id = gp.id
              AND r.assembly_id = CAST(:assembly_id AS uuid)
        ) AS regions_sha256,
        (
            SELECT count(*)
            FROM reference_dataset_imports i
            WHERE i.assembly_id = CAST(:assembly_id AS uuid)
              AND i.dataset_type = 'genes'
        ) AS gene_imports,
        (
            SELECT max(i.performed_at)
            FROM reference_dataset_imports i
            WHERE i.assembly_id = CAST(:assembly_id AS uuid)
              AND i.dataset_type = 'genes'
        ) AS last_gene_import
    FROM gene_panels gp
    WHERE gp.id = CAST(:panel_id AS uuid)
"""
_PANEL_RESOLUTION_TOKEN_COLUMNS = (
    "version",
    "genes_sha256",
    "regions_sha256",
    "gene_imports",
    "last_gene_import",
)


@dataclass(frozen=True, slots=True)
class _PanelResolution:
    """A panel's genes and regions in one assembly, as read under ``token``, with their
    ``panel_members_digest``."""

    token: tuple[Any, ...]
    constraints: PanelFilterConstraints
    members_digest: str | None


_panel_resolutions: OrderedDict[tuple[str, str], _PanelResolution] = OrderedDict()


async def _panel_resolution_token(
    session: AsyncSession, panel_id: str, assembly_id: str
) -> tuple[Any, ...] | None:
    """What the panel's resolution in the assembly is read from, as it is now; None when
    the panel does not exist."""
    result = await session.execute(
        text(_PANEL_RESOLUTION_TOKEN_SQL),
        {"panel_id": panel_id, "assembly_id": assembly_id},
    )
    rows = result.mappings().all()
    if not rows or rows[0].get("version") is None:
        return None
    return tuple(rows[0].get(column) for column in _PANEL_RESOLUTION_TOKEN_COLUMNS)


def _panel_members(constraints: PanelFilterConstraints) -> str | None:
    """``panel_members_digest`` of a panel's resolution: the one kept with it when it is a
    kept resolution, which spares digesting the Mendeliome's loci on every request."""
    for resolution in _panel_resolutions.values():
        if resolution.constraints is constraints:
            return resolution.members_digest
    return panel_members_digest(constraints)


async def _fetch_panel_constraints(
    session: AsyncSession,
    panel_id: str,
    *,
    assembly_id: str | None = None,
) -> PanelFilterConstraints:
    """The genes and regions a panel filter applies to a family on ``assembly_id``: the
    panel's genes, its regions stored for that assembly, and each gene's loci in that
    assembly's gene reference. Without an assembly, its genes alone.

    Kept per panel and assembly while its token is unchanged (see
    ``_PANEL_RESOLUTION_CACHE_SIZE``): the same object then serves every request, so no
    reader may change it (it is frozen, as its regions are).
    """
    panel_id = require_uuid(panel_id, "Invalid panel id")
    if not assembly_id:
        return await _read_panel_constraints(session, panel_id, assembly_id=None)
    key = (panel_id, assembly_id)
    token = await _panel_resolution_token(session, panel_id, assembly_id)
    kept = _panel_resolutions.pop(key, None)
    if token is not None and kept is not None and kept.token == token:
        _panel_resolutions[key] = kept
        return kept.constraints
    constraints = await _read_panel_constraints(session, panel_id, assembly_id=assembly_id)
    if (
        token is not None
        and (constraints.genes or constraints.regions)
        and await _panel_resolution_token(session, panel_id, assembly_id) == token
    ):
        _panel_resolutions[key] = _PanelResolution(
            token=token,
            constraints=constraints,
            members_digest=panel_members_digest(constraints),
        )
        while len(_panel_resolutions) > _PANEL_RESOLUTION_CACHE_SIZE:
            _panel_resolutions.popitem(last=False)
    return constraints


async def _read_panel_constraints(
    session: AsyncSession,
    panel_id: str,
    *,
    assembly_id: str | None,
) -> PanelFilterConstraints:
    """``_fetch_panel_constraints`` read from the tables, for a valid ``panel_id``."""
    gene_result = await session.execute(
        text(
            """
            SELECT gene, symbol
            FROM gene_panel_genes
            WHERE panel_id = CAST(:panel_id AS uuid)
            ORDER BY gene
            """
        ),
        {"panel_id": panel_id},
    )
    gene_rows = gene_result.mappings().all()

    # Stored regions are per assembly: only the family's own assembly's coordinates may
    # constrain its variants. Without a resolved assembly none can be trusted, and the
    # panel narrows by gene symbol alone.
    region_rows: list[dict[str, Any]] = []
    if assembly_id:
        region_result = await session.execute(
            text(
                """
                SELECT gene, chr, start, "end"
                FROM gene_panel_regions
                WHERE panel_id = CAST(:panel_id AS uuid)
                  AND assembly_id = CAST(:assembly_id AS uuid)
                ORDER BY gene, chr, start, "end"
                """
            ),
            {"panel_id": panel_id, "assembly_id": assembly_id},
        )
        region_rows = [dict(row) for row in region_result.mappings().all()]
    regions = [
        Region(chr=row["chr"], start=int(row["start"]), end=int(row["end"]))
        for row in region_rows
    ]
    # A gene the panel names by its Ensembl gene ID is matched by the ID and by its symbol in
    # the variants' annotations (an SV's annotation names its genes by symbol only), and its
    # loci are read by the ID; the symbol finds loci only in a reference that gives its genes
    # no Ensembl ID (_fetch_gene_loci_for_terms).
    id_symbols = [str(row["symbol"]) for row in gene_rows if row.get("symbol")]
    # Each gene once, in the order first read: the panel's genes, its Ensembl gene IDs'
    # symbols, then its regions' genes. A dict keeps that order and finds a gene in constant
    # time; a list scan makes the Mendeliome's 5,300 genes cost about 0.2 s.
    named = unique_strings(
        [*(row.get("gene") for row in gene_rows), *(row.get("gene") for row in region_rows)],
        strip=True,
    )
    genes = unique_strings(
        [
            *(row.get("gene") for row in gene_rows),
            *id_symbols,
            *(row.get("gene") for row in region_rows),
        ],
        strip=True,
    )
    if assembly_id and genes:
        loci = await _fetch_gene_loci_for_terms(
            session,
            terms=named,
            assembly_id=assembly_id,
            stand_in_symbols=id_symbols,
        )
        regions.extend(region for region, _symbol in loci)
    if genes or regions:
        return PanelFilterConstraints(genes=tuple(genes), regions=_dedupe_regions(regions))

    exists = await session.execute(
        text("SELECT 1 FROM gene_panels WHERE id = CAST(:panel_id AS uuid)"),
        {"panel_id": panel_id},
    )
    if exists.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="Panel not found")
    return PanelFilterConstraints()


async def _structural_search_panel(
    session: AsyncSession,
    filters: StructuralVariantQueryFilters,
    context: FamilyMetadataContext,
) -> PanelFilterConstraints | None:
    """The gene panel an SV search applies (``filters.panel_id``), its genes and regions as
    the family's assembly resolves them (``_fetch_panel_constraints``); None without one.
    It keeps an SV whose annotation names one of its genes or that overlaps one of its
    regions, whatever its size (``_StructuralPanelMatch``)."""
    if not filters.panel_id:
        return None
    return await _fetch_panel_constraints(session, filters.panel_id, assembly_id=context.assembly_id)


async def _fetch_gene_constraint_metric_map(
    session: AsyncSession,
    variants: Sequence[VariantOut],
    *,
    assembly_id: str | None,
) -> dict[str, dict[str, float | None]]:
    """Each variant's gene pLI and missense Z, by variant id, from the gene profiles of the
    family's assembly: the lookup an ACMG classification freezes the missense Z with
    (gene_constraint_metrics)."""
    return await fetch_gene_constraint_metrics(
        session,
        [(str(variant.id), variant.gene, variant.gene_id) for variant in variants],
        assembly_id=assembly_id,
    )




async def _fetch_internal_cohort_map(
    context: FamilyMetadataContext,
    variant_ids: Sequence[str],
) -> dict[str, VariantInternalCohortOut]:
    """Per-variant occurrence across the family's accessible-project cohort.

    Aggregated directly from ``entries`` (sign = 1) so each carrier sample is
    counted once regardless of how the data was loaded.
    """

    normalized_ids = tuple({str(value).strip() for value in variant_ids if str(value).strip()})
    if not normalized_ids or not context.assembly_name or not context.project_ids:
        return {}
    entries_table = _small_table_name(context.assembly_name, "entries")
    params: dict[str, Any] = {
        "variant_ids": normalized_ids,
        "project_ids": tuple(context.project_ids),
    }
    # Carriers are the calls with an ALT allele: a haploid "0" is reference, not a
    # carrier, and a haploid "1" or a "2/2" is homozygous alt.
    is_hom = clickhouse_genotype_condition("gt", {HOM_ALT}, param="gt_hom", params=params)
    is_carrier = clickhouse_genotype_condition("gt", ALT_CLASSES, param="gt_alt", params=params)
    rows = await _execute_clickhouse(
        f"""
        SELECT
            variantId,
            uniqExactIf(sample_id, {is_hom}) AS hom,
            uniqExactIf(sample_id, NOT {is_hom}) AS het,
            uniqExact(sample_id) AS samples,
            uniqExact(family_guid) AS families
        FROM {entries_table}
        ARRAY JOIN `calls.sampleId` AS sample_id, `calls.gt` AS gt
        WHERE sign = 1
          AND project_guid IN %(project_ids)s
          AND variantId IN %(variant_ids)s
          AND {is_carrier}
        GROUP BY variantId
        """,
        params,
    )
    result: dict[str, VariantInternalCohortOut] = {}
    for variant_id, hom, het, samples, families in rows:
        result[str(variant_id)] = VariantInternalCohortOut(
            samples=int(samples or 0),
            het=int(het or 0),
            hom=int(hom or 0),
            families=int(families or 0),
        )
    return result


@dataclass(slots=True, frozen=True)
class CfdnaRecurrenceRules:
    """How the recurrence count and the artifact list's auto-seed read a call
    (``_cfdna_sample_calls``): the NIPT quality filter's floors for a plasma call, the
    allele fraction from which the mother carries the allele, and the father's het or
    hom-alt class (``nipt_service.derive_father_state``)."""

    min_alt_reads: int
    min_alt_fraction: float
    maternal_vaf_boundary: float
    father_min_depth: int
    father_min_alt_reads: int
    father_min_quality: float
    father_min_vaf: float
    # A call its caller genotyped (``nipt_analysis.is_genotyped_call``) is read from its GT,
    # with these QUAL and GQ floors instead of the allele-fraction rule.
    father_min_genotyped_quality: float
    father_min_gq: float


@dataclass(slots=True, frozen=True)
class CfdnaRecurrence:
    """How an allele recurs in the other cfDNA samples of an assay.

    ``carriers`` are the samples with a call of it. Each call with allele depths falls in
    one of three groups:

    - ``maternal``: an allele fraction at the maternal boundary or above, so that mother
      carries the allele;
    - ``paternal_low_vaf``: a lower fraction, and that family's father carries the allele,
      so it is the fetus's paternal allele;
    - ``unexplained_low_vaf``: a lower fraction that neither parent explains: an artefact's
      mark. ``unexplained_median_vaf`` is the median fraction of these calls.

    A call without allele depths counts as a carrier only. ``fathers`` are the assay's other
    families whose father carries the allele (his call het or hom-alt by the rules), whether or
    not their plasma shows it: the R validation's cohort count of a father's allele
    (``nipt_diagnostic_filters.is_cohort_common``).
    """

    carriers: int = 0
    maternal: int = 0
    paternal_low_vaf: int = 0
    unexplained_low_vaf: int = 0
    unexplained_median_vaf: float | None = None
    fathers: int = 0


# A call's reads: the sum of its allele depths, a missing depth read as 0.
_READS = "arraySum(arrayMap(x -> ifNull(x, 0), {}))"
# A sample's call of the allele below the maternal boundary that its family's father does
# not explain (``_cfdna_sample_calls``): the mark of a recurrent artefact.
_UNEXPLAINED_LOW_VAF = "isNotNull(sample_vaf) AND sample_vaf < %(maternal_vaf)s AND NOT explained"


def _father_carries(rules: CfdnaRecurrenceRules, params: dict[str, Any]) -> str:
    """"A father's call carries the allele", in SQL over a call's ``(s, g, a, m, q, d)`` (sample,
    GT, allele depths, metrics, GQ, DP) of an ``entries`` row: het or hom-alt by ``rules``, as
    ``nipt_service.derive_father_state`` reads it. A call his caller genotyped (a GQ and no TLOD)
    by its GT, its reads, QUAL and GQ; any other by its allele depths and quality. It adds the
    father's thresholds to ``params``."""
    params.update(
        {
            "father_min_depth": int(rules.father_min_depth),
            "father_min_alt_reads": int(rules.father_min_alt_reads),
            "father_min_quality": float(rules.father_min_quality),
            "father_min_vaf": float(rules.father_min_vaf),
            "father_min_genotyped_quality": float(rules.father_min_genotyped_quality),
            "father_min_gq": float(rules.father_min_gq),
        }
    )
    father_has_alt = clickhouse_genotype_condition("g", ALT_CLASSES, param="father_gt_alt", params=params)
    # The father's quality is his TLOD, else his QUAL (nipt_service._call_quality).
    father_quality = "if(mapContains(m, 'TLOD'), m['TLOD'], if(mapContains(m, 'QUAL'), m['QUAL'], NULL))"
    # A call his caller genotyped: a GQ and no TLOD (nipt_analysis.is_genotyped_call). Its
    # reads are its allele depths' sum, else its DP (nipt_service._ad_depth); a missing
    # read count, alt-read count, QUAL or GQ passes.
    father_genotyped = "(isNotNull(q) AND NOT mapContains(m, 'TLOD'))"
    father_reads = f"if({_READS.format('a')} > 0, {_READS.format('a')}, ifNull(d, %(father_min_depth)s))"
    return f"""if(
        {father_genotyped},
        {father_has_alt}
        AND {father_reads} >= %(father_min_depth)s
        AND (length(a) < 2 OR ifNull(a[2], %(father_min_alt_reads)s) >= %(father_min_alt_reads)s)
        AND if(mapContains(m, 'QUAL'), m['QUAL'], %(father_min_genotyped_quality)s)
            >= %(father_min_genotyped_quality)s
        AND ifNull(q, %(father_min_gq)s) >= %(father_min_gq)s,
        (
            length(a) >= 2
            AND ifNull(a[2], 0) >= %(father_min_alt_reads)s
            AND {_READS.format('a')} >= %(father_min_depth)s
            AND ifNull(a[2], 0) >= %(father_min_vaf)s * {_READS.format('a')}
            AND ifNull({father_quality}, %(father_min_quality)s) >= %(father_min_quality)s
        )
        OR (length(a) < 2 AND {father_has_alt})
    )"""


# A row's calls as ``_father_carries`` reads them.
_FATHER_CALLS = "`calls.sampleId`, `calls.gt`, `calls.ad`, `calls.metrics`, `calls.gq`, `calls.dp`"


def _cfdna_sample_calls(
    entries_table: str, row_filter: str, rules: CfdnaRecurrenceRules, params: dict[str, Any]
) -> str:
    """A subquery with one row per allele and per sample of ``params["carrier_ids"]`` whose
    call carries it, in the ``entries`` rows that ``row_filter`` keeps; it adds the
    thresholds of ``rules`` to ``params``.

    A call carries the allele when it has at least ``rules.min_alt_reads`` alt reads and
    ``rules.min_alt_fraction`` of the reads, or, without allele depths, an alt genotype. A
    per-sample cfDNA callset stores every low-level call, so a read or two that crossed over
    from another sample of the run does not count. Each row holds:

    - ``sample_vaf``: the call's alt reads over all its reads; NULL without allele depths;
    - ``explained``: whether the father of the call's family explains it. He is any sample
      of the family's row outside ``carrier_ids``, and explains the call when his own call
      of the allele is het or hom-alt by ``rules`` (``_father_carries``). His call in another
      representation of the allele (an MNV over it, or its SNVs) is not looked up.

    A family stored under more than one project gives one row.
    """
    params.update(
        {
            "min_alt_reads": int(rules.min_alt_reads),
            "min_alt_fraction": float(rules.min_alt_fraction),
            "maternal_vaf": float(rules.maternal_vaf_boundary),
        }
    )
    has_alt = clickhouse_genotype_condition("gt", ALT_CLASSES, param="gt_alt", params=params)
    father_carries = _father_carries(rules, params)
    call_vaf = (
        f"if(length(ad) >= 2 AND {_READS.format('ad')} > 0, "
        f"ifNull(ad[2], 0) / {_READS.format('ad')}, NULL)"
    )
    return f"""
        SELECT variantId, sample_id, any({call_vaf}) AS sample_vaf, max(father_explains) AS explained
        FROM (
            SELECT
                variantId,
                `calls.sampleId` AS row_samples,
                `calls.gt` AS row_gts,
                `calls.ad` AS row_ads,
                arrayExists(
                    (s, g, a, m, q, d) -> s NOT IN %(carrier_ids)s AND {father_carries},
                    {_FATHER_CALLS}
                ) AS father_explains
            FROM {entries_table}
            WHERE sign = 1 AND {row_filter}
        )
        ARRAY JOIN row_samples AS sample_id, row_gts AS gt, row_ads AS ad
        WHERE sample_id IN %(carrier_ids)s
          AND (
            (
              length(ad) >= 2
              AND ifNull(ad[2], 0) >= %(min_alt_reads)s
              AND ifNull(ad[2], 0) >= %(min_alt_fraction)s * {_READS.format('ad')}
            )
            OR (length(ad) < 2 AND {has_alt})
          )
        GROUP BY variantId, sample_id
    """


@dataclass(slots=True, frozen=True)
class CarrierCallRows:
    """The rows of a monogenic NIPT that a parent's allele can be read from
    (``_carrier_call_condition``): the plasma's call at ``maternal_vaf`` or more, where the
    mother may carry the allele, or an alt call of the father's. The maternal and recessive views
    read their alleles from these alone."""

    plasma_sample_id: str
    father_sample_id: str
    maternal_vaf: float


def _carrier_call_condition(rows: CarrierCallRows, params: dict[str, Any]) -> str:
    """The entry row (alias ``e``) holds a call of ``rows`` (``CarrierCallRows``): the plasma's
    with an alt fraction of ``rows.maternal_vaf`` or more over its own allele depths, or
    without allele depths; or the father's with an alt read or an alt genotype. Of a plasma
    full of low-level calls it leaves out the calls of neither parent, which the maternal list
    and the recessive pairing never read (``nipt_triage.mother_carries``).

    It keeps every row they can read a parent's allele from: the analysis reads the
    plasma's fraction over a split record's restored site depth, never less than its own
    allele depths (``nipt_service.restored_site_depths``), and a father's het or hom-alt class
    needs an alt read or an alt genotype (``nipt_service.derive_father_state``). A row whose
    father's call is read off another record (an MNV over SNVs) is read through that record,
    which holds his call."""
    params.update(
        {
            "carrier_plasma": rows.plasma_sample_id,
            "carrier_father": rows.father_sample_id,
            "carrier_maternal_vaf": float(rows.maternal_vaf),
        }
    )
    father_alt = clickhouse_genotype_condition("gt", ALT_CLASSES, param="carrier_father_gt_alt", params=params)
    reads = _READS.format("ad")
    return (
        "arrayExists((s, gt, ad) -> "
        "(s = %(carrier_plasma)s AND (length(ad) < 2 OR isNull(ad[2]) "
        f"OR ad[2] >= %(carrier_maternal_vaf)s * {reads})) "
        f"OR (s = %(carrier_father)s AND (ifNull(ad[2], 0) > 0 OR {father_alt})), "
        "e.calls.sampleId, e.calls.gt, e.calls.ad)"
    )


async def count_cfdna_recurrence(
    assembly_name: str,
    variant_ids: Sequence[str],
    *,
    carrier_samples: Collection[str],
    father_samples: Collection[str] = (),
    families: Collection[str],
    exclude_family_uuid: str,
    rules: CfdnaRecurrenceRules,
    chunk_size: int = 5_000,
) -> dict[str, CfdnaRecurrence]:
    """How each of ``variant_ids`` recurs in the ``carrier_samples`` outside the family
    (``CfdnaRecurrence``), and in how many other families one of ``father_samples`` carries it
    (``CfdnaRecurrence.fathers``).

    ``carrier_samples`` are sample IDs: the cfDNA samples of the family's assay;
    ``father_samples`` the fathers of the assay's families; ``families`` the UUIDs of the
    families that own those samples (``nipt_artifact_pg.sample_families``), the only families
    whose rows hold their calls: only their rows are read. Each plasma call is read by
    ``rules`` as ``_cfdna_sample_calls`` reads it: whether it carries the allele, its allele
    fraction and whether that family's father explains it; each father's call as
    ``_father_carries`` reads it. A family stored under more than one project counts once.
    Variants nobody else carries are not listed.
    """
    other_families = tuple(sorted(set(families) - {exclude_family_uuid}))
    if not assembly_name or not variant_ids or not carrier_samples or not other_families:
        return {}
    entries_table = _small_table_name(assembly_name, "entries")
    carrier_ids = tuple(sorted(carrier_samples))
    counts: dict[str, CfdnaRecurrence] = {}
    unique_ids = list(dict.fromkeys(str(value) for value in variant_ids if value))
    for offset in range(0, len(unique_ids), chunk_size):
        params: dict[str, Any] = {
            "variant_ids": tuple(unique_ids[offset : offset + chunk_size]),
            "carrier_ids": carrier_ids,
            "families": other_families,
        }
        sample_calls = _cfdna_sample_calls(
            entries_table,
            "family_guid IN %(families)s AND variantId IN %(variant_ids)s",
            rules,
            params,
        )
        rows = await _execute_clickhouse(
            f"""
            SELECT
                variantId,
                count() AS carriers,
                countIf(isNotNull(sample_vaf) AND sample_vaf >= %(maternal_vaf)s) AS maternal,
                countIf(isNotNull(sample_vaf) AND sample_vaf < %(maternal_vaf)s AND explained)
                    AS paternal_low_vaf,
                countIf({_UNEXPLAINED_LOW_VAF}) AS unexplained_low_vaf,
                medianExactIf(sample_vaf, {_UNEXPLAINED_LOW_VAF}) AS unexplained_median_vaf
            FROM ({sample_calls})
            GROUP BY variantId
            """,
            params,
        )
        fathers = await _count_other_fathers(entries_table, father_samples, rules, params) if father_samples else {}
        for variant_id, carriers, maternal, paternal, unexplained, median_vaf in rows:
            median = float(median_vaf) if median_vaf is not None else None
            counts[str(variant_id)] = CfdnaRecurrence(
                carriers=int(carriers or 0),
                maternal=int(maternal or 0),
                paternal_low_vaf=int(paternal or 0),
                unexplained_low_vaf=int(unexplained or 0),
                unexplained_median_vaf=median if median is not None and not math.isnan(median) else None,
                fathers=fathers.pop(str(variant_id), 0),
            )
        counts.update({variant_id: CfdnaRecurrence(fathers=count) for variant_id, count in fathers.items()})
    return counts


async def _count_other_fathers(
    entries_table: str, father_samples: Collection[str], rules: CfdnaRecurrenceRules, params: dict[str, Any]
) -> dict[str, int]:
    """By variant ID, how many of the families ``params["families"]`` hold a call of one of
    ``father_samples`` that carries it (``_father_carries``), among ``params["variant_ids"]``;
    a variant no father there carries is not listed."""
    params = {**params, "father_ids": tuple(sorted(father_samples))}
    father_carries = _father_carries(rules, params)
    rows = await _execute_clickhouse(
        f"""
        SELECT variantId, uniqExact(family_guid)
        FROM {entries_table}
        WHERE sign = 1
          AND family_guid IN %(families)s
          AND variantId IN %(variant_ids)s
          AND arrayExists((s, g, a, m, q, d) -> s IN %(father_ids)s AND {father_carries}, {_FATHER_CALLS})
        GROUP BY variantId
        """,
        params,
    )
    return {str(variant_id): int(count or 0) for variant_id, count in rows}


async def fetch_recurrent_artifact_candidates(
    assembly_name: str,
    *,
    clinvar_coga: ClinvarCogaRead,
    carrier_samples: Collection[str],
    families: Collection[str],
    rules: CfdnaRecurrenceRules,
    min_unexplained_samples: int,
    limit: int = 100_000,
) -> list[tuple[str, int]]:
    """The alleles that are an unexplained low-VAF call in at least
    ``min_unexplained_samples`` of ``carrier_samples``, the artifact list's auto-seed
    candidates, as ``(variant_id, unexplained_samples)`` pairs, most recurrent first.

    ``carrier_samples`` are the cfDNA samples of an assay; every family's calls count, read in
    the rows of ``families``, the UUIDs of the families that own those samples
    (``nipt_artifact_pg.sample_families``), the only rows that hold their calls.
    Each call is read by ``rules`` as ``_cfdna_sample_calls`` reads it, and only a call
    below the maternal boundary that its family's father does not explain counts
    (``CfdnaRecurrence.unexplained_low_vaf``). A maternal het or the fetus's paternal
    allele is no sign of an artefact, and a polymorphism of 1 to 5% is one in many plasmas, so a
    count of every carrier would reach any threshold as the database grows and list the
    paternal sites the fetal fraction is read from.

    Never listed, whatever its count:

    - a variant flagged at import as more than 5% frequent in gnomAD or TopMed
      (``is_gnomad_gt_5_percent``);
    - a variant whose ClinVar classification in CoGA's release (``clinvar_coga``) is
      pathogenic or likely pathogenic (``clinvar_strictly_pathogenic``: P and LP, never a
      conflicting record; ``_clinvar_protected``). A familial founder variant recurs in a
      disease-focused panel below 5%, and is the last thing an artifact list may hold.
    """
    if not assembly_name or min_unexplained_samples < 1 or not carrier_samples or not families:
        return []
    params: dict[str, Any] = {
        "carrier_ids": tuple(sorted(carrier_samples)),
        "families": tuple(sorted(families)),
        "min_samples": int(min_unexplained_samples),
        "limit": int(limit),
    }
    sample_calls = _cfdna_sample_calls(
        _small_table_name(assembly_name, "entries"),
        "family_guid IN %(families)s AND NOT is_gnomad_gt_5_percent "
        "AND arrayExists(s -> s IN %(carrier_ids)s, `calls.sampleId`)",
        rules,
        params,
    )
    rows = await _execute_clickhouse(
        f"""
        SELECT variantId, countIf({_UNEXPLAINED_LOW_VAF}) AS unexplained
        FROM ({sample_calls})
        GROUP BY variantId
        HAVING unexplained >= %(min_samples)s
        ORDER BY unexplained DESC, variantId
        LIMIT %(limit)s
        """,
        params,
    )
    # Each candidate's ClinVar, read in CoGA's release by the Python reading rather than a second
    # copy of it in SQL.
    variant_ids = [str(variant_id) for variant_id, _count in rows]
    protected = await _clinvar_protected(clinvar_coga, variant_ids)
    return [
        (str(variant_id), int(unexplained or 0))
        for variant_id, unexplained in rows
        if str(variant_id) not in protected
    ]


async def _clinvar_protected(read: ClinvarCogaRead, variant_ids: Sequence[str]) -> set[str]:
    """The variants of ``variant_ids`` that ClinVar calls pathogenic or likely pathogenic
    (``clinvar_strictly_pathogenic``): their classification in CoGA's release ``read``; a
    variant the release does not hold has none."""
    coga = await clinvar_coga_by_variant_id(read, variant_ids)
    return {
        variant_id
        for variant_id in variant_ids
        if clinvar_strictly_pathogenic([clinvar_classification(coga.get(variant_id))])
    }


async def count_other_cfdna_samples(
    assembly_name: str,
    *,
    carrier_samples: Collection[str],
    exclude_family_uuid: str,
) -> int:
    """How many of ``carrier_samples`` outside the family have a call on the assembly: the
    samples ``count_cfdna_recurrence`` reads, whether or not they cover a given site."""
    if not assembly_name or not carrier_samples:
        return 0
    rows = await _execute_clickhouse(
        f"""
        SELECT uniqExact(sample_id)
        FROM {_small_table_name(assembly_name, 'family_sample_variant_summary')}
        WHERE sample_id IN %(carrier_ids)s
          AND family_guid != %(family_guid)s
          AND non_ref_count > 0
        """,
        {"carrier_ids": tuple(sorted(carrier_samples)), "family_guid": exclude_family_uuid},
    )
    return int(rows[0][0] or 0) if rows else 0


async def fetch_artifact_protection_flags(
    assembly_name: str,
    variant_ids: Sequence[str],
    *,
    clinvar_coga: ClinvarCogaRead,
    common_af: float = 0.05,
    chunk_size: int = 5_000,
) -> dict[str, str]:
    """The variants of ``variant_ids`` an artifact list may never hold, with the reason:
    ``clinvar`` (ClinVar calls it (likely) pathogenic in CoGA's release: ``_clinvar_protected``)
    or ``common`` (a gnomAD or TopMed frequency above ``common_af`` in any of its annotations on
    the assembly, the auto-seed's ``is_gnomad_gt_5_percent``). A variant no family on the
    assembly carries has no annotation here: it is listed unless CoGA's release holds it
    (likely) pathogenic."""
    if not assembly_name or not variant_ids:
        return {}
    population_afs = await _pooled_population_afs(assembly_name, variant_ids, chunk_size=chunk_size)
    protected = await _clinvar_protected(clinvar_coga, [str(value) for value in variant_ids])
    flags: dict[str, str] = {variant_id: "clinvar" for variant_id in protected}
    for variant_id, population_af in population_afs.items():
        if variant_id not in flags and population_af > common_af:
            flags[variant_id] = "common"
    return flags


async def _pooled_population_afs(
    assembly_name: str,
    variant_ids: Sequence[str],
    *,
    chunk_size: int = 5_000,
) -> dict[str, float]:
    """Each of ``variant_ids``' highest population frequency over all its annotations on the
    assembly (gnomAD, its exomes, genomes and popmax, TopMed; 0 without one), from
    ``variants/annotation_index``: every annotation version and annotation set, of whichever
    family's import. A variant no family on the assembly carries has none and is left out.

    The index is read by its sort key, at the chromosomes and positions where these ids can
    be stored (``small_variant_loci``), and the rows of these ids are kept there: the rows
    a read of the whole index by id keeps, without reading every variant of the cohort."""
    pooled: dict[str, float] = {}
    unique_ids = list(dict.fromkeys(str(value) for value in variant_ids if value))
    annotation_index = _small_table_name(assembly_name, "variants/annotation_index")
    for offset in range(0, len(unique_ids), chunk_size):
        chunk = unique_ids[offset : offset + chunk_size]
        loci = sorted({locus for variant_id in chunk for locus in small_variant_loci(variant_id)})
        if not loci:
            continue
        rows = await _execute_clickhouse(
            f"""
            SELECT
                variantId,
                max(greatest(
                    ifNull(max_gnomad_af, 0), ifNull(max_gnomad_exomes_af, 0),
                    ifNull(max_gnomad_genomes_af, 0), ifNull(max_gnomad_popmax_af, 0),
                    ifNull(max_topmed_af, 0)
                )) AS population_af
            FROM {annotation_index}
            WHERE (chrom, pos) IN %(loci)s
              AND variantId IN %(variant_ids)s
            GROUP BY variantId
            """,
            {"loci": tuple(loci), "variant_ids": tuple(chunk)},
        )
        for variant_id, population_af in rows:
            pooled[str(variant_id)] = float(population_af or 0)
    return pooled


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
) -> None:
    """Flag small variants whose gene is also hit by a structural variant (best-effort)."""
    try:
        await _ensure_family_sv_gene_index(session, context)
        genes: set[str] = set()
        for variant in variants:
            genes.update(_variant_gene_keys(variant))
        second_hits = await get_sv_second_hits(
            session, family_uuid=context.family_uuid, gene_symbols=genes
        )
        if not second_hits:
            return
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
    except Exception:  # the second-hit overlay must never break the page
        logger.warning("SV second-hit overlay failed for family %s", context.family_uuid, exc_info=True)


async def _hydrate_small_variant_outs(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    variants: Sequence[VariantOut],
) -> None:
    if not variants:
        return
    await _attach_sv_second_hits(session, context=context, variants=variants)

    review_map = await get_small_variant_review_map(
        session,
        family_uuid=context.family_uuid,
        scope=context.scope,
        variant_ids=[str(variant.id) for variant in variants],
    )
    for variant in variants:
        variant.review = review_map.get(str(variant.id))

    try:
        internal_map = await _fetch_internal_cohort_map(
            context, [str(variant.id) for variant in variants]
        )
    except Exception:  # noqa: BLE001  # pragma: no cover - internal frequency is best-effort
        internal_map = {}
    for variant in variants:
        variant.internal_cohort = internal_map.get(str(variant.id))

    penetrance_genes = await gene_penetrance_of(session, (variant.gene for variant in variants))
    for variant in variants:
        variant.gene_incomplete_penetrance = penetrance_genes.get((variant.gene or "").upper())

    metric_map = await _fetch_gene_constraint_metric_map(session, variants, assembly_id=context.assembly_id)
    for variant in variants:
        metrics = metric_map.get(str(variant.id))
        if not metrics:
            continue
        if variant.gene_pli is None:
            variant.gene_pli = metrics.get("gene_pli")
        if variant.gene_missense_z is None:
            variant.gene_missense_z = metrics.get("gene_missense_z")

    try:
        cytoband_map = await fetch_cytoband_labels(
            session,
            assembly_id=context.assembly_id,
            loci=[
                (str(variant.id), variant.chr, variant.start, variant.end)
                for variant in variants
            ],
        )
    except Exception:  # noqa: BLE001  # pragma: no cover - the band is decoration, never the page
        cytoband_map = {}
    for variant in variants:
        variant.cytoband = cytoband_map.get(str(variant.id))


async def _execute_clickhouse(query: str, params: dict[str, Any]) -> list[tuple[Any, ...]]:
    try:
        return await execute_clickhouse(query, params)
    except ClickHouseError as exc:
        message = str(exc)
        if "UNKNOWN_TABLE" in message or "doesn't exist" in message:
            return []
        # The error is named by its code, not quoted: ClickHouse's text can hold a value it
        # could not convert, a filter value from the request. The parameters are named only.
        logger.error(
            "ClickHouse variant query failed: %s | params=%s | query=%s",
            describe_error(exc),
            sorted(params.keys()),
            " ".join(query.split()),
        )
        lowered = message.lower()
        if any(marker in lowered for marker in _CLICKHOUSE_QUERY_TOO_HEAVY_MARKERS):
            raise HTTPException(
                status_code=422,
                detail=(
                    "This filter combination matches too many variants to evaluate. "
                    "Narrow the search with a region, gene, or stricter frequency/impact "
                    "thresholds and try again."
                ),
            ) from exc
        raise


async def _count_small_variant_rows_bounded(
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    *,
    count_limit: int = _SMALL_COUNT_LIMIT,
    panel_constraints: PanelFilterConstraints | None = None,
    include_variant_ids: Sequence[str] | None = None,
    exclude_variant_ids: Sequence[str] = (),
    include_regions: Sequence[Region] = (),
    exclude_regions: Sequence[Region] = (),
    exclude_gene_regions: Sequence[Region] = (),
    exclude_gene_terms: Sequence[str] = (),
) -> tuple[int, bool]:
    if not context.assembly_name:
        return 0, False
    entries_table = _small_table_name(context.assembly_name, "entries")
    where_clauses, params = _small_query_filter_parts(
        context,
        filters,
        panel_constraints=panel_constraints,
        include_variant_ids=include_variant_ids,
        exclude_variant_ids=exclude_variant_ids,
        include_regions=include_regions,
        exclude_regions=exclude_regions,
        exclude_gene_regions=exclude_gene_regions,
        exclude_gene_terms=exclude_gene_terms,
        exclude_imputed=True,
    )
    params["count_limit"] = max(int(count_limit), 1)
    rows = await _execute_clickhouse(
        f"""
        SELECT count()
        FROM (
            SELECT e.key
            FROM {entries_table} AS e
            WHERE {' AND '.join(where_clauses)}
            GROUP BY e.key
            LIMIT %(count_limit)s
        )
        """,
        params,
    )
    count = int(rows[0][0] or 0) if rows else 0
    return count, count >= params["count_limit"]


# How many annotation sets one query of their stored rows (their details, their transcripts)
# asks after. Their keys and hashes are written into the query, and ClickHouse refuses a query
# longer than its max_query_size (CLICKHOUSE_MAX_QUERY_SIZE, 16 MiB): a few hundred thousand
# sets would pass it.
_ANNOTATION_SET_CHUNK = 2_000


def _annotation_set_identity(record: SmallVariantRecord) -> _AnnotationSetIdentity | None:
    return annotation_set_identity(record.variant_key, record.annotation_version, record.annotation_set_hash)


def _annotation_set_params(chunk: Sequence[_AnnotationSetIdentity]) -> dict[str, Any]:
    """The parameters a query of ``chunk``'s stored rows selects them by: ``set_keys``,
    ``set_versions`` and ``set_hashes``. Their product can name a set not in ``chunk``, which
    the reader looks past."""
    return {
        "set_keys": tuple(dict.fromkeys(key for key, _version, _set_hash in chunk)),
        "set_versions": tuple(dict.fromkeys(version for _key, version, _set_hash in chunk)),
        "set_hashes": tuple(dict.fromkeys(set_hash for _key, _version, set_hash in chunk)),
    }


async def _fetch_small_variant_detail_map(
    assembly_name: str,
    identities: Iterable[_AnnotationSetIdentity],
) -> dict[_AnnotationSetIdentity, dict[str, Any]]:
    """The stored details (rsID, annotations) of each annotation set, ``_ANNOTATION_SET_CHUNK``
    sets per query."""
    details_table = _small_table_name(assembly_name, "variants/details")
    details: dict[_AnnotationSetIdentity, dict[str, Any]] = {}
    for chunk in batched(dict.fromkeys(identities), _ANNOTATION_SET_CHUNK):
        rows = await _execute_clickhouse(
            f"""
            SELECT
                key,
                annotation_version,
                annotationSetHash,
                any(rsid) AS rsid,
                any(annotationsJson) AS annotations_json
            FROM {details_table}
            WHERE key IN %(set_keys)s
              AND annotation_version IN %(set_versions)s
              AND annotationSetHash IN %(set_hashes)s
            GROUP BY key, annotation_version, annotationSetHash
            """,
            _annotation_set_params(chunk),
        )
        for key, annotation_version, annotation_set_hash, rsid, annotations_json in rows:
            parsed_key = field_int(key)
            parsed_annotation_set_hash = field_int(annotation_set_hash)
            if parsed_key is None or parsed_annotation_set_hash is None:
                continue
            details[(parsed_key, str(annotation_version or "current"), parsed_annotation_set_hash)] = {
                "rsid": rsid,
                "annotations_json": annotations_json,
            }
    return details


def _stored_rsid(value: Any) -> str | None:
    return str(value) if value not in (None, "") else None


async def annotate_small_variant_records(
    context: FamilyMetadataContext, records: Sequence[SmallVariantRecord]
) -> list[SmallVariantRecord]:
    """``records`` read without their annotation (``_fetch_small_variant_rows(annotated=False)``)
    with it: each with its stored annotation set's transcripts, and its rsID where its entry
    holds none. A record without a stored set keeps none, as an annotated read reads it."""
    if not context.assembly_name:
        return list(records)
    identities = [_annotation_set_identity(record) for record in records]
    details = await _fetch_small_variant_detail_map(
        context.assembly_name, (identity for identity in identities if identity is not None)
    )
    annotated: list[SmallVariantRecord] = []
    for record, identity in zip(records, identities, strict=True):
        detail = details.get(identity, {}) if identity is not None else {}
        annotated.append(
            replace(
                record,
                rsid=record.rsid or _stored_rsid(detail.get("rsid")),
                annotations=_stored_set_annotations(detail),
            )
        )
    return annotated


async def _family_has_small_variants(context: FamilyMetadataContext) -> bool:
    """Cheap presence probe for the family dashboard.

    Filters on the indexed ``family_guid`` (and ``project_guid``) column with
    ``LIMIT 1`` — the canonical per-family key, the same one
    ``family_variant_summary`` is keyed by. The paginated query instead filters
    by ``hasAny(calls.sampleId, …)`` membership, which can't use that index and
    scans the table; for a yes/no presence check that scan is wasted. This answers
    "does this family have small-variant data?" in a few ms: of the analysis the family is read
    for, the other analyses' callsets left out (``context.scope``).
    """
    if not context.assembly_name:
        return False
    entries_table = _small_table_name(context.assembly_name, "entries")
    where_clauses = ["family_guid = %(family_guid)s", "sign = 1"]
    params: dict[str, Any] = {"family_guid": context.family_uuid}
    if context.project_ids:
        where_clauses.append("project_guid IN %(project_ids)s")
        params["project_ids"] = tuple(context.project_ids)
    where_clauses.extend(
        left_out_source_clauses(context.scope.left_out_sources("small_variants"), params, column="source")
    )
    rows = await _execute_clickhouse(
        f"SELECT 1 FROM {entries_table} WHERE {' AND '.join(where_clauses)} LIMIT 1",
        params,
    )
    return bool(rows)


async def _family_has_structural_variants(context: FamilyMetadataContext) -> bool:
    """Cheap structural-variant presence probe (see :func:`_family_has_small_variants`), of the
    analysis the family's SV list reads."""
    if not context.assembly_name:
        return False
    entries_table = _structural_table_name(context.assembly_name, "entries")
    where_clauses = ["family_guid = %(family_guid)s", "sign = 1"]
    params: dict[str, Any] = {"family_guid": context.family_uuid}
    if context.project_ids:
        where_clauses.append("project_guid IN %(project_ids)s")
        params["project_ids"] = tuple(context.project_ids)
    where_clauses.extend(
        left_out_source_clauses(context.scope.left_out_sources("structural_variants"), params, column="source")
    )
    rows = await _execute_clickhouse(
        f"SELECT 1 FROM {entries_table} WHERE {' AND '.join(where_clauses)} LIMIT 1",
        params,
    )
    return bool(rows)


async def _fetch_structural_variant_summary(
    context: FamilyMetadataContext,
    filters: StructuralVariantQueryFilters,
    recurrent_keys: Collection[int] = (),
) -> tuple[int, dict[str, dict[str, int]]]:
    if not context.assembly_name:
        return 0, {}
    entries_table = _structural_table_name(context.assembly_name, "entries")
    where_clauses, params = _structural_variant_where_clauses(context, filters, recurrent_keys=recurrent_keys)
    rows = await _execute_clickhouse(
        f"""
        SELECT sv_type, source_value, count()
        FROM (
            SELECT
                any(e.svType) AS sv_type,
                any(e.source) AS source_value
            FROM {entries_table} AS e
            WHERE {' AND '.join(where_clauses)}
            GROUP BY e.key, e.variantId
        )
        GROUP BY sv_type, source_value
        """,
        params,
    )
    summary: dict[str, dict[str, int]] = {}
    total = 0
    for sv_type, source, count in rows:
        count_int = int(count or 0)
        total += count_int
        type_key = str(sv_type or "")
        source_key = str(source or "")
        summary.setdefault(type_key, {})[source_key] = count_int
    return total, summary


async def _kept_small_variant_summary_rows(
    context: FamilyMetadataContext, assembly_name: str, table: str, columns: str, tail: str
) -> list[tuple[Any, ...]]:
    """``columns`` of the family's kept summary ``table`` over the projects it is read in; none
    for a family read in no project."""
    if not context.project_ids:
        return []
    return await _execute_clickhouse(
        f"""
        SELECT {columns}
        FROM {_small_table_name(assembly_name, table)}
        WHERE family_guid = %(family_guid)s
          AND project_guid IN %(project_ids)s
        {tail}
        """,
        {"family_guid": context.family_uuid, "project_ids": tuple(context.project_ids)},
    )


async def _live_small_variant_summary_rows(
    context: FamilyMetadataContext,
    assembly_name: str,
    columns: str,
    *,
    array_join: str = "",
    group_by: str = "",
    params: dict[str, Any] | None = None,
) -> list[tuple[Any, ...]]:
    """``columns`` counted from the family's entries as the kept summaries count them: every
    callset but the imputed ones (``refresh_family_small_variant_summaries``)."""
    where_clauses = ["family_guid = %(family_guid)s", "sign = 1", "lowerUTF8(source) NOT IN %(imputed_sources)s"]
    params = {
        **(params or {}),
        "family_guid": context.family_uuid,
        "imputed_sources": tuple(IMPUTED_SMALL_VARIANT_SOURCES),
    }
    if context.project_ids:
        where_clauses.append("project_guid IN %(project_ids)s")
        params["project_ids"] = tuple(context.project_ids)
    return await _execute_clickhouse(
        f"""
        SELECT {columns}
        FROM {_small_table_name(assembly_name, 'entries')}
        {array_join}
        WHERE {' AND '.join(where_clauses)}
        {group_by}
        """,
        params,
    )


async def _fetch_small_variant_summary(
    context: FamilyMetadataContext,
) -> SmallVariantSummaryOut | None:
    """The family's counts of its small variants. They count every callset of the family: a
    reading of one of several analyses (``context.scope`` leaving another's callsets out) gets
    none, as they are not its own counts.

    They are read from the kept summaries (``family_variant_summary``,
    ``family_sample_variant_summary``), which every write of the family's entries rebuilds for
    each of its projects (``refresh_family_small_variant_summaries``). The family's rows are
    the same in each project it is linked to (every write and every project link stores the
    same rows under each), so the projects' summaries hold the same counts: the largest of
    each count is taken, never their sum. Only a family with no summary row in its projects is
    counted live from its entries."""
    assembly_name = context.assembly_name
    if not assembly_name or context.scope.left_out_sources("small_variants"):
        return None

    family_rows = await _kept_small_variant_summary_rows(
        context,
        assembly_name,
        "family_variant_summary",
        "max(total_variants), max(snv_count), max(indel_count)",
        "HAVING count() > 0",
    ) or await _live_small_variant_summary_rows(
        context,
        assembly_name,
        """
        countDistinct(key) AS total_variants,
        countDistinctIf(key, length(ref) = 1 AND length(alt) = 1) AS snv_count,
        countDistinctIf(key, NOT (length(ref) = 1 AND length(alt) = 1)) AS indel_count
        """,
    )
    total_variants, snv_count, indel_count = family_rows[0] if family_rows else (0, 0, 0)
    family_variant_summary = SmallVariantSummaryOut(
        total_variants=int(total_variants or 0),
        snv_count=int(snv_count or 0),
        indel_count=int(indel_count or 0),
    )

    sample_rows = await _kept_small_variant_summary_rows(
        context,
        assembly_name,
        "family_sample_variant_summary",
        "sample_id, max(non_ref_count), max(het_count), max(hom_alt_count)",
        "GROUP BY sample_id ORDER BY sample_id",
    )
    if not sample_rows:
        params: dict[str, Any] = {}
        is_alt = clickhouse_genotype_condition("gt", ALT_CLASSES, param="gt_alt", params=params)
        is_het = clickhouse_genotype_condition("gt", {HET}, param="gt_het", params=params)
        is_hom = clickhouse_genotype_condition("gt", {HOM_ALT}, param="gt_hom", params=params)
        sample_rows = await _live_small_variant_summary_rows(
            context,
            assembly_name,
            f"""
            sample_id,
            countDistinctIf(key, {is_alt}) AS non_ref_count,
            countDistinctIf(key, {is_het}) AS het_count,
            countDistinctIf(key, {is_hom}) AS hom_alt_count
            """,
            array_join="ARRAY JOIN `calls.sampleId` AS sample_id, `calls.gt` AS gt",
            group_by="GROUP BY sample_id ORDER BY sample_id",
            params=params,
        )

    sample_counts_by_name: dict[str, SmallVariantSampleSummaryOut] = {}
    for stored_sample_id, non_ref_count, het_count, hom_alt_count in sample_rows:
        sample_name = _stored_sample_id(stored_sample_id)
        if not sample_name or sample_name not in context.sample_name_to_uuid:
            continue
        sample_counts_by_name[sample_name] = SmallVariantSampleSummaryOut(
            sample_id=sample_name,
            non_ref_count=int(non_ref_count or 0),
            het_count=int(het_count or 0),
            hom_alt_count=int(hom_alt_count or 0),
        )

    ordered_sample_counts: list[SmallVariantSampleSummaryOut] = []
    for row in context.sample_rows:
        sample_name = str(row.get("sample_id") or "").strip()
        sample_summary = sample_counts_by_name.pop(sample_name, None)
        if sample_summary is not None:
            ordered_sample_counts.append(sample_summary)
    ordered_sample_counts.extend(sorted(sample_counts_by_name.values(), key=lambda item: item.sample_id))
    family_variant_summary.sample_counts = ordered_sample_counts
    return family_variant_summary


async def kept_family_small_variant_total(context: FamilyMetadataContext) -> int:
    """The family's count of its small variants as its kept summary holds it (as
    :func:`_fetch_small_variant_summary` reads it), never counted from its entries: 0 for a
    family with no summary row, which no write has left with small variants. A family read in
    no project keeps its rows under ``unassigned``."""
    if not context.assembly_name:
        return 0
    rows = await _kept_small_variant_summary_rows(
        replace(context, project_ids=_normalized_project_ids(context.project_ids)),
        context.assembly_name,
        "family_variant_summary",
        "max(total_variants)",
        "HAVING count() > 0",
    )
    return int(rows[0][0] or 0) if rows else 0


def _drained(rows: list[tuple[Any, ...]]) -> Iterator[tuple[Any, ...]]:
    """``rows`` in their order, each taken out of the list as it is read (``rows`` is left
    empty): the records built from a whole callset's rows (a plasma's every low-level call) are
    never held beside all of them."""
    rows.reverse()
    while rows:
        yield rows.pop()


async def _fetch_small_variant_rows(
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    *,
    limit: int | None = None,
    offset: int = 0,
    panel_constraints: PanelFilterConstraints | None = None,
    include_variant_ids: Sequence[str] | None = None,
    exclude_variant_ids: Sequence[str] = (),
    include_regions: Sequence[Region] = (),
    exclude_regions: Sequence[Region] = (),
    exclude_gene_regions: Sequence[Region] = (),
    exclude_gene_terms: Sequence[str] = (),
    segregation_flags: bool = False,
    carrier_calls: CarrierCallRows | None = None,
    diagnostic_bound: DiagnosticBound | None = None,
    annotated: bool = True,
    sort: ListSort[SmallVariantSortColumn] | None = None,
) -> list[SmallVariantRecord]:
    """The family's small-variant rows the search's ``filters`` and scope keep, one per key, in
    position order (descending for a descending ``sort``).

    With ``segregation_flags``, each record also says which single-variant inheritance modes
    it fits (``SmallVariantRecord.segregation``), as the SQL decides them for the inheritance
    filter (``_small_segregation_flag_columns``): what the ranking's segregation and the
    paired searches read. With ``carrier_calls``, only the rows a monogenic NIPT's parent's
    allele can be read from (``_carrier_call_condition``); with ``diagnostic_bound``, only the
    rows its locked diagnostic criteria can keep (``nipt_diagnostic_bound``).

    Without ``annotated``, the records hold their calls and their entries' columns but not
    their annotation (``annotate_small_variant_records`` reads it for those that need it): a
    read of a whole callset whose reader looks at the calls, which a plasma's every low-level
    call makes a million rows or more."""
    if not context.assembly_name:
        return []
    entries_table = _small_table_name(context.assembly_name, "entries")
    where_clauses, params = _small_query_filter_parts(
        context,
        filters,
        panel_constraints=panel_constraints,
        include_variant_ids=include_variant_ids,
        exclude_variant_ids=exclude_variant_ids,
        include_regions=include_regions,
        exclude_regions=exclude_regions,
        exclude_gene_regions=exclude_gene_regions,
        exclude_gene_terms=exclude_gene_terms,
        exclude_imputed=True,
    )
    if carrier_calls is not None:
        # First, so the transcript filters run on the rows it keeps alone.
        where_clauses.insert(0, _carrier_call_condition(carrier_calls, params))
    if diagnostic_bound is not None:
        where_clauses.append(diagnostic_bound_condition(context, filters, diagnostic_bound, params))
    flag_columns: list[str] = []
    if segregation_flags:
        flag_columns, flag_params = _small_segregation_flag_columns(context)
        _merge_params(params, flag_params)
    rows = await read_small_variant_rows(
        _execute_clickhouse,
        entries_table,
        context,
        where_clauses,
        params,
        flag_columns=flag_columns,
        limit=limit,
        offset=offset,
        sort=sort,
    )
    records: list[SmallVariantRecord] = []
    for row in _drained(rows):
        (
            variant_key,
            variant_id,
            annotation_version,
            annotation_set_hash,
            chrom,
            pos,
            ref,
            alt,
            source,
            rsid,
            entry_filters,
            gene_symbols,
            sample_ids,
            sample_gts,
            sample_gqs,
            sample_dps,
            sample_abs,
            sample_afs,
            sample_ads,
            sample_phase_sets,
            qual,
            sample_filters,
            sample_metrics,
        ) = row[: len(STORED_COLUMNS)]
        segregation = _segregation_flags_from_row(row[len(STORED_COLUMNS) :]) if segregation_flags else None
        calls: list[SmallVariantCall] = []
        sample_id_list = _listify(sample_ids)
        for index, sample_id in enumerate(sample_id_list):
            sample_name = _stored_sample_id(sample_id)
            if not sample_name or sample_name not in context.sample_name_to_uuid:
                continue
            af_values = _float_list(_indexed(sample_afs, index))
            ab_value = _coerce_float(_indexed(sample_abs, index))
            if not af_values and ab_value is not None:
                af_values = [ab_value]
            calls.append(
                SmallVariantCall(
                    sample=sample_name,
                    gt=_normalize_gt(_indexed(sample_gts, index)),
                    gq=_coerce_float(_indexed(sample_gqs, index)),
                    dp=field_int(_indexed(sample_dps, index)),
                    af=af_values,
                    ad=_int_list(_indexed(sample_ads, index)),
                    ps=field_int(_indexed(sample_phase_sets, index)),
                    filters=_string_list(_indexed(sample_filters, index) or []),
                    metrics=_call_metrics(_indexed(sample_metrics, index)),
                )
            )
        if not calls:
            continue
        start = int(pos)
        ref_text = str(ref or "")
        records.append(
            SmallVariantRecord(
                variant_key=field_int(variant_key),
                variant_id=str(variant_id),
                chr=normalize_chromosome(str(chrom)),
                start=start,
                end=start + max(len(ref_text), 1) - 1,
                ref=ref_text,
                alt=str(alt or ""),
                source=str(source) if source is not None else None,
                rsid=_stored_rsid(rsid),
                filters=_string_list(entry_filters),
                gene_symbols=_string_list(gene_symbols),
                annotations=[],
                calls=calls,
                qual=_coerce_float(qual),
                segregation=segregation,
                annotation_version=str(annotation_version or "current"),
                annotation_set_hash=field_int(annotation_set_hash),
            )
        )
    return await annotate_small_variant_records(context, records) if annotated else records


def _merge_params(target: dict[str, Any], source: dict[str, Any]) -> None:
    """Bind ``source``'s query parameters in ``target``: a name bound already to another value
    is a builder's mistake, which would silently change the other's condition."""
    for name, value in source.items():
        if name in target and target[name] != value:
            raise ValueError(f"query parameter {name!r} is bound twice")
        target[name] = value


def _segregation_flags_from_row(values: Sequence[Any]) -> SmallSegregationFlags:
    """The segregation flag columns of a fetched row, in ``_SEGREGATION_FLAG_MODES`` order:
    each a 0 or a 1, never read as a missing answer."""
    flags = []
    for value in values:
        if value not in (0, 1):
            raise ValueError(f"a segregation flag column read {value!r}")
        flags.append(bool(value))
    if len(flags) != len(_SEGREGATION_FLAG_MODES):
        raise ValueError("a row lacks its segregation flag columns")
    de_novo_dominant, dominant_incomplete_penetrance, recessive_homozygous, x_linked = flags
    return SmallSegregationFlags(
        de_novo_dominant=de_novo_dominant,
        dominant_incomplete_penetrance=dominant_incomplete_penetrance,
        recessive_homozygous=recessive_homozygous,
        x_linked=x_linked,
    )


async def _filter_transcript_matches(
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters | None,
    records: Sequence[SmallVariantRecord],
) -> dict[_AnnotationSetIdentity, frozenset[int]] | None:
    """Which stored transcripts of ``records`` the search's annotation filters hold on, as
    the SQL decides it: the stored rows the search's own per-transcript condition keeps
    (``_small_annotation_filter_condition``), each by its hash (``annotationHash``), per
    annotation set. None when the search asks nothing of a transcript. The one definition
    of the filters names the transcript a variant shows.

    The ClinVar P/LP override is the allele's, not a transcript's (``_clinvar_override``): a
    pathogenic variant of HIGH impact on a second transcript names that transcript in a
    HIGH-impact search, and one the override alone keeps (a pathogenic synonymous variant) names
    none and shows its primary transcript."""
    if filters is None or not context.assembly_name:
        return None
    condition_params: dict[str, Any] = {}
    condition = _small_annotation_filter_condition(filters, params=condition_params)
    if condition is None:
        return None
    # Each set with its variant's position: the transcript rows are sorted by position before
    # the key, and a variant's rows are stored at its own position, so the positions let the
    # sort key narrow the read to the page's variants.
    positions = {
        identity: record.start
        for record in records
        if (identity := _annotation_set_identity(record)) is not None
    }
    table = _small_table_name(context.assembly_name, "variants/annotations")
    matches: dict[_AnnotationSetIdentity, frozenset[int]] = {}
    for chunk in batched(positions, _ANNOTATION_SET_CHUNK):
        params = _annotation_set_params(chunk)
        params["set_positions"] = tuple(dict.fromkeys(positions[identity] for identity in chunk))
        _merge_params(params, condition_params)
        rows = await _execute_clickhouse(
            f"""
            SELECT a.key, a.annotation_version, a.annotationSetHash, groupUniqArray(a.annotationHash)
            FROM {table} AS a
            WHERE a.key IN %(set_keys)s
              AND a.annotation_version IN %(set_versions)s
              AND a.annotationSetHash IN %(set_hashes)s
              AND a.pos IN %(set_positions)s
              AND ({condition})
            GROUP BY a.key, a.annotation_version, a.annotationSetHash
            """,
            params,
        )
        wanted = set(chunk)
        for key, version, set_hash, hashes in rows:
            identity = (int(key), str(version or "current"), int(set_hash))
            if identity in wanted:
                matches[identity] = frozenset(int(value) for value in hashes)
    return matches


def _matched_annotation_hashes(
    matches: dict[_AnnotationSetIdentity, frozenset[int]] | None,
    record: SmallVariantRecord,
) -> frozenset[int] | None:
    """The hashes of ``record``'s transcripts the filters held on; None when they ask nothing
    of a transcript."""
    if matches is None:
        return None
    identity = _annotation_set_identity(record)
    return matches.get(identity, frozenset()) if identity is not None else frozenset()


async def _small_variant_outs(
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters | None,
    records: Sequence[SmallVariantRecord],
) -> list[VariantOut]:
    """``records`` as the API serves them, each naming the transcript the search's
    annotation filters held on when its primary one does not, as the SQL decides
    it: one query for the page."""
    matches = await _filter_transcript_matches(context, filters, records)
    return [
        _small_variant_out(
            record,
            assembly_name=context.assembly_name,
            filter_annotation_hashes=_matched_annotation_hashes(matches, record),
        )
        for record in records
    ]


async def fetch_imputed_phased_genotypes(
    context: FamilyMetadataContext,
    *,
    chrom: str,
    start: int,
    end: int,
    limit: int,
    source: str | None = "glimpse2",
) -> list[tuple[int, str, str, list[str], list[str]]]:
    """Lean, family-scoped fetch of variant positions, the ref/alt alleles, and
    the per-sample genotype strings in a region — no annotation hydration, so it
    stays cheap even for tens of thousands of sites. Used by the phased-marker
    parent-of-origin computation and relative haplotype colouring (``source=glimpse2``,
    phased ``0|1``). Sample-integrity QC reads :func:`fetch_genotype_site_sample`
    instead: the first sites of a region are not a sample of the genome. Pass
    ``source=None`` to read across all callsets. Each row is
    ``(pos, ref, alt, sample_ids, gts)``."""
    if not context.assembly_name:
        return []
    filters = SmallVariantQueryFilters(
        page=1,
        page_size=1,
        chromosome=chrom,
        start=start,
        end=end,
        source=source,
        overlap=True,
    )
    where_clauses, params = _small_query_filter_parts(context, filters)
    entries_table = _small_table_name(context.assembly_name, "entries")
    query = f"""
        SELECT e.pos AS pos, e.ref AS ref, e.alt AS alt,
               e.calls.sampleId AS sample_ids, e.calls.gt AS sample_gts
        FROM {entries_table} AS e
        WHERE {' AND '.join(where_clauses)}
        -- e.key is a unique per-variant tiebreaker so the LIMIT cutoff selects a fixed
        -- set of sites even when several variants share a position. Without it, ties at
        -- the truncation boundary resolve arbitrarily across executions, and identical
        -- data could show different markers.
        ORDER BY e.pos, e.key
        LIMIT %(phased_limit)s
    """
    params["phased_limit"] = int(limit)
    rows = await _execute_clickhouse(query, params)
    return [
        (int(row[0]), str(row[1]), str(row[2]), [str(s) for s in row[3]], [str(g) for g in row[4]])
        for row in rows
    ]


# The chromosomes a sample-integrity genotype sample spans, as xpos ranks (xpos = rank ×
# 10⁹ + position, so the ranges hold every name of a chromosome: 1, chr1; X, chrX, 23).
GenotypeSampleScope = Literal["autosomes", "chrX"]
_GENOTYPE_SAMPLE_RANKS: dict[GenotypeSampleScope, tuple[str, str]] = {
    "autosomes": ("1", "22"),
    "chrX": ("X", "X"),
}


async def fetch_genotype_site_sample(
    context: FamilyMetadataContext,
    *,
    scope: GenotypeSampleScope,
    limit: int,
    source: str | None,
) -> list[tuple[str, int, str, str, list[str], list[str]]]:
    """A fixed sample of up to ``limit`` of the family's sites, spread over every chromosome
    of ``scope``, with the per-sample genotype strings: the genotypes of sample-integrity QC.

    ``scope`` is ``"autosomes"`` (1–22) or ``"chrX"``: chrX outside the pseudo-autosomal
    regions, where a male has one copy, or all of chrX on an assembly whose PARs are not
    known. The sample is the sites with the smallest storage keys. A key is a 64-bit digest
    of the assembly and the variant id, unrelated to the position, so the sample spreads over
    the chromosomes as the family's sites do, and identical data gives the identical sample,
    as the signed report's content hash needs. With fewer sites than ``limit``, every site is
    returned. A variant stored more than once (the family linked to two projects, or
    ``source`` matching two callsets) counts once, so a sample can hold fewer sites.
    Only SNVs are sampled: an indel's genotype is called with more error, and every check
    reads the sample as genotypes (the owner's decision of 2026-10-27). A call with a GQ
    below ``MIN_GENOTYPE_QUALITY`` is returned as a no-call (``./.``): the checks read only
    the genotypes the caller is sure of. A call without a GQ is returned as called.
    Each row is ``(chrom, pos, ref, alt, sample_ids, gts)``.

    The QC of a family read for none of its several analyses (``AnalysisScope.unnamed_among``:
    the whole family's QC) reads the one callset ``source`` names, whatever analysis lists it:
    the genotypes of one callset, which hold no review. Any other reading of such a family
    names its analysis (``_small_analysis_scope_clauses``)."""
    if source and context.scope.unnamed_among:
        context = replace(context, scope=replace(context.scope, unnamed_among=()))
    if not context.assembly_name:
        return []
    filters = SmallVariantQueryFilters(page=1, page_size=1, source=source)
    where_clauses, params = _small_query_filter_parts(context, filters)
    first, last = _GENOTYPE_SAMPLE_RANKS[scope]
    where_clauses.append("e.xpos BETWEEN %(sample_xpos_start)s AND %(sample_xpos_end)s")
    # A single base for a single base: no indel, no MNV and no spanning deletion (``*``).
    where_clauses.append("length(e.ref) = 1 AND length(e.alt) = 1 AND e.alt != '*'")
    params["sample_xpos_start"] = _xpos(first, 0)
    params["sample_xpos_end"] = _xpos(last, _XPOS_LAST_POSITION)
    if scope == "chrX":
        hemizygous = _small_hemizygous_position_condition(
            context.assembly_name, prefix="sample_hemizygous", params=params
        )
        if hemizygous:
            where_clauses.append(hemizygous)
    entries_table = _small_table_name(context.assembly_name, "entries")
    where = " AND ".join(where_clauses)
    # A per-sample callset's GT says nothing of the genotype (Mutect2 tumour-only): read it
    # from the allele depths.
    per_sample = source_base(source) in PER_SAMPLE_SMALL_VARIANT_SOURCES
    allele_depths = ", e.calls.ad AS sample_ads" if per_sample else ""
    query = f"""
        SELECT e.key AS key, e.chrom AS chrom, e.pos AS pos, e.ref AS ref, e.alt AS alt,
               e.calls.sampleId AS sample_ids, e.calls.gt AS sample_gts,
               e.calls.gq AS sample_gqs{allele_depths}
        FROM {entries_table} AS e
        WHERE {where}
          -- The sample's largest key, found from the keys alone: only the sample's rows
          -- reach the sort below, with their genotype arrays, not every site of the family.
          AND e.key <= (
              SELECT max(sample_key) FROM (
                  SELECT e.key AS sample_key
                  FROM {entries_table} AS e
                  WHERE {where}
                  ORDER BY e.key
                  LIMIT %(sample_limit)s
              )
          )
        -- The smallest keys are the sample. source and project_guid order the copies of
        -- one variant, so the copy kept below is the same on every run.
        ORDER BY e.key, e.source, e.project_guid
        LIMIT %(sample_limit)s
    """
    params["sample_limit"] = max(int(limit), 0)
    rows = await _execute_clickhouse(query, params)
    # Up to 90,000 rows, each with every sample's genotype: read in a worker thread, off the
    # event loop.
    return await asyncio.to_thread(_genotype_site_rows, rows, per_sample=per_sample)


def _genotype_site_rows(
    rows: Sequence[Sequence[Any]], *, per_sample: bool
) -> list[tuple[str, int, str, str, list[str], list[str]]]:
    """``fetch_genotype_site_sample``'s rows from its query's: one per variant, the genotypes
    of a per-sample callset read from their allele depths, a call below
    ``MIN_GENOTYPE_QUALITY`` a no-call."""
    sample: list[tuple[str, int, str, str, list[str], list[str]]] = []
    seen_keys: set[int] = set()
    for row in rows:
        key, chrom, pos, ref, alt, sample_ids, gts, gqs = row[:8]
        if int(key) in seen_keys:
            continue
        seen_keys.add(int(key))
        genotypes = [str(g) for g in gts]
        if per_sample and len(row) > 8:
            ads = list(row[8] or [])
            genotypes = [
                vaf_genotype(ads[index] if index < len(ads) else None, genotype)
                for index, genotype in enumerate(genotypes)
            ]
        qualities = list(gqs or [])
        genotypes = [
            "./." if index < len(qualities) and _below_genotype_quality(qualities[index]) else genotype
            for index, genotype in enumerate(genotypes)
        ]
        sample.append((str(chrom), int(pos), str(ref), str(alt), [str(s) for s in sample_ids], genotypes))
    return sample


def _below_genotype_quality(gq: float | None) -> bool:
    """Whether a call's GQ is below ``MIN_GENOTYPE_QUALITY``; a call without one is not."""
    return gq is not None and gq < MIN_GENOTYPE_QUALITY


async def family_members_without_calls(
    context: FamilyMetadataContext, *, source: str | None
) -> list[MemberWithoutCallsOut]:
    """The members of the analysis the family's small-variant list reads (``context.scope``)
    whose sample holds no call in the callsets it reads: the callset ``source`` names, else the
    analysis's directly called callsets, as the list reads them. A proband-only long-read
    callset whose package lists the parents (the owner's decision of 2026-11-20: the list says
    so, and the inheritance filter keeps reading their missing calls as no ALT allele).

    The members are the family's active members but those only another analysis's package lists
    (``AnalysisScope.left_out_members``), whose calls the list does not read. A member holds a
    call when it has a called genotype (``0/0``, ``0/1``, ``1/1``, a haploid call) at one of a
    fixed sample of the read rows (``MEMBERS_WITHOUT_CALLS_SITES``), the rows with the smallest
    storage keys, as sample-integrity QC samples them (``fetch_genotype_site_sample``): a key is
    a digest unrelated to the position, so the sample spreads over the genome, and identical data
    gives the identical answer. A no-call (``./.``) is no call: an inheritance filter reads it as
    no ALT allele too. Empty when the read callsets hold no row of the family, as the list then
    holds no variant. Each member says how an inheritance filter reads it
    (``MemberWithoutCallsOut.inheritance_reading``): the filter reads people (``FamilyPeople``),
    so a sample of a person another of whose samples holds calls is read through that one. The
    samples with calls are kept per family data version (``small_variant_called_samples``)."""
    left_out = context.scope.left_out_members
    members = [
        row
        for row in context.sample_rows
        if str(row.get("sample_id") or "").strip() and str(row.get("sample_id")).strip() not in left_out
    ]
    if not context.assembly_name or not members:
        return []
    filters = SmallVariantQueryFilters(page=1, page_size=1, source=source)
    where_clauses, params = _small_query_filter_parts(context, filters, exclude_imputed=True)
    called = clickhouse_genotype_condition(
        "gt", frozenset({HOM_ALT, HET, HOM_REF}), param="members_called_gts", params=params
    )
    params["members_sample_limit"] = MEMBERS_WITHOUT_CALLS_SITES
    query = called_samples_query(
        _small_table_name(context.assembly_name, "entries"), " AND ".join(where_clauses), called
    )

    async def read() -> CalledSamples:
        return called_samples_of(await _execute_clickhouse(query, params))

    answer = await kept_called_samples(
        query, params, data_version=partial(_family_small_variant_data_version, context), read=read
    )
    if not answer.sites:
        return []
    with_calls = {_stored_sample_id(sample_id) for sample_id in answer.samples}
    people = context.people
    # A person another of whose samples holds calls is read through that sample.
    readings: dict[str, Literal["affected", "unaffected"]] = {
        **{sample: "affected" for person in people.affected if with_calls.isdisjoint(person) for sample in person},
        **{sample: "unaffected" for person in people.unaffected if with_calls.isdisjoint(person) for sample in person},
    }
    return [
        MemberWithoutCallsOut(
            sample_id=sample_id,
            role=str(row.get("role") or "").strip() or None,
            inheritance_reading=readings.get(sample_id),
        )
        for row in members
        if (sample_id := str(row.get("sample_id")).strip()) not in with_calls
    ]


async def fetch_family_variant_sources(context: FamilyMetadataContext) -> list[str]:
    """The family's small-variant callsets (``source``: ``glimpse2``, ``clair3``…) that hold
    a call of one of its members, sorted. Sample-integrity QC picks the callset it reads from
    them. Of a context scoped to one of the family's analyses (``context.scope``), the other
    analyses' callsets are left out; a family that holds several analyses and is read for none
    lists them all, as listing reads no variant."""
    if not context.assembly_name:
        return []
    visible_ids = _visible_clickhouse_sample_ids(context)
    if not visible_ids:
        return []
    where_clauses = ["e.family_guid = %(family_guid)s", "e.sign = 1", "hasAny(e.calls.sampleId, %(visible_ids)s)"]
    params: dict[str, Any] = {"family_guid": context.family_uuid, "visible_ids": visible_ids}
    if context.project_ids:
        where_clauses.append("e.project_guid IN %(project_ids)s")
        params["project_ids"] = tuple(context.project_ids)
    where_clauses.extend(left_out_source_clauses(context.scope.left_out_sources("small_variants"), params))
    entries_table = _small_table_name(context.assembly_name, "entries")
    query = f"""
        SELECT DISTINCT e.source AS source
        FROM {entries_table} AS e
        WHERE {' AND '.join(where_clauses)}
        LIMIT 50
    """
    rows = await _execute_clickhouse(query, params)
    return sorted(str(row[0]) for row in rows if row[0])


async def _small_variant_present_sample_names(
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    *,
    panel_constraints: PanelFilterConstraints | None = None,
) -> set[str]:
    """Per-sample small-variant presence for track availability, in one aggregate query
    (plus a cheap base-match probe only when explicit sample-filters are present).

    Equivalent to one ``_fetch_small_variant_rows(limit=1)`` probe per sample, each kept to
    that sample's calls. A family sample carrying an explicit
    sample-filter has its constraint already in the shared WHERE, so it is present iff the
    base query matches ANY variant — even when it is absent from that variant's calls (the
    ``include_absent`` / reference-parent case, e.g. a de-novo MOTHER:0/0). Every other
    sample is present iff a matching variant carries a non-ref genotype for it. The base
    sample-filters are evaluated on the full call arrays in the WHERE, before each matching
    row's samples are picked from them, so cross-sample constraints are not corrupted.

    The query is one SELECT over the family's rows: each matching row's visible samples with
    an ALT allele (``arrayFilter`` over its call arrays), then the distinct samples. A
    subquery of the matching rows, ARRAY JOINed and grouped outside it, keeps the same
    samples, but under a Mendeliome-sized panel ClickHouse's analyzer takes some 36 ms over
    it, three times its time over a member's track count with the same panel clause, whatever
    the window: in a small window, most of the query's time (measured in
    docs/variant-ranking-cache.md, "A panel of any size").

    ``panel_constraints`` is the gene panel the list applies (``_fetch_panel_constraints``),
    applied with the list's own clause (``_small_query_filter_parts``,
    ``_small_panel_filter_condition``), whatever the panel's size: a variant annotated with
    one of its genes (the entry's gene symbols or the gene index), or in one of its regions,
    which a join on 64-kb windows over the family's own rows finds, the regions bound once as
    parameters (``_small_family_region_condition``). A panel with neither keeps no variant,
    as the list then shows none (``_resolve_small_variant_scope``), so no sample is present
    and nothing is asked of ClickHouse. So a member whose only variants under the panel are
    annotated with one of its genes outside its regions (VEP's upstream and downstream genes)
    is offered a small-variant track, and under a panel that keeps nothing none is.
    """
    if not context.assembly_name:
        return set()
    visible_ids = _visible_clickhouse_sample_ids(context)
    if not visible_ids:
        return set()
    if panel_constraints is not None and not (panel_constraints.genes or panel_constraints.regions):
        return set()
    entries_table = _small_table_name(context.assembly_name, "entries")
    where_clauses, params = _small_query_filter_parts(
        context, filters, panel_constraints=panel_constraints
    )
    where = " AND ".join(where_clauses)
    explicit_names = {
        entry.split(":", 1)[0]
        for entry in (filters.sample_filters or [])
        if entry.split(":", 1)[0] in context.sample_name_to_uuid
    }
    params["track_visible_ids"] = tuple(visible_ids)
    # A sample is present when a matching variant carries an ALT allele for it — haploid
    # and multi-allelic calls included, so an all-haploid sample is not "empty".
    is_alt = clickhouse_genotype_condition("gt", ALT_CLASSES, param="track_nonref_gts", params=params)
    nonref_query = f"""
        SELECT DISTINCT arrayJoin(arrayFilter(
            (sid, gt) -> sid IN %(track_visible_ids)s AND {is_alt},
            e.calls.sampleId, e.calls.gt
        )) AS sid
        FROM {entries_table} AS e
        WHERE {where}
    """
    present: set[str] = set()
    for (sid,) in await _execute_clickhouse(nonref_query, params):
        name = _stored_sample_id(sid)
        if name and name in context.sample_name_to_uuid:
            present.add(name)
    # Explicit-filter samples: present iff the base query matches at all (handles the
    # reference-parent / include_absent case the non-ref arrayFilter cannot).
    if explicit_names:
        base_match = await _execute_clickhouse(
            f"SELECT 1 FROM {entries_table} AS e WHERE {where} LIMIT 1", params
        )
        if base_match:
            present |= explicit_names
    return present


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
    recurrent_keys: Collection[int] = (),
) -> list[StructuralVariantRecord]:
    """The family view of its SVs: the visible projects and samples, grouped per SV, in the
    order of the search's sort (``structural_variant_order_by``: by position without one).

    ``gene`` (the gene filter, ``_fetch_structural_gene_filter``) and ``panel`` (a gene
    panel) are each applied by the panel rule (``_structural_panel_filter_condition``): the
    SVs whose annotation names one of its genes or that overlap one of its regions. The SVs
    ``recurrent_keys`` names (``_recurrent_structural_variant_keys``) are left out, and the
    annotation filters apply to the columns the writer fills (``sv_annotation_info``).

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
            context, filters, gene, panel, recurrent_keys=recurrent_keys, params=params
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


async def _structural_present_sample_names(
    context: FamilyMetadataContext,
    filters: StructuralVariantQueryFilters,
) -> set[str]:
    """Per-sample structural-variant presence (any call) for track availability, in ONE
    aggregate query.

    Valid ONLY when no Python-side SV filter is active (the caller falls back to the full
    row fetch + per-sample matching otherwise — those queries return far less data anyway).
    A sample is present iff it has a call in a variant matching the base WHERE
    (``_structural_variant_where_clauses``: family/sign/project/visibility/chromosome/
    window), regardless of genotype — mirroring a ``selected_samples=[sample]``
    membership test (SVs have no non-ref requirement). Avoids materialising + JSON-decoding
    the entire family SV set on an unfiltered genome/chromosome workspace load.
    """
    if not context.assembly_name:
        return set()
    visible_ids = _visible_clickhouse_sample_ids(context)
    if not visible_ids:
        return set()
    entries_table = _structural_table_name(context.assembly_name, "entries")
    where_clauses, params = _structural_variant_where_clauses(context, filters)
    params["track_visible_ids"] = tuple(visible_ids)
    query = f"""
        SELECT sid
        FROM (
            SELECT any(e.calls.sampleId) AS sample_ids
            FROM {entries_table} AS e
            WHERE {' AND '.join(where_clauses)}
            GROUP BY e.key, e.variantId
        )
        ARRAY JOIN sample_ids AS sid
        WHERE sid IN %(track_visible_ids)s
        GROUP BY sid
    """
    present: set[str] = set()
    for (sid,) in await _execute_clickhouse(query, params):
        name = _stored_sample_id(sid)
        if name and name in context.sample_name_to_uuid:
            present.add(name)
    return present


# Upper bound on variants pulled into a single prioritization pass. The Exomiser-style
# preset applies strict frequency/impact filters first, so the candidate set is normally
# far smaller than this; when it is exceeded the ranking covers only this many (the
# highest-priority variant could lie outside the window), so the response flags
# `ranking_truncated` to prompt the user to narrow their filters. A ranked compound-het,
# recessive or carrier-screening search pairs within this window, the largest the unranked
# search reads (_SMALL_INHERITANCE_MAX_CANDIDATE_ROWS), and flags `candidates_capped` too.
_PRIORITIZE_CANDIDATE_LIMIT = 5000


async def _affected_present_hpo(
    session: AsyncSession, context: FamilyMetadataContext
) -> tuple[list[str], dict[str, str]]:
    """Present HPO terms for affected individuals (all members if none flagged)."""
    affected_uuids = [
        context.sample_name_to_uuid[name]
        for name in context.people.affected_samples
        if name in context.sample_name_to_uuid
    ]
    clauses = ["family_id = CAST(:family_uuid AS uuid)", "ih.status = 'present'"]
    params: dict[str, Any] = {"family_uuid": context.family_uuid}
    if affected_uuids:
        clauses.append("ih.sample_id::text = ANY(:affected_uuids)")
        params["affected_uuids"] = affected_uuids
    rows = await session.execute(
        text(
            f"""
            SELECT DISTINCT ih.hpo_id AS hpo_id, t.label AS label
            FROM individual_hpo ih
            LEFT JOIN hpo_term t ON t.hpo_id = ih.hpo_id
            WHERE {' AND '.join(clauses)}
            """
        ),
        params,
    )
    terms: list[str] = []
    labels: dict[str, str] = {}
    for row in rows.mappings().all():
        terms.append(row["hpo_id"])
        if row["label"]:
            labels[row["hpo_id"]] = row["label"]
    return terms, labels


async def family_gene_phenotype_score(
    session: AsyncSession, context: FamilyMetadataContext, *, symbol: str
) -> FamilyGenePhenotypeScoreOut:
    """The phenotype score the ranking gives ``symbol`` in this family (``_rank_small_variants``):
    the gene's Monarch phenotypes against the affected members' present HPO terms, with the
    patient terms it matched best.

    The ACMG dialog reads it for PP4 and for the phenotype part of the de novo criteria (PS2,
    PM6) of a variant no ranking scored. The score is None when the family has no present HPO
    terms or the gene no Monarch phenotypes: not assessed, never a score of 0.
    """
    gene = symbol.strip()
    patient_terms, term_labels = await _affected_present_hpo(session, context)
    unscored = FamilyGenePhenotypeScoreOut(symbol=gene, hpo_count=len(patient_terms))
    if not patient_terms or not gene:
        return unscored
    scored = (
        await score_genes_for_hpo(session, gene_symbols=[gene], patient_hpo_ids=patient_terms)
    ).get(gene.upper())
    if scored is None:
        return unscored
    return FamilyGenePhenotypeScoreOut(
        symbol=gene,
        score=round(scored.score, 4),
        hpo_count=len(patient_terms),
        matched=[
            PhenotypeTermRefOut(hpo_id=match["hpo_id"], label=term_labels.get(match["hpo_id"]))
            for match in scored.matched
        ],
    )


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
    (``_ranked_search_items``): a pair or a couple's gene is found from its own variants,
    whatever else the search kept. Each record names the transcript the search's
    ``filters`` held on as a computed page does. Returns None when a result does not come
    out with the variants the cache recorded, or on any other reconstruction problem, so
    the caller falls back to a live compute.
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
    listed = {_item_key(item): item for item in _ranked_search_items(context, filters, records)}
    page_items: list[_SmallResultItem] = []
    for key in page_keys:
        item = listed.get(key)
        if item is None or {record.variant_id for record in _item_members(item)} != set(members[key]):
            return None
        page_items.append(item)
    variants, groups = await _small_item_outs(
        session, context=context, filters=filters, items=page_items, priorities=priorities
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
        except Exception:  # noqa: BLE001 - a bad cached blob falls back to a live compute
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
        )
    return None


async def _family_small_variant_data_version(context: FamilyMetadataContext) -> str | None:
    """The family's storage-level small-variant data version — a ranking-cache input."""
    if not context.assembly_name:
        return None
    return await get_family_small_variant_data_version(context.assembly_name, context.family_uuid)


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
    by the design's one rule (B8): CoGA's release of the request (``clinvar_coga_release``,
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
    variants, groups = await _small_item_outs(
        session, context=context, filters=filters, items=page_items, priorities=priorities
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
    )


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
    # and regions this query applies, read here from the panel and the gene reference. The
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

    items = _ranked_search_items(context, filters, records)
    ranked_records = _item_records(items)
    # Compound-het pairs count within the variants the search keeps only: a pair whose
    # partner the filters leave out is no pair here.
    modes_by_variant = _segregation_modes_by_variant(ranked_records, context=context)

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
        # next live request of that view reads. The SV hit genes are resolved
        # again from the family's index, not replayed from the stored filters: a live
        # request resolves them, and its key reads them. The scope comes from the
        # filters' intervals, excluded intervals and excluded genes: without them the
        # warm would compute a ranking no live request matches, in one of the family's
        # few cache rows.
        filters.sv_hit_genes = []
        if filters.require_sv_second_hit:
            await _ensure_family_sv_gene_index(session, context)
            filters.sv_hit_genes = await get_sv_hit_genes(session, family_uuid=context.family_uuid)
        # So is CoGA's ClinVar release, which the override and the ClinVar (CoGA) filter
        # read: the current one, as a live request reads it.
        filters.clinvar_coga_release = (await clinvar_coga_read(session, context.assembly_name)).release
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
        )
        logger.info("Warmed prioritised-ranking cache for family %s", family_uuid)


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
) -> list[_SmallResultItem]:
    """What an inheritance mode keeps of ``records``, with the family's pedigree: its
    compound-het pairs and single variants (``_inheritance_result_items``)."""
    return list(
        _inheritance_result_items(
            inheritance=inheritance,
            records=records,
            people=context.people,
            pedigree=_family_pedigree(context),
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
) -> list[_SmallResultItem]:
    """What a search that keeps a variant for what else it finds lists of the candidates it
    kept (``_kept_small_candidates``): an inheritance mode's pairs and single variants; else,
    with expanded carrier screening, the couple's genes. The unranked and the ranked search
    both list these."""
    if filters.inheritance:
        return _small_inheritance_items(context, filters.inheritance, records)
    if filters.expanded_carrier_screening:
        return _carrier_gene_items(context, records)
    return [("variant", record) for record in records]


def _ranked_search_items(
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    records: Sequence[SmallVariantRecord],
) -> list[_SmallResultItem]:
    """What a ranked search lists of the variants it fetched, as the unranked search lists
    them: a search that pairs (``_small_search_keeps_by_pairing``), an inheritance mode's
    pairs and single variants or the couple's genes among the candidates it keeps; any other
    search, whose SQL kept each variant for its own record, each variant. The candidates of a
    computed ranking, and the page's variants of a ranking served from the cache, are listed
    by it alike."""
    if not _small_search_keeps_by_pairing(filters):
        return [("variant", record) for record in records]
    return _small_result_items(context, filters, _kept_small_candidates(records, filters, context))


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
    priorities: Mapping[str, VariantPriorityOut] | None = None,
) -> tuple[list[VariantOut], list[SmallVariantResultGroupOut]]:
    """A page's items as the response carries them: the single variants, each
    compound-het gene as a group of its variants with its pairs (each with its phase and
    pair review) and the parent each variant traces to, and each carrier screen's gene as a
    group of its variants with the partner who carries each. In a ranked search each variant carries its priority. Each variant names the
    transcript the search's ``filters`` held on, when its primary one does not meet them.
    Hydrated like every page."""

    # Which transcripts the filters held on, as the SQL decides it: one query for the page.
    matches = await _filter_transcript_matches(context, filters, _item_records(items))

    def variant_out(record: SmallVariantRecord) -> VariantOut:
        variant = _small_variant_out(
            record,
            assembly_name=context.assembly_name,
            filter_annotation_hashes=_matched_annotation_hashes(matches, record),
        )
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
                inherited_from=dict(value.inherited_from),
            )
            compound_het_genes.append(gene)
            groups.append(gene)
        else:
            singles.append(variant_out(value))
    await _hydrate_small_variant_outs(
        session,
        context=context,
        variants=[*group_variants, *singles],
    )
    # A pair's review is held by its variants, read once they are hydrated. A carrier gene has
    # no review of its own: each of its variants keeps its own.
    for compound_het_gene in compound_het_genes:
        by_id = {str(variant.id): variant for variant in compound_het_gene.variants}
        for pair_out in compound_het_gene.pairs:
            left_id, right_id = pair_out.variant_ids
            pair_out.review = _group_review_for_pair(by_id[left_id], by_id[right_id])
    return singles, groups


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


async def _small_variants_track_page(
    session: AsyncSession,
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    scope: _SmallVariantScope,
    *,
    page: int,
    page_size: int,
    track_result_limit: int,
) -> VariantPage:
    """A track's page, served only while the view holds fewer variants than the track's
    limit; past it, the count alone, so the track can say there are too many to draw."""
    safe_track_result_limit = min(
        max(int(track_result_limit), 1),
        _SMALL_TRACK_RESULT_LIMIT,
    )
    if not _can_use_small_native_page(
        filters,
        track_mode=False,
    ):
        return _small_track_limit_response(
            track_result_limit=safe_track_result_limit
        )

    total, total_is_estimated = await _count_small_variant_rows_bounded(
        context,
        filters,
        count_limit=safe_track_result_limit,
        **scope.row_filters(),
    )
    if total_is_estimated or total >= safe_track_result_limit:
        return VariantPage(
            total=total,
            total_is_estimated=True,
            count_limit=safe_track_result_limit,
            variants=[],
        )

    fetch_limit = min(max(page_size, 0), max(safe_track_result_limit - 1, 1))
    if fetch_limit <= 0 or total <= 0:
        return VariantPage(
            total=total,
            total_is_estimated=False,
            count_limit=safe_track_result_limit,
            variants=[],
        )

    fetched_records = await _fetch_small_variant_rows(
        context,
        filters,
        limit=fetch_limit,
        offset=_page_offset(page, page_size),
        **scope.row_filters(),
    )
    variants = await _small_variant_outs(context, filters, fetched_records)
    await _hydrate_small_variant_outs(
        session,
        context=context,
        variants=variants,
    )
    return VariantPage(
        total=total,
        total_is_estimated=False,
        count_limit=safe_track_result_limit,
        variants=variants,
    )


async def _fetch_small_variant_gene_total(
    context: FamilyMetadataContext, filters: SmallVariantQueryFilters, scope: _SmallVariantScope
) -> int:
    """In how many genes the variants the bounded count counts are, read from the same rows
    as far as it counts (``small_variant_gene_total``): the first ``_SMALL_COUNT_LIMIT`` the
    list keeps, in its order."""
    if not context.assembly_name:
        return 0
    where_clauses, params = _small_query_filter_parts(context, filters, **scope.row_filters(), exclude_imputed=True)
    query = _append_limit_offset(
        gene_key_rows_query(_small_table_name(context.assembly_name, "entries"), where_clauses),
        params,
        limit=_SMALL_COUNT_LIMIT,
        offset=0,
    )
    rows = gene_key_rows(await _execute_clickhouse(query, params), context.sample_name_to_uuid)
    details = await _fetch_small_variant_detail_map(
        context.assembly_name, (row.annotation_set for row in rows if row.annotation_set is not None)
    )
    return gene_total(rows, details)


async def _small_variants_native_page(
    session: AsyncSession,
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    scope: _SmallVariantScope,
    *,
    page: int,
    page_size: int,
    small_variant_summary: SmallVariantSummaryOut | None,
) -> VariantPage:
    """A page ClickHouse filters and pages itself, with the bounded count of all matches and
    the genes of the counted rows, the three read at once. Not used in track mode (see
    ``_can_use_small_native_page``)."""
    fetched_records, (total, total_is_estimated), gene_total = await asyncio.gather(
        _fetch_small_variant_rows(
            context,
            filters,
            limit=page_size + 1,
            offset=_page_offset(page, page_size),
            sort=filters.sort,
            **scope.row_filters(),
        ),
        _count_small_variant_rows_bounded(context, filters, **scope.row_filters()),
        _fetch_small_variant_gene_total(context, filters, scope),
    )
    unfiltered_total = small_variant_summary.total_variants if small_variant_summary else None
    page_records = fetched_records[:page_size]
    variants = await _small_variant_outs(context, filters, page_records)
    if variants:
        await _hydrate_small_variant_outs(
            session,
            context=context,
            variants=variants,
        )
    return VariantPage(
        total=total,
        total_is_estimated=total_is_estimated,
        variant_total=total,
        gene_total=gene_total,
        unfiltered_total=unfiltered_total,
        unfiltered_total_is_estimated=False,
        count_limit=_SMALL_COUNT_LIMIT - 1,
        variants=variants,
        small_variant_summary=small_variant_summary,
    )


async def _small_variants_candidate_page(
    session: AsyncSession,
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    scope: _SmallVariantScope,
    *,
    page: int,
    page_size: int,
    track_mode: bool,
    small_variant_summary: SmallVariantSummaryOut | None,
) -> VariantPage:
    """The Python-side path: fetch the candidates ClickHouse can narrow, then apply what it
    cannot — inheritance pairing, carrier screening, a track's sampling. The ranked search
    keeps the same (``_kept_small_candidates``, ``_small_inheritance_items``). A gene filter
    keeps the variants annotated with the gene, as the native page keeps them.

    The read is always bounded. A search that pairs reads its window of candidates; any
    other reads the rows the SQL keeps up to the count limit (``_SMALL_COUNT_LIMIT``), the
    most the list reports: a list on one page (page size 0) holds the first of them by
    position, a track samples those, and a read that filled the limit is reported as an
    estimate."""
    inheritance_candidate_limit = _small_pair_inheritance_candidate_limit(filters)
    read_limit = inheritance_candidate_limit or _SMALL_COUNT_LIMIT
    records = await _fetch_small_variant_rows(
        context,
        filters,
        limit=read_limit,
        # A mode the search keeps by, read from the SQL (_small_inheritance_items).
        segregation_flags=filters.inheritance in _SEGREGATION_FLAGGED_SEARCHES,
        **scope.row_filters(),
    )
    read_filled = len(records) >= read_limit
    inheritance_candidates_capped = inheritance_candidate_limit is not None and read_filled
    # The window read, reported when it was full: the limit asks for one row more.
    inheritance_candidate_rows = (
        inheritance_candidate_limit - 1
        if inheritance_candidates_capped and inheritance_candidate_limit is not None
        else None
    )
    if inheritance_candidate_rows is not None:
        records = records[:inheritance_candidate_rows]
    filtered = _kept_small_candidates(records, filters, context)
    if track_mode:
        unfiltered_total = None
    else:
        unfiltered_total = small_variant_summary.total_variants if small_variant_summary else None
    # A track draws variants, not results: a carrier screen's are sampled as they are.
    if filters.inheritance or (filters.expanded_carrier_screening and not track_mode):
        return await _small_variants_items_page(
            session,
            context,
            _items_in_list_order(_small_result_items(context, filters, filtered), filters.sort),
            filters=filters,
            page=page,
            page_size=page_size,
            track_mode=track_mode,
            candidates_capped=inheritance_candidates_capped,
            read_filled=read_filled,
            candidate_limit=inheritance_candidate_rows,
            unfiltered_total=unfiltered_total,
            small_variant_summary=small_variant_summary,
        )
    total = len(filtered)
    reported_total = min(total, _SMALL_COUNT_LIMIT)
    total_is_estimated = read_filled or total >= _SMALL_COUNT_LIMIT
    if track_mode:
        page_records = _sample_small_track_records(filtered, page_size)
    else:
        listed = in_list_order(filtered, filters.sort)
        skip = max(page - 1, 0) * page_size if page_size else 0
        page_records = listed[skip: skip + page_size] if page_size else listed[skip:]
    variants = await _small_variant_outs(context, filters, page_records)
    await _hydrate_small_variant_outs(
        session,
        context=context,
        variants=variants,
    )
    return VariantPage(
        total=0 if track_mode else reported_total,
        total_is_estimated=total_is_estimated,
        variant_total=None if track_mode else reported_total,
        gene_total=None if track_mode else _gene_count(map(_gene_match_keys, filtered)),
        unfiltered_total=unfiltered_total,
        unfiltered_total_is_estimated=False,
        count_limit=_SMALL_COUNT_LIMIT - 1,
        candidates_capped=inheritance_candidates_capped,
        candidate_limit=inheritance_candidate_rows,
        variants=variants,
        small_variant_summary=small_variant_summary,
    )


async def _small_variants_items_page(
    session: AsyncSession,
    context: FamilyMetadataContext,
    items: Sequence[_SmallResultItem],
    *,
    filters: SmallVariantQueryFilters,
    page: int,
    page_size: int,
    track_mode: bool,
    candidates_capped: bool,
    read_filled: bool,
    candidate_limit: int | None,
    unfiltered_total: int | None,
    small_variant_summary: SmallVariantSummaryOut | None,
) -> VariantPage:
    """What the search lists of its candidates (``_small_result_items``), paged by item: a
    compound-het pair is one item, served as a group of its two variants, and so is a
    carrier screen's gene, with every variant it keeps there. ``read_filled`` says the
    candidate read reached its limit, so the total is an estimate."""
    total = len(items)
    reported_total = min(total, _SMALL_COUNT_LIMIT)
    total_is_estimated = candidates_capped or read_filled or total >= _SMALL_COUNT_LIMIT
    skip = max(page - 1, 0) * page_size if page_size else 0
    page_items = items[skip: skip + page_size] if page_size else items[skip:]
    page_single_variants, page_variant_groups = await _small_item_outs(
        session, context=context, filters=filters, items=page_items
    )
    records = _item_records(items)
    return VariantPage(
        total=0 if track_mode else reported_total,
        total_is_estimated=total_is_estimated,
        variant_total=None if track_mode else len(records),
        gene_total=None if track_mode else _gene_count(map(_gene_match_keys, records)),
        unfiltered_total=unfiltered_total,
        unfiltered_total_is_estimated=False,
        count_limit=_SMALL_COUNT_LIMIT - 1,
        candidates_capped=candidates_capped,
        candidate_limit=candidate_limit if candidates_capped else None,
        variants=page_single_variants,
        variant_groups=page_variant_groups,
        small_variant_summary=small_variant_summary,
    )


async def get_family_small_variants_page(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    page: int,
    page_size: int,
    chr: str | None = None,
    start: int | None = None,
    end: int | None = None,
    intervals: str | None = None,
    inheritance: str | None = None,
    expanded_carrier_screening: bool = False,
    ps: int | None = None,
    type: str | None = None,
    source: str | None = None,
    gene: str | None = None,
    transcript: str | None = None,
    impact: list[str] | None = None,
    effect: list[str] | None = None,
    clinvar: list[str] | None = None,
    exclude_clinvar: list[str] | None = None,
    clinvar_pathogenic_override: bool = False,
    clinvar_coga_release: date | None = None,
    exclude_gene: str | None = None,
    exclude_intervals: str | None = None,
    rsid: str | None = None,
    hgvsc: str | None = None,
    hgvsp: str | None = None,
    canonical_only: bool = False,
    mane_only: bool = False,
    lof_only: bool = False,
    max_gnomad_af: float | None = None,
    max_gnomad_exomes_af: float | None = None,
    max_gnomad_genomes_af: float | None = None,
    max_gnomad_popmax_af: float | None = None,
    max_topmed_af: float | None = None,
    max_gnomad_ac: int | None = None,
    max_gnomad_hom_count: int | None = None,
    max_gnomad_hemi_count: int | None = None,
    max_callset_families: int | None = None,
    min_cadd: float | None = None,
    min_revel: float | None = None,
    min_spliceai: float | None = None,
    sift: str | None = None,
    polyphen: str | None = None,
    panel_id: str | None = None,
    sample_filters: list[str] | None = None,
    pass_only: bool = False,
    review_classifications: list[str] | None = None,
    review_tags: list[str] | None = None,
    exclude_review_tags: list[str] | None = None,
    has_notes: bool = False,
    overlap: bool = False,
    require_sv_second_hit: bool = False,
    salient_only: bool = False,
    prioritize: bool = False,
    rank_by: RankBy = RANK_BY_COMBINED_SCORE,
    track_mode: bool = False,
    track_result_limit: int | None = None,
    count_only: bool = False,
    max_page_size: int = MAX_VARIANT_PAGE_SIZE,
    sort: ListSort[SmallVariantSortColumn] | None = None,
) -> VariantPage:
    # Defensive clamp for non-HTTP/internal callers; the routers also bound page_size.
    # Only the CSV export lifts it, to its own bounded cap.
    page_size = max(0, min(page_size, max_page_size))
    # ...and clamp page: the routers declare it as an unbounded `int`, so a huge page would
    # otherwise force a deep-OFFSET scan+skip on the native/track_mode list path. Done
    # before filters is built so filters.page is bounded everywhere it flows.
    page = _clamp_small_variant_page(page, page_size)
    normalized_inheritance = _normalize_small_variant_inheritance(inheritance)
    filters = SmallVariantQueryFilters(
        page=page,
        page_size=page_size,
        chromosome=chr,
        start=start,
        end=end,
        intervals=intervals,
        inheritance=normalized_inheritance,
        expanded_carrier_screening=expanded_carrier_screening,
        phase_set=ps,
        variant_type=type,
        source=source,
        gene=gene,
        transcript=transcript,
        impact=impact or [],
        effect=effect or [],
        clinvar=clinvar or [],
        exclude_clinvar=exclude_clinvar or [],
        clinvar_pathogenic_override=clinvar_pathogenic_override,
        clinvar_coga_release=clinvar_coga_release,
        exclude_gene=exclude_gene,
        exclude_intervals=exclude_intervals,
        rsid=rsid,
        hgvsc=hgvsc,
        hgvsp=hgvsp,
        canonical_only=canonical_only,
        mane_only=mane_only,
        lof_only=lof_only,
        max_gnomad_af=max_gnomad_af,
        max_gnomad_exomes_af=max_gnomad_exomes_af,
        max_gnomad_genomes_af=max_gnomad_genomes_af,
        max_gnomad_popmax_af=max_gnomad_popmax_af,
        max_topmed_af=max_topmed_af,
        max_gnomad_ac=max_gnomad_ac,
        max_gnomad_hom_count=max_gnomad_hom_count,
        max_gnomad_hemi_count=max_gnomad_hemi_count,
        max_callset_families=max_callset_families,
        min_cadd=min_cadd,
        min_revel=min_revel,
        min_spliceai=min_spliceai,
        sift=sift,
        polyphen=polyphen,
        panel_id=panel_id,
        sample_filters=sample_filters or [],
        pass_only=pass_only,
        overlap=overlap,
        require_sv_second_hit=require_sv_second_hit,
        salient_only=salient_only,
        sort=sort,
    )
    if count_only:
        # Presence check only (family dashboard): probe the indexed family_guid
        # column with LIMIT 1 instead of the bounded filtered count + unfiltered
        # summary scan below. The dashboard only needs total > 0 to decide whether
        # to surface the small-variants workspace, so report a presence-bounded
        # total (0 or 1) and no rows.
        exists = await _family_has_small_variants(context)
        return VariantPage(total=1 if exists else 0, variants=[])
    # Each of the search's subqueries (a panel's window join, the annotation and sample
    # subqueries) reads the family's rows apart from its main read, so a write landing between
    # two of them could make the answer miss a row. Every write of the family's small variants
    # moves its data version once done: a search during which it moved is run once more.
    search = partial(
        _search_family_small_variants,
        session,
        context=context,
        filters=filters,
        page=page,
        page_size=page_size,
        review_classifications=review_classifications,
        review_tags=review_tags,
        exclude_review_tags=exclude_review_tags,
        has_notes=has_notes,
        prioritize=prioritize,
        rank_by=rank_by,
        track_mode=track_mode,
        track_result_limit=track_result_limit,
    )
    before = await _family_small_variant_data_version(context)
    result = await search()
    # Read again when a write moved the version meanwhile; not while one runs, whose every
    # read gives a version of its own.
    if (
        before is not None
        and not small_variant_data_version_being_written(before)
        and await _family_small_variant_data_version(context) != before
    ):
        result = await search()
    return result


async def _search_family_small_variants(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    page: int,
    page_size: int,
    review_classifications: list[str] | None,
    review_tags: list[str] | None,
    exclude_review_tags: list[str] | None,
    has_notes: bool,
    prioritize: bool,
    rank_by: RankBy,
    track_mode: bool,
    track_result_limit: int | None,
) -> VariantPage:
    """The family page's search over ``filters``, by the path its view takes: the
    prioritised ranking (in the order ``rank_by`` asks for), a track's page, ClickHouse's
    own page, or the candidate read."""
    if filters.require_sv_second_hit:
        # Resolve the family's SV-hit gene set once; every query path below reads it off
        # ``filters`` to intersect results with genes that also carry a structural variant.
        await _ensure_family_sv_gene_index(session, context)
        filters.sv_hit_genes = await get_sv_hit_genes(session, family_uuid=context.family_uuid)
    small_variant_summary = None if track_mode else await _fetch_small_variant_summary(context)
    scope = await _resolve_small_variant_scope(
        session,
        context,
        filters,
        review_classifications=review_classifications,
        review_tags=review_tags,
        exclude_review_tags=exclude_review_tags,
        has_notes=has_notes,
    )
    if scope is None:
        return VariantPage(
            total=0, variant_total=0, gene_total=0, variants=[], small_variant_summary=small_variant_summary
        )

    if prioritize and not track_mode:
        ranked = await _prioritized_small_variants_page(
            session,
            context=context,
            filters=filters,
            page=page,
            page_size=page_size,
            panel_constraints=scope.panel_constraints,
            review_variant_ids=scope.review_variant_ids,
            excluded_review_variant_ids=scope.excluded_review_variant_ids,
            include_review_filter_active=scope.include_review_filter_active,
            include_regions=scope.include_regions,
            exclude_regions=scope.exclude_regions,
            exclude_gene_regions=scope.exclude_gene_regions,
            exclude_gene_terms=scope.exclude_gene_terms,
            small_variant_summary=small_variant_summary,
            rank_by=rank_by,
        )
        ranked.ranked_by = rank_by
        return ranked
    if track_mode and track_result_limit is not None:
        return await _small_variants_track_page(
            session,
            context,
            filters,
            scope,
            page=page,
            page_size=page_size,
            track_result_limit=track_result_limit,
        )
    if _can_use_small_native_page(filters, track_mode=track_mode):
        return await _small_variants_native_page(
            session,
            context,
            filters,
            scope,
            page=page,
            page_size=page_size,
            small_variant_summary=small_variant_summary,
        )
    return await _small_variants_candidate_page(
        session,
        context,
        filters,
        scope,
        page=page,
        page_size=page_size,
        track_mode=track_mode,
        small_variant_summary=small_variant_summary,
    )


# Hard cap on rows pulled into a single CSV export. Generous enough for any
# realistic filtered result set, but bounds memory/response size.
_MAX_SMALL_VARIANT_EXPORT_ROWS = 50_000


@dataclass(slots=True)
class VariantExport:
    """The rows of a CSV export and why, if at all, they are not the whole filtered result.

    A clinical export must never be silently partial: the caller names the file
    and tells the user when ``truncated`` is set. ``truncated_reason`` is
    ``TRUNCATED_BY_ROW_LIMIT`` when the result was cut at ``limit`` rows, and
    ``TRUNCATED_BY_CANDIDATE_LIMIT`` when the search behind it read a capped candidate
    window (a match beyond it is missing however few rows the file has).
    """

    rows: list[VariantOut]
    truncated_reason: str | None
    limit: int

    @property
    def truncated(self) -> bool:
        return self.truncated_reason is not None


def _export_truncation(page: VariantPage, rows: Sequence[VariantOut], limit: int) -> str | None:
    """Why an export over ``page`` is incomplete, or None when it holds every match.

    The export's own row cap is not the only cut: a prioritised ranking covers only its
    candidate window (``ranking_truncated``), and compound-het / recessive pairing,
    expanded carrier screening and a Python-filtered SV search read a capped candidate
    window (``candidates_capped``). Either way a match can be missing from a file far
    below the row cap, so either marks the export truncated. The candidate reason wins:
    it says the file may lack matches anywhere, not only past row ``limit``.
    """

    if page.ranking_truncated or page.candidates_capped:
        return TRUNCATED_BY_CANDIDATE_LIMIT
    if len(rows) > limit:
        return TRUNCATED_BY_ROW_LIMIT
    return None


async def export_family_small_variants(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    limit: int = _MAX_SMALL_VARIANT_EXPORT_ROWS,
    prioritize: bool = False,
    rank_by: RankBy = RANK_BY_COMBINED_SCORE,
    **filters: Any,
) -> VariantExport:
    """Fetch up to ``limit`` filtered small variants for CSV export.

    Reuses :func:`get_family_small_variants_page` with the same filters as the
    table so the export always matches what the user sees, but requests a single
    large page instead of paginating. The groups (compound-het pairs, a carrier screen's
    genes) are flattened in alongside single variants, in the order the page lists them.

    The page function clamps page_size to MAX_VARIANT_PAGE_SIZE (10,000) for HTTP
    callers, which would cut this export at 10,000 rows without a trace. The export lifts
    the clamp to its own cap and asks for one row more, so a larger result is reported
    as truncated rather than cut without a trace. An export is also truncated when the
    search behind it read a capped candidate window: a prioritised ranking, or the
    compound-het / recessive / carrier-screening candidate read (see
    :func:`_export_truncation`).
    """

    limit = max(1, min(limit, _MAX_SMALL_VARIANT_EXPORT_ROWS))
    page = await get_family_small_variants_page(
        session,
        context=context,
        page=1,
        page_size=limit + 1,
        prioritize=prioritize,
        rank_by=rank_by,
        track_mode=False,
        max_page_size=limit + 1,
        **filters,
    )
    # A row is a variant, listed once: one in two compound-het pairs is in both groups, and
    # the file says nothing of groups, so a second row would only repeat the first.
    rows: list[VariantOut] = []
    listed: set[str] = set()
    for variant in [*(variant for group in page.variant_groups for variant in group.variants), *page.variants]:
        if str(variant.id) not in listed:
            listed.add(str(variant.id))
            rows.append(variant)
    return VariantExport(rows=rows[:limit], truncated_reason=_export_truncation(page, rows, limit), limit=limit)


_MAX_STRUCTURAL_VARIANT_EXPORT_ROWS = 50_000


async def export_family_structural_variants(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    filters: StructuralVariantQueryFilters | None = None,
    limit: int = _MAX_STRUCTURAL_VARIANT_EXPORT_ROWS,
    prioritize: bool = False,
    rank_by: RankBy = RANK_BY_COMBINED_SCORE,
) -> VariantExport:
    """Fetch up to ``limit`` filtered structural variants for CSV export.

    Reuses :func:`get_family_structural_variants_page` with the same filters as the
    table (so ``review_tag=report`` exports exactly the reported set), but requests a
    single large page instead of paginating. Lifts the page clamp and reports
    truncation like :func:`export_family_small_variants`.
    """

    limit = max(1, min(limit, _MAX_STRUCTURAL_VARIANT_EXPORT_ROWS))
    page = await get_family_structural_variants_page(
        session,
        context=context,
        page=1,
        page_size=limit + 1,
        filters=filters,
        prioritize=prioritize,
        rank_by=rank_by,
        track_mode=False,
        max_page_size=limit + 1,
    )
    rows = list(page.variants)
    return VariantExport(rows=rows[:limit], truncated_reason=_export_truncation(page, rows, limit), limit=limit)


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
    recurrent_keys: Collection[int] = (),
) -> _StructuralCandidates | None:
    """The family's SVs ``filters`` keeps, for the ranked and the unranked search alike; None
    when none can: an empty gene panel, a gene filter the reference knows no gene of, a review
    selection no review meets. The inheritance filter reads each SV's inheritance through the family's ``pedigree``.

    The read is narrowed in SQL by the gene filter, the panel, the review selection, the
    in-house recurrence and the annotation filters, and capped only after them: capping first
    would decide which rows a filter may see, so a gene-filtered search would return nothing
    whenever that gene's SV fell outside the first rows, which reads as "no such SV" rather than
    "only part of the callset was read". The report's list of reported SVs is such a review
    search. The read holds no annotation: the filters that read the calls, the type, the source,
    the length and the mate run in Python over it, and the exon filter last, on the gene
    locations Postgres gives the SVs left (``sv_gene_location``)."""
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
        recurrent_keys=recurrent_keys,
    )
    gene_match = _StructuralPanelMatch(gene) if gene is not None else None
    panel_match = _StructuralPanelMatch(panel) if panel is not None else None
    kept = [
        record
        for record in records[:_SV_NON_NATIVE_STRUCTURAL_CANDIDATE_CAP]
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
    recurrent_keys: Collection[int] = (),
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
        recurrent_keys=recurrent_keys,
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
            segregation_modes=structural_segregation_modes(record, pedigree),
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
    )


async def get_family_structural_variants_page(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    page: int,
    page_size: int,
    filters: StructuralVariantQueryFilters | None = None,
    prioritize: bool = False,
    rank_by: RankBy = RANK_BY_COMBINED_SCORE,
    track_mode: bool = False,
    count_only: bool = False,
    max_page_size: int = MAX_VARIANT_PAGE_SIZE,
) -> VariantPage:
    """Page ``page``, of ``page_size`` rows, of the family's SVs that ``filters`` keeps:
    every SV without filters. The page is the caller's ``page`` and ``page_size``: it
    replaces the one ``filters`` holds (the SV list and its export read their filters from
    one query dependency, which gives them none of their own)."""

    # Defensive clamp for non-HTTP/internal callers; the routers also bound page_size.
    page_size = max(0, min(page_size, max_page_size))
    filters = (
        StructuralVariantQueryFilters(page=page, page_size=page_size)
        if filters is None
        else replace(filters, page=page, page_size=page_size)
    )
    selected_samples = _selected_structural_samples(context, filters.selected_samples)
    if selected_samples is None:
        return VariantPage(total=0, variants=[], summary={})
    if count_only:
        # Presence check only (family dashboard): probe the indexed family_guid
        # column with LIMIT 1 instead of the structural summary GROUP BY scan.
        # The dashboard only needs total > 0 to decide whether to surface the
        # structural-variants workspace.
        exists = await _family_has_structural_variants(context)
        return VariantPage(total=1 if exists else 0, variants=[], summary={})
    recurrent_keys = await _recurrent_structural_variant_keys(context, filters)
    if prioritize and not track_mode:
        ranked = await _prioritized_structural_variants_page(
            session,
            context=context,
            filters=filters,
            page=page,
            page_size=page_size,
            selected_samples=selected_samples,
            rank_by=rank_by,
            recurrent_keys=recurrent_keys,
        )
        ranked.ranked_by = rank_by
        return ranked
    # The males, who keep one copy of chrX and chrY outside the PARs, for each row's copy
    # change, and each child's parents, for each row's inheritance (``_structural_variant_out``)
    # and the inheritance filter.
    pedigree = _family_pedigree(context)
    if _can_use_structural_native_page(filters, track_mode=track_mode):
        total, summary = await _fetch_structural_variant_summary(context, filters, recurrent_keys)
        if total == 0:
            return VariantPage(total=0, variants=[], summary={})
        page_records = await _fetch_structural_variant_rows(
            context,
            filters,
            limit=page_size,
            offset=_page_offset(page, page_size),
            recurrent_keys=recurrent_keys,
        )
        variants = await _structural_page_variants(
            session,
            context=context,
            records=page_records,
            selected_samples=selected_samples,
            pedigree=pedigree,
        )
        return VariantPage(total=total, variants=variants, summary=summary)

    candidates = await _structural_candidates(
        session,
        context=context,
        filters=filters,
        selected_samples=selected_samples,
        pedigree=pedigree,
        track_mode=track_mode,
        recurrent_keys=recurrent_keys,
    )
    if candidates is None:
        return VariantPage(total=0, variants=[], summary={})
    filtered, total_is_estimated = candidates.records, candidates.overflowed
    summary = {}
    for record in filtered:
        summary.setdefault(record.sv_type or "", {})
        source_key = record.source or ""
        summary[record.sv_type or ""][source_key] = summary[record.sv_type or ""].get(source_key, 0) + 1
    total = len(filtered)
    skip = max(page - 1, 0) * page_size if page_size else 0
    page_records = filtered[skip: skip + page_size] if page_size else filtered[skip:]
    variants = await _structural_page_variants(
        session,
        context=context,
        records=page_records,
        selected_samples=selected_samples,
        pedigree=pedigree,
        track_mode=track_mode,
    )
    # A track gets the total and the cap as well: without them, a view holding more SVs
    # than one page, or than the cap, would look complete.
    return VariantPage(
        total=total,
        total_is_estimated=total_is_estimated,
        count_limit=_SV_NON_NATIVE_STRUCTURAL_CANDIDATE_CAP if total_is_estimated else None,
        # total_is_estimated here means exactly that the candidate read overflowed.
        candidates_capped=total_is_estimated,
        candidate_limit=_SV_NON_NATIVE_STRUCTURAL_CANDIDATE_CAP if total_is_estimated else None,
        variants=variants,
        summary=None if track_mode else summary,
    )
