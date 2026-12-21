"""A family's indications: what it is analysed for (``family_indications``).

Each indication has a label, a region of interest (the query as given and, when it resolves on
the family's assembly, the locus: a gene's or a region's), its inheritance model,
and each member's statuses for its disorder with the member's role in its PGT analysis, the
affected parent or an index (``family_indication_members``; a member without a row is unknown).
The embryo calls read the indication and its members' statuses (``pgt_analysis``), never the
members' own (``family_members``); the monogenic NIPT coverage check reads the regions
(``nipt_coverage_service``); the family page shows them and an administrator edits them
(``family_indication_editor``). A family has at most ``MAX_INDICATIONS``.

Only a family's only indication takes the members' own statuses where it states none
(``takes_members_own_statuses``).

A writer replaces the family's whole list in its own transaction (``write_family_indications``):
the package import, the PED upload and the indication editor.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import (
    FamilyIndicationMemberOut,
    FamilyIndicationOut,
    FamilyRegionOfInterestOut,
)
from .hash_chain import canonical_json
from .stored_values import dict_or_empty, text_or_none

# The indications a family may have (the owner's decision of 2026-12-18).
MAX_INDICATIONS = 5


def takes_members_own_statuses(count: int) -> bool:
    """Whether an indication of a family that has ``count`` takes the members' own statuses
    (``family_members``, the PED's) where it states none for a member: only the family's only
    indication does (the owner's decision B9). With more than one, a member's own statuses need
    not be those of any one indication's disorder, so none takes them; each reads only what it
    states and what its model derives (the owner's decision of 2026-12-18)."""
    return count == 1


@dataclass(frozen=True)
class IndicationMember:
    """A member's statuses for one indication, as a writer gives them."""

    sample_id: str
    clinical_status: str = "unknown"
    carrier_status: str = "unknown"
    carrier_type: str | None = None
    carrier_evidence: Mapping[str, Any] = field(default_factory=dict)
    pgt_role: str | None = None


@dataclass(frozen=True)
class Indication:
    """An indication as a writer gives it. ``roi``: the record ``roi_gene_lookup.resolve_roi``
    gave for ``roi_query``, None while the query does not resolve (or there is none)."""

    label: str
    roi_query: str | None = None
    roi: Mapping[str, Any] | None = None
    inheritance_model: str | None = None
    members: tuple[IndicationMember, ...] = ()


_READ_INDICATIONS = text(
    """
    SELECT id::text AS id, position, label, roi_query, roi_label, roi_source,
           roi_assembly_id::text AS roi_assembly_id, roi_chr, roi_start, roi_end, inheritance_model
    FROM family_indications
    WHERE family_id = CAST(:family_uuid AS uuid)
    ORDER BY position
    """
)

# The members an indication lists are the family's active ones: a member the family no longer
# holds (``family_members.active`` false) is not listed, so the indication editor, which saves
# the list it read, never names it, and its next save drops its row.
_READ_MEMBERS = text(
    """
    SELECT m.indication_id::text AS indication_id, s.sample_id, m.clinical_status, m.carrier_status,
           m.carrier_type, m.carrier_evidence, m.pgt_role
    FROM family_indication_members m
    JOIN family_members fm ON fm.family_id = m.family_id AND fm.sample_id = m.sample_id AND fm.active
    JOIN samples s ON s.id = m.sample_id
    WHERE m.family_id = CAST(:family_uuid AS uuid)
    ORDER BY s.sample_id
    """
)


def _region(row: RowMapping) -> FamilyRegionOfInterestOut | None:
    if not row.get("roi_query") or row.get("roi_chr") is None or row.get("roi_start") is None or row.get("roi_end") is None:
        return None
    return FamilyRegionOfInterestOut(
        query=str(row["roi_query"]),
        label=text_or_none(row.get("roi_label")) or str(row["roi_query"]),
        source=row["roi_source"],
        assembly_id=row.get("roi_assembly_id"),
        chr=str(row["roi_chr"]),
        start=int(row["roi_start"]),
        end=int(row["roi_end"]),
    )


async def read_family_indications(session: AsyncSession, family_uuid: str) -> list[FamilyIndicationOut]:
    """The family's indications, in order, each with the members it lists."""
    params = {"family_uuid": family_uuid}
    rows = (await session.execute(_READ_INDICATIONS, params)).mappings().all()
    if not rows:
        return []
    members: dict[str, list[FamilyIndicationMemberOut]] = {}
    for member in (await session.execute(_READ_MEMBERS, params)).mappings().all():
        members.setdefault(str(member["indication_id"]), []).append(
            FamilyIndicationMemberOut(
                sample_id=str(member["sample_id"]),
                clinical_status=member["clinical_status"],
                carrier_status=member["carrier_status"],
                carrier_type=member["carrier_type"],
                carrier_evidence=dict_or_empty(member["carrier_evidence"]),
                pgt_role=member["pgt_role"],
            )
        )
    return [
        FamilyIndicationOut(
            position=int(row["position"]),
            label=str(row["label"]),
            roi_query=text_or_none(row["roi_query"]),
            roi=_region(row),
            inheritance_model=row["inheritance_model"],
            members=members.get(str(row["id"]), []),
        )
        for row in rows
    ]


_DELETE_INDICATIONS = text("DELETE FROM family_indications WHERE family_id = CAST(:family_uuid AS uuid)")

_INSERT_INDICATION = text(
    """
    INSERT INTO family_indications (
        family_id, position, label, roi_query, roi_label, roi_source, roi_assembly_id,
        roi_chr, roi_start, roi_end, inheritance_model
    )
    VALUES (
        CAST(:family_uuid AS uuid), :position, :label, :roi_query, :roi_label, :roi_source,
        CAST(:roi_assembly_id AS uuid), :roi_chr, :roi_start, :roi_end, :inheritance_model
    )
    RETURNING id::text
    """
)

# A member the family does not hold inserts nothing: a writer gives the family's own members.
_INSERT_MEMBER = text(
    """
    INSERT INTO family_indication_members (
        indication_id, family_id, sample_id, clinical_status, carrier_status, carrier_type,
        carrier_evidence, pgt_role
    )
    SELECT CAST(:indication_id AS uuid), fm.family_id, fm.sample_id, :clinical_status, :carrier_status,
           :carrier_type, CAST(:carrier_evidence AS jsonb), :pgt_role
    FROM family_members fm
    JOIN samples s ON s.id = fm.sample_id
    WHERE fm.family_id = CAST(:family_uuid AS uuid) AND s.sample_id = :sample_id
    """
)


async def write_family_indications(session: AsyncSession, family_uuid: str, indications: Sequence[Indication]) -> None:
    """Replace the family's indications with ``indications``, in that order (positions 1, 2, …),
    in the caller's transaction."""
    if len(indications) > MAX_INDICATIONS:
        raise ValueError(f"a family has at most {MAX_INDICATIONS} indication(s)")
    await session.execute(_DELETE_INDICATIONS, {"family_uuid": family_uuid})
    for position, indication in enumerate(indications, start=1):
        roi = indication.roi or {}
        indication_id = (
            await session.execute(
                _INSERT_INDICATION,
                {
                    "family_uuid": family_uuid,
                    "position": position,
                    "label": indication.label,
                    "roi_query": indication.roi_query,
                    "roi_label": roi.get("label"),
                    "roi_source": roi.get("source"),
                    "roi_assembly_id": roi.get("assembly_id"),
                    "roi_chr": roi.get("chr"),
                    "roi_start": roi.get("start"),
                    "roi_end": roi.get("end"),
                    "inheritance_model": indication.inheritance_model,
                },
            )
        ).scalar_one()
        if indication.members:
            await session.execute(
                _INSERT_MEMBER,
                [
                    {
                        "indication_id": indication_id,
                        "family_uuid": family_uuid,
                        "sample_id": member.sample_id,
                        "clinical_status": member.clinical_status,
                        "carrier_status": member.carrier_status,
                        "carrier_type": member.carrier_type,
                        "carrier_evidence": canonical_json(dict(member.carrier_evidence)),
                        "pgt_role": member.pgt_role,
                    }
                    for member in indication.members
                ],
            )


def indication_label(roi_query: str | None, roi: Mapping[str, Any] | None) -> str:
    """The label an indication gets from its region of interest when nothing names it otherwise:
    its region's name (its gene, or the genes a region lies in, ``roi_gene_lookup``), else the
    query as given."""
    return text_or_none((roi or {}).get("label")) or text_or_none(roi_query) or "Indication"
