"""What a PGT sign-out's embryo calls were made for (``signout_indications``, REQ-PGT-014).

The owner's decisions of 2026-12-17 and 2026-12-18: a sign-out whose record holds the PGT embryo
calls is refused, with no acknowledgement, while the family has no indication, an indication has
no region of interest or no model the haplotypes trace, or the PGT analysis could not be built;
and it is signed only once the signer confirmed the indications, with their regions, models and
members' statuses, as exactly those of the request. The confirmation covers the indications its
dialog listed: one that changed since is refused with them as they are now. A record without the
PGT embryo calls passes both.
"""

from __future__ import annotations

import copy

import pytest
from fastapi import HTTPException

from backend.app.schemas.pgt import PgtAnalysisOut
from backend.app.schemas.signed_record import Unavailable
from backend.app.services.signout_indications import (
    INDICATIONS_CONFIRMATION_GATE,
    INDICATIONS_INCOMPLETE_GATE,
    confirm_pgt_indications,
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


def _analysis(*indications: dict) -> PgtAnalysisOut:
    return PgtAnalysisOut.model_validate(
        {
            "indications": list(indications),
            "combined": [],
            "pipeline_reading": None,
            "inputs": {"haplotype_sources": [], "blocks_outdated": False},
            "rules": _RULES,
        }
    )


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
        for key in ("position", "label", "region_of_interest", "inheritance_model", "clear_donor", "members")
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
    # them as they are when it is signed.
    first = _indication(1, "Disorder A")
    shown = _refusal(_analysis(first))["concerns_fingerprint"]
    called = {**copy.deepcopy(first), "disease_haplotype_resolved": True}
    # Nor is what the analysis reads of a parent, which changes with her haplotypes, not with the request.
    called["members"][0]["risk_state"] = "affected_or_at_risk"
    assert confirm_pgt_indications(_analysis(called), shown) == shown
    assert "risk_state" not in _refusal(_analysis(called))["indications"][0]["members"][0]
