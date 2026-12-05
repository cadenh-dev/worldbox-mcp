"""Tests for `aigod.studio.recaps.voice`."""

from __future__ import annotations

from pathlib import Path

import pytest
from recaps_support import make_god_config, write_sheet

from aigod.contracts.common import Role
from aigod.contracts.config import TtsConfig
from aigod.contracts.studio import Voice
from aigod.studio.characters.store import CharacterStore
from aigod.studio.recaps.script import RecapLine, RecapLineKind
from aigod.studio.recaps.voice import GAP_S, render_audio, resolve_narrator_voice
from aigod.studio.tts import create_tts_engine, default_voice, wav_duration, write_silence_wav


def test_resolve_narrator_voice_uses_sheet_and_fallbacks(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "data")
    tts_cfg = TtsConfig(engine="kokoro", device="cpu", live_playback=False)

    # 1. No narrator in config -> [tts].engine + default_voice
    no_narrator = resolve_narrator_voice([make_god_config("ignis")], store, tts_cfg)
    assert no_narrator == Voice(
        engine="kokoro",
        voice_id=default_voice("kokoro"),
        speed=1.0,
        pitch=0.0,
    )

    # 2. Narrator in config, but no character sheet -> fallback
    narrator_cfg = [make_god_config("chronicle", role=Role.narrator)]
    no_sheet = resolve_narrator_voice(narrator_cfg, store, tts_cfg)
    assert no_sheet == Voice(
        engine="kokoro",
        voice_id=default_voice("kokoro"),
        speed=1.0,
        pitch=0.0,
    )

    # 3. Narrator with character sheet -> uses sheet voice
    custom_voice = Voice(engine="piper", voice_id="en_GB-alba-medium", speed=1.25, pitch=-2.0)
    write_sheet(store, "chronicle", "Chronicle", voice=custom_voice)
    from_sheet = resolve_narrator_voice(narrator_cfg, store, tts_cfg)
    assert from_sheet == custom_voice

    # 4. --engine override switches engine when sheet engine differs
    overridden = resolve_narrator_voice(narrator_cfg, store, tts_cfg, engine_override="null")
    assert overridden == Voice(
        engine="null",
        voice_id=default_voice("null"),
        speed=1.25,
        pitch=-2.0,
    )


@pytest.mark.asyncio
async def test_render_audio_joins_lines_with_gaps_and_timings(tmp_path: Path) -> None:
    engine = create_tts_engine("null", output_dir=tmp_path / "tts_out")
    voice = Voice(engine="null", voice_id="null_default", speed=1.0, pitch=0.0)
    lines = [
        RecapLine(RecapLineKind.opener, "Previously, in the world of the gods."),
        RecapLine(RecapLineKind.highlight, "In year 5, the city burned."),
        RecapLine(RecapLineKind.closer, "And now, the story continues."),
    ]
    out_wav = tmp_path / "exports" / "recap.wav"

    path, timings = await render_audio(lines, engine, voice, out_wav)

    assert path == out_wav
    assert out_wav.is_file()
    assert len(timings) == 3

    line_durs = [wav_duration(await engine.synthesize(line.text, voice.voice_id)) for line in lines]
    expected_total = sum(line_durs) + GAP_S * (len(lines) - 1)
    actual_total = wav_duration(out_wav)
    assert abs(actual_total - expected_total) <= 0.01

    assert timings[0].start_s == pytest.approx(0.0, abs=1e-4)
    assert timings[0].end_s == pytest.approx(line_durs[0], abs=0.005)
    assert timings[1].start_s == pytest.approx(timings[0].end_s + GAP_S, abs=0.005)
    assert timings[2].end_s == pytest.approx(actual_total, abs=0.005)


@pytest.mark.asyncio
async def test_render_audio_resamples_when_rates_differ(tmp_path: Path) -> None:
    class MixedRateEngine:
        def __init__(self) -> None:
            self._calls = 0

        async def voices(self) -> list[str]:
            return ["v"]

        async def synthesize(self, text: str, voice: str) -> Path:
            self._calls += 1
            rate = 16000 if self._calls == 1 else 48000
            dest = tmp_path / f"line_{self._calls}.wav"
            return write_silence_wav(dest, 0.5, sample_rate=rate)

    lines = [
        RecapLine(RecapLineKind.opener, "Line one"),
        RecapLine(RecapLineKind.closer, "Line two"),
    ]
    out_wav = tmp_path / "exports" / "recap.wav"
    voice = Voice(engine="null", voice_id="v", speed=1.0, pitch=0.0)

    path, timings = await render_audio(lines, MixedRateEngine(), voice, out_wav)

    assert path == out_wav
    # 0.5 s + 0.4 s gap + 0.5 s = 1.4 s
    assert wav_duration(out_wav) == pytest.approx(1.4, abs=0.01)
    assert timings[0].end_s == pytest.approx(0.5, abs=0.01)
    assert timings[1].start_s == pytest.approx(0.9, abs=0.01)
    assert timings[1].end_s == pytest.approx(1.4, abs=0.01)
