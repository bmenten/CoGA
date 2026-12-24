"""Snapshot/restore of a family's import-loop-modified Postgres rows.

Companion to `clickhouse_family_snapshot`. The per-dataset importers COMMIT their
Postgres writes independently (progress visibility / streaming), so a failed
OVERWRITE of an existing family can leave some datasets' Postgres rows updated
while others — and the ClickHouse variant data — are rolled back.
This captures the Postgres rows the dataset import LOOP modifies, before the loop,
and restores them on failure so the family's Postgres state matches the restored
ClickHouse state.

Scope — only the tables written DURING the dataset loop, captured after family
registration. Registration idempotently refreshes the family/sample *descriptive*
metadata from the package manifest (families/family_members/samples metadata,
provenance, project links) before any dataset runs; that refresh is intentionally
left in place — this reverts the per-dataset *data*, not the manifest re-sync.

Restore is deliberately IN-PLACE and never `DELETE FROM families`: that would fire
the `ON DELETE SET NULL` cascade on `report_signouts` / `clinical_audit_events` and
detach signed history from the family (and the protective triggers won't let it be
re-linked). Instead each loop-modified table's family-scoped rows are deleted and
re-inserted verbatim (original ids/timestamps preserved) via
`jsonb_populate_recordset`, `samples.metadata` is restored with an UPDATE, and so are the
few `families.metadata` keys the importers write (the pipeline's run parameters and QC).
The annotation manifests go back the same way, except one an administrator replaced, which
stays (`put_back_imported_manifests`).
Postgres is transactional, so the whole restore commits atomically.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .annotation_manifest_service import put_back_imported_manifests
from .family_lock_order import lock_family_row
from .haplotype_block_storage import PIPELINE_READING_KEY
from .hpo_service import (
    PHENOTYPES_PUT_BACK,
    PhenotypeImport,
    family_phenotype_states,
    lock_family_phenotype_states,
    record_imported_phenotype_changes,
)


# Family-scoped tables the dataset importers write during the import loop. Every one
# has a `family_id uuid` column and no GENERATED ALWAYS column (a plain `gen_random_uuid()`
# PK, or a natural one), so a `to_jsonb` capture round-trips cleanly back through
# `jsonb_populate_recordset` on restore. These names are a fixed allow-list (never
# user input), so interpolating them into the SQL below is safe.
_LOOP_MODIFIED_TABLES: tuple[str, ...] = (
    "repeat_expansions",              # repeats dataset (delete-then-insert per sample)
    "sample_paraphase_results",       # paraphase dataset (delete-then-insert per sample)
    "sample_gene_depths",             # qc dataset (one row per sample and analysis)
    "sample_interval_track_sources",  # wisecondorx/qdnaseq/apcad/coverage/pcf/haplotype tracks
    "individual_hpo",                 # phenotypes dataset (additive upsert -> snapshot also fixes stale rows)
)


# The `families.metadata` keys the dataset importers write during the loop: the run
# parameters (pipeline_info), the PGT pipeline's family QC (qc) and haplotype-origin
# reading, and the parents' phase switches the haplotype blocks undid (haplotypes). Only
# these are restored, so registration's refresh of the rest stays, as for the tables above.
_LOOP_MODIFIED_FAMILY_METADATA_KEYS: tuple[str, ...] = (
    "pipeline",
    "pipeline_qc",
    PIPELINE_READING_KEY,
    "haplotype_phase_corrections",
)


@dataclass
class FamilyPostgresSnapshot:
    """In-memory capture of a family's loop-modified Postgres rows.

    ``tables`` maps each table to a JSON-array text of its rows (kept as text so no
    driver-specific jsonb (de)serialisation is involved), and ``manifests`` is that of its
    annotation manifests; ``sample_metadata`` maps each sample uuid to its ``metadata`` jsonb
    text; ``family_metadata`` is the jsonb text of the loop-modified ``families.metadata``
    keys the family had.
    """

    family_uuid: str
    tables: dict[str, str] = field(default_factory=dict)
    manifests: str = "[]"
    sample_metadata: dict[str, str] = field(default_factory=dict)
    family_metadata: str = "{}"


async def _family_rows(session: AsyncSession, table: str, family_uuid: str) -> str:
    """The JSON-array text of the family's rows in ``table`` (a fixed name, never user input)."""
    return (
        await session.execute(
            text(
                f"SELECT COALESCE(jsonb_agg(to_jsonb(t)), '[]'::jsonb)::text "
                f"FROM {table} AS t WHERE family_id = CAST(:fid AS uuid)"
            ),
            {"fid": family_uuid},
        )
    ).scalar_one()


async def snapshot_family_postgres_state(
    session: AsyncSession, family_uuid: str
) -> FamilyPostgresSnapshot:
    """Capture the family's rows in every loop-modified table (read-only)."""
    fid = str(family_uuid)
    snapshot = FamilyPostgresSnapshot(family_uuid=fid)
    for table in _LOOP_MODIFIED_TABLES:
        snapshot.tables[table] = await _family_rows(session, table, fid)
    # The versions the VCF headers name and the package's reference (upsert).
    snapshot.manifests = await _family_rows(session, "family_annotation_manifest", fid)
    for sample_uuid, metadata in (
        await session.execute(
            text("SELECT id::text, metadata::text FROM samples WHERE family_id = CAST(:fid AS uuid)"),
            {"fid": fid},
        )
    ).all():
        snapshot.sample_metadata[sample_uuid] = metadata
    family_metadata = (
        await session.execute(
            text(
                "SELECT COALESCE(jsonb_object_agg(entry.key, entry.value), '{}'::jsonb)::text "
                "FROM families AS f, jsonb_each(COALESCE(f.metadata, '{}'::jsonb)) AS entry "
                "WHERE f.id = CAST(:fid AS uuid) AND entry.key = ANY(CAST(:keys AS text[]))"
            ),
            {"fid": fid, "keys": list(_LOOP_MODIFIED_FAMILY_METADATA_KEYS)},
        )
    ).scalar_one_or_none()
    snapshot.family_metadata = family_metadata or "{}"
    return snapshot


async def restore_family_postgres_state(
    session: AsyncSession,
    snapshot: FamilyPostgresSnapshot,
    *,
    family_identifier: str,
    phenotype_import: PhenotypeImport,
) -> None:
    """Roll the loop-modified tables back to the snapshot, then commit.

    Runs as one transaction: each table's current family rows are deleted and the
    snapshotted rows re-inserted verbatim, then `samples.metadata` and the loop's
    `families.metadata` keys are restored. An annotation manifest an administrator replaced
    stays as it is (``put_back_imported_manifests``). What the restore changes of the family's
    phenotypes (`individual_hpo`) is recorded on its clinical audit trail, in the same
    transaction, as made by the failed import (``phenotype_import``) whose restore it is.
    Raises on any failure so the caller can roll back and fall back to the
    incomplete flag.
    """
    fid = snapshot.family_uuid
    # The phenotypes the restore replaces, under the lock each change of them takes.
    phenotypes_before = await lock_family_phenotype_states(session, fid)
    await lock_family_row(session, fid)
    # An administrator's replacement of a manifest waits from here until the restore commits.
    await put_back_imported_manifests(session, fid, snapshot.manifests)
    for table, rows_json in snapshot.tables.items():
        await session.execute(
            text(f"DELETE FROM {table} WHERE family_id = CAST(:fid AS uuid)"),
            {"fid": fid},
        )
        await session.execute(
            text(
                f"INSERT INTO {table} "
                f"SELECT * FROM jsonb_populate_recordset(NULL::{table}, CAST(:rows AS jsonb))"
            ),
            {"rows": rows_json},
        )
    for sample_uuid, metadata in snapshot.sample_metadata.items():
        await session.execute(
            text("UPDATE samples SET metadata = CAST(:metadata AS jsonb) WHERE id = CAST(:sid AS uuid)"),
            {"metadata": metadata, "sid": sample_uuid},
        )
    # The loop's keys back as they were: a key the family did not have is removed.
    await session.execute(
        text(
            "UPDATE families SET metadata = "
            "(COALESCE(metadata, '{}'::jsonb) - CAST(:keys AS text[])) || CAST(:captured AS jsonb) "
            "WHERE id = CAST(:fid AS uuid)"
        ),
        {
            "fid": fid,
            "keys": list(_LOOP_MODIFIED_FAMILY_METADATA_KEYS),
            "captured": snapshot.family_metadata,
        },
    )
    await record_imported_phenotype_changes(
        session,
        family_uuid=fid,
        family_identifier=family_identifier,
        before=phenotypes_before,
        after=await family_phenotype_states(session, fid),
        origin=phenotype_import,
        change=PHENOTYPES_PUT_BACK,
    )
    await session.commit()
