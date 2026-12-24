"""The gene panels a family's analysis applied, on its clinical audit trail (REQ-CARR-003).

A search of a family's variants that applies a gene panel is part of the analysis that a
sign-out closes, so the signed record must say which panel, at which version, the analysis
applied. Nothing recorded it: the HTTP audit log keeps only the query's keys by default
(``AUDIT_LOG_QUERY_STRING_MODE=keys``), is written in batches after the response, and can
be switched off, so it cannot anchor a signed record.

A family search that applies a panel therefore records it on the family's clinical audit
trail (``panel_applied``), before the search runs: the panel's id, name and local version
and the release of its source (PanelApp's version of the panel, or the Monarch release of
the Mendeliome) as they are at that moment, and the family's analysis the search reads
(``analysis_scope``). Each panel version is recorded once per analysis, the first time a search of
it applies it: a panel edited or imported again since (each version is archived) is recorded again
when a search next applies it. The events are hash-chained with the family's other clinical
events, and a sign-out freezes them (``report_signout_service``, section ``gene_panels``).

An analysis's record and its gene coverage hold the panels its own searches applied, never those of
the family's other analyses. A search of no analysis the family holds (the family held none, or the
search read data none of its analyses claims) stands in each, as a shared review does
(``analysis_reviews``), and the record says so.

A search the event cannot be recorded for fails with it: a panel the record would not name
is not applied.
"""

from __future__ import annotations

from typing import Any, Collection, Mapping

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import canonical_uuid
from .access_control import CurrentUser
from .analysis_scope import review_belongs
from .clinical_audit_service import audit_actor, lock_clinical_audit_chain, record_clinical_event
from .family_metadata_context import FamilyMetadataContext
from .family_package_records import analysis_label
from .stored_values import iso_or_text, text_or_none

PANEL_APPLIED_ACTION = "panel_applied"

# The searches that apply a panel to a family's data, as the event names them.
PANEL_SEARCHES: dict[str, str] = {
    "small_variants": "the small-variant search",
    "small_variants_export": "the small-variant export",
    "structural_variants": "the structural-variant search",
    "structural_variants_export": "the structural-variant export",
    "nipt_variants": "the NIPT variant search",
    "nipt_variants_export": "the NIPT variant export",
    "nipt_coverage": "the NIPT coverage",
    "nipt_diagnostic_candidates": "the NIPT diagnostic candidates",
    "tracks": "the genome tracks",
    "gene_coverage": "the gene coverage",
    "couple_screen": "the carrier couple page",
}

PANEL_SQL = text(
    """
    SELECT gp.id::text AS panel_id,
           gp.name,
           gp.version,
           gp.source,
           gp.external_id,
           gp.external_version,
           gp.source_updated_at,
           gp.source_metadata,
           (SELECT count(*) FROM gene_panel_genes g WHERE g.panel_id = gp.id) AS gene_count
    FROM gene_panels gp
    WHERE gp.id = CAST(:panel_id AS uuid)
    """
)

_VERSION_GENES_SQL = text(
    """
    SELECT v.panel_id::text AS panel_id, v.version, v.genes, v.gene_symbols
    FROM gene_panel_versions v
    JOIN unnest(CAST(:panels AS uuid[]), CAST(:versions AS integer[])) AS wanted(panel_id, version)
      ON wanted.panel_id = v.panel_id AND wanted.version = v.version
    """
)

_RECORDED_SQL = text(
    """
    SELECT 1
    FROM clinical_audit_events
    WHERE family_id = CAST(:family_uuid AS uuid)
      AND action = :action
      AND metadata ->> 'analysis' = :analysis
      AND after ->> 'panel_id' = :panel_id
      AND after ->> 'version' = :version
      AND COALESCE(after ->> 'external_version', '') = :external_version
    LIMIT 1
    """
)

_APPLIED_SQL = text(
    """
    SELECT created_at, actor, after, metadata ->> 'analysis' AS analysis
    FROM clinical_audit_events
    WHERE family_id = CAST(:family_uuid AS uuid)
      AND action = :action
    ORDER BY created_at, id
    """
)


def _record(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def panel_identity(row: Mapping[str, Any]) -> dict[str, Any]:
    """What identifies the gene set a search applied: the panel, its local version and the
    release of its source, as the panel row holds them now."""
    metadata = _record(row.get("source_metadata"))
    options = _record(metadata.get("import_options"))
    levels = options.get("confidence_levels")
    return {
        "panel_id": str(row["panel_id"]),
        "name": str(row.get("name") or ""),
        "version": int(row.get("version") or 0),
        "source": text_or_none(row.get("source")),
        "gene_count": int(row.get("gene_count") or 0),
        # PanelApp's panel id and its version of the panel, or the Mendeliome's Monarch
        # release: the release CoGA read the panel from.
        "external_id": text_or_none(row.get("external_id")),
        "external_version": text_or_none(row.get("external_version")),
        "external_version_created": text_or_none(metadata.get("version_created")),
        "confidence_levels": sorted(str(level) for level in levels) if isinstance(levels, list) else None,
        "source_updated_at": iso_or_text(row.get("source_updated_at")),
    }


def describe_panel(panel: Mapping[str, Any]) -> str:
    name = panel.get("name") or panel.get("panel_id")
    described = f"Gene panel {name} version {panel.get('version')}"
    release = panel.get("external_version")
    if panel.get("source") == "panelapp":
        described += f" (PanelApp panel {panel.get('external_id')}, version {release or 'not stated'})"
    elif panel.get("source") == "local" and panel.get("external_id"):
        described += f" (document {panel['external_id']}{f', version {release}' if release else ''})"
    elif release:
        described += f" ({panel.get('source')} release {release})"
    return described


async def stored_panel(session: AsyncSession, panel_id: str | None) -> dict[str, Any] | None:
    """The identity (``panel_identity``) of the panel ``panel_id`` as it is now; None for a value that
    names no panel."""
    panel_uuid = canonical_uuid(panel_id) if panel_id else None
    if panel_uuid is None:
        return None
    row = (await session.execute(PANEL_SQL, {"panel_id": panel_uuid})).mappings().first()
    return None if row is None else panel_identity(dict(row))


async def panel_version_genes(
    session: AsyncSession, panels: Collection[tuple[str, int]]
) -> dict[tuple[str, int], dict[str, str]]:
    """The genes of each panel version of ``panels`` (panel id, version) CoGA still holds: each
    gene's symbol by the name the panel holds it under, its Ensembl gene ID or the symbol itself."""
    wanted = sorted(panels)
    rows = (
        await session.execute(
            _VERSION_GENES_SQL,
            {"panels": [panel for panel, _ in wanted], "versions": [version for _, version in wanted]},
        )
    ).mappings().all()
    return {
        (row["panel_id"], row["version"]): {name: row["gene_symbols"].get(name, name) for name in row["genes"]}
        for row in rows
    }


async def record_family_panel_use(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    panel_id: str | None,
    user: CurrentUser,
    search: str,
) -> None:
    """Record that a search of the analysis ``context.scope`` names applies ``panel_id``, the
    first time a search of that analysis applies this version of the panel, and commit. Call it
    before the search runs.

    A value that names no panel records nothing: the search itself refuses it. A search that must
    name one of the family's analyses and names none is refused here (``AnalysisNotNamed``), so
    nothing is recorded that no search applied.
    """
    panel = await stored_panel(session, panel_id)
    if panel is None:
        return
    analysis = context.scope.require_named().review_analysis
    lookup = {
        "family_uuid": context.family_uuid,
        "action": PANEL_APPLIED_ACTION,
        "analysis": analysis,
        "panel_id": panel["panel_id"],
        "version": str(panel["version"]),
        "external_version": panel["external_version"] or "",
    }
    if (await session.execute(_RECORDED_SQL, lookup)).first() is not None:
        return
    # The family's audit-chain lock, which record_clinical_event takes too, before the
    # second look: two searches applying the panel at once record it once.
    await lock_clinical_audit_chain(session, context.family_id)
    if (await session.execute(_RECORDED_SQL, lookup)).first() is not None:
        await session.commit()
        return
    label = PANEL_SEARCHES.get(search, search)
    of_analysis = f" of the {analysis_label(analysis) or analysis}" if analysis else ""
    await record_clinical_event(
        session,
        family_uuid=context.family_uuid,
        family_identifier=context.family_id,
        variant_id=None,
        actor=audit_actor(user),
        actor_id=getattr(user, "id", None),
        action=PANEL_APPLIED_ACTION,
        summary=f"{describe_panel(panel)} first applied to {label}{of_analysis}",
        before=None,
        after={**panel, "search": search},
        metadata={"analysis": analysis},
    )
    await session.commit()


async def applied_gene_panels(session: AsyncSession, context: FamilyMetadataContext) -> list[dict[str, Any]]:
    """Each panel version the searches of the analysis ``context.scope`` names applied, with when
    and by whom it was first applied, as the family's clinical audit trail records it
    (``record_family_panel_use``): from that analysis's events and those of no analysis the family
    holds (``review_belongs``; every event for the whole family), a version once, at its first use,
    with the ``analysis`` that use was of (None for a search of no one analysis), so a later use
    never changes an entry a record holds. Sorted, for a stable content hash."""
    rows = (
        await session.execute(
            _APPLIED_SQL, {"family_uuid": context.family_uuid, "action": PANEL_APPLIED_ACTION}
        )
    ).mappings().all()
    scope = context.scope
    applied: dict[tuple[str, int, str], dict[str, Any]] = {}
    for row in rows:
        after = _record(row.get("after"))
        panel_id = text_or_none(after.get("panel_id"))
        if panel_id is None or not review_belongs(scope.analysis, scope.held, row["analysis"]):
            continue
        version = int(after.get("version") or 0)
        external_version = text_or_none(after.get("external_version"))
        levels = after.get("confidence_levels")
        applied.setdefault(
            (panel_id, version, external_version or ""),
            {
                "panel_id": panel_id,
                "name": text_or_none(after.get("name")),
                "version": version,
                "source": text_or_none(after.get("source")),
                "gene_count": int(after.get("gene_count") or 0),
                "external_id": text_or_none(after.get("external_id")),
                "external_version": external_version,
                "external_version_created": text_or_none(after.get("external_version_created")),
                "confidence_levels": (
                    sorted(str(level) for level in levels) if isinstance(levels, list) else None
                ),
                "source_updated_at": text_or_none(after.get("source_updated_at")),
                "first_applied_at": iso_or_text(row.get("created_at")),
                "first_applied_by": text_or_none(row.get("actor")),
                "first_search": text_or_none(after.get("search")),
                "analysis": row["analysis"] or None,
            },
        )
    return sorted(
        applied.values(),
        key=lambda panel: (
            str(panel["name"] or "").lower(),
            panel["panel_id"],
            panel["version"],
            panel["external_version"] or "",
        ),
    )
