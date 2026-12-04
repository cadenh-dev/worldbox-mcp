"""Smoke tests: every hub package imports, the CLI starts, the configs match the contracts."""

from __future__ import annotations

import importlib
import re
import sys
import textwrap
import tomllib
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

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
def probe_package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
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


def assert_config_tables(config: dict, expected: dict) -> None:
    for table, values in expected.items():
        assert values.items() <= config[table].items(), table


def test_hub_toml_matches_contracts(config_dir: Path) -> None:
    hub = load(config_dir, "hub.toml")
    assert_config_tables(
        hub,
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": "episodes",
                "data_dir": "data",
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "WORLDBOX_MCP_TOKEN"},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": "kokoro", "device": "auto", "live_playback": False},
            "images": {"backend": "local_file"},
        },
    )
    for key in ("dir", "stats_db"):
        value = hub["game"][key]
        assert isinstance(value, str)
        assert value == "auto" or bool(value)


def test_gods_example_has_two_gods_and_a_director(config_dir: Path) -> None:
    gods = load(config_dir, "gods.example.toml")["god"]
    by_id = {god["id"]: god for god in gods}
    for god_id, role in {"ignis": "god", "mira": "god", "director": "director"}.items():
        god = by_id[god_id]
        assert god["role"] == role
        assert god["token_env"] == f"AIGOD_TOKEN_{god['id'].upper()}"
        assert god["persona"]
        assert god["runner"]["enabled"] is True
    for god in gods:
        if "runner" in god:
            assert god["runner"]["major_model"] == "openai:CHOOSE_MODEL"
    ignis = by_id["ignis"]
    assert ignis["patron_kingdom"] == "auto"
    assert ({"start": 100, "max": 300, "regen_per_year": 10}).items() <= ignis["mana"].items()
    assert {
        "enabled": True,
        "routine_model": "deepseek:deepseek-chat",
        "major_model": "openai:CHOOSE_MODEL",
        "budget_usd": 2.0,
        "think_every_s": 20,
    }.items() <= ignis["runner"].items()


def test_configs_hold_no_tokens(config_dir: Path) -> None:
    """Tokens come from the environment. A literal token key in a config is a mistake."""
    for path in config_dir.glob("*.toml"):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"^\s*token\s*=", text, re.MULTILINE), path


def test_balance_toml_matches_contracts(config_dir: Path) -> None:
    balance = load(config_dir, "balance.toml")
    assert_config_tables(
        balance,
        {
            "tiers": {
                "free": 0,
                "minor": 5,
                "moderate": 20,
                "major": 50,
                "cataclysm": 120,
            },
            "power_tiers": {
                "tsar_bomba": "cataclysm",
                "grey_goo": "cataclysm",
                "meteorite*": "cataclysm",
                "dragon*": "major",
                "bless*": "minor",
            },
            "tool_tiers": {
                "observe": "free",
                "speak": "free",
                "edit_actor": "minor",
                "equip": "minor",
                "set_law": "moderate",
                "set_age": "cataclysm",
                "start_war": "major",
                "incite_rebellion": "major",
            },
            "modifiers": {
                "radius_cost_per_unit": 2,
                "pulses_cost_per_10": 1,
                "patron_discount": 0.5,
                "rival_patron_multiplier": 2.0,
            },
            "cooldowns_s": {"cataclysm": 120, "major": 30},
        },
    )
    assert {
        "tsar_bomba",
        "grey_goo",
        "meteorite*",
        "plague*",
        "zombie*",
        "acid*",
    } <= set(balance["destructive"]["powers"])


def test_importance_covers_every_event_type(config_dir: Path) -> None:
    scores = load(config_dir, "importance.toml")["importance"]
    assert [t for t in WORLDLOG_IDS + HUB_TYPES if t not in scores] == []


def test_importance_values_match_contracts(config_dir: Path) -> None:
    """Pin only the scores CONTRACTS.md section 3.4 states. Other scores may change."""
    scores = load(config_dir, "importance.toml")["importance"]
    for name, score in LISTED_IMPORTANCE.items():
        assert scores[name] == score, name
    for name, score in scores.items():
        if name.startswith("worldlog_disaster_"):
            assert score == 60, name
    assert all(isinstance(score, int) and 0 <= score <= 100 for score in scores.values())


def test_attribution_table_matches_contracts(config_dir: Path) -> None:
    attribution = load(config_dir, "importance.toml")["attribution"]
    expected = {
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
    for category, event_types in expected.items():
        assert set(event_types) <= set(attribution[category])


# f04 live check scenarios.


@pytest.fixture
def f04_ping(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    return importlib.import_module("livecheck.checks.f04_ping")


class _LiveCheckError(Exception):
    def __init__(self, code: str, *, code_only: bool = False) -> None:
        super().__init__(code)
        self.code = code if code_only else None
        self.detail = {} if code_only else {"bridge_code": code}


class _LiveCheckBridge:
    def __init__(self, *calls: tuple[str, dict | Exception]) -> None:
        self.pending = list(calls)

    async def call(self, name: str, args: dict) -> dict:
        assert self.pending, f"Unexpected call: {name}"
        expected, response = self.pending.pop(0)
        assert (name, args) == (expected, {})
        if isinstance(response, Exception):
            raise response
        return response


_UNLOADED = {
    "plugin_version": "1.2.3-rc.1+build.2",
    "game_version": "0.51.2",
    "world_loaded": False,
}
_LOADED = {**_UNLOADED, "world_loaded": True, "year": 42}
_TIME = {"year": 42, "game_time": 100.0, "paused": False, "age_id": "age_hope"}


@pytest.mark.parametrize(
    "code", ["BRIDGE_UNAVAILABLE", "UNKNOWN_COMMAND", "BUSY", "MAIN_THREAD_TIMEOUT"]
)
@pytest.mark.parametrize("code_only", [True, False])
async def test_f04_retries_until_bridge_responds(
    f04_ping: ModuleType, monkeypatch: pytest.MonkeyPatch, code: str, code_only: bool
) -> None:
    sleeps = []

    async def skip_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(f04_ping.asyncio, "sleep", skip_sleep)
    bridge = _LiveCheckBridge(
        ("aigod_ping", _LiveCheckError(code, code_only=code_only)),
        ("aigod_ping", _LOADED),
        ("aigod_ping", _LOADED),
        ("aigod_world_time", _TIME),
    )
    steps = await f04_ping.run(bridge, lambda _: True)

    assert sleeps == [1]
    assert not bridge.pending
    assert all(passed for _, passed, _ in steps)


async def test_f04_timeout_reports_last_error(
    f04_ping: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    asyncio = f04_ping.asyncio
    loop = asyncio.get_running_loop()
    timeout = asyncio.timeout(None)
    real_sleep = asyncio.sleep
    sleeps = 0

    async def expire_after_second_error(seconds: float) -> None:
        nonlocal sleeps
        sleeps += 1
        if sleeps == 2:
            timeout.reschedule(loop.time())
            await real_sleep(0)

    monkeypatch.setattr(asyncio, "timeout", lambda _: timeout)
    monkeypatch.setattr(asyncio, "sleep", expire_after_second_error)
    bridge = _LiveCheckBridge(
        ("aigod_ping", _LiveCheckError("BRIDGE_UNAVAILABLE", code_only=True)),
        ("aigod_ping", _LiveCheckError("BUSY")),
    )

    steps = await f04_ping.run(bridge, lambda _: pytest.fail("Unexpected prompt"))

    assert not bridge.pending
    assert steps == [
        ("aigod_ping", False, "aigod_ping did not respond within 180 seconds. Last error: BUSY")
    ]


async def test_f04_fails_immediately_on_non_retryable_error(
    f04_ping: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def unexpected_sleep(seconds: float) -> None:
        pytest.fail("Unexpected retry")

    monkeypatch.setattr(f04_ping.asyncio, "sleep", unexpected_sleep)
    bridge = _LiveCheckBridge(("aigod_ping", _LiveCheckError("BAD_ARGS", code_only=True)))

    steps = await f04_ping.run(bridge, lambda _: pytest.fail("Unexpected prompt"))

    assert not bridge.pending
    assert steps == [("aigod_ping", False, "BAD_ARGS")]


@pytest.mark.parametrize("version", ["01.2.3", "1.2", "1.2.3-01", "1.2.3+", None])
async def test_f04_rejects_invalid_plugin_versions(
    f04_ping: ModuleType, version: str | None
) -> None:
    bridge = _LiveCheckBridge(("aigod_ping", {**_LOADED, "plugin_version": version}))

    steps = await f04_ping.run(bridge, lambda _: pytest.fail("Unexpected prompt"))

    assert not bridge.pending
    assert steps == [("aigod_ping", False, "Invalid fields: plugin_version")]


async def test_f04_records_already_loaded_skip(f04_ping: ModuleType) -> None:
    bridge = _LiveCheckBridge(
        ("aigod_ping", _LOADED),
        ("aigod_ping", _LOADED),
        ("aigod_world_time", {**_TIME, "speed_id": None}),
    )
    questions = []

    def ask(question: str) -> bool:
        questions.append(question)
        return True

    steps = await f04_ping.run(bridge, ask)

    assert not bridge.pending
    assert ("no-world rejection", True, "skipped, world already loaded") in steps
    assert all(passed for _, passed, _ in steps)
    assert len(questions) == 2
    assert "42" in questions[-1]


@pytest.mark.parametrize("unloaded", [_UNLOADED, {**_UNLOADED, "year": None}])
@pytest.mark.parametrize("code", ["GAME_REJECTED", "GAME_CRASH"])
async def test_f04_requires_game_rejected_without_a_world(
    f04_ping: ModuleType, unloaded: dict, code: str
) -> None:
    bridge = _LiveCheckBridge(
        ("aigod_ping", unloaded),
        ("aigod_world_time", _LiveCheckError(code)),
        ("aigod_ping", _LOADED),
        ("aigod_world_time", _TIME),
    )
    steps = await f04_ping.run(bridge, lambda _: True)

    assert not bridge.pending
    assert ("no-world rejection", code == "GAME_REJECTED", code) in steps
    assert all(passed for _, passed, _ in steps) == (code == "GAME_REJECTED")


async def test_f04_requires_world_loaded_after_confirmation(f04_ping: ModuleType) -> None:
    bridge = _LiveCheckBridge(
        ("aigod_ping", _UNLOADED),
        ("aigod_world_time", _LiveCheckError("GAME_REJECTED")),
        ("aigod_ping", _UNLOADED),
    )
    steps = await f04_ping.run(bridge, lambda _: True)

    assert not bridge.pending
    assert steps[-1] == ("aigod_ping after load", False, "world_loaded=false")


@pytest.mark.parametrize("world_time_year", [43, 44])
async def test_f04_rereads_both_years_once_on_mismatch(
    f04_ping: ModuleType, world_time_year: int
) -> None:
    bridge = _LiveCheckBridge(
        ("aigod_ping", _LOADED),
        ("aigod_ping", _LOADED),
        ("aigod_world_time", {**_TIME, "year": 43}),
        ("aigod_ping", {**_LOADED, "year": 43}),
        ("aigod_world_time", {**_TIME, "year": world_time_year}),
    )
    steps = await f04_ping.run(bridge, lambda _: True)

    assert not bridge.pending
    if world_time_year == 43:
        assert all(passed for _, passed, _ in steps)
        assert steps[-1] == ("Compare game year", True, "Reported year: 43")
    else:
        assert steps[-1] == ("Compare bridge years", False, "ping=43, world_time=44")
