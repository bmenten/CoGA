"""The genes a panel names, read by the one rule of gene names (``gene_names``) and looked up in the
gene reference: each gene's locus in every loaded assembly, the symbol of an Ensembl gene ID, and the
names no loaded assembly has.

Every writer of a panel resolves its genes here, and so does the check of a gene list before it is
saved (``check_gene_symbols``).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import GeneLocation, GeneNameChoiceOut, GeneSymbolCheckOut
from .ensembl_gene_ids import ensembl_gene_id, panel_gene_name
from .gene_names import NAMES_NOT_LOADED, ReadGeneName, panel_name_notes, read_gene_names
from .panel_catalog import _by_assembly_rank, _PanelMember


def _resolved_gene_count(regions: list[GeneLocation]) -> int:
    """Genes with coordinates in at least one assembly (regions are per gene per assembly)."""
    return len({region.gene.upper() for region in regions})


@dataclass(frozen=True, slots=True)
class _GeneResolution:
    """What the gene reference makes of a panel's gene names.

    ``names``: each gene once, as the panel keeps it: its Ensembl gene ID where the panel gives
    one, else its present symbol, else, for a name no gene or several genes have, the name as
    given. ``regions``: each gene's locus in every loaded assembly that has it, labelled with that
    name. ``missing``: the names without one. ``symbols``: the HGNC symbol of each Ensembl gene ID
    among the names that has one. ``read``: what each given symbol was read as. ``folded_into``:
    after ``folded``, the Ensembl gene ID each symbol it left out names.
    """

    names: list[str]
    regions: list[GeneLocation]
    missing: list[str]
    symbols: dict[str, str]
    read: list[ReadGeneName] = field(default_factory=list)
    folded_into: dict[str, str] = field(default_factory=dict)

    def members(self) -> list[_PanelMember]:
        return [_PanelMember(name, self.symbols.get(name)) for name in self.names]

    @property
    def replaced(self) -> dict[str, str]:
        """The present symbol of each name that was given by a former or other one."""
        return {read.name: gene.symbol for read in self.read if read.renamed and (gene := read.only_gene)}

    @property
    def shared(self) -> list[ReadGeneName]:
        """The names several genes have: the panel names none of those genes with it."""
        return [read for read in self.read if len(read.genes) > 1]

    @property
    def unchecked(self) -> bool:
        """Whether the gene names were not loaded, so that a former name reads as an unknown one."""
        return any(read.state == "not_loaded" for read in self.read)

    def kept_names(self) -> dict[str, str]:
        """The gene the panel keeps for each symbol it was given, by the symbol in capitals."""
        kept = {read.name.upper(): _kept_symbol(read) for read in self.read}
        return {name: self.folded_into.get(symbol, symbol) for name, symbol in kept.items()}

    def said_of_names(self) -> str:
        """What a panel's writer adds to its message: the names it replaced, those it could not."""
        said = [f"{name} is saved as {symbol}" for name, symbol in self.replaced.items()]
        said += [f"{read.meaning}, so it is kept as given" for read in self.shared]
        if self.unchecked:
            said.append(NAMES_NOT_LOADED.removesuffix("."))
        return "".join(f"; {sentence}" for sentence in said)

    def name_metadata(self) -> dict[str, Any]:
        """The replaced names as a panel's version keeps them, each as it was given."""
        return {"replaced_names": self.replaced} if self.replaced else {}

    def folded(self) -> _GeneResolution:
        """The genes as a panel keeps them: a symbol that names the same gene as one of the
        Ensembl gene IDs (the ID HGNC gives the symbol, or the symbol the ID has, in any
        capitals) is that gene, kept once, by its ID, with the ID's regions alone. The symbol's
        own regions are left out: in a reference that gives other symbols (GRCh37's), the symbol
        may be another gene's. A symbol that two of the IDs share stays as it is, as it names
        neither of them alone."""
        ids_by_symbol: dict[str, list[str]] = {}
        for gene_id, symbol in self.symbols.items():
            ids_by_symbol.setdefault(symbol.upper(), []).append(gene_id)
        given_ids = {name for name in self.names if ensembl_gene_id(name)}
        for read in self.read:
            if (gene := read.only_gene) and gene.ensembl_gene_id in given_ids:
                ids_by_symbol[gene.symbol.upper()] = [gene.ensembl_gene_id]
        into: dict[str, str] = {
            name: ids_by_symbol[name.upper()][0]
            for name in self.names
            if not ensembl_gene_id(name) and len(ids_by_symbol.get(name.upper(), [])) == 1
        }
        if not into:
            return self
        return _GeneResolution(
            names=[name for name in self.names if name not in into],
            regions=[region for region in self.regions if region.gene not in into],
            missing=[name for name in self.missing if name not in into],
            symbols=self.symbols,
            read=self.read,
            folded_into=into,
        )


def _kept_symbol(read: ReadGeneName) -> str:
    """A symbol as a panel keeps it: the present one of the one gene it means, else as given."""
    return gene.symbol if (gene := read.only_gene) else read.name


async def _gene_loci_by_symbol(
    session: AsyncSession,
    symbols: Sequence[str],
    *,
    without_ensembl_gene_id: bool = False,
) -> dict[str, list[dict[str, Any]]]:
    """Each symbol's longest locus in every loaded assembly that has it, by the symbol in
    capitals. ``without_ensembl_gene_id`` reads only the genes the reference gives no Ensembl
    gene ID: those of a RefSeq-derived reference (T2T's), where an ID cannot be looked up."""
    if not symbols:
        return {}
    only_without_id = "AND (g.extra ->> 'ensembl_gene_id') IS NULL" if without_ensembl_gene_id else ""
    # One text[] parameter, not one per gene (an expanding IN): asyncpg takes at most 32,767
    # per statement, and a panel names any number of genes.
    result = await session.execute(
        text(
            f"""
            SELECT DISTINCT ON (upper(g.hgnc_symbol), g.assembly_id)
                upper(g.hgnc_symbol) AS symbol_key,
                g.assembly_id::text AS assembly_id,
                a.assembly_name,
                g.chr,
                g.start,
                g."end" AS "end"
            FROM genes g
            JOIN assemblies a ON a.id = g.assembly_id
            WHERE upper(g.hgnc_symbol) = ANY(CAST(:symbols AS text[]))
              {only_without_id}
            ORDER BY
                upper(g.hgnc_symbol),
                g.assembly_id,
                (g."end" - g.start) DESC,
                g.start,
                g."end"
            """
        ),
        {"symbols": list(dict.fromkeys(symbol.upper() for symbol in symbols))},
    )
    by_symbol: dict[str, list[dict[str, Any]]] = {}
    for row in result.mappings().all():
        by_symbol.setdefault(str(row["symbol_key"]), []).append(dict(row))
    return by_symbol


async def _gene_loci_by_ensembl_id(
    session: AsyncSession,
    gene_ids: Sequence[str],
) -> dict[str, list[dict[str, Any]]]:
    """Each Ensembl gene ID's longest locus, with that gene's symbol, in every loaded assembly
    whose gene reference gives it, by the ID."""
    if not gene_ids:
        return {}
    result = await session.execute(
        text(
            """
            SELECT DISTINCT ON (g.extra ->> 'ensembl_gene_id', g.assembly_id)
                g.extra ->> 'ensembl_gene_id' AS ensembl_gene_id,
                g.hgnc_symbol,
                g.assembly_id::text AS assembly_id,
                a.assembly_name,
                g.chr,
                g.start,
                g."end" AS "end"
            FROM genes g
            JOIN assemblies a ON a.id = g.assembly_id
            WHERE (g.extra ->> 'ensembl_gene_id') = ANY(CAST(:gene_ids AS text[]))
            ORDER BY
                g.extra ->> 'ensembl_gene_id',
                g.assembly_id,
                (g."end" - g.start) DESC,
                g.start,
                g."end"
            """
        ),
        {"gene_ids": list(dict.fromkeys(gene_ids))},
    )
    by_id: dict[str, list[dict[str, Any]]] = {}
    for row in result.mappings().all():
        by_id.setdefault(str(row["ensembl_gene_id"]), []).append(dict(row))
    return by_id


async def _gene_loci_by_name(session: AsyncSession, read: Sequence[ReadGeneName]) -> dict[str, list[dict[str, Any]]]:
    """Each symbol's locus in every loaded assembly that has it, by the name the panel keeps.

    A gene HGNC names is found by the Ensembl gene ID it gives, where that assembly's gene
    reference has the ID, else by its present symbol, else by a former one it alone had: a
    reference older than the symbol has the gene too. Any other name is looked up as it is
    written, and one several genes have not at all."""
    genes = [gene for entry in read if (gene := entry.only_gene)]
    by_id = await _gene_loci_by_ensembl_id(session, [gene.ensembl_gene_id for gene in genes if gene.ensembl_gene_id])
    symbols = {gene.symbol: gene.symbols for gene in genes} | {
        entry.name: [entry.name] for entry in read if not entry.genes
    }
    by_symbol = await _gene_loci_by_symbol(session, [symbol for named in symbols.values() for symbol in named])
    ids = {gene.symbol: gene.ensembl_gene_id for gene in genes}
    loci: dict[str, list[dict[str, Any]]] = {}
    for name, named in symbols.items():
        by_assembly: dict[str, dict[str, Any]] = {}
        for rows in (by_id.get(ids.get(name) or "", []), *(by_symbol.get(symbol.upper(), []) for symbol in named)):
            for row in rows:
                by_assembly.setdefault(row["assembly_id"], row)
        loci[name] = list(by_assembly.values())
    return loci


def _reference_symbol(gene_id: str, rows: list[dict[str, Any]]) -> str | None:
    """The symbol the gene reference gives an Ensembl gene ID: that of its first assembly in
    display order. GENCODE names a gene that has no symbol by its ID, which is no symbol."""
    for row in _by_assembly_rank(rows):
        symbol = str(row.get("hgnc_symbol") or "").strip()
        if symbol and ensembl_gene_id(symbol) != gene_id:
            return symbol
    return None


async def _resolve_gene_regions(
    session: AsyncSession,
    names: Sequence[str],
    *,
    stated_symbols: Mapping[str, str] | None = None,
) -> _GeneResolution:
    """Each gene's locus in every loaded assembly that has it, tagged with that assembly.

    A panel is a gene list; its coordinates depend on the assembly, so each region is kept
    with its assembly and a family's panel filter reads only its own assembly's: a GRCh38
    family is never filtered on T2T coordinates, nor a T2T family on GRCh38 ones. A gene is
    "missing" only when no loaded assembly has it.

    A symbol, a former or another name is read by the one rule of gene names (``gene_names``): a
    name of one gene is that gene, kept by its present symbol; a name of several genes is kept as
    given and gets no coordinates, whatever a gene reference holds under it (``_gene_loci_by_name``).

    A gene named by its Ensembl gene ID is looked up by the ID, in every reference that gives its
    genes Ensembl IDs (GENCODE's), and gets the symbol that reference gives it: that of its first
    assembly in display order, or, for an ID none of them knows, the one ``stated_symbols`` gives
    (the source panel's). In a reference that gives its genes no Ensembl ID (a RefSeq-derived one,
    T2T's), that symbol is looked up instead, among those genes only: a gene that has an Ensembl ID
    is never taken for an ID by its symbol.
    """
    given = list(dict.fromkeys(panel_gene_name(name) for name in names if name and str(name).strip()))
    if not given:
        return _GeneResolution(names=[], regions=[], missing=[], symbols={})
    gene_ids = [name for name in given if ensembl_gene_id(name)]
    read = await read_gene_names(session, [name for name in given if not ensembl_gene_id(name)])
    kept = {entry.name.upper(): _kept_symbol(entry) for entry in read}
    names_kept = list(dict.fromkeys(kept.get(name.upper(), name) for name in given))
    loci = await _gene_loci_by_name(session, read)
    by_id = await _gene_loci_by_ensembl_id(session, gene_ids)

    symbols: dict[str, str] = {}
    for gene_id in gene_ids:
        symbol = _reference_symbol(gene_id, by_id.get(gene_id, [])) or (stated_symbols or {}).get(gene_id)
        if symbol:
            symbols[gene_id] = symbol
    stand_ins = await _gene_loci_by_symbol(session, list(symbols.values()), without_ensembl_gene_id=True)
    for gene_id, symbol in symbols.items():
        by_id.setdefault(gene_id, []).extend(stand_ins.get(symbol.upper(), []))
    loci |= by_id

    missing_genes: list[str] = []
    regions: list[GeneLocation] = []
    for name in names_kept:
        matches = loci.get(name)
        if not matches:
            missing_genes.append(name)
            continue
        for match in _by_assembly_rank(matches):
            regions.append(
                GeneLocation(
                    gene=name,
                    chr=match["chr"],
                    start=int(match["start"]),
                    end=int(match["end"]),
                    assembly_id=match["assembly_id"],
                    assembly=match["assembly_name"],
                )
            )
    return _GeneResolution(names=names_kept, regions=regions, missing=missing_genes, symbols=symbols, read=read)


async def check_gene_symbols(session: AsyncSession, names: list[str]) -> GeneSymbolCheckOut:
    """Which names a panel would get coordinates for, and which it would not, before an
    admin saves them: a name no loaded assembly knows (a typo, a retired Ensembl gene ID) is kept
    in the panel's gene list but has no region, so a filter on the panel finds nothing in it. A
    former or other name comes with the symbol the panel would keep, one of several genes with
    those genes for the admin to choose from, and an Ensembl gene ID with the symbol of the gene it
    names, for the admin to see which gene that is."""
    resolution = await _resolve_gene_regions(session, names)
    shared = {read.name for read in resolution.shared}
    missing = set(resolution.missing)
    return GeneSymbolCheckOut(
        found=[name for name in resolution.names if name not in missing],
        missing=[name for name in resolution.missing if name not in shared],
        symbols={gene_id: symbol for gene_id, symbol in resolution.symbols.items() if gene_id not in missing},
        saved_as=resolution.replaced,
        to_choose=[
            GeneNameChoiceOut(name=read.name, meaning=read.meaning, symbols=[gene.symbol for gene in read.genes])
            for read in resolution.shared
        ],
        name_notes=panel_name_notes(resolution.read),
    )
