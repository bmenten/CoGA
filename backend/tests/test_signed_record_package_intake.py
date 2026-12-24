"""What the signed analysis record freezes of the package the family was delivered in: each delivery the
analysis was imported from, and every correction made at intake (``package_intake``)."""

from __future__ import annotations

import asyncio
import types
from typing import Any

import pytest

from backend.app.services import signed_record_sections as srs
from backend.app.services.signout_scope import SignoutScope
from backend.tests._query_results import FragmentSession as _Session
from backend.tests._signed_record_fixture import json_of

_CONTEXT = types.SimpleNamespace(family_uuid="11111111-1111-1111-1111-111111111111")


def test_the_record_names_the_delivered_package_and_every_correction_made_at_intake() -> None:
    delivery = {
        "id": "d1",
        "run_id": "RUN1",
        "marker_sha256": "a" * 64,
        "package_fingerprint": "b" * 64,
        "revision": 2,
        "package_sha256": "c" * 64,
        "corrections": [
            {
                "revision": 2,
                "changes": [{"path": ["members", "PROBAND", "sex"], "kind": "pipeline_used", "before": "male", "after": "female"}],
                "reason": "The request form gives another sex.",
                "by": "superuser",
                "at": "2026-11-10T12:00:00+00:00",
            },
            {
                "revision": 1,
                "changes": [
                    {"path": ["members", "PROBAND", "clinical_status"], "kind": "laboratory", "before": None, "after": "affected"},
                    "not a change",
                ],
                "reason": "From the request form.",
                "by": "superuser",
                "at": "2026-11-10T11:00:00+00:00",
            },
            "not a correction",
        ],
    }
    # A family imported for two analyses, each from a delivery of its own, and a record of a third
    # imported from no delivery.
    records = {
        "monogenic_nipt": {"delivery": delivery},
        "conventional_nipt": {"delivery": {"id": "d0", "corrections": []}},
        "unspecified": {"folder_path": "/imports/F1"},
    }
    session = _Session({"package_imports": [{"package_imports": records}]})

    intake = json_of(asyncio.run(srs.package_intake(session, _CONTEXT)))  # type: ignore[arg-type]

    conventional = {
        "analysis_type": "conventional_nipt",
        "id": "d0",
        "run_id": None,
        "package_file_sha256": None,
        "package_fingerprint": None,
        "revision": None,
        "package_sha256": None,
        "corrections": [],
    }
    assert intake == {
        "deliveries": [conventional, {
            "analysis_type": "monogenic_nipt",
            "id": "d1",
            "run_id": "RUN1",
            "package_file_sha256": "a" * 64,
            "package_fingerprint": "b" * 64,
            "revision": 2,
            "package_sha256": "c" * 64,
            "corrections": [
                {
                    "revision": 1,
                    "reason": "From the request form.",
                    "by": "superuser",
                    "at": "2026-11-10T11:00:00+00:00",
                    "changes": [
                        {"path": "members.PROBAND.clinical_status", "kind": "laboratory", "before": None, "after": "affected"}
                    ],
                },
                {
                    "revision": 2,
                    "reason": "The request form gives another sex.",
                    "by": "superuser",
                    "at": "2026-11-10T12:00:00+00:00",
                    "changes": [
                        {"path": "members.PROBAND.sex", "kind": "pipeline_used", "before": "male", "after": "female"}
                    ],
                },
            ],
        }]
    }
    assert session.executed[0][1] == {"family_uuid": _CONTEXT.family_uuid}


def test_a_sign_out_of_one_analysis_holds_its_own_delivery_and_one_of_no_analysis() -> None:
    records = {
        "monogenic_nipt": {"delivery": {"id": "d1", "corrections": []}},
        "conventional_nipt": {"delivery": {"id": "d0", "corrections": []}},
        # A package that named no analysis: every analysis's.
        "unspecified": {"delivery": {"id": "d2", "corrections": []}},
    }
    scope = SignoutScope(
        analysis="conventional_nipt", own={}, held=frozenset({"conventional_nipt", "monogenic_nipt"})
    )
    session = _Session({"package_imports": [{"package_imports": records}]})
    intake = json_of(asyncio.run(srs.package_intake(session, _CONTEXT, scope)))  # type: ignore[arg-type]
    assert [(entry["analysis_type"], entry["id"]) for entry in intake["deliveries"]] == [
        ("conventional_nipt", "d0"),
        ("unspecified", "d2"),
    ]


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [{"package_imports": None}],
        [{"package_imports": "null"}],
        [{"package_imports": {"unspecified": {"delivery": None}}}],
    ],
)
def test_a_family_not_imported_from_a_delivery_holds_none(rows: list[dict[str, Any]]) -> None:
    intake = json_of(asyncio.run(srs.package_intake(_Session({"package_imports": rows}), _CONTEXT)))  # type: ignore[arg-type]
    assert intake == {"deliveries": []}
