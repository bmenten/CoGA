"""PanelApp panel import and Mendeliome automatic panel regeneration."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import require_uuid
from ..schemas import (
    GeneLocation,
    GenePanelVersionDetail,
    GenePanelVersionListOut,
    GenePanelVersionSummary,
    MendeliomeRegenerateResponse,
    PanelAppImportRequest,
    PanelAppImportResponse,
)
from .access_control import CurrentUser
from .panel_metadata_service import (
    _assembly_id_by_name,
    _ensure_admin,
    _ensure_panel_name_available,
    _fetch_panel_members,
    _fetch_panel_rows,
    _panel_members_unchanged,
    _panel_out_from_rows,
    _replace_panel_members,
    _resolve_gene_regions,
    _resolved_gene_count,
    _snapshot_panel_version,
    get_panel_or_404,
)
from .panelapp_service import (
    extract_panelapp_import_content,
    fetch_panelapp_panel,
    panelapp_default_panel_name,
    panelapp_panel_url,
    panelapp_selection,
    panelapp_selection_label,
)
from .stored_values import dict_or_empty, list_or_empty

async def import_panelapp_panel_data(
    session: AsyncSession,
    request: PanelAppImportRequest,
    user: CurrentUser,
) -> PanelAppImportResponse:
    """Import a PanelApp panel, or import again one the catalog already holds.

    A panel is a PanelApp panel with the confidence levels it takes (``external_selection``):
    the same PanelApp panel imported green only, green and amber, or green, amber and red is
    three panels, each with its own name, versions and genes. The first import of a selection
    archives its panel as version 1. An import that gives the panel other genes or regions
    (from another PanelApp release, with other options, or with another assembly loaded)
    makes the next version and archives it; one that leaves both as they are keeps the
    version and archives nothing, but still records PanelApp's version, the options and the
    time of the import. The prioritised-ranking cache keys a panel on its version, so a
    ranking built on the earlier genes is no longer an exact hit. ``external_version`` stays
    PanelApp's own version of the panel.
    """
    _ensure_admin(user)
    if not request.confidence_levels:
        raise HTTPException(status_code=400, detail="At least one PanelApp confidence level is required")

    payload = await fetch_panelapp_panel(request.panelapp_id, version=request.version)
    content = extract_panelapp_import_content(
        payload,
        confidence_levels=request.confidence_levels,
        include_regions=request.include_regions,
        include_strs=request.include_strs,
        assembly=request.assembly,
    )
    # Every gene is resolved in every loaded assembly. A gene PanelApp gives an Ensembl gene ID
    # is kept by its ID, with the gene reference's symbol for it, or PanelApp's where no loaded
    # assembly knows the ID; a symbol of the same gene (an STR's, where PanelApp gives it no
    # ID) is that gene.
    reference = (
        await _resolve_gene_regions(session, content.genes, stated_symbols=content.gene_symbols)
    ).folded()
    # PanelApp's own coordinates are for the requested assembly. They are stored for that
    # assembly when it is loaded; otherwise they apply to no family and are not kept. They win
    # for the genes and the assembly they cover.
    requested_assembly_id = await _assembly_id_by_name(session, request.assembly)
    panelapp_regions: list[GeneLocation] = []
    if requested_assembly_id:
        seen: set[tuple[str, str, int, int]] = set()
        for region in content.regions:
            kept = region.model_copy(
                update={
                    "gene": reference.folded_into.get(region.gene, region.gene),
                    "assembly_id": requested_assembly_id,
                    "assembly": request.assembly,
                }
            )
            key = (kept.gene.upper(), kept.chr, kept.start, kept.end)
            if key not in seen:
                seen.add(key)
                panelapp_regions.append(kept)
    covered = {(region.gene.upper(), region.assembly_id) for region in panelapp_regions}
    regions = panelapp_regions + [
        region
        for region in reference.regions
        if (region.gene.upper(), region.assembly_id) not in covered
    ]
    members = reference.members()
    located = {region.gene for region in regions}
    missing_genes = [member.gene for member in members if member.gene not in located]
    if not members and not regions:
        raise HTTPException(status_code=400, detail="No PanelApp entities matched the selected import options")

    external_id = str(request.panelapp_id)
    external_selection = panelapp_selection(request.confidence_levels)
    # Locked until the commit: the version this import makes, and whether it makes one,
    # are decided against the panel as it is, not as another import is leaving it.
    existing = (
        await session.execute(
            text(
                """
                SELECT id::text AS id, version
                FROM gene_panels
                WHERE source = 'panelapp' AND external_id = :external_id
                  AND external_selection = :external_selection
                FOR UPDATE
                """
            ),
            {"external_id": external_id, "external_selection": external_selection},
        )
    ).mappings().first()
    existing_panel_id = existing["id"] if existing is not None else None
    name = (
        request.name.strip()
        if request.name and request.name.strip()
        else panelapp_default_panel_name(payload, request.confidence_levels)
    )
    await _ensure_panel_name_available(session, name, existing_panel_id=existing_panel_id)

    source_metadata = {
        **content.metadata,
        "missing_coordinate_genes": missing_genes,
    }
    source_metadata_json = json.dumps(source_metadata, sort_keys=True, default=str)
    now = datetime.now(timezone.utc)
    external_version = str(payload.get("version") or request.version or "")
    description = (
        f"Imported from PanelApp {request.panelapp_id}"
        f" version {payload.get('version') or request.version or 'latest'},"
        f" confidence {panelapp_selection_label(request.confidence_levels)}."
    )
    if payload.get("disease_group"):
        description += f" Disease group: {payload['disease_group']}."
    if payload.get("relevant_disorders"):
        description += f" Relevant disorders: {', '.join(str(value) for value in payload['relevant_disorders'])}."

    if existing is not None:
        # Other genes or regions are a new version; the same ones keep the version, as an
        # edit that changes nothing does.
        changed = not await _panel_members_unchanged(
            session, existing["id"], members=members, regions=regions
        )
        version = int(existing["version"]) + 1 if changed else int(existing["version"])
        updated = await session.execute(
            text(
                """
                UPDATE gene_panels
                SET
                    name = :name,
                    description = :description,
                    version = :version,
                    external_version = :external_version,
                    external_url = :external_url,
                    source_updated_at = :source_updated_at,
                    source_metadata = CAST(:source_metadata_json AS jsonb)
                WHERE id = CAST(:panel_id AS uuid)
                RETURNING
                    id::text AS id,
                    name,
                    created_by::text AS created_by,
                    created_at,
                    description,
                    source,
                    external_id,
                    external_selection,
                    external_version,
                    external_url,
                    source_updated_at,
                    source_metadata
                """
            ),
            {
                "panel_id": existing_panel_id,
                "name": name,
                "description": description,
                "version": version,
                "external_version": external_version,
                "external_url": panelapp_panel_url(request.panelapp_id),
                "source_updated_at": now,
                "source_metadata_json": source_metadata_json,
            },
        )
        panel_row = dict(updated.mappings().one())
        panel_id = panel_row["id"]
    else:
        changed = True
        version = 1
        created = await session.execute(
            text(
                """
                INSERT INTO gene_panels (
                    name,
                    description,
                    source,
                    external_id,
                    external_selection,
                    external_version,
                    external_url,
                    source_updated_at,
                    source_metadata,
                    created_by,
                    created_at
                )
                VALUES (
                    :name,
                    :description,
                    'panelapp',
                    :external_id,
                    :external_selection,
                    :external_version,
                    :external_url,
                    :source_updated_at,
                    CAST(:source_metadata_json AS jsonb),
                    CAST(:created_by AS uuid),
                    :created_at
                )
                RETURNING
                    id::text AS id,
                    name,
                    created_by::text AS created_by,
                    created_at,
                    description,
                    source,
                    external_id,
                    external_selection,
                    external_version,
                    external_url,
                    source_updated_at,
                    source_metadata
                """
            ),
            {
                "name": name,
                "description": description,
                "external_id": external_id,
                "external_selection": external_selection,
                "external_version": external_version,
                "external_url": panelapp_panel_url(request.panelapp_id),
                "source_updated_at": now,
                "source_metadata_json": source_metadata_json,
                "created_by": user.id,
                "created_at": now,
            },
        )
        panel_row = dict(created.mappings().one())
        panel_id = panel_row["id"]

    if changed:
        await _replace_panel_members(session, panel_id=panel_id, members=members, regions=regions)
        await _snapshot_panel_version(
            session,
            panel_id=panel_id,
            version=version,
            name=name,
            description=description,
            source="panelapp",
            external_version=external_version,
            members=members,
            regions=regions,
            source_metadata=source_metadata,
            user=user,
        )
    panel_rows = await _fetch_panel_rows(session, [panel_id])
    if panel_rows:
        panel_row = panel_rows[0]
    await session.commit()

    panel_out = _panel_out_from_rows(panel_row, members, [region.model_dump() for region in regions])
    contents = (
        f"{len(members)} genes and {len(regions)} regions"
        f" ({panelapp_selection_label(request.confidence_levels)})"
    )
    if existing is None:
        message = f"PanelApp panel imported as version {version} with {contents}"
    elif changed:
        message = f"PanelApp panel updated to version {version} with {contents}"
    else:
        message = f"PanelApp panel kept at version {version}: the same {contents}"
    if missing_genes:
        message += f"; no coordinates for: {', '.join(missing_genes)}"
    if content.regions and not requested_assembly_id:
        message += (
            f"; PanelApp's {request.assembly} coordinates were not kept, because "
            f"{request.assembly} is not a loaded assembly"
        )
    return PanelAppImportResponse(
        panel=panel_out,
        message=message,
        missing_genes=missing_genes,
        imported_gene_count=len(members),
        imported_region_count=len(regions),
    )




# ---------------------------------------------------------------------------
# Mendeliome — all genes with a Mendelian disease association in Monarch
# ---------------------------------------------------------------------------

MENDELIOME_NAME = "Mendeliome"
MENDELIOME_SOURCE = "mendeliome"
# Disease associations: 'causes' (causal) + 'gene_associated_with_condition'
# (disease-associated). Risk modifiers ('contributes_to', 'increased_likelihood')
# are intentionally excluded.
_MENDELIOME_PREDICATES = ("causes", "gene_associated_with_condition")


async def _select_mendeliome_genes(session: AsyncSession) -> tuple[list[str], str | None]:
    rows = (
        await session.execute(
            text(
                """
                SELECT DISTINCT gene_symbol
                FROM monarch_gene_disease
                WHERE predicate = ANY(:predicates)
                  AND coalesce(gene_symbol, '') <> ''
                ORDER BY gene_symbol
                """
            ),
            {"predicates": list(_MENDELIOME_PREDICATES)},
        )
    ).mappings().all()
    genes = [str(row["gene_symbol"]).strip() for row in rows if str(row["gene_symbol"]).strip()]
    release = (
        await session.execute(text("SELECT max(release_version) FROM monarch_gene_disease"))
    ).scalar()
    return genes, (str(release) if release else None)


async def _mendeliome_panel(session: AsyncSession) -> dict[str, Any] | None:
    row = (
        await session.execute(
            text(
                """
                SELECT id::text AS id, version
                FROM gene_panels
                WHERE source = :source
                ORDER BY created_at
                LIMIT 1
                """
            ),
            {"source": MENDELIOME_SOURCE},
        )
    ).mappings().first()
    return dict(row) if row else None


async def regenerate_mendeliome(
    session: AsyncSession, user: CurrentUser, *, force: bool = False
) -> MendeliomeRegenerateResponse:
    """Build (or re-version) the Mendeliome panel from the loaded Monarch release.

    A new archived version is created only when the gene set actually changes; an
    unchanged refresh just re-stamps the panel with the latest Monarch release.
    """
    _ensure_admin(user)
    genes, release = await _select_mendeliome_genes(session)
    if not genes:
        raise HTTPException(
            status_code=409,
            detail="Monarch gene–disease data is not loaded; cannot build the Mendeliome.",
        )
    resolution = (await _resolve_gene_regions(session, genes)).folded()
    members = resolution.members()
    deduped = resolution.names
    regions = resolution.regions
    missing_genes = resolution.missing
    now = datetime.now(timezone.utc)
    description = (
        "All genes with a Mendelian disease association in the Monarch knowledge graph "
        "(predicates: causes, gene_associated_with_condition; aggregating OMIM, Orphanet "
        f"and ClinGen). Generated from Monarch release {release or 'unknown'}."
    )
    source_metadata = {
        "generated": True,
        "monarch_release": release,
        "predicates": list(_MENDELIOME_PREDICATES),
        "gene_count": len(deduped),
        "resolved_count": _resolved_gene_count(regions),
        "missing_count": len(missing_genes),
    }

    existing = await _mendeliome_panel(session)
    if existing is None:
        created = await session.execute(
            text(
                """
                INSERT INTO gene_panels
                    (name, description, source, external_id, external_version,
                     source_updated_at, source_metadata, version, created_by, created_at)
                VALUES
                    (:name, :description, :source, :external_id, :external_version,
                     :source_updated_at, CAST(:source_metadata AS jsonb), 1,
                     CAST(:created_by AS uuid), :created_at)
                RETURNING id::text AS id
                """
            ),
            {
                "name": MENDELIOME_NAME,
                "description": description,
                "source": MENDELIOME_SOURCE,
                "external_id": MENDELIOME_SOURCE,
                "external_version": release,
                "source_updated_at": now,
                "source_metadata": json.dumps(source_metadata),
                "created_by": user.id,
                "created_at": now,
            },
        )
        panel_id = created.mappings().one()["id"]
        version = 1
        changed = True
        await _replace_panel_members(session, panel_id=panel_id, members=members, regions=regions)
        await _snapshot_panel_version(
            session,
            panel_id=panel_id,
            version=version,
            name=MENDELIOME_NAME,
            description=description,
            source=MENDELIOME_SOURCE,
            external_version=release,
            members=members,
            regions=regions,
            source_metadata=source_metadata,
            user=user,
        )
        message = f"Mendeliome created with {len(deduped)} genes (Monarch {release or 'unknown'})."
    else:
        panel_id = existing["id"]
        current_version = int(existing["version"])
        current_members = set((await _fetch_panel_members(session, [panel_id])).get(panel_id, []))
        if not force and current_members == set(members):
            await session.execute(
                text(
                    """
                    UPDATE gene_panels
                    SET external_version = :release,
                        source_updated_at = :now,
                        source_metadata = CAST(:source_metadata AS jsonb)
                    WHERE id = CAST(:panel_id AS uuid)
                    """
                ),
                {
                    "release": release,
                    "now": now,
                    "source_metadata": json.dumps(source_metadata),
                    "panel_id": panel_id,
                },
            )
            version = current_version
            changed = False
            message = (
                f"Mendeliome already current — no gene changes for Monarch "
                f"{release or 'unknown'} (version {version})."
            )
        else:
            version = current_version + 1
            await session.execute(
                text(
                    """
                    UPDATE gene_panels
                    SET version = :version,
                        description = :description,
                        external_version = :release,
                        source_updated_at = :now,
                        source_metadata = CAST(:source_metadata AS jsonb)
                    WHERE id = CAST(:panel_id AS uuid)
                    """
                ),
                {
                    "version": version,
                    "description": description,
                    "release": release,
                    "now": now,
                    "source_metadata": json.dumps(source_metadata),
                    "panel_id": panel_id,
                },
            )
            await _replace_panel_members(session, panel_id=panel_id, members=members, regions=regions)
            await _snapshot_panel_version(
                session,
                panel_id=panel_id,
                version=version,
                name=MENDELIOME_NAME,
                description=description,
                source=MENDELIOME_SOURCE,
                external_version=release,
                members=members,
                regions=regions,
                source_metadata=source_metadata,
                user=user,
            )
            changed = True
            message = (
                f"Mendeliome updated to version {version}: {len(deduped)} genes "
                f"(Monarch {release or 'unknown'})."
            )

    await session.commit()
    panel_out = await get_panel_or_404(session, panel_id)
    return MendeliomeRegenerateResponse(
        panel=panel_out,
        message=message,
        changed=changed,
        version=version,
        monarch_release=release,
        gene_count=len(deduped),
        missing_genes=missing_genes,
    )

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


