"""Tests for WAV duration, trimming, resampling, and -1 dBFS normalization."""

from __future__ import annotations

import array
import math
import wave
from pathlib import Path

import pytest

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.studio.tts import (
    PEAK_TARGET_DBFS,
    TARGET_CHANNELS,
    TARGET_SAMPLE_RATE,
    TARGET_SAMPLE_WIDTH,
    postprocess_wav,
    wav_duration,
    write_silence_wav,
)


def _write_synthetic_stereo_tone(
    path: Path,
    *,
    sample_rate: int = 48000,
    lead_silence_s: float = 0.25,
    tone_s: float = 0.5,
    trail_silence_s: float = 0.25,
    amplitude: float = 0.2,
    freq_hz: float = 440.0,
) -> Path:
    lead_n = int(round(lead_silence_s * sample_rate))
    tone_n = int(round(tone_s * sample_rate))
    trail_n = int(round(trail_silence_s * sample_rate))

    frames = array.array("h")
    for _ in range(lead_n):
        frames.extend((0, 0))
    for idx in range(tone_n):
        phase = 2.0 * math.pi * freq_hz * idx / sample_rate
        val = int(round(amplitude * 32767.0 * math.sin(phase)))
        frames.extend((val, val))
    for _ in range(trail_n):
        frames.extend((0, 0))

    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(frames.tobytes())
    return path


def test_write_silence_and_wav_duration(tmp_path: Path) -> None:
    wav_path = tmp_path / "silence.wav"
    write_silence_wav(wav_path, 0.65)

    assert wav_duration(wav_path) == pytest.approx(0.65, abs=1e-4)
    with wave.open(str(wav_path), "rb") as wf:
        assert wf.getnchannels() == TARGET_CHANNELS
        assert wf.getsampwidth() == TARGET_SAMPLE_WIDTH
        assert wf.getframerate() == TARGET_SAMPLE_RATE
        samples = array.array("h")
        samples.frombytes(wf.readframes(wf.getnframes()))
        assert all(sample == 0 for sample in samples)


def test_postprocess_synthetic_tone_trims_resamples_and_normalizes(tmp_path: Path) -> None:
    raw_path = _write_synthetic_stereo_tone(
        tmp_path / "raw_stereo_48k.wav",
        sample_rate=48000,
        lead_silence_s=0.25,
        tone_s=0.5,
        trail_silence_s=0.25,
        amplitude=0.15,
    )
    out_path = tmp_path / "processed.wav"
    returned_path, duration = postprocess_wav(raw_path, out_path)

    assert returned_path == out_path
    assert duration == pytest.approx(0.5, abs=0.015)
    assert wav_duration(out_path) == pytest.approx(duration, abs=1e-5)

    with wave.open(str(out_path), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == 24000
        samples = array.array("h")
        samples.frombytes(wf.readframes(wf.getnframes()))

    peak_abs = max(abs(s) for s in samples)
    peak_dbfs = 20.0 * math.log10(peak_abs / 32767.0)
    assert peak_dbfs == pytest.approx(PEAK_TARGET_DBFS, abs=0.01)


def test_postprocess_in_place_and_pitch_shift(tmp_path: Path) -> None:
    wav_path = _write_synthetic_stereo_tone(
        tmp_path / "tone.wav",
        sample_rate=24000,
        lead_silence_s=0.0,
        tone_s=0.4,
        trail_silence_s=0.0,
        amplitude=0.5,
    )
    _, duration_up = postprocess_wav(wav_path, pitch=12.0)
    # +12 semitones doubles frequency via 2x resampling -> half duration.
    assert duration_up == pytest.approx(0.2, abs=0.015)


def test_wav_duration_missing_and_corrupt(tmp_path: Path) -> None:
    with pytest.raises(HubError) as missing_exc:
        wav_duration(tmp_path / "does_not_exist.wav")
    assert missing_exc.value.code == HubErrorCode.NOT_FOUND

    bad_file = tmp_path / "bad.wav"
    bad_file.write_bytes(b"not a wav file")
    with pytest.raises(HubError) as bad_exc:
        wav_duration(bad_file)
    assert bad_exc.value.code == HubErrorCode.BAD_ARGS
