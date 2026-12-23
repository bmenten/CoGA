"""The class 4 and 5 variants of an analysis that are not on its report (``unreported_pathogenic``,
REQ-TRACE-031): what the analyst classified as (likely) pathogenic and a reader of the report does not
see. An outcome that says less is chosen beside them (``signout_outcome``).

A variant is listed by its review as the record reads it (``signout_reviews``): the class it shows is 4
or 5 and it does not hold the Report tag. It is named by its gene and HGVS, or by its type, locus and
genes, as the family's data hold it now.

In a carrier screen the list holds the variants the couple rule keeps (REQ-CARR-002) among the class 4
and 5 small variants and SVs together, reported or not: in a gene both partners carry one in, or
X-linked. A variant that one partner only carries, in a gene the other carries none in, is counted, not
listed. A variant the rule cannot judge is listed: one on the mtDNA or without a gene, one neither
partner is called to carry, one the data no longer hold, and every one where the two partners are not
known.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from typing import Literal

from ..schemas.signed_record import SnapshotUnreportedPathogenic, SnapshotUnreportedVariant
from .clickhouse_family_small_reads import _fetch_small_variant_rows
from .clickhouse_family_sv_search import _fetch_structural_variant_rows
from .clickhouse_variant_records import (
    SmallVariantRecord,
    StructuralVariantRecord,
    _annotation_gene,
    _annotation_text,
)
from .data_scope import is_mitochondrial_chromosome
from .family_analysis_types import analysis_type_of
from .family_metadata_context import FamilyMetadataContext
from .family_variant_filters import SmallVariantQueryFilters, StructuralVariantQueryFilters
from .signed_record_variants import small_variant_name, structural_variant_name
from .small_variant_gene_keys import GeneMatchKeys, _gene_match_keys
from .small_variant_inheritance_pairs import _carrier_partners, at_risk_for_the_couple, carried_variant
from .variant_query_common import _select_primary_annotation

_Kind = Literal["small_variant", "structural_variant"]
_Variant = tuple[_Kind, str]


def is_carrier_screen(analysis: str | None, application: str) -> bool:
    """Whether a sign-out of ``analysis`` closes a couple's carrier screen; for a family that holds
    no analysis, whether its Sample QC read a couple (``sample_integrity_qc.resolve_application``)."""
    return analysis_type_of(analysis) == "expanded_carrier_screening" if analysis else application == "couple"


def _small_name(record: SmallVariantRecord) -> str:
    annotation = _select_primary_annotation(record.annotations)
    return small_variant_name(
        record.variant_id,
        _annotation_gene(annotation),
        _annotation_text(annotation, "hgvsc"),
        _annotation_text(annotation, "hgvsp"),
    )


def _structural_name(record: StructuralVariantRecord) -> str:
    return structural_variant_name(record.sv_type, record.chr, record.start, record.end, record.gene_symbols)


def _one_partner_only(
    context: FamilyMetadataContext,
    small: Sequence[SmallVariantRecord],
    structural: Sequence[StructuralVariantRecord],
) -> set[_Variant]:
    """The variants one partner is called to carry that the couple rule does not keep."""
    partners = _carrier_partners(
        context.sample_rows, context.relationship_rows, left_out=context.scope.left_out_members
    )
    if partners is None:
        return set()
    read: list[tuple[_Variant, SmallVariantRecord | StructuralVariantRecord, GeneMatchKeys]] = [
        *((("small_variant", record.variant_id), record, _gene_match_keys(record)) for record in small),
        *(
            (("structural_variant", record.variant_id), record, tuple(("gene", gene) for gene in record.gene_symbols))
            for record in structural
        ),
    ]
    judged = [
        (variant, carried_variant(record, keys, partners, context.assembly_name))
        for variant, record, keys in read
        if keys and not is_mitochondrial_chromosome(record.chr)
    ]
    at_risk = at_risk_for_the_couple([carried for _, carried in judged])
    # A variant has a record per callset or caller: kept when the rule keeps one of them.
    kept = {variant for (variant, _), risk in zip(judged, at_risk, strict=True) if risk}
    return {variant for variant, carried in judged if carried.carriers} - kept


async def unreported_pathogenic(
    context: FamilyMetadataContext,
    *,
    small: Mapping[str, str],
    structural: Mapping[str, str],
    reported_ids: Collection[str],
    structural_ids: Collection[str],
    carrier_screen: bool,
) -> SnapshotUnreportedPathogenic:
    """The variants of ``small`` and ``structural`` (each class 4 or 5 variant of the analysis by its
    ID, with the class its review shows) that are not among those reported; in a ``carrier_screen``,
    those the couple rule keeps or cannot judge."""
    unreported: dict[_Variant, str] = {
        **{("small_variant", key): shown for key, shown in small.items() if key not in reported_ids},
        **{("structural_variant", key): shown for key, shown in structural.items() if key not in structural_ids},
    }
    if not unreported:
        return SnapshotUnreportedPathogenic(variants=[], one_partner_only=0)
    small_records = (
        await _fetch_small_variant_rows(
            context, SmallVariantQueryFilters(page=1, page_size=1), include_variant_ids=sorted(small)
        )
        if small
        else []
    )
    structural_records = (
        await _fetch_structural_variant_rows(
            context, StructuralVariantQueryFilters(page=1, page_size=1), include_variant_ids=sorted(structural)
        )
        if structural
        else []
    )
    left_out = unreported.keys() & (
        _one_partner_only(context, small_records, structural_records) if carrier_screen else set()
    )
    names: dict[_Variant, str] = {
        **{("small_variant", record.variant_id): _small_name(record) for record in small_records},
        **{("structural_variant", record.variant_id): _structural_name(record) for record in structural_records},
    }
    return SnapshotUnreportedPathogenic(
        variants=[
            SnapshotUnreportedVariant(kind=kind, variant_id=key, name=names.get((kind, key), key), class_shown=shown)
            for (kind, key), shown in sorted(unreported.items())
            if (kind, key) not in left_out
        ],
        one_partner_only=len(left_out),
    )
