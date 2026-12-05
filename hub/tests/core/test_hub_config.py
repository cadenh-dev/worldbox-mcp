"""Config loading, path expansion, and Steam auto-discovery."""

from __future__ import annotations

import ast
import inspect
import os
from pathlib import Path

import pytest

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core import config

REPO = Path(__file__).resolve().parents[3]

MINIMAL = """
[hub]
host = "127.0.0.1"
port = 8730
episodes_dir = "episodes"
data_dir = "data"

[bridge]
url = "http://127.0.0.1:8723"
token_env = "AIGOD_H01_TOKEN"

[game]
dir = "C:/Games/worldbox"
stats_db = "~/AppData/LocalLow/mkarpenko/WorldBox/stats.s3db"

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
device = "cuda"
live_playback = false

[images]
backend = "local_file"
"""


def _no_registry() -> str | None:
    raise AssertionError("registry should not be read")


def _worldbox(library: Path) -> Path:
    game = library / "steamapps" / "common" / "worldbox"
    (game / "worldbox_Data").mkdir(parents=True)
    return game


def _write_vdf(steam_root: Path, libraries: list[Path]) -> None:
    blocks: list[str] = []
    for index, library in enumerate(libraries):
        escaped = str(library).replace("\\", "\\\\").replace('"', '\\"')
        blocks.append(f'"{index}"\n{{\n"path"\t\t"{escaped}"\n}}\n')
    text = '"libraryfolders"\n{\n' + "".join(blocks) + "}\n"
    vdf = steam_root / "steamapps" / "libraryfolders.vdf"
    vdf.parent.mkdir(parents=True, exist_ok=True)
    vdf.write_text(text, encoding="utf-8")


def test_parse_library_paths_unescapes_windows_paths() -> None:
    text = '"path"\t\t"C:\\\\Program Files (x86)\\\\Steam"\n"path" "/home/me/Steam"\n'
    assert config.parse_library_paths(text) == [
        "C:\\Program Files (x86)\\Steam",
        "/home/me/Steam",
    ]


def test_expand_env_and_tilde(tmp_path: Path) -> None:
    home = tmp_path / "home"
    assert config.expand_text("~/data", home=home, environ={}) == str(home / "data")
    assert config.expand_text("${NAME}", home=home, environ={"NAME": "episodes"}) == "episodes"
    with pytest.raises(HubError) as exc:
        config.expand_text("${MISSING}", home=home, environ={})
    assert exc.value.code == HubErrorCode.BAD_ARGS
    assert "MISSING" in str(exc.value)


def test_config_dir_search_order(tmp_path: Path) -> None:
    home = tmp_path / "home"
    cwd = tmp_path / "repo" / "hub"
    cwd.mkdir(parents=True)
    parent_config = tmp_path / "repo" / "config"
    parent_config.mkdir()
    found = config.resolve_config_dir(None, cwd=cwd, home=home, environ={})
    assert found == parent_config

    local = cwd / "config"
    local.mkdir()
    found = config.resolve_config_dir(None, cwd=cwd, home=home, environ={})
    assert found == local

    env_dir = tmp_path / "from-env"
    env_dir.mkdir()
    found = config.resolve_config_dir(
        None, cwd=cwd, home=home, environ={"AIGOD_CONFIG_DIR": str(env_dir)}
    )
    assert found == env_dir

    flag = tmp_path / "flag"
    flag.mkdir()
    found = config.resolve_config_dir(
        str(flag),
        cwd=cwd,
        home=home,
        environ={"AIGOD_CONFIG_DIR": str(env_dir)},
    )
    assert found == flag


def test_explicit_game_dir_skips_steam(tmp_path: Path) -> None:
    home = tmp_path / "home"
    found = config.resolve_game_dir(
        "~/Games/worldbox",
        platform="win32",
        home=home,
        environ={},
        read_registry=_no_registry,
    )
    assert found == home / "Games" / "worldbox"
    assert found is not None
    assert not found.exists()


def test_env_game_dir(tmp_path: Path) -> None:
    target = tmp_path / "from-env"
    found = config.resolve_game_dir(
        "${AIGOD_GAME}",
        platform="linux",
        home=tmp_path / "home",
        environ={"AIGOD_GAME": str(target)},
        read_registry=_no_registry,
    )
    assert found == target


def test_windows_auto_uses_registry_then_vdf_order(tmp_path: Path) -> None:
    steam = tmp_path / "Steam"
    empty = tmp_path / "EmptyLibrary"
    full = tmp_path / "FullLibrary"
    _worldbox_without_data = empty / "steamapps" / "common" / "worldbox"
    _worldbox_without_data.mkdir(parents=True)
    game = _worldbox(full)
    _write_vdf(steam, [empty, full])
    found = config.resolve_game_dir(
        "auto",
        platform="win32",
        home=tmp_path / "home",
        environ={},
        read_registry=lambda: str(steam),
        windows_steam_default=tmp_path / "unused-default",
    )
    assert found == game


def test_windows_auto_uses_default_when_registry_is_empty(tmp_path: Path) -> None:
    steam = tmp_path / "DefaultSteam"
    game = _worldbox(steam)
    found = config.resolve_game_dir(
        "auto",
        platform="win32",
        home=tmp_path / "home",
        environ={},
        read_registry=lambda: None,
        windows_steam_default=steam,
    )
    assert found == game


def test_linux_auto_prefers_local_share_then_dot_steam(tmp_path: Path) -> None:
    home = tmp_path / "home"
    first = _worldbox(home / ".local" / "share" / "Steam")
    _worldbox(home / ".steam" / "steam")
    found = config.resolve_game_dir(
        "auto",
        platform="linux",
        home=home,
        environ={},
        read_registry=_no_registry,
    )
    assert found == first


def test_linux_auto_falls_through_to_second_root(tmp_path: Path) -> None:
    home = tmp_path / "home"
    game = _worldbox(home / ".steam" / "steam")
    found = config.resolve_game_dir(
        "auto",
        platform="linux",
        home=home,
        environ={},
        read_registry=_no_registry,
    )
    assert found == game


def test_auto_missing_returns_none(tmp_path: Path) -> None:
    steam = tmp_path / "Steam"
    (steam / "steamapps").mkdir(parents=True)
    found = config.resolve_game_dir(
        "auto",
        platform="win32",
        home=tmp_path / "home",
        environ={},
        read_registry=lambda: str(steam),
        windows_steam_default=tmp_path / "nope",
    )
    assert found is None


def test_stats_db_auto_per_os(tmp_path: Path) -> None:
    home = tmp_path / "home"
    windows = config.resolve_stats_db("auto", platform="win32", home=home, environ={})
    linux = config.resolve_stats_db("auto", platform="linux", home=home, environ={})
    assert windows == home / "AppData" / "LocalLow" / "mkarpenko" / "WorldBox" / "stats.s3db"
    assert linux == home / ".config" / "unity3d" / "mkarpenko" / "WorldBox" / "stats.s3db"


def test_relative_config_dir_is_absolute(tmp_path: Path) -> None:
    config_dir = tmp_path / "repo" / "config"
    config_dir.mkdir(parents=True)
    cwd = tmp_path / "repo" / "hub"
    cwd.mkdir()
    found = config.resolve_config_dir("../config", cwd=cwd, home=tmp_path, environ={})
    assert found == Path(os.path.abspath(config_dir))
    assert found.is_absolute()


def test_load_keeps_auto_and_cuda_device(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    config_dir = repo / "config"
    config_dir.mkdir(parents=True)
    text = MINIMAL.replace('dir = "C:/Games/worldbox"', 'dir = "auto"').replace(
        'stats_db = "~/AppData/LocalLow/mkarpenko/WorldBox/stats.s3db"',
        'stats_db = "auto"',
    )
    (config_dir / "hub.toml").write_text(text, encoding="utf-8")
    home = tmp_path / "home"
    loaded = config.load_hub_config(
        config_dir / "hub.toml",
        platform="linux",
        home=home,
        environ={},
        read_registry=_no_registry,
        windows_steam_default=tmp_path / "unused",
    )
    assert loaded.game.dir == "auto"
    assert Path(loaded.game.stats_db) == (
        home / ".config" / "unity3d" / "mkarpenko" / "WorldBox" / "stats.s3db"
    )
    assert loaded.tts.device == "cuda"
    assert loaded.tts.engine == "kokoro"


def test_load_expands_paths_against_repo_root_not_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    config_dir = repo / "config"
    config_dir.mkdir(parents=True)
    text = MINIMAL.replace(
        'episodes_dir = "episodes"',
        'episodes_dir = "${AIGOD_EPISODES}"',
    ).replace('data_dir = "data"', 'data_dir = "~/hub-data"')
    (config_dir / "hub.toml").write_text(text, encoding="utf-8")
    home = tmp_path / "home"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    loaded = config.load_hub_config(
        config_dir / "hub.toml",
        platform="linux",
        home=home,
        environ={"AIGOD_EPISODES": "custom-episodes"},
        read_registry=_no_registry,
    )
    assert Path(loaded.hub.episodes_dir) == repo / "custom-episodes"
    assert Path(loaded.hub.data_dir) == home / "hub-data"
    assert Path(loaded.game.dir) == Path("C:/Games/worldbox")


def test_committed_hub_toml_resolves_from_another_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    loaded = config.load_hub_config(
        REPO / "config" / "hub.toml",
        platform="win32",
        read_registry=_no_registry,
        windows_steam_default=tmp_path / "unused-steam",
    )
    assert Path(loaded.hub.episodes_dir) == REPO / "episodes"
    assert Path(loaded.hub.data_dir) == REPO / "data"
    assert loaded.game.dir == "auto"
    assert loaded.tts.device == "auto"
    assert Path(loaded.game.stats_db) == (
        Path.home() / "AppData" / "LocalLow" / "mkarpenko" / "WorldBox" / "stats.s3db"
    )


def test_game_dir_path_resolves_auto_over_a_tmp_steam_tree(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    config_dir = repo / "config"
    config_dir.mkdir(parents=True)
    text = MINIMAL.replace('dir = "C:/Games/worldbox"', 'dir = "auto"')
    (config_dir / "hub.toml").write_text(text, encoding="utf-8")
    steam = tmp_path / "Steam"
    game = _worldbox(steam)
    _write_vdf(steam, [steam])
    loaded = config.load_hub_config(
        config_dir / "hub.toml",
        platform="win32",
        home=tmp_path / "home",
        environ={},
        read_registry=_no_registry,
        windows_steam_default=tmp_path / "unused-steam",
    )
    assert loaded.game.dir == "auto"
    found = config.game_dir_path(
        loaded,
        platform="win32",
        home=tmp_path / "home",
        environ={},
        read_registry=lambda: str(steam),
    )
    assert found == game


def test_require_game_dir_missing_auto_raises_not_found(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    config_dir = repo / "config"
    config_dir.mkdir(parents=True)
    text = MINIMAL.replace('dir = "C:/Games/worldbox"', 'dir = "auto"')
    (config_dir / "hub.toml").write_text(text, encoding="utf-8")
    steam = tmp_path / "empty-steam"
    (steam / "steamapps").mkdir(parents=True)
    loaded = config.load_hub_config(
        config_dir / "hub.toml",
        platform="win32",
        home=tmp_path / "home",
        environ={},
        read_registry=_no_registry,
    )
    with pytest.raises(HubError) as exc:
        config.require_game_dir(
            loaded,
            platform="win32",
            home=tmp_path / "home",
            environ={},
            read_registry=lambda: str(steam),
        )
    assert exc.value.code == HubErrorCode.NOT_FOUND
    assert exc.value.message == "WorldBox folder not found; set game.dir in hub.toml"


@pytest.mark.parametrize("enabled", [False, True])
def test_load_gods_with_minimal_runner(tmp_path: Path, enabled: bool) -> None:
    gods_file = tmp_path / "gods.toml"
    gods_file.write_text(
        '[[god]]\nid = "ignis"\nrole = "god"\n'
        'token_env = "AIGOD_TOKEN_IGNIS"\npersona = "chaotic_trickster"\n'
        f"runner = {{ enabled = {str(enabled).lower()} }}\n",
        encoding="utf-8",
    )
    if enabled:
        message = "enabled runner requires routine_model, major_model, budget_usd, think_every_s"
        with pytest.raises(HubError, match=message) as exc:
            config.load_gods(gods_file, environ={})
        assert exc.value.code == HubErrorCode.BAD_ARGS
    else:
        runner = config.load_gods(gods_file, environ={}).god[0].runner
        assert runner is not None
        assert runner.enabled is False


def test_other_config_files_load(tmp_path: Path) -> None:
    gods = config.load_gods(REPO / "config" / "gods.example.toml", environ={})
    assert [god.id for god in gods.god] == ["ignis", "mira", "director"]
    balance = config.load_balance(REPO / "config" / "balance.toml", environ={})
    assert balance.tiers.cataclysm == 120
    importance = config.load_importance(REPO / "config" / "importance.toml", environ={})
    assert importance.importance["kingdom_destroyed"] == 90
    scenario = tmp_path / "demo.toml"
    scenario.write_text(
        "\n".join(
            [
                'id = "demo"',
                'title = "Demo"',
                'speed = "x1"',
                "max_years = 10",
                'gods = ["ignis"]',
                "",
                "[world]",
                'mode = "generate"',
                'template = "plains"',
                'size = "small"',
                "seed = 1",
                "",
            ]
        ),
        encoding="utf-8",
    )
    loaded = config.load_scenario(scenario, environ={})
    assert loaded.id == "demo"
    assert loaded.world.mode == "generate"


def test_winreg_import_is_inside_the_reader() -> None:
    function_source = inspect.getsource(config.read_steam_registry_path)
    assert "import winreg" in function_source
    tree = ast.parse(Path(config.__file__).read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Import):
            assert all(alias.name != "winreg" for alias in node.names)
        if isinstance(node, ast.ImportFrom):
            assert node.module != "winreg"
