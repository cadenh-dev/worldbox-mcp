"""Helpers for the mana tests: a roster, doubles, and small readers."""

from __future__ import annotations

import asyncio
import json
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aigod.contracts.common import Role
from aigod.contracts.config import GodConfig, GodsFile, HubConfig
from aigod.contracts.errors import HubError
from aigod.contracts.ports import BridgePort
from aigod.core.container import ServiceContainer
from aigod.core.testing import FixedClock
from aigod.gods.registry import HUMAN_GOD_ID, GodIdentity, GodRegistry
from aigod.tools._registry import ToolContext

WALL = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)

# Patrons 1 and 2 are explicit, so no world is needed to know them. `nix` has a
# tiny pool for the cap test, `ash` is a god without a pool, and `watcher` is an
# observer.
GODS_TOML = """
[[god]]
id = "ignis"
role = "god"
token_env = "MANA_TEST_IGNIS"
persona = "gardener"
patron_kingdom = 1
mana = { start = 100, max = 300, regen_per_year = 10 }

[[god]]
id = "nix"
role = "god"
token_env = "MANA_TEST_NIX"
persona = "trickster"
patron_kingdom = 2
mana = { start = 50, max = 60, regen_per_year = 10 }

[[god]]
id = "ash"
role = "god"
token_env = "MANA_TEST_ASH"
persona = "quiet"

[[god]]
id = "watcher"
role = "observer"
token_env = "MANA_TEST_WATCHER"
persona = "observer"
"""

TOKENS = {
    "MANA_TEST_IGNIS": "mana-test-ignis",
    "MANA_TEST_NIX": "mana-test-nix",
    "MANA_TEST_ASH": "mana-test-ash",
    "MANA_TEST_WATCHER": "mana-test-watcher",
}


def make_registry() -> GodRegistry:
    """The roster above, every god enabled."""
    return GodRegistry(
        GodsFile.model_validate({"god": tomllib.loads(GODS_TOML)["god"]}), environ=TOKENS
    )


def make_clock() -> FixedClock:
    """A clock that does not move unless a test advances it."""
    return FixedClock(WALL)


def role_identity(role: Role) -> GodIdentity:
    """A costing identity for a role that is not in the roster.

    `Role.human` gets the reserved `human` id, which the ledger answers before
    any registry lookup. Other roles use `tester`, for pricing tests only.
    """
    god_id = HUMAN_GOD_ID if role == Role.human else "tester"
    config = GodConfig(id=god_id, role=role, token_env="MANA_TEST_TOKEN", persona="tester")
    return GodIdentity(god_id=god_id, role=role, patron_kingdom_id=None, config=config)


def make_context(
    container: ServiceContainer,
    god: str | GodIdentity,
    registry: GodRegistry | None = None,
) -> ToolContext:
    """A `ToolContext` for one caller. The other ports are the container's."""
    roster = registry if registry is not None else container.get("god_registry")
    identity = god if isinstance(god, GodIdentity) else roster.get(god)
    return ToolContext(
        god=identity,
        container=container,
        episode=container.get("episode") if container.contains("episode") else None,
        clock=make_clock(),
        bridge=container.get("bridge_port") if container.contains("bridge_port") else None,
    )


@dataclass
class FakeMonotonic:
    """A monotonic clock the test moves by hand, for cooldowns."""

    now: float = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class CollectingBus:
    """`EventBus` stand-in that keeps every published event."""

    def __init__(self) -> None:
        self.events: list[Any] = []

    async def publish(self, event: Any) -> None:
        self.events.append(event)

    async def subscribe(self, _filter: Any = None) -> Any:
        """No subscribers in these tests."""
        return None


class FailingBus:
    """`EventBus` stand-in whose publish always raises."""

    async def publish(self, _event: Any) -> None:
        raise RuntimeError("bus is down")

    async def subscribe(self, _filter: Any = None) -> Any:
        return None


class FailingWriter:
    """`JsonlWriter` stand-in whose `append` always fails."""

    async def append(self, _model: Any) -> None:
        raise OSError("disk is full")


class BrokenModelWriter:
    """`JsonlWriter` stand-in that fails the way a bad model would."""

    async def append(self, _model: Any) -> None:
        raise ValueError("invalid mana entry")


class StubBridge:
    """`BridgePort` with one handler per command and a call counter."""

    def __init__(self, handlers: dict[str, Any] | None = None) -> None:
        self._handlers = dict(handlers or {})
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((name, args))
        handler = self._handlers.get(name)
        if handler is None:
            raise HubError("NOT_FOUND", f"stub bridge has no {name}")
        if isinstance(handler, Exception):
            raise handler
        return handler(args)

    async def health(self) -> dict[str, Any]:
        return {"ok": True}


def world_time(year: int) -> Any:
    """A handler for `aigod_world_time` that always reports one year."""

    def handler(_args: dict[str, Any]) -> dict[str, Any]:
        return {"year": year, "game_time": 0.0, "age_id": "age_hope", "paused": False}

    return handler


async def owned_tile(bridge: BridgePort, kingdom_id: int, *, cell: int = 4) -> tuple[int, int]:
    """One tile that the kingdom layer reports for `kingdom_id`."""
    grid = await bridge.call("aigod_map_grid", {"layer": "kingdom", "cell": cell})
    glyphs = [glyph for glyph, value in grid["legend"].items() if value == str(kingdom_id)]
    assert glyphs, f"kingdom {kingdom_id} is not on the grid"
    rows = grid["rows"]
    for index, line in enumerate(rows):
        column = line.find(glyphs[0])
        if column >= 0:
            band = len(rows) - 1 - index
            return column * cell + cell // 2, band * cell + cell // 2
    raise AssertionError(f"kingdom {kingdom_id} owns no cell")


def mana_lines(path: Path) -> list[dict[str, Any]]:
    """`mana.jsonl` as plain dicts. A missing file reads as empty."""
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def hub_config(tmp_path: Path) -> HubConfig:
    """A `HubConfig` with every section, pointing at the test folders."""
    return HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / "episodes"),
                "data_dir": str(tmp_path / "data"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "MANA_TEST_BRIDGE_TOKEN"},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )


async def wait_until(predicate: Callable[[], bool], *, attempts: int = 300) -> None:
    """Yield to the event loop until `predicate()` holds. Fails with a clear message."""
    for _ in range(attempts):
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition was never reached")


async def stop(tasks: list[asyncio.Task[None]]) -> None:
    """Cancel background tasks and wait for them to finish."""
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
