"""SRT writer. Pure functions.

Format: numbered blocks, `HH:MM:SS,mmm --> HH:MM:SS,mmm`, blocks separated
by one blank line. The speaker is a `Name: ` prefix at the start of the
first line of each cue's first subtitle (the prefix was already counted in
the 42 characters when the text was wrapped). A prefix that would leave
fewer than 10 characters for the text goes on its own line instead.
"""

from __future__ import annotations

from aigod.studio.subtitles.split import CueSubtitles, prefix_on_own_line


def format_srt_time(seconds: float) -> str:
    """`HH:MM:SS,mmm` for a rec time in seconds (hours may exceed 24)."""
    total_ms = int(round(seconds * 1000))
    hours, total_ms = divmod(total_ms, 3_600_000)
    minutes, total_ms = divmod(total_ms, 60_000)
    secs, ms = divmod(total_ms, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def render_srt(entries: list[CueSubtitles]) -> str:
    """The exact text of a `.srt` file for `entries`; empty when there are none."""
    blocks: list[str] = []
    for entry in entries:
        for position, subtitle in enumerate(entry.subtitles):
            lines = list(subtitle.lines)
            if entry.speaker is not None and position == 0:
                if prefix_on_own_line(f"{entry.speaker}: "):
                    lines.insert(0, f"{entry.speaker}:")
                else:
                    lines[0] = f"{entry.speaker}: {lines[0]}"
            blocks.append(
                f"{len(blocks) + 1}\n"
                f"{format_srt_time(subtitle.start)} --> {format_srt_time(subtitle.end)}\n"
                + "\n".join(lines)
            )
    if not blocks:
        return ""
    return "\n\n".join(blocks) + "\n"
