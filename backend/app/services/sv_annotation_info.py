"""What a structural variant's annotation says, read from its INFO payloads: its phenotypes,
modes of inheritance, GenCC support, region flags, frequencies and pLI.

The SV page shows these (``_structural_annotation_extra``), and the SV search filters and ranks
on them. The search reads them from columns of ``SV/entries`` that the writer fills from the
annotation when it stores the SV (``sv_annotation_filter_values``), so a search filters in SQL
and decodes the annotation JSON of the page's SVs alone:

* a phenotype, HPO or mode-of-inheritance filter keeps an SV whose terms of those keys hold
  every term of the filter, in any capitals (``phenotypeText``, ``hpoText``, ``moiText``: the
  terms joined and case-folded);
* the GenCC support filter, one whose GenCC support holds its text (``genccSupportText``);
* the region-flag filter, one that carries one of its flags (``regionFlags``, case-folded);
* the control frequency filter leaves out an SV whose control frequency is above it
  (``controlAf``), the population frequency filter one whose highest frequency of the
  population and control keys is (``maxPopulationAf``), and the pLI filter keeps one with a pLI
  of at least its value (``pli``, the highest the annotation states);
* the ranking scores the control frequency and the population frequency the page shows
  (``controlAf``, ``populationAf``).
"""

from __future__ import annotations

import re
from typing import Any

from .clickhouse_variant_records import StructuralVariantRecord, _casefold, _coerce_float
from .segment_calls import segment_call_extra
from .vcf_fields import field_int

_STRUCTURAL_REGION_FLAG_KEYS = (
    "UTR",
    "CDS",
    "ORegAnno",
    "TRE",
    "Centromeric",
    "Pericentromeric",
    "Telomeric",
    "Segdup",
    "Repeat",
    "Gap",
    "Homopolymer",
    "HiConf",
)


def _split_info_terms(value: Any) -> list[str]:
    if value in (None, "", "."):
        return []
    if isinstance(value, (list, tuple)):
        terms: list[str] = []
        for item in value:
            terms.extend(_split_info_terms(item))
        return terms
    return [
        item.strip()
        for item in re.split(r"[,|]+", str(value))
        if item.strip() and item.strip() != "."
    ]


def _first_float_from_info(value: Any) -> float | None:
    parsed = _coerce_float(value)
    if parsed is not None:
        return parsed
    for term in _split_info_terms(value):
        parsed = _coerce_float(term)
        if parsed is not None:
            return parsed
    return None


def _structural_info_payloads(record: StructuralVariantRecord) -> list[dict[str, Any]]:
    payloads: list[dict[str, Any]] = []
    for annotation in record.annotations:
        info = annotation.get("info")
        if isinstance(info, dict):
            payloads.append(info)
        else:
            payloads.append(annotation)
    return payloads


def _structural_info_value(record: StructuralVariantRecord, *keys: str) -> Any:
    for info in _structural_info_payloads(record):
        for key in keys:
            if key in info and info[key] not in (None, "", "."):
                return info[key]
    return None


def _structural_info_terms(record: StructuralVariantRecord, *keys: str) -> list[str]:
    terms: list[str] = []
    seen: set[str] = set()
    for info in _structural_info_payloads(record):
        for key in keys:
            for term in _split_info_terms(info.get(key)):
                folded = _casefold(term)
                if folded in seen:
                    continue
                seen.add(folded)
                terms.append(term)
    return terms


def _structural_info_text(record: StructuralVariantRecord, *keys: str) -> str | None:
    terms = _structural_info_terms(record, *keys)
    if terms:
        return ", ".join(terms)
    value = _structural_info_value(record, *keys)
    text_value = str(value or "").strip()
    return text_value or None


def _structural_info_float(record: StructuralVariantRecord, *keys: str) -> float | None:
    for info in _structural_info_payloads(record):
        for key in keys:
            parsed = _first_float_from_info(info.get(key))
            if parsed is not None:
                return parsed
    return None


def _structural_pli(record: StructuralVariantRecord) -> float | None:
    values = [
        parsed
        for parsed in (
            _first_float_from_info(term)
            for term in _structural_info_terms(record, "pLI", "pli", "gene_pli")
        )
        if parsed is not None
    ]
    return max(values) if values else None


def _structural_region_flags(record: StructuralVariantRecord) -> list[str]:
    flags: list[str] = []
    for key in _STRUCTURAL_REGION_FLAG_KEYS:
        value = _structural_info_value(record, key)
        if value in (None, "", ".", "0"):
            continue
        if isinstance(value, str) and _casefold(value) in {"false", "no", "n"}:
            continue
        flags.append(key)
    return flags


def _structural_population_frequencies(record: StructuralVariantRecord) -> dict[str, float]:
    result: dict[str, float] = {}
    for key in (
        "Allele_Freq_ALL_Control",
        "Allele_Freq_ALL",
        "Pop_Freq_ALL",
        "q",
        "Allele_Freq_AFR",
        "Allele_Freq_AMR",
        "Allele_Freq_EAS",
        "Allele_Freq_EUR",
        "Allele_Freq_SAS",
        "Pop_Freq_AFR",
        "Pop_Freq_AMR",
        "Pop_Freq_EAS",
        "Pop_Freq_EUR",
        "Pop_Freq_SAS",
    ):
        parsed = _structural_info_float(record, key)
        if parsed is not None:
            result[key] = parsed
    return result


def _structural_annotation_extra(
    record: StructuralVariantRecord, *, track_mode: bool = False
) -> dict[str, Any]:
    # The genome SV track draws one rectangle per variant from chr/start/end/type and
    # the per-sample genotype; it never reads annotation_extra or population_frequencies.
    # Parsing the (often multi-KB) per-variant annotation JSON for tens of thousands of
    # SVs is what made the track payload ~182 MB / 8.7s per member, so skip it entirely.
    if track_mode:
        return {}
    population_frequencies = _structural_population_frequencies(record)
    region_flags = _structural_region_flags(record)
    read_depths = {
        key: value
        for key, value in {
            "query_ref_reads": field_int(_structural_info_value(record, "Ref_Reads")),
            "query_total_reads": field_int(_structural_info_value(record, "Total_Reads")),
            "maternal_ref_reads": field_int(_structural_info_value(record, "Maternal_Ref_Reads")),
            "maternal_total_reads": field_int(_structural_info_value(record, "Maternal_Total_Reads")),
            "paternal_ref_reads": field_int(_structural_info_value(record, "Paternal_Ref_Reads")),
            "paternal_total_reads": field_int(_structural_info_value(record, "Paternal_Total_Reads")),
        }.items()
        if value is not None
    }
    genotype_counts = {
        key: value
        for key, value in {
            "hom_ref": field_int(_structural_info_value(record, "GT_homWT")),
            "het": field_int(_structural_info_value(record, "GT_het")),
            "hom_alt": field_int(_structural_info_value(record, "GT_homVAR")),
        }.items()
        if value is not None
    }
    return {
        key: value
        for key, value in {
            "control_support": _structural_info_text(record, "Control_support"),
            "omim_phenotype": _structural_info_text(record, "OMIM_phenotype"),
            "omim_moi": _structural_info_text(record, "OMIM_MOI"),
            "gencc_phenotype": _structural_info_text(record, "GENCC_phenotype"),
            "gencc_support": _structural_info_text(record, "GENCC_support"),
            "gencc_moi": _structural_info_text(record, "GENCC_MOI"),
            "hpo_terms": _structural_info_text(record, "HPO_terms"),
            "pli": _structural_pli(record),
            "region_flags": region_flags,
            "control_af": population_frequencies.get("Allele_Freq_ALL_Control"),
            "population_af": population_frequencies.get("Allele_Freq_ALL")
            or population_frequencies.get("Pop_Freq_ALL")
            or population_frequencies.get("q"),
            "population_frequencies": population_frequencies,
            "genotype_counts": genotype_counts,
            "read_depths": read_depths,
            "hwe": _structural_info_text(record, "HWE"),
            # A WisecondorX or QDNAseq call's segments and bounds (``segment_calls``).
            **segment_call_extra(record.annotations),
        }.items()
        if value not in (None, "", [], {})
    }


# The columns of ``SV/entries`` the SV search's annotation filters and ranking read, in the
# order ``sv_annotation_filter_values`` gives their values.
SV_ANNOTATION_FILTER_COLUMNS: tuple[str, ...] = (
    "phenotypeText",
    "hpoText",
    "moiText",
    "genccSupportText",
    "regionFlags",
    "controlAf",
    "populationAf",
    "maxPopulationAf",
    "pli",
)

# The keys whose highest frequency the population frequency filter compares.
_MAX_POPULATION_AF_KEYS = ("Allele_Freq_ALL", "Pop_Freq_ALL", "q", "Allele_Freq_ALL_Control")


def _folded_terms(record: StructuralVariantRecord, *keys: str) -> str:
    """The terms of ``keys``, each key's once, joined and case-folded: the text a filter's
    terms are looked for in."""
    return _casefold(" ".join(term for key in keys for term in _structural_info_terms(record, key)))


def sv_annotation_filter_values(record: StructuralVariantRecord) -> tuple[Any, ...]:
    """The values of ``SV_ANNOTATION_FILTER_COLUMNS`` for ``record``, from its annotation."""
    frequencies = _structural_population_frequencies(record)
    population_values = [
        value for value in (_structural_info_float(record, key) for key in _MAX_POPULATION_AF_KEYS) if value is not None
    ]
    return (
        _folded_terms(record, "OMIM_phenotype", "GENCC_phenotype"),
        _folded_terms(record, "HPO_terms"),
        _folded_terms(record, "OMIM_MOI", "GENCC_MOI"),
        _casefold(_structural_info_text(record, "GENCC_support")),
        [_casefold(flag) for flag in _structural_region_flags(record)],
        frequencies.get("Allele_Freq_ALL_Control"),
        frequencies.get("Allele_Freq_ALL") or frequencies.get("Pop_Freq_ALL") or frequencies.get("q"),
        max(population_values) if population_values else None,
        _structural_pli(record),
    )
