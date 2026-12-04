"""Shared validation and caching helpers for TTS engines."""

from __future__ import annotations

import math
import os
import tempfile
import threading
import uuid
from collections.abc import Callable
from pathlib import Path

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.studio.tts.cache import TtsCache, get_tts_cache
from aigod.studio.tts.text import clean_text

MIN_SPEED = 0.5
MAX_SPEED = 2.0
MIN_PITCH_SEMITONES = -12.0
MAX_PITCH_SEMITONES = 12.0


def prepare_tts_args(
    text: str,
    voice: str,
    speed: float,
    pitch: float,
) -> tuple[str, float, float]:
    """Validate TTS arguments and normalize `text`."""
    if not isinstance(voice, str) or not voice.strip():
        raise HubError(HubErrorCode.BAD_ARGS, "voice must be a non-empty string")
    if (
        isinstance(speed, bool)
        or not isinstance(speed, (int, float))
        or not math.isfinite(speed)
        or not (MIN_SPEED <= speed <= MAX_SPEED)
    ):
        raise HubError(
            HubErrorCode.BAD_ARGS,
            f"speed must be between {MIN_SPEED} and {MAX_SPEED}",
        )
    if (
        isinstance(pitch, bool)
        or not isinstance(pitch, (int, float))
        or not math.isfinite(pitch)
        or not (MIN_PITCH_SEMITONES <= pitch <= MAX_PITCH_SEMITONES)
    ):
        raise HubError(
            HubErrorCode.BAD_ARGS,
            f"pitch must be between {MIN_PITCH_SEMITONES:g} and +{MAX_PITCH_SEMITONES:g} semitones",
        )
    cleaned = clean_text(text)
    if not cleaned:
        raise HubError(HubErrorCode.BAD_ARGS, "speech text is empty after cleanup")
    return cleaned, float(speed), float(pitch)


def allocate_output_path(output_dir: Path | None, prefix: str) -> Path:
    """Return a writable `.wav` path under `output_dir` or the system temp dir."""
    base_dir = (
        Path(output_dir) if output_dir is not None else Path(tempfile.gettempdir()) / "aigod_tts"
    )
    base_dir.mkdir(parents=True, exist_ok=True)
    return base_dir / f"{prefix}_{uuid.uuid4().hex[:12]}.wav"


def allocate_temp_wav(parent_dir: Path | None = None) -> Path:
    """Allocate a closed temporary `.wav` path for intermediate synthesis."""
    if parent_dir is not None:
        parent_dir.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".tts_raw_", suffix=".wav", dir=parent_dir)
    os.close(fd)
    return Path(name)


class CachedTtsMixin:
    """Optional `TtsCache` integration shared by all TTS engines."""

    engine_name: str
    output_dir: Path | None
    cache: TtsCache | None
    _synth_lock: threading.RLock

    def _init_storage(
        self,
        *,
        output_dir: Path | None,
        cache_dir: Path | None,
        max_cache_entries: int,
    ) -> None:
        self.output_dir = Path(output_dir) if output_dir is not None else None
        self.cache = (
            get_tts_cache(cache_dir, max_entries=max_cache_entries)
            if cache_dir is not None
            else None
        )
        self._synth_lock = threading.RLock()

    def _run_with_cache(
        self,
        text: str,
        voice: str,
        speed: float,
        pitch: float,
        producer: Callable[[Path], None],
        *,
        model_id: str = "",
    ) -> Path:
        if self.cache is not None:
            cached = self.cache.get(
                self.engine_name,
                voice,
                speed,
                pitch,
                text,
                model_id=model_id,
                count_miss=False,
            )
            if cached is not None:
                return cached
            with self._synth_lock:
                cached = self.cache.get(
                    self.engine_name, voice, speed, pitch, text, model_id=model_id
                )
                if cached is not None:
                    return cached
                tmp_path = allocate_temp_wav(self.cache.cache_dir)
                try:
                    producer(tmp_path)
                    return self.cache.put(
                        self.engine_name,
                        voice,
                        speed,
                        pitch,
                        text,
                        tmp_path,
                        model_id=model_id,
                        move=True,
                    )
                finally:
                    tmp_path.unlink(missing_ok=True)

        with self._synth_lock:
            out_path = allocate_output_path(self.output_dir, self.engine_name)
            try:
                producer(out_path)
            except Exception:
                out_path.unlink(missing_ok=True)
                raise
            return out_path
