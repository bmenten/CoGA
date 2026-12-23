"""The family's haplotype blocks and phase corrections a small-variant upload of imputed
genotypes replaces: deleted, written and recorded."""

from __future__ import annotations

import json
from typing import Any, Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .clickhouse_interval_tracks import (
    delete_interval_track_sources,
    delete_interval_tracks,
    insert_interval_track_rows,
    upsert_interval_track_source,
)
from .data_scope import normalize_chromosome
from .family_metadata_context import SampleMetadataContext
from .haplotype_phase_correction import FAMILY_METADATA_KEY as PHASE_CORRECTIONS_KEY, PhaseCorrection

# ``families.metadata``'s key of the PGT pipeline's own reading of the affected parent's
# haplotypes (``schemas.pgt.PgtPipelineReadingOut``), which its package's import records.
PIPELINE_READING_KEY = "pipeline_haplotype_origin"


async def _delete_family_haplotype_blocks(
    session: AsyncSession,
    *,
    assembly_name: str,
    family_uuid: str,
) -> None:
    """Delete the family's haplotype blocks this loader made (source ``glimpse2``): their
    rows and Postgres's record of them. A track loader deletes only its own source's track."""
    await delete_interval_tracks(
        assembly_name,
        family_uuid=family_uuid,
        track_type="haplotype",
        source="glimpse2",
    )
    await delete_interval_track_sources(
        session,
        family_uuid=family_uuid,
        track_type="haplotype",
        source="glimpse2",
    )


async def _fetch_chromosome_sizes(
    session: AsyncSession,
    assembly_id: str | None,
) -> dict[str, int]:
    if not assembly_id:
        return {}
    result = await session.execute(
        text(
            """
            SELECT chr, size
            FROM chromosomes
            WHERE assembly_id = CAST(:assembly_id AS uuid)
            """
        ),
        {"assembly_id": assembly_id},
    )
    return {
        normalize_chromosome(str(row["chr"])): int(row["size"])
        for row in result.mappings().all()
        if row["chr"] is not None and row["size"] is not None
    }


async def record_haplotype_phase_corrections(
    session: AsyncSession,
    *,
    family_uuid: str,
    corrections: Sequence[PhaseCorrection],
) -> None:
    """Keep on the family the parents' phase switches its haplotype blocks undid
    (``families.metadata.haplotype_phase_corrections``), replacing an earlier upload's:
    the lineage and marker views swap those parents' alleles there. The PGT pipeline's reading of
    the earlier upload's haplotypes goes with them: the package's import records its own after."""
    await session.execute(
        text(
            """
            UPDATE families
            SET metadata = jsonb_set(
                metadata - CAST(:pipeline_reading AS text),
                CAST(:path AS text[]),
                CAST(:corrections AS jsonb),
                true
            )
            WHERE id = CAST(:family_uuid AS uuid)
            """
        ),
        {
            "family_uuid": family_uuid,
            "path": [PHASE_CORRECTIONS_KEY],
            "pipeline_reading": PIPELINE_READING_KEY,
            "corrections": json.dumps([correction.as_metadata() for correction in corrections]),
        },
    )


async def _insert_haplotype_rows(
    session: AsyncSession,
    *,
    assembly_name: str,
    rows: list[dict[str, Any]],
    sample_contexts: dict[str, SampleMetadataContext],
    filename: str,
    metadata_json: str,
    basis: dict[str, Any] | None = None,
) -> None:
    if not rows:
        return
    await insert_interval_track_rows(assembly_name, rows)
    sample_context_by_uuid = {
        sample_context.sample_uuid: sample_context
        for sample_context in sample_contexts.values()
    }
    counts_by_sample: dict[str, int] = {}
    for row in rows:
        sample_uuid = str(row["sample_id"])
        counts_by_sample[sample_uuid] = counts_by_sample.get(sample_uuid, 0) + 1
    metadata = json.loads(metadata_json)
    if basis is not None:
        # The pedigree the blocks were built for, which the PGT analysis compares with the
        # current one before it calls an embryo from them.
        metadata = {**metadata, "pedigree_basis": basis}
    for sample_uuid, row_count in counts_by_sample.items():
        sample_context = sample_context_by_uuid.get(sample_uuid)
        if sample_context is None:
            continue
        await upsert_interval_track_source(
            session,
            sample_context=sample_context,
            track_type="haplotype",
            source="glimpse2",
            filename=filename,
            row_count=row_count,
            metadata=metadata,
        )
