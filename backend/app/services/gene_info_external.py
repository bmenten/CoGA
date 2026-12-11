from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping

import httpx

from ..core.coga_logging import describe_error
from ..core.http_resilience import resilient_request
from .gene_info_bulk_sources import (
    HumanGeneBulkContext,
    build_bulk_gene_bundle,
    merge_gene_extra,
    source_error_message,
)

logger = logging.getLogger(__name__)


def as_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item) for item in value if item not in (None, "")]
    if isinstance(value, tuple):
        return [str(item) for item in value if item not in (None, "")]
    if value == "":
        return []
    return [str(value)]


def first_non_empty(*values: Any) -> str | None:
    for value in values:
        if value is None:
            continue
        text_value = str(value).strip()
        if text_value:
            return text_value
    return None


def source_status(
    *,
    status: str,
    source_url: str | None = None,
    payload: Dict[str, Any] | None = None,
    message: str | None = None,
) -> Dict[str, Any]:
    return {
        "status": status,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "source_url": source_url,
        "message": message,
        "payload": payload or {},
    }


_NCBI_EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
# NCBI's E-utilities take three requests a second from one address without an API key, and
# answer more with 429 (Too Many Requests). A whole-cohort gene refresh asks about thousands
# of genes one after another; with each gene's esearch and esummary back to back, a fifth of
# its requests came back 429. The requests go out one per interval, a margin under the limit.
NCBI_REQUEST_INTERVAL_SECONDS = 0.4


class _RequestPacer:
    """Spaces the requests to one service across the process: each waits until the
    interval since the one before it has passed."""

    def __init__(self, interval: float) -> None:
        self.interval = interval
        self._next_at = 0.0
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock: asyncio.Lock | None = None

    def _lock_for_running_loop(self) -> asyncio.Lock:
        # A lock belongs to the event loop it waits in: the app runs one, a test run several.
        loop = asyncio.get_running_loop()
        if self._lock is None or self._loop is not loop:
            self._loop, self._lock = loop, asyncio.Lock()
        return self._lock

    async def wait(self) -> None:
        async with self._lock_for_running_loop():
            delay = self._next_at - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            self._next_at = time.monotonic() + self.interval


_ncbi_pacer = _RequestPacer(NCBI_REQUEST_INTERVAL_SECONDS)


async def _ncbi_get(endpoint: str, params: Dict[str, Any]) -> httpx.Response:
    await _ncbi_pacer.wait()
    return await resilient_request("GET", f"{_NCBI_EUTILS}/{endpoint}", params=params)


# NCBI documents an esummary request for up to 200 IDs by GET (more go by POST).
NCBI_SUMMARY_BATCH_SIZE = 200


async def fetch_ncbi_summaries(gene_ids: List[str]) -> Dict[str, Dict[str, Any]]:
    """NCBI Gene's summaries of the genes ``gene_ids`` (NCBI Gene IDs), one esummary request
    per NCBI_SUMMARY_BATCH_SIZE of them. Each ID is a key of the result: its summary as NCBI
    returns it, ``{}`` for an ID NCBI does not return, as a lookup of the one gene gives."""
    summaries: Dict[str, Dict[str, Any]] = {}
    for start in range(0, len(gene_ids), NCBI_SUMMARY_BATCH_SIZE):
        batch = gene_ids[start : start + NCBI_SUMMARY_BATCH_SIZE]
        response = await _ncbi_get("esummary.fcgi", {"db": "gene", "id": ",".join(batch), "retmode": "json"})
        response.raise_for_status()
        result = response.json().get("result", {})
        for gene_id in batch:
            summaries[gene_id] = result.get(gene_id, {})
    return summaries


async def fetch_ncbi_gene(
    symbol: str,
    species_name: str,
    *,
    ncbi_gene_id: str | None = None,
    summaries: Mapping[str, Dict[str, Any]] | None = None,
) -> Dict[str, Any]:
    """NCBI Gene's summary of a gene: by its NCBI Gene ID when HGNC gives one (one request,
    none when ``summaries`` already holds it), else found by symbol and species first (two)."""
    gene_id = str(ncbi_gene_id or "").strip()
    if not gene_id.isdigit():
        search_response = await _ncbi_get(
            "esearch.fcgi",
            {
                "db": "gene",
                "term": f"{symbol}[sym] AND {species_name}[orgn]",
                "retmode": "json",
            },
        )
        search_response.raise_for_status()
        ids = search_response.json().get("esearchresult", {}).get("idlist", [])
        if not ids:
            return {}
        gene_id = str(ids[0])
    if summaries is not None and gene_id in summaries:
        return summaries[gene_id]
    summary_response = await _ncbi_get("esummary.fcgi", {"db": "gene", "id": gene_id, "retmode": "json"})
    summary_response.raise_for_status()
    summary_data = summary_response.json().get("result", {})
    return summary_data.get(gene_id, {})


def _ncbi_gene_id_asked_for(
    symbol: str, species_document: Dict[str, Any], bulk_context: HumanGeneBulkContext | None
) -> str | None:
    """The NCBI Gene ID a refresh of ``symbol`` asks NCBI's summary by: the one HGNC gives,
    for a gene the bulk dbNSFP set does not already describe (it makes no NCBI request)."""
    bulk_bundle = build_bulk_gene_bundle(symbol=symbol.strip(), bulk_context=bulk_context)
    is_human = str(species_document.get("name", "")).lower() == "homo sapiens"
    if is_human and bulk_bundle.get("primary_source") == "dbnsfp_gene":
        return None
    gene_id = str((bulk_bundle.get("profile") or {}).get("ncbi_gene_id") or "").strip()
    return gene_id if gene_id.isdigit() else None


async def prefetch_ncbi_summaries(
    symbols: List[str], species_document: Dict[str, Any], bulk_context: HumanGeneBulkContext | None
) -> Dict[str, Dict[str, Any]]:
    """The NCBI summaries ``fetch_external_gene_bundle`` asks for ``symbols``, fetched in
    batches (pass the result as its ``ncbi_summaries``). Empty when a batch fails: each gene
    then asks, and records a failure, as it would alone."""
    gene_ids = sorted(
        {
            gene_id
            for symbol in symbols
            if (gene_id := _ncbi_gene_id_asked_for(symbol, species_document, bulk_context))
        }
    )
    try:
        return await fetch_ncbi_summaries(gene_ids)
    except Exception as exc:  # noqa: BLE001 - each gene's own request then reports its failure
        logger.warning("NCBI summary prefetch failed (%s)", describe_error(exc))
        return {}


async def fetch_external_gene_bundle(
    *,
    symbol: str,
    species_document: Dict[str, Any],
    bulk_context: HumanGeneBulkContext | None = None,
    ncbi_summaries: Mapping[str, Dict[str, Any]] | None = None,
) -> Dict[str, Any]:
    cleaned_symbol = symbol.strip()
    is_human = str(species_document.get("name", "")).lower() == "homo sapiens"
    bulk_bundle = build_bulk_gene_bundle(symbol=cleaned_symbol, bulk_context=bulk_context)
    if is_human and bulk_bundle.get("primary_source") == "dbnsfp_gene":
        local_profile = bulk_bundle.get("profile") or {}
        local_extra = bulk_bundle.get("extra") or {}
        return {
            "display_name": first_non_empty(
                local_profile.get("display_name"),
                local_extra.get("hgnc_name"),
            ),
            "summary": first_non_empty(
                local_profile.get("summary"),
                local_extra.get("ensembl_description"),
                (local_extra.get("clingen_gene_facts") or {}).get("function"),
            ),
            # HGNC is the register for what a gene is called and what it used to be
            # called, so its symbol lists take precedence over anything a derived
            # source carries in its own profile.
            "aliases": sorted(
                {
                    alias
                    for alias in (
                        as_list(bulk_bundle.get("aliases")) + as_list(local_profile.get("aliases"))
                    )
                    if alias and alias != cleaned_symbol
                }
            ),
            "previous_symbols": sorted(
                set(
                    as_list(bulk_bundle.get("previous_symbols"))
                    + as_list(local_profile.get("previous_symbols"))
                )
            ),
            "ensembl_gene_id": first_non_empty(local_profile.get("ensembl_gene_id")),
            "ncbi_gene_id": first_non_empty(local_profile.get("ncbi_gene_id")),
            "hgnc_id": first_non_empty(local_profile.get("hgnc_id")),
            "omim_gene_id": first_non_empty(bulk_bundle.get("omim_gene_id")),
            "gene_type": first_non_empty(local_profile.get("gene_type")),
            "location": first_non_empty(local_profile.get("location")),
            "homologs": bulk_bundle.get("homologs") or [],
            "source_status": bulk_bundle.get("source_status") or {},
            "extra": local_extra,
        }

    source_status_map: Dict[str, Dict[str, Any]] = {}

    # NCBI is the only per-gene request. No HGNC, Ensembl, Ensembl-homology or ClinGen-page
    # lookup is made: measured over 4,052 genes they return fields the bulk HGNC complete
    # set already holds, a canonical transcript GENCODE tags per transcript, no orthologue
    # at all (0 of 1,380), and ClinGen fields that are null for ~99% of them. NCBI is the
    # only source of a gene summary for genes outside dbNSFP.
    ncbi_payload: Dict[str, Any] = {}
    try:
        ncbi_payload = await fetch_ncbi_gene(
            cleaned_symbol,
            str(species_document.get("name")),
            ncbi_gene_id=(bulk_bundle.get("profile") or {}).get("ncbi_gene_id"),
            summaries=ncbi_summaries,
        )
        source_status_map["ncbi"] = source_status(
            status="success" if ncbi_payload else "missing",
            source_url="https://www.ncbi.nlm.nih.gov/home/develop/api/",
            payload=ncbi_payload,
            message=None if ncbi_payload else "No NCBI Gene record returned",
        )
    except Exception as error:  # noqa: BLE001 - recorded as the source's error status  # pragma: no cover
        # By its kind, unless CoGA's own: an HTTP error's text quotes the address it read.
        source_status_map["ncbi"] = source_status(
            status="error",
            source_url="https://www.ncbi.nlm.nih.gov/home/develop/api/",
            message=source_error_message("NCBI Gene", error),
        )

    # The HGNC fields come off the bulk complete set: the same authority, downloaded once
    # for the whole job.
    bulk_profile = bulk_bundle.get("profile") or {}
    bulk_extra = bulk_bundle.get("extra") or {}
    hgnc_identifiers = bulk_extra.get("hgnc_identifiers") or {}
    hgnc_gene_facts = bulk_extra.get("hgnc_gene_facts") or {}
    aliases = sorted(
        {
            alias
            for alias in (
                as_list(ncbi_payload.get("otheraliases")) + as_list(bulk_bundle.get("aliases"))
            )
            if alias and alias != cleaned_symbol
        }
    )
    previous_symbols = sorted(set(as_list(bulk_bundle.get("previous_symbols"))))
    omim_ids = as_list(hgnc_identifiers.get("omim_ids"))
    extra = {
        "hgnc_name": bulk_profile.get("display_name"),
        "hgnc_gene_group": as_list(hgnc_gene_facts.get("gene_group")),
        "refseq_accessions": as_list(hgnc_identifiers.get("refseq_accession")),
        "ncbi_other_designations": as_list(ncbi_payload.get("otherdesignations")),
    }
    source_status_map.update(bulk_bundle.get("source_status") or {})
    # The bulk bundle carries the ClinGen curation counts, gene facts and GenCC
    # classifications, so those keys come from the bulk files, not a per-gene scrape.
    extra = merge_gene_extra(extra, bulk_bundle.get("extra") or {})

    return {
        "display_name": first_non_empty(
            bulk_profile.get("display_name"),
            ncbi_payload.get("description"),
        ),
        "summary": first_non_empty(
            ncbi_payload.get("summary"),
            (bulk_extra.get("clingen_gene_facts") or {}).get("function"),
        ),
        "aliases": aliases,
        "previous_symbols": previous_symbols,
        "ensembl_gene_id": first_non_empty(bulk_profile.get("ensembl_gene_id")),
        "ncbi_gene_id": first_non_empty(
            ncbi_payload.get("uid"),
            bulk_profile.get("ncbi_gene_id"),
        ),
        "hgnc_id": first_non_empty(bulk_profile.get("hgnc_id")),
        "omim_gene_id": first_non_empty(
            omim_ids[0] if omim_ids else None,
            bulk_bundle.get("omim_gene_id"),
        ),
        "gene_type": first_non_empty(
            hgnc_gene_facts.get("locus_group"),
            bulk_profile.get("gene_type"),
        ),
        "location": first_non_empty(
            bulk_profile.get("location"),
            ncbi_payload.get("maplocation"),
        ),
        # dbNSFP supplies model-organism orthologues in bulk; nothing on this path adds
        # to them, so the bundle's own list stands.
        "homologs": bulk_bundle.get("homologs") or [],
        "source_status": source_status_map,
        "extra": extra,
    }
