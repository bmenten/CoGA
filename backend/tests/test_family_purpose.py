"""What a family is in CoGA for (``services/family_purpose.py``): the purposes the database admits
are the ones the pages name, a package never changes an existing family's, and the recurrence
filter is never applied without the families it leaves out. The counts themselves are in
``integration/test_family_purpose_integration.py``. Synthetic values only."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, get_args

import pytest

from backend.app.schemas.families import FamilyPurpose
from backend.app.services import coga_package
from backend.app.services.clickhouse_variant_queries import _small_callset_recurrence_clause
from backend.app.services.family_purpose import PURPOSE_LABELS, purpose_conflict_message
from backend.app.services.family_variant_filters import SmallVariantQueryFilters

_BASELINE = Path(__file__).resolve().parents[1] / "db" / "schema" / "postgres" / "03_assay.sql"


def test_the_database_the_api_and_the_package_name_the_same_purposes() -> None:
    [admitted] = re.findall(r"CONSTRAINT families_purpose_check CHECK \((.+)\),", _BASELINE.read_text())
    assert re.findall(r"'([a-z]+)'::text", admitted) == list(get_args(FamilyPurpose)) == list(PURPOSE_LABELS)
    assert get_args(coga_package.FamilyPurpose) == get_args(FamilyPurpose)


def test_a_package_that_gives_an_existing_family_another_purpose_is_refused() -> None:
    assert purpose_conflict_message("FAM1", held="patient", stated="eqa") == (
        "The package gives family 'FAM1' the purpose EQA; CoGA holds it as Patient. Change the purpose on the "
        "family page, or correct the package."
    )
    # The same, or none: the family keeps its own.
    assert purpose_conflict_message("FAM1", held="eqa", stated="eqa") is None
    assert purpose_conflict_message("FAM1", held="eqa", stated=None) is None


def test_the_recurrence_filter_is_not_applied_without_the_families_that_do_not_count() -> None:
    context: Any = type("Context", (), {"assembly_name": "GRCh38", "family_uuid": "own"})()
    params: dict[str, Any] = {}
    with pytest.raises(ValueError, match="uncounted_families"):
        _small_callset_recurrence_clause(
            context, SmallVariantQueryFilters(page=1, page_size=10, max_callset_families=1), params=params, family_rows=["1"]
        )
    _small_callset_recurrence_clause(
        context,
        SmallVariantQueryFilters(page=1, page_size=10, max_callset_families=1, uncounted_families=["control"]),
        params=params,
        family_rows=["1"],
    )
    assert params["uncounted_families"] == ("own", "control")
