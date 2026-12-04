"""Tests for CIE76 delta-E color distance and hue separation."""

from __future__ import annotations

import colorsys

import pytest

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.studio.characters.colors import (
    cie76_delta_e,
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
    color, adjusted = separate_color("#2A8BE8", ["#E8572A"])
    assert color == "#2A8BE8"
    assert adjusted is False


def test_separate_color_shifts_when_delta_e_below_25() -> None:
    existing = ["#E8572A"]
    chosen = "#EA5A2E"
    assert cie76_delta_e(chosen, existing[0]) < 25.0

    final, adjusted = separate_color(chosen, existing)
    assert adjusted is True
    assert final == shift_hue(chosen, 40.0)
    assert cie76_delta_e(final, existing[0]) >= 25.0


def test_separate_color_avoids_multiple_existing_colors() -> None:
    first = "#E8572A"
    second = shift_hue(first, 40.0)
    final, adjusted = separate_color("#EA5A2E", [first, second])
    assert adjusted is True
    assert cie76_delta_e(final, first) >= 25.0
    assert cie76_delta_e(final, second) >= 25.0


def test_separate_color_handles_achromatic_collision() -> None:
    final, adjusted = separate_color("#808080", ["#828282"])
    assert adjusted is True
    assert cie76_delta_e(final, "#828282") >= 25.0


def test_invalid_hex_raises_bad_args() -> None:
    with pytest.raises(HubError) as excinfo:
        cie76_delta_e("not-a-color", "#FFFFFF")
    assert excinfo.value.code == HubErrorCode.BAD_ARGS
