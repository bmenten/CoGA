"""A page of the family's small-variant rows, read in two stages (the page's keys, then their
stored rows: ``small_variant_rows_query``), holds the records the one-stage read held: all
the matching rows grouped, ordered and then cut to the page. On real ClickHouse.

For every request of the filter-parity test, in its trio, its second family (a second callset
holding imputed twins of some keys) and the trio written into two projects (each key stored
once per project), each page (first, middle, last, beyond the last, and one larger than the
whole list) holds the same records in the same order, their segregation flags included. Read
page by page, the pages hold the unpaged read once each, in its order: none overlaps or skips.

The families are written by the filter-parity test's fixtures (fresh families and project, its
synthetic variants). Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py).
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any
from uuid import uuid4

import pytest

from backend.tests.integration import test_small_variant_filter_parity_clickhouse as _parity
from backend.tests.integration.test_small_variant_filter_parity_clickhouse import (
    ALL_CASES,
    _ASSEMBLY,
    _close_stores,
    _context,
    _records,
    _review_kwargs,
    _stub_lookups,
)

pytestmark = pytest.mark.integration

# The filter-parity test's families, written again for this module.
stored_family = _parity.stored_family
stored_divergences = _parity.stored_divergences

_PAGE_SIZE = 2


@pytest.fixture(scope="module")
def stored_in_two_projects(stored_family: dict[str, str]) -> dict[str, str]:
    """The trio's variants written for a family linked to two projects: a copy in each."""
    from backend.app.services.clickhouse_variant_storage import insert_small_variant_records

    family_uuid, second_project = str(uuid4()), str(uuid4())

    async def _write() -> None:
        try:
            await insert_small_variant_records(
                _ASSEMBLY, family_uuid, [stored_family["project"], second_project], _records()
            )
        finally:
            await _close_stores()

    asyncio.run(_write())
    return {**stored_family, "family_uuid": family_uuid, "second_project": second_project}


def _one_stage(
    entries_table: str,
    where_clauses: Any,
    params: dict[str, Any],
    *,
    flag_columns: Any = (),
    limit: int | None,
    offset: int,
) -> str:
    """The read the two stages replace: every matching key's rows grouped, then the page."""
    from backend.app.services.clickhouse_variant_queries import _append_limit_offset
    from backend.app.services.small_variant_rows_query import small_variant_rows_query

    query = small_variant_rows_query(entries_table, where_clauses, params, flag_columns=flag_columns, limit=None, offset=0)
    return _append_limit_offset(query, params, limit=limit, offset=offset)


def _pages(total: int) -> dict[str, tuple[int, int]]:
    """(limit, offset) of each page asked for, of a list of ``total`` rows."""
    return {
        "first": (_PAGE_SIZE, 0),
        "middle": (_PAGE_SIZE, total // 2),
        "last": (_PAGE_SIZE, max(total - 1, 0)),
        "beyond": (_PAGE_SIZE, total + 5),
        "whole": (total + 5, 0),
    }


@pytest.fixture(scope="module")
def reads(
    stored_family: dict[str, str], stored_divergences: dict[str, str], stored_in_two_projects: dict[str, str]
) -> dict[Any, Any]:
    """Every request's pages read both ways, and its unpaged read page by page, in one loop."""
    import backend.app.services.clickhouse_family_variants as family_variants
    from backend.app.services.clickhouse_variant_queries import _normalize_small_variant_inheritance
    from backend.app.services.family_variant_filters import SmallVariantQueryFilters

    two_projects = replace(
        _context(
            stored_in_two_projects["family_uuid"], stored_in_two_projects["project"], stored_in_two_projects["assembly_id"]
        ),
        project_ids=[stored_in_two_projects["project"], stored_in_two_projects["second_project"]],
    )
    contexts = {
        "trio": [("trio", _context(stored_family["family_uuid"], stored_family["project"], stored_family["assembly_id"]))],
        "divergences": [
            (
                "divergences",
                _context(stored_divergences["family_uuid"], stored_divergences["project"], stored_divergences["assembly_id"]),
            )
        ],
    }
    contexts["trio"].append(("two projects", two_projects))
    two_stage = family_variants.small_variant_rows_query

    async def _read(context: Any, filters: Any, scope: Any, build: Any, **page: int | None) -> list[Any]:
        family_variants.small_variant_rows_query = build
        try:
            # Without the annotation, which is read for the records the rows query returns.
            return await family_variants._fetch_small_variant_rows(
                context, filters, segregation_flags=True, annotated=False, **page, **scope.row_filters()
            )
        finally:
            family_variants.small_variant_rows_query = two_stage

    async def _run() -> dict[Any, Any]:
        out: dict[Any, Any] = {}
        try:
            for (family, name), case in ALL_CASES.items():
                monkeypatch = pytest.MonkeyPatch()
                try:
                    _stub_lookups(monkeypatch, case)
                    filters = SmallVariantQueryFilters(page=1, page_size=_PAGE_SIZE, **case.filters)
                    filters.inheritance = _normalize_small_variant_inheritance(filters.inheritance)
                    for label, context in contexts[family]:
                        scope = await family_variants._resolve_small_variant_scope(
                            None, context, filters, **_review_kwargs(case)
                        )
                        if scope is None:
                            continue
                        total = (await family_variants._count_small_variant_rows_bounded(
                            context, filters, **scope.row_filters()
                        ))[0]
                        for page, (limit, offset) in _pages(total).items():
                            out[(label, name, page)] = (
                                await _read(context, filters, scope, _one_stage, limit=limit, offset=offset),
                                await _read(context, filters, scope, two_stage, limit=limit, offset=offset),
                            )
                        if total <= _PAGE_SIZE:
                            continue
                        unpaged = await _read(context, filters, scope, two_stage, limit=None)
                        walked: list[Any] = []
                        for offset in range(0, total, _PAGE_SIZE):
                            walked += await _read(context, filters, scope, two_stage, limit=_PAGE_SIZE, offset=offset)
                        out[(label, name, "walked")] = (unpaged, walked)
                finally:
                    monkeypatch.undo()
        finally:
            await _close_stores()
        return out

    return asyncio.run(_run())


def test_each_page_holds_what_the_one_stage_read_held(reads: dict[Any, Any]) -> None:
    pages = {key: answer for key, answer in reads.items() if key[2] != "walked"}
    assert {key: answer for key, answer in pages.items() if answer[0] != answer[1]} == {}
    # The matrix reaches pages with records in each family, and empty pages beyond the last.
    for label in ("trio", "divergences", "two projects"):
        assert any(one and key[0] == label for key, (one, _two) in pages.items()), label
    assert all(not two for key, (_one, two) in pages.items() if key[2] == "beyond")
    assert len({key[1] for key in pages}) >= len(ALL_CASES) - 2


def test_the_pages_hold_the_unpaged_read_once_each_in_its_order(reads: dict[Any, Any]) -> None:
    walks = {key: answer for key, answer in reads.items() if key[2] == "walked"}
    assert {key: answer for key, answer in walks.items() if answer[0] != answer[1]} == {}
    # Several requests list more than one page.
    assert sum(1 for unpaged, _walked in walks.values() if len(unpaged) > _PAGE_SIZE) >= 10


def test_a_key_in_two_projects_is_read_once(reads: dict[Any, Any]) -> None:
    trio = {key[1:]: answer for key, answer in reads.items() if key[0] == "trio"}
    two_projects = {key[1:]: answer for key, answer in reads.items() if key[0] == "two projects"}
    assert trio.keys() == two_projects.keys()
    for key, (one, two) in trio.items():
        mirrored = two_projects[key]
        assert [record.variant_id for record in one] == [record.variant_id for record in mirrored[0]], key
        assert [record.variant_id for record in two] == [record.variant_id for record in mirrored[1]], key
