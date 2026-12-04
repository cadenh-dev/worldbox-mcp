"""Smoke tests: every hub package imports, the CLI starts, the configs match the contracts."""

from __future__ import annotations

import importlib
import re
import sys
import textwrap
import tomllib
from pathlib import Path

import pytest

from aigod.core import cli

# Every package in docs/plan/ARCHITECTURE.md section 3.
PACKAGES = [
    "aigod.contracts",
    "aigod.core",
    "aigod.bridge",
    "aigod.gods",
    "aigod.mcp_server",
    "aigod.tools",
    "aigod.mana",
    "aigod.timectl",
    "aigod.events",
    "aigod.decisions",
    "aigod.snapshots",
    "aigod.stats",
    "aigod.highlights",
    "aigod.runner",
    "aigod.prompts",
    "aigod.rules",
    "aigod.memory",
    "aigod.studio.characters",
    "aigod.studio.images",
    "aigod.studio.tts",
    "aigod.studio.speech",
    "aigod.studio.cues",
    "aigod.studio.obs",
    "aigod.studio.subtitles",
    "aigod.studio.timeline",
    "aigod.studio.timelapse",
    "aigod.studio.shorts",
    "aigod.studio.thumbnails",
    "aigod.studio.music",
    "aigod.studio.writers",
    "aigod.director",
    "aigod.overlay",
    "aigod.audience",
    "aigod.lore",
    "aigod.bench",
]

# WorldLog asset ids from GAME_API.md section 3. `auto_tester` is ignored.
WORLDLOG_IDS = [
    "king_new",
    "king_left",
    "king_fled_capital",
    "king_fled_city",
    "king_dead",
    "king_killed",
    "favorite_dead",
    "favorite_killed",
    "city_new",
    "log_city_revolted",
    "diplomacy_war_ended",
    "diplomacy_war_started",
    "total_war_started",
    "alliance_new",
    "alliance_dissolved",
    "kingdom_new",
    "kingdom_destroyed",
    "kingdom_shattered",
    "kingdom_fractured",
    "kingdom_royal_clan_new",
    "kingdom_royal_clan_changed",
    "kingdom_royal_clan_dead",
    "city_destroyed",
    "worldlog_disaster_tornado",
    "worldlog_disaster_meteorite",
    "worldlog_disaster_hellspawn",
    "worldlog_disaster_earthquake",
    "worldlog_disaster_greg_abominations",
    "worldlog_disaster_ice_ones",
    "worldlog_disaster_sudden_snowman",
    "worldlog_disaster_garden_surprise",
    "worldlog_disaster_dragon_from_farlands",
    "worldlog_disaster_bandits",
    "worldlog_disaster_alien_invasion",
    "worldlog_disaster_biomass",
    "worldlog_disaster_tumor",
    "worldlog_disaster_heatwave",
    "worldlog_disaster_evil_mage",
    "worldlog_disaster_underground_necromancer",
    "worldlog_disaster_mad_thoughts",
]

# Hub event types from CONTRACTS.md section 3.2.
HUB_TYPES = [
    "episode_started",
    "episode_ended",
    "world_loaded",
    "god_action",
    "god_spoke",
    "mana_changed",
    "time_changed",
    "age_changed",
    "snapshot_taken",
    "prophecy_declared",
    "prophecy_resolved",
    "trigger_fired",
    "prayer",
    "prayer_answered",
    "bet_placed",
    "bet_settled",
    "objective_progress",
    "audience_message",
    "audience_vote_result",
    "champion_named",
    "human_action",
]

# Values from CONTRACTS.md section 3.4.
LISTED_IMPORTANCE = {
    "kingdom_destroyed": 90,
    "king_killed": 70,
    "diplomacy_war_started": 65,
    "total_war_started": 80,
    "city_destroyed": 70,
    "log_city_revolted": 60,
    "kingdom_new": 55,
    "alliance_new": 45,
    "king_new": 40,
    "city_new": 25,
    "god_spoke": 35,
    "prophecy_resolved": 75,
}


@pytest.mark.parametrize("name", PACKAGES)
def test_package_imports(name: str) -> None:
    module = importlib.import_module(name)
    assert module.__name__ == name


def test_version_is_printed(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--version"])
    assert excinfo.value.code == 0
    assert capsys.readouterr().out.strip() == "0.1.0"


def test_help_runs(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--help"])
    assert excinfo.value.code == 0
    assert "usage: aigod" in capsys.readouterr().out


def test_no_command_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main([]) == 0
    assert "usage: aigod" in capsys.readouterr().out


def test_version_falls_back_to_source_version(monkeypatch: pytest.MonkeyPatch) -> None:
    """The source version is used when the package metadata is missing."""

    def raise_not_found(name: str) -> str:
        raise cli.PackageNotFoundError(name)

    monkeypatch.setattr(cli, "version", raise_not_found)
    assert cli.package_version("aigod") == "0.1.0"


def test_discover_commands_without_package() -> None:
    with pytest.raises(ModuleNotFoundError):
        cli.discover_commands("aigod.core.no_such_commands")


def test_default_commands_package_imports() -> None:
    """The real commands package imports, so a typo cannot hide every command."""
    module = importlib.import_module(cli.COMMANDS_PACKAGE)
    assert module.__name__ == cli.COMMANDS_PACKAGE


@pytest.fixture
def probe_package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """A temporary commands package on sys.path. Yields its module name."""
    package = "aigod_probe_commands"
    package_dir = tmp_path / package
    package_dir.mkdir()
    (package_dir / "__init__.py").write_text("", encoding="utf-8")
    (package_dir / "hello.py").write_text(
        textwrap.dedent(
            """
            def register(subparsers):
                parser = subparsers.add_parser("hello", help="say hello")
                parser.set_defaults(handler=lambda args: 3)
            """
        ),
        encoding="utf-8",
    )
    (package_dir / "bare.py").write_text(
        textwrap.dedent(
            """
            def register(subparsers):
                subparsers.add_parser("bare", help="no handler")
            """
        ),
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    try:
        yield package
    finally:
        for name in [m for m in sys.modules if m.startswith(package)]:
            del sys.modules[name]


def test_command_module_is_discovered(probe_package: str) -> None:
    """A module that defines register(subparsers) is picked up without editing cli.py."""
    assert cli.discover_commands(probe_package) == ["bare", "hello"]
    parser = cli.build_parser(probe_package)
    assert "hello" in parser.format_help()


def test_main_runs_discovered_handler_and_returns_its_code(
    probe_package: str,
) -> None:
    assert cli.main(["hello"], package=probe_package) == 3


def test_command_without_handler_prints_help(
    probe_package: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """A command with no handler behaves as documented: help, exit code 0."""
    assert cli.main(["bare"], package=probe_package) == 0
    assert "usage: aigod" in capsys.readouterr().out


def load(config_dir: Path, name: str) -> dict:
    return tomllib.loads((config_dir / name).read_text(encoding="utf-8"))


def test_hub_toml_matches_contracts(config_dir: Path) -> None:
    hub = load(config_dir, "hub.toml")
    assert hub["hub"] == {
        "host": "127.0.0.1",
        "port": 8730,
        "episodes_dir": "episodes",
        "data_dir": "data",
    }
    assert hub["bridge"] == {
        "url": "http://127.0.0.1:8723",
        "token_env": "WORLDBOX_MCP_TOKEN",
    }
    assert hub["events"] == {"poll_interval_s": 1.0}
    assert hub["snapshots"] == {"every_years": 25, "keep": 12, "pre_destructive": True}
    assert hub["obs"] == {
        "enabled": False,
        "url": "ws://127.0.0.1:4455",
        "password_env": "OBS_PASSWORD",
    }
    assert hub["tts"] == {"engine": "kokoro", "live_playback": False}
    assert hub["images"] == {"backend": "local_file"}
    assert hub["game"]["dir"].endswith("worldbox")
    assert hub["game"]["stats_db"].endswith("stats.s3db")


def test_gods_example_has_two_gods_and_a_director(config_dir: Path) -> None:
    gods = load(config_dir, "gods.example.toml")["god"]
    assert [g["id"] for g in gods] == ["ignis", "mira", "director"]
    assert [g["role"] for g in gods] == ["god", "god", "director"]
    for god in gods:
        assert god["token_env"] == f"AIGOD_TOKEN_{god['id'].upper()}"
        assert god["persona"]
        assert god["runner"]["enabled"] is True
    ignis = gods[0]
    assert ignis["patron_kingdom"] == "auto"
    assert ignis["mana"] == {"start": 100, "max": 300, "regen_per_year": 10}
    assert set(ignis["runner"]) == {
        "enabled",
        "routine_model",
        "major_model",
        "budget_usd",
        "think_every_s",
    }


def test_configs_hold_no_tokens(config_dir: Path) -> None:
    """Tokens come from the environment. A literal token key in a config is a mistake."""
    for path in config_dir.glob("*.toml"):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"^\s*token\s*=", text, re.MULTILINE), path


def test_balance_toml_matches_contracts(config_dir: Path) -> None:
    balance = load(config_dir, "balance.toml")
    assert balance["tiers"] == {
        "free": 0,
        "minor": 5,
        "moderate": 20,
        "major": 50,
        "cataclysm": 120,
    }
    assert balance["power_tiers"] == {
        "tsar_bomba": "cataclysm",
        "grey_goo": "cataclysm",
        "meteorite*": "cataclysm",
        "dragon*": "major",
        "bless*": "minor",
    }
    assert balance["tool_tiers"] == {
        "observe": "free",
        "speak": "free",
        "edit_actor": "minor",
        "equip": "minor",
        "set_law": "moderate",
        "set_age": "cataclysm",
        "start_war": "major",
        "incite_rebellion": "major",
    }
    assert balance["modifiers"] == {
        "radius_cost_per_unit": 2,
        "pulses_cost_per_10": 1,
        "patron_discount": 0.5,
        "rival_patron_multiplier": 2.0,
    }
    assert balance["cooldowns_s"] == {"cataclysm": 120, "major": 30}
    assert balance["destructive"]["powers"] == [
        "tsar_bomba",
        "grey_goo",
        "meteorite*",
        "plague*",
        "zombie*",
        "acid*",
    ]


def test_importance_covers_every_event_type(config_dir: Path) -> None:
    scores = load(config_dir, "importance.toml")["importance"]
    assert [t for t in WORLDLOG_IDS + HUB_TYPES if t not in scores] == []
    assert [t for t in scores if t not in WORLDLOG_IDS + HUB_TYPES] == []


def test_importance_values_match_contracts(config_dir: Path) -> None:
    scores = load(config_dir, "importance.toml")["importance"]
    for name, value in LISTED_IMPORTANCE.items():
        assert scores[name] == value, name
    for name in WORLDLOG_IDS:
        if name.startswith("worldlog_disaster_"):
            assert scores[name] == 60, name
    assert all(isinstance(v, int) and 0 <= v <= 100 for v in scores.values())


def test_attribution_table_matches_contracts(config_dir: Path) -> None:
    attribution = load(config_dir, "importance.toml")["attribution"]
    assert attribution == {
        "disaster": [
            "worldlog_disaster_*",
            "city_destroyed",
            "king_dead",
            "kingdom_destroyed",
        ],
        "spawn_monster": [
            "king_killed",
            "favorite_killed",
            "city_destroyed",
            "kingdom_destroyed",
        ],
        "diplomacy": [
            "diplomacy_war_started",
            "diplomacy_war_ended",
            "alliance_new",
            "alliance_dissolved",
            "log_city_revolted",
            "kingdom_new",
        ],
        "blessing": ["king_new", "king_dead", "favorite_dead"],
        "curse": ["king_new", "king_dead", "favorite_dead"],
    }
