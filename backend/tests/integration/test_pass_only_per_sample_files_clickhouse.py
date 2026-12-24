"""*Pass variants only* on a callset of one VCF per sample, read as the import reads it, on real
ClickHouse: each call is judged by its own record's FILTER, also where that record states none
(``.``, as GATK writes without a filter step).

The VCFs of a trio and of a sample taken out of the family since go through the import's own reader
into ``entries``, and the family page's search and variant summary read them. A failed call of the
sample taken out holds nothing back; a member's own does. So it is where the family's calls came
in one VCF, and one sample's file later replaced its calls in the same rows.

Synthetic values only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from backend.tests.integration.test_small_variant_filter_parity_clickhouse import (
    _ASSEMBLY,
    _HIDDEN,
    _MOTHER,
    _PROBAND,
    _Case,
    _close_stores,
    _context,
    _sql_answer,
)
from backend.tests.integration.test_small_variant_entry_rewrite_clickhouse import _call, _record as _row
from backend.tests.test_per_sample_small_variants import _merged, _readers, _record, _vcf, _write

pytestmark = pytest.mark.integration

# Each site's genotype and FILTER in each file; a file without the site has no record there.
_SITES: dict[int, dict[str, tuple[str, str]]] = {
    100: {_PROBAND: ("0/1", "."), _HIDDEN: ("0/1", "LowQual")},
    200: {_PROBAND: ("0/1", "."), _HIDDEN: ("0/1", "PASS")},
    300: {_PROBAND: ("0/1", "LowQual"), _HIDDEN: ("0/1", ".")},
    400: {_PROBAND: ("0/1", "."), _MOTHER: ("0/1", "LowQual")},
    500: {_PROBAND: ("0/1", "."), _MOTHER: ("0/0", "RefCall")},
    600: {_PROBAND: ("0/1", ".")},
}
_KEPT = {100, 200, 500, 600}


def _stored_records(folder: Path) -> list[Any]:
    files = [
        (
            sample,
            _write(
                folder / f"{sample}.vcf.gz",
                _vcf(sample, [
                    _record("chr1", pos, "A", "G", calls[sample][1], calls[sample][0])
                    for pos, calls in _SITES.items()
                    if sample in calls
                ]),
            ),
        )
        for sample in (_PROBAND, _MOTHER, _HIDDEN)
    ]
    return _merged(_readers(files))


def test_a_call_whose_file_states_no_filter_is_not_judged_by_a_sample_taken_out(tmp_path: Path) -> None:
    from backend.app.services.clickhouse_variant_storage import (
        ensure_clickhouse_variant_tables,
        insert_small_variant_records,
    )
    from backend.app.services.family_variant_statistics import get_family_small_variant_statistics

    family_uuid, project = str(uuid4()), str(uuid4())
    context = _context(family_uuid, project, str(uuid4()))
    case = _Case(filters={"pass_only": True}, expected=frozenset(f"1-{pos}-A-G" for pos in _KEPT))

    async def _run() -> tuple[dict[str, Any], Any]:
        try:
            await ensure_clickhouse_variant_tables(_ASSEMBLY)
            await insert_small_variant_records(_ASSEMBLY, family_uuid, [project], _stored_records(tmp_path))
            return await _sql_answer(context, case), await get_family_small_variant_statistics(context)
        finally:
            await _close_stores()

    answer, statistics = asyncio.run(_run())
    assert answer == {"count": True, "SQL": case.expected}
    # The patient's own call failed at one site of the six.
    proband = next(sample for sample in statistics.samples if sample.sample_id == _PROBAND)
    assert (proband.non_ref_count, proband.passing_count) == (6, 5)


# Each site's FILTER in the family's VCF, and in the file of the sample taken out since.
_REPLACED: dict[int, tuple[list[str], list[str]]] = {
    100: (["PASS"], ["LowQual"]),
    200: ([], ["LowQual"]),
    300: (["QD2;FS60"], ["PASS"]),
}


def test_a_family_vcfs_filter_stays_with_its_calls_when_one_samples_are_replaced() -> None:
    """The patient's calls are read by the family VCF's FILTER, not by that of the file that
    replaced the other sample's calls."""
    from backend.app.services import clickhouse_variant_storage as cvs
    from backend.app.services import small_variant_entry_rewrite as rw
    from backend.app.services.family_variant_statistics import get_family_small_variant_statistics

    family_uuid, project = str(uuid4()), str(uuid4())
    context = _context(family_uuid, project, str(uuid4()))
    case = _Case(filters={"pass_only": True}, expected=frozenset({"1-100-A-G", "1-200-A-G"}))
    family_vcf = [
        _row(f"1-{pos}-A-G", [_call(_PROBAND, "0/1"), _call(_HIDDEN, "0/1")], filters=site)
        for pos, (site, _) in _REPLACED.items()
    ]
    own_file = [
        _row(f"1-{pos}-A-G", [_call(_HIDDEN, "0/1", filters=own)], filters=own)
        for pos, (_, own) in _REPLACED.items()
    ]

    async def _run() -> tuple[dict[str, Any], Any]:
        try:
            await cvs.ensure_clickhouse_variant_tables(_ASSEMBLY)
            await cvs.insert_small_variant_records(_ASSEMBLY, family_uuid, [project], family_vcf)
            await rw.stage_family_small_variant_entries(_ASSEMBLY, family_uuid, source="clair3")
            await cvs.insert_small_variant_records(_ASSEMBLY, family_uuid, [project], own_file, staged_from=0)
            await rw.rewrite_staged_family_small_variants(
                _ASSEMBLY, family_uuid, source="clair3", replaced={_HIDDEN}
            )
            return await _sql_answer(context, case), await get_family_small_variant_statistics(context)
        finally:
            await _close_stores()

    answer, statistics = asyncio.run(_run())
    assert answer == {"count": True, "SQL": case.expected}
    proband = next(sample for sample in statistics.samples if sample.sample_id == _PROBAND)
    assert (proband.non_ref_count, proband.passing_count) == (3, 2)
