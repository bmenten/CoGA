"""The one rule that reads a gene's name, wherever a name is typed or uploaded (REQ-DATA-020).

HGNC renames genes, and papers and panels keep the older names. ``gene_names`` (02_reference.sql)
holds HGNC's own names of every human gene: its present symbol, the symbols it had before and its
aliases. A whole gene reference sync fills it (``replace_gene_names``). A name is read through it so:

1. a present symbol always means its own gene, also when it is another gene's older name or alias;
2. a former symbol or an alias of exactly one gene means that gene;
3. a former symbol or an alias of several genes means each of them;
4. any other name is no gene's: it is searched as typed only, and the reader is told so.

Case never matters. A name HGNC does not hold that the gene reference does (a clone's symbol, an
Ensembl gene ID) is looked up as it is written. Names of other registers (NCBI's, dbNSFP's) do not
count. While the names are not loaded, every name is looked up as written, and the reader is told
that an older name could not be checked.

A search never drops the typed name: an annotation made before a renaming writes the older symbol
and a later one the present symbol, so a gene is searched by the typed name, its present symbol, its
Ensembl gene ID and the former symbols no other gene has (``ReadGeneName.search_terms``). No caller
translates a name itself, and each shows the sentences given here.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import GeneNameNoteOut
from .ensembl_gene_ids import ensembl_gene_id
from .gene_info_dbnsfp_parser import GeneBulkSourceDataset
from .variant_query_common import _split_gene_terms

GeneNameKind = Literal["current", "former", "alias"]
# What a name turned out to be: read as the genes it names, a name of the gene reference alone,
# no gene's, or not checked as the names are not loaded.
GeneNameState = Literal["read", "as_written", "unknown", "not_loaded"]

NAMES_NOT_LOADED = "The gene names are not loaded, so a former name could not be checked."

_KIND_WORDS: tuple[tuple[GeneNameKind, str], ...] = (
    ("former", "a former name of"),
    ("alias", "another name of"),
)


@dataclass(frozen=True, slots=True)
class NamedGene:
    """A gene HGNC gives a name to, and which kind of name it is."""

    hgnc_id: str
    symbol: str
    kind: GeneNameKind
    ensembl_gene_id: str | None
    # Its former symbols that no other gene has as a name, in capitals.
    former_symbols: tuple[str, ...]

    @property
    def symbols(self) -> list[str]:
        """The symbols an annotation or a gene reference may hold the gene under, and no other."""
        return [self.symbol, *self.former_symbols]

    @property
    def search_names(self) -> list[str]:
        """Its symbols and its Ensembl gene ID."""
        return [*self.symbols, *([self.ensembl_gene_id] if self.ensembl_gene_id else [])]


@dataclass(frozen=True, slots=True)
class ReadGeneName:
    """A name as it was given (``name``) and what it was read as."""

    name: str
    state: GeneNameState
    # The genes it means: one, or each of several; none unless ``state`` is ``read``.
    genes: tuple[NamedGene, ...] = ()
    # The genes a present symbol is an older or another name of too, which it does not mean.
    also: tuple[NamedGene, ...] = ()

    @property
    def is_gene(self) -> bool:
        """Whether a gene has the name: HGNC's names or the gene reference hold it."""
        return self.state in ("read", "as_written")

    @property
    def only_gene(self) -> NamedGene | None:
        """The gene it means, when it means exactly one."""
        return self.genes[0] if len(self.genes) == 1 else None

    @property
    def names_by_gene(self) -> list[tuple[str, list[str]]]:
        """Each gene it means, or the name as given where HGNC holds none of it, with the names a
        gene reference may hold it under."""
        return [(gene.symbol, gene.search_names) for gene in self.genes] or [(self.name, [self.name])]

    @property
    def search_terms(self) -> list[str]:
        """The names a search of it looks for, each once: the name as given, then of each gene
        its present symbol, its Ensembl gene ID and the former symbols it alone has."""
        return _once([self.name, *(name for gene in self.genes for name in gene.search_names)])

    @property
    def meaning(self) -> str:
        """What the name is, where it is not the present symbol of the gene it means: ``MLL2 is a
        former name of KMT2D and another name of KMT2B``."""
        return f"{self.name} is {_kinds(self.genes)}"

    @property
    def renamed(self) -> bool:
        """Whether it means a gene, or several, by a name that is not the present symbol."""
        return any(gene.kind != "current" for gene in self.genes)


def _once(names: Iterable[str]) -> list[str]:
    """Each name once, in any capitals, as first written."""
    kept: dict[str, str] = {}
    for name in names:
        kept.setdefault(name.upper(), name)
    return list(kept.values())


def _joined(names: Sequence[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _kinds(genes: Sequence[NamedGene]) -> str:
    return " and ".join(
        f"{words} {_joined(symbols)}"
        for kind, words in _KIND_WORDS
        if (symbols := [gene.symbol for gene in genes if gene.kind == kind])
    )


# --- Reading -----------------------------------------------------------------------------------

_NAMES_LOADED_SQL = text("SELECT EXISTS (SELECT 1 FROM gene_names)")

_NAMED_GENES_SQL = """
    SELECT named.name, named.hgnc_id, named.symbol, named.kind, named.ensembl_gene_id,
           ARRAY(
               SELECT former.name
               FROM gene_names former
               WHERE former.hgnc_id = named.hgnc_id
                 AND former.kind = 'former'
                 AND NOT EXISTS (
                     SELECT 1 FROM gene_names other
                     WHERE other.name = former.name AND other.hgnc_id <> former.hgnc_id
                 )
               ORDER BY former.name
           ) AS former_symbols
    FROM gene_names named
"""
_GENES_OF_NAMES_SQL = text(
    _NAMED_GENES_SQL
    + """
    WHERE named.name = ANY(CAST(:names AS text[]))
    ORDER BY named.name, array_position(ARRAY['current', 'former', 'alias'], named.kind), named.symbol
    """
)

# The names the loaded gene references hold: a symbol, or an Ensembl gene ID.
_REFERENCE_NAMES_SQL = """
    SELECT upper(hgnc_symbol) AS name FROM genes WHERE upper(hgnc_symbol) = ANY(CAST(:names AS text[]))
    UNION
    SELECT extra ->> 'ensembl_gene_id' FROM genes
    WHERE (extra ->> 'ensembl_gene_id') = ANY(CAST(:gene_ids AS text[]))
    UNION
    SELECT ensembl_gene_id FROM gene_names WHERE ensembl_gene_id = ANY(CAST(:gene_ids AS text[]))
"""
# For a look-up that takes a transcript by its accession as well.
_REFERENCE_ACCESSIONS_SQL = """
    UNION
    SELECT upper(gene_id) FROM genes WHERE upper(gene_id) = ANY(CAST(:names AS text[]))
"""


def _named_gene(row: RowMapping) -> NamedGene:
    return NamedGene(
        hgnc_id=row["hgnc_id"],
        symbol=row["symbol"],
        kind=row["kind"],
        ensembl_gene_id=row["ensembl_gene_id"],
        former_symbols=tuple(row["former_symbols"]),
    )


def _read_name(name: str, genes: Sequence[NamedGene]) -> ReadGeneName:
    """The rule: the gene whose present symbol it is, else every gene it is a name of."""
    current = tuple(gene for gene in genes if gene.kind == "current")
    if not current:
        return ReadGeneName(name, "read", tuple(genes))
    return ReadGeneName(name, "read", current, tuple(gene for gene in genes if gene.kind != "current"))


async def _genes_by_name(session: AsyncSession, names: Sequence[str]) -> dict[str, list[NamedGene]]:
    rows = (await session.execute(_GENES_OF_NAMES_SQL, {"names": [name.upper() for name in names]})).mappings().all()
    genes: dict[str, list[NamedGene]] = defaultdict(list)
    for row in rows:
        genes[row["name"]].append(_named_gene(row))
    return genes


async def _in_gene_reference(session: AsyncSession, names: Sequence[str], *, accessions: bool) -> set[str]:
    """Those of ``names`` a loaded gene reference holds as it is written."""
    if not names:
        return set()
    held = await session.execute(
        text(_REFERENCE_NAMES_SQL + (_REFERENCE_ACCESSIONS_SQL if accessions else "")),
        {
            "names": [name.upper() for name in names],
            "gene_ids": [gene_id for name in names if (gene_id := ensembl_gene_id(name))],
        },
    )
    found = set(held.scalars().all())
    return {name for name in names if (ensembl_gene_id(name) or name.upper()) in found}


async def read_gene_names(
    session: AsyncSession, names: Iterable[str], *, accessions: bool = False
) -> list[ReadGeneName]:
    """What each of ``names`` means, in their order, each once. ``accessions``: the caller looks a
    transcript up by its accession too, so one the gene reference holds is not an unknown name."""
    given = _once(cleaned for name in names if (cleaned := str(name).strip()))
    if not given:
        return []
    if not (await session.execute(_NAMES_LOADED_SQL)).scalar_one():
        return [ReadGeneName(name, "not_loaded") for name in given]
    genes = await _genes_by_name(session, given)
    held = await _in_gene_reference(
        session, [name for name in given if name.upper() not in genes], accessions=accessions
    )
    return [
        _read_name(name, genes[name.upper()])
        if name.upper() in genes
        else ReadGeneName(name, "as_written" if name in held else "unknown")
        for name in given
    ]


async def matching_names(session: AsyncSession, symbols: Iterable[str]) -> dict[str, list[str]]:
    """By each of ``symbols`` in capitals, the names its gene is matched by: wherever a stored symbol
    (a saved panel's) is compared with that of an annotation, a gene reference or a pipeline's file,
    either may be the earlier one. The first is the symbol as given, then every symbol of the one gene
    it means; a name of several genes is matched as it is written."""
    return {
        read.name.upper(): _once([read.name, *(gene.symbols if (gene := read.only_gene) else ())])
        for read in await read_gene_names(session, symbols)
    }


# --- A search's gene filters -------------------------------------------------------------------

# The column of a variant list's CSV file that says what the page says above the list.
GENE_NAMES_COLUMN = ("gene_names_read", "Gene names read")


def gene_names_cell(notes: Sequence[GeneNameNoteOut]) -> str:
    return " ".join(note.text for note in notes)


def _line(sentence: str) -> GeneNameNoteOut:
    return GeneNameNoteOut(text=sentence, warning=False)


def _warning(sentence: str) -> GeneNameNoteOut:
    return GeneNameNoteOut(text=sentence, warning=True)


def _also_note(read: ReadGeneName) -> list[GeneNameNoteOut]:
    """The quiet line of a present symbol that is another gene's older or other name as well."""
    return [_line(f"{read.name} is also {_kinds(read.also)}.")] if read.also else []


def _not_loaded_note(names: Sequence[ReadGeneName], what_was_done: str) -> list[GeneNameNoteOut]:
    unchecked = [read.name for read in names if read.state == "not_loaded"]
    if not unchecked:
        return []
    return [_warning(f"{NAMES_NOT_LOADED} {what_was_done}: {_joined(unchecked)}.")]


@dataclass(frozen=True, slots=True)
class SearchGenes:
    """The genes a search keeps and those it leaves out, as their names were typed and read."""

    included: list[ReadGeneName]
    excluded: list[ReadGeneName]

    @property
    def gene(self) -> str | None:
        """The gene filter the search applies: every name of each gene the typed ones mean."""
        return _filter_text(self.included)

    @property
    def exclude_gene(self) -> str | None:
        """The filter of the genes left out. A name of several genes leaves none of them out: too
        many variants shown is the safe side."""
        return _filter_text([read for read in self.excluded if len(read.genes) < 2])

    @property
    def notes(self) -> list[GeneNameNoteOut]:
        """What the search read, where that is not the present symbol as typed: the lines above
        its results, those that say a name was not searched as a gene marked as a warning."""
        notes = [note for read in self.included for note in _included_note(read)]
        notes += [note for read in self.excluded for note in _excluded_note(read)]
        return [*notes, *_not_loaded_note([*self.included, *self.excluded], "Searched as typed")]


def _filter_text(names: Sequence[ReadGeneName]) -> str | None:
    """The filter's text over the names' search terms: a comma between two, as the filter is
    typed. A former symbol the filter would read as two (one with a space) is left out."""
    terms = _once(term for read in names for term in read.search_terms)
    return ", ".join(term for term in terms if _split_gene_terms(term) == [term]) or None


def _included_note(read: ReadGeneName) -> list[GeneNameNoteOut]:
    if read.state == "unknown":
        return [_warning(f"{read.name}: no gene has this name, so it is searched as typed only.")]
    if not read.renamed:
        return _also_note(read)
    if gene := read.only_gene:
        return [_line(f"{read.meaning}: the search reads {gene.symbol}.")]
    every = "both" if len(read.genes) == 2 else "all of them"
    return [_line(f"{read.meaning}: the search reads {every}. Type one of them to read it alone.")]


def _excluded_note(read: ReadGeneName) -> list[GeneNameNoteOut]:
    if read.state == "unknown":
        return [_warning(f"{read.name}: no gene has this name, so it is left out as typed only.")]
    if not read.renamed:
        return _also_note(read)
    if gene := read.only_gene:
        return [_line(f"{read.meaning}: the search leaves out {gene.symbol}.")]
    none = "neither" if len(read.genes) == 2 else "none of them"
    return [_warning(f"{read.meaning}: the search leaves out {none}. Type the one to leave out.")]


async def read_search_genes(
    session: AsyncSession, *, gene: str | None, exclude_gene: str | None = None, accessions: bool = False
) -> SearchGenes:
    """The gene filters of a search as they were typed, read by the rule."""
    return SearchGenes(
        included=await read_gene_names(session, _split_gene_terms(gene), accessions=accessions),
        excluded=await read_gene_names(session, _split_gene_terms(exclude_gene), accessions=accessions),
    )


# --- A panel, a region of interest and the gene page -------------------------------------------


def panel_name_notes(names: Sequence[ReadGeneName]) -> list[GeneNameNoteOut]:
    """What the check of a panel's genes says of their names: the ones the panel keeps by another
    symbol, and the present symbols another gene had or has as a name too. The names of several
    genes are not among them: the check asks to choose."""
    notes: list[GeneNameNoteOut] = []
    for read in names:
        if read.renamed and (gene := read.only_gene):
            notes.append(_line(f"{read.meaning}: the panel keeps {gene.symbol}."))
        else:
            notes += _also_note(read)
    return [*notes, *_not_loaded_note(names, "Kept as typed")]


def refused_name(read: ReadGeneName) -> str | None:
    """Why a name may not stand for a gene where the gene itself must be named (a region of
    interest, a gene of a panel that several have); None for a present symbol."""
    if not read.renamed:
        return None
    return f"{read.meaning}: enter {gene.symbol if (gene := read.only_gene) else 'the one meant'}."


def opened_gene_note(name: ReadGeneName) -> GeneNameNoteOut | None:
    """The line of the page a name opened: which gene that is, or which other genes have the name."""
    if name.renamed:
        return _line(f"{name.meaning}.")
    return next(iter(_also_note(name)), None)


_NAMES_STARTING_WITH_SQL = text(
    _NAMED_GENES_SQL
    + """
    WHERE named.name LIKE :prefix
    ORDER BY named.name <> :query, named.name, named.symbol
    LIMIT :limit
    """
)


async def gene_names_starting_with(session: AsyncSession, query: str, *, limit: int) -> list[tuple[str, NamedGene]]:
    """HGNC's names that start with ``query`` (in capitals), each with a gene it names; the name
    written exactly so first."""
    rows = await session.execute(_NAMES_STARTING_WITH_SQL, {"prefix": f"{query}%", "query": query, "limit": limit})
    return [(row["name"], _named_gene(row)) for row in rows.mappings().all()]


# --- The names HGNC publishes ------------------------------------------------------------------

_INSERT_NAMES_SQL = text(
    """
    INSERT INTO gene_names (name, hgnc_id, symbol, kind, ensembl_gene_id, release_version, source_sha256)
    SELECT name, hgnc_id, symbol, kind, ensembl_gene_id, :release_version, :source_sha256
    FROM unnest(
        CAST(:names AS text[]), CAST(:hgnc_ids AS text[]), CAST(:symbols AS text[]),
        CAST(:kinds AS text[]), CAST(:ensembl_gene_ids AS text[])
    ) AS listed(name, hgnc_id, symbol, kind, ensembl_gene_id)
    """
)
_LOADED_NAMES_SQL = text(
    """
    SELECT release_version, source_sha256, loaded_at,
           (SELECT count(*) FROM gene_names WHERE kind = 'current') AS genes
    FROM gene_names
    LIMIT 1
    """
)


def _published_names(record: Mapping[str, Any]) -> dict[str, GeneNameKind]:
    """A gene's names in capitals, each with its strongest kind: a symbol it had before that HGNC
    lists among its aliases too is a former symbol."""
    listed: tuple[tuple[GeneNameKind, Sequence[str]], ...] = (
        ("alias", record["aliases"]),
        ("former", record["previous_symbols"]),
        ("current", [record["symbol"]]),
    )
    return {cleaned: kind for kind, names in listed for name in names if (cleaned := name.strip().upper())}


async def replace_gene_names(session: AsyncSession, hgnc: GeneBulkSourceDataset) -> None:
    """Replace the names by those of ``hgnc``, HGNC's complete set as read whole, in the caller's
    transaction. A file that could not be read, or names no gene, leaves them as they are."""
    if hgnc.status != "success" or not hgnc.records_by_symbol or hgnc.release is None:
        return
    rows = [
        (name, record["profile"]["hgnc_id"], record["symbol"], kind, record["profile"].get("ensembl_gene_id"))
        for record in hgnc.records_by_symbol.values()
        for name, kind in _published_names(record).items()
    ]
    names, hgnc_ids, symbols, kinds, ensembl_gene_ids = (list(column) for column in zip(*rows, strict=True))
    await session.execute(text("DELETE FROM gene_names"))
    await session.execute(
        _INSERT_NAMES_SQL,
        {
            "names": names,
            "hgnc_ids": hgnc_ids,
            "symbols": symbols,
            "kinds": kinds,
            "ensembl_gene_ids": ensembl_gene_ids,
            "release_version": hgnc.release.label,
            "source_sha256": hgnc.release.checksum,
        },
    )


async def loaded_gene_names(session: AsyncSession) -> RowMapping | None:
    """The HGNC release the names are of (``release_version``, ``source_sha256``), when it was
    loaded (``loaded_at``) and how many genes it names (``genes``); None while none is loaded."""
    return (await session.execute(_LOADED_NAMES_SQL)).mappings().first()
