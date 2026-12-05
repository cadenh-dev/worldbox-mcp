"""Shared helpers for the l02 naming tests (imported by bare name).

`make_context` builds a `ToolContext` over a bridge with a throwaway episode;
`set_languages` puts language ids on kingdoms through the metaobjects overlay
the fake bridge reads. Episode ids are unique per call so the corpus cache
key never collides between tests.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fakes.fake_world import FakeWorld
from fakes.handlers.aigod_metaobjects import EXT_KEY

from aigod.contracts.common import Role
from aigod.contracts.config import GodConfig
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.core.testing import FixedClock
from aigod.gods.registry import GodIdentity
from aigod.tools._registry import ToolContext

_EPISODE_MOMENT = datetime(2026, 12, 5, tzinfo=UTC)
_EPISODE_COUNT = 0


def make_identity(god_id: str, role: Role) -> GodIdentity:
    """A minimal identity for the role the test calls the tool as."""
    config = GodConfig(id=god_id, role=role, token_env=f"L02_{god_id.upper()}", persona=god_id)
    return GodIdentity(god_id=god_id, role=role, patron_kingdom_id=None, config=config)


def make_context(bridge: Any, tmp_path: Path, *, role: Role = Role.god) -> ToolContext:
    """A tool context over `bridge`, with a fresh episode id per call."""
    global _EPISODE_COUNT
    _EPISODE_COUNT += 1
    episode = Episode.create(
        tmp_path / "episodes",
        f"l02-{_EPISODE_COUNT}",
        now=_EPISODE_MOMENT + timedelta(seconds=_EPISODE_COUNT),
    )
    return ToolContext(
        god=make_identity("namer", role),
        container=ServiceContainer(),
        episode=episode,
        clock=FixedClock(_EPISODE_MOMENT),
        bridge=bridge,
    )


def set_languages(world: FakeWorld, languages: dict[int, int | None]) -> None:
    """Give kingdoms language ids through the metaobjects overlay."""
    world.ext[EXT_KEY] = {
        "overlay": {
            "kingdom": {
                str(kingdom_id): {"extra": {"language_id": language}}
                for kingdom_id, language in languages.items()
            }
        }
    }


class RecordingBridge:
    """A BridgePort that records every command with the arguments it got."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        sent = dict(args or {})
        self.calls.append((name, sent))
        return await self._inner.call(name, sent)

    async def health(self) -> dict[str, Any]:
        return await self._inner.health()

    def names(self) -> list[str]:
        return [name for name, _args in self.calls]

    def count(self, command: str, meta_type: str | None = None) -> int:
        """How many calls went to one command, optionally one meta type."""
        return sum(
            1
            for name, args in self.calls
            if name == command and (meta_type is None or args.get("type") == meta_type)
        )
