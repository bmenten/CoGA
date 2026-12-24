"""Small-variant annotation, transcript matching and hydration into the API model."""

from __future__ import annotations

from dataclasses import replace
from itertools import batched
import logging
from typing import Any, Callable, Iterable, Sequence
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import describe_error
from ..schemas import VariantInternalCohortOut, VariantOut
from .cytoband_labels import fetch_cytoband_labels
from .earlier_classifications import earlier_small_variant_classifications
from .family_metadata_context import FamilyMetadataContext
from .family_variant_filters import SmallVariantQueryFilters
from .gene_constraint_metrics import fetch_gene_constraint_metrics
from .gene_penetrance import gene_penetrance_of
from .small_variant_review_pg import get_small_variant_review_map
from .sv_second_hit_partners import SecondHitReading
from .sv_second_hit_phase import attach_sv_second_hits
from .clickhouse_variant_records import (
    AnnotationSetIdentity as _AnnotationSetIdentity,
    annotation_set_identity,
    SmallVariantRecord,
)
from .small_variant_annotation_filters import _small_annotation_filter_condition
from .variant_query_common import _stored_set_annotations
from .variant_record_builders import _small_variant_out
from .clickhouse_variant_ids import _small_table_name, small_variant_xpos_keys
from .variant_carrier_summary import CARRIERS_SUFFIX, VARIANT_CARRIER_COUNTS_SQL
from .vcf_fields import field_int
from .clickhouse_family_shared import _execute_clickhouse, _merge_params

logger = logging.getLogger(__name__)

_INTERNAL_COHORT_CHUNK_SIZE = 2_000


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

    Reads the pre-aggregated ``SNV_INDEL/carriers`` summary in bounded ``(xpos, key)``
    chunks so a family page never scans ``SNV_INDEL/entries`` across all families.
    """

    normalized_ids = tuple(dict.fromkeys(str(value).strip() for value in variant_ids if str(value).strip()))
    if not normalized_ids or not context.assembly_name or not context.project_ids:
        return {}
    carriers_table = _small_table_name(context.assembly_name, CARRIERS_SUFFIX)
    # A list: ``hasAny`` takes an array, and a tuple binds as a tuple, or as one string.
    project_ids = list(context.project_ids)
    result: dict[str, VariantInternalCohortOut] = {}
    for chunk in batched(normalized_ids, _INTERNAL_COHORT_CHUNK_SIZE):
        chunk_ids = tuple(chunk)
        params: dict[str, Any] = {
            "variant_ids": chunk_ids,
            "project_ids": project_ids,
        }
        xpos_keys = small_variant_xpos_keys(context.assembly_name, chunk_ids)
        if xpos_keys:
            params["xpos_keys"] = xpos_keys
            key_filter = "(e.xpos, e.key) IN %(xpos_keys)s AND e.variantId IN %(variant_ids)s"
        else:
            key_filter = "e.variantId IN %(variant_ids)s"
        rows = await _execute_clickhouse(
            f"""
            SELECT variantId, hom_samples, het_samples, total_samples, families
            FROM (
                SELECT
                    any(e.variantId) AS variantId,
                    {VARIANT_CARRIER_COUNTS_SQL}
                FROM {carriers_table} AS e
                WHERE e.key != 0
                  AND hasAny(e.projects, %(project_ids)s)
                  AND {key_filter}
                GROUP BY e.xpos, e.key
                HAVING total_samples > 0
            )
            SETTINGS optimize_aggregation_in_order = 1
            """,
            params,
        )
        for variant_id, hom, het, samples, families in rows:
            result[str(variant_id)] = VariantInternalCohortOut(
                samples=int(samples or 0),
                het=int(het or 0),
                hom=int(hom or 0),
                families=int(families or 0),
            )
    return result


async def _hydrate_small_variant_outs(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    variants: Sequence[VariantOut],
    second_hits: SecondHitReading | None = None,
) -> bool:
    """Give a page's ``variants`` what the lists show of each beside its record: its second hits (of
    ``second_hits``, what the search read of the SVs, else read here), reviews, cohort, gene and band.
    Returns whether the SVs could not be read."""
    if not variants:
        return False
    sv_second_hit_unavailable = await attach_sv_second_hits(
        session, context=context, variants=variants, second_hits=second_hits
    )

    review_map = await get_small_variant_review_map(
        session,
        family_uuid=context.family_uuid,
        scope=context.scope,
        variant_ids=[str(variant.id) for variant in variants],
    )
    earlier_map = await earlier_small_variant_classifications(
        session, context=context, variant_ids=[str(variant.id) for variant in variants]
    )
    for variant in variants:
        variant.review = review_map.get(str(variant.id))
        variant.earlier_classifications = earlier_map.get(str(variant.id))

    try:
        internal_map = await _fetch_internal_cohort_map(
            context, [str(variant.id) for variant in variants]
        )
    except Exception as exc:  # noqa: BLE001 - internal frequency is best-effort
        logger.warning("Internal cohort lookup failed (%s)", describe_error(exc))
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
        async with session.begin_nested():
            cytoband_map = await fetch_cytoband_labels(
                session,
                assembly_id=context.assembly_id,
                loci=[
                    (str(variant.id), variant.chr, variant.start, variant.end)
                    for variant in variants
                ],
            )
    except Exception as exc:  # noqa: BLE001 - the band is decoration, never the page
        logger.warning("Cytoband lookup failed (%s)", describe_error(exc))
        cytoband_map = {}
    for variant in variants:
        variant.cytoband = cytoband_map.get(str(variant.id))
    return sv_second_hit_unavailable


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


async def _splice_rescued_sets(
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters | None,
    records: Sequence[SmallVariantRecord],
    matches: dict[_AnnotationSetIdentity, frozenset[int]] | None,
) -> frozenset[_AnnotationSetIdentity]:
    """The annotation sets only the splice rescue (``keep_spliceai``) keeps: the search's
    annotation filters hold on one of their transcripts (``matches``), and on none without it."""
    if filters is None or filters.keep_spliceai is None or matches is None:
        return frozenset()
    unaided = await _filter_transcript_matches(context, replace(filters, keep_spliceai=None), records)
    return frozenset() if unaided is None else frozenset(matches.keys() - unaided.keys())


async def _small_variant_writer(
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters | None,
    records: Sequence[SmallVariantRecord],
) -> Callable[[SmallVariantRecord], VariantOut]:
    """How a page's ``records`` are served: each names the transcript the search's annotation
    filters held on when its primary one does not, and says when only the splice rescue kept it.
    The SQL decides both, for the whole page at once."""
    matches = await _filter_transcript_matches(context, filters, records)
    rescued = await _splice_rescued_sets(context, filters, records, matches)

    def variant_out(record: SmallVariantRecord) -> VariantOut:
        variant = _small_variant_out(
            record,
            assembly_name=context.assembly_name,
            filter_annotation_hashes=_matched_annotation_hashes(matches, record),
        )
        variant.kept_by_spliceai = _annotation_set_identity(record) in rescued
        return variant

    return variant_out


async def _small_variant_outs(
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters | None,
    records: Sequence[SmallVariantRecord],
) -> list[VariantOut]:
    """``records`` as the API serves them (``_small_variant_writer``)."""
    variant_out = await _small_variant_writer(context, filters, records)
    return [variant_out(record) for record in records]
