"""Piper local TTS engine adapter."""

from __future__ import annotations

import asyncio
import wave
from pathlib import Path
from typing import Any

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.studio.tts._common import CachedTtsMixin, allocate_temp_wav, prepare_tts_args
from aigod.studio.tts.audio import postprocess_wav
from aigod.studio.tts.device import ResolvedDevice, resolve_device, validate_device
from aigod.studio.tts.voices import list_voices


class PiperTts(CachedTtsMixin):
    """Local Piper ONNX TTS engine with lazy optional-dependency imports."""

    engine_name = "piper"

    def __init__(
        self,
        *,
        device: str = "auto",
        model_path: Path | str | None = None,
        models_dir: Path | str | None = None,
        config_path: Path | str | None = None,
        output_dir: Path | None = None,
        cache_dir: Path | None = None,
        max_cache_entries: int = 64,
    ) -> None:
        self._init_storage(
            output_dir=output_dir,
            cache_dir=cache_dir,
            max_cache_entries=max_cache_entries,
        )
        self.device = validate_device(device)
        self.resolved_device: ResolvedDevice | None = None
        self.model_path = Path(model_path) if model_path is not None else None
        self.models_dir = Path(models_dir) if models_dir is not None else None
        self.config_path = Path(config_path) if config_path is not None else None
        self._loaded_voices: dict[Path, Any] = {}

    async def voices(self) -> list[str]:
        """Return voice ids discovered in `models_dir` or known Piper defaults."""
        if self.models_dir is not None and self.models_dir.is_dir():
            found = sorted(p.stem for p in self.models_dir.glob("*.onnx"))
            if found:
                return found
        return list_voices(self.engine_name)

    def _resolve_model(self, voice: str) -> Path:
        if self.models_dir is not None:
            candidate = self.models_dir / f"{voice}.onnx"
            if candidate.is_file():
                return candidate
        if self.model_path is not None and self.model_path.is_file():
            return self.model_path
        raise HubError(HubErrorCode.NOT_FOUND, f"piper voice model not found for {voice}")

    def _load_voice(self, resolved_model: Path) -> Any:
        if resolved_model in self._loaded_voices:
            return self._loaded_voices[resolved_model]
        try:
            import onnxruntime as ort
            from piper import PiperVoice
        except ImportError as exc:
            raise HubError(
                HubErrorCode.INTERNAL,
                "piper-tts extra is not installed; install with `uv sync --extra tts`",
            ) from exc

        cuda_available = "CUDAExecutionProvider" in ort.get_available_providers()
        resolved = resolve_device(self.device, cuda_available)
        self.resolved_device = resolved

        cfg = self.config_path
        if cfg is None:
            sidecar = Path(f"{resolved_model}.json")
            if sidecar.is_file():
                cfg = sidecar
        loaded = PiperVoice.load(
            str(resolved_model),
            config_path=str(cfg) if cfg is not None else None,
            use_cuda=(resolved == "cuda"),
        )
        self._loaded_voices[resolved_model] = loaded
        return loaded

    def _synthesize_sync(
        self,
        text: str,
        voice: str,
        speed: float,
        pitch: float,
        dest: Path,
    ) -> None:
        resolved_model = self._resolve_model(voice)
        piper_voice = self._load_voice(resolved_model)
        length_scale = 1.0 / speed

        raw_path = allocate_temp_wav(dest.parent)
        try:
            with wave.open(str(raw_path), "wb") as wf:
                if hasattr(piper_voice, "synthesize_wav"):
                    try:
                        from piper.config import SynthesisConfig

                        syn_cfg = SynthesisConfig(length_scale=length_scale)
                        piper_voice.synthesize_wav(text, wf, syn_config=syn_cfg)
                    except ImportError:
                        piper_voice.synthesize_wav(text, wf)
                else:
                    piper_voice.synthesize(text, wf, length_scale=length_scale)
            postprocess_wav(raw_path, dest, pitch=pitch)
        finally:
            raw_path.unlink(missing_ok=True)

    async def synthesize(
        self,
        text: str,
        voice: str,
        *,
        speed: float = 1.0,
        pitch: float = 0.0,
    ) -> Path:
        """Synthesize `text` with Piper, post-process to 24 kHz mono WAV, and return path."""
        cleaned, valid_speed, valid_pitch = prepare_tts_args(text, voice, speed, pitch)
        return await asyncio.to_thread(
            self._run_with_cache,
            cleaned,
            voice,
            valid_speed,
            valid_pitch,
            lambda dest: self._synthesize_sync(cleaned, voice, valid_speed, valid_pitch, dest),
        )
