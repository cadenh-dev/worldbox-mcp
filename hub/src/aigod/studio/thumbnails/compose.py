"""Pure Pillow thumbnail composition for episodes."""

from __future__ import annotations

import io
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError

from aigod.contracts.common import COLOR_HEX_RE
from aigod.contracts.errors import HubError, HubErrorCode

THUMBNAIL_WIDTH = 1280
THUMBNAIL_HEIGHT = 720
GRADIENT_FRACTION = 0.40
GRADIENT_MAX_ALPHA = 215
PORTRAIT_DIAMETER = 260
RING_WIDTH = 6
PORTRAIT_MARGIN_X = 40
PORTRAIT_MARGIN_Y = 36
TITLE_MAX_CHARS = 60
TITLE_MAX_LINES = 2
TITLE_FONT_SIZES = (48, 40, 34)
TITLE_STROKE_WIDTH = 4
TITLE_FILL = (255, 255, 255, 255)
TITLE_STROKE_FILL = (15, 15, 20, 255)
_PORTRAIT_BACKDROP = (20, 20, 28, 255)


@dataclass(frozen=True)
class GodArt:
    """Visual metadata for one god portrait slot on a thumbnail."""

    god_id: str
    name: str
    color_hex: str
    portrait_path: Path | None = None


def _parse_color_rgb(color_hex: str) -> tuple[int, int, int]:
    if not isinstance(color_hex, str) or COLOR_HEX_RE.fullmatch(color_hex) is None:
        raise HubError(HubErrorCode.BAD_ARGS, "color_hex must be #RRGGBB")
    return (
        int(color_hex[1:3], 16),
        int(color_hex[3:5], 16),
        int(color_hex[5:7], 16),
    )


def truncate_title(text: str, max_chars: int = TITLE_MAX_CHARS) -> str:
    """Normalize whitespace and cut `text` to `max_chars` on a word boundary."""
    if not isinstance(text, str):
        raise HubError(HubErrorCode.BAD_ARGS, "title must be a string")
    clean = " ".join(text.split())
    if not clean:
        raise HubError(HubErrorCode.BAD_ARGS, "title must not be empty")
    if len(clean) <= max_chars:
        return clean
    prefix = clean[:max_chars]
    if clean[max_chars] != " " and " " in prefix:
        prefix = prefix.rsplit(" ", 1)[0]
    return prefix.rstrip()


def _open_rgba(image_bytes: bytes, label: str) -> Image.Image:
    if not image_bytes:
        raise HubError(HubErrorCode.BAD_ARGS, f"{label} image bytes are empty")
    try:
        with Image.open(io.BytesIO(image_bytes)) as opened:
            return opened.convert("RGBA")
    except (Image.DecompressionBombError, UnidentifiedImageError, OSError, ValueError) as exc:
        raise HubError(HubErrorCode.BAD_ARGS, f"invalid {label} image: {exc}") from exc


def _bottom_gradient(width: int, height: int) -> Image.Image:
    start_y = int(round(height * (1.0 - GRADIENT_FRACTION)))
    span = max(1, height - start_y - 1)
    ramp = Image.new("L", (1, height), 0)
    for y in range(start_y, height):
        alpha = int(round(GRADIENT_MAX_ALPHA * ((y - start_y) / span)))
        ramp.putpixel((0, y), alpha)
    alpha_layer = ramp.resize((width, height), resample=Image.Resampling.NEAREST)
    scrim = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    scrim.putalpha(alpha_layer)
    return scrim


def _render_god_badge(god: GodArt) -> Image.Image:
    rgb = _parse_color_rgb(god.color_hex)
    scale = 2
    outer = PORTRAIT_DIAMETER * scale
    ring = RING_WIDTH * scale
    badge = Image.new("RGBA", (outer, outer), (0, 0, 0, 0))
    draw = ImageDraw.Draw(badge)
    draw.ellipse((0, 0, outer - 1, outer - 1), fill=(*rgb, 255))

    if god.portrait_path is not None and god.portrait_path.is_file():
        try:
            portrait_bytes = god.portrait_path.read_bytes()
        except OSError as exc:
            raise HubError(
                HubErrorCode.BAD_ARGS,
                f"cannot read portrait for {god.god_id}: {exc}",
            ) from exc
        portrait_rgba = _open_rgba(portrait_bytes, f"portrait ({god.god_id})")
        inner = outer - 2 * ring
        fitted = ImageOps.fit(
            portrait_rgba,
            (inner, inner),
            method=Image.Resampling.LANCZOS,
            centering=(0.5, 0.5),
        )
        backdrop = Image.new("RGBA", (inner, inner), _PORTRAIT_BACKDROP)
        composed_inner = Image.alpha_composite(backdrop, fitted)
        mask = Image.new("L", (inner, inner), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, inner - 1, inner - 1), fill=255)
        badge.paste(composed_inner, (ring, ring), mask)

    return badge.resize((PORTRAIT_DIAMETER, PORTRAIT_DIAMETER), resample=Image.Resampling.LANCZOS)


def _split_long_word(
    word: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_w: int,
) -> list[str]:
    if font.getlength(word) <= max_w:
        return [word]
    chunks: list[str] = []
    chunk = ""
    for ch in word:
        candidate = f"{chunk}{ch}"
        if font.getlength(candidate) <= max_w or not chunk:
            chunk = candidate
        else:
            chunks.append(chunk)
            chunk = ch
    if chunk:
        chunks.append(chunk)
    return chunks


def _wrap_words(
    words: list[str],
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_w: int,
) -> list[str]:
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = word if not current else f"{current} {word}"
        if font.getlength(candidate) <= max_w:
            current = candidate
            continue
        if current:
            lines.append(current)
            current = ""
        parts = _split_long_word(word, font, max_w)
        lines.extend(parts[:-1])
        current = parts[-1]
    if current:
        lines.append(current)
    return lines


def _fit_title_text(
    title: str, max_width: int
) -> tuple[str, ImageFont.FreeTypeFont | ImageFont.ImageFont]:
    words = truncate_title(title).split(" ")
    chosen_font: ImageFont.FreeTypeFont | ImageFont.ImageFont = ImageFont.load_default(
        size=TITLE_FONT_SIZES[-1]
    )
    chosen_lines: list[str] = words
    for size in TITLE_FONT_SIZES:
        font = ImageFont.load_default(size=size)
        lines = _wrap_words(words, font, max_width)
        chosen_font = font
        chosen_lines = lines
        if len(lines) <= TITLE_MAX_LINES:
            break
    return "\n".join(chosen_lines[:TITLE_MAX_LINES]), chosen_font


def compose_thumbnail(screenshot: bytes, gods: Sequence[GodArt], title: str) -> bytes:
    """Compose a deterministic 1280x720 PNG thumbnail from a screenshot, gods, and title."""
    base_rgba = _open_rgba(screenshot, "screenshot")
    canvas = ImageOps.fit(
        base_rgba,
        (THUMBNAIL_WIDTH, THUMBNAIL_HEIGHT),
        method=Image.Resampling.LANCZOS,
        centering=(0.5, 0.5),
    )
    canvas = Image.alpha_composite(canvas, _bottom_gradient(THUMBNAIL_WIDTH, THUMBNAIL_HEIGHT))

    shown_gods = list(gods[:2])
    badge_y = THUMBNAIL_HEIGHT - PORTRAIT_MARGIN_Y - PORTRAIT_DIAMETER
    if len(shown_gods) >= 1:
        left_badge = _render_god_badge(shown_gods[0])
        canvas.alpha_composite(left_badge, (PORTRAIT_MARGIN_X, badge_y))
    if len(shown_gods) >= 2:
        right_badge = _render_god_badge(shown_gods[1])
        right_x = THUMBNAIL_WIDTH - PORTRAIT_MARGIN_X - PORTRAIT_DIAMETER
        canvas.alpha_composite(right_badge, (right_x, badge_y))

    if shown_gods:
        text_max_width = THUMBNAIL_WIDTH - 2 * (PORTRAIT_MARGIN_X + PORTRAIT_DIAMETER) - 48
    else:
        text_max_width = THUMBNAIL_WIDTH - 2 * PORTRAIT_MARGIN_X - 48

    wrapped_title, font = _fit_title_text(title, text_max_width)
    text_center_x = THUMBNAIL_WIDTH // 2
    text_center_y = badge_y + PORTRAIT_DIAMETER // 2

    draw = ImageDraw.Draw(canvas)
    draw.multiline_text(
        (text_center_x, text_center_y),
        wrapped_title,
        font=font,
        fill=TITLE_FILL,
        stroke_width=TITLE_STROKE_WIDTH,
        stroke_fill=TITLE_STROKE_FILL,
        align="center",
        anchor="mm",
        spacing=10,
    )

    out = io.BytesIO()
    canvas.save(out, format="PNG")
    return out.getvalue()
