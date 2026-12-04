"""Pure brush macros: path segments and area stamps (h05)."""

from __future__ import annotations

import pytest

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.tools._macros import (
    MAX_PULSES,
    MAX_STAMPS,
    PathSegment,
    TilePoint,
    area_stamps,
    path_segments,
)


def points(*pairs: tuple[int, int]) -> list[TilePoint]:
    return [TilePoint(x, y) for x, y in pairs]


def test_path_segments_use_two_pulses_per_tile() -> None:
    segments = path_segments(points((10, 10), (15, 10), (15, 13)))
    assert segments == [PathSegment(10, 10, 15, 10, 10), PathSegment(15, 10, 15, 13, 6)]


def test_path_segments_round_the_euclidean_length_half_up() -> None:
    # 2 * hypot(1, 1) = 2.83 -> 3; 2 * hypot(3, 4) = 10; 2 * 1.25 would be 2.5 -> 3.
    segments = path_segments(points((0, 0), (1, 1), (4, 5)))
    assert [segment.pulses for segment in segments] == [3, 10]


def test_path_segments_zero_length_segment_has_one_pulse() -> None:
    assert path_segments(points((7, 7), (7, 7)))[0].pulses == 1


def test_path_segments_clamp_to_max_pulses() -> None:
    assert path_segments(points((0, 0), (500, 0)))[0].pulses == MAX_PULSES
    assert path_segments(points((0, 0), (40, 0)), max_pulses=30)[0].pulses == 30


def test_path_segments_never_exceed_the_bridge_limit() -> None:
    assert path_segments(points((0, 0), (500, 0)), max_pulses=1000)[0].pulses == MAX_PULSES


def test_path_segments_reject_a_max_pulses_below_one() -> None:
    with pytest.raises(HubError) as error:
        path_segments(points((0, 0), (5, 0)), max_pulses=0)
    assert error.value.code == HubErrorCode.BAD_ARGS


def test_path_segments_need_two_points_for_a_segment() -> None:
    assert path_segments(points((1, 1))) == []
    assert len(path_segments(points((0, 0), (1, 0), (2, 0), (3, 0)))) == 3


def test_rect_stamps_form_a_grid_from_the_corner() -> None:
    # radius 3, density 1: spacing 4.5; offsets 0, 4, 9 on a 10 x 10 rect.
    stamps = area_stamps("rect", 20, 30, w=10, h=10, radius=3, density=1.0)
    assert len(stamps) == 9
    assert {stamp.x for stamp in stamps} == {20, 24, 29}
    assert {stamp.y for stamp in stamps} == {30, 34, 39}
    assert stamps[:3] == [TilePoint(20, 30), TilePoint(24, 30), TilePoint(29, 30)]


def test_rect_stamps_stay_inside_the_rect() -> None:
    for w, h in [(1, 1), (3, 17), (10, 2), (20, 20)]:
        stamps = area_stamps("rect", 5, 6, w=w, h=h, radius=2, density=1.0)
        assert stamps
        assert all(5 <= s.x < 5 + w and 6 <= s.y < 6 + h for s in stamps)


def test_circle_stamps_are_clipped_to_the_circle() -> None:
    stamps = area_stamps("circle", 50, 50, r=9, radius=3, density=1.0)
    assert len(stamps) == 13
    assert TilePoint(50, 50) in stamps
    assert all((s.x - 50) ** 2 + (s.y - 50) ** 2 <= 81 for s in stamps)


def test_denser_density_shrinks_the_spacing() -> None:
    sparse = area_stamps("rect", 0, 0, w=12, h=12, radius=2, density=1.0)
    dense = area_stamps("rect", 0, 0, w=12, h=12, radius=2, density=2.0)
    assert len(dense) > len(sparse)
    # radius 2, density 2: spacing 1.5 -> offsets 0, 2, 3 on a 4 x 4 rect.
    small = area_stamps("rect", 0, 0, w=4, h=4, radius=2, density=2.0)
    assert {stamp.x for stamp in small} == {0, 2, 3}


def test_spacing_below_one_tile_visits_each_tile_once() -> None:
    stamps = area_stamps("rect", 0, 0, w=4, h=4, radius=1, density=4.0)
    assert len(stamps) == 16
    assert len(set(stamps)) == 16


def test_a_single_tile_area_has_one_stamp() -> None:
    assert area_stamps("rect", 8, 9, w=1, h=1) == [TilePoint(8, 9)]
    assert area_stamps("circle", 8, 9, r=1, radius=5) == [TilePoint(8, 9)]


def test_exactly_64_stamps_are_allowed() -> None:
    # radius 2, density 3: spacing 1 -> every tile of an 8 x 8 rect.
    stamps = area_stamps("rect", 0, 0, w=8, h=8, radius=2, density=3.0)
    assert len(stamps) == MAX_STAMPS == 64


def test_more_than_64_stamps_are_rejected() -> None:
    with pytest.raises(HubError) as error:
        area_stamps("rect", 0, 0, w=9, h=8, radius=2, density=3.0)
    assert error.value.code == HubErrorCode.BAD_ARGS
    assert "64" in error.value.message


def test_a_huge_area_is_rejected_without_building_every_stamp() -> None:
    with pytest.raises(HubError) as error:
        area_stamps("rect", 0, 0, w=100_000, h=100_000, radius=1, density=10.0)
    assert error.value.code == HubErrorCode.BAD_ARGS


@pytest.mark.parametrize(
    "kwargs",
    [
        {"shape": "rect", "r": 4},
        {"shape": "rect", "w": 4},
        {"shape": "rect", "w": 0, "h": 4},
        {"shape": "rect", "w": 4, "h": 4, "r": 2},
        {"shape": "circle", "w": 4, "h": 4},
        {"shape": "circle"},
        {"shape": "circle", "r": 0},
        {"shape": "circle", "r": 3, "w": 2},
        {"shape": "rect", "w": 4, "h": 4, "radius": 0},
        {"shape": "rect", "w": 4, "h": 4, "density": 0.0},
        {"shape": "rect", "w": 4, "h": 4, "density": -1.0},
        {"shape": "rect", "w": 4, "h": 4, "density": float("nan")},
        {"shape": "rect", "w": 4, "h": 4, "density": float("inf")},
    ],
)
def test_bad_shape_arguments_are_bad_args(kwargs: dict) -> None:
    with pytest.raises(HubError) as error:
        area_stamps(x=0, y=0, **kwargs)
    assert error.value.code == HubErrorCode.BAD_ARGS
