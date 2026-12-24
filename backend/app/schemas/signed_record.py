"""The signed record's snapshot: the one definition of what a sign-out freezes.

A sign-out freezes a report snapshot (``services/report_signout_service.build_report_snapshot``)
and hashes it into ``report_signouts.snapshot``; the signed view renders that snapshot. These
models are the contract between the two: each writer constructs its section's model, the
sign-out composes ``ReportSnapshotBody`` from them and hashes and stores the model's JSON, the
record is served through ``ReportSignoutDetail.snapshot`` as ``ReportSnapshot``, and the frontend
reads it through the TypeScript types generated from these models
(``scripts/generate-api-types.py``). A value another module produced (a review's stored
evidence, the annotation manifest, the drift check's entries) is validated into its model at the
boundary. A key the models do not name refuses the sign-out (``extra="forbid"``), as does a
missing one, and the type checker refuses a writer that constructs a model with an argument it
does not name (``pydantic.mypy``): nothing is frozen that the signed view cannot show, and a
section added to the writer without its model is a failure, not a silent omission.

Every value is JSON as the record stores it: timestamps are ISO 8601 strings, a number is the
number the writer froze (``Number``: an integer stays an integer through the round trip), and
a section that could not be read is the fixed sentence frozen in its place
(:class:`Unavailable`). No field has a default: a value the writer always writes is required. A
section only one application's families hold (``carrier_couple``, ``pregnancy``, ``pgt_analysis``,
``nipt``, ``cnipt``, ``known_pathogenic``, ``requested_panels``) is null in every other record. The
carrier couple, the pregnancy and the PGT section are the live pages' own models (``schemas/couple_screen.py``,
``schemas/pregnancy.py``, ``schemas/pgt.py``); the ACMG and CNV scorings and a ClinVar value are the
review's own models, frozen as the review saved them.

The QC is in ``signed_record_qc``, the repeat and Paraphase sections in ``signed_record_findings``,
the mitochondrial section in ``signed_record_mito``, the NIPT and conventional NIPT sections in
``signed_record_nipt``, the second hits in ``signed_record_second_hits``, the marked searches in
``signed_record_searches``, the requested panels in ``signed_record_requested_panels``, the check for
ClinVar pathogenic variants in ``signed_record_known_pathogenic``; what all of them are built on in
``signed_record_base``.
"""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional, Union

from pydantic import JsonValue

from ..services.sample_tissue import Tissue
from .causal_variants import CarrierTest, CausalVariant
from .cnv_dosage import CnvDosageOut
from .common import CopyChange
from .couple_screen import CoupleScreenOut
from .families import (
    CarrierStatus,
    CarrierType,
    ClearDonor,
    ClinicalStatus,
    FamilyPurpose,
    InheritanceModel,
    MemberRole,
    MemberSex,
    PgtRole,
)
from .homozygosity import FamilyHomozygosityOut
from .pgt import PgtAnalysisOut
from .pregnancy import PregnancyOut
from .reviews import AcmgClassificationPayload, ClassifiedFor, CnvAcmgClassificationPayload
from .signed_record_base import Number, SnapshotClinicalCnvRelease, SnapshotGenePanel, SnapshotModel, Unavailable
from .signed_record_findings import (
    SnapshotFindingReviewDrift,
    SnapshotParaphase,
    SnapshotParaphaseReview,
    SnapshotRepeatExpansions,
    SnapshotRepeatReview,
    SnapshotUnreviewedFinding,
)
from .signed_record_known_pathogenic import SnapshotKnownPathogenic
from .signed_record_mito import SnapshotMitochondrial
from .signed_record_nipt import SnapshotCnipt, SnapshotNipt
from .signed_record_qc import SnapshotSampleQc, SnapshotSequencingQc
from .signed_record_requested_panels import SnapshotRequestedPanels
from .signed_record_searches import SnapshotMarkedSearches
from .signed_record_second_hits import SnapshotSecondHits
from .sv_parents import SvParentOut
from .variants import ClinvarCogaOut, SvGeneLocationKind

# --- Provenance ------------------------------------------------------------------------


class SnapshotModule(SnapshotModel):
    """A module of the analysis's annotation manifest, with the version it ran at."""

    key: str
    label: str
    # ``unavailable`` when the version could not be read (``annotation_manifest_service``).
    version: Optional[str]
    detail: Optional[str]
    layer: Literal["reference", "pipeline"]
    by_modality: Optional[Dict[str, str]]


class SnapshotSoftware(SnapshotModel):
    version: str
    git_sha: str


# --- Evidence drift --------------------------------------------------------------------


class SnapshotClassificationDrift(SnapshotModel):
    """A reported small-variant classification whose frozen evidence moved, cannot be verified,
    or was never frozen (``no_snapshot``); ``noted`` is frozen with the others and not counted."""

    variant_id: str
    acmg_class: Optional[str]
    classified_by: Optional[str]
    classified_at: Optional[str]
    status: Literal["drifted", "noted", "unknown", "variant_missing", "no_snapshot"]
    annotation_version_from: Optional[str]
    annotation_version_to: Optional[str]
    clinvar_coga_from: Optional[List[ClinvarCogaOut]]
    clinvar_coga_to: Optional[List[ClinvarCogaOut]]
    changed: List[str]
    # The frozen and the current values, field by field (``classification_drift_service``).
    evidence_from: Optional[Dict[str, JsonValue]]
    evidence_to: Optional[Dict[str, JsonValue]]


class SnapshotDrift(SnapshotModel):
    checked: int
    drifted_count: int
    drifted: List[SnapshotClassificationDrift]


class SnapshotStructuralEvidence(SnapshotModel):
    """The inputs a CNV classification read of an SV (``structural_variant_evidence``): the genes
    its annotation names, how many protein-coding genes it hits an exon of by the assembly's
    transcripts with the row of section 3 that is (null where they could not be read), and what
    ClinGen's dosage curation says of it (null for an SV that changes no copy)."""

    source: Optional[str]
    sv_type: str
    chrom: str
    start: int
    end: int
    sv_len: Optional[int]
    remote_chrom: Optional[str]
    remote_start: Optional[int]
    gene_symbols: List[str]
    gene_count: Optional[int]
    gene_count_tier: Optional[Literal["3A", "3B", "3C"]]
    dosage: Optional[CnvDosageOut]
    inheritance: Optional[str]
    parents: List[SvParentOut]
    annotation_hash: str


class SnapshotStructuralClassificationDrift(SnapshotModel):
    variant_id: str
    classification: Optional[str]
    cnv_class: Optional[str]
    classified_by: Optional[str]
    classified_at: Optional[str]
    status: Literal["drifted", "unknown", "variant_missing", "no_snapshot"]
    changed: List[str]
    evidence_from: Optional[SnapshotStructuralEvidence]
    evidence_to: Optional[SnapshotStructuralEvidence]


class SnapshotStructuralDrift(SnapshotModel):
    checked: int
    drifted_count: int
    drifted: List[SnapshotStructuralClassificationDrift]


# --- Import state ------------------------------------------------------------------------


class SnapshotImportIncomplete(SnapshotModel):
    """What a partly failed package import left out (``report_signout_service.frozen_import_flag``)."""

    at: str
    failed_datasets: List[str]
    imported_datasets: List[str]
    job_id: Optional[str]
    failed_jobs: Dict[str, Optional[str]]
    failed_analysis_types: Dict[str, List[Optional[str]]]


class SnapshotUnfinishedImport(SnapshotModel):
    """A write of the family's data that began and did not finish; ``whole_family`` for the
    entry a failed overwrite's restore left."""

    job_id: Optional[str]
    at: str
    analysis_type: Optional[str]
    datasets: List[str]
    finished_datasets: List[str]
    whole_family: bool


# --- Package folders changed since the import (``package_changed_after_import``) ---------------


class SnapshotArchivedFolder(SnapshotModel):
    archived_at: str
    archived_by: str
    reason: str


class SnapshotRefusedDelivery(SnapshotModel):
    """The refused delivery of the folder in the state it was signed in."""

    delivery_id: str
    refused_at: str
    refused_by: str
    reason: str


class SnapshotPackageSourceChange(SnapshotModel):
    delivery_id: str
    folder: str
    kind: Literal["changed", "gone"]
    imported_fingerprint: Optional[str]
    fingerprint: Optional[str]
    listed: bool
    added: List[str]
    removed: List[str]
    changed: List[str]
    added_count: Optional[int]
    removed_count: Optional[int]
    changed_count: Optional[int]
    detected_at: Optional[str]
    found_at_sign_out: bool
    archived: Optional[SnapshotArchivedFolder]
    refused: Optional[SnapshotRefusedDelivery]
    analysis_type: str


# --- Reported variants, with their reviews as frozen ------------------------------------------


class SnapshotSmallVariantEvidence(SnapshotModel):
    """The evidence a small-variant classification rests on, as the review froze it
    (``small_variant_review_acmg.build_evidence_snapshot``): each group maps the fields of the
    writer's field tables to the values frozen; ``gene_constraint`` is null for any variant but a
    missense one."""

    annotation_version: Optional[str]
    annotation_set_hash: Optional[str]
    clinvar_coga: List[ClinvarCogaOut]
    transcript_id: Optional[str]
    consequence: Dict[str, Optional[str]]
    frequencies: Dict[str, Union[Number, List[str], None]]
    in_silico: Dict[str, Union[Number, str, None]]
    gene_constraint: Optional[Dict[str, Union[Number, str, None]]]
    captured_at: str


class SnapshotCompoundHetPair(SnapshotModel):
    """The compound-het pair review that reports a variant (``clinical_audit_service``)."""

    partner_variant_ids: List[str]
    gene: Optional[str]
    classification: Optional[str]
    tags: List[str]
    note: Optional[str]
    phase_status: Optional[str]


class SnapshotReportedVariant(SnapshotModel):
    variant_id: str
    classification: Optional[str]
    acmg_class: Optional[str]
    acmg: Optional[AcmgClassificationPayload]
    tags: List[str]
    note: Optional[str]
    evidence_snapshot: Optional[SnapshotSmallVariantEvidence]
    # The pair review that reports the variant; null for one its own tag reports.
    compound_het: Optional[SnapshotCompoundHetPair]
    # The class the review shows, by the family page's rule; null: *Not classified*.
    class_shown: Optional[str]
    # The condition that class is for; null when the reviewer named none.
    classified_for: Optional[ClassifiedFor]
    # Who gave the review its class, scoring and condition, and when; null for a review with
    # neither a class nor a scoring.
    classified_by: Optional[str]
    classified_at: Optional[str]


class SnapshotStructuralEvidenceSnapshot(SnapshotModel):
    """The evidence a CNV classification rests on, as the review froze it
    (``structural_variant_evidence.build_structural_evidence_snapshot``)."""

    evidence: SnapshotStructuralEvidence
    evidence_hash: str
    versions: Dict[str, str]
    captured_at: str


class SnapshotReportedStructuralVariant(SnapshotModel):
    variant_id: str
    classification: Optional[str]
    cnv_class: Optional[str]
    cnv_point_total: Optional[Number]
    cnv_acmg: Optional[CnvAcmgClassificationPayload]
    tags: List[str]
    note: Optional[str]
    evidence_snapshot: Optional[SnapshotStructuralEvidenceSnapshot]
    # As a reported small variant's.
    class_shown: Optional[str]
    classified_for: Optional[ClassifiedFor]
    classified_by: Optional[str]
    classified_at: Optional[str]


# --- What the analysis looked at: the record sections (``signed_record_sections``) ------------


class SnapshotSmallVariantGenotype(SnapshotModel):
    sample: str
    gt: str
    dp: Optional[int]
    gq: Optional[int]
    ad: Optional[List[int]]
    af: Optional[List[Number]]


class SnapshotSmallVariantDescription(SnapshotModel):
    variant_id: str
    source: Optional[str]
    chrom: str
    start: int
    end: int
    ref: Optional[str]
    alt: Optional[str]
    gene: Optional[str]
    gene_id: Optional[str]
    transcript: Optional[str]
    hgvsg: Optional[str]
    hgvsc: Optional[str]
    hgvsp: Optional[str]
    consequence: Optional[str]
    impact: Optional[str]
    mane_select: bool
    canonical: bool
    genotypes: List[SnapshotSmallVariantGenotype]


class SnapshotStructuralGenotype(SnapshotModel):
    sample: str
    gt: str
    cn: Optional[int]
    read_support: Optional[int]
    qual: Optional[Number]
    filter: Optional[str]
    # A segment call's: the log2 ratio of the sample's segment it was made of; null for another
    # caller's.
    log2_ratio: Optional[Number]


class SnapshotKnownCnvRegion(SnapshotModel):
    """A known CNV region of the clinical CNV knowledgebase an SV's loss or gain matches, as its
    card served it (``KnownCnvRegionOut``)."""

    id: str
    label: str
    chr: str
    start: int
    end: int
    cytoband: Optional[str]
    recurrent: bool
    hi_score: Optional[int]
    ts_score: Optional[int]
    covered: Number


class SnapshotSvGeneOverlap(SnapshotModel):
    """One gene a structural variant overlaps by the assembly's transcripts, read on one of its
    transcripts, as the SV list served it (``SvGeneOverlapBase``)."""

    gene: str
    transcript_id: str
    mane_select: bool
    exon_count: int
    exons: List[int]
    introns: List[int]
    whole_transcript: bool
    # How many ends of the SV lie inside the transcript, where they break it.
    ends_inside: int


class SnapshotSvGeneLocation(SnapshotModel):
    """Where a structural variant lies against the assembly's transcripts, and the genes it
    overlaps on them in the order its card ranked them (``sv_gene_ranking``): the first headed the
    card; its genes empty when intergenic."""

    location: SvGeneLocationKind
    genes: List[SnapshotSvGeneOverlap]


class SnapshotStructuralVariantDescription(SnapshotModel):
    variant_id: str
    source: Optional[str]
    sv_type: str
    copy_change: Optional[CopyChange]
    chrom: str
    start: int
    end: int
    length: Optional[int]
    remote_chrom: Optional[str]
    remote_start: Optional[int]
    # The genes its annotation names (``gene_symbols``), which can include genes beside it.
    annotated_genes: List[str]
    # Where it lies against the assembly's transcripts, with the genes it overlaps; null where the
    # assembly holds none, which says nothing of the genes.
    gene_location: Optional[SnapshotSvGeneLocation]
    cytoband: Optional[str]
    # The ISCN code its card named it by (``sv_iscn``); null for an SV that changes no copy or
    # whose bands are not known.
    iscn: Optional[str]
    # A segment call's support as its card showed it (``segment_calls.segment_call_extra``): each
    # sample's log2 ratio against the level it was read at, with the sex read on chrX or chrY; and
    # the bounds that made the call, each with the profile it came from (an admin's or
    # provisional). Empty and null for another caller's SV.
    segment_calls: List[str]
    segment_call_bounds: Optional[str]
    # The known CNV regions its loss or gain matches, the most covered first; empty for an SV that
    # changes no copy, null on an assembly without a clinical CNV knowledgebase.
    known_cnv_regions: Optional[List[SnapshotKnownCnvRegion]]
    genotypes: List[SnapshotStructuralGenotype]


class SnapshotVariantDescriptions(SnapshotModel):
    small: List[SnapshotSmallVariantDescription]
    structural: List[SnapshotStructuralVariantDescription]


class SnapshotUnreportedVariant(SnapshotModel):
    """A small variant or SV classified as class 4 or 5 that is not on the report: what names it to
    a reader (its gene and HGVS, or its type, locus and genes; its ID where the analysis's data no
    longer hold it) and the class its review shows."""

    kind: Literal["small_variant", "structural_variant"]
    variant_id: str
    name: str
    class_shown: str


class SnapshotUnreportedPathogenic(SnapshotModel):
    """The class 4 and 5 variants that are not on the report (``signed_record_unreported``), and how
    many more a carrier screen leaves out: carried by one partner only, in a gene the other carries
    none in, and not X-linked; 0 in any other analysis."""

    variants: List[SnapshotUnreportedVariant]
    one_partner_only: int


class SnapshotAppliedGenePanel(SnapshotGenePanel):
    """A panel version the analysis's searches applied (``panel_use_audit.applied_gene_panels``)."""

    first_applied_at: Optional[str]
    first_applied_by: Optional[str]
    first_search: Optional[str]
    # The analysis that first search was of; None for a search of no one analysis, which stands in
    # the record of each of the family's analyses.
    analysis: Optional[str]


class SnapshotGenePanels(SnapshotModel):
    applied: List[SnapshotAppliedGenePanel]


class SnapshotGeneReferenceSource(SnapshotModel):
    source: str
    status: Optional[str]
    release: Optional[str]
    checksum: Optional[str]
    genes: List[str]


class SnapshotGeneReference(SnapshotModel):
    genes: List[str]
    sources: List[SnapshotGeneReferenceSource]
    not_in_reference: List[str]


class SnapshotClinvarRelease(SnapshotModel):
    release: str
    source_version: Optional[str]
    source_url: Optional[str]
    loaded_at: Optional[str]
    records: Optional[int]


class SnapshotReferenceData(SnapshotModel):
    """The releases of the reference data the analysis read; a part is null when none is
    loaded for the assembly, and the fixed sentence when it could not be read."""

    gene_reference: Union[Unavailable, SnapshotGeneReference]
    clinical_cnvs: Union[Unavailable, SnapshotClinicalCnvRelease, None]
    clinvar_coga: Union[Unavailable, SnapshotClinvarRelease, None]


class SnapshotCoverageFile(SnapshotModel):
    file: Optional[str]
    rows: Optional[int]
    loaded_at: Optional[str]
    loaded_from: Optional[str]
    declared: Optional[str]
    normalization: Optional[str]


class SnapshotCoverageTrack(SnapshotModel):
    sample: str
    source: str
    content: Literal["read_depth", "log2_ratio", "unknown"]
    files: List[SnapshotCoverageFile]


class SnapshotCoverageTracks(SnapshotModel):
    tracks: List[SnapshotCoverageTrack]


class SnapshotIntakeChange(SnapshotModel):
    """A field a correction changed in the delivered package, with its value before and after."""

    path: Optional[str]
    kind: Optional[str]
    before: JsonValue
    after: JsonValue


class SnapshotIntakeCorrection(SnapshotModel):
    revision: Optional[int]
    reason: Optional[str]
    by: Optional[str]
    at: Optional[str]
    changes: List[SnapshotIntakeChange]


class SnapshotIntakeDelivery(SnapshotModel):
    analysis_type: str
    id: Optional[str]
    run_id: Optional[str]
    package_file_sha256: Optional[str]
    package_fingerprint: Optional[str]
    revision: Optional[int]
    package_sha256: Optional[str]
    corrections: List[SnapshotIntakeCorrection]


class SnapshotPackageIntake(SnapshotModel):
    deliveries: List[SnapshotIntakeDelivery]


# --- The members the analysis read (``signed_record_sections.analysis_members``) -----------


class SnapshotMember(SnapshotModel):
    """A member whose sample the analysis read, as the family held it at sign-out."""

    sample_id: str
    role: MemberRole
    sex: MemberSex
    clinical_status: ClinicalStatus
    # The tissue the sample's DNA was taken from (``sample_tissue``); null: none recorded.
    tissue: Optional[Tissue]
    # The other samples of the member's person the analysis read (``same_individual``).
    same_individual_as: List[str]


class SnapshotMembers(SnapshotModel):
    members: List[SnapshotMember]


# --- What the analysis was asked (``signed_record_question.clinical_question``) -------------


class SnapshotPhenotypeTerm(SnapshotModel):
    hpo_id: str
    # The term's name in the HPO release loaded at sign-out.
    label: str
    status: Literal["present", "absent", "unknown"]


class SnapshotMemberPhenotype(SnapshotModel):
    sample_id: str
    terms: List[SnapshotPhenotypeTerm]


class SnapshotIndicationRegion(SnapshotModel):
    label: str
    chrom: str
    start: int
    end: int


class SnapshotIndicationMember(SnapshotModel):
    """A member's statuses for the indication's disorder, and its role in the PGT analysis."""

    sample_id: str
    clinical_status: ClinicalStatus
    carrier_status: CarrierStatus
    carrier_type: Optional[CarrierType]
    # The test the carrier status rests on: which causal variant of the indication, and its report.
    carrier_test: Optional[CarrierTest]
    pgt_role: Optional[PgtRole]


class SnapshotIndication(SnapshotModel):
    label: str
    # The region of interest as given, and its locus on the family's assembly (null: none was
    # given, or it was not found there).
    roi_query: Optional[str]
    roi: Optional[SnapshotIndicationRegion]
    inheritance_model: Optional[InheritanceModel]
    # The embryos' donor it states to be without the disorder.
    clear_donor: Optional[ClearDonor]
    # None: not recorded.
    causal_variants: List[CausalVariant]
    # The members the analysis read that the indication names.
    members: List[SnapshotIndicationMember]


class SnapshotClinicalQuestion(SnapshotModel):
    """The phenotype of the members the analysis read (a member without a term is left out), and
    what the family is analysed for."""

    phenotypes: List[SnapshotMemberPhenotype]
    indications: List[SnapshotIndication]


# --- The snapshot --------------------------------------------------------------------------


# --- Gene coverage ---------------------------------------------------------------------


class SnapshotGeneCoverageLimits(SnapshotModel):
    """The depths (x) the genes were read against, each with the QC profile that set it (null:
    provisional)."""

    assessed_from: Number
    not_assessed_below: Number
    assessed_profile: Optional[str]
    not_assessed_profile: Optional[str]


class SnapshotGeneCoverageGene(SnapshotModel):
    """A gene partly assessed in a sample: its mean depth over the exons' measured part, the depth
    of its shallowest region and that part of the exons, in percent."""

    gene: str
    mean: Number
    lowest: Number
    measured_percent: Number


class SnapshotGeneCoverageSample(SnapshotModel):
    """A sample's per-gene depth: its file, the median length of the file's regions over exons, how
    many genes were assessed, and each that was partly or not."""

    sample: str
    file: str
    region_length: int
    loaded_at: Optional[str]
    assessed: int
    partly: List[SnapshotGeneCoverageGene]
    not_assessed: List[str]


class SnapshotGeneCoverage(SnapshotModel):
    """How deep each sample was read over the genes of the panels the analysis applied. No sample
    where the analysis's package delivered no per-gene depth; no gene where it applied no panel."""

    limits: SnapshotGeneCoverageLimits
    gene_count: int
    # The applied panel versions whose genes CoGA no longer holds, which are not among them.
    missing_panels: List[str]
    samples: List[SnapshotGeneCoverageSample]
    without_depth: List[str]


class ReportSnapshotBody(SnapshotModel):
    """What ``build_report_snapshot`` assembles of one of the family's analyses: what the
    record is, its provenance, the reported variants with their reviews, the drift and QC
    states, the import state, the package folders, the members the analysis read and what it
    looked at, and the repeat and Paraphase reviews with their drift and the findings without a
    review."""

    # The format the record is written in, which its JSON Schema describes
    # (``signed_record_json_schema``): another number once a record has another shape than that.
    record_format: Literal["coga-signed-record/1"]
    record_statement: str
    family_id: str
    # What the family was in CoGA for: a record of a control, an EQA case or training is no patient's.
    family_purpose: FamilyPurpose
    # The analysis the record closes; null for a family that holds none (its record covers it
    # whole).
    analysis_type: Optional[str]
    # The laboratory's request that analysis answers; null when CoGA holds none.
    request_id: Optional[str]
    assembly: Optional[str]
    modules: List[SnapshotModule]
    software: SnapshotSoftware
    drift: SnapshotDrift
    structural_drift: SnapshotStructuralDrift
    sample_qc: SnapshotSampleQc
    sequencing_qc: SnapshotSequencingQc
    import_incomplete: Optional[SnapshotImportIncomplete]
    import_unfinished: Dict[str, SnapshotUnfinishedImport]
    package_source_changes: List[SnapshotPackageSourceChange]
    reported_variants: List[SnapshotReportedVariant]
    reported_structural_variants: List[SnapshotReportedStructuralVariant]
    members: Union[Unavailable, SnapshotMembers]
    clinical_question: Union[Unavailable, SnapshotClinicalQuestion]
    variant_descriptions: Union[Unavailable, SnapshotVariantDescriptions]
    second_hits: Union[Unavailable, SnapshotSecondHits]
    unreported_pathogenic: Union[Unavailable, SnapshotUnreportedPathogenic]
    marked_searches: Union[Unavailable, SnapshotMarkedSearches]
    # A rare-disease analysis's and a carrier screen's; null in every other record.
    requested_panels: Union[Unavailable, SnapshotRequestedPanels, None]
    # A rare-disease analysis's; null in every other record.
    known_pathogenic: Union[Unavailable, SnapshotKnownPathogenic, None]
    gene_panels: Union[Unavailable, SnapshotGenePanels]
    reference_data: SnapshotReferenceData
    repeat_expansions: Union[Unavailable, SnapshotRepeatExpansions]
    paraphase: Union[Unavailable, SnapshotParaphase]
    mitochondrial: Union[Unavailable, SnapshotMitochondrial]
    # As the Sample QC page shows it: the same model.
    homozygosity: Union[Unavailable, FamilyHomozygosityOut]
    coverage_tracks: Union[Unavailable, SnapshotCoverageTracks]
    gene_coverage: Union[Unavailable, SnapshotGeneCoverage]
    package_intake: Union[Unavailable, SnapshotPackageIntake]
    # One application's section each: null in every other family's record.
    carrier_couple: Union[Unavailable, CoupleScreenOut, None]
    pregnancy: Union[Unavailable, PregnancyOut, None]
    pgt_analysis: Union[Unavailable, PgtAnalysisOut, None]
    nipt: Union[Unavailable, SnapshotNipt, None]
    cnipt: Union[Unavailable, SnapshotCnipt, None]
    repeat_expansion_reviews: List[SnapshotRepeatReview]
    paraphase_reviews: List[SnapshotParaphaseReview]
    finding_review_drift: SnapshotFindingReviewDrift
    unreviewed_findings: List[SnapshotUnreviewedFinding]


# What the signer concludes of the analysis: something reportable, only uncertain findings, nothing
# reportable, or no answer.
OutcomeCode = Literal["finding", "uncertain", "no_finding", "inconclusive"]


class SnapshotOutcome(SnapshotModel):
    """The analytical outcome the signer chose (``signout_outcome``), in the application's words as
    the dialog showed them, what on the report or left off it did not fit that choice, and the reason,
    which an inconclusive outcome and one that does not fit hold."""

    code: OutcomeCode
    label: str
    contradicted_by: List[str]
    reason: Optional[str]


# Why an analysis is signed out again: an error is corrected, a finding is classified otherwise,
# the data are new or were imported again, the question changed, or another reason, which the
# reason says.
AmendmentCategory = Literal["correction", "reclassification", "new_data", "changed_question", "other"]


class SnapshotAmendment(SnapshotModel):
    """The signed version of the same analysis this record amends, by its number and the report
    code the EPD report quotes it by, and why it was signed again (``signout_amendment``)."""

    version: int
    report_code: Optional[str]
    category: AmendmentCategory
    reason: str


class ReportSnapshot(ReportSnapshotBody):
    """The record as signed and hashed: the body, its version, who signed it and when, the
    analytical outcome, the version it amends, each gate's acknowledgement with its reason, and the
    confirmation of the PGT indications (``sign_out_report``)."""

    version: int
    generated_at: str
    signed_out_by: str
    # Null for a PGT and a conventional NIPT, whose results are per embryo and per target.
    outcome: Optional[SnapshotOutcome]
    # Null for the first record of its analysis.
    amendment: Optional[SnapshotAmendment]
    acknowledged_drift: bool
    drift_acknowledgement_reason: Optional[str]
    acknowledged_qc: bool
    qc_acknowledgement_reason: Optional[str]
    acknowledged_import_incomplete: bool
    import_incomplete_acknowledgement_reason: Optional[str]
    acknowledged_package_source_change: bool
    package_source_change_acknowledgement_reason: Optional[str]
    acknowledged_unreviewed_findings: bool
    unreviewed_findings_acknowledgement_reason: Optional[str]
    # The signer confirmed the PGT indications the record's embryo calls were made for as exactly
    # those of the request (``signout_indications``); false in a record without them.
    indications_confirmed: bool


def signed_record_json_schema() -> dict[str, Any]:
    """The JSON Schema of ``coga-signed-record/1`` (draft 2020-12), the record as it is stored."""
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "coga-signed-record-1.schema.json",
        **ReportSnapshot.model_json_schema(mode="serialization"),
        "title": "coga-signed-record/1",
        "description": (
            "The record CoGA freezes when one analysis of a family is signed out: what `snapshot` "
            "holds in the downloaded file of a signed version (docs/clinical-traceability.md). It "
            "holds every key named here. A section that could not be read when the record was made "
            "holds `unavailable` with the reason, and one application's section is null in every "
            "other record."
        ),
    }
