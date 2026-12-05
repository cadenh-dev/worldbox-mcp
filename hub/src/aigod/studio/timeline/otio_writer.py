"""Write optional OpenTimelineIO JSON."""

from pathlib import Path

from aigod.studio.cues._files import atomic_write_text
from aigod.studio.timeline.model import TimelineModel


def write_otio(model: TimelineModel, path: Path) -> bool:
    """Return False when the video extra is unavailable."""
    try:
        import opentimelineio as otio
    except ModuleNotFoundError as exc:
        if exc.name != "opentimelineio":
            raise
        return False

    schema = otio.schema
    fps = float(model.fps)

    def frames(count: int):
        return otio.opentime.RationalTime(count, fps)

    def span(start: int, duration: int):
        return otio.opentime.TimeRange(frames(start), frames(duration))

    def gap(duration: int):
        return schema.Gap(source_range=span(0, duration))

    timeline = schema.Timeline(name=model.name)
    durations: dict[Path, int] = {}
    for track in model.tracks:
        for clip in track.clips:
            end = clip.source_in_frame + clip.duration_frames
            durations[clip.media] = max(durations.get(clip.media, 0), end)
    for track in model.tracks:
        kind = schema.TrackKind.Video if track.kind == "video" else schema.TrackKind.Audio
        # OTIO tracks play in sequence. A stack preserves concurrent cues on the same track.
        layers = [schema.Track(kind=kind)]
        ends = [0]
        for clip in sorted(track.clips, key=lambda item: item.start_frame):
            layer = next((i for i, end in enumerate(ends) if end <= clip.start_frame), len(ends))
            if layer == len(ends):
                layers.append(schema.Track(kind=kind))
                ends.append(0)
            if clip.start_frame > ends[layer]:
                layers[layer].append(gap(clip.start_frame - ends[layer]))
            reference = schema.ExternalReference(
                target_url=clip.media.absolute().as_uri(),
                available_range=span(0, durations[clip.media]),
            )
            layers[layer].append(
                schema.Clip(
                    name=clip.name,
                    media_reference=reference,
                    source_range=span(clip.source_in_frame, clip.duration_frames),
                )
            )
            ends[layer] = clip.start_frame + clip.duration_frames
        if len(layers) == 1:
            result = layers[0]
            result.name = track.name
        else:
            result = schema.Track(name=track.name, kind=kind)
            result.append(schema.Stack(children=layers))
        tail = model.duration_frames - max(ends)
        if tail > 0:
            result.append(gap(tail))
        timeline.tracks.append(result)

    for marker in model.markers:
        timeline.tracks.markers.append(
            schema.Marker(
                name=marker.name,
                color=marker.color.upper(),
                marked_range=span(marker.frame, marker.duration_frames),
                metadata={"note": marker.note},
            )
        )
    payload = otio.adapters.write_to_string(timeline, adapter_name="otio_json")
    atomic_write_text(path, payload.rstrip("\n") + "\n")
    return True
