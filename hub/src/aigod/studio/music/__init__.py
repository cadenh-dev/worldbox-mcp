"""Mood music and stinger cues. CONTRACTS.md sections 3 and 5.3."""

from __future__ import annotations

from aigod.studio.music.library import (
    AUDIO_EXTENSIONS,
    RESCAN_INTERVAL_S,
    STINGERS_DIR,
    MusicLibrary,
    cue_audio_path,
)
from aigod.studio.music.moods import (
    BASS_DROP,
    CHOIR,
    WAR_HORN,
    Change,
    Mood,
    MoodMachine,
    Stinger,
)
from aigod.studio.music.report import (
    format_library,
    format_mood_timeline,
    read_music_cues,
)

__all__ = [
    "AUDIO_EXTENSIONS",
    "BASS_DROP",
    "CHOIR",
    "RESCAN_INTERVAL_S",
    "STINGERS_DIR",
    "WAR_HORN",
    "Change",
    "Mood",
    "MoodMachine",
    "MusicLibrary",
    "Stinger",
    "cue_audio_path",
    "format_library",
    "format_mood_timeline",
    "read_music_cues",
]
