"""The signed record's NIPT and conventional NIPT sections (``signed_record``: the snapshot
these belong to).

``nipt`` is a monogenic NIPT family's analysis as the NIPT page showed it, computed by the
backend (``signed_record_nipt.nipt_section``); ``cnipt`` each maternal plasma's result of a
conventional NIPT, the cNIPT page's own model with the inputs it was computed from
(``signed_record_cnipt.cnipt_results``). Each is null in every other family's record.
"""

from __future__ import annotations

from typing import Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict

from .cnipt import CniptSampleResultOut

Number = Union[int, float]
NiptVerdict = Literal["pass", "warn", "fail"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- NIPT ----------------------------------------------------------------------------------


class SnapshotNiptSamples(_Strict):
    father: str
    maternal_plasma: str
    fetuses: List[str]


class SnapshotNiptFetalFraction(_Strict):
    ff: Optional[Number]
    ff_computed: Optional[Number]
    ff_median: Optional[Number]
    ci_low: Optional[Number]
    ci_high: Optional[Number]
    n_sites: int
    method: str
    low_confidence: bool
    vaf_q05: Optional[Number]
    vaf_q95: Optional[Number]
    status: NiptVerdict
    message: str


class SnapshotNiptDeNovoWindow(_Strict):
    strict_min: Optional[Number]
    strict_max: Optional[Number]
    loose_min: Optional[Number]
    loose_max: Optional[Number]


class SnapshotNiptExpectedFetalReads(_Strict):
    status: NiptVerdict
    message: str
    expected_reads: Optional[Number]
    median_depth: Optional[Number]
    fetal_fraction: Optional[Number]
    metric: str
    warn_value: Optional[Number]
    error_value: Optional[Number]
    provisional: bool


class SnapshotNiptPaternity(_Strict):
    status: NiptVerdict
    message: str
    hom_alt_transmitted: int
    hom_alt_not_transmitted: int
    het_transmitted: int
    het_not_transmitted: int
    hom_alt_rate: Optional[Number]
    het_rate: Optional[Number]


class SnapshotNiptFetalSex(_Strict):
    call: str
    status: NiptVerdict
    message: str
    paternal_x: str
    x_transmitted: int
    x_not_transmitted: int
    informative_sites: int
    chry: str
    chry_profile: Optional[str]
    chry_fetal_fraction: Optional[Number]


class SnapshotNiptPlasmaSample(_Strict):
    status: Literal["pass", "warn", "fail", "unknown"]
    message: str
    profile: Optional[str]
    x_ratio: Optional[Number]
    y_ratio: Optional[Number]
    y_targets: Optional[int]


class SnapshotNiptChecks(_Strict):
    expected_fetal_reads: SnapshotNiptExpectedFetalReads
    paternity: SnapshotNiptPaternity
    fetal_sex: SnapshotNiptFetalSex
    plasma_sample: SnapshotNiptPlasmaSample


class SnapshotNiptTargetGene(_Strict):
    gene: str
    targets: int
    weak_targets: int
    min_mean: Optional[Number]
    mean_of_means: Optional[Number]
    below_fetal_read_depth: Optional[int]


class SnapshotNiptTargetCoverageTotals(_Strict):
    """The totals of a coverage QC over capture targets, which the two coverage sections share
    (``signed_record_nipt._coverage_totals``)."""

    targets: int
    median_mean: Optional[Number]
    q05_mean: Optional[Number]
    below_critical: int
    below_advisory: int
    zero_mean: int
    incomplete: int
    critical_mean_depth: Optional[Number]
    advisory_mean_depth: Optional[Number]
    fetal_read_depth: Optional[Number]
    below_fetal_read_depth: Optional[int]


class SnapshotNiptTargetCoverage(SnapshotNiptTargetCoverageTotals):
    """The coverage QC of every capture target, and each gene with a weak target."""

    genes: List[SnapshotNiptTargetGene]


class SnapshotNiptPanelTargetCoverage(SnapshotNiptTargetCoverageTotals):
    """The coverage QC of the diagnostic panel's capture targets (REQ-NIPT-006, REQ-NIPT-019)."""

    panel_genes: int
    genes_without_target: List[str]
    genes_with_weak_target: List[SnapshotNiptTargetGene]
    genes_below_fetal_read_depth: List[SnapshotNiptTargetGene]


class SnapshotNiptDiagnosticPanel(_Strict):
    """The diagnostic gene panel's identity and the digest of its gene list."""

    panel_id: str
    name: str
    version: int
    source: Optional[str]
    gene_count: int
    external_id: Optional[str]
    external_version: Optional[str]
    external_version_created: Optional[str]
    confidence_levels: Optional[List[str]]
    source_updated_at: Optional[str]
    genes_digest: str


class SnapshotNiptDiagnosticCriteria(_Strict):
    rare_max_af_dominant: Number
    rare_max_af_recessive: Number
    effect_impacts: List[str]
    min_spliceai: Number
    clinvar_max_af: Number
    cohort_common_min_samples: int
    repeat_min_units: Number
    reference: str


class SnapshotNiptDiagnosticCandidate(_Strict):
    variant_id: str
    genes: List[str]
    category: Optional[int]
    cf_vaf: Optional[Number]
    cf_alt_reads: Optional[int]
    cf_depth: Optional[int]
    father_state: Optional[str]
    paternal_transmission_probability: Optional[Number]
    maternal_allele_probability: Optional[Number]
    max_population_af: Optional[Number]
    impact: Optional[str]
    spliceai_max: Optional[Number]
    clinvar_pathogenic: bool
    other_cfdna_carriers: int
    other_fathers: int
    confidence: str
    flags: List[str]


class SnapshotNiptRecessiveAllele(_Strict):
    variant_id: str
    inherited_probability: Optional[Number]
    category: Optional[int]
    note: Optional[str]


class SnapshotNiptRecessiveGene(_Strict):
    gene: str
    risk: Optional[Number]
    risk_uses_prior: bool
    status: Literal["affected", "carrier", "unaffected", "carrier_or_unaffected", "undetermined"]
    carrier_probability: Optional[Number]
    unaffected_probability: Optional[Number]
    mode: Literal["autosomal", "x_linked_daughter", "x_linked_son", "x_linked_sex_unknown"]
    maternal_variant_id: Optional[str]
    paternal_variant_id: Optional[str]
    maternal: List[SnapshotNiptRecessiveAllele]
    paternal: List[SnapshotNiptRecessiveAllele]


class SnapshotNiptDiagnosticCandidates(_Strict):
    """The locked diagnostic candidates (REQ-NIPT-020)."""

    criteria: SnapshotNiptDiagnosticCriteria
    panel_id: Optional[str]
    capped: bool
    de_novo: List[SnapshotNiptDiagnosticCandidate]
    paternal: List[SnapshotNiptDiagnosticCandidate]
    maternal: List[SnapshotNiptDiagnosticCandidate]
    recessive_genes: List[SnapshotNiptRecessiveGene]
    recessive_variants: List[SnapshotNiptDiagnosticCandidate]


class SnapshotNiptCoverageRegion(_Strict):
    label: Optional[str]
    chrom: str
    start: int
    end: int


class SnapshotNiptCoverageNotes(_Strict):
    """The coverage check's notes over the plasma's coverage tracks, without a per-target
    table."""

    gene: Optional[str]
    panel: Optional[str]
    regions: List[SnapshotNiptCoverageRegion]
    notes: List[str]


class SnapshotNiptPlasmaReads(_Strict):
    alt_reads: Optional[int]
    depth: Optional[int]
    depth_estimated: bool


class SnapshotNiptFatherReads(_Strict):
    state: Optional[str]
    vaf: Optional[Number]
    depth: Optional[int]


class SnapshotNiptDeNovoTriage(_Strict):
    window: str
    score: int
    label: str
    reasons: List[str]
    other_cfdna_carriers: int


class SnapshotNiptRecurrence(_Strict):
    carriers: int
    maternal: int
    paternal_low_vaf: int
    unexplained_low_vaf: int
    unexplained_median_vaf: Optional[Number]
    protection: Optional[str]


class SnapshotNiptVariant(_Strict):
    """A reported variant as the NIPT variant list classifies it."""

    variant_id: str
    source: Optional[str]
    chrom: str
    position: int
    ref: str
    alt: str
    genes: List[str]
    category: Optional[int]
    category_label: str
    maternal_state: str
    fetal_inheritance: str
    expected_vaf: Optional[Number]
    observed_vaf: Optional[Number]
    confidence: Optional[Number]
    runner_up_category: Optional[int]
    runner_up_confidence: Optional[Number]
    paternal_transmission_probability: Optional[Number]
    maternal_allele_probability: Optional[Number]
    fetal_hom_alt_probability: Optional[Number]
    fetal_genotype_posterior: Optional[Dict[str, Optional[Number]]]
    flags: List[str]
    quality_failures: List[str]
    plasma: SnapshotNiptPlasmaReads
    father: SnapshotNiptFatherReads
    de_novo: Optional[SnapshotNiptDeNovoTriage]
    recurrence: SnapshotNiptRecurrence


class SnapshotNiptNotClassified(_Strict):
    variant_id: str
    reason: str


class SnapshotNiptTargetTable(_Strict):
    sample: str
    file: Optional[str]
    targets: Optional[int]
    loaded_at: Optional[str]


class SnapshotNiptArtifactKept(_Strict):
    variant_id: str
    reason: str


class SnapshotNiptArtifactList(_Strict):
    assay_key: str
    entries: int
    digest: str
    removed: int
    kept: List[SnapshotNiptArtifactKept]


class SnapshotNiptInputs(_Strict):
    target_tables: List[SnapshotNiptTargetTable]
    artifact_list: SnapshotNiptArtifactList


class SnapshotNiptFetalFractionRules(_Strict):
    hard_floor: Number
    min_sites: int
    max_ci_halfwidth: Number


class SnapshotNiptModel(_Strict):
    """The model the analysis ran with: its validation, its constants and its quality filter."""

    reference: str
    overdispersion: Number
    maternal_het_bias: Number
    background_error_rate: Number
    maternal_allele_vaf_boundary: Number
    quality_filter: Dict[str, Optional[Number]]
    fetal_fraction: SnapshotNiptFetalFractionRules


class SnapshotNipt(_Strict):
    samples: SnapshotNiptSamples
    analysis: str
    multiple_pregnancy_note: Optional[str]
    fetal_fraction: SnapshotNiptFetalFraction
    de_novo_window: Optional[SnapshotNiptDeNovoWindow]
    category_counts: Dict[str, int]
    filter_counts: Dict[str, int]
    quality_failures: Dict[str, int]
    checks: SnapshotNiptChecks
    target_coverage: Optional[SnapshotNiptTargetCoverage]
    diagnostic_panel: Optional[SnapshotNiptDiagnosticPanel]
    panel_target_coverage: Optional[SnapshotNiptPanelTargetCoverage]
    diagnostic_candidates: Optional[SnapshotNiptDiagnosticCandidates]
    coverage_notes: Optional[SnapshotNiptCoverageNotes]
    variants: List[SnapshotNiptVariant]
    not_classified: List[SnapshotNiptNotClassified]
    recessive_genes: List[SnapshotNiptRecessiveGene]
    inputs: SnapshotNiptInputs
    model: SnapshotNiptModel


# --- Conventional NIPT ----------------------------------------------------------------------


class SnapshotCniptSegmentFile(_Strict):
    file: str
    rows: Optional[int]
    loaded_at: Optional[str]


class SnapshotCniptInputs(_Strict):
    qc_digest: str
    segments: int
    segments_digest: str
    segment_files: List[SnapshotCniptSegmentFile]


class SnapshotCniptSample(CniptSampleResultOut):
    """A maternal plasma's result as the cNIPT page shows it, with the inputs it was computed
    from."""

    model_config = ConfigDict(extra="forbid")

    inputs: SnapshotCniptInputs


class SnapshotCnipt(_Strict):
    analysis: str
    fetuses: List[str]
    multiple_pregnancy_note: Optional[str]
    samples: List[SnapshotCniptSample]
