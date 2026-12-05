"""WebVTT writer. Pure functions.

Format: a `WEBVTT` header, then cues of `HH:MM:SS.mmm --> HH:MM:SS.mmm`
followed by the text. The speaker is a `<v Name>` voice tag around the
subtitle text; the tag is not counted in the 42 characters. `&`, `<` and
`>` are escaped in text and speaker.
"""

from __future__ import annotations

from aigod.studio.subtitles.split import CueSubtitles


def format_vtt_time(seconds: float) -> str:
    """`HH:MM:SS.mmm` for a rec time in seconds (hours may exceed 24)."""
    total_ms = int(round(seconds * 1000))
    hours, total_ms = divmod(total_ms, 3_600_000)
    minutes, total_ms = divmod(total_ms, 60_000)
    secs, ms = divmod(total_ms, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{ms:03d}"


def escape_vtt(text: str) -> str:
    """Escape `&`, `<` and `>` for VTT text."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def render_vtt(entries: list[CueSubtitles]) -> str:
    """The exact text of a `.vtt` file for `entries` (just the header when empty)."""
    parts = ["WEBVTT\n"]
    for entry in entries:
        for subtitle in entry.subtitles:
            text = "\n".join(escape_vtt(line) for line in subtitle.lines)
            if entry.speaker is not None:
                text = f"<v {escape_vtt(entry.speaker)}>{text}</v>"
            parts.append(
                f"\n{format_vtt_time(subtitle.start)} --> {format_vtt_time(subtitle.end)}\n{text}\n"
            )
    return "".join(parts)
