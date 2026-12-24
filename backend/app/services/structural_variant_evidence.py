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
(``frontend/src/lib/cnvAcmg/evaluate.ts``, scored again by ``cnv_acmg_points``) suggests
from the SV's type (loss or gain), how many protein-coding genes it hits an exon of by the
assembly's transcripts (sections 1 and 3), the gene constraint its caller names (pLI, criterion
2H) and its inheritance, read from the parents' calls (section 5,
``structural_variant_inheritance``), beside what each parent's own call or depth shows, which the
analyst weighs in section 5. The gene count is the one the SV page serves, by the same function
(``sv_gene_location.exon_hit_gene_count``), and None where the genes could not be read. The
engine reads no clinical-CNV, dosage-score or DGV reference data; the analyst scores those criteria
by hand. So the snapshot holds:

* ``evidence`` — those inputs, the event they describe (its source, locus and extent), the genes
  its caller names, and a hash of the SV's whole annotation record, which changes whenever any
  annotation of the SV changes, as the annotation-set hash does for a small variant;
* ``evidence_hash`` — the drift key: SHA-256 over ``evidence``;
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
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.clickhouse import execute_clickhouse
from .annotation_manifest_service import call_annotation_manifest
from .structural_variant_record_matching import _structural_record, _structural_record_columns
from .structural_variant_sql_filters import _structural_row_details, _structural_variant_where_clauses
from .clickhouse_variant_ids import _structural_table_name
from .clickhouse_variant_records import StructuralVariantRecord
from .compound_het_phase import FamilyPedigree
from .family_metadata_context import FamilyMetadataContext
from .family_variant_filters import StructuralVariantQueryFilters
from .hash_chain import canonical_hash, jsonb_float, same_canonical_json as _same
from .small_variant_inheritance_pairs import _family_pedigree
from .sv_annotation_info import _structural_pli
from .sv_gene_location import exon_hit_gene_count, fetch_sv_gene_locations
from .structural_variant_inheritance import structural_inheritance_text, structural_parents
from .sv_parent_evidence import with_parent_calls, with_parent_depths

# The evidence fields grouped under the name a drift reports when they change, in the
# order a reviewer reads them.
_CHANGE_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("source", ("source",)),
    ("sv_type", ("sv_type",)),
    ("locus", ("chrom", "start", "end", "sv_len", "remote_chrom", "remote_start")),
    ("gene_symbols", ("gene_symbols",)),
    ("gene_count", ("gene_count",)),
    ("pli", ("pli",)),
    ("inheritance", ("inheritance",)),
    ("parents", ("parents",)),
    ("annotations", ("annotation_hash",)),
)

# The reference modules that shape an SV's evidence: the assembly its coordinates are on,
# and the gene loci its genes are counted on.
_REFERENCE_MODULES = ("assembly", "gene_loci")
# The manifest modalities an SV callset's versions are recorded under, the SV VCF's own
# first (``by_modality``).
_STRUCTURAL_MODALITIES = ("sv", "pipeline")


def structural_evidence(
    record: StructuralVariantRecord, pedigree: FamilyPedigree, gene_count: int | None
) -> dict[str, Any]:
    """The inputs a CNV classification of ``record`` reads, as the SV page serves them.

    Extracted with the same helpers the page uses (``_structural_variant_out``), so the
    frozen values are the ones the classification dialog was given: the inheritance read
    from the calls through the family's ``pedigree``, and what each parent shows beside it.
    ``gene_count`` is the SV's ``exon_hit_gene_count``.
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
        "pli": jsonb_float(_structural_pli(record)),
        "inheritance": structural_inheritance_text(record, pedigree),
        "parents": [parent.model_dump() for parent in structural_parents(record, pedigree)],
        "annotation_hash": canonical_hash(record.annotations),
    }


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
        "evidence_hash": canonical_hash(evidence),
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
    ``fetch_structural_variant_records`` read it, and the genes it hits an exon of counted on the
    transcripts its assembly holds now."""
    locations = await fetch_sv_gene_locations(session, assembly_id=context.assembly_id, records=[record])
    return structural_evidence(
        record, _family_pedigree(context), exon_hit_gene_count(locations.get(record.variant_id))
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
    family's data, whether or not another caller still calls it). The evidence is compared
    whole, by its hash.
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
    if evidence_from is None or not frozen_hash or frozen_evidence_source(snapshot) is None:
        return {"status": "unknown", "changed": [], "evidence_from": evidence_from, "evidence_to": current}
    current_hash = canonical_hash(current)
    if current_hash == frozen_hash:
        return {"status": "current", "changed": [], "evidence_from": evidence_from, "evidence_to": current}
    return {
        "status": "drifted",
        "changed": _changed_groups(evidence_from, current),
        "evidence_from": evidence_from,
        "evidence_to": current,
    }
