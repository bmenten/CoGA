from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from ..core.clickhouse import clickhouse_dataset_key, execute_clickhouse
from ..core.config import settings
from .analysis_scope import left_out_source_clauses
from .family_metadata_context import FamilyMetadataContext
from .genotypes import HET, classify_genotype
from .variant_query_common import (
    IMPUTED_SMALL_VARIANT_SOURCES,
    _collect_annotations,
    _decode_json_payload,
    _shown_member_clauses,
)


def _table_name(assembly_name: str, suffix: str) -> str:
    dataset = clickhouse_dataset_key(assembly_name)
    return f"{settings.clickhouse_database}.`{dataset}/SNV_INDEL/{suffix}`"


@dataclass(slots=True)
class SmallVariantFamilyRecord:
    variant_key: int | None
    variant_id: str
    # The variant's locus as stored: what its ClinVar (CoGA) value is looked up by, per ALT.
    chrom: str
    pos: int
    ref: str
    alt: str
    gene_symbols: list[str]
    sample_calls: dict[str, str]
    annotations: list[dict[str, Any]]
    # The annotation set identity — changes whenever any annotation changes, so it
    # is the drift key for "evidence changed since classification".
    annotation_version: str | None = None
    annotation_set_hash: str | None = None


def _collect_gene_ids(annotations: list[dict[str, Any]]) -> set[str]:
    values: set[str] = set()
    for annotation in annotations:
        for key in ("gene_id", "geneId", "geneID", "ensembl_gene_id", "geneIdVersion"):
            raw_value = annotation.get(key)
            if raw_value not in (None, ""):
                values.add(str(raw_value))
    return values


def _rows_to_variant_record(rows: list[tuple[Any, ...]]) -> SmallVariantFamilyRecord | None:
    if not rows:
        return None
    (
        variant_key,
        variant_id,
        chrom,
        pos,
        ref,
        alt,
        gene_symbols,
        sample_ids,
        sample_gts,
        annotations_json,
        annotation_version,
        annotation_set_hash,
    ) = rows[0]
    sample_calls = {
        str(sample_id): str(gt)
        for sample_id, gt in zip(sample_ids or [], sample_gts or [])
        if sample_id not in (None, "")
    }
    annotations = _collect_annotations(_decode_json_payload(annotations_json))
    normalized_gene_symbols = [
        str(symbol).strip()
        for symbol in (gene_symbols or [])
        if str(symbol).strip()
    ]
    return SmallVariantFamilyRecord(
        variant_key=int(variant_key) if variant_key is not None else None,
        variant_id=str(variant_id),
        chrom=str(chrom),
        pos=int(pos),
        ref=str(ref),
        alt=str(alt),
        gene_symbols=normalized_gene_symbols,
        sample_calls=sample_calls,
        annotations=annotations,
        annotation_version=str(annotation_version) if annotation_version not in (None, "") else None,
        annotation_set_hash=str(annotation_set_hash) if annotation_set_hash not in (None, "") else None,
    )


async def get_small_variant_family_record(
    context: FamilyMetadataContext, variant_id: str
) -> SmallVariantFamilyRecord | None:
    """The variant as the family's data holds it for the analysis ``context`` is read for (the
    callsets of the family's other analyses are not read: ``AnalysisScope.left_out_sources``), by
    the rule of its variant list: None for one that only a sample the family does not show
    carries (``_shown_member_clauses``)."""
    if not context.assembly_name:
        return None
    entries_table = _table_name(context.assembly_name, "entries")
    params: dict[str, Any] = {
        "family_guid": context.family_uuid,
        "variant_id": variant_id,
        "imputed_sources": tuple(IMPUTED_SMALL_VARIANT_SOURCES),
    }
    where_clauses = [
        "e.family_guid = %(family_guid)s",
        "e.variantId = %(variant_id)s",
        "e.sign = 1",
        *left_out_source_clauses(context.scope.left_out_sources("small_variants"), params),
        *_shown_member_clauses(context, params),
    ]
    details_table = _table_name(context.assembly_name, "variants/details")
    # A variant has a row per callset (the clair3 call and the GLIMPSE2 imputation of it).
    # Reviews and the drift check read one: the direct call, as the diagnostic list shows,
    # and among several direct callsets the one whose name sorts first, so it is always
    # the same row.
    #
    # The details are read for these rows' own annotation sets, by the details' sort key:
    # the join's right side is otherwise built from the whole table, every variant of the
    # cohort with its annotation JSON, to answer one variant.
    query = f"""
        SELECT
            e.key,
            e.variantId,
            e.chrom,
            e.pos,
            e.ref,
            e.alt,
            e.gene_symbols,
            e.calls.sampleId,
            e.calls.gt,
            d.annotationsJson,
            e.annotation_version,
            e.annotationSetHash
        FROM {entries_table} AS e
        LEFT JOIN (
            SELECT key, annotation_version, annotationSetHash, annotationsJson
            FROM {details_table}
            WHERE (key, annotation_version, annotationSetHash) IN (
                SELECT key, annotation_version, annotationSetHash
                FROM {entries_table}
                WHERE family_guid = %(family_guid)s AND variantId = %(variant_id)s AND sign = 1
            )
        ) AS d
          ON d.key = e.key
         AND d.annotation_version = e.annotation_version
         AND d.annotationSetHash = e.annotationSetHash
        WHERE {' AND '.join(where_clauses)}
        ORDER BY lowerUTF8(e.source) IN %(imputed_sources)s, e.source
        LIMIT 1
    """
    rows = await execute_clickhouse(query, params)
    return _rows_to_variant_record(rows)


def variants_share_gene(
    left: SmallVariantFamilyRecord,
    right: SmallVariantFamilyRecord,
) -> bool:
    left_genes = {gene.lower() for gene in left.gene_symbols if gene}
    right_genes = {gene.lower() for gene in right.gene_symbols if gene}
    if left_genes and right_genes and left_genes.intersection(right_genes):
        return True
    return bool(_collect_gene_ids(left.annotations).intersection(_collect_gene_ids(right.annotations)))


def _is_het_call(gt: str) -> bool:
    # As every filter reads a genotype: only VCF's allele notation is stored.
    return classify_genotype(gt) == HET


def has_affected_het_call(
    variant: SmallVariantFamilyRecord,
    affected_sample_names: Sequence[str],
) -> bool:
    """Whether one of the affected samples (the affected people's, ``FamilyPeople``) has a
    heterozygous call of ``variant``; True in a family without an affected member."""
    if not affected_sample_names:
        return True
    return any(
        _is_het_call(str(variant.sample_calls.get(sample_name, "")).strip())
        for sample_name in affected_sample_names
    )
