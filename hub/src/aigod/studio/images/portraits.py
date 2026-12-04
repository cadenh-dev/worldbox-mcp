"""Ensure four consistent 1024 px portrait PNGs exist for a god character sheet."""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
from typing import TYPE_CHECKING

from aigod.contracts.common import Emotion
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.ports import ImageBackend
from aigod.contracts.studio import CharacterSheet, CreatedWith
from aigod.core.episode import Episode
from aigod.studio.characters.store import CharacterStore
from aigod.studio.images._common import (
    DEFAULT_PORTRAIT_STYLE,
    EMOTION_SUFFIXES,
    PORTRAIT_EMOTIONS,
    PORTRAIT_SIZE,
    atomic_write_bytes,
    portrait_call_context,
)
from aigod.studio.images.postprocess import postprocess_portrait

if TYPE_CHECKING:
    from aigod.core.container import ServiceContainer


def build_portrait_prompt(
    appearance_prompt: str,
    emotion: Emotion,
    style: str = DEFAULT_PORTRAIT_STYLE,
) -> str:
    """Build the generation prompt for one emotion from `style` and `appearance_prompt`."""
    if not isinstance(appearance_prompt, str) or appearance_prompt.strip() == "":
        raise HubError(HubErrorCode.BAD_ARGS, "appearance_prompt must not be empty")
    clean_style = (
        style.strip() if isinstance(style, str) and style.strip() else DEFAULT_PORTRAIT_STYLE
    )
    suffix = EMOTION_SUFFIXES[emotion]
    return f"{clean_style}, {appearance_prompt.strip()}, {suffix}"


def derive_seed(god_id: str, appearance_prompt: str = "") -> int:
    """Derive a deterministic positive 31-bit seed from `god_id` and `appearance_prompt`."""
    payload = f"{god_id}:{appearance_prompt}".encode()
    digest = hashlib.sha256(payload).digest()
    value = int.from_bytes(digest[:4], "big") & 0x7FFFFFFF
    return max(1, value)


def find_active_episodes(episodes_dir: str | Path) -> list[Episode]:
    """Return episodes under `episodes_dir` whose `ended_wall` is still `None`."""
    return [ep for ep in Episode.list(episodes_dir) if ep.record.ended_wall is None]


def is_episode_active(
    episodes_dir: str | Path | None = None,
    *,
    container: ServiceContainer | None = None,
) -> bool:
    """Return True when an episode is currently active.

    An episode is considered active when either:
    1. `container` holds an `episode` port whose `record.ended_wall` is `None`.
    2. `episodes_dir` contains any episode folder whose `episode.json` has
       `ended_wall` equal to `None`.
    """
    if container is not None and container.contains("episode"):
        episode = container.get("episode")
        record = getattr(episode, "record", None)
        if record is not None and getattr(record, "ended_wall", None) is None:
            return True
    if episodes_dir is not None and find_active_episodes(episodes_dir):
        return True
    return False


def _resolve_store(store: CharacterStore | None, data_dir: str | Path | None) -> CharacterStore:
    if store is not None:
        return store
    if data_dir is not None:
        return CharacterStore(data_dir)
    raise HubError(HubErrorCode.BAD_ARGS, "either store or data_dir is required")


def _all_portraits_exist(god_dir: Path, portraits: dict[Emotion, str]) -> bool:
    for emotion in PORTRAIT_EMOTIONS:
        rel_path = portraits.get(emotion)
        if not rel_path:
            return False
        if not (god_dir / rel_path).is_file():
            return False
    return True


def _backend_name(backend: ImageBackend) -> str:
    name = getattr(backend, "backend_name", None)
    if isinstance(name, str) and name.strip():
        return name.strip()
    return type(backend).__name__


def _backend_model(backend: ImageBackend, backend_name: str) -> str:
    for attr in ("model_name", "model"):
        value = getattr(backend, attr, None)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return backend_name


async def ensure_portraits(
    sheet: CharacterSheet,
    backend: ImageBackend,
    style: str = DEFAULT_PORTRAIT_STYLE,
    *,
    store: CharacterStore | None = None,
    data_dir: str | Path | None = None,
    episodes_dir: str | Path | None = None,
    container: ServiceContainer | None = None,
    episode_active: bool | None = None,
    force: bool = False,
    seed: int | None = None,
) -> CharacterSheet:
    """Generate and cache all four expression portraits for `sheet`, unless already present.

    If all four portrait files already exist and `force` is False, returns the
    sheet unchanged without calling `backend.generate` or bumping `version`.
    Refuses with `GAME_REJECTED` during an active episode unless `force` is True.
    """
    if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int)):
        raise HubError(HubErrorCode.BAD_ARGS, "seed must be an integer or None")

    resolved_store = _resolve_store(store, data_dir)
    god_dir = resolved_store.god_dir(sheet.god_id)
    latest = resolved_store.get(sheet.god_id)
    existing_portraits = (
        sheet.portraits if sheet.portraits else (latest.portraits if latest is not None else {})
    )

    if not force and _all_portraits_exist(god_dir, existing_portraits):
        return latest if (not sheet.portraits and latest is not None) else sheet

    active = (
        episode_active
        if episode_active is not None
        else is_episode_active(episodes_dir, container=container)
    )
    if active and not force:
        raise HubError(
            HubErrorCode.GAME_REJECTED,
            "cannot generate portraits during an active episode; pass --force from the CLI",
        )

    supports_seed = bool(getattr(backend, "supports_seed", True))
    if supports_seed:
        if seed is not None:
            chosen_seed: int | None = seed
        elif sheet.created_with.seed is not None and not force:
            chosen_seed = sheet.created_with.seed
        else:
            chosen_seed = derive_seed(sheet.god_id, sheet.appearance_prompt)
    else:
        chosen_seed = None

    rendered: dict[Emotion, bytes] = {}
    for emotion in PORTRAIT_EMOTIONS:
        prompt = build_portrait_prompt(sheet.appearance_prompt, emotion, style)
        with portrait_call_context(
            god_id=sheet.god_id,
            emotion=emotion,
            god_dir=god_dir,
            name=sheet.name,
            color_hex=sheet.color_hex,
        ):
            raw_png = await backend.generate(
                prompt,
                PORTRAIT_SIZE,
                PORTRAIT_SIZE,
                seed=chosen_seed,
            )
        rendered[emotion] = await asyncio.to_thread(
            postprocess_portrait,
            raw_png,
            sheet.color_hex,
            size=PORTRAIT_SIZE,
        )

    portrait_paths: dict[Emotion, str] = {}
    for emotion, png_bytes in rendered.items():
        rel_path = f"portraits/{emotion.value}.png"
        await asyncio.to_thread(atomic_write_bytes, god_dir / rel_path, png_bytes)
        portrait_paths[emotion] = rel_path

    backend_name = _backend_name(backend)
    model_name = _backend_model(backend, backend_name)
    updated = sheet.model_copy(
        update={
            "portraits": portrait_paths,
            "created_with": CreatedWith(
                image_backend=backend_name,
                model=model_name,
                seed=chosen_seed,
            ),
        }
    )
    return resolved_store.save(updated)
