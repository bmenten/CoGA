"""Annotation manifest, classification drift, clinical audit, report sign-out, integrity anchors, request and UI event logs."""

from datetime import date, datetime
from typing import Annotated, Any, Dict, List, Optional

from pydantic import BaseModel, Field, StringConstraints

from ..services.event_log_paging import EventWindow
from ..services.family_analysis_types import ANALYSIS_KEY_MAX_LENGTH
from .genes import InheritanceMode
from .signed_record import AmendmentCategory, OutcomeCode, ReportSnapshot, SnapshotAmendment, SnapshotOutcome
from .signout_submissions import SignoutSubmissionOut
from .variants import ClinvarCogaOut


class AnnotationModuleOut(BaseModel):
    """One annotation/reference module and the version that backed the data."""

    key: str
    label: str
    version: Optional[str] = None
    detail: Optional[str] = None
    layer: str  # "pipeline" (per-family upstream) | "reference" (platform-loaded)
    # Per-modality versions: {modality: version} when the same database
    # was cited at different releases by different pipelines (e.g. SNV vs SV GENCODE).
    by_modality: Optional[Dict[str, str]] = None


class AnalysisAnnotationManifestOut(BaseModel):
    """The annotation/reference version manifest of one of a family's analyses: the versions a
    sign-out of that analysis freezes (report provenance)."""

    # The analysis (its package record's key); None for a family that holds no analysis.
    analysis_type: Optional[str] = None
    source: Optional[str] = None  # "manifest" | "vcf_header" | "manual"
    recorded_at: Optional[datetime] = None
    recorded_by: Optional[str] = None
    modules: List[AnnotationModuleOut] = Field(default_factory=list)


class AnnotationManifestOut(BaseModel):
    """A family's annotation manifests: one per analysis it holds, sorted by analysis, or one of
    no analysis for a family that holds none."""

    family_id: str
    assembly: Optional[str] = None
    analyses: List[AnalysisAnnotationManifestOut] = Field(default_factory=list)


class AnnotationManifestUpdate(BaseModel):
    """Record/override the upstream annotation module versions of one of a family's analyses."""

    # The analysis whose manifest it replaces: required for a family that holds several, the
    # family's only one otherwise (none for a family that holds none).
    analysis_type: Optional[str] = Field(default=None, max_length=ANALYSIS_KEY_MAX_LENGTH)
    # A replacement is always recorded as 'manual'.
    modules: Dict[str, Any] = Field(default_factory=dict)


class ClassificationDriftItem(BaseModel):
    """A classification whose backing annotation changed since it was made."""

    variant_id: str
    acmg_class: Optional[str] = None
    classified_by: Optional[str] = None
    classified_at: Optional[datetime] = None
    # "noted": only the review status or the stars of CoGA's same ClinVar classification moved
    # (shown, not counted at sign-out).
    status: str  # "drifted" | "noted" | "unknown" | "variant_missing"
    annotation_version_from: Optional[str] = None
    annotation_version_to: Optional[str] = None
    # Each ALT's ClinVar in CoGA's release as frozen and as it is now (None: the snapshot froze
    # none that can be read; the variant is gone). The annotation's ClinVar is not compared.
    clinvar_coga_from: Optional[List[ClinvarCogaOut]] = None
    clinvar_coga_to: Optional[List[ClinvarCogaOut]] = None
    # What moved: "clinvar_coga" (an ALT's ClinVar classification in CoGA's release); "transcript_id" (the primary transcript the values
    # are read from); its consequence ("effect", "impact", "lof": the LOFTEE call); a
    # population frequency ("gnomad_af", "gnomad_exomes_af", "gnomad_genomes_af",
    # "gnomad_popmax_af", "topmed_af", "gnomad_ac", "gnomad_hom_count",
    # "gnomad_hemi_count") or the gnomAD datasets the callset was annotated with
    # ("gnomad_annotated"), or its gnomAD frequencies that list several values, of which none is
    # read ("gnomad_af_unread"); an in-silico score ("cadd_phred", "revel", "spliceai_max",
    # "sift", "polyphen", "alpha_missense_class", "alpha_missense_pathogenicity"); a
    # missense variant's gene "gene_missense_z" and its source "gene_missense_z_source"
    # ("gene_profile" or "vcf"); or "annotations", the annotation set.
    changed: List[str] = Field(default_factory=list)
    # The transcript, consequence, frequencies, in-silico scores and (a missense variant's)
    # gene missense Z and its source as frozen and as they are now (None when the variant is
    # gone).
    evidence_from: Optional[Dict[str, Any]] = None
    evidence_to: Optional[Dict[str, Any]] = None


class ClinvarReanalysisItemOut(BaseModel):
    """A variant of a signed analysis that CoGA's current ClinVar release classifies otherwise
    than it was frozen (the ClinVar design's phase 3, B10): the family analysis's latest signed
    version, the variant, whether the record reports it, its class, and its ClinVar per ALT as
    frozen and as the current release has it."""

    family_id: str
    analysis: Optional[str] = None
    version: int
    signed_out_at: datetime
    report_code: str
    variant_id: str
    reported: bool
    classification: Optional[str] = None
    clinvar_coga_frozen: List[ClinvarCogaOut]
    clinvar_coga_now: List[ClinvarCogaOut]


class ClinvarReanalysisOut(BaseModel):
    """A project's signed analyses with a variant CoGA's current ClinVar release classifies
    otherwise; read only. ``releases``: the current release of each assembly read (None: none
    loaded)."""

    project_id: str
    releases: Dict[str, Optional[date]]
    items: List[ClinvarReanalysisItemOut]


class SignedVariantCarrierOut(BaseModel):
    """A member of a signed analysis who carries a listed variant, with the genotype called."""

    sample_id: str
    genotype: str


class ClinvarNewPathogenicItemOut(BaseModel):
    """An allele ClinVar classifies (likely) pathogenic since a release newer than the one the
    analysis was signed with, that members of the analysis carry and nobody reported or
    classified."""

    family_id: str
    analysis: Optional[str] = None
    version: int
    signed_out_at: datetime
    report_code: str
    variant_id: str
    genes: List[str]
    carriers: List[SignedVariantCarrierOut]
    # The filters of its caller a carrier's call failed; empty where every one passed.
    failed_filters: List[str]
    # The release the version was signed with (None: none), the allele's value now, and the
    # release since which it is (likely) pathogenic.
    clinvar_release_signed: Optional[date] = None
    clinvar_coga: ClinvarCogaOut
    pathogenic_since: date
    # One heterozygous call in a gene curated for recessive disease only, without another variant
    # of the gene listed or reported in the analysis, and not one a couple shares.
    recessive_carrier: bool


class ClinvarNewPathogenicOffPanelOut(BaseModel):
    """How many such alleles an analysis holds outside the gene panels it was signed with."""

    family_id: str
    analysis: Optional[str] = None
    version: int
    alleles: int


class ClinvarNewPathogenicOut(BaseModel):
    """A project's signed analyses with an allele ClinVar classifies (likely) pathogenic since
    their sign-out and nobody reviewed; read only. ``releases``: the current release of each
    assembly read (None: none loaded)."""

    project_id: str
    releases: Dict[str, Optional[date]]
    items: List[ClinvarNewPathogenicItemOut]
    off_panel: List[ClinvarNewPathogenicOffPanelOut]


class MendeliomeVersionOut(BaseModel):
    """A version of the Mendeliome, with the Monarch release it was built from."""

    version: int
    monarch_release: Optional[str] = None
    created_at: datetime


class NewGeneOut(BaseModel):
    """A gene the Mendeliome holds now and did not at a sign-out: the diseases Monarch links it to
    and its curated modes of inheritance (GenCC, ClinGen; empty: none curated)."""

    symbol: str
    diseases: List[str]
    inheritance: List[InheritanceMode]


class NewGeneCandidateOut(BaseModel):
    """A variant of a signed analysis in a gene linked to a disease since: rare, damaging, fitting
    the gene's inheritance in the family, and not reviewed."""

    family_id: str
    analysis: Optional[str] = None
    version: int
    signed_out_at: datetime
    report_code: str
    gene: str
    variant_id: str
    consequence: Optional[str] = None
    hgvsc: Optional[str] = None
    hgvsp: Optional[str] = None
    # The modes of inheritance the variant fits in the family, of those its gene is met by.
    inheritance: List[str]
    carriers: List[SignedVariantCarrierOut]


class NewGeneCandidatesOut(BaseModel):
    """A batch of a project's signed analyses searched for variants in genes linked to a disease
    since their sign-out; read only. ``mendeliome``: the current one (None: none built).
    ``analyses``: how many there are to search in all. ``next``: the ``offset`` the following
    batch starts at (None: this was the last). ``genes``: those of ``items``. ``svs_not_read``: the
    families whose structural variants could not be read, whose pairs with one are missing."""

    project_id: str
    mendeliome: Optional[MendeliomeVersionOut] = None
    analyses: int
    next: Optional[int] = None
    genes: List[NewGeneOut]
    items: List[NewGeneCandidateOut]
    svs_not_read: List[str]


class StructuralClassificationDriftItem(BaseModel):
    """A structural-variant / CNV classification whose frozen evidence changed since it
    was made (services/structural_variant_evidence.py)."""

    variant_id: str
    classification: Optional[str] = None
    cnv_class: Optional[str] = None
    classified_by: Optional[str] = None
    classified_at: Optional[datetime] = None
    status: str  # "drifted" | "unknown" | "variant_missing"
    # What moved: "source", "sv_type", "locus", "gene_symbols", "copy_change", "dosage_regions",
    # "dosage_genes", "constrained_genes", "benign_regions", "gene_count_tier", "inheritance",
    # "parents", "annotations".
    changed: List[str] = Field(default_factory=list)
    # The evidence as frozen and as it is now (`structural_variant_evidence.structural_evidence`),
    # with the numbers that are frozen and not compared. None when not available.
    evidence_from: Optional[Dict[str, Any]] = None
    evidence_to: Optional[Dict[str, Any]] = None


class StructuralClassificationDriftOut(BaseModel):
    """Evidence-drift summary for a family's structural-variant / CNV classifications."""

    checked: int = 0
    drifted_count: int = 0
    drifted: List[StructuralClassificationDriftItem] = Field(default_factory=list)


class ClassificationDriftOut(BaseModel):
    """Evidence-drift summary for a family's ACMG classifications: the small variants at
    the top level, the structural variants and CNVs under ``structural``."""

    family_id: str
    checked: int
    drifted_count: int
    drifted: List[ClassificationDriftItem] = Field(default_factory=list)
    structural: StructuralClassificationDriftOut = Field(
        default_factory=StructuralClassificationDriftOut
    )


class ClinicalAuditEventOut(BaseModel):
    """One immutable clinical action (who did what, when, before -> after)."""

    id: str
    created_at: datetime
    variant_id: Optional[str] = None
    actor: str
    action: str
    summary: Optional[str] = None
    before: Optional[Dict[str, Any]] = None
    after: Optional[Dict[str, Any]] = None
    # The family's analysis the event is of: whose review it changed (analysis_reviews.py), or whose
    # search applied a gene panel (panel_use_audit.py), say; None for an event of no one analysis.
    analysis: Optional[str] = None


class ClinicalAuditOut(BaseModel):
    """A page of a family's clinical audit timeline (most recent first).

    ``total`` is how many events the family's trail holds, read with the page. When
    ``has_more`` is true, older events remain: ask for them with ``before`` set to the id
    of the page's last event.
    """

    family_id: str
    total: int
    has_more: bool
    events: List[ClinicalAuditEventOut] = Field(default_factory=list)


# The fingerprint of the concerns a gate's refusal listed: a SHA-256, in lower-case hex.
_CONCERNS_FINGERPRINT = r"^[0-9a-f]{64}$"


# The reason a signer gives beside an outcome or an amendment.
_SignoutReason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class ReportOutcome(BaseModel):
    """What the signer concludes of the analysis (``signout_outcome``): one of the refusal's options,
    the reason where that option asks one, and the ``concerns_fingerprint`` of the refusal, so the
    choice is made of the report as its dialog showed it."""

    code: OutcomeCode
    reason: Optional[_SignoutReason] = None
    concerns_fingerprint: str = Field(pattern=_CONCERNS_FINGERPRINT)


class ReportAmendment(BaseModel):
    """Why an analysis with a signed version is signed out again: the version amended, as the
    refusal named it (``signout_amendment``), a category and the reason."""

    version: int = Field(ge=1)
    category: AmendmentCategory
    reason: _SignoutReason


class ReportSignoutRequest(BaseModel):
    """Sign out the current report.

    Evidence drift, a failing sample-integrity QC, an incomplete import (a family
    package import that partly failed), a package folder that changed or went after its import
    and a finding whose review is not finished must each be explicitly acknowledged, and each
    acknowledgement requires a reason and the fingerprint of the concerns it covers: the
    ``concerns_fingerprint`` of the 409 that listed them. A sign-out whose
    concerns are no longer those is refused with them as they are now. A record that holds the
    PGT embryo calls is signed only once the signer confirmed its indications, by the fingerprint
    of the refusal that listed them. Every analysis but a PGT and a conventional NIPT is signed
    out with its analytical ``outcome``, and one with a signed version again only with an
    ``amendment``.
    """

    # What the analysis concludes; none for a PGT and a conventional NIPT.
    outcome: Optional[ReportOutcome] = None
    # Why the analysis is signed out again; none for its first sign-out.
    amendment: Optional[ReportAmendment] = None
    acknowledge_drift: bool = False
    drift_acknowledgement_reason: Optional[str] = None
    drift_concerns_fingerprint: Optional[str] = Field(default=None, pattern=_CONCERNS_FINGERPRINT)
    acknowledge_qc: bool = False
    qc_acknowledgement_reason: Optional[str] = None
    qc_concerns_fingerprint: Optional[str] = Field(default=None, pattern=_CONCERNS_FINGERPRINT)
    acknowledge_import_incomplete: bool = False
    import_incomplete_acknowledgement_reason: Optional[str] = None
    import_incomplete_concerns_fingerprint: Optional[str] = Field(
        default=None, pattern=_CONCERNS_FINGERPRINT
    )
    # The package folder the family's data came from changed, or went, after its import
    # (package_changed_after_import.py).
    acknowledge_package_source_change: bool = False
    package_source_change_acknowledgement_reason: Optional[str] = None
    package_source_change_concerns_fingerprint: Optional[str] = Field(
        default=None, pattern=_CONCERNS_FINGERPRINT
    )
    # A finding whose review is not finished (REQ-TRACE-016).
    acknowledge_unreviewed_findings: bool = False
    unreviewed_findings_acknowledgement_reason: Optional[str] = None
    unreviewed_findings_concerns_fingerprint: Optional[str] = Field(
        default=None, pattern=_CONCERNS_FINGERPRINT
    )
    # The PGT indications the signer confirmed as exactly those of the request, with the analyst's
    # conclusions listed below them: the ``concerns_fingerprint`` of the refusal that listed them
    # (signout_indications.py).
    indications_confirmation_fingerprint: Optional[str] = Field(default=None, pattern=_CONCERNS_FINGERPRINT)
    # The analysis to sign out: each is signed out on its own (the owner's decision of
    # 2026-11-19). Required when the family holds two or more; without one, the family's only
    # analysis, or the whole family when it holds none.
    analysis_type: Optional[str] = Field(default=None, max_length=ANALYSIS_KEY_MAX_LENGTH)


class ReportSnapshotGapOut(BaseModel):
    """A part of a signed snapshot that was frozen as unavailable, and why."""

    section: str
    item: str
    reason: str


class ReportSignoutSummary(BaseModel):
    version: int
    # The analysis the record closes (None: a family that holds none, whose record covers it
    # whole).
    analysis_type: Optional[str] = None
    signed_out_by: str
    signed_out_at: datetime
    content_hash: str
    # The code the EPD report quotes for this record: made from the family, the version and
    # the content hash (services/report_code.py), so no column holds it. None only for a
    # record whose stored fields cannot make one.
    report_code: Optional[str] = None
    # What the signer concluded; None for a PGT and a conventional NIPT.
    outcome: Optional[SnapshotOutcome] = None
    # The version of the analysis this one amends, and why; None for the analysis's first.
    amendment: Optional[SnapshotAmendment] = None
    # Frozen software identity that produced this sign-out, extracted from the JSONB
    # snapshot.
    software_version: Optional[str] = None
    git_sha: Optional[str] = None
    # Frozen Sample-integrity QC verdict + override, extracted from the JSONB snapshot like
    # the software identity.
    qc_status: Optional[str] = None
    qc_acknowledged: Optional[bool] = None
    qc_acknowledgement_reason: Optional[str] = None
    # Frozen evidence-drift override and its reason.
    drift_acknowledged: Optional[bool] = None
    drift_acknowledgement_reason: Optional[str] = None
    # Frozen incomplete-import state and its override: the datasets a partly failed
    # package import had not loaded when the report was signed (NULL when the import was
    # complete), the import job whose record holds each dataset's error (NULL when not
    # recorded), and the acknowledgement.
    import_incomplete_failed_datasets: Optional[List[str]] = None
    import_incomplete_job_id: Optional[str] = None
    import_incomplete_acknowledged: Optional[bool] = None
    import_incomplete_acknowledgement_reason: Optional[str] = None
    # The override of the gate for findings whose review is not finished, and its reason.
    unreviewed_findings_acknowledged: Optional[bool] = None
    unreviewed_findings_acknowledgement_reason: Optional[str] = None
    # Re-verification of the stored content hash against the snapshot, done on detail
    # reads (None when not checked, e.g. in list views). False ⇒ snapshot was tampered.
    verified: Optional[bool] = None


class ReportSignoutDetail(ReportSignoutSummary):
    """A frozen, content-hashed report snapshot (``schemas/signed_record.py``: the record's
    one definition, from which the frontend's types are generated)."""

    snapshot: Optional[ReportSnapshot] = None
    # What this version's snapshot froze as unavailable. The report page renders a signed
    # version from its snapshot alone, so it names these.
    not_captured: List[ReportSnapshotGapOut] = Field(default_factory=list)


class ReportCodeLookupOut(BaseModel):
    """The signed record a report code names (``GET /report-codes/{code}``).

    The EPD report refers to the record by its code; this says which family and version it
    is, to open it at ``/families/{family_id}/report?version={version}``, what its signer
    concluded, and whether the analysis was signed again since.
    """

    report_code: str
    family_id: str
    version: int
    signed_out_at: datetime
    signed_out_by: str
    content_hash: str
    # None for a PGT and a conventional NIPT.
    outcome: Optional[SnapshotOutcome]
    # The latest signed version of the same analysis, when it is a later one.
    superseded_by: Optional[int]


class ReportSignoutListOut(BaseModel):
    family_id: str
    # The latest version of any analysis.
    latest: Optional[ReportSignoutSummary] = None
    # The latest version of each analysis signed out, in the order of the analyses (a record of
    # no analysis first).
    latest_per_analysis: List[ReportSignoutSummary] = Field(default_factory=list)
    signouts: List[ReportSignoutSummary] = Field(default_factory=list)
    # Each analysis handed over for sign-out and not signed since, sent back or not.
    submissions: List[SignoutSubmissionOut]


class ReportSignoutCheckOut(BaseModel):
    """Whether the report, as it would be signed now, matches the latest sign-out.

    ``matches`` is None when the family has never been signed out. ``changed_sections``
    names the snapshot sections whose content differs from the signed one, each section
    compared whole but for what ``signout_check`` leaves out; ``not_captured`` the parts the
    signed snapshot records as unavailable.
    """

    family_id: str
    # The analysis checked: the report as a sign-out of it would freeze it, against its latest
    # version.
    analysis_type: Optional[str] = None
    version: Optional[int] = None
    content_hash: Optional[str] = None
    matches: Optional[bool] = None
    changed_sections: List[str] = Field(default_factory=list)
    # The positions of the indications whose part of the PGT embryo calls changed (or that only
    # one of the two records holds), when ``pgt_analysis`` is among the changed sections.
    changed_indications: List[int] = Field(default_factory=list)
    # Whether the embryos' gains and losses beside those calls (``PgtAnalysisOut.copy_number``) did.
    changed_copy_number: bool = False
    # Whether what the analyst concluded of the embryos (``PgtCombinedCallOut.conclusion``) did.
    changed_conclusions: bool = False
    not_captured: List[ReportSnapshotGapOut] = Field(default_factory=list)
    checked_at: datetime


class IntegrityVerifyOut(BaseModel):
    """Result of re-walking an append-only table's per-family tamper-evidence chain."""

    table: str
    family_id: str
    verified: bool
    rows_checked: int
    first_bad_row: Optional[str] = None
    reason: Optional[str] = None


class IntegrityAnchorOut(BaseModel):
    """A signed chain-head anchor (the verbatim signed blob is self-verifying)."""

    anchor_seq: int
    created_at: datetime
    prev_anchor_hash: Optional[str] = None
    anchor_root: str
    anchor_hash: str
    chain_count: int
    key_id: str
    algo: str
    public_key: Optional[str] = None
    signature: Optional[str] = None


class IntegrityAnchorVerifyOut(BaseModel):
    """Result of verifying the live chains against the latest signed anchor."""

    status: str  # ok | diverged | signature_invalid | unknown_key | unverifiable_unsigned | no_anchor
    anchor_seq: Optional[int] = None
    chain_count: int = 0
    diverged: List[Dict[str, Any]] = Field(default_factory=list)
    reason: Optional[str] = None


class AuditLogEventOut(BaseModel):
    id: str
    created_at: datetime
    user_id: Optional[str] = None
    user_email: Optional[str] = None
    user_role: Optional[str] = None
    method: str
    route_path: Optional[str] = None
    path: str
    query_string: Optional[str] = None
    status_code: int
    duration_ms: int
    remote_ip: Optional[str] = None
    user_agent: Optional[str] = None
    referer: Optional[str] = None
    protocol: Optional[str] = None
    request_body: Optional[Any] = None
    request_meta: Dict[str, Any] = Field(default_factory=dict)
    db_update: Optional[Dict[str, Any]] = None
    error: Optional[str] = None


class EventLogPageOut(BaseModel):
    """What a page of an event log carries beside its rows (services/event_log_paging.py): the
    cursors that lead to the page before and the page after (null at an end), and the date
    window read (``since`` null for all time). There is no total: the list does not count."""

    page_size: int
    next_cursor: Optional[str] = None
    previous_cursor: Optional[str] = None
    window: EventWindow
    since: Optional[datetime] = None


class AuditLogPageOut(EventLogPageOut):
    items: List[AuditLogEventOut] = Field(default_factory=list)


class UiEventIn(BaseModel):
    """A single client-side interaction event submitted by the frontend."""

    event_type: str
    category: Optional[str] = None
    label: Optional[str] = None
    target_id: Optional[str] = None
    path: Optional[str] = None
    to_path: Optional[str] = None
    href: Optional[str] = None
    component: Optional[str] = None
    session_id: Optional[str] = None
    occurred_at: Optional[datetime] = None
    detail: Optional[Dict[str, Any]] = None
    # The id the browser gave the event (a UUID): the event is stored under it, once, also when
    # the browser sends its batch again (routers/ui_events.py).
    event_id: Optional[str] = None


# Max events accepted per /ui-events batch. Oversize batches are rejected with
# 422 rather than silently truncated; the telemetry client chunks keepalive
# flushes to stay within this cap.
UI_EVENT_BATCH_MAX_EVENTS = 100


class UiEventBatchIn(BaseModel):
    events: List[UiEventIn] = Field(
        default_factory=list, max_length=UI_EVENT_BATCH_MAX_EVENTS
    )


class UiEventOut(BaseModel):
    id: str
    created_at: datetime
    occurred_at: Optional[datetime] = None
    user_id: Optional[str] = None
    user_email: Optional[str] = None
    user_role: Optional[str] = None
    event_type: str
    category: Optional[str] = None
    label: Optional[str] = None
    target_id: Optional[str] = None
    path: Optional[str] = None
    to_path: Optional[str] = None
    href: Optional[str] = None
    component: Optional[str] = None
    session_id: Optional[str] = None
    detail: Dict[str, Any] = Field(default_factory=dict)
    remote_ip: Optional[str] = None
    user_agent: Optional[str] = None


class UiEventPageOut(EventLogPageOut):
    items: List[UiEventOut] = Field(default_factory=list)


class UiEventIngestResult(BaseModel):
    accepted: int
