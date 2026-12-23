"""The mitochondrial section of the signed analysis record (``signed_record_sections``).

What the mtDNA page shows when the analysis is signed out, from the same code
(``mitochondrial_analysis.family_mtdna_analysis``): of each member the analysis read, the tissue,
the haplogroup, the chrM depth, breadth and contamination with their verdict and the limits it was
judged by; the level of each reported chrM small variant in every sample; and chrM's structural
variants. The variants' classifications are the record's reported variants.

Every family's record holds the section, without a sample when the family has no mtDNA data, so
mtDNA loaded after the sign-out reads as a change.

Deterministic: samples and their calls in the family's order, variants by position.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas.mito import MitoDNASampleOut, MitoDNAStructuralVariantOut, MitoDNAVariantOut
from ..schemas.signed_record_mito import (
    SnapshotMitochondrial,
    SnapshotMitoLevel,
    SnapshotMitoSample,
    SnapshotMitoStructuralCall,
    SnapshotMitoStructuralVariant,
    SnapshotMitoVariant,
)
from ..schemas.signed_record_qc import SnapshotQcThreshold
from .family_metadata_context import FamilyMetadataContext
from .mitochondrial_analysis import family_mtdna_analysis

# The metrics an mtDNA verdict is given on (``mitochondrial_analysis._sample_qc``).
MTDNA_METRICS = ("mtdna.contamination", "mtdna.mean_depth")


def _sample(sample: MitoDNASampleOut) -> SnapshotMitoSample:
    return SnapshotMitoSample(
        sample_id=sample.sample_id,
        tissue=sample.tissue,
        haplogroup=sample.haplogroup,
        mean_depth=sample.qc.mean_depth,
        min_depth=sample.qc.min_mean_depth,
        depth_source=sample.coverage.source,
        breadth=sample.coverage.breadth,
        contamination=sample.qc.contamination,
        qc_status=sample.qc.status,
        qc_notes=sample.qc.notes,
    )


def _reported_variant(variant: MitoDNAVariantOut, samples: Sequence[str]) -> SnapshotMitoVariant:
    calls = [variant.calls[sample] for sample in samples if sample in variant.calls]
    return SnapshotMitoVariant(
        variant_id=variant.variant_id,
        label=variant.label,
        levels=[
            SnapshotMitoLevel(
                sample_id=call.sample,
                heteroplasmy=call.allele_fraction,
                interval=call.interval,
                depth=call.depth,
                alt_depth=call.alt_depth,
                zygosity=call.zygosity,
            )
            for call in calls
        ],
        maternal_transmission=variant.maternal_transmission,
        differs_between_tissues=variant.differs_between_tissues,
        rises_from_mother=variant.rises_from_mother,
    )


def _structural_variant(sv: MitoDNAStructuralVariantOut, samples: Sequence[str]) -> SnapshotMitoStructuralVariant:
    calls = [sv.calls[sample] for sample in samples if sample in sv.calls]
    return SnapshotMitoStructuralVariant(
        variant_id=sv.variant_id,
        sv_type=sv.sv_type,
        start=sv.start,
        end=sv.end,
        length=sv.length,
        genes=sv.genes,
        source=sv.source,
        filters=sv.filters,
        calls=[
            SnapshotMitoStructuralCall(
                sample_id=call.sample,
                genotype=call.genotype,
                heteroplasmy=call.heteroplasmy,
                read_support=call.read_support,
            )
            for call in calls
        ],
    )


async def mitochondrial_results(
    session: AsyncSession, context: FamilyMetadataContext, *, reported_ids: Collection[str]
) -> SnapshotMitochondrial:
    """The section (see the module docstring); ``reported_ids`` names the reported small variants."""
    mtdna, qc_limits = await family_mtdna_analysis(session, context)
    people = {sample for person in context.people.people for sample in person}
    read = [sample for sample in mtdna.samples if sample.sample_id in people]
    if not (mtdna.has_coverage or mtdna.variant_count or mtdna.structural_variants):
        read = []
    order = [sample.sample_id for sample in read]
    return SnapshotMitochondrial(
        samples=[_sample(sample) for sample in read],
        limits={
            metric: SnapshotQcThreshold.model_validate(qc_limits[metric])
            for metric in MTDNA_METRICS
            if read and metric in qc_limits
        },
        heteroplasmy_threshold=mtdna.heteroplasmy_threshold,
        homoplasmy_threshold=mtdna.homoplasmy_threshold,
        small_variant_count=mtdna.variant_count,
        reported_variants=[
            _reported_variant(variant, order) for variant in mtdna.variants if variant.variant_id in reported_ids
        ],
        structural_variants=[
            _structural_variant(sv, order)
            for sv in sorted(mtdna.structural_variants, key=lambda sv: (sv.start, sv.end, sv.variant_id))
        ],
    )
