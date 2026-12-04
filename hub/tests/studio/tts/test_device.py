"""Tests for cross-platform TTS device resolution and lazy optional imports."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.studio.tts import (
    KokoroTts,
    NullTts,
    PiperTts,
    create_tts_engine,
    resolve_device,
)


def test_resolve_device_auto() -> None:
    assert resolve_device("auto", cuda_available=True) == "cuda"
    assert resolve_device("auto", cuda_available=False) == "cpu"
    assert resolve_device(" AUTO ", cuda_available=True) == "cuda"


def test_resolve_device_cpu() -> None:
    assert resolve_device("cpu", cuda_available=True) == "cpu"
    assert resolve_device("cpu", cuda_available=False) == "cpu"


def test_resolve_device_cuda() -> None:
    assert resolve_device("cuda", cuda_available=True) == "cuda"
    with pytest.raises(HubError) as exc:
        resolve_device("cuda", cuda_available=False)
    assert exc.value.code == HubErrorCode.BAD_ARGS
    assert "cuda" in exc.value.message.lower()


@pytest.mark.parametrize("bad_device", ["", "mps", "tpu", "gpu"])
def test_resolve_device_rejects_unknown(bad_device: str) -> None:
    with pytest.raises(HubError) as exc:
        resolve_device(bad_device, cuda_available=False)
    assert exc.value.code == HubErrorCode.BAD_ARGS


def test_engines_accept_device_without_importing_ml_runtimes(tmp_path: Path) -> None:
    before = set(sys.modules)
    null_auto = NullTts(output_dir=tmp_path)
    null_cpu = create_tts_engine("null", device="cpu", output_dir=tmp_path)
    null_cuda = create_tts_engine("null", device="cuda", output_dir=tmp_path)
    kokoro = create_tts_engine("kokoro", device="auto", output_dir=tmp_path)
    piper = create_tts_engine("piper", device="cpu", output_dir=tmp_path)
    after = set(sys.modules)

    assert null_auto.device == "auto"
    assert null_auto.resolved_device == "cpu"
    assert isinstance(null_cpu, NullTts)
    assert null_cpu.resolved_device == "cpu"
    assert isinstance(null_cuda, NullTts)
    assert null_cuda.device == "cuda"
    assert null_cuda.resolved_device == "cpu"
    assert isinstance(kokoro, KokoroTts)
    assert kokoro.device == "auto"
    assert isinstance(piper, PiperTts)
    assert piper.device == "cpu"

    newly_imported = after - before
    assert not ({"torch", "kokoro", "piper", "onnxruntime"} & newly_imported)

    with pytest.raises(HubError) as bad_exc:
        KokoroTts(device="invalid", output_dir=tmp_path)
    assert bad_exc.value.code == HubErrorCode.BAD_ARGS


def test_kokoro_device_extra_if_installed(tmp_path: Path) -> None:
    torch = pytest.importorskip("torch")
    pytest.importorskip("kokoro")
    engine = KokoroTts(device="auto", output_dir=tmp_path)
    expected = "cuda" if torch.cuda.is_available() else "cpu"
    assert resolve_device(engine.device, bool(torch.cuda.is_available())) == expected


def test_piper_device_extra_if_installed(tmp_path: Path) -> None:
    ort = pytest.importorskip("onnxruntime")
    pytest.importorskip("piper")
    engine = PiperTts(device="auto", output_dir=tmp_path)
    cuda_ok = "CUDAExecutionProvider" in ort.get_available_providers()
    expected = "cuda" if cuda_ok else "cpu"
    assert resolve_device(engine.device, cuda_ok) == expected
