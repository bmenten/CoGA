"""Human gene context resolution, HGNC reconciliation, summary queries, and row upserts
used by the gene reference refresh worker (``gene_info_jobs_pg``).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import uuid_list_bindparam, uuid_values
from ..schemas import GeneInfoSourceSummaryOut
from .gene_info_bulk_sources import HumanGeneBulkContext, build_hgnc_symbol_resolver
from .sex_chromosomes import assembly_display_rank


@dataclass(slots=True)
class HumanGeneContext:
    species: dict[str, Any]
    assemblies: list[dict[str, Any]]


def assembly_priority(assembly_name: str) -> tuple[int, str]:
    # GRCh38, T2T-CHM13, GRCh37 under any of their names (hg38, GRCh38.p14, ...), then the rest.
    return (assembly_display_rank(assembly_name), assembly_name)


def gene_locus(doc: dict[str, Any]) -> str | None:
    """Format the assembly locus, or nothing for a gene the assembly does not place.

    Genes carried by HGNC but absent from the assembly's annotation have no
    coordinates here; ``None`` lets the caller fall back to HGNC's cytogenetic band
    instead of emitting a meaningless ``chr:0-0``.
    """
    chrom = str(doc.get("chr") or "")
    if not chrom or doc.get("start") is None or doc.get("end") is None:
        return None
    display = chrom if chrom.startswith("chr") else f"chr{chrom}"
    return f"{display}:{int(doc.get('start', 0)):,}-{int(doc.get('end', 0)):,}"


async def get_human_context(session: AsyncSession) -> HumanGeneContext:
    species_result = await session.execute(
        text(
            """
            SELECT id::text AS id, name, common_name
            FROM species
            WHERE name = 'Homo sapiens' OR lower(common_name) = 'human'
            ORDER BY CASE WHEN name = 'Homo sapiens' THEN 0 ELSE 1 END
            LIMIT 1
            """
        )
    )
    species_row = species_result.mappings().first()
    if species_row is None:
        raise HTTPException(status_code=404, detail="Human reference species not found")

    assemblies_result = await session.execute(
        text(
            """
            SELECT id::text AS id, assembly_name, version
            FROM assemblies
            WHERE species_id = CAST(:species_id AS uuid)
            """
        ),
        {"species_id": species_row["id"]},
    )
    assemblies = [dict(row) for row in assemblies_result.mappings().all()]
    if not assemblies:
        raise HTTPException(status_code=404, detail="No human assemblies found")
    assemblies.sort(key=lambda row: assembly_priority(str(row["assembly_name"])))
    return HumanGeneContext(species=dict(species_row), assemblies=assemblies)


def expand_groups_with_hgnc(
    grouped_by_symbol: dict[str, list[dict[str, Any]]],
    *,
    assembly_ids: list[str],
    bulk_context: HumanGeneBulkContext | None,
    symbol: str | None,
) -> dict[str, list[dict[str, Any]]]:
    """Reconcile the assembly's gene list against the HGNC register.

    Fold stale symbols into the current one (keeping their loci, which is the part
    the assembly is authoritative about), then add the HGNC genes that have no locus
    here at all. HGNC decides which genes exist; the assembly contributes only their loci.
    """
    hgnc = bulk_context.datasets.get("hgnc_complete_set") if bulk_context else None
    if hgnc is None or hgnc.status != "success" or not hgnc.records_by_symbol:
        return grouped_by_symbol

    resolver = build_hgnc_symbol_resolver(hgnc.records_by_symbol)
    reconciled: dict[str, list[dict[str, Any]]] = {}
    for group_symbol, docs in grouped_by_symbol.items():
        canonical = resolver.get(group_symbol.strip().upper(), group_symbol)
        if canonical not in hgnc.records_by_symbol:
            continue
        reconciled.setdefault(canonical, []).extend(docs)

    wanted = (
        {resolver.get(symbol.strip().upper(), symbol.strip())}
        if symbol
        else set(hgnc.records_by_symbol)
    )
    for hgnc_symbol in wanted:
        if hgnc_symbol in reconciled or hgnc_symbol not in hgnc.records_by_symbol:
            continue
        reconciled[hgnc_symbol] = [
            {"assembly_id": assembly_id, "gene_id": None, "hgnc_symbol": hgnc_symbol}
            for assembly_id in assembly_ids
        ]
    return reconciled


async def load_human_gene_groups_for_context(
    session: AsyncSession,
    *,
    human_context: HumanGeneContext,
    symbol: str | None = None,
    bulk_context: HumanGeneBulkContext | None = None,
) -> dict[str, list[dict[str, Any]]]:
    assembly_ids = [assembly["id"] for assembly in human_context.assemblies]
    # Only the fields the refresh writes from a gene row: its locus and the annotation it
    # falls back on. Omitting exon lists and extra keeps whole-cohort memory bounded.
    params: dict[str, Any] = {}
    if symbol:
        query = text(
            """
            SELECT
                assembly_id::text AS assembly_id,
                gene_id,
                hgnc_symbol,
                chr,
                start,
                "end",
                biotype,
                description
            FROM genes
            WHERE assembly_id IN :assembly_ids
              AND lower(hgnc_symbol) = lower(:symbol)
            ORDER BY hgnc_symbol, assembly_id
            """
        ).bindparams(uuid_list_bindparam("assembly_ids"))
        params["symbol"] = symbol.strip()
    else:
        query = text(
            """
            SELECT
                assembly_id::text AS assembly_id,
                gene_id,
                hgnc_symbol,
                chr,
                start,
                "end",
                biotype,
                description
            FROM genes
            WHERE assembly_id IN :assembly_ids
            ORDER BY hgnc_symbol, assembly_id
            """
        ).bindparams(uuid_list_bindparam("assembly_ids"))
    params["assembly_ids"] = uuid_values(assembly_ids)
    result = await session.execute(query, params)
    grouped_by_symbol: dict[str, list[dict[str, Any]]] = {}
    for row in result.mappings().all():
        gene_row = dict(row)
        symbol_key = str(gene_row.get("hgnc_symbol", "")).strip()
        if not symbol_key:
            continue
        grouped_by_symbol.setdefault(symbol_key, []).append(gene_row)
    return expand_groups_with_hgnc(
        grouped_by_symbol,
        assembly_ids=assembly_ids,
        bulk_context=bulk_context,
        symbol=symbol,
    )


async def count_distinct_human_gene_symbols(
    session: AsyncSession,
    *,
    assembly_ids: list[str],
) -> int:
    query = text(
        """
        SELECT COUNT(DISTINCT hgnc_symbol)
        FROM genes
        WHERE assembly_id IN :assembly_ids
          AND hgnc_symbol IS NOT NULL
          AND hgnc_symbol <> ''
        """
    ).bindparams(uuid_list_bindparam("assembly_ids"))
    result = await session.execute(query, {"assembly_ids": uuid_values(assembly_ids)})
    return int(result.scalar_one() or 0)


async def aggregate_gene_info_source_summaries(
    session: AsyncSession,
    *,
    assembly_ids: list[str],
) -> list[GeneInfoSourceSummaryOut]:
    query = text(
        """
        SELECT
            source.key AS source,
            MAX(NULLIF(source.value->>'fetched_at', '')::timestamptz) AS latest_fetched_at,
            COUNT(*) FILTER (WHERE source.value->>'status' = 'success') AS success_count,
            COUNT(*) FILTER (WHERE source.value->>'status' = 'missing') AS missing_count,
            COUNT(*) FILTER (WHERE source.value->>'status' = 'not_consulted') AS not_consulted_count,
            COUNT(*) FILTER (WHERE source.value->>'status' = 'error') AS error_count,
            COUNT(*) AS record_count,
            -- The release behind the most recent fetch, plus how many distinct releases
            -- the cache still holds: more than one means a partial refresh left genes
            -- answered by different issues of the same source.
            (
                array_agg(source.value->>'release' ORDER BY source.value->>'fetched_at' DESC NULLS LAST)
            )[1] AS release,
            COUNT(DISTINCT source.value->>'release') AS release_count
        FROM gene_info gi
        CROSS JOIN LATERAL jsonb_each(COALESCE(gi.source_status, '{}'::jsonb)) AS source(key, value)
        WHERE gi.assembly_id IN :assembly_ids
        GROUP BY source.key
        ORDER BY source.key
        """
    ).bindparams(uuid_list_bindparam("assembly_ids"))
    result = await session.execute(query, {"assembly_ids": uuid_values(assembly_ids)})
    return [
        GeneInfoSourceSummaryOut(
            source=row["source"],
            latest_fetched_at=row.get("latest_fetched_at"),
            success_count=int(row.get("success_count") or 0),
            missing_count=int(row.get("missing_count") or 0),
            not_consulted_count=int(row.get("not_consulted_count") or 0),
            error_count=int(row.get("error_count") or 0),
            record_count=int(row.get("record_count") or 0),
            release=row.get("release"),
            release_count=int(row.get("release_count") or 0),
        )
        for row in result.mappings().all()
    ]


async def gene_info_has_dbnsfp_release(session: AsyncSession, *, assembly_ids: list[str]) -> bool:
    """Whether any cached gene was synced with a dbNSFP gene file: each gene a sync writes with
    the file carries its release (``source_status.dbnsfp_gene.release``), found or not; one
    written without the file carries none."""
    result = await session.execute(
        text(
            """
            SELECT EXISTS (
                SELECT 1
                FROM gene_info
                WHERE assembly_id IN :assembly_ids
                  AND source_status -> 'dbnsfp_gene' ->> 'release' IS NOT NULL
            )
            """
        ).bindparams(uuid_list_bindparam("assembly_ids")),
        {"assembly_ids": uuid_values(assembly_ids)},
    )
    return bool(result.scalar_one())


async def upsert_gene_info_row(
    session: AsyncSession,
    *,
    assembly_id: str,
    symbol: str,
    gene_doc: dict[str, Any],
    external_bundle: dict[str, Any],
    now: datetime,
) -> None:
    await session.execute(
        text(
            """
            INSERT INTO gene_info (
                assembly_id,
                hgnc_symbol,
                gene_id,
                display_name,
                summary,
                aliases,
                previous_symbols,
                ensembl_gene_id,
                ncbi_gene_id,
                hgnc_id,
                omim_gene_id,
                gene_type,
                location,
                homologs,
                source_status,
                extra,
                updated_at,
                created_at
            )
            VALUES (
                CAST(:assembly_id AS uuid),
                :hgnc_symbol,
                :gene_id,
                :display_name,
                :summary,
                CAST(:aliases AS jsonb),
                CAST(:previous_symbols AS jsonb),
                :ensembl_gene_id,
                :ncbi_gene_id,
                :hgnc_id,
                :omim_gene_id,
                :gene_type,
                :location,
                CAST(:homologs AS jsonb),
                CAST(:source_status AS jsonb),
                CAST(:extra AS jsonb),
                :updated_at,
                :created_at
            )
            ON CONFLICT (assembly_id, hgnc_symbol) DO UPDATE
            SET
                gene_id = EXCLUDED.gene_id,
                display_name = EXCLUDED.display_name,
                summary = EXCLUDED.summary,
                aliases = EXCLUDED.aliases,
                previous_symbols = EXCLUDED.previous_symbols,
                ensembl_gene_id = EXCLUDED.ensembl_gene_id,
                ncbi_gene_id = EXCLUDED.ncbi_gene_id,
                hgnc_id = EXCLUDED.hgnc_id,
                omim_gene_id = EXCLUDED.omim_gene_id,
                gene_type = EXCLUDED.gene_type,
                location = EXCLUDED.location,
                homologs = EXCLUDED.homologs,
                source_status = EXCLUDED.source_status,
                extra = EXCLUDED.extra,
                updated_at = EXCLUDED.updated_at
            """
        ),
        {
            "assembly_id": assembly_id,
            "hgnc_symbol": symbol,
            "gene_id": str(gene_doc["gene_id"]) if gene_doc.get("gene_id") is not None else None,
            "display_name": external_bundle.get("display_name") or gene_doc.get("description"),
            "summary": external_bundle.get("summary") or gene_doc.get("description"),
            "aliases": json.dumps(external_bundle.get("aliases", [])),
            "previous_symbols": json.dumps(external_bundle.get("previous_symbols", [])),
            "ensembl_gene_id": external_bundle.get("ensembl_gene_id"),
            "ncbi_gene_id": external_bundle.get("ncbi_gene_id"),
            "hgnc_id": external_bundle.get("hgnc_id"),
            "omim_gene_id": external_bundle.get("omim_gene_id"),
            "gene_type": external_bundle.get("gene_type") or gene_doc.get("biotype"),
            "location": external_bundle.get("location") or gene_locus(gene_doc),
            "homologs": json.dumps(external_bundle.get("homologs", [])),
            "source_status": json.dumps(external_bundle.get("source_status", {})),
            "extra": json.dumps(external_bundle.get("extra", {})),
            "updated_at": now,
            "created_at": now,
        },
    )
