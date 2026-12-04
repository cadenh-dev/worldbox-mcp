"""Write one JSON Schema file per contract model.

Run from the hub project:

    uv run python -m aigod.contracts.export_schemas

Files land in `hub/schemas/<Model>.json`. Keys are sorted and the bytes are
stable across runs.
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

from aigod.contracts import api, bridge, common, config, events, logs, overlay, ports, rules, studio

_MODULES = (bridge, events, logs, studio, rules, config, overlay, api, common, ports)
_SKIP_MODELS = frozenset({"ContractModel"})


def schema_dir() -> Path:
    """`hub/schemas`, resolved from this file so the working directory does not matter."""
    return Path(__file__).resolve().parents[3] / "schemas"


def iter_models() -> list[type[BaseModel]]:
    """Concrete models defined in the contract modules, sorted by class name."""
    found: list[type[BaseModel]] = []
    seen: set[type[BaseModel]] = set()
    for module in _MODULES:
        for name, obj in vars(module).items():
            if not name.isidentifier() or name.startswith("_"):
                continue
            if not isinstance(obj, type) or not issubclass(obj, BaseModel):
                continue
            if obj.__module__ != module.__name__ or obj.__name__ != name or obj in seen:
                continue
            if name in _SKIP_MODELS:
                continue
            seen.add(obj)
            found.append(obj)
    found.sort(key=lambda model: model.__name__)
    return found


def export_schemas(directory: Path | None = None) -> Path:
    """Write every model schema. Stale `*.json` files in the directory are removed."""
    target = directory or schema_dir()
    target.mkdir(parents=True, exist_ok=True)
    written: set[str] = set()
    for model in iter_models():
        schema = model.model_json_schema()
        name = f"{model.__name__}.json"
        text = json.dumps(schema, indent=2, sort_keys=True) + "\n"
        (target / name).write_text(text, encoding="utf-8", newline="\n")
        written.add(name)
    for stale in target.glob("*.json"):
        if stale.name not in written:
            stale.unlink()
    return target


def main() -> None:
    export_schemas()


if __name__ == "__main__":
    main()
