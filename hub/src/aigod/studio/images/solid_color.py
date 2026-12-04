"""Solid-color portrait backend for tests and offline dry runs."""

from __future__ import annotations

import asyncio
import hashlib
import io
import re

from PIL import Image, ImageDraw, ImageFont

from aigod.contracts.common import COLOR_HEX_RE
from aigod.studio.images._common import (
    current_portrait_context,
    validate_dimensions,
    validate_prompt,
)

_WORD_RE = re.compile(r"[A-Za-z0-9]+")


def _extract_initials(text: str) -> str:
    words = _WORD_RE.findall(text)
    if not words:
        return "GD"
    if len(words) == 1:
        return words[0][:2].upper()
    return (words[0][0] + words[1][0]).upper()


def _parse_hex_rgb(color_hex: str) -> tuple[int, int, int]:
    return (
        int(color_hex[1:3], 16),
        int(color_hex[3:5], 16),
        int(color_hex[5:7], 16),
    )


def _deterministic_rgb(prompt: str, seed: int | None) -> tuple[int, int, int]:
    key = f"{seed}:{prompt}" if seed is not None else prompt
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    # Keep channels in [56, 215] so portraits are visibly colored and legible.
    return (
        56 + (digest[0] % 160),
        56 + (digest[1] % 160),
        56 + (digest[2] % 160),
    )


def _contrast_ink(rgb: tuple[int, int, int]) -> tuple[int, int, int, int]:
    luminance = 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
    return (18, 18, 22, 255) if luminance > 150 else (248, 248, 252, 255)


def _render_solid_png(
    *,
    width: int,
    height: int,
    rgb: tuple[int, int, int],
    initials: str,
) -> bytes:
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    diameter = max(4, int(round(min(width, height) * 0.78)))
    left = (width - diameter) // 2
    top = (height - diameter) // 2
    right = left + diameter
    bottom = top + diameter

    draw.ellipse((left, top, right, bottom), fill=(*rgb, 255))

    font_size = max(12, int(round(diameter * 0.36)))
    font = ImageFont.load_default(size=font_size)
    ink = _contrast_ink(rgb)
    draw.text(
        (width / 2, height / 2),
        initials,
        fill=ink,
        font=font,
        anchor="mm",
    )

    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


class SolidColorImages:
    """`ImageBackend` rendering a centered colored medallion with initials on transparent RGBA."""

    backend_name = "solid_color"
    model_name = "solid_color"
    supports_seed = True

    def __init__(
        self,
        *,
        color_hex: str | None = None,
        initials: str | None = None,
    ) -> None:
        if color_hex is not None and COLOR_HEX_RE.fullmatch(color_hex) is None:
            from aigod.contracts.errors import HubError, HubErrorCode

            raise HubError(HubErrorCode.BAD_ARGS, "color_hex must be #RRGGBB")
        self._color_hex = color_hex
        self._initials = initials

    async def generate(
        self,
        prompt: str,
        width: int,
        height: int,
        seed: int | None = None,
    ) -> bytes:
        """Render a colored PNG with initials and transparent margins."""
        clean_prompt = validate_prompt(prompt)
        w, h = validate_dimensions(width, height)

        ctx = current_portrait_context()
        if self._initials is not None and self._initials.strip():
            initials = self._initials.strip()[:2].upper()
        elif ctx is not None and ctx.name:
            initials = _extract_initials(ctx.name)
        elif ctx is not None:
            initials = _extract_initials(ctx.god_id)
        else:
            initials = _extract_initials(clean_prompt)

        if self._color_hex is not None:
            rgb = _parse_hex_rgb(self._color_hex)
        elif ctx is not None and ctx.color_hex and COLOR_HEX_RE.fullmatch(ctx.color_hex):
            rgb = _parse_hex_rgb(ctx.color_hex)
        else:
            rgb = _deterministic_rgb(clean_prompt, seed)

        return await asyncio.to_thread(
            _render_solid_png,
            width=w,
            height=h,
            rgb=rgb,
            initials=initials,
        )
