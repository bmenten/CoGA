"""The signed record's mitochondrial section (``signed_record``: the snapshot it belongs to).

It freezes the mtDNA analysis as its page shows it (``services/signed_record_mito.py``): what was
read of each sample's mtDNA, the QC it was judged by, the level of each reported variant in every
sample, and the structural variants of chrM.
"""

from __future__ import annotations

from typing import Dict, List, Optional

from ..services.sample_tissue import Tissue
from .mito import HeteroplasmyIntervalOut, MaternalTransmission, MitoZygosity
from .signed_record_base import Number, QcStatus, SnapshotModel
from .signed_record_qc import SnapshotQcThreshold


class SnapshotMitoSample(SnapshotModel):
    """What was read of a sample's mtDNA, and its QC."""

    sample_id: str
    tissue: Optional[Tissue]
    haplogroup: Optional[str]
    # The depth the QC judged, and where it comes from: a chrM coverage track, the calls, or
    # null for the package's own figure and for a sample without a depth.
    mean_depth: Optional[Number]
    min_depth: Optional[Number]
    depth_source: Optional[str]
    # The share of chrM's bases with a depth above 0; null without a coverage track.
    breadth: Optional[Number]
    contamination: Optional[Number]
    qc_status: QcStatus
    qc_notes: List[str]


class SnapshotMitoLevel(SnapshotModel):
    """A reported variant's level in one sample, with its 95 % interval at the call's depth."""

    sample_id: str
    heteroplasmy: Optional[Number]
    interval: Optional[HeteroplasmyIntervalOut]
    depth: Optional[int]
    alt_depth: Optional[int]
    zygosity: MitoZygosity


class SnapshotMitoVariant(SnapshotModel):
    """A reported chrM small variant: its level in each sample that has a call of it, and what the
    levels say of the maternal line and of a person's tissues."""

    variant_id: str
    label: str
    levels: List[SnapshotMitoLevel]
    maternal_transmission: MaternalTransmission
    differs_between_tissues: bool
    rises_from_mother: bool


class SnapshotMitoStructuralCall(SnapshotModel):
    sample_id: str
    genotype: str
    heteroplasmy: Optional[Number]
    read_support: Optional[int]


class SnapshotMitoStructuralVariant(SnapshotModel):
    variant_id: str
    sv_type: str
    start: int
    end: int
    length: Optional[int]
    genes: List[str]
    source: Optional[str]
    filters: List[str]
    calls: List[SnapshotMitoStructuralCall]


class SnapshotMitochondrial(SnapshotModel):
    """The mtDNA analysis: without a sample for a family that holds no mtDNA data."""

    samples: List[SnapshotMitoSample]
    # The warning and fail limits the depth and the contamination were judged by, by metric;
    # a metric without a limit is left out.
    limits: Dict[str, SnapshotQcThreshold]
    # The level a heteroplasmy is shown from, and the one homoplasmy starts at.
    heteroplasmy_threshold: Number
    homoplasmy_threshold: Number
    # How many chrM small variants the analysis read, reported or not.
    small_variant_count: int
    reported_variants: List[SnapshotMitoVariant]
    structural_variants: List[SnapshotMitoStructuralVariant]
