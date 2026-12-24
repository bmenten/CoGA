"""M4-B end-to-end: failure / degradation handling + job lifecycle (real stack).

Asserts the import behaves correctly under bad input and that the queue -> run ->
terminal-status worker path works (no existing test covers it). This suite
encodes the M4-A fail-clean hardening: an import that fails leaves no partial
family behind, and the job ends ``failed`` rather than a silent ``completed``.

Scenarios (each on a fresh family id so the shared dev DB stays clean):
  * manifest references a missing file -> validation fails, nothing created;
  * a malformed VCF body (passes validation, fails on import) -> failed + the
    freshly-created family shell is rolled back (the hardening);
  * a manifest that names a PED, which the import does not read -> validation fails;
  * idempotent re-import (overwrite) -> no row duplication, and nothing said of the reviews;
  * an overwrite with another genotype -> the reviewed variant is on the job's log, the clinical
    audit trail and the family's list (REQ-TRACE-030);
  * an overwrite that stops once it has removed the reviewed variant -> the next import says that
    what the stopped one changed is not known, and the family lists the variant as gone (REQ-TRACE-030);
  * job lifecycle: queue -> run -> terminal status (completed for a good package,
    failed for a malformed one, with no partial family).

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``e2e`` job sets it.
"""

from __future__ import annotations

import asyncio
import json

from pathlib import Path
from uuid import uuid4

import pytest

from backend.tests._kept_manifest import kept_manifest
from backend.tests.e2e._harness import ensure_postgres_schema

pytestmark = pytest.mark.integration

_MANIFEST = (
    "schema_version: 1\n"
    "family_id: {family_id}\n"
    "ped: family.ped\n"
    "datasets:\n"
    "  snv:\n"
    "    family_vcf: {snv_path}\n"
)
# {sample} is substituted per package — sample ids are globally unique, so reusing a
# literal "S1" across coexisting families would 409.
_GOOD_VCF = (
    "##fileformat=VCFv4.2\n"
    # The caller its header names: the callset is stored under its name.
    "##source=Clair3\n"
    '##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">\n'
    "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\t{sample}\n"
    "1\t100\t.\tA\tG\t60\tPASS\t.\tGT\t0/1\n"
)
# Passes validation (file exists, uncompressed .vcf needs no index; #CHROM lists the
# family sample) but raises on int(POS) during import -> dataset fails.
_MALFORMED_VCF = (
    "##fileformat=VCFv4.2\n"
    "##source=Clair3\n"
    "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\t{sample}\n"
    "1\tNOT_A_NUMBER\t.\tA\tG\t60\tPASS\t.\tGT\t0/1\n"
)
# Two variants — used to prove an atomic restore: after a failed overwrite the family's
# small-variant count must return to the pre-import value (1), not the overwrite's (2).
_TWO_VARIANT_VCF = (
    "##fileformat=VCFv4.2\n"
    "##source=Clair3\n"
    '##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">\n'
    "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\t{sample}\n"
    "1\t100\t.\tA\tG\t60\tPASS\t.\tGT\t0/1\n"
    "1\t200\t.\tC\tT\t60\tPASS\t.\tGT\t0/1\n"
)


def _write_pkg(
    root: Path,
    *,
    family_id: str,
    snv_body: str | None = _GOOD_VCF,
    snv_path: str = "snv/family.vcf",
) -> Path:
    """Write a minimal single-sample package. ``snv_body=None`` leaves the
    referenced VCF absent (missing-file case)."""
    root.mkdir(parents=True, exist_ok=True)
    sample = f"{family_id}_S1"  # globally-unique sample id
    (root / "family.ped").write_text(
        f"{family_id}\t{sample}\t0\t0\t1\t2\n", encoding="utf-8"
    )
    (root / "manifest.yaml").write_text(
        _MANIFEST.format(family_id=family_id, snv_path=snv_path), encoding="utf-8"
    )
    if snv_body is not None:
        snv_file = root / snv_path
        snv_file.parent.mkdir(parents=True, exist_ok=True)
        snv_file.write_text(snv_body.format(sample=sample), encoding="utf-8")
    return root


async def _collect(base: Path) -> dict:
    from sqlalchemy import text

    from backend.app.core.clickhouse import init_clickhouse_schema
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services import family_package_import as package_import
    from backend.app.services import family_package_jobs
    from backend.app.services.annotation_manifest_service import set_family_annotation_manifest
    from backend.app.services.clickhouse_variant_storage import (
        count_family_small_variants,
        ensure_clickhouse_variant_tables,
    )
    from backend.app.services.clickhouse_variant_ids import record_alleles
    from backend.app.services.reviewed_variant_changes import list_reviewed_variant_changes
    from backend.tests.e2e import _harness

    await ensure_postgres_schema()
    await init_clickhouse_schema()
    await ensure_clickhouse_variant_tables(_harness.ASSEMBLY)

    sm = get_postgres_sessionmaker()
    async with sm() as session:
        admin, project_id, _assembly_id = await _harness.ensure_e2e_project(session)

    async def family_uuid(fid: str) -> str | None:
        async with sm() as s:
            return (
                await s.execute(text("SELECT id::text FROM families WHERE family_id = :f"), {"f": fid})
            ).scalar_one_or_none()

    async def import_incomplete_flag(fid: str):
        async with sm() as s:
            return (
                await s.execute(
                    text("SELECT metadata -> 'import_incomplete' FROM families WHERE family_id = :f"),
                    {"f": fid},
                )
            ).scalar_one_or_none()

    async def stored_and_recorded_manifest(fu: str) -> list[list]:
        """The family's annotation manifest, and the one the clinical audit trail says was last made."""
        async with sm() as s:
            stored = await s.execute(
                text("SELECT source, modules FROM family_annotation_manifest WHERE family_id = CAST(:f AS uuid)"),
                {"f": fu},
            )
            recorded = await s.execute(
                text(
                    "SELECT after ->> 'source', after -> 'modules' FROM clinical_audit_events "
                    "WHERE family_id = CAST(:f AS uuid) AND action = 'annotation_manifest' "
                    "ORDER BY created_at DESC LIMIT 1"
                ),
                {"f": fu},
            )
            return [list(row) for row in (*stored.all(), *recorded.all())]

    async def run_import(root: Path, *, conflict_mode: str = "cancel", manifest_text: str | None = None):
        async with sm() as s:
            return await package_import.execute_family_package_import(
                s,
                folder_path=str(root),
                manifest_text=manifest_text if manifest_text is not None else kept_manifest(root),
                project_id=project_id,
                dry_run=False,
                user=admin,
                conflict_mode=conflict_mode,
            )

    out: dict = {}

    # --- missing file: validation fails, nothing created ---
    fid = f"FAM_MISS_{uuid4().hex[:8]}"
    res = await run_import(_write_pkg(base / fid, family_id=fid, snv_path="snv/does_not_exist.vcf", snv_body=None))
    out["missing_file"] = {
        "completed": res.completed,
        "error": res.error,
        "codes": [e.code for e in res.validation.errors],
        "family_exists": (await family_uuid(fid)) is not None,
    }

    # --- malformed VCF body: passes validation, fails on import -> fail-clean ---
    fid = f"FAM_BADVCF_{uuid4().hex[:8]}"
    res = await run_import(_write_pkg(base / fid, family_id=fid, snv_body=_MALFORMED_VCF))
    fu = await family_uuid(fid)
    out["malformed_vcf"] = {
        "completed": res.completed,
        "error": res.error,
        "statuses": {d.dataset_type: d.status for d in res.datasets},
        "family_exists": fu is not None,
    }

    # --- a manifest that names a PED, which the import does not read: validation fails ---
    fid = f"FAM_BADPED_{uuid4().hex[:8]}"
    root = _write_pkg(base / fid, family_id=fid)
    res = await run_import(root, manifest_text=json.dumps({**json.loads(kept_manifest(root)), "ped": "family.ped"}))
    out["bad_ped"] = {
        "completed": res.completed,
        "codes": [e.code for e in res.validation.errors],
        "family_exists": (await family_uuid(fid)) is not None,
    }

    # --- idempotent re-import (overwrite): no duplication ---
    fid = f"FAM_IDEM_{uuid4().hex[:8]}"
    root = _write_pkg(base / fid, family_id=fid, snv_body=_GOOD_VCF)
    res1 = await run_import(root, conflict_mode="cancel")
    fu = await family_uuid(fid)
    count1 = await count_family_small_variants(_harness.ASSEMBLY, fu, project_ids=[project_id]) if fu else 0
    async with sm() as s:
        await s.execute(
            text(
                "INSERT INTO small_variant_reviews (family_id, analysis, variant_id, alleles, tags, updated_by) "
                "VALUES (CAST(:f AS uuid), '', '1-100-A-G', :alleles, '[\"report\"]', 'reviewer')"
            ),
            {"f": fu, "alleles": record_alleles("1-100-A-G")},
        )
        await s.commit()

    async def changed_reviews() -> list[tuple[str, str, list[str]]]:
        async with sm() as s:
            listed = await list_reviewed_variant_changes(s, family_id=fid, user=admin)
        return [(change.variant_id, change.status, change.changes) for change in listed]

    res2 = await run_import(root, conflict_mode="overwrite")
    out["same_data_reviews"] = (await changed_reviews(), [line for line in res2.logs if "reviewed variant" in line])
    count2 = await count_family_small_variants(_harness.ASSEMBLY, fu, project_ids=[project_id]) if fu else 0
    out["idempotent"] = {
        "completed1": res1.completed,
        "completed2": res2.completed,
        "count1": count1,
        "count2": count2,
    }

    # --- an overwrite whose data differs, of a family with a reviewed variant ---
    changed_root = _write_pkg(base / f"{fid}_HOM", family_id=fid, snv_body=_GOOD_VCF.replace("0/1", "1/1"))
    res3 = await run_import(changed_root, conflict_mode="overwrite")
    out["changed_review"] = {
        "sample": f"{fid}_S1",
        "completed": res3.completed,
        "logged": [line for line in res3.logs if "reviewed variant" in line],
        "listed": await changed_reviews(),
    }

    # --- an overwrite that stops once its data is written, and the import after it ---
    from backend.app.services import family_package_import_datasets

    real_import_dataset = family_package_import_datasets._import_dataset

    async def _import_then_stop(*args, **kwargs):
        await real_import_dataset(*args, **kwargs)
        raise asyncio.CancelledError

    # Another variant in the reviewed one's place: the stopped import removes it.
    gone_root = _write_pkg(
        base / f"{fid}_GONE", family_id=fid, snv_body=_GOOD_VCF.replace("\t100\t", "\t150\t")
    )
    family_package_import_datasets._import_dataset = _import_then_stop
    try:
        await run_import(gone_root, conflict_mode="overwrite")
        stopped = False
    except asyncio.CancelledError:
        stopped = True
    finally:
        family_package_import_datasets._import_dataset = real_import_dataset
    res4 = await run_import(gone_root, conflict_mode="overwrite")
    out["review_after_a_stop"] = {
        "sample": f"{fid}_S1",
        "stopped": stopped,
        "completed": res4.completed,
        "logged": [line for line in res4.logs if "reviewed variant" in line],
        "listed": await changed_reviews(),
    }

    # --- failed OVERWRITE of a PRE-EXISTING family: atomic ClickHouse restore ---
    # Import 1 variant cleanly, then overwrite with a 2-variant package whose dataset
    # import raises *after* it has already replaced the family's small variants. Without
    # the snapshot/restore the family would be left with the overwrite's 2 variants + an
    # import_incomplete flag; with it the family is rolled back to its pre-import 1.
    fid = f"FAM_RESTORE_{uuid4().hex[:8]}"
    root_v1 = _write_pkg(base / fid, family_id=fid, snv_body=_GOOD_VCF)
    await run_import(root_v1, conflict_mode="cancel")
    fu = await family_uuid(fid)
    count_before = await count_family_small_variants(_harness.ASSEMBLY, fu, project_ids=[project_id]) if fu else 0
    root_v2 = _write_pkg(base / f"{fid}_v2", family_id=fid, snv_body=_TWO_VARIANT_VCF)

    async def _import_then_fail(*args, **kwargs):
        # Let the dataset actually import (overwriting the family's ClickHouse rows),
        # then raise to simulate a mid-import failure of a later step.
        await real_import_dataset(*args, **kwargs)
        raise RuntimeError("injected failure after dataset import")

    async def _import_then_replace_the_manifest_and_fail(*args, **kwargs):
        # An admin replaces the family's annotation manifest while the import runs.
        await real_import_dataset(*args, **kwargs)
        async with sm() as s:
            await set_family_annotation_manifest(s, family_id=fid, user=admin, modules={"vep": {"version": "112"}})
        raise RuntimeError("injected failure after dataset import")

    family_package_import_datasets._import_dataset = _import_then_replace_the_manifest_and_fail
    try:
        res_restore = await run_import(root_v2, conflict_mode="overwrite")
    finally:
        family_package_import_datasets._import_dataset = real_import_dataset
    count_after = await count_family_small_variants(_harness.ASSEMBLY, fu, project_ids=[project_id]) if fu else 0
    out["restore"] = {
        "completed": res_restore.completed,
        "error": res_restore.error,
        "count_before": count_before,
        "count_after": count_after,
        "flag": await import_incomplete_flag(fid),
        "manifest": await stored_and_recorded_manifest(fu),
    }

    # --- restore itself fails -> fall back to the import_incomplete flag ---
    fid = f"FAM_RESTOREFB_{uuid4().hex[:8]}"
    root_v1 = _write_pkg(base / fid, family_id=fid, snv_body=_GOOD_VCF)
    await run_import(root_v1, conflict_mode="cancel")
    fu = await family_uuid(fid)
    root_v2 = _write_pkg(base / f"{fid}_v2", family_id=fid, snv_body=_TWO_VARIANT_VCF)

    real_restore = family_package_import_datasets.restore_family_clickhouse_state

    async def _failing_restore(*args, **kwargs):
        raise RuntimeError("injected restore failure")

    family_package_import_datasets._import_dataset = _import_then_fail
    family_package_import_datasets.restore_family_clickhouse_state = _failing_restore
    try:
        res_fallback = await run_import(root_v2, conflict_mode="overwrite")
    finally:
        family_package_import_datasets._import_dataset = real_import_dataset
        family_package_import_datasets.restore_family_clickhouse_state = real_restore
    out["restore_fallback"] = {
        "completed": res_fallback.completed,
        "flag": await import_incomplete_flag(fid),
    }

    # --- Postgres snapshot/restore of the loop-modified tables ---
    # Create a real family, seed a loop-modified table + a samples.metadata marker, snapshot,
    # then mutate both (delete/insert a different row; change the marker) and restore — the
    # mutation must be gone and the original state (row + marker) back, proving the
    # DELETE + jsonb_populate_recordset reinsert and the samples.metadata UPDATE round-trip.
    from backend.app.services.hpo_service import PhenotypeImport
    from backend.app.services.postgres_family_snapshot import (
        restore_family_postgres_state,
        snapshot_family_postgres_state,
    )

    fid = f"FAM_PGSNAP_{uuid4().hex[:8]}"
    await run_import(_write_pkg(base / fid, family_id=fid, snv_body=_GOOD_VCF), conflict_mode="cancel")
    fu = await family_uuid(fid)
    async with sm() as s:
        sid = (
            await s.execute(
                text("SELECT id::text FROM samples WHERE family_id = CAST(:f AS uuid) LIMIT 1"), {"f": fu}
            )
        ).scalar_one()
        await s.execute(
            text(
                "INSERT INTO sample_interval_track_sources "
                "(sample_id, family_id, track_type, source, filename, row_count) "
                "VALUES (CAST(:sid AS uuid), CAST(:fid AS uuid), 'coverage', 'orig', 'orig.bed', 7)"
            ),
            {"sid": sid, "fid": fu},
        )
        await s.execute(
            text(
                "UPDATE samples SET metadata = jsonb_set(COALESCE(metadata, '{}'::jsonb), "
                "'{pg_snap_marker}', '\"original\"'::jsonb) WHERE id = CAST(:sid AS uuid)"
            ),
            {"sid": sid},
        )
        # A families.metadata key the dataset loop writes (the PGT pipeline's family QC).
        await s.execute(
            text(
                "UPDATE families SET metadata = COALESCE(metadata, '{}'::jsonb) || "
                "'{\"pipeline_qc\": {\"marker\": \"original\"}}'::jsonb WHERE id = CAST(:fid AS uuid)"
            ),
            {"fid": fu},
        )
        await s.commit()

    async with sm() as s:
        pg_snap = await snapshot_family_postgres_state(s, fu)

    async with sm() as s:  # mutate as a failed overwrite would
        await s.execute(
            text("DELETE FROM sample_interval_track_sources WHERE family_id = CAST(:fid AS uuid)"), {"fid": fu}
        )
        await s.execute(
            text(
                "INSERT INTO sample_interval_track_sources "
                "(sample_id, family_id, track_type, source, filename, row_count) "
                "VALUES (CAST(:sid AS uuid), CAST(:fid AS uuid), 'segments', 'mutated', 'new.bed', 99)"
            ),
            {"sid": sid, "fid": fu},
        )
        await s.execute(
            text(
                "UPDATE samples SET metadata = jsonb_set(metadata, '{pg_snap_marker}', '\"mutated\"'::jsonb) "
                "WHERE id = CAST(:sid AS uuid)"
            ),
            {"sid": sid},
        )
        # The overwrite rewrote one loop key, added another, and touched a key outside the
        # loop's (registration's), which the restore must leave alone.
        await s.execute(
            text(
                "UPDATE families SET metadata = metadata || "
                "'{\"pipeline_qc\": {\"marker\": \"mutated\"}, "
                "\"pipeline_haplotype_origin\": {\"parent\": \"M\"}, "
                "\"registration_marker\": \"refreshed\"}'::jsonb WHERE id = CAST(:fid AS uuid)"
            ),
            {"fid": fu},
        )
        await s.commit()

    async with sm() as s:
        # The import a restore puts the family back for: it names the phenotypes the restore
        # changes on the audit trail (none here; test_e2e_imported_phenotypes_audited.py).
        await restore_family_postgres_state(
            s,
            pg_snap,
            family_identifier=fid,
            phenotype_import=PhenotypeImport(user=admin, via="package_import", source=str(base / fid)),
        )

    async with sm() as s:
        rows = (
            await s.execute(
                text(
                    "SELECT source, filename, row_count FROM sample_interval_track_sources "
                    "WHERE family_id = CAST(:fid AS uuid) ORDER BY source"
                ),
                {"fid": fu},
            )
        ).all()
        marker = (
            await s.execute(
                text("SELECT metadata ->> 'pg_snap_marker' FROM samples WHERE id = CAST(:sid AS uuid)"),
                {"sid": sid},
            )
        ).scalar_one()
        family_keys = (
            await s.execute(
                text(
                    "SELECT metadata -> 'pipeline_qc' ->> 'marker', (metadata -> 'pipeline_haplotype_origin') IS NOT NULL, "
                    "metadata ->> 'registration_marker' FROM families WHERE id = CAST(:fid AS uuid)"
                ),
                {"fid": fu},
            )
        ).one()
    out["pg_restore"] = {
        "sources": [list(r) for r in rows],
        "marker": marker,
        "family_keys": list(family_keys),
    }

    # --- job lifecycle: queue -> claim -> run -> terminal status (mirrors the worker) ---
    async def lifecycle(root: Path) -> dict:
        async with sm() as s:
            job = await family_package_jobs.queue_family_import_job(
                s,
                folder_path=str(root),
                manifest_text=kept_manifest(root),
                project_id=project_id,
                dry_run=False,
                requested_by=admin,
                conflict_mode="cancel",
            )
            await s.commit()
            job_id = job.id
        # claim_next picks the oldest queued/stale job and sets worker_id (run's
        # fencing requires it). Drain (running each) until our job is processed; any
        # stale jobs from prior runs point at gone paths and fail fast, harmlessly.
        worker_id = f"e2e-{uuid4().hex[:8]}"
        for _ in range(50):
            async with sm() as s:
                claimed = await package_import.claim_next_family_import_job(s, worker_id=worker_id)
            if claimed is None:
                break
            await package_import.run_family_import_job(job_id=claimed["id"], worker_id=worker_id)
            if claimed["id"] == job_id:
                break
        async with sm() as s:
            row = await family_package_jobs.get_family_import_job(s, job_id=job_id, user=admin)
        return {"status": row.status, "error": row.error, "completed_at": row.completed_at is not None}

    fid = f"FAM_JOB_OK_{uuid4().hex[:8]}"
    out["lifecycle_ok"] = await lifecycle(_write_pkg(base / fid, family_id=fid, snv_body=_GOOD_VCF))

    fid = f"FAM_JOB_FAIL_{uuid4().hex[:8]}"
    out["lifecycle_fail"] = await lifecycle(_write_pkg(base / fid, family_id=fid, snv_body=_MALFORMED_VCF))
    out["lifecycle_fail"]["family_exists"] = (await family_uuid(fid)) is not None

    return out


@pytest.fixture(scope="module")
def results(tmp_path_factory, request) -> dict:
    from backend.app.core.config import settings
    from backend.tests.e2e import _harness

    base = tmp_path_factory.mktemp("e2e_failure")

    mp = pytest.MonkeyPatch()
    mp.setattr(settings, "family_import_roots", [str(base)])
    request.addfinalizer(mp.undo)

    return _harness.run_async(lambda: _collect(base))


# --------------------------------------------------------------------------- validation


def test_missing_file_fails_validation_with_no_partial_state(results):
    r = results["missing_file"]
    assert r["completed"] is False, r
    assert r["error"] == "Package validation failed", r
    assert "dataset_file_missing" in r["codes"], r
    assert r["family_exists"] is False, r


def test_a_manifest_naming_a_ped_fails_validation(results):
    r = results["bad_ped"]
    assert r["completed"] is False, r
    assert "manifest_names_a_ped" in r["codes"], r
    assert r["family_exists"] is False, r


# ---------------------------------------------------------------- malformed VCF (hardening)


def test_malformed_vcf_fails_clean(results):
    r = results["malformed_vcf"]
    # Fail-clean: a dataset that fails on import fails the whole job...
    assert r["completed"] is False, r
    assert r["error"] and "snv" in r["error"], r
    assert r["statuses"].get("snv") == "failed", r
    # ...and the freshly-created family shell is rolled back (no partial ingestion).
    assert r["family_exists"] is False, r


# --------------------------------------------------------------------------- idempotency


def test_reimport_overwrite_does_not_duplicate(results):
    r = results["idempotent"]
    assert r["completed1"] is True and r["completed2"] is True, r
    assert r["count1"] == 1, r
    assert r["count2"] == r["count1"], r


def test_an_overwrite_names_the_reviewed_variants_it_changed(results):
    assert results["same_data_reviews"] == ([], [])
    r = results["changed_review"]
    assert r["completed"] is True, r
    assert r["logged"] == [
        "The overwrite changed the data of reviewed variants (1). The family's page lists each whose data "
        "differs from the data before the first overwrite that changed it since its review was saved."
    ], r
    assert r["listed"] == [("1-100-A-G", "changed", [f"clair3: {r['sample']} 0/1 → 1/1"])], r


def test_a_reviewed_variant_an_overwrite_that_stopped_removed_is_listed_as_gone(results):
    # The next import's own copy holds what the stopped one wrote: it finds no row of the variant.
    r = results["review_after_a_stop"]
    assert (r["stopped"], r["completed"]) == (True, True), r
    assert r["logged"] == [
        "An earlier import of the family stopped before it ended: what it changed in the reviewed "
        "variants (1) is not known. The family's page lists each whose data differs now, or cannot be compared."
    ], r
    # The overwrite before the one that stopped had been compared: the review was saved on 0/1.
    assert r["listed"] == [("1-100-A-G", "gone", [f"clair3: no longer called (was {r['sample']} 0/1)"])], r


# ------------------------------------------------------------------ import atomicity


def test_failed_overwrite_restores_pre_import_state(results):
    r = results["restore"]
    # The overwrite failed, so the job still reports failure...
    assert r["completed"] is False, r
    assert r["error"], r
    # ...but the family's variant data was atomically rolled back to the pre-import
    # value (1), NOT left at the overwrite's 2, and no incompleteness flag remains.
    assert r["count_before"] == 1, r
    assert r["count_after"] == r["count_before"], r
    assert r["flag"] is None, r


def test_a_restore_keeps_the_manifest_an_admin_replaced_during_the_import(results):
    replaced = ["manual", {"vep": {"version": "112"}}]
    assert results["restore"]["manifest"] == [replaced, replaced]


def test_restore_failure_falls_back_to_incomplete_flag(results):
    r = results["restore_fallback"]
    # When the snapshot restore itself fails, the family is flagged import-incomplete
    # (the conservative fallback) rather than silently left in a half-overwritten state.
    assert r["completed"] is False, r
    assert r["flag"] is not None, r
    # The flag names the dataset whose rows the overwrite had replaced.
    assert r["flag"]["failed_datasets"] == ["snv"], r


def test_postgres_snapshot_restore_reverts_loop_tables(results):
    r = results["pg_restore"]
    # The mutated 'segments/mutated' row is gone and the original 'coverage/orig' row is
    # back verbatim (row_count 7), and samples.metadata reverted from 'mutated' to 'original'.
    assert r["sources"] == [["orig", "orig.bed", 7]], r
    assert r["marker"] == "original", r
    # The loop's families.metadata keys are back (a key the family lacked is gone again);
    # a key outside them keeps what registration wrote.
    assert r["family_keys"] == ["original", False, "refreshed"], r


# ------------------------------------------------------------------------- job lifecycle


def test_job_lifecycle_good_package_completes(results):
    r = results["lifecycle_ok"]
    assert r["status"] == "completed", r
    assert r["completed_at"] is True, r


def test_job_lifecycle_malformed_package_fails_clean(results):
    r = results["lifecycle_fail"]
    assert r["status"] == "failed", r
    assert r["error"], r
    assert r["completed_at"] is True, r
    assert r["family_exists"] is False, r
