"""Shared helpers for `tests/studio/characters/`."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

from aigod.contracts.common import Emotion
from aigod.contracts.config import HubConfig
from aigod.contracts.events import Event
from aigod.contracts.studio import CharacterSheet, CreatedWith, Voice


def make_hub_config(tmp_path: Path, *, tts_engine: str = "kokoro") -> HubConfig:
    """Build a minimal `HubConfig` pointing to temp directories under `tmp_path`."""
    return HubConfig.model_validate(
        {
            "hub": {
                "host": "127.0.0.1",
                "port": 8730,
                "episodes_dir": str(tmp_path / "episodes"),
                "data_dir": str(tmp_path / "data"),
            },
            "bridge": {"url": "http://127.0.0.1:8723", "token_env": "WORLDBOX_MCP_TOKEN"},
            "game": {"dir": str(tmp_path / "game"), "stats_db": str(tmp_path / "stats.s3db")},
            "events": {"poll_interval_s": 1.0},
            "snapshots": {"every_years": 25, "keep": 12, "pre_destructive": True},
            "obs": {"enabled": False, "url": "ws://127.0.0.1:4455", "password_env": "OBS_PASSWORD"},
            "tts": {"engine": tts_engine, "live_playback": False},
            "images": {"backend": "local_file"},
        }
    )


def make_sheet(
    god_id: str = "ignis",
    *,
    name: str = "Ignis",
    title: str = "Architect of Ash",
    domain: str = "fire and renewal",
    personality: str = "proud, impatient, secretly kind",
    appearance_prompt: str = "bust portrait of a deity made of embers",
    color_hex: str = "#E8572A",
    voice_id: str = "am_adam",
    catchphrases: list[str] | None = None,
    portraits: dict[Emotion, str] | None = None,
    version: int = 1,
) -> CharacterSheet:
    """Build a valid `CharacterSheet` for tests."""
    return CharacterSheet(
        god_id=god_id,
        name=name,
        title=title,
        domain=domain,
        personality=personality,
        appearance_prompt=appearance_prompt,
        color_hex=color_hex,
        voice=Voice(engine="kokoro", voice_id=voice_id, speed=1.0, pitch=0.0),
        catchphrases=["From ash, order."] if catchphrases is None else catchphrases,
        portraits={} if portraits is None else portraits,
        created_with=CreatedWith(image_backend="local_file", model="pending", seed=None),
        version=version,
    )


class FakeEventBus:
    """Minimal `EventBus` test double recording every published event."""

    def __init__(self, *, fail_publish: bool = False) -> None:
        self.events: list[Event] = []
        self.fail_publish = fail_publish

    async def publish(self, event: Event) -> None:
        if self.fail_publish:
            raise RuntimeError("fake bus failure")
        self.events.append(event)

    def subscribe(self, filter: Callable[[Event], bool] | None = None) -> AsyncIterator[Event]:
        return self._empty(filter)

    async def _empty(self, _filter: Any) -> AsyncIterator[Event]:
        if False:
            yield  # pragma: no cover
