"""Replacing a family's annotation manifest is on the family's hash chain (real Postgres).

The manifest row is overwritten in place and every later sign-out freezes it into the
signed report, so an admin's replacement must leave a clinical audit event with the
manifest it replaced and the one it wrote. Against real Postgres this proves that:
- the REAL writers (the VCF-header import path, then ``set_family_annotation_manifest``)
  put the replacement on the family's chain after the events already there, and
  ``verify_clinical_audit_chain`` still accepts the chain (JSONB round-trip included);
- the overwrite and its event share one transaction: when the event cannot be written,
  the manifest is not replaced;
- a failed import's restore keeps a replacement made while the import ran.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
Admin gating and the event's content are unit-tested in ``test_annotation_manifest.py``
and ``test_admin_route_gating.py``.
"""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.tests.integration._datastores import (
    admin_account,
    backend_pid,
    fresh_family,
    run_closing_stores,
    wait_until_blocked,
)

pytestmark = pytest.mark.integration


async def _events(session, label: str) -> list[dict]:
    rows = (
        await session.execute(
            text(
                "SELECT action, actor, actor_id::text AS actor_id, before, after "
                "FROM clinical_audit_events WHERE family_identifier = :f "
                "ORDER BY created_at ASC, id ASC"
            ),
            {"f": label},
        )
    ).mappings().all()
    return [dict(row) for row in rows]


async def _stored_manifest(session, family_uuid: str, analysis: str = "unspecified") -> dict:
    """The family's manifest row of one analysis (of none, ``unspecified``, by default)."""
    row = (
        await session.execute(
            text(
                "SELECT source, modules FROM family_annotation_manifest "
                "WHERE family_id = CAST(:f AS uuid) AND analysis_type = :a"
            ),
            {"f": family_uuid, "a": analysis},
        )
    ).mappings().one()
    return dict(row)


def test_a_manifest_replacement_is_chained_and_atomic(monkeypatch) -> None:
    from backend.app.core.postgres import (
        close_postgres_engine,
        get_postgres_sessionmaker,
        init_postgres_schema,
    )
    from backend.app.services import annotation_manifest_service as ams
    from backend.app.services.clinical_audit_service import (
        record_clinical_event,
        verify_clinical_audit_chain,
    )

    imported = {"vep": {"version": "110"}, "gnomad": {"version": "4.1"}}
    # Floats included: the chain must survive their JSONB round-trip.
    replacement = {
        "vep": {"version": "112", "cache": "112_GRCh38"},
        "gnomad": {"version": "4.1", "af_threshold": 0.01},
        "clinvar": "2026-09",
    }

    async def _run() -> None:
        try:
            await init_postgres_schema()
            sm = get_postgres_sessionmaker()
            label = f"manifest-{uuid4()}"
            async with sm() as s:
                family_uuid = await fresh_family(s, label)
                admin = await admin_account(s, f"manifest-admin-{uuid4()}")
                # A classification already on the family's chain.
                await record_clinical_event(
                    s, family_uuid=family_uuid, family_identifier=label,
                    variant_id="1-100-A-G", actor="alice", actor_id=None,
                    action="classification", summary="event 0", metadata={},
                )
                await s.commit()
                # The import's provenance, written by the real VCF-header path.
                await ams.merge_vcf_header_provenance(
                    s, family_uuid=family_uuid, assembly_id=None, modules=imported, analysis="unspecified", modality="snv"
                )
                await s.commit()

            async with sm() as s:
                out = await ams.set_family_annotation_manifest(
                    s, family_id=label, user=admin, modules=replacement
                )
            [manifest] = out["analyses"]
            assert manifest["source"] == "manual" and manifest["analysis_type"] is None
            assert {m["key"]: m["version"] for m in manifest["modules"] if m["layer"] == "pipeline"} == {
                "vep": "112", "gnomad": "4.1", "clinvar": "2026-09",
            }

            async with sm() as s:
                events = await _events(s, label)
                assert [e["action"] for e in events] == ["classification", "annotation_manifest"]
                event = events[-1]
                assert (event["actor"], event["actor_id"]) == (admin.username, admin.id)
                assert event["before"]["source"] == "vcf_header"
                assert event["before"]["recorded_by"] == "import (vcf_header)"
                assert {k: v["version"] for k, v in event["before"]["modules"].items()} == {
                    "vep": "110", "gnomad": "4.1",
                }
                assert event["after"] == {"analysis_type": None, "source": "manual", "modules": replacement}
                chain = await verify_clinical_audit_chain(s, label)
                assert chain.verified and chain.rows_checked == 2, chain
                stored = await _stored_manifest(s, family_uuid)
                assert stored == {"source": "manual", "modules": replacement}

            # The event cannot be written -> the manifest is not replaced either.
            async def _failing_event(*args, **kwargs):
                raise RuntimeError("clinical audit unavailable")

            monkeypatch.setattr(ams, "record_clinical_event", _failing_event)
            with pytest.raises(RuntimeError, match="clinical audit unavailable"):
                async with sm() as s:
                    await ams.set_family_annotation_manifest(
                        s, family_id=label, user=admin, modules={"vep": {"version": "999"}}
                    )
            monkeypatch.undo()

            async with sm() as s:
                assert await _stored_manifest(s, family_uuid) == {
                    "source": "manual", "modules": replacement,
                }
                assert len(await _events(s, label)) == 2
                assert (await verify_clinical_audit_chain(s, label)).verified
        finally:
            await close_postgres_engine()

    asyncio.run(_run())


# --- an import and a replacement of the same family take turns ---


async def _finish(*tasks) -> None:
    for task in tasks:
        if task is not None and not task.done():
            task.cancel()
    await asyncio.gather(*(t for t in tasks if t is not None), return_exceptions=True)


def test_an_import_cannot_overwrite_a_replacement_in_flight(monkeypatch) -> None:
    from backend.app.core.postgres import (
        close_postgres_engine,
        get_postgres_sessionmaker,
        init_postgres_schema,
    )
    from backend.app.services import annotation_manifest_service as ams

    replacement = {"vep": {"version": "112"}}

    async def _run() -> None:
        paused, release = asyncio.Event(), asyncio.Event()
        replace_task = import_task = None
        try:
            await init_postgres_schema()
            sm = get_postgres_sessionmaker()
            label = f"manifest-race-a-{uuid4()}"
            async with sm() as s:
                family_uuid = await fresh_family(s, label)
                admin = await admin_account(s, f"manifest-admin-{uuid4()}")
                await ams.merge_vcf_header_provenance(
                    s, family_uuid=family_uuid, assembly_id=None,
                    modules={"vep": {"version": "110"}}, analysis="unspecified", modality="snv",
                )
                await s.commit()

            # Hold the replacement after its overwrite and before its commit.
            real_record = ams.record_clinical_event

            async def _paused_record(*args, **kwargs):
                paused.set()
                await release.wait()
                await real_record(*args, **kwargs)

            monkeypatch.setattr(ams, "record_clinical_event", _paused_record)

            async def _replace() -> None:
                async with sm() as s:
                    await ams.set_family_annotation_manifest(
                        s, family_id=label, user=admin, modules=replacement
                    )

            replace_task = asyncio.create_task(_replace())
            await asyncio.wait_for(paused.wait(), timeout=10)

            # An import of the same family starts while the replacement is in flight.
            async with sm() as imp:
                pid = await backend_pid(imp)
                import_task = asyncio.create_task(
                    ams.merge_vcf_header_provenance(
                        imp, family_uuid=family_uuid, assembly_id=None,
                        modules={"vep": {"version": "111"}}, analysis="unspecified", modality="snv",
                    )
                )
                await wait_until_blocked(sm, pid)
                release.set()
                await asyncio.wait_for(replace_task, timeout=10)
                await asyncio.wait_for(import_task, timeout=10)
                await imp.commit()

            # The import waited, then found the manual manifest and left it alone.
            async with sm() as s:
                assert await _stored_manifest(s, family_uuid) == {
                    "source": "manual", "modules": replacement,
                }
        finally:
            release.set()
            await _finish(replace_task, import_task)
            await close_postgres_engine()

    asyncio.run(_run())


def test_a_replacement_waits_for_an_import_in_flight_and_records_it_as_the_prior() -> None:
    from backend.app.core.postgres import (
        close_postgres_engine,
        get_postgres_sessionmaker,
        init_postgres_schema,
    )
    from backend.app.services import annotation_manifest_service as ams

    async def _run() -> None:
        replace_task = None
        try:
            await init_postgres_schema()
            sm = get_postgres_sessionmaker()
            label = f"manifest-race-b-{uuid4()}"
            async with sm() as s:
                family_uuid = await fresh_family(s, label)
                admin = await admin_account(s, f"manifest-admin-{uuid4()}")
                await ams.merge_vcf_header_provenance(
                    s, family_uuid=family_uuid, assembly_id=None,
                    modules={"vep": {"version": "110"}}, analysis="unspecified", modality="snv",
                )
                await s.commit()

            started = asyncio.Event()
            replacer: dict[str, int] = {}

            async def _replace() -> None:
                async with sm() as s:
                    replacer["pid"] = await backend_pid(s)
                    started.set()
                    await ams.set_family_annotation_manifest(
                        s, family_id=label, user=admin, modules={"vep": {"version": "112"}}
                    )

            async with sm() as imp:
                # An import has merged its versions but not committed yet.
                await ams.merge_vcf_header_provenance(
                    imp, family_uuid=family_uuid, assembly_id=None,
                    modules={"vep": {"version": "111"}}, analysis="unspecified", modality="snv",
                )
                replace_task = asyncio.create_task(_replace())
                await asyncio.wait_for(started.wait(), timeout=10)
                await wait_until_blocked(sm, replacer["pid"])
                await imp.commit()
            await asyncio.wait_for(replace_task, timeout=10)

            # The replacement read the manifest the import committed as its prior.
            async with sm() as s:
                event = (await _events(s, label))[-1]
                assert event["action"] == "annotation_manifest"
                assert event["before"]["modules"]["vep"]["version"] == "111"
                assert event["before"]["source"] == "vcf_header"
        finally:
            await _finish(replace_task)
            await close_postgres_engine()

    asyncio.run(_run())


# --- one manifest per analysis ---


def test_each_analysis_keeps_its_own_manifest() -> None:
    # A family sequenced short-read and then long-read: the long-read import writes its own
    # analysis's row and leaves the short-read one's; a replacement of one analysis's manifest
    # leaves the other's.
    import json

    from backend.app.core.postgres import (
        close_postgres_engine,
        get_postgres_sessionmaker,
        init_postgres_schema,
    )
    from backend.app.services import annotation_manifest_service as ams

    async def _run() -> None:
        try:
            await init_postgres_schema()
            sm = get_postgres_sessionmaker()
            label = f"manifest-analyses-{uuid4()}"
            async with sm() as s:
                family_uuid = await fresh_family(s, label)
                admin = await admin_account(s, f"manifest-admin-{uuid4()}")
                await s.execute(
                    text("UPDATE families SET metadata = CAST(:m AS jsonb) WHERE id = CAST(:f AS uuid)"),
                    {"f": family_uuid, "m": json.dumps({"analyses": ["long_read_wgs", "short_read_wgs"]})},
                )
                await ams.merge_vcf_header_provenance(
                    s, family_uuid=family_uuid, assembly_id=None,
                    modules={"vep": {"version": "110"}, "gatk": {"version": "4.5.0.0"}},
                    analysis="short_read_wgs", modality="snv",
                )
                await s.commit()
            async with sm() as s:
                await ams.merge_vcf_header_provenance(
                    s, family_uuid=family_uuid, assembly_id=None,
                    modules={"vep": {"version": "112"}, "deepvariant": {"version": "1.6.1"}},
                    analysis="long_read_wgs", modality="snv",
                )
                await s.commit()

            async with sm() as s:
                short_read = await _stored_manifest(s, family_uuid, "short_read_wgs")
                long_read = await _stored_manifest(s, family_uuid, "long_read_wgs")
                assert {k: v["version"] for k, v in short_read["modules"].items()} == {"vep": "110", "gatk": "4.5.0.0"}
                assert {k: v["version"] for k, v in long_read["modules"].items()} == {"vep": "112", "deepvariant": "1.6.1"}

            # A replacement must name the analysis of a family of several, and replaces its alone.
            async with sm() as s:
                out = await ams.set_family_annotation_manifest(
                    s, family_id=label, user=admin, modules={"vep": {"version": "111"}}, analysis_type="short_read_wgs"
                )
            versions = {
                entry["analysis_type"]: {m["key"]: m["version"] for m in entry["modules"] if m["layer"] == "pipeline"}
                for entry in out["analyses"]
            }
            assert versions == {"long_read_wgs": {"vep": "112", "deepvariant": "1.6.1"}, "short_read_wgs": {"vep": "111"}}
            async with sm() as s:
                event = (await _events(s, label))[-1]
                assert event["after"]["analysis_type"] == "short_read_wgs"
                assert {k: v["version"] for k, v in event["before"]["modules"].items()} == {"vep": "110", "gatk": "4.5.0.0"}
        finally:
            await close_postgres_engine()

    asyncio.run(_run())


# --- a replacement made while an import runs that is then put back ---


@pytest.mark.parametrize("replaced_before", [False, True])
@pytest.mark.parametrize("replaced", ["long_read_wgs", "short_read_wgs", "conventional_nipt"])
def test_a_failed_imports_restore_keeps_a_replacement_made_meanwhile(replaced: str, replaced_before: bool) -> None:
    """An overwrite of the long-read analysis fails and is put back. The manifest an admin replaced
    while it ran stays as the clinical audit trail says it was made: that of the analysis the import
    writes, of another one, or of one that had none before. The other analyses' manifests go back as
    they were, a long-read one replaced before the import too (``replaced_before``); replaced again
    while the import ran, the later replacement stays."""
    import json

    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services import annotation_manifest_service as ams
    from backend.app.services.hpo_phenotype_audit import PACKAGE_IMPORT, PhenotypeImport
    from backend.app.services.postgres_family_snapshot import (
        restore_family_postgres_state,
        snapshot_family_postgres_state,
    )

    replacement = {"vep": {"version": "112", "cache": "112_GRCh38"}}

    async def _run() -> None:
        sm = get_postgres_sessionmaker()
        label = f"manifest-restore-{uuid4()}"

        async def _import_vep(analysis: str, version: str, source: str) -> None:
            async with sm() as s:
                await ams.merge_vcf_header_provenance(
                    s, family_uuid=family_uuid, assembly_id=None,
                    modules={"vep": {"version": version}}, analysis=analysis, modality="snv", source=source,
                )
                await s.commit()

        async def _replace(analysis: str, modules: dict) -> None:
            async with sm() as s:
                await ams.set_family_annotation_manifest(
                    s, family_id=label, user=admin, modules=modules, analysis_type=analysis
                )

        async def _manifests() -> dict[str, tuple[str, str]]:
            async with sm() as s:
                rows = await s.execute(
                    text(
                        "SELECT analysis_type, source, modules -> 'vep' ->> 'version' "
                        "FROM family_annotation_manifest WHERE family_id = CAST(:f AS uuid)"
                    ),
                    {"f": family_uuid},
                )
                return {analysis: (source, version) for analysis, source, version in rows}

        async with sm() as s:
            family_uuid = await fresh_family(s, label)
            admin = await admin_account(s, f"manifest-admin-{uuid4()}")
            await s.execute(
                text("UPDATE families SET metadata = CAST(:m AS jsonb) WHERE id = CAST(:f AS uuid)"),
                {
                    "f": family_uuid,
                    "m": json.dumps({"analyses": ["conventional_nipt", "long_read_wgs", "short_read_wgs"]}),
                },
            )
            await s.commit()
        await _import_vep("long_read_wgs", "110", "vcf_header")
        await _import_vep("short_read_wgs", "109", "manifest")
        if replaced_before:
            await _replace("long_read_wgs", {"vep": {"version": "105"}})
        before_import = await _manifests()

        async with sm() as s:
            snapshot = await snapshot_family_postgres_state(s, family_uuid)
        await _import_vep("long_read_wgs", "111", "vcf_header")
        await _replace(replaced, replacement)
        async with sm() as s:
            await restore_family_postgres_state(
                s,
                snapshot,
                family_identifier=label,
                phenotype_import=PhenotypeImport(user=admin, via=PACKAGE_IMPORT, source="/packages/PKG1"),
            )

        assert await _manifests() == {**before_import, replaced: ("manual", "112")}
        async with sm() as s:
            event = (await _events(s, label))[-1]
            stored = await _stored_manifest(s, family_uuid, replaced)
        assert event["after"] == {"analysis_type": replaced, **stored}

    run_closing_stores(_run, init_schema=True)
