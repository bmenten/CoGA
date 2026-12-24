"""The gene panels a superuser makes, edits and deletes, and what every writer of a panel shares: its
name taken once, its genes and regions replaced, and each version archived.

``panel_catalog`` reads the panels, ``panel_gene_regions`` looks up their genes, and
``panel_panelapp_mendeliome`` writes the panels imported from PanelApp and the Mendeliome.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import require_uuid, rows_matched
from ..schemas import GeneLocation, GenePanelCreate, GenePanelCreateResponse, GenePanelUpdate
from .access_control import CurrentUser, has_superuser_rights
from .analysis_gene_panel import PANEL_IN_USE_SQL
from .panel_catalog import (
    _fetch_panel_members,
    _fetch_panel_regions,
    _member_symbols,
    _panel_out_from_rows,
    _PanelMember,
    get_panel_or_404,
)
from .gene_names import refused_name
from .panel_gene_regions import _GeneResolution, _resolve_gene_regions, _resolved_gene_count


def _ensure_admin(user: CurrentUser) -> None:
    # Gene panels are a superuser's or an admin's to change.
    if not has_superuser_rights(user):
        raise HTTPException(status_code=403, detail="Not authorized")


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


async def _ensure_panel_document(
    session: AsyncSession, *, number: str | None, version: str | None, existing_panel_id: str = ""
) -> None:
    """Refuse a document version without a document number (422), and the document of another of CoGA's
    own panels (409): one document lays down one panel."""
    if number is None:
        if version is not None:
            raise HTTPException(status_code=422, detail="Give the document number the version is of.")
        return
    other = (
        await session.execute(
            text(
                """
                SELECT name
                FROM gene_panels
                WHERE source = 'local' AND external_id = :number AND id::text <> :existing_panel_id
                """
            ),
            {"number": number, "existing_panel_id": existing_panel_id},
        )
    ).scalar_one_or_none()
    if other is not None:
        raise HTTPException(status_code=409, detail=f"The panel {other} already has document number {number}.")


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


async def _resolve_edited_genes(session: AsyncSession, genes: Sequence[str]) -> _GeneResolution:
    """The genes a superuser saves in a panel. A name several genes have is refused (400) with those
    genes: the panel is frozen in signed records, so a person picks the gene."""
    resolution = (await _resolve_gene_regions(session, genes)).folded()
    if resolution.shared:
        raise HTTPException(status_code=400, detail=" ".join(filter(None, map(refused_name, resolution.shared))))
    return resolution


async def create_panel_data(
    session: AsyncSession,
    panel: GenePanelCreate,
    user: CurrentUser,
) -> GenePanelCreateResponse:
    _ensure_admin(user)
    await _ensure_panel_name_available(session, panel.name)
    await _ensure_panel_document(session, number=panel.external_id, version=panel.external_version)

    resolution = await _resolve_edited_genes(session, panel.genes)
    members = resolution.members()
    regions = resolution.regions
    missing_genes = resolution.missing

    description = panel.description.strip() if panel.description and panel.description.strip() else None

    created = await session.execute(
        text(
            """
            INSERT INTO gene_panels (name, description, external_id, external_version, created_by, created_at)
            VALUES (:name, :description, :external_id, :external_version, CAST(:created_by AS uuid), :created_at)
            RETURNING
                id::text AS id,
                name,
                created_by::text AS created_by,
                created_at,
                description,
                external_id,
                external_version
            """
        ),
        {
            "name": panel.name,
            "description": description,
            "external_id": panel.external_id,
            "external_version": panel.external_version,
            "created_by": user.id,
            "created_at": datetime.now(timezone.utc),
        },
    )
    panel_row = dict(created.mappings().one())
    panel_row["created_by_email"] = user.email
    panel_row["source"] = "local"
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
        external_version=panel.external_version,
        members=members,
        regions=regions,
        source_metadata=resolution.name_metadata(),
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
    message += resolution.said_of_names()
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
    """Edit a manually-curated panel's gene set (add/remove) or its document as a new version.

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
                       source, description, external_id, external_version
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
    held = {"external_id": existing["external_id"], "external_version": existing["external_version"]}
    document = {**held, **payload.model_dump(include={*held}, exclude_unset=True)}
    await _ensure_panel_document(
        session, number=document["external_id"], version=document["external_version"], existing_panel_id=panel_id
    )

    resolution = await _resolve_edited_genes(session, payload.genes)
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
    if current_members == set(members) and description == existing["description"] and document == held:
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
            SET version = :version, description = :description,
                external_id = :external_id, external_version = :external_version
            WHERE id = CAST(:panel_id AS uuid)
            """
        ),
        {"version": version, "description": description, "panel_id": panel_id, **document},
    )
    await _replace_panel_members(session, panel_id=panel_id, members=members, regions=regions)
    await _snapshot_panel_version(
        session,
        panel_id=panel_id,
        version=version,
        name=existing["name"],
        description=description,
        source="local",
        external_version=document["external_version"],
        members=members,
        regions=regions,
        source_metadata=resolution.name_metadata(),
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
    message += resolution.said_of_names()
    return GenePanelCreateResponse(panel=panel_out, message=message, missing_genes=missing_genes)


async def delete_panel_data(
    session: AsyncSession,
    panel_id: str,
    user: CurrentUser,
) -> None:
    _ensure_admin(user)
    panel_id = require_uuid(panel_id, "Invalid panel id")
    # A panel an analysis is asked to be read on (analysis_gene_panel: requested for it, or its
    # diagnostic panel) stays: the analysis must first lose it, on its clinical audit trail.
    in_use = (await session.execute(PANEL_IN_USE_SQL, {"panel_id": panel_id})).scalar() or 0
    if in_use:
        raise HTTPException(
            status_code=409,
            detail=(
                f"The panel is requested for, or the diagnostic panel of, {in_use} "
                f"{'analysis' if in_use == 1 else 'analyses'}: remove it there first."
            ),
        )
    result = await session.execute(
        text("DELETE FROM gene_panels WHERE id = CAST(:panel_id AS uuid)"),
        {"panel_id": panel_id},
    )
    if rows_matched(result) == 0:
        raise HTTPException(status_code=404, detail="Panel not found")
    await session.commit()
