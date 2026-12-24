"""The signed record freezes what the analysis was asked (``clinical_question``).

The HPO terms of each member the analysis read, and the family's indications: each one's region
of interest, inheritance model and the statuses for its disorder of the members the analysis read
(``signed_record_question``). An annotation's free text (onset, evidence, note) is never in the
record. The section is bound into the content hash and compared whole by the sign-out check, so a
term added after sign-out reads as a change.
"""

from __future__ import annotations

import asyncio
import copy
import types
from typing import Any

import pytest

from backend.app.services import signed_record_question as srq
from backend.app.services.family_people import FamilyPeople
from backend.tests._query_results import FragmentSession
from backend.tests._signed_record_fixture import complete_body, json_of
from backend.tests._signout_check_fakes import check_against


def _term(sample_id: str, hpo_id: str, label: str, status: str = "present") -> dict[str, Any]:
    return {
        "sample_id": sample_id,
        "hpo_id": hpo_id,
        "label": label,
        "status": status,
        "onset": "At the age of three",
        "evidence": "Letter of the paediatrician",
        "note": "Seen again in May",
    }


_DELETION = {"chr": "7", "pos": 117559590, "ref": "ATCT", "alt": "A", "name": "c.1521_1523del", "carried_by": "both"}


def _status(sample_id: str, **statuses: Any) -> dict[str, Any]:
    return {
        "indication_id": "ind-1",
        "sample_id": sample_id,
        "clinical_status": "unknown",
        "carrier_status": "unknown",
        "carrier_type": None,
        "carrier_evidence": {"note": "By the mother's account"},
        "pgt_role": None,
        **statuses,
    }


def _question(answers: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    # The analysis read the mother and the proband; BROTHER is another analysis's sample.
    context = types.SimpleNamespace(
        family_uuid="family-uuid",
        sample_rows=[{"sample_id": sample} for sample in ("PROBAND", "MOTHER", "BROTHER")],
        people=FamilyPeople(people=(("MOTHER",), ("PROBAND",))),
    )
    return json_of(asyncio.run(srq.clinical_question(FragmentSession(answers), context)))


def test_the_terms_of_each_member_read_are_frozen_without_their_free_text() -> None:
    question = _question(
        {
            "FROM individual_hpo": [
                _term("BROTHER", "HP:0001250", "Seizure"),
                _term("MOTHER", "HP:0001252", "Hypotonia"),
                _term("PROBAND", "HP:0004322", "Short stature", "unknown"),
                _term("PROBAND", "HP:0001252", "Hypotonia", "absent"),
                _term("PROBAND", "HP:0001250", "Seizure"),
                _term("PROBAND", "HP:0001249", "Intellectual disability"),
            ]
        }
    )

    # In the family's order of samples; what a member has, then what it has not.
    assert question == {
        "phenotypes": [
            {
                "sample_id": "PROBAND",
                "terms": [
                    {"hpo_id": "HP:0001249", "label": "Intellectual disability", "status": "present"},
                    {"hpo_id": "HP:0001250", "label": "Seizure", "status": "present"},
                    {"hpo_id": "HP:0001252", "label": "Hypotonia", "status": "absent"},
                    {"hpo_id": "HP:0004322", "label": "Short stature", "status": "unknown"},
                ],
            },
            {
                "sample_id": "MOTHER",
                "terms": [{"hpo_id": "HP:0001252", "label": "Hypotonia", "status": "present"}],
            },
        ],
        "indications": [],
    }


def test_each_indication_is_frozen_with_its_region_model_and_the_statuses_of_the_members_read() -> None:
    row = {
        "id": "ind-1",
        "position": 1,
        "label": "Cystic fibrosis",
        "roi_query": "CFTR",
        "roi_label": "CFTR",
        "roi_source": "gene",
        "roi_assembly_id": "assembly-uuid",
        "roi_chr": "7",
        "roi_start": 117480025,
        "roi_end": 117668665,
        "inheritance_model": "AR",
        "clear_donor": None,
        "causal_variants": [_DELETION],
    }
    haemophilia = {
        **row,
        "id": "ind-2",
        "position": 2,
        "label": "Haemophilia A",
        "roi_query": "F8",
        **dict.fromkeys(("roi_label", "roi_source", "roi_assembly_id", "roi_chr", "roi_start", "roi_end")),
        "inheritance_model": "XLR",
        "clear_donor": "sperm",
        "causal_variants": [],
    }
    unresolved = {
        **row,
        "id": "ind-3",
        "position": 3,
        "label": "NOGENE",
        "roi_query": "NOGENE",
        **dict.fromkeys(("roi_label", "roi_source", "roi_assembly_id", "roi_chr", "roi_start", "roi_end")),
        "inheritance_model": None,
        "causal_variants": [],
    }
    question = _question(
        {
            "FROM family_indications": [row, haemophilia, unresolved],
            "FROM family_indication_members": [
                _status("BROTHER", clinical_status="affected"),
                _status(
                    "MOTHER", carrier_status="carrier", carrier_type="proven",
                    # What the status was derived from stays in CoGA; the test is frozen.
                    carrier_evidence={"derived_from": "indications[0].indexes", "test": {"variants": [1], "report": "R-7"}},
                ),
                _status("PROBAND", clinical_status="affected", pgt_role="index"),
            ],
        }
    )

    assert question["phenotypes"] == []
    assert question["indications"] == [
        {
            "label": "Cystic fibrosis",
            "roi_query": "CFTR",
            "roi": {"label": "CFTR", "chrom": "7", "start": 117480025, "end": 117668665},
            "inheritance_model": "AR",
            "clear_donor": None,
            "causal_variants": [_DELETION],
            "members": [
                {
                    "sample_id": "PROBAND",
                    "clinical_status": "affected",
                    "carrier_status": "unknown",
                    "carrier_type": None,
                    "carrier_test": None,
                    "pgt_role": "index",
                },
                {
                    "sample_id": "MOTHER",
                    "clinical_status": "unknown",
                    "carrier_status": "carrier",
                    "carrier_type": "proven",
                    "carrier_test": {"variants": [1], "report": "R-7"},
                    "pgt_role": None,
                },
            ],
        },
        # What it states of the embryos' donor is part of what was asked.
        {
            "label": "Haemophilia A",
            "roi_query": "F8",
            "roi": None,
            "inheritance_model": "XLR",
            "clear_donor": "sperm",
            "causal_variants": [],
            "members": [],
        },
        {
            "label": "NOGENE",
            "roi_query": "NOGENE",
            "roi": None,
            "inheritance_model": None,
            "clear_donor": None,
            "causal_variants": [],
            "members": [],
        },
    ]


def test_a_term_recorded_after_sign_out_is_a_change_of_the_record(monkeypatch) -> None:
    signed = complete_body()
    now = copy.deepcopy(signed)
    now["clinical_question"]["phenotypes"][0]["terms"].append(
        {"hpo_id": "HP:0001263", "label": "Global developmental delay", "status": "present"}
    )
    out = check_against(monkeypatch, family_id="FAM1", signed=signed, current=now)
    assert (out["matches"], out["changed_sections"]) == (False, ["clinical_question"])


@pytest.mark.parametrize("changed", ["causal_variants", "carrier_test"])
def test_a_causal_variant_or_a_carrier_test_changed_after_sign_out_is_a_change_of_the_record(
    monkeypatch: pytest.MonkeyPatch, changed: str
) -> None:
    signed = complete_body()
    now = copy.deepcopy(signed)
    [asked, *_] = now["clinical_question"]["indications"]
    [read, *_] = now["pgt_analysis"]["indications"]
    if changed == "causal_variants":
        asked["causal_variants"] = read["causal_variants"] = []
    else:
        asked["members"][0]["carrier_test"] = read["members"][0]["carrier_test"] = {"variants": [1], "report": "R-CORRECTED"}
    out = check_against(monkeypatch, family_id="FAM1", signed=signed, current=now)
    assert (out["matches"], out["changed_sections"]) == (False, ["clinical_question", "pgt_analysis"])
    assert out["changed_indications"] == [read["position"]]
