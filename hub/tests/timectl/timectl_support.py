"""Shared helpers for the h07 timectl tests: app factory, bus recorder, act tool."""

from __future__ import annotations

from datetime import UTC, datetime
from itertools import count
from pathlib import Path
from typing import Any

import pytest

from aigod.contracts.common import ContractModel
from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.app import HubApp, build_app
from aigod.core.container import ServiceContainer
from aigod.core.testing import FixedClock, write_test_importance
from aigod.gods.registry import DASHBOARD_TOKEN_ENV
from aigod.tools._registry import ToolResult, ToolSpec

WALL = datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC)

FULL_GODS = """
[[god]]
id = "ignis"
role = "god"
token_env = "H07_IGNIS_TOKEN"
persona = "gardener"

[[god]]
id = "mira"
role = "god"
token_env = "H07_MIRA_TOKEN"
persona = "trickster"

[[god]]
id = "boss"
role = "director"
token_env = "H07_BOSS_TOKEN"
persona = "host"

[[god]]
id = "watcher"
role = "observer"
token_env = "H07_WATCHER_TOKEN"
persona = "lore"
"""

GODS_ONLY = """
[[god]]
id = "ignis"
role = "god"
token_env = "H07_IGNIS_TOKEN"
persona = "gardener"

[[god]]
id = "mira"
role = "god"
token_env = "H07_MIRA_TOKEN"
persona = "trickster"

[[god]]
id = "terra"
role = "god"
token_env = "H07_TERRA_TOKEN"
persona = "gardener"
"""

TOKENS = {
    "H07_IGNIS_TOKEN": "h07-ignis-token",
    "H07_MIRA_TOKEN": "h07-mira-token",
    "H07_TERRA_TOKEN": "h07-terra-token",
    "H07_BOSS_TOKEN": "h07-boss-token",
    "H07_WATCHER_TOKEN": "h07-watcher-token",
}

DASHBOARD_TOKEN = "h07-dashboard-token"

_COUNTER = count(1)


class RecordingBus:
    """An `event_bus` port that keeps every published event."""

    def __init__(self) -> None:
        self.events: list[Any] = []

    async def publish(self, event: Any) -> None:
        self.events.append(event)


class ActArgs(ContractModel):
    x: int = 0


def add_act_tool(app: HubApp, *, fail_for: tuple[str, ...] = ()) -> None:
    """Register one acting test tool, so turn-gate calls have something to gate."""

    async def handler(ctx: Any, args: ActArgs) -> ToolResult:
        if ctx.god.god_id in fail_for:
            raise HubError(HubErrorCode.GAME_REJECTED, "game refused")
        return ToolResult({"acted": True, "god": ctx.god.god_id, "x": args.x})

    app.container.get("tool_registry").add(
        ToolSpec(
            name="h07_test_act",
            group="act",
            description="h07 test action.",
            params=ActArgs,
            roles=None,
            acting=True,
            price_key=None,
            handler=handler,
        )
    )


def build_hub(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bridge: Any,
    *,
    turns: bool = False,
    turn_timeout_s: float = 60.0,
    auto_apply_every_s: float = 30.0,
    gods_toml: str = FULL_GODS,
    with_bus: bool = True,
    wall: datetime = WALL,
) -> HubApp:
    """Build a full hub app over the fake bridge, with a `FixedClock` installed."""
    n = next(_COUNTER)
    cfg_dir = tmp_path / f"config-{n}"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "gods.toml").write_text(gods_toml, encoding="utf-8")
    write_test_importance(cfg_dir)
    monkeypatch.setenv("AIGOD_CONFIG_DIR", str(cfg_dir))
    for env, token in TOKENS.items():
        monkeypatch.setenv(env, token)
    monkeypatch.setenv(DASHBOARD_TOKEN_ENV, DASHBOARD_TOKEN)
    config = HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / f"episodes-{n}"),
                "data_dir": str(tmp_path / f"data-{n}"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "H07_BRIDGE_TOKEN"},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
            "timectl": {
                "turns": turns,
                "turn_timeout_s": turn_timeout_s,
                "auto_apply_every_s": auto_apply_every_s,
            },
        }
    )
    app = build_app(config, episode_slug=f"h07-{n}", config_dir=cfg_dir)
    app.container.set("bridge_port", bridge)
    app.container.set("clock", FixedClock(wall))
    if with_bus:
        app.container.set("event_bus", RecordingBus())
    return app


def container_with_clock(clock: FixedClock) -> ServiceContainer:
    """A minimal container for arbiter unit tests."""
    container = ServiceContainer()
    container.set("clock", clock)
    return container
