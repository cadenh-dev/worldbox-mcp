"""Test doubles for hub ports."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

# A test-only name so a developer `AIGOD_TOKEN_*` value is never used.
TEST_GOD_TOKEN_ENV = "AIGOD_H01_TEST_GOD"
# h02 maps this variable to the synthetic human identity.
TEST_DASHBOARD_TOKEN_ENV = "AIGOD_DASHBOARD_TOKEN"

_GODS_TOML = """\
[[god]]
id = "ignis"
role = "god"
token_env = "AIGOD_H01_TEST_GOD"
patron_kingdom = "auto"
persona = "chaotic_trickster"
mana = { start = 100, max = 300, regen_per_year = 10 }
"""

# Used when the repository `config/importance.toml` cannot be found.
_IMPORTANCE_TOML = """\
[importance]
king_killed = 70
kingdom_destroyed = 90

[attribution]
disaster = ["worldlog_disaster_*", "city_destroyed"]
spawn_monster = ["king_killed", "favorite_killed"]
"""


def make_test_config_dir(root: Path) -> Path:
    """Write `gods.toml` and `importance.toml` under `root / "config"`.

    The shapes match `config/gods.example.toml` and `config/importance.toml`.
    Tests set `TEST_GOD_TOKEN_ENV` and `TEST_DASHBOARD_TOKEN_ENV` with
    monkeypatch. The importance file is copied from the repository `config/`
    folder when it can be found, so test scores match the real ones.
    """
    directory = Path(root) / "config"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "gods.toml").write_text(_GODS_TOML, encoding="utf-8")
    write_test_importance(directory)
    return directory


def write_test_importance(directory: Path) -> Path:
    """Write `importance.toml` into a test config folder and return its path.

    The events service needs it in every config folder (h08). Tests that build
    their own config folder call this next to writing `gods.toml`.
    """
    path = Path(directory) / "importance.toml"
    path.write_text(_importance_text(), encoding="utf-8")
    return path


def _importance_text() -> str:
    """The repository `importance.toml`, or a small valid one."""
    source = _committed_importance()
    if source is not None:
        return source.read_text(encoding="utf-8")
    return _IMPORTANCE_TOML


def _committed_importance() -> Path | None:
    """`config/importance.toml` of this checkout, or None."""
    # Source layout: <repo>/hub/src/aigod/core/testing.py
    here = Path(__file__).resolve()
    candidates = [
        here.parents[4] / "config" / "importance.toml",
        Path.cwd() / "config" / "importance.toml",
        Path.cwd().parent / "config" / "importance.toml",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


class FixedClock:
    """`Clock` whose wall time and recording time tests set directly."""

    def __init__(self, wall: datetime, rec: float | None = None) -> None:
        self._wall = wall
        self._rec = rec

    def now_wall(self) -> datetime:
        """The wall time passed to the constructor, until `advance`."""
        return self._wall

    def rec_time(self) -> float | None:
        """The recording offset, or None when the test did not set one."""
        return self._rec

    def advance(self, seconds: float) -> None:
        """Move wall time, and recording time when it is running."""
        self._wall = self._wall + timedelta(seconds=seconds)
        if self._rec is not None:
            self._rec += seconds

    def start_recording(self, at_wall: datetime) -> None:
        """Set recording time to the seconds between `at_wall` and wall time."""
        self._rec = (self._wall - at_wall).total_seconds()
