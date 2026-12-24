"""The signed record's repeat-expansion and Paraphase sections, and the reviews of their
findings (``signed_record``: the snapshot these belong to).

The sections freeze every call as the repeat and Paraphase pages classify it
(``services/signed_record_findings.py``: ``repeat_expansion_calls``, ``paraphase_results``),
and the loci and regions that gave no answer (``services/unanswered_loci.py``). A
review of a locus or region froze the calls it rests on when it was saved
(``finding_review_pg``): a repeat review's evidence is the locus entry whole; a Paraphase
review's is the region's entry without the time each result was loaded, which no call depends
on.
"""

from __future__ import annotations

from typing import Dict, List, Literal, Optional

from pydantic import JsonValue

from .pgt import PgtEmbryoConclusionOut
from .signed_record_base import Number, SnapshotModel
from .signed_record_known_pathogenic import SnapshotKnownPathogenicVariant
from .tracks import (
    RepeatAlleleParentOut,
    RepeatCountUnitWarningOut,
    RepeatInheritanceReading,
    RepeatParentalFitOut,
    RepeatStatus,
    UnansweredLociOut,
)

FindingKind = Literal["repeat", "paraphase"]
# The findings a sign-out lists as not finished, and why (``services/unfinished_reviews.py``).
UnfinishedKind = Literal[
    "small_variant",
    "structural_variant",
    "repeat",
    "paraphase",
    "nipt_candidate",
    "cnipt_target",
    "uniparental_disomy",
    "pgt_embryo",
]
UnfinishedReason = Literal[
    "clinvar_pathogenic",
    "clinvar_not_checked",
    "no_review",
    "unreadable",
    "result_changed",
    "to_review",
    "awaiting_validation",
    "validation_not_confirmed",
    "to_confirm",
    "no_conclusion",
    "concluded_without_call",
]


# --- Repeat expansions ---------------------------------------------------------------------


class SnapshotRepeatCatalogue(SnapshotModel):
    """The TRGT catalogue the calls were classified against, by its content."""

    loci: int
    sources: List[str]
    digest: str


class SnapshotRepeatThresholds(SnapshotModel):
    intermediate_min: Optional[int]
    premutation_min: Optional[int]
    pathogenic_min: Optional[int]
    benign_min: Optional[int]
    benign_max: Optional[int]
    pathogenic_max: Optional[int]


class SnapshotCountUnits(SnapshotModel):
    """QA's record of a locus's counting units: its count correction, the reason, by whom and
    when (CLIN-57)."""

    count_offset: int
    reason: Optional[str]
    updated_by: Optional[str]
    updated_at: Optional[str]


class SnapshotRepeatAllele(SnapshotModel):
    repeat_count: Optional[int]
    trgt_repeat_count: Optional[int]
    bp_length: Optional[int]
    length_range: Optional[str]
    support_reads: Optional[int]
    purity: Optional[float]
    methylation: Optional[float]
    interruption_label: Optional[str]
    status: RepeatStatus
    count_unit_warning: Optional[RepeatCountUnitWarningOut]
    parents: Optional[List[RepeatAlleleParentOut]]


class SnapshotRepeatCall(SnapshotModel):
    sample: str
    genotype: Optional[str]
    status: RepeatStatus
    inheritance_reading: Optional[RepeatInheritanceReading]
    parental_fit: Optional[RepeatParentalFitOut]
    note: Optional[str]
    alleles: List[SnapshotRepeatAllele]


class SnapshotRepeatLocus(SnapshotModel):
    locus_id: str
    gene: Optional[str]
    disease: Optional[str]
    inheritance: Optional[str]
    chrom: str
    start: int
    end: int
    motif: Optional[str]
    thresholds: SnapshotRepeatThresholds
    status: RepeatStatus
    count_units: SnapshotCountUnits
    calls: List[SnapshotRepeatCall]


class SnapshotRepeatExpansions(SnapshotModel):
    catalogue: SnapshotRepeatCatalogue
    count_unit_margin: int
    loci: List[SnapshotRepeatLocus]
    # The loci without an answer; null in a record without a call.
    unanswered: Optional[UnansweredLociOut]


# --- Paraphase ----------------------------------------------------------------------------


class SnapshotParaphaseCatalogue(SnapshotModel):
    """The catalogue of medically relevant Paraphase regions the statuses were read with."""

    regions: int
    digest: str


class SnapshotParaphaseCopyNumber(SnapshotModel):
    key: str
    label: str
    value: Optional[Number]


class SnapshotParaphaseAlleleReading(SnapshotModel):
    """What a region's allele rule read of a call, as Paraphase gave it."""

    alleles: JsonValue
    phasing_success: JsonValue


class SnapshotParaphaseEvidenceSample(SnapshotModel):
    """A member's Paraphase result at a region, as a review's evidence froze it: without the
    time it was loaded."""

    sample: str
    status: Optional[str]
    copy_number_signal: bool
    total_cn: Optional[int]
    gene_cn: Optional[int]
    highest_total_cn: Optional[int]
    sample_sex: Optional[str]
    copy_number: List[SnapshotParaphaseCopyNumber]
    fusion_count: Optional[int]
    allele_reading: Optional[SnapshotParaphaseAlleleReading]


class SnapshotParaphaseSample(SnapshotParaphaseEvidenceSample):
    """A member's Paraphase result at a region, as the section freezes it."""

    loaded_at: Optional[str]


class _SnapshotParaphaseGeneBase(SnapshotModel):
    gene: str
    region_id: Optional[str]
    region: Optional[str]
    medically_relevant: bool
    # The region catalogue's rules, as it states them.
    status_rule: Optional[Dict[str, JsonValue]]
    allele_rule: Optional[Dict[str, JsonValue]]
    expected_copy_number: Optional[Dict[str, List[Number]]]


class SnapshotParaphaseEvidenceGene(_SnapshotParaphaseGeneBase):
    """A region's results, as a review's evidence froze them (``paraphase_region_evidence``)."""

    samples: List[SnapshotParaphaseEvidenceSample]


class SnapshotParaphaseGene(_SnapshotParaphaseGeneBase):
    samples: List[SnapshotParaphaseSample]


class SnapshotParaphase(SnapshotModel):
    catalogue: SnapshotParaphaseCatalogue
    genes: List[SnapshotParaphaseGene]
    # The regions without an answer; null in a record without a result.
    unanswered: Optional[UnansweredLociOut]


# --- The reviews of repeat loci and Paraphase regions (REQ-TRACE-017) ---------------------------


FindingDriftStatus = Literal["unchanged", "changed", "no_snapshot", "not_found", "unverifiable"]


class SnapshotFindingDrift(SnapshotModel):
    """Whether the calls a review froze are the calls now (``finding_review_pg.finding_drift``)."""

    status: FindingDriftStatus
    changes: List[str]


class SnapshotRepeatReviewEvidence(SnapshotModel):
    captured_at: str
    evidence: SnapshotRepeatLocus


class SnapshotParaphaseReviewEvidence(SnapshotModel):
    captured_at: str
    evidence: SnapshotParaphaseEvidenceGene


class SnapshotFindingReview(SnapshotModel):
    """What a review of a repeat locus and of a Paraphase region records alike
    (``finding_review_pg._recorded_review``); each kind adds the calls it froze."""

    key: str
    classification: Optional[str]
    classification_label: Optional[str]
    tags: List[str]
    reported: bool
    note: Optional[str]
    reviewed_by: Optional[str]
    reviewed_at: Optional[str]
    drift: SnapshotFindingDrift


class SnapshotRepeatReview(SnapshotFindingReview):
    evidence_snapshot: Optional[SnapshotRepeatReviewEvidence]


class SnapshotParaphaseReview(SnapshotFindingReview):
    evidence_snapshot: Optional[SnapshotParaphaseReviewEvidence]


class SnapshotFindingDriftItem(SnapshotModel):
    kind: FindingKind
    key: str
    classification: Optional[str]
    reported: bool
    status: Literal["changed", "no_snapshot", "not_found", "unverifiable"]
    changes: List[str]


class SnapshotFindingReviewDrift(SnapshotModel):
    checked: int
    drifted_count: int
    drifted: List[SnapshotFindingDriftItem]


class SnapshotUnreviewedSample(SnapshotModel):
    sample: Optional[str]
    status: Optional[str]
    # A repeat call within the count-unit margin of a classification boundary.
    near_boundary: bool


class SnapshotUnreviewedFinding(SnapshotModel):
    """A finding whose review is not finished (gate 8), and why: ``key`` is a variant ID, a
    repeat locus, a Paraphase region or a conventional NIPT's target (none: the calls of its kind
    could not be read, or the check for ClinVar pathogenic variants could not be made: ``status``
    says why). An abnormal repeat or Paraphase call without a review names the members it
    is of, and a repeat its locus's ``status``; a conventional NIPT's target names its maternal
    plasma with the target's verdict; a ClinVar pathogenic variant holds what the check found of it,
    per allele of its record. A possible uniparental disomy's key is its region
    (``chromosome:start-end``), and its sample the child. A PGT embryo's key is its sample, its ``status``
    CoGA's combined call, and ``conclusion`` what the analyst concluded of it, when they did."""

    kind: UnfinishedKind
    key: Optional[str]
    gene: Optional[str]
    reasons: List[UnfinishedReason]
    status: Optional[str]
    samples: List[SnapshotUnreviewedSample]
    known_pathogenic: List[SnapshotKnownPathogenicVariant]
    conclusion: Optional[PgtEmbryoConclusionOut]
