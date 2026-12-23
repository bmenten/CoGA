"""The JSON Schemas in ``docs/schemas/`` are those of CoGA's own models
(``scripts/generate-json-schemas.py``), and the signed record's says what a record holds."""

from __future__ import annotations

import ast
import importlib.util
from collections import defaultdict
from pathlib import Path

import pytest

from backend.app.schemas.signed_record import signed_record_json_schema
from backend.tests._signed_record_fixture import complete_snapshot

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "generate-json-schemas.py"
_APP = Path(__file__).resolve().parents[1] / "app"


@pytest.fixture
def generator():
    spec = importlib.util.spec_from_file_location("generate_json_schemas", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_committed_schemas_are_the_models(generator, capsys: pytest.CaptureFixture[str]) -> None:
    assert generator.main(["--check"]) == 0, capsys.readouterr().out
    assert sorted(path.name for path in generator.OUTPUT.glob("*.schema.json")) == sorted(generator.schema_texts())


def test_a_schema_that_is_missing_or_out_of_date_fails_the_check_until_it_is_written(
    generator, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(generator, "ROOT", tmp_path)
    monkeypatch.setattr(generator, "OUTPUT", tmp_path)
    assert generator.main(["--check"]) == 1
    assert generator.main([]) == 0
    assert generator.main(["--check"]) == 0
    (tmp_path / "coga-signed-record-1.schema.json").write_text("{}", encoding="utf-8")
    capsys.readouterr()
    assert generator.main(["--check"]) == 1
    assert capsys.readouterr().out.splitlines() == [
        "coga-package-1.schema.json is up to date",
        "coga-signed-record-1.schema.json is out of date: run python scripts/generate-json-schemas.py",
    ]


def test_the_code_writes_a_set_of_literal_values_in_one_order() -> None:
    """``typing`` holds ``Literal["a", "b"]`` equal to ``Literal["b", "a"]`` and may answer an
    ``Optional`` of the one with the ``Optional`` it made of the other. With both in the code, the
    order in a generated schema, and in the API types, depends on what was imported before it: give
    the values one alias and use that."""
    written: defaultdict[frozenset[str], defaultdict[tuple[str, ...], list[str]]] = defaultdict(lambda: defaultdict(list))
    for path in sorted(_APP.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Subscript) and ast.unparse(node.value) in {"Literal", "typing.Literal"}:
                values = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
                order = tuple(ast.unparse(value) for value in values)
                written[frozenset(order)][order].append(f"{path.relative_to(_APP)}:{node.lineno}")
    assert written
    assert [dict(orders) for orders in written.values() if len(orders) > 1] == []


def test_the_signed_records_schema_names_every_key_of_a_record_and_no_other() -> None:
    schema = signed_record_json_schema()
    keys = sorted(complete_snapshot())
    assert sorted(schema["properties"]) == keys
    assert sorted(schema["required"]) == keys
    assert schema["additionalProperties"] is False
    # The number in the file's name is the one a record gives as its format.
    assert schema["properties"]["record_format"]["const"] == schema["title"] == "coga-signed-record/1"
