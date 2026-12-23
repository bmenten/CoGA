"""Small, structural and copy-number variant rows, pages and carriers."""

from datetime import date, datetime
from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, Field, RootModel

from .common import (
    ApiDocumentModel,
    CopyChange,
)
from .genes import GeneAcmgSecondaryFindingOut, GeneDosageSensitivityOut, GeneInheritanceOut
from .hpo import (
    PhenotypeTermRefOut,
)
from .reference import GenePenetranceGeneOut
from .reviews import (
    EarlierClassificationsOut,
    SmallVariantCompoundHetReviewOut,
    SmallVariantReviewOut,
)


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
    small variant."""

    sv_id: str
    sv_type: str
    chr: Optional[str] = None
    start: Optional[int] = None
    end: Optional[int] = None
    # Zygosity of this SV in affected individuals ("het" / "hom" / "mixed"); None when no
    # affected individual carries it, and then it has no phase.
    affected_zygosity: Optional[str] = None
    # It removes a copy of what it spans: a deletion (DEL, any subtype), or a CNV unless the
    # copy numbers stored for its carriers show no copy lost.
    copy_loss: bool = False
    # Phase of the SNV vs this SV: "trans", "cis" or "unknown".
    phase: str = "unknown"
    # "read" (shared phase set) or "segregation" (the family); None when phase is unknown.
    phase_evidence: Optional[str] = None


class SvSecondHitOut(BaseModel):
    """The gene of this small variant is also hit by a structural variant — the cross-type
    "second hit" that can complete a recessive (compound-het) genotype."""

    sv_count: int
    sv_types: List[str] = Field(default_factory=list)
    # Which of the variant's genes the SV actually hits. Not always the variant's primary
    # symbol — a small variant can be annotated to several genes and the SV may sit on any
    # of them.
    gene: Optional[str] = None
    # Span covering the overlapping SVs. A link uses this rather than the gene: SV
    # annotation includes flanking genes while the SV search requires a real overlap with
    # a stored transcript, so a gene-filtered link lands on an empty page for roughly one
    # badge in six.
    chr: Optional[str] = None
    start: Optional[int] = None
    end: Optional[int] = None
    # Zygosity of the overlapping SVs in affected individuals ("het" / "hom" / "mixed").
    affected_zygosity: Optional[str] = None
    # One of the SVs removes a copy (see SvSecondHitSvOut.copy_loss) and can unmask a
    # heterozygous SNV.
    has_deletion: bool = False
    # Phase of the SNV vs the SVs the affected individuals carry, drawn from each one's
    # own phase (svs): "trans" when one is in trans (compound-het candidate), "cis" when
    # every one is in cis (same allele), else "unknown".
    phase: str = "unknown"
    # How the phase was determined: "read" (shared phase set on long-read data) or
    # "segregation" (trio/affected-unaffected); None when phase is unknown.
    phase_evidence: Optional[str] = None
    # A copy loss in trans with a heterozygous SNV, whatever the other SVs' phase —
    # effectively biallelic.
    deletion_unmasked: bool = False
    # Each SV that hits the gene, with its own phase, ordered by position.
    svs: List[SvSecondHitSvOut] = Field(default_factory=list)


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
    # Structural variants only: every overlapped gene symbol + the count, used to
    # drive ClinGen CNV section-3 gene-content scoring.
    gene_symbols: List[str] = Field(default_factory=list)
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
    # transcripts when it is made), which the table, the export, the CNV classification and the
    # report read; the signed record freezes both. None for a small variant, on a track, and on an assembly that
    # holds no transcripts, where no SV can be called intergenic.
    gene_location: Optional[SvGeneLocationOut] = None
    # Structural variants on the family's SV page: the known CNV regions its loss or gain matches
    # (`sv_known_cnv_regions`), the most covered first; empty for an SV that changes no copy.
    # None for a small variant, on a track, and on an assembly without a clinical CNV
    # knowledgebase, where no SV can be said to match no known region.
    known_cnv_regions: Optional[List[KnownCnvRegionOut]] = None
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
    # Structural variants only: how many other families in CoGA carry the SV, served with the
    # family's SV list and its export, not its genome track. None for a small variant.
    sv_recurrence: Optional[SvRecurrenceOut] = None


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


class SmallVariantCompoundHetGeneOut(BaseModel):
    """A gene's compound-het candidates as one result: every variant of its pairs, and each
    pair the search keeps among them. Two variants from the father and three from the
    mother are one gene with five variants and six pairs."""

    group_type: Literal["compound_het"] = "compound_het"
    group_key: str
    gene: Optional[str] = None
    gene_id: Optional[str] = None
    variants: List[VariantOut] = Field(default_factory=list)
    pairs: List[CompoundHetPairOut] = Field(default_factory=list)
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


class HistogramBinOut(BaseModel):
    """One bin of a histogram the backend counted: the bin holds the values from ``low`` up
    to the next bin's ``low``; the last bin is open-ended."""

    low: float
    count: int = 0


class SmallVariantChromosomeCountsOut(BaseModel):
    """A sample's small variants on one chromosome, by genotype."""

    chrom: str
    het_count: int = 0
    hom_alt_count: int = 0


class SmallVariantConsequenceCountOut(BaseModel):
    """How many of a sample's small variants have ``consequence`` as their most severe
    consequence: a Sequence Ontology term in lower case, ``other`` for a term outside VEP's
    order, ``none`` for a variant whose annotation names no term (or that has none)."""

    consequence: str
    count: int = 0


class SmallVariantSampleStatisticsOut(BaseModel):
    """One sample's small variants: each variant once (by its key), whatever callsets hold
    it; the histograms count calls, one per callset that holds the variant."""

    sample_id: str
    non_ref_count: int = 0
    het_count: int = 0
    hom_alt_count: int = 0
    snv_count: int = 0
    insertion_count: int = 0
    deletion_count: int = 0
    # Neither an SNV nor a simple insertion or deletion: an MNV or a complex change.
    other_count: int = 0
    transition_count: int = 0
    transversion_count: int = 0
    # Variants with at least one call that passed its caller's FILTER (PASS, "." or none).
    passing_count: int = 0
    consequences: List[SmallVariantConsequenceCountOut] = Field(default_factory=list)
    chromosomes: List[SmallVariantChromosomeCountsOut] = Field(default_factory=list)
    genotype_quality_histogram: List[HistogramBinOut] = Field(default_factory=list)
    depth_histogram: List[HistogramBinOut] = Field(default_factory=list)
    # Heterozygous calls only: the fraction of reads that carry the ALT allele.
    allele_balance_histogram: List[HistogramBinOut] = Field(default_factory=list)
    # Calls of the histograms above that carry no value for it.
    genotype_quality_missing: int = 0
    depth_missing: int = 0
    allele_balance_missing: int = 0


class MendelianChromosomeOut(BaseModel):
    """One autosome of a child and both its parents, in one callset."""

    chrom: str
    # Sites where all three have a biallelic diploid call and one of them carries the ALT allele.
    sites: int = 0
    # The child is homozygous for the allele the father does not carry (and not so against
    # the mother): the father's allele is missing.
    not_from_father: int = 0
    not_from_mother: int = 0
    # Neither parent can have given the child's genotype: opposite homozygotes of both, or
    # a heterozygous child of parents homozygous for the same allele.
    from_neither: int = 0


class MendelianTrioOut(BaseModel):
    child: str
    father: str
    mother: str
    source: str
    chromosomes: List[MendelianChromosomeOut] = Field(default_factory=list)


class FamilySmallVariantStatisticsOut(BaseModel):
    """The variant summary's small-variant statistics: the family's nuclear small variants
    (chrM is the mtDNA analysis's), from its directly called callsets."""

    # The callsets counted, and the imputed ones the family holds that are left out.
    sources: List[str] = Field(default_factory=list)
    imputed_sources: List[str] = Field(default_factory=list)
    total_variants: int = 0
    snv_count: int = 0
    insertion_count: int = 0
    deletion_count: int = 0
    other_count: int = 0
    samples: List[SmallVariantSampleStatisticsOut] = Field(default_factory=list)
    trios: List[MendelianTrioOut] = Field(default_factory=list)
    # A monogenic NIPT family's plasma and father, the samples its NIPT analysis reads. Their
    # GT is not their genotype: a plasma call is the mother's and the fetus's reads together,
    # and Mutect2 in tumour-only mode (the pair's caller) writes 0/1 whatever the allele
    # fraction, its FILTER a somatic caller's. The NIPT-M tab classes their sites by allele
    # fraction; their het and hom-alt counts here say nothing.
    nipt_samples: List[str] = Field(default_factory=list)


class StructuralVariantSampleCountsOut(BaseModel):
    sample_id: str
    total: int = 0
    by_type: Dict[str, int] = Field(default_factory=dict)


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
    # True when the structural-variant second-hit overlay could not be loaded for this page.
    sv_second_hit_unavailable: bool = False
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


# --- Global Small Variant Explorer (variant-centric, cross-project aggregation) ---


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
    # The most severe class the variant's reviews show, each by the family page's rule
    # (review_class_label), and the classification text of the review that shows it, as
    # stored: its own text, or its compound-het pair's.
    classification: Optional[str] = None
    classification_text: Optional[str] = None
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
    cells: List[ExplorerFrequencyCellOut] = Field(default_factory=list)


class StructuralVariantSummaryCellOut(BaseModel):
    """How many of the family's SVs share a chromosome, type, caller and size bin."""

    chr: str
    type: str
    source: str
    # Index into the summary's size bins (``structural_variant_summary.LENGTH_BIN_UPPER_EDGES``):
    # 0 bp, 1-10, 11-99, 100-999, 1k-9,999, 10k-99,999, 100k-999,999, 1M and longer.
    length_bin: int
    count: int


class StructuralVariantSummaryOut(BaseModel):
    """Every SV of the family's view counted by chromosome, type, caller and size bin, with no
    row cap: ``total`` is the sum of the cells."""

    total: int
    cells: List[StructuralVariantSummaryCellOut] = Field(default_factory=list)


class SharedStructuralVariantCountsOut(RootModel[Dict[str, Dict[str, int]]]):
    """How many of the family's SVs each two members both carry: every member against every
    member, by sample ID, zeros included. A member's count with itself is of the SVs no other
    member carries."""
