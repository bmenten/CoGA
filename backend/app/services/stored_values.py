"""Loosely typed stored values read back: a JSON object a driver returns as text or as a dict,
and a whole number written as text, an int or a float; and the text, times and whole numbers
the signed record freezes.

Shared by the services that read them (mitochondrial, repeat and Paraphase analyses, reference
and panel metadata, the annotation manifest, raw import files, family-package jobs, the signed
record's sections).
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any


def json_object(value: Any) -> dict[str, Any]:
    """A stored JSON object as a dict: a dict as it is, JSON text parsed; anything else, text
    that is no JSON or JSON that is no object, is empty."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def dict_or_empty(value: Any) -> dict[str, Any]:
    """``value`` when it is a dict (a JSON object already read), else an empty one. Text is not
    parsed: :func:`json_object` does that."""
    return value if isinstance(value, dict) else {}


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
