"""The signed record's QC: the Sample QC report and each analysis's sequencing QC with the
cut-offs it was judged against (``signed_record``: the snapshot these belong to).
"""

from __future__ import annotations

from typing import Dict, List, Literal, Optional

from .signed_record_base import Number, QcStatus, QcVerdict, SnapshotModel

# --- Sample-integrity QC (``sample_integrity_qc.SampleIntegrityReport``) ---------------------


class SnapshotSexCheck(SnapshotModel):
    sample_id: str
    recorded_sex: str
    inferred_sex: str
    x_het_rate: Optional[Number]
    x_sites: int
    status: QcStatus
    message: str


class SnapshotPipelineKinship(SnapshotModel):
    """The PGT pipeline's own estimate of the pair, which no check judges
    (``services/pipeline_kinship.py``)."""

    kinship: Number
    ibs0_rate: Optional[Number]
    sites: Optional[int]
    degree: str
    note: Optional[str]


class SnapshotRelatednessCheck(SnapshotModel):
    sample_a: str
    sample_b: str
    expected_relationship: str
    inferred_relationship: str
    kinship: Number
    ibs0_rate: Number
    informative_sites: int
    status: QcStatus
    message: str
    pipeline_kinship: Optional[SnapshotPipelineKinship]


class SnapshotMendelianCheck(SnapshotModel):
    child: str
    parents: List[str]
    informative_sites: int
    mendel_errors: int
    mendel_rate: Number
    status: QcStatus
    message: str


class SnapshotPaternityCheck(SnapshotModel):
    father: str
    hom_alt_transmitted: int
    hom_alt_not_transmitted: int
    het_transmitted: int
    het_not_transmitted: int
    status: QcVerdict
    message: str


class SnapshotFetalSexCheck(SnapshotModel):
    inferred_sex: str
    x_transmitted: int
    x_not_transmitted: int
    informative_sites: int
    status: QcStatus
    message: str


class SnapshotNiptCategoryQc(SnapshotModel):
    denovo: int
    paternal_absent: int
    maternal_informative: int
    maternal_inherited: int
    maternal_inherited_rate: Number
    status: QcStatus
    message: str


class SnapshotContaminationEstimate(SnapshotModel):
    """A sample's estimated share of someone else's DNA, which no check judges
    (``services/contamination_estimate.py``)."""

    sample_id: str
    estimate: Optional[Number]
    sites: int
    message: str


class SnapshotSampleQc(SnapshotModel):
    overall_status: QcStatus
    application: Literal["wgs", "pgt", "nipt", "cnipt", "couple", "single", "unknown"]
    application_label: str
    application_summary: str
    genotype_source: Optional[str]
    sex_checks: List[SnapshotSexCheck]
    relatedness_checks: List[SnapshotRelatednessCheck]
    mendelian_checks: List[SnapshotMendelianCheck]
    paternity_check: Optional[SnapshotPaternityCheck]
    fetal_sex_check: Optional[SnapshotFetalSexCheck]
    category_qc_check: Optional[SnapshotNiptCategoryQc]
    contamination: List[SnapshotContaminationEstimate]
    autosomal_sites: int
    notes: List[str]


# --- Sequencing QC and the cut-offs it was judged against ----------------------------------


class SnapshotQcProfile(SnapshotModel):
    key: str
    label: str


class SnapshotQcThreshold(SnapshotModel):
    warn_value: Optional[Number]
    error_value: Optional[Number]
    warn_profile_key: Optional[str]
    error_profile_key: Optional[str]


class SnapshotQcMetric(SnapshotModel):
    metric_key: str
    label: str
    unit: str
    direction: str
    value: Number
    warn_value: Optional[Number]
    error_value: Optional[Number]
    verdict: QcStatus
    warn_profile_key: Optional[str]
    error_profile_key: Optional[str]


class SnapshotSequencingQcSample(SnapshotModel):
    verdict: QcStatus
    metrics: List[SnapshotQcMetric]
    breached: List[str]


class SnapshotSequencingQcAnalysis(SnapshotModel):
    profiles: List[SnapshotQcProfile]
    thresholds: Dict[str, SnapshotQcThreshold]
    samples: Dict[str, SnapshotSequencingQcSample]


class SnapshotSequencingQc(SnapshotModel):
    """Per analysis that recorded the family's QC; ``unavailable`` names why the cut-offs
    could not be resolved, with no analysis frozen."""

    analyses: Dict[str, SnapshotSequencingQcAnalysis]
    unavailable: Optional[str]
