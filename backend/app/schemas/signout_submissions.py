"""The hand-over of an analysis for sign-out: what its sign-out would have to acknowledge, its
submission, its return, and the queue of what waits (``services/signout_submissions.py``)."""

from __future__ import annotations

from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

from ..services.family_analysis_types import ANALYSIS_KEY_MAX_LENGTH
from .signed_record_findings import SnapshotUnreviewedFinding

SignoutGate = Literal[
    "evidence_drift", "sample_qc", "import_incomplete", "package_source_change", "unreviewed_findings"
]


class SignoutConcernOut(BaseModel):
    """A gate of the sign-out that the signer has to acknowledge with a reason."""

    gate: SignoutGate
    message: str
    # The checks behind the Sample QC's; empty for every other gate.
    details: List[str]
    # The findings whose review is not finished, for their gate; empty for every other.
    findings: List[SnapshotUnreviewedFinding]


class SignoutPreviewOut(BaseModel):
    """What a sign-out of the analysis would ask its signer to acknowledge now. It carries no
    fingerprint: reading it acknowledges nothing."""

    analysis_type: Optional[str]
    concerns: List[SignoutConcernOut]


class SignoutSubmissionRequest(BaseModel):
    """The analysis to hand over; required when the family holds two or more."""

    analysis_type: Optional[str] = Field(default=None, max_length=ANALYSIS_KEY_MAX_LENGTH)


class SignoutReturnRequest(SignoutSubmissionRequest):
    """The analysis to send back, and why."""

    reason: str = Field(min_length=1, max_length=2000)


class SignoutSubmissionOut(BaseModel):
    """An analysis handed over for sign-out, and its return when it was sent back."""

    analysis_type: Optional[str]
    submitted_by: str
    submitted_at: datetime
    # As they were when it was submitted.
    concerns: List[SignoutConcernOut]
    # The last change to the analysis on the family's clinical audit trail since then.
    changed_at: Optional[datetime]
    returned_by: Optional[str]
    returned_at: Optional[datetime]
    return_reason: Optional[str]


class SignoutQueueItemOut(SignoutSubmissionOut):
    family_id: str


class SignoutQueueOut(BaseModel):
    """The submissions of the families the caller can see, the longest waiting first."""

    items: List[SignoutQueueItemOut]
