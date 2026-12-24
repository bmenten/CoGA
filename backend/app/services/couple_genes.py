"""Which gene each finding of a carrier screen is of, however its source names it (REQ-CARR-005).

A panel, an annotation, Paraphase and STRchive may each name one gene by another symbol, or by its Ensembl
gene ID. The names are joined as the small-variant screen joins its genes (``_joined_genes``), with the
earlier symbols the gene reference (``gene_info``) keeps for a gene. An earlier symbol that is another
gene's symbol now, or that two genes had, joins nothing. Genes whose copies are read together (*HBA1* and
*HBA2*) are one gene too, whatever was found in them. A finding that matches no gene read for the couple
keeps its own name: it is shown apart, not dropped.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .couple_rule import CoupleFinding, GeneKey
from .ensembl_gene_ids import ensembl_gene_id
from .small_variant_gene_keys import GeneMatchKeys, _joined_genes

# Read for every couple, on the panel or not.
ALWAYS_READ_GENES = ("CYP21A2", "DMD", "FMR1", "SMN1")

_REFERENCE_NAMES_SQL = text(
    """
    SELECT upper(gi.hgnc_symbol) AS symbol,
           gi.ensembl_gene_id,
           ARRAY(
               SELECT DISTINCT upper(earlier.symbol)
               FROM jsonb_array_elements_text(gi.previous_symbols) AS earlier(symbol)
               WHERE NOT EXISTS (
                   SELECT 1
                   FROM gene_info AS other
                   WHERE other.assembly_id = gi.assembly_id AND upper(other.hgnc_symbol) = upper(earlier.symbol)
               )
           ) AS earlier_symbols
    FROM gene_info AS gi
    WHERE gi.assembly_id = CAST(:assembly_id AS uuid)
      AND (
          upper(gi.hgnc_symbol) = ANY(CAST(:symbols AS text[]))
          OR EXISTS (
              SELECT 1
              FROM jsonb_array_elements_text(gi.previous_symbols) AS earlier(symbol)
              WHERE upper(earlier.symbol) = ANY(CAST(:symbols AS text[]))
          )
      )
    """
)


@dataclass(frozen=True, slots=True)
class CoupleGene:
    """A gene read for the couple: the name to show, and every symbol it goes by, in capitals."""

    label: str
    symbols: frozenset[str]
    on_panel: bool

    @property
    def read_whole(self) -> bool:
        """Whether every data type is read over the gene; of any other gene, only what was found there."""
        return self.on_panel or self.label in ALWAYS_READ_GENES


async def gene_reference_names(
    session: AsyncSession, assembly_id: str | None, symbols: Collection[str]
) -> list[GeneMatchKeys]:
    """The names the gene reference keeps for the genes that go, or went, by one of ``symbols`` (in
    capitals): each gene's Ensembl gene ID, its symbol and its earlier symbols."""
    rows = (
        await session.execute(_REFERENCE_NAMES_SQL, {"assembly_id": assembly_id, "symbols": sorted(symbols)})
    ).mappings().all()
    genes_with = Counter(earlier for row in rows for earlier in row["earlier_symbols"])
    return [
        (
            *((("gene_id", row["ensembl_gene_id"]),) if row["ensembl_gene_id"] else ()),
            ("gene", row["symbol"]),
            *(("gene", earlier) for earlier in sorted(row["earlier_symbols"]) if genes_with[earlier] == 1),
        )
        for row in rows
    ]


def _panel_gene_names(name: str, symbol: str) -> GeneMatchKeys:
    gene_id = ensembl_gene_id(name)
    return (*((("gene_id", gene_id),) if gene_id else ()), ("gene", symbol.upper()))


def match_couple_genes(
    panel: Mapping[str, str], reference: Sequence[GeneMatchKeys], findings: Sequence[CoupleFinding]
) -> tuple[dict[GeneKey, CoupleGene], list[GeneKey]]:
    """Every gene read for the couple, those of the findings among them, and the gene of each of
    ``findings``. ``panel`` holds each panel gene's symbol by the name the panel gives it, ``reference``
    the names that are one gene's."""
    on_panel = [_panel_gene_names(name, symbol) for name, symbol in panel.items()]
    always: list[GeneMatchKeys] = [(("gene", symbol),) for symbol in ALWAYS_READ_GENES]
    named = [*on_panel, *always, *(finding.gene_names for finding in findings), *reference]
    joined = _joined_genes(named)
    panel_labels: dict[GeneKey, set[str]] = {}
    for gene, symbol in zip(joined, panel.values(), strict=False):
        panel_labels.setdefault(gene, set()).add(symbol)
    symbols: dict[GeneKey, list[str]] = {}
    for gene, names in zip(joined, named, strict=True):
        symbols.setdefault(gene, []).extend(value for kind, value in names if kind == "gene")
    read = len(named) - len(reference)
    return {
        gene: CoupleGene(
            # The panel's own name of it, else the name it was first read under.
            label="/".join(sorted(panel_labels[gene])) if gene in panel_labels else symbols[gene][0],
            symbols=frozenset(symbols[gene]),
            on_panel=gene in panel_labels,
        )
        for gene in joined[:read]
    }, joined[read - len(findings) : read]
