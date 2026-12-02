"""The signed record freezes the members the analysis read (``members``), each with its tissue.

One person may be sampled more than once (blood, and a muscle biopsy for a mitochondrial
disorder): each DNA is a member of its own, linked to the others as the same individual and told
apart by the tissue it was taken from (``sample_tissue``). So that a signed analysis says which
sample of whom, and of which tissue, each result is of, the record's ``members`` section
(``signed_record_sections.analysis_members``) holds each member whose sample the analysis read:
its role, sex and affected status, its tissue and the other samples of its person. A sample only
another analysis's package lists is not read (``AnalysisScope.left_out_members``), and is not in
the section.

The section is bound into the content hash and compared whole by the sign-out check like every
section, so a tissue corrected, or a pedigree edited, after sign-out reads as a change.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import json
import types
from typing import Any

import pytest
from pydantic import ValidationError

from backend.app.schemas.signed_record import ReportSnapshotBody
from backend.app.services import report_signout_service as rss
from backend.app.services import signed_record_sections as srs
from backend.app.services.analysis_scope import AnalysisScope
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.tests._query_results import MappingRows as _Result
from backend.tests._signed_record_fixture import SIGNOUT_FIELDS, built, complete_body, json_of, quiet_body

FAMILY = "FAM_MITO"


def _member(sample_id: str, role: str, status: str, tissue: str | None) -> dict[str, Any]:
    return {
        "sample_uuid": f"uuid-{sample_id}",
        "sample_id": sample_id,
        "sex": "female",
        "tissue": tissue,
        "role": role,
        "clinical_status": status,
    }


def _context(*, left_out: frozenset[str] = frozenset()) -> FamilyMetadataContext:
    # The proband sampled in blood, muscle and liver, and her mother; in the family's order.
    rows = [
        _member("MOTHER", "mother", "unaffected", None),
        _member("PROBAND", "proband", "affected", "blood"),
        _member("PROBAND_L", "relative", "unknown", "liver"),
        _member("PROBAND_M", "relative", "unknown", "muscle"),
    ]
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id=FAMILY,
        project_ids=["project-uuid"],
        sample_rows=rows,
        relationship_rows=[
            {"relationship_type": "same_individual", "sample_id_a": "PROBAND", "sample_id_b": other}
            for other in ("PROBAND_L", "PROBAND_M")
        ],
        sample_uuid_to_name={row["sample_uuid"]: row["sample_id"] for row in rows},
        sample_name_to_uuid={row["sample_id"]: row["sample_uuid"] for row in rows},
        affected_sample_names=["PROBAND"],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
        scope=AnalysisScope(left_out_members=left_out),
    )


def _members(context: FamilyMetadataContext) -> list[dict[str, Any]]:
    return json_of(asyncio.run(srs.analysis_members(context)))["members"]


def test_each_member_the_analysis_read_is_frozen_with_its_tissue_and_its_persons_other_samples() -> None:
    members = _members(_context())

    assert members == [
        {
            "sample_id": "MOTHER",
            "role": "mother",
            "sex": "female",
            "clinical_status": "unaffected",
            "tissue": None,
            "same_individual_as": [],
        },
        {
            "sample_id": "PROBAND",
            "role": "proband",
            "sex": "female",
            "clinical_status": "affected",
            "tissue": "blood",
            "same_individual_as": ["PROBAND_L", "PROBAND_M"],
        },
        {
            "sample_id": "PROBAND_L",
            "role": "relative",
            "sex": "female",
            "clinical_status": "unknown",
            "tissue": "liver",
            "same_individual_as": ["PROBAND", "PROBAND_M"],
        },
        {
            "sample_id": "PROBAND_M",
            "role": "relative",
            "sex": "female",
            "clinical_status": "unknown",
            "tissue": "muscle",
            "same_individual_as": ["PROBAND", "PROBAND_L"],
        },
    ]
    # JSON-safe: it reads back from JSONB as it was hashed.
    assert json.loads(json.dumps(members)) == members


def test_a_sample_only_another_analysis_lists_is_neither_a_member_nor_another_sample_of_its_person() -> None:
    members = _members(_context(left_out=frozenset({"PROBAND_L"})))

    assert [member["sample_id"] for member in members] == ["MOTHER", "PROBAND", "PROBAND_M"]
    assert {member["sample_id"]: member["same_individual_as"] for member in members} == {
        "MOTHER": [],
        "PROBAND": ["PROBAND_M"],
        "PROBAND_M": ["PROBAND"],
    }


def test_every_family_holds_the_members_and_the_check_compares_them() -> None:
    assert srs.MEMBERS.application is None
    assert srs.MEMBERS in srs.RECORD_SECTIONS
    assert "members" in rss.REPORT_CONTENT_SECTIONS


def test_the_record_admits_only_a_tissue_of_the_list() -> None:
    body = complete_body()
    body["members"]["members"][1]["tissue"] = "spleen"

    with pytest.raises(ValidationError):
        ReportSnapshotBody.model_validate(body)


def test_members_that_cannot_be_read_are_frozen_as_unavailable_and_named(monkeypatch) -> None:
    async def _fails(context):
        raise RuntimeError("SELECT ... WHERE sample = 'PROBAND-secret'")

    monkeypatch.setattr(srs, "analysis_members", _fails)
    # A savepoint that holds nothing: the section reads no table.
    session = types.SimpleNamespace(begin_nested=contextlib.nullcontext)

    section = asyncio.run(
        srs._guarded(session, srs.MEMBERS.unavailable, lambda: srs.analysis_members(_context()))  # type: ignore[arg-type]
    )

    # A fixed sentence, never the error's text, which may quote what it read.
    assert json_of(section) == {"unavailable": "The members the analysis read could not be read."}
    assert srs.record_section_gaps(built(ReportSnapshotBody, quiet_body(members=json_of(section)))) == [
        {"section": "members", "item": "Members", "reason": "The members the analysis read could not be read."}
    ]


# --- The content hash and the sign-out check -----------------------------------------------------


class _LatestSignout:
    """Answers the check's read of the latest sign-out with one stored row."""

    def __init__(self, snapshot: dict[str, Any]) -> None:
        # Stored the way sign_out_report stores it: JSON-encoded, read back from JSONB.
        self.row = {"version": 3, "content_hash": "h" * 64, "snapshot": json.loads(json.dumps({**SIGNOUT_FIELDS, **snapshot}))}

    async def execute(self, *args: Any, **kwargs: Any) -> _Result:
        return _Result([self.row])


def _check(monkeypatch, *, signed: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    async def _ctx(session, *, family_identifier, user, project_id=None):
        return types.SimpleNamespace(family_uuid="family-uuid", family_id=FAMILY)

    async def _snapshot(session, *, family_id, user, project_id=None, analysis_type=None):
        return ReportSnapshotBody.model_validate(copy.deepcopy(current))

    async def _holds_no_analysis(_session, _family_uuid):
        return []

    monkeypatch.setattr(rss, "build_family_metadata_context", _ctx)
    monkeypatch.setattr(rss, "build_report_snapshot", _snapshot)
    monkeypatch.setattr(rss, "family_signout_analyses", _holds_no_analysis)
    return asyncio.run(
        rss.compare_report_with_latest_signout(
            _LatestSignout(signed),  # type: ignore[arg-type]
            family_id=FAMILY,
            user=types.SimpleNamespace(username="analyst"),  # type: ignore[arg-type]
        )
    )


def _body(members: list[dict[str, Any]]) -> dict[str, Any]:
    return quiet_body(members={"members": members})


def test_the_members_are_bound_into_the_content_hash() -> None:
    signed = _members(_context())
    retissued = copy.deepcopy(signed)
    retissued[3]["tissue"] = "skin_fibroblasts"

    assert rss._canonical_hash(_body(signed)) != rss._canonical_hash(_body(retissued))
    # Through the JSONB round trip the section hashes as it was frozen.
    assert rss._canonical_hash(json.loads(json.dumps(_body(signed)))) == rss._canonical_hash(_body(signed))


def test_the_check_matches_the_members_as_signed(monkeypatch) -> None:
    signed = _members(_context())
    out = _check(monkeypatch, signed=_body(signed), current=_body(copy.deepcopy(signed)))

    assert (out["matches"], out["changed_sections"], out["not_captured"]) == (True, [], [])


@pytest.mark.parametrize(
    "change",
    [
        # The muscle sample's tissue corrected since.
        lambda members: members[3].update(tissue="skin_fibroblasts"),
        # The mother's affected status changed since.
        lambda members: members[0].update(clinical_status="affected"),
        # The liver sample no longer linked as the proband's.
        lambda members: members[1]["same_individual_as"].remove("PROBAND_L"),
    ],
)
def test_the_check_names_members_that_changed_since_sign_out(monkeypatch, change) -> None:
    signed = _members(_context())
    current = copy.deepcopy(signed)
    change(current)

    out = _check(monkeypatch, signed=_body(signed), current=_body(current))

    assert out["matches"] is False
    assert out["changed_sections"] == ["members"]
