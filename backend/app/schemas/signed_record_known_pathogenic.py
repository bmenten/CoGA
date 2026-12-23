"""The signed record's check for ClinVar (likely) pathogenic variants (``signed_record``: the snapshot
it belongs to; ``services/signed_record_known_pathogenic.py`` makes it).

A record of a rare-disease analysis says which release was read, from how many stars on, in which
genes, what was found there and whether it was reviewed, and how many variants were left out for each
reason. The words are the frontend's (``knownPathogenicWording.ts``), from these values alone.
"""

from __future__ import annotations

from typing import List, Literal, Optional

from .signed_record_base import SnapshotGenePanel, SnapshotModel

# Whether the check was made: with a release, of an analysis that holds small variants of one of the
# people read (the affected members, or every member where none is affected).
KnownPathogenicStatus = Literal["checked", "no_small_variants", "no_clinvar_release"]
# Why every gene was read, not those of the marked searches alone.
EveryGeneReason = Literal["no_marked_search", "panel_not_held", "marks_not_read"]


class SnapshotKnownPathogenicCarrier(SnapshotModel):
    """A member's call of the allele, as the caller made it."""

    sample: str
    genotype: str
    depth: Optional[int]
    # The share of the reads that hold the allele: on the mtDNA, its level.
    fraction: Optional[float]
    # The filters of its caller the call failed.
    failed_filters: List[str]


class SnapshotKnownPathogenicClinvar(SnapshotModel):
    classification: str
    stars: int


class SnapshotSecondHit(SnapshotModel):
    """What may hit the gene's other copy, each named: small variants and SVs."""

    variants: List[str]
    # False: the SVs could not be read, so one of them may.
    structural_variants_read: bool


class SnapshotSecondaryFinding(SnapshotModel):
    """The gene's place on the ACMG list of secondary findings, with which variants the list asks to
    report, in its own words. ``possible``: false where it asks for two and the variant is one."""

    gene: str
    list_version: Optional[str]
    variants_to_report: Optional[str]
    possible: bool


class SnapshotKnownPathogenicVariant(SnapshotModel):
    """An allele ClinVar classifies (likely) pathogenic, and who carries it: the affected members, or
    every member where none is affected."""

    variant_id: str
    # The gene of its transcript as the variant page heads it, and what a reader knows it by: that
    # gene and its HGVS.
    gene: Optional[str]
    name: str
    # The genes it was judged in: ClinVar's, else those of its annotation.
    genes: List[str]
    carriers: List[SnapshotKnownPathogenicCarrier]
    clinvar: SnapshotKnownPathogenicClinvar
    # Null unless one copy is not enough: the gene is known for recessive disease alone, or the ACMG
    # list asks for two variants.
    second_hit: Optional[SnapshotSecondHit]
    secondary_finding: Optional[SnapshotSecondaryFinding]
    # Its review holds a class, a tag or a note.
    reviewed: bool


class SnapshotKnownPathogenicLeftOut(SnapshotModel):
    """How many variants nobody reviewed are not named, each counted for the first reason that holds."""

    fewer_stars: int
    outside_searches: int
    recessive_carriers: int


class SnapshotKnownPathogenic(SnapshotModel):
    status: KnownPathogenicStatus
    # The people read of whom the analysis holds no small-variant call, by each of their samples: the
    # check says nothing of them.
    without_calls: List[str]
    # Null without a release: then nothing was checked.
    clinvar_release: Optional[str]
    min_stars: int
    # Null: the genes of the marked searches.
    every_gene: Optional[EveryGeneReason]
    # The panels of the marked searches whose genes at that version CoGA no longer holds.
    panels_not_held: List[SnapshotGenePanel]
    variants: List[SnapshotKnownPathogenicVariant]
    left_out: SnapshotKnownPathogenicLeftOut
    # The genes of the variants above of which it is not known whether the ACMG list holds them.
    secondary_finding_not_known: List[str]
