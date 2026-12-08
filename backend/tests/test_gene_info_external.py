"""Outbound gene-lookup request safety.

`urllib`'s `quote()` defaults to `safe='/'`, so a `/` or `../` in a gene symbol put into a
URL path would pass through unescaped and forge the request PATH on a fixed external host.
The bulk HGNC, GENCODE and ClinGen files supply the gene fields without a per-gene request.

NCBI is the one per-gene lookup, and it is structurally immune: the symbol goes in
a query parameter that the HTTP client encodes, never into the URL path. These tests
hold that line, so a future rewrite that interpolates a symbol into the path fails here.
"""
from __future__ import annotations

import pytest

import backend.app.services.gene_info_external as gene_info_external


class _FakeResponse:
    def __init__(self, payload: dict | None = None) -> None:
        self._payload = payload or {"esearchresult": {"idlist": []}}

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return self._payload


@pytest.fixture
def captured_requests(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict]]:
    calls: list[tuple[str, dict]] = []

    async def fake_request(method: str, url: str, **kwargs):
        calls.append((url, kwargs.get("params") or {}))
        return _FakeResponse()

    monkeypatch.setattr(gene_info_external, "resilient_request", fake_request)
    monkeypatch.setattr(gene_info_external._ncbi_pacer, "interval", 0.0)
    return calls


@pytest.mark.asyncio
async def test_ncbi_lookup_keeps_the_symbol_out_of_the_url_path(
    captured_requests: list[tuple[str, dict]],
) -> None:
    await gene_info_external.fetch_ncbi_gene("BRCA1/../admin", "Homo sapiens")

    url, params = captured_requests[-1]
    # The endpoint is fixed and the symbol travels as a parameter, so a '/' in it cannot
    # add a path segment however hostile the symbol is.
    assert url == "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
    assert "BRCA1/../admin" not in url
    assert params["term"] == "BRCA1/../admin[sym] AND Homo sapiens[orgn]"


@pytest.mark.asyncio
async def test_ncbi_lookup_keeps_the_species_out_of_the_url_path(
    captured_requests: list[tuple[str, dict]],
) -> None:
    await gene_info_external.fetch_ncbi_gene("TP53", "Homo sapiens/../x")

    url, params = captured_requests[-1]
    assert url.endswith("/esearch.fcgi")
    assert params["term"].endswith("Homo sapiens/../x[orgn]")


@pytest.mark.asyncio
async def test_ncbi_lookup_stops_when_no_gene_matches(
    captured_requests: list[tuple[str, dict]],
) -> None:
    # An empty id list must not lead to a second request built from a missing id.
    result = await gene_info_external.fetch_ncbi_gene("NOT_A_GENE", "Homo sapiens")

    assert result == {}
    assert len(captured_requests) == 1


@pytest.mark.asyncio
async def test_removed_per_gene_lookups_are_gone(
    captured_requests: list[tuple[str, dict]],
) -> None:
    """The HGNC/Ensembl/ClinGen per-gene lookups must not come back unnoticed.

    They were removed because they contributed almost nothing (see the sync measurements
    in the module comment); reintroducing one would also reintroduce the path-forging
    surface these tests were written for.
    """
    for name in (
        "fetch_hgnc_gene",
        "fetch_ensembl_gene",
        "fetch_ensembl_homologies",
        "fetch_clingen_gene",
        "parse_clingen_gene_page",
        "normalize_homologs",
    ):
        assert not hasattr(gene_info_external, name), f"{name} should have been removed"


@pytest.mark.asyncio
async def test_with_hgncs_ncbi_gene_id_the_lookup_is_one_request(
    captured_requests: list[tuple[str, dict]],
) -> None:
    # HGNC gives most genes' NCBI Gene ID: the summary is fetched by it, without the search.
    await gene_info_external.fetch_ncbi_gene("TP53", "Homo sapiens", ncbi_gene_id="7157")

    assert [url.rsplit("/", 1)[-1] for url, _params in captured_requests] == ["esummary.fcgi"]
    assert captured_requests[0][1]["id"] == "7157"


@pytest.mark.asyncio
async def test_an_ncbi_gene_id_that_is_not_a_number_is_searched_by_symbol(
    captured_requests: list[tuple[str, dict]],
) -> None:
    await gene_info_external.fetch_ncbi_gene("TP53", "Homo sapiens", ncbi_gene_id="7157/../x")

    assert [url.rsplit("/", 1)[-1] for url, _params in captured_requests] == ["esearch.fcgi"]


@pytest.mark.asyncio
async def test_ncbi_requests_are_spaced_under_its_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    # Three requests a second from one address without an API key; a refresh sent each
    # gene's two requests back to back, and a fifth of them came back 429.
    clock = {"now": 1000.0}
    slept: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(round(seconds, 3))
        clock["now"] += seconds

    monkeypatch.setattr(gene_info_external.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(gene_info_external.asyncio, "sleep", fake_sleep)
    pacer = gene_info_external._RequestPacer(gene_info_external.NCBI_REQUEST_INTERVAL_SECONDS)

    for _request in range(3):
        await pacer.wait()
    clock["now"] += 5.0  # a pause longer than the interval: the next one goes at once
    await pacer.wait()

    interval = gene_info_external.NCBI_REQUEST_INTERVAL_SECONDS
    assert interval >= 1 / 3
    assert slept == [interval, interval]


@pytest.mark.asyncio
async def test_every_ncbi_request_waits_its_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    turns: list[str] = []

    async def wait() -> None:
        turns.append("wait")

    async def fake_request(method: str, url: str, **kwargs):
        turns.append(url.rsplit("/", 1)[-1])
        if url.endswith("esearch.fcgi"):
            return _FakeResponse({"esearchresult": {"idlist": ["7157"]}})
        return _FakeResponse({"result": {"7157": {"summary": "x"}}})

    monkeypatch.setattr(gene_info_external._ncbi_pacer, "wait", wait)
    monkeypatch.setattr(gene_info_external, "resilient_request", fake_request)

    await gene_info_external.fetch_ncbi_gene("TP53", "Homo sapiens")

    assert turns == ["wait", "esearch.fcgi", "wait", "esummary.fcgi"]


# --- Summaries asked in batches (synthetic responses, no network) ---------------------------


def _bulk_context(profiles: dict[str, dict], *, dbnsfp: tuple[str, ...] = ()):
    from backend.app.services.gene_info_bulk_sources import GeneBulkSourceDataset, HumanGeneBulkContext

    datasets = {
        "hgnc": GeneBulkSourceDataset(
            name="HGNC",
            source_url="https://example.test/hgnc",
            status="success",
            records_by_symbol={symbol: {"profile": profile} for symbol, profile in profiles.items()},
        )
    }
    if dbnsfp:
        datasets["dbnsfp_gene"] = GeneBulkSourceDataset(
            name="dbNSFP gene",
            source_url="/tmp/dbnsfp",
            status="success",
            records_by_symbol={symbol: {"profile": profiles[symbol]} for symbol in dbnsfp},
        )
    return HumanGeneBulkContext(datasets=datasets)


@pytest.mark.asyncio
async def test_summaries_are_asked_in_batches_within_ncbis_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[dict] = []

    async def fake_request(method: str, url: str, **kwargs):
        params = kwargs["params"]
        asked.append(params)
        ids = params["id"].split(",")
        # NCBI does not return the ID "13".
        return _FakeResponse({"result": {"uids": ids, **{i: {"uid": i, "summary": f"s{i}"} for i in ids if i != "13"}}})

    monkeypatch.setattr(gene_info_external, "resilient_request", fake_request)
    monkeypatch.setattr(gene_info_external._ncbi_pacer, "interval", 0.0)
    ids = [str(n) for n in range(1, 451)]

    summaries = await gene_info_external.fetch_ncbi_summaries(ids)

    assert [len(params["id"].split(",")) for params in asked] == [200, 200, 50]
    assert all(params["db"] == "gene" and params["retmode"] == "json" for params in asked)
    assert gene_info_external.NCBI_SUMMARY_BATCH_SIZE <= 200
    assert set(summaries) == set(ids)
    assert summaries["7"] == {"uid": "7", "summary": "s7"}
    assert summaries["13"] == {}  # the same as a single lookup of a gene NCBI does not return


@pytest.mark.asyncio
async def test_a_prefetched_summary_is_the_summary_a_single_lookup_gives(
    captured_requests: list[tuple[str, dict]], monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = {"uid": "7157", "summary": "x", "otheraliases": "P53"}

    async def fake_request(method: str, url: str, **kwargs):
        return _FakeResponse({"result": {"uids": ["7157"], "7157": payload}})

    monkeypatch.setattr(gene_info_external, "resilient_request", fake_request)
    single = await gene_info_external.fetch_ncbi_gene("TP53", "Homo sapiens", ncbi_gene_id="7157")
    captured_requests.clear()

    monkeypatch.setattr(gene_info_external, "resilient_request", lambda *a, **k: pytest.fail("a request"))
    batched = await gene_info_external.fetch_ncbi_gene(
        "TP53", "Homo sapiens", ncbi_gene_id="7157", summaries={"7157": payload}
    )

    assert batched == single == payload


@pytest.mark.asyncio
async def test_a_gene_ncbi_does_not_return_is_missing_as_before(monkeypatch: pytest.MonkeyPatch) -> None:
    bulk = _bulk_context({"GONE1": {"ncbi_gene_id": "999"}})

    async def fail(*_args, **_kwargs):
        raise AssertionError("no request: the batch answered")

    monkeypatch.setattr(gene_info_external, "resilient_request", fail)
    bundle = await gene_info_external.fetch_external_gene_bundle(
        symbol="GONE1",
        species_document={"name": "Homo sapiens"},
        bulk_context=bulk,
        ncbi_summaries={"999": {}},
    )

    assert bundle["source_status"]["ncbi"]["status"] == "missing"
    assert bundle["source_status"]["ncbi"]["message"] == "No NCBI Gene record returned"
    assert bundle["ncbi_gene_id"] == "999"


@pytest.mark.asyncio
async def test_the_bundle_is_the_same_from_a_batch_as_from_a_single_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = {"uid": "7157", "summary": "S", "otheraliases": "P53, LFS1", "maplocation": "17p13.1"}
    bulk = _bulk_context({"TP53": {"ncbi_gene_id": "7157", "display_name": "tumor protein p53"}})

    async def fake_request(method: str, url: str, **kwargs):
        return _FakeResponse({"result": {"uids": ["7157"], "7157": payload}})

    monkeypatch.setattr(gene_info_external, "resilient_request", fake_request)
    monkeypatch.setattr(gene_info_external._ncbi_pacer, "interval", 0.0)
    species = {"name": "Homo sapiens"}
    single = await gene_info_external.fetch_external_gene_bundle(
        symbol="TP53", species_document=species, bulk_context=bulk
    )
    summaries = await gene_info_external.prefetch_ncbi_summaries(["TP53"], species, bulk)
    batched = await gene_info_external.fetch_external_gene_bundle(
        symbol="TP53", species_document=species, bulk_context=bulk, ncbi_summaries=summaries
    )

    for bundle in (single, batched):
        bundle["source_status"]["ncbi"].pop("fetched_at")
        for status in bundle["source_status"].values():
            status.pop("fetched_at", None)
    assert batched == single
    assert batched["location"] == "17p13.1"


@pytest.mark.asyncio
async def test_only_genes_that_ask_ncbi_by_id_are_prefetched(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    async def fake_request(method: str, url: str, **kwargs):
        asked.append(kwargs["params"]["id"])
        return _FakeResponse({"result": {}})

    monkeypatch.setattr(gene_info_external, "resilient_request", fake_request)
    monkeypatch.setattr(gene_info_external._ncbi_pacer, "interval", 0.0)
    bulk = _bulk_context(
        {
            "A": {"ncbi_gene_id": "10"},
            "B": {"ncbi_gene_id": "20"},  # dbNSFP describes it: no NCBI request
            "C": {"ncbi_gene_id": "not-a-number"},  # searched by symbol, one by one
            "D": {},
            "E": {"ncbi_gene_id": "10"},  # the same ID once
        },
        dbnsfp=("B",),
    )

    summaries = await gene_info_external.prefetch_ncbi_summaries(
        ["A", "B", "C", "D", "E", "UNKNOWN"], {"name": "Homo sapiens"}, bulk
    )

    assert asked == ["10"]
    assert summaries == {"10": {}}


@pytest.mark.asyncio
async def test_a_failed_batch_leaves_each_gene_to_ask_for_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    async def failing(method: str, url: str, **kwargs):
        raise RuntimeError("down")

    monkeypatch.setattr(gene_info_external, "resilient_request", failing)
    monkeypatch.setattr(gene_info_external._ncbi_pacer, "interval", 0.0)
    bulk = _bulk_context({"A": {"ncbi_gene_id": "10"}})

    assert await gene_info_external.prefetch_ncbi_summaries(["A"], {"name": "Homo sapiens"}, bulk) == {}
    bundle = await gene_info_external.fetch_external_gene_bundle(
        symbol="A", species_document={"name": "Homo sapiens"}, bulk_context=bulk, ncbi_summaries={}
    )
    assert bundle["source_status"]["ncbi"]["status"] == "error"
