from __future__ import annotations

import asyncio
import logging
import secrets
from typing import Any, Collection, Sequence

from ..core.clickhouse import execute_clickhouse_statement as _execute
from ..core.coga_logging import describe_error
from ..core.config import settings
from .variant_query_common import IMPUTED_SMALL_VARIANT_SOURCES, _collect_annotations, _decode_json_payload
from .clickhouse_variant_records import (
    SmallVariantRecord,
    StoredStructuralVariantRow,
    StructuralVariantCall,
    StructuralVariantRecord,
)
from .clickhouse_interval_tracks import interval_data_version_table_ddl, interval_table_ddl
from .clickhouse_variant_ids import (
    FAMILY_BUCKET_PARTITION,
    _expected_clickhouse_variant_tables,
    _require_clickhouse_identifier,
    _small_table_name,
    _structural_table_name,
    family_data_version,
)
from .clickhouse_variant_rows import (
    ENTRY_TRANSCRIPTS_TYPE,
    PreparedSmallVariant,
    SharedRowsIdentity,
    _normalized_project_ids,
    _small_annotation_version,
    _structural_variant_entry_rows,
    prepare_small_variants,
    small_variant_rows,
)
from .genotypes import ALT_CLASSES, HET, HOM_ALT, clickhouse_genotype_condition
from .sv_annotation_info import SV_ANNOTATION_FILTER_COLUMNS
from .sv_cohort_recurrence import COHORT_SITE_COLUMNS, cohort_site_rows
from .variant_carrier_summary import (
    carrier_generations_table_ddl,
    carriers_table_ddl,
    detach_family_variant_carriers,
)

logger = logging.getLogger(__name__)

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
        for statement in statements:
            await _execute(statement)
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


async def delete_family_small_variants(
    assembly_name: str,
    family_uuid: str,
    *,
    source: str | None = None,
) -> None:
    await begin_family_small_variant_write(assembly_name, family_uuid)
    params: dict[str, Any] = {"family_guid": family_uuid}
    if source is not None:
        # Source-scoped delete: only clear this callset's entries (e.g. re-importing
        # the glimpse2 dataset must not wipe the clair3 annotated SNVs, and vice
        # versa). The summary tables have no source column, so they are rebuilt from the
        # surviving entries: every project's summary rows count its entries as they are
        # after every write, which is what lets the family's reads take them for its
        # counts. The refresh also moves the data version.
        params["source"] = source
        await _execute(
            f"ALTER TABLE {_small_table_name(assembly_name, 'entries')} DELETE "
            "WHERE family_guid = %(family_guid)s AND source = %(source)s "
            "SETTINGS mutations_sync = 1",
            params,
        )
        await refresh_family_small_variant_summaries(assembly_name, family_uuid)
        return
    for suffix in (
        "entries",
        "family_variant_summary",
        "family_sample_variant_summary",
    ):
        await _execute(
            f"ALTER TABLE {_small_table_name(assembly_name, suffix)} DELETE WHERE family_guid = %(family_guid)s SETTINGS mutations_sync = 1",
            params,
        )
    # And what a rewrite of the family's rows left staged (one whose rows could not be put back).
    await drop_staged_family_small_variant_entries(assembly_name, family_uuid)
    await bump_family_small_variant_data_version(assembly_name, family_uuid)


async def drop_staged_family_small_variant_entries(assembly_name: str, family_uuid: str) -> None:
    """Drop the family's partition of ``SNV_INDEL/entries_staging`` (small_variant_entry_rewrite)."""
    await ensure_clickhouse_variant_tables(assembly_name)
    await _execute(
        f"ALTER TABLE {_small_table_name(assembly_name, 'entries_staging')} DROP PARTITION %(family_guid)s",
        {"family_guid": family_uuid},
    )


async def delete_family_structural_variants(
    assembly_name: str,
    family_uuid: str,
    *,
    source: str | None = None,
) -> None:
    """Delete the family's structural variants: every source's, or exactly ``source``'s.

    The ``entries`` rows go first, then the ``variants/details``, ``key_lookup`` and
    ``cohort_sites`` rows of the same scope. These tables are family-scoped, and each row
    belongs to one caller's call: the key hashes the family and the source
    (``structural_variant_key``), and every row carries ``family_guid`` and ``source``. So the
    scope that deletes a source's entries deletes exactly the rows those entries had, and no
    other caller's. The details and the lookup are sorted by the family first, so their index
    finds the family's rows; ``cohort_sites``, sorted by position, is narrow enough to read
    whole.
    """
    await ensure_clickhouse_variant_tables(assembly_name)
    params: dict[str, Any] = {"family_guid": family_uuid}
    scope = "family_guid = %(family_guid)s"
    if source is not None:
        scope += " AND source = %(source)s"
        params["source"] = source
    try:
        for suffix in ("entries", "variants/details", "key_lookup", "cohort_sites"):
            await _execute(
                f"ALTER TABLE {_structural_table_name(assembly_name, suffix)} DELETE "
                f"WHERE {scope} SETTINGS mutations_sync = 1",
                params,
            )
    finally:
        await bump_family_structural_variant_data_version(assembly_name, family_uuid)


# The variants one lookup of stored shared rows names: a query's text holds its bound values,
# and ClickHouse refuses one longer than ``max_query_size`` (256 KiB at the least), which some
# 3,500 of these tuples fill. A batch of the import's 10,000 records is looked up in five.
_SHARED_ROWS_PER_LOOKUP = 2_000


async def _stored_shared_rows(
    assembly_name: str, annotation_version: str, variants: Sequence[PreparedSmallVariant]
) -> set[SharedRowsIdentity]:
    """The identities of those of ``variants`` whose shared rows are stored for
    ``annotation_version``. Read in ``annotation_index``, which a write inserts last of them,
    by its sort key, so that a lookup reads the granules at the variants' positions alone."""
    lookups = sorted({(variant.chrom, variant.pos, variant.key, variant.annotation_set_hash) for variant in variants})
    stored: set[SharedRowsIdentity] = set()
    for start in range(0, len(lookups), _SHARED_ROWS_PER_LOOKUP):
        rows = await _execute(
            f"""
            SELECT key, annotationSetHash, rsid
            FROM {_small_table_name(assembly_name, 'variants/annotation_index')}
            WHERE annotation_version = %(annotation_version)s
              AND (chrom, pos, key, annotationSetHash) IN %(variants)s
            """,
            {
                "annotation_version": annotation_version,
                "variants": tuple(lookups[start : start + _SHARED_ROWS_PER_LOOKUP]),
            },
        )
        stored.update((int(key), int(set_hash), rsid) for key, set_hash, rsid in rows or [])
    return stored


async def insert_small_variant_records(
    assembly_name: str,
    family_uuid: str,
    project_ids: Sequence[str],
    records: Sequence[SmallVariantRecord],
    *,
    annotation_version: str | None = None,
    staged_from: int | None = None,
) -> None:
    """Write ``records``, a batch of a write in steps that the caller has begun
    (:func:`begin_family_small_variant_write`) and ends with the summary refresh: the shared
    variant details, annotations and their indexes, and the family's ``entries`` rows, each
    table's in one insert. With ``staged_from`` the family's rows go to the family's partition
    of ``entries_staging`` instead, numbered from it in the order of ``records``, for the
    rewrite that merges them into the stored rows (a per-sample upload:
    ``small_variant_entry_rewrite``); such a batch writes no ``entries`` row.

    A variant whose shared rows are stored already, for its annotation set and rsID, gets
    its ``entries`` rows alone (:func:`_stored_shared_rows`). The shared rows go in first,
    ``annotation_index`` last of them: a variant's ``annotation_index`` row is how a later
    write finds every shared row of it stored. The ``entries`` rows follow, so each finds its
    shared rows written."""
    await ensure_clickhouse_variant_tables(assembly_name)
    version = _small_annotation_version(annotation_version)
    # Preparing and building a batch's rows is CPU work, more than parsing its VCF lines: it
    # runs in a worker thread, so the event loop serves other requests meanwhile.
    variants = await asyncio.to_thread(prepare_small_variants, assembly_name, records)
    stored = await _stored_shared_rows(assembly_name, version, variants)
    rows = await asyncio.to_thread(
        small_variant_rows,
        assembly_name,
        family_uuid,
        project_ids,
        variants,
        annotation_version=version,
        stored=stored,
    )
    if rows.details:
        await _execute(
            f"""
            INSERT INTO {_small_table_name(assembly_name, 'variants/details')} (
                key,
                variantId,
                annotation_version,
                annotationSetHash,
                chrom,
                pos,
                ref,
                alt,
                rsid,
                annotationsJson
            ) VALUES
            """,
            data=rows.details,
        )
    if rows.annotations:
        await _execute(
            f"""
            INSERT INTO {_small_table_name(assembly_name, 'variants/annotations')} (
                key,
                variantId,
                annotation_version,
                annotationSetHash,
                annotationHash,
                chrom,
                pos,
                ref,
                alt,
                gene_symbol,
                gene_id,
                transcript_id,
                hgvsc,
                hgvsp,
                impact,
                effects,
                canonical,
                mane_select,
                mane_plus_clinical,
                lof,
                gnomad_af,
                gnomad_exomes_af,
                gnomad_genomes_af,
                gnomad_popmax_af,
                topmed_af,
                gnomad_ac,
                gnomad_hom_count,
                gnomad_hemi_count,
                cadd_phred,
                revel,
                spliceai_max,
                sift,
                polyphen
            ) VALUES
            """,
            data=rows.annotations,
        )
    if rows.gene_index:
        await _execute(
            f"""
            INSERT INTO {_small_table_name(assembly_name, 'variants/gene_index')} (
                key,
                variantId,
                annotation_version,
                annotationSetHash,
                gene_term,
                chrom,
                pos,
                ref,
                alt
            ) VALUES
            """,
            data=rows.gene_index,
        )
    if rows.annotation_index:
        await _execute(
            f"""
            INSERT INTO {_small_table_name(assembly_name, 'variants/annotation_index')} (
                key,
                variantId,
                annotation_version,
                annotationSetHash,
                chrom,
                pos,
                ref,
                alt,
                rsid,
                gene_symbols,
                gene_ids,
                hgvsc_values,
                hgvsp_values,
                impacts,
                effects,
                has_canonical,
                has_mane_select,
                has_mane_plus_clinical,
                has_lof,
                max_gnomad_af,
                max_gnomad_exomes_af,
                max_gnomad_genomes_af,
                max_gnomad_popmax_af,
                max_topmed_af,
                max_gnomad_ac,
                max_gnomad_hom_count,
                max_gnomad_hemi_count,
                max_cadd_phred,
                max_revel,
                max_spliceai
            ) VALUES
            """,
            data=rows.annotation_index,
        )
    if not rows.entries:
        return
    if staged_from is None:
        await _execute(
            f"INSERT INTO {_small_table_name(assembly_name, 'entries')} ({_SMALL_VARIANT_ENTRY_COLUMN_LIST}) VALUES",
            data=rows.entries,
        )
    else:
        # Each variant has a row for every project in turn: a row is numbered by its record, so
        # that of one identity's rows the later record's is numbered higher, in this batch or the next.
        rows_per_variant = len(rows.entries) // len(variants)
        await _execute(
            f"INSERT INTO {_small_table_name(assembly_name, 'entries_staging')} "
            f"({_SMALL_VARIANT_ENTRY_COLUMN_LIST}, staged, seq) VALUES",
            data=[
                (*row, "uploaded", staged_from + index // rows_per_variant) for index, row in enumerate(rows.entries)
            ],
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


async def insert_structural_variant_records(
    assembly_name: str,
    family_uuid: str,
    project_ids: Sequence[str],
    records: Sequence[StructuralVariantRecord],
) -> None:
    await ensure_clickhouse_variant_tables(assembly_name)
    detail_rows, lookup_rows, entry_rows = _structural_variant_entry_rows(
        assembly_name,
        family_uuid,
        project_ids,
        records,
    )
    if detail_rows:
        await _execute(
            f"""
            INSERT INTO {_structural_table_name(assembly_name, 'variants/details')} (
                key,
                variantId,
                family_guid,
                chrom,
                start,
                end,
                svType,
                source,
                remoteChrom,
                remoteStart,
                remoteEnd,
                svLen,
                filters,
                annotationsJson
            ) VALUES
            """,
            data=detail_rows,
        )
    if lookup_rows:
        await _execute(
            f"INSERT INTO {_structural_table_name(assembly_name, 'key_lookup')} (family_guid, variantId, source, key) VALUES",
            data=lookup_rows,
        )
    if entry_rows:
        await _execute(
            f"""
            INSERT INTO {_structural_table_name(assembly_name, 'entries')} (
                key,
                variantId,
                project_guid,
                family_guid,
                chrom,
                start,
                end,
                svType,
                source,
                gene_symbols,
                `calls.sampleId`,
                `calls.gt`,
                `calls.qual`,
                `calls.readSupport`,
                `calls.filter`,
                `calls.ps`,
                `calls.cn`,
                {', '.join(SV_ANNOTATION_FILTER_COLUMNS)},
                sign
            ) VALUES
            """,
            data=entry_rows,
        )
        await _write_family_cohort_sites(assembly_name, family_uuid, keys=sorted({row[0] for row in entry_rows}))
        await bump_family_structural_variant_data_version(assembly_name, family_uuid)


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


async def replace_family_structural_variants(
    assembly_name: str,
    family_uuid: str,
    project_ids: Sequence[str],
    records: Sequence[StructuralVariantRecord],
    *,
    source: str | None = None,
) -> None:
    await delete_family_structural_variants(assembly_name, family_uuid, source=source)
    if records:
        await insert_structural_variant_records(assembly_name, family_uuid, project_ids, records)


def _indexed_value(values: Any, index: int) -> Any:
    return values[index] if isinstance(values, (list, tuple)) and index < len(values) else None


async def fetch_family_structural_variant_rows(
    assembly_name: str,
    family_uuid: str,
    *,
    source: str | None = None,
) -> list[StoredStructuralVariantRow]:
    """The family's live SV rows exactly as stored, for a write path that rewrites them.

    The scope is the one :func:`delete_family_structural_variants` deletes: the family, and
    exactly ``source`` when it is given. No project, sample or display filter applies and
    nothing is normalised, so a row written back from here is the row that was stored.
    The details come from their latest version (``FINAL``), read for the family and these
    rows' keys only: the details' sort key, so the index narrows the read to the family's
    own rows. A key's details row is its family's, as the key hashes the family. Two live
    rows of one SV in one project, which a merge would collapse to one, come back as one
    row with the calls of both, taking a sample's call from the row with more calls.
    """
    await ensure_clickhouse_variant_tables(assembly_name)
    entries_table = _structural_table_name(assembly_name, "entries")
    details_table = _structural_table_name(assembly_name, "variants/details")
    params: dict[str, Any] = {"family_guid": family_uuid}
    source_clause = ""
    if source is not None:
        source_clause = " AND source = %(source)s"
        params["source"] = source
    rows = await _execute(
        f"""
        SELECT
            e.project_guid, e.key, e.variantId, e.source, e.chrom, e.start, e.end, e.svType,
            e.gene_symbols, e.`calls.sampleId`, e.`calls.gt`, e.`calls.qual`,
            e.`calls.readSupport`, e.`calls.filter`, e.`calls.ps`, e.`calls.cn`,
            d.remoteChrom, d.remoteStart, d.remoteEnd, d.svLen, d.filters, d.annotationsJson
        FROM (
            SELECT *
            FROM {entries_table}
            WHERE family_guid = %(family_guid)s AND sign = 1{source_clause}
        ) AS e
        LEFT JOIN (
            SELECT key, remoteChrom, remoteStart, remoteEnd, svLen, filters, annotationsJson
            FROM {details_table} FINAL
            WHERE family_guid = %(family_guid)s AND key IN (
                SELECT key
                FROM {entries_table}
                WHERE family_guid = %(family_guid)s AND sign = 1{source_clause}
            )
        ) AS d ON d.key = e.key
        ORDER BY e.project_guid, e.source, e.key, length(e.`calls.sampleId`) DESC
        """,
        params,
    )
    stored: list[StoredStructuralVariantRow] = []
    by_identity: dict[tuple[str, str, int], StoredStructuralVariantRow] = {}
    for (
        project_guid,
        key,
        variant_id,
        row_source,
        chrom,
        start,
        end,
        sv_type,
        gene_symbols,
        sample_ids,
        gts,
        quals,
        read_supports,
        call_filters,
        phase_sets,
        copy_numbers,
        remote_chrom,
        remote_start,
        remote_end,
        sv_len,
        filters,
        annotations_json,
    ) in rows or []:
        calls: list[StructuralVariantCall] = []
        for index, sample_id in enumerate(sample_ids or []):
            qual = _indexed_value(quals, index)
            read_support = _indexed_value(read_supports, index)
            phase_set = _indexed_value(phase_sets, index)
            copy_number = _indexed_value(copy_numbers, index)
            calls.append(
                StructuralVariantCall(
                    sample=str(sample_id),
                    gt=str(_indexed_value(gts, index) or ""),
                    qual=None if qual is None else float(qual),
                    read_support=None if read_support is None else int(read_support),
                    filter=_indexed_value(call_filters, index),
                    phase_set=None if phase_set is None else int(phase_set),
                    copy_number=None if copy_number is None else int(copy_number),
                )
            )
        identity = (str(project_guid), str(row_source), int(key))
        existing = by_identity.get(identity)
        if existing is not None:
            known = {call.sample for call in existing.record.calls}
            existing.record.calls.extend(call for call in calls if call.sample not in known)
            continue
        row = StoredStructuralVariantRow(
            project_id=str(project_guid),
            record=StructuralVariantRecord(
                variant_key=int(key),
                variant_id=str(variant_id),
                chr=str(chrom),
                start=int(start),
                end=int(end),
                sv_type=str(sv_type or ""),
                source=str(row_source),
                remote_chr=None if remote_chrom in (None, "") else str(remote_chrom),
                remote_start=None if remote_start is None else int(remote_start),
                remote_end=None if remote_end is None else int(remote_end),
                sv_len=None if sv_len is None else int(sv_len),
                filters=[str(value) for value in filters or []],
                gene_symbols=[str(value) for value in gene_symbols or []],
                annotations=_collect_annotations(_decode_json_payload(annotations_json)),
                calls=calls,
            ),
        )
        by_identity[identity] = row
        stored.append(row)
    return stored


class StructuralVariantsNotRestored(RuntimeError):
    """A rewrite of the family's structural variants failed after its delete, and the rows
    it deleted could not be written back either (``rewrite_family_structural_variants``):
    the family's SV rows of ``source`` (of every source when None) may be partly written
    or missing. Raised from the rewrite's own error; the caller marks the family for what
    may be missing."""

    def __init__(self, *, source: str | None) -> None:
        super().__init__(
            "A failed write of the family's structural variants could not put back the rows "
            "it had deleted: they may be partly written or missing"
        )
        self.source = source


class SmallVariantsNotRestored(RuntimeError):
    """A rewrite of the family's small variants failed after its delete, and the rows it
    deleted could not be written back either: the family's small-variant rows of ``source``
    (of every source when None) may be partly written or missing. Raised from the
    rewrite's own error by a caller that puts the rows back itself (the admin's deletion of
    a sample); the caller marks the family for what may be missing."""

    def __init__(self, *, source: str | None) -> None:
        super().__init__(
            "A failed write of the family's small variants could not put back the rows it had "
            "deleted: they may be partly written or missing"
        )
        self.source = source


async def _write_family_structural_variant_rows(
    assembly_name: str,
    family_uuid: str,
    rows: Sequence[StoredStructuralVariantRow],
    *,
    source: str | None,
) -> None:
    """Delete the family's SV rows (exactly ``source``'s, or all), then write ``rows``, each
    under its own project."""
    await delete_family_structural_variants(assembly_name, family_uuid, source=source)
    records_by_project: dict[str, list[StructuralVariantRecord]] = {}
    for row in rows:
        records_by_project.setdefault(row.project_id, []).append(row.record)
    for project_id, records in records_by_project.items():
        await insert_structural_variant_records(assembly_name, family_uuid, [project_id], records)


async def rewrite_family_structural_variants(
    assembly_name: str,
    family_uuid: str,
    rows: Sequence[StoredStructuralVariantRow],
    *,
    source: str | None = None,
    stored: Sequence[StoredStructuralVariantRow],
) -> None:
    """Replace the family's SV rows (exactly ``source``'s, or all) with ``rows``.

    The write side of :func:`fetch_family_structural_variant_rows`: it deletes what that
    read covers, then writes each row under its own project. ``stored`` is that read, the
    rows the delete removes, as the caller read them under the family's variant-write lock.

    ClickHouse has no transactions, so a write that fails after the delete (an insert
    error, a value a column cannot hold, ClickHouse failing part-way) puts them back:
    the scope is deleted again, with whatever the failed write had stored, and
    ``stored`` is written, and the write's error is raised with the family's rows as they
    were. When they cannot be put back either, ``StructuralVariantsNotRestored`` is raised
    from the write's error: the scope may then be partly written or missing, and the
    caller marks the family for it. A write that fails in its delete is put back the same
    way, as how far the delete got is not known.
    """
    try:
        await _write_family_structural_variant_rows(assembly_name, family_uuid, rows, source=source)
    except Exception as write_error:
        try:
            await _write_family_structural_variant_rows(
                assembly_name, family_uuid, stored, source=source
            )
        except Exception:
            logger.warning(
                "A failed rewrite of a family's structural variants could not put back the "
                "rows it deleted",
                exc_info=True,
            )
            raise StructuralVariantsNotRestored(source=source) from write_error
        raise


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
_STRUCTURAL = "structural"


def _project_scoped_entry_tables(assembly_name: str) -> tuple[tuple[str, str, tuple[str, ...]], ...]:
    """The tables that hold a family's rows once per project of the family, as ``(variant
    type, table, columns)``.

    Every writer stores each of its rows under each project the family is linked to, or under
    ``unassigned`` when it has none (``_normalized_project_ids``), and every reader reads the
    rows of the family's projects only. The family's other rows name no project (the SV
    details and key lookup), or are counted from these (the small-variant summaries)."""
    return (
        (_SMALL, _small_table_name(assembly_name, "entries"), SMALL_VARIANT_ENTRY_COLUMNS),
        (_STRUCTURAL, _structural_table_name(assembly_name, "entries"), STRUCTURAL_VARIANT_ENTRY_COLUMNS),
    )


async def _family_rows_by_source_and_project(table: str, family_uuid: str) -> dict[str, dict[str, int]]:
    """How many of the family's rows ``table`` holds, per callset (``source``) and project."""
    rows = await _execute(
        f"SELECT source, project_guid, count() FROM {table} "
        "WHERE family_guid = %(family_guid)s AND sign = 1 GROUP BY source, project_guid",
        {"family_guid": family_uuid},
    )
    stored: dict[str, dict[str, int]] = {}
    for source, project, count in rows or []:
        stored.setdefault(str(source), {})[str(project)] = int(count)
    return stored


def _copy_origin(stored: dict[str, int], linked: Collection[str]) -> str | None:
    """The project whose rows of a callset the other projects' copies are made from: of the
    projects the family is linked to, whose rows every write of the family keeps current, the
    one with the most rows. When none of them holds the callset, the rows of a family in no
    project (``unassigned``, where every write of such a family keeps them): an import that
    links it to its first project copies them from there. None when neither holds it: rows that
    only other projects hold are no current copy, as no write of the family keeps them current."""
    candidates = [project for project in stored if project in linked] or [
        project for project in stored if project == _normalized_project_ids([])[0]
    ]
    if not candidates:
        return None
    return max(sorted(candidates), key=lambda project: stored[project])


async def family_has_project_scoped_variants(assembly_name: str, family_uuid: str) -> bool:
    """Whether the family has small or structural variant rows on ``assembly_name``, under any
    project. An assembly whose tables were never made has none: they are not made here."""
    dataset = _require_clickhouse_identifier(assembly_name)
    tables = {
        f"{dataset}/SNV_INDEL/entries": _small_table_name(assembly_name, "entries"),
        f"{dataset}/SV/entries": _structural_table_name(assembly_name, "entries"),
    }
    made = await _execute(
        "SELECT name FROM system.tables WHERE database = %(database)s AND name IN %(names)s",
        {"database": settings.clickhouse_database, "names": tuple(tables)},
    )
    for (name,) in made or []:
        table = tables[str(name)]
        rows = await _execute(
            f"SELECT 1 FROM {table} WHERE family_guid = %(family_guid)s AND sign = 1 LIMIT 1",
            {"family_guid": family_uuid},
        )
        if rows:
            return True
    return False


async def copy_family_variants_to_projects(
    assembly_name: str,
    family_uuid: str,
    *,
    project_ids: Sequence[str],
    linked_project_ids: Sequence[str],
) -> bool:
    """Store the family's small and structural variants under every project of
    ``project_ids`` (``unassigned`` when it is empty) before the family is linked to them:
    the first step of a change of its projects. Returns whether anything was written.

    ``linked_project_ids`` are the projects the family is linked to until the change commits.
    Their rows are current: every write of the family's variants writes under each of them.
    Per callset (``source``), one project's rows (:func:`_copy_origin`) are copied:

    * to a project the family is not linked to yet, in place of any rows it holds there:
      those can only be left over from a change that did not finish, and no write has kept
      them current since;
    * to a linked project that holds none of the callset: an import that adds a project to a
      family links it first and writes only the callsets it imports.

    A linked project's rows are never deleted here, so a step that fails part-way leaves every
    project the family is linked to as it was: a copy whose insert fails removes what it may
    have written of the callset (:func:`_copy_callset`). The rows of the projects the family
    leaves go once it has left them (:func:`prune_family_variant_projects`). The caller holds
    the family's variant-write locks, both types (``family_variant_write_lock``).
    """
    await ensure_clickhouse_variant_tables(assembly_name)
    await _before_entries_write(assembly_name, family_uuid)
    targets = _normalized_project_ids(project_ids)
    linked = set(_normalized_project_ids(linked_project_ids))
    written: set[str] = set()
    try:
        for kind, table, columns in _project_scoped_entry_tables(assembly_name):
            by_source = await _family_rows_by_source_and_project(table, family_uuid)
            for source, stored in sorted(by_source.items()):
                origin = _copy_origin(stored, linked)
                if origin is None:
                    continue
                for project in targets:
                    if project == origin or (project in linked and project in stored):
                        continue
                    params = {"family_guid": family_uuid, "source": source, "origin": origin, "project": project}
                    await _copy_callset(table, columns, params, replace=project in stored)
                    written.add(kind)
    finally:
        # What was copied is counted, and its cached reads dropped, also when the copy of a
        # later callset failed.
        if _SMALL in written:
            # Counted per project from the entries; it moves the data version too.
            await refresh_family_small_variant_summaries(assembly_name, family_uuid)
        if _STRUCTURAL in written:
            await _rebuild_family_cohort_sites(assembly_name, family_uuid)
            await bump_family_structural_variant_data_version(assembly_name, family_uuid)
    return bool(written)


async def _copy_callset(table: str, columns: Sequence[str], params: dict[str, Any], *, replace: bool) -> None:
    """Copy the family's rows of one callset (``params["source"]``) from the project
    ``params["origin"]`` to ``params["project"]``, deleting first what the project holds of it
    when ``replace``.

    ClickHouse writes an ``INSERT … SELECT`` in blocks, so one that fails may have written part
    of the callset, and the project held none of it before: a part no reader can tell from
    the whole, which a later copy would leave as it is in a project the family is linked to.
    So what the project holds of the callset goes again, and the insert's error is raised. A
    delete that fails as well is logged by its kind. The insert is not retried on a transient
    error: it may have taken effect before its answer was lost, and a second run would store
    the callset twice."""
    delete = (
        f"ALTER TABLE {table} DELETE WHERE family_guid = %(family_guid)s "
        "AND project_guid = %(project)s AND source = %(source)s "
        "SETTINGS mutations_sync = 1"
    )
    if replace:
        await _execute(delete, params)
    selected = ", ".join("%(project)s" if column == "project_guid" else f"`{column}`" for column in columns)
    try:
        await _execute(
            f"INSERT INTO {table} ({', '.join(f'`{column}`' for column in columns)}) "
            f"SELECT {selected} FROM {table} "
            "WHERE family_guid = %(family_guid)s AND project_guid = %(origin)s "
            "AND source = %(source)s AND sign = 1",
            params,
            retry=False,
        )
    except Exception:
        try:
            await _execute(delete, params)
        except Exception as cleanup_error:  # noqa: BLE001 - the insert's error is raised; no values logged
            logger.warning(
                "Could not remove what a failed copy of a family's callset to a project wrote: %s",
                describe_error(cleanup_error),
            )
        raise


async def prune_family_variant_projects(
    assembly_name: str,
    family_uuid: str,
    *,
    project_ids: Sequence[str],
) -> bool:
    """Delete the family's small and structural variant rows stored under any project but
    ``project_ids`` (``unassigned`` when it is empty): the last step of a change of its
    projects, once the family has left the others. Returns whether anything was deleted.

    No reader of the family looks there, so such rows only take room, and a family linked to
    that project again later gets a fresh copy (:func:`copy_family_variants_to_projects`).
    The caller holds the family's variant-write locks, both types.
    """
    await ensure_clickhouse_variant_tables(assembly_name)
    params: dict[str, Any] = {
        "family_guid": family_uuid,
        "keep": tuple(_normalized_project_ids(project_ids)),
    }
    deleted: set[str] = set()
    for kind, table, _columns in _project_scoped_entry_tables(assembly_name):
        left = await _execute(
            f"SELECT 1 FROM {table} WHERE family_guid = %(family_guid)s "
            "AND project_guid NOT IN %(keep)s LIMIT 1",
            params,
        )
        if not left:
            continue
        if kind == _SMALL:
            await _before_entries_write(assembly_name, family_uuid)
        await _execute(
            f"ALTER TABLE {table} DELETE WHERE family_guid = %(family_guid)s "
            "AND project_guid NOT IN %(keep)s SETTINGS mutations_sync = 1",
            params,
        )
        deleted.add(kind)
    if _SMALL in deleted:
        await refresh_family_small_variant_summaries(assembly_name, family_uuid)
    if _STRUCTURAL in deleted:
        await _rebuild_family_cohort_sites(assembly_name, family_uuid)
        await bump_family_structural_variant_data_version(assembly_name, family_uuid)
    return bool(deleted)


async def count_family_small_variants(
    assembly_name: str,
    family_uuid: str,
    *,
    project_ids: Sequence[str] | None = None,
    source: str | None = None,
) -> int:
    await ensure_clickhouse_variant_tables(assembly_name)
    clauses = ["family_guid = %(family_guid)s", "sign = 1"]
    params: dict[str, Any] = {"family_guid": family_uuid}
    if project_ids:
        clauses.append("project_guid IN %(project_ids)s")
        params["project_ids"] = tuple(_normalized_project_ids(project_ids))
    if source is not None:
        clauses.append("source = %(source)s")
        params["source"] = source
    rows = await _execute(
        f"""
        SELECT count()
        FROM (
            SELECT key
            FROM {_small_table_name(assembly_name, 'entries')}
            WHERE {' AND '.join(clauses)}
            GROUP BY key
        )
        """,
        params,
    )
    return int(rows[0][0]) if rows else 0


async def family_small_variant_call_samples(
    assembly_name: str,
    family_uuid: str,
    *,
    source: str,
) -> set[str]:
    """The ID of every sample a call of the family's ``source`` rows names."""
    await ensure_clickhouse_variant_tables(assembly_name)
    rows = await _execute(
        f"""
        SELECT DISTINCT sample_id
        FROM {_small_table_name(assembly_name, 'entries')}
        ARRAY JOIN `calls.sampleId` AS sample_id
        WHERE family_guid = %(family_guid)s AND sign = 1 AND source = %(source)s
        """,
        {"family_guid": family_uuid, "source": source},
    )
    return {str(row[0]) for row in rows if row[0]}


async def count_family_small_variants_by_sample(
    assembly_name: str,
    family_uuid: str,
    *,
    sample_ids: Sequence[str],
    project_ids: Sequence[str] | None = None,
) -> dict[str, int]:
    deduped_sample_ids = list(dict.fromkeys(str(sample_id).strip() for sample_id in sample_ids if str(sample_id).strip()))
    if not deduped_sample_ids:
        return {}
    await ensure_clickhouse_variant_tables(assembly_name)
    clauses = [
        "family_guid = %(family_guid)s",
        "sign = 1",
        "sample_id IN %(sample_ids)s",
    ]
    params: dict[str, Any] = {
        "family_guid": family_uuid,
        "sample_ids": tuple(deduped_sample_ids),
    }
    if project_ids:
        clauses.append("project_guid IN %(project_ids)s")
        params["project_ids"] = tuple(_normalized_project_ids(project_ids))
    is_alt = clickhouse_genotype_condition("gt", ALT_CLASSES, param="gt_alt", params=params)
    rows = await _execute(
        f"""
        SELECT sample_id, countDistinctIf(key, {is_alt})
        FROM {_small_table_name(assembly_name, 'entries')}
        ARRAY JOIN `calls.sampleId` AS sample_id, `calls.gt` AS gt
        WHERE {' AND '.join(clauses)}
        GROUP BY sample_id
        """,
        params,
    )
    return {str(sample_id): int(count) for sample_id, count in rows}


async def count_family_structural_variants(
    assembly_name: str,
    family_uuid: str,
    *,
    project_ids: Sequence[str] | None = None,
    source: str | None = None,
) -> int:
    await ensure_clickhouse_variant_tables(assembly_name)
    clauses = ["family_guid = %(family_guid)s", "sign = 1"]
    params: dict[str, Any] = {"family_guid": family_uuid}
    if project_ids:
        clauses.append("project_guid IN %(project_ids)s")
        params["project_ids"] = tuple(_normalized_project_ids(project_ids))
    if source is not None:
        clauses.append("source = %(source)s")
        params["source"] = source
    rows = await _execute(
        f"""
        SELECT count()
        FROM (
            SELECT key
            FROM {_structural_table_name(assembly_name, 'entries')}
            WHERE {' AND '.join(clauses)}
            GROUP BY key
        )
        """,
        params,
    )
    return int(rows[0][0]) if rows else 0


async def count_family_structural_variants_by_sample(
    assembly_name: str,
    family_uuid: str,
    *,
    sample_ids: Sequence[str],
    project_ids: Sequence[str] | None = None,
    source: str | None = None,
) -> dict[str, int]:
    deduped_sample_ids = list(dict.fromkeys(str(sample_id).strip() for sample_id in sample_ids if str(sample_id).strip()))
    if not deduped_sample_ids:
        return {}
    await ensure_clickhouse_variant_tables(assembly_name)
    clauses = [
        "family_guid = %(family_guid)s",
        "sign = 1",
        "sampleId IN %(sample_ids)s",
    ]
    params: dict[str, Any] = {
        "family_guid": family_uuid,
        "sample_ids": tuple(deduped_sample_ids),
    }
    if project_ids:
        clauses.append("project_guid IN %(project_ids)s")
        params["project_ids"] = tuple(_normalized_project_ids(project_ids))
    if source is not None:
        clauses.append("source = %(source)s")
        params["source"] = source
    rows = await _execute(
        f"""
        SELECT sampleId, countDistinct(key)
        FROM {_structural_table_name(assembly_name, 'entries')}
        ARRAY JOIN `calls.sampleId` AS sampleId
        WHERE {' AND '.join(clauses)}
        GROUP BY sampleId
        """,
        params,
    )
    return {str(sample_id): int(count) for sample_id, count in rows}


async def list_clickhouse_variant_assemblies() -> list[str]:
    rows = await _execute(
        """
        SELECT name
        FROM system.tables
        WHERE database = %(database)s
          AND (name LIKE %(small_pattern)s OR name LIKE %(structural_pattern)s)
        """,
        {
            "database": settings.clickhouse_database,
            "small_pattern": "%/SNV_INDEL/%",
            "structural_pattern": "%/SV/%",
        },
    )
    assemblies = {
        table_name.split("/", 1)[0]
        for (table_name,) in rows
        if isinstance(table_name, str) and "/" in table_name
    }
    return sorted(assemblies)


async def get_clickhouse_variant_storage_status(assembly_name: str) -> dict[str, Any]:
    dataset = _require_clickhouse_identifier(assembly_name)
    expected_tables = _expected_clickhouse_variant_tables(dataset)
    table_names = tuple(table_name for _variant_type, _kind, table_name in expected_tables)
    params = {
        "database": settings.clickhouse_database,
        "table_names": table_names,
    }
    table_rows = await _execute(
        """
        SELECT name, engine
        FROM system.tables
        WHERE database = %(database)s
          AND name IN %(table_names)s
        """,
        params,
    )
    part_rows = await _execute(
        """
        SELECT table, sum(rows) AS row_count, sum(bytes_on_disk) AS bytes_on_disk
        FROM system.parts
        WHERE active
          AND database = %(database)s
          AND table IN %(table_names)s
        GROUP BY table
        """,
        params,
    )
    mutation_rows = await _execute(
        """
        SELECT table, countIf(NOT is_done) AS pending_mutations
        FROM system.mutations
        WHERE database = %(database)s
          AND table IN %(table_names)s
        GROUP BY table
        """,
        params,
    )

    table_engines = {str(name): str(engine) for name, engine in table_rows}
    table_metrics = {
        str(name): {
            "row_count": int(row_count or 0),
            "bytes_on_disk": int(bytes_on_disk or 0),
        }
        for name, row_count, bytes_on_disk in part_rows
    }
    table_mutations = {
        str(name): int(pending_mutations or 0) for name, pending_mutations in mutation_rows
    }

    tables: list[dict[str, Any]] = []
    missing_tables: list[str] = []
    total_rows = 0
    total_bytes_on_disk = 0
    pending_mutations = 0
    small_variant_rows = 0
    structural_variant_rows = 0

    for variant_type, kind, table_name in expected_tables:
        exists = table_name in table_engines
        metrics = table_metrics.get(table_name, {})
        row_count = int(metrics.get("row_count") or 0)
        bytes_on_disk = int(metrics.get("bytes_on_disk") or 0)
        table_pending_mutations = int(table_mutations.get(table_name) or 0)
        if not exists:
            missing_tables.append(table_name)
        total_rows += row_count
        total_bytes_on_disk += bytes_on_disk
        pending_mutations += table_pending_mutations
        if table_name == f"{dataset}/SNV_INDEL/entries":
            small_variant_rows = row_count
        elif table_name == f"{dataset}/SV/entries":
            structural_variant_rows = row_count
        tables.append(
            {
                "name": table_name,
                "variant_type": variant_type,
                "kind": kind,
                "exists": exists,
                "engine": table_engines.get(table_name),
                "row_count": row_count,
                "bytes_on_disk": bytes_on_disk,
                "pending_mutations": table_pending_mutations,
            }
        )

    health = "missing"
    if not missing_tables:
        health = "mutating" if pending_mutations else "ready"

    return {
        "assembly_name": dataset,
        "health": health,
        "expected_table_count": len(expected_tables),
        "existing_table_count": len(expected_tables) - len(missing_tables),
        "missing_tables": missing_tables,
        "pending_mutations": pending_mutations,
        "total_rows": total_rows,
        "total_bytes_on_disk": total_bytes_on_disk,
        "small_variant_rows": small_variant_rows,
        "structural_variant_rows": structural_variant_rows,
        "tables": tables,
    }


async def ensure_clickhouse_variant_storage_ready(assembly_name: str) -> dict[str, Any]:
    await ensure_clickhouse_variant_tables(assembly_name)
    return await get_clickhouse_variant_storage_status(assembly_name)


# A non-empty term on at least one of the gene_symbols / gene_ids arrays makes a
# key "gene-bearing" — i.e. it contributes at least one row to gene_index. Used
# both to rebuild the index and to detect drift between it and annotation_index.
_GENE_BEARING_KEY_PREDICATE = (
    "arrayExists(term -> length(term) > 0, "
    "arrayMap(t -> lowerUTF8(t), arrayConcat(gene_symbols, gene_ids)))"
)


async def _gene_bearing_annotation_key_count(annotation_index_table: str) -> int:
    rows = await _execute(
        f"SELECT uniqExact(key) FROM {annotation_index_table} WHERE {_GENE_BEARING_KEY_PREDICATE}"
    )
    return int(rows[0][0]) if rows and rows[0] else 0


async def _distinct_key_count(table: str) -> int:
    rows = await _execute(f"SELECT uniqExact(key) FROM {table}")
    return int(rows[0][0]) if rows and rows[0] else 0


# CHECK TABLE, as the ClickHouse client hands its result back. clickhouse-connect runs
# CHECK as a command and splits the tab-separated body on tabs only. A part-by-part result
# (check_query_single_value_result = 0) therefore arrives as ONE flattened row, each next
# part starting with the newline left in front of its path, and a table without active
# parts as a single empty value. Read row by row, a table would be judged on its first part
# alone, and a table without parts would raise IndexError. The helpers below read every shape.
_CHECK_PASSED = {"1": True, "true": True, "0": False, "false": False}
_TSV_ESCAPES = {"\\": "\\", "t": "\t", "n": "\n", "r": "\r", "0": "\0", "'": "'", "b": "\b", "f": "\f"}


def _tsv_unescape(value: str) -> str:
    out: list[str] = []
    chars = iter(value)
    for char in chars:
        if char == "\\":
            escaped = next(chars, "")
            out.append(_TSV_ESCAPES.get(escaped, "\\" + escaped))
        else:
            out.append(char)
    return "".join(out)


def _read_check_verdict(rows: Any) -> bool | None:
    """The single value of ``CHECK TABLE … check_query_single_value_result = 1``: the
    server's verdict on the whole table, every active part. None when it cannot be read."""
    try:
        (row,) = list(rows or [])
        (value,) = list(row)
    except (TypeError, ValueError):
        return None
    return _CHECK_PASSED.get(str(value).strip().lower())


def _read_check_parts(rows: Any) -> list[tuple[str, bool, str]] | None:
    """The part-by-part result of ``CHECK TABLE … check_query_single_value_result = 0``:
    one ``(part_path, passed, message)`` per active part, whatever row shape the client
    returned (rows of three fields, or the one flattened row); ``[]`` for a table without
    active parts. None when the output is not that result.

    Tab-separated values escape tabs and newlines, so re-joining the fields on tabs and
    the rows on newlines restores the text the server sent.
    """
    try:
        text = "\n".join(
            "\t".join("" if field is None else str(field) for field in row) for row in rows or []
        )
    except TypeError:
        return None
    parts: list[tuple[str, bool, str]] = []
    for line in text.split("\n"):
        if not line:
            continue
        fields = line.split("\t")
        passed = _CHECK_PASSED.get(fields[1].strip().lower()) if len(fields) == 3 else None
        if passed is None or not fields[0]:
            return None
        parts.append((fields[0], passed, _tsv_unescape(fields[2])))
    return parts


def _maintenance_query_settings() -> dict[str, int]:
    """Extended execution timeout for non-interactive ClickHouse maintenance queries."""
    return {"max_execution_time": int(settings.clickhouse_snapshot_timeout_seconds)}


async def _check_table_parts(qualified_table: str) -> list[tuple[str, bool, str]] | None:
    """Every active part of a table with its CHECK TABLE result (see _read_check_parts)."""
    return _read_check_parts(
        await _execute(
            f"CHECK TABLE {qualified_table} SETTINGS check_query_single_value_result = 0",
            retry=False,
            query_settings=_maintenance_query_settings(),
        )
    )


async def _check_table(qualified_table: str) -> dict[str, Any]:
    """CHECK TABLE one table: ``passed``, ``failed_parts`` and ``messages``.

    The verdict is the server's own for the whole table (one value, whatever the number
    of parts), so it never rests on how a list was read. Only a table that did not pass
    is checked part by part, to name its failed parts. A result that cannot be read never
    passes: it is reported as not passed, with the reason.
    """
    verdict = _read_check_verdict(
        await _execute(
            f"CHECK TABLE {qualified_table} SETTINGS check_query_single_value_result = 1",
            retry=False,
            query_settings=_maintenance_query_settings(),
        )
    )
    if verdict is True:
        return {"passed": True, "failed_parts": 0, "messages": []}
    parts = await _check_table_parts(qualified_table)
    if verdict is None and parts and all(passed for _path, passed, _message in parts):
        # The verdict could not be read, but every part was, and every part passed.
        return {"passed": True, "failed_parts": 0, "messages": []}
    failed = [
        f"{path}: {message or '(no message)'}" for path, passed, message in parts or [] if not passed
    ]
    if verdict is None:
        messages = failed or ["CHECK TABLE returned a result that could not be read."]
    else:
        messages = failed or [
            "CHECK TABLE failed the table, and its failed parts could not be listed."
        ]
    return {
        "passed": False,
        # A failing verdict means at least one part failed, listed or not.
        "failed_parts": max(len(failed), 1 if verdict is False else 0),
        "messages": messages,
    }


async def rebuild_small_variant_gene_index(assembly_name: str) -> dict[str, Any]:
    dataset = _require_clickhouse_identifier(assembly_name)
    await ensure_clickhouse_variant_tables(dataset)
    gene_index_table = _small_table_name(dataset, "variants/gene_index")
    rebuild_table = _small_table_name(dataset, "variants/gene_index_rebuild")
    annotation_index_table = _small_table_name(dataset, "variants/annotation_index")

    # Build into a shadow table and atomically swap it in, so gene/panel queries
    # never observe an empty gene_index during the rebuild (the window a plain
    # TRUNCATE + INSERT leaves open). The swap relies on the Atomic database
    # engine's EXCHANGE TABLES.
    await _execute(f"DROP TABLE IF EXISTS {rebuild_table} SYNC")
    await _execute(f"CREATE TABLE {rebuild_table} AS {gene_index_table}")
    try:
        await _execute(
            f"""
            INSERT INTO {rebuild_table} (
                key, variantId, annotation_version, annotationSetHash,
                gene_term, chrom, pos, ref, alt
            )
            SELECT DISTINCT
                key, variantId, annotation_version, annotationSetHash,
                gene_term, chrom, pos, ref, alt
            FROM {annotation_index_table}
            ARRAY JOIN arrayDistinct(
                arrayFilter(
                    term -> length(term) > 0,
                    arrayMap(term -> lowerUTF8(term), arrayConcat(gene_symbols, gene_ids))
                )
            ) AS gene_term
            """,
            retry=False,
            query_settings=_maintenance_query_settings(),
        )
        # Never swap a bad index over good data: the shadow must pass its part
        # checks, every part of it, and cover exactly the gene-bearing keys of
        # annotation_index.
        shadow_check = await _check_table(rebuild_table)
        if not shadow_check["passed"]:
            raise RuntimeError(
                f"gene_index rebuild produced {shadow_check['failed_parts']} corrupt part(s) "
                f"({'; '.join(shadow_check['messages'])}); not swapping"
            )
        rebuilt_keys = await _distinct_key_count(rebuild_table)
        source_keys = await _gene_bearing_annotation_key_count(annotation_index_table)
        if rebuilt_keys != source_keys:
            raise RuntimeError(
                "gene_index rebuild key mismatch: "
                f"{rebuilt_keys} rebuilt vs {source_keys} gene-bearing annotation keys; not swapping"
            )
        await _execute(f"EXCHANGE TABLES {gene_index_table} AND {rebuild_table}")
    finally:
        # After a successful swap this holds the old index; after a failure it
        # holds the rejected rebuild. Either way it is safe to drop.
        await _execute(f"DROP TABLE IF EXISTS {rebuild_table} SYNC")
    return await get_clickhouse_variant_storage_status(dataset)


async def check_clickhouse_variant_integrity(assembly_name: str) -> dict[str, Any]:
    """Detect ClickHouse corruption before it surfaces as query 500s.

    Runs three guards over an assembly's variant tables:
      * ``CHECK TABLE`` on each read-path table to find corrupt active parts
        (e.g. the UNKNOWN_CODEC / CHECKSUM_DOESNT_MATCH failures that only break
        gene/panel queries), every part judged, a table without parts passing
        (``_check_table``);
      * a scan of ``system.detached_parts`` for ``broken-on-start`` parts, which
        signal storage-volume damage even when the live read path looks intact;
      * a key-count comparison between ``gene_index`` and the gene-bearing keys of
        ``annotation_index`` it is derived from, to catch a stale/partial index.
    """
    dataset = _require_clickhouse_identifier(assembly_name)
    expected = _expected_clickhouse_variant_tables(dataset)
    data_tables = [name for _variant_type, kind, name in expected if kind == "table"]
    params = {
        "database": settings.clickhouse_database,
        "table_names": tuple(data_tables),
    }

    existing_rows = await _execute(
        """
        SELECT name FROM system.tables
        WHERE database = %(database)s AND name IN %(table_names)s
        """,
        params,
    )
    existing = {str(name) for (name,) in existing_rows}

    table_checks: list[dict[str, Any]] = []
    corrupt = False
    for name in data_tables:
        if name not in existing:
            table_checks.append(
                {"name": name, "exists": False, "passed": None, "failed_parts": 0, "messages": []}
            )
            continue
        # Every active part is judged; a table without parts passes (nothing to check).
        checked = await _check_table(f"{settings.clickhouse_database}.`{name}`")
        if not checked["passed"]:
            corrupt = True
        table_checks.append(
            {
                "name": name,
                "exists": True,
                "passed": checked["passed"],
                "failed_parts": checked["failed_parts"],
                "messages": checked["messages"][:5],
            }
        )

    detached_rows = await _execute(
        """
        SELECT table, reason, count() AS broken_parts
        FROM system.detached_parts
        WHERE database = %(database)s AND table IN %(table_names)s AND reason != ''
        GROUP BY table, reason
        ORDER BY table, reason
        """,
        params,
    )
    detached_broken_parts: list[dict[str, Any]] = [
        {"table": str(table), "reason": str(reason), "count": int(count or 0)}
        for table, reason, count in detached_rows
    ]

    consistency = await _gene_index_consistency(dataset, existing)

    existing_data_tables = [name for name in data_tables if name in existing]
    notes: list[str] = []
    if not existing_data_tables:
        status = "missing"
        notes.append("No variant tables exist for this assembly.")
    elif corrupt:
        status = "corrupt"
        notes.append("One or more active parts failed CHECK TABLE — rebuild or restore affected tables.")
    elif detached_broken_parts or (consistency["checked"] and not consistency["consistent"]):
        status = "degraded"
        if detached_broken_parts:
            total = sum(item["count"] for item in detached_broken_parts)
            notes.append(
                f"{total} detached broken part(s) found — investigate storage-volume health."
            )
        if consistency["checked"] and not consistency["consistent"]:
            notes.append(
                "gene_index keys differ from annotation_index — rebuild the small-variant gene index."
            )
    else:
        status = "ok"

    return {
        "assembly_name": dataset,
        "status": status,
        "table_checks": table_checks,
        "detached_broken_parts": detached_broken_parts,
        "gene_index_consistency": consistency,
        "notes": notes,
    }


async def _gene_index_consistency(dataset: str, existing: set[str]) -> dict[str, Any]:
    gene_index = f"{dataset}/SNV_INDEL/variants/gene_index"
    annotation_index = f"{dataset}/SNV_INDEL/variants/annotation_index"
    if gene_index not in existing or annotation_index not in existing:
        return {
            "checked": False,
            "gene_index_keys": 0,
            "annotation_index_gene_keys": 0,
            "consistent": True,
            "drift": 0,
        }
    gene_index_keys = await _distinct_key_count(_small_table_name(dataset, "variants/gene_index"))
    annotation_keys = await _gene_bearing_annotation_key_count(
        _small_table_name(dataset, "variants/annotation_index")
    )
    return {
        "checked": True,
        "gene_index_keys": gene_index_keys,
        "annotation_index_gene_keys": annotation_keys,
        "consistent": gene_index_keys == annotation_keys,
        "drift": gene_index_keys - annotation_keys,
    }


async def optimize_clickhouse_variant_tables(
    assembly_name: str,
    *,
    final: bool = False,
) -> dict[str, Any]:
    dataset = _require_clickhouse_identifier(assembly_name)
    await ensure_clickhouse_variant_tables(dataset)
    optimize_targets = [
        table_name
        for _variant_type, kind, table_name in _expected_clickhouse_variant_tables(dataset)
        if kind == "table"
    ]
    for table_name in optimize_targets:
        query = f"OPTIMIZE TABLE {settings.clickhouse_database}.`{table_name}`"
        if final:
            query += " FINAL"
        await _execute(query, retry=False, query_settings=_maintenance_query_settings())
    return await get_clickhouse_variant_storage_status(dataset)
