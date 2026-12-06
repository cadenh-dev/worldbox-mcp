"""Build one valid instance of every contract model.

Field values come from the type. A few fields need a literal the type alone
cannot produce (`save_name`, one-character legend keys).
"""

from __future__ import annotations

import types
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Annotated, Any, Literal, Union, get_args, get_origin

from pydantic import BaseModel, RootModel
from pydantic.fields import FieldInfo

from aigod.contracts.export_schemas import iter_models

FIELD_VALUES: dict[str, Any] = {
    "save_name": "aigod_20261203-194000-last-pantheon_0001",
    "legend": {"k": "kingdom"},
    # x18: the ApiCost fixture shows a subscription row (CONTRACTS.md section 12).
    "billing": "subscription",
    "tokens_cache_read": 12,
    "tokens_cache_write": 34,
    "wakes": 2,
    "wakes_unreported": 1,
    "notional_usd": 1.25,
}

_SPECIAL = {
    "check_color_hex": "#E8572A",
    "check_god_id": "ignis",
    "parse_episode_id": "20261203-194000-last-pantheon",
    "_wall_time": "2026-12-03T19:40:00Z",
    "parse_wall_time": "2026-12-03T19:40:00Z",
    "_patron_kingdom": "auto",
}


def build_samples() -> dict[str, BaseModel]:
    """Name to a valid model instance, one per exported model."""
    samples: dict[str, BaseModel] = {}
    for model in iter_models():
        try:
            samples[model.__name__] = _build(model)
        except Exception as exc:
            raise RuntimeError(f"sample for {model.__name__} failed") from exc
    return samples


def write_valid_fixtures(directory: Path | None = None) -> Path:
    """Write `valid/<Model>.json` from the sample builder."""
    target = directory or (Path(__file__).resolve().parents[1] / "fixtures" / "contracts" / "valid")
    target.mkdir(parents=True, exist_ok=True)
    for name, sample in build_samples().items():
        text = sample.model_dump_json(indent=2) + "\n"
        (target / f"{name}.json").write_text(text, encoding="utf-8", newline="\n")
    return target


def _build(model: type[BaseModel]) -> BaseModel:
    if issubclass(model, RootModel):
        inner = model.model_fields["root"].annotation
        return model.model_validate(_value(inner, None, 0))
    return model.model_validate(_payload(model, 0))


def _payload(model: type[BaseModel], depth: int) -> dict[str, Any]:
    if model.__name__ == "EventMatch":
        return {"type": "city_destroyed", "kingdom_id": 12}
    data: dict[str, Any] = {}
    for name, field in model.model_fields.items():
        key = field.alias or name
        if name in FIELD_VALUES:
            data[key] = FIELD_VALUES[name]
            continue
        if not field.is_required():
            continue
        data[key] = _value(field.annotation, field, depth + 1)
    return data


def _special_from(items: tuple[Any, ...] | list[Any]) -> Any | None:
    for item in items:
        func = getattr(item, "func", None)
        if func is not None and func.__name__ in _SPECIAL:
            return _SPECIAL[func.__name__]
    return None


def _value(annotation: Any, field: FieldInfo | None, depth: int) -> Any:
    if depth > 16:
        raise RecursionError(f"sample value too deep: {annotation!r}")
    if field is not None:
        special = _special_from(list(field.metadata))
        if special is not None:
            return special
    origin = get_origin(annotation)
    if origin is Annotated:
        base, *meta = get_args(annotation)
        special = _special_from(meta)
        if special is not None:
            return special
        return _value(base, field, depth + 1)
    if origin is Literal:
        return get_args(annotation)[0]
    if origin in (Union, types.UnionType):
        for arg in get_args(annotation):
            if arg is type(None):
                continue
            return _value(arg, field, depth + 1)
        return None
    if origin is list:
        return [_value(get_args(annotation)[0], None, depth + 1)]
    if origin is dict:
        key_type, value_type = get_args(annotation)
        key = _value(key_type, None, depth + 1)
        if isinstance(key, Enum):
            key = key.value
        return {key: _value(value_type, None, depth + 1)}
    if origin is tuple:
        parts = [arg for arg in get_args(annotation) if arg is not Ellipsis]
        return [_value(arg, None, depth + 1) for arg in parts]
    if annotation is Any:
        return "value"
    if isinstance(annotation, type) and issubclass(annotation, Enum):
        return next(iter(annotation)).value
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        if issubclass(annotation, RootModel):
            return _value(annotation.model_fields["root"].annotation, None, depth + 1)
        return _payload(annotation, depth + 1)
    if annotation is str:
        return "value"
    if annotation is int:
        return _int(field)
    if annotation is float:
        return _float(field)
    if annotation is bool:
        return True
    if annotation is datetime:
        return "2026-12-03T19:40:00Z"
    raise TypeError(f"no sample value for {annotation!r}")


def _int(field: FieldInfo | None) -> int:
    ge, gt, le = _bounds(field)
    if ge is not None:
        value = int(ge)
    elif gt is not None:
        value = int(gt) + 1
    else:
        value = 1
    if le is not None and value > le:
        value = int(le)
    return value


def _float(field: FieldInfo | None) -> float:
    ge, gt, le = _bounds(field)
    if gt is not None:
        value = float(gt) + 1.0
    elif ge is not None:
        value = float(ge) if ge > 0 else 1.0
    else:
        value = 1.0
    if le is not None and value > le:
        value = float(le)
    return value


def _bounds(field: FieldInfo | None) -> tuple[float | None, float | None, float | None]:
    ge = gt = le = None
    if field is None:
        return ge, gt, le
    for meta in field.metadata:
        kind = type(meta).__name__
        if kind == "Ge":
            ge = meta.ge
        elif kind == "Gt":
            gt = meta.gt
        elif kind == "Le":
            le = meta.le
    return ge, gt, le


def test_samples_match_valid_fixtures() -> None:
    """The committed JSON is the canonical dump of the sample builder."""
    directory = Path(__file__).resolve().parents[1] / "fixtures" / "contracts" / "valid"
    for name, sample in build_samples().items():
        file_text = (directory / f"{name}.json").read_text(encoding="utf-8")
        assert file_text == sample.model_dump_json(indent=2) + "\n"


if __name__ == "__main__":
    print(write_valid_fixtures())
