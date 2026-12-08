"""Query results answered from fixed rows, for the fake sessions of the unit tests.

``MappingRows(rows)`` stands in for what ``AsyncSession.execute`` returns when the code under
test reads it as ``result.mappings().all()`` or ``result.mappings().first()``: the rows as
given (a copy of the list), or the first of them, or None when there is none.
``SingleRow(row)`` is the same for a statement that finds one row or none.

``FragmentSession(answers)`` is a session that answers each statement by a fragment of its
SQL, with ``MappingRows``; a test file whose statements need more than that keeps its own
fake session. A file also keeps its own result class where the code under test reads more
of the result than these two give: ``one()``, ``scalar*()``, ``scalars()``, ``rowcount``, a
``mappings()`` that is iterated, or an ``all()`` that differs from its ``first()``.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator


class MappingRows:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def mappings(self) -> "MappingRows":
        return self

    def all(self) -> list[dict[str, Any]]:
        return list(self._rows)

    def first(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None


class SingleRow:
    def __init__(self, row: dict[str, Any] | None = None) -> None:
        self._row = row

    def mappings(self) -> "SingleRow":
        return self

    def first(self) -> dict[str, Any] | None:
        return self._row

    def all(self) -> list[dict[str, Any]]:
        return [self._row] if self._row is not None else []


class FragmentSession:
    """Answers each statement by a fragment of its SQL; counts the savepoints."""

    def __init__(self, answers: dict[str, list[dict[str, Any]]] | None = None) -> None:
        self.answers = answers or {}
        self.executed: list[tuple[str, Any]] = []
        self.savepoints = 0

    async def execute(self, statement: Any, params: Any = None) -> MappingRows:
        sql = str(statement)
        self.executed.append((sql, params))
        for fragment, rows in self.answers.items():
            if fragment in sql:
                return MappingRows(rows)
        return MappingRows([])

    @asynccontextmanager
    async def _nested(self) -> AsyncIterator[None]:
        self.savepoints += 1
        yield

    def begin_nested(self) -> Any:
        return self._nested()
