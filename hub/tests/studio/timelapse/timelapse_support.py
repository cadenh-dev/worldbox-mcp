"""Helpers for the timelapse tests: config folder, episodes, fakes, events.

Test modules import these by bare name (`from timelapse_support import ...`);
`hub/tests` has no `__init__.py` files, so every helper basename is unique
across the test tree (E2 rule).
"""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image

from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event
from aigod.core.config import load_cli_config
from aigod.core.episode import Episode
from aigod.core.testing import make_test_config_dir
from aigod.studio.timelapse.frames import (
    DIRECT_MODE,
    append_record,
    captured_record,
    frames_path,
    relative_frame_path,
    write_frame,
)

WALL = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
# Enough of a PNG for the code that only has to move bytes to a file.
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
TINY_PNG = PNG_MAGIC + b"timelapse frame"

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
enabled = {obs_enabled}
url = "ws://127.0.0.1:4455"
password_env = "OBS_PASSWORD"
{obs_scenes}
[tts]
engine = "kokoro"
live_playback = false
[images]
backend = "local_file"
"""


def make_config_dir(
    root: Path,
    *,
    obs_enabled: bool = False,
    map_scene: str | None = None,
) -> Path:
    """A test config folder whose `hub.toml` points every path inside `root`."""
    config_dir = make_test_config_dir(root)
    scenes = "" if map_scene is None else f'[obs.scenes]\nmap = "{map_scene}"'
    (config_dir / "hub.toml").write_text(
        HUB_TOML.format(
            episodes=(root / "episodes").as_posix(),
            data=(root / "data").as_posix(),
            game=(root / "game").as_posix(),
            stats_db=(root / "stats.s3db").as_posix(),
            obs_enabled="true" if obs_enabled else "false",
            obs_scenes=scenes,
        ),
        encoding="utf-8",
    )
    return config_dir


def load_test_config(config_dir: Path) -> HubConfig:
    """`hub.toml` from `make_config_dir`, as the hub reads it."""
    return load_cli_config(str(config_dir))


def make_episode(root: Path, slug: str = "demo") -> Episode:
    """A fresh episode folder under `root / 'episodes'`."""
    return Episode.create(root / "episodes", slug, now=WALL)


def make_event(year: int, *, seq: int = 1, text: str = "A year passed") -> Event:
    """One normalized game event in `year`."""
    return Event.model_validate(
        {
            "seq": seq,
            "type": "time_changed",
            "source": "game",
            "year": year,
            "game_time": float(year) * 100.0,
            "wall_time": "2026-12-05T12:00:00Z",
            "text": text,
            "params": {},
            "caused_by": "nature",
            "attribution": "none",
            "importance": 10,
        }
    )


def make_png(width: int, height: int, color: tuple[int, int, int] = (40, 80, 120)) -> bytes:
    """A real, tiny PNG of `width` x `height`."""
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buffer, format="PNG")
    return buffer.getvalue()


async def log_capture(
    episode: Episode,
    year: int,
    png: bytes | None = None,
    *,
    wall: datetime = WALL,
    mode: str = DIRECT_MODE,
) -> Path:
    """Write a frame file and its log line, the way the service does."""
    data = TINY_PNG if png is None else png
    path = write_frame(episode, year, data)
    await append_record(
        episode,
        captured_record(year, file=relative_frame_path(year), wall_time=wall, mode=mode),
    )
    return path


def frame_log(episode: Episode) -> list[dict[str, Any]]:
    """The parsed `frames.jsonl` lines, in file order."""
    path = frames_path(episode)
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


class FakeObsController:
    """A fake `ObsController`: the recording state, the scene, and injected failures."""

    def __init__(
        self,
        *,
        recording: bool = False,
        scene: str | None = "Main",
        status_error: str | None = None,
        current_scene_error: str | None = None,
        fail_set_scene: str | None = None,
    ) -> None:
        self.recording = recording
        self.scene = scene
        self.status_error = status_error
        self.current_scene_error = current_scene_error
        self.fail_set_scene = fail_set_scene
        self.status_calls = 0
        self.set_calls: list[str] = []

    async def record_status(self) -> dict[str, Any]:
        """The recording state, or the injected error."""
        self.status_calls += 1
        if self.status_error:
            raise HubError(HubErrorCode.BRIDGE_UNAVAILABLE, self.status_error)
        return {"recording": self.recording, "paused": False, "output_path": None}

    async def current_scene(self) -> str | None:
        """The scene OBS shows, or the injected error."""
        if self.current_scene_error:
            raise HubError(HubErrorCode.BRIDGE_UNAVAILABLE, self.current_scene_error)
        return self.scene

    async def set_scene(self, name: str) -> None:
        """Switch the scene, or fail for `fail_set_scene`."""
        self.set_calls.append(name)
        if self.fail_set_scene == name:
            raise HubError(HubErrorCode.BAD_ARGS, f"no scene named {name}")
        self.scene = name


class FlakyBridge:
    """A `BridgePort` that fails one command on purpose."""

    def __init__(self, inner: Any, *, fail_on: str) -> None:
        self._inner = inner
        self._fail_on = fail_on
        self.calls: list[str] = []

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Forward to `inner`, raising for the command under test."""
        self.calls.append(name)
        if name == self._fail_on:
            raise HubError(HubErrorCode.GAME_REJECTED, f"simulated failure on {name}")
        return await self._inner.call(name, args)

    async def health(self) -> dict[str, Any]:
        """Forward the health call."""
        return await self._inner.health()


class FakeBus:
    """A minimal `EventBus`: replay `events` once, then end the stream."""

    def __init__(self, events: list[Event]) -> None:
        self.events = list(events)
        self.filters: list[Any] = []

    def subscribe(self, filter: Any = None) -> Any:
        """Remember the filter and return the prepared stream."""
        self.filters.append(filter)
        accepted = [event for event in self.events if filter is None or filter(event)]

        async def stream() -> Any:
            for event in accepted:
                yield event

        return stream()
