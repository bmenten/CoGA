"""Postgres query and response builders for family repeat-expansion tables and sample tracks."""

from __future__ import annotations

from typing import Any, Iterable

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import uuid_list_bindparam, uuid_values
from ..schemas import (
    FamilyMemberOut,
    FamilyRepeatExpansionTableOut,
    RepeatExpansionAlleleOut,
    RepeatExpansionRowOut,
    RepeatExpansionSampleCallOut,
    RepeatExpansionTrackItemOut,
    RepeatExpansionTrackResponse,
)
from .clinical_status import is_affected
from .data_scope import chromosome_aliases
from .family_metadata_context import FamilyMetadataContext
from .repeat_count_units import known_count_unit_difference
from .repeat_expansion_classifier import _classified_call, summarize_repeat_status
from .repeat_parental_alleles import Region, read_parental_alleles
from .small_variant_inheritance_pairs import _family_pedigree
from .stored_values import int_or_none as _as_int, list_or_empty
from .unanswered_loci import CatalogueLocus, MemberCall, unanswered_loci

# The catalogue row that classifies a stored call, and what the call reads against it: the
# family table and the genome track read a call alike, its thresholds and ranges from that row
# and its counts with QA's correction for it (CLIN-14, CLIN-57).
# Fixed SQL, interpolated into the two queries: nothing in it comes from a request.
_CALL_CATALOGUE_COLUMNS = """                COALESCE(catalog.locus_id, repeat_expansions.locus_id) AS locus_id,
                COALESCE(catalog.gene, repeat_expansions.gene) AS gene,
                COALESCE(catalog.display_name, repeat_expansions.display_name) AS display_name,
                COALESCE(catalog.disease, repeat_expansions.disease) AS disease,
                COALESCE(catalog.inheritance, repeat_expansions.inheritance) AS inheritance,
                repeat_expansions.chr,
                repeat_expansions.start,
                repeat_expansions."end",
                COALESCE(catalog.motif, repeat_expansions.motif) AS motif,
                -- Both thresholds from the catalogue row when one matched, a missing one
                -- included; the stored pair only when no row matched.
                CASE WHEN catalog.locus_id IS NULL THEN repeat_expansions.warning_min
                     ELSE catalog.warning_min END AS warning_min,
                CASE WHEN catalog.locus_id IS NULL THEN repeat_expansions.pathogenic_min
                     ELSE catalog.pathogenic_min END AS pathogenic_min,
                catalog.benign_min AS benign_min,
                catalog.benign_max AS benign_max,
                catalog.pathogenic_max AS pathogenic_max,
                catalog.premutation_min AS premutation_min,
                catalog.strchive_id AS strchive_id,
                -- QA's record for the catalogue row that classifies the call, read in this
                -- statement with the call, so the correction the call is classified with and
                -- the record the signed record freezes beside it are one (CLIN-57). A call no
                -- row matches has no correction.
                COALESCE(units.count_offset, 0) AS count_offset,
                units.reason AS count_units_reason,
                units.updated_by_name AS count_units_updated_by,
                units.updated_at AS count_units_updated_at,
                repeat_expansions.status,
                repeat_expansions.genotype,
                repeat_expansions.allele_count,
                repeat_expansions.alleles,
                -- Why the import classified the call by no catalogue locus, where its TRID
                -- names several; shown while no row matches it.
                CASE WHEN catalog.locus_id IS NULL
                     THEN repeat_expansions.metadata ->> 'locus_not_resolved' END AS locus_not_resolved"""

_CALL_CATALOGUE_JOINS = """            -- The STRchive loci the call's names reach, as the catalogue join below matches
            -- them: its locus_id, gene, display name and TRID.
            LEFT JOIN LATERAL (
                SELECT count(*) AS loci
                FROM repeat_loci AS named
                WHERE named.metadata ->> 'source' = 'STRchive'
                  AND (
                       lower(named.locus_id) = lower(repeat_expansions.locus_id)
                    OR lower(named.gene) = lower(repeat_expansions.gene)
                    OR lower(named.display_name) = lower(repeat_expansions.display_name)
                    OR EXISTS (
                         SELECT 1
                         FROM jsonb_array_elements_text(named.aliases) AS alias(value)
                         WHERE lower(alias.value) IN (
                             lower(repeat_expansions.locus_id),
                             lower(repeat_expansions.gene),
                             lower(repeat_expansions.display_name),
                             lower(repeat_expansions.metadata ->> 'trid')
                         )
                    )
                  )
            ) AS strchive_named ON TRUE
            LEFT JOIN LATERAL (
                SELECT
                    repeat_loci.locus_id,
                    repeat_loci.gene,
                    repeat_loci.display_name,
                    repeat_loci.disease,
                    repeat_loci.inheritance,
                    repeat_loci.motif,
                    repeat_loci.warning_min,
                    repeat_loci.pathogenic_min,
                    -- Not columns: the ranges ride in the catalog metadata.
                    (repeat_loci.metadata ->> 'benign_min')::int AS benign_min,
                    (repeat_loci.metadata ->> 'benign_max')::int AS benign_max,
                    (repeat_loci.metadata ->> 'pathogenic_max')::int AS pathogenic_max,
                    (repeat_loci.metadata ->> 'premutation_min')::int AS premutation_min,
                    repeat_loci.metadata ->> 'strchive_id' AS strchive_id
                FROM repeat_loci
                WHERE (
                       lower(repeat_loci.locus_id) = lower(repeat_expansions.locus_id)
                    OR lower(repeat_loci.gene) = lower(repeat_expansions.gene)
                    OR lower(repeat_loci.display_name) = lower(repeat_expansions.display_name)
                    OR EXISTS (
                         SELECT 1
                         FROM jsonb_array_elements_text(repeat_loci.aliases) AS alias(value)
                         WHERE lower(alias.value) IN (
                             lower(repeat_expansions.locus_id),
                             lower(repeat_expansions.gene),
                             lower(repeat_expansions.display_name),
                             lower(repeat_expansions.metadata ->> 'trid')
                         )
                    )
                  )
                  -- Names that reach several STRchive loci (ARX's or HOXA13's tracts, a
                  -- shared tag) choose none of them: only the locus the call was stored
                  -- under classifies it. The import chose that tract by the call's position,
                  -- which a name cannot do.
                  AND (
                       lower(repeat_loci.locus_id) = lower(repeat_expansions.locus_id)
                    OR strchive_named.loci <= 1
                  )
                ORDER BY
                    CASE
                        WHEN lower(repeat_loci.locus_id) = lower(repeat_expansions.locus_id) THEN 0
                        WHEN lower(repeat_loci.gene) = lower(repeat_expansions.gene) THEN 1
                        ELSE 2
                    END,
                    -- A gene can be catalogued twice (built-in ATXN8OS and STRchive
                    -- SCA8_ATXN8OS). Without a tie-breaker the call's thresholds would
                    -- depend on row order: prefer the entry that carries the catalogued
                    -- ranges, then a stable id.
                    ((repeat_loci.metadata ->> 'benign_max') IS NOT NULL) DESC,
                    repeat_loci.locus_id
                LIMIT 1
            ) AS catalog ON TRUE
            LEFT JOIN repeat_locus_count_units AS units ON units.locus_id = catalog.locus_id"""


# STRchive's levels of evidence that a locus causes its disease at which a locus without an answer
# is named; one of another level (limited, provisional, disputed, refuted) is counted
# (the owner's decision).
NAMED_EVIDENCE = frozenset({"Definitive", "Strong", "Moderate"})
# Each tract of a gene with several (ARX, HOXA13) is a locus. A built-in row is no locus of its
# own: it names the STRchive locus it is of (``strchive_id``).
_STRCHIVE_LOCI_SQL = text(
    """
    SELECT locus_id, gene, disease, inheritance, metadata -> 'evidence' AS evidence
    FROM repeat_loci
    WHERE metadata ->> 'source' = 'STRchive'
    """
)


async def repeat_catalogue_loci(session: AsyncSession) -> list[CatalogueLocus]:
    """The STRchive loci a family's repeat calls should answer."""
    rows = (await session.execute(_STRCHIVE_LOCI_SQL)).mappings().all()
    return [
        CatalogueLocus(
            locus_id=row["locus_id"],
            name=row["gene"],
            genes=(row["gene"],),
            disease=row["disease"],
            weak_evidence=NAMED_EVIDENCE.isdisjoint(list_or_empty(row.get("evidence"))),
            inheritance=row["inheritance"],
        )
        for row in rows
    ]


async def get_family_repeat_expansion_table_response(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    count_only: bool = False,
) -> FamilyRepeatExpansionTableOut:
    sample_ids = list(context.sample_uuid_to_name)
    if not sample_ids:
        return FamilyRepeatExpansionTableOut(samples=[], loci=[])
    if count_only:
        # Presence check only: count distinct loci without the catalog LATERAL
        # join, grouping, or row serialization the full table response does.
        count_result = await session.execute(
            text(
                """
                SELECT count(DISTINCT locus_id) AS loci_count
                FROM repeat_expansions
                WHERE family_id = CAST(:family_id AS uuid)
                  AND sample_id IN :sample_ids
                """
            ).bindparams(uuid_list_bindparam("sample_ids")),
            {"family_id": context.family_uuid, "sample_ids": uuid_values(sample_ids)},
        )
        return FamilyRepeatExpansionTableOut(loci_count=int(count_result.scalar() or 0))
    result = await session.execute(
        text(
            f"""
            SELECT
                repeat_expansions.sample_id::text AS sample_uuid,
{_CALL_CATALOGUE_COLUMNS}
            FROM repeat_expansions
{_CALL_CATALOGUE_JOINS}
            WHERE repeat_expansions.family_id = CAST(:family_id AS uuid)
              AND repeat_expansions.sample_id IN :sample_ids
            ORDER BY repeat_expansions.chr, repeat_expansions.start, gene
            """
        ).bindparams(uuid_list_bindparam("sample_ids")),
        {
            "family_id": context.family_uuid,
            "sample_ids": uuid_values(sample_ids),
        },
    )
    rows = [dict(row) for row in result.mappings().all()]
    member_meta: dict[str, dict[str, Any]] = {
        row["sample_uuid"]: {
            "role": row.get("role"),
            "affected": is_affected(row.get("clinical_status")),
            "sex": row.get("sex"),
        }
        for row in context.sample_rows
    }
    grouped: dict[str, dict[str, Any]] = {}
    regions: dict[tuple[str, str], Region] = {}
    for row in rows:
        warning_min = row.get("warning_min")
        pathogenic_min = row.get("pathogenic_min")
        meta = member_meta.get(row["sample_uuid"], {})
        classified = _classified_call(row, sex=meta.get("sex"), assembly_name=context.assembly_name)
        # Why no catalogue locus classifies the call, where its TRID names several.
        # It explains the status the alleles already have, so it does not raise it.
        call_note = " ".join(part for part in (classified.note, row.get("locus_not_resolved")) if part) or None
        key = str(row.get("locus_id") or f'{row.get("chr")}:{row.get("start")}')
        locus = grouped.setdefault(
            key,
            {
                "locus_id": row.get("locus_id"),
                "gene": row.get("gene"),
                "display_name": row.get("display_name"),
                "disease": row.get("disease"),
                "inheritance": row.get("inheritance"),
                "chr": row.get("chr"),
                "start": int(row.get("start", 0)),
                "end": int(row.get("end", 0)),
                "motif": row.get("motif"),
                "warning_min": warning_min,
                "pathogenic_min": pathogenic_min,
                "benign_min": row.get("benign_min"),
                "benign_max": row.get("benign_max"),
                "pathogenic_max": row.get("pathogenic_max"),
                "premutation_min": row.get("premutation_min"),
                "strchive_id": row.get("strchive_id"),
                "count_offset": _as_int(row.get("count_offset")) or 0,
                "count_units_reason": row.get("count_units_reason"),
                "count_units_updated_by": row.get("count_units_updated_by"),
                "count_units_updated_at": row.get("count_units_updated_at"),
                "count_units_note": known_count_unit_difference(row.get("gene")),
                "status": classified.status,
                "review_reason": classified.review_reason,
                "calls": {},
            },
        )
        locus["status"] = summarize_repeat_status((locus["status"], classified.status))
        if locus["status"] == "review" and locus["review_reason"] != "outside_ranges":
            # A count the catalogue cannot classify, in any call, is the locus's reason.
            locus["review_reason"] = classified.review_reason or locus["review_reason"]
        elif locus["status"] != "review":
            locus["review_reason"] = None
        sample_name = context.sample_uuid_to_name.get(row["sample_uuid"], row["sample_uuid"])
        regions[key, sample_name] = (int(row.get("start", 0)), int(row.get("end", 0)))
        locus["calls"][sample_name] = RepeatExpansionSampleCallOut(
            sample=sample_name,
            role=meta.get("role"),
            affected=meta.get("affected"),
            sex=meta.get("sex"),
            genotype=row.get("genotype", "./."),
            allele_count=int(row.get("allele_count", 0)),
            alleles=[RepeatExpansionAlleleOut.model_validate(allele) for allele in classified.alleles],
            status=classified.status,
            review_reason=classified.review_reason,
            inheritance_reading=classified.inheritance_reading,
            note=call_note,
        )

    ordered_rows = [RepeatExpansionRowOut(**row) for row in grouped.values()]
    read_parental_alleles(ordered_rows, _family_pedigree(context), regions)
    ordered_rows.sort(key=lambda row: (row.chr, row.start, row.gene, row.locus_id))
    samples = [
        FamilyMemberOut.model_validate(
            {
                "sample_id": row["sample_id"],
                "role": row.get("role", "sibling"),
                "affected": is_affected(row.get("clinical_status")),
                "sex": row.get("sex", "und"),
            }
        )
        for row in context.sample_rows
    ]
    return FamilyRepeatExpansionTableOut(
        samples=samples,
        loci=ordered_rows,
        loci_count=len(ordered_rows),
        unanswered=unanswered_loci(
            context,
            await repeat_catalogue_loci(session),
            (
                MemberCall(sample, row.strchive_id, answers=call.status != "unknown")
                for row in ordered_rows
                for sample, call in row.calls.items()
            ),
            stored_as=("repeats", "trgt"),
        ),
    )


async def get_sample_repeat_expansion_track_response(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    sample_name: str,
    chromosomes: Iterable[str] | None = None,
    start: int | None = None,
    end: int | None = None,
) -> RepeatExpansionTrackResponse:
    sample_uuid = context.sample_name_to_uuid.get(sample_name)
    if sample_uuid is None:
        return RepeatExpansionTrackResponse()

    chrom_values: list[str] = []
    for chromosome in chromosomes or []:
        chrom_values.extend(chromosome_aliases(chromosome))
    params: dict[str, Any] = {"sample_id": sample_uuid}
    where_clauses = ["repeat_expansions.sample_id = CAST(:sample_id AS uuid)"]
    if chrom_values:
        where_clauses.append("repeat_expansions.chr IN :chromosomes")
        params["chromosomes"] = chrom_values
    if start is not None and end is not None and chrom_values:
        where_clauses.append("repeat_expansions.start <= :end")
        where_clauses.append("repeat_expansions.\"end\" >= :start")
        params["start"] = start
        params["end"] = end
    # The catalogue row that classifies each call, and the call read against it, as the
    # family table reads it.
    query = text(
        f"""
        SELECT
{_CALL_CATALOGUE_COLUMNS}
        FROM repeat_expansions
{_CALL_CATALOGUE_JOINS}
        WHERE {' AND '.join(where_clauses)}
        ORDER BY repeat_expansions.chr, repeat_expansions.start
        """
    )
    if chrom_values:
        query = query.bindparams(bindparam("chromosomes", expanding=True))
    result = await session.execute(query, params)
    sex = next(
        (row.get("sex") for row in context.sample_rows if str(row.get("sample_uuid")) == str(sample_uuid)),
        None,
    )
    items = []
    for row in result.mappings().all():
        classified = _classified_call(row, sex=sex, assembly_name=context.assembly_name)
        items.append(
            RepeatExpansionTrackItemOut(
                sample=sample_name,
                locus_id=row["locus_id"],
                gene=row["gene"],
                display_name=row["display_name"],
                disease=row["disease"],
                chr=row["chr"],
                start=int(row["start"]),
                end=int(row["end"]),
                motif=row.get("motif"),
                warning_min=row.get("warning_min"),
                pathogenic_min=row.get("pathogenic_min"),
                status=classified.status,
                review_reason=classified.review_reason,
                inheritance_reading=classified.inheritance_reading,
                # The counts as the family table reads them, with QA's correction, and TRGT's
                # own beside them.
                allele_repeat_counts=[
                    int(allele["repeat_count"])
                    for allele in classified.alleles
                    if allele.get("repeat_count") is not None
                ],
                allele_trgt_repeat_counts=[
                    int(allele["trgt_repeat_count"])
                    for allele in classified.alleles
                    if allele.get("trgt_repeat_count") is not None
                ],
                allele_bp_lengths=[
                    int(allele["bp_length"])
                    for allele in row.get("alleles", [])
                    if allele.get("bp_length") is not None
                ],
                count_offset=_as_int(row.get("count_offset")) or 0,
                count_units_note=known_count_unit_difference(row.get("gene")),
                count_unit_warnings=[
                    allele["count_unit_warning"]
                    for allele in classified.alleles
                    if allele.get("count_unit_warning") is not None
                ],
            )
        )
    return RepeatExpansionTrackResponse(items=items)
