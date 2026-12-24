"""The causal variants and carrier tests a package file states (REQ-PGT-016), from the file to the family's
indication: what the format holds, which test it refuses, which variant refuses the package, and that an import
over a family that holds its own leaves those and says so (the rule: ``test_causal_variants.py``).

The session answers from the rows it is given (``test_manifest_roi_unresolved``). Synthetic values only.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.services import family_package_registration, family_package_roi, ped_service
from backend.app.services.coga_package_manifest import package_manifest
from backend.app.services.family_package_common import ImportRefused, PackageManifest
from backend.app.services.family_package_pgt_metadata import _manifest_indication_statuses
from backend.tests._family_import_fakes import admin_user
from backend.tests.test_coga_package_manifest import _package
from backend.tests.test_manifest_roi_unresolved import (
    ASSEMBLY,
    PROJECT,
    _apply,
    _bundle,
    _EARLIER,
    _no_gene_is_renamed,
    _READ_INDICATIONS,
    _Session,
    audit_events,
)

__all__ = ["_no_gene_is_renamed", "audit_events"]

GENE = {"hgnc_symbol": "CFTR", "gene_id": "ENST1", "chr": "chr7", "start": 1_000, "end": 2_000}
FATHERS = {"chr": "chr7", "pos": 1_500, "ref": "G", "alt": "A", "name": "c.10G>A", "carried_by": "father"}
MOTHERS = {"name": "Deletion of exons 2 and 3", "carried_by": "mother"}
# Each member's own statuses, as the import reads them.
OWN = [
    {"sample_id": name, "clinical_status": "unknown", "carrier_status": "unknown", "carrier_type": None, "carrier_evidence": {}}
    for name in ("FATHER1", "MOTHER1")
]
# As the family's indication holds it.
FATHERS_HELD = {**FATHERS, "chr": "7"}


def _indication(**fields: Any) -> dict[str, Any]:
    return {
        "causal_variants": [FATHERS, MOTHERS],
        "members": {
            "FATHER1": {"carrier_status": "carrier", "carrier_type": "proven", "carrier_test": {"variants": [1], "report": "R-1"}},
            "MOTHER1": {"carrier_status": "carrier", "carrier_type": "proven", "carrier_test": {"variants": [2], "report": "R-2"}},
        },
        **fields,
    }


def _written(session: _Session) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """The causal variants of the indication the import wrote, and each member's evidence."""
    [indication] = session.indications()
    [members] = [params for sql, params in session.statements if sql.startswith("INSERT INTO family_indication_members")]
    return (
        [{key: value for key, value in one.items() if value is not None} for one in json.loads(indication["causal_variants"])],
        {member["sample_id"]: json.loads(member["carrier_evidence"]) for member in members},
    )


def test_the_package_file_states_the_variants_and_each_members_test() -> None:
    package = _package(
        analysis_type="pgt",
        family={"family_id": "FAM001", "indications": [{"roi": "CFTR", **_indication()}]},
        members=[{"sample_id": name, "sex": sex} for name, sex in (("FATHER1", "male"), ("MOTHER1", "female"))],
        datasets={},
    )
    [indication] = PackageManifest.model_validate(package_manifest(package)).indications
    assert [variant.model_dump(exclude_none=True) for variant in indication.causal_variants] == [FATHERS_HELD, MOTHERS]
    assert indication.members["MOTHER1"].carrier_test is not None
    assert indication.members["MOTHER1"].carrier_test.model_dump() == {"variants": [2], "report": "R-2"}


@pytest.mark.parametrize(
    ("statuses", "message"),
    [
        ({"carrier_test": {"report": "R-1"}}, "FATHER1 a carrier test, but no carrier status it gave"),
        (
            {"carrier_status": "not_carrier", "carrier_test": {"variants": [2], "report": "R-1"}},
            "FATHER1 a test for causal variant 2, which the indication does not name",
        ),
        ({"carrier_status": "not_carrier", "carrier_test": {"variants": [1], "report": "R-1"}}, None),
    ],
)
def test_a_test_the_indication_cannot_hold_refuses_the_package(statuses: dict[str, Any], message: str | None) -> None:
    bundle = _bundle("CFTR", indication=_indication(causal_variants=[FATHERS], members={"FATHER1": statuses}))
    _derived, errors, _warnings = _manifest_indication_statuses(bundle.manifest, bundle.ped)
    assert [(error.code, error.message, error.sample_id) for error in errors] == (
        [("manifest_carrier_test", f"indications[0].members gives {message}", "FATHER1")] if message else []
    )


def test_a_test_of_a_status_the_import_derives_is_taken() -> None:
    # The model makes the affected parent a carrier, so the test has the status it gave.
    members = {"FATHER1": {"carrier_test": {"variants": [1], "report": "R-1"}}}
    indication = _indication(inheritance_model="AR", affected_parents=["FATHER1"], members=members)
    bundle = _bundle("CFTR", indication=indication, ped=(
        "FAM001 FATHER1 0 0 1 -9\nFAM001 MOTHER1 0 0 2 -9\nFAM001 EMB1 FATHER1 MOTHER1 1 -9\n"
    ))
    _derived, errors, _warnings = _manifest_indication_statuses(bundle.manifest, bundle.ped)
    assert errors == []


def _checked(*variants: dict[str, Any], roi: str | None = "CFTR") -> tuple[str | None, list[tuple[str, str]]]:
    session = _Session({"FROM projects": [{"assembly_id": ASSEMBLY, "assembly_name": "GRCh38"}], "FROM genes": [GENE]})
    refused, warnings = asyncio.run(
        family_package_roi.causal_variant_issues(
            session,  # type: ignore[arg-type]
            bundle=_bundle(roi, indication={"inheritance_model": "AR", "causal_variants": list(variants)}),
            project_id=PROJECT,
            family_id="FAM001",
        )
    )
    return refused, [(issue.code, issue.message) for issue in warnings]


def test_a_variant_on_another_chromosome_refuses_the_package_and_one_beside_the_region_is_a_warning() -> None:
    assert _checked(FATHERS, MOTHERS) == (None, [])
    assert _checked() == (None, [])
    assert _checked({**FATHERS, "chr": "8"}) == (
        "The package's indication 1: causal variant 1 is not on the chromosome of the region of interest. "
        "Correct the package's indication (Correct…).",
        [],
    )
    # Without a region of interest nothing tells the chromosome.
    assert _checked({**FATHERS, "chr": "8"}, roi=None) == (None, [])
    assert _checked(MOTHERS, {**FATHERS, "pos": 9_000}) == (
        None,
        [
            (
                "package_causal_variant_outside",
                "The package's indication 1: causal variant 2 outside the region of interest. "
                "Check the variant and the region.",
            )
        ],
    )


def test_the_registration_refuses_it_before_anything_is_written(monkeypatch: pytest.MonkeyPatch) -> None:
    async def project(*_args: Any) -> str:
        return PROJECT

    async def no_family(*_args: Any, **_kwargs: Any) -> None:
        return None

    async def issues(*_args: Any, **_kwargs: Any) -> tuple[str, list[Any]]:
        return "The package's indication 1: causal variant 1 is misplaced.", []

    monkeypatch.setattr(ped_service, "_resolve_accessible_project_id", project)
    monkeypatch.setattr(family_package_registration, "_fetch_existing_family", no_family)
    monkeypatch.setattr(family_package_registration, "causal_variant_issues", issues)
    session = _Session()

    with pytest.raises(ImportRefused, match="causal variant 1 is misplaced"):
        asyncio.run(
            family_package_registration._ensure_family_from_ped(
                session,  # type: ignore[arg-type]
                bundle=_bundle("CFTR"),
                project_id=PROJECT,
                user=admin_user(),
                validation=SimpleNamespace(family_id="FAM001"),  # type: ignore[arg-type]
            )
        )
    assert session.statements == []


def test_the_import_writes_them_on_the_indication() -> None:
    session = _Session({"FROM genes": [GENE], "FROM family_members": OWN})
    assert _apply(session, "CFTR", indication=_indication()) == []
    variants, evidence = _written(session)
    assert variants == [FATHERS_HELD, MOTHERS]
    assert evidence == {
        "FATHER1": {"test": {"report": "R-1", "variants": [1]}},
        "MOTHER1": {"test": {"report": "R-2", "variants": [2]}},
    }


def test_an_import_over_the_family_keeps_what_a_person_entered_and_says_so() -> None:
    entered = {**FATHERS_HELD, "pos": 1_600, "name": None}
    evidence = {"derived_from": "indications[0].affected_parents", "test": {"variants": [1], "report": "R-9"}}
    session = _Session(
        {
            "FROM genes": [GENE],
            "FROM family_members": OWN,
            _READ_INDICATIONS: [{**_EARLIER, "roi_start": 1_000, "roi_end": 2_000, "causal_variants": [entered]}],
            "FROM family_indication_members": [
                {"indication_id": "indication-1", "sample_id": "FATHER1", "clinical_status": "unknown",
                 "carrier_status": "carrier", "carrier_type": "proven", "carrier_evidence": evidence, "pgt_role": None},
            ],
        }
    )

    [issue] = _apply(session, "CFTR", indication=_indication())

    assert issue.code == "manifest_causal_variants_kept"
    assert "the causal variants, the carrier test of FATHER1, the carrier test of MOTHER1." in issue.message
    variants, written = _written(session)
    assert [one["pos"] for one in variants] == [1_600]
    # The father's test as it was entered; the mother's was for a variant the family does not keep.
    assert written["FATHER1"]["test"] == {"variants": [1], "report": "R-9"} and "test" not in written["MOTHER1"]


def test_an_import_that_moves_the_region_says_that_the_familys_variants_stay() -> None:
    held = {**_EARLIER, "causal_variants": [{**FATHERS_HELD, "pos": 117_559_590}]}
    session = _Session({"FROM genes": [GENE], "FROM family_members": OWN, _READ_INDICATIONS: [held]})
    assert [issue.code for issue in _apply(session, "CFTR")] == ["manifest_causal_variants_region"]
    assert [one["pos"] for one in _written(session)[0]] == [117_559_590]
