"""A stand-in for the current gene penetrance list, for unit tests whose session reads no
database: no gene is on the list (``gene_penetrance.gene_penetrance_of``)."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any


async def no_penetrance_list(_session: Any, _symbols: Iterable[str | None]) -> dict[str, Any]:
    return {}
