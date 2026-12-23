"""The PGT pipeline's own kinship beside CoGA's (``services/pipeline_kinship``): what is read of the
stored table, which check gets which pair, and the note where the two place a pair in another degree.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from backend.app.services.pipeline_kinship import add_pipeline_kinship, stored_pipeline_kinship
from backend.app.services.sample_integrity_qc import RelatednessCheck, kinship_degree

PAIR = {"sample_a": "FATHER1", "sample_b": "EMB1", "kinship": 0.243, "n_snp": 5000, "het_het": 0.02, "ibs0": 0.0004}


def _check(sample_a: str = "EMB1", sample_b: str = "FATHER1", *, kinship: float = 0.24, inferred: str = "parent-child"):
    return RelatednessCheck(sample_a, sample_b, "parent-child", inferred, kinship, 0.001, 20_000, "pass", "As recorded.")


@pytest.mark.parametrize(
    ("kinship", "degree"),
    [
        (0.5, "duplicate"),
        (0.354, "first-degree"),
        (0.25, "first-degree"),
        (0.177, "second-degree"),
        (0.0884, "third-degree"),
        (0.0442, "unrelated"),
        (-0.1, "unrelated"),
    ],
)
def test_a_kinship_is_a_degree_on_kings_cut_points(kinship: float, degree: str) -> None:
    assert kinship_degree(kinship) == degree


def test_the_table_is_read_for_the_analysis_whose_package_held_it() -> None:
    metadata = {"pipeline_qc": {"analysis": "pgt", "kinship": [PAIR]}}
    assert stored_pipeline_kinship(metadata, ("pgt", "unspecified")) == [PAIR]
    assert stored_pipeline_kinship(metadata, ("long_read_wgs",)) == []
    assert stored_pipeline_kinship({}, ("pgt",)) == []


def test_a_pair_gets_the_pipelines_value_whichever_sample_it_names_first() -> None:
    check, other = _check(), _check("MOTHER", "FATHER1")
    add_pipeline_kinship([check, other], [PAIR])
    beside = check.pipeline_kinship
    assert beside is not None
    assert (beside.kinship, beside.ibs0_rate, beside.sites, beside.degree, beside.note) == (
        0.243, 0.0004, 5000, "first-degree", None,
    )
    # A pair the table does not hold has none, and the verdict stays CoGA's.
    assert other.pipeline_kinship is None
    assert check == replace(_check(), pipeline_kinship=beside)


def test_another_degree_is_noted_and_changes_no_verdict() -> None:
    check = _check(kinship=0.01, inferred="unrelated")
    add_pipeline_kinship([check], [PAIR])
    assert check.pipeline_kinship is not None and check.pipeline_kinship.note is not None
    assert check.pipeline_kinship.note.startswith(
        "The PGT pipeline's KING reads this pair as first-degree (kinship 0.243), CoGA as unrelated (kinship 0.010)"
    )
    assert (check.status, check.message) == ("pass", "As recorded.")


def test_a_parent_and_a_sibling_are_one_degree() -> None:
    # KING's kinship alone does not tell them apart; CoGA does, by the sites without a shared allele.
    check = _check(kinship=0.25, inferred="sibling")
    add_pipeline_kinship([check], [PAIR])
    assert check.pipeline_kinship is not None and check.pipeline_kinship.note is None


def test_a_pair_coga_could_not_place_has_nothing_to_differ_from() -> None:
    check = _check(kinship=0.0, inferred="indeterminate")
    add_pipeline_kinship([check], [{**PAIR, "n_snp": None, "ibs0": None}])
    assert check.pipeline_kinship is not None
    assert check.pipeline_kinship.note is None
    assert (check.pipeline_kinship.sites, check.pipeline_kinship.ibs0_rate) == (None, None)
