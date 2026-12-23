"""The conventional NIPT's result for a family's maternal plasma (``cnipt_result``), as
``GET /families/{family_id}/cnipt`` serves it."""

from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Literal, Optional, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .common import CopyChange
from .genes import GeneSourceReleaseOut
from .variants import KnownCnvRegionOut

CniptVerdict = Literal["high_risk", "inconclusive", "low_risk", "no_result", "not_assessed"]
# What an analyst says of a target's automatic result: that it stands, that the signal is the
# mother's or a mosaic's, that it is technical, or that a repeat or a new sample must decide.
CniptAssessment = Literal["agreed", "maternal_or_mosaic", "technical_artifact", "repeat_needed"]


class _StrictCniptModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CniptFetalFractionOut(_StrictCniptModel):
    """ccnv's fetal fractions of the plasma, from 0 to 1: the effective one the result and the
    expected lines use, the fused active one with its standard error and source, and each
    estimator's own."""

    effective: float
    active: float
    active_se: Optional[float] = None
    active_source: Optional[str] = None
    ffy: Optional[float] = None
    ffx: Optional[float] = None
    ffa: Optional[float] = None
    ff_size: Optional[float] = None


class CniptScaOut(_StrictCniptModel):
    """ccnv's sex-chromosome call: its karyotype (XX, XY, XO, XXX, XXY, XYY, DISCORDANT_MIXED),
    whether it is an aneuploidy, and its confidence."""

    call: str
    is_aneuploid: bool
    confidence: Optional[float] = None


class CniptLimitsOut(_StrictCniptModel):
    """ccnv's limits of detection (as fetal fractions) of arm-level and 3 Mb events, the size
    segmental CNVs are assessed from at this fetal fraction (none when they are not), and a
    sentence that says so."""

    lod_ff_35mb: Optional[float] = None
    lod_ff_3mb: Optional[float] = None
    segmental_assessed_from_mb: Optional[float] = None
    statement: str


class CniptAssessmentOut(_StrictCniptModel):
    """The analyst's assessment of a target's automatic result, which it never changes: with its
    note, who saved it and when, the verdict it was made of, and whether that is the target's
    result now (``current``: the same verdict for the same reasons)."""

    assessment: CniptAssessment
    note: Optional[str]
    assessed_verdict: CniptVerdict
    current: bool
    updated_by: str
    updated_at: datetime


class CniptAssessmentUpdate(_StrictCniptModel):
    """An analyst's assessment of one target of one maternal plasma; ``assessment`` null removes
    it. One that does not agree with the automatic result says why (``note``)."""

    sample_id: str
    target: str
    assessment: Optional[CniptAssessment]
    note: Optional[str] = None
    # The ``updated_at`` of the assessment the client loaded, null when it loaded none
    # (REQ-TRACE-010).
    expected_updated_at: Optional[datetime]

    @field_validator("note")
    @classmethod
    def _blank_note_is_none(cls, note: Optional[str]) -> Optional[str]:
        return (note or "").strip() or None

    @model_validator(mode="after")
    def _says_why(self) -> Self:
        if self.assessment is None and self.note is not None:
            raise ValueError("A note is saved with an assessment")
        if self.assessment not in (None, "agreed") and self.note is None:
            raise ValueError("An assessment that does not agree with the result needs a note that says why")
        return self


class CniptTargetOut(_StrictCniptModel):
    """One target's result: an autosome (``1``…``22``), ``sex_chromosomes`` or ``segmental``,
    with the reasons for it, whether the intended purpose claims it (``claimed``: the
    trisomies 21, 18 and 13 and the sex chromosomes; the rest is shown outside the claim), and
    the analyst's assessment of it (null: none)."""

    target: str
    verdict: CniptVerdict
    reasons: List[str]
    claimed: bool
    assessment: Optional[CniptAssessmentOut]


class CniptFindingGenesOut(_StrictCniptModel):
    """The protein-coding genes a segmental CNV overlaps: how many, and those ClinGen scores 3
    (sufficient evidence) for its change, haploinsufficiency for a loss and triplosensitivity for
    a gain, in genomic order. ``dosage_unread`` counts the genes no sync looked up in ClinGen's
    dosage file, so none of them reads as not sensitive; ``dosage_releases`` names each release
    of the file the others were looked up in (more than one after a partial refresh). A newer file
    that names the same genes is no change of a signed result (``signout_check``)."""

    count: int
    dosage_sensitive: List[str]
    dosage_unread: int
    dosage_releases: List[GeneSourceReleaseOut]


class CniptFindingOut(_StrictCniptModel):
    """A segment the rule looked at: one ccnv called, or one whose |z-score| reaches the grey
    zone. ``kind`` says whether it is read as an aneuploidy of its chromosome (``chromosome``)
    or as a segmental CNV; ``implied_ff_ratio`` is its implied fetal fraction over the
    plasma's. The result reads none of its names (``cnipt_finding_names``)."""

    chrom: str
    start: int
    end: int
    size_mb: float
    direction: CopyChange
    ratio: float
    zscore: Optional[float] = None
    bin_count: Optional[int] = None
    ccnv_call: Optional[CopyChange] = None
    expected_ratio: Optional[float] = None
    implied_ff: Optional[float] = None
    implied_ff_ratio: Optional[float] = None
    discordant: bool
    discordance_reason: Optional[str] = None
    origin_call: Optional[str] = None
    kind: Literal["chromosome", "segmental"]
    verdict: CniptVerdict
    reasons: List[str]
    # The bands it lies in; null on an assembly without named bands.
    cytoband: Optional[str]
    # A segmental CNV's genes, null on an assembly without transcripts, and the known CNV regions
    # its loss or gain matches (``sv_known_cnv_regions``), the most covered first, null on an
    # assembly without a clinical CNV knowledgebase. Both null for an aneuploidy.
    genes: Optional[CniptFindingGenesOut]
    known_cnv_regions: Optional[List[KnownCnvRegionOut]]


class CniptBoundOut(_StrictCniptModel):
    """One bound of the rule as the result applied it: QA's, from the profile
    ``nipt_conventional``, or the provisional value QA has not replaced (``provisional``)."""

    key: str
    label: str
    unit: str
    warn_value: Optional[float] = None
    error_value: Optional[float] = None
    provisional: bool


class CniptRuleOut(_StrictCniptModel):
    """What of the rule is fixed in code: the profile its bounds are read from, the share of a
    chromosome a segment must span to be read as its aneuploidy, and ccnv's origins that make a
    finding inconclusive."""

    threshold_profile: str
    whole_chromosome_share: float
    maternal_or_mosaic_origins: List[str]


class CniptSampleResultOut(BaseModel):
    """The result for one maternal plasma (``status`` ``no_result`` with its reasons when there
    is none), with what it rests on."""

    sample_id: str
    qc_file: str
    status: Literal["result", "no_result"]
    no_result_reasons: List[str]
    fetal_fraction: CniptFetalFractionOut
    fetal_sex: str
    sca: CniptScaOut
    gestation: Optional[str] = None
    limits_of_detection: CniptLimitsOut
    read_metrics: Dict[str, float]
    warnings: List[str]
    targets: List[CniptTargetOut]
    findings: List[CniptFindingOut]
    bounds: List[CniptBoundOut]
    rule: CniptRuleOut


class FamilyCniptOut(BaseModel):
    """The result of a family's conventional NIPT of one pregnancy (``analysis``, its key:
    ``conventional_nipt:ZW1``): one per maternal plasma its package lists with ccnv output, the
    pregnancy's fetuses, and what a result of a multiple pregnancy says of them
    (``nipt.multiple_pregnancy_note``)."""

    family_id: str
    analysis: str
    fetuses: List[str] = Field(default_factory=list)
    multiple_pregnancy_note: Optional[str] = None
    samples: List[CniptSampleResultOut]
