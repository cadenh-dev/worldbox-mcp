"""Text-to-speech synthesis, voice matching, WAV normalization, and caching."""

from __future__ import annotations

from pathlib import Path

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import TtsEngine
from aigod.studio.tts._common import (
    MAX_PITCH_SEMITONES,
    MAX_SPEED,
    MIN_PITCH_SEMITONES,
    MIN_SPEED,
)
from aigod.studio.tts.audio import (
    DEFAULT_TRIM_PAD_MS,
    PEAK_TARGET_DBFS,
    SILENCE_THRESHOLD_DBFS,
    TARGET_CHANNELS,
    TARGET_SAMPLE_RATE,
    TARGET_SAMPLE_WIDTH,
    peak_normalize,
    postprocess_wav,
    read_wav_mono,
    resample_linear,
    trim_silence,
    wav_duration,
    write_silence_wav,
    write_wav_mono,
)
from aigod.studio.tts.cache import TtsCache, get_tts_cache, make_cache_key
from aigod.studio.tts.device import DeviceChoice, ResolvedDevice, resolve_device, validate_device
from aigod.studio.tts.kokoro import KokoroTts
from aigod.studio.tts.null import DEFAULT_SECONDS_PER_CHAR, NullTts
from aigod.studio.tts.piper import PiperTts
from aigod.studio.tts.text import MAX_SPEECH_CHARS, clean_text
from aigod.studio.tts.voices import (
    VOICE_CATALOG,
    VoiceProfile,
    default_voice,
    list_voices,
    match_voice,
)


def create_tts_engine(
    engine: str = "kokoro",
    *,
    device: str = "auto",
    output_dir: Path | None = None,
    cache_dir: Path | None = None,
    max_cache_entries: int = 64,
    kokoro_lang_code: str = "a",
    kokoro_repo_id: str | None = None,
    piper_model_path: Path | str | None = None,
    piper_models_dir: Path | str | None = None,
    piper_config_path: Path | str | None = None,
) -> TtsEngine:
    """Instantiate a configured `TtsEngine` from plain config arguments."""
    key = engine.strip().lower()
    if key == "null":
        return NullTts(
            device=device,
            output_dir=output_dir,
            cache_dir=cache_dir,
            max_cache_entries=max_cache_entries,
        )
    if key == "kokoro":
        return KokoroTts(
            device=device,
            lang_code=kokoro_lang_code,
            repo_id=kokoro_repo_id,
            output_dir=output_dir,
            cache_dir=cache_dir,
            max_cache_entries=max_cache_entries,
        )
    if key == "piper":
        return PiperTts(
            device=device,
            model_path=piper_model_path,
            models_dir=piper_models_dir,
            config_path=piper_config_path,
            output_dir=output_dir,
            cache_dir=cache_dir,
            max_cache_entries=max_cache_entries,
        )
    raise HubError(HubErrorCode.BAD_ARGS, f"unknown tts engine: {engine}")


__all__ = [
    "DEFAULT_SECONDS_PER_CHAR",
    "DEFAULT_TRIM_PAD_MS",
    "MAX_PITCH_SEMITONES",
    "MAX_SPEECH_CHARS",
    "MAX_SPEED",
    "MIN_PITCH_SEMITONES",
    "MIN_SPEED",
    "PEAK_TARGET_DBFS",
    "SILENCE_THRESHOLD_DBFS",
    "TARGET_CHANNELS",
    "TARGET_SAMPLE_RATE",
    "TARGET_SAMPLE_WIDTH",
    "VOICE_CATALOG",
    "DeviceChoice",
    "KokoroTts",
    "NullTts",
    "PiperTts",
    "ResolvedDevice",
    "TtsCache",
    "TtsEngine",
    "VoiceProfile",
    "clean_text",
    "create_tts_engine",
    "default_voice",
    "get_tts_cache",
    "list_voices",
    "make_cache_key",
    "match_voice",
    "peak_normalize",
    "postprocess_wav",
    "read_wav_mono",
    "resample_linear",
    "resolve_device",
    "trim_silence",
    "validate_device",
    "wav_duration",
    "write_silence_wav",
    "write_wav_mono",
]
