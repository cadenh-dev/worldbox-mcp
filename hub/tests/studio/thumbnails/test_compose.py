"""Tests for `aigod.studio.thumbnails.compose`."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.studio.thumbnails.compose import (
    THUMBNAIL_HEIGHT,
    THUMBNAIL_WIDTH,
    GodArt,
    compose_thumbnail,
    truncate_title,
)


def _make_image_bytes(
    width: int = 1920,
    height: int = 1080,
    *,
    fmt: str = "JPEG",
    color: tuple[int, int, int] = (40, 80, 140),
) -> bytes:
    buf = io.BytesIO()
    mode = "RGBA" if fmt == "PNG" else "RGB"
    img = Image.new(mode, (width, height), color)
    img.save(buf, format=fmt)
    return buf.getvalue()


def test_compose_outputs_1280x720_png_and_is_deterministic(tmp_path: Path) -> None:
    portrait = tmp_path / "ignis.png"
    portrait.write_bytes(_make_image_bytes(256, 256, fmt="PNG", color=(220, 90, 40)))
    shot = _make_image_bytes(1600, 900, fmt="JPEG")
    gods = [
        GodArt(god_id="ignis", name="Ignis", color_hex="#E8572A", portrait_path=portrait),
        GodArt(god_id="aqua", name="Aqua", color_hex="#3399FF", portrait_path=None),
    ]

    first = compose_thumbnail(shot, gods, "Fall of the Crimson Empire")
    second = compose_thumbnail(shot, gods, "Fall of the Crimson Empire")

    assert first == second
    assert first.startswith(b"\x89PNG\r\n\x1a\n")
    with Image.open(io.BytesIO(first)) as opened:
        assert opened.format == "PNG"
        assert opened.size == (THUMBNAIL_WIDTH, THUMBNAIL_HEIGHT)


@pytest.mark.parametrize("god_count", [0, 1, 2])
def test_compose_supports_zero_one_or_two_gods(tmp_path: Path, god_count: int) -> None:
    portrait = tmp_path / "ignis.png"
    portrait.write_bytes(_make_image_bytes(256, 256, fmt="PNG", color=(220, 90, 40)))
    shot = _make_image_bytes(800, 600, fmt="JPEG", color=(30, 120, 70))
    pool = [
        GodArt(god_id="ignis", name="Ignis", color_hex="#E8572A", portrait_path=portrait),
        GodArt(god_id="aqua", name="Aqua", color_hex="#3399FF", portrait_path=None),
    ]

    out = compose_thumbnail(shot, pool[:god_count], "Battle at Dawn")

    with Image.open(io.BytesIO(out)) as opened:
        assert opened.size == (THUMBNAIL_WIDTH, THUMBNAIL_HEIGHT)


def test_compose_portrait_and_color_disc_fallback_differ(tmp_path: Path) -> None:
    shot = _make_image_bytes(1280, 720, fmt="JPEG", color=(20, 20, 30))
    portrait = tmp_path / "ignis.png"
    portrait.write_bytes(_make_image_bytes(256, 256, fmt="PNG", color=(240, 240, 240)))

    with_portrait = compose_thumbnail(
        shot,
        [GodArt(god_id="ignis", name="Ignis", color_hex="#E8572A", portrait_path=portrait)],
        "Short Title",
    )
    without_portrait = compose_thumbnail(
        shot,
        [GodArt(god_id="ignis", name="Ignis", color_hex="#E8572A", portrait_path=None)],
        "Short Title",
    )
    missing_file = compose_thumbnail(
        shot,
        [
            GodArt(
                god_id="ignis",
                name="Ignis",
                color_hex="#E8572A",
                portrait_path=tmp_path / "missing.png",
            )
        ],
        "Short Title",
    )

    assert with_portrait != without_portrait
    assert without_portrait == missing_file


def test_compose_long_title_wraps_to_two_lines_and_is_cut() -> None:
    long_title = (
        "The Great Northern Rebellion Shatters Three Ancient Kingdoms "
        "Before Winter Ends Across the Entire Continent"
    )
    cut = truncate_title(long_title)
    assert len(cut) <= 60
    assert cut == "The Great Northern Rebellion Shatters Three Ancient Kingdoms"

    shot = _make_image_bytes(1280, 720, fmt="JPEG")
    out = compose_thumbnail(
        shot,
        [
            GodArt(god_id="ignis", name="Ignis", color_hex="#E8572A"),
            GodArt(god_id="aqua", name="Aqua", color_hex="#3399FF"),
        ],
        long_title,
    )
    with Image.open(io.BytesIO(out)) as opened:
        assert opened.size == (THUMBNAIL_WIDTH, THUMBNAIL_HEIGHT)


@pytest.mark.parametrize("bad_bytes", [b"", b"not-an-image"])
def test_compose_bad_bytes_raises_bad_args(bad_bytes: bytes) -> None:
    with pytest.raises(HubError) as exc_info:
        compose_thumbnail(bad_bytes, [], "Title")
    assert exc_info.value.code == HubErrorCode.BAD_ARGS


def test_compose_decompression_bomb_raises_bad_args(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)
    bomb_bytes = _make_image_bytes(64, 64, fmt="PNG")

    with pytest.raises(HubError) as exc_info:
        compose_thumbnail(bomb_bytes, [], "Title")
    assert exc_info.value.code == HubErrorCode.BAD_ARGS
