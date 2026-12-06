"""Tests for x19 `INTENT_DESCRIPTION` and `help` instructions."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from aigod.contracts.common import Role
from aigod.contracts.config import GodConfig
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.core.testing import FixedClock
from aigod.gods.registry import GodIdentity
from aigod.tools._registry import INTENT_DESCRIPTION, ToolContext, load_all
from aigod.tools.meta import help_tool


def test_acting_tool_schema_carries_new_intent_description() -> None:
    registry = load_all()
    cast_schema = registry.get("cast").input_schema()
    intent_prop = cast_schema["properties"]["intent"]
    assert intent_prop["description"] == INTENT_DESCRIPTION
    assert "viewers see it as your thought" in INTENT_DESCRIPTION
    assert "Always give it" in INTENT_DESCRIPTION


async def test_help_tool_mentions_always_passing_intent(tmp_path: Path) -> None:
    registry = load_all()
    container = ServiceContainer()
    container.set("tool_registry", registry)
    god = GodIdentity(
        god_id="ignis",
        role=Role.god,
        patron_kingdom_id=None,
        config=GodConfig(
            id="ignis",
            role=Role.god,
            token_env="TOK_IGNIS",
            persona="fire",
        ),
    )
    ctx = ToolContext(
        god=god,
        container=container,
        episode=Episode.create(tmp_path / "episodes", "help-intent"),
        clock=FixedClock(datetime(2026, 12, 6, 12, 0, 0, tzinfo=UTC)),
        bridge=SimpleNamespace(),  # type: ignore[arg-type]
    )
    result = await help_tool(ctx, SimpleNamespace())  # type: ignore[arg-type]
    text = result.data["text"]
    assert "intent" in text
    assert "always" in text.lower()
