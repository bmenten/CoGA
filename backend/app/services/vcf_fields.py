"""A VCF record's INFO column, and a sample's column read by the record's FORMAT keys.

One parser of each, for every reader that splits a record itself: the TRGT repeat calls
(``repeat_expansion_pg``), the structural-variant uploads (``structural_variant_ingest``), the
small-variant uploads and per-sample callsets (``variant_upload_service``,
``per_sample_small_variants``) and the family-package readers (``family_package_variants``,
``family_package_apcad``). And ``field_int`` and ``field_float``, a whole or a finite number from such a field's
text, for those readers and the VEP table parser (``annotation_table_parser``).
"""

from __future__ import annotations

import math
from typing import Any


def field_int(value: Any) -> int | None:
    """A value read as a whole number, the one reading of every file and stored value CoGA
    reads: its text, tolerating a decimal (``"12.0"`` and ``"12.7"`` are 12, as are 12.0 and
    12.7) and surrounding spaces; bytes read as their UTF-8 text (``b"1.5"`` is 1). None for a
    missing value (``None``, ``""``, ``"."``), for a bool (a flag is no number), and for one
    that reads as no finite number (``"junk"``, ``"inf"``, ``"nan"``), so that a malformed record
    is skipped rather than ending the whole read."""
    if type(value) is int:
        # A whole number already (a bool's type is bool): its own reading.
        return value
    if isinstance(value, bool):
        return None
    if isinstance(value, (bytes, bytearray)):
        try:
            value = bytes(value).decode("utf-8")
        except UnicodeDecodeError:
            return None
    text = "" if value is None else str(value).strip()
    if text in {"", "."}:
        return None
    try:
        return int(text)
    except ValueError:
        try:
            return int(float(text))
        except (ValueError, OverflowError):
            return None


def field_float(value: Any) -> float | None:
    """A value read as a finite number, the one reading of every file and stored value CoGA
    reads: its text, with surrounding spaces. None for a missing value (``None``, ``""``,
    ``"."``) and for one that reads as no finite number (``"junk"``, ``"inf"``, ``"nan"``), so
    that a malformed record is skipped rather than ending the whole read."""
    text = "" if value is None else str(value).strip()
    if text in {"", "."}:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


# What ``parse_info`` gives a flag, an INFO item without a value.
INFO_FLAG = "true"


def parse_info(info_field: str) -> dict[str, str]:
    """The INFO column as key -> value: each ``KEY=VALUE`` item, split at its first ``=``, and
    each flag (an item without ``=``) as ``INFO_FLAG``.

    An empty item, and a missing INFO (``""`` or ``"."``), give nothing. A key given twice
    keeps its last value, and a flag never takes the place of a value.
    """
    info: dict[str, str] = {}
    if not info_field or info_field == ".":
        return info
    for item in info_field.split(";"):
        key, separator, value = item.partition("=")
        if separator:
            info[key] = value
        elif item:
            info.setdefault(item, INFO_FLAG)
    return info


def info_rsid(info: dict[str, str]) -> str | None:
    """The rsID a record's INFO names (``RS``, else ``dbSNP``). None without one: a flag says
    that dbSNP lists the variant, not under which name."""
    return next((info[key] for key in ("RS", "dbSNP") if info.get(key, "") not in ("", INFO_FLAG)), None)


def parse_format(format_field: str, sample_field: str) -> dict[str, str]:
    """A sample's column as FORMAT key -> value, the two split at ``:`` and paired in order.

    A sample field may carry fewer values than the FORMAT keys (trailing fields dropped, as
    VCF allows): the keys without a value are left out, never paired with another key's value.
    An empty field splits into one empty item, so an empty sample field gives the first key
    the value ``""`` (``{"GT": ""}`` for ``GT:DP``).
    """
    return dict(zip(format_field.split(":"), sample_field.split(":")))
