"""A small variant ClinVar calls pathogenic that nobody reviewed, at the sign-out (E2E, REQ-TRACE-016).

A family of its own each run, a patient and the unaffected mother, with a small-variant VCF of three genes and
ClinVar releases of the test's own. Over the API, on Postgres and ClickHouse:

* without a ClinVar release the sign-out is refused: the check could not be made, which is never read as
  "none found";
* with one, the refusal and the hand-over's preview name each pathogenic variant the patient carries, in
  every gene as no search is marked, and the message gives the release, the stars and what was left out;
* with a search of one gene marked, that gene's variant alone is named and the other counted;
* acknowledged with a reason, the signed record holds the check and the finding, and the hand-over's
  submission what it named. The sign-out check matches, also after a newer release that says the same of the
  same variants with more stars, and names the section once a release calls another of the gene pathogenic;
* the variants the finding's link opens are the gene's, and one click (the Excluded tag) finishes the review.

Synthetic data only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``e2e`` job sets it.
"""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import uuid4

import pytest

from backend.tests.e2e._clinvar_release import clinvar_release
from backend.tests.e2e._harness import DRIFT_AND_QC_ACKNOWLEDGED, capture, ensure_postgres_schema
from backend.tests.e2e._vep_family import deepvariant_vep_header, single_sample_vcf, upload_family

pytestmark = pytest.mark.integration

_HEADER = deepvariant_vep_header("Allele|Consequence|IMPACT|SYMBOL|Gene|Feature_type|Feature|CANONICAL|gnomADe_AF")
_MARKED, _OTHER, _LATER = "21-14000101-C-T", "21-14000201-C-T", "21-14000301-C-T"
_GENES = {_MARKED: "SYNK1", _OTHER: "SYNK2", _LATER: "SYNK1"}
_FIRST, _SAME, _MORE = date(2026, 12, 7), date(2026, 12, 14), date(2026, 12, 21)
_TWO_STARS = "criteria provided, multiple submitters, no conflicts"
_REASON = "Discussed with the lab director."
_ACKNOWLEDGED = {
    **DRIFT_AND_QC_ACKNOWLEDGED,
    "acknowledge_unreviewed_findings": True,
    "unreviewed_findings_acknowledgement_reason": _REASON,
}


def _vcf(sample: str) -> bytes:
    infos = {
        variant: "CSQ="
        + "|".join(["T", "missense_variant", "MODERATE", gene, f"ENSG_{gene}", "Transcript", f"ENST_{gene}", "YES", ""])
        for variant, gene in _GENES.items()
    }
    return single_sample_vcf(_HEADER, sample, infos, "0/1:40:30:15,15")


async def _exercise(run: str) -> dict[str, Any]:
    from httpx import ASGITransport, AsyncClient

    from backend.app.core.clickhouse import init_clickhouse_schema
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.main import app
    from backend.app.services.clickhouse_variant_storage import ensure_clickhouse_variant_tables
    from backend.app.services.signout_check import forget_kept_checks
    from backend.tests.e2e import _harness

    await ensure_postgres_schema()
    await init_clickhouse_schema()
    await ensure_clickhouse_variant_tables(_harness.ASSEMBLY)
    async with get_postgres_sessionmaker()() as session:
        _admin, project_id, _assembly_id = await _harness.ensure_e2e_project(session)

    family_id, patient, mother = f"KNOWN_{run}", f"PROBAND_{run}", f"MOTHER_{run}"
    family, r = f"/api/families/{family_id}", {}
    out: dict[str, Any] = {"responses": r, "patient": patient}

    async with AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://e2e") as ac:
        ac.headers["Authorization"] = f"Bearer {await _harness.login_admin_token(ac)}"

        async def sign_out(body: dict[str, Any]) -> dict[str, Any]:
            return capture(await _harness.sign_out(ac, f"{family}/report/sign-out", body))

        async def preview() -> dict[str, Any]:
            return capture(await ac.get(f"{family}/report/sign-out-preview"))

        async def check() -> dict[str, Any]:
            # The release of the test is not in the table by which a worker keeps its last check.
            forget_kept_checks()
            return capture(await ac.get(f"{family}/report/sign-out-check"))

        out["setup"] = await upload_family(
            ac,
            project_id,
            family_id,
            f"{family_id}\t{patient}\t0\t{mother}\t2\t2\n{family_id}\t{mother}\t0\t0\t2\t1\n",
            _vcf(patient),
        )
        r["no_release"] = await sign_out(DRIFT_AND_QC_ACKNOWLEDGED)

        first = {_MARKED: "Pathogenic", _OTHER: "Pathogenic"}
        async with clinvar_release(_harness.ASSEMBLY, _FIRST, first, review_status=_TWO_STARS):
            r["no_mark"] = await sign_out(DRIFT_AND_QC_ACKNOWLEDGED)
            r["preview"] = await preview()
            r["mark"] = capture(
                await ac.post(
                    f"{family}/small-variants/marked-searches", params={"gene": "SYNK1"}, json={"name": "The question"}
                )
            )
            r["marked"] = await sign_out(DRIFT_AND_QC_ACKNOWLEDGED)
            r["submitted"] = capture(await ac.post(f"{family}/report/submission", json={}))
            r["queue"] = capture(await ac.get("/api/sign-out-queue"))
            r["linked"] = capture(await ac.get(f"{family}/small-variants", params={"gene": "SYNK1"}))
            r["signout"] = await sign_out(_ACKNOWLEDGED)
            r["check"] = await check()
        async with clinvar_release(_harness.ASSEMBLY, _SAME, first, review_status="reviewed by expert panel"):
            r["check_same"] = await check()
        async with clinvar_release(
            _harness.ASSEMBLY, _MORE, {**first, _LATER: "Likely_pathogenic"}, review_status=_TWO_STARS
        ):
            r["check_more"] = await check()
            for name, variant in (("review", _MARKED), ("review_later", _LATER)):
                r[name] = capture(await ac.put(f"{family}/small-variants/{variant}/review", json={"tags": ["excluded"]}))
            r["preview_reviewed"] = await preview()

        r["family_deleted"] = capture(
            await ac.request("DELETE", f"/api/admin/families/{family_id}?confirm=true", json={"reason": "e2e"})
        )
    return out


@pytest.fixture(scope="module")
def run() -> dict[str, Any]:
    from backend.tests.e2e import _harness

    return _harness.run_async(lambda: _exercise(uuid4().hex[:8].upper()))


def _json(run: dict[str, Any], step: str, status: int = 200) -> Any:
    answer = run["responses"][step]
    assert answer["status"] == status, (step, answer)
    return answer["json"]


def _refused(run: dict[str, Any], step: str) -> dict[str, Any]:
    detail = _json(run, step, 409)["detail"]
    assert detail["gate"] == "unreviewed_findings", detail
    return detail


def _found(detail: dict[str, Any]) -> list[tuple[str | None, list[str]]]:
    return [(finding["key"], finding["reasons"]) for finding in detail["unreviewed_findings"]]


def test_without_a_clinvar_release_the_check_is_said_to_be_missing(run: dict[str, Any]) -> None:
    detail = _refused(run, "no_release")
    assert _found(detail) == [(None, ["clinvar_not_checked"])]
    assert "1 check for ClinVar pathogenic variants that could not be made" in detail["message"]


def test_without_a_mark_the_variants_of_every_gene_are_named(run: dict[str, Any]) -> None:
    detail = _refused(run, "no_mark")
    assert _found(detail) == [(_MARKED, ["clinvar_pathogenic"]), (_OTHER, ["clinvar_pathogenic"])]
    assert detail["message"].endswith(
        "ClinVar 2026-12-07 was read from 2 stars, in every gene, as no search is marked. "
        "Not reviewed and not named: none."
    )
    [named] = detail["unreviewed_findings"][0]["known_pathogenic"]
    assert [(carrier["sample"], carrier["genotype"]) for carrier in named["carriers"]] == [(run["patient"], "0/1")]
    assert (named["gene"], named["clinvar"]) == ("SYNK1", {"classification": "Pathogenic", "stars": 2})
    # Whoever hands the analysis over sees the same findings.
    [concern] = [item for item in _json(run, "preview")["concerns"] if item["gate"] == "unreviewed_findings"]
    assert concern["findings"] == detail["unreviewed_findings"]
    assert concern["message"] == detail["message"]


def test_a_marked_search_leaves_the_other_genes_counted(run: dict[str, Any]) -> None:
    _json(run, "mark", 201)
    detail = _refused(run, "marked")
    assert _found(detail) == [(_MARKED, ["clinvar_pathogenic"])]
    assert detail["message"].endswith(
        "in the genes of the marked searches and on the mtDNA. Not reviewed and not named: 1 outside the marked searches."
    )
    # The finding's link lists every variant of its gene.
    assert {variant["id"] for variant in _json(run, "linked")["variants"]} == {_MARKED, _LATER}


def test_the_hand_over_keeps_what_it_named(run: dict[str, Any]) -> None:
    _json(run, "submitted", 204)
    [held] = [item for item in _json(run, "queue")["items"] if item["family_id"].startswith("KNOWN_")]
    [concern] = [item for item in held["concerns"] if item["gate"] == "unreviewed_findings"]
    assert [finding["key"] for finding in concern["findings"]] == [_MARKED]


def test_the_signed_record_holds_the_check_and_what_was_acknowledged(run: dict[str, Any]) -> None:
    snapshot = _json(run, "signout")["snapshot"]
    section = snapshot["known_pathogenic"]
    assert (section["status"], section["clinvar_release"], section["every_gene"]) == ("checked", "2026-12-07", None)
    assert section["left_out"] == {"fewer_stars": 0, "outside_searches": 1, "recessive_carriers": 0}
    assert [variant["variant_id"] for variant in section["variants"]] == [_MARKED]
    assert _found(snapshot) == [(_MARKED, ["clinvar_pathogenic"])]
    assert snapshot["unreviewed_findings_acknowledgement_reason"] == _REASON


def test_a_newer_release_changes_the_check_only_by_the_variants_it_names(run: dict[str, Any]) -> None:
    for step in ("check", "check_same"):
        answer = _json(run, step)
        assert (answer["matches"], answer["changed_sections"]) == (True, []), step
    answer = _json(run, "check_more")
    assert answer["matches"] is False
    assert set(answer["changed_sections"]) == {"known_pathogenic", "unreviewed_findings"}


def test_one_click_finishes_a_variant(run: dict[str, Any]) -> None:
    for step in ("review", "review_later"):
        _json(run, step)
    concerns = _json(run, "preview_reviewed")["concerns"]
    assert "unreviewed_findings" not in {concern["gate"] for concern in concerns}
