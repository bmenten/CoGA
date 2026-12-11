"""Loosely typed stored values read back: a JSON object or array already decoded (a JSONB
column, which the driver decodes, or a parsed file), and a whole number written as text, an int
or a float; and the text, times and whole numbers the signed record freezes.

Shared by the services that read them (mitochondrial, repeat and Paraphase analyses, reference
and panel metadata, the annotation manifest, raw import files, family-package jobs, the signed
record's sections).
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any


def dict_or_empty(value: Any) -> dict[str, Any]:
    """``value`` when it is a dict (a JSON object already read: a JSONB column the driver decodes,
    or a parsed file), else an empty one."""
    return value if isinstance(value, dict) else {}


def list_or_empty(value: Any) -> list[Any]:
    """``value`` when it is a list (a JSON array already read), else an empty one."""
    return value if isinstance(value, list) else []


def int_or_none(value: Any) -> int | None:
    """A whole number: an int, or text or a float read as one (``"3"``, ``"3.7"`` and ``3.7``
    are 3). None for None, ``""`` and anything that reads as no number, an infinity
    (``"inf"``, ``"1e400"``, ``float("inf")``) and NaN included: no whole number is one, and
    ``int`` raises ``OverflowError`` on it, not ``ValueError``."""
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        try:
            return int(float(value))
        except (TypeError, ValueError, OverflowError):
            return None


def text_or_none(value: Any) -> str | None:
    """A value as text without surrounding whitespace: None for None and for blank text."""
    text_value = str(value).strip() if value is not None else ""
    return text_value or None


def iso_or_text(value: Any) -> str | None:
    """A datetime as ISO 8601 text; any other value as :func:`text_or_none` reads it."""
    if isinstance(value, datetime):
        return value.isoformat()
    return text_or_none(value)


def strict_int_or_none(value: Any) -> int | None:
    """A whole number, or None: a bool, no number and an infinity (``int`` raises
    ``OverflowError`` on one) are none.

    Stricter than :func:`int_or_none`: text is read only as ``int`` reads it (``"3.7"`` is
    None, not 3), and a bool is None, not 0 or 1."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def unique_strings(values: Any) -> list[str]:
    """Deduplicated non-blank stripped strings in first-seen order.

    Accepts ``None``, any iterable (excluding ``str``/``bytes``, which are treated as a
    single item), or a single scalar value.
    """
    if values is None:
        return []
    if isinstance(values, (str, bytes)) or not isinstance(values, Iterable):
        source: Iterable[Any] = [values]
    else:
        source = values
    result: list[str] = []
    seen: set[str] = set()
    for value in source:
        if value is None:
            continue
        item = str(value).strip()
        if not item or item in seen:
            continue
        seen.add(item)
        result.append(item)
    return result
