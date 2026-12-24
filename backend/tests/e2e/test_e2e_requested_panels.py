"""Gene panels are requested for an analysis; the report and the record say what was read of them (E2E,
REQ-DIAG-018).

A family of its own each run, a proband and a mother, in the golden trio's project, with a small-variant
VCF of three genes, and two gene panels of its own, one laid down in a document of the quality handbook.
Over the API, on Postgres and ClickHouse:

* the two panels are requested for the family, which lists them in the order they were set; a change made
  from other panels than the family has by then is refused;
* a search of the first panel is marked: the live report says that it read that panel's genes, that no
  marked search covers the second, and which genes have no coordinates in the assembly;
* the sign-out asks nothing about the panel nobody searched; the record holds what the live report shows,
  and the check right after it matches;
* a requested panel cannot be deleted. A panel edited after the sign-out is a named difference;
* the change is an event on the family's clinical audit trail; the family's deletion takes the requests,
  and the panels can be deleted then.

Synthetic data only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``e2e`` job
sets it.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

from backend.tests.e2e._harness import CLINVAR_NOT_LOADED, capture, ensure_postgres_schema
from backend.tests.e2e._vep_family import deepvariant_vep_header, single_sample_vcf, upload_family

pytestmark = pytest.mark.integration

_HEADER = deepvariant_vep_header("Allele|Consequence|IMPACT|SYMBOL|Gene|Feature_type|Feature|CANONICAL|gnomADe_AF")
_GENES = {"21-14100101-C-T": "SYNP1", "21-14100201-C-T": "SYNP2", "21-14100301-C-T": "SYNP3"}
_SIGN_OUT_BODY = {
    **CLINVAR_NOT_LOADED,
    "acknowledge_qc": True,
    "qc_acknowledgement_reason": "e2e: the synthetic family has no genotypes to check",
}


def _vcf(sample: str) -> bytes:
    infos = {
        variant: "CSQ="
        + "|".join(
            ["T", "missense_variant", "MODERATE", gene, f"ENSG_{gene}", "Transcript", f"ENST_{gene}", "YES", "0.00001"]
        )
        for variant, gene in _GENES.items()
    }
    return single_sample_vcf(_HEADER, sample, infos, "0/1:40:30:15,15")


async def _exercise(run: str) -> dict[str, Any]:
    from httpx import ASGITransport, AsyncClient

    from backend.app.core.clickhouse import init_clickhouse_schema
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.main import app
    from backend.app.services.clickhouse_variant_storage import ensure_clickhouse_variant_tables
    from backend.tests.e2e import _harness

    await ensure_postgres_schema()
    await init_clickhouse_schema()
    await ensure_clickhouse_variant_tables(_harness.ASSEMBLY)
    async with get_postgres_sessionmaker()() as session:
        _admin, project_id, _assembly_id = await _harness.ensure_e2e_project(session)

    family_id, proband, mother = f"ASKED_{run}", f"PROBAND_{run}", f"MOTHER_{run}"
    family, r = f"/api/families/{family_id}", {}
    out: dict[str, Any] = {"responses": r}
    async with AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://e2e") as ac:
        ac.headers["Authorization"] = f"Bearer {await _harness.login_admin_token(ac)}"
        out["setup"] = await upload_family(
            ac,
            project_id,
            family_id,
            f"{family_id}\t{proband}\t0\t{mother}\t2\t2\n{family_id}\t{mother}\t0\t0\t2\t1\n",
            _vcf(proband),
        )
        panels = []
        for name, fields in (
            ("Epilepsy", {"genes": ["SYNP1", "SYNP2"], "external_id": "P-12", "external_version": "2"}),
            ("Ataxia", {"genes": ["SYNP3"]}),
        ):
            made = await ac.post("/api/panels", json={"name": f"{name} {run}", **fields})
            panels.append(made.json()["panel"]["id"])
        out["panels"], (first, second) = panels, panels

        async def request(panel_ids: list[str], replaces: list[str]) -> dict[str, Any]:
            body = {"analysis": None, "panel_ids": panel_ids, "replaces": replaces}
            return capture(await ac.put(f"{family}/requested-panels", json=body))

        r["one"] = await request([first], [])
        r["both"] = await request([first, second], [first])
        r["outdated"] = await request([second], [first])
        r["mark"] = capture(
            await ac.post(
                f"{family}/small-variants/marked-searches",
                params={"panel_id": first, "impact": "MODERATE"},
                json={"name": "Moderate in the panel"},
            )
        )
        r["live"] = capture(await ac.get(f"{family}/requested-panels"))
        r["signout"] = capture(await _harness.sign_out(ac, f"{family}/report/sign-out", _SIGN_OUT_BODY))
        r["detail"] = capture(await ac.get(f"{family}/report/sign-outs/{(r['signout']['json'] or {}).get('version')}"))
        r["check"] = capture(await ac.get(f"{family}/report/sign-out-check"))
        r["delete_in_use"] = capture(await ac.delete(f"/api/panels/{first}"))
        r["edited"] = capture(await ac.put(f"/api/panels/{first}", json={"genes": ["SYNP1", "SYNP2", "SYNP4"]}))
        r["live_after_edit"] = capture(await ac.get(f"{family}/requested-panels"))
        r["check_after_edit"] = capture(await ac.get(f"{family}/report/sign-out-check"))
        r["trail"] = capture(await ac.get(f"{family}/clinical-audit", params={"limit": 200}))
        r["family_deleted"] = capture(
            await ac.request("DELETE", f"/api/admin/families/{family_id}?confirm=true", json={"reason": "e2e"})
        )
        out["panels_deleted"] = [(await ac.delete(f"/api/panels/{panel}")).status_code for panel in panels]
    return out


@pytest.fixture(scope="module")
def run(tmp_path_factory) -> dict[str, Any]:
    from backend.app.services import raw_import_files_pg
    from backend.tests.e2e import _harness

    mp = pytest.MonkeyPatch()
    # The upload keeps a managed copy of each file; keep it out of the repository's data/.
    mp.setattr(raw_import_files_pg, "DATA_DIR", tmp_path_factory.mktemp("requested_panels_upload"))
    try:
        return _harness.run_async(lambda: _exercise(uuid4().hex[:8].upper()))
    finally:
        mp.undo()


def _json(run: dict[str, Any], key: str, status: int = 200) -> Any:
    answer = run["responses"][key]
    assert answer["status"] == status, (key, answer)
    return answer["json"]


def test_the_family_lists_the_requested_panels_in_the_order_they_were_set(run: dict[str, Any]) -> None:
    assert {name: answer[0] for name, answer in run["setup"].items()} == {"ped": 200, "upload": 200}
    first, second = run["panels"]
    assert [panel["panel_id"] for panel in _json(run, "one")["requested_panels"]] == [first]
    both = _json(run, "both")["requested_panels"]
    assert [(panel["panel_id"], panel["analysis"], panel["version"], panel["gene_count"]) for panel in both] == [
        (first, None, 1, 2),
        (second, None, 1, 1),
    ]
    assert "changed since you opened the family" in _json(run, "outdated", 409)["detail"]


def test_the_live_report_says_what_the_marked_searches_read_of_each_panel(run: dict[str, Any]) -> None:
    _json(run, "mark", 201)
    live = _json(run, "live")
    epilepsy, ataxia = live["panels"]
    assert (epilepsy["external_id"], epilepsy["external_version"], epilepsy["set_by"]) == ("P-12", "2", "admin")
    assert epilepsy["small_variants"] == {"searches": ["Moderate in the panel"], "genes_not_read": []}
    nothing = {"searches": [], "genes_not_read": []}
    assert ataxia["small_variants"] == nothing
    assert epilepsy["structural_variants"] == ataxia["structural_variants"] == nothing
    # The synthetic genes have no place in the assembly.
    assert (epilepsy["genes_without_coordinates"], ataxia["genes_without_coordinates"]) == (["SYNP1", "SYNP2"], ["SYNP3"])
    assert (live["searches_not_told"], epilepsy["coverage"]) == ([], [])


def test_the_record_holds_it_and_the_check_matches(run: dict[str, Any]) -> None:
    # Signed although no marked search covers the second panel: nothing is asked about it.
    _json(run, "signout")
    assert _json(run, "detail")["snapshot"]["requested_panels"] == _json(run, "live")
    check = _json(run, "check")
    assert (check["matches"], check["changed_sections"]) == (True, [])


def test_a_requested_panel_is_not_deleted_and_an_edited_one_is_a_named_difference(run: dict[str, Any]) -> None:
    _json(run, "delete_in_use", 409)
    _json(run, "edited")
    epilepsy = _json(run, "live_after_edit")["panels"][0]
    # The mark read version 1, which held no SYNP4.
    assert (epilepsy["version"], epilepsy["small_variants"]["genes_not_read"]) == (2, ["SYNP4"])
    assert _json(run, "check_after_edit")["changed_sections"] == ["requested_panels"]


def test_the_change_is_on_the_audit_trail_and_the_familys_deletion_takes_the_requests(run: dict[str, Any]) -> None:
    actions = [event["action"] for event in _json(run, "trail")["events"]]
    assert actions.count("requested_panels_set") == 2
    assert run["responses"]["family_deleted"]["status"] in (200, 204), run["responses"]["family_deleted"]
    assert run["panels_deleted"] == [204, 204]
