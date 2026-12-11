"""The gene total of a family small-variant search, read directly from ``SNV_INDEL/entries``.

A native page says in how many genes its matches are (``VariantPage.gene_total``): the genes of
the rows the list keeps, as far as the bounded count counts (``_SMALL_COUNT_LIMIT``), in the
list's order. Each ``entries`` row stores ``primary_gene`` and ``primary_gene_id`` as computed by
``_primary_gene_keys_of`` at write time, so ClickHouse returns the distinct primary gene pairs
for the bounded match set without reading ``SNV_INDEL/variants/details`` or parsing annotation
JSON on the event loop.
"""

from __future__ import annotations

from typing import Any, Iterable, NamedTuple, Sequence

from .small_variant_gene_keys import _gene_count, _gene_match_keys_from_primary


class PrimaryGenePair(NamedTuple):
    """Distinct ``(primary_gene, primary_gene_id)`` pair returned by ``gene_key_rows_query``."""

    gene: str
    gene_id: str


def gene_key_rows_query(entries_table: str, where_clauses: Sequence[str]) -> str:
    """Distinct ``(primary_gene, primary_gene_id)`` pairs across the first ``%(limit)s`` matched
    keys in list order, picking each key's first callset (``argMin(..., e.source)``) just as
    ``_fetch_small_variant_rows`` does."""
    return f"""
        SELECT DISTINCT primary_gene, primary_gene_id
        FROM (
            SELECT
                picked.1 AS primary_gene,
                picked.2 AS primary_gene_id
            FROM (
                SELECT
                    argMin(
                        tuple(e.primary_gene, e.primary_gene_id),
                        e.source
                    ) AS picked,
                    any(e.xpos) AS xpos,
                    e.key AS key
                FROM {entries_table} AS e
                WHERE {' AND '.join(where_clauses)}
                GROUP BY e.key
            )
            ORDER BY xpos, key
            LIMIT %(limit)s OFFSET %(offset)s
        )
        WHERE primary_gene != '' OR primary_gene_id != ''
    """


def gene_total_from_pairs(rows: Iterable[Sequence[Any]]) -> int:
    """Count distinct genes from ``(primary_gene, primary_gene_id)`` pairs, joining aliases that
    share a gene id or symbol via ``_gene_count``."""
    return _gene_count(
        _gene_match_keys_from_primary(
            str(gene) if gene is not None else None,
            str(gene_id) if gene_id is not None else None,
        )
        for gene, gene_id in rows
    )
