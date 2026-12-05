"""Pure centered 9:16 crop math and ffmpeg filter string builder."""

from __future__ import annotations

from aigod.contracts.errors import HubError, HubErrorCode


def round_even(value: float) -> int:
    """Round a non-negative number to the nearest even integer."""
    return int(round(value / 2.0)) * 2


def crop_dimensions(width: int, height: int) -> tuple[int, int, int, int]:
    """Compute centered `(crop_width, crop_height, x, y)` for a 9:16 vertical crop.

    Crop width is `round_even(height * 9 / 16)`, or the full `width` when narrower.
    The horizontal offset `x` is `(width - crop_width) / 2` rounded to an even integer.
    """
    if width <= 0 or height <= 0:
        raise HubError(
            HubErrorCode.BAD_ARGS,
            f"video dimensions must be positive, got {width}x{height}",
        )
    target_w = round_even(height * 9 / 16)
    cw = width if width < target_w else target_w
    x = round_even((width - cw) / 2.0)
    # Keep crop strictly inside the source width even on edge rounding.
    if x + cw > width:
        x = max(0, (width - cw) & ~1)
    return cw, height, x, 0


def crop_filter(width: int, height: int) -> str:
    """Return the ffmpeg `crop=W:H:X:Y` filter string for a centered 9:16 cut."""
    cw, ch, x, y = crop_dimensions(width, height)
    return f"crop={cw}:{ch}:{x}:{y}"
