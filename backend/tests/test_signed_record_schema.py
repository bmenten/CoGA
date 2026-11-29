"""The signed record's contract (``schemas/signed_record.py``): a complete snapshot validates
and comes back as it went in, a key the contract does not name or one it names that is
missing is refused, a section frozen as unavailable and one application's section held as
null validate, and the sign-out freezes the model's JSON."""

from __future__ import annotations

import copy
from typing import Any

import pytest
from pydantic import ValidationError

from backend.app.schemas.signed_record import ReportSnapshot, ReportSnapshotBody
from backend.app.services.signed_record_sections import RECORD_SECTIONS, REFERENCE_DATA_PARTS
from backend.tests._signed_record_fixture import complete_body, complete_snapshot


def _dump(model: Any) -> dict[str, Any]:
    return model.model_dump(mode="json")


def test_a_complete_record_validates_and_comes_back_as_it_went_in() -> None:
    # What is hashed and stored is the model's JSON: so a record must round-trip without a
    # value changing (an integer stays an integer, a time stays the string it was frozen as).
    snapshot = complete_snapshot()
    assert _dump(ReportSnapshot.model_validate(snapshot)) == snapshot
    body = complete_body()
    assert _dump(ReportSnapshotBody.model_validate(body)) == body


@pytest.mark.parametrize(
    "path",
    [
        (),
        ("drift", "drifted", 0),
        ("sample_qc",),
        ("reported_variants", 0),
        ("reported_variants", 0, "evidence_snapshot"),
        ("variant_descriptions", "small", 0, "genotypes", 0),
        ("repeat_expansions", "loci", 0, "calls", 0, "alleles", 0),
        ("paraphase", "genes", 0, "samples", 0),
        ("nipt", "variants", 0),
        ("nipt", "checks", "fetal_sex"),
        ("cnipt", "samples", 0, "inputs"),
        ("repeat_expansion_reviews", 0, "drift"),
        ("unreviewed_findings", 0, "samples", 0),
        ("package_intake", "deliveries", 0, "corrections", 0, "changes", 0),
    ],
)
def test_a_key_the_contract_does_not_name_is_refused(path: tuple) -> None:
    # A writer that freezes a key the contract does not name fails the sign-out, so the
    # signed view never leaves a part of the record out without a trace.
    snapshot = complete_snapshot()
    holder: Any = snapshot
    for step in path:
        holder = holder[step]
    holder["not_in_the_contract"] = 1
    with pytest.raises(ValidationError, match="not_in_the_contract"):
        ReportSnapshot.model_validate(snapshot)


@pytest.mark.parametrize("key", sorted(ReportSnapshot.model_fields))
def test_a_key_the_contract_names_is_required(key: str) -> None:
    snapshot = complete_snapshot()
    del snapshot[key]
    with pytest.raises(ValidationError, match=key):
        ReportSnapshot.model_validate(snapshot)


def test_the_contract_names_every_record_section() -> None:
    assert {section.key for section in RECORD_SECTIONS} <= set(ReportSnapshotBody.model_fields)


@pytest.mark.parametrize("section", [section.key for section in RECORD_SECTIONS if section.key != "reference_data"])
def test_a_section_frozen_as_unavailable_validates(section: str) -> None:
    snapshot = complete_snapshot()
    snapshot[section] = {"unavailable": "The section could not be read."}
    assert _dump(ReportSnapshot.model_validate(snapshot))[section] == {"unavailable": "The section could not be read."}


@pytest.mark.parametrize("part", sorted(REFERENCE_DATA_PARTS))
def test_a_reference_data_part_frozen_as_unavailable_validates(part: str) -> None:
    snapshot = complete_snapshot()
    snapshot["reference_data"][part] = {"unavailable": "The part could not be read."}
    assert _dump(ReportSnapshot.model_validate(snapshot))["reference_data"][part] == {
        "unavailable": "The part could not be read."
    }


def test_one_applications_section_is_null_in_every_other_record() -> None:
    snapshot = complete_snapshot()
    for key in ("pgt_analysis", "nipt", "cnipt"):
        snapshot[key] = None
    assert all(_dump(ReportSnapshot.model_validate(snapshot))[key] is None for key in ("pgt_analysis", "nipt", "cnipt"))


def test_a_sequencing_qc_frozen_as_unavailable_validates() -> None:
    snapshot = complete_snapshot()
    snapshot["sequencing_qc"] = {"analyses": {}, "unavailable": "QC thresholds could not be resolved"}
    assert _dump(ReportSnapshot.model_validate(snapshot))["sequencing_qc"] == snapshot["sequencing_qc"]


def test_a_value_in_another_shape_than_the_writer_freezes_is_refused() -> None:
    # The time a classification was made is frozen as text; a stamp that is not, and a count
    # that is not a whole number, are refused.
    snapshot = complete_snapshot()
    snapshot["drift"]["drifted"][0]["classified_at"] = 1_700_000_000
    with pytest.raises(ValidationError, match="classified_at"):
        ReportSnapshot.model_validate(snapshot)
    snapshot = complete_snapshot()
    snapshot["sample_qc"]["autosomal_sites"] = "many"
    with pytest.raises(ValidationError, match="autosomal_sites"):
        ReportSnapshot.model_validate(snapshot)


def test_the_fixture_is_not_shared_between_tests() -> None:
    first, second = complete_snapshot(), complete_snapshot()
    first["family_id"] = "OTHER"
    assert second["family_id"] == "FAM001" and copy.deepcopy(second) == complete_snapshot()
