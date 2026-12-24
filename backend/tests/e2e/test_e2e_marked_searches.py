"""An analyst marks searches for the analysis; the sign-out freezes them (E2E, REQ-TRACE-032).

A family of its own each run, a proband and a mother, in the golden trio's project: a small-variant
VCF of three genes with the proband's calls only and an SV callset of the proband's, uploaded over
the API, and a gene panel of its own. Over the API, on Postgres and ClickHouse:

* a small-variant search is marked by the list's own query, ranking, panel and a limit of 0 among
  it: it holds the count the list shows, each filter by its query name, and what identifies what it
  read (the panel's version, the mother without calls). An SV search is marked beside it, and says
  that the known CNVs it asks to keep are not loaded. A parameter no page searches by is refused;
* the same search marked again, its values in another order, after the panel got a second version,
  replaces the first; the audit trail holds both and the replaced one is not listed;
* two analysts who mark the same search at once leave one mark; the one after the twentieth is
  refused;
* a search is not marked while the family's variants are being written, nor while a write that
  stopped part-way left the variants it reads unfinished, small variants or SVs;
* a new upload and a corrected pedigree are said beside the count, which stays as it was; the SV
  search says the pedigree alone. The panel deleted afterwards leaves the mark with its version;
* the signed record holds the marks as they read at the sign-out, and the sign-out check matches, also
  after a later upload that the marks say changed the family's SVs; a removal is a difference named by
  the section and an event on the audit trail;
* a mark made before the family held an analysis is read by the analysis it holds later, a mark of
  that analysis by no other; a mark of another family and an unknown one answer 404;
* the family's deletion takes its marks.

Synthetic data only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``e2e`` job
sets it.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from uuid import uuid4

import pytest

from backend.tests.e2e._harness import CLINVAR_NOT_LOADED, capture, ensure_postgres_schema
from backend.tests.e2e._trio_uploads import DEL_30000, SNIFFLES_HEADER
from backend.tests.e2e._vep_family import deepvariant_vep_header, single_sample_vcf, upload_family

pytestmark = pytest.mark.integration

_HEADER = deepvariant_vep_header("Allele|Consequence|IMPACT|SYMBOL|Gene|Feature_type|Feature|CANONICAL|gnomADe_AF")
_GENES = {"21-14000101-C-T": "SYNM1", "21-14000201-C-T": "SYNM1", "21-14000301-C-T": "SYNM2"}
_SIGN_OUT_BODY = {
    **CLINVAR_NOT_LOADED,
    "acknowledge_qc": True,
    "qc_acknowledgement_reason": "e2e: the synthetic family has no genotypes to check",
}
_RANKED = {
    "prioritize": "true",
    "impact": ["HIGH", "MODERATE"],
    "max_gnomad_hom_count": "0",
    "clinvar_pathogenic_override": "false",
}


def _vcf(sample: str, genes: dict[str, str]) -> bytes:
    infos = {
        variant: "CSQ="
        + "|".join(
            ["T", "missense_variant", "MODERATE", gene, f"ENSG_{gene}", "Transcript", f"ENST_{gene}", "YES", "0.00001"]
        )
        for variant, gene in genes.items()
    }
    return single_sample_vcf(_HEADER, sample, infos, "0/1:40:30:15,15")


async def _exercise(run: str) -> dict[str, Any]:
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy import text

    from backend.app.core.clickhouse import init_clickhouse_schema
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.main import app
    from backend.app.services.clickhouse_variant_storage import begin_family_small_variant_write, ensure_clickhouse_variant_tables
    from backend.app.services.family_variant_write_lock import lock_family_variant_writes
    from backend.tests.e2e import _harness

    await ensure_postgres_schema()
    await init_clickhouse_schema()
    await ensure_clickhouse_variant_tables(_harness.ASSEMBLY)
    sm = get_postgres_sessionmaker()
    async with sm() as session:
        _admin, project_id, _assembly_id = await _harness.ensure_e2e_project(session)

    family_id, proband, mother = f"MARK_{run}", f"PROBAND_{run}", f"MOTHER_{run}"
    family, r = f"/api/families/{family_id}", {}
    out: dict[str, Any] = {"responses": r, "proband": proband, "mother": mother}

    async def _sql(statement: str, **params: Any) -> list[dict[str, Any]]:
        async with sm() as session:
            result = await session.execute(text(statement), {"f": family_id, **params})
            rows = [dict(row) for row in result.mappings().all()] if result.returns_rows else []
            await session.commit()
            return rows

    async def _rows() -> int:
        return len(
            await _sql("SELECT m.id FROM marked_searches m JOIN families f ON f.id = m.family_id WHERE f.family_id = :f")
        )

    async with AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://e2e") as ac:
        ac.headers["Authorization"] = f"Bearer {await _harness.login_admin_token(ac)}"

        async def small(name: str, params: dict[str, Any]) -> dict[str, Any]:
            return capture(await ac.post(f"{family}/small-variants/marked-searches", params=params, json={"name": name}))

        async def listed(**params: Any) -> dict[str, Any]:
            return capture(await ac.get(f"{family}/marked-searches", params=params))

        out["setup"] = await upload_family(
            ac,
            project_id,
            family_id,
            f"{family_id}\t{proband}\t0\t{mother}\t2\t2\n{family_id}\t{mother}\t0\t0\t2\t1\n",
            _vcf(proband, _GENES),
        )
        r["other_family"] = capture(
            await ac.post(
                "/api/ped/upload",
                params={"project_id": project_id},
                files={"file": ("other.ped", f"OTHER_{run}\tOTHER_PROBAND_{run}\t0\t0\t2\t2\n".encode(), "text/plain")},
            )
        )

        async def upload_svs(overwrite: str) -> dict[str, Any]:
            return capture(
                await ac.post(
                    f"/api/structural-variants/upload/{proband}",
                    params={"overwrite": overwrite, "source_format": "sniffles"},
                    files={
                        "file": (f"{proband}.vcf", (SNIFFLES_HEADER + DEL_30000.format(gt="0/1")).encode(), "text/plain")
                    },
                )
            )

        r["sv_upload"] = await upload_svs("false")
        r["panel"] = capture(await ac.post("/api/panels", json={"name": f"Marked {run}", "genes": ["SYNM1"]}))
        panel_id = r["panel"]["json"]["panel"]["id"]

        ranked = {**_RANKED, "panel_id": panel_id}
        r["list"] = capture(await ac.get(f"{family}/small-variants", params={**ranked, "page": 1, "page_size": 100}))
        r["ranked"] = await small("  Panel, ranked  ", ranked)
        sv_search = {
            "type": "DEL", "keep_known_cnvs": "true", "max_population_af": "0.01", "sort": "length", "order": "desc",
        }

        async def structural(name: str, params: dict[str, Any]) -> dict[str, Any]:
            return capture(
                await ac.post(f"{family}/structural-variants/marked-searches", params=params, json={"name": name})
            )

        r["sv"] = await structural("Deletions", sv_search)
        r["no_filter"] = await small("Everything", {})
        r["salient"] = await small("Salient", {"salient_only": "true"})
        r["blank_name"] = await small("   ", {})
        r["both"] = await listed()
        r["of_sv"] = await listed(kind="structural_variants")

        # The panel's second version, and the same search with its values in another order.
        r["panel_2"] = capture(await ac.put(f"/api/panels/{panel_id}", json={"genes": ["SYNM1", "SYNM2"]}))
        r["ranked_again"] = await small("Panel, second version", {**ranked, "impact": ["MODERATE", "HIGH"]})
        r["after_again"] = await listed(kind="small_variants")

        # Two analysts at once.
        before = await _rows()
        r["at_once"] = await asyncio.gather(*(small(f"Gene {turn}", {"gene": "SYNM1"}) for turn in "AB"))
        out["added_at_once"] = await _rows() - before
        for index in range(20 - await _rows()):
            r[f"fill_{index}"] = await small(f"rsID {index}", {"rsid": f"rs{index}"})
        out["filled"] = await _rows()
        r["too_many"] = await small("One more", {"gene": "SYNM2"})
        r["replaced_when_full"] = await small("Gene, renamed", {"gene": "SYNM1"})

        # A writer of the family's variants, and what an import that stopped part-way leaves.
        [identity] = await _sql("SELECT id::text AS id FROM families WHERE family_id = :f")
        async with sm() as writer:
            await lock_family_variant_writes(writer, identity["id"], ["structural_variants"])
            r["while_written"] = await small("While written", {"gene": "SYNM1"})
            await writer.rollback()
        await begin_family_small_variant_write(_harness.ASSEMBLY, identity["id"])
        r["part_written"] = await small("Part-way", {"gene": "SYNM1"})
        stopped = {
            "job_id": None, "at": "2026-12-23T10:00:00+00:00", "analysis_type": None, "datasets": ["sv_needlr"],
            "finished_datasets": [], "scopes": {},
        }
        await _sql(
            "UPDATE families SET metadata = COALESCE(metadata, '{}'::jsonb) || CAST(:held AS jsonb) WHERE family_id = :f",
            held=json.dumps({"import_unfinished": {"run-1": stopped}}),
        )
        r["svs_part_written"] = await structural("Deletions, part-way", sv_search)
        await _sql("UPDATE families SET metadata = metadata - 'import_unfinished' WHERE family_id = :f")
        out["after_refusals"] = await _rows()
        for mark in (await listed())["json"]:
            if mark["name"].startswith(("rsID", "Gene")):
                await ac.delete(f"{family}/marked-searches/{mark['id']}")

        # The variants, then the pedigree, change.
        r["upload_2"] = capture(
            await ac.post(
                f"{family}/small-variants/upload",
                params={"overwrite": "true"},
                files={"file": (f"{family_id}.vcf", _vcf(proband, dict(list(_GENES.items())[:2])), "text/plain")},
            )
        )
        r["after_upload"] = await listed()
        await _sql(
            "UPDATE family_members SET clinical_status = 'affected' FROM samples s, families f "
            "WHERE s.id = family_members.sample_id AND f.id = family_members.family_id "
            "AND f.family_id = :f AND s.sample_id = :mother",
            mother=mother,
        )
        r["panel_deleted"] = capture(await ac.delete(f"/api/panels/{panel_id}"))
        r["before_signout"] = await listed()

        r["signout"] = capture(await _harness.sign_out(ac, f"{family}/report/sign-out", _SIGN_OUT_BODY))
        r["detail"] = capture(await ac.get(f"{family}/report/sign-outs/{(r['signout']['json'] or {}).get('version')}"))
        r["check"] = capture(await ac.get(f"{family}/report/sign-out-check"))
        r["sv_upload_2"] = await upload_svs("true")
        r["after_sv_upload"] = await listed(kind="structural_variants")
        r["check_after_sv_upload"] = capture(await ac.get(f"{family}/report/sign-out-check"))
        everything = next(mark for mark in r["before_signout"]["json"] if mark["name"] == "Everything")
        r["remove"] = capture(await ac.delete(f"{family}/marked-searches/{everything['id']}"))
        r["remove_again"] = capture(await ac.delete(f"{family}/marked-searches/{everything['id']}"))
        r["remove_malformed"] = capture(await ac.delete(f"{family}/marked-searches/x"))
        sv_mark = r["sv"]["json"]["id"]
        r["remove_in_another_family"] = capture(await ac.delete(f"/api/families/OTHER_{run}/marked-searches/{sv_mark}"))
        r["check_after_removal"] = capture(await ac.get(f"{family}/report/sign-out-check"))
        r["trail"] = capture(await ac.get(f"{family}/clinical-audit", params={"limit": 200}))
        out["events"] = await _sql(
            "SELECT action, summary, before, after, e.metadata FROM clinical_audit_events e "
            "JOIN families f ON f.id = e.family_id WHERE f.family_id = :f "
            "AND action IN ('search_marked', 'marked_search_removed') ORDER BY e.created_at, e.id"
        )

        # The family's first analyses come after the marks above.
        await _sql(
            "UPDATE families SET metadata = COALESCE(metadata, '{}'::jsonb) || CAST(:held AS jsonb) WHERE family_id = :f",
            held=json.dumps({"analyses": ["long_read_wgs", "short_read_wgs"]}),
        )
        r["of_long_reads"] = await small("Long reads", {"gene": "SYNM1", "analysis": "long_read_wgs"})
        # The search every analysis reads already, marked for one: the others keep what they read.
        r["shared_again"] = await structural("Deletions, long reads", {**sv_search, "analysis": "long_read_wgs"})
        for analysis in ("long_read_wgs", "short_read_wgs"):
            r[analysis] = await listed(analysis=analysis)
        r["unknown_analysis"] = await listed(analysis="pgt")
        r["unknown_family"] = capture(await ac.get(f"/api/families/NOT_{run}/marked-searches"))

        r["family_deleted"] = capture(
            await ac.request("DELETE", f"/api/admin/families/{family_id}?confirm=true", json={"reason": "e2e"})
        )
        out["left"] = await _sql(
            "SELECT id FROM marked_searches WHERE family_id = CAST(:id AS uuid)", id=identity["id"]
        )
    return out


@pytest.fixture(scope="module")
def run(tmp_path_factory) -> dict[str, Any]:
    from backend.app.services import raw_import_files_pg
    from backend.tests.e2e import _harness

    mp = pytest.MonkeyPatch()
    # The upload keeps a managed copy of each file; keep it out of the repository's data/.
    mp.setattr(raw_import_files_pg, "DATA_DIR", tmp_path_factory.mktemp("marked_searches_upload"))
    try:
        return _harness.run_async(lambda: _exercise(uuid4().hex[:8].upper()))
    finally:
        mp.undo()


def _json(run: dict[str, Any], key: str, status: int = 200) -> Any:
    answer = run["responses"][key]
    assert answer["status"] == status, (key, answer)
    return answer["json"]


def _filters(mark: dict[str, Any]) -> dict[str, list[str]]:
    return {entry["name"]: entry["values"] for entry in mark["filters"]}


def _by_name(marks: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {mark["name"]: mark for mark in marks}


def test_a_marked_search_holds_its_filters_what_it_read_and_the_lists_count(run: dict[str, Any]) -> None:
    assert {name: answer[0] for name, answer in run["setup"].items()} == {"ped": 200, "upload": 200}
    mark, shown = _json(run, "ranked", 201), _json(run, "list")
    assert mark["name"] == "Panel, ranked"
    assert (mark["variants"], mark["count"], mark["genes"]) == (shown["total"], "exact", shown["gene_total"])
    assert mark["variants"] == 2
    panel = _json(run, "panel", 201)["panel"]
    # The override is off, and a limit of 0 is a limit: only the first is no filter.
    assert _filters(mark) == {
        "panel_id": [panel["id"]],
        "impact": ["HIGH", "MODERATE"],
        "max_gnomad_hom_count": ["0"],
        "prioritize": ["true"],
    }
    inputs = mark["inputs"]
    assert (inputs["panel"]["panel_id"], inputs["panel"]["name"], inputs["panel"]["version"]) == (
        panel["id"],
        panel["name"],
        1,
    )
    assert inputs["phenotype"]["terms"] == []
    assert [member["sample_id"] for member in inputs["without_calls"]] == [run["mother"]]
    assert (mark["variants_changed"], mark["pedigree_changed"]) == (False, False)


def test_an_sv_search_and_one_without_a_filter_are_marked_too(run: dict[str, Any]) -> None:
    sv = _json(run, "sv", 201)
    assert (sv["kind"], sv["variants"], sv["count"]) == ("structural_variants", 1, "exact")
    assert _filters(sv) == {
        "type": ["DEL"],
        "max_population_af": ["0.01"],
        "keep_known_cnvs": ["true"],
        "sort": ["length"],
        "order": ["desc"],
    }
    # No ClinGen release is loaded here, so the rule kept nothing, and the mark says so.
    assert (sv["known_cnvs_unavailable"], sv["inputs"]["clinical_cnvs"]) == (True, None)
    everything = _json(run, "no_filter", 201)
    assert (everything["filters"], everything["variants"]) == ([], len(_GENES))
    assert [mark["name"] for mark in _json(run, "both")] == ["Panel, ranked", "Deletions", "Everything"]
    assert [mark["name"] for mark in _json(run, "of_sv")] == ["Deletions"]


def test_what_no_page_searches_by_and_a_blank_name_are_refused(run: dict[str, Any]) -> None:
    assert "salient_only" in _json(run, "salient", 422)["detail"]
    _json(run, "blank_name", 422)


def test_the_same_search_marked_again_replaces_the_first(run: dict[str, Any]) -> None:
    again = _json(run, "ranked_again", 201)
    assert (again["inputs"]["panel"]["version"], again["variants"]) == (2, 3)
    names = [mark["name"] for mark in _json(run, "after_again")]
    assert names == ["Everything", "Panel, second version"]
    event = next(event for event in run["events"] if (event["after"] or {}).get("name") == again["name"])
    assert event["before"]["name"] == "Panel, ranked"
    assert (event["before"]["variants"], event["before"]["inputs"]["panel"]["version"]) == (2, 1)


def test_two_who_mark_at_once_leave_one_mark_and_an_analysis_holds_twenty(run: dict[str, Any]) -> None:
    assert [answer["status"] for answer in run["responses"]["at_once"]] == [201, 201]
    assert (run["added_at_once"], run["filled"]) == (1, 20)
    assert "20 marked searches" in _json(run, "too_many", 409)["detail"]
    _json(run, "replaced_when_full", 201)


def test_no_search_is_marked_while_the_variants_are_written(run: dict[str, Any]) -> None:
    for key in ("while_written", "part_written", "svs_part_written"):
        assert "being written" in _json(run, key, 409)["detail"], key
    assert run["after_refusals"] == 20


def test_what_changed_since_is_said_beside_a_count_that_stays(run: dict[str, Any]) -> None:
    _json(run, "upload_2")
    _json(run, "panel_deleted", 204)
    changed = {
        key: {
            name: (mark["variants_changed"], mark["pedigree_changed"], mark["variants"])
            for name, mark in _by_name(_json(run, key)).items()
        }
        for key in ("after_upload", "before_signout")
    }
    assert changed == {
        "after_upload": {
            "Deletions": (False, False, 1),
            "Everything": (True, False, 3),
            "Panel, second version": (True, False, 3),
        },
        "before_signout": {
            "Deletions": (False, True, 1),
            "Everything": (True, True, 3),
            "Panel, second version": (True, True, 3),
        },
    }
    assert _by_name(_json(run, "before_signout"))["Panel, second version"]["inputs"]["panel"]["version"] == 2


def test_the_signed_record_holds_the_marks_as_they_read_at_the_sign_out(run: dict[str, Any]) -> None:
    _json(run, "signout")
    signed = _json(run, "detail")["snapshot"]["marked_searches"]
    listed = [{key: value for key, value in mark.items() if key != "id"} for mark in _json(run, "before_signout")]
    assert signed == {"searches": listed}
    assert _json(run, "check")["matches"] is True


def test_the_familys_variants_changed_later_is_no_change_of_the_marks(run: dict[str, Any]) -> None:
    _json(run, "sv_upload_2")
    assert [mark["variants_changed"] for mark in _json(run, "after_sv_upload")] == [True]
    check = _json(run, "check_after_sv_upload")
    assert (check["matches"], check["changed_sections"]) == (True, [])


def test_a_removal_is_a_difference_and_an_audit_event(run: dict[str, Any]) -> None:
    _json(run, "remove", 204)
    for key in ("remove_again", "remove_malformed", "remove_in_another_family"):
        assert _json(run, key, 404)["detail"] == "Marked search not found", key
    check = _json(run, "check_after_removal")
    assert check["matches"] is False
    assert check["changed_sections"] == ["marked_searches"]
    last = run["events"][-1]
    assert (last["action"], last["before"]["name"], last["after"]) == (
        "marked_search_removed",
        "Everything",
        None,
    )
    assert {"search_marked", "marked_search_removed"} <= {event["action"] for event in _json(run, "trail")["events"]}


def test_a_mark_is_read_by_its_own_analysis(run: dict[str, Any]) -> None:
    _json(run, "of_long_reads", 201)
    earlier = {"Deletions", "Panel, second version"}
    assert set(_by_name(_json(run, "long_read_wgs"))) == earlier | {"Long reads", "Deletions, long reads"}
    assert set(_by_name(_json(run, "short_read_wgs"))) == earlier
    assert run["responses"]["unknown_analysis"]["status"] in (404, 422)
    _json(run, "unknown_family", 404)


def test_the_familys_deletion_takes_its_marks(run: dict[str, Any]) -> None:
    assert run["responses"]["family_deleted"]["status"] in (200, 204), run["responses"]["family_deleted"]
    assert run["left"] == []
