"""Tests for `ensure_portraits`, Pillow post-processing, seeds, and episode guard."""

from __future__ import annotations

import io
import os
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from images_support import make_huge_png_bytes, make_png_bytes, make_sheet
from PIL import Image

from aigod.contracts.common import Emotion
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.studio import CharacterSheet
from aigod.core.container import ServiceContainer
from aigod.core.episode import Episode
from aigod.studio.characters.store import CharacterStore
from aigod.studio.images import (
    ACTIVE_EPISODE_WINDOW_S,
    DEFAULT_PORTRAIT_STYLE,
    EMOTION_SUFFIXES,
    PORTRAIT_EMOTIONS,
    PORTRAIT_SIZE,
    LocalFileImages,
    SolidColorImages,
    build_portrait_prompt,
    derive_seed,
    ensure_portraits,
    episode_activity_wall,
    find_active_episodes,
    is_episode_active,
    newest_episode_dir,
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


class _EditingBackend(_SpyBackend):
    """`ImageBackend` double that edits the character sheet while it generates."""

    def __init__(self, store: CharacterStore, god_id: str, catchphrases: list[str]) -> None:
        super().__init__()
        self._store = store
        self._god_id = god_id
        self._catchphrases = catchphrases
        self._edited = False

    async def generate(
        self, prompt: str, width: int, height: int, seed: int | None = None
    ) -> bytes:
        if not self._edited:
            self._edited = True
            current: CharacterSheet | None = self._store.get(self._god_id)
            assert current is not None
            self._store.save(current.model_copy(update={"catchphrases": self._catchphrases}))
        return await super().generate(prompt, width, height, seed)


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


def test_postprocess_portrait_rejects_a_decompression_bomb() -> None:
    with pytest.raises(HubError) as exc:
        postprocess_portrait(make_huge_png_bytes(), "#E8572A")
    assert exc.value.code == HubErrorCode.BAD_ARGS
    assert "invalid portrait image" in exc.value.message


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


def _backdate(folder: Path, seconds: float) -> None:
    """Set the mtime of every file in `folder` to `seconds` ago."""
    past = time.time() - seconds
    for path in folder.iterdir():
        if path.is_file():
            os.utime(path, (past, past))


async def test_episode_guard_blocks_generation_during_a_fresh_episode(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    episodes_dir = tmp_path / "episodes"
    store = CharacterStore(data_dir)
    sheet = store.save(make_sheet("ignis"))
    backend = SolidColorImages()

    # No episodes dir yet -> inactive.
    assert is_episode_active(episodes_dir) is False

    live = Episode.create(episodes_dir, "live")
    assert live.record.ended_wall is None
    assert newest_episode_dir(episodes_dir) == live.path
    assert [ep.record.episode_id for ep in find_active_episodes(episodes_dir)] == [
        live.record.episode_id
    ]
    assert is_episode_active(episodes_dir) is True

    with pytest.raises(HubError) as exc:
        await ensure_portraits(sheet, backend, store=store, episodes_dir=episodes_dir)
    assert exc.value.code == HubErrorCode.GAME_REJECTED
    assert not (store.god_dir("ignis") / "portraits").exists()

    # An in-process ServiceContainer holding an active episode blocks generation too.
    container = ServiceContainer()
    container.set("episode", live)
    assert is_episode_active(container=container) is True
    with pytest.raises(HubError) as container_exc:
        await ensure_portraits(sheet, backend, store=store, container=container)
    assert container_exc.value.code == HubErrorCode.GAME_REJECTED


async def test_episode_guard_ignores_an_episode_backdated_by_an_hour(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    episodes_dir = tmp_path / "episodes"
    store = CharacterStore(data_dir)
    sheet = store.save(make_sheet("ignis"))

    stale = Episode.create(episodes_dir, "stale")
    assert stale.record.ended_wall is None
    _backdate(stale.path, 3600)

    # Still the newest episode folder, but nothing in it moved for an hour.
    assert newest_episode_dir(episodes_dir) == stale.path
    assert episode_activity_wall(stale.path) == pytest.approx(time.time() - 3600, abs=60)
    assert ACTIVE_EPISODE_WINDOW_S == 15 * 60
    assert find_active_episodes(episodes_dir) == []
    assert is_episode_active(episodes_dir) is False

    updated = await ensure_portraits(
        sheet, SolidColorImages(), store=store, episodes_dir=episodes_dir
    )
    assert updated.version == 2
    assert set(updated.portraits) == set(PORTRAIT_EMOTIONS)


async def test_episode_guard_only_inspects_the_newest_episode_folder(tmp_path: Path) -> None:
    episodes_dir = tmp_path / "episodes"

    older = Episode.create(episodes_dir, "alpha")
    newest = Episode.create(episodes_dir, "zulu")
    assert newest_episode_dir(episodes_dir) == newest.path
    assert is_episode_active(episodes_dir) is True

    # Ending the newest episode quiets the guard even though the older one is open.
    newest.record.ended_wall = datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC)
    newest.save()
    assert older.record.ended_wall is None
    assert find_active_episodes(episodes_dir) == []
    assert is_episode_active(episodes_dir) is False


@pytest.mark.parametrize(
    "payload",
    ["{not json", "{}", '{"episode_id": "bogus"}'],
    ids=["bad_json", "missing_fields", "missing_wall_time"],
)
async def test_episode_guard_skips_an_unreadable_episode_and_force_still_passes(
    tmp_path: Path, payload: str
) -> None:
    data_dir = tmp_path / "data"
    episodes_dir = tmp_path / "episodes"
    store = CharacterStore(data_dir)
    sheet = store.save(make_sheet("ignis"))

    broken = Episode.create(episodes_dir, "broken")
    (broken.path / "episode.json").write_text(payload, encoding="utf-8")

    # Unreadable episodes are skipped, never raised.
    assert find_active_episodes(episodes_dir) == []
    assert is_episode_active(episodes_dir) is False

    updated = await ensure_portraits(
        sheet, SolidColorImages(), store=store, episodes_dir=episodes_dir
    )
    assert updated.version == 2

    # `--force` skips the guard entirely, so a corrupt episode.json cannot raise either.
    forced = await ensure_portraits(
        updated, SolidColorImages(), store=store, episodes_dir=episodes_dir, force=True
    )
    assert forced.version == 3


async def test_episode_guard_force_passes_and_records_a_seed(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    episodes_dir = tmp_path / "episodes"
    store = CharacterStore(data_dir)
    sheet = store.save(make_sheet("ignis"))
    backend = SolidColorImages()

    live = Episode.create(episodes_dir, "live")
    assert live.record.ended_wall is None
    assert is_episode_active(episodes_dir) is True

    forced = await ensure_portraits(
        sheet, backend, store=store, episodes_dir=episodes_dir, force=True
    )
    assert forced.version == 2
    assert isinstance(forced.created_with.seed, int)

    # Once all four exist, even an active episode is a no-op without --force.
    noop = await ensure_portraits(forced, backend, store=store, episodes_dir=episodes_dir)
    assert noop == forced


async def test_ensure_portraits_keeps_edits_made_while_the_backend_ran(tmp_path: Path) -> None:
    store = CharacterStore(tmp_path / "data")
    sheet = store.save(make_sheet("ignis"))
    backend = _EditingBackend(store, "ignis", ["Rise, and burn bright."])

    updated = await ensure_portraits(sheet, backend, store=store)

    # The edit made during generation survives the portrait save.
    assert updated.catchphrases == ["Rise, and burn bright."]
    assert set(updated.portraits) == set(PORTRAIT_EMOTIONS)
    assert updated.created_with.image_backend == "spy"
    reloaded = store.get("ignis")
    assert reloaded == updated
    assert updated.version == 3


async def test_force_uses_a_fresh_random_seed_and_keeps_it_in_created_with(
    tmp_path: Path,
) -> None:
    store = CharacterStore(tmp_path / "data")
    sheet = store.save(make_sheet("mira", appearance_prompt="silver moon goddess"))
    spy = _SpyBackend()

    first = await ensure_portraits(sheet, spy, store=store)
    # A first draw stays deterministic, so a retry reproduces the same portraits.
    assert first.created_with.seed == derive_seed("mira", "silver moon goddess")

    forced_a = await ensure_portraits(first, spy, store=store, force=True)
    forced_b = await ensure_portraits(forced_a, spy, store=store, force=True)

    seeds = [
        first.created_with.seed,
        forced_a.created_with.seed,
        forced_b.created_with.seed,
    ]
    assert all(isinstance(seed, int) for seed in seeds)
    assert all(1 <= seed < 2**31 for seed in seeds)
    assert len(set(seeds)) == 3
    # Every emotion of one draw shares the recorded seed.
    assert [call[3] for call in spy.calls[4:8]] == [forced_a.created_with.seed] * 4

    # An explicit seed wins over the random one.
    explicit = await ensure_portraits(forced_b, spy, store=store, force=True, seed=4242)
    assert explicit.created_with.seed == 4242
    assert [call[3] for call in spy.calls[12:]] == [4242] * 4
