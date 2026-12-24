"""The repeat-expansion and Paraphase sections of the signed analysis record.

Every family's record holds both (``signed_record_sections.build_record_sections`` reads them):

* ``repeat_expansions`` — each TRGT call of the family's samples, with its status as CoGA
  classifies it at sign-out and the thresholds and catalogue behind it; beside each allele its
  near-boundary warning, and per locus QA's record of TRGT's counting units there
  (``repeat_count_units``), each as they stood at sign-out (``repeat_expansion_calls``);
* ``paraphase`` — each Paraphase result of the family's samples, with its status as CoGA
  classifies it at sign-out and the catalogue rule behind it (``paraphase_results``).

Each names the loci or regions of its catalogue that gave no answer, as the table its page reads
does (``unanswered_loci``).

A review of a locus or a region freezes its entry as these builders make it
(``finding_review_pg``). The record of one of a family's analyses holds the calls when they are
that analysis's, by the sources they are stored under (``finding_kinds_held``), and no call
otherwise.

Deterministic, as every section is: loci by position, genes by name, each one's calls by sample.
"""

from __future__ import annotations

import json
from typing import Any, Mapping

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import (
    FamilyParaphaseTableOut,
    FamilyRepeatExpansionTableOut,
    ParaphaseSampleResultOut,
    RepeatExpansionRowOut,
)
from ..schemas.signed_record import Number
from ..schemas.signed_record_findings import (
    SnapshotCountUnits,
    SnapshotParaphase,
    SnapshotParaphaseAlleleReading,
    SnapshotParaphaseCatalogue,
    SnapshotParaphaseCopyNumber,
    SnapshotParaphaseGene,
    SnapshotParaphaseSample,
    SnapshotRepeatAllele,
    SnapshotRepeatCall,
    SnapshotRepeatCatalogue,
    SnapshotRepeatExpansions,
    SnapshotRepeatLocus,
    SnapshotRepeatThresholds,
)
from .family_metadata_context import FamilyMetadataContext
from .paraphase_pg import (
    _paraphase_region_for_gene,
    get_family_paraphase_table_response,
    load_paraphase_medical_regions,
)
from .repeat_count_units import COUNT_UNIT_MARGIN
from .repeat_expansion_pg import get_family_repeat_expansion_table_response
from .signout_scope import SignoutScope
from .hash_chain import canonical_hash
from .stored_values import iso_or_text as _iso, strict_int_or_none as _int_or_none, text_or_none as _text


# --- Repeat expansions ------------------------------------------------------------

_REPEAT_CATALOGUE_SQL = text(
    """
    SELECT locus_id,
           gene,
           warning_min,
           pathogenic_min,
           metadata ->> 'benign_min' AS benign_min,
           metadata ->> 'benign_max' AS benign_max,
           metadata ->> 'pathogenic_max' AS pathogenic_max,
           metadata ->> 'premutation_min' AS premutation_min,
           metadata ->> 'source' AS source
    FROM repeat_loci
    ORDER BY locus_id
    """
)


async def repeat_catalogue_identity(session: AsyncSession) -> SnapshotRepeatCatalogue:
    """The TRGT catalogue the calls were classified against, as its content: the number of
    loci, the sources they came from, and a digest of every locus's thresholds. STRchive's
    file states no release, so the digest is what tells one catalogue from another."""
    rows = [dict(row) for row in (await session.execute(_REPEAT_CATALOGUE_SQL)).mappings().all()]
    entries = [
        {
            "locus_id": _text(row.get("locus_id")),
            "gene": _text(row.get("gene")),
            "intermediate_min": _int_or_none(row.get("warning_min")),
            "premutation_min": _int_or_none(row.get("premutation_min")),
            "pathogenic_min": _int_or_none(row.get("pathogenic_min")),
            "benign_min": _int_or_none(row.get("benign_min")),
            "benign_max": _int_or_none(row.get("benign_max")),
            "pathogenic_max": _int_or_none(row.get("pathogenic_max")),
            "source": _text(row.get("source")) or "CoGA built-in",
        }
        for row in rows
    ]
    return SnapshotRepeatCatalogue(
        loci=len(entries),
        sources=sorted({str(entry["source"]) for entry in entries}),
        digest=canonical_hash(entries),
    )


def _count_units(locus: RepeatExpansionRowOut) -> SnapshotCountUnits:
    """QA's record of a locus's counting units as the record freezes it: its count correction,
    the reason, by whom and when. The family table read it in the statement that read the
    calls, so the correction frozen here is the one the calls' counts, statuses and warnings
    were made with. A locus without a record has no correction, and the rest is null."""
    return SnapshotCountUnits(
        count_offset=int(locus.count_offset or 0),
        reason=_text(locus.count_units_reason),
        updated_by=_text(locus.count_units_updated_by),
        updated_at=_iso(locus.count_units_updated_at),
    )


def _repeat_locus(locus: RepeatExpansionRowOut) -> SnapshotRepeatLocus:
    return SnapshotRepeatLocus(
        locus_id=locus.locus_id,
        gene=locus.gene,
        disease=locus.disease,
        inheritance=locus.inheritance,
        chrom=locus.chr,
        start=locus.start,
        end=locus.end,
        motif=locus.motif,
        thresholds=SnapshotRepeatThresholds(
            intermediate_min=locus.warning_min,
            premutation_min=locus.premutation_min,
            pathogenic_min=locus.pathogenic_min,
            benign_min=locus.benign_min,
            benign_max=locus.benign_max,
            pathogenic_max=locus.pathogenic_max,
        ),
        status=locus.status,
        count_units=_count_units(locus),
        calls=[
            SnapshotRepeatCall(
                sample=call.sample,
                genotype=call.genotype,
                status=call.status,
                inheritance_reading=call.inheritance_reading,
                parental_fit=call.parental_fit,
                note=call.note,
                alleles=[
                    SnapshotRepeatAllele(
                        repeat_count=allele.repeat_count,
                        trgt_repeat_count=allele.trgt_repeat_count,
                        bp_length=allele.bp_length,
                        length_range=allele.length_range,
                        support_reads=allele.support_reads,
                        purity=allele.purity,
                        methylation=allele.methylation,
                        interruption_label=allele.interruption_label,
                        status=allele.status,
                        count_unit_warning=allele.count_unit_warning,
                        parents=allele.parents,
                    )
                    for allele in call.alleles
                ],
            )
            for _sample, call in sorted(locus.calls.items())
        ],
    )


async def repeat_expansion_calls(
    session: AsyncSession,
    context: FamilyMetadataContext,
    table: FamilyRepeatExpansionTableOut | None = None,
) -> SnapshotRepeatExpansions:
    """Every TRGT call of the family's samples as the repeat page classifies it now.

    Per allele the count classified (``repeat_count``: TRGT's count with QA's correction for the
    locus, CLIN-57) and TRGT's own count beside it (``trgt_repeat_count``), and its near-boundary
    warning (``count_unit_warning``: the corrected count, the nearest count within the margin on
    each side that reads another status, and the margin; null when there is none). Per call,
    beside its status, what its pathogenic alleles say at the locus's inheritance
    (``inheritance_reading``; null where there is nothing to say), and for a child whether its
    alleles fit the parents' (``parental_fit``, with the parents each allele may be from:
    ``repeat_parental_alleles``). Per locus
    QA's record of TRGT's counting units there (``count_units``: the correction, the reason, by
    whom and when), with the margin in force (``count_unit_margin``). The
    warning changes no status: the allele's own status is the one on its side of the boundary.

    The calls and QA's record come from one statement of the family table, so the record frozen
    beside the calls is the one they were classified and marked with, whatever an administrator
    commits meanwhile. ``table``: the family's repeat table when the caller has read it already.
    """
    if table is None:
        table = await get_family_repeat_expansion_table_response(session, context=context)
    loci = sorted(
        (_repeat_locus(locus) for locus in table.loci),
        key=lambda entry: (entry.chrom, entry.start, entry.locus_id),
    )
    return SnapshotRepeatExpansions(
        catalogue=await repeat_catalogue_identity(session),
        count_unit_margin=COUNT_UNIT_MARGIN,
        loci=loci,
        unanswered=table.unanswered,
    )


# --- Paraphase --------------------------------------------------------------------


def paraphase_catalogue_identity() -> SnapshotParaphaseCatalogue:
    """The catalogue of medically relevant Paraphase regions the statuses were read with: the
    number of regions and a digest of their rules and copy-number norms."""
    regions = load_paraphase_medical_regions()
    return SnapshotParaphaseCatalogue(regions=len(regions), digest=canonical_hash(regions))


def _status_rule(region: Mapping[str, Any] | None) -> Any:
    rule = region.get("status_rule") if region else None
    return json.loads(json.dumps(rule, default=str)) if isinstance(rule, Mapping) else None


def _allele_rule(region: Mapping[str, Any] | None) -> Any:
    rule = region.get("allele_rule") if region else None
    return json.loads(json.dumps(rule, default=str)) if isinstance(rule, Mapping) else None


def _allele_reading(
    region: Mapping[str, Any] | None, result: ParaphaseSampleResultOut
) -> SnapshotParaphaseAlleleReading | None:
    """What a region's allele rule read of a call: its labels and whether phasing succeeded, as
    Paraphase gave them (None for a field it did not give). None where the region has no rule."""
    rule = region.get("allele_rule") if region else None
    if not isinstance(rule, Mapping):
        return None
    fields = {field.key: field.value for field in result.extra_fields}
    phasing_field = rule.get("phasing_field")
    return SnapshotParaphaseAlleleReading(
        alleles=fields.get(str(rule.get("field"))),
        phasing_success=fields.get(str(phasing_field)) if phasing_field else None,
    )


def _expected_copy_number(region: Mapping[str, Any] | None) -> dict[str, list[Number]] | None:
    block = region.get("expected_copy_number") if region else None
    if not isinstance(block, Mapping) or not block:
        return None
    expected: dict[str, list[Number]] = {}
    for key, (low, high) in sorted(block.items()):
        expected[str(key)] = [float(low), float(high)]
    return expected


def _paraphase_sample(region: Mapping[str, Any] | None, result: ParaphaseSampleResultOut) -> SnapshotParaphaseSample:
    return SnapshotParaphaseSample(
        sample=result.sample,
        status=result.clinical_status,
        copy_number_signal=result.copy_number_signal,
        total_cn=result.total_cn,
        gene_cn=result.gene_cn,
        highest_total_cn=result.highest_total_cn,
        sample_sex=result.sample_sex,
        copy_number=[
            SnapshotParaphaseCopyNumber(key=metric.key, label=metric.label, value=metric.value)
            for metric in result.copy_number_metrics
        ],
        fusion_count=result.fusion_count,
        allele_reading=_allele_reading(region, result),
        loaded_at=_iso(result.uploaded_at),
    )


async def paraphase_results(
    session: AsyncSession,
    context: FamilyMetadataContext,
    table: FamilyParaphaseTableOut | None = None,
) -> SnapshotParaphase:
    """Every Paraphase result of the family's samples as the Paraphase page reads it now.
    ``table``: the family's Paraphase table when the caller has read it already."""
    if table is None:
        table = await get_family_paraphase_table_response(session, context=context)
    genes: list[SnapshotParaphaseGene] = []
    for gene in table.genes:
        region = _paraphase_region_for_gene(gene.gene_symbol)
        genes.append(
            SnapshotParaphaseGene(
                gene=gene.gene_symbol,
                region_id=region.get("region_id") if region else None,
                region=region.get("display_name") if region else None,
                medically_relevant=gene.is_medically_relevant,
                status_rule=_status_rule(region),
                allele_rule=_allele_rule(region),
                expected_copy_number=_expected_copy_number(region),
                samples=[_paraphase_sample(region, result) for _sample, result in sorted(gene.samples.items())],
            )
        )
    genes.sort(key=lambda entry: entry.gene.lower())
    return SnapshotParaphase(
        catalogue=paraphase_catalogue_identity(), genes=genes, unanswered=table.unanswered
    )


# --- Which kinds of finding a record holds the calls of ---------------------------


# The kinds of finding a record holds a section of whole (``SOURCE_KINDS``): the repeat calls
# and the Paraphase results.
REPEAT_FINDINGS = "repeats"
PARAPHASE_FINDINGS = "paraphase"
FINDING_KINDS = frozenset({REPEAT_FINDINGS, PARAPHASE_FINDINGS})
# The one storage source of every Paraphase result (``family_package_records``): the results
# table keeps none of its own.
PARAPHASE_SOURCE = "paraphase"
# The sources the family's repeat calls are stored under (``repeat_expansions.source``).
_REPEAT_SOURCES = text(
    "SELECT DISTINCT source FROM repeat_expansions WHERE family_id = CAST(:family_uuid AS uuid)"
)


async def finding_kinds_held(
    session: AsyncSession, context: FamilyMetadataContext, scope: SignoutScope
) -> frozenset[str]:
    """The kinds of finding (``FINDING_KINDS``) whose calls are the analysis's a sign-out is of
    (``scope``): those whose stored calls' sources it holds (``SignoutScope.holds``), each kind
    whole. Every kind, for a sign-out of the whole family, and for a family holding none of a
    kind's calls (a source that cannot be told is every analysis's)."""
    if scope.whole:
        return FINDING_KINDS
    repeat_sources = (
        await session.execute(_REPEAT_SOURCES, {"family_uuid": context.family_uuid})
    ).scalars().all()
    held: set[str] = set()
    if scope.holds(REPEAT_FINDINGS, repeat_sources):
        held.add(REPEAT_FINDINGS)
    if scope.holds(PARAPHASE_FINDINGS, [PARAPHASE_SOURCE]):
        held.add(PARAPHASE_FINDINGS)
    return frozenset(held)
