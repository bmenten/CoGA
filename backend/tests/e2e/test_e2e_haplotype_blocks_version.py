"""Which haplotype blocks an answer is read from: a relative's colours, a re-import (E2E, REQ-PGT-005).

The PGT analysis and the haplotype tracks are asked for apart and kept, so each names its blocks
(``haplotype_blocks_state``), and the tracks show the analysis's states on no other. Over the
synthetic PGT family of ``_pgt_package.py`` with the mother's sister, whose link is of unknown degree,
imported from a package and read through the API, this:

* reads the analysis and the tracks before the lineage precompute that colours such a relative, which an
  import job runs after the import: both name the same blocks, and the analysis says that a relative is
  not read yet;
* saves a member, which runs the precompute after its answer: she is read, both name the same blocks
  again, and not those of before;
* deletes the blocks as a re-import does before it reads its file: the tracks name other blocks, though
  Postgres still records the import the analysis read.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``e2e`` job sets it.
"""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest

from backend.tests._kept_manifest import kept_manifest
from backend.tests.e2e._harness import capture, ensure_postgres_schema
from backend.tests.e2e._pgt_package import write_pgt_package

pytestmark = pytest.mark.integration


async def _collect(root: Path, family_id: str, names: dict[str, str]) -> dict:
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy import text

    from backend.app.core.clickhouse import init_clickhouse_schema
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.main import app
    from backend.app.services import family_package_import as package_import
    from backend.app.services.clickhouse_interval_tracks import delete_interval_tracks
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
        assert result.completed, result.error
        family_uuid = (
            await session.execute(text("SELECT id::text FROM families WHERE family_id = :f"), {"f": family_id})
        ).scalar_one()

    out: dict = {}
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://e2e") as ac:
        ac.headers["Authorization"] = f"Bearer {await _harness.login_admin_token(ac)}"
        family = f"/api/families/{family_id}"

        async def read(when: str) -> None:
            out[when] = {
                "analysis": capture(await ac.get(f"{family}/pgt-analysis")),
                "region": capture(await ac.get(f"{family}/haplotypes", params={"chr": "1", "start": 1, "end": 2_000_000})),
                "genome": capture(await ac.get(f"{family}/haplotypes/batch", params={"chr": ["1"]})),
            }

        await read("imported")
        # The transport returns once the route's background task has run.
        saved = await ac.put(f"{family}/members/{names['MOTHER']}", json={"clinical_status": "unaffected"})
        assert saved.status_code == 200, saved.text
        await read("saved")
        await delete_interval_tracks(_harness.ASSEMBLY, family_uuid=family_uuid, track_type="haplotype")
        await read("deleted")
    return out


@pytest.fixture(scope="module")
def answers(tmp_path_factory, request) -> dict[str, dict]:
    """The answers to each read, by when it was made."""
    from backend.app.core.config import settings
    from backend.tests.e2e import _harness

    base = tmp_path_factory.mktemp("e2e_blocks_version")
    family_id = f"FAM_VERSION_{uuid4().hex[:8]}"
    root = base / family_id
    names = write_pgt_package(root, family_id)
    aunt = f"AUNT_{family_id}"
    with (root / "family.ped").open("a", encoding="utf-8") as ped:
        ped.write(f"{family_id}\t{aunt}\t0\t0\t2\t2\trelated_to={names['MOTHER']}\n")
    manifest = root / "manifest.yaml"
    link = f"  relationships:\n    relatives:\n      - {{member: {aunt}, related_to: {names['MOTHER']}}}\n"
    manifest.write_text(manifest.read_text(encoding="utf-8").replace("datasets:\n", f"{link}datasets:\n"), encoding="utf-8")
    mp = pytest.MonkeyPatch()
    mp.setattr(settings, "family_import_roots", [str(base)])
    request.addfinalizer(mp.undo)
    out = _harness.run_async(lambda: _collect(root, family_id, names))
    for when, read in out.items():
        for view, resp in read.items():
            assert resp["status"] == 200, (when, view, resp["text"][:2000])
            read[view] = resp["json"]
    return out


def _versions(read: dict) -> list[str]:
    return [read[view]["blocks_version"] for view in ("analysis", "region", "genome")]


def test_a_relative_of_unknown_degree_is_unread_until_the_precompute_has_run(answers) -> None:
    imported, saved = answers["imported"], answers["saved"]
    assert (imported["analysis"]["relatives_unread"], saved["analysis"]["relatives_unread"]) == (True, False)
    # The tracks and the analysis read the same blocks before and after, and the relative another way.
    assert len(set(_versions(imported))) == len(set(_versions(saved))) == 1
    assert _versions(imported) != _versions(saved)


def test_the_tracks_of_a_running_re_import_name_other_blocks_than_the_analysis_read_before(answers) -> None:
    saved, deleted = answers["saved"], answers["deleted"]
    assert any(sample["segments"] for sample in saved["region"]["samples"])
    assert not any(sample["segments"] for sample in deleted["region"]["samples"])
    # What Postgres records of the import does not tell.
    assert deleted["analysis"]["inputs"] == saved["analysis"]["inputs"]
    assert not set(_versions(saved)) & set(_versions(deleted))
