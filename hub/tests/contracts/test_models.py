"""Valid fixtures round-trip, invalid fixtures fail, schema export is stable."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import BaseModel, ValidationError

from aigod.contracts.export_schemas import export_schemas, iter_models

HUB = Path(__file__).resolve().parents[2]
VALID = HUB / "tests" / "fixtures" / "contracts" / "valid"
INVALID = HUB / "tests" / "fixtures" / "contracts" / "invalid"
SCHEMAS = HUB / "schemas"


def _models() -> dict[str, type[BaseModel]]:
    return {model.__name__: model for model in iter_models()}


def test_every_model_has_a_valid_fixture() -> None:
    names = {model.__name__ for model in iter_models()}
    files = {path.stem for path in VALID.glob("*.json")}
    assert files == names


@pytest.mark.parametrize("name", sorted(_models()), ids=lambda name: name)
def test_valid_fixture_round_trips(name: str) -> None:
    model = _models()[name]
    original = model.model_validate_json((VALID / f"{name}.json").read_text(encoding="utf-8"))
    again = model.model_validate_json(original.model_dump_json())
    assert again == original


@pytest.mark.parametrize(
    "path",
    sorted(INVALID.glob("*.json")),
    ids=lambda path: path.name,
)
def test_invalid_fixture_fails(path: Path) -> None:
    model_name = path.name.split("__", 1)[0]
    model = _models()[model_name]
    with pytest.raises(ValidationError):
        model.model_validate_json(path.read_text(encoding="utf-8"))


def test_at_least_ten_invalid_fixtures() -> None:
    assert len(list(INVALID.glob("*.json"))) >= 10


def test_schema_export_is_stable(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    export_schemas(first)
    export_schemas(second)
    names = sorted(path.name for path in first.glob("*.json"))
    assert names
    assert names == sorted(path.name for path in second.glob("*.json"))
    for name in names:
        assert (first / name).read_bytes() == (second / name).read_bytes()


def test_committed_schemas_match_export(tmp_path: Path) -> None:
    exported = export_schemas(tmp_path / "schemas")
    committed = sorted(path.name for path in SCHEMAS.glob("*.json"))
    assert committed == sorted(path.name for path in exported.glob("*.json"))
    for name in committed:
        assert (SCHEMAS / name).read_text(encoding="utf-8") == (exported / name).read_text(
            encoding="utf-8"
        )


def test_schema_keys_are_sorted() -> None:
    raw = json.loads((SCHEMAS / "Event.json").read_text(encoding="utf-8"))

    def walk(node: object) -> None:
        if isinstance(node, dict):
            assert list(node) == sorted(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(raw)
