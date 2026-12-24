"""The PGT analysis's embryo results at each of the family's indications (REQ-PGT-005).

Each indication is analysed on its own, at its region of interest, from its members' statuses
for its disorder (``PgtIndicationOut``); each embryo's calls at them are read together into one
combined call, the worst winning (``PgtCombinedCallOut``). Beside them stand each embryo's large gains
and losses (``PgtCopyNumberOut``), which no call reads.
``GET /families/{family_id}/pgt-analysis`` serves them to the family page, and a sign-out of a
PGT family freezes the same object into the signed record (snapshot key ``pgt_analysis``,
``services/signed_record_sections.py``). The record holds it as JSON: a field added here is a
change to the signed-record format, which freezes at the release candidate.
"""

from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Literal, Optional, Union

from pydantic import BaseModel, Field

from .causal_variants import CarrierTest, CausalVariant
from .common import CopyChange
from .families import ClearDonor, InheritanceModel
from .signed_record_base import Unavailable

PgtRiskState = Literal["affected_or_at_risk", "carrier", "unaffected_non_carrier", "uninformative"]
PgtParentSide = Literal["paternal", "maternal"]
PgtDiseaseHaplotypeKind = Literal["dominant", "recessive-paternal", "recessive-maternal", "x-linked"]
PgtQcMeasure = Literal["informative_sites", "mendel_rate", "paternal_markers", "maternal_markers"]
# The side of the ROI a marker count was read on: left, below its start; right, above its end.
PgtQcFlank = Literal["left", "right"]
PgtUnusedRelativeReason = Literal["block_changes", "too_few_markers", "markers_off_block"]
PgtOneSideTold = Literal["not_affected_carrier_unknown", "carrier_or_affected"]
# What an analyst concludes of an embryo at one indication: a call's or a one-sided line's own code, that its
# results give no diagnosis (``inconclusive``), or that it has none, as after a failed amplification.
PgtConcludedResult = Literal[
    "affected_or_at_risk",
    "carrier",
    "unaffected_non_carrier",
    "not_affected_carrier_unknown",
    "carrier_or_affected",
    "inconclusive",
    "no_result",
]
# What an analyst read of an embryo's chromosomes on its tracks. A mosaic's range is split at 50 % of the cells.
PgtConcludedChromosomes = Literal[
    "no_abnormality_seen", "abnormal", "not_assessable", "mosaic_low", "mosaic_high", "not_requested"
]


class PgtRegionOfInterestOut(BaseModel):
    """The indication's region of interest, as set on the family page: the embryos are called there."""

    query: str
    label: str
    source: Optional[str] = None
    chrom: str
    start: int
    end: int


class PgtWindowOut(BaseModel):
    """The span whose haplotype blocks were read: the ROI and 1 Mb on each side."""

    chrom: str
    start: int
    end: int


class PgtMemberOut(BaseModel):
    """A member as the disease-haplotype inference read it: the person it is a sample of, its role,
    sex and statuses, and its place in the pedigree of the embryos."""

    sample: str
    # One of the person's samples: two samples linked as the same individual have the same one.
    person_id: str
    role: Optional[str] = None
    # Paternal for the embryos' father, maternal for their mother: each sample of theirs, and of two
    # people the embryos name as one of them. None for everyone else: a grandparent's role is father
    # or mother too.
    parent_side: Optional[PgtParentSide]
    # Every sample of its recorded parents.
    parents: list[str]
    # The sides of the embryos' parents of whom the record does not make this member a relative, though it
    # may be one, and may have the disease from there: a parent of its own the record leaves open.
    open_sides: list[PgtParentSide]
    # Of the embryos' father and mother: that the record relates the two, on every chromosome or, where
    # each line that relates them passes from a man to his son, not on the X outside its pseudo-autosomal
    # regions (``autosomes``). None for everyone else.
    parents_related: Optional[Literal["any", "autosomes"]]
    sex: Optional[str] = None
    affected: bool = False
    clinical_status: Optional[str] = None
    carrier_status: Optional[str] = None
    carrier_type: Optional[str] = None
    # The test its carrier status rests on, as the indication holds it.
    carrier_test: Optional[CarrierTest] = None
    # Its state at the ROI against the indication's disease haplotypes, read as an embryo's call is:
    # what the haplotype tracks show of a parent or another relative. None for an embryo, whose call
    # stands in ``PgtIndicationOut.embryos``, and where no disease haplotype was looked for (no ROI,
    # no model the haplotypes trace, no haplotypes read, or outdated blocks).
    risk_state: Optional[PgtRiskState] = None


class PgtReadMemberOut(BaseModel):
    """A member read for the disease haplotype on one side: its status for the indication's disorder, over
    every sample of its person, and the homologs of that side its blocks show at the ROI. None shown: the
    status counts alone, as that of a grandparent who is not a carrier beside one who is or, under a dominant
    model, that of an affected one beside one who is not a carrier: one who was not sequenced, or whose
    block is not used (``PgtIndicationOut.unused_relatives``)."""

    sample: str
    # None: only what its blocks show counts, as those of the mother's own parents under X-linked recessive or, where
    # members contradict each other, of a grandparent who was not tested.
    status: Optional[Literal["affected", "carrier", "not_carrier"]]
    homologs: List[str]
    # Where its blocks on that side change in the ROI or within ``rules.recombination_flank`` of it: a crossover
    # beside the locus, which its markers there bear out (``pgt_relative_markers``) and the analyst is to see.
    recombinations: List[int]


class PgtDiseaseHaplotypeOut(BaseModel):
    """A disease haplotype at the ROI: one parental homolog (the track's P1/P2, M1/M2 for
    labels 0/1) and the kind of risk it carries."""

    origin: Literal["paternal", "maternal"]
    homolog: str
    kind: PgtDiseaseHaplotypeKind
    # The members it rests on on that side. No block of a relative not used (``PgtIndicationOut.unused_relatives``) was
    # read: one is named, if at all, as a member who was not sequenced is, by its status alone.
    read_from: List[PgtReadMemberOut]


class PgtContradictionOut(BaseModel):
    """Recessive: what is recorded of the members read on one side and the homologs they show there cannot all be
    right, so no disease haplotype is told on it and no embryo is called (``pgt_recessive_haplotype``)."""

    side: PgtParentSide
    members: List[PgtReadMemberOut]


class PgtInheritedHaplotypeOut(BaseModel):
    """A parental homolog an embryo carries at the ROI, with the extent of its block."""

    origin: Literal["paternal", "maternal"]
    homolog: str
    start: int
    end: int


class PgtPhaseCorrectionOut(BaseModel):
    """A parent's phase switch the haplotype blocks undid, inside or close to the ROI."""

    parent: str
    side: Literal["father", "mother"]
    chr: str
    position: int
    end: int
    children_switching: int = 0
    children: int = 0


class PgtSexDependentCallOut(BaseModel):
    """X-linked recessive, the embryo's sex not recorded: the call a son and a daughter would get."""

    if_male: PgtRiskState
    if_female: PgtRiskState


class PgtEmbryoQcOut(BaseModel):
    """The embryo's phasing QC at the ROI, as the ROI marker review counts it (REQ-PGT-004):
    over the window the call reads, the ROI and ``rules.window_flank`` on each side of it."""

    informative_sites: int = 0
    mendel_errors: int = 0
    mendel_rate: float = 0.0
    # The window's sites where the homolog inherited from each parent is read.
    paternal_markers: int = 0
    maternal_markers: int = 0
    # Of those, the ones on each flank of the ROI: left, below its start; right, above its end.
    # The ROI's own sites are on neither.
    paternal_markers_left: int = 0
    paternal_markers_right: int = 0
    maternal_markers_left: int = 0
    maternal_markers_right: int = 0
    # The share of each side's markers in the window that disagree with the best reading of
    # them as one homolog of that parent, or as two with one crossover between
    # (``pgt_embryo_qc.marker_discordance``): near 0 where the embryo carries one homolog of the
    # parent, high where its markers mix both, as where it carries both (a trisomy).
    paternal_discordance: float = 0.0
    maternal_discordance: float = 0.0
    # Each side's markers within ``rules.recombination_flank`` of the ROI that the embryo's block
    # over them names a homolog for, and the share of those that name the other one
    # (``pgt_embryo_qc.block_discordance``): near 0 where the block at the ROI is read as its
    # markers there read it, high where it names a homolog they do not.
    paternal_block_markers: int = 0
    maternal_block_markers: int = 0
    paternal_block_discordance: float = 0.0
    maternal_block_discordance: float = 0.0


class PgtEmbryoQcFindingOut(BaseModel):
    """A measure of the embryo's phasing QC at the ROI outside its threshold: a count below
    its minimum, or the Mendelian error rate above its maximum (``pgt_embryo_qc``)."""

    measure: PgtQcMeasure
    value: Union[int, float]
    threshold: Union[int, float]
    # For a parent's markers, the flank of the ROI they were counted on.
    flank: Optional[PgtQcFlank] = None


class PgtEmbryoQcVerdictOut(BaseModel):
    """The embryo's phasing QC at the ROI checked against the thresholds (``pgt_embryo_qc``). A
    measure outside its threshold is a warning beside the call, never a gate: the call stands and
    the analyst decides (the owner's decision of 2026-10-20). Without a counted QC no call is
    made."""

    # pass: every measure checked is within its threshold; warning: one or more is not
    # (``findings``); not_counted: no QC was counted at the ROI (``PgtEmbryoOut.qc`` is None),
    # so nothing checks a call there and none is made.
    status: Literal["pass", "warning", "not_counted"]
    # The parental sides whose markers were checked: the sides the call reads.
    sides: List[PgtParentSide] = Field(default_factory=list)
    # Each measure outside its threshold, in a fixed order, with its value and the threshold.
    findings: List[PgtEmbryoQcFindingOut] = Field(default_factory=list)


class PgtEmbryoOut(BaseModel):
    sample: str
    sex: Optional[str] = None
    # None: not assessed (the indication has no ROI, or no haplotypes were read).
    call: Optional[PgtRiskState] = None
    # Uninformative because the embryo's own haplotype does not cover the ROI on a parental
    # side the call needs (missing data), not because no disease haplotype was resolved.
    roi_not_covered: bool = False
    # The call, or one of the two of an embryo whose sex is not recorded, is uninformative because
    # it needs these parental sides clear of the disease, and nothing says that a homolog there
    # other than the disease haplotype is (``pgt_disease_haplotype``, "a side may be undecided"). Without a
    # disease haplotype, under a dominant model: the sides that keep one from being told.
    undecided_sides: List[PgtParentSide] = Field(default_factory=list)
    sex_dependent: Optional[PgtSexDependentCallOut] = None
    # Recessive, the disease haplotype told on one parent's side alone: what that side tells of the embryo,
    # which stays uninformative (the owner's decision of 2026-12-23). It has that parent's other homolog all over
    # the ROI (not affected, carrier status unknown), or the disease haplotype (carrier or affected). None where
    # it fails a marker gate, or members contradict each other. No call and no combined call reads it.
    one_side: Optional[PgtOneSideTold] = None
    inherited: List[PgtInheritedHaplotypeOut] = Field(default_factory=list)
    # Where the embryo's blocks change inside the ROI or within the recombination flank.
    recombinations: List[int] = Field(default_factory=list)
    # None when not counted: no ROI, the window held more sites than the marker review reads
    # (the indication's ``markers_truncated``), or the embryo is not recorded as the couple's child.
    qc: Optional[PgtEmbryoQcOut] = None
    # That QC against the thresholds of ``rules.qc_thresholds``. None: the embryo was not
    # called (no ROI, or no haplotypes were read).
    qc_verdict: Optional[PgtEmbryoQcVerdictOut] = None
    # The parental sides the call reads whose markers at the ROI mix both of that parent's
    # homologs (``qc`` discordance above ``rules.qc_thresholds.max_marker_discordance``, over
    # at least ``min_discordance_markers`` markers): the embryo may carry both, as in a
    # trisomy, which its blocks cannot show, so it is not called (``call`` uninformative).
    mixed_homologs: List[PgtParentSide] = Field(default_factory=list)
    # The parental sides the call reads whose markers near the ROI disagree with the embryo's
    # block there (``qc`` block discordance above ``rules.qc_thresholds.max_marker_discordance``,
    # over at least ``min_discordance_markers`` markers): the block may name the wrong homolog at
    # the ROI, so the embryo is not called (``call`` uninformative).
    markers_off_block: List[PgtParentSide] = Field(default_factory=list)
    # The parental sides the call reads on which the embryo's block names a homolog and ``qc``
    # counted no marker (for a father's one X, which no marker tells from another, no informative
    # site): nothing at the ROI bears the block out, so the embryo is not called (``call``
    # uninformative).
    sides_without_markers: List[PgtParentSide] = Field(default_factory=list)


class PgtGatedMemberOut(BaseModel):
    """A member the indication's disease haplotype is read from, or whose X from the mother clears her other
    one or the father's (a relative who is not a carrier and has that other one, or a child with the disease
    who shows the disease haplotype), whose markers at the ROI fail a QC gate the embryos are held to, on a
    side the member is read on (``pgt_disease_haplotype.sides_read``): its block there may name the wrong
    homolog, so what is read from it may be wrong."""

    sample: str
    # The member's phasing QC at the ROI, counted as an embryo's.
    qc: PgtEmbryoQcOut
    # As ``PgtEmbryoOut``'s, on those sides.
    mixed_homologs: List[PgtParentSide] = Field(default_factory=list)
    markers_off_block: List[PgtParentSide] = Field(default_factory=list)
    sides_without_markers: List[PgtParentSide] = Field(default_factory=list)


class PgtUnusedRelativeOut(BaseModel):
    """A child of the couple or another relative the calls would rest on (one the disease haplotype would be read
    from, or whose X would tell that another one is clear) who is not used: its markers do not bear out its
    haplotype block at the ROI or, with one known parent, the block changes near it (``pgt_relative_markers``)."""

    sample: str
    # The side of the embryos' parent whose homologs its block names.
    side: PgtParentSide
    # too_few_markers: under ``rules.qc_thresholds.min_markers_per_flank`` on a flank for the homologs its block
    # names at the ROI; those past a crossover are not counted. markers_off_block: more than
    # ``max_marker_discordance`` of a flank's name another homolog, or both where the block names one. block_changes:
    # with one of the embryos' parents in the phased file, its block changes in the ROI or within
    # ``rules.recombination_flank`` of it, which may be a switch in that parent's phase.
    reason: PgtUnusedRelativeReason
    # Of the first two: the flank, its markers as counted for the check, and the share of them off the block.
    flank: Optional[PgtQcFlank] = None
    markers: Optional[int] = None
    discordance: Optional[float] = None


class PgtHaplotypeSourceOut(BaseModel):
    """A member's stored haplotype blocks: the file they were built from and when."""

    sample: str
    source: str
    filename: str
    blocks: int
    loaded_at: Optional[str] = None


class PgtInputsOut(BaseModel):
    """What every indication's calls were read from: each member's stored haplotype blocks."""

    haplotype_sources: List[PgtHaplotypeSourceOut] = Field(default_factory=list)
    # A member's blocks were built for another pedigree or other sexes than the family's now
    # (``pgt_analysis.blocks_outdated``): every embryo is then uninformative at every
    # indication until the phased genotypes are imported again.
    blocks_outdated: bool = False


class PgtQcThresholdsOut(BaseModel):
    """The thresholds each embryo's phasing QC at the ROI is checked against
    (``pgt_embryo_qc``). Provisional: the laboratory director and QA are to confirm them."""

    # Fewer sites in the window where both parents and the embryo are genotyped is a warning.
    min_informative_sites: int
    # A Mendelian error rate above this is a warning.
    max_mendel_rate: float
    # Fewer markers than this on either flank of the ROI, on a parental side the call reads,
    # is a warning.
    min_markers_per_flank: int
    # A parental side the call reads whose markers' discordance is above this, over at least
    # ``min_discordance_markers`` of them, mixes both homologs; one whose markers near the ROI
    # are off the embryo's block by more than this share, over as many, has its block read wrong
    # there. Either way the embryo is not called.
    max_marker_discordance: float
    min_discordance_markers: int


class PgtRulesOut(BaseModel):
    """The distances the calls and their warnings were read with (``pgt_embryo_calls``), and
    the thresholds each embryo's phasing QC was checked against (``pgt_embryo_qc``)."""

    window_flank: int
    recombination_flank: int
    phase_switch_uncertainty: int
    qc_thresholds: PgtQcThresholdsOut


class PgtIndicationOut(BaseModel):
    """The analysis at one of the family's indications (``family_indications``): the disease
    haplotype at its ROI and each embryo's call against it, read from its members' statuses for
    its disorder alone."""

    # The indication's place among the family's (1, 2, ...) and its name, as the family page has them.
    position: int
    label: str
    region_of_interest: Optional[PgtRegionOfInterestOut] = None
    window: Optional[PgtWindowOut] = None
    # The indication's model (``family_indications.inheritance_model``), which the calls read.
    # Without one, or with one the haplotypes do not trace (mitochondrial), no embryo is called.
    inheritance_model: Optional[InheritanceModel] = None
    # The embryos' donor the indication states to be without its disease, as the calls read it: none
    # where the parent on that side is recorded.
    clear_donor: Optional[ClearDonor] = None
    # The indication's causal variants (none: not recorded). No call reads them, and CoGA states no
    # genotype of an embryo at one.
    causal_variants: List[CausalVariant] = Field(default_factory=list)
    # The numbers of those that lie outside the region of interest (``causal_variants.variants_outside``): the
    # embryos are called at the region, so whoever reads the calls is warned.
    causal_variants_outside: List[int]
    # The members with their statuses for this indication's disorder, as its calls read them.
    members: List[PgtMemberOut] = Field(default_factory=list)
    # Whether a disease haplotype was resolved at the ROI; without one every call is
    # uninformative.
    disease_haplotype_resolved: bool = False
    disease_haplotypes: List[PgtDiseaseHaplotypeOut] = Field(default_factory=list)
    contradictions: List[PgtContradictionOut] = Field(default_factory=list)
    # The members the disease haplotype is read from, and those whose X from the mother clears her other
    # one or the father's, whose markers at the ROI fail a QC gate: with any, none is resolved
    # (``disease_haplotype_resolved`` false, ``disease_haplotypes`` empty) and no embryo is called.
    gated_members: List[PgtGatedMemberOut] = Field(default_factory=list)
    # The couple's children and the other relatives not used for the disease haplotype, and why, but for a child in
    # ``gated_members``. It is resolved only as the other members tell it without them.
    unused_relatives: List[PgtUnusedRelativeOut] = Field(default_factory=list)
    # Whose carrier tests the calls rest on, one sample of each person (``pgt_carrier_tests``): a sign-out
    # asks which causal variant each was tested for, and the report's number.
    carrier_tests_of: List[str] = Field(default_factory=list)
    phase_corrections: List[PgtPhaseCorrectionOut] = Field(default_factory=list)
    embryos: List[PgtEmbryoOut] = Field(default_factory=list)
    # The blocks read over the window, every member's, and a SHA-256 digest of them as read
    # (lineage tags included): what the calls were made from. None when none were read.
    blocks_read: int = 0
    blocks_digest: Optional[str] = None
    # The window held more sites than the marker review reads, so no embryo QC was counted.
    markers_truncated: bool = False


class PgtConcludedIndicationOut(BaseModel):
    """What the analyst concluded of an embryo at one indication, beside what CoGA said of it then."""

    position: int
    label: str
    # CoGA's call (None: not called) and, of an uninformative embryo, what one parent's side told.
    call: Optional[PgtRiskState]
    one_side: Optional[PgtOneSideTold]
    result: PgtConcludedResult


class PgtEmbryoConclusionOut(BaseModel):
    """The analyst's conclusion of one embryo (``services/pgt_conclusion_pg.py``): its genetic result at each
    indication and what they saw of its chromosomes. It stands beside CoGA's calls and changes none; whether
    to transfer the embryo stays the clinical report's decision."""

    # One per indication, in their order.
    results: List[PgtConcludedIndicationOut]
    chromosomes: PgtConcludedChromosomes
    note: Optional[str]
    # False: CoGA reads the embryo otherwise now than when it was concluded (``pgt_conclusion_rules``).
    current: bool
    updated_by: str
    updated_at: datetime


class PgtCombinedCallOut(BaseModel):
    """An embryo's calls at every indication read together, the worst winning: at risk at one
    of them, else uninformative (or not called) at one, else a carrier at one, else unaffected
    at all (the owner's decision B1 of 2026-12-17). Never unaffected unless every indication is.
    It sums the calls up; whether to transfer stays the clinical report's decision."""

    sample: str
    sex: Optional[str]
    # None: no indication called the embryo (the family has none, none has a ROI, or no
    # haplotypes were read).
    call: Optional[PgtRiskState]
    # The positions of the indications whose call it is: each one at risk, uninformative or not
    # called, or a carrier; every indication for unaffected.
    indications: List[int]
    # The analyst's conclusion of the embryo; None: none was made.
    conclusion: Optional[PgtEmbryoConclusionOut]


class PgtPipelineHaplotypeOut(BaseModel):
    """One haplotype of the affected parent, by the pipeline's own name for it, and how many
    sites it shares with the index's affected and normal haplotypes; None for a count the
    pipeline's table does not give as a number."""

    haplotype: str
    affected: Optional[int]
    normal: Optional[int]


class PgtPipelineReadingOut(BaseModel):
    """The PGT pipeline's own reading of which haplotype of the affected parent carries the
    disease, as its files state it: evidence beside the calls, which do not read it. It is read
    from the same phased genotypes as CoGA's, and its haplotype names are not matched to CoGA's
    homologs."""

    # The parent, as the pipeline names its files; None when they name none.
    parent: Optional[str]
    haplotypes: List[PgtPipelineHaplotypeOut]
    conclusion: Optional[str]


class PgtSegmentCallerOut(BaseModel):
    """What the gain and loss calls of an embryo were made with, of one caller whose segments it has
    (``segment_calls.segment_calls_record``): the limits of what was called."""

    source: str
    # A gain is called above ``gain_log2`` and a loss below ``loss_log2`` (the segment's log2 ratio less
    # the level its copies are expected to read at) from ``min_length_kb`` on, each bound with the QC
    # profile it came from.
    gain_log2: float
    loss_log2: float
    min_length_kb: float
    bound_profiles: Dict[str, str]
    # From about which percentage of the cells a gain, or a loss, of one copy beside two is called:
    # calculated from the bounds, without noise. None where the bound calls it in no share of them.
    gain_mosaic_percent: Optional[int]
    loss_mosaic_percent: Optional[int]
    # As chrY's own segments read: None for a caller that compares an embryo with its own sex, and for
    # an embryo whose segments hold no chrY.
    karyotype: Optional[Literal["XX", "XY"]]
    # Of 1 to 22, X and Y, those no call could be made on.
    unread_chromosomes: List[str]


class PgtSegmentCallOut(BaseModel):
    """One caller's call of a gain or a loss, as its structural variant holds it."""

    source: str
    start: int
    end: int
    log2_ratio: float
    # The level the segment's ratio was read against: 0, or -1 for a male's one copy.
    expected_log2: float
    iscn: Optional[str]


class PgtCopyNumberChangeOut(BaseModel):
    """A large gain or loss of an embryo, with the call of each caller that calls it."""

    chr: str
    change: CopyChange
    calls: List[PgtSegmentCallOut]


class PgtEmbryoCopyNumberOut(BaseModel):
    """An embryo's gains and losses. No change says that none was called within the callers' limits,
    never that the chromosomes are normal; without a caller there is no copy-number data at all."""

    sample: str
    callers: List[PgtSegmentCallerOut]
    changes: List[PgtCopyNumberChangeOut]
    # The other gains and losses called: a large one that was segmented in pieces is among them.
    shorter_calls: int


class PgtCopyNumberOut(BaseModel):
    """Each embryo's gains and losses longer than ``longer_than`` bases, with the number of the others
    (``services/pgt_copy_number.py``). It gives no verdict, and the combined call does not read it."""

    longer_than: int
    # One per embryo, in the order of ``PgtAnalysisOut.combined``.
    embryos: List[PgtEmbryoCopyNumberOut]


class PgtAnalysisOut(BaseModel):
    """The PGT analysis: each indication's calls, in their order, each embryo's calls at them read
    together, and each embryo's large gains and losses."""

    indications: List[PgtIndicationOut]
    # One per embryo, in the order of ``PgtIndicationOut.embryos``.
    combined: List[PgtCombinedCallOut]
    copy_number: Union[PgtCopyNumberOut, Unavailable]
    # None when the haplotypes' import held none (a run with a sibling as its index writes none).
    pipeline_reading: Optional[PgtPipelineReadingOut]
    inputs: PgtInputsOut
    rules: PgtRulesOut


class PgtResultChoiceOut(BaseModel):
    """A genetic result an analyst may conclude, and whether it needs a note that says why."""

    result: PgtConcludedResult
    needs_note: bool


class PgtChromosomesChoiceOut(BaseModel):
    """What an analyst may conclude of the chromosomes, and whether it needs a note."""

    chromosomes: PgtConcludedChromosomes
    needs_note: bool


class PgtIndicationChoicesOut(BaseModel):
    position: int
    results: List[PgtResultChoiceOut]


class PgtConclusionChoicesOut(BaseModel):
    """What an analyst may conclude of one embryo as CoGA reads it now (``services/pgt_conclusion_rules.py``)."""

    sample: str
    # A digest of that reading: a save sends it, and is refused when CoGA reads the embryo otherwise by then.
    reading: str
    indications: List[PgtIndicationChoicesOut]
    chromosomes: List[PgtChromosomesChoiceOut]


class ServedPgtAnalysisOut(PgtAnalysisOut):
    """The PGT analysis as ``GET /families/{family_id}/pgt-analysis`` serves it, with the state of the
    haplotype blocks it was read from (``haplotype_view_service.haplotype_blocks_state``) and what may be
    concluded of each embryo. The signed record does not hold these: each indication's ``blocks_digest`` names
    the blocks it read."""

    # As ``HaplotypeResponse.blocks_version``: the haplotype tracks show this answer on blocks of the
    # same version alone. None: the family has no assembly, so no blocks.
    blocks_version: Optional[str]
    # A relative of unknown degree is not read on these blocks yet, so the calls may change: the pages
    # say so and ask again.
    relatives_unread: bool
    # One per embryo, in the order of ``combined``.
    conclusion_choices: List[PgtConclusionChoicesOut]
