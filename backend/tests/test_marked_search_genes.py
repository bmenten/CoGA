"""Which variants the searches marked for an analysis cover (``marked_search_genes``): the one rule by
which a ClinVar pathogenic variant nobody reviewed is named or only counted at the sign-out
(REQ-TRACE-016). Each filter that chooses genes, alone and together, and every case in which it cannot be
told. Synthetic values only."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from backend.app.schemas.signed_record import Unavailable
from backend.app.schemas.signed_record_searches import SnapshotMarkedSearch, SnapshotMarkedSearches
from backend.app.services import marked_search_genes as rule
from backend.app.services.marked_searches import search_filters
from backend.tests._gene_name_fakes import named, serve_gene_names
from backend.tests._signed_record_fixture import SNAPSHOT_BODY

_MARK = SNAPSHOT_BODY["marked_searches"]["searches"][0]
_PANEL = "00000000-0000-0000-0000-000000000001"
# The panel's versions CoGA holds, as panel_version_genes reads them.
_HELD = {(_PANEL, 1): {"SYNA": "SYNA"}, (_PANEL, 2): {"ENSG00000000002": "SYNB"}, (_PANEL, 4): {"NEWA": "NEWA"}}
# A variant of three bases in SYNA on chromosome 1.
_IN_SYNA: tuple[str, int, int, set[str]] = ("1", 1000, 1002, {"SYNA", "ENSG00000000001"})
# What a typed name was read as when its search was marked, by the name; any other name is the annotation's own.
_READ_AS = {"NEWA": ["NEWA"], "ALIASB": ["SYNB"], "SHARED": ["SYNA", "SYNB"]}


def _marked(version: int | None = None, *, kind: str = "small_variants", **filters: Any) -> SnapshotMarkedSearch:
    """A mark of a search by ``filters`` (the list's query parameters), limited to the panel at
    ``version``: its filters, and what its gene names were read as, as marking the search holds them."""
    entries = search_filters({**({"panel_id": _PANEL} if version else {}), **filters})
    return SnapshotMarkedSearch.model_validate(
        {
            **_MARK,
            "kind": kind,
            "filters": [entry.model_dump() for entry in entries],
            "inputs": {
                **_MARK["inputs"],
                "panel": {**_MARK["inputs"]["panel"], "panel_id": _PANEL, "version": version} if version else None,
                "gene_names": [
                    {
                        "filter": entry.name,
                        "name": name,
                        "state": "read" if name in _READ_AS else "as_written",
                        "genes": [{"symbol": gene, "hgnc_id": f"HGNC:{gene}"} for gene in _READ_AS.get(name, [])],
                    }
                    for entry in entries
                    if entry.name in ("gene", "exclude_gene")
                    for name in entry.values
                ],
            },
        }
    )


@pytest.fixture
def queries(monkeypatch: pytest.MonkeyPatch) -> list[set[tuple[str, int]]]:
    """The panel versions each query asked for. HGNC's names now: NEWA was SYNA before."""
    asked: list[set[tuple[str, int]]] = []

    async def genes(_session: Any, panels: Any) -> Any:
        asked.append(set(panels))
        return {key: names for key, names in _HELD.items() if key in panels}

    monkeypatch.setattr(rule, "panel_version_genes", genes)
    serve_gene_names(
        monkeypatch,
        {
            "NEWA": [named("NEWA", former=["SYNA"], ensembl_gene_id="ENSG00000000001")],
            "SYNA": [named("NEWA", "former", former=["SYNA"], ensembl_gene_id="ENSG00000000001")],
            "SYNB": [named("SYNB")],
        },
    )
    return asked


def _read(*marks: SnapshotMarkedSearch) -> rule.MarkedGenes:
    session: Any = None
    return asyncio.run(rule.marked_search_genes(session, SnapshotMarkedSearches(searches=list(marks))))


@pytest.mark.usefixtures("queries")
@pytest.mark.parametrize(
    ("mark", "covered"),
    [
        pytest.param(_marked(), True, id="no filter: the whole genome"),
        pytest.param(_marked(1), True, id="a gene of the panel's version"),
        pytest.param(_marked(2), False, id="not a gene of the panel's other version"),
        pytest.param(_marked(4), True, id="a gene the panel holds by its present name, the annotation by a former one"),
        pytest.param(_marked(gene="SYNB, syna"), True, id="a gene of the list, in any capitals"),
        pytest.param(_marked(gene="ENSG00000000001"), True, id="a gene listed by its Ensembl ID"),
        pytest.param(_marked(gene="SYNB"), False, id="not a gene of the list"),
        pytest.param(_marked(gene="NEWA"), True, id="a gene listed by its present name, the annotation by a former one"),
        pytest.param(_marked(gene="ALIASB"), False, id="another gene, listed by an alias"),
        pytest.param(_marked(gene="SHARED"), True, id="a name of several genes, the variant's among them"),
        pytest.param(_marked(1, gene="SYNB"), False, id="in the panel, not in the list beside it"),
        pytest.param(_marked(chromosome="chr1"), True, id="on the chromosome"),
        pytest.param(_marked(chromosome="2"), False, id="on another chromosome"),
        pytest.param(_marked(chromosome="1", start=1000, end=1000), True, id="its position in the location"),
        pytest.param(_marked(chromosome="1", start=1001, end=2000), False, id="its position before the location"),
        pytest.param(_marked(chromosome="1", start=1, end=999), False, id="its position after the location"),
        pytest.param(_marked(intervals="1:1002-1100"), True, id="an interval that reaches its last base"),
        pytest.param(_marked(intervals="1:1003-1100;2:900-1100"), False, id="in none of the intervals"),
        pytest.param(_marked(2, intervals="1:900-1100"), False, id="in the interval, not in the panel beside it"),
        pytest.param(_marked(1, exclude_gene="SYNA"), False, id="a gene the search leaves out"),
        pytest.param(_marked(exclude_gene="NEWA"), False, id="left out by its present name"),
        pytest.param(_marked(exclude_gene="SHARED"), True, id="a name of several genes leaves none of them out"),
        pytest.param(_marked(1, exclude_gene="SYNB"), True, id="another gene left out"),
        pytest.param(_marked(exclude_intervals="1:1002-1100"), False, id="an interval the search leaves out"),
        pytest.param(_marked(exclude_intervals="1:1003-1100"), True, id="beside the interval left out"),
        pytest.param(
            _marked(1, impact=["HIGH"], max_gnomad_af=0.01, inheritance="recessive_homozygous", pass_only=True),
            True,
            id="filters that keep some variants of a gene narrow no gene",
        ),
    ],
)
def test_what_a_marked_search_covers(mark: SnapshotMarkedSearch, covered: bool) -> None:
    marked = _read(mark)
    assert marked.every_gene is None
    assert marked.cover(*_IN_SYNA) is covered


def test_a_variant_in_no_gene_is_covered_by_its_place_alone(queries: list[Any]) -> None:
    between_genes: tuple[str, int, int, set[str]] = ("1", 1000, 1000, set())
    assert _read(_marked(intervals="1:900-1100")).cover(*between_genes)
    assert not _read(_marked(1)).cover(*between_genes)


def test_several_marks_cover_what_one_of_them_covers(queries: list[Any]) -> None:
    marked = _read(_marked(1), _marked(2), _marked(gene="SYNC", chromosome="3"))
    assert marked.cover(*_IN_SYNA)
    assert marked.cover("7", 5, 5, {"SYNB"})
    assert marked.cover("3", 5, 5, {"SYNC"})
    assert not marked.cover("4", 5, 5, {"SYNC"})
    # The panels of all the marks are read in one query.
    assert queries == [{(_PANEL, 1), (_PANEL, 2)}]


def test_every_gene_is_covered_when_a_panel_s_genes_can_no_longer_be_read(queries: list[Any]) -> None:
    """A deleted panel, or a version CoGA does not hold: the mark beside it is no help, as what this
    search read is not known."""
    marked = _read(_marked(3), _marked(1))
    assert marked.every_gene == "panel_not_held"
    assert [(panel.panel_id, panel.version) for panel in marked.panels_not_held] == [(_PANEL, 3)]
    assert marked.cover("9", 5, 5, {"SYNZ"})


def test_every_gene_is_covered_without_a_marked_small_variant_search(queries: list[Any]) -> None:
    for marks in ([], [_marked(1, kind="structural_variants")]):
        marked = _read(*marks)
        assert (marked.every_gene, marked.panels_not_held) == ("no_marked_search", ())
        assert marked.cover(*_IN_SYNA)
    assert queries == []


def test_every_gene_is_covered_when_the_marks_could_not_be_read() -> None:
    session: Any = None
    marked = asyncio.run(rule.marked_search_genes(session, Unavailable(unavailable="not read")))
    assert marked.every_gene == "marks_not_read"
    assert marked.cover(*_IN_SYNA)
