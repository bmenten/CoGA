"""What a PGT sign-out's embryo calls were made for, and what was concluded (``signout_indications``, REQ-PGT-014).

The owner's decisions of 2026-12-17 and 2026-12-18: a sign-out whose record holds the PGT embryo
calls is refused, with no acknowledgement, while the family has no indication, an indication has
no region of interest or no model the haplotypes trace, or the PGT analysis could not be built;
and it is signed only once the signer confirmed the indications, with their regions, models and
members' statuses, as exactly those of the request. The confirmation covers the indications its
dialog listed: one that changed since is refused with them as they are now. It is refused too, by
the owner's decision of 2026-12-24, while a relative of unknown degree is not read yet, and the
refusal has the relatives read again. And, by the owner's decision of 2026-12-23, while a carrier test
the calls rest on is not recorded (REQ-PGT-016). The same confirmation lists what the analyst concluded
of each embryo (REQ-PGT-017), and covers it. A record without the PGT embryo calls passes all of them.
"""

from __future__ import annotations

import copy
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app import main
from backend.app.core.postgres import get_postgres_session
from backend.app.dependencies import get_current_user
from backend.app.middleware import request_logging
from backend.app.routers import families_reports, families_submissions
from backend.app.schemas.pgt import PgtAnalysisOut
from backend.app.schemas.signed_record import Unavailable
from backend.app.services.signed_record_sections import PGT_RELATIVES_UNREAD
from backend.app.services.signout_indications import (
    INDICATIONS_CONFIRMATION_GATE,
    INDICATIONS_INCOMPLETE_GATE,
    confirm_pgt_indications,
    refuse_unread_relatives,
)

_RULES = {
    "window_flank": 1_000_000,
    "recombination_flank": 250_000,
    "phase_switch_uncertainty": 2_000_000,
    "qc_thresholds": {
        "min_informative_sites": 20,
        "max_mendel_rate": 0.02,
        "min_markers_per_flank": 6,
        "max_marker_discordance": 0.1,
        "min_discordance_markers": 20,
    },
}


def _indication(position: int, label: str, *, region: bool = True, model: str | None = "AD") -> dict:
    return {
        "position": position,
        "label": label,
        "region_of_interest": (
            {"query": label, "label": label, "source": "gene", "chrom": "7", "start": 10, "end": 20} if region else None
        ),
        "inheritance_model": model,
        "clear_donor": None,
        "causal_variants_outside": [],
        "members": [
            {
                "sample": "MOTHER",
                "person_id": "MOTHER",
                "role": "mother",
                "parent_side": "maternal",
                "parents": [],
                "open_sides": [],
                "parents_related": None,
                "sex": "female",
                "affected": True,
                "clinical_status": "affected",
            },
            {
                "sample": "EMB1",
                "person_id": "EMB1",
                "role": "embryo",
                "parent_side": None,
                "parents": [],
                "open_sides": [],
                "parents_related": None,
                "sex": None,
                "affected": False,
                "clinical_status": "unknown",
            },
        ],
        "embryos": [],
    }


def _analysis(*indications: dict, embryos: tuple[dict, ...] = ()) -> PgtAnalysisOut:
    return PgtAnalysisOut.model_validate(
        {
            "indications": list(indications),
            "combined": list(embryos),
            "copy_number": {"longer_than": 10_000_000, "embryos": []},
            "pipeline_reading": None,
            "inputs": {"haplotype_sources": [], "blocks_outdated": False},
            "rules": _RULES,
        }
    )


def _embryo(sample: str, conclusion: dict | None, *, call: str = "carrier") -> dict:
    """An embryo's calls read together, with what the analyst concluded of it."""
    return {"sample": sample, "sex": None, "call": call, "indications": [1], "conclusion": conclusion}


def _concluded(chromosomes: str, *, by: str = "analyst", current: bool = True) -> dict:
    return {
        "results": [
            {"position": 1, "label": "Disorder A", "call": "carrier", "one_side": None, "result": "carrier"}
        ],
        "chromosomes": chromosomes,
        "note": None,
        "current": current,
        "updated_by": by,
        "updated_at": "2026-12-24T10:00:00Z",
    }


def _refusal(analysis: PgtAnalysisOut | Unavailable | None, confirmation: str | None = None) -> dict:
    with pytest.raises(HTTPException) as refused:
        confirm_pgt_indications(analysis, confirmation)
    assert refused.value.status_code == 409
    return refused.value.detail


def test_a_record_without_the_pgt_embryo_calls_needs_no_confirmation() -> None:
    assert confirm_pgt_indications(None, None) is None


def test_a_pgt_analysis_that_could_not_be_built_is_refused() -> None:
    detail = _refusal(Unavailable(unavailable="The PGT analysis could not be read."))
    assert detail["gate"] == INDICATIONS_INCOMPLETE_GATE
    assert "could not be built" in detail["message"]


def test_a_section_that_is_the_analysis_or_could_not_be_built_waits_for_no_relative() -> None:
    could_not_be_built = Unavailable(unavailable="The PGT analysis could not be read.")
    for section in (None, _analysis(_indication(1, "Disorder A")), could_not_be_built):
        refuse_unread_relatives(section, family_id="FAM1", user=SimpleNamespace(), project_id=None)


@pytest.mark.parametrize(
    ("router", "service", "method", "path"),
    [
        (families_reports, "sign_out_report", "POST", "sign-out"),
        (families_submissions, "preview_signout", "GET", "sign-out-preview"),
        (families_submissions, "submit_for_signout", "POST", "submission"),
    ],
    ids=["sign-out", "preview", "submission"],
)
def test_a_refusal_for_an_unread_relative_has_her_read_once_the_sign_outs_locks_are_given_back(
    monkeypatch: pytest.MonkeyPatch, router: Any, service: str, method: str, path: str
) -> None:
    events: list[str] = []
    signer = SimpleNamespace(id=None, username="signer", role="supervisor", metadata_project_ids=[])

    async def refused(session: Any, *, family_id: str, user: Any, project_id: str | None, **_kwargs: Any) -> None:
        refuse_unread_relatives(PGT_RELATIVES_UNREAD, family_id=family_id, user=user, project_id=project_id)

    async def session() -> AsyncIterator[object]:
        # The request's transaction, and the variant locks it shares, end here.
        try:
            yield object()
        finally:
            events.append("transaction ended")

    async def read(family_id: str, user: Any, *, project_id: str | None) -> None:
        assert user is signer
        events.append(f"relatives of {family_id} read in {project_id}")

    async def keep_audit_row(_payload: Any) -> None:
        return None

    monkeypatch.setattr(router, service, refused)
    monkeypatch.setattr(request_logging, "write_audit_log_event", keep_audit_row)
    monkeypatch.setattr(main, "precompute_family_lineage_safe", read)
    monkeypatch.setattr(main.app.state, "skip_startup_tasks", True, raising=False)
    monkeypatch.setitem(main.app.dependency_overrides, get_postgres_session, session)
    monkeypatch.setitem(main.app.dependency_overrides, get_current_user, lambda: signer)
    with TestClient(main.app) as client:
        response = client.request(
            method,
            f"/api/families/FAM1/report/{path}",
            params={"project_id": "P1"},
            json={} if method == "POST" else None,
        )

    assert response.status_code == 409
    # A plain sentence, with no value of the family and nothing to acknowledge.
    assert response.json()["detail"] == {
        "gate": "pgt_relatives_unread",
        "message": (
            "A relative's haplotypes are still being read, so an embryo's result may still change. "
            "Try again in a moment."
        ),
    }
    assert events == ["transaction ended", "relatives of FAM1 read in P1"]


def test_a_pgt_family_without_an_indication_is_refused() -> None:
    detail = _refusal(_analysis())
    assert detail["gate"] == INDICATIONS_INCOMPLETE_GATE
    assert "has no indication" in detail["message"]


@pytest.mark.parametrize(
    ("region", "model", "lacks"),
    [
        (False, "AR", "has no region of interest."),
        (True, None, "has no inheritance model the haplotypes trace."),
        (True, "mitochondrial", "has no inheritance model the haplotypes trace."),
        (False, None, "has no region of interest and no inheritance model the haplotypes trace."),
    ],
)
def test_an_incomplete_indication_is_refused_and_named_and_no_confirmation_lets_it_through(
    region: bool, model: str | None, lacks: str
) -> None:
    analysis = _analysis(_indication(1, "Disorder A"), _indication(2, "Disorder B", region=region, model=model))
    for confirmation in (None, "f" * 64):
        detail = _refusal(analysis, confirmation)
        assert detail["gate"] == INDICATIONS_INCOMPLETE_GATE
        assert "indication 2 (Disorder B) " + lacks[: -1] in detail["message"]
        assert "indication 1" not in detail["message"]
        assert "concerns_fingerprint" not in detail


_DELETION = {"chr": "7", "pos": 15, "ref": "G", "alt": "A", "name": "c.10G>A", "carried_by": "mother"}


def _rests_on_tests(position: int, label: str, *, variants: list[dict] | None = None, **tests: dict | None) -> dict:
    """An indication whose calls rest on the carrier tests of the members in ``tests``, each recorded as given."""
    indication = _indication(position, label, model="AR")
    mother = indication["members"][0]
    return {
        **indication,
        "causal_variants": variants or [],
        "carrier_tests_of": list(tests),
        "members": [
            *indication["members"],
            *({**mother, "sample": name, "person_id": name, "carrier_status": "not_carrier", "carrier_test": test}
              for name, test in tests.items()),
        ],
    }


@pytest.mark.parametrize(
    ("indication", "named"),
    [
        # The report's number is asked for, and which variant where the indication names its causal ones.
        (_rests_on_tests(1, "Disorder A", MGF=None, PGF={"report": "R-1"}), "indication 1 (Disorder A): MGF."),
        (
            _rests_on_tests(1, "Disorder A", variants=[_DELETION], MGF={"report": "R-1"}, PGF={"variants": [1], "report": "R-2"}),
            "indication 1 (Disorder A): MGF.",
        ),
        (_rests_on_tests(1, "Disorder A", variants=[_DELETION], MGF=None, PGF=None), "indication 1 (Disorder A): MGF, PGF."),
    ],
    ids=["no report", "no variant", "neither"],
)
def test_calls_that_rest_on_a_carrier_test_wait_for_its_report_and_the_variant_it_looked_for(
    indication: dict, named: str
) -> None:
    analysis = _analysis(indication, _indication(2, "Disorder B"))
    for confirmation in (None, "f" * 64):
        detail = _refusal(analysis, confirmation)
        assert detail["gate"] == INDICATIONS_INCOMPLETE_GATE
        assert named in detail["message"]
        assert "On the family page an administrator opens the indication with Edit" in detail["message"]
        # The message names people and indications, no report and no variant.
        assert "R-1" not in detail["message"] and "c.10G" not in detail["message"]
        assert "indication 2" not in detail["message"] and "concerns_fingerprint" not in detail


def test_calls_whose_tests_are_recorded_go_to_the_confirmation_that_lists_them() -> None:
    recorded = _rests_on_tests(1, "Disorder A", variants=[_DELETION], MGF={"variants": [1], "report": "R-1"})
    detail = _refusal(_analysis(recorded))
    assert detail["gate"] == INDICATIONS_CONFIRMATION_GATE
    [listed] = detail["indications"]
    assert (listed["causal_variants"], listed["carrier_tests_of"]) == ([_DELETION], ["MGF"])
    assert listed["members"][-1]["carrier_test"] == {"variants": [1], "report": "R-1"}

    # The variant corrected, or another report entered, while the dialog was open.
    shown = detail["concerns_fingerprint"]
    for changed in (
        {**recorded, "causal_variants": [{**_DELETION, "pos": 16}]},
        _rests_on_tests(1, "Disorder A", variants=[_DELETION], MGF={"variants": [1], "report": "R-2"}),
    ):
        assert _refusal(_analysis(changed), shown)["concerns_changed"] is True


def test_the_confirmation_says_which_causal_variant_lies_outside_the_region() -> None:
    beside = {**_indication(1, "Disorder A"), "causal_variants": [_DELETION, {**_DELETION, "pos": 9_000}]}
    detail = _refusal(_analysis({**beside, "causal_variants_outside": [2]}))
    assert detail["gate"] == INDICATIONS_CONFIRMATION_GATE
    assert detail["indications"][0]["causal_variants_outside"] == [2]


def test_nothing_is_asked_of_a_member_no_call_rests_on() -> None:
    # A causal variant that is not recorded, and a carrier status without its test, do not block.
    indication = _indication(1, "Disorder A", model="AR")
    indication["members"][0]["carrier_status"] = "carrier"
    assert _refusal(_analysis(indication))["gate"] == INDICATIONS_CONFIRMATION_GATE


def test_the_signer_confirms_the_indications_listed_with_their_regions_models_and_statuses() -> None:
    analysis = _analysis(_indication(1, "Disorder A"), _indication(2, "Disorder B", model="AR"))
    detail = _refusal(analysis)
    assert detail["gate"] == INDICATIONS_CONFIRMATION_GATE
    assert detail["concerns_changed"] is False
    assert [item["position"] for item in detail["indications"]] == [1, 2]
    expected = analysis.indications[1].model_dump(mode="json")
    for member in expected["members"]:
        del member["risk_state"]
    assert detail["indications"][1] == {
        key: expected[key]
        for key in (
            "position", "label", "region_of_interest", "inheritance_model", "clear_donor", "causal_variants",
            "causal_variants_outside", "members", "carrier_tests_of",
        )
    }

    assert confirm_pgt_indications(analysis, detail["concerns_fingerprint"]) == detail["concerns_fingerprint"]


def test_indications_that_changed_after_the_dialog_listed_them_are_refused_as_they_are_now() -> None:
    first = _indication(1, "Disorder A")
    shown = _refusal(_analysis(first))["concerns_fingerprint"]

    # A member's status for the disorder edited while the dialog was open.
    edited = copy.deepcopy(first)
    edited["members"][0]["clinical_status"] = "unaffected"
    edited["members"][0]["affected"] = False
    detail = _refusal(_analysis(edited), shown)
    assert detail["gate"] == INDICATIONS_CONFIRMATION_GATE
    assert detail["concerns_changed"] is True
    assert detail["concerns_fingerprint"] != shown
    assert detail["indications"][0]["members"][0]["clinical_status"] == "unaffected"

    # The egg donor stated to be no carrier since.
    detail = _refusal(_analysis({**copy.deepcopy(first), "clear_donor": "egg"}), shown)
    assert detail["concerns_changed"] is True
    assert detail["indications"][0]["clear_donor"] == "egg"

    # An indication added since: the one confirmed no longer covers them all.
    detail = _refusal(_analysis(first, _indication(2, "Disorder B", model="AR")), shown)
    assert detail["concerns_changed"] is True
    assert [item["position"] for item in detail["indications"]] == [1, 2]


def test_the_embryo_calls_are_no_part_of_what_the_signer_confirms() -> None:
    # The confirmation is of what the calls were made for, not of the calls: the record freezes
    # them as they are when it is signed. An embryo without a conclusion is listed at gate 8.
    first = _indication(1, "Disorder A")
    detail = _refusal(_analysis(first, embryos=(_embryo("EMB1", None),)))
    shown = detail["concerns_fingerprint"]
    assert detail["conclusions"] == []
    called = {**copy.deepcopy(first), "disease_haplotype_resolved": True}
    # Nor is what the analysis reads of a parent, which changes with her haplotypes, not with the request.
    called["members"][0]["risk_state"] = "affected_or_at_risk"
    uninformative = _embryo("EMB1", None, call="uninformative")
    assert confirm_pgt_indications(_analysis(called, embryos=(uninformative,)), shown) == shown
    assert "risk_state" not in _refusal(_analysis(called))["indications"][0]["members"][0]


@pytest.mark.parametrize(
    "now",
    [_concluded("no_abnormality_seen", by="another-analyst"), _concluded("abnormal", current=False), None],
    ids=["replaced", "made of an earlier result since", "removed"],
)
def test_a_conclusion_that_changed_after_the_signer_saw_it_is_listed_as_it_is_now(now: dict | None) -> None:
    first, second = _indication(1, "Disorder A"), _embryo("EMB2", _concluded("not_requested"))
    seen = _analysis(first, embryos=(_embryo("EMB1", _concluded("abnormal")), second))
    detail = _refusal(seen)
    assert detail["conclusions"] == [
        {"sample": "EMB1", "conclusion": _concluded("abnormal")},
        {"sample": "EMB2", "conclusion": _concluded("not_requested")},
    ]
    shown = detail["concerns_fingerprint"]
    assert confirm_pgt_indications(seen, shown) == shown

    detail = _refusal(_analysis(first, embryos=(_embryo("EMB1", now), second)), shown)
    assert (detail["gate"], detail["concerns_changed"]) == (INDICATIONS_CONFIRMATION_GATE, True)
    assert [(listed["sample"], listed["conclusion"]) for listed in detail["conclusions"]] == [
        *([("EMB1", now)] if now else []),
        ("EMB2", _concluded("not_requested")),
    ]
