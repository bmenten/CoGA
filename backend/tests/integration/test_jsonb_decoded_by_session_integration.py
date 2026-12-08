"""A JSONB column read through the application's session arrives decoded (real Postgres).

The readers of stored JSON take a dict or a list and parse no text: the asyncpg connection the
application's engine opens decodes a ``jsonb`` value, whether it is read from a column, as a
path of one (``->``) or through a raw ``text()`` query, which SQLAlchemy gives no column type.
Only a value cast to text (``::text``, ``->>``) is text.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import asyncio
import json

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.integration

_DOCUMENT = {"modules": [{"key": "clinvar", "version": "2026-09"}], "empty": {}, "count": 3}


def test_a_jsonb_column_is_read_as_the_value_it_holds_not_as_text() -> None:
    from backend.app.core.postgres import close_postgres_engine, get_postgres_sessionmaker, init_postgres_schema

    async def _run() -> None:
        try:
            await init_postgres_schema()
            sm = get_postgres_sessionmaker()
            async with sm() as session:
                await session.execute(text("CREATE TEMPORARY TABLE jsonb_probe (id int, doc jsonb, list_doc jsonb)"))
                await session.execute(
                    text("INSERT INTO jsonb_probe VALUES (1, CAST(:doc AS jsonb), CAST(:list_doc AS jsonb))"),
                    {"doc": json.dumps(_DOCUMENT), "list_doc": json.dumps([{"code": "PVS1"}, "x"])},
                )
                row = (
                    await session.execute(
                        text(
                            "SELECT doc, list_doc, doc -> 'modules' AS path, doc ->> 'count' AS as_text, "
                            "CAST(doc AS text) AS cast_text, jsonb_build_object('a', 1) AS built "
                            "FROM jsonb_probe"
                        )
                    )
                ).mappings().one()
                # A column, a path of one and an expression give the Python value.
                assert row["doc"] == _DOCUMENT
                assert row["list_doc"] == [{"code": "PVS1"}, "x"]
                assert row["path"] == _DOCUMENT["modules"]
                assert row["built"] == {"a": 1}
                # What is cast to text is text: the readers are never handed that.
                assert row["as_text"] == "3"
                assert isinstance(row["cast_text"], str)
                scalar = (await session.execute(text("SELECT doc FROM jsonb_probe"))).scalar_one()
                assert isinstance(scalar, dict)
                await session.rollback()
        finally:
            await close_postgres_engine()

    asyncio.run(_run())
