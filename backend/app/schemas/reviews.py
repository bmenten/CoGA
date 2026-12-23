"""Variant reviews, ACMG criteria, filter presets and review tags."""

from datetime import datetime
from typing import Annotated, Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .common import (
    ApiDocumentModel,
    CopyChange,
)
from .genes import InheritanceMode


class SmallVariantCompoundHetReviewOut(BaseModel):
    group_id: str
    partner_variant_ids: List[str] = Field(default_factory=list)
    gene: Optional[str] = None
    gene_id: Optional[str] = None
    classification: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    tag_metadata: Dict[str, Dict[str, Optional[datetime | str]]] = Field(default_factory=dict)
    note: Optional[str] = None
    phase_status: Optional[str] = None
    updated_by: Optional[str] = None
    updated_at: Optional[datetime] = None


class SmallVariantCompoundHetReviewUpdate(BaseModel):
    partner_variant_id: Optional[str] = None
    # The pair save writes the partner's review too, so it is checked like the variant's
    # own: the partner review's ``updated_at`` as the client loaded it, or null when it
    # loaded none. On a mismatch the save is refused with 409 and the partner's current
    # review. Left out, the partner's version is not checked; its review is still read
    # under its lock, so the save never writes an older copy of it back.
    partner_expected_updated_at: Optional[datetime] = None
    classification: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    note: Optional[str] = None


class ClassifiedFor(BaseModel):
    """The condition a variant's classification is for, and how that condition is inherited."""

    condition: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    # The condition's ID in Mondo or OMIM; None for one named in words alone.
    condition_id: Optional[Annotated[str, StringConstraints(pattern=r"^(MONDO|OMIM):\d{1,9}$")]] = None
    inheritance: Optional[InheritanceMode] = None


# The publications a criterion rests on, by PubMed ID.
CriterionPmids = Annotated[
    List[Annotated[str, StringConstraints(pattern=r"^[1-9]\d{0,8}$")]], Field(max_length=30)
]


class AcmgCriterionSelection(BaseModel):
    code: str
    strength: str
    accepted: bool = False
    # What CoGA read from the variant's data for the criterion.
    evidence: Optional[str] = None
    auto_suggested: bool = False
    # The reviewer's own ground for it, and the publications behind it.
    note: Optional[str] = Field(default=None, max_length=1000)
    pmids: CriterionPmids = Field(default_factory=list)


class AcmgClassificationPayload(BaseModel):
    criteria: List[AcmgCriterionSelection] = Field(default_factory=list)
    # Derived fields; recomputed server-side on write so they cannot drift.
    point_total: Optional[int] = None
    classification: Optional[str] = None
    # The VUS temperature (hot, warm, tepid, cool, cold or ice_cold: acmg_points.vus_tier_for_points);
    # only set when the class is VUS.
    vus_tier: Optional[str] = None


class CnvAcmgCriterion(BaseModel):
    code: str
    points: float = Field(default=0.0, allow_inf_nan=False)
    accepted: bool = False
    # The reviewer's note on it, which a suggestion prefills.
    evidence: Optional[str] = None
    auto_suggested: bool = False
    pmids: CriterionPmids = Field(default_factory=list)


class CnvAcmgClassificationPayload(BaseModel):
    """ClinGen 2019 copy-number classification (structural variants only)."""

    kind: CopyChange = "loss"
    criteria: List[CnvAcmgCriterion] = Field(default_factory=list)
    # Derived fields; recomputed server-side on write so they cannot drift.
    point_total: Optional[float] = Field(default=None, allow_inf_nan=False)
    classification: Optional[str] = None


class SmallVariantReviewOut(BaseModel):
    variant_id: str
    classification: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    tag_metadata: Dict[str, Dict[str, Optional[datetime | str]]] = Field(default_factory=dict)
    note: Optional[str] = None
    # Who wrote the note and when; set exactly when the note is. ``updated_by`` /
    # ``updated_at`` are the review's last save, which a tag or classification change makes too.
    note_updated_by: Optional[str] = None
    note_updated_at: Optional[datetime] = None
    updated_by: Optional[str] = None
    updated_at: Optional[datetime] = None
    compound_het: Optional[SmallVariantCompoundHetReviewOut] = None
    acmg: Optional[AcmgClassificationPayload] = None
    # CNV (ClinGen) classification — only populated for structural-variant reviews.
    cnv_acmg: Optional[CnvAcmgClassificationPayload] = None
    # A classification record is stored but does not validate, so ``acmg`` /
    # ``cnv_acmg`` is None although one exists — told apart from "never classified" so
    # the editor can warn before it is overwritten.
    acmg_unreadable: bool = False
    # None for a review without a class, and where the reviewer named no condition.
    classified_for: Optional[ClassifiedFor] = None
    # Who gave the review the class, scoring and condition it holds, and when; None for a review
    # with neither a class nor a scoring. A later save of a note or a tag is not theirs.
    classified_by: Optional[str] = None
    classified_at: Optional[datetime] = None


class EarlierClassCountOut(BaseModel):
    """How many of CoGA's other reviews of a variant give it one class."""

    classification: str
    reviews: int


class SignedClassificationOut(BaseModel):
    """The class the latest signed version of a review's analysis froze of the variant."""

    version: int
    signed_out_at: datetime
    classification: Optional[str] = None


class EarlierSvCallOut(BaseModel):
    """The SV another review classifies, where its own family's call lies: the same SV by its
    overlap (``sv_cohort_recurrence``), so not always on the same bases. ``type`` is without a
    subtype."""

    type: str
    chr: str
    start: int
    end: int


class EarlierClassificationOut(BaseModel):
    """Another review in CoGA that classifies the variant: another family's, or this family's
    review in another of its analyses."""

    # The review's own ID, which the clinical audit trail names it by.
    id: str
    family_id: str
    # A project of the reader's that holds the family, for the link to it.
    project_id: str
    # The family's analysis the review was made in, by its key; None for one made in none.
    analysis: Optional[str] = None
    # The class the review shows (``review_class_label``), and the condition it is for.
    classification: str
    classified_for: Optional[ClassifiedFor] = None
    # When the review was given that class.
    classified_at: datetime
    # The points of its ACMG (or, of an SV, its ClinGen CNV) classification, when it has one.
    point_total: Optional[float] = None
    # The accepted criteria: a small variant's by ACMG, an SV's by ClinGen's CNV scoring.
    criteria: List[AcmgCriterionSelection] = Field(default_factory=list)
    cnv_criteria: List[CnvAcmgCriterion] = Field(default_factory=list)
    # Structural variants only.
    sv_call: Optional[EarlierSvCallOut] = None
    note: Optional[str] = None
    # None when no signed version of the analysis reports the variant.
    signed: Optional[SignedClassificationOut] = None


class EarlierClassificationsOut(BaseModel):
    """What CoGA's other reviews make of a variant, of the families the reader may open
    (``earlier_classifications``)."""

    # Every class they give it, the most severe first.
    classes: List[EarlierClassCountOut] = Field(default_factory=list)
    # The newest reviews, of each class at least one.
    reviews: List[EarlierClassificationOut] = Field(default_factory=list)


class _VariantReviewUpdate(BaseModel):
    # Optimistic concurrency: the review's ``updated_at`` as the client loaded it,
    # or null when it loaded no review. On a mismatch the save is refused with 409 and
    # the current review, instead of silently overwriting another reviewer's edit. A
    # client that leaves the field out keeps the unconditional write.
    expected_updated_at: Optional[datetime] = None
    classification: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    note: Optional[str] = None
    # Why the class differs from one another review in CoGA gives the variant: kept in the
    # clinical audit trail with the change of class. No class is refused for want of it.
    class_difference_reason: Optional[str] = Field(default=None, max_length=1000)


class ClassifiedVariantReviewUpdate(_VariantReviewUpdate):
    """What the saves of a small and of a structural variant's review share."""

    # A field the save does not take is refused (422, naming it), not left out without a word:
    # the other type of variant's classification (``cnv_acmg``, ``acmg``) among them.
    model_config = ConfigDict(extra="forbid")

    # The condition the class is for: left out, the stored one is kept; sent, it replaces it;
    # sent as null, it is cleared. A review saved without a class keeps none.
    classified_for: Optional[ClassifiedFor] = None


class SmallVariantReviewUpdate(ClassifiedVariantReviewUpdate):
    compound_het: Optional[SmallVariantCompoundHetReviewUpdate] = None
    # The ACMG classification: left out, the stored one is kept; sent, it replaces it; sent as
    # null or with no criteria, it is cleared.
    acmg: Optional[AcmgClassificationPayload] = None


class StructuralVariantReviewUpdate(ClassifiedVariantReviewUpdate):
    # The CNV (ClinGen) classification: left out, the stored one is kept; sent, it replaces
    # it; sent as null or with no criteria, it is cleared.
    cnv_acmg: Optional[CnvAcmgClassificationPayload] = None
    # The caller (the SV row's ``source``) whose row a CNV scoring is made on. Several
    # callers can call one SV under one id and share its review, and a scoring freezes
    # the evidence of the row it was made on. Read only with a scoring: left
    # out, the SV's one row is taken, and a scoring of an SV that several callers share
    # is refused (422).
    source: Optional[str] = None


# The classification an analyst gives a repeat locus and a Paraphase region, beside CoGA's
# automatic status, which it never changes (docs/repeat-paraphase-review-design.md, B4). The
# keys are the stored values (the tables' CHECKs); any other is refused (422).
RepeatReviewClassification = Literal[
    "pathogenic_expansion",
    "reduced_penetrance",
    "premutation",
    "intermediate",
    "normal",
    "uncertain",
]
ParaphaseReviewClassification = Literal["affected", "carrier", "risk_allele", "normal", "uncertain"]


class SameSvCallOut(BaseModel):
    """A call of the family that is the same SV as another of its calls, and its caller."""

    variant_id: str
    source: str


class ReviewedVariantChangeOut(BaseModel):
    """A review whose variant an overwrite import changed since the review was last saved
    (``reviewed_variant_changes``): what differs now, a line per callset or caller."""

    variant_id: str
    modality: Literal["small_variant", "sv"]
    # The family's analysis that reads the review; None when the family holds none.
    analysis: str | None
    # ``gone``: no callset of the analysis holds the variant now. ``not_compared``: the import could
    # not compare its rows, so what changed is not known.
    status: Literal["changed", "gone", "not_compared"]
    changes: List[str]
    # The calls under another ID that were the same SV after the last import that changed it, of an
    # SV that a caller no longer called.
    now_as: List[SameSvCallOut]
    # When its last change was recorded: at the end of the import that made it, or, of an import that
    # stopped, at the start of the import or upload after it.
    recorded_at: datetime
    # The review: the class it shows, its tags and its note, and when it was last saved.
    class_shown: str | None
    tags: List[str]
    note: str | None
    reviewed_at: datetime


class FindingReviewDriftOut(BaseModel):
    """Whether the calls a repeat or Paraphase review rests on are still those it froze.

    ``unchanged``: the frozen calls are the current ones. ``changed``: they differ (``changes``
    names each difference). ``no_snapshot``: the review holds no frozen calls (a review of
    tags or a note alone). ``not_found``: the family holds no call at the locus or region now.
    ``unverifiable``: the current calls could not be read.
    """

    status: Literal["unchanged", "changed", "no_snapshot", "not_found", "unverifiable"]
    changes: List[str] = Field(default_factory=list)


class FindingReviewOut(BaseModel):
    """The analyst's review of a repeat locus (``key``: its locus_id) or a Paraphase region
    (``key``: its gene_symbol) in a family's assembly."""

    key: str
    classification: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    tag_metadata: Dict[str, Dict[str, Optional[datetime | str]]] = Field(default_factory=dict)
    note: Optional[str] = None
    # Who wrote the note and when, as SmallVariantReviewOut's.
    note_updated_by: Optional[str] = None
    note_updated_at: Optional[datetime] = None
    updated_by: Optional[str] = None
    updated_at: Optional[datetime] = None
    # When the calls the review rests on were frozen (None: no frozen calls), and whether they
    # still are the family's calls.
    evidence_captured_at: Optional[datetime] = None
    drift: Optional[FindingReviewDriftOut] = None


class _FindingReviewUpdate(_VariantReviewUpdate):
    # A repeat-locus or Paraphase-region review save must say which version of the review it
    # was made against (REQ-TRACE-010): the ``updated_at`` it loaded, or null when it loaded
    # none. Left out, the save is refused (422), so no client can overwrite another
    # reviewer's edit unchecked.
    expected_updated_at: Optional[datetime]


class RepeatExpansionReviewUpdate(_FindingReviewUpdate):
    classification: Optional[RepeatReviewClassification] = None


class ParaphaseReviewUpdate(_FindingReviewUpdate):
    classification: Optional[ParaphaseReviewClassification] = None


class SmallVariantReviewSummaryOut(BaseModel):
    reviewed_variant_count: int = 0
    note_count: int = 0
    tag_counts: Dict[str, int] = Field(default_factory=dict)


class FindingReviewCountsOut(BaseModel):
    """A family's reviews of one kind of finding (repeat loci or Paraphase regions) in its
    assembly: how many say anything, carry a classification or a note, and how many hold each tag."""

    reviewed_count: int = 0
    classified_count: int = 0
    note_count: int = 0
    tag_counts: Dict[str, int] = Field(default_factory=dict)


class FindingReviewSummaryOut(BaseModel):
    """The family workspace's curation lines of the repeat and Paraphase reviews."""

    repeat: FindingReviewCountsOut = Field(default_factory=FindingReviewCountsOut)
    paraphase: FindingReviewCountsOut = Field(default_factory=FindingReviewCountsOut)


class SmallVariantFilterPresetCreate(BaseModel):
    # A small-variant preset is its owner's, reusable in every family they can open.
    name: str = Field(min_length=1, max_length=80)
    description: Optional[str] = Field(default=None, max_length=240)
    filters: Dict[str, Any] = Field(default_factory=dict)
    sample_filters: Dict[str, Any] = Field(default_factory=dict)
    sample_templates: Dict[str, Any] = Field(default_factory=dict)


class SmallVariantFilterPresetOut(ApiDocumentModel):
    owner: str
    name: str
    description: Optional[str] = None
    filters: Dict[str, Any] = Field(default_factory=dict)
    sample_filters: Dict[str, Any] = Field(default_factory=dict)
    sample_templates: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class StructuralVariantFilterPresetCreate(SmallVariantFilterPresetCreate):
    # A structural-variant preset is its owner's, for the family it is saved in or, reusable,
    # for every family they can open.
    scope: Literal["family", "global"] = "family"


class StructuralVariantFilterPresetOut(SmallVariantFilterPresetOut):
    # The id of the family a family preset is for; None for a reusable one.
    family_id: Optional[str] = None
    scope: Literal["family", "global"]


class SmallVariantTagDefinitionCreate(BaseModel):
    label: str = Field(min_length=1, max_length=40)
    description: Optional[str] = Field(default=None, max_length=160)
    scope: Literal["global", "project"] = "project"
    project_id: Optional[str] = None
    shared_project_ids: List[str] = Field(default_factory=list)
    group: Literal["collaboration", "classification", "custom"] = "custom"
    color: str = Field(default="#5b6b79", pattern=r"^#(?:[0-9a-fA-F]{6})$")


class SmallVariantTagDefinitionUpdate(BaseModel):
    label: Optional[str] = Field(default=None, min_length=1, max_length=40)
    description: Optional[str] = Field(default=None, max_length=160)
    scope: Optional[Literal["global", "project"]] = None
    project_id: Optional[str] = None
    shared_project_ids: Optional[List[str]] = None
    group: Optional[Literal["collaboration", "classification", "custom"]] = None
    color: Optional[str] = Field(default=None, pattern=r"^#(?:[0-9a-fA-F]{6})$")


class SmallVariantTagDefinitionOut(BaseModel):
    key: str
    label: str
    description: Optional[str] = None
    group: Literal["collaboration", "classification", "custom"] = "custom"
    color: str = "#5b6b79"
    sort_order: int = 500
    scope: Literal["system", "global", "project"] = "system"
    project_id: Optional[str] = None
    shared_project_ids: List[str] = Field(default_factory=list)
    is_custom: bool = False
    # False for a deleted custom tag, and in a family's list for a tag its reviews hold that
    # its projects do not list; listed only on request so a review that still holds
    # it can show it; it can no longer be added to a review.
    is_active: bool = True
