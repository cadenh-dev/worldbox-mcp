"""Local speech-to-text transcription via faster-whisper."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.studio.tts.device import ResolvedDevice, resolve_device, validate_device

MISSING_STT_MESSAGE = "faster-whisper is not installed; install the stt extra: uv sync --extra stt"


def _detect_cuda() -> bool:
    try:
        import ctranslate2

        return bool(ctranslate2.get_cuda_device_count() > 0)
    except (ImportError, RuntimeError, OSError):
        return False


class WhisperTranscriber:
    """Lazy wrapper around `faster_whisper.WhisperModel`."""

    def __init__(
        self,
        model_size: str = "base",
        device: str = "cpu",
        language: str | None = "en",
        *,
        cuda_available: bool | Callable[[], bool] | None = None,
    ) -> None:
        self.model_size = model_size
        self.device = validate_device(device)
        self.language = language
        self._cuda_probe = cuda_available
        self.resolved_device: ResolvedDevice | None = None
        self.compute_type: str | None = None
        self._model: Any = None

    def _is_cuda_available(self) -> bool:
        if self._cuda_probe is None:
            return _detect_cuda()
        if callable(self._cuda_probe):
            return bool(self._cuda_probe())
        return bool(self._cuda_probe)

    def load(self) -> Any:
        """Import faster-whisper, resolve compute device, and load the model once."""
        if self._model is not None:
            return self._model
        try:
            import faster_whisper
        except ImportError as exc:
            raise HubError(HubErrorCode.INTERNAL, MISSING_STT_MESSAGE) from exc

        cuda_available = self._is_cuda_available()
        if self.device == "cuda" and not cuda_available:
            raise HubError(
                HubErrorCode.BAD_ARGS,
                "Whisper device 'cuda' requested, but no CUDA GPU/runtime is available",
            )
        resolved = resolve_device(self.device, cuda_available)
        compute_type = "float16" if resolved == "cuda" else "int8"
        self.resolved_device = resolved
        self.compute_type = compute_type
        self._model = faster_whisper.WhisperModel(
            self.model_size,
            device=resolved,
            compute_type=compute_type,
        )
        return self._model

    def transcribe(self, path: Path | str) -> str:
        """Transcribe a WAV file to a whitespace-normalized string (empty for silence)."""
        model = self.load()
        lang = None if self.language in (None, "", "auto") else self.language
        segments, _info = model.transcribe(str(path), language=lang, vad_filter=True)
        parts: list[str] = []
        for segment in segments:
            text = " ".join(str(getattr(segment, "text", "")).split())
            if text:
                parts.append(text)
        return " ".join(parts)

    async def transcribe_async(self, path: Path | str) -> str:
        """Run `transcribe` in a worker thread."""
        return await asyncio.to_thread(self.transcribe, path)
