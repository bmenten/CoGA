"""A family's monogenic NIPT analysis, kept between requests: what names it and what it is
computed from.

Every NIPT view (the summary, the variant list, the statistics, the report's candidates, the
sign-out) reads the family's analysis (``nipt_service._FamilyAnalysis``): the fetal fraction,
what the assay's artifact list did and what the family's records give each other's
observations. Computing it reads the family's whole callset, which a plasma's every low-level
Mutect2 call makes a million rows or more: close to a minute and gigabytes of memory. So each
worker process keeps the last few analyses it computed, without the records they were computed
from (``kept_computations``): one is served only to a request that reads the same analysis
(``NiptAnalysisKey``) from inputs equal to those it was computed from (``NiptAnalysisInputs``),
and the NIPT page's summary and variant list, asked for at once, share one computation.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .analysis_scope import AnalysisScope
from .clinvar_coga import ClinvarCogaRead
from .nipt_qc_gate import NiptGateBound
from .nipt_target_coverage import TargetCoverageRow

# How many analyses a worker process keeps. One holds no record: its size is that of its
# summary (the sites past the filters), its artifact list and its per-target coverage.
MAX_KEPT_ANALYSES = 8


@dataclass(frozen=True, slots=True)
class NiptAnalysisKey:
    """Which analysis: the family's, on one assembly, in the projects it is read in, of one
    monogenic NIPT (its pregnancy's analysis, father, plasma and fetuses), against one assay's
    artifact list, with given thresholds (``astuple`` of ``NiptQualityThresholds``)."""

    family_uuid: str
    assembly_name: str | None
    project_ids: tuple[str, ...]
    analysis: str | None
    father_sample_id: str
    cfdna_sample_id: str
    fetus_sample_ids: tuple[str, ...]
    assay_key: str
    thresholds: tuple[float, ...]


@dataclass(slots=True)
class NiptAnalysisInputs:
    """What an analysis is computed from besides the family's records: their data version
    (``get_family_small_variant_data_version``), what they are read with (the analysis's
    scope and the family's samples), the assay's artifact list, the QC gate's bound and the
    plasma's and the father's per-target coverage, and CoGA's ClinVar release."""

    data_version: str | None
    scope: AnalysisScope
    samples: Mapping[str, str]
    listed: dict[str, int]
    gate_bound: NiptGateBound
    plasma_targets: list[TargetCoverageRow]
    father_targets: list[TargetCoverageRow]
    # CoGA's ClinVar release the analysis reads: the protection of the listed artefacts, the
    # triage and the diagnostic candidates read ClinVar there alone.
    clinvar_coga: ClinvarCogaRead
