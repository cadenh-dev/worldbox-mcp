"""Plan brush strokes on the tile grid without accessing the game."""

from collections.abc import Iterator, Sequence
from fractions import Fraction
from itertools import pairwise
from math import floor, hypot, isfinite, isqrt
from typing import Literal, NamedTuple

from aigod.contracts.errors import HubError, HubErrorCode

MAX_PULSES = 200
MAX_STAMPS = 64


class TilePoint(NamedTuple):
    x: int
    y: int


class PathSegment(NamedTuple):
    x: int
    y: int
    x2: int
    y2: int
    pulses: int


def path_segments(points: Sequence[TilePoint], max_pulses: int = MAX_PULSES) -> list[PathSegment]:
    """One segment per consecutive pair: pulses = clamp(2 x length, 1, max_pulses).

    The length is Euclidean, in tiles. The product rounds half up, so the result
    does not depend on banker's rounding. `max_pulses` never exceeds the bridge's
    own limit (`MAX_PULSES`).
    """
    if max_pulses < 1:
        raise HubError(HubErrorCode.BAD_ARGS, "max_pulses must be at least 1")
    segments = []
    for start, end in pairwise(points):
        length = hypot(end.x - start.x, end.y - start.y)
        pulses = max(1, min(floor(2 * length + 0.5), max_pulses, MAX_PULSES))
        segments.append(PathSegment(start.x, start.y, end.x, end.y, pulses))
    return segments


def _grid_offsets(limit: int, spacing: Fraction, *, centered: bool) -> Iterator[int]:
    steps = limit // spacing
    if spacing < 1:
        # The rounded offsets form a contiguous range. Skip repeated visits to each tile.
        last = round(steps * spacing)
        yield from range(-last if centered else 0, last + 1)
    else:
        for step in range(-steps if centered else 0, steps + 1):
            yield round(step * spacing)


def area_stamps(
    shape: Literal["rect", "circle"],
    x: int,
    y: int,
    *,
    w: int | None = None,
    h: int | None = None,
    r: int | None = None,
    radius: int = 3,
    density: float = 1.0,
) -> list[TilePoint]:
    """Sample from a rectangle's corner or a circle's center, in row order."""
    if radius < 1 or not isfinite(density) or density <= 0:
        raise HubError(HubErrorCode.BAD_ARGS, "radius and density must be positive")
    spacing = Fraction(3 * radius, 2) / Fraction(density)
    if shape == "rect" and w is not None and h is not None and w > 0 and h > 0 and r is None:
        offsets = (
            TilePoint(dx, dy)
            for dy in _grid_offsets(h - 1, spacing, centered=False)
            for dx in _grid_offsets(w - 1, spacing, centered=False)
        )
    elif shape == "circle" and r is not None and r > 0 and w is None and h is None:
        offsets = (
            TilePoint(dx, dy)
            for dy in _grid_offsets(r, spacing, centered=True)
            for dx in _grid_offsets(isqrt(r * r - dy * dy), spacing, centered=True)
        )
    else:
        raise HubError(HubErrorCode.BAD_ARGS, "rect requires w and h, and circle requires r")

    stamps = []
    for offset in offsets:
        if len(stamps) == MAX_STAMPS:
            raise HubError(HubErrorCode.BAD_ARGS, f"area requires more than {MAX_STAMPS} stamps")
        stamps.append(TilePoint(x + offset.x, y + offset.y))
    return stamps
