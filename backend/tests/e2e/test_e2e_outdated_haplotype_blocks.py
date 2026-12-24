"""Blocks built for another pedigree call no embryo, from import to sign-out (E2E).

The haplotype blocks are built when the phased genotypes are imported, with the couple, the
couple's children and the members' recorded sexes. Over the synthetic PGT family that
``test_e2e_signed_pgt_analysis.py`` signs out (``_pgt_package.py``: an affected father, the
mother, their affected child as the index and two embryos, a phased GLIMPSE2 family VCF on chr1,
AD, an ROI on chr1), imported from a package and read through the API, this:

* reads the embryo calls right after the import: the blocks were built for the pedigree as it is
  (``inputs.blocks_outdated`` false), and the embryos are called;
* changes an affected status: the blocks stay current, as the calls read the statuses when they
  are made;
* corrects an embryo's sex: the blocks are outdated now, every embryo reads uninformative, and no
  disease haplotype is resolved, though the blocks are still read and named;
* reads the haplotype tracks' blocks: the chromosome view's and the genome overview's answers carry
  the same flag, current after the import and outdated after the sex correction;
* signs the family out and reads the record back: it holds the outdated flag and the uninformative
  calls, verifies and matches.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``e2e`` job sets it.
"""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest

from backend.tests._kept_manifest import kept_manifest
from backend.tests.e2e._harness import capture, ensure_postgres_schema
from backend.tests.e2e._pgt_package import SIGN_OUT_BODY, as_signed, write_pgt_package

pytestmark = pytest.mark.integration


async def _collect(root: Path, family_id: str, names: dict[str, str]) -> dict:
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
    async with sessionmaker() as session:
        result = await package_import.execute_family_package_import(
            session, folder_path=str(root), project_id=project_id, dry_run=False, user=admin, conflict_mode="cancel",
            manifest_text=kept_manifest(root),
        )
    out: dict = {
        "completed": result.completed,
        "statuses": {dataset.dataset_type: dataset.status for dataset in result.datasets},
        "responses": {},
    }
    r = out["responses"]
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://e2e") as ac:
        ac.headers["Authorization"] = f"Bearer {await _harness.login_admin_token(ac)}"
        family = f"/api/families/{family_id}"
        r["imported"] = capture(await ac.get(f"{family}/pgt-analysis"))
        haplotypes = {"chr": "1", "start": 1_000_000, "end": 1_020_000}
        r["tracks_imported"] = capture(await ac.get(f"{family}/haplotypes", params=haplotypes))
        # The mother becomes affected: a status the calls read when they are made.
        r["status_edit"] = capture(
            await ac.put(f"{family}/members/{names['MOTHER']}", json={"clinical_status": "affected"})
        )
        r["after_status"] = capture(await ac.get(f"{family}/pgt-analysis"))
        r["status_back"] = capture(
            await ac.put(f"{family}/members/{names['MOTHER']}", json={"clinical_status": "unaffected"})
        )
        # E_CLEAR's sex corrected after the import: the blocks were built with the old one.
        r["sex_edit"] = capture(await ac.put(f"{family}/members/{names['E_CLEAR']}", json={"sex": "female"}))
        r["after_sex"] = capture(await ac.get(f"{family}/pgt-analysis"))
        r["tracks_after_sex"] = capture(await ac.get(f"{family}/haplotypes", params=haplotypes))
        r["genome_after_sex"] = capture(await ac.get(f"{family}/haplotypes/batch", params={"chr": ["1"]}))
        r["signout"] = capture(await _harness.sign_out(ac, f"{family}/report/sign-out", SIGN_OUT_BODY))
        version = (r["signout"]["json"] or {}).get("version")
        r["detail"] = capture(await ac.get(f"{family}/report/sign-outs/{version}"))
        r["check"] = capture(await ac.get(f"{family}/report/sign-out-check"))
    return out


@pytest.fixture(scope="module")
def outdated(tmp_path_factory, request) -> dict:
    from backend.app.core.config import settings
    from backend.tests.e2e import _harness

    base = tmp_path_factory.mktemp("e2e_outdated_blocks")
    family_id = f"FAM_BLOCKS_{uuid4().hex[:8]}"
    names = write_pgt_package(base / family_id, family_id)
    mp = pytest.MonkeyPatch()
    mp.setattr(settings, "family_import_roots", [str(base)])
    request.addfinalizer(mp.undo)
    out = _harness.run_async(lambda: _collect(base / family_id, family_id, names))
    out["names"] = names
    assert out["completed"] is True, out
    assert out["statuses"].get("haplotypes") == "imported", out
    return out


def _ok(out: dict, key: str) -> dict:
    resp = out["responses"][key]
    assert resp["status"] == 200, (key, resp["status"], resp["text"][:2000])
    return resp["json"]


def _at(analysis: dict) -> dict:
    """The analysis at the family's one indication."""
    [indication] = analysis["indications"]
    return indication


def _calls(analysis: dict) -> dict[str, str | None]:
    return {embryo["sample"]: embryo["call"] for embryo in _at(analysis)["embryos"]}


def test_blocks_imported_for_the_pedigree_as_it_is_are_current(outdated) -> None:
    names = outdated["names"]
    analysis = _ok(outdated, "imported")

    assert analysis["inputs"]["blocks_outdated"] is False
    assert _calls(analysis) == {names["E_RISK"]: "affected_or_at_risk", names["E_CLEAR"]: "unaffected_non_carrier"}


def test_a_changed_affected_status_leaves_them_current(outdated) -> None:
    _ok(outdated, "status_edit")
    analysis = _ok(outdated, "after_status")

    assert analysis["inputs"]["blocks_outdated"] is False
    assert all(call is not None for call in _calls(analysis).values())


def test_a_corrected_sex_makes_them_outdated_and_no_embryo_is_called(outdated) -> None:
    names = outdated["names"]
    _ok(outdated, "status_back")
    _ok(outdated, "sex_edit")
    analysis = _ok(outdated, "after_sex")

    # The blocks built with the old sex are outdated.
    assert analysis["inputs"]["blocks_outdated"] is True
    assert _calls(analysis) == {names["E_RISK"]: "uninformative", names["E_CLEAR"]: "uninformative"}
    assert _at(analysis)["disease_haplotype_resolved"] is False and _at(analysis)["disease_haplotypes"] == []
    assert [combined["call"] for combined in analysis["combined"]] == ["uninformative", "uninformative"]
    # The blocks are still read and named: what the record could not call from.
    assert _at(analysis)["blocks_read"] > 0 and len(_at(analysis)["blocks_digest"]) == 64


def test_the_haplotype_tracks_are_told_when_the_blocks_are_outdated(outdated) -> None:
    # Part 2: the tracks of the chromosome view and the genome overview read the same flag.
    assert _ok(outdated, "tracks_imported")["blocks_outdated"] is False
    assert _ok(outdated, "tracks_after_sex")["blocks_outdated"] is True
    assert _ok(outdated, "genome_after_sex")["blocks_outdated"] is True
    # The blocks themselves are still served, to draw.
    assert any(sample["segments"] for sample in _ok(outdated, "tracks_after_sex")["samples"])


def test_the_signed_record_holds_the_outdated_flag_and_the_uninformative_calls(outdated) -> None:
    detail = _ok(outdated, "detail")

    assert detail["verified"] is True
    assert detail["snapshot"]["pgt_analysis"] == as_signed(_ok(outdated, "after_sex"))
    assert detail["snapshot"]["pgt_analysis"]["inputs"]["blocks_outdated"] is True
    check = _ok(outdated, "check")
    assert check["matches"] is True and check["changed_sections"] == [], check
