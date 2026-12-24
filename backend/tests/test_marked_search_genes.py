"""Which variants the searches marked for an analysis cover (``marked_search_genes``): the one rule by
which a ClinVar pathogenic variant nobody reviewed is named or only counted at the sign-out
(REQ-TRACE-016); and which of them read a whole gene, by which the report says what was searched of a
requested panel (REQ-DIAG-018). Each filter that chooses genes, alone and together, and every case in
which it cannot be told. Synthetic values only."""

from __future__ import annotations

import asyncio
from typing import Any, get_args

import pytest

from backend.app.schemas.signed_record import Unavailable
from backend.app.schemas.signed_record_searches import (
    MarkedSearchParameterName,
    SnapshotMarkedSearch,
    SnapshotMarkedSearches,
)
from backend.app.services import marked_search_genes as rule
from backend.app.services.clickhouse_variant_records import Region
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


def _marked(
    version: int | None = None, *, kind: str = "small_variants", count: str = "exact", **filters: Any
) -> SnapshotMarkedSearch:
    """A mark of a search by ``filters`` (the list's query parameters), limited to the panel at
    ``version``: its filters, and what its gene names were read as, as marking the search holds them."""
    entries = search_filters({**({"panel_id": _PANEL} if version else {}), **filters})
    return SnapshotMarkedSearch.model_validate(
        {
            **_MARK,
            "kind": kind,
            "count": count,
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


# SYNA's place, one on chrX, and one of a gene the assembly's reference does not hold.
_AT_SYNA = [Region("1", 900, 1100)]
_ON_CHR_X = [Region("chrX", 900, 1100)]
_NOWHERE: list[Region] = []


def _reads_syna(mark: SnapshotMarkedSearch, loci: list[Region]) -> bool | None:
    """Whether the mark reads SYNA whole; None where it cannot be told."""
    session: Any = None
    searches = asyncio.run(rule.whole_gene_searches(session, SnapshotMarkedSearches(searches=[mark])))
    if searches.not_told:
        assert (searches.searches, searches.not_told) == ((), (mark.name,))
        return None
    return any(searched.reads_gene({"SYNA", "ENSG00000000001"}, loci) for _mark, searched in searches.searches)


@pytest.mark.usefixtures("queries")
@pytest.mark.parametrize("kind", ["small_variants", "structural_variants"])
@pytest.mark.parametrize(
    ("version", "filters", "loci", "reads"),
    [
        pytest.param(None, {}, _AT_SYNA, True, id="no filter: the whole genome"),
        pytest.param(1, {}, _AT_SYNA, True, id="a panel with the gene"),
        pytest.param(2, {}, _AT_SYNA, False, id="a version of the panel without it"),
        pytest.param(3, {}, _AT_SYNA, None, id="a version CoGA no longer holds"),
        pytest.param(None, {"gene": "SYNB, syna"}, _AT_SYNA, True, id="the gene by name, in any capitals"),
        pytest.param(None, {"gene": "NEWA"}, _AT_SYNA, True, id="the gene by its present name, the panel's by a former one"),
        pytest.param(4, {}, _AT_SYNA, True, id="a panel that holds the gene by its present name"),
        pytest.param(1, {"gene": "SYNB"}, _AT_SYNA, False, id="another gene by name, within the panel"),
        pytest.param(1, {"gene": "ENSG00000000001"}, _NOWHERE, True, id="a gene without a place, by its other name"),
        pytest.param(1, {"inheritance": "de_novo_dominant", "pass_only": True}, _AT_SYNA, True, id="some variants of the gene"),
        pytest.param(1, {"chromosome": "1"}, _AT_SYNA, False, id="one chromosome"),
        pytest.param(1, {"classification": ["Pathogenic - class 5"]}, _AT_SYNA, False, id="reviewed variants only"),
        pytest.param(1, {"review_tags": ["report"]}, _AT_SYNA, False, id="a review tag only"),
        pytest.param(1, {"exclude_review_tags": ["exclude"]}, _AT_SYNA, True, id="without a review tag"),
    ],
)
def test_whether_a_marked_search_reads_a_whole_gene(
    kind: str, version: int | None, filters: dict[str, Any], loci: list[Region], reads: bool | None
) -> None:
    assert _reads_syna(_marked(version, kind=kind, **filters), loci) is reads


@pytest.mark.usefixtures("queries")
@pytest.mark.parametrize(
    ("filters", "loci", "reads"),
    [
        pytest.param({"intervals": "1:1-5000"}, _AT_SYNA, False, id="an interval, whatever it holds"),
        pytest.param({"rsid": "rs1"}, _AT_SYNA, False, id="one variant"),
        pytest.param({"exclude_gene": "SYNA"}, _AT_SYNA, False, id="the gene left out"),
        pytest.param({"exclude_intervals": "1:1050-1060"}, _AT_SYNA, False, id="a part of the gene left out"),
        pytest.param({"exclude_intervals": "2:1050-1060"}, _AT_SYNA, True, id="an interval beside the gene left out"),
        pytest.param({"exclude_intervals": "2:1050-1060"}, _NOWHERE, False, id="an interval left out, of a gene without a place"),
    ],
)
def test_a_small_variant_search_limited_to_a_part_reads_no_whole_gene(
    filters: dict[str, Any], loci: list[Region], reads: bool
) -> None:
    assert _reads_syna(_marked(1, **filters), loci) is reads


@pytest.mark.usefixtures("queries")
@pytest.mark.parametrize(
    ("inheritance", "autosome", "chr_x", "nowhere"),
    [
        ("x_linked", False, True, False),
        ("X-linked recessive", False, True, False),
        ("recessive_homozygous", True, False, False),
        ("recessive", True, True, True),
        ("compound_het", True, True, True),
    ],
)
def test_an_inheritance_filter_reads_the_genes_of_its_chromosomes_alone(
    inheritance: str, autosome: bool, chr_x: bool, nowhere: bool
) -> None:
    mark = _marked(1, inheritance=inheritance)
    assert [_reads_syna(mark, loci) for loci in (_AT_SYNA, _ON_CHR_X, _NOWHERE)] == [autosome, chr_x, nowhere]


@pytest.mark.usefixtures("queries")
def test_the_inheritance_filter_of_an_sv_search_leaves_no_chromosome_out() -> None:
    assert _reads_syna(_marked(1, kind="structural_variants", inheritance="de_novo"), _NOWHERE)


@pytest.mark.usefixtures("queries")
@pytest.mark.parametrize(
    ("count", "ranked", "reads"),
    [("exact", True, True), ("more_than", False, True), ("more_than", True, False), ("at_least", False, False), ("at_least", True, False)],
)
def test_a_search_that_stopped_at_its_first_candidates_reads_no_whole_gene(count: str, ranked: bool, reads: bool) -> None:
    assert _reads_syna(_marked(1, count=count, prioritize=ranked), _AT_SYNA) is reads


def test_every_filter_that_reads_a_part_is_one_a_mark_can_hold() -> None:
    assert rule._READS_A_PART <= set(get_args(MarkedSearchParameterName))
