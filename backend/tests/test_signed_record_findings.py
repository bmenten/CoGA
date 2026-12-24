"""What the signed analysis record freezes of the repeat calls and the Paraphase results
(``signed_record_findings``).

Each TRGT call with its status, the thresholds and the catalogue behind it; each Paraphase
result with its status and the catalogue rule behind it, read from Paraphase 3's and 4's layout
alike; and which kinds of finding the record of one of a family's analyses holds the calls of,
by the sources they are stored under. The near-boundary warnings and QA's counting units are in
``test_signed_record_repeat_count_units.py``.
"""

from __future__ import annotations

import asyncio
import json
import types
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from backend.app.schemas import (
    FamilyParaphaseTableOut,
    ParaphaseExtraFieldOut,
    ParaphaseGeneResultOut,
    ParaphaseMetricOut,
    ParaphaseSampleResultOut,
)
from backend.app.services import signed_record_findings as srf
from backend.app.services import signed_record_sections as srs
from backend.app.services.signout_scope import WHOLE_FAMILY, SignoutScope
from backend.tests import _paraphase_layouts
from backend.tests._query_results import FragmentSession as _Session
from backend.tests._repeat_fakes import SIGNED_CATALOGUE_ROWS, htt_family_table
from backend.tests._signed_record_fixture import NOTHING_REPORTED, freeze_sections_read_elsewhere, json_of


def _context() -> types.SimpleNamespace:
    return types.SimpleNamespace(
        family_uuid="11111111-1111-1111-1111-111111111111",
        family_id="FAM1",
        assembly_id="22222222-2222-2222-2222-222222222222",
        assembly_name="GRCh38",
        sample_rows=[],
    )


# --- Repeat expansions and Paraphase ----------------------------------------------


def test_each_repeat_call_is_frozen_with_its_status_and_the_thresholds_behind_it(monkeypatch) -> None:
    async def _table(session, *, context):
        return htt_family_table()

    monkeypatch.setattr(srf, "get_family_repeat_expansion_table_response", _table)
    out = json_of(asyncio.run(srf.repeat_expansion_calls(_Session({"FROM repeat_loci": SIGNED_CATALOGUE_ROWS}), _context())))

    [locus] = out["loci"]
    assert (locus["locus_id"], locus["gene"], locus["status"]) == ("HD_HTT", "HTT", "pathogenic")
    assert locus["thresholds"] == {
        "intermediate_min": 27,
        "premutation_min": None,
        "pathogenic_min": 36,
        "benign_min": None,
        "benign_max": None,
        "pathogenic_max": None,
    }
    assert [(call["sample"], call["status"]) for call in locus["calls"]] == [
        ("FATHER", "normal"),
        ("PROBAND", "pathogenic"),
    ]
    # Neither count is near a boundary (repeat_count_units): no warning beside either allele.
    assert locus["calls"][1]["alleles"] == [
        {
            "repeat_count": 18,
            "trgt_repeat_count": 18,
            "bp_length": 54,
            "length_range": None,
            "support_reads": None,
            "purity": None,
            "methylation": None,
            "interruption_label": None,
            "status": "normal",
            "count_unit_warning": None,
            "parents": None,
        },
        {
            "repeat_count": 40,
            "trgt_repeat_count": 40,
            "bp_length": 120,
            "length_range": "117-126",
            "support_reads": 12,
            "purity": 0.98,
            "methylation": 0.42,
            "interruption_label": None,
            "status": "pathogenic",
            "count_unit_warning": None,
            "parents": None,
        },
    ]
    # No QA record for the locus: no correction.
    assert locus["count_units"] == {
        "count_offset": 0,
        "reason": None,
        "updated_by": None,
        "updated_at": None,
    }
    assert out["count_unit_margin"] == 3
    catalogue = out["catalogue"]
    assert catalogue["loci"] == 2
    assert catalogue["sources"] == ["CoGA built-in", "STRchive"]
    assert len(catalogue["digest"]) == 64


def test_the_repeat_catalogue_digest_moves_with_a_threshold() -> None:
    same = json_of(asyncio.run(srf.repeat_catalogue_identity(_Session({"FROM repeat_loci": SIGNED_CATALOGUE_ROWS}))))
    again = json_of(asyncio.run(srf.repeat_catalogue_identity(_Session({"FROM repeat_loci": SIGNED_CATALOGUE_ROWS}))))
    moved_rows = [dict(SIGNED_CATALOGUE_ROWS[0], pathogenic_min=40), SIGNED_CATALOGUE_ROWS[1]]
    moved = json_of(asyncio.run(srf.repeat_catalogue_identity(_Session({"FROM repeat_loci": moved_rows}))))
    assert same == again
    assert moved["digest"] != same["digest"]


def test_the_paraphase_catalogue_identity_versions_the_catalogue_a_worker_holds(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The Paraphase medical-regions catalogue is read once per worker and held: its identity,
    which the record freezes, is the version the sign-out check reads of it. A changed file is
    the worker's catalogue once the worker reads it again, and then moves the identity."""
    import hashlib

    from backend.app.services import paraphase_pg

    configured = tmp_path / "regions.json"

    def write(norm: int) -> None:
        region = {"region_id": "synthetic", "genes": ["SYN1"], "expected_copy_number": {"gene_cn": [norm, norm]}}
        raw = json.dumps({"regions": [region]}).encode("utf-8")
        configured.write_bytes(raw)
        monkeypatch.setattr(paraphase_pg, "PARAPHASE_PINNED_REGIONS_SHA256", hashlib.sha256(raw).hexdigest())

    write(2)
    monkeypatch.setattr(paraphase_pg.settings, "paraphase_medical_regions_path", str(configured))
    paraphase_pg.load_paraphase_medical_regions.cache_clear()
    try:
        held = srf.paraphase_catalogue_identity()
        write(1)
        # The worker reads what it holds: the record and its version are of the same catalogue.
        assert srf.paraphase_catalogue_identity() == held
        paraphase_pg.load_paraphase_medical_regions.cache_clear()
        moved = srf.paraphase_catalogue_identity()
    finally:
        paraphase_pg.load_paraphase_medical_regions.cache_clear()
    assert moved.regions == held.regions == 1
    assert moved.digest != held.digest


def test_a_catalogue_threshold_that_is_no_whole_number_is_digested_as_none() -> None:
    # The catalogue keeps some thresholds as text in its metadata: one that reads as no whole
    # number (a bool, a word, an infinity) is digested as none, as an absent one is.
    absent = json_of(asyncio.run(srf.repeat_catalogue_identity(_Session({"FROM repeat_loci": SIGNED_CATALOGUE_ROWS}))))
    for unread in (True, "not a number", "inf", float("inf")):
        rows = [dict(SIGNED_CATALOGUE_ROWS[0], benign_min=unread), SIGNED_CATALOGUE_ROWS[1]]
        out = json_of(asyncio.run(srf.repeat_catalogue_identity(_Session({"FROM repeat_loci": rows}))))
        assert out == absent, unread


def _paraphase_table() -> FamilyParaphaseTableOut:
    return FamilyParaphaseTableOut(
        genes=[
            ParaphaseGeneResultOut(
                gene_symbol="SMN1",
                is_medically_relevant=True,
                samples={
                    "PROBAND": ParaphaseSampleResultOut(
                        sample="PROBAND",
                        clinical_status="pathogenic",
                        total_cn=2,
                        gene_cn=0,
                        copy_number_signal=True,
                        copy_number_metrics=[ParaphaseMetricOut(key="smn1_cn", label="SMN1 CN", value=0.0)],
                        uploaded_at=datetime(2026, 10, 2, tzinfo=timezone.utc),
                    )
                },
            ),
            ParaphaseGeneResultOut(gene_symbol="GBA", is_medically_relevant=True, samples={}),
            ParaphaseGeneResultOut(
                gene_symbol="RCCX",
                is_medically_relevant=True,
                samples={
                    "PROBAND": ParaphaseSampleResultOut(
                        sample="PROBAND",
                        clinical_status="review",
                        total_cn=4,
                        copy_number_metrics=[ParaphaseMetricOut(key="total_cn", label="Total CN", value=4.0)],
                        extra_fields=[
                            ParaphaseExtraFieldOut(key="annotated_alleles", label="Annotated Alleles", value=["WT", "Q319X"]),
                            ParaphaseExtraFieldOut(key="phasing_success", label="Phasing Success", value=True),
                        ],
                    )
                },
            ),
        ]
    )


def test_each_paraphase_result_is_frozen_with_its_status_and_the_rule_behind_it(monkeypatch) -> None:
    async def _table(session, *, context):
        return _paraphase_table()

    monkeypatch.setattr(srf, "get_family_paraphase_table_response", _table)
    out = json_of(asyncio.run(srf.paraphase_results(_Session(), _context())))

    assert [gene["gene"] for gene in out["genes"]] == ["GBA", "RCCX", "SMN1"]
    smn = out["genes"][2]
    assert smn["region_id"] == "smn1_smn2"
    # The catalogue's rule the status was read with, and the copy-number norm.
    assert smn["status_rule"]["field"] == "smn1_cn"
    assert smn["allele_rule"] is None
    assert smn["expected_copy_number"]["smn1_cn"] == [1.0, 1.0]
    [result] = smn["samples"]
    assert (result["sample"], result["status"], result["copy_number_signal"]) == ("PROBAND", "pathogenic", True)
    assert result["copy_number"] == [{"key": "smn1_cn", "label": "SMN1 CN", "value": 0.0}]
    assert result["allele_reading"] is None
    assert result["loaded_at"] == "2026-10-02T00:00:00+00:00"
    # RCCX's status reads the alleles: its rule, and the labels and phasing it read.
    rccx = out["genes"][1]
    assert rccx["status_rule"] is None
    assert rccx["allele_rule"]["field"] == "annotated_alleles"
    assert "WT" in rccx["allele_rule"]["normal"]
    [result] = rccx["samples"]
    assert result["allele_reading"] == {"alleles": ["WT", "Q319X"], "phasing_success": True}
    assert out["catalogue"]["regions"] > 0 and len(out["catalogue"]["digest"]) == 64


@pytest.mark.parametrize(
    "payload",
    [_paraphase_layouts.paraphase_3_json(), _paraphase_layouts.paraphase_4_json()],
    ids=["paraphase-3", "paraphase-4"],
)
def test_the_record_freezes_the_same_paraphase_calls_in_either_layout(payload) -> None:
    # Paraphase 4 writes the region's own fields under region_specific_info: the record reads
    # the imported results through the page, as the sign-out does.
    session = _paraphase_layouts.StoredParaphaseSession(_paraphase_layouts.import_rows(payload))
    out = json_of(asyncio.run(srf.paraphase_results(session, _paraphase_layouts.family_context())))

    results = {gene["gene"]: gene["samples"][0] for gene in out["genes"]}
    assert (results["gba"]["status"], results["gba"]["fusion_count"]) == ("review", 1)
    assert (results["tnxb"]["status"], results["tnxb"]["gene_cn"]) == ("review", 1)
    assert results["smn1"]["status"] == "carrier"
    assert {"key": "smn1_cn", "label": "SMN1 CN", "value": 1.0} in results["smn1"]["copy_number"]
    assert results["rccx"]["status"] == "none"
    assert results["rccx"]["allele_reading"] == {"alleles": ["WT", "pseudogene_deletion"], "phasing_success": True}


def test_a_region_without_a_copy_number_norm_freezes_none() -> None:
    assert srf._expected_copy_number({"expected_copy_number": {}}) is None


# --- Which kinds of finding a record holds the calls of ---------------------------


def _germline_scope(analysis: str) -> SignoutScope:
    """Short-read then long-read WGS of the same DNA: the long-read package brings the repeat
    calls and the Paraphase results."""
    return SignoutScope(
        analysis=analysis,
        own={"repeats": frozenset({"trgt"}), "paraphase": frozenset({"paraphase"})} if analysis == "long_read_wgs" else {},
        others={} if analysis == "long_read_wgs" else {"repeats": frozenset({"trgt"}), "paraphase": frozenset({"paraphase"})},
        held=frozenset({"long_read_wgs", "short_read_wgs"}),
    )


class _SourcesSession(_Session):
    """``_Session`` that answers the read of the sources the family's repeat calls are stored
    under (``finding_kinds_held``) with ``sources``."""

    def __init__(self, sources: list[str]) -> None:
        super().__init__({"FROM repeat_loci": SIGNED_CATALOGUE_ROWS})
        self.sources = sources

    async def execute(self, statement: Any, params: Any = None) -> Any:
        if "SELECT DISTINCT source FROM repeat_expansions" in str(statement):
            self.executed.append((str(statement), params))
            return types.SimpleNamespace(scalars=lambda: types.SimpleNamespace(all=lambda: list(self.sources)))
        return await super().execute(statement, params)


def test_the_repeat_and_paraphase_calls_are_the_analysis_s_by_the_sources_they_are_stored_under() -> None:
    def _held(analysis: str | None, sources: list[str]) -> frozenset[str]:
        scope = WHOLE_FAMILY if analysis is None else _germline_scope(analysis)
        return asyncio.run(srf.finding_kinds_held(_SourcesSession(sources), _context(), scope))

    # The long-read package brought the TRGT calls and the Paraphase results.
    assert _held("long_read_wgs", ["trgt"]) == {"repeats", "paraphase"}
    assert _held("short_read_wgs", ["trgt"]) == frozenset()
    # A family holding no repeat call: nothing to tell, every analysis's (an empty section).
    assert _held("short_read_wgs", []) == {"repeats"}
    # A sign-out of the whole family reads no sources.
    session = _SourcesSession(["trgt"])
    assert asyncio.run(srf.finding_kinds_held(session, _context(), WHOLE_FAMILY)) == srf.FINDING_KINDS
    assert session.executed == []


def test_every_record_holds_the_repeat_and_paraphase_sections_with_the_analysis_s_calls(monkeypatch) -> None:
    async def _table(session, *, context):
        return htt_family_table()

    async def _paraphase(session, *, context):
        return _paraphase_table()

    freeze_sections_read_elsewhere(monkeypatch)
    monkeypatch.setattr(srf, "get_family_repeat_expansion_table_response", _table)
    monkeypatch.setattr(srf, "get_family_paraphase_table_response", _paraphase)

    def _sections(analysis: str | None) -> dict[str, Any]:
        scope = WHOLE_FAMILY if analysis is None else _germline_scope(analysis)
        session = _SourcesSession(["trgt"])
        kinds = asyncio.run(srf.finding_kinds_held(session, _context(), scope))
        return json_of(asyncio.run(
            srs.build_record_sections(
                session, context=_context(), **NOTHING_REPORTED, scope=scope, finding_kinds=kinds
            )
        ))

    short_read, long_read, whole = _sections("short_read_wgs"), _sections("long_read_wgs"), _sections(None)
    # The long-read analysis's record, as the whole family's, holds the calls.
    assert [locus["locus_id"] for locus in long_read["repeat_expansions"]["loci"]] == ["HD_HTT"]
    assert long_read["repeat_expansions"] == whole["repeat_expansions"]
    assert long_read["paraphase"] == whole["paraphase"] and long_read["paraphase"]["genes"]
    # The short-read analysis's holds both sections without a call: as a family that holds none,
    # so its record signed whole before the long-read import still matches its check after it.
    assert short_read["repeat_expansions"]["loci"] == [] and short_read["paraphase"]["genes"] == []
    assert short_read["repeat_expansions"]["catalogue"] == whole["repeat_expansions"]["catalogue"]
    # Every other section is each analysis's.
    for key in ("variant_descriptions", "gene_panels", "reference_data", "coverage_tracks", "package_intake"):
        assert key in short_read and key in long_read, key
