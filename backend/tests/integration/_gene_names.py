"""HGNC's gene names as a gene reference sync stores them, read from rows in the file's own layout.

The names are of the whole instance, so a test that stores some takes them out again
(``forget_gene_names``).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from sqlalchemy import text

_COLUMNS = ("hgnc_id", "symbol", "name", "status", "alias_symbol", "prev_symbol", "ensembl_gene_id")


def hgnc_set(rows: Iterable[Sequence[str]], *, label: str = "2026-12-01") -> Any:
    """The complete set as the bulk loader hands it on, read whole (``rows`` by ``_COLUMNS``)."""
    from backend.app.services.gene_info_bulk_sources import parse_hgnc_complete_set_rows
    from backend.app.services.gene_info_dbnsfp_parser import GeneBulkSourceDataset, GeneSourceRelease

    lines = "\n".join("\t".join(row) for row in (_COLUMNS, *rows))
    return GeneBulkSourceDataset(
        name="HGNC complete set",
        source_url="https://example.test/hgnc",
        status="success",
        records_by_symbol=parse_hgnc_complete_set_rows(lines),
        release=GeneSourceRelease(label=label, checksum=f"checksum of {label}"),
    )


async def store_gene_names(hgnc: Any) -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.gene_names import replace_gene_names

    async with get_postgres_sessionmaker()() as session:
        await replace_gene_names(session, hgnc)
        await session.commit()


async def forget_gene_names() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker

    async with get_postgres_sessionmaker()() as session:
        await session.execute(text("DELETE FROM gene_names"))
        await session.commit()
