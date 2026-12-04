"""Null TTS engine for tests and dry runs."""

from __future__ import annotations

import asyncio
from pathlib import Path

from aigod.studio.tts._common import CachedTtsMixin, prepare_tts_args
from aigod.studio.tts.audio import write_silence_wav
from aigod.studio.tts.device import ResolvedDevice, validate_device
from aigod.studio.tts.voices import list_voices

DEFAULT_SECONDS_PER_CHAR = 0.065


class NullTts(CachedTtsMixin):
    """Writes mono 24 kHz 16-bit silence of `0.065 s * len(text) / speed`."""

    engine_name = "null"

    def __init__(
        self,
        *,
        device: str = "auto",
        output_dir: Path | None = None,
        cache_dir: Path | None = None,
        max_cache_entries: int = 64,
        seconds_per_char: float = DEFAULT_SECONDS_PER_CHAR,
    ) -> None:
        self._init_storage(
            output_dir=output_dir,
            cache_dir=cache_dir,
            max_cache_entries=max_cache_entries,
        )
        self.device = validate_device(device)
        # Null engine is a dry-run backend and never needs a GPU.
        self.resolved_device: ResolvedDevice = "cpu"
        self.seconds_per_char = seconds_per_char

    async def warmup(self) -> None:
        """No-op warmup for the null engine."""
        return None

    async def voices(self) -> list[str]:
        """Return available null voice identifiers."""
        return list_voices(self.engine_name)

    async def synthesize(
        self,
        text: str,
        voice: str,
        *,
        speed: float = 1.0,
        pitch: float = 0.0,
    ) -> Path:
        """Write silence proportional to cleaned character count and return WAV path."""
        cleaned, valid_speed, valid_pitch = prepare_tts_args(text, voice, speed, pitch)
        duration_s = (self.seconds_per_char * len(cleaned)) / valid_speed
        return await asyncio.to_thread(
            self._run_with_cache,
            cleaned,
            voice,
            valid_speed,
            valid_pitch,
            lambda dest: write_silence_wav(dest, duration_s),
        )
