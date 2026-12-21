"""A family's SV and small-variant lists sorted by a column, on real ClickHouse: read page by page,
the pages hold every match once, in the column's order (``variant_list_sort``).

For each sortable SV column, ascending and descending, the pages of the list (its native page
and the page of a search that keeps its candidates in Python) and its CSV export hold the SVs in
the order an oracle sorts them in Python: by the column's value, empty values last, then by
chromosome (1 to 22, X, Y, M), start and storage key, all in the sort's direction. The SVs tie on
every column, and on position, so each tie-break decides some places. The small-variant list's
position sort is walked the same way, with two alleles at one position.

The variants are synthetic: a trio, ``PROBAND``, ``MOTHER`` and ``FATHER``. Skipped unless
``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import uuid4

import pytest

from backend.tests.integration.test_sv_annotation_filters_in_sql_integration import _context as _sv_context
from backend.tests._family_variant_patching import patch_family_variant_name
from backend.app.services import clickhouse_family_small_reads

pytestmark = pytest.mark.integration

_ASSEMBLY = "GRCh38"
_PAGE_SIZE = 7
_CHROMOSOMES = ("10", "2", "X", "1")
_TYPES = ("DEL", "DUP", "BND", "INS")


def _sv_records() -> list[Any]:
    """30 SVs: four share each locus (chr, start), so the position ties; each column's value
    cycles on its own period, with empty values (no gene, no control frequency, a
    translocation's length)."""
    from backend.app.services.clickhouse_variant_records import StructuralVariantCall, StructuralVariantRecord

    records = []
    for index in range(30):
        start = 1_000_000 + 1_000 * (index // 4)
        sv_type = _TYPES[index % 4]
        control_af = (None, 0.01, 0.002, 0.01, None)[index % 5]
        records.append(
            StructuralVariantRecord(
                variant_key=None,
                variant_id=f"sv-sort-{index:02d}",
                chr=_CHROMOSOMES[(index // 4) % 4],
                start=start,
                end=start + 500 * (index % 3 + 1),
                sv_type=sv_type,
                source=("sniffles", "hificnv", "spectre")[index % 3],
                remote_chr=None,
                remote_start=None,
                remote_end=None,
                sv_len=None if index % 6 == 5 else 500 * (index % 2 + 1),
                filters=["PASS"],
                gene_symbols=([], ["GENEB"], ["GENEA"], ["GENEA", "GENEB"], ["geneC"])[index % 5],
                annotations=[{"info": {} if control_af is None else {"Allele_Freq_ALL_Control": control_af}}],
                calls=[StructuralVariantCall(sample="PROBAND", gt="0/1", qual=20.0, read_support=4, filter="PASS")],
            )
        )
    return records


def _chromosome_rank(chrom: str) -> int:
    from backend.app.services.clickhouse_variant_ids import _xpos

    return _xpos(chrom, 0) // 1_000_000_000


def _sv_value(record: Any, column: str) -> Any:
    """The value the list shows in ``column`` for ``record``, as written."""
    from backend.app.services.family_variant_filters import is_translocation_sv_type, structural_variant_length

    info = record.annotations[0]["info"]
    return {
        "position": None,
        "end": record.end,
        "length": None
        if is_translocation_sv_type(record.sv_type)
        else structural_variant_length(sv_len=record.sv_len, start=record.start, end=record.end),
        "type": record.sv_type,
        "source": record.source,
        "gene": record.gene_symbols[0] if record.gene_symbols else None,
        "control_af": info.get("Allele_Freq_ALL_Control"),
    }[column]


def _sv_oracle(records: list[Any], family_uuid: str, column: str, descending: bool) -> list[str]:
    """The SV ids in ``column``'s order, sorted here: the column's value with empty ones last,
    then chromosome rank, start and storage key, all in the sort's direction."""
    from backend.app.services.clickhouse_variant_ids import structural_variant_key

    def tie(record: Any) -> tuple[Any, ...]:
        key = structural_variant_key(_ASSEMBLY, family_uuid, record.variant_id, source=record.source)
        return _chromosome_rank(record.chr), record.chr, record.start, key

    valued = [record for record in records if _sv_value(record, column) is not None]
    empty = [record for record in records if _sv_value(record, column) is None]
    valued.sort(key=lambda record: (_sv_value(record, column), *tie(record)), reverse=descending)
    empty.sort(key=tie, reverse=descending)
    return [record.variant_id for record in (*valued, *empty)]


def _walked(served_pages: list[Any]) -> list[str]:
    return [str(variant.id) for page in served_pages for variant in page.variants]


def test_every_sortable_sv_column_pages_in_its_order(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.core.clickhouse import close_clickhouse_client
    from backend.app.services.clickhouse_family_variants import (
        export_family_structural_variants,
        get_family_structural_variants_page,
    )
    from backend.app.services.clickhouse_variant_storage import (
        delete_family_structural_variants,
        ensure_clickhouse_variant_tables,
        insert_structural_variant_records,
    )
    from backend.app.services.family_variant_filters import StructuralVariantQueryFilters
    from backend.app.services.variant_list_sort import STRUCTURAL_VARIANT_SORT_COLUMNS, ListSort
    from backend.tests._sv_fakes import stub_sv_postgres_lookups

    family_uuid, project = str(uuid4()), str(uuid4())
    context = _sv_context(family_uuid, project)
    records = _sv_records()
    stub_sv_postgres_lookups(monkeypatch)

    async def no_counts(_context: Any, _records: Any, _uncounted: Any) -> dict:
        return {}

    patch_family_variant_name(monkeypatch, "_fetch_structural_recurrence_map", no_counts)
    # The native page, and a search whose type filter (every type) the SQL does not apply.
    paths: dict[str, dict[str, Any]] = {"native": {}, "candidates": {"variant_type": ",".join(_TYPES)}}

    async def _read(filters: dict[str, Any], sort: Any) -> tuple[list[str], list[str]]:
        pages = []
        for page in range(1, len(records) // _PAGE_SIZE + 3):
            pages.append(
                await get_family_structural_variants_page(
                    None,  # type: ignore[arg-type]
                    context=context,
                    page=page,
                    page_size=_PAGE_SIZE,
                    filters=StructuralVariantQueryFilters(page=page, page_size=_PAGE_SIZE, sort=sort, **filters),
                )
            )
        export = await export_family_structural_variants(
            None,  # type: ignore[arg-type]
            context=context,
            filters=StructuralVariantQueryFilters(page=1, page_size=0, sort=sort, **filters),
        )
        return _walked(pages), [str(row.id) for row in export.rows]

    async def _run() -> dict[tuple[str, str, bool], tuple[list[str], list[str]]]:
        try:
            await ensure_clickhouse_variant_tables(_ASSEMBLY)
            await insert_structural_variant_records(_ASSEMBLY, family_uuid, [project], records)
            out = {}
            for path, filters in paths.items():
                for column in STRUCTURAL_VARIANT_SORT_COLUMNS:
                    for descending in (False, True):
                        out[(path, column, descending)] = await _read(filters, ListSort(column, descending))
                out[(path, "default", False)] = await _read(filters, None)
            await delete_family_structural_variants(_ASSEMBLY, family_uuid)
            return out
        finally:
            await close_clickhouse_client()

    reads = asyncio.run(_run())
    mismatched = {}
    for (path, column, descending), (walked, exported) in reads.items():
        expected = _sv_oracle(records, family_uuid, "position" if column == "default" else column, descending)
        if walked != expected or exported != expected:
            mismatched[(path, column, descending)] = (walked, exported, expected)
    assert mismatched == {}
    # Not vacuous: the natural chromosome order differs from the text order, and each column
    # sorts differently from the position.
    position = _sv_oracle(records, family_uuid, "position", False)
    assert [_chromosome_rank(record.chr) for record in records[::4]][:4] == [10, 2, 23, 1]
    for column in STRUCTURAL_VARIANT_SORT_COLUMNS[1:]:
        assert _sv_oracle(records, family_uuid, column, False) != position, column


def _small_records() -> list[Any]:
    """24 small variants on chr1, chr2, chr10 and chrX, two alleles at each of some positions."""
    from backend.app.services.clickhouse_variant_records import SmallVariantCall, SmallVariantRecord

    records = []
    for index in range(24):
        chrom = _CHROMOSOMES[index % 4]
        pos = 5_000_000 + 100 * (index // 8)
        alt = "T" if index % 8 < 4 else "G"
        records.append(
            SmallVariantRecord(
                variant_key=None,
                variant_id=f"{chrom}-{pos}-C-{alt}",
                chr=chrom,
                start=pos,
                end=pos,
                ref="C",
                alt=alt,
                source="clair3",
                rsid=None,
                filters=["PASS"],
                gene_symbols=[],
                annotations=[],
                calls=[SmallVariantCall(sample="ENG1_PROBAND", gt="0/1", gq=50.0, dp=30, af=[0.5], ad=[15, 15], ps=None)],
                qual=50.0,
            )
        )
    return records


def test_the_small_variant_position_sort_pages_in_its_order() -> None:
    from backend.app.services.clickhouse_variant_ids import _xpos, small_variant_key
    from backend.app.services.clickhouse_variant_storage import (
        delete_family_small_variants,
        ensure_clickhouse_variant_tables,
        insert_small_variant_records,
    )
    from backend.app.services.family_variant_filters import SmallVariantQueryFilters
    from backend.app.services.variant_list_sort import ListSort
    from backend.tests.integration.test_small_variant_filter_parity_clickhouse import _close_stores, _context

    family_uuid, project = str(uuid4()), str(uuid4())
    context = _context(family_uuid, project, str(uuid4()))
    records = _small_records()
    filters = SmallVariantQueryFilters(page=1, page_size=_PAGE_SIZE)

    async def _walk(sort: Any) -> list[str]:
        walked: list[str] = []
        for offset in range(0, len(records) + _PAGE_SIZE, _PAGE_SIZE):
            page = await clickhouse_family_small_reads._fetch_small_variant_rows(
                context, filters, limit=_PAGE_SIZE, offset=offset, sort=sort, annotated=False
            )
            walked += [record.variant_id for record in page]
        return walked

    async def _run() -> dict[str, list[str]]:
        try:
            await ensure_clickhouse_variant_tables(_ASSEMBLY)
            await insert_small_variant_records(_ASSEMBLY, family_uuid, [project], records)
            out = {
                "default": await _walk(None),
                "ascending": await _walk(ListSort("position")),
                "descending": await _walk(ListSort("position", descending=True)),
                "unpaged descending": [
                    record.variant_id
                    for record in await clickhouse_family_small_reads._fetch_small_variant_rows(
                        context, filters, sort=ListSort("position", descending=True), annotated=False
                    )
                ],
            }
            await delete_family_small_variants(_ASSEMBLY, family_uuid)
            return out
        finally:
            await _close_stores()

    reads = asyncio.run(_run())
    ascending = [
        record.variant_id
        for record in sorted(
            records, key=lambda record: (_xpos(record.chr, record.start), small_variant_key(_ASSEMBLY, record.variant_id))
        )
    ]
    assert reads == {
        "default": ascending,
        "ascending": ascending,
        "descending": ascending[::-1],
        "unpaged descending": ascending[::-1],
    }
    # Two alleles share each position: the key decides their order.
    assert len({(record.chr, record.start) for record in records}) == len(records) // 2
