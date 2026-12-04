"""Local file image backend reading `data/gods/<id>/portraits_src/<emotion>.png`."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from aigod.contracts.common import Emotion, check_god_id
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.studio.images._common import (
    EMOTION_SUFFIXES,
    MAX_IMAGE_DIMENSION,
    MAX_SOURCE_BYTES,
    current_portrait_context,
    read_png_dimensions,
    validate_dimensions,
    validate_prompt,
)

DEFAULT_MIN_SOURCE_DIMENSION = 128


def _infer_emotion_from_prompt(prompt: str) -> Emotion:
    lowered = prompt.strip().lower()
    for emotion, suffix in EMOTION_SUFFIXES.items():
        if lowered.endswith(suffix.lower()):
            return emotion
    for emotion in (Emotion.angry, Emotion.pleased, Emotion.shocked, Emotion.neutral):
        if re.search(rf"\b{re.escape(emotion.value)}\b", lowered):
            return emotion
    return Emotion.neutral


class LocalFileImages:
    """`ImageBackend` that copies and validates user-provided PNGs from `portraits_src/`."""

    backend_name = "local_file"
    model_name = "local_file"
    supports_seed = False

    def __init__(
        self,
        data_dir: str | Path | None = None,
        *,
        source_dir: str | Path | None = None,
        god_id: str | None = None,
        min_dimension: int = DEFAULT_MIN_SOURCE_DIMENSION,
        max_dimension: int = MAX_IMAGE_DIMENSION,
        max_bytes: int = MAX_SOURCE_BYTES,
    ) -> None:
        if god_id is not None:
            try:
                god_id = check_god_id(god_id)
            except ValueError as exc:
                raise HubError(HubErrorCode.BAD_ARGS, str(exc)) from exc
        if min_dimension < 1 or max_dimension < min_dimension:
            raise HubError(HubErrorCode.BAD_ARGS, "invalid source dimension bounds")
        if max_bytes < 1:
            raise HubError(HubErrorCode.BAD_ARGS, "max_bytes must be positive")
        self._data_dir = Path(data_dir) if data_dir is not None else None
        self._source_dir = Path(source_dir) if source_dir is not None else None
        self._god_id = god_id
        self._min_dimension = min_dimension
        self._max_dimension = max_dimension
        self._max_bytes = max_bytes

    def source_path(self, god_id: str, emotion: Emotion) -> Path:
        """Return `data/gods/<god_id>/portraits_src/<emotion>.png` (or configured `source_dir`)."""
        try:
            valid_god = check_god_id(god_id)
        except ValueError as exc:
            raise HubError(HubErrorCode.BAD_ARGS, str(exc)) from exc
        if self._source_dir is not None:
            return self._source_dir / f"{emotion.value}.png"
        if self._data_dir is None:
            raise HubError(
                HubErrorCode.BAD_ARGS,
                "local_file backend requires data_dir or source_dir",
            )
        return self._data_dir / "gods" / valid_god / "portraits_src" / f"{emotion.value}.png"

    def _resolve_path(self, prompt: str) -> Path:
        ctx = current_portrait_context()
        if ctx is not None:
            if self._source_dir is not None:
                return self._source_dir / f"{ctx.emotion.value}.png"
            if self._data_dir is not None:
                return self.source_path(ctx.god_id, ctx.emotion)
            if ctx.god_dir is not None:
                return ctx.god_dir / "portraits_src" / f"{ctx.emotion.value}.png"
            raise HubError(
                HubErrorCode.BAD_ARGS,
                "local_file backend requires data_dir or source_dir",
            )

        emotion = _infer_emotion_from_prompt(prompt)
        if self._source_dir is not None:
            return self._source_dir / f"{emotion.value}.png"
        if self._data_dir is not None and self._god_id is not None:
            return self.source_path(self._god_id, emotion)
        candidate = Path(prompt.strip())
        if prompt.strip().lower().endswith(".png") and candidate.is_file():
            return candidate
        raise HubError(
            HubErrorCode.BAD_ARGS,
            "local_file backend requires source_dir, (data_dir and god_id), or portrait context",
        )

    def _read_and_validate_sync(self, path: Path) -> bytes:
        if not path.is_file():
            raise HubError(HubErrorCode.NOT_FOUND, f"source portrait not found: {path}")
        size_bytes = path.stat().st_size
        if size_bytes <= 0:
            raise HubError(HubErrorCode.BAD_ARGS, f"source portrait is empty: {path}")
        if size_bytes > self._max_bytes:
            raise HubError(
                HubErrorCode.BAD_ARGS,
                f"source portrait exceeds max size ({self._max_bytes} bytes): {path}",
            )
        raw = path.read_bytes()
        img_w, img_h = read_png_dimensions(raw, require_png=True)
        if (
            img_w < self._min_dimension
            or img_h < self._min_dimension
            or img_w > self._max_dimension
            or img_h > self._max_dimension
        ):
            raise HubError(
                HubErrorCode.BAD_ARGS,
                f"source portrait size {img_w}x{img_h} outside allowed range "
                f"[{self._min_dimension}..{self._max_dimension}]: {path}",
            )
        return raw

    async def generate(
        self,
        prompt: str,
        width: int,
        height: int,
        seed: int | None = None,
    ) -> bytes:
        """Read and validate the user-provided PNG from `portraits_src/`."""
        del seed
        clean_prompt = validate_prompt(prompt)
        validate_dimensions(width, height)
        path = self._resolve_path(clean_prompt)
        return await asyncio.to_thread(self._read_and_validate_sync, path)
