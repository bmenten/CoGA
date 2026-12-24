"""The one rule that reads a gene's name (REQ-DATA-020): what each kind of name means to a search,
and the sentence its reader gets.

The names are HGNC's own of real genes, public reference data: ``GBA`` is a former symbol of
``GBA1`` alone; ``MLL2`` was the symbol of ``KMT2D`` and is an alias of ``KMT2B``; ``AGT`` is a
present symbol and an alias of ``AGXT``. The table itself is read in
``integration/test_gene_names_integration.py``.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from backend.app.schemas import GeneNameNoteOut
from backend.app.services import gene_names
from backend.app.services.clickhouse_variant_queries import _small_annotation_filter_clauses
from backend.app.services.family_variant_filters import SmallVariantQueryFilters
from backend.app.services.gene_info_bulk_sources import GeneBulkSourceDataset
from backend.app.services.gene_names import SearchGenes, read_search_genes
from backend.tests._gene_name_fakes import named, serve_gene_names
from backend.tests.integration._datastores import proband_context

_GENES = {
    "GBA1": [named("GBA1", former=["GBA"], ensembl_gene_id="ENSG00000177628")],
    "GBA": [named("GBA1", "former", former=["GBA"], ensembl_gene_id="ENSG00000177628")],
    "GCB": [named("GBA1", "alias", former=["GBA"], ensembl_gene_id="ENSG00000177628")],
    "MLL2": [named("KMT2D", "former", ensembl_gene_id="ENSG00000167548"), named("KMT2B", "alias")],
    "AGT": [named("AGT"), named("AGXT", "alias")],
    "P40": [named("GENEA", "alias"), named("GENEB", "alias"), named("GENEC", "former")],
}


def _read(monkeypatch: pytest.MonkeyPatch, **typed: Any) -> SearchGenes:
    serve_gene_names(monkeypatch, _GENES, unknown=["FOO1"])
    return asyncio.run(read_search_genes(None, **{"gene": None, **typed}))  # type: ignore[arg-type]


def _line(text: str, *, warning: bool = False) -> GeneNameNoteOut:
    return GeneNameNoteOut(text=text, warning=warning)


@pytest.mark.parametrize(
    ("typed", "searched", "notes"),
    [
        # An annotation from before the renaming writes GBA: the present symbol finds it as well.
        ("GBA1", "GBA1, ENSG00000177628, GBA", []),
        ("gba", "gba, GBA1, ENSG00000177628", [_line("gba is a former name of GBA1: the search reads GBA1.")]),
        ("GCB", "GCB, GBA1, ENSG00000177628, GBA", [_line("GCB is another name of GBA1: the search reads GBA1.")]),
        (
            "MLL2",
            "MLL2, KMT2D, ENSG00000167548, KMT2B",
            [
                _line(
                    "MLL2 is a former name of KMT2D and another name of KMT2B: the search reads both. "
                    "Type one of them to read it alone."
                )
            ],
        ),
        (
            "P40",
            "P40, GENEA, GENEB, GENEC",
            [
                _line(
                    "P40 is a former name of GENEC and another name of GENEA and GENEB: the search reads all "
                    "of them. Type one of them to read it alone."
                )
            ],
        ),
        # A present symbol means its own gene, never the other one it is an alias of.
        ("AGT", "AGT", [_line("AGT is also another name of AGXT.")]),
        # A name of the gene reference alone, a clone's say, is searched as it is written.
        ("AC012345.1", "AC012345.1", []),
        ("FOO1", "FOO1", [_line("FOO1: no gene has this name, so it is searched as typed only.", warning=True)]),
        # Each gene once, however often and under whichever name it is typed.
        (
            "GBA GBA1, gba",
            "GBA, GBA1, ENSG00000177628",
            [_line("GBA is a former name of GBA1: the search reads GBA1.")],
        ),
    ],
)
def test_a_search_keeps_every_name_of_the_genes_typed(
    monkeypatch: pytest.MonkeyPatch, typed: str, searched: str, notes: list[GeneNameNoteOut]
) -> None:
    genes = _read(monkeypatch, gene=typed)
    assert (genes.gene, genes.exclude_gene, genes.notes) == (searched, None, notes)


@pytest.mark.parametrize(
    ("typed", "left_out", "notes"),
    [
        ("GBA", "GBA, GBA1, ENSG00000177628", [_line("GBA is a former name of GBA1: the search leaves out GBA1.")]),
        # A name of several genes leaves none of them out: too many variants shown is the safe side.
        (
            "MLL2, GBA1",
            "GBA1, ENSG00000177628, GBA",
            [
                _line(
                    "MLL2 is a former name of KMT2D and another name of KMT2B: the search leaves out neither. "
                    "Type the one to leave out.",
                    warning=True,
                )
            ],
        ),
        (
            "P40",
            None,
            [
                _line(
                    "P40 is a former name of GENEC and another name of GENEA and GENEB: the search leaves out "
                    "none of them. Type the one to leave out.",
                    warning=True,
                )
            ],
        ),
        ("AGT", "AGT", [_line("AGT is also another name of AGXT.")]),
        ("FOO1", "FOO1", [_line("FOO1: no gene has this name, so it is left out as typed only.", warning=True)]),
    ],
)
def test_a_name_of_several_genes_leaves_none_of_them_out(
    monkeypatch: pytest.MonkeyPatch, typed: str, left_out: str | None, notes: list[GeneNameNoteOut]
) -> None:
    genes = _read(monkeypatch, exclude_gene=typed)
    assert (genes.gene, genes.exclude_gene, genes.notes) == (None, left_out, notes)


def test_names_not_loaded_are_searched_as_typed_and_said_to_be_unchecked(monkeypatch: pytest.MonkeyPatch) -> None:
    serve_gene_names(monkeypatch, _GENES, unknown=["FOO1"], loaded=False)
    genes = asyncio.run(read_search_genes(None, gene="GBA FOO1", exclude_gene="MLL2"))  # type: ignore[arg-type]
    assert (genes.gene, genes.exclude_gene) == ("GBA, FOO1", "MLL2")
    # Never "no gene has this name": nobody checked.
    assert genes.notes == [
        _line(
            "The gene names are not loaded, so a former name could not be checked. "
            "Searched as typed: GBA, FOO1 and MLL2.",
            warning=True,
        )
    ]


def test_a_search_without_a_gene_reads_no_name() -> None:
    genes = asyncio.run(read_search_genes(None, gene="  "))  # type: ignore[arg-type]
    assert (genes.gene, genes.exclude_gene, genes.notes) == (None, None, [])


def test_a_former_symbol_the_filter_would_read_as_two_is_left_out(monkeypatch: pytest.MonkeyPatch) -> None:
    serve_gene_names(monkeypatch, {"GENEA": [named("GENEA", former=["GENE OLD", "GENEOLD"])]})
    assert asyncio.run(read_search_genes(None, gene="GENEA")).gene == "GENEA, GENEOLD"  # type: ignore[arg-type]


def test_a_gene_keeps_the_strongest_kind_of_each_name_hgnc_gives_it() -> None:
    assert gene_names._published_names(
        {"symbol": "C9orf72", "aliases": ["alsftd", "OLD1", " "], "previous_symbols": ["OLD1", "c9orf72"]}
    ) == {"ALSFTD": "alias", "OLD1": "former", "C9ORF72": "current"}


@pytest.mark.parametrize("status", ["error", "missing", "success"])
def test_a_download_that_gave_no_gene_leaves_the_names_as_they_are(status: str) -> None:
    hgnc = GeneBulkSourceDataset(name="HGNC complete set", source_url="https://example.test", status=status)
    # No session to write with: a write would fail here.
    asyncio.run(gene_names.replace_gene_names(None, hgnc))  # type: ignore[arg-type]


def test_the_small_variant_search_reads_the_added_names_through_the_same_gene_index_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def query(gene: str | None) -> tuple[list[str], dict[str, Any]]:
        params: dict[str, Any] = {}
        filters = SmallVariantQueryFilters(page=1, page_size=1, gene=gene)
        return _small_annotation_filter_clauses(proband_context("family-uuid", "F1", "project-1"), filters, params=params), params

    typed, typed_params = query("GBA1")
    widened, widened_params = query(_read(monkeypatch, gene="GBA1").gene)
    # The same query, with more names in its one list: no other table, join or condition.
    assert widened == typed and typed
    assert widened_params.keys() == typed_params.keys()
    names = {tuple(value) for key, value in widened_params.items() if value != typed_params[key]}
    assert {frozenset(value) for value in names} == {frozenset({"gba1", "gba", "ensg00000177628"})}
