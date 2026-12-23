"""How deep each chromosome of a whole genome was read, against the sample's own autosomes: the
*Depth per chromosome* of the Sample QC.

An import keeps the mean depth mosdepth gives each chromosome in the sample's sequencing QC
(``family_package_qc.parse_mosdepth_summary_text``). Against the median of the autosomes it reads
about 1 for a chromosome in two copies, 1.5 in three and 0.5 in one. It is shown without a verdict
and judged by no check (the owner's decision of 2026-12-22): chrY's mean also spreads over the part
no read maps to, so one copy of it reads well below 0.5, and what a whole-chromosome or
sex-chromosome finding means is for the lab director. Only a whole genome's depth is read so: a
panel's or an enriched region's lies on its targets, and a chromosome's mean says how many it holds.
"""

from __future__ import annotations

from collections.abc import Mapping
from statistics import median

from ..schemas.chromosome_depth import ChromosomeDepthOut, FamilyChromosomeDepthOut, SampleChromosomeDepthOut
from .data_scope import AUTOSOMES, normalize_chromosome
from .family_analysis_types import WHOLE_GENOME_ANALYSIS_TYPES, analysis_type_of
from .family_metadata_context import FamilyMetadataContext

SHOWN_CHROMOSOMES = (*(str(number) for number in range(1, 23)), "X", "Y")


def sample_chromosome_depth(
    sample_id: str, analysis: str, mean_depths: Mapping[str, float]
) -> SampleChromosomeDepthOut | None:
    """The sample's depth per chromosome; None without a depth on its autosomes to read it against."""
    depths = {normalize_chromosome(contig): depth for contig, depth in mean_depths.items()}
    typical = median([depths[name] for name in AUTOSOMES if name in depths] or [0.0])
    if typical <= 0:
        return None
    return SampleChromosomeDepthOut(
        sample_id=sample_id,
        analysis=analysis,
        autosome_depth=typical,
        chromosomes=[
            ChromosomeDepthOut(chromosome=name, mean_depth=depths[name], ratio=round(depths[name] / typical, 3))
            for name in SHOWN_CHROMOSOMES
            if name in depths
        ],
    )


def family_chromosome_depth(context: FamilyMetadataContext) -> FamilyChromosomeDepthOut:
    """Each sample's depth per chromosome, of each whole-genome analysis whose QC holds one."""
    samples: list[SampleChromosomeDepthOut] = []
    for row in context.sample_rows:
        by_analysis = (row["sample_metadata"] or {}).get("sequencing_qc") or {}
        for analysis, metrics in sorted(by_analysis.items()):
            mean_depths = (metrics.get("depth") or {}).get("mean_depth_by_chromosome")
            if not mean_depths or analysis_type_of(analysis) not in WHOLE_GENOME_ANALYSIS_TYPES:
                continue
            if (depth := sample_chromosome_depth(row["sample_id"], analysis, mean_depths)) is not None:
                samples.append(depth)
    return FamilyChromosomeDepthOut(samples=samples)
