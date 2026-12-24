"""ClinGen copy-number variant (CNV) classification scoring.

Implements the ClinGen/ACMG technical-standard point system for copy-number
LOSS and GAIN (Riggs et al., 2020): each accepted evidence criterion contributes
a (possibly signed) point value, the points sum, and the total maps onto the five
classes. Unlike sequence-variant ACMG, the evidence sections and point weights
differ between losses and gains, and within-criterion the evaluator may choose a
value inside a suggested range, so the server keeps each submitted value within the
criterion's allowed range, to two decimals, refuses two rows of which one applies and
criteria that pass the maximum they share, and recomputes the total: a persisted
classification never trusts a client-supplied total.

This module is the one catalogue. The dialog's tables
(``frontend/src/lib/cnvAcmg/criteria.generated.ts``) are written from it by
``scripts/generate-cnv-criteria.py``; ``backend/tests/test_acmg_frontend_parity.py``
fails when that file is out of date.
"""

from __future__ import annotations

import math
from decimal import ROUND_HALF_UP, Decimal
from typing import Collection, Iterable, Mapping

# Total-score → class thresholds (shared by loss and gain).
#   >= 0.99            Pathogenic
#   0.90 .. 0.98       Likely pathogenic
#   -0.89 .. 0.89      Uncertain significance
#   -0.98 .. -0.90     Likely benign
#   <= -0.99           Benign
CLASS_LABELS: dict[str, str] = {
    "cnv_class_5": "Pathogenic - class 5",
    "cnv_class_4": "Likely pathogenic - class 4",
    "cnv_class_3": "VUS - class 3",
    "cnv_class_2": "Likely benign - class 2",
    "cnv_class_1": "Benign - class 1",
}


def _c(name: str, section: str, default: float, low: float, high: float) -> dict:
    return {"name": name, "section": section, "default": default, "min": low, "max": high}


# The catalogue follows the published tables row by row (Riggs et al., 2020, Tables 1 and 2,
# with the correction of 2021 to the loss table's 5H). A row's default is the points the table
# suggests where it suggests one value, and 0 where it names several (a strength, a confirmed or
# an assumed de novo occurrence) or refers to another row: ticking such a row scores nothing
# until the evaluator enters the points. Its range is the table's range, and for evidence the
# table scores per proband, per family or per study the range runs to that evidence's maximum:
# the one row holds the sum over the cases.

# --- Sections 1 to 3 of a copy-number LOSS ----------------------------------
_LOSS_CONTENT: dict[str, dict] = {
    "1A": _c("Contains protein-coding or other known functionally important elements", "1", 0.0, 0.0, 0.0),
    "1B": _c("Contains no protein-coding or known functionally important elements", "1", -0.60, -0.60, -0.60),
    "2A": _c("Complete overlap of an established haploinsufficient (HI) gene or genomic region", "2", 1.0, 1.0, 1.0),
    "2B": _c("Partial overlap of an established HI genomic region: the causative gene or critical region is unknown or not included", "2", 0.0, 0.0, 0.0),
    "2C-1": _c("Partial overlap with the 5' end of an established HI gene: coding sequence involved", "2", 0.90, 0.45, 1.0),
    "2C-2": _c("Partial overlap with the 5' end of an established HI gene: only the 5' UTR involved", "2", 0.0, 0.0, 0.45),
    "2D-1": _c("Partial overlap with the 3' end of an established HI gene: only the 3' UTR involved", "2", 0.0, 0.0, 0.0),
    "2D-2": _c("Partial overlap with the 3' end of an established HI gene: only the last exon involved, with other established pathogenic variants reported in that exon", "2", 0.90, 0.45, 0.90),
    "2D-3": _c("Partial overlap with the 3' end of an established HI gene: only the last exon involved, with no other established pathogenic variants reported in that exon", "2", 0.30, 0.0, 0.45),
    "2D-4": _c("Partial overlap with the 3' end of an established HI gene: other exons besides the last involved, nonsense-mediated decay expected", "2", 0.90, 0.45, 1.0),
    "2E": _c("Both breakpoints within the same gene (intragenic CNV), by its PVS1 strength: PVS1 0.90, Strong 0.45, Moderate or PM4 0.30, Supporting 0.15", "2", 0.0, 0.0, 0.90),
    "2F": _c("Completely contained within an established benign CNV region", "2", -1.0, -1.0, -1.0),
    "2G": _c("Overlaps an established benign CNV but includes additional genomic material", "2", 0.0, 0.0, 0.0),
    "2H": _c("Two or more HI predictors suggest that at least one gene in the interval is haploinsufficient", "2", 0.15, 0.15, 0.15),
    "3A": _c("0–24 protein-coding genes wholly or partially included", "3", 0.0, 0.0, 0.0),
    "3B": _c("25–34 protein-coding genes wholly or partially included", "3", 0.45, 0.45, 0.45),
    "3C": _c("35 or more protein-coding genes wholly or partially included", "3", 0.90, 0.90, 0.90),
}

# --- Sections 1 to 3 of a copy-number GAIN ----------------------------------
_GAIN_CONTENT: dict[str, dict] = {
    "1A": _c("Contains protein-coding or other known functionally important elements", "1", 0.0, 0.0, 0.0),
    "1B": _c("Contains no protein-coding or known functionally important elements", "1", -0.60, -0.60, -0.60),
    "2A": _c("Complete overlap of an established triplosensitive (TS) gene or genomic region", "2", 1.0, 1.0, 1.0),
    "2B": _c("Partial overlap of an established TS genomic region: the causative gene or critical region is unknown or not included", "2", 0.0, 0.0, 0.0),
    "2C": _c("Identical in gene content to an established benign copy-number gain", "2", -1.0, -1.0, -1.0),
    "2D": _c("Smaller than an established benign gain; the breakpoints do not interrupt protein-coding genes", "2", -1.0, -1.0, -1.0),
    "2E": _c("Smaller than an established benign gain; a breakpoint may interrupt a protein-coding gene", "2", 0.0, 0.0, 0.0),
    "2F": _c("Larger than an established benign gain, without additional protein-coding genes", "2", -1.0, -1.0, 0.0),
    "2G": _c("Overlaps an established benign gain but includes additional genomic material", "2", 0.0, 0.0, 0.0),
    "2H": _c("An established HI gene is fully contained within the gain", "2", 0.0, 0.0, 0.0),
    "2I": _c("Both breakpoints within the same established HI gene (a possible loss of function), by its PVS1 strength: PVS1 0.90, Strong 0.45", "2", 0.0, 0.0, 0.90),
    "2J": _c("One breakpoint within an established HI gene; the phenotype is not consistent with a loss of function of that gene, or unknown", "2", 0.0, 0.0, 0.0),
    "2K": _c("One breakpoint within an established HI gene; the phenotype is highly specific and consistent with a loss of function of that gene", "2", 0.45, 0.45, 0.45),
    "2L": _c("One or both breakpoints within genes of no established clinical significance", "2", 0.0, 0.0, 0.0),
    "3A": _c("0–34 protein-coding genes wholly or partially included", "3", 0.0, 0.0, 0.0),
    "3B": _c("35–49 protein-coding genes wholly or partially included", "3", 0.45, 0.45, 0.45),
    "3C": _c("50 or more protein-coding genes wholly or partially included", "3", 0.90, 0.90, 0.90),
}

# --- Sections 4 and 5, which the two tables word alike -----------------------
_CASES_AND_INHERITANCE: dict[str, dict] = {
    "4A": _c("Reported de novo cases with a phenotype highly specific and relatively unique to the gene or region: per proband 0.45 confirmed, 0.30 assumed (0.15 to 0.45)", "4", 0.0, 0.0, 0.90),
    "4B": _c("Reported de novo cases with a phenotype consistent and highly specific, but not necessarily unique to the gene or region: per proband 0.30 confirmed, 0.15 assumed (0 to 0.45)", "4", 0.0, 0.0, 0.90),
    "4C": _c("Reported de novo cases with a phenotype consistent but not highly specific, or with high genetic heterogeneity: per proband 0.15 confirmed, 0.10 assumed (0 to 0.30)", "4", 0.0, 0.0, 0.90),
    "4D": _c("Reported cases with a phenotype not consistent with the gene or region, or not consistent in general: per proband 0 to -0.30", "4", 0.0, -0.30, 0.0),
    "4E": _c("Reported cases of unknown inheritance with a highly specific phenotype consistent with the gene or region: per proband 0.10 (0 to 0.15)", "4", 0.10, 0.0, 0.30),
    "4F": _c("3–4 observed segregations among similarly affected relatives", "4", 0.15, 0.15, 0.15),
    "4G": _c("5–6 observed segregations among similarly affected relatives", "4", 0.30, 0.30, 0.30),
    "4H": _c("7 or more observed segregations among similarly affected relatives", "4", 0.45, 0.45, 0.45),
    "4I": _c("Not found in a relative affected with the consistent, specific phenotype (no known phenocopies): per family -0.45", "4", -0.45, -0.90, 0.0),
    "4J": _c("Found in a relative without the specific, well-defined phenotype of the proband: per family -0.30", "4", -0.30, -0.90, 0.0),
    "4K": _c("Found in a relative without the nonspecific phenotype of the proband: per family -0.15", "4", -0.15, -0.30, 0.0),
    "4L": _c("Statistically significant increase among cases with a consistent, specific phenotype against controls: per study 0.45", "4", 0.45, 0.0, 0.45),
    "4M": _c("Statistically significant increase among cases with a nonspecific or unknown phenotype against controls: per study 0.30", "4", 0.30, 0.0, 0.45),
    "4N": _c("No statistically significant difference between cases and controls: per study -0.90", "4", -0.90, -0.90, 0.0),
    "4O": _c("Overlap with common population variation", "4", -1.0, -1.0, 0.0),
    "5A": _c("The patient's CNV is de novo: scored as the row of 4A to 4D that fits the phenotype", "5", 0.0, -0.30, 0.45),
    "5B": _c("Inherited from an apparently unaffected parent; the patient has a specific, well-defined phenotype and no family history", "5", -0.30, -0.45, 0.0),
    "5C": _c("Inherited from an apparently unaffected parent; the patient has a nonspecific phenotype and no family history", "5", -0.15, -0.30, 0.0),
    "5D": _c("Segregates with a consistent phenotype in the patient's family: scored as 4F to 4H", "5", 0.0, 0.0, 0.45),
    "5E": _c("Does not segregate in the patient's family: scored as the row of 4I to 4K that fits", "5", 0.0, -0.45, 0.0),
    "5F": _c("Inheritance information unavailable or uninformative", "5", 0.0, 0.0, 0.0),
    "5G": _c("Inheritance information unavailable or uninformative; the patient's phenotype is nonspecific but consistent with similar cases", "5", 0.10, 0.0, 0.15),
    "5H": _c("Inheritance information unavailable or uninformative; the patient's phenotype is highly specific and consistent with similar cases", "5", 0.15, 0.0, 0.30),
}

CNV_LOSS_CRITERIA: dict[str, dict] = {**_LOSS_CONTENT, **_CASES_AND_INHERITANCE}
CNV_GAIN_CRITERIA: dict[str, dict] = {**_GAIN_CONTENT, **_CASES_AND_INHERITANCE}

# The rows of which one applies: the two answers to one question (1A, 1B) and the tiers of one
# count (the genes of section 3, the segregations of 4F to 4H). Two of them accepted would
# count one observation twice: 3B beside 3C scores 1.35 where the tables give 0.90. The dialog
# does not save two rows of a group; such a save is refused (:func:`one_of_rows_applied`).
ONE_OF_GROUPS: tuple[tuple[str, ...], ...] = (
    ("1A", "1B"),
    ("3A", "3B", "3C"),
    ("4F", "4G", "4H"),
)

# The maximum the tables print once for several rows of one kind of evidence: together the
# rows of the de novo occurrences count at most it. The dialog does not save over one; a save
# over one is refused (:func:`groups_over_maximum`). The maximum the tables print for the
# segregations (0.45) is the points of their highest tier, 4H, and one of 4F to 4H applies: no
# save passes it.
GROUP_MAXIMA: tuple[tuple[tuple[str, ...], float], ...] = ((("4A", "4B", "4C"), 0.90),)

# The gene count from which section 3 is 3B, and 3C, per kind.
GENE_COUNT_TIERS: dict[str, tuple[int, int]] = {"loss": (25, 35), "gain": (35, 50)}

VALID_KINDS = frozenset({"loss", "gain"})


def _catalog(kind: str) -> dict[str, dict]:
    return CNV_GAIN_CRITERIA if kind == "gain" else CNV_LOSS_CRITERIA


_HUNDREDTH = Decimal("0.01")


def is_valid_kind(kind: str) -> bool:
    return kind in VALID_KINDS


def is_valid_code(kind: str, code: str) -> bool:
    return code in _catalog(kind)


def clamp_points(kind: str, code: str, points: float) -> float:
    """The points a criterion counts for and is stored with: within its range, to two decimals,
    the precision of the published tables. Whole hundredths add up to the total the criteria
    show, and alike here and in the dialog (``cnvPointsInRange``), whatever a client sent: the
    number's exact value, a half rounded away from zero, as JavaScript's ``toFixed(2)`` rounds
    it. Python's ``round`` takes an exact half to the even digit (0.125 to 0.12)."""
    spec = _catalog(kind).get(code)
    if spec is None:
        return 0.0
    numeric = float(points)
    if not math.isfinite(numeric):
        return 0.0
    in_range = Decimal(max(spec["min"], min(spec["max"], numeric)))
    return float(in_range.quantize(_HUNDREDTH, rounding=ROUND_HALF_UP)) + 0.0


def class_key_for_points(points: float) -> str:
    if points >= 0.99:
        return "cnv_class_5"
    if points >= 0.90:
        return "cnv_class_4"
    if points > -0.90:
        return "cnv_class_3"
    if points > -0.99:
        return "cnv_class_2"
    return "cnv_class_1"


def one_of_rows_applied(codes: Iterable[str]) -> list[tuple[str, ...]]:
    """Per group of ``ONE_OF_GROUPS`` of which more than one row is among ``codes`` (the
    accepted ones), those rows, in the table's order."""
    applied = set(codes)
    together = (tuple(code for code in group if code in applied) for group in ONE_OF_GROUPS)
    return [rows for rows in together if len(rows) > 1]


def gene_count_tier(kind: str, count: int) -> str:
    """The row of section 3 ``count`` protein-coding genes score for a loss or a gain."""
    lower, upper = GENE_COUNT_TIERS[kind]
    if count >= upper:
        return "3C"
    return "3B" if count >= lower else "3A"


def groups_over_maximum(accepted: Collection[tuple[str, float]]) -> list[tuple[tuple[str, ...], float]]:
    """The groups of ``GROUP_MAXIMA`` whose accepted criteria, given as ``(code, points)``,
    together score more than the group's maximum, in the table's order. Compared to two
    decimals, as a total is: 0.34 and 0.56 make 0.90, whatever their binary sum."""
    return [
        (codes, maximum)
        for codes, maximum in GROUP_MAXIMA
        if round(sum(points for code, points in accepted if code in codes), 2) > maximum
    ]


def compute_classification(
    kind: str,
    criteria: Iterable[Mapping[str, object]],
) -> tuple[float, str, str]:
    """Return ``(point_total, class_key, class_label)`` from accepted criteria.

    Each item is a mapping with at least ``code``, ``points`` and ``accepted``.
    Points are clamped to each criterion's allowed range before summing. Every item
    counts, so the caller passes each criterion once, one row of those of which one
    applies, and within the maxima several criteria share (a save is checked so in
    ``structural_variant_review_pg._normalize_cnv_acmg_payload``).
    """

    total = 0.0
    for item in criteria:
        if not item.get("accepted"):
            continue
        code = str(item.get("code", ""))
        raw_points = item.get("points", 0.0)
        if isinstance(raw_points, (int, float, str)) and not isinstance(raw_points, bool):
            try:
                points = float(raw_points)
            except ValueError:
                points = 0.0
        else:
            points = 0.0
        total += clamp_points(kind, code, points)
    total = round(total, 2) + 0.0
    class_key = class_key_for_points(total)
    return total, class_key, CLASS_LABELS[class_key]
