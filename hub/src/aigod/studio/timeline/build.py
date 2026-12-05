"""Build the neutral timeline from an episode and its recorded media."""

from __future__ import annotations

import math
import wave
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Literal

from pydantic import TypeAdapter, ValidationError

from aigod.contracts.errors import HubError, HubErrorCode
from aigod.contracts.studio import Cue, CueKind, Highlight
from aigod.core.episode import Episode
from aigod.studio.subtitles.export import cue_end_rec, last_rec_time, read_cues
from aigod.studio.timeline.model import Clip, Marker, TimelineModel, Track, to_frame
from aigod.studio.timeline.probe import MediaInfo, probe_media
from aigod.studio.timeline.roughcut import cut_timeline


@dataclass(frozen=True)
class BuildReport:
    fps_source: Literal["probe", "--fps", "fallback"]
    warning: str | None
    skipped: dict[str, int]


def _highlights(path: Path) -> list[Highlight]:
    try:
        return TypeAdapter(list[Highlight]).validate_json(path.read_bytes())
    except FileNotFoundError:
        return []
    except (OSError, ValidationError) as exc:
        raise HubError(HubErrorCode.INTERNAL, f"could not load {path}: {exc}") from exc


def _wav_duration(path: Path, fallback: float) -> float | Fraction:
    try:
        with wave.open(str(path)) as audio:
            return Fraction(audio.getnframes(), audio.getframerate())
    except (wave.Error, EOFError, OSError):
        return fallback


def _audio_tracks(
    folder: Path, timings: list[tuple[Cue, float]], fps: Fraction, skipped: dict[str, int]
) -> list[Track]:
    voices = Track("A2", "audio", [])
    effects = Track("A3", "audio", [])
    for cue, end in timings:
        start = to_frame(cue.start_rec, fps)
        duration = to_frame(end, fps) - start
        if cue.kind == CueKind.speech:
            media = folder / (cue.audio_path or f"audio/{cue.cue_id}.wav")
            if not media.is_file():
                skipped["no WAV"] += 1
                continue
            duration = to_frame(_wav_duration(media, end - cue.start_rec), fps)
            track = voices
        elif cue.kind in (CueKind.music, CueKind.sfx):
            if not cue.audio_path:
                skipped["no audio_path"] += 1
                continue
            media = folder / cue.audio_path
            if not media.is_file():
                skipped["missing file"] += 1
                continue
            track = effects
        else:
            continue
        track.clips.append(
            Clip(media.resolve(), start, 0, max(1, duration), cue.text or cue.cue_id)
        )
    return [voices, effects]


def _markers(cues: list[Cue], highlights: list[Highlight], fps: Fraction) -> list[Marker]:
    markers = [
        Marker(to_frame(cue.start_rec, fps), 0, cue.text or "", "", "blue")
        for cue in cues
        if cue.kind == CueKind.chapter
    ]
    for highlight in highlights:
        if highlight.start_rec is not None:
            start = to_frame(highlight.start_rec, fps)
            end = to_frame(highlight.end_rec, fps) if highlight.end_rec is not None else start
            note = f"score={highlight.score}, gods={', '.join(highlight.gods)}"
            markers.append(Marker(start, end - start, highlight.title, note, "red"))
    return sorted(markers, key=lambda marker: marker.frame)


def build_timeline(
    episode: Episode,
    store: object | None = None,
    *,
    fps: Fraction | int | float | str | None = None,
    rough_cut: bool = False,
    pad_s: float = 3.0,
) -> tuple[TimelineModel, BuildReport]:
    """Build from recording-relative cue times; character sheets are optional."""
    try:
        override = Fraction(str(fps)) if fps is not None else None
        if (override is not None and override <= 0) or not math.isfinite(pad_s) or pad_s < 0:
            raise ValueError
    except (ValueError, ZeroDivisionError) as exc:
        raise HubError(
            HubErrorCode.BAD_ARGS, "--fps must be positive and --pad nonnegative"
        ) from exc

    cues = sorted(read_cues(episode.path), key=lambda cue: (cue.start_rec, cue.cue_id))
    last_rec = last_rec_time(cues)
    timings = [(cue, cue_end_rec(cue, last_rec)) for cue in cues]
    highlights = _highlights(episode.path / "exports" / "highlights.json")
    file = episode.record.recording.file
    recording = (episode.path / file).resolve() if file else None
    warning = None
    fps_source: Literal["probe", "--fps", "fallback"] = "probe"
    try:
        if recording is None:
            raise HubError(HubErrorCode.NOT_FOUND, "episode has no recording.file")
        info = probe_media(recording)
    except HubError as exc:
        if exc.code != HubErrorCode.NOT_FOUND:
            raise
        last_cue = max((end for _, end in timings), default=0.0)
        last_highlight = max((entry.end_rec or 0.0 for entry in highlights), default=0.0)
        info = MediaInfo(Fraction(60), 1920, 1080, max(last_cue, last_highlight) + 1.0)
        rate = override if override is not None else info.fps
        warning = f"{exc.message}. Using {rate} fps, 1920x1080 and episode-derived duration."
        fps_source = "fallback"
    if override is not None:
        fps_source = "--fps"
    rate = override if override is not None else info.fps
    duration = to_frame(info.duration_s, rate)
    clips = []
    if recording is not None and recording.is_file() and duration > 0:
        clips.append(Clip(recording, 0, 0, duration, recording.stem))
    skipped = {"no WAV": 0, "no audio_path": 0, "missing file": 0}
    tracks = [Track("V1", "video", clips), Track("A1", "audio", list(clips))]
    tracks.extend(_audio_tracks(episode.path, timings, rate, skipped))
    model = TimelineModel(
        episode.record.episode_id,
        rate,
        info.width,
        info.height,
        duration,
        tracks,
        _markers(cues, highlights, rate),
    )
    if rough_cut:
        ranges = [
            (entry.start_rec - pad_s, (entry.end_rec or entry.start_rec) + pad_s)
            for entry in highlights
            if entry.start_rec is not None
        ]
        ranges.extend(
            (cue.start_rec - 0.5, end + 0.5) for cue, end in timings if cue.kind == CueKind.speech
        )
        model = cut_timeline(model, ranges)
    return model, BuildReport(fps_source, warning, skipped)
