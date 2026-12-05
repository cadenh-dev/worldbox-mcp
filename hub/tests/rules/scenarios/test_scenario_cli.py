"""`aigod scenario list` and `aigod scenario run` (E3 r05)."""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any

import pytest
from rules_support import StubBridge
from scenarios_support import TOKENS, write_scenario

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core import cli
from aigod.core.episode import Episode
from aigod.core.testing import write_test_importance

scenario_command = importlib.import_module("aigod.core.commands.scenario")

HUB_TOML = """\
[hub]
host = "127.0.0.1"
port = 8730
episodes_dir = "{episodes}"
data_dir = "{data}"
[bridge]
url = "http://127.0.0.1:8723"
token_env = "WORLDBOX_MCP_TOKEN"
[game]
dir = "{game}"
stats_db = "{stats_db}"
[events]
poll_interval_s = 1.0
[snapshots]
every_years = 25
keep = 12
pre_destructive = true
[obs]
enabled = false
url = "ws://127.0.0.1:4455"
password_env = "OBS_PASSWORD"
[tts]
engine = "kokoro"
live_playback = false
[images]
backend = "local_file"
"""

# The packaged examples list ignis, mira and a director called "director" (CONTRACTS 6.6).
GODS_TOML = """
[[god]]
id = "ignis"
role = "god"
token_env = "R05_IGNIS_TOKEN"
persona = "gardener"
patron_kingdom = 1
mana = { start = 100, max = 300, regen_per_year = 10 }

[[god]]
id = "mira"
role = "god"
token_env = "R05_MIRA_TOKEN"
persona = "healer"
patron_kingdom = 2
mana = { start = 100, max = 300, regen_per_year = 10 }

[[god]]
id = "director"
role = "director"
token_env = "R05_HELIO_TOKEN"
persona = "director"
"""

SMALL_SCENARIO = """
id = "small"
title = "Small World"
world = { mode = "generate", template = "default", size = "small", seed = 11 }
speed = "x2"
max_years = 20
gods = ["ignis", "mira"]
director = "director"
"""


def config_folder(tmp_path: Path, gods_toml: str = GODS_TOML) -> Path:
    """A config folder with `hub.toml`, `gods.toml` and `importance.toml`."""
    folder = tmp_path / "config"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "hub.toml").write_text(
        HUB_TOML.format(
            episodes=(tmp_path / "episodes").as_posix(),
            data=(tmp_path / "data").as_posix(),
            game=(tmp_path / "game").as_posix(),
            stats_db=(tmp_path / "stats.s3db").as_posix(),
        ),
        encoding="utf-8",
    )
    (folder / "gods.toml").write_text(gods_toml, encoding="utf-8")
    write_test_importance(folder)
    return folder


@pytest.fixture
def config(tmp_path, monkeypatch) -> Path:
    """A valid config folder, with every test token in the environment."""
    for name, value in TOKENS.items():
        monkeypatch.setenv(name, value)
    return config_folder(tmp_path)


def world_bridge(**overrides: Any) -> StubBridge:
    """A bridge that answers the scenario run calls, with a call log."""
    handlers: dict[str, Any] = {
        "generate_world": {"scheduled": True, "zone_x": 4, "zone_y": 4},
        "load_world": {"scheduled": True, "source": "path", "path": "/saves/save1"},
        "aigod_ping": {"plugin_version": "0.6.0", "game_version": "0.51.2", "world_loaded": True},
        "list_kingdoms": {"items": [{"id": 1, "name": "Aletalda"}]},
        "dismiss_window": {"dismissed": True, "window": "welcome"},
        "set_speed": {"speed_id": "x2", "multiplier": 2.0, "previous": "x1"},
    }
    handlers.update(overrides)
    return StubBridge(**handlers)


def no_bridge(*_args: Any, **_kwargs: Any) -> Any:
    raise AssertionError("the CLI must not call the bridge here")


def run_code(config: Path, scenario_id: str = "small") -> int:
    return cli.main(["scenario", "run", scenario_id, "--dry-run", "--config-dir", str(config)])


# --- list -----------------------------------------------------------------------------------


def test_list_names_the_config_folder_and_the_packaged_examples(config, capsys) -> None:
    write_scenario(config, "small", SMALL_SCENARIO)

    code = cli.main(["scenario", "list", "--config-dir", str(config)])

    out = capsys.readouterr().out
    assert code == 0
    assert "small\tSmall World" in out
    assert "sandbox\tSandbox" in out
    assert "last_pantheon\tLast Pantheon Standing" in out


# --- dry run --------------------------------------------------------------------------------


def test_dry_run_prints_the_plan_and_touches_nothing(config, tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(scenario_command, "_make_client", no_bridge)
    monkeypatch.setattr(scenario_command, "_run_server", no_bridge)

    code = cli.main(["scenario", "run", "sandbox", "--dry-run", "--config-dir", str(config)])

    out = capsys.readouterr().out
    assert code == 0
    assert "scenario  sandbox: Sandbox" in out
    assert "generate_world zone_x=6 zone_y=6" in out
    assert "seed      1" in out
    assert "cannot apply a seed" in out
    assert "speed     x3" in out
    assert "gods      ignis, mira" in out
    assert "director  director" in out
    assert not (tmp_path / "episodes").exists()


def test_dry_run_refuses_an_unsupported_world(config, monkeypatch, capsys) -> None:
    monkeypatch.setattr(scenario_command, "_make_client", no_bridge)
    write_scenario(
        config,
        "huge",
        SMALL_SCENARIO.replace('id = "small"', 'id = "huge"').replace(
            'size = "small"', 'size = "giant"'
        ),
    )

    code = cli.main(["scenario", "run", "huge", "--dry-run", "--config-dir", str(config)])

    assert code == 1
    assert "giant" in capsys.readouterr().err


# --- gods checks ----------------------------------------------------------------------------


def test_a_scenario_god_missing_from_gods_toml_is_bad_args(config, capsys) -> None:
    write_scenario(
        config,
        "small",
        SMALL_SCENARIO.replace('gods = ["ignis", "mira"]', 'gods = ["ignis", "nix"]'),
    )

    assert run_code(config) == 1
    assert "god nix of scenario small is not in gods.toml" in capsys.readouterr().err


def test_a_scenario_god_with_the_wrong_role_is_bad_args(config, capsys) -> None:
    write_scenario(
        config,
        "small",
        SMALL_SCENARIO.replace('gods = ["ignis", "mira"]', 'gods = ["ignis", "director"]'),
    )

    assert run_code(config) == 1
    err = capsys.readouterr().err
    assert "god director of scenario small has role director, not god" in err


def test_a_disabled_scenario_god_is_bad_args(config, monkeypatch, capsys) -> None:
    monkeypatch.delenv("R05_MIRA_TOKEN")
    write_scenario(config, "small", SMALL_SCENARIO)

    assert run_code(config) == 1
    assert "god mira of scenario small is disabled: R05_MIRA_TOKEN is not set" in (
        capsys.readouterr().err
    )


def test_an_enabled_god_the_scenario_does_not_list_is_bad_args(
    tmp_path, monkeypatch, capsys
) -> None:
    for name, value in TOKENS.items():
        monkeypatch.setenv(name, value)
    extra = (
        GODS_TOML
        + """
[[god]]
id = "nix"
role = "god"
token_env = "R05_NIX_TOKEN"
persona = "trickster"
patron_kingdom = 3
mana = { start = 100, max = 300, regen_per_year = 10 }
"""
    )
    folder = config_folder(tmp_path, extra)
    write_scenario(folder, "small", SMALL_SCENARIO)

    assert run_code(folder) == 1
    err = capsys.readouterr().err
    assert "god nix is enabled in gods.toml but scenario small does not list it" in err


def test_a_director_with_the_wrong_role_is_bad_args(config, capsys) -> None:
    write_scenario(
        config,
        "small",
        SMALL_SCENARIO.replace('director = "director"', 'director = "ignis"'),
    )

    assert run_code(config) == 1
    err = capsys.readouterr().err
    assert "director ignis of scenario small has role god, not director" in err


# --- run ------------------------------------------------------------------------------------


def test_run_builds_the_world_then_creates_the_episode(config, monkeypatch, capsys) -> None:
    write_scenario(config, "small", SMALL_SCENARIO)
    bridge = world_bridge()
    served: list[tuple[Episode, Path]] = []
    monkeypatch.setattr(scenario_command, "_make_client", lambda _config: bridge)
    monkeypatch.setattr(
        scenario_command,
        "_run_server",
        lambda _config, episode, config_dir: served.append((episode, config_dir)),
    )

    code = cli.main(["scenario", "run", "small", "--config-dir", str(config)])

    out = capsys.readouterr().out
    assert code == 0
    assert [name for name, _args in bridge.calls] == [
        "generate_world",
        "aigod_ping",
        "list_kingdoms",
        "dismiss_window",
        "set_speed",
    ]
    assert bridge.calls[0][1] == {"zone_x": 4, "zone_y": 4}
    assert bridge.calls[4][1] == {"speed_id": "x2"}

    episode, served_dir = served[0]
    assert served_dir == config
    assert episode.record.scenario_id == "small"
    assert episode.record.state["scenario_seed"] == 11
    assert episode.record.episode_id.endswith("-small")
    assert Path(episode.path).is_dir()
    assert "serving 127.0.0.1:8730" in out
    # The game cannot apply a seed; the run says so instead of hiding it.
    assert "seed 11: the game cannot apply a seed" in out


def test_run_loads_a_save_and_records_no_seed(config, monkeypatch, capsys) -> None:
    write_scenario(
        config,
        "small",
        SMALL_SCENARIO.replace(
            'mode = "generate", template = "default", size = "small", seed = 11',
            'mode = "load", save = "save1"',
        ),
    )
    bridge = world_bridge()
    served: list[Episode] = []
    monkeypatch.setattr(scenario_command, "_make_client", lambda _config: bridge)
    monkeypatch.setattr(
        scenario_command, "_run_server", lambda _config, episode, _dir: served.append(episode)
    )

    code = cli.main(
        ["scenario", "run", "small", "--slug", "first-run", "--config-dir", str(config)]
    )

    assert code == 0
    assert bridge.calls[0] == ("load_world", {"path": "save1"})
    assert "seed" not in capsys.readouterr().out
    episode = served[0]
    assert "scenario_seed" not in episode.record.state
    assert episode.record.scenario_id == "small"
    assert episode.record.episode_id.endswith("-first-run")


def test_run_gives_up_when_no_world_is_playable(config, tmp_path, monkeypatch, capsys) -> None:
    write_scenario(config, "small", SMALL_SCENARIO)
    bridge = world_bridge(
        aigod_ping={"plugin_version": "0.6.0", "game_version": "0.51.2", "world_loaded": False},
    )
    served: list[Episode] = []
    clock = iter(range(0, 10_000, 60))
    monkeypatch.setattr(scenario_command, "_make_client", lambda _config: bridge)
    monkeypatch.setattr(scenario_command, "_run_server", lambda *_args: served.append(None))
    monkeypatch.setattr(scenario_command, "_now", lambda: float(next(clock)))
    monkeypatch.setattr(scenario_command, "POLL_INTERVAL_S", 0.0)

    code = cli.main(["scenario", "run", "small", "--config-dir", str(config)])

    assert code == 1
    assert "no playable world after 120 s" in capsys.readouterr().err
    assert served == []
    assert not (tmp_path / "episodes").exists()


def test_run_reports_a_bridge_refusal(config, monkeypatch, capsys) -> None:
    write_scenario(config, "small", SMALL_SCENARIO)
    bridge = world_bridge(
        generate_world=HubError(HubErrorCode.GAME_REJECTED, "MapBox.instance is null"),
    )
    served: list[Episode] = []
    monkeypatch.setattr(scenario_command, "_make_client", lambda _config: bridge)
    monkeypatch.setattr(scenario_command, "_run_server", lambda *_args: served.append(None))

    code = cli.main(["scenario", "run", "small", "--config-dir", str(config)])

    assert code == 1
    assert "MapBox.instance is null" in capsys.readouterr().err
    assert served == []


def test_run_reports_an_unknown_scenario(config, capsys) -> None:
    code = cli.main(["scenario", "run", "atlantis", "--config-dir", str(config)])

    assert code == 1
    assert "scenario atlantis not found" in capsys.readouterr().err


@pytest.mark.parametrize("dry_run", [False, True])
def test_a_bad_slug_is_refused_before_any_bridge_call(config, monkeypatch, dry_run) -> None:
    write_scenario(config, "small", SMALL_SCENARIO)
    monkeypatch.setattr(scenario_command, "_make_client", no_bridge)
    monkeypatch.setattr(scenario_command, "_run_server", no_bridge)
    argv = ["scenario", "run", "small", "--slug", "My Run", "--config-dir", str(config)]
    if dry_run:
        argv.append("--dry-run")

    assert cli.main(argv) == 1


def test_a_hub_error_from_the_server_is_a_clean_exit(config, monkeypatch, capsys) -> None:
    write_scenario(config, "small", SMALL_SCENARIO)
    bridge = world_bridge()
    monkeypatch.setattr(scenario_command, "_make_client", lambda _config: bridge)

    def refuse(_config, _episode, _config_dir):
        raise HubError(HubErrorCode.NOT_FOUND, "scenario file is gone")

    monkeypatch.setattr(scenario_command, "_run_server", refuse)

    code = cli.main(["scenario", "run", "small", "--config-dir", str(config)])

    assert code == 1
    assert "scenario file is gone" in capsys.readouterr().err
