"""Exomiser-style small-variant prioritization scoring.

Pure scoring math that combines a variant's predicted deleteriousness, rarity, and
segregation evidence with the gene's phenotype-match score into a single priority
score. The phenotype score comes from monarch_phenotype_score; segregation modes are
computed by the ClickHouse query layer using the existing pedigree helpers.

The score is for *ranking within a family*, not a calibrated probability. See
docs/monarch-integration.md.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final, Literal

from .clickhouse_variant_records import clinvar_low_penetrance
from .sv_copy_change import COPY_GAIN, COPY_LOSS, CopyChange, sv_kind

# Segregation modes (compatible inheritance patterns given the pedigree).
MODE_DE_NOVO = "de_novo"
MODE_HOM_RECESSIVE = "homozygous_recessive"
MODE_COMPOUND_HET = "compound_het"
MODE_X_LINKED = "x_linked_recessive"
MODE_DOMINANT = "dominant"
# Every affected member carries one copy and an unaffected member carries it too: dominant with
# incomplete penetrance, a parent who does not show the disorder having passed on its cause.
MODE_DOMINANT_INCOMPLETE_PENETRANCE = "dominant_incomplete_penetrance"

# Tunables: the weight of each mode, a variant weighing as its strongest mode. A variant that fits
# no mode, or a mode not listed, weighs _SEG_WEIGHT_NONE.
_SEG_WEIGHT_STRONG = 1.0
_SEG_WEIGHT_NONE = 0.6
_SEG_WEIGHTS: Final[Mapping[str, float]] = {
    MODE_DE_NOVO: _SEG_WEIGHT_STRONG,
    MODE_HOM_RECESSIVE: _SEG_WEIGHT_STRONG,
    MODE_COMPOUND_HET: _SEG_WEIGHT_STRONG,
    MODE_X_LINKED: _SEG_WEIGHT_STRONG,
    MODE_DOMINANT: 0.85,
    MODE_DOMINANT_INCOMPLETE_PENETRANCE: 0.7,
}
# Where penetrance is known to be reduced (the gene is on the current gene penetrance list, or
# ClinVar classifies the variant with low penetrance), an unaffected member who carries the
# variant is what one expects: dominant with incomplete penetrance weighs as dominant (the
# owner's decision of 2026-12-01: the list ranks, it does not filter).
_SEG_WEIGHTS_REDUCED_PENETRANCE: Final[Mapping[str, float]] = {
    **_SEG_WEIGHTS,
    MODE_DOMINANT_INCOMPLETE_PENETRANCE: _SEG_WEIGHTS[MODE_DOMINANT],
}
# Weight of the phenotype term in the combined score. Like Exomiser, phenotype
# relevance reorders candidates: a variant in a phenotype-matched gene can outrank an
# equally deleterious variant in a phenotype-irrelevant gene. Genes with no Monarch
# phenotype data score 0 on the phenotype axis (shown explicitly in the UI, beside the
# variant score in the score breakdown); the variant score breaks ties in the ranking, and
# a ranking can be ordered by the variant score instead (``RANK_BY_VARIANT_SCORE``).
_PHENOTYPE_WEIGHT = 0.5

# The orders a ranking takes (``rank_by``). By the combined score, the default, phenotype
# relevance reorders the candidates. By the variant score, the phenotype match is left out
# of the order: a variant in a gene without Monarch phenotype data, which scores 0 on
# phenotype and sinks in the combined order, ranks with equally deleterious variants in
# phenotype-matched genes (novel-gene candidates). Either order ranks the same variants
# with the same scores; only their order and rank differ.
RankBy = Literal["combined_score", "variant_score"]
RANK_BY_COMBINED_SCORE: Final = "combined_score"
RANK_BY_VARIANT_SCORE: Final = "variant_score"

# Predictor-only evidence is capped below 1.0; a perfect score is reserved for ClinVar
# pathogenic assertions, so variant scores spread out instead of saturating.
_MAX_PREDICTOR_PATHOGENICITY = 0.9

_HIGH_IMPACT = "high"
# ClinVar significance is matched on whole words (splitting on the ,/&|_ and space
# delimiters), NOT substrings — so "Conflicting_interpretations_of_pathogenicity" does
# not match the "pathogenic" call (its only relevant token is "pathogenicity"). A
# conflicting assertion is excluded from both the pathogenic and benign shortcuts, as
# ``nipt_diagnostic_filters.clinvar_strictly_pathogenic`` reads it.
_CLINVAR_TOKEN_RE = re.compile(r"[a-z]+")

# AlphaMissense categorical calls (per missense variant).
_AM_PATHOGENIC = ("likely_pathogenic", "pathogenic")
_AM_BENIGN = ("likely_benign", "benign")
_AM_PATHOGENIC_SCORE = 0.85  # treat a likely-pathogenic AlphaMissense call like a strong predictor
_AM_BENIGN_CAP = 0.25  # AlphaMissense-benign missense is de-prioritized when nothing else flags it

# Gene-level constraint priors (gnomAD pLI for LoF intolerance, missense-Z for missense).
_PLI_CONSTRAINED = 0.9
_MISSENSE_Z_CONSTRAINED = 3.0
_CONSTRAINED_LOF_FLOOR = 0.9  # a LoF in a highly LoF-intolerant gene is high-confidence
_CONSTRAINED_MISSENSE_PRIOR = 0.6  # missense in a missense-constrained gene


@dataclass(slots=True)
class VariantScore:
    pathogenicity: float
    frequency: float
    segregation_weight: float
    variant_score: float
    phenotype_score: float | None
    combined_score: float
    segregation_modes: list[str] = field(default_factory=list)
    incomplete_penetrance_gene: bool = False
    clinvar_low_penetrance: bool = False


def pathogenicity_score(
    *,
    impact: str | None,
    clinvar: str | None,
    cadd_phred: float | None,
    revel: float | None,
    spliceai_max: float | None,
    lof: str | None,
    alpha_missense_class: str | None = None,
    alpha_missense_pathogenicity: float | None = None,
    gene_pli: float | None = None,
    gene_missense_z: float | None = None,
) -> float:
    """Predicted deleteriousness in [0, 1].

    Combines impact, ClinVar, the per-variant predictors (CADD/REVEL/SpliceAI plus
    AlphaMissense), and gene-level constraint priors (pLI for LoF, missense-Z for
    missense). ClinVar pathogenic/benign assertions take precedence.
    """
    clin = (clinvar or "").strip().lower()
    clin_words = set(_CLINVAR_TOKEN_RE.findall(clin))
    if "conflict" not in clin and "pathogenic" in clin_words:
        return 1.0
    if "conflict" not in clin and "benign" in clin_words:
        return 0.05

    impact_value = (impact or "").strip().lower()
    lof_value = (lof or "").strip().upper()
    is_lof = impact_value == _HIGH_IMPACT or lof_value == "HC"
    if is_lof:
        base = 0.85
    elif impact_value == "moderate":
        base = 0.4
    elif impact_value == "low":
        base = 0.15
    else:
        base = 0.05

    # Gene constraint priors raise confidence for the relevant variant class. pLI is a
    # probability in [0, 1]; out-of-range values are ignored as malformed source data.
    if (
        is_lof
        and gene_pli is not None
        and _PLI_CONSTRAINED <= gene_pli <= 1.0
    ):
        base = max(base, _CONSTRAINED_LOF_FLOOR)

    predictors = [base]
    if revel is not None:
        predictors.append(max(0.0, min(1.0, revel)))
    if cadd_phred is not None:
        predictors.append(max(0.0, min(1.0, cadd_phred / 40.0)))
    if spliceai_max is not None:
        predictors.append(max(0.0, min(1.0, spliceai_max)))
    if alpha_missense_pathogenicity is not None:
        predictors.append(max(0.0, min(1.0, alpha_missense_pathogenicity)))

    am_class = (alpha_missense_class or "").strip().lower()
    if am_class in _AM_PATHOGENIC:
        predictors.append(_AM_PATHOGENIC_SCORE)
    if (
        not is_lof
        and gene_missense_z is not None
        and gene_missense_z >= _MISSENSE_Z_CONSTRAINED
    ):
        predictors.append(_CONSTRAINED_MISSENSE_PRIOR)

    score = min(_MAX_PREDICTOR_PATHOGENICITY, max(predictors))

    # AlphaMissense-benign missense, with nothing else strongly flagging it, is
    # de-prioritized — this is the main missense-sharpening signal.
    if am_class in _AM_BENIGN and not is_lof:
        score = min(score, _AM_BENIGN_CAP)
    return score


def frequency_score(
    *, gnomad_popmax_af: float | None, gnomad_af: float | None
) -> float:
    """Rarity score in [0, 1] — rarer is higher. Uses popmax, falling back to AF."""
    af = gnomad_popmax_af if gnomad_popmax_af is not None else gnomad_af
    if af is None or af <= 1e-6:
        return 1.0
    if af < 1e-4:
        return 0.9
    if af < 1e-3:
        return 0.7
    if af < 1e-2:
        return 0.4
    if af < 5e-2:
        return 0.1
    return 0.0


def segregation_weight(modes: list[str], *, evaluated: bool = True, reduced_penetrance: bool = False) -> float:
    """The weight of the variant's strongest mode; where penetrance is known to be reduced
    (``reduced_penetrance``), dominant with incomplete penetrance weighs as dominant."""
    # When segregation cannot be evaluated (no affected individuals in the pedigree),
    # it is neutral rather than a penalty — otherwise every variant would be uniformly
    # down-weighted while phenotype is still scored, skewing the ranking.
    if not evaluated:
        return _SEG_WEIGHT_STRONG
    weights = _SEG_WEIGHTS_REDUCED_PENETRANCE if reduced_penetrance else _SEG_WEIGHTS
    return max((weights.get(mode, _SEG_WEIGHT_NONE) for mode in modes), default=_SEG_WEIGHT_NONE)


def combine(variant_score: float, phenotype_score: float | None) -> float:
    """Weighted combination of variant and phenotype evidence, in [0, 1].

    Phenotype relevance reorders candidates (Exomiser-style): a phenotype-matched gene
    can outrank an equally deleterious variant in an unrelated gene. A gene with no
    Monarch phenotype data scores 0 on the phenotype axis; the raw ``variant_score`` is
    shown separately in the score breakdown and breaks ties between equal combined scores.
    """
    phenotype = phenotype_score or 0.0
    return (1.0 - _PHENOTYPE_WEIGHT) * variant_score + _PHENOTYPE_WEIGHT * phenotype


def priority_order_key(
    *, combined_score: float, variant_score: float, rank_by: RankBy
) -> tuple[float, float]:
    """What a ranking orders a variant by, highest first: the score ``rank_by`` names, then
    the other score to break ties. The caller breaks the remaining ties by variant id."""
    if rank_by == RANK_BY_VARIANT_SCORE:
        return (variant_score, combined_score)
    return (combined_score, variant_score)


# --- Structural / copy-number variant scoring -------------------------------
#
# SVs lack the per-variant predictors (CADD/REVEL/SpliceAI) used above, so their
# predicted impact is derived from the event class, the number of overlapped genes,
# and gene-level constraint (a copy-number loss of a LoF-intolerant gene mimics
# haploinsufficiency). Frequency, segregation, and phenotype combine exactly like
# small variants, so the combined score is directly comparable for ranking.
#
# A copy-number change is scored by its direction, which the caller reads by the rule the
# SNV + SV second hit reads too (``sv_copy_change.copy_change``): a deletion of any subtype
# (``DEL:ME``) or a CNV whose copy number shows a loss scores as a loss, a duplication of
# any subtype (``DUP:TANDEM``) or a CNV gain as a gain, never as an unknown event.
_SV_COPY_CHANGE_BASE: dict[CopyChange, float] = {COPY_LOSS: 0.7, COPY_GAIN: 0.5}
# Every other event, by its type without subtypes (``sv_copy_change.sv_kind``).
_SV_TYPE_BASE = {
    "INS": 0.5,
    "INV": 0.45,
    "BND": 0.6,
    "TRA": 0.6,
}
_SV_DEFAULT_BASE = 0.4
# An SV that overlaps no gene is most likely non-coding / benign for ranking purposes.
_SV_NO_GENE_CAP = 0.15
_SV_MULTI_GENE_THRESHOLD = 3
_SV_MULTI_GENE_BUMP = 0.1


def structural_pathogenicity_score(
    *,
    sv_type: str | None,
    copy_change: CopyChange | None,
    gene_count: int,
    gene_pli: float | None = None,
) -> float:
    """Predicted impact of a structural variant in [0, 1].

    ``copy_change`` is the SV's copy-number change (``sv_copy_change.copy_change``). A loss
    scores as a deletion, and in a gene with a pLI of 0.9 or more at least as a
    high-confidence loss of function (haploinsufficiency); a gain scores as a duplication.
    An SV that changes no copy number scores by its type without subtypes.
    """
    if gene_count <= 0:
        return _SV_NO_GENE_CAP
    if copy_change is not None:
        score = _SV_COPY_CHANGE_BASE[copy_change]
    else:
        score = _SV_TYPE_BASE.get(sv_kind(sv_type), _SV_DEFAULT_BASE)
    if (
        copy_change == COPY_LOSS
        and gene_pli is not None
        and _PLI_CONSTRAINED <= gene_pli <= 1.0
    ):
        score = max(score, _CONSTRAINED_LOF_FLOOR)
    if gene_count >= _SV_MULTI_GENE_THRESHOLD:
        score = score + _SV_MULTI_GENE_BUMP
    return min(_MAX_PREDICTOR_PATHOGENICITY, score)


def score_structural_variant(
    *,
    sv_type: str | None,
    copy_change: CopyChange | None,
    gene_count: int,
    control_af: float | None,
    population_af: float | None,
    segregation_modes: list[str],
    phenotype_score: float | None,
    segregation_evaluated: bool = True,
    gene_pli: float | None = None,
) -> VariantScore:
    """Rank-oriented score for a structural variant (see module docstring).

    ``copy_change`` is the SV's copy-number change, from ``sv_copy_change.copy_change``.
    """
    pathogenicity = structural_pathogenicity_score(
        sv_type=sv_type, copy_change=copy_change, gene_count=gene_count, gene_pli=gene_pli
    )
    # Rarer is more interesting: prefer the population AF, fall back to the cohort
    # control AF (reusing the small-variant rarity bands).
    frequency = frequency_score(gnomad_popmax_af=population_af, gnomad_af=control_af)
    seg_weight = segregation_weight(segregation_modes, evaluated=segregation_evaluated)
    variant_score = pathogenicity * frequency * seg_weight
    combined = combine(variant_score, phenotype_score)
    return VariantScore(
        pathogenicity=pathogenicity,
        frequency=frequency,
        segregation_weight=seg_weight,
        variant_score=variant_score,
        phenotype_score=phenotype_score,
        combined_score=combined,
        segregation_modes=list(segregation_modes),
    )


def score_variant(
    *,
    impact: str | None,
    clinvar: str | None,
    cadd_phred: float | None,
    revel: float | None,
    spliceai_max: float | None,
    lof: str | None,
    gnomad_popmax_af: float | None,
    gnomad_af: float | None,
    segregation_modes: list[str],
    phenotype_score: float | None,
    segregation_evaluated: bool = True,
    alpha_missense_class: str | None = None,
    alpha_missense_pathogenicity: float | None = None,
    gene_pli: float | None = None,
    gene_missense_z: float | None = None,
    incomplete_penetrance_gene: bool = False,
) -> VariantScore:
    pathogenicity = pathogenicity_score(
        impact=impact,
        clinvar=clinvar,
        cadd_phred=cadd_phred,
        revel=revel,
        spliceai_max=spliceai_max,
        lof=lof,
        alpha_missense_class=alpha_missense_class,
        alpha_missense_pathogenicity=alpha_missense_pathogenicity,
        gene_pli=gene_pli,
        gene_missense_z=gene_missense_z,
    )
    frequency = frequency_score(gnomad_popmax_af=gnomad_popmax_af, gnomad_af=gnomad_af)
    low_penetrance = clinvar_low_penetrance(clinvar)
    seg_weight = segregation_weight(
        segregation_modes,
        evaluated=segregation_evaluated,
        reduced_penetrance=incomplete_penetrance_gene or low_penetrance,
    )
    variant_score = pathogenicity * frequency * seg_weight
    combined = combine(variant_score, phenotype_score)
    return VariantScore(
        pathogenicity=pathogenicity,
        frequency=frequency,
        segregation_weight=seg_weight,
        variant_score=variant_score,
        phenotype_score=phenotype_score,
        combined_score=combined,
        segregation_modes=list(segregation_modes),
        incomplete_penetrance_gene=incomplete_penetrance_gene,
        clinvar_low_penetrance=low_penetrance,
    )
