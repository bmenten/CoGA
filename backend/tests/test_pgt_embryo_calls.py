"""The PGT embryo call at the region of interest, as the backend makes it (REQ-PGT-005).

The rules answer every case of ``fixtures/pgt_embryo_call_cases.json``: which homologs carry the disease
and each member's call against them, for every model, and each indication of a family with several from
its own statuses. The family page and the haplotype tracks show these calls, and a sign-out freezes them.
These tests also pin what the calls rest on: the recombinations near the ROI, the parents' phase
corrections near it, and the embryos a family lists.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from backend.app.schemas import FamilyIndicationMemberOut, FamilyIndicationOut
from backend.app.services import pgt_disease_haplotype as disease
from backend.app.services import pgt_embryo_calls as calls
from backend.app.services.pgt_analysis import _with_indication_statuses
from backend.app.services.pgt_haplotype_blocks import Homolog, Origin, Region, Signature, segment_map
from backend.app.services.pgt_rule_members import rule_members

CASES_FILE = Path(__file__).parent / "fixtures" / "pgt_embryo_call_cases.json"


def _placed(members: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The members with a place in the pedigree in full (``haplotype_pedigree.member_places``): a test
    names what it is about."""
    nothing = {"parent_side": None, "parent_role": None, "parents": [], "mothers_family": False, "open_sides": [], "parents_related": None}
    return [{**nothing, **member} for member in members]


def _with_placed_members(case: dict[str, Any]) -> dict[str, Any]:
    return {**case, **{key: _placed(case[key]) for key in ("members", "assessed_only") if key in case}}


FIXTURE: dict[str, Any] = json.loads(CASES_FILE.read_text(encoding="utf-8"))
CASES: list[dict[str, Any]] = [_with_placed_members(case) for case in FIXTURE["cases"]]
INDICATION_CASES: list[dict[str, Any]] = [_with_placed_members(case) for case in FIXTURE["indication_cases"]]


def _region(raw: dict[str, Any]) -> Region:
    return Region(raw.get("chr"), int(raw["start"]), int(raw["end"]))


def _model_json(model: disease.DiseaseModel) -> dict[str, Any]:
    return {
        "mode": model.mode,
        "informative": model.informative,
        "signatures": [
            {"origin": signature.origin, "value": signature.value, "kind": signature.kind}
            for signature in model.signatures
        ],
        "undecided_sides": list(model.undecided_sides),
    }


def _call_json(assessment: calls.Assessment) -> dict[str, Any]:
    return {
        "state": assessment.state,
        "roi_not_covered": assessment.roi_not_covered,
        "sex_dependent": (
            {"if_male": assessment.sex_dependent.if_male, "if_female": assessment.sex_dependent.if_female}
            if assessment.sex_dependent is not None
            else None
        ),
        "undecided_sides": list(assessment.undecided_sides),
    }


def _stated(expected: dict[str, Any]) -> dict[str, Any]:
    """A case's model or call in full: it leaves ``undecided_sides`` out where there is none."""
    return {"undecided_sides": [], **expected}


# --- The cases -----------------------------------------------------------------------


def test_the_cases_cover_every_model_and_every_call() -> None:
    assert len(CASES) >= 20
    modes = {case["model"]["mode"] for case in CASES}
    assert modes == {"dominant", "recessive", "x_linked_dominant", "x_linked_recessive", "unknown"}
    states = {expected["state"] for case in CASES for expected in case["calls"].values()}
    assert states == {"affected_or_at_risk", "carrier", "unaffected_non_carrier", "uninformative"}
    assert any(expected["sex_dependent"] for case in CASES for expected in case["calls"].values())
    assert any(expected["roi_not_covered"] for case in CASES for expected in case["calls"].values())


def _model(samples: list[dict[str, Any]], members: list[dict[str, Any]], entry: dict[str, Any]) -> disease.DiseaseModel:
    return disease.infer_disease_haplotypes(
        samples=samples, members=members, inheritance_model=entry["inheritance_model"], region=_region(entry["region"])
    )


def _call_embryos(
    *, members: list[dict[str, Any]], samples: list[dict[str, Any]], inheritance_model: str, region: Region
) -> tuple[disease.DiseaseModel, list[calls.EmbryoCall]]:
    """The disease haplotype the members resolve, and each embryo's call against it."""
    members = _placed(members)
    model = disease.infer_disease_haplotypes(
        samples=samples, members=members, inheritance_model=inheritance_model, region=region
    )
    return model, calls.call_embryos(model=model, members=members, samples=samples, region=region)


def _assert_answers(samples: list[dict[str, Any]], members: list[dict[str, Any]], entry: dict[str, Any]) -> None:
    """The ``entry``'s model and calls (a case, or an indication of one) from these members."""
    model = _model(samples, members, entry)
    assert _model_json(model) == _stated(entry["model"])
    by_sample = {member["sample_id"]: member for member in [*members, *entry.get("assessed_only", [])]}
    for sample, expected in entry["calls"].items():
        assessment = calls.assess_member(
            model=model, samples=samples, member=by_sample[sample], region=_region(entry["region"])
        )
        assert _call_json(assessment) == _stated(expected), sample
    assert list(model.contradicting_sides) == entry.get("contradicting_sides", [])
    embryos = calls.call_embryos(model=model, members=members, samples=samples, region=_region(entry["region"]))
    assert {embryo.sample: embryo.one_side for embryo in embryos if embryo.one_side} == entry.get("one_side", {})


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_each_case_gives_its_disease_haplotypes_and_calls(case: dict[str, Any]) -> None:
    _assert_answers(case["samples"], rule_members(case["members"], case.get("clear_donor")), case)


def _indication_members(case: dict[str, Any], indication: dict[str, Any]) -> list[dict[str, Any]]:
    """The case's members with the indication's statuses in place of their own, as the PGT
    analysis reads them."""
    return _with_indication_statuses(
        case["members"],
        FamilyIndicationOut(
            position=indication["position"],
            label=f"Indication {indication['position']}",
            inheritance_model=indication["inheritance_model"],
            members=[FamilyIndicationMemberOut(**member) for member in indication["members"]],
        ),
    )


INDICATIONS = [(case, indication) for case in INDICATION_CASES for indication in case["indications"]]


@pytest.mark.parametrize(
    ("case", "indication"),
    INDICATIONS,
    ids=[f"{case['name']}: indication {indication['position']}" for case, indication in INDICATIONS],
)
def test_each_indication_is_answered_from_its_own_statuses(
    case: dict[str, Any], indication: dict[str, Any]
) -> None:
    _assert_answers(case["samples"], _indication_members(case, indication), indication)


@pytest.mark.parametrize("case", INDICATION_CASES, ids=[case["name"] for case in INDICATION_CASES])
def test_read_with_the_members_own_statuses_a_family_with_several_indications_is_answered_otherwise(
    case: dict[str, Any],
) -> None:
    # What makes each case: one status per person for every disorder resolves another disease
    # haplotype at one of its indications at least.
    assert len(case["indications"]) >= 2
    assert any(
        _model_json(_model(case["samples"], case["members"], indication)) != _stated(indication["model"])
        for indication in case["indications"]
    )


def _named(rows: list[dict[str, Any]], mode: disease.Mode, blocks: dict[str, tuple[str, str]] | None = None) -> dict[str, list[str]]:
    """The members each side's disease haplotype is read from, with the ``blocks`` (hap1, hap2)
    given for some of them."""
    segments = segment_map([
        {"sample": sample, "segments": [
            {"chr": "X", "start": 0, "end": 100, "hap1": hap1, "hap2": hap2, "hemizygous_in_males": True}
        ]}
        for sample, (hap1, hap2) in (blocks or {}).items()
    ])
    region = Region("X", 40, 60)
    return {
        side: [str(member["sample_id"]) for member in disease.reference_members(_placed(rows), mode, side, segments, region)]
        for side in ("paternal", "maternal")
    }


def _alike(names: list[str]) -> dict[str, list[str]]:
    return {"paternal": names, "maternal": names}


def test_the_disease_haplotype_is_read_from_the_members_each_model_names() -> None:
    # The members whose blocks the analysis also holds to the embryos' marker gates.
    father = {"sample_id": "FATHER", "clinical_status": "affected", "sex": "male", "parent_side": "paternal"}
    mother = {"sample_id": "MOTHER", "clinical_status": "unaffected", "sex": "female", "carrier_status": "carrier",
              "carrier_type": "obligate", "parent_side": "maternal"}
    daughter = {"sample_id": "DAUGHTER", "clinical_status": "affected", "sex": "female"}
    son = {"sample_id": "SON", "clinical_status": "affected", "sex": "male"}
    sibling = {"sample_id": "SIBLING", "clinical_status": "unaffected", "sex": "male", "carrier_status": "not_carrier"}
    embryo = {"sample_id": "EMB1", "role": "embryo", "clinical_status": "unknown", "sex": "female"}
    members = [father, mother, daughter, sibling, embryo]

    read = {name: ("0", "1") for name in ("FATHER", "MOTHER", "DAUGHTER")}
    assert _named(members, "dominant", read) == _alike(["FATHER", "MOTHER", "DAUGHTER", "SIBLING"])
    # One who shows no homolog, or has a lane that was not read, is not counted; a non-carrier's rule out.
    assert _named(members, "dominant", {**read, "FATHER": ("?", "?"), "DAUGHTER": ("0", "?")}) == _alike(["MOTHER", "SIBLING"])
    assert _named(members, "x_linked_dominant", read) == _named(members, "dominant", read)
    assert _named(members, "unknown") == _alike([])
    # X-linked recessive: the affected males on their mother's side, else the affected females.
    blocks = {"SON": ("?", "1")}
    assert _named(members, "x_linked_recessive") == {"paternal": [], "maternal": ["DAUGHTER"]}
    assert _named([father, mother, daughter, son], "x_linked_recessive", blocks) == {"paternal": [], "maternal": ["SON"]}
    # A father who is not affected: the affected females tell his X only without an affected male.
    for status in ("unaffected", "unknown"):
        couple = [{**father, "clinical_status": status}, mother]
        assert _named([*couple, daughter, son], "x_linked_recessive", blocks) == {"paternal": [], "maternal": ["SON"]}
        assert _named([*couple, daughter], "x_linked_recessive", blocks) == _alike(["DAUGHTER"])


@pytest.mark.parametrize(
    ("mode", "resolved", "expected"),
    [
        # Dominant: every homolog a member shows was compared, whichever side the disease haplotype is on.
        pytest.param("x_linked_dominant", ["maternal"], {"SON": ["maternal"], "DAUGHTER": ["paternal", "maternal"]}, id="dominant"),
        pytest.param("x_linked_dominant", [], {}, id="dominant, none resolved"),
        # Recessive: each parent's side apart.
        pytest.param("recessive", ["maternal"], {"SON": ["maternal"], "DAUGHTER": ["maternal"]}, id="recessive, one side"),
        pytest.param(
            "recessive", ["paternal", "maternal"], {"SON": ["paternal", "maternal"], "DAUGHTER": ["paternal", "maternal"]},
            id="recessive, both sides",
        ),
    ],
)
def test_the_sides_a_member_is_read_on_for_the_disease_haplotype(
    mode: disease.Mode, resolved: list[Origin], expected: dict[str, list[str]]
) -> None:
    affected = _placed([
        {"sample_id": name, "clinical_status": "affected", "sex": sex} for name, sex in (("SON", "male"), ("DAUGHTER", "female"))
    ])
    segments = segment_map([
        {"sample": sample, "segments": [
            {"chr": "X", "start": 0, "end": 100, "hap1": hap1, "hap2": "1", "hemizygous_in_males": True}
        ]}
        for sample, hap1 in (("SON", "?"), ("DAUGHTER", "0"))
    ])
    model = disease.DiseaseModel(
        mode, tuple(disease.DiseaseSignature(side, "1", "x-linked") for side in resolved), bool(resolved)
    )
    assert disease.sides_read(model, affected, segments, Region("X", 40, 60)) == expected


def test_an_affected_female_is_held_to_both_sides_unless_she_shows_nothing() -> None:
    # X-linked recessive, read from affected females alone: one unread on the mother's side is held to the markers
    # there all the same, and one who was not sequenced is read on neither.
    daughters = _placed([{"sample_id": name, "clinical_status": "affected", "sex": "female"} for name in ("D1", "D2", "D3")])
    segments = segment_map([
        {"sample": sample, "segments": [{"chr": "X", "start": 0, "end": 100, "hap1": "0", "hap2": hap2}]}
        for sample, hap2 in (("D1", "1"), ("D2", "?"))
    ])
    region = Region("X", 40, 60)
    signatures = (disease.DiseaseSignature("paternal", "0", "x-linked"), disease.DiseaseSignature("maternal", "1", "x-linked"))
    model = disease.DiseaseModel("x_linked_recessive", signatures, True)
    both = ["paternal", "maternal"]
    assert disease.sides_read(model, daughters, segments, region) == {"D1": both, "D2": both}


@pytest.mark.parametrize(
    ("mode", "her_paternal", "expected"),
    [
        pytest.param(
            "x_linked_recessive", "0",
            {"BROTHER": ["paternal"], "SISTER": ["maternal"], "SON": ["maternal"], "DAUGHTER": ["maternal"]},
            id="X-linked recessive: her X from the mother clears the other one",
        ),
        # Her unread lane may carry the disease haplotype: she is not counted, and nothing rests on her.
        pytest.param(
            "x_linked_dominant", "?", {"BROTHER": ["paternal"], "SISTER": ["maternal"], "SON": ["maternal"]},
            id="dominant, not counted",
        ),
    ],
)
def test_an_affected_daughter_beside_an_affected_son_is_read_on_the_side_a_call_rests_on(
    mode: disease.Mode, her_paternal: str, expected: dict[str, list[str]]
) -> None:
    # So is the mother's sister with the disease haplotype: with the other X she would leave it in doubt.
    couple = ["FATHER", "MOTHER"]
    members = _placed([
        {"sample_id": "FATHER", "clinical_status": "unaffected", "sex": "male", "parent_side": "paternal"},
        {"sample_id": "MOTHER", "sex": "female", "parent_side": "maternal"},
        {"sample_id": "SISTER", "clinical_status": "affected", "sex": "female", "mothers_family": True},
        {"sample_id": "BROTHER", "clinical_status": "affected", "sex": "male"},
        {"sample_id": "SON", "clinical_status": "affected", "sex": "male", "parents": couple},
        {"sample_id": "DAUGHTER", "clinical_status": "affected", "sex": "female", "parents": couple},
    ])
    # A man's X lies in the second lane; the father's brother has the father's.
    shown = {
        "BROTHER": ("?", "0", "paternal"), "SON": ("?", "1", "maternal"), "DAUGHTER": (her_paternal, "1", "maternal"),
        "SISTER": ("0", "1", "maternal"),
    }
    segments = segment_map([
        {"sample": sample, "segments": [
            {"chr": "X", "start": 0, "end": 100, "hap1": hap1, "hap2": hap2, "hemizygous_in_males": True,
             "hap1_lineage": "untransmitted" if sample == "SISTER" else "paternal", "hap2_lineage": lineage}
        ]}
        for sample, (hap1, hap2, lineage) in shown.items()
    ])
    signatures = (disease.DiseaseSignature("paternal", "0", "x-linked"), disease.DiseaseSignature("maternal", "1", "x-linked"))
    model = disease.DiseaseModel(mode, signatures, True)
    assert disease.sides_read(model, members, segments, Region("X", 40, 60)) == expected


# --- The embryos, and what their calls rest on ----------------------------------------

REGION = Region("1", 1_000_000, 1_001_000)


def _block(hap1: str, hap2: str, lineage: tuple[str, str] = ("paternal", "maternal"), start: int = 0, end: int = 2_000_000) -> dict[str, Any]:
    return {
        "chr": "1",
        "start": start,
        "end": end,
        "hap1": hap1,
        "hap2": hap2,
        "hap1_lineage": lineage[0],
        "hap2_lineage": lineage[1],
        "hemizygous_in_males": False,
    }


DOMINANT_MEMBERS = [
    {"sample_id": "FATHER", "role": "father", "clinical_status": "affected", "sex": "male"},
    {"sample_id": "PROBAND", "role": "proband", "clinical_status": "affected", "sex": "female"},
    {"sample_id": "E_RISK", "role": "embryo", "clinical_status": "unaffected", "sex": "female"},
    {"sample_id": "E_CLEAR", "role": "embryo", "clinical_status": "unaffected", "sex": "female"},
]
DOMINANT_SAMPLES = [
    {"sample": "FATHER", "segments": [_block("0", "1", ("paternal", "paternal"))]},
    {"sample": "PROBAND", "segments": [_block("1", "0")]},
    {"sample": "E_RISK", "segments": [_block("1", "1")]},
    {"sample": "E_CLEAR", "segments": [_block("0", "1")]},
]


def _by_sample(embryos: list[calls.EmbryoCall]) -> dict[str, calls.EmbryoCall]:
    return {embryo.sample: embryo for embryo in embryos}


def test_each_embryo_is_called_against_the_shared_dominant_haplotype() -> None:
    model, embryos = _call_embryos(
        members=DOMINANT_MEMBERS, samples=DOMINANT_SAMPLES, inheritance_model="AD", region=REGION
    )
    out = _by_sample(embryos)

    assert [embryo.sample for embryo in embryos] == ["E_RISK", "E_CLEAR"]
    assert [(signature.origin, signature.value, signature.kind) for signature in model.signatures] == [
        ("paternal", "1", "dominant")
    ]
    assert out["E_RISK"].assessment == calls.Assessment("affected_or_at_risk")
    assert out["E_CLEAR"].assessment == calls.Assessment("unaffected_non_carrier")
    # What each call reads: the homologs the embryo carries at the ROI, with their blocks.
    assert out["E_RISK"].inherited == (
        Homolog(Signature("paternal", "1"), 0, 2_000_000),
        Homolog(Signature("maternal", "1"), 0, 2_000_000),
    )
    assert out["E_RISK"].recombinations == ()


def test_an_embryo_without_its_own_haplotype_over_the_roi_is_uninformative_for_missing_data() -> None:
    members = [
        *DOMINANT_MEMBERS,
        {"sample_id": "E_FLANK", "role": "embryo", "clinical_status": "unaffected", "sex": "female"},
        {"sample_id": "E_NONE", "role": "embryo", "clinical_status": "unaffected", "sex": "female"},
    ]
    samples = [
        *DOMINANT_SAMPLES,
        {
            "sample": "E_FLANK",
            "segments": [_block("0", "1", end=900_000), _block("0", "1", start=1_100_000)],
        },
    ]
    out = _by_sample(_call_embryos(members=members, samples=samples, inheritance_model="AD", region=REGION)[1])

    for sample in ("E_FLANK", "E_NONE"):
        assert out[sample].assessment == calls.Assessment("uninformative", roi_not_covered=True)
        assert out[sample].inherited == ()
    assert out["E_CLEAR"].assessment.state == "unaffected_non_carrier"


def test_no_resolved_disease_haplotype_makes_every_embryo_uninformative_for_that_reason() -> None:
    members = [
        {"sample_id": "PROBAND", "role": "proband", "clinical_status": "affected", "sex": "female"},
        {"sample_id": "E1", "role": "embryo", "clinical_status": "unaffected", "sex": "female"},
    ]
    samples = [
        {"sample": "PROBAND", "segments": [_block("1", "1")]},
        {"sample": "E1", "segments": [_block("1", "0")]},
    ]
    model, embryos = _call_embryos(members=members, samples=samples, inheritance_model="AD", region=REGION)

    assert model.informative is False
    # The reason is the unresolved disease haplotype, not the embryo's data.
    assert embryos[0].assessment == calls.Assessment("uninformative", roi_not_covered=False)
    # What it carries at the ROI is still read.
    assert len(embryos[0].inherited) == 2
    # The call reads no side, so no side's phasing QC is checked (pgt_embryo_qc).
    assert embryos[0].sides == ()


def test_an_x_linked_embryo_of_unrecorded_sex_gets_both_calls() -> None:
    region = Region("X", 1_000_000, 1_001_000)

    def x_block(hap2: str) -> dict[str, Any]:
        return {**_block("?", hap2), "chr": "X", "hemizygous_in_males": True}

    members = [
        {"sample_id": "MOTHER", "role": "mother", "clinical_status": "unaffected", "carrier_status": "carrier",
         "sex": "female", "parent_side": "maternal", "mothers_family": True},
        {"sample_id": "SON", "role": "proband", "clinical_status": "affected", "sex": "male", "parents": ["MOTHER"]},
        {"sample_id": "E_RISK", "role": "embryo", "clinical_status": "unaffected", "sex": "und"},
        {"sample_id": "E_CLEAR", "role": "embryo", "clinical_status": "unaffected", "sex": "und"},
    ]
    samples = [
        {"sample": "SON", "segments": [x_block("1")]},
        {"sample": "E_RISK", "segments": [x_block("1")]},
        {"sample": "E_CLEAR", "segments": [x_block("0")]},
    ]
    out = _by_sample(_call_embryos(members=members, samples=samples, inheritance_model="XLR", region=region)[1])

    assert out["E_RISK"].assessment == calls.Assessment(
        "affected_or_at_risk", sex_dependent=calls.SexDependentCall("affected_or_at_risk", "carrier")
    )
    assert out["E_CLEAR"].assessment == calls.Assessment("unaffected_non_carrier")


def test_the_model_is_read_as_recorded_and_none_is_assumed() -> None:
    assert disease.normalize_inheritance("mitochondrial") == "unknown"
    assert disease.normalize_inheritance("  ") == "unknown"
    assert disease.normalize_inheritance("autosomal-dominant") == "dominant"
    assert disease.normalize_inheritance("x linked") == "x_linked_recessive"
    assert disease.normalize_inheritance("XL_DOMINANT") == "x_linked_dominant"
    assert disease.normalize_inheritance(None) == "unknown"


def test_a_model_of_no_mode_calls_no_one_whatever_it_holds() -> None:
    # The inference resolves nothing without a mode; a model made by hand reads the same.
    model = disease.DiseaseModel("unknown", (disease.DiseaseSignature("paternal", "1", "dominant"),), True)
    member = {"sample_id": "E1", "role": "embryo", "sex": "female"}
    samples = [{"sample": "E1", "segments": [_block("1", "0")]}]
    assert calls.assess_member(model=model, samples=samples, member=member, region=REGION) == calls.Assessment(
        "uninformative"
    )
    assert disease.infer_disease_haplotypes(samples=samples, members=[member], inheritance_model="", region=REGION) == (
        disease.DiseaseModel("unknown", (), False)
    )


# --- The sides a call reads (its phasing QC is checked there: pgt_embryo_qc) ---------------


def _x_block(hap1: str, hap2: str) -> dict[str, Any]:
    """A block on chrX outside the PARs: a male is read on one copy there."""
    return {**_block(hap1, hap2), "chr": "X", "hemizygous_in_males": True}


X_REGION = Region("X", 1_000_000, 1_001_000)


def test_a_dominant_call_reads_the_side_the_disease_haplotype_is_on() -> None:
    _, embryos = _call_embryos(
        members=DOMINANT_MEMBERS, samples=DOMINANT_SAMPLES, inheritance_model="AD", region=REGION
    )
    # The father's side alone, whatever the call: the mother's side is not read.
    assert [(embryo.sample, embryo.assessment.state, embryo.sides) for embryo in embryos] == [
        ("E_RISK", "affected_or_at_risk", ("paternal",)),
        ("E_CLEAR", "unaffected_non_carrier", ("paternal",)),
    ]


def test_a_recessive_call_reads_both_sides() -> None:
    members = [
        {"sample_id": "INDEX", "role": "proband", "clinical_status": "affected", "sex": "female"},
        {"sample_id": "E1", "role": "embryo", "clinical_status": "unaffected", "sex": "female"},
    ]
    samples = [
        {"sample": "INDEX", "segments": [_block("1", "1")]},
        {"sample": "E1", "segments": [_block("1", "0")]},
    ]
    model, embryos = _call_embryos(members=members, samples=samples, inheritance_model="AR", region=REGION)
    assert {signature.kind for signature in model.signatures} == {"recessive-paternal", "recessive-maternal"}
    assert (embryos[0].assessment.state, embryos[0].sides) == ("carrier", ("paternal", "maternal"))


def test_a_son_on_his_one_x_reads_his_mothers_side_and_a_daughter_her_fathers_risk_x() -> None:
    # X-linked dominant from the affected father: a daughter inherits his X, a son his Y.
    members = [
        {"sample_id": "FATHER", "role": "father", "clinical_status": "affected", "sex": "male"},
        {"sample_id": "INDEX", "role": "proband", "clinical_status": "affected", "sex": "female"},
        {"sample_id": "E_DAUGHTER", "role": "embryo", "clinical_status": "unaffected", "sex": "female"},
        {"sample_id": "E_SON", "role": "embryo", "clinical_status": "unaffected", "sex": "male"},
    ]
    samples = [
        {"sample": "FATHER", "segments": [{**_x_block("1", "?"), "hap1_lineage": "paternal", "hap2_lineage": "paternal"}]},
        {"sample": "INDEX", "segments": [_x_block("1", "0")]},
        {"sample": "E_DAUGHTER", "segments": [_x_block("1", "1")]},
        {"sample": "E_SON", "segments": [_x_block("?", "0")]},
    ]
    model, embryos = _call_embryos(members=members, samples=samples, inheritance_model="XLD", region=X_REGION)
    assert [(signature.origin, signature.kind) for signature in model.signatures] == [("paternal", "x-linked")]
    out = _by_sample(embryos)
    assert (out["E_DAUGHTER"].assessment.state, out["E_DAUGHTER"].sides) == ("affected_or_at_risk", ("paternal",))
    assert (out["E_SON"].assessment.state, out["E_SON"].sides) == ("unaffected_non_carrier", ("maternal",))


def test_an_x_linked_recessive_call_of_unrecorded_sex_reads_the_sides_of_both_its_calls() -> None:
    # Two affected sisters share a homolog on each side: a daughter is read on both, a son on
    # his mother's X alone, and an embryo of unrecorded sex as either.
    members = [
        {"sample_id": "INDEX", "role": "proband", "clinical_status": "affected", "sex": "female"},
        {"sample_id": "SISTER", "role": "sibling", "clinical_status": "affected", "sex": "female"},
        {"sample_id": "E_SON", "role": "embryo", "clinical_status": "unaffected", "sex": "male"},
        {"sample_id": "E_DAUGHTER", "role": "embryo", "clinical_status": "unaffected", "sex": "female"},
        {"sample_id": "E_UNKNOWN", "role": "embryo", "clinical_status": "unaffected", "sex": "und"},
    ]
    samples = [
        {"sample": "INDEX", "segments": [_x_block("1", "1")]},
        {"sample": "SISTER", "segments": [_x_block("1", "1")]},
        {"sample": "E_SON", "segments": [_x_block("?", "0")]},
        {"sample": "E_DAUGHTER", "segments": [_x_block("0", "0")]},
        {"sample": "E_UNKNOWN", "segments": [_x_block("0", "0")]},
    ]
    model, embryos = _call_embryos(members=members, samples=samples, inheritance_model="XLR", region=X_REGION)
    assert {signature.origin for signature in model.signatures} == {"paternal", "maternal"}
    sides = {embryo.sample: embryo.sides for embryo in embryos}
    assert sides == {
        "E_SON": ("maternal",),
        "E_DAUGHTER": ("paternal", "maternal"),
        "E_UNKNOWN": ("paternal", "maternal"),
    }
    # The same sides the call's own reading uses: assess_member is unchanged by them.
    by_sample = {member["sample_id"]: member for member in members}
    for sample in sides:
        assert calls.call_sides(model=model, samples=samples, member=by_sample[sample], region=X_REGION) == sides[sample]


def test_only_members_recorded_as_embryos_are_called() -> None:
    members = [
        {"sample_id": "E1", "role": "Embryo"},
        {"sample_id": "E2", "role": " embryo "},
        {"sample_id": "S1", "role": "sibling"},
        {"sample_id": "X", "role": None},
    ]
    assert [member["sample_id"] for member in members if calls.is_embryo(member)] == ["E1"]


# --- Recombination near the ROI ---------------------------------------------------------


def test_a_block_boundary_inside_the_roi_is_a_recombination_near_it() -> None:
    segments = [
        _block("1", "1", end=1_000_500),
        _block("0", "1", start=1_000_500),
    ]
    assert calls.recombinations_near(segments, REGION) == [1_000_500]


def test_a_boundary_far_from_the_roi_is_not() -> None:
    segments = [_block("1", "1", end=500_000), _block("0", "1", start=500_000)]
    assert calls.recombinations_near(segments, REGION) == []


def test_a_boundary_within_the_flank_counts_and_one_just_past_it_does_not() -> None:
    edge = REGION.end + calls.ROI_RECOMBINATION_FLANK
    assert calls.recombinations_near([_block("1", "1", end=edge), _block("0", "1", start=edge)], REGION) == [edge]
    past = edge + 1
    assert calls.recombinations_near([_block("1", "1", end=past), _block("0", "1", start=past)], REGION) == []


def test_a_lineage_change_is_a_recombination_and_an_unchanged_neighbour_is_not() -> None:
    lineage = [
        _block("0", "1", end=1_000_200),
        _block("0", "1", ("untransmitted", "maternal"), start=1_000_200, end=1_000_400),
        _block("0", "1", ("untransmitted", "maternal"), start=1_000_400),
    ]
    assert calls.recombinations_near(lineage, REGION) == [1_000_200]


def test_recombinations_are_read_on_the_roi_chromosome_in_position_order() -> None:
    other = {**_block("1", "0", start=1_000_100), "chr": "2"}
    unsorted = [_block("0", "1", start=1_000_300), other, _block("1", "1", end=1_000_300)]
    assert calls.recombinations_near(unsorted, REGION) == [1_000_300]
    # A block without a chromosome is read as on it.
    assert calls.recombinations_near([{**_block("1", "1", end=1_000_300), "chr": None}, _block("0", "1", start=1_000_300)], REGION) == [1_000_300]


# --- The parents' phase corrections near the ROI ------------------------------------------

CORRECTION = {
    "parent": "FATHER1",
    "side": "father",
    "chr": "7",
    "position": 30_000_000,
    "end": 30_400_000,
    "children_switching": 5,
    "children": 5,
}


def test_the_corrections_whose_switch_lies_within_the_flank_of_the_roi_are_found() -> None:
    near = Region("chr7", 30_500_000, 30_600_000)
    assert calls.phase_corrections_near([CORRECTION], near) == [CORRECTION]
    assert calls.phase_corrections_near([CORRECTION], Region("7", 31_000_000, 31_100_000)) == []
    # The phase may have switched up to 2 Mb before the correction: a ROI there is near it too.
    assert calls.phase_corrections_near([CORRECTION], Region("7", 28_000_000, 28_100_000)) == [CORRECTION]
    assert calls.phase_corrections_near([CORRECTION], Region("7", 27_000_000, 27_100_000)) == []
    assert calls.phase_corrections_near([CORRECTION], Region("8", 30_500_000, 30_600_000)) == []
    assert calls.phase_corrections_near([CORRECTION], Region(None, 30_500_000, 30_600_000)) == []


def test_a_correction_is_read_as_the_family_metadata_holds_it_or_left_out() -> None:
    assert calls.phase_correction({"parent": "M", "side": "mother", "chr": "7", "position": 5}) == {
        "parent": "M",
        "side": "mother",
        "chr": "7",
        "position": 5,
        "end": 5,
        "children_switching": 0,
        "children": 0,
    }
    assert calls.phase_correction({**CORRECTION, "side": "anything"})["side"] == "father"
    assert calls.phase_correction({"parent": "M", "chr": "7"}) is None
    assert calls.phase_correction({"parent": "M", "chr": "7", "position": True}) is None
    assert calls.phase_correction({"parent": 1, "chr": "7", "position": 5}) is None
    assert calls.phase_corrections_near([{"parent": "M"}], Region("7", 1, 2)) == []


def test_recombination_across_uninformative_gap_spanning_roi_is_detected() -> None:
    # Previous block ends before the flank and next block starts after the flank,
    # leaving an uninformative gap across the ROI where the crossover occurred.
    segments = [
        _block("0", "1", start=100_000, end=REGION.start - calls.ROI_RECOMBINATION_FLANK - 100_000),
        _block("1", "1", start=REGION.end + calls.ROI_RECOMBINATION_FLANK + 100_000, end=3_000_000),
    ]
    assert calls.recombinations_near(segments, REGION) == [
        REGION.end + calls.ROI_RECOMBINATION_FLANK + 100_000
    ]


def test_dominant_requires_two_distinct_contributing_persons_at_roi() -> None:
    # Two affected members where one has no ROI blocks must not resolve a dominant haplotype.
    members = [
        {"sample_id": "A1", "role": "proband", "clinical_status": "affected", "sex": "male"},
        {"sample_id": "A2", "role": "father", "clinical_status": "affected", "sex": "male"},
    ]
    samples = [
        {"sample": "A1", "segments": [_block("1", "0", ("paternal", "unknown"))]},
        {"sample": "A2", "segments": []},
    ]
    model, _ = _call_embryos(members=members, samples=samples, inheritance_model="AD", region=REGION)
    assert not model.informative and model.signatures == ()

    # Two samples belonging to the same individual (same person_id) do not count as two persons.
    dup_members = [
        {"sample_id": "A1", "person_id": "P1", "role": "proband", "clinical_status": "affected", "sex": "male"},
        {"sample_id": "A1_DUP", "person_id": "P1", "role": "proband", "clinical_status": "affected", "sex": "male"},
    ]
    dup_samples = [
        {"sample": "A1", "segments": [_block("1", "0", ("paternal", "unknown"))]},
        {"sample": "A1_DUP", "segments": [_block("1", "0", ("paternal", "unknown"))]},
    ]
    dup_model, _ = _call_embryos(members=dup_members, samples=dup_samples, inheritance_model="AD", region=REGION)
    assert not dup_model.informative and dup_model.signatures == ()
