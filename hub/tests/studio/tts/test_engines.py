"""Tests for TtsEngine implementations: NullTts, KokoroTts, PiperTts."""

from __future__ import annotations

import array
import logging
import math
import sys
import threading
import types
import wave
from pathlib import Path
from typing import Any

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


async def test_null_tts_speed_pitch_bounds_and_warmup(tmp_path: Path) -> None:
    engine = NullTts(device="cuda", output_dir=tmp_path)
    await engine.warmup()

    # Exact boundary values succeed.
    slow_path = await engine.synthesize("Ten chars!", "null_default", speed=0.5, pitch=-12.0)
    fast_path = await engine.synthesize("Ten chars!", "null_default", speed=2.0, pitch=12.0)
    assert wav_duration(slow_path) == pytest.approx(10 * DEFAULT_SECONDS_PER_CHAR / 0.5, abs=1e-4)
    assert wav_duration(fast_path) == pytest.approx(10 * DEFAULT_SECONDS_PER_CHAR / 2.0, abs=1e-4)

    for kwargs in (
        {"text": "***", "voice": "null_default"},
        {"text": "hello", "voice": ""},
        {"text": "hello", "voice": "null_default", "speed": 0.0},
        {"text": "hello", "voice": "null_default", "speed": 0.49},
        {"text": "hello", "voice": "null_default", "speed": 2.01},
        {"text": "hello", "voice": "null_default", "speed": float("nan")},
        {"text": "hello", "voice": "null_default", "speed": float("inf")},
        {"text": "hello", "voice": "null_default", "pitch": -12.1},
        {"text": "hello", "voice": "null_default", "pitch": 12.1},
        {"text": "hello", "voice": "null_default", "pitch": float("nan")},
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

    single_model = tmp_path / "solo.onnx"
    single_model.write_bytes(b"")
    assert await PiperTts(model_path=single_model, output_dir=tmp_path).voices() == ["solo"]

    empty_dir = tmp_path / "empty_models"
    empty_dir.mkdir()
    assert await PiperTts(models_dir=empty_dir, output_dir=tmp_path).voices() == []

    no_model_piper = PiperTts(output_dir=tmp_path)
    assert await no_model_piper.voices() == []
    with pytest.raises(HubError) as exc:
        await no_model_piper.synthesize("Hello", "missing_voice")
    assert exc.value.code == HubErrorCode.NOT_FOUND


def _tone_samples(count: int = 4800, *, sample_rate: int = 24000, amp: float = 0.25) -> list[float]:
    return [amp * math.sin(2.0 * math.pi * 440.0 * idx / sample_rate) for idx in range(count)]


def _write_pcm16_wav(path: Path, samples: list[float], sample_rate: int) -> None:
    pcm = array.array("h", (max(-32768, min(32767, int(round(s * 32767.0)))) for s in samples))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())


class _FakeTensor:
    def __init__(self, data: list[float]) -> None:
        self._data = data

    def detach(self) -> _FakeTensor:
        return self

    def cpu(self) -> _FakeTensor:
        return self

    def numpy(self) -> _FakeTensor:
        return self

    def tolist(self) -> list[float]:
        return list(self._data)


def _install_fake_kokoro(
    monkeypatch: pytest.MonkeyPatch,
    *,
    cuda_available: bool = False,
    old_signature: bool = False,
    chunks: list[Any] | None = None,
    init_error: Exception | None = None,
) -> dict[str, Any]:
    calls: dict[str, Any] = {
        "init": [],
        "synth": [],
        "to": [],
        "synth_threads": [],
    }

    fake_torch = types.ModuleType("torch")
    fake_torch.cuda = types.SimpleNamespace(is_available=lambda: cuda_available)  # type: ignore[attr-defined]

    class _FakeModel:
        def to(self, device: str) -> None:
            calls["to"].append(device)

    class _FakeKPipeline:
        def __init__(
            self,
            *,
            lang_code: str,
            device: str | None = None,
            repo_id: str | None = None,
        ) -> None:
            if init_error is not None:
                raise init_error
            if old_signature and device is not None:
                raise TypeError("KPipeline() got an unexpected keyword argument 'device'")
            calls["init"].append({"lang_code": lang_code, "device": device, "repo_id": repo_id})
            self.model = _FakeModel()

        def __call__(self, text: str, *, voice: str, speed: float) -> list[tuple[str, str, Any]]:
            calls["synth_threads"].append(threading.get_ident())
            calls["synth"].append({"text": text, "voice": voice, "speed": speed})
            items = (
                chunks
                if chunks is not None
                else [_FakeTensor(_tone_samples(2400)), None, _tone_samples(2400)]
            )
            return [("gs", "ps", item) for item in items]

    fake_kokoro = types.ModuleType("kokoro")
    fake_kokoro.KPipeline = _FakeKPipeline  # type: ignore[attr-defined]

    fake_sf = types.ModuleType("soundfile")

    def _sf_write(
        file_path: str, data: list[float], samplerate: int, subtype: str = "PCM_16"
    ) -> None:
        assert subtype == "PCM_16"
        _write_pcm16_wav(Path(file_path), data, samplerate)

    fake_sf.write = _sf_write  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "kokoro", fake_kokoro)
    monkeypatch.setitem(sys.modules, "soundfile", fake_sf)
    return calls


async def test_kokoro_fake_device_lang_chunks_cache_and_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _install_fake_kokoro(monkeypatch, cuda_available=True)
    main_tid = threading.get_ident()
    cache_dir = tmp_path / "cache"
    engine = KokoroTts(device="auto", repo_id="org/kokoro-v1", cache_dir=cache_dir)

    await engine.warmup()
    assert engine.resolved_device == "cuda"
    assert calls["init"][0] == {"lang_code": "a", "device": "cuda", "repo_id": "org/kokoro-v1"}

    out1 = await engine.synthesize("Hello **world**!", "bf_emma", speed=1.25)
    assert out1.parent == cache_dir
    assert out1.is_file()
    assert calls["init"][1]["lang_code"] == "b"
    assert calls["synth"][0] == {"text": "Hello world!", "voice": "bf_emma", "speed": 1.25}
    assert calls["synth_threads"][0] != main_tid
    # Two 2400-sample chunks concatenated (with middle None skipped) -> ~0.2 s at 24 kHz.
    assert wav_duration(out1) == pytest.approx(0.2, abs=0.01)

    # Cache hit skips synthesis.
    out2 = await engine.synthesize("Hello world!", "bf_emma", speed=1.25)
    assert out2 == out1
    assert len(calls["synth"]) == 1

    # Different repo_id produces a separate cache entry.
    other_engine = KokoroTts(device="auto", repo_id="org/kokoro-v2", cache_dir=cache_dir)
    out3 = await other_engine.synthesize("Hello world!", "bf_emma", speed=1.25)
    assert out3 != out1
    assert len(calls["synth"]) == 2


async def test_kokoro_fake_warmup_cuda_error_and_old_signature(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_kokoro(monkeypatch, cuda_available=False)
    cuda_engine = KokoroTts(device="cuda", output_dir=tmp_path)
    with pytest.raises(HubError) as exc:
        await cuda_engine.warmup()
    assert exc.value.code == HubErrorCode.BAD_ARGS

    calls = _install_fake_kokoro(monkeypatch, cuda_available=False, old_signature=True)
    legacy_engine = KokoroTts(device="cpu", output_dir=tmp_path)
    await legacy_engine.warmup()
    assert calls["init"][0]["device"] is None
    assert calls["to"] == ["cpu"]

    _install_fake_kokoro(monkeypatch, init_error=TypeError("unrelated type failure"))
    broken_engine = KokoroTts(device="cpu", output_dir=tmp_path)
    with pytest.raises(TypeError, match="unrelated type failure"):
        await broken_engine.warmup()


async def test_kokoro_fake_all_silence_raises_and_cleans_uncached_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_kokoro(monkeypatch, chunks=[[0.0] * 2400])
    out_dir = tmp_path / "out"
    engine = KokoroTts(device="cpu", output_dir=out_dir)
    with pytest.raises(HubError) as exc:
        await engine.synthesize("Silent speech", "am_adam")
    assert exc.value.code == HubErrorCode.INTERNAL
    assert list(out_dir.glob("*.wav")) == []


def _install_fake_piper(
    monkeypatch: pytest.MonkeyPatch,
    *,
    providers: list[str] | None = None,
    cuda_load_error: Exception | None = None,
    use_synthesize_wav: bool = True,
    silent_output: bool = False,
) -> dict[str, Any]:
    calls: dict[str, Any] = {"load": [], "synth": [], "threads": []}

    fake_ort = types.ModuleType("onnxruntime")
    fake_ort.get_available_providers = lambda: (  # type: ignore[attr-defined]
        providers if providers is not None else ["CPUExecutionProvider"]
    )

    class _FakePiperVoice:
        @classmethod
        def load(
            cls,
            model_path: str,
            *,
            config_path: str | None = None,
            use_cuda: bool = False,
        ) -> _FakePiperVoice:
            calls["load"].append(
                {"model_path": model_path, "config_path": config_path, "use_cuda": use_cuda}
            )
            if use_cuda and cuda_load_error is not None:
                raise cuda_load_error
            return cls()

    if use_synthesize_wav:

        def _synthesize_wav(
            self: _FakePiperVoice,
            text: str,
            wav_file: wave.Wave_write,
            *,
            syn_config: Any = None,
        ) -> None:
            calls["threads"].append(threading.get_ident())
            scale = syn_config.length_scale if syn_config is not None else 1.0
            calls["synth"].append({"text": text, "length_scale": scale})
            samples = [0.0] * 2400 if silent_output else _tone_samples(4410, sample_rate=22050)
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(22050)
            pcm = array.array(
                "h", (max(-32768, min(32767, int(round(s * 32767.0)))) for s in samples)
            )
            wav_file.writeframes(pcm.tobytes())

        _FakePiperVoice.synthesize_wav = _synthesize_wav  # type: ignore[attr-defined]
    else:

        def _synthesize(
            self: _FakePiperVoice,
            text: str,
            wav_file: wave.Wave_write,
            *,
            length_scale: float = 1.0,
        ) -> None:
            calls["threads"].append(threading.get_ident())
            calls["synth"].append({"text": text, "length_scale": length_scale})
            samples = [0.0] * 2400 if silent_output else _tone_samples(4410, sample_rate=22050)
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(22050)
            pcm = array.array(
                "h", (max(-32768, min(32767, int(round(s * 32767.0)))) for s in samples)
            )
            wav_file.writeframes(pcm.tobytes())

        _FakePiperVoice.synthesize = _synthesize  # type: ignore[attr-defined]

    fake_piper = types.ModuleType("piper")
    fake_piper.PiperVoice = _FakePiperVoice  # type: ignore[attr-defined]
    fake_piper_cfg = types.ModuleType("piper.config")

    class _SynthesisConfig:
        def __init__(self, *, length_scale: float = 1.0) -> None:
            self.length_scale = length_scale

    fake_piper_cfg.SynthesisConfig = _SynthesisConfig  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)
    monkeypatch.setitem(sys.modules, "piper", fake_piper)
    monkeypatch.setitem(sys.modules, "piper.config", fake_piper_cfg)
    return calls


async def test_piper_fake_length_scale_postprocess_cache_and_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _install_fake_piper(monkeypatch, providers=["CPUExecutionProvider"])
    main_tid = threading.get_ident()
    model_a = tmp_path / "en_US-a.onnx"
    model_b = tmp_path / "en_US-b.onnx"
    model_a.write_bytes(b"onnx-a")
    model_b.write_bytes(b"onnx-b")
    cache_dir = tmp_path / "cache"

    engine = PiperTts(device="auto", model_path=model_a, cache_dir=cache_dir)
    await engine.warmup()
    assert engine.resolved_device == "cpu"

    out1 = await engine.synthesize("Behold!", "en_US-a", speed=2.0)
    assert out1.parent == cache_dir
    assert calls["synth"][0] == {"text": "Behold!", "length_scale": pytest.approx(0.5)}
    assert calls["threads"][0] != main_tid
    with wave.open(str(out1), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == 24000

    # Cache hit.
    assert await engine.synthesize("Behold!", "en_US-a", speed=2.0) == out1
    assert len(calls["synth"]) == 1

    # Different model path misses cache.
    engine_b = PiperTts(device="auto", model_path=model_b, cache_dir=cache_dir)
    out2 = await engine_b.synthesize("Behold!", "en_US-a", speed=2.0)
    assert out2 != out1
    assert len(calls["synth"]) == 2


async def test_piper_fake_cuda_warmup_error_and_auto_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    model = tmp_path / "voice.onnx"
    model.write_bytes(b"onnx")

    _install_fake_piper(monkeypatch, providers=["CPUExecutionProvider"])
    cuda_engine = PiperTts(device="cuda", model_path=model, output_dir=tmp_path)
    with pytest.raises(HubError) as exc:
        await cuda_engine.warmup()
    assert exc.value.code == HubErrorCode.BAD_ARGS

    calls = _install_fake_piper(
        monkeypatch,
        providers=["CUDAExecutionProvider", "CPUExecutionProvider"],
        cuda_load_error=RuntimeError("libcudnn missing"),
        use_synthesize_wav=False,
    )
    auto_engine = PiperTts(device="auto", model_path=model, output_dir=tmp_path)
    with caplog.at_level(logging.WARNING):
        await auto_engine.warmup()

    assert auto_engine.resolved_device == "cpu"
    assert [c["use_cuda"] for c in calls["load"]] == [True, False]
    assert len([r for r in caplog.records if "falling back to CPU" in r.message]) == 1

    out = await auto_engine.synthesize("Legacy path", "voice", speed=0.5)
    assert out.is_file()
    assert calls["synth"][0]["length_scale"] == pytest.approx(2.0)


async def test_piper_fake_all_silence_raises_internal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = tmp_path / "voice.onnx"
    model.write_bytes(b"onnx")
    _install_fake_piper(monkeypatch, silent_output=True)
    out_dir = tmp_path / "out"
    engine = PiperTts(device="cpu", model_path=model, output_dir=out_dir)
    with pytest.raises(HubError) as exc:
        await engine.synthesize("Silent", "voice")
    assert exc.value.code == HubErrorCode.INTERNAL
    assert list(out_dir.glob("*.wav")) == []


async def test_kokoro_optional_extra(tmp_path: Path) -> None:
    pytest.importorskip("kokoro")
    pytest.importorskip("soundfile")
    engine = KokoroTts(output_dir=tmp_path)
    assert "am_adam" in await engine.voices()


async def test_piper_optional_extra(tmp_path: Path) -> None:
    pytest.importorskip("piper")
    engine = PiperTts(output_dir=tmp_path)
    assert await engine.voices() == []
