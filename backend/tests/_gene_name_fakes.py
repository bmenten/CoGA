"""HGNC's gene names for a unit test, served without Postgres.

``serve_gene_names`` puts them in the place of ``gene_names.read_gene_names``, which every search
reads its typed names with, so the rule itself (``_read_name``) stays the code's.
``integration/test_gene_names_integration.py`` reads the real table.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import pytest

from backend.app.services import gene_names
from backend.app.services.gene_names import NamedGene, ReadGeneName


def named(
    symbol: str, kind: Any = "current", *, former: Sequence[str] = (), ensembl_gene_id: str | None = None
) -> NamedGene:
    """The gene ``symbol``, named by a name of that ``kind``; ``former``: its own former symbols."""
    return NamedGene(f"HGNC:{symbol}", symbol, kind, ensembl_gene_id, tuple(former))


def serve_gene_names(
    monkeypatch: pytest.MonkeyPatch,
    genes: Mapping[str, Sequence[NamedGene]] | None = None,
    *modules: Any,
    unknown: Iterable[str] = (),
    loaded: bool = True,
) -> None:
    """Every name reads as ``genes`` has it, by the name in capitals; one of ``unknown`` is no
    gene's, and any other is a name of the gene reference alone. Not ``loaded``: none is checked.
    ``modules``: those that import the function itself."""
    named_genes = genes or {}
    nobodys = set(unknown)

    async def read(_session: Any, names: Iterable[str], *, accessions: bool = False) -> list[ReadGeneName]:
        given = gene_names._once(name.strip() for name in names if name.strip())
        if not loaded:
            return [ReadGeneName(name, "not_loaded") for name in given]
        return [
            gene_names._read_name(name, named_genes[name.upper()])
            if name.upper() in named_genes
            else ReadGeneName(name, "unknown" if name.upper() in nobodys else "as_written")
            for name in given
        ]

    for module in (gene_names, *modules):
        monkeypatch.setattr(module, "read_gene_names", read)
