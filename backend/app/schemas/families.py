"""Families, members, relationships, pedigree structure and family statuses."""

from datetime import datetime
import hashlib
import json
from typing import Annotated, Any, Dict, List, Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, computed_field

from .auth import (
    UserRefOut,
)
from .common import (
    ApiDocumentModel,
    ApiId,
)
from .hpo import (
    HpoAnnotationOut,
)
from .qc import (
    SampleSequencingQcEvaluationOut,
)
from .causal_variants import MAX_CAUSAL_VARIANTS, CarrierTest, CausalVariant
from .signed_record_base import PanelVersionOut
from ..services.family_analysis_types import ANALYSIS_KEY_MAX_LENGTH
from ..services.sample_tissue import Tissue

# A member's role in the pedigree, its sex and its affected status: the values the family_members and
# samples CHECK constraints admit.
MemberRole = Literal["proband", "father", "mother", "sibling", "embryo", "fetus", "relative"]
MemberSex = Literal["male", "female", "und"]
ClinicalStatus = Literal["unknown", "unaffected", "affected"]
CarrierStatus = Literal["unknown", "not_carrier", "carrier"]
CarrierType = Literal["obligate", "proven", "reported", "inferred"]
# An indication's inheritance model: the values the family_indications CHECK constraint admits.
InheritanceModel = Literal["AD", "AR", "XLD", "XLR", "mitochondrial"]
# What a family is in CoGA for: the values the families CHECK constraint admits. Only a patient
# family counts in a recurrence (services/family_purpose.py).
FamilyPurpose = Literal["patient", "control", "eqa", "training"]
# The embryos' donor an X-linked recessive indication states to be without its disease: an egg donor
# who is not a carrier, or a sperm donor who is unaffected.
ClearDonor = Literal["egg", "sperm"]
# A member's role in an indication's PGT analysis.
PgtRole = Literal["affected_parent", "index"]


class FamilyMemberOut(BaseModel):
    """Schema for a family member with a human-friendly sample ID."""

    sample_id: str
    role: MemberRole
    affected: bool
    sex: MemberSex = "und"
    # The tissue the sample's DNA was taken from, when one is recorded.
    tissue: Optional[Tissue] = None
    clinical_status: ClinicalStatus = "unknown"
    carrier_status: CarrierStatus = "unknown"
    carrier_type: Optional[CarrierType] = None
    carrier_evidence: Dict[str, Any] = Field(default_factory=dict)
    active: bool = True
    sample_metadata: Dict[str, Any] = Field(default_factory=dict)
    # Sequencing QC of each analysis that recorded the sample's (keyed as the family's package
    # records are), each judged against its analysis's cut-offs. Empty when the sample carries
    # no recorded QC. Evaluated server-side so the workspace, the sample-QC page and a report
    # all read the same verdict rather than each re-deriving it from the raw numbers.
    sequencing_qc: Dict[str, "SampleSequencingQcEvaluationOut"] = Field(default_factory=dict)


class FamilyRelationshipOut(BaseModel):
    """Canonical family graph edge between two members.

    ``relative`` links a member to the family through another member (``sample_id_a``),
    by a degree that is not known: a PGT index known to be on the mother's side, say.
    ``same_individual`` links two samples of one person (the plasma of a conventional NIPT
    with another sample ID than the monogenic NIPT's plasma of the same pregnancy).
    """

    id: ApiId
    relationship_type: Literal["parent_child", "couple", "relative", "same_individual"]
    sample_id_a: str
    sample_id_b: str
    role_a: Optional[str] = None
    role_b: Optional[str] = None
    source: str = "manual"
    metadata: Dict[str, Any] = Field(default_factory=dict)


class FamilyStructureVersionOut(BaseModel):
    version: int = 0
    structure_hash: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)


class FamilyRegionOfInterestOut(BaseModel):
    query: str
    label: str
    source: Literal["gene", "region"]
    assembly_id: Optional[ApiId] = None
    chr: str
    start: int
    end: int


class FamilyIndicationMemberOut(BaseModel):
    """A member's statuses for one indication's disorder, and its role in that indication's PGT
    analysis: the affected parent, or an index."""

    sample_id: str
    clinical_status: ClinicalStatus = "unknown"
    carrier_status: CarrierStatus = "unknown"
    carrier_type: Optional[CarrierType] = None
    # What an import derived the carrier status from.
    carrier_evidence: Dict[str, Any] = Field(default_factory=dict)
    # The test the carrier status rests on.
    carrier_test: Optional[CarrierTest] = None
    pgt_role: Optional[PgtRole] = None


class FamilyIndicationOut(BaseModel):
    """What the family is analysed for (``family_indications``): its label, its region of
    interest (``roi_query`` as given; ``roi`` the locus it resolved to on the family's assembly,
    None while it does not resolve), its inheritance model, the donor it states to be without its
    disease (``ClearDonor``), its causal variants (none: not recorded), and each member's statuses for
    its disorder (a member it does not list is unknown)."""

    position: int
    label: str
    roi_query: Optional[str] = None
    roi: Optional[FamilyRegionOfInterestOut] = None
    inheritance_model: Optional[InheritanceModel] = None
    clear_donor: Optional[ClearDonor] = None
    causal_variants: List[CausalVariant] = Field(default_factory=list)
    # The numbers of those that lie outside ``roi``, which the pages that show the indication warn of.
    causal_variants_outside: List[int] = Field(default_factory=list)
    members: List[FamilyIndicationMemberOut] = Field(default_factory=list)


class FamilyIndicationMemberUpdate(BaseModel):
    """A member's statuses for an indication, as the indication editor saves them."""

    model_config = ConfigDict(extra="forbid")

    sample_id: str = Field(min_length=1)
    clinical_status: ClinicalStatus = "unknown"
    carrier_status: CarrierStatus = "unknown"
    carrier_type: Optional[CarrierType] = None
    carrier_test: Optional[CarrierTest] = None
    pgt_role: Optional[PgtRole] = None


class FamilyIndicationUpdate(BaseModel):
    """An indication as the indication editor saves it: its region of interest is looked up on
    the family's assembly (a gene or a region such as chr7:117480025-117668665)."""

    model_config = ConfigDict(extra="forbid")

    # The position the indication had before this save: an indication the save leaves as it was
    # keeps its region as it was looked up and its members' evidence. None for a new one.
    position: Optional[int] = Field(default=None, ge=1)
    # Blank: the indication is named by its region of interest (``indication_label``).
    label: str = Field(default="", max_length=200)
    roi_query: Optional[str] = Field(default=None, max_length=200)
    inheritance_model: Optional[InheritanceModel] = None
    # For an XLR indication only (``family_indications.takes_clear_donor``).
    clear_donor: Optional[ClearDonor] = None
    causal_variants: List[CausalVariant] = Field(default_factory=list, max_length=MAX_CAUSAL_VARIANTS)
    members: List[FamilyIndicationMemberUpdate] = Field(default_factory=list)


class FamilyIndicationsUpdate(BaseModel):
    """The family's whole list of indications, saved in one transaction (an empty list removes
    them). ``indications_version``: the version of the family's indications the list was made
    from (``FamilyOut.indications_version``); a save made from another is refused, so that it
    never puts back what another save or an import changed since. ``project_id``: the project
    whose assembly the regions are looked up on, when the family is in several.
    ``first_indication_confirmed``: the administrator confirms that indication 1's statuses are
    those of its disorder, which a save that adds an indication to a family with one needs
    (``family_indication_editor``)."""

    model_config = ConfigDict(extra="forbid")

    indications: List[FamilyIndicationUpdate] = Field(default_factory=list)
    indications_version: str = Field(min_length=1, max_length=64)
    project_id: Optional[str] = None
    first_indication_confirmed: bool = False


def indications_version(indications: Sequence[FamilyIndicationOut]) -> str:
    """The version of a family's indications as they are read: the SHA-256 of their JSON."""
    payload = json.dumps([indication.model_dump(mode="json") for indication in indications], sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def case_version(
    purpose: FamilyPurpose, status_key: str | None, assigned_to_id: str | None, reviewed_by_id: str | None
) -> str:
    """The version of a family's case as it is read: the SHA-256 of its purpose, its status key and
    the ids of its assignee and reviewer. A status given another label, or a user another name,
    leaves it as it is."""
    payload = json.dumps([purpose, status_key, assigned_to_id, reviewed_by_id])
    return hashlib.sha256(payload.encode()).hexdigest()


class FamilyStatusRef(BaseModel):
    """Compact status reference embedded in a family record."""

    key: str
    label: str
    color: str


class PackageSourceArchivedOut(BaseModel):
    """A gone package folder a superuser confirmed as deliberately gone (archived): when, by whom
    and why (package_changed_after_import.archive_gone_delivery)."""

    archived_at: str
    archived_by: str
    reason: str


class PackageSourceChangeOut(BaseModel):
    """What changed of the package folder CoGA serves a family's source files from, against the
    delivery the family's data was last imported from whole, as a new family or with overwrite
    (package_changed_after_import.py): ``changed``, its fingerprint now (None for a folder too
    large to fingerprint) and the paths added, removed and changed (in size or modification time),
    each list to 50 paths with its count (None, with ``listed`` false, when the folder holds more
    entries than a listing keeps); or ``gone``, its folder gone or unreadable, so the source files
    (read files, signal tracks, QC report) are no longer available. ``archived``: a gone folder a
    superuser confirmed as deliberately gone, which no longer gates a sign-out. ``detected_at`` is
    when the watcher found it; ``found_at_sign_out``: found by a sign-out's own check of the
    folder, before the watcher (``detected_at`` is then None)."""

    kind: Literal["changed", "gone"]
    fingerprint: Optional[str] = None
    listed: bool = False
    added: List[str] = Field(default_factory=list)
    removed: List[str] = Field(default_factory=list)
    changed: List[str] = Field(default_factory=list)
    added_count: Optional[int] = None
    removed_count: Optional[int] = None
    changed_count: Optional[int] = None
    detected_at: Optional[str] = None
    found_at_sign_out: bool = False
    archived: Optional[PackageSourceArchivedOut] = None


class FamilyPackageSourceChangeOut(PackageSourceChangeOut):
    """The change of a package folder a family's source files are served from, against the
    delivery the data of its analysis (``analysis_type``, the key of the family's package record:
    a family imported for a monogenic and a conventional NIPT has one per NIPT) was last imported
    from whole (its id, its folder's name, and the fingerprint it was imported with), which is
    ``changed_after_import`` or, for a gone folder confirmed as deliberately gone, ``archived``.
    The change ends when the folder is as so imported again, when a delivery of the analysis is
    imported with overwrite, or when the folder's new delivery is refused with a reason; an update
    import keeps it."""

    analysis_type: str
    delivery_id: str
    folder: str
    imported_fingerprint: Optional[str] = None


# The longest request number: a laboratory's order number, not a text.
RequestNumber = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64, pattern=r"^\S+$")]


class AnalysisRequestOut(BaseModel):
    """The laboratory's request one of the family's analyses answers."""

    # The analysis's key; null for a family that holds none.
    analysis: Optional[str]
    request_id: str


class AnalysisRequestUpdate(BaseModel):
    """Set, correct or clear (null) the request number of one of the family's analyses.
    ``replaces`` is the number the change was made from: a save made from another is refused."""

    model_config = ConfigDict(extra="forbid")

    analysis: Optional[str] = Field(max_length=ANALYSIS_KEY_MAX_LENGTH)
    request_id: Optional[RequestNumber]
    replaces: Optional[str] = Field(max_length=64)


class RequestedPanelOut(PanelVersionOut):
    """A gene panel one of the family's analyses is asked to be read on."""

    # The analysis's key; null for a family that holds none.
    analysis: Optional[str]


# The most gene panels one analysis is asked to be read on.
MAX_REQUESTED_PANELS = 20


class RequestedPanelsUpdate(BaseModel):
    """The gene panels one of the family's analyses is asked to be read on, by their IDs: every one it
    keeps or gets. ``replaces`` holds those the change was made from, in any order: a change made from
    others is refused."""

    model_config = ConfigDict(extra="forbid")

    analysis: Optional[str] = Field(max_length=ANALYSIS_KEY_MAX_LENGTH)
    panel_ids: List[ApiId] = Field(max_length=MAX_REQUESTED_PANELS)
    replaces: List[ApiId] = Field(max_length=MAX_REQUESTED_PANELS)


class FamilyOut(ApiDocumentModel):
    """Schema for families returned by the API."""

    family_id: str
    created_at: datetime
    members: List[FamilyMemberOut] = Field(default_factory=list)
    relationships: List[FamilyRelationshipOut] = Field(default_factory=list)
    structure_version: Optional[FamilyStructureVersionOut] = None
    pedigree: Optional[str] = None
    # What the family is analysed for, in order; each with its region of interest.
    indications: List[FamilyIndicationOut] = Field(default_factory=list)
    projects: List[ApiId] = Field(default_factory=list)
    purpose: FamilyPurpose
    # The laboratory's request of each analysis that has one, by the analysis's key.
    requests: List[AnalysisRequestOut]
    # The gene panels requested for its analyses, each analysis's in the order they were set.
    requested_panels: List[RequestedPanelOut] = Field(default_factory=list)
    # The panel its carrier screen reads: the one requested for it, else BeGECS v3 (null: not in CoGA).
    carrier_panel: Optional[PanelVersionOut] = None
    status: Optional[FamilyStatusRef] = None
    assigned_to: Optional[UserRefOut] = None
    reviewed_by: Optional[UserRefOut] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)
    # The caller's own access: True when they may read the family but change nothing: their
    # role is viewer, or they are a reader in each of the family's projects they belong to.
    read_only: bool = False
    # Whether the caller may sign the family's analysis out: they may change the family, and
    # their role is supervisor or higher (TF-06 H15).
    can_sign_out: bool = False
    # Each package folder the family's source files are served from (one per analysis it was
    # imported for) that is no longer as its analysis's data was imported whole (as a new family or
    # with overwrite), or is gone: the family page says so, and a sign-out warns of it; or whose
    # gone folder was confirmed as archived (``archived``), which the page says and a sign-out
    # records (package_changed_after_import.py). Empty: each as imported, or the family was not
    # imported from a delivery.
    package_source_changes: List[FamilyPackageSourceChangeOut] = Field(default_factory=list)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def indications_version(self) -> str:
        """The version of ``indications`` an indication save names (``FamilyIndicationsUpdate``)."""
        return indications_version(self.indications)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def case_version(self) -> str:
        """The version of the case (``purpose``, ``status``, ``assigned_to``, ``reviewed_by``) a
        save of one of them names (``FamilyMetadataUpdate``)."""
        return case_version(
            self.purpose,
            self.status.key if self.status else None,
            self.assigned_to.id if self.assigned_to else None,
            self.reviewed_by.id if self.reviewed_by else None,
        )


# The orders the family catalogue lists families in (``GET /families``): by family ID, by the
# date the family was added, or by its number of samples; family ID breaks every tie.
FamilyCatalogSort = Literal["family_id", "created_at", "samples"]


# Whether an analysis has a signed version, as the catalogue filters on it.
FamilySignoutState = Literal["signed", "unsigned"]


class FamilyCatalogAnalysisOut(BaseModel):
    """One of a family's analyses and its latest signed version. A family that holds no analysis
    has one entry, without a key, for what was signed of the family."""

    # The analysis's key (``family_analysis_types.analysis_key``).
    analysis: Optional[str] = None
    # The laboratory's request it answers.
    request_id: Optional[str]
    signed_version: Optional[int] = None
    signed_at: Optional[datetime] = None


class FamilyCatalogRowOut(BaseModel):
    """A family as the dashboard's catalogue lists it: only what a row shows. Its full record is
    ``GET /families/{family_id}``."""

    family_id: str
    created_at: datetime
    purpose: FamilyPurpose
    status: Optional[FamilyStatusRef] = None
    assigned_to: Optional[UserRefOut] = None
    reviewed_by: Optional[UserRefOut] = None
    # The sample IDs of the family's active members, in sample ID order.
    sample_ids: List[str]
    # The family's projects the caller can see.
    project_ids: List[ApiId]
    # In key order.
    analyses: List[FamilyCatalogAnalysisOut]
    # Its last import did not complete, or is still running.
    import_incomplete: bool


class FamilyCatalogPageOut(BaseModel):
    """One page of the families the caller can see that match the catalogue's search, scope and
    filters, with the totals of every match."""

    total: int
    # The distinct samples of the active members of every matching family.
    sample_total: int
    page: int
    page_size: int
    items: List[FamilyCatalogRowOut]


class FamilyCatalogFiltersOut(BaseModel):
    """What the family catalogue can be narrowed to (``GET /family-catalog/filters``): each purpose,
    status, assignee and reviewer of at least one family the caller can see, and each analysis type
    one of them holds, so every choice lists a family. Statuses in their catalogue order, people
    by name."""

    purposes: List[FamilyPurpose]
    statuses: List[FamilyStatusRef]
    assigned_to: List[UserRefOut]
    reviewed_by: List[UserRefOut]
    analysis_types: List[str]


class FamilyMetadataUpdate(BaseModel):
    """Partial update of a family's case: its purpose, status, assignee and reviewer.

    Only the fields actually present in the request body are applied (tracked
    via ``model_fields_set``); a field sent explicitly as ``null`` clears it, the purpose aside,
    which every family has.
    ``case_version``: the version of the case the change was made from
    (``FamilyOut.case_version``); a save made from another is refused, so that it never
    replaces what another save changed since.
    """

    purpose: Optional[FamilyPurpose] = None
    status_key: Optional[str] = None
    assigned_to: Optional[ApiId] = None
    reviewed_by: Optional[ApiId] = None
    case_version: str = Field(min_length=1, max_length=64)


class FamilyStatusOut(BaseModel):
    """An admin-managed family status value."""

    id: ApiId
    key: str
    label: str
    description: Optional[str] = None
    color: str
    sort_order: int
    is_active: bool


class FamilyStatusCreate(BaseModel):
    label: str = Field(min_length=1)
    description: Optional[str] = None
    color: Optional[str] = None
    sort_order: Optional[int] = Field(default=None, ge=-2_147_483_648, le=2_147_483_647)


class FamilyStatusUpdate(BaseModel):
    label: Optional[str] = None
    description: Optional[str] = None
    color: Optional[str] = None
    sort_order: Optional[int] = Field(default=None, ge=-2_147_483_648, le=2_147_483_647)
    is_active: Optional[bool] = None


class FamilyStructureMemberCreate(BaseModel):
    sample_id: str = Field(min_length=1)
    sex: MemberSex = "und"
    tissue: Optional[Tissue] = None
    role: MemberRole = "relative"
    clinical_status: ClinicalStatus = "unknown"
    carrier_status: Literal["unknown", "not_carrier", "carrier"] = "unknown"
    carrier_type: Optional[Literal["obligate", "proven", "reported", "inferred"]] = None
    carrier_evidence: Dict[str, Any] = Field(default_factory=dict)


class FamilyStructureMemberUpdate(BaseModel):
    sample_id: str = Field(min_length=1)
    # The member's new sample ID, when the edit renames it. The rest of the structure update
    # names the member by its stored ID, `sample_id`.
    new_sample_id: Optional[str] = None
    sex: Optional[MemberSex] = None
    # Given, even as null, the member's tissue is set to it (null: none recorded); left out, kept.
    tissue: Optional[Tissue] = None
    role: Optional[MemberRole] = None
    clinical_status: Optional[ClinicalStatus] = None
    carrier_status: Optional[Literal["unknown", "not_carrier", "carrier"]] = None
    carrier_type: Optional[Literal["obligate", "proven", "reported", "inferred"]] = None
    carrier_evidence: Optional[Dict[str, Any]] = None
    active: Optional[bool] = None


class FamilyStructureParentChildUpdate(BaseModel):
    parent: str = Field(min_length=1)
    child: str = Field(min_length=1)
    parent_role: Literal["father", "mother"]
    metadata: Dict[str, Any] = Field(default_factory=dict)


class FamilyStructureCoupleUpdate(BaseModel):
    partners: List[str] = Field(min_length=2, max_length=2)
    context: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)


class FamilyStructureRelativeUpdate(BaseModel):
    """A member related to the family through another member, by an unknown degree."""

    member: str = Field(min_length=1)
    related_to: str = Field(min_length=1)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class FamilyStructureSameIndividualUpdate(BaseModel):
    """Two samples of one person: two samples of a parent, or the plasmas of a woman's NIPTs, say.
    The pedigree draws them as one person, and Sample QC expects their genotypes identical, but
    never a plasma's: a mixture of the mother's and a fetus's DNA. The plasmas of two pregnancies
    are one person, never one pregnancy."""

    samples: List[str] = Field(min_length=2, max_length=2)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class FamilyStructureRelationshipsUpdate(BaseModel):
    parent_child: List[FamilyStructureParentChildUpdate] = Field(default_factory=list)
    couples: List[FamilyStructureCoupleUpdate] = Field(default_factory=list)
    # None keeps the family's links of unknown degree; a list replaces them.
    relatives: Optional[List[FamilyStructureRelativeUpdate]] = None
    # None keeps the family's same-individual links; a list replaces them.
    same_individual: Optional[List[FamilyStructureSameIndividualUpdate]] = None


class FamilyStructureUpdate(BaseModel):
    expected_structure_version: Optional[int] = None
    change_reason: Optional[str] = None
    clear_existing_genomic_data: bool = False
    add_members: List[FamilyStructureMemberCreate] = Field(default_factory=list)
    members: List[FamilyStructureMemberUpdate] = Field(default_factory=list)
    remove_members: List[str] = Field(default_factory=list)
    relationships: Optional[FamilyStructureRelationshipsUpdate] = None


class _FamilyMutationResultOut(BaseModel):
    family: FamilyOut
    warnings: List[str] = Field(default_factory=list)
    stale_analysis_scopes: List[str] = Field(default_factory=list)
    data_counts: Dict[str, int] = Field(default_factory=dict)
    cleared_data_counts: Dict[str, int] = Field(default_factory=dict)


class FamilyStructureUpdateOut(_FamilyMutationResultOut):
    pass


class FamilyMemberImpactOut(BaseModel):
    sample_id: str
    pedigree_references: Dict[str, int] = Field(default_factory=dict)
    data_counts: Dict[str, int] = Field(default_factory=dict)
    affected_analysis_scopes: List[str] = Field(default_factory=list)
    stale_analysis_scopes: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    destructive: bool = False
    requires_manual_recalculation: bool = False


class FamilyMemberDetailOut(BaseModel):
    member: FamilyMemberOut
    father_id: Optional[str] = None
    mother_id: Optional[str] = None
    hpo_annotations: List["HpoAnnotationOut"] = Field(default_factory=list)
    impact: FamilyMemberImpactOut


class FamilyMemberUpdate(BaseModel):
    sample_id: Optional[str] = None
    sex: Optional[MemberSex] = None
    # Given, even as null, the member's tissue is set to it (null: none recorded); left out, kept.
    tissue: Optional[Tissue] = None
    role: Optional[MemberRole] = None
    # Phenotype and carrier status are independent axes and are stored
    # separately (clinical_status = phenotype, carrier_status = genotype).
    clinical_status: Optional[ClinicalStatus] = None
    carrier_status: Optional[Literal["unknown", "not_carrier", "carrier"]] = None
    carrier_type: Optional[Literal["obligate", "proven", "reported", "inferred"]] = None
    father_id: Optional[str] = None
    mother_id: Optional[str] = None
    expected_structure_version: Optional[int] = None
    change_reason: Optional[str] = None


class FamilyMemberUpdateOut(_FamilyMutationResultOut):
    member: FamilyMemberOut
    father_id: Optional[str] = None
    mother_id: Optional[str] = None
    impact: FamilyMemberImpactOut


class FamilyMemberDeleteOut(_FamilyMutationResultOut):
    impact: FamilyMemberImpactOut
