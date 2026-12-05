"""Helpers for the director tests: fake time, a recording bridge, event factories.

`RecordingBridge` is a `BridgePort` that answers the g10 camera and g11 UI
commands and keeps every call, so a director test can assert the exact
`aigod_camera_move` it asked for. The tool tests that need the whole fake game
use the `bridge` fixture from `tests/conftest.py` instead.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aigod.contracts.common import Role
from aigod.contracts.config import GodConfig, GodsFile, HubConfig
from aigod.contracts.errors import HubError
from aigod.contracts.events import Attribution, Event, EventSource

WALL = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
TOKEN_ENV = "AIGOD_P12_TOKEN"
DIRECTOR_TOKEN_ENV = "AIGOD_P12_DIRECTOR_TOKEN"


class FakeNow:
    """The monotonic source the director's timers run on; tests move it."""

    def __init__(self, start: float = 1000.0) -> None:
        self.value = start

    def __call__(self) -> float:
        """The current fake monotonic time."""
        return self.value

    def advance(self, seconds: float) -> None:
        """Move the fake clock forward."""
        self.value += seconds


class RecordingBridge:
    """A `BridgePort` that records camera and UI calls and replays answers.

    `camera` is what `aigod_camera_get` returns; a test sets it to model a
    human moving the camera. `fail` makes one command raise.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.camera: dict[str, Any] = {
            "x": 0.0,
            "y": 0.0,
            "zoom": 50.0,
            "follow_actor_id": None,
            "moving": False,
        }
        self.main_hidden = False
        self.layers: dict[str, bool] = {}
        self.fail: dict[str, HubError] = {}

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Record one command and answer it."""
        self.calls.append((name, dict(args)))
        failure = self.fail.get(name)
        if failure is not None:
            raise failure
        if name == "aigod_camera_get":
            return dict(self.camera)
        if name == "aigod_camera_move":
            self.camera.update(
                {"x": args["x"], "y": args["y"], "moving": False, "follow_actor_id": None}
            )
            if "zoom" in args:
                self.camera["zoom"] = args["zoom"]
            return {"started": True, "eta_s": args.get("duration_s", 2.0)}
        if name == "aigod_camera_follow":
            # The game clears the clean plate when a follow starts (CONTRACTS 2.10).
            self.camera.update({"follow_actor_id": args["actor_id"], "moving": False})
            self.main_hidden = False
            return {"following": True}
        if name == "aigod_camera_fit_world":
            return {"started": True}
        if name == "aigod_ui_get":
            return {"main_hidden": self.main_hidden, "layers": dict(self.layers)}
        if name == "aigod_ui_set":
            if "main_hidden" in args:
                self.main_hidden = bool(args["main_hidden"])
            if "layers" in args:
                self.layers = dict(args["layers"])
            return {"main_hidden": self.main_hidden, "layers": dict(self.layers)}
        raise AssertionError(f"unexpected bridge call: {name}")

    async def health(self) -> dict[str, Any]:
        """The bridge is up."""
        return {"ok": True}

    @property
    def names(self) -> list[str]:
        """Command names in call order."""
        return [name for name, _ in self.calls]

    def args_of(self, name: str) -> list[dict[str, Any]]:
        """The arguments of every call of `name`."""
        return [args for called, args in self.calls if called == name]

    def move_to(self, x: float, y: float) -> None:
        """Model a human moving the camera somewhere else."""
        self.camera.update({"x": x, "y": y, "moving": False})


class FakeObsPort:
    """A stand-in `ObsPort` for the `set_scene` tool."""

    def __init__(self) -> None:
        self.scenes: list[str] = []

    async def start_record(self) -> None:
        raise AssertionError("the camera tools never start a recording")

    async def stop_record(self) -> Path:
        raise AssertionError("the camera tools never stop a recording")

    async def set_scene(self, name: str) -> None:
        """Record the requested scene."""
        self.scenes.append(name)

    async def record_status(self) -> dict[str, Any]:
        """Not recording."""
        return {"recording": False}


def make_event(
    seq: int = 1,
    *,
    type: str = "king_killed",
    importance: int = 90,
    x: int | None = 30,
    y: int | None = 40,
    text: str = "King Bob of Aletalda was killed by Grug",
    params: dict[str, Any] | None = None,
    caused_by: str | None = None,
    source: EventSource = EventSource.game,
) -> Event:
    """One valid event with the fields the director reads."""
    return Event.model_validate(
        {
            "seq": seq,
            "type": type,
            "source": source,
            "year": 10,
            "game_time": 100.0,
            "wall_time": "2026-12-05T12:00:00Z",
            "rec_time": None,
            "x": x,
            "y": y,
            "text": text,
            "params": dict(params or {}),
            "caused_by": caused_by,
            "attribution": Attribution.none,
            "importance": importance,
        }
    )


def speech_event(
    seq: int = 1,
    *,
    x: int = 20,
    y: int = 25,
    duration_s: float = 10.0,
    importance: int = 35,
    god_id: str = "ignis",
) -> Event:
    """A `god_spoke` event with a focus tile, as h02 publishes it."""
    return make_event(
        seq,
        type="god_spoke",
        importance=importance,
        x=x,
        y=y,
        text=f"{god_id}: From ash, order.",
        params={"text": "From ash, order.", "emotion": "neutral", "duration_s": duration_s},
        caused_by=god_id,
        source=EventSource.hub,
    )


def spoken_line(
    seq: int = 1,
    *,
    god_id: str = "chronos",
    x: int | None = None,
    y: int | None = None,
) -> Event:
    """A `god_spoke` event, with or without a focus tile."""
    return make_event(
        seq,
        type="god_spoke",
        importance=35,
        x=x,
        y=y,
        text=f"{god_id}: And so it begins.",
        params={"text": "And so it begins.", "emotion": "neutral", "duration_s": 3.0},
        caused_by=god_id,
        source=EventSource.hub,
    )


def hub_config(tmp_path: Path, *, obs_enabled: bool = False) -> HubConfig:
    """A minimal valid `HubConfig` pointing at temporary directories."""
    config = HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / "episodes"),
                "data_dir": str(tmp_path / "data"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": TOKEN_ENV},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": obs_enabled, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PW"},
            "tts": {"engine": "kokoro", "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )
    if obs_enabled:
        return config.model_copy(
            update={
                "obs": config.obs.model_copy(
                    update={"scenes": {"main": "Main", "map": "Map", "credits": "Credits"}}
                )
            }
        )
    return config


def director_config() -> GodConfig:
    """A `gods.toml` entry for the director role."""
    return GodConfig(
        id="chronos", role=Role.director, token_env=DIRECTOR_TOKEN_ENV, persona="director"
    )


def gods_file() -> GodsFile:
    """One director god."""
    return GodsFile(god=[director_config()])
