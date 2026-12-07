"""A family in no project loses its ClickHouse data with it, E2E.

A family linked to no project keeps its small and structural variant rows under the
``unassigned`` project, on the assembly they were imported on, which no project of the family
names; its interval tracks stay on the assembly their Postgres records name. Every path that
removes a family's ClickHouse data finds those assemblies all the same
(``family_project_variants.family_clickhouse_assemblies``).

Four trios (new family ids each run) go through the PED, small-variant, structural-variant and
BED upload routes into the e2e project, and are then saved with no project, through the real
API, Postgres and ClickHouse:

* a structure change that clears the family's genomic data reports its variants beforehand
  and leaves none of its small variants, SVs or interval tracks in ClickHouse;
* a PED upload that replaces the family leaves none of the replaced family's;
* the admin delete of the family leaves none;
* the admin delete of a sample removes its track and its calls from the family's rows.

Everything runs in ONE event loop, with an in-process ``httpx.ASGITransport`` client (see
test_e2e_api_contract.py for why). Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the
CI ``e2e`` job sets it. The values are synthetic.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

from backend.tests.e2e._harness import ensure_postgres_schema
from backend.tests.e2e._trio_uploads import DEL_30000, SNIFFLES_HEADER, TRIO_VCF_HEADER, trio_calls

pytestmark = pytest.mark.integration

_COVERAGE_BED = b"1\t0\t1000\tbin1\t31.0\n1\t1000\t2000\tbin2\t29.5\n"


async def _clickhouse_rows(family_uuid: str, sample_uuid: str | None = None) -> dict[str, Any]:
    """What ClickHouse holds of the family under any project: its small and structural
    variants, its coverage rows (of ``sample_uuid`` alone when given), and the samples its SV
    calls name."""
    from backend.app.services.clickhouse_interval_tracks import count_interval_track_rows
    from backend.app.services.clickhouse_variant_storage import (
        count_family_small_variants,
        count_family_structural_variants,
        fetch_family_structural_variant_rows,
    )
    from backend.tests.e2e import _harness

    return {
        "small": await count_family_small_variants(_harness.ASSEMBLY, family_uuid),
        "structural": await count_family_structural_variants(_harness.ASSEMBLY, family_uuid),
        "coverage": await count_interval_track_rows(
            _harness.ASSEMBLY, family_uuid=family_uuid, sample_uuid=sample_uuid, track_type="coverage"
        ),
        "sv_samples": sorted(
            {
                call.sample
                for row in await fetch_family_structural_variant_rows(_harness.ASSEMBLY, family_uuid)
                for call in row.record.calls
            }
        ),
    }


async def _exercise(run_id: str) -> dict[str, Any]:
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy import text

    from backend.app.core.clickhouse import init_clickhouse_schema
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.main import app
    from backend.app.services.clickhouse_variant_storage import ensure_clickhouse_variant_tables
    from backend.tests.e2e import _harness

    await ensure_postgres_schema()
    await init_clickhouse_schema()
    await ensure_clickhouse_variant_tables(_harness.ASSEMBLY)
    sessionmaker = get_postgres_sessionmaker()
    async with sessionmaker() as session:
        _admin, project_id, _assembly_id = await _harness.ensure_e2e_project(session)

    async def uuid_of(table: str, column: str, value: str) -> str:
        async with sessionmaker() as session:
            return str(
                (await session.execute(text(f"SELECT id::text FROM {table} WHERE {column} = :v"), {"v": value})).scalar_one()
            )

    def ped_of(family_id: str, names: dict[str, str]) -> bytes:
        return (
            f"{family_id}\t{names['father']}\t0\t0\t1\t1\n"
            f"{family_id}\t{names['mother']}\t0\t0\t2\t1\n"
            f"{family_id}\t{names['child']}\t{names['father']}\t{names['mother']}\t2\t2\n"
        ).encode()

    out: dict[str, Any] = {}
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://e2e") as ac:
        ac.headers["Authorization"] = f"Bearer {await _harness.login_admin_token(ac)}"

        async def family_in_no_project(case: str) -> dict[str, Any]:
            """A trio with small variants, the child's SV and the child's coverage track, then
            saved with no project."""
            family_id = f"NOPROJ_{case.upper()}_{run_id}"
            names = {role: f"{role.upper()}_{family_id}" for role in ("father", "mother", "child")}
            statuses = [
                (
                    await ac.post(
                        "/api/ped/upload",
                        params={"project_id": project_id, "overwrite": "false"},
                        files={"file": (f"{family_id}.ped", ped_of(family_id, names), "text/plain")},
                    )
                ).status_code,
                (
                    await ac.post(
                        f"/api/families/{family_id}/small-variants/upload",
                        params={"overwrite": "false", "source_format": "clair3"},
                        files={
                            "file": (
                                f"{family_id}.vcf",
                                (TRIO_VCF_HEADER.format(**names) + trio_calls(4)).encode(),
                                "text/plain",
                            )
                        },
                    )
                ).status_code,
                (
                    await ac.post(
                        f"/api/structural-variants/upload/{names['child']}",
                        params={"overwrite": "false", "source_format": "sniffles"},
                        files={"file": ("child.sniffles.vcf", (SNIFFLES_HEADER + DEL_30000.format(gt="0/1")).encode(), "text/plain")},
                    )
                ).status_code,
                (
                    await ac.post(
                        f"/api/bed/upload/{names['child']}/coverage",
                        params={"overwrite": "true", "content": "read_depth"},
                        files={"file": ("coverage.bed", _COVERAGE_BED, "text/plain")},
                    )
                ).status_code,
                (await ac.put(f"/api/admin/families/{family_id}/projects", json={"project_ids": []})).status_code,
            ]
            family_uuid = await uuid_of("families", "family_id", family_id)
            child_uuid = await uuid_of("samples", "sample_id", names["child"])
            return {
                "family_id": family_id,
                "names": names,
                "family_uuid": family_uuid,
                "child_uuid": child_uuid,
                "statuses": statuses,
                "before": await _clickhouse_rows(family_uuid),
            }

        cleared = await family_in_no_project("clear")
        response = await ac.put(
            f"/api/families/{cleared['family_id']}/structure",
            json={"clear_existing_genomic_data": True, "change_reason": "e2e clear of a family in no project"},
        )
        cleared.update(response=response.status_code, json=response.json(), after=await _clickhouse_rows(cleared["family_uuid"]))
        out["clear"] = cleared

        replaced = await family_in_no_project("replace")
        response = await ac.post(
            "/api/ped/upload",
            params={"project_id": project_id, "overwrite": "true"},
            files={"file": (f"{replaced['family_id']}.ped", ped_of(replaced["family_id"], replaced["names"]), "text/plain")},
        )
        replaced.update(response=response.status_code, text=response.text, after=await _clickhouse_rows(replaced["family_uuid"]))
        out["replace"] = replaced

        deleted = await family_in_no_project("delete")
        response = await ac.request(
            "DELETE",
            f"/api/admin/families/{deleted['family_id']}",
            params={"confirm": "true"},
            json={"reason": "e2e delete of a family in no project"},
        )
        deleted.update(response=response.status_code, text=response.text, after=await _clickhouse_rows(deleted["family_uuid"]))
        out["delete"] = deleted

        sample = await family_in_no_project("sample")
        response = await ac.delete(f"/api/admin/samples/{sample['names']['child']}", params={"confirm": "true"})
        sample.update(
            response=response.status_code,
            text=response.text,
            after=await _clickhouse_rows(sample["family_uuid"]),
            child_after=await _clickhouse_rows(sample["family_uuid"], sample["child_uuid"]),
        )
        out["sample"] = sample
    return out


@pytest.fixture(scope="module")
def run(tmp_path_factory) -> dict[str, Any]:
    from backend.app.services import raw_import_files_pg
    from backend.tests.e2e import _harness

    mp = pytest.MonkeyPatch()
    # The uploads keep a managed copy of each file; keep it out of the repository's data/.
    mp.setattr(raw_import_files_pg, "DATA_DIR", tmp_path_factory.mktemp("family_in_no_project"))
    try:
        return _harness.run_async(lambda: _exercise(uuid4().hex[:8].upper()))
    finally:
        mp.undo()


def _held_its_data(case: dict[str, Any]) -> None:
    assert case["statuses"] == [200] * 5, case["statuses"]
    before = case["before"]
    assert (before["small"], before["structural"], before["coverage"]) == (4, 1, 2), before


def test_a_structure_change_that_clears_the_data_reports_and_deletes_it(run) -> None:
    cleared = run["clear"]
    _held_its_data(cleared)
    assert cleared["response"] == 200, cleared["json"]
    counts = cleared["json"]["data_counts"]
    assert (counts["small_variants"], counts["structural_variants"], counts["coverage"]) == (4, 1, 2)
    assert cleared["after"] == {"small": 0, "structural": 0, "coverage": 0, "sv_samples": []}


def test_a_ped_upload_that_replaces_the_family_deletes_its_data(run) -> None:
    replaced = run["replace"]
    _held_its_data(replaced)
    assert replaced["response"] == 200, replaced["text"]
    assert replaced["after"] == {"small": 0, "structural": 0, "coverage": 0, "sv_samples": []}


def test_the_admin_delete_of_the_family_deletes_its_data(run) -> None:
    deleted = run["delete"]
    _held_its_data(deleted)
    assert deleted["response"] == 200, deleted["text"]
    assert deleted["after"] == {"small": 0, "structural": 0, "coverage": 0, "sv_samples": []}


def test_the_admin_delete_of_a_sample_removes_its_track_and_calls(run) -> None:
    sample = run["sample"]
    _held_its_data(sample)
    assert sample["response"] == 200, sample["text"]
    assert sample["child_after"]["coverage"] == 0
    assert sample["names"]["child"] not in sample["after"]["sv_samples"]
