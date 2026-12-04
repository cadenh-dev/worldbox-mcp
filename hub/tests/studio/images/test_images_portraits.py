"""Tests for `ensure_portraits`, Pillow post-processing, seeds, and episode guard."""

from __future__ import annotations

import io
from datetime import UTC, datetime
from pathlib import Path

import pytest
from images_support import make_png_bytes, make_sheet
from PIL import Image

from aigod.contracts.common import Emotion
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.studio.characters.store import CharacterStore
from aigod.studio.images import (
    DEFAULT_PORTRAIT_STYLE,
    EMOTION_SUFFIXES,
    PORTRAIT_EMOTIONS,
    PORTRAIT_SIZE,
    LocalFileImages,
    SolidColorImages,
    build_portrait_prompt,
    ensure_portraits,
    find_active_episodes,
    is_episode_active,
    postprocess_portrait,
)


class _SpyBackend:
    """Minimal `ImageBackend` double recording prompts and seeds."""

    backend_name = "spy"
    model_name = "spy-v1"
    supports_seed = True

    def __init__(self) -> None:
        self.calls: list[tuple[str, int, int, int | None]] = []

    async def generate(
        self, prompt: str, width: int, height: int, seed: int | None = None
    ) -> bytes:
        self.calls.append((prompt, width, height, seed))
        return make_png_bytes(512, 640, transparent_margin=True)


def test_build_portrait_prompt_uses_o01_style_and_emotion_suffixes() -> None:
    for emotion in PORTRAIT_EMOTIONS:
        prompt = build_portrait_prompt("deity of embers", emotion)
        assert prompt.startswith(DEFAULT_PORTRAIT_STYLE)
        assert "deity of embers" in prompt
        assert prompt.endswith(EMOTION_SUFFIXES[emotion])


def test_postprocess_portrait_square_1024_transparent_and_glow() -> None:
    # Rectangular transparent RGBA input (400x600) with centered opaque circle.
    raw = make_png_bytes(400, 600, fill=(30, 80, 180, 255), transparent_margin=True)
    processed = postprocess_portrait(raw, "#E8572A")

    with Image.open(io.BytesIO(processed)) as img:
        assert img.format == "PNG"
        assert img.mode == "RGBA"
        assert img.size == (PORTRAIT_SIZE, PORTRAIT_SIZE)
        # Corners remain completely transparent.
        assert img.getpixel((0, 0))[3] == 0
        assert img.getpixel((PORTRAIT_SIZE - 1, PORTRAIT_SIZE - 1))[3] == 0
        # Center remains opaque.
        assert img.getpixel((PORTRAIT_SIZE // 2, PORTRAIT_SIZE // 2))[3] == 255

        # Find at least one semi-transparent outer glow pixel tinted with #E8572A (232, 87, 42).
        alpha = img.getchannel("A")
        glow_pixels = [
            img.getpixel((x, y))
            for y in range(0, PORTRAIT_SIZE, 2)
            for x in range(0, PORTRAIT_SIZE, 2)
            if 10 <= alpha.getpixel((x, y)) <= 200
        ]
        assert glow_pixels
        assert any(px[0] > 200 and px[1] < 120 and px[2] < 80 for px in glow_pixels)


async def test_ensure_portraits_solid_color_creates_four_and_second_call_is_noop(
    tmp_path: Path,
) -> None:
    store = CharacterStore(tmp_path / "data")
    initial = store.save(make_sheet("ignis", color_hex="#E8572A"))
    assert initial.version == 1

    backend = SolidColorImages()
    updated = await ensure_portraits(initial, backend, store=store)

    assert updated.version == 2
    assert updated.created_with.image_backend == "solid_color"
    assert updated.created_with.model == "solid_color"
    assert isinstance(updated.created_with.seed, int)
    assert set(updated.portraits) == set(PORTRAIT_EMOTIONS)

    god_dir = store.god_dir("ignis")
    mtimes: dict[Emotion, int] = {}
    for emotion in PORTRAIT_EMOTIONS:
        rel_path = updated.portraits[emotion]
        assert rel_path == f"portraits/{emotion.value}.png"
        file_path = god_dir / rel_path
        assert file_path.is_file()
        mtimes[emotion] = file_path.stat().st_mtime_ns
        with Image.open(file_path) as img:
            assert img.size == (1024, 1024)
            assert img.mode == "RGBA"
            assert img.getpixel((0, 0))[3] == 0
            assert img.getpixel((512, 512))[3] == 255

    # Reloaded from CharacterStore matches.
    assert store.get("ignis") == updated

    # Second call (even with stale initial sheet or updated sheet) is a no-op.
    spy = _SpyBackend()
    second = await ensure_portraits(updated, spy, store=store)
    third = await ensure_portraits(initial, spy, store=store)
    assert spy.calls == []
    assert second == updated
    assert third == updated
    assert store.get("ignis").version == 2
    for emotion in PORTRAIT_EMOTIONS:
        assert (god_dir / updated.portraits[emotion]).stat().st_mtime_ns == mtimes[emotion]


async def test_ensure_portraits_uses_same_seed_across_all_four_emotions(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "data")
    sheet = store.save(make_sheet("mira", appearance_prompt="silver moon goddess"))
    spy = _SpyBackend()

    updated = await ensure_portraits(sheet, spy, "stained glass bust", store=store)

    assert len(spy.calls) == 4
    seeds = {call[3] for call in spy.calls}
    assert len(seeds) == 1
    seed = next(iter(seeds))
    assert isinstance(seed, int)
    assert updated.created_with.seed == seed
    assert [call[1:3] for call in spy.calls] == [(1024, 1024)] * 4
    for emotion, call in zip(PORTRAIT_EMOTIONS, spy.calls, strict=True):
        assert call[0].startswith("stained glass bust, silver moon goddess")
        assert call[0].endswith(EMOTION_SUFFIXES[emotion])


async def test_ensure_portraits_regenerates_if_one_file_missing_or_force(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "data")
    sheet = store.save(make_sheet("ignis"))
    spy = _SpyBackend()

    v2 = await ensure_portraits(sheet, spy, store=store)
    assert len(spy.calls) == 4
    assert v2.version == 2

    # Delete one cached portrait -> regenerates all 4.
    (store.god_dir("ignis") / v2.portraits[Emotion.angry]).unlink()
    v3 = await ensure_portraits(v2, spy, store=store)
    assert len(spy.calls) == 8
    assert v3.version == 3

    # Force regenerates even when all 4 files exist.
    v4 = await ensure_portraits(v3, spy, store=store, force=True, seed=777)
    assert len(spy.calls) == 12
    assert v4.version == 4
    assert v4.created_with.seed == 777


async def test_ensure_portraits_local_file_copies_and_does_not_partial_write_on_error(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    store = CharacterStore(data_dir)
    sheet = store.save(make_sheet("ignis", appearance_prompt="angry fire spirit"))

    src_dir = store.god_dir("ignis") / "portraits_src"
    src_dir.mkdir(parents=True)
    for emotion in (Emotion.neutral, Emotion.angry, Emotion.pleased):
        (src_dir / f"{emotion.value}.png").write_bytes(make_png_bytes(512, 512))

    backend = LocalFileImages(data_dir=data_dir)
    # Missing shocked.png fails before writing any output files or bumping character.json.
    with pytest.raises(HubError) as exc:
        await ensure_portraits(sheet, backend, store=store)
    assert exc.value.code == HubErrorCode.NOT_FOUND
    assert not (store.god_dir("ignis") / "portraits").exists()
    assert store.get("ignis").version == 1

    # Add shocked.png and succeed.
    (src_dir / "shocked.png").write_bytes(make_png_bytes(512, 512))
    updated = await ensure_portraits(sheet, backend, store=store)
    assert updated.version == 2
    assert updated.created_with.image_backend == "local_file"
    assert updated.created_with.seed is None
    assert set(updated.portraits) == set(PORTRAIT_EMOTIONS)


async def test_episode_detection_blocks_generation_unless_forced(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    episodes_dir = tmp_path / "episodes"
    store = CharacterStore(data_dir)
    sheet = store.save(make_sheet("ignis"))
    backend = SolidColorImages()

    # No episodes dir yet -> inactive.
    assert is_episode_active(episodes_dir) is False

    # Ended episode -> inactive.
    ended = Episode.create(episodes_dir, "done")
    ended.record.ended_wall = datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC)
    ended.save()
    assert find_active_episodes(episodes_dir) == []
    assert is_episode_active(episodes_dir) is False

    # Active episode on disk (`ended_wall` is None) -> blocks generation.
    active = Episode.create(episodes_dir, "live")
    assert [ep.record.episode_id for ep in find_active_episodes(episodes_dir)] == [
        active.record.episode_id
    ]
    assert is_episode_active(episodes_dir) is True

    with pytest.raises(HubError) as exc:
        await ensure_portraits(sheet, backend, store=store, episodes_dir=episodes_dir)
    assert exc.value.code == HubErrorCode.GAME_REJECTED
    assert not (store.god_dir("ignis") / "portraits").exists()

    # In-process ServiceContainer holding an active episode also blocks generation.
    container = ServiceContainer()
    container.set("episode", active)
    assert is_episode_active(container=container) is True
    with pytest.raises(HubError) as container_exc:
        await ensure_portraits(sheet, backend, store=store, container=container)
    assert container_exc.value.code == HubErrorCode.GAME_REJECTED

    # `force=True` overrides the episode check.
    forced = await ensure_portraits(
        sheet, backend, store=store, episodes_dir=episodes_dir, force=True
    )
    assert forced.version == 2

    # When all 4 portraits already exist during an active episode, ensure_portraits is a no-op.
    noop = await ensure_portraits(forced, backend, store=store, episodes_dir=episodes_dir)
    assert noop == forced
