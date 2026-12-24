from __future__ import annotations

import asyncio
import csv
from dataclasses import dataclass, field
import io
import logging
from pathlib import Path
import re
from typing import Any, Iterable

from ..core.coga_logging import describe_error, own_error_message
from ..core.config import settings
from .bounded_download import download_text
from .gene_info_acmg_sf import (
    ACMG_SF_LIST_PATH,
    AcmgSfListError,
    _acmg_sf_text,
    _key_acmg_sf_by_current_symbol,
    _load_acmg_sf_dataset,
    parse_acmg_sf_list,
)
from .gene_info_dbnsfp_parser import (
    GeneBulkSourceDataset,
    GeneSourceRelease,
    _add_unique_record,
    _checksum,
    _clean_cell,
    _clean_omim_id,
    _finalize_gene_records,
    _json_key,
    _normalize_header,
    _normalize_symbol,
    _normalized_row,
    _row_value,
    _source_status,
    _split_gene_list,
    merge_gene_extra,
    parse_dbnsfp_gene_rows,
)

__all__ = [
    "ACMG_SF_LIST_PATH",
    "AcmgSfListError",
    "GeneBulkSourceDataset",
    "GeneSourceRelease",
    "HumanGeneBulkContext",
    "_acmg_sf_text",
    "_key_acmg_sf_by_current_symbol",
    "_load_acmg_sf_dataset",
    "_source_status",
    "build_bulk_gene_bundle",
    "build_hgnc_symbol_resolver",
    "find_local_dbnsfp_gene_path",
    "load_human_gene_bulk_context",
    "merge_gene_extra",
    "parse_acmg_sf_list",
    "parse_clingen_dosage_rows",
    "parse_clingen_validity_rows",
    "parse_clinvar_gene_condition_rows",
    "parse_dbnsfp_gene_rows",
    "parse_gencc_rows",
    "parse_hgnc_complete_set_rows",
    "source_error_message",
]

_MAX_ASSOCIATIONS_PER_GENE = 24
_MAX_TERMS_PER_GENE = 96
_DEFAULT_DBNSFP_GENE_PATH = Path("/data/ref-data/dbNSFP5.4_gene.gz")
_REPO_DBNSFP_GENE_PATH = (
    Path(__file__).resolve().parents[3] / "data" / "ref-data" / "dbNSFP5.4_gene.gz"
)
_MISSING_CELL_VALUES = {"", ".", "-", "na", "n/a", "none", "null"}

logger = logging.getLogger(__name__)


def source_error_message(name: str, exc: BaseException) -> str:
    """The error status of a gene reference source (``name``) that could not be read, which
    each gene's record keeps and the gene and admin pages show: CoGA's own refusal as it is
    written (``own_error_message``), any other error by its kind. Such an error's text is not
    CoGA's sentence and can quote the address it fetched or a line of the file. The log
    names the source and the kind."""
    logger.warning("Gene reference source %s could not be read (%s)", name, describe_error(exc))
    return own_error_message(exc) or f"{name} could not be read ({describe_error(exc)})."


@dataclass(slots=True)
class HumanGeneBulkContext:
    datasets: dict[str, GeneBulkSourceDataset] = field(default_factory=dict)


def build_bulk_gene_bundle(
    *,
    symbol: str,
    bulk_context: HumanGeneBulkContext | None,
) -> dict[str, Any]:
    if bulk_context is None:
        return {"extra": {}, "source_status": {}, "omim_gene_id": None}

    normalized_symbol = _normalize_symbol(symbol)
    merged_extra: dict[str, Any] = {}
    merged_profile: dict[str, Any] = {}
    merged_homologs: list[dict[str, Any]] = []
    seen_homologs: set[str] = set()
    source_status_map: dict[str, dict[str, Any]] = {}
    omim_gene_id: str | None = None
    primary_source: str | None = None
    aliases: list[str] = []
    previous_symbols: list[str] = []

    for name, dataset in bulk_context.datasets.items():
        source_status_map[name] = dataset.status_for_symbol(normalized_symbol)
        record = dataset.records_by_symbol.get(normalized_symbol)
        if record is None:
            continue
        if name == "dbnsfp_gene":
            primary_source = "dbnsfp_gene"
        merged_extra = merge_gene_extra(merged_extra, record.get("extra") or {})
        merged_profile = merge_gene_extra(merged_profile, record.get("profile") or {})
        for homolog in record.get("homologs") or []:
            homolog_key = _json_key(homolog)
            if homolog_key in seen_homologs:
                continue
            seen_homologs.add(homolog_key)
            merged_homologs.append(homolog)
        candidate_omim_gene_id = str(record.get("omim_gene_id") or "").strip()
        if candidate_omim_gene_id and not omim_gene_id:
            omim_gene_id = candidate_omim_gene_id
        for alias in record.get("aliases") or []:
            if alias not in aliases:
                aliases.append(alias)
        for previous in record.get("previous_symbols") or []:
            if previous not in previous_symbols:
                previous_symbols.append(previous)

    return {
        "extra": merged_extra,
        "profile": merged_profile,
        "homologs": merged_homologs,
        "source_status": source_status_map,
        "omim_gene_id": omim_gene_id,
        "primary_source": primary_source,
        "aliases": aliases,
        "previous_symbols": previous_symbols,
    }








def _is_clingen_rule_row(cells: list[str]) -> bool:
    """A ClinGen banner rule — cells consisting only of '+' padding."""
    values = [cell.strip() for cell in cells if cell.strip()]
    return bool(values) and all(set(value) == {"+"} for value in values)


def _clingen_rows(text_value: str) -> list[dict[str, str]]:
    """Yield ClinGen CSV data rows, keyed by the file's real header.

    Both ClinGen downloads open with a banner before the columns start — a title
    line, ``FILE CREATED: <date>``, the webpage URL, and a ``+++`` rule — and repeat
    that rule once more directly under the header::

        "CLINGEN DOSAGE SENSITIVITY CURATIONS","","","","",""
        "FILE CREATED: 2026-08-10","",...
        "WEBPAGE: https://search.clinicalgenome.org/kb/gene-dosage","",...
        "+++++++++++","+++++++",...
        "GENE SYMBOL","HGNC ID","HAPLOINSUFFICIENCY",...
        "+++++++++++","+++++++",...
        "A4GALT","HGNC:18149",...

    Handing that straight to ``csv.DictReader`` takes the title line as the field
    names, so no column ever matches and every row is skipped — which is how both
    ClinGen sources came to contribute nothing at all while still reporting a clean
    download. Locate the header by the column we key on instead of assuming a fixed
    banner height, so a file served without the banner parses just the same.
    """
    rows = list(csv.reader(io.StringIO(text_value)))
    header_index = next(
        (
            index
            for index, cells in enumerate(rows)
            if any(_normalize_header(cell) == "gene_symbol" for cell in cells)
        ),
        None,
    )
    if header_index is None:
        return []
    header = rows[header_index]
    return [
        dict(zip(header, cells))
        for cells in rows[header_index + 1 :]
        if cells and not _is_clingen_rule_row(cells)
    ]


def parse_clingen_validity_rows(
    text_value: str, *, symbols: Iterable[str] | None = None
) -> dict[str, dict[str, Any]]:
    symbol_filter = {_normalize_symbol(symbol) for symbol in (symbols or []) if _normalize_symbol(symbol)}
    records_by_symbol: dict[str, dict[str, Any]] = {}
    for raw_row in _clingen_rows(text_value):
        row = _normalized_row(raw_row)
        symbol = _normalize_symbol(_row_value(row, "gene_symbol"))
        if not symbol:
            continue
        if symbol_filter and symbol not in symbol_filter:
            continue
        assertion = {
            "disease_label": _row_value(row, "disease_label"),
            "disease_id": _row_value(row, "disease_id_mondo"),
            "moi": _row_value(row, "moi"),
            "sop": _row_value(row, "sop"),
            "classification": _row_value(row, "classification"),
            "online_report": _row_value(row, "online_report"),
            "classification_date": _row_value(row, "classification_date"),
            "gcep": _row_value(row, "gcep"),
        }
        if not any(assertion.values()):
            continue
        record = records_by_symbol.setdefault(
            symbol,
            {"extra": {"clingen_validity_assertions": []}, "status_payload": {"record_count": 0}},
        )
        _add_unique_record(record["extra"]["clingen_validity_assertions"], assertion)
        record["status_payload"]["record_count"] = len(record["extra"]["clingen_validity_assertions"])

    for record in records_by_symbol.values():
        assertions = record["extra"]["clingen_validity_assertions"]
        record["extra"]["clingen_curation_counts"] = {
            "gene_disease_validity": len(assertions),
        }
    return _finalize_gene_records(records_by_symbol)


def parse_clingen_dosage_rows(
    text_value: str, *, symbols: Iterable[str] | None = None
) -> dict[str, dict[str, Any]]:
    symbol_filter = {_normalize_symbol(symbol) for symbol in (symbols or []) if _normalize_symbol(symbol)}
    records_by_symbol: dict[str, dict[str, Any]] = {}
    for raw_row in _clingen_rows(text_value):
        row = _normalized_row(raw_row)
        symbol = _normalize_symbol(_row_value(row, "gene_symbol"))
        if not symbol:
            continue
        if symbol_filter and symbol not in symbol_filter:
            continue
        assertion = {
            "hgnc_id": _row_value(row, "hgnc_id"),
            "haploinsufficiency": _row_value(row, "haploinsufficiency"),
            "triplosensitivity": _row_value(row, "triplosensitivity"),
            "online_report": _row_value(row, "online_report"),
            "date": _row_value(row, "date"),
        }
        if not any(assertion.values()):
            continue
        record = records_by_symbol.setdefault(
            symbol,
            {"extra": {"clingen_dosage_assertions": []}, "status_payload": {"record_count": 0}},
        )
        _add_unique_record(record["extra"]["clingen_dosage_assertions"], assertion)
        record["status_payload"]["record_count"] = len(record["extra"]["clingen_dosage_assertions"])

    for record in records_by_symbol.values():
        assertions = record["extra"]["clingen_dosage_assertions"]
        record["extra"]["clingen_curation_counts"] = {
            "dosage_sensitivity": len(assertions),
        }
    return _finalize_gene_records(records_by_symbol)


def parse_gencc_rows(
    text_value: str, *, symbols: Iterable[str] | None = None
) -> dict[str, dict[str, Any]]:
    symbol_filter = {_normalize_symbol(symbol) for symbol in (symbols or []) if _normalize_symbol(symbol)}
    reader = csv.DictReader(io.StringIO(text_value))
    records_by_symbol: dict[str, dict[str, Any]] = {}
    for raw_row in reader:
        row = _normalized_row(raw_row)
        symbol = _normalize_symbol(_row_value(row, "gene_symbol"))
        if not symbol:
            continue
        if symbol_filter and symbol not in symbol_filter:
            continue
        classification = _row_value(row, "classification_title")
        assertion = {
            "gene_curie": _row_value(row, "gene_curie"),
            "disease_curie": _row_value(row, "disease_curie"),
            "disease_title": _row_value(row, "disease_title"),
            "classification_title": classification,
            "moi_title": _row_value(row, "moi_title"),
            "submitter_title": _row_value(row, "submitter_title"),
            "report_url": _row_value(row, "submitted_as_public_report_url"),
        }
        if not any(assertion.values()):
            continue
        record = records_by_symbol.setdefault(
            symbol,
            {
                "extra": {
                    "gencc_assertions": [],
                    "clingen_gene_facts": {"gencc_classifications": {}},
                },
                "status_payload": {"record_count": 0},
            },
        )
        before_count = len(record["extra"]["gencc_assertions"])
        _add_unique_record(record["extra"]["gencc_assertions"], assertion)
        record["status_payload"]["record_count"] = len(record["extra"]["gencc_assertions"])
        if classification and len(record["extra"]["gencc_assertions"]) > before_count:
            counts = record["extra"]["clingen_gene_facts"]["gencc_classifications"]
            counts[classification] = int(counts.get(classification) or 0) + 1
    return _finalize_gene_records(records_by_symbol)


def _clingen_release_label(text_value: str) -> str | None:
    """The ``FILE CREATED: <date>`` line ClinGen puts in its download banner."""
    match = re.search(r"FILE CREATED:\s*([0-9]{4}-[0-9]{2}-[0-9]{2})", text_value[:4096])
    return match.group(1) if match else None


def _max_column_release_label(text_value: str, *, column: str, delimiter: str) -> str | None:
    """Newest ISO date in a per-row column, for sources that state no release of their own.

    HGNC and GenCC both ship undated files whose rows carry a last-modified/run date, so
    the newest of those is the closest thing to "which issue of this file is this".
    Values that are not ISO dates are ignored rather than sorted as strings — ClinVar's
    ``Feb 16 2016`` style would otherwise produce a confidently wrong answer.
    """
    reader = csv.DictReader(io.StringIO(text_value), delimiter=delimiter)
    newest = ""
    for raw_row in reader:
        value = _clean_cell(_normalized_row(raw_row).get(_normalize_header(column), ""))
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value) and value > newest:
            newest = value
    return newest or None


def _dbnsfp_release_label(path: Path) -> str | None:
    """dbNSFP states its version in the filename — dbNSFP5.4_gene.gz."""
    match = re.search(r"dbNSFP[_\-]?v?(\d+\.\d+[a-z]?)", path.name, flags=re.IGNORECASE)
    return match.group(1) if match else None




def _hgnc_multi(value: str) -> list[str]:
    """HGNC packs repeated values into one pipe-separated, sometimes quoted cell."""
    return [cleaned for entry in str(value or "").split("|") if (cleaned := _clean_cell(entry.strip('"')))]


def parse_hgnc_complete_set_rows(
    text_value: str, *, symbols: Iterable[str] | None = None
) -> dict[str, dict[str, Any]]:
    """Parse the HGNC complete set — the authority for which human genes exist.

    Every other gene source is keyed on a symbol, and symbols are renamed: dbNSFP 5.4
    ships ``LMTK1`` for the gene 5.3 called ``AATK``. HGNC is the register that records
    both, so its ``prev_symbol``/``alias_symbol`` columns are what let a stale symbol
    anywhere else in the pipeline resolve to the gene it now belongs to.
    """
    symbol_filter = {_normalize_symbol(symbol) for symbol in (symbols or []) if _normalize_symbol(symbol)}
    reader = csv.DictReader(io.StringIO(text_value), delimiter="\t")
    records_by_symbol: dict[str, dict[str, Any]] = {}
    for raw_row in reader:
        row = _normalized_row(raw_row)
        symbol = _normalize_symbol(_row_value(row, "symbol"))
        if not symbol:
            continue
        # Withdrawn/merged entries keep their row but no longer name a gene.
        if (_row_value(row, "status") or "Approved").lower() != "approved":
            continue
        if symbol_filter and symbol not in symbol_filter:
            continue

        aliases = _hgnc_multi(_row_value(row, "alias_symbol"))
        previous_symbols = _hgnc_multi(_row_value(row, "prev_symbol"))
        omim_ids = _hgnc_multi(_row_value(row, "omim_id"))
        profile = {
            "hgnc_id": _row_value(row, "hgnc_id"),
            "display_name": _row_value(row, "name"),
            "ensembl_gene_id": _row_value(row, "ensembl_gene_id"),
            "ncbi_gene_id": _row_value(row, "entrez_id"),
            "gene_type": _row_value(row, "locus_type"),
            "location": _row_value(row, "location"),
        }
        record = records_by_symbol.setdefault(
            symbol,
            {
                "profile": {},
                "extra": {},
                "aliases": [],
                "previous_symbols": [],
                "status_payload": {"record_count": 0},
            },
        )
        # In HGNC's own capitals (C9orf72), as an annotation writes it.
        record["symbol"] = _row_value(row, "symbol")
        record["profile"] = {key: value for key, value in profile.items() if value}
        record["aliases"] = aliases
        record["previous_symbols"] = previous_symbols
        if omim_ids:
            record["omim_gene_id"] = _clean_omim_id(omim_ids[0])
        identifiers = {
            "hgnc_id": _row_value(row, "hgnc_id"),
            "ensembl_gene_id": _row_value(row, "ensembl_gene_id"),
            "entrez_id": _row_value(row, "entrez_id"),
            "ucsc_id": _row_value(row, "ucsc_id"),
            "vega_id": _row_value(row, "vega_id"),
            "refseq_accession": _hgnc_multi(_row_value(row, "refseq_accession")),
            "ccds_id": _hgnc_multi(_row_value(row, "ccds_id")),
            "uniprot_ids": _hgnc_multi(_row_value(row, "uniprot_ids")),
            "mane_select": _hgnc_multi(_row_value(row, "mane_select")),
            "omim_ids": omim_ids,
            "orphanet_id": _row_value(row, "orphanet"),
            # MGI's mouse-marker id, which addresses the ortholog's page directly —
            # informatics.jax.org has no way to reach it from a human symbol.
            "mgd_id": _row_value(row, "mgd_id"),
        }
        record["extra"]["hgnc_identifiers"] = {
            key: value for key, value in identifiers.items() if value
        }
        record["extra"]["hgnc_gene_facts"] = {
            key: value
            for key, value in {
                "locus_group": _row_value(row, "locus_group"),
                "locus_type": _row_value(row, "locus_type"),
                "gene_group": _hgnc_multi(_row_value(row, "gene_group")),
                "date_approved": _row_value(row, "date_approved_reserved"),
                "date_modified": _row_value(row, "date_modified"),
                "date_symbol_changed": _row_value(row, "date_symbol_changed"),
            }.items()
            if value
        }
        record["status_payload"]["record_count"] = 1

    return records_by_symbol


def build_hgnc_symbol_resolver(
    records_by_symbol: dict[str, dict[str, Any]],
) -> dict[str, str]:
    """Map every symbol HGNC knows — current, previous, alias — to the current one.

    Approved symbols win over previous/alias claims, and a previous/alias symbol claimed
    by more than one gene is dropped rather than guessed at: an ambiguous rename is not
    information, and silently picking one gene would attach annotation to the wrong one.
    """
    resolver: dict[str, str] = {symbol: symbol for symbol in records_by_symbol}
    contested: set[str] = set()
    for symbol, record in records_by_symbol.items():
        historic = (record.get("previous_symbols") or []) + (record.get("aliases") or [])
        for candidate in historic:
            normalized = _normalize_symbol(candidate)
            if not normalized or normalized in records_by_symbol:
                continue
            existing = resolver.get(normalized)
            if existing is not None and existing != symbol:
                contested.add(normalized)
                continue
            resolver[normalized] = symbol
    for normalized in contested:
        resolver.pop(normalized, None)
    return resolver


def parse_clinvar_gene_condition_rows(
    text_value: str, *, symbols: Iterable[str] | None = None
) -> dict[str, dict[str, Any]]:
    symbol_filter = {_normalize_symbol(symbol) for symbol in (symbols or []) if _normalize_symbol(symbol)}
    reader = csv.DictReader(io.StringIO(text_value), delimiter="\t")
    records_by_symbol: dict[str, dict[str, Any]] = {}
    for raw_row in reader:
        row = _normalized_row(raw_row)
        related_symbols = [
            _normalize_symbol(candidate)
            for candidate in _split_gene_list(_row_value(row, "associatedgenes"))
        ]
        related_symbols = [
            symbol
            for symbol in related_symbols
            if symbol and (not symbol_filter or symbol in symbol_filter)
        ]
        if not related_symbols:
            continue
        disease_name = _row_value(row, "diseasename")
        disease_mim = _clean_omim_id(_row_value(row, "diseasemim"))
        source_name = _row_value(row, "sourcename")
        source_id = _row_value(row, "sourceid")
        for symbol in related_symbols:
            record = records_by_symbol.setdefault(
                symbol,
                {
                    "extra": {
                        "omim_diseases": [],
                        "dbnsfp_disease_associations": [],
                        "clinvar_gene_relationships": [],
                    },
                    "status_payload": {"record_count": 0},
                },
            )
            relationship = {
                "concept_id": _row_value(row, "conceptid"),
                "disease_name": disease_name,
                "source_name": source_name,
                "source_id": source_id,
                "disease_mim": disease_mim,
                "last_updated": _row_value(row, "lastupdated"),
            }
            if any(relationship.values()):
                _add_unique_record(record["extra"]["clinvar_gene_relationships"], relationship)

            if disease_name:
                association = {
                    "label": disease_name,
                    "source": "ClinVar",
                    "details": " · ".join(
                        part for part in [source_name, source_id] if part
                    ) or None,
                }
                _add_unique_record(record["extra"]["dbnsfp_disease_associations"], association)

            if disease_name and disease_mim:
                omim_entry = {
                    "label": disease_name,
                    "omim_id": disease_mim,
                    "href": f"https://www.omim.org/entry/{disease_mim}",
                }
                _add_unique_record(record["extra"]["omim_diseases"], omim_entry)

            relationship_count = len(record["extra"]["clinvar_gene_relationships"])
            record["status_payload"]["record_count"] = relationship_count
    return _finalize_gene_records(records_by_symbol)





async def _load_csv_dataset(
    *,
    name: str,
    url: str,
    parser,
    symbols: Iterable[str] | None = None,
    release_label=None,
) -> GeneBulkSourceDataset:
    consulted = {_normalize_symbol(symbol) for symbol in symbols} if symbols is not None else None
    try:
        text_value = await download_text(url, http_timeout=60.0)
        encoded = text_value.encode("utf-8")
        release = GeneSourceRelease(
            label=release_label(text_value) if release_label else None,
            checksum=_checksum(encoded),
            size_bytes=len(encoded),
        )
        records_by_symbol = parser(text_value, symbols=symbols)
        return GeneBulkSourceDataset(
            name=name,
            source_url=url,
            status="success",
            records_by_symbol=records_by_symbol,
            payload={"symbols_with_records": len(records_by_symbol)},
            consulted_symbols=consulted,
            release=release,
        )
    except Exception as exc:  # noqa: BLE001 - recorded as the source's error status  # pragma: no cover
        return GeneBulkSourceDataset(
            name=name,
            source_url=url,
            status="error",
            message=source_error_message(name, exc),
        )


async def _load_online_gene_bulk_datasets(
    *,
    symbols: Iterable[str] | None = None,
) -> dict[str, GeneBulkSourceDataset]:
    clingen_validity, clingen_dosage, gencc, clinvar_gene_condition, hgnc = await asyncio.gather(
        _load_csv_dataset(
            name="ClinGen gene validity",
            url=settings.gene_reference_clingen_validity_url,
            parser=parse_clingen_validity_rows,
            symbols=symbols,
            release_label=_clingen_release_label,
        ),
        _load_csv_dataset(
            name="ClinGen dosage",
            url=settings.gene_reference_clingen_dosage_url,
            parser=parse_clingen_dosage_rows,
            symbols=symbols,
            release_label=_clingen_release_label,
        ),
        _load_csv_dataset(
            name="GenCC",
            url=settings.gene_reference_gencc_url,
            parser=parse_gencc_rows,
            symbols=symbols,
            release_label=lambda text_value: _max_column_release_label(
                text_value, column="submitted_run_date", delimiter=","
            ),
        ),
        _load_csv_dataset(
            name="ClinVar gene-condition",
            url=settings.gene_reference_clinvar_gene_condition_url,
            parser=parse_clinvar_gene_condition_rows,
            symbols=symbols,
            # ClinVar's per-row LastUpdated is a "Feb 16 2016" style string spread over
            # 866 distinct values; no release is claimed, so the checksum stands alone.
        ),
        _load_csv_dataset(
            name="HGNC complete set",
            url=settings.gene_reference_hgnc_complete_set_url,
            parser=parse_hgnc_complete_set_rows,
            symbols=symbols,
            release_label=lambda text_value: _max_column_release_label(
                text_value, column="date_modified", delimiter="\t"
            ),
        ),
    )
    return {
        "hgnc_complete_set": hgnc,
        "clingen_gene_validity": clingen_validity,
        "clingen_dosage": clingen_dosage,
        "gencc": gencc,
        "clinvar_gene_condition": clinvar_gene_condition,
    }


def _dbnsfp_gene_path_candidates() -> list[Path]:
    configured_path = str(settings.gene_reference_dbnsfp_gene_path or "").strip()
    candidates = [Path(configured_path)] if configured_path else []
    candidates.extend([_DEFAULT_DBNSFP_GENE_PATH, _REPO_DBNSFP_GENE_PATH])

    unique: list[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        key = str(candidate)
        if not key or key in seen:
            continue
        seen.add(key)
        unique.append(candidate)
    return unique


def find_local_dbnsfp_gene_path() -> Path | None:
    return next((candidate for candidate in _dbnsfp_gene_path_candidates() if candidate.exists()), None)


def _load_dbnsfp_gene_dataset(
    *,
    symbols: Iterable[str] | None,
) -> GeneBulkSourceDataset:
    candidates = _dbnsfp_gene_path_candidates()
    existing_path = find_local_dbnsfp_gene_path()
    source_url = str(existing_path or candidates[0]) if candidates else None

    if existing_path is None:
        return GeneBulkSourceDataset(
            name="dbNSFP gene",
            source_url=source_url,
            status="missing",
            message="No local dbNSFP gene file found; checked "
            + ", ".join(str(candidate) for candidate in candidates),
        )

    try:
        # Hashed as it sits on disk (the compressed bytes), so the recorded checksum is
        # one an operator can reproduce with sha256sum against the file they deployed.
        raw = existing_path.read_bytes()
        release = GeneSourceRelease(
            label=_dbnsfp_release_label(existing_path),
            checksum=_checksum(raw),
            size_bytes=len(raw),
        )
        del raw
        records_by_symbol = parse_dbnsfp_gene_rows(existing_path, symbols=symbols)
        return GeneBulkSourceDataset(
            name="dbNSFP gene",
            source_url=str(existing_path),
            status="success",
            records_by_symbol=records_by_symbol,
            payload={"symbols_with_records": len(records_by_symbol)},
            release=release,
        )
    except Exception as exc:  # noqa: BLE001 - recorded as the source's error status  # pragma: no cover
        return GeneBulkSourceDataset(
            name="dbNSFP gene",
            source_url=str(existing_path),
            status="error",
            message=source_error_message("dbNSFP gene", exc),
        )


async def load_human_gene_bulk_context(
    *,
    symbols: Iterable[str] | None = None,
) -> HumanGeneBulkContext:
    normalized_symbols = sorted(
        {_normalize_symbol(symbol) for symbol in (symbols or []) if _normalize_symbol(symbol)}
    )
    # Every bulk source is consulted for every gene. These are whole-file downloads
    # parsed once per job, so restricting them buys nothing — and querying them only for
    # the genes dbNSFP misses would throw away almost all of their content: dbNSFP misses
    # obscure ncRNA and pseudogenes, while ClinGen/GenCC/ClinVar curate exactly the
    # well-known disease genes dbNSFP already covers, so the two sets barely intersect.
    dbnsfp_gene, online_datasets = await asyncio.gather(
        asyncio.to_thread(_load_dbnsfp_gene_dataset, symbols=normalized_symbols or None),
        _load_online_gene_bulk_datasets(symbols=normalized_symbols or None),
    )
    datasets: dict[str, GeneBulkSourceDataset] = {"dbnsfp_gene": dbnsfp_gene}
    datasets.update(online_datasets)
    # The whole list is read for every sync, a single gene's too: it is 84 genes, and a
    # gene is found on it by its HGNC ID rather than by the symbol a sync was asked about.
    acmg_sf = _load_acmg_sf_dataset()
    _key_acmg_sf_by_current_symbol(acmg_sf, datasets.get("hgnc_complete_set"))
    datasets["acmg_sf"] = acmg_sf
    return HumanGeneBulkContext(datasets=datasets)
