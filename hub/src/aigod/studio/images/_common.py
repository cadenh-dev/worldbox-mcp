"""Shared constants and helpers for portrait image generation and processing."""

from __future__ import annotations

import contextvars
import io
import os
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from aigod.contracts.common import Emotion
from aigod.contracts.errors import HubError, HubErrorCode

PORTRAIT_SIZE = 1024
MAX_IMAGE_DIMENSION = 8192
MAX_SOURCE_BYTES = 20 * 1024 * 1024

PORTRAIT_EMOTIONS: tuple[Emotion, ...] = (
    Emotion.neutral,
    Emotion.angry,
    Emotion.pleased,
    Emotion.shocked,
)

# DECISIONS O-01 default portrait art style.
DEFAULT_PORTRAIT_STYLE = "painterly fantasy bust portrait, transparent background"

EMOTION_SUFFIXES: dict[Emotion, str] = {
    Emotion.neutral: "calm",
    Emotion.angry: "furious, glowing eyes",
    Emotion.pleased: "warm smile",
    Emotion.shocked: "wide eyes",
}

_REPLACE_ATTEMPTS = 5
_REPLACE_RETRY_S = 0.05


@dataclass(frozen=True, slots=True)
class PortraitContext:
    """Per-call portrait metadata passed via ContextVar to backends that use it."""

    god_id: str
    emotion: Emotion
    god_dir: Path | None = None
    name: str | None = None
    color_hex: str | None = None


_PORTRAIT_CTX: contextvars.ContextVar[PortraitContext | None] = contextvars.ContextVar(
    "aigod_portrait_context",
    default=None,
)


@contextmanager
def portrait_call_context(
    *,
    god_id: str,
    emotion: Emotion,
    god_dir: Path | None = None,
    name: str | None = None,
    color_hex: str | None = None,
) -> Iterator[None]:
    """Bind portrait metadata for the current async task while calling `ImageBackend.generate`."""
    token = _PORTRAIT_CTX.set(
        PortraitContext(
            god_id=god_id,
            emotion=emotion,
            god_dir=god_dir,
            name=name,
            color_hex=color_hex,
        )
    )
    try:
        yield
    finally:
        _PORTRAIT_CTX.reset(token)


def current_portrait_context() -> PortraitContext | None:
    """Return the active `PortraitContext` for the current task, or `None`."""
    return _PORTRAIT_CTX.get()


def validate_dimensions(width: int, height: int) -> tuple[int, int]:
    """Validate requested pixel width and height."""
    if isinstance(width, bool) or not isinstance(width, int):
        raise HubError(HubErrorCode.BAD_ARGS, "width must be an integer")
    if isinstance(height, bool) or not isinstance(height, int):
        raise HubError(HubErrorCode.BAD_ARGS, "height must be an integer")
    if width < 1 or height < 1:
        raise HubError(HubErrorCode.BAD_ARGS, "width and height must be positive")
    if width > MAX_IMAGE_DIMENSION or height > MAX_IMAGE_DIMENSION:
        raise HubError(
            HubErrorCode.BAD_ARGS,
            f"width and height must be at most {MAX_IMAGE_DIMENSION}",
        )
    return width, height


def validate_prompt(prompt: str) -> str:
    """Validate and strip an image generation prompt."""
    if not isinstance(prompt, str) or prompt.strip() == "":
        raise HubError(HubErrorCode.BAD_ARGS, "prompt must not be empty")
    return prompt.strip()


def read_png_dimensions(raw: bytes, *, require_png: bool = True) -> tuple[int, int]:
    """Verify `raw` is a valid image (PNG by default) and return `(width, height)`."""
    if not raw:
        raise HubError(HubErrorCode.BAD_ARGS, "image data is empty")
    try:
        with Image.open(io.BytesIO(raw)) as img:
            fmt = img.format
            img.verify()
        with Image.open(io.BytesIO(raw)) as img:
            size = img.size
    except (Image.DecompressionBombError, UnidentifiedImageError, OSError, ValueError) as exc:
        raise HubError(HubErrorCode.BAD_ARGS, f"invalid image data: {exc}") from exc
    if require_png and fmt != "PNG":
        raise HubError(HubErrorCode.BAD_ARGS, f"expected PNG image, got {fmt or 'unknown'}")
    if size[0] < 1 or size[1] < 1:
        raise HubError(HubErrorCode.BAD_ARGS, "image dimensions must be positive")
    return size


def ensure_png_bytes(raw: bytes) -> bytes:
    """Return valid PNG bytes, converting non-PNG image payloads when needed."""
    if not raw:
        raise HubError(HubErrorCode.BAD_ARGS, "image data is empty")
    try:
        with Image.open(io.BytesIO(raw)) as img:
            fmt = img.format
            if fmt == "PNG":
                img.verify()
                return raw
            rgba = img.convert("RGBA")
            buf = io.BytesIO()
            rgba.save(buf, format="PNG")
            return buf.getvalue()
    except (Image.DecompressionBombError, UnidentifiedImageError, OSError, ValueError) as exc:
        raise HubError(HubErrorCode.BAD_ARGS, f"invalid image data: {exc}") from exc


def atomic_write_bytes(target: Path, data: bytes) -> None:
    """Write `data` to `target` atomically across Windows and Linux."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{target.name}.",
            suffix=".tmp",
            dir=target.parent,
        )
        tmp_path = Path(tmp_name)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        _replace_with_retry(tmp_path, target)
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def _replace_with_retry(temp: Path, target: Path) -> None:
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            os.replace(temp, target)
            return
        except PermissionError:
            if attempt == _REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(_REPLACE_RETRY_S)
