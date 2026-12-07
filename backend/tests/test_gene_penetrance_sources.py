"""What the gene penetrance load reads of HPO and PanelApp (``gene_penetrance_sources``).

HPO: the diseases annotated with incomplete penetrance (HP:0003829) and every gene linked to
one, refused when the annotation file is not of the release read or reads otherwise than
expected. PanelApp: the green Incomplete genes of every entry, read page by page, refused when
the pages are not PanelApp's list or not all of it. The list: one order and one digest per
content. Synthetic diseases and genes throughout; HTTP through a stand-in transport.
"""

from __future__ import annotations

import asyncio
import hashlib
from datetime import date, datetime, timezone
from typing import Any

import httpx
import pytest

from backend.app.core.http_resilience import https_only_client
from backend.app.services import gene_penetrance_sources as sources
from backend.app.services.gene_penetrance_sources import (
    HpoAnnotation,
    HpoDisease,
    PanelappPanel,
    PanelappRead,
    PenetranceSourceRefused,
    content_sha256,
    merge_penetrance_genes,
    panelapp_incomplete_penetrance,
    parse_hpo_incomplete_penetrance,
)

RELEASE = date(2026, 9, 1)
_HPOA_HEAD = (
    '#description: "HPO annotations for rare diseases"\n'
    "#version: 2026-09-02\n"
    "#hpo-version: http://purl.obolibrary.org/obo/hp/releases/2026-09-01/hp.json\n"
    "database_id\tdisease_name\tqualifier\thpo_id\treference\tevidence\tonset\tfrequency\tsex\tmodifier\taspect\tbiocuration\n"
)
_HPOA_ROWS = (
    "OMIM:100001\tDisorder one\t\tHP:0003829\tOMIM:100001\tTAS\t\t\t\t\tI\tHPO:test\n"
    "OMIM:100002\tDisorder two\t\tHP:0003829\tOMIM:100002\tTAS\t\t\t\t\tI\tHPO:test\n"
    # Not incomplete penetrance: the qualifier says so.
    "OMIM:100003\tDisorder three\tNOT\tHP:0003829\tOMIM:100003\tTAS\t\t\t\t\tI\tHPO:test\n"
    # Another term.
    "OMIM:100004\tDisorder four\t\tHP:0000006\tOMIM:100004\tTAS\t\t\t\t\tI\tHPO:test\n"
)
_GENES_TO_DISEASE = (
    "ncbi_gene_id\tgene_symbol\tassociation_type\tdisease_id\tsource\n"
    "NCBIGene:1\tPena\tMENDELIAN\tOMIM:100001\tmim2gene\n"
    "NCBIGene:2\tPENB\tPOLYGENIC\tOMIM:100002\tmim2gene\n"
    "NCBIGene:1\tPENA\tMENDELIAN\tOMIM:100002\tmim2gene\n"
    "NCBIGene:3\tPENC\tMENDELIAN\tOMIM:100003\tmim2gene\n"
    "NCBIGene:4\tPEND\tMENDELIAN\tOMIM:100004\tmim2gene\n"
)


def _entry(symbol: str, *, panel: int = 1, version: str = "1.0", confidence: str = "3", penetrance: Any = "Incomplete", entity: str = "gene") -> dict[str, Any]:
    return {
        "entity_type": entity,
        "entity_name": symbol,
        "confidence_level": confidence,
        "penetrance": penetrance,
        "gene_data": {"hgnc_symbol": symbol, "hgnc_id": f"HGNC:{len(symbol)}{panel}"},
        "panel": {"id": panel, "name": f"Panel {panel}", "version": version},
    }


def test_hpo_names_every_gene_linked_to_a_disease_with_incomplete_penetrance() -> None:
    version, genes = parse_hpo_incomplete_penetrance(_HPOA_HEAD + _HPOA_ROWS, _GENES_TO_DISEASE, release=RELEASE)

    assert version == "2026-09-02"
    # A NOT annotation and another term name no gene; every association type is kept, and a
    # symbol is read in upper case.
    assert genes == {
        "PENA": [
            HpoDisease("OMIM:100001", "Disorder one", "MENDELIAN"),
            HpoDisease("OMIM:100002", "Disorder two", "MENDELIAN"),
        ],
        "PENB": [HpoDisease("OMIM:100002", "Disorder two", "POLYGENIC")],
    }


@pytest.mark.parametrize(
    ("phenotype", "links", "reason"),
    [
        (_HPOA_HEAD.replace("2026-09-01", "2026-06-01") + _HPOA_ROWS, _GENES_TO_DISEASE, "another ontology release"),
        (_HPOA_HEAD.replace("#hpo-version", "#hpo") + _HPOA_ROWS, _GENES_TO_DISEASE, "none named"),
        (_HPOA_HEAD.replace("#version: 2026-09-02\n", "") + _HPOA_ROWS, _GENES_TO_DISEASE, "states no version"),
        (_HPOA_HEAD.replace("qualifier", "negation") + _HPOA_ROWS, _GENES_TO_DISEASE, "no column qualifier"),
        (_HPOA_HEAD, _GENES_TO_DISEASE, "no disease with incomplete penetrance"),
        (_HPOA_HEAD + _HPOA_ROWS, _GENES_TO_DISEASE.splitlines()[0] + "\n", "links no gene"),
        (_HPOA_HEAD + _HPOA_ROWS, "", "holds no table"),
    ],
)
def test_hpo_files_read_otherwise_are_refused(phenotype: str, links: str, reason: str) -> None:
    with pytest.raises(PenetranceSourceRefused, match=reason):
        parse_hpo_incomplete_penetrance(phenotype, links, release=RELEASE)


def test_panelapp_names_the_genes_a_panel_rates_green_and_incomplete() -> None:
    genes = panelapp_incomplete_penetrance(
        [
            _entry("PENA", panel=1),
            _entry("PENA", panel=2, version="3.1"),
            _entry("PENA", panel=1),  # the same panel twice is one
            _entry("PENB", penetrance=" incomplete "),
            _entry("PENC", confidence="2"),  # amber
            _entry("PEND", penetrance="Complete"),
            _entry("PENE", penetrance=None),
            _entry("PENF", entity="str"),
        ]
    )

    assert genes == {
        "PENA": ("HGNC:41", [PanelappPanel(1, "Panel 1", "1.0"), PanelappPanel(2, "Panel 2", "3.1")]),
        "PENB": ("HGNC:41", [PanelappPanel(1, "Panel 1", "1.0")]),
    }


def _hpo(genes: dict[str, list[HpoDisease]]) -> HpoAnnotation:
    return HpoAnnotation(RELEASE, "2026-09-02", "a" * 64, "b" * 64, genes)


def _panelapp(genes: dict[str, tuple[str | None, list[PanelappPanel]]]) -> PanelappRead:
    return PanelappRead(read_at=datetime(2026, 9, 3, tzinfo=timezone.utc), entries=10, genes=genes)


def test_the_list_holds_both_sources_in_one_order_with_one_digest() -> None:
    one = HpoDisease("OMIM:100001", "Disorder one", "MENDELIAN")
    two = HpoDisease("OMIM:100002", "Disorder two", "MENDELIAN")
    hpo = _hpo({"PENB": [two, one], "PENA": [one]})
    panelapp = _panelapp({"PENC": ("HGNC:3", [PanelappPanel(2, "B", "1.0"), PanelappPanel(1, "A", "2.0")]), "PENA": ("HGNC:1", [PanelappPanel(1, "A", "2.0")])})

    genes = merge_penetrance_genes(hpo, panelapp)

    assert [gene.symbol for gene in genes] == ["PENA", "PENB", "PENC"]
    assert genes[0].hgnc_id == "HGNC:1" and genes[0].hpo_diseases == [one] and genes[0].panelapp_panels == [PanelappPanel(1, "A", "2.0")]
    assert genes[1].hgnc_id is None and genes[1].hpo_diseases == [one, two]
    assert [panel.id for panel in genes[2].panelapp_panels] == [1, 2]
    # The same content read in another order has the same digest; a panel's new version not.
    assert content_sha256(genes) == content_sha256(
        merge_penetrance_genes(_hpo({"PENA": [one], "PENB": [one, two]}), _panelapp(dict(reversed(panelapp.genes.items()))))
    )
    newer = _panelapp({**panelapp.genes, "PENA": ("HGNC:1", [PanelappPanel(1, "A", "2.1")])})
    assert content_sha256(merge_penetrance_genes(hpo, newer)) != content_sha256(genes)


def _client(handler) -> httpx.AsyncClient:
    return https_only_client(
        timeout=sources._HTTP_TIMEOUT,
        headers=sources._HTTP_HEADERS,
        error=sources.PenetranceSourceRefused,
        transport=httpx.MockTransport(handler),
    )


def _page(entries: list[dict[str, Any]], count: int, next_url: str | None) -> dict[str, Any]:
    return {"count": count, "next": next_url, "previous": None, "results": entries}


@pytest.fixture(autouse=True)
def no_pace(monkeypatch: pytest.MonkeyPatch) -> None:
    """The read's pace and waits, in a test: none."""
    monkeypatch.setattr(sources, "_PANELAPP_PAGE_INTERVAL", 0.0)


def _read_panelapp(pages: dict[str, Any]) -> tuple[PanelappRead, list[tuple[int, int]]]:
    """Read PanelApp from ``pages`` by URL: a page's JSON, or a list of answers served in turn."""
    seen: list[tuple[int, int]] = []

    async def progress(read: int, total: int) -> None:
        seen.append((read, total))

    def answer(request: httpx.Request) -> httpx.Response:
        served = pages[str(request.url)]
        return served.pop(0) if isinstance(served, list) else httpx.Response(200, json=served)

    async def run() -> PanelappRead:
        async with _client(answer) as client:
            return await sources.read_panelapp(client, progress)

    return asyncio.run(run()), seen


def test_panelapp_is_read_page_by_page_to_its_end() -> None:
    second = f"{sources.PANELAPP_GENES_URL}?page=2"
    read, progress = _read_panelapp(
        {
            sources.PANELAPP_GENES_URL: _page([_entry("PENA"), _entry("PENB", confidence="1")], 3, second),
            second: _page([_entry("PENC", panel=4)], 3, None),
        }
    )

    assert read.entries == 3
    assert sorted(read.genes) == ["PENA", "PENC"]
    assert progress == [(2, 3), (3, 3)]


def test_panelapp_asking_to_wait_is_waited_for_as_asked() -> None:
    busy = httpx.Response(429, headers={"Retry-After": "0"})
    read, _progress = _read_panelapp(
        {sources.PANELAPP_GENES_URL: [busy, httpx.Response(503, headers={"Retry-After": "0"}), httpx.Response(200, json=_page([_entry("PENA")], 1, None))]}
    )

    assert sorted(read.genes) == ["PENA"]
    assert sources._asked_wait(httpx.Response(429, headers={"Retry-After": "600"})) == sources._MAX_PANELAPP_WAIT
    assert sources._asked_wait(httpx.Response(503)) == sources._PANELAPP_UNSTATED_WAIT


def test_panelapp_that_keeps_asking_to_wait_is_not_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sources, "_PANELAPP_UNSTATED_WAIT", 0.0)
    answers = [httpx.Response(429) for _ in range(sources._MAX_PANELAPP_WAITS + 1)]

    with pytest.raises(httpx.HTTPStatusError):
        _read_panelapp({sources.PANELAPP_GENES_URL: answers})
    assert answers == []  # asked once, and again after each of its waits


@pytest.mark.parametrize(
    ("pages", "reason"),
    [
        # A panel changed while the pages were read: an entry is missing.
        ({sources.PANELAPP_GENES_URL: _page([_entry("PENA")], 2, None)}, "PanelApp counts 2 gene entries and 1 were read"),
        ({sources.PANELAPP_GENES_URL: _page([_entry("PENA")], 1, "https://elsewhere.example/genes/?page=2")}, "outside its list"),
        ({sources.PANELAPP_GENES_URL: {"detail": "busy"}}, "did not answer with a page"),
        ({sources.PANELAPP_GENES_URL: _page([_entry("PENA", penetrance="Complete")], 1, None)}, "no green gene"),
    ],
)
def test_panelapp_pages_read_otherwise_are_refused(pages: dict[str, dict[str, Any]], reason: str) -> None:
    with pytest.raises(PenetranceSourceRefused, match=reason):
        _read_panelapp(pages)


def test_a_page_named_over_plain_http_is_not_read() -> None:
    plain = sources.PANELAPP_GENES_URL.replace("https://", "http://") + "?page=2"

    async def run() -> None:
        async with _client(lambda request: httpx.Response(200, json=_page([], 1, None))) as client:
            await client.get(plain)

    with pytest.raises(PenetranceSourceRefused, match="non-HTTPS"):
        asyncio.run(run())


def test_hpo_release_files_are_read_with_their_digests() -> None:
    phenotype = (_HPOA_HEAD + _HPOA_ROWS).encode()
    links = _GENES_TO_DISEASE.encode()
    served = {
        sources.hpo_annotation_url(RELEASE, sources.HPO_PHENOTYPE_FILE): phenotype,
        sources.hpo_annotation_url(RELEASE, sources.HPO_GENES_TO_DISEASE_FILE): links,
    }

    async def run() -> HpoAnnotation:
        async with _client(lambda request: httpx.Response(200, content=served[str(request.url)])) as client:
            return await sources.read_hpo_annotation(client, RELEASE)

    hpo = asyncio.run(run())

    assert hpo.release == RELEASE and hpo.version == "2026-09-02"
    assert hpo.phenotype_sha256 == hashlib.sha256(phenotype).hexdigest()
    assert hpo.genes_to_disease_sha256 == hashlib.sha256(links).hexdigest()
    assert sorted(hpo.genes) == ["PENA", "PENB"]
    assert served and all("releases/download/v2026-09-01/" in url for url in served)
