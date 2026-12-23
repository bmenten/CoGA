"""The alleles ClinVar has classified (likely) pathogenic since an analysis was signed, carried and
not reviewed, on real Postgres and ClickHouse (``clinvar_new_pathogenic``).

Three ClinVar releases are loaded through the real load job (NCBI stood in for, the synthetic file
of ``fixtures/clinvar``): one in which the alleles are of uncertain significance, one that
classifies them pathogenic, and one that says the same. Each keeps the release since which an
allele is pathogenic. Two families' calls are written through the import's write path, and their
sign-outs straight into ``report_signouts`` with the sections the list reads. Then the project's
list names, for each version signed with the first release, the allele an affected member
carries; it leaves out the reported, the classified, the imputed, the single-star one and the one
that was pathogenic at the sign-out, and only counts the one outside the signed panel. A version
signed with the second release lists nothing. Skipped unless ``RUN_INTEGRATION=1`` (see
conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, datetime, timezone
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.tests._signed_record_fixture import complete_snapshot, reported_variant, small_evidence
from backend.tests.integration._clinvar_source import (
    StandInNcbi,
    clinvar_file,
    load_clinvar_release,
    stand_in_ncbi,
)
from backend.tests.integration._datastores import (
    admin_account,
    run_closing_stores,
    small_variant,
    write_small_variants,
)
from backend.tests.integration._signed_analyses import fresh_project, remove_project, signed_family

pytestmark = pytest.mark.integration

_UNCERTAIN, _PATHOGENIC, _SAME = date(2026, 11, 8), date(2026, 11, 15), date(2026, 11, 22)
_SIGNED_AT = datetime(2026, 11, 9, tzinfo=timezone.utc)
_TWO_STARS = "criteria_provided,_multiple_submitters,_no_conflicts"
# The fixture's alleles, by VariationID: SYNG1, two stars; SYNG1 and SYNG2, an expert panel;
# SYNG3; chrX, a practice guideline; the mtDNA, one star; SYNG4, written CTT CT.
_LISTED, _REPORTED, _OTHER_ALT = "1-1000100-G-A", "1-1000200-AG-A", "2-2000100-C-G,T"
_ALWAYS, _ONE_STAR, _CLASSIFIED = "X-3000100-G-C", "M-3243-A-G", "3-4000300-CT-C"


def _uncertain(record: str) -> str:
    """Every allele but chrX's of uncertain significance."""
    fields = record.split("\t")
    if fields[2] == "900006" or "CLNSIG=" not in record:
        return record
    return record.replace(record.split("CLNSIG=")[1].split(";")[0], "Uncertain_significance")


def _pathogenic(record: str) -> str:
    """The fixture's alleles, with SYNG3's and SYNG4's pathogenic with two stars."""
    variation = record.split("\t")[2]
    if variation not in {"900004", "900010"}:
        return record
    for value in ("Benign/Likely_benign", "Uncertain_significance"):
        record = record.replace(f"CLNSIG={value}", "CLNSIG=Pathogenic")
    return record.replace("criteria_provided,_single_submitter", _TWO_STARS)


@pytest.fixture()
def clinvar(monkeypatch: pytest.MonkeyPatch) -> tuple[Any, str, StandInNcbi]:
    return stand_in_ncbi(monkeypatch)


def test_a_project_lists_what_became_pathogenic_since_each_sign_out(clinvar: tuple[Any, str, StandInNcbi]) -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.clickhouse_variant_storage import ensure_clickhouse_variant_tables
    from backend.app.services.clinvar_new_pathogenic import _reviewed_genes, clinvar_new_pathogenic_list
    from backend.app.services.clinvar_release_store import clinvar_pathogenic_since

    jobs, assembly, ncbi = clinvar
    tag = uuid4().hex[:12]
    snapshot = complete_snapshot()
    members = [
        {"sample_id": sample, "role": role, "sex": sex, "clinical_status": status, "tissue": None, "same_individual_as": []}
        for sample, role, sex, status in (
            ("PROBAND", "proband", "male", "affected"),
            ("MOTHER", "mother", "female", "unaffected"),
        )
    ]

    def _call(variant_id: str, *, source: str = "clair3", **genotypes: str) -> Any:
        """A variant with each member's genotype (reference where none is given)."""
        record = small_variant(variant_id, [], source=source)
        [call] = record.calls
        return replace(
            record,
            gene_symbols=["SYNG1"],
            calls=[
                replace(call, sample=sample, gt=genotypes.get(sample, "0/0")) for sample in ("PROBAND", "MOTHER")
            ],
        )

    async def _load(release: date, edit: Any) -> None:
        ncbi.put(release, clinvar_file(assembly, release, edit=edit))
        job = await load_clinvar_release(jobs, assembly)
        assert (job["status"], job["release"]) == ("completed", release), job["error"]

    async def _run() -> None:
        sm = get_postgres_sessionmaker()

        async def _signed(s: Any, name: str, *, release: date, panels: list[Any]) -> str:
            return await signed_family(
                s,
                project,
                f"{name}-{tag}",
                assembly=assembly,
                signed_at=_SIGNED_AT,
                reported_variants=[] if panels else [reported_variant(_REPORTED)],
                reference_data={
                    "clinvar_coga": {**snapshot["reference_data"]["clinvar_coga"], "release": release.isoformat()}
                },
                members={"members": members},
                gene_panels={"applied": panels},
            )

        async with sm() as s:
            project, _assembly_id, species = await fresh_project(s, f"new-pathogenic {tag}", assembly)
            admin = await admin_account(s, f"new-pathogenic-{tag}")
            panel = (
                await s.execute(
                    text("INSERT INTO gene_panels (name, created_by) VALUES (:n, CAST(:u AS uuid)) RETURNING id::text"),
                    {"n": f"panel {tag}", "u": admin.id},
                )
            ).scalar_one()
            await s.execute(
                text(
                    "INSERT INTO gene_panel_versions (panel_id, version, name, gene_count, genes) "
                    "VALUES (CAST(:p AS uuid), 2, 'panel', 1, CAST(:g AS jsonb))"
                ),
                {"p": panel, "g": json.dumps(["SYNG2"])},
            )
            [applied] = snapshot["gene_panels"]["applied"]
            whole = await _signed(s, "WHOLE", release=_UNCERTAIN, panels=[])
            within = await _signed(
                s, "PANEL", release=_UNCERTAIN, panels=[{**applied, "panel_id": panel, "version": 2}]
            )
            later = await _signed(s, "LATER", release=_PATHOGENIC, panels=[])
            await s.execute(
                text(
                    "INSERT INTO small_variant_reviews (family_id, analysis, variant_id, alleles, classification, "
                    "acmg_evidence_snapshot, updated_by) "
                    "VALUES (CAST(:f AS uuid), '', :v, :v, 'VUS', CAST(:e AS jsonb), 'reviewer')"
                ),
                {"f": whole, "v": _CLASSIFIED, "e": json.dumps(small_evidence())},
            )
            await s.execute(text("DELETE FROM clinvar_load_jobs WHERE status IN ('queued', 'running')"))
            await s.commit()

        async def _list() -> Any:
            async with sm() as s:
                return await clinvar_new_pathogenic_list(s, project_id=project, user=admin)

        try:
            await ensure_clickhouse_variant_tables(assembly)
            await write_small_variants(
                assembly,
                whole,
                [project],
                [
                    _call(_LISTED, PROBAND="0/1", MOTHER="0/1"),
                    _call(_REPORTED, PROBAND="0/1"),
                    # The proband carries the record's other ALT, the mother the pathogenic one.
                    _call(_OTHER_ALT, PROBAND="0/1", MOTHER="0/2"),
                    _call(_ALWAYS, PROBAND="1"),
                    _call(_ONE_STAR, PROBAND="1"),
                    _call(_CLASSIFIED, PROBAND="0/1"),
                ],
            )
            await write_small_variants(
                assembly,
                within,
                [project],
                [
                    _call(_LISTED, PROBAND="1/1"),
                    _call(_REPORTED, PROBAND="0/1"),
                    _call(_CLASSIFIED, source="glimpse2", PROBAND="0/1"),
                ],
            )
            await write_small_variants(assembly, later, [project], [_call(_LISTED, PROBAND="0/1")])

            await _load(_UNCERTAIN, _uncertain)
            # Signed with the current release: nothing can be new.
            out = await _list()
            assert (out.items, out.off_panel, out.releases) == ([], [], {assembly: _UNCERTAIN})

            await _load(_PATHOGENIC, _pathogenic)
            first = await _list()
            await _load(_SAME, _pathogenic)
            # Pathogenic since the release that first said so, however many have since.
            since = set((await clinvar_pathogenic_since(assembly, _SAME)).values())
            assert since == {_UNCERTAIN, _PATHOGENIC}

            out = await _list()
            assert out.releases == {assembly: _SAME}
            for held in (first, out):
                assert [(item.family_id.split("-")[0], item.variant_id, item.pathogenic_since) for item in held.items] == [
                    ("PANEL", _REPORTED, _PATHOGENIC),
                    ("WHOLE", _LISTED, _PATHOGENIC),
                ]
                assert [(row.family_id.split("-")[0], row.alleles) for row in held.off_panel] == [("PANEL", 1)]
            listed = out.items[1]
            assert [(carrier.sample_id, carrier.genotype) for carrier in listed.carriers] == [("PROBAND", "0/1")]
            assert (listed.genes, listed.failed_filters, listed.clinvar_release_signed) == (["SYNG1"], [], _UNCERTAIN)
            assert (listed.clinvar_coga.classification, listed.clinvar_coga.stars) == ("Pathogenic", 2)
            # The genes of a family's reviewed variants, in which a new allele could be the second.
            genes = await _reviewed_genes(assembly, project, {whole: {_CLASSIFIED}, within: {"1-1-A-G"}})
            assert genes == {whole: {"SYNG1"}}
        finally:
            await remove_project(sm, project, species, assembly)

    run_closing_stores(_run, init_schema=True)
