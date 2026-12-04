"""Load hub TOML files and resolve paths.

`~` and `${ENV}` expand in string values. Relative `episodes_dir` and `data_dir`
resolve against the repository root (the parent of the config directory), not
the working directory. `game.dir` stays as written (`"auto"` or a path).
`game.stats_db` may be `"auto"` and is resolved at load.
"""

from __future__ import annotations

import os
import re
import sys
import tomllib
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from aigod.contracts.config import (
    BalanceConfig,
    GodsFile,
    HubConfig,
    ImportanceConfig,
    ScenarioConfig,
)
from aigod.contracts.errors import HubError, HubErrorCode

WINDOWS_STEAM_DEFAULT = Path("C:/Program Files (x86)/Steam")

_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_VDF_PATH_RE = re.compile(r'"path"\s+"((?:\\.|[^"\\])*)"', re.IGNORECASE)


def expand_text(value: str, *, home: Path, environ: Mapping[str, str]) -> str:
    """Expand `${ENV}` and a leading `~` in one string."""

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in environ:
            raise HubError(
                HubErrorCode.BAD_ARGS,
                f"environment variable {name} is not set",
            )
        return environ[name]

    expanded = _ENV_RE.sub(replace, value)
    if expanded == "~":
        return str(home)
    if expanded.startswith("~/") or expanded.startswith("~\\"):
        return str(home / expanded[2:])
    return expanded


def resolve_config_dir(
    explicit: str | None = None,
    *,
    cwd: Path,
    home: Path,
    environ: Mapping[str, str],
) -> Path:
    """Find the config directory.

    Search order: `--config-dir`, `$AIGOD_CONFIG_DIR`, `./config`, `../config`.
    An explicit flag or env value that is not a directory is an error.
    """
    if explicit is not None and explicit.strip() != "":
        path = _directory_candidate(explicit, cwd=cwd, home=home, environ=environ)
        if not path.is_dir():
            raise HubError(HubErrorCode.NOT_FOUND, f"config directory does not exist: {path}")
        return path
    env_value = environ.get("AIGOD_CONFIG_DIR", "").strip()
    if env_value:
        path = _directory_candidate(env_value, cwd=cwd, home=home, environ=environ)
        if not path.is_dir():
            raise HubError(HubErrorCode.NOT_FOUND, f"AIGOD_CONFIG_DIR does not exist: {path}")
        return path
    for candidate in (cwd / "config", cwd.parent / "config"):
        if candidate.is_dir():
            return candidate
    raise HubError(HubErrorCode.NOT_FOUND, "config directory not found")


def parse_library_paths(text: str) -> list[str]:
    """Return `path` values from a Steam `libraryfolders.vdf` file, in order."""
    paths: list[str] = []
    for match in _VDF_PATH_RE.finditer(text):
        raw = _unescape_vdf(match.group(1)).strip()
        if raw:
            paths.append(raw)
    return paths


def resolve_game_dir(
    raw: str,
    *,
    platform: str,
    home: Path,
    environ: Mapping[str, str],
    read_registry: Callable[[], str | None] | None = None,
    windows_steam_default: Path = WINDOWS_STEAM_DEFAULT,
    base: Path | None = None,
) -> Path | None:
    """Resolve `game.dir`.

    An explicit path is returned even when the folder is missing. `"auto"`
    returns the first WorldBox install, or None when Steam has none.
    `read_registry` is used only for Windows `"auto"` (HKCU SteamPath).
    """
    expanded = expand_text(raw, home=home, environ=environ)
    if expanded != "auto":
        return _with_base(expanded, base)
    roots = _steam_roots(
        platform=platform,
        home=home,
        environ=environ,
        read_registry=read_registry,
        windows_steam_default=windows_steam_default,
    )
    seen: set[str] = set()
    for root in roots:
        for library in _libraries(root):
            key = _path_key(library)
            if key in seen:
                continue
            seen.add(key)
            game = library / "steamapps" / "common" / "worldbox"
            if (game / "worldbox_Data").is_dir():
                return game
    return None


def resolve_stats_db(
    raw: str,
    *,
    platform: str,
    home: Path,
    environ: Mapping[str, str],
    base: Path | None = None,
) -> Path:
    """Resolve `game.stats_db`. `"auto"` picks the Unity path for `platform`."""
    expanded = expand_text(raw, home=home, environ=environ)
    if expanded == "auto":
        if _is_windows(platform):
            relative = Path("AppData") / "LocalLow" / "mkarpenko" / "WorldBox" / "stats.s3db"
        else:
            relative = Path(".config") / "unity3d" / "mkarpenko" / "WorldBox" / "stats.s3db"
        return home / relative
    return _with_base(expanded, base)


def game_dir_path(
    config: HubConfig,
    *,
    platform: str | None = None,
    home: Path | None = None,
    environ: Mapping[str, str] | None = None,
    read_registry: Callable[[], str | None] | None = None,
) -> Path | None:
    """Resolve `config.game.dir`.

    `"auto"` is the first WorldBox install, or None when Steam has none.
    Any other value is that path, even when the folder is missing.
    The stored config is not changed.
    """
    system = sys.platform if platform is None else platform
    home_dir = Path.home() if home is None else Path(home)
    env = os.environ if environ is None else environ
    registry = read_registry
    if registry is None and _is_windows(system):
        registry = read_steam_registry_path
    return resolve_game_dir(
        config.game.dir,
        platform=system,
        home=home_dir,
        environ=env,
        read_registry=registry,
    )


def require_game_dir(
    config: HubConfig,
    *,
    platform: str | None = None,
    home: Path | None = None,
    environ: Mapping[str, str] | None = None,
    read_registry: Callable[[], str | None] | None = None,
) -> Path:
    """Return the WorldBox folder, or raise when `"auto"` finds none."""
    found = game_dir_path(
        config,
        platform=platform,
        home=home,
        environ=environ,
        read_registry=read_registry,
    )
    if found is None:
        raise HubError(
            HubErrorCode.NOT_FOUND,
            "WorldBox folder not found; set game.dir in hub.toml",
        )
    return found


def read_steam_registry_path() -> str | None:
    """Return SteamPath from HKCU, or None. The winreg import stays inside Windows."""
    if not _is_windows(sys.platform):
        return None
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            value, _kind = winreg.QueryValueEx(key, "SteamPath")
    except OSError:
        return None
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    if stripped == "":
        return None
    return stripped


def load_hub_config(
    path: str | Path = "config/hub.toml",
    *,
    platform: str | None = None,
    home: Path | None = None,
    environ: Mapping[str, str] | None = None,
    read_registry: Callable[[], str | None] | None = None,
    windows_steam_default: Path | None = None,
) -> HubConfig:
    """Load `hub.toml` into `HubConfig`.

    `game.dir` stays as written after `~` and `${ENV}` expansion (`"auto"` or
    a path). `stats_db` is resolved here and is never missing. Steam lookup is
    `game_dir_path`. `read_registry` and `windows_steam_default` are accepted
    so callers can pass the same knobs they pass to the finder; this function
    does not use them.
    """
    del read_registry, windows_steam_default
    config_path = _absolute_file(path)
    system = sys.platform if platform is None else platform
    home_dir = Path.home() if home is None else Path(home)
    env = os.environ if environ is None else environ
    data = _expand_data(_read_toml(config_path), home=home_dir, environ=env)
    repo_root = config_path.parent.parent
    hub = data.get("hub")
    if isinstance(hub, dict):
        for key in ("episodes_dir", "data_dir"):
            value = hub.get(key)
            if isinstance(value, str):
                hub[key] = str(_with_base(value, repo_root))
    game = data.get("game")
    if isinstance(game, dict):
        stats_db = game.get("stats_db")
        if isinstance(stats_db, str):
            game["stats_db"] = str(
                resolve_stats_db(
                    stats_db,
                    platform=system,
                    home=home_dir,
                    environ=env,
                    base=repo_root,
                )
            )
    return _validate(HubConfig, data, config_path.name)


def load_gods(
    path: str | Path,
    *,
    home: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> GodsFile:
    """Load `gods.toml`."""
    return _load_plain(path, GodsFile, home=home, environ=environ)


def load_balance(
    path: str | Path,
    *,
    home: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> BalanceConfig:
    """Load `balance.toml`."""
    return _load_plain(path, BalanceConfig, home=home, environ=environ)


def load_importance(
    path: str | Path,
    *,
    home: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> ImportanceConfig:
    """Load `importance.toml`."""
    return _load_plain(path, ImportanceConfig, home=home, environ=environ)


def load_scenario(
    path: str | Path,
    *,
    home: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> ScenarioConfig:
    """Load one scenario file."""
    return _load_plain(path, ScenarioConfig, home=home, environ=environ)


def load_cli_config_dir(explicit: str | None = None) -> tuple[Path, HubConfig]:
    """Resolve the config directory once and load `hub.toml` from it."""
    directory = resolve_config_dir(
        explicit,
        cwd=Path.cwd(),
        home=Path.home(),
        environ=os.environ,
    )
    return directory, load_hub_config(directory / "hub.toml")


def load_cli_config(explicit: str | None = None) -> HubConfig:
    """Resolve the config directory from the CLI and load `hub.toml`."""
    return load_cli_config_dir(explicit)[1]


def _load_plain(
    path: str | Path,
    model: type[Any],
    *,
    home: Path | None,
    environ: Mapping[str, str] | None,
) -> Any:
    file_path = _absolute_file(path)
    home_dir = Path.home() if home is None else Path(home)
    env = os.environ if environ is None else environ
    data = _expand_data(_read_toml(file_path), home=home_dir, environ=env)
    return _validate(model, data, file_path.name)


def _validate(model: type[Any], data: dict[str, Any], name: str) -> Any:
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        raise HubError(HubErrorCode.BAD_ARGS, f"invalid config {name}: {exc}") from exc


def _absolute_file(path: str | Path) -> Path:
    file_path = Path(path)
    if not file_path.is_absolute():
        file_path = Path.cwd() / file_path
    return file_path


def _read_toml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise HubError(HubErrorCode.NOT_FOUND, f"config file not found: {path}")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except tomllib.TOMLDecodeError as exc:
        raise HubError(HubErrorCode.BAD_ARGS, f"invalid TOML in {path.name}: {exc}") from exc
    if not isinstance(data, dict):
        raise HubError(HubErrorCode.BAD_ARGS, f"invalid TOML in {path.name}")
    return data


def _expand_data(value: Any, *, home: Path, environ: Mapping[str, str]) -> Any:
    if isinstance(value, str):
        return expand_text(value, home=home, environ=environ)
    if isinstance(value, list):
        return [_expand_data(item, home=home, environ=environ) for item in value]
    if isinstance(value, dict):
        return {key: _expand_data(item, home=home, environ=environ) for key, item in value.items()}
    return value


def _directory_candidate(value: str, *, cwd: Path, home: Path, environ: Mapping[str, str]) -> Path:
    expanded = expand_text(value, home=home, environ=environ)
    path = Path(expanded)
    if path.is_absolute():
        return path
    # abspath normalizes ".." against the given cwd, not a later chdir.
    return Path(os.path.abspath(os.path.join(os.fspath(cwd), expanded)))


def _with_base(value: str, base: Path | None) -> Path:
    path = Path(value)
    if base is not None and not path.is_absolute():
        return base / path
    return path


def _is_windows(platform: str) -> bool:
    return platform.lower().startswith("win")


def _steam_roots(
    *,
    platform: str,
    home: Path,
    environ: Mapping[str, str],
    read_registry: Callable[[], str | None] | None,
    windows_steam_default: Path,
) -> list[Path]:
    if _is_windows(platform):
        registered = read_registry() if read_registry is not None else None
        if registered is not None and registered.strip() != "":
            expanded = expand_text(registered.strip(), home=home, environ=environ)
            return [Path(expanded)]
        return [windows_steam_default]
    return [home / ".local" / "share" / "Steam", home / ".steam" / "steam"]


def _libraries(steam_root: Path) -> list[Path]:
    listed: list[Path] = []
    vdf = steam_root / "steamapps" / "libraryfolders.vdf"
    if vdf.is_file():
        for raw in parse_library_paths(vdf.read_text(encoding="utf-8-sig")):
            listed.append(Path(raw))
    if not any(_path_key(path) == _path_key(steam_root) for path in listed):
        listed.insert(0, steam_root)
    return listed


def _unescape_vdf(value: str) -> str:
    chars: list[str] = []
    index = 0
    while index < len(value):
        if value[index] == "\\" and index + 1 < len(value):
            chars.append(value[index + 1])
            index += 2
            continue
        chars.append(value[index])
        index += 1
    return "".join(chars)


def _path_key(path: Path) -> str:
    return str(path).replace("\\", "/").casefold().rstrip("/")
