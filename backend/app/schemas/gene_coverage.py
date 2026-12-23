"""How deep a family's members were read over the genes of a panel (``services/gene_coverage``)."""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel

from ..services.gene_depth import GeneCoverageStatus

# A method that reads a gene whose reads or whose disease allele a depth does not judge.
GeneMethod = Literal["paraphase", "repeats"]


class GeneCoverageLimitsOut(BaseModel):
    """The depths, in x, a gene's regions are read against, each with the QC profile that set it
    (null: provisional, no profile sets it)."""

    assessed_from: float
    not_assessed_below: float
    assessed_profile: Optional[str]
    not_assessed_profile: Optional[str]


class GeneCoverageSampleOut(BaseModel):
    """A member with a per-gene depth, and how many of the genes are of each status."""

    sample_id: str
    file: str
    # The median length of the file's regions over exons: a drop within a region does not show.
    region_length: int
    assessed: int
    partly: int
    not_assessed: int


class GeneCoverageCellOut(BaseModel):
    """A gene in one member; without a measured exon base, no depth."""

    sample_id: str
    status: GeneCoverageStatus
    mean: Optional[float]
    # The depth of the shallowest region over the gene's exons.
    lowest: Optional[float]
    measured_percent: float


class GeneMethodOut(BaseModel):
    """What a method that reads the gene too gave: the members of the page with an answer at every
    locus of the gene, and those without."""

    method: GeneMethod
    read_in: List[str]
    no_result_in: List[str]


class GeneCoverageGeneOut(BaseModel):
    gene: str
    # One cell per member of ``samples``, in its order.
    samples: List[GeneCoverageCellOut]
    # The members who carry a small variant of the gene that ClinVar or the analysis's own review
    # calls (likely) pathogenic.
    pathogenic_in: List[str]
    other_methods: List[GeneMethodOut]


class FamilyGeneCoverageOut(BaseModel):
    limits: GeneCoverageLimitsOut
    # The panel versions whose genes are read, by name and version; those CoGA no longer holds.
    panels: List[str]
    missing_panels: List[str]
    gene_count: int
    samples: List[GeneCoverageSampleOut]
    # The analysis's members whose package delivered no per-gene depth.
    without_depth: List[str]
    genes: List[GeneCoverageGeneOut]
