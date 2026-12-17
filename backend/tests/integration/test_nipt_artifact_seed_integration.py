"""Auto-seeding the NIPT artifact list counts only the assay's own cfDNA samples and skips
common and ClinVar pathogenic variants — real Postgres + ClickHouse.

Counted over every sample on the assembly, recurrence would take in every other assay's
recurrent artifacts, which the NIPT analysis then excludes. A common SNP recurs too, and a
rare pathogenic founder variant recurs in a disease-focused panel; listing either would drop
it from every analysis. Every call here is a low-VAF call (5%) that no father explains, the
mark the auto-seed counts (how maternal and paternal calls are read:
``e2e/test_e2e_nipt_artifact_auto_seed.py``). This seeds a fixture with one variant of each
kind and checks that each assay lists only its own recurrent, non-common variants without a
ClinVar P/LP record, counting a sample once however many rows hold its call.
ClinVar is CoGA's release's: a release of the test's own assembly, stored in ClickHouse and
read as the assembly's current one; an annotation's ClinVar is not read.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import asyncio
import json
from datetime import date
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.tests.integration._clinvar_source import release_rows
from backend.tests.integration._datastores import fresh_assembly, fresh_species

pytestmark = pytest.mark.integration

_RELEASE = date(2026, 11, 22)


def test_auto_seed_lists_only_the_assays_recurrent_non_common_non_pathogenic_variants(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.app.core.clickhouse import close_clickhouse_client
    from backend.app.core.postgres import (
        close_postgres_engine,
        get_postgres_sessionmaker,
        init_postgres_schema,
    )
    from backend.app.services.clickhouse_variant_records import SmallVariantCall, SmallVariantRecord
    from backend.app.services import nipt_artifact_pg
    from backend.app.services.clickhouse_variant_storage import insert_small_variant_records
    from backend.app.services.clinvar_coga import ClinvarCogaRead
    from backend.app.services.clinvar_release_store import ensure_clinvar_table, insert_clinvar_rows
    from backend.app.services.nipt_artifact_pg import auto_seed_nipt_artifacts, list_nipt_artifacts

    tag = uuid4().hex[:8].upper()
    # A fresh ClickHouse dataset of its own, so no other test's calls are counted.
    assembly_name = f"NIPTSEED{tag}"

    def name(label: str) -> str:
        return f"{label}-{tag}"

    # CoGA's ClinVar release of the assembly, current: the alleles it classifies.
    async def current_release(_session: Any, assembly: str | None) -> ClinvarCogaRead:
        assert assembly == assembly_name
        return ClinvarCogaRead(assembly_name, _RELEASE, True)

    monkeypatch.setattr(nipt_artifact_pg, "clinvar_coga_read", current_release)
    release = {
        "1-600-A-G": "Pathogenic",
        "1-700-A-G": "Likely_pathogenic,_low_penetrance",
        "1-800-A-G": "Conflicting_classifications_of_pathogenicity",
        "1-900-A-G": "Uncertain_significance",
    }

    default_cfdna = [name(f"CF{i}") for i in range(1, 6)]
    panel_cfdna = [name(f"PX{i}") for i in range(1, 6)]
    wgs = [name(f"W{i}") for i in range(1, 6)]

    def record(
        variant_id: str,
        carriers: list[str],
        *,
        ref_calls: list[str] | None = None,
        common: bool = False,
        annotated_clinvar: str | None = None,
    ):
        chrom, pos, ref, alt = variant_id.split("-")
        return SmallVariantRecord(
            variant_key=None,
            variant_id=variant_id,
            chr=chrom,
            start=int(pos),
            end=int(pos),
            ref=ref,
            alt=alt,
            source="test",
            rsid=None,
            filters=["PASS"],
            gene_symbols=[],
            annotations=(
                [
                    {
                        "gnomad_af": 0.31 if common else 0.012,
                        **({"clinvar": annotated_clinvar} if annotated_clinvar else {}),
                    }
                ]
                if common or annotated_clinvar or variant_id in release
                else []
            ),
            calls=[
                SmallVariantCall(sample=s, gt="0/1", gq=99.0, dp=400, af=[0.05], ad=[380, 20], ps=None)
                for s in carriers
            ]
            + [
                SmallVariantCall(sample=s, gt="0/0", gq=99.0, dp=400, af=[0.0], ad=[400, 0], ps=None)
                for s in ref_calls or []
            ],
            qual=60.0,
        )

    async def _seed_postgres(session) -> tuple[str, list[str], list[str]]:
        """The assembly, two projects, and one family per group of samples (the default assay's
        plasmas, linked to both projects; the panel's and the WGS samples, to the first): the
        assembly's UUID, the projects' and the families' UUIDs, in that order."""
        species = await fresh_species(session, f"nipt-seed {tag} {uuid4()}")
        assembly_id = await fresh_assembly(session, species, assembly_name)
        projects = [
            (
                await session.execute(
                    text(
                        "INSERT INTO projects (name, species_id, assembly_id) "
                        "VALUES (:n, CAST(:s AS uuid), CAST(:a AS uuid)) RETURNING id::text"
                    ),
                    {"n": name(f"PROJECT{number}"), "s": species, "a": assembly_id},
                )
            ).scalar_one()
            for number in range(2)
        ]
        families: list[str] = []
        groups = [
            (default_cfdna, {"assays": ["nipt_cfdna"]}),
            (panel_cfdna, {"assays": ["nipt_cfdna"], "assay_panels": {"monogenic_nipt": "PANEL_X"}}),
            (wgs, {}),
        ]
        for index, (samples, metadata) in enumerate(groups):
            family = (
                await session.execute(
                    text("INSERT INTO families (family_id) VALUES (:f) RETURNING id::text"),
                    {"f": name(f"FAM{index}")},
                )
            ).scalar_one()
            families.append(family)
            for project in projects if index == 0 else projects[:1]:
                await session.execute(
                    text(
                        "INSERT INTO family_projects (family_id, project_id) "
                        "VALUES (CAST(:f AS uuid), CAST(:p AS uuid))"
                    ),
                    {"f": family, "p": project},
                )
            for sample in samples:
                await session.execute(
                    text(
                        "INSERT INTO samples (sample_id, family_id, sex, metadata) "
                        "VALUES (:s, CAST(:f AS uuid), 'female', CAST(:m AS jsonb))"
                    ),
                    {"s": sample, "f": family, "m": json.dumps(metadata)},
                )
        await session.commit()
        return assembly_id, projects, families

    async def _run() -> None:
        try:
            await init_postgres_schema()
            sm = get_postgres_sessionmaker()
            async with sm() as session:
                assembly_id, projects, (default_family, panel_family, wgs_family) = await _seed_postgres(session)

            cf1, cf2, cf3, cf4, cf5 = default_cfdna
            await ensure_clinvar_table(assembly_name)
            await insert_clinvar_rows(assembly_name, _RELEASE, release_rows(assembly_name, release))
            # Each family's rows written under each of its projects, as its import writes them: the
            # default family's under both, so each of its calls is in two rows and counted once.
            await insert_small_variant_records(
                assembly_name,
                default_family,
                projects,
                [
                    # Recurrent in the assay's cfDNA, not common, no ClinVar record in the release
                    # (its annotation's pathogenic call is not read): an artifact.
                    record("1-100-A-G", [cf1, cf2, cf3, cf4, cf5], annotated_clinvar="Pathogenic"),
                    # As recurrent, but a common SNP (the kind FF is read from).
                    record("1-200-A-G", [cf1, cf2, cf3, cf4, cf5], common=True),
                    # One carrier in this assay; recurrent only in other samples (below).
                    record("1-300-A-G", [cf1]),
                    # Four carriers: below the threshold.
                    record("1-400-A-G", [cf1, cf2, cf3, cf4], ref_calls=[cf5]),
                    # Four carriers, a second time in the other project's rows: counted once.
                    record("1-500-A-G", [cf1, cf2, cf3, cf4]),
                    # Recurrent, rare (gnomAD 1.2%) and P/LP in the release: never seeded.
                    record("1-600-A-G", [cf1, cf2, cf3, cf4, cf5]),
                    record("1-700-A-G", [cf1, cf2, cf3, cf4, cf5]),
                    # A conflicting record is no pathogenic call: seeded like a VUS.
                    record("1-800-A-G", [cf1, cf2, cf3, cf4, cf5]),
                    # A recurrent VUS is not protected, whatever its annotation says.
                    record("1-900-A-G", [cf1, cf2, cf3, cf4, cf5], annotated_clinvar="Pathogenic"),
                ],
            )
            await insert_small_variant_records(assembly_name, panel_family, projects[:1], [record("1-300-A-G", panel_cfdna)])
            # The WGS samples carry it too, in a family of their own: a sample of the plasmas'
            # own row outside the assay would be read as their father, and his genotyped call
            # would explain their calls.
            await insert_small_variant_records(assembly_name, wgs_family, projects[:1], [record("1-300-A-G", wgs)])

            async with sm() as session:
                default = await auto_seed_nipt_artifacts(
                    session, assembly_id=assembly_id, assay_key="nipt_cfdna", min_unexplained_samples=5
                )
                panel = await auto_seed_nipt_artifacts(
                    session, assembly_id=assembly_id, assay_key="PANEL_X", min_unexplained_samples=5
                )
                default_rows = await list_nipt_artifacts(
                    session, assembly_id=assembly_id, assay_key="nipt_cfdna"
                )
                panel_rows = await list_nipt_artifacts(
                    session, assembly_id=assembly_id, assay_key="PANEL_X"
                )

            assert (default["seeded"], default["min_unexplained_samples"]) == (3, 5)
            assert [variant["variant_id"] for variant in default["variants"]] == ["1-100-A-G", "1-800-A-G", "1-900-A-G"]
            assert [(r["variant_id"], r["recurrence_count"], r["source"]) for r in default_rows] == [
                ("1-100-A-G", 5, "auto"),
                ("1-800-A-G", 5, "auto"),
                ("1-900-A-G", 5, "auto"),
            ]
            # The other panel's own recurrence is its artifact; the WGS carriers never count.
            assert (panel["seeded"], panel["min_unexplained_samples"]) == (1, 5)
            assert [(r["variant_id"], r["recurrence_count"]) for r in panel_rows] == [("1-300-A-G", 5)]
        finally:
            await close_postgres_engine()
            await close_clickhouse_client()

    asyncio.run(_run())
