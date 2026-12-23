"""Sequencing-QC metrics and the admin-managed QC thresholds."""

from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

from .common import (
    ApiId,
)

# The failing side of a metric's cut-offs: low for almost every sequencing-QC metric (less depth,
# shorter reads, worse quality, fewer bases), high for the spread and one-sided-high measures.
QcDirection = Literal["lower_is_worse", "higher_is_worse"]


class QcMetricCatalogueOut(BaseModel):
    """A sequencing-QC metric a threshold can be set on.

    The catalogue is fixed in code (it follows what the QC parsers emit), so the admin
    UI reads it rather than letting an operator invent metric keys or invert a
    comparison direction.
    """

    key: str
    label: str
    unit: str
    direction: QcDirection
    help_text: str


class QcThresholdOut(BaseModel):
    metric_key: str
    label: str
    unit: str
    direction: QcDirection
    warn_value: Optional[float] = None
    error_value: Optional[float] = None


class QcThresholdProfileSummaryOut(BaseModel):
    """A QC threshold profile without its cut-offs: what adding one answers, as it has none."""

    id: ApiId
    key: str
    label: str
    description: Optional[str] = None
    is_default: bool = False
    sort_order: int = 500


class QcThresholdProfileOut(QcThresholdProfileSummaryOut):
    """A named set of sequencing-QC cut-offs (one per assay type)."""

    thresholds: List[QcThresholdOut] = Field(default_factory=list)


class QcThresholdChangeOut(BaseModel):
    """One entry of the append-only cut-off history, with both sides of the edit."""

    profile_key: str
    metric_key: str
    previous_warn_value: Optional[float] = None
    previous_error_value: Optional[float] = None
    warn_value: Optional[float] = None
    error_value: Optional[float] = None
    changed_by_email: Optional[str] = None
    changed_at: datetime
    # Why the cut-off moved: every edit states it (QcThresholdUpdate.reason).
    reason: str


class QcThresholdSetOut(BaseModel):
    """A metric's cut-offs in a profile as an edit left them; both null where it cleared them."""

    profile_key: str
    metric_key: str
    warn_value: Optional[float]
    error_value: Optional[float]


class QcThresholdCatalogueOut(BaseModel):
    metrics: List[QcMetricCatalogueOut] = Field(default_factory=list)
    profiles: List[QcThresholdProfileOut] = Field(default_factory=list)
    changes: List[QcThresholdChangeOut] = Field(default_factory=list)


class QcThresholdProfileCreate(BaseModel):
    """A new, empty QC threshold profile.

    No cut-offs are copied from anywhere: a profile exists because an assay is judged
    differently, so an inherited number would carry an authority nobody granted it.
    """

    label: str
    # Derived from the label when omitted. Immutable afterwards — a family names its
    # profile by key in `qc_profile` metadata.
    key: Optional[str] = None
    description: Optional[str] = None


class QcThresholdUpdate(BaseModel):
    """Set or clear one metric's cut-offs in a profile.

    Both bounds null clears the threshold — a metric with no cut-off is not configured.
    """

    # Required: the values either side are recorded automatically, but they cannot say
    # whether a limit moved because a validation study supported it or because a run was
    # inconvenient. Points at the test's clinical validation report, which is where the
    # cut-off is actually agreed.
    reason: str = Field(min_length=1, max_length=2000)

    metric_key: str
    warn_value: Optional[float] = None
    error_value: Optional[float] = None


class SampleSequencingQcMetricOut(BaseModel):
    """One sequencing-QC metric measured against its configured cut-offs."""

    metric_key: str
    label: str
    unit: str
    direction: QcDirection
    value: float
    warn_value: Optional[float] = None
    error_value: Optional[float] = None
    # `skip` means not checked — no cut-off is configured for this metric. It is
    # deliberately distinct from `pass`, which means measured and within bounds.
    # Vocabulary shared with sample-integrity QC (`QcStatus`) rather than a new one.
    verdict: Literal["pass", "warn", "fail", "skip"]
    # The profile each bound came from: each bound falls back on its own, from the analysis's
    # profile, else the family's named one, else the default
    # (qc_threshold_service.resolve_analysis_qc_thresholds), so the two may differ; None for a
    # bound no profile sets.
    warn_profile_key: Optional[str] = None
    error_profile_key: Optional[str] = None


class SampleSequencingQcEvaluationOut(BaseModel):
    """A sample's sequencing QC and its overall verdict (the worst metric)."""

    verdict: Literal["pass", "warn", "fail", "skip"]
    metrics: List[SampleSequencingQcMetricOut] = Field(default_factory=list)
    breached: List[str] = Field(default_factory=list)
    # The profiles read, in order: the analysis's own, the family's named one, the default.
    profiles: List["QcProfileNameOut"] = Field(default_factory=list)


class QcProfileNameOut(BaseModel):
    """A QC threshold profile, by its key and its label."""

    key: str
    label: str


class FamilyQcReportLinkOut(BaseModel):
    """Short-lived URL for a sample's rendered sequencing-QC report.

    The report is untrusted pipeline HTML, so it is opened in a new tab against an
    isolated response rather than embedded in the application.
    """

    url: str
    expires_at: datetime
    filename: str
