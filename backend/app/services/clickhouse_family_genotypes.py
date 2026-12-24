"""Genotype, phasing, source and sample-presence reads of one family."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from functools import partial
from typing import Any, Literal, Sequence

from ..schemas import MemberWithoutCallsOut
from .analysis_scope import left_out_source_clauses
from .contamination_estimate import MAX_ALT_FREQUENCY, MIN_ALT_FREQUENCY, SampleSiteDepths
from .family_metadata_context import FamilyMetadataContext
from .family_package_records import source_base
from .family_variant_filters import SmallVariantQueryFilters, StructuralVariantQueryFilters
from .clickhouse_variant_records import PanelFilterConstraints
from .clickhouse_variant_queries import _small_query_filter_parts
from .clickhouse_variant_ids import _xpos, _small_table_name, _structural_table_name
from .small_variant_inheritance_conditions import _small_hemizygous_position_condition
from .structural_variant_sql_filters import _structural_variant_where_clauses
from .variant_query_common import (
    PER_SAMPLE_SMALL_VARIANT_SOURCES,
    vaf_genotype,
    _stored_sample_id,
    _visible_clickhouse_sample_ids,
    _XPOS_LAST_POSITION,
)
from .small_variant_called_samples import (
    MEMBERS_WITHOUT_CALLS_SITES,
    CalledSamples,
    called_samples_of,
    called_samples_query,
    kept_called_samples,
)
from .genotypes import ALT_CLASSES, HET, HOM_ALT, HOM_REF, clickhouse_genotype_condition
from .sample_integrity_qc import MIN_GENOTYPE_QUALITY
from .clickhouse_family_shared import _execute_clickhouse, _family_small_variant_data_version


def _reading_one_callset(context: FamilyMetadataContext, source: str | None) -> FamilyMetadataContext:
    """``context`` for a read of the genotypes of the one callset ``source`` names. No two analyses
    of a family share a callset and genotypes hold no review, so a family read for none of its
    several analyses (``AnalysisScope.unnamed_among``) is read there whichever of them holds it. Any
    other reading of such a family names its analysis (``_small_analysis_scope_clauses``)."""
    if source and context.scope.unnamed_among:
        return replace(context, scope=replace(context.scope, unnamed_among=()))
    return context


async def fetch_imputed_phased_genotypes(
    context: FamilyMetadataContext,
    *,
    chrom: str,
    start: int,
    end: int,
    limit: int,
    source: str | None = "glimpse2",
) -> list[tuple[int, str, str, list[str], list[str]]]:
    """Lean, family-scoped fetch of variant positions, the ref/alt alleles, and
    the per-sample genotype strings in a region — no annotation hydration, so it
    stays cheap even for tens of thousands of sites. Used by the phased-marker
    parent-of-origin computation and relative haplotype colouring (``source=glimpse2``,
    phased ``0|1``). Sample-integrity QC reads :func:`fetch_genotype_site_sample`
    instead: the first sites of a region are not a sample of the genome. Pass
    ``source=None`` to read across all callsets. Each row is
    ``(pos, ref, alt, sample_ids, gts)``."""
    if not context.assembly_name:
        return []
    filters = SmallVariantQueryFilters(
        page=1,
        page_size=1,
        chromosome=chrom,
        start=start,
        end=end,
        source=source,
        overlap=True,
    )
    where_clauses, params = _small_query_filter_parts(_reading_one_callset(context, source), filters)
    entries_table = _small_table_name(context.assembly_name, "entries")
    query = f"""
        SELECT e.pos AS pos, e.ref AS ref, e.alt AS alt,
               e.calls.sampleId AS sample_ids, e.calls.gt AS sample_gts
        FROM {entries_table} AS e
        WHERE {' AND '.join(where_clauses)}
        -- e.key is a unique per-variant tiebreaker so the LIMIT cutoff selects a fixed
        -- set of sites even when several variants share a position. Without it, ties at
        -- the truncation boundary resolve arbitrarily across executions, and identical
        -- data could show different markers.
        ORDER BY e.pos, e.key
        LIMIT %(phased_limit)s
    """
    params["phased_limit"] = int(limit)
    rows = await _execute_clickhouse(query, params)
    return [
        (int(row[0]), str(row[1]), str(row[2]), [str(s) for s in row[3]], [str(g) for g in row[4]])
        for row in rows
    ]


# The chromosomes a sample-integrity genotype sample spans, as xpos ranks (xpos = rank ×
# 10⁹ + position, so the ranges hold every name of a chromosome: 1, chr1; X, chrX, 23).
GenotypeSampleScope = Literal["autosomes", "chrX"]


_GENOTYPE_SAMPLE_RANKS: dict[GenotypeSampleScope, tuple[str, str]] = {
    "autosomes": ("1", "22"),
    "chrX": ("X", "X"),
}


async def fetch_genotype_site_sample(
    context: FamilyMetadataContext,
    *,
    scope: GenotypeSampleScope,
    limit: int,
    source: str | None,
) -> list[tuple[str, int, str, str, list[str], list[str]]]:
    """A fixed sample of up to ``limit`` of the family's sites, spread over every chromosome
    of ``scope``, with the per-sample genotype strings: the genotypes of sample-integrity QC.

    ``scope`` is ``"autosomes"`` (1–22) or ``"chrX"``: chrX outside the pseudo-autosomal
    regions, where a male has one copy, or all of chrX on an assembly whose PARs are not
    known. The sample is the sites with the smallest storage keys. A key is a 64-bit digest
    of the assembly and the variant id, unrelated to the position, so the sample spreads over
    the chromosomes as the family's sites do, and identical data gives the identical sample,
    as the signed report's content hash needs. With fewer sites than ``limit``, every site is
    returned. A variant stored more than once (the family linked to two projects, or
    ``source`` matching two callsets) counts once, so a sample can hold fewer sites.
    Only SNVs are sampled: an indel's genotype is called with more error, and every check
    reads the sample as genotypes (the owner's decision of 2026-10-27). A call with a GQ
    below ``MIN_GENOTYPE_QUALITY`` is returned as a no-call (``./.``): the checks read only
    the genotypes the caller is sure of. A call without a GQ is returned as called.
    Each row is ``(chrom, pos, ref, alt, sample_ids, gts)``.

    The QC of a family read for none of its several analyses (the whole family's QC) reads the one
    callset ``source`` names (:func:`_reading_one_callset`)."""
    if not context.assembly_name:
        return []
    sampled, params = _sampled_site_rows(context, context.assembly_name, scope=scope, limit=limit, source=source)
    # A per-sample callset's GT says nothing of the genotype (Mutect2 tumour-only): read it
    # from the allele depths.
    per_sample = source_base(source) in PER_SAMPLE_SMALL_VARIANT_SOURCES
    allele_depths = ", e.calls.ad AS sample_ads" if per_sample else ""
    query = f"""
        SELECT e.key AS key, e.chrom AS chrom, e.pos AS pos, e.ref AS ref, e.alt AS alt,
               e.calls.sampleId AS sample_ids, e.calls.gt AS sample_gts,
               e.calls.gq AS sample_gqs{allele_depths}
        {sampled}
        -- The smallest keys are the sample. source and project_guid order the copies of
        -- one variant, so the copy kept below is the same on every run.
        ORDER BY e.key, e.source, e.project_guid
        LIMIT %(sample_limit)s
    """
    rows = await _execute_clickhouse(query, params)
    # Up to 90,000 rows, each with every sample's genotype: read in a worker thread, off the
    # event loop.
    return await asyncio.to_thread(_genotype_site_rows, rows, per_sample=per_sample)


# The gnomAD frequency of an ``entries`` row's alternate allele; null without one.
_ALT_FREQUENCY = "arrayMax(e.transcripts.gnomad_af)"


async def fetch_common_site_depths(
    context: FamilyMetadataContext, *, limit: int, source: str
) -> list[SampleSiteDepths]:
    """Each sample's reads of both alleles at up to ``limit`` of the family's common autosomal
    SNVs, for the contamination estimate: the sites with the smallest storage keys among those
    whose gnomAD frequency lies within the estimate's bounds, sampled as
    ``fetch_genotype_site_sample`` samples its sites.

    The frequency is the highest of the row's own transcripts, in the annotation it was imported
    with, so another family's import never moves it. A call with a GQ below
    ``MIN_GENOTYPE_QUALITY`` or without the depths of its two alleles is left out."""
    if not context.assembly_name:
        return []
    sampled, params = _sampled_site_rows(
        context,
        context.assembly_name,
        scope="autosomes",
        limit=limit,
        source=source,
        conditions=(
            f"{_ALT_FREQUENCY} > %(min_alt_frequency)s",
            f"{_ALT_FREQUENCY} < %(max_alt_frequency)s",
        ),
    )
    params |= {"min_alt_frequency": MIN_ALT_FREQUENCY, "max_alt_frequency": MAX_ALT_FREQUENCY}
    query = f"""
        SELECT e.calls.sampleId, e.calls.gt, e.calls.gq, e.calls.ad, {_ALT_FREQUENCY}
        {sampled}
        ORDER BY e.key, e.source, e.project_guid
        LIMIT 1 BY e.key
    """
    rows = await _execute_clickhouse(query, params)
    return await asyncio.to_thread(_site_depths, rows)


def _site_depths(rows: Sequence[Sequence[Any]]) -> list[SampleSiteDepths]:
    return [
        SampleSiteDepths(str(sample), str(gt), int(ad[0]), int(ad[1]), float(alt_frequency))
        for samples, gts, gqs, ads, alt_frequency in rows
        for sample, gt, gq, ad in zip(samples, gts, gqs, ads)
        if len(ad) == 2 and None not in ad and not _below_genotype_quality(gq)
    ]


def _sampled_site_rows(
    context: FamilyMetadataContext,
    assembly_name: str,
    *,
    scope: GenotypeSampleScope,
    limit: int,
    source: str | None,
    conditions: Sequence[str] = (),
) -> tuple[str, dict[str, Any]]:
    """The ``FROM`` and ``WHERE`` of the rows of ``fetch_genotype_site_sample``'s sample, of the
    sites that also meet ``conditions``, and their parameters (``sample_limit`` among them)."""
    filters = SmallVariantQueryFilters(page=1, page_size=1, source=source)
    where_clauses, params = _small_query_filter_parts(_reading_one_callset(context, source), filters)
    first, last = _GENOTYPE_SAMPLE_RANKS[scope]
    where_clauses.append("e.xpos BETWEEN %(sample_xpos_start)s AND %(sample_xpos_end)s")
    # A single base for a single base: no indel, no MNV and no spanning deletion (``*``).
    where_clauses.append("length(e.ref) = 1 AND length(e.alt) = 1 AND e.alt != '*'")
    where_clauses.extend(conditions)
    params["sample_xpos_start"] = _xpos(first, 0)
    params["sample_xpos_end"] = _xpos(last, _XPOS_LAST_POSITION)
    if scope == "chrX":
        hemizygous = _small_hemizygous_position_condition(
            assembly_name, prefix="sample_hemizygous", params=params
        )
        if hemizygous:
            where_clauses.append(hemizygous)
    params["sample_limit"] = max(int(limit), 0)
    entries_table = _small_table_name(assembly_name, "entries")
    where = " AND ".join(where_clauses)
    sampled = f"""
        FROM {entries_table} AS e
        WHERE {where}
          -- The sample's largest key, found from the keys alone: only the sample's rows
          -- reach the sort below, with their genotype arrays, not every site of the family.
          AND e.key <= (
              SELECT max(sample_key) FROM (
                  SELECT e.key AS sample_key
                  FROM {entries_table} AS e
                  WHERE {where}
                  ORDER BY e.key
                  LIMIT %(sample_limit)s
              )
          )
    """
    return sampled, params


def _genotype_site_rows(
    rows: Sequence[Sequence[Any]], *, per_sample: bool
) -> list[tuple[str, int, str, str, list[str], list[str]]]:
    """``fetch_genotype_site_sample``'s rows from its query's: one per variant, the genotypes
    of a per-sample callset read from their allele depths, a call below
    ``MIN_GENOTYPE_QUALITY`` a no-call."""
    sample: list[tuple[str, int, str, str, list[str], list[str]]] = []
    seen_keys: set[int] = set()
    for row in rows:
        key, chrom, pos, ref, alt, sample_ids, gts, gqs = row[:8]
        if int(key) in seen_keys:
            continue
        seen_keys.add(int(key))
        genotypes = [str(g) for g in gts]
        if per_sample and len(row) > 8:
            ads = list(row[8] or [])
            genotypes = [
                vaf_genotype(ads[index] if index < len(ads) else None, genotype)
                for index, genotype in enumerate(genotypes)
            ]
        qualities = list(gqs or [])
        genotypes = [
            "./." if index < len(qualities) and _below_genotype_quality(qualities[index]) else genotype
            for index, genotype in enumerate(genotypes)
        ]
        sample.append((str(chrom), int(pos), str(ref), str(alt), [str(s) for s in sample_ids], genotypes))
    return sample


def _below_genotype_quality(gq: float | None) -> bool:
    """Whether a call's GQ is below ``MIN_GENOTYPE_QUALITY``; a call without one is not."""
    return gq is not None and gq < MIN_GENOTYPE_QUALITY


async def family_called_samples(context: FamilyMetadataContext, *, source: str | None) -> frozenset[str] | None:
    """The samples, by their stored IDs, that hold a call in the callsets the family's small-variant list
    reads: the callset ``source`` names, else the analysis's directly called callsets. None when those
    hold no row of the family.

    A sample holds a call when it has a called genotype (``0/0``, ``0/1``, ``1/1``, a haploid call) at one
    of a fixed sample of the read rows (``MEMBERS_WITHOUT_CALLS_SITES``), the rows with the smallest
    storage keys, as sample-integrity QC samples them (``fetch_genotype_site_sample``): a key is
    a digest unrelated to the position, so the sample spreads over the genome, and identical data
    gives the identical answer. A no-call (``./.``) is no call. The answer is kept per family data version
    (``small_variant_called_samples``)."""
    if not context.assembly_name:
        return None
    filters = SmallVariantQueryFilters(page=1, page_size=1, source=source)
    where_clauses, params = _small_query_filter_parts(context, filters, exclude_imputed=True)
    called = clickhouse_genotype_condition(
        "gt", frozenset({HOM_ALT, HET, HOM_REF}), param="members_called_gts", params=params
    )
    params["members_sample_limit"] = MEMBERS_WITHOUT_CALLS_SITES
    query = called_samples_query(
        _small_table_name(context.assembly_name, "entries"), " AND ".join(where_clauses), called
    )

    async def read() -> CalledSamples:
        return called_samples_of(await _execute_clickhouse(query, params))

    answer = await kept_called_samples(
        query, params, data_version=partial(_family_small_variant_data_version, context), read=read
    )
    return frozenset(_stored_sample_id(sample_id) for sample_id in answer.samples) if answer.sites else None


async def family_members_without_calls(
    context: FamilyMetadataContext, *, source: str | None
) -> list[MemberWithoutCallsOut]:
    """The members of the analysis the family's small-variant list reads (``context.scope``)
    whose sample holds no call in the callsets it reads (``family_called_samples``). A proband-only
    long-read callset whose package lists the parents (the owner's decision of 2026-11-20: the list says
    so, and the inheritance filter keeps reading their missing calls, a no-call too, as no ALT allele).

    The members are the family's active members but those only another analysis's package lists
    (``AnalysisScope.left_out_members``), whose calls the list does not read. Empty when the read
    callsets hold no row of the family, as the list then holds no variant. Each member says how an
    inheritance filter reads it (``MemberWithoutCallsOut.inheritance_reading``): the filter reads people
    (``FamilyPeople``), so a sample of a person another of whose samples holds calls is read through that
    one."""
    left_out = context.scope.left_out_members
    members = [
        row
        for row in context.sample_rows
        if str(row.get("sample_id") or "").strip() and str(row.get("sample_id")).strip() not in left_out
    ]
    with_calls = await family_called_samples(context, source=source) if members else None
    if with_calls is None:
        return []
    people = context.people
    # A person another of whose samples holds calls is read through that sample.
    readings: dict[str, Literal["affected", "unaffected"]] = {
        **{sample: "affected" for person in people.affected if with_calls.isdisjoint(person) for sample in person},
        **{sample: "unaffected" for person in people.unaffected if with_calls.isdisjoint(person) for sample in person},
    }
    return [
        MemberWithoutCallsOut(
            sample_id=sample_id,
            role=str(row.get("role") or "").strip() or None,
            inheritance_reading=readings.get(sample_id),
        )
        for row in members
        if (sample_id := str(row.get("sample_id")).strip()) not in with_calls
    ]


async def fetch_family_variant_sources(context: FamilyMetadataContext) -> list[str]:
    """The family's small-variant callsets (``source``: ``glimpse2``, ``clair3``…) that hold
    a call of one of its members, sorted. Sample-integrity QC picks the callset it reads from
    them. Of a context scoped to one of the family's analyses (``context.scope``), the other
    analyses' callsets are left out; a family that holds several analyses and is read for none
    lists them all, as listing reads no variant."""
    if not context.assembly_name:
        return []
    visible_ids = _visible_clickhouse_sample_ids(context)
    if not visible_ids:
        return []
    where_clauses = ["e.family_guid = %(family_guid)s", "e.sign = 1", "hasAny(e.calls.sampleId, %(visible_ids)s)"]
    params: dict[str, Any] = {"family_guid": context.family_uuid, "visible_ids": visible_ids}
    if context.project_ids:
        where_clauses.append("e.project_guid IN %(project_ids)s")
        params["project_ids"] = tuple(context.project_ids)
    where_clauses.extend(left_out_source_clauses(context.scope.left_out_sources("small_variants"), params))
    entries_table = _small_table_name(context.assembly_name, "entries")
    query = f"""
        SELECT DISTINCT e.source AS source
        FROM {entries_table} AS e
        WHERE {' AND '.join(where_clauses)}
        LIMIT 50
    """
    rows = await _execute_clickhouse(query, params)
    return sorted(str(row[0]) for row in rows if row[0])


async def _small_variant_present_sample_names(
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    *,
    panel_constraints: PanelFilterConstraints | None = None,
) -> set[str]:
    """Per-sample small-variant presence for track availability, in one aggregate query
    (plus a cheap base-match probe only when explicit sample-filters are present).

    Equivalent to one ``_fetch_small_variant_rows(limit=1)`` probe per sample, each kept to
    that sample's calls. A family sample carrying an explicit
    sample-filter has its constraint already in the shared WHERE, so it is present iff the
    base query matches ANY variant — even when it is absent from that variant's calls (the
    ``include_absent`` / reference-parent case, e.g. a de-novo MOTHER:0/0). Every other
    sample is present iff a matching variant carries a non-ref genotype for it. The base
    sample-filters are evaluated on the full call arrays in the WHERE, before each matching
    row's samples are picked from them, so cross-sample constraints are not corrupted.

    The query is one SELECT over the family's rows: each matching row's visible samples with
    an ALT allele (``arrayFilter`` over its call arrays), then the distinct samples. A
    subquery of the matching rows, ARRAY JOINed and grouped outside it, keeps the same
    samples, but under a Mendeliome-sized panel ClickHouse's analyzer takes some 36 ms over
    it, three times its time over a member's track count with the same panel clause, whatever
    the window: in a small window, most of the query's time (measured in
    docs/variant-ranking-cache.md, "A panel of any size").

    ``panel_constraints`` is the gene panel the list applies (``_fetch_panel_constraints``),
    applied with the list's own clause (``_small_query_filter_parts``,
    ``_small_panel_filter_condition``), whatever the panel's size: a variant annotated with
    one of its genes (the entry's gene symbols or the gene index), or in one of its regions,
    which a join on 64-kb windows over the family's own rows finds, the regions bound once as
    parameters (``_small_family_region_condition``). A panel with neither keeps no variant,
    as the list then shows none (``_resolve_small_variant_scope``), so no sample is present
    and nothing is asked of ClickHouse. So a member whose only variants under the panel are
    annotated with one of its genes outside its regions (VEP's upstream and downstream genes)
    is offered a small-variant track, and under a panel that keeps nothing none is.
    """
    if not context.assembly_name:
        return set()
    visible_ids = _visible_clickhouse_sample_ids(context)
    if not visible_ids:
        return set()
    if panel_constraints is not None and not (panel_constraints.genes or panel_constraints.regions):
        return set()
    entries_table = _small_table_name(context.assembly_name, "entries")
    where_clauses, params = _small_query_filter_parts(
        context, filters, panel_constraints=panel_constraints
    )
    where = " AND ".join(where_clauses)
    explicit_names = {
        entry.split(":", 1)[0]
        for entry in (filters.sample_filters or [])
        if entry.split(":", 1)[0] in context.sample_name_to_uuid
    }
    params["track_visible_ids"] = tuple(visible_ids)
    # A sample is present when a matching variant carries an ALT allele for it — haploid
    # and multi-allelic calls included, so an all-haploid sample is not "empty".
    is_alt = clickhouse_genotype_condition("gt", ALT_CLASSES, param="track_nonref_gts", params=params)
    nonref_query = f"""
        SELECT DISTINCT arrayJoin(arrayFilter(
            (sid, gt) -> sid IN %(track_visible_ids)s AND {is_alt},
            e.calls.sampleId, e.calls.gt
        )) AS sid
        FROM {entries_table} AS e
        WHERE {where}
    """
    present: set[str] = set()
    for (sid,) in await _execute_clickhouse(nonref_query, params):
        name = _stored_sample_id(sid)
        if name and name in context.sample_name_to_uuid:
            present.add(name)
    # Explicit-filter samples: present iff the base query matches at all (handles the
    # reference-parent / include_absent case the non-ref arrayFilter cannot).
    if explicit_names:
        base_match = await _execute_clickhouse(
            f"SELECT 1 FROM {entries_table} AS e WHERE {where} LIMIT 1", params
        )
        if base_match:
            present |= explicit_names
    return present


async def _structural_present_sample_names(
    context: FamilyMetadataContext,
    filters: StructuralVariantQueryFilters,
) -> set[str]:
    """Per-sample structural-variant presence (any call) for track availability, in ONE
    aggregate query.

    Valid ONLY when no Python-side SV filter is active (the caller falls back to the full
    row fetch + per-sample matching otherwise — those queries return far less data anyway).
    A sample is present iff it has a call in a variant matching the base WHERE
    (``_structural_variant_where_clauses``: family/sign/project/visibility/chromosome/
    window), regardless of genotype — mirroring a ``selected_samples=[sample]``
    membership test (SVs have no non-ref requirement). Avoids materialising + JSON-decoding
    the entire family SV set on an unfiltered genome/chromosome workspace load.
    """
    if not context.assembly_name:
        return set()
    visible_ids = _visible_clickhouse_sample_ids(context)
    if not visible_ids:
        return set()
    entries_table = _structural_table_name(context.assembly_name, "entries")
    where_clauses, params = _structural_variant_where_clauses(context, filters)
    params["track_visible_ids"] = tuple(visible_ids)
    query = f"""
        SELECT sid
        FROM (
            SELECT any(e.calls.sampleId) AS sample_ids
            FROM {entries_table} AS e
            WHERE {' AND '.join(where_clauses)}
            GROUP BY e.key, e.variantId
        )
        ARRAY JOIN sample_ids AS sid
        WHERE sid IN %(track_visible_ids)s
        GROUP BY sid
    """
    present: set[str] = set()
    for (sid,) in await _execute_clickhouse(query, params):
        name = _stored_sample_id(sid)
        if name and name in context.sample_name_to_uuid:
            present.add(name)
    return present
