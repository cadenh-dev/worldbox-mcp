"""Helpers for the rules tests: a hub built on the fake bridge, and small doubles."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from aigod.contracts.config import HubConfig
from aigod.contracts.events import Event
from aigod.core.app import HubApp, build_app
from aigod.core.episode import Episode
from aigod.core.testing import make_test_config_dir
from aigod.gods.registry import DASHBOARD_TOKEN_ENV

GODS_TOML = """
[[god]]
id = "ignis"
role = "god"
token_env = "R01_IGNIS_TOKEN"
persona = "gardener"
patron_kingdom = 1
mana = { start = 100, max = 300, regen_per_year = 10 }

[[god]]
id = "nix"
role = "god"
token_env = "R01_NIX_TOKEN"
persona = "trickster"
patron_kingdom = 2
mana = { start = 3, max = 10, regen_per_year = 1 }

[[god]]
id = "watcher"
role = "observer"
token_env = "R01_WATCHER_TOKEN"
persona = "observer"
"""

TOKENS = {
    "R01_IGNIS_TOKEN": "r01-test-ignis",
    "R01_NIX_TOKEN": "r01-test-nix",
    "R01_WATCHER_TOKEN": "r01-test-watcher",
    DASHBOARD_TOKEN_ENV: "r01-test-dashboard",
    "R01_BRIDGE_TOKEN": "r01-test-bridge",
}


def make_hub(
    tmp_path: Path,
    monkeypatch: Any,
    bridge: Any,
    balance_source: Path,
    *,
    episode: Episode | None = None,
    turns: bool = False,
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
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "R01_BRIDGE_TOKEN"},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
            "timectl": {"turns": turns, "turn_timeout_s": 60},
        }
    )
    app = build_app(config, episode=episode, episode_slug="r01-test", config_dir=cfg_dir)
    app.container.set("bridge_port", bridge)
    return app


def jsonl(path: Path) -> list[dict[str, Any]]:
    """Every JSON line of a log file."""
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def fired_events(episode: Episode) -> list[dict[str, Any]]:
    """The `trigger_fired` rows of `events.jsonl`."""
    return [
        row for row in jsonl(Path(episode.path) / "events.jsonl") if row["type"] == "trigger_fired"
    ]


def predicate(data: dict[str, Any]) -> Any:
    """A contract `Predicate` from its JSON form."""
    from aigod.contracts.rules import Predicate

    return Predicate.model_validate(data)


class StubStats:
    """`StatsReader.latest` with canned rows. Records the calls and the thread they ran in."""

    def __init__(self, rows: dict[tuple[str, int], dict[str, Any]] | None = None) -> None:
        self.rows = dict(rows or {})
        self.calls: list[tuple[str, int]] = []
        self.threads: list[int] = []

    def latest(self, meta: str, id: int) -> dict[str, Any]:
        import threading

        self.calls.append((meta, id))
        self.threads.append(threading.get_ident())
        return dict(self.rows.get((meta, id), {}))


class StubBridge:
    """`BridgePort` with a handler per command and a call log."""

    def __init__(self, **handlers: Any) -> None:
        self.handlers = handlers
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((name, args))
        result = self.handlers[name]
        if isinstance(result, Exception):
            raise result
        return result(args) if callable(result) else result

    async def health(self) -> dict[str, Any]:
        return {"ok": True}


class Clock:
    """A monotonic clock a test moves by hand."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def make_event(**fields: Any) -> Event:
    """A valid event with test defaults. Override any field."""
    from datetime import UTC, datetime

    base: dict[str, Any] = {
        "seq": 1,
        "type": "city_destroyed",
        "source": "game",
        "year": 5,
        "game_time": 300.0,
        "wall_time": datetime(2026, 12, 4, tzinfo=UTC),
        "text": "A city fell",
        "params": {},
        "attribution": "none",
        "importance": 70,
    }
    base.update(fields)
    return Event.model_validate(base)
