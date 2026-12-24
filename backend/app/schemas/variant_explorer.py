"""The Variant Explorer's models: a small variant, gene or transcript with its carriers across every
project the user can access."""

from datetime import date, datetime
from typing import List, Optional

from pydantic import BaseModel, Field

from .genes import GeneNameNoteOut
from .variants import ClinvarCogaOut


class VariantExplorerAssemblyOut(BaseModel):
    """An assembly available to the user in the Global Small Variant Explorer."""

    assembly_id: str
    assembly_name: str
    version: Optional[str] = None
    species_name: Optional[str] = None
    project_count: int = 0


class GlobalVariantRowOut(BaseModel):
    """One unique variant aggregated across every project the user can access.

    ``key`` is the ClickHouse UInt64 variant key serialised as a string to avoid
    JavaScript precision loss on the frontend.
    """

    key: str
    variant_id: str
    chr: str
    pos: int
    ref: Optional[str] = None
    alt: Optional[str] = None
    rsid: Optional[str] = None
    type: str = "SNV"
    gene: Optional[str] = None
    gene_symbols: List[str] = Field(default_factory=list)
    impact: Optional[str] = None
    consequence: Optional[str] = None
    effects: List[str] = Field(default_factory=list)
    hgvsc: Optional[str] = None
    hgvsp: Optional[str] = None
    # The classifications of the variant's ALTs in CoGA's ClinVar release
    # (``GlobalVariantPageOut.clinvar_coga_release``), and each ALT's value; the annotation's
    # ClinVar is not shown.
    clinvar: Optional[str] = None
    clinvar_coga: List[ClinvarCogaOut] = Field(default_factory=list)
    # The most severe class the variant's reviews show, of those the class filter asks for where
    # one is set, each by the family page's rule (review_class_label), and the classification
    # text of the review that shows it, as stored: its own text, or its compound-het pair's.
    classification: Optional[str] = None
    classification_text: Optional[str] = None
    # Under a class filter, the most severe class another review of the variant shows, where it
    # is more severe than ``classification``.
    more_severe_classification: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    total_samples: int = 0
    het_samples: int = 0
    hom_samples: int = 0
    total_families: int = 0
    last_seen: Optional[datetime] = None


class GlobalVariantPageOut(BaseModel):
    total: int
    total_is_estimated: bool = False
    page_size: int = 50
    # Opaque keyset cursor for the NEXT page; null when this is the last page.
    next_cursor: Optional[str] = None
    assembly_id: Optional[str] = None
    assembly_name: Optional[str] = None
    # Families of the scope whose variants the explorer's carrier summary does not hold as
    # they are now (being written, or changed moments ago): left out, or counted as before.
    pending_families: int = 0
    # CoGA's ClinVar release the page read: the same for every row, and for its filters.
    clinvar_coga_release: Optional[date] = None
    # What the gene filter read the typed names as (``services/gene_names.py``), as VariantPage.
    gene_name_notes: List[GeneNameNoteOut] = Field(default_factory=list)
    variants: List[GlobalVariantRowOut] = Field(default_factory=list)


class VariantCarrierSampleOut(BaseModel):
    sample_id: str
    individual_name: Optional[str] = None
    role: Optional[str] = None
    genotype: str
    zygosity: str
    family_id: str
    family_uuid: str
    project_id: Optional[str] = None
    project_name: Optional[str] = None
    phenotype_summary: Optional[str] = None


class VariantCarrierFamilyGroupOut(BaseModel):
    family_id: str
    family_uuid: str
    project_id: Optional[str] = None
    project_name: Optional[str] = None
    carrier_count: int = 0
    samples: List[VariantCarrierSampleOut] = Field(default_factory=list)


class VariantCarriersOut(BaseModel):
    key: str
    variant_id: Optional[str] = None
    total_families: int = 0
    total_samples: int = 0
    het_samples: int = 0
    hom_samples: int = 0
    truncated: bool = False
    families: List[VariantCarrierFamilyGroupOut] = Field(default_factory=list)


class ExplorerGeneRowOut(BaseModel):
    """One gene of the Variant Explorer's gene view: the kept variants its annotation names,
    by their most severe impact on it, and their carriers summed over those variants (a
    sample with two variants in the gene counts twice)."""

    gene: str
    variants: int = 0
    high: int = 0
    moderate: int = 0
    low: int = 0
    modifier: int = 0
    carriers: int = 0
    het: int = 0
    hom: int = 0


class ExplorerGenePageOut(BaseModel):
    total: int
    assembly_id: Optional[str] = None
    assembly_name: Optional[str] = None
    pending_families: int = 0
    sort: str = "variants"
    order: str = "desc"
    offset: int = 0
    gene_name_notes: List[GeneNameNoteOut] = Field(default_factory=list)
    genes: List[ExplorerGeneRowOut] = Field(default_factory=list)


class ExplorerTranscriptRowOut(BaseModel):
    """One transcript of the Variant Explorer's transcript view: the kept variants its
    annotation names, by their most severe consequence class on it, and their carriers
    summed over those variants."""

    transcript_id: str
    gene: Optional[str] = None
    mane: bool = False
    canonical: bool = False
    variants: int = 0
    lof: int = 0
    missense: int = 0
    splice: int = 0
    synonymous: int = 0
    other: int = 0
    carriers: int = 0


class ExplorerTranscriptPageOut(BaseModel):
    total: int
    assembly_id: Optional[str] = None
    assembly_name: Optional[str] = None
    pending_families: int = 0
    # Which transcripts are listed: all, mane (Select or Plus Clinical) or canonical.
    transcripts: str = "all"
    sort: str = "variants"
    order: str = "desc"
    offset: int = 0
    gene_name_notes: List[GeneNameNoteOut] = Field(default_factory=list)
    rows: List[ExplorerTranscriptRowOut] = Field(default_factory=list)


class ExplorerFrequencyCellOut(BaseModel):
    """The kept variants with a number of carriers in one class (``carrier_min`` to
    ``carrier_max`` samples, no maximum for the last) and a gnomAD frequency in one class."""

    carrier_class: str
    carrier_min: int
    carrier_max: Optional[int] = None
    gnomad_af_class: str
    variants: int = 0


class ExplorerFrequencyOut(BaseModel):
    assembly_id: Optional[str] = None
    assembly_name: Optional[str] = None
    pending_families: int = 0
    carrier_classes: List[str] = Field(default_factory=list)
    gnomad_af_classes: List[str] = Field(default_factory=list)
    gene_name_notes: List[GeneNameNoteOut] = Field(default_factory=list)
    cells: List[ExplorerFrequencyCellOut] = Field(default_factory=list)
