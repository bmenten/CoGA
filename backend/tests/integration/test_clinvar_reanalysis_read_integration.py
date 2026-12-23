"""The ClinVar re-analysis list's two reads, on real Postgres: of a family signed in two
versions of each of two analysis types only the latest version of each analysis is read, with
the snapshot paths the list uses (assembly, reported variants, the drift section's entries, the
ClinVar release, the members, the gene panels);
and the reviews are read with the family's analyses once. The sign-outs are written straight
into ``report_signouts`` with synthetic snapshots; the release lookup is not involved. Skipped
unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from uuid import uuid4

from backend.tests._signed_record_fixture import drift_entry, reported_variant, small_evidence
from backend.tests.integration._datastores import fresh_assembly, fresh_species, run_closing_stores

_SIGNED_AT = datetime(2026, 11, 21, tzinfo=timezone.utc)
_NOW_VALUE = {
    "alt": "G", "status": "in_release", "release": "2026-11-15", "classification": "pathogenic",
    "review_status": "criteria provided, single submitter", "stars": 1,
}


def test_the_latest_version_of_each_analysis_is_read_with_the_paths_the_list_uses() -> None:
    from sqlalchemy import text

    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services import clinvar_reanalysis as reanalysis
    from backend.app.services.signed_analyses import classified_variant_reviews, latest_signed_analyses

    tag = uuid4().hex[:12]
    label = f"reanalysis-read-{tag}"

    # (analysis type, version, reported variant, drift entry naming the variant's value at sign-out)
    signouts = [
        ("snv", 1, "1-1-A-G", None),
        ("snv", 2, "1-2-A-G", _NOW_VALUE),
        ("sv", 3, "1-3-A-G", None),
        ("sv", 4, "1-4-A-G", None),
    ]

    async def _run() -> None:
        sm = get_postgres_sessionmaker()
        async with sm() as s:
            species = await fresh_species(s, f"reanalysis-read {tag}")
            assembly = await fresh_assembly(s, species, f"REANALYSISREAD{tag}")
            project = (
                await s.execute(
                    text(
                        "INSERT INTO projects (name, species_id, assembly_id) "
                        "VALUES (:n, CAST(:s AS uuid), CAST(:a AS uuid)) RETURNING id::text"
                    ),
                    {"n": f"reanalysis-read {tag}", "s": species, "a": assembly},
                )
            ).scalar_one()
            family = (
                await s.execute(
                    text("INSERT INTO families (family_id, metadata) VALUES (:f, '{}'::jsonb) RETURNING id::text"),
                    {"f": label},
                )
            ).scalar_one()
            await s.execute(
                text("INSERT INTO family_projects (family_id, project_id) VALUES (CAST(:f AS uuid), CAST(:p AS uuid))"),
                {"f": family, "p": project},
            )
            for analysis, version, variant_id, drifted in signouts:
                snapshot = {
                    "analysis_type": analysis,
                    "assembly": "GRCh38",
                    "reported_variants": [reported_variant(variant_id)],
                    "drift": {
                        "drifted": []
                        if drifted is None
                        else [drift_entry(variant_id, clinvar_coga_to=[drifted])]
                    },
                    "reference_data": {"clinvar_coga": None},
                    "members": {"members": []},
                    "gene_panels": {"applied": []},
                    "padding": ["not read by the list"] * 50,
                }
                await s.execute(
                    text(
                        "INSERT INTO report_signouts (family_id, family_identifier, version, signed_out_by, "
                        "signed_out_at, content_hash, snapshot, row_hash) "
                        "VALUES (CAST(:f AS uuid), :l, :v, 'test', :at, :h, CAST(:s AS jsonb), 'row')"
                    ),
                    {"f": family, "l": label, "v": version, "at": _SIGNED_AT, "h": f"{version:x}" * 64, "s": json.dumps(snapshot)},
                )
            # A review of each variant, shared by the analyses, with its evidence frozen before the sign-out.
            for variant_id in ("1-1-A-G", "1-2-A-G", "1-3-A-G", "1-5-A-G"):
                await s.execute(
                    text(
                        "INSERT INTO small_variant_reviews (family_id, analysis, variant_id, alleles, classification, "
                        "acmg_evidence_snapshot, updated_by) "
                        "VALUES (CAST(:f AS uuid), '', :v, :v, 'VUS', CAST(:e AS jsonb), 'reviewer')"
                    ),
                    {"f": family, "v": variant_id, "e": json.dumps(small_evidence())},
                )
            await s.commit()

        async with sm() as s:
            signed = await latest_signed_analyses(s, project)
            reviews = await classified_variant_reviews(s, signed)
        classified = [frozen for item in signed for frozen in reanalysis._classified(item, reviews[item.key])]

        by_analysis = {item.analysis: item for item in signed}
        assert sorted(by_analysis) == ["snv", "sv"]
        assert [(i.version, i.assembly) for i in (by_analysis["snv"], by_analysis["sv"])] == [(2, "GRCh38"), (4, "GRCh38")]
        assert [e.variant_id for e in by_analysis["snv"].reported_variants] == ["1-2-A-G"]
        assert [e.variant_id for e in by_analysis["sv"].reported_variants] == ["1-4-A-G"]
        assert list(by_analysis["snv"].at_signout) == ["1-2-A-G"]
        assert by_analysis["sv"].at_signout == {}
        assert len(signed) == 2
        # Each analysis reads every shared review its record does not report.
        assert sorted((f.signed.analysis, f.variant_id, f.classification) for f in classified) == [
            ("snv", "1-1-A-G", "VUS - class 3"),
            ("snv", "1-3-A-G", "VUS - class 3"),
            ("snv", "1-5-A-G", "VUS - class 3"),
            ("sv", "1-1-A-G", "VUS - class 3"),
            ("sv", "1-2-A-G", "VUS - class 3"),
            ("sv", "1-3-A-G", "VUS - class 3"),
            ("sv", "1-5-A-G", "VUS - class 3"),
        ]

    run_closing_stores(_run, init_schema=True)
