"""The gene panels a family's analysis is asked to be read on: their rows
(``family_analysis_gene_panels``), and what a signed record freezes of each.

An analysis names panels, CoGA's own, and reads the version each has now; a sign-out freezes that
version and the digest of its gene list, so a panel edited since shows as a change. Every change of
an analysis's panels is an event on the family's clinical audit trail, with the panels before and
after.

A rare-disease analysis has any number, read one at a time, and a carrier screen one at most
(REQ-DIAG-018; ``requested_panels``, ``requested_panel_update``). A monogenic NIPT has one at most, its
diagnostic panel (REQ-NIPT-019; ``set_analysis_gene_panel``), within which it is read and reported.

A panel an analysis names cannot be deleted (the table's foreign key is RESTRICT;
``panel_metadata_service.delete_panel_data`` refuses it with 409).
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import canonical_uuid
from .access_control import CurrentUser
from .clinical_audit_service import audit_actor, lock_clinical_audit_chain, record_clinical_event
from .gene_names import matching_names
from .hash_chain import canonical_hash
from .panel_use_audit import describe_panel, stored_panel
from .requested_panels import requested_panel_rows

DIAGNOSTIC_PANEL_ACTION = "diagnostic_panel_set"
_PANEL_NOT_FOUND = "Panel not found"

_ANALYSIS_PANELS_SQL = text(
    """
    SELECT a.panel_id::text AS panel_id, a.set_by, a.set_at
    FROM family_analysis_gene_panels a
    JOIN gene_panels gp ON gp.id = a.panel_id
    WHERE a.family_id = CAST(:family_uuid AS uuid) AND a.analysis = :analysis
    ORDER BY a.set_at, gp.name
    """
)

_PANEL_GENES_SQL = text(
    """
    SELECT gene, symbol
    FROM gene_panel_genes
    WHERE panel_id = CAST(:panel_id AS uuid)
    ORDER BY gene
    """
)

_REMOVE_OTHERS_SQL = text(
    """
    DELETE FROM family_analysis_gene_panels
    WHERE family_id = CAST(:family_uuid AS uuid) AND analysis = :analysis
      AND panel_id <> ALL(CAST(:panels AS uuid[]))
    """
)

_ADD_SQL = text(
    """
    INSERT INTO family_analysis_gene_panels (family_id, analysis, panel_id, set_by)
    SELECT CAST(:family_uuid AS uuid), :analysis, added.panel_id, :set_by
    FROM unnest(CAST(:panels AS uuid[])) AS added(panel_id)
    ON CONFLICT (family_id, analysis, panel_id) DO NOTHING
    """
)

PANEL_IN_USE_SQL = text(
    "SELECT count(*) FROM family_analysis_gene_panels WHERE panel_id = CAST(:panel_id AS uuid)"
)


@dataclass(frozen=True, slots=True)
class AnalysisGenePanel:
    """A panel an analysis names, as it is now: its identity (``panel_use_audit.panel_identity``:
    id, name, local version, source and its release), the symbol of each of its genes by the gene
    as stored (an HGNC symbol or an Ensembl gene id), and who gave it to the analysis and when."""

    identity: dict[str, Any]
    symbols: Mapping[str, str]
    set_by: str
    set_at: datetime

    @property
    def panel_id(self) -> str:
        return str(self.identity["panel_id"])

    @property
    def gene_symbols(self) -> tuple[str, ...]:
        """Its genes by symbol, sorted, each once."""
        return tuple(sorted(set(self.symbols.values())))

    def frozen(self) -> dict[str, Any]:
        """What a signed record holds of it: its identity and the digest of its gene list."""
        return {**self.identity, "genes_digest": canonical_hash(list(self.symbols))}


async def _panel_symbols(session: AsyncSession, panel_id: str) -> dict[str, str]:
    """The symbol of each of a panel's genes by the gene as stored: an Ensembl gene id's is stored
    beside it, a symbol is its own."""
    rows = (await session.execute(_PANEL_GENES_SQL, {"panel_id": panel_id})).mappings().all()
    return {str(row["gene"]): str(row["symbol"] or row["gene"]).strip() for row in rows}


async def panel_gene_symbols(session: AsyncSession, panel_id: str) -> tuple[str, ...] | None:
    """A gene panel's genes by symbol, as its capture targets are named and a signed record
    reads them: an Ensembl gene id's symbol, a symbol itself (``panel_id`` canonical). None for
    no such panel."""
    if await stored_panel(session, panel_id) is None:
        return None
    return tuple(sorted(set((await _panel_symbols(session, panel_id)).values())))


async def load_analysis_gene_panels(
    session: AsyncSession, *, family_uuid: str, analysis: str
) -> list[AnalysisGenePanel]:
    """The panels stored under ``analysis`` (its key, ``''`` for a family that holds none), in the
    order they were set."""
    rows = (
        await session.execute(_ANALYSIS_PANELS_SQL, {"family_uuid": family_uuid, "analysis": analysis})
    ).mappings().all()
    return await _panels_of(session, rows)


async def load_requested_panels(
    session: AsyncSession, *, family_uuid: str, metadata: Mapping[str, Any], analysis: str
) -> list[AnalysisGenePanel]:
    """The panels requested for ``analysis`` of the family with this ``metadata``, as
    ``requested_panels.requested_panel_rows`` reads them."""
    return await _panels_of(session, await requested_panel_rows(session, family_uuid, metadata, [analysis]))


async def _panels_of(session: AsyncSession, rows: Sequence[RowMapping]) -> list[AnalysisGenePanel]:
    """The panels ``rows`` name, as they are now, in the order of the rows."""
    return [
        AnalysisGenePanel(
            identity=identity,
            symbols=await _panel_symbols(session, row["panel_id"]),
            set_by=row["set_by"],
            set_at=row["set_at"],
        )
        for row in rows
        if (identity := await stored_panel(session, row["panel_id"])) is not None
    ]


async def captured_panel_genes(session: AsyncSession, symbols: Iterable[str], captured: Collection[str]) -> list[str]:
    """A panel's genes (``symbols``) by the names the capture targets give them (``captured``, in
    capitals), which may be older than the panel's: a gene without a target by the panel's own."""
    return [
        name
        for names in (await matching_names(session, symbols)).values()
        for name in [held for held in names if held.upper() in captured] or names[:1]
    ]


async def load_analysis_gene_panel(
    session: AsyncSession, *, family_uuid: str, analysis: str
) -> AnalysisGenePanel | None:
    """A monogenic NIPT's diagnostic panel, None when it has none."""
    panels = await load_analysis_gene_panels(session, family_uuid=family_uuid, analysis=analysis)
    return panels[0] if panels else None


async def named_panels(session: AsyncSession, panel_ids: Sequence[str]) -> list[str]:
    """``panel_ids`` in canonical form, each once; one that names no panel answers 404."""
    named: list[str] = []
    for panel_id in panel_ids:
        panel = canonical_uuid(panel_id)
        if panel is None or await stored_panel(session, panel) is None:
            raise HTTPException(status_code=404, detail=_PANEL_NOT_FOUND)
        if panel not in named:
            named.append(panel)
    return named


async def write_analysis_gene_panels(
    session: AsyncSession, *, family_uuid: str, analysis: str, panel_ids: Sequence[str], user: CurrentUser
) -> list[AnalysisGenePanel]:
    """Make ``panel_ids`` (``named_panels``) the analysis's panels and return them; one it had already
    keeps who set it and when. The caller holds the family's audit chain, records the change and
    commits."""
    params = {"family_uuid": family_uuid, "analysis": analysis, "panels": list(panel_ids)}
    await session.execute(_REMOVE_OTHERS_SQL, params)
    await session.execute(_ADD_SQL, {**params, "set_by": audit_actor(user)})
    return await load_analysis_gene_panels(session, family_uuid=family_uuid, analysis=analysis)


async def set_analysis_gene_panel(
    session: AsyncSession,
    *,
    family_uuid: str,
    family_identifier: str,
    analysis: str,
    analysis_label: str,
    panel_id: str | None,
    user: CurrentUser,
) -> AnalysisGenePanel | None:
    """Set (``panel_id``) or clear (None) a monogenic NIPT's diagnostic panel, record the change on
    the family's clinical audit trail in the same transaction, and commit. A panel that does not
    exist answers 404; setting the panel the analysis already has changes and records nothing."""
    wanted = await named_panels(session, [] if panel_id is None else [panel_id])
    # The family's audit-chain lock (record_clinical_event takes it too) before the read, so two
    # changes at once are recorded one after the other, each with the panel it replaced.
    await lock_clinical_audit_chain(session, family_identifier)
    before = await load_analysis_gene_panel(session, family_uuid=family_uuid, analysis=analysis)
    if ([before.panel_id] if before else []) == wanted:
        await session.commit()
        return before
    after = next(
        iter(
            await write_analysis_gene_panels(
                session, family_uuid=family_uuid, analysis=analysis, panel_ids=wanted, user=user
            )
        ),
        None,
    )
    summary = (
        f"{describe_panel(after.identity)} set as the diagnostic panel of the {analysis_label}"
        if after is not None
        else f"Diagnostic panel of the {analysis_label} cleared"
    )
    await record_clinical_event(
        session,
        family_uuid=family_uuid,
        family_identifier=family_identifier,
        variant_id=None,
        actor=audit_actor(user),
        actor_id=getattr(user, "id", None),
        action=DIAGNOSTIC_PANEL_ACTION,
        summary=summary,
        before=before.frozen() if before is not None else None,
        after=after.frozen() if after is not None else None,
        metadata={"analysis": analysis},
    )
    await session.commit()
    return after
