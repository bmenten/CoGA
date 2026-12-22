#!/usr/bin/env python3
"""Write the JSON Schemas CoGA publishes in docs/schemas/ for the programs that write or read its files.

- coga-package-1.schema.json: the package file ``coga-package.json`` (format ``coga-package/1``),
  which a pipeline checks its package file against before writing it (docs/coga-package.md).
- coga-signed-record-1.schema.json: the signed record (format ``coga-signed-record/1``), which a
  program that reads a downloaded record checks it against (docs/clinical-traceability.md).

Each format is defined once, by the Pydantic model CoGA itself reads or writes it with. With
--check the script writes nothing and exits 1 when a file is out of date; the unit test
test_json_schemas.py runs that check.

    python scripts/generate-json-schemas.py          # regenerate
    python scripts/generate-json-schemas.py --check  # fail if stale

A schema depends on the Pydantic version, so generate in the backend's environment, installed
from backend/requirements-dev.txt as CI does.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "docs" / "schemas"


def schema_texts() -> dict[str, str]:
    """Each file of docs/schemas/ with the text it should hold."""
    os.environ.setdefault("APP_ENV", "test")
    sys.path.insert(0, str(ROOT))
    # Both need the path above.
    from backend.app.schemas.signed_record import signed_record_json_schema
    from backend.app.services.coga_package import coga_package_json_schema

    return {
        schema["$id"]: json.dumps(schema, indent=2, ensure_ascii=False) + "\n"
        for schema in (coga_package_json_schema(), signed_record_json_schema())
    }


def main(argv: list[str]) -> int:
    stale = False
    for name, text in schema_texts().items():
        path = OUTPUT / name
        if "--check" not in argv:
            path.write_text(text, encoding="utf-8")
            print(f"wrote {path.relative_to(ROOT)}")
        elif not path.exists() or path.read_text(encoding="utf-8") != text:
            stale = True
            print(f"{path.relative_to(ROOT)} is out of date: run python scripts/generate-json-schemas.py")
        else:
            print(f"{path.relative_to(ROOT)} is up to date")
    return int(stale)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
