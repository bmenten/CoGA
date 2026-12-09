"""The versions of the sign-out check's inputs that no family version covers move on every change.

Three inputs of a family's signed record lie outside the family's own rows, and the package folders
lie outside the database:

- **the other families' samples and members** a monogenic NIPT record's recurrence counts read
  (their cfDNA samples, the fathers of their families): every insert, update and delete of
  ``samples`` or ``family_members``, in any family and run as the restricted runtime role
  ``coga_app``, moves ``cohort_membership_revision`` by one, whichever of two writers commits
  first; a statement that changes no row, or a write of another table, leaves it;
- **the NIPT artifact list**: every change each of its writers makes (an entry added, updated or
  removed, the auto-seed, a table imported) moves ``nipt_artifact_list_version``, the head of its
  audit chain, to a value it never had; a re-save that changes nothing leaves it;
- **the package folders**: every change the sign-out's own stat walk sees (a file added, removed,
  or changed in size or modification time, the folder gone) changes the walk's ``version``, and
  the walk reads the change from the same listing; a folder walked again unchanged keeps it.

The Paraphase medical-regions catalogue, read once per worker, is versioned by its frozen identity
(``test_paraphase_pg.py``).

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.tests.integration._datastores import fresh_assembly, fresh_family, fresh_species, run_closing_stores

pytestmark = pytest.mark.integration


async def _cohort_revision() -> int:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.family_record_revision import cohort_membership_revision

    async with get_postgres_sessionmaker()() as session:
        return await cohort_membership_revision(session)


async def _as_app(statement: str, params: dict[str, Any]) -> None:
    """``statement`` in a transaction of its own, as coga_app, committed."""
    from backend.app.core.postgres import get_postgres_sessionmaker

    async with get_postgres_sessionmaker()() as session:
        await session.execute(text("SET LOCAL ROLE coga_app"))
        await session.execute(text(statement), params)
        await session.commit()


async def _cfdna_family() -> dict[str, str]:
    """Another family's plasma and father, committed as the owner: the rows a recurrence count of
    a monogenic NIPT reads of the other families."""
    from backend.app.core.postgres import get_postgres_sessionmaker

    label = f"COHORT-{uuid4().hex[:8]}"
    async with get_postgres_sessionmaker()() as session:
        family = await fresh_family(session, label)
        samples = {}
        for name in ("MOTHER", "FATHER1"):
            samples[name] = (
                await session.execute(
                    text(
                        "INSERT INTO samples (sample_id, family_id, sex) "
                        "VALUES (:s, CAST(:f AS uuid), 'und') RETURNING id::text"
                    ),
                    {"s": f"{label}-{name}", "f": family},
                )
            ).scalar_one()
        await session.commit()
    return {"fam": family, "plasma": samples["MOTHER"], "father": samples["FATHER1"], "label": label}


# Per table: an insert, an update and a delete of one row, each a statement the app could run, of
# what the recurrence counts read: a sample tagged as cfDNA, a father member made inactive.
_COHORT_WRITES: dict[str, tuple[str, str, str]] = {
    "samples": (
        "INSERT INTO samples (sample_id, family_id, sex) VALUES (:label || '-EXTRA', CAST(:fam AS uuid), 'und')",
        "UPDATE samples SET metadata = jsonb_set(metadata, '{assays}', '[\"nipt_cfdna\"]') WHERE id = CAST(:plasma AS uuid)",
        "DELETE FROM samples WHERE sample_id = :label || '-EXTRA'",
    ),
    "family_members": (
        "INSERT INTO family_members (family_id, sample_id, role) VALUES (CAST(:fam AS uuid), CAST(:father AS uuid), 'father')",
        "UPDATE family_members SET active = false WHERE family_id = CAST(:fam AS uuid) AND sample_id = CAST(:father AS uuid)",
        "DELETE FROM family_members WHERE family_id = CAST(:fam AS uuid) AND sample_id = CAST(:father AS uuid)",
    ),
}


@pytest.mark.parametrize("table", sorted(_COHORT_WRITES))
def test_each_write_of_samples_or_members_moves_the_cohort_revision(table: str) -> None:
    async def _body() -> list[tuple[int, int]]:
        family = await _cfdna_family()
        moved = []
        for statement in _COHORT_WRITES[table]:
            before = await _cohort_revision()
            await _as_app(statement, family)
            moved.append((before, await _cohort_revision()))
        return moved

    for before, after in run_closing_stores(_body, init_schema=True):
        assert after == before + 1, table


def test_the_cohort_revision_moves_for_two_writers_whichever_commits_first_and_for_nothing_else() -> None:
    async def _body() -> dict[str, int]:
        from backend.app.core.postgres import get_postgres_sessionmaker

        family = await _cfdna_family()
        start = await _cohort_revision()
        # A statement that changes no row, and a write of a table the counts do not read.
        await _as_app("UPDATE samples SET sex = 'female' WHERE sample_id = 'no such sample'", family)
        await _as_app(
            "INSERT INTO small_variant_reviews (family_id, analysis, variant_id, updated_by) "
            "VALUES (CAST(:fam AS uuid), 'wgs', '1-1-A-T', 'u')",
            family,
        )
        unmoved = await _cohort_revision()
        maker = get_postgres_sessionmaker()
        async with maker() as first, maker() as second:
            await first.execute(text("UPDATE samples SET sex = 'female' WHERE id = CAST(:plasma AS uuid)"), family)
            await second.execute(text("UPDATE samples SET sex = 'male' WHERE id = CAST(:father AS uuid)"), family)
            # The writer that began first commits last.
            await second.commit()
            one = await _cohort_revision()
            await first.commit()
        return {"start": start, "unmoved": unmoved, "one": one, "both": await _cohort_revision()}

    counts = run_closing_stores(_body, init_schema=True)
    assert counts["unmoved"] == counts["start"]
    assert counts["one"] == counts["start"] + 1
    assert counts["both"] == counts["start"] + 2


def test_every_change_of_the_nipt_artifact_list_moves_its_version_to_one_it_never_had(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.app.services import nipt_artifact_pg

    tag = uuid4().hex[:8].upper()
    assay = f"VERSION_{tag}"

    async def fake_candidates(assembly_name: str, *, min_unexplained_samples: int, **_kwargs: Any) -> Any:
        return [(f"2-200-C-T-{tag}", 6)]

    async def no_protection(*_args: Any, **_kwargs: Any) -> dict[str, str]:
        return {}

    monkeypatch.setattr(nipt_artifact_pg, "fetch_recurrent_artifact_candidates", fake_candidates)
    monkeypatch.setattr(nipt_artifact_pg, "fetch_artifact_protection_flags", no_protection)

    async def _body() -> dict[str, Any]:
        from backend.app.core.postgres import get_postgres_sessionmaker

        maker = get_postgres_sessionmaker()
        async with maker() as session:
            species = await fresh_species(session, f"artifact-version {tag}")
            assembly = await fresh_assembly(session, species, f"ARTVER{tag}")
            await session.commit()

        async def version() -> str | None:
            async with maker() as session:
                return await nipt_artifact_pg.nipt_artifact_list_version(session)

        variant = f"1-100-A-G-{tag}"
        seen = {"start": await version()}
        async with maker() as session:
            added = await nipt_artifact_pg.add_nipt_artifact(
                session, assembly_id=assembly, assay_key=assay, variant_id=variant, label="one"
            )
        seen["added"] = await version()
        async with maker() as session:
            await nipt_artifact_pg.add_nipt_artifact(
                session, assembly_id=assembly, assay_key=assay, variant_id=variant, label="two"
            )
        seen["updated"] = await version()
        async with maker() as session:
            await nipt_artifact_pg.add_nipt_artifact(
                session, assembly_id=assembly, assay_key=assay, variant_id=variant, label="two"
            )
        seen["saved_unchanged"] = await version()
        async with maker() as session:
            await nipt_artifact_pg.auto_seed_nipt_artifacts(
                session, assembly_id=assembly, assay_key=assay, min_unexplained_samples=3
            )
        seen["seeded"] = await version()
        async with maker() as session:
            await nipt_artifact_pg.import_nipt_artifact_table(
                session,
                assembly_id=assembly,
                assay_key=assay,
                text_value="variant_key\tn_cfdna_families\n3:300:G:A\t4\n",
                filename="artefacts.tsv",
            )
        seen["imported"] = await version()
        async with maker() as session:
            await nipt_artifact_pg.delete_nipt_artifact(session, artifact_id=added["id"])
        seen["removed"] = await version()
        async with maker() as session:
            listed = await nipt_artifact_pg.list_nipt_artifacts(session, assembly_id=assembly, assay_key=assay)
        return {"seen": seen, "listed": len(listed)}

    facts = run_closing_stores(_body, init_schema=True)
    seen = facts["seen"]
    # The seed and the import each wrote an entry, the delete removed the first.
    assert facts["listed"] == 2
    assert seen["saved_unchanged"] == seen["updated"]
    changes = [seen[step] for step in ("start", "added", "updated", "seeded", "imported", "removed")]
    assert None not in changes[1:]
    assert len(set(changes)) == len(changes), seen


@pytest.fixture
def import_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The import root CoGA serves a family's package folders from."""
    from backend.app.core.config import settings

    root = tmp_path / "imports"
    root.mkdir()
    monkeypatch.setattr(settings, "family_import_roots", [str(root)])
    return root


def test_every_change_the_sign_out_walk_sees_moves_the_folder_version(import_root: Path) -> None:
    from backend.app.services.family_package_fingerprint import package_listing

    folder = import_root / "WGS" / "FAM1"
    folder.mkdir(parents=True)
    (folder / "PROBAND.vcf.gz").write_bytes(b"calls")
    (folder / "PROBAND.cram").write_bytes(b"reads")
    imported = package_listing(folder)

    def touch(path: Path) -> None:
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))

    # Each change a stat walk sees: a file's size, its modification time alone, a file added, one
    # removed, the folder gone.
    changes = [
        ("size", lambda: (folder / "PROBAND.vcf.gz").write_bytes(b"other calls")),
        ("mtime", lambda: touch(folder / "PROBAND.cram")),
        ("added", lambda: (folder / "PROBAND.bam").write_bytes(b"more")),
        ("removed", lambda: (folder / "PROBAND.cram").unlink()),
        ("gone", lambda: folder.rename(import_root / "WGS" / "moved")),
    ]

    async def _body() -> list[tuple[str, str, list[dict[str, Any]]]]:
        from backend.app.core.postgres import get_postgres_sessionmaker
        from backend.app.services.package_folder_sign_out import walk_family_package_folders

        maker = get_postgres_sessionmaker()
        async with maker() as session:
            family = await fresh_family(session, f"WALK-{uuid4().hex[:8]}")
            delivery = (
                await session.execute(
                    text(
                        "INSERT INTO import_deliveries "
                        "(watch_root, folder_path, folder_name, package_fingerprint, state, file_listing) "
                        "VALUES (:root, :path, 'FAM1', :fp, 'imported', CAST(:listing AS jsonb)) RETURNING id::text"
                    ),
                    {
                        "root": str(import_root),
                        "path": str(folder),
                        "fp": imported.fingerprint.sha256,
                        "listing": json.dumps(imported.entries),
                    },
                )
            ).scalar_one()
            record = {
                "folder_path": str(folder),
                "reference_delivery": {"id": delivery, "package_fingerprint": imported.fingerprint.sha256},
            }
            await session.execute(
                text(
                    "UPDATE families SET metadata = jsonb_build_object('package_imports', "
                    "jsonb_build_object('short_read_wgs', CAST(:record AS jsonb))) WHERE id = CAST(:f AS uuid)"
                ),
                {"record": json.dumps(record), "f": family},
            )
            await session.execute(
                text(
                    "INSERT INTO family_package_deliveries "
                    "(family_id, analysis, delivery_id, reference_delivery_id, import_mode) "
                    "VALUES (CAST(:f AS uuid), 'short_read_wgs', CAST(:d AS uuid), CAST(:d AS uuid), 'new_family')"
                ),
                {"f": family, "d": delivery},
            )
            await session.commit()

        async def walked(step: str) -> tuple[str, str, list[dict[str, Any]]]:
            async with maker() as session:
                walk = await walk_family_package_folders(session, family)
            return step, walk.version, walk.changes()

        seen = [await walked("imported"), await walked("again")]
        for step, change in changes:
            change()
            seen.append(await walked(step))
        (import_root / "WGS" / "moved").rename(folder)
        (folder / "PROBAND.bam").unlink()
        (folder / "PROBAND.vcf.gz").write_bytes(b"calls")
        return seen

    seen = run_closing_stores(_body, init_schema=True)
    (_, imported_version, imported_changes), (_, again_version, _), *walks = seen
    assert imported_changes == []
    assert again_version == imported_version
    versions = [imported_version, *(version for _, version, _ in walks)]
    assert len(set(versions)) == len(versions), [step for step, _, _ in seen]
    for step, _version, found in walks:
        # The walk reads what changed from the listing its version names.
        assert [change["analysis_type"] for change in found] == ["short_read_wgs"], step
        assert found[0]["kind"] == ("gone" if step == "gone" else "changed"), step
