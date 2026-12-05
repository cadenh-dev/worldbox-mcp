"""Write a CMX3600 edit list for the recording and its audio."""

from pathlib import Path

from aigod.studio.cues._files import atomic_write_text
from aigod.studio.timeline.model import TimelineModel


def timecode(frame: int, timebase: int) -> str:
    seconds, frames = divmod(frame, timebase)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}:{frames:02d}"


def render_edl(model: TimelineModel) -> str:
    timebase = max(1, round(model.fps))
    lines = [f"TITLE: {model.name}", "FCM: NON-DROP FRAME", ""]
    video = next((track.clips for track in model.tracks if track.name == "V1"), [])
    audio = next((track.clips for track in model.tracks if track.name == "A1"), [])
    audio_edits = {
        (clip.media, clip.start_frame, clip.source_in_frame, clip.duration_frames) for clip in audio
    }
    for index, clip in enumerate(video, 1):
        source = clip.source_in_frame
        record = clip.start_frame
        duration = clip.duration_frames
        channels = "AA/V" if (clip.media, record, source, duration) in audio_edits else "V"
        times = " ".join(
            timecode(frame, timebase)
            for frame in (source, source + duration, record, record + duration)
        )
        lines.append(f"{index:03d}  AX       {channels:<4} C        {times}")
        lines.append(f"* FROM CLIP NAME: {clip.media.name}")
        lines.append("")
    for marker in model.markers:
        name = " ".join(marker.name.splitlines())
        lines.append(f"* LOC: {timecode(marker.frame, timebase)} {marker.color.upper()} {name}")
    return "\n".join(lines).rstrip("\n") + "\n"


def write_edl(model: TimelineModel, path: Path) -> None:
    atomic_write_text(path, render_edl(model))
