"""Only a patient family counts among CoGA's families (``family_purpose``), on real Postgres: a
family set to control, EQA or training on its page leaves each count and list that reads the rule,
and is back in them once it is a patient family again.

One project holds a patient family with an embryo and a second family whose purpose changes; each
has a cfDNA sample of one capture panel. What each reader of the rule takes is read as the two
stand, then after each change: the families the callset recurrence leaves out, the samples whose
SV calls do not count, the cfDNA samples a recurrence reads, the members the Variant Explorer
counts, and the catalogue's purpose filter. Each change is one clinical audit event and moves the
revision a NIPT family's kept sign-out check is read under; a status change moves neither the
counts nor that revision. The counts over the calls themselves are in the tests of each count
(``test_callset_recurrence_filter_clickhouse.py``, ``test_variant_carrier_summary_clickhouse.py``,
``test_earlier_classifications_integration.py``, ``test_new_gene_candidates_integration.py``).

Synthetic values only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py).
"""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from backend.tests.integration._datastores import admin_account, run_closing_stores
from backend.tests.integration._signed_analyses import fresh_project, remove_project

pytestmark = pytest.mark.integration

_PANEL = "PANEL-PURPOSE"


def test_a_family_counts_only_while_it_is_a_patients() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.schemas import FamilyMetadataUpdate
    from backend.app.services.family_catalog import (
        FamilyCatalogQuery,
        list_family_catalog_filters,
        list_family_catalog_page,
    )
    from backend.app.services.family_purpose import uncounted_families
    from backend.app.services.family_record_revision import cohort_membership_revision
    from backend.app.services.family_status_service import update_family_metadata_for_user
    from backend.app.services.metadata_service import get_family_record
    from backend.app.services.nipt import assay_key_for_panel
    from backend.app.services.nipt_artifact_pg import assay_cfdna_carrier_samples
    from backend.app.services.sv_cohort_recurrence import uncounted_carrier, uncounted_carriers
    from backend.app.services.variant_explorer_carriers import _shown_members

    tag = uuid4().hex[:12]
    assembly = f"PURPOSE{tag}"
    panel = f"{_PANEL}-{tag}"

    async def _run() -> None:
        sm = get_postgres_sessionmaker()
        async with sm() as s:
            admin = await admin_account(s, f"purpose-{tag}")
            project, _assembly_id, species = await fresh_project(s, f"purpose {tag}", assembly)
            families: dict[str, str] = {}
            for family, members in (("PATIENT", ("MOTHER", "EMB1")), ("OTHER", ("MOTHER2",))):
                families[family] = (
                    await s.execute(
                        text("INSERT INTO families (family_id) VALUES (:f) RETURNING id::text"),
                        {"f": f"{family}-{tag}"},
                    )
                ).scalar_one()
                await s.execute(
                    text("INSERT INTO family_projects (family_id, project_id) VALUES (CAST(:f AS uuid), CAST(:p AS uuid))"),
                    {"f": families[family], "p": project},
                )
                for member in members:
                    embryo = member.startswith("EMB")
                    cfdna = {"assays": ["nipt_cfdna"], "assay_panels": {"monogenic_nipt:ZW1": panel}}
                    sample = (
                        await s.execute(
                            text(
                                "INSERT INTO samples (sample_id, family_id, sex, metadata) "
                                "VALUES (:s, CAST(:f AS uuid), 'und', CAST(:m AS jsonb)) RETURNING id::text"
                            ),
                            {"s": f"{member}-{tag}", "f": families[family], "m": json.dumps({} if embryo else cfdna)},
                        )
                    ).scalar_one()
                    await s.execute(
                        text(
                            "INSERT INTO family_members (family_id, sample_id, role) "
                            "VALUES (CAST(:f AS uuid), CAST(:s AS uuid), :r)"
                        ),
                        {"f": families[family], "s": sample, "r": "embryo" if embryo else "mother"},
                    )
            await s.commit()

        controls_of_project = FamilyCatalogQuery(page=1, page_size=10, project_id=project, purpose="control")

        async def read() -> dict[str, Any]:
            async with sm() as s:
                own = set(families.values())
                return {
                    "uncounted": [family for family in await uncounted_families(s) if family in own],
                    "sv": {entry for entry in await uncounted_carriers(s) if entry.endswith(tag)},
                    "cfdna": set(await assay_cfdna_carrier_samples(s, assay_key=assay_key_for_panel(panel))),
                    "explorer": {member.sample_id for member in await _shown_members(s, [project])},
                    "control": [row.family_id for row in (await list_family_catalog_page(s, controls_of_project, admin)).items],
                    "offered": (await list_family_catalog_filters(s, admin)).purposes,
                }

        async def reads(expected: dict[str, Any]) -> bool:
            answer = await read()
            assert {key: answer[key] for key in expected} == expected
            return True

        async def save(**fields: Any) -> int:
            """The save of the second family's case; by how much it moved the cohort's revision."""
            async with sm() as s:
                before = await cohort_membership_revision(s)
                record = await get_family_record(s, f"OTHER-{tag}", admin)
            async with sm() as s:
                await update_family_metadata_for_user(
                    s,
                    family_id=f"OTHER-{tag}",
                    update=FamilyMetadataUpdate(case_version=record.case_version, **fields),
                    user=admin.model_copy(update={"changes_records": True}),
                )
            async with sm() as s:
                return await cohort_membership_revision(s) - before

        embryo = uncounted_carrier(families["PATIENT"], f"EMB1-{tag}")
        counted = {
            "uncounted": [],
            "sv": {embryo},
            "cfdna": {f"MOTHER-{tag}", f"MOTHER2-{tag}"},
            "explorer": {f"MOTHER-{tag}", f"EMB1-{tag}", f"MOTHER2-{tag}"},
            "control": [],
        }
        left_out = {
            "uncounted": [families["OTHER"]],
            "sv": {embryo, uncounted_carrier(families["OTHER"], f"MOTHER2-{tag}")},
            "cfdna": {f"MOTHER-{tag}"},
            "explorer": {f"MOTHER-{tag}", f"EMB1-{tag}"},
        }
        try:
            # A family is a patient's until another purpose is recorded.
            assert await reads(counted)
            assert await save(purpose="control") == 1
            assert await reads({**left_out, "control": [f"OTHER-{tag}"]})
            assert {"patient", "control"} <= set((await read())["offered"])
            for purpose in ("eqa", "training"):
                assert await save(purpose=purpose) == 1
                assert await reads({**left_out, "control": []})
            # Another part of the case changes no count, and builds no other family's check again.
            assert await save(assigned_to=admin.id) == 0
            assert await save(purpose="patient") == 1
            assert await reads(counted)

            async with sm() as s:
                events = (
                    await s.execute(
                        text(
                            "SELECT summary FROM clinical_audit_events WHERE family_id = CAST(:f AS uuid) "
                            "AND action = 'family_case_set' ORDER BY created_at"
                        ),
                        {"f": families["OTHER"]},
                    )
                ).scalars().all()
                assert [event for event in events if event.startswith("Purpose")] == [
                    "Purpose Patient → Control",
                    "Purpose Control → EQA",
                    "Purpose EQA → Training",
                    "Purpose Training → Patient",
                ]
                with pytest.raises(IntegrityError):
                    await s.execute(
                        text("UPDATE families SET purpose = 'research' WHERE id = CAST(:f AS uuid)"),
                        {"f": families["OTHER"]},
                    )
                await s.rollback()
        finally:
            await remove_project(sm, project, species, assembly)

    run_closing_stores(_run, init_schema=True)
