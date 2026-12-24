"""A family's indications: what it is analysed for (``family_indications``).

Each indication has a label, a region of interest (the query as given and, when it resolves on
the family's assembly, the locus: a gene's or a region's), its inheritance model, of an X-linked
recessive disorder the embryos' donor stated to be without it (``takes_clear_donor``), its causal
variants (``causal_variants``; none: not recorded), and each member's statuses for its disorder with the
test its carrier status rests on and the member's role in its PGT analysis, the affected parent or an
index (``family_indication_members``; a member without a row is unknown).
The embryo calls read the indication and its members' statuses (``pgt_analysis``), never the
members' own (``family_members``); the monogenic NIPT coverage check reads the regions
(``nipt_coverage_service``); the family page shows them and an administrator edits them
(``family_indication_editor``). A family has at most ``MAX_INDICATIONS``.

Only a family's only indication takes the members' own statuses where it states none
(``takes_members_own_statuses``).

The package import, the PED upload and the indication editor replace the family's whole list in
their own transaction through ``family_indication_writer.set_family_indications``, which records
each change on the family's clinical audit trail.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import (
    FamilyIndicationMemberOut,
    FamilyIndicationOut,
    FamilyRegionOfInterestOut,
)
from ..schemas.causal_variants import CarrierTest, CausalVariant
from .causal_variants import variants_outside
from .stored_values import dict_or_empty, text_or_none

# The indications a family may have (the owner's decision of 2026-12-18).
MAX_INDICATIONS = 5

# The key of ``family_indication_members.carrier_evidence`` that holds the test a carrier status rests
# on, beside what an import derived the status from.
CARRIER_TEST_KEY = "test"


def takes_members_own_statuses(count: int) -> bool:
    """Whether an indication of a family that has ``count`` takes the members' own statuses
    (``family_members``, the PED's) where it states none for a member: only the family's only
    indication does (the owner's decision B9). With more than one, a member's own statuses need
    not be those of any one indication's disorder, so none takes them; each reads only what it
    states and what its model derives (the owner's decision of 2026-12-18)."""
    return count == 1


def takes_clear_donor(inheritance_model: str | None) -> bool:
    """Whether an indication may state that the embryos' egg donor is not a carrier, or that their
    sperm donor is unaffected (``clear_donor``, the owner's decision of 2026-12-22). A donor is no
    member, so no other record says it. Only under X-linked recessive inheritance does a parent who
    has no sample settle a side of the calls by status alone (``pgt_disease_haplotype``)."""
    return inheritance_model == "XLR"


@dataclass(frozen=True)
class IndicationMember:
    """A member's statuses for one indication, as a writer gives them."""

    sample_id: str
    clinical_status: str = "unknown"
    carrier_status: str = "unknown"
    carrier_type: str | None = None
    carrier_evidence: Mapping[str, Any] = field(default_factory=dict)
    pgt_role: str | None = None
    carrier_test: CarrierTest | None = None


@dataclass(frozen=True)
class Indication:
    """An indication as a writer gives it. ``roi``: the record ``roi_gene_lookup.resolve_roi``
    gave for ``roi_query``, None while the query does not resolve (or there is none)."""

    label: str
    roi_query: str | None = None
    roi: Mapping[str, Any] | None = None
    inheritance_model: str | None = None
    clear_donor: str | None = None
    causal_variants: tuple[CausalVariant, ...] = ()
    members: tuple[IndicationMember, ...] = ()


_READ_INDICATIONS = text(
    """
    SELECT id::text AS id, position, label, roi_query, roi_label, roi_source,
           roi_assembly_id::text AS roi_assembly_id, roi_chr, roi_start, roi_end, inheritance_model, clear_donor,
           causal_variants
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
        evidence = dict(dict_or_empty(member["carrier_evidence"]))
        test = evidence.pop(CARRIER_TEST_KEY, None)
        members.setdefault(str(member["indication_id"]), []).append(
            FamilyIndicationMemberOut(
                sample_id=str(member["sample_id"]),
                clinical_status=member["clinical_status"],
                carrier_status=member["carrier_status"],
                carrier_type=member["carrier_type"],
                carrier_evidence=evidence,
                carrier_test=CarrierTest.model_validate(test) if test else None,
                pgt_role=member["pgt_role"],
            )
        )
    return [_indication(row, members.get(str(row["id"]), [])) for row in rows]


def _indication(row: RowMapping, members: list[FamilyIndicationMemberOut]) -> FamilyIndicationOut:
    roi = _region(row)
    variants = [CausalVariant.model_validate(variant) for variant in row["causal_variants"]]
    return FamilyIndicationOut(
        position=int(row["position"]),
        label=str(row["label"]),
        roi_query=text_or_none(row["roi_query"]),
        roi=roi,
        inheritance_model=row["inheritance_model"],
        clear_donor=row["clear_donor"],
        causal_variants=variants,
        causal_variants_outside=variants_outside(variants, roi.model_dump() if roi is not None else None),
        members=members,
    )


def indication_label(roi_query: str | None, roi: Mapping[str, Any] | None) -> str:
    """The label an indication gets from its region of interest when nothing names it otherwise:
    its region's name (its gene, or the genes a region lies in, ``roi_gene_lookup``), else the
    query as given."""
    return text_or_none((roi or {}).get("label")) or text_or_none(roi_query) or "Indication"
