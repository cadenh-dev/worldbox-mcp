"""Pillow post-processing for god expression portraits."""

from __future__ import annotations

import io

from PIL import Image, ImageFilter, ImageOps, UnidentifiedImageError

from aigod.contracts.common import COLOR_HEX_RE
from aigod.contracts.errors import HubError, HubErrorCode
from aigod.studio.images._common import PORTRAIT_SIZE

DEFAULT_GLOW_DILATE_SIZE = 9
DEFAULT_GLOW_BLUR_RADIUS = 5.0
DEFAULT_GLOW_OPACITY = 0.85


def _parse_color_rgb(color_hex: str) -> tuple[int, int, int]:
    if not isinstance(color_hex, str) or COLOR_HEX_RE.fullmatch(color_hex) is None:
        raise HubError(HubErrorCode.BAD_ARGS, "color_hex must be #RRGGBB")
    return (
        int(color_hex[1:3], 16),
        int(color_hex[3:5], 16),
        int(color_hex[5:7], 16),
    )


def postprocess_portrait(
    png_bytes: bytes,
    color_hex: str,
    *,
    size: int = PORTRAIT_SIZE,
    glow_dilate_size: int = DEFAULT_GLOW_DILATE_SIZE,
    glow_blur_radius: float = DEFAULT_GLOW_BLUR_RADIUS,
    glow_opacity: float = DEFAULT_GLOW_OPACITY,
) -> bytes:
    """Normalize a portrait to a square 1024 px transparent PNG with a thin outer glow."""
    if isinstance(size, bool) or not isinstance(size, int) or size < 16:
        raise HubError(HubErrorCode.BAD_ARGS, "portrait size must be an integer >= 16")
    if not png_bytes:
        raise HubError(HubErrorCode.BAD_ARGS, "portrait image bytes are empty")
    rgb = _parse_color_rgb(color_hex)

    try:
        with Image.open(io.BytesIO(png_bytes)) as opened:
            rgba = opened.convert("RGBA")
    except (Image.DecompressionBombError, UnidentifiedImageError, OSError, ValueError) as exc:
        raise HubError(HubErrorCode.BAD_ARGS, f"invalid portrait image: {exc}") from exc

    fitted = ImageOps.contain(rgba, (size, size), method=Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    offset_x = (size - fitted.width) // 2
    offset_y = (size - fitted.height) // 2
    canvas.paste(fitted, (offset_x, offset_y), fitted)

    alpha = canvas.getchannel("A")
    dilate_size = glow_dilate_size if glow_dilate_size % 2 == 1 else glow_dilate_size + 1
    dilated = alpha.filter(ImageFilter.MaxFilter(size=max(3, dilate_size)))
    blurred = dilated.filter(ImageFilter.GaussianBlur(radius=max(0.0, glow_blur_radius)))
    if glow_opacity < 1.0:
        blurred = blurred.point(lambda a: min(255, int(round(a * max(0.0, glow_opacity)))))

    glow_layer = Image.new("RGBA", (size, size), (*rgb, 0))
    glow_layer.putalpha(blurred)
    composited = Image.alpha_composite(glow_layer, canvas)

    buf = io.BytesIO()
    composited.save(buf, format="PNG")
    return buf.getvalue()
