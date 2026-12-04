"""Tests for TtsEngine implementations: NullTts, KokoroTts, PiperTts."""

from __future__ import annotations

import wave
from pathlib import Path

import pytest

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import TtsEngine
from aigod.studio.tts import (
    DEFAULT_SECONDS_PER_CHAR,
    KokoroTts,
    NullTts,
    PiperTts,
    create_tts_engine,
    wav_duration,
)


def test_engines_implement_protocol(tmp_path: Path) -> None:
    for engine in (
        NullTts(output_dir=tmp_path),
        KokoroTts(output_dir=tmp_path),
        PiperTts(output_dir=tmp_path),
        create_tts_engine("null", output_dir=tmp_path),
        create_tts_engine("kokoro", output_dir=tmp_path),
        create_tts_engine("piper", output_dir=tmp_path),
    ):
        assert isinstance(engine, TtsEngine)


def test_create_tts_engine_rejects_unknown() -> None:
    with pytest.raises(HubError) as exc:
        create_tts_engine("cloud_unknown")
    assert exc.value.code == HubErrorCode.BAD_ARGS


async def test_null_tts_duration_and_wav_format(tmp_path: Path) -> None:
    engine = NullTts(output_dir=tmp_path)
    voices = await engine.voices()
    assert voices

    text = "Burn the **forest**!"  # cleans to "Burn the forest!" (16 chars)
    wav_path = await engine.synthesize(text, voices[0])

    assert wav_path.parent == tmp_path
    assert wav_path.is_file()

    expected_duration = 16 * DEFAULT_SECONDS_PER_CHAR
    assert wav_duration(wav_path) == pytest.approx(expected_duration, abs=1e-4)

    with wave.open(str(wav_path), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == 24000
        assert wf.getnframes() / wf.getframerate() == pytest.approx(expected_duration, abs=1e-4)
        raw = wf.readframes(wf.getnframes())
        assert raw == b"\x00" * len(raw)


async def test_null_tts_speed_and_validation(tmp_path: Path) -> None:
    engine = NullTts(output_dir=tmp_path)
    fast_path = await engine.synthesize("Ten chars!", "null_default", speed=2.0)
    assert wav_duration(fast_path) == pytest.approx(10 * DEFAULT_SECONDS_PER_CHAR / 2.0, abs=1e-4)

    for kwargs in (
        {"text": "***", "voice": "null_default"},
        {"text": "hello", "voice": ""},
        {"text": "hello", "voice": "null_default", "speed": 0.0},
    ):
        with pytest.raises(HubError) as exc:
            await engine.synthesize(**kwargs)
        assert exc.value.code == HubErrorCode.BAD_ARGS


async def test_piper_voices_scan_and_missing_model(tmp_path: Path) -> None:
    models_dir = tmp_path / "piper_models"
    models_dir.mkdir()
    (models_dir / "en_US-test-low.onnx").write_bytes(b"")
    (models_dir / "en_GB-test-high.onnx").write_bytes(b"")

    piper = PiperTts(models_dir=models_dir, output_dir=tmp_path)
    assert await piper.voices() == ["en_GB-test-high", "en_US-test-low"]

    no_model_piper = PiperTts(output_dir=tmp_path)
    with pytest.raises(HubError) as exc:
        await no_model_piper.synthesize("Hello", "missing_voice")
    assert exc.value.code == HubErrorCode.NOT_FOUND


async def test_kokoro_optional_extra(tmp_path: Path) -> None:
    pytest.importorskip("kokoro")
    pytest.importorskip("soundfile")
    engine = KokoroTts(output_dir=tmp_path)
    assert "am_adam" in await engine.voices()


async def test_piper_optional_extra(tmp_path: Path) -> None:
    pytest.importorskip("piper")
    engine = PiperTts(output_dir=tmp_path)
    assert await engine.voices()
