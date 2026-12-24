"""The evidence a structural-variant / CNV classification rests on (clinical traceability,
the SV/CNV counterpart of the small-variant evidence snapshot).

Saving a CNV (ClinGen 2019) scoring freezes what it was made on into
``structural_variant_reviews.cnv_evidence_snapshot``; the classification-drift check and
the sign-out drift gate compare that snapshot with the SV as the family's data holds it
now (see docs/clinical-traceability.md).

Several callers can call one event under one SV id, and share its review: an uploaded
SV's id names no caller, and a package's NeedlR SV has the same form. Each
caller's call is a row of its own, with its own genes and annotation (the storage key
names the caller), and the SV page lists them apart. A scoring freezes the row of the
caller it was made on, which the save names (``StructuralVariantReviewUpdate.source``),
and the drift check reads that caller's row again, the one the snapshot's ``source``
names.

What is frozen is what the CNV classification actually reads. The criteria engine
(``frontend/src/lib/cnvAcmg``, scored again by ``cnv_acmg_points``) suggests from the SV's type
(loss or gain), how many protein-coding genes it hits an exon of by the assembly's transcripts
(sections 1 and 3), what ClinGen's dosage curation says of the regions and genes it covers or cuts
and the pLI of its genes (section 2, ``cnv_dosage``) and its inheritance, read from the parents'
calls (section 5, ``structural_variant_inheritance``), beside what each parent's own call or depth
shows, which the analyst weighs in section 5. Each is what the SV page serves, by the same function,
and None where it could not be read. The engine reads no population CNVs (DGV, gnomAD-SV); the
analyst scores those criteria by hand. So the snapshot holds:

* ``evidence`` — those inputs, the event they describe (its source, locus and extent), the genes
  its caller names, and a hash of the SV's whole annotation record, which changes whenever any
  annotation of the SV changes, as the annotation-set hash does for a small variant. The releases of
  the clinical CNV knowledgebase and of ClinGen's dosage file stand beside what was read of them;
* ``evidence_hash`` — the drift key: SHA-256 over the facts of ``evidence`` that decide what is
  suggested (``_compared``). A gene count that moves within its tier of section 3, the share of a
  region covered that stays on its side of the limit and a newer release that says the same are
  frozen, and are no drift;
* ``versions`` — the annotation and reference versions they come from: those the
  annotation manifest of the analysis whose call it is records for its structural-variant
  callset (or for the pipeline run that produced it), and the reference assembly and gene
  loci CoGA loaded (the gene loci count the genes, and give a directly uploaded SV its gene
  names). Recorded for the audit, not compared: evidence that is unchanged under a new release
  has not drifted;
* ``captured_at``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Sequence

from clickhouse_connect.driver.exceptions import ClickHouseError
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.clickhouse import execute_clickhouse
from ..schemas import CnvDosageOut
from ..schemas.common import CopyChange
from ..schemas.signed_record import SnapshotStructuralEvidence
from .annotation_manifest_service import call_annotation_manifest
from .structural_variant_record_matching import _structural_record, _structural_record_columns
from .structural_variant_sql_filters import _structural_row_details, _structural_variant_where_clauses
from .clickhouse_variant_ids import _structural_table_name
from .clickhouse_variant_records import StructuralVariantRecord
from .cnv_acmg_points import gene_count_tier
from .cnv_dosage import compared_dosage, read_cnv_dosage
from .compound_het_phase import FamilyPedigree
from .family_metadata_context import FamilyMetadataContext
from .family_variant_filters import StructuralVariantQueryFilters
from .hash_chain import canonical_hash, same_canonical_json as _same
from .small_variant_inheritance_pairs import _family_pedigree
from .sv_copy_change import COPY_LOSS, COPY_NUMBER_SV_TYPE, sv_kind
from .sv_gene_location import exon_hit_gene_count, fetch_sv_gene_locations
from .structural_variant_inheritance import structural_inheritance_text, structural_parents
from .sv_parent_evidence import with_parent_calls, with_parent_depths

# The compared facts (``_compared``) grouped under the name a drift reports when they change, in
# the order a reviewer reads them.
_CHANGE_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("source", ("source",)),
    ("sv_type", ("sv_type",)),
    ("locus", ("chrom", "start", "end", "sv_len", "remote_chrom", "remote_start")),
    ("gene_symbols", ("gene_symbols",)),
    ("copy_change", ("copy_change",)),
    ("dosage_regions", ("dosage_regions",)),
    ("dosage_genes", ("dosage_genes",)),
    ("constrained_genes", ("constrained_genes",)),
    ("benign_regions", ("benign_regions",)),
    ("gene_count_tier", ("gene_count_tier",)),
    ("inheritance", ("inheritance",)),
    ("parents", ("parents",)),
    ("annotations", ("annotation_hash",)),
)

# The manifest's reference modules that shape an SV's evidence: the assembly its coordinates are on,
# and the gene loci its genes are counted on.
_REFERENCE_MODULES = ("assembly", "gene_loci")
# The manifest modalities an SV callset's versions are recorded under, the SV VCF's own
# first (``by_modality``).
_STRUCTURAL_MODALITIES = ("sv", "pipeline")


def _section_3_tier(record: StructuralVariantRecord, change: CopyChange | None, count: int | None) -> str | None:
    """The row of section 3 the dialog suggests for the SV's own copy change. An insertion, inversion
    or translocation changes the copy number of no gene it spans, so only the few its breakpoints
    disrupt count."""
    if count is None:
        return None
    if change is None and sv_kind(record.sv_type) != COPY_NUMBER_SV_TYPE:
        return "3A"
    return gene_count_tier(change or COPY_LOSS, count)


def structural_evidence(
    record: StructuralVariantRecord,
    pedigree: FamilyPedigree,
    *,
    gene_count: int | None,
    dosage: CnvDosageOut | None,
) -> dict[str, Any]:
    """The inputs a CNV classification of ``record`` reads, as the SV page serves them.

    Extracted with the same helpers the page uses (``_structural_variant_out``), so the
    frozen values are the ones the classification dialog was given: the inheritance read
    from the calls through the family's ``pedigree``, and what each parent shows beside it.
    ``gene_count`` is the SV's ``exon_hit_gene_count``, and ``dosage`` its ``cnv_dosage``: None for
    an SV that changes no copy.
    """
    return {
        "source": record.source,
        "sv_type": record.sv_type,
        "chrom": record.chr,
        "start": record.start,
        "end": record.end,
        "sv_len": record.sv_len,
        "remote_chrom": record.remote_chr,
        "remote_start": record.remote_start,
        "gene_symbols": list(record.gene_symbols),
        "gene_count": gene_count,
        "gene_count_tier": _section_3_tier(record, dosage.change if dosage else None, gene_count),
        "dosage": dosage.model_dump() if dosage else None,
        "inheritance": structural_inheritance_text(record, pedigree),
        "parents": [parent.model_dump() for parent in structural_parents(record, pedigree)],
        "annotation_hash": canonical_hash(record.annotations),
    }


def _compared(evidence: Mapping[str, Any]) -> dict[str, Any]:
    """The facts of ``evidence`` a drift compares: every one that decides what the classification is
    suggested, and none that can move without moving it, the gene count within its tier and what
    ``compared_dosage`` leaves out."""
    facts = {field: value for field, value in evidence.items() if field not in ("gene_count", "dosage")}
    return {**facts, **compared_dosage(evidence["dosage"])}


def structural_evidence_versions(modules: Sequence[Any]) -> dict[str, str]:
    """The annotation and reference versions an SV's evidence comes from, from an analysis's
    annotation manifest (``annotation_manifest_service.analysis_manifest(...)["modules"]``)."""
    versions: dict[str, str] = {}
    for module in modules:
        if not isinstance(module, Mapping):
            continue
        key = str(module.get("key") or "")
        if not key:
            continue
        if module.get("layer") == "reference":
            if key in _REFERENCE_MODULES and module.get("version"):
                versions[key] = str(module["version"])
            continue
        by_modality = module.get("by_modality")
        if not isinstance(by_modality, Mapping):
            continue
        for modality in _STRUCTURAL_MODALITIES:
            if by_modality.get(modality):
                versions[key] = str(by_modality[modality])
                break
    return versions


def build_structural_evidence_snapshot(
    evidence: Mapping[str, Any], versions: Mapping[str, str], *, captured_at: datetime
) -> dict[str, Any]:
    """Freeze the evidence a CNV classification is saved with (``read_structural_evidence``)."""
    return {
        "evidence": dict(evidence),
        "evidence_hash": canonical_hash(_compared(evidence)),
        "versions": dict(versions),
        "captured_at": captured_at.isoformat(),
    }


async def fetch_structural_variant_records(
    session: AsyncSession, context: FamilyMetadataContext, variant_id: str, *, source: str | None = None
) -> list[StructuralVariantRecord]:
    """The family's SV ``variant_id`` as the SV page reads it: one record per caller that
    calls it, in storage-key order, or only ``source``'s when a caller is named. Empty
    when its data holds no such SV (none of that caller's), or no SV storage for the
    assembly.

    The storage key names the caller (``structural_variant_key``), so a caller has one
    row of an SV. The same scope as the page (``_structural_variant_where_clauses``: the
    family, its visible projects, an SV with a call in a visible sample) and the same
    value parsing, the calls of the family's shown samples among them: with the parents' own
    calls of the SV under another ID, and their depth over it, they give the SV its inheritance
    (``sv_parent_evidence``).
    """
    assembly_name = context.assembly_name
    if not assembly_name:
        return []
    where_clauses, params = _structural_variant_where_clauses(
        context, StructuralVariantQueryFilters(page=1, page_size=1)
    )
    where_clauses.append("e.variantId = %(evidence_variant_id)s")
    params["evidence_variant_id"] = variant_id
    if source is not None:
        where_clauses.append("e.source = %(evidence_source)s")
        params["evidence_source"] = source
    details = _structural_row_details(
        assembly_name, where_clauses, ("remoteChrom", "remoteStart", "svLen", "filters", "annotationsJson")
    )
    query = f"""
        SELECT
            {_structural_record_columns()}
        FROM {_structural_table_name(assembly_name, "entries")} AS e
        LEFT JOIN {details} AS d
          ON d.key = e.key
        WHERE {' AND '.join(where_clauses)}
        GROUP BY e.key, e.variantId
        ORDER BY key
    """
    try:
        rows = await execute_clickhouse(query, params)
    except ClickHouseError as exc:
        message = str(exc)
        if "UNKNOWN_TABLE" in message or "doesn't exist" in message:
            return []  # no SV storage for this assembly yet: the SV is not in the data
        raise
    pedigree = _family_pedigree(context)
    records = await with_parent_calls(context, [_structural_record(context, row) for row in rows], pedigree)
    return await with_parent_depths(session, context, records, pedigree)


async def read_structural_evidence(
    session: AsyncSession, context: FamilyMetadataContext, record: StructuralVariantRecord
) -> dict[str, Any]:
    """The evidence a CNV classification of ``record`` rests on now: the row as
    ``fetch_structural_variant_records`` read it, with its genes and ClinGen's dosage curation as its
    assembly holds them now."""
    pedigree = _family_pedigree(context)
    locations = await fetch_sv_gene_locations(session, assembly_id=context.assembly_id, records=[record])
    location = locations.get(record.variant_id)
    return structural_evidence(
        record,
        pedigree,
        gene_count=exon_hit_gene_count(location),
        dosage=await read_cnv_dosage(
            session, record, pedigree, assembly_id=context.assembly_id, location=location
        ),
    )


async def read_structural_evidence_versions(
    session: AsyncSession, *, context: FamilyMetadataContext, record: StructuralVariantRecord
) -> dict[str, str]:
    """The versions an SV call of this family (``record``) takes its evidence from, as the
    annotation manifest of the analysis whose call it is (by its caller's source) says now."""
    manifest = await call_annotation_manifest(
        session, context, kind="structural_variants", stored_under=record.source
    )
    return structural_evidence_versions(manifest.get("modules") or [])


def _frozen_evidence(snapshot: Any) -> dict[str, Any] | None:
    """The evidence a snapshot froze, or None when it cannot be read."""
    frozen = snapshot.get("evidence") if isinstance(snapshot, Mapping) else None
    return dict(frozen) if isinstance(frozen, Mapping) else None


def _readable(evidence: Mapping[str, Any]) -> bool:
    """Whether frozen ``evidence`` holds every field CoGA freezes, so that it can be compared."""
    try:
        SnapshotStructuralEvidence.model_validate(evidence)
    except ValidationError:
        return False
    return True


def frozen_evidence_source(snapshot: Any) -> str | None:
    """The caller whose row a snapshot's evidence was frozen from (its ``source``), or None
    when the snapshot cannot be read or names none. The drift check reads that caller's
    row of the SV again."""
    source = (_frozen_evidence(snapshot) or {}).get("source")
    return source if isinstance(source, str) else None


def _changed_groups(frozen: Mapping[str, Any], current: Mapping[str, Any]) -> list[str]:
    return [
        name
        for name, fields in _CHANGE_GROUPS
        if any(not _same(frozen.get(field), current.get(field)) for field in fields)
    ]


def diff_structural_evidence(snapshot: Any, current: Mapping[str, Any] | None) -> dict[str, Any]:
    """Compare a frozen SV/CNV evidence snapshot with the SV as it is now: ``current`` is the
    evidence (``read_structural_evidence``) of the row of the caller it was frozen from
    (``frozen_evidence_source``), or None when the family's data no longer holds that row.

    ``status`` is ``current`` (unchanged), ``drifted`` (``changed`` names what moved),
    ``unknown`` (the frozen evidence cannot be read, or does not name the caller whose row
    it was frozen from, so it cannot be shown unchanged; the sign-out gate counts it like a
    drift) or ``variant_missing`` (that caller's call of the SV is no longer in the
    family's data, whether or not another caller still calls it). The compared facts
    (``_compared``) are compared whole, by their hash.
    """
    frozen_hash = snapshot.get("evidence_hash") if isinstance(snapshot, Mapping) else None
    evidence_from = _frozen_evidence(snapshot)
    if current is None:
        return {
            "status": "variant_missing",
            "changed": [],
            "evidence_from": evidence_from,
            "evidence_to": None,
        }
    # Every snapshot CoGA froze names its caller (``structural_evidence``); one that does
    # not cannot say which caller's row it is to be compared with.
    if (
        evidence_from is None
        or not frozen_hash
        or frozen_evidence_source(snapshot) is None
        or not _readable(evidence_from)
    ):
        return {"status": "unknown", "changed": [], "evidence_from": evidence_from, "evidence_to": current}
    compared = _compared(current)
    if canonical_hash(compared) == frozen_hash:
        return {"status": "current", "changed": [], "evidence_from": evidence_from, "evidence_to": current}
    return {
        "status": "drifted",
        "changed": _changed_groups(_compared(evidence_from), compared),
        "evidence_from": evidence_from,
        "evidence_to": current,
    }
