"""Color math (CIE76 delta-E and hue separation) in plain Python."""

from __future__ import annotations

import colorsys
import math
from collections.abc import Iterable

from aigod.contracts.common import COLOR_HEX_RE
from aigod.contracts.errors import HubError, HubErrorCode

DEFAULT_MIN_DELTA_E = 25.0
DEFAULT_HUE_SHIFT_DEG = 40.0

# CIE D65 standard illuminant white point (normalized Yn = 1.0).
_D65_XN = 0.95047
_D65_YN = 1.00000
_D65_ZN = 1.08883
_LAB_DELTA = 6.0 / 29.0
_LAB_EPSILON = _LAB_DELTA**3
_LAB_FACTOR = 1.0 / (3.0 * _LAB_DELTA * _LAB_DELTA)
_LAB_OFFSET = 4.0 / 29.0


def parse_hex_color(color_hex: str) -> tuple[int, int, int]:
    """Parse a `#RRGGBB` string into 8-bit `(r, g, b)` channels."""
    if not isinstance(color_hex, str) or COLOR_HEX_RE.fullmatch(color_hex) is None:
        raise HubError(HubErrorCode.BAD_ARGS, "color_hex must be #RRGGBB")
    return (
        int(color_hex[1:3], 16),
        int(color_hex[3:5], 16),
        int(color_hex[5:7], 16),
    )


def format_hex_color(r: int, g: int, b: int) -> str:
    """Format 8-bit RGB channels as uppercase `#RRGGBB`."""
    return f"#{_clamp_byte(r):02X}{_clamp_byte(g):02X}{_clamp_byte(b):02X}"


def rgb_to_lab(r: int, g: int, b: int) -> tuple[float, float, float]:
    """Convert 8-bit sRGB channels to CIE L*a*b* (D65)."""
    rl = _linearize_srgb(r / 255.0)
    gl = _linearize_srgb(g / 255.0)
    bl = _linearize_srgb(b / 255.0)

    x = 0.4124564 * rl + 0.3575761 * gl + 0.1804375 * bl
    y = 0.2126729 * rl + 0.7151522 * gl + 0.0721750 * bl
    z = 0.0193339 * rl + 0.1191920 * gl + 0.9503041 * bl

    fx = _lab_f(x / _D65_XN)
    fy = _lab_f(y / _D65_YN)
    fz = _lab_f(z / _D65_ZN)

    l_star = 116.0 * fy - 16.0
    a_star = 500.0 * (fx - fy)
    b_star = 200.0 * (fy - fz)
    return (l_star, a_star, b_star)


def cie76_delta_e(color_a: str, color_b: str) -> float:
    """Return the CIE76 Euclidean distance in L*a*b* between two `#RRGGBB` colors."""
    l1, a1, b1 = rgb_to_lab(*parse_hex_color(color_a))
    l2, a2, b2 = rgb_to_lab(*parse_hex_color(color_b))
    return math.sqrt((l1 - l2) ** 2 + (a1 - a2) ** 2 + (b1 - b2) ** 2)


def shift_hue(color_hex: str, degrees: float = DEFAULT_HUE_SHIFT_DEG) -> str:
    """Shift a `#RRGGBB` color's HSL hue by `degrees` (default 40°)."""
    r, g, b = parse_hex_color(color_hex)
    hue, lightness, saturation = colorsys.rgb_to_hls(r / 255.0, g / 255.0, b / 255.0)
    shifted_hue = (hue + degrees / 360.0) % 1.0
    nr, ng, nb = colorsys.hls_to_rgb(shifted_hue, lightness, saturation)
    return format_hex_color(round(nr * 255), round(ng * 255), round(nb * 255))


def separate_color(
    color_hex: str,
    existing_colors: Iterable[str],
    *,
    min_delta_e: float = DEFAULT_MIN_DELTA_E,
    shift_degrees: float = DEFAULT_HUE_SHIFT_DEG,
) -> tuple[str, bool]:
    """Ensure `color_hex` is at least `min_delta_e` from `existing_colors`.

    When any existing color is closer than `min_delta_e` (CIE76), shifts hue by
    `shift_degrees` (40° by default) until separated or a full rotation is
    checked. Returns `(final_color_hex, was_adjusted)`.
    """
    parse_hex_color(color_hex)
    existing = [c for c in existing_colors]
    if not existing:
        return color_hex, False

    if not _too_close(color_hex, existing, min_delta_e):
        return color_hex, False

    candidate = color_hex
    # 9 steps of 40 degrees completes a 360-degree rotation.
    max_steps = max(1, round(360.0 / abs(shift_degrees))) if shift_degrees else 1
    for _ in range(max_steps):
        candidate = shift_hue(candidate, shift_degrees)
        if not _too_close(candidate, existing, min_delta_e):
            return candidate, True

    # Achromatic colors (e.g. grays with saturation == 0) cannot move by hue alone.
    # Give them moderate saturation so the hue shift actually separates them.
    r, g, b = parse_hex_color(color_hex)
    hue, lightness, saturation = colorsys.rgb_to_hls(r / 255.0, g / 255.0, b / 255.0)
    if saturation < 0.25:
        adjusted_lightness = min(0.8, max(0.2, lightness))
        nr, ng, nb = colorsys.hls_to_rgb(
            (hue + shift_degrees / 360.0) % 1.0,
            adjusted_lightness,
            0.65,
        )
        saturated = format_hex_color(round(nr * 255), round(ng * 255), round(nb * 255))
        for _ in range(max_steps):
            if not _too_close(saturated, existing, min_delta_e):
                return saturated, True
            saturated = shift_hue(saturated, shift_degrees)
        return saturated, True

    return candidate, True


def _too_close(candidate: str, existing: list[str], min_delta_e: float) -> bool:
    return any(cie76_delta_e(candidate, other) < min_delta_e for other in existing)


def _linearize_srgb(channel: float) -> float:
    if channel <= 0.04045:
        return channel / 12.92
    return ((channel + 0.055) / 1.055) ** 2.4


def _lab_f(t: float) -> float:
    if t > _LAB_EPSILON:
        return t ** (1.0 / 3.0)
    return _LAB_FACTOR * t + _LAB_OFFSET


def _clamp_byte(value: int) -> int:
    return max(0, min(255, int(value)))
