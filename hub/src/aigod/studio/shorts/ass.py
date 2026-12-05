"""ASS subtitle generation for 1080x1920 vertical highlight shorts. Pure functions."""

from __future__ import annotations

from dataclasses import dataclass

from aigod.contracts.studio import Cue
from aigod.studio.characters.store import CharacterStore
from aigod.studio.subtitles.export import build_entries
from aigod.studio.subtitles.split import CueSubtitles

PLAY_RES_X = 1080
PLAY_RES_Y = 1920

VERTICAL_LINE_CHARS = 24
VERTICAL_MAX_LINES = 2
MIN_FIRST_LINE_CHARS_VERTICAL = 8

TITLE_MAX_CHARS = 60
TITLE_DURATION_S = 2.0
CAPTION_MARGIN_V = 300

_ASS_HEADER = (
    "[Script Info]\n"
    "ScriptType: v4.00+\n"
    f"PlayResX: {PLAY_RES_X}\n"
    f"PlayResY: {PLAY_RES_Y}\n"
    "WrapStyle: 0\n"
    "ScaledBorderAndShadow: yes\n"
    "\n"
    "[V4+ Styles]\n"
    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
    "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
    "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
    "Style: Title,Arial,72,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,"
    "-1,0,0,0,100,100,0,0,1,4,2,8,60,60,120,1\n"
    f"Style: Caption,Arial,56,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,"
    f"0,0,0,0,100,100,0,0,1,4,2,2,60,60,{CAPTION_MARGIN_V},1\n"
    "\n"
    "[Events]\n"
    "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
)


@dataclass(frozen=True)
class AssEvent:
    """One rendered ASS Dialogue line."""

    start: float
    end: float
    style: str
    lines: tuple[str, ...]


def format_ass_time(seconds: float) -> str:
    """Format seconds as ASS timestamp `H:MM:SS.cc`."""
    total_cs = max(0, int(round(seconds * 100)))
    hours, rem = divmod(total_cs, 360_000)
    minutes, rem = divmod(rem, 6_000)
    secs, cs = divmod(rem, 100)
    return f"{hours}:{minutes:02d}:{secs:02d}.{cs:02d}"


def escape_ass(text: str) -> str:
    """Escape `\\`, `{`, and `}` for ASS dialogue text."""
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


def wrap_vertical_lines(
    text: str,
    first_line_prefix: str = "",
    *,
    line_chars: int = VERTICAL_LINE_CHARS,
) -> list[str]:
    """Greedy word wrap matching p03 rules with `line_chars` max per line."""
    lines: list[str] = []
    current = ""
    capacity = max(1, line_chars - len(first_line_prefix))
    for word in text.split():
        while len(word) > capacity:
            piece, word = word[:capacity], word[capacity:]
            if current:
                lines.append(current)
                current = ""
            lines.append(piece)
            capacity = line_chars
        if not current:
            current = word
        elif len(current) + 1 + len(word) <= capacity:
            current = f"{current} {word}"
        else:
            lines.append(current)
            current = word
            capacity = line_chars
    if current:
        lines.append(current)
    return lines


def truncate_title(title: str, max_chars: int = TITLE_MAX_CHARS) -> str:
    """Collapse whitespace and cap title at `max_chars`, preferring a word boundary."""
    clean = " ".join(title.split())
    if len(clean) <= max_chars:
        return clean
    clipped = clean[:max_chars]
    if " " in clipped:
        word_cut = clipped.rsplit(" ", 1)[0].strip()
        if word_cut:
            return word_cut
    return clipped


def _format_caption_lines(text: str, speaker: str | None) -> list[str]:
    """Wrap caption text at 24 chars, adding `Speaker: ` prefix on first line or own line."""
    if speaker is None:
        return wrap_vertical_lines(text)
    prefix = f"{speaker}: "
    if VERTICAL_LINE_CHARS - len(prefix) < MIN_FIRST_LINE_CHARS_VERTICAL:
        speaker_lines = wrap_vertical_lines(f"{speaker}:")
        return speaker_lines + wrap_vertical_lines(text)
    wrapped = wrap_vertical_lines(text, first_line_prefix=prefix)
    if not wrapped:
        return [f"{speaker}:"]
    wrapped[0] = f"{prefix}{wrapped[0]}"
    return wrapped


def _split_blocks_proportionally(
    lines: list[str],
    start: float,
    end: float,
) -> list[tuple[float, float, tuple[str, ...]]]:
    """Partition wrapped lines into 2-line blocks sharing `[start, end]` by char count."""
    blocks = [
        tuple(lines[idx : idx + VERTICAL_MAX_LINES])
        for idx in range(0, len(lines), VERTICAL_MAX_LINES)
    ]
    if not blocks:
        return []
    if len(blocks) == 1:
        return [(start, end, blocks[0])]
    counts = [sum(len(line) for line in block) for block in blocks]
    total = sum(counts)
    span = max(0.0, end - start)
    cursor = start
    result: list[tuple[float, float, tuple[str, ...]]] = []
    for index, (block, count) in enumerate(zip(blocks, counts, strict=True)):
        if index == len(blocks) - 1:
            block_end = end
        else:
            share = span * count / total if total > 0 else span / len(blocks)
            block_end = min(end, cursor + share)
        result.append((cursor, block_end, block))
        cursor = block_end
    return result


def build_clip_events(
    title: str,
    entries: list[CueSubtitles],
    clip_start: float,
    clip_end: float,
) -> list[AssEvent]:
    """Build the title event and shifted/wrapped caption events for `[clip_start, clip_end]`."""
    clip_len = max(0.0, clip_end - clip_start)
    events: list[AssEvent] = []

    title_text = truncate_title(title, TITLE_MAX_CHARS)
    title_lines = tuple(wrap_vertical_lines(title_text))
    title_end = min(TITLE_DURATION_S, clip_len)
    if title_lines and int(round(title_end * 100)) > 0:
        events.append(AssEvent(start=0.0, end=title_end, style="Title", lines=title_lines))

    for entry in entries:
        speaker_pending = entry.speaker is not None
        for subtitle in entry.subtitles:
            if subtitle.end <= clip_start or subtitle.start >= clip_end:
                continue
            adj_start = max(0.0, subtitle.start - clip_start)
            adj_end = min(clip_len, subtitle.end - clip_start)
            if int(round(adj_end * 100)) <= int(round(adj_start * 100)):
                continue
            raw_text = " ".join(subtitle.lines)
            speaker = entry.speaker if speaker_pending else None
            speaker_pending = False
            lines = _format_caption_lines(raw_text, speaker)
            for b_start, b_end, block in _split_blocks_proportionally(lines, adj_start, adj_end):
                if int(round(b_end * 100)) <= int(round(b_start * 100)):
                    continue
                events.append(AssEvent(start=b_start, end=b_end, style="Caption", lines=block))

    return events


def render_ass(events: list[AssEvent]) -> str:
    """Render ASS script text with UTF-8 LF line endings."""
    dialogue_lines = []
    for event in events:
        text = r"\N".join(escape_ass(line) for line in event.lines)
        dialogue_lines.append(
            f"Dialogue: 0,{format_ass_time(event.start)},{format_ass_time(event.end)},"
            f"{event.style},,0,0,0,,{text}"
        )
    if not dialogue_lines:
        return _ASS_HEADER
    return _ASS_HEADER + "\n".join(dialogue_lines) + "\n"


def build_clip_ass(
    title: str,
    cues: list[Cue],
    store: CharacterStore,
    clip_start: float,
    clip_end: float,
) -> str:
    """Build the full ASS subtitle file contents for one vertical clip."""
    entries = build_entries(cues, store, count_speaker_prefix=False)
    events = build_clip_events(title, entries, clip_start, clip_end)
    return render_ass(events)
