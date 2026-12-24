"""The variant-descriptions section of the signed analysis record (REQ-TRACE-007).

Every family's record holds ``variant_descriptions``: each reported variant (tagged ``report``) as
the family's variant lists served it to the analyst, one entry per callset or caller that calls
it:

* a small variant with its gene, transcript, HGVS g., c. and p., consequence, impact, whether
  its transcript is MANE Select or canonical, and each sample's genotype with its depth, quality,
  allele depths and allele fractions;
* a structural variant or CNV with its type, whether it removes or adds a copy, its locus and
  length (and its mate's locus for a breakend), its cytoband, the genes its annotation names, the
  genes it overlaps by the assembly's transcripts in its card's order, and each sample's genotype
  and copy number.

The record also freezes the gene reference's releases for every gene the descriptions name
(``described_genes``, read by ``signed_record_sections.reference_data``).

Deterministic, as every section is: entries sorted by variant and callset, each variant's
genotypes by sample.
"""

from __future__ import annotations

from typing import Any, Iterable, Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import SvGeneLocationOut, VariantOut
from ..schemas.signed_record import (
    SnapshotSmallVariantDescription,
    SnapshotSmallVariantGenotype,
    SnapshotKnownCnvRegion,
    SnapshotStructuralGenotype,
    SnapshotStructuralVariantDescription,
    SnapshotSvGeneLocation,
    SnapshotSvGeneOverlap,
    SnapshotVariantDescriptions,
    Unavailable,
)
from .clickhouse_family_variants import (
    get_family_small_variants_page,
    get_family_structural_variants_page,
)
from .clickhouse_family_shared import MAX_VARIANT_PAGE_SIZE
from .clickhouse_variant_records import SmallVariantRecord, _annotation_gene, _annotation_text
from .family_metadata_context import FamilyMetadataContext
from .family_variant_filters import StructuralVariantQueryFilters
from .hash_chain import jsonb_float
from .stored_values import text_or_none as _text
from .variant_annotation_parser import ALT_ALLELE_KEY
from .variant_query_common import _select_primary_annotation

# The review tag that puts a variant on the report.
REPORT_TAG = "report"
# The genes an SV's name holds before it counts the others.
_NAMED_GENES = 3


def small_variant_name(variant_id: str, gene: str | None, hgvsc: str | None, hgvsp: str | None) -> str:
    """What a line that names a small variant calls it: its gene and HGVS, with its ID where the
    annotation has no HGVS."""
    return " ".join(part for part in (gene, *((hgvsc, hgvsp) if hgvsc or hgvsp else (variant_id,))) if part)


def small_record_annotation(record: SmallVariantRecord, alt: str | None = None) -> dict[str, Any]:
    """The transcript a stored variant's card shows; with ``alt``, one ALT of a record of several, that
    ALT's."""
    return _select_primary_annotation(
        [entry for entry in record.annotations if alt is None or entry.get(ALT_ALLELE_KEY) in (None, alt)]
    )


def small_record_name(record: SmallVariantRecord, alt: str | None = None) -> str:
    """``small_variant_name`` of a stored variant, by ``small_record_annotation``."""
    annotation = small_record_annotation(record, alt)
    return small_variant_name(
        record.variant_id,
        _annotation_gene(annotation),
        _annotation_text(annotation, "hgvsc"),
        _annotation_text(annotation, "hgvsp"),
    )


def structural_variant_name(sv_type: str, chrom: str, start: int, end: int, genes: Sequence[str]) -> str:
    """What a line that names an SV calls it: its type, its locus and its first genes."""
    more = len(genes) - _NAMED_GENES
    named = ", ".join(genes[:_NAMED_GENES]) + (f" and {more} more" if more > 0 else "")
    return f"{sv_type} {chrom}:{start}-{end}" + (f" ({named})" if named else "")


def _small_description(variant: VariantOut) -> SnapshotSmallVariantDescription:
    return SnapshotSmallVariantDescription(
        variant_id=str(variant.id),
        source=variant.source,
        chrom=variant.chr,
        start=variant.start,
        end=variant.end,
        ref=variant.ref,
        alt=variant.alt,
        gene=variant.gene,
        gene_id=variant.gene_id,
        transcript=variant.transcript_id,
        # VEP's genomic HGVS (its HGVSg), None where the annotation has none.
        hgvsg=variant.hgvsg,
        hgvsc=variant.hgvsc,
        hgvsp=variant.hgvsp,
        consequence=variant.effect,
        impact=variant.impact,
        mane_select=bool(variant.mane_select),
        canonical=bool(variant.canonical),
        genotypes=sorted(
            (
                SnapshotSmallVariantGenotype(
                    sample=genotype.sample,
                    gt=genotype.gt,
                    dp=genotype.dp,
                    gq=genotype.gq,
                    ad=list(genotype.ad) if genotype.ad is not None else None,
                    af=(
                        [
                            val
                            for item in genotype.af
                            if (val := jsonb_float(item)) is not None
                        ]
                        if genotype.af is not None
                        else None
                    ),
                )
                for genotype in variant.genotypes
            ),
            key=lambda genotype: genotype.sample,
        ),
    )


def _frozen_gene_location(location: SvGeneLocationOut | None) -> SnapshotSvGeneLocation | None:
    """An SV's location and the genes its card counted and ranked, the first heading it, as the SV
    list served them."""
    if location is None:
        return None
    return SnapshotSvGeneLocation(
        location=location.location,
        genes=[
            SnapshotSvGeneOverlap(
                gene=gene.gene,
                transcript_id=gene.transcript_id,
                mane_select=gene.mane_select,
                exon_count=gene.exon_count,
                exons=list(gene.exons),
                introns=list(gene.introns),
                whole_transcript=gene.whole_transcript,
                ends_inside=gene.ends_inside,
            )
            for gene in location.genes
        ],
    )


def _structural_description(variant: VariantOut) -> SnapshotStructuralVariantDescription:
    extra = variant.annotation_extra or {}
    return SnapshotStructuralVariantDescription(
        variant_id=str(variant.id),
        source=variant.source,
        sv_type=variant.type,
        # Whether it removes or adds a copy of what it spans, as the SV ranking reads it.
        copy_change=variant.copy_change,
        chrom=variant.chr,
        start=variant.start,
        end=variant.end,
        length=variant.length,
        remote_chrom=variant.remote_chr,
        remote_start=variant.remote_start,
        annotated_genes=list(variant.gene_symbols or ([variant.gene] if variant.gene else [])),
        gene_location=_frozen_gene_location(variant.gene_location),
        cytoband=_text(variant.cytoband or extra.get("cytoband")),
        iscn=variant.iscn,
        # The card's lines, as ``segment_call_extra`` wrote them: both or neither.
        segment_calls=list(extra.get("segment_calls", [])),
        segment_call_bounds=extra.get("segment_call_bounds"),
        known_cnv_regions=(
            None
            if variant.known_cnv_regions is None
            else [SnapshotKnownCnvRegion(**region.model_dump()) for region in variant.known_cnv_regions]
        ),
        genotypes=sorted(
            (
                SnapshotStructuralGenotype(
                    sample=genotype.sample,
                    gt=genotype.gt,
                    cn=genotype.cn,
                    read_support=genotype.read_support,
                    qual=jsonb_float(genotype.qual),
                    filter=genotype.filter,
                    log2_ratio=jsonb_float(genotype.log2_ratio),
                )
                for genotype in variant.genotypes
            ),
            key=lambda genotype: genotype.sample,
        ),
    )


def _description_order(
    entry: SnapshotSmallVariantDescription | SnapshotStructuralVariantDescription,
) -> tuple[str, str]:
    return (entry.variant_id, entry.source or "")


async def variant_descriptions(
    session: AsyncSession,
    context: FamilyMetadataContext,
    *,
    small_ids: Iterable[str],
    structural_ids: Iterable[str],
) -> SnapshotVariantDescriptions:
    """Each reported variant as the family's variant lists serve it, the report page's list
    included: one entry per callset or caller that calls it."""
    wanted_small = {str(variant_id) for variant_id in small_ids if variant_id}
    wanted_structural = {str(variant_id) for variant_id in structural_ids if variant_id}
    small: list[SnapshotSmallVariantDescription] = []
    structural: list[SnapshotStructuralVariantDescription] = []
    if wanted_small:
        page = await get_family_small_variants_page(
            session,
            context=context,
            page=1,
            page_size=MAX_VARIANT_PAGE_SIZE,
            review_tags=[REPORT_TAG],
        )
        small = [
            _small_description(variant)
            for variant in page.variants
            if str(variant.id) in wanted_small
        ]
    if wanted_structural:
        page = await get_family_structural_variants_page(
            session,
            context=context,
            page=1,
            page_size=MAX_VARIANT_PAGE_SIZE,
            filters=StructuralVariantQueryFilters(
                page=1, page_size=MAX_VARIANT_PAGE_SIZE, review_tags=[REPORT_TAG]
            ),
        )
        structural = [
            _structural_description(variant)
            for variant in page.variants
            if str(variant.id) in wanted_structural
        ]
    return SnapshotVariantDescriptions(
        small=sorted(small, key=_description_order),
        structural=sorted(structural, key=_description_order),
    )


def described_genes(descriptions: SnapshotVariantDescriptions | Unavailable) -> list[str]:
    """The genes the reported variants' descriptions name: a small variant's gene, and every
    gene a structural variant's annotation names or it overlaps by the assembly's transcripts,
    so the record holds the gene reference's releases for each gene its card read. Empty when
    the descriptions could not be read."""
    if isinstance(descriptions, Unavailable):
        return []
    genes = {gene for entry in descriptions.small if (gene := _text(entry.gene))}
    for entry in descriptions.structural:
        genes.update(gene for symbol in entry.annotated_genes if (gene := _text(symbol)))
        if entry.gene_location is not None:
            genes.update(overlap.gene for overlap in entry.gene_location.genes)
    return sorted(genes)
