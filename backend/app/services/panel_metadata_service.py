from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, NamedTuple

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import require_uuid, rows_matched, uuid_list_bindparam, uuid_values
from ..schemas import (
    GeneLocation,
    GenePanelCreate,
    GenePanelCreateResponse,
    GenePanelsByGeneOut,
    GenePanelOut,
    GenePanelRegionSpan,
    GenePanelSummaryOut,
    GenePanelUpdate,
    GenePanelVersionDetail,
    GenePanelVersionListOut,
    GeneSymbolCheckOut,
    MendeliomeRegenerateResponse,
    PanelAppImportRequest,
    PanelAppImportResponse,
)
from .analysis_gene_panel import PANEL_IN_USE_SQL
from .access_control import CurrentUser, has_superuser_rights
from .ensembl_gene_ids import ensembl_gene_id, panel_gene_name
from .sex_chromosomes import assembly_display_rank


def _ensure_admin(user: CurrentUser) -> None:
    # Gene panels are a superuser's or an admin's to change.
    if not has_superuser_rights(user):
        raise HTTPException(status_code=403, detail="Not authorized")


def _resolved_gene_count(regions: list[GeneLocation]) -> int:
    """Genes with coordinates in at least one assembly (regions are per gene per assembly)."""
    return len({region.gene.upper() for region in regions})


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
    symbol, as the panel's detail lists it."""
    wanted = sorted({gene for gene in genes if gene})
    if not wanted:
        return GenePanelsByGeneOut()
    result = await session.execute(
        text(
            """
            SELECT COALESCE(pg.symbol, pg.gene) AS gene, gp.name
            FROM gene_panel_genes pg
            JOIN gene_panels gp ON gp.id = pg.panel_id
            WHERE COALESCE(pg.symbol, pg.gene) = ANY(CAST(:genes AS text[]))
            ORDER BY lower(gp.name), gp.name
            """
        ),
        {"genes": wanted},
    )
    grouped: dict[str, list[str]] = {}
    for row in result.mappings().all():
        grouped.setdefault(row["gene"], []).append(row["name"])
    return GenePanelsByGeneOut(panels_by_gene=grouped)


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


@dataclass(frozen=True, slots=True)
class _GeneResolution:
    """What the gene reference makes of a panel's gene names.

    ``names``: each name once, as the panel keeps it (``panel_gene_name``), in the order given.
    ``regions``: each name's locus in every loaded assembly that has it, labelled with the name.
    ``missing``: the names no loaded assembly has. ``symbols``: the HGNC symbol of each Ensembl
    gene ID among the names that has one. ``folded_into``: after ``folded``, the Ensembl gene ID
    each symbol it left out names.
    """

    names: list[str]
    regions: list[GeneLocation]
    missing: list[str]
    symbols: dict[str, str]
    folded_into: dict[str, str] = field(default_factory=dict)

    def members(self) -> list[_PanelMember]:
        return [_PanelMember(name, self.symbols.get(name)) for name in self.names]

    def folded(self) -> _GeneResolution:
        """The genes as a panel keeps them: a symbol that names the same gene as one of the
        Ensembl gene IDs (the ID's symbol, in any capitals) is that gene, kept once, by its ID,
        with the ID's regions alone. The symbol's own regions are left out: in a reference that
        gives other symbols (GRCh37's), the symbol may be another gene's. A symbol that two of
        the IDs share stays as it is, as it names neither of them alone."""
        ids_by_symbol: dict[str, list[str]] = {}
        for gene_id, symbol in self.symbols.items():
            ids_by_symbol.setdefault(symbol.upper(), []).append(gene_id)
        into: dict[str, str] = {
            name: ids_by_symbol[name.upper()][0]
            for name in self.names
            if not ensembl_gene_id(name) and len(ids_by_symbol.get(name.upper(), [])) == 1
        }
        if not into:
            return self
        return _GeneResolution(
            names=[name for name in self.names if name not in into],
            regions=[region for region in self.regions if region.gene not in into],
            missing=[name for name in self.missing if name not in into],
            symbols=self.symbols,
            folded_into=into,
        )


def _by_assembly_rank(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """GRCh38, T2T-CHM13, GRCh37 under any of their names, then the rest by name."""
    return sorted(
        rows,
        key=lambda row: (assembly_display_rank(row["assembly_name"]), str(row["assembly_name"])),
    )


async def _gene_loci_by_symbol(
    session: AsyncSession,
    symbols: Sequence[str],
    *,
    without_ensembl_gene_id: bool = False,
) -> dict[str, list[dict[str, Any]]]:
    """Each symbol's longest locus in every loaded assembly that has it, by the symbol in
    capitals. ``without_ensembl_gene_id`` reads only the genes the reference gives no Ensembl
    gene ID: those of a RefSeq-derived reference (T2T's), where an ID cannot be looked up."""
    if not symbols:
        return {}
    only_without_id = "AND (g.extra ->> 'ensembl_gene_id') IS NULL" if without_ensembl_gene_id else ""
    # One text[] parameter, not one per gene (an expanding IN): asyncpg takes at most 32,767
    # per statement, and a panel names any number of genes.
    result = await session.execute(
        text(
            f"""
            SELECT DISTINCT ON (upper(g.hgnc_symbol), g.assembly_id)
                upper(g.hgnc_symbol) AS symbol_key,
                g.assembly_id::text AS assembly_id,
                a.assembly_name,
                g.chr,
                g.start,
                g."end" AS "end"
            FROM genes g
            JOIN assemblies a ON a.id = g.assembly_id
            WHERE upper(g.hgnc_symbol) = ANY(CAST(:symbols AS text[]))
              {only_without_id}
            ORDER BY
                upper(g.hgnc_symbol),
                g.assembly_id,
                (g."end" - g.start) DESC,
                g.start,
                g."end"
            """
        ),
        {"symbols": list(dict.fromkeys(symbol.upper() for symbol in symbols))},
    )
    by_symbol: dict[str, list[dict[str, Any]]] = {}
    for row in result.mappings().all():
        by_symbol.setdefault(str(row["symbol_key"]), []).append(dict(row))
    return by_symbol


async def _gene_loci_by_ensembl_id(
    session: AsyncSession,
    gene_ids: Sequence[str],
) -> dict[str, list[dict[str, Any]]]:
    """Each Ensembl gene ID's longest locus, with that gene's symbol, in every loaded assembly
    whose gene reference gives it, by the ID."""
    if not gene_ids:
        return {}
    result = await session.execute(
        text(
            """
            SELECT DISTINCT ON (g.extra ->> 'ensembl_gene_id', g.assembly_id)
                g.extra ->> 'ensembl_gene_id' AS ensembl_gene_id,
                g.hgnc_symbol,
                g.assembly_id::text AS assembly_id,
                a.assembly_name,
                g.chr,
                g.start,
                g."end" AS "end"
            FROM genes g
            JOIN assemblies a ON a.id = g.assembly_id
            WHERE (g.extra ->> 'ensembl_gene_id') = ANY(CAST(:gene_ids AS text[]))
            ORDER BY
                g.extra ->> 'ensembl_gene_id',
                g.assembly_id,
                (g."end" - g.start) DESC,
                g.start,
                g."end"
            """
        ),
        {"gene_ids": list(dict.fromkeys(gene_ids))},
    )
    by_id: dict[str, list[dict[str, Any]]] = {}
    for row in result.mappings().all():
        by_id.setdefault(str(row["ensembl_gene_id"]), []).append(dict(row))
    return by_id


def _reference_symbol(gene_id: str, rows: list[dict[str, Any]]) -> str | None:
    """The symbol the gene reference gives an Ensembl gene ID: that of its first assembly in
    display order. GENCODE names a gene that has no symbol by its ID, which is no symbol."""
    for row in _by_assembly_rank(rows):
        symbol = str(row.get("hgnc_symbol") or "").strip()
        if symbol and ensembl_gene_id(symbol) != gene_id:
            return symbol
    return None


async def _resolve_gene_regions(
    session: AsyncSession,
    names: Sequence[str],
    *,
    stated_symbols: Mapping[str, str] | None = None,
) -> _GeneResolution:
    """Each gene's locus in every loaded assembly that has it, tagged with that assembly.

    A panel is a gene list; its coordinates depend on the assembly, so each region is kept
    with its assembly and a family's panel filter reads only its own assembly's: a GRCh38
    family is never filtered on T2T coordinates, nor a T2T family on GRCh38 ones. A gene is
    "missing" only when no loaded assembly has it.

    A gene named by its symbol is looked up by its symbol. One named by its Ensembl gene ID is
    looked up by the ID, in every reference that gives its genes Ensembl IDs (GENCODE's), and
    gets the symbol that reference gives it: that of its first assembly in display order, or,
    for an ID none of them knows, the one ``stated_symbols`` gives (the source panel's). In a
    reference that gives its genes no Ensembl ID (a RefSeq-derived one, T2T's), that symbol is
    looked up instead, among those genes only: a gene that has an Ensembl ID is never taken
    for an ID by its symbol.
    """
    names_kept = list(dict.fromkeys(panel_gene_name(name) for name in names if name and str(name).strip()))
    if not names_kept:
        return _GeneResolution(names=[], regions=[], missing=[], symbols={})
    gene_ids = [name for name in names_kept if ensembl_gene_id(name)]
    by_symbol = await _gene_loci_by_symbol(session, [name for name in names_kept if not ensembl_gene_id(name)])
    by_id = await _gene_loci_by_ensembl_id(session, gene_ids)

    symbols: dict[str, str] = {}
    for gene_id in gene_ids:
        symbol = _reference_symbol(gene_id, by_id.get(gene_id, [])) or (stated_symbols or {}).get(gene_id)
        if symbol:
            symbols[gene_id] = symbol
    stand_ins = await _gene_loci_by_symbol(session, list(symbols.values()), without_ensembl_gene_id=True)
    for gene_id, symbol in symbols.items():
        by_id.setdefault(gene_id, []).extend(stand_ins.get(symbol.upper(), []))

    missing_genes: list[str] = []
    regions: list[GeneLocation] = []
    for name in names_kept:
        matches = by_id.get(name) if ensembl_gene_id(name) else by_symbol.get(name.upper())
        if not matches:
            missing_genes.append(name)
            continue
        for match in _by_assembly_rank(matches):
            regions.append(
                GeneLocation(
                    gene=name,
                    chr=match["chr"],
                    start=int(match["start"]),
                    end=int(match["end"]),
                    assembly_id=match["assembly_id"],
                    assembly=match["assembly_name"],
                )
            )
    return _GeneResolution(names=names_kept, regions=regions, missing=missing_genes, symbols=symbols)


async def check_gene_symbols(session: AsyncSession, names: list[str]) -> GeneSymbolCheckOut:
    """Which names a panel would get coordinates for, and which it would not, before an
    admin saves them: a name no loaded assembly knows (a typo, an old symbol, a retired
    Ensembl gene ID) is kept in the panel's gene list but has no region, so a filter on the
    panel finds nothing in it. An Ensembl gene ID comes with the symbol of the gene it names,
    for the admin to see which gene that is."""
    resolution = await _resolve_gene_regions(session, names)
    missing = set(resolution.missing)
    return GeneSymbolCheckOut(
        found=[name for name in resolution.names if name not in missing],
        missing=resolution.missing,
        symbols={gene_id: symbol for gene_id, symbol in resolution.symbols.items() if gene_id not in missing},
    )


async def _assembly_id_by_name(session: AsyncSession, assembly_name: str) -> str | None:
    """The loaded assembly of this name, if any."""
    result = await session.execute(
        text("SELECT id::text FROM assemblies WHERE assembly_name = :name"),
        {"name": assembly_name},
    )
    return result.scalar_one_or_none()


async def _ensure_panel_name_available(
    session: AsyncSession,
    name: str,
    *,
    existing_panel_id: str | None = None,
) -> None:
    if existing_panel_id is None:
        result = await session.execute(
            text(
                """
                SELECT id::text
                FROM gene_panels
                WHERE name = :name
                """
            ),
            {"name": name},
        )
        if result.scalar_one_or_none() is not None:
            raise HTTPException(status_code=409, detail="Panel already exists")
        return

    result = await session.execute(
        text(
            """
            SELECT id::text
            FROM gene_panels
            WHERE name = :name
              AND id::text <> :existing_panel_id
            """
        ),
        {"name": name, "existing_panel_id": existing_panel_id},
    )
    if result.scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail="Panel already exists")


async def _replace_panel_members(
    session: AsyncSession,
    *,
    panel_id: str,
    members: Sequence[_PanelMember],
    regions: list[GeneLocation],
) -> None:
    await session.execute(
        text("DELETE FROM gene_panel_genes WHERE panel_id = CAST(:panel_id AS uuid)"),
        {"panel_id": panel_id},
    )
    await session.execute(
        text("DELETE FROM gene_panel_regions WHERE panel_id = CAST(:panel_id AS uuid)"),
        {"panel_id": panel_id},
    )
    if members:
        await session.execute(
            text(
                """
                INSERT INTO gene_panel_genes (panel_id, gene, symbol)
                VALUES (CAST(:panel_id AS uuid), :gene, :symbol)
                """
            ),
            [
                {"panel_id": panel_id, "gene": member.gene, "symbol": member.symbol}
                for member in members
            ],
        )
    # Coordinates without an assembly cannot be scoped to one, so they are not stored;
    # the resolvers only produce such regions for an assembly that is not loaded.
    scoped = [region for region in regions if region.assembly_id]
    if scoped:
        await session.execute(
            text(
                """
                INSERT INTO gene_panel_regions (panel_id, assembly_id, gene, chr, start, "end")
                VALUES (CAST(:panel_id AS uuid), CAST(:assembly_id AS uuid), :gene, :chr, :start, :end)
                """
            ),
            [
                {
                    "panel_id": panel_id,
                    "assembly_id": region.assembly_id,
                    "gene": region.gene,
                    "chr": region.chr,
                    "start": region.start,
                    "end": region.end,
                }
                for region in scoped
            ],
        )


async def _panel_members_unchanged(
    session: AsyncSession,
    panel_id: str,
    *,
    members: Sequence[_PanelMember],
    regions: list[GeneLocation],
) -> bool:
    """Whether the panel holds these genes, with these symbols, and these regions already,
    and nothing else.

    The regions compared are the ones ``_replace_panel_members`` stores: those scoped to an
    assembly. The order of either list does not matter.
    """
    current_members = (await _fetch_panel_members(session, [panel_id])).get(panel_id, [])
    if set(current_members) != set(members):
        return False
    current_regions = (await _fetch_panel_regions(session, [panel_id])).get(panel_id, [])
    stored = {
        (str(row["assembly_id"]), str(row["gene"]), str(row["chr"]), int(row["start"]), int(row["end"]))
        for row in current_regions
    }
    wanted = {
        (str(region.assembly_id), region.gene, region.chr, int(region.start), int(region.end))
        for region in regions
        if region.assembly_id
    }
    return stored == wanted


async def _snapshot_panel_version(
    session: AsyncSession,
    *,
    panel_id: str,
    version: int,
    name: str,
    description: str | None,
    source: str | None,
    external_version: str | None,
    members: Sequence[_PanelMember],
    regions: list[GeneLocation],
    source_metadata: dict[str, Any] | None,
    user: CurrentUser,
) -> None:
    """Archive a snapshot of a panel version.

    Nothing in the app rewrites a snapshot, and the (panel, version) key refuses a second
    one under the same number. No trigger makes the table append-only, though, and
    deleting the panel deletes its snapshots (ON DELETE CASCADE).
    """
    await session.execute(
        text(
            """
            INSERT INTO gene_panel_versions
                (panel_id, version, name, description, source, external_version,
                 gene_count, genes, gene_symbols, regions, source_metadata, created_by,
                 created_by_email)
            VALUES
                (CAST(:panel_id AS uuid), :version, :name, :description, :source,
                 :external_version, :gene_count, CAST(:genes AS jsonb),
                 CAST(:gene_symbols AS jsonb), CAST(:regions AS jsonb),
                 CAST(:source_metadata AS jsonb), CAST(:created_by AS uuid), :created_by_email)
            """
        ),
        {
            "panel_id": panel_id,
            "version": version,
            "name": name,
            "description": description,
            "source": source,
            "external_version": external_version,
            "gene_count": len(members),
            "genes": json.dumps([member.gene for member in members]),
            "gene_symbols": json.dumps(_member_symbols(members), sort_keys=True),
            "regions": json.dumps(
                [
                    {
                        "gene": region.gene,
                        "chr": region.chr,
                        "start": region.start,
                        "end": region.end,
                        "assembly": region.assembly,
                    }
                    for region in regions
                ]
            ),
            "source_metadata": json.dumps(source_metadata or {}),
            "created_by": getattr(user, "id", None),
            "created_by_email": getattr(user, "email", None),
        },
    )


async def create_panel_data(
    session: AsyncSession,
    panel: GenePanelCreate,
    user: CurrentUser,
) -> GenePanelCreateResponse:
    _ensure_admin(user)
    await _ensure_panel_name_available(session, panel.name)

    resolution = (await _resolve_gene_regions(session, panel.genes)).folded()
    members = resolution.members()
    regions = resolution.regions
    missing_genes = resolution.missing

    description = panel.description.strip() if panel.description and panel.description.strip() else None

    created = await session.execute(
        text(
            """
            INSERT INTO gene_panels (name, description, created_by, created_at)
            VALUES (:name, :description, CAST(:created_by AS uuid), :created_at)
            RETURNING
                id::text AS id,
                name,
                created_by::text AS created_by,
                created_at,
                description
            """
        ),
        {
            "name": panel.name,
            "description": description,
            "created_by": user.id,
            "created_at": datetime.now(timezone.utc),
        },
    )
    panel_row = dict(created.mappings().one())
    panel_row["created_by_email"] = user.email
    panel_row["source"] = "local"
    panel_row["external_id"] = None
    panel_row["external_version"] = None
    panel_row["external_url"] = None
    panel_row["source_updated_at"] = None
    panel_row["source_metadata"] = {}
    panel_id = panel_row["id"]

    await _replace_panel_members(session, panel_id=panel_id, members=members, regions=regions)
    await _snapshot_panel_version(
        session,
        panel_id=panel_id,
        version=1,
        name=panel.name,
        description=description,
        source="local",
        external_version=None,
        members=members,
        regions=regions,
        source_metadata={},
        user=user,
    )

    await session.commit()
    panel_out = _panel_out_from_rows(
        panel_row,
        members,
        [region.model_dump() for region in regions],
    )
    message = f"Panel created with {_resolved_gene_count(regions)} of {len(members)} genes"
    if missing_genes:
        message += f"; missing genes: {', '.join(missing_genes)}"
    return GenePanelCreateResponse(
        panel=panel_out,
        message=message,
        missing_genes=missing_genes,
    )


async def update_panel_data(
    session: AsyncSession,
    panel_id: str,
    payload: GenePanelUpdate,
    user: CurrentUser,
) -> GenePanelCreateResponse:
    """Edit a manually-curated panel's gene set (add/remove) as a new version.

    The full desired gene list is supplied; the prior version stays archived. Only
    locally-curated panels are editable this way — generated/imported panels
    (Mendeliome, PanelApp) are updated by regenerating or re-importing.
    """
    _ensure_admin(user)
    panel_id = require_uuid(panel_id, "Invalid panel id")
    existing = (
        await session.execute(
            text(
                """
                SELECT id::text AS id, name, version,
                       source, description
                FROM gene_panels WHERE id = CAST(:panel_id AS uuid)
                FOR UPDATE
                """
            ),
            {"panel_id": panel_id},
        )
    ).mappings().first()
    if existing is None:
        raise HTTPException(status_code=404, detail="Panel not found")
    if existing["source"] != "local":
        raise HTTPException(
            status_code=400,
            detail=(
                f"The '{existing['source']}' panel '{existing['name']}' is generated/imported; "
                "update it by regenerating or re-importing rather than editing genes."
            ),
        )
    # Locked until the commit (FOR UPDATE above): a second edit waits, then finds this one's
    # version instead of saving its own list over it.
    if payload.expected_version is not None and payload.expected_version != int(existing["version"]):
        raise HTTPException(
            status_code=409,
            detail=(
                f"The panel has changed since you opened it: it is now at version "
                f"{int(existing['version'])}, not {payload.expected_version}."
            ),
        )

    resolution = (await _resolve_gene_regions(session, payload.genes)).folded()
    members = resolution.members()
    regions = resolution.regions
    missing_genes = resolution.missing
    description = (
        payload.description.strip()
        if payload.description and payload.description.strip()
        else existing["description"]
    )

    # The same genes with the same symbols: an Ensembl gene ID whose symbol the gene reference
    # now gives otherwise is another version, as the panel's filter reads the symbol too.
    current_members = set((await _fetch_panel_members(session, [panel_id])).get(panel_id, []))
    if current_members == set(members) and description == existing["description"]:
        panel_out = await get_panel_or_404(session, panel_id)
        return GenePanelCreateResponse(
            panel=panel_out,
            message=f"No changes — panel already at version {int(existing['version'])}.",
            missing_genes=missing_genes,
        )

    version = int(existing["version"]) + 1
    await session.execute(
        text(
            """
            UPDATE gene_panels
            SET version = :version, description = :description
            WHERE id = CAST(:panel_id AS uuid)
            """
        ),
        {"version": version, "description": description, "panel_id": panel_id},
    )
    await _replace_panel_members(session, panel_id=panel_id, members=members, regions=regions)
    await _snapshot_panel_version(
        session,
        panel_id=panel_id,
        version=version,
        name=existing["name"],
        description=description,
        source="local",
        external_version=None,
        members=members,
        regions=regions,
        source_metadata={},
        user=user,
    )
    await session.commit()
    panel_out = await get_panel_or_404(session, panel_id)
    message = (
        f"Panel updated to version {version}: {_resolved_gene_count(regions)} of "
        f"{len(members)} genes"
    )
    if missing_genes:
        message += f"; unresolved: {', '.join(missing_genes)}"
    return GenePanelCreateResponse(panel=panel_out, message=message, missing_genes=missing_genes)




async def delete_panel_data(
    session: AsyncSession,
    panel_id: str,
    user: CurrentUser,
) -> None:
    _ensure_admin(user)
    panel_id = require_uuid(panel_id, "Invalid panel id")
    # A panel an analysis is read within (its diagnostic panel, analysis_gene_panel) stays: the
    # analysis must first be given another one, on its clinical audit trail.
    in_use = (await session.execute(PANEL_IN_USE_SQL, {"panel_id": panel_id})).scalar() or 0
    if in_use:
        raise HTTPException(
            status_code=409,
            detail=(
                f"The panel is the diagnostic panel of {in_use} "
                f"{'analysis' if in_use == 1 else 'analyses'}: give "
                f"{'it' if in_use == 1 else 'them'} another panel first."
            ),
        )
    result = await session.execute(
        text("DELETE FROM gene_panels WHERE id = CAST(:panel_id AS uuid)"),
        {"panel_id": panel_id},
    )
    if rows_matched(result) == 0:
        raise HTTPException(status_code=404, detail="Panel not found")
    await session.commit()


# ---------------------------------------------------------------------------
# Gene-panel version history
# ---------------------------------------------------------------------------
async def list_panel_versions(session: AsyncSession, panel_id: str) -> GenePanelVersionListOut:
    from .panel_panelapp_mendeliome import list_panel_versions as _impl

    return await _impl(session, panel_id)


async def get_panel_version(session: AsyncSession, panel_id: str, version: int) -> GenePanelVersionDetail:
    from .panel_panelapp_mendeliome import get_panel_version as _impl

    return await _impl(session, panel_id, version)


async def import_panelapp_panel_data(
    session: AsyncSession,
    request: PanelAppImportRequest,
    user: CurrentUser,
) -> PanelAppImportResponse:
    from .panel_panelapp_mendeliome import import_panelapp_panel_data as _impl

    return await _impl(session, request, user)


async def regenerate_mendeliome(
    session: AsyncSession,
    user: CurrentUser,
    *,
    force: bool = False,
) -> MendeliomeRegenerateResponse:
    from .panel_panelapp_mendeliome import regenerate_mendeliome as _impl

    return await _impl(session, user, force=force)
