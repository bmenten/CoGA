"""A review saved while a sign-out runs is not in its record (real Postgres).

A sign-out reads the family's reviews once, before its drift gate is evaluated, and builds the
gate and every section of the record from those rows (``signout_reviews``). A save committed
by another session while the sign-out runs (here: during its Sample QC, after the drift gate)
reclassifies the reported variant and tags another one for the report; the record holds the
reported variant as the gate checked it and not the variant tagged meanwhile. A later
snapshot holds both changes.

The review table, its read, the drift check and the record's assembly are real; the family
context, the annotation manifest, the Sample QC and the QC cut-off lookup are stubbed. Skipped
unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.tests._signed_record_fixture import json_of, module, sequencing_qc
from backend.tests.integration._datastores import proband_context

pytestmark = pytest.mark.integration

_REPORTED = "1-100-A-G"
_TAGGED_MEANWHILE = "1-200-A-G"

_SAVE_REVIEW = text(
    """
    INSERT INTO small_variant_reviews (family_id, analysis, variant_id, alleles, classification, tags, updated_by)
    VALUES (CAST(:family AS uuid), '', :variant, :variant, :classification, '["report"]'::jsonb, 'analyst')
    ON CONFLICT (family_id, analysis, variant_id) WHERE variant_id IS NOT NULL
    DO UPDATE SET classification = EXCLUDED.classification, updated_at = now()
    """
)


def test_a_review_saved_while_the_sign_out_runs_is_not_in_its_record(monkeypatch) -> None:
    from backend.app.core.clickhouse import close_clickhouse_client
    from backend.app.core.postgres import (
        close_postgres_engine,
        get_postgres_sessionmaker,
        init_postgres_schema,
    )
    from backend.app.services import report_signout_service as rss
    from backend.app.services.sample_integrity_qc import SampleIntegrityReport

    label = f"reviews-once-{uuid4()}"
    holder: dict = {}

    async def _ctx(session, *, family_identifier, user, project_id=None, analysis=None):
        return proband_context(holder["uuid"], label, "p1")

    async def _manifest(session, context, *, analysis):
        return {"assembly": "GRCh38", "modules": [module()]}

    async def _save(classification: str, variant: str) -> None:
        async with holder["sm"]() as other:
            await other.execute(
                _SAVE_REVIEW, {"family": holder["uuid"], "variant": variant, "classification": classification}
            )
            await other.commit()

    async def _qc_while_an_analyst_saves(
        session, *, family_id, user, project_id=None, shared_nipt=None, analysis_types=None, signout_scope=None,
        analysis=None,
    ):
        if holder.pop("save_during_qc", False):
            # Another session's saves, committed after the drift gate was evaluated.
            await _save("Pathogenic - class 5", _REPORTED)
            await _save("Likely pathogenic - class 4", _TAGGED_MEANWHILE)
        return SampleIntegrityReport(overall_status="pass")

    async def _sequencing_qc(session, context, scope=None):
        return sequencing_qc()

    monkeypatch.setattr(rss, "build_family_metadata_context", _ctx)
    monkeypatch.setattr(rss, "analysis_annotation_manifest", _manifest)
    monkeypatch.setattr(rss, "get_family_sample_integrity_qc", _qc_while_an_analyst_saves)
    monkeypatch.setattr(rss, "_canonical_sequencing_qc", _sequencing_qc)

    user = SimpleNamespace(username="signer", email="signer@example.org", id=None, role="supervisor")

    def _reported(snapshot: dict) -> list[tuple[str, str]]:
        return [(entry["variant_id"], entry["classification"]) for entry in snapshot["reported_variants"]]

    async def _run() -> None:
        try:
            await init_postgres_schema()
            holder["sm"] = sm = get_postgres_sessionmaker()
            async with sm() as s:
                holder["uuid"] = (
                    await s.execute(
                        text("INSERT INTO families (family_id) VALUES (:f) RETURNING id::text"), {"f": label}
                    )
                ).scalar_one()
                await s.commit()
            await _save("VUS - class 3", _REPORTED)

            holder["save_during_qc"] = True
            async with sm() as s:
                signed = json_of(await rss.build_report_snapshot(s, family_id=label, user=user))
                await s.rollback()
            assert "save_during_qc" not in holder
            # The record holds the reviews as the drift gate checked them: the reported variant's
            # classification before the save, and no variant tagged after the gate. The gate's
            # entries name the same variant (its classification froze no evidence).
            assert _reported(signed) == [(_REPORTED, "VUS - class 3")]
            assert [entry["variant_id"] for entry in signed["drift"]["drifted"]] == [_REPORTED]

            # A later snapshot holds both saves.
            async with sm() as s:
                later = json_of(await rss.build_report_snapshot(s, family_id=label, user=user))
                await s.rollback()
            assert _reported(later) == [(_REPORTED, "Pathogenic - class 5"), (_TAGGED_MEANWHILE, "Likely pathogenic - class 4")]
            assert [entry["variant_id"] for entry in later["drift"]["drifted"]] == [_REPORTED, _TAGGED_MEANWHILE]
        finally:
            await close_postgres_engine()
            await close_clickhouse_client()

    asyncio.run(_run())
