"""Select source ranges and close the gaps between them."""

from collections.abc import Iterable
from dataclasses import replace

from aigod.studio.timeline.model import Clip, TimelineModel, to_frame


def merge_ranges(
    ranges: Iterable[tuple[float, float]], duration_s: float
) -> list[tuple[float, float]]:
    merged: list[tuple[float, float]] = []
    for start, end in sorted(ranges):
        start, end = max(0.0, start), min(duration_s, end)
        if end <= start:
            continue
        if merged and start < merged[-1][1] + 1.0:
            first, last = merged[-1]
            merged[-1] = (first, max(last, end))
        else:
            merged.append((start, end))
    return merged


def remap[T: (int, float)](time: T, ranges: Iterable[tuple[T, T]]) -> T | None:
    """Map a time in a half-open source range to the cut, in the same units."""
    offset = 0
    for start, end in ranges:
        if start <= time < end:
            return offset + time - start
        offset += end - start
    return None


def _trim_clip(clip: Clip, ranges: list[tuple[int, int]]) -> list[Clip]:
    result = []
    offset = 0
    for start, end in ranges:
        first = max(start, clip.start_frame)
        last = min(end, clip.start_frame + clip.duration_frames)
        if last > first:
            result.append(
                replace(
                    clip,
                    start_frame=offset + first - start,
                    source_in_frame=clip.source_in_frame + first - clip.start_frame,
                    duration_frames=last - first,
                )
            )
        offset += end - start
    return result


def cut_timeline(model: TimelineModel, ranges: Iterable[tuple[float, float]]) -> TimelineModel:
    duration = float(model.duration_frames / model.fps)
    frames = []
    for start, end in merge_ranges(ranges, duration):
        first = to_frame(start, model.fps)
        last = min(model.duration_frames, to_frame(end, model.fps))
        if last > first:
            frames.append((first, last))

    tracks = [
        replace(
            track,
            clips=sorted(
                (part for clip in track.clips for part in _trim_clip(clip, frames)),
                key=lambda part: part.start_frame,
            ),
        )
        for track in model.tracks
    ]
    markers = []
    for marker in model.markers:
        frame = remap(marker.frame, frames)
        if frame is not None:
            end = next(end for start, end in frames if start <= marker.frame < end)
            markers.append(
                replace(
                    marker,
                    frame=frame,
                    duration_frames=min(marker.duration_frames, end - marker.frame),
                )
            )
    return replace(
        model,
        name=f"{model.name}_rough",
        duration_frames=sum(end - start for start, end in frames),
        tracks=tracks,
        markers=markers,
    )
