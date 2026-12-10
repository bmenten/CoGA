"""ClickHouse variant table DDL, data-version tracking, and summary refresh helpers."""

from __future__ import annotations

import asyncio
import secrets
from typing import Any, Sequence

from ..core.clickhouse import execute_clickhouse_statement as _execute
from ..core.config import settings
from .clickhouse_interval_tracks import interval_data_version_table_ddl, interval_table_ddl
from .clickhouse_variant_ids import (
    FAMILY_BUCKET_PARTITION,
    _require_clickhouse_identifier,
    _small_table_name,
    _structural_table_name,
    family_data_version,
)
from .clickhouse_variant_rows import ENTRY_TRANSCRIPTS_TYPE
from .genotypes import ALT_CLASSES, HET, HOM_ALT, clickhouse_genotype_condition
from .sv_annotation_info import SV_ANNOTATION_FILTER_COLUMNS
from .sv_cohort_recurrence import COHORT_SITE_COLUMNS, cohort_site_rows
from .variant_carrier_summary import (
    carrier_generations_table_ddl,
    carriers_table_ddl,
    detach_family_variant_carriers,
)
from .variant_query_common import IMPUTED_SMALL_VARIANT_SOURCES


_ensured_variant_table_assemblies: set[str] = set()
_ensure_variant_tables_lock = asyncio.Lock()

# The row identity of each family-scoped table whose rows belong to one callset: its sort
# key, which ends with the callset (``source``). When ClickHouse merges parts, a
# CollapsingMergeTree or ReplacingMergeTree keeps one row per sort key, so without the source
# a clair3 call and a GLIMPSE2 imputation of one variant, or a Sniffles and a Spectre call of
# one SV, would become one row, and one callset's calls would be lost. The tables are created
# with these keys.
_SMALL_VARIANT_ENTRY_SORT_KEY: tuple[str, ...] = ("project_guid", "family_guid", "xpos", "key", "source")
_STRUCTURAL_VARIANT_ENTRY_SORT_KEY: tuple[str, ...] = (
    "project_guid",
    "family_guid",
    "svType",
    "chrom",
    "start",
    "key",
    "source",
)
_STRUCTURAL_VARIANT_KEY_LOOKUP_SORT_KEY: tuple[str, ...] = ("family_guid", "variantId", "source")
# The sort key of ``SV/variants/details``, one row per SV key. The key hashes the family and
# the source (``structural_variant_key``), so a merge keeps the rows it would keep by the key
# alone. The family goes first because a key is a hash: sorted by the key alone, one family's
# SVs would lie across the whole table, and a family's page would read about a granule per SV.
# Every reader filters ``family_guid``, so the index narrows it to the family's own rows.
_STRUCTURAL_VARIANT_DETAILS_SORT_KEY: tuple[str, ...] = ("family_guid", "key")
# The projection of the small-variant ``entries`` the family search's callset recurrence filter
# reads (``_small_callset_recurrence_clause``): every family's rows of an allele side by side, by
# position and allele, with the columns the filter reads. The table's sort key puts each
# family's rows apart, so without it the filter reads a granule of every family for each
# position a search keeps; with it, the granules of each part that hold the searched alleles
# (ClickHouse picks it only when it reads fewer of them than the table). A pregnancy's
# callset is read from its source (``nipt_p1a2b3c4d`` is ``nipt``), so the source comes last:
# first, it would part an allele's rows by pregnancy. A CollapsingMergeTree takes a projection
# only with ``deduplicate_merge_projection_mode`` set: ``rebuild`` builds the projection of a
# merged part again from its rows.
_SMALL_VARIANT_RECURRENCE_PROJECTION = "callset_recurrence"

# The columns of ``SNV_INDEL/entries``, which ``SNV_INDEL/entries_staging`` holds too.
_SMALL_VARIANT_ENTRY_COLUMNS_DDL = f"""
            `key` UInt64,
            `variantId` String,
            `annotation_version` LowCardinality(String),
            `annotationSetHash` UInt64,
            `project_guid` LowCardinality(String),
            `family_guid` String,
            `xpos` UInt64,
            `chrom` LowCardinality(String),
            `pos` UInt32,
            `ref` String,
            `alt` String,
            `allele_keys` Array(UInt64),
            `source` LowCardinality(String),
            `rsid` Nullable(String),
            `is_gnomad_gt_5_percent` Bool DEFAULT false,
            `is_annotated_in_any_gene` Bool DEFAULT false,
            `gene_symbols` Array(String),
            `primary_gene` LowCardinality(String) DEFAULT '',
            `primary_gene_id` LowCardinality(String) DEFAULT '',
            `transcripts` {ENTRY_TRANSCRIPTS_TYPE} CODEC(ZSTD(1)),
            `filters` Array(LowCardinality(String)),
            `qual` Nullable(Float32),
            `calls.sampleId` Array(String),
            `calls.gt` Array(LowCardinality(String)),
            `calls.gq` Array(Nullable(UInt16)),
            `calls.dp` Array(Nullable(UInt32)),
            `calls.ab` Array(Nullable(Float32)),
            `calls.af` Array(Array(Nullable(Float32))),
            `calls.ad` Array(Array(Nullable(UInt32))),
            `calls.ps` Array(Nullable(UInt64)),
            `calls.filters` Array(Array(LowCardinality(String))),
            `calls.metrics` Array(Map(LowCardinality(String), Float32)),
            `sign` Int8"""

# The granules of ``SV/cohort_sites``: its rows are narrow, and a page's SVs each read the
# granules of a few bins, so a granule an eighth of the default's reads an eighth of the rows.
_COHORT_SITES_GRANULARITY = 1024


async def ensure_clickhouse_variant_tables(assembly_name: str) -> None:
    dataset = _require_clickhouse_identifier(assembly_name)
    if dataset in _ensured_variant_table_assemblies:
        return
    database = settings.clickhouse_database
    statements = [
        f"""
        CREATE TABLE IF NOT EXISTS {database}.`{dataset}/SNV_INDEL/variants/details`
        (
            `key` UInt64,
            `variantId` String,
            `annotation_version` LowCardinality(String),
            `annotationSetHash` UInt64,
            `chrom` LowCardinality(String),
            `pos` UInt32,
            `ref` String,
            `alt` String,
            `rsid` Nullable(String),
            `annotationsJson` String,
            `updatedAt` DateTime DEFAULT now()
        )
        ENGINE = ReplacingMergeTree(updatedAt)
        PRIMARY KEY (key, annotation_version, annotationSetHash)
        ORDER BY (key, annotation_version, annotationSetHash)
        """,
        f"""
        CREATE TABLE IF NOT EXISTS {database}.`{dataset}/SNV_INDEL/variants/annotations`
        (
            `key` UInt64,
            `variantId` String,
            `annotation_version` LowCardinality(String),
            `annotationSetHash` UInt64,
            `annotationHash` UInt64,
            `chrom` LowCardinality(String),
            `pos` UInt32,
            `ref` String,
            `alt` String,
            `gene_symbol` String,
            `gene_id` String,
            `transcript_id` String,
            `hgvsc` String,
            `hgvsp` String,
            `impact` LowCardinality(String),
            `effects` Array(String),
            `canonical` Bool,
            `mane_select` Bool,
            `mane_plus_clinical` Bool,
            `lof` LowCardinality(String),
            `gnomad_af` Nullable(Float32),
            `gnomad_exomes_af` Nullable(Float32),
            `gnomad_genomes_af` Nullable(Float32),
            `gnomad_popmax_af` Nullable(Float32),
            `topmed_af` Nullable(Float32),
            `gnomad_ac` Nullable(UInt32),
            `gnomad_hom_count` Nullable(UInt32),
            `gnomad_hemi_count` Nullable(UInt32),
            `cadd_phred` Nullable(Float32),
            `revel` Nullable(Float32),
            `spliceai_max` Nullable(Float32),
            `sift` LowCardinality(String),
            `polyphen` LowCardinality(String),
            `updatedAt` DateTime DEFAULT now(),
            INDEX idx_ann_key key TYPE bloom_filter(0.01) GRANULARITY 4,
            INDEX idx_ann_gene gene_symbol TYPE set(1000) GRANULARITY 4,
            INDEX idx_ann_gene_id gene_id TYPE set(1000) GRANULARITY 4,
            INDEX idx_ann_impact impact TYPE set(64) GRANULARITY 4,
            INDEX idx_ann_effects effects TYPE bloom_filter(0.01) GRANULARITY 4,
            INDEX idx_ann_gnomad_af ifNull(gnomad_af, 0) TYPE minmax GRANULARITY 4,
            INDEX idx_ann_gnomad_exomes_af ifNull(gnomad_exomes_af, 0) TYPE minmax GRANULARITY 4,
            INDEX idx_ann_gnomad_genomes_af ifNull(gnomad_genomes_af, 0) TYPE minmax GRANULARITY 4,
            INDEX idx_ann_gnomad_popmax_af ifNull(gnomad_popmax_af, 0) TYPE minmax GRANULARITY 4,
            INDEX idx_ann_topmed_af ifNull(topmed_af, 0) TYPE minmax GRANULARITY 4,
            INDEX idx_ann_cadd ifNull(cadd_phred, -1) TYPE minmax GRANULARITY 4,
            INDEX idx_ann_revel ifNull(revel, -1) TYPE minmax GRANULARITY 4,
            INDEX idx_ann_spliceai ifNull(spliceai_max, -1) TYPE minmax GRANULARITY 4
        )
        ENGINE = ReplacingMergeTree(updatedAt)
        PARTITION BY annotation_version
        PRIMARY KEY (annotation_version, chrom, pos, key, annotationSetHash)
        ORDER BY (annotation_version, chrom, pos, key, annotationSetHash, annotationHash)
        """,
        f"""
        CREATE TABLE IF NOT EXISTS {database}.`{dataset}/SNV_INDEL/variants/annotation_index`
        (
            `key` UInt64,
            `variantId` String,
            `annotation_version` LowCardinality(String),
            `annotationSetHash` UInt64,
            `chrom` LowCardinality(String),
            `pos` UInt32,
            `ref` String,
            `alt` String,
            `rsid` Nullable(String),
            `gene_symbols` Array(String),
            `gene_ids` Array(String),
            `hgvsc_values` Array(String),
            `hgvsp_values` Array(String),
            `impacts` Array(String),
            `effects` Array(String),
            `has_canonical` Bool,
            `has_mane_select` Bool,
            `has_mane_plus_clinical` Bool,
            `has_lof` Bool,
            `max_gnomad_af` Nullable(Float32),
            `max_gnomad_exomes_af` Nullable(Float32),
            `max_gnomad_genomes_af` Nullable(Float32),
            `max_gnomad_popmax_af` Nullable(Float32),
            `max_topmed_af` Nullable(Float32),
            `max_gnomad_ac` Nullable(UInt32),
            `max_gnomad_hom_count` Nullable(UInt32),
            `max_gnomad_hemi_count` Nullable(UInt32),
            `max_cadd_phred` Nullable(Float32),
            `max_revel` Nullable(Float32),
            `max_spliceai` Nullable(Float32),
            `updatedAt` DateTime DEFAULT now(),
            INDEX idx_ann_idx_key key TYPE bloom_filter(0.01) GRANULARITY 4,
            INDEX idx_ann_idx_gene gene_symbols TYPE bloom_filter(0.01) GRANULARITY 4,
            INDEX idx_ann_idx_gene_id gene_ids TYPE bloom_filter(0.01) GRANULARITY 4,
            INDEX idx_ann_idx_impact impacts TYPE bloom_filter(0.01) GRANULARITY 4,
            INDEX idx_ann_idx_effect effects TYPE bloom_filter(0.01) GRANULARITY 4,
            INDEX idx_ann_idx_gnomad ifNull(max_gnomad_af, 0) TYPE minmax GRANULARITY 4,
            INDEX idx_ann_idx_gnomad_popmax ifNull(max_gnomad_popmax_af, 0) TYPE minmax GRANULARITY 4,
            INDEX idx_ann_idx_cadd ifNull(max_cadd_phred, -1) TYPE minmax GRANULARITY 4,
            INDEX idx_ann_idx_revel ifNull(max_revel, -1) TYPE minmax GRANULARITY 4,
            INDEX idx_ann_idx_spliceai ifNull(max_spliceai, -1) TYPE minmax GRANULARITY 4
        )
        ENGINE = ReplacingMergeTree(updatedAt)
        PARTITION BY annotation_version
        PRIMARY KEY (annotation_version, chrom, pos, key, annotationSetHash)
        ORDER BY (annotation_version, chrom, pos, key, annotationSetHash)
        """,
        f"""
        CREATE TABLE IF NOT EXISTS {database}.`{dataset}/SNV_INDEL/variants/gene_index`
        (
            `key` UInt64,
            `variantId` String,
            `annotation_version` LowCardinality(String),
            `annotationSetHash` UInt64,
            `gene_term` String,
            `chrom` LowCardinality(String),
            `pos` UInt32,
            `ref` String,
            `alt` String,
            `updatedAt` DateTime DEFAULT now(),
            INDEX idx_gene_index_key key TYPE bloom_filter(0.01) GRANULARITY 4,
            INDEX idx_gene_index_chrom chrom TYPE set(128) GRANULARITY 4
        )
        ENGINE = ReplacingMergeTree(updatedAt)
        PARTITION BY annotation_version
        PRIMARY KEY (annotation_version, gene_term, chrom, pos, key, annotationSetHash)
        ORDER BY (annotation_version, gene_term, chrom, pos, key, annotationSetHash)
        """,
        # The skip indexes of ``entries``, each for readers the sort key does not narrow
        # (docs/database.md, "The skip indexes of entries"): the variant ID for a variant's rows
        # (its detail, the counts of other families by variant), the annotation set for a
        # transcript or HGVS text filter, the source for one callset's rows (the mitochondrial
        # callset), the sample IDs for a family's rows read without its projects.
        f"""
        CREATE TABLE IF NOT EXISTS {database}.`{dataset}/SNV_INDEL/entries`
        (
{_SMALL_VARIANT_ENTRY_COLUMNS_DDL},
            INDEX idx_entry_variant variantId TYPE bloom_filter(0.01) GRANULARITY 4,
            INDEX idx_entry_annotation_set annotationSetHash TYPE bloom_filter(0.01) GRANULARITY 4,
            INDEX idx_entry_source source TYPE set(64) GRANULARITY 4,
            INDEX idx_entry_sample_ids `calls.sampleId` TYPE bloom_filter(0.01) GRANULARITY 4,
            PROJECTION {_SMALL_VARIANT_RECURRENCE_PROJECTION}
            (
                SELECT source, xpos, key, family_guid, sign, `calls.gt`
                ORDER BY (xpos, key, source)
            )
        )
        ENGINE = CollapsingMergeTree(sign)
        PARTITION BY (project_guid, {FAMILY_BUCKET_PARTITION})
        ORDER BY ({', '.join(_SMALL_VARIANT_ENTRY_SORT_KEY)})
        SETTINGS deduplicate_merge_projection_mode = 'rebuild'
        """,
        # A family's ``entries`` rows while a rewrite of them runs (small_variant_entry_rewrite):
        # its stored rows, which are also what a failed rewrite puts back, and the rows a
        # per-sample upload brings, numbered in file order (``seq``). One partition per family,
        # dropped once the rewrite has written its rows or put them back; a plain MergeTree,
        # so that no merge joins two rows of one variant.
        f"""
        CREATE TABLE IF NOT EXISTS {database}.`{dataset}/SNV_INDEL/entries_staging`
        ({_SMALL_VARIANT_ENTRY_COLUMNS_DDL},
            `staged` Enum8('stored' = 1, 'uploaded' = 2),
            `seq` UInt64
        )
        ENGINE = MergeTree
        PARTITION BY family_guid
        ORDER BY (project_guid, xpos, key, source)
        """,
        f"""
        CREATE TABLE IF NOT EXISTS {database}.`{dataset}/SNV_INDEL/family_variant_summary`
        (
            `family_guid` String,
            `project_guid` LowCardinality(String),
            `total_variants` UInt64,
            `snv_count` UInt64,
            `indel_count` UInt64,
            `updated_at` DateTime DEFAULT now()
        )
        ENGINE = ReplacingMergeTree(updated_at)
        PRIMARY KEY (family_guid, project_guid)
        ORDER BY (family_guid, project_guid)
        """,
        f"""
        CREATE TABLE IF NOT EXISTS {database}.`{dataset}/SNV_INDEL/family_sample_variant_summary`
        (
            `family_guid` String,
            `project_guid` LowCardinality(String),
            `sample_id` String,
            `non_ref_count` UInt64,
            `het_count` UInt64,
            `hom_alt_count` UInt64,
            `updated_at` DateTime DEFAULT now()
        )
        ENGINE = ReplacingMergeTree(updated_at)
        PRIMARY KEY (family_guid, project_guid, sample_id)
        ORDER BY (family_guid, project_guid, sample_id)
        """,
        # The cohort's carriers of each variant, kept per family as its rows are written
        # (variant_carrier_summary), and what each family's contribution was computed from.
        carriers_table_ddl(database, dataset),
        carrier_generations_table_ddl(database, dataset),
        # One row per mutation of a family's small variants (see
        # bump_family_small_variant_data_version). Plain MergeTree on purpose: the rows are
        # never collapsed, so the (count, sum) fingerprint changes on every write. `settled`
        # marks a row that ends a step of a write (the cohort's token,
        # get_assembly_small_variant_settled_version, reads only those); an unsettled one
        # begins a write in steps, and the family is being written while its latest row is one
        # (begin_family_small_variant_write). Microseconds, so that two bumps never share a time.
        f"""
        CREATE TABLE IF NOT EXISTS {database}.`{dataset}/SNV_INDEL/family_data_version`
        (
            `family_guid` String,
            `token` UInt64,
            `settled` UInt8,
            `bumped_at` DateTime64(6) DEFAULT now64(6)
        )
        ENGINE = MergeTree
        ORDER BY (family_guid, bumped_at)
        """,
        # The family-scoped SV tables below are partitioned by a bucket of families
        # (``FAMILY_BUCKET_PARTITION``), as ``INTERVAL/entries`` is.
        f"""
        CREATE TABLE IF NOT EXISTS {database}.`{dataset}/SV/variants/details`
        (
            `key` UInt64,
            `variantId` String,
            `family_guid` String,
            `chrom` LowCardinality(String),
            `start` UInt32,
            `end` UInt32,
            `svType` LowCardinality(String),
            `source` LowCardinality(String),
            `remoteChrom` LowCardinality(Nullable(String)),
            `remoteStart` Nullable(UInt32),
            `remoteEnd` Nullable(UInt32),
            `svLen` Nullable(Int32),
            `filters` Array(LowCardinality(String)),
            `annotationsJson` String,
            `updatedAt` DateTime DEFAULT now()
        )
        ENGINE = ReplacingMergeTree(updatedAt)
        PARTITION BY {FAMILY_BUCKET_PARTITION}
        PRIMARY KEY ({', '.join(_STRUCTURAL_VARIANT_DETAILS_SORT_KEY)})
        ORDER BY ({', '.join(_STRUCTURAL_VARIANT_DETAILS_SORT_KEY)})
        """,
        f"""
        CREATE TABLE IF NOT EXISTS {database}.`{dataset}/SV/key_lookup`
        (
            `family_guid` String,
            `variantId` String,
            `source` LowCardinality(String),
            `key` UInt64
        )
        ENGINE = ReplacingMergeTree
        PARTITION BY {FAMILY_BUCKET_PARTITION}
        PRIMARY KEY ({', '.join(_STRUCTURAL_VARIANT_KEY_LOOKUP_SORT_KEY)})
        ORDER BY ({', '.join(_STRUCTURAL_VARIANT_KEY_LOOKUP_SORT_KEY)})
        """,
        # The columns from ``phenotypeText`` to ``pli`` hold what the SV search's annotation
        # filters and ranking read, from the annotation (``sv_annotation_info``): no search
        # decodes the annotation JSON to filter.
        f"""
        CREATE TABLE IF NOT EXISTS {database}.`{dataset}/SV/entries`
        (
            `key` UInt64,
            `variantId` String,
            `project_guid` LowCardinality(String),
            `family_guid` String,
            `chrom` LowCardinality(String),
            `start` UInt32,
            `end` UInt32,
            `svType` LowCardinality(String),
            `source` LowCardinality(String),
            `gene_symbols` Array(String),
            `calls.sampleId` Array(String),
            `calls.gt` Array(LowCardinality(String)),
            `calls.qual` Array(Nullable(Float32)),
            `calls.readSupport` Array(Nullable(UInt32)),
            `calls.filter` Array(Nullable(String)),
            `calls.ps` Array(Nullable(UInt64)),
            `calls.cn` Array(Nullable(UInt16)),
            `phenotypeText` String,
            `hpoText` String,
            `moiText` String,
            `genccSupportText` String,
            `regionFlags` Array(LowCardinality(String)),
            `controlAf` Nullable(Float64),
            `populationAf` Nullable(Float64),
            `maxPopulationAf` Nullable(Float64),
            `pli` Nullable(Float64),
            `sign` Int8
        )
        ENGINE = CollapsingMergeTree(sign)
        PARTITION BY {FAMILY_BUCKET_PARTITION}
        ORDER BY ({', '.join(_STRUCTURAL_VARIANT_ENTRY_SORT_KEY)})
        """,
        # Every family's SVs by position, for the "In CoGA" count (``sv_cohort_recurrence``):
        # one row per family, SV and span a sample of the family carries, sorted by the bin
        # the count reads them by. Kept by the SV writers below, under the family's write lock.
        f"""
        CREATE TABLE IF NOT EXISTS {database}.`{dataset}/SV/cohort_sites`
        (
            `chrom` LowCardinality(String),
            `kind` LowCardinality(String),
            `width` UInt64,
            `bin` Int64,
            `first_pos` Int64,
            `last_pos` Int64,
            `family_guid` LowCardinality(String),
            `source` LowCardinality(String),
            `key` UInt64,
            `mate_chrom` LowCardinality(String),
            `mate_pos` Int64,
            `carriers` Array(String)
        )
        ENGINE = MergeTree
        ORDER BY (chrom, kind, width, bin)
        SETTINGS index_granularity = {_COHORT_SITES_GRANULARITY}
        """,
        # One row per mutation of a family's structural variants (see
        # bump_family_structural_variant_data_version), the SV counterpart of
        # SNV_INDEL/family_data_version. Plain MergeTree for the same reason.
        f"""
        CREATE TABLE IF NOT EXISTS {database}.`{dataset}/SV/family_data_version`
        (
            `family_guid` String,
            `token` UInt64,
            `bumped_at` DateTime64(3) DEFAULT now64(3)
        )
        ENGINE = MergeTree
        ORDER BY (family_guid, bumped_at)
        """,
        interval_table_ddl(f"{database}.`{dataset}/INTERVAL/entries`"),
        interval_data_version_table_ddl(f"{database}.`{dataset}/INTERVAL/family_data_version`"),
    ]
    async with _ensure_variant_tables_lock:
        if dataset in _ensured_variant_table_assemblies:
            return
        await asyncio.gather(*(_execute(statement) for statement in statements))
        _ensured_variant_table_assemblies.add(dataset)



async def _before_entries_write(assembly_name: str, family_uuid: str) -> None:
    """Take the family's contribution out of the variant carrier summary before its
    ``entries`` rows change (``variant_carrier_summary``): every function below that writes
    them calls this first (a write in steps once, in :func:`begin_family_small_variant_write`),
    as does the snapshot restore. The caller holds the family's small-variant write lock."""
    await detach_family_variant_carriers(assembly_name, family_uuid)


async def _family_data_version(version_table: str, family_uuid: str) -> str:
    rows = await _execute(
        f"SELECT count(), sum(token) FROM {version_table} WHERE family_guid = %(family_guid)s",
        {"family_guid": family_uuid},
    )
    return family_data_version(*rows[0]) if rows else "0:0"


async def bump_family_small_variant_data_version(
    assembly_name: str, family_uuid: str, *, settled: bool = True
) -> None:
    """Record that a family's small-variant data changed.

    Called by every storage-level mutation below (delete, summary refresh — the last also
    covers a snapshot restore), after the mutation has completed, so a ranking computed
    while the data was changing is keyed to a version that no longer exists. Doing it here,
    rather than asking each import/upload/delete path to invalidate the ranking cache, is the
    point: a direct upload or an admin delete moves the version as the package import does,
    so no path leaves a stale prioritised ranking behind.

    ``settled`` is False for the bump that begins a write in steps
    (:func:`begin_family_small_variant_write`); every write of ``entries`` ends with a settled
    bump (the summary refresh, or a whole-family delete), which the cohort's token reads
    (:func:`get_assembly_small_variant_settled_version`).
    """
    await ensure_clickhouse_variant_tables(assembly_name)
    await _execute(
        f"INSERT INTO {_small_table_name(assembly_name, 'family_data_version')} (family_guid, token, settled) VALUES",
        data=[(family_uuid, secrets.randbits(63), int(settled))],
    )


async def begin_family_small_variant_write(assembly_name: str, family_uuid: str) -> None:
    """Begin a write of the family's ``entries`` rows in steps (an import's insert batches, a
    rewrite): take the family's contribution out of the carrier summary, once for the whole
    write, then the unsettled bump that marks the family as being written until the settled
    bump that ends the write (its summary refresh, or a whole-family delete). Its insert
    batches bump nothing: while the mark stands, every read of the family's data version is a
    value of its own (:func:`get_family_small_variant_data_version`), so nothing computed
    from the rows part-way is served later. A write that stops before its end leaves the mark
    until the family's next write ends: its rows are partly written. The caller holds the
    family's small-variant write lock."""
    await ensure_clickhouse_variant_tables(assembly_name)
    await _before_entries_write(assembly_name, family_uuid)
    await bump_family_small_variant_data_version(assembly_name, family_uuid, settled=False)


# What a family's data version holds while a write of its rows runs, before a value of its own.
_BEING_WRITTEN = ":being-written:"


async def get_family_small_variant_data_version(assembly_name: str, family_uuid: str) -> str:
    """A fingerprint that changes whenever the family's small-variant data changes, for a
    result kept or cached from the rows (the prioritised ranking, the statistics, the NIPT
    analysis).

    The token count and sum over the family's rows in ``family_data_version``: each bump
    appends a random token, so both move on every write. A family never written reads
    ``0:0``. While a write of the family's rows runs (its latest bump the unsettled one that
    begins it, :func:`begin_family_small_variant_write`), each read returns a value no other
    read returns, so that no result computed meanwhile is ever served from a cache keyed by it
    (:func:`small_variant_data_version_being_written`).
    """
    await ensure_clickhouse_variant_tables(assembly_name)
    rows = await _execute(
        "SELECT count(), sum(token), argMax(settled, (bumped_at, settled)) "
        f"FROM {_small_table_name(assembly_name, 'family_data_version')} WHERE family_guid = %(family_guid)s",
        {"family_guid": family_uuid},
    )
    count, total, last_settled = rows[0] if rows else (0, 0, 1)
    version = family_data_version(count, total)
    if count and not last_settled:
        return f"{version}{_BEING_WRITTEN}{secrets.token_hex(8)}"
    return version


def small_variant_data_version_being_written(version: str | None) -> bool:
    """Whether ``version`` (:func:`get_family_small_variant_data_version`) was read while a
    write of the family's rows ran: what was computed from them is not to be cached."""
    return version is not None and _BEING_WRITTEN in version


async def get_family_small_variant_written_version(assembly_name: str, family_uuid: str) -> str:
    """The family's token count and sum alone, whether or not a write of its rows runs: what
    a step of a write compares with what it recorded (the carrier summary's contribution, an
    ancestry run), never a cache key. It moves on every write."""
    await ensure_clickhouse_variant_tables(assembly_name)
    return await _family_data_version(
        _small_table_name(assembly_name, "family_data_version"), family_uuid
    )


async def get_assembly_small_variant_settled_version(assembly_name: str) -> str:
    """A fingerprint that changes once a write of any family's small variants on
    ``assembly_name`` has ended a step: its settled bumps (a summary refresh, a whole-family
    delete), not the bump that begins a write in steps. An import moves it when it clears a
    callset it replaces and when it ends, a single-file upload, a delete, a project link or
    unlink and a snapshot restore when they end. A search that reads other families' rows (the
    callset recurrence filter) is cached on it beside its own family's version, so another
    family's running import does not empty the cache; what it has written so far counts once
    it ends."""
    await ensure_clickhouse_variant_tables(assembly_name)
    rows = await _execute(
        f"SELECT count(), sum(token) FROM {_small_table_name(assembly_name, 'family_data_version')} "
        "WHERE settled = 1"
    )
    return family_data_version(*rows[0]) if rows else "0:0"


async def get_assembly_small_variant_live_version(assembly_name: str) -> str:
    """A fingerprint over all small-variant writes on ``assembly_name`` (settled and unsettled).

    Readers that scan live ``SNV_INDEL/entries`` across other families (such as NIPT cfDNA
    recurrence) see rows written by an in-progress or interrupted import before it settles.
    While any family has an unsettled latest bump, each read returns a unique token so no
    result computed over partial rows is cached.
    """
    await ensure_clickhouse_variant_tables(assembly_name)
    table = _small_table_name(assembly_name, "family_data_version")
    rows = await _execute(
        "SELECT sum(c), sum(s), sum(unsettled) FROM ("
        "SELECT count() AS c, sum(token) AS s, "
        "if(argMax(settled, (bumped_at, settled)) = 0, 1, 0) AS unsettled "
        f"FROM {table} GROUP BY family_guid)"
    )
    count, total, unsettled = rows[0] if rows else (0, 0, 0)
    version = family_data_version(count, total)
    if count and unsettled:
        return f"{version}{_BEING_WRITTEN}{secrets.token_hex(8)}"
    return version


async def family_small_variant_written_versions(
    assembly_name: str, family_uuids: Sequence[str] | None = None
) -> dict[str, str]:
    """Each written family's :func:`get_family_small_variant_written_version` on
    ``assembly_name``, by family UUID, in one read; with ``family_uuids``, of those families
    alone, which the table's sort key (``family_guid``) reads without the rest. An assembly
    whose tables were never made has none: they are not made here."""
    dataset = _require_clickhouse_identifier(assembly_name)
    made = await _execute(
        "SELECT 1 FROM system.tables WHERE database = %(database)s AND name = %(name)s",
        {"database": settings.clickhouse_database, "name": f"{dataset}/SNV_INDEL/family_data_version"},
    )
    if not made:
        return {}
    only = "" if family_uuids is None else "WHERE family_guid IN %(families)s "
    rows = await _execute(
        f"SELECT family_guid, count(), sum(token) FROM {_small_table_name(assembly_name, 'family_data_version')} "
        f"{only}GROUP BY family_guid",
        None if family_uuids is None else {"families": tuple(family_uuids)},
    )
    return {str(family): family_data_version(count, total) for family, count, total in rows or []}


async def bump_family_structural_variant_data_version(assembly_name: str, family_uuid: str) -> None:
    """Record that a family's structural variants changed.

    The SV counterpart of :func:`bump_family_small_variant_data_version`, called after
    every SV insert and delete below and after a snapshot restore. The SV→gene index behind
    the small-variant "second hit" badge is stamped with this version, so any write, from
    whichever path (package import, per-sample upload, admin delete, pedigree change),
    makes the next read rebuild it.
    """
    await ensure_clickhouse_variant_tables(assembly_name)
    await _execute(
        f"INSERT INTO {_structural_table_name(assembly_name, 'family_data_version')} (family_guid, token) VALUES",
        data=[(family_uuid, secrets.randbits(63))],
    )


async def get_family_structural_variant_data_version(assembly_name: str, family_uuid: str) -> str:
    """A fingerprint that changes whenever the family's structural variants change.

    Read like :func:`get_family_small_variant_data_version`: ``0:0`` for a family whose
    SVs were never written.
    """
    await ensure_clickhouse_variant_tables(assembly_name)
    return await _family_data_version(
        _structural_table_name(assembly_name, "family_data_version"), family_uuid
    )



# Every column of ``SNV_INDEL/entries``, in the order of the rows the writer builds
# (``clickhouse_variant_rows._small_variant_entry_rows``). The writer writes these, and a rewrite stages and writes back
# exactly these (``small_variant_entry_rewrite``), so a row it does not change is copied as
# stored. A column added to the table belongs here.
SMALL_VARIANT_ENTRY_COLUMNS: tuple[str, ...] = (
    "key",
    "variantId",
    "annotation_version",
    "annotationSetHash",
    "project_guid",
    "family_guid",
    "xpos",
    "chrom",
    "pos",
    "ref",
    "alt",
    "allele_keys",
    "source",
    "rsid",
    "is_gnomad_gt_5_percent",
    "is_annotated_in_any_gene",
    "gene_symbols",
    "primary_gene",
    "primary_gene_id",
    "transcripts",
    "filters",
    "qual",
    "calls.sampleId",
    "calls.gt",
    "calls.gq",
    "calls.dp",
    "calls.ab",
    "calls.af",
    "calls.ad",
    "calls.ps",
    "calls.filters",
    "calls.metrics",
    "sign",
)
_SMALL_VARIANT_ENTRY_COLUMN_LIST = ", ".join(f"`{column}`" for column in SMALL_VARIANT_ENTRY_COLUMNS)


async def refresh_family_small_variant_summaries(
    assembly_name: str,
    family_uuid: str,
) -> None:
    await ensure_clickhouse_variant_tables(assembly_name)
    # It moves the data version, which the carrier summary checks its contribution against.
    await _before_entries_write(assembly_name, family_uuid)
    params: dict[str, Any] = {"family_guid": family_uuid}
    for suffix in ("family_variant_summary", "family_sample_variant_summary"):
        await _execute(
            f"ALTER TABLE {_small_table_name(assembly_name, suffix)} DELETE WHERE family_guid = %(family_guid)s SETTINGS mutations_sync = 1",
            params,
        )

    # The family variant summary is a diagnostic count, so it excludes imputed
    # callsets (glimpse2/shapeit) — matching the live-fallback query in
    # _fetch_small_variant_summary and the default of the per-family variant list.
    params["imputed_sources"] = tuple(IMPUTED_SMALL_VARIANT_SOURCES)
    # Per-sample counts from the one genotype classification: a haploid "1" or a
    # "2/2" is homozygous alt, a "1/2" heterozygous, and a haploid "0" is not a variant.
    is_alt = clickhouse_genotype_condition("gt", ALT_CLASSES, param="gt_alt", params=params)
    is_het = clickhouse_genotype_condition("gt", {HET}, param="gt_het", params=params)
    is_hom = clickhouse_genotype_condition("gt", {HOM_ALT}, param="gt_hom", params=params)

    await _execute(
        f"""
        INSERT INTO {_small_table_name(assembly_name, 'family_variant_summary')} (
            family_guid,
            project_guid,
            total_variants,
            snv_count,
            indel_count
        )
        SELECT
            family_guid,
            project_guid,
            countDistinct(key) AS total_variants,
            countDistinctIf(key, length(ref) = 1 AND length(alt) = 1) AS snv_count,
            countDistinctIf(key, NOT (length(ref) = 1 AND length(alt) = 1)) AS indel_count
        FROM {_small_table_name(assembly_name, 'entries')}
        WHERE family_guid = %(family_guid)s
          AND sign = 1
          AND lowerUTF8(source) NOT IN %(imputed_sources)s
        GROUP BY family_guid, project_guid
        """,
        params,
    )
    await _execute(
        f"""
        INSERT INTO {_small_table_name(assembly_name, 'family_sample_variant_summary')} (
            family_guid,
            project_guid,
            sample_id,
            non_ref_count,
            het_count,
            hom_alt_count
        )
        SELECT
            family_guid,
            project_guid,
            sample_id,
            countDistinctIf(key, {is_alt}) AS non_ref_count,
            countDistinctIf(key, {is_het}) AS het_count,
            countDistinctIf(key, {is_hom}) AS hom_alt_count
        FROM {_small_table_name(assembly_name, 'entries')}
        ARRAY JOIN `calls.sampleId` AS sample_id, `calls.gt` AS gt
        WHERE family_guid = %(family_guid)s
          AND sign = 1
          AND lowerUTF8(source) NOT IN %(imputed_sources)s
        GROUP BY family_guid, project_guid, sample_id
        """,
        params,
    )
    # A refresh follows every re-insert and is the one storage call the snapshot restore
    # makes after rewriting `entries` directly, so it also stands for that write.
    await bump_family_small_variant_data_version(assembly_name, family_uuid)



async def _write_family_cohort_sites(
    assembly_name: str, family_uuid: str, *, keys: Sequence[int] | None = None
) -> None:
    """Write the family's ``SV/cohort_sites`` rows of the SVs ``keys`` names, or of all its SVs,
    from its live ``entries`` rows (``cohort_site_rows``). A row written twice counts once (the
    count reads distinct families and samples), so the insert may be retried."""
    params: dict[str, Any] = {"family_guid": family_uuid}
    family_rows = ["e.family_guid = %(family_guid)s", "e.sign = 1"]
    if keys is not None:
        family_rows.append("e.key IN %(cohort_site_keys)s")
        params["cohort_site_keys"] = tuple(keys)
    rows = cohort_site_rows(assembly_name, family_rows, params=params)
    await _execute(
        f"INSERT INTO {_structural_table_name(assembly_name, 'cohort_sites')} ({', '.join(COHORT_SITE_COLUMNS)}) {rows}",
        params,
    )


async def _rebuild_family_cohort_sites(assembly_name: str, family_uuid: str) -> None:
    """Write the family's ``SV/cohort_sites`` rows again from its ``entries``, after a write that
    adds or removes copies of its rows under its projects."""
    await _execute(
        f"ALTER TABLE {_structural_table_name(assembly_name, 'cohort_sites')} DELETE "
        "WHERE family_guid = %(family_guid)s SETTINGS mutations_sync = 1",
        {"family_guid": family_uuid},
    )
    await _write_family_cohort_sites(assembly_name, family_uuid)



# Every column of ``SV/entries``: what a copy of a family's rows to another of its projects
# writes (:func:`copy_family_variants_to_projects`). A column added to the table belongs here.
STRUCTURAL_VARIANT_ENTRY_COLUMNS: tuple[str, ...] = (
    "key",
    "variantId",
    "project_guid",
    "family_guid",
    "chrom",
    "start",
    "end",
    "svType",
    "source",
    "gene_symbols",
    "calls.sampleId",
    "calls.gt",
    "calls.qual",
    "calls.readSupport",
    "calls.filter",
    "calls.ps",
    "calls.cn",
    *SV_ANNOTATION_FILTER_COLUMNS,
    "sign",
)
_SMALL = "small"
