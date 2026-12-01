"""The current list of genes known for incomplete penetrance, as CoGA reads it.

The current list is the newest a load stored (``gene_penetrance_jobs``). A small variant is served
with its gene's entry on it (``VariantOut.gene_incomplete_penetrance``), which the ranking reads to
weigh a variant an unaffected member carries as dominant, the variant card shows and the ACMG
evaluator reads to keep BS2 from applying; the annotation manifest records the list
(``reference_module``), so a signed record names the one its analysis read. A gene on no list,
or before the first load, has no entry: never a sign of full penetrance.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import GenePenetranceGeneOut

_LIST_COLUMNS = (
    "id::text AS id, loaded_at, loaded_by, hpo_release, hpo_annotation_version, hpo_phenotype_sha256, "
    "hpo_genes_to_disease_sha256, panelapp_read_at, panelapp_entries, content_sha256, hpo_genes, "
    "panelapp_genes"
)
_CURRENT_LIST = "SELECT id FROM gene_penetrance_lists ORDER BY loaded_at DESC LIMIT 1"


async def current_gene_penetrance_list(session: AsyncSession) -> RowMapping | None:
    """The current list, the newest stored, without its genes; None before the first load."""
    return (
        await session.execute(text(f"SELECT {_LIST_COLUMNS} FROM gene_penetrance_lists ORDER BY loaded_at DESC LIMIT 1"))
    ).mappings().first()


async def penetrance_list_genes(session: AsyncSession, list_id: str) -> list[GenePenetranceGeneOut]:
    """Every gene of the list ``list_id``, by symbol."""
    rows = (
        await session.execute(
            text(
                "SELECT gene_symbol, hgnc_id, hpo_diseases, panelapp_panels FROM gene_penetrance_genes "
                "WHERE list_id = CAST(:list_id AS uuid) ORDER BY gene_symbol"
            ),
            {"list_id": list_id},
        )
    ).mappings().all()
    return [GenePenetranceGeneOut.model_validate(dict(row)) for row in rows]


async def gene_penetrance_of(session: AsyncSession, symbols: Iterable[str | None]) -> dict[str, GenePenetranceGeneOut]:
    """The current list's entry of each gene ``symbols`` names that is on it, by the symbol in
    upper case, as the list keeps it. One query, the symbols as one text[] parameter."""
    wanted = sorted({symbol.strip().upper() for symbol in symbols if symbol and symbol.strip()})
    if not wanted:
        return {}
    rows = (
        await session.execute(
            text(
                "SELECT gene_symbol, hgnc_id, hpo_diseases, panelapp_panels FROM gene_penetrance_genes "
                f"WHERE list_id = ({_CURRENT_LIST}) AND gene_symbol = ANY(CAST(:symbols AS text[]))"
            ),
            {"symbols": wanted},
        )
    ).mappings().all()
    return {str(row["gene_symbol"]): GenePenetranceGeneOut.model_validate(dict(row)) for row in rows}


def reference_module(row: RowMapping) -> dict[str, Any]:
    """The list as the annotation manifest records it: the day it was stored, and what it read
    of each source with its SHA-256."""
    return {
        "version": f"{row['loaded_at']:%Y-%m-%d}",
        "detail": (
            f"HPO {row['hpo_release']} (annotations {row['hpo_annotation_version']}); PanelApp read "
            f"{row['panelapp_read_at']:%Y-%m-%d} ({row['panelapp_entries']} gene entries); "
            f"list SHA-256 {row['content_sha256']}"
        ),
    }
