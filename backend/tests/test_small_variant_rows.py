"""``read_small_variant_rows``: a page is named in one query (the search's conditions on the
filter and sort columns), then its rows are read by the table's sort key within the family's
projects; an unpaged read is one query. With a fake executor that records each query."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.small_variant_rows import STORED_COLUMNS, read_small_variant_rows

_TABLE = "coga.`GRCh38/SNV_INDEL/entries`"
_WHERE = ["e.family_guid = %(family_guid)s", "e.sign = 1", "hasAny(e.calls.sampleId, %(visible_sample_ids)s)"]
_PARAMS = {"family_guid": "family-uuid", "visible_sample_ids": ["PROBAND"]}
_FLAGS = ["max(e.key > 0) AS segregation_de_novo"]


def _context(project_ids: list[str]) -> FamilyMetadataContext:
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="FAM",
        project_ids=project_ids,
        sample_rows=[],
        sample_uuid_to_name={},
        sample_name_to_uuid={},
        affected_sample_names=[],
        assembly_id=None,
        assembly_name="GRCh38",
    )


def _stored(key: int, source: str = "clair3") -> tuple[Any, ...]:
    """A row's stored columns: its key first, its callset in ``e.source``'s place."""
    row: list[Any] = [None] * len(STORED_COLUMNS)
    row[0], row[STORED_COLUMNS.index("e.source")] = key, source
    return tuple(row)


class _Executor:
    """Answers the page query with ``page`` and the stored-rows query with ``stored``."""

    def __init__(self, page: list[tuple[Any, ...]], stored: list[tuple[Any, ...]]) -> None:
        self.page, self.stored = page, stored
        self.queries: list[tuple[str, dict[str, Any]]] = []

    async def __call__(self, query: str, params: dict[str, Any]) -> list[tuple[Any, ...]]:
        self.queries.append((query, params))
        return self.stored if "stored_rows" in params else self.page


@pytest.mark.asyncio
async def test_a_page_is_named_then_read_by_sort_key_in_page_order() -> None:
    # Key 3 comes back first and once per project (the family's copy in each); key 4 was
    # deleted between the two reads.
    execute = _Executor(
        page=[(101, 2, "clair3", 1), (102, 3, "deepvariant", 0), (103, 4, "clair3", 1)],
        stored=[_stored(3, "deepvariant"), _stored(2), _stored(3, "deepvariant")],
    )

    rows = await read_small_variant_rows(
        execute, _TABLE, _context(["P1", "P2"]), _WHERE, dict(_PARAMS), flag_columns=_FLAGS, limit=3, offset=6
    )

    assert rows == [(*_stored(2), 1), (*_stored(3, "deepvariant"), 0)]
    (page_query, page_params), (stored_query, stored_params) = execute.queries
    assert "min(e.source) AS stored_source" in page_query
    assert "max(e.key > 0) AS segregation_de_novo" in page_query
    assert "hasAny(e.calls.sampleId, %(visible_sample_ids)s)" in page_query
    assert "LIMIT %(limit)s OFFSET %(offset)s" in page_query
    assert (page_params["limit"], page_params["offset"]) == (3, 6)
    # The stored rows are read without the search's conditions, by the sort key.
    assert "hasAny" not in stored_query and "segregation" not in stored_query
    assert "e.project_guid IN %(project_ids)s" in stored_query
    assert "(e.xpos, e.key, e.source) IN %(stored_rows)s" in stored_query
    assert stored_params == {
        "family_guid": "family-uuid",
        "project_ids": ("P1", "P2"),
        "stored_rows": ((101, 2, "clair3"), (102, 3, "deepvariant"), (103, 4, "clair3")),
    }


@pytest.mark.asyncio
async def test_a_family_read_without_projects_reads_its_stored_rows_without_them() -> None:
    execute = _Executor(page=[(101, 2, "clair3")], stored=[_stored(2)])

    rows = await read_small_variant_rows(execute, _TABLE, _context([]), _WHERE, dict(_PARAMS), limit=1, offset=0)

    assert rows == [_stored(2)]
    stored_query, stored_params = execute.queries[1]
    assert "project_guid" not in stored_query
    assert "project_ids" not in stored_params


@pytest.mark.asyncio
async def test_a_page_beyond_the_last_reads_nothing_more() -> None:
    execute = _Executor(page=[], stored=[_stored(2)])

    rows = await read_small_variant_rows(execute, _TABLE, _context(["P1"]), _WHERE, dict(_PARAMS), limit=50, offset=900)

    assert rows == []
    assert len(execute.queries) == 1


@pytest.mark.asyncio
async def test_an_unpaged_read_is_one_query_of_whole_rows() -> None:
    execute = _Executor(page=[(*_stored(2), 1)], stored=[])

    rows = await read_small_variant_rows(
        execute, _TABLE, _context(["P1"]), _WHERE, dict(_PARAMS), flag_columns=_FLAGS, limit=None, offset=0
    )

    assert rows == [(*_stored(2), 1)]
    ((query, params),) = execute.queries
    assert "argMin(tuple(e.key, e.variantId," in query
    assert "SELECT untuple(picked), segregation_de_novo" in query
    assert "LIMIT" not in query
    assert params == _PARAMS
