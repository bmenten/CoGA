"""Small, structural and copy-number variant rows, pages and carriers."""

from datetime import date, datetime
from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, Field

from .common import (
    ApiDocumentModel,
    CopyChange,
)
from .cnv_dosage import CnvDosageOut
from .genes import GeneAcmgSecondaryFindingOut, GeneDosageSensitivityOut, GeneInheritanceOut, GeneNameNoteOut
from .hpo import (
    PhenotypeTermRefOut,
)
from .reference import GenePenetranceGeneOut
from .reviews import (
    EarlierClassificationsOut,
    SmallVariantCompoundHetReviewOut,
    SmallVariantReviewOut,
)
from .sv_parents import SvParentOut


class ClinvarCogaOut(BaseModel):
    """One ALT's ClinVar in the ClinVar release CoGA loaded (the only ClinVar a small variant has),
    or why it has none:
    ``in_release`` (the release holds the allele: its classification, or only that it is
    classified as part of a combination, ``included_only``), ``not_in_release``, ``no_release``
    (none is loaded for the assembly) or ``not_available`` (ClinVar publishes no VCF for the
    assembly)."""

    alt: str
    status: Literal["in_release", "not_in_release", "no_release", "not_available"]
    # The release read: the one current when the request began, the same for every variant of
    # a page.
    release: Optional[date] = None
    # CLNSIG as published; None without one.
    classification: Optional[str] = None
    review_status: Optional[str] = None
    stars: Optional[int] = None
    conditions: List[str] = Field(default_factory=list)
    # A conflicting record's classifications with their submitters, as ClinVar writes them
    # (CLNSIGCONF: "Pathogenic(3)", "Uncertain_significance(2)"); empty for any other record.
    conflicting: List[str] = Field(default_factory=list)
    variation_id: Optional[int] = None
    included_only: bool = False


class GenotypeOut(BaseModel):
    sample: str
    gt: str
    dp: Optional[int] = None
    ad: Optional[List[int]] = None
    af: Optional[List[float]] = None
    read_support: Optional[int] = None
    qual: Optional[float] = None
    filter: Optional[str] = None
    ps: Optional[int] = None
    # Genotype quality. Already stored and filterable; returned so a reviewer can see
    # the value they are filtering on.
    gq: Optional[int] = None
    # Copy number (FORMAT/CN) from a depth-based CNV caller. GT alone cannot separate
    # a 3-copy from a 6-copy duplication.
    cn: Optional[int] = None
    # A segment call's (QDNAseq, WisecondorX: `segment_calls`) log2 ratio of the segment it was
    # made of, against the reference its caller reads; None for any other call.
    log2_ratio: Optional[float] = None


class SmallVariantTranscriptOut(BaseModel):
    # For a multi-allelic record (ALT ``G,T``), the ALT allele this transcript's annotation is
    # of; None for a record with one ALT, and where the annotation names none.
    alt_allele: Optional[str] = None
    gene: Optional[str] = None
    gene_id: Optional[str] = None
    transcript_id: Optional[str] = None
    transcript_source: Optional[str] = None
    feature_type: Optional[str] = None
    transcript_biotype: Optional[str] = None
    impact: Optional[str] = None
    effect: Optional[str] = None
    hgvsc: Optional[str] = None
    hgvsp: Optional[str] = None
    exon: Optional[str] = None
    intron: Optional[str] = None
    canonical: bool = False
    mane_select: bool = False
    mane_plus_clinical: bool = False
    # The RefSeq transcript VEP's MANE fields pair with this one (MANE Select's, else MANE
    # Plus Clinical's): identical to it, so its c. HGVS reads the same on either. None where
    # the transcript is in no MANE pair.
    mane_refseq_id: Optional[str] = None
    primary: bool = False


class SmallVariantFilterTranscriptOut(BaseModel):
    """The transcript a search's annotation filters held on, when the variant's primary
    transcript does not meet them.

    The annotation filters must all hold on one transcript of a variant, while the
    variant's own fields describe its primary transcript (MANE Select, else canonical,
    else the most severe impact), which need not be that one: a variant kept by SIFT
    *deleterious* on a second transcript showed its primary transcript's *tolerated*. Of
    the transcripts the filters hold on, this is the one picked as the primary is picked,
    with its values of what the card and the CSV show of a transcript.
    """

    gene: Optional[str] = None
    transcript_id: Optional[str] = None
    # For a multi-allelic record, the ALT allele this transcript's annotation is of.
    alt_allele: Optional[str] = None
    impact: Optional[str] = None
    effect: Optional[str] = None
    hgvsc: Optional[str] = None
    hgvsp: Optional[str] = None
    lof: Optional[str] = None
    cadd_phred: Optional[float] = None
    revel: Optional[float] = None
    spliceai_max: Optional[float] = None
    sift: Optional[str] = None
    polyphen: Optional[str] = None


class VariantInternalCohortOut(BaseModel):
    """Occurrence of a variant within the accessible CoGA cohort."""

    samples: int = 0
    het: int = 0
    hom: int = 0
    families: int = 0


class SvRecurrenceOut(BaseModel):
    """How many other families in CoGA carry a structural variant, its breakpoints a little
    apart in each call (``sv_cohort_recurrence``): every family on the assembly in every
    project, the family itself not, and how many of their samples carry it."""

    other_families: int = 0
    other_samples: int = 0


class SvSecondHitSvOut(BaseModel):
    """One structural variant behind the second-hit badge, with its own phase against the
    small variant and, when it does not count as a second hit, why (``sv_second_hit_partners``)."""

    sv_id: str
    sv_type: str
    chr: str
    start: int
    end: int
    # Zygosity of this SV in affected individuals ("het" / "hom" / "mixed"); None when no
    # affected individual carries it, and then it has no phase.
    affected_zygosity: Optional[str] = None
    # It removes a copy of what it spans: a deletion (DEL, any subtype), or a CNV unless the
    # copy numbers stored for its carriers show no copy lost.
    copy_loss: bool
    # Phase of the SNV vs this SV: "trans", "cis" or "unknown".
    phase: str
    # "only_copy" (the SNV lies on the only copy a deletion leaves), "read" (shared phase set) or
    # "segregation" (the family); None when phase is unknown.
    phase_evidence: Optional[str] = None
    # Why it does not count as a second hit, in a few words; None when it does.
    not_counted: Optional[str] = None


class SvSecondHitOut(BaseModel):
    """The gene of this small variant is also hit by a structural variant — the cross-type
    "second hit" that can complete a recessive (compound-het) genotype."""

    # Which of the variant's genes the SVs hit. Not always the variant's primary symbol: a
    # small variant can be annotated to several genes and the SV may sit on any of them.
    gene: str
    # Whether any of the SVs counts as a second hit. The fields below then describe those that
    # do, else every one.
    counted: bool
    sv_count: int
    sv_types: List[str]
    # The span of these SVs, which the badge's link opens.
    chr: str
    start: int
    end: int
    # Zygosity of these SVs in affected individuals ("het" / "hom" / "mixed").
    affected_zygosity: Optional[str] = None
    # One of these SVs removes a copy (see SvSecondHitSvOut.copy_loss).
    has_deletion: bool
    # Phase of the SNV vs the SVs that count, drawn from each one's own phase (svs): "trans"
    # when one is in trans (compound-het candidate), "cis" when every one is in cis (same
    # allele), else "unknown".
    phase: str
    # How the phase was determined (see SvSecondHitSvOut.phase_evidence); None when it is unknown.
    phase_evidence: Optional[str] = None
    # A copy loss that counts in trans with the SNV, whatever the other SVs' phase: the SNV is
    # on the only copy left.
    deletion_unmasked: bool
    # Each SV that overlaps the gene, those that do not count too, ordered by position.
    svs: List[SvSecondHitSvOut]


class SvSecondHitFilterOut(BaseModel):
    """The SVs the small-variant filter "Also hit by an SV" read: how many count as a second hit,
    and how many that damage a gene in an affected person it left out for their quality or
    frequency (``sv_second_hit_partners``)."""

    svs: int
    left_out: int


class RecessiveGeneOut(BaseModel):
    """A gene known for recessive disease alone, with the curations that say so ("GenCC Definitive")
    and those that describe a dominant disease too, with limited evidence ("GenCC Limited")."""

    gene: str
    recessive: List[str]
    limited_dominant: List[str]


class OneOfTwoAllelesOut(BaseModel):
    """One copy of a small variant in genes known for recessive disease alone
    (``one_of_two_alleles``), and what the search says of a second hit."""

    genes: List[RecessiveGeneOut]
    # Whether the search looked for a compound-het pair with a second small variant: it did not, it
    # found none, or it stopped at its limit of candidates and can have missed one.
    second_small_variant: Literal["not_sought", "none_found", "search_cut_short"]
    # The family's SVs could not be read: no ``VariantOut.sv_second_hit`` then says nothing.
    svs_not_read: bool


class SvGeneOverlapBase(BaseModel):
    """One gene a structural variant overlaps, read on one of its transcripts
    (``sv_gene_location``)."""

    gene: str
    # The transcript the overlap is read on, of the gene's transcripts the SV overlaps: its
    # MANE Select, else its Ensembl canonical one, else the one with the most exons, else the
    # longest.
    transcript_id: str
    mane_select: bool
    # How many exons the transcript has.
    exon_count: int
    # The exons the SV overlaps, numbered along the transcript (exon 1 is its 5' exon),
    # ascending; empty when it overlaps none.
    exons: List[int] = Field(default_factory=list)
    # When it overlaps no exon: the introns it lies in, intron n between exon n and n + 1.
    introns: List[int] = Field(default_factory=list)
    # The SV spans the whole transcript, its first exon to its last: a gain then adds a copy of
    # the whole gene. Never for a breakend, read at its breakpoints.
    whole_transcript: bool
    # How many ends of the SV lie inside the transcript, where they break it: none where it spans the
    # transcript whole, one where it cuts it, two where it starts and ends inside it. An insertion
    # has one, its position; a breakend has each of its breakpoints that lies in it.
    ends_inside: int
    # The SV covers the transcript's first base, its 5' end: with one end inside, the side it is cut
    # from. The exons alone do not say it, as an SV over all of them can end in the first or the last.
    covers_five_prime_end: bool

    @property
    def within_transcript(self) -> bool:
        """Whether the SV starts and ends inside the transcript: a gain then breaks the copy it lies
        on, which one with an end outside leaves whole."""
        return self.ends_inside == 2


class SvSecondHitPartnerBase(BaseModel):
    """A variant of the family that hits the other copy of an SV's gene, or may
    (``sv_second_hit_pairs``)."""

    variant_id: str
    chr: str
    start: int
    end: int
    # As the pairs of a compound-het gene (`CompoundHetSvPairOut`): "only_copy" says that one of the
    # two lies inside the other, a deletion, and is on the only copy it leaves. Two on one copy (cis)
    # are no second hit, and never appear here.
    phase: Literal["trans", "unknown"]
    phase_evidence: Optional[Literal["only_copy", "read", "segregation"]]


class SvSmallVariantPartnerOut(SvSecondHitPartnerBase):
    """A small variant that passes the cut-offs of the *Compound het* preset."""

    # Of the transcript its card names.
    hgvsc: Optional[str]
    hgvsp: Optional[str]


class SvStructuralPartnerOut(SvSecondHitPartnerBase):
    """Another SV that counts as a second hit (``sv_second_hit_partners``)."""

    source: Optional[str]
    sv_type: str
    copy_change: Optional[CopyChange]
    overlap: SvGeneOverlapBase


class SvSecondHitGeneOut(BaseModel):
    """A gene an SV hits on one copy, with the variants that hit the other, or may: one or more, those
    in trans first."""

    gene: str
    small_variants: List[SvSmallVariantPartnerOut]
    structural_variants: List[SvStructuralPartnerOut]


# The ClinGen dosage curation the SV gene ranking reads for a gene, and how it reads the gene's
# diseases (``sv_gene_ranking``).
SvRankedDosage = Literal["haploinsufficiency", "triplosensitivity"]
SvDiseaseReading = Literal["dominant", "any", "none"]


class SvGeneOverlapOut(SvGeneOverlapBase):
    """One gene a structural variant overlaps, as the SV page serves it, with what ranks it among
    the SV's genes (``sv_gene_ranking``): its ClinGen dosage curation, its diseases, gnomAD's pLI
    and its place on the ACMG SF list, from the gene reference as the variant cards read it. A
    gene the reference does not hold has none of these: no dosage, inheritance or disease, no
    pLI, and the list ``not_consulted``."""

    dosage: Optional[GeneDosageSensitivityOut]
    # The ClinGen curation the ranking reads for it: triplosensitivity for a gene an SV that adds
    # a copy spans whole, haploinsufficiency for any other (a loss, a gain's breakpoint in it, an
    # SV that changes no copy).
    ranked_dosage: SvRankedDosage
    # Its score on that curation as the ranking counts it: 3, 2 or 1; None for no score, and for
    # 0, 30 and 40.
    ranked_dosage_score: Optional[int]
    inheritance: List[GeneInheritanceOut]
    # The diseases its causal Monarch links and its OMIM entries name, each once; a Monarch link
    # that is an association only is not one.
    diseases: List[str]
    # How the ranking reads them: a curated dominant mode of inheritance (AD, XLD), any disease
    # (a curated mode or a named disease), or none.
    disease: SvDiseaseReading
    pli: Optional[float]
    acmg_secondary_finding: GeneAcmgSecondaryFindingOut


# Where a structural variant lies against the genes of its assembly: over exons of one of them
# (``exonic``), only in introns (``intronic``), or outside every gene (``intergenic``).
SvGeneLocationKind = Literal["exonic", "intronic", "intergenic"]


class SvGeneLocationOut(BaseModel):
    """Where a structural variant lies against the genes of its assembly (``SvGeneLocationKind``)."""

    location: SvGeneLocationKind
    # The genes it overlaps, ranked for reading (``sv_gene_ranking``); empty when intergenic.
    genes: List[SvGeneOverlapOut] = Field(default_factory=list)


class KnownCnvRegionOut(BaseModel):
    """A known CNV region of the clinical CNV knowledgebase that an SV's loss or gain matches
    (``sv_known_cnv_regions``): one of ClinGen's recurrent CNV regions, or a region it scores 3
    for the change, with the fraction of it the SV covers."""

    id: str
    label: str
    chr: str
    start: int
    end: int
    cytoband: Optional[str] = None
    recurrent: bool
    hi_score: Optional[int] = None
    ts_score: Optional[int] = None
    # The fraction of the region the SV covers, above 0 and at most 1 (the whole region).
    covered: float


class VariantPriorityOut(BaseModel):
    combined_score: float
    variant_score: float
    pathogenicity_score: float
    frequency_score: float
    segregation_weight: float
    phenotype_score: Optional[float] = None
    segregation_modes: List[str] = Field(default_factory=list)
    # The variant's gene is on the current list of genes known for incomplete penetrance
    # (`incomplete_penetrance_gene`), or CoGA's ClinVar release classifies it with low penetrance
    # (`clinvar_low_penetrance`): either way dominant with incomplete penetrance weighs as
    # dominant (`segregation_weight`).
    incomplete_penetrance_gene: bool = False
    clinvar_low_penetrance: bool = False
    phenotype_gene: Optional[str] = None
    phenotype_matches: List[PhenotypeTermRefOut] = Field(default_factory=list)
    rank: Optional[int] = None


class VariantOut(ApiDocumentModel):
    chr: str
    start: int
    end: int
    # None for a translocation (BND, TRA), which has no length.
    length: Optional[int] = None
    type: str
    source: Optional[str] = None
    qual: Optional[float] = None
    read_support: Optional[int] = None
    filter: Optional[str] = None
    remote_chr: Optional[str] = None
    remote_start: Optional[int] = None
    ref: Optional[str] = None
    alt: Optional[str] = None
    ps: Optional[int] = None
    gene: Optional[str] = None
    gene_id: Optional[str] = None
    # Structural variants only: every gene its annotation names, which can include non-coding
    # genes and the genes beside it.
    gene_symbols: List[str] = Field(default_factory=list)
    # Structural variants on the family's SV page: how many protein-coding genes it hits an exon of,
    # by the assembly's stored transcripts (`sv_gene_location.exon_hit_gene_count`): what the CNV
    # (ClinGen) classification suggests its gene count from. None for a small variant, on a track,
    # and where it is not known, which suggests no gene content either: on an assembly or a
    # chromosome without transcripts, and for a breakend whose mate its call does not name.
    gene_count: Optional[int] = None
    transcript_id: Optional[str] = None
    # Small variants: for a multi-allelic record (ALT ``G,T``), the ALT allele the transcript
    # fields (consequence, HGVS, scores) are of; None for a record with one ALT.
    alt_allele: Optional[str] = None
    feature_type: Optional[str] = None
    transcript_biotype: Optional[str] = None
    impact: Optional[str] = None
    effect: Optional[str] = None
    # A small variant's ClinVar: the classification, review status (as words), stars (0–4),
    # conditions, conflicting classifications (``ClinvarCogaOut.conflicting``) and VariationID
    # of its shown ALT in the ClinVar release CoGA loaded
    # (``clinvar_coga.attach_clinvar_coga``); None (empty) where the release does not hold that
    # allele. The ClinVar in the callset's annotation is neither shown nor used. A structural
    # variant's are its annotation's.
    clinvar: Optional[str] = None
    clinvar_review_status: Optional[str] = None
    clinvar_stars: Optional[int] = None
    clinvar_conditions: List[str] = Field(default_factory=list)
    clinvar_conflicting: List[str] = Field(default_factory=list)
    clinvar_variation_id: Optional[str] = None
    # Small variants: each ALT's ClinVar in CoGA's release, served by
    # ``clinvar_coga.attach_clinvar_coga`` with the fields above, on the family page, its track
    # and export, the Variant Explorer and the monogenic NIPT page and export; empty for a
    # structural variant.
    clinvar_coga: List[ClinvarCogaOut] = Field(default_factory=list)
    rsid: Optional[str] = None
    hgvsc: Optional[str] = None
    hgvsp: Optional[str] = None
    # A small variant's genomic HGVS as VEP wrote it (its HGVSg field), of the ALT the
    # primary transcript's annotation is of. None where the annotation has no HGVSg.
    hgvsg: Optional[str] = None
    canonical: bool = False
    mane_select: bool = False
    mane_plus_clinical: bool = False
    # Small variants: the RefSeq transcript VEP's MANE fields pair with the primary
    # transcript (MANE Select's, else MANE Plus Clinical's), identical to it; the card's
    # ClinVar link searches by it. None where the primary transcript is in no MANE pair.
    mane_refseq_id: Optional[str] = None
    exon: Optional[str] = None
    intron: Optional[str] = None
    lof: Optional[str] = None
    lof_filter: Optional[str] = None
    lof_flags: Optional[str] = None
    # VEP's NMD plugin: ``NMD_escaping_variant`` for a variant predicted to escape
    # nonsense-mediated decay.
    nmd: Optional[str] = None
    gnomad_af: Optional[float] = None
    # Small variants: the gnomAD datasets whose allele frequency the header of the variant's
    # callset declares (``exomes``, ``genomes``, ``joint``, ``unspecified``), empty where it
    # declares none. Without a gnomAD allele frequency, a variant whose callset was annotated
    # with gnomAD's genomes or joint set is absent from gnomAD, which PM2 reads.
    gnomad_annotated: List[str] = Field(default_factory=list)
    # Small variants: the gnomAD allele-frequency fields that list several different values, of
    # which none is read, each with its text (``gnomAD genomes 0.2&0.00001``): gnomAD holds the
    # position, so PM2 is offered for review, never applied.
    gnomad_af_unread: List[str] = Field(default_factory=list)
    gnomad_hom_count: Optional[int] = None
    gene_pli: Optional[float] = None
    gene_missense_z: Optional[float] = None
    # Small variants: the gene's entry on the current list of genes known for incomplete
    # penetrance (gene_penetrance_lists), with the HPO diseases and PanelApp panels that name it;
    # None for a gene the list does not name, or before the first list: never a sign of full
    # penetrance.
    gene_incomplete_penetrance: Optional[GenePenetranceGeneOut] = None
    population_frequencies: Dict[str, float] = Field(default_factory=dict)
    cadd_raw: Optional[float] = None
    cadd_phred: Optional[float] = None
    revel: Optional[float] = None
    sift: Optional[str] = None
    polyphen: Optional[str] = None
    spliceai_ds_ag: Optional[float] = None
    spliceai_ds_al: Optional[float] = None
    spliceai_ds_dg: Optional[float] = None
    spliceai_ds_dl: Optional[float] = None
    spliceai_max: Optional[float] = None
    # Where SpliceAI places each delta score's change, in bases from the variant.
    spliceai_dp_ag: Optional[int] = None
    spliceai_dp_al: Optional[int] = None
    spliceai_dp_dg: Optional[int] = None
    spliceai_dp_dl: Optional[int] = None
    alpha_missense_pathogenicity: Optional[float] = None
    alpha_missense_class: Optional[str] = None
    # Resolved from the assembly's cytoband track at display time, not carried by the
    # VCF; only the page's variants are looked up.
    cytoband: Optional[str] = None
    annotation_extra: Dict[str, Any] = Field(default_factory=dict)
    transcripts: List[SmallVariantTranscriptOut] = Field(default_factory=list)
    # Small variants: the transcript the search's annotation filters held on, when the
    # primary transcript the fields above describe does not meet them. None
    # without annotation filters and whenever the primary transcript meets them. The
    # fields above, and everything that reads them (the ranking, the ACMG suggestions,
    # the report), stay on the primary transcript.
    filter_transcript: Optional[SmallVariantFilterTranscriptOut] = None
    # Small variants: the search's splice rescue alone kept it (``keep_spliceai``): none of its
    # transcripts meets the consequence and in-silico filters otherwise.
    kept_by_spliceai: bool = False
    genotypes: List[GenotypeOut] = Field(default_factory=list)
    # Small variants: on chrX or chrY outside the pseudo-autosomal regions of the family's
    # assembly, where a male carries one copy. False elsewhere, and on an
    # assembly whose PARs are not known.
    hemizygous_in_males: bool = False
    # Structural variants: whether the SV removes a copy of what it spans ("loss"), adds one
    # ("gain") or neither (None), by the rule of the SV ranking and the SNV + SV second hit
    # (`sv_copy_change.copy_change`): a DEL or DUP of any subtype by its type, a CNV by the
    # copy numbers of the carriers in `genotypes`, a male's single copy of chrX and chrY
    # outside the PARs counted. A track asks for one sample, so its rows read that sample's
    # call. The genome, chromosome and Circos views draw an SV by it. None for a
    # small variant.
    copy_change: Optional[CopyChange] = None
    # Structural variants on the family's SV page and in its export that change the copy number:
    # the ISCN code its card names it by (`sv_iscn.structural_variant_iscn`), with the copies its
    # carriers have where their calls say it alike. None for an SV that changes no copy, one whose
    # bands are not known, a small variant, and on a track.
    iscn: Optional[str] = None
    # Structural variants on the family's SV page and in its export: where the SV lies against
    # the assembly's stored transcripts (`sv_gene_location`), its genes ranked for reading
    # (`sv_gene_ranking`); the first heads its card. `gene` and `gene_symbols` stay its
    # annotation's (a segment call's, which no caller annotates, are read from the stored
    # transcripts when it is made), which the table, the export and the report read; the signed
    # record freezes both. None for a small variant, on a track, and on an assembly that holds no
    # transcripts, where no SV can be called intergenic.
    gene_location: Optional[SvGeneLocationOut] = None
    # Structural variants on the family's SV page: the known CNV regions its loss or gain matches
    # (`sv_known_cnv_regions`), the most covered first; empty for an SV that changes no copy.
    # None for a small variant, on a track, and on an assembly without a clinical CNV
    # knowledgebase, where no SV can be said to match no known region.
    known_cnv_regions: Optional[List[KnownCnvRegionOut]] = None
    # Structural variants on the family's SV page: what ClinGen's dosage curation says of its loss or
    # gain (`cnv_dosage`), which its CNV (ClinGen) classification suggests section 2 from. None for a
    # small variant, on a track, and for an SV that changes no copy.
    cnv_dosage: Optional[CnvDosageOut] = None
    # Structural variants: too common for the search's rarity filters, and kept as a known CNV
    # (``keep_known_cnvs``).
    kept_as_known_cnv: bool = False
    review: Optional[SmallVariantReviewOut] = None
    # What CoGA's other reviews make of the variant; None when no other review the reader may
    # open classifies it, and on a track.
    earlier_classifications: Optional[EarlierClassificationsOut] = None
    internal_cohort: Optional[VariantInternalCohortOut] = None
    priority: Optional[VariantPriorityOut] = None
    sv_second_hit: Optional[SvSecondHitOut] = None
    # Small variants on the family's list and in its export; None for any other variant.
    one_of_two_alleles: Optional[OneOfTwoAllelesOut] = None
    # Structural variants only: how many other families in CoGA carry the SV, served with the
    # family's SV list and its export, not its genome track. None for a small variant.
    sv_recurrence: Optional[SvRecurrenceOut] = None
    # Structural variants of a caller whose own calls in the parents are read, the mother first
    # (`structural_variant_inheritance.structural_parents`). Empty for any other SV, one no child
    # with a parent in the family carries, a small variant, and on a track.
    sv_parents: List[SvParentOut] = Field(default_factory=list)
    # Structural variants on the family's SV page and in its export: the genes it hits on one copy in
    # which another variant hits the other, or may, by the gene's symbol. None for a small variant, on a
    # track, and where they could not be read (``VariantPage.sv_second_hit_unavailable``).
    second_hit_genes: Optional[List[SvSecondHitGeneOut]] = None


class CompoundHetPairOut(BaseModel):
    """Two variants of a compound-het gene that can be the recessive cause together."""

    pair_key: str
    # The pair's two variants, in genomic order.
    variant_ids: List[str] = Field(default_factory=list)
    # Phase derived from the calls, not the curator's judgement (which is
    # `review.phase_status`). "trans" means the two alts were placed on opposite
    # haplotypes: by the reads (one phase set) or by the parents' genotypes (one hit
    # traced to each parent); `phase_evidence` says which. "unknown" means neither
    # resolved them. Cis pairs are excluded from the results, so they never appear here.
    phase: Literal["trans", "unknown"]
    phase_evidence: Optional[Literal["read", "segregation"]] = None
    # The pair's review, when one of its two variants holds it.
    review: Optional[SmallVariantCompoundHetReviewOut] = None


class CompoundHetSvPairOut(BaseModel):
    """A small variant of a compound-het gene and the SV that lists it."""

    variant_id: str
    # As for two small variants (`CompoundHetPairOut`); "only_copy" says that the small variant
    # lies inside the deletion and is on the only copy it leaves.
    phase: Literal["trans", "unknown"]
    phase_evidence: Optional[Literal["only_copy", "read", "segregation"]] = None


class CompoundHetSvOut(BaseModel):
    """An SV that counts as a second hit in a compound-het gene (``sv_second_hit_partners``), with the
    gene's small variants that can be the recessive cause together with it."""

    sv_id: str
    source: Optional[str]
    sv_type: str
    chr: str
    start: int
    end: int
    # The copy the affected people lost or gained; None for another change.
    copy_change: Optional[CopyChange]
    overlap: SvGeneOverlapBase
    # The highest population frequency its annotation gives; None without one.
    population_af: Optional[float]
    # How many other families in CoGA have the same SV; None for one too common in the population,
    # which counts as a known syndrome's or by its class, and whose families are not read.
    other_families: Optional[int]
    # The parent sample it traces to in every affected individual, as `inherited_from` of its gene.
    inherited_from: Optional[str]
    pairs: List[CompoundHetSvPairOut]


class SmallVariantCompoundHetGeneOut(BaseModel):
    """A gene's compound-het candidates as one result: every small variant of its pairs, each
    pair the search keeps among them, and the SVs that pair with one of them. Two variants from the
    father and three from the mother are one gene with five variants and six pairs."""

    group_type: Literal["compound_het"] = "compound_het"
    group_key: str
    gene: Optional[str] = None
    gene_id: Optional[str] = None
    variants: List[VariantOut] = Field(default_factory=list)
    pairs: List[CompoundHetPairOut] = Field(default_factory=list)
    # In the order of their place.
    svs: List[CompoundHetSvOut] = Field(default_factory=list)
    # Per variant id, the parent sample it traces to in every affected individual, as the
    # pairs' phase traces each hit; a variant not listed is not traced (no parents, a
    # parent without a confident call, or affected individuals who disagree).
    inherited_from: Dict[str, str] = Field(default_factory=dict)


class CarrierPartnerOut(BaseModel):
    """One partner of the couple an expanded carrier screen reads, in one gene."""

    # The partner's samples the reading reads: one, or each sample of a partner sampled twice.
    samples: List[str] = Field(default_factory=list)
    # The gene's listed variants this partner carries (a call with the allele in any of
    # ``samples``), in the order the gene lists them.
    variant_ids: List[str] = Field(default_factory=list)


class SmallVariantCarrierGeneOut(BaseModel):
    """A gene of an expanded carrier screen (REQ-CARR-002), with every variant the screen
    keeps in it: as many as the couple carries there, one or more."""

    group_type: Literal["carrier_gene"] = "carrier_gene"
    group_key: str
    gene: Optional[str] = None
    gene_id: Optional[str] = None
    variants: List[VariantOut] = Field(default_factory=list)
    # The couple, in the order the screen found it (the couple link, else the mother and the
    # father, else the family's two people), each with the variants it carries in the gene.
    partners: List[CarrierPartnerOut] = Field(default_factory=list)
    # Both partners carry a variant in the gene: a child can inherit one from each.
    both_partners_carry: bool
    # A variant of the gene lies on chrX outside the pseudo-autosomal regions, where either
    # partner's variant alone is a finding.
    x_linked: bool


# A grouped result of a small-variant search, told apart by its ``group_type``.
SmallVariantResultGroupOut = Annotated[
    Union[SmallVariantCompoundHetGeneOut, SmallVariantCarrierGeneOut],
    Field(discriminator="group_type"),
]


class SmallVariantSampleSummaryOut(BaseModel):
    sample_id: str
    non_ref_count: int = 0
    het_count: int = 0
    hom_alt_count: int = 0


class SmallVariantSummaryOut(BaseModel):
    total_variants: int = 0
    snv_count: int = 0
    indel_count: int = 0
    sample_counts: List[SmallVariantSampleSummaryOut] = Field(default_factory=list)


class MemberWithoutCallsOut(BaseModel):
    """A member of the analysis a family's small-variant list reads whose sample holds no call
    in the callsets the list reads (``family_members_without_calls``): a proband-only long-read
    callset whose package lists the parents. An inheritance filter reads a call it does not find
    as no ALT allele."""

    sample_id: str
    role: Optional[str] = None
    # How an inheritance filter reads the member: "unaffected" (its missing calls pass the
    # filter's "no ALT call" rules as reference, so the filter cannot leave out a variant the
    # member carries), "affected" (the filter needs the member's ALT call, so it keeps no
    # variant), or None (the filter does not read a member of unknown status, and reads a
    # person another of whose samples holds calls through that sample).
    inheritance_reading: Optional[Literal["affected", "unaffected"]] = None


class VariantPage(BaseModel):
    # The results, as the list pages them: a compound-het or carrier-screen gene is one.
    total: int
    total_is_estimated: bool = False
    # What a family small-variant search keeps, however its results group them: the variants,
    # and the genes they are in, each variant counted toward its card's gene (``_gene_count``).
    # Lower bounds, as ``total`` is, when ``total_is_estimated``. None where the response does
    # not count them: a track's page, a presence check, another list.
    variant_total: Optional[int] = None
    gene_total: Optional[int] = None
    unfiltered_total: Optional[int] = None
    unfiltered_total_is_estimated: bool = False
    count_limit: Optional[int] = None
    # True when a prioritized request had more candidates than the ranking window, so
    # the ranking is incomplete and the user should narrow their filters.
    ranking_truncated: bool = False
    # True when the rows came from a capped candidate read (compound-het / recessive
    # pairing, expanded carrier screening, a Python-filtered SV search): a match beyond
    # the candidate window is absent from this result, however few rows it holds. A CSV
    # export over such a page is reported truncated.
    candidates_capped: bool = False
    # How many candidates the capped read or ranking window held, when ranking_truncated
    # or candidates_capped is set (None otherwise), so the UI can say where the search
    # stopped. The compound-het / recessive / carrier window grows with the page asked for.
    candidate_limit: Optional[int] = None
    # Provenance of a prioritized ranking: whether it was served from the cache and when
    # the ranking was computed (so the UI can show a "from cache · N min ago" indicator).
    ranking_cached: bool = False
    ranking_computed_at: Optional[datetime] = None
    # The score a prioritized page is ordered and its variants ranked by (the request's
    # ``rank_by``): the combined score, or the variant score alone. None for a page that is
    # not ranked.
    ranked_by: Optional[Literal["combined_score", "variant_score"]] = None
    variants: List[VariantOut] = Field(default_factory=list)
    # The grouped results: compound-het genes, or an expanded carrier screen's genes.
    variant_groups: List[SmallVariantResultGroupOut] = Field(default_factory=list)
    # True when the family's structural variants could not be read: the page has no second-hit badge
    # and lacks the pairs of a small variant and an SV. On the SV page, when the second hits of its SVs
    # could not be read: no SV names one, and a ranking weighs none.
    sv_second_hit_unavailable: bool = False
    # What the filter "Also hit by an SV" read; None for a search without it.
    sv_second_hit_filter: Optional[SvSecondHitFilterOut] = None
    # True when the SV search asks to keep the known CNVs its rarity filters leave out, on an
    # assembly whose known CNV regions CoGA does not hold: none was kept.
    known_cnvs_unavailable: bool = False
    summary: Optional[Dict[str, Dict[str, int]]] = None
    small_variant_summary: Optional[SmallVariantSummaryOut] = None
    # The family small-variant list's members without calls in the callsets it reads, of the
    # analysis it reads (``family_members_without_calls``); empty when every member holds calls.
    # None where the response did not read them: a track's page, a presence check, another list.
    members_without_calls: Optional[List[MemberWithoutCallsOut]] = None
    # The ClinVar release CoGA loaded that the page's small variants' ClinVar is from (None: the
    # assembly has none, so no variant has a ClinVar classification).
    clinvar_coga_release: Optional[date] = None
    # What the search read the typed gene names as, where that is not the gene as typed
    # (``services/gene_names.py``): a page without a result says so as well.
    gene_name_notes: List[GeneNameNoteOut] = Field(default_factory=list)


class SmallVariantUploadResult(BaseModel):
    """What a family small-variant VCF upload stored."""

    inserted: int
    # Records skipped because their POS or sample columns could not be read.
    skipped_malformed: int
    # Records dropped because every FILTER value was in ``excluded_filters``.
    skipped_filtered: int
    excluded_filters: List[str] = Field(default_factory=list)
    haplotypes_inserted: int
    # The callset the rows are stored under: a direct callset named by its caller, glimpse2 or
    # mito (``auto`` resolves to the caller the VCF header names, or glimpse2).
    source_format: str
    annotation_rows: int
    annotation_source: Optional[str] = None
    annotation_version: str
    # The tool and database versions the VCF header names, {module: {version, detail}}, as
    # merged into the family's annotation manifest.
    annotation_provenance: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
    insert_batch_size: int


class StructuralVariantUploadResult(BaseModel):
    """What a sample's structural-variant upload stored."""

    # The records read for the sample: each a new SV (``created``) or a call added to an SV
    # stored with the same id (``merged``).
    processed: int
    created: int
    merged: int
    # Deletions, duplications, inversions and CNVs left out for stating neither END nor
    # SVLEN.
    skipped_without_extent: int
    # The caller the calls are stored under (``auto`` resolves to one of them).
    source_format: Literal["manual", "sniffles", "spectre"]
    # The tool and database versions the VCF header names, {module: {version, detail}}, as
    # merged into the family's annotation manifest; none for a TSV.
    annotation_provenance: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
