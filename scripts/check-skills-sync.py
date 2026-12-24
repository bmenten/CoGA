#!/usr/bin/env python3
"""Check that CoGA's repository skills (.agents/skills/) and external skills (skills/) stay in sync
with the repository code, symlinks, indexes, and generated package schema.

Standard-library only so CI's lightweight ``catalogue`` job can run it without installing backend
dependencies.

Usage:
    python scripts/check-skills-sync.py
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

_REPO_PATH_PREFIXES = (
    "backend/",
    "frontend/",
    "docs/",
    "scripts/",
    "ci/",
    "data/ref-data/",
    ".agents/",
    ".claude/",
    ".github/",
    "skills/",
)
_PLACEHOLDER_CHARS = frozenset("*<> …${}|?")
_FRONTMATTER_RE = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
_NAME_RE = re.compile(r"^name:\s*(.+)$", re.MULTILINE)
_DESCRIPTION_RE = re.compile(r"^description:\s*(.+)$", re.MULTILINE)
_BACKTICK_RE = re.compile(r"`([^`]+)`")
_AGENTS_SKILL_REF_RE = re.compile(r"\.agents/skills/([a-z0-9][a-z0-9-]*)/SKILL\.md")
_EXTERNAL_SKILL_REF_RE = re.compile(r"\(([a-z0-9][a-z0-9-]*)/SKILL\.md\)")


def _skill_dirs(base: Path) -> list[Path]:
    return [entry for entry in sorted(base.iterdir()) if entry.is_dir()]


def _parse_frontmatter(text: str) -> tuple[str | None, str | None]:
    match = _FRONTMATTER_RE.match(text)
    if match is None:
        return None, None
    body = match.group(1)
    name_match = _NAME_RE.search(body)
    desc_match = _DESCRIPTION_RE.search(body)
    name = name_match.group(1).strip() if name_match else None
    desc = desc_match.group(1).strip() if desc_match else None
    return name, desc


def _check_skill_root(root: Path, rel_dir: str) -> tuple[list[str], list[str]]:
    """Validate every skill folder under ``rel_dir``; return ``(skill_names, errors)``."""
    base = root / rel_dir
    if not base.is_dir():
        return [], [f"missing skills directory: {rel_dir}"]

    names: list[str] = []
    errors: list[str] = []
    for entry in _skill_dirs(base):
        names.append(entry.name)
        skill_md = entry / "SKILL.md"
        rel_md = f"{rel_dir}/{entry.name}/SKILL.md"
        if not skill_md.is_file():
            errors.append(f"{rel_md}: missing SKILL.md")
            continue

        text = skill_md.read_text(encoding="utf-8")
        name, desc = _parse_frontmatter(text)
        if name != entry.name:
            errors.append(f"{rel_md}: frontmatter name {name!r} does not match folder {entry.name!r}")
        if not desc:
            errors.append(f"{rel_md}: missing frontmatter description")

        for token in _BACKTICK_RE.findall(text):
            if any(ch in _PLACEHOLDER_CHARS for ch in token):
                continue
            if token.startswith(_REPO_PATH_PREFIXES):
                candidate = root / token.rstrip("/")
                if not candidate.exists():
                    errors.append(f"{rel_md}: referenced repository path does not exist: `{token}`")

    if not names:
        errors.append(f"{rel_dir}: contains no skill directories")
    return names, errors


def _check_claude_symlinks(root: Path, repo_skills: list[str]) -> list[str]:
    claude_dir = root / ".claude" / "skills"
    if not claude_dir.is_dir():
        return ["missing .claude/skills directory"]

    errors: list[str] = []
    expected = set(repo_skills)
    present = {entry.name for entry in claude_dir.iterdir()}

    for missing in sorted(expected - present):
        errors.append(f".claude/skills/{missing}: missing symlink to ../../.agents/skills/{missing}")
    for extra in sorted(present - expected):
        errors.append(f".claude/skills/{extra}: no matching skill in .agents/skills/{extra}")

    for name in sorted(expected & present):
        link = claude_dir / name
        expected_target = f"../../.agents/skills/{name}"
        if not link.is_symlink():
            errors.append(f".claude/skills/{name}: must be a symlink to {expected_target}")
            continue
        actual_target = os.readlink(link)
        if actual_target != expected_target:
            errors.append(
                f".claude/skills/{name}: symlink target is {actual_target!r}, expected {expected_target!r}"
            )
        elif not (link / "SKILL.md").is_file():
            errors.append(f".claude/skills/{name}: symlink target has no SKILL.md")
    return errors


def _check_index_sync(
    index_path: Path,
    skill_names: list[str],
    rel_label: str,
    ref_pattern: re.Pattern[str],
) -> list[str]:
    if not index_path.is_file():
        return [f"missing skill index file: {rel_label}"]
    text = index_path.read_text(encoding="utf-8")
    errors: list[str] = []
    existing = set(skill_names)
    for name in skill_names:
        if f"`{name}`" not in text:
            errors.append(f"{rel_label}: missing entry for skill `{name}`")
    for referenced in sorted(set(ref_pattern.findall(text)) - existing):
        errors.append(f"{rel_label}: stale reference to non-existent skill `{referenced}`")
    return errors


def _schema_enum_values(prop: dict[str, object]) -> list[str]:
    direct = prop.get("enum")
    if isinstance(direct, list):
        return [str(v) for v in direct]
    any_of = prop.get("anyOf")
    if isinstance(any_of, list):
        values: list[str] = []
        for branch in any_of:
            if isinstance(branch, dict) and isinstance(branch.get("enum"), list):
                values.extend(str(v) for v in branch["enum"])
        return values
    return []


def _has_token(text: str, value: str) -> bool:
    return re.search(rf"(?<![A-Za-z0-9_]){re.escape(value)}(?![A-Za-z0-9_])", text) is not None


def _check_package_skill_matches_schema(root: Path) -> list[str]:
    schema_path = root / "docs" / "schemas" / "coga-package-1.schema.json"
    skill_path = root / "skills" / "coga-package-delivery" / "SKILL.md"
    errors: list[str] = []
    if not schema_path.is_file():
        errors.append("missing package schema: docs/schemas/coga-package-1.schema.json")
    if not skill_path.is_file():
        errors.append("missing external package skill: skills/coga-package-delivery/SKILL.md")
    if errors:
        return errors

    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    skill_text = skill_path.read_text(encoding="utf-8")
    defs = schema.get("$defs", {})

    checks = [
        ("analysis_type", _schema_enum_values(schema.get("properties", {}).get("analysis_type", {}))),
        (
            "PackageMember.role",
            _schema_enum_values(defs.get("PackageMember", {}).get("properties", {}).get("role", {})),
        ),
        (
            "PackageMember.tissue",
            _schema_enum_values(defs.get("PackageMember", {}).get("properties", {}).get("tissue", {})),
        ),
        (
            "PackageIndication.inheritance_model",
            _schema_enum_values(defs.get("PackageIndication", {}).get("properties", {}).get("inheritance_model", {})),
        ),
        (
            "PackageIndication.clear_donor",
            _schema_enum_values(defs.get("PackageIndication", {}).get("properties", {}).get("clear_donor", {})),
        ),
        (
            "CausalVariant.carried_by",
            _schema_enum_values(defs.get("CausalVariant", {}).get("properties", {}).get("carried_by", {})),
        ),
    ]

    for field_name, values in checks:
        for value in values:
            if not _has_token(skill_text, value):
                errors.append(
                    f"skills/coga-package-delivery/SKILL.md: missing {field_name} value {value!r} "
                    f"from docs/schemas/coga-package-1.schema.json"
                )
    return errors


def check_skills_sync(root: Path = ROOT) -> list[str]:
    """Return every drift or structural error found in ``.agents/skills/``, ``.claude/skills/``,
    and ``skills/``."""
    repo_skills, errors = _check_skill_root(root, ".agents/skills")
    ext_skills, ext_errors = _check_skill_root(root, "skills")
    errors.extend(ext_errors)
    errors.extend(_check_claude_symlinks(root, repo_skills))
    agents_md = root / "AGENTS.md"
    errors.extend(_check_index_sync(agents_md, repo_skills, "AGENTS.md", _AGENTS_SKILL_REF_RE))
    if agents_md.is_file() and "`skills/`" not in agents_md.read_text(encoding="utf-8"):
        errors.append("AGENTS.md: must document the external `skills/` directory")
    errors.extend(
        _check_index_sync(root / "skills" / "README.md", ext_skills, "skills/README.md", _EXTERNAL_SKILL_REF_RE)
    )
    errors.extend(_check_package_skill_matches_schema(root))
    return errors


def main() -> int:
    errors = check_skills_sync(ROOT)
    if errors:
        print("Agent skills are out of sync with the repository:")
        for error in errors:
            print(f"  - {error}")
        return 1
    repo_count = len(_skill_dirs(ROOT / ".agents" / "skills"))
    ext_count = len(_skill_dirs(ROOT / "skills"))
    print(f"OK: {repo_count} repo skills (.agents/skills/) and {ext_count} external skills (skills/) are in sync.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
