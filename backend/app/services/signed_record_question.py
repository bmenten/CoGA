"""What the analysis was asked, as the signed record holds it: the phenotype and the indications.

The terms of each member the analysis read, as the family's phenotype page holds them: the
ranking by phenotype, PP4 and PS2 read them. And what the family is analysed for: each
indication's region of interest, inheritance model and causal variants, with the statuses for its
disorder of the members the analysis read, which the embryo calls read, and the test each carrier status
rests on.

A term's onset, evidence and note are the analyst's free text: they stay in CoGA, and the record
holds none of them (``docs/regulatory/TF-14``).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import FamilyIndicationOut
from ..schemas.signed_record import (
    SnapshotClinicalQuestion,
    SnapshotIndication,
    SnapshotIndicationMember,
    SnapshotIndicationRegion,
    SnapshotMemberPhenotype,
    SnapshotPhenotypeTerm,
)
from .family_indications import read_family_indications
from .family_metadata_context import FamilyMetadataContext
from .hpo_phenotype_audit import list_family_hpo_annotations

# The order a member's terms are listed in: what it has, what it has not, what is not known.
_STATUS_ORDER = {"present": 0, "absent": 1, "unknown": 2}


def _phenotype(sample_id: str, annotations: list[dict[str, Any]]) -> SnapshotMemberPhenotype:
    terms = sorted(annotations, key=lambda term: (_STATUS_ORDER[term["status"]], term["label"], term["hpo_id"]))
    return SnapshotMemberPhenotype(
        sample_id=sample_id,
        terms=[
            SnapshotPhenotypeTerm(hpo_id=term["hpo_id"], label=term["label"], status=term["status"])
            for term in terms
        ],
    )


def _indication(indication: FamilyIndicationOut, read_order: Mapping[str, int]) -> SnapshotIndication:
    roi = indication.roi
    return SnapshotIndication(
        label=indication.label,
        roi_query=indication.roi_query,
        roi=SnapshotIndicationRegion(label=roi.label, chrom=roi.chr, start=roi.start, end=roi.end) if roi else None,
        inheritance_model=indication.inheritance_model,
        clear_donor=indication.clear_donor,
        causal_variants=indication.causal_variants,
        members=[
            SnapshotIndicationMember(
                sample_id=member.sample_id,
                clinical_status=member.clinical_status,
                carrier_status=member.carrier_status,
                carrier_type=member.carrier_type,
                carrier_test=member.carrier_test,
                pgt_role=member.pgt_role,
            )
            for member in sorted(
                (member for member in indication.members if member.sample_id in read_order),
                key=lambda member: read_order[member.sample_id],
            )
        ],
    )


async def clinical_question(session: AsyncSession, context: FamilyMetadataContext) -> SnapshotClinicalQuestion:
    """The HPO terms of each member the analysis read that has any, in the family's order of
    samples, and the family's indications in their order."""
    people = {sample for person in context.people.people for sample in person}
    read = [row["sample_id"] for row in context.sample_rows if row["sample_id"] in people]
    annotations: dict[str, list[dict[str, Any]]] = {}
    for annotation in await list_family_hpo_annotations(session, family_uuid=context.family_uuid):
        annotations.setdefault(annotation["sample_id"], []).append(annotation)
    read_order = {sample: position for position, sample in enumerate(read)}
    return SnapshotClinicalQuestion(
        phenotypes=[_phenotype(sample, annotations[sample]) for sample in read if sample in annotations],
        indications=[
            _indication(indication, read_order)
            for indication in await read_family_indications(session, context.family_uuid)
        ],
    )
