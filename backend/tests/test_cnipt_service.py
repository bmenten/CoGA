"""The conventional NIPT's result for a family (``cnipt_service``), with its datastores faked:
each maternal plasma's stored ccnv QC and segments judged by the rule with the profile's bounds,
each bound labelled from the QC-threshold catalogue; a family without ccnv output answers 404. An
analyst's assessment stands beside its target, and says when it was made of another result.
All values are synthetic (``_ccnv_output.py``)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException
from pydantic import ValidationError
import pytest

from backend.app.schemas import CniptAssessmentUpdate
from backend.app.services import cnipt_service
from backend.app.services.analysis_scope import AnalysisNotNamed
from backend.app.services.family_package_records import suffixed_source
from backend.tests._ccnv_output import fake_finding_names, qc_payload


def _row(chrom: str, start: int, end: int, value: float, **details: Any) -> dict[str, Any]:
    return {
        "chr": chrom,
        "start": start,
        "end": end,
        "value": value,
        "metadata_json": json.dumps({"source": "ccnv", "filename": "s.bed.gz", "line_no": 2, **details}),
    }


# The conventional NIPT of the pregnancy ZW1, by its key; its package lists the plasma and the fetus.
CNIPT = "conventional_nipt:ZW1"
_ONE_PREGNANCY = {"analyses": [CNIPT], "package_imports": {CNIPT: {"members": ["CFDNA1", "FETUS1"]}}}


def _install(
    monkeypatch: pytest.MonkeyPatch,
    *,
    sample_metadata: dict[str, Any],
    configured: dict,
    family_metadata: dict[str, Any] = _ONE_PREGNANCY,
    more_rows: list[dict[str, Any]] = (),  # type: ignore[assignment]
    assessments: dict[tuple[str, str], dict[str, Any]] | None = None,
) -> list[dict]:
    asked: list[dict] = []

    async def context(*_args: Any, **_kwargs: Any) -> Any:
        return SimpleNamespace(
            family_id="CNIPT1",
            family_uuid="family-uuid",
            assembly_name="GRCh38",
            assembly_id="assembly-uuid",
            sample_rows=[
                {"sample_id": "CFDNA1", "sample_uuid": "uuid-1", "sample_metadata": sample_metadata, "role": "mother"},
                {"sample_id": "FETUS1", "sample_uuid": "uuid-2", "sample_metadata": {}, "role": "fetus"},
                *more_rows,
            ],
            family_metadata=family_metadata,
        )

    async def rows(_assembly: str, **kwargs: Any) -> list[dict[str, Any]]:
        asked.append(kwargs)
        return [
            _row("21", 0, 46_000_000, 0.07, zscore=9.0, call="gain", implied_ff=0.12, discordant=False, origin_call="FETAL_CONSTITUTIONAL"),
            _row("1", 0, 240_000_000, 0.001, zscore=0.1),
        ]

    async def thresholds(_session: Any, profile_key: str) -> dict:
        assert profile_key == "nipt_conventional"
        return configured

    async def assessed(_session: Any, family_uuid: str) -> dict[tuple[str, str], dict[str, Any]]:
        assert family_uuid == "family-uuid"
        return assessments or {}

    monkeypatch.setattr(cnipt_service, "cnipt_assessment_rows", assessed)
    monkeypatch.setattr(cnipt_service, "build_family_metadata_context", context)
    monkeypatch.setattr(cnipt_service, "fetch_interval_track_rows", rows)
    monkeypatch.setattr(cnipt_service, "resolve_profile_thresholds", thresholds)
    monkeypatch.setattr(cnipt_service, "named_cnipt_findings", fake_finding_names)
    return asked


@pytest.mark.asyncio
async def test_each_plasma_is_judged_from_its_stored_qc_and_segments(monkeypatch: pytest.MonkeyPatch) -> None:
    stored = {"ccnv": {"qc": qc_payload("CFDNA1"), "qc_file": "CFDNA1_qc.json"}}
    asked = _install(monkeypatch, sample_metadata=stored, configured={"cnipt.call_zscore": {"warn_value": 2.0, "error_value": 4.0}})

    result = await cnipt_service.get_family_cnipt_result(None, family_id="CNIPT1", user=None)  # type: ignore[arg-type]

    (sample,) = result.samples
    assert (result.family_id, sample.sample_id, sample.qc_file, sample.status) == ("CNIPT1", "CFDNA1", "CFDNA1_qc.json", "result")
    # The plasma's segments of its ccnv track, with their values.
    assert asked == [
        {
            "sample_uuid": "uuid-1",
            "family_uuid": "family-uuid",
            "track_type": "segments",
            "chromosomes": [],
            # The pregnancy's own ccnv source (family_package_records.suffixed_source).
            "source": suffixed_source("ccnv", "ZW1"),
            "include_metadata": True,
        }
    ]
    assert (result.analysis, result.fetuses, result.multiple_pregnancy_note) == (CNIPT, ["FETUS1"], None)
    targets = {target.target: target.verdict for target in sample.targets}
    assert (targets["21"], targets["1"]) == ("high_risk", "low_risk")
    # Each finding is named from the family's assembly (cnipt_finding_names).
    assert [(finding.chrom, finding.cytoband) for finding in sample.findings] == [("21", "21q1 (assembly-uuid)")]
    bounds = {bound.key: bound for bound in sample.bounds}
    assert (bounds["cnipt.call_zscore"].label, bounds["cnipt.call_zscore"].error_value, bounds["cnipt.call_zscore"].provisional) == (
        "cNIPT: segment |z-score|",
        4.0,
        False,
    )
    assert bounds["cnipt.fetal_fraction"].provisional is True
    assert sample.read_metrics == {"effective_reads_kept": 12_000_000.0, "usable_bins": 6.0, "total_bins": 7.0, "lambda_gc": 1.0}


@pytest.mark.asyncio
async def test_a_family_without_ccnv_output_answers_404(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, sample_metadata={"assays": ["nipt_cfdna"]}, configured={})

    with pytest.raises(HTTPException) as refused:
        await cnipt_service.get_family_cnipt_result(None, family_id="CNIPT1", user=None)  # type: ignore[arg-type]
    assert refused.value.status_code == 404


@pytest.mark.asyncio
async def test_each_pregnancy_reads_its_own_plasma_and_a_twin_pregnancy_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    # Two pregnancies of one woman (the owner's decision of 2026-11-21), the later of twins: each
    # conventional NIPT reads the plasma its package lists, never the other pregnancy's.
    later = "conventional_nipt:ZW2"
    stored = {"ccnv": {"qc": qc_payload("CFDNA1"), "qc_file": "CFDNA1_qc.json"}}
    metadata = {
        "analyses": [CNIPT, later],
        "package_imports": {
            CNIPT: {"members": ["CFDNA1", "FETUS1"]},
            later: {"members": ["CFDNA2", "TWIN1", "TWIN2"]},
        },
    }
    asked = _install(
        monkeypatch,
        sample_metadata=stored,
        configured={},
        family_metadata=metadata,
        more_rows=[
            {"sample_id": "CFDNA2", "sample_uuid": "uuid-3", "sample_metadata": {"ccnv": {"qc": qc_payload("CFDNA2", gestation="singleton"), "qc_file": "CFDNA2_qc.json"}}, "role": "mother"},
            {"sample_id": "TWIN1", "sample_uuid": "uuid-4", "sample_metadata": {}, "role": "fetus"},
            {"sample_id": "TWIN2", "sample_uuid": "uuid-5", "sample_metadata": {}, "role": "fetus"},
        ],
    )
    # Several pregnancies: the request names one.
    with pytest.raises(AnalysisNotNamed):
        await cnipt_service.get_family_cnipt_result(None, family_id="CNIPT1", user=None)  # type: ignore[arg-type]

    result = await cnipt_service.get_family_cnipt_result(None, family_id="CNIPT1", user=None, analysis=later)  # type: ignore[arg-type]
    assert [sample.sample_id for sample in result.samples] == ["CFDNA2"]
    assert [entry["sample_uuid"] for entry in asked] == ["uuid-3"]
    assert {entry["source"] for entry in asked} == {suffixed_source("ccnv", "ZW2")}
    assert result.fetuses == ["TWIN1", "TWIN2"]
    assert result.multiple_pregnancy_note is not None and "one fetus or in more than one" in result.multiple_pregnancy_note
    # ccnv read a singleton: said among the plasma's warnings, which the page, the report and the
    # signed record hold.
    conflict = "ccnv read a singleton pregnancy, but the package lists 2 fetuses"
    assert [warning.startswith(conflict) for warning in result.samples[0].warnings].count(True) == 1

    first = await cnipt_service.get_family_cnipt_result(None, family_id="CNIPT1", user=None, analysis=CNIPT)  # type: ignore[arg-type]
    assert [sample.sample_id for sample in first.samples] == ["CFDNA1"]
    assert first.multiple_pregnancy_note is None
    assert not any("twin setting" in warning for warning in first.samples[0].warnings)


_SAVED_AT = datetime(2026, 11, 20, 9, 0, tzinfo=timezone.utc)


def _assessment(**fields: Any) -> dict[str, Any]:
    """A stored assessment of chromosome 21, made of the result ``_install`` gives it."""
    return {
        "assessment": "agreed",
        "note": None,
        "assessed_verdict": "high_risk",
        "assessed_reasons": [],
        "updated_by": "analyst",
        "updated_at": _SAVED_AT,
        **fields,
    }


@pytest.mark.asyncio
async def test_an_assessment_stands_beside_its_target_and_says_when_the_result_became_another(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stored = {"ccnv": {"qc": qc_payload("CFDNA1"), "qc_file": "CFDNA1_qc.json"}}

    async def chromosome_21(assessments: dict[tuple[str, str], dict[str, Any]]) -> Any:
        _install(monkeypatch, sample_metadata=stored, configured={}, assessments=assessments)
        result = await cnipt_service.get_family_cnipt_result(None, family_id="CNIPT1", user=None)  # type: ignore[arg-type]
        targets = {target.target: target for target in result.samples[0].targets}
        assert targets["1"].assessment is None
        return targets["21"]

    # Another sample's assessment of the same target is not this plasma's.
    target = await chromosome_21({("uuid-2", "21"): _assessment()})
    assert (target.verdict, target.assessment) == ("high_risk", None)

    made = await chromosome_21({("uuid-1", "21"): _assessment(assessed_reasons=target.reasons)})
    assert made.assessment.model_dump() == {
        "assessment": "agreed",
        "note": None,
        "assessed_verdict": "high_risk",
        "current": True,
        "updated_by": "analyst",
        "updated_at": _SAVED_AT,
    }
    # Made of another verdict, or of the same one for other reasons.
    for earlier in ({"assessed_verdict": "inconclusive", "assessed_reasons": target.reasons}, {"assessed_reasons": ["z 3.1"]}):
        stale = await chromosome_21({("uuid-1", "21"): _assessment(**earlier)})
        assert stale.verdict == "high_risk" and stale.assessment.current is False


@pytest.mark.parametrize(
    ("payload", "refused"),
    [
        ({"assessment": "agreed"}, False),
        ({"assessment": "technical_artifact", "note": "One noisy bin."}, False),
        ({"assessment": None}, False),
        # An assessment that does not agree with the result says why.
        ({"assessment": "technical_artifact"}, True),
        ({"assessment": "maternal_or_mosaic", "note": "  "}, True),
        ({"assessment": None, "note": "Why?"}, True),
        ({"assessment": "false_positive", "note": "x"}, True),
    ],
)
def test_which_assessments_are_accepted(payload: dict[str, Any], refused: bool) -> None:
    body = {"sample_id": "CFDNA1", "target": "21", "expected_updated_at": None, **payload}
    if refused:
        with pytest.raises(ValidationError):
            CniptAssessmentUpdate.model_validate(body)
    else:
        assert CniptAssessmentUpdate.model_validate(body).assessment == payload["assessment"]


def test_an_assessment_names_the_version_it_was_made_against() -> None:
    with pytest.raises(ValidationError):
        CniptAssessmentUpdate.model_validate({"sample_id": "CFDNA1", "target": "21", "assessment": "agreed"})


@pytest.mark.asyncio
async def test_only_a_plasma_and_target_of_the_analysis_can_be_assessed(monkeypatch: pytest.MonkeyPatch) -> None:
    stored = {"ccnv": {"qc": qc_payload("CFDNA1"), "qc_file": "CFDNA1_qc.json"}}
    _install(monkeypatch, sample_metadata=stored, configured={})
    for sample_id, target in (("FETUS1", "21"), ("CFDNA1", "23")):
        with pytest.raises(HTTPException) as unknown:
            await cnipt_service.assess_cnipt_target(
                None,  # type: ignore[arg-type]
                family_id="CNIPT1",
                payload=CniptAssessmentUpdate(
                    sample_id=sample_id, target=target, assessment="agreed", expected_updated_at=None
                ),
                user=None,  # type: ignore[arg-type]
            )
        assert unknown.value.status_code == 404
