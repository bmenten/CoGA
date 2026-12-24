"""Genes, Monarch associations, gene panels, clinical CNVs and DGV."""

from datetime import datetime
from typing import Annotated, Any, Dict, List, Literal, Optional

from pydantic import BaseModel, EmailStr, Field, StringConstraints

from .common import (
    ApiDocumentModel,
    ApiId,
    GeneLocation,
)
from .hpo import (
    PhenotypeTermRefOut,
)


class GeneExonOut(BaseModel):
    start: int
    end: int
    name: str


class GeneOut(ApiDocumentModel):
    gene_id: str
    hgnc_symbol: str
    chr: str
    start: int
    end: int
    exons: List[GeneExonOut] = Field(default_factory=list)
    strand: int


class GeneNameNoteOut(BaseModel):
    """One sentence on what a typed gene name was read as (``services/gene_names.py``), as every
    page, export and message shows it."""

    text: str
    # The name was not read as a gene, or left none out: shown as a warning, not as a remark.
    warning: bool


class GeneSearchResultOut(BaseModel):
    symbol: str
    gene_id: str
    chr: str
    start: int
    end: int
    transcript_count: int
    assembly_count: int = 1
    # The name the query found the gene by, where it is not its present symbol, and which kind of
    # name it is; both None for a gene found by its symbol.
    matched_name: Optional[str] = None
    matched_kind: Optional[Literal["former", "alias"]] = None


class GeneTranscriptOut(BaseModel):
    transcript_id: str
    start: int
    end: int
    exon_count: int
    strand: int
    biotype: Optional[str] = None
    source: Optional[str] = None
    # Clinical-relevance flags, taken from the annotation's own tags.
    mane_select: bool = False
    mane_plus_clinical: bool = False
    ensembl_canonical: bool = False
    # CCDS membership: the consensus coding sequence agreed between Ensembl, NCBI, UCSC
    # and the reference projects. A per-transcript quality signal, so it belongs on the
    # transcript rather than on the gene, where only one arbitrary id could be shown.
    ccds_id: Optional[str] = None
    # Matching RefSeq transcript accessions (NM_/NR_/XM_/XR_). Protein accessions are
    # left out: this is a transcript table, and NP_ ids would not be selectable there.
    refseq_accessions: List[str] = Field(default_factory=list)


class GenePanelMembershipOut(BaseModel):
    panel_id: str
    name: str
    gene_count: int


class GeneAssemblyLocationOut(BaseModel):
    assembly_id: str
    assembly_name: str
    assembly_version: Optional[str] = None
    chr: str
    start: int
    end: int
    transcript_count: int
    is_primary: bool = False
    is_family_context: bool = False


class GeneHomologOut(BaseModel):
    """A model-organism ortholog, as dbNSFP names it (a mouse and a zebrafish gene symbol)."""

    species_name: str
    common_name: Optional[str] = None
    symbol: Optional[str] = None
    homology_type: Optional[str] = None


class GeneInfoSourceStatusOut(BaseModel):
    # "not_consulted" means the source was never queried for this gene, which is not a
    # statement about its coverage. The gene cache records it, so the profile serves it.
    status: Literal["success", "missing", "not_consulted", "error"]
    fetched_at: datetime
    source_url: Optional[str] = None
    message: Optional[str] = None
    # Which issue of the source answered — dbNSFP's version, HGNC's newest modification
    # date, ClinGen's file date. Without this the page can show that a source answered
    # but not what it answered from.
    release: Optional[str] = None
    release_detail: Dict[str, Any] = Field(default_factory=dict)
    payload: Dict[str, Any] = Field(default_factory=dict)


class GeneExternalLinkOut(BaseModel):
    label: str
    href: str


class GeneMonarchAssociationOut(BaseModel):
    mondo_id: str
    disease_label: Optional[str] = None
    predicate: str
    predicates: List[str] = Field(default_factory=list)
    sources: List[str] = Field(default_factory=list)
    causal: bool = False
    monarch_url: Optional[str] = None
    phenotype_count: int = 0
    matched_phenotypes: List[PhenotypeTermRefOut] = Field(default_factory=list)


class GeneDiseaseMonarchOut(BaseModel):
    """A Monarch gene–disease link as a variant card lists it: causal or merely associated."""

    mondo_id: str
    disease_label: str
    causal: bool = False
    sources: List[str] = Field(default_factory=list)
    monarch_url: str


class GeneDiseaseOmimOut(BaseModel):
    """An OMIM disease of the gene, from the gene reference (dbNSFP, ClinVar)."""

    label: str
    omim_id: Optional[str] = None
    href: Optional[str] = None


InheritanceMode = Literal["AD", "AR", "SD", "XLD", "XLR", "XL", "MT", "YL"]


class GeneInheritanceOut(BaseModel):
    """A mode of inheritance the gene's curated disease relationships name, as a variant card
    shows it.

    ``mode`` is AD, AR, SD (semidominant), XLD, XLR, XL (X-linked, dominant or recessive not
    stated), MT (mitochondrial) or YL. ``evidence`` names each curation that states it, as
    "<source> <classification>" ("GenCC Definitive", "ClinGen Strong"), strongest first. Only a
    relationship classified Definitive, Strong, Moderate or Supportive counts.
    """

    mode: InheritanceMode
    label: str
    evidence: List[str]


class GeneDosageSensitivityOut(BaseModel):
    """ClinGen's dosage sensitivity curation of the gene, as a variant card shows it and the ACMG
    dialog reads it for PVS1.

    A score is ClinGen's: 3 sufficient evidence, 2 emerging evidence, 1 little evidence, 0 no
    evidence, 30 gene associated with an autosomal recessive phenotype, 40 dosage sensitivity
    unlikely; None where the curation states none. The texts are the curation's own words.
    ``gene_url`` is ClinGen's page of the gene; ``report_url`` its page of the dosage curation,
    where the curation names one. ``source`` says where CoGA read it: ClinGen's own file, or
    dbNSFP's copy of the haploinsufficiency score.
    """

    source: Literal["clingen", "dbnsfp"]
    haploinsufficiency_score: Optional[int] = None
    haploinsufficiency: Optional[str] = None
    triplosensitivity_score: Optional[int] = None
    triplosensitivity: Optional[str] = None
    gene_url: str
    report_url: Optional[str] = None


class GeneAcmgSecondaryFindingOut(BaseModel):
    """The gene's place on the ACMG secondary-findings (SF) list, as a variant card shows it.

    ``status`` is how the gene reference read the list for the gene: ``listed``; ``not_listed``
    (the list was read and leaves the gene out); ``unread`` (the list could not be read);
    ``not_consulted`` (no gene reference sync read it for the gene). The other fields are the
    list's entry for a listed gene, None otherwise.
    """

    status: Literal["listed", "not_listed", "unread", "not_consulted"]
    version: Optional[str] = None
    phenotype: Optional[str] = None
    category: Optional[str] = None
    inheritance: Optional[str] = None
    variants_to_report: Optional[str] = None
    source_url: Optional[str] = None


class GeneSourceReleaseOut(BaseModel):
    """The release of a gene-reference source: the label the source states (None: it states none)
    and the SHA-256 of the file that was read."""

    release: Optional[str]
    checksum: Optional[str]


class GeneDiseaseLinksOut(BaseModel):
    """The diseases one gene is linked to, for the variant cards of a result page.

    ``symbol`` is the symbol as asked. Monarch's links come causal first, then by name, as on
    the gene profile; OMIM's in the order the gene reference holds them. ``inheritance``,
    ``dosage`` and ``acmg_secondary_finding`` come from the same gene reference as OMIM's
    diseases. ``limited_dominant`` names the curations that describe a dominant disease with limited
    evidence ("GenCC Limited"), which gives no mode. ``dosage_release`` is the release of ClinGen's
    own dosage file the gene was looked up in, None where no sync read it for the gene: a missing
    ``dosage`` then says nothing.
    """

    symbol: str
    monarch: List[GeneDiseaseMonarchOut]
    omim: List[GeneDiseaseOmimOut]
    inheritance: List[GeneInheritanceOut]
    limited_dominant: List[str] = Field(default_factory=list)
    dosage: Optional[GeneDosageSensitivityOut]
    dosage_release: Optional[GeneSourceReleaseOut]
    acmg_secondary_finding: GeneAcmgSecondaryFindingOut


class GeneProfileOut(BaseModel):
    assembly_id: str
    assembly_name: str
    assembly_version: Optional[str] = None
    # Which annotation the loci and transcripts came from, e.g. "gencode v50 (Ensembl
    # 116)" or "ucsc ncbiRefSeq". Recorded per assembly at import, not per gene, so it
    # is read from the import record rather than the gene row.
    gene_annotation_source: Optional[str] = None
    gene_annotation_imported_at: Optional[datetime] = None
    species_name: str
    symbol: str
    # What the name asked for is, where that is not simply the gene's present symbol.
    name_note: Optional[GeneNameNoteOut] = None
    gene_id: str
    display_name: Optional[str] = None
    summary: Optional[str] = None
    chr: str
    start: int
    end: int
    strand: int
    biotype: Optional[str] = None
    transcript_count: int
    transcripts: List[GeneTranscriptOut] = Field(default_factory=list)
    aliases: List[str] = Field(default_factory=list)
    previous_symbols: List[str] = Field(default_factory=list)
    ensembl_gene_id: Optional[str] = None
    ncbi_gene_id: Optional[str] = None
    hgnc_id: Optional[str] = None
    omim_gene_id: Optional[str] = None
    gene_type: Optional[str] = None
    location: Optional[str] = None
    assembly_locations: List[GeneAssemblyLocationOut] = Field(default_factory=list)
    homologs: List[GeneHomologOut] = Field(default_factory=list)
    panels: List[GenePanelMembershipOut] = Field(default_factory=list)
    source_status: Dict[str, GeneInfoSourceStatusOut] = Field(default_factory=dict)
    external_links: List[GeneExternalLinkOut] = Field(default_factory=list)
    monarch_associations: List[GeneMonarchAssociationOut] = Field(default_factory=list)
    # None where the gene reference holds no dosage curation of the gene.
    dosage: Optional[GeneDosageSensitivityOut]
    extra: Dict[str, Any] = Field(default_factory=dict)
    updated_at: Optional[datetime] = None


class MonarchRefreshSummaryOut(BaseModel):
    release_version: Optional[str] = None
    # A new Monarch release re-versions the generated Mendeliome panel; a failure there
    # is reported here, not only in a log line.
    mendeliome_regenerated: bool = True
    mendeliome_error: Optional[str] = None
    files_loaded: int = 0
    gene_disease_pairs: int = 0
    genes: int = 0
    diseases: int = 0
    causal_pairs: int = 0
    disease_phenotype_pairs: int = 0
    phenotype_diseases: int = 0
    phenotypes: int = 0
    excluded_phenotype_pairs: int = 0
    completed_at: datetime
    duration_seconds: float = 0.0


class MonarchStatusOut(BaseModel):
    release_version: Optional[str] = None
    gene_disease_pairs: int = 0
    genes: int = 0
    diseases: int = 0
    causal_pairs: int = 0
    disease_phenotype_pairs: int = 0
    phenotype_diseases: int = 0
    phenotypes: int = 0
    last_updated_at: Optional[datetime] = None


class MonarchSearchGeneOut(BaseModel):
    gene_symbol: str
    hgnc_id: str
    predicate: Optional[str] = None
    causal: bool = False


class MonarchSearchPhenotypeOut(BaseModel):
    hpo_id: str
    phenotype_label: Optional[str] = None
    matched: bool = False


class MonarchSearchDiseaseOut(BaseModel):
    mondo_id: str
    disease_label: Optional[str] = None
    match_type: Literal["disease", "phenotype", "both"]
    gene_count: int = 0
    genes: List[MonarchSearchGeneOut] = Field(default_factory=list)
    phenotype_count: int = 0
    matched_phenotype_count: int = 0
    phenotypes: List[MonarchSearchPhenotypeOut] = Field(default_factory=list)


class MonarchGeneOverviewItemOut(BaseModel):
    gene_symbol: str
    hgnc_id: str
    causal: bool = False
    disease_count: int = 0


class MonarchGeneOverviewOut(BaseModel):
    total: int = 0
    genes: List[MonarchGeneOverviewItemOut] = Field(default_factory=list)


class MonarchSearchOut(BaseModel):
    query: str = ""
    total: int = 0
    diseases: List[MonarchSearchDiseaseOut] = Field(default_factory=list)
    gene_overview: MonarchGeneOverviewOut = Field(default_factory=MonarchGeneOverviewOut)


class GeneBulkRefreshOut(BaseModel):
    human_assemblies: int
    gene_symbols: int
    updated_records: int
    completed_at: datetime


class GeneInfoRefreshJobOut(ApiDocumentModel):
    scope: Literal["symbol", "all_human"]
    symbol: Optional[str] = None
    status: Literal["queued", "running", "completed", "failed"]
    active_slot: Optional[str] = None
    worker_id: Optional[str] = None
    requested_by: str
    requested_at: datetime
    started_at: Optional[datetime] = None
    heartbeat_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    total_symbols: int = 0
    completed_symbols: int = 0
    updated_records: int = 0
    human_assemblies: int = 0
    current_symbol: Optional[str] = None
    error: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)


class GeneInfoSourceSummaryOut(BaseModel):
    source: str
    latest_fetched_at: Optional[datetime] = None
    success_count: int = 0
    missing_count: int = 0
    # Genes this source was never queried for, kept apart from the genes it was queried
    # for and had nothing on — otherwise a skipped source is indistinguishable from an
    # empty one and reads as poor coverage.
    not_consulted_count: int = 0
    error_count: int = 0
    record_count: int = 0
    # Release behind the most recent fetch, and how many distinct releases the cache
    # still holds — more than one means a partial refresh left a mixed cache.
    release: Optional[str] = None
    release_count: int = 0


class GeneNamesReleaseOut(BaseModel):
    """HGNC's names of every human gene, as the last whole sync that could read them stored them."""

    genes: int
    # The release the file states (its newest change), and the SHA-256 of the file.
    release_version: Optional[str] = None
    source_sha256: str
    loaded_at: datetime


class GeneReferenceAdminStatusOut(BaseModel):
    active_job: Optional[GeneInfoRefreshJobOut] = None
    recent_jobs: List[GeneInfoRefreshJobOut] = Field(default_factory=list)
    source_summaries: List[GeneInfoSourceSummaryOut] = Field(default_factory=list)
    total_cached_records: int = 0
    human_gene_symbols: int = 0
    human_assemblies: int = 0
    last_completed_at: Optional[datetime] = None
    # None while no sync could read HGNC's file: no former name or alias is recognised.
    gene_names: Optional[GeneNamesReleaseOut] = None


class ClinicalCnvKbJobOut(ApiDocumentModel):
    assembly_id: str
    assembly_name: str
    status: Literal["queued", "running", "completed", "failed"]
    skip_clinvar: bool = False
    requested_by: Optional[str] = None
    requested_at: datetime
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    inserted: int = 0
    error: Optional[str] = None


class ClinicalCnvKbStatusOut(BaseModel):
    active_job: Optional[ClinicalCnvKbJobOut] = None
    recent_jobs: List[ClinicalCnvKbJobOut] = Field(default_factory=list)
    available: bool = True
    detail: Optional[str] = None


class ClinicalCnvKbRebuildRequest(BaseModel):
    assembly: str = Field(min_length=1)
    skip_clinvar: bool = False


class ClinicalCnvOut(ApiDocumentModel):
    chr: str
    start: int
    end: int
    type: Optional[str] = None
    label: str
    details_html: Optional[str] = None
    assembly: Optional[str] = None
    omim_id: Optional[str] = None
    omim_title: Optional[str] = None
    decipher_id: Optional[str] = None
    description: Optional[str] = None
    cytoband: Optional[str] = None
    source_id: Optional[str] = None
    orpha_id: Optional[str] = None
    orpha_name: Optional[str] = None
    # Pathogenic ClinVar CNVs overlapping the region by >= 30 % reciprocally, per side, and
    # their VariationIDs, from the knowledgebase build. None: not recorded (built
    # without ClinVar, or loaded from a file without them), not zero.
    clinvar_pathogenic_loss_count: Optional[int] = None
    clinvar_pathogenic_gain_count: Optional[int] = None
    clinvar_pathogenic_accessions: Optional[List[str]] = None


class DgvVariantOut(BaseModel):
    chr: str
    start: int
    end: int
    accession: Optional[str] = None
    variant_type: Optional[str] = None
    variant_subtype: Optional[str] = None
    variant_class: str = "other"
    frequency: Optional[float] = None
    observed_gains: Optional[int] = None
    observed_losses: Optional[int] = None
    source: Optional[str] = None


class DgvDensityBin(BaseModel):
    start: int
    end: int
    gain: int = 0
    loss: int = 0
    mixed: int = 0
    other: int = 0


class DgvTrackOut(BaseModel):
    """DGV is too dense to draw every variant at chromosome scale. The server
    decides per request: `lines` (individual variants, when the in-view count is
    small) or `density` (per-bin gain/loss/mixed counts, when it is large)."""

    total: int
    mode: Literal["lines", "density"]
    bin_size: int = 0
    variants: List[DgvVariantOut] = Field(default_factory=list)
    bins: List[DgvDensityBin] = Field(default_factory=list)


class GenePanelBase(ApiDocumentModel):
    """What a panel is, apart from its content: the list and the detail both carry it."""

    name: str
    version: int = 1
    gene_count: int = 0
    created_by: ApiId
    created_by_email: Optional[EmailStr] = None
    created_at: datetime
    description: Optional[str] = None
    source: str = "local"
    external_id: Optional[str] = None
    # The part of the external panel this panel holds: for a PanelApp panel, the confidence
    # levels it was imported with, lowest first ("3", "2,3", "1,2,3"). Each choice of levels
    # of one PanelApp panel is a panel of its own.
    external_selection: Optional[str] = None
    external_version: Optional[str] = None
    external_url: Optional[str] = None
    source_updated_at: Optional[datetime] = None
    source_metadata: Dict[str, Any] = Field(default_factory=dict)


class GenePanelRegionSpan(BaseModel):
    """The bases a panel's regions cover in one assembly (regions are stored per assembly)."""

    assembly: str
    bases: int


class GenePanelSummaryOut(GenePanelBase):
    """A panel as a list shows it: counts and spans, no genes or regions (``GET /panels/{id}``)."""

    region_count: int = 0
    # One entry per assembly the regions are in, in the display order of the assemblies.
    region_spans: List[GenePanelRegionSpan] = Field(default_factory=list)


class GenePanelOut(GenePanelBase):
    # Each gene as the panel names it: an HGNC symbol or an Ensembl gene ID.
    genes: List[str] = Field(default_factory=list)
    # The HGNC symbol of each Ensembl gene ID in ``genes`` that has one, by the ID: the gene
    # reference's symbol for it, or the source panel's for an ID no loaded assembly knows.
    gene_symbols: Dict[str, str] = Field(default_factory=dict)
    regions: List[GeneLocation] = Field(default_factory=list)


class GenePanelsByGeneRequest(BaseModel):
    # HGNC symbols, as a gene track names its genes.
    genes: List[str] = Field(default_factory=list, max_length=20000)


class GenePanelsByGeneOut(BaseModel):
    # The names of the panels each asked gene is in, by the gene as asked; a gene in no panel
    # is left out.
    panels_by_gene: Dict[str, List[str]] = Field(default_factory=dict)


# The number or the version of a quality-handbook document: one line of text.
DocumentReference = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64, pattern=r"^[^\x00-\x1f\x7f]+$")
]


class GenePanelCreate(BaseModel):
    name: str = Field(min_length=1)
    # HGNC symbols or Ensembl gene IDs (``ensembl_gene_ids``), in any mix.
    genes: List[str] = Field(default_factory=list)
    description: Optional[str] = None
    # The document of the quality handbook that lays the panel down, and its version.
    external_id: Optional[DocumentReference] = None
    external_version: Optional[DocumentReference] = None


class GenePanelUpdate(BaseModel):
    """Edit a manually-curated panel's genes (the full desired set) → a new version."""

    # HGNC symbols or Ensembl gene IDs, as ``GenePanelCreate.genes``.
    genes: List[str] = Field(default_factory=list)
    description: Optional[str] = None
    # As ``GenePanelCreate``'s; one that is left out stays as it is, null removes it.
    external_id: Optional[DocumentReference] = None
    external_version: Optional[DocumentReference] = None
    # The version the edit was made on. When given, the edit is refused (409) if the panel
    # has a newer version: the genes sent replace the panel's whole list, so saving them
    # over a newer version would undo its changes unseen.
    expected_version: Optional[int] = Field(default=None, ge=1)


class GeneSymbolCheckRequest(BaseModel):
    genes: List[str] = Field(default_factory=list, max_length=20000)


class GeneNameChoiceOut(BaseModel):
    """A name several genes have: what it is of each (``meaning``) and their present symbols."""

    name: str
    meaning: str
    symbols: List[str]


class GeneSymbolCheckOut(BaseModel):
    """The names a loaded assembly knows as a gene, by its symbol or its Ensembl gene ID, and
    those none does: a panel gets no coordinates for those, so a filter on it finds no variant
    in them. Each gene once, as the panel would keep it (an Ensembl gene ID in capitals and
    without its version, a former or other name as the gene's present symbol, any other name
    trimmed), in the order given."""

    found: List[str] = Field(default_factory=list)
    missing: List[str] = Field(default_factory=list)
    # The HGNC symbol the gene reference gives each Ensembl gene ID in ``found``, by the ID.
    symbols: Dict[str, str] = Field(default_factory=dict)
    # The present symbol the panel keeps for each former or other name of one gene, by the name.
    saved_as: Dict[str, str]
    # The names several genes have, which a panel cannot be saved with.
    to_choose: List[GeneNameChoiceOut]
    # What the page says of the names, in the sentences of ``gene_names``.
    name_notes: List[GeneNameNoteOut]


class GenePanelCreateResponse(BaseModel):
    panel: GenePanelOut
    message: str
    missing_genes: List[str] = Field(default_factory=list)


class GenePanelVersionSummary(BaseModel):
    version: int
    name: str
    source: Optional[str] = None
    external_version: Optional[str] = None
    gene_count: int = 0
    created_by_email: Optional[str] = None
    created_at: datetime


class GenePanelVersionDetail(GenePanelVersionSummary):
    description: Optional[str] = None
    genes: List[str] = Field(default_factory=list)
    # As ``GenePanelOut.gene_symbols``, for this version.
    gene_symbols: Dict[str, str] = Field(default_factory=dict)
    regions: List[GeneLocation] = Field(default_factory=list)
    source_metadata: Dict[str, Any] = Field(default_factory=dict)


class GenePanelVersionListOut(BaseModel):
    panel_id: str
    current_version: int
    versions: List[GenePanelVersionSummary] = Field(default_factory=list)


class MendeliomeRegenerateResponse(BaseModel):
    panel: GenePanelOut
    message: str
    changed: bool
    version: int
    monarch_release: Optional[str] = None
    gene_count: int = 0
    missing_genes: List[str] = Field(default_factory=list)


class PanelAppPanelSummaryOut(BaseModel):
    panelapp_id: int
    name: str
    disease_group: Optional[str] = None
    disease_sub_group: Optional[str] = None
    status: Optional[str] = None
    version: Optional[str] = None
    version_created: Optional[str] = None
    relevant_disorders: List[str] = Field(default_factory=list)
    gene_count: int = 0
    str_count: int = 0
    region_count: int = 0
    types: List[str] = Field(default_factory=list)
    url: str


class PanelAppPanelSearchResponse(BaseModel):
    results: List[PanelAppPanelSummaryOut] = Field(default_factory=list)
    count: int = 0


class PanelAppConfidenceCounts(BaseModel):
    """How many of a PanelApp panel's entities of one kind (genes, STRs or regions) hold each
    confidence level: green (3), amber (2), red (1), and none of these (``unrated``: level 0,
    which PanelApp gives an entity without a rating or one an expert review removed)."""

    total: int = 0
    green: int = 0
    amber: int = 0
    red: int = 0
    unrated: int = 0


class PanelAppPanelCountsOut(BaseModel):
    panelapp_id: int
    version: Optional[str] = None
    genes: PanelAppConfidenceCounts = Field(default_factory=PanelAppConfidenceCounts)
    strs: PanelAppConfidenceCounts = Field(default_factory=PanelAppConfidenceCounts)
    regions: PanelAppConfidenceCounts = Field(default_factory=PanelAppConfidenceCounts)


def _green_only() -> List[Literal["1", "2", "3"]]:
    return ["3"]


class PanelAppImportRequest(BaseModel):
    panelapp_id: int = Field(ge=1, le=2_147_483_647)
    version: Optional[str] = Field(default=None, max_length=32, pattern=r"^[0-9]+(\.[0-9]+)*$")
    confidence_levels: List[Literal["1", "2", "3"]] = Field(default_factory=_green_only)
    include_regions: bool = True
    include_strs: bool = True
    assembly: Literal["GRCh38", "GRCh37"] = "GRCh38"
    name: Optional[str] = None


class PanelAppImportResponse(BaseModel):
    panel: GenePanelOut
    message: str
    missing_genes: List[str] = Field(default_factory=list)
    imported_gene_count: int = 0
    imported_region_count: int = 0
