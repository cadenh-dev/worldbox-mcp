"""Public contracts and drop-in discovery for hub tools."""

from __future__ import annotations

import importlib
import pkgutil
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field

from aigod.contracts.common import Role
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import BridgePort, Clock
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.gods.permissions import ROLE_GROUPS, can_use
from aigod.gods.registry import GodIdentity

INTENT_MAX_LENGTH = 300
INTENT_DESCRIPTION = (
    "Your reason for this action in one or two short sentences. "
    "Always give it: viewers see it as your thought, and it is recorded in the decision log."
)
_TOOL_GROUPS = frozenset().union(*ROLE_GROUPS.values())
_TOOL_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")


class ActionIntent(BaseModel):
    intent: str | None = Field(
        default=None, min_length=1, max_length=INTENT_MAX_LENGTH, description=INTENT_DESCRIPTION
    )


@dataclass(frozen=True)
class ToolSpec:
    name: str
    group: str
    description: str
    params: type[BaseModel]
    roles: frozenset[Role] | None
    acting: bool
    price_key: str | None
    handler: Callable[[ToolContext, BaseModel], Awaitable[ToolResult]]
    cost_units: Callable[[BaseModel], int] | None = None

    def input_schema(self) -> dict[str, Any]:
        schema = self.params.model_json_schema()
        if self.acting:
            properties = schema.setdefault("properties", {})
            if "intent" in properties:
                properties["intent"].setdefault("description", INTENT_DESCRIPTION)
            else:
                properties["intent"] = ActionIntent.model_json_schema()["properties"]["intent"]
        return schema


@dataclass
class ToolResult:
    data: dict[str, Any]
    images: list[bytes] = field(default_factory=list)


@dataclass(frozen=True)
class ToolContext:
    god: GodIdentity
    container: ServiceContainer
    episode: Episode
    clock: Clock
    bridge: BridgePort


class ToolRegistry:
    def __init__(self) -> None:
        self._specs: dict[str, ToolSpec] = {}
        self._sources: dict[str, str] = {}
        self._registering_module: str | None = None

    def add(self, spec: ToolSpec) -> None:
        if not _TOOL_NAME.fullmatch(spec.name):
            raise ValueError(f"invalid tool name: {spec.name!r}")
        if spec.group not in _TOOL_GROUPS:
            raise ValueError(f"unknown tool group: {spec.group!r}")
        if spec.roles is not None and not spec.roles:
            raise ValueError(f"tool {spec.name!r} has an empty roles set")
        if spec.name in self._specs:
            raise ValueError(
                f"duplicate tool: {spec.name} (first registered by {self._sources[spec.name]})"
            )
        self._specs[spec.name] = spec
        self._sources[spec.name] = self._registering_module or spec.handler.__module__

    def _register(self, module_name: str, register: Callable[[ToolRegistry], None]) -> None:
        self._registering_module = module_name
        try:
            register(self)
        finally:
            self._registering_module = None

    def get(self, name: str) -> ToolSpec:
        try:
            return self._specs[name]
        except KeyError:
            raise HubError(HubErrorCode.NOT_FOUND, f"unknown tool: {name}") from None

    def list_for(self, identity: GodIdentity) -> list[ToolSpec]:
        return [spec for spec in self._specs.values() if can_use(identity.role, spec)]


def load_all() -> ToolRegistry:
    """Register each public module in the tools package, in name order."""
    package = importlib.import_module(__package__)
    registry = ToolRegistry()
    for module in sorted(pkgutil.iter_modules(package.__path__), key=lambda info: info.name):
        if not module.name.startswith("_"):
            module_name = f"{package.__name__}.{module.name}"
            tool_module = importlib.import_module(module_name)
            register = getattr(tool_module, "register", None)
            if not callable(register):
                raise ValueError(f"{module_name} must define register(registry)")
            registry._register(module_name, register)
    return registry
