"""Tests for the ClinGen CNV classification point system."""

import math

import pytest

from backend.app.services import cnv_acmg_points as p

# The published tables (Riggs et al., 2020, Tables 1 and 2, with the correction of 2021 that gives
# the loss table's 5H a default of 0.15), written here a second time on purpose: a value of the
# catalogue changes only together with this table. Code -> (default, minimum, maximum). A row
# the table gives one value is fixed at it. A row it scores per proband, per family or per study
# runs to that evidence's maximum, and a row that names several values (a PVS1 strength, a
# confirmed or an assumed de novo occurrence) or refers to another row starts at 0.
_PUBLISHED_SECTIONS_4_AND_5 = {
    "4A": (0.0, 0.0, 0.90),
    "4B": (0.0, 0.0, 0.90),
    "4C": (0.0, 0.0, 0.90),
    "4D": (0.0, -0.30, 0.0),
    "4E": (0.10, 0.0, 0.30),
    "4F": (0.15, 0.15, 0.15),
    "4G": (0.30, 0.30, 0.30),
    "4H": (0.45, 0.45, 0.45),
    "4I": (-0.45, -0.90, 0.0),
    "4J": (-0.30, -0.90, 0.0),
    "4K": (-0.15, -0.30, 0.0),
    "4L": (0.45, 0.0, 0.45),
    "4M": (0.30, 0.0, 0.45),
    "4N": (-0.90, -0.90, 0.0),
    "4O": (-1.0, -1.0, 0.0),
    "5A": (0.0, -0.30, 0.45),
    "5B": (-0.30, -0.45, 0.0),
    "5C": (-0.15, -0.30, 0.0),
    "5D": (0.0, 0.0, 0.45),
    "5E": (0.0, -0.45, 0.0),
    "5F": (0.0, 0.0, 0.0),
    "5G": (0.10, 0.0, 0.15),
    "5H": (0.15, 0.0, 0.30),
}
_PUBLISHED = {
    "loss": {
        "1A": (0.0, 0.0, 0.0),
        "1B": (-0.60, -0.60, -0.60),
        "2A": (1.0, 1.0, 1.0),
        "2B": (0.0, 0.0, 0.0),
        "2C-1": (0.90, 0.45, 1.0),
        "2C-2": (0.0, 0.0, 0.45),
        "2D-1": (0.0, 0.0, 0.0),
        "2D-2": (0.90, 0.45, 0.90),
        "2D-3": (0.30, 0.0, 0.45),
        "2D-4": (0.90, 0.45, 1.0),
        "2E": (0.0, 0.0, 0.90),
        "2F": (-1.0, -1.0, -1.0),
        "2G": (0.0, 0.0, 0.0),
        "2H": (0.15, 0.15, 0.15),
        "3A": (0.0, 0.0, 0.0),
        "3B": (0.45, 0.45, 0.45),
        "3C": (0.90, 0.90, 0.90),
        **_PUBLISHED_SECTIONS_4_AND_5,
    },
    "gain": {
        "1A": (0.0, 0.0, 0.0),
        "1B": (-0.60, -0.60, -0.60),
        "2A": (1.0, 1.0, 1.0),
        "2B": (0.0, 0.0, 0.0),
        "2C": (-1.0, -1.0, -1.0),
        "2D": (-1.0, -1.0, -1.0),
        "2E": (0.0, 0.0, 0.0),
        "2F": (-1.0, -1.0, 0.0),
        "2G": (0.0, 0.0, 0.0),
        "2H": (0.0, 0.0, 0.0),
        "2I": (0.0, 0.0, 0.90),
        "2J": (0.0, 0.0, 0.0),
        "2K": (0.45, 0.45, 0.45),
        "2L": (0.0, 0.0, 0.0),
        "3A": (0.0, 0.0, 0.0),
        "3B": (0.45, 0.45, 0.45),
        "3C": (0.90, 0.90, 0.90),
        **_PUBLISHED_SECTIONS_4_AND_5,
    },
}


def _catalogue(kind: str) -> dict[str, dict]:
    return p.CNV_GAIN_CRITERIA if kind == "gain" else p.CNV_LOSS_CRITERIA


@pytest.mark.parametrize("kind", ["loss", "gain"])
def test_the_catalogue_holds_every_row_of_the_published_table_at_its_points(kind: str) -> None:
    catalogue = _catalogue(kind)
    assert {code: (spec["default"], spec["min"], spec["max"]) for code, spec in catalogue.items()} == _PUBLISHED[kind]
    # In the table's order, 40 rows a kind, each in the section its code names.
    assert list(catalogue) == list(_PUBLISHED[kind]) and len(catalogue) == 40
    assert all(spec["section"] == code[0] for code, spec in catalogue.items())


@pytest.mark.parametrize("kind", ["loss", "gain"])
def test_every_criterion_has_its_own_label_and_a_default_within_its_range(kind: str) -> None:
    catalogue = _catalogue(kind)
    labels = [spec["name"] for spec in catalogue.values()]
    assert all(labels) and len(set(labels)) == len(labels)
    assert all(spec["min"] <= spec["default"] <= spec["max"] for spec in catalogue.values())
    # The dialog steps a value by 0.05: every published value lies on that step.
    for spec in catalogue.values():
        for value in (spec["default"], spec["min"], spec["max"]):
            assert round(value * 20, 9) == round(value * 20), spec["name"]


def test_sections_4_and_5_read_alike_for_a_loss_and_a_gain() -> None:
    shared = set(_PUBLISHED_SECTIONS_4_AND_5)
    assert {code: p.CNV_LOSS_CRITERIA[code] for code in shared} == {code: p.CNV_GAIN_CRITERIA[code] for code in shared}


# --- the rows of which one applies ------------------------------------------------


def test_the_rows_of_which_one_applies_are_those_of_both_kinds() -> None:
    assert p.ONE_OF_GROUPS == (("1A", "1B"), ("3A", "3B", "3C"), ("4F", "4G", "4H"))
    for catalogue in (p.CNV_LOSS_CRITERIA, p.CNV_GAIN_CRITERIA):
        for group in p.ONE_OF_GROUPS:
            # Each row is a fixed answer or tier, in one section: none takes the points of another.
            assert all(catalogue[code]["min"] == catalogue[code]["max"] for code in group)
            assert len({catalogue[code]["section"] for code in group}) == 1
        # The tables print 0.45 as the most the segregations count together: the highest tier's.
        assert max(catalogue[code]["max"] for code in ("4F", "4G", "4H")) == 0.45


@pytest.mark.parametrize(
    ("accepted", "together"),
    [
        pytest.param(["1A", "1B"], [("1A", "1B")], id="both-answers"),
        pytest.param(["3B", "3C"], [("3B", "3C")], id="two-gene-count-tiers"),
        pytest.param(["3A", "3C"], [("3A", "3C")], id="a-tier-of-no-points-beside-another"),
        pytest.param(["3C", "3A", "3B"], [("3A", "3B", "3C")], id="all-three-tiers"),
        pytest.param(["4F", "4G"], [("4F", "4G")], id="two-segregation-tiers"),
        pytest.param(["4G", "4H"], [("4G", "4H")], id="segregation-tiers-past-their-maximum"),
        pytest.param(
            ["4H", "4F", "3C", "1B", "3B", "1A"],
            [("1A", "1B"), ("3B", "3C"), ("4F", "4H")],
            id="every-group-in-the-tables-order",
        ),
        # One row of each group, beside rows of no group.
        pytest.param(["1A", "3B", "4G", "2A", "4A", "4B", "5A"], [], id="one-row-of-each-group"),
        pytest.param([], [], id="nothing-accepted"),
    ],
)
def test_two_rows_of_which_one_applies_are_named(accepted: list[str], together: list[tuple[str, ...]]) -> None:
    assert p.one_of_rows_applied(accepted) == together


# --- the maximum several criteria share -------------------------------------------


def test_the_shared_maximum_is_that_of_the_de_novo_rows_of_both_kinds() -> None:
    assert p.GROUP_MAXIMA == ((("4A", "4B", "4C"), 0.90),)
    for codes, maximum in p.GROUP_MAXIMA:
        for catalogue in (p.CNV_LOSS_CRITERIA, p.CNV_GAIN_CRITERIA):
            # No row's own range passes the maximum it shares.
            assert all(0.0 <= catalogue[code]["min"] and catalogue[code]["max"] <= maximum for code in codes)


@pytest.mark.parametrize(
    ("accepted", "over"),
    [
        pytest.param([("4A", 0.45), ("4B", 0.45)], [], id="at-the-maximum"),
        pytest.param([("4A", 0.45), ("4B", 0.45), ("4C", 0.10)], [("4A", "4B", "4C")], id="de-novo-over"),
        # A row outside the group never counts toward it.
        pytest.param([("4A", 0.90), ("4E", 0.30), ("4L", 0.45), ("4H", 0.45), ("2A", 1.0)], [], id="rows-outside-the-group"),
        # 0.34 + 0.56 is 0.9000000000000001 in binary: the maximum, not past it.
        pytest.param([("4A", 0.34), ("4B", 0.56)], [], id="compared-to-two-decimals"),
        pytest.param([("4A", 0.34), ("4B", 0.57)], [("4A", "4B", "4C")], id="a-cent-over"),
        pytest.param([], [], id="nothing-accepted"),
    ],
)
def test_criteria_that_pass_the_maximum_they_share_are_named(
    accepted: list[tuple[str, float]], over: list[tuple[str, ...]]
) -> None:
    assert sum([0.34, 0.56]) > 0.9
    assert [codes for codes, _maximum in p.groups_over_maximum(accepted)] == over


def test_class_thresholds() -> None:
    assert p.class_key_for_points(0.99) == "cnv_class_5"
    assert p.class_key_for_points(0.90) == "cnv_class_4"
    assert p.class_key_for_points(0.89) == "cnv_class_3"
    assert p.class_key_for_points(0.0) == "cnv_class_3"
    assert p.class_key_for_points(-0.89) == "cnv_class_3"
    assert p.class_key_for_points(-0.90) == "cnv_class_2"
    assert p.class_key_for_points(-0.98) == "cnv_class_2"
    assert p.class_key_for_points(-0.99) == "cnv_class_1"


def test_loss_complete_hi_overlap_is_pathogenic() -> None:
    total, key, label = p.compute_classification(
        "loss", [{"code": "2A", "points": 1.0, "accepted": True}]
    )
    assert total == 1.0
    assert key == "cnv_class_5"
    assert "Pathogenic" in label


def test_loss_benign_region_is_benign() -> None:
    total, key, _ = p.compute_classification(
        "loss", [{"code": "2F", "points": -1.0, "accepted": True}]
    )
    assert total == -1.0
    assert key == "cnv_class_1"


def test_unaccepted_criteria_do_not_score() -> None:
    total, key, _ = p.compute_classification(
        "loss",
        [
            {"code": "2A", "points": 1.0, "accepted": False},
            {"code": "3B", "points": 0.45, "accepted": True},
        ],
    )
    assert total == 0.45
    assert key == "cnv_class_3"


def test_points_are_clamped_to_allowed_range() -> None:
    # 2H is worth 0.15; a client over-value must not inflate the score.
    assert p.clamp_points("loss", "2H", 5.0) == 0.15
    # A value below a range is raised to it, one above lowered: 2C-1 takes 0.45 to 1.00.
    assert (p.clamp_points("loss", "2C-1", 0.0), p.clamp_points("loss", "2C-1", 3.0)) == (0.45, 1.0)
    # Points are whole hundredths, the tables' precision, and never -0.0.
    assert (p.clamp_points("loss", "2C-1", 0.985), p.clamp_points("loss", "4I", -0.895)) == (0.98, -0.9)
    assert (p.clamp_points("loss", "5A", 0.123), p.clamp_points("loss", "5A", 0.456)) == (0.12, 0.45)
    assert math.copysign(1.0, p.clamp_points("loss", "5A", -0.004)) == 1.0
    # An exact half rounds away from zero, as the dialog's toFixed(2) rounds it, where Python's
    # round would go to the even digit (0.12, -0.12, 0.62).
    assert [p.clamp_points("loss", "5A", value) for value in (0.125, -0.125)] == [0.13, -0.13]
    assert p.clamp_points("loss", "4A", 0.625) == 0.63
    # The inconsistent-phenotype cases (4D) take at most -0.30.
    assert (p.clamp_points("gain", "4D", -0.90), p.clamp_points("gain", "4D", 0.30)) == (-0.30, 0.0)
    total, _key, _ = p.compute_classification(
        "loss", [{"code": "2H", "points": 5.0, "accepted": True}]
    )
    assert total == 0.15


def test_gain_and_loss_have_distinct_catalogs() -> None:
    # 2I (gene disruption) only exists in the gain catalog.
    assert p.is_valid_code("gain", "2I")
    assert not p.is_valid_code("loss", "2I")
    # 2C means different things but is valid in both.
    assert p.is_valid_code("gain", "2C")


def test_gain_complete_ts_overlap_is_pathogenic() -> None:
    total, key, _ = p.compute_classification(
        "gain", [{"code": "2A", "points": 1.0, "accepted": True}]
    )
    assert total == 1.0
    assert key == "cnv_class_5"


def test_summed_evidence_reaches_pathogenic() -> None:
    # 0.90 + 0.15 = 1.05: past the 0.99 of Pathogenic. The likely classes are pinned below.
    total, key, _ = p.compute_classification(
        "loss",
        [
            {"code": "2C-1", "points": 0.90, "accepted": True},
            {"code": "5A", "points": 0.15, "accepted": True},
        ],
    )
    assert total == 1.05
    assert key == "cnv_class_5"


@pytest.mark.parametrize(
    ("kind", "criteria", "total", "key"),
    [
        pytest.param("loss", [("2C-1", 0.90)], 0.90, "cnv_class_4", id="likely-pathogenic"),
        pytest.param("loss", [("3B", 0.45), ("5A", 0.45)], 0.90, "cnv_class_4", id="likely-pathogenic-summed"),
        pytest.param("gain", [("4N", -0.90)], -0.90, "cnv_class_2", id="likely-benign"),
        pytest.param("loss", [("5B", -0.45), ("4I", -0.45)], -0.90, "cnv_class_2", id="likely-benign-summed"),
    ],
)
def test_summed_evidence_reaches_the_likely_classes(
    kind: str, criteria: list[tuple[str, float]], total: float, key: str
) -> None:
    scored, class_key, label = p.compute_classification(
        kind, [{"code": code, "points": points, "accepted": True} for code, points in criteria]
    )
    assert (scored, class_key, label) == (total, key, p.CLASS_LABELS[key])


def test_no_accepted_criteria_is_vus_not_a_confident_call() -> None:
    # Degraded / incomplete input must abstain (VUS), never auto-pathogenic/benign
    # (REQ-PERF-003, risk H3).
    total, key, _ = p.compute_classification("loss", [])
    assert total == 0.0
    assert key == "cnv_class_3"


def test_non_finite_points_are_rejected_by_schema_and_clamped_to_zero() -> None:
    from pydantic import ValidationError

    from app.schemas.reviews import CnvAcmgCriterion

    assert p.clamp_points("loss", "2A", float("nan")) == 0.0
    assert p.clamp_points("loss", "2A", float("inf")) == 0.0
    with pytest.raises(ValidationError):
        CnvAcmgCriterion(code="2A", points=float("nan"), accepted=True)
    with pytest.raises(ValidationError):
        CnvAcmgCriterion(code="2A", points=float("inf"), accepted=True)


def test_criteria_missing_the_accepted_flag_are_ignored() -> None:
    # An incomplete criterion (no `accepted`) must not score → stays VUS.
    total, key, _ = p.compute_classification("loss", [{"code": "2A", "points": 1.0}])
    assert total == 0.0
    assert key == "cnv_class_3"


@pytest.mark.parametrize(
    ("criterion", "total", "key"),
    [
        # 2A allows exactly 1.0: the unreadable value, read as 0, is clamped up to it.
        pytest.param({"code": "2A", "points": "not-a-number"}, 1.0, "cnv_class_5", id="fixed-range"),
        # 2C-2 allows 0 to 0.45: the unreadable value scores nothing.
        pytest.param({"code": "2C-2", "points": "not-a-number"}, 0.0, "cnv_class_3", id="range-from-zero"),
        pytest.param({"code": "2C-2", "points": None}, 0.0, "cnv_class_3", id="none"),
    ],
)
def test_malformed_points_value_does_not_crash_the_classifier(criterion: dict, total: float, key: str) -> None:
    # A non-numeric points value must be handled gracefully (coerced, then clamped
    # to the criterion's allowed range) — a valid classification, never a crash.
    scored, class_key, label = p.compute_classification("loss", [{**criterion, "accepted": True}])
    assert (scored, class_key, label) == (total, key, p.CLASS_LABELS[key])


def test_a_code_outside_the_catalogue_scores_nothing() -> None:
    # The save refuses an unknown code (structural_variant_review_pg); the scorer itself
    # never lets one add points, whatever it claims.
    assert p.clamp_points("loss", "9Z", 5.0) == 0.0
    assert p.clamp_points("gain", "2D-2", 0.9) == 0.0  # a loss-only code
    total, key, _ = p.compute_classification("loss", [{"code": "9Z", "points": 5.0, "accepted": True}])
    assert (total, key) == (0.0, "cnv_class_3")
