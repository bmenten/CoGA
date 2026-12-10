from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Iterable, Mapping

from . import hpo_release_download
from ..core.config import settings
from .access_control import unique_strings
from .stored_values import list_or_empty

HPO_ID_PATTERN = re.compile(r"^HP:[0-9]{7}$", re.IGNORECASE)
HPO_ID_SEARCH_PATTERN = re.compile(r"(?:HP[:_])([0-9]{7})", re.IGNORECASE)
HPO_URI_PATTERN = re.compile(r"(?:^|[/_])HP[_:]([0-9]{7})$", re.IGNORECASE)
HPO_RELEASE_DATE_PATTERN = re.compile(r"(\d{4}-\d{2}-\d{2})")

PRESENT_STATUS_VALUES = {"present", "positive", "observed", "yes", "true", "1"}
ABSENT_STATUS_VALUES = {"absent", "excluded", "negative", "no", "false", "0"}
UNKNOWN_STATUS_VALUES = {"unknown", "uncertain", "na", "n/a", "not_applicable"}
ANNOTATION_STATUSES = {"present", "absent", "unknown"}
_SHA256_HEX_PATTERN = re.compile(r"[0-9a-f]{64}")


def _configured_hpo_ontology_path() -> str | None:
    """The ontology file the backend is configured to load (``HPO_ONTOLOGY_PATH``)."""
    return settings.hpo_ontology_path or None


@dataclass(slots=True)
class ParsedHpoTerm:
    hpo_id: str
    label: str
    definition: str | None = None
    is_obsolete: bool = False
    replaced_by: str | None = None
    synonyms: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ParsedHpoEdge:
    child_id: str
    parent_id: str
    relation: str = "is_a"


@dataclass(slots=True)
class ParsedHpoOntology:
    terms: dict[str, ParsedHpoTerm]
    edges: list[ParsedHpoEdge]


@dataclass(frozen=True, slots=True)
class HpoOntologyReleaseMetadata:
    release_version: str | None = None
    release_date: date | None = None


@dataclass(frozen=True, slots=True)
class HpoAnnotationImportIssue:
    line_no: int | None
    code: str
    message: str
    sample_id: str | None = None
    hpo_id: str | None = None


@dataclass(frozen=True, slots=True)
class HpoAnnotationImportRow:
    family_id: str
    individual_id: str
    hpo_id: str
    label: str | None = None
    status: str = "present"
    onset: str | None = None
    evidence: str | None = None
    source: str | None = None
    note: str | None = None
    line_no: int | None = None


def normalize_hpo_id(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    if not cleaned:
        return None
    direct_match = HPO_ID_PATTERN.match(cleaned)
    if direct_match:
        return cleaned.upper()
    uri_match = HPO_URI_PATTERN.search(cleaned)
    if uri_match:
        return f"HP:{uri_match.group(1)}"
    search_match = HPO_ID_SEARCH_PATTERN.search(cleaned)
    if search_match:
        return f"HP:{search_match.group(1)}"
    return None


def _text_list(value: Any) -> list[str]:
    return [str(item) for item in list_or_empty(value) if item is not None]


def _relation_list(value: Any) -> list[dict[str, str]]:
    relations: list[dict[str, str]] = []
    for item in list_or_empty(value):
        if not isinstance(item, Mapping):
            continue
        hpo_id = item.get("hpo_id")
        label = item.get("label")
        if hpo_id is None or label is None:
            continue
        relations.append(
            {
                "hpo_id": str(hpo_id),
                "label": str(label),
                "relation": str(item.get("relation") or "is_a"),
            }
        )
    return relations


def normalize_annotation_status(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    if normalized in ANNOTATION_STATUSES:
        return normalized
    if normalized in PRESENT_STATUS_VALUES:
        return "present"
    if normalized in ABSENT_STATUS_VALUES:
        return "absent"
    if normalized in UNKNOWN_STATUS_VALUES:
        return "unknown"
    return None


def _quoted_value(line: str) -> str | None:
    match = re.search(r'"((?:\\"|[^"])*)"', line)
    if not match:
        return None
    return match.group(1).replace('\\"', '"')


def parse_hpo_obo_text(text_value: str) -> ParsedHpoOntology:
    terms: dict[str, ParsedHpoTerm] = {}
    edges: list[ParsedHpoEdge] = []
    current: dict[str, Any] | None = None

    def flush_current() -> None:
        nonlocal current
        if not current:
            return
        hpo_id = normalize_hpo_id(current.get("id"))
        label = str(current.get("name") or "").strip()
        if not hpo_id or not label:
            current = None
            return
        synonyms = unique_strings(
            [*current.get("synonyms", []), *current.get("alt_ids", [])], strip=True
        )
        term = ParsedHpoTerm(
            hpo_id=hpo_id,
            label=label,
            definition=current.get("definition"),
            is_obsolete=bool(current.get("is_obsolete")),
            replaced_by=normalize_hpo_id(current.get("replaced_by")),
            synonyms=synonyms,
            metadata={"alt_ids": current.get("alt_ids", [])},
        )
        terms[hpo_id] = term
        for relation, parent_value in current.get("parents", []):
            parent_id = normalize_hpo_id(parent_value)
            if parent_id:
                edges.append(ParsedHpoEdge(child_id=hpo_id, parent_id=parent_id, relation=relation))
        current = None

    for raw_line in text_value.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("!"):
            continue
        if line == "[Term]":
            flush_current()
            current = {"synonyms": [], "parents": [], "alt_ids": []}
            continue
        if line.startswith("["):
            flush_current()
            current = None
            continue
        if current is None:
            continue
        if line.startswith("id:"):
            current["id"] = line.removeprefix("id:").strip()
        elif line.startswith("name:"):
            current["name"] = line.removeprefix("name:").strip()
        elif line.startswith("def:"):
            current["definition"] = _quoted_value(line)
        elif line.startswith("synonym:"):
            synonym = _quoted_value(line)
            if synonym:
                current["synonyms"].append(synonym)
        elif line.startswith("alt_id:"):
            alt_id = normalize_hpo_id(line.removeprefix("alt_id:").strip())
            if alt_id:
                current["alt_ids"].append(alt_id)
        elif line.startswith("is_a:"):
            parent_id = line.removeprefix("is_a:").strip().split()[0]
            current["parents"].append(("is_a", parent_id))
        elif line.startswith("relationship:"):
            parts = line.removeprefix("relationship:").strip().split()
            if len(parts) >= 2 and normalize_hpo_id(parts[1]):
                current["parents"].append((parts[0], parts[1]))
        elif line.startswith("is_obsolete:"):
            current["is_obsolete"] = line.removeprefix("is_obsolete:").strip().lower() == "true"
        elif line.startswith("replaced_by:"):
            current["replaced_by"] = line.removeprefix("replaced_by:").strip()
    flush_current()

    return ParsedHpoOntology(terms=terms, edges=edges)


def _json_graphs(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        return []
    graphs = payload.get("graphs")
    if isinstance(graphs, list):
        return [graph for graph in graphs if isinstance(graph, dict)]
    graph = payload.get("graph")
    if isinstance(graph, dict):
        return [graph]
    if isinstance(payload.get("nodes"), list) or isinstance(payload.get("edges"), list):
        return [payload]
    return []


def _json_definition(meta: Mapping[str, Any]) -> str | None:
    definition = meta.get("definition")
    if isinstance(definition, dict):
        value = definition.get("val") or definition.get("value")
        return str(value).strip() if value else None
    if isinstance(definition, str):
        return definition.strip() or None
    return None


def _json_synonyms(meta: Mapping[str, Any]) -> list[str]:
    raw_synonyms = meta.get("synonyms")
    if not isinstance(raw_synonyms, list):
        return []
    values: list[str] = []
    for synonym in raw_synonyms:
        if isinstance(synonym, dict):
            value = synonym.get("val") or synonym.get("value")
            if value:
                values.append(str(value))
        elif isinstance(synonym, str):
            values.append(synonym)
    return unique_strings(values, strip=True)


def _json_replaced_by(meta: Mapping[str, Any]) -> str | None:
    basic_values = meta.get("basicPropertyValues")
    if not isinstance(basic_values, list):
        return None
    for item in basic_values:
        if not isinstance(item, dict):
            continue
        pred = str(item.get("pred") or "").lower()
        if "replaced_by" not in pred and "term_replaced_by" not in pred:
            continue
        replacement = normalize_hpo_id(str(item.get("val") or item.get("value") or ""))
        if replacement:
            return replacement
    return None


def parse_hpo_json_text(text_value: str) -> ParsedHpoOntology:
    payload = json.loads(text_value)
    terms: dict[str, ParsedHpoTerm] = {}
    edges: list[ParsedHpoEdge] = []
    for graph in _json_graphs(payload):
        for node in graph.get("nodes") or []:
            if not isinstance(node, dict):
                continue
            hpo_id = normalize_hpo_id(str(node.get("id") or ""))
            if not hpo_id:
                continue
            label = str(node.get("lbl") or node.get("label") or node.get("name") or "").strip()
            if not label:
                continue
            raw_meta = node.get("meta")
            meta = raw_meta if isinstance(raw_meta, dict) else {}
            terms[hpo_id] = ParsedHpoTerm(
                hpo_id=hpo_id,
                label=label,
                definition=_json_definition(meta),
                is_obsolete=bool(meta.get("deprecated") or node.get("deprecated")),
                replaced_by=_json_replaced_by(meta),
                synonyms=_json_synonyms(meta),
                metadata={},
            )
        for edge in graph.get("edges") or []:
            if not isinstance(edge, dict):
                continue
            child_id = normalize_hpo_id(str(edge.get("sub") or edge.get("subject") or ""))
            parent_id = normalize_hpo_id(str(edge.get("obj") or edge.get("object") or ""))
            if not child_id or not parent_id:
                continue
            relation = str(edge.get("pred") or edge.get("predicate") or "is_a").split("/")[-1]
            edges.append(ParsedHpoEdge(child_id=child_id, parent_id=parent_id, relation=relation))
    return ParsedHpoOntology(terms=terms, edges=edges)


def _parse_release_date(value: str | None) -> date | None:
    if not value:
        return None
    match = HPO_RELEASE_DATE_PATTERN.search(value)
    if not match:
        return None
    try:
        return date.fromisoformat(match.group(1))
    except ValueError:
        return None


def _parse_hpo_obo_release_metadata(text_value: str) -> HpoOntologyReleaseMetadata:
    data_version: str | None = None
    version_info: str | None = None
    for raw_line in text_value.splitlines():
        line = raw_line.strip()
        if line in {"[Term]", "[Typedef]"}:
            break
        if line.startswith("data-version:"):
            data_version = line.split(":", 1)[1].strip() or None
            continue
        if line.startswith("property_value: owl:versionInfo"):
            quoted = _quoted_value(line)
            version_info = quoted or line.rsplit(" ", 1)[-1].strip() or None
    release_version = data_version or version_info
    release_date = _parse_release_date(data_version) or _parse_release_date(version_info)
    return HpoOntologyReleaseMetadata(
        release_version=release_version,
        release_date=release_date,
    )


def _json_metadata_candidates(payload: Any) -> list[str]:
    candidates: list[str] = []
    if isinstance(payload, dict):
        meta = payload.get("meta")
        if isinstance(meta, dict):
            candidates.extend(str(meta[key]) for key in ("version", "dataVersion") if meta.get(key))
        for key in ("version", "dataVersion"):
            if payload.get(key):
                candidates.append(str(payload[key]))
        for graph in _json_graphs(payload):
            graph_meta = graph.get("meta") if isinstance(graph, dict) else None
            if isinstance(graph_meta, dict):
                candidates.extend(
                    str(graph_meta[key])
                    for key in ("version", "dataVersion")
                    if graph_meta.get(key)
                )
    return candidates


def parse_hpo_ontology_release_metadata_text(
    text_value: str,
    *,
    source_format: str = "obo",
) -> HpoOntologyReleaseMetadata:
    if source_format.lower() == "json":
        try:
            candidates = _json_metadata_candidates(json.loads(text_value))
        except json.JSONDecodeError:
            candidates = []
        release_version = candidates[0] if candidates else None
        release_date = next(
            (parsed for parsed in (_parse_release_date(candidate) for candidate in candidates) if parsed),
            None,
        )
        return HpoOntologyReleaseMetadata(
            release_version=release_version,
            release_date=release_date,
        )
    return _parse_hpo_obo_release_metadata(text_value)


def _hpo_source_format(path: str | Path) -> str:
    return "json" if Path(path).suffix.lower() == ".json" else "obo"


def parse_hpo_ontology_release_metadata_path(path: str | Path) -> HpoOntologyReleaseMetadata:
    resolved = Path(path)
    text_value = resolved.read_text(encoding="utf-8")
    return parse_hpo_ontology_release_metadata_text(text_value, source_format=_hpo_source_format(resolved))


def parse_hpo_ontology_text(text_value: str, *, source_format: str = "obo") -> ParsedHpoOntology:
    if source_format.lower() == "json":
        return parse_hpo_json_text(text_value)
    return parse_hpo_obo_text(text_value)


def parse_hpo_ontology_path(path: str | Path) -> ParsedHpoOntology:
    resolved = Path(path)
    text_value = resolved.read_text(encoding="utf-8")
    return parse_hpo_ontology_text(text_value, source_format=_hpo_source_format(resolved))


def compute_hpo_closure(
    terms: Iterable[str],
    edges: Iterable[ParsedHpoEdge],
) -> list[tuple[str, str, int]]:
    term_ids = {term_id for term_id in terms if normalize_hpo_id(term_id)}
    parents_by_child: dict[str, set[str]] = {}
    for edge in edges:
        child_id = normalize_hpo_id(edge.child_id)
        parent_id = normalize_hpo_id(edge.parent_id)
        if not child_id or not parent_id:
            continue
        term_ids.add(child_id)
        term_ids.add(parent_id)
        parents_by_child.setdefault(child_id, set()).add(parent_id)

    closure: list[tuple[str, str, int]] = []
    for hpo_id in sorted(term_ids):
        visited = {hpo_id: 0}
        queue: list[tuple[str, int]] = [(parent, 1) for parent in sorted(parents_by_child.get(hpo_id, set()))]
        while queue:
            ancestor_id, distance = queue.pop(0)
            previous_distance = visited.get(ancestor_id)
            if previous_distance is not None and previous_distance <= distance:
                continue
            visited[ancestor_id] = distance
            queue.extend((parent, distance + 1) for parent in sorted(parents_by_child.get(ancestor_id, set())))
        closure.extend((hpo_id, ancestor_id, distance) for ancestor_id, distance in visited.items())
    return sorted(closure, key=lambda item: (item[0], item[2], item[1]))


def _row_value(row: Mapping[str, Any], key: str) -> str:
    value = row.get(key)
    return str(value).strip() if value is not None else ""


def parse_manifest_inline_hpo(
    individuals: Mapping[str, Any] | None,
    *,
    family_id: str,
) -> list[HpoAnnotationImportRow]:
    """The HPO terms of the kept manifest's ``individuals`` section, as ``package_manifest``
    writes it: per member ``{"hpo": {"present": [...], "absent": [...]}}``, each term an HPO ID
    the package file's schema checked."""
    return [
        HpoAnnotationImportRow(
            family_id=family_id,
            individual_id=individual_id,
            hpo_id=hpo_id,
            status=status,
            source="manifest_inline",
        )
        for individual_id, payload in (individuals or {}).items()
        for status in ("present", "absent")
        for hpo_id in payload["hpo"][status]
    ]


def _issue_dict(issue: HpoAnnotationImportIssue) -> dict[str, Any]:
    return {key: value for key, value in asdict(issue).items() if value is not None}



@dataclass(frozen=True)
class HpoFileRelease:
    """An ontology file as the admin sync imports it: its text, the release it states about
    itself and the SHA-256 of its bytes."""

    text: str
    release_version: str
    release_date: date | None
    sha256: str


def _states_release(stated: str, expected: str) -> bool:
    """Whether ``expected`` names the release a file states: the whole of it
    (``hp/releases/2026-02-16``) or its last part (``2026-02-16``)."""
    return expected == stated or stated.endswith("/" + expected)


def checked_hpo_file_release(
    payload: bytes,
    *,
    source_format: str,
    expected_version: str | None = None,
    expected_date: date | None = None,
) -> HpoFileRelease:
    """The release an ontology file states about itself (its ``data-version``), which the
    admin sync records, and the SHA-256 of its bytes.

    The sync records the release the file states, never one typed over it, and the file's
    checksum, so the terms and every signed record after it name the release the file is.
    HpoFileRefused (a ValueError), answered 400, when the file states no release, or when
    ``expected_version`` or ``expected_date`` is not what it states: nothing is imported."""
    text_value = payload.decode("utf-8")
    metadata = parse_hpo_ontology_release_metadata_text(text_value, source_format=source_format)
    stated = (metadata.release_version or "").strip()
    if not stated:
        raise hpo_release_download.HpoFileRefused(
            "The ontology file states no release (no data-version header): the HPO release is "
            "recorded only as the file states it. Nothing was imported."
        )
    expected = (expected_version or "").strip()
    if expected and not _states_release(stated, expected):
        raise hpo_release_download.HpoFileRefused(
            f"The ontology file is release {stated}, not the expected {expected}. Nothing was imported."
        )
    if expected_date is not None and expected_date != metadata.release_date:
        stated_date = metadata.release_date.isoformat() if metadata.release_date else "no release date"
        raise hpo_release_download.HpoFileRefused(
            f"The ontology file states {stated_date}, not the expected release date "
            f"{expected_date.isoformat()}. Nothing was imported."
        )
    return HpoFileRelease(
        text=text_value,
        release_version=stated,
        release_date=metadata.release_date,
        sha256=hashlib.sha256(payload).hexdigest(),
    )
