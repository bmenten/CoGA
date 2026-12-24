"""The gene panels as they are stored and shown: the list, one panel with its genes and regions, the
panels a gene is in, and a panel's archived versions.

It only reads. ``panel_metadata_service`` writes the panels a superuser edits,
``panel_panelapp_mendeliome`` those imported from PanelApp or built from Monarch.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from typing import Any, NamedTuple

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import require_uuid, uuid_list_bindparam, uuid_values
from ..schemas import (
    GeneLocation,
    GenePanelOut,
    GenePanelRegionSpan,
    GenePanelsByGeneOut,
    GenePanelSummaryOut,
    GenePanelVersionDetail,
    GenePanelVersionListOut,
    GenePanelVersionSummary,
)
from .gene_names import matching_names
from .sex_chromosomes import assembly_display_rank
from .stored_values import dict_or_empty, list_or_empty


class _PanelMember(NamedTuple):
    """One of a panel's genes (a ``gene_panel_genes`` row): the gene as the panel names it, an
    HGNC symbol or an Ensembl gene ID, and for an ID the HGNC symbol that gene has."""

    gene: str
    symbol: str | None = None


def _member_symbols(members: Sequence[_PanelMember]) -> dict[str, str]:
    """The symbol of each member that has one (an Ensembl gene ID), by the member's gene."""
    return {member.gene: member.symbol for member in members if member.symbol}


def _panel_base_fields(panel_row: dict[str, Any], gene_count: int) -> dict[str, Any]:
    """The fields ``GenePanelBase`` holds, from a ``_fetch_panel_rows`` row."""
    source_metadata = panel_row.get("source_metadata") or {}
    return {
        "id": panel_row["id"],
        "name": panel_row["name"],
        "version": int(panel_row.get("version") or 1),
        "gene_count": gene_count,
        "created_by": panel_row["created_by"],
        "created_by_email": panel_row.get("created_by_email"),
        "created_at": panel_row["created_at"],
        "description": panel_row.get("description"),
        "source": panel_row.get("source") or "local",
        "external_id": panel_row.get("external_id"),
        "external_selection": panel_row.get("external_selection"),
        "external_version": panel_row.get("external_version"),
        "external_url": panel_row.get("external_url"),
        "source_updated_at": panel_row.get("source_updated_at"),
        "source_metadata": source_metadata if isinstance(source_metadata, dict) else {},
    }


def _panel_out_from_rows(
    panel_row: dict[str, Any],
    members: Sequence[_PanelMember],
    region_rows: list[dict[str, Any]],
) -> GenePanelOut:
    return GenePanelOut(
        **_panel_base_fields(panel_row, len(members)),
        genes=[member.gene for member in members],
        gene_symbols=_member_symbols(members),
        regions=[
            GeneLocation(
                gene=row["gene"],
                chr=row["chr"],
                start=int(row["start"]),
                end=int(row["end"]),
                assembly_id=row.get("assembly_id"),
                assembly=row.get("assembly"),
            )
            for row in region_rows
        ],
    )


async def _fetch_panel_rows(
    session: AsyncSession,
    panel_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    if panel_ids is None:
        result = await session.execute(
            text(
                """
                SELECT
                    gp.id::text AS id,
                    gp.name,
                    gp.version,
                    gp.created_by::text AS created_by,
                    gp.created_at,
                    gp.description,
                    gp.source,
                    gp.external_id,
                    gp.external_selection,
                    gp.external_version,
                    gp.external_url,
                    gp.source_updated_at,
                    gp.source_metadata,
                    COALESCE(NULLIF(u.email, ''), u.username) AS created_by_email
                FROM gene_panels gp
                LEFT JOIN users u ON u.id = gp.created_by
                ORDER BY lower(name)
                """
            )
        )
        return [dict(row) for row in result.mappings().all()]
    if not panel_ids:
        return []
    result = await session.execute(
        text(
            """
            SELECT
                gp.id::text AS id,
                gp.name,
                gp.version,
                gp.created_by::text AS created_by,
                gp.created_at,
                gp.description,
                gp.source,
                gp.external_id,
                gp.external_selection,
                gp.external_version,
                gp.external_url,
                gp.source_updated_at,
                gp.source_metadata,
                COALESCE(NULLIF(u.email, ''), u.username) AS created_by_email
            FROM gene_panels gp
            LEFT JOIN users u ON u.id = gp.created_by
            WHERE gp.id IN :panel_ids
            ORDER BY lower(name)
            """
        ).bindparams(uuid_list_bindparam("panel_ids")),
        {"panel_ids": uuid_values(panel_ids)},
    )
    return [dict(row) for row in result.mappings().all()]


async def _fetch_panel_members(
    session: AsyncSession,
    panel_ids: list[str],
) -> dict[str, list[_PanelMember]]:
    if not panel_ids:
        return {}
    result = await session.execute(
        text(
            """
            SELECT panel_id::text AS panel_id, gene, symbol
            FROM gene_panel_genes
            WHERE panel_id IN :panel_ids
            ORDER BY gene
            """
        ).bindparams(uuid_list_bindparam("panel_ids")),
        {"panel_ids": uuid_values(panel_ids)},
    )
    grouped: dict[str, list[_PanelMember]] = {panel_id: [] for panel_id in panel_ids}
    for row in result.mappings().all():
        grouped.setdefault(row["panel_id"], []).append(_PanelMember(row["gene"], row["symbol"]))
    return grouped


async def _fetch_panel_regions(
    session: AsyncSession,
    panel_ids: list[str],
) -> dict[str, list[dict[str, Any]]]:
    if not panel_ids:
        return {}
    result = await session.execute(
        text(
            """
            SELECT r.panel_id::text AS panel_id, r.gene, r.chr, r.start, r."end",
                   r.assembly_id::text AS assembly_id, a.assembly_name AS assembly
            FROM gene_panel_regions r
            JOIN assemblies a ON a.id = r.assembly_id
            WHERE r.panel_id IN :panel_ids
            ORDER BY r.gene, a.assembly_name, r.chr, r.start, r."end"
            """
        ).bindparams(uuid_list_bindparam("panel_ids")),
        {"panel_ids": uuid_values(panel_ids)},
    )
    grouped: dict[str, list[dict[str, Any]]] = {panel_id: [] for panel_id in panel_ids}
    for row in result.mappings().all():
        grouped.setdefault(row["panel_id"], []).append(dict(row))
    return grouped


async def _panel_gene_counts(session: AsyncSession) -> dict[str, int]:
    result = await session.execute(
        text("SELECT panel_id::text AS panel_id, count(*) AS n FROM gene_panel_genes GROUP BY panel_id")
    )
    return {row["panel_id"]: int(row["n"]) for row in result.mappings().all()}


async def _panel_region_spans(session: AsyncSession) -> dict[str, list[dict[str, Any]]]:
    """Per panel, the regions it holds and the bases they cover in each assembly."""
    result = await session.execute(
        text(
            """
            SELECT r.panel_id::text AS panel_id, a.assembly_name,
                   count(*) AS regions, sum(r."end" - r.start) AS bases
            FROM gene_panel_regions r
            JOIN assemblies a ON a.id = r.assembly_id
            GROUP BY r.panel_id, a.assembly_name
            """
        )
    )
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in result.mappings().all():
        grouped.setdefault(row["panel_id"], []).append(dict(row))
    return grouped


def _by_assembly_rank(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """GRCh38, T2T-CHM13, GRCh37 under any of their names, then the rest by name."""
    return sorted(
        rows,
        key=lambda row: (assembly_display_rank(row["assembly_name"]), str(row["assembly_name"])),
    )


async def list_panels_data(session: AsyncSession) -> list[GenePanelSummaryOut]:
    """Every panel as a list shows it: counts and per-assembly spans, not the genes and regions
    (``get_panel_or_404`` reads those for the one panel a caller opens)."""
    panel_rows = await _fetch_panel_rows(session)
    gene_counts = await _panel_gene_counts(session)
    spans = await _panel_region_spans(session)
    summaries = []
    for panel_row in panel_rows:
        panel_spans = _by_assembly_rank(spans.get(panel_row["id"], []))
        summaries.append(
            GenePanelSummaryOut(
                **_panel_base_fields(panel_row, gene_counts.get(panel_row["id"], 0)),
                region_count=sum(int(span["regions"]) for span in panel_spans),
                region_spans=[
                    GenePanelRegionSpan(assembly=span["assembly_name"], bases=int(span["bases"]))
                    for span in panel_spans
                ],
            )
        )
    return summaries


async def panels_by_gene(session: AsyncSession, genes: Sequence[str]) -> GenePanelsByGeneOut:
    """The names of the panels each gene is in, by the gene as asked. A panel names a gene by an
    HGNC symbol or an Ensembl gene ID; a gene a panel names by its ID is found under that ID's
    symbol, as the panel's detail lists it. The panel and the one who asks may each hold an earlier
    symbol of the gene (``matching_names``)."""
    names = await matching_names(session, genes)
    if not names:
        return GenePanelsByGeneOut()
    asked: dict[str, list[str]] = defaultdict(list)
    for gene in dict.fromkeys(gene for gene in genes if gene.strip()):
        for name in names[gene.strip().upper()]:
            asked[name.upper()].append(gene)
    result = await session.execute(
        text(
            """
            SELECT upper(COALESCE(pg.symbol, pg.gene)) AS gene, gp.name
            FROM gene_panel_genes pg
            JOIN gene_panels gp ON gp.id = pg.panel_id
            WHERE upper(COALESCE(pg.symbol, pg.gene)) = ANY(CAST(:names AS text[]))
            ORDER BY lower(gp.name), gp.name
            """
        ),
        {"names": list(asked)},
    )
    panels: dict[str, list[str]] = defaultdict(list)
    for row in result.mappings().all():
        for gene in asked[row["gene"]]:
            if row["name"] not in panels[gene]:
                panels[gene].append(row["name"])
    return GenePanelsByGeneOut(panels_by_gene=panels)


async def get_panel_or_404(
    session: AsyncSession,
    panel_id: str,
) -> GenePanelOut:
    panel_id = require_uuid(panel_id, "Invalid panel id")
    panel_rows = await _fetch_panel_rows(session, [panel_id])
    if not panel_rows:
        raise HTTPException(status_code=404, detail="Panel not found")
    members = await _fetch_panel_members(session, [panel_id])
    regions = await _fetch_panel_regions(session, [panel_id])
    return _panel_out_from_rows(panel_rows[0], members.get(panel_id, []), regions.get(panel_id, []))


async def list_panel_versions(session: AsyncSession, panel_id: str) -> GenePanelVersionListOut:
    panel_id = require_uuid(panel_id, "Invalid panel id")
    current = (
        await session.execute(
            text("SELECT version FROM gene_panels WHERE id = CAST(:panel_id AS uuid)"),
            {"panel_id": panel_id},
        )
    ).scalar()
    if current is None:
        raise HTTPException(status_code=404, detail="Panel not found")
    rows = (
        await session.execute(
            text(
                """
                SELECT version, name, source, external_version, gene_count,
                       created_by_email, created_at
                FROM gene_panel_versions
                WHERE panel_id = CAST(:panel_id AS uuid)
                ORDER BY version DESC
                """
            ),
            {"panel_id": panel_id},
        )
    ).mappings().all()
    return GenePanelVersionListOut(
        panel_id=panel_id,
        current_version=int(current),
        versions=[GenePanelVersionSummary(**dict(row)) for row in rows],
    )


async def get_panel_version(
    session: AsyncSession, panel_id: str, version: int
) -> GenePanelVersionDetail:
    panel_id = require_uuid(panel_id, "Invalid panel id")
    row = (
        await session.execute(
            text(
                """
                SELECT version, name, description, source, external_version, gene_count,
                       genes, gene_symbols, regions, source_metadata, created_by_email,
                       created_at
                FROM gene_panel_versions
                WHERE panel_id = CAST(:panel_id AS uuid) AND version = :version
                """
            ),
            {"panel_id": panel_id, "version": version},
        )
    ).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Panel version not found")
    data = dict(row)
    return GenePanelVersionDetail(
        version=data["version"],
        name=data["name"],
        description=data.get("description"),
        source=data.get("source"),
        external_version=data.get("external_version"),
        gene_count=data["gene_count"],
        created_by_email=data.get("created_by_email"),
        created_at=data["created_at"],
        genes=[str(gene) for gene in list_or_empty(data.get("genes"))],
        gene_symbols={
            str(gene): str(symbol) for gene, symbol in dict_or_empty(data.get("gene_symbols")).items()
        },
        regions=[GeneLocation(**region) for region in list_or_empty(data.get("regions"))],
        source_metadata=dict_or_empty(data.get("source_metadata")),
    )
