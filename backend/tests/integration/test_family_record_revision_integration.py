"""The family record revision moves on every write of the family's rows the signed record reads.

``family_record_changes`` (04_traceability.sql) gains one row per family and transaction from the
statement-level triggers on each table the record reads and nothing else versions, and the
revision is their count (``family_record_revision``). For every such table, an insert, an update
and a delete, each in a transaction of its own and run as the restricted runtime role
``coga_app`` (so the app can make them with the triggers in place), move the family's revision
by one and leave another family's as it was. A bulk statement over two families moves each once;
two writers of one family do not wait for each other and both count; a deleted family's revision
goes with it.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py).
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.tests.integration._datastores import (
    admin_account,
    fresh_assembly,
    fresh_family,
    fresh_species,
    run_closing_stores,
)

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class _Writes:
    insert: str
    update: str
    delete: str


# Per table: an insert, an update and a delete of one row of the family ``:fam`` (its samples
# ``:s1`` and ``:s2``, its indication at position 1; ``:asm``, ``:project``, ``:project2``,
# ``:panel`` and ``:delivery`` are shared). Each is a whole statement the app could run.
_TABLES: dict[str, _Writes] = {
    "family_projects": _Writes(
        "INSERT INTO family_projects (family_id, project_id) VALUES (:fam, :project)",
        "UPDATE family_projects SET project_id = :project2 WHERE family_id = :fam",
        "DELETE FROM family_projects WHERE family_id = :fam",
    ),
    "family_members": _Writes(
        "INSERT INTO family_members (family_id, sample_id, role) VALUES (:fam, :s2, 'sibling')",
        "UPDATE family_members SET clinical_status = 'affected' WHERE family_id = :fam AND sample_id = :s2",
        "DELETE FROM family_members WHERE family_id = :fam AND sample_id = :s2",
    ),
    "family_indications": _Writes(
        "INSERT INTO family_indications (family_id, position, label) VALUES (:fam, 2, 'I2')",
        "UPDATE family_indications SET inheritance_model = 'AR' WHERE family_id = :fam AND position = 2",
        "DELETE FROM family_indications WHERE family_id = :fam AND position = 2",
    ),
    "family_indication_members": _Writes(
        "INSERT INTO family_indication_members (indication_id, family_id, sample_id) "
        "SELECT id, family_id, :s1 FROM family_indications WHERE family_id = :fam AND position = 1",
        "UPDATE family_indication_members SET clinical_status = 'affected' WHERE family_id = :fam",
        "DELETE FROM family_indication_members WHERE family_id = :fam",
    ),
    "samples": _Writes(
        "INSERT INTO samples (sample_id, family_id, sex) VALUES (:label || '-EXTRA', :fam, 'und')",
        "UPDATE samples SET sex = 'female' WHERE sample_id = :label || '-EXTRA'",
        "DELETE FROM samples WHERE sample_id = :label || '-EXTRA'",
    ),
    "family_relationships": _Writes(
        "INSERT INTO family_relationships (family_id, relationship_type, sample_id_a, sample_id_b) "
        "VALUES (:fam, 'couple', :s1, :s2)",
        "UPDATE family_relationships SET active = false WHERE family_id = :fam",
        "DELETE FROM family_relationships WHERE family_id = :fam",
    ),
    "family_annotation_manifest": _Writes(
        "INSERT INTO family_annotation_manifest (family_id, analysis_type) VALUES (:fam, 'wgs')",
        "UPDATE family_annotation_manifest SET modules = '{\"vep\": \"1\"}' WHERE family_id = :fam",
        "DELETE FROM family_annotation_manifest WHERE family_id = :fam",
    ),
    "marked_searches": _Writes(
        "INSERT INTO marked_searches (family_id, analysis, kind, name, search, variants_version, structure_hash, "
        "marked_by, marked_at) VALUES (:fam, 'wgs', 'small_variants', 'S', '{}', '1:1', 'h', 'analyst', now())",
        "UPDATE marked_searches SET name = 'T' WHERE family_id = :fam",
        "DELETE FROM marked_searches WHERE family_id = :fam",
    ),
    "family_analysis_gene_panels": _Writes(
        "INSERT INTO family_analysis_gene_panels (family_id, analysis, panel_id, set_by) "
        "VALUES (:fam, 'wgs', :panel, 'analyst')",
        "UPDATE family_analysis_gene_panels SET set_at = now() WHERE family_id = :fam",
        "DELETE FROM family_analysis_gene_panels WHERE family_id = :fam",
    ),
    "individual_hpo": _Writes(
        "INSERT INTO individual_hpo (family_id, sample_id, hpo_id, status) VALUES (:fam, :s1, :hpo, 'present')",
        "UPDATE individual_hpo SET status = 'absent' WHERE family_id = :fam",
        "DELETE FROM individual_hpo WHERE family_id = :fam",
    ),
    "family_analysis_requests": _Writes(
        "INSERT INTO family_analysis_requests (family_id, analysis, request_id) VALUES (:fam, 'wgs', 'R-1')",
        "UPDATE family_analysis_requests SET request_id = 'R-2' WHERE family_id = :fam",
        "DELETE FROM family_analysis_requests WHERE family_id = :fam",
    ),
    "family_analysis_pregnancies": _Writes(
        "INSERT INTO family_analysis_pregnancies (family_id, analysis, set_by_analyst) VALUES (:fam, 'monogenic_nipt:ZW1', FALSE)",
        "UPDATE family_analysis_pregnancies SET gestational_age = '12+3' WHERE family_id = :fam",
        "DELETE FROM family_analysis_pregnancies WHERE family_id = :fam",
    ),
    "family_package_deliveries": _Writes(
        "INSERT INTO family_package_deliveries (family_id, analysis, delivery_id, reference_delivery_id, import_mode) "
        "VALUES (:fam, 'wgs', :delivery, :delivery, 'overwrite')",
        "UPDATE family_package_deliveries SET import_mode = 'update' WHERE family_id = :fam",
        "DELETE FROM family_package_deliveries WHERE family_id = :fam",
    ),
    "repeat_expansions": _Writes(
        'INSERT INTO repeat_expansions (sample_id, family_id, locus_id, gene, display_name, disease, chr, start, "end") '
        "VALUES (:s1, :fam, 'L1', 'G1', 'L1', 'D1', 'chr1', 1, 2)",
        "UPDATE repeat_expansions SET gene = 'G2' WHERE family_id = :fam",
        "DELETE FROM repeat_expansions WHERE family_id = :fam",
    ),
    "sample_paraphase_results": _Writes(
        "INSERT INTO sample_paraphase_results (sample_id, family_id, gene_symbol, payload) VALUES (:s1, :fam, 'SMN1', '{}')",
        "UPDATE sample_paraphase_results SET payload = '{\"total_cn\": 2}' WHERE family_id = :fam",
        "DELETE FROM sample_paraphase_results WHERE family_id = :fam",
    ),
    "sample_gene_depths": _Writes(
        "INSERT INTO sample_gene_depths (sample_id, family_id, analysis, filename, region_length, genes) "
        "VALUES (:s1, :fam, 'wgs', 'S1.regions.bed.gz', 500, '{}')",
        "UPDATE sample_gene_depths SET region_length = 1000 WHERE family_id = :fam",
        "DELETE FROM sample_gene_depths WHERE family_id = :fam",
    ),
    "sample_interval_track_sources": _Writes(
        "INSERT INTO sample_interval_track_sources (sample_id, family_id, track_type) VALUES (:s1, :fam, 'coverage')",
        "UPDATE sample_interval_track_sources SET source = 'bed' WHERE family_id = :fam",
        "DELETE FROM sample_interval_track_sources WHERE family_id = :fam",
    ),
    "small_variant_reviews": _Writes(
        "INSERT INTO small_variant_reviews (family_id, analysis, variant_id, alleles, updated_by) VALUES (:fam, 'wgs', '1-1-A-T', '1-1-A-T', 'u')",
        "UPDATE small_variant_reviews SET tags = '[\"Candidate\"]' WHERE family_id = :fam",
        "DELETE FROM small_variant_reviews WHERE family_id = :fam",
    ),
    "structural_variant_reviews": _Writes(
        "INSERT INTO structural_variant_reviews (family_id, analysis, updated_by) VALUES (:fam, 'wgs', 'u')",
        "UPDATE structural_variant_reviews SET classification = 'Pathogenic' WHERE family_id = :fam",
        "DELETE FROM structural_variant_reviews WHERE family_id = :fam",
    ),
    "repeat_expansion_reviews": _Writes(
        "INSERT INTO repeat_expansion_reviews (family_id, assembly_id, locus_id, updated_by) VALUES (:fam, :asm, 'L1', 'u')",
        "UPDATE repeat_expansion_reviews SET note = 'n', note_updated_by = 'u', note_updated_at = now() WHERE family_id = :fam",
        "DELETE FROM repeat_expansion_reviews WHERE family_id = :fam",
    ),
    "cnipt_target_assessments": _Writes(
        "INSERT INTO cnipt_target_assessments (family_id, sample_id, target, assessment, assessed_verdict, "
        "assessed_reasons, updated_by, updated_at) "
        "VALUES (:fam, :s1, '21', 'agreed', 'high_risk', '[]', 'u', now())",
        "UPDATE cnipt_target_assessments SET note = 'n' WHERE family_id = :fam",
        "DELETE FROM cnipt_target_assessments WHERE family_id = :fam",
    ),
    "pgt_embryo_conclusions": _Writes(
        "INSERT INTO pgt_embryo_conclusions (family_id, sample_id, results, chromosomes, made_of, updated_by, updated_at) "
        "VALUES (:fam, :s1, '[]', 'not_requested', '{}', 'u', now())",
        "UPDATE pgt_embryo_conclusions SET note = 'n' WHERE family_id = :fam",
        "DELETE FROM pgt_embryo_conclusions WHERE family_id = :fam",
    ),
    "paraphase_reviews": _Writes(
        "INSERT INTO paraphase_reviews (family_id, assembly_id, gene_symbol, updated_by) VALUES (:fam, :asm, 'SMN1', 'u')",
        "UPDATE paraphase_reviews SET note = 'n', note_updated_by = 'u', note_updated_at = now() WHERE family_id = :fam",
        "DELETE FROM paraphase_reviews WHERE family_id = :fam",
    ),
}

_UUID_PARAMS = re.compile(r":(fam|s1|s2|asm|project2|project|panel|delivery)\b")


def _sql(statement: str) -> Any:
    """``statement`` with each UUID parameter cast, as the app's statements bind them."""
    return text(_UUID_PARAMS.sub(r"CAST(:\1 AS uuid)", statement))


async def _sample(session: Any, family_uuid: str, sample_id: str) -> str:
    return (
        await session.execute(
            text("INSERT INTO samples (sample_id, family_id, sex) VALUES (:s, CAST(:f AS uuid), 'und') RETURNING id::text"),
            {"s": sample_id, "f": family_uuid},
        )
    ).scalar_one()


async def _project(session: Any, species: str, assembly: str) -> str:
    return (
        await session.execute(
            text(
                "INSERT INTO projects (name, species_id, assembly_id) "
                "VALUES (:n, CAST(:s AS uuid), CAST(:a AS uuid)) RETURNING id::text"
            ),
            {"n": f"P-{uuid4().hex[:8]}", "s": species, "a": assembly},
        )
    ).scalar_one()


async def _context() -> dict[str, dict[str, Any]]:
    """Two families (each with two samples, the first a member, and an indication) and the shared
    rows, committed as the owner: per family the parameters the statements of ``_TABLES`` take."""
    from backend.app.core.postgres import get_postgres_sessionmaker

    tag = uuid4().hex[:8]
    async with get_postgres_sessionmaker()() as session:
        species = await fresh_species(session, f"species-{tag}")
        assembly = await fresh_assembly(session, species, f"asm-{tag}")
        user = await admin_account(session, f"revision-{tag}")
        shared = {
            "asm": assembly,
            "hpo": (
                await session.execute(
                    text("INSERT INTO hpo_term (hpo_id, label) VALUES (:t, 'A term') RETURNING hpo_id"),
                    {"t": f"HP:{int(tag, 16) % 10**7:07d}"},
                )
            ).scalar_one(),
            "project": await _project(session, species, assembly),
            "project2": await _project(session, species, assembly),
            "panel": (
                await session.execute(
                    text("INSERT INTO gene_panels (name, created_by) VALUES (:n, CAST(:u AS uuid)) RETURNING id::text"),
                    {"n": f"panel-{tag}", "u": user.id},
                )
            ).scalar_one(),
            "delivery": (
                await session.execute(
                    text(
                        "INSERT INTO import_deliveries (watch_root, folder_path, folder_name, package_fingerprint, state) "
                        "VALUES ('/w', :p, 'F', :fp, 'imported') RETURNING id::text"
                    ),
                    {"p": f"/w/F-{tag}", "fp": uuid4().hex * 2},
                )
            ).scalar_one(),
        }
        families: dict[str, dict[str, Any]] = {}
        for name in ("A", "B"):
            label = f"REV-{name}-{tag}"
            family = await fresh_family(session, label)
            first = await _sample(session, family, f"{label}-PROBAND")
            second = await _sample(session, family, f"{label}-MOTHER")
            await session.execute(
                text("INSERT INTO family_members (family_id, sample_id, role) VALUES (CAST(:f AS uuid), CAST(:s AS uuid), 'proband')"),
                {"f": family, "s": first},
            )
            await session.execute(
                text("INSERT INTO family_indications (family_id, position, label) VALUES (CAST(:f AS uuid), 1, 'I1')"),
                {"f": family},
            )
            families[name] = {**shared, "fam": family, "s1": first, "s2": second, "label": label}
        await session.commit()
    return families


async def _revisions(*families: dict[str, Any]) -> list[int]:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.family_record_revision import family_record_revision

    async with get_postgres_sessionmaker()() as session:
        return [await family_record_revision(session, family["fam"]) for family in families]


async def _as_app(statement: Any, params: dict[str, Any]) -> None:
    """``statement`` in a transaction of its own, as coga_app, committed."""
    from backend.app.core.postgres import get_postgres_sessionmaker

    async with get_postgres_sessionmaker()() as session:
        await session.execute(text("SET LOCAL ROLE coga_app"))
        await session.execute(statement, params)
        await session.commit()


@pytest.mark.parametrize("table", sorted(_TABLES))
def test_each_write_moves_the_family_revision_and_no_other(table: str) -> None:
    async def _body() -> list[tuple[str, list[int], list[int]]]:
        families = await _context()
        moved = []
        for step in ("insert", "update", "delete"):
            before = await _revisions(families["A"], families["B"])
            await _as_app(_sql(getattr(_TABLES[table], step)), families["A"])
            moved.append((step, before, await _revisions(families["A"], families["B"])))
        return moved

    for step, (a_before, b_before), (a_after, b_after) in run_closing_stores(_body, init_schema=True):
        assert a_after == a_before + 1, (table, step)
        assert b_after == b_before, (table, step)


def test_the_family_row_moves_its_own_revision_and_its_delete_removes_it() -> None:
    async def _body() -> dict[str, Any]:
        from backend.app.core.postgres import get_postgres_sessionmaker

        families = await _context()
        a, b = families["A"], families["B"]
        before = await _revisions(a, b)
        await _as_app(_sql("UPDATE families SET pedigree = 'r' WHERE id = :fam"), a)
        updated = await _revisions(a, b)
        new_label = f"REV-NEW-{uuid4().hex[:8]}"
        await _as_app(text("INSERT INTO families (family_id) VALUES (:f)"), {"f": new_label})
        async with get_postgres_sessionmaker()() as session:
            new_family = (
                await session.execute(text("SELECT id::text FROM families WHERE family_id = :f"), {"f": new_label})
            ).scalar_one()
        made = await _revisions({"fam": new_family})
        await _as_app(_sql("DELETE FROM families WHERE id = :fam"), a)
        async with get_postgres_sessionmaker()() as session:
            left = (
                await session.execute(
                    text("SELECT count(*) FROM family_record_changes WHERE family_id = CAST(:f AS uuid)"),
                    {"f": a["fam"]},
                )
            ).scalar_one()
        return {"before": before, "updated": updated, "made": made, "left": left, "b": await _revisions(b)}

    facts = run_closing_stores(_body, init_schema=True)
    assert facts["updated"] == [facts["before"][0] + 1, facts["before"][1]]
    assert facts["made"] == [1]
    # The cascade of the delete over the family's samples, members and calls leaves no row behind.
    assert facts["left"] == 0
    assert facts["b"] == [facts["before"][1]]


def test_a_delivery_moves_the_revision_of_the_families_whose_package_names_it() -> None:
    async def _body() -> tuple[list[int], list[int], list[int], list[int]]:
        families = await _context()
        a, b = families["A"], families["B"]
        await _as_app(_sql(_TABLES["family_package_deliveries"].insert), a)
        before = await _revisions(a, b)
        # The watcher's mark of each round, which the record does not read.
        await _as_app(_sql("UPDATE import_deliveries SET last_seen_at = now(), missing_rounds = 0 WHERE id = :delivery"), a)
        seen = await _revisions(a, b)
        await _as_app(
            _sql(
                "UPDATE import_deliveries SET state = 'changed_after_import', source_change = '{\"gone\": false}' "
                "WHERE id = :delivery"
            ),
            a,
        )
        changed = await _revisions(a, b)
        await _as_app(
            text(
                "INSERT INTO import_deliveries (watch_root, folder_path, folder_name, package_fingerprint, state) "
                "VALUES ('/w', :p, 'G', :fp, 'ready')"
            ),
            {"p": f"/w/G-{uuid4().hex}", "fp": uuid4().hex * 2},
        )
        return before, seen, changed, await _revisions(a, b)

    before, seen, changed, unnamed = run_closing_stores(_body, init_schema=True)
    assert seen == before
    assert changed == [before[0] + 1, before[1]]
    # A delivery no family's package names is no family's record.
    assert unnamed == changed


def test_the_clinical_audit_trail_moves_the_revision_on_insert() -> None:
    async def _body() -> tuple[list[int], list[int]]:
        families = await _context()
        a, b = families["A"], families["B"]
        before = await _revisions(a, b)
        await _as_app(
            _sql(
                "INSERT INTO clinical_audit_events (family_id, family_identifier, actor, action, row_hash) "
                "VALUES (:fam, :label, 'u', 'panel_applied', :hash)"
            ),
            {**a, "hash": uuid4().hex * 2},
        )
        return before, await _revisions(a, b)

    before, after = run_closing_stores(_body, init_schema=True)
    assert after == [before[0] + 1, before[1]]


def test_one_statement_over_two_families_moves_each_once() -> None:
    async def _body() -> tuple[list[int], list[int]]:
        families = await _context()
        a, b = families["A"], families["B"]
        before = await _revisions(a, b)
        await _as_app(
            text(
                "INSERT INTO small_variant_reviews (family_id, analysis, variant_id, alleles, updated_by) "
                "SELECT f, 'wgs', v, v, 'u' FROM unnest(CAST(:families AS uuid[])) AS f, "
                "unnest(ARRAY['1-1-A-T', '1-2-A-T', '1-3-A-T']) AS v"
            ),
            {"families": [a["fam"], b["fam"]]},
        )
        return before, await _revisions(a, b)

    before, after = run_closing_stores(_body, init_schema=True)
    assert after == [before[0] + 1, before[1] + 1]


def test_two_writers_of_one_family_do_not_wait_for_each_other_and_both_count() -> None:
    async def _body() -> tuple[int, int, int]:
        from backend.app.core.postgres import get_postgres_sessionmaker

        families = await _context()
        a = families["A"]
        (before,) = await _revisions(a)
        insert = _sql(
            "INSERT INTO small_variant_reviews (family_id, analysis, variant_id, alleles, updated_by) VALUES (:fam, 'wgs', :v, :v, 'u')"
        )
        sessionmaker = get_postgres_sessionmaker()
        async with sessionmaker() as first, sessionmaker() as second:
            await first.execute(text("SET LOCAL ROLE coga_app"))
            await first.execute(insert, {**a, "v": "1-1-A-T"})
            # The first writer holds its transaction open: the second neither waits for it nor
            # fails, and commits first.
            await second.execute(text("SET LOCAL ROLE coga_app"))
            await second.execute(text("SET LOCAL lock_timeout = '2s'"))
            await asyncio.wait_for(second.execute(insert, {**a, "v": "1-2-A-T"}), timeout=10)
            await second.commit()
            (between,) = await _revisions(a)
            await first.commit()
        (after,) = await _revisions(a)
        return before, between, after

    before, between, after = run_closing_stores(_body, init_schema=True)
    assert between == before + 1
    assert after == before + 2
