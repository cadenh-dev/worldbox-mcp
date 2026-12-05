"""Tests for lazy faster-whisper loading, device resolution, and segment joining."""

from __future__ import annotations

import builtins
import importlib
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from aigod.audience.voice import transcribe as transcribe_mod
from aigod.audience.voice.transcribe import WhisperTranscriber
from aigod.contracts.errors import HubError, HubErrorCode


def _install_fake_faster_whisper(
    monkeypatch: pytest.MonkeyPatch,
    segments_by_call: list[list[str]],
) -> list[dict[str, object]]:
    init_calls: list[dict[str, object]] = []
    call_index = 0

    class FakeWhisperModel:
        def __init__(self, model_size: str, *, device: str, compute_type: str) -> None:
            init_calls.append(
                {
                    "model_size": model_size,
                    "device": device,
                    "compute_type": compute_type,
                }
            )

        def transcribe(self, audio: str, *, language: str | None = None, vad_filter: bool):
            nonlocal call_index
            del audio, language
            assert vad_filter is True
            texts = segments_by_call[call_index]
            call_index += 1
            return (SimpleNamespace(text=t) for t in texts), SimpleNamespace(language="en")

    fake_mod = ModuleType("faster_whisper")
    fake_mod.WhisperModel = FakeWhisperModel  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "faster_whisper", fake_mod)
    return init_calls


def test_module_imports_without_faster_whisper(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = builtins.__import__

    def blocked_import(name, *args, **kwargs):
        if name == "faster_whisper" or name.startswith("faster_whisper."):
            raise ImportError("No module named 'faster_whisper'")
        return real_import(name, *args, **kwargs)

    monkeypatch.delitem(sys.modules, "faster_whisper", raising=False)
    monkeypatch.setattr(builtins, "__import__", blocked_import)
    reloaded = importlib.reload(transcribe_mod)
    t = reloaded.WhisperTranscriber("base", "cpu", "en")
    assert t.model_size == "base"


def test_missing_stt_extra_raises_install_message(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = builtins.__import__

    def blocked_import(name, *args, **kwargs):
        if name == "faster_whisper" or name.startswith("faster_whisper."):
            raise ImportError("No module named 'faster_whisper'")
        return real_import(name, *args, **kwargs)

    monkeypatch.delitem(sys.modules, "faster_whisper", raising=False)
    monkeypatch.setattr(builtins, "__import__", blocked_import)

    transcriber = WhisperTranscriber("base", "cpu", "en")
    with pytest.raises(HubError) as exc_info:
        transcriber.load()
    assert exc_info.value.code == HubErrorCode.INTERNAL
    assert "install the stt extra: uv sync --extra stt" in exc_info.value.message


@pytest.mark.parametrize(
    ("requested", "cuda_ok", "expected_device", "expected_compute"),
    [
        ("cpu", False, "cpu", "int8"),
        ("cpu", True, "cpu", "int8"),
        ("auto", False, "cpu", "int8"),
        ("auto", True, "cuda", "float16"),
        ("cuda", True, "cuda", "float16"),
    ],
)
def test_device_resolution_and_compute_type(
    monkeypatch: pytest.MonkeyPatch,
    requested: str,
    cuda_ok: bool,
    expected_device: str,
    expected_compute: str,
) -> None:
    calls = _install_fake_faster_whisper(monkeypatch, [])
    transcriber = WhisperTranscriber("base", requested, "en", cuda_available=cuda_ok)
    transcriber.load()
    assert transcriber.resolved_device == expected_device
    assert transcriber.compute_type == expected_compute
    assert calls == [
        {
            "model_size": "base",
            "device": expected_device,
            "compute_type": expected_compute,
        }
    ]


def test_cuda_without_gpu_raises_whisper_specific_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_faster_whisper(monkeypatch, [])
    transcriber = WhisperTranscriber("base", "cuda", "en", cuda_available=False)
    with pytest.raises(HubError) as exc_info:
        transcriber.load()
    assert exc_info.value.code == HubErrorCode.BAD_ARGS
    assert exc_info.value.message == (
        "Whisper device 'cuda' requested, but no CUDA GPU/runtime is available"
    )


def test_detect_cuda_treats_oserror_as_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing_runtime() -> int:
        raise OSError("CUDA runtime could not be loaded")

    monkeypatch.setitem(
        sys.modules, "ctranslate2", SimpleNamespace(get_cuda_device_count=missing_runtime)
    )
    _install_fake_faster_whisper(monkeypatch, [])
    transcriber = WhisperTranscriber("base", "auto", "en")
    transcriber.load()
    assert transcriber.resolved_device == "cpu"


def test_transcribe_enables_vad_joins_segments_and_handles_silence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls = _install_fake_faster_whisper(
        monkeypatch,
        [
            [" Hello   world ", "  from   WorldBox!  "],
            [],
        ],
    )
    wav = tmp_path / "clip.wav"
    wav.write_bytes(b"RIFF")

    transcriber = WhisperTranscriber("small", "cpu", "en", cuda_available=False)
    assert transcriber.transcribe(wav) == "Hello world from WorldBox!"
    assert transcriber.transcribe(wav) == ""
    assert len(calls) == 1
