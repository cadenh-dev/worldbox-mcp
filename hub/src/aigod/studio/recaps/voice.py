"""Narrator voice selection and WAV assembly for recaps."""

from __future__ import annotations

import inspect
import os
import tempfile
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from aigod.contracts.common import Role
from aigod.contracts.config import GodConfig, TtsConfig
from aigod.contracts.ports import TtsEngine
from aigod.contracts.studio import Voice
from aigod.studio.characters.store import CharacterStore
from aigod.studio.recaps.script import RecapLine
from aigod.studio.tts import (
    TARGET_SAMPLE_RATE,
    default_voice,
    read_wav_mono,
    resample_linear,
    write_wav_mono,
)

GAP_S = 0.4
_REPLACE_BACKOFF_S = (0.02, 0.04, 0.06, 0.08, 0.10)


@dataclass(frozen=True)
class LineTiming:
    """Start and end times (seconds) of one line in `exports/recap.wav`."""

    start_s: float
    end_s: float


def resolve_narrator_voice(
    gods: Sequence[GodConfig],
    characters: CharacterStore,
    tts_config: TtsConfig,
    *,
    engine_override: str | None = None,
) -> Voice:
    """Select the narrator's `Voice` from config and character sheet.

    Uses the first identity with role `narrator` in `gods` and its character
    sheet `voice`. Falls back to `[tts].engine` (or `engine_override`) with
    `default_voice`, speed 1.0, and pitch 0.0.
    """
    override = engine_override.strip().lower() if engine_override else None
    fallback_engine = override or tts_config.engine

    # "First enabled narrator" means the first identity with role narrator in gods.toml.
    for entry in gods:
        if entry.role != Role.narrator:
            continue
        sheet = characters.get(entry.id)
        if sheet is None:
            break
        if override is None or sheet.voice.engine == override:
            return sheet.voice
        return Voice(
            engine=override,
            voice_id=default_voice(override),
            speed=sheet.voice.speed,
            pitch=sheet.voice.pitch,
        )

    return Voice(
        engine=fallback_engine,
        voice_id=default_voice(fallback_engine),
        speed=1.0,
        pitch=0.0,
    )


async def _synthesize_line(engine: TtsEngine, text: str, voice: Voice) -> Path:
    sig = inspect.signature(engine.synthesize)
    kwargs: dict[str, float] = {}
    if "speed" in sig.parameters:
        kwargs["speed"] = voice.speed
    if "pitch" in sig.parameters:
        kwargs["pitch"] = voice.pitch
    return await engine.synthesize(text, voice.voice_id, **kwargs)


def _atomic_write_wav(target: Path, samples: list[float], *, sample_rate: int) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        write_wav_mono(tmp_path, samples, sample_rate=sample_rate)
        for delay in _REPLACE_BACKOFF_S:
            try:
                os.replace(tmp_path, target)
                return
            except PermissionError:
                time.sleep(delay)
        os.replace(tmp_path, target)
    finally:
        tmp_path.unlink(missing_ok=True)


async def render_audio(
    lines: Sequence[RecapLine],
    engine: TtsEngine,
    voice: Voice,
    output_path: Path,
) -> tuple[Path, list[LineTiming]]:
    """Synthesize each line and join with 0.4 s silence into `output_path`."""
    target_path = Path(output_path)
    if not lines:
        _atomic_write_wav(target_path, [], sample_rate=TARGET_SAMPLE_RATE)
        return target_path, []

    joined: list[float] = []
    timings: list[LineTiming] = []
    target_rate: int | None = None
    gap_samples: list[float] = []

    for index, line in enumerate(lines):
        wav_path = await _synthesize_line(engine, line.text, voice)
        samples, rate = read_wav_mono(wav_path)
        if target_rate is None:
            target_rate = rate
            gap_samples = [0.0] * int(round(GAP_S * target_rate))
        elif rate != target_rate:
            samples = resample_linear(samples, rate, target_rate)

        start_s = len(joined) / float(target_rate)
        joined.extend(samples)
        end_s = len(joined) / float(target_rate)
        timings.append(LineTiming(start_s=start_s, end_s=end_s))

        if index + 1 < len(lines):
            joined.extend(gap_samples)

    assert target_rate is not None
    _atomic_write_wav(target_path, joined, sample_rate=target_rate)
    return target_path, timings
