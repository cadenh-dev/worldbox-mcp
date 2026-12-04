"""Shared test doubles and helpers for `tests/studio/speech/`."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

from aigod.contracts.config import HubConfig
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.events import Event
from aigod.contracts.overlay import OverlayMessage
from aigod.contracts.studio import CharacterSheet, CreatedWith, Voice
from aigod.studio.tts.audio import write_silence_wav


def make_speech_hub_config(
    tmp_path: Path,
    *,
    tts_engine: str = "null",
    live_playback: bool = False,
) -> HubConfig:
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
            "tts": {"engine": tts_engine, "device": "cpu", "live_playback": live_playback},
            "images": {"backend": "local_file"},
        }
    )


def make_character_sheet(
    god_id: str = "ignis",
    *,
    name: str = "Ignis",
    color_hex: str = "#E8572A",
    engine: str = "kokoro",
    voice_id: str = "am_adam",
    speed: float = 1.0,
    pitch: float = 0.0,
) -> CharacterSheet:
    """Build a valid `CharacterSheet` for speech tests."""
    return CharacterSheet(
        god_id=god_id,
        name=name,
        title="Architect of Ash",
        domain="fire and renewal",
        personality="proud, impatient",
        appearance_prompt="deity made of embers",
        color_hex=color_hex,
        voice=Voice(engine=engine, voice_id=voice_id, speed=speed, pitch=pitch),
        catchphrases=["From ash, order."],
        portraits={},
        created_with=CreatedWith(image_backend="local_file", model="pending", seed=None),
        version=1,
    )


class FakeOverlaySink:
    """In-memory `OverlaySink` that records every sent message in order."""

    def __init__(self) -> None:
        self.messages: list[OverlayMessage] = []

    async def send(self, message: OverlayMessage) -> None:
        self.messages.append(message)


class FakeSpeechEventBus:
    """Minimal `EventBus` test double recording published events."""

    def __init__(self) -> None:
        self.events: list[Event] = []

    async def publish(self, event: Event) -> None:
        self.events.append(event)

    def subscribe(self, filter: Callable[[Event], bool] | None = None) -> AsyncIterator[Event]:
        return self._empty(filter)

    async def _empty(self, _filter: Any) -> AsyncIterator[Event]:
        if False:
            yield  # pragma: no cover


class SpyBridge:
    """Wraps a `BridgePort` and records every `(name, args)` call."""

    def __init__(self, inner: Any, *, missing: frozenset[str] = frozenset()) -> None:
        self._inner = inner
        self._missing = missing
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((name, dict(args)))
        if name in self._missing:
            # The bridge as it is before the command exists (for example g12 markers).
            raise HubError(
                HubErrorCode.INTERNAL, "unknown command", {"bridge_code": "UNKNOWN_COMMAND"}
            )
        return await self._inner.call(name, args)

    async def health(self) -> dict[str, Any]:
        return await self._inner.health()


class SpyTtsEngine:
    """Configurable `TtsEngine` double for warmup, voice, and synthesis checks."""

    def __init__(
        self,
        output_dir: Path,
        *,
        engine_name: str = "null",
        installed_voices: list[str] | None = None,
        fail_warmup: bool = False,
        warmup_error: Exception | None = None,
        accept_speed_pitch: bool = True,
        duration_s: float = 1.0,
    ) -> None:
        self._output_dir = output_dir
        self.engine_name = engine_name
        self._installed_voices = (
            list(installed_voices)
            if installed_voices is not None
            else ["null_default", "null_deep"]
        )
        self._fail_warmup = fail_warmup
        self._warmup_error = warmup_error
        self._duration_s = duration_s
        self.warmup_calls = 0
        self.voices_calls = 0
        self.synth_calls: list[tuple[str, str, float | None, float | None]] = []
        if not accept_speed_pitch:
            self.synthesize = self._synthesize_basic  # type: ignore[method-assign]

    async def warmup(self) -> None:
        self.warmup_calls += 1
        if self._warmup_error is not None:
            raise self._warmup_error
        if self._fail_warmup:
            raise HubError(HubErrorCode.INTERNAL, "simulated warmup failure")

    async def voices(self) -> list[str]:
        self.voices_calls += 1
        return list(self._installed_voices)

    async def synthesize(
        self,
        text: str,
        voice: str,
        *,
        speed: float = 1.0,
        pitch: float = 0.0,
    ) -> Path:
        self.synth_calls.append((text, voice, speed, pitch))
        dest = self._output_dir / f"spy_{len(self.synth_calls)}.wav"
        return write_silence_wav(dest, self._duration_s)

    async def _synthesize_basic(self, text: str, voice: str) -> Path:
        self.synth_calls.append((text, voice, None, None))
        dest = self._output_dir / f"spy_{len(self.synth_calls)}.wav"
        return write_silence_wav(dest, self._duration_s)
