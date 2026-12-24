"""The family's structural variants by the gene they overlap: the SV→gene index.

A small variant's second hit (``sv_second_hit_partners``) asks which SVs lie in its gene. ClickHouse
holds a family's SVs by position and the genes are rows of Postgres, so the answer for all of them is
worked out once, on the first read, and kept in Postgres:

* ``family_sv_gene_index``: a row per gene and SV, with what the SV overlaps of the gene, read from
  the assembly's transcripts (``sv_gene_location``), never from the caller's own gene list, which
  names the genes beside the SV as well;
* ``family_sv_gene_index_svs``: each of those SVs once, with its caller, its population frequency,
  every sample's call (its FILTER and supporting reads with it), and the calls of the same SV that its
  caller made of another sample under another ID (``sv_parent_evidence.with_family_calls``);
* ``family_sv_gene_index_status``: what the index was built from.

The index is built again once that has changed: the family's SVs (any insert, delete or restore moves
their data version) or the assembly's gene reference. It holds what does not depend on who reads it:
every sample's calls, every analysis's SVs, and no count of other families.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from itertools import zip_longest
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.clickhouse import execute_clickhouse
from ..schemas import SvGeneOverlapBase
from .clickhouse_variant_ids import _structural_table_name
from .clickhouse_variant_records import RelativeSvCall, StructuralVariantCall, StructuralVariantRecord
from .clickhouse_variant_storage import (
    ensure_clickhouse_variant_tables,
    get_family_structural_variant_data_version,
)
from .data_scope import normalize_chromosome
from .family_metadata_context import FamilyMetadataContext
from .genotypes import genotype_has_alt
from .sv_gene_location import fetch_sv_gene_locations, longest_transcript
from .sv_parent_evidence import with_family_calls


class SvGenesUnknown(RuntimeError):
    """The family holds SVs on an assembly without transcripts, so no gene of theirs is known."""


@dataclass(frozen=True, slots=True)
class IndexedSv:
    """An SV of the family as the index keeps it: ``record`` holds no annotation, and its
    ``relative_calls`` are those of every member (``with_family_calls``)."""

    record: StructuralVariantRecord
    population_af: float | None


@dataclass(frozen=True, slots=True)
class GeneSv:
    """An SV of the family and what it overlaps of one gene."""

    sv: IndexedSv
    overlap: SvGeneOverlapBase


_SCAN_COLUMNS = """
    e.key, any(e.variantId), any(e.svType), any(e.chrom), any(e.start), any(e.end), any(e.source),
    any(e.maxPopulationAf), any(d.svLen), any(d.remoteChrom), any(d.remoteStart),
    any(e.calls.sampleId), any(e.calls.gt), any(e.calls.readSupport), any(e.calls.filter), any(e.calls.ps),
    any(e.calls.cn)"""


def _scanned_sv(row: Sequence[Any]) -> IndexedSv:
    (
        key, variant_id, sv_type, chrom, start, end, source, population_af, sv_len, remote_chrom, remote_start, *calls,
    ) = row
    return IndexedSv(
        record=StructuralVariantRecord(
            variant_key=int(key),
            variant_id=str(variant_id),
            chr=normalize_chromosome(chrom),
            start=int(start),
            end=int(end),
            sv_type=str(sv_type),
            source=str(source),
            remote_chr=normalize_chromosome(remote_chrom) if remote_chrom else None,
            remote_start=remote_start,
            remote_end=None,
            sv_len=sv_len,
            filters=[],
            gene_symbols=[],
            annotations=[],
            calls=[
                StructuralVariantCall(
                    sample=sample,
                    gt=gt,
                    qual=None,
                    read_support=read_support,
                    filter=(call_filter or "").strip() or None,
                    phase_set=phase_set,
                    copy_number=copy_number,
                )
                for sample, gt, read_support, call_filter, phase_set, copy_number in zip_longest(*calls)
            ],
        ),
        population_af=population_af,
    )


async def _scan_family_svs(assembly_name: str, family_uuid: str) -> list[IndexedSv]:
    """The family's SVs that a sample of theirs carries, each once however many of the family's
    projects store it."""
    rows = await execute_clickhouse(
        f"""
        SELECT {_SCAN_COLUMNS}
        FROM {_structural_table_name(assembly_name, "entries")} AS e
        LEFT JOIN (
            SELECT key, any(svLen) AS svLen, any(remoteChrom) AS remoteChrom, any(remoteStart) AS remoteStart
            FROM {_structural_table_name(assembly_name, "variants/details")}
            WHERE family_guid = %(family_guid)s
            GROUP BY key
        ) AS d ON d.key = e.key
        WHERE e.family_guid = %(family_guid)s AND e.sign = 1
        GROUP BY e.key
        ORDER BY e.key
        """,
        {"family_guid": family_uuid},
    )
    scanned = [_scanned_sv(row) for row in rows]
    return [sv for sv in scanned if any(genotype_has_alt(call.gt) for call in sv.record.calls)]


def _stored_call(call: StructuralVariantCall) -> dict[str, Any]:
    held = {
        "sample": call.sample,
        "gt": call.gt,
        "read_support": call.read_support,
        "filter": call.filter,
        "phase_set": call.phase_set,
        "copy_number": call.copy_number,
    }
    return {name: value for name, value in held.items() if value is not None}


def _stored_sv(sv: IndexedSv) -> str:
    record = sv.record
    return json.dumps(
        {
            "key": record.variant_key,
            "id": record.variant_id,
            "type": record.sv_type,
            "chr": record.chr,
            "start": record.start,
            "end": record.end,
            "source": record.source,
            "remote_chr": record.remote_chr,
            "remote_start": record.remote_start,
            "sv_len": record.sv_len,
            "population_af": sv.population_af,
            "calls": [_stored_call(call) for call in record.calls],
            "relative_calls": [
                [call.sample, call.variant_id, call.start, call.end] for call in record.relative_calls
            ],
        }
    )


def _indexed_sv(stored: Mapping[str, Any]) -> IndexedSv:
    return IndexedSv(
        record=StructuralVariantRecord(
            variant_key=stored["key"],
            variant_id=stored["id"],
            chr=stored["chr"],
            start=stored["start"],
            end=stored["end"],
            sv_type=stored["type"],
            source=stored["source"],
            remote_chr=stored["remote_chr"],
            remote_start=stored["remote_start"],
            remote_end=None,
            sv_len=stored["sv_len"],
            filters=[],
            gene_symbols=[],
            annotations=[],
            calls=[
                StructuralVariantCall(
                    sample=call["sample"],
                    gt=call["gt"],
                    qual=None,
                    read_support=call.get("read_support"),
                    filter=call.get("filter"),
                    phase_set=call.get("phase_set"),
                    copy_number=call.get("copy_number"),
                )
                for call in stored["calls"]
            ],
            relative_calls=tuple(RelativeSvCall(*call) for call in stored["relative_calls"]),
        ),
        population_af=stored["population_af"],
    )


async def store_sv_gene_index(
    session: AsyncSession,
    *,
    family_uuid: str,
    genes: Mapping[str, Sequence[GeneSv]],
    sv_data_version: str | None,
    gene_reference: str,
) -> None:
    """Replace the family's index with ``genes``, the SVs of each gene, stamped with what it was built
    from.

    Two page loads can find the index out of date at once; the transaction lock makes the
    second rebuild wait for the first and replace it, instead of colliding on its rows. Nothing else
    deletes an index, so a page that found one current never reads none.

    A page's index is committed at once. Inside a savepoint the transaction is the caller's: a sign-out
    freezing its record, whose locks a commit would let go. The index is then kept or dropped with it.
    """
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
        {"k": f"sv_gene_index:{family_uuid}"},
    )
    # Deleting the status row takes the rest of the index with it.
    await session.execute(
        text("DELETE FROM family_sv_gene_index_status WHERE family_id = CAST(:fid AS uuid)"), {"fid": family_uuid}
    )
    await session.execute(
        text(
            "INSERT INTO family_sv_gene_index_status (family_id, sv_data_version, gene_reference) "
            "VALUES (CAST(:fid AS uuid), :sv_data_version, :gene_reference)"
        ),
        {"fid": family_uuid, "sv_data_version": sv_data_version, "gene_reference": gene_reference},
    )
    svs = {
        gene_sv.sv.record.variant_key: gene_sv.sv for gene_svs in genes.values() for gene_sv in gene_svs
    }
    # An SV's number in the family's index: its key is a UInt64, which no bigint holds.
    numbers = {key: number for number, key in enumerate(svs)}
    if svs:
        await session.execute(
            text(
                "INSERT INTO family_sv_gene_index_svs (family_id, sv_number, sv) "
                "VALUES (CAST(:fid AS uuid), :number, CAST(:sv AS jsonb))"
            ),
            [{"fid": family_uuid, "number": numbers[key], "sv": _stored_sv(sv)} for key, sv in svs.items()],
        )
        await session.execute(
            text(
                "INSERT INTO family_sv_gene_index (family_id, gene_symbol, sv_number, overlap) "
                "VALUES (CAST(:fid AS uuid), :gene, :number, CAST(:overlap AS jsonb))"
            ),
            [
                {
                    "fid": family_uuid,
                    "gene": gene,
                    "number": numbers[gene_sv.sv.record.variant_key],
                    "overlap": gene_sv.overlap.model_dump_json(),
                }
                for gene, gene_svs in genes.items()
                for gene_sv in gene_svs
            ],
        )
    if not session.in_nested_transaction():
        await session.commit()


# The gene reference as it is now, by the loads recorded for the assembly, and whether the family's
# index was built from it and from the family's SVs as they are.
_INDEX_STATUS = text(
    """
    SELECT reference.version,
           built.gene_reference IS NOT DISTINCT FROM reference.version
               AND built.sv_data_version IS NOT DISTINCT FROM CAST(:sv_data_version AS text)
    FROM (
        SELECT concat_ws(' ', count(*), max(performed_at)) AS version
        FROM reference_dataset_imports
        WHERE assembly_id = CAST(:assembly_id AS uuid) AND dataset_type = 'genes'
    ) AS reference
    LEFT JOIN family_sv_gene_index_status AS built ON built.family_id = CAST(:fid AS uuid)
    """
)


async def ensure_family_sv_gene_index(session: AsyncSession, context: FamilyMetadataContext) -> None:
    """Build the family's index, or build it again once the family's SVs or the assembly's gene
    reference have changed. ``SvGenesUnknown`` where the family holds SVs and the assembly no transcripts.

    Every SV insert, delete and snapshot restore moves the SV data version (``clickhouse_variant_storage``),
    whatever code path made the write. Both versions are read before the scan: a write that lands while
    the index is being built leaves it stamped with a version that has already moved on, so the next read
    builds it again rather than keeping a half-updated index.
    """
    if not context.assembly_name or not context.assembly_id:
        return
    # The assembly's variant tables, the SV data-version table among them, are made if they do
    # not exist yet before they are read.
    await ensure_clickhouse_variant_tables(context.assembly_name)
    sv_data_version = await get_family_structural_variant_data_version(context.assembly_name, context.family_uuid)
    gene_reference, is_current = (
        await session.execute(
            _INDEX_STATUS,
            {"assembly_id": context.assembly_id, "fid": context.family_uuid, "sv_data_version": sv_data_version},
        )
    ).one()
    if is_current:
        return
    svs = await _scan_family_svs(context.assembly_name, context.family_uuid)
    if svs and await longest_transcript(session, context.assembly_id) is None:
        raise SvGenesUnknown("The assembly holds no gene transcripts.")
    locations = await fetch_sv_gene_locations(
        session, assembly_id=context.assembly_id, records=[sv.record for sv in svs]
    )
    in_genes = [sv for sv in svs if locations[sv.record.variant_id].genes]
    called = await with_family_calls(
        context,
        [sv.record for sv in in_genes],
        samples={call.sample for sv in svs for call in sv.record.calls},
    )
    genes: dict[str, list[GeneSv]] = {}
    for sv, record in zip(in_genes, called, strict=True):
        indexed = IndexedSv(record=record, population_af=sv.population_af)
        for overlap in locations[record.variant_id].genes:
            genes.setdefault(overlap.gene.upper(), []).append(GeneSv(sv=indexed, overlap=overlap))
    await store_sv_gene_index(
        session,
        family_uuid=context.family_uuid,
        genes=genes,
        sv_data_version=sv_data_version,
        gene_reference=gene_reference,
    )


async def read_gene_svs(
    session: AsyncSession, *, family_uuid: str, genes: Collection[str] | None
) -> dict[str, list[GeneSv]]:
    """The family's SVs by the gene they overlap (its symbol in capitals): of ``genes``, or of every
    gene when None."""
    wanted = None if genes is None else sorted({gene.upper() for gene in genes})
    if wanted == []:
        return {}
    # The genes go as one text[] parameter, not one parameter per gene (an expanding IN):
    # a CSV export's 50,001 rows can hit more genes than the 32,767 parameters asyncpg
    # takes in one statement.
    rows = await session.execute(
        text(
            """
            SELECT hit.gene_symbol, hit.sv_number, hit.overlap, svs.sv
            FROM family_sv_gene_index AS hit
            JOIN family_sv_gene_index_svs AS svs USING (family_id, sv_number)
            WHERE hit.family_id = CAST(:fid AS uuid)
              AND (CAST(:genes AS text[]) IS NULL OR hit.gene_symbol = ANY(CAST(:genes AS text[])))
            ORDER BY hit.gene_symbol, hit.sv_number
            """
        ),
        {"fid": family_uuid, "genes": wanted},
    )
    svs: dict[int, IndexedSv] = {}
    found: dict[str, list[GeneSv]] = {}
    for gene, number, overlap, stored in rows.all():
        if number not in svs:
            svs[number] = _indexed_sv(stored)
        found.setdefault(gene, []).append(
            GeneSv(sv=svs[number], overlap=SvGeneOverlapBase.model_validate(overlap))
        )
    return found
