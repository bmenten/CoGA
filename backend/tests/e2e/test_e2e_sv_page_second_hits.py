"""The second hit of an SV, from the SV page to the signed record, through the API.

The golden trio's proband has his father's BRCA2 deletion and his mother's BRCA2 variant. With BRCA2 in
the gene reference, which the fixture ships none of, this reads the SV page (plain and ranked) and its CSV,
tags both variants for the report, signs the family out, and checks the sign-out right after:

* the deletion names the small variant on the other copy, with its phase, on each of the three;
* the ranked page scores the deletion for the compound-heterozygous mode;
* the signed record holds the pair, its basis and the cut-offs, and the check reads the same section back.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``e2e`` job sets it.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

import pytest

from backend.tests._signout_dialogs import SIGNED_AGAIN
from backend.tests.e2e._harness import capture, ok_json

pytestmark = pytest.mark.integration

FAMILY = "FAM_TRIO"
_SMALL_VARIANT = "1-6000-C-G"
_DELETION = "1-7000-12000-DEL---"
_SIGN_OUT_BODY = {
    "acknowledge_drift": True,
    "drift_acknowledgement_reason": "e2e: the reported SV holds no CNV scoring",
    "acknowledge_qc": True,
    "qc_acknowledgement_reason": "e2e: synthetic genotypes",
    "acknowledge_unreviewed_findings": True,
    "unreviewed_findings_acknowledgement_reason": "e2e: the repeat and Paraphase calls are not reviewed",
    "outcome": {"code": "finding"},
    # A module run before this one may have signed FAM_TRIO out.
    "amendment": SIGNED_AGAIN,
}


async def _collect(root: Path) -> dict:
    from httpx import ASGITransport, AsyncClient

    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.main import app
    from backend.tests.e2e import _harness

    facts = await _harness.import_golden_trio(root)
    out: dict = {"facts": facts, "responses": {}}
    r = out["responses"]

    async def set_brca2(*exons: tuple[int, int]) -> None:
        async with get_postgres_sessionmaker()() as session:
            await _harness.set_coding_gene(session, facts["assembly_id"], "BRCA2", exons)

    async with AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://e2e") as ac:
        ac.headers["Authorization"] = f"Bearer {await _harness.login_admin_token(ac)}"
        family = f"/api/families/{FAMILY}"
        reviews = [f"{family}/small-variants/{_SMALL_VARIANT}/review", f"{family}/structural-variants/{_DELETION}/review"]

        async def tag(tags: list[str]) -> list[int]:
            return [(await ac.put(url, json={"tags": tags, "note": None})).status_code for url in reviews]

        await set_brca2(*_harness.BRCA2_EXONS)
        # The gene and the tags are taken away again whatever happens: the modules of a run share the family.
        try:
            for ranked in ("false", "true"):
                r[f"page_{ranked}"] = capture(
                    await ac.get(f"{family}/structural-variants", params={"prioritize": ranked, "page_size": 100})
                )
            r["export"] = capture(await ac.get(f"{family}/structural-variants/export"))
            out["tagged"] = await tag(["report"])
            r["signout"] = capture(await _harness.sign_out(ac, f"{family}/report/sign-out", _SIGN_OUT_BODY))
            version = (r["signout"]["json"] or {}).get("version")
            r["check"] = capture(await ac.get(f"{family}/report/sign-out-check"))
            r["detail"] = capture(await ac.get(f"{family}/report/sign-outs/{version}"))
        finally:
            out["untagged"] = await tag([])
            await set_brca2()
    return out


@pytest.fixture(scope="module")
def run(tmp_path_factory, request) -> dict:
    from backend.tests.e2e import _harness

    root, _ = _harness.stage_golden_trio(tmp_path_factory, request, "golden_sv_page_second_hits")
    out = _harness.run_async(lambda: _collect(root))
    assert out["facts"]["completed"] is True, out["facts"]
    assert (out["tagged"], out["untagged"]) == ([200, 200], [200, 200])
    return out


@pytest.mark.parametrize("ranked", ["false", "true"])
def test_the_sv_page_names_the_small_variant_on_the_other_copy(run, ranked: str) -> None:
    page = ok_json(run, f"page_{ranked}")
    assert page["sv_second_hit_unavailable"] is False
    by_id = {sv["id"]: sv for sv in page["variants"]}
    [gene] = by_id.pop(_DELETION)["second_hit_genes"]
    [partner] = gene["small_variants"]
    assert (gene["gene"], gene["structural_variants"]) == ("BRCA2", [])
    assert (partner["variant_id"], partner["phase"], partner["phase_evidence"]) == (
        _SMALL_VARIANT, "trans", "segregation",
    )
    # The breakend hits no gene, and says so.
    assert [sv["second_hit_genes"] for sv in by_id.values()] == [[]]


def test_the_ranked_page_scores_the_deletion_as_compound_heterozygous(run) -> None:
    modes = {
        sv["id"]: "compound_het" in sv["priority"]["segregation_modes"] for sv in ok_json(run, "page_true")["variants"]
    }
    assert [sv_id for sv_id, scored in modes.items() if scored] == [_DELETION]


def test_the_csv_names_it_too(run) -> None:
    assert run["responses"]["export"]["status"] == 200, run["responses"]["export"]["text"]
    rows = csv.DictReader(io.StringIO(run["responses"]["export"]["text"]))
    named = [row["Second hits"] for row in rows if row["Second hits"]]
    assert len(named) == 1
    assert named[0].startswith(f"BRCA2: {_SMALL_VARIANT}") and named[0].endswith("in trans by segregation")


def test_the_signed_record_holds_the_pair_and_its_cut_offs_and_the_check_agrees(run) -> None:
    section = ok_json(run, "detail")["snapshot"]["second_hits"]
    [pair] = section["pairs"]
    assert (pair["gene"], pair["phase"], pair["phase_evidence"]) == ("BRCA2", "trans", "segregation")
    assert [(one["kind"], one["variant_id"]) for one in (pair["variant"], pair["partner"])] == [
        ("structural_variant", _DELETION),
        ("small_variant", _SMALL_VARIANT),
    ]
    assert section["cut_offs"]["structural_variants"] == {
        "population_af_below": 0.01, "max_other_families": 3, "min_supporting_reads": 4,
    }
    check = ok_json(run, "check")
    assert (check["matches"], check["changed_sections"]) == (True, []), check
