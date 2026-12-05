"""Helpers for the prayer tests: a hub over the fake bridge, a stats stub, small doubles."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from aigod.contracts.config import HubConfig
from aigod.core.app import HubApp, build_app
from aigod.core.episode import Episode
from aigod.core.testing import make_test_config_dir
from aigod.gods.registry import DASHBOARD_TOKEN_ENV

GODS_TOML = """
[[god]]
id = "ignis"
role = "god"
token_env = "R03_IGNIS_TOKEN"
persona = "gardener"
patron_kingdom = 1
mana = { start = 100, max = 300, regen_per_year = 10 }

[[god]]
id = "nix"
role = "god"
token_env = "R03_NIX_TOKEN"
persona = "trickster"
patron_kingdom = 2
mana = { start = 3, max = 10, regen_per_year = 1 }

[[god]]
id = "watcher"
role = "observer"
token_env = "R03_WATCHER_TOKEN"
persona = "observer"
"""

TOKENS = {
    "R03_IGNIS_TOKEN": "r03-test-ignis",
    "R03_NIX_TOKEN": "r03-test-nix",
    "R03_WATCHER_TOKEN": "r03-test-watcher",
    DASHBOARD_TOKEN_ENV: "r03-test-dashboard",
    "R03_BRIDGE_TOKEN": "r03-test-bridge",
}

CELL = 4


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
    Pass `turns=True` to send acting calls through the round-robin turn gate.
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
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "R03_BRIDGE_TOKEN"},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
            "timectl": {"turns": turns, "turn_timeout_s": 60},
        }
    )
    app = build_app(config, episode=episode, episode_slug="r03-test", config_dir=cfg_dir)
    app.container.set("bridge_port", bridge)
    return app


class StubStats:
    """A `StatsReader` with canned rows: `top`, `latest` and yearly `series`.

    `kingdoms` is what `top` answers (the kingdom list); `rows` maps a kingdom id to
    its latest row; `series_rows` maps `(kingdom id, field)` to `(year, value)` rows.
    """

    def __init__(
        self,
        *,
        kingdoms: list[int] | None = None,
        rows: dict[int, dict[str, Any]] | None = None,
        series_rows: dict[tuple[int, str], list[tuple[int, int | float]]] | None = None,
    ) -> None:
        self.kingdoms = list(kingdoms or [])
        self.rows = dict(rows or {})
        self.series_rows = dict(series_rows or {})
        self.calls: list[tuple[str, ...]] = []

    def top(
        self, meta: str, field: str, n: int = 10, *, alive_only: bool = True
    ) -> list[dict[str, Any]]:
        del alive_only
        self.calls.append(("top", meta, field))
        return [
            {
                "id": kingdom_id,
                "year": 0,
                "population": self.rows.get(kingdom_id, {}).get("population", 0),
            }
            for kingdom_id in self.kingdoms[:n]
        ]

    def latest(self, meta: str, id: int) -> dict[str, Any]:
        self.calls.append(("latest", meta, str(id)))
        return dict(self.rows.get(id, {}))

    def series(
        self,
        meta: str,
        id: int,
        field: str,
        interval: int | str = "auto",
        from_year: int | None = None,
        to_year: int | None = None,
        max_points: int = 200,
    ) -> list[tuple[int, int | float]]:
        del interval, max_points
        self.calls.append(("series", meta, str(id), field))
        points = self.series_rows.get((id, field), [])
        return [
            (year, value)
            for year, value in points
            if (from_year is None or year >= from_year) and (to_year is None or year <= to_year)
        ]


def jsonl(path: Path) -> list[dict[str, Any]]:
    """Every JSON line of a log file."""
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def identity(hub: HubApp, god_id: str = "ignis") -> Any:
    registry = hub.container.get("god_registry")
    if god_id == "human":
        return registry.human_identity()
    return registry.get(god_id)


async def call(
    hub: HubApp, god_id: str, tool: str, args: dict[str, Any] | None = None
) -> dict[str, Any]:
    pipeline = hub.container.get("tool_pipeline")
    result = await pipeline.call(identity(hub, god_id), tool, args or {}, "mcp")
    return result.data


async def year_tick(hub: HubApp, year: int) -> None:
    """Report a year to the rules engine, like the year poll does."""
    await hub.container.get("rules_engine").dispatch_year(year)


def stats_port(hub: HubApp, stub: StubStats | None) -> None:
    """Install a stats reader stub (or None) for the prayer manager."""
    hub.container.set("stats_reader", stub)


def episode_of(hub: HubApp) -> Episode:
    return hub.container.get("episode")


def stored(hub: HubApp) -> dict[str, Any]:
    return json.loads((Path(episode_of(hub).path) / "rules.json").read_text(encoding="utf-8"))


def prayers_state(hub: HubApp) -> dict[str, Any]:
    return stored(hub).get("prayers", {})


def events_of(hub: HubApp, type: str) -> list[dict[str, Any]]:
    rows = jsonl(Path(episode_of(hub).path) / "events.jsonl")
    return [row for row in rows if row["type"] == type]


def mana_rows(hub: HubApp, god_id: str | None = None) -> list[dict[str, Any]]:
    rows = jsonl(Path(episode_of(hub).path) / "mana.jsonl")
    return [row for row in rows if god_id is None or row["god_id"] == god_id]


def decisions(hub: HubApp) -> list[dict[str, Any]]:
    return jsonl(Path(episode_of(hub).path) / "decisions.jsonl")


async def balance(hub: HubApp, god_id: str = "ignis") -> int:
    return await hub.container.get("mana_ledger").balance(god_id)


def manager_of(hub: HubApp) -> Any:
    return hub.container.get("prayer_manager")


async def owned_tile(bridge: Any, kingdom_id: int) -> tuple[int, int]:
    """A tile the kingdom owns, from the fake bridge's kingdom grid."""
    grid = await bridge.call("aigod_map_grid", {"layer": "kingdom", "cell": CELL})
    glyphs = [glyph for glyph, value in grid["legend"].items() if value == str(kingdom_id)]
    assert glyphs, f"kingdom {kingdom_id} is not on the grid"
    rows = grid["rows"]
    for index, line in enumerate(rows):
        column = line.find(glyphs[0])
        if column >= 0:
            band = len(rows) - 1 - index
            return column * CELL + CELL // 2, band * CELL + CELL // 2
    raise AssertionError(f"kingdom {kingdom_id} owns no cell")


def kingdom_row(
    kingdom_id: int = 1, *, population: int = 100, starving: int = 0, sick: int = 0
) -> dict[str, Any]:
    """A latest kingdom row with the columns the detection reads."""
    return {
        "id": kingdom_id,
        "population": population,
        "starving": starving,
        "sick": sick,
        "year": 0,
    }
