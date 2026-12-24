"""The package file (``coga_package``) read from a package folder.

``read_package_file`` reads the file in a folder (a regular file, never a link, at most
``PACKAGE_MAX_BYTES``) and ``read_coga_package`` its bytes: UTF-8 JSON, one object, no key twice,
no NaN or Infinity, no NUL or lone surrogate. The status is read even from a file that breaks the
format, so that a run under way is never offered.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import hashlib
import json
import math
import os
from pathlib import Path
import stat
from typing import Any

from pydantic import ValidationError

from .coga_package import PACKAGE_FILE_NAME, PACKAGE_SCHEMA, CogaPackage, PackageStatus, literal_values
from .coga_package_issues import PackageIssue, package_issues
from .family_package_common import manifest_text_problem

# A package lists its files: a few hundred, at most some thousands.
PACKAGE_MAX_BYTES = 20 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class PackageRead:
    """A package file as read: its bytes' SHA-256 (None when there were none to read), the package
    (None when it is no valid ``coga-package/1`` file) and what is wrong with it. ``status`` is the
    file's own ``status`` wherever it is one of the format's, also in a file that breaks the format
    otherwise; ``payload`` the parsed object, when it is one CoGA can store."""

    sha256: str | None
    package: CogaPackage | None
    issues: list[PackageIssue] = field(default_factory=list)
    status: str | None = None
    payload: dict[str, Any] | None = None

    @property
    def offered(self) -> bool:
        """Whether the package is offered for import: its file says it is complete, or says no
        status the format knows (it is then offered with what is wrong with it)."""
        return self.status not in ("running", "failed")


class _DuplicateKey(ValueError):
    pass


def _object_without_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    keys = Counter(key for key, _ in pairs)
    twice = sorted(key for key, count in keys.items() if count > 1)
    if twice:
        raise _DuplicateKey(twice[0])
    return dict(pairs)


def _refuse_constant(name: str) -> Any:
    raise ValueError(name)


def _unstorable(value: Any) -> bool:
    """Whether a key or a string anywhere in the parsed file holds a NUL or a lone surrogate."""
    if isinstance(value, str):
        return manifest_text_problem(value) is not None
    if isinstance(value, dict):
        return any(_unstorable(key) or _unstorable(item) for key, item in value.items())
    if isinstance(value, list):
        return any(_unstorable(item) for item in value)
    return False


def _non_finite(value: Any) -> bool:
    if isinstance(value, float):
        return not math.isfinite(value)
    if isinstance(value, dict):
        return any(_non_finite(item) for item in value.values())
    if isinstance(value, list):
        return any(_non_finite(item) for item in value)
    return False


def _location(loc: tuple[int | str, ...]) -> str:
    text = ""
    for part in loc:
        if isinstance(part, int):
            text += f"[{part}]"
        else:
            text += f".{part}" if text else str(part)
    return text


def _validation_issues(error: ValidationError) -> list[PackageIssue]:
    issues: list[PackageIssue] = []
    for item in error.errors(include_url=False, include_input=False):
        location = _location(tuple(part for part in item["loc"] if part != "[key]"))
        message = str(item["msg"])
        if message.startswith("Value error, "):
            message = message[len("Value error, ") :]
        code = {
            "extra_forbidden": "package_field_unknown",
            "missing": "package_field_missing",
        }.get(str(item["type"]), "package_field_invalid")
        if code == "package_field_unknown":
            message = "the format has no such field; free information goes under extra"
        issues.append(PackageIssue(code, f"{location}: {message}", location))
    return issues


def read_coga_package(raw: bytes) -> PackageRead:
    """Read a package file's bytes. A file of another format, or one that is no JSON object, is
    no package; one that is but breaks the format is read with its issues."""
    digest = hashlib.sha256(raw).hexdigest()
    if len(raw) > PACKAGE_MAX_BYTES:
        return PackageRead(digest, None, [_too_large()])
    try:
        payload = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_object_without_duplicate_keys,
            parse_constant=_refuse_constant,
        )
    except _DuplicateKey:
        return PackageRead(
            digest, None, [PackageIssue("package_duplicate_key", f"{PACKAGE_FILE_NAME} gives a key twice in one object.")]
        )
    except (UnicodeDecodeError, ValueError):
        return PackageRead(digest, None, [PackageIssue("package_not_json", f"{PACKAGE_FILE_NAME} is no JSON text.")])
    if not isinstance(payload, dict):
        return PackageRead(digest, None, [PackageIssue("package_not_json", f"{PACKAGE_FILE_NAME} is no JSON object.")])
    written_status = payload.get("status")
    status = written_status if written_status in literal_values(PackageStatus) else None
    # A NUL or a lone surrogate (JSON escapes can carry both) is no text Postgres stores.
    if _unstorable(payload):
        return PackageRead(
            digest,
            None,
            [PackageIssue("package_unstorable_text", f"{PACKAGE_FILE_NAME} holds a NUL or a lone surrogate.")],
            status,
        )
    # A number too large for a float reads as infinity, which no stored JSON holds.
    if _non_finite(payload):
        return PackageRead(
            digest,
            None,
            [PackageIssue("package_number_invalid", f"{PACKAGE_FILE_NAME} holds a number out of range.")],
            status,
        )
    if payload.get("schema") != PACKAGE_SCHEMA:
        return PackageRead(
            digest,
            None,
            [PackageIssue("package_schema_unknown", f"{PACKAGE_FILE_NAME} is not of the format {PACKAGE_SCHEMA}.")],
            status,
            payload,
        )
    try:
        package = CogaPackage.model_validate(payload)
    except ValidationError as error:
        return PackageRead(digest, None, _validation_issues(error), status, payload)
    return PackageRead(digest, package, package_issues(package), status, payload)


def _too_large() -> PackageIssue:
    return PackageIssue("package_too_large", f"{PACKAGE_FILE_NAME} is larger than {PACKAGE_MAX_BYTES // (1024 * 1024)} MB.")


def read_package_file(folder: Path) -> PackageRead:
    """Read ``coga-package.json`` in the package folder ``folder``: a regular file, never a link,
    never more than ``PACKAGE_MAX_BYTES``."""
    path = folder / PACKAGE_FILE_NAME
    try:
        info = os.lstat(path)
    except OSError:
        return PackageRead(None, None, [PackageIssue("package_missing", f"The folder holds no {PACKAGE_FILE_NAME}.")])
    if not stat.S_ISREG(info.st_mode):
        return PackageRead(
            None, None, [PackageIssue("package_not_a_file", f"{PACKAGE_FILE_NAME} is a link or no regular file, and is not read.")]
        )
    if info.st_size > PACKAGE_MAX_BYTES:
        return PackageRead(None, None, [_too_large()])
    try:
        # Opened without following a link: one put in the file's place after the look above is
        # not read.
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(descriptor, "rb") as handle:
            raw = handle.read(PACKAGE_MAX_BYTES + 1)
    except OSError:
        return PackageRead(None, None, [PackageIssue("package_unreadable", f"{PACKAGE_FILE_NAME} could not be read.")])
    return read_coga_package(raw)
