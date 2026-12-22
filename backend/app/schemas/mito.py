"""Mitochondrial (mtDNA) analysis."""

from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field

from ..services.sample_tissue import Tissue
from .reviews import (
    EarlierClassificationsOut,
    SmallVariantReviewOut,
)
from .variants import ClinvarCogaOut

MitoZygosity = Literal["homoplasmic", "heteroplasmic", "low_level", "reference", "no_call", "unknown"]
# How a variant sits in the proband's maternal line (``mitochondrial_analysis._maternal_transmission``).
MaternalTransmission = Literal[
    "maternal_shared",
    "maternal_not_observed",
    "mother_not_assessed",
    "no_proband",
    "maternal_only",
    "father_only",
    "family_private",
    "no_alt_calls",
    "unknown",
]


class MitoDNACoverageOut(BaseModel):
    mean_depth: Optional[float] = None
    min_depth: Optional[float] = None
    max_depth: Optional[float] = None
    breadth: Optional[float] = None
    source: Optional[str] = None
    regions: int = 0


class MitoDNAQcOut(BaseModel):
    # Shares the QC vocabulary used by sample-integrity QC (`QcStatus`) and the
    # sequencing-QC verdict. `skip` means not assessed — no acceptance limit is
    # configured, or there was nothing to measure — and is deliberately not `pass`.
    status: Literal["pass", "warn", "fail", "skip"] = "skip"
    notes: List[str] = Field(default_factory=list)
    contamination: Optional[float] = None
    mean_depth: Optional[float] = None
    min_mean_depth: Optional[float] = None


class MitoDNASampleOut(BaseModel):
    sample_id: str
    person_id: Optional[str] = None
    maternal_line: bool = False
    role: Optional[str] = None
    affected: Optional[bool] = None
    sex: Optional[str] = None
    # Where the sample's DNA was taken from; None when none is recorded.
    tissue: Optional[Tissue] = None
    haplogroup: Optional[str] = None
    coverage: MitoDNACoverageOut = Field(default_factory=MitoDNACoverageOut)
    qc: MitoDNAQcOut = Field(default_factory=MitoDNAQcOut)


class HeteroplasmyIntervalOut(BaseModel):
    """The Wilson 95 % interval of a call's heteroplasmy at its depth: the sampling of the reads
    alone, not the assay's bias."""

    low: float
    high: float


class MitoDNAVariantSampleCallOut(BaseModel):
    sample: str
    person_id: Optional[str] = None
    maternal_line: bool = False
    role: Optional[str] = None
    affected: Optional[bool] = None
    sex: Optional[str] = None
    genotype: str
    allele_fraction: Optional[float] = None
    # None for a call without its fraction or its depth.
    interval: Optional[HeteroplasmyIntervalOut] = None
    depth: Optional[int] = None
    alt_depth: Optional[int] = None
    zygosity: MitoZygosity = "unknown"
    display: str


class MitoGeneConsequenceOut(BaseModel):
    """One gene's consequence of a variant where mtDNA genes overlap (MT-ATP8/MT-ATP6,
    MT-ND4L/MT-ND4): the annotation names one consequence per gene."""

    gene: str
    consequence: Optional[str] = None
    category: Optional[str] = None


class MitoDNAVariantAnnotationOut(BaseModel):
    region: str
    gene: Optional[str] = None
    consequence: Optional[str] = None
    # Normalised consequence terms (e.g. ``synonymous_variant``) parsed off the
    # underlying small-variant annotation so the UI can filter on consequence.
    consequence_terms: List[str] = Field(default_factory=list)
    # Numeric gnomAD allele frequency (chrM) when annotated; used to filter out
    # common variants. ``None`` when the variant carries no gnomAD frequency.
    gnomad_af: Optional[float] = None
    # The mtDNA population frequencies, homoplasmic and heteroplasmic apart: gnomAD-MT's (with
    # the highest heteroplasmy level it observed) and HelixMTdb's (from a mutserve table).
    # Population frequencies, not the heteroplasmy of the person tested. The mtDNA ACMG
    # criteria read them: BA1 and BS1 the highest homoplasmic one, PM2 both.
    gnomad_mt_af_hom: Optional[float] = None
    gnomad_mt_af_het: Optional[float] = None
    gnomad_mt_max_hl: Optional[float] = None
    helix_af_hom: Optional[float] = None
    helix_af_het: Optional[float] = None
    # Where the variant lies in two overlapping genes: each gene's consequence. Empty
    # elsewhere; ``gene`` and ``consequence`` are then the one gene's.
    gene_consequences: List[MitoGeneConsequenceOut] = Field(default_factory=list)
    category: Optional[str] = None
    clinical_significance: Literal[
        "pathogenic",
        "likely_pathogenic",
        "benign",
        "likely_benign",
        "reported",
        "uncertain",
        "polymorphism",
        "unknown",
    ] = "unknown"
    # The variant's ClinVar in CoGA's release, which ``clinical_significance`` reads with
    # MITOMAP's status beside it (the annotation's ClinVar is not read); None when the family's
    # assembly reads no release.
    clinvar_coga: Optional[ClinvarCogaOut] = None
    # What a mutserve table says of the change beside the frequencies, as information: no
    # criterion reads it. MutPred's score (0 to 1) and the selection score derived from it (0 to
    # 3; Pereira et al. 2011) of an amino-acid change; in how many nuclear copies of mtDNA (NUMT)
    # the change was seen (Dayama et al. 2014), whose reads can pass for a low heteroplasmy; and
    # whether it lies in a stretch of four or more of the same base. None for what the table
    # leaves empty, or without one.
    mutpred_score: Optional[float] = None
    selection_score: Optional[float] = None
    numt_count: Optional[int] = None
    low_complexity: Optional[bool] = None
    disorders: List[str] = Field(default_factory=list)
    polymorphism_notes: List[str] = Field(default_factory=list)
    mitomap_query: str
    mitomap_url: str
    source_keys: List[str] = Field(default_factory=list)


class MitoDNAVariantOut(BaseModel):
    variant_id: str
    position: int
    ref: str
    alt: str
    label: str
    type: str
    rsid: Optional[str] = None
    annotation: MitoDNAVariantAnnotationOut
    calls: Dict[str, MitoDNAVariantSampleCallOut] = Field(default_factory=dict)
    maternal_transmission: MaternalTransmission = "unknown"
    # Whether two samples of one person, of different tissues or without a recorded one, differ
    # in level, and whether a child of the maternal line has a sample above every sample of their
    # mother (mito_heteroplasmy).
    differs_between_tissues: bool = False
    rises_from_mother: bool = False
    # MT variants share the small-variant review store, so the same ACMG
    # classification / tags / notes payload is attached here.
    review: Optional[SmallVariantReviewOut] = None
    # What CoGA's other reviews make of the variant, as VariantOut's.
    earlier_classifications: Optional[EarlierClassificationsOut] = None


class MitoDNAStructuralVariantCallOut(BaseModel):
    sample: str
    role: Optional[str] = None
    genotype: str
    # The caller's fraction of reads carrying the event (Sniffles INFO/VAF): its
    # heteroplasmy level.
    heteroplasmy: Optional[float] = None
    read_support: Optional[int] = None


class MitoDNAStructuralVariantOut(BaseModel):
    variant_id: str
    sv_type: str
    start: int
    end: int
    length: Optional[int] = None
    genes: List[str] = Field(default_factory=list)
    source: Optional[str] = None
    filters: List[str] = Field(default_factory=list)
    calls: Dict[str, MitoDNAStructuralVariantCallOut] = Field(default_factory=dict)


class FamilyMitoDNAAnalysisOut(BaseModel):
    samples: List[MitoDNASampleOut] = Field(default_factory=list)
    variants: List[MitoDNAVariantOut] = Field(default_factory=list)
    # chrM structural variants (large deletions and duplications), with each sample's
    # heteroplasmy.
    structural_variants: List[MitoDNAStructuralVariantOut] = Field(default_factory=list)
    # Presence summary; with ``count_only`` the heavy ``variants``/``samples``
    # payload is skipped and only these two fields are returned.
    variant_count: int = 0
    has_coverage: bool = False
    qc_notes: List[str] = Field(default_factory=list)
    heteroplasmy_threshold: float = 0.02
    homoplasmy_threshold: float = 0.95
    # The analysis whose calls are read (of a family with several analyses, the one named or the
    # one whose package holds the mtDNA calls), whose QC profile judges the samples' mtDNA QC and
    # whose review a review saved from the page is; None for a family read whole whose mtDNA
    # calls no package record lists (mitochondrial_analysis._mtdna_analysis).
    analysis_type: Optional[str] = None
