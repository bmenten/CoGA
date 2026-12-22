"""How CoGA's other reviews classify a structural variant, over real Postgres and ClickHouse
(earlier_sv_classifications.py): the reviews of the SVs the "In CoGA" count finds the same, by
80 % overlap or, for a breakpoint, 1 kb; only of the families the reader's projects hold and of
this family's other analyses; no SV only an embryo carries; the class its latest signed version
holds; and the clinical audit event of a save whose class differs from theirs. Synthetic
families; the sign-out is written straight into ``report_signouts``. Skipped unless
``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from backend.tests._signed_record_fixture import reported_structural_variant
from backend.tests.integration._datastores import fresh_assembly, fresh_species, run_closing_stores

pytestmark = pytest.mark.integration

SR, LR = "short_read_wgs", "long_read_wgs"
_DAY = datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc)
P, LP, B = "Pathogenic - class 5", "Likely pathogenic - class 4", "Benign - class 1"
_CARRIED = {"PROBAND": "0/1"}


def _sv(variant_id: str, sv_type: str, chrom: str, start: int, end: int, calls: dict[str, str]) -> Any:
    from backend.app.services.clickhouse_variant_records import StructuralVariantCall, StructuralVariantRecord

    return StructuralVariantRecord(
        variant_key=None, variant_id=variant_id, chr=chrom, start=start, end=end, sv_type=sv_type,
        source="sniffles", remote_chr=None, remote_start=None, remote_end=None, sv_len=None,
        filters=["PASS"], gene_symbols=[], annotations=[{}],
        calls=[
            StructuralVariantCall(sample=sample, gt=gt, qual=30.0, read_support=10, filter="PASS")
            for sample, gt in calls.items()
        ],
    )


def test_an_sv_is_served_with_the_other_reviews_of_the_same_sv() -> None:
    from sqlalchemy import text

    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.schemas import EarlierSvCallOut, StructuralVariantReviewUpdate
    from backend.app.services import structural_variant_review_pg as reviews
    from backend.app.services.analysis_scope import AnalysisScope
    from backend.app.services.clickhouse_variant_storage import (
        delete_family_structural_variants,
        insert_structural_variant_records,
    )
    from backend.app.services.earlier_sv_classifications import earlier_structural_variant_classifications
    from backend.app.services.family_metadata_context import FamilyMetadataContext

    tag = uuid4().hex[:12]
    assembly_name = f"EARLIERSV{tag}"

    async def _run() -> None:
        sm = get_postgres_sessionmaker()

        async def one(statement: str, **params: Any) -> str:
            async with sm() as s:
                value = (await s.execute(text(statement), params)).scalar_one()
                await s.commit()
                return value

        async with sm() as s:
            species = await fresh_species(s, f"earlier sv {tag}")
            assembly = await fresh_assembly(s, species, assembly_name)
            await s.commit()

        async def project(name: str) -> str:
            return await one(
                "INSERT INTO projects (name, species_id, assembly_id) "
                "VALUES (:n, CAST(:s AS uuid), CAST(:a AS uuid)) RETURNING id::text",
                n=f"{name} {tag}", s=species, a=assembly,
            )

        async def family(label: str, project_uuid: str, svs: list[Any], *, analyses: tuple[str, ...] = ()) -> str:
            family_uuid = await one(
                "INSERT INTO families (family_id, metadata) VALUES (:f, CAST(:m AS jsonb)) RETURNING id::text",
                f=f"{label}-{tag}", m=json.dumps({"analyses": list(analyses)}),
            )
            await one(
                "INSERT INTO family_projects (family_id, project_id) "
                "VALUES (CAST(:f AS uuid), CAST(:p AS uuid)) RETURNING family_id::text",
                f=family_uuid, p=project_uuid,
            )
            await insert_structural_variant_records(assembly_name, family_uuid, [project_uuid], svs)
            stored.append(family_uuid)
            return family_uuid

        async def review(family_uuid: str, variant_id: str, class_tag: str, *, day: int, analysis: str = "", **values: Any) -> str:
            stamp = _DAY + timedelta(days=day)
            return await one(
                "INSERT INTO structural_variant_reviews (family_id, analysis, variant_id, tags, tag_metadata, "
                "cnv_acmg, cnv_point_total, cnv_class, updated_by, updated_at) "
                "VALUES (CAST(:f AS uuid), :a, :v, CAST(:t AS jsonb), CAST(:m AS jsonb), CAST(:cnv AS jsonb), "
                ":points, :cnv_class, 'reviewer', :at) RETURNING id::text",
                f=family_uuid, a=analysis, v=variant_id, t=json.dumps([class_tag]),
                m=json.dumps({class_tag: {"updated_by": "reviewer", "updated_at": stamp.isoformat()}}),
                cnv=json.dumps(values["cnv"]) if "cnv" in values else None, points=values.get("points"),
                cnv_class=class_tag if "cnv" in values else None, at=stamp,
            )

        stored: list[str] = []
        mine, theirs = await project("mine"), await project("theirs")
        try:
            own = await family(
                "OWN",
                mine,
                [
                    # 100 kb; and as this family's long reads place it, 5 kb further.
                    _sv("del", "DEL", "1", 1_000_001, 1_100_000, _CARRIED),
                    _sv("del-long", "DEL", "1", 1_005_001, 1_100_000, _CARRIED),
                    _sv("ins", "INS", "2", 500_000, 500_000, _CARRIED),
                    _sv("alone", "DUP", "3", 1_000_001, 1_100_000, _CARRIED),
                ],
                analyses=(SR, LR),
            )
            near = await family(
                "NEAR",
                mine,
                [
                    # 80 % of the deletion, another too far, and a duplication over it.
                    _sv("near-del", "LOSS", "1", 1_020_001, 1_100_000, _CARRIED),
                    _sv("far-del", "DEL", "1", 1_020_002, 1_100_000, _CARRIED),
                    _sv("dup", "DUP", "1", 1_000_001, 1_100_000, _CARRIED),
                    _sv("near-ins", "INS", "2", 500_900, 500_900, _CARRIED),
                    # The same SV, reviewed but given no class.
                    _sv("no-class", "DEL", "1", 1_000_001, 1_100_000, _CARRIED),
                ],
            )
            hidden = await family("HIDDEN", theirs, [_sv("hidden-del", "DEL", "1", 1_000_001, 1_100_000, _CARRIED)])
            embryos = await family(
                "EMBRYOS", mine, [_sv("embryo-del", "DEL", "1", 1_000_001, 1_100_000, {"EMB1": "0/1", "MOTHER": "0/0"})]
            )
            sample = await one(
                "INSERT INTO samples (sample_id, family_id, sex) VALUES (:s, CAST(:f AS uuid), 'und') RETURNING id::text",
                s="EMB1", f=embryos,
            )
            await one(
                "INSERT INTO family_members (family_id, sample_id, role) "
                "VALUES (CAST(:f AS uuid), CAST(:s AS uuid), 'embryo') RETURNING family_id::text",
                f=embryos, s=sample,
            )

            scoring = {
                "kind": "loss",
                "criteria": [
                    {"code": "2A", "points": 1.0, "accepted": True, "evidence": "Whole region.", "pmids": []},
                    {"code": "3A", "points": 0.0, "accepted": False, "pmids": []},
                ],
                "point_total": 1.0,
                "classification": P,
            }
            near_review = await review(near, "near-del", "acmg_class_5", day=5, cnv=scoring, points=1.0)
            await review(near, "far-del", "acmg_class_1", day=6)
            await review(near, "dup", "acmg_class_1", day=6)
            await review(near, "near-ins", "acmg_class_1", day=3)
            await review(near, "no-class", "report", day=6)
            await review(hidden, "hidden-del", "acmg_class_1", day=6)
            await review(embryos, "embryo-del", "acmg_class_1", day=6)
            own_other = await review(own, "del-long", "acmg_class_4", day=4, analysis=LR)
            await one(
                "INSERT INTO report_signouts (family_id, family_identifier, version, signed_out_by, signed_out_at, "
                "content_hash, snapshot, row_hash) VALUES (CAST(:f AS uuid), :l, 1, 'test', :at, :h, "
                "CAST(:s AS jsonb), 'row') RETURNING id::text",
                f=near, l=f"NEAR-{tag}", at=_DAY, h="1" * 64,
                s=json.dumps(
                    {
                        "analysis_type": SR,
                        "reported_structural_variants": [reported_structural_variant("near-del", class_shown=P)],
                    }
                ),
            )

            def context(projects: frozenset[str] | None) -> FamilyMetadataContext:
                return FamilyMetadataContext(
                    family_uuid=own,
                    family_id=f"OWN-{tag}",
                    project_ids=[mine],
                    sample_rows=[],
                    sample_uuid_to_name={},
                    sample_name_to_uuid={},
                    affected_sample_names=[],
                    assembly_name=assembly_name,
                    assembly_id=assembly,
                    scope=AnalysisScope(analysis=SR, held=frozenset({SR, LR})),
                    user_project_ids=projects,
                )

            async with sm() as s:
                found = await earlier_structural_variant_classifications(
                    s, context=context(frozenset({mine})), variant_ids=["del", "ins", "alone"]
                )
                for_all = await earlier_structural_variant_classifications(
                    s, context=context(None), variant_ids=["del"]
                )
                for_none = await earlier_structural_variant_classifications(
                    s, context=context(frozenset()), variant_ids=["del"]
                )

            assert set(found) == {"del", "ins"}
            assert [(c.classification, c.reviews) for c in found["del"].classes] == [(P, 1), (LP, 1)]
            theirs_seen, own_seen = found["del"].reviews
            assert (theirs_seen.id, theirs_seen.family_id, theirs_seen.project_id) == (near_review, f"NEAR-{tag}", mine)
            # Where their own call lies, its kind without its subtype.
            assert theirs_seen.sv_call == EarlierSvCallOut(type="DEL", chr="1", start=1_020_001, end=1_100_000)
            assert (theirs_seen.point_total, [c.code for c in theirs_seen.cnv_criteria]) == (1.0, ["2A"])
            assert theirs_seen.signed is not None
            assert (theirs_seen.signed.version, theirs_seen.signed.classification) == (1, P)
            # This family's review of its other analysis' call, unsigned.
            assert (own_seen.id, own_seen.analysis, own_seen.signed) == (own_other, LR, None)
            assert [(r.family_id, r.classification) for r in found["ins"].reviews] == [(f"NEAR-{tag}", B)]
            # Who may read every project sees the hidden family too, the embryos' never.
            assert {r.family_id for r in for_all["del"].reviews} == {f"{name}-{tag}" for name in ("OWN", "NEAR", "HIDDEN")}
            assert for_none == {}

            # A save that gives the SV another class than theirs is made, and audited with why.
            async with sm() as s:
                await reviews.upsert_structural_variant_review(
                    s,
                    context=context(frozenset({mine})),
                    variant_id="del",
                    payload=StructuralVariantReviewUpdate(classification=LP, class_difference_reason="Smaller here."),
                    user=SimpleNamespace(id=None, username="analyst", email="a@example.org"),  # type: ignore[arg-type]
                )
            async with sm() as s:
                event = (
                    await s.execute(
                        text(
                            "SELECT summary, metadata FROM clinical_audit_events "
                            "WHERE family_id = CAST(:f AS uuid) AND action = 'classification'"
                        ),
                        {"f": own},
                    )
                ).mappings().one()
            assert event["summary"].endswith("differs from an earlier class in CoGA, reason: Smaller here.")
            assert event["metadata"]["class_difference"] == {"review_ids": [near_review], "reason": "Smaller here."}
        finally:
            for family_uuid in stored:
                await delete_family_structural_variants(assembly_name, family_uuid)

    run_closing_stores(_run, init_schema=True)
