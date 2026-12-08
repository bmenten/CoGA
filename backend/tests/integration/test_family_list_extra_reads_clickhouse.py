"""The two reads a family small-variant list makes beside its page answer as the reads they
replace, on real ClickHouse.

- The gene total (``_fetch_small_variant_gene_total``), read from the columns that decide a
  variant's gene, is the gene count of the records the list reads up to the count limit
  (``_gene_count(map(_gene_match_keys, _fetch_small_variant_rows(limit=_SMALL_COUNT_LIMIT)))``),
  for every request of the filter-parity test, in its trio and in its second family (a member
  with calls the record does not show, annotations no CSQ gives).
- The members without calls (``family_members_without_calls``), kept per family data version,
  are those a fresh read names: read again, the kept answer is served without a query; with a
  member hidden it leaves the member out; after a write of the family's variants it is read anew.

The families are written by the filter-parity test's fixtures (fresh families and project, its
synthetic variants). Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py).
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any
from uuid import uuid4

import pytest

from backend.tests.integration._datastores import write_small_variants
from backend.tests.integration.test_small_variant_filter_parity_clickhouse import (
    ALL_CASES,
    _FATHER,
    _MOTHER,
    _PROBAND,
    _ASSEMBLY,
    _Call,
    _Variant,
    _close_stores,
    _context,
    _csq,
    _records,
    _review_kwargs,
    _stub_lookups,
)
from backend.tests.integration import test_small_variant_filter_parity_clickhouse as _parity
from backend.tests._family_variant_patching import patch_family_variant_name
from backend.app.services import clickhouse_family_genotypes
from backend.app.services import clickhouse_family_shared
from backend.app.services import clickhouse_family_small_items
from backend.app.services import clickhouse_family_small_pages
from backend.app.services import clickhouse_family_small_reads

pytestmark = pytest.mark.integration

# The filter-parity test's families, written again for this module.
stored_family = _parity.stored_family
stored_divergences = _parity.stored_divergences


def _contexts(stored_family: dict[str, str], stored_divergences: dict[str, str]) -> dict[str, Any]:
    return {
        family: _context(stored["family_uuid"], stored["project"], stored["assembly_id"])
        for family, stored in (("trio", stored_family), ("divergences", stored_divergences))
    }


def test_the_gene_total_is_the_genes_of_the_records_the_list_reads(
    stored_family: dict[str, str], stored_divergences: dict[str, str]
) -> None:
    from backend.app.services.small_variant_gene_keys import _gene_count, _gene_match_keys
    from backend.app.services.small_variant_inheritance_pairs import _normalize_small_variant_inheritance
    from backend.app.services.variant_query_common import _SMALL_COUNT_LIMIT
    from backend.app.services.family_variant_filters import SmallVariantQueryFilters

    contexts = _contexts(stored_family, stored_divergences)

    async def _run() -> dict[Any, tuple[int, int]]:
        out: dict[Any, tuple[int, int]] = {}
        try:
            for (family, name), case in ALL_CASES.items():
                monkeypatch = pytest.MonkeyPatch()
                try:
                    _stub_lookups(monkeypatch, case)
                    filters = SmallVariantQueryFilters(page=1, page_size=100, **case.filters)
                    filters.inheritance = _normalize_small_variant_inheritance(filters.inheritance)
                    context = contexts[family]
                    scope = await clickhouse_family_small_items._resolve_small_variant_scope(
                        None, context, filters, **_review_kwargs(case)
                    )
                    if scope is None:
                        continue
                    records = await clickhouse_family_small_reads._fetch_small_variant_rows(
                        context, filters, limit=_SMALL_COUNT_LIMIT, **scope.row_filters()
                    )
                    out[(family, name)] = (
                        _gene_count(map(_gene_match_keys, records)),
                        await clickhouse_family_small_pages._fetch_small_variant_gene_total(context, filters, scope),
                    )
                finally:
                    monkeypatch.undo()
        finally:
            await _close_stores()
        return out

    answers = asyncio.run(_run())
    assert {case: totals for case, totals in answers.items() if totals[0] != totals[1]} == {}
    # The requests reach different totals, none of them by chance alone.
    assert len({listed for listed, _narrow in answers.values()}) >= 3
    assert len(answers) >= len(ALL_CASES) - 2


def test_members_without_calls_are_kept_per_data_version(
    stored_family: dict[str, str], stored_divergences: dict[str, str]
) -> None:
    from backend.app.services import small_variant_called_samples

    contexts = _contexts(stored_family, stored_divergences)
    queries: list[str] = []
    original_execute = clickhouse_family_shared._execute_clickhouse

    async def _counted(query: str, params: dict[str, Any]) -> Any:
        if "called_samples" in query:
            queries.append(query)
        return await original_execute(query, params)

    def _names(members: list[Any]) -> list[tuple[str, str | None]]:
        return [(member.sample_id, member.inheritance_reading) for member in members]

    async def _fresh(context: Any, source: str | None) -> list[tuple[str, str | None]]:
        small_variant_called_samples.forget_called_samples()
        return _names(await clickhouse_family_genotypes.family_members_without_calls(context, source=source))

    async def _kept(context: Any, source: str | None) -> list[tuple[str, str | None]]:
        return _names(await clickhouse_family_genotypes.family_members_without_calls(context, source=source))

    async def _run() -> dict[str, Any]:
        out: dict[str, Any] = {}
        try:
            for family, context in contexts.items():
                for source in (None, "glimpse2"):
                    fresh = await _fresh(context, source)
                    read = len(queries)
                    out[f"{family} {source}: kept"] = (fresh, await _kept(context, source), len(queries) - read)
                    # A member hidden: the kept answer leaves it out, as a fresh read does.
                    hidden = replace(
                        context,
                        sample_rows=[row for row in context.sample_rows if row["sample_id"] != _MOTHER],
                        sample_name_to_uuid={
                            name: uuid for name, uuid in context.sample_name_to_uuid.items() if name != _MOTHER
                        },
                    )
                    kept_hidden = await _kept(hidden, source)
                    out[f"{family} {source}: hidden"] = (await _fresh(hidden, source), kept_hidden, 0)

            # A family whose callset holds the proband alone, then the mother's calls too.
            family_uuid = str(uuid4())
            fresh_family = _context(family_uuid, stored_family["project"], stored_family["assembly_id"])
            await write_small_variants(
                _ASSEMBLY, family_uuid, [stored_family["project"]], _records(_proband_only())
            )
            out["before the write"] = await _kept(fresh_family, None)
            await write_small_variants(
                _ASSEMBLY, family_uuid, [stored_family["project"]], _records(_mother_too())
            )
            # The answer kept before the write is not served after it: the data version moved.
            out["after the write"] = (await _kept(fresh_family, None), await _fresh(fresh_family, None))
        finally:
            await _close_stores()
        return out

    monkeypatch = pytest.MonkeyPatch()
    patch_family_variant_name(monkeypatch, "_execute_clickhouse", _counted)
    try:
        answers = asyncio.run(_run())
    finally:
        monkeypatch.undo()

    for name in [name for name in answers if name.endswith(": kept")]:
        fresh, kept, reads = answers[name]
        assert kept == fresh, name
        assert reads == 0, f"{name}: the kept answer was read again"
    for name in [name for name in answers if name.endswith(": hidden")]:
        fresh, kept, _reads = answers[name]
        assert kept == fresh, name
        assert _MOTHER not in {sample for sample, _reading in kept}, name
    # The parity families' members all hold calls; the family written here names some.
    assert answers["before the write"] == [(_MOTHER, "unaffected"), (_FATHER, "unaffected")]
    assert answers["after the write"] == ([(_FATHER, "unaffected")], [(_FATHER, "unaffected")])


def _only(variant_id: str, calls: dict[str, _Call]) -> dict[str, _Variant]:
    """One variant, on chromosome 11 where the filter-parity test writes, with ``calls``."""
    return {variant_id: _Variant(csq=[_csq("missense_variant", "MODERATE", "GENE_A", "ENST_A1")], calls=calls)}


def _proband_only() -> dict[str, _Variant]:
    return _only("11-95190001-A-G", {_PROBAND: _Call("0/1")})


def _mother_too() -> dict[str, _Variant]:
    return _only("11-95190002-A-G", {_PROBAND: _Call("0/1"), _MOTHER: _Call("0/1")})
