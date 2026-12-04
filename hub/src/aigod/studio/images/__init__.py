"""Portrait image backends, Pillow post-processing, and portrait caching."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import ImageBackend
from aigod.studio.images._common import (
    DEFAULT_PORTRAIT_STYLE,
    EMOTION_SUFFIXES,
    MAX_IMAGE_DIMENSION,
    MAX_SOURCE_BYTES,
    PORTRAIT_EMOTIONS,
    PORTRAIT_SIZE,
)
from aigod.studio.images.local_file import DEFAULT_MIN_SOURCE_DIMENSION, LocalFileImages
from aigod.studio.images.openai_images import DEFAULT_OPENAI_IMAGE_MODEL, OpenAIImages
from aigod.studio.images.portraits import (
    ACTIVE_EPISODE_WINDOW_S,
    build_portrait_prompt,
    derive_seed,
    ensure_portraits,
    episode_activity_wall,
    find_active_episodes,
    is_episode_active,
    newest_episode_dir,
    random_seed,
)
from aigod.studio.images.postprocess import postprocess_portrait
from aigod.studio.images.solid_color import SolidColorImages


def create_image_backend(
    backend: str = "local_file",
    *,
    data_dir: str | Path | None = None,
    source_dir: str | Path | None = None,
    god_id: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
    api_key_env: str = "OPENAI_API_KEY",
    base_url: str | None = None,
    environ: Mapping[str, str] | None = None,
    min_dimension: int = DEFAULT_MIN_SOURCE_DIMENSION,
    max_dimension: int = MAX_IMAGE_DIMENSION,
    max_bytes: int = MAX_SOURCE_BYTES,
) -> ImageBackend:
    """Instantiate a configured `ImageBackend` from plain config values."""
    key = backend.strip().lower() if isinstance(backend, str) else ""
    if key == "local_file":
        return LocalFileImages(
            data_dir=data_dir,
            source_dir=source_dir,
            god_id=god_id,
            min_dimension=min_dimension,
            max_dimension=max_dimension,
            max_bytes=max_bytes,
        )
    if key == "openai_images":
        return OpenAIImages(
            model=model,
            api_key=api_key,
            api_key_env=api_key_env,
            base_url=base_url,
            environ=environ,
        )
    if key == "solid_color":
        return SolidColorImages()
    raise HubError(HubErrorCode.BAD_ARGS, f"unknown image backend: {backend}")


__all__ = [
    "ACTIVE_EPISODE_WINDOW_S",
    "DEFAULT_MIN_SOURCE_DIMENSION",
    "DEFAULT_OPENAI_IMAGE_MODEL",
    "DEFAULT_PORTRAIT_STYLE",
    "EMOTION_SUFFIXES",
    "MAX_IMAGE_DIMENSION",
    "MAX_SOURCE_BYTES",
    "PORTRAIT_EMOTIONS",
    "PORTRAIT_SIZE",
    "ImageBackend",
    "LocalFileImages",
    "OpenAIImages",
    "SolidColorImages",
    "build_portrait_prompt",
    "create_image_backend",
    "derive_seed",
    "ensure_portraits",
    "episode_activity_wall",
    "find_active_episodes",
    "is_episode_active",
    "newest_episode_dir",
    "postprocess_portrait",
    "random_seed",
]
