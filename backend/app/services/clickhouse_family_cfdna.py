"""cfDNA recurrence and artifact reads over a family's NIPT calls."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Collection, Sequence

from .nipt_diagnostic_filters import clinvar_strictly_pathogenic
from .clinvar_coga import ClinvarCogaRead, clinvar_classification, clinvar_coga_by_variant_id
from .clickhouse_variant_ids import _small_table_name, small_variant_loci, small_variant_xpos_keys
from .genotypes import ALT_CLASSES, clickhouse_genotype_condition
from .clickhouse_family_shared import _execute_clickhouse


@dataclass(slots=True, frozen=True)
class CfdnaRecurrenceRules:
    """How the recurrence count and the artifact list's auto-seed read a call
    (``_cfdna_sample_calls``): the NIPT quality filter's floors for a plasma call, the
    allele fraction from which the mother carries the allele, and the father's het or
    hom-alt class (``nipt_service.derive_father_state``)."""

    min_alt_reads: int
    min_alt_fraction: float
    maternal_vaf_boundary: float
    father_min_depth: int
    father_min_alt_reads: int
    father_min_quality: float
    father_min_vaf: float
    # A call its caller genotyped (``nipt_analysis.is_genotyped_call``) is read from its GT,
    # with these QUAL and GQ floors instead of the allele-fraction rule.
    father_min_genotyped_quality: float
    father_min_gq: float


@dataclass(slots=True, frozen=True)
class CfdnaRecurrence:
    """How an allele recurs in the other cfDNA samples of an assay.

    ``carriers`` are the samples with a call of it. Each call with allele depths falls in
    one of three groups:

    - ``maternal``: an allele fraction at the maternal boundary or above, so that mother
      carries the allele;
    - ``paternal_low_vaf``: a lower fraction, and that family's father carries the allele,
      so it is the fetus's paternal allele;
    - ``unexplained_low_vaf``: a lower fraction that neither parent explains: an artefact's
      mark. ``unexplained_median_vaf`` is the median fraction of these calls.

    A call without allele depths counts as a carrier only. ``fathers`` are the assay's other
    families whose father carries the allele (his call het or hom-alt by the rules), whether or
    not their plasma shows it: the R validation's cohort count of a father's allele
    (``nipt_diagnostic_filters.is_cohort_common``).
    """

    carriers: int = 0
    maternal: int = 0
    paternal_low_vaf: int = 0
    unexplained_low_vaf: int = 0
    unexplained_median_vaf: float | None = None
    fathers: int = 0


# A call's reads: the sum of its allele depths, a missing depth read as 0.
_READS = "arraySum(arrayMap(x -> ifNull(x, 0), {}))"


# A sample's call of the allele below the maternal boundary that its family's father does
# not explain (``_cfdna_sample_calls``): the mark of a recurrent artefact.
_UNEXPLAINED_LOW_VAF = "isNotNull(sample_vaf) AND sample_vaf < %(maternal_vaf)s AND NOT explained"


def _father_carries(rules: CfdnaRecurrenceRules, params: dict[str, Any]) -> str:
    """"A father's call carries the allele", in SQL over a call's ``(s, g, a, m, q, d)`` (sample,
    GT, allele depths, metrics, GQ, DP) of an ``entries`` row: het or hom-alt by ``rules``, as
    ``nipt_service.derive_father_state`` reads it. A call his caller genotyped (a GQ and no TLOD)
    by its GT, its reads, QUAL and GQ; any other by its allele depths and quality. It adds the
    father's thresholds to ``params``."""
    params.update(
        {
            "father_min_depth": int(rules.father_min_depth),
            "father_min_alt_reads": int(rules.father_min_alt_reads),
            "father_min_quality": float(rules.father_min_quality),
            "father_min_vaf": float(rules.father_min_vaf),
            "father_min_genotyped_quality": float(rules.father_min_genotyped_quality),
            "father_min_gq": float(rules.father_min_gq),
        }
    )
    father_has_alt = clickhouse_genotype_condition("g", ALT_CLASSES, param="father_gt_alt", params=params)
    # The father's quality is his TLOD, else his QUAL (nipt_service._call_quality).
    father_quality = "if(mapContains(m, 'TLOD'), m['TLOD'], if(mapContains(m, 'QUAL'), m['QUAL'], NULL))"
    # A call his caller genotyped: a GQ and no TLOD (nipt_analysis.is_genotyped_call). Its
    # reads are its allele depths' sum, else its DP (nipt_service._ad_depth); a missing
    # read count, alt-read count, QUAL or GQ passes.
    father_genotyped = "(isNotNull(q) AND NOT mapContains(m, 'TLOD'))"
    father_reads = f"if({_READS.format('a')} > 0, {_READS.format('a')}, ifNull(d, %(father_min_depth)s))"
    return f"""if(
        {father_genotyped},
        {father_has_alt}
        AND {father_reads} >= %(father_min_depth)s
        AND (length(a) < 2 OR ifNull(a[2], %(father_min_alt_reads)s) >= %(father_min_alt_reads)s)
        AND if(mapContains(m, 'QUAL'), m['QUAL'], %(father_min_genotyped_quality)s)
            >= %(father_min_genotyped_quality)s
        AND ifNull(q, %(father_min_gq)s) >= %(father_min_gq)s,
        (
            length(a) >= 2
            AND ifNull(a[2], 0) >= %(father_min_alt_reads)s
            AND {_READS.format('a')} >= %(father_min_depth)s
            AND ifNull(a[2], 0) >= %(father_min_vaf)s * {_READS.format('a')}
            AND ifNull({father_quality}, %(father_min_quality)s) >= %(father_min_quality)s
        )
        OR (length(a) < 2 AND {father_has_alt})
    )"""


# A row's calls as ``_father_carries`` reads them.
_FATHER_CALLS = "`calls.sampleId`, `calls.gt`, `calls.ad`, `calls.metrics`, `calls.gq`, `calls.dp`"


def _cfdna_sample_calls(
    entries_table: str, row_filter: str, rules: CfdnaRecurrenceRules, params: dict[str, Any]
) -> str:
    """A subquery with one row per allele and per sample of ``params["carrier_ids"]`` whose
    call carries it, in the ``entries`` rows that ``row_filter`` keeps; it adds the
    thresholds of ``rules`` to ``params``.

    A call carries the allele when it has at least ``rules.min_alt_reads`` alt reads and
    ``rules.min_alt_fraction`` of the reads, or, without allele depths, an alt genotype. A
    per-sample cfDNA callset stores every low-level call, so a read or two that crossed over
    from another sample of the run does not count. Each row holds:

    - ``sample_vaf``: the call's alt reads over all its reads; NULL without allele depths;
    - ``explained``: whether the father of the call's family explains it. He is any sample
      of the family's row outside ``carrier_ids``, and explains the call when his own call
      of the allele is het or hom-alt by ``rules`` (``_father_carries``). His call in another
      representation of the allele (an MNV over it, or its SNVs) is not looked up.

    A family stored under more than one project gives one row.
    """
    params.update(
        {
            "min_alt_reads": int(rules.min_alt_reads),
            "min_alt_fraction": float(rules.min_alt_fraction),
            "maternal_vaf": float(rules.maternal_vaf_boundary),
        }
    )
    has_alt = clickhouse_genotype_condition("gt", ALT_CLASSES, param="gt_alt", params=params)
    father_carries = _father_carries(rules, params)
    call_vaf = (
        f"if(length(ad) >= 2 AND {_READS.format('ad')} > 0, "
        f"ifNull(ad[2], 0) / {_READS.format('ad')}, NULL)"
    )
    return f"""
        SELECT variantId, sample_id, any({call_vaf}) AS sample_vaf, max(father_explains) AS explained
        FROM (
            SELECT
                variantId,
                `calls.sampleId` AS row_samples,
                `calls.gt` AS row_gts,
                `calls.ad` AS row_ads,
                arrayExists(
                    (s, g, a, m, q, d) -> s NOT IN %(carrier_ids)s AND {father_carries},
                    {_FATHER_CALLS}
                ) AS father_explains
            FROM {entries_table}
            WHERE sign = 1 AND {row_filter}
        )
        ARRAY JOIN row_samples AS sample_id, row_gts AS gt, row_ads AS ad
        WHERE sample_id IN %(carrier_ids)s
          AND (
            (
              length(ad) >= 2
              AND ifNull(ad[2], 0) >= %(min_alt_reads)s
              AND ifNull(ad[2], 0) >= %(min_alt_fraction)s * {_READS.format('ad')}
            )
            OR (length(ad) < 2 AND {has_alt})
          )
        GROUP BY variantId, sample_id
    """


@dataclass(slots=True, frozen=True)
class CarrierCallRows:
    """The rows of a monogenic NIPT that a parent's allele can be read from
    (``_carrier_call_condition``): the plasma's call at ``maternal_vaf`` or more, where the
    mother may carry the allele, or an alt call of the father's. The maternal and recessive views
    read their alleles from these alone."""

    plasma_sample_id: str
    father_sample_id: str
    maternal_vaf: float


def _carrier_call_condition(rows: CarrierCallRows, params: dict[str, Any]) -> str:
    """The entry row (alias ``e``) holds a call of ``rows`` (``CarrierCallRows``): the plasma's
    with an alt fraction of ``rows.maternal_vaf`` or more over its own allele depths, or
    without allele depths; or the father's with an alt read or an alt genotype. Of a plasma
    full of low-level calls it leaves out the calls of neither parent, which the maternal list
    and the recessive pairing never read (``nipt_triage.mother_carries``).

    It keeps every row they can read a parent's allele from: the analysis reads the
    plasma's fraction over a split record's restored site depth, never less than its own
    allele depths (``nipt_service.restored_site_depths``), and a father's het or hom-alt class
    needs an alt read or an alt genotype (``nipt_service.derive_father_state``). A row whose
    father's call is read off another record (an MNV over SNVs) is read through that record,
    which holds his call."""
    params.update(
        {
            "carrier_plasma": rows.plasma_sample_id,
            "carrier_father": rows.father_sample_id,
            "carrier_maternal_vaf": float(rows.maternal_vaf),
        }
    )
    father_alt = clickhouse_genotype_condition("gt", ALT_CLASSES, param="carrier_father_gt_alt", params=params)
    reads = _READS.format("ad")
    return (
        "arrayExists((s, gt, ad) -> "
        "(s = %(carrier_plasma)s AND (length(ad) < 2 OR isNull(ad[2]) "
        f"OR ad[2] >= %(carrier_maternal_vaf)s * {reads})) "
        f"OR (s = %(carrier_father)s AND (ifNull(ad[2], 0) > 0 OR {father_alt})), "
        "e.calls.sampleId, e.calls.gt, e.calls.ad)"
    )


async def count_cfdna_recurrence(
    assembly_name: str,
    variant_ids: Sequence[str],
    *,
    carrier_samples: Collection[str],
    father_samples: Collection[str] = (),
    families: Collection[str],
    exclude_family_uuid: str,
    rules: CfdnaRecurrenceRules,
    project_ids: Collection[str] | None = None,
    chunk_size: int = 5_000,
) -> dict[str, CfdnaRecurrence]:
    """How each of ``variant_ids`` recurs in the ``carrier_samples`` outside the family
    (``CfdnaRecurrence``), and in how many other families one of ``father_samples`` carries it
    (``CfdnaRecurrence.fathers``).

    ``carrier_samples`` are sample IDs: the cfDNA samples of the family's assay;
    ``father_samples`` the fathers of the assay's families; ``families`` the UUIDs of the
    families that own those samples (``nipt_artifact_pg.sample_families``), the only families
    whose rows hold their calls: only their rows are read. When ``project_ids`` is given, the
    query also prunes ``SNV_INDEL/entries`` partitions on ``project_guid``: it names every
    partition those families' rows are in (``nipt_artifact_pg.sample_family_projects``), or the
    pruning would drop their calls. Coordinate-form ``variant_ids`` add ``(xpos, key)`` pruning
    to narrow granules and the recurrence projection.
    A family stored under more than one project counts once. Variants nobody else carries are
    not listed.
    """
    other_families = tuple(sorted(set(families) - {exclude_family_uuid}))
    if not assembly_name or not variant_ids or not carrier_samples or not other_families:
        return {}
    entries_table = _small_table_name(assembly_name, "entries")
    carrier_ids = tuple(sorted(carrier_samples))
    project_tuple = tuple(sorted({str(pid) for pid in (project_ids or ()) if str(pid)}))
    counts: dict[str, CfdnaRecurrence] = {}
    unique_ids = list(dict.fromkeys(str(value) for value in variant_ids if value))
    for offset in range(0, len(unique_ids), chunk_size):
        chunk = tuple(unique_ids[offset : offset + chunk_size])
        params: dict[str, Any] = {
            "variant_ids": chunk,
            "carrier_ids": carrier_ids,
            "families": other_families,
        }
        row_conditions = ["family_guid IN %(families)s"]
        if project_tuple:
            params["project_ids"] = project_tuple
            row_conditions.append("project_guid IN %(project_ids)s")
        xpos_keys = small_variant_xpos_keys(assembly_name, chunk)
        if xpos_keys:
            params["xpos_keys"] = xpos_keys
            row_conditions.append("(xpos, key) IN %(xpos_keys)s")
        row_conditions.append("variantId IN %(variant_ids)s")
        row_filter = " AND ".join(row_conditions)
        sample_calls = _cfdna_sample_calls(
            entries_table,
            row_filter,
            rules,
            params,
        )
        rows = await _execute_clickhouse(
            f"""
            SELECT
                variantId,
                count() AS carriers,
                countIf(isNotNull(sample_vaf) AND sample_vaf >= %(maternal_vaf)s) AS maternal,
                countIf(isNotNull(sample_vaf) AND sample_vaf < %(maternal_vaf)s AND explained)
                    AS paternal_low_vaf,
                countIf({_UNEXPLAINED_LOW_VAF}) AS unexplained_low_vaf,
                medianExactIf(sample_vaf, {_UNEXPLAINED_LOW_VAF}) AS unexplained_median_vaf
            FROM ({sample_calls})
            GROUP BY variantId
            """,
            params,
        )
        fathers = (
            await _count_other_fathers(entries_table, father_samples, rules, params, row_filter=row_filter)
            if father_samples
            else {}
        )
        for variant_id, carriers, maternal, paternal, unexplained, median_vaf in rows:
            median = float(median_vaf) if median_vaf is not None else None
            counts[str(variant_id)] = CfdnaRecurrence(
                carriers=int(carriers or 0),
                maternal=int(maternal or 0),
                paternal_low_vaf=int(paternal or 0),
                unexplained_low_vaf=int(unexplained or 0),
                unexplained_median_vaf=median if median is not None and not math.isnan(median) else None,
                fathers=fathers.pop(str(variant_id), 0),
            )
        counts.update({variant_id: CfdnaRecurrence(fathers=count) for variant_id, count in fathers.items()})
    return counts


async def _count_other_fathers(
    entries_table: str,
    father_samples: Collection[str],
    rules: CfdnaRecurrenceRules,
    params: dict[str, Any],
    *,
    row_filter: str = "family_guid IN %(families)s AND variantId IN %(variant_ids)s",
) -> dict[str, int]:
    """By variant ID, how many of the families ``params["families"]`` hold a call of one of
    ``father_samples`` that carries it (``_father_carries``), among ``params["variant_ids"]``;
    a variant no father there carries is not listed."""
    params = {**params, "father_ids": tuple(sorted(father_samples))}
    father_carries = _father_carries(rules, params)
    rows = await _execute_clickhouse(
        f"""
        SELECT variantId, uniqExact(family_guid)
        FROM {entries_table}
        WHERE sign = 1
          AND {row_filter}
          AND arrayExists((s, g, a, m, q, d) -> s IN %(father_ids)s AND {father_carries}, {_FATHER_CALLS})
        GROUP BY variantId
        """,
        params,
    )
    return {str(variant_id): int(count or 0) for variant_id, count in rows}


async def fetch_recurrent_artifact_candidates(
    assembly_name: str,
    *,
    clinvar_coga: ClinvarCogaRead,
    carrier_samples: Collection[str],
    families: Collection[str],
    rules: CfdnaRecurrenceRules,
    min_unexplained_samples: int,
    project_ids: Collection[str] | None = None,
    limit: int = 100_000,
) -> list[tuple[str, int]]:
    """The alleles that are an unexplained low-VAF call in at least
    ``min_unexplained_samples`` of ``carrier_samples``, the artifact list's auto-seed
    candidates, as ``(variant_id, unexplained_samples)`` pairs, most recurrent first.

    ``carrier_samples`` are the cfDNA samples of an assay; every family's calls count, read in
    the rows of ``families``, the UUIDs of the families that own those samples
    (``nipt_artifact_pg.sample_families``), the only rows that hold their calls, pruned on the
    partitions ``project_ids`` names as ``count_cfdna_recurrence`` prunes them.
    Each call is read by ``rules`` as ``_cfdna_sample_calls`` reads it, and only a call
    below the maternal boundary that its family's father does not explain counts
    (``CfdnaRecurrence.unexplained_low_vaf``). A maternal het or the fetus's paternal
    allele is no sign of an artefact, and a polymorphism of 1 to 5% is one in many plasmas, so a
    count of every carrier would reach any threshold as the database grows and list the
    paternal sites the fetal fraction is read from.

    Never listed, whatever its count:

    - a variant flagged at import as more than 5% frequent in gnomAD or TopMed
      (``is_gnomad_gt_5_percent``);
    - a variant whose ClinVar classification in CoGA's release (``clinvar_coga``) is
      pathogenic or likely pathogenic (``clinvar_strictly_pathogenic``: P and LP, never a
      conflicting record; ``_clinvar_protected``). A familial founder variant recurs in a
      disease-focused panel below 5%, and is the last thing an artifact list may hold.
    """
    if not assembly_name or min_unexplained_samples < 1 or not carrier_samples or not families:
        return []
    project_tuple = tuple(sorted({str(pid) for pid in (project_ids or ()) if str(pid)}))
    params: dict[str, Any] = {
        "carrier_ids": tuple(sorted(carrier_samples)),
        "families": tuple(sorted(families)),
        "min_samples": int(min_unexplained_samples),
        "limit": int(limit),
    }
    row_conditions = [
        "family_guid IN %(families)s",
        "NOT is_gnomad_gt_5_percent",
        "arrayExists(s -> s IN %(carrier_ids)s, `calls.sampleId`)",
    ]
    if project_tuple:
        params["project_ids"] = project_tuple
        row_conditions.insert(1, "project_guid IN %(project_ids)s")
    sample_calls = _cfdna_sample_calls(
        _small_table_name(assembly_name, "entries"),
        " AND ".join(row_conditions),
        rules,
        params,
    )
    rows = await _execute_clickhouse(
        f"""
        SELECT variantId, countIf({_UNEXPLAINED_LOW_VAF}) AS unexplained
        FROM ({sample_calls})
        GROUP BY variantId
        HAVING unexplained >= %(min_samples)s
        ORDER BY unexplained DESC, variantId
        LIMIT %(limit)s
        """,
        params,
    )
    # Each candidate's ClinVar, read in CoGA's release by the Python reading rather than a second
    # copy of it in SQL.
    variant_ids = [str(variant_id) for variant_id, _count in rows]
    protected = await _clinvar_protected(clinvar_coga, variant_ids)
    return [
        (str(variant_id), int(unexplained or 0))
        for variant_id, unexplained in rows
        if str(variant_id) not in protected
    ]


async def _clinvar_protected(read: ClinvarCogaRead, variant_ids: Sequence[str]) -> set[str]:
    """The variants of ``variant_ids`` that ClinVar calls pathogenic or likely pathogenic
    (``clinvar_strictly_pathogenic``): their classification in CoGA's release ``read``; a
    variant the release does not hold has none."""
    coga = await clinvar_coga_by_variant_id(read, variant_ids)
    return {
        variant_id
        for variant_id in variant_ids
        if clinvar_strictly_pathogenic([clinvar_classification(coga.get(variant_id))])
    }


async def count_other_cfdna_samples(
    assembly_name: str,
    *,
    carrier_samples: Collection[str],
    exclude_family_uuid: str,
) -> int:
    """How many of ``carrier_samples`` outside the family have a call on the assembly: the
    samples ``count_cfdna_recurrence`` reads, whether or not they cover a given site."""
    if not assembly_name or not carrier_samples:
        return 0
    rows = await _execute_clickhouse(
        f"""
        SELECT uniqExact(sample_id)
        FROM {_small_table_name(assembly_name, 'family_sample_variant_summary')}
        WHERE sample_id IN %(carrier_ids)s
          AND family_guid != %(family_guid)s
          AND non_ref_count > 0
        """,
        {"carrier_ids": tuple(sorted(carrier_samples)), "family_guid": exclude_family_uuid},
    )
    return int(rows[0][0] or 0) if rows else 0


async def fetch_artifact_protection_flags(
    assembly_name: str,
    variant_ids: Sequence[str],
    *,
    clinvar_coga: ClinvarCogaRead,
    common_af: float = 0.05,
    chunk_size: int = 5_000,
) -> dict[str, str]:
    """The variants of ``variant_ids`` an artifact list may never hold, with the reason:
    ``clinvar`` (ClinVar calls it (likely) pathogenic in CoGA's release: ``_clinvar_protected``)
    or ``common`` (a gnomAD or TopMed frequency above ``common_af`` in any of its annotations on
    the assembly, the auto-seed's ``is_gnomad_gt_5_percent``). A variant no family on the
    assembly carries has no annotation here: it is listed unless CoGA's release holds it
    (likely) pathogenic."""
    if not assembly_name or not variant_ids:
        return {}
    population_afs = await _pooled_population_afs(assembly_name, variant_ids, chunk_size=chunk_size)
    protected = await _clinvar_protected(clinvar_coga, [str(value) for value in variant_ids])
    flags: dict[str, str] = {variant_id: "clinvar" for variant_id in protected}
    for variant_id, population_af in population_afs.items():
        if variant_id not in flags and population_af > common_af:
            flags[variant_id] = "common"
    return flags


async def _pooled_population_afs(
    assembly_name: str,
    variant_ids: Sequence[str],
    *,
    chunk_size: int = 5_000,
) -> dict[str, float]:
    """Each of ``variant_ids``' highest population frequency over all its annotations on the
    assembly (gnomAD, its exomes, genomes and popmax, TopMed; 0 without one), from
    ``variants/annotation_index``: every annotation version and annotation set, of whichever
    family's import. A variant no family on the assembly carries has none and is left out.

    The index is read by its sort key, at the chromosomes and positions where these ids can
    be stored (``small_variant_loci``), and the rows of these ids are kept there: the rows
    a read of the whole index by id keeps, without reading every variant of the cohort."""
    pooled: dict[str, float] = {}
    unique_ids = list(dict.fromkeys(str(value) for value in variant_ids if value))
    annotation_index = _small_table_name(assembly_name, "variants/annotation_index")
    for offset in range(0, len(unique_ids), chunk_size):
        chunk = unique_ids[offset : offset + chunk_size]
        loci = sorted({locus for variant_id in chunk for locus in small_variant_loci(variant_id)})
        if not loci:
            continue
        rows = await _execute_clickhouse(
            f"""
            SELECT
                variantId,
                max(greatest(
                    ifNull(max_gnomad_af, 0), ifNull(max_gnomad_exomes_af, 0),
                    ifNull(max_gnomad_genomes_af, 0), ifNull(max_gnomad_popmax_af, 0),
                    ifNull(max_topmed_af, 0)
                )) AS population_af
            FROM {annotation_index}
            WHERE (chrom, pos) IN %(loci)s
              AND variantId IN %(variant_ids)s
            GROUP BY variantId
            """,
            {"loci": tuple(loci), "variant_ids": tuple(chunk)},
        )
        for variant_id, population_af in rows:
            pooled[str(variant_id)] = float(population_af or 0)
    return pooled
