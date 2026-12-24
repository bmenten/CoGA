from __future__ import annotations

import hashlib
import json
import logging
import math
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import scrub_log
from ..core.config import PARAPHASE_PINNED_REGIONS_SHA256, settings
from ..core.sql import uuid_list_bindparam, uuid_values
from ..schemas import (
    FamilyMemberOut,
    FamilyParaphaseTableOut,
    ParaphaseGeneResultOut,
    ParaphaseExtraFieldOut,
    ParaphaseHaplotypeGroupOut,
    ParaphaseMetricOut,
    ParaphaseSampleResultOut,
)
from .clinical_status import is_affected
from .family_identifiers import visible
from .family_metadata_context import FamilyMetadataContext
from .stored_values import dict_or_empty
from .unanswered_loci import CatalogueLocus, MemberCall, unanswered_loci

REPO_PARAPHASE_MEDICAL_REGIONS_PATH = (
    Path(__file__).resolve().parents[3] / "data" / "ref-data" / "paraphase-medical-regions.json"
)
logger = logging.getLogger(__name__)


class ParaphaseCatalogueRefused(RuntimeError):
    """The Paraphase medical-regions catalogue is missing, unreadable, malformed, or unpinned."""


_PARAPHASE_CATALOGUE_REMEDY = (
    "Copy the repository's data/ref-data/paraphase-medical-regions.json there unchanged, or set "
    "PARAPHASE_MEDICAL_REGIONS_PATH to such a copy. Updating the catalogue requires a reviewed "
    "change that updates PARAPHASE_PINNED_REGIONS_SHA256 with the file."
)


def _refuse_paraphase_catalogue(message: str) -> ParaphaseCatalogueRefused:
    logger.error("%s", message)
    return ParaphaseCatalogueRefused(message)


def read_shipped_paraphase_catalogue(path: Path) -> bytes:
    """Return the Paraphase medical-regions catalogue bytes if its SHA-256 matches the pinned release."""
    shown = scrub_log(path)
    try:
        payload = path.read_bytes()
    except OSError as exc:
        raise _refuse_paraphase_catalogue(
            f"The Paraphase medical-regions catalogue {shown} cannot be read ({type(exc).__name__}), "
            f"so it cannot be verified against the shipped release (SHA-256 {PARAPHASE_PINNED_REGIONS_SHA256}). "
            f"{_PARAPHASE_CATALOGUE_REMEDY}"
        ) from exc
    digest = hashlib.sha256(payload).hexdigest()
    if digest != PARAPHASE_PINNED_REGIONS_SHA256:
        raise _refuse_paraphase_catalogue(
            f"The Paraphase medical-regions catalogue {shown} does not match the shipped release: "
            f"SHA-256 is {digest}, expected {PARAPHASE_PINNED_REGIONS_SHA256}. "
            f"{_PARAPHASE_CATALOGUE_REMEDY}"
        )
    return payload


# --- a result's fields, in either of Paraphase's layouts ---------------------------------------
# Paraphase 3 writes the fields of a region's own analysis (``gene_cn``, ``fusions_called``,
# SMN1's copy numbers, read counts and haplotypes, RCCX's alleles and phasing, …) at a result's
# top level, beside ``total_cn``. Paraphase 4 writes them under the result's
# ``region_specific_info``, which it always writes (``{}`` for a region without any). The
# laboratory's pipeline runs either, so CoGA reads both.

REGION_SPECIFIC_INFO = "region_specific_info"


class ParaphaseLayoutError(ValueError):
    """A Paraphase result in neither layout: a ``region_specific_info`` that is not an object, or
    a field written both there and at the result's top level, where CoGA cannot tell which value
    Paraphase meant. The message names the field, never a value."""


def paraphase_result_fields(result: dict[str, Any]) -> dict[str, Any]:
    """One Paraphase result's fields as CoGA reads them: a Paraphase 3 result as it is, a
    Paraphase 4 result with the fields of its ``region_specific_info`` beside its top-level ones.

    The import's copy-number columns, the page's statuses, copy numbers, reads, haplotypes and
    extra fields, and the signed record all read a result through this, so a fusion, a gene copy
    number or an RCCX allele reads the same in either layout."""
    if REGION_SPECIFIC_INFO not in result:
        return dict(result)
    nested = result[REGION_SPECIFIC_INFO]
    if not isinstance(nested, dict):
        raise ParaphaseLayoutError(f"{REGION_SPECIFIC_INFO} is not an object")
    fields = {key: value for key, value in result.items() if key != REGION_SPECIFIC_INFO}
    for key, value in nested.items():
        if key in fields:
            raise ParaphaseLayoutError(
                f"{visible(str(key))} is both at the top level and under {REGION_SPECIFIC_INFO}"
            )
        fields[key] = value
    return fields


def _count_items(value: Any) -> int:
    if isinstance(value, (dict, list, tuple, set)):
        return len(value)
    return 0


def _optional_count(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, (dict, list, tuple, set)):
        return len(value)
    return 1


def _max_optional(values: list[int | None]) -> int | None:
    present = [value for value in values if value is not None]
    return max(present) if present else None


PARAPHASE_FIELD_LABELS = {
    "total_cn": "Total CN",
    "gene_cn": "Gene CN",
    "highest_total_cn": "Highest total CN",
    "smn1_cn": "SMN1 CN",
    "smn2_cn": "SMN2 CN",
    "smn_del78_cn": "SMNΔ7-8 CN",
    "smn2_del78_cn": "SMN2Δ7-8 CN",
    "smn1_read_number": "SMN1 reads c.840C",
    "smn2_read_number": "SMN2 reads c.840T",
    "smn_del78_read_number": "SMNΔ7-8 reads",
    "smn2_del78_read_number": "SMN2Δ7-8 reads",
    "smn1_haplotypes": "SMN1 haplotypes",
    "smn2_haplotypes": "SMN2 haplotypes",
    "smn_del78_haplotypes": "SMNΔ7-8 haplotypes",
    "smn2_del78_haplotypes": "SMN2Δ7-8 haplotypes",
    "final_haplotypes": "Final haplotypes",
    "assembled_haplotypes": "Assembled haplotypes",
    "two_copy_haplotypes": "Two-copy haplotypes",
}


def _expected_copy_number_block(raw: Any) -> dict[str, tuple[float, float]]:
    """Per-haploid-copy normal copy number per field, as an inclusive (low, high) range.

    The catalog gives a number or a ``[min, max]`` pair; anything else is dropped, so a
    malformed entry leaves that field unassessed rather than flagging every sample."""
    if not isinstance(raw, dict):
        return {}
    block: dict[str, tuple[float, float]] = {}
    for key, value in raw.items():
        bounds = value if isinstance(value, list) else [value, value]
        if len(bounds) != 2:
            continue
        low, high = (_numeric_value(item) for item in bounds)
        if low is None or high is None or low > high:
            continue
        block[str(key)] = (low, high)
    return block


def _candidate_paraphase_region_paths() -> list[Path]:
    paths: list[Path] = []
    if settings.paraphase_medical_regions_path:
        paths.append(Path(settings.paraphase_medical_regions_path))
    paths.append(REPO_PARAPHASE_MEDICAL_REGIONS_PATH)
    deduped: list[Path] = []
    seen: set[str] = set()
    for path in paths:
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(path)
    return deduped


def _parse_paraphase_medical_regions(payload: Any) -> list[dict[str, Any]]:
    raw_regions = payload.get("regions") if isinstance(payload, dict) else payload
    if not isinstance(raw_regions, list):
        return []
    # What every region's field_descriptions starts from; a region's own entry wins.
    default_descriptions = _field_descriptions(
        payload.get("field_descriptions") if isinstance(payload, dict) else None
    )
    regions: list[dict[str, Any]] = []
    for raw_region in raw_regions:
        if not isinstance(raw_region, dict):
            continue
        region_id = str(raw_region.get("region_id") or raw_region.get("id") or "").strip()
        display_name = str(raw_region.get("display_name") or region_id).strip()
        if not region_id or not display_name:
            continue
        regions.append(
            {
                "region_id": region_id,
                "display_name": display_name,
                "genes": [str(item).upper() for item in raw_region.get("genes") or [] if item],
                "aliases": [str(item).lower() for item in raw_region.get("aliases") or [] if item],
                "summary": raw_region.get("summary"),
                "clinical_priority": int(raw_region.get("clinical_priority") or 999),
                "key_copy_number_fields": [
                    str(item) for item in raw_region.get("key_copy_number_fields") or [] if item
                ],
                "chromosome": str(raw_region.get("chromosome") or "autosome"),
                "expected_copy_number": _expected_copy_number_block(
                    raw_region.get("expected_copy_number")
                ),
                "key_read_fields": [
                    str(item) for item in raw_region.get("key_read_fields") or [] if item
                ],
                "key_haplotype_fields": [
                    str(item) for item in raw_region.get("key_haplotype_fields") or [] if item
                ],
                "key_extra_fields": [
                    str(item) for item in raw_region.get("key_extra_fields") or [] if item
                ],
                "field_descriptions": {
                    **default_descriptions,
                    **_field_descriptions(raw_region.get("field_descriptions")),
                },
                "clinical": _clinical_block(raw_region.get("clinical")),
                "status_rule": (
                    raw_region["clinical"].get("status_rule")
                    if isinstance(raw_region.get("clinical"), dict)
                    and isinstance(raw_region["clinical"].get("status_rule"), dict)
                    else None
                ),
                "allele_rule": _allele_rule(
                    raw_region["clinical"].get("allele_rule")
                    if isinstance(raw_region.get("clinical"), dict)
                    else None
                ),
                # The genes a couple is read on here (``couple_findings``); None: not read for a couple.
                "couple": raw_region.get("couple"),
                "notes": [str(item) for item in raw_region.get("notes") or [] if item],
                "disorders": [
                    {
                        "name": str(disorder.get("name") or ""),
                        "omim_url": disorder.get("omim_url"),
                    }
                    for disorder in raw_region.get("disorders") or []
                    if isinstance(disorder, dict) and disorder.get("name")
                ],
                "guide": _guide_sections(raw_region.get("guide")),
            }
        )
    return regions


@lru_cache(maxsize=1)
def load_paraphase_medical_regions() -> list[dict[str, Any]]:
    paths = _candidate_paraphase_region_paths()
    for path in paths:
        if not path.exists():
            continue
        raw_bytes = read_shipped_paraphase_catalogue(path)
        try:
            payload = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise _refuse_paraphase_catalogue(
                f"The Paraphase medical-regions catalogue {scrub_log(path)} is not valid UTF-8 JSON "
                f"({type(exc).__name__})."
            ) from exc
        regions = _parse_paraphase_medical_regions(payload)
        if not regions:
            raise _refuse_paraphase_catalogue(
                f"No medical region was read from the Paraphase catalogue {scrub_log(path)}."
            )
        return regions
    searched = ", ".join(scrub_log(path) for path in paths)
    raise _refuse_paraphase_catalogue(
        f"No Paraphase medical-regions catalogue was found (looked for {searched}; "
        f"expected SHA-256 {PARAPHASE_PINNED_REGIONS_SHA256}). {_PARAPHASE_CATALOGUE_REMEDY}"
    )


def _allele_rule(raw: Any) -> dict[str, Any] | None:
    """A region's rule on the per-allele labels Paraphase writes (RCCX's ``annotated_alleles``).

    A rule without a field, or without any normal label, is dropped: one that names no normal
    allele would put every call up for review, one without a field reads nothing."""
    if not isinstance(raw, dict):
        return None
    field = str(raw.get("field") or "").strip()

    def labels(key: str) -> list[str]:
        value = raw.get(key)
        if not isinstance(value, list):
            return []
        return [str(item) for item in value if isinstance(item, str) and item]

    normal, prefixes = labels("normal"), labels("normal_prefixes")
    if not field or not (normal or prefixes):
        return None
    alleles = raw.get("alleles")
    return {
        "field": field,
        "alleles": alleles if isinstance(alleles, int) and not isinstance(alleles, bool) and alleles > 0 else None,
        "phasing_field": str(raw.get("phasing_field") or "").strip() or None,
        "normal": normal,
        "normal_prefixes": prefixes,
    }


def _alleles_need_review(rule: dict[str, Any], payload: dict[str, Any]) -> bool:
    """Whether the per-allele labels of a call need a look: a label the rule does not name as a
    normal allele, another number of labels than the rule expects, labels that are not a list
    of text, or failed phasing. Labels that cannot be read never pass as normal."""
    if rule.get("phasing_field") and payload.get(rule["phasing_field"]) is not True:
        return True
    labels = payload.get(rule["field"])
    if not isinstance(labels, list) or not labels or not all(isinstance(label, str) for label in labels):
        return True
    if rule.get("alleles") is not None and len(labels) != rule["alleles"]:
        return True
    normal = set(rule.get("normal") or [])
    prefixes = tuple(rule.get("normal_prefixes") or [])
    return any(label not in normal and not (prefixes and label.startswith(prefixes)) for label in labels)


def _field_descriptions(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    return {str(key): str(value) for key, value in raw.items() if key and value}


def _guide_sections(raw: Any) -> list[dict[str, Any]]:
    """A region's reading guide: sections with a heading, and a text, terms or both. A
    section without a heading or without either, and a term without both parts, is
    dropped, so a malformed entry never shows as an empty heading."""
    if not isinstance(raw, list):
        return []
    sections: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        heading = str(item.get("heading") or "").strip()
        text = str(item.get("text") or "").strip() or None
        terms = [
            {"term": str(term["term"]).strip(), "text": str(term["text"]).strip()}
            for term in item.get("terms") or []
            if isinstance(term, dict)
            and str(term.get("term") or "").strip()
            and str(term.get("text") or "").strip()
        ]
        if heading and (text or terms):
            sections.append({"heading": heading, "text": text, "terms": terms})
    return sections


_CLINICAL_DISPLAY_KEYS = ("interpretation", "normal", "carrier", "pathogenic", "caveats")


def _clinical_block(raw: Any) -> dict[str, str] | None:
    if not isinstance(raw, dict):
        return None
    block = {key: str(raw[key]) for key in _CLINICAL_DISPLAY_KEYS if raw.get(key)}
    return block or None


def _condition_met(value: float, condition: dict[str, Any]) -> bool:
    if not math.isfinite(value):
        return False
    for op, target in condition.items():
        if isinstance(target, bool):
            return False
        try:
            bound = float(target)
        except (TypeError, ValueError):
            return False
        if not math.isfinite(bound):
            return False
        if op == "eq" and value != bound:
            return False
        if op == "lte" and not value <= bound:
            return False
        if op == "gte" and not value >= bound:
            return False
        if op == "lt" and not value < bound:
            return False
        if op == "gt" and not value > bound:
            return False
    return True


def _clinical_status(
    region: dict[str, Any] | None,
    copy_number_metrics: list[ParaphaseMetricOut],
    *,
    copy_number_signal: bool,
    fusion_count: int | None,
    payload: dict[str, Any],
) -> str | None:
    """The call's status by its region's rules. Where the region has an allele rule, a call
    whose alleles need a look reads ``review`` unless its copy number already calls it
    pathogenic or carrier: a damaging allele never reads normal, nor goes without a status."""
    status = _copy_number_status(
        region, copy_number_metrics, copy_number_signal=copy_number_signal, fusion_count=fusion_count
    )
    allele_rule = region.get("allele_rule") if region else None
    if allele_rule and status not in {"pathogenic", "carrier"} and _alleles_need_review(allele_rule, payload):
        return "review"
    return status


def _copy_number_status(
    region: dict[str, Any] | None,
    copy_number_metrics: list[ParaphaseMetricOut],
    *,
    copy_number_signal: bool,
    fusion_count: int | None,
) -> str | None:
    if region is None:
        return None
    rule = region.get("status_rule")
    if isinstance(rule, dict) and rule.get("field"):
        metric = next((item for item in copy_number_metrics if item.key == rule["field"]), None)
        if metric is None or metric.value is None:
            return "no_call"
        for status in ("pathogenic", "carrier", "normal"):
            condition = rule.get(status)
            if isinstance(condition, dict) and _condition_met(metric.value, condition):
                return status
        return "review"
    # Allele-dependent loci (no automatic call): surface anything non-baseline for review.
    if region.get("clinical"):
        if copy_number_signal or (fusion_count or 0) > 0:
            return "review"
        expected_fields = set(region.get("expected_copy_number") or {})
        metrics_by_key = {metric.key: metric.value for metric in copy_number_metrics}
        if any(metrics_by_key.get(field) is None for field in expected_fields):
            return "no_call"
        return "none"
    return None


def _paraphase_region_for_gene(gene_symbol: str) -> dict[str, Any] | None:
    """The catalogue region of a Paraphase result, by Paraphase's key for it. A region's aliases
    are Paraphase's keys and are read first: its genes can name a gene Paraphase also gives a
    result of its own (TNXB, in the RCCX module and in ``tnxb``)."""
    gene_key = str(gene_symbol or "").strip().lower()
    if not gene_key:
        return None
    regions = load_paraphase_medical_regions()
    for region in regions:
        if gene_key in set(region.get("aliases") or []):
            return region
    for region in regions:
        if gene_key in {str(gene).lower() for gene in region.get("genes") or []}:
            return region
    return None


def _answers_region(region: dict[str, Any] | None, result: ParaphaseSampleResultOut) -> bool:
    """Whether a result answers its region: any status but a no-call does. A region with an allele
    rule (RCCX) reads ``review`` when its labels are missing, also where Paraphase gave nothing there
    at all: without a label only the copy number can answer."""
    allele_rule = region.get("allele_rule") if region else None
    if allele_rule and allele_rule["field"] not in {field.key for field in result.extra_fields}:
        status = _copy_number_status(
            region,
            result.copy_number_metrics,
            copy_number_signal=result.copy_number_signal,
            fusion_count=result.fusion_count,
        )
        return status != "no_call"
    return result.clinical_status != "no_call"


def paraphase_catalogue_loci() -> list[CatalogueLocus]:
    """The regions of the catalogue, each of which a family's Paraphase results should answer."""
    return [
        CatalogueLocus(
            locus_id=region["region_id"],
            name=region["display_name"],
            genes=tuple(region["genes"]),
            disease=", ".join(disorder["name"] for disorder in region["disorders"]),
        )
        for region in load_paraphase_medical_regions()
    ]


def _region_out_payload(region: dict[str, Any]) -> dict[str, Any]:
    return {
        "region_id": region["region_id"],
        "display_name": region["display_name"],
        "genes": region.get("genes") or [],
        "summary": region.get("summary"),
        "clinical": region.get("clinical"),
        "clinical_priority": region.get("clinical_priority") or 999,
        "key_copy_number_fields": region.get("key_copy_number_fields") or [],
        "key_read_fields": region.get("key_read_fields") or [],
        "key_haplotype_fields": region.get("key_haplotype_fields") or [],
        "key_extra_fields": region.get("key_extra_fields") or [],
        "field_descriptions": region.get("field_descriptions") or {},
        "notes": region.get("notes") or [],
        "disorders": region.get("disorders") or [],
        "guide": region.get("guide") or [],
    }


def _humanize_key(key: str) -> str:
    if key in PARAPHASE_FIELD_LABELS:
        return PARAPHASE_FIELD_LABELS[key]
    return key.replace("_", " ").replace(" cn", " CN").title()


def _numeric_value(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value)
        except ValueError:
            return None
    else:
        return None
    return number if math.isfinite(number) else None


def _metric(key: str, value: Any) -> ParaphaseMetricOut:
    return ParaphaseMetricOut(key=key, label=_humanize_key(key), value=_numeric_value(value))


def _phase_region_chromosome(phase_region: Any) -> str | None:
    """``X``, ``Y`` or ``autosome`` from Paraphase's ``38:chrX:155376507-155386059``."""
    for part in str(phase_region or "").split(":"):
        token = part.strip().lower().removeprefix("chr")
        if token in {"x", "y"}:
            return token.upper()
        if token.isdigit() and part.strip().lower().startswith("chr"):
            return "autosome"
    return None


def _normalized_sex(value: Any) -> str | None:
    sex = str(value or "").strip().lower()
    if sex in {"male", "m", "1", "xy"}:
        return "male"
    if sex in {"female", "f", "2", "xx"}:
        return "female"
    return None


def _chromosome_copies(chromosome: str, sex: str | None) -> int | None:
    """How many copies of the region a normal person carries.

    Two for an autosome; on chrX two for a female and one for a male, so a normal male
    is not read as a heterozygous loss; on chrY one for a male and none for a female.
    None when the sex is unknown on a sex chromosome: the expectation cannot be
    chosen, and the caller must not call the value normal."""
    if chromosome == "X":
        return {"male": 1, "female": 2}.get(sex or "")
    if chromosome == "Y":
        return {"male": 1, "female": 0}.get(sex or "")
    return 2


def _per_copy_expectation(key: str, region: dict[str, Any] | None) -> tuple[float, float] | None:
    """The normal copy-number range per chromosome copy for one metric, or None when the
    field has no expectation (``highest_total_cn``, exploratory regions' paralog totals)."""
    if region is not None:
        per_copy: tuple[float, float] | None = (region.get("expected_copy_number") or {}).get(key)
        return per_copy
    if key in {"smn_del78_cn", "smn2_del78_cn"}:
        return (0.0, 0.0)
    if key == "gene_cn":
        # The functional gene's own copies; a paralog family's total has no fixed norm.
        return (1.0, 1.0)
    return None


def _copy_number_is_signal(
    metric: ParaphaseMetricOut,
    *,
    region: dict[str, Any] | None = None,
    copies: int | None = 2,
) -> bool:
    """True when a called copy number lies outside the normal range for this region
    and this sample's sex. A no-call is not a change (the clinical status reports it),
    and a field without an expectation is never one."""
    if metric.value is None:
        return False
    per_copy = _per_copy_expectation(metric.key, region)
    if per_copy is None:
        return False
    if copies is None:
        # Unknown sex on a sex chromosome: no normal value to compare with.
        return True
    return not per_copy[0] * copies <= metric.value <= per_copy[1] * copies


def _extract_copy_number_metrics(payload: dict[str, Any], row: dict[str, Any]) -> list[ParaphaseMetricOut]:
    metrics: list[ParaphaseMetricOut] = []
    seen: set[str] = set()
    for key in ("total_cn", "gene_cn", "highest_total_cn"):
        value = row.get(key)
        if value is None and key not in payload:
            continue
        metrics.append(_metric(key, value if value is not None else payload.get(key)))
        seen.add(key)
    for key, value in payload.items():
        if key in seen:
            continue
        if key.endswith("_cn"):
            metrics.append(_metric(key, value))
    return metrics


def _extract_read_metrics(payload: dict[str, Any]) -> list[ParaphaseMetricOut]:
    return [
        _metric(key, value)
        for key, value in payload.items()
        if key.endswith("_read_number")
    ]


def _haplotype_names(value: Any) -> list[str]:
    if isinstance(value, dict):
        return [str(item) for item in value.values()]
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value]
    return []


def _extract_haplotype_groups(payload: dict[str, Any]) -> list[ParaphaseHaplotypeGroupOut]:
    groups: list[ParaphaseHaplotypeGroupOut] = []
    for key, value in payload.items():
        if not key.endswith("_haplotypes") and key not in {"final_haplotypes", "assembled_haplotypes"}:
            continue
        haplotypes = _haplotype_names(value)
        if not haplotypes:
            continue
        groups.append(
            ParaphaseHaplotypeGroupOut(
                key=key,
                label=_humanize_key(key),
                count=len(haplotypes),
                haplotypes=haplotypes,
            )
        )
    return groups


_PARAPHASE_EXTRA_EXCLUDED_KEYS = {
    "total_cn",
    "gene_cn",
    "highest_total_cn",
    "sample_sex",
    "phase_region",
    "region_depth",
    "genome_depth",
    "final_haplotypes",
    "assembled_haplotypes",
    "two_copy_haplotypes",
    "sites_for_phasing",
    "heterozygous_sites",
    "fusions_called",
}


def _json_safe_extra_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _json_safe_extra_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe_extra_value(item) for item in value]
    return value


def _extract_extra_fields(
    payload: dict[str, Any],
    region_info: dict[str, Any] | None,
) -> list[ParaphaseExtraFieldOut]:
    if region_info is None:
        return []
    field_descriptions = region_info.get("field_descriptions") or {}
    configured_keys = [str(key) for key in region_info.get("key_extra_fields") or [] if key]
    payload_keys = [
        key
        for key in payload
        if key not in _PARAPHASE_EXTRA_EXCLUDED_KEYS
        and not key.endswith("_cn")
        and not key.endswith("_read_number")
        and not key.endswith("_haplotypes")
    ]
    ordered_keys = [
        *[key for key in configured_keys if key in payload],
        *sorted(key for key in payload_keys if key not in set(configured_keys)),
    ]
    fields: list[ParaphaseExtraFieldOut] = []
    for key in ordered_keys:
        value = payload.get(key)
        if value in (None, "", [], {}):
            continue
        fields.append(
            ParaphaseExtraFieldOut(
                key=key,
                label=_humanize_key(key),
                value=_json_safe_extra_value(value),
                description=field_descriptions.get(key),
            )
        )
    return fields


async def get_family_paraphase_table_response(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    count_only: bool = False,
) -> FamilyParaphaseTableOut:
    sample_ids = list(context.sample_uuid_to_name)
    samples = [
        FamilyMemberOut.model_validate(
            {
                "sample_id": row["sample_id"],
                "role": row.get("role", "sibling"),
                "affected": is_affected(row.get("clinical_status")),
                "sex": row.get("sex", "und"),
            }
        )
        for row in context.sample_rows
    ]
    if not sample_ids:
        return FamilyParaphaseTableOut(samples=samples, genes=[])

    if count_only:
        # Presence check only: count distinct genes without building per-gene
        # results or the per-sample payload the full response serializes.
        count_result = await session.execute(
            text(
                """
                SELECT count(DISTINCT gene_symbol) AS genes_count
                FROM sample_paraphase_results
                WHERE family_id = CAST(:family_id AS uuid)
                  AND sample_id IN :sample_ids
                """
            ).bindparams(uuid_list_bindparam("sample_ids")),
            {"family_id": context.family_uuid, "sample_ids": uuid_values(sample_ids)},
        )
        return FamilyParaphaseTableOut(genes_count=int(count_result.scalar() or 0))

    result = await session.execute(
        text(
            """
            SELECT
                sample_id::text AS sample_uuid,
                gene_symbol,
                total_cn,
                gene_cn,
                highest_total_cn,
                sample_sex,
                phase_region,
                region_depth,
                genome_depth,
                payload,
                uploaded_at
            FROM sample_paraphase_results
            WHERE family_id = CAST(:family_id AS uuid)
              AND sample_id IN :sample_ids
            ORDER BY lower(gene_symbol), sample_id
            """
        ).bindparams(uuid_list_bindparam("sample_ids")),
        {
            "family_id": context.family_uuid,
            "sample_ids": uuid_values(sample_ids),
        },
    )
    rows = [dict(row) for row in result.mappings().all()]
    member_meta: dict[str, dict[str, Any]] = {
        row["sample_uuid"]: {
            "role": row.get("role"),
            "affected": is_affected(row.get("clinical_status")),
            "sex": row.get("sex"),
        }
        for row in context.sample_rows
    }

    grouped: dict[str, dict[str, Any]] = {}
    for row in rows:
        gene_symbol = str(row.get("gene_symbol") or "Unknown")
        region_info = _paraphase_region_for_gene(gene_symbol)
        gene = grouped.setdefault(
            gene_symbol,
            {
                "gene_symbol": gene_symbol,
                "is_medically_relevant": region_info is not None,
                "region_info": _region_out_payload(region_info) if region_info else None,
                "max_total_cn": None,
                "max_gene_cn": None,
                "max_highest_total_cn": None,
                "has_copy_number_signal": False,
                "samples": {},
            },
        )
        # Paraphase's result as stored, with a Paraphase 4 result's region-specific fields beside
        # its top-level ones; the import refused a result in neither layout.
        payload = paraphase_result_fields(dict_or_empty(row.get("payload")))
        region_depth = dict_or_empty(row.get("region_depth"))
        sample_uuid = row["sample_uuid"]
        sample_name = context.sample_uuid_to_name.get(sample_uuid, sample_uuid)
        meta = member_meta.get(sample_uuid, {})
        copy_number_metrics = _extract_copy_number_metrics(payload, row)
        read_metrics = _extract_read_metrics(payload)
        haplotype_groups = _extract_haplotype_groups(payload)
        extra_fields = _extract_extra_fields(payload, region_info)
        chromosome = _phase_region_chromosome(row.get("phase_region")) or (
            region_info.get("chromosome") if region_info else "autosome"
        )
        # Paraphase's own sex call reads this sample's data; the pedigree is the fallback.
        sex = _normalized_sex(row.get("sample_sex")) or _normalized_sex(meta.get("sex"))
        copies = _chromosome_copies(str(chromosome or "autosome"), sex)
        copy_number_signal = any(
            _copy_number_is_signal(metric, region=region_info, copies=copies)
            for metric in copy_number_metrics
        )
        clinical_status = _clinical_status(
            region_info,
            copy_number_metrics,
            copy_number_signal=copy_number_signal,
            fusion_count=_optional_count(payload.get("fusions_called")),
            payload=payload,
        )
        sample_result = ParaphaseSampleResultOut(
            sample=sample_name,
            role=meta.get("role"),
            affected=meta.get("affected"),
            sex=meta.get("sex"),
            clinical_status=clinical_status,
            total_cn=row.get("total_cn"),
            gene_cn=row.get("gene_cn"),
            highest_total_cn=row.get("highest_total_cn"),
            sample_sex=row.get("sample_sex"),
            phase_region=row.get("phase_region"),
            region_depth=region_depth,
            genome_depth=row.get("genome_depth"),
            final_haplotype_count=_count_items(payload.get("final_haplotypes")),
            assembled_haplotype_count=_count_items(payload.get("assembled_haplotypes")),
            variant_site_count=_count_items(payload.get("sites_for_phasing")),
            heterozygous_site_count=_count_items(payload.get("heterozygous_sites")),
            fusion_count=_optional_count(payload.get("fusions_called")),
            copy_number_signal=copy_number_signal,
            copy_number_metrics=copy_number_metrics,
            read_metrics=read_metrics,
            haplotype_groups=haplotype_groups,
            extra_fields=extra_fields,
            uploaded_at=row.get("uploaded_at"),
        )
        gene["samples"][sample_name] = sample_result
        gene["max_total_cn"] = _max_optional([gene["max_total_cn"], sample_result.total_cn])
        gene["max_gene_cn"] = _max_optional([gene["max_gene_cn"], sample_result.gene_cn])
        gene["max_highest_total_cn"] = _max_optional(
            [gene["max_highest_total_cn"], sample_result.highest_total_cn]
        )
        gene["has_copy_number_signal"] = bool(
            gene["has_copy_number_signal"] or sample_result.copy_number_signal
        )

    genes = [ParaphaseGeneResultOut(**row) for row in grouped.values()]
    genes.sort(
        key=lambda row: (
            not row.is_medically_relevant,
            row.region_info.clinical_priority if row.region_info else 999,
            row.max_total_cn is None and row.max_gene_cn is None,
            row.gene_symbol.lower(),
        )
    )
    return FamilyParaphaseTableOut(
        samples=samples,
        genes=genes,
        genes_count=len(genes),
        unanswered=unanswered_loci(
            context,
            paraphase_catalogue_loci(),
            (
                MemberCall(
                    sample,
                    gene.region_info.region_id if gene.region_info else None,
                    answers=_answers_region(_paraphase_region_for_gene(gene.gene_symbol), result),
                )
                for gene in genes
                for sample, result in gene.samples.items()
            ),
            stored_as=("paraphase", "paraphase"),
        ),
    )
