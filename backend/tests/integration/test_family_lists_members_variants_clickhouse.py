"""The family lists the variants its members carry, on real ClickHouse (the owner's decision of
2026-12-24).

A member taken out of the family keeps its calls in the family's rows, unless the structure edit
clears its data. A small variant or an SV that only such a member carries is left out of the
family's list and its count, and the read of one variant by its ID, which a review save and the
sign-out's drift check make, finds none. A variant a member carries is kept whoever else carries it,
and so is one that nobody carries. A sample filter that names the member taken out reads it as a
sample without a call.

Synthetic values only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py).
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

from backend.tests.integration._datastores import proband_context, run_closing_stores

pytestmark = pytest.mark.integration

_ASSEMBLY = "GRCh38"
_PROBAND, _TAKEN_OUT = "PROBAND", "FATHER1"

# The genotypes of each variant's row, by its position, and whether the family lists it.
_ROWS: dict[int, tuple[dict[str, str], bool]] = {
    81_100_100: ({_PROBAND: "0/1", _TAKEN_OUT: "0/1"}, True),
    81_100_200: ({_PROBAND: "1/1"}, True),
    81_100_300: ({_PROBAND: "1", _TAKEN_OUT: "0/0"}, True),
    81_100_400: ({_PROBAND: "0/0", _TAKEN_OUT: "0/0"}, True),
    81_100_500: ({_PROBAND: "0/0", _TAKEN_OUT: "1/1"}, False),
    81_100_600: ({_PROBAND: "./.", _TAKEN_OUT: "0/1"}, False),
    # Allele numbers of two digits, which the set of common genotypes does not hold.
    81_100_700: ({_PROBAND: "0/0", _TAKEN_OUT: "0/10"}, False),
    81_100_800: ({_PROBAND: "0/12", _TAKEN_OUT: "0/10"}, True),
    81_100_900: ({_TAKEN_OUT: "0/1"}, False),
}
_LISTED = {position for position, (_calls, listed) in _ROWS.items() if listed}


def _small(position: int, genotypes: dict[str, str]) -> Any:
    from backend.app.services.clickhouse_variant_records import SmallVariantCall, SmallVariantRecord

    return SmallVariantRecord(
        variant_key=None, variant_id=f"13-{position}-C-T", chr="13", start=position, end=position,
        ref="C", alt="T", source="clair3", rsid=None, filters=["PASS"], gene_symbols=[], annotations=[],
        calls=[
            SmallVariantCall(sample=sample, gt=gt, gq=99.0, dp=30, af=[0.5], ad=[15, 15], ps=None)
            for sample, gt in genotypes.items()
        ],
        qual=100.0,
    )


def _sv(position: int, genotypes: dict[str, str]) -> Any:
    from backend.app.services.clickhouse_variant_records import StructuralVariantCall, StructuralVariantRecord

    return StructuralVariantRecord(
        variant_key=None, variant_id=f"sv-{position}", chr="13", start=position, end=position + 50,
        sv_type="DEL", source="sniffles", remote_chr=None, remote_start=None, remote_end=None, sv_len=-50,
        filters=["PASS"], gene_symbols=[], annotations=[{}],
        calls=[
            StructuralVariantCall(sample=sample, gt=gt, qual=50.0, read_support=None, filter="PASS")
            for sample, gt in genotypes.items()
        ],
    )


def test_the_family_lists_the_small_variants_its_members_carry() -> None:
    from backend.app.services.clickhouse_family_small_reads import (
        _count_small_variant_rows_bounded,
        _fetch_small_variant_rows,
    )
    from backend.app.services.clickhouse_small_variants import get_small_variant_family_record
    from backend.app.services.clickhouse_variant_storage import (
        delete_family_small_variants,
        ensure_clickhouse_variant_tables,
        insert_small_variant_records,
    )
    from backend.app.services.family_variant_filters import SmallVariantQueryFilters

    family_uuid, project = str(uuid4()), str(uuid4())
    context = proband_context(family_uuid, "members-small", project)

    async def _listed(**filters: Any) -> set[int]:
        asked = SmallVariantQueryFilters(page=1, page_size=100, **filters)
        rows = await _fetch_small_variant_rows(context, asked)
        assert await _count_small_variant_rows_bounded(context, asked) == (len(rows), False)
        return {row.start for row in rows}

    async def _run() -> dict[str, Any]:
        await ensure_clickhouse_variant_tables(_ASSEMBLY)
        records = [_small(position, genotypes) for position, (genotypes, _listed_) in _ROWS.items()]
        await insert_small_variant_records(_ASSEMBLY, family_uuid, [project], records)
        try:
            return {
                "list": await _listed(),
                "carried by the member taken out": await _listed(sample_filters=[f"{_TAKEN_OUT}:het,hom"]),
                "not carried by them": await _listed(sample_filters=[f"{_TAKEN_OUT}:ref"]),
                "by ID": {
                    record.start
                    for record in records
                    if await get_small_variant_family_record(context, record.variant_id) is not None
                },
            }
        finally:
            await delete_family_small_variants(_ASSEMBLY, family_uuid)

    assert run_closing_stores(_run) == {
        "list": _LISTED,
        "carried by the member taken out": set(),
        "not carried by them": _LISTED,
        "by ID": _LISTED,
    }


def test_the_family_lists_the_svs_its_members_carry() -> None:
    from backend.app.services.clickhouse_family_sv_search import _fetch_structural_variant_rows
    from backend.app.services.clickhouse_variant_storage import (
        delete_family_structural_variants,
        ensure_clickhouse_variant_tables,
        insert_structural_variant_records,
    )
    from backend.app.services.family_variant_filters import StructuralVariantQueryFilters
    from backend.app.services.structural_variant_evidence import fetch_structural_variant_records

    family_uuid, project = str(uuid4()), str(uuid4())
    context = proband_context(family_uuid, "members-sv", project)
    # An SV's evidence asks Postgres only for a parent's depth over it, and no parent is linked here.
    no_session: Any = None

    async def _run() -> dict[str, set[int]]:
        await ensure_clickhouse_variant_tables(_ASSEMBLY)
        records = [_sv(position, genotypes) for position, (genotypes, _listed) in _ROWS.items()]
        await insert_structural_variant_records(_ASSEMBLY, family_uuid, [project], records)
        try:
            rows = await _fetch_structural_variant_rows(context, StructuralVariantQueryFilters(page=1, page_size=100))
            return {
                "list": {row.start for row in rows},
                "by ID": {
                    record.start
                    for record in records
                    if await fetch_structural_variant_records(no_session, context, record.variant_id)
                },
            }
        finally:
            await delete_family_structural_variants(_ASSEMBLY, family_uuid)

    assert run_closing_stores(_run) == {"list": _LISTED, "by ID": _LISTED}
