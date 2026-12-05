"""Helpers for the champions tests (E3 r06): a hub over the fake bridge, and wrappers."""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from fakes.handlers.aigod_markers import active_markers
from fakes.handlers.aigod_orders import orders

from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.app import HubApp, build_app
from aigod.core.episode import Episode
from aigod.core.testing import make_test_config_dir
from aigod.gods.registry import DASHBOARD_TOKEN_ENV, GodIdentity
from aigod.tools._registry import ToolContext

GODS_TOML = """
[[god]]
id = "ignis"
role = "god"
token_env = "R06_IGNIS_TOKEN"
persona = "gardener"
patron_kingdom = 1
mana = { start = 100, max = 300, regen_per_year = 10 }

[[god]]
id = "nix"
role = "god"
token_env = "R06_NIX_TOKEN"
persona = "trickster"
patron_kingdom = 2
mana = { start = 100, max = 300, regen_per_year = 10 }

[[god]]
id = "watcher"
role = "observer"
token_env = "R06_WATCHER_TOKEN"
persona = "observer"
"""

TOKENS = {
    "R06_IGNIS_TOKEN": "r06-test-ignis",
    "R06_NIX_TOKEN": "r06-test-nix",
    "R06_WATCHER_TOKEN": "r06-test-watcher",
    DASHBOARD_TOKEN_ENV: "r06-test-dashboard",
    "R06_BRIDGE_TOKEN": "r06-test-bridge",
}

# Fixture-world actors: 10 per kingdom, ids 1..40 in kingdom order.
IGNIS_ACTOR = 3  # kingdom 1
NIX_ACTOR = 15  # kingdom 2
ALLY_ACTOR = 7  # kingdom 1


def make_hub(
    tmp_path: Path,
    monkeypatch: Any,
    bridge: Any,
    balance_source: Path,
    *,
    episode: Episode | None = None,
) -> HubApp:
    """A hub app with real auth, pipeline, mana, bus and rules, over the fake bridge.

    Pass `episode` to build a second hub on the same episode folder (a restart).
    """
    cfg_dir = make_test_config_dir(tmp_path)
    (cfg_dir / "gods.toml").write_text(GODS_TOML, encoding="utf-8")
    shutil.copyfile(balance_source, cfg_dir / "balance.toml")
    for name, value in TOKENS.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("AIGOD_CONFIG_DIR", str(cfg_dir))
    config = HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / "episodes"),
                "data_dir": str(tmp_path / "data"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "R06_BRIDGE_TOKEN"},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.sdb")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
            "timectl": {"turns": False, "turn_timeout_s": 60},
        }
    )
    app = build_app(config, episode=episode, episode_slug="r06-test", config_dir=cfg_dir)
    app.container.set("bridge_port", bridge)
    return app


def identity(hub: HubApp, god_id: str = "ignis") -> GodIdentity:
    """The registry identity of one god."""
    registry = hub.container.get("god_registry")
    if god_id == "human":
        return registry.human_identity()
    return registry.get(god_id)


async def call(hub: HubApp, god_id: str, tool: str, args: dict[str, Any] | None = None):
    """Call a tool through the pipeline: auth, gate, mana, log, handler."""
    pipeline = hub.container.get("tool_pipeline")
    result = await pipeline.call(identity(hub, god_id), tool, args or {}, "mcp")
    return result.data


async def direct(hub: HubApp, god_id: str, tool: str, args: dict[str, Any] | None = None):
    """Call a tool handler alone: no mana and no tier cooldown, for rule tests."""
    registry = hub.container.get("tool_registry")
    spec = registry.get(tool)
    ctx = ToolContext(
        god=identity(hub, god_id),
        container=hub.container,
        episode=hub.container.get("episode"),
        clock=hub.container.get("clock"),
        bridge=hub.container.get("bridge_port"),
    )
    result = await spec.handler(ctx, spec.params.model_validate(args or {}))
    return result.data


async def balance(hub: HubApp, god_id: str = "ignis") -> int:
    return await hub.container.get("mana_ledger").balance(god_id)


async def bad(
    hub: HubApp,
    god_id: str,
    tool: str,
    args: dict[str, Any],
    *,
    code: HubErrorCode = HubErrorCode.BAD_ARGS,
) -> HubError:
    """Call through the pipeline and return the `HubError` it raised."""
    with pytest.raises(HubError) as raised:
        await call(hub, god_id, tool, args)
    assert raised.value.code == code
    return raised.value


async def bad_direct(
    hub: HubApp,
    god_id: str,
    tool: str,
    args: dict[str, Any],
    *,
    code: HubErrorCode = HubErrorCode.BAD_ARGS,
) -> HubError:
    """Call the handler alone and return the `HubError` it raised."""
    with pytest.raises(HubError) as raised:
        await direct(hub, god_id, tool, args)
    assert raised.value.code == code
    return raised.value


def manager(hub: HubApp) -> Any:
    """The champion manager of this hub."""
    return hub.container.get("champion_manager")


def episode_of(hub: HubApp) -> Episode:
    return hub.container.get("episode")


def stored(hub: HubApp) -> dict[str, Any]:
    """`rules.json`, or an empty object when no rule saved yet."""
    path = Path(episode_of(hub).path) / "rules.json"
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def jsonl(path: Path) -> list[dict[str, Any]]:
    data = Path(path)
    if not data.is_file():
        return []
    return [json.loads(line) for line in data.read_text(encoding="utf-8").splitlines() if line]


def events_of(hub: HubApp, type: str) -> list[dict[str, Any]]:
    rows = jsonl(Path(episode_of(hub).path) / "events.jsonl")
    return [row for row in rows if row["type"] == type]


def decisions(hub: HubApp) -> list[dict[str, Any]]:
    return jsonl(Path(episode_of(hub).path) / "decisions.jsonl")


def mana_rows(hub: HubApp) -> list[dict[str, Any]]:
    return jsonl(Path(episode_of(hub).path) / "mana.jsonl")


def markers(fake_world: Any) -> list[dict[str, Any]]:
    return active_markers(fake_world)


def order_records(fake_world: Any) -> list[dict[str, Any]]:
    return orders(fake_world)


def champion_row(page: dict[str, Any], god_id: str) -> dict[str, Any]:
    """One god's row of the `champions` output."""
    for row in page["champions"]:
        if row["god_id"] == god_id:
            return row
    raise AssertionError(f"no champions row for {god_id}")


def move(fake_world: Any, actor_id: int, x: int, y: int) -> None:
    """Put an actor on a tile, as a walk would."""
    actor = fake_world.actor(actor_id)
    assert actor is not None
    actor.x, actor.y = x, y


def kill(fake_world: Any, actor_id: int) -> None:
    """Kill an actor in the fixture world: `aigod_actor_get` then reports not found."""
    actor = fake_world.actor(actor_id)
    assert actor is not None
    actor.alive = False


class FailingBridge:
    """`BridgePort` over the fake bridge that refuses one command."""

    def __init__(self, inner: Any, command: str, *, message: str = "bridge refused") -> None:
        self._inner = inner
        self._command = command
        self._error = HubError(HubErrorCode.BAD_ARGS, message, {"bridge_code": "BAD_ARGS"})

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == self._command:
            raise self._error
        return await self._inner.call(name, args)

    async def health(self) -> dict[str, Any]:
        return await self._inner.health()


class FakeTime:
    """A monotonic clock a test moves by hand, and the sleep that moves it.

    `on_sleep` runs on every sleep, so a test can move units or kill them between
    two re-issues. With `blocked`, the task stops at its first sleep until the
    test calls `release`, which keeps a run under the test's control. No real
    waiting happens either way.
    """

    def __init__(self, on_sleep: Any = None, *, blocked: bool = False) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []
        self.on_sleep = on_sleep
        self.blocked = blocked
        self._gate = asyncio.Event()

    def __call__(self) -> float:
        return self.now

    def release(self) -> None:
        """Let a blocked run go on."""
        self.blocked = False
        self._gate.set()

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        if self.blocked:
            await self._gate.wait()
        self.now += seconds
        if self.on_sleep is not None:
            self.on_sleep()


def use_fake_time(hub: HubApp, on_sleep: Any = None, *, blocked: bool = False) -> FakeTime:
    """Give the champion manager a fake clock and sleep: a re-issue run costs no time."""
    fake = FakeTime(on_sleep, blocked=blocked)
    champion_manager = manager(hub)
    champion_manager._sleep = fake.sleep
    champion_manager._now = fake
    return fake


async def settle(hub: HubApp) -> None:
    """Run every order task to completion."""
    tasks = list(manager(hub).order_tasks.values())
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
