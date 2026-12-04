"""Tests for CIE76 delta-E color distance and hue separation."""

from __future__ import annotations

import colorsys

import pytest

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.studio.characters.colors import (
    ColorSeparation,
    cie76_delta_e,
    format_hex_color,
    parse_hex_color,
    separate_color,
    shift_hue,
)


def test_cie76_delta_e_identity_and_distance() -> None:
    assert cie76_delta_e("#E8572A", "#E8572A") == pytest.approx(0.0)
    assert cie76_delta_e("#E8572A", "#EA5A2E") < 25.0
    assert cie76_delta_e("#E8572A", "#2A8BE8") > 25.0


def test_shift_hue_rotates_by_40_degrees() -> None:
    shifted = shift_hue("#FF0000", 40.0)
    r, g, b = parse_hex_color(shifted)
    hue, _lightness, _saturation = colorsys.rgb_to_hls(r / 255.0, g / 255.0, b / 255.0)
    assert hue * 360.0 == pytest.approx(40.0, abs=1.0)


def test_separate_color_keeps_distant_color() -> None:
    result = separate_color("#2A8BE8", ["#E8572A"])
    assert result == ColorSeparation(
        color_hex="#2A8BE8",
        adjusted=False,
        shift_degrees=0.0,
        note=None,
    )


def test_separate_color_shifts_when_delta_e_below_25() -> None:
    existing = ["#E8572A"]
    chosen = "#EA5A2E"
    assert cie76_delta_e(chosen, existing[0]) < 25.0

    result = separate_color(chosen, existing)
    assert result.adjusted is True
    assert result.shift_degrees == pytest.approx(40.0)
    assert result.note is None
    assert result.color_hex == shift_hue(chosen, 40.0)
    assert cie76_delta_e(result.color_hex, existing[0]) >= 25.0


def test_separate_color_avoids_multiple_existing_colors() -> None:
    first = "#E8572A"
    second = shift_hue(first, 40.0)
    result = separate_color("#EA5A2E", [first, second])
    assert result.adjusted is True
    assert result.shift_degrees == pytest.approx(80.0)
    assert cie76_delta_e(result.color_hex, first) >= 25.0
    assert cie76_delta_e(result.color_hex, second) >= 25.0


def test_separate_color_handles_achromatic_collision() -> None:
    result = separate_color("#808080", ["#828282"])
    assert result.adjusted is True
    assert cie76_delta_e(result.color_hex, "#828282") >= 25.0


@pytest.mark.parametrize(
    ("chosen", "existing"),
    [
        ("#020202", ["#050505"]),
        ("#100000", ["#000000"]),
        ("#FDFDFD", ["#FFFFFF"]),
        ("#FFF8F8", ["#FFFFFF"]),
    ],
)
def test_separate_color_handles_near_black_and_near_white(chosen: str, existing: list[str]) -> None:
    result = separate_color(chosen, existing)
    assert result.adjusted is True
    assert cie76_delta_e(result.color_hex, existing[0]) >= 25.0


def test_separate_color_still_close_picks_best_candidate_and_notes() -> None:
    # Build a dense palette across hues and lightnesses so no candidate reaches delta E 25.
    palette: list[str] = ["#000000", "#808080", "#FFFFFF"]
    for lightness in (0.2, 0.35, 0.5, 0.65, 0.8):
        for hue_deg in range(0, 360, 20):
            for sat in (0.4, 0.8):
                r, g, b = colorsys.hls_to_rgb(hue_deg / 360.0, lightness, sat)
                palette.append(format_hex_color(round(r * 255), round(g * 255), round(b * 255)))

    chosen = "#E8572A"
    palette.append(chosen)

    result = separate_color(chosen, palette)
    assert result.adjusted is False
    assert result.note is not None
    assert "could not separate" in result.note.lower()
    # Must not blindly return the original colliding color when a better candidate exists.
    best_min_de = min(cie76_delta_e(result.color_hex, c) for c in palette)
    assert best_min_de > 0.0
    assert best_min_de < 25.0


def test_invalid_hex_raises_bad_args() -> None:
    with pytest.raises(HubError) as excinfo:
        cie76_delta_e("not-a-color", "#FFFFFF")
    assert excinfo.value.code == HubErrorCode.BAD_ARGS
