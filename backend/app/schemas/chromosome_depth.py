"""How deep each chromosome of a genome was read, against the sample's own autosomes."""

from typing import List

from pydantic import BaseModel


class ChromosomeDepthOut(BaseModel):
    chromosome: str  # "1" to "22", "X" or "Y"
    mean_depth: float
    ratio: float  # to the median of the sample's autosomes


class SampleChromosomeDepthOut(BaseModel):
    sample_id: str
    analysis: str  # the analysis whose sequencing QC holds the depth, by its key
    autosome_depth: float  # the median of the autosomes' mean depths
    chromosomes: List[ChromosomeDepthOut]


class FamilyChromosomeDepthOut(BaseModel):
    """One entry per sample and whole-genome analysis with a depth per chromosome; no verdict."""

    samples: List[SampleChromosomeDepthOut]
