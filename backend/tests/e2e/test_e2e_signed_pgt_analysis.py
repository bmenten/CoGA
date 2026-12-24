"""A PGT family's signed record holds the embryo calls the family page shows.

The owner decided on 2026-10-14 that the signed record freezes the PGT analysis with its
per-embryo results. Over a synthetic PGT family imported from a package (an affected father,
the mother, their affected child as the index and two embryos, a phased GLIMPSE2 family VCF on
chr1, the inheritance model AD and an ROI on chr1), through the API, this:

* reads the embryo calls the family page shows (``GET /families/{id}/pgt-analysis``): the
  disease haplotype the affected father and index share, the embryo that carries it at risk,
  the other unaffected, each with the homologs it carries at the ROI and the phasing QC the
  ROI marker review counts over the window the call reads (the ROI and 1 Mb on each side), and
  the haplotype file the calls were read from;
* reads what the haplotype tracks show: each relative's state in the same answer, and blocks of the version
  the analysis read;
* reads each embryo's QC verdict against the thresholds (``pgt_embryo_qc``): twenty informative
  sites, and three markers on the father's side left of the ROI and four right of it, below the
  provisional thresholds, so a warning beside a call that stands; and the thresholds in force
  with the analysis's rules;
* reads each embryo's gains and losses of more than 10 Mb beside its calls (REQ-PGT-015), from the
  calls CoGA made of its imported QDNAseq segments, with the bounds they were made with: the
  trisomy 21 of one embryo, its lost X and its one shorter loss, and an embryo in which nothing was
  called, whose file holds no chromosome 22;
* reads that the Sample QC's sex check of the first embryo warns of its lost X (REQ-QC-001), and the
  record signs that warning;
* concludes on the embryo at risk (REQ-PGT-017): refused as unaffected, whatever the note, and to a user
  outside the family's projects; then as called with its trisomy named. The conclusion stands beside the
  calls, is frozen with them, and still stands after the package is imported again. The other embryo is
  listed at sign-out as one without a conclusion;
* is refused a sign-out until the signer confirmed the family's indication, listed with its
  region, model and members' statuses (``signout_indications``);
* signs the family out and reads the record back: it holds those calls as served and the
  confirmation, verifies, and still matches right after it was signed, with nothing named as
  not captured;
* shows and signs the pipeline's own reading of the father's haplotypes beside the calls, and
  drops it when the haplotypes are imported again from a package without it;
* shows and signs the pipeline's own KING kinship of a pair beside the Sample QC's (REQ-QC-009),
  and drops it when the package is imported again without the table;
* answers a user outside the family's projects with the 404 of an unknown family.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``e2e`` job sets it.
"""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest
import yaml

from backend.tests._kept_manifest import kept_manifest
from backend.tests.e2e._harness import capture, ensure_postgres_schema, write_file
from backend.tests.e2e._pgt_package import SIGN_OUT_BODY, as_signed, write_pgt_package

pytestmark = pytest.mark.integration


async def _outsider_client(transport, run: str):
    """A user who may open no project: the family is outside their projects."""
    from httpx import AsyncClient
    from sqlalchemy import text

    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.dependencies import get_password_hash

    email = f"pgt-record-viewer-{run}@example.org"
    # Made at run time: the repository holds no password-shaped literal.
    password = uuid4().hex
    async with get_postgres_sessionmaker()() as session:
        await session.execute(
            text(
                """
                INSERT INTO users (username, hashed_password, role, email, metadata, created_at)
                VALUES (:username, :hashed_password, 'viewer', :email, '{}'::jsonb, now())
                """
            ),
            {"username": f"pgt-record-viewer-{run}", "hashed_password": get_password_hash(password), "email": email},
        )
        await session.commit()
    client = AsyncClient(transport=transport, base_url="http://e2e")
    login = await client.post("/api/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    client.headers["Authorization"] = f"Bearer {login.json()['access_token']}"
    return client


async def _conclude(ac, analysis: dict, family: str, sample: str, result: str):
    """Save a conclusion of the embryo as ``analysis`` shows it: this result, and its trisomy."""
    [choices] = [one for one in analysis["conclusion_choices"] if one["sample"] == sample]
    return await ac.put(
        f"{family}/pgt-analysis/conclusion",
        json={
            "sample": sample,
            "conclusion": {
                "results": [{"position": at["position"], "result": result} for at in choices["indications"]],
                "chromosomes": "abnormal",
                "note": "Trisomy 21.",
            },
            "reading": choices["reading"],
            "expected_updated_at": None,
        },
    )


async def _collect(root: Path, family_id: str) -> dict:
    from httpx import ASGITransport, AsyncClient

    from backend.app.core.clickhouse import init_clickhouse_schema
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.main import app
    from backend.app.services import family_package_import as package_import
    from backend.app.services.clickhouse_variant_storage import ensure_clickhouse_variant_tables
    from backend.tests.e2e import _harness

    await ensure_postgres_schema()
    await init_clickhouse_schema()
    await ensure_clickhouse_variant_tables(_harness.ASSEMBLY)
    sessionmaker = get_postgres_sessionmaker()
    async with sessionmaker() as session:
        admin, project_id, _assembly_id = await _harness.ensure_e2e_project(session)

    async def run_import(manifest_text: str, conflict_mode: str):
        async with sessionmaker() as session:
            return await package_import.execute_family_package_import(
                session, folder_path=str(root), project_id=project_id, dry_run=False, user=admin,
                conflict_mode=conflict_mode, manifest_text=manifest_text,
            )

    result = await run_import(kept_manifest(root), "cancel")
    out: dict = {
        "completed": result.completed,
        "error": result.error,
        "statuses": {dataset.dataset_type: dataset.status for dataset in result.datasets},
        "responses": {},
    }
    r = out["responses"]
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://e2e") as ac:
        ac.headers["Authorization"] = f"Bearer {await _harness.login_admin_token(ac)}"
        family = f"/api/families/{family_id}"
        r["family"] = capture(await ac.get(family))
        before = capture(await ac.get(f"{family}/pgt-analysis"))
        at_risk = f"E_RISK_{family_id}"
        r["cleared"] = capture(await _conclude(ac, before["json"], family, at_risk, "unaffected_non_carrier"))
        r["concluded"] = capture(await _conclude(ac, before["json"], family, at_risk, "affected_or_at_risk"))
        r["analysis"] = capture(await ac.get(f"{family}/pgt-analysis"))
        r["haplotypes"] = capture(await ac.get(f"{family}/haplotypes", params={"chr": "1"}))
        r["qc"] = capture(await ac.get(f"{family}/qc/sample-integrity"))
        r["preview"] = capture(await ac.get(f"{family}/report/sign-out-preview"))
        submitted = await ac.post(f"{family}/report/submission", json={})
        assert submitted.status_code == 204, submitted.text
        r["queue"] = capture(await ac.get("/api/sign-out-queue"))
        r["submitted"] = capture(await ac.get(f"{family}/report/sign-outs"))
        r["unconfirmed"] = capture(await ac.post(f"{family}/report/sign-out", json={}))
        r["signout"] = capture(await _harness.sign_out(ac, f"{family}/report/sign-out", SIGN_OUT_BODY))
        version = (r["signout"]["json"] or {}).get("version")
        r["detail"] = capture(await ac.get(f"{family}/report/sign-outs/{version}"))
        r["signed"] = capture(await ac.get(f"{family}/report/sign-outs"))
        r["check"] = capture(await ac.get(f"{family}/report/sign-out-check"))
        r["analysis_after"] = capture(await ac.get(f"{family}/pgt-analysis"))
        r["chain"] = capture(
            await ac.get("/api/admin/integrity/verify", params={"table": "report_signouts", "family_id": family_id})
        )

        outsider = await _outsider_client(transport, uuid4().hex[:10])
        try:
            r["outsider"] = capture(await outsider.get(f"{family}/pgt-analysis"))
            r["outsider_conclusion"] = capture(
                await _conclude(outsider, before["json"], family, at_risk, "affected_or_at_risk")
            )
            r["outsider_unknown"] = capture(await outsider.get(f"/api/families/NO_SUCH_{family_id}/pgt-analysis"))
        finally:
            await outsider.aclose()

        manifest = yaml.safe_load(kept_manifest(root))
        for role in ("haplotype_origin", "haplotype_conclusion"):
            del manifest["datasets"]["haplotypes"][role]
        del manifest["datasets"]["qc"]
        again = await run_import(yaml.safe_dump(manifest), "overwrite")
        out["imported_again"] = (again.completed, again.error)
        r["analysis_without_reading"] = capture(await ac.get(f"{family}/pgt-analysis"))
        r["qc_without_kinship"] = capture(await ac.get(f"{family}/qc/sample-integrity"))
    return out


def _add_kinship_table(root: Path, names: dict[str, str]) -> None:
    """The package's KING table, of the index and the father alone."""
    index, father = names["INDEX"], names["FATHER"]
    write_file(
        root,
        "king/family.kin0",
        "FID1\tID1\tFID2\tID2\tN_SNP\tHetHet\tIBS0\tKinship\n"
        f"{index}\t{index}\t{father}\t{father}\t5000\t0.0170\t0.0002\t0.2400\n",
    )
    with (root / "manifest.yaml").open("a", encoding="utf-8") as manifest:
        manifest.write("  qc:\n    kinship: king/family.kin0\n")


def _add_copy_number(root: Path, names: dict[str, str]) -> None:
    """QDNAseq's bins and segments of the two embryos, eight bins of 5 Mb per chromosome: E_RISK has
    one X and no Y, a trisomy 21 and a loss of 5 Mb on chr13, E_CLEAR is a male whose files hold no chr22."""
    chromosomes = [*map(str, range(1, 23)), "X", "Y"]
    ratios = {
        "E_RISK": {**dict.fromkeys(chromosomes, 0.0), "21": 0.58, "X": -1.0, "Y": -6.0},
        "E_CLEAR": {**dict.fromkeys(chromosomes, 0.0), "X": -1.0, "Y": -1.0},
    }
    del ratios["E_CLEAR"]["22"]
    entries = ["  qdnaseq:\n    per_sample:\n"]
    for embryo, by_chromosome in ratios.items():
        rows = ["chr,start,end,copynumber,segmented"]
        for chrom, ratio in by_chromosome.items():
            for number in range(8):
                read = -1.0 if (embryo, chrom, number) == ("E_RISK", "13", 0) else ratio
                rows.append(f"{chrom},{number * 5_000_000 + 1},{(number + 1) * 5_000_000},{read},{read}")
        for role in ("bins", "segments"):
            write_file(root, f"qdnaseq/{names[embryo]}_{role}.csv", "\n".join(rows) + "\n")
        entries.append(
            f"      {names[embryo]}: {{bins: qdnaseq/{names[embryo]}_bins.csv,"
            f" segments: qdnaseq/{names[embryo]}_segments.csv}}\n"
        )
    with (root / "manifest.yaml").open("a", encoding="utf-8") as manifest:
        manifest.write("".join(entries))


@pytest.fixture(scope="module")
def pgt(tmp_path_factory, request) -> dict:
    from backend.app.core.config import settings
    from backend.tests.e2e import _harness

    base = tmp_path_factory.mktemp("e2e_pgt_record")
    family_id = f"FAM_PGT_{uuid4().hex[:8]}"
    names = write_pgt_package(base / family_id, family_id)
    _add_kinship_table(base / family_id, names)
    _add_copy_number(base / family_id, names)
    mp = pytest.MonkeyPatch()
    mp.setattr(settings, "family_import_roots", [str(base)])
    request.addfinalizer(mp.undo)
    out = _harness.run_async(lambda: _collect(base / family_id, family_id))
    out["family_id"] = family_id
    out["names"] = names
    assert out["completed"] is True, out
    assert out["statuses"].get("haplotypes") == out["statuses"].get("qdnaseq") == "imported", out
    return out


def _ok(pgt: dict, key: str) -> dict:
    resp = pgt["responses"][key]
    assert resp["status"] == 200, (key, resp["status"], resp["text"][:2000])
    return resp["json"]


def _at(analysis: dict) -> dict:
    """The analysis at the family's one indication."""
    [indication] = analysis["indications"]
    return indication


def _embryos(analysis: dict) -> dict[str, dict]:
    return {embryo["sample"]: embryo for embryo in _at(analysis)["embryos"]}


def test_the_family_page_reads_each_embryo_call_from_the_stored_blocks(pgt) -> None:
    names = pgt["names"]
    family = _ok(pgt, "family")
    [indication] = family["indications"]
    assert (indication["roi"]["chr"], indication["roi"]["start"], indication["roi"]["end"]) == ("1", 1_004_500, 1_010_500)
    assert indication["inheritance_model"] == "AD"
    analysis = _ok(pgt, "analysis")
    at = _at(analysis)

    assert (at["position"], at["label"]) == (1, indication["label"])
    assert at["region_of_interest"]["chrom"] == "1"
    assert at["inheritance_model"] == "AD"
    # The affected father and the affected index share the father's homolog: the disease haplotype.
    assert at["disease_haplotype_resolved"] is True
    [disease] = at["disease_haplotypes"]
    assert (disease["origin"], disease["kind"]) == ("paternal", "dominant")
    read_from = {one["sample"]: (one["status"], disease["homolog"] in one["homologs"]) for one in disease["read_from"]}
    assert read_from == {names["FATHER"]: ("affected", True), names["INDEX"]: ("affected", True)}
    assert at["contradictions"] == [] and all(embryo["one_side"] is None for embryo in at["embryos"])

    embryos = _embryos(analysis)
    assert set(embryos) == {names["E_RISK"], names["E_CLEAR"]}
    risk, clear = embryos[names["E_RISK"]], embryos[names["E_CLEAR"]]
    assert risk["call"] == "affected_or_at_risk" and clear["call"] == "unaffected_non_carrier"
    # With one indication, each embryo's combined call is its call there.
    assert {combined["sample"]: (combined["call"], combined["indications"]) for combined in analysis["combined"]} == {
        names["E_RISK"]: ("affected_or_at_risk", [1]),
        names["E_CLEAR"]: ("unaffected_non_carrier", [1]),
    }
    # What each call rests on: the disease homolog seen at the ROI in one, the other homolog
    # of the father across the ROI in the other.
    assert {(homolog["origin"], homolog["homolog"]) for homolog in risk["inherited"]} >= {("paternal", disease["homolog"])}
    clear_paternal = [homolog for homolog in clear["inherited"] if homolog["origin"] == "paternal"]
    assert clear_paternal and all(homolog["homolog"] != disease["homolog"] for homolog in clear_paternal)
    assert risk["roi_not_covered"] is False and clear["roi_not_covered"] is False
    # The phasing QC over the window the call reads, the ROI and 1 Mb on each side: all twenty
    # sites, none a Mendelian error; half read the homolog from the father, half from the mother.
    # Left of the ROI (1,000,000 to 1,004,000) three read the father's and two the mother's,
    # right of it (1,011,000 to 1,019,000) four the father's and five the mother's; the six in
    # the ROI are on neither flank.
    for embryo in (risk, clear):
        assert embryo["qc"]["informative_sites"] == 20 and embryo["qc"]["mendel_errors"] == 0, embryo
        assert (embryo["qc"]["paternal_markers"], embryo["qc"]["maternal_markers"]) == (10, 10), embryo
        assert (
            embryo["qc"]["paternal_markers_left"],
            embryo["qc"]["paternal_markers_right"],
            embryo["qc"]["maternal_markers_left"],
            embryo["qc"]["maternal_markers_right"],
        ) == (3, 4, 2, 5), embryo
    # The inputs: the haplotype file each member's blocks were built from, and a digest.
    sources = {source["sample"]: source for source in analysis["inputs"]["haplotype_sources"]}
    assert set(sources) == set(names.values())
    assert all(source["filename"] == "family.glimpse2.vcf" and source["source"] == "glimpse2" for source in sources.values())
    assert at["blocks_read"] > 0 and len(at["blocks_digest"]) == 64


def test_the_haplotype_tracks_have_each_relatives_state_and_the_blocks_the_analysis_read(pgt) -> None:
    names, analysis = pgt["names"], _ok(pgt, "analysis")
    # An embryo's state is its call; the mother has no homolog of the father's.
    assert {member["sample"]: member["risk_state"] for member in _at(analysis)["members"]} == {
        names["FATHER"]: "affected_or_at_risk",
        names["INDEX"]: "affected_or_at_risk",
        names["MOTHER"]: "uninformative",
        names["E_RISK"]: None,
        names["E_CLEAR"]: None,
    }
    assert analysis["blocks_version"] and _ok(pgt, "haplotypes")["blocks_version"] == analysis["blocks_version"]


def test_the_signed_record_holds_the_calls_the_family_page_shows(pgt) -> None:
    detail = _ok(pgt, "detail")
    assert detail["verified"] is True
    assert detail["snapshot"]["pgt_analysis"] == as_signed(_ok(pgt, "analysis"))
    # The record read back is the one the family page still shows, and the check agrees.
    assert _ok(pgt, "analysis_after") == _ok(pgt, "analysis")
    assert [gap for gap in detail["not_captured"] if gap["section"].startswith("pgt_analysis")] == []
    assert _ok(pgt, "chain")["verified"] is True
    check = _ok(pgt, "check")
    assert check["matches"] is True and check["changed_sections"] == [], check
    assert (check["changed_indications"], check["changed_copy_number"], check["changed_conclusions"]) == ([], False, False)


def test_each_embryos_large_gains_and_losses_stand_beside_its_calls_and_in_the_record(pgt) -> None:
    names, analysis = pgt["names"], _ok(pgt, "analysis")
    copy_number = analysis["copy_number"]
    assert copy_number["longer_than"] == 10_000_000
    assert [embryo["sample"] for embryo in copy_number["embryos"]] == [
        combined["sample"] for combined in analysis["combined"]
    ]
    read = {embryo["sample"]: embryo for embryo in copy_number["embryos"]}
    provisional = dict.fromkeys(
        ("segment_calls.gain_log2", "segment_calls.loss_log2", "segment_calls.min_length_kb"), "provisional"
    )
    caller = {
        "source": "qdnaseq",
        "gain_log2": 0.35,
        "loss_log2": -0.35,
        "min_length_kb": 10.0,
        "bound_profiles": provisional,
        "gain_mosaic_percent": 55,
        "loss_mosaic_percent": 43,
    }
    # The bounds the import made the calls with, kept with the segments: also of the embryo in which
    # nothing was called, whose missing chromosome is named.
    assert read[names["E_RISK"]]["callers"] == [{**caller, "karyotype": "XX", "unread_chromosomes": []}]
    assert read[names["E_CLEAR"]]["callers"] == [{**caller, "karyotype": "XY", "unread_chromosomes": ["22"]}]
    # The assembly of these tests has no named bands, so the change has no ISCN code.
    assert (read[names["E_RISK"]]["changes"], read[names["E_RISK"]]["shorter_calls"]) == (
        [
            {
                "chr": "21",
                "change": "gain",
                "calls": [
                    {
                        "source": "qdnaseq",
                        "start": 1,
                        "end": 40_000_000,
                        "log2_ratio": 0.58,
                        "expected_log2": 0.0,
                        "iscn": None,
                    }
                ],
            },
            {
                "chr": "X",
                "change": "loss",
                "calls": [
                    {
                        "source": "qdnaseq",
                        "start": 1,
                        "end": 40_000_000,
                        "log2_ratio": -1.0,
                        "expected_log2": 0.0,
                        "iscn": None,
                    }
                ],
            },
        ],
        1,
    )
    assert (read[names["E_CLEAR"]]["changes"], read[names["E_CLEAR"]]["shorter_calls"]) == ([], 0)
    # The trisomy changes no call, and the record froze what the page showed.
    assert _ok(pgt, "detail")["snapshot"]["pgt_analysis"]["copy_number"] == copy_number


def test_the_sex_check_warns_of_the_embryos_lost_x_and_the_record_signs_it(pgt) -> None:
    lost_x = "Its copy-number calls hold a loss of 40.0 Mb on chrX; judge its sex chromosomes on its tracks."
    for report in (_ok(pgt, "qc"), _ok(pgt, "detail")["snapshot"]["sample_qc"]):
        checks = {check["sample_id"]: check for check in report["sex_checks"]}
        warned = {sample for sample, check in checks.items() if lost_x in check["message"]}
        assert warned == {pgt["names"]["E_RISK"]}
        assert checks[pgt["names"]["E_RISK"]]["status"] == "warn"


def test_the_analysts_conclusion_stands_beside_the_calls_and_in_the_record(pgt) -> None:
    names, analysis = pgt["names"], _ok(pgt, "analysis")
    cleared = pgt["responses"]["cleared"]
    assert cleared["status"] == 422, cleared["text"][:2000]
    assert pgt["responses"]["outsider_conclusion"]["status"] == 404

    # The answer to a save is the analysis with it.
    assert _ok(pgt, "concluded") == analysis
    conclusions = {embryo["sample"]: embryo["conclusion"] for embryo in analysis["combined"]}
    concluded = conclusions.pop(names["E_RISK"])
    assert conclusions == {names["E_CLEAR"]: None}
    at = _at(analysis)
    assert concluded["results"] == [
        {
            "position": 1,
            "label": at["label"],
            "call": "affected_or_at_risk",
            "one_side": None,
            "result": "affected_or_at_risk",
        }
    ]
    assert (concluded["chromosomes"], concluded["note"], concluded["current"]) == ("abnormal", "Trisomy 21.", True)

    # The record froze it (test_the_signed_record_holds_the_calls_the_family_page_shows), and the signer
    # acknowledged the embryo nobody concluded on, CoGA's call beside it.
    snapshot = _ok(pgt, "detail")["snapshot"]
    [open_embryo] = [one for one in snapshot["unreviewed_findings"] if one["kind"] == "pgt_embryo"]
    assert (open_embryo["key"], open_embryo["reasons"], open_embryo["status"], open_embryo["conclusion"]) == (
        names["E_CLEAR"],
        ["no_conclusion"],
        "unaffected_non_carrier",
        None,
    )
    assert snapshot["acknowledged_unreviewed_findings"] is True

    # The same package imported again gives the embryo the same results: its conclusion stands.
    assert pgt["imported_again"] == (True, None)
    again = {embryo["sample"]: embryo["conclusion"] for embryo in _ok(pgt, "analysis_without_reading")["combined"]}
    assert again[names["E_RISK"]] == concluded


def test_the_pipelines_own_reading_stands_beside_the_calls_until_the_haplotypes_are_replaced(pgt) -> None:
    father = pgt["names"]["FATHER"]
    reading = {
        "parent": father,
        "haplotypes": [
            {"haplotype": "H1", "affected": 0, "normal": 10},
            {"haplotype": "H2", "affected": 10, "normal": 0},
        ],
        "conclusion": f"{father}: H1 is normal haplotype and H2 is affected haplotype.",
    }
    analysis = _ok(pgt, "analysis")
    assert analysis["pipeline_reading"] == reading
    assert _ok(pgt, "detail")["snapshot"]["pgt_analysis"]["pipeline_reading"] == reading

    # A package without the files says nothing of the blocks it brings: the reading of the
    # blocks it replaced is gone, and the calls, which never read it, stand.
    assert pgt["imported_again"] == (True, None)
    without = _ok(pgt, "analysis_without_reading")
    assert without["pipeline_reading"] is None
    assert without["combined"] == analysis["combined"]


def test_the_pipelines_kinship_stands_beside_the_sample_qcs_until_an_import_without_it(pgt) -> None:
    pair = {pgt["names"]["INDEX"], pgt["names"]["FATHER"]}

    def beside(report: dict) -> list[tuple[set[str], dict]]:
        return [
            ({check["sample_a"], check["sample_b"]}, check["pipeline_kinship"])
            for check in report["relatedness_checks"]
            if check["pipeline_kinship"]
        ]

    # Twenty sites are too few for a reading of CoGA's own, so there is no degree to differ from.
    king = {"kinship": 0.24, "ibs0_rate": 0.0002, "sites": 5000, "degree": "first-degree", "note": None}
    assert beside(_ok(pgt, "qc")) == [(pair, king)]
    assert beside(_ok(pgt, "detail")["snapshot"]["sample_qc"]) == [(pair, king)]
    assert beside(_ok(pgt, "qc_without_kinship")) == []


def test_the_sign_out_waits_for_the_signer_to_confirm_the_indication_and_the_record_says_so(pgt) -> None:
    unconfirmed = pgt["responses"]["unconfirmed"]
    assert unconfirmed["status"] == 409, unconfirmed["text"][:2000]
    refusal = unconfirmed["json"]["detail"]
    assert refusal["gate"] == "pgt_indications_confirmation"
    [listed] = refusal["indications"]
    at = _at(_ok(pgt, "analysis"))
    # The calls rest on the affected father and index alone, so no carrier test is asked for.
    assert at["carrier_tests_of"] == []
    confirmed = (
        "position", "label", "region_of_interest", "inheritance_model", "clear_donor", "causal_variants",
        "causal_variants_outside", "carrier_tests_of",
    )
    # The members with their statuses, not the state the analysis read of them.
    members = [{key: value for key, value in member.items() if key != "risk_state"} for member in at["members"]]
    assert listed == {**{key: at[key] for key in confirmed}, "members": members}
    # What the analyst concluded, as the record will hold it; the embryo without a conclusion is not among them.
    concluded = [
        {"sample": embryo["sample"], "conclusion": embryo["conclusion"]}
        for embryo in _ok(pgt, "analysis")["combined"]
        if embryo["conclusion"]
    ]
    assert [one["sample"] for one in concluded] == [pgt["names"]["E_RISK"]]
    assert refusal["conclusions"] == concluded
    assert len(refusal["concerns_fingerprint"]) == 64 and refusal["concerns_changed"] is False
    signed = _ok(pgt, "detail")["snapshot"]
    # The indications are confirmed; what the analysis concludes is not asked of a PGT (REQ-TRACE-031).
    assert (signed["indications_confirmed"], signed["outcome"]) == (True, None)


def test_each_embryo_call_carries_its_qc_verdict_and_the_record_freezes_it(pgt) -> None:
    # The owner's decision of 2026-10-20: a call whose phasing QC at the ROI falls below a
    # threshold gets a warning beside it, and stands.
    analysis = _ok(pgt, "analysis")
    assert analysis["rules"]["qc_thresholds"] == {
        "min_informative_sites": 50,
        "max_mendel_rate": 0.02,
        "min_markers_per_flank": 6,
        "max_marker_discordance": 0.1,
        "min_discordance_markers": 20,
    }
    embryos = _embryos(analysis)
    names = pgt["names"]
    assert (embryos[names["E_RISK"]]["call"], embryos[names["E_CLEAR"]]["call"]) == (
        "affected_or_at_risk",
        "unaffected_non_carrier",
    )
    for embryo in embryos.values():
        # Twenty sites in the window, none a Mendelian error, three read on the father's side
        # left of the ROI and four right of it: the dominant haplotype is his, so his side
        # alone is checked, on each flank.
        assert embryo["qc_verdict"] == {
            "status": "warning",
            "sides": ["paternal"],
            "findings": [
                {"measure": "informative_sites", "value": 20, "threshold": 50, "flank": None},
                {"measure": "paternal_markers", "value": 3, "threshold": 6, "flank": "left"},
                {"measure": "paternal_markers", "value": 4, "threshold": 6, "flank": "right"},
            ],
        }, embryo
        # Seven markers on the father's side, under the 20 the mixed-homolog and block gates judge.
        assert (embryo["mixed_homologs"], embryo["qc"]["paternal_discordance"]) == ([], 0.0), embryo
        assert (embryo["markers_off_block"], embryo["sides_without_markers"]) == ([], []), embryo
    # The signed record freezes the verdicts and the thresholds with the embryos' results.
    held = _ok(pgt, "detail")["snapshot"]["pgt_analysis"]
    assert [embryo["qc_verdict"] for embryo in _at(held)["embryos"]] == [
        embryo["qc_verdict"] for embryo in _at(analysis)["embryos"]
    ]
    assert held["rules"]["qc_thresholds"] == analysis["rules"]["qc_thresholds"]
    gates = ("mixed_homologs", "markers_off_block", "sides_without_markers")
    assert [[embryo[gate] for gate in gates] for embryo in _at(held)["embryos"]] == [
        [embryo[gate] for gate in gates] for embryo in _at(analysis)["embryos"]
    ]


def test_a_user_outside_the_familys_projects_gets_the_404_of_an_unknown_family(pgt) -> None:
    hidden, unknown = pgt["responses"]["outsider"], pgt["responses"]["outsider_unknown"]
    assert hidden["status"] == unknown["status"] == 404, (hidden, unknown)


def test_a_submission_waits_until_the_sign_out_with_the_gates_it_would_refuse_for(pgt) -> None:
    preview = _ok(pgt, "preview")
    [submission] = _ok(pgt, "submitted")["submissions"]
    [queued] = [item for item in _ok(pgt, "queue")["items"] if item["family_id"] == pgt["family_id"]]
    assert queued == {**submission, "family_id": pgt["family_id"]}
    assert (submission["analysis_type"], submission["concerns"]) == (preview["analysis_type"], preview["concerns"])
    assert submission["changed_at"] is None and submission["returned_at"] is None
    # The gates the signer acknowledges are the preview's, no more and no fewer.
    snapshot = _ok(pgt, "detail")["snapshot"]
    acknowledged = {
        "evidence_drift": snapshot["acknowledged_drift"],
        "sample_qc": snapshot["acknowledged_qc"],
        "unreviewed_findings": snapshot["acknowledged_unreviewed_findings"],
    }
    assert {gate for gate, given in acknowledged.items() if given} == {concern["gate"] for concern in preview["concerns"]}
    assert _ok(pgt, "signed")["submissions"] == []
