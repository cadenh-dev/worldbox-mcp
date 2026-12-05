"""Builders for the snapshot tests: episodes, managers, and bridge doubles."""

from __future__ import annotations

import asyncio
import shutil
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from aigod.contracts.common import Role
from aigod.contracts.config import GodConfig, HubConfig
from aigod.contracts.errors import HubError
from aigod.contracts.events import Event
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.core.testing import FixedClock
from aigod.gods.registry import GodIdentity
from aigod.snapshots.manager import SnapshotManager
from aigod.tools._registry import ToolContext, ToolResult, ToolSpec

WALL = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
EPISODE_SLUG = "snap-test"
# The committed `config/balance.toml` `[destructive].powers` list.
DESTRUCTIVE_GLOBS = ("tsar_bomba", "grey_goo", "meteorite*", "plague*", "zombie*", "acid*")


def make_episode(root: Path, slug: str = EPISODE_SLUG) -> Episode:
    """A fresh episode folder under `root / "episodes"`."""
    return Episode.create(root / "episodes", slug, now=WALL)


def make_manager(
    *,
    episodes_dir: Path,
    every_years: int = 25,
    keep: int = 12,
    pre_destructive: bool = True,
    globs: Sequence[str] = DESTRUCTIVE_GLOBS,
    clock: FixedClock | None = None,
    bus: Any = None,
) -> SnapshotManager:
    """A manager with the usual test ports, every option overridable."""
    return SnapshotManager(
        every_years=every_years,
        keep=keep,
        pre_destructive=pre_destructive,
        destructive_globs=globs,
        episodes_dir=episodes_dir,
        clock_of=lambda: clock if clock is not None else FixedClock(WALL),
        bus_of=lambda: bus,
    )


class StubBus:
    """An `EventBus` stand-in that records what was published."""

    def __init__(self, *, fail: bool = False) -> None:
        self.published: list[Event] = []
        self.fail = fail

    async def publish(self, event: Event) -> None:
        if self.fail:
            raise RuntimeError("bus is down")
        self.published.append(event)


class RecordingBridge:
    """A `BridgePort` over another one: records calls, can fail a command."""

    def __init__(self, inner: Any, *, fail: dict[str, HubError] | None = None) -> None:
        self.inner = inner
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail = dict(fail or {})

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((name, args))
        if name in self.fail:
            raise self.fail[name]
        return await self.inner.call(name, args)

    async def health(self) -> dict[str, Any]:
        return await self.inner.health()

    def names(self) -> list[str]:
        """The commands called, in order."""
        return [name for name, _args in self.calls]

    def args_for(self, name: str) -> list[dict[str, Any]]:
        """The argument dicts of every call to `name`."""
        return [args for called, args in self.calls if called == name]


class PowerArgs(BaseModel):
    """The two fields the pre-destructive hook reads off a cast."""

    power_id: str = Field(min_length=1)
    x: int = 10
    y: int = 10


async def _noop(_ctx: ToolContext, _args: BaseModel) -> ToolResult:
    return ToolResult({})


def power_spec(name: str = "cast") -> ToolSpec:
    """An acting spec whose params carry `power_id`, like the real cast tools."""
    return ToolSpec(
        name=name,
        group="act",
        description="Test power.",
        params=PowerArgs,
        roles=None,
        acting=True,
        price_key="power",
        handler=_noop,
    )


def identity(role: Role = Role.god, god_id: str = "ignis") -> GodIdentity:
    """An identity for one role; the hook only reads `god_id`."""
    config = GodConfig(id=god_id, role=role, token_env="H11_TEST_TOKEN", persona="watcher")
    return GodIdentity(god_id=god_id, role=role, patron_kingdom_id=None, config=config)


def make_ctx(
    episode: Episode,
    bridge: Any,
    *,
    role: Role = Role.god,
    container: ServiceContainer | None = None,
    clock: FixedClock | None = None,
) -> ToolContext:
    """A tool context for one episode and bridge."""
    return ToolContext(
        god=identity(role),
        container=container if container is not None else ServiceContainer(),
        episode=episode,
        clock=clock if clock is not None else FixedClock(WALL),
        bridge=bridge,
    )


def write_balance(folder: Path, source: Path) -> Path:
    """Copy the committed `balance.toml` next to a test `gods.toml`."""
    target = Path(folder) / "balance.toml"
    shutil.copyfile(source, target)
    return target


def make_hub_config(root: Path, *, every_years: int = 25, keep: int = 12) -> HubConfig:
    """A hub config whose folders live under `root`."""
    return HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(root / "episodes"),
                "data_dir": str(root / "data"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "H11_BRIDGE_TOKEN"},
            "game": {"dir": str(root / "game"), "stats_db": str(root / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {
                "every_years": every_years,
                "keep": keep,
                "pre_destructive": True,
            },
            "obs": {
                "enabled": False,
                "url": "ws://127.0.0.1:4455",
                "password_env": "OBS_PASSWORD",
            },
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
    for task in tasks:
        try:
            await task
        except asyncio.CancelledError:
            pass
