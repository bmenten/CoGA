"""The genes known for incomplete penetrance, as HPO and PanelApp name them (the owner's decision
of 2026-12-01).

- HPO: the diseases HPO annotates with Incomplete penetrance (HP:0003829, ``phenotype.hpoa``),
  and every gene ``genes_to_disease.txt`` links to one of them, whatever its association type
  (Mendelian, polygenic or unknown: a susceptibility gene such as BRCA2 is linked as polygenic).
  Both files are the assets of HPO's newest release on GitHub, which never change once
  published, and the annotation file must name that release.
- PanelApp (Genomics England): every gene a panel rates green (confidence 3) with penetrance
  Incomplete, read page by page from PanelApp's list of all gene entries.

Neither source is complete: a gene on neither is not known to be fully penetrant. Nothing here
writes anything; ``gene_penetrance_jobs`` stores the list a load reads.
"""

from __future__ import annotations

import asyncio
import csv
import hashlib
import json
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any

import httpx

from .bounded_download import download_bounded_bytes
from .panelapp_service import PANELAPP_API_ROOT

HPO_INCOMPLETE_PENETRANCE = "HP:0003829"
HPO_ANNOTATION_URL_TEMPLATE = (
    "https://github.com/obophenotype/human-phenotype-ontology/releases/download/v{release}/{file}"
)
HPO_PHENOTYPE_FILE = "phenotype.hpoa"
HPO_GENES_TO_DISEASE_FILE = "genes_to_disease.txt"
PANELAPP_GENES_URL = f"{PANELAPP_API_ROOT}/genes/"
# The annotation file is about 36 MB, the gene file under 2 MB.
_MAX_HPO_FILE_BYTES = 256 * 1024 * 1024
# PanelApp serves its gene entries 100 to a page: about 330 pages. A read that goes on past this
# many is not reading PanelApp's list.
_MAX_PANELAPP_PAGES = 2_000
# PanelApp answers about 100 requests a minute and tells a client over that to wait (429, with
# Retry-After: 60). The read asks for a page at most once per _PANELAPP_PAGE_INTERVAL seconds,
# about 60 a minute, so a read takes about ten minutes; told to wait (429, or 503 while PanelApp is
# busy), it waits as long as it is asked, at most _MAX_PANELAPP_WAIT seconds, and asks again, at
# most _MAX_PANELAPP_WAITS times for one page.
_PANELAPP_PAGE_INTERVAL = 1.0
_PANELAPP_WAIT_STATUSES = frozenset({429, 503})
_MAX_PANELAPP_WAITS = 5
_MAX_PANELAPP_WAIT = 120.0
_PANELAPP_UNSTATED_WAIT = 10.0
_PANELAPP_GREEN = "3"
_HTTP_HEADERS = {"User-Agent": "CoGA-gene-penetrance-loader/1.0"}
_PANELAPP_HEADERS = {"Accept": "application/json"}
_HTTP_TIMEOUT = httpx.Timeout(30.0, read=120.0)


class PenetranceSourceRefused(ValueError):
    """What a source served is not what CoGA reads: the load stores nothing (refused)."""


@dataclass(frozen=True, slots=True)
class HpoDisease:
    """A disease HPO annotates with incomplete penetrance, as ``genes_to_disease`` links it to a
    gene (its association type: MENDELIAN, POLYGENIC or UNKNOWN)."""

    id: str
    name: str
    association: str


@dataclass(frozen=True, slots=True)
class PanelappPanel:
    """A PanelApp panel that rates a gene green and Incomplete, at the version read."""

    id: int
    name: str
    version: str


@dataclass(slots=True)
class PenetranceGene:
    """A gene of the list, by its HGNC symbol in upper case, with what each source said."""

    symbol: str
    hgnc_id: str | None = None
    hpo_diseases: list[HpoDisease] = field(default_factory=list)
    panelapp_panels: list[PanelappPanel] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class HpoAnnotation:
    """What a load read of HPO's release: the annotation file's own version, both files'
    SHA-256, and the diseases with incomplete penetrance of each gene."""

    release: date
    version: str
    phenotype_sha256: str
    genes_to_disease_sha256: str
    genes: dict[str, list[HpoDisease]]


@dataclass(frozen=True, slots=True)
class PanelappRead:
    """What a load read of PanelApp: when, how many gene entries, and each green Incomplete
    gene with its HGNC ID and panels."""

    read_at: datetime
    entries: int
    genes: dict[str, tuple[str | None, list[PanelappPanel]]]


def _symbol(value: Any) -> str:
    return str(value or "").strip().upper()


def _header_value(lines: list[str], key: str) -> str | None:
    prefix = f"#{key}:"
    for line in lines:
        if line.startswith(prefix):
            return line[len(prefix) :].strip()
    return None


def _table(text_value: str, *, columns: set[str], what: str) -> tuple[list[str], csv.DictReader[str]]:
    """The ``#`` lines before the header, and the rows by the header's column names. Refused
    when the header lacks one of ``columns``."""
    lines = text_value.splitlines()
    comments: list[str] = []
    for index, line in enumerate(lines):
        if line.startswith("#"):
            comments.append(line)
            continue
        reader = csv.DictReader(lines[index:], delimiter="\t")
        missing = columns - set(reader.fieldnames or [])
        if missing:
            raise PenetranceSourceRefused(f"{what} has no column {', '.join(sorted(missing))}.")
        return comments, reader
    raise PenetranceSourceRefused(f"{what} holds no table.")


def parse_hpo_incomplete_penetrance(
    phenotype_hpoa: str, genes_to_disease: str, *, release: date
) -> tuple[str, dict[str, list[HpoDisease]]]:
    """The annotation file's version, and each gene's diseases with incomplete penetrance.

    Refused when the annotation file does not name ``release`` as the ontology it annotates
    (``#hpo-version``) or states no version, when a file lacks a column read, or when no disease
    is annotated with incomplete penetrance or none is linked to a gene."""
    comments, rows = _table(
        phenotype_hpoa,
        columns={"database_id", "disease_name", "qualifier", "hpo_id"},
        what=HPO_PHENOTYPE_FILE,
    )
    version = _header_value(comments, "version")
    if not version:
        raise PenetranceSourceRefused(f"{HPO_PHENOTYPE_FILE} states no version.")
    ontology = _header_value(comments, "hpo-version") or ""
    if f"/releases/{release.isoformat()}/" not in ontology:
        raise PenetranceSourceRefused(
            f"{HPO_PHENOTYPE_FILE} of HPO release {release.isoformat()} annotates another "
            f"ontology release ({ontology or 'none named'})."
        )
    diseases = {
        row["database_id"].strip(): (row["disease_name"] or "").strip()
        for row in rows
        if (row["hpo_id"] or "").strip() == HPO_INCOMPLETE_PENETRANCE
        and (row["qualifier"] or "").strip().upper() != "NOT"
    }
    if not diseases:
        raise PenetranceSourceRefused(
            f"{HPO_PHENOTYPE_FILE} annotates no disease with incomplete penetrance ({HPO_INCOMPLETE_PENETRANCE})."
        )
    _comments, links = _table(
        genes_to_disease,
        columns={"gene_symbol", "association_type", "disease_id"},
        what=HPO_GENES_TO_DISEASE_FILE,
    )
    genes: dict[str, list[HpoDisease]] = {}
    for row in links:
        disease_id = (row["disease_id"] or "").strip()
        symbol = _symbol(row["gene_symbol"])
        if disease_id not in diseases or not symbol:
            continue
        disease = HpoDisease(
            id=disease_id,
            name=diseases[disease_id],
            association=(row["association_type"] or "").strip().upper(),
        )
        listed = genes.setdefault(symbol, [])
        if disease not in listed:
            listed.append(disease)
    if not genes:
        raise PenetranceSourceRefused(
            f"{HPO_GENES_TO_DISEASE_FILE} links no gene to a disease with incomplete penetrance."
        )
    return version, genes


def _object(value: Any) -> dict[str, Any]:
    """A JSON object of PanelApp's answer, or an empty one where it gives none."""
    return value if isinstance(value, dict) else {}


def panelapp_incomplete_penetrance(
    entries: Iterable[dict[str, Any]],
) -> dict[str, tuple[str | None, list[PanelappPanel]]]:
    """Each gene a panel rates green with penetrance Incomplete: its HGNC ID and the panels."""
    genes: dict[str, tuple[str | None, list[PanelappPanel]]] = {}
    for entry in entries:
        if entry.get("entity_type") != "gene":
            continue
        if str(entry.get("confidence_level") or "").strip() != _PANELAPP_GREEN:
            continue
        if str(entry.get("penetrance") or "").strip().casefold() != "incomplete":
            continue
        gene_data = _object(entry.get("gene_data"))
        symbol = _symbol(gene_data.get("hgnc_symbol") or gene_data.get("gene_symbol") or entry.get("entity_name"))
        panel = _object(entry.get("panel"))
        if not symbol or panel.get("id") is None:
            continue
        _hgnc_id, panels = genes.setdefault(symbol, (str(gene_data.get("hgnc_id") or "").strip() or None, []))
        found = PanelappPanel(
            id=int(panel["id"]), name=str(panel.get("name") or ""), version=str(panel.get("version") or "")
        )
        if found not in panels:
            panels.append(found)
    return genes


def merge_penetrance_genes(hpo: HpoAnnotation, panelapp: PanelappRead) -> list[PenetranceGene]:
    """The list: every gene either source names, by symbol, with what each said, in a fixed
    order (genes by symbol, diseases by ID, panels by ID), so one content has one digest."""
    merged: dict[str, PenetranceGene] = {}
    for symbol, diseases in hpo.genes.items():
        merged[symbol] = PenetranceGene(symbol=symbol, hpo_diseases=sorted(diseases, key=lambda d: d.id))
    for symbol, (hgnc_id, panels) in panelapp.genes.items():
        gene = merged.setdefault(symbol, PenetranceGene(symbol=symbol))
        gene.hgnc_id = hgnc_id
        gene.panelapp_panels = sorted(panels, key=lambda p: p.id)
    return [merged[symbol] for symbol in sorted(merged)]


def gene_record(gene: PenetranceGene) -> dict[str, Any]:
    """A gene as the list stores it (``gene_penetrance_genes``) and its digest reads it."""
    return {
        "gene_symbol": gene.symbol,
        "hgnc_id": gene.hgnc_id,
        "hpo_diseases": [
            {"id": d.id, "name": d.name, "association": d.association} for d in gene.hpo_diseases
        ],
        "panelapp_panels": [{"id": p.id, "name": p.name, "version": p.version} for p in gene.panelapp_panels],
    }


def content_sha256(genes: Iterable[PenetranceGene]) -> str:
    """The SHA-256 of the list's genes as stored: two loads that read the same genes, diseases
    and panel versions store one list."""
    encoded = json.dumps([gene_record(gene) for gene in genes], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


async def _https_only(request: httpx.Request) -> None:
    if request.url.scheme != "https":
        raise PenetranceSourceRefused(f"Refused to read over a non-HTTPS URL: {request.url}")


def penetrance_http_client() -> httpx.AsyncClient:
    """The client a load reads HPO and PanelApp with: HTTPS only, each redirect included."""
    return httpx.AsyncClient(
        timeout=_HTTP_TIMEOUT,
        follow_redirects=True,
        headers=_HTTP_HEADERS,
        event_hooks={"request": [_https_only]},
    )


def hpo_annotation_url(release: date, file: str) -> str:
    return HPO_ANNOTATION_URL_TEMPLATE.format(release=release.isoformat(), file=file)


async def _hpo_file(client: httpx.AsyncClient, release: date, file: str) -> bytes:
    return await download_bounded_bytes(
        client, hpo_annotation_url(release, file), max_bytes=_MAX_HPO_FILE_BYTES, source=f"HPO {file}"
    )


async def read_hpo_annotation(client: httpx.AsyncClient, release: date) -> HpoAnnotation:
    """Both files of HPO's ``release``, read and parsed (``parse_hpo_incomplete_penetrance``)."""
    phenotype = await _hpo_file(client, release, HPO_PHENOTYPE_FILE)
    links = await _hpo_file(client, release, HPO_GENES_TO_DISEASE_FILE)
    version, genes = await asyncio.to_thread(
        parse_hpo_incomplete_penetrance, phenotype.decode("utf-8"), links.decode("utf-8"), release=release
    )
    return HpoAnnotation(
        release=release,
        version=version,
        phenotype_sha256=hashlib.sha256(phenotype).hexdigest(),
        genes_to_disease_sha256=hashlib.sha256(links).hexdigest(),
        genes=genes,
    )


def _next_page(payload: dict[str, Any]) -> str | None:
    """The next page PanelApp names, only on its own list of gene entries."""
    next_url = payload.get("next")
    if next_url is None:
        return None
    if not isinstance(next_url, str) or not next_url.startswith(f"{PANELAPP_GENES_URL}?"):
        raise PenetranceSourceRefused("PanelApp named a next page outside its list of gene entries.")
    return next_url


def _asked_wait(response: httpx.Response) -> float:
    """How long PanelApp asks to wait (its Retry-After seconds), within _MAX_PANELAPP_WAIT."""
    try:
        asked = float(response.headers.get("Retry-After", ""))
    except ValueError:
        asked = _PANELAPP_UNSTATED_WAIT
    return min(max(asked, 0.0), _MAX_PANELAPP_WAIT)


async def _panelapp_page(client: httpx.AsyncClient, url: str) -> httpx.Response:
    """A page of PanelApp's gene entries, waited for as PanelApp asks. ``httpx.HTTPError`` when
    it cannot be read, PanelApp still asks to wait after _MAX_PANELAPP_WAITS waits included."""
    waits = 0
    while True:
        response = await client.get(url, headers=_PANELAPP_HEADERS)
        if response.status_code not in _PANELAPP_WAIT_STATUSES or waits == _MAX_PANELAPP_WAITS:
            response.raise_for_status()
            return response
        waits += 1
        await asyncio.sleep(_asked_wait(response))


async def read_panelapp(
    client: httpx.AsyncClient, progress: Callable[[int, int], Awaitable[None]]
) -> PanelappRead:
    """Every gene entry PanelApp lists, page by page at PanelApp's pace (``_panelapp_page``);
    ``progress(entries read, entries PanelApp counts)`` is awaited after each page.

    ``httpx.HTTPError`` when a page cannot be read; refused when a page is not PanelApp's list
    or the entries read are not as many as PanelApp counts (a panel changed during the read)."""
    entries: list[dict[str, Any]] = []
    url = PANELAPP_GENES_URL
    for page in range(_MAX_PANELAPP_PAGES):
        if page:
            await asyncio.sleep(_PANELAPP_PAGE_INTERVAL)
        payload = (await _panelapp_page(client, url)).json()
        results = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(results, list) or not isinstance(payload.get("count"), int):
            raise PenetranceSourceRefused("PanelApp did not answer with a page of its gene entries.")
        count = payload["count"]
        entries.extend(entry for entry in results if isinstance(entry, dict))
        await progress(len(entries), count)
        next_url = _next_page(payload)
        if next_url is None:
            break
        url = next_url
    else:
        raise PenetranceSourceRefused(f"PanelApp named more than {_MAX_PANELAPP_PAGES} pages of gene entries.")
    if len(entries) != count:
        raise PenetranceSourceRefused(
            f"PanelApp counts {count} gene entries and {len(entries)} were read: a panel changed during the read."
        )
    genes = panelapp_incomplete_penetrance(entries)
    if not genes:
        raise PenetranceSourceRefused("PanelApp rates no green gene with incomplete penetrance.")
    return PanelappRead(read_at=datetime.now(timezone.utc), entries=len(entries), genes=genes)
