"""How CoGA's other reviews classify a variant, over real Postgres (earlier_classifications.py):
only the families the reader's projects hold, on the page's assembly; the same alleles however
each VCF writes them; this family's reviews in its other analyses; the class of the latest
signed version of each review's analysis; and the clinical audit event of a save whose class
differs from theirs. Synthetic families; the sign-outs are written straight into
``report_signouts``. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job
sets it.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from backend.tests._signed_record_fixture import reported_variant
from backend.tests.integration._datastores import fresh_assembly, fresh_species, run_closing_stores

SR, LR = "short_read_wgs", "long_read_wgs"
_DAY = datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc)
P, LP, VUS = "Pathogenic - class 5", "Likely pathogenic - class 4", "VUS - class 3"
# One insertion, as two VCFs write it, and another variant.
INSERTION, INSERTION_LONGER, SNV = "1-100-A-AT", "1-100-AC-ATC", "1-200-C-T"
CONDITION = {"condition": "Synthetic disorder 1", "condition_id": "MONDO:0000001", "inheritance": "AD"}


def test_a_variant_is_served_with_the_other_reviews_the_reader_may_open(monkeypatch) -> None:
    from sqlalchemy import text

    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.schemas import ClassifiedFor, SmallVariantReviewUpdate
    from backend.app.services import small_variant_review_pg as reviews
    from backend.app.services.analysis_scope import AnalysisScope
    from backend.app.services.clickhouse_variant_ids import record_alleles
    from backend.app.services.earlier_classifications import earlier_small_variant_classifications
    from backend.app.services.family_metadata_context import FamilyMetadataContext

    tag = uuid4().hex[:12]

    async def _variant_record(**_asked: Any) -> SimpleNamespace:
        return SimpleNamespace(variant_key=1, gene_symbols=[])

    monkeypatch.setattr(reviews, "get_small_variant_family_record", _variant_record)

    async def _run() -> None:
        sm = get_postgres_sessionmaker()

        async def one(statement: str, **params: Any) -> str:
            async with sm() as s:
                value = (await s.execute(text(statement), params)).scalar_one()
                await s.commit()
                return value

        async with sm() as s:
            species = await fresh_species(s, f"earlier {tag}")
            assembly = await fresh_assembly(s, species, f"EARLIERA{tag}")
            other_assembly = await fresh_assembly(s, species, f"EARLIERB{tag}")
            await s.commit()

        async def project(name: str, on: str) -> str:
            return await one(
                "INSERT INTO projects (name, species_id, assembly_id) "
                "VALUES (:n, CAST(:s AS uuid), CAST(:a AS uuid)) RETURNING id::text",
                n=f"{name} {tag}", s=species, a=on,
            )

        async def family(label: str, *projects: str, analyses: tuple[str, ...] = ()) -> str:
            family_uuid = await one(
                "INSERT INTO families (family_id, metadata) VALUES (:f, CAST(:m AS jsonb)) RETURNING id::text",
                f=f"{label}-{tag}", m=json.dumps({"analyses": list(analyses)}),
            )
            for project_uuid in projects:
                await one(
                    "INSERT INTO family_projects (family_id, project_id) "
                    "VALUES (CAST(:f AS uuid), CAST(:p AS uuid)) RETURNING family_id::text",
                    f=family_uuid, p=project_uuid,
                )
            return family_uuid

        async def review(family_uuid: str, variant_id: str, class_tag: str | None, *, day: int, analysis: str = "", **values: Any) -> str:
            tags = [class_tag] if class_tag else ["report"]
            stamp = _DAY + timedelta(days=day)
            return await one(
                "INSERT INTO small_variant_reviews (family_id, analysis, variant_id, alleles, tags, tag_metadata, "
                "note, note_updated_by, note_updated_at, acmg, acmg_point_total, acmg_class, classified_for, "
                "updated_by, updated_at) "
                "VALUES (CAST(:f AS uuid), :a, :v, :alleles, CAST(:t AS jsonb), CAST(:m AS jsonb), CAST(:note AS text), "
                ":note_by, :note_at, CAST(:acmg AS jsonb), :points, :acmg_class, CAST(:for AS jsonb), "
                "'reviewer', :at) RETURNING id::text",
                f=family_uuid, a=analysis, v=variant_id, alleles=record_alleles(variant_id), t=json.dumps(tags),
                m=json.dumps({tags[0]: {"updated_by": "reviewer", "updated_at": stamp.isoformat()}}),
                note=values.get("note"), note_by="reviewer" if "note" in values else None,
                note_at=stamp if "note" in values else None, acmg=json.dumps(values["acmg"]) if "acmg" in values else None,
                points=values.get("points"), acmg_class=class_tag if "acmg" in values else None,
                at=stamp + timedelta(days=30),
                **{"for": json.dumps(values["classified_for"]) if "classified_for" in values else None},
            )

        async def sign(family_uuid: str, label: str, version: int, analysis: str, variant_id: str, shown: str) -> None:
            snapshot = {
                "analysis_type": analysis,
                "reported_variants": [reported_variant(variant_id, class_shown=shown)],
            }
            await one(
                "INSERT INTO report_signouts (family_id, family_identifier, version, signed_out_by, signed_out_at, "
                "content_hash, snapshot, row_hash) VALUES (CAST(:f AS uuid), :l, :v, 'test', :at, :h, "
                "CAST(:s AS jsonb), 'row') RETURNING id::text",
                f=family_uuid, l=f"{label}-{tag}", v=version, at=_DAY + timedelta(days=version),
                h=f"{version:x}" * 64, s=json.dumps(snapshot),
            )

        mine = await project("mine", assembly)
        also_mine = await project("also mine", assembly)
        theirs = await project("theirs", assembly)
        mine_elsewhere = await project("mine, another assembly", other_assembly)

        own = await family("OWN", mine, analyses=(SR, LR))
        same = await family("SAME", also_mine)
        shared_with_theirs = await family("SHARED", theirs, also_mine, analyses=(SR, LR))
        hidden = await family("HIDDEN", theirs)
        elsewhere = await family("ELSEWHERE", mine_elsewhere)
        eqa = await family("EQA", also_mine)
        await one("UPDATE families SET purpose = 'eqa' WHERE id = CAST(:f AS uuid) RETURNING id::text", f=eqa)

        criteria = {
            "criteria": [
                {
                    "code": "PS3", "strength": "strong", "accepted": True, "evidence": "Assay of the lab.",
                    "note": "Two assays agree.", "pmids": ["12345678"],
                },
                {
                    "code": "PM2", "strength": "supporting", "accepted": False, "evidence": None,
                    "note": None, "pmids": [],
                },
            ],
            "point_total": 7,
            "classification": "acmg_class_4",
        }
        # The page's own review, and this family's in its other analysis.
        await review(own, INSERTION, "acmg_class_3", day=1, analysis=SR)
        own_other = await review(own, INSERTION, "acmg_class_4", day=2, analysis=LR)
        # The same insertion, written longer; signed as it stands.
        same_review = await review(
            same, INSERTION_LONGER, "acmg_class_4", day=5, acmg=criteria, points=7, note="Functional assay.",
            classified_for=CONDITION,
        )
        await sign(same, "SAME", 1, SR, INSERTION_LONGER, VUS)
        await sign(same, "SAME", 2, SR, INSERTION_LONGER, LP)
        # In a project of the reader's and one that is not; signed with another class since.
        shared_review = await review(shared_with_theirs, INSERTION, "acmg_class_5", day=4, analysis=LR)
        await sign(shared_with_theirs, "SHARED", 1, LR, INSERTION, LP)
        await sign(shared_with_theirs, "SHARED", 2, SR, INSERTION, VUS)
        # Never said: a family's that is no patient's, another project's, another assembly's, a
        # review with no class.
        await review(eqa, INSERTION, "acmg_class_1", day=6)
        await review(hidden, INSERTION, "acmg_class_1", day=6)
        await review(elsewhere, INSERTION, "acmg_class_1", day=6)
        await review(same, SNV, None, day=6)

        def context(analysis: str | None = SR, projects: frozenset[str] | None = frozenset()) -> FamilyMetadataContext:
            return FamilyMetadataContext(
                family_uuid=own,
                family_id=f"OWN-{tag}",
                project_ids=[mine],
                sample_rows=[],
                sample_uuid_to_name={},
                sample_name_to_uuid={},
                affected_sample_names=[],
                assembly_name=f"EARLIERA{tag}",
                assembly_id=assembly,
                scope=AnalysisScope(analysis=analysis, held=frozenset({SR, LR})),
                user_project_ids=projects,
            )

        readable = frozenset({mine, also_mine, mine_elsewhere})
        async with sm() as s:
            found = await earlier_small_variant_classifications(
                s, context=context(projects=readable), variant_ids=[INSERTION, INSERTION_LONGER, SNV]
            )
            for_all = await earlier_small_variant_classifications(
                s, context=context(projects=None), variant_ids=[INSERTION]
            )
            for_none = await earlier_small_variant_classifications(s, context=context(), variant_ids=[INSERTION])

        # Both spellings of the insertion are found, and the SNV no review classifies is not.
        assert set(found) == {INSERTION, INSERTION_LONGER}
        assert found[INSERTION] == found[INSERTION_LONGER]
        assert [(c.classification, c.reviews) for c in found[INSERTION].classes] == [(P, 1), (LP, 2)]
        seen = found[INSERTION].reviews
        assert [(r.family_id, r.project_id, r.analysis, r.classification, r.classified_at) for r in seen] == [
            (f"SAME-{tag}", also_mine, None, LP, _DAY + timedelta(days=5)),
            (f"SHARED-{tag}", also_mine, LR, P, _DAY + timedelta(days=4)),
            (f"OWN-{tag}", mine, LR, LP, _DAY + timedelta(days=2)),
        ]
        assert (seen[0].point_total, seen[0].note) == (7, "Functional assay.")
        assert [(c.code, c.strength, c.evidence, c.note, c.pmids) for c in seen[0].criteria] == [
            ("PS3", "strong", "Assay of the lab.", "Two assays agree.", ["12345678"])
        ]
        assert [r.classified_for and r.classified_for.model_dump() for r in seen] == [CONDITION, None, None]
        # The latest signed version of the review's analysis, with the class it froze; none for a
        # review no signed version reports.
        assert [(r.signed.version, r.signed.classification) if r.signed else None for r in seen] == [
            (2, LP),
            (1, LP),
            None,
        ]
        # Who may read every project sees the hidden family too, still not the other assembly's;
        # who may read none sees not even this family's.
        assert {r.family_id for r in for_all[INSERTION].reviews} == {
            f"{label}-{tag}" for label in ("OWN", "SAME", "SHARED", "HIDDEN")
        }
        assert for_none == {}

        # A save that gives the variant another class than theirs is made, and audited with why.
        async with sm() as s:
            await reviews.upsert_small_variant_review(
                s,
                context=context(projects=readable),
                variant_id=INSERTION,
                payload=SmallVariantReviewUpdate(
                    classification=LP,
                    classified_for=ClassifiedFor(**CONDITION),
                    class_difference_reason="Seen in a healthy relative.",
                ),
                user=SimpleNamespace(id=None, username="analyst", email="a@example.org"),  # type: ignore[arg-type]
            )
        async with sm() as s:
            event = (
                await s.execute(
                    text(
                        "SELECT summary, after, metadata FROM clinical_audit_events WHERE family_id = CAST(:f AS uuid) "
                        "AND action = 'classification'"
                    ),
                    {"f": own},
                )
            ).mappings().one()
            stored = (
                await s.execute(
                    text(
                        "SELECT alleles, classified_for FROM small_variant_reviews "
                        "WHERE family_id = CAST(:f AS uuid) AND analysis = :a"
                    ),
                    {"f": own, "a": SR},
                )
            ).mappings().one()
        assert event["summary"].endswith("differs from an earlier class in CoGA, reason: Seen in a healthy relative.")
        assert event["metadata"]["class_difference"] == {
            "review_ids": [shared_review],
            "reason": "Seen in a healthy relative.",
        }
        assert {own_other, same_review}.isdisjoint(event["metadata"]["class_difference"]["review_ids"])
        assert dict(stored) == {"alleles": record_alleles(INSERTION), "classified_for": CONDITION}
        assert event["after"]["classified_for"] == CONDITION

    run_closing_stores(_run, init_schema=True)
