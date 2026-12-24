"""The signed record's second hits (``signed_record``: the snapshot they belong to;
``services/signed_record_second_hits.py`` makes them): which reported variants hit the two copies of one
gene, or may, one of them an SV, and the cut-offs both passed.

No number of other families is in it: each import can move it. The limit on that number is.
"""

from __future__ import annotations

from typing import List, Literal, Optional

from .signed_record_base import Number, SnapshotModel


class SnapshotSecondHitSmallCutOffs(SnapshotModel):
    """What a small variant passed: the *Compound het* preset (``second_hit_small_variants``)."""

    impacts: List[str]
    canonical_transcript_only: bool
    # A variant of another impact passes with this SpliceAI delta score.
    min_spliceai: Number
    max_gnomad_af: Number
    max_gnomad_popmax_af: Number
    # The other families in CoGA that carry it, at most.
    max_other_families: int
    # A variant ClinVar calls (likely) pathogenic passes whatever its impact and frequency.
    clinvar_pathogenic_passes: bool
    # In every affected member.
    min_genotype_quality: Number
    min_depth: int
    min_allele_fraction: Number
    min_alt_reads: int


class SnapshotSecondHitSvCutOffs(SnapshotModel):
    """What an SV passed (``sv_second_hit_partners``): its population frequency lies below the limit. An SV
    that the review of the analysis signed out puts in class 4 or 5 and a known syndrome's loss or gain pass
    whatever their frequency."""

    population_af_below: Number
    # The other families in CoGA that have it, at most.
    max_other_families: int
    min_supporting_reads: int


class SnapshotSecondHitCutOffs(SnapshotModel):
    small_variants: SnapshotSecondHitSmallCutOffs
    structural_variants: SnapshotSecondHitSvCutOffs


class SnapshotSecondHitVariant(SnapshotModel):
    """A reported variant of a pair, by the ID it is reported under, and what names it to a reader."""

    kind: Literal["small_variant", "structural_variant"]
    variant_id: str
    name: str


class SnapshotSecondHitPair(SnapshotModel):
    """Two reported variants of one gene, the SV first; of two SVs, the first by place."""

    gene: str
    variant: SnapshotSecondHitVariant
    partner: SnapshotSecondHitVariant
    # Two on one copy are no pair. What the phase rests on: the reads, the parents' or relatives' calls,
    # or that one lies on the only copy the other, a deletion, leaves; null for an unknown phase.
    phase: Literal["trans", "unknown"]
    phase_evidence: Optional[Literal["only_copy", "read", "segregation"]]


class SnapshotSecondHits(SnapshotModel):
    """The pairs among the reported variants. ``cut_offs`` is null, and no pair was looked for, where there
    can be none: no reported SV beside another reported variant, or no affected member."""

    cut_offs: Optional[SnapshotSecondHitCutOffs]
    pairs: List[SnapshotSecondHitPair]
