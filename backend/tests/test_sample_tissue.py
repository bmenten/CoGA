"""A sample's tissue (``sample_tissue``): always optional, one of CoGA's fixed list. The list is the
database's (``samples.tissue``'s CHECK constraint); the package names it per member and the import
carries it from the package's members, through the pedigree rows of its manifest, into the members
it stores; a merge fills a tissue the family does not know, and the members editor sets, corrects
or clears it. Its audit is tested in ``test_family_structure_audit.py``, a delivery's correction of
it in ``test_import_delivery_revisions.py``."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from backend.app.schemas import FamilyMemberUpdate
from backend.app.services.coga_package_manifest import package_manifest
from backend.app.services.coga_package_reader import read_coga_package
from backend.app.services.family_member_management_service import _member_update_payload
from backend.app.services.family_package_common import PackageManifest
from backend.app.services.family_package_manifest import (
    _manifest_added_ped_rows,
    _parse_ped_text_strict,
    _ped_members_for_import,
    ped_member_entries,
)
from backend.app.services.family_structure_service import (
    _apply_member_update,
    _package_member_fields,
    _unknown_values_filled,
)
from backend.app.services.sample_tissue import TISSUES, known_tissue

_ASSAY_BASELINE = Path(__file__).resolve().parents[1] / "db" / "schema" / "postgres" / "03_assay.sql"


def _package(*members: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema": "coga-package/1",
        "status": "complete",
        "written_at": "2026-12-02T09:00:00Z",
        "pipeline": {"name": "lrsvar", "version": "1", "run_id": "RUN1"},
        "project": "MITO",
        "assembly": "GRCh38",
        "analysis_type": "long_read_adaptive_sampling",
        "family": {"family_id": "FAM001"},
        "members": list(members),
        "datasets": {},
        "files": [{"path": "snv/PROBAND.vcf.gz", "size": 1}],
    }


def test_the_list_is_the_one_the_database_admits() -> None:
    check = re.search(r"samples_tissue_check CHECK \(\(tissue = ANY \(ARRAY\[(.*?)\]\)\)\)", _ASSAY_BASELINE.read_text())
    assert check is not None
    assert tuple(re.findall(r"'([a-z_]+)'::text", check.group(1))) == TISSUES


def test_a_value_of_the_list_is_a_tissue_and_anything_else_none() -> None:
    assert known_tissue("muscle") == "muscle"
    assert [known_tissue(value) for value in ("Muscle", "spleen", "", None, 1)] == [None] * 5


def test_a_package_member_names_a_tissue_of_the_list_and_another_is_refused_without_quoting_it() -> None:
    read = read_coga_package(json.dumps(_package({"sample_id": "PROBAND", "sex": "female", "tissue": "blood"})).encode())
    assert read.issues == [] and read.package is not None
    assert read.package.members is not None and read.package.members[0].tissue == "blood"

    read = read_coga_package(json.dumps(_package({"sample_id": "PROBAND", "sex": "female", "tissue": "SECRET-1"})).encode())
    assert [(issue.code, issue.location) for issue in read.issues] == [("package_field_invalid", "members[0].tissue")]
    assert "SECRET-1" not in read.issues[0].message


def test_a_members_tissue_reaches_the_members_the_import_stores() -> None:
    read = read_coga_package(
        json.dumps(
            _package(
                {"sample_id": "PROBAND", "sex": "female", "role": "proband", "clinical_status": "affected", "tissue": "blood"},
                {"sample_id": "PROBAND_M", "sex": "female", "role": "relative", "tissue": "muscle", "same_individual_as": ["PROBAND"]},
                {"sample_id": "MOTHER", "sex": "female", "role": "mother"},
            )
        ).encode()
    )
    assert read.package is not None

    manifest = package_manifest(read.package)
    assert [entry.get("tissue") for entry in manifest["family"]["add_members"]] == ["blood", "muscle", None]

    rows, errors = _manifest_added_ped_rows(PackageManifest.model_validate(manifest), family_id="FAM001")
    assert errors == []
    assert rows[1] == "FAM001 PROBAND_M 0 0 2 0 role=relative tissue=muscle"

    ped, ped_errors = _parse_ped_text_strict("\n".join(rows) + "\n")
    assert ped is not None and ped_errors == []
    stored = {member["sample_id"]: member["tissue"] for member in _ped_members_for_import(ped)}
    assert stored == {"PROBAND": "blood", "PROBAND_M": "muscle", "MOTHER": None}
    # Discover drafts a PED's tissue column into the package it proposes.
    entries, _carriers = ped_member_entries(ped)
    assert [entry.get("tissue") for entry in entries] == ["blood", "muscle", None]


def test_an_added_member_with_a_tissue_off_the_list_is_an_error() -> None:
    manifest = PackageManifest.model_validate({"family": {"add_members": [{"sample_id": "PROBAND", "tissue": "spleen"}]}})

    rows, errors = _manifest_added_ped_rows(manifest, family_id="FAM001")

    assert rows == []
    assert [error.code for error in errors] == ["manifest_added_member_invalid"]


def test_a_package_that_names_no_tissue_leaves_the_recorded_one() -> None:
    named = _package_member_fields({"sample_id": "PROBAND", "sex": "female", "tissue": "liver"})
    unnamed = _package_member_fields({"sample_id": "PROBAND", "sex": "female", "tissue": None})

    assert named["tissue"] == "liver"
    assert "tissue" not in unnamed


def test_a_merge_fills_an_unknown_sex_or_tissue_and_keeps_what_the_family_knows() -> None:
    package = {"sex": "female", "tissue": "muscle"}

    assert _unknown_values_filled({"sex": "und", "tissue": None}, package) == package
    assert _unknown_values_filled({"sex": "female", "tissue": "blood"}, package) == {}
    assert _unknown_values_filled({"sex": "und", "tissue": "blood"}, {"sex": "und"}) == {}


def test_the_editor_sets_corrects_or_clears_a_tissue_and_one_left_out_is_kept() -> None:
    for update, expected in (
        (FamilyMemberUpdate(tissue="liver"), {"sample_id": "PROBAND", "tissue": "liver"}),
        (FamilyMemberUpdate(tissue=None), {"sample_id": "PROBAND", "tissue": None}),
        (FamilyMemberUpdate(sex="female"), {"sample_id": "PROBAND", "sex": "female"}),
    ):
        payload = _member_update_payload(sample_id="PROBAND", update=update)
        assert payload.model_dump(exclude_unset=True) == expected

    # A tissue changes the member, neither its pedigree nor its statuses: no analysis is stale.
    member = {"sample_id": "PROBAND", "sex": "female", "tissue": "blood"}
    assert _apply_member_update(member, {"tissue": "liver"}) == (False, False)
    assert member["tissue"] == "liver"
    _apply_member_update(member, {"tissue": None})
    assert member["tissue"] is None
    _apply_member_update(member, {"sex": "female"})
    assert member["tissue"] is None
