"""A member's affected status is read from its clinical status alone (``services/clinical_status.py``):
every value the baseline's check allows, and what a reader passes when a row has none."""

import pytest

from app.services.clinical_status import is_affected, is_unaffected
from app.services.pedigree_text import phenotype_code


@pytest.mark.parametrize(
    ("clinical_status", "affected", "unaffected", "ped_phenotype"),
    [
        ("affected", True, False, "2"),
        ("unaffected", False, True, "1"),
        ("unknown", False, False, "0"),
        (None, False, False, "0"),
    ],
)
def test_each_clinical_status_reads_as_one_affected_status(
    clinical_status: str | None, affected: bool, unaffected: bool, ped_phenotype: str
) -> None:
    assert is_affected(clinical_status) is affected
    assert is_unaffected(clinical_status) is unaffected
    assert phenotype_code(clinical_status) == ped_phenotype


def test_the_rule_covers_every_status_the_baseline_allows() -> None:
    from typing import get_args

    from app.schemas.families import ClinicalStatus

    assert set(get_args(ClinicalStatus)) == {"affected", "unaffected", "unknown"}
