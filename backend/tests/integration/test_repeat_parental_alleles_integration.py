"""The parent each repeat allele of a child fits, on real Postgres (``repeat_parental_alleles``).

A son and his parents, each with a TRGT VCF the real import stored: at FXN his expansion changed
length from his mother's and his other allele is his father's; his FMR1 expansion can only be from
his mother; at HTT his father's file reads the locus over another region, so he is not compared there.

The family table reads it from the stored rows and the recorded relationships. A review of FXN and
one of FMR1 freeze the reading; once the man is no longer recorded as the father, the review of FXN
is of a call that changed, and that of FMR1 stands.

Synthetic data only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets
it. Only Postgres is needed.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.tests.integration._datastores import TRGT_VCF_HEADER, admin_account, run_closing_stores, trgt_family
from backend.tests.integration._signed_analyses import fresh_project

pytestmark = pytest.mark.integration

# Each member's calls: (chrom, start, end, TRID, motif, GT:AL:MC).
_FXN = ("chr9", 69037286, 69037304, "FRDA_FXN", "GAA")
_FMR1 = ("chrX", 147912049, 147912111, "FXS_FMR1", "CGG")
_HTT = ("chr4", 3074876, 3074933, "HD_HTT", "CAG")
_CALLS = {
    "SON": [(*_FXN, "1/2:30,2400:10,800"), (*_FMR1, "1/1:900,900:300,300"), (*_HTT, "1/2:57,69:19,23")],
    "MOTHER": [(*_FXN, "1/2:27,2100:9,700"), (*_FMR1, "1/2:90,246:30,82"), (*_HTT, "1/2:57,90:19,30")],
    "FATHER": [
        (*_FXN, "1/2:30,45:10,15"),
        (*_FMR1, "0/0:84,84:28,28"),
        ("chr4", 3074876, 3074966, "HD_HTT", "CAG", "1/2:69,48:23,16"),
    ],
}


def _vcf(sample_id: str, calls: list[Any]) -> str:
    return TRGT_VCF_HEADER.format(column=sample_id) + "".join(
        f"{chrom}\t{start}\t.\tN\t<TR>\t.\t.\tTRID={trid};END={end};MOTIFS={motif};STRUC=<TR>\tGT:AL:MC\t{genotype}\n"
        for chrom, start, end, trid, motif, genotype in calls
    )


def test_the_reading_follows_the_stored_calls_and_the_recorded_parents() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.schemas import RepeatExpansionReviewUpdate
    from backend.app.services.family_metadata_context import build_family_metadata_context
    from backend.app.services.finding_review_pg import REPEAT, attach_repeat_reviews, upsert_finding_review
    from backend.app.services.repeat_expansion_pg import (
        get_family_repeat_expansion_table_response,
        ingest_trgt_text,
        seed_builtin_repeat_catalog,
    )

    tag = uuid4().hex[:8].upper()
    label = f"FAM-{tag}"

    async def _exercise() -> tuple[Any, Any]:
        async with get_postgres_sessionmaker()() as session:
            await seed_builtin_repeat_catalog(session)
            # A name whose pseudo-autosomal regions CoGA knows: FMR1 lies outside them.
            project, _assembly, _species = await fresh_project(session, f"project {tag}", f"GRCh38.p{int(tag, 16)}")
            family_uuid, contexts = await trgt_family(
                session, label, {"SON": "male", "MOTHER": "female", "FATHER": "male"}
            )
            await session.execute(
                text("INSERT INTO family_projects (family_id, project_id) VALUES (CAST(:f AS uuid), CAST(:p AS uuid))"),
                {"f": family_uuid, "p": project},
            )
            for name, role in (("SON", "proband"), ("MOTHER", "mother"), ("FATHER", "father")):
                await session.execute(
                    text(
                        "INSERT INTO family_members (family_id, sample_id, role) "
                        "VALUES (CAST(:f AS uuid), CAST(:s AS uuid), :role)"
                    ),
                    {"f": family_uuid, "s": contexts[name].sample_uuid, "role": role},
                )
                if name != "SON":
                    await session.execute(
                        text(
                            "INSERT INTO family_relationships "
                            "(family_id, relationship_type, sample_id_a, sample_id_b, role_a, role_b) VALUES "
                            "(CAST(:f AS uuid), 'parent_child', CAST(:a AS uuid), CAST(:b AS uuid), :role, 'child')"
                        ),
                        {
                            "f": family_uuid, "a": contexts[name].sample_uuid,
                            "b": contexts["SON"].sample_uuid, "role": role,
                        },
                    )
            user = await admin_account(session, f"admin-{tag}")
            await session.commit()
            for name, calls in _CALLS.items():
                await ingest_trgt_text(
                    session,
                    sample_context=contexts[name],
                    text_value=_vcf(contexts[name].sample_id, calls),
                    metadata={"source": "trgt", "filename": f"{name}.vcf"},
                )

            async def table() -> Any:
                context = await build_family_metadata_context(session, family_identifier=label, user=user)
                read = await get_family_repeat_expansion_table_response(session, context=context)
                await attach_repeat_reviews(session, context, read)
                return {locus.locus_id: locus for locus in read.loci}

            context = await build_family_metadata_context(session, family_identifier=label, user=user)
            for locus_id in ("FRDA_FXN", "FXS_FMR1"):
                await upsert_finding_review(
                    session,
                    kind=REPEAT,
                    context=context,
                    key=locus_id,
                    payload=RepeatExpansionReviewUpdate(classification="pathogenic_expansion", expected_updated_at=None),
                    user=user,
                )
            as_recorded = await table()
            await session.execute(
                text("UPDATE family_relationships SET active = false WHERE family_id = CAST(:f AS uuid) AND role_a = 'father'"),
                {"f": family_uuid},
            )
            await session.commit()
            return as_recorded, await table()

    as_recorded, corrected = run_closing_stores(_exercise, init_schema=True)

    def reading(table: Any, locus_id: str) -> Any:
        call = table[locus_id].calls[f"{label}-SON"]
        return (
            call.parental_fit.compared_with,
            call.parental_fit.result,
            [[(parent.role, parent.match, parent.repeat_count) for parent in allele.parents] for allele in call.alleles],
        )

    not_compared = ("father", "not_compared", None)
    assert reading(as_recorded, "FRDA_FXN") == (
        ["mother", "father"],
        "fits",
        [[("father", "fits", 10)], [("mother", "changed", 700)]],
    )
    from_mother = (["mother"], "fits", [[("mother", "changed", 82)]])
    assert reading(as_recorded, "FXS_FMR1") == from_mother
    assert reading(as_recorded, "HD_HTT") == (["mother"], "fits", [[("mother", "fits", 19)], [not_compared]])
    assert {locus_id: as_recorded[locus_id].review.drift.status for locus_id in ("FRDA_FXN", "FXS_FMR1")} == {
        "FRDA_FXN": "unchanged",
        "FXS_FMR1": "unchanged",
    }

    # His 10 repeats are one unit from his mother's 9, so either allele may be hers.
    assert reading(corrected, "FRDA_FXN") == (
        ["mother"],
        "fits",
        [[("mother", "fits", 9), not_compared], [("mother", "changed", 700), not_compared]],
    )
    assert reading(corrected, "FXS_FMR1") == from_mother
    assert {locus_id: corrected[locus_id].review.drift.status for locus_id in ("FRDA_FXN", "FXS_FMR1")} == {
        "FRDA_FXN": "changed",
        "FXS_FMR1": "unchanged",
    }
