"""Subtitle export: speech cues as SRT and WebVTT. CONTRACTS.md sections 5.3 and 10."""

from __future__ import annotations

from aigod.studio.subtitles.export import (
    CUES_CLOSED_JSONL,
    CUES_JSONL,
    ExportResult,
    Format,
    build_entries,
    cue_end_rec,
    export_episode,
    last_rec_time,
    read_cues,
    speaker_name,
    speech_cues,
)
from aigod.studio.subtitles.split import (
    GAP_S,
    LINE_CHARS,
    MAX_LINES,
    MIN_S,
    CueSubtitles,
    Subtitle,
    split_cue,
    wrap_lines,
)
from aigod.studio.subtitles.srt import format_srt_time, render_srt
from aigod.studio.subtitles.vtt import escape_vtt, format_vtt_time, render_vtt

__all__ = [
    "CUES_CLOSED_JSONL",
    "CUES_JSONL",
    "GAP_S",
    "LINE_CHARS",
    "MAX_LINES",
    "MIN_S",
    "CueSubtitles",
    "ExportResult",
    "Format",
    "Subtitle",
    "build_entries",
    "cue_end_rec",
    "escape_vtt",
    "export_episode",
    "format_srt_time",
    "format_vtt_time",
    "last_rec_time",
    "read_cues",
    "render_srt",
    "render_vtt",
    "speaker_name",
    "split_cue",
    "speech_cues",
    "wrap_lines",
]
