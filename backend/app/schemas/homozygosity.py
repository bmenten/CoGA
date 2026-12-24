"""A family's homozygous stretches and parental origin (``services/family_homozygosity.py``): what
the Sample QC page shows and what the signed record freezes, one model for both. Every sentence is
written by the service, so the page and the record say the same."""

from __future__ import annotations

from typing import Dict, List, Literal, Optional

from pydantic import BaseModel


class HomozygosityLimitsOut(BaseModel):
    """The limits the genotypes were read with (``services/homozygosity.py``)."""

    window: int
    min_length: int
    max_gap: int
    min_genotype_quality: int
    min_depth: int
    min_window_snvs: int
    min_homozygous_share: float
    min_one_parent_share: float
    min_one_parent_sites: int
    max_deletion_depth: float
    min_named_share: float
    max_one_chromosome_share: float
    warning_share: float


class HomozygousStretchOut(BaseModel):
    chromosome: str
    start: int
    end: int
    # The share of its SNVs that are heterozygous.
    het_share: float
    # Its depth over the member's typical one; None when the caller gives no depth.
    depth_ratio: Optional[float]


class MemberHomozygosityOut(BaseModel):
    """One sample's homozygous stretches. ``read_length`` is the length of the autosomes that could
    be read, 0 when the callset holds no call of the sample; ``share`` is ``total_length`` over it."""

    sample_id: str
    message: str
    stretches: List[HomozygousStretchOut]
    total_length: int
    read_length: int
    share: Optional[float]
    not_read: List[str]
    # The relationships of the sample's parents the share can fit; empty when none is named.
    relationships: List[str]
    # What the share says of the parents; None when nothing was read.
    relatedness: Optional[str]
    # The finding is a sensitive one: the sentence that says so.
    warning: Optional[str]


class OneParentRegionOut(BaseModel):
    """A region where a child shows one parent's alleles alone."""

    chromosome: str
    start: int
    end: int
    # The parent whose alleles are seen.
    parent: Literal["father", "mother"]
    # The sites where the parents are homozygous for different alleles, and those of them at which
    # the child shows this parent's allele alone.
    sites: int
    supporting: int
    depth_ratio: Optional[float]
    # What the depth makes of it: a deletion of the other parent's copy, or a possible UPD.
    reading: Literal["possible_upd", "deletion"]
    # The deletions CoGA holds for the child over at least half of it.
    deletions: List[str]
    message: str


class TrioOriginOut(BaseModel):
    """Whether a child shows both parents' alleles, by the samples read of the three. ``read`` is
    false when the samples do not fit the pedigree or could not be checked, which ``message`` says."""

    child: str
    father: str
    mother: str
    read: bool
    message: str
    regions: List[OneParentRegionOut]
    not_read: List[str]


class FamilyHomozygosityOut(BaseModel):
    """``not_assessed`` for a family the reading does not cover, which ``message`` explains: not the
    same as a family read without a finding."""

    status: Literal["assessed", "not_assessed"]
    message: Optional[str]
    callset: Optional[str]
    members: List[MemberHomozygosityOut]
    trios: List[TrioOriginOut]
    # The shares a child of related parents is expected to hold, and what the reading cannot show.
    expected: str
    not_shown: str
    # The autosomes' lengths, for drawing; empty for an assembly CoGA lists none of.
    chromosome_lengths: Dict[str, int]
    limits: HomozygosityLimitsOut
