"""Haplotypes, phased markers, BED and signal tracks, repeat expansions and Paraphase."""

from datetime import datetime
from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, Field

from .families import (
    FamilyMemberOut,
)
from .reviews import FindingReviewOut
from .sv_parents import ParentRole

AlignmentFormat = Literal["bam", "cram"]


class AlignmentManifestEntryOut(BaseModel):
    sample_id: str
    # The analysis whose import recorded the alignment (its package record's key); None for one
    # found in the family's folders. A sample sequenced short-read and then long-read has one
    # entry of each.
    analysis_type: Optional[str] = None
    format: AlignmentFormat
    url: str
    index_url: str


class HaplotypeSegment(BaseModel):
    chr: Optional[str] = None
    start: int
    end: int
    hap1: str
    hap2: str
    ps: Optional[int] = None
    # Pedigree-aware colour class for each lane: "paternal"/"maternal" (coloured
    # by the hap value's shade), "untransmitted"/"unknown" (grey). Absent where the
    # lineage was not worked out (the view degrades to the stored blocks) — the
    # frontend then falls back to the role-based colourer.
    hap1_lineage: Optional[str] = None
    hap2_lineage: Optional[str] = None
    # A male carries one copy of this block: chrX or chrY outside the pseudo-autosomal
    # regions of the family's assembly. False on an autosome, on a block that reaches into a
    # PAR, and on an assembly whose PARs are not known: a male then has two copies.
    hemizygous_in_males: bool = False


class HaplotypeSample(BaseModel):
    sample: str
    # Paternal for the father of the family's children (a PGT family's embryos), maternal for their
    # mother, each sample of theirs: the lanes name that parent's homologs after the side. None for
    # everyone else: a grandparent's role is father or mother too.
    parent_side: Optional[Literal["paternal", "maternal"]]
    # Whether a parent-child link names it as the father or as the mother of a member, whatever its own
    # role: it tells the sex of a parent whose sex is not recorded. None where no link does.
    parent_role: Optional[Literal["father", "mother"]]
    # Every sample of its recorded parents.
    parents: list[str]
    # Whether the pedigree says this member can have no homolog of that father: that mother, and
    # who is joined to her but through her children with him.
    mothers_family: bool
    # The side of the parent of those children this member is not recorded as a relative of, though it
    # may be one: a parent of its own the record leaves open may be that one, or of that one's family.
    open_sides: list[Literal["paternal", "maternal"]]
    # Of their father and mother: that the record relates the two, and on which chromosomes a homolog
    # may have come down to both. None where it does not, and for everyone else.
    parents_related: Optional[Literal["any", "autosomes"]]
    # Whether haplotype blocks of the sample are stored, on any chromosome.
    has_blocks: bool
    segments: List[HaplotypeSegment] = Field(default_factory=list)


class HaplotypeResponse(BaseModel):
    chr: str
    start: Optional[int] = None
    end: Optional[int] = None
    # The stored blocks were built for another pedigree or other sexes than the family's:
    # the tracks then read no risk state from them.
    blocks_outdated: bool = False
    samples: List[HaplotypeSample] = Field(default_factory=list)


class PhasedMarker(BaseModel):
    """One informative imputed marker (raw call), with the value drawn on each
    haplotype lane (0/1, null = uninformative):

    - For a child: ``hap1`` = the paternal homolog inherited, ``hap2`` = the
      maternal homolog inherited, oriented to match the stored haplotype blocks.
    - For a parent: ``hap1`` / ``hap2`` are the alleles on their own two phased
      homologs (the raw per-site version of their haplotype blocks).

    The father's and mother's genotype at a site (shown in the tooltip) are
    reconstructed client-side from the father/mother marker rows at that position,
    so they are not duplicated onto every marker."""

    pos: int
    hap1: Optional[int] = None
    hap2: Optional[int] = None


class PhasedSampleQc(BaseModel):
    """Per-child phasing QC summary for one region.

    Computed only for the index couple's own children (the members for whom
    parent-of-origin is defined). ``informative_sites`` counts sites where both
    parents and the child carry a valid phased genotype (the joint-informative
    denominator); for a son on chrX outside the PARs, whose one X is his mother's,
    the sites where she and he have a genotype. ``mendel_errors`` counts the subset
    of those sites whose child genotype is impossible given the parents' alleles — a
    true Mendelian inconsistency (likely sample swap / wrong pedigree), NOT mere
    parent-of-origin ambiguity. ``mendel_rate`` = mendel_errors / informative_sites
    (0 when none)."""

    informative_sites: int = 0
    mendel_errors: int = 0
    mendel_rate: float = 0.0


class PhasedMarkerSample(BaseModel):
    sample: str
    markers: List[PhasedMarker] = Field(default_factory=list)
    # True for the index parents, whose marker lanes are their own ref/alt alleles
    # (the reference phasing) rather than inherited-homolog indices. The client
    # colours these by their haplotype block (constant per lane) instead of by the
    # allele value, so they match the blocks.
    reference: bool = False
    # Per-child QC (informative-site count + Mendelian-error signal). Absent for
    # parents/relatives, for whom parent-of-origin (and thus a Mendel check) is
    # undefined.
    qc: Optional["PhasedSampleQc"] = None


class PhasedSite(BaseModel):
    """Raw phased genotypes at one imputed site, for the marker hover tooltip.

    ``gts`` is aligned to the response's ``samples`` order; each entry is that
    member's phased ``a|b`` genotype (allele indices as a string), decoded to
    nucleotides client-side via ``ref``/``alt``."""

    pos: int
    ref: str
    alt: str
    gts: List[str] = Field(default_factory=list)


class PhasedMarkerResponse(BaseModel):
    chr: str
    start: Optional[int] = None
    end: Optional[int] = None
    samples: List[PhasedMarkerSample] = Field(default_factory=list)
    sites: List[PhasedSite] = Field(default_factory=list)
    # The per-site fetch is capped (ORDER BY pos LIMIT) and deterministically drops
    # the highest-coordinate tail when the region holds more sites than the cap, so
    # a partial overlay would silently stop part-way across a full-length block. When
    # this is True the client must NOT render the markers/sites (which cover only
    # ``covered`` = [min_pos, max_pos] of the requested window) and should instead
    # prompt the user to zoom in. Blocks remain fully renderable.
    truncated: bool = False
    covered: Optional[List[int]] = None
    # The parts of the window on chrX outside the pseudo-autosomal regions of the family's
    # assembly, as [first, last] positions (inclusive): there a male has one X, and the
    # per-child QC reads a member recorded as male as one copy. The ROI marker review checks
    # its sites by the same rule. Empty off chrX, inside a PAR, and on an assembly whose PAR
    # bounds are not known, where every member is read as two copies.
    hemizygous_x_ranges: List[List[int]] = Field(default_factory=list)


class SignalTrackManifestEntryOut(BaseModel):
    """One caller signal file the genome browser can draw."""

    sample_id: str
    source: str
    kind: str
    name: str
    format: Literal["bigwig", "bedgraph"]
    url: str
    # Fixed axis bounds where the quantity has them (MAF is 0-0.5 by construction);
    # None means let the browser autoscale, which is right for read depth.
    min: Optional[float] = None
    max: Optional[float] = None


class CcnvTrackSummaryOut(BaseModel):
    """A conventional NIPT plasma's ccnv results its tracks are drawn with
    (``ccnv_output.ccnv_track_summary``): the fetal fraction the expected trisomy and monosomy
    lines are drawn at (ccnv's Fisher-weighted ``effective_ff``), the fused ``active_ff`` with its
    standard error and source, each estimator's own fraction, the fetal sex, the sex-chromosome
    call with its confidence, and ccnv's low-fetal-fraction warning. Fractions from 0 to 1."""

    fetal_fraction: float
    active_ff: float
    active_ff_se: Optional[float] = None
    active_ff_source: Optional[str] = None
    ffy: Optional[float] = None
    ffx: Optional[float] = None
    ffa: Optional[float] = None
    ff_size: Optional[float] = None
    fetal_sex: str
    sca_call: str
    sca_confidence: Optional[float] = None
    low_ff_warning: Optional[bool] = None


class TrackAvailabilityOut(BaseModel):
    coverage: bool = False
    segments: bool = False
    # Which callers actually have rows, so the views can draw one track per caller.
    # `coverage`/`segments` are the "any at all" flags.
    coverage_sources: List[str] = Field(default_factory=list)
    segments_sources: List[str] = Field(default_factory=list)
    # What each caller's coverage values are, as its track's records name the transform
    # the import put them through (`sample_interval_track_sources.metadata.normalization`):
    # `log2_ratio_to_autosomal_median`, or `none` for HiFiCNV depths stored as read because
    # the sample had no usable autosomal median. A caller whose records name none is not
    # listed: its values are its file's.
    coverage_normalizations: Dict[str, List[str]] = Field(default_factory=dict)
    # What each caller's coverage track holds, by the rule the depth readers read it by
    # (`coverage_read_depth.coverage_track_content`): `read_depth`, `log2_ratio` or
    # `unknown`. A coverage BED (`web`) holds what it declared when it was loaded (its
    # record's `content`), `unknown` when it declared nothing; another caller's track what
    # its transform made of its file. The views draw a track of read depth on a depth axis,
    # a log2 ratio on their log2-ratio axis, and an unknown one on neither, with a note.
    coverage_contents: Dict[str, Literal["read_depth", "log2_ratio", "unknown"]] = Field(
        default_factory=dict
    )
    # Which callers wrote the APCAD track. It holds parent-of-origin markers (0-1)
    # for a phased trio and folded minor allele fraction (0-0.5) from a depth
    # caller's bigWig; the two need different axes.
    apcad_sources: List[str] = Field(default_factory=list)
    apcad: bool = False
    apcad_pcf: bool = False
    # An embryo's segregation table (nf-cmgg/copgtm), for the parental-origin view.
    apcad_segregation: bool = False
    variants: bool = False
    small_variants: bool = False
    haplotypes: bool = False
    repeat_expansions: bool = False
    # A conventional NIPT's plasma: ccnv's results its ccnv tracks are drawn with. None for
    # every other sample.
    ccnv: Optional[CcnvTrackSummaryOut] = None


class FamilyTrackAvailabilityOut(BaseModel):
    samples: Dict[str, TrackAvailabilityOut] = Field(default_factory=dict)


class BedRecordOut(BaseModel):
    """One row of a coverage or segments track, as the BED reads serve it (``routers/bed.py``);
    a windowed coverage read serves each window's mean. ``value`` is null where the stored row
    holds none."""

    chr: str
    start: int
    end: int
    value: Optional[float]


class BedSegmentRecordOut(BedRecordOut):
    """One segment: the row with the values its caller gives beside it (``details``): a
    WisecondorX segment's z-score; a ccnv segment's z-score, bin count, call, expected ratio,
    implied fetal fraction, discordance and its reason, fragment statistics and origin call.
    Null for a segment whose caller gives none."""

    details: Optional[Dict[str, Union[bool, int, float, str]]]


class BedApcadRecordOut(BedRecordOut):
    """One APCAD site or PCF segment: the row with the parent it is inherited from
    (``paternal`` or ``maternal``; ``und`` where that is not known)."""

    origin: str


class BedSegregationRecordOut(BedApcadRecordOut):
    """One site of an embryo's segregation table: its origin is its heterozygous parent, its value
    the embryo's fraction of the allele the other parent does not carry
    (``family_package_track_readers._parse_segregation_row``), and its group the PGT pipeline's: 2A or
    2B where the mother is heterozygous, 3A or 3B where the father is, A where the other parent
    is homozygous for the alternate allele and B for the reference. The embryo's own allele
    fraction is the value (B) or one minus it (A). None for a record id without a group."""

    group: Optional[str] = None


class BedTrackOut(BaseModel):
    """A BED read of a coverage track."""

    bed_type: Literal["coverage"]
    items: List[BedRecordOut]


class BedSegmentsTrackOut(BaseModel):
    """A BED read of a segments track: each segment with its caller's values."""

    bed_type: Literal["segments"]
    items: List[BedSegmentRecordOut]


class BedApcadTrackOut(BaseModel):
    """A BED read of an APCAD or PCF track: each row with its origin."""

    bed_type: Literal["apcad", "apcad_pcf"]
    items: List[BedApcadRecordOut]


class BedSegregationTrackOut(BaseModel):
    """A BED read of an embryo's segregation track: each site with its origin and group."""

    bed_type: Literal["apcad_segregation"]
    items: List[BedSegregationRecordOut]


# What a BED read answers: the track type it read decides the shape of its rows.
BedReadOut = Annotated[
    Union[BedTrackOut, BedSegmentsTrackOut, BedApcadTrackOut, BedSegregationTrackOut],
    Field(discriminator="bed_type"),
]


class BedUploadResult(BaseModel):
    """What a BED upload stored: its number of rows."""

    inserted: int


# A repeat allele's, call's or locus's status (repeat_expansion_pg.classify_repeat_count):
# `not_assessed` is a call at a locus without thresholds whose count is outside any
# benign range the catalogue states there, `unknown` a no-call.
RepeatStatus = Literal[
    "normal", "review", "not_assessed", "intermediate", "premutation", "pathogenic", "unknown"
]
# Why a call or a locus reads ``review``: a count the catalogue cannot classify
# (``outside_ranges``), or a male's two different chrX alleles (``male_x_alleles``).
RepeatReviewReason = Literal["outside_ranges", "male_x_alleles"]
# How many of a member's alleles are pathogenic, read with the locus's inheritance
# (repeat_expansion_classifier.repeat_inheritance_reading): one of two at a recessive locus
# (``one_of_two``), both (``biallelic``), a man's single chrX allele (``hemizygous``), one of a
# woman's two at an X-linked locus (``heterozygous``), or one beside an allele, or on a chrX,
# CoGA cannot tell more of (``unresolved``).
RepeatInheritanceReading = Literal["one_of_two", "biallelic", "hemizygous", "heterozygous", "unresolved"]


# How a parent explains a child's repeat allele (repeat_parental_alleles): the parent has it at the
# same length, within the tolerance (``fits``); it changed length when it was passed on
# (``changed``); the parent lacks it but shows a single length, so a second allele may not have been
# read (``one_length``); the parent's alleles could not be compared (``not_compared``).
RepeatAlleleMatch = Literal["fits", "changed", "one_length", "not_compared"]


class RepeatAlleleParentOut(BaseModel):
    """A parent a child's allele may be from, and the parent's allele that says so: none of a parent
    who could not be compared."""

    role: ParentRole
    match: RepeatAlleleMatch
    repeat_count: Optional[int]
    bp_length: Optional[int]


class RepeatParentalFitOut(BaseModel):
    """Whether a child's two alleles can be one of each parent's, by their lengths
    (repeat_parental_alleles). ``not_told``: they do not fit, but a call shows a single length, so
    an allele may not have been read."""

    compared_with: List[ParentRole]
    result: Literal["fits", "does_not_fit", "not_told"]


class RepeatExpansionMotifCountOut(BaseModel):
    motif: str
    count: int


class RepeatCountBoundaryOut(BaseModel):
    """The nearest count on one side of a call's count that reads another status."""

    repeat_count: int
    status: RepeatStatus


class RepeatCountUnitWarningOut(BaseModel):
    """A count within ``margin`` repeats of a classification boundary (repeat_count_units): a
    difference of that size between TRGT's count and the clinical repeat number could change
    the status. The status itself is unchanged."""

    repeat_count: int
    margin: int
    # The nearest count below and above (within the margin) that reads another status.
    boundaries: List[RepeatCountBoundaryOut] = Field(default_factory=list)


class RepeatMotifSpanOut(BaseModel):
    """A stretch of an allele that one motif makes up, in bases from the allele's start (``end``
    not included)."""

    motif: str
    start: int
    end: int


class RepeatExpansionAlleleOut(BaseModel):
    # The count CoGA classifies: TRGT's count plus QA's correction for the locus (the row's
    # ``count_offset``), never below 0; TRGT's count where no correction is recorded.
    repeat_count: Optional[int] = None
    # TRGT's own count, as the file holds it, before the correction.
    trgt_repeat_count: Optional[int] = None
    # What the count rests on, as TRGT gives it (AL, ALLR, SD, AP, AM): the allele's length in
    # bases, the range of that length ("54-60") and the number of reads that span it; how much of
    # it is motif, and its mean methylation, each from 0 to 1. None for a value TRGT does not give
    # (a methylation of reads without methylation calls). None of them changes the status.
    bp_length: Optional[int] = None
    length_range: Optional[str] = None
    support_reads: Optional[int] = None
    purity: Optional[float] = None
    methylation: Optional[float] = None
    motif_counts: List[RepeatExpansionMotifCountOut] = Field(default_factory=list)
    # Where each motif lies in the allele (MS), in order; a stretch no span covers matches none.
    motif_spans: List[RepeatMotifSpanOut] = Field(default_factory=list)
    interrupted: bool = False
    interruption_label: Optional[str] = None
    status: RepeatStatus = "unknown"
    # Set when the count is within the margin of a classification boundary.
    count_unit_warning: Optional[RepeatCountUnitWarningOut] = None
    # The parents a child's allele may be from; empty for one in no parent compared, None for an
    # allele compared with none (the call's ``parental_fit`` is None, or it has no length).
    parents: Optional[List[RepeatAlleleParentOut]] = None


class RepeatExpansionSampleCallOut(BaseModel):
    sample: str
    role: Optional[str] = None
    affected: Optional[bool] = None
    sex: Optional[str] = None
    genotype: str
    allele_count: int = 0
    alleles: List[RepeatExpansionAlleleOut] = Field(default_factory=list)
    status: RepeatStatus = "unknown"
    # Why a ``review`` call reads so (RepeatReviewReason); None for any other status.
    review_reason: Optional[RepeatReviewReason] = None
    # What the pathogenic alleles say at the locus's inheritance, beside the status; None
    # without one, and where one is enough (dominant) or the inheritance does not decide.
    inheritance_reading: Optional[RepeatInheritanceReading] = None
    # Whether a child's alleles fit the parents'; None for a member without a recorded parent whose
    # alleles can be compared, and at a locus outside the catalogue. It changes no status.
    parental_fit: Optional[RepeatParentalFitOut] = None
    # Why the call needs a second look beyond its allele sizes (a male with two
    # different chrX alleles), or why no catalogue locus classifies it (its TRID names
    # several STRchive loci and its region does not pick one), or None.
    note: Optional[str] = None


class RepeatExpansionRowOut(BaseModel):
    locus_id: str
    gene: str
    display_name: str
    disease: str
    inheritance: Optional[str] = None
    chr: str
    start: int
    end: int
    motif: Optional[str] = None
    warning_min: Optional[int] = None
    pathogenic_min: Optional[int] = None
    # The catalog's full ranges. Needed because a couple of loci are pathogenic by
    # contraction, where "pathogenic at or above pathogenic_min" is not the rule and a
    # cutoff stated as a single lower bound would read backwards.
    benign_min: Optional[int] = None
    benign_max: Optional[int] = None
    pathogenic_max: Optional[int] = None
    # The first count of a premutation (FMR1 55), between the grey zone and the
    # pathogenic threshold; None for a locus without one.
    premutation_min: Optional[int] = None
    # The STRchive locus whose page on strchive.org describes the catalogue row classifying
    # the calls; None where there is none (no row matched, or a gene with several loci).
    strchive_id: Optional[str] = None
    # QA's record for the catalogue row classifying the calls (repeat_count_units), read in the
    # statement that read the calls: the correction added to TRGT's count before it is
    # classified (0: none), and the record's reason, who and when (None without a record).
    # And what is known of TRGT's count at the gene (FMR1, HTT, POLG), or None.
    count_offset: int = 0
    count_units_reason: Optional[str] = None
    count_units_updated_by: Optional[str] = None
    count_units_updated_at: Optional[datetime] = None
    count_units_note: Optional[str] = None
    status: RepeatStatus = "unknown"
    # Why a ``review`` locus reads so: a count the catalogue cannot classify in any call,
    # else the male chrX note; None for any other status.
    review_reason: Optional[RepeatReviewReason] = None
    calls: Dict[str, RepeatExpansionSampleCallOut] = Field(default_factory=dict)
    # The analyst's review of the locus in the family's assembly, and whether its frozen calls
    # are still the family's (None: no review).
    review: Optional[FindingReviewOut] = None


class UnansweredLocusOut(BaseModel):
    """A repeat locus or a Paraphase region without an answer in some members with calls."""

    # The STRchive locus ID, or the region ID of the Paraphase catalogue.
    locus_id: str
    name: str
    genes: List[str]
    disease: str
    # The members whose file holds the locus without a call, and those whose file holds no
    # record of it under a name CoGA knows.
    no_call: List[str]
    not_in_file: List[str]


class UnansweredLociOut(BaseModel):
    """What a family's repeat or Paraphase calls leave unanswered (``services/unanswered_loci``)."""

    loci: List[UnansweredLocusOut]
    # The repeat loci with less than moderate evidence that they cause disease; no region is one.
    weak_evidence_loci: List[UnansweredLocusOut]
    # The members without any call.
    without_calls: List[str]
    # The assay reads only its target regions deeply (long-read adaptive sampling).
    targeted: bool


class FamilyRepeatExpansionTableOut(BaseModel):
    samples: List[FamilyMemberOut] = Field(default_factory=list)
    loci: List[RepeatExpansionRowOut] = Field(default_factory=list)
    # The STRchive loci without an answer; None for a family without a call.
    unanswered: Optional[UnansweredLociOut] = None
    # Number of loci with data. Always populated; with ``count_only`` the heavy
    # ``loci`` payload is skipped and only this presence count is returned.
    loci_count: int = 0


class ParaphaseMetricOut(BaseModel):
    key: str
    label: str
    value: Optional[float] = None


class ParaphaseHaplotypeGroupOut(BaseModel):
    key: str
    label: str
    count: int = 0
    haplotypes: List[str] = Field(default_factory=list)


class ParaphaseDisorderOut(BaseModel):
    name: str
    omim_url: Optional[str] = None


class ParaphaseClinicalOut(BaseModel):
    interpretation: Optional[str] = None
    normal: Optional[str] = None
    carrier: Optional[str] = None
    pathogenic: Optional[str] = None
    caveats: Optional[str] = None


class ParaphaseGuideTermOut(BaseModel):
    term: str
    text: str


class ParaphaseGuideSectionOut(BaseModel):
    """A section of a region's reading guide: a heading, its text and a list of terms
    (labels Paraphase writes, variant names) each with what it means."""

    heading: str
    text: Optional[str] = None
    terms: List[ParaphaseGuideTermOut] = Field(default_factory=list)


class ParaphaseRegionInfoOut(BaseModel):
    region_id: str
    display_name: str
    genes: List[str] = Field(default_factory=list)
    summary: Optional[str] = None
    clinical: Optional[ParaphaseClinicalOut] = None
    clinical_priority: int = 999
    key_copy_number_fields: List[str] = Field(default_factory=list)
    key_read_fields: List[str] = Field(default_factory=list)
    key_haplotype_fields: List[str] = Field(default_factory=list)
    key_extra_fields: List[str] = Field(default_factory=list)
    field_descriptions: Dict[str, str] = Field(default_factory=dict)
    notes: List[str] = Field(default_factory=list)
    disorders: List[ParaphaseDisorderOut] = Field(default_factory=list)
    # How to read the region beyond its clinical block (the RCCX module's allele labels):
    # explanation, the same for every family.
    guide: List[ParaphaseGuideSectionOut] = Field(default_factory=list)


class ParaphaseExtraFieldOut(BaseModel):
    key: str
    label: str
    value: Any = None
    description: Optional[str] = None


class ParaphaseSampleResultOut(BaseModel):
    sample: str
    role: Optional[str] = None
    affected: Optional[bool] = None
    sex: Optional[str] = None
    # Clinical status derived from locus-specific copy-number rules where defined,
    # else "review" when a copy-number change is present: pathogenic | carrier |
    # normal | review | no_call | none.
    clinical_status: Optional[str] = None
    total_cn: Optional[int] = None
    gene_cn: Optional[int] = None
    highest_total_cn: Optional[int] = None
    sample_sex: Optional[str] = None
    phase_region: Optional[str] = None
    region_depth: Dict[str, Any] = Field(default_factory=dict)
    genome_depth: Optional[float] = None
    final_haplotype_count: int = 0
    assembled_haplotype_count: int = 0
    variant_site_count: int = 0
    heterozygous_site_count: int = 0
    fusion_count: Optional[int] = None
    copy_number_signal: bool = False
    copy_number_metrics: List[ParaphaseMetricOut] = Field(default_factory=list)
    read_metrics: List[ParaphaseMetricOut] = Field(default_factory=list)
    haplotype_groups: List[ParaphaseHaplotypeGroupOut] = Field(default_factory=list)
    extra_fields: List[ParaphaseExtraFieldOut] = Field(default_factory=list)
    uploaded_at: Optional[datetime] = None


class ParaphaseGeneResultOut(BaseModel):
    gene_symbol: str
    is_medically_relevant: bool = False
    region_info: Optional[ParaphaseRegionInfoOut] = None
    max_total_cn: Optional[int] = None
    max_gene_cn: Optional[int] = None
    max_highest_total_cn: Optional[int] = None
    has_copy_number_signal: bool = False
    samples: Dict[str, ParaphaseSampleResultOut] = Field(default_factory=dict)
    # The analyst's review of the region in the family's assembly (None: no review).
    review: Optional[FindingReviewOut] = None


class FamilyParaphaseTableOut(BaseModel):
    samples: List[FamilyMemberOut] = Field(default_factory=list)
    genes: List[ParaphaseGeneResultOut] = Field(default_factory=list)
    # The regions of the catalogue without an answer; None for a family without a result.
    unanswered: Optional[UnansweredLociOut] = None
    # Number of genes with data; with ``count_only`` only this count is returned.
    genes_count: int = 0


class RepeatExpansionTrackItemOut(BaseModel):
    sample: str
    locus_id: str
    gene: str
    display_name: str
    disease: str
    chr: str
    start: int
    end: int
    motif: Optional[str] = None
    warning_min: Optional[int] = None
    pathogenic_min: Optional[int] = None
    # The call as the family table reads it: against the catalogue row that
    # classifies it now, not the status and thresholds stored at import.
    status: RepeatStatus = "unknown"
    review_reason: Optional[RepeatReviewReason] = None
    inheritance_reading: Optional[RepeatInheritanceReading] = None
    # The counts classified (with QA's correction, as on the family table), and TRGT's own.
    allele_repeat_counts: List[int] = Field(default_factory=list)
    allele_trgt_repeat_counts: List[int] = Field(default_factory=list)
    allele_bp_lengths: List[int] = Field(default_factory=list)
    # As on the family table, against the same catalogue row: QA's correction for it, what is
    # known of TRGT's count at the gene, and one warning per allele near a boundary.
    count_offset: int = 0
    count_units_note: Optional[str] = None
    count_unit_warnings: List[RepeatCountUnitWarningOut] = Field(default_factory=list)


class RepeatExpansionTrackResponse(BaseModel):
    items: List[RepeatExpansionTrackItemOut] = Field(default_factory=list)


class RepeatExpansionUploadResult(BaseModel):
    processed: int
    inserted: int
    source_format: Literal["trgt"]
