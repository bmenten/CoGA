from __future__ import annotations

import asyncio
import logging
from typing import Any, Sequence

from ..core.clickhouse import execute_clickhouse_statement as _execute
from .clickhouse_variant_ddl import (
    SMALL_VARIANT_ENTRY_COLUMNS,
    STRUCTURAL_VARIANT_ENTRY_COLUMNS,
    _SMALL_VARIANT_ENTRY_COLUMN_LIST,
    _write_family_cohort_sites,
    begin_family_small_variant_write,
    bump_family_small_variant_data_version,
    bump_family_structural_variant_data_version,
    ensure_clickhouse_variant_tables,
    family_small_variant_written_versions,
    get_assembly_small_variant_live_version,
    get_assembly_small_variant_settled_version,
    get_family_small_variant_data_version,
    get_family_small_variant_written_version,
    get_family_structural_variant_data_version,
    refresh_family_small_variant_summaries,
    small_variant_data_version_being_written,
)
from .clickhouse_variant_ids import _small_table_name, _structural_table_name
from .clickhouse_variant_maintenance import (
    check_clickhouse_variant_integrity,
    ensure_clickhouse_variant_storage_ready,
    get_clickhouse_variant_storage_status,
    list_clickhouse_variant_assemblies,
    optimize_clickhouse_variant_tables,
    rebuild_small_variant_gene_index,
)
from .clickhouse_variant_project_copy import (
    copy_family_variants_to_projects,
    count_family_small_variants,
    count_family_small_variants_by_sample,
    count_family_structural_variants,
    count_family_structural_variants_by_sample,
    family_has_project_scoped_variants,
    family_small_variant_call_samples,
    prune_family_variant_projects,
)
from .clickhouse_variant_records import (
    SmallVariantRecord,
    StoredStructuralVariantRow,
    StructuralVariantCall,
    StructuralVariantRecord,
)
from .clickhouse_variant_rows import (
    PreparedSmallVariant,
    SharedRowsIdentity,
    _small_annotation_version,
    _structural_variant_entry_rows,
    prepare_small_variants,
    small_variant_rows,
)
from .sv_annotation_info import SV_ANNOTATION_FILTER_COLUMNS
from .variant_query_common import _collect_annotations, _decode_json_payload

logger = logging.getLogger(__name__)

__all__ = [
    "SMALL_VARIANT_ENTRY_COLUMNS",
    "STRUCTURAL_VARIANT_ENTRY_COLUMNS",
    "SmallVariantRecord",
    "SmallVariantsNotRestored",
    "StoredStructuralVariantRow",
    "StructuralVariantCall",
    "StructuralVariantRecord",
    "StructuralVariantsNotRestored",
    "begin_family_small_variant_write",
    "bump_family_small_variant_data_version",
    "bump_family_structural_variant_data_version",
    "check_clickhouse_variant_integrity",
    "copy_family_variants_to_projects",
    "count_family_small_variants",
    "count_family_small_variants_by_sample",
    "count_family_structural_variants",
    "count_family_structural_variants_by_sample",
    "delete_family_small_variants",
    "delete_family_structural_variants",
    "drop_staged_family_small_variant_entries",
    "ensure_clickhouse_variant_storage_ready",
    "ensure_clickhouse_variant_tables",
    "family_has_project_scoped_variants",
    "family_small_variant_call_samples",
    "family_small_variant_written_versions",
    "fetch_family_structural_variant_rows",
    "get_assembly_small_variant_live_version",
    "get_assembly_small_variant_settled_version",
    "get_clickhouse_variant_storage_status",
    "get_family_small_variant_data_version",
    "get_family_small_variant_written_version",
    "get_family_structural_variant_data_version",
    "insert_small_variant_records",
    "insert_structural_variant_records",
    "list_clickhouse_variant_assemblies",
    "optimize_clickhouse_variant_tables",
    "prepare_small_variants",
    "prune_family_variant_projects",
    "rebuild_small_variant_gene_index",
    "refresh_family_small_variant_summaries",
    "replace_family_structural_variants",
    "rewrite_family_structural_variants",
    "small_variant_data_version_being_written",
    "small_variant_rows",
]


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



async def insert_structural_variant_records(
    assembly_name: str,
    family_uuid: str,
    project_ids: Sequence[str],
    records: Sequence[StructuralVariantRecord],
) -> None:
    """Store the family's SV ``records``: each one's details row, its key and its entries row
    in each project, then its ``cohort_sites`` rows. Rows are stored from the first insert on,
    so the family's SV data version moves whether or not the rest was stored."""
    await ensure_clickhouse_variant_tables(assembly_name)
    detail_rows, lookup_rows, entry_rows = _structural_variant_entry_rows(
        assembly_name,
        family_uuid,
        project_ids,
        records,
    )
    if not entry_rows:
        return
    try:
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
        await _execute(
            f"INSERT INTO {_structural_table_name(assembly_name, 'key_lookup')} (family_guid, variantId, source, key) VALUES",
            data=lookup_rows,
        )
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
    finally:
        await bump_family_structural_variant_data_version(assembly_name, family_uuid)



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

