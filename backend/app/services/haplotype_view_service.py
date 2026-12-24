"""Family haplotype view orchestration and genome-wide lineage precomputation.

Serves bounded chromosome/ROI haplotype views (``get_family_haplotypes_response``),
genome-wide overview views (``get_family_haplotypes_batch_response``), and the
upload/pedigree-edit background precompute (``precompute_family_haplotype_lineage``).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Iterator
from itertools import pairwise
from typing import Any, NamedTuple

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import HaplotypeResponse, HaplotypeSample
from .clickhouse_interval_tracks import (
    delete_interval_tracks,
    fetch_interval_track_rows,
    get_interval_track_lineage_hash,
    get_interval_track_presence_by_sample,
    insert_interval_track_rows,
    interval_track_rows_digest,
)
from .data_scope import normalize_chromosome
from .family_metadata_context import FamilyMetadataContext
from .family_variant_write_lock import VARIANT_TYPES, try_lock_family_variant_writes
from .haplotype_block_builder import blocks_outdated
from .haplotype_lineage_service import (
    annotate_lineage,
    parent_or_child_links,
    relative_link_matches,
    relative_links,
)
from .haplotype_phase_correction import corrected_genotype_rows
from .pgt_haplotype_blocks import normalize_sex
from .sex_chromosomes import hemizygous_interval, x_stretches

logger = logging.getLogger(__name__)

# Ceiling for the on-demand phased-genotype fetch that drives relative haplotype
# colouring. Generous for a region-of-interest; whole-chromosome batch views fetch
# per chromosome.
LINEAGE_PHASED_FETCH_LIMIT = 500_000
# Effectively-uncapped fetch for the one-time, background upload-time precompute of
# the genome-wide lineage (no human chromosome has this many imputed sites), so the
# stored overview lineage is coloured genome-wide with no truncated q-arm.
LINEAGE_PRECOMPUTE_FETCH_LIMIT = 5_000_000
# Interval track-type holding the precomputed genome-wide lineage. The two per-lane
# lineage tags are packed into the `origin` column as "hap1l|hap2l";
# `metadata_json.lineage_hash` records the pedigree/status fingerprint.
LINEAGE_TRACK_TYPE = "haplotype_lineage"


async def _apply_haplotype_lineage(
    context: FamilyMetadataContext,
    *,
    segments_by_uuid: dict[str, list[dict[str, Any]]],
    chrom: str,
    start: int | None,
    end: int | None,
) -> dict[str, list[dict[str, Any]]]:
    """Re-colour relatives by pedigree-aware IBD matching and tag the nuclear core
    by role. Falls back to the stored (uuid-keyed) segments untouched if anything
    is missing, so the haplotype view degrades gracefully rather than failing."""
    from .clickhouse_family_genotypes import fetch_imputed_phased_genotypes

    genotype_rows: list[tuple[int, list[str], list[str]]] = []
    if start is not None and end is not None and end > start and context.assembly_name:
        genotype_rows = corrected_genotype_rows(
            await fetch_imputed_phased_genotypes(
                context,
                chrom=chrom,
                start=int(start),
                end=int(end),
                limit=LINEAGE_PHASED_FETCH_LIMIT,
            ),
            context.phase_corrections,
            chrom=chrom,
        )
    segments_by_name = {
        context.sample_uuid_to_name[sample_uuid]: segs
        for sample_uuid, segs in segments_by_uuid.items()
    }
    annotated = await asyncio.to_thread(
        annotate_lineage,
        sample_rows=context.sample_rows,
        relationship_rows=context.relationship_rows,
        segments_by_name=segments_by_name,
        genotype_rows=genotype_rows,
        chrom=chrom,
        region_start=start,
        region_end=end,
        genotype_truncated=len(genotype_rows) >= LINEAGE_PHASED_FETCH_LIMIT,
        assembly_name=context.assembly_name,
    )
    links = relative_links(context.relationship_rows)
    if links:
        precomputed = await _fetch_precomputed_lineage(context)
        for member in {member for member, _linked in links}:
            uuid = context.sample_name_to_uuid.get(member)
            if uuid is None or member not in annotated:
                continue
            stored = [
                segment
                for segment in (precomputed or {}).get(uuid, [])
                if normalize_chromosome(str(segment.get("chr") or "")) == normalize_chromosome(chrom)
            ]
            if stored and start is not None and end is not None:
                annotated[member] = _clip_segments(stored, int(start), int(end))
    return _segments_by_uuid(context, annotated)


def _clip_segments(segments: list[dict[str, Any]], start: int, end: int) -> list[dict[str, Any]]:
    """The segments overlapping ``[start, end)``, cut to it."""
    clipped: list[dict[str, Any]] = []
    for segment in segments:
        segment_start, segment_end = int(segment["start"]), int(segment["end"])
        if segment_end <= start or segment_start >= end:
            continue
        clipped.append({**segment, "start": max(segment_start, start), "end": min(segment_end, end)})
    return clipped


def _mark_hemizygous_blocks(
    segments_by_uuid: dict[str, list[dict[str, Any]]],
    *,
    assembly_name: str | None,
    chrom: str | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Mark each block where a male carries one copy: chrX or chrY outside the PARs of the
    family's assembly, from the PAR table the variant queries use. A block over a PAR edge of chrX
    (one no lineage cuts there) is cut at it, so that each block is one or the other."""
    return {
        sample_uuid: [
            piece
            for segment in segments
            for piece in _cut_at_par_edges(segment, assembly_name, segment.get("chr") or chrom)
        ]
        for sample_uuid, segments in segments_by_uuid.items()
    }


def _cut_at_par_edges(
    segment: dict[str, Any], assembly_name: str | None, chrom: str | None
) -> Iterator[dict[str, Any]]:
    start, end = int(segment["start"]), int(segment["end"])
    edges = [first for first, _last in x_stretches(assembly_name, chrom) or () if start < first < end]
    for piece_start, piece_end in pairwise([start, *edges, end]):
        # A block of the lineage ends one past its last position.
        one_copy = hemizygous_interval(assembly_name, chrom, piece_start, max(piece_start, piece_end - 1))
        yield {**segment, "start": piece_start, "end": piece_end, "hemizygous_in_males": one_copy is not None}


def _haplotype_segment(row: dict[str, Any]) -> dict[str, Any]:
    """A stored haplotype (or haplotype-lineage) track row as a display segment."""
    return {
        "chr": row["chr"],
        "start": int(row["start"]),
        "end": int(row["end"]),
        "hap1": str(row.get("hap1") or ""),
        "hap2": str(row.get("hap2") or ""),
        "ps": row.get("ps"),
    }


_HAPLOTYPE_SOURCES_SQL = text(
    """
    SELECT s.sample_id AS sample, src.source, src.filename, src.row_count, src.uploaded_at,
           src.metadata ->> 'pedigree_basis' AS pedigree_basis
    FROM sample_interval_track_sources src
    JOIN samples s ON s.id = src.sample_id
    WHERE src.family_id = CAST(:family_uuid AS uuid)
      AND src.track_type = 'haplotype'
    """
)


async def haplotype_source_rows(session: AsyncSession, context: FamilyMetadataContext) -> list[dict[str, Any]]:
    """What Postgres records of each member's stored haplotype blocks: the file, the rows and
    what the blocks were built for (``pedigree_basis``)."""
    rows = (await session.execute(_HAPLOTYPE_SOURCES_SQL, {"family_uuid": context.family_uuid})).mappings().all()
    members = set(context.sample_name_to_uuid)
    return [dict(row) for row in rows if str(row["sample"]) in members]


def _build_haplotype_response(
    *,
    context: FamilyMetadataContext,
    sample_ids: list[str],
    segments: dict[str, list[dict[str, Any]]],
    sources: list[dict[str, Any]],
    blocks_version: str | None,
    chr: str,
    start: int | None = None,
    end: int | None = None,
) -> HaplotypeResponse:
    with_blocks = {str(row["sample"]) for row in sources}
    return HaplotypeResponse(
        chr=chr,
        start=start,
        end=end,
        blocks_outdated=blocks_outdated(context, sources),
        blocks_version=blocks_version,
        samples=[
            HaplotypeSample.model_validate(
                {
                    "sample": sample,
                    "has_blocks": sample in with_blocks,
                    "segments": segments.get(sample_uuid, []),
                }
            )
            for sample_uuid in sample_ids
            for sample in [context.sample_uuid_to_name[sample_uuid]]
        ],
    )


async def get_family_haplotypes_response(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    chr: str,
    start: int | None = None,
    end: int | None = None,
) -> HaplotypeResponse:
    sample_ids = list(context.sample_uuid_to_name)
    if not sample_ids or not context.assembly_name:
        return HaplotypeResponse(chr=chr, start=start, end=end, samples=[])
    rows = await fetch_interval_track_rows(
        context.assembly_name,
        family_uuid=context.family_uuid,
        sample_uuids=sample_ids,
        track_type="haplotype",
        chromosomes=[chr],
        start=start,
        end=end,
    )
    segments: dict[str, list[dict[str, Any]]] = {sample_uuid: [] for sample_uuid in sample_ids}
    for row in rows:
        segments[row["sample_uuid"]].append(_haplotype_segment(row))
    segments = await _apply_haplotype_lineage(
        context, segments_by_uuid=segments, chrom=chr, start=start, end=end
    )
    segments = _mark_hemizygous_blocks(segments, assembly_name=context.assembly_name, chrom=chr)
    return _build_haplotype_response(
        context=context,
        sample_ids=sample_ids,
        segments=segments,
        sources=await haplotype_source_rows(session, context),
        blocks_version=(await haplotype_blocks_state(context)).version,
        chr=chr,
        start=start,
        end=end,
    )


async def get_family_haplotypes_batch_response(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    chromosomes: list[str],
) -> HaplotypeResponse:
    sample_ids = list(context.sample_uuid_to_name)
    if not sample_ids or not context.assembly_name:
        return HaplotypeResponse(chr="genome", samples=[])
    if not chromosomes:
        raise HTTPException(status_code=400, detail="At least one chromosome is required")
    rows = await fetch_interval_track_rows(
        context.assembly_name,
        family_uuid=context.family_uuid,
        sample_uuids=sample_ids,
        track_type="haplotype",
        chromosomes=chromosomes,
    )
    segments: dict[str, list[dict[str, Any]]] = {sample_uuid: [] for sample_uuid in sample_ids}
    for row in rows:
        segments[row["sample_uuid"]].append(_haplotype_segment(row))
    segments = await _apply_haplotype_lineage_genomewide(
        context, segments_by_uuid=segments, chromosomes=chromosomes
    )
    segments = _mark_hemizygous_blocks(segments, assembly_name=context.assembly_name)
    return _build_haplotype_response(
        context=context,
        sample_ids=sample_ids,
        segments=segments,
        sources=await haplotype_source_rows(session, context),
        blocks_version=(await haplotype_blocks_state(context)).version,
        chr="genome",
    )


def _lineage_hash(context: FamilyMetadataContext, *, blocks: str | None = None) -> str:
    """Fingerprint of the inputs that determine the lineage colours: the pedigree
    edges, each member's role and sex, the affected set, the parents' phase corrections,
    for a family with a relative of unknown degree the ROI, and ``blocks``, the digest of the
    stored haplotype blocks (``interval_track_rows_digest``)."""
    pedigree = sorted(
        (
            str(r.get("relationship_type") or ""),
            str(r.get("sample_id_a") or ""),
            str(r.get("sample_id_b") or ""),
            str(r.get("role_a") or ""),
            str(r.get("role_b") or ""),
        )
        for r in context.relationship_rows
    )
    roles = sorted(
        (str(row.get("sample_id") or ""), str(row.get("role") or ""))
        for row in context.sample_rows
    )
    fingerprint: dict[str, Any] = {
        "pedigree": pedigree,
        "roles": roles,
        "affected": sorted(context.affected_sample_names),
        "sexes": sorted(
            (str(row.get("sample_id") or ""), normalize_sex(row.get("sex"))) for row in context.sample_rows
        ),
    }
    if context.indication_loci and any(
        str(row.get("relationship_type")) == "relative" for row in context.relationship_rows
    ):
        fingerprint["roi"] = [
            [locus.chrom, locus.start, locus.end, sorted(locus.members)] for locus in context.indication_loci
        ]
    if blocks is not None:
        fingerprint["blocks"] = blocks
    if context.phase_corrections:
        fingerprint["phase_corrections"] = sorted(
            (str(item.get("parent")), str(item.get("chr")), int(item.get("position") or 0))
            for item in context.phase_corrections
        )
    payload = json.dumps(fingerprint, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


class HaplotypeBlocksState(NamedTuple):
    """Which haplotype blocks an answer is read from.

    ``version`` differs between two answers whose blocks may: another import's, those of a family
    changed since, or blocks a running import has deleted or written again, which Postgres's record of
    the import does not tell before its commit. None without an assembly: no blocks. ``relatives_unread``:
    a relative of unknown degree is grey for want of a lineage precompute of these blocks and of the
    family as it is, which an edit, an upload of phased genotypes and a refused PGT sign-out start after
    their answer. False once it has run, whatever it found: a relative it cannot place stays grey. A
    family none of whose members has a block gives it nothing to read, and no relative waits for it."""

    version: str | None
    relatives_unread: bool


async def haplotype_blocks_state(context: FamilyMetadataContext) -> HaplotypeBlocksState:
    """The state of the family's haplotype blocks now. A track reads it after its blocks and the PGT
    analysis before its own, so that a write in between leaves the two answers of different versions."""
    if not context.assembly_name:
        return HaplotypeBlocksState(version=None, relatives_unread=False)
    version = _lineage_hash(
        context,
        blocks=await interval_track_rows_digest(
            context.assembly_name, family_uuid=context.family_uuid, track_type="haplotype"
        ),
    )
    if (
        relative_links(context.relationship_rows)
        and version
        != await get_interval_track_lineage_hash(
            context.assembly_name, family_uuid=context.family_uuid, track_type=LINEAGE_TRACK_TYPE
        )
        and await get_interval_track_presence_by_sample(
            context.assembly_name,
            family_uuid=context.family_uuid,
            sample_uuid_to_name=context.sample_uuid_to_name,
            track_type="haplotype",
            chromosomes=[],
        )
    ):
        return HaplotypeBlocksState(version=f"{version}:relatives-unread", relatives_unread=True)
    return HaplotypeBlocksState(version=version, relatives_unread=False)


def _relative_loci(context: FamilyMetadataContext, chrom: str) -> dict[str, tuple[tuple[int, int], ...]]:
    """Each member's regions of interest on ``chrom``: those of the indications that record a
    status for it. A relative of unknown degree is read there (``annotate_lineage``)."""
    loci: dict[str, list[tuple[int, int]]] = {}
    for locus in context.indication_loci:
        if normalize_chromosome(locus.chrom) == chrom:
            for name in locus.members:
                loci.setdefault(name, []).append((locus.start, locus.end))
    return {name: tuple(spans) for name, spans in loci.items()}


async def _compute_genomewide_lineage(
    context: FamilyMetadataContext,
    *,
    segments_by_name: dict[str, list[dict[str, Any]]],
) -> dict[str, list[dict[str, Any]]]:
    """The heavy genome-wide IBD lineage, per chromosome with an effectively
    uncapped genotype fetch. Run once at upload (background), never per request."""
    from .clickhouse_family_genotypes import fetch_imputed_phased_genotypes

    chroms = sorted(
        {
            normalize_chromosome(str(seg.get("chr") or ""))
            for segs in segments_by_name.values()
            for seg in segs
        }
        - {""}
    )

    async def genotypes(chrom: str) -> list[tuple[Any, ...]]:
        return corrected_genotype_rows(
            await fetch_imputed_phased_genotypes(
                context, chrom=chrom, start=0, end=2_000_000_000, limit=LINEAGE_PRECOMPUTE_FETCH_LIMIT
            ),
            context.phase_corrections,
            chrom=chrom,
        )

    links = relative_links(context.relationship_rows)
    parent_or_child: set[tuple[str, str]] = set()
    if links:
        counts: dict[tuple[str, str], tuple[int, int]] = {}
        for chrom in chroms:
            matches = await asyncio.to_thread(relative_link_matches, await genotypes(chrom), links, chrom=chrom)
            for link, shared in matches.items():
                sharing, tested = counts.get(link, (0, 0))
                counts[link] = (sharing + int(shared), tested + 1)
        parent_or_child = parent_or_child_links(counts)
        for link, (sharing, tested) in sorted(counts.items()):
            logger.info(
                "Family %s: a relative of unknown degree shares a haplotype with the member it is "
                "linked to along %d of %d autosomes; %s",
                context.family_uuid,
                sharing,
                tested,
                "coloured as that member's parent or child" if link in parent_or_child else "left grey",
            )

    merged: dict[str, list[dict[str, Any]]] = {name: [] for name in segments_by_name}
    for chrom in chroms:
        chrom_segments = {
            name: [seg for seg in segs if normalize_chromosome(str(seg.get("chr") or "")) == chrom]
            for name, segs in segments_by_name.items()
        }
        if not any(chrom_segments.values()):
            continue
        genotype_rows = await genotypes(chrom)
        relative_loci = _relative_loci(context, chrom)
        annotated = await asyncio.to_thread(
            annotate_lineage,
            sample_rows=context.sample_rows,
            relationship_rows=context.relationship_rows,
            segments_by_name=chrom_segments,
            genotype_rows=genotype_rows,
            chrom=chrom,
            genotype_truncated=len(genotype_rows) >= LINEAGE_PRECOMPUTE_FETCH_LIMIT,
            parent_or_child=parent_or_child,
            relative_loci=relative_loci,
            assembly_name=context.assembly_name,
        )
        for name, segs in annotated.items():
            merged[name].extend(segs)
    return merged


def _lineage_interval_rows(
    context: FamilyMetadataContext,
    segments_by_name: dict[str, list[dict[str, Any]]],
    *,
    lineage_hash: str,
) -> list[dict[str, Any]]:
    """Convert lineage-tagged blocks into interval rows for the ``haplotype_lineage`` track."""
    metadata_json = json.dumps({"lineage_hash": lineage_hash, "filename": LINEAGE_TRACK_TYPE})
    rows: list[dict[str, Any]] = []
    for name, segs in segments_by_name.items():
        sample_uuid = context.sample_name_to_uuid.get(name)
        if not sample_uuid:
            continue
        for seg in segs:
            rows.append(
                {
                    "sample_id": sample_uuid,
                    "family_id": context.family_uuid,
                    "track_type": LINEAGE_TRACK_TYPE,
                    "source": "glimpse2_lineage",
                    "filename": LINEAGE_TRACK_TYPE,
                    "chr": seg.get("chr") or "",
                    "start": int(seg["start"]),
                    "end": int(seg["end"]),
                    "hap1": seg.get("hap1"),
                    "hap2": seg.get("hap2"),
                    "ps": seg.get("ps"),
                    "origin": f"{seg.get('hap1_lineage') or ''}|{seg.get('hap2_lineage') or ''}",
                    "value": None,
                    "record_id": None,
                    "metadata_json": metadata_json,
                }
            )
    return rows


async def precompute_family_haplotype_lineage(
    session: AsyncSession, context: FamilyMetadataContext
) -> int | None:
    """Compute the genome-wide lineage once and persist it as the ``haplotype_lineage``
    interval track under the family's write locks."""
    if not context.assembly_name:
        return 0
    sample_uuids = list(context.sample_uuid_to_name)
    if not sample_uuids:
        return 0
    if not await try_lock_family_variant_writes(session, context.family_uuid, VARIANT_TYPES):
        return None
    rows = await fetch_interval_track_rows(
        context.assembly_name,
        family_uuid=context.family_uuid,
        sample_uuids=sample_uuids,
        track_type="haplotype",
        chromosomes=[],
    )
    segments_by_name: dict[str, list[dict[str, Any]]] = {
        context.sample_uuid_to_name[uuid]: [] for uuid in sample_uuids
    }
    for row in rows:
        name = context.sample_uuid_to_name.get(row["sample_uuid"])
        if name is None:
            continue
        segments_by_name[name].append(_haplotype_segment(row))
    blocks = await interval_track_rows_digest(
        context.assembly_name, family_uuid=context.family_uuid, track_type="haplotype"
    )
    annotated = await _compute_genomewide_lineage(context, segments_by_name=segments_by_name)
    lineage_rows = _lineage_interval_rows(context, annotated, lineage_hash=_lineage_hash(context, blocks=blocks))
    await delete_interval_tracks(
        context.assembly_name, family_uuid=context.family_uuid, track_type=LINEAGE_TRACK_TYPE
    )
    if lineage_rows:
        await insert_interval_track_rows(context.assembly_name, lineage_rows)
    return len(lineage_rows)


async def precompute_family_lineage_safe(
    family_identifier: str, user: Any, *, project_id: str | None = None
) -> None:
    """Best-effort background (re)precompute: after a pedigree/affected-status edit, an upload of
    phased genotypes, or a PGT sign-out refused for want of it (``signout_indications``), on the
    assembly of the project ``project_id`` when the request named one."""
    from ..core.postgres import get_postgres_engine, get_postgres_sessionmaker
    from .family_metadata_context import build_family_metadata_context

    family_uuid: str | None = None
    try:
        get_postgres_engine()
        async with get_postgres_sessionmaker()() as session:
            context = await build_family_metadata_context(
                session, family_identifier=family_identifier, user=user, project_id=project_id
            )
            family_uuid = context.family_uuid
            stored = await precompute_family_haplotype_lineage(session, context)
            if stored is None:
                logger.info(
                    "Haplotype lineage precompute of family %s skipped: a write of its variants "
                    "is running; the next edit or refused PGT sign-out runs it again",
                    family_uuid,
                )
            else:
                logger.info(
                    "Re-precomputed genome-wide haplotype lineage for family %s: %s blocks",
                    family_uuid,
                    stored,
                )
    except Exception:  # pragma: no cover - background best-effort
        logger.exception(
            "Background haplotype lineage precompute failed for family %s; genome "
            "overview will use the fast grey-relatives fallback",
            family_uuid or "(not found)",
        )


async def _fetch_precomputed_lineage(
    context: FamilyMetadataContext,
) -> dict[str, list[dict[str, Any]]] | None:
    """Return the stored genome-wide lineage as ``{uuid: segments}`` when it exists
    and matches the current pedigree/status fingerprint; otherwise None."""
    if not context.assembly_name:
        return None
    stored_hash = await get_interval_track_lineage_hash(
        context.assembly_name, family_uuid=context.family_uuid, track_type=LINEAGE_TRACK_TYPE
    )
    if not stored_hash:
        return None
    blocks = await interval_track_rows_digest(
        context.assembly_name, family_uuid=context.family_uuid, track_type="haplotype"
    )
    if stored_hash != _lineage_hash(context, blocks=blocks):
        return None
    rows = await fetch_interval_track_rows(
        context.assembly_name,
        family_uuid=context.family_uuid,
        sample_uuids=list(context.sample_uuid_to_name),
        track_type=LINEAGE_TRACK_TYPE,
        chromosomes=[],
    )
    if not rows:
        return None
    by_uuid: dict[str, list[dict[str, Any]]] = {uuid: [] for uuid in context.sample_uuid_to_name}
    for row in rows:
        uuid = row["sample_uuid"]
        if uuid not in by_uuid:
            continue
        hap1_lineage, _, hap2_lineage = str(row.get("origin") or "").partition("|")
        by_uuid[uuid].append(
            {
                **_haplotype_segment(row),
                "hap1_lineage": hap1_lineage or None,
                "hap2_lineage": hap2_lineage or None,
            }
        )
    return by_uuid


async def _apply_haplotype_lineage_genomewide(
    context: FamilyMetadataContext,
    *,
    segments_by_uuid: dict[str, list[dict[str, Any]]],
    chromosomes: list[str],
) -> dict[str, list[dict[str, Any]]]:
    """Genome-overview lineage: serve the upload-time precompute when present, else
    tag the nuclear core by role and grey relatives."""
    precomputed = await _fetch_precomputed_lineage(context)
    if precomputed is not None:
        return precomputed
    _ = chromosomes
    segments_by_name = {
        context.sample_uuid_to_name[sample_uuid]: segs
        for sample_uuid, segs in segments_by_uuid.items()
    }
    annotated = annotate_lineage(
        sample_rows=context.sample_rows,
        relationship_rows=context.relationship_rows,
        segments_by_name=segments_by_name,
        genotype_rows=[],
        chrom="genome",
    )
    return _segments_by_uuid(context, annotated)


def _segments_by_uuid(
    context: FamilyMetadataContext,
    segments_by_name: dict[str, list[dict[str, Any]]],
) -> dict[str, list[dict[str, Any]]]:
    return {
        context.sample_name_to_uuid[name]: segs
        for name, segs in segments_by_name.items()
        if name in context.sample_name_to_uuid
    }
