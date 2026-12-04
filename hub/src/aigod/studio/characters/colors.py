"""Color math (CIE76 delta-E and hue separation) in plain Python."""

from __future__ import annotations

import colorsys
import math
from collections.abc import Iterable
from dataclasses import dataclass

from aigod.contracts.common import COLOR_HEX_RE
from aigod.contracts.errors import HubError, HubErrorCode

DEFAULT_MIN_DELTA_E = 25.0
DEFAULT_HUE_SHIFT_DEG = 40.0

_NEAR_BLACK_LIGHTNESS = 0.2
_NEAR_WHITE_LIGHTNESS = 0.8
_LOW_SATURATION_THRESHOLD = 0.25
_FALLBACK_SATURATION = 0.65
_DARK_LIGHTNESS_STEPS = (0.25, 0.4, 0.55, 0.7)
_LIGHT_LIGHTNESS_STEPS = (0.75, 0.6, 0.45, 0.3)
_MID_LIGHTNESS_STEPS = (0.3, 0.7, 0.15, 0.85)


@dataclass(frozen=True, slots=True)
class ColorSeparation:
    """Result of `separate_color`."""

    color_hex: str
    adjusted: bool
    shift_degrees: float = 0.0
    note: str | None = None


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
) -> ColorSeparation:
    """Ensure `color_hex` is at least `min_delta_e` from `existing_colors`.

    When any existing color is closer than `min_delta_e` (CIE76), rotates hue in
    `shift_degrees` steps (40° by default). If hue rotation alone cannot separate
    (achromatic, near-black, or near-white colors), also tries saturation and
    lightness adjustments. If no candidate reaches `min_delta_e`, returns the
    candidate with the largest minimum delta-E, `adjusted=False`, and a
    `"could not separate"` note.
    """
    r, g, b = parse_hex_color(color_hex)
    normalized = format_hex_color(r, g, b)
    existing = [format_hex_color(*parse_hex_color(c)) for c in existing_colors]
    if not existing:
        return ColorSeparation(color_hex=normalized, adjusted=False, shift_degrees=0.0)

    initial_min_de = _min_delta_e(normalized, existing)
    if initial_min_de >= min_delta_e:
        return ColorSeparation(color_hex=normalized, adjusted=False, shift_degrees=0.0)

    best_min_de = initial_min_de
    best_color = normalized
    best_shift = 0.0

    def _consider(candidate: str, total_shift: float) -> ColorSeparation | None:
        nonlocal best_min_de, best_color, best_shift
        min_de = _min_delta_e(candidate, existing)
        if min_de >= min_delta_e:
            return ColorSeparation(
                color_hex=candidate,
                adjusted=True,
                shift_degrees=total_shift,
            )
        if min_de > best_min_de:
            best_min_de = min_de
            best_color = candidate
            best_shift = total_shift
        return None

    max_steps = max(1, round(360.0 / abs(shift_degrees))) if shift_degrees else 1
    for step in range(1, max_steps):
        total_shift = step * shift_degrees
        candidate = shift_hue(normalized, total_shift)
        if (found := _consider(candidate, total_shift)) is not None:
            return found

    hue, lightness, saturation = colorsys.rgb_to_hls(r / 255.0, g / 255.0, b / 255.0)
    if saturation < _LOW_SATURATION_THRESHOLD:
        adjusted_lightness = min(_NEAR_WHITE_LIGHTNESS, max(_NEAR_BLACK_LIGHTNESS, lightness))
        for step in range(1, max_steps + 1):
            total_shift = step * shift_degrees
            candidate = _hls_to_hex(
                (hue + total_shift / 360.0) % 1.0,
                adjusted_lightness,
                _FALLBACK_SATURATION,
            )
            if (found := _consider(candidate, total_shift)) is not None:
                return found

    if (
        lightness < _NEAR_BLACK_LIGHTNESS
        or lightness > _NEAR_WHITE_LIGHTNESS
        or saturation < _LOW_SATURATION_THRESHOLD
    ):
        target_sat = saturation if saturation >= _LOW_SATURATION_THRESHOLD else _FALLBACK_SATURATION
        if lightness < _NEAR_BLACK_LIGHTNESS:
            lightness_steps = _DARK_LIGHTNESS_STEPS
        elif lightness > _NEAR_WHITE_LIGHTNESS:
            lightness_steps = _LIGHT_LIGHTNESS_STEPS
        else:
            lightness_steps = _MID_LIGHTNESS_STEPS
        for cand_lightness in lightness_steps:
            for step in range(max_steps):
                total_shift = step * shift_degrees
                candidate = _hls_to_hex(
                    (hue + total_shift / 360.0) % 1.0,
                    cand_lightness,
                    target_sat,
                )
                if (found := _consider(candidate, total_shift)) is not None:
                    return found

    note = (
        f"could not separate {normalized} by CIE76 delta E {min_delta_e:g} from existing colors; "
        f"closest candidate {best_color} has delta E {best_min_de:.1f}"
    )
    return ColorSeparation(
        color_hex=best_color,
        adjusted=False,
        shift_degrees=best_shift,
        note=note,
    )


def _hls_to_hex(hue: float, lightness: float, saturation: float) -> str:
    nr, ng, nb = colorsys.hls_to_rgb(hue, lightness, saturation)
    return format_hex_color(round(nr * 255), round(ng * 255), round(nb * 255))


def _min_delta_e(candidate: str, existing: list[str]) -> float:
    return min(cie76_delta_e(candidate, other) for other in existing)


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
