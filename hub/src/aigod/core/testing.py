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


def make_test_config_dir(root: Path) -> Path:
    """Write a one-god `gods.toml` under `root / "config"`.

    The shape matches `config/gods.example.toml`. Tests set
    `TEST_GOD_TOKEN_ENV` and `TEST_DASHBOARD_TOKEN_ENV` with monkeypatch.
    Nothing is read from the developer's `config/` folder.
    """
    directory = Path(root) / "config"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "gods.toml").write_text(_GODS_TOML, encoding="utf-8")
    return directory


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
