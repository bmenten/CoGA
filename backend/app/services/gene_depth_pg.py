"""The per-gene depths a package's QC delivered (``gene_depth``), one row per sample and analysis
(``sample_gene_depths``), and the QC limits they are read against.

A sample sequenced for two analyses holds the depths of each: a depth belongs to the analysis whose
package brought it, as the sample's other sequencing QC does. An import of an analysis takes its
earlier ones away first (``family_package_qc.clear_analysis_import_records``)."""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping
from dataclasses import astuple, dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .analysis_scope import review_belongs
from .family_metadata_context import FamilyMetadataContext, SampleMetadataContext
from .gene_depth import GeneCoverageLimits, GeneDepth, GeneExons, RegionDepths
from .qc_threshold_service import resolve_analysis_qc_thresholds
from .sv_gene_location import EXON_COLUMNS_SQL, GENE_NAME_SQL, MAIN_TRANSCRIPT_ORDER_SQL

# The QC metric that holds the limits: its warning bound is the depth from which a gene is assessed,
# its error bound the one below which it is not. Until an admin sets a bound, a provisional one
# applies (the owner's decision of 2026-12-22).
GENE_DEPTH_METRIC = "gene_coverage.region_depth"
PROVISIONAL_ASSESSED_FROM = 20.0
PROVISIONAL_NOT_ASSESSED_BELOW = 10.0

# Every gene of the assembly but the pseudogenes, on its main transcript; a gene on both X and Y (the
# pseudo-autosomal regions) on X, where the reads are aligned.
_GENE_EXONS_SQL = text(
    f"""
    SELECT DISTINCT ON ({GENE_NAME_SQL})
        {GENE_NAME_SQL} AS gene,
        g.chr,
        {EXON_COLUMNS_SQL}
    FROM genes AS g
    WHERE g.assembly_id = CAST(:assembly_id AS uuid)
      AND jsonb_array_length(g.exons) > 0
      AND COALESCE(g.extra ->> 'gene_type', '') NOT LIKE '%pseudogene'
    ORDER BY
        {GENE_NAME_SQL},
        g.chr = 'Y',
        {MAIN_TRANSCRIPT_ORDER_SQL}
    """
)

_REPLACE_SQL = text(
    """
    INSERT INTO sample_gene_depths (sample_id, family_id, analysis, filename, region_length, genes)
    VALUES (
        CAST(:sample_id AS uuid), CAST(:family_id AS uuid), :analysis, :filename, :region_length,
        CAST(:genes AS jsonb)
    )
    ON CONFLICT (sample_id, analysis) DO UPDATE
    SET filename = EXCLUDED.filename,
        region_length = EXCLUDED.region_length,
        genes = EXCLUDED.genes,
        uploaded_at = timezone('utc', now())
    """
)

_FAMILY_DEPTHS_SQL = text(
    """
    SELECT d.sample_id::text AS sample_uuid,
           d.analysis,
           d.filename,
           d.region_length,
           d.uploaded_at,
           COALESCE(
               -- None asked for: the stored genes, some fifty thousand, are not read.
               CASE WHEN cardinality(CAST(:genes AS text[])) > 0 THEN (
                   SELECT jsonb_object_agg(upper(gene.key), gene.value)
                   FROM jsonb_each(d.genes) AS gene
                   WHERE upper(gene.key) = ANY(CAST(:genes AS text[]))
               ) END,
               '{}'::jsonb
           ) AS genes
    FROM sample_gene_depths AS d
    WHERE d.family_id = CAST(:family_uuid AS uuid)
    """
)


@dataclass(frozen=True, slots=True)
class SampleGeneDepths:
    """A sample's stored depths of the genes asked for, each by its symbol in capitals, with the
    file they were read from, its regions' median length over exons and when it was imported."""

    sample: str
    filename: str
    region_length: int
    loaded_at: datetime
    genes: Mapping[str, GeneDepth]


async def fetch_gene_exons(session: AsyncSession, assembly_id: str | None) -> list[GeneExons]:
    """The genes a sample's depth is read of; none where the assembly holds no gene reference."""
    if not assembly_id:
        return []
    rows = (await session.execute(_GENE_EXONS_SQL, {"assembly_id": assembly_id})).mappings().all()
    return [
        GeneExons(
            gene=row["gene"],
            chrom=row["chr"],
            exons=tuple(zip(row["exon_starts"], row["exon_ends"], strict=True)),
        )
        for row in rows
    ]


async def replace_sample_gene_depths(
    session: AsyncSession, *, sample_context: SampleMetadataContext, analysis: str, filename: str, depths: RegionDepths
) -> None:
    """Store the sample's depths of ``analysis`` in place of its earlier ones, and commit."""
    await session.execute(
        _REPLACE_SQL,
        {
            "sample_id": sample_context.sample_uuid,
            "family_id": sample_context.family_uuid,
            "analysis": analysis,
            "filename": filename,
            "region_length": depths.region_length,
            # A list per gene, in the order of ``GeneDepth``'s fields: some fifty thousand genes.
            "genes": json.dumps({gene: astuple(depth) for gene, depth in depths.genes.items()}),
        },
    )
    await session.commit()


async def family_gene_depths(
    session: AsyncSession,
    context: FamilyMetadataContext,
    *,
    analysis: str | None,
    held: frozenset[str],
    genes: Collection[str],
) -> list[SampleGeneDepths]:
    """The depths of ``genes`` (symbols in capitals) of each member with a per-gene depth of
    ``analysis`` (None: the family holds no analysis), or of a package that named none of the
    analyses the family holds (``held``), in the family's order of samples."""
    rows = (
        await session.execute(_FAMILY_DEPTHS_SQL, {"family_uuid": context.family_uuid, "genes": sorted(genes)})
    ).mappings().all()
    # The analysis's own last, so that it is the one kept of a sample with both.
    by_sample = {
        row["sample_uuid"]: row
        for row in sorted(rows, key=lambda row: (row["analysis"] == analysis, row["analysis"]))
        if review_belongs(analysis, held, row["analysis"])
    }
    return [
        SampleGeneDepths(
            sample=sample,
            filename=row["filename"],
            region_length=row["region_length"],
            loaded_at=row["uploaded_at"],
            genes={gene: GeneDepth(*stored) for gene, stored in row["genes"].items()},
        )
        for sample_uuid, sample in context.sample_uuid_to_name.items()
        if (row := by_sample.get(sample_uuid)) is not None
    ]


async def resolve_gene_coverage_limits(
    session: AsyncSession, *, family_uuid: str, analysis: str | None
) -> GeneCoverageLimits:
    """The limits of the family's ``analysis``: each bound as its QC profiles set it
    (``resolve_analysis_qc_thresholds``), else the provisional one."""
    resolved = await resolve_analysis_qc_thresholds(session, family_uuid=family_uuid, analysis=analysis)
    bounds = resolved["thresholds"].get(GENE_DEPTH_METRIC, {})
    assessed, not_assessed = bounds.get("warn_value"), bounds.get("error_value")
    return GeneCoverageLimits(
        assessed_from=PROVISIONAL_ASSESSED_FROM if assessed is None else assessed,
        not_assessed_below=PROVISIONAL_NOT_ASSESSED_BELOW if not_assessed is None else not_assessed,
        assessed_profile=bounds.get("warn_profile_key"),
        not_assessed_profile=bounds.get("error_profile_key"),
    )
