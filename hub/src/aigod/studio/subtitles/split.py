"""Subtitle wrapping and timing. Pure functions; no I/O.

The rules come from the p03-subtitles spec: words wrap to lines of at most
`LINE_CHARS` characters, at most `MAX_LINES` lines per subtitle, every
subtitle lasts at least `MIN_S` seconds, and consecutive subtitles keep a
`GAP_S` gap (the next one shifts later, never drops).
"""

from __future__ import annotations

from dataclasses import dataclass

LINE_CHARS = 42
MAX_LINES = 2
MIN_S = 1.0
GAP_S = 0.05
# A speaker prefix that leaves the first line fewer characters than this goes
# on a line of its own instead of counting toward the 42.
MIN_FIRST_LINE_CHARS = 10


@dataclass(frozen=True)
class Subtitle:
    """One subtitle block: a time range and at most `MAX_LINES` lines."""

    start: float
    end: float
    lines: tuple[str, ...]

    @property
    def chars(self) -> int:
        """Displayed characters of the block, line breaks excluded."""
        return sum(len(line) for line in self.lines)


@dataclass(frozen=True)
class CueSubtitles:
    """The subtitles of one speech cue, with the cue's speaker name."""

    cue_id: str
    speaker: str | None
    subtitles: tuple[Subtitle, ...]


def prefix_on_own_line(prefix: str) -> bool:
    """True when `prefix` leaves under `MIN_FIRST_LINE_CHARS` for the first line."""
    return LINE_CHARS - len(prefix) < MIN_FIRST_LINE_CHARS


def enforce_gaps(subtitles: list[Subtitle]) -> list[Subtitle]:
    """One global timing pass over subtitles already in display order.

    Each start becomes `max(start, previous end + GAP_S)` and each end is
    `start + max(MIN_S, original duration)`. Subtitles shift later, never drop.
    """
    result: list[Subtitle] = []
    previous_end: float | None = None
    for subtitle in subtitles:
        start = subtitle.start
        if previous_end is not None:
            start = max(start, previous_end + GAP_S)
        duration = max(MIN_S, subtitle.end - subtitle.start)
        shifted = Subtitle(start=start, end=start + duration, lines=subtitle.lines)
        result.append(shifted)
        previous_end = shifted.end
    return result


def wrap_lines(text: str, first_line_prefix: str = "") -> list[str]:
    """Greedy word wrap into lines of at most `LINE_CHARS` characters.

    `first_line_prefix` is not part of the returned lines, but it shrinks the
    first line's budget, so a speaker prefix counts toward the 42 characters.
    A single word longer than a full line is hard-split into line-sized
    pieces.
    """
    lines: list[str] = []
    current = ""
    capacity = max(1, LINE_CHARS - len(first_line_prefix))
    for word in text.split():
        while len(word) > capacity:
            piece, word = word[:capacity], word[capacity:]
            if current:
                lines.append(current)
                current = ""
            lines.append(piece)
            capacity = LINE_CHARS
        if not current:
            current = word
        elif len(current) + 1 + len(word) <= capacity:
            current = f"{current} {word}"
        else:
            lines.append(current)
            current = word
            capacity = LINE_CHARS
    if current:
        lines.append(current)
    return lines


def split_cue(
    text: str,
    start: float,
    end: float,
    first_line_prefix: str = "",
) -> list[Subtitle]:
    """Split one cue's `text` into subtitles over its `[start, end]` window.

    The cue's time is shared between the subtitles in proportion to their
    characters (`first_line_prefix` counts toward the first block). Each
    subtitle lasts at least `MIN_S`; when that overlaps the next one, the
    next start shifts to `previous end + GAP_S`. Subtitles are never
    dropped, so the last one may end after the cue's `end`.
    """
    lines = wrap_lines(text, first_line_prefix)
    blocks = [lines[index : index + MAX_LINES] for index in range(0, len(lines), MAX_LINES)]
    if not blocks:
        return []
    counts = [
        sum(len(line) for line in block) + (len(first_line_prefix) if index == 0 else 0)
        for index, block in enumerate(blocks)
    ]
    total = sum(counts)
    span = max(end - start, 0.0)
    subtitles: list[Subtitle] = []
    planned_start = start
    previous_end: float | None = None
    for block, count in zip(blocks, counts, strict=True):
        share = span * count / total if total > 0 else span / len(blocks)
        sub_start = planned_start
        if previous_end is not None:
            sub_start = max(sub_start, previous_end + GAP_S)
        duration = max(share, MIN_S)
        subtitle = Subtitle(start=sub_start, end=sub_start + duration, lines=tuple(block))
        subtitles.append(subtitle)
        previous_end = subtitle.end
        planned_start += share
    return subtitles
