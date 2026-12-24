"""A PGT family is not signed out before each relative of unknown degree is read (E2E, REQ-PGT-014).

Until the lineage precompute has read such a relative on the family's haplotype blocks, an embryo may
read as unaffected that reads as uninformative afterwards. The precompute is best effort: skipped while
the family is being written, and not run after an import that failed. So the refusal itself has the
relatives read, over real Postgres (whose variant locks the sign-out shares and the precompute must
take) and ClickHouse. The synthetic PGT family of ``_pgt_package.py`` with the mother's sister, imported
without its import job, which would have read her:

* the preview a submission shows, the submission and the sign-out are each refused (409
  ``pgt_relatives_unread``), nothing is submitted or signed, and each refusal has her read, so that the
  same request asked again is accepted;
* so it is where only the project the request names tells which assembly the family is read on (it is
  in a project on a second assembly too): she is read in that project;
* so it is once the family also holds short-read WGS of its index, a second analysis with small
  variants of its own: the precompute, run for the family, still reads the PGT analysis's genotypes;
* the record signed holds the analysis the family page shows then;
* the sign-out check of a signed family never says that the embryo calls still match while a relative
  is unread: it reads them as changed;
* phased genotypes uploaded outside a package import have her read.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``e2e`` job sets it.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
import shutil
from typing import Any
from uuid import uuid4

import pytest
import yaml

from backend.tests._kept_manifest import kept_manifest
from backend.tests.e2e._harness import capture, ensure_postgres_schema
from backend.tests.e2e._pgt_package import SIGN_OUT_BODY, add_aunt, as_signed, write_pgt_package

pytestmark = pytest.mark.integration


def _write_wgs_package(root: Path, pgt: Path, index: str) -> None:
    """Short-read WGS of the PGT family's index, on the pedigree of its PGT package ``pgt``."""
    root.mkdir()
    shutil.copy(pgt / "family.ped", root)
    manifest = yaml.safe_load((pgt / "manifest.yaml").read_text(encoding="utf-8"))
    manifest |= {"analysis_type": "short_read_wgs", "datasets": {"snv": {"family_vcf": "family.vcf"}}}
    (root / "manifest.yaml").write_text(yaml.safe_dump(manifest), encoding="utf-8")
    (root / "family.vcf").write_text(
        "##fileformat=VCFv4.2\n##contig=<ID=chr1>\n"
        '##GATKCommandLine=<ID=HaplotypeCaller,CommandLine="HaplotypeCaller -R ref.fa",Version="4.5.0.0">\n'
        f"#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\t{index}\n"
        "chr1\t5000\t.\tA\tG\t50\tPASS\t.\tGT:DP\t0/1:30\n",
        encoding="utf-8",
    )


@asynccontextmanager
async def _also_on_another_assembly(family_uuid: str, project_id: str) -> AsyncIterator[None]:
    """The family in a project on a second assembly too, as one linked to both before its import is."""
    from sqlalchemy import text

    from backend.app.core.postgres import get_postgres_sessionmaker

    name = f"E2E-UNREAD-{uuid4().hex[:8]}"
    async with get_postgres_sessionmaker()() as session:
        await session.execute(
            text(
                """
                WITH assembly AS (
                    INSERT INTO assemblies (species_id, assembly_name, version, release_date)
                    SELECT species_id, :name, 'e2e', DATE '2009-02-27' FROM projects WHERE id = CAST(:project AS uuid)
                    RETURNING id, species_id
                ), project AS (
                    INSERT INTO projects (name, description, species_id, assembly_id, metadata)
                    SELECT :name, 'E2E', species_id, id, '{}'::jsonb FROM assembly
                    RETURNING id
                )
                INSERT INTO family_projects (family_id, project_id) SELECT CAST(:family AS uuid), id FROM project
                """
            ),
            {"name": name, "project": project_id, "family": family_uuid},
        )
        await session.commit()
    try:
        yield
    finally:
        async with get_postgres_sessionmaker()() as session:
            await session.execute(text("DELETE FROM projects WHERE name = :name"), {"name": name})
            await session.execute(text("DELETE FROM assemblies WHERE assembly_name = :name"), {"name": name})
            await session.commit()


async def _collect(root: Path, wgs: Path, family_id: str) -> dict[str, Any]:
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy import text

    from backend.app.core.clickhouse import init_clickhouse_schema
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.main import app
    from backend.app.services import family_package_import as package_import
    from backend.app.services.clickhouse_interval_tracks import delete_interval_tracks
    from backend.app.services.clickhouse_variant_storage import ensure_clickhouse_variant_tables
    from backend.app.services.haplotype_view_service import LINEAGE_TRACK_TYPE
    from backend.tests.e2e import _harness

    await ensure_postgres_schema()
    await init_clickhouse_schema()
    await ensure_clickhouse_variant_tables(_harness.ASSEMBLY)
    sessionmaker = get_postgres_sessionmaker()
    async with sessionmaker() as session:
        admin, project_id, _assembly_id = await _harness.ensure_e2e_project(session)

    async def run_import(folder: Path, conflict_mode: str) -> None:
        async with sessionmaker() as session:
            result = await package_import.execute_family_package_import(
                session, folder_path=str(folder), project_id=project_id, dry_run=False, user=admin,
                conflict_mode=conflict_mode, manifest_text=kept_manifest(folder),
            )
        assert result.completed, result.error

    await run_import(root, "cancel")
    async with sessionmaker() as session:
        family_uuid = (
            await session.execute(text("SELECT id::text FROM families WHERE family_id = :f"), {"f": family_id})
        ).scalar_one()

    out: dict[str, Any] = {}
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://e2e") as ac:
        ac.headers["Authorization"] = f"Bearer {await _harness.login_admin_token(ac)}"
        family = f"/api/families/{family_id}"
        named = {"analysis_type": "pgt"}

        async def unread() -> bool:
            analysis = await ac.get(f"{family}/pgt-analysis", params={"project_id": project_id})
            assert analysis.status_code == 200, analysis.text
            return analysis.json()["relatives_unread"]

        async def left_unread() -> None:
            # As a precompute that was skipped, or a server that stopped before it, leaves her.
            await delete_interval_tracks(_harness.ASSEMBLY, family_uuid=family_uuid, track_type=LINEAGE_TRACK_TYPE)

        async def asked(name: str, ask) -> None:
            """``ask`` with the relative unread, and again: the transport returns once the refusal's
            background task has run."""
            out[name] = {"unread_before": await unread(), "refused": capture(await ask())}
            out[name] |= {"unread_after": await unread(), "accepted": capture(await ask())}

        await asked("preview", lambda: ac.get(f"{family}/report/sign-out-preview", params=named))
        await left_unread()
        async with _also_on_another_assembly(family_uuid, project_id):
            in_project = {**named, "project_id": project_id}
            await asked(
                "preview_in_a_project", lambda: ac.get(f"{family}/report/sign-out-preview", params=in_project)
            )
        await left_unread()
        await asked("submission", lambda: ac.post(f"{family}/report/submission", json=named))
        await run_import(wgs, "update")
        await left_unread()
        await asked(
            "sign_out", lambda: _harness.sign_out(ac, f"{family}/report/sign-out", {**SIGN_OUT_BODY, **named})
        )
        out["versions"] = capture(await ac.get(f"{family}/report/sign-outs"))
        out["record"] = capture(await ac.get(f"{family}/report/sign-outs/1"))
        out["analysis"] = capture(await ac.get(f"{family}/pgt-analysis"))
        out["check"] = capture(await ac.get(f"{family}/report/sign-out-check", params=named))
        await left_unread()
        out["check_unread"] = capture(await ac.get(f"{family}/report/sign-out-check", params=named))
        out["before_upload"] = await unread()
        vcf = root / "haplotypes" / "family.glimpse2.vcf"
        uploaded = await ac.post(
            f"{family}/small-variants/upload",
            params={"overwrite": "true", "source_format": "glimpse2"},
            files={"file": (vcf.name, vcf.read_bytes(), "text/plain")},
        )
        assert uploaded.status_code == 200, uploaded.text
        out["after_upload"] = await unread()
    return out


@pytest.fixture(scope="module")
def answers(tmp_path_factory, request) -> dict[str, Any]:
    from backend.app.core.config import settings
    from backend.tests.e2e import _harness

    base = tmp_path_factory.mktemp("e2e_unread_relative")
    family_id = f"FAM_UNREAD_{uuid4().hex[:8]}"
    root, wgs = base / "pgt", base / "wgs"
    names = write_pgt_package(root, family_id)
    add_aunt(root, family_id, names)
    manifest = root / "manifest.yaml"
    manifest.write_text(f"analysis_type: pgt\n{manifest.read_text(encoding='utf-8')}", encoding="utf-8")
    _write_wgs_package(wgs, root, names["INDEX"])
    mp = pytest.MonkeyPatch()
    mp.setattr(settings, "family_import_roots", [str(base)])
    request.addfinalizer(mp.undo)
    return _harness.run_async(lambda: _collect(root, wgs, family_id))


@pytest.mark.parametrize("name", ["preview", "preview_in_a_project", "submission", "sign_out"])
def test_an_unread_relative_refuses_it_and_is_read_for_the_next_try(answers, name: str) -> None:
    asked = answers[name]
    assert (asked["unread_before"], asked["unread_after"]) == (True, False)
    assert asked["refused"]["status"] == 409, asked["refused"]["text"][:2000]
    assert asked["refused"]["json"]["detail"]["gate"] == "pgt_relatives_unread"
    assert asked["accepted"]["status"] in (200, 204), asked["accepted"]["text"][:2000]


def test_the_one_record_signed_holds_the_analysis_with_the_relative_read(answers) -> None:
    [signed] = answers["versions"]["json"]["signouts"]
    assert (signed["version"], signed["analysis_type"]) == (1, "pgt")
    assert answers["record"]["json"]["snapshot"]["pgt_analysis"] == as_signed(answers["analysis"]["json"])
    assert answers["check"]["json"]["matches"] is True


def test_the_check_of_a_signed_family_never_says_unread_embryo_calls_still_match(answers) -> None:
    check = answers["check_unread"]["json"]
    assert (check["matches"], check["changed_sections"]) == (False, ["unreviewed_findings", "pgt_analysis"])


def test_phased_genotypes_uploaded_outside_a_package_have_her_read(answers) -> None:
    assert (answers["before_upload"], answers["after_upload"]) == (True, False)
