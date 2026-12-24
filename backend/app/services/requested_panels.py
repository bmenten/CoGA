"""The gene panels requested for a family's analyses (REQ-DIAG-018): what an analysis is asked to be
read on, in the order the panels were set.

A request is often there before the data. A panel requested while the family held no analysis, or for one
whose import was undone since, is each analysis's the family holds, as a review made then is
(``analysis_scope.review_belongs``); the next change of the family's requested panels stores it with each
(``settle_requested_panels``).

The variant pages open on the first and offer each; the live report and the signed record say which
of the marked searches read them (``signed_record_requested_panels``). ``analysis_gene_panel`` holds
the rows' writer and what a record freezes of a panel, ``requested_panel_update`` the change.

One rule decides what a carrier screen reads (``carrier_screen_panel``): the panel requested for it,
else ``CARRIER_PANEL``. The *Expanded carrier screening* preset, its gene cards, the *Carrier couple*
page and the signed record's section all read that one.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas.families import RequestedPanelOut
from ..schemas.signed_record_base import PanelVersionOut
from .analysis_scope import NO_ANALYSIS
from .family_analysis_types import (
    CARRIER_SCREENING_ANALYSIS_TYPE,
    PREGNANCY_ANALYSIS_TYPES,
    analysis_type_of,
    family_analyses,
)

# The panel of a carrier screen none was requested for, by its name.
CARRIER_PANEL = "BeGECS v3"

# The analysis types no panel is requested for: a PGT is read at its indications, and a NIPT's own page
# sets what it is read on.
_WITHOUT_REQUESTED_PANELS = ("pgt", *PREGNANCY_ANALYSIS_TYPES)

# The family's rows a panel is not requested by: a monogenic NIPT's diagnostic panel.
_OF_A_REQUEST = "split_part(a.analysis, ':', 1) <> ALL(CAST(:without AS text[]))"
# The panels requested for each of ``:analyses``: those stored under it, and those stored under none of
# ``:held``, each panel once, as it was set first.
_REQUESTED = f"""
    SELECT DISTINCT ON (asked.analysis, a.panel_id) asked.analysis, a.panel_id, a.set_by, a.set_at
    FROM family_analysis_gene_panels a
    JOIN unnest(CAST(:analyses AS text[])) AS asked(analysis)
      ON a.analysis = asked.analysis OR a.analysis <> ALL(CAST(:held AS text[]))
    WHERE a.family_id = CAST(:family_uuid AS uuid) AND {_OF_A_REQUEST}
    ORDER BY asked.analysis, a.panel_id, a.set_at
"""

_REQUESTED_SQL = text(
    f"""
    SELECT r.analysis, gp.id::text AS panel_id, gp.name, gp.version, r.set_by, r.set_at,
           (SELECT count(*) FROM gene_panel_genes g WHERE g.panel_id = gp.id) AS gene_count
    FROM ({_REQUESTED}) r
    JOIN gene_panels gp ON gp.id = r.panel_id
    ORDER BY r.analysis, r.set_at, gp.name
    """
)

_STORE_WITH_EACH_SQL = text(
    f"""
    INSERT INTO family_analysis_gene_panels (family_id, analysis, panel_id, set_by, set_at)
    SELECT CAST(:family_uuid AS uuid), r.analysis, r.panel_id, r.set_by, r.set_at
    FROM ({_REQUESTED}) r
    ON CONFLICT (family_id, analysis, panel_id) DO NOTHING
    """
)

_REMOVE_SHARED_SQL = text(
    f"""
    DELETE FROM family_analysis_gene_panels a
    WHERE a.family_id = CAST(:family_uuid AS uuid) AND a.analysis <> ALL(CAST(:held AS text[])) AND {_OF_A_REQUEST}
    """
)

_PANEL_BY_NAME_SQL = text(
    """
    SELECT gp.id::text AS panel_id, gp.name, gp.version,
           (SELECT count(*) FROM gene_panel_genes g WHERE g.panel_id = gp.id) AS gene_count
    FROM gene_panels gp
    WHERE gp.name = :name
    """
)


def takes_requested_panels(analysis: str | None) -> bool:
    """Whether gene panels may be requested for ``analysis`` (its key; None: a family that holds
    none)."""
    return analysis_type_of(analysis) not in _WITHOUT_REQUESTED_PANELS


def _analyses(metadata: Mapping[str, Any]) -> list[str]:
    """The keys the family's panels are stored under: its analyses', or ``NO_ANALYSIS`` for none."""
    return sorted(family_analyses(metadata)) or [NO_ANALYSIS]


def _asked(family_uuid: str, metadata: Mapping[str, Any], analyses: Sequence[str]) -> dict[str, Any]:
    """What ``_REQUESTED`` reads for ``analyses`` of the family with this ``metadata``."""
    return {
        "family_uuid": family_uuid,
        "analyses": [key for key in analyses if takes_requested_panels(key)],
        "held": _analyses(metadata),
        "without": list(_WITHOUT_REQUESTED_PANELS),
    }


async def requested_panel_rows(
    session: AsyncSession, family_uuid: str, metadata: Mapping[str, Any], analyses: Sequence[str]
) -> Sequence[RowMapping]:
    """The panels requested for each of ``analyses`` (keys; ``NO_ANALYSIS`` for a family that holds none),
    in the order they were set, with who set them and when; none for a NIPT or a PGT."""
    return (await session.execute(_REQUESTED_SQL, _asked(family_uuid, metadata, analyses))).mappings().all()


async def family_requested_panels(
    session: AsyncSession, family_uuid: str, metadata: Mapping[str, Any]
) -> list[RequestedPanelOut]:
    """The panels requested for each of the analyses the family's ``metadata`` names."""
    return [
        RequestedPanelOut(
            analysis=row["analysis"] or None,
            panel_id=row["panel_id"],
            name=row["name"],
            version=row["version"],
            gene_count=row["gene_count"],
        )
        for row in await requested_panel_rows(session, family_uuid, metadata, _analyses(metadata))
    ]


async def settle_requested_panels(session: AsyncSession, family_uuid: str, metadata: Mapping[str, Any]) -> None:
    """Store each panel requested for every analysis of the family (one stored under none it holds) with
    each of them, by whom and when it was set: a change of one analysis's panels then leaves the others'
    as they were. The caller holds the family's audit chain and commits."""
    params = _asked(family_uuid, metadata, _analyses(metadata))
    await session.execute(_STORE_WITH_EACH_SQL, params)
    await session.execute(_REMOVE_SHARED_SQL, params)


async def carrier_screen_panel(
    session: AsyncSession, requested: Sequence[RequestedPanelOut], metadata: Mapping[str, Any]
) -> PanelVersionOut | None:
    """The panel the family's carrier screen reads: the first of those ``requested`` for it
    (``family_requested_panels``), else ``CARRIER_PANEL``; None when that one is not in CoGA. The
    screen of a family whose ``metadata`` holds no analysis is that family's own."""
    screen = CARRIER_SCREENING_ANALYSIS_TYPE if family_analyses(metadata) else None
    for panel in requested:
        if panel.analysis == screen:
            return PanelVersionOut.model_validate(panel.model_dump(exclude={"analysis"}))
    row = (await session.execute(_PANEL_BY_NAME_SQL, {"name": CARRIER_PANEL})).mappings().first()
    return None if row is None else PanelVersionOut.model_validate(dict(row))
