"""The SV summary counts every SV of the family on real ClickHouse, with no row cap.

SVs of several chromosomes, types, callers and sizes (one without a stored SVLEN, one without a
caller) are written to a family; the summary read (``_fetch_structural_variant_rows`` in track
mode, then ``summarize_structural_variants``, as ``get_family_structural_variant_summary_for_user``
does) holds the counts the browser computed from the rows: the total, each (chromosome, type,
caller, size bin) cell. A family of more SVs than the browser's 100,000-row cap is counted by
the same read (no limit is passed).

Synthetic data only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job
sets it.
"""

from __future__ import annotations

from collections import Counter
from typing import Any
from uuid import uuid4

import pytest

from backend.tests.integration._datastores import fresh_family, proband_context, run_closing_stores

pytestmark = pytest.mark.integration

_ASSEMBLY = "GRCh38"

# (chromosome, type, caller, SVLEN or None, expected bin)
_SVS: tuple[tuple[str, str, str | None, int | None, int], ...] = (
    ("1", "DEL", "sniffles", -5_000, 4),
    ("1", "DEL", "sniffles", -50, 2),
    ("1", "DUP", "hificnv", 2_000_000, 7),
    ("2", "INS", "sniffles", 300, 3),
    ("X", "DEL", None, None, 3),  # no SVLEN: END - POS (the record's span of 150), no caller
    ("X", "INV", "sniffles", 10, 1),
)


def _sv(index: int, chrom: str, sv_type: str, source: str | None, sv_len: int | None) -> Any:
    from backend.app.services.clickhouse_variant_records import StructuralVariantCall, StructuralVariantRecord

    start = 1_000_000 + 10_000 * index
    return StructuralVariantRecord(
        variant_key=None, variant_id=f"sv-{index}", chr=chrom, start=start, end=start + (abs(sv_len) if sv_len else 150),
        sv_type=sv_type, source=source, remote_chr=None, remote_start=None, remote_end=None, sv_len=sv_len,
        filters=["PASS"], gene_symbols=[], annotations=[{}],
        calls=[StructuralVariantCall(sample="PROBAND", gt="0/1", qual=50.0, read_support=None, filter="PASS")],
    )


def test_the_summary_counts_every_sv_of_the_family() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.clickhouse_family_variants import _fetch_structural_variant_rows
    from backend.app.services.clickhouse_variant_storage import (
        ensure_clickhouse_variant_tables,
        insert_structural_variant_records,
    )
    from backend.app.services.clickhouse_variant_storage import delete_family_structural_variants
    from backend.app.services.family_variant_filters import StructuralVariantQueryFilters
    from backend.app.services.structural_variant_summary import summarize_structural_variants

    async def _scenario() -> Any:
        async with get_postgres_sessionmaker()() as session:
            family_uuid = await fresh_family(session, f"sv-summary-{uuid4().hex[:12]}")
            await session.commit()
        project = str(uuid4())
        context = proband_context(family_uuid, "sv-summary-family", project)
        await ensure_clickhouse_variant_tables(_ASSEMBLY)
        # The six SVs, repeated so the family holds more than one page of rows.
        copies = 400
        records = [
            _sv(copy * len(_SVS) + i, chrom, sv_type, source, sv_len)
            for copy in range(copies)
            for i, (chrom, sv_type, source, sv_len, _bin) in enumerate(_SVS)
        ]
        await insert_structural_variant_records(_ASSEMBLY, family_uuid, [project], records)
        try:
            rows = await _fetch_structural_variant_rows(
                context, StructuralVariantQueryFilters(page=1, page_size=1), track_mode=True
            )
            return summarize_structural_variants(rows), copies
        finally:
            await delete_family_structural_variants(_ASSEMBLY, family_uuid)

    summary, copies = run_closing_stores(_scenario, init_schema=True)
    expected = Counter(
        {(chrom, sv_type, source or "unknown", expected_bin): copies for chrom, sv_type, source, _len, expected_bin in _SVS}
    )
    assert summary.total == copies * len(_SVS)
    assert {(c.chr, c.type, c.source, c.length_bin): c.count for c in summary.cells} == dict(expected)
