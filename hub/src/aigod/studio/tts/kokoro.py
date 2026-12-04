"""Kokoro local TTS engine adapter."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.studio.tts._common import CachedTtsMixin, allocate_temp_wav, prepare_tts_args
from aigod.studio.tts.audio import TARGET_SAMPLE_RATE, postprocess_wav
from aigod.studio.tts.device import ResolvedDevice, resolve_device, validate_device
from aigod.studio.tts.voices import list_voices


class KokoroTts(CachedTtsMixin):
    """Local Kokoro TTS engine with lazy optional-dependency imports."""

    engine_name = "kokoro"

    def __init__(
        self,
        *,
        device: str = "auto",
        lang_code: str = "a",
        repo_id: str | None = None,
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
        self.lang_code = lang_code
        self.repo_id = repo_id
        self._pipelines: dict[str, Any] = {}

    async def warmup(self) -> None:
        """Import Kokoro/PyTorch, resolve the compute device, and load the default pipeline."""
        await asyncio.to_thread(self._get_pipeline, self.lang_code)

    async def voices(self) -> list[str]:
        """Return known Kokoro voice identifiers."""
        return list_voices(self.engine_name)

    def _model_identity(self) -> str:
        return self.repo_id or ""

    def _lang_for_voice(self, voice: str) -> str:
        if len(voice) >= 2 and voice[1] in ("f", "m") and voice[0].isalpha():
            return voice[0].lower()
        return self.lang_code

    def _get_pipeline(self, lang_code: str) -> Any:
        with self._synth_lock:
            if lang_code in self._pipelines:
                return self._pipelines[lang_code]
            try:
                import torch
                from kokoro import KPipeline
            except ImportError as exc:
                raise HubError(
                    HubErrorCode.INTERNAL,
                    "kokoro TTS extra is not installed; install with `uv sync --extra tts`",
                ) from exc

            resolved = resolve_device(self.device, bool(torch.cuda.is_available()))
            self.resolved_device = resolved
            kwargs: dict[str, Any] = {"lang_code": lang_code, "device": resolved}
            if self.repo_id is not None:
                kwargs["repo_id"] = self.repo_id
            try:
                pipeline = KPipeline(**kwargs)
            except TypeError as exc:
                if "device" not in str(exc):
                    raise
                kwargs.pop("device", None)
                pipeline = KPipeline(**kwargs)
            model = getattr(pipeline, "model", None)
            if model is not None and hasattr(model, "to"):
                model.to(resolved)
            self._pipelines[lang_code] = pipeline
            return pipeline

    def _synthesize_sync(
        self,
        text: str,
        voice: str,
        speed: float,
        pitch: float,
        dest: Path,
    ) -> None:
        try:
            import soundfile as sf
        except ImportError as exc:
            raise HubError(
                HubErrorCode.INTERNAL,
                "soundfile TTS extra is not installed; install with `uv sync --extra tts`",
            ) from exc

        pipeline = self._get_pipeline(self._lang_for_voice(voice))
        chunks: list[list[float]] = []
        for _, _, audio in pipeline(text, voice=voice, speed=speed):
            if audio is None:
                continue
            if hasattr(audio, "detach"):
                audio = audio.detach().cpu().numpy()
            if hasattr(audio, "tolist"):
                chunks.append(audio.tolist())
            else:
                chunks.append(list(audio))

        merged = [sample for chunk in chunks for sample in chunk]
        if not merged:
            raise HubError(HubErrorCode.INTERNAL, "kokoro produced no audio samples")

        raw_path = allocate_temp_wav(dest.parent)
        try:
            sf.write(str(raw_path), merged, TARGET_SAMPLE_RATE, subtype="PCM_16")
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
        """Synthesize `text` with Kokoro, post-process to 24 kHz mono WAV, and return path."""
        cleaned, valid_speed, valid_pitch = prepare_tts_args(text, voice, speed, pitch)
        return await asyncio.to_thread(
            self._run_with_cache,
            cleaned,
            voice,
            valid_speed,
            valid_pitch,
            lambda dest: self._synthesize_sync(cleaned, voice, valid_speed, valid_pitch, dest),
            model_id=self._model_identity(),
        )
