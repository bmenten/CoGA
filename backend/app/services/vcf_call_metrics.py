"""The caller metrics CoGA keeps with a call of a per-sample VCF.

A VCF that holds one sample describes that sample's call in its record: the record's QUAL,
FILTER and INFO are the call's own. For such a file the upload keeps the FILTER values and
a fixed set of caller metrics with each call (``calls.filters`` and ``calls.metrics``), so
an analysis of a callset stored one file per sample (the cfDNA and paternal files of a
monogenic NIPT) can apply the caller's own quality measures. A multi-sample VCF's QUAL,
FILTER and INFO describe the site, not one call, and are not copied to its calls: a call that
keeps no FILTER value is read by its site's. A multi-sample VCF read for one of its samples (a
member's column of a family's chrM VCF) keeps the record's FILTER and QUAL with that sample's
call: its site then joins the FILTER values of several files, which are no one call's. So does a
call of one read whole, once another file's calls join its row (``small_variant_entry_rewrite``).

Mutect2 tumour-only calls have no QUAL: their quality is TLOD. VarDict calls have a QUAL
and their own strand-bias and repeat metrics. The names are the callers' own INFO keys.
"""

from __future__ import annotations

from typing import Final, Sequence

from .vcf_fields import field_float

# The FILTER values of a call that passed its caller's filters: PASS, and "." or nothing,
# which say no filter was applied. Every other value names a filter the call failed.
PASSING_FILTER_VALUES: Final[tuple[str, ...]] = ("", ".", "PASS")

# INFO keys kept under their own name, with one value per record or per ALT allele (the
# first ALT's value is kept: CoGA stores the first ALT's depth as the call's alt reads).
_SINGLE_VALUE_KEYS: tuple[str, ...] = (
    # Mutect2
    "TLOD",
    "FS",
    "SOR",
    "MQ",
    "ECNT",
    "GERMQ",
    "POPAF",
    "MPOS",
    "ROQ",
    "SEQQ",
    "STRANDQ",
    "STRQ",
    "CONTQ",
    # VarDict
    "SBF",
    "NM",
    "MSI",
    "MSILEN",
    "VD",
)
# INFO keys with one value per allele, the reference first (VCF Number=R): the first ALT's
# value is kept under the key, the reference's under ``<key>_REF``.
_PER_ALLELE_KEYS: tuple[str, ...] = ("MMQ", "MBQ", "MFRL", "RPA")


def single_sample_call_metrics(info_field: str, qual: str | None) -> dict[str, float]:
    """The caller metrics of the one call of a per-sample VCF record.

    ``info_field`` is the record's raw INFO column, ``qual`` its QUAL column. QUAL is kept
    as ``QUAL`` when the record has one; the INFO flag ``STR`` (Mutect2: the variant is a
    short tandem repeat) as ``STR`` = 1, and the repeat unit ``RU`` as its length
    ``RU_LEN``. A value that is missing or not a number is left out.
    """
    metrics: dict[str, float] = {}
    record_qual = field_float(qual)
    if record_qual is not None:
        metrics["QUAL"] = record_qual
    if not info_field or info_field == ".":
        return metrics
    for item in info_field.split(";"):
        if not item:
            continue
        key, separator, raw = item.partition("=")
        if not separator:
            if key == "STR":
                metrics["STR"] = 1.0
            continue
        values = raw.split(",")
        if key in _SINGLE_VALUE_KEYS:
            number = field_float(values[0])
            if number is not None:
                metrics[key] = number
        elif key in _PER_ALLELE_KEYS:
            reference = field_float(values[0])
            alternate = field_float(values[1]) if len(values) > 1 else None
            if reference is not None:
                metrics[f"{key}_REF"] = reference
            if alternate is not None:
                metrics[key] = alternate
        elif key == "RU" and raw not in ("", "."):
            metrics["RU_LEN"] = float(len(raw))
    return metrics


def record_filter_values(filter_field: str) -> list[str]:
    """The FILTER values of a record ("PASS" kept as is); [] when FILTER is missing."""
    if filter_field in ("", "."):
        return []
    return [value for value in filter_field.split(";") if value]


def single_sample_call_filters(filter_field: str) -> list[str]:
    """The FILTER values kept with the call of a VCF read for one sample. A missing FILTER is
    kept as ``.``: the call states that no filter was applied, where a call of a multi-sample VCF
    states nothing."""
    return record_filter_values(filter_field) or ["."]


def failed_call_filters(own: Sequence[str], site: Sequence[str]) -> list[str]:
    """The filters a call failed, each once: those of its ``own`` FILTER, or its ``site``'s where
    the call keeps none (a multi-sample VCF's). A site keeps a record's FILTER whole
    (``QD2;FS60``), a call its values."""
    names = (name for value in own or site for name in record_filter_values(value))
    return list(dict.fromkeys(name for name in names if name not in PASSING_FILTER_VALUES))
