"""Helpers for the scenario tests: a hub on a scenario episode and small builders.

`rules_support.py` (one folder up) holds the generic fakes: `StubBridge`, `StubStats`,
`jsonl`, `make_event`. This module adds the gods of the scenario tests and a hub whose
`episode.json` names a scenario.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from aigod.contracts.config import HubConfig
from aigod.core.app import HubApp, build_app
from aigod.core.episode import Episode
from aigod.core.testing import make_test_config_dir, write_test_importance
from aigod.gods.registry import DASHBOARD_TOKEN_ENV

# `mira` keeps `patron_kingdom = "auto"`: nobody resolves it in these tests, so she has
# no patron kingdom and her `$patron` objectives are unscorable.
GODS_TOML = """
[[god]]
id = "ignis"
role = "god"
token_env = "R05_IGNIS_TOKEN"
persona = "gardener"
patron_kingdom = 1
mana = { start = 100, max = 300, regen_per_year = 10 }

[[god]]
id = "nix"
role = "god"
token_env = "R05_NIX_TOKEN"
persona = "trickster"
patron_kingdom = 2
mana = { start = 100, max = 300, regen_per_year = 10 }

[[god]]
id = "mira"
role = "god"
token_env = "R05_MIRA_TOKEN"
persona = "healer"
patron_kingdom = "auto"
mana = { start = 100, max = 300, regen_per_year = 10 }

[[god]]
id = "helio"
role = "director"
token_env = "R05_HELIO_TOKEN"
persona = "director"

[[god]]
id = "watcher"
role = "observer"
token_env = "R05_WATCHER_TOKEN"
persona = "observer"
"""

TOKENS = {
    "R05_IGNIS_TOKEN": "r05-test-ignis",
    "R05_NIX_TOKEN": "r05-test-nix",
    "R05_MIRA_TOKEN": "r05-test-mira",
    "R05_HELIO_TOKEN": "r05-test-helio",
    "R05_WATCHER_TOKEN": "r05-test-watcher",
    DASHBOARD_TOKEN_ENV: "r05-test-dashboard",
    "R05_BRIDGE_TOKEN": "r05-test-bridge",
}

TESTLAND = """
id = "testland"
title = "Testland"
world = { mode = "generate", template = "default", size = "medium", seed = 5 }
speed = "x3"
max_years = 5
gods = ["ignis", "nix"]
director = "helio"

[[objectives]]
id = "survive"
god = "*"
predicate = { exists = { meta = "kingdom", id = "$patron" } }
check = "at_end"
points = 100
"""


def make_scenario_hub(
    tmp_path: Path,
    monkeypatch: Any,
    bridge: Any,
    balance_source: Path,
    *,
    scenario_id: str | None = None,
    scenario: str | None = None,
    episode: Episode | None = None,
) -> HubApp:
    """A hub app over the fake bridge, with `gods.toml` of this module.

    `scenario` (TOML text) is written to `<config>/scenarios/<scenario_id>.toml` and the
    episode names that id. Pass `episode` to build a second hub on the same folder (a
    restart). No `scenario_id` gives a plain sandbox episode.
    """
    cfg_dir = test_config_dir(tmp_path)
    (cfg_dir / "gods.toml").write_text(GODS_TOML, encoding="utf-8")
    write_test_importance(cfg_dir)
    shutil.copyfile(balance_source, cfg_dir / "balance.toml")
    if scenario is not None:
        assert scenario_id is not None, "a scenario text needs its id"
        write_scenario(cfg_dir, scenario_id, scenario)
    for name, value in TOKENS.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("AIGOD_CONFIG_DIR", str(cfg_dir))
    if episode is None and scenario_id is not None:
        episode = Episode.create(tmp_path / "episodes", "r05-test", scenario_id=scenario_id)
    config = HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / "episodes"),
                "data_dir": str(tmp_path / "data"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "R05_BRIDGE_TOKEN"},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
            "timectl": {"turns": False, "turn_timeout_s": 60},
        }
    )
    app = build_app(
        config,
        episode=episode,
        episode_slug=None if episode is not None else "r05-test",
        config_dir=cfg_dir,
    )
    app.container.set("bridge_port", bridge)
    return app


def test_config_dir(tmp_path: Path) -> Path:
    """The test config folder, with `gods.toml` and `importance.toml` written."""
    return make_test_config_dir(tmp_path)


def write_scenario(cfg_dir: Path, scenario_id: str, text: str) -> Path:
    """Write `<config>/scenarios/<scenario_id>.toml`."""
    folder = Path(cfg_dir) / "scenarios"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{scenario_id}.toml"
    path.write_text(text, encoding="utf-8")
    return path


def manager_of(hub: HubApp) -> Any:
    """The scenario manager of `hub`."""
    return hub.container.get("scenario_manager")


def episode_of(hub: HubApp) -> Episode:
    """The episode the hub scored."""
    return hub.container.get("episode")


def stored(hub: HubApp) -> dict[str, Any]:
    """The parsed `rules.json`."""
    path = Path(episode_of(hub).path) / "rules.json"
    return json.loads(path.read_text(encoding="utf-8"))


def scoreboard_file(hub: HubApp) -> dict[str, Any]:
    """The parsed `exports/scoreboard.json`."""
    path = Path(episode_of(hub).path) / "exports" / "scoreboard.json"
    return json.loads(path.read_text(encoding="utf-8"))


async def tick(hub: HubApp, year: int) -> None:
    """One year tick, as the engine's poll delivers it."""
    await hub.container.get("rules_engine").dispatch_year(year)


async def happen(hub: HubApp, type: str = "king_killed", **fields: Any) -> Any:
    """Publish an event and hand it to the engine, as a running hub would."""
    event = await hub.container.get("event_bus").publish_hub(type, text=type, **fields)
    await hub.container.get("rules_engine").dispatch_event(event)
    return event


async def call(
    hub: HubApp, god_id: str, tool: str, args: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Call a hub tool as `god_id` and return its payload."""
    registry = hub.container.get("god_registry")
    god = registry.human_identity() if god_id == "human" else registry.get(god_id)
    result = await hub.container.get("tool_pipeline").call(god, tool, args or {}, "mcp")
    return result.data
