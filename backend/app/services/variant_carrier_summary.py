"""The cohort's carriers of each small variant, kept as the families' variants are written.

The Variant Explorer counts, for each variant, the samples and families that carry it in the
projects a user may read. Counting them from ``entries`` on each page grouped every carrier of
every family at once: from about 20 M rows (three or four whole-genome families) a page passed
the 110 s query limit (docs/clickhouse-scale-benchmark.md). This summary holds those counts per
variant, so a page reads one row per variant and project set instead of one per family.

**What a family adds.** A family's *contribution* is read from its ``entries`` rows under one of
its projects (every write of its variants writes under each project it is linked to, so each
copy holds the same rows): for each variant, the members it shows (its active members, as the
family page and the explorer read them) that carry it, each row of the variant split by the
*class* of the row: its annotation set, its rsID, its gene symbols and whether its callset is
imputed. The explorer's filters read these columns on each row, so a filter keeps or drops a
class whole.

* A variant whose rows in the family share one class (nearly every variant) adds one
  *aggregate row*: one family, its carriers, heterozygous and homozygous carriers, deduplicated
  over the family's rows (two callsets of the same calls count each person once). Aggregate
  rows of the same variant, project set and class are summed over the families.
* A variant whose rows in the family fall in several classes (two callsets annotated apart, a
  called and an imputed callset), or that a person carries whom another family shows too (a
  member of two families), adds one *carrier row* per class and carrier, named by family and
  person. A page counts each person once over the classes and families its filters keep.

**A carrier is a person.** Two samples linked as the same individual (a person sampled twice,
``same_individual``) are one carrier, named by the first of their sample IDs over the links of
every family of the assembly: within a family, and across the families that show either sample.
A person is a homozygous carrier when any of their calls of the variant is homozygous, and a
heterozygous one otherwise: each person counts once in the heterozygous or the homozygous
carriers, which add up to the carriers, also when two samples of the person or two callsets were
called apart (``0/1`` and ``1/1``).

**One table.** ``<assembly>/SNV_INDEL/carriers`` (a SummingMergeTree, sorted by ``xpos, key``)
holds both kinds, and a *marker* row per family (``xpos = key = 0``) whose ``applied`` column
says which generation of the family's contribution the table holds. A contribution and its
marker are written to a staging table, merged into one part and attached in one step
(``ATTACH PARTITION … FROM``), so the table holds a family's contribution and its marker
together or neither. Taking a contribution out writes the same rows negated, with the marker
at -1: the rows cancel, and merges drop the rows that sum to zero. ``carrier_generations``
holds what each generation was computed from: the family's projects, the samples it showed and
the persons they are, the project whose copy was read and the family's data version.

**Who keeps it.** Every writer of a family's ``entries`` rows takes the family's contribution
out before its first write (:func:`detach_family_variant_carriers`), under the family's write
lock, recomputing it from the rows it was computed from: the data version proves they have not
changed. The reconciler (:func:`reconcile_variant_carriers`) adds the contribution of every
family whose rows, members, same-individual links or projects differ from what the table holds,
under the family's write lock; the variant-carrier worker runs it every few seconds where the
imports run. Both it and the explorer read what they compare again only when its fingerprint
moved (``variant_carrier_state``). A family that a writer holds (an import in progress) waits
for it, and the explorer names the families its page leaves out or counts as before
(``pending``). A contribution that cannot be taken out exactly (rows changed while it was in)
empties the whole table, after which the reconciler adds every family again.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Collection, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
import logging
import re
import secrets
import time
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.clickhouse import execute_clickhouse
from ..core.coga_logging import describe_error, error_text
from ..core.config import settings
from ..core.postgres import get_postgres_sessionmaker
from .clickhouse_variant_ids import _require_clickhouse_identifier, _small_table_name
from .family_variant_write_lock import SMALL_VARIANTS, family_variant_lock_key
from .genotypes import ALT_CLASSES, HOM_ALT, clickhouse_genotype_condition
from .variant_carrier_state import (
    CARRIERS_SUFFIX,
    DATA_VERSION_NEVER_WRITTEN,
    GENERATIONS_SUFFIX,
    CarrierComparison,
    CarrierSummaryInconsistent,
    FamilyCarrierState,
    Generation,
    applied_contributions,
    applied_generations,
    carriers_table,
    cohort_comparison,
    family_comparison,
    family_states,
    generations_table,
)
from .worker_tasks import stop_worker

logger = logging.getLogger(__name__)

# A staging table's name: ``<dataset>/SNV_INDEL/carriers_stage/<unix seconds>-<hex>``.
_STAGE_SUFFIX = "carriers_stage"
_STAGE_NAME = re.compile(r"^(?P<dataset>[A-Za-z0-9._-]+)/SNV_INDEL/carriers_stage/(?P<created>\d+)-[0-9a-f]+$")
# A staging table older than this belongs to a write that stopped: dropped by the worker.
_STAGE_MAX_AGE_SECONDS = 3600

# How a contribution is read and written: in small blocks (the arrays of calls make a block of
# a whole-genome family's rows large), aggregated in the order ``entries`` is sorted in.
_CONTRIBUTION_SETTINGS = (
    "optimize_aggregation_in_order = 1, max_block_size = 8192, "
    "min_insert_block_size_rows = 262144, min_insert_block_size_bytes = 268435456"
)

# The columns of a row of the table, in order.
CARRIER_COLUMNS: tuple[str, ...] = (
    "xpos",
    "key",
    "family_guid",
    "sample_id",
    "projects",
    "annotationSetHash",
    "rsid",
    "gene_symbols",
    "imputed",
    "generation",
    "variantId",
    "chrom",
    "pos",
    "ref",
    "alt",
    "allele_keys",
    "families",
    "samples",
    "het",
    "hom",
    "applied",
)

# SQL aggregation expressions over ``SNV_INDEL/carriers`` (alias ``e``), grouped by ``(e.xpos, e.key)``.
# Aggregate rows (empty ``family_guid``) sum directly; carrier rows are netted per (family, person)
# so cancellations from detached contributions and multi-class/multi-family overlaps count each
# person once.
_CARRIER_ROW = "e.family_guid != ''"


def _netted_carrier_field(field: int) -> str:
    return (
        "arrayReduce('sumMap', arrayMap(t -> [concat(t.1, '\\t', t.2)], carrier_list), "
        f"arrayMap(t -> [toInt64(t.{field})], carrier_list))"
    )


def _named_carrier_parts(part: int, netted: str) -> str:
    return (
        f"arrayMap(token -> splitByChar('\\t', token)[{part}], "
        f"arrayFilter((token, n) -> n > 0, ({netted}).1, ({netted}).2))"
    )


def _distinct_carrier_part(part: int, netted: str) -> str:
    return f"length(arrayDistinct({_named_carrier_parts(part, netted)}))"


_HET_ONLY_CARRIER_PERSONS = (
    f"length(arrayDistinct(arrayFilter(person -> NOT has({_named_carrier_parts(2, _netted_carrier_field(5))}, person), "
    f"{_named_carrier_parts(2, _netted_carrier_field(4))})))"
)

VARIANT_CARRIER_COUNTS_SQL = (
    "groupArrayIf((e.family_guid, e.sample_id, e.samples, e.het, e.hom), "
    f"{_CARRIER_ROW}) AS carrier_list, "
    f"{_netted_carrier_field(3)} AS carrier_rows, "
    f"sumIf(e.families, NOT {_CARRIER_ROW}) + {_distinct_carrier_part(1, 'carrier_rows')} AS families, "
    f"sumIf(e.hom, NOT {_CARRIER_ROW}) + {_distinct_carrier_part(2, _netted_carrier_field(5))} AS hom_samples, "
    f"sumIf(e.het, NOT {_CARRIER_ROW}) + {_HET_ONLY_CARRIER_PERSONS} AS het_samples, "
    f"sumIf(e.samples, NOT {_CARRIER_ROW}) + {_distinct_carrier_part(2, 'carrier_rows')} AS total_samples"
)


def carriers_table_ddl(database: str, dataset: str) -> str:
    """The ``carriers`` table of one assembly (``ensure_clickhouse_variant_tables``).

    The sort key is the row's identity: the variant (``xpos, key``), the family and sample of
    a carrier row (empty in an aggregate row), the family's projects, the row's class, and the
    generation of a marker row (0 in a variant row). Rows of one identity are summed; the
    variant columns after it are the same in every row of a variant."""
    return f"""
        CREATE TABLE IF NOT EXISTS {database}.`{dataset}/SNV_INDEL/{CARRIERS_SUFFIX}`
        (
            `xpos` UInt64,
            `key` UInt64,
            `family_guid` String,
            `sample_id` String,
            `projects` Array(LowCardinality(String)),
            `annotationSetHash` UInt64,
            `rsid` String,
            `gene_symbols` Array(String),
            `imputed` Bool,
            `generation` UInt64,
            `variantId` String,
            `chrom` LowCardinality(String),
            `pos` UInt32,
            `ref` String,
            `alt` String,
            `allele_keys` Array(UInt64),
            `families` Int32,
            `samples` Int32,
            `het` Int32,
            `hom` Int32,
            `applied` Int32,
            INDEX idx_carriers_key key TYPE bloom_filter(0.01) GRANULARITY 4,
            INDEX idx_carriers_variant variantId TYPE bloom_filter(0.01) GRANULARITY 4
        )
        ENGINE = SummingMergeTree((families, samples, het, hom, applied))
        ORDER BY (xpos, key, family_guid, sample_id, projects, annotationSetHash, rsid,
                  gene_symbols, imputed, generation)
        """


def carrier_generations_table_ddl(database: str, dataset: str) -> str:
    """The ``carrier_generations`` table: what each generation of a family's contribution was
    computed from. A row of an empty ``family_guid`` asks for the summary to be emptied
    (:func:`_request_rebuild`)."""
    return f"""
        CREATE TABLE IF NOT EXISTS {database}.`{dataset}/SNV_INDEL/{GENERATIONS_SUFFIX}`
        (
            `family_guid` String,
            `generation` UInt64,
            `projects` Array(String),
            `shown_samples` Array(String),
            `shared_samples` Array(String),
            `person_samples` Array(String),
            `person_keys` Array(String),
            `source_project` String,
            `data_version` String,
            `created_at` DateTime64(3) DEFAULT now64(3)
        )
        ENGINE = ReplacingMergeTree
        ORDER BY (family_guid, generation)
        """


@dataclass(slots=True)
class CarrierSummaryStatus:
    """The outcome of a reconciliation: the families whose contribution it brought up to date,
    and those it left as they were, held by a writer or past its time."""

    refreshed: list[str] = field(default_factory=list)
    pending: list[str] = field(default_factory=list)
    emptied: bool = False


# --------------------------------------------------------------------------- #
# A family's contribution                                                     #
# --------------------------------------------------------------------------- #


def _contribution_insert(
    assembly_name: str, stage: str, generation: Generation, *, family_uuid: str, sign: int
) -> tuple[str, dict[str, Any]]:
    """The ``INSERT … SELECT`` writing the family's contribution of ``generation``, times
    ``sign``, with its marker, into the staging table ``stage``.

    Its rows are read from the family's rows under ``generation.source_project`` (``FINAL``:
    the rows a merge leaves, whatever has merged yet), each call of a member the family shows
    (``shown_samples``) with an ALT allele a carrier, a ``1/1`` or haploid ``1`` homozygous
    and every other carrier heterozygous, by the one genotype classification
    (``genotypes``). A carrier is counted by the person it is (``persons``): two samples of one
    person carrying a variant are one carrier, homozygous when either call is and heterozygous
    otherwise, so a person counts once in the heterozygous or the homozygous carriers, in an
    aggregate row and in a carrier row alike. A variant's rows are grouped in the order
    ``entries`` holds them, so the query keeps one variant at a time."""
    from .variant_query_common import IMPUTED_SMALL_VARIANT_SOURCES

    params: dict[str, Any] = {
        "family": family_uuid,
        "source_project": generation.source_project,
        "shown": list(generation.state.shown_samples),
        "shared": list(generation.state.shared_samples),
        "projects": list(generation.state.projects),
        "sign": int(sign),
        "generation": int(generation.generation),
        "imputed_sources": tuple(IMPUTED_SMALL_VARIANT_SOURCES),
    }
    carrier = clickhouse_genotype_condition("g", ALT_CLASSES, param="carrier_alt", params=params)
    hom = clickhouse_genotype_condition("g", {HOM_ALT}, param="carrier_hom", params=params)
    shown = "has(%(shown)s, s)"
    # A carrier by the person it is: a sample linked as the same individual as another counts
    # under its person's first sample ID, as every family of the assembly counts that person.
    as_person = "s"
    if generation.state.persons:
        params["person_samples"] = [sample for sample, _ in generation.state.persons]
        params["person_keys"] = [person for _, person in generation.state.persons]
        as_person = "transform(s, %(person_samples)s, %(person_keys)s, s)"
    calls = "e.`calls.sampleId`, e.`calls.gt`"
    columns = ", ".join(f"`{column}`" for column in CARRIER_COLUMNS)
    entries = _small_table_name(assembly_name, "entries")
    # One output tuple per row written: (family, sample, annotation set, rsID, gene symbols,
    # imputed, families, carriers, het, hom). An aggregate row for a variant of one class that
    # no sample another family shows carries; a carrier row per class and carrier otherwise.
    # A person is homozygous when any of their calls of the variant over the rows counted is,
    # and heterozygous otherwise: one person, one of the two (a person sampled twice with a 0/1
    # and a 1/1 call is a homozygous carrier), so the heterozygous and homozygous carriers add up
    # to the carriers.
    aggregate = (
        "[tuple('', '', classes[1].1, classes[1].2, classes[1].3, classes[1].4, %(sign)s, "
        "%(sign)s * length(arrayDistinct(arrayFlatten(row_carriers))), "
        "%(sign)s * length(arrayDistinct(arrayFilter(p -> NOT has(arrayFlatten(row_homs), p), "
        "arrayFlatten(row_hets)))), "
        "%(sign)s * length(arrayDistinct(arrayFlatten(row_homs))))]"
    )

    def of_class(rows: str) -> str:
        return f"arrayFlatten(arrayFilter((x, k) -> k = cl, {rows}, row_classes))"

    per_carrier = (
        "arrayFlatten(arrayMap(cl -> arrayMap(s -> tuple(%(family)s, s, cl.1, cl.2, cl.3, cl.4, "
        f"0, %(sign)s, %(sign)s * (has({of_class('row_hets')}, s) AND NOT has({of_class('row_homs')}, s)), "
        f"%(sign)s * has({of_class('row_homs')}, s)), "
        f"arraySort(arrayDistinct({of_class('row_carriers')}))), classes))"
    )
    query = f"""
        INSERT INTO {stage} ({columns})
        SELECT xpos, key, out.1, out.2, %(projects)s, out.3, out.4, out.5, out.6, toUInt64(0),
               variantId, chrom, pos, ref, alt, allele_keys,
               toInt32(out.7), toInt32(out.8), toInt32(out.9), toInt32(out.10), toInt32(0)
        FROM (
            SELECT
                xpos,
                key,
                min(variantId) AS variantId,
                min(chrom) AS chrom,
                min(pos) AS pos,
                min(ref) AS ref,
                min(alt) AS alt,
                any(allele_keys) AS allele_keys,
                groupArray(tuple(annotationSetHash, rsid, gene_symbols, imputed)) AS row_classes,
                groupArray(carriers) AS row_carriers,
                groupArray(hets) AS row_hets,
                groupArray(homs) AS row_homs,
                arraySort(arrayDistinct(row_classes)) AS classes,
                if(length(classes) = 1 AND NOT hasAny(arrayFlatten(row_carriers), %(shared)s),
                   {aggregate}, {per_carrier}) AS outs
            FROM (
                SELECT
                    e.xpos AS xpos,
                    e.key AS key,
                    e.annotationSetHash AS annotationSetHash,
                    ifNull(e.rsid, '') AS rsid,
                    arraySort(e.gene_symbols) AS gene_symbols,
                    lowerUTF8(e.source) IN %(imputed_sources)s AS imputed,
                    e.variantId AS variantId,
                    e.chrom AS chrom,
                    e.pos AS pos,
                    e.ref AS ref,
                    e.alt AS alt,
                    e.allele_keys AS allele_keys,
                    arrayMap(s -> {as_person}, arrayFilter((s, g) -> {carrier} AND {shown}, {calls})) AS carriers,
                    arrayMap(s -> {as_person}, arrayFilter((s, g) -> {carrier} AND NOT {hom} AND {shown}, {calls})) AS hets,
                    arrayMap(s -> {as_person}, arrayFilter((s, g) -> {hom} AND {shown}, {calls})) AS homs
                FROM {entries} AS e FINAL
                WHERE e.project_guid = %(source_project)s
                  AND e.family_guid = %(family)s
                  AND e.sign = 1
            )
            WHERE notEmpty(carriers)
            GROUP BY xpos, key
        )
        ARRAY JOIN outs AS out
        UNION ALL
        SELECT toUInt64(0), toUInt64(0), %(family)s, '', CAST([] AS Array(String)), toUInt64(0), '',
               CAST([] AS Array(String)), false, toUInt64(%(generation)s), '', '', toUInt32(0), '', '',
               CAST([] AS Array(UInt64)),
               toInt32(0), toInt32(0), toInt32(0), toInt32(0), toInt32(%(sign)s)
        SETTINGS {_CONTRIBUTION_SETTINGS}
    """
    if not generation.source_project:
        # A family without rows under any of its projects contributes its marker alone.
        query = f"""
            INSERT INTO {stage} ({columns})
            SELECT toUInt64(0), toUInt64(0), %(family)s, '', CAST([] AS Array(String)), toUInt64(0), '',
                   CAST([] AS Array(String)), false, toUInt64(%(generation)s), '', '', toUInt32(0), '', '',
                   CAST([] AS Array(UInt64)),
                   toInt32(0), toInt32(0), toInt32(0), toInt32(0), toInt32(%(sign)s)
        """
    return query, params


def _stage_name(assembly_name: str) -> str:
    dataset = _require_clickhouse_identifier(assembly_name)
    return f"{settings.clickhouse_database}.`{dataset}/SNV_INDEL/{_STAGE_SUFFIX}/{int(time.time())}-{secrets.token_hex(6)}`"


async def _write_contribution(
    assembly_name: str, family_uuid: str, generation: Generation, *, sign: int
) -> None:
    """Add (``sign`` 1) or take out (``sign`` -1) the family's contribution of ``generation``,
    with its marker, in one step, or raise having changed nothing.

    The rows go to a staging table of the summary's structure, which is merged into one part,
    checked to hold the marker once, and attached to the summary (``ATTACH PARTITION … FROM``,
    one part, so all of it or nothing). No statement is retried: a retried insert could write
    its rows twice. When the attach itself fails, the markers tell whether it took effect."""
    carriers = carriers_table(assembly_name)
    stage = _stage_name(assembly_name)
    await execute_clickhouse(f"CREATE TABLE {stage} AS {carriers}", retry=False)
    try:
        query, params = _contribution_insert(assembly_name, stage, generation, family_uuid=family_uuid, sign=sign)
        await execute_clickhouse(query, params, retry=False)
        await execute_clickhouse(f"OPTIMIZE TABLE {stage} FINAL", retry=False)
        checks = await execute_clickhouse(
            f"""
            SELECT
                (SELECT count() FROM system.parts
                 WHERE database = %(database)s AND table = %(table)s AND active) AS parts,
                (SELECT countIf(c.key = 0) FROM {stage} AS c) AS markers,
                (SELECT sumIf(c.applied, c.key = 0) FROM {stage} AS c) AS applied
            """,
            {"database": settings.clickhouse_database, "table": stage.split("`")[1]},
        )
        parts, markers, applied = (int(value) for value in checks[0])
        if parts != 1 or markers != 1 or applied != sign:
            raise CarrierSummaryInconsistent(
                f"staging of family {family_uuid}: {parts} parts, {markers} markers summing to {applied}"
            )
        expected = 1 if sign > 0 else 0
        try:
            await execute_clickhouse(f"ALTER TABLE {carriers} ATTACH PARTITION tuple() FROM {stage}", retry=False)
        except Exception:
            # Whether it took effect is in the markers: the part holds the marker.
            net = (await applied_generations(assembly_name, [family_uuid])).get(family_uuid, {})
            if net.get(generation.generation, 0) != expected:
                raise
    finally:
        # SYNC: without it the database keeps a dropped table's parts on disk for eight
        # minutes, so writes failing on a full disk would keep it full.
        try:
            await execute_clickhouse(f"DROP TABLE IF EXISTS {stage} SYNC", retry=False)
        except Exception as exc:  # noqa: BLE001 - a staging table left over is dropped later
            logger.warning("Could not drop a carrier staging table: %s", describe_error(exc))


async def _source_project(assembly_name: str, family_uuid: str, projects: Sequence[str]) -> str:
    """The first of ``projects`` (in sorted order) under which the family has rows, or ''."""
    if not projects:
        return ""
    rows = await execute_clickhouse(
        f"""
        SELECT min(project_guid)
        FROM (
            SELECT project_guid
            FROM {_small_table_name(assembly_name, 'entries')}
            WHERE project_guid IN %(projects)s AND family_guid = %(family)s AND sign = 1
            LIMIT 1 BY project_guid
        )
        HAVING count() > 0
        """,
        {"projects": tuple(projects), "family": family_uuid},
    )
    return str(rows[0][0]) if rows else ""


async def _attach(
    assembly_name: str, family_uuid: str, state: FamilyCarrierState
) -> Generation:
    """Add the family's contribution of ``state`` (the table holds none of it)."""
    generation = Generation(
        generation=secrets.randbits(63) or 1,
        state=state,
        source_project=await _source_project(assembly_name, family_uuid, state.projects),
    )
    await execute_clickhouse(
        f"INSERT INTO {generations_table(assembly_name)} "
        "(family_guid, generation, projects, shown_samples, shared_samples, person_samples, person_keys, "
        "source_project, data_version) VALUES",
        [
            (
                family_uuid,
                generation.generation,
                list(state.projects),
                list(state.shown_samples),
                list(state.shared_samples),
                [sample for sample, _ in state.persons],
                [person for _, person in state.persons],
                generation.source_project,
                state.data_version,
            )
        ],
    )
    await _write_contribution(assembly_name, family_uuid, generation, sign=1)
    # The records of the generations the table no longer holds (asynchronous mutation:
    # readers already select by max(generation), so blocking on mutations_sync is unnecessary).
    await execute_clickhouse(
        f"ALTER TABLE {generations_table(assembly_name)} DELETE "
        "WHERE family_guid = %(family)s AND generation != %(generation)s",
        {"family": family_uuid, "generation": generation.generation},
    )
    return generation


async def _detach(assembly_name: str, family_uuid: str, applied: Generation, data_version: str) -> None:
    """Take the family's contribution ``applied`` out, recomputed from the rows it was
    computed from: ``data_version`` is the family's now, which must be the one it was computed
    at, or the rows changed while it was in (:class:`CarrierSummaryInconsistent`)."""
    if data_version != applied.state.data_version:
        raise CarrierSummaryInconsistent(
            f"family {family_uuid}: rows changed while its contribution was in "
            f"({applied.state.data_version} then, {data_version} now)"
        )
    await _write_contribution(assembly_name, family_uuid, applied, sign=-1)


# --------------------------------------------------------------------------- #
# Locks                                                                       #
# --------------------------------------------------------------------------- #


def _summary_lock_key(assembly_name: str) -> str:
    return f"variant-carriers:{_require_clickhouse_identifier(assembly_name)}"


@asynccontextmanager
async def _summary_session(
    assembly_name: str, *, exclusive: bool = False, wait: bool = True
) -> AsyncIterator[tuple[AsyncSession, bool]]:
    """A Postgres transaction holding the summary's lock: shared by every change of one
    family's contribution, exclusive while the summary is emptied. Yields the session and
    whether the lock was granted (always, when ``wait``)."""
    sessionmaker = get_postgres_sessionmaker()
    async with sessionmaker() as session:
        async with session.begin():
            key = _summary_lock_key(assembly_name)
            if exclusive:
                function = "pg_advisory_xact_lock" if wait else "pg_try_advisory_xact_lock"
            else:
                function = "pg_advisory_xact_lock_shared" if wait else "pg_try_advisory_xact_lock_shared"
            result = await session.execute(text(f"SELECT {function}(hashtext(:k))"), {"k": key})
            granted = True if wait else bool(result.scalar_one())
            yield session, granted


async def _try_lock_family(session: AsyncSession, family_uuid: str) -> bool:
    """The family's small-variant write lock for the session's transaction, if no writer
    holds it (``family_variant_write_lock``)."""
    result = await session.execute(
        text("SELECT pg_try_advisory_xact_lock(hashtext(:k))"),
        {"k": family_variant_lock_key(family_uuid, SMALL_VARIANTS)},
    )
    return bool(result.scalar_one())


# --------------------------------------------------------------------------- #
# Emptying the summary                                                        #
# --------------------------------------------------------------------------- #


async def _request_rebuild(assembly_name: str, reason: str) -> None:
    """Ask for the summary to be emptied, so the reconciler adds every family again: a
    contribution that cannot be taken out exactly leaves its rows in the sums."""
    logger.error("The variant carrier summary of %s is emptied and rebuilt: %s", assembly_name, reason)
    await execute_clickhouse(
        f"INSERT INTO {generations_table(assembly_name)} "
        "(family_guid, generation, projects, shown_samples, shared_samples, source_project, data_version) VALUES",
        [("", secrets.randbits(63), [], [], [], "", "")],
    )


async def _empty_summary(assembly_name: str) -> bool:
    """Empty the summary and its records, under the summary's exclusive lock; False when a
    change of a family's contribution holds the lock shared (tried again next round)."""
    async with _summary_session(assembly_name, exclusive=True, wait=False) as (_session, granted):
        if not granted:
            return False
        await execute_clickhouse(f"TRUNCATE TABLE {carriers_table(assembly_name)}")
        await execute_clickhouse(f"TRUNCATE TABLE {generations_table(assembly_name)}")
    return True


# --------------------------------------------------------------------------- #
# The writers' hook                                                           #
# --------------------------------------------------------------------------- #


async def detach_family_variant_carriers(assembly_name: str, family_uuid: str) -> None:
    """Take the family's contribution out of the summary before its ``entries`` rows change.

    Every writer of a family's ``entries`` rows calls it before its first write, holding the
    family's small-variant write lock (``lock_family_variant_writes``), so the rows the
    contribution was computed from are still there. Calling it again is cheap: a family whose
    contribution is out reads one marker query. The reconciler adds the contribution again
    once the writer has let go of the family.

    It never stops the write: when the contribution cannot be taken out exactly, the summary
    is emptied and rebuilt (:func:`_request_rebuild`), and a failure is logged."""
    from .clickhouse_variant_storage import (
        ensure_clickhouse_variant_tables,
        get_family_small_variant_written_version,
    )

    try:
        await ensure_clickhouse_variant_tables(assembly_name)
        if not await applied_generations(assembly_name, [family_uuid]):
            return
        async with _summary_session(assembly_name):
            applied = (await applied_contributions(assembly_name, [family_uuid])).get(family_uuid)
            if applied is None:
                return
            version = await get_family_small_variant_written_version(assembly_name, family_uuid)
            await _detach(assembly_name, family_uuid, applied, version)
    except CarrierSummaryInconsistent as exc:
        try:
            await _request_rebuild(assembly_name, f"family {family_uuid}: {describe_error(exc)}")
        except Exception as request_exc:  # noqa: BLE001 - logged; the write goes on
            logger.error(
                "Could not ask for the variant carrier summary to be rebuilt: %s", describe_error(request_exc)
            )
    except Exception as exc:  # noqa: BLE001 - transient errors retry per family, never truncate the cohort
        logger.warning(
            "Transient failure detaching carrier contribution for family %s (%s); reconciler will retry",
            family_uuid,
            describe_error(exc),
        )


# --------------------------------------------------------------------------- #
# Reconciliation                                                              #
# --------------------------------------------------------------------------- #


def _stale(desired: FamilyCarrierState | None, applied: Generation | None) -> bool:
    """Whether the table's contribution of a family differs from what it should hold: none
    for a family not on the assembly or never written, the family's present state else."""
    if desired is None:
        return applied is not None
    if applied is None:
        return desired.data_version != DATA_VERSION_NEVER_WRITTEN
    return applied.state != desired


async def _compare(
    assembly_id: str, assembly_name: str, family_uuids: Collection[str] | None
) -> CarrierComparison:
    """The comparison of every family of the assembly (kept while its fingerprint holds), or of
    ``family_uuids`` alone, read in a session of its own."""
    async with get_postgres_sessionmaker()() as session:
        if family_uuids is None:
            return await cohort_comparison(session, assembly_id, assembly_name)
        return await family_comparison(session, assembly_id, assembly_name, family_uuids)


async def pending_variant_carrier_families(
    session: AsyncSession, assembly_id: str, assembly_name: str, project_ids: Collection[str]
) -> list[str]:
    """The families of ``project_ids`` whose contribution the summary does not hold as they
    are now: being written, or changed since the reconciler last ran; also a family whose
    contribution still counts it under one of those projects. All of them while the summary
    is being emptied."""
    from .clickhouse_variant_storage import ensure_clickhouse_variant_tables

    await ensure_clickhouse_variant_tables(assembly_name)
    scope = set(project_ids)
    comparison = await cohort_comparison(session, assembly_id, assembly_name)
    desired, applied = comparison.desired, comparison.applied
    in_scope = {family: state for family, state in desired.items() if scope.intersection(state.projects)}
    if comparison.rebuild_requested:
        return sorted(
            family for family, state in in_scope.items() if state.data_version != DATA_VERSION_NEVER_WRITTEN
        )
    if isinstance(applied, CarrierSummaryInconsistent):
        return sorted(in_scope)
    counted = {family for family, generation in applied.items() if scope.intersection(generation.state.projects)}
    return sorted(
        family
        for family in set(in_scope) | counted
        if _stale(desired.get(family), applied.get(family))
    )


async def _refresh_family(
    assembly_id: str, assembly_name: str, family_uuid: str
) -> bool:
    """Bring the family's contribution up to date, holding its write lock; False when a writer
    holds it."""
    from .clickhouse_variant_storage import get_family_small_variant_written_version

    async with _summary_session(assembly_name) as (session, _granted):
        if not await _try_lock_family(session, family_uuid):
            return False
        desired = (await family_states(session, assembly_id, assembly_name, [family_uuid])).get(family_uuid)
        applied = (await applied_contributions(assembly_name, [family_uuid])).get(family_uuid)
        if not _stale(desired, applied):
            return True
        if applied is not None:
            version = await get_family_small_variant_written_version(assembly_name, family_uuid)
            await _detach(assembly_name, family_uuid, applied, version)
        if desired is not None and desired.data_version != DATA_VERSION_NEVER_WRITTEN:
            await _attach(assembly_name, family_uuid, desired)
    return True


async def reconcile_variant_carriers(
    assembly_id: str,
    assembly_name: str,
    *,
    family_uuids: Collection[str] | None = None,
    time_budget_seconds: float | None = None,
) -> CarrierSummaryStatus:
    """Bring the contribution of every family of the assembly (or of ``family_uuids``) up to
    date: add a family's when it has rows and the summary holds none, recompute one whose rows,
    shown members or projects changed, take out one no longer linked to the assembly.

    A family whose write lock a writer holds is left for the next round, as are those past
    ``time_budget_seconds``. A summary asked to be emptied is emptied first."""
    from .clickhouse_variant_storage import ensure_clickhouse_variant_tables

    await ensure_clickhouse_variant_tables(assembly_name)
    status = CarrierSummaryStatus()
    comparison = await _compare(assembly_id, assembly_name, family_uuids)
    if comparison.rebuild_requested:
        if not await _empty_summary(assembly_name):
            return status
        status.emptied = True
        comparison = await _compare(assembly_id, assembly_name, family_uuids)
    started = time.monotonic()
    desired, applied = comparison.desired, comparison.applied
    if isinstance(applied, CarrierSummaryInconsistent):
        await _request_rebuild(assembly_name, error_text(applied))
        return status
    candidates = sorted(
        family for family in set(desired) | set(applied) if _stale(desired.get(family), applied.get(family))
    )
    for family in candidates:
        if time_budget_seconds is not None and time.monotonic() - started > time_budget_seconds:
            status.pending.append(family)
            continue
        try:
            if await _refresh_family(assembly_id, assembly_name, family):
                status.refreshed.append(family)
            else:
                status.pending.append(family)
        except CarrierSummaryInconsistent as exc:
            await _request_rebuild(assembly_name, error_text(exc))
            status.pending.extend(family_ for family_ in candidates if family_ not in status.refreshed)
            break
    return status


# --------------------------------------------------------------------------- #
# The worker                                                                  #
# --------------------------------------------------------------------------- #


async def _assemblies_with_projects() -> list[tuple[str, str]]:
    async with get_postgres_sessionmaker()() as session:
        rows = await session.execute(
            text(
                """
                SELECT DISTINCT a.id::text AS assembly_id, a.assembly_name
                FROM assemblies a
                JOIN projects p ON p.assembly_id = a.id
                ORDER BY 2
                """
            )
        )
        return [(str(row["assembly_id"]), str(row["assembly_name"])) for row in rows.mappings().all()]


async def drop_stale_carrier_stages(now: float | None = None) -> int:
    """Drop the staging tables a write left when its process stopped: those older than an
    hour. Returns how many."""
    rows = await execute_clickhouse(
        "SELECT name FROM system.tables WHERE database = %(database)s AND name LIKE %(pattern)s",
        {"database": settings.clickhouse_database, "pattern": f"%/SNV_INDEL/{_STAGE_SUFFIX}/%"},
    )
    cutoff = (now if now is not None else time.time()) - _STAGE_MAX_AGE_SECONDS
    dropped = 0
    for (name,) in rows or []:
        match = _STAGE_NAME.match(str(name))
        if match is None or int(match.group("created")) > cutoff:
            continue
        await execute_clickhouse(f"DROP TABLE IF EXISTS {settings.clickhouse_database}.`{name}` SYNC")
        dropped += 1
    return dropped


async def reconcile_all_variant_carriers(*, time_budget_seconds: float | None = None) -> None:
    """One round of the worker: every assembly with a project."""
    for assembly_id, assembly_name in await _assemblies_with_projects():
        status = await reconcile_variant_carriers(
            assembly_id, assembly_name, time_budget_seconds=time_budget_seconds
        )
        if status.refreshed or status.emptied:
            logger.info(
                "Variant carrier summary of %s: %d families brought up to date, %d left%s",
                assembly_name,
                len(status.refreshed),
                len(status.pending),
                ", emptied first" if status.emptied else "",
            )


VARIANT_CARRIER_ROUND_SECONDS = 5.0
# The longest wait after failed rounds in a row.
VARIANT_CARRIER_MAX_WAIT_SECONDS = 300.0


def _round_wait(failures: int) -> float:
    """Seconds until the next round: the round interval, doubled for each failed round in a
    row up to ``VARIANT_CARRIER_MAX_WAIT_SECONDS``, so a failure that repeats (a full disk,
    ClickHouse down) is not tried again every few seconds."""
    if failures <= 0:
        return VARIANT_CARRIER_ROUND_SECONDS
    return min(VARIANT_CARRIER_ROUND_SECONDS * 2 ** min(failures, 30), VARIANT_CARRIER_MAX_WAIT_SECONDS)


_WORKER_LEADER_LOCK = "coga:variant-carrier-worker"


@asynccontextmanager
async def _worker_leadership() -> AsyncIterator[bool]:
    """Acquire a non-blocking Postgres session advisory lock for one reconciliation round so
    multiple worker processes do not duplicate carrier summary work."""
    from ..core.postgres import get_postgres_engine

    connection = await get_postgres_engine().connect()
    taken = False
    try:
        taken = bool(
            (
                await connection.execute(
                    text("SELECT pg_try_advisory_lock(hashtext(:key))"),
                    {"key": _WORKER_LEADER_LOCK},
                )
            ).scalar_one()
        )
        await connection.commit()
        yield taken
    finally:
        if taken:
            try:
                await connection.execute(
                    text("SELECT pg_advisory_unlock(hashtext(:key))"),
                    {"key": _WORKER_LEADER_LOCK},
                )
                await connection.commit()
            except Exception:  # noqa: BLE001 - connection discarded on unlock failure
                await connection.invalidate()
        try:
            await connection.close()
        except Exception:  # noqa: BLE001 - closing a lost connection
            pass


async def variant_carrier_worker(stop: asyncio.Event) -> None:
    """Reconcile the summary every few seconds until ``stop`` is set, waiting longer after
    each failed round in a row.

    Runs where the package-import workers run, as the ancestry worker does: in an import-worker
    process (``app.import_worker``), or in the API when it runs import workers itself. One
    worker leads each round under a Postgres session advisory lock."""
    try:
        await drop_stale_carrier_stages()
    except Exception as exc:  # noqa: BLE001 - logged; the rounds go on
        logger.warning("Could not drop old carrier staging tables: %s", describe_error(exc))
    failures = 0
    while not stop.is_set():
        try:
            async with _worker_leadership() as leads:
                if leads:
                    await reconcile_all_variant_carriers(time_budget_seconds=60.0)
            failures = 0
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - log only sanitized error details
            failures += 1
            logger.warning("Variant carrier worker failed: %s", describe_error(exc))
        try:
            await asyncio.wait_for(stop.wait(), timeout=_round_wait(failures))
        except asyncio.TimeoutError:
            pass


stop_variant_carrier_worker = stop_worker
