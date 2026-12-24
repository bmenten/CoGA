"""A carrier couple's causal variants and the carrier tests its embryo calls rest on (E2E, REQ-PGT-016).

Over the synthetic PGT family of ``_pgt_package.py`` as a carrier couple of a recessive disorder (both parents proven
carriers, their healthy child tested as not a carrier, two embryos), imported from a package whose indication names the
couple's two causal variants, one outside the region of interest, and the parents' carrier tests but not the child's,
through the API, this:

* imports the package: the variants are the indication's, each in its minimal form, the one outside the region is a
  warning, and both embryos are called with nothing asked;
* is refused the sign-out by the name of the child, whose test the calls rest on too;
* has the child's test entered in the indication editor, on the audit trail as every edit, and is refused a variant on
  another chromosome and a test for a variant the indication does not name;
* signs the family out: the record holds the variants, each member's test and whose the calls rest on, and the check
  against the family names a change of a report's number;
* imports the package again, with another report number: the family's variants and tests stay, and a warning says what
  was not taken;
* refuses in the database a third causal variant.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``e2e`` job sets it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
import yaml
from sqlalchemy import text

from backend.tests._kept_manifest import kept_manifest
from backend.tests.e2e._harness import capture, ensure_postgres_schema
from backend.tests.e2e._pgt_package import SIGN_OUT_BODY, as_signed, write_pgt_package

pytestmark = pytest.mark.integration

# As the package spells it; the family holds it in its minimal form.
_FATHERS = {"chr": "chr1", "pos": 1_006_000, "ref": "ATCT", "alt": "AT", "name": "c.10_11del", "carried_by": "father"}
_MOTHERS = {"chr": "1", "pos": 1_500_000, "ref": "G", "alt": "A", "carried_by": "mother"}


def _held(variant: dict[str, Any], **changes: Any) -> dict[str, Any]:
    return {**dict.fromkeys(("chr", "pos", "ref", "alt", "name", "carried_by")), **variant, **changes}


HELD = [_held(_FATHERS, chr="1", ref="ATC", alt="A"), _held(_MOTHERS)]


def _as_carrier_couple(root: Path, names: dict[str, str]) -> None:
    """The package's family as a carrier couple with a healthy child: nobody is affected."""
    ped = root / "family.ped"
    rows = [line.split("\t") for line in ped.read_text(encoding="utf-8").splitlines()]
    ped.write_text("".join("\t".join([*row[:5], row[5].replace("2", "1")]) + "\n" for row in rows), encoding="utf-8")
    manifest = yaml.safe_load((root / "manifest.yaml").read_text(encoding="utf-8"))
    carrier = {"carrier_status": "carrier", "carrier_type": "proven"}
    manifest["indications"][0] |= {
        "inheritance_model": "AR",
        "causal_variants": [_FATHERS, _MOTHERS],
        "members": {
            names["FATHER"]: {**carrier, "carrier_test": {"variants": [1], "report": "R-1"}},
            names["MOTHER"]: {**carrier, "carrier_test": {"variants": [2], "report": "R-2"}},
            names["INDEX"]: {"carrier_status": "not_carrier"},
        },
    }
    # The affected father's haplotype tables are of no use here.
    for role in ("haplotype_origin", "haplotype_conclusion"):
        del manifest["datasets"]["haplotypes"][role]
    (root / "manifest.yaml").write_text(yaml.safe_dump(manifest), encoding="utf-8")


def _saved(family: dict[str, Any], tests: dict[str, dict[str, Any]], **changes: Any) -> dict[str, Any]:
    """The family's one indication as the editor saves it, with these members' carrier tests."""
    [indication] = family["indications"]
    keys = ("sample_id", "clinical_status", "carrier_status", "carrier_type", "carrier_test", "pgt_role")
    kept = ("position", "label", "roi_query", "inheritance_model", "clear_donor", "causal_variants")
    members = [{key: member[key] for key in keys} for member in indication["members"]]
    for member in members:
        member["carrier_test"] = tests.get(member["sample_id"], member["carrier_test"])
    return {
        "indications_version": family["indications_version"],
        "indications": [{**{key: indication[key] for key in kept}, "members": members, **changes}],
    }


async def _third_variant_refused(family_id: str) -> str:
    """What the database answers to a third causal variant."""
    from sqlalchemy.exc import IntegrityError

    from backend.app.core.postgres import get_postgres_sessionmaker

    async with get_postgres_sessionmaker()() as session:
        with pytest.raises(IntegrityError) as error:
            await session.execute(
                text(
                    "UPDATE family_indications SET causal_variants = causal_variants || causal_variants "
                    "WHERE family_id = (SELECT id FROM families WHERE family_id = :family_id)"
                ),
                {"family_id": family_id},
            )
    return str(error.value.orig)


async def _collect(root: Path, family_id: str, names: dict[str, str]) -> dict[str, Any]:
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

    async def run_import(manifest_text: str, conflict_mode: str) -> dict[str, Any]:
        async with sessionmaker() as session:
            result = await package_import.execute_family_package_import(
                session, folder_path=str(root), project_id=project_id, dry_run=False, user=admin,
                conflict_mode=conflict_mode, manifest_text=manifest_text,
                requested_family_id=None if conflict_mode == "cancel" else family_id,
            )
        return {
            "completed": result.completed,
            "error": result.error,
            "warnings": {issue.code: issue.message for issue in result.validation.warnings},
        }

    out: dict[str, Any] = {"imported": await run_import(kept_manifest(root), "cancel")}
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://e2e") as ac:
        ac.headers["Authorization"] = f"Bearer {await _harness.login_admin_token(ac)}"
        family = f"/api/families/{family_id}"
        sign_out = f"{family}/report/sign-out"

        async def family_now() -> dict[str, Any]:
            return capture(await ac.get(family))["json"]

        out["analysis"] = capture(await ac.get(f"{family}/pgt-analysis"))
        out["refused"] = capture(await ac.post(sign_out, json={}))

        read = await family_now()
        out["read"] = read["indications"][0]
        childs = {names["INDEX"]: {"variants": [1, 2], "report": "R-3"}}
        for name, body in (
            ("misplaced", _saved(read, childs, causal_variants=[_held(_MOTHERS, chr="2")])),
            ("unnamed", _saved(read, childs, causal_variants=HELD[:1])),
            ("entered", _saved(read, childs)),
        ):
            out[name] = capture(await ac.put(f"{family}/indications", json=body))
        out["trail"] = capture(await ac.get(f"{family}/clinical-audit", params={"limit": 50}))

        out["served"] = capture(await ac.get(f"{family}/pgt-analysis"))
        out["signout"] = capture(await _harness.sign_out(ac, sign_out, SIGN_OUT_BODY))
        version = (out["signout"]["json"] or {}).get("version")
        out["detail"] = capture(await ac.get(f"{family}/report/sign-outs/{version}"))
        out["check"] = capture(await ac.get(f"{family}/report/sign-out-check"))

        corrected = {names["INDEX"]: {"variants": [1, 2], "report": "R-4"}}
        out["corrected"] = capture(await ac.put(f"{family}/indications", json=_saved(await family_now(), corrected)))
        out["changed"] = capture(await ac.get(f"{family}/report/sign-out-check"))

        manifest = yaml.safe_load(kept_manifest(root))
        manifest["indications"][0]["members"][names["FATHER"]]["carrier_test"]["report"] = "R-9"
        out["imported_again"] = await run_import(yaml.safe_dump(manifest), "update")
        out["kept"] = (await family_now())["indications"][0]
    out["third"] = await _third_variant_refused(family_id)
    return out


@pytest.fixture(scope="module")
def couple(tmp_path_factory, request) -> dict[str, Any]:
    from backend.app.core.config import settings
    from backend.tests.e2e import _harness

    base = tmp_path_factory.mktemp("e2e_causal_variants")
    family_id = f"FAM_CV_{uuid4().hex[:8]}"
    names = write_pgt_package(base / family_id, family_id)
    _as_carrier_couple(base / family_id, names)
    mp = pytest.MonkeyPatch()
    mp.setattr(settings, "family_import_roots", [str(base)])
    request.addfinalizer(mp.undo)
    out = _harness.run_async(lambda: _collect(base / family_id, family_id, names))
    assert out["imported"]["completed"] is True and out["imported"]["error"] is None, out["imported"]
    return {**out, "names": names}


def _ok(couple: dict[str, Any], key: str) -> dict[str, Any]:
    assert couple[key]["status"] == 200, (key, couple[key]["status"], couple[key]["text"][:2000])
    return couple[key]["json"]


def _at(analysis: dict[str, Any]) -> dict[str, Any]:
    [indication] = analysis["indications"]
    return indication


def _tests(members: list[dict[str, Any]], name: str) -> dict[str, dict[str, Any]]:
    return {member[name]: member["carrier_test"] for member in members if member["carrier_test"] is not None}


def test_the_package_states_the_variants_and_the_embryos_are_called_at_once(couple) -> None:
    names = couple["names"]
    assert couple["imported"]["warnings"]["package_causal_variant_outside"] == (
        "The package's indication 1: causal variant 2 outside the region of interest. Check the variant and the region."
    )
    assert (couple["read"]["causal_variants"], couple["read"]["causal_variants_outside"]) == (HELD, [2])
    at = _at(_ok(couple, "analysis"))
    # The second lies outside the region the embryos are called at: whoever reads the calls is told.
    assert (at["causal_variants"], at["causal_variants_outside"]) == (HELD, [2])
    # The healthy child without either variant tells which homolog of each parent has the disorder's.
    assert at["disease_haplotype_resolved"] is True
    assert {embryo["sample"]: embryo["call"] for embryo in at["embryos"]} == {
        names["E_RISK"]: "carrier", names["E_CLEAR"]: "carrier",
    }
    assert at["carrier_tests_of"] == sorted([names["FATHER"], names["MOTHER"], names["INDEX"]])


def test_the_sign_out_waits_for_the_one_test_that_is_not_recorded(couple) -> None:
    names = couple["names"]
    assert couple["refused"]["status"] == 409, couple["refused"]["text"]
    detail = couple["refused"]["json"]["detail"]
    assert detail["gate"] == "pgt_indications_incomplete"
    assert f"): {names['INDEX']}. On the family page" in detail["message"]
    assert names["FATHER"] not in detail["message"] and names["MOTHER"] not in detail["message"]


def test_the_editor_takes_a_test_of_a_variant_the_indication_names_and_puts_it_on_the_audit_trail(couple) -> None:
    assert (couple["misplaced"]["status"], couple["unnamed"]["status"]) == (400, 400), couple["unnamed"]["text"]
    assert "not on the chromosome of the region of interest" in couple["misplaced"]["json"]["detail"]
    assert "causal variant 2, which the indication does not name" in couple["unnamed"]["json"]["detail"]
    index = couple["names"]["INDEX"]
    childs = {"variants": [1, 2], "report": "R-3"}
    [saved] = _ok(couple, "entered")["indications"]
    assert _tests(saved["members"], "sample_id")[index] == childs
    # The derivation of the member's statuses stays beside the test.
    [before, after] = [
        next(member["carrier_evidence"] for member in read["members"] if member["sample_id"] == index)
        for read in (couple["read"], saved)
    ]
    assert after == before
    [event] = [event for event in _ok(couple, "trail")["events"] if "indication editor" in event["summary"]]
    tests = [
        _tests(event[state]["indications"][0]["members"], "sample_id").get(index) for state in ("before", "after")
    ]
    assert tests == [None, childs]


def test_the_signed_record_holds_the_variants_and_whose_tests_the_calls_rest_on(couple) -> None:
    names = couple["names"]
    detail = _ok(couple, "detail")
    assert detail["verified"] is True
    assert detail["snapshot"]["pgt_analysis"] == as_signed(_ok(couple, "served"))
    at = _at(detail["snapshot"]["pgt_analysis"])
    tests = {
        names["FATHER"]: {"variants": [1], "report": "R-1"},
        names["MOTHER"]: {"variants": [2], "report": "R-2"},
        names["INDEX"]: {"variants": [1, 2], "report": "R-3"},
    }
    assert (at["causal_variants"], at["causal_variants_outside"], at["carrier_tests_of"]) == (HELD, [2], sorted(tests))
    assert _tests(at["members"], "sample") == tests
    [asked] = detail["snapshot"]["clinical_question"]["indications"]
    assert (asked["causal_variants"], _tests(asked["members"], "sample_id")) == (HELD, tests)
    assert _ok(couple, "check")["matches"] is True, _ok(couple, "check")


def test_a_corrected_report_number_is_a_change_of_the_signed_record(couple) -> None:
    _ok(couple, "corrected")
    changed = _ok(couple, "changed")
    assert changed["matches"] is False
    assert (sorted(changed["changed_sections"]), changed["changed_indications"]) == (["clinical_question", "pgt_analysis"], [1])


def test_an_import_leaves_what_the_family_holds_and_says_so(couple) -> None:
    names = couple["names"]
    assert couple["imported_again"]["completed"] is True, couple["imported_again"]
    assert couple["imported_again"]["warnings"]["manifest_causal_variants_kept"] == (
        "The package states otherwise than the family's indication 1 holds: "
        f"the carrier test of {names['FATHER']}. "
        "The family's are kept: change them on the family page if the package is right."
    )
    assert couple["kept"]["causal_variants"] == HELD
    assert _tests(couple["kept"]["members"], "sample_id") == {
        names["FATHER"]: {"variants": [1], "report": "R-1"},
        names["MOTHER"]: {"variants": [2], "report": "R-2"},
        names["INDEX"]: {"variants": [1, 2], "report": "R-4"},
    }


def test_the_database_takes_no_third_variant(couple) -> None:
    assert "causal_variants" in couple["third"]
