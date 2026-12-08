"""The column a family's small-variant or SV list is sorted by (``variant_list_sort``): what a
request may ask for, and the ORDER BY each sort reads the list in.

A column outside the allowlist, an order other than ascending or descending, an order without a
column, and a column sort of the prioritised list are refused with 422 before the route runs. The
ORDER BY ends on the storage key in the sort's direction, so the order is total, and is built from
the allowlist alone. Paging in each order on ClickHouse is tested in
``integration/test_variant_list_sort_clickhouse.py``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app import dependencies
from backend.app.core.config import settings
from backend.app.core.postgres import get_postgres_session
from backend.app.dependencies import create_access_token
from backend.app.main import app
from backend.app.services.access_control import CurrentUser
from backend.app.services.variant_list_sort import (
    STRUCTURAL_VARIANT_SORT_COLUMNS,
    ListSort,
    in_list_order,
    list_sort_of_request,
    small_variant_order_by,
    structural_variant_order_by,
)

ANALYST = "analyst@example.com"
_LISTS = (
    "/api/families/FAM1/small-variants",
    "/api/families/FAM1/small-variants/export",
    "/api/families/FAM1/structural-variants",
    "/api/families/FAM1/structural-variants/export",
)


class _FakeSession:
    async def rollback(self) -> None:
        return None


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch):
    original_overrides = dict(app.dependency_overrides)
    app.state.skip_startup_tasks = True
    monkeypatch.setattr(settings, "azure_client_id", None)
    monkeypatch.setattr(settings, "azure_tenant_id", None)
    # Long enough for HS256; the token is minted below.
    monkeypatch.setattr(settings, "secret_key", "x" * 40)
    user = CurrentUser(
        id="00000000-0000-4000-8000-000000000001",
        username="analyst",
        email=ANALYST,
        role="analyst",
        created_at=datetime.now(timezone.utc),
    )

    async def by_email(_session: Any, email: str) -> CurrentUser | None:
        return user if email == ANALYST else None

    async def session():
        yield _FakeSession()

    monkeypatch.setattr(dependencies, "get_current_user_by_email", by_email)
    app.dependency_overrides[get_postgres_session] = session
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides = original_overrides


def _get(client: TestClient, path: str) -> Any:
    return client.get(path, headers={"Authorization": f"Bearer {create_access_token({'sub': ANALYST})}"})


@pytest.mark.parametrize("path", _LISTS)
@pytest.mark.parametrize(
    "query",
    [
        "sort=priority",
        "sort=gene_location",
        "sort=position;DROP",
        "sort=position&order=up",
        "sort=position&order=DESC",
        "order=desc",
        "sort=position&prioritize=true",
    ],
)
def test_a_sort_the_list_does_not_offer_is_refused(client: TestClient, path: str, query: str) -> None:
    response = _get(client, f"{path}?{query}")

    assert response.status_code == 422, response.text


@pytest.mark.parametrize("path", _LISTS)
@pytest.mark.parametrize(
    "column", ["impact", "gene_location", "cytoband", "inheritance", "recurrence", "phenotype", "region_flags", "qual"]
)
def test_a_column_computed_after_the_read_is_not_sortable(client: TestClient, path: str, column: str) -> None:
    response = _get(client, f"{path}?sort={column}")

    assert response.status_code == 422, response.text


def test_a_request_without_a_sort_is_in_the_lists_own_order() -> None:
    assert list_sort_of_request(None, None, prioritize=False) is None
    assert list_sort_of_request(None, None, prioritize=True) is None
    assert list_sort_of_request("end", None, prioritize=False) == ListSort("end")
    assert list_sort_of_request("end", "asc", prioritize=False) == ListSort("end")
    assert list_sort_of_request("end", "desc", prioritize=False) == ListSort("end", descending=True)
    with pytest.raises(HTTPException):
        list_sort_of_request(None, "desc", prioritize=False)
    with pytest.raises(HTTPException):
        list_sort_of_request("position", "asc", prioritize=True)


def test_the_small_variant_list_orders_by_position_then_key_in_one_direction() -> None:
    assert small_variant_order_by(None) == "xpos ASC, key ASC"
    assert small_variant_order_by(ListSort("position")) == "xpos ASC, key ASC"
    assert small_variant_order_by(ListSort("position", descending=True)) == "xpos DESC, key DESC"


@pytest.mark.parametrize("column", STRUCTURAL_VARIANT_SORT_COLUMNS)
@pytest.mark.parametrize("descending", [False, True])
def test_every_sv_sort_ends_on_the_position_and_key_in_its_direction(column: Any, descending: bool) -> None:
    params: dict[str, Any] = {}
    order_by = structural_variant_order_by(ListSort(column, descending), params)
    direction = "DESC" if descending else "ASC"

    assert order_by.endswith(f"chrom {direction}, start {direction}, key {direction}")
    assert ("NULLS LAST" in order_by) is (column != "position")
    assert params == ({"sv_sort_translocation_types": ("BND", "TRA")} if column == "length" else {})


def test_an_sv_list_without_a_sort_is_by_position_ascending() -> None:
    params: dict[str, Any] = {}
    assert structural_variant_order_by(None, params) == structural_variant_order_by(ListSort("position"), params)
    assert params == {}


def test_candidates_kept_in_python_are_reversed_for_a_descending_sort() -> None:
    rows = [1, 2, 3]
    assert in_list_order(rows, None) == [1, 2, 3]
    assert in_list_order(rows, ListSort("position")) == [1, 2, 3]
    assert in_list_order(rows, ListSort("position", descending=True)) == [3, 2, 1]
    assert rows == [1, 2, 3]


def test_a_descending_sort_keeps_the_genes_above_the_single_variants() -> None:
    from backend.app.services.clickhouse_family_small_items import _items_in_list_order

    # Position order: the genes (by their first variant) above the single variants.
    items: list[Any] = [("group", "GENE1"), ("carrier_gene", "GENE2"), ("variant", "v1"), ("variant", "v2")]

    assert _items_in_list_order(items, None) == items
    assert _items_in_list_order(items, ListSort("position", descending=True)) == [
        ("carrier_gene", "GENE2"),
        ("group", "GENE1"),
        ("variant", "v2"),
        ("variant", "v1"),
    ]
