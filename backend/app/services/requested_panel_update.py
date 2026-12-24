"""Change the gene panels requested for one of a family's analyses (REQ-DIAG-018).

Whoever may change the family sets them, on every family page. The change names the panels it was made
from and is refused when the analysis has others by then; it is an event on the family's clinical
audit trail, with the panels before and after.
"""

from __future__ import annotations

from collections.abc import Sequence

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import FamilyOut
from ..schemas.families import RequestedPanelsUpdate
from .access_control import CurrentUser
from .analysis_gene_panel import (
    AnalysisGenePanel,
    load_requested_panels,
    named_panels,
    write_analysis_gene_panels,
)
from .analysis_scope import NO_ANALYSIS
from .clinical_audit_service import audit_actor, lock_clinical_audit_chain, record_clinical_event
from .family_analysis_types import family_analyses
from .family_metadata_context import FamilyMetadataContext, build_family_metadata_context
from .family_package_records import analysis_label
from .metadata_service import get_family_record
from .pgt_analysis import is_pgt_family
from .requested_panels import settle_requested_panels, takes_requested_panels
from .sample_integrity_service import _qc_plan
from .signed_record_unreported import is_carrier_screen

REQUESTED_PANELS_ACTION = "requested_panels_set"
PANELS_CHANGED = "The requested panels were changed since you opened the family. Reload the page and try again."
NOT_TAKEN = "Gene panels are requested for a rare-disease analysis or a carrier screen."
ONE_FOR_A_SCREEN = "A carrier screen is read on one gene panel: remove the one it has first."


def _names(panels: Sequence[AnalysisGenePanel]) -> str:
    return ", ".join(f"{panel.identity['name']} version {panel.identity['version']}" for panel in panels) or "none"


def _check_analysis(context: FamilyMetadataContext, analysis: str | None, panel_count: int) -> None:
    """Refuse (422) an analysis the family does not hold, one no panel is requested for, and a second
    panel for a carrier screen, which is read on one."""
    held = family_analyses(context.family_metadata)
    if (analysis not in held) if analysis else held:
        raise HTTPException(status_code=422, detail="Name one of the analyses the family holds.")
    if not takes_requested_panels(analysis) or (not analysis and is_pgt_family(context)):
        raise HTTPException(status_code=422, detail=NOT_TAKEN)
    if panel_count > 1 and is_carrier_screen(analysis, _qc_plan(context, ()).profile.application):
        raise HTTPException(status_code=422, detail=ONE_FOR_A_SCREEN)


async def update_requested_panels_for_user(
    session: AsyncSession, *, family_id: str, update: RequestedPanelsUpdate, user: CurrentUser
) -> FamilyOut:
    """Save the panels requested for one of the family's analyses, which the save names (none: the
    family holds no analysis). Refused when the panels it was made from are no longer the analysis's
    (409); the same panels change and record nothing."""
    context = await build_family_metadata_context(session, family_identifier=family_id, user=user)
    wanted = await named_panels(session, update.panel_ids)
    _check_analysis(context, update.analysis, len(wanted))
    analysis = update.analysis or NO_ANALYSIS
    await lock_clinical_audit_chain(session, context.family_id)
    before = await load_requested_panels(
        session, family_uuid=context.family_uuid, metadata=context.family_metadata, analysis=analysis
    )
    held = {panel.panel_id for panel in before}
    if held != {str(panel_id).lower() for panel_id in update.replaces}:
        raise HTTPException(status_code=409, detail=PANELS_CHANGED)
    if held != set(wanted):
        await settle_requested_panels(session, context.family_uuid, context.family_metadata)
        after = await write_analysis_gene_panels(
            session, family_uuid=context.family_uuid, analysis=analysis, panel_ids=wanted, user=user
        )
        label = analysis_label(analysis)
        await record_clinical_event(
            session,
            family_uuid=context.family_uuid,
            family_identifier=context.family_id,
            variant_id=None,
            actor=audit_actor(user),
            actor_id=user.id,
            action=REQUESTED_PANELS_ACTION,
            summary=f"Requested gene panels{f' of the {label}' if label else ''} {_names(before)} → {_names(after)}",
            before={"panels": [panel.frozen() for panel in before]},
            after={"panels": [panel.frozen() for panel in after]},
            metadata={"analysis": analysis},
        )
    await session.commit()
    return await get_family_record(session, family_id, user)
