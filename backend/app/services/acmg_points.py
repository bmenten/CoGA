"""ACMG/AMP point scoring, kept in parity with the frontend engine.

The classification is the Tavtigian/ClinGen Bayesian points system: each accepted
criterion contributes points by its applied strength (pathogenic positive, benign
negative) and the signed total maps onto the five ACMG classes. The server
recomputes this from the submitted criteria so a persisted classification never
depends on a client-supplied total.
"""

from __future__ import annotations

from typing import Iterable, Mapping

# Point magnitude per strength (unsigned); benign criteria negate these. BA1 is a
# stand-alone benign override and does not score by points.
STRENGTH_POINTS: dict[str, int] = {
    "very_strong": 8,
    "strong": 4,
    "moderate": 2,
    "supporting": 1,
    "stand_alone": 0,
}

# Direction for every ACMG/AMP 2015 criterion code.
CRITERION_DIRECTION: dict[str, str] = {
    code: "pathogenic"
    for code in (
        "PVS1",
        "PS1",
        "PS2",
        "PS3",
        "PS4",
        "PM1",
        "PM2",
        "PM3",
        "PM4",
        "PM5",
        "PM6",
        "PP1",
        "PP2",
        "PP3",
        "PP4",
        "PP5",
    )
}
CRITERION_DIRECTION.update(
    {
        code: "benign"
        for code in (
            "BA1",
            "BS1",
            "BS2",
            "BS3",
            "BS4",
            "BP1",
            "BP2",
            "BP3",
            "BP4",
            "BP5",
            "BP6",
            "BP7",
        )
    }
)

VALID_CODES = frozenset(CRITERION_DIRECTION)
VALID_STRENGTHS = frozenset(STRENGTH_POINTS)

# The strengths each criterion may be applied at: the ones the classification dialog offers,
# mirrored from ``allowedStrengths`` in frontend/src/lib/acmg/criteria.ts
# (backend/tests/test_acmg_frontend_parity.py fails when the two differ). A save that applies
# a criterion at any other strength is refused: BS1 at very strong would score -8, PM2 at
# very strong +8, and PVS1 at stand-alone nothing. Stand-alone is BA1's alone.
_PATHOGENIC_STRENGTHS = frozenset({"very_strong", "strong", "moderate", "supporting"})
_BENIGN_STRENGTHS = frozenset({"strong", "moderate", "supporting"})
_SUPPORTING_OR_MODERATE = frozenset({"supporting", "moderate"})
ALLOWED_STRENGTHS: dict[str, frozenset[str]] = {
    "PVS1": _PATHOGENIC_STRENGTHS,
    "PS1": _PATHOGENIC_STRENGTHS,
    "PS2": _PATHOGENIC_STRENGTHS,
    "PS3": _PATHOGENIC_STRENGTHS,
    "PS4": _PATHOGENIC_STRENGTHS,
    "PM1": _PATHOGENIC_STRENGTHS,
    "PM2": frozenset({"moderate", "supporting"}),
    "PM3": _PATHOGENIC_STRENGTHS,
    "PM4": _PATHOGENIC_STRENGTHS,
    "PM5": _PATHOGENIC_STRENGTHS,
    "PM6": _PATHOGENIC_STRENGTHS,
    "PP1": _PATHOGENIC_STRENGTHS,
    "PP2": _PATHOGENIC_STRENGTHS,
    "PP3": _PATHOGENIC_STRENGTHS,
    "PP4": _PATHOGENIC_STRENGTHS,
    "PP5": _PATHOGENIC_STRENGTHS,
    "BA1": frozenset({"stand_alone"}),
    "BS1": _BENIGN_STRENGTHS,
    "BS2": _BENIGN_STRENGTHS,
    "BS3": _BENIGN_STRENGTHS,
    "BS4": _BENIGN_STRENGTHS,
    "BP1": _SUPPORTING_OR_MODERATE,
    "BP2": _SUPPORTING_OR_MODERATE,
    "BP3": _SUPPORTING_OR_MODERATE,
    "BP4": frozenset({"supporting", "moderate", "strong"}),
    "BP5": _SUPPORTING_OR_MODERATE,
    "BP6": _SUPPORTING_OR_MODERATE,
    "BP7": _SUPPORTING_OR_MODERATE,
}

# The pairs of criteria that are never applied together to one variant, mirrored from
# ``EXCLUSIVE_CRITERIA`` in frontend/src/lib/acmg/criteria.ts, which gives each pair's reason
# (backend/tests/test_acmg_frontend_parity.py fails when the two differ). The dialog unchecks
# one when the other is checked; a save that applies both is refused, so a classification never
# counts the same evidence twice (PS2 and PM6 together would score 6 points for one de novo
# observation) or holds two readings of it that contradict each other (PP3 and BP4).
EXCLUSIVE_CRITERIA: tuple[tuple[str, str], ...] = (
    ("PS2", "PM6"),
    ("PVS1", "PP3"),
    ("PVS1", "PM4"),
    ("PS1", "PM5"),
    ("PS3", "BS3"),
    ("BA1", "BS1"),
    ("BA1", "PM2"),
    ("BS1", "PM2"),
    ("PM4", "BP3"),
    ("PP2", "BP1"),
    ("PP3", "BP4"),
    ("PP5", "BP6"),
)

# The groups of criteria whose points together are capped, mirrored from ``CAPPED_CRITERIA`` in
# frontend/src/lib/acmg/criteria.ts, which gives the reason (the parity test holds them equal):
# PM1 and PP3 count at most Strong (4 points) together (ClinGen SVI, Pejaver et al. 2022). The
# dialog lowers the others of a group to fit; a save over a cap is refused.
CAPPED_CRITERIA: tuple[tuple[tuple[str, ...], int], ...] = ((("PM1", "PP3"), 4),)

# Display labels matching the frontend ACMG_CLASS_LABELS / ACMG_CLASSIFICATION_TAGS.
CLASS_LABELS: dict[str, str] = {
    "acmg_class_5": "Pathogenic - class 5",
    "acmg_class_4": "Likely pathogenic - class 4",
    "acmg_class_3": "VUS - class 3",
    "acmg_class_2": "Likely benign - class 2",
    "acmg_class_1": "Benign - class 1",
}
# The labels of a (likely) pathogenic class, as ``review_pg_utils.review_class_label`` names it.
PATHOGENIC_CLASS_LABELS = frozenset({CLASS_LABELS["acmg_class_5"], CLASS_LABELS["acmg_class_4"]})
# The review tag of each VUS temperature tier (:func:`vus_tier_for_points`), the frontend's
# ACMG_VUS_TIER_TAG_BY_TIER.
VUS_TIER_TAGS: dict[str, str] = {
    tier: f"acmg_vus_{tier}" for tier in ("hot", "warm", "tepid", "cool", "cold", "ice_cold")
}


def is_valid_code(code: str) -> bool:
    return code in VALID_CODES


def is_allowed_strength(code: str, strength: str) -> bool:
    """Whether ``code`` may be applied at ``strength``: one the dialog offers for it."""
    return strength in ALLOWED_STRENGTHS.get(code, frozenset())


def capped_groups_over(accepted: Iterable[tuple[str, str]]) -> list[tuple[tuple[str, ...], int]]:
    """The groups of ``CAPPED_CRITERIA`` of which two or more criteria are accepted, given as
    ``(code, strength)``, and together score more than the group's cap, in the table's order. The
    cap bounds the combination: one criterion of a group alone keeps its own strength."""
    points = {code: selection_points(code, strength) for code, strength in accepted}
    return [
        (codes, cap)
        for codes, cap in CAPPED_CRITERIA
        if sum(code in points for code in codes) >= 2
        and sum(abs(points.get(code, 0)) for code in codes) > cap
    ]


def exclusive_pairs_applied(codes: Iterable[str]) -> list[tuple[str, str]]:
    """The pairs of ``EXCLUSIVE_CRITERIA`` whose two criteria are both among ``codes``
    (the accepted ones), in the table's order."""
    applied = set(codes)
    return [(first, second) for first, second in EXCLUSIVE_CRITERIA if first in applied and second in applied]


def selection_points(code: str, strength: str) -> int:
    magnitude = STRENGTH_POINTS.get(strength, 0)
    return -magnitude if CRITERION_DIRECTION.get(code) == "benign" else magnitude


def class_key_for_points(points: int) -> str:
    if points >= 10:
        return "acmg_class_5"
    if points >= 6:
        return "acmg_class_4"
    if points >= 0:
        return "acmg_class_3"
    if points >= -6:
        return "acmg_class_2"
    return "acmg_class_1"


def vus_tier_for_points(points: int, class_key: str) -> str | None:
    """The VUS temperature of a point total, one per point of the VUS band (0–5), as the VUS
    temperature scale of the NHS Genomics Education Programme (GeNotes) draws it, its edges the
    posteriors of the Tavtigian point scale (10, 18.8, 32.5, 50, 67.5, 81.2 and 90%): 5 hot,
    4 warm, 3 tepid, 2 cool, 1 cold, 0 ice cold. Kept in parity with the frontend
    (score.vusTierForPoints). None unless the variant is a VUS (acmg_class_3)."""

    if class_key != "acmg_class_3":
        return None
    if points >= 5:
        return "hot"
    if points >= 4:
        return "warm"
    if points >= 3:
        return "tepid"
    if points >= 2:
        return "cool"
    if points >= 1:
        return "cold"
    return "ice_cold"


def compute_classification(
    criteria: Iterable[Mapping[str, object]],
) -> tuple[int, str, str]:
    """Return (point_total, class_key, class_label) from accepted criteria.

    Each item is a mapping with at least ``code``, ``strength`` and ``accepted``. Every item
    counts, so the caller passes each criterion once, at a strength it takes (a save is
    checked so in ``small_variant_review_acmg._normalize_acmg_payload``).
    An accepted BA1 forces the Benign class regardless of the point total.
    """

    points = 0
    stand_alone_benign = False
    for item in criteria:
        if not item.get("accepted"):
            continue
        code = str(item.get("code", ""))
        strength = str(item.get("strength", ""))
        if code == "BA1":
            stand_alone_benign = True
        points += selection_points(code, strength)

    class_key = "acmg_class_1" if stand_alone_benign else class_key_for_points(points)
    return points, class_key, CLASS_LABELS[class_key]
