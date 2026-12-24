"""Sample-integrity / pedigree-concordance QC (pure core).

In a pedigree-driven pipeline the worst silent failure is a sample swap or a
mislabelled relationship: the variants are real but attributed to the wrong
person, so inheritance reasoning is quietly wrong. This module runs three
reference-free checks that catch that before interpretation:

  * Sex concordance -- genotype-inferred sex (chrX heterozygosity) vs the
    recorded sex; for a sample without chrX genotypes, the sex the pipeline's
    ngs-bits read off its chrY/chrX read ratio.
  * Relatedness concordance -- KING-robust kinship + IBS0 between sample pairs
    vs the relationship the pedigree records of them (``pedigree_relationships``).
  * Mendelian error rate -- parent-child / trio transmission consistency.

All inputs are pre-parsed genotype arrays; there is no I/O here so the maths is
unit-testable. The loader and pedigree resolution live in the service layer.

Genotypes are ``tuple[int, int]`` allele-index pairs (e.g. ``(0, 1)``); ``None``
marks a missing / unusable call at that site. Arrays for different samples are
aligned by index (same site at the same position in every sample's list).
"""

from __future__ import annotations

import statistics
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Literal, TypeVar

from .contamination_estimate import ContaminationEstimate
from .nipt_analysis import MIN_FETAL_SEX_SITES
from .pedigree_relationships import SAME_INDIVIDUAL_RELATION, pedigree_relationships, sample_pairs
from .pgt_haplotype_blocks import normalize_sex
from .same_individual import person_of

Genotype = tuple[int, int]
Status = Literal["pass", "warn", "fail", "skip"]

# The status of a check that always reaches a verdict: never "skip".
Verdict = Literal["pass", "warn", "fail"]

# --- Relatedness (KING-robust) thresholds -----------------------------------
# Standard KING kinship cut-points (Manichaikul et al. 2010): duplicate ~0.5,
# first-degree ~0.25, second-degree ~0.125, third-degree ~0.0625. They are
# genome-wide expectations, so the genotypes are a sample of sites across every
# autosome (sample_integrity_service). Siblings share 0, 1 or 2 haplotypes in
# blocks tens of Mb long: over the genome their kinship stays near 0.25 (about
# 0.19-0.31, Visscher et al. 2006), over a few blocks it can reach either
# neighbouring band. Further relatives share fewer blocks of about that length:
# their kinship spreads nearly as widely around a smaller expectation, and the
# bands lie closer together, so a second-degree pair can read third degree or,
# seldom, first degree, and a third-degree pair can read unrelated. With few
# shared sites the estimate itself spreads as much again. The grading of a
# recorded relationship allows for it (``_GRADING``).
MIN_RELATEDNESS_SITES = 1_000
KINSHIP_DUPLICATE = 0.354
KINSHIP_FIRST_DEGREE = 0.177
KINSHIP_SECOND_DEGREE = 0.0884
KINSHIP_THIRD_DEGREE = 0.0442
# Within first-degree, parent and child share an allele at every site, so their
# IBS0 is genotype error alone. Full siblings share no haplotype over about a
# quarter of the genome, and there they are opposite homozygotes as often as two
# unrelated people are on the same sites: their IBS0 is about a quarter of an
# unrelated pair's, which the allele frequencies of the callset's sites set. The
# family's co-parents are that unrelated pair, so a first-degree pair reads as
# parent-child when its IBS0 is below an eighth of theirs, half the siblings'
# expectation. With no co-parent pair read as unrelated (one parent, or
# consanguineous parents) the fixed cut applies. A sibling pair below the cut reads
# as parent-child, which a recorded sibling pair accepts as first degree.
IBS0_PARENT_CHILD_SHARE_OF_UNRELATED = 0.125
IBS0_PARENT_CHILD_MAX = 0.008
# A genotype the caller is less sure of than this (GQ, phred-scaled: 20 is 99%)
# reads as a no-call in every genotype check. Unfiltered, a raw joint callset's
# low-depth homozygous calls can make a parent and child opposite homozygotes at
# close to 1% of the sites, near the IBS0 of siblings. A callset without GQ
# (imputed GLIMPSE2, Mutect2) is read as called.
MIN_GENOTYPE_QUALITY = 20

# --- Sex inference (chrX heterozygosity) ------------------------------------
MIN_X_SITES = 200
MALE_MAX_X_HET = 0.05  # hemizygous males call almost no X heterozygotes
FEMALE_MIN_X_HET = 0.15

# --- Mendelian error rate ----------------------------------------------------
MIN_MENDEL_SITES = 200
MENDEL_WARN_RATE = 0.02
MENDEL_FAIL_RATE = 0.05

# --- NIPT paternity (the father's alleles in the plasma) --------------------
# Read at the autosomal sites where the father carries an allele and the mother does not,
# with enough plasma depth that a transmitted allele could not be missed
# (nipt_analysis.paternal_transmission_evidence). The fetus inherits every allele its
# father is homozygous for, and half of his het ones: the true father's homozygous alleles
# are all seen but a few coverage dropouts, another man's far from all, and his het ones
# well under half. Each kind is graded on its own: pooled, the share of a wrong paternal
# file's alleles absent can stay under a single warning.
MIN_PATERNITY_HOM_ALT_SITES = 20
MIN_PATERNITY_HET_SITES = 50
PATERNITY_HOM_ALT_PASS_RATE = 0.90
PATERNITY_HOM_ALT_FAIL_RATE = 0.80
PATERNITY_HET_PASS_RANGE = (0.35, 0.65)
PATERNITY_HET_FAIL_RANGE = (0.25, 0.75)

# --- NIPT category-distribution QC ------------------------------------------
# De novo (category 1) is rare; an excess flags artifacts or contamination.
NIPT_DENOVO_WARN_RATE = 0.05
NIPT_DENOVO_FAIL_RATE = 0.15
# A true mother transmits each maternal-het allele to the fetus ~50% of the time
# (categories 3+4 inherited vs 2 not inherited). Gross deviation flags the wrong
# mother / a sample issue; cfDNA detection biases keep the tolerance wide.
MIN_MATERNAL_TRANSMISSION_SITES = 20
MATERNAL_TRANSMISSION_WARN_DELTA = 0.15
MATERNAL_TRANSMISSION_FAIL_DELTA = 0.30


@dataclass(slots=True)
class SexCheck:
    sample_id: str
    recorded_sex: str
    inferred_sex: str  # "male" | "female" | "indeterminate"
    x_het_rate: float | None
    x_sites: int
    status: Status
    message: str


@dataclass(frozen=True, slots=True)
class ReadSexCall:
    """The sex the pipeline's ngs-bits ``SampleGender`` read off a sample's chrY/chrX read
    ratio (``samples.metadata.sequencing_qc.sex_check``, from a package's ``qc`` dataset).

    The sex check reads it only for a sample without chrX genotypes: an imputed PGT callset
    (GLIMPSE2) holds the autosomes alone.
    """

    inferred_sex: str  # "male" | "female" | "indeterminate"
    reads_chry: int | None = None
    reads_chrx: int | None = None
    ratio_chry_chrx: float | None = None


# How close two samples are by their kinship alone, on KING's cut-points.
KinshipDegree = Literal["duplicate", "first-degree", "second-degree", "third-degree", "unrelated"]


@dataclass(slots=True)
class PipelineKinship:
    """The PGT pipeline's own KING estimate of a pair (``pipeline_kinship``), which no check
    judges: ``note`` says so when it places the pair in another degree than CoGA does."""

    kinship: float
    ibs0_rate: float | None
    sites: int | None
    degree: KinshipDegree
    note: str | None


@dataclass(slots=True)
class RelatednessCheck:
    sample_a: str
    sample_b: str
    expected_relationship: str
    inferred_relationship: str
    kinship: float
    ibs0_rate: float
    informative_sites: int
    status: Status
    message: str
    pipeline_kinship: PipelineKinship | None = None


@dataclass(slots=True)
class MendelianCheck:
    child: str
    parents: list[str]
    informative_sites: int
    mendel_errors: int
    mendel_rate: float
    status: Status
    message: str


@dataclass(slots=True)
class PaternityCheck:
    """NIPT paternity: whether the fetus inherited the father's alleles (no genotype
    relatedness; the fetus is not sequenced).

    His homozygous alleles must all be in the plasma (the fetus inherits one of each);
    his het ones half. A homozygous allele missing at a depth where it cannot be missed
    points at another father or a sample mixup.

    The totals below are worked out from the four counts, not stored: a signed record
    freezes the fields (``dataclasses.asdict``), so it holds the counts and no total.
    """

    father: str
    hom_alt_transmitted: int
    hom_alt_not_transmitted: int
    het_transmitted: int
    het_not_transmitted: int
    # Too few informative sites is a warning, not a skip (evaluate_paternity).
    status: Verdict
    message: str

    @property
    def transmitted_sites(self) -> int:
        """The sites where his allele is seen in the plasma, homozygous and het."""
        return self.hom_alt_transmitted + self.het_transmitted

    @property
    def informative_sites(self) -> int:
        return (
            self.hom_alt_transmitted
            + self.hom_alt_not_transmitted
            + self.het_transmitted
            + self.het_not_transmitted
        )


@dataclass(slots=True)
class FetalSexCheck:
    """NIPT fetal sex from paternal X transmission (cfDNA, no chrY needed)."""

    inferred_sex: str  # "female" | "male" | "indeterminate"
    x_transmitted: int
    x_not_transmitted: int
    informative_sites: int
    status: Status
    message: str


@dataclass(slots=True)
class NiptCategoryQc:
    """QC on the NIPT category distribution.

    De-novo (category 1) and paternal-absent (category 8) excess flag artifacts /
    non-paternity, and the maternal transmission rate (categories 3+4 inherited vs
    2 not inherited) should sit near 50% for the true mother.
    """

    denovo: int  # category 1
    paternal_absent: int  # category 8
    maternal_informative: int  # categories 2 + 3 + 4
    maternal_inherited: int  # categories 3 + 4
    maternal_inherited_rate: float
    status: Status
    message: str


# The five applications CoGA runs, each with a different input modality and a
# different set of meaningful integrity checks (see profile_for).
ApplicationKind = Literal["wgs", "pgt", "nipt", "cnipt", "couple", "single", "unknown"]


@dataclass(slots=True)
class QcProfile:
    application: ApplicationKind
    label: str
    summary: str
    run_sex: bool
    run_relatedness: bool
    run_mendelian: bool
    run_paternity: bool


@dataclass(slots=True)
class SampleIntegrityReport:
    overall_status: Status
    application: ApplicationKind = "unknown"
    application_label: str = ""
    application_summary: str = ""
    genotype_source: str | None = None
    sex_checks: list[SexCheck] = field(default_factory=list)
    relatedness_checks: list[RelatednessCheck] = field(default_factory=list)
    mendelian_checks: list[MendelianCheck] = field(default_factory=list)
    paternity_check: PaternityCheck | None = None
    fetal_sex_check: FetalSexCheck | None = None
    category_qc_check: NiptCategoryQc | None = None
    # Shown beside the checks and part of no status (``contamination_estimate``).
    contamination: list[ContaminationEstimate] = field(default_factory=list)
    autosomal_sites: int = 0
    notes: list[str] = field(default_factory=list)


@dataclass(slots=True)
class PedigreeSpec:
    """The pedigree's assertions, resolved from family metadata."""

    recorded_sex: dict[str, str]  # sample_id -> "male" | "female" | "unknown"
    # child -> {"father": id, "mother": id} (either parent may be absent)
    parents_of: dict[str, dict[str, str]]
    # sample_id -> its member role, lower-cased ("father", "embryo", ...)
    roles: dict[str, str] = field(default_factory=dict)
    # Pairs of samples of one person (the family's same-individual links).
    same_individual: list[tuple[str, str]] = field(default_factory=list)
    # Pairs of members related by an unknown degree (the family's ``relative`` links).
    relatives: list[tuple[str, str]] = field(default_factory=list)
    # The samples that are a maternal plasma (a monogenic or a conventional NIPT's, by their
    # assays): a mixture of the mother's and a fetus's DNA, which no genotype relatedness or
    # Mendelian check reads. Two plasmas of one woman, linked as the same individual, are one
    # person but no duplicate: each carries its own pregnancy's fetus.
    mixtures: frozenset[str] = frozenset()


_STATUS_RANK: dict[Status, int] = {"skip": 0, "pass": 1, "warn": 2, "fail": 3}


def _worst(statuses: list[Status]) -> Status:
    worst: Status = "skip"
    for status in statuses:
        if _STATUS_RANK[status] > _STATUS_RANK[worst]:
            worst = status
    return worst


def _overall_status(statuses: list[Status]) -> Status:
    """The Sample QC verdict: the worst of its checks, where a check that could not run
    ("skip") counts as a warning.

    A check that could not run confirmed nothing. Ranked below a pass, a sex check without
    chrX genotypes beside passing checks read "all checks passed", and that pass was frozen
    into the signed report. With no check at all, nothing ran: "skip".
    """
    if not statuses:
        return "skip"
    return _worst(["warn" if status == "skip" else status for status in statuses])


def _join_names(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _unchecked_sex_note(sample_ids: list[str]) -> str:
    """The fixed note naming the samples whose sex check could not run. Like every note,
    it is frozen into the signed report, so it holds the sample IDs and nothing else."""
    noun = "sample" if len(sample_ids) == 1 else "samples"
    return (
        f"Sex could not be checked for {noun} {_join_names(sample_ids)}. "
        "A check that could not run counts as a warning, not a pass."
    )


def _is_het(gt: Genotype) -> bool:
    return gt[0] != gt[1]


def _is_biallelic(gt: Genotype) -> bool:
    return gt[0] in (0, 1) and gt[1] in (0, 1)


# --- chrX heterozygosity → sex ----------------------------------------------

def x_heterozygosity(genotypes: list[Genotype | None]) -> tuple[float | None, int]:
    """(het_rate, n_called) over biallelic chrX sites."""
    called = 0
    het = 0
    for gt in genotypes:
        if gt is None or not _is_biallelic(gt):
            continue
        called += 1
        if _is_het(gt):
            het += 1
    if called == 0:
        return None, 0
    return het / called, called


def infer_sex(genotypes: list[Genotype | None]) -> tuple[str, float | None, int]:
    het_rate, n = x_heterozygosity(genotypes)
    if het_rate is None or n < MIN_X_SITES:
        return "indeterminate", het_rate, n
    if het_rate <= MALE_MAX_X_HET:
        return "male", het_rate, n
    if het_rate >= FEMALE_MIN_X_HET:
        return "female", het_rate, n
    return "indeterminate", het_rate, n


# --- KING-robust kinship + IBS0 ---------------------------------------------

def king_relatedness(
    a: list[Genotype | None], b: list[Genotype | None]
) -> tuple[float, float, int]:
    """KING-robust kinship and IBS0 rate over jointly-called biallelic sites.

    kinship = (N_het,het - 2*N_opposite-hom) / (N_het(a) + N_het(b)); duplicates
    ~0.5, first-degree ~0.25. IBS0 (opposite homozygotes) separates parent-child
    (~0) from full siblings within the first-degree band.
    """
    het_a = het_b = het_het = opp_hom = n = 0
    for ga, gb in zip(a, b):
        if ga is None or gb is None or not _is_biallelic(ga) or not _is_biallelic(gb):
            continue
        n += 1
        a_het, b_het = _is_het(ga), _is_het(gb)
        if a_het:
            het_a += 1
        if b_het:
            het_b += 1
        if a_het and b_het:
            het_het += 1
        elif not a_het and not b_het and ga[0] != gb[0]:
            opp_hom += 1
    if n == 0:
        return 0.0, 0.0, 0
    denom = het_a + het_b
    kinship = (het_het - 2 * opp_hom) / denom if denom else 0.0
    return kinship, opp_hom / n, n


def kinship_degree(kinship: float) -> KinshipDegree:
    if kinship > KINSHIP_DUPLICATE:
        return "duplicate"
    if kinship > KINSHIP_FIRST_DEGREE:
        return "first-degree"
    if kinship > KINSHIP_SECOND_DEGREE:
        return "second-degree"
    if kinship > KINSHIP_THIRD_DEGREE:
        return "third-degree"
    return "unrelated"


def classify_relatedness(
    kinship: float,
    ibs0_rate: float,
    n_sites: int,
    *,
    ibs0_parent_child_max: float = IBS0_PARENT_CHILD_MAX,
) -> str:
    if n_sites < MIN_RELATEDNESS_SITES:
        return "indeterminate"
    degree = kinship_degree(kinship)
    if degree == "first-degree":
        return "parent-child" if ibs0_rate < ibs0_parent_child_max else "sibling"
    return degree


# --- Mendelian consistency ---------------------------------------------------

# An allele, as an index (these genotypes) or as the allele itself (phased_marker_service).
Allele = TypeVar("Allele", int, str)


def mendelian_consistent(
    father: tuple[Allele, Allele], mother: tuple[Allele, Allele], child: tuple[Allele, Allele]
) -> bool:
    """Whether the child's genotype forms from one paternal and one maternal allele. False is a
    Mendelian inconsistency (an impossible transmission: a likely sample swap or wrong
    pedigree), distinct from an unknown parent of origin (both parents and the child
    heterozygous), which is consistent."""
    child_state = tuple(sorted(child))
    for paternal in father:
        for maternal in mother:
            if tuple(sorted((paternal, maternal))) == child_state:
                return True
    return False


def shares_allele(a: tuple[Allele, Allele], b: tuple[Allele, Allele]) -> bool:
    """Do two genotypes share at least one allele? A true parent and child always do; sharing
    none is a single-parent Mendelian inconsistency."""
    return bool({a[0], a[1]} & {b[0], b[1]})


def mendelian_stats(
    child: list[Genotype | None],
    father: list[Genotype | None] | None,
    mother: list[Genotype | None] | None,
) -> tuple[int, int]:
    """(informative_sites, mendel_errors) for a child against present parent(s).

    A trio site is informative when child and both present parents are called;
    an error is a transmission the parents cannot produce. With a single known
    parent the only detectable error is the child sharing no allele with it.
    """
    informative = errors = 0
    n = len(child)
    for i in range(n):
        c = child[i]
        if c is None:
            continue
        f = father[i] if father is not None and i < len(father) else None
        m = mother[i] if mother is not None and i < len(mother) else None
        if father is not None and mother is not None:
            if f is None or m is None:
                continue
            informative += 1
            if not mendelian_consistent(f, m, c):
                errors += 1
        else:
            parent = f if father is not None else m
            if parent is None:
                continue
            informative += 1
            if not shares_allele(parent, c):
                errors += 1
    return informative, errors


# --- Orchestration -----------------------------------------------------------

def _evaluate_sex(
    sample_id: str,
    recorded: str,
    x_gts: list[Genotype | None] | None,
    *,
    read_sex: ReadSexCall | None = None,
    embryo: bool = False,
) -> SexCheck:
    """One sample's sex check: its chrX genotypes against the recorded sex.

    The genotypes come first. Without a called chrX site the check compares the sex the
    pipeline's ngs-bits read off the sample's reads (``read_sex``) instead, when there is
    one; with neither it could not run ("skip").

    An embryo's sex is rarely known before it is tested, so its PED gives it sex 0: an embryo
    without a recorded sex passes with the sex its data indicate (``_unrecorded_embryo``,
    the owner's decision of 2026-11-18). Any other sample without one is a warning.
    """
    inferred, het_rate, n = infer_sex(x_gts) if x_gts else ("indeterminate", None, 0)
    if n == 0 and read_sex is not None:
        return _evaluate_read_sex(sample_id, recorded, read_sex, embryo=embryo)
    if not x_gts:
        return SexCheck(sample_id, recorded, "indeterminate", None, 0, "skip",
                        "No chrX genotypes available for sex inference.")
    rate_text = f"{het_rate:.1%} chrX het over {n} sites" if het_rate is not None else "no sites"
    if inferred == "indeterminate":
        return SexCheck(sample_id, recorded, inferred, het_rate, n, "warn",
                        f"Could not infer sex ({rate_text}).")
    if recorded == "unknown":
        if embryo:
            return _unrecorded_embryo(sample_id, inferred, f"genotypes indicate {inferred}", rate_text,
                                      het_rate=het_rate, sites=n)
        return SexCheck(sample_id, recorded, inferred, het_rate, n, "warn",
                        f"Sex not recorded; genotypes indicate {inferred} ({rate_text}).")
    if inferred == recorded:
        return SexCheck(sample_id, recorded, inferred, het_rate, n, "pass",
                        f"Genotype-inferred sex matches the record ({rate_text}).")
    return SexCheck(sample_id, recorded, inferred, het_rate, n, "fail",
                    f"Recorded {recorded} but genotypes indicate {inferred} "
                    f"({rate_text}) — possible sample swap or mislabel.")


def _unrecorded_embryo(
    sample_id: str,
    inferred: str,
    finding: str,
    evidence: str,
    *,
    het_rate: float | None = None,
    sites: int = 0,
) -> SexCheck:
    """The sex check of an embryo whose PED gives no sex: a pass that states the sex its
    data indicate (``finding``), with no record to confirm. A sex its data cannot read
    (``indeterminate``) stays a warning: the callers grade it before they reach this."""
    return SexCheck(sample_id, "unknown", inferred, het_rate, sites, "pass",
                    f"Embryo's sex not recorded; {finding} ({evidence}).")


def _with_finding(check: SexCheck, finding: str) -> SexCheck:
    """The sex check of an embryo with a large gain or loss on chrX or chrY: at least a warning,
    which adds ``finding`` to the message. The sex it reads stands."""
    return replace(check, status=_worst([check.status, "warn"]), message=f"{check.message} {finding}")


def _read_sex_evidence(call: ReadSexCall) -> str:
    """What a read-based sex check read, for its message: the pipeline's ngs-bits chrY/chrX
    read ratio and the reads behind it, as far as the pipeline gave them."""
    text = "ngs-bits chrY/chrX read ratio"
    if call.ratio_chry_chrx is not None:
        text += f" {call.ratio_chry_chrx:.4f}"
    reads = [
        f"{count:,} {chrom}"
        for count, chrom in ((call.reads_chry, "chrY"), (call.reads_chrx, "chrX"))
        if count is not None
    ]
    if reads:
        text += f", {' and '.join(reads)} reads"
    return f"{text}, from the pipeline; no chrX genotypes"


def _evaluate_read_sex(
    sample_id: str, recorded: str, call: ReadSexCall, *, embryo: bool
) -> SexCheck:
    """The sex check of a sample without chrX genotypes: the sex ngs-bits read off its
    chrY/chrX read ratio against the recorded sex, graded as the genotype check grades.

    The message says the sex was read from the reads, not the genotypes. An embryo without a
    recorded sex passes with the sex the reads indicate (``_evaluate_sex``).
    """
    inferred = call.inferred_sex
    evidence = _read_sex_evidence(call)
    if inferred == "indeterminate":
        return SexCheck(sample_id, recorded, inferred, None, 0, "warn",
                        f"Could not infer sex from the reads ({evidence}).")
    if recorded == "unknown":
        if embryo:
            return _unrecorded_embryo(sample_id, inferred, f"the reads indicate {inferred}", evidence)
        return SexCheck(sample_id, recorded, inferred, None, 0, "warn",
                        f"Sex not recorded; the reads indicate {inferred} ({evidence}).")
    if inferred == recorded:
        return SexCheck(sample_id, recorded, inferred, None, 0, "pass",
                        f"Read-inferred sex matches the record ({evidence}).")
    return SexCheck(sample_id, recorded, inferred, None, 0, "fail",
                    f"Recorded {recorded} but the reads indicate {inferred} "
                    f"({evidence}) — possible sample swap or mislabel.")


@dataclass(frozen=True, slots=True)
class Ibs0Cut:
    """The IBS0 below which a first-degree pair reads as parent-child, and the co-parents'
    IBS0 it is a share of (None: the fixed cut)."""

    parent_child_max: float = IBS0_PARENT_CHILD_MAX
    unrelated_ibs0: float | None = None

    def describe(self) -> str:
        """The cut, as a pair's message gives it beside the pair's IBS0."""
        if self.unrelated_ibs0 is None:
            return f"parent-child below {self.parent_child_max:.2%}"
        return (
            f"parent-child below {self.parent_child_max:.2%}, an eighth of the parents' "
            f"{self.unrelated_ibs0:.2%}"
        )


PairStats = tuple[float, float, int]  # king_relatedness: (kinship, IBS0 rate, sites)


def ibs0_parent_child_cut(
    stats: Mapping[tuple[str, str], PairStats], coparent_pairs: set[tuple[str, str]]
) -> Ibs0Cut:
    """The family's parent-child IBS0 cut: an eighth of the IBS0 of its co-parents read as
    unrelated (the median, with more than one such pair), else the fixed cut."""
    unrelated = [
        ibs0
        for pair in sorted(coparent_pairs)
        if pair in stats
        for kinship, ibs0, n in (stats[pair],)
        if ibs0 > 0 and classify_relatedness(kinship, ibs0, n) == "unrelated"
    ]
    if not unrelated:
        return Ibs0Cut()
    baseline = statistics.median(unrelated)
    return Ibs0Cut(baseline * IBS0_PARENT_CHILD_SHARE_OF_UNRELATED, baseline)


def _relationship_check(
    a: str,
    b: str,
    expected: str,
    stats: PairStats,
    cut: Ibs0Cut,
    *,
    coparents: bool = False,
) -> RelatednessCheck:
    kinship, ibs0, n = stats
    inferred = classify_relatedness(kinship, ibs0, n, ibs0_parent_child_max=cut.parent_child_max)
    # The cut decides only between the two first-degree readings: those give it.
    told_apart = f" ({cut.describe()})" if inferred in _FIRST_DEGREE else ""
    metrics = f"kinship {kinship:.3f}, IBS0 {ibs0:.2%}{told_apart}, {n} sites"
    status, message = _relationship_status(expected, inferred, n, metrics, coparents=coparents)
    return RelatednessCheck(a, b, expected, inferred, kinship, ibs0, n, status, message)


# A first-degree observation covers both parent-child and sibling.
_FIRST_DEGREE = frozenset({"parent-child", "sibling"})


@dataclass(frozen=True, slots=True)
class _Grading:
    """How the reading of a pair is graded against one recorded relationship: the readings that
    pass, those that warn, and the sentence of each outcome, which holds the reading as
    ``{inferred}`` and the figures as ``{metrics}``. Any other reading fails."""

    passes: frozenset[str]
    passed: str
    failed: str
    warns: frozenset[str] = frozenset()
    warned: str = ""

    def grade(self, inferred: str) -> tuple[Status, str]:
        if inferred in self.passes:
            return "pass", self.passed
        if inferred in self.warns:
            return "warn", self.warned
        return "fail", self.failed


_SECOND_DEGREE = "Recorded second-degree relatives (grandparent, half-sibling, aunt or uncle) but genotypes look"
_THIRD_DEGREE = "Recorded third-degree relatives (first cousin, great-grandparent) but genotypes look"
_DISTANT = "Recorded relatives beyond the third degree but genotypes look"
_WRONG_PERSON = "possible sample swap or wrong pedigree."

# The grading per recorded relationship (``pedigree_relationships``). Which blocks two
# relatives inherited, and how many sites they share, move a true pair's reading out of its
# own band now and then (the comment on the cut-points). So a recorded second-degree pair
# passes on a third-degree reading too, and warns on a sibling reading: few true pairs give
# it, and a pair the pedigree holds for second degree though its recorded lines add up to
# more (half-siblings whose other parents are related) gives it often. An unrelated reading
# hardly any true second-degree pair gives, and only on few shared sites, so it fails. A
# third-degree pair is not told from an unrelated one: it passes on its own band and the one
# above, and an unrelated reading warns that the relationship is not confirmed. A pair beyond
# the third degree is expected in the third-degree band or the unrelated one: a second-degree
# reading warns.
_GRADING: dict[str, _Grading] = {
    "parent-child": _Grading(
        passes=frozenset({"parent-child"}),
        passed="Confirmed parent-child ({metrics}).",
        failed="Recorded parent-child but genotypes look {inferred} ({metrics}) — possible sample swap or wrong parent.",
    ),
    "sibling": _Grading(
        passes=_FIRST_DEGREE,
        passed="Consistent with full siblings ({metrics}).",
        failed="Recorded siblings but genotypes look {inferred} ({metrics}).",
    ),
    SAME_INDIVIDUAL_RELATION: _Grading(
        passes=frozenset({"duplicate"}),
        passed="Confirmed the same individual ({metrics}).",
        failed="Recorded as the same individual but genotypes look {inferred} ({metrics}) — possible sample swap.",
    ),
    "second-degree": _Grading(
        passes=frozenset({"second-degree", "third-degree"}),
        passed="Consistent with second-degree relatives — looks {inferred} ({metrics}).",
        warns=frozenset({"sibling"}),
        warned=f"{_SECOND_DEGREE} {{inferred}} ({{metrics}}) — closer than the second degree; check the pedigree.",
        failed=f"{_SECOND_DEGREE} {{inferred}} ({{metrics}}) — {_WRONG_PERSON}",
    ),
    "third-degree": _Grading(
        passes=frozenset({"third-degree", "second-degree"}),
        passed="Consistent with third-degree relatives — looks {inferred} ({metrics}).",
        warns=frozenset({"unrelated"}),
        warned=(
            f"{_THIRD_DEGREE} {{inferred}} ({{metrics}}) — a third-degree pair can share this little; "
            "the relationship is not confirmed."
        ),
        failed=f"{_THIRD_DEGREE} {{inferred}} ({{metrics}}) — {_WRONG_PERSON}",
    ),
    "distant": _Grading(
        passes=frozenset({"third-degree", "unrelated"}),
        passed="Consistent with relatives beyond the third degree — looks {inferred} ({metrics}).",
        warns=frozenset({"second-degree"}),
        warned=f"{_DISTANT} {{inferred}} ({{metrics}}) — closer than recorded; check the pedigree.",
        failed=f"{_DISTANT} {{inferred}} ({{metrics}}) — {_WRONG_PERSON}",
    ),
    "relative": _Grading(
        passes=_FIRST_DEGREE | {"second-degree", "third-degree"},
        passed="Consistent with relatives of unknown degree — looks {inferred} ({metrics}).",
        warns=frozenset({"unrelated"}),
        warned=(
            "Recorded as relatives of unknown degree but genotypes look {inferred} ({metrics}) — "
            "a distant relative, or a possible sample swap."
        ),
        failed=(
            "Recorded as relatives of unknown degree but genotypes look {inferred} ({metrics}) — "
            "possible sample duplication or swap."
        ),
    ),
    "possibly-related": _Grading(
        passes=_FIRST_DEGREE | {"second-degree", "third-degree", "unrelated"},
        passed="Related through a link of unknown degree, no relationship expected — looks {inferred} ({metrics}).",
        failed=(
            "Related through a link of unknown degree but genotypes look {inferred} ({metrics}) — "
            "possible sample duplication or swap."
        ),
    ),
    "unrelated": _Grading(
        passes=frozenset({"unrelated"}),
        passed="Unrelated, as expected ({metrics}).",
        warns=frozenset({"third-degree", "second-degree"}),
        warned="Unexpected relatedness — looks {inferred} ({metrics}).",
        failed="Recorded unrelated but genotypes look {inferred} ({metrics}) — possible duplicate or swap.",
    ),
}
# Two parents of one child the pedigree expects unrelated: their reading is about consanguinity.
_UNRELATED_COPARENTS = _Grading(
    passes=frozenset({"unrelated"}),
    passed="Parents look unrelated ({metrics}); distant consanguinity can read the same.",
    warns=frozenset({"third-degree", "second-degree"}),
    warned="Parents look {inferred} — possible consanguinity ({metrics}).",
    failed="Parents look {inferred} ({metrics}) — consanguinity or a sample duplication.",
)


def _relationship_status(
    expected: str, inferred: str, n: int, metrics: str, *, coparents: bool = False
) -> tuple[Status, str]:
    """The status and message of a pair read as ``inferred`` where the pedigree expects
    ``expected``. ``coparents``: the pair are two parents of one child, expected unrelated."""
    if inferred == "indeterminate" or n < MIN_RELATEDNESS_SITES:
        return "warn", f"Too few shared sites to assess relatedness ({metrics})."
    status, sentence = (_UNRELATED_COPARENTS if coparents else _GRADING[expected]).grade(inferred)
    return status, sentence.format(inferred=inferred, metrics=metrics)


def _mendelian_check(
    child: str,
    parents: dict[str, str],
    autosomal: dict[str, list[Genotype | None]],
) -> MendelianCheck | None:
    # The recorded parents who have genotypes.
    parent_ids = [parent for parent in parents.values() if parent in autosomal]
    if not parent_ids:
        return None
    father, mother = (autosomal.get(parents.get(role, "")) for role in ("father", "mother"))
    informative, errors = mendelian_stats(autosomal.get(child, []), father, mother)
    rate = errors / informative if informative else 0.0
    metrics = f"{errors}/{informative} sites ({rate:.2%})"
    if informative < MIN_MENDEL_SITES:
        status: Status = "warn"
        message = f"Too few informative sites for a reliable estimate ({metrics})."
    elif rate >= MENDEL_FAIL_RATE:
        status = "fail"
        message = f"High Mendelian-error rate {metrics} — likely swap or wrong parent."
    elif rate >= MENDEL_WARN_RATE:
        status = "warn"
        message = f"Elevated Mendelian-error rate {metrics}."
    else:
        status = "pass"
        message = f"Mendelian-error rate within tolerance ({metrics})."
    return MendelianCheck(child, parent_ids, informative, errors, rate, status, message)


def identity_pairs(spec: PedigreeSpec, samples: Iterable[str]) -> list[tuple[str, str]]:
    """The pairs of ``samples`` that are two samples of one person (``spec.same_individual``),
    neither a maternal plasma (``spec.mixtures``), each in sorted order. Their genotypes are
    expected identical, and compared, whatever the application: a profile that reads no
    relatedness (one person sampled twice is a single) still assesses them, so a swapped second
    sample fails, and one that cannot be compared gates the sign-out
    (``report_signout_service._unverifiable_swap_checks``)."""
    person = person_of(spec.same_individual)
    linked = [sample for sample in samples if sample in person and sample not in spec.mixtures]
    return [(a, b) for a, b in sample_pairs(linked) if person[a] == person[b]]


def sampled_parents(spec: PedigreeSpec, samples: Collection[str]) -> dict[str, dict[str, str]]:
    """Of each of ``samples`` whose parents the pedigree records, by role the sample its genotypes
    are read against: the parent's own, or, where that is not among ``samples``, another of the same
    person's. The parents are the person's, whichever of its samples records them. ``samples`` holds
    no mixture (``spec.mixtures``: a maternal plasma is no parent's genotypes)."""
    person = person_of(spec.same_individual)
    of_person: dict[str, list[str]] = {}
    for sample in samples:
        of_person.setdefault(person.get(sample, sample), []).append(sample)
    recorded: dict[str, dict[str, str]] = {}
    for child, parents in spec.parents_of.items():
        held = recorded.setdefault(person.get(child, child), {})
        for role, parent in parents.items():
            if parent not in spec.mixtures:
                held.setdefault(role, parent)

    def read_from(parent: str) -> str | None:
        return parent if parent in samples else next(iter(of_person.get(person.get(parent, parent), ())), None)

    found = {
        sample: {
            role: read
            for role, parent in recorded.get(person.get(sample, sample), {}).items()
            if (read := read_from(parent)) is not None
        }
        for sample in samples
    }
    return {sample: parents for sample, parents in found.items() if parents}


def reads_relatedness(profile: QcProfile, spec: PedigreeSpec, samples: Iterable[str]) -> bool:
    """Whether the QC of ``samples`` reads relatedness from the genotypes: the profile's
    relatedness or Mendelian checks, or two samples of one person to compare
    (``identity_pairs``)."""
    return profile.run_relatedness or profile.run_mendelian or bool(identity_pairs(spec, samples))


# --- Application profiles ----------------------------------------------------

def resolve_application(
    *,
    analysis_types: Iterable[str],
    roles: dict[str, str],
    parents_of: dict[str, dict[str, str]],
    related: Collection[tuple[str, str]],
    person_count: int,
) -> ApplicationKind:
    """Infer the application from the analysis types of the analyses the QC is run for and the
    family's shape.

    Only monogenic and conventional NIPT are read from the analysis types; the rest from
    structure (the input files / pedigree the family was built from), per CoGA's design. A QC run
    for a monogenic and a conventional NIPT together (a family that holds one of each, read whole)
    gets the monogenic NIPT's checks, of its pregnancy: the conventional NIPT adds none (its
    profile runs no check). The QC of one pregnancy's NIPT is that analysis's alone
    (``sample_integrity_service.get_family_sample_integrity_qc``). ``person_count`` counts people,
    not samples: two samples of one person (a same-individual link) are one, so one person
    sampled twice is a single, and a couple with a partner sampled twice a couple. ``related``
    holds the pairs of two of the people checked that the pedigree relates
    (``pedigree_relationships``).
    """
    types = {str(value).strip().lower() for value in analysis_types}
    if "monogenic_nipt" in types:
        return "nipt"
    if "conventional_nipt" in types:
        return "cnipt"
    if any((role or "").strip().lower() == "embryo" for role in roles.values()):
        return "pgt"
    if person_count <= 1:
        return "single"
    # A carrier couple (BEGECS): two people the pedigree does not relate, in a family without
    # a parent-child edge. A link of unknown degree relates them where it joins the two, or
    # each of them to the same member: the relatedness check expects no such pair unrelated.
    if person_count == 2 and not parents_of and not related:
        return "couple"
    if parents_of:
        return "wgs"
    return "unknown"


_PROFILES: dict[ApplicationKind, QcProfile] = {
    "wgs": QcProfile(
        "wgs", "Family with parents",
        "Full pedigree QC on the SNV call set: sex concordance, relatedness vs the "
        "pedigree, and the Mendelian-error rate for parent-child pairs.",
        run_sex=True, run_relatedness=True, run_mendelian=True,
        run_paternity=False,
    ),
    "pgt": QcProfile(
        "pgt", "Shallow-WGS PGT (imputed)",
        "Embryo integrity from imputed genotypes: each embryo's sex, and that every "
        "embryo is a true first-degree child of both parents (no sample switch).",
        run_sex=True, run_relatedness=True, run_mendelian=True,
        run_paternity=False,
    ),
    # The per-member sex check is off here; the service sexes the father and the cfDNA
    # sample itself (extra_sex_checks), which is why the summary still names it.
    "nipt": QcProfile(
        "nipt", "Monogenic NIPT (cfDNA)",
        "cfDNA integrity from the NIPT analysis: paternity is confirmed from the father's "
        "alleles in the plasma (all of his homozygous ones expected, about half of his "
        "heterozygous ones), which excludes a sample mixup; "
        "fetal sex is read from paternal-X transmission (no chrY needed); and the "
        "category distribution is checked (de-novo excess, ~50% maternal transmission). "
        "Parent sex is checked from chrX zygosity for the father and for the cfDNA "
        "sample, which reads as the mother because maternal DNA dominates the plasma. "
        "Genotype relatedness and Mendelian errors do not apply to a maternal/fetal "
        "mixture.",
        run_sex=False, run_relatedness=False, run_mendelian=False,
        run_paternity=True,
    ),
    # A conventional NIPT's maternal plasma (owner decision of 2026-11-19): ccnv's output
    # holds no genotypes, and there is no recorded sex to check. As for a PGT embryo, the
    # fetal sex is known only from the analysis: ccnv's call, in the cNIPT result.
    "cnipt": QcProfile(
        "cnipt", "Conventional NIPT (maternal plasma)",
        "No genotype check. The maternal plasma's copy number (ccnv) holds no genotypes, "
        "and the fetal sex is known only from the analysis, as an embryo's is in PGT: "
        "ccnv's call, in the cNIPT result.",
        run_sex=False, run_relatedness=False, run_mendelian=False,
        run_paternity=False,
    ),
    "couple": QcProfile(
        "couple", "Carrier couple (BEGECS)",
        "Sex concordance for each partner. The couple is expected to be unrelated, "
        "which is confirmed (or flagged if they are not).",
        run_sex=True, run_relatedness=True, run_mendelian=False,
        run_paternity=False,
    ),
    "single": QcProfile(
        "single", "Single sample (targeted)",
        "Sex concordance. One person has no relatedness or Mendelian context; two samples "
        "of that person, linked as the same individual, are compared and expected identical.",
        run_sex=True, run_relatedness=False, run_mendelian=False,
        run_paternity=False,
    ),
    "unknown": QcProfile(
        "unknown", "Family",
        "Sex concordance, relatedness and Mendelian-error rate where the data allows.",
        run_sex=True, run_relatedness=True, run_mendelian=True,
        run_paternity=False,
    ),
}


def profile_for(application: ApplicationKind) -> QcProfile:
    return _PROFILES.get(application, _PROFILES["unknown"])


def paternity_unverifiable(*, hom_alt_informative: int, het_informative: int) -> bool:
    """Too few paternal-informative sites of both kinds for a paternity verdict."""
    return hom_alt_informative < MIN_PATERNITY_HOM_ALT_SITES and het_informative < MIN_PATERNITY_HET_SITES


def evaluate_paternity(
    father: str,
    *,
    hom_alt_transmitted: int,
    hom_alt_not_transmitted: int,
    het_transmitted: int,
    het_not_transmitted: int,
    without_plasma_depth: int = 0,
) -> PaternityCheck:
    """Paternity from the father's alleles in the plasma (see the constants above): his
    homozygous alleles must all be seen (90% passes, under 80% fails), his het ones half
    (35-65% passes, outside 25-75% fails). Too few sites of both kinds warns, and names
    ``without_plasma_depth``, his alleles left out because the plasma's depth there is not
    known. The message says which way the rates miss: too few of his alleles seen points
    to another father, too many of his het ones to his own DNA in the plasma."""
    hom_informative = hom_alt_transmitted + hom_alt_not_transmitted
    het_informative = het_transmitted + het_not_transmitted
    # Each kind's verdict, and whether its rate lies below or above what one fetus shows.
    graded: list[tuple[Verdict, Literal["low", "high"] | None]] = []
    findings: list[str] = []
    if hom_informative >= MIN_PATERNITY_HOM_ALT_SITES:
        rate = hom_alt_transmitted / hom_informative
        findings.append(
            f"{hom_alt_transmitted} of {hom_informative} ({rate:.1%}) of his homozygous alleles seen (all expected)"
        )
        if rate < PATERNITY_HOM_ALT_FAIL_RATE:
            graded.append(("fail", "low"))
        elif rate < PATERNITY_HOM_ALT_PASS_RATE:
            graded.append(("warn", "low"))
        else:
            graded.append(("pass", None))
    if het_informative >= MIN_PATERNITY_HET_SITES:
        rate = het_transmitted / het_informative
        findings.append(f"{het_transmitted} of {het_informative} ({rate:.1%}) of his het alleles seen (half expected)")
        low_pass, high_pass = PATERNITY_HET_PASS_RANGE
        low_fail, high_fail = PATERNITY_HET_FAIL_RANGE
        if rate < low_fail:
            graded.append(("fail", "low"))
        elif rate > high_fail:
            graded.append(("fail", "high"))
        elif rate < low_pass:
            graded.append(("warn", "low"))
        elif rate > high_pass:
            graded.append(("warn", "high"))
        else:
            graded.append(("pass", None))
    check = PaternityCheck(
        father=father,
        hom_alt_transmitted=hom_alt_transmitted,
        hom_alt_not_transmitted=hom_alt_not_transmitted,
        het_transmitted=het_transmitted,
        het_not_transmitted=het_not_transmitted,
        status="warn",
        message="",
    )
    if not graded or paternity_unverifiable(hom_alt_informative=hom_informative, het_informative=het_informative):
        check.message = (
            f"Too few paternal-informative sites ({hom_informative} homozygous, {het_informative} het) "
            "to assess paternity."
        )
        if without_plasma_depth:
            check.message += (
                f" The plasma's depth is not known at {without_plasma_depth} of the father's sites "
                "(no per-target coverage there, or a call without its depth), so whether the fetus "
                "inherited his allele there cannot be counted."
            )
        return check
    check.status = max((verdict for verdict, _side in graded), key=_STATUS_RANK.__getitem__)
    sides = {side for verdict, side in graded if verdict == check.status and side is not None}
    check.message = _paternity_message(check.status, sides, "; ".join(findings))
    return check


def _paternity_message(status: Verdict, sides: set[Literal["low", "high"]], metrics: str) -> str:
    """The paternity verdict in words, by which way the worst rates miss what one fetus of
    the father shows (``sides``)."""
    if status == "pass":
        return f"Paternity supported ({metrics})."
    if status == "warn":
        if sides == {"low"}:
            return f"Fewer of the father's alleles in the plasma than expected ({metrics}); check the samples."
        if sides == {"high"}:
            return f"More of the father's het alleles in the plasma than expected ({metrics}); check the samples."
        return f"Paternal transmission off its expectation ({metrics}); check the samples."
    if sides == {"low"}:
        return (
            f"The father's alleles are largely absent from the plasma ({metrics}): another father, "
            "or a sample or file mixup."
        )
    if sides == {"high"}:
        return (
            f"More of the father's het alleles are in the plasma than one fetus inherits ({metrics}): "
            "his own DNA in the plasma (contamination, or a sample or file mixup), or more than one fetus."
        )
    return (
        f"The father's alleles in the plasma fit no fetus of his ({metrics}): a sample or file mixup, "
        "or contamination."
    )


def evaluate_fetal_sex(
    inferred: str, x_transmitted: int, x_not_transmitted: int, informative_sites: int
) -> FetalSexCheck:
    """Wrap the paternal-X-transmission fetal-sex call as a QC result."""
    metrics = f"{x_transmitted} paternal-X transmitted, {x_not_transmitted} absent of {informative_sites} sites"
    if inferred == "indeterminate":
        reason = (
            "too few informative paternal-X sites"
            if informative_sites < MIN_FETAL_SEX_SITES
            else "the father's X alleles are neither mostly present nor mostly absent (check paternity)"
        )
        return FetalSexCheck(inferred, x_transmitted, x_not_transmitted, informative_sites,
                             "warn", f"Fetal sex indeterminate — {reason} ({metrics}).")
    return FetalSexCheck(inferred, x_transmitted, x_not_transmitted, informative_sites,
                         "pass", f"Fetal sex appears {inferred}: paternal X "
                         f"{'transmitted' if inferred == 'female' else 'not transmitted'} ({metrics}).")


def evaluate_nipt_category_qc(category_counts: dict[int, int]) -> NiptCategoryQc:
    """QC the cfDNA category distribution: de-novo / paternal-absent excess and
    the maternal transmission rate (~50% for the true mother)."""
    counts = {int(k): int(v) for k, v in category_counts.items()}
    total = sum(counts.values())
    denovo = counts.get(1, 0)
    paternal_absent = counts.get(8, 0)
    maternal_informative = counts.get(2, 0) + counts.get(3, 0) + counts.get(4, 0)
    maternal_inherited = counts.get(3, 0) + counts.get(4, 0)
    rate = maternal_inherited / maternal_informative if maternal_informative else 0.0

    statuses: list[Status] = ["pass"]
    issues: list[str] = []

    if not total:
        statuses.append("warn")
        issues.append("NIPT category QC could not be verified (no cfDNA category sites)")
    else:
        denovo_rate = denovo / total
        if denovo_rate >= NIPT_DENOVO_FAIL_RATE:
            statuses.append("fail")
            issues.append(f"de-novo (cat 1) excess {denovo}/{total} ({denovo_rate:.0%}) — artifacts/contamination")
        elif denovo_rate >= NIPT_DENOVO_WARN_RATE:
            statuses.append("warn")
            issues.append(f"elevated de-novo (cat 1) {denovo}/{total} ({denovo_rate:.0%})")

        if maternal_informative >= MIN_MATERNAL_TRANSMISSION_SITES:
            delta = abs(rate - 0.5)
            metrics = f"{maternal_inherited}/{maternal_informative} maternal-het sites"
            if delta >= MATERNAL_TRANSMISSION_FAIL_DELTA:
                statuses.append("fail")
                issues.append(f"maternal transmission {rate:.0%} far from 50% ({metrics}) — wrong mother or sample issue")
            elif delta >= MATERNAL_TRANSMISSION_WARN_DELTA:
                statuses.append("warn")
                issues.append(f"maternal transmission {rate:.0%} off 50% ({metrics})")
        else:
            statuses.append("warn")
            issues.append(
                f"NIPT maternal lineage could not be verified ({maternal_informative}/{MIN_MATERNAL_TRANSMISSION_SITES} "
                "maternal-informative sites) — possible wrong mother"
            )

    status = _worst(statuses)
    if status == "pass":
        message = (
            f"Category distribution within expectation — maternal transmission {rate:.0%}, "
            f"{denovo} de-novo, {paternal_absent} paternal-absent."
        )
    else:
        message = "; ".join(issues) + "."
    return NiptCategoryQc(denovo, paternal_absent, maternal_informative, maternal_inherited,
                          rate, status, message)


def evaluate_sample_integrity(
    autosomal: dict[str, list[Genotype | None]],
    x_genotypes: dict[str, list[Genotype | None]],
    spec: PedigreeSpec,
    *,
    profile: QcProfile,
    genotype_source: str | None = None,
    paternity_check: PaternityCheck | None = None,
    fetal_sex_check: FetalSexCheck | None = None,
    category_qc_check: NiptCategoryQc | None = None,
    extra_sex_checks: list[SexCheck] | None = None,
    extra_notes: list[str] | None = None,
    read_sex: Mapping[str, ReadSexCall] | None = None,
    sex_chromosome_findings: Mapping[str, str] | None = None,
) -> SampleIntegrityReport:
    """Run the checks the application profile enables and roll up an overall status, in
    which a check that could not run counts as a warning (``_overall_status``).

    ``read_sex`` holds the sex the pipeline's ngs-bits read per sample, which the sex check
    of a sample without chrX genotypes compares instead (``_evaluate_sex``).
    ``sex_chromosome_findings`` holds, per embryo, the large gains and losses called on its chrX
    and chrY, which its sex check warns of (``_with_finding``)."""
    samples = sorted(autosomal)
    notes: list[str] = list(extra_notes or [])
    read_calls = read_sex or {}

    sex_checks = (
        [
            _evaluate_sex(
                s,
                normalize_sex(spec.recorded_sex.get(s)),
                x_genotypes.get(s),
                read_sex=read_calls.get(s),
                # A fetus, as an embryo, has no sex recorded: the analysis tells it.
                embryo=spec.roles.get(s) in ("embryo", "fetus"),
            )
            for s in samples
        ]
        if profile.run_sex
        else []
    )
    # Genotype-derived sex checks the profile doesn't run inline (e.g. NIPT parents
    # checked off-cycle from the cfDNA path).
    if extra_sex_checks:
        sex_checks = sex_checks + list(extra_sex_checks)
    unchecked_sex = list(dict.fromkeys(c.sample_id for c in sex_checks if c.status == "skip"))
    findings = sex_chromosome_findings or {}
    sex_checks = [
        _with_finding(check, findings[check.sample_id]) if check.sample_id in findings else check
        for check in sex_checks
    ]

    # What the pedigree records of each pair of samples; a pair it does not relate is expected
    # unrelated. Two parents of one child are kept among those, so the matrix confirms "no
    # consanguinity" (or flags it), and their IBS0 is the family's unrelated baseline.
    pedigree = pedigree_relationships(spec.parents_of, spec.relatives, spec.same_individual)
    expected = pedigree.expected
    coparent_pairs = pedigree.coparents - expected.keys()

    relatedness_checks: list[RelatednessCheck] = []
    # A maternal plasma is a mixture of two genomes: no pair with one is assessed. Two samples of
    # one person are compared whatever the profile (``identity_pairs``): one person sampled twice
    # is a single, whose profile reads no relatedness.
    genomes = [sample for sample in samples if sample not in spec.mixtures]
    assessed = list(sample_pairs(genomes)) if profile.run_relatedness else identity_pairs(spec, genomes)
    pair_stats = {(a, b): king_relatedness(autosomal[a], autosomal[b]) for a, b in assessed}
    cut = ibs0_parent_child_cut(pair_stats, coparent_pairs)
    for pair, stats in pair_stats.items():
        is_coparent = pair in coparent_pairs
        exp = expected.get(pair, "unrelated")
        check = _relationship_check(*pair, exp, stats, cut, coparents=is_coparent)
        # For a couple, or co-parents (consanguinity check), the "unrelated"
        # confirmation IS a wanted result, so keep it; elsewhere suppress the
        # noise of expected-unrelated passes and keep every pair the pedigree
        # relates, and surprising findings.
        if (
            exp == "unrelated"
            and check.status == "pass"
            and profile.application != "couple"
            and not is_coparent
        ):
            continue
        relatedness_checks.append(check)

    mendelian_checks: list[MendelianCheck] = []
    if profile.run_mendelian:
        for child, parents in sampled_parents(spec, genomes).items():
            mendelian = _mendelian_check(child, parents, autosomal)
            if mendelian is not None:
                mendelian_checks.append(mendelian)

    autosomal_sites = max((len(v) for v in autosomal.values()), default=0)
    genotype_checks_run = profile.run_relatedness or profile.run_mendelian or bool(pair_stats)
    if genotype_checks_run:
        if not autosomal:
            notes.append("No genotypes were available; QC could not run.")
        elif autosomal_sites < MIN_RELATEDNESS_SITES:
            notes.append(
                f"Only {autosomal_sites} autosomal sites were available; "
                "relatedness estimates may be unreliable."
            )
    # A sex check that could not run makes the overall a warning (below); the note says
    # whose sex was not checked, on the page and in the signed report. A sample sexed from
    # its reads (ngs-bits) was checked, and is not named.
    if unchecked_sex:
        notes.append(_unchecked_sex_note(unchecked_sex))

    all_statuses = (
        [c.status for c in sex_checks]
        + [c.status for c in relatedness_checks]
        + [c.status for c in mendelian_checks]
        + ([paternity_check.status] if paternity_check is not None else [])
        + ([fetal_sex_check.status] if fetal_sex_check is not None else [])
        + ([category_qc_check.status] if category_qc_check is not None else [])
        # A degraded run (e.g. genotypes/cfDNA analysis unavailable) surfaces as a
        # visible warning rather than a silent skip.
        + (["warn"] if extra_notes else [])
    )
    overall = _overall_status(all_statuses)

    return SampleIntegrityReport(
        overall_status=overall,
        application=profile.application,
        application_label=profile.label,
        application_summary=profile.summary,
        genotype_source=genotype_source,
        sex_checks=sex_checks,
        relatedness_checks=relatedness_checks,
        mendelian_checks=mendelian_checks,
        paternity_check=paternity_check,
        fetal_sex_check=fetal_sex_check,
        category_qc_check=category_qc_check,
        autosomal_sites=autosomal_sites,
        notes=notes,
    )
