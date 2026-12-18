"""Checks for ``scripts/check-skills-sync.py``: repo skills (.agents/skills/ + .claude/skills/)
and external skills (skills/) stay in sync with the repository code, indexes, and package schema.
"""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = ROOT / "scripts" / "check-skills-sync.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("check_skills_sync", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_skill(root: Path, rel_dir: str, name: str, body: str = "Body.\n") -> Path:
    skill_dir = root / rel_dir / name
    skill_dir.mkdir(parents=True, exist_ok=True)
    skill_md = skill_dir / "SKILL.md"
    skill_md.write_text(f"---\nname: {name}\ndescription: Valid description for {name}.\n---\n\n{body}", encoding="utf-8")
    return skill_md


def _minimal_valid_repo(tmp_path: Path) -> Path:
    _write_skill(tmp_path, ".agents/skills", "repo-skill", "See `scripts/tool.py`.\n")
    (tmp_path / "scripts").mkdir(parents=True, exist_ok=True)
    (tmp_path / "scripts" / "tool.py").write_text("# tool\n", encoding="utf-8")
    claude_dir = tmp_path / ".claude" / "skills"
    claude_dir.mkdir(parents=True, exist_ok=True)
    os.symlink("../../.agents/skills/repo-skill", claude_dir / "repo-skill")
    (tmp_path / "AGENTS.md").write_text("Skills: `repo-skill`, and external `skills/`.\n", encoding="utf-8")

    _write_skill(
        tmp_path,
        "skills",
        "coga-package-delivery",
        "Types: `long_read_wgs`, role `proband`, tissue `blood`, model `AD`.\n",
    )
    (tmp_path / "skills" / "README.md").write_text("External: `coga-package-delivery`.\n", encoding="utf-8")

    schema_dir = tmp_path / "docs" / "schemas"
    schema_dir.mkdir(parents=True, exist_ok=True)
    (schema_dir / "coga-package-1.schema.json").write_text(
        json.dumps(
            {
                "properties": {"analysis_type": {"anyOf": [{"enum": ["long_read_wgs"]}]}},
                "$defs": {
                    "PackageMember": {
                        "properties": {
                            "role": {"anyOf": [{"enum": ["proband"]}]},
                            "tissue": {"anyOf": [{"enum": ["blood"]}]},
                        }
                    },
                    "PackageIndication": {
                        "properties": {"inheritance_model": {"enum": ["AD"]}},
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    return tmp_path


def test_real_repository_skills_are_in_sync() -> None:
    module = _load_module()
    assert module.check_skills_sync(ROOT) == []


def test_minimal_valid_repo_passes(tmp_path: Path) -> None:
    module = _load_module()
    assert module.check_skills_sync(_minimal_valid_repo(tmp_path)) == []


def test_detects_broken_repo_path_reference(tmp_path: Path) -> None:
    module = _load_module()
    repo = _minimal_valid_repo(tmp_path)
    _write_skill(repo, ".agents/skills", "repo-skill", "Removed file `backend/app/deleted_module.py`.\n")
    errors = module.check_skills_sync(repo)
    assert any("backend/app/deleted_module.py" in err for err in errors)


def test_detects_missing_claude_symlink(tmp_path: Path) -> None:
    module = _load_module()
    repo = _minimal_valid_repo(tmp_path)
    (repo / ".claude" / "skills" / "repo-skill").unlink()
    errors = module.check_skills_sync(repo)
    assert any(".claude/skills/repo-skill" in err for err in errors)


def test_detects_unlisted_skill_in_indexes(tmp_path: Path) -> None:
    module = _load_module()
    repo = _minimal_valid_repo(tmp_path)
    (repo / "AGENTS.md").write_text("No skills listed here.\n", encoding="utf-8")
    (repo / "skills" / "README.md").write_text("Nothing listed.\n", encoding="utf-8")
    errors = module.check_skills_sync(repo)
    assert any("AGENTS.md" in err and "repo-skill" in err for err in errors)
    assert any("skills/README.md" in err and "coga-package-delivery" in err for err in errors)


def test_detects_package_schema_enum_drift(tmp_path: Path) -> None:
    module = _load_module()
    repo = _minimal_valid_repo(tmp_path)
    schema_path = repo / "docs" / "schemas" / "coga-package-1.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    schema["properties"]["analysis_type"]["anyOf"][0]["enum"].append("new_assay_mode")
    schema["$defs"]["PackageIndication"]["properties"]["inheritance_model"]["enum"].append("AR")
    schema_path.write_text(json.dumps(schema), encoding="utf-8")
    # Prose containing "TARGET" must not satisfy short enum "AR".
    _write_skill(
        repo,
        "skills",
        "coga-package-delivery",
        "TARGET types: `long_read_wgs`, role `proband`, tissue `blood`, model `AD`.\n",
    )
    errors = module.check_skills_sync(repo)
    assert any("new_assay_mode" in err for err in errors)
    assert any("'AR'" in err for err in errors)


def test_detects_stale_index_references_and_missing_schema(tmp_path: Path) -> None:
    module = _load_module()
    repo = _minimal_valid_repo(tmp_path)
    (repo / "AGENTS.md").write_text(
        "Skills: `repo-skill`, `.agents/skills/deleted-skill/SKILL.md`, and `skills/`.\n",
        encoding="utf-8",
    )
    (repo / "skills" / "README.md").write_text(
        "`coga-package-delivery`, [old](removed-skill/SKILL.md).\n",
        encoding="utf-8",
    )
    (repo / "docs" / "schemas" / "coga-package-1.schema.json").unlink()
    errors = module.check_skills_sync(repo)
    assert any("deleted-skill" in err for err in errors)
    assert any("removed-skill" in err for err in errors)
    assert any("coga-package-1.schema.json" in err for err in errors)
