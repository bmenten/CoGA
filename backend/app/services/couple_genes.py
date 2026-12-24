"""Which gene each finding of a carrier screen is of, however its source names it (REQ-CARR-005).

A panel, an annotation, Paraphase and STRchive may each name one gene by another symbol, or by its Ensembl
gene ID. The names are joined as the small-variant screen joins its genes (``_joined_genes``), with every
name ``gene_names`` reads as one gene. Genes whose copies are read together (*HBA1* and *HBA2*) are one
gene too, whatever was found in them. A finding that matches no gene read for the couple keeps its own
name: it is shown apart, not dropped.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from .couple_rule import CoupleFinding, GeneKey
from .ensembl_gene_ids import ensembl_gene_id
from .gene_names import read_gene_names
from .small_variant_gene_keys import GeneMatchKeys, _joined_genes

# Read for every couple, on the panel or not.
ALWAYS_READ_GENES = ("CYP21A2", "DMD", "FMR1", "SMN1")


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


def _match_keys(names: Iterable[str]) -> GeneMatchKeys:
    return tuple(
        ("gene_id", gene_id) if (gene_id := ensembl_gene_id(name)) else ("gene", name.upper()) for name in names
    )


async def couple_gene_names(session: AsyncSession, symbols: Collection[str]) -> list[GeneMatchKeys]:
    """Every name of the gene that each of ``symbols`` means (``gene_names``). A name of several genes
    joins none of them."""
    return [_match_keys(read.search_terms) for read in await read_gene_names(session, symbols) if read.only_gene]


def match_couple_genes(
    panel: Mapping[str, str], one_gene: Sequence[GeneMatchKeys], findings: Sequence[CoupleFinding]
) -> tuple[dict[GeneKey, CoupleGene], list[GeneKey]]:
    """Every gene read for the couple, those of the findings among them, and the gene of each of
    ``findings``. ``panel`` holds each panel gene's symbol by the name the panel gives it, ``one_gene``
    the names that are one gene's."""
    on_panel = [_match_keys(names) for names in panel.items()]
    always: list[GeneMatchKeys] = [(("gene", symbol),) for symbol in ALWAYS_READ_GENES]
    named = [*on_panel, *always, *(finding.gene_names for finding in findings), *one_gene]
    joined = _joined_genes(named)
    panel_labels: dict[GeneKey, set[str]] = {}
    for gene, symbol in zip(joined, panel.values(), strict=False):
        panel_labels.setdefault(gene, set()).add(symbol)
    symbols: dict[GeneKey, list[str]] = {}
    for gene, names in zip(joined, named, strict=True):
        symbols.setdefault(gene, []).extend(value for kind, value in names if kind == "gene")
    read = len(named) - len(one_gene)
    return {
        gene: CoupleGene(
            # The panel's own name of it, else the name it was first read under.
            label="/".join(sorted(panel_labels[gene])) if gene in panel_labels else symbols[gene][0],
            symbols=frozenset(symbols[gene]),
            on_panel=gene in panel_labels,
        )
        for gene in joined[:read]
    }, joined[read - len(findings) : read]
