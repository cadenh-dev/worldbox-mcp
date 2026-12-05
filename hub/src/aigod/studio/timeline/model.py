"""Frame-based data shared by the timeline exporters."""

from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Literal


@dataclass(frozen=True)
class Clip:
    media: Path
    start_frame: int
    source_in_frame: int
    duration_frames: int
    name: str


@dataclass(frozen=True)
class Track:
    name: str
    kind: Literal["video", "audio"]
    clips: list[Clip]


@dataclass(frozen=True)
class Marker:
    frame: int
    duration_frames: int
    name: str
    note: str
    color: Literal["blue", "red", "green"]


@dataclass(frozen=True)
class TimelineModel:
    name: str
    fps: Fraction
    width: int
    height: int
    duration_frames: int
    tracks: list[Track]
    markers: list[Marker]


def to_frame(seconds: float | Fraction, fps: Fraction) -> int:
    return round(Fraction(str(seconds)) * fps)
