"""The PGT analysis's embryo results at each of the family's indications, read from the stored data.

``family_pgt_analysis`` analyses each of the family's indications (``family_indications``) on its
own, in their order. For each it reads what the embryo calls rest on: its ROI, its inheritance
model and its members' statuses for its disorder (never the members' own, nor another
indication's), the members' roles and sexes, the haplotype blocks over the ROI and 1 Mb on each
side as ``GET /families/{family_id}/haplotypes`` serves them (lineage-tagged, each block marked
one-copy in males or not), and the parents' phase corrections. It names the members each disease
haplotype is read from, or who contradict each other (``contradictions``), and those whose carrier
tests the calls rest on (``carrier_tests_of``), calls each embryo with ``pgt_embryo_calls`` and adds each embryo's phasing QC at the ROI (the informative sites,
Mendelian errors and markers the ROI marker review counts over the same window, the markers left
and right of the ROI apart, REQ-PGT-004), that QC's verdict against the thresholds of
``pgt_embryo_qc`` (a warning beside the call, never a gate), and the QC gates that leave an embryo
uncalled: a side's markers there mix both of a parent's homologs (it may carry both, as in a
trisomy, which its blocks cannot show), those near the ROI name another homolog than its block, or
the side has no marker at all. It adds a digest of the blocks read. The members the disease
haplotype is read from, and under an X-linked recessive model those whose X shows that the mother's
other one, or the father's, is clear, are checked at the ROI too. A child of the couple is held to the
embryos' gates: where one fails, no disease haplotype is resolved, and no embryo is called
(``gated_members``). It and every other relative are read by their own markers besides
(``pgt_relative_markers``): one whose markers do not bear out its block is not used, and the disease
haplotype is resolved only as the others tell it (``unused_relatives``). These checks hold the embryos'
calls: a family
without an embryo has none to hold, and its markers are not read. Each other member is read against
the disease haplotype too (``PgtMemberOut.risk_state``). It then reads each embryo's calls
at the indications together, the worst winning (``combined_call``), and names the haplotype files
each member's blocks were built from. No call reads what stands beside the calls: each embryo's large
gains and losses (``pgt_copy_number``; an embryo unaffected at each indication can have a trisomy),
the PGT pipeline's own reading of the affected parent's haplotypes, where its package held one, and
what the analyst concluded of the embryo (``pgt_conclusion_pg``).

The family page shows these calls (``GET /families/{family_id}/pgt-analysis``), the haplotype tracks
draw the disease haplotypes and the members' states from the same answer, and a sign-out
of a PGT family freezes the same object into the signed record (``signed_record_sections``),
so the record holds the calls the analyst saw, made by one implementation from stored data.
Deterministic: every list is sorted, and nothing reads the clock.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any, Collection, Mapping, Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import (
    FamilyIndicationMemberOut,
    FamilyIndicationOut,
    PgtAnalysisOut,
    PgtDiseaseHaplotypeOut,
    PgtEmbryoOut,
    PgtEmbryoQcOut,
    PgtHaplotypeSourceOut,
    PgtInheritedHaplotypeOut,
    PgtInputsOut,
    PgtMemberOut,
    PgtPhaseCorrectionOut,
    PgtRegionOfInterestOut,
    PgtRulesOut,
    PgtSexDependentCallOut,
    PgtWindowOut,
    PhasedMarkerResponse,
)
from ..schemas.pgt import (
    PgtCombinedCallOut,
    PgtContradictionOut,
    PgtGatedMemberOut,
    PgtIndicationOut,
    PgtPipelineReadingOut,
    PgtReadMemberOut,
    PgtRiskState,
    ServedPgtAnalysisOut,
)
from ..schemas.pgt_conclusion import PgtEmbryoConclusionUpdate
from .access_control import CurrentUser
from .bed_service import get_family_haplotypes_response, haplotype_source_rows
from .clinical_status import is_affected
from .haplotype_block_builder import blocks_outdated
from .haplotype_block_storage import PIPELINE_READING_KEY
from .family_indications import read_family_indications
from .family_metadata_context import FamilyMetadataContext
from .haplotype_pedigree import build_pedigree, member_places
from .haplotype_view_service import haplotype_blocks_state
from .hash_chain import canonical_hash, canonical_json
from .pgt_carrier_tests import whose_tests_count
from .pgt_conclusion_pg import attach_pgt_conclusions, save_pgt_conclusion
from .pgt_conclusion_rules import conclusion_choices
from .pgt_copy_number import embryo_copy_number
from .pgt_disease_haplotype import (
    DiseaseModel,
    infer_disease_haplotypes,
    infer_from_checked,
    normalize_inheritance,
    sides_read,
)
from .pgt_embryo_calls import (
    PHASE_SWITCH_UNCERTAINTY,
    ROI_RECOMBINATION_FLANK,
    ROI_WINDOW_FLANK,
    EmbryoCall,
    assess_member,
    call_embryos,
    is_embryo,
    phase_corrections_near,
)
from .pgt_haplotype_blocks import (
    SIDES,
    Member,
    Origin,
    Region,
    SegmentMap,
    carried_signatures,
    homologs_in_region,
    segment_map,
)
from .pgt_embryo_qc import (
    MIN_DISCORDANCE_MARKERS,
    QC_THRESHOLDS,
    block_discordance,
    embryo_qc_verdict,
    marker_discordance,
    markers_near,
    one_known_parent,
    qc_gates,
)
from .pgt_recessive_haplotype import counts_by_status
from .pgt_relative_markers import changes_near, failing_relatives
from .pgt_rule_members import recorded_status, rule_members
from .phased_marker_service import get_family_phased_markers_response
from .sex_chromosomes import hemizygous_interval
from .stored_values import text_or_none

RULES = PgtRulesOut(
    window_flank=ROI_WINDOW_FLANK,
    recombination_flank=ROI_RECOMBINATION_FLANK,
    phase_switch_uncertainty=PHASE_SWITCH_UNCERTAINTY,
    qc_thresholds=QC_THRESHOLDS,
)

# A block as the calls read it: what the digest of the blocks read covers.
_BLOCK_FIELDS = ("chr", "start", "end", "hap1", "hap2", "ps", "hap1_lineage", "hap2_lineage", "hemizygous_in_males")

def is_pgt_family(context: FamilyMetadataContext) -> bool:
    """A family with an embryo among its members: the family page calls its embryos."""
    return any(is_embryo(row) for row in context.sample_rows)


async def embryo_has_haplotype_blocks(session: AsyncSession, context: FamilyMetadataContext) -> bool:
    """Whether one of the family's embryos has haplotype blocks of its own: what each embryo
    call reads (``family_pgt_analysis``), beside its parents' blocks.

    A monogenic NIPT family's fetus is an embryo member too (the import reads a child of unknown
    sex whose status is unknown or unaffected as one, and the NIPT trio takes it for the fetus),
    but it has no sequencing column, so no blocks: its record holds no PGT section unless this
    holds (``signed_record_sections.build_record_sections``)."""
    embryos = {str(row.get("sample_id")) for row in context.sample_rows if is_embryo(row)}
    return any(str(row["sample"]) in embryos for row in await haplotype_source_rows(session, context))


def _region_of_interest(indication: FamilyIndicationOut) -> PgtRegionOfInterestOut | None:
    """The indication's ROI as the family page has it: set when its query resolved to a locus."""
    roi = indication.roi
    if roi is None:
        return None
    return PgtRegionOfInterestOut(
        query=roi.query, label=roi.label, source=roi.source, chrom=roi.chr, start=roi.start, end=roi.end
    )


def indication_lacks(
    region: PgtRegionOfInterestOut | None, inheritance_model: str | None
) -> tuple[str, ...]:
    """What an indication lacks for its embryos to be called: a region of interest (none set,
    or its query not found on the assembly), and a model the haplotypes trace (none recorded, or
    mitochondrial). No model is assumed. Empty: it lacks nothing."""
    lacks: list[str] = []
    if region is None:
        lacks.append("region_of_interest")
    if normalize_inheritance(inheritance_model) == "unknown":
        lacks.append("inheritance_model")
    return tuple(lacks)


# What an indication says of a member, in place of the member's own statuses.
_INDICATION_STATUS_FIELDS = {"clinical_status", "carrier_status", "carrier_type", "carrier_evidence", "carrier_test"}


def _with_indication_statuses(
    rows: Sequence[Mapping[str, Any]], indication: FamilyIndicationOut
) -> list[dict[str, Any]]:
    """The family's members with their statuses for the indication's disorder in place of their
    own: a member the indication does not list is unknown, and the members' own statuses
    (``family_members``) are never read, nor another indication's."""
    listed = {member.sample_id: member for member in indication.members}
    members: list[dict[str, Any]] = []
    for row in rows:
        sample_id = str(row.get("sample_id"))
        statuses = listed.get(sample_id) or FamilyIndicationMemberOut(sample_id=sample_id)
        members.append({**row, **statuses.model_dump(include=_INDICATION_STATUS_FIELDS)})
    return members


def _with_pedigree(rows: Sequence[Mapping[str, Any]], context: FamilyMetadataContext) -> list[dict[str, Any]]:
    """The members with what the calls read of the pedigree: the person each sample is of, and its
    place among the embryos' relatives (``member_places``)."""
    pedigree = build_pedigree(context.sample_rows, context.relationship_rows)
    places = member_places(pedigree)
    members: list[dict[str, Any]] = []
    for row in rows:
        sample = str(row.get("sample_id"))
        members.append({**row, "person_id": pedigree.person.get(sample, sample), **places[sample]})
    return members


def _member(row: Mapping[str, Any]) -> PgtMemberOut:
    return PgtMemberOut(
        sample=str(row.get("sample_id")),
        person_id=row["person_id"],
        role=text_or_none(row.get("role")),
        parent_side=row["parent_side"],
        parents=row["parents"],
        open_sides=row["open_sides"],
        parents_related=row["parents_related"],
        sex=text_or_none(row.get("sex")),
        affected=is_affected(row.get("clinical_status")),
        clinical_status=text_or_none(row.get("clinical_status")),
        carrier_status=text_or_none(row.get("carrier_status")),
        carrier_type=text_or_none(row.get("carrier_type")),
        carrier_test=row["carrier_test"],
    )


def _tested_samples(people: Collection[str], members: Sequence[PgtMemberOut]) -> list[str]:
    """One sample of each of these people (``whose_tests_count``): the one that holds the test, else the
    first with a carrier status of its own."""
    named: dict[str, str] = {}
    for member in sorted(members, key=lambda one: (one.carrier_test is None, one.sample)):
        if member.person_id in people and member.carrier_status in ("carrier", "not_carrier"):
            named.setdefault(member.person_id, member.sample)
    return sorted(named.values())


def _haplotype_sources(rows: Sequence[Mapping[str, Any]]) -> list[PgtHaplotypeSourceOut]:
    """The files each member's stored haplotype blocks were built from."""
    sources = [
        PgtHaplotypeSourceOut(
            sample=str(row["sample"]),
            source=str(row.get("source") or ""),
            filename=str(row.get("filename") or ""),
            blocks=int(row.get("row_count") or 0),
            loaded_at=(
                row["uploaded_at"].isoformat()
                if isinstance(row.get("uploaded_at"), datetime)
                else text_or_none(row.get("uploaded_at"))
            ),
        )
        for row in rows
    ]
    return sorted(sources, key=lambda source: (source.sample, source.source, source.filename))


def _canonical_samples(samples: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Each member's blocks, in a fixed order: the calls and the digest do not depend on the
    order the store returned them in."""
    return [
        {
            "sample": str(sample.get("sample")),
            "has_blocks": sample["has_blocks"],
            "segments": sorted(
                ({field: segment.get(field) for field in _BLOCK_FIELDS} for segment in sample.get("segments") or []),
                key=lambda block: (int(block["start"]), int(block["end"]), canonical_json(block)),
            ),
        }
        for sample in samples
    ]


def _blocks_digest(samples: Sequence[Mapping[str, Any]]) -> str | None:
    blocks = sorted(
        (
            {"sample": sample["sample"], **segment}
            for sample in samples
            for segment in sample["segments"]
        ),
        key=canonical_json,
    )
    if not blocks:
        return None
    return canonical_hash(blocks)


def _not_assessed(row: Mapping[str, Any]) -> PgtEmbryoOut:
    return PgtEmbryoOut(sample=str(row.get("sample_id")), sex=text_or_none(row.get("sex")))


def _embryo(
    row: Mapping[str, Any],
    call: EmbryoCall,
    qc: PgtEmbryoQcOut | None,
    *,
    truncated: bool,
    father_one_x: bool,
) -> PgtEmbryoOut:
    assessment = call.assessment
    # Markers that mix both of a parent's homologs at the ROI, markers near the ROI off the
    # block the call reads, no marker at all beside that block, or missing/truncated ROI marker QC
    # where none of these can be ruled out: fail closed so no embryo call is emitted without
    # verified marker QC.
    gates = qc_gates(qc, call.sides, call.inherited, RULES.qc_thresholds, father_one_x=father_one_x)
    abstain = any(gates) or qc is None or truncated
    return PgtEmbryoOut(
        sample=call.sample,
        sex=text_or_none(row.get("sex")),
        call="uninformative" if abstain else assessment.state,
        roi_not_covered=assessment.roi_not_covered,
        undecided_sides=list(assessment.undecided_sides),
        sex_dependent=(
            PgtSexDependentCallOut(
                if_male=assessment.sex_dependent.if_male,
                if_female=assessment.sex_dependent.if_female,
            )
            if assessment.sex_dependent is not None and not abstain
            else None
        ),
        one_side=None if abstain else call.one_side,
        inherited=sorted(
            (
                PgtInheritedHaplotypeOut(
                    origin=homolog.signature.origin,
                    homolog=homolog.signature.value,
                    start=homolog.start,
                    end=homolog.end,
                )
                for homolog in call.inherited
            ),
            key=lambda homolog: (homolog.start, homolog.end, homolog.origin, homolog.homolog),
        ),
        recombinations=sorted(call.recombinations),
        qc=qc,
        # Against the thresholds the analysis states in its rules.
        qc_verdict=embryo_qc_verdict(qc, call.sides, RULES.qc_thresholds),
        **gates._asdict(),
    )


def _gated_members(
    rests_on: Collection[tuple[str, Origin]],
    members: Sequence[Mapping[str, Any]],
    qc_by_sample: Mapping[str, PgtEmbryoQcOut],
    segments: SegmentMap,
    region: Region,
    *,
    father_one_x: bool,
) -> list[PgtGatedMemberOut]:
    """The couple's children the disease haplotype rests on, each on a side (``infer_from_checked``), whose markers
    at the ROI there mix both of that parent's homologs, disagree with the child's block or are missing beside it,
    as an embryo's would leave it uncalled: the haplotype read from that block may be the wrong one. Another member
    has no phasing QC and is not judged here: a parent's blocks follow its own phase, and a relative who is no child
    of the couple is judged by ``failing_relatives`` alone."""
    gated: list[PgtGatedMemberOut] = []
    for member in members:
        sample = str(member.get("sample_id"))
        sides = [side for side in SIDES if (sample, side) in rests_on]
        qc = qc_by_sample.get(sample)
        if not sides or qc is None:
            continue
        homologs = homologs_in_region(member, segments, region)
        gates = qc_gates(qc, sides, homologs, RULES.qc_thresholds, father_one_x=father_one_x)
        if any(gates):
            gated.append(PgtGatedMemberOut(sample=sample, qc=qc, **gates._asdict()))
    return gated


def _read_on(
    side: Origin,
    samples: Collection[tuple[str, Origin]],
    members: Sequence[Member],
    segments: SegmentMap,
    region: Region,
    markers: PhasedMarkerResponse | None,
) -> list[PgtReadMemberOut]:
    """Those of ``samples``, each with the sides it is read on (``sides_read``), read on this side: with a homolog
    there, or by their status alone, as a grandparent who is not a carrier, or an affected member who shows no
    homolog on either side: a grandparent under a dominant model, or one who contradicts another."""
    on_side: list[PgtReadMemberOut] = []
    for member in sorted(members, key=lambda one: str(one["sample_id"])):
        if (member["sample_id"], side) not in samples:
            continue
        shown = carried_signatures(member, segments, region)
        homologs = sorted(one.value for one in shown if one.origin == side)
        status = recorded_status(member)
        if homologs or status == "not_carrier" or (status and not shown):
            changes = changes_near(member, side, segments, region, markers)
            on_side.append(
                PgtReadMemberOut(sample=member["sample_id"], status=status, homologs=homologs, recombinations=changes)
            )
    return on_side


def _embryo_qc(markers: PhasedMarkerResponse, region: Region, blocks: SegmentMap) -> dict[str, PgtEmbryoQcOut]:
    """Each child's phasing QC over the window the call reads (the ROI and its flanks), as the
    ROI marker review reads its ``markers``, with those left and right of the ROI apart, the
    discordance of each side's markers, and that of its markers near the ROI (``markers_near``)
    against its ``blocks``."""
    one_parent = one_known_parent(markers, blocks)
    one_x = [range(start, end + 1) for start, end in markers.hemizygous_x_ranges]

    def outside_pars(pos: int) -> bool:
        return any(pos in stretch for stretch in one_x)

    roi_stretches = {outside_pars(region.start), outside_pars(region.end)}

    def near(read: list[tuple[int, int]]) -> list[tuple[int, int]]:
        if not one_parent:
            return markers_near(read, region)
        # On chrX the blocks are read apart in and outside the PARs: only the ROI's own stretch bears its block out.
        own = [one for one in read if outside_pars(one[0]) in roi_stretches]
        return markers_near(own, region, at_least=MIN_DISCORDANCE_MARKERS)

    by_sample: dict[str, PgtEmbryoQcOut] = {}
    for sample in markers.samples:
        if sample.qc is None:
            continue
        ordered = sorted(sample.markers, key=lambda marker: marker.pos)
        paternal = [(marker.pos, marker.hap1) for marker in ordered if marker.hap1 is not None]
        maternal = [(marker.pos, marker.hap2) for marker in ordered if marker.hap2 is not None]
        own_blocks = blocks.get(sample.sample, [])
        paternal_block = block_discordance(near(paternal), own_blocks, "hap1")
        maternal_block = block_discordance(near(maternal), own_blocks, "hap2")
        by_sample[sample.sample] = PgtEmbryoQcOut(
            informative_sites=sample.qc.informative_sites,
            mendel_errors=sample.qc.mendel_errors,
            mendel_rate=sample.qc.mendel_rate,
            paternal_markers=len(paternal),
            maternal_markers=len(maternal),
            paternal_markers_left=sum(pos < region.start for pos, _ in paternal),
            paternal_markers_right=sum(pos > region.end for pos, _ in paternal),
            maternal_markers_left=sum(pos < region.start for pos, _ in maternal),
            maternal_markers_right=sum(pos > region.end for pos, _ in maternal),
            paternal_discordance=marker_discordance([homolog for _, homolog in paternal]),
            maternal_discordance=marker_discordance([homolog for _, homolog in maternal]),
            paternal_block_markers=paternal_block[0],
            paternal_block_discordance=paternal_block[1],
            maternal_block_markers=maternal_block[0],
            maternal_block_discordance=maternal_block[1],
        )
    return by_sample


async def family_pgt_analysis(session: AsyncSession, context: FamilyMetadataContext) -> PgtAnalysisOut:
    """Each of the family's indications analysed at its ROI, in their order, each embryo's calls at
    them read together with the analyst's conclusion of it, and each embryo's large gains and losses."""
    source_rows = await haplotype_source_rows(session, context)
    inputs = PgtInputsOut(
        haplotype_sources=_haplotype_sources(source_rows), blocks_outdated=blocks_outdated(context, source_rows)
    )
    embryo_rows = sorted(
        (row for row in context.sample_rows if is_embryo(row)), key=lambda row: str(row.get("sample_id"))
    )
    # One after the other: they read through the one session.
    indications = [
        await _indication_analysis(session, context, indication, embryo_rows, outdated=inputs.blocks_outdated)
        for indication in await read_family_indications(session, context.family_uuid)
    ]
    reading = context.family_metadata.get(PIPELINE_READING_KEY)
    analysis = PgtAnalysisOut(
        indications=indications,
        combined=_combined_calls(embryo_rows, indications),
        copy_number=await embryo_copy_number(session, context, [str(row.get("sample_id")) for row in embryo_rows]),
        pipeline_reading=PgtPipelineReadingOut.model_validate(reading) if reading else None,
        inputs=inputs,
        rules=RULES,
    )
    await attach_pgt_conclusions(session, context, analysis)
    return analysis


async def served_pgt_analysis(session: AsyncSession, context: FamilyMetadataContext) -> ServedPgtAnalysisOut:
    """``family_pgt_analysis`` with the state of the haplotype blocks it read, for the pages: they show
    it beside tracks they asked for apart, and keep it. And with what may be concluded of each embryo."""
    blocks = await haplotype_blocks_state(context)
    analysis = await family_pgt_analysis(session, context)
    return ServedPgtAnalysisOut(
        **dict(analysis),
        blocks_version=blocks.version,
        relatives_unread=blocks.relatives_unread,
        conclusion_choices=conclusion_choices(analysis),
    )


async def conclude_pgt_embryo(
    session: AsyncSession, context: FamilyMetadataContext, payload: PgtEmbryoConclusionUpdate, user: CurrentUser
) -> ServedPgtAnalysisOut:
    """Save the analyst's conclusion of an embryo, or remove it, and answer the analysis with it."""
    analysis = await served_pgt_analysis(session, context)
    await save_pgt_conclusion(session, context=context, analysis=analysis, payload=payload, user=user)
    await session.commit()
    await attach_pgt_conclusions(session, context, analysis)
    return analysis


async def _indication_analysis(
    session: AsyncSession,
    context: FamilyMetadataContext,
    indication: FamilyIndicationOut,
    embryo_rows: Sequence[Mapping[str, Any]],
    *,
    outdated: bool,
) -> PgtIndicationOut:
    """The disease haplotype at the indication's ROI and each embryo's call against it, from
    its members' statuses for its disorder."""
    rows = _with_pedigree(_with_indication_statuses(context.sample_rows, indication), context)
    members = rule_members(rows, indication.clear_donor)
    roi = _region_of_interest(indication)
    analysis = PgtIndicationOut(
        position=indication.position,
        label=indication.label,
        region_of_interest=roi,
        inheritance_model=indication.inheritance_model,
        clear_donor=indication.clear_donor if len(members) > len(rows) else None,
        causal_variants=indication.causal_variants,
        causal_variants_outside=indication.causal_variants_outside,
        members=sorted((_member(row) for row in rows), key=lambda member: member.sample),
        embryos=[_not_assessed(row) for row in embryo_rows],
    )
    if roi is None or indication_lacks(roi, indication.inheritance_model):
        # No region, or no model the haplotypes trace: no disease haplotype is looked for, and
        # no embryo is called. No model is assumed.
        return analysis
    window = PgtWindowOut(chrom=roi.chrom, start=max(0, roi.start - ROI_WINDOW_FLANK), end=roi.end + ROI_WINDOW_FLANK)
    haplotypes = await get_family_haplotypes_response(
        session, context=context, chr=roi.chrom, start=window.start, end=window.end
    )
    samples = _canonical_samples([sample.model_dump() for sample in haplotypes.samples])
    analysis.window = window
    analysis.blocks_read = sum(len(sample["segments"]) for sample in samples)
    analysis.blocks_digest = _blocks_digest(samples)
    if not samples:
        # No haplotypes to read (no assembly, or no member): no embryo is called.
        return analysis
    if outdated:
        # Built for another pedigree or other sexes: every embryo is uninformative
        # until the phased genotypes are imported again, which the page and the record say.
        analysis.embryos = [
            PgtEmbryoOut(sample=str(row.get("sample_id")), sex=text_or_none(row.get("sex")), call="uninformative")
            for row in embryo_rows
        ]
        return analysis
    region = Region(roi.chrom, roi.start, roi.end)
    blocks = segment_map(samples)
    markers = (
        await get_family_phased_markers_response(context, chr=window.chrom, start=window.start, end=window.end)
        if embryo_rows
        else None
    )
    truncated = bool(markers and markers.truncated)
    qc_by_sample = _embryo_qc(markers, region, blocks) if markers else {}
    failing = failing_relatives(members, markers, blocks, region, context.phase_corrections) if markers else {}
    # ``read``: the samples but for the relatives not used, whose blocks tell nothing from here on.
    model, read, rests_on = infer_from_checked(
        samples=samples,
        members=members,
        inheritance_model=indication.inheritance_model,
        region=region,
        failing=failing,
    )
    # On chrX outside the PARs the father has one X, which no marker tells from another.
    father_one_x = hemizygous_interval(context.assembly_name, region.chr, region.start, region.end) == "X"
    analysis.gated_members = _gated_members(
        rests_on, members, qc_by_sample, blocks, region, father_one_x=father_one_x
    )
    gated = {member.sample for member in analysis.gated_members}
    # A child who fails a gate is named there, and once.
    analysis.unused_relatives = [failing[one] for one in sorted(rests_on.intersection(failing)) if one[0] not in gated]
    if gated:
        # The disease haplotype is read from a block its member's markers bear out no better than an
        # uncalled embryo's: none is resolved, so no embryo is called.
        model = DiseaseModel(model.mode, (), False, contradicting_sides=model.contradicting_sides)
    calls = call_embryos(model=model, members=rows, samples=read, region=region)
    call_by_sample = {call.sample: call for call in calls}
    analysis.disease_haplotype_resolved = model.informative
    if model.informative and embryo_rows:

        def told(read_as: Sequence[Member]) -> DiseaseModel:
            if failing:
                return infer_from_checked(
                    samples=samples,
                    members=read_as,
                    inheritance_model=indication.inheritance_model,
                    region=region,
                    failing=failing,
                )[0]
            # Then the rules alone tell the same, much faster: whom the calls rest on is not worked out here.
            return infer_disease_haplotypes(
                samples=samples, members=read_as, inheritance_model=indication.inheritance_model, region=region
            )

        # In a thread, as it may take seconds in which this process would answer no other request.
        counting = await asyncio.to_thread(whose_tests_count, members, told)
        analysis.carrier_tests_of = _tested_samples(counting, analysis.members)
    # Of a recessive disorder a haplotype is only held against the block of a grandparent whose status does not count.
    telling = {member["sample_id"] for member in members if model.mode != "recessive" or counts_by_status(member)}
    # Whom it was read from in the end, by the blocks that were read: of a relative not used none was, but what is
    # recorded of one may count still, as of a grandparent who was not sequenced.
    used = segment_map(read)
    read_on = {(sample, side) for sample, sides in sides_read(model, members, used, region).items() for side in sides}
    analysis.disease_haplotypes = [
        PgtDiseaseHaplotypeOut(
            origin=signature.origin,
            homolog=signature.value,
            kind=signature.kind,
            read_from=[
                one
                for one in _read_on(signature.origin, read_on, members, used, region, markers)
                if one.sample in telling
            ],
        )
        for signature in model.signatures
    ]
    analysis.contradictions = [
        PgtContradictionOut(side=side, members=_read_on(side, rests_on, members, blocks, region, markers))
        for side in model.contradicting_sides
    ]
    analysis.phase_corrections = sorted(
        (PgtPhaseCorrectionOut(**correction) for correction in phase_corrections_near(context.phase_corrections, region)),
        key=lambda correction: (correction.chr, correction.position, correction.parent),
    )
    analysis.embryos = [
        _embryo(
            row,
            call_by_sample[str(row.get("sample_id"))],
            qc_by_sample.get(str(row.get("sample_id"))),
            truncated=truncated,
            father_one_x=father_one_x,
        )
        for row in embryo_rows
    ]
    analysis.markers_truncated = truncated
    by_sample = {str(row.get("sample_id")): row for row in rows}
    for member in analysis.members:
        row = by_sample[member.sample]
        if not is_embryo(row):
            member.risk_state = assess_member(model=model, samples=read, member=row, region=region).state
    return analysis


# The states an embryo's calls at the indications are read in, the worst first: the first that
# one of them calls it is its combined call (the owner's decision of 2026-12-17).
_WORST_FIRST: tuple[PgtRiskState, ...] = (
    "affected_or_at_risk",
    "uninformative",
    "carrier",
    "unaffected_non_carrier",
)


def combined_call(calls: Mapping[int, PgtRiskState | None]) -> tuple[PgtRiskState | None, list[int]]:
    """An embryo's calls at the indications, by position, read together, and the positions whose
    call it is. An indication that did not call it (no ROI, no haplotypes read) counts as
    uninformative, so it is never unaffected unless every indication called it so; with no
    indication calling it, or none at all, there is no combined call."""
    if all(call is None for call in calls.values()):
        return None, []
    read = {position: call or "uninformative" for position, call in calls.items()}
    state = next(state for state in _WORST_FIRST if state in read.values())
    return state, sorted(position for position, call in read.items() if call == state)


def _combined_calls(
    embryo_rows: Sequence[Mapping[str, Any]], indications: Sequence[PgtIndicationOut]
) -> list[PgtCombinedCallOut]:
    calls = {
        indication.position: {embryo.sample: embryo.call for embryo in indication.embryos}
        for indication in indications
    }
    combined: list[PgtCombinedCallOut] = []
    for row in embryo_rows:
        sample = str(row.get("sample_id"))
        call, positions = combined_call({position: by_sample[sample] for position, by_sample in calls.items()})
        combined.append(
            PgtCombinedCallOut(
                sample=sample, sex=text_or_none(row.get("sex")), call=call, indications=positions, conclusion=None
            )
        )
    return combined
