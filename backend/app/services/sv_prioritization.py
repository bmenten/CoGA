"""The SV ranking's score: what a structural variant does to the genes it lies in, how rare it
is, how it segregates and how well its genes fit the phenotype (the owner's decisions of
2 December 2026).

An SV has none of the per-variant predictors a small variant is scored with (CADD, REVEL,
SpliceAI), so its pathogenicity is read from what it does to each gene of the assembly's
transcripts it lies in (``sv_gene_location``), with what the gene reference says of that gene
(``sv_gene_ranking``). Its caller's gene list, which can name the genes beside it as well, and
its caller's pLI are not read.

* The SV changes a gene when it removes or adds a copy of its exons, when a breakend's end lies
  in it (in an exon or an intron, the break cuts it), or when another event (an insertion, an
  inversion with an end in the gene) overlaps its exons. An inversion that holds a gene whole
  moves it intact, and a CNV whose carriers keep their copies changes nothing.
* An SV that changes a gene scores by its event: a loss 0.7, a gain 0.5, a breakend 0.6, an
  insertion 0.5, an inversion 0.45, any other 0.4. It scores at least 0.9 when a gene it changes
  is dosage sensitive by the curation its SV card ranks it on (``sv_gene_ranking.ranked_dosage``):
  ClinGen's score 3 or 2, or, for haploinsufficiency, a gnomAD pLI of 0.9 or more. A gain that
  spans a gene whole reads its triplosensitivity; one over part of it reads its
  haploinsufficiency only where it lies inside the gene, over neither its first exon nor its
  last (ACMG/ClinGen CNV 2I), as a gain with an end outside the gene leaves a whole copy of it
  (2J, 2K). Three changed genes add 0.1 and 25 add 0.2, where the ACMG/ClinGen CNV guideline
  starts counting a loss's genes. No SV scores above 0.9, the ceiling of a small variant's
  predictors.
* An SV that lies in a gene but changes none scores 0.2: in an intron, or an inversion holding
  the gene whole. An SV outside every gene scores 0.15, whatever genes its caller names beside it.
* Where the assembly holds no transcripts, nothing is known about the genes, and the SV scores by
  its event alone.

Rarity, segregation and the phenotype weigh as for a small variant (``variant_prioritization``).
The phenotype is matched on every gene the SV lies in, in an intron too, and for an SV outside
every gene on the nearest gene on each side (``sv_gene_location.fetch_flanking_genes``): an SV
that disturbs the regulation of a gene that fits the phenotype well can rise.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import SvGeneLocationOut, SvGeneOverlapBase, SvGeneOverlapOut
from .clickhouse_variant_records import StructuralVariantRecord
from .family_variant_filters import is_translocation_sv_type
from .sv_copy_change import COPY_GAIN, COPY_LOSS, COPY_NUMBER_SV_TYPE, CopyChange, sv_kind
from .sv_gene_location import (
    SvGeneLocation,
    fetch_flanking_genes,
    fetch_sv_gene_locations,
    longest_transcript,
)
from .sv_gene_ranking import GeneReference, fetch_gene_references, ranked_location
from .variant_prioritization import (
    MAX_PREDICTOR_PATHOGENICITY,
    PLI_CONSTRAINED,
    VariantScore,
    combine,
    frequency_score,
    segregation_weight,
)

# What an SV that changes a gene scores by its event: a copy-number change by its direction
# (``sv_copy_change.copy_change``), so a DEL:ME and a CNV loss score as a deletion; any other by
# its type without subtypes.
_COPY_CHANGE_VALUE: Final[Mapping[CopyChange, float]] = {COPY_LOSS: 0.7, COPY_GAIN: 0.5}
_TYPE_VALUE: Final[Mapping[str, float]] = {"BND": 0.6, "TRA": 0.6, "INS": 0.5, "INV": 0.45}
_OTHER_VALUE = 0.4
# An SV that lies in a gene but changes none, and one outside every gene.
_IN_GENE_UNCHANGED = 0.2
_INTERGENIC = 0.15
# A changed gene that is dosage sensitive: ClinGen's sufficient (3) or emerging (2) evidence, or,
# for haploinsufficiency, a pLI of PLI_CONSTRAINED or more, as a small variant's loss of function
# in a LoF-intolerant gene.
_DOSAGE_SENSITIVE_SCORES = frozenset({2, 3})
_DOSAGE_SENSITIVE_VALUE = 0.9
# What the number of changed genes adds, the largest step reached.
_GENE_COUNT_STEPS: Final[tuple[tuple[int, float], ...]] = ((25, 0.2), (3, 0.1))


def event_value(sv_type: str | None, copy_change: CopyChange | None) -> float:
    """What an SV of ``sv_type`` making ``copy_change`` scores by its event alone."""
    if copy_change is not None:
        return _COPY_CHANGE_VALUE[copy_change]
    return _TYPE_VALUE.get(sv_kind(sv_type), _OTHER_VALUE)


def changes_gene(gene: SvGeneOverlapBase, *, sv_type: str | None, copy_change: CopyChange | None) -> bool:
    """Whether an SV of ``sv_type`` making ``copy_change`` changes ``gene``, which it lies in."""
    if is_translocation_sv_type(sv_type):
        # A breakend lies in the gene only at an end, which cuts it, in an exon or an intron.
        return True
    if not gene.exons:
        return False
    if copy_change is not None:
        return True
    kind = sv_kind(sv_type)
    return kind != COPY_NUMBER_SV_TYPE and not (kind == "INV" and gene.whole_transcript)


def _leaves_a_whole_copy(gene: SvGeneOverlapOut, copy_change: CopyChange | None) -> bool:
    """Whether a gain over part of ``gene`` has an end outside it: over its first exon or its last."""
    return (
        copy_change == COPY_GAIN
        and not gene.whole_transcript
        and (1 in gene.exons or gene.exon_count in gene.exons)
    )


def _dosage_sensitive(gene: SvGeneOverlapOut, copy_change: CopyChange | None) -> bool:
    if _leaves_a_whole_copy(gene, copy_change):
        return False
    if gene.ranked_dosage_score in _DOSAGE_SENSITIVE_SCORES:
        return True
    return (
        gene.ranked_dosage == "haploinsufficiency"
        and gene.pli is not None
        and PLI_CONSTRAINED <= gene.pli <= 1.0
    )


def _gene_count_value(changed: int) -> float:
    return next((value for least, value in _GENE_COUNT_STEPS if changed >= least), 0.0)


def structural_pathogenicity_score(
    *, sv_type: str | None, copy_change: CopyChange | None, location: SvGeneLocationOut | None
) -> float:
    """An SV's predicted impact in [0, 0.9] (see the module docstring).

    ``copy_change`` is the SV's copy-number change (``sv_copy_change.copy_change``), and
    ``location`` where it lies against the genes with the gene reference's facts on each
    (``sv_gene_ranking.ranked_location``): None where the assembly holds no transcripts.
    """
    value = event_value(sv_type, copy_change)
    if location is None:
        return value
    changed = [gene for gene in location.genes if changes_gene(gene, sv_type=sv_type, copy_change=copy_change)]
    if not changed:
        return _INTERGENIC if location.location == "intergenic" else _IN_GENE_UNCHANGED
    if any(_dosage_sensitive(gene, copy_change) for gene in changed):
        value = max(value, _DOSAGE_SENSITIVE_VALUE)
    return min(MAX_PREDICTOR_PATHOGENICITY, value + _gene_count_value(len(changed)))


@dataclass(frozen=True, slots=True)
class SvGenes:
    """The genes of the SVs a ranking scores, keyed by variant id: where each lies against them
    (``sv_gene_location``, none where the assembly holds no transcripts), the gene reference's
    facts on every gene they lie in, and the genes beside each SV outside every gene."""

    locations: Mapping[str, SvGeneLocation]
    references: Mapping[str, GeneReference]
    flanking: Mapping[str, Sequence[str]]

    def located(self, variant_id: str, copy_change: CopyChange | None) -> SvGeneLocationOut | None:
        """Where the SV lies, each gene with the reference's facts, read for ``copy_change``."""
        location = self.locations.get(variant_id)
        return None if location is None else ranked_location(location, self.references, copy_change)

    def phenotype_genes(self, variant_id: str) -> list[str]:
        """The genes the SV's phenotype match reads: every gene it lies in, else the genes beside
        it; none where the assembly holds no transcripts."""
        location = self.locations.get(variant_id)
        if location is None:
            return []
        return [gene.gene for gene in location.genes] or list(self.flanking.get(variant_id, ()))


async def read_sv_genes(
    session: AsyncSession, *, assembly_id: str | None, records: Sequence[StructuralVariantRecord]
) -> SvGenes:
    """The genes the ranking reads for ``records``: where each lies, the gene reference's facts
    on the genes they lie in, and the genes beside those outside every gene. The assembly's
    longest transcript, which bounds both reads by locus, is read once."""
    longest = await longest_transcript(session, assembly_id) if assembly_id and records else None
    locations = await fetch_sv_gene_locations(
        session, assembly_id=assembly_id, records=records, longest=longest
    )
    references = await fetch_gene_references(
        session,
        assembly_id=assembly_id,
        symbols=(gene.gene for location in locations.values() for gene in location.genes),
    )
    intergenic = [
        record
        for record in records
        if record.variant_id in locations and locations[record.variant_id].location == "intergenic"
    ]
    flanking = await fetch_flanking_genes(
        session, assembly_id=assembly_id, records=intergenic, longest=longest
    )
    return SvGenes(locations=locations, references=references, flanking=flanking)


def score_structural_variant(
    *,
    sv_type: str | None,
    copy_change: CopyChange | None,
    location: SvGeneLocationOut | None,
    control_af: float | None,
    population_af: float | None,
    segregation_modes: list[str],
    phenotype_score: float | None,
    segregation_evaluated: bool = True,
) -> VariantScore:
    """The SV's score for ranking within its family, its pathogenicity as
    ``structural_pathogenicity_score`` reads it."""
    pathogenicity = structural_pathogenicity_score(sv_type=sv_type, copy_change=copy_change, location=location)
    # Rarer is more interesting: the population AF, else the cohort control AF, in the
    # small-variant rarity bands.
    frequency = frequency_score(gnomad_popmax_af=population_af, gnomad_af=control_af)
    seg_weight = segregation_weight(segregation_modes, evaluated=segregation_evaluated)
    variant_score = pathogenicity * frequency * seg_weight
    return VariantScore(
        pathogenicity=pathogenicity,
        frequency=frequency,
        segregation_weight=seg_weight,
        variant_score=variant_score,
        phenotype_score=phenotype_score,
        combined_score=combine(variant_score, phenotype_score),
        segregation_modes=list(segregation_modes),
    )
