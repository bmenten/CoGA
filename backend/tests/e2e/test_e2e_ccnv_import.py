"""A conventional NIPT's ccnv output through the package import, E2E.

A synthetic plasma's ccnv output (``_ccnv_output.py``: bins with one masked bin, three segments
with a chr21 gain, the calls VCF holding that gain, and the QC file) goes through the package
import into real Postgres and ClickHouse, as a family of its own (a new id each run). Then:

* the family is a conventional NIPT and its plasma is tagged as one;
* the bins are the plasma's ``coverage`` track and the segments its ``segments`` track, source
  the pregnancy's ``ccnv`` source, each row with ccnv's values beside it, and the masked bin left out;
* the gain is a structural variant of the plasma, under that source, read back by the family's
  structural-variant list as a gain;
* the QC file is kept with the plasma (``samples.metadata.ccnv``), and each of the four files is
  recorded with its SHA-256;
* ``GET /families/{family_id}/track-availability`` offers the ccnv coverage and segments, serves
  the coverage as a log2 ratio, and serves the plasma's fetal fraction (ccnv's effective one,
  beside the active one), fetal sex and sex-chromosome call, which the views draw the plasma's
  track with;
* a segments read serves each ccnv segment with ccnv's values (its call, expected ratio, implied
  fetal fraction, discordance, origin), which the views colour it by and show on hover;
* ``GET /families/{family_id}/cnipt`` reads the conventional NIPT's result from the stored QC and
  segments: the chr21 gain a high risk, the bounds provisional in a new database;
* the sign-out lists the targets without an assessment, and ``PUT …/cnipt/assessment`` saves the one
  of chr21 beside its result, which the signed record then holds;
* the sign-out (``POST /families/{family_id}/report/sign-out``) is refused under the Sample QC
  until acknowledged, naming the result on provisional bounds and nothing else (the cNIPT Sample
  QC runs no check); acknowledged, the signed record
  holds the result as the page served it, with its inputs, and the sign-out check finds it
  unchanged.

Everything runs in ONE event loop, with an in-process ``httpx.ASGITransport`` client for the
API (see test_e2e_api_contract.py for why).

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``e2e`` job sets it.
"""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import pytest
import yaml

from backend.tests._ccnv_output import qc_payload, write_ccnv_output
from backend.tests._kept_manifest import kept_manifest
from backend.tests.e2e._harness import ensure_postgres_schema
from backend.app.services.family_package_records import suffixed_source

# The conventional NIPT's ccnv source, its pregnancy's own (family_package_records.suffixed_source).
CCNV = suffixed_source("ccnv", "ZW1")

pytestmark = pytest.mark.integration


def _write_package(root: Path, family_id: str, sample: str) -> None:
    entry = write_ccnv_output(root, sample)
    (root / "family.ped").write_text(f"{family_id}\t{sample}\t0\t0\t2\t-9\trole=mother\n", encoding="utf-8")
    manifest = {
        "schema_version": 1,
        "family_id": family_id,
        "ped": "family.ped",
        "analysis_type": "conventional_nipt",
        "pregnancy_id": "ZW1",
        "samples": {sample: {"assay": "cnipt_cfdna"}},
        "datasets": {"ccnv": {"per_sample": {sample: entry}}},
    }
    (root / "manifest.yaml").write_text(yaml.safe_dump(manifest), encoding="utf-8")


async def _exercise(base: Path, family_id: str) -> dict:
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy import text

    from backend.app.core.clickhouse import init_clickhouse_schema
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.main import app
    from backend.app.services import family_package_import as package_import
    from backend.app.services.clickhouse_interval_tracks import fetch_interval_track_rows
    from backend.app.services.clickhouse_variant_storage import ensure_clickhouse_variant_tables
    from backend.tests.e2e import _harness

    await ensure_postgres_schema()
    await init_clickhouse_schema()
    await ensure_clickhouse_variant_tables(_harness.ASSEMBLY)
    sessionmaker = get_postgres_sessionmaker()
    async with sessionmaker() as session:
        admin, project_id, _assembly_id = await _harness.ensure_e2e_project(session)

    sample = f"CFDNA_{family_id}"  # sample ids are unique across families
    root = base / family_id
    _write_package(root, family_id, sample)
    async with sessionmaker() as session:
        result = await package_import.execute_family_package_import(
            session,
            folder_path=str(root),
            manifest_text=kept_manifest(root),
            project_id=project_id,
            dry_run=False,
            user=admin,
            conflict_mode="cancel",
        )
    out: dict = {
        "sample": sample,
        "import": {
            "completed": result.completed,
            "error": result.error,
            "datasets": {d.dataset_type: (d.status, d.message) for d in result.datasets},
        },
    }

    async with sessionmaker() as session:
        family = (
            await session.execute(
                text("SELECT id::text AS id, metadata FROM families WHERE family_id = :f"), {"f": family_id}
            )
        ).mappings().one()
        out["family_metadata"] = family["metadata"]
        out["sample_metadata"] = (
            await session.execute(
                text("SELECT metadata FROM samples WHERE family_id = CAST(:f AS uuid) AND sample_id = :s"),
                {"f": family["id"], "s": sample},
            )
        ).scalar_one()
        out["raw_files"] = sorted(
            (str(row["dataset"]), Path(str(row["storage_path"])).name, len(str(row["sha256"] or "")))
            for row in (
                await session.execute(
                    text(
                        "SELECT dataset, storage_path, sha256 FROM raw_import_files "
                        "WHERE family_id = CAST(:f AS uuid) AND dataset = 'ccnv'"
                    ),
                    {"f": family["id"]},
                )
            ).mappings()
        )
    rows: dict[str, list[tuple[str, int, float, dict]]] = {}
    for track_type in ("coverage", "segments"):
        rows[track_type] = sorted(
            (str(row["chr"]), int(row["start"]), float(row["value"]), json.loads(row["metadata_json"]))
            for row in await fetch_interval_track_rows(
                _harness.ASSEMBLY,
                family_uuid=family["id"],
                track_type=track_type,
                chromosomes=[],
                source=CCNV,
                include_metadata=True,
            )
        )
    out["rows"] = rows

    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://e2e") as ac:
        token = await _harness.login_admin_token(ac)
        ac.headers["Authorization"] = f"Bearer {token}"
        availability = await ac.get(f"/api/families/{family_id}/track-availability")
        out["availability"] = {"status": availability.status_code, "json": availability.json()}
        svs = await ac.get(f"/api/families/{family_id}/structural-variants", params={"source": CCNV})
        out["svs"] = {"status": svs.status_code, "json": svs.json()}
        segments = await ac.get(
            f"/api/bed/{sample}/segments/batch", params={"chrom": ["21", "X"], "source": CCNV}
        )
        out["segments_read"] = {"status": segments.status_code, "json": segments.json()}
        cnipt = await ac.get(f"/api/families/{family_id}/cnipt")
        out["cnipt"] = {"status": cnipt.status_code, "json": cnipt.json()}
        url = f"/api/families/{family_id}/report/sign-out"
        refused = await ac.post(url, json={})
        out["signout_refused"] = {"status": refused.status_code, "json": refused.json()}
        unassessed = await _harness.sign_out(ac, url, _harness.DRIFT_AND_QC_ACKNOWLEDGED)
        out["signout_unassessed"] = {"status": unassessed.status_code, "json": unassessed.json()}
        assessed = await ac.put(
            f"/api/families/{family_id}/cnipt/assessment",
            json={"sample_id": sample, "target": "21", "assessment": "agreed", "expected_updated_at": None},
        )
        out["assessed"] = {"status": assessed.status_code, "json": assessed.json()}
        signed = await _harness.sign_out(
            ac,
            url,
            {
                **_harness.DRIFT_AND_QC_ACKNOWLEDGED,
                "acknowledge_unreviewed_findings": True,
                "unreviewed_findings_acknowledgement_reason": _harness.GATE_ACK,
            },
        )
        out["signout"] = {"status": signed.status_code, "json": signed.json()}
        check = await ac.get(f"/api/families/{family_id}/report/sign-out-check")
        out["signout_check"] = {"status": check.status_code, "json": check.json()}
    return out


@pytest.fixture(scope="module")
def run(tmp_path_factory) -> dict:
    from backend.app.core.config import settings
    from backend.tests.e2e import _harness

    base = tmp_path_factory.mktemp("ccnv_import")
    mp = pytest.MonkeyPatch()
    mp.setattr(settings, "family_import_roots", [str(base)])
    try:
        return _harness.run_async(lambda: _exercise(base, f"CNIPT_{uuid4().hex[:8].upper()}"))
    finally:
        mp.undo()


def test_the_ccnv_output_is_imported_for_a_conventional_nipt(run) -> None:
    assert run["import"]["completed"] is True, run["import"]
    assert run["import"]["datasets"]["ccnv"][0] == "imported", run["import"]["datasets"]
    assert run["family_metadata"]["analyses"] == ["conventional_nipt:ZW1"]
    assert run["sample_metadata"]["assays"] == ["cnipt_cfdna"]


def test_the_bins_and_segments_are_the_plasmas_log2_ratio_tracks_with_ccnvs_values(run) -> None:
    coverage, segments = run["rows"]["coverage"], run["rows"]["segments"]
    # Six bins: the masked one is not stored.
    assert [(chrom, start, value) for chrom, start, value, _kept in coverage] == [
        ("1", 100000, 0.01),
        ("1", 200000, -0.02),
        ("1", 300000, 0.005),
        ("21", 0, 0.09),
        ("21", 100000, 0.08),
        ("X", 0, 0.001),
    ]
    assert coverage[-1][3]["branch"] == "female_sex" and coverage[0][3]["zscore"] == 0.2
    gain = next(kept for chrom, _start, _value, kept in segments if chrom == "21")
    assert (gain["call"], gain["implied_ff"], gain["origin_call"], gain["discordant"]) == (
        "gain",
        0.118,
        "FETAL_CONSTITUTIONAL",
        False,
    )


def test_the_gain_is_a_structural_variant_of_the_plasma(run) -> None:
    assert run["svs"]["status"] == 200, run["svs"]
    (variant,) = run["svs"]["json"]["variants"]
    assert (variant["chr"], variant["start"], variant["end"], variant["type"], variant["source"]) == (
        "21",
        1,
        200000,
        "DUP",
        CCNV,
    )
    assert variant["copy_change"] == "gain"
    # The plasma carries it, at no stated zygosity: the SV tracks draw it.
    assert [(call["sample"], call["gt"]) for call in variant["genotypes"]] == [(run["sample"], "./1")]


def test_the_qc_file_and_the_four_files_are_kept(run) -> None:
    sample = run["sample"]
    kept = run["sample_metadata"]["ccnv"]
    assert kept == {"qc": qc_payload(sample), "qc_file": f"{sample}_qc.json"}
    assert run["raw_files"] == sorted(
        ("ccnv", f"{sample}{suffix}", 64)
        for suffix in ("_bins.bed.gz", "_segments.bed.gz", "_calls.vcf.gz", "_qc.json")
    )


def test_the_viewers_are_offered_the_ccnv_tracks_as_log2_ratios(run) -> None:
    assert run["availability"]["status"] == 200, run["availability"]
    served = run["availability"]["json"]["samples"][run["sample"]]
    assert CCNV in served["coverage_sources"] and CCNV in served["segments_sources"]
    assert served["coverage_contents"][CCNV] == "log2_ratio"


def test_the_viewers_are_served_the_plasmas_fetal_fraction_and_calls(run) -> None:
    served = run["availability"]["json"]["samples"][run["sample"]]["ccnv"]
    # The expected lines are drawn at ccnv's effective fetal fraction; the others beside it.
    assert (served["fetal_fraction"], served["active_ff"], served["active_ff_source"]) == (0.121111, 0.081234, "FUSED")
    assert (served["fetal_sex"], served["sca_call"], served["low_ff_warning"]) == ("F", "XX", False)


def test_each_ccnv_segment_is_read_with_ccnvs_values(run) -> None:
    assert run["segments_read"]["status"] == 200, run["segments_read"]
    body = run["segments_read"]["json"]
    assert body["bed_type"] == "segments"
    by_chrom = {item["chr"]: item for item in body["items"]}
    assert by_chrom["21"]["details"] == {
        "zscore": 5.6,
        "weight": 282.0,
        "bin_count": 2,
        "call": "gain",
        "expected_ratio": 0.08482,
        "implied_ff": 0.118,
        "discordant": False,
        "frag_short_ratio": 0.205,
        "frag_llr_size": 120.5,
        "origin_call": "FETAL_CONSTITUTIONAL",
    }
    # A segment ccnv did not call has no call.
    assert "call" not in by_chrom["X"]["details"]


def test_the_conventional_nipt_result_is_read_from_the_stored_qc_and_segments(run) -> None:
    assert run["cnipt"]["status"] == 200, run["cnipt"]
    (sample,) = run["cnipt"]["json"]["samples"]
    assert (sample["sample_id"], sample["status"], sample["fetal_sex"]) == (run["sample"], "result", "F")
    targets = {target["target"]: target["verdict"] for target in sample["targets"]}
    # The chr21 gain spans the chromosome's segments, at |z| 5.6, its implied fetal fraction
    # (11.8 %) concordant with the plasma's (12.1 %), of fetal origin: a high risk.
    assert targets["21"] == "high_risk"
    assert targets["1"] == "low_risk"
    # ccnv gives no segment of chromosome 2 in this synthetic output.
    assert targets["2"] == "no_result"
    assert targets["sex_chromosomes"] == "low_risk"
    # No bound is set by QA in a new database: each applies its provisional value, and says so.
    assert {bound["key"]: bound["provisional"] for bound in sample["bounds"]} == {
        "cnipt.fetal_fraction": True,
        "cnipt.call_zscore": True,
        "cnipt.implied_ff_ratio_min": True,
        "cnipt.implied_ff_ratio_max": True,
        "cnipt.sca_confidence": True,
        "cnipt.min_cnv_size": True,
    }


def test_the_sign_out_holds_a_result_on_provisional_bounds_until_acknowledged(run) -> None:
    refused = run["signout_refused"]
    assert refused["status"] == 409, refused
    detail = refused["json"]["detail"]
    assert detail["gate"] == "sample_qc"
    (concern,) = detail["cnipt_concerns"]
    assert concern.startswith(f"Sample {run['sample']} (cNIPT maternal plasma): the result rests on provisional bounds")
    # The cNIPT Sample QC runs no check (no genotypes; the fetal sex is the analysis's own
    # result): only the provisional bounds hold the sign-out back.
    assert (detail["failed_checks"], detail["unverifiable_checks"], detail["warning_checks"]) == ([], [], []), detail


def test_the_sign_out_lists_the_targets_nobody_assessed(run) -> None:
    def listed(findings: list[dict]) -> dict[str, str]:
        assert {finding["kind"] for finding in findings} == {"cnipt_target"}
        assert {tuple(finding["reasons"]) for finding in findings} == {("no_review",)}
        return {finding["key"]: finding["samples"][0]["status"] for finding in findings}

    refused = run["signout_unassessed"]
    assert refused["status"] == 409, refused
    detail = refused["json"]["detail"]
    assert detail["gate"] == "unreviewed_findings"
    # The high risk, and each chromosome this synthetic output gives no segment of; never a low risk.
    before = listed(detail["unreviewed_findings"])
    assert before["21"] == "high_risk" and before["2"] == "no_result"
    assert set(before) == {str(chrom) for chrom in range(2, 23)}
    # The high risk assessed, the others are signed out over with a reason, and the record says so.
    assert run["assessed"]["status"] == 200, run["assessed"]
    after = listed(run["signout"]["json"]["snapshot"]["unreviewed_findings"])
    assert set(before) - set(after) == {"21"}


def test_the_signed_record_holds_the_cnipt_result_as_the_page_served_it(run) -> None:
    assert run["signout"]["status"] == 200, run["signout"]
    snapshot = run["signout"]["json"]["snapshot"]
    # A conventional NIPT's signer is not asked what the analysis concludes (REQ-TRACE-031).
    assert snapshot["outcome"] is None
    assert snapshot["acknowledged_qc"] is True
    assert (snapshot["sample_qc"]["application"], snapshot["sample_qc"]["overall_status"]) == ("cnipt", "skip")
    (frozen,) = snapshot["cnipt"]["samples"]
    inputs = frozen.pop("inputs")
    # The page's own object, with the analyst's assessment beside the automatic result.
    (served,) = run["assessed"]["json"]["samples"]
    assert frozen == served
    (gain,) = [target for target in frozen["targets"] if target["target"] == "21"]
    assert (gain["verdict"], gain["assessment"]["assessment"], gain["assessment"]["current"]) == (
        "high_risk",
        "agreed",
        True,
    )
    assert (len(inputs["qc_digest"]), inputs["segments"], len(inputs["segments_digest"])) == (64, 3, 64)
    assert [entry["file"] for entry in inputs["segment_files"]] == [f"{run['sample']}_segments.bed.gz"]
    assert "cnipt" not in [gap["section"] for gap in run["signout"]["json"].get("not_captured") or []]
    # Nothing changed since: the family's data still matches the signed version.
    assert run["signout_check"]["status"] == 200, run["signout_check"]
    assert (run["signout_check"]["json"]["matches"], run["signout_check"]["json"]["changed_sections"]) == (True, [])

