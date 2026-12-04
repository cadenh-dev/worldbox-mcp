"""Registration validation and discovery of drop-in modules."""

from dataclasses import replace

import pytest
from pydantic import BaseModel, Field

from aigod.tools import ToolRegistry, ToolResult, ToolSpec, load_all
from aigod.tools import _registry as registry_module


async def handler(_ctx, _args):
    return ToolResult({})


SPEC = ToolSpec("sample", "observe", "Sample tool.", BaseModel, None, False, None, handler)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"name": ""}, "invalid tool name"),
        ({"name": "a" * 65}, "invalid tool name"),
        ({"name": "some.tool"}, "invalid tool name"),
        ({"name": "tool\n"}, "invalid tool name"),
        ({"group": "unknown"}, "unknown tool group"),
        ({"roles": frozenset()}, "empty roles set"),
    ],
)
def test_reject_invalid_spec(overrides, message):
    with pytest.raises(ValueError, match=message):
        ToolRegistry().add(replace(SPEC, **overrides))


def test_valid_name_and_duplicate_error():
    registry = ToolRegistry()
    spec = replace(SPEC, name="A_-0" * 16)
    registry.add(spec)
    assert registry.get(spec.name) is spec
    with pytest.raises(ValueError, match=f"first registered by {__name__}"):
        registry.add(spec)


def test_declared_intent_keeps_its_constraints():
    class Args(BaseModel):
        intent: str | None = Field(default=None, max_length=50)

    schema = replace(SPEC, params=Args, acting=True).input_schema()["properties"]["intent"]
    assert schema["anyOf"][0]["maxLength"] == 50
    assert schema["description"]


@pytest.mark.parametrize("problem", [None, "missing", "duplicate"])
def test_load_all_imports_public_modules(tmp_path, monkeypatch, problem):
    package_name = f"test_dropins_{problem}"
    package = tmp_path / package_name
    package.mkdir()
    (package / "__init__.py").touch()
    (package / "_x.py").write_text('raise AssertionError("private module imported")\n')
    public = "from aigod.tools.meta import register\n"
    (package / "a_public.py").write_text(public)
    if problem == "missing":
        (package / "z_bad.py").touch()
    elif problem == "duplicate":
        (package / "z_duplicate.py").write_text(public)
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(registry_module, "__package__", package_name)

    if problem == "missing":
        with pytest.raises(ValueError, match=rf"{package_name}\.z_bad must define register"):
            load_all()
    elif problem == "duplicate":
        with pytest.raises(ValueError, match=rf"first registered by {package_name}\.a_public"):
            load_all()
    else:
        assert load_all().get("whoami").name == "whoami"
